"""Read and write SmartTouch project files (``.stpl``): the configuration tool's project data as
XML, with the navigation of the panel and every parameter value, group object link and module
instance of the device.

The writer reproduces the original file byte for byte: UTF-8 without a byte order mark, CRLF
line ends, two spaces of indentation, ``xsi:type`` on every boxed value and ``xsi:nil`` for an
absent nullable member; other absent members are left out.
"""

from __future__ import annotations

import base64
import math
import re
import struct
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from enum import IntFlag
from xml.etree import ElementTree as ET

from xknxeditor.namespaces.intermediate import (
    ApplicationProgram,
    ComObjectRef,
    ParameterTypeTypeColor,
)
from xknxeditor.namespaces.xml_text import checked_xml

from .blob import (
    BoxedValue,
    Connector,
    Control,
    ControlType,
    Favourite,
    GroupObjectRefValue,
    GroupObjectSnapshot,
    ModuleInstance,
    NavigationItem,
    Number,
    NumberType,
    PagePicture,
    ParameterRefValue,
    ParameterSnapshot,
    ProjectData,
    SpecialApplication,
)
from .layout import Layout, Ref, Slot, layout, satisfies
from .model import SmartTouch
from .profile import profile_of
from .project_data import Values, application_program_version, project_data

_XSI = "{http://www.w3.org/2001/XMLSchema-instance}"
_NIL = {"xsi:nil": "true"}
_NAMESPACES = {
    "xmlns:xsd": "http://www.w3.org/2001/XMLSchema",
    "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
}
_CONTROL_TYPES = {
    ControlType.NO_TYPE: "NoType",
    ControlType.HOMEPAGE: "Homepage",
    ControlType.EXTRA_PAGE: "ExtraPage",
    ControlType.FLOOR: "Floor",
    ControlType.ROOM: "Room",
    ControlType.PAGE: "Page",
    ControlType.CONTROL: "Control",
    ControlType.TIME_PROGRAM: "TimeProgram",
    ControlType.RTC_INTERNAL: "RtcInternal",
    ControlType.LOGIC_FUNCTION: "LogicFunction",
    ControlType.ALARM_MESSAGE: "AlarmMessage",
    ControlType.SCENES_ACTUATOR: "ScenesActuator",
}
_CONTROL_NAMES = {name: kind for kind, name in _CONTROL_TYPES.items()}
_NUMBER_TYPES = {
    NumberType.INT32: "int",
    NumberType.UINT32: "unsignedInt",
    NumberType.INT64: "long",
    NumberType.UINT64: "unsignedLong",
    NumberType.DOUBLE: "double",
    NumberType.SINGLE: "float",
}
_NUMBER_NAMES = {name: kind for kind, name in _NUMBER_TYPES.items()}
# The runtime type of a parameter value, by the kind of its parameter type.
_KIND_TYPES = {
    "restriction": NumberType.UINT32,
    "number": NumberType.INT64,
    "time": NumberType.INT64,
    "float": NumberType.DOUBLE,
}
_TEXT_ESCAPES = re.compile("[&<>\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_ATTRIBUTE_ESCAPES = re.compile('[&<>"\x00-\x08\x0a-\x1f\ufffe\uffff]')
_ENTITIES = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}
_HASH = re.compile(r"^(M-[0-9A-F]{4}_A-[0-9A-F]{4}-[0-9A-F]{2}-)[0-9A-F]{4}")
# Parameters a file lists with their name and whatever their value.
_SPECIAL_NAMES = (
    "ModuleExists",
    "FunctionCode",
    "ControlName",
    "ParentId",
    "ControlId",
    "Position",
)


class Flag(IntFlag):
    """The communication flags of a group object, as a file holds them."""

    COMMUNICATION = 0x04
    READ = 0x08
    WRITE = 0x10
    READ_ON_INIT = 0x20
    TRANSMIT = 0x40
    UPDATE = 0x80


# -- writing ------------------------------------------------------------------------------


def _add(
    parent: ET.Element,
    name: str,
    text: str | None = None,
    attributes: Mapping[str, str] | None = None,
) -> ET.Element:
    """A child element; its text None makes it empty (``<name />``)."""
    child = ET.SubElement(parent, name, dict(attributes or {}))
    child.text = text
    return child


def _boolean(value: bool) -> str:
    return "true" if value else "false"


def _string(parent: ET.Element, name: str, value: str | None) -> None:
    if value is not None:
        _add(parent, name, value or None)


def _nullable(parent: ET.Element, name: str, value: str | None) -> None:
    if value is None:
        _add(parent, name, None, _NIL)
    else:
        _add(parent, name, value or None)


def _data(value: bytes) -> str | None:
    return base64.b64encode(value).decode("ascii") or None


