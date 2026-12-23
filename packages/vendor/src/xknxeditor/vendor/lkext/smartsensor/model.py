"""Configuration model of the SmartSensor plug-in data.

A ``Device`` presents the records of a data stream as the plug-in does: a tree of elements
(records linked by ``Parent``), the fields of each element, the communication objects and their
group address links. What an element offers is described by its ``ElementClass`` (see the
``catalog`` package); records of other types are kept as they are, and an unchanged device is
written back byte for byte. An element whose class has a ``role`` (the function of a key or of a
display line) is not a node of the tree: its rows are shown with those of its parent.

Two things are done differently from the plug-in: it gives the continuation records of an
element new handles whenever it saves, the model keeps them; and the model appends new records
after all others.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum

from xknxeditor.vendor.lkext import ENCODING, DBStream, LkExtError, Record, RecordType

__all__ = [
    "MESSAGES",
    "NAME",
    "OBJECT_COUNT",
    "ON_OFF",
    "YES_NO",
    "ChildRule",
    "Choice",
    "Column",
    "ComObject",
    "ConfirmationRequired",
    "Device",
    "Element",
    "ElementClass",
    "Field",
    "InternalGroup",
    "Kind",
    "ModelError",
    "ObjectFlags",
    "ObjectSpec",
    "Row",
    "Slot",
    "Text",
    "boolean",
    "new_device",
    "param",
    "string",
]

# Object numbers 0..101.
OBJECT_COUNT = 102

_MEMORY_RECORDS = (RecordType.REGISTER, RecordType.MEMORY_TIMER, RecordType.VARIABLE)
# Records that are not elements of the tree.
_NOT_ELEMENTS = frozenset(
    {
        RecordType.CONTINUATION,
        RecordType.COM_OBJECT,
        RecordType.INTERNAL_OBJECT,
        *_MEMORY_RECORDS,
        RecordType.LINK,
        RecordType.MAIN_GROUP,
        RecordType.MIDDLE_GROUP,
        RecordType.SUB_GROUP,
        RecordType.INTERNAL_ADDRESS,
    }
)
_RAM = 0
# Bytes an object of each type takes in RAM (type 1 takes one bit).
_OBJECT_BYTES = {
    **dict.fromkeys(range(1, 9), 1),
    9: 2,
    10: 3,
    11: 4,
    12: 6,
    13: 8,
    14: 10,
    15: 14,
}
# Prefixes of the ids that tie an object record to the product data.
_OBJECT_REF = 0x20000
_OBJECT_ID = 0x40000
_OBJECT_PARAMETER = 0x50000
_FLAG_ACCESS = 47
_OBJECTS = (RecordType.COM_OBJECT, RecordType.INTERNAL_OBJECT)
# Internal group numbers 0..32767 are stored above this address.
_INTERNAL_BASE = 0x8000
_NO_GROUP_TYPE = -1
# Elements the Up and Down actions move among their siblings of the same type.
_MOVABLE = frozenset(
    {
        RecordType.LINE,
        RecordType.LOGIC_GATE,
        RecordType.LOGIC_GATE_INPUT,
        RecordType.MODULE_ROCKERS,
    }
)


@dataclass(frozen=True)
class Text:
    """A text in English and German. ``english`` is the msgid of the translation; both may hold
    ``{name}`` placeholders, which ``values`` fill."""

    english: str
    german: str
    values: tuple[tuple[str, int | str], ...] = ()

    def __call__(self, **values: int | str) -> Text:
        return replace(self, values=tuple(values.items()))

    @property
    def en(self) -> str:
        return self.english.format_map(dict(self.values))

    @property
    def de(self) -> str:
        return self.german.format_map(dict(self.values))


class ModelError(LkExtError):
    """A change the plug-in refuses. ``parts`` are the lines of its message."""

    def __init__(self, *parts: Text | str) -> None:
        self.parts = parts
        super().__init__(self.message())

    def message(self, german: bool = False) -> str:
        return "\n".join(
            part if isinstance(part, str) else part.de if german else part.en
            for part in self.parts
        )


class ConfirmationRequired(ModelError):
    """The plug-in asks before this change; repeat it with ``confirm=True`` to make it."""


_NOT_SHOWN = Text("This field is not shown.", "Dieses Feld wird nicht angezeigt.")
_READ_ONLY = Text(
    "This field cannot be changed.", "Dieses Feld kann nicht geändert werden."
)
_NOT_A_NUMBER = Text("Enter a number.", "Bitte eine Zahl eingeben.")
_OUT_OF_RANGE = Text(
    "Enter a value from {minimum} to {maximum}.",
    "Bitte einen Wert von {minimum} bis {maximum} eingeben.",
)
_NOT_A_CHOICE = Text(
    "Choose one of the listed values.", "Bitte einen der aufgeführten Werte wählen."
)
_TOO_LONG = Text(
    "The text is longer than {length} characters.",
    "Der Text ist länger als {length} Zeichen.",
)
_BAD_CHARACTER = Text(
    "The text contains a character that cannot be stored.",
    "Der Text enthält ein Zeichen, das nicht gespeichert werden kann.",
)
_NO_OBJECT_NUMBER = Text(
    "No object number is free.", "Es ist keine Objektnummer mehr frei."
)
_MISSING_CLASSES = Text(
    "No element class for record type {types}.",
    "Keine Elementklasse für Satztyp {types}.",
)
_INVALID_GROUP_NUMBER = Text(
    "Invalid input.\nPlease input a digit between 1 and 32767.",
    "Ungültige Eingabe.\nBitte geben Sie eine Zahl zwischen 1 und 32767 ein.",
)
_GROUP_EXISTS = Text(
    "Internal group already exists.", "Die interne Gruppe ist schon vorhanden."
)
_DELETE_GROUP = Text(
    "Really delete internal group?", "Interne Gruppe wirklich löschen?"
)
_ASSOCIATIONS = Text(
    "This process will delete associations.\nContinue?",
    "Dieser Vorgang wird Assoziationen löschen.\nFortfahren?",
)
_ALREADY_LINKED = Text(
    "Object is already connected with group address.",
    "Objekt ist schon mit einer Gruppenadresse verbunden.",
)
_WRONG_TYPE = Text(
    "Connection not possible.\nObject has wrong type.",
    "Herstellen der Verbindung nicht möglich.\n Objekt hat den falschen Typ.",
)
_WRONG_TYPE_OBJECT = Text("Object: {name}", "Objekt: {name}")
_WRONG_TYPE_GROUP = Text("Group addresses: {name}", "Gruppenadressen: {name}")
_LINK_LIMIT = Text(
    "The maximum number of associations is reached.",
    "Die maximale Anzahl an zuweisbaren\nGruppenadressen ist erreicht!",
)
MESSAGES = (
    _NOT_SHOWN,
    _READ_ONLY,
    _NOT_A_NUMBER,
    _OUT_OF_RANGE,
    _NOT_A_CHOICE,
    _TOO_LONG,
    _BAD_CHARACTER,
    _NO_OBJECT_NUMBER,
    _MISSING_CLASSES,
    _INVALID_GROUP_NUMBER,
    _GROUP_EXISTS,
    _DELETE_GROUP,
    _ASSOCIATIONS,
    _ALREADY_LINKED,
    _WRONG_TYPE,
    _WRONG_TYPE_OBJECT,
    _WRONG_TYPE_GROUP,
    _LINK_LIMIT,
)


class Kind(StrEnum):
    TEXT = "text"
    READ_ONLY = "read_only"
    INTEGER = "integer"
    DECIMAL = "decimal"
    CHOICE = "choice"


class Column(StrEnum):
    NAME = "name"
    PARAM = "param"
    BOOL = "bool"
    STRING = "string"


@dataclass(frozen=True)
class Slot:
    """Where a value is stored: a column of the element's record (``chain`` 0) or of its
    ``chain``-th continuation record; ``number`` is N of ParamN, BoolN or StringN."""

    column: Column
    number: int = 0
    chain: int = 0


NAME = Slot(Column.NAME)


def param(number: int, chain: int = 0) -> Slot:
    return Slot(Column.PARAM, number, chain)


def boolean(number: int, chain: int = 0) -> Slot:
    return Slot(Column.BOOL, number, chain)


def string(number: int, chain: int = 0) -> Slot:
    return Slot(Column.STRING, number, chain)


@dataclass(frozen=True)
class Choice:
    value: int
    text: Text


YES_NO = (Choice(1, Text("Yes", "Ja")), Choice(0, Text("No", "Nein")))
ON_OFF = (Choice(1, Text("On", "Ein")), Choice(0, Text("Off", "Aus")))


@dataclass(frozen=True)
class Field:
    """A row of an element's property grid.

    ``minimum``, ``maximum`` and ``step`` are in shown units; a decimal is stored as an integer
    in units of its last decimal, rounded half away from zero or, with ``truncate``, cut off.
    ``max_length`` > 0 limits a text, refused with ``too_long`` (or a general message).
    ``show`` turns the stored text into the shown one.

    Hooks get the element: ``adapt`` gives the field as it is for this element (limits or
    choices that depend on other values); ``visible`` and ``editable`` decide whether the row
    is shown and can be changed; ``confirm`` gets the new value and returns the question the
    plug-in asks before the change (None when it does not ask); ``changed`` runs after the
    value is stored and gets the old value. ``renames_objects`` gives the element's objects
    its new name.
    """

    key: str
    label: Text
    kind: Kind
    slot: Slot
    caption: Text | None = None
    choices: tuple[Choice, ...] = ()
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    step: Decimal | None = None
    decimals: int = 0
    truncate: bool = False
    max_length: int = 0
    too_long: Text | None = None
    show: Callable[[str], str] | None = None
    adapt: Callable[[Element, Field], Field] | None = None
    visible: Callable[[Element], bool] | None = None
    editable: Callable[[Element], bool] | None = None
    confirm: Callable[[Element, str], Sequence[Text | str] | None] | None = None
    changed: Callable[[Element, str], None] | None = None
    renames_objects: bool = False


@dataclass(frozen=True)
class ChildRule:
    """An Add/Delete menu entry of an element for children of ``record_type``. ``confirm``
    gets the child to delete and returns the question the plug-in asks first (None when it
    does not ask)."""

    record_type: int
    add: Text
    delete: Text
    limit: int
    limit_message: Text
    minimum: int = 0
    minimum_message: Text | None = None
    confirm: Callable[[Element], Sequence[Text | str] | None] | None = None


@dataclass(frozen=True)
class ObjectSpec:
    """A communication object an element owns. ``name`` None stands for the element's name;
    ``flags`` are transmit, communication, read, write, update and status request; ``order``
    is the plug-in's sort key of the object."""

    ident: int
    object_type: int
    name: Text | None
    function: Text
    flags: tuple[int, int, int, int, int, int]
    order: int


