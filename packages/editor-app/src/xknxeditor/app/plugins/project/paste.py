"""Copies of tree elements (Paste Special, a drop with Ctrl held): devices, building parts,
trades, functions, group addresses, middle and main groups, lines and segments, made as the
options of :class:`~xknxeditor.proj.core.paste.PasteOptions` say.

A copy has its source's name and texts. Devices keep their device number in a line where it is
free and get the lowest free one otherwise; the devices of a copied building part go to the
Current Line of their own room, numbered from its lowest free one. A coupler on the main segment
of a line gets 0 when that is free, no other pasted device does. A device copied where there is
no line (a trade, a building part without a Current Line) gets no individual address. Copies of
devices and functions link what the options say (see :class:`_Links`).
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from xknxeditor.app.plugins.project.extended_copy import device_order
from xknxeditor.app.plugins.project.medium_text import medium_error_text
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.space_text import space_error_text
from xknxeditor.proj import ProjectService as CoreService
from xknxeditor.proj.core.addressing import (
    HOLDS_NO_GROUP_ADDRESSES,
    GroupAddressStyle,
    format_ga,
    holds_group_addresses,
    numbered_start,
)
from xknxeditor.proj.core.coupler_rules import PlacementRules
from xknxeditor.proj.core.identity import qualified_com_object_ref
from xknxeditor.proj.core.medium import MAX_LINES, MediumError
from xknxeditor.proj.core.paste import (
    AddressPool,
    Allocation,
    GroupAddressCopy,
    PasteOptions,
    group_base,
    parse_target_range,
    place_in_group,
    place_range,
)
from xknxeditor.proj.core.space_rules import SpaceRuleError, check_child
from xknxeditor.proj.models import (
    Area,
    Base,
    ComObject,
    Device,
    Function,
    FunctionGroupAddress,
    GroupAddress,
    GroupRange,
    Installation,
    Line,
    Segment,
    Space,
    Trade,
    installation_hints,
)

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.extended_copy import ExtendedCopyPlan, GroupRef

# What is pasted, and where (``None``: the top of the Buildings, Trades or Group Addresses).
PasteKind = Literal[
    "device",
    "space",
    "trade",
    "function",
    "group_address",
    "group_range",
    "line",
    "segment",
]
TargetKind = Literal["space", "trade", "segment", "line", "area", "group_range"]

# Makes a device like ``source`` in the segment (None: on no line), with the device number (None:
# none), in the building part; returns its id, None when its application is not known. Raises
# ``MediumError`` when the segment's medium does not suit it.
CopyDevice = Callable[[Device, int | None, int | None, int | None], int | None]
# Lets the plug-in data of the copy (by id) of a device hold the group addresses the copy links:
# by the id of one the source links that of the copy.
CopyGroups = Callable[[Device, int, Mapping[int, int]], None]
# Why a device has no copy, or its copy no line or no individual address: its product data is
# missing, the medium of the line does not suit it, the building part has no Current Line, or the
# line has no free address.
Shortfall = Literal["product_data", "medium", "current_line", "free_address"]
# Told of a device whose copy falls short, once per copy.
OnShortfall = Callable[[Device, Shortfall], None]
# Whether the product data a copy of the device is made with is there.
HasProductData = Callable[[Device], bool]
# What decides where a device of the hardware program (its ref id) may go.
RulesOf = Callable[[str | None], PlacementRules]

# The fields a copy takes over from its source, per kind.
_DEVICE_FIELDS = (
    "description",
    "comment",
    "completion_status",
    "installation_hints",
)
# Device attributes kept verbatim that a copy takes over (not its UniqueId).
_DEVICE_ATTRIBUTES = ("IsRFRetransmitter", "Context")
_FLAGS = (
    "read_flag",
    "write_flag",
    "communication_flag",
    "transmit_flag",
    "update_flag",
    "read_on_init_flag",
)
_COM_OBJECT_FIELDS = (
    *_FLAGS,
    *(f"{flag}_override" for flag in _FLAGS),
    "text_override",
    "function_text_override",
    "description_override",
    "priority",
    "datapoint_type_override",
)
_PARAMETER_FIELDS = ("customized_text", "grant_use_by_customer")
_SPACE_FIELDS = (
    "number",
    "description",
    "comment",
    "completion_status",
    "default_line_id",
    "context",
)
_FUNCTION_FIELDS = (
    "description",
    "comment",
    "number",
    "completion_status",
    "usage_text",
    "implements",
    "default_group_range",
    "context",
)
_TRADE_FIELDS = ("number", "description", "comment", "completion_status", "context")
_GROUP_ADDRESS_FIELDS = ("comment", "description", "datapoint_type", "central")
# What the new group addresses of Extended Copy take over (Security follows once linked; not
# Unfiltered or the key).
_COPIED_GROUP_ADDRESS_FIELDS = (*_GROUP_ADDRESS_FIELDS, "is_global")
_GROUP_RANGE_FIELDS = ("description", "comment", "security_mode")
_LINE_FIELDS = ("description", "comment", "completion_status")
_AREA_FIELDS = ("description", "comment", "completion_status")
_SEGMENT_FIELDS = ("description", "comment", "completion_status")
# The device numbers of a line, the line numbers of an area.
_DEVICE_NUMBERS = range(1, 256)
_LINE_NUMBERS = range(1, MAX_LINES)


_MODELS: dict[PasteKind, type[Base]] = {
    "device": Device,
    "space": Space,
    "trade": Trade,
    "function": Function,
    "group_address": GroupAddress,
    "group_range": GroupRange,
    "line": Line,
    "segment": Segment,
}
_TARGET_MODELS: dict[TargetKind, type[Base]] = {
    "space": Space,
    "trade": Trade,
    "segment": Segment,
    "line": Line,
    "area": Area,
    "group_range": GroupRange,
}
_ALLOWED_TARGETS: dict[PasteKind, tuple[TargetKind, ...]] = {
    "device": ("segment", "space", "trade"),
    "space": ("space",),
    "trade": ("trade",),
    "function": ("space",),
    "group_address": ("group_range",),
    "group_range": ("group_range",),
    "line": ("area",),
    "segment": ("line",),
}


@dataclass(frozen=True)
class PasteTarget:
    """Where copies go: a building part, trade, segment, line, area or group range by id;
    ``element_id`` None for the top of the Buildings, the Trades or the Group Addresses."""

    kind: TargetKind
    element_id: int | None


class PasteError(Exception):
    """A paste refused before anything changed; ``reason`` says why: "group_addresses" (the
    group has too few free group addresses), "group_ranges" (too few free main or middle
    groups), "target_range" (no group to create the group addresses in), "medium" (the
    topology does not allow it, ``medium`` says how), or for an Extended Copy whose losses were
    not accepted "lost_group_addresses" (not every new group address finds an address, the
    copies would not link those), "lost_devices" (on Powerline, a group address a copy would link is too high),
    "lost_product_data" (that of a device is missing, it cannot be copied),
    "lost_segments" (a line has room for no further segment), "lost_lines" or "lost_areas"
    (no line or area number left). "target": the elements may not go there, ``text`` says why."""

    def __init__(
        self, reason: str, medium: MediumError | None = None, text: str = ""
    ) -> None:
        super().__init__(text or (reason if medium is None else str(medium)))
        self.reason = reason
        self.medium = medium
        self.text = text


def paste_error_text(error: PasteError) -> str:
    """What ``error`` tells the user, in the language shown."""
    if error.medium is not None:
        return medium_error_text(error.medium)
    if error.text:
        return error.text
    if error.reason == "group_ranges":
        return S.PASTE_NO_RANGE_ROOM
    if error.reason == "target_range":
        return S.PASTE_NO_TARGET_RANGE
    if error.reason == "lost_group_addresses":
        return S.COPY_LOST_ASSOCIATIONS
    if error.reason == "lost_devices":
        return S.COPY_LOST_DEVICES
    if error.reason == "lost_product_data":
        return S.COPY_LOST_PRODUCT_DATA
    if error.reason == "lost_segments":
        return S.COPY_LOST_SEGMENTS
    if error.reason == "lost_lines":
        return S.COPY_LOST_LINES
    if error.reason == "lost_areas":
        return S.COPY_LOST_AREAS
    return S.PASTE_NO_GA_ROOM


def _values(row: Any, fields: Iterable[str]) -> dict[str, Any]:
    return {name: getattr(row, name) for name in fields}


def _lowest_free(used: set[int], numbers: range) -> int | None:
    return next((n for n in numbers if n not in used), None)


class Paster:
    """Makes the copies of one paste (see the module) through the project service ``core``.
    ``pid`` is the open project, ``installation`` its installation, ``style`` its group
    address style; ``copy_device`` makes a device (see :data:`CopyDevice`), ``copy_groups``
    completes it once it is linked (see :data:`CopyGroups`), ``on_shortfall`` is told of one that
    is missing or has no place on a line (see :data:`OnShortfall`); ``has_product_data`` and
    ``placement_rules`` tell beforehand what becomes of a copy, ``ip_routers`` which devices are
    KNXnet/IP routers."""

    def __init__(
        self,
        core: CoreService,
        pid: str,
        installation: int,
        starts_at_zero: Callable[[Device, int], bool],
        style: GroupAddressStyle,
        copy_device: CopyDevice,
        copy_groups: CopyGroups,
        on_shortfall: OnShortfall,
        has_product_data: HasProductData,
        placement_rules: RulesOf,
        ip_routers: Callable[[], set[int]],
    ) -> None:
        self._core = core
        self._pid = pid
        self._installation = installation
        # Whether a copy of a device gets the number 0 on a segment while that is free.
        self._starts_at_zero = starts_at_zero
        self._style = style
        self._copy_device = copy_device
        self._copy_groups = copy_groups
        self._on_shortfall = on_shortfall
        self.has_product_data = has_product_data
        self.placement_rules = placement_rules
        self.ip_routers = ip_routers

    @functools.cached_property
    def _early_flags(self) -> dict[int, set[str]]:
        """Read once per paste: it goes through the history."""
        return self._core.com_object_flags_set(self._pid)

    # -- reading --------------------------------------------------------------------------------

    @property
    def style(self) -> GroupAddressStyle:
        return self._style

    def row[T: Base](self, model: type[T], row_id: int) -> T:
        """The stored row ``row_id`` of ``model``; raises ``KeyError`` when there is none."""
        row = self._core.row(self._pid, model, row_id)
        if row is None:
            raise KeyError(f"No {model.__name__} with id {row_id}")
        return row

    def _set(self, kind: str, row_id: int, values: dict[str, Any]) -> None:
        self._core.set_fields(self._pid, [[kind, row_id, values]])

    # -- the target group of new group addresses -----------------------------------------------

    def target_range(self, options: PasteOptions, *, create: bool) -> int | None:
        """The group new group addresses go to: the range picked (free style) or the middle or
        main group typed, made first with ``create`` when it does not exist yet. None when
        there is none."""
        if self._style is GroupAddressStyle.FREE:
            return options.target_range_id
        window = parse_target_range(options.target_range, self._style)
        if window is None:
            return None
        first = window[0]
        main_number = first >> 11
        mains = self._core.root_group_ranges(self._pid, self._installation)
        main = next((r for r in mains if r.range_start >> 11 == main_number), None)
        if self._style is GroupAddressStyle.TWO_LEVEL:
            if main is not None:
                return main.id
            if not create:
                return None
            return self._core.create_group_range(
                self._pid, self._installation, None, "", number=main_number
            )
        middle_number = (first >> 8) & 0x7
        if main is not None:
            middle = next(
                (
                    r
                    for r in main.children
                    if (r.range_start >> 8) & 0x7 == middle_number
                ),
                None,
            )
            if middle is not None:
                return middle.id
        if not create:
            return None
        main_id = (
            main.id
            if main is not None
            else self._core.create_group_range(
                self._pid, self._installation, None, "", number=main_number
            )
        )
        if main_id is None:
            return None
        return self._core.create_group_range(
            self._pid, self._installation, main_id, "", number=middle_number
        )

    def address_pool(
        self, group_range: GroupRange, options: PasteOptions
    ) -> AddressPool:
        """The free addresses of ``group_range`` (any group address of the installation in
        them counts as taken), given out as ``options`` say."""
        base = group_base(group_range.range_start, self._style)
        used = self._core.used_group_addresses(self._pid, self._installation)
        return AddressPool(
            base,
            group_range.range_end,
            used,
            options.allocation,
            start_with=options.start_with,
            offset=options.offset,
            base=base,
        )

    def new_group_address(
        self,
        source: GroupAddress,
        group_range: GroupRange,
        address: int,
        *,
        fields: Sequence[str] = _GROUP_ADDRESS_FIELDS,
        name: str | None = None,
    ) -> int:
        """A copy of ``source`` at ``address`` in ``group_range``, named ``name`` (default: as
        ``source``)."""
        ga_id = self._core.create_group_address_in(
            self._pid,
            group_range.id,
            address,
            source.name if name is None else name,
        )
        self._set("group_address", ga_id, _values(source, fields))
        return ga_id

    def copy_security(self, source: GroupAddress, ga_id: int) -> None:
        """``source``'s own Security on its copy, when it can have it (a secured group address
        needs the project password and securely commissioned devices)."""
        if source.security_mode in (None, "Auto"):
            return
        try:
            self._core.set_group_address_security(
                self._pid, ga_id, source.security_mode
            )
        except (ValueError, KeyError):
            return  # e.g. no project password: the copy keeps the default Security

    # -- naming ---------------------------------------------------------------------------------

    def label(self, kind: PasteKind, ids: Sequence[int], target: PasteTarget) -> str:
        """How the history names a paste of the elements (or copies) ``ids`` to ``target``."""
        where = self.target_name(target)
        if len(ids) == 1:
            name = self.name(self.row(_MODELS[kind], ids[0]))
            return S.HISTORY_EV_COPIED.format(name=name, target=where)
        if kind == "group_range" and self._style is GroupAddressStyle.FREE:
            text = S.HISTORY_EV_COPIED_GROUP_RANGES
        elif kind == "group_range":
            main = self.row(GroupRange, ids[0]).parent_id is None
            text = (
                S.HISTORY_EV_COPIED_MAIN_GROUPS
                if main
                else S.HISTORY_EV_COPIED_MIDDLE_GROUPS
            )
        else:
            text = {
                "device": S.HISTORY_EV_COPIED_DEVICES,
                "space": S.HISTORY_EV_COPIED_SPACES,
                "trade": S.HISTORY_EV_COPIED_TRADES,
                "function": S.HISTORY_EV_COPIED_FUNCTIONS,
                "group_address": S.HISTORY_EV_COPIED_GROUP_ADDRESSES,
                "line": S.HISTORY_EV_COPIED_LINES,
                "segment": S.HISTORY_EV_COPIED_SEGMENTS,
            }[kind]
        return text(len(ids)).format(count=len(ids), target=where)

    def names(self, kind: PasteKind, ids: Sequence[int]) -> list[str]:
        """The names of the elements ``ids`` of ``kind``."""
        return [self.name(self.row(_MODELS[kind], ident)) for ident in ids]

    def name(self, row: Base) -> str:
        """The name of an element as its tree shows it."""
        if isinstance(row, Device):
            return row.name or row.product_name
        if isinstance(row, GroupAddress):
            return f"{format_ga(row.address, self._style)} {row.name}".strip()
        if isinstance(row, Line):
            return row.name or f"{row.area.address}.{row.address}"
        if isinstance(row, Segment):
            return row.name or self.name(row.line)
        if isinstance(row, Area):
            return row.name or str(row.address)
        return str(getattr(row, "name", ""))

    def target_name(self, target: PasteTarget) -> str:
        """The name of the place copies go to."""
        if target.element_id is None:
            if target.kind == "space":
                return S.SPACES_ROOT_BUILDINGS
            if target.kind == "trade":
                return S.SPACES_ROOT_TRADES
            return S.PANEL_GROUP_ADDRESSES
        return self.name(self.row(_TARGET_MODELS[target.kind], target.element_id))

    # -- pasting --------------------------------------------------------------------------------

    def paste(
        self,
        kind: PasteKind,
        ids: Sequence[int],
        target: PasteTarget,
        options: PasteOptions,
    ) -> list[int]:
        """Make ``options.count`` copies of each element ``ids`` of ``kind`` in ``target``; the
        ids of the copies. Raises ``PasteError`` when the paste cannot be made (nothing is
        changed then)."""
        self._check_target(kind, ids, target)
        count = max(1, options.count)
        if kind == "device":
            return self._paste_devices(ids, target, options, count)
        if kind == "space":
            return self._paste_spaces(ids, target.element_id, options, count)
        if kind == "trade":
            return self._paste_trades(ids, target.element_id, options, count)
        if kind == "function":
            assert target.element_id is not None
            return self._paste_functions(ids, target.element_id, options, count)
        if kind == "group_address":
            assert target.element_id is not None
            return self._paste_group_addresses(ids, target.element_id, options, count)
        if kind == "group_range":
            return self._paste_group_ranges(ids, target.element_id, options, count)
        if kind == "line":
            assert target.element_id is not None
            return self._paste_lines(ids, target.element_id, options, count)
        assert target.element_id is not None
        return self._paste_segments(ids, target.element_id, options, count)

    def _check_target(
        self, kind: PasteKind, ids: Sequence[int], target: PasteTarget
    ) -> None:
        """Raise ``PasteError`` when the elements ``ids`` may not go into ``target``: a target
        kind that does not fit what is pasted, a building part, a trade or a group into itself
        or one below it (its copy would be copied again without end), a building part where its
        type may not go, a group on a level that is not its own, group addresses into a group of a
        level that holds none, or without a target where one is needed."""
        allowed = _ALLOWED_TARGETS[kind]
        if target.kind not in allowed:
            what = f"a {kind.replace('_', ' ')}"
            where_label = target.kind.replace("_", " ")
            where = f"{'an' if where_label[0] in 'aeiou' else 'a'} {where_label}"
            choices = (
                f"{', '.join(allowed[:-1])} or {allowed[-1]}"
                if len(allowed) > 1
                else ", ".join(allowed)
            )
            hint = (
                " (use its main segment)"
                if kind == "device" and target.kind == "line"
                else ""
            )
            raise PasteError(
                "target",
                text=f"{what} cannot go into {where}{hint}: pass target_kind {choices}",
            )
        if target.element_id is None and kind in (
            "device",
            "function",
            "group_address",
            "line",
            "segment",
        ):
            place = target.kind.replace("_", " ")
            raise PasteError("target", text=f"no {place} to paste into: pass its id")
        if kind == "space":
            into = self._ancestry(Space, target.element_id)
            for source in (self.row(Space, ident) for ident in ids):
                try:
                    if source in into:
                        raise SpaceRuleError("target_is_child")
                    check_child(into[0].space_type if into else None, source.space_type)
                except SpaceRuleError as exc:
                    raise PasteError("target", text=space_error_text(exc)) from exc
        elif kind == "trade":
            if set(ids) & {
                trade.id for trade in self._ancestry(Trade, target.element_id)
            }:
                raise PasteError(
                    "target",
                    text="cannot paste a trade into itself or a trade below it",
                )
        elif kind == "group_address":
            assert target.element_id is not None
            group = self.row(GroupRange, target.element_id)
            if not holds_group_addresses(self._style, main=group.parent_id is None):
                raise PasteError("target", text=HOLDS_NO_GROUP_ADDRESSES)
        elif kind == "group_range":
            into = self._ancestry(GroupRange, target.element_id)
            if set(ids) & {group.id for group in into}:
                raise PasteError("target", text=S.GROUP_MOVE_INTO_ITSELF)
            if self._style is not GroupAddressStyle.FREE and (
                len(into) > 1
                or any(
                    (self.row(GroupRange, ident).parent_id is None) == bool(into)
                    for ident in ids
                )
            ):
                raise PasteError(
                    "target", text="only a middle group goes below a main group"
                )

    def _ancestry[T: (Space, Trade, GroupRange)](
        self, model: type[T], ident: int | None
    ) -> list[T]:
        """The element ``ident`` and those above it, from the inside out; none for the top."""
        node = self.row(model, ident) if ident is not None else None
        found: list[T] = []
        while node is not None:
            found.append(node)
            node = node.parent
        return found

    # -- devices --------------------------------------------------------------------------------

    def _device_place(self, target: PasteTarget) -> tuple[int | None, int | None]:
        """The segment and building part a device copied to ``target`` goes to (segment None:
        none, the copy then has no individual address)."""
        if target.kind == "segment":
            return target.element_id, None
        if target.kind == "space" and target.element_id is not None:
            return (
                self._core.current_line_segment(self._pid, target.element_id),
                target.element_id,
            )
        return None, None

    def _paste_devices(
        self,
        ids: Sequence[int],
        target: PasteTarget,
        options: PasteOptions,
        count: int,
    ) -> list[int]:
        sources = sorted((self.row(Device, ident) for ident in ids), key=device_order)
        links = _Links(self, options, count, self._device_addresses(sources))
        segment_id, space_id = self._device_place(target)
        created: list[int] = []
        for _ in range(count):
            links.next_copy()
            for source in sources:
                number = (
                    self._new_number(source, segment_id, keep=True)
                    if segment_id is not None
                    else None
                )
                new_id = self._told_copy(
                    source,
                    segment_id,
                    number,
                    space_id,
                    links,
                    needs_line=target.kind != "trade",
                )
                if new_id is None:
                    continue
                if target.kind == "trade" and target.element_id is not None:
                    self._core.add_trade_device(self._pid, target.element_id, new_id)
                created.append(new_id)
        return created

    # -- Extended Copy (see :mod:`.extended_copy`) ---------------------------------------------

    def used_group_addresses(self) -> set[int]:
        """The group addresses the installation has, as numbers."""
        return self._core.used_group_addresses(self._pid, self._installation)

    def root_group_ranges(self) -> list[GroupRange]:
        """The installation's main groups (top ranges), by their start."""
        return self._core.root_group_ranges(self._pid, self._installation)

    def line_numbers_in_use(self, line_id: int) -> set[int]:
        """The device numbers the line uses."""
        return self._core.line_numbers_in_use(self._pid, line_id)

    def group_addresses_of_devices(
        self, device_ids: Iterable[int]
    ) -> dict[int, set[int]]:
        """The ids of the group addresses each of the devices links (only those with links)."""
        return self._core.group_addresses_of_devices(self._pid, device_ids)

    def installation(self) -> Installation:
        """The installation copies are made in."""
        return self._core.topology(self._pid, self._installation)

    def copy_planned(self, plan: ExtendedCopyPlan) -> list[int]:
        """Make what ``plan`` says: its new areas, lines and segments (with the texts and
        medium of their source), building parts, trades, main and middle groups or free-style
        ranges, group addresses (with the name, texts, Central, Global, datapoint type and
        Security of their source), device copies (in their building part and trade, linked as
        the plan says) and functions; the ids of the copies of the elements copied (devices,
        building parts, trades, areas, lines, segments, groups or group addresses)."""
        made = _Made()
        self._make_topology(plan, made)
        self._make_containers(plan, made)
        self._make_groups(plan, made)
        ga_ids: dict[int, int] = {}
        fresh: list[tuple[GroupAddress, int]] = []
        for index, planned_ga in enumerate(plan.group_addresses):
            if planned_ga.address is None or planned_ga.group is None:
                continue
            group_id = made.group(planned_ga.group)
            if group_id is None:
                continue
            source_ga = self.row(GroupAddress, planned_ga.source_id)
            ga_id = self.new_group_address(
                source_ga,
                self.row(GroupRange, group_id),
                planned_ga.address,
                fields=_COPIED_GROUP_ADDRESS_FIELDS,
                name=planned_ga.name,
            )
            ga_ids[index] = ga_id
            fresh.append((source_ga, ga_id))
        links = _PlannedLinks(self, plan, ga_ids)
        devices: list[int] = []
        for device in plan.devices:
            if device.lost:
                continue
            links.copy = device.copy
            source = self.row(Device, device.source_id)
            segment_id = (
                None if device.segment is None else made.segment(device.segment)
            )
            space_id = None if device.space is None else made.space(device.space)
            new_id = self._device_copy(
                source,
                segment_id,
                device.number if segment_id is not None else None,
                space_id,
                links,
            )
            if new_id is None:
                continue
            self._set(
                "device",
                new_id,
                {"name": device.name, "description": device.description},
            )
            trade_id = None if device.trade is None else made.trade(device.trade)
            if trade_id is not None:
                self._core.add_trade_device(self._pid, trade_id, new_id)
            devices.append(new_id)
        self._make_functions(plan, made, ga_ids)
        # Secured once the copies link them.
        for source_ga, ga_id in fresh:
            self.copy_security(source_ga, ga_id)
        return self._copied(plan, made, devices, ga_ids)

    def _copied(
        self,
        plan: ExtendedCopyPlan,
        made: _Made,
        devices: list[int],
        gas: dict[int, int],
    ) -> list[int]:
        """The ids of the copies of the elements ``plan`` copies."""
        from xknxeditor.app.plugins.project.extended_copy import SourceKind

        kind = plan.source
        if kind is SourceKind.DEVICES:
            return devices
        if kind is SourceKind.GROUP_ADDRESSES:
            return list(gas.values())
        lists: dict[SourceKind, tuple[list[Any], dict[int, int]]] = {
            SourceKind.BUILDING_PARTS: (plan.spaces, made.spaces),
            SourceKind.TRADES: (plan.trades, made.trades),
            SourceKind.AREAS: (plan.areas, made.areas),
            SourceKind.LINES: (plan.lines, made.lines),
            SourceKind.SEGMENTS: (plan.segments, made.segments),
            SourceKind.GROUP_RANGES: (plan.ranges, made.ranges),
        }
        planned, ids = lists[kind]

        def outermost(item: Any) -> bool:
            # Not inside the copy of another source (copied with it).
            above = getattr(item, "parent", None)
            return (
                above is None
                or above[0] == "existing"
                or planned[above[1]].source_id not in plan.source_ids
            )

        return [
            ids[index]
            for index, item in enumerate(planned)
            if index in ids
            and item.source_id in plan.source_ids
            and outermost(item)
            and not getattr(item, "reused", False)
        ]

    def _make_topology(self, plan: ExtendedCopyPlan, made: _Made) -> None:
        """The plan's new areas, lines and segments."""
        for index, area in enumerate(plan.areas):
            if area.lost or area.number is None:
                continue
            source = self.row(Area, area.source_id)
            made.areas[index] = self._core.create_area(
                self._pid, self._installation, area.number, area.name
            )
            self._set("area", made.areas[index], _values(source, _AREA_FIELDS))
        for index, line in enumerate(plan.lines):
            area_id = None if line.area is None else made.area(line.area)
            if line.lost or line.number is None or area_id is None:
                continue
            source = self.row(Line, line.source_id)
            main = min(source.segments, key=lambda s: (s.number, s.id))
            line_id = self._core.create_line(
                self._pid, area_id, line.number, line.name, medium_type=main.medium_type
            )
            self._set("line", line_id, _values(source, _LINE_FIELDS))
            made.lines[index] = line_id
        for index, segment in enumerate(plan.segments):
            line_id = None if segment.line is None else made.line(segment.line)
            if segment.lost or line_id is None:
                continue
            source = self.row(Segment, segment.source_id)
            if segment.main:
                segment_id = self._line_segment(line_id)
                self._set("segment", segment_id, {"name": segment.name})
            else:
                try:
                    segment_id = self._core.add_segment(
                        self._pid,
                        line_id,
                        medium_type=source.medium_type,
                        name=segment.name,
                    )
                except MediumError:
                    continue
            self._set("segment", segment_id, _values(source, _SEGMENT_FIELDS))
            made.segments[index] = segment_id

    def _make_containers(self, plan: ExtendedCopyPlan, made: _Made) -> None:
        """The plan's new building parts and trades."""
        for index, space in enumerate(plan.spaces):
            source = self.row(Space, space.source_id)
            parent = None if space.parent is None else made.space(space.parent)
            made.spaces[index] = self._core.create_space(
                self._pid,
                self._installation,
                source.space_type,
                space.name,
                parent,
                usage=source.usage,
                usage_text=source.usage_text,
            )
            self._set("space", made.spaces[index], _values(source, _SPACE_FIELDS))
        for index, trade in enumerate(plan.trades):
            source = self.row(Trade, trade.source_id)
            parent = None if trade.parent is None else made.trade(trade.parent)
            made.trades[index] = self._core.create_trade(
                self._pid, self._installation, trade.name, parent
            )
            self._set("trade", made.trades[index], _values(source, _TRADE_FIELDS))

    def _make_groups(self, plan: ExtendedCopyPlan, made: _Made) -> None:
        """The plan's new main and middle groups and free-style ranges (these with what is in
        them)."""
        for index, planned in enumerate(plan.ranges):
            if planned.lost or planned.reused:
                continue
            parent_id = None if planned.parent is None else made.group(planned.parent)
            if planned.parent is not None and parent_id is None:
                continue
            source_range = self.row(GroupRange, planned.source_id)
            if planned.level == "free":
                # What is in it is planned on its own.
                made.ranges[index] = self._core.create_free_group_range(
                    self._pid,
                    self._installation,
                    parent_id,
                    planned.name,
                    planned.base,
                    planned.end,
                )
                self._set(
                    "group_range",
                    made.ranges[index],
                    _values(source_range, _GROUP_RANGE_FIELDS),
                )
                continue
            if planned.number is None:
                continue
            new_id = self._core.create_group_range(
                self._pid,
                self._installation,
                parent_id,
                planned.name,
                number=planned.number,
            )
            if new_id is None:
                continue
            self._set("group_range", new_id, _values(source_range, _GROUP_RANGE_FIELDS))
            made.ranges[index] = new_id

    def _make_functions(
        self, plan: ExtendedCopyPlan, made: _Made, ga_ids: dict[int, int]
    ) -> None:
        """The plan's functions in their building parts, linking what the plan says."""
        for planned in plan.functions:
            space_id = made.space(planned.space)
            if space_id is None:
                continue
            source = self.row(Function, planned.source_id)
            new_id = self._core.create_function(
                self._pid, space_id, source.function_type, planned.name
            )
            self._set("function", new_id, _values(source, _FUNCTION_FIELDS))
            references = {ref.id: ref for ref in source.group_addresses}
            for ident, name in planned.links:
                reference = references[ident]
                ref = plan.function_link(planned.copy, reference.group_address_id)
                if ref is None:
                    continue
                ga_id = ref[1] if ref[0] == "existing" else ga_ids.get(ref[1])
                if ga_id is None:
                    continue
                self._add_function_link(new_id, ga_id, reference, name)

    def _kept_number(self, source: Device, segment_id: int) -> int | None:
        """The source's device number in the segment's line when it is free there, else the
        lowest free one; None when the line is full."""
        line_id = self.row(Segment, segment_id).line_id
        used = self._core.line_numbers_in_use(self._pid, line_id)
        if source.address is not None and source.address not in used:
            return source.address
        return _lowest_free(used, _DEVICE_NUMBERS)

    def _new_number(
        self, source: Device, segment_id: int, *, keep: bool = False
    ) -> int | None:
        """The device number of a copy of ``source`` in the segment's line: 0 for a coupler on
        the main segment when it is free, else the source's own (``keep``) when that is free, else the
        lowest free one; None when the line is full."""
        line_id = self.row(Segment, segment_id).line_id
        used = self._core.line_numbers_in_use(self._pid, line_id)
        if 0 not in used and self._starts_at_zero(source, segment_id):
            return 0
        if keep and source.address and source.address not in used:
            return source.address
        return _lowest_free(used, _DEVICE_NUMBERS)

    def _device_copy(
        self,
        source: Device,
        segment_id: int | None,
        number: int | None,
        space_id: int | None,
        links: _Links,
    ) -> int | None:
        """A copy of ``source`` in the segment with the number (segment None: on no line, also
        when the segment's medium does not suit it, which is told), with its fields, group
        objects and links."""
        misplaced = False
        try:
            new_id = self._copy_device(source, segment_id, number, space_id)
        except MediumError:
            misplaced = True
            new_id = self._copy_device(source, None, None, space_id)
        if new_id is None:
            return None
        if misplaced:
            self._on_shortfall(source, "medium")
        copy = self.row(Device, new_id)
        self._core.set_fields(
            self._pid,
            [
                device_row(copy, device_texts(source), device_attributes(source)),
                *object_setting_rows(source, copy, self._early_flags),
            ],
        )
        # By the group address the source links, which the copy may link another one for.
        wanted = [
            (link.group_address_id, (target.id, ga_id, link.is_sending))
            for origin, target in pair_objects(source, copy)
            for link in sorted(origin.links, key=lambda link: not link.is_sending)
            if (ga_id := links.target(link.group_address_id)) is not None
        ]
        made = self._core.link_com_objects(self._pid, [link for _, link in wanted])
        # Without the refused ones, e.g. to a secured group address.
        targets = {
            source_ga: ga_id
            for (source_ga, (_, ga_id, _)), link_id in zip(wanted, made, strict=True)
            if link_id is not None
        }
        self._copy_groups(source, new_id, targets)
        links.secure_new()
        return new_id

    def _told_copy(
        self,
        source: Device,
        segment_id: int | None,
        number: int | None,
        space_id: int | None,
        links: _Links,
        *,
        needs_line: bool = True,
    ) -> int | None:
        """:meth:`_device_copy`, telling when there is no copy, or it has no line or no individual
        address (``needs_line`` False: it is not meant to have them)."""
        new_id = self._device_copy(source, segment_id, number, space_id, links)
        if new_id is None:
            self._on_shortfall(source, "product_data")
        elif needs_line and segment_id is None:
            self._on_shortfall(source, "current_line")
        elif (
            needs_line
            and number is None
            # Else on no line because of its medium: told already.
            and self.row(Device, new_id).segment_id is not None
        ):
            self._on_shortfall(source, "free_address")
        return new_id

    @staticmethod
    def _device_addresses(devices: Iterable[Device]) -> list[int]:
        """The group addresses the devices' group objects link."""
        return [
            link.group_address_id
            for device in devices
            for co in device.com_objects
            for link in co.links
        ]

    # -- building parts and functions ------------------------------------------------------------

    def _paste_spaces(
        self,
        ids: Sequence[int],
        parent_id: int | None,
        options: PasteOptions,
        count: int,
    ) -> list[int]:
        sources = [self.row(Space, ident) for ident in ids]
        devices = [device for space in sources for device in _space_devices(space)]
        functions = [fn for space in sources for fn in _space_functions(space)]
        links = _Links(
            self,
            options,
            count,
            self._device_addresses(devices) + _function_addresses(functions),
        )
        created: list[int] = []
        for _ in range(count):
            links.next_copy()
            for source in sources:
                new_id = self._space_copy(source, parent_id, links)
                created.append(new_id)
                self._place_devices(source, new_id, links)
        return created

    def _line_segment(self, line_id: int) -> int:
        line = self.row(Line, line_id)
        return min(line.segments, key=lambda s: (s.number, s.id)).id

    def _space_copy(self, source: Space, parent_id: int | None, links: _Links) -> int:
        """A copy of ``source`` (with its functions and the building parts below it, not yet
        their devices) below ``parent_id``."""
        new_id = self._core.create_space(
            self._pid,
            self._installation,
            source.space_type,
            source.name,
            parent_id,
            usage=source.usage,
            usage_text=source.usage_text,
        )
        self._set("space", new_id, _values(source, _SPACE_FIELDS))
        for function in sorted(source.functions, key=lambda f: (f.order, f.id)):
            self._function_copy(function, new_id, links)
        for child in sorted(source.children, key=lambda s: (s.order, s.id)):
            self._space_copy(child, new_id, links)
        return new_id

    def _place_devices(self, source: Space, copy_id: int, links: _Links) -> None:
        """Copies of the devices of ``source`` and the building parts below it into the
        matching parts of its copy ``copy_id``, each on the Current Line of its part (as a
        device added there: the part's own, else that of the nearest part above it), numbered
        from the lowest free number of that line (a coupler 0) in the order of their individual
        addresses."""
        copies: dict[int, int] = {}

        def match(origin: Space, copy: Space) -> None:
            copies[origin.id] = copy.id
            mine = sorted(copy.children, key=lambda s: (s.order, s.id))
            theirs = sorted(origin.children, key=lambda s: (s.order, s.id))
            for child, child_copy in zip(theirs, mine, strict=False):
                match(child, child_copy)

        match(source, self.row(Space, copy_id))
        # The copied parts have the Current Lines of their sources.
        segments = {
            origin: self._core.current_line_segment(self._pid, copy)
            for origin, copy in copies.items()
        }
        for device in sorted(_space_devices(source), key=device_order):
            assert device.space_id is not None
            segment_id = segments[device.space_id]
            number = (
                self._new_number(device, segment_id) if segment_id is not None else None
            )
            self._told_copy(device, segment_id, number, copies[device.space_id], links)

    def _paste_functions(
        self,
        ids: Sequence[int],
        space_id: int,
        options: PasteOptions,
        count: int,
    ) -> list[int]:
        sources = [self.row(Function, ident) for ident in ids]
        links = _Links(
            self, options, count, _function_addresses(sources), for_functions=True
        )
        created: list[int] = []
        for _ in range(count):
            links.next_copy()
            created += [self._function_copy(f, space_id, links) for f in sources]
        return created

    def _function_copy(self, source: Function, space_id: int, links: _Links) -> int:
        new_id = self._core.create_function(
            self._pid, space_id, source.function_type, source.name
        )
        self._set("function", new_id, _values(source, _FUNCTION_FIELDS))
        for reference in source.group_addresses:
            ga_id = links.target(reference.group_address_id)
            if ga_id is not None:
                self._add_function_link(new_id, ga_id, reference, reference.name)
        return new_id

    def _add_function_link(
        self,
        function_id: int,
        group_address_id: int,
        reference: FunctionGroupAddress,
        name: str,
    ) -> None:
        """Link the group address to the function as ``reference`` does, named ``name``
        and with the reference's context."""
        link_id = self._core.add_function_group_address(
            self._pid, function_id, group_address_id, reference.role
        )
        self._set(
            "function_group_address",
            link_id,
            {"name": name, "context": reference.context},
        )

    # -- trades ---------------------------------------------------------------------------------

    def _paste_trades(
        self,
        ids: Sequence[int],
        parent_id: int | None,
        options: PasteOptions,
        count: int,
    ) -> list[int]:
        sources = [self.row(Trade, ident) for ident in ids]
        devices = [link.device for trade in sources for link in _trade_links(trade)]
        links = _Links(self, options, count, self._device_addresses(devices))
        created: list[int] = []
        for _ in range(count):
            links.next_copy()
            created += [self._trade_copy(t, parent_id, links) for t in sources]
        return created

    def _trade_copy(self, source: Trade, parent_id: int | None, links: _Links) -> int:
        """A copy of ``source`` with the trades below it and copies of their devices (without
        individual addresses)."""
        new_id = self._core.create_trade(
            self._pid, self._installation, source.name, parent_id
        )
        self._set("trade", new_id, _values(source, _TRADE_FIELDS))
        for child in sorted(source.children, key=lambda t: (t.order, t.id)):
            self._trade_copy(child, new_id, links)
        for device in sorted(
            (link.device for link in source.devices), key=device_order
        ):
            copy = self._told_copy(device, None, None, None, links, needs_line=False)
            if copy is not None:
                self._core.add_trade_device(self._pid, new_id, copy)
        return new_id

    # -- group addresses and groups -------------------------------------------------------------

    def _paste_group_addresses(
        self,
        ids: Sequence[int],
        range_id: int,
        options: PasteOptions,
        count: int,
    ) -> list[int]:
        target = self.row(GroupRange, range_id)
        pool = self.address_pool(target, options)
        if pool.room() < len(ids) * count:
            raise PasteError("group_addresses")
        sources = sorted(
            (self.row(GroupAddress, ident) for ident in ids), key=lambda ga: ga.address
        )
        created: list[int] = []
        for _ in range(count):
            for source in sources:
                address = pool.take(
                    place_in_group(
                        source.address, source.group_range.range_start, self._style
                    )
                )
                if address is None:
                    continue
                ga_id = self.new_group_address(source, target, address)
                self.copy_security(source, ga_id)
                created.append(ga_id)
        return created

    def _paste_group_ranges(
        self,
        ids: Sequence[int],
        parent_id: int | None,
        options: PasteOptions,
        count: int,
    ) -> list[int]:
        """Copies of middle groups below the main group ``parent_id``, or of main groups
        (``parent_id`` None); their group addresses keep their place in the group, the middle
        groups of a main group their number. A group whose first group address would become
        0/0/0 does not get the number 0, as when it is moved. Free style ranges see
        :meth:`_paste_free_ranges`."""
        sources = [self.row(GroupRange, ident) for ident in ids]
        if self._style is GroupAddressStyle.FREE:
            return self._paste_free_ranges(sources, parent_id, options, count)
        if parent_id is None:
            used = {
                r.range_start >> 11
                for r in self._core.root_group_ranges(self._pid, self._installation)
            }
            numbers = range(32)
            zero_reserved = True
        else:
            parent = self.row(GroupRange, parent_id)
            zero_reserved = numbered_start(parent.range_start) == 0
            used = {(r.range_start >> 8) & 0x7 for r in parent.children}
            numbers = range(8)
        pool = AddressPool(
            numbers.start,
            numbers.stop - 1,
            used,
            options.allocation,
            start_with=options.start_with,
            offset=options.offset,
            base=0,
            skip_zero=False,
        )
        # The first group address of each group that cannot have the number 0, by its id.
        firsts = {
            source.id: first
            for source in sources
            if zero_reserved and (first := self._first_address(source)) is not None
        }
        others = len(firsts) * count  # copies still to come that cannot have it
        if pool.room() < len(sources) * count:
            raise PasteError("group_ranges")
        if pool.room(zero=False) < others:
            first = next(iter(firsts.values()))
            raise PasteError(
                "group_ranges",
                text=S.GROUP_NUMBER_RESERVED.format(
                    address=format_ga(first, self._style),
                    reserved=format_ga(0, self._style),
                ),
            )
        addresses = self._core.used_group_addresses(self._pid, self._installation)
        created: list[int] = []
        for _ in range(count):
            for source in sources:
                own = (
                    source.range_start >> 11
                    if parent_id is None
                    else (source.range_start >> 8) & 0x7
                )
                if source.id in firsts:
                    others -= 1
                number = pool.take(own, zero=source.id not in firsts, others=others)
                if number is None:
                    continue
                new_id = self._range_copy(source, parent_id, number, addresses)
                if new_id is not None:
                    created.append(new_id)
        return created

    def _first_address(self, source: GroupRange) -> int | None:
        """The address the group ``source`` starts with (x/0/0 of a main group, x/y/0 of a middle
        group), when it or a middle group in it has that group address."""
        first = group_base(source.range_start, self._style)
        groups = (source, *source.children)
        held = any(ga.address == first for g in groups for ga in g.group_addresses)
        return first if held else None

    def _paste_free_ranges(
        self,
        sources: Sequence[GroupRange],
        parent_id: int | None,
        options: PasteOptions,
        count: int,
    ) -> list[int]:
        """Copies of Free style ranges in the range ``parent_id`` (None: at the top), each as
        large as its source, placed beside the ranges there as "Generate Addresses" says (an
        offset counts from where the source starts); the ranges and group addresses in them
        keep their place in the copy, a group address whose address is taken is left out."""
        if parent_id is None:
            low, high = 1, 0xFFFF
            siblings = self._core.root_group_ranges(self._pid, self._installation)
        else:
            parent = self.row(GroupRange, parent_id)
            # A range can start at 0, but no group address is there.
            low, high = max(1, parent.range_start), parent.range_end
            siblings = list(parent.children)
        taken = [(r.range_start, r.range_end) for r in siblings]
        # Every copy's place first: nothing is made when one does not fit.
        places: list[tuple[GroupRange, int]] = []
        for _ in range(count):
            for source in sources:
                size = source.range_end - source.range_start + 1
                allocation, start_with = options.allocation, options.start_with
                if allocation is Allocation.OFFSET:
                    allocation = Allocation.START_WITH
                    start_with = source.range_start + options.offset
                start = place_range(low, high, taken, size, allocation, start_with)
                if start is None:
                    raise PasteError("group_ranges")
                places.append((source, start))
                taken.append((start, start + size - 1))
        used = self._core.used_group_addresses(self._pid, self._installation)
        return [
            self._free_range_copy(source, parent_id, start, used)
            for source, start in places
        ]

    def _free_range_copy(
        self, source: GroupRange, parent_id: int | None, start: int, used: set[int]
    ) -> int:
        """A copy of the Free style range ``source`` starting at ``start`` below
        ``parent_id``, with copies of its ranges and group addresses at the same place in it
        (but not on an address in ``used``, which gets those it takes)."""
        offset = start - source.range_start
        new_id = self._core.create_free_group_range(
            self._pid,
            self._installation,
            parent_id,
            source.name,
            start,
            source.range_end + offset,
        )
        self._set("group_range", new_id, _values(source, _GROUP_RANGE_FIELDS))
        copy = self.row(GroupRange, new_id)
        for child in sorted(source.children, key=lambda r: r.range_start):
            self._free_range_copy(child, new_id, child.range_start + offset, used)
        for ga in sorted(source.group_addresses, key=lambda ga: ga.address):
            address = ga.address + offset
            if address in used:
                continue
            ga_id = self.new_group_address(ga, copy, address)
            self.copy_security(ga, ga_id)
            used.add(address)
        return new_id

    def _range_copy(
        self, source: GroupRange, parent_id: int | None, number: int, used: set[int]
    ) -> int | None:
        """A copy of the group ``source`` numbered ``number`` below ``parent_id``, with its
        middle groups (same numbers) and group addresses (same place in the group, but not on an
        address in ``used``, which gets those it takes: of duplicates only the first)."""
        new_id = self._core.create_group_range(
            self._pid, self._installation, parent_id, source.name, number=number
        )
        if new_id is None:
            return None
        self._set("group_range", new_id, _values(source, _GROUP_RANGE_FIELDS))
        copy = self.row(GroupRange, new_id)
        for child in sorted(source.children, key=lambda r: r.range_start):
            self._range_copy(child, new_id, (child.range_start >> 8) & 0x7, used)
        source_base = group_base(source.range_start, self._style)
        copy_base = group_base(copy.range_start, self._style)
        for ga in sorted(source.group_addresses, key=lambda ga: ga.address):
            address = copy_base + ga.address - source_base
            if copy.range_start <= address <= copy.range_end and address not in used:
                ga_id = self.new_group_address(ga, copy, address)
                self.copy_security(ga, ga_id)
                used.add(address)
        return new_id

    # -- lines and segments ---------------------------------------------------------------------

    def _paste_lines(
        self,
        ids: Sequence[int],
        area_id: int,
        options: PasteOptions,
        count: int,
    ) -> list[int]:
        """Copies of lines in the area: the same line number when it is free there, else the
        lowest free; with the medium of their source, its segments and copies of its devices.
        Raises ``PasteError`` when the area does not allow a line or segment of that medium."""
        sources = [self.row(Line, ident) for ident in ids]
        used = {line.address for line in self.row(Area, area_id).lines}
        if len(used - {0}) + len(sources) * count > len(_LINE_NUMBERS):
            raise PasteError("medium", MediumError("too_many_lines"))
        devices = [d for line in sources for s in line.segments for d in s.devices]
        links = _Links(self, options, count, self._device_addresses(devices))
        created: list[int] = []
        for _ in range(count):
            links.next_copy()
            for source in sources:
                number = (
                    source.address
                    if source.address not in used and source.address in _LINE_NUMBERS
                    else _lowest_free(used, _LINE_NUMBERS)
                )
                if number is None:
                    continue
                used.add(number)
                segments = sorted(source.segments, key=lambda s: (s.number, s.id))
                try:
                    line_id = self._core.create_line(
                        self._pid,
                        area_id,
                        number,
                        source.name,
                        medium_type=segments[0].medium_type,
                    )
                    copies = [
                        self._line_segment(line_id),
                        *(self._segment_copy(s, line_id) for s in segments[1:]),
                    ]
                except MediumError as exc:
                    raise PasteError("medium", exc) from exc
                self._set("line", line_id, _values(source, _LINE_FIELDS))
                main = segments[0]
                self._set(
                    "segment",
                    copies[0],
                    {"name": main.name, **_values(main, _SEGMENT_FIELDS)},
                )
                created.append(line_id)
                for segment, segment_id in zip(segments, copies, strict=True):
                    self._copy_segment_devices(segment, segment_id, links)
        return created

    def _paste_segments(
        self,
        ids: Sequence[int],
        line_id: int,
        options: PasteOptions,
        count: int,
    ) -> list[int]:
        sources = [self.row(Segment, ident) for ident in ids]
        devices = [device for segment in sources for device in segment.devices]
        links = _Links(self, options, count, self._device_addresses(devices))
        created: list[int] = []
        for _ in range(count):
            links.next_copy()
            for source in sources:
                try:
                    segment_id = self._core.add_segment(
                        self._pid,
                        line_id,
                        medium_type=source.medium_type,
                        name=source.name,
                    )
                except MediumError as exc:
                    if not created:
                        raise PasteError("medium", exc) from exc
                    continue
                self._set("segment", segment_id, _values(source, _SEGMENT_FIELDS))
                created.append(segment_id)
                self._copy_segment_devices(source, segment_id, links)
        return created

    def _segment_copy(self, source: Segment, line_id: int) -> int:
        """A copy of the sub-segment ``source`` in the line. Raises ``MediumError`` when the
        line cannot have it."""
        segment_id = self._core.add_segment(
            self._pid, line_id, medium_type=source.medium_type, name=source.name
        )
        self._set("segment", segment_id, _values(source, _SEGMENT_FIELDS))
        return segment_id

    def _copy_segment_devices(
        self, source: Segment, segment_id: int, links: _Links
    ) -> None:
        for device in sorted(source.devices, key=device_order):
            self._told_copy(
                device,
                segment_id,
                self._kept_number(device, segment_id),
                device.space_id,
                links,
            )


