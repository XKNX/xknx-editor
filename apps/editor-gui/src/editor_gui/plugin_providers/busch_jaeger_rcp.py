"""Read-only provider for the Busch-Jaeger/ABB SMARTtouch (RCP): the panels 6136/100C, 6136/100M
and 6136/30M with application 6136 "Switch/Value/1" version 2.2, configured with ABB's RCP tool.

The tool keeps its whole project in the device's ``SystemBDownload`` binary data
(:mod:`xknxeditor.vendor.rcp`). The panel's pages, controls and group objects are shown from
it; nothing is edited or programmed. The application itself has one group object per size
and importing the stored configuration links each to the panel's group addresses of that size.
"""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from editor_gui.plugin_params import PluginParameter, PluginSectionView
from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer
from xknxeditor.vendor.rcp import (
    PAGES,
    Channel,
    CommunicationObject,
    Panel,
    RcpError,
    Setting,
    read_panel,
)

from . import NativeConfiguration, NativeObject, PluginCapabilities

if TYPE_CHECKING:
    from editor_gui.device import Device
    from xknxeditor.download.image import GroupCommunication
    from xknxeditor.download.prepared import PreparedDownload

STORED_BLOB_NAME = "SystemBDownload"


def read_only() -> str:
    """Why the panel's configuration cannot be changed or programmed here (in the UI's
    language)."""
    from editor_gui.plugins.project.strings import S

    return S.RCP_READ_ONLY


_FLAGS = ("communication", "read", "write", "transmit", "update", "read_on_init")
_FLAG_LETTERS = "CRWTUI"
_CACHE: OrderedDict[bytes, Panel | RcpError] = OrderedDict()
_CACHE_SIZE = 4


def stored_panel(data: bytes) -> Panel:
    """The panel of the ``SystemBDownload`` data ``data``, read once per content."""
    key = hashlib.sha256(data).digest()
    result = _CACHE.get(key)
    if result is None:
        try:
            result = read_panel(data)
        except RcpError as exc:
            result = exc
        _CACHE[key] = result
        while len(_CACHE) > _CACHE_SIZE:
            _CACHE.popitem(last=False)
    else:
        _CACHE.move_to_end(key)
    if isinstance(result, RcpError):
        raise RcpError(str(result))
    return result


def _blobs(device: Device, name: str) -> list[bytes]:
    return [bytes(r.data) for r in device.binary_data if r.name == name]


def _stored(device: Device) -> bytes | None:
    blobs = _blobs(device, STORED_BLOB_NAME)
    if len(blobs) > 1:
        raise ValueError("Duplicate RCP configurations")
    return blobs[0] if blobs else None


def panel(device: Device) -> Panel:
    """The panel configuration read from ``device``'s original data."""
    stored = _stored(device)
    if stored is None:
        raise ValueError("The device holds no RCP configuration")
    return stored_panel(stored)


def roles(device: Device, value: Panel) -> tuple[NativeObject, ...]:
    """The application's group objects the panel's objects are linked through: one per
    size of the panel's linked objects (or the device already has), with the group addresses
    of all the panel's objects of that size; the first sending address of the lowest-numbered of
    them is the sending one."""
    if device.app is None:
        raise ValueError("Device has no application")
    unknown = [
        obj.number
        for obj in value.objects
        if obj.size is None and any(not link.internal for link in obj.links)
    ]
    if unknown:
        from editor_gui.plugins.project.strings import S

        raise ValueError(
            S.RCP_UNKNOWN_OBJECT_SIZE.format(objects=", ".join(map(str, unknown)))
        )
    catalog = ApplicationIndexer(device.app.program)
    by_size: dict[str, str] = {}
    for ref in sorted(
        catalog.com_object_refs.values(),
        key=lambda r: catalog.com_objects[r.ref_id].number,
    ):
        base = catalog.com_objects[ref.ref_id]
        by_size.setdefault((ref.object_size or base.object_size).value, ref.id)
    groups: dict[str, list[CommunicationObject]] = {}
    for obj in value.objects:
        if obj.size is not None and any(not link.internal for link in obj.links):
            groups.setdefault(obj.size, []).append(obj)
    missing = sorted(set(groups) - set(by_size))
    if missing:
        raise ValueError(
            "The application has no group object of size " + ", ".join(missing)
        )
    existing = {r.ref_id for r in device.com_object_instance_refs}
    result: list[NativeObject] = []
    for size, reference in by_size.items():
        linked = groups.get(size, [])
        if not linked and reference not in existing:
            continue
        links: dict[int, bool] = {}
        sender = False
        for obj in linked:
            for link in obj.links:
                if link.internal:
                    continue
                sending = link.sending and not sender
                sender = sender or sending
                links[link.address] = links.get(link.address, False) or sending
        result.append(
            NativeObject(
                f"size:{size}",
                reference,
                size,
                "",
                {name: any(getattr(o.flags, name) for o in linked) for name in _FLAGS},
                links=tuple(links.items()),
            )
        )
    return tuple(result)


