"""Read and write the SmartTouch commissioning blob: a BinaryFormatter graph of CTProjectData.

The writer reproduces the records, object ids and member metadata that the original
serializer produces for the same data. Lists are written as if filled item by item (capacity
4, 8, 16, ..., `_version` = item count, empty lists share one array per element type), every
empty string is one shared instance and every other string, list and object is distinct.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import IntEnum

from xknxeditor.vendor.powertool.nrbf import (
    ArrayInfo,
    ClassInfo,
    Document,
    Record,
    Reference,
    TypeInfo,
    Value,
    read_document,
    write_document,
)

BLOB_NAME = "CommissioningTool"

_MSCORLIB = (
    "mscorlib, Version=4.0.0.0, Culture=neutral, PublicKeyToken=b77a5c561934e089"
)
_LIBRARY = 2
_EMPTY = object()


@dataclass(frozen=True)
class Tool:
    """A configuration tool that writes the blob: the assembly its types are in and their
    namespace."""

    assembly: str
    version: str
    namespace: str
    group_object_flags: bool = True
    """Whether its GroupObjectRefInstance has the members Flags and SubTypeNumber."""
    backing_fields_last: bool = False
    """Whether a class's property backing fields come after its other fields."""

    @property
    def library(self) -> str:
        return (
            f"{self.assembly}, Version={self.version}, Culture=neutral, "
            "PublicKeyToken=4479562c9fa1ccaf"
        )

    @property
    def model(self) -> str:
        return f"{self.namespace}.Model."

    @property
    def ui(self) -> str:
        return f"{self.namespace}.CTUI.Model."

    @property
    def control_type(self) -> str:
        return f"{self.namespace}.CTUI.Enums.ControlType"


TOUCH = Tool("BJE.CommissioningTool.CTUI", "1.3.11.0", "BJE.CommissioningTool")
"""The Busch-Jaeger tool of the SmartTouch 7, IP-Touch, RoomTouch and FTS display."""
ABB_TOUCH = Tool("ABB.CommissioningTool.CTUI", "1.3.11.0", "BJE.CommissioningTool")
SMARTTOUCH_10 = Tool("BJE.SmartTouch10.CTUI", "1.1.24.0", "BJE.SmartTouch10")
ABB_SMARTTOUCH_10 = Tool(
    "ABB.SmartTouch10.CTUI",
    "1.1.16.0",
    "ABB.SmartTouch10",
    group_object_flags=False,
    backing_fields_last=True,
)
TOOLS = (TOUCH, ABB_TOUCH, SMARTTOUCH_10, ABB_SMARTTOUCH_10)
TOOL_VERSION = TOUCH.version


def tool_for(application_id: str) -> Tool:
    """The tool that configures the application ``application_id`` (``M-0007_A-6136-60-...``):
    the SmartTouch 10 (program 6136, version 5x to 7x) has a tool of its own, ABB (M-0002) its
    own variant of each."""
    abb = application_id.startswith("M-0002_")
    number, _, version = application_id.partition("_A-")[2].partition("-")
    smarttouch_10 = number == "6136" and version[:1] in ("5", "6", "7")
    if smarttouch_10:
        return ABB_SMARTTOUCH_10 if abb else SMARTTOUCH_10
    return ABB_TOUCH if abb else TOUCH


_BOOLEAN, _BYTE, _INT32, _UINT16, _UINT32 = 1, 2, 8, 14, 15


class ControlType(IntEnum):
    NO_TYPE = 0
    HOMEPAGE = 10
    EXTRA_PAGE = 20
    FLOOR = 30
    ROOM = 40
    PAGE = 50
    CONTROL = 60
    TIME_PROGRAM = 4300
    RTC_INTERNAL = 5020
    LOGIC_FUNCTION = 5100
    ALARM_MESSAGE = 5200
    SCENES_ACTUATOR = 5300


class NumberType(IntEnum):
    """Runtime type of a boxed number, as its NRBF primitive code."""

    DOUBLE = 6
    INT32 = 8
    INT64 = 9
    SINGLE = 11
    UINT32 = 15
    UINT64 = 16


@dataclass(frozen=True)
class Number:
    value: int | float
    type: NumberType = NumberType.INT32


type BoxedValue = Number | ControlType | str | None


@dataclass(frozen=True)
class ParameterSnapshot:
    """ParameterInstanceRef: one parameter value kept with a tree item or favourite."""

    name: str | None = None
    value: BoxedValue = None
    parameter_ref_id: str | None = None
    tag: str | None = None