class _Made:
    """The ids of what :meth:`Paster.copy_planned` made, by the index of the plan's element;
    an element by :data:`~.extended_copy.Ref` (existing: its own id; None: not made)."""

    def __init__(self) -> None:
        self.areas: dict[int, int] = {}
        self.lines: dict[int, int] = {}
        self.segments: dict[int, int] = {}
        self.spaces: dict[int, int] = {}
        self.trades: dict[int, int] = {}
        self.ranges: dict[int, int] = {}

    @staticmethod
    def _of(ref: GroupRef, made: dict[int, int]) -> int | None:
        kind, ident = ref
        return ident if kind == "existing" else made.get(ident)

    def area(self, ref: GroupRef) -> int | None:
        return self._of(ref, self.areas)

    def line(self, ref: GroupRef) -> int | None:
        return self._of(ref, self.lines)

    def segment(self, ref: GroupRef) -> int | None:
        return self._of(ref, self.segments)

    def space(self, ref: GroupRef) -> int | None:
        return self._of(ref, self.spaces)

    def trade(self, ref: GroupRef) -> int | None:
        return self._of(ref, self.trades)

    def group(self, ref: GroupRef) -> int | None:
        return self._of(ref, self.ranges)


class _Links:
    """What the copies of one paste link instead of what their sources link: nothing
    (``DONT_COPY``), the same group addresses (``KEEP``), or new ones (``CREATE_NEW``): per copy
    one new group address for each group address the sources link (a central one of the project
    stays shared), made in ascending order of the source addresses. ``sources`` are the group
    addresses the sources link; a paste that would not find room for all of them in the target
    group is refused (``PasteError``). New group addresses for function copies take over less
    (no Central, no Security)."""

    def __init__(
        self,
        paster: Paster,
        options: PasteOptions,
        count: int,
        sources: Iterable[int],
        *,
        for_functions: bool = False,
    ) -> None:
        self._paster = paster
        self._mode = options.group_addresses
        self._for_functions = for_functions
        self._new: dict[int, int] = {}
        self._fresh: list[tuple[GroupAddress, int]] = []
        self._sources: list[GroupAddress] = []
        self._range: GroupRange | None = None
        self._pool: AddressPool | None = None
        if self._mode is not GroupAddressCopy.CREATE_NEW:
            return
        range_id = paster.target_range(options, create=False)
        if range_id is None:
            raise PasteError("target_range")
        self._range = paster.row(GroupRange, range_id)
        self._pool = paster.address_pool(self._range, options)
        distinct = {
            ga_id: paster.row(GroupAddress, ga_id) for ga_id in dict.fromkeys(sources)
        }
        self._sources = sorted(
            (ga for ga in distinct.values() if not ga.central or for_functions),
            key=lambda ga: ga.address,
        )
        if self._pool.room() < len(self._sources) * count:
            raise PasteError("group_addresses")

    def next_copy(self) -> None:
        """Start the next copy: it gets its own new group addresses, made now."""
        if self._pool is None or self._range is None:
            return
        self._new = {}
        fields = (
            ("comment", "description", "datapoint_type")
            if self._for_functions
            else _GROUP_ADDRESS_FIELDS
        )
        for source in self._sources:
            address = self._pool.take(
                place_in_group(
                    source.address,
                    source.group_range.range_start,
                    self._paster.style,
                )
            )
            if address is None:
                continue
            ga_id = self._paster.new_group_address(
                source, self._range, address, fields=fields
            )
            self._new[source.id] = ga_id
            if not self._for_functions:
                self._fresh.append((source, ga_id))

    def target(self, source_ga_id: int) -> int | None:
        """What a copy links instead of the group address ``source_ga_id``; None for nothing."""
        if self._mode is GroupAddressCopy.DONT_COPY:
            return None
        if self._mode is GroupAddressCopy.KEEP:
            return source_ga_id
        return self._new.get(source_ga_id, source_ga_id)

    def secure_new(self) -> None:
        """Give the new group addresses made since the last call their source's Security, now
        that the copies are linked to them."""
        for source, ga_id in self._fresh:
            self._paster.copy_security(source, ga_id)
        self._fresh = []


