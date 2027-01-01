"""Slots without a lamp, for which the gateway gives the type 255, in the saved data."""

from __future__ import annotations

from xml.etree import ElementTree as ET

import pytest

from xknxeditor.dali.backup_copy import for_another_gateway
from xknxeditor.dali.configuration import compile_configuration
from xknxeditor.dali.model import GROUP_SINGLE, DaliBusState, EcgAssignment, EcgState
from xknxeditor.dali.project_persistence import (
    build_backup_store_xml,
    merge_commissioning_blob,
)

_EMPTY = EcgState(5, False, 255, 0, 255, 255, 0xFFFFFF)
_LAMP = EcgState(5, True, 6, 1, GROUP_SINGLE, 9, 0x123456, 85)


def _merged(
    existing: bytes | None, ecg: EcgState, *assignments: EcgAssignment
) -> bytes:
    return merge_commissioning_blob(
        existing=existing,
        state=DaliBusState(channel=0, ecgs=[ecg]),
        assignments=list(assignments),
        scenes=[],
        individual_address="1.1.5",
    )


def _slot(data: bytes) -> dict[str, str]:
    slot = ET.fromstring(data.decode("utf-16-le")).find("devecgs/DevECG[@index='5']")
    assert slot is not None
    return slot.attrib


def _changed(data: bytes, **attributes: str) -> bytes:
    """``data`` as an earlier version saved it."""
    root = ET.fromstring(data.decode("utf-16-le"))
    slot = root.find("devecgs/DevECG[@index='5']")
    assert slot is not None
    slot.attrib.update({k.replace("_", "-"): v for k, v in attributes.items()})
    return ET.tostring(root, encoding="unicode").encode("utf-16-le")


def _copied_with_lamps(data: bytes) -> bool:
    return for_another_gateway(data, individual_address="1.1.9", project="")[1]


def test_new_data_has_an_empty_slot_as_the_manufacturer_saves_it() -> None:
    blank = build_backup_store_xml(
        state=DaliBusState(channel=0), individual_address="1.1.5"
    )
    saved = _merged(None, _EMPTY)
    assert _slot(saved) == _slot(blank)
    assert _slot(saved)["type"] == "-1"
    assert not _copied_with_lamps(saved)


@pytest.mark.parametrize("earlier", [False, True])
def test_a_lamp_found_later_is_taken(earlier: bool) -> None:
    saved = _merged(None, _EMPTY)
    if earlier:
        saved = _changed(saved, type="255")
        assert not _copied_with_lamps(saved)
    found = _merged(saved, _LAMP)
    assert _slot(found) == _slot(_merged(None, _LAMP))
    assert _slot(found)["long-address"] == "123456"
    assert EcgAssignment(5, 9, GROUP_SINGLE) in compile_configuration(found).assignments
    assert _copied_with_lamps(found)


@pytest.mark.parametrize("long_address", ["FFFFFF", "000000"])
def test_a_lamp_an_earlier_version_took_only_in_part_is_completed(
    long_address: str,
) -> None:
    """It gave the slot the number and the group of the lamp, but not its type and address."""
    complete = _merged(None, _LAMP, EcgAssignment(5, 9, 3))
    saved = _changed(
        complete, type="255", subtype="0", long_address=long_address, min_value="0"
    )
    # Nothing is lost when the lamp is not there right now.
    assert _slot(_merged(saved, _EMPTY)) == _slot(saved)
    # The saved group stays.
    assert _slot(_merged(saved, _LAMP)) == _slot(complete)


def test_a_lamp_of_several_device_types_is_no_empty_slot() -> None:
    """Such a lamp has the type 255 too."""
    lamp = EcgState(5, True, 255, 0, 3, 9, 0x123456)
    saved = _merged(None, lamp)
    assert (_slot(saved)["type"], _slot(saved)["groupindex"]) == ("255", "3")
    assert _copied_with_lamps(saved)
    assert _slot(_merged(saved, _LAMP)) == _slot(saved)
