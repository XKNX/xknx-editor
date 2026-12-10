"""Effective, ordered inputs for the panel image recipes."""

from __future__ import annotations

from dataclasses import dataclass

from xknxeditor.vendor.powertool.nrbf import Record, Value

from .blob import RcpError
from .definitions import PRODUCTS
from .graph import Graph
from .model import object_size
from .parameters import ParameterSpec
from .pdb.evaluation import Values
from .pdb.layout import Layout
from .pdb.model import Database, Definition
from .pdb.model import Value as PdbValue
from .project import Project
from .tables import Address


@dataclass(frozen=True)
class Parameter:
    key: str
    spec: ParameterSpec
    value: int | float | str | None


@dataclass(frozen=True)
class Object:
    position: int
    size: int
    send: bool
    receive: bool
    communication: bool
    read: bool
    update: bool
    request: bool
    links: tuple[Address, ...]
    senders: tuple[bool, ...] = ()


@dataclass(frozen=True)
class Channel:
    key: str
    definition: Definition
    number: int
    parameters: tuple[Parameter, ...]
    objects: tuple[Object, ...]
    values: Values


@dataclass(frozen=True)
class Device:
    definition: Definition
    parameters: tuple[Parameter, ...]
    channels: tuple[Channel, ...]
    values: Values


class ProjectView:
    """Navigate only reachable instances, retaining collection order and rejecting cycles."""

    def __init__(self, project: Project) -> None:
        self.project = project
        self.graph = Graph(project.document)

    def member(self, value: Value, *path: str) -> Value:
        value = self.graph.resolve(value)
        for name in path:
            if not isinstance(value, Record) or name not in value.members:
                raise RcpError(f"Missing project member {name}")
            value = self.graph.resolve(value.members[name])
        return value

    def text(self, value: Value, *path: str) -> str:
        result = self.member(value, *path)
        if not isinstance(result, str):
            raise RcpError(f"Expected project text at {path}")
        return result

    def number(self, value: Value, *path: str) -> int:
        result = self.member(value, *path)
        if isinstance(result, Record):
            result = self.member(result, "value__")
        if type(result) is not int:
            raise RcpError(f"Expected project integer at {path}")
        return result

    def collection(self, value: Value, *path: str) -> tuple[Record, ...]:
        return tuple(
            self.graph.record(item)
            for item in self.graph.items(self.member(value, *path))
        )

    def bytes(self, value: Value, *path: str) -> bytes:
        value = self.member(value, *path)
        if isinstance(value, bytes):
            return value
        if isinstance(value, list) and all(
            type(n) is int and 0 <= n <= 255 for n in value
        ):
            return bytes(self.number(n) for n in value)
        raise RcpError(f"Expected project byte array at {path}")

    def tree(self, value: Value, field: str) -> tuple[Record, ...]:
        result: list[Record] = []
        pending = list(reversed(self.collection(value, field)))
        seen: set[int] = set()
        while pending:
            record = pending.pop()
            if id(record) in seen or len(seen) >= 100_000:
                raise RcpError("Cyclic or oversized project tree")
            seen.add(id(record))
            result.append(record)
            pending.extend(reversed(self.collection(record, field)))
        return tuple(result)

    def devices(self) -> tuple[Record, ...]:
        return self.collection(
            self.project.root, "project", "devicesList", "Collection+persObject"
        )

    def actions(self) -> tuple[Record, ...]:
        """Reach actions through project, room and object collections, once per instance."""
        owner = self.member(self.project.root, "project", "persObject")
        actions = list(self.collection(owner, "actions"))
        rooms = {id(room): room for room in self.collection(owner, "rooms")}
        for device in self.devices():
            room = self.member(device, "room")
            if isinstance(room, Record):
                rooms[id(room)] = room
            for channel in self.tree(device, "prjChannels"):
                for obj in self.collection(
                    self.member(channel, "prjApplication"), "communicationObjects"
                ):
                    actions.extend(
                        self.graph.record(self.member(a, "action"))
                        for a in self.collection(obj, "associations")
                    )
        for room in rooms.values():
            actions.extend(self.collection(room, "actions"))
        return tuple({id(action): action for action in actions}.values())


