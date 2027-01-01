import contextlib
import functools
from collections import defaultdict
from collections.abc import (
    Callable,
    Collection,
    Generator,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, NamedTuple

from xknxeditor.app.concurrency import (
    io_guarded,
    raise_on_refusal,
    revision_cached,
    revision_cached_by_args,
)
from xknxeditor.app.device import (
    ComObject,
    ComObjectFlags,
    Device,
    UnloadedDevice,
    address_order,
    com_object_display_name,
    flag_letter,
    priority_text,
)
from xknxeditor.app.integrations import Integration
from xknxeditor.app.plugin_providers import fixed_priority, provider_for
from xknxeditor.app.plugins.health.type_sizes import (
    SizeMismatch,
    find_size_mismatches,
    size_mismatch_text,
)
from xknxeditor.app.plugins.project.group_address_text import (
    InvalidGroupAddressError,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.downloads import (
    _parse_individual_address,
)
from xknxeditor.app.plugins.project.service_mixins.plugin_config import (
    _qualified_com_object_ref,
)
from xknxeditor.app.plugins.project.service_mixins.project_info import (
    _INSTALLATION,
)
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    _bus_interfaces,
)
from xknxeditor.app.plugins.project.service_mixins.topology import (
    _Area,
    _Line,
    _line_of,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    Assignment,
    BusInterfaceInfo,
    CouplerFilterTable,
    CouplerRouting,
    CouplerWithoutFilterTable,
    FilterTableEntry,
    GroupAddressInfo,
    SuggestedGroupAddresses,
)
from xknxeditor.proj import GroupAddressInUseError
from xknxeditor.proj.core.addressing import (
    format_ga,
    parse_ga,
)
from xknxeditor.proj.core.dpt import normalize_datapoint_type
from xknxeditor.proj.core.rich_text import parse_rich_text, plain_text

if TYPE_CHECKING:
    from xknxeditor.app.memory_read import PlannedMemory, PreviewTables
    from xknxeditor.download.image import GroupCommunication
    from xknxeditor.download.project_data import GroupObjectLink
    from xknxeditor.proj.core.service import (
        DeviceLinkInfo,
        LinkInfo,
        SpaceInfo,
    )
    from xknxeditor.proj.core.service import (
        GroupAddressInfo as CoreGroupAddressInfo,
    )

__all__ = [
    "Assignment",
    "BusInterfaceInfo",
    "CouplerFilterTable",
    "CouplerRouting",
    "CouplerWithoutFilterTable",
    "FilterTableEntry",
    "GroupAddressInfo",
    "GroupAddressUse",
    "GroupLinksMixin",
    "ObjectsChanged",
    "OutgrownGroupTables",
    "SuggestedGroupAddresses",
    "_effective_flags",
    "_parse_group_address",
    "_three_level_address",
]

# Up to so many group addresses are read one by one, not with all of the project.
_FEW_ADDRESSES = 10


# The most group addresses or links a message names that nothing was changed for.
_REFUSED_SHOWN = 10


@dataclass(frozen=True)
class OutgrownGroupTables:
    """A device with more group addresses or links than its application allows, and how many of
    each fit (``None``: any number, or not known)."""

    device: Device
    addresses: int
    address_places: int | None
    links: int
    link_places: int | None

    @property
    def too_many_addresses(self) -> bool:
        return self.address_places is not None and self.addresses > self.address_places

    @property
    def too_many_links(self) -> bool:
        return self.link_places is not None and self.links > self.link_places


def _tables_told(device: Device) -> bool:
    """Whether the group objects of ``device`` tell what a download writes into its tables: not
    those of a manufacturer's plug-in."""
    if device.download_plugin_required or device.native_objects is not None:
        return False
    try:
        return provider_for(device) is None
    except ValueError:
        return False


class _NoneChanged(Exception):
    """Takes back the edits of several group addresses or links, as one of them is refused; its text is
    the reason."""


def _three_level_address(raw: int) -> str:
    """A raw 16-bit group-address value as a three-level string ("1/2/3"); a fallback for a
    routed address the project has no group address for."""
    return f"{(raw >> 11) & 0x1F}/{(raw >> 8) & 0x7}/{raw & 0xFF}"


def _none_changed_text(headline: Callable[[int], str], refused: Sequence[str]) -> str:
    """The message (``headline``, by their number) that nothing was changed, with the first of
    those ``refused`` and why."""
    count = len(refused)
    lines = [headline(count).format(count=count), *refused[:_REFUSED_SHOWN]]
    if (more := count - _REFUSED_SHOWN) > 0:
        lines.append(S.PARAMETER_REMOVED_LINKS_MORE.format(count=more))
    return "\n".join(lines)


def _parse_group_address(text: str) -> int | None:
    """Parse a 3-level (``a/b/c``), 2-level (``a/b``) or free group address into a raw value."""
    parts = text.split("/")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 3:
        return (nums[0] << 11) | (nums[1] << 8) | nums[2]
    if len(nums) == 2:
        return (nums[0] << 11) | nums[1]
    if len(nums) == 1:
        return nums[0]
    return None


def _effective_flags(
    link: "DeviceLinkInfo", flags: ComObjectFlags | None
) -> "DeviceLinkInfo":
    """``link`` with the flags its project leaves to the application taken from ``flags`` (the
    group object's effective flags); off when the object is unknown."""

    def pick(stored: bool | None, effective: bool) -> bool:
        if stored is not None:
            return stored
        return effective if flags is not None else False

    default = flags or ComObjectFlags()
    return replace(
        link,
        communication=pick(link.communication, default.communication),
        read=pick(link.read, default.read),
        write=pick(link.write, default.write),
        transmit=pick(link.transmit, default.transmit),
        update=pick(link.update, default.update),
    )


@dataclass
class _DeviceLinks:
    stored: list["DeviceLinkInfo"]
    flags: dict[int, tuple[bool, ...]]
    links: list["DeviceLinkInfo"]


@dataclass
class _LinkReads:
    """The links read since the project changed last (see ``_stored_links``), and the address
    and name of the group addresses linked, by id (see ``linked_group_address``)."""

    # The last step of the project they were read at.
    cursor: int
    # The devices one com-object was read of already.
    devices: set[int] = field(default_factory=set[int])
    links: "dict[int, list[LinkInfo]]" = field(
        default_factory=dict[int, "list[LinkInfo]"]
    )
    addresses: dict[int, tuple[str, str]] = field(
        default_factory=dict[int, tuple[str, str]]
    )


def _shown_group_address(g: "CoreGroupAddressInfo") -> GroupAddressInfo:
    """A group address of the project as the editor lists it."""
    return GroupAddressInfo(
        id=g.id,
        address=g.text,
        name=g.name,
        datapoint_type=g.datapoint_type,
        description=g.description,
        comment=plain_text(parse_rich_text(g.comment)),
        data_secure=g.data_secure,
        raw=g.address,
        security_mode=g.security_mode,
        forced_by=g.forced_by,
        central=g.central,
        written_by_another_program=g.written_by_another_program,
        written_by_another_program_from=g.written_by_another_program_from,
    )


class ObjectsChanged(NamedTuple):
    """What an edit of several group objects of a device did: how many it changed, how many it
    left out as their flag is locked, and why none was changed (None when nothing was refused)."""

    changed: int = 0
    locked: int = 0
    refused: str | None = None


class GroupAddressUse(NamedTuple):
    """What uses a group address other than a group object: an integration, a bus interface of a
    device (``name``: the device), a building function (``name``: its room and name), or another
    program, as it is marked "Written by Another Program" (``name``: the group marked, "" for the
    address itself)."""

    kind: str
    name: str = ""


# By a coupler's raw individual address and the segment it feeds (for a segment coupler): the
# ``(unfiltered, additional)`` group addresses it lets through whatever is linked.
type PassThrough = dict[tuple[int, int | None], tuple[list[int], list[int]]]


def _bus_interface_group_addresses(
    device: Device | UnloadedDevice,
    assigned: Mapping[str, list[int]],
    in_use: Collection[int],
) -> set[int]:
    """The raw group addresses assigned to the device's bus interfaces in use: those on the
    device's own address (address index 0) always, those on an additional address only while
    that address is set. Which address an interface is on is only in the product data; without
    it all count, as an address too many in a filter table does less harm than a blocked one.
    ``assigned``: those of each interface, by its ``@RefId``; ``in_use``: the indices of the
    additional addresses that are set."""
    if not assigned:
        return set()
    if isinstance(device, UnloadedDevice):
        return {address for addresses in assigned.values() for address in addresses}
    indices = {ref: index for ref, _access, index in _bus_interfaces(device)}
    return {
        address
        for ref, addresses in assigned.items()
        if indices.get(ref, 0) == 0 or indices[ref] in in_use
        for address in addresses
    }


def is_powerline(device: Device) -> bool:
    """Whether the device is one for powerline."""
    return (
        device.app is not None
        and str(device.app.facts.mask_version).upper().removeprefix("MV-") == "17B0"
    )


def _used_by_functions(
    spaces: "Iterable[SpaceInfo]",
) -> Iterator[tuple[int, GroupAddressUse]]:
    """The group addresses (ids) of the building functions in ``spaces``, each with its use."""
    for space in spaces:
        for function in space.functions:
            name = " / ".join(filter(None, (space.name, function.name)))
            for ga in function.group_addresses:
                yield ga.group_address_id, GroupAddressUse("function", name)
        yield from _used_by_functions(space.children)


class GroupLinksMixin(Declared):
    integrations: tuple[Integration, ...] = ()

    def _ensure_topology_cache(self) -> None:
        if (
            self._areas_cache is not None
            and self._topology_cache_version == self._version
        ):
            return
        if self._pid is None:
            self._areas_cache = []
            self._lines_cache = {}
            return
        installation = self._svc.topology(self._pid, _INSTALLATION)
        self._areas_cache = [
            _Area(
                id=a.id, area_number=a.address, name=a.name, description=a.description
            )
            for a in installation.areas
        ]
        self._lines_cache = {
            a.id: [_line_of(ln) for ln in a.lines] for a in installation.areas
        }
        self._topology_cache_version = self._version

    @io_guarded(list)
    def get_areas(self) -> list[_Area]:
        if self._pid is None:
            return []
        self._ensure_topology_cache()
        return self._areas_cache or []

    @io_guarded(list)
    def get_lines(self, area_id: int) -> list[_Line]:
        if self._pid is None:
            return []
        self._ensure_topology_cache()
        return (self._lines_cache or {}).get(area_id, [])

    @property
    @io_guarded(list)
    def group_addresses(self) -> list[GroupAddressInfo]:
        if self._pid is None:
            return []
        grouped = self._grouped_addresses()
        if self._ga_cache is None or self._ga_cache[0] is not grouped:
            # An edit leaves the entries it does not change the same objects.
            before, shown = self._ga_cache or ([], [])
            known = {id(entry): ga for entry, ga in zip(before, shown, strict=True)}
            listed = [
                known.get(id(entry)) or _shown_group_address(entry[1])
                for entry in grouped
            ]
            self._ga_cache = (grouped, listed)
        return self._ga_cache[1]

    @io_guarded(lambda: None)
    @revision_cached_by_args
    def get_group_address(self, ga_id: int) -> GroupAddressInfo | None:
        if self._pid is None:
            return None
        try:
            g = self._svc.group_address(self._pid, ga_id)
        except KeyError:
            return None
        return _shown_group_address(g)

    @io_guarded(lambda: None)
    @revision_cached_by_args
    def linked_group_address(
        self, com_object_db_id: int, ga_id: int
    ) -> tuple[str, str] | None:
        """The address and name of a group address the com-object is linked to, None if it is
        gone. The first one asked for of a device reads those of the whole device, as a view
        shows them all: much faster than :meth:`get_group_address` for each."""
        if self._pid is None:
            return None
        known = self._link_reads(self._pid).addresses
        if ga_id not in known:
            known.update(
                self._svc.linked_addresses_of_device(self._pid, com_object_db_id)
            )
        return known.get(ga_id)

    def group_address_dpt(self, ga_id: int) -> str | None:
        """The data point type of a group address, None without one or for an unknown id: much
        faster than :meth:`get_group_address`, for many links in a row."""
        if self._pid is None:
            return None
        return self._svc.group_address_datapoint_type(self._pid, ga_id)

    @io_guarded(list)
    def group_address_ids(self, address: str) -> list[int]:
        """The ids of the group addresses shown as ``address``, without reading the others if it
        is a valid one. Several when the project uses an address more than once."""
        if self._pid is None:
            return []
        style = self.group_address_style
        try:
            value = parse_ga(address, style)
        except ValueError:
            value = -1
        if not 0 <= value <= 0xFFFF:
            # A project can contain and show an address beyond the KNX range.
            return [g.id for g in self.group_addresses if g.address == address]
        # parse_ga also reads "1/8/1" or "01/0/1", which no group address is shown as.
        if format_ga(value, style) != address:
            return []
        return self._svc.group_address_ids(self._pid, value)

    def group_address_link_count(self, ga_ids: Collection[int]) -> int:
        """How many links of group objects the group addresses ``ga_ids`` have together."""
        wanted = set(ga_ids)
        return sum(link.group_address_id in wanted for link in self.device_links())

    def _edit_group_addresses(
        self,
        ga_ids: Sequence[int],
        edits: Callable[[], int],
        label: Callable[[int], str],
        *,
        structural: bool = False,
    ) -> str | None:
        """Make ``edits``, which change the group addresses ``ga_ids`` and give how many they
        changed, as one undo step named by ``label``: either all of them or none. The reason
        they cannot be made, or None."""
        if self._pid is None or not ga_ids:
            return None
        if not all(map(self.has_group_address, ga_ids)):
            return S.ELEMENT_DELETED
        changed = 0
        # What is refused is a reason here too, not told on its own.
        token = raise_on_refusal.set(True)
        try:
            self._refuse_edit(self.group_address_conflict(set(ga_ids)))
            with (
                self.one_undo_step(
                    lambda: label(changed), atomic=True, structural=structural
                ),
                self._native_group_edit(),
            ):
                changed = edits()
        except (ValueError, _NoneChanged) as exc:
            return str(exc)
        finally:
            raise_on_refusal.reset(token)
        return None

    def move_group_addresses(self, ga_ids: Sequence[int], range_id: int) -> str | None:
        """Put several group addresses into another group, each as :meth:`move_group_address`
        does, one undo step. When some cannot be moved none is, and the reason names them;
        None when they were. Those that are in the group already stay as they are."""
        shown = {
            ga.id: f"{ga.address} {ga.name}".strip() for ga in self.group_addresses
        }
        inside = set(self._addresses_directly_in(range_id))
        moving = [ga_id for ga_id in ga_ids if ga_id not in inside]

        def move() -> int:
            refused: list[str] = []
            for ga_id in moving:
                _, reason = self._place_group_address(
                    ga_id, range_id, contextlib.nullcontext
                )
                if reason:
                    refused.append(f"{shown.get(ga_id, ga_id)}: {reason}")
            if refused:
                raise _NoneChanged(_none_changed_text(S.GA_NONE_MOVED, refused))
            return len(moving)

        return self._edit_group_addresses(
            moving,
            move,
            lambda count: S.HISTORY_EV_MOVE_GROUP_ADDRESSES(count).format(count=count),
            structural=True,
        )

    def renumber_group_addresses(
        self, addresses: Sequence[tuple[int, str]]
    ) -> str | None:
        """Give several group addresses (id and new address) another number in this order, each
        as :meth:`set_group_address_address` does, one undo step: either all of them or none.
        The address that cannot be assigned, or None. Raises ``GroupAddressSecurityError``
        as that does. The security tables of the devices need room only for the result, not in
        between."""
        if not addresses or self._renumbered_together(addresses):
            return None

        # One after the other: that tells which of them is refused, and why.
        def renumber(one: Callable[[int, str], bool]) -> None:
            for ga_id, address in addresses:
                try:
                    done = one(ga_id, address)
                except (GroupAddressInUseError, InvalidGroupAddressError) as exc:
                    raise _NoneChanged(address) from exc
                if not done:
                    raise _NoneChanged(address)

        refusal: ValueError | None = None
        try:
            try:
                with self.one_undo_step(atomic=True), self._native_group_edit():
                    try:
                        renumber(
                            functools.partial(
                                self._renumber_group_address,
                                around=contextlib.nullcontext,
                            )
                        )
                    except ValueError as exc:
                        refusal = exc
                        raise
            except ValueError:
                if refusal is not None:
                    raise
                # The plug-in data of a device cannot take the new numbers. Only one address
                # after the other tells which of them it refuses.
                with self.one_undo_step(atomic=True):
                    renumber(self.set_group_address_address)
        except _NoneChanged as exc:
            return str(exc)
        return None

    def _renumbered_together(self, addresses: Sequence[tuple[int, str]]) -> bool:
        """Renumber group addresses (see :meth:`renumber_group_addresses`) with one edit of the
        project, checked as a whole. Changes nothing and gives False when that is refused."""
        ids = dict.fromkeys(ga_id for ga_id, _ in addresses)
        if (
            self._pid is None
            or len(ids) < len(addresses)
            or self.group_address_conflict(ids)
        ):
            return False
        try:
            values = self._typed_group_addresses(address for _, address in addresses)
            step = functools.partial(
                self._svc.set_group_address_addresses,
                self._pid,
                list(zip(ids, values, strict=True)),
                requires_security=self.com_object_requires_security,
            )
            if self._step_conflict(step) or self._group_place_full(step):
                return False
            with self.one_undo_step(atomic=True), self._native_group_edit():
                step()
        except ValueError:
            return False
        return True

    def _addresses_directly_in(self, range_id: int) -> list[int]:
        """The ids of the group addresses in the group ``range_id`` itself."""
        stack = list(self.get_group_range_tree())
        while stack:
            node = stack.pop()
            if node.id == range_id:
                return [ga.id for ga in node.group_addresses]
            stack.extend(node.children)
        return []

    def remove_group_addresses(self, ga_ids: Sequence[int]) -> str | None:
        """Delete several group addresses with their links, one undo step. The reason they
        cannot be deleted (none is then), or None."""

        def remove() -> int:
            assert self._pid is not None
            ids = list(dict.fromkeys(ga_ids))
            step = functools.partial(self._svc.remove_group_addresses, self._pid, ids)
            self._step_blocked(step)
            step()
            return len(ids)

        return self._edit_group_addresses(
            ga_ids,
            remove,
            lambda count: S.HISTORY_EV_REMOVE_GROUP_ADDRESSES(count).format(
                count=count
            ),
        )

    def set_group_addresses_dpt(
        self, ga_ids: Sequence[int], dpt: str | None
    ) -> str | None:
        """Set the data point type of several group addresses (None or "" for none), one undo
        step. The reason it cannot be set (for none is it then), or None."""

        changed: list[int] = []

        def set_type() -> int:
            assert self._pid is not None
            changed.extend(
                ga_id
                for ga_id in ga_ids
                if self._svc.set_group_address_datapoint_type(
                    self._pid, ga_id, dpt or None
                )
            )
            return len(changed)

        reason = self._edit_group_addresses(
            ga_ids,
            set_type,
            lambda count: S.HISTORY_EV_SET_GROUP_ADDRESSES_DPT(count).format(
                count=count
            ),
        )
        if reason is None:
            self._note_types_set(changed, dpt)
        return reason

    def _note_types_set(self, ga_ids: Iterable[int], dpt: str | None) -> None:
        """An edit gave the group addresses ``ga_ids`` the data point type ``dpt``: when it does not
        fit their group objects, the user is told (see :meth:`_size_mismatch_notice`)."""
        token = normalize_datapoint_type(dpt)
        if token is None:
            return
        types = dict.fromkeys(ga_ids, token)
        self._types_set.update(types)
        if self._types_set_inside is not None:
            self._types_set_inside.update(types)

    @contextlib.contextmanager
    def noticing_size_mismatches(self) -> Generator[list[SizeMismatch]]:
        """Filled at the end: the links of the group addresses whose data point type the edits
        made inside changed to one of another size than the group object. The user is told of
        them either way."""
        found: list[SizeMismatch] = []
        outer, inside = self._types_set_inside, dict[int, str]()
        self._types_set_inside = inside
        try:
            yield found
        finally:
            self._types_set_inside = outer
            if outer is not None:
                outer.update(inside)
            found += self.size_mismatches(inside)

    def size_mismatches(self, types: Mapping[int, str]) -> list[SizeMismatch]:
        """The links Health reports for their sizes, of the group addresses that still have the
        data point type ``types`` names for their id, in the order of the addresses."""
        pid = self._pid
        if pid is None or not types:
            return []
        # Each edit of a batch asks for its own address: not the whole project every time.
        few = len(types) <= _FEW_ADDRESSES
        listed = map(self.get_group_address, types) if few else self.group_addresses
        addresses = {
            ga.id: ga
            for ga in listed
            if ga is not None
            and ga.datapoint_type
            and types.get(ga.id) == ga.datapoint_type
        }
        if not addresses:
            return []
        links: Iterable[LinkInfo | DeviceLinkInfo] = (
            [
                link
                for ga_id in addresses
                for link in self._svc.group_address_links(pid, ga_id)
            ]
            if few
            else self.device_links()
        )

        @functools.cache
        def active(node_id: int) -> set[int | None]:
            device = self.find_device_by_node_id(node_id)
            shown = [] if device is None else device.get_visible_com_objects()
            return {co.db_id for co in shown}

        return sorted(
            find_size_mismatches(
                links,
                addresses,
                self._objects_by_id(),
                lambda device, object_id: object_id in active(device.node_id),
            ),
            key=lambda found: (
                found.group_address.raw,
                found.group_address.id,
                address_order(found.device.individual_address),
                found.com_object.number,
            ),
        )

    def _size_mismatch_notice(self) -> str | None:
        """The message about the group addresses whose data point type edits have made one of
        another size than their group objects since the last call; None without one. Those with
        another type again by now, as after an undo, are left out."""
        # Not while another thread has the project: the next frame tells it.
        if not self._types_set or not self._io_lock.acquire(blocking=False):
            return None
        try:
            found = self.size_mismatches(self._types_set)
            self._types_set.clear()
        finally:
            self._io_lock.release()
        return size_mismatch_text(found) if found else None

    def remove_links(
        self, link_ids: Sequence[int], *, name_refused: bool = True
    ) -> str | None:
        """Remove links of group objects, each as :meth:`unlink_com_object_from_ga` does, as one
        undo step. When some cannot be removed none is, and the reason names them (without
        ``name_refused`` it is that of the first one alone); None when they were."""
        link_ids = list(dict.fromkeys(link_ids))
        if self._pid is None or not link_ids:
            return None
        if not all(map(self.has_link, link_ids)):
            return S.ELEMENT_DELETED
        # What is refused is a reason here, not told on its own.
        token = raise_on_refusal.set(True)
        try:
            if len(link_ids) == 1:
                # Its step names the object and the group address.
                self.unlink_com_object_from_ga(link_ids[0])
                return None
            with self.one_undo_step(
                S.HISTORY_EV_REMOVE_LINKS(len(link_ids)).format(count=len(link_ids)),
                atomic=True,
                structural=False,
            ):
                # One alone was removed above.
                if self.as_one_event(lambda: self._remove_each_link(link_ids)):
                    return None
                refused: list[str] = []
                for link_id in link_ids:
                    name = self._link_text(link_id)
                    try:
                        self.unlink_com_object_from_ga(link_id)
                    except ValueError as exc:
                        if not name_refused:
                            raise
                        refused.append(f"{name}: {exc}")
                if refused:
                    raise _NoneChanged(_none_changed_text(S.GA_NONE_REMOVED, refused))
        except (ValueError, _NoneChanged) as exc:
            return str(exc)
        finally:
            raise_on_refusal.reset(token)
        return None

    def _remove_each_link(self, link_ids: Sequence[int]) -> bool:
        for link_id in link_ids:
            self.unlink_com_object_from_ga(link_id)
        return True

    def _link_text(self, link_id: int) -> str:
        """The device and group object of a link, as a message names them."""
        assert self._pid is not None
        object_id = self._svc.com_object_of_link(self._pid, link_id)
        entry = self._objects_by_id().get(object_id) if object_id is not None else None
        if entry is None:
            # The device's product data is missing.
            return f"[{link_id}]"
        device, com_object = entry
        address = device.individual_address
        shown = f"{address} {device.display_name}" if address else device.display_name
        return f"{shown}, {com_object_display_name(com_object)}"

    def set_com_object_flags(
        self, device: Device, co_ids: Sequence[str], flag: str, value: bool
    ) -> ObjectsChanged:
        """Set a flag of several group objects of a device, each as :meth:`set_flag` does, as one
        undo step: either all of them or none. Those that have the value already and those whose
        flag is locked are left out."""
        changing: list[str] = []
        locked = 0
        for co in self._stored_objects(device, co_ids):
            if getattr(co.flags, flag) == value:
                continue
            if getattr(co.flags, f"{flag}_locked", False):
                locked += 1
            else:
                changing.append(co.id)
        label = S.HISTORY_EV_FLAG_ON_SEVERAL if value else S.HISTORY_EV_FLAG_OFF_SEVERAL
        count = len(changing)
        refused = self._change_objects(
            device,
            changing,
            lambda co_id: self.set_flag(device, co_id, flag, value),
            {f"{flag}_flag": value, f"{flag}_flag_override": value},
            label(count).format(count=count, flag=flag_letter(flag)),
        )
        return ObjectsChanged(0 if refused else count, locked, refused)

    def set_com_object_priorities(
        self, device: Device, co_ids: Sequence[str], value: str | None
    ) -> ObjectsChanged:
        """Set the priority of several group objects of a device (None: the application's), each
        as :meth:`set_com_object_priority` does, as one undo step: either all of them or none.
        Those that have it already are left out."""
        # A device that cannot get the value refuses it also when it is stored.
        unfit = value is not None and fixed_priority(device) not in (None, value)
        changing: list[str] = []
        for co in self._stored_objects(device, co_ids):
            row = self._find_com_object_row(co.db_id) if co.db_id is not None else None
            if row is not None and (unfit or row.priority != value):
                changing.append(co.id)
        count = len(changing)
        text = (
            S.HISTORY_EV_SET_PRIORITY_SEVERAL(count).format(
                count=count, value=priority_text(value)
            )
            if value
            else S.HISTORY_EV_RESET_PRIORITY_SEVERAL(count).format(count=count)
        )
        refused = self._change_objects(
            device,
            changing,
            lambda co_id: self.set_com_object_priority(device, co_id, value),
            {"priority": value},
            text,
            # The application's priority is known once the device is built again: only once.
            change_stored=None if value else self._clear_priority,
        )
        return ObjectsChanged(0 if refused else count, 0, refused)

    def _clear_priority(self, com_object: ComObject) -> None:
        assert self._pid is not None and com_object.db_id is not None
        self._svc.set_com_object_priority(
            self._pid,
            com_object.db_id,
            None,
            target=self._object_history_target_of(com_object.db_id),
        )

    @staticmethod
    def _stored_objects(device: Device, co_ids: Sequence[str]) -> list[ComObject]:
        """The group objects ``co_ids`` of the device, each once, that the project has."""
        found = map(device.find_com_object, dict.fromkeys(co_ids))
        return [co for co in found if co is not None and co.db_id is not None]

    def _change_objects(
        self,
        device: Device,
        co_ids: Sequence[str],
        change: Callable[[str], None],
        fields: Mapping[str, object],
        label: str,
        *,
        change_stored: Callable[[ComObject], None] | None = None,
    ) -> str | None:
        """``change`` each of the group objects ``co_ids`` of a device, as one undo step
        ``label``; at once with these ``fields`` when the device is configured through a plug-in.
        For several objects ``change_stored`` can change only what the project stores: the device
        is built again after all of them. The reason why none was changed, or None."""
        if self._pid is None or not co_ids:
            return None
        # What is refused is a reason here, told once and not on its own.
        token = raise_on_refusal.set(True)
        try:
            if len(co_ids) == 1:
                # Its step names the group object.
                change(co_ids[0])
                return None
            self._edit_blocked(device.node_id)
            structural = change_stored is not None
            # The security tables are checked once for all objects.
            with self.whole_copy(), self.one_undo_step(label, structural=structural):
                if self._set_native_objects_fields(device, co_ids, fields, label):
                    return None
                for co in self._stored_objects(device, co_ids):
                    if change_stored is not None:
                        change_stored(co)
                    else:
                        change(co.id)
        except ValueError as exc:
            return str(exc)
        finally:
            raise_on_refusal.reset(token)
        return None

    @io_guarded(lambda: False)
    @revision_cached_by_args
    def sending_can_be_chosen(self, com_object_id: int) -> bool:
        """Whether :meth:`set_com_object_sending` can change on which group address the group
        object sends: not while its device's product data is missing, nor when the device's
        plug-in configuration decides on it."""
        return com_object_id in self._objects_by_id() and not (
            self._plugin_decides_sending(com_object_id)
        )

    @io_guarded(frozenset)
    @revision_cached
    def group_addresses_without_link(self) -> frozenset[int]:
        """The ids of the group addresses no group object is linked with."""
        linked = {link.group_address_id for link in self.device_links()}
        return frozenset(ga.id for ga in self.group_addresses if ga.id not in linked)

    def group_address_uses(self) -> Mapping[int, tuple[GroupAddressUse, ...]]:
        """What uses each group address (by id) other than group objects; those without such a
        use are left out."""
        return self._uses_with(tuple((i.name, i.uses()) for i in self.integrations))

    def integration_label(self, kind: str) -> str:
        """Display name of the integration, falling back to its identifier."""
        return next((i.label for i in self.integrations if i.name == kind), kind)

    @io_guarded(dict)
    @revision_cached_by_args
    def _uses_with(
        self, integrations: tuple[tuple[str, frozenset[int]], ...]
    ) -> dict[int, tuple[GroupAddressUse, ...]]:
        if self._pid is None:
            return {}
        # By raw address: a dict keeps each use once, in this order.
        tunnels: dict[int, dict[GroupAddressUse, None]] = {}
        interfaces = self._svc.all_bus_interface_group_addresses(self._pid)
        if interfaces:
            for device in (*self.devices, *self.unloaded_devices):
                name = f"{device.individual_address} {device.display_name}".strip()
                for assigned in interfaces.get(device.node_id, {}).values():
                    for raw in assigned:
                        use = GroupAddressUse("tunnel", name)
                        tunnels.setdefault(raw, {})[use] = None
        functions: dict[int, dict[GroupAddressUse, None]] = {}
        for ga_id, use in _used_by_functions(self.get_space_tree()):
            functions.setdefault(ga_id, {})[use] = None
        uses: dict[int, tuple[GroupAddressUse, ...]] = {}
        for ga in self.group_addresses:
            found = [
                GroupAddressUse(name)
                for name, addresses in integrations
                if ga.raw in addresses
            ]
            found.extend(tunnels.get(ga.raw, ()))
            found.extend(functions.get(ga.id, ()))
            if ga.has_another_program_sender:
                group = ga.written_by_another_program_from
                own = ga.written_by_another_program
                name = "" if group is None or own else group.name
                found.append(GroupAddressUse("another_program", name))
            if found:
                uses[ga.id] = tuple(found)
        return uses

    @io_guarded(lambda: False)
    def has_link(self, link_id: int) -> bool:
        """Whether a group object has the link ``link_id``."""
        return (
            self._pid is not None
            and self._svc.com_object_of_link(self._pid, link_id) is not None
        )

    @io_guarded(lambda: False)
    def has_group_address(self, ga_id: int) -> bool:
        """Whether there is a group address with this id, without reading its details."""
        return self._pid is not None and self._svc.has_group_address(self._pid, ga_id)

    @io_guarded(list)
    @revision_cached_by_args
    def get_assignments_for_ga(self, ga_id: int) -> list[Assignment]:
        if self._pid is None:
            return []
        return [
            Assignment(
                id=link.id,
                com_object_id=link.com_object_id,
                group_address_id=link.group_address_id,
                is_sending=link.is_sending,
            )
            for link in self._svc.group_address_links(self._pid, ga_id)
        ]

    @io_guarded(list)
    @revision_cached
    def device_links(self) -> list["DeviceLinkInfo"]:
        """Every group-address link with its device (``node_id``) and its com-object's flags, read in
        one query: for views over the whole project, where a read per com-object is far too slow.
        A flag the project leaves to the application comes from the device's group object, as the
        Group Objects view shows it."""
        if self._pid is None:
            return []
        devices = self.devices
        writes = self._svc.device_link_writes(self._pid)
        previous, cached = self._revision_cache.get("stored_device_links", (None, None))
        if previous == writes and isinstance(cached, _DeviceLinks):
            stored = cached.stored
        else:
            stored = self._svc.device_links(self._pid)
        flags = {
            co.db_id: co.flags
            for device in devices
            for co in device.com_objects
            if co.db_id is not None
        }
        # Application flags can change in place without a write to either table.
        inherited = {
            key: (f.communication, f.read, f.write, f.transmit, f.update)
            for key in {link.com_object_id for link in stored}
            if (f := flags.get(key)) is not None
        }
        if (
            not isinstance(cached, _DeviceLinks)
            or cached.stored is not stored
            or cached.flags != inherited
        ):
            links = [
                _effective_flags(link, flags.get(link.com_object_id)) for link in stored
            ]
            cached = _DeviceLinks(stored, inherited, links)
        self._revision_cache["stored_device_links"] = (writes, cached)
        return cached.links

    @io_guarded(list)
    @revision_cached
    def outgrown_group_tables(self) -> list[OutgrownGroupTables]:
        """Every device with more group addresses or links than its application allows as the
        project is now: its next download is refused."""
        return self._outgrown_group_tables(self.devices)

    def _outgrown_group_tables(
        self, devices: Iterable[Device]
    ) -> list[OutgrownGroupTables]:
        """Those of ``devices`` for :meth:`outgrown_group_tables`. Counted as a download does:
        only links of active group objects, each group address once."""
        links: defaultdict[int, list[DeviceLinkInfo]] = defaultdict(list)
        for link in self.device_links():
            links[link.device_id].append(link)
        raw: dict[int, int | None] | None = None
        out: list[OutgrownGroupTables] = []
        for device in devices:
            limits = device.table_limits
            linked = links.get(device.node_id)
            # Mostly there is room for all links, whichever objects and addresses they have.
            if (
                limits is None
                or not linked
                or limits.hold_any(len(linked))
                or not _tables_told(device)
            ):
                continue
            if raw is None:
                raw = {
                    ga.id: _parse_group_address(ga.address)
                    for ga in self.group_addresses
                }
            active = {co.db_id for co in device.get_visible_com_objects()}
            addresses = [
                address
                for link in linked
                if link.com_object_id in active
                and (address := raw.get(link.group_address_id)) is not None
            ]
            used = len(set(addresses))
            if not limits.hold(used, len(addresses)):
                out.append(
                    OutgrownGroupTables(
                        device,
                        used,
                        limits.addresses,
                        len(addresses),
                        limits.link_places(used),
                    )
                )
        return out

    @io_guarded(list)
    @revision_cached_by_args
    def get_links_for_com_object(self, com_object_db_id: int) -> list[Assignment]:
        """A device com-object's group-address links (the per-com-object direction, for the editor's
        Group Objects view). ``com_object_db_id`` is ``ComObject.db_id``."""
        if self._pid is None:
            return []
        return [
            Assignment(
                id=link.id,
                com_object_id=link.com_object_id,
                group_address_id=link.group_address_id,
                is_sending=link.is_sending,
            )
            for link in self._stored_links(self._pid, com_object_db_id)
        ]

    def _link_reads(self, pid: str) -> _LinkReads:
        """What was read of the links since the project changed last."""
        # Also by the last step: some edits make several before the revision moves.
        cursor = self._svc.cursor(pid)
        revision, reads = self._revision_cache.get("link_reads", (None, None))
        if (
            not isinstance(reads, _LinkReads)
            or revision != self.revision
            or reads.cursor != cursor
        ):
            reads = _LinkReads(cursor)
            self._revision_cache["link_reads"] = (self.revision, reads)
        return reads

    def _stored_links(self, pid: str, com_object_db_id: int) -> "list[LinkInfo]":
        """The links of a com-object. The second one asked for of a device reads those of the
        whole device, for the others: a view shows them all, while an edit asks for one object
        and changes the project, which outdates what was read."""
        reads = self._link_reads(pid)
        if com_object_db_id not in reads.links:
            device_id, links = self._svc.com_object_links_with_device(
                pid, com_object_db_id, reads.devices
            )
            if device_id is None:
                return []
            reads.devices.add(device_id)
            reads.links.update(links)
        return reads.links[com_object_db_id]

    def group_address_names(self) -> dict[int, str]:
        """Map of group-address value (16-bit int) -> name, for labelling read-out addresses."""
        out: dict[int, str] = {}
        for ga in self.group_addresses:
            address = _parse_group_address(ga.address)
            if address is not None and ga.name:
                out[address] = ga.name
        return out

    def expected_group_addresses(self, device: Device) -> dict[int, set[int]]:
        """The project's planned group-address values (16-bit ints) per group-object number, for the
        read-out comparison in the device-info view. Mirrors the links used for programming."""
        out: dict[int, set[int]] = {}
        for com_object in device.com_objects:
            if com_object.db_id is None:
                continue
            for assignment in self.get_links_for_com_object(com_object.db_id):
                ga = self.get_group_address(assignment.group_address_id)
                if ga is None:
                    continue
                address = _parse_group_address(ga.address)
                if address is not None:
                    out.setdefault(com_object.number, set()).add(address)
        return out

    def group_communication_for(self, device: Device) -> "GroupCommunication | None":
        """Collect a device's group-address links into a :class:`GroupCommunication` for programming.

        Returns ``None`` when the device has no (parseable) individual address. Used by both the GUI
        download flow and the embedded MCP server so both program identical address/association data.
        """
        from xknxeditor.download import GroupCommunication

        device_address = _parse_individual_address(device.individual_address)
        if device_address is None:
            return None
        domain_address, repeater_present, speakers = self._powerline_communication(
            device
        )
        links = self.group_links_for(device, speakers)
        return GroupCommunication(
            device_address=device_address,
            links=links,
            filter_table=self._filter_table_for(device, device_address),
            security=self._group_security(device),
            domain_address=domain_address,
            repeater_present=repeater_present,
        )

    def planned_memory(self, device: Device) -> "PlannedMemory":
        """The memory preview of ``device``: its segments as a full download writes them."""
        from xknxeditor.app.memory_read import planned_memory

        current = self.find_device_by_node_id(device.node_id) or device
        prepared = self.prepared_download(current)
        tables = self.preview_tables(current) if prepared is None else None
        return planned_memory(current, prepared, tables)

    def preview_tables(self, device: Device) -> "PreviewTables | None":
        """What the group tables in the memory preview of ``device`` are built from; None when
        the preview holds none. The Memory Preview asks in every frame: the links are read once
        per change of the project, and only for a device that shows its tables."""
        return self._preview_tables(device.node_id)

    @revision_cached_by_args
    def _preview_tables(self, node_id: int) -> "PreviewTables | None":
        from xknxeditor.app.memory_read import PreviewTables, shows_group_tables

        device = self.find_device_by_node_id(node_id)
        if (
            self._pid is None
            or device is None
            or device.app is None
            or not shows_group_tables(device.app)
        ):
            return None
        program = self._svc.device_programs(self._pid).get(node_id)
        if self._coupler_device(program) is not None:
            return None
        return PreviewTables(self.group_communication_for(device))

    def group_links_for(
        self, device: Device, speakers: Collection[tuple[str, int]] = ()
    ) -> "list[GroupObjectLink]":
        """The device's group links by ComObjectRef, a sending one per linked object, also of a
        device without an individual address; ``speakers`` are the (reference, address)
        pairs of powerline group speakers."""
        from xknxeditor.download.project_data import (
            GroupObjectLink,
            with_sending_links,
        )

        links: list[GroupObjectLink] = []
        object_rows = [
            (co.id, co.db_id) for co in device.com_objects if co.db_id is not None
        ]
        from xknxeditor.app.plugin_providers import provider_for

        if (
            self._pid is not None
            and device.app is not None
            and provider_for(device) is not None
        ):
            row = next(
                r for r in self._svc.devices(self._pid) if r.id == device.node_id
            )
            object_rows = [
                (_qualified_com_object_ref(co, device.app.id), co.id)
                for co in row.com_objects
            ]
        for reference, object_id in object_rows:
            assert object_id is not None
            for assignment in self.get_links_for_com_object(object_id):
                ga = self.get_group_address(assignment.group_address_id)
                if ga is None:
                    continue
                address = _parse_group_address(ga.address)
                if address is None:
                    continue
                links.append(
                    GroupObjectLink(
                        com_object_ref_id=reference,
                        group_address=address,
                        sending=assignment.is_sending,
                        group_speaker=(reference, address) in speakers,
                    )
                )
        # A linked group object always sends on one of its group addresses.
        return with_sending_links(links)

    def _filter_table_for(
        self,
        device: Device,
        device_address: int,
        links: dict[int, set[int]] | None = None,
        pass_through: PassThrough | None = None,
    ) -> bytes | None:
        """The group-address filter table of a coupler, computed from the whole topology (which
        group addresses cross it); None for a device that is no coupler.

        A line/backbone coupler (address x.y.0) filters between its line (or area) and the rest:
        a non-coupler at .0 gets a table too, but its load procedure has no Router-object write,
        so the extra image segment is unused. A segment coupler filters between its own segment
        and the rest. The project's pass-through addresses are included, or the table blocks
        addresses it was configured to always route: group addresses (or whole ranges) flagged
        Unfiltered, and the AdditionalGroupAddresses of the segment the coupler feeds.
        ``links`` and ``pass_through`` as for :meth:`_routed_group_addresses_for`."""
        from xknxeditor.download.filter_table import build_filter_table

        routed = self._routed_group_addresses_for(
            device, device_address, links, pass_through
        )
        if routed is None:
            return None
        return build_filter_table(routed)

    def _routed_group_addresses_for(
        self,
        device: Device,
        device_address: int,
        links: dict[int, set[int]] | None = None,
        pass_through: PassThrough | None = None,
    ) -> list[int] | None:
        """The raw group-address values a coupler routes (see :meth:`_filter_table_for`); None
        for a device that is no coupler. For the tables of several couplers, ``links`` reuses a
        prebuilt device→group-address map and ``pass_through`` what :meth:`_pass_through_of`
        read for all of them."""
        from xknxeditor.download.filter_table import routed_group_addresses

        sides = self._coupler_sides(device, device_address, links)
        if sides is None:
            return None
        inside, outside, segment_id = sides
        passing = (pass_through or {}).get((device_address, segment_id))
        unfiltered, additional = passing or self._coupler_pass_through(
            device_address, segment_id
        )
        return routed_group_addresses(
            inside, outside, unfiltered=unfiltered, additional=additional
        )

    @revision_cached
    def _coupler_node_ids(self) -> frozenset[int]:
        """Node ids of the devices that route group addresses through a filter table: segment
        couplers, and line/area/backbone couplers (address x.y.0) whose application is a coupler;
        a device without a settled address is excluded (its table cannot be computed). Cached per
        revision because the device context menu asks per frame while it is open."""
        from xknxeditor.download.filter_table import is_coupler_address

        if self._pid is None:
            return frozenset()
        programs = self._svc.device_programs(self._pid)
        ids: set[int] = set()
        for device in self.devices:
            address = _parse_individual_address(device.individual_address)
            if address is None:
                continue
            if self._coupled_segment(device) is not None or (
                is_coupler_address(address)
                and self._coupler_device(programs.get(device.node_id)) is not None
            ):
                ids.add(device.node_id)
        return frozenset(ids)

    @revision_cached
    def couplers_without_filter_table(self) -> list[CouplerWithoutFilterTable]:
        """The couplers of a line or area that get no filter table because they are not at x.y.0,
        and so cannot be downloaded in full (see :meth:`_placed_as_coupler`).

        Not where the line has its coupler at x.y.0, or a device there the catalog lacks: the
        device repeats the line or is an interface. A KNXnet/IP router is one also as long as
        the project has no device beyond its line, a TP coupler is a repeater below a line that
        is not on TP (between two TP lines it cannot be told, see ``may_repeat``). Product data
        that cannot be read proves nothing."""
        from xknxeditor.download.filter_table import is_behind, is_coupler_address

        if self._pid is None:
            return []
        couplers, ip_routers = self._device_roles()
        if not couplers:
            return []
        programs = self._svc.device_programs(self._pid)
        segments = self.device_segments()
        # Several devices can have the same address, e.g. in an imported project.
        by_address: dict[int, list[Device | UnloadedDevice]] = {}
        for device in (*self.devices, *self.unloaded_devices):
            address = _parse_individual_address(device.individual_address)
            if address is not None:
                by_address.setdefault(address, []).append(device)

        def placed(device: Device | UnloadedDevice) -> bool:
            segment_id = segments.get(device.node_id)
            return (
                device.node_id in couplers
                and segment_id is not None
                and self._placed_as_coupler(programs.get(device.node_id), segment_id)
            )

        def couples(holder: Device | UnloadedDevice) -> bool:
            """Whether ``holder`` at x.y.0 is the line's coupler, as far as can be told."""
            return not isinstance(holder, Device) or (
                placed(holder) and self._needs_filter_table(holder.app) is not False
            )

        def repeats(device: Device) -> bool | None:
            """Whether ``device`` is a repeater; None when that cannot be told."""
            return self._repeats_line(
                programs.get(device.node_id), segments[device.node_id]
            )

        found: list[CouplerWithoutFilterTable] = []
        for address, devices in by_address.items():
            if is_coupler_address(address):
                continue
            needed = address & 0xFF00
            holders = by_address.get(needed, [])
            for device in devices:
                # The application, which may have to be loaded, is asked last.
                if (
                    not isinstance(device, Device)
                    or not placed(device)
                    or repeats(device)
                    or (
                        device.node_id in ip_routers
                        and all(is_behind(other, needed) for other in by_address)
                    )
                    or any(couples(holder) for holder in holders)
                    or not self._needs_filter_table(device.app)
                ):
                    continue
                found.append(
                    CouplerWithoutFilterTable(
                        device.node_id,
                        f"{needed >> 12}.{(needed >> 8) & 0xF}.0",
                        holders[0].display_name if holders else None,
                        may_repeat=repeats(device) is None,
                    )
                )
        return found

    def is_coupler(self, node_id: int) -> bool:
        """Whether the device routes group addresses through a filter table (a coupler with a
        settled address); see :meth:`_coupler_node_ids`."""
        return node_id in self._coupler_node_ids()

    def coupler_filter_table(self, node_id: int) -> CouplerFilterTable | None:
        """The coupler's computed filter table as the group addresses it routes, in address
        order, each with its name and data type; None for a device that is no coupler (see
        :meth:`is_coupler`). The same set the download writes into the coupler."""
        device = self.find_device_by_node_id(node_id)
        if device is None or not self.is_coupler(node_id):
            return None
        address = _parse_individual_address(device.individual_address)
        if address is None:
            return None
        routed = self._routed_group_addresses_for(device, address)
        if routed is None:
            return None
        by_raw = {g.raw: g for g in self.group_addresses}
        entries: list[FilterTableEntry] = []
        for raw in routed:
            info = by_raw.get(raw)
            if info is not None:
                entries.append(
                    FilterTableEntry(raw, info.address, info.name, info.datapoint_type)
                )
            else:
                entries.append(
                    FilterTableEntry(raw, _three_level_address(raw), "", None)
                )
        return CouplerFilterTable(device.individual_address, device.name, entries)

    def _coupler_sides(
        self,
        device: Device,
        device_address: int,
        links: dict[int, set[int]] | None = None,
    ) -> tuple[set[int], set[int], int | None] | None:
        """The group addresses linked behind a coupler and in front of it, and the segment it
        feeds for a segment coupler; None for a device that is no coupler (see
        :meth:`_filter_table_for`). ``links`` reuses a prebuilt device→group-address map (see
        :meth:`couplers_needing_download`) instead of reading it again."""
        from xknxeditor.download.filter_table import is_behind, is_coupler_address

        segment_id = self._coupled_segment(device)
        if segment_id is None and not is_coupler_address(device_address):
            return None
        if links is None:
            links = self._all_device_group_addresses()
        segments = self.device_segments() if segment_id is not None else {}
        inside: set[int] = set()
        outside: set[int] = set()
        for dev in (*self.devices, *self.unloaded_devices):
            ia = _parse_individual_address(dev.individual_address)
            if ia is None:
                continue
            behind = (
                segments.get(dev.node_id) == segment_id
                if segment_id is not None
                else is_behind(ia, device_address)
            )
            (inside if behind else outside).update(links.get(ia, ()))
        return inside, outside, segment_id

    def _coupled_segment(self, device: Device) -> int | None:
        """The segment a segment coupler feeds (the one it sits in, never a line's main segment);
        None for any other device."""
        if self._pid is None:
            return None
        segment_id = self.device_segments().get(device.node_id)
        medium = self.segment_medium(segment_id) if segment_id is not None else None
        if medium is None or medium[1]:
            return None
        program = self._svc.device_programs(self._pid).get(device.node_id)
        coupler = self._coupler_device(program)
        return segment_id if coupler is not None and coupler.segment_coupler else None

    def _powerline_communication(
        self, device: Device
    ) -> tuple[int | None, bool, set[tuple[str, int]]]:
        if self._pid is None or device.app is None or not is_powerline(device):
            return None, False, set()
        rows = self._svc.devices(self._pid)
        row = next((r for r in rows if r.id == device.node_id), None)
        if row is None or row.segment is None or row.segment.domain_address is None:
            raise ValueError("Set a Powerline domain address on the device's segment")
        domain = row.segment.domain_address
        repeater = any(
            self._catalog.hardware_is_powerline_repeater(r.hardware2program_ref_id)
            for r in rows
            if r.segment is not None
            and r.segment.medium_type == "MT-1"
            and r.segment.domain_address == domain
            and r.hardware2program_ref_id
        )
        speakers: set[tuple[str, int]] = set()
        from xknxeditor.proj.core.acknowledgements import acknowledges

        for co in row.com_objects:
            for link in co.links:
                ga = link.group_address
                if acknowledges(co, ga):
                    speakers.add(
                        (_qualified_com_object_ref(co, device.app.id), ga.address)
                    )
        return domain, repeater, speakers

    def _coupler_pass_through(
        self, coupler_address: int, segment_id: int | None = None
    ) -> tuple[list[int], list[int]]:
        """``(unfiltered, additional)`` pass-through addresses for a coupler (of the segment
        ``segment_id`` for a segment coupler); empty when unknown."""
        if self._pid is None:
            return [], []
        return self._svc.coupler_pass_through(self._pid, coupler_address, segment_id)

    def _pass_through_of(self, node_ids: Iterable[int]) -> PassThrough:
        """:meth:`_coupler_pass_through` of these couplers, read together."""
        if self._pid is None:
            return {}
        couplers: list[tuple[int, int | None]] = []
        for node_id in node_ids:
            device = self.find_device_by_node_id(node_id)
            address = device and _parse_individual_address(device.individual_address)
            if device is not None and address is not None:
                couplers.append((address, self._coupled_segment(device)))
        return self._svc.coupler_pass_throughs(self._pid, couplers)

    # One guard for all reads: an import must not start between them and leave links out.
    @io_guarded(dict)
    def _all_device_group_addresses(
        self, changed: tuple[int, dict[str, list[int]]] | None = None
    ) -> dict[int, set[int]]:
        """Map every device's raw individual address to the raw group addresses it links (send or
        receive): those of its group objects and those assigned to its bus interfaces (a
        visualisation reached over a tunnelling connection, for example). The coupler filter-table
        computation uses this to decide which addresses cross a coupler (linked both behind it and
        in front of it). A device whose product data is missing counts too: the project has its
        links, and a table without them blocks telegrams the coupler has to route.
        ``changed``: a device (by node id) with the group addresses its bus interfaces would
        have, in place of those it has."""
        if self._pid is None:
            return {}
        # Of all devices together: a large project has hundreds of them, and most have none.
        interfaces = self._svc.all_bus_interface_group_addresses(self._pid)
        if changed is not None:
            interfaces[changed[0]] = changed[1]
        in_use = self._svc.additional_addresses_in_use(self._pid) if interfaces else {}

        def assigned(dev: Device | UnloadedDevice) -> set[int]:
            return _bus_interface_group_addresses(
                dev, interfaces.get(dev.node_id, {}), in_use.get(dev.node_id, ())
            )

        raw_addresses = {ga.id: ga.raw for ga in self.group_addresses}
        devices, without_product_data = self.devices, self.unloaded_devices
        unloaded = {dev.node_id: set[int]() for dev in without_product_data}
        linked: dict[int, set[int]] = {}  # by com object
        for link in self.device_links():
            raw = raw_addresses.get(link.group_address_id)
            if raw is None:
                continue
            if link.device_id in unloaded:
                unloaded[link.device_id].add(raw)
            else:
                linked.setdefault(link.com_object_id, set()).add(raw)
        result: dict[int, set[int]] = {}
        for dev in devices:
            ia = _parse_individual_address(dev.individual_address)
            if ia is None:
                continue
            gas = assigned(dev)
            for co in dev.com_objects:
                if co.db_id is not None:
                    gas |= linked.get(co.db_id, set())
            result[ia] = gas
        for dev in without_product_data:
            ia = _parse_individual_address(dev.individual_address)
            if ia is not None:
                gas = unloaded[dev.node_id] | assigned(dev)
                result[ia] = result.get(ia, set()) | gas
        return result

    @io_guarded(list)
    @revision_cached_by_args
    def bus_interfaces(self, node_id: int) -> list[BusInterfaceInfo]:
        """The bus interfaces the device's application has, in its order, each with the group
        addresses assigned to it; empty for a device without its product data. The Device panel
        reads this every frame."""
        device = self.find_device_by_node_id(node_id)
        if self._pid is None or device is None:
            return []
        assigned = self._svc.bus_interface_group_address_ids(self._pid, node_id)
        by_id = {ga.id: ga for ga in self.group_addresses} if assigned else {}
        additional = {
            info.index: info
            for info in self._svc.additional_addresses(self._pid, node_id)
        }
        return [
            BusInterfaceInfo(
                ref_id=ref,
                access=access,
                index=index,
                address=(device.individual_address or None)
                if index == 0
                else additional[index].address
                if index in additional
                else None,
                name=additional[index].name if index in additional else "",
                group_addresses=[
                    by_id[ga_id] for ga_id in assigned.get(ref, ()) if ga_id in by_id
                ],
            )
            for ref, access, index in _bus_interfaces(device)
        ]

    def group_range_address_ids(self, group_range_id: int) -> list[int]:
        """The ids of the group addresses in a main or middle group now, those of its middle
        groups included, in address order."""
        if self._pid is None:
            return []
        return self._svc.group_range_address_ids(self._pid, group_range_id)

    def change_bus_interface_group_addresses(
        self,
        node_id: int,
        ref_id: str,
        *,
        add: Collection[int] = (),
        remove: Collection[int] = (),
    ) -> set[int] | None:
        """Assign the group addresses ``add`` to a bus interface of the device (a tunnel; see
        :meth:`bus_interfaces`) and take ``remove`` from it. One undo step. Returns the
        devices that need a download because of it: the couplers that do not hold their filter
        table any more (:meth:`couplers_needing_download`), and with KNX Data Secure the devices
        that get the tunnel as a sender or lose it; ``None`` when nothing changed or it was
        refused: a group address with Security ``On`` needs a secured tunnel of a device
        commissioned securely, one in the clear cannot have a group object that requires
        security, and the devices linked to a secured one need room for the tunnel in their
        security tables. ``ValueError`` for a bus interface the device does not have."""
        from xknxeditor.proj import GroupAddressSecurityError

        device = self.find_device_by_node_id(node_id)
        if self._pid is None or device is None:
            return None
        if ref_id not in {ref for ref, _access, _index in _bus_interfaces(device)}:
            raise ValueError(f"The device has no bus interface {ref_id!r}")
        if self._refuse_edit(self._interface_would_unsecure(device, ref_id, add)):
            return None
        with self._io_lock:
            step = functools.partial(
                self._svc.change_bus_interface_group_addresses,
                self._pid,
                node_id,
                ref_id,
                add=add,
                remove=remove,
            )
            if self._step_blocked(step) or (add and self._tables_full(step)):
                return None
            outdated = self.couplers_needing_download()
            try:
                with self.noticing_unsecured(), self.noticing_outgrown():
                    marked = step()
            except GroupAddressSecurityError as exc:
                self._refuse_edit(self._new_place_refused(exc))
                return None
            if marked is None:
                return None
            self._bump(structural=False)
            return marked | (self.couplers_needing_download() - outdated)

    # Guarded as a whole, as the links are read several times. None while the project is busy.
    @io_guarded(lambda: None)
    @revision_cached_by_args
    def coupler_routing(
        self,
        node_id: int,
        ref_id: str,
        add: frozenset[int] = frozenset(),
        remove: frozenset[int] = frozenset(),
    ) -> list[CouplerRouting] | None:
        """How many group addresses each coupler routes (the entries of its
        :meth:`coupler_filter_table`), now and once ``add`` is assigned to the bus interface
        ``ref_id`` of the device and ``remove`` taken from it (see
        :meth:`change_bus_interface_group_addresses`), in the order of their addresses. A
        coupler without its product data is left out, as nobody can tell that it is one. The
        project is not changed, and whether the change would be refused is not checked.
        ``ValueError`` for a bus interface the device does not have."""
        device = self.find_device_by_node_id(node_id)
        if self._pid is None or device is None:
            return []
        if ref_id not in {ref for ref, _access, _index in _bus_interfaces(device)}:
            raise ValueError(f"The device has no bus interface {ref_id!r}")
        before = self._routed_counts()
        after = before
        if before and (add or remove):
            ids = self._svc.bus_interface_group_address_ids(self._pid, node_id)
            ids[ref_id] = [*(set(ids.get(ref_id, ())) - remove | add)]
            raw = {ga.id: ga.raw for ga in self.group_addresses}
            assigned = {
                ref: [raw[ga_id] for ga_id in ga_ids if ga_id in raw]
                for ref, ga_ids in ids.items()
            }
            after = self._count_routed(
                self._all_device_group_addresses((node_id, assigned))
            )
        couplers = [d for d in self.devices if d.node_id in before]
        couplers.sort(
            key=lambda d: _parse_individual_address(d.individual_address) or 0
        )
        return [
            CouplerRouting(
                d.node_id,
                d.individual_address,
                d.name,
                before[d.node_id],
                after[d.node_id],
            )
            for d in couplers
        ]

    @revision_cached
    def _routed_counts(self) -> dict[int, int]:
        """By coupler: how many group addresses it routes now."""
        if not self._coupler_node_ids():
            return {}
        return self._count_routed(self._all_device_group_addresses())

    def _count_routed(self, links: dict[int, set[int]]) -> dict[int, int]:
        """By coupler: how many group addresses it routes with these group addresses of the
        devices (see :meth:`_all_device_group_addresses`)."""
        counts: dict[int, int] = {}
        pass_through = self._pass_through_of(self._coupler_node_ids())
        for node_id in self._coupler_node_ids():
            device = self.find_device_by_node_id(node_id)
            address = device and _parse_individual_address(device.individual_address)
            if device is None or address is None:
                continue
            routed = self._routed_group_addresses_for(
                device, address, links, pass_through
            )
            if routed is not None:
                counts[node_id] = len(routed)
        return counts