def _flags_text(obj: CommunicationObject) -> str:
    return "".join(
        letter if getattr(obj.flags, name) else "-"
        for letter, name in zip(_FLAG_LETTERS, _FLAGS, strict=True)
    )


def _address_text(address: int) -> str:
    from xknx.telegram import GroupAddress

    return str(GroupAddress(address))


class BuschJaegerRcpProvider:
    id = "busch-jaeger-rcp"
    blob_name = STORED_BLOB_NAME
    parameter_prefix = "busch-jaeger-rcp:"

    def capabilities(self, device: Device) -> PluginCapabilities:
        try:
            stored = _stored(device) is not None
        except ValueError as exc:
            return PluginCapabilities(True, False, False, str(exc), str(exc))
        configured = stored
        try:
            self.read(device)
        except ValueError as exc:
            return PluginCapabilities(
                configured,
                False,
                False,
                str(exc),
                str(exc),
                stored_configuration=stored,
            )
        return PluginCapabilities(
            configured,
            True,
            False,
            read_only(),
            read_only(),
            importable_blob=STORED_BLOB_NAME,
            stored_configuration=stored,
            readable=True,
        )

    def _state(self, device: Device, value: Panel, data: bytes) -> NativeConfiguration:
        return NativeConfiguration(data, {}, roles(device, value))

    def setup(self, device: Device) -> NativeConfiguration:
        if _stored(device) is None:
            raise ValueError(read_only())
        return self.read(device)

    def read(self, device: Device) -> NativeConfiguration:
        value = panel(device)
        return self._state(device, value, _stored(device) or b"")

    def decode(self, device: Device, data: bytes) -> NativeConfiguration:
        if data != _stored(device):
            raise ValueError(read_only())
        return self.read(device)

    def edit(self, device: Device, ref_id: str, value: str) -> NativeConfiguration:
        raise ValueError(read_only())

    def export(self, device: Device) -> bytes:
        """Export the read-only view as JSON; imports use only the original stored data."""
        value = panel(device)
        return (
            json.dumps(
                {
                    "start_page": value.start_page,
                    "counts": counts(value),
                    "functions": [
                        {
                            "key": function.key,
                            "name": function.name,
                            "channels": [
                                channel_dict(channel, settings=True)
                                for channel in function.channels
                            ],
                        }
                        for function in value.functions
                    ],
                },
                ensure_ascii=False,
                indent=1,
            ).encode()
            + b"\n"
        )

    def serialize(
        self,
        device: Device,
        config: NativeConfiguration,
        objects: tuple[NativeObject, ...],
    ) -> NativeConfiguration:
        if config.data != _stored(device):
            raise ValueError(read_only())
        return config

    def sections(self, device: Device) -> list[PluginSectionView]:
        from editor_gui.widgets.dpt_value import title_case

        try:
            value = panel(device)
        except ValueError:
            return []
        sections: list[PluginSectionView] = []
        for function in value.functions:
            name = title_case(function.name)
            if function.key == PAGES:
                for page in function.channels:
                    title = f"{name}: {page.title}"
                    sections.append(
                        PluginSectionView(
                            title,
                            self._rows(page, title),
                            collapsed=not page.active,
                        )
                    )
                continue
            rows: list[PluginParameter] = []
            for channel in function.channels:
                rows.extend(self._rows(channel, name))
            sections.append(
                PluginSectionView(
                    name,
                    rows,
                    collapsed=not any(c.active for c in function.channels),
                )
            )
        return sections

    def _rows(self, channel: Channel, section: str) -> list[PluginParameter]:
        """The rows of ``channel`` and its sub-channels: its visible settings, then its
        group objects (number and name; addresses, the sending one first, flags, size)."""
        from editor_gui.widgets.dpt_value import title_case

        rows: list[PluginParameter] = []
        group = f"{channel.title} ({title_case(channel.kind)})" if channel.kind else ""

        def add(key: str, label: str, value: str) -> None:
            rows.append(
                PluginParameter(
                    ref_id=f"{self.parameter_prefix}{channel.key}/{key}",
                    name=key,
                    label=label,
                    value=value,
                    default_value=value,
                    section=section,
                    display_order=len(rows),
                    writable=False,
                    group=group,
                    group_key=channel.key,
                )
            )

        def settings(items: tuple[Setting, ...]) -> None:
            for setting in items:
                if setting.visible and setting.kind not in ("group", "table"):
                    add(setting.key, title_case(setting.label), setting.value)
                settings(setting.settings)

        settings(channel.settings)
        for obj in channel.objects:
            links = ", ".join(
                _address_text(link.address)
                for link in sorted(obj.links, key=lambda link: not link.sending)
                if not link.internal
            )
            add(
                f"object/{obj.number}",
                f"{obj.number}  {obj.name}",
                "  ".join(
                    part for part in (links, _flags_text(obj), obj.size or "") if part
                ),
            )
        for child in channel.channels:
            rows.extend(self._rows(child, section))
        return rows

    def install_view(self, device: Device) -> None:
        """The device shows the application's own group objects: nothing to install."""

    def prepare(
        self, device: Device, communication: GroupCommunication | None
    ) -> PreparedDownload:
        raise ValueError(read_only())