@dataclass(frozen=True)
class ElementClass:
    """What the plug-in offers for the records of one type; see the ``catalog`` package.

    With a ``role`` an element is part of its parent: not a node of the tree, its rows follow
    the parent's rows, their keys prefixed with ``role.``.
    """

    record_type: int
    name: Text
    fields: tuple[Field, ...] = ()
    chain: int = 0
    children: tuple[ChildRule, ...] = ()
    objects: Callable[[Element], Sequence[ObjectSpec]] | None = None
    created: Callable[[Element], None] | None = None
    written: Callable[[Element], None] | None = None
    chain_label: Callable[[Element], str] | None = None
    role: str = ""


@dataclass(frozen=True)
class Row:
    """A shown field with its current value (as ``Device.set`` takes it). The key of a row of
    a part (see ``ElementClass.role``) starts with the part's role."""

    key: str
    label: Text
    kind: Kind
    value: str
    choices: tuple[Choice, ...]
    minimum: Decimal | None
    maximum: Decimal | None
    step: Decimal | None
    decimals: int
    max_length: int
    caption: Text | None
    editable: bool


@dataclass(frozen=True)
class ObjectFlags:
    communication: bool
    read: bool
    write: bool
    transmit: bool
    update: bool
    status_request: bool


@dataclass(frozen=True)
class ComObject:
    """A communication object. ``links`` are the raw group addresses, the sending one marked;
    ``internal_links`` the handles of the internal address records; ``internal_first`` puts
    them before the group addresses."""

    number: int
    handle: int
    owner: int
    name: str
    function: str
    object_type: int
    flags: ObjectFlags
    links: tuple[tuple[int, bool], ...]
    internal_links: tuple[int, ...]
    internal_first: bool