class _PlannedLinks(_Links):
    """What the device copies of an Extended Copy plan link: what the plan says for the copy
    ``copy`` being made (``ga_ids``: the ids of the plan's new group addresses made)."""

    def __init__(
        self, paster: Paster, plan: ExtendedCopyPlan, ga_ids: dict[int, int]
    ) -> None:
        super().__init__(paster, PasteOptions(), 1, [])
        self._plan = plan
        self._ga_ids = ga_ids
        self.copy = 1

    def target(self, source_ga_id: int) -> int | None:
        ref = self._plan.link(self.copy, source_ga_id)
        if ref is None:
            return None
        kind, ident = ref
        return ident if kind == "existing" else self._ga_ids.get(ident)


def _space_devices(space: Space) -> list[Device]:
    """The devices of the building part and of all below it."""
    return list(space.devices) + [
        device for child in space.children for device in _space_devices(child)
    ]


def _space_functions(space: Space) -> list[Function]:
    """The functions of the building part and of all below it."""
    return list(space.functions) + [
        fn for child in space.children for fn in _space_functions(child)
    ]


def _function_addresses(functions: Iterable[Function]) -> list[int]:
    return [ref.group_address_id for fn in functions for ref in fn.group_addresses]


def _trade_links(trade: Trade) -> list[Any]:
    """The device links of the trade and of all trades below it."""
    return list(trade.devices) + [
        link for child in trade.children for link in _trade_links(child)
    ]


