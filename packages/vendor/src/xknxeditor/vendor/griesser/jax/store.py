"""The container of a device's binary data ``device_config_data`` (and of the other stores of the
configuration app): an XML list of items, each an identifier, a change counter and the base64
of the item's own data, usually an XML document of one entity.

``serialize_store`` writes the container the way the app does: an XML declaration without an
encoding, CRLF line ends, two spaces of indentation and no line end after the root element.
"""

from __future__ import annotations

import base64
import binascii
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass

# The binary data of the configuration and its undo marker.
CONFIG_STORE = "device_config_data"
CHANGE_STORE = "changeData"

_ROOT = "EtsDataStoreItemContainer"
_ITEM = "EtsDataStoreItem"
_NAMESPACES = (
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
    'xmlns:xsd="http://www.w3.org/2001/XMLSchema"'
)
_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
_CRLF = "\r\n"


@dataclass(frozen=True, slots=True)
class StoreItem:
    """One item: ``data`` is ``None`` when the item has none, ``b""`` when it is empty."""

    identifier: str | None
    change_identifier: int
    data: bytes | None

    @property
    def compressed(self) -> bool:
        """Whether the data is a zstd frame."""
        return self.data is not None and self.data.startswith(_ZSTD_MAGIC)

    def text(self) -> str:
        """The item's data as text (an XML document). Refuses zstd-compressed data, which
        another app writes and which is not read here."""
        if self.compressed:
            raise ValueError(
                f"Item {self.identifier} is compressed (zstd), which is not supported"
            )
        try:
            return (self.data or b"").decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError(f"Item {self.identifier} is not UTF-8 text") from error


@dataclass(frozen=True, slots=True)
class Store:
    items: tuple[StoreItem, ...] = ()

    def get(self, identifier: str) -> StoreItem | None:
        """The first item of ``identifier``, as the app looks it up."""
        return next((i for i in self.items if i.identifier == identifier), None)


def parse_store(data: bytes) -> Store:
    """Read a container; raises ``ValueError`` for anything else."""
    try:
        root = ET.fromstring(data)
    # LookupError: an encoding in the XML declaration that Python does not know.
    except (ET.ParseError, LookupError) as error:
        raise ValueError(f"Not a configuration store: {error}") from error
    if root.tag != _ROOT:
        raise ValueError(f"Not a configuration store: root element {root.tag}")
    items = root.find("Items")
    if items is None:
        return Store()
    return Store(tuple(_item(e) for e in items.findall(_ITEM)))


def _item(element: ET.Element) -> StoreItem:
    identifier = element.find("Identifier")
    change = (element.findtext("ChangeIdentifier") or "0").strip()
    data = element.find("Data")
    try:
        counter = int(change)
        decoded = (
            None
            if data is None
            else base64.b64decode("".join((data.text or "").split()), validate=True)
        )
    except (ValueError, binascii.Error) as error:
        raise ValueError(f"Unreadable store item: {error}") from error
    if not 0 <= counter <= 255:
        raise ValueError(f"Change identifier out of range: {counter}")
    return StoreItem(
        identifier=None if identifier is None else identifier.text or "",
        change_identifier=counter,
        data=decoded,
    )


def serialize_store(store: Store) -> bytes:
    lines = ['<?xml version="1.0"?>', f"<{_ROOT} {_NAMESPACES}>"]
    if store.items:
        lines.append("  <Items>")
        for item in store.items:
            lines.extend(_item_lines(item))
        lines.append("  </Items>")
    else:
        lines.append("  <Items />")
    lines.append(f"</{_ROOT}>")
    return _CRLF.join(lines).encode()


def _item_lines(item: StoreItem) -> Iterable[str]:
    yield f"    <{_ITEM}>"
    if item.identifier is not None:
        yield f"      {_element('Identifier', _escape(item.identifier))}"
    yield f"      <ChangeIdentifier>{item.change_identifier}</ChangeIdentifier>"
    if item.data is not None:
        yield f"      {_element('Data', base64.b64encode(item.data).decode())}"
    yield f"    </{_ITEM}>"


def _element(tag: str, text: str) -> str:
    return f"<{tag}>{text}</{tag}>" if text else f"<{tag} />"


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
