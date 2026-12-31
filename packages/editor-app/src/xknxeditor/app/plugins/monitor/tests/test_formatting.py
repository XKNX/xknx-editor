"""Tests for the monitor's column texts: Info values, DPT names, names and building structure."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest
from xknx.dpt import DPTArray, DPTBinary

from xknxeditor.app.dpt_formats import TypeNames
from xknxeditor.app.float_format import parse_float
from xknxeditor.app.plugins.monitor.formatting import (
    COLUMN_INDEX,
    BitFormat,
    DptFormat,
    EnumFormat,
    GroupAddressEntry,
    NumberFormat,
    ProjectIndex,
    build_index,
    decoded_value_text,
    dpt_numbers,
    dpt_text,
    format_cells,
    format_number,
    master_formats,
    medium_info_text,
    raw_value_text,
    record_cells,
)
from xknxeditor.app.plugins.monitor.records import Mode, MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.tests.formatting_support import _Device, _Ga, _index
from xknxeditor.app.plugins.project.service_mixins.linked_objects import ValueType
from xknxeditor.proj.core.addressing import GroupAddressStyle


def test_raw_value_text() -> None:
    assert raw_value_text(DPTBinary(1)) == "$01"
    assert raw_value_text(DPTBinary(0x3F)) == "$3F"
    assert raw_value_text(DPTArray((0xFF,))) == "$FF"
    assert raw_value_text(DPTArray((0x42, 0x0F, 0x79, 0x32))) == "42 0F 79 32"


def test_decoded_values_with_unit_and_locale() -> None:
    assert decoded_value_text(DPTBinary(1), "DPST-1-1") == "On"
    assert decoded_value_text(DPTBinary(0), "DPST-1-1") == "Off"
    assert decoded_value_text(DPTArray((0xFF,)), "DPST-5-1") == "100,0%"
    assert decoded_value_text(DPTArray((0x80,)), "DPST-5-1", decimal=".") == "50.2%"
    assert (
        decoded_value_text(DPTArray((0x42, 0x0F, 0x79, 0x32)), "DPST-14-27")
        == "35,868 V"
    )
    assert decoded_value_text(DPTArray((0x0C, 0x1A)), "DPST-9-1") == "21,00 °C"
    assert decoded_value_text(DPTArray((0x01, 0x00)), "DPST-7-1") == "256 pulses"
    assert decoded_value_text(DPTArray((0x01,)), None) == ""


def test_master_data_formats_win() -> None:
    formats = {
        "DPST-1-8": BitFormat("Up", "Down"),
        "DPST-20-102": EnumFormat({1: "Comfort"}),
        "DPST-5-3": NumberFormat("°", 1.4117647),
    }
    assert decoded_value_text(DPTBinary(1), "DPST-1-8", formats) == "Down"
    assert decoded_value_text(DPTArray((1,)), "DPST-20-102", formats) == "Comfort"
    assert decoded_value_text(DPTArray((255,)), "DPST-5-3", formats) == "360,0 °"


def test_dpt_text() -> None:
    assert dpt_text("DPST-1-1") == "1.001 Switch"
    assert dpt_text("DPST-14-27") == "14.027 Electric Potential"
    assert dpt_text("DPT-9").startswith("9.xxx")
    assert dpt_text(None) == ""


@dataclass
class _Bit:
    cleared: str
    set: str


class FakeFormatBit(_Bit):
    pass


@dataclass
class _Format:
    choice: list[Any]


@dataclass
class _Subtype:
    id: str
    format: _Format


@dataclass
class _Subtypes:
    datapoint_subtype: list[_Subtype]


@dataclass
class _Type:
    datapoint_subtypes: _Subtypes


@dataclass
class _Types:
    datapoint_type: list[_Type]


@dataclass
class _Raw:
    datapoint_types: _Types


@dataclass
class _Master:
    raw: _Raw


def test_master_formats_reads_bit_formats() -> None:
    master = _Master(
        _Raw(
            _Types(
                [
                    _Type(
                        _Subtypes(
                            [
                                _Subtype(
                                    "DPST-1-1", _Format([FakeFormatBit("Aus", "Ein")])
                                )
                            ]
                        )
                    )
                ]
            )
        )
    )
    assert master_formats(master) == {"DPST-1-1": BitFormat("Aus", "Ein")}
    assert master_formats(None) == {}


def test_cells_of_a_group_telegram() -> None:
    record = MonitorRecord(
        kind=RecordKind.TELEGRAM, ticks=0, raw=bytes.fromhex("2900BCE0102F1820010081")
    )
    record.number = 2
    cells = format_cells(record, _index())
    col = COLUMN_INDEX
    assert cells[col["number"]] == "2"
    assert cells[col["service"]] == "from bus"
    assert cells[col["prio"]] == "Low"
    assert cells[col["source_address"]] == "1.0.47"
    assert cells[col["source_name"]] == "RaumController"
    assert cells[col["destination_address"]] == "3/0/32"
    assert cells[col["destination_name"]] == "PM 1, Output 1"
    assert cells[col["building_part"]] == "Living room"
    assert cells[col["building_function"]] == "Ceiling light"
    assert cells[col["hop_count"]] == "6"
    assert cells[col["type"]] == "GroupValueWrite"
    assert cells[col["dpt"]] == "1.001 Switch"
    assert cells[col["info"]] == "On"
    assert cells[col["raw_value"]] == "$01"
    assert cells[col["message_code"]] == "L_Data.ind"
    assert cells[col["frame_format"]] == "Standard"


def test_building_function_precedes_building_part() -> None:
    assert COLUMN_INDEX["building_function"] < COLUMN_INDEX["building_part"]
    record = MonitorRecord(
        kind=RecordKind.TELEGRAM, ticks=0, raw=bytes.fromhex("2900BCE0102F1820010081")
    )
    cells = format_cells(record, _index())
    assert cells[COLUMN_INDEX["building_function"]] == "Ceiling light"
    assert cells[COLUMN_INDEX["building_part"]] == "Living room"
    sent = MonitorRecord(
        kind=RecordKind.TELEGRAM, ticks=0, raw=bytes.fromhex("1100B0600000102F010300")
    )
    cells = format_cells(sent, _index())
    assert cells[COLUMN_INDEX["building_function"]] == ""
    assert cells[COLUMN_INDEX["building_part"]] == "Living room"


def test_cells_of_an_individual_telegram_and_events() -> None:
    index = _index()
    sent = MonitorRecord(
        kind=RecordKind.TELEGRAM, ticks=0, raw=bytes.fromhex("1100B0600000102F010300")
    )
    cells = format_cells(sent, index)
    assert cells[COLUMN_INDEX["service"]] == "to bus"
    assert cells[COLUMN_INDEX["prio"]] == "System"
    assert cells[COLUMN_INDEX["destination_name"]] == "RaumController"
    assert cells[COLUMN_INDEX["building_part"]] == "Living room"
    start = MonitorRecord(
        kind=RecordKind.START,
        ticks=0,
        connection_name="IP Tunneling",
        mode=Mode.LINK_LAYER,
        host="HOST",
    )
    assert format_cells(start, index)[COLUMN_INDEX["info"]] == (
        "Recording was started, Host=HOST, Connection=IP Tunneling, Mode=LinkLayer"
    )
    stop = MonitorRecord(kind=RecordKind.STOP, ticks=0)
    assert format_cells(stop, index)[COLUMN_INDEX["info"]] == "Recording was stopped"


def test_cells_are_cached_per_key() -> None:
    record = MonitorRecord(
        kind=RecordKind.TELEGRAM, ticks=0, raw=bytes.fromhex("2900BCE0102F1820010081")
    )
    index = _index()
    first = record_cells(record, index, "a")
    assert record_cells(record, index, "a") is first
    assert "pm 1" in record.haystack
    assert record_cells(record, ProjectIndex(), "b") is not first


def test_optional_columns() -> None:
    index = build_index(
        revision=1,
        group_addresses=[
            _Ga(7, "3/0/32", "PM 1, Output 1", "DPST-1-1", 0x1820, "Hallway lights")
        ],
        devices=[_Device(3, "1.0.47", "RaumController", "Flush-mounted")],
        spaces=[],
    )
    record = MonitorRecord(
        kind=RecordKind.TELEGRAM,
        ticks=0,
        raw=bytes.fromhex("2900BCE0102F1820010081"),
        connection_name="IP Tunneling (192.168.1.10:3671 Udp)",
    )
    cells = format_cells(record, index)
    col = COLUMN_INDEX
    assert cells[col["interface"]] == "IP Tunneling (192.168.1.10:3671 Udp)"
    assert cells[col["source_description"]] == "Flush-mounted"
    assert cells[col["destination_description"]] == "Hallway lights"
    assert cells[col["medium_info"]] == ""
    assert medium_info_text(bytes.fromhex("2904010200AB")) == "00 AB"


@dataclass
class _UnloadedDevice:
    node_id: int
    individual_address: str
    display_name: str


def test_device_without_description() -> None:
    index = build_index(
        revision=1,
        group_addresses=[],
        devices=[_UnloadedDevice(3, "1.0.47", "RaumController")],
        spaces=[],
    )
    assert index.devices[0x102F].name == "RaumController"
    assert index.devices[0x102F].description == ""


def _shown(main: int, sub: int, octets: tuple[int, ...], fmt: NumberFormat) -> str:
    formats: dict[str, DptFormat] = {f"DPST-{main}-{sub}": fmt}
    return decoded_value_text(DPTArray(octets), f"DPST-{main}-{sub}", formats)


def test_a_scaled_value_with_a_sign() -> None:
    percent = NumberFormat("%", 0.01, signed=True)
    # As exact as it is sent, and as without the master data.
    for octets, text in (
        ((0xFF, 0x9C), "-1,00%"),
        ((0x04, 0xD2), "12,34%"),
        ((0x80, 0x00), "-327,68%"),
        ((0x7F, 0xFF), "327,67%"),
    ):
        assert _shown(8, 10, octets, percent) == text
    delta = NumberFormat("ms", 10.0, signed=True)
    assert _shown(8, 3, (0xFF, 0xFF), delta) == "-10,0 ms"
    # Without a sign the same octets are a large number.
    assert _shown(7, 3, (0xFF, 0xFF), NumberFormat("ms", 10.0)) == "655350,0 ms"


def test_a_value_rounded_to_zero_has_no_sign() -> None:
    assert format_number(-0.001, 2, ",") == "0,00"
    assert format_number(-0.006, 2, ",") == "-0,01"
    assert format_number(-0.0, None, ",") == "0"
    assert format_number(float("nan"), 2, ",") == "nan"


@pytest.mark.parametrize("decimal", [",", "."])
@pytest.mark.parametrize("value", [0.0, 0.5, -273.0, 21.75, 670760.96, -670760.96])
def test_a_shown_number_can_be_entered_again(value: float, decimal: str) -> None:
    group = "." if decimal == "," else ","
    text = format_number(value, 2, decimal)
    entered = parse_float(text, decimal=decimal, group=group)
    assert entered is not None
    assert float(entered) == value


@pytest.mark.parametrize(
    ("token", "numbers"),
    [
        ("DPST-5-1", (5, 1)),
        ("DPT-5", (5, None)),
        ("5.001", (5, 1)),
        ("5", (5, None)),
        ("", None),
        (None, None),
        ("DPST-5", None),
        ("DPT-x", None),
        ("strange", None),
    ],
)
def test_dpt_numbers(token: str | None, numbers: tuple[int, int | None] | None) -> None:
    assert dpt_numbers(token) == numbers
    # A type that cannot be read has no text and no value, only the raw one.
    if numbers is None:
        assert dpt_text(token) == ""
        assert decoded_value_text(DPTArray((1,)), token) == ""


@pytest.mark.parametrize(
    ("payload", "token", "text"),
    [
        # Whole numbers with a sign and the limits of their type.
        (DPTArray((0x80,)), "DPST-6-10", "-128 counter pulses"),
        (DPTArray((0x80, 0, 0, 0)), "DPST-13-1", "-2147483648 counter pulses"),
        (DPTArray((0xFF, 0xFF, 0xFF, 0xFF)), "DPST-12-1", "4294967295 counter pulses"),
        (DPTArray((0x0C, 0x1A)), "DPST-9-1", "21,00 °C"),
        (DPTArray((0x8A, 0x24)), "DPST-9-1", "-30,00 °C"),
        (DPTArray(tuple(b"KNX is OK" + bytes(5))), "DPST-16-0", "KNX is OK"),
        # Another type of one bit.
        (DPTBinary(1), "DPST-1-8", "Down"),
        # A payload of another size is not decoded.
        (DPTArray((1, 2, 3)), "DPST-9-1", ""),
        # No such type.
        (DPTArray((1,)), "DPST-999-1", ""),
    ],
)
def test_values_without_master_data(
    payload: DPTArray | DPTBinary, token: str, text: str
) -> None:
    assert decoded_value_text(payload, token) == text


def test_an_enumeration_without_a_text_shows_its_number() -> None:
    formats: dict[str, DptFormat] = {"DPST-20-1": EnumFormat({0: "auto"})}
    assert decoded_value_text(DPTArray((0,)), "DPST-20-1", formats) == "auto"
    assert decoded_value_text(DPTArray((9,)), "DPST-20-1", formats) == "9"


def test_group_addresses_entered_as_shown() -> None:
    index = ProjectIndex()
    for raw in (1, 0x0A03, 0x7FFF, 0xFFFF):
        assert index.group_address_raw(index.group_address_text(raw)) == raw
    assert index.group_address_raw(" 1/2/3 ") == 0x0A03
    assert index.group_address_raw("1/515") == 0x0A03
    assert index.group_address_raw("2563") == 0x0A03
    assert index.group_address_raw("1/2/3/4") is None
    assert index.group_address_raw("a/b/c") is None


_IMPOSSIBLE = [
    "1/1/300",
    "1/9/44",
    "33/1/44",
    "33/0/5",
    "1/8/5",
    "32/0/1",
    "1/1/256",
    "1/2048",
    "1/2049",
    "1/2348",
    "32/1",
    "65536",
    "70000",
    "-1",
    "-1/1/44",
    "1/-1/44",
    "1/1/-1",
    "1/-300",
    "0/0/0",
    "0/0",
    "0",
    "",
    "/",
    "1/",
    "1/1/",
    "1/1/1/1",
    "1.1.44",
    "+1/1/44",
    "1_0/1/44",
    "\u0661/1/44",  # an Arabic one
    "\u00b2/1/44",  # a superscript two
    "9" * 5000,
]


@pytest.mark.parametrize("text", _IMPOSSIBLE, ids=lambda text: ascii(text[:12]))
def test_an_impossible_group_address_is_not_turned_into_another(text: str) -> None:
    assert ProjectIndex().group_address_raw(text) is None


@pytest.mark.parametrize("style", [None, *GroupAddressStyle])
def test_every_style_can_be_entered_in_every_project(
    style: GroupAddressStyle | None,
) -> None:
    raw = 0x092C
    index = ProjectIndex(ga_style=style)
    index.group_addresses[raw] = GroupAddressEntry(index.group_address_text(raw), "")
    for text in ("1/1/44", "1/300", "2348", " 1/1/44 ", "1 / 1 / 44", "01/1/044"):
        assert index.group_address_raw(text) == raw, text
    for text in ("0/0/1", "0/1", "1"):
        assert index.group_address_raw(text) == 1, text
    for text in ("31/7/255", "31/2047", "65535"):
        assert index.group_address_raw(text) == 0xFFFF, text


def test_the_type_is_shown_translated_and_found_in_both_languages() -> None:
    raw = bytes.fromhex("2900BCE0102F1820010081")
    record = MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0, raw=raw)
    index = _index()
    english = format_cells(record, index)
    index.type_names = TypeNames({"DPST-1-1": "switch"}, {"DPST-1-1": "Schalten"})
    cells = record_cells(record, index, "de")
    assert cells[COLUMN_INDEX["dpt"]] == "1.001 Schalten"
    # Nothing else changes with the names.
    assert [i for i, text in enumerate(cells) if text != english[i]] == [
        COLUMN_INDEX["dpt"]
    ]
    for word in ("schalten", "1.001 switch"):
        assert word in record.haystack
    # A type without a translation, and one with the main type only.
    assert dpt_text("DPST-5-1", index.type_names) == dpt_text("DPST-5-1")
    assert dpt_text("DPT-1", TypeNames({}, {"DPT-1": "1-Bit"})) == "1.xxx 1-Bit"


def test_a_type_xknx_does_not_know_is_shown_and_found_by_its_names() -> None:
    english = {"DPST-20-111": "fan mode", "DPT-20": "1-byte"}
    assert dpt_text("DPST-20-111") == "20.111 DPT 20.111"
    assert dpt_text("DPST-20-111", english) == "20.111 Fan Mode"
    assert dpt_text("DPT-20", english) == "20.xxx 1-byte"
    german = TypeNames(english, {"DPST-20-111": "Lüfterbetriebsart"})
    assert dpt_text("DPST-20-111", german) == "20.111 Lüfterbetriebsart"

    raw = bytes.fromhex("2900BCE0102F1820010081")
    record = MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0, raw=raw)
    index = ProjectIndex()
    index.group_addresses[0x1820] = GroupAddressEntry("3/0/32", "", "DPST-20-111")
    shown: dict[str, str] = {}
    for key, names in (("en", english), ("de", german)):
        index.type_names = names
        shown[key] = record_cells(record, index, key)[COLUMN_INDEX["dpt"]]
        assert "20.111 fan mode" in record.haystack, key
    assert shown == {"en": "20.111 Fan Mode", "de": "20.111 Lüfterbetriebsart"}
    assert "lüfterbetriebsart" in record.haystack


def _temperature_index(own: str | None, linked: ValueType | None) -> ProjectIndex:
    address = _Ga(7, "3/0/32", "Hall", own, 0x1820)
    types = {7: ValueType(own)} if own else {7: linked} if linked else {}
    return build_index(
        revision=1, group_addresses=[address], devices=[], spaces=[], value_types=types
    )


def test_a_value_is_shown_in_the_type_of_the_linked_objects() -> None:
    record = MonitorRecord(
        kind=RecordKind.TELEGRAM,
        ticks=0,
        raw=bytes.fromhex("2900BCE0102F18200300800C1A"),
    )
    linked = ValueType("DPST-9-1", from_objects=True)

    def shown(index: ProjectIndex, key: str) -> tuple[str, str]:
        cells = record_cells(record, index, key)
        return cells[COLUMN_INDEX["dpt"]], cells[COLUMN_INDEX["info"]]

    assert shown(_temperature_index(None, None), "none") == ("", "0C 1A")
    index = _temperature_index(None, linked)
    kind, value = shown(index, "objects")
    assert kind == "9.001 Temperature (from group objects)"
    assert value == "21,00 °C"
    assert "from group objects" in record.haystack
    # What is sent goes by the type of the address alone.
    entry = index.group_addresses[0x1820]
    assert (entry.dpt, entry.value_dpt) == (None, "DPST-9-1")
    # A type set at the address wins, also for a telegram recorded before.
    assert shown(_temperature_index("DPST-7-1", linked), "own")[1] == "3098 pulses"
    assert "(from" not in shown(_temperature_index("DPST-9-1", linked), "same")[0]