def device_texts(source: Device) -> dict[str, Any]:
    """The texts and the status of ``source`` a copy takes over, by stored field."""
    values = _values(source, _DEVICE_FIELDS)
    # Also from a project saved before they had their own column.
    values["installation_hints"] = installation_hints(source)
    return values


def device_attributes(source: Device) -> dict[str, str]:
    """The attributes of ``source`` a copy takes over."""
    return {
        key: value
        for key, value in (source.extra_attributes or {}).items()
        if key in _DEVICE_ATTRIBUTES
    }


def device_row(
    device: Device, texts: dict[str, Any], attributes: dict[str, str]
) -> list[Any]:
    """The ``SetFields`` row that gives ``device`` these :func:`device_texts` and, in place of
    its own, these :func:`device_attributes` of another one."""
    own = device.extra_attributes or {}
    kept = {key: value for key, value in own.items() if key not in _DEVICE_ATTRIBUTES}
    merged = {**kept, **attributes}
    values = dict(texts)
    if merged != own:
        values["extra_attributes"] = merged or None
    return ["device", device.id, values]


def object_setting_rows(
    source: Device, copy: Device, early_flags: Mapping[int, Collection[str]]
) -> list[list[Any]]:
    """The ``SetFields`` rows that give the group objects of ``copy``, a device of the same
    application, the settings of those of ``source``. ``early_flags`` are the flags the history
    says were set (``com_object_flags_set``): the copy, which has no such history, stores that."""
    rows: list[list[Any]] = []
    for origin, target in pair_objects(source, copy):
        values = _values(origin, _COM_OBJECT_FIELDS)
        for flag in early_flags.get(origin.id, ()):
            if values[f"{flag}_override"] is None:
                values[f"{flag}_override"] = values[flag]
        rows.append(["com_object", target.id, values])
    return rows


