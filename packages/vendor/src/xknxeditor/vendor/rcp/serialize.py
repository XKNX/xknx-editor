"""A :class:`~xknxeditor.vendor.rcp.model.Panel` as plain JSON data, and back."""

from __future__ import annotations

from typing import Any

from .blob import RcpError
from .model import (
    Channel,
    CommunicationObject,
    Function,
    Link,
    ObjectFlags,
    Panel,
    Setting,
)

__all__ = ["FORMAT", "VERSION", "panel_from_dict", "panel_to_dict"]

FORMAT = "busch-jaeger-rcp"
VERSION = 1
_FLAGS = ("communication", "read", "write", "transmit", "update", "read_on_init")


def panel_to_dict(panel: Panel) -> dict[str, Any]:
    """``panel`` as JSON data: {format, version, start_page, group_addresses (raw address →
    name), functions}; a function has {key, name, channels}, a channel {key, name, text,
    application, kind, active, symbols, settings, objects, channels}, an object {number, key,
    name, object_type, size, dpt, flags, links}, a link {address, name, sending, internal}."""
    return {
        "format": FORMAT,
        "version": VERSION,
        "start_page": panel.start_page,
        "group_addresses": {str(k): v for k, v in panel.group_addresses.items()},
        "functions": [
            {
                "key": f.key,
                "name": f.name,
                "channels": [_channel(c) for c in f.channels],
            }
            for f in panel.functions
        ],
    }


def _channel(channel: Channel) -> dict[str, Any]:
    return {
        "key": channel.key,
        "name": channel.name,
        "text": channel.text,
        "application": channel.application,
        "kind": channel.kind,
        "active": channel.active,
        "symbols": [[label, number] for label, number in channel.symbols],
        "settings": [_setting(s) for s in channel.settings],
        "objects": [_object(o) for o in channel.objects],
        "channels": [_channel(c) for c in channel.channels],
    }


def _setting(setting: Setting) -> dict[str, Any]:
    data: dict[str, Any] = {
        "key": setting.key,
        "label": setting.label,
        "value": setting.value,
        "raw": setting.raw,
        "kind": setting.kind,
        "visible": setting.visible,
    }
    if setting.settings:
        data["settings"] = [_setting(s) for s in setting.settings]
    return data


def _object(obj: CommunicationObject) -> dict[str, Any]:
    return {
        "number": obj.number,
        "key": obj.key,
        "name": obj.name,
        "object_type": obj.object_type,
        "size": obj.size,
        "dpt": obj.dpt,
        "flags": {name: getattr(obj.flags, name) for name in _FLAGS},
        "links": [
            {
                "address": link.address,
                "name": link.name,
                "sending": link.sending,
                "internal": link.internal,
            }
            for link in obj.links
        ],
    }


def panel_from_dict(data: Any) -> Panel:
    """The panel of :func:`panel_to_dict`'s data; raises :class:`RcpError` for other data."""
    try:
        if data.get("format") != FORMAT or data.get("version") != VERSION:
            raise RcpError("Not a Busch-Jaeger RCP panel description")
        return Panel(
            tuple(
                Function(
                    str(f["key"]),
                    str(f["name"]),
                    tuple(_read_channel(c) for c in f["channels"]),
                )
                for f in data["functions"]
            ),
            {int(k): str(v) for k, v in data["group_addresses"].items()},
            str(data.get("start_page", "")),
        )
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, RcpError):
            raise
        raise RcpError("Damaged Busch-Jaeger RCP panel description") from exc


def _read_channel(data: dict[str, Any]) -> Channel:
    return Channel(
        key=str(data["key"]),
        name=str(data["name"]),
        text=str(data["text"]),
        application=str(data["application"]),
        kind=str(data["kind"]),
        active=bool(data["active"]),
        symbols=tuple((str(label), int(number)) for label, number in data["symbols"]),
        settings=tuple(_read_setting(s) for s in data["settings"]),
        objects=tuple(_read_object(o) for o in data["objects"]),
        channels=tuple(_read_channel(c) for c in data["channels"]),
    )


def _read_setting(data: dict[str, Any]) -> Setting:
    raw = data.get("raw")
    if raw is not None and not isinstance(raw, int | float | str):
        raise TypeError("setting value")
    return Setting(
        key=str(data["key"]),
        label=str(data["label"]),
        value=str(data["value"]),
        raw=raw,
        kind=str(data["kind"]),
        visible=bool(data["visible"]),
        settings=tuple(_read_setting(s) for s in data.get("settings", ())),
    )


def _read_object(data: dict[str, Any]) -> CommunicationObject:
    flags = data["flags"]
    return CommunicationObject(
        number=int(data["number"]),
        key=str(data["key"]),
        name=str(data["name"]),
        object_type=int(data["object_type"]),
        flags=ObjectFlags(**{name: bool(flags[name]) for name in _FLAGS}),
        links=tuple(
            Link(
                int(link["address"]),
                str(link["name"]),
                bool(link["sending"]),
                bool(link.get("internal", False)),
            )
            for link in data["links"]
        ),
    )
