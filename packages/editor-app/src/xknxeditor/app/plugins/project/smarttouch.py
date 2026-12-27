"""Busch-Jaeger SmartTouch panels: which devices are one, their panel as plain data and the
navigation data the Busch-Jaeger configuration tool keeps beside the parameters."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.namespaces.intermediate import Access, ComObjectInstanceRef
from xknxeditor.prod.parser_v2.ui import (
    UiComObject,
    UiNode,
    UiParameter,
    UiParameterBlock,
    UiTab,
)
from xknxeditor.vendor.smarttouch import (
    DASHBOARD,
    FLOORS,
    ROOMS,
    ROOT,
    Control,
    Edits,
    Floor,
    Function,
    Page,
    Panel,
    Room,
    SmartTouch,
    SmartTouchError,
    family_of,
    layout,
)
from xknxeditor.vendor.smarttouch import favourites as favourite_controls
from xknxeditor.vendor.smarttouch.blob import (
    BLOB_NAME,
    read_project_data,
    write_project_data,
)
from xknxeditor.vendor.smarttouch.layout import Chain, satisfies
from xknxeditor.vendor.smarttouch.model import NAME_BYTES
from xknxeditor.vendor.smarttouch.project_data import kept_names, project_data

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI
    from xknxeditor.proj.core.service import SpaceInfo
    from xknxeditor.vendor.smarttouch.blob import Favourite, ProjectData


def is_panel_application(application_id: str) -> bool:
    """Whether the application program is one of a touch panel the configuration supports."""
    return family_of(application_id) is not None


def is_smarttouch(device: Device | None) -> bool:
    """Whether ``device`` is a touch panel the configuration supports: SmartTouch 7 or 10,
    IP-Touch 7 or 10, RoomTouch or FTS-Display (by its application program, which has the
    panel's pages)."""
    if device is None or device.app is None:
        return False
    family = family_of(device.app.id)
    return family is not None and family.home in layout(device.app.program).channels


def _kept_names(device: Device) -> dict[int, str]:
    """The names of the functions the navigation data stored for the panel keeps."""
    row = next(
        (r for r in device.binary_data if getattr(r, "name", None) == BLOB_NAME), None
    )
    data = bytes(getattr(row, "data", b"") or b"") if row is not None else b""
    if not data:
        return {}
    try:
        return kept_names(read_project_data(data))
    except Exception:
        return {}


def touch_of(device: Device | None) -> tuple[DynamicUI, SmartTouch] | None:
    """The evaluated parameters of a panel device and its panel read from them."""
    if device is None or device.app is None or not is_smarttouch(device):
        return None
    dyn = device.dynamic_ui
    if dyn is None:
        return None
    active = dyn.active_parameter_ref_ids()
    family = family_of(device.app.id)
    names = (
        _kept_names(device)
        if family is not None and any(f.name is None for f in family.functions)
        else None
    )
    return dyn, SmartTouch(
        device.app.program, dyn.get_parameter_ref, active.__contains__, names
    )


def error_text(exc: Exception) -> str:
    """The message of a refused change of a panel in the language of the interface (the
    message as it is for a refusal that is no :class:`SmartTouchError`)."""
    if not isinstance(exc, SmartTouchError):
        return str(exc)
    values = exc.values
    match exc.key:
        case "name_too_long":
            limit = int(values["limit"])
            return S.SMARTTOUCH_NAME_TOO_LONG(limit).format(
                name=values["name"], limit=limit
            )
        case "off_grid":
            return S.SMARTTOUCH_OFF_GRID
        case "does_not_fit":
            return S.SMARTTOUCH_DOES_NOT_FIT.format(
                columns=values["columns"], rows=values["rows"]
            )
        case "overlaps":
            return S.SMARTTOUCH_OVERLAPS.format(name=values["name"])
        case "too_wide":
            columns = int(values["columns"])
            return S.SMARTTOUCH_TOO_WIDE(columns).format(
                name=values["name"], columns=columns
            )
        case "no_size":
            return S.SMARTTOUCH_NO_SIZE.format(
                name=values["name"], columns=values["columns"], rows=values["rows"]
            )
        case "page_columns":
            limit = int(values["limit"])
            return S.SMARTTOUCH_PAGE_COLUMNS(limit).format(limit=limit)
        case "layout_locked":
            return S.SMARTTOUCH_LAYOUT_LOCKED
        case "prerequisite":
            return S.SMARTTOUCH_PREREQUISITE.format(name=values["name"])
        case "no_link_target":
            return S.SMARTTOUCH_NO_LINK_TARGET.format(page=values["page"])
        case "minimum_above_maximum":
            return S.SMARTTOUCH_MINIMUM_ABOVE_MAXIMUM.format(
                parameter=values["parameter"]
            )
        case key if key in SmartTouchError.LIMITS:
            return S.SMARTTOUCH_LIMIT_REACHED
        case _:
            return str(exc)


def has_main_homepage(touch: SmartTouch) -> bool:
    """Whether the panel is set up: it has its main homepage (where that may be deleted, any
    page)."""
    return touch.is_set_up()


def item_ids(panel: Panel) -> list[int]:
    """The ids of every item of the panel, each parent before its children."""
    ids: list[int] = []

    def page(item: Page) -> None:
        ids.append(item.id)
        ids.extend(c.id for c in item.controls)

    def room(item: Room) -> None:
        ids.append(item.id)
        for p in item.pages:
            page(p)

    for p in panel.homepages:
        page(p)
    for r in panel.rooms:
        room(r)
    for f in panel.floors:
        ids.append(f.id)
        for r in f.rooms:
            room(r)
    for orphan in panel.orphans:
        if isinstance(orphan, Room):
            room(orphan)
        else:
            page(orphan)
    ids.extend(
        f.id
        for f in (
            *panel.alarms,
            *panel.logic_functions,
            *panel.scene_actuators,
            *panel.time_programs,
            *panel.rtc_internals,
        )
    )
    return ids


def _control(touch: SmartTouch, item: Control) -> dict[str, Any]:
    sizes = touch.sizes(item.id)
    return {
        "id": item.id,
        "page": item.page,
        "slot": item.slot,
        "function_code": item.function_code,
        "name": item.name,
        "position": item.position,
        "columns": item.columns,
        "rows": item.rows,
        "color_scheme": item.color_scheme,
        "instance": item.instance,
        "resize_columns": sorted({c for c, r in sizes if r == item.rows}),
        "sizes": [list(size) for size in sizes],
    }


def _page(touch: SmartTouch, item: Page) -> dict[str, Any]:
    columns, rows = touch.grid(item.id)
    return {
        "id": item.id,
        "parent": item.parent,
        "name": item.name,
        "position": item.position,
        "columns": columns,
        "rows": rows,
        "controls": [_control(touch, c) for c in item.controls],
    }


def _room(touch: SmartTouch, item: Room) -> dict[str, Any]:
    return {
        "id": item.id,
        "parent": item.parent,
        "name": item.name,
        "position": item.position,
        "instance": item.instance,
        "pages": [_page(touch, p) for p in item.pages],
    }


def _floor(touch: SmartTouch, item: Floor) -> dict[str, Any]:
    return {
        "id": item.id,
        "name": item.name,
        "position": item.position,
        "instance": item.instance,
        "rooms": [_room(touch, r) for r in item.rooms],
    }


def _function(touch: SmartTouch, item: Function) -> dict[str, Any]:
    return {
        "id": item.id,
        "name": item.name,
        "function_code": item.function_code,
        "instance": item.instance,
        "copyable": touch.copyable(item.id),
    }


def _selects(chain: Chain, gate: str, function_code: int) -> bool:
    """Whether a chain of chooses is taken for ``function_code`` as far as ``gate`` decides."""
    tests = [test for ref, test in chain if ref == gate]
    return bool(tests) and all(satisfies(t, str(function_code)) for t in tests)


def _control_types(touch: SmartTouch) -> list[dict[str, Any]]:
    layout = touch.layout
    page = layout.channels.get(ROOT)
    definition = (
        layout.definitions[page.slots[0].definition] if page and page.slots else None
    )
    refs = [layout.refs[r] for r in definition.refs] if definition else []
    gate = next((r.id for r in refs if r.parameter_name.endswith("FunctionCode")), "")
    sizes = [r for r in refs if r.parameter_name.endswith("ControlSize") and r.writable]
    types: list[dict[str, Any]] = []
    for function_code, kind in sorted(layout.controls.items()):
        named = touch.type_sizes(function_code)
        values = sorted(
            {
                value
                for ref in sizes
                if definition is not None
                and any(
                    _selects(chain, gate, function_code)
                    for chain in definition.chains.get(ref.id, ())
                )
                for value in ref.enum_values
            }
        )
        choices = (
            sorted({columns for columns, _ in named.values()})
            if named
            else [kind.min_columns + v for v in values]
        )
        types.append(
            {
                "function_code": function_code,
                "name": touch.texts.controls.get(function_code, ""),
                "min_columns": kind.min_columns,
                "min_rows": kind.min_rows,
                "color_scheme": kind.color_scheme,
                "resizable": len(named or values) > 1,
                "column_choices": choices or [kind.min_columns],
                "sizes": [list(size) for size in named.values()],
                "extra_row": kind.row_setting,
                "max_page_columns": kind.max_page_columns,
            }
        )
    return types


def _limits(touch: SmartTouch) -> dict[str, int]:
    layout, profile = touch.layout, touch.profile

    def modules(channel: int) -> int:
        found = layout.channels.get(channel)
        return len(found.slots) if found else 0

    return {
        "columns": profile.columns,
        "rows": profile.rows,
        "pages": sum(1 for n in layout.channels if profile.is_page(n)),
        "homepages": profile.max_homepages,
        "pages_per_room": profile.max_room_pages if profile.rooms else 0,
        "rooms_per_floor": profile.max_floor_rooms if profile.rooms else 0,
        "controls_per_page": modules(profile.home),
        "controls": profile.max_controls,
        "floors": modules(FLOORS),
        "rooms": modules(ROOMS),
        **{f.key: modules(f.channel) for f in profile.functions},
    }


def panel_dict(touch: SmartTouch) -> dict[str, Any]:
    """The panel as JSON data: its tree, functions and settings, the control types, the limits
    and where a page link may lead."""
    panel = touch.panel
    rooms = [*panel.rooms, *(r for f in panel.floors for r in f.rooms)]
    names = {
        p.id: p.name for p in (*panel.homepages, *(p for r in rooms for p in r.pages))
    }
    profile = touch.profile
    main = touch.main_homepage()
    if touch.dashboard_name:
        names[DASHBOARD] = touch.dashboard_name
    return {
        "family": profile.key,
        "vertical": touch.vertical,
        "can_rotate": touch.family.vertical is not None,
        "has_rooms": profile.rooms,
        "main_homepage": main.id if main else None,
        "main_homepage_rule": profile.main,
        "has_main_homepage": has_main_homepage(touch),
        "control_count": touch.control_count(),
        "homepages": [_page(touch, p) for p in panel.homepages],
        "rooms": [_room(touch, r) for r in panel.rooms],
        "floors": [_floor(touch, f) for f in panel.floors],
        "alarms_enabled": panel.alarms_enabled,
        "door_communication": panel.door_communication,
        "functions": [{"key": f.key, "channel": f.channel} for f in profile.functions],
        "alarms": [_function(touch, f) for f in panel.alarms],
        "logic_functions": [_function(touch, f) for f in panel.logic_functions],
        "scene_actuators": [_function(touch, f) for f in panel.scene_actuators],
        "time_programs": [_function(touch, f) for f in panel.time_programs],
        "rtc_internals": [_function(touch, f) for f in panel.rtc_internals],
        "settings": [
            {"number": g.number, "text": g.text, "refs": list(g.refs)}
            for g in panel.settings
        ],
        "orphans": [
            {"kind": "room", **_room(touch, o)}
            if isinstance(o, Room)
            else {"kind": "page", **_page(touch, o)}
            for o in panel.orphans
        ],
        "control_types": _control_types(touch),
        "limits": _limits(touch),
        "page_link_targets": [
            {
                "id": target,
                "name": names.get(target) or touch.texts.channels.get(target, ""),
            }
            for target in touch.page_link_targets()
        ],
    }


def stored_navigation(
    existing: bytes | None, warn: Callable[[str, str], None]
) -> ProjectData | None:
    """The navigation data ``existing`` holds, None when there is none or it cannot be read
    (``warn(message, error)`` is told then)."""
    if existing is None:
        return None
    try:
        return read_project_data(existing)
    except Exception as exc:
        warn("unreadable SmartTouch navigation data rebuilt", str(exc))
        return None


def navigation_blob(
    touch: SmartTouch,
    value: Callable[[str], str | None],
    application_id: str,
    existing: bytes | None,
    warn: Callable[[str, str], None],
) -> bytes | None:
    """The navigation data for the panel's current parameters, or None when it needs none (no
    main homepage yet). What only the navigation data holds is kept from ``existing``;
    ``warn(message, error)`` is told when that cannot be read."""
    if not has_main_homepage(touch):
        return None
    previous = stored_navigation(existing, warn)
    return write_project_data(project_data(touch, value, application_id, previous))


def favourites_list(
    touch: SmartTouch, items: Sequence[Favourite]
) -> list[dict[str, Any]]:
    """The favourite controls as JSON data, in their order."""
    return [
        {
            "index": f.index,
            "name": f.name or "",
            "function_code": f.function_code,
            "type": touch.texts.controls.get(f.function_code, ""),
            "columns": favourite_controls.size(touch, f)[0],
            "rows": favourite_controls.size(touch, f)[1],
        }
        for f in items
    ]


class Live:
    """Changes of a SmartTouch panel made one after another on the live device and stored as
    one: each step sees the parameters and the group objects the steps before left.

    ``objects()``: the group objects the device would have with the changes so far stored
    (``None``: those it has)."""

    def __init__(self, device: Device, objects: Callable[[], set[str] | None]) -> None:
        self.device = device
        self.changes: ChangeSet = {}
        self._objects = objects
        self._stored = list(device.com_object_instance_refs)

    def _instantiate(self) -> None:
        """Give the live device the group objects that storing the changes would give it, as
        a stored edit does before the next one: a section whose group objects are all missing
        is not active, so an instance just switched on would not be read."""
        target = self._objects()
        refs = list(self._stored)
        if target is not None:
            stored = {r.ref_id: r for r in self._stored}
            refs = [
                stored.get(r) or ComObjectInstanceRef(ref_id=r) for r in sorted(target)
            ]
        now = {r.ref_id for r in self.device.com_object_instance_refs}
        if {r.ref_id for r in refs} != now:
            self.device.set_com_obj_instance_refs(refs)

    def touch(self) -> SmartTouch:
        found = touch_of(self.device)
        if found is None:
            raise ValueError(S.SMARTTOUCH_NOT_A_PANEL)
        return found[1]

    def value(self, ref_id: str) -> str | None:
        return self.device.get_param_value(ref_id)

    def _merge(self, changes: ChangeSet) -> None:
        for ref_id, (old, new) in changes.items():
            first = self.changes.get(ref_id)
            self.changes[ref_id] = (old if first is None else first[0], new)

    def edit(self, edits: Edits) -> None:
        """Edits as the configuration makes them: each on the state the ones before give, with
        the calculations they feed. A parameter an edit before switched on gets its group
        objects first, as storing that edit would give them."""
        if not edits:
            return
        pending: list[tuple[str, str]] = []
        for ref_id, value in edits:
            if pending and not self._active(ref_id):
                self._merge(self.device.change_param_values(pending, validate=False))
                self._instantiate()
                pending = []
            pending.append((ref_id, value))
        self._merge(self.device.change_param_values(pending, validate=False))
        self._instantiate()

    def _active(self, ref_id: str) -> bool:
        dyn = self.device.dynamic_ui
        return dyn is None or ref_id in dyn.active_parameter_ref_ids()

    def set(self, edits: Edits, calculate: bool = True) -> None:
        """Values set as they are, active or not, then (``calculate``) the calculations they
        feed."""
        if not edits:
            return
        values = dict(edits)
        changes: ChangeSet = {r: (self.value(r), v) for r, v in values.items()}
        self.device.apply_param_values(values)
        if calculate:
            changes.update(self.device.recalculate_params(values))
        self._merge(changes)
        self._instantiate()

    def add(self, edits: Edits) -> int:
        """Apply the edits that add an item; its id."""
        before = set(item_ids(self.touch().panel))
        self.edit(edits)
        added = next((i for i in item_ids(self.touch().panel) if i not in before), None)
        if added is None:
            raise RuntimeError("The SmartTouch operation added no item")
        return added


def paste(live: Live, item_id: int, target: int, position: int | None = None) -> int:
    """Add a copy of the item ``item_id`` with its parameters (not its group address links):
    a control at ``position`` (default: its own) of the page ``target``, a page in the room
    ``target`` (1000: a homepage), a room in the floor ``target`` (1000: on the top level), a
    floor (``target`` 1000) or a function into its own channel ``target``, each with everything
    in it, appended to its new siblings; its id."""
    touch = live.touch()
    item = touch.item(item_id)
    match item:
        case Control():
            columns_rows = (item.columns, item.rows)
            new = live.add(
                touch.add_control(
                    target,
                    item.function_code,
                    item.position if position is None else position,
                    size=columns_rows,
                )
            )
        case Page():
            new = live.add(touch.add_page(target, item.name))
        case Room():
            new = live.add(touch.add_room(target, item.name, first_page=False))
        case Floor():
            if target != ROOT:
                raise ValueError("Floors are on the top level")
            new = live.add(touch.add_floor(item.name))
        case Function():
            kind = touch.function_kind(item.id)
            if target != kind.channel:
                raise ValueError(f"{item.name!r} goes into channel {kind.channel}")
            if not touch.copyable(item.id):
                raise ValueError(f"{item.name!r} cannot be copied")
            new = live.add(touch.add_function(kind.key, item.name))
    live.set(live.touch().copy_values(item.id, new))
    match item:
        case Page():
            for control in item.controls:
                paste(live, control.id, new)
        case Room():
            for page in item.pages:
                paste(live, page.id, new)
        case Floor():
            for room in item.rooms:
                paste(live, room.id, new)
        case _:
            pass
    return new


def cut(live: Live, item_id: int, target: int, position: int | None = None) -> int:
    """Move a control to ``position`` of the page ``target`` (onto another page: a copy there
    and the control deleted), or a page or room to the end of the pages or rooms of ``target``
    (as :func:`paste` takes it); its id now."""
    touch = live.touch()
    item = touch.item(item_id)
    match item:
        case Control() if item.page == target:
            live.edit(
                touch.move_control(
                    item.id, item.position if position is None else position
                )
            )
            return item.id
        case Control():
            new = paste(live, item.id, target, position)
            live.set(live.touch().delete(item.id), calculate=False)
            return new
        case Page() | Room():
            panel = touch.panel
            if target == ROOT:
                kind = type(item)
                siblings = panel.homepages if kind is Page else panel.rooms
            else:
                parent = touch.item(target)
                siblings = (
                    parent.pages
                    if isinstance(parent, Room) and isinstance(item, Page)
                    else parent.rooms
                    if isinstance(parent, Floor) and isinstance(item, Room)
                    else ()
                )
            index = sum(1 for s in siblings if s.id != item.id)
            live.edit(touch.move(item.id, index, target))
            return item.id
        case _:
            raise ValueError(f"{item.name!r} cannot be cut")


def fitted(name: str) -> str:
    """``name`` cut to the bytes a name of the panel takes."""
    return name.encode()[:NAME_BYTES].decode(errors="ignore")


def building_structure(
    buildings: Sequence[SpaceInfo],
) -> list[tuple[SpaceInfo | None, list[SpaceInfo]]]:
    """The floors and rooms of the project's buildings a panel takes: first the rooms right in
    a building (``None``: on the panel's top level), then each floor with the rooms in it at
    any depth. A floor in a floor is part of the outer one."""

    def rooms(space: SpaceInfo) -> list[SpaceInfo]:
        found: list[SpaceInfo] = []
        for child in space.children:
            found.extend([child] if child.space_type == "Room" else rooms(child))
        return found

    floors: list[tuple[SpaceInfo | None, list[SpaceInfo]]] = []

    def walk(spaces: Sequence[SpaceInfo]) -> None:
        for space in spaces:
            if space.space_type == "Floor":
                floors.append((space, rooms(space)))
            else:
                walk(space.children)

    walk(buildings)
    home = [
        child
        for building in buildings
        if building.space_type == "Building"
        for child in building.children
        if child.space_type == "Room"
    ]
    return [*([(None, home)] if home else []), *floors]


def import_building(
    live: Live,
    structure: Sequence[tuple[SpaceInfo | None, Sequence[SpaceInfo]]],
    chosen: Collection[int] | None = None,
) -> dict[str, list[Any]]:
    """Add the floors and rooms of ``structure`` (see :func:`building_structure`) that are
    ``chosen`` (space ids; default all), without pages: a floor or room the panel has by that
    name is taken as it is. What a limit refuses is left out and named in ``skipped``."""
    added: dict[str, list[Any]] = {"floors": [], "rooms": [], "skipped": []}

    def wanted(space: SpaceInfo) -> bool:
        return chosen is None or space.id in chosen

    for floor, rooms in structure:
        picked = [r for r in rooms if wanted(r)]
        if floor is not None and not wanted(floor) and not picked:
            continue
        panel = live.touch().panel
        parent = ROOT
        siblings: Sequence[Room] = panel.rooms
        if floor is not None:
            name = fitted(floor.name)
            same = next((f for f in panel.floors if f.name == name), None)
            if same is None:
                try:
                    parent = live.add(live.touch().add_floor(name or None))
                except SmartTouchError:
                    added["skipped"].append(floor.name)
                    continue
                added["floors"].append(parent)
                siblings = ()
            else:
                parent, siblings = same.id, same.rooms
        taken = {r.name for r in siblings}
        for room in picked:
            name = fitted(room.name)
            if name in taken:
                continue
            try:
                added["rooms"].append(
                    live.add(live.touch().add_room(parent, name or None, False))
                )
            except SmartTouchError:
                added["skipped"].append(room.name)
                continue
            taken.add(name)
    return added


def link_fits(object_size: str, datapoint_type: str | None) -> bool:
    """Whether a group object of ``object_size`` may be linked to a group address of the type
    ``datapoint_type``: one without a type takes any object, one with a type an object of its
    size."""
    from xknx.dpt.payload import DPTBinary

    from xknxeditor.app.dpt import transcoder_for

    match = re.fullmatch(r"(\d+) (Bit|Byte)s?", object_size)
    transcoder = transcoder_for(datapoint_type) if datapoint_type else None
    if match is None or transcoder is None:
        return True
    bits = int(match[1]) * (1 if match[2] == "Bit" else 8)
    length = transcoder.payload_length
    return bits == (length if transcoder.payload_type is DPTBinary else length * 8)


def parameter_channels(touch: SmartTouch) -> tuple[int, ...]:
    """The channels whose own parameters (not those of their modules) are shown as a whole:
    the settings and what the functions of a list share."""
    profile = touch.profile
    return (*profile.settings, *(f.channel for f in profile.functions))


def _refs(node: UiNode) -> Iterator[str]:
    if isinstance(node, UiParameter):
        yield node.ref_id
    elif isinstance(node, (UiParameterBlock, UiTab)):
        for child in node.children:
            yield from _refs(child)


def _pick(
    nodes: Sequence[UiNode], keep: Callable[[str], bool], whole: bool = False
) -> list[UiNode]:
    """The parameters ``keep`` takes in ``nodes`` with the blocks they are in; separators and
    buttons only in blocks all of whose parameters it takes (``whole``)."""
    picked: list[UiNode] = []
    for node in nodes:
        if isinstance(node, UiParameter):
            if keep(node.ref_id):
                picked.append(node)
        elif isinstance(node, (UiParameterBlock, UiTab)):
            taken = [keep(r) for r in _refs(node)]
            if any(taken):
                children = tuple(_pick(node.children, keep, all(taken)))
                picked.append(replace(node, children=children))
        elif whole and not isinstance(node, UiComObject):
            picked.append(node)
    return picked


def _shown(nodes: Sequence[UiNode], locked: frozenset[str]) -> list[UiNode]:
    """``nodes`` with their blocks shown and the ``locked`` parameters read-only."""
    shown: list[UiNode] = []
    for node in nodes:
        if isinstance(node, UiParameterBlock):
            children = tuple(_shown(node.children, locked))
            shown.append(replace(node, hidden=False, children=children))
        elif isinstance(node, UiTab):
            shown.append(replace(node, children=tuple(_shown(node.children, locked))))
        elif isinstance(node, UiParameter) and node.ref_id in locked:
            shown.append(replace(node, access=Access.READ))
        else:
            shown.append(node)
    return shown


def _channel_nodes(
    nodes: Sequence[UiNode],
    channel: int,
    keep: Callable[[str], bool],
    locked: frozenset[str] = frozenset(),
) -> list[UiNode]:
    tab = next(
        (n for n in nodes if isinstance(n, UiTab) and n.number == str(channel)), None
    )
    picked = _pick((tab,), keep) if tab is not None else []
    if not picked:
        return []
    head = picked[0]
    assert isinstance(head, UiTab)
    return _shown(head.children, locked)


def item_parameters(
    nodes: Sequence[UiNode], touch: SmartTouch, item_id: int
) -> list[UiNode]:
    """The parameters of a page, room, floor, control or function of the panel in ``nodes`` (a
    device's parameter tree): a page's those of its channel outside its controls, the others
    those of their module instance. Their blocks are shown (the application hides them), and
    the parameter that makes a page, room, floor or control what it is is read-only."""
    layout = touch.layout
    item = touch.item(item_id)
    if isinstance(item, Page):
        channel = touch.profile.page_channel(item.id)
        locked = frozenset(layout.named(channel, "FunctionCode"))
        return _channel_nodes(
            nodes, channel, lambda r: layout.slot_of(r) is None, locked
        )
    channel, n = layout.slots[item.instance]
    prefix = f"{item.instance}_"
    locked = frozenset(
        ()
        if isinstance(item, Function)
        else layout.suffixed(channel.slots[n], "FunctionCode")
    )
    return _channel_nodes(nodes, channel.number, lambda r: r.startswith(prefix), locked)


def channel_parameters(
    nodes: Sequence[UiNode], touch: SmartTouch, channel: int
) -> list[UiNode]:
    """The parameters of a settings channel, or those the fault and alarm messages, the logic
    functions or the scene actuators share, from ``nodes``, their blocks shown."""
    if channel not in parameter_channels(touch) or channel not in touch.layout.channels:
        raise ValueError(f"The panel has no settings {channel}")
    layout = touch.layout
    return _channel_nodes(nodes, channel, lambda r: layout.slot_of(r) is None)


def parameter_rows(nodes: Sequence[UiNode]) -> list[tuple[str, UiParameter]]:
    """The parameters in ``nodes`` with the path of the blocks they are in (``A / B``)."""
    rows: list[tuple[str, UiParameter]] = []

    def walk(children: Sequence[UiNode], path: tuple[str, ...]) -> None:
        for node in children:
            if isinstance(node, UiParameter):
                rows.append((" / ".join(path), node))
            elif isinstance(node, (UiParameterBlock, UiTab)):
                walk(node.children, (*path, node.text) if node.text else path)

    walk(nodes, ())
    return rows