@dataclass(frozen=True)
class InternalGroup:
    """An internal group address (``int/<number>``); ``objects`` are the numbers of the objects
    linked to it."""

    handle: int
    number: int
    name: str
    objects: tuple[int, ...]


class Element:
    """A view of one element for the hooks of its class."""

    __slots__ = ("device", "handle")

    def __init__(self, device: Device, handle: int) -> None:
        self.device = device
        self.handle = handle

    @property
    def record(self) -> Record:
        return self.device.record(self.handle)

    @property
    def name(self) -> str:
        return self.record.name

    @property
    def parent(self) -> Element | None:
        parent = self.record.parent
        return self.device.element(parent) if parent in self.device.records() else None

    def children(self, record_type: int | None = None) -> list[Element]:
        """The child elements, also the parts."""
        return [
            Element(self.device, record.handle)
            for record in self.device.records().values()
            if record.parent == self.handle
            and record.handle != self.handle
            and _is_element(record)
            and (record_type is None or record.record_type == record_type)
        ]

    def get(self, slot: Slot) -> int | str:
        record = self._record(slot)
        match slot.column:
            case Column.NAME:
                return record.name
            case Column.PARAM:
                return record.params[slot.number - 1]
            case Column.BOOL:
                return int(record.bools[slot.number - 1])
            case Column.STRING:
                return record.strings[slot.number - 1]

    def put(self, slot: Slot, value: int | str) -> None:
        record = self._record(slot)
        index = slot.number - 1
        match slot.column:
            case Column.NAME:
                record = replace(record, name=str(value))
            case Column.PARAM:
                params = list(record.params)
                params[index] = int(value)
                record = replace(record, params=tuple(params))
            case Column.BOOL:
                bools = list(record.bools)
                bools[index] = bool(int(value))
                record = replace(record, bools=tuple(bools))
            case Column.STRING:
                strings = list(record.strings)
                strings[index] = str(value)
                record = replace(record, strings=tuple(strings))
        self.device.put(record)

    def create(self, record_type: int) -> Element:
        """A new child element with its defaults."""
        return self.device.element(self.device.create(self.handle, record_type))

    def delete(self) -> None:
        self.device.remove(self.handle)

    def update(self) -> None:
        """Brings the element's records and objects up to date after a change made through
        another element, as after a change of one of its own fields."""
        self.device.update(self.handle)

    def _record(self, slot: Slot) -> Record:
        if not slot.chain:
            return self.record
        chain = self.device.chain(self.handle)
        if slot.chain > len(chain):
            raise LkExtError(
                f"Element {self.handle} has no continuation record {slot.chain}"
            )
        return self.device.record(chain[slot.chain - 1])


def _object_key(record: Record) -> tuple[int, int, str]:
    """What tells an object apart from the others of its element (see ``ObjectSpec``)."""
    return record.params[8], record.params[7], record.strings[1]


