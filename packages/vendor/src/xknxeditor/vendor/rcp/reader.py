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

from collections.abc import Iterator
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

# The tool's project is far larger than a PowerTool blob: the product data alone has some
# hundred thousand objects.
_LIMITS = Limits(size=MAX_PROJECT_SIZE, records=4_000_000, cells=16_000_000)

_ROOT = "BJE.rcp.RCPData.InnerProject"
_PRODUCTS = "BJE.RCP.ProductDatabase."
_NAME_KEYS = ("Par_ButtonText", "Par_CtrlButtonName", "Par_ButtonName")
_START_PAGE = "Par_StartPageUse"

# Parameter types of the product data.
_GROUP, _ENUM, _UNSIGNED, _STRING, _TIMER, _TABLE, _FLOAT, _BITMAP, _FLAGS = (
    7,
    8,
    10,
    11,
    14,
    15,
    18,
    20,
    23,
)
_KINDS = {
    _GROUP: "group",
    _ENUM: "choice",
    _FLAGS: "choice",
    _STRING: "text",
    _TIMER: "time",
    _TABLE: "table",
    _FLOAT: "number",
    _BITMAP: "symbol",
    _UNSIGNED: "number",
}


def read_panel(data: bytes) -> Panel:
    """The panel configuration in ``data``: the ``SystemBDownload`` binary data of the
    device, or the project stream itself. Raises :class:`RcpError` for anything else."""
    stream = project_stream(data) if data[:4] == b"RCPX" else data
    try:
        document = read_document(_trimmed(stream), _LIMITS)
    except (ValueError, UnicodeDecodeError) as exc:
        raise RcpError(f"RCP project is damaged: {exc}") from exc
    return read_project(document)


def _trimmed(stream: bytes) -> bytes:
    """The stream without the zeros the tool leaves after it in its fixed-size buffer."""
    return stream.rstrip(b"\x00") or stream


def read_project(document: Document) -> Panel:
    """The panel configuration of the RCP tool's object graph ``document`` (as
    :func:`~xknxeditor.vendor.powertool.nrbf.read_document` reads it)."""
    try:
        return _Reader(_Graph(document)).panel()
    except (KeyError, TypeError) as exc:
        raise RcpError(f"RCP project is damaged: {exc}") from exc


class _Graph:
    """Navigation over a read stream: references followed, lists and hash tables as items."""

    def __init__(self, document: Document) -> None:
        self.document = document

    @property
    def root(self) -> Any:
        return self.resolve(self.document.root)

    def resolve(self, value: Any) -> Any:
        while isinstance(value, Reference):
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
        if isinstance(value, Record):
            items_key = _member_named(value, "_items")
            if items_key is None:
                return []
            size_key = _member_named(value, "_size")
            size = value.members.get(size_key) if size_key else None
            items = self.items(value.members[items_key])
            return items[:size] if isinstance(size, int) else items
        if isinstance(value, list):
            return [self.resolve(item) for item in cast(list[Any], value)]
        if isinstance(value, bytes):
            return list(value)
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
    def __init__(self, graph: _Graph) -> None:
        self.graph = graph
        self.products: dict[str, Record] = {
            obj.type_name.removeprefix(_PRODUCTS): obj
            for obj in graph.instances(_PRODUCTS)
        }
        self.number = 0
        self.addresses: dict[int, str] = {}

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
            tuple(
                self.channel(channel)
                for channel in self.collection(device.members.get("prjChannels"))
            ),
        )

    def channel(self, channel: Record) -> Channel:
        application = self.get(channel, "prjApplication")
        app_key = self.text(application, "application", "typeNameApplication")
        settings = (
            self.settings(
                self.collection(application.members.get("prjParameters")), app_key
            )
            if isinstance(application, Record)
            else ()
        )
        objects = tuple(
            self.communication_object(obj)
            for obj in (
                self.collection(application.members.get("communicationObjects"))
                if isinstance(application, Record)
                else []
            )
        )
        children = tuple(
            self.channel(child)
            for child in self.collection(channel.members.get("prjChannels"))
        )
        kind = self.text(channel, "applicationTextItem") or self.text(
            self.products.get(app_key), "Application+name"
        )
        symbols = tuple(
            (s.label, s.raw)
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
        )

    def communication_object(self, obj: Record) -> CommunicationObject:
        self.number += 1
        holder = self.get(obj, "prodObject")
        product = self.get(holder, "prodObject")
        links: list[Link] = []
        object_type = 0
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
            if not object_type:
                object_type = _number(action.members.get("objectType"))
        if not object_type:
            object_type = _enum_value(self.get(product, "ProdObject+objectType"))
        return CommunicationObject(
            number=self.number,
            key=self.text(holder, "typeName"),
            name=self.text(product, "ProdObject+name"),
            object_type=object_type,
            flags=ObjectFlags(
                communication=bool(obj.members.get("communication")),
                read=bool(obj.members.get("read")),
                write=bool(obj.members.get("isReceive")),
                transmit=bool(obj.members.get("isSend")),
                update=bool(obj.members.get("receive")),
                read_on_init=bool(obj.members.get("stateRequest")),
            ),
            links=tuple(links),
        )

    # --- parameters ------------------------------------------------------------------------

    def settings(self, parameters: list[Record], scope: str) -> tuple[Setting, ...]:
        result: list[Setting] = []
        for parameter in parameters:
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
            value = str(raw)
            if kind == _STRING:
                raw = self.text(parameter, "stringValue")
                value = raw
            elif kind == _FLOAT:
                floating = parameter.members.get("floatValue")
                raw = float(floating) if isinstance(floating, int | float) else 0.0
                value = f"{raw:g}"
            elif kind in (_ENUM, _FLAGS):
                value = self.enum_text(definition, key, _number(raw))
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
                    and bool(self.text(definition, "Parameter+text")),
                    settings=self.settings(
                        self.collection(parameter.members.get("prjParameters")), scope
                    ),
                )
            )
        return tuple(result)

    def enum_text(self, definition: Any, key: str, raw: int) -> str:
        options = self.options(self.text(definition, "Parameter+var"), key)
        if raw in options:
            return str(options[raw])
        # A value kept in some bits of a byte: the options name it unshifted.
        mask = _number(self.get(definition, "Parameter+mask"))
        if mask:
            shift = (mask & -mask).bit_length() - 1
            shifted = (raw & mask) >> shift
            if shifted in options:
                return str(options[shifted])
        return str(raw)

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
                option = self.get(found, "Variable_Enum+option", "hashList")
                return self.graph.mapping(option)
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
        if setting.key.rsplit("+", 1)[-1] in _NAME_KEYS and isinstance(
            setting.raw, str
        ):
            return setting.raw
    return ""