@dataclass(frozen=True)
class GroupObjectSnapshot:
    """GroupObjectInstanceRef of a tree item."""

    group_object_ref_id: str | None = None
    tag: str | None = None


@dataclass(frozen=True)
class Control:
    """ControlInstance: a control frame placed on a page."""

    display_name: str | None = None
    color_scheme: int = 0
    parent_id: int = 0
    function_code: int = 0
    index: int = 0
    position: int = 0
    control_size_column: int = 0
    control_size_row: int = 0
    bubble: bool = False


@dataclass(frozen=True)
class NavigationItem:
    """CNBInstance: a homepage, floor, room or page of the navigation tree."""

    parent_id: int = 0
    id: int = 0
    index: int = 0
    control_type: ControlType = ControlType.NO_TYPE
    is_expanded: bool = False
    parameters: tuple[ParameterSnapshot, ...] | None = None
    group_objects: tuple[GroupObjectSnapshot, ...] | None = None
    controls: tuple[Control, ...] | None = None
    type_picture: bool | None = None
    page_picture: str | None = None
    page_picture_bytes: bytes | None = None


@dataclass(frozen=True)
class Favourite:
    bubble: bool | None = None
    name: str | None = None
    index: int = 0
    function_code: int = 0
    control_size_column: int = 0
    control_size_row: int = 0
    parameters: tuple[ParameterSnapshot, ...] | None = None


@dataclass(frozen=True)
class SpecialApplication:
    """SpecApplicationInstance: an alarm message, scene, logic function, RTC or time program."""

    id: int = 0
    name: str | None = None
    function_code: int = 0


@dataclass(frozen=True)
class Connector:
    address: int = 0
    send: bool = False
    name: str | None = None


@dataclass(frozen=True)
class ParameterRefValue:
    """ParameterRefInstance of the full parameter export."""

    name: str | None = None
    ref_id: str | None = None
    value: BoxedValue = None
    tag: str | None = None


@dataclass(frozen=True)
class GroupObjectRefValue:
    """GroupObjectRefInstance of the full group object export."""

    ref_id: str | None = None
    connectors: tuple[Connector, ...] = ()
    tag: str | None = None
    flags: int | None = None
    sub_type_number: int | None = None


@dataclass(frozen=True)
class ModuleInstance:
    module_id: str | None = None
    parameters: tuple[ParameterRefValue, ...] = ()
    group_objects: tuple[GroupObjectRefValue, ...] = ()


@dataclass(frozen=True)
class PagePicture:
    custom_file: str | None = None
    data: bytes | None = None


@dataclass(frozen=True)
class ProjectData:
    """CTProjectData, the content of the `CommissioningTool` blob."""

    application_program_version: str | None
    tool_version: str | None = TOOL_VERSION
    panel_root_expanded: bool = True
    home_room: NavigationItem = NavigationItem()
    start_pages: tuple[NavigationItem, ...] = ()
    floors: tuple[NavigationItem, ...] = ()
    rooms: tuple[NavigationItem, ...] = ()
    pages: tuple[NavigationItem, ...] = ()
    favourites: tuple[Favourite, ...] = ()
    alarm_messages: tuple[SpecialApplication, ...] = ()
    scenes_actuators: tuple[SpecialApplication, ...] = ()
    logic_functions: tuple[SpecialApplication, ...] = ()
    rtc_internals: tuple[SpecialApplication, ...] | None = ()
    time_programs: tuple[SpecialApplication, ...] | None = ()
    parameter_refs: tuple[ParameterRefValue, ...] = ()
    group_object_refs: tuple[GroupObjectRefValue, ...] = ()
    module_instances: tuple[ModuleInstance, ...] = ()
    page_pictures: tuple[PagePicture, ...] = ()
    tool: Tool = TOUCH
    """The tool the blob is written for (not a member of the blob)."""


def _list_type(element: str, tool: Tool) -> str:
    return f"System.Collections.Generic.List`1[[{element}, {tool.library}]]"


def _nullable_type(name: str, has_value: bool) -> str:
    # The first instance of a class fixes the metadata: the value's own type when set.
    return (
        f"System.{name}"
        if has_value
        else f"System.Nullable`1[[System.{name}, {_MSCORLIB}]]"
    )


def _class(name: str) -> TypeInfo:
    return TypeInfo(4, name, _LIBRARY)


def _system(name: str) -> TypeInfo:
    return TypeInfo(3, name)


_STRING = TypeInfo(1)
_OBJECT = TypeInfo(2)
_BYTES = TypeInfo(7, _BYTE)


