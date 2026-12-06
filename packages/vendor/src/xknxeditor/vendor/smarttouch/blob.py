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
TOOL_VERSION = "1.3.11.0"

_ASSEMBLY = (
    "BJE.CommissioningTool.CTUI, Version=1.3.11.0, Culture=neutral, "
    "PublicKeyToken=4479562c9fa1ccaf"
)
_MSCORLIB = (
    "mscorlib, Version=4.0.0.0, Culture=neutral, PublicKeyToken=b77a5c561934e089"
)
_LIBRARY = 2
_MODEL = "BJE.CommissioningTool.Model."
_UI = "BJE.CommissioningTool.CTUI.Model."
_CONTROL_TYPE = "BJE.CommissioningTool.CTUI.Enums.ControlType"
_EMPTY = object()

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


def _list_type(element: str) -> str:
    return f"System.Collections.Generic.List`1[[{element}, {_ASSEMBLY}]]"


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

# Element type, list class (None for List`1) and member prefix of every list in the graph.
_CNB = _MODEL + "CNBInstance"
_PARAMETERS = (_UI + "ParameterInstanceRef", _UI + "ParameterInstanceRefCollection")
_GROUP_OBJECTS = (
    _UI + "GroupObjectInstanceRef",
    _UI + "GroupObjectInstanceRefCollection",
)
_CONTROLS = (_UI + "ControlInstance", _UI + "ControlInstanceCollection")

type _Emit = Callable[[int], None]


@dataclass(frozen=True)
class _Member:
    name: str
    type: TypeInfo
    value: Value
    primitive: int | None = None


