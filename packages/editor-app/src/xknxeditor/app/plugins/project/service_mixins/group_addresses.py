import contextlib
import functools
from collections.abc import (
    Callable,
    Generator,
    Iterable,
)
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast

from xknxeditor.app.concurrency import (
    io_guarded,
    revision_cached,
)
from xknxeditor.app.plugin_providers import native_blob_names
from xknxeditor.app.plugins.project.code_page import (
    assumed_code_page,
    checked_code_page,
)
from xknxeditor.app.plugins.project.group_address_files import (
    GroupAddressImport,
    Renamed,
    csv_headings,
    explaining_csv,
)
from xknxeditor.app.plugins.project.group_address_text import (
    InvalidGroupAddressError,
    group_address_allowed,
    group_move_error_text,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.project_info import (
    _INSTALLATION,
)
from xknxeditor.proj import GroupAddressInUseError, GroupMoveError
from xknxeditor.proj.core.addressing import (
    GroupAddressStyle,
    format_ga,
    parse_ga,
)
from xknxeditor.proj.core.dpt import normalize_datapoint_type

if TYPE_CHECKING:
    from xknxeditor.proj.core.ga_export import GaExport
    from xknxeditor.proj.core.service import (
        GroupAddressInfo as CoreGroupAddressInfo,
    )
    from xknxeditor.proj.core.service import (
        GroupRangeInfo,
    )

__all__ = [
    "GroupAddressesMixin",
    "GroupRangeContents",
    "_addresses_in",
    "_find_range",
]


class GroupRangeContents(NamedTuple):
    """What goes with a group when it is deleted: how many groups are below it, the ids of the
    group addresses in all of them, how many links with group objects these have, and how many of
    them something else uses."""

    groups: int
    group_address_ids: tuple[int, ...]
    links: int
    used: int


def _addresses_in(node: "GroupRangeInfo") -> "list[CoreGroupAddressInfo]":
    """The group addresses of a group and of every group below it."""
    found = list(node.group_addresses)
    for child in node.children:
        found.extend(_addresses_in(child))
    return found


def _groups_below(node: "GroupRangeInfo") -> int:
    return len(node.children) + sum(map(_groups_below, node.children))


def _find_range(
    nodes: "list[GroupRangeInfo]", range_id: int, depth: int
) -> "tuple[GroupRangeInfo, int] | None":
    for node in nodes:
        if node.id == range_id:
            return node, depth
        found = _find_range(node.children, range_id, depth + 1)
        if found is not None:
            return found
    return None


class GroupAddressesMixin(Declared):
    @property
    @io_guarded(lambda: GroupAddressStyle.THREE_LEVEL)
    @revision_cached
    def group_address_style(self) -> GroupAddressStyle:
        """The project's group-address style (three-level, two-level, free).

        Read every frame by several panels (the Group Addresses tree once per row), so it is cached
        by revision and IO-guarded: during a background import (which rewrites the schema on a
        worker thread) it returns the default instead of querying the DB mid-DDL, which would raise
        "malformed database schema"."""
        if self._pid is None:
            return GroupAddressStyle.THREE_LEVEL
        return GroupAddressStyle(self._svc.project(self._pid).group_address_style)

    def create_group_address(
        self, address: str | None = None, name: str = "", dpt: str | None = None
    ) -> int | None:
        """Create a group address. ``address`` is a style-formatted string (e.g. ``"1/2/3"``); when
        omitted, the next free address is allocated. Returns ``None`` on an invalid address and
        raises ``GroupAddressInUseError`` (a ``ValueError``) for one the project has.
        ``dpt`` (``"1.001"`` or ``"DPST-1-1"``) sets its data point type in the same undo step;
        one that cannot be parsed raises ``ValueError`` before anything is created."""
        if self._pid is None:
            return None
        if dpt:
            normalize_datapoint_type(dpt)
        if address:
            style = GroupAddressStyle(self._svc.project(self._pid).group_address_style)
            try:
                value = parse_ga(address, style)
            except (ValueError, IndexError):
                self._warn_of_edit("invalid group address", address=address)
                return None
        else:
            value = self._svc.next_free_group_address(self._pid, _INSTALLATION)

        pid = self._pid

        def create() -> int:
            ga_id = self._svc.create_group_address(pid, _INSTALLATION, value, name)
            self._bump(structural=False)
            if dpt:
                self.set_group_address_dpt(ga_id, dpt)
            return ga_id

        # A batch already making one event owns the transaction.
        if not dpt or self._warnings_of_attempt is not None:
            return create()
        made = self.as_one_event(create)
        if made is not None:
            return made
        with self.one_undo_step(structural=False):
            return create()

    def create_group_address_value(self, value: int, name: str = "") -> int | None:
        """Return the id of the group address with this raw value, creating it if absent.

        Idempotent by value so recovering into a project that already contains a
        group address does not create duplicate rows (as a plain create would)."""
        if self._pid is None:
            return None
        existing = self._svc.find_group_address(self._pid, value)
        if existing is not None:
            return existing
        ga_id = self._svc.create_group_address(self._pid, _INSTALLATION, value, name)
        self._bump(structural=False)
        return ga_id

    def rename_group_address(self, ga_id: int, name: str) -> None:
        if self._pid is None:
            return
        with self._native_group_edit():
            self._svc.rename_group_address(self._pid, ga_id, name)
        self._bump(structural=False)

    def set_group_address_address(self, ga_id: int, address: str) -> bool:
        """Renumber a group address (ETS-style change-address): its com-object links move with it.
        ``address`` is a style-formatted string (e.g. ``"1/2/3"``). Returns False while a
        linked device is being programmed or when its plug-in data cannot take the address.
        Raises ``InvalidGroupAddressError``, ``GroupAddressInUseError`` when another group
        address already uses it, and ``GroupAddressSecurityError``, with the reason to show,
        when a linked device cannot take the Security of the group it would be in, or has no
        room for it in its security tables."""
        renumbered = self._renumber_group_address(
            ga_id, address, self._native_group_edit
        )
        if renumbered:
            self._bump(structural=True)
        return renumbered

    def _renumber_group_address(
        self,
        ga_id: int,
        address: str,
        around: Callable[[], contextlib.AbstractContextManager[None]],
    ) -> bool:
        """Renumber a group address (see :meth:`set_group_address_address`) without refreshing
        the views, the edit made inside ``around()``."""
        from xknxeditor.proj import GroupAddressSecurityError

        if self._pid is None or self._address_blocked(ga_id):
            return False
        try:
            (value,) = self._typed_group_addresses([address])
        except ValueError as exc:
            self._log.warning(str(exc), address=address)
            raise InvalidGroupAddressError(
                group_address_allowed(S.GA_ADDRESS, self.group_address_style)
            ) from exc
        step = functools.partial(
            self._svc.set_group_address_address,
            self._pid,
            ga_id,
            value,
            requires_security=self.com_object_requires_security,
        )
        if self._step_blocked(step):
            return False
        if (reason := self._group_place_full(step)) is not None:
            raise GroupAddressSecurityError(reason)
        try:
            with around():
                step()
        except GroupAddressSecurityError as exc:
            raise GroupAddressSecurityError(
                self._new_place_refused(exc), mode=exc.mode
            ) from exc
        except GroupAddressInUseError:
            raise
        except ValueError:
            return False
        return True

    def _typed_group_addresses(self, addresses: Iterable[str]) -> list[int]:
        """The raw values of addresses as typed; ``ValueError`` when one is not valid."""
        assert self._pid is not None
        style = GroupAddressStyle(self._svc.project(self._pid).group_address_style)
        values: list[int] = []
        for address in addresses:
            try:
                value = parse_ga(address, style)
            except (ValueError, IndexError):
                raise ValueError("invalid group address") from None
            # parse_ga composes bits leniently (e.g. "1/8/1" silently becomes "1/0/1", "32/0/1"
            # overflows). Reject anything that does not round-trip back to the typed string, so a
            # malformed address is refused rather than quietly stored as a different one.
            if format_ga(value, style) != address.strip():
                raise ValueError("malformed group address")
            values.append(value)
        return values

    def move_group_address(self, ga_id: int, range_id: int) -> str | None:
        """Put a group address into another group ("Move to"): it keeps its number within the
        group when free, else gets the lowest free one; undoable. The reason it cannot be, or
        None."""
        moved, reason = self._place_group_address(
            ga_id, range_id, self._native_group_edit
        )
        if moved:
            self._bump()
        return reason

    def _place_group_address(
        self,
        ga_id: int,
        range_id: int,
        around: Callable[[], contextlib.AbstractContextManager[None]],
    ) -> tuple[bool, str | None]:
        """Move a group address (see :meth:`move_group_address`) without refreshing the views,
        the edit made inside ``around()``: whether it was, and the reason it cannot be."""
        from xknxeditor.proj import GroupAddressSecurityError

        if self._pid is None or self._address_blocked(ga_id):
            return False, None
        try:
            step = functools.partial(
                self._svc.move_group_address,
                self._pid,
                ga_id,
                range_id,
                requires_security=self.com_object_requires_security,
            )
            if self._step_blocked(step):
                return False, None
            if (reason := self._group_place_full(step)) is not None:
                return False, reason
            with around():
                step()
        except KeyError as exc:
            return False, str(exc.args[0])
        except GroupAddressSecurityError as exc:
            return False, self._new_place_refused(exc)
        except GroupMoveError as exc:
            return False, group_move_error_text(exc)
        except ValueError as exc:
            return False, str(exc)
        return True, None

    def move_group_range(self, range_id: int, parent_id: int | None) -> str | None:
        """Put a middle group with its group addresses below another main group ("Move to"):
        it keeps its number when free, else gets the lowest free one. A Free style range goes
        into the range ``parent_id`` (None: to the top), keeping its addresses when they fit
        there. Undoable. The reason it cannot be, or None."""
        from xknxeditor.proj import GroupAddressSecurityError

        if self._range_blocked(range_id):
            return
        if self._pid is None:
            return None
        try:
            step = functools.partial(
                self._svc.move_group_range,
                self._pid,
                range_id,
                parent_id,
                requires_security=self.com_object_requires_security,
            )
            if self._step_blocked(step):
                return None
            if (reason := self._group_place_full(step)) is not None:
                return reason
            with self._native_group_edit():
                step()
        except KeyError as exc:
            return str(exc.args[0])
        except GroupAddressSecurityError as exc:
            return self._new_place_refused(exc)
        except GroupMoveError as exc:
            return group_move_error_text(exc)
        except ValueError as exc:
            # The menu offers only the places it may go; others come from MCP.
            return str(exc)
        self._bump()
        return None

    def set_group_address_dpt(self, ga_id: int, dpt: str | None) -> None:
        if self._address_blocked(ga_id):
            return
        if self._pid is None:
            return
        if self._svc.set_group_address_datapoint_type(self._pid, ga_id, dpt or None):
            self._bump(structural=False)
            # A new group address gets its links after its type: linking tells about those.
            if self._svc.group_address_links(self._pid, ga_id):
                self._note_types_set([ga_id], dpt)

    def set_element_dpt(self, ga_id: int, dpt: str) -> str | None:
        """Set a group address's data point type ("" for none); the reason it cannot be, or
        None."""
        try:
            self.set_group_address_dpt(ga_id, dpt.strip())
        except ValueError as exc:
            return str(exc)
        return None

    def set_group_address_security(self, ga_id: int, mode: str) -> None:
        """Set a group address's Security mode (``"Auto"``/``"On"``/``"Off"``). ``"On"`` secures it
        (a key is generated, so the project needs a password), ``"Off"`` does not, and ``"Auto"``
        secures it while every linked device is commissioned securely (see the core
        ``ga_security``). Raises ``GroupAddressSecurityError`` for ``"On"`` while a linked device
        is not commissioned securely or the group address is assigned to a tunnel that is not
        secured, or for ``"Off"`` while a linked group object requires security."""
        from xknxeditor.proj import GroupAddressSecurityError

        if self._pid is None or self._address_blocked(ga_id):
            return
        if mode == "Off":
            try:
                links = self._svc.group_address(self._pid, ga_id).links
            except KeyError:
                links = []
            if any(self.com_object_requires_security(link) for link in links):
                raise GroupAddressSecurityError(
                    "a group object on the group address requires secure communication"
                )
        with self._io_lock:
            step = functools.partial(
                self._svc.set_group_address_security, self._pid, ga_id, mode
            )
            if self._step_blocked(step) or self._tables_full(step):
                return
            self._make_secured(step)
        self._bump(structural=False)

    def set_group_range_security(self, range_id: int, mode: str) -> None:
        """Set a main or middle group's Security mode (``"Auto"``/``"On"``/``"Off"``): ``"On"`` and
        ``"Off"`` force it on every group address below it. Raises
        ``GroupAddressSecurityError`` for ``"On"`` while a device linked below it is not
        commissioned securely or a group address below it is assigned to a tunnel that is not
        secured, or for ``"Off"`` while a group object linked below it requires
        security; ``ProjectPasswordRequired`` when it secures an address without a key."""
        if self._range_blocked(range_id):
            return
        from xknxeditor.proj import GroupAddressSecurityError

        if self._pid is None:
            return
        if mode == "Off":
            found = _find_range(self.get_group_range_tree(), range_id, 0)
            links = (
                [link for ga in _addresses_in(found[0]) for link in ga.links]
                if found is not None
                else []
            )
            if any(self.com_object_requires_security(link) for link in links):
                raise GroupAddressSecurityError(
                    "a group object below the group requires secure communication"
                )
        with self._io_lock:
            step = functools.partial(
                self._svc.set_group_range_security, self._pid, range_id, mode
            )
            if self._step_blocked(step) or self._tables_full(step):
                return
            self._make_secured(step)
        self._bump(structural=False)

    def set_group_address_central(self, ga_id: int, central: bool) -> None:
        """Mark a group address as central or not; undoable."""
        if self._pid is None:
            return
        self._svc.set_group_address_central(self._pid, ga_id, central)
        self._bump(structural=False)

    def set_group_address_written_by_another_program(
        self, ga_id: int, written: bool
    ) -> None:
        """Mark a group address as written by another program (a visualisation, Home Assistant)
        or not: Health then counts it as having a value source. Editor data, not exported;
        undoable."""
        if self._pid is None:
            return
        with self._io_lock:
            self._svc.set_group_address_written_by_another_program(
                self._pid, ga_id, written
            )
        self._bump(structural=False)

    def set_group_range_written_by_another_program(
        self, range_id: int, written: bool
    ) -> None:
        """Mark a main or middle group as written by another program or not: every group address
        below it, also one added later, counts so. Editor data, not exported; undoable."""
        if self._pid is None:
            return
        with self._io_lock:
            self._svc.set_group_range_written_by_another_program(
                self._pid, range_id, written
            )
        self._bump(structural=False)

    def set_element_written_by_another_program(
        self, kind: str, element_id: int, written: bool
    ) -> None:
        """The "Written by Another Program" checkbox of a group address or a main or middle
        group."""
        if kind == "group_address":
            self.set_group_address_written_by_another_program(element_id, written)
        elif kind == "group_range":
            self.set_group_range_written_by_another_program(element_id, written)

    def set_element_security(self, kind: str, element_id: int, mode: str) -> str | None:
        """Set the Security of a group address or a main or middle group; the reason it cannot
        be, or None."""
        from xknxeditor.proj import GroupAddressSecurityError, ProjectPasswordRequired

        try:
            if kind == "group_address":
                self.set_group_address_security(element_id, mode)
            elif kind == "group_range":
                self.set_group_range_security(element_id, mode)
        except ProjectPasswordRequired:
            return S.SECURE_DOWNLOAD_PASSWORD_REQUIRED
        except GroupAddressSecurityError as exc:
            if exc.bus_interface:
                return str(exc)
            if mode != "On":
                return S.GA_SECURE_REQUIRED
            return (
                S.GA_SECURE_ON_REFUSED
                if kind == "group_address"
                else S.GROUP_SECURE_ON_REFUSED
            )
        return None

    def remove_group_address(
        self, ga_id: int, address: str = "", name: str = ""
    ) -> None:
        if self._pid is None or self._address_blocked(ga_id):
            return
        step = functools.partial(self._svc.remove_group_address, self._pid, ga_id)
        if self._step_blocked(step):
            return
        with self.noticing_outgrown(), self._native_group_edit():
            step()
        self._bump(structural=False)

    def create_group_range(
        self, parent_id: int | None, name: str, number: int | None = None
    ) -> int | None:
        """Create an empty group-range folder (main group when ``parent_id`` is ``None``, else a
        middle group under it), numbered ``number`` (None: the next free one). Returns ``None``
        when the style has no such folder, it is full or ``number`` is taken."""
        if self._pid is None:
            return None
        rid = self._svc.create_group_range(
            self._pid, _INSTALLATION, parent_id, name, number
        )
        self._bump(structural=False)
        return rid

    def create_group_address_in(
        self, range_id: int, address: int, name: str
    ) -> int | None:
        """Create the group address ``address`` in the group ``range_id``. Raises
        ``ValueError`` when the address is outside it or in use (``GroupAddressInUseError``)."""
        if self._pid is None:
            return None
        ga_id = self._svc.create_group_address_in(self._pid, range_id, address, name)
        self._bump(structural=False)
        return ga_id

    def create_free_group_range(
        self, parent_id: int | None, name: str, start: int, end: int
    ) -> int | None:
        """Create a group range of the Free style spanning ``start`` to ``end``, at the top or
        in ``parent_id``. Raises ``ValueError`` when it does not fit there (see the core)."""
        if self._pid is None:
            return None
        rid = self._svc.create_free_group_range(
            self._pid, _INSTALLATION, parent_id, name, start, end
        )
        self._bump(structural=False)
        return rid

    def rename_group_range(self, range_id: int, name: str) -> None:
        if self._pid is None:
            return
        self._svc.rename_group_range(self._pid, range_id, name)
        self._bump(structural=False)

    def import_group_addresses(
        self, path: Path, encoding: str | None = None
    ) -> GroupAddressImport:
        """Import a group address export (XML or CSV) into the open project as one undo step.
        ``encoding`` is the code page of a CSV without a byte order mark; without it such a file
        is read as UTF-8, else with the code page of the user's language (``assumed_code_page``).

        Raises ``ValueError`` for a file that cannot be read or uses another address style than the
        project, and for one whose Security the devices linked to its group addresses cannot take:
        nothing of it is imported then."""
        return self._import_group_addresses(path, self._read_addresses(path, encoding))

    def import_group_addresses_again(
        self, path: Path, encoding: str
    ) -> GroupAddressImport:
        """Import the file ``path``, which :meth:`import_group_addresses` has just imported, with
        the code page ``encoding`` instead: that import's undo step is replaced.

        Raises ``ValueError`` as :meth:`import_group_addresses` does, and when the project was
        changed since: the import made before then stays."""
        if self._address_import is None or self._address_import != (
            path,
            self._import_place(),
        ):
            raise ValueError(S.GA_IMPORT_CHANGED_SINCE)
        export = self._read_addresses(path, encoding)
        if not self.undo():
            raise ValueError(
                self.programming_conflict(None) or S.GA_IMPORT_CHANGED_SINCE
            )
        try:
            return self._import_group_addresses(path, export)
        except Exception:
            self.redo()
            raise

    def _import_place(self) -> tuple[int, int, str]:
        """Where the project and its history are; any edit, undo or redo changes it."""
        assert self._pid is not None
        return self.generation, self._svc.cursor(self._pid), self.steps_key()

    def _read_addresses(self, path: Path, encoding: str | None) -> "GaExport":
        from xknxeditor.proj.core.ga_export import read_group_address_file

        if self._pid is None:
            raise ValueError("No project is open.")
        try:
            with explaining_csv():
                return read_group_address_file(
                    path,
                    csv_headings(),
                    encoding=checked_code_page(encoding) if encoding else None,
                    assumed_encoding=assumed_code_page(),
                )
        except OSError as exc:
            raise ValueError(str(exc)) from exc

    def _import_group_addresses(
        self, path: Path, export: "GaExport"
    ) -> GroupAddressImport:
        from xknxeditor.proj import GroupAddressSecurityError
        from xknxeditor.proj.core.ga_export import repeated_addresses

        assert self._pid is not None
        if self.programming_conflict(None) is not None:
            incoming = {ga.address for ga in export.addresses}
            affected = {ga.id for ga in self.group_addresses if ga.raw in incoming}
            # Changing a folder's security affects even the addresses omitted from the file.
            pending = [(export.ranges, self.get_group_range_tree())]
            while pending:
                ranges, existing = pending.pop()
                by_window = {(r.range_start, r.range_end): r for r in existing}
                for group in ranges:
                    match = by_window.get((group.range_start, group.range_end))
                    if match is None:
                        continue
                    if group.security is not None and group.security != (
                        match.security_mode or "Auto"
                    ):
                        affected.update(ga.id for ga in _addresses_in(match))
                    pending.append((group.children, match.children))
            if reason := self.group_address_conflict(affected):
                raise ValueError(reason)
        step = functools.partial(
            self._svc.import_group_addresses,
            self._pid,
            _INSTALLATION,
            export,
            label=S.HISTORY_EV_IMPORT_GAS_FROM.format(file=path.name),
            requires_security=self.com_object_requires_security,
        )
        # New group addresses have no links and the others keep their group: without Security in
        # the file no security table can grow.
        if reason := self._step_conflict(step) or (
            self._secured_tables_full(step) if export.has_security else None
        ):
            raise ValueError(reason)
        types = {ga.id: ga.datapoint_type for ga in self.group_addresses}
        try:
            with self._native_group_edit():
                event = step()
        except GroupAddressSecurityError as exc:
            if exc.mode != "On":
                raise ValueError(S.GA_SECURE_REQUIRED) from exc
            if exc.bus_interface:
                raise ValueError(self._new_place_refused(exc)) from exc
            raise ValueError(
                S.GROUP_SECURE_ON_REFUSED if exc.by_group else S.GA_SECURE_ON_REFUSED
            ) from exc
        self._bump(structural=False)
        self._address_import = path, self._import_place()
        self._log_left_out(path, export)
        old_names = event.old_address_names
        return GroupAddressImport(
            event.added,
            event.updated,
            event.skipped,
            list(export.invalid),
            repeated_addresses(export),
            list(export.left_out),
            list(export.unknown_types),
            list(export.swallowed),
            event.described,
            self.size_mismatches(
                {
                    ga.id: ga.datapoint_type
                    for ga in self.group_addresses
                    if ga.datapoint_type
                    and ga.id in types
                    and types[ga.id] != ga.datapoint_type
                }
            ),
            export.encoding,
            export.sample,
            self._renamed_groups(event.old_range_names),
            [
                Renamed(ga.id, ga.address, old_names[ga.id], ga.name)
                for ga in sorted(self.group_addresses, key=lambda ga: ga.raw)
                if ga.id in old_names and ga.name != old_names[ga.id]
            ],
        )

    def _renamed_groups(self, old_names: dict[int, str]) -> list[Renamed]:
        """The groups that are called otherwise than in ``old_names`` (by id) now, each before
        those in it."""
        renamed: list[Renamed] = []
        pending = self.get_group_range_tree()[::-1]
        while pending:
            group = pending.pop()
            pending += group.children[::-1]
            old = old_names.get(group.id)
            if old is not None and old != group.name:
                number = group.address or f"{group.range_start}-{group.range_end}"
                renamed.append(Renamed(group.id, number, old, group.name))
        return renamed

    @io_guarded(lambda: None)
    def group_range_contents(self, range_id: int) -> GroupRangeContents | None:
        """What :meth:`remove_group_range` takes with the group ``range_id``; None without that
        group, or while another thread holds the project. Goes through all links."""
        found = _find_range(self.get_group_range_tree(), range_id, 0)
        if found is None:
            return None
        ids = tuple(ga.id for ga in _addresses_in(found[0]))
        return GroupRangeContents(
            _groups_below(found[0]),
            ids,
            self.group_address_link_count(ids),
            len(self.group_address_uses().keys() & set(ids)),
        )

    def remove_group_range(self, range_id: int) -> None:
        if self._range_blocked(range_id):
            return
        if self._pid is None:
            return
        step = functools.partial(self._svc.remove_group_range, self._pid, range_id)
        if self._step_blocked(step):
            return
        with self.noticing_outgrown(), self._native_group_edit():
            step()
        self._bump(structural=False)

    @contextlib.contextmanager
    def _native_group_edit(self) -> Generator[None]:
        """Keep embedded address records in the same undo step as project addresses."""
        from xknxeditor.app.plugin_providers import (
            NativeGroupProvider,
            provider_for,
            providers,
        )

        # A target holds data under one of these names, and so does a device provider_for
        # refuses. It is not asked about the others: it would load their application programs.
        names = native_blob_names() | {
            p.blob_name for p in providers() if hasattr(p, "update_groups")
        }
        targets = [
            (device, provider)
            for device in self.devices
            if any(row.name in names for row in device.binary_data)
            and (provider := provider_for(device)) is not None
            and hasattr(provider, "update_groups")
            and self.device_binary_data(device, provider.blob_name) is not None
        ]
        if not targets or self._pid is None:
            yield
            return
        before = self._svc.group_address_labels(self._pid)
        with self.one_undo_step(atomic=True):
            yield
            after = self._svc.group_address_labels(self._pid)
            changes = {
                old[0]: after.get(key)
                for key, old in before.items()
                if old != after.get(key)
            }
            if changes:
                for device, provider in targets:
                    data = cast(NativeGroupProvider, provider).update_groups(
                        device, changes
                    )
                    if data is not None:
                        self.persist_device_blob(device, provider.blob_name, data)
