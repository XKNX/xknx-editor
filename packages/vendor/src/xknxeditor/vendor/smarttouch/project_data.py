"""The navigation data the configuration tool keeps beside the parameters, built from them."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from .blob import (
    BoxedValue,
    Control,
    ControlType,
    NavigationItem,
    Number,
    NumberType,
    ParameterSnapshot,
    ProjectData,
    SpecialApplication,
    tool_for,
)
from .layout import Ref
from .model import Function, Page, Room, SmartTouch
from .profile import ROOT

_HASH = re.compile(r"^(M-[0-9A-F]{4}_A-[0-9A-F]{4}-[0-9A-F]{2}-)[0-9A-F]{4}")
# The tool writes these itself, as unsigned 32-bit numbers; other values keep the runtime type of
# their parameter type.
_TOOL_WRITTEN = ("Position", "ControlSize")
START_PAGES_NAME = "Start pages"

type Values = Callable[[str], str | None]


def application_program_version(application_id: str) -> str:
    """``v{manufacturer}_{number}_{version}`` in lower-case hexadecimal, e.g. ``v0007_6136_0032``."""
    match = re.match(r"M-([0-9A-F]{4})_A-([0-9A-F]{4})-([0-9A-F]{2})-", application_id)
    if match is None:
        raise ValueError(f"Not an application id: {application_id}")
    manufacturer, number, version = match.groups()
    return f"v{manufacturer.lower()}_{number.lower()}_{int(version, 16):04x}"


def _boxed(ref: Ref, value: str | None) -> BoxedValue:
    if value is None:
        return None
    try:
        if ref.kind == "restriction" or ref.parameter_name.endswith(_TOOL_WRITTEN):
            return Number(int(value), NumberType.UINT32)
        if ref.kind in ("number", "time"):
            return Number(int(value), NumberType.INT64)
        if ref.kind == "float":
            return Number(float(value), NumberType.DOUBLE)
    except ValueError:
        pass
    return value


def snapshots(
    refs: Iterable[str], definition: Callable[[str], Ref], value: Values
) -> tuple[ParameterSnapshot, ...]:
    """The parameter snapshot of ``refs`` in order, with their values (``definition`` gives a
    ref's definition)."""
    snapshot: list[ParameterSnapshot] = []
    for ref_id in refs:
        ref = definition(ref_id)
        current = value(ref_id)
        current = current if current is not None else ref.default
        snapshot.append(
            ParameterSnapshot(
                name=ref.name,
                value=_boxed(ref, current),
                parameter_ref_id=_HASH.sub(r"\g<1>0000", ref.id),
                tag=ref.tag,
            )
        )
    return tuple(snapshot)


def _item(
    refs: Iterable[str],
    definition: Callable[[str], Ref],
    value: Values,
    *,
    parent_id: int,
    item_id: int,
    index: int,
    expanded: bool = False,
    controls: tuple[Control, ...] | None = None,
    type_picture: bool | None = None,
) -> NavigationItem:
    """A navigation item whose parameter snapshot holds ``refs`` in order, with their values."""
    refs = tuple(refs)
    control_type = ControlType.NO_TYPE
    for ref_id in refs:
        ref = definition(ref_id)
        current = value(ref_id)
        current = current if current is not None else ref.default
        if ref.parameter_name.endswith("ControlType") and current.isdecimal():
            control_type = ControlType(int(current))
    return NavigationItem(
        parent_id=parent_id,
        id=item_id,
        index=index,
        control_type=control_type,
        is_expanded=expanded,
        parameters=snapshots(refs, definition, value),
        group_objects=(),
        controls=controls,
        type_picture=type_picture,
    )


def _home_room(expanded: bool) -> NavigationItem:
    return NavigationItem(
        parent_id=ROOT,
        id=ROOT,
        index=0,
        control_type=ControlType.ROOM,
        is_expanded=expanded,
        parameters=(
            ParameterSnapshot(name="ControlType", value=ControlType.ROOM),
            ParameterSnapshot(name="ParentId", value=Number(ROOT)),
            ParameterSnapshot(name="ControlId", value=Number(ROOT)),
            ParameterSnapshot(name="ControlName", value=START_PAGES_NAME),
        ),
    )


def _specials(
    items: Iterable[Function], kept: Iterable[SpecialApplication] = ()
) -> tuple[SpecialApplication, ...]:
    """The functions as the navigation data lists them; a name ``kept`` there for the id
    stays."""
    names = {k.id: k.name for k in kept}
    return tuple(
        SpecialApplication(id=i.id, name=names.get(i.id) or i.name) for i in items
    )


def kept_names(data: ProjectData | None) -> dict[int, str]:
    """The names the navigation data keeps of functions without a name parameter."""
    if data is None:
        return {}
    return {item.id: item.name for item in data.rtc_internals or () if item.name}


def project_data(
    touch: SmartTouch,
    value: Values,
    application_id: str,
    previous: ProjectData | None = None,
) -> ProjectData:
    """The navigation data of the panel ``touch`` reads from the parameters; ``value`` gives a
    ref's current value, inactive refs included. What only the navigation data holds (expanded
    tree items, favourites) is kept from ``previous``."""
    layout = touch.layout
    panel = touch.panel
    expanded = (
        set[int]()
        if previous is None
        else {
            item.id
            for items in (
                previous.start_pages,
                previous.floors,
                previous.rooms,
                previous.pages,
            )
            for item in items
            if item.is_expanded
        }
    )

    def page(item: Page) -> NavigationItem:
        controls = tuple(
            Control(
                display_name=c.name,
                color_scheme=c.color_scheme,
                parent_id=item.id,
                function_code=c.function_code,
                index=c.slot,
                position=max(c.position, 0),
                control_size_column=max(c.columns, 1),
                control_size_row=max(c.rows, 1),
            )
            for c in sorted(item.controls, key=lambda c: c.slot)
        )
        return _item(
            layout.channels[touch.profile.page_channel(item.id)].refs,
            layout.refs.__getitem__,
            value,
            parent_id=item.parent,
            item_id=item.id,
            index=item.position,
            expanded=item.id in expanded,
            controls=controls or None,
            type_picture=False,
        )

    def module(instance: str, parent: int, item_id: int, index: int) -> NavigationItem:
        channel, n = layout.slots[instance]
        slot = channel.slots[n]
        return _item(
            layout.instance_refs(slot),
            lambda ref_id: layout.definition_ref(slot, ref_id),
            value,
            parent_id=parent,
            item_id=item_id,
            index=index,
            expanded=item_id in expanded,
        )

    rooms: list[NavigationItem] = []
    pages: list[NavigationItem] = []

    def add_room(room: Room) -> None:
        rooms.append(module(room.instance, room.parent, room.id, room.position))
        pages.extend(page(p) for p in sorted(room.pages, key=lambda p: p.position))

    for room in sorted(panel.rooms, key=lambda r: r.position):
        add_room(room)
    floors: list[NavigationItem] = []
    # Below the root the tree lists the start pages, the rooms, an "add room" entry and then the
    # floors; a floor's index counts all of them.
    first_floor = len(panel.rooms) + 2
    for n, floor in enumerate(sorted(panel.floors, key=lambda f: f.position)):
        floors.append(module(floor.instance, ROOT, floor.id, first_floor + n))
        for room in sorted(floor.rooms, key=lambda r: r.position):
            add_room(room)

    tool = tool_for(application_id)
    return ProjectData(
        application_program_version=application_program_version(application_id),
        tool_version=tool.version,
        tool=tool,
        panel_root_expanded=previous.panel_root_expanded if previous else True,
        home_room=_home_room(previous.home_room.is_expanded if previous else True),
        start_pages=tuple(
            page(p) for p in sorted(panel.homepages, key=lambda p: p.position)
        ),
        floors=tuple(floors),
        rooms=tuple(rooms),
        pages=tuple(pages),
        alarm_messages=_specials(panel.alarms),
        scenes_actuators=_specials(panel.scene_actuators),
        logic_functions=_specials(panel.logic_functions),
        favourites=previous.favourites if previous else (),
        rtc_internals=_specials(
            panel.rtc_internals, (previous.rtc_internals or ()) if previous else ()
        ),
        time_programs=_specials(panel.time_programs),
    )