class _Writer:
    """Assign object ids in the serializer's order and build the record graph."""

    def __init__(self) -> None:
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
            {library: _ASSEMBLY},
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
            _CONTROL_TYPE,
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
        member_type = _class(collection) if collection else _system(_list_type(element))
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
            collection or _list_type(element),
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

    def project(self, identity: int, data: ProjectData) -> None:
        def specials(name: str, items: Sequence[SpecialApplication] | None) -> _Member:
            return self.list_member(
                name, _MODEL + "SpecApplicationInstance", items, self.special
            )

        self.record(
            identity,
            _MODEL + "CTProjectData",
            _LIBRARY,
            [
                self.string_member("<ToolVersion>k__BackingField", data.tool_version),
                self.string_member(
                    "<ApplicationProgramVersion>k__BackingField",
                    data.application_program_version,
                ),
                _Member(
                    "<PanelRootExpanded>k__BackingField",
                    TypeInfo(0, _BOOLEAN),
                    data.panel_root_expanded,
                ),
                _Member(
                    "HomeRoom",
                    _class(_CNB),
                    self.schedule(lambda i: self.navigation_item(i, data.home_room)),
                ),
                self.list_member(
                    "StartPages", _CNB, data.start_pages, self.navigation_item
                ),
                self.list_member("Floors", _CNB, data.floors, self.navigation_item),
                self.list_member("Rooms", _CNB, data.rooms, self.navigation_item),
                self.list_member("Pages", _CNB, data.pages, self.navigation_item),
                self.list_member(
                    "Favourites",
                    _MODEL + "FavouriteInstance",
                    data.favourites,
                    self.favourite,
                ),
                specials("Alarmmessages", data.alarm_messages),
                specials("Scenesactuators", data.scenes_actuators),
                specials("Logicfunctions", data.logic_functions),
                specials("RTCInternals", data.rtc_internals),
                specials("Timeprograms", data.time_programs),
                self.list_member(
                    "ParameterInstanceRefs",
                    _MODEL + "ParameterRefInstance",
                    data.parameter_refs,
                    self.parameter_ref,
                ),
                self.list_member(
                    "ComObjectInstanceRefs",
                    _MODEL + "GroupObjectRefInstance",
                    data.group_object_refs,
                    self.group_object_ref,
                ),
                self.list_member(
                    "ModuleInstances",
                    _MODEL + "EtsModuleInstance",
                    data.module_instances,
                    self.module_instance,
                ),
                self.list_member(
                    "PagePictures",
                    _MODEL + "PagePicture",
                    data.page_pictures,
                    self.page_picture,
                ),
            ],
        )

    def navigation_item(self, identity: int, item: NavigationItem) -> None:
        self.record(
            identity,
            _CNB,
            _LIBRARY,
            [
                _Member("parentId", TypeInfo(0, _INT32), item.parent_id),
                _Member("Id", TypeInfo(0, _INT32), item.id),
                _Member("Index", TypeInfo(0, _INT32), item.index),
                _Member("type", _class(_CONTROL_TYPE), self.enum(item.control_type)),
                _Member("IsExpanded", TypeInfo(0, _BOOLEAN), item.is_expanded),
                self.list_member(
                    "ParameterInstanceRefs",
                    _PARAMETERS[0],
                    item.parameters,
                    self.parameter,
                    _PARAMETERS[1],
                ),
                self.list_member(
                    "ComObjectInstanceRefs",
                    _GROUP_OBJECTS[0],
                    item.group_objects,
                    self.group_object,
                    _GROUP_OBJECTS[1],
                ),
                self.list_member(
                    "ControlInstanceCollection",
                    _CONTROLS[0],
                    item.controls,
                    self.control,
                    _CONTROLS[1],
                ),
                self.nullable("TypePicture", "Boolean", _BOOLEAN, item.type_picture),
                self.string_member("PagePicture", item.page_picture),
                self.bytes_member("PagePictureBytes", item.page_picture_bytes),
            ],
        )

    def parameter(self, identity: int, item: ParameterSnapshot) -> None:
        self.record(
            identity,
            _PARAMETERS[0],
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
            _GROUP_OBJECTS[0],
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
            _CONTROLS[0],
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
        self.record(
            identity,
            _MODEL + "FavouriteInstance",
            _LIBRARY,
            [
                self.nullable("Buble", "Boolean", _BOOLEAN, item.bubble),
                self.string_member("name", item.name),
                _Member("index", TypeInfo(0, _INT32), item.index),
                _Member("functioncode", TypeInfo(0, _INT32), item.function_code),
                _Member(
                    "<ControlSizeColumn>k__BackingField",
                    TypeInfo(0, _UINT32),
                    item.control_size_column,
                ),
                _Member(
                    "<ControlSizeRow>k__BackingField",
                    TypeInfo(0, _UINT32),
                    item.control_size_row,
                ),
                self.list_member(
                    "ParameterInstanceRefs",
                    _PARAMETERS[0],
                    item.parameters,
                    self.parameter,
                    _PARAMETERS[1],
                ),
            ],
        )

    def special(self, identity: int, item: SpecialApplication) -> None:
        self.record(
            identity,
            _MODEL + "SpecApplicationInstance",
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
            _MODEL + "ParameterRefInstance",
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
            _MODEL + "GroupObjectRefInstance",
            _LIBRARY,
            [
                self.string_member("RefId", item.ref_id),
                self.list_member(
                    "Connectors",
                    _MODEL + "ConnectorInstance",
                    item.connectors,
                    self.connector,
                ),
                self.string_member("Tag", item.tag),
                self.nullable("Flags", "Byte", _BYTE, item.flags),
                self.nullable("SubTypeNumber", "UInt32", _UINT32, item.sub_type_number),
            ],
        )

    def connector(self, identity: int, item: Connector) -> None:
        self.record(
            identity,
            _MODEL + "ConnectorInstance",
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
            _MODEL + "EtsModuleInstance",
            _LIBRARY,
            [
                self.string_member("ModuleId", item.module_id),
                self.list_member(
                    "ParameterRefInstances",
                    _MODEL + "ParameterRefInstance",
                    item.parameters,
                    self.parameter_ref,
                ),
                self.list_member(
                    "GroupObjectRefInstances",
                    _MODEL + "GroupObjectRefInstance",
                    item.group_objects,
                    self.group_object_ref,
                ),
            ],
        )

    def page_picture(self, identity: int, item: PagePicture) -> None:
        self.record(
            identity,
            _MODEL + "PagePicture",
            _LIBRARY,
            [
                self.string_member("CustomFile", item.custom_file),
                self.bytes_member("Data", item.data),
            ],
        )


def write_project_data(data: ProjectData) -> bytes:
    """Serialize `data` byte for byte as the original commissioning tool would."""
    try:
        return write_document(_Writer().build(data))
    except ValueError as exc:
        raise ValueError(f"Invalid SmartTouch project data: {exc}") from exc


@dataclass(frozen=True)
class _Fields:
    identity: int
    members: dict[str, Value]
    document: Document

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
        if not isinstance(value, Record) or value.type_name != _CONTROL_TYPE:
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

    def fields(self, value: Value, name: str) -> _Fields:
        record = self.document.resolve(value)
        if not isinstance(value, Reference) or not isinstance(record, Record):
            raise ValueError(f"Missing SmartTouch {name}")
        if record.type_name != name:
            raise ValueError(f"Unexpected SmartTouch type {record.type_name}")
        return _Fields(value.id, record.members, self.document)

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
        fields = self.fields(value, collection or _list_type(element))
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
        f = self.fields(self.document.root, _MODEL + "CTProjectData")
        special = _MODEL + "SpecApplicationInstance"
        return ProjectData(
            application_program_version=f.string(
                "<ApplicationProgramVersion>k__BackingField"
            ),
            tool_version=f.string("<ToolVersion>k__BackingField"),
            panel_root_expanded=f.boolean("<PanelRootExpanded>k__BackingField"),
            home_room=self.navigation_item(self.fields(f.get("HomeRoom"), _CNB)),
            start_pages=self.required(f, "StartPages", _CNB, self.navigation_item),
            floors=self.required(f, "Floors", _CNB, self.navigation_item),
            rooms=self.required(f, "Rooms", _CNB, self.navigation_item),
            pages=self.required(f, "Pages", _CNB, self.navigation_item),
            favourites=self.required(
                f, "Favourites", _MODEL + "FavouriteInstance", self.favourite
            ),
            alarm_messages=self.required(f, "Alarmmessages", special, self.special),
            scenes_actuators=self.required(f, "Scenesactuators", special, self.special),
            logic_functions=self.required(f, "Logicfunctions", special, self.special),
            rtc_internals=self.items(f, "RTCInternals", special, self.special),
            time_programs=self.items(f, "Timeprograms", special, self.special),
            parameter_refs=self.required(
                f,
                "ParameterInstanceRefs",
                _MODEL + "ParameterRefInstance",
                self.parameter_ref,
            ),
            group_object_refs=self.required(
                f,
                "ComObjectInstanceRefs",
                _MODEL + "GroupObjectRefInstance",
                self.group_object_ref,
            ),
            module_instances=self.required(
                f, "ModuleInstances", _MODEL + "EtsModuleInstance", self.module_instance
            ),
            page_pictures=self.required(
                f, "PagePictures", _MODEL + "PagePicture", self.page_picture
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
                _PARAMETERS[0],
                self.parameter,
                _PARAMETERS[1],
            ),
            group_objects=self.items(
                f,
                "ComObjectInstanceRefs",
                _GROUP_OBJECTS[0],
                self.group_object,
                _GROUP_OBJECTS[1],
            ),
            controls=self.items(
                f, "ControlInstanceCollection", _CONTROLS[0], self.control, _CONTROLS[1]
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
                _PARAMETERS[0],
                self.parameter,
                _PARAMETERS[1],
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
                f, "Connectors", _MODEL + "ConnectorInstance", self.connector
            ),
            tag=f.string("Tag"),
            flags=f.optional_integer("Flags"),
            sub_type_number=f.optional_integer("SubTypeNumber"),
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
                _MODEL + "ParameterRefInstance",
                self.parameter_ref,
            ),
            group_objects=self.required(
                f,
                "GroupObjectRefInstances",
                _MODEL + "GroupObjectRefInstance",
                self.group_object_ref,
            ),
        )

    def page_picture(self, f: _Fields) -> PagePicture:
        return PagePicture(custom_file=f.string("CustomFile"), data=f.data("Data"))


def read_project_data(blob: bytes) -> ProjectData:
    """Parse a `CommissioningTool` blob without loading any runtime type."""
    try:
        return _Reader(read_document(blob)).project()
    except ValueError as exc:
        raise ValueError(f"Invalid SmartTouch project data: {exc}") from exc