class _Names:
    """The type names of a tool: the classes and, for a collection class, its element."""

    def __init__(self, tool: Tool) -> None:
        self.tool = tool
        model, ui = tool.model, tool.ui
        self.project = model + "CTProjectData"
        self.cnb = model + "CNBInstance"
        self.favourite = model + "FavouriteInstance"
        self.special = model + "SpecApplicationInstance"
        self.parameter_ref = model + "ParameterRefInstance"
        self.group_object_ref = model + "GroupObjectRefInstance"
        self.connector = model + "ConnectorInstance"
        self.module_instance = model + "EtsModuleInstance"
        self.page_picture = model + "PagePicture"
        self.parameters = (
            ui + "ParameterInstanceRef",
            ui + "ParameterInstanceRefCollection",
        )
        self.group_objects = (
            ui + "GroupObjectInstanceRef",
            ui + "GroupObjectInstanceRefCollection",
        )
        self.controls = (ui + "ControlInstance", ui + "ControlInstanceCollection")
        self.control_type = tool.control_type


type _Emit = Callable[[int], None]


@dataclass(frozen=True)
class _Member:
    name: str
    type: TypeInfo
    value: Value
    primitive: int | None = None


class _Writer:
    """Assign object ids in the serializer's order and build the record graph."""

    def __init__(self, tool: Tool) -> None:
        self.names = _Names(tool)
        self.objects: dict[int, Value] = {}
        self.classes: dict[int, ClassInfo] = {}
        self.arrays: dict[int, ArrayInfo] = {}
        self.primitives: dict[tuple[int, str | int], int] = {}
        self.metadata: dict[str, ClassInfo] = {}
        self.ids: dict[object, int] = {}
        self.queue: deque[tuple[int, _Emit]] = deque()
        self.counter = 1
        self.previous: object = None
        self.previous_id = 0

    def identify(self, token: object) -> tuple[int, bool]:
        # The same object passed twice in a row keeps its id without taking a new number.
        if token == self.previous:
            return self.previous_id, False
        number = self.counter
        self.counter += 1
        known = self.ids.get(token)
        if known is None:
            self.ids[token] = known = number
        self.previous, self.previous_id = token, known
        return known, known == number

    def schedule(self, emit: _Emit, token: object | None = None) -> Reference:
        identity, new = self.identify(object() if token is None else token)
        if new:
            self.queue.append((identity, emit))
        return Reference(identity)

    def build(self, data: ProjectData) -> Document:
        root = self.schedule(lambda identity: self.project(identity, data))
        library, _ = self.identify(object())
        while self.queue:
            identity, emit = self.queue.popleft()
            emit(identity)
        return Document(
            root,
            self.objects,
            0,
            {library: self.names.tool.library},
            self.classes,
            self.arrays,
            self.primitives,
        )

    def record(
        self, identity: int, name: str, library: int | None, members: Sequence[_Member]
    ) -> None:
        info = self.metadata.setdefault(
            name,
            ClassInfo(
                name,
                tuple(m.name for m in members),
                tuple(m.type for m in members),
                library,
            ),
        )
        self.objects[identity] = Record(name, {m.name: m.value for m in members})
        self.classes[identity] = info
        for member in members:
            if member.primitive is not None:
                self.primitives[identity, member.name] = member.primitive

    # Member values, created in member order because they take object ids.

    def string(self, value: str | None) -> Reference | None:
        if value is None:
            return None
        identity, new = self.identify(_EMPTY if value == "" else object())
        if new:
            self.objects[identity] = value
        return Reference(identity)

    def enum_record(self, identity: int, value: ControlType) -> None:
        self.record(
            identity,
            self.names.control_type,
            _LIBRARY,
            [_Member("value__", TypeInfo(0, _UINT32), int(value))],
        )

    def enum(self, value: ControlType) -> Reference:
        """Write an enum field in place; its negative id still takes a number."""
        identity = -self.counter
        self.counter += 1
        self.enum_record(identity, value)
        return Reference(identity)

    def boxed(self, name: str, value: BoxedValue) -> _Member:
        if isinstance(value, ControlType):
            # A boxed enum is an object of its own, written after the current one.
            return _Member(
                name, _OBJECT, self.schedule(lambda i: self.enum_record(i, value))
            )
        if isinstance(value, Number):
            return _Member(name, _OBJECT, value.value, int(value.type))
        return _Member(name, _OBJECT, self.string(value))

    def string_member(self, name: str, value: str | None) -> _Member:
        return _Member(name, _STRING, self.string(value))

    def nullable(self, name: str, clr: str, code: int, value: int | None) -> _Member:
        return _Member(
            name,
            _system(_nullable_type(clr, value is not None)),
            value,
            None if value is None else code,
        )

    def bytes_member(self, name: str, value: bytes | None) -> _Member:
        if value is None:
            return _Member(name, _BYTES, None)

        def emit(identity: int) -> None:
            self.objects[identity] = bytes(value)
            self.arrays[identity] = ArrayInfo(15, TypeInfo(0, _BYTE))

        return _Member(name, _BYTES, self.schedule(emit))

    def list_member[T](
        self,
        name: str,
        element: str,
        items: Sequence[T] | None,
        emit_item: Callable[[int, T], None],
        collection: str | None = None,
    ) -> _Member:
        member_type = (
            _class(collection)
            if collection
            else _system(_list_type(element, self.names.tool))
        )
        if items is None:
            return _Member(name, member_type, None)
        return _Member(
            name,
            member_type,
            self.schedule(
                lambda identity: self.list(
                    identity, element, items, emit_item, collection
                )
            ),
        )

    def list[T](
        self,
        identity: int,
        element: str,
        items: Sequence[T],
        emit_item: Callable[[int, T], None],
        collection: str | None,
    ) -> None:
        capacity = 0
        if items:
            capacity = 4
            while capacity < len(items):
                capacity *= 2

        def bind(item: T) -> _Emit:
            return lambda i: emit_item(i, item)

        def emit(array: int) -> None:
            self.arrays[array] = ArrayInfo(7, _class(element))
            values: list[Value] = [self.schedule(bind(item)) for item in items]
            self.objects[array] = values + [None] * (capacity - len(items))

        prefix = "List`1+" if collection else ""
        self.record(
            identity,
            collection or _list_type(element, self.names.tool),
            _LIBRARY if collection else None,
            [
                _Member(
                    prefix + "_items",
                    _class(element + "[]"),
                    self.schedule(emit, None if items else ("empty", element)),
                ),
                _Member(prefix + "_size", TypeInfo(0, _INT32), len(items)),
                _Member(prefix + "_version", TypeInfo(0, _INT32), len(items)),
            ],
        )

    # Classes, members in the serialized order.

    def members(
        self, makers: Sequence[tuple[str, Callable[[], _Member]]]
    ) -> list[_Member]:
        """Members in the tool's order, each made in turn (making one takes object ids)."""
        if self.names.tool.backing_fields_last:
            makers = sorted(makers, key=lambda m: m[0].endswith("k__BackingField"))
        return [make() for _, make in makers]

    def project(self, identity: int, data: ProjectData) -> None:
        names = self.names

        def specials(
            name: str, items: Sequence[SpecialApplication] | None
        ) -> tuple[str, Callable[[], _Member]]:
            return name, lambda: self.list_member(
                name, names.special, items, self.special
            )

        def items[T](
            name: str, element: str, values: Sequence[T], emit: Callable[[int, T], None]
        ) -> tuple[str, Callable[[], _Member]]:
            return name, lambda: self.list_member(name, element, values, emit)

        tool_version = "<ToolVersion>k__BackingField"
        version = "<ApplicationProgramVersion>k__BackingField"
        expanded = "<PanelRootExpanded>k__BackingField"
        nav = self.navigation_item
        members = self.members(
            [
                (
                    tool_version,
                    lambda: self.string_member(tool_version, data.tool_version),
                ),
                (
                    version,
                    lambda: self.string_member(
                        version, data.application_program_version
                    ),
                ),
                (
                    expanded,
                    lambda: _Member(
                        expanded, TypeInfo(0, _BOOLEAN), data.panel_root_expanded
                    ),
                ),
                (
                    "HomeRoom",
                    lambda: _Member(
                        "HomeRoom",
                        _class(names.cnb),
                        self.schedule(lambda i: nav(i, data.home_room)),
                    ),
                ),
                items("StartPages", names.cnb, data.start_pages, nav),
                items("Floors", names.cnb, data.floors, nav),
                items("Rooms", names.cnb, data.rooms, nav),
                items("Pages", names.cnb, data.pages, nav),
                items("Favourites", names.favourite, data.favourites, self.favourite),
                specials("Alarmmessages", data.alarm_messages),
                specials("Scenesactuators", data.scenes_actuators),
                specials("Logicfunctions", data.logic_functions),
                specials("RTCInternals", data.rtc_internals),
                specials("Timeprograms", data.time_programs),
                items(
                    "ParameterInstanceRefs",
                    names.parameter_ref,
                    data.parameter_refs,
                    self.parameter_ref,
                ),
                items(
                    "ComObjectInstanceRefs",
                    names.group_object_ref,
                    data.group_object_refs,
                    self.group_object_ref,
                ),
                items(
                    "ModuleInstances",
                    names.module_instance,
                    data.module_instances,
                    self.module_instance,
                ),
                items(
                    "PagePictures",
                    names.page_picture,
                    data.page_pictures,
                    self.page_picture,
                ),
            ]
        )
        self.record(identity, names.project, _LIBRARY, members)

    def navigation_item(self, identity: int, item: NavigationItem) -> None:
        self.record(
            identity,
            self.names.cnb,
            _LIBRARY,
            [
                _Member("parentId", TypeInfo(0, _INT32), item.parent_id),
                _Member("Id", TypeInfo(0, _INT32), item.id),
                _Member("Index", TypeInfo(0, _INT32), item.index),
                _Member(
                    "type",
                    _class(self.names.control_type),
                    self.enum(item.control_type),
                ),
                _Member("IsExpanded", TypeInfo(0, _BOOLEAN), item.is_expanded),
                self.list_member(
                    "ParameterInstanceRefs",
                    self.names.parameters[0],
                    item.parameters,
                    self.parameter,
                    self.names.parameters[1],
                ),
                self.list_member(
                    "ComObjectInstanceRefs",
                    self.names.group_objects[0],
                    item.group_objects,
                    self.group_object,
                    self.names.group_objects[1],
                ),
                self.list_member(
                    "ControlInstanceCollection",
                    self.names.controls[0],
                    item.controls,
                    self.control,
                    self.names.controls[1],
                ),
                self.nullable("TypePicture", "Boolean", _BOOLEAN, item.type_picture),
                self.string_member("PagePicture", item.page_picture),
                self.bytes_member("PagePictureBytes", item.page_picture_bytes),
            ],
        )

    def parameter(self, identity: int, item: ParameterSnapshot) -> None:
        self.record(
            identity,
            self.names.parameters[0],
            _LIBRARY,
            [
                self.string_member("<Name>k__BackingField", item.name),
                self.boxed("<Value>k__BackingField", item.value),
                self.string_member(
                    "<ParameterRefId>k__BackingField", item.parameter_ref_id
                ),
                self.string_member("<Tag>k__BackingField", item.tag),
            ],
        )

    def group_object(self, identity: int, item: GroupObjectSnapshot) -> None:
        self.record(
            identity,
            self.names.group_objects[0],
            _LIBRARY,
            [
                self.string_member(
                    "<GroupObjectRefId>k__BackingField", item.group_object_ref_id
                ),
                self.string_member("<Tag>k__BackingField", item.tag),
            ],
        )

    def control(self, identity: int, item: Control) -> None:
        def field(name: str, code: int, value: int | bool) -> _Member:
            return _Member(f"<{name}>k__BackingField", TypeInfo(0, code), value)

        self.record(
            identity,
            self.names.controls[0],
            _LIBRARY,
            [
                self.string_member("<DisplayName>k__BackingField", item.display_name),
                field("ColorScheme", _INT32, item.color_scheme),
                field("ParentId", _INT32, item.parent_id),
                field("FunctionCode", _INT32, item.function_code),
                field("Index", _INT32, item.index),
                field("Position", _UINT32, item.position),
                field("ControlSizeColumn", _UINT32, item.control_size_column),
                field("ControlSizeRow", _UINT32, item.control_size_row),
                field("Bubble", _BOOLEAN, item.bubble),
            ],
        )

    def favourite(self, identity: int, item: Favourite) -> None:
        columns = "<ControlSizeColumn>k__BackingField"
        rows = "<ControlSizeRow>k__BackingField"
        members = self.members(
            [
                (
                    "Buble",
                    lambda: self.nullable("Buble", "Boolean", _BOOLEAN, item.bubble),
                ),
                ("name", lambda: self.string_member("name", item.name)),
                ("index", lambda: _Member("index", TypeInfo(0, _INT32), item.index)),
                (
                    "functioncode",
                    lambda: _Member(
                        "functioncode", TypeInfo(0, _INT32), item.function_code
                    ),
                ),
                (
                    columns,
                    lambda: _Member(
                        columns, TypeInfo(0, _UINT32), item.control_size_column
                    ),
                ),
                (
                    rows,
                    lambda: _Member(rows, TypeInfo(0, _UINT32), item.control_size_row),
                ),
                (
                    "ParameterInstanceRefs",
                    lambda: self.list_member(
                        "ParameterInstanceRefs",
                        self.names.parameters[0],
                        item.parameters,
                        self.parameter,
                        self.names.parameters[1],
                    ),
                ),
            ]
        )
        self.record(identity, self.names.favourite, _LIBRARY, members)

    def special(self, identity: int, item: SpecialApplication) -> None:
        self.record(
            identity,
            self.names.special,
            _LIBRARY,
            [
                _Member("Id", TypeInfo(0, _INT32), item.id),
                self.string_member("name", item.name),
                _Member("functioncode", TypeInfo(0, _INT32), item.function_code),
            ],
        )

    def parameter_ref(self, identity: int, item: ParameterRefValue) -> None:
        self.record(
            identity,
            self.names.parameter_ref,
            _LIBRARY,
            [
                self.string_member("Name", item.name),
                self.string_member("RefId", item.ref_id),
                self.boxed("Value", item.value),
                self.string_member("Tag", item.tag),
            ],
        )

    def group_object_ref(self, identity: int, item: GroupObjectRefValue) -> None:
        self.record(
            identity,
            self.names.group_object_ref,
            _LIBRARY,
            [
                self.string_member("RefId", item.ref_id),
                self.list_member(
                    "Connectors",
                    self.names.connector,
                    item.connectors,
                    self.connector,
                ),
                self.string_member("Tag", item.tag),
                *(
                    (
                        self.nullable("Flags", "Byte", _BYTE, item.flags),
                        self.nullable(
                            "SubTypeNumber", "UInt32", _UINT32, item.sub_type_number
                        ),
                    )
                    if self.names.tool.group_object_flags
                    else ()
                ),
            ],
        )

    def connector(self, identity: int, item: Connector) -> None:
        self.record(
            identity,
            self.names.connector,
            _LIBRARY,
            [
                _Member("address", TypeInfo(0, _UINT16), item.address),
                _Member("send", TypeInfo(0, _BOOLEAN), item.send),
                self.string_member("name", item.name),
            ],
        )

    def module_instance(self, identity: int, item: ModuleInstance) -> None:
        self.record(
            identity,
            self.names.module_instance,
            _LIBRARY,
            [
                self.string_member("ModuleId", item.module_id),
                self.list_member(
                    "ParameterRefInstances",
                    self.names.parameter_ref,
                    item.parameters,
                    self.parameter_ref,
                ),
                self.list_member(
                    "GroupObjectRefInstances",
                    self.names.group_object_ref,
                    item.group_objects,
                    self.group_object_ref,
                ),
            ],
        )

    def page_picture(self, identity: int, item: PagePicture) -> None:
        self.record(
            identity,
            self.names.page_picture,
            _LIBRARY,
            [
                self.string_member("CustomFile", item.custom_file),
                self.bytes_member("Data", item.data),
            ],
        )


