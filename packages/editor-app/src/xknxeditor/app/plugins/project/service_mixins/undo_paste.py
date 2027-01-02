import contextlib
import functools
from collections.abc import (
    Callable,
    Generator,
)
from typing import TYPE_CHECKING, Any

from xknxeditor.app.concurrency import (
    io_guarded,
    raise_on_refusal,
    revision_cached,
    revision_cached_by_args,
)
from xknxeditor.app.device import (
    Device,
)
from xknxeditor.app.i18n import get_locale
from xknxeditor.app.plugins.project.extended_copy import (
    CopyOptionsError,
    ExtendedCopyOptions,
    General,
    SourceKind,
    copy_sources,
    copy_targets,
    empty_summary,
    keeps_group_addresses,
    plan_extended_copy,
    plan_summary,
    range_level,
    shared_addresses,
    sharing_options,
)
from xknxeditor.app.plugins.project.history import HistoryEntry
from xknxeditor.app.plugins.project.medium_text import (
    medium_error_text,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.paste import (
    PasteError,
    PasteKind,
    Paster,
    PasteTarget,
    parameter_label_rows,
)
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.group_links import (
    is_powerline,
)
from xknxeditor.app.plugins.project.service_mixins.history_labels import (
    _DEVICES_KEPT_EVENTS,
    _NOT_IN_DEVICES_EVENTS,
    _changed_devices,
    _changes_application,
    _History,
    _history_label,
    _parameter_devices,
    _single_events,
    _StepKey,
    _uses_project_code_page,
)
from xknxeditor.app.plugins.project.service_mixins.plugin_copy import (
    CopiedParameters,
    OnLost,
    PluginData,
)
from xknxeditor.app.plugins.project.service_mixins.project_info import (
    _INSTALLATION,
)
from xknxeditor.app.plugins.project.service_mixins.security import (
    SecurityTablesFull,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    DeviceProduct,
)
from xknxeditor.app.plugins.project.unlisted_edits import (
    UnlistedEdit,
    loaded_devices,
    unlisted_edits,
)
from xknxeditor.proj import ProjectWriteError
from xknxeditor.proj.core.addressing import (
    GroupAddressStyle,
)
from xknxeditor.proj.core.event_store import NotAsOneEvent
from xknxeditor.proj.core.events import is_readable
from xknxeditor.proj.core.medium import (
    MediumError,
)
from xknxeditor.proj.core.paste import GroupAddressCopy, PasteOptions

if TYPE_CHECKING:
    from xknxeditor.proj.models import Device as DeviceRow

__all__ = ["UndoPasteMixin"]


class _NothingCopied(Exception):
    """A paste made no copy: what it made for one is taken back."""


class UndoPasteMixin(Declared):
    def _device_history_name(self, node_id: int) -> str:
        """The device's name as the history names it: its own, else its default one."""
        device = self.find_device_by_node_id(node_id)
        if device is not None:
            return device.display_name
        info = self.get_device_info(node_id)
        return info.name if info is not None else ""

    def _step_unreadable(self, kind: str, data: dict[str, Any]) -> bool:
        """Whether a newer version made the step, so that this one can neither undo nor redo it:
        the user is told then."""
        return not is_readable(kind, data) and self._refuse_edit(
            S.STEP_OF_NEWER_VERSION
        )

    def undo(self) -> bool:
        if self._pid is None:
            return False
        # Before the step's values are set back: what a calculation anew wrote is stored.
        self._store_calculated()
        peek = self._svc.peek_undo(self._pid)
        pid = self._pid
        if peek is not None and (
            self._step_unreadable(*peek)
            or self._history_blocked(*peek)
            or self._step_blocked(lambda: self._svc.undo(pid))
        ):
            return False
        result = self._svc.undo(self._pid)
        if result:
            self._read_code_page()
            if peek is not None and _changes_application(*peek):
                self._repair_bus_interfaces()
            self._refresh_after_history(peek, undo=True)
        return result

    def redo(self) -> bool:
        if self._pid is None:
            return False
        self._store_calculated()
        peek = self._svc.peek_redo(self._pid)
        pid = self._pid
        if peek is not None and (
            self._step_unreadable(*peek)
            or self._history_blocked(*peek)
            or self._step_blocked(lambda: self._svc.redo(pid))
        ):
            return False
        result = self._svc.redo(self._pid)
        if result:
            self._read_code_page()
            if peek is not None and _changes_application(*peek):
                self._repair_bus_interfaces()
            self._refresh_after_history(peek, undo=False)
        return result

    def _refresh_after_history(
        self, peek: "tuple[str, dict[str, Any]] | None", *, undo: bool
    ) -> None:
        """Refresh views after an undo/redo. A plain parameter change is applied *in place* on the
        affected device (like a live edit); a composite param+com-object change rebuilds only that one
        device (its com-object rows changed in the DB) — both instant, instead of discarding and
        re-parsing every device's dynamic UI. Links, group addresses and device names leave the
        devices as they are. Anything else falls back to a full structural rebuild, also a step
        that changes several devices or the address of a line or an area.

        A device whose parameter values the step sets is calculated anew from them (every Assign
        that applies writes its target, see Device.calculate_anew): at once when it is the only
        one or in use, else at its first use."""
        if peek is None:
            self._bump(structural=True)
            return
        event_type, data = peek
        calculated = _parameter_devices(event_type, data)
        self._forget_rejected_inputs(calculated)
        if self._devices_cache is not None:
            if self._devices_kept(event_type, data, undo=undo):
                self._bump(structural=False)
                return
            if event_type == "SetParameter":
                value = data.get("old_value") if undo else data.get("value")
                device = self.find_device_by_node_id(int(data["device_id"]))
                if device is not None:
                    device.apply_param_values(
                        {str(data["ref_id"]): None if value is None else str(value)}
                    )
                    self._calculate_anew(calculated, now=True)
                    self._bump(structural=False)
                    return
            elif event_type in _NOT_IN_DEVICES_EVENTS:
                self._bump(structural=False)
                return
            elif event_type in (
                "Composite",
                "EditDeviceInstances",
                "ResetDeviceParameters",
                "SyncDeviceComObjects",
            ):
                changed = _changed_devices(event_type, data)
                built = {device.node_id for device in self._devices_cache}
                # Several devices: a full rebuild, which builds only the changed ones again.
                # Also one whose application is missing: only that lists it anew.
                if changed is not None and len(changed) <= 1 and changed <= built:
                    for node_id in changed:
                        self._refresh_device(node_id)
                    self._calculate_anew(calculated, now=True)
                    self._bump(structural=False)
                    return
        self._bump(structural=True)
        self._calculate_anew(calculated)

    def _devices_kept(
        self, event_type: str, data: dict[str, Any], *, undo: bool
    ) -> bool:
        """Whether an undone/redone step leaves the built devices valid, each of its events being
        one of ``_DEVICES_KEPT_EVENTS``. The names and descriptions it sets are then set on the
        devices, as the edits do; a device that is not built (its application is missing) is
        only listed anew by a full rebuild."""
        events = list(_single_events(event_type, data))
        if any(kind not in _DEVICES_KEPT_EVENTS for kind, _ in events):
            return False
        texts: dict[tuple[int, str], Any] = {}
        for kind, event in reversed(events) if undo else events:
            if kind in ("SetDeviceName", "SetDeviceDescription"):
                text = "name" if kind == "SetDeviceName" else "description"
                value = event.get(f"old_{text}" if undo else text)
                texts[int(event["device_id"]), text] = value
        if texts:
            devices = {d.node_id: d for d in self.devices}
            if any(
                value is None or node_id not in devices
                for (node_id, _), value in texts.items()
            ):
                return False
            for (node_id, text), value in texts.items():
                setattr(devices[node_id], text, str(value))
        return True

    @io_guarded(lambda: False)
    def can_undo(self) -> bool:
        return self._pid is not None and self._svc.can_undo(self._pid)

    @io_guarded(lambda: False)
    def can_redo(self) -> bool:
        return self._pid is not None and self._svc.can_redo(self._pid)

    @property
    @io_guarded(lambda: 0)
    def cursor(self) -> int:
        return self._svc.cursor(self._pid) if self._pid is not None else 0

    def require_unchanged(self) -> None:
        """Raise a ``ProjectWriteError`` when another editor has changed the project since it was
        opened here. Asked before a device is written: it would get what is out of date, and the
        project could not record it."""
        if self._pid is not None:
            self._svc.require_unchanged(self._pid)

    @contextlib.contextmanager
    def keep_used_addresses(self) -> Generator[None]:
        """For many edits in a row that are not :meth:`one_undo_step`: finding the next free group
        address reads those in use only once."""
        if self._pid is None:
            yield
            return
        with self._svc.keep_used_addresses(self._pid):
            yield

    @contextlib.contextmanager
    def rollback_on_error(
        self, *, enabled: bool = True, group: bool = False
    ) -> Generator[None]:
        """On an exception, undo the edits made inside and restore the prior redo history.

        Group the edits before undo when the caller intended them as one step.
        Otherwise, undo each separately so every step gets its usual view refresh.
        """
        pid = self._pid
        if not enabled or pid is None:
            yield
            return
        # The GUI cursor can report zero while another thread holds the I/O lock.
        start = self._svc.cursor(pid)
        # The first edit inside drops the undone steps; a failure puts them back.
        redo = self._svc.redo_branch(pid)
        try:
            yield
        except Exception as exc:
            if self._pid == pid and not isinstance(exc, ProjectWriteError):
                # Inside as_one_event nothing can be undone alone.
                self._svc.require_own_steps(pid)
            if self._pid == pid and self._svc.cursor(pid) > start:
                if group:
                    self._svc.group_since(pid, start)
                while self._svc.cursor(pid) > start:
                    if not self.undo():
                        raise RuntimeError("Could not roll back project edits") from exc
                self._svc.restore_redo(pid, redo)
            raise

    @contextlib.contextmanager
    def whole_copy(self, replaced: Device | None = None) -> Generator[None]:
        """For copies made in many edits: either all of them or none. The security tables are
        not checked for each edit inside but once all are made, when it is clear which group
        addresses are secured. When a device has no room there, ``SecurityTablesFull`` names it.
        ``replaced``: the copy takes the place of this device, whose tables may have been too
        large already. On an exception the edits made inside are undone and the history is left
        as it was."""
        if self._pid is None or self._tables_checked_later:
            yield
            return
        pid = self._pid
        with (
            self._one_message_for_links(),
            self.noticing_unsecured(),
            self._svc.keep_security_tables(pid),
            self.rollback_on_error(
                group=True, enabled=self._warnings_of_attempt is None
            ),
        ):
            before = self._svc.security_table_sizes(pid)
            existing = {device.id for device in self._svc.devices(pid)}
            self._tables_checked_later = True
            try:
                yield
            finally:
                self._tables_checked_later = False
            # A device that is not commissioned securely has no copies that are.
            if before and (
                reason := self._copies_full_reason(before, existing, replaced)
            ):
                raise SecurityTablesFull(reason)

    @contextlib.contextmanager
    def one_undo_step(
        self,
        label: str | Callable[[], str | None] | None = None,
        *,
        atomic: bool = False,
        structural: bool = True,
    ) -> Generator[None]:
        """The edits made inside as one undo step (``label`` naming it in the history, or giving
        the name once they are made), as one drop of several elements is. ``atomic``: when an
        edit inside fails, the edits made before it are undone and the history is left as it
        was, its undone steps included. Use ``structural=False`` when the edits leave
        the device structure intact, as with group-address links."""
        if self._pid is None:
            yield
            return
        pid = self._pid
        # Once for all edits: one can fill a table that a later one empties, and each look at
        # what is secured evaluates the whole project.
        with (
            self.noticing_outgrown(),
            self._noticing_unsecured_once(),
            self.grouped_steps(label, structural=structural),
            self._svc.keep_security_tables(pid),
            self._svc.keep_used_addresses(pid),
            self.rollback_on_error(enabled=atomic, group=True),
        ):
            yield

    @contextlib.contextmanager
    def grouped_steps(
        self,
        label: str | Callable[[], str | None] | None = None,
        *,
        structural: bool = True,
    ) -> Generator[None]:
        """The edits made inside as one undo step, as :meth:`one_undo_step` makes them, but each
        still tells for itself what it puts in the clear and which security tables it outgrows,
        for a caller that reports every edit."""
        if self._pid is None:
            yield
            return
        pid, start = self._pid, self._svc.cursor(self._pid)
        try:
            with self._one_message_for_links():
                yield
        finally:
            if self._pid == pid and self._svc.cursor(pid) > start:
                self._svc.group_since(pid, start, label() if callable(label) else label)
                self._bump(structural=structural)

    def as_one_event[T](
        self, edits: Callable[[], T], *, label_as: str | None = None
    ) -> T | None:
        """Make ``edits``, which gives something but None, with one change of the project: much
        faster than one after the other, above all with KNX Secure. None when that cannot be, as
        when one of them is refused: nothing has changed then, and the caller makes them one after
        the other, which tells what is refused. ``edits`` itself tells nothing, and raises
        ``NotAsOneEvent`` instead."""
        if (
            self._pid is None
            or self.programming_conflict(None) is not None
            # Held all the time: another thread must not store the project in between.
            or not self._io_lock.acquire(blocking=False)
        ):
            return None
        warnings: list[Callable[[], None]] = []
        outer, self._warnings_of_attempt = self._warnings_of_attempt, warnings
        try:
            with self._svc.as_one_event(self._pid, label_as=label_as):
                made = edits()
        except (NotAsOneEvent, KeyError, ValueError):
            return None
        finally:
            self._warnings_of_attempt = outer
            # Also after another error: what was read inside is out of date.
            self._bump(structural=False)
            self._io_lock.release()
        for tell in warnings:
            self._tell_when_made(tell)
        return made

    def _tell_when_made(self, tell: Callable[[], None]) -> None:
        """Call ``tell``, which warns about an edit; for one tried in :meth:`as_one_event` later,
        and only if it is made."""
        if self._warnings_of_attempt is None:
            tell()
        else:
            self._warnings_of_attempt.append(tell)

    def _warn_of_edit(self, event: str, **fields: Any) -> None:
        """Log a warning about an edit (see :meth:`_tell_when_made`)."""
        self._tell_when_made(functools.partial(self._log.warning, event, **fields))

    def _paster(self, on_lost: OnLost | None = None) -> Paster | None:
        if self._pid is None:
            return None
        # Read once per source.
        plugin_data = functools.cache(self.plugin_data)
        parameters = functools.cache(self.parameters_to_copy)
        return Paster(
            self._svc,
            self._pid,
            _INSTALLATION,
            self._copy_starts_at_zero,
            self.group_address_style,
            functools.partial(
                self._paste_device,
                parameters=parameters,
                plugin_data=plugin_data,
                on_lost=on_lost,
            ),
            lambda source, node_id, targets: self.copy_plugin_groups(
                node_id, targets, plugin_data(source.id), on_lost
            ),
            functools.partial(self.tell_shortfall, on_lost=on_lost),
            self._has_product_data,
            self.placement_rules,
            lambda: self._device_roles()[1],
        )

    def paste(
        self,
        kind: PasteKind,
        ids: list[int],
        target: PasteTarget,
        options: PasteOptions,
        on_lost: OnLost | None = None,
    ) -> list[int]:
        """Paste Special: ``options.count`` copies of the elements ``ids`` of ``kind`` in
        ``target`` (see :mod:`.paste`), one undo step named after the copies made; the ids of
        the copies. A group typed for new group addresses that does not exist yet is made first,
        an undo step of its own. ``on_lost`` is told what copied devices do not get (see
        :meth:`copy_plugin_data`), and per copy of a device that is not made or has no line or no
        individual address (see :data:`.paste.Shortfall`).
        Raises ``PasteError`` when the paste cannot be made and
        ``SecurityTablesFull`` when the security tables of a device have no room for it.
        Whatever ends it, nothing is changed then, nor when no copy can be made."""
        paster = self._paster(on_lost)
        if paster is None or not ids:
            return []

        made: list[int] = []

        def label() -> str:
            # One element keeps its name, however many copies of it are made.
            named = made if made and len(ids) > 1 else ids
            return paster.label(kind, named, target)

        def paste() -> list[int]:
            nonlocal made
            # Without any copy the new group addresses and their group are taken back.
            with contextlib.suppress(_NothingCopied), self.whole_copy():
                if options.group_addresses is GroupAddressCopy.CREATE_NEW:
                    with self.one_undo_step():
                        paster.target_range(options, create=True)
                with self.one_undo_step(label):
                    made = paster.paste(kind, ids, target, options)
                if not made:
                    raise _NothingCopied
            return made

        created = self._checked_steps(paste, [])
        self._log.info("pasted", kind=kind, sources=len(ids), copies=len(created))
        return created

    def extended_copy_preview(
        self, ids: list[int], options: ExtendedCopyOptions
    ) -> dict[str, Any]:
        """What :meth:`extended_copy` would create, changing nothing (see
        :func:`.extended_copy.plan_summary`). Raises ``CopyOptionsError`` for options that
        cannot be used, ``KeyError`` for an unknown element or target, ``MediumError`` when the
        medium rules refuse the copy."""
        paster = self._paster()
        if paster is None or not ids:
            options.validated()
            return empty_summary()
        return plan_summary(plan_extended_copy(paster, ids, options), paster)

    def extended_copy(
        self,
        ids: list[int],
        options: ExtendedCopyOptions,
        *,
        accept_losses: bool = False,
        on_lost: OnLost | None = None,
        on_shared: Callable[[list[str]], None] | None = None,
    ) -> list[int]:
        """Extended Copy (Tools): ``options.count`` copies of the elements ``ids`` of
        ``options.source`` (devices by node id) with what is in them and their group addresses
        as ``options`` say (see :mod:`.extended_copy`). One undo step; the ids of the copies.
        Raises ``PasteError`` ("lost_group_addresses", "lost_devices", "lost_segments",
        "lost_lines", "lost_areas", "lost_product_data", "group_ranges") when not everything can
        be created and ``accept_losses`` is not set (nothing is changed then),
        ``CopyOptionsError`` for options that cannot be used, ``KeyError`` for an unknown element or target, ``MediumError`` when the medium
        rules refuse a copy and ``SecurityTablesFull`` when the security tables of a device
        have no room for it (nothing is changed then). ``on_lost`` is told what the copied
        devices do not get (see :meth:`copy_plugin_data`), ``on_shared`` which group addresses
        (as printed) the copies made share with their sources."""
        paster = self._paster(on_lost)
        if paster is None or not ids:
            return []
        plan = plan_extended_copy(paster, ids, options)
        if not accept_losses:
            # What holds the others first: a lost line loses its devices too.
            for reason, lost in (
                ("lost_areas", plan.lost_areas),
                ("lost_lines", plan.lost_lines),
                ("lost_segments", plan.lost_segments),
                ("lost_devices", plan.lost_devices),
                ("lost_product_data", plan.lost_product_data),
                ("lost_group_addresses", plan.lost_group_addresses),
                ("group_ranges", plan.lost_group_ranges),
            ):
                if lost:
                    raise PasteError(reason)
        created: list[int] = []

        def label() -> str:
            return S.TOOLS_COPY_DONE(len(created)).format(count=len(created))

        def copy() -> list[int]:
            nonlocal created
            with self.whole_copy(), self.one_undo_step(label):
                created = paster.copy_planned(plan)
            return created

        created = self._checked_steps(copy, [])
        if created and on_shared is not None:
            on_shared(shared_addresses(plan, paster))
        self._log.info(
            "extended copy",
            kind=options.source.value,
            sources=len(ids),
            copies=len(created),
        )
        return created

    def extended_copy_keeps_group_addresses(
        self, ids: list[int], options: ExtendedCopyOptions
    ) -> bool:
        """Whether copies of ``ids`` share group addresses with them because Associations is
        "Keep" (see :func:`.extended_copy.keeps_group_addresses`); False for a copy that cannot
        be made. The Tools window asks in every frame."""
        if options.associations is not General.KEEP or not ids:
            return False
        return self._keeps_group_addresses(tuple(ids), sharing_options(options))

    @io_guarded(lambda: False)
    @revision_cached_by_args
    def _keeps_group_addresses(
        self, ids: tuple[int, ...], options: ExtendedCopyOptions
    ) -> bool:
        paster = self._paster()
        if paster is None:
            return False
        try:
            return keeps_group_addresses(paster, ids, options)
        except (CopyOptionsError, KeyError):
            return False

    @io_guarded(list)
    @revision_cached_by_args
    def extended_copy_sources(self, kind: SourceKind) -> list[tuple[int, str]]:
        """What Extended Copy can copy as ``kind`` (see :func:`.extended_copy.copy_sources`).
        The Tools window reads it several times in every frame."""
        if self._pid is None:
            return []
        return copy_sources(self._installation(), kind, self.group_address_style)

    def extended_copy_targets(
        self, kind: SourceKind, ids: list[int]
    ) -> list[tuple[int, str]]:
        """Where Extended Copy can put copies of the elements ``ids`` of ``kind`` (see
        :func:`.extended_copy.copy_targets`)."""
        return self._copy_targets(kind, self.extended_copy_level(kind, ids))

    @io_guarded(list)
    @revision_cached_by_args
    def _copy_targets(
        self, kind: SourceKind, level: str | None
    ) -> list[tuple[int, str]]:
        if self._pid is None:
            return []
        return copy_targets(self._installation(), kind, self.group_address_style, level)

    def extended_copy_level(self, kind: SourceKind, ids: list[int]) -> str | None:
        """For group ranges, the level copies are made at: "main" when ``ids`` hold a main
        group (middle groups then go along in copies of their main groups), else "middle" or
        (free style) "free"; None for none."""
        if kind is not SourceKind.GROUP_RANGES or not ids:
            return None
        by_id = self._copy_range_levels()
        levels = {by_id.get(i) for i in ids}
        for level in ("main", "free", "middle"):
            if level in levels:
                return level
        return None

    @io_guarded(dict)
    @revision_cached
    def _copy_range_levels(self) -> dict[int, str]:
        """The level of every group range (see :func:`.extended_copy.range_level`) by its id."""
        if self._pid is None:
            return {}
        style = self.group_address_style
        return {r.id: range_level(r, style) for r in self._installation().group_ranges}

    def move_pasted(
        self, kind: PasteKind, ids: list[int], target: PasteTarget
    ) -> str | None:
        """Paste what "Cut" took: move the elements ``ids`` of ``kind`` to ``target`` as their
        "Move to" or a drop does, all in one undo step; the reason it cannot be (what moved
        before stays moved, except that of several group addresses none is moved then), or
        None."""
        if self._pid is None:
            return None
        if not self.paste_exists(kind, tuple(ids)):
            return S.ELEMENT_DELETED
        if (
            kind == "group_address"
            and target.kind == "group_range"
            and target.element_id
            and len(ids) > 1
        ):
            return self.move_group_addresses(ids, target.element_id)
        # What is refused is a reason here too, not told on its own.
        token = raise_on_refusal.set(True)
        try:
            with self.one_undo_step():
                for ident in ids:
                    reason = self._move_to(kind, ident, target)
                    if reason:
                        return reason
        finally:
            raise_on_refusal.reset(token)
        return None

    def _move_to(self, kind: PasteKind, ident: int, target: PasteTarget) -> str | None:
        """Move one element (see :meth:`move_pasted`)."""
        place = target.element_id
        try:
            if kind == "device":
                return self._move_device_to(ident, target)
            if kind == "space" and target.kind == "space":
                return self.move_space(ident, place)
            if kind == "trade" and target.kind == "trade":
                self.move_trade(ident, place)
                return None
            if kind == "function" and target.kind == "space" and place is not None:
                self.move_function(ident, place)
                return None
            if kind == "line" and target.kind == "area" and place is not None:
                return self.move_line(ident, place)
            if kind == "segment" and place is not None:
                line = self._line_of_target(target)
                if line is not None:
                    return self.move_segment(ident, line)
            if kind == "group_address" and target.kind == "group_range" and place:
                return self.move_group_address(ident, place)
            # A Free style range also goes to the top (no place).
            free = self.group_address_style is GroupAddressStyle.FREE
            if (
                kind == "group_range"
                and target.kind == "group_range"
                and (place or free)
            ):
                return self.move_group_range(ident, place)
        except MediumError as error:
            return medium_error_text(error)
        except KeyError:
            return S.ELEMENT_DELETED
        except ValueError as error:
            return str(error)
        return S.PASTE_CANNOT_MOVE

    def _line_of_target(self, target: PasteTarget) -> int | None:
        """The line a segment pasted on ``target`` goes to: the line itself, a segment's line,
        an area's main line."""
        if target.element_id is None:
            return None
        if target.kind == "line":
            return target.element_id
        if target.kind == "segment":
            segment = self.find_segment(target.element_id)
            if segment is not None:
                return segment.line_id
            line = next(
                (
                    ln
                    for lines in (self._lines_cache or {}).values()
                    for ln in lines
                    if ln.main_segment_id == target.element_id
                ),
                None,
            )
            return line.id if line is not None else None
        if target.kind == "area":
            main = self._main_line(target.element_id)
            return main.id if main is not None else None
        return None

    def _move_device_to(self, node_id: int, target: PasteTarget) -> str | None:
        """A cut device pasted on ``target``: onto a segment, into a building part, or into a
        trade (out of the trades it was in)."""
        place = target.element_id
        if target.kind == "segment" and place is not None:
            self.move_device_to_segment(node_id, place)
            return None
        if target.kind == "space":
            return self.set_device_space(node_id, place)
        if target.kind == "trade" and place is not None:
            stack = list(self.get_trade_tree())
            while stack:
                trade = stack.pop()
                stack.extend(trade.children)
                if trade.id != place and any(
                    d.device.id == node_id for d in trade.devices
                ):
                    self.remove_trade_device(trade.id, node_id)
            self.add_trade_device(place, node_id)
            return None
        return S.PASTE_CANNOT_MOVE

    @io_guarded(lambda: True)
    @revision_cached_by_args
    def paste_exists(self, kind: PasteKind, ids: tuple[int, ...]) -> bool:
        """Whether all the elements ``ids`` of ``kind`` are (still) in the project. Asked in every
        frame while something is on the trees' clipboard."""
        paster = self._paster()
        if paster is None:
            return False
        try:
            paster.names(kind, ids)
        except KeyError:
            return False
        return True

    def paste_names(self, kind: PasteKind, ids: list[int]) -> list[str]:
        """The names of the elements a paste copies, as the Paste Special dialog lists them."""
        paster = self._paster()
        return paster.names(kind, ids) if paster is not None else []

    def paste_target_name(self, target: PasteTarget) -> str:
        """The name of the place a paste copies to."""
        paster = self._paster()
        return paster.target_name(target) if paster is not None else ""

    def _has_product_data(self, source: "DeviceRow") -> bool:
        """Whether :meth:`_paste_device` can copy ``source``: its application is loaded, or its
        product has none."""
        return all(source.id != device.node_id for device in self.unloaded_devices)

    def _paste_device(
        self,
        source: "DeviceRow",
        segment_id: int | None,
        number: int | None,
        space_id: int | None,
        *,
        parameters: Callable[[int], CopiedParameters | None],
        plugin_data: Callable[[int], PluginData],
        on_lost: OnLost | None,
    ) -> int | None:
        """A device like ``source`` (its product, application, :meth:`parameters_to_copy`, plug-in
        data and :meth:`copied_data`) in the segment (None: on no line) with the device number (None: none), in the building part
        ``space_id``."""
        if self._pid is None:
            return None
        app = self._resolve_app(
            source.hardware2program_ref_id, source.application_program_ref_id
        )
        if app is None and not self._without_application(
            source.hardware2program_ref_id
        ):
            self._log.warning("cannot copy: application not resolved", device=source.id)
            return None
        values = parameters(source.id)
        if values is None:
            self._log.warning("cannot copy: device not loaded", device=source.id)
            return None
        copied = self.copied_data(source, include_active=True)
        new_id = self.add_device(
            source.product_ref_id,
            source.hardware2program_ref_id,
            source.name,
            app,
            segment_id=segment_id,
            address=number,
            no_address=number is None,
            unassigned=segment_id is None,
            parameters=list(values.values),
            addin_data=tuple(
                (r.app_id, r.suffix, r.data, r.metadata_xml) for r in source.addin_data
            ),
            product=DeviceProduct(
                product_name=source.product_name,
                hardware_name=source.hardware_name,
                order_number=source.order_number,
                manufacturer_name=source.manufacturer_name,
            ),
            secure_commissioning=self._svc.secure_commissioning(self._pid, source.id),
            space_id=space_id,
            copied=copied,
        )
        copy = self._device_row(new_id) if new_id is not None else None
        if copy is not None and on_lost is not None:
            self.tell_not_copied(source, copy, copied, on_lost)
        if copy is not None:
            self._svc.set_fields(self._pid, parameter_label_rows(copy, values.labels))
        if new_id is not None:
            values.tell_lost(on_lost)
            self.copy_plugin_data(new_id, plugin_data(source.id), on_lost)
        return new_id

    def jump_to(self, event_id: int) -> None:
        """Undo or redo the steps up to ``event_id``; each device whose parameters they set is
        calculated anew as after an undo or redo: at once when it is in use, else at its first
        use."""
        if self._pid is None:
            return
        self._store_calculated()
        low, high = sorted((self._svc.cursor(self._pid), event_id))
        calculated: set[int] = set()
        application = False
        for entry in self._svc.history(self._pid):
            if low < entry.id <= high:
                if self._step_unreadable(
                    entry.event_type, entry.data
                ) or self._history_blocked(entry.event_type, entry.data):
                    return
                calculated |= _parameter_devices(entry.event_type, entry.data)
                application |= _changes_application(entry.event_type, entry.data)
        pid = self._pid
        if self._step_blocked(lambda: self._svc.jump_to(pid, event_id)):
            return
        self._svc.jump_to(self._pid, event_id)
        if application:
            self._repair_bus_interfaces()
        self._forget_rejected_inputs(calculated)
        self._read_code_page()
        self._bump()
        self._calculate_anew(calculated)

    @io_guarded(list)
    @revision_cached
    def history(self) -> list[HistoryEntry]:
        # The History panel reads this every frame. Cache it by revision like the other per-frame
        # panel reads (see get_device_info): an uncached 60 Hz SELECT contends with a background
        # writer's connection — during an export it blocks the render loop (the "not responding"
        # stall) and can raise "database is locked" straight out of the frame.
        if self._pid is None:
            return []
        style = self.group_address_style
        key = self._svc.history_base(self._pid), style, get_locale()
        cached = self._labelled_history
        previous = cached[1] if cached is not None and cached[0] == key else []
        after = previous[0].id if previous else 0
        steps = [
            HistoryEntry(
                id=entry.id,
                display_text=_history_label(entry.event_type, entry.data, style),
                reverted=entry.reverted,
                timestamp=entry.timestamp,
                origin=entry.origin,
            )
            for entry in self._svc.history(self._pid, after=after)
        ]
        steps.extend(previous)
        self._labelled_history = key, steps
        return steps

    def _read_history(self) -> _History:
        """The currently-effective (non-reverted) steps.

        Their key includes the event type and a repr of its data, not just the id: a store that
        deletes events on branch (undo + new command) can reuse an id, which an id-only set would
        miss.

        Commissioning bookkeeping (recorded right after a successful program) is no edit: it
        never affects the generated image, so it must not count as "edited" and lock out the
        read-only pre-flight self-test on a device that was only re-programmed."""
        history = _History({}, {})
        if self._pid is None:
            return history
        for entry in self._svc.history(self._pid):
            if entry.reverted:
                continue
            key = (entry.id, entry.event_type, repr(entry.data))
            if entry.event_type != "SetDeviceCommissioning":
                history.edits[key] = unlisted_edits(entry.event_type, entry.data)
            if loaded := loaded_devices(entry.event_type, entry.data):
                history.downloads[key] = loaded
        return history

    @io_guarded(frozenset)
    def edits(self) -> frozenset[_StepKey]:
        """The edits in effect, to compare with those of another time: an undone one is none."""
        return frozenset(self._read_history().edits)

    @io_guarded(lambda: False)
    def edited_since_open(self) -> bool:
        """Whether the effective edit set changed since the project was opened.

        Opening a previously-edited project is not "modified"; only edits (or undo/redo) made in
        this session since the open count."""
        return self._read_history().edits.keys() != self._opened_history.edits.keys()

    @io_guarded(lambda: None)
    def test_programming_refusal(self, node_id: int) -> str | None:
        """Why "Test Programming" would mislead for the device: it compares the device with what
        the project would program, so an edit the device does not hold yet shows as a difference.
        None when it can run: in a project not edited since it was opened (also a saved one with
        edits of before), or when nothing is to be downloaded for this device. An edit
        :meth:`pending_downloads` does not know (see :mod:`.unlisted_edits`) counts until the
        application is downloaded after it."""
        history, opened = self._read_history(), self._opened_history
        if history.edits.keys() == opened.edits.keys():
            return None
        if node_id in self.pending_downloads():
            return S.PREFLIGHT_NOT_DOWNLOADED
        downloads = [k for k, nodes in history.downloads.items() if node_id in nodes]
        last = max((step for step, _kind, _data in downloads), default=0)
        open_edits = {
            edit
            for key, found in history.edits.items()
            if key not in opened.edits and key[0] > last
            for edit in found
        }
        # An undone step is not in the history any more. A download of this session that still
        # is was made after it: to undo a step, those after it are undone first.
        if all(key in opened.downloads for key in downloads):
            open_edits |= {
                edit
                for key, found in opened.edits.items()
                if key not in history.edits
                for edit in found
            }
        if any(self._concerns(edit, node_id) for edit in open_edits):
            return S.PREFLIGHT_EDIT_NOT_LISTED
        return None

    def _concerns(self, edit: UnlistedEdit, node_id: int) -> bool:
        """Whether the edit can change what the device would be programmed with."""
        from xknxeditor.app.plugin_providers import provider_for

        device = self.find_device_by_node_id(node_id)
        row = self._svc.device_row(self._pid, node_id) if self._pid else None
        if device is None or row is None:
            return False
        if edit.device_id not in (None, node_id):
            return False
        if edit.com_object_id is not None and all(
            co.id != edit.com_object_id for co in row.com_objects
        ):
            return False
        match edit.concern:
            case "name":
                return self._is_ip_device_on_line(row)
            case "code_page":
                return _uses_project_code_page(device)
            case "plugin":
                try:
                    return provider_for(device) is not None
                except ValueError:
                    return True
            case "powerline":
                return is_powerline(device)
            case "any":
                return True
