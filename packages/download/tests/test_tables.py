"""Group communication table formatting, checked byte-exact against real hardware.

The expected bytes were read from a Berker BE-GT2Tx.01 (1.1.74) after genuine
programming, so these assert the formatters reproduce the device's output exactly.
"""

from __future__ import annotations

import pytest

from xknxeditor.download.errors import ImageError, TooManyEntries
from xknxeditor.download.tables import (
    UNUSED_SLOT,
    Association,
    association_slots,
    build_association_list,
    build_association_table,
    build_group_address_table,
    group_address_index,
    memory_size_code,
    object_size_name,
    size_code,
)

# Device 1.1.74 = 0x114a; its 18 group addresses (sorted ascending).
_DEVICE_74 = 0x114A
_GAS_74 = [
    0x0B00,
    0x0B02,
    0x0B03,
    0x0B2B,
    0x102C,
    0x1030,
    0x1031,
    0x1033,
    0x1035,
    0x1800,
    0x1801,
    0x1802,
    0x1803,
    0x181B,
    0x181C,
    0x181D,
    0x181E,
    0x2828,
]

# (group address index into the address table, com object number)
_ASSOC_74 = [
    Association(12, 0),
    Association(13, 1),
    Association(17, 2),
    Association(16, 3),
    Association(5, 10),
    Association(7, 11),
    Association(9, 13),
    Association(6, 21),
    Association(8, 23),
    Association(10, 30),
    Association(11, 31),
    Association(15, 32),
    Association(14, 33),
    Association(3, 106),
    Association(18, 107),
    Association(1, 112),
    Association(2, 114),
    Association(4, 122),
]


def test_group_address_table_matches_device() -> None:
    expected = bytes.fromhex(
        "13"  # count = 1 + 18
        "114a"  # device individual address 1.1.74
        "0b00 0b02 0b03 0b2b 102c 1030 1031 1033 1035"
        "1800 1801 1802 1803 181b 181c 181d 181e 2828".replace(" ", "")
    )
    assert build_group_address_table(_DEVICE_74, _GAS_74) == expected


def test_group_address_table_sorts_and_dedups() -> None:
    table = build_group_address_table(0x1101, [0x0B02, 0x0B00, 0x0B02])
    assert table == bytes.fromhex("0311010b00 0b02".replace(" ", ""))


def test_group_address_index_is_one_based() -> None:
    index = group_address_index([0x0B02, 0x0B00])
    assert index == {0x0B00: 1, 0x0B02: 2}


def test_association_table_matches_device() -> None:
    expected = bytes.fromhex(
        "12"  # count = 18
        "0c00 0d01 1102 1003 050a 070b 090d 0615 0817"
        "0a1e 0b1f 0f20 0e21 036a 126b 0170 0272 047a".replace(" ", "")
    )
    assert build_association_table(_ASSOC_74) == expected


def test_association_table_orders_by_group_object_number() -> None:
    table = build_association_table(
        [Association(5, 20), Association(3, 7), Association(9, 12)]
    )
    assert table == bytes.fromhex("030307 090c 0514".replace(" ", ""))


def test_a_bim_m112_table_writes_the_low_octet_of_a_large_object_number() -> None:
    # The table has one octet for the object: 715 is written as 203, ordered by the full
    # number (after object 12, not before it).
    associations = [Association(1, 715), Association(2, 12)]
    table = build_association_table(associations, low_object_octet=True)
    assert table == bytes.fromhex("02020c01cb")
    # Elsewhere such a number is refused.
    with pytest.raises(ImageError, match="group object number 715"):
        build_association_table(associations)


def test_group_address_table_rejects_overflow() -> None:
    with pytest.raises(TooManyEntries):
        build_group_address_table(0x1101, list(range(300)))


def test_association_slots_hold_each_objects_sending_address() -> None:
    """The unused slot of object 1 skips the receiving link on the address object 0
    sends on from its slot and takes the next one. A second sending association of
    object 2 counts as receiving."""
    slots = association_slots(
        [
            Association(1, 0),
            Association(1, 1, sending=False),
            Association(3, 1, sending=False),
            Association(2, 2),
            Association(4, 2),
        ],
        3,
    )
    assert build_association_list(slots) == bytes.fromhex(
        "05 0100 0301 0202 0101 0402".replace(" ", "")
    )
    assert [slot.sending for slot in slots] == [True, False, True, False, False]


def test_association_slots_of_objects_without_links_are_unused() -> None:
    slots = association_slots([Association(1, 1)], 3)
    assert build_association_list(slots) == bytes.fromhex(
        "03 fe00 0101 fe02".replace(" ", "")
    )
    assert slots[0] == Association(UNUSED_SLOT, 0, sending=False)


@pytest.mark.parametrize(
    ("object_size", "code"),
    [
        ("1 Bit", 0),
        ("14 Bytes", 14),
        ("5 Bytes", 15),
        ("LegacyVarData", 15),
        ("15 Bytes", 21),
        ("50 Bytes", 56),
        ("51 Bytes", 0),
    ],
)
def test_memory_size_codes(object_size: str, code: int) -> None:
    assert memory_size_code(object_size) == code


@pytest.mark.parametrize(
    ("object_size", "code"),
    [
        ("1 Bit", 0),
        ("13 Bytes", 20),
        ("5 Bytes", 15),
        ("LegacyVarData", 15),
        ("15 Bytes", 21),
        ("50 Bytes", 56),
    ],
)
def test_size_codes_of_a_group_object_descriptor(object_size: str, code: int) -> None:
    # The same codes as a BCU1/BCU2 record: the variable-length size is 15.
    assert size_code(object_size) == code


@pytest.mark.parametrize("object_size", ["", "51 Bytes", "Variable"])
def test_a_size_without_a_descriptor_code_is_an_error(object_size: str) -> None:
    with pytest.raises(ImageError, match="is not implemented"):
        size_code(object_size)


@pytest.mark.parametrize(
    ("code", "object_size"),
    [
        (0, "1 Bit"),
        (15, "5 Bytes"),
        (20, "13 Bytes"),
        (21, "15 Bytes"),
        (56, "50 Bytes"),
    ],
)
def test_object_size_name_inverts_the_descriptor_code(
    code: int, object_size: str
) -> None:
    assert object_size_name(code) == object_size


def test_object_size_name_of_a_code_without_a_size() -> None:
    assert object_size_name(57) is None