def write_project_data(data: ProjectData) -> bytes:
    """Serialize `data` byte for byte as the original commissioning tool would."""
    try:
        return write_document(_Writer(data.tool).build(data))
    except ValueError as exc:
        raise ValueError(f"Invalid SmartTouch project data: {exc}") from exc


@dataclass(frozen=True)
class _Fields:
    identity: int
    members: dict[str, Value]
    document: Document
    control_type: str

    def get(self, name: str) -> Value:
        if name not in self.members:
            raise ValueError(f"Missing SmartTouch member {name}")
        return self.members[name]

    def integer(self, name: str) -> int:
        value = self.get(name)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"Invalid SmartTouch integer {name}")
        return value

    def boolean(self, name: str) -> bool:
        value = self.get(name)
        if not isinstance(value, bool):
            raise ValueError(f"Invalid SmartTouch Boolean {name}")
        return value

    def optional_integer(self, name: str) -> int | None:
        return None if self.get(name) is None else self.integer(name)

    def optional_boolean(self, name: str) -> bool | None:
        return None if self.get(name) is None else self.boolean(name)

    def absent_or_integer(self, name: str) -> int | None:
        """An optional integer a tool may not have as a member at all."""
        return self.optional_integer(name) if name in self.members else None

    def string(self, name: str) -> str | None:
        value = self.document.resolve(self.get(name))
        if value is not None and not isinstance(value, str):
            raise ValueError(f"Invalid SmartTouch string {name}")
        return value

    def data(self, name: str) -> bytes | None:
        value = self.document.resolve(self.get(name))
        if value is not None and not isinstance(value, bytes):
            raise ValueError(f"Invalid SmartTouch byte array {name}")
        return value

    def enum(self, name: str) -> ControlType:
        value = self.document.resolve(self.get(name))
        if not isinstance(value, Record) or value.type_name != self.control_type:
            raise ValueError(f"Invalid SmartTouch control type {name}")
        number = value.members.get("value__")
        if isinstance(number, bool) or not isinstance(number, int):
            raise ValueError(f"Invalid SmartTouch control type {name}")
        return ControlType(number)

    def boxed(self, name: str) -> BoxedValue:
        value = self.get(name)
        if value is None:
            return None
        if isinstance(value, Reference):
            target = self.document.resolve(value)
            if isinstance(target, str):
                return target
            return self.enum(name)
        kind = self.document.primitives.get((self.identity, name))
        if (
            kind is None
            or isinstance(value, bool)
            or not isinstance(value, int | float)
        ):
            raise ValueError(f"Unsupported SmartTouch value {name}")
        return Number(value, NumberType(kind))