class Device:
    """The records of one device's data stream and the operations of the plug-in on them.

    ``object_refs`` ((object number, object type) -> ComObjectRef tag of the product data),
    ``object_parameter_ids`` (object number -> id of the product parameter ``Objekt N``) and
    ``group_ids`` (raw group address -> sub-group id of the project) give a new object record
    or link the ids that tie it to the product and the project; they are learned from the records
    read and can be completed by the caller. Without them the ids are 0, and the plug-in drops a
    link without a sub-group id when it loads the data.
    """

    def __init__(
        self,
        stream: DBStream,
        classes: Mapping[int, ElementClass],
        *,
        next_handle: int = 0,
    ) -> None:
        self._stream = stream
        self.classes = classes
        self._records: dict[int, Record] = {}
        for record in stream.records:
            if record.handle in self._records:
                raise LkExtError(f"Record handle {record.handle} is used twice")
            self._records[record.handle] = record
        self._next_handle = max(max(self._records, default=0) + 1, next_handle)
        self.object_refs: dict[tuple[int, int], int] = {}
        self.object_parameter_ids: dict[int, int] = {}
        self.group_ids: dict[int, int] = {}
        for record in self._objects():
            number, object_type = record.params[3], record.params[7]
            if record.params[9] > _OBJECT_REF:
                self.object_refs[number, object_type] = record.params[9] - _OBJECT_REF
            if record.params[4] > _OBJECT_PARAMETER:
                self.object_parameter_ids[number] = record.params[4] - _OBJECT_PARAMETER
            for part in self._parts(record.handle):
                if part.params[13] > 0 and part.params[14] > 0:
                    self.group_ids.setdefault(part.params[14], part.params[13])

    @classmethod
    def read(
        cls,
        stream: DBStream,
        classes: Mapping[int, ElementClass] | None = None,
        *,
        next_handle: int = 0,
    ) -> Device:
        """``next_handle``: the lowest handle a new record gets, so that a model read again
        does not give the handles of records deleted before."""
        if classes is None:
            from xknxeditor.vendor.lkext.smartsensor.catalog import CLASSES

            classes = CLASSES
        return cls(stream, classes, next_handle=next_handle)

    @property
    def next_handle(self) -> int:
        """The handle the next new record gets."""
        return self._next_handle

    def stream(self) -> DBStream:
        return replace(self._stream, records=tuple(self._records.values()))

    # Records

    def records(self) -> Mapping[int, Record]:
        return self._records

    def record(self, handle: int) -> Record:
        try:
            return self._records[handle]
        except KeyError:
            raise LkExtError(f"No record with handle {handle}") from None

    def put(self, record: Record) -> None:
        """Replaces the record with the same handle."""
        self.record(record.handle)
        self._records[record.handle] = record

    def chain(self, handle: int) -> list[int]:
        """The handles of the continuation records of a record."""
        handles: list[int] = []
        following = self.record(handle).next
        while following and following not in handles:
            handles.append(following)
            following = self.record(following).next
        return handles

    # Elements

    def element(self, handle: int) -> Element:
        self.record(handle)
        return Element(self, handle)

    def roots(self) -> tuple[int, ...]:
        """The elements of the tree without a parent."""
        return tuple(
            record.handle
            for record in self._records.values()
            if self._in_tree(record) and record.parent not in self._records
        )

    def children(self, handle: int) -> tuple[int, ...]:
        """The child elements in the tree, without the parts."""
        return tuple(
            record.handle
            for record in self._records.values()
            if record.parent == handle
            and record.handle != handle
            and self._in_tree(record)
        )

    def fields(self, handle: int) -> tuple[Row, ...]:
        """The rows the plug-in shows for an element, in its order, followed by those of its
        parts."""
        return tuple(self._rows(self.element(handle), ""))

    def value(self, handle: int, key: str) -> str:
        """The shown value of a field, also of one that is not shown."""
        element, field = self._field(self.element(handle), key)
        return self._shown(field, element)

    def set(self, handle: int, key: str, value: str, *, confirm: bool = False) -> None:
        """Changes a field as the plug-in does, with its checks and side effects."""
        element, field = self._field(self.element(handle), key)
        field = _adapted(field, element)
        if field.visible is not None and not field.visible(element):
            raise ModelError(_NOT_SHOWN)
        if not _editable(field, element):
            raise ModelError(_READ_ONLY)
        stored = _parse(field, value)
        if stored == element.get(field.slot):
            return
        if field.confirm is not None and not confirm:
            question = field.confirm(element, str(stored))
            if question:
                raise ConfirmationRequired(*question)
        old = self._shown(field, element)
        element.put(field.slot, stored)
        if field.renames_objects:
            for handle_ in self._owned_objects(element.handle):
                self._rename_object(handle_, element.name)
        if field.changed is not None:
            field.changed(element, old)
        self.update(element.handle)

    def update(self, handle: int) -> None:
        """Brings an element's records and objects up to date after a change, and the objects
        of its parent, which may depend on it."""
        element = self.element(handle)
        cls = self.classes.get(element.record.record_type)
        if cls is None:
            return
        if cls.written is not None:
            cls.written(element)
        self._name_chain(handle)
        if cls.objects is not None:
            self._sync_objects(element, cls.objects(element))
        parent = element.parent
        if parent is not None:
            parent_cls = self.classes.get(parent.record.record_type)
            if parent_cls is not None and parent_cls.objects is not None:
                self._sync_objects(parent, parent_cls.objects(parent))

    def addable(self, handle: int) -> tuple[ChildRule, ...]:
        """The Add menu entries of an element."""
        cls = self.classes.get(self.record(handle).record_type)
        return () if cls is None else cls.children

    def add(self, handle: int, record_type: int) -> int:
        """Adds a child as the Add menu does; the handle of the new element."""
        rule = self._rule(handle, record_type)
        if rule is None:
            raise LkExtError(
                f"Element {handle} cannot get a child of record type {record_type}"
            )
        if len(self.element(handle).children(record_type)) >= rule.limit:
            raise ModelError(rule.limit_message)
        return self.create(handle, record_type)

    def deletable(self, handle: int) -> Text | None:
        """The Delete menu entry of an element, None when it cannot be deleted."""
        record = self.record(handle)
        rule = self._rule(record.parent, record.record_type)
        return None if rule is None else rule.delete

    def delete(self, handle: int, *, confirm: bool = False) -> None:
        """Deletes an element as the Delete menu does, with its children and objects."""
        record = self.record(handle)
        rule = self._rule(record.parent, record.record_type)
        if rule is None:
            raise LkExtError(f"Element {handle} cannot be deleted")
        siblings = self.element(record.parent).children(record.record_type)
        if len(siblings) <= rule.minimum:
            raise ModelError(rule.minimum_message or rule.limit_message)
        if rule.confirm is not None and not confirm:
            question = rule.confirm(self.element(handle))
            if question:
                raise ConfirmationRequired(*question)
        self.remove(handle)

    def create(self, parent: int, record_type: int) -> int:
        """A new element with the defaults of its class, without the limits of the Add menu."""
        cls = self.classes.get(record_type)
        if cls is None:
            raise ModelError(_MISSING_CLASSES(types=record_type))
        handle = self._new_handle()
        if parent:
            system = self.record(parent).system
        else:
            system = next(
                (
                    record.handle
                    for record in self._records.values()
                    if record.record_type == RecordType.SYSTEM
                ),
                handle,
            )
        self._records[handle] = Record(handle, cls.name.de, record_type, parent, system)
        self._extend_chain(handle, cls.chain)
        if cls.created is not None:
            cls.created(Element(self, handle))
        self.update(handle)
        return handle

    def remove(self, handle: int) -> None:
        """Removes a record with its continuation records and everything it owns."""
        for handle_ in [*self.chain(handle), handle]:
            self._records.pop(handle_)
        for record in list(self._records.values()):
            if record.parent == handle and record.handle in self._records:
                self.remove(record.handle)

    def movable(self, handle: int) -> tuple[bool, bool]:
        """Whether the Up and the Down action can move an element."""
        above, below = self._neighbours(handle)
        return above is not None, below is not None

    def move(self, handle: int, up: bool) -> None:
        """Moves an element up or down as the plug-in does: it swaps its position (Param1)
        with that of the neighbouring sibling of the same type, and for push-button modules
        also the memory positions of their registers with Param4 0."""
        above, below = self._neighbours(handle)
        other = above if up else below
        if other is None:
            raise LkExtError(f"Element {handle} cannot move {'up' if up else 'down'}")
        self._swap(handle, other, (0,))
        if self.record(handle).record_type == RecordType.MODULE_ROCKERS:
            first, second = self._module_register(handle), self._module_register(other)
            if first is not None and second is not None:
                self._swap(first, second, (10, 11))

    # Objects

    def invalid_group_addresses(self) -> list[int]:
        """The group addresses in the objects' records that are none of 1..0xFFFF (0 is no
        group address)."""
        return sorted(
            {
                part.params[14]
                for record in self._records.values()
                if record.record_type in _OBJECTS
                for part in self._parts(record.handle)
                if not 0 <= part.params[14] <= 0xFFFF
            }
        )

    def objects(self) -> tuple[ComObject, ...]:
        """Every communication object, by number."""
        objects: list[ComObject] = []
        for record in self._objects():
            parts = self._parts(record.handle)
            links = [part.params[14] for part in parts if part.params[14] > 0]
            internal = tuple(part.params[18] for part in parts if part.params[18] > 0)
            internal_first = record.bools[9]
            sending = 0 if internal_first and internal else 1
            bools = record.bools
            objects.append(
                ComObject(
                    number=record.params[3],
                    handle=record.handle,
                    owner=record.parent,
                    name=record.name,
                    function=record.strings[1],
                    object_type=record.params[7],
                    flags=ObjectFlags(
                        communication=bools[3],
                        read=bools[4],
                        write=bools[6],
                        transmit=bools[5],
                        update=bools[7],
                        status_request=bools[2],
                    ),
                    links=tuple(
                        (address, index < sending)
                        for index, address in enumerate(links)
                    ),
                    internal_links=internal,
                    internal_first=internal_first,
                )
            )
        return tuple(sorted(objects, key=lambda item: item.number))

    def default_flags(self) -> dict[int, ObjectFlags]:
        """The flags the plug-in creates each object with, by number."""
        found: dict[int, ObjectFlags] = {}
        for record in self._objects():
            cls = self.classes.get(self.record(record.parent).record_type)
            if cls is None or cls.objects is None:
                continue
            key = _object_key(record)
            for spec in cls.objects(self.element(record.parent)):
                if (spec.ident, spec.object_type, spec.function.de) == key:
                    transmit, communication, read, write, update, status = (
                        bool(flag) for flag in spec.flags
                    )
                    found[record.params[3]] = ObjectFlags(
                        communication, read, write, transmit, update, status
                    )
        return found

    def set_links(self, number: int, addresses: Sequence[int]) -> None:
        """Links an object to these raw group addresses; the first one sends."""
        handle = self._object_handle(number)
        if len(set(addresses)) != len(addresses) or not all(
            0 < address <= 0xFFFF for address in addresses
        ):
            raise LkExtError(f"Invalid group addresses {list(addresses)}")
        self._write_links(handle, addresses, self._internal_links(handle))

    def set_internal_links(self, number: int, handles: Sequence[int]) -> None:
        """Links an object to these internal group addresses (handles of their records); they
        come before its group addresses and send (``ComObject.internal_first``)."""
        handle = self._object_handle(number)
        if len(set(handles)) != len(handles) or not all(
            handle_ in self._records
            and self._records[handle_].record_type == RecordType.INTERNAL_ADDRESS
            for handle_ in handles
        ):
            raise LkExtError(f"Invalid internal group addresses {list(handles)}")
        addresses = [part.params[14] for part in self._parts(handle) if part.params[14]]
        self._write_links(handle, addresses, handles)
        record = self.record(handle)
        bools = list(record.bools)
        bools[9] = bool(handles)
        self._records[handle] = replace(record, bools=tuple(bools))

    # Internal group addresses

    def internal_groups(self) -> tuple[InternalGroup, ...]:
        """The internal group addresses, by number."""
        linked: dict[int, list[int]] = {}
        for item in self.objects():
            for group in item.internal_links:
                linked.setdefault(group, []).append(item.number)
        groups = [
            InternalGroup(
                record.handle,
                record.params[9] & 0x7FFF,
                record.name,
                tuple(linked.get(record.handle, ())),
            )
            for record in self._records.values()
            if record.record_type == RecordType.INTERNAL_ADDRESS
        ]
        return tuple(sorted(groups, key=lambda group: (group.number, group.handle)))

    def next_internal_number(self) -> int:
        """The number the plug-in offers for a new internal group: one above the highest."""
        numbers = [
            _group_number(record)
            for record in self._records.values()
            if record.record_type == RecordType.INTERNAL_ADDRESS
        ]
        return max(numbers, default=0) + 1

    def create_internal_group(self, name: str = "", number: int | None = None) -> int:
        """Creates an internal group address as the plug-in's Create action does; the handle
        of the new record. Without a number it takes ``next_internal_number()``, without a
        name the default one."""
        if number is None:
            number = self.next_internal_number()
        if not 0 <= number < _INTERNAL_BASE:
            raise ModelError(_INVALID_GROUP_NUMBER)
        _check_text(name)
        folder = next(
            (
                record.handle
                for record in self._records.values()
                if record.record_type == RecordType.INTERNAL_ADDRESS_FOLDER
            ),
            None,
        )
        if folder is None:
            raise LkExtError("The device has no folder for internal group addresses")
        if any(
            record.record_type == RecordType.INTERNAL_ADDRESS
            and _group_number(record) == number
            for record in self._records.values()
        ):
            raise ModelError(_GROUP_EXISTS)
        handle = self.create(folder, RecordType.INTERNAL_ADDRESS)
        record = self.record(handle)
        params = list(record.params)
        params[0] = number
        params[9] = _INTERNAL_BASE + number
        params[10] = _NO_GROUP_TYPE
        self._records[handle] = replace(
            record, name=name or record.name, params=tuple(params)
        )
        return handle

    def rename_internal_group(self, handle: int, name: str) -> None:
        """Renames an internal group address; the plug-in takes any name, also an empty one."""
        record = self._internal_group(handle)
        _check_text(name)
        self._records[handle] = replace(record, name=name)

    def delete_internal_group(self, handle: int, *, confirm: bool = False) -> None:
        """Deletes an internal group address; the objects linked to it lose that link."""
        record = self._internal_group(handle)
        linked = [
            object_.handle
            for object_ in self._records.values()
            if object_.record_type in _OBJECTS
            and handle in self._internal_links(object_.handle)
        ]
        if not confirm:
            question = [_DELETE_GROUP, _group_label(record)]
            if linked:
                question.append(_ASSOCIATIONS)
            raise ConfirmationRequired(*question)
        for object_ in linked:
            self._unlink(object_, handle)
        self.remove(handle)

    def link_internal_group(self, number: int, group: int) -> None:
        """Links an object to an internal group address as the plug-in's Connect action does.
        The group takes the type of its first object; the internal groups of an object are
        ordered by number, the sending one first."""
        handle = self._object_handle(number)
        record = self.record(handle)
        group_record = self._internal_group(group)
        addresses = [part.params[14] for part in self._parts(handle) if part.params[14]]
        internal = self._internal_links(handle)
        if group in internal:
            raise ModelError(_ALREADY_LINKED)
        group_type = record.params[7] - 1
        if group_record.params[10] not in (_NO_GROUP_TYPE, group_type):
            raise ModelError(
                _WRONG_TYPE,
                "",
                _WRONG_TYPE_OBJECT(name=_object_label(record)),
                _WRONG_TYPE_GROUP(name=_group_label(group_record)),
            )
        limit = record.params[12]
        if 0 < limit <= len(addresses) + len(internal):
            raise ModelError(_LINK_LIMIT)
        internal_first = record.bools[9] or not (addresses or internal)
        internal.append(group)
        by_address: dict[int, int] = {}
        for handle_ in internal:
            linked = self._records.get(handle_)
            if linked is not None and linked.record_type == RecordType.INTERNAL_ADDRESS:
                by_address.setdefault(linked.params[9] & 0xFFFF, handle_)
        ordered = [by_address[address] for address in sorted(by_address)]
        if internal_first and internal[0] in ordered:
            ordered.remove(internal[0])
            ordered.insert(0, internal[0])
        self._write_links(handle, addresses, ordered)
        bools = list(self.record(handle).bools)
        bools[9] = internal_first
        self._records[handle] = replace(self.record(handle), bools=tuple(bools))
        self._set_group_type(group, group_type)

    def unlink_internal_group(self, number: int, group: int) -> None:
        """Removes the link of an object to an internal group address; a group no object
        links any more loses its type."""
        self._internal_group(group)
        self._unlink(self._object_handle(number), group)

    def set_flags(self, number: int, flags: ObjectFlags) -> None:
        """Stores the communication flags of an object."""
        record = self.record(self._object_handle(number))
        bools = list(record.bools)
        bools[2] = flags.status_request
        bools[3] = flags.communication
        bools[4] = flags.read
        bools[5] = flags.transmit
        bools[6] = flags.write
        bools[7] = flags.update
        self._records[record.handle] = replace(record, bools=tuple(bools))

    def object_parameters(self) -> dict[int, int]:
        """The values of the product parameters ``Objekt N``: the object type of object N,
        0 for a number without object."""
        values = dict.fromkeys(range(OBJECT_COUNT), 0)
        for record in self._objects():
            values[record.params[3]] = record.params[7]
        return values

    # Memory

    def allocate_memory(self, area: int, size: int) -> int:
        """The first position of ``size`` free bytes in a memory area (Param10 of a register,
        timer or variable); the RAM (area 0) also holds the objects."""
        used: set[int] = set()
        for record in self._records.values():
            if record.record_type in _MEMORY_RECORDS and record.params[9] == area:
                used.update(
                    range(record.params[10], record.params[10] + record.params[7])
                )
        if area == _RAM:
            for record in self._ram_objects():
                size_ = _OBJECT_BYTES.get(record.params[7], 1)
                used.update(range(record.params[10], record.params[10] + size_))
        position = 0
        while not used.isdisjoint(range(position, position + size)):
            position += 1
        return position

    # Internals

    def _new_handle(self) -> int:
        handle = self._next_handle
        self._next_handle += 1
        return handle

    def _in_tree(self, record: Record) -> bool:
        cls = self.classes.get(record.record_type)
        return _is_element(record) and (cls is None or not cls.role)

    def _parts_of(self, element: Element) -> Iterator[tuple[str, Element]]:
        """The parts of an element with their roles."""
        for child in element.children():
            cls = self.classes.get(child.record.record_type)
            if cls is not None and cls.role:
                yield cls.role, child

    def _rows(self, element: Element, prefix: str) -> Iterator[Row]:
        cls = self.classes.get(element.record.record_type)
        for field in () if cls is None else cls.fields:
            field = _adapted(field, element)
            if field.visible is None or field.visible(element):
                yield Row(
                    key=prefix + field.key,
                    label=field.label,
                    kind=field.kind,
                    value=self._shown(field, element),
                    choices=field.choices,
                    minimum=field.minimum,
                    maximum=field.maximum,
                    step=field.step,
                    decimals=field.decimals,
                    max_length=field.max_length,
                    caption=field.caption,
                    editable=_editable(field, element),
                )
        for role, part in self._parts_of(element):
            yield from self._rows(part, f"{prefix}{role}.")

    def _field(self, element: Element, key: str) -> tuple[Element, Field]:
        """The element and field of a key; a key with a role belongs to that part."""
        role, dot, rest = key.partition(".")
        if dot:
            for role_, part in self._parts_of(element):
                if role_ == role:
                    return self._field(part, rest)
        cls = self.classes.get(element.record.record_type)
        for field in () if cls is None else cls.fields:
            if field.key == key:
                return element, field
        raise LkExtError(f"Element {element.handle} has no field {key!r}")

    def _shown(self, field: Field, element: Element) -> str:
        stored = element.get(field.slot)
        if field.kind == Kind.DECIMAL:
            return format(Decimal(stored) / 10**field.decimals, "f")
        text = str(stored)
        return field.show(text) if field.show is not None else text

    def _rule(self, parent: int, record_type: int) -> ChildRule | None:
        if parent not in self._records:
            return None
        return next(
            (rule for rule in self.addable(parent) if rule.record_type == record_type),
            None,
        )

    def _extend_chain(self, handle: int, count: int) -> None:
        """Appends continuation records until the record has ``count`` of them."""
        owner = self.record(handle)
        chain = self.chain(handle)
        last = self.record(chain[-1]) if chain else owner
        for _ in range(count - len(chain)):
            new = Record(
                self._new_handle(),
                owner.name,
                RecordType.CONTINUATION,
                handle,
                owner.system,
            )
            self._records[last.handle] = replace(
                self._records[last.handle], next=new.handle
            )
            self._records[new.handle] = new
            last = new
        self._name_chain(handle)

    def _name_chain(self, handle: int) -> None:
        owner = self.record(handle)
        if owner.record_type == RecordType.COM_OBJECT:
            label = f"{owner.name} [{owner.strings[1]}]"
        else:
            cls = self.classes.get(owner.record_type)
            if cls is not None and cls.chain_label is not None:
                label = cls.chain_label(Element(self, handle))
            else:
                label = owner.name
        for handle_ in self.chain(handle):
            self._records[handle_] = replace(
                self._records[handle_], name=f"Next from {label} {handle}"
            )

    def _objects(self) -> Iterator[Record]:
        return (
            record
            for record in self._records.values()
            if record.record_type == RecordType.COM_OBJECT
        )

    def _ram_objects(self) -> Iterator[Record]:
        """The objects that take RAM: all but those whose first continuation record has
        Param1 set."""
        for record in self._objects():
            chain = self.chain(record.handle)
            if not chain or not self.record(chain[0]).params[0]:
                yield record

    def _parts(self, handle: int) -> list[Record]:
        """A record followed by its continuation records."""
        return [self.record(handle), *map(self.record, self.chain(handle))]

    def _write_links(
        self, handle: int, addresses: Sequence[int], internal: Sequence[int]
    ) -> None:
        """Stores the group addresses and internal links of an object, one of each per
        record, with at least one continuation record. An address keeps its own sub-group
        id when ``group_ids`` has none for it."""
        own_ids = {
            part.params[14]: part.params[13]
            for part in self._parts(handle)
            if part.params[13] > 0 and part.params[14] > 0
        }
        continuations = max(1, len(addresses) - 1, len(internal) - 1)
        chain = self.chain(handle)
        if len(chain) > continuations:
            for extra in chain[continuations:]:
                self._records.pop(extra)
            last = self.record(chain[continuations - 1])
            self._records[last.handle] = replace(last, next=0)
        self._extend_chain(handle, continuations)
        for index, part in enumerate(self._parts(handle)):
            address = addresses[index] if index < len(addresses) else 0
            params = list(part.params)
            params[13] = self.group_ids.get(address) or own_ids.get(address, 0)
            params[14] = address
            params[18] = internal[index] if index < len(internal) else 0
            self._records[part.handle] = replace(part, params=tuple(params))

    def _object_handle(self, number: int) -> int:
        for record in self._objects():
            if record.params[3] == number:
                return record.handle
        raise LkExtError(f"No object with number {number}")

    def _internal_links(self, handle: int) -> list[int]:
        return [part.params[18] for part in self._parts(handle) if part.params[18]]

    def _internal_group(self, handle: int) -> Record:
        record = self.record(handle)
        if record.record_type != RecordType.INTERNAL_ADDRESS:
            raise LkExtError(f"Record {handle} is no internal group address")
        return record

    def _unlink(self, handle: int, group: int) -> None:
        """Removes an object's link to an internal group; the sending order stays."""
        internal = self._internal_links(handle)
        if group in internal:
            internal.remove(group)
            addresses = [
                part.params[14] for part in self._parts(handle) if part.params[14]
            ]
            self._write_links(handle, addresses, internal)
        if not any(
            group in self._internal_links(record.handle)
            for record in self._records.values()
            if record.record_type in _OBJECTS
        ):
            self._set_group_type(group, _NO_GROUP_TYPE)

    def _set_group_type(self, handle: int, group_type: int) -> None:
        record = self.record(handle)
        params = list(record.params)
        params[10] = group_type
        self._records[handle] = replace(record, params=tuple(params))

    def _neighbours(self, handle: int) -> tuple[int | None, int | None]:
        """The siblings above and below a movable element, by position (Param1); of siblings
        with the same position only the first counts."""
        record = self.record(handle)
        if record.record_type not in _MOVABLE or record.parent not in self._records:
            return None, None
        by_position: dict[int, int] = {}
        for sibling in self._records.values():
            if (
                sibling.parent == record.parent
                and sibling.record_type == record.record_type
            ):
                by_position.setdefault(sibling.params[0], sibling.handle)
        positions = sorted(by_position)
        index = positions.index(record.params[0])
        above = by_position[positions[index - 1]] if index else None
        below = (
            by_position[positions[index + 1]] if index + 1 < len(positions) else None
        )
        return above, below

    def _module_register(self, module: int) -> int | None:
        return next(
            (
                record.handle
                for record in self._records.values()
                if record.parent == module
                and record.record_type == RecordType.REGISTER
                and record.params[3] == 0
            ),
            None,
        )

    def _swap(self, first: int, second: int, indexes: Sequence[int]) -> None:
        """Swaps these params of two records."""
        one, other = self.record(first), self.record(second)
        params, params_ = list(one.params), list(other.params)
        for index in indexes:
            params[index], params_[index] = params_[index], params[index]
        self._records[first] = replace(one, params=tuple(params))
        self._records[second] = replace(other, params=tuple(params_))

    def _owned_objects(self, owner: int) -> list[int]:
        return [record.handle for record in self._objects() if record.parent == owner]

    def _rename_object(self, handle: int, name: str) -> None:
        self._records[handle] = replace(self._records[handle], name=name)
        self._name_chain(handle)

    def _sync_objects(self, element: Element, specs: Sequence[ObjectSpec]) -> None:
        """Deletes the element's objects no spec asks for and creates the missing ones. An
        object matches a spec by ident, object type and function text, so an object whose
        type or function changes is created again."""
        wanted = [(spec.ident, spec.object_type, spec.function.de) for spec in specs]
        kept: set[tuple[int, int, str]] = set()
        for handle in self._owned_objects(element.handle):
            key = _object_key(self.record(handle))
            if key in wanted:
                kept.add(key)
            else:
                self.remove(handle)
        for spec, key in zip(specs, wanted, strict=True):
            if key not in kept:
                self._create_object(element, spec)

    def _create_object(self, owner: Element, spec: ObjectSpec) -> None:
        used = {record.params[3] for record in self._objects()}
        number = next((n for n in range(OBJECT_COUNT) if n not in used), None)
        if number is None:
            raise ModelError(_NO_OBJECT_NUMBER)
        byte, bit = self._allocate(spec.object_type)
        transmit, communication, read, write, update, status = (
            bool(flag) for flag in spec.flags
        )
        ref = self.object_refs.get((number, spec.object_type))
        parameter = self.object_parameter_ids.get(number)
        params = (
            spec.order + number,
            0,
            0 if ref is None else _OBJECT_ID + ref,
            number,
            0 if parameter is None else _OBJECT_PARAMETER + parameter,
            _io_type(read, write),
            0,
            spec.object_type,
            spec.ident,
            0 if ref is None else _OBJECT_REF + ref,
            byte,
            bit,
            -1,
            0,
            0,
            1000 + number,
            spec.object_type,
            _FLAG_ACCESS,
            0,
        )
        bools = (
            False,
            False,
            status,
            communication,
            read,
            transmit,
            write,
            update,
            False,
            False,
        )
        name = owner.name if spec.name is None else spec.name.de
        strings = ("", spec.function.de, "", "", "")
        handle = self._new_handle()
        record = owner.record
        self._records[handle] = Record(
            handle,
            name,
            RecordType.COM_OBJECT,
            record.handle,
            record.system,
            0,
            params,
            bools,
            strings,
        )
        self._extend_chain(handle, 1)

    def _allocate(self, object_type: int) -> tuple[int, int]:
        """The RAM position of a new object of this type: a 1-bit object goes into the first
        byte of 1-bit objects with a free bit, everything else into the first free bytes."""
        if object_type == 1:
            bits: dict[int, set[int]] = {}
            for record in self._ram_objects():
                if record.params[7] == 1:
                    bits.setdefault(record.params[10], set()).add(record.params[11])
            for byte in sorted(bits):
                free = [bit for bit in range(8) if bit not in bits[byte]]
                if free:
                    return byte, free[0]
        return self.allocate_memory(_RAM, _OBJECT_BYTES.get(object_type, 1)), 0