def parameter_labels(source: Device) -> dict[str, dict[str, str]]:
    """What the parameters of ``source`` have beside their values, by reference: the text the
    user gave one, and whether the customer may change it."""
    found: dict[str, dict[str, str]] = {}
    for parameter in source.parameters:
        labels = {
            name: value
            for name, value in _values(parameter, _PARAMETER_FIELDS).items()
            if value
        }
        if labels:
            found[parameter.ref_id] = labels
    return found


def parameter_label_rows(
    copy: Device, labels: Mapping[str, Mapping[str, str]]
) -> list[list[Any]]:
    """The ``SetFields`` rows that give the parameters of ``copy`` the :func:`parameter_labels`
    of another device of the same application."""
    return [
        ["parameter", parameter.id, dict(labels[parameter.ref_id])]
        for parameter in copy.parameters
        if parameter.ref_id in labels
    ]


def _object_key(co: ComObject) -> str:
    """Names the group object within its application. An imported object of a module has the
    id of its module instance beside a ``ref_id`` without it, one made here has it in there."""
    application = "_".join(co.ref_id.split("_")[:2])
    return qualified_com_object_ref(co.ref_id, co.instance_ref_id or "", application)


def pair_objects(source: Device, copy: Device) -> list[tuple[ComObject, ComObject]]:
    """The group objects of ``copy`` with the ones of ``source`` they copy: the same object
    (application ref and instance), else the next one of the same application ref."""
    exact: dict[str, ComObject] = {}
    by_ref: dict[str, list[ComObject]] = {}
    for co in sorted(copy.com_objects, key=lambda co: co.id):
        exact.setdefault(_object_key(co), co)
        by_ref.setdefault(co.ref_id, []).append(co)
    taken: set[int] = set()
    pairs: list[tuple[ComObject, ComObject]] = []
    for co in sorted(source.com_objects, key=lambda co: co.id):
        match = exact.get(_object_key(co))
        if match is None or match.id in taken:
            match = next(
                (c for c in by_ref.get(co.ref_id, []) if c.id not in taken), None
            )
        if match is None:
            continue
        taken.add(match.id)
        pairs.append((co, match))
    return pairs
