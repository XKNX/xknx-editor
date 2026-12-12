"""Build a :class:`~xknxeditor.vendor.rcp.model.Panel` from the RCP tool's project.

The project (``BJE.rcp.RCPData.InnerProject``) holds the tool's object graph: its persistence
layer (``BJE.pp.Persistence``) has the functions of the panel as devices, each with a tree of
channels; a channel has the application chosen for it, with its parameters and group objects,
and a group object its associations to group addresses (actions). The product data
(``BJE.RCP.ProductDatabase``) gives names, parameter texts and value lists.

The panel numbers its group objects in the order of that tree: the functions by their display
order, in each the channels as listed, a channel's own objects before its sub-channels'.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any, cast

from xknxeditor.vendor.powertool.nrbf import (
    Document,
    Limits,
    Record,
    Reference,
    read_document,
)

from .blob import MAX_PROJECT_SIZE, RcpError, project_stream
from .model import (
    Channel,
    CommunicationObject,
    Function,
    Link,
    ObjectFlags,
    Panel,
    Setting,
)

__all__ = ["read_panel", "read_project"]

# The types of a channel's group objects by key, as the product data computes them.
ObjectTypes = Callable[[Record], Mapping[str, int]]

# The tool's project is far larger than a PowerTool blob: the product data alone has some
# hundred thousand objects.
_LIMITS = Limits(size=MAX_PROJECT_SIZE, records=4_000_000, cells=16_000_000)
_MAX_DEPTH = 64
_MAX_TREE_NODES = 100_000

_ROOT = "BJE.rcp.RCPData.InnerProject"
_PRODUCTS = "BJE.RCP.ProductDatabase."
_NAME_KEYS = ("Par_ButtonText", "Par_CtrlButtonName", "Par_ButtonName")
_START_PAGE = "Par_StartPageUse"

# Parameter types of the product data.
_GROUP, _ENUM, _SIGNED, _TABLE, _FLOAT, _BITMAP, _APP_TYPE, _CHANNEL_ENUM = (
    7,
    8,
    9,
    15,
    18,
    20,
    23,
    26,
)
_STRINGS = (11, 22, 24, 25)
_TIMERS = (12, 13, 14)
_KINDS = {
    _GROUP: "group",
    _ENUM: "choice",
    _APP_TYPE: "choice",
    _CHANNEL_ENUM: "choice",
    **dict.fromkeys(_STRINGS, "text"),
    **dict.fromkeys(_TIMERS, "time"),
    _TABLE: "table",
    16: "column",
    _BITMAP: "symbol",
}


def read_panel(data: bytes) -> Panel:
    """The panel configuration in ``data``: the ``SystemBDownload`` binary data of the
    device, or the project stream itself. Raises :class:`RcpError` for anything else."""
    stream = data if data[:1] == b"\x00" else project_stream(data)
    if len(stream) > MAX_PROJECT_SIZE:
        raise RcpError("RCP project is too large")
    try:
        document = read_document(stream.rstrip(b"\x00") or stream, _LIMITS)
    except (ValueError, UnicodeDecodeError) as exc:
        raise RcpError(f"RCP project is damaged: {exc}") from exc
    return read_project(document)


def read_project(document: Document, types: ObjectTypes | None = None) -> Panel:
    """The panel configuration of the RCP tool's object graph ``document`` (as
    :func:`~xknxeditor.vendor.powertool.nrbf.read_document` reads it).

    An object's type can depend on parameters; the project keeps only the type it was
    created with. ``types`` gives the current ones of a channel's objects; without it, the
    stored types are reported."""
    try:
        return _Reader(_Graph(document), types).panel()
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        if isinstance(exc, RcpError):
            raise
        raise RcpError(f"RCP project is damaged: {exc}") from exc


class _Graph:
    """Navigation over a read stream: references followed, lists and hash tables as items."""

    def __init__(self, document: Document) -> None:
        self.document = document
        self.items_read = 0

    @property
    def root(self) -> Any:
        return self.resolve(self.document.root)

    def resolve(self, value: Any) -> Any:
        seen: set[int] = set()
        while isinstance(value, Reference):
            if value.id in seen or len(seen) >= _MAX_DEPTH:
                raise RcpError("RCP project has cyclic or too deep references")
            seen.add(value.id)
            value = self.document.objects[value.id]
        return value

    def member(self, obj: Any, *path: str) -> Any:
        """Follow members ``path`` from ``obj``; None when one is missing or not a class."""
        value = self.resolve(obj)
        for name in path:
            if not isinstance(value, Record):
                return None
            value = self.resolve(value.members.get(name))
        return value

    def items(self, value: Any) -> list[Any]:
        """The resolved items of an array, or of a list (``ArrayList``, ``List<T>`` or a class
        derived from one: its ``_items`` up to ``_size``); empty for anything else."""
        value = self.resolve(value)
        seen: set[int] = set()
        sizes: list[int] = []
        while isinstance(value, Record):
            if id(value) in seen or len(seen) >= _MAX_DEPTH:
                raise RcpError("RCP project has cyclic or too deep collections")
            seen.add(id(value))
            items_key = _member_named(value, "_items")
            if items_key is None:
                return []
            size_key = _member_named(value, "_size")
            size = value.members.get(size_key) if size_key else None
            if isinstance(size, int):
                if size < 0:
                    raise RcpError("RCP project has a negative collection size")
                sizes.append(size)
            value = self.resolve(value.members[items_key])
        if isinstance(value, list | bytes):
            items = cast(list[Any] | bytes, value)
            count = min(len(items), *sizes) if sizes else len(items)
            self.items_read += count
            if self.items_read > _MAX_TREE_NODES:
                raise RcpError("RCP project collection expansion is too large")
            return [self.resolve(item) for item in items[:count]]
        return []

    def mapping(self, value: Any) -> dict[Any, Any]:
        """The resolved entries of a ``Hashtable`` (its ``Keys`` and ``Values``)."""
        table = self.resolve(value)
        if not isinstance(table, Record):
            return {}
        keys = self.items(table.members.get("Keys"))
        values = self.items(table.members.get("Values"))
        return dict(zip(keys, values, strict=False))

    def instances(self, prefix: str) -> Iterator[Record]:
        for value in self.document.objects.values():
            if isinstance(value, Record) and value.type_name.startswith(prefix):
                yield value


def _member_named(record: Record, name: str) -> str | None:
    """The member ``name`` of ``record``, also as a derived class writes a base class's
    member (``"ArrayList+_items"``)."""
    if name in record.members:
        return name
    return next((key for key in record.members if key.endswith("+" + name)), None)


def _enum_value(value: Any) -> int:
    """The number of a .NET enum value (a struct with ``value__``) or of a plain number."""
    if isinstance(value, Record):
        value = value.members.get("value__")
    return _number(value)


class _Reader:
    def __init__(self, graph: _Graph, types: ObjectTypes | None) -> None:
        self.graph = graph
        self.types = types
        self.products: dict[str, Record] = {
            obj.type_name.removeprefix(_PRODUCTS): obj
            for obj in graph.instances(_PRODUCTS)
        }
        self.number = 0
        self.addresses: dict[int, str] = {}
        self.channel_names = self.collection(self.get(graph.root, "channelNameList"))

    # --- helpers ---------------------------------------------------------------------------

    def get(self, obj: Any, *path: str) -> Any:
        return self.graph.member(obj, *path)

    def text(self, obj: Any, *path: str) -> str:
        value = self.get(obj, *path)
        return value if isinstance(value, str) else ""

    def collection(self, value: Any) -> list[Record]:
        """The items of one of the tool's collections (a class with its list in ``ar``) or of
        a list."""
        value = self.graph.resolve(value)
        if value is None:
            return []
        if isinstance(value, Record) and "ar" in value.members:
            value = value.members["ar"]
        return [item for item in self.graph.items(value) if isinstance(item, Record)]

    # --- the tree --------------------------------------------------------------------------

    def descend(self, record: Record, path: frozenset[int]) -> frozenset[int]:
        if id(record) in path:
            raise RcpError("RCP project has a cyclic channel or parameter tree")
        if len(path) >= _MAX_DEPTH:
            raise RcpError("RCP project channel or parameter tree is too deep")
        return path | {id(record)}

    def channels(
        self, parent: Record, path: frozenset[int] = frozenset()
    ) -> tuple[Channel, ...]:
        result: list[Channel] = []
        for channel in self.collection(parent.members.get("prjChannels")):
            product = self.get(channel, "channel", "channel") or self.products.get(
                self.text(channel, "typeName")
            )
            visible = (
                channel.members.get("visible")
                if channel.members.get("setVisible")
                else self.get(product, "Channel+visible")
            )
            if not visible and channel.members.get("isHidden"):
                continue
            result.append(self.channel(channel, path, visible=bool(visible)))
        return tuple(result)

    def panel(self) -> Panel:
        root = self.graph.root
        if not isinstance(root, Record) or root.type_name != _ROOT:
            raise RcpError("Not a Busch-Jaeger RCP project")
        devices = self.collection(
            self.get(root, "project", "devicesList", "Collection+persObject")
        )
        devices.sort(key=lambda device: _number(device.members.get("displayOrder")))
        functions = tuple(self.function(device) for device in devices)
        start = ""
        for function in functions:
            for channel in function.channels:
                setting = channel.setting(_START_PAGE)
                if setting is not None and not start:
                    start = setting.value
        return Panel(functions, dict(sorted(self.addresses.items())), start)

    def function(self, device: Record) -> Function:
        key = self.text(device, "productTypeName")
        return Function(
            key,
            self.text(device, "textItem") or key,
            self.channels(device),
        )

    def channel(
        self, channel: Record, path: frozenset[int], *, visible: bool = True
    ) -> Channel:
        path = self.descend(channel, path)
        application = self.get(channel, "prjApplication")
        app_key = self.text(application, "application", "typeNameApplication")
        settings = (
            self.settings(
                self.collection(application.members.get("prjParameters")), app_key, path
            )
            if isinstance(application, Record)
            else ()
        )
        types: Mapping[str, int] = (
            self.types(channel)
            if self.types is not None and isinstance(application, Record)
            else {}
        )
        objects = tuple(
            self.communication_object(obj, types)
            for obj in (
                self.collection(application.members.get("communicationObjects"))
                if isinstance(application, Record)
                else []
            )
        )
        app_type = (
            self.get(application, "type")
            if self.get(application, "typeInitialized")
            else self.get(self.products.get(app_key), "Application+type")
        )
        children = self.channels(channel, path) if _enum_value(app_type) & 0x20 else ()
        kind = self.text(channel, "applicationTextItem") or self.text(
            self.products.get(app_key), "Application+name"
        )
        symbols = tuple(
            (s.label, int(s.value))
            for s in _flat(settings)
            if s.kind == "symbol" and isinstance(s.raw, int)
        )
        return Channel(
            key=self.text(channel, "typeName"),
            name=self.text(channel, "name") or self.text(channel, "channelTextItem"),
            text=_channel_text(settings),
            application=app_key,
            kind=kind,
            active=bool(app_key)
            and "Inactive" not in app_key
            and "Inaktiv" not in app_key,
            symbols=symbols,
            settings=settings,
            objects=objects,
            channels=children,
            visible=visible,
        )

    def communication_object(
        self, obj: Record, types: Mapping[str, int]
    ) -> CommunicationObject:
        self.number += 1
        holder = self.get(obj, "prodObject")
        product = self.get(holder, "prodObject")
        links: list[Link] = []
        object_type = types.get(self.text(holder, "typeName"))
        if object_type is None:
            object_type = _enum_value(self.get(product, "ProdObject+objectType"))
        for association in self.collection(obj.members.get("associations")):
            action = self.get(association, "action")
            address = self.get(action, "groupAddress")
            if not isinstance(action, Record) or not isinstance(address, int):
                continue
            name = self.text(action, "name")
            internal = bool(action.members.get("internalAddress"))
            links.append(
                Link(address, name, bool(association.members.get("send")), internal)
            )
            if not internal:
                self.addresses.setdefault(address, name)
            if len(links) == 1 and object_type in (24, 25, 26, 27, 30):
                object_type = _enum_value(self.get(action, "objectType"))

        def flags(stored: bool) -> ObjectFlags:
            def flag(name: str) -> bool:
                return bool(
                    obj.members.get(name)
                    if stored and obj.members.get(name + "Initialized")
                    else self.get(product, "ProdObject+" + name)
                )

            return ObjectFlags(
                communication=flag("communication"),
                read=flag("read"),
                write=flag("isReceive"),
                transmit=flag("isSend"),
                update=flag("receive"),
                read_on_init=flag("stateRequest"),
            )

        return CommunicationObject(
            number=self.number,
            key=self.text(holder, "typeName"),
            name=self.text(product, "ProdObject+name"),
            object_type=object_type,
            flags=flags(True),
            links=tuple(links),
            default_flags=flags(False),
        )

    # --- parameters ------------------------------------------------------------------------

    def settings(
        self,
        parameters: list[Record],
        scope: str,
        path: frozenset[int],
        *,
        matrix: bool = False,
    ) -> tuple[Setting, ...]:
        result: list[Setting] = []
        for parameter in parameters:
            child_path = self.descend(parameter, path)
            holder = self.get(parameter, "parameter")
            if not isinstance(holder, Record):
                continue
            definition = self.graph.resolve(
                holder.members.get("parameter")
                or holder.members.get("Parameter+parameter")
            )
            key = self.text(parameter, "typeName")
            short = key.removeprefix(scope + "+") if scope else key
            kind = _enum_value(self.get(definition, "Parameter+type"))
            raw: int | float | str | None = _number(parameter.members.get("paramValue"))
            effective = self.effective(definition, kind, _number(raw))
            value = str(effective)
            if kind in _STRINGS:
                stored = self.get(parameter, "stringValue")
                raw = stored if isinstance(stored, str) else None
                value = (
                    raw or ""
                    if parameter.members.get("stringValueInitialized")
                    else self.text(definition, "Parameter+stringValue")
                )
            elif kind == _FLOAT:
                floating = parameter.members.get("floatValue")
                raw = float(floating) if isinstance(floating, int | float) else 0.0
                default = self.get(definition, "Parameter+floatValue")
                value = f"{raw if parameter.members.get('floatValueInitialized') else float(default or 0):g}"
            elif kind in (_ENUM, _APP_TYPE, _CHANNEL_ENUM):
                value = self.enum_text(definition, key, effective, kind)
            elif kind in _TIMERS:
                timer = self.get(holder, "timer") or definition
                range_key = self.text(timer, "Timer+range")
                range_definition = self.products.get(scope + "+" + range_key)
                factors = list(
                    self.options(self.text(range_definition, "Parameter+var"), key)
                )
                index = (effective >> 8) & 0xFF
                if index >= len(factors):
                    raise RcpError("RCP timer range has no value list entry")
                value = str(factors[index] * (effective & 0xFF))
            elif kind in (_GROUP, _TABLE):
                raw, value = None, ""
            result.append(
                Setting(
                    key=short,
                    label=self.text(definition, "Parameter+text"),
                    value=value,
                    raw=raw,
                    kind=_KINDS.get(kind, "number"),
                    visible=bool(self.get(definition, "Parameter+visible"))
                    and (matrix or bool(self.text(definition, "Parameter+text"))),
                    settings=self.settings(
                        self.collection(parameter.members.get("prjParameters")),
                        scope,
                        child_path,
                        matrix=matrix or kind == _TABLE,
                    ),
                )
            )
        return tuple(result)

    def effective(self, definition: Any, kind: int, raw: int) -> int:
        if (
            kind == _BITMAP
            and _enum_value(self.get(definition, "Parameter+<SubType>k__BackingField"))
            == 2
        ):
            return raw
        mask = _number(self.get(definition, "Parameter+mask"))
        size = _number(self.get(definition, "Parameter+size"))
        if kind == _SIGNED and size in (1, 2, 4, 8):
            bits = size * 8
            raw &= (1 << bits) - 1
            if raw & (1 << (bits - 1)):
                return raw - (1 << bits)
        value = (raw & mask) & ((1 << 64) - 1)
        if value & (1 << 63):
            value -= 1 << 64
        return value >> (_number(self.get(definition, "Parameter+shift")) & 63)

    def enum_text(self, definition: Any, key: str, effective: int, kind: int) -> str:
        options = self.options(self.text(definition, "Parameter+var"), key)
        if kind == _CHANNEL_ENUM and options:
            names: dict[int, str] = {}
            saved_names = {self.text(saved, "name") for saved in self.channel_names}
            for index, (number, name) in enumerate(options.items()):
                names[number] = (
                    self.text(self.channel_names[index], "newName")
                    if index < len(self.channel_names) and name in saved_names
                    else str(name)
                )
            return names.get(effective, next(iter(names.values())))
        return str(options.get(effective, effective))

    def options(self, variable: str, key: str) -> dict[Any, Any]:
        """The value list of the product data's variable ``variable`` as the parameter
        ``key`` sees it (its own scopes first, then the global one)."""
        if not variable:
            return {}
        parts = key.split("+")[:-1]
        for end in range(len(parts), -1, -1):
            name = "+".join([*parts[:end], variable])
            found = self.products.get(name)
            if found is not None:
                option = self.get(found, "Variable_Enum+option")
                values = self.graph.mapping(self.get(option, "hashList"))
                order = self.graph.items(self.get(option, "option"))
                return {number: values[number] for number in order if number in values}
        return {}


def _number(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _flat(settings: tuple[Setting, ...]) -> list[Setting]:
    result: list[Setting] = []
    for setting in settings:
        result.append(setting)
        result.extend(_flat(setting.settings))
    return result


def _channel_text(settings: tuple[Setting, ...]) -> str:
    for setting in _flat(settings):
        if setting.key.rsplit("+", 1)[-1] in _NAME_KEYS and setting.kind == "text":
            return setting.value
    return ""