def new_device(
    device_id: int,
    created: datetime,
    charset: bytes = b"",
    classes: Mapping[int, ElementClass] | None = None,
    *,
    object_refs: Mapping[tuple[int, int], int] | None = None,
    object_parameter_ids: Mapping[int, int] | None = None,
) -> Device:
    """A new device as the plug-in creates it: the data stream of ``defaults.new_stream``
    with the default element tree. ``object_refs`` and ``object_parameter_ids`` (see
    ``Device``) give the objects the ids of the product data."""
    from xknxeditor.vendor.lkext.smartsensor import defaults

    device = Device.read(defaults.new_stream(device_id, created, charset), classes)
    device.object_refs.update(object_refs or {})
    device.object_parameter_ids.update(object_parameter_ids or {})
    defaults.build_tree(device, device_id)
    return device


def _adapted(field: Field, element: Element) -> Field:
    return field if field.adapt is None else field.adapt(element, field)


def _is_element(record: Record) -> bool:
    return record.record_type not in _NOT_ELEMENTS


def _editable(field: Field, element: Element) -> bool:
    return field.kind != Kind.READ_ONLY and (
        field.editable is None or field.editable(element)
    )


def _io_type(read: bool, write: bool) -> int:
    if read and write:
        return 2
    if write:
        return 0
    return 1 if read else 3