class InputBuilder(ProjectView):
    def __init__(self, project: Project, database: Database, culture: str = "") -> None:
        """``culture`` selects the product texts, as the language the tool runs in."""
        super().__init__(project)
        self.layout = Layout(database)
        self.culture = culture
        for device in self.devices():
            owners = [device]
            owners.extend(
                self.graph.record(self.member(c, "prjApplication"))
                for c in self.tree(device, "prjChannels")
            )
            for owner in owners:
                for parameter in self.tree(owner, "prjParameters"):
                    name = self.text(parameter, "fullTypeName")
                    if name in self.layout.shared:
                        self.layout.shared[name] = self.number(parameter, "paramValue")

    def raw_values(self, owner: Record, scope: str) -> dict[str, int]:
        return {
            self.text(p, "fullTypeName").removeprefix(scope + "+"): self.number(
                p, "paramValue"
            )
            for p in self.tree(owner, "prjParameters")
        }

    def parameters(self, owner: Record, context: Values) -> tuple[Parameter, ...]:
        result: list[Parameter] = []
        for item in self.tree(owner, "prjParameters"):
            name = self.text(item, "fullTypeName")
            definition = self.layout.definition(name)
            fields = self.layout.fields(definition, context)

            def number(
                key: str, default: int = 0, fields: dict[str, PdbValue] = fields
            ) -> int:
                return self.layout.integer(fields.get(key, default), context)

            kind = self.layout.integer(
                self.layout.property(definition, "Type", context), context
            )
            if number("AddressAttribute") == 2 or kind in (6, 7):
                continue
            if number("AddressAttribute") != 1:
                raise RcpError(f"Unsupported absolute parameter mapping: {name}")
            value: int | float | str | None = self.number(item, "paramValue")
            if kind in (11, 22, 24):
                raw = self.member(item, "stringValue")
                if self.member(item, "stringValueInitialized"):
                    if raw is not None and not isinstance(raw, str):
                        raise RcpError(f"Invalid text value: {name}")
                    value = raw
                else:
                    value = self.layout.text(fields.get("StringValue"), self.culture)
            elif kind == 18:
                raw_float = self.member(item, "floatValue")
                value_float = (
                    raw_float
                    if self.member(item, "floatValueInitialized")
                    else fields.get("FloatValue", 0.0)
                )
                if not isinstance(value_float, int | float):
                    raise RcpError(f"Invalid floating value: {name}")
                value = float(value_float)
            if number("SubType") == 2:
                raise RcpError(
                    f"Manufacturer symbol mapping requires its imported symbol pool: {name}"
                )
            result.append(
                Parameter(
                    name,
                    ParameterSpec(
                        number("Addr"),
                        number("Size"),
                        kind,
                        number("Mask"),
                        number("Shift"),
                        number("Init"),
                    ),
                    value,
                )
            )
        return tuple(result)

    def objects(self, application: Record, context: Values) -> tuple[Object, ...]:
        result: list[Object] = []
        for item in self.collection(application, "communicationObjects"):
            holder = self.graph.record(self.member(item, "prodObject"))
            name = self.text(holder, "typeName")
            definition = self.layout.definition(PRODUCTS + name)
            fields = self.layout.fields(definition, context)
            kind = self.layout.integer(
                self.layout.property(definition, "Type", context), context
            )
            links: list[Address] = []
            senders: list[bool] = []
            for association in self.collection(item, "associations"):
                action = self.member(association, "action")
                if not links and kind in (24, 25, 26, 27, 30):
                    kind = self.number(action, "objectType")
                link = Address(
                    self.number(action, "groupAddress"),
                    bool(self.member(action, "internalAddress")),
                    bool(self.member(association, "groupSpeaker")),
                )
                links.append(link)
                senders.append(bool(self.member(association, "send")))

            def flag(
                field: str,
                key: str,
                item: Record = item,
                fields: dict[str, PdbValue] = fields,
            ) -> bool:
                return bool(
                    self.member(item, field)
                    if self.member(item, field + "Initialized")
                    else fields.get(key, False)
                )

            sizes = {
                "1 Bit": 0,
                "2 Bit": 1,
                "4 Bit": 3,
                "1 Byte": 7,
                "2 Bytes": 8,
                "3 Bytes": 9,
                "4 Bytes": 10,
                "14 Bytes": 14,
            }
            size = object_size(kind)
            if size not in sizes and kind != 0:
                raise RcpError(f"Unknown communication object size: {name}")
            result.append(
                Object(
                    self.layout.integer(fields.get("Position", 0), context),
                    sizes[size] if size is not None else 0,
                    flag("isSend", "IsSend"),
                    flag("isReceive", "IsReceive"),
                    flag("communication", "Communication"),
                    flag("read", "Read"),
                    flag("receive", "Receive"),
                    flag("stateRequest", "StateRequest"),
                    tuple(links),
                    tuple(senders),
                )
            )
        return tuple(result)

    def build(self) -> tuple[Device, ...]:
        result: list[Device] = []
        for device in self.devices():
            product = self.layout.definition(
                PRODUCTS + self.text(device, "productTypeName")
            )
            global_values = self.raw_values(device, product.type_name)
            context = Values(global_=global_values, shared=self.layout.shared)
            channels: list[Channel] = []
            for channel in self.tree(device, "prjChannels"):
                definition = self.layout.definition(self.text(channel, "fullTypeName"))
                fields = self.layout.fields(definition, context)
                if fields.get("DoubleChannel"):
                    raise RcpError(
                        f"Partner channel compilation is not qualified: {definition.type_name}"
                    )
                application = self.graph.record(self.member(channel, "prjApplication"))
                name = PRODUCTS + self.text(
                    application, "application", "typeNameApplication"
                )
                app = self.layout.definition(name)
                values = Values(
                    self.raw_values(application, name),
                    global_values,
                    self.layout.shared,
                )
                if bool(self.member(channel, "isHidden")):
                    raise RcpError(
                        f"Hidden partner channel compilation is not qualified: {definition.type_name}"
                    )
                app_type = self.layout.integer(
                    self.layout.property(app, "Type", values), values
                )
                for p in self.tree(application, "prjParameters"):
                    pd = self.layout.definition(self.text(p, "fullTypeName"))
                    if (
                        self.layout.integer(
                            self.layout.property(pd, "Type", values), values
                        )
                        == 23
                    ):
                        app_type |= self.number(p, "paramValue")
                channels.append(
                    Channel(
                        self.text(channel, "typeName"),
                        app,
                        self.layout.integer(
                            fields.get("DNum" if app_type & 2 else "Num", 0), context
                        ),
                        self.parameters(application, values),
                        self.objects(application, values),
                        values,
                    )
                )
            result.append(
                Device(
                    product, self.parameters(device, context), tuple(channels), context
                )
            )
        return tuple(result)