PROVIDER = BuschJaegerRcpProvider()


def _setting_dict(setting: Setting) -> dict[str, Any]:
    result: dict[str, Any] = {
        "key": setting.key,
        "label": setting.label,
        "value": setting.value,
        "raw": setting.raw,
        "kind": setting.kind,
        "visible": setting.visible,
    }
    if setting.settings:
        result["settings"] = [_setting_dict(s) for s in setting.settings]
    return result


def _object_dict(obj: CommunicationObject) -> dict[str, Any]:
    return {
        "number": obj.number,
        "key": obj.key,
        "name": obj.name,
        "size": obj.size,
        "dpt": obj.dpt,
        "flags": _flags_text(obj),
        "links": [
            {
                "group_address": _address_text(link.address),
                "name": link.name,
                "sending": link.sending,
                "internal": link.internal,
            }
            for link in obj.links
        ],
    }


def channel_dict(channel: Channel, settings: bool = False) -> dict[str, Any]:
    """``channel`` for an MCP client: names, kind, symbols, group objects with their links,
    the sub-channels and, with ``settings``, its settings."""
    result: dict[str, Any] = {
        "key": channel.key,
        "name": channel.name,
        "text": channel.text,
        "kind": channel.kind,
        "active": channel.active,
        "symbols": [{"label": label, "number": n} for label, n in channel.symbols],
        "objects": [_object_dict(obj) for obj in channel.objects],
        "channels": [channel_dict(child, settings) for child in channel.channels],
    }
    if settings:
        result["settings"] = [_setting_dict(s) for s in channel.settings]
    return result


def counts(value: Panel) -> dict[str, int]:
    """Pages, controls (the channels of a page), group objects and links of ``value``; the
    active controls are those on active pages."""
    pages = value.pages
    active = [page for page in pages if page.active]
    return {
        "pages": len(pages),
        "active_pages": len(active),
        "controls": sum(len(page.channels) for page in pages),
        "active_controls": sum(
            1 for page in active for control in page.channels if control.active
        ),
        "objects": len(value.objects),
        "links": value.links,
        "group_addresses": len(value.group_addresses),
    }


def compare_links(
    value: Panel, device_links: Mapping[str, set[int]]
) -> list[dict[str, Any]]:
    """Per object size, the group addresses of the panel's objects (``panel``) against those
    the device's group objects of that size are linked to (``device_links``, raw addresses by
    size): ``missing`` from the device, ``extra`` on it. Sizes linked on neither side are
    left out. Linked objects of unknown size appear in a row with ``size=None`` and their
    numbers in ``objects``."""
    wanted: dict[str, set[int]] = {}
    unknown: list[int] = []
    unknown_addresses: set[int] = set()
    for obj in value.objects:
        if obj.size is None:
            external = {link.address for link in obj.links if not link.internal}
            if external:
                unknown.append(obj.number)
                unknown_addresses.update(external)
            continue
        addresses = wanted.setdefault(obj.size, set())
        addresses.update(link.address for link in obj.links if not link.internal)
    result: list[dict[str, Any]] = []
    for size in sorted(wanted.keys() | device_links.keys()):
        panel_set = wanted.get(size, set())
        device_set = device_links.get(size, set())
        if not panel_set and not device_set:
            continue

        def texts(addresses: set[int]) -> list[str]:
            return [_address_text(a) for a in sorted(addresses)]

        result.append(
            {
                "size": size,
                "panel": len(panel_set),
                "device": len(device_set),
                "missing": texts(panel_set - device_set),
                "extra": texts(device_set - panel_set),
            }
        )
    if unknown:
        result.append(
            {
                "size": None,
                "panel": len(unknown_addresses),
                "device": 0,
                "missing": [_address_text(a) for a in sorted(unknown_addresses)],
                "extra": [],
                "objects": unknown,
            }
        )
    return result