def _parse(field: Field, value: str) -> int | str:
    """The value to store for a field, checked as the plug-in checks it."""
    match field.kind:
        case Kind.CHOICE:
            try:
                number = int(value)
            except ValueError:
                raise ModelError(_NOT_A_CHOICE) from None
            if number not in {choice.value for choice in field.choices}:
                raise ModelError(_NOT_A_CHOICE)
            return number
        case Kind.INTEGER | Kind.DECIMAL:
            try:
                number = Decimal(value.strip().replace(",", "."))
            except InvalidOperation:
                raise ModelError(_NOT_A_NUMBER) from None
            if not number.is_finite() or (
                field.kind == Kind.INTEGER and number != int(number)
            ):
                raise ModelError(_NOT_A_NUMBER)
            if (field.minimum is not None and number < field.minimum) or (
                field.maximum is not None and number > field.maximum
            ):
                raise ModelError(
                    _OUT_OF_RANGE(
                        minimum=str(field.minimum), maximum=str(field.maximum)
                    )
                )
            scaled = number * 10**field.decimals
            rounding = ROUND_DOWN if field.truncate else ROUND_HALF_UP
            return int(scaled.to_integral_value(rounding=rounding))
        case _:
            _check_text(value)
            if field.max_length and len(value) > field.max_length:
                raise ModelError(field.too_long or _TOO_LONG(length=field.max_length))
            return value


def _check_text(text: str) -> None:
    if any(char in text for char in "\0\r\n") or not _encodable(text):
        raise ModelError(_BAD_CHARACTER)


def _group_number(record: Record) -> int:
    """The number the plug-in compares internal groups by (12 bits of it)."""
    return record.params[9] & 0xFFF


def _group_label(record: Record) -> str:
    """An internal group as the plug-in names it in its messages."""
    position = record.params[0]
    return f"[{position}] {record.name}" if position >= 0 else record.name


def _object_label(record: Record) -> str:
    function = record.strings[1]
    return f"{record.name} [{function}]" if function else record.name


def _encodable(text: str) -> bool:
    try:
        text.encode(ENCODING)
    except UnicodeEncodeError:
        return False
    return True
