"""The differences a programming test finds (:mod:`.preflight_names`) in words, one row each: for
the result window and its exported text. Without ImGui."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xknxeditor.app.device import flag_letter, object_size_text, priority_text
from xknxeditor.app.messages import S as SHARED
from xknxeditor.app.parameter_search import value_display
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.time_format import time_pattern
from xknxeditor.download.preflight import PropertyDiff, SegmentDiff
from xknxeditor.download.tables import memory_object_size_name
from xknxeditor.prod.parser_v2.ui.parameter import (
    CheckBoxWidget,
    RawDataWidget,
    TimeWidget,
)
from xknxeditor.recover.tables_decode import decode_flag_byte

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.preflight_names import (
        Differences,
        LinkDifference,
        ObjectDifference,
        SettingDifference,
        TestedProject,
    )
    from xknxeditor.prod.parser_v2.ui import UiParameter


@dataclass(frozen=True, slots=True)
class DifferenceRow:
    """A difference in words: what differs, and its value in the device and in the project."""

    name: str
    device: str
    project: str
    # Why the device's value may not be this setting's.
    note: str = ""
    # Octets that belong to nothing known.
    unassigned: bool = False


def location_text(location: SegmentDiff | PropertyDiff, offset: int = 0) -> str:
    """A location of the report, from its octet ``offset`` on: its address, marked when in the
    user memory or in a coupler's filter table, or its property."""
    if isinstance(location, PropertyDiff):
        label = S.PREFLIGHT_PROP_LABEL.format(
            object=location.object_label, property=location.property_id
        )
        return f"{label} + {offset}" if offset else label
    if location.filter_table:
        label = S.PREFLIGHT_FILTER_TABLE_LABEL
    elif location.user_memory:
        label = S.PREFLIGHT_USER_MEM_LABEL
    else:
        label = S.PREFLIGHT_MEM_LABEL
    return label.format(address=f"{location.address + offset:#06x}")


def setting_value_text(parameter: UiParameter, value: str) -> str:
    """``value`` as the parameter view shows it for ``parameter``, with its unit."""
    widget = parameter.widget
    if isinstance(widget, TimeWidget) and value:
        # The count with its unit; a time in the hint's format alone can be taken for another.
        text = f"{value} {SHARED.time_unit(widget.unit.value)}"
        pattern = time_pattern(widget.hint.value if widget.hint is not None else None)
        shown = value_display(parameter, value)
        return f"{text} ({shown} {pattern})" if pattern else text
    if isinstance(widget, RawDataWidget):
        try:
            text = base64.b64decode(value, validate=True).hex(" ")
        except (binascii.Error, ValueError):
            text = value
    elif isinstance(widget, CheckBoxWidget):
        text = S.PREFLIGHT_OFF if value == "0" else S.PREFLIGHT_ON
    else:
        text = value_display(parameter, value)
    if not text:
        return '""'
    return f"{text} {parameter.suffix}" if parameter.suffix else text


def setting_values(difference: SettingDifference) -> tuple[str, str]:
    """The device's and the project's value, with the bits where the values do not tell the
    difference."""
    parameter = difference.parameter
    project = setting_value_text(parameter, difference.project_value)
    if not difference.device_bits:
        return S.PREFLIGHT_NOT_READ, project
    device_bits, planned_bits = (
        f"0x{bits}" for bits in (difference.device_bits, difference.planned_bits)
    )
    if difference.partly:
        return S.PREFLIGHT_PARTLY.format(bytes=device_bits), project
    if difference.device_value is None:
        return S.PREFLIGHT_NO_VALUE.format(bytes=device_bits), project
    device = setting_value_text(parameter, difference.device_value)
    if device == project:
        return f"{device} ({device_bits})", f"{project} ({planned_bits})"
    return device, project


def object_text(number: int, name: str) -> str:
    """A group object by number and name."""
    if not name:
        return S.PREFLIGHT_OBJECT_NUMBER.format(number=number)
    return S.PREFLIGHT_OBJECT.format(number=number, name=name)


def flags_text(record: tuple[int, int], *, read_on_init: bool) -> str:
    """The flags, the priority and the size of a group object table's record."""
    priority, *flags = decode_flag_byte(record[0])
    names = ["communication", "read", "write", "transmit", "update"]
    if read_on_init:
        names.append("read_on_init")
    letters = " ".join(
        flag_letter(name) if on else "-" for name, on in zip(names, flags, strict=False)
    )
    # One code stands for two sizes: that one is given as it is.
    size = memory_object_size_name(record[1])
    length = f"0x{record[1]:02x}" if size is None else object_size_text(size)
    return ", ".join((letters, priority_text(priority), length))


def difference_rows(
    differences: Differences, project: TestedProject
) -> Iterator[DifferenceRow]:
    """Every difference in words: the settings, the links, the group objects, then the octets
    that belong to none of them."""
    for setting in differences.settings:
        yield _setting_row(setting)
    for link in differences.links:
        yield _link_row(link, project)
    for item in differences.objects:
        yield _object_row(item)
    for octets in differences.unassigned:
        yield DifferenceRow(
            S.PREFLIGHT_UNASSIGNED.format(
                location=location_text(octets.location, octets.offset)
            ),
            octets.current.hex(" ") or S.PREFLIGHT_NOT_READ,
            octets.planned.hex(" "),
            unassigned=True,
        )


def _setting_row(difference: SettingDifference) -> DifferenceRow:
    name = " > ".join((*difference.path, difference.parameter.label))
    if not difference.shown:
        name = S.PREFLIGHT_HIDDEN_SETTING.format(name=name)
    device, project = setting_values(difference)
    return DifferenceRow(
        name,
        device,
        project,
        S.PREFLIGHT_SHARED_TOOLTIP if difference.shared else "",
    )


def _link_row(link: LinkDifference, project: TestedProject) -> DifferenceRow:
    address = project.address(link.group_address)
    if name := project.address_names.get(link.group_address):
        address += f" {name}"
    if link.number is None:
        label = S.PREFLIGHT_ADDRESS.format(address=address)
    else:
        label = f"{object_text(link.number, link.name)}  ·  {address}"
    if link.in_project is None:
        return DifferenceRow(label, S.PREFLIGHT_ONLY_DEVICE, "-")
    if link.in_device is None:
        return DifferenceRow(label, "-", S.PREFLIGHT_ONLY_PROJECT)
    device, planned = (
        S.PREFLIGHT_LINK_SENDING if sending else S.PREFLIGHT_LINK_RECEIVING
        for sending in (link.in_device, link.in_project)
    )
    return DifferenceRow(label, device, planned)


def _object_row(difference: ObjectDifference) -> DifferenceRow:
    device, project = (
        flags_text(record, read_on_init=difference.read_on_init)
        for record in (difference.device, difference.project)
    )
    return DifferenceRow(
        S.PREFLIGHT_OBJECT_FLAGS.format(
            object=object_text(difference.number, difference.name)
        ),
        device,
        project,
    )