class _Reader:
    def __init__(self, document: Document) -> None:
        self.document = document
        self.names = _Names(_tool(document))

    def fields(self, value: Value, name: str) -> _Fields:
        record = self.document.resolve(value)
        if not isinstance(value, Reference) or not isinstance(record, Record):
            raise ValueError(f"Missing SmartTouch {name}")
        if record.type_name != name:
            raise ValueError(f"Unexpected SmartTouch type {record.type_name}")
        return _Fields(value.id, record.members, self.document, self.names.control_type)

    def items[T](
        self,
        owner: _Fields,
        name: str,
        element: str,
        read: Callable[[_Fields], T],
        collection: str | None = None,
    ) -> tuple[T, ...] | None:
        value = owner.get(name)
        if value is None:
            return None
        fields = self.fields(value, collection or _list_type(element, self.names.tool))
        prefix = "List`1+" if collection else ""
        array = self.document.resolve(fields.get(prefix + "_items"))
        size = fields.integer(prefix + "_size")
        if not isinstance(array, list) or not 0 <= size <= len(array):
            raise ValueError(f"Invalid SmartTouch list {name}")
        return tuple(read(self.fields(item, element)) for item in array[:size])

    def required[T](
        self, owner: _Fields, name: str, element: str, read: Callable[[_Fields], T]
    ) -> tuple[T, ...]:
        items = self.items(owner, name, element, read)
        if items is None:
            raise ValueError(f"Missing SmartTouch list {name}")
        return items

    def project(self) -> ProjectData:
        f = self.fields(self.document.root, self.names.project)
        special = self.names.special
        return ProjectData(
            tool=self.names.tool,
            application_program_version=f.string(
                "<ApplicationProgramVersion>k__BackingField"
            ),
            tool_version=f.string("<ToolVersion>k__BackingField"),
            panel_root_expanded=f.boolean("<PanelRootExpanded>k__BackingField"),
            home_room=self.navigation_item(
                self.fields(f.get("HomeRoom"), self.names.cnb)
            ),
            start_pages=self.required(
                f, "StartPages", self.names.cnb, self.navigation_item
            ),
            floors=self.required(f, "Floors", self.names.cnb, self.navigation_item),
            rooms=self.required(f, "Rooms", self.names.cnb, self.navigation_item),
            pages=self.required(f, "Pages", self.names.cnb, self.navigation_item),
            favourites=self.required(
                f, "Favourites", self.names.favourite, self.favourite
            ),
            alarm_messages=self.required(f, "Alarmmessages", special, self.special),
            scenes_actuators=self.required(f, "Scenesactuators", special, self.special),
            logic_functions=self.required(f, "Logicfunctions", special, self.special),
            rtc_internals=self.items(f, "RTCInternals", special, self.special),
            time_programs=self.items(f, "Timeprograms", special, self.special),
            parameter_refs=self.required(
                f,
                "ParameterInstanceRefs",
                self.names.parameter_ref,
                self.parameter_ref,
            ),
            group_object_refs=self.required(
                f,
                "ComObjectInstanceRefs",
                self.names.group_object_ref,
                self.group_object_ref,
            ),
            module_instances=self.required(
                f, "ModuleInstances", self.names.module_instance, self.module_instance
            ),
            page_pictures=self.required(
                f, "PagePictures", self.names.page_picture, self.page_picture
            ),
        )

    def navigation_item(self, f: _Fields) -> NavigationItem:
        return NavigationItem(
            parent_id=f.integer("parentId"),
            id=f.integer("Id"),
            index=f.integer("Index"),
            control_type=f.enum("type"),
            is_expanded=f.boolean("IsExpanded"),
            parameters=self.items(
                f,
                "ParameterInstanceRefs",
                self.names.parameters[0],
                self.parameter,
                self.names.parameters[1],
            ),
            group_objects=self.items(
                f,
                "ComObjectInstanceRefs",
                self.names.group_objects[0],
                self.group_object,
                self.names.group_objects[1],
            ),
            controls=self.items(
                f,
                "ControlInstanceCollection",
                self.names.controls[0],
                self.control,
                self.names.controls[1],
            ),
            type_picture=f.optional_boolean("TypePicture"),
            page_picture=f.string("PagePicture"),
            page_picture_bytes=f.data("PagePictureBytes"),
        )

    def parameter(self, f: _Fields) -> ParameterSnapshot:
        return ParameterSnapshot(
            name=f.string("<Name>k__BackingField"),
            value=f.boxed("<Value>k__BackingField"),
            parameter_ref_id=f.string("<ParameterRefId>k__BackingField"),
            tag=f.string("<Tag>k__BackingField"),
        )

    def group_object(self, f: _Fields) -> GroupObjectSnapshot:
        return GroupObjectSnapshot(
            group_object_ref_id=f.string("<GroupObjectRefId>k__BackingField"),
            tag=f.string("<Tag>k__BackingField"),
        )

    def control(self, f: _Fields) -> Control:
        def field(name: str) -> str:
            return f"<{name}>k__BackingField"

        return Control(
            display_name=f.string(field("DisplayName")),
            color_scheme=f.integer(field("ColorScheme")),
            parent_id=f.integer(field("ParentId")),
            function_code=f.integer(field("FunctionCode")),
            index=f.integer(field("Index")),
            position=f.integer(field("Position")),
            control_size_column=f.integer(field("ControlSizeColumn")),
            control_size_row=f.integer(field("ControlSizeRow")),
            bubble=f.boolean(field("Bubble")),
        )

    def favourite(self, f: _Fields) -> Favourite:
        return Favourite(
            bubble=f.optional_boolean("Buble"),
            name=f.string("name"),
            index=f.integer("index"),
            function_code=f.integer("functioncode"),
            control_size_column=f.integer("<ControlSizeColumn>k__BackingField"),
            control_size_row=f.integer("<ControlSizeRow>k__BackingField"),
            parameters=self.items(
                f,
                "ParameterInstanceRefs",
                self.names.parameters[0],
                self.parameter,
                self.names.parameters[1],
            ),
        )

    def special(self, f: _Fields) -> SpecialApplication:
        return SpecialApplication(
            id=f.integer("Id"),
            name=f.string("name"),
            function_code=f.integer("functioncode"),
        )

    def parameter_ref(self, f: _Fields) -> ParameterRefValue:
        return ParameterRefValue(
            name=f.string("Name"),
            ref_id=f.string("RefId"),
            value=f.boxed("Value"),
            tag=f.string("Tag"),
        )

    def group_object_ref(self, f: _Fields) -> GroupObjectRefValue:
        return GroupObjectRefValue(
            ref_id=f.string("RefId"),
            connectors=self.required(
                f, "Connectors", self.names.connector, self.connector
            ),
            tag=f.string("Tag"),
            flags=f.absent_or_integer("Flags"),
            sub_type_number=f.absent_or_integer("SubTypeNumber"),
        )

    def connector(self, f: _Fields) -> Connector:
        return Connector(
            address=f.integer("address"), send=f.boolean("send"), name=f.string("name")
        )

    def module_instance(self, f: _Fields) -> ModuleInstance:
        return ModuleInstance(
            module_id=f.string("ModuleId"),
            parameters=self.required(
                f,
                "ParameterRefInstances",
                self.names.parameter_ref,
                self.parameter_ref,
            ),
            group_objects=self.required(
                f,
                "GroupObjectRefInstances",
                self.names.group_object_ref,
                self.group_object_ref,
            ),
        )

    def page_picture(self, f: _Fields) -> PagePicture:
        return PagePicture(custom_file=f.string("CustomFile"), data=f.data("Data"))


def _tool(document: Document) -> Tool:
    """The tool a blob was written by: its root type and the assembly of its types."""
    root = document.resolve(document.root)
    name = root.type_name if isinstance(root, Record) else None
    assemblies = {library.split(",")[0] for library in document.libraries.values()}
    for tool in TOOLS:
        if name == tool.model + "CTProjectData" and tool.assembly in assemblies:
            return tool
    raise ValueError(f"Unexpected SmartTouch type {name}")


def read_project_data(blob: bytes) -> ProjectData:
    """Parse a `CommissioningTool` blob without loading any runtime type."""
    try:
        return _Reader(read_document(blob)).project()
    except ValueError as exc:
        raise ValueError(f"Invalid SmartTouch project data: {exc}") from exc
