"""What an export does with the characters an XML file cannot hold (see
:mod:`xknxeditor.namespaces.xml_text`), such as the 0x0B an office program uses for a line break
in a cell.

They are left out of a name or a description, or become a space between two words, and the export
names the text (:class:`CleanedText`). A parameter value is what the device is loaded with, so it
is never changed: the export fails and names the value (:class:`UnwritableText`)."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from xknxeditor.namespaces.xml_text import (
    checked_xml,
    clean_xml_text,
    encode_xml,
    invalid_xml_attributes,
    invalid_xml_character,
)
from xknxeditor.proj.core.project_secrets import SECRET_ATTRIBUTES
from xknxeditor.proj.models import Device, Parameter

logger = logging.getLogger(__name__)

# Attributes with parameter values, passwords and keys: another text would mean something else.
_EXACT = SECRET_ATTRIBUTES | {"Value"}

# How much of a text its description shows, and how many texts a message names.
_SHOWN = 40
_NAMED = 5


@dataclass(frozen=True)
class CleanedText:
    """A text an export wrote without the characters XML cannot hold."""

    # The element and attribute of the file, e.g. "GroupAddress" and "Name".
    element: str
    attribute: str
    # As it was written.
    text: str

    def __str__(self) -> str:
        shown = " ".join(self.text.split())
        return shown if len(shown) <= _SHOWN else f"{shown[:_SHOWN]}…"


@dataclass(frozen=True)
class UnwritableValue:
    """A parameter value XML cannot hold."""

    device_id: int
    # The individual address, when it has one, and the name of the device.
    device: str
    ref_id: str
    value: str

    def __str__(self) -> str:
        return f'{self.device}: "{clean_xml_text(self.value)}"'


class UnwritableText(ValueError):
    """A value that must not be changed has characters XML cannot hold: nothing was exported.
    ``values`` are the parameter values concerned, none when it is another one, such as a key."""

    def __init__(self, values: list[UnwritableValue] | None = None) -> None:
        self.values = values or []
        more = len(self.values) - _NAMED
        named = "; ".join(str(value) for value in self.values[:_NAMED])
        super().__init__(
            "parameter values contain control characters a project file cannot hold, enter "
            f"them again: {named}{f' and {more} more' if more > 0 else ''}"
            if self.values
            else "a value, password or key contains control characters a project file cannot hold"
        )


def xml_bytes(root: ET.Element, cleaned: list[CleanedText]) -> bytes:
    """``root`` in UTF-8, as XML that can be read again. The texts changed for it are added to
    ``cleaned``; :class:`UnwritableText` when a value must not be changed."""
    data = encode_xml(ET.tostring(root, encoding="unicode"))
    if data is not None:
        return data
    found = list(invalid_xml_attributes(root))
    if any(name in _EXACT for _element, name in found):
        raise UnwritableText
    for element, name in found:
        value = clean_xml_text(element.attrib[name])
        element.set(name, value)
        tag = element.tag.rsplit("}", 1)[-1]
        cleaned.append(CleanedText(tag, name.rsplit("}", 1)[-1], value))
    return checked_xml(ET.tostring(root, encoding="unicode")).encode("utf-8")


def check_secrets(*documents: bytes) -> None:
    """:class:`UnwritableText` when one of the ``documents``, whose secrets were just decrypted
    into them, has characters XML cannot hold: the other texts are clean by then."""
    for document in documents:
        if encode_xml(document.decode("utf-8")) is None:
            raise UnwritableText


def log_cleaned(cleaned: list[CleanedText]) -> None:
    """Name the texts an export changed in the log. Telling the user is up to the caller."""
    if cleaned:
        logger.info(
            "control characters were left out of the exported texts: %s",
            "; ".join(f'{t.element} {t.attribute} "{t}"' for t in cleaned),
        )


def unwritable_values(session: Session) -> list[UnwritableValue]:
    """The parameter values of the project XML cannot hold."""
    found = [
        (device_id, ref_id, value)
        for device_id, ref_id, value in session.execute(
            select(Parameter.device_id, Parameter.ref_id, Parameter.value).order_by(
                Parameter.device_id, Parameter.id
            )
        )
        if value and invalid_xml_character(value) is not None
    ]
    names: dict[int, str] = {}
    for device_id in {device_id for device_id, _ref_id, _value in found}:
        device = session.get(Device, device_id)
        if device is not None:
            names[device_id] = device_label(device)
    return [
        UnwritableValue(device_id, names.get(device_id, ""), ref_id, value)
        for device_id, ref_id, value in found
    ]


def device_label(device: Device) -> str:
    """The individual address of the device, when it has one, and its name."""
    address = ""
    if device.segment is not None and device.address is not None:
        line = device.segment.line
        address = f"{line.area.address}.{line.address}.{device.address}"
    name = clean_xml_text(device.name or device.product_name or "")
    return f"{address} {name}".strip()