def _single(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _real(value: float, single: bool) -> str:
    """A number as the original writes it: with 15 significant digits (7 for a single) if
    that reads back as the same number, else with 17 (9)."""
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "INF" if value > 0 else "-INF"
    if single:
        value = _single(value)
    short, full = (7, 9) if single else (15, 17)
    text = f"{value:.{short}g}"
    if (_single(float(text)) if single else float(text)) != value:
        text = f"{value:.{full}g}"
    return text.replace("e", "E")


def _value(parent: ET.Element, name: str, value: BoxedValue) -> None:
    if value is None:
        return
    if isinstance(value, ControlType):
        _add(parent, name, _CONTROL_TYPES[value], {"xsi:type": "ControlType"})
    elif isinstance(value, Number):
        if value.type in (NumberType.DOUBLE, NumberType.SINGLE):
            text = _real(float(value.value), value.type == NumberType.SINGLE)
        elif isinstance(value.value, int):
            text = str(value.value)
        else:
            raise ValueError(f"Not an integer: {value}")
        _add(parent, name, text, {"xsi:type": f"xsd:{_NUMBER_TYPES[value.type]}"})
    else:
        _add(parent, name, value or None, {"xsi:type": "xsd:string"})


def _items[T](
    parent: ET.Element,
    name: str,
    items: Iterable[T] | None,
    write: Callable[[ET.Element, T], None],
    *,
    nullable: bool = False,
) -> None:
    if items is None:
        if nullable:
            _add(parent, name, None, _NIL)
        return
    element = _add(parent, name)
    for item in items:
        write(element, item)


def _snapshot(parent: ET.Element, item: ParameterSnapshot) -> None:
    e = _add(parent, "ParameterInstanceRef")
    _string(e, "Name", item.name)
    _value(e, "Value", item.value)
    _string(e, "ParameterRefId", item.parameter_ref_id)
    _string(e, "Tag", item.tag)


def _group_snapshot(parent: ET.Element, item: GroupObjectSnapshot) -> None:
    e = _add(parent, "GroupObjectInstanceRef")
    _string(e, "GroupObjectRefId", item.group_object_ref_id)
    _string(e, "Tag", item.tag)


def _control(parent: ET.Element, item: Control) -> None:
    e = _add(parent, "ControlInstance")
    _string(e, "DisplayName", item.display_name)
    for name, number in (
        ("ColorScheme", item.color_scheme),
        ("ParentId", item.parent_id),
        ("FunctionCode", item.function_code),
        ("Index", item.index),
        ("Position", item.position),
        ("ControlSizeColumn", item.control_size_column),
        ("ControlSizeRow", item.control_size_row),
    ):
        _add(e, name, str(number))
    _add(e, "Bubble", _boolean(item.bubble))


def _navigation(parent: ET.Element, name: str, item: NavigationItem) -> None:
    e = _add(parent, name)
    _add(e, "parentId", str(item.parent_id))
    _add(e, "Id", str(item.id))
    _add(e, "Index", str(item.index))
    _add(e, "type", _CONTROL_TYPES[item.control_type])
    _add(e, "IsExpanded", _boolean(item.is_expanded))
    _items(e, "ParameterInstanceRefs", item.parameters, _snapshot)
    _items(e, "ComObjectInstanceRefs", item.group_objects, _group_snapshot)
    _items(e, "ControlInstanceCollection", item.controls, _control)
    _nullable(
        e,
        "TypePicture",
        None if item.type_picture is None else _boolean(item.type_picture),
    )
    _nullable(e, "PagePicture", item.page_picture)
    if item.page_picture_bytes is None:
        _add(e, "PagePictureBytes", None, _NIL)
    else:
        _add(e, "PagePictureBytes", _data(item.page_picture_bytes))


def _favourite(parent: ET.Element, item: Favourite) -> None:
    e = _add(parent, "FavouriteInstance")
    _nullable(e, "Buble", None if item.bubble is None else _boolean(item.bubble))
    _string(e, "name", item.name)
    _add(e, "index", str(item.index))
    _add(e, "functioncode", str(item.function_code))
    _items(e, "ParameterInstanceRefs", item.parameters, _snapshot)
    _add(e, "ControlSizeColumn", str(item.control_size_column))
    _add(e, "ControlSizeRow", str(item.control_size_row))


def _special(parent: ET.Element, item: SpecialApplication) -> None:
    e = _add(parent, "SpecApplicationInstance")
    _add(e, "Id", str(item.id))
    _string(e, "name", item.name)
    _add(e, "functioncode", str(item.function_code))


def _parameter(parent: ET.Element, item: ParameterRefValue) -> None:
    e = _add(parent, "ParameterRefInstance")
    _string(e, "Name", item.name)
    _string(e, "RefId", item.ref_id)
    _value(e, "Value", item.value)
    _string(e, "Tag", item.tag)


def _connector(parent: ET.Element, item: Connector) -> None:
    attributes = {"address": str(item.address), "send": _boolean(item.send)}
    if item.name is not None:
        attributes["name"] = item.name
    _add(parent, "ConnectorInstance", None, attributes)


def _group_object(parent: ET.Element, item: GroupObjectRefValue) -> None:
    e = _add(parent, "GroupObjectRefInstance")
    _string(e, "RefId", item.ref_id)
    _items(e, "Connectors", item.connectors, _connector)
    _string(e, "Tag", item.tag)
    _nullable(e, "Flags", None if item.flags is None else str(item.flags))
    _nullable(
        e,
        "SubTypeNumber",
        None if item.sub_type_number is None else str(item.sub_type_number),
    )


def _module(parent: ET.Element, item: ModuleInstance) -> None:
    e = _add(parent, "ModuleInstance")
    _string(e, "ModuleId", item.module_id)
    _items(e, "ParameterRefInstances", item.parameters, _parameter)
    _items(e, "GroupObjectRefInstances", item.group_objects, _group_object)


def _picture(parent: ET.Element, item: PagePicture) -> None:
    e = _add(parent, "BinayData")
    _string(e, "CustomFile", item.custom_file)
    if item.data is not None:
        _add(e, "Data", _data(item.data))


def _escape(text: str, pattern: re.Pattern[str]) -> str:
    return pattern.sub(lambda m: _ENTITIES.get(m[0]) or f"&#x{ord(m[0]):X};", text)


def _lines(element: ET.Element, depth: int, out: list[str]) -> None:
    indent = "  " * depth
    attributes = "".join(
        f' {k}="{_escape(v, _ATTRIBUTE_ESCAPES)}"' for k, v in element.attrib.items()
    )
    children = list(element)
    if children:
        out.append(f"{indent}<{element.tag}{attributes}>")
        for child in children:
            _lines(child, depth + 1, out)
        out.append(f"{indent}</{element.tag}>")
    elif element.text is None:
        out.append(f"{indent}<{element.tag}{attributes} />")
    else:
        text = _escape(element.text, _TEXT_ESCAPES)
        out.append(f"{indent}<{element.tag}{attributes}>{text}</{element.tag}>")


def write_stpl(data: ProjectData) -> bytes:
    """``data`` as the original tool writes a project file."""
    attributes = dict(_NAMESPACES)
    if data.tool_version is not None:
        attributes["ToolVersion"] = data.tool_version
    if data.application_program_version is not None:
        attributes["ApplicationProgramVersion"] = data.application_program_version
    attributes["PanelRootExpanded"] = _boolean(data.panel_root_expanded)
    root = ET.Element("Instances", attributes)
    _navigation(root, "HomeRoom", data.home_room)
    for name, items in (
        ("StartPages", data.start_pages),
        ("Floors", data.floors),
        ("Rooms", data.rooms),
        ("Pages", data.pages),
    ):
        _items(root, name, items, lambda p, i: _navigation(p, "CNBInstance", i))
    _items(root, "Favourites", data.favourites, _favourite)
    _items(root, "Alarmmessages", data.alarm_messages, _special)
    _items(root, "Scenesactuators", data.scenes_actuators, _special)
    _items(root, "Logicfunctions", data.logic_functions, _special)
    _items(root, "RTCInternals", data.rtc_internals, _special, nullable=True)
    _items(root, "Timeprograms", data.time_programs, _special, nullable=True)
    _items(root, "ParameterInstanceRefs", data.parameter_refs, _parameter)
    _items(root, "ComObjectInstanceRefs", data.group_object_refs, _group_object)
    _items(root, "ModuleInstances", data.module_instances, _module, nullable=True)
    _items(root, "PagePictures", data.page_pictures, _picture, nullable=True)
    out = ['<?xml version="1.0" encoding="utf-8"?>']
    _lines(root, 0, out)
    return checked_xml("\r\n".join(out)).encode("utf-8")


# -- reading ------------------------------------------------------------------------------


def _member(element: ET.Element, name: str) -> ET.Element | None:
    child = element.find(name)
    return None if child is None or child.get(_XSI + "nil") == "true" else child


def _text(element: ET.Element, name: str) -> str | None:
    child = _member(element, name)
    return None if child is None else child.text or ""


def _integer(element: ET.Element, name: str) -> int:
    text = _text(element, name)
    return 0 if text is None else int(text)


def _parse_boolean(text: str) -> bool:
    match text.strip():
        case "true" | "1":
            return True
        case "false" | "0":
            return False
        case _:
            raise ValueError(f"Not a Boolean: {text!r}")


def _flag(element: ET.Element, name: str, default: bool = False) -> bool:
    text = _text(element, name)
    return default if text is None else _parse_boolean(text)


def _optional_integer(element: ET.Element, name: str) -> int | None:
    text = _text(element, name)
    return None if text is None else int(text)


def _bytes(element: ET.Element, name: str) -> bytes | None:
    text = _text(element, name)
    return None if text is None else base64.b64decode(text)


def _control_type(text: str) -> ControlType:
    found = _CONTROL_NAMES.get(text.strip())
    if found is None:
        raise ValueError(f"Unknown control type {text!r}")
    return found


def _boxed(element: ET.Element, name: str) -> BoxedValue:
    child = _member(element, name)
    if child is None:
        return None
    kind = (child.get(_XSI + "type") or "").rpartition(":")[2]
    text = child.text or ""
    if kind == "string":
        return text
    if kind == "ControlType":
        return _control_type(text)
    number = _NUMBER_NAMES.get(kind)
    if number is None:
        raise ValueError(f"Unsupported value type {kind!r} of {name}")
    if number == NumberType.SINGLE:
        return Number(_single(float(text)), number)
    if number == NumberType.DOUBLE:
        return Number(float(text), number)
    return Number(int(text), number)


def _read_items[T](
    element: ET.Element, name: str, item: str, read: Callable[[ET.Element], T]
) -> tuple[T, ...] | None:
    container = _member(element, name)
    if container is None:
        return None
    return tuple(read(child) for child in container if child.tag == item)


def _read_snapshot(e: ET.Element) -> ParameterSnapshot:
    return ParameterSnapshot(
        name=_text(e, "Name"),
        value=_boxed(e, "Value"),
        parameter_ref_id=_text(e, "ParameterRefId"),
        tag=_text(e, "Tag"),
    )


def _read_group_snapshot(e: ET.Element) -> GroupObjectSnapshot:
    return GroupObjectSnapshot(
        group_object_ref_id=_text(e, "GroupObjectRefId"), tag=_text(e, "Tag")
    )


def _read_control(e: ET.Element) -> Control:
    return Control(
        display_name=_text(e, "DisplayName"),
        color_scheme=_integer(e, "ColorScheme"),
        parent_id=_integer(e, "ParentId"),
        function_code=_integer(e, "FunctionCode"),
        index=_integer(e, "Index"),
        position=_integer(e, "Position"),
        control_size_column=_integer(e, "ControlSizeColumn"),
        control_size_row=_integer(e, "ControlSizeRow"),
        bubble=_flag(e, "Bubble"),
    )


def _read_navigation(e: ET.Element) -> NavigationItem:
    kind = _text(e, "type")
    type_picture = _text(e, "TypePicture")
    return NavigationItem(
        parent_id=_integer(e, "parentId"),
        id=_integer(e, "Id"),
        index=_integer(e, "Index"),
        control_type=ControlType.NO_TYPE if kind is None else _control_type(kind),
        is_expanded=_flag(e, "IsExpanded"),
        parameters=_read_items(
            e, "ParameterInstanceRefs", "ParameterInstanceRef", _read_snapshot
        ),
        group_objects=_read_items(
            e, "ComObjectInstanceRefs", "GroupObjectInstanceRef", _read_group_snapshot
        ),
        controls=_read_items(
            e, "ControlInstanceCollection", "ControlInstance", _read_control
        ),
        type_picture=None if type_picture is None else _parse_boolean(type_picture),
        page_picture=_text(e, "PagePicture"),
        page_picture_bytes=_bytes(e, "PagePictureBytes"),
    )


def _read_favourite(e: ET.Element) -> Favourite:
    bubble = _text(e, "Buble")
    return Favourite(
        bubble=None if bubble is None else _parse_boolean(bubble),
        name=_text(e, "name"),
        index=_integer(e, "index"),
        function_code=_integer(e, "functioncode"),
        control_size_column=_integer(e, "ControlSizeColumn"),
        control_size_row=_integer(e, "ControlSizeRow"),
        parameters=_read_items(
            e, "ParameterInstanceRefs", "ParameterInstanceRef", _read_snapshot
        ),
    )


def _read_special(e: ET.Element) -> SpecialApplication:
    return SpecialApplication(
        id=_integer(e, "Id"),
        name=_text(e, "name"),
        function_code=_integer(e, "functioncode"),
    )


def _read_parameter(e: ET.Element) -> ParameterRefValue:
    return ParameterRefValue(
        name=_text(e, "Name"),
        ref_id=_text(e, "RefId"),
        value=_boxed(e, "Value"),
        tag=_text(e, "Tag"),
    )


def _read_connector(e: ET.Element) -> Connector:
    return Connector(
        address=int(e.get("address", "0")),
        send=_parse_boolean(e.get("send", "false")),
        name=e.get("name"),
    )


def _read_group_object(e: ET.Element) -> GroupObjectRefValue:
    return GroupObjectRefValue(
        ref_id=_text(e, "RefId"),
        connectors=_read_items(e, "Connectors", "ConnectorInstance", _read_connector)
        or (),
        tag=_text(e, "Tag"),
        flags=_optional_integer(e, "Flags"),
        sub_type_number=_optional_integer(e, "SubTypeNumber"),
    )


def _read_module(e: ET.Element) -> ModuleInstance:
    return ModuleInstance(
        module_id=_text(e, "ModuleId"),
        parameters=_read_items(
            e, "ParameterRefInstances", "ParameterRefInstance", _read_parameter
        )
        or (),
        group_objects=_read_items(
            e, "GroupObjectRefInstances", "GroupObjectRefInstance", _read_group_object
        )
        or (),
    )


def _read_picture(e: ET.Element) -> PagePicture:
    return PagePicture(custom_file=_text(e, "CustomFile"), data=_bytes(e, "Data"))


def read_stpl(data: bytes) -> ProjectData:
    """Parse a project file of the original tool."""
    try:
        root = ET.fromstring(data)
        if root.tag != "Instances":
            raise ValueError(f"Unexpected root element {root.tag}")
        home = _member(root, "HomeRoom")

        def navigation(name: str) -> tuple[NavigationItem, ...]:
            return _read_items(root, name, "CNBInstance", _read_navigation) or ()

        def specials(name: str) -> tuple[SpecialApplication, ...] | None:
            return _read_items(root, name, "SpecApplicationInstance", _read_special)

        return ProjectData(
            application_program_version=root.get("ApplicationProgramVersion"),
            tool_version=root.get("ToolVersion"),
            panel_root_expanded=_parse_boolean(root.get("PanelRootExpanded", "true")),
            home_room=NavigationItem() if home is None else _read_navigation(home),
            start_pages=navigation("StartPages"),
            floors=navigation("Floors"),
            rooms=navigation("Rooms"),
            pages=navigation("Pages"),
            favourites=_read_items(
                root, "Favourites", "FavouriteInstance", _read_favourite
            )
            or (),
            alarm_messages=specials("Alarmmessages") or (),
            scenes_actuators=specials("Scenesactuators") or (),
            logic_functions=specials("Logicfunctions") or (),
            rtc_internals=specials("RTCInternals"),
            time_programs=specials("Timeprograms"),
            parameter_refs=_read_items(
                root, "ParameterInstanceRefs", "ParameterRefInstance", _read_parameter
            )
            or (),
            group_object_refs=_read_items(
                root,
                "ComObjectInstanceRefs",
                "GroupObjectRefInstance",
                _read_group_object,
            )
            or (),
            module_instances=_read_items(
                root, "ModuleInstances", "ModuleInstance", _read_module
            )
            or (),
            page_pictures=_read_items(root, "PagePictures", "BinayData", _read_picture)
            or (),
        )
    except (ET.ParseError, ValueError) as exc:
        raise ValueError(f"Invalid SmartTouch project file: {exc}") from exc


# -- importing and exporting a device -----------------------------------------------------


def _zeroed(item_id: str) -> str:
    """An id of the application with its hash as a file holds it (``0000``)."""
    return _HASH.sub(r"\g<1>0000", item_id)


def colour_types(program: ApplicationProgram) -> set[str]:
    types = program.static.parameter_types
    return {
        t.name
        for t in (types.parameter_type if types is not None else ())
        if isinstance(t.choice, ParameterTypeTypeColor)
    }


def _com_object_refs(program: ApplicationProgram) -> dict[str, list[ComObjectRef]]:
    """The com object refs of the application (key ``""``) and of each module definition."""
    found: dict[str, list[ComObjectRef]] = {}
    refs = program.static.com_object_refs
    found[""] = list(refs.com_object_ref) if refs is not None else []
    for md in program.module_defs.module_def if program.module_defs else ():
        refs = md.static.com_object_refs
        found[md.id] = list(refs.com_object_ref) if refs is not None else []
    return found


def _is_special(ref: Ref) -> bool:
    return any(name in ref.name for name in _SPECIAL_NAMES)


def _skipped(ref: Ref) -> bool:
    """A file never sets string pointers nor parameters the application computes."""
    return "-oPtr_" in ref.name or ref.calculated


def value_text(ref: Ref, value: BoxedValue, colours: set[str]) -> str:
    """A value of a file as the parameter value ``ref`` takes."""
    if value is None:
        return ref.default
    if isinstance(value, str):
        return value
    if isinstance(value, ControlType):
        return str(int(value))
    if ref.type_name in colours:
        return f"#{int(value.value) & 0xFFFFFF:06X}"
    if isinstance(value.value, float):
        return _real(value.value, value.type == NumberType.SINGLE)
    return str(value.value)


def _boxed_value(ref: Ref, text: str, colours: set[str]) -> BoxedValue:
    """A parameter value as a file holds it: as the runtime type of its parameter type."""
    try:
        if ref.type_name in colours:
            return Number(int(text.lstrip("#"), 16), NumberType.UINT32)
        kind = _KIND_TYPES.get(ref.kind)
        if kind == NumberType.DOUBLE:
            return Number(float(text), kind)
        if kind is not None:
            return Number(int(text), kind)
    except ValueError:
        pass
    return text


@dataclass(frozen=True)
class Import:
    """What importing a project file sets on a device, whose parameters are all reset to their
    defaults and whose group objects are all unlinked first."""

    parameters: dict[str, str]
    """Values of application parameters by ref id, set first."""
    modules: dict[str, dict[str, str]]
    """Values of module parameters by module instance and ref id, set next in the instances
    that exist then."""
    group_objects: tuple[GroupObjectRefValue, ...]
    """Group objects by com object ref id (of the instance for a module's): the group
    addresses to link with their send flag and name, the communication flags (:class:`Flag`)
    and the datapoint subtype number where given. Only active group objects take them, a link
    only a group address of their size or of no size."""
    set_up: bool
    """Whether the panel has its main homepage once the values are set."""
    favourites: tuple[Favourite, ...]
    """The file's favourite controls, their parameter snapshots on the refs of this version."""


def _compatible(version: str | None, current: str) -> bool:
    """Whether a file of the application version ``version`` (``v{manufacturer}_{number}_
    {version}``) imports into ``current``: one of the same application number, not of a newer
    version; the manufacturer is not compared."""
    theirs = [p.strip() for p in (version or "").split("_") if p]
    ours = [p.strip() for p in current.split("_") if p]
    if len(theirs) != len(ours) or len(ours) < 2 or theirs[1] != ours[1]:
        return False
    if len(ours) == 2:
        return True
    try:
        return int(theirs[2], 16) <= int(ours[2], 16)
    except ValueError:
        return False


def _evaluation(
    found: Layout, values: Mapping[str, str]
) -> tuple[Callable[[str], str], Callable[[str], bool]]:
    """A ref's value and whether a parameter or group object ref is active, on a device
    whose parameters have ``values`` and otherwise their defaults."""

    def value(ref_id: str) -> str:
        given = values.get(ref_id)
        return given if given is not None else found.ref_of(ref_id).default

    def active(ref_id: str) -> bool:
        return any(
            all(satisfies(test, value(gate)) for gate, test in chain)
            for chain in found.chains_of(ref_id)
        )

    return value, active


def _imported(
    program: ApplicationProgram,
    found: Layout,
    parameters: dict[str, str],
    modules: dict[str, dict[str, str]],
    group_objects: Iterable[GroupObjectRefValue],
    favourites: tuple[Favourite, ...],
) -> Import:
    value, active = _evaluation(
        found, {**parameters, **{r: v for m in modules.values() for r, v in m.items()}}
    )
    return Import(
        parameters,
        modules,
        tuple(group_objects),
        SmartTouch(program, value, active).is_set_up(),
        favourites,
    )


def plan_import(data: ProjectData, program: ApplicationProgram) -> Import:
    """What a project file sets on a device of ``program``: one of the same application number
    and of this version or an older one. Of this version refs are matched by id, the first
    entry of a ref counting; an older one (and any of a panel that takes every file by its
    tags) is matched by names and tags (see :func:`_plan_older`)."""
    found = layout(program)
    version = application_program_version(found.app_id)
    if not _compatible(data.application_program_version, version):
        raise ValueError(
            f"The project file is for {data.application_program_version}, "
            f"not for {version}"
        )
    if data.application_program_version != version or profile_of(program.id).force_tag:
        return _plan_older(data, program, found)
    colours = colour_types(program)
    entries: dict[str, ParameterRefValue] = {}
    for entry in data.parameter_refs:
        if entry.ref_id is not None:
            entries.setdefault(entry.ref_id, entry)
    parameters: dict[str, str] = {}
    for ref_id in found.order:
        ref = found.refs[ref_id]
        entry = entries.get(_zeroed(ref_id))
        if entry is not None and not _skipped(ref):
            parameters[ref_id] = value_text(ref, entry.value, colours)

    com_objects = _com_object_refs(program)

    def linked(
        items: Iterable[GroupObjectRefValue],
        refs: Iterable[ComObjectRef],
        slot: Slot | None,
    ) -> list[GroupObjectRefValue]:
        ids = {_zeroed(r.id): r.id for r in refs}
        return [
            replace(g, ref_id=slot.qualify(ids[g.ref_id]) if slot else ids[g.ref_id])
            for g in items
            if g.ref_id in ids
        ]

    group_objects = linked(data.group_object_refs, com_objects[""], None)
    modules: dict[str, dict[str, str]] = {}
    for module in data.module_instances:
        place = found.slots.get(f"{rehashed(module.module_id or '', found)}_MI-1")
        if place is None:
            continue
        slot = place[0].slots[place[1]]
        refs = {_zeroed(r): r for r in found.definitions[slot.definition].refs}
        values = modules.setdefault(slot.instance, {})
        for entry in module.parameters:
            ref_id = refs.get(entry.ref_id or "")
            if ref_id is None or slot.qualify(ref_id) in values:
                continue
            ref = found.refs[ref_id]
            if not _skipped(ref):
                values[slot.qualify(ref_id)] = value_text(ref, entry.value, colours)
        group_objects += linked(
            module.group_objects, com_objects.get(slot.definition, ()), slot
        )
    return _imported(
        program, found, parameters, modules, group_objects, data.favourites
    )


def _is_special_name(name: str | None) -> bool:
    return bool(name) and any(special in (name or "") for special in _SPECIAL_NAMES)


def _older_entry(
    ref: Ref, entries: Iterable[ParameterRefValue]
) -> ParameterRefValue | None:
    """The entry of an older file an active application ref takes (see :func:`_plan_older`)."""
    if _is_special(ref):
        return next((e for e in entries if e.name == ref.name), None)
    return next(
        (
            e
            for e in entries
            if (ref.tag and e.tag == ref.tag) or (ref.name and e.name == ref.name)
        ),
        None,
    )


def _older_ref(
    entry: ParameterRefValue | ParameterSnapshot,
    refs: Iterable[str],
    info: Callable[[str], Ref],
    active: Callable[[str], bool],
) -> str | None:
    """The ref of a module instance or favourite control an entry of an older file takes (see
    :func:`_plan_older`)."""
    if _is_special_name(entry.name):
        return next((r for r in refs if active(r) and info(r).name == entry.name), None)
    return next(
        (
            r
            for r in refs
            if (entry.tag and active(r) and info(r).tag == entry.tag)
            or (entry.name and info(r).name == entry.name)
        ),
        None,
    )


def _plan_older(
    data: ProjectData, program: ApplicationProgram, found: Layout
) -> Import:
    """What a file of an older version of the application sets, its entries matched as they
    are set one after another, each ref active or not by the values set before it.

    In the order of the application's refs, an active one (no string pointer) takes the first
    entry left with its name if its name is a special one, else the first with its tag or its
    name; a parameter the application computes takes its entry without its value. A module
    instance is the one whose module id ends like the file's after ``_MD-``; there each entry,
    in the file's order, takes the first ref left of its name, among the active ones if the
    name is a special one, else an active one of its tag or any one of its name. Group objects
    are taken by the first active one of their tag, in a module instance also by the end of
    their id after ``_MD-``."""
    colours = colour_types(program)
    values: dict[str, str] = {}
    _, active = _evaluation(found, values)
    entries = list(data.parameter_refs)
    parameters: dict[str, str] = {}
    for ref_id in found.order:
        ref = found.refs[ref_id]
        if "-oPtr_" in ref.name or not active(ref_id):
            continue
        entry = _older_entry(ref, entries)
        if entry is None:
            continue
        entries.remove(entry)
        if not ref.calculated:
            parameters[ref_id] = values[ref_id] = value_text(ref, entry.value, colours)

    slots = [slot for channel in found.channels.values() for slot in channel.slots]
    placed: list[tuple[ModuleInstance, Slot]] = []
    modules: dict[str, dict[str, str]] = {}
    for module in data.module_instances:
        parts = [p for p in (module.module_id or "").split("_MD-") if p]
        if len(parts) != 2:
            continue
        end = f"MD-{parts[1].strip()}"
        slot = next((s for s in slots if s.module.endswith(end)), None)
        if slot is None:
            continue
        placed.append((module, slot))
        refs = found.instance_refs(slot)
        into = modules.setdefault(slot.instance, {})

        def info(ref_id: str, slot: Slot = slot) -> Ref:
            return found.definition_ref(slot, ref_id)

        for entry in module.parameters:
            if not refs:
                break
            ref_id = _older_ref(entry, refs, info, active)
            if ref_id is None:
                continue
            refs.remove(ref_id)
            ref = info(ref_id)
            if "-oPtr_" not in ref.name:
                into[ref_id] = values[ref_id] = value_text(ref, entry.value, colours)

    com_objects = _com_object_refs(program)
    group_objects: list[GroupObjectRefValue] = []
    for g in data.group_object_refs:
        found_ref = next(
            (r for r in com_objects[""] if g.tag and r.tag == g.tag and active(r.id)),
            None,
        )
        if found_ref is not None:
            group_objects.append(replace(g, ref_id=found_ref.id))
    for module, slot in placed:
        for g in module.group_objects:
            parts = [p for p in (g.ref_id or "").split("_MD-") if p]
            end = parts[1].strip() if len(parts) == 2 else ""
            found_ref = next(
                (
                    r
                    for r in com_objects.get(slot.definition, ())
                    if active(slot.qualify(r.id))
                    and ((r.tag and r.tag == g.tag) or (end and r.id.endswith(end)))
                ),
                None,
            )
            if found_ref is not None:
                group_objects.append(replace(g, ref_id=slot.qualify(found_ref.id)))
    favourites = tuple(_older_favourite(f, found, colours) for f in data.favourites)
    return _imported(program, found, parameters, modules, group_objects, favourites)


def _older_favourite(item: Favourite, found: Layout, colours: set[str]) -> Favourite:
    """A favourite control of an older file with its parameter snapshot on the refs of this
    version: of the module definition whose id ends like theirs after ``_MD-``, each entry in
    order taking a ref as an entry of a module instance does, active or not by the favourite's
    values taken before it. An entry without a ref is kept as it is."""
    entries = item.parameters or ()
    end = next(
        (
            f"_MD-{parts[1].split('_')[0]}"
            for e in entries
            if len(parts := (e.parameter_ref_id or "").split("_MD-")) == 2
        ),
        None,
    )
    definition = next(
        (d for d in found.definitions.values() if end and d.id.endswith(end)), None
    )
    if definition is None:
        return item
    refs = list(definition.refs)
    values: dict[str, str] = {}

    def value(ref_id: str) -> str:
        given = values.get(ref_id)
        return given if given is not None else found.refs[ref_id].default

    def active(ref_id: str) -> bool:
        return any(
            all(satisfies(test, value(gate)) for gate, test in chain)
            for chain in definition.chains.get(ref_id, ())
        )

    mapped: list[ParameterSnapshot] = []
    for entry in entries:
        ref_id = _older_ref(entry, refs, found.refs.__getitem__, active)
        if ref_id is None:
            mapped.append(entry)
            continue
        refs.remove(ref_id)
        ref = found.refs[ref_id]
        if "-oPtr_" not in ref.name:
            values[ref_id] = value_text(ref, entry.value, colours)
        mapped.append(replace(entry, parameter_ref_id=_zeroed(ref_id)))
    return replace(item, parameters=tuple(mapped))


def rehashed(item_id: str, found: Layout) -> str:
    """An id as a file holds it (hash ``0000``) with the hash of the application of ``found``."""
    return _HASH.sub(rf"\g<1>{found.app_id[-4:]}", item_id)


def build_export(
    program: ApplicationProgram,
    value: Values,
    active: Callable[[str], bool],
    group_objects: Iterable[GroupObjectRefValue] = (),
    previous: ProjectData | None = None,
) -> ProjectData:
    """The project file of a device of ``program``: the navigation data of its panel, as kept
    beside the parameters (with what only that holds kept from ``previous``), and the device's
    parameter values, group objects and module instances.

    ``value`` gives a ref's current value, ``active`` whether a ref is active.
    ``group_objects`` are the device's group objects by com object ref id (of the instance for a
    module's), with their links and, where they differ from the product's, their flags
    (:class:`Flag`) and datapoint subtype number. A file lists a parameter whose value is not
    its default or whose name is a special one, of a module instance only the active ones; a
    group object only when it is linked or its flags or subtype differ."""
    touch = SmartTouch(program, value, active)
    found = touch.layout
    colours = colour_types(program)
    navigation = project_data(touch, value, found.app_id, previous)

    def entry(ref: Ref, ref_id: str) -> ParameterRefValue | None:
        current = value(ref_id)
        boxed = _boxed_value(ref, ref.default if current is None else current, colours)
        special = _is_special(ref)
        if not special and boxed == _boxed_value(ref, ref.default, colours):
            return None
        return ParameterRefValue(
            name=ref.name if special or not ref.tag else None,
            ref_id=_zeroed(ref.id),
            value=boxed,
            tag=ref.tag or None,
        )

    parameters = [e for r in found.order if (e := entry(found.refs[r], r)) is not None]

    com_objects = _com_object_refs(program)
    by_id: dict[str, GroupObjectRefValue] = {}
    for g in group_objects:
        if g.ref_id is not None and (
            g.connectors or g.flags is not None or g.sub_type_number is not None
        ):
            by_id[g.ref_id] = g

    def exported(
        refs: Iterable[ComObjectRef], slot: Slot | None
    ) -> list[GroupObjectRefValue]:
        out: list[GroupObjectRefValue] = []
        for ref in refs:
            g = by_id.get(slot.qualify(ref.id) if slot else ref.id)
            if g is not None:
                out.append(replace(g, ref_id=_zeroed(ref.id), tag=ref.tag or None))
        return out

    modules: list[ModuleInstance] = []
    for instance in sorted(found.slots, key=_instance_order):
        channel, n = found.slots[instance]
        slot = channel.slots[n]
        refs = [r for r in found.instance_refs(slot) if active(r)]
        if not refs:
            continue
        modules.append(
            ModuleInstance(
                module_id=_zeroed(slot.module),
                parameters=tuple(
                    e
                    for r in refs
                    if (e := entry(found.definition_ref(slot, r), r)) is not None
                ),
                group_objects=tuple(
                    exported(com_objects.get(slot.definition, ()), slot)
                ),
            )
        )

    def stored(items: tuple[NavigationItem, ...]) -> tuple[NavigationItem, ...]:
        # The tool keeps the numbers it wrote itself unsigned until a project is opened
        # again; a file holds every value as the runtime type of its parameter type.
        def retyped(p: ParameterSnapshot) -> ParameterSnapshot:
            ref = found.refs.get(rehashed(p.parameter_ref_id or "", found))
            kind = None if ref is None else _KIND_TYPES.get(ref.kind)
            if isinstance(p.value, Number) and kind is not None:
                return replace(p, value=Number(p.value.value, kind))
            return p

        return tuple(
            replace(i, parameters=tuple(map(retyped, i.parameters)))
            if i.parameters is not None
            else i
            for i in items
        )

    return replace(
        navigation,
        start_pages=stored(navigation.start_pages),
        floors=stored(navigation.floors),
        rooms=stored(navigation.rooms),
        pages=stored(navigation.pages),
        parameter_refs=tuple(parameters),
        group_object_refs=tuple(exported(com_objects[""], None)),
        module_instances=tuple(modules),
    )


def _instance_order(instance: str) -> tuple[int, int]:
    match = re.search(r"_MD-(\d+)_M-(\d+)_MI-1$", instance)
    return (int(match[1]), int(match[2])) if match else (0, 0)
