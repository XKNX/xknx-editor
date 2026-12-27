"""The display of the SmartSensor plug-in data model: display settings, display levels 0, 1 and
2, their lines, the line functions and the alarm messages.

The synthetic tests build devices from the plug-in's behaviour as described; the original data
(a project with SmartSensor devices) is optional local test data.
"""

import re
import struct
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import replace

import pytest
from lkext_smartsensor_model_support import (
    EDITED_DEVICE,
    FRESH_DEVICES,
    _application,
    _blob_name,
    _original_project,
    _project_device,
)

from xknxeditor.vendor.lkext import DBStream, Record, read_blob, write_blob
from xknxeditor.vendor.lkext import RecordType as T
from xknxeditor.vendor.lkext.smartsensor.catalog import CLASSES, display, iopfkt, labels
from xknxeditor.vendor.lkext.smartsensor.model import (
    ConfirmationRequired,
    Device,
    Kind,
    ModelError,
    boolean,
)

DISPLAY_TYPES = frozenset(
    cls.record_type for cls in (*display.CLASSES, *iopfkt.CLASSES)
)
SYSTEM = Record(1, "SmartSensor", T.SYSTEM, 0, 1)
UNIT = Record(2, "Raumbediengerät", T.ROOM_CONTROL_UNIT, 1, 1)
# Without their classes the synthetic system and unit get no objects of their own.
_CLASSES = {
    record_type: cls
    for record_type, cls in CLASSES.items()
    if record_type not in {T.SYSTEM, T.ROOM_CONTROL_UNIT}
}
SYSTEM_TEXTS = ("alarm_list", "alarm_list_empty", "ok", "save", "password", "back")


def _display() -> tuple[Device, int]:
    stream = DBStream(
        version=(("Application", "0x5012"),), header=None, records=(SYSTEM, UNIT)
    )
    device = Device.read(stream, _CLASSES)
    return device, device.create(UNIT.handle, T.DISPLAY)


def _of_type(device: Device, record_type: int) -> list[int]:
    return [
        handle
        for handle, record in device.records().items()
        if record.record_type == record_type
    ]


def _line(device: Device, function: str = "0") -> int:
    """The first line of display level 1, set to this line function."""
    line = _of_type(device, T.LINE)[0]
    device.set(line, "function", function, confirm=True)
    return line


def _function(device: Device, line: int) -> int:
    return device.record(line).params[4]


def _alarm(device: Device, line: int) -> int:
    (alarm,) = (
        child.handle for child in device.element(line).children(T.ALARM_MESSAGE)
    )
    return alarm


def _keys(device: Device, handle: int) -> list[str]:
    return [row.key for row in device.fields(handle)]


def _editable(device: Device, handle: int, key: str) -> bool:
    return next(row for row in device.fields(handle) if row.key == key).editable


def _objects(device: Device, owner: int) -> list[tuple[int, int, str, str]]:
    return [
        (
            device.record(item.handle).params[8],
            item.object_type,
            item.name,
            item.function,
        )
        for item in device.objects()
        if item.owner == owner
    ]


def _specs(device: Device, line: int) -> list[tuple[int, int, str]]:
    return [
        (spec.ident, spec.object_type, spec.function.de)
        for spec in iopfkt.line_objects(device.element(line))
    ]


def _double(device: Device, handle: int, number: int) -> float:
    params = device.record(handle).params
    low, high = params[number - 1] & 0xFFFFFFFF, params[number] & 0xFFFFFFFF
    return struct.unpack("<d", struct.pack("<II", low, high))[0]


def test_new_display_tree() -> None:
    device, handle = _display()
    record = device.record(handle)
    assert (record.name, record.parent, record.params[0]) == ("Display", 2, 1)
    assert len(device.chain(handle)) == 5
    (level_0,) = _of_type(device, T.DISPLAY_LEVEL_0)
    (level_1,) = _of_type(device, T.DISPLAY_LEVEL_1)
    assert [device.record(h).parent for h in (level_0, level_1)] == [handle, handle]
    assert [device.record(h).params[0] for h in (level_0, level_1)] == [1, 2]
    lines = _of_type(device, T.DISPLAY_LEVEL_0_LINE)
    assert [device.record(h).params[8] for h in lines] == [1, 2, 3, 4]
    assert {device.value(h, "function") for h in lines} == {"4"}
    assert device.record(device.chain(lines[0])[0]).name == (
        f"Next from Zeile - einzeilig {lines[0]}"
    )
    (line,) = _of_type(device, T.LINE)
    assert device.record(line).parent == level_1
    assert (device.value(line, "name"), device.record(line).params[8]) == ("Zeile", 1)
    assert _objects(device, handle) == [
        (0x2A, 8, "LCD-Kontrast", "Wert, EIS 6"),
        (0x37, 1, "Symbol Heizen", "Schalten, EIS1"),
        (0x38, 1, "Symbol Kühlen", "Schalten, EIS1"),
        (0x3D, 8, "Symbole Regler allgemein", "Statusmeldung allgemein"),
    ]
    assert [item.number for item in device.objects()] == [0, 1, 2, 3]
    assert device.value(handle, "standby") == "1"
    assert device.value(handle, "long_press") == "0.6"
    assert device.value(handle, "service_press") == "15"
    assert device.value(handle, "password") == "1234"
    assert device.value(handle, "system_alarm_list_empty_2") == "Alarmlist is empty"
    assert device.record(device.chain(handle)[1]).strings[2:4] == ("  * * * * ",) * 2


def test_display_rows_follow_the_settings() -> None:
    device, handle = _display()
    system = [
        f"system_{key}_{n}" for key in (*SYSTEM_TEXTS, "not_named") for n in (1, 2)
    ]
    assert _keys(device, handle) == [
        "standby",
        "standby_time",
        "backlight",
        "backlight_time",
        "release_object",
        "brightness",
        "brightness_object",
        "contrast",
        "controller_symbols",
        "controller_mode",
        "house",
        "indoor",
        "outdoor",
        "fan",
        "fan_value",
        "to_level_0",
        "knob_light",
        "long_press",
        "service_press",
        "sensitivity",
        "knob_stop",
        "menu_levels",
        "language",
        "language_object",
        "password",
        "password_object",
        "password_change",
        *system,
    ]
    for key, value in (
        ("standby", "2"),
        ("release_object", "1"),
        ("brightness_object", "1"),
        ("house", "1"),
        ("knob_light", "2"),
        ("language_object", "1"),
    ):
        device.set(handle, key, value)
    keys = _keys(device, handle)
    for key in (
        "standby_polarity",
        "release_polarity",
        "brightness_format",
        "brightness_polarity",
        "house_polarity",
        "knob_light_polarity",
        "language_polarity",
    ):
        assert key in keys
    assert "brightness_value" not in keys
    device.set(handle, "brightness_format", "1")
    device.set(handle, "backlight", "3")
    keys = _keys(device, handle)
    assert "brightness_value" in keys
    assert "brightness_polarity" not in keys
    assert "backlight_polarity" in keys
    assert "backlight_time" not in keys
    device.set(handle, "standby", "0")
    assert "standby_time" not in _keys(device, handle)


def test_display_objects_follow_the_settings() -> None:
    device, handle = _display()

    def idents() -> dict[int, int]:
        return {ident: kind for ident, kind, *_ in _objects(device, handle)}

    device.set(handle, "standby", "2")
    device.set(handle, "backlight", "3")
    device.set(handle, "brightness_object", "1")
    assert idents() == {0x29: 1, 0x2B: 1, 0x2C: 1, 0x2A: 8, 0x37: 1, 0x38: 1, 0x3D: 8}
    (lcd,) = [
        item for item in device.objects() if item.name == "LCD-Beleuchtungsstärke"
    ]
    device.set(handle, "brightness_format", "1")
    (changed,) = [item for item in device.objects() if item.name == lcd.name]
    assert (changed.object_type, changed.function, changed.number) == (
        8,
        "Wert, EIS 6",
        lcd.number,
    )
    device.set(handle, "backlight", "2")
    device.set(handle, "release_object", "1")
    assert 0x2D in idents()
    assert 0x2B not in idents()
    device.set(handle, "backlight", "0")
    assert device.value(handle, "brightness_object") == "0"
    assert {0x2B, 0x2C, 0x2D}.isdisjoint(idents())
    device.set(handle, "controller_mode", "1")
    assert sorted(ident for ident in idents() if ident >= 0x37) == [
        0x37,
        0x38,
        0x39,
        0x3A,
        0x3B,
        0x3C,
    ]
    device.set(handle, "controller_symbols", "0")
    assert idents() == {0x29: 1, 0x2A: 8}
    device.set(handle, "controller_symbols", "1")
    assert device.value(handle, "controller_mode") == "0"
    assert idents()[0x3D] == 8
    for key, value, ident, kind in (
        ("house", "1", 0x2E, 1),
        ("indoor", "1", 0x2F, 1),
        ("outdoor", "1", 0x30, 1),
        ("fan", "1", 0x32, 1),
        ("fan_value", "1", 0x31, 8),
        ("knob_light", "2", 0x33, 1),
        ("language_object", "1", 0x34, 1),
        ("password_object", "1", 0x35, 1),
        ("password_change", "1", 0x36, 9),
    ):
        device.set(handle, key, value)
        assert idents()[ident] == kind


def test_password() -> None:
    device, handle = _display()
    for wrong in ("123", "12a4"):
        with pytest.raises(ModelError, match="4 digits"):
            device.set(handle, "password", wrong)
        assert device.value(handle, "password") == "1234"
    with pytest.raises(ModelError, match="4 digits"):
        device.set(handle, "password", "12345")
    device.set(handle, "password", "0815")
    assert device.record(device.chain(handle)[0]).strings[2] == "0815"


def test_key_press_times() -> None:
    device, handle = _display()
    settings = device.chain(handle)[0]
    device.set(handle, "long_press", "1,25")
    assert device.record(settings).params[6] == 13
    with pytest.raises(ModelError, match=re.escape("from 0.4 to 5")):
        device.set(handle, "long_press", "0.3")
    device.set(handle, "service_press", "6")
    assert device.record(settings).params[7] == 60
    with pytest.raises(ModelError, match="whole number"):
        device.set(handle, "service_press", "7.5")
    assert device.value(handle, "service_press") == "6"


def test_system_texts() -> None:
    device, handle = _display()
    device.set(handle, "system_save_2", "Store")
    assert device.record(device.chain(handle)[3]).strings[3] == "Store"
    with pytest.raises(ModelError, match="longer than 22"):
        device.set(handle, "system_back_1", "x" * 23)


def test_line_arrangements() -> None:
    device, _ = _display()
    (level,) = _of_type(device, T.DISPLAY_LEVEL_0)
    with pytest.raises(ConfirmationRequired, match="line arrangement"):
        device.set(level, "arrangement", "1")
    expected = {
        0: [(0, 4), (0, 4), (0, 4), (0, 4)],
        1: [(1, 0), (1, 0)],
        2: [(2, 0)],
        3: [(1, 0), (0, 4), (0, 4)],
        4: [(0, 4), (0, 4), (1, 0)],
        5: [(0, 4), (1, 0), (0, 4)],
    }
    for arrangement, lines in expected.items():
        if arrangement:
            device.set(level, "arrangement", str(arrangement), confirm=True)
        records = [device.record(h) for h in device.children(level)]
        assert [(r.params[7], r.params[4]) for r in records] == lines
        assert [r.params[8] for r in records] == list(range(1, len(lines) + 1))
    names = [device.record(device.chain(h)[0]).name for h in device.children(level)]
    assert [name.rsplit(" ", 1)[0] for name in names] == [
        "Next from Zeile - einzeilig",
        "Next from Zeile - zweizeilig",
        "Next from Zeile - einzeilig",
    ]
    device.set(level, "arrangement", "2", confirm=True)
    (line,) = device.children(level)
    assert device.chain(line) and device.record(line).strings[3] == "Zeile"
    assert device.record(device.chain(line)[0]).name == (
        f"Next from Zeile - vierzeilig {line}"
    )


def test_level_0_line_rows() -> None:
    device, _ = _display()
    (level,) = _of_type(device, T.DISPLAY_LEVEL_0)
    line = device.children(level)[0]
    assert _keys(device, line) == [
        "name",
        "text_1",
        "text_2",
        "text_x",
        "function",
        "date_x",
        "time_x",
    ]
    assert (device.value(line, "date_x"), device.value(line, "time_x")) == ("1", "15")
    device.set(line, "function", "1")
    assert _keys(device, line)[5:] == ["digits_before", "digits_after", "value_x"]
    assert _objects(device, line) == [(0x13, 9, "Zeile", "Wert, EIS 5")]
    device.set(line, "name", "Außentemperatur gemessen jetzt")
    assert device.value(line, "text_1") == "Außentemperatur gemess"
    assert _objects(device, line)[0][2] == "Außentemperatur gemessen jetzt"
    device.set(line, "function", "3")
    assert _objects(device, line) == []
    assert _keys(device, line)[5:] == ["time_x"]
    device.set(level, "arrangement", "2", confirm=True)
    (big,) = device.children(level)
    rows = {row.key: row for row in device.fields(big)}
    assert (rows["text_2"].max_length, rows["text_x"].maximum) == (5, 5)
    assert 4 not in {choice.value for choice in rows["function"].choices}
    with pytest.raises(ModelError, match="listed values"):
        device.set(big, "function", "4")
    assert device.value(big, "function") == "0"
    with pytest.raises(ModelError, match="longer than 5"):
        device.set(big, "text_2", "Zeile 1")
    assert device.value(big, "text_2") == "Line"
    with pytest.raises(ModelError, match="from 1 to 5"):
        device.set(big, "text_x", "6")
    device.set(big, "text_x", "5")
    device.set(big, "name", "Wohnzimmer")
    assert device.value(big, "text_1") == "Wohnz"


def test_master_function() -> None:
    device, _ = _display()
    (level,) = _of_type(device, T.DISPLAY_LEVEL_0)
    assert _keys(device, level) == [
        "arrangement",
        "picture",
        "password_on_leaving",
        "master",
        "house",
        "indoor",
        "outdoor",
    ]
    assert not _editable(device, level, "picture")
    device.set(level, "master", "1")
    assert "master_switch" in _keys(device, level)
    assert _objects(device, level) == [(0x3E, 1, "Master-Funktion", "Schalten, EIS 1")]
    (item,) = [item for item in device.objects() if item.owner == level]
    assert (item.flags.transmit, item.flags.write) == (True, False)
    device.set(level, "master_format", "1")
    assert _objects(device, level) == [(0x3E, 8, "Master-Funktion", "Wert, EIS 6")]
    assert "master_value" in _keys(device, level)
    assert device.value(level, "master_value") == "255"
    device.set(level, "master", "0")
    assert _objects(device, level) == []


def test_lines_of_a_display_level() -> None:
    device, _ = _display()
    (level,) = _of_type(device, T.DISPLAY_LEVEL_1)
    (first,) = device.children(level)
    assert [rule.add.de for rule in device.addable(level)] == ["Zeile Hinzufügen"]
    with pytest.raises(ModelError, match="One line must be present"):
        device.delete(first)
    lines = [first, *(device.add(level, T.LINE) for _ in range(11))]
    assert [device.record(h).params[8] for h in lines] == list(range(1, 13))
    with pytest.raises(ModelError, match=re.escape("Max. number of lines")):
        device.add(level, T.LINE)
    device.delete(lines[3])
    new = device.record(device.add(level, T.LINE))
    assert (new.params[0], new.params[8], new.params[11], new.bools[3]) == (
        4,
        4,
        0,
        True,
    )


def test_a_new_line_takes_the_lowest_free_position() -> None:
    from datetime import datetime

    from xknxeditor.vendor.lkext.smartsensor.compiler import (
        UNIQUE_ID_SIZE,
        compile_device,
    )
    from xknxeditor.vendor.lkext.smartsensor.model import new_device

    device = new_device(0x60001, datetime(2026, 1, 1), b"")
    (level,) = _of_type(device, T.DISPLAY_LEVEL_1)
    (first,) = device.children(level)
    second = device.add(level, T.LINE)
    device.move(first, up=False)
    device.delete(second)
    new = device.add(level, T.LINE)
    assert (device.record(new).params[0], device.record(new).params[8]) == (1, 1)
    assert device.record(first).params[0] == 2
    assert device.movable(new) == (False, True)
    compile_device(
        list(device.stream().records),
        physical_address=0,
        unique_ids=bytes(UNIQUE_ID_SIZE),
        charset=bytes(range(256)) * 8,
    )


def test_line_rows_and_rename() -> None:
    device, _ = _display()
    line = _line(device, "5")
    function = _function(device, line)
    assert _keys(device, line) == [
        "name",
        "text_1",
        "text_2",
        "text_x",
        "service",
        "password",
        "function",
        *(f"function.{key}" for key in _keys(device, function)),
    ]
    device.set(line, "function.alarm", "1")
    alarm_keys = [f"alarm.{key}" for key in _keys(device, _alarm(device, line))]
    assert _keys(device, line)[-len(alarm_keys) :] == alarm_keys
    device.set(line, "alarm.text_1", "Störung")
    assert device.value(_alarm(device, line), "text_1") == "Störung"
    assert device.children(line) == ()
    device.set(line, "name", "Licht Wohnzimmer Decke links")
    assert device.value(line, "text_1") == "Licht Wohnzimmer Decke"
    assert {item.name for item in device.objects() if item.owner == line} == {
        "Licht Wohnzimmer Decke links"
    }


@pytest.mark.parametrize(
    ("value", "record_type", "name", "objects"),
    [
        ("1", T.FUNCTION_DATE_TIME, "Datum", []),
        ("2", T.FUNCTION_DATE_TIME, "Uhrzeit", []),
        ("3", T.FUNCTION_DATE_TIME, "Datum + Uhrzeit", []),
        ("4", T.FUNCTION_VALUE, "Wert", [(0x3F, 9, "EIS 5 Objekt")]),
        ("5", T.FUNCTION_SWITCH, "Schalten", [(3, 1, "Schalten, EIS 1")]),
        (
            "6",
            T.FUNCTION_BRIGHTNESS,
            "Helligkeitswert",
            [(9, 8, "Helligkeitswert, EIS 6")],
        ),
        (
            "7",
            T.FUNCTION_BLIND,
            "Jalousie",
            [(0x0C, 1, "Move, EIS 7"), (0x0B, 1, "Step, EIS 7")],
        ),
        ("8", T.FUNCTION_ASCII, "ASCII-Text", [(0x0F, 15, "Text, EIS 15")]),
        (
            "9",
            T.FUNCTION_ASCII,
            "ASCII-Text mit Rückmeldung",
            [(0x0F, 15, "Text, EIS 15"), (0x27, 1, "Rückmeldung, EIS 1")],
        ),
        (
            "10",
            T.FUNCTION_SCENE,
            "Lichtszenennebenstelle",
            [(0x10, 8, "Lichtszenennebenestelle, EIS 6")],
        ),
        (
            "11",
            T.FUNCTION_FORCED_CONTROL,
            "Zwangsführung",
            [(3, 1, "Schalten, EIS 8"), (0x12, 2, "Zwangsführung, EIS 8")],
        ),
        ("12", T.FUNCTION_MENU_ITEM, "Menüpunkt", []),
        (
            "13",
            T.FUNCTION_ACCESS_CONTROL,
            "Zugangskontrolle",
            [(0x28, 11, "Zugangskontrolle, EIS 12")],
        ),
    ],
)
def test_line_functions(
    value: str, record_type: int, name: str, objects: list[tuple[int, int, str]]
) -> None:
    device, _ = _display()
    line = _line(device, value)
    function = _function(device, line)
    record = device.record(function)
    assert (record.record_type, record.name, record.parent) == (record_type, name, line)
    assert record.system == device.record(line).system
    assert device.record(line).params[3] == int(value)
    owned = _objects(device, line)
    assert [(ident, kind, text) for ident, kind, _, text in owned] == objects
    assert {object_name for _, _, object_name, _ in owned} <= {"Zeile"}
    for chain in device.chain(function):
        assert device.record(chain).name == f"Next from {name} {function}"


def test_changing_the_line_function() -> None:
    device, _ = _display()
    line = _line(device, "5")
    old = _function(device, line)
    device.set(line, "function", "11")
    assert old not in device.records()
    assert _objects(device, line)[0][3] == "Schalten, EIS 8"
    number = next(item.number for item in device.objects() if item.owner == line)
    device.set_links(number, [0x0901])
    with pytest.raises(ConfirmationRequired, match="delete associations"):
        device.set(line, "function", "0")
    device.set(line, "function", "0", confirm=True)
    assert (device.record(line).params[4], _objects(device, line)) == (0, [])
    assert device.children(line) == ()


def test_function_rows_need_the_knob() -> None:
    device, _ = _display()
    line = _line(device, "5")
    function = _function(device, line)
    assert _keys(device, function) == [
        "off_1",
        "off_2",
        "on_1",
        "on_2",
        "value_x",
        "knob",
        "alarm",
    ]
    assert device.value(function, "knob") == "2"
    device.element(line).put(boolean(4), 0)
    assert "knob" not in _keys(device, function)


def test_function_defaults() -> None:
    device, _ = _display()
    expected = {
        "1": {"date_x": "1"},
        "2": {"time_x": "15"},
        "3": {"date_x": "1", "time_x": "15"},
        "4": {"knob": "0"},
        "5": {"off_1": "Aus", "on_2": "On", "value_x": "18", "alarm": "0"},
        "6": {"value_x": "18", "knob": "1", "minimum": "0", "maximum": "100"},
        "7": {"up_1": "Auf", "up_2": "Up", "stop_2": "Stop", "selection": "0"},
        "8": {"length": "14", "value_x": "1"},
        "9": {"polarity": "0"},
        "10": {"recall_2": "Call", "store_1": "Speichern", "value_x": "13"},
        "11": {"forced_on_1": "Zw. EIN", "toggle_2": "TOGGLE", "value_x": "3"},
        "12": {"knob": "3", "title": "1", "title_x": "3"},
        "13": {"shown": "0", "value_x": "6"},
    }
    for value, fields in expected.items():
        function = _function(device, _line(device, value))
        assert {key: device.value(function, key) for key in fields} == fields
    assert len(device.chain(_function(device, _line(device, "11")))) == 2


def test_brightness_limits() -> None:
    device, _ = _display()
    function = _function(device, _line(device, "6"))
    device.set(function, "maximum", "80")
    with pytest.raises(ModelError, match=re.escape("Valid value range: 0..80")):
        device.set(function, "minimum", "81")
    device.set(function, "minimum", "20")
    with pytest.raises(ModelError, match=re.escape("Valid value range: 20..100")):
        device.set(function, "maximum", "101")
    with pytest.raises(ModelError, match=re.escape("Step width out of valid range.")):
        device.set(function, "step", "51")
    with pytest.raises(ModelError, match="Enter a number"):
        device.set(function, "step", "x")
    values = [device.value(function, key) for key in ("minimum", "maximum", "step")]
    assert values == ["20", "80", "1"]
    device.set(function, "knob", "0")
    assert "minimum" not in _keys(device, function)


def test_value_function() -> None:
    device, _ = _display()
    line = _line(device, "4")
    function = _function(device, line)
    keys = ("value_type", "digits_before", "digits_after", "value_x")
    assert [device.value(function, key) for key in keys] == ["2", "3", "2", "17"]
    assert [_double(device, function, n) for n in (8, 10, 17)] == [0.0, 1.0, 1.0]
    record = device.record(function)
    chain = device.record(device.chain(function)[0])
    assert chain.strings[:2] == ("-671088,64", "670760,96")
    assert (record.strings[2:4], chain.strings[2:4]) == (("Aus", "Ein"), ("Off", "On"))
    device.set(function, "value_type", "9")
    assert [device.value(function, key) for key in ("value_x", "minimum")] == [
        "12",
        "-2147483648",
    ]
    device.set(function, "value_type", "3")
    assert device.value(function, "display_format") == "1"
    assert struct.pack(">d", _double(device, function, 10)).hex() == "3fd9191919191919"
    assert device.record(device.chain(function)[0]).strings[:2] == ("0", "100")
    device.set(function, "display_format", "2")
    assert struct.pack(">d", _double(device, function, 10)).hex() == "3ff6969696969697"
    device.set(function, "knob", "1")
    assert "minimum" in _keys(device, function)
    with pytest.raises(ModelError, match="Value is too big"):
        device.set(function, "maximum", "361")
    with pytest.raises(ModelError, match="Minimum value is bigger"):
        device.set(function, "minimum", "150")
    device.set(function, "minimum", "10.5")
    assert device.value(function, "minimum") == "10,5"
    device.set(function, "display_format", "4")
    assert device.value(function, "knob") == "0"
    keys = _keys(device, function)
    assert {"bit", "off_1", "on_2"} <= set(keys)
    assert {"knob", "alarm", "minimum"}.isdisjoint(keys)
    assert _specs(device, line) == [(0x40, 8, "EIS 6 Objekt")]


def test_switching_alarm() -> None:
    device, _ = _display()
    line = _line(device, "5")
    function = _function(device, line)
    device.set(function, "alarm", "1")
    alarm = _alarm(device, line)
    record = device.record(alarm)
    assert (record.record_type, record.name, record.parent) == (
        T.ALARM_MESSAGE,
        "AlarmMeldung-Schalten",
        line,
    )
    assert device.record(function).params[10] == alarm
    assert _keys(device, alarm) == [
        "text_1",
        "text_2",
        "priority",
        "illumination",
        "signal",
        "return",
        "activation",
        "acknowledge",
    ]
    assert record.params[9:16] == (1, 1, 1, 0, 0x1F, 1, 1)
    assert record.strings[2:5] == ("Alarmmeldung", "Alarmmessage", "0")
    assert device.record(device.chain(alarm)[0]).strings[1:3] == (
        "Quittieren",
        "Confirm",
    )
    assert _specs(device, line) == [
        (3, 1, "Schalten, EIS 1"),
        (0x18, 1, "Quittierung, EIS 1"),
    ]
    device.set(alarm, "return", "1")
    assert "return_time" in _keys(device, alarm)
    device.set(function, "alarm", "0")
    assert alarm not in device.records()
    assert device.record(function).params[10] == 0


def test_alarms_up_to_twelve() -> None:
    device, _ = _display()
    (level,) = _of_type(device, T.DISPLAY_LEVEL_1)
    menu = _line(device, "12")
    (level_2,) = device.children(menu)
    lines = [
        *(device.add(level, T.LINE) for _ in range(11)),
        device.children(level_2)[0],
        device.add(level_2, T.LINE),
    ]
    functions: list[int] = []
    for line in lines:
        device.set(line, "function", "5")
        functions.append(_function(device, line))
    for function in functions[:12]:
        device.set(function, "alarm", "1")
    assert len(_of_type(device, T.ALARM_MESSAGE)) == iopfkt.ALARMS
    assert not _editable(device, functions[12], "alarm")
    with pytest.raises(ModelError, match="cannot be changed"):
        device.set(functions[12], "alarm", "1")
    assert _editable(device, functions[0], "alarm")
    device.set(functions[0], "alarm", "0")
    device.set(functions[12], "alarm", "1")


def test_value_alarm() -> None:
    device, _ = _display()
    line = _line(device, "4")
    function = _function(device, line)
    device.set(function, "value_type", "13")
    device.set(function, "alarm", "1")
    alarm = _alarm(device, line)
    assert _keys(device, alarm)[6:] == ["limit", "comparison", "acknowledge"]
    with pytest.raises(ModelError, match=re.escape("Valid value range: -128..127")):
        device.set(alarm, "limit", "128")
    device.set(alarm, "limit", "-100")
    device.set(function, "value_type", "14")
    assert device.value(alarm, "limit") == "0"
    device.set(function, "value_type", "3")
    with pytest.raises(ConfirmationRequired, match="permits no alarm message"):
        device.set(function, "display_format", "4")
    device.set(function, "display_format", "4", confirm=True)
    assert alarm not in device.records()
    assert device.record(device.chain(function)[0]).params[1:3] == (0, 0)


def test_access_control() -> None:
    device, _ = _display()
    function = _function(device, _line(device, "13"))
    record, chain = device.record(function), device.record(device.chain(function)[0])
    assert (record.strings[3:5], chain.strings[3:5]) == (
        ("Nicht akzeptiert", "Akzeptiert"),
        ("Not accepted", "Accepted"),
    )
    assert _keys(device, function) == ["shown", "value_x"]
    device.set(function, "shown", "1")
    assert device.value(function, "value_x") == "1"
    assert _keys(device, function) == [
        "shown",
        "bit",
        "off_1",
        "off_2",
        "on_1",
        "on_2",
        "value_x",
    ]
    device.set(function, "value_x", "10")
    device.set(function, "bit", "7")
    values = [device.value(function, key) for key in ("off_1", "on_2", "value_x")]
    assert values == ["Ok", "Error", "10"]
    device.set(function, "bit", "6")
    assert device.value(function, "value_x") == "6"


def test_date_and_time_rows() -> None:
    device, _ = _display()
    for value, keys in (
        ("1", ["date_x"]),
        ("2", ["time_x"]),
        ("3", ["date_x", "time_x"]),
    ):
        assert _keys(device, _function(device, _line(device, value))) == keys


def test_menu_point_with_display_level_2() -> None:
    device, _ = _display()
    line = _line(device, "12")
    function = _function(device, line)
    (level,) = device.children(line)
    record = device.record(level)
    assert (record.record_type, record.name, record.params[0]) == (
        T.DISPLAY_LEVEL_2,
        "Display-Ebene 2-1",
        1,
    )
    (inner,) = device.children(level)
    assert device.record(inner).params[11] == 1
    device.set(inner, "function", "12")
    inner_function = _function(device, inner)
    assert device.value(inner_function, "knob") == "0"
    assert device.children(inner) == ()
    assert [child.handle for child in device.element(inner).children()] == [
        inner_function
    ]
    with pytest.raises(ModelError, match="listed values"):
        device.set(inner_function, "knob", "3")
    device.set(inner_function, "knob", "5")
    assert "title_x" in _keys(device, inner_function)
    device.set(inner, "function", "5")
    with pytest.raises(ConfirmationRequired, match="Delete level 2"):
        device.set(function, "knob", "4")
    device.set(function, "knob", "4", confirm=True)
    assert level not in device.records()
    assert inner not in device.records()
    assert all(item.owner != inner for item in device.objects())
    assert _keys(device, function) == ["knob"]
    device.set(function, "knob", "3")
    (level,) = device.children(line)
    with pytest.raises(ConfirmationRequired, match="Delete level 2"):
        device.set(line, "function", "0")
    device.set(line, "function", "0", confirm=True)
    assert level not in device.records()


def test_deleting_a_line_with_display_level_2_asks_first() -> None:
    device, _ = _display()
    (level,) = _of_type(device, T.DISPLAY_LEVEL_1)
    menu = _line(device, "12")
    plain = device.add(level, T.LINE)
    device.add(level, T.LINE)
    device.delete(plain)
    with pytest.raises(ConfirmationRequired, match="substructured elements"):
        device.delete(menu)
    (level_2,) = device.children(menu)
    device.delete(menu, confirm=True)
    assert menu not in device.records()
    assert level_2 not in device.records()


def test_function_changes_update_the_line_objects() -> None:
    device, _ = _display()
    line = _line(device, "4")
    function = _function(device, line)
    device.set(function, "alarm", "1")
    assert [ident for ident, *_ in _objects(device, line)] == [0x3F, 0x18]
    device.set(function, "value_type", "6")
    assert [ident for ident, *_ in _objects(device, line)] == [0x42, 0x18]


def test_labels() -> None:
    texts = labels()
    assert texts["Line arrangement {n}"] == "Zeilenanordnung {n}"
    assert (
        texts["Function at pressing rotary button"]
        == "Funktion bei Drücken des Drehknopfes"
    )
    assert texts["Inverted (Object = 0: ON)"] == "Invertiert (Objekt = 0: EIN)"
    assert (
        texts["Max. number of lines is reached."]
        == "Maximale Anzahl an Zeilen ist erreicht."
    )
    assert texts["Valid value range: {range}"] == "Gültiger Wertebereich: {range}"


# Original data


def _device(project: zipfile.ZipFile, number: int) -> Device:
    stream = read_blob(project.read(_blob_name(number))).stream
    assert stream is not None
    return Device.read(stream, CLASSES)


def _tree(device: Device, handle: int) -> list[tuple[object, ...]]:
    """The records of an element and of the elements below it, without their handles."""
    parts = [device.record(handle), *map(device.record, device.chain(handle))]
    tree: list[tuple[object, ...]] = [
        (
            part.name.replace(str(handle), "#"),
            part.record_type,
            part.params,
            part.bools,
            part.strings,
        )
        for part in parts
    ]
    children = sorted(
        device.element(handle).children(),
        key=lambda child: (child.record.record_type, child.record.params[0]),
    )
    for child in children:
        tree += _tree(device, child.handle)
    return tree


def _object_records(device: Device, owner: int) -> list[tuple[object, ...]]:
    """The object records of an element without their RAM positions and internal links,
    which depend on the objects created before and on other elements."""
    records: list[tuple[object, ...]] = []
    for item in device.objects():
        if item.owner == owner:
            record = device.record(item.handle)
            params = (*record.params[:10], *record.params[12:18])
            chain = [
                part.params[:18]
                for part in map(device.record, device.chain(item.handle))
            ]
            records.append(
                (record.name, params, record.bools[:9], record.strings, chain)
            )
    return records


def _display_handle(device: Device) -> int:
    (handle,) = _of_type(device, T.DISPLAY)
    return handle


def test_original_display_defaults() -> None:
    with _original_project() as project:
        original = _device(project, FRESH_DEVICES[0])
        device = _device(project, FRESH_DEVICES[0])
    handle = _display_handle(original)
    device.remove(handle)
    created = device.create(original.record(handle).parent, T.DISPLAY)
    assert _tree(device, created) == _tree(original, handle)
    assert _object_records(device, created) == _object_records(original, handle)
    numbers = [item.number for item in device.objects() if item.owner == created]
    assert numbers == [2, 3, 4, 5]


# The edits that turned the display of a new device into the one of the edited device.
EDITS = (
    ("standby", "2"),
    ("standby_polarity", "0"),
    ("backlight", "3"),
    ("brightness", "1"),
    ("brightness_object", "1"),
    ("house", "1"),
    ("indoor", "1"),
    ("outdoor", "1"),
    ("fan", "1"),
    ("fan_value", "1"),
    ("sensitivity", "0"),
    ("knob_stop", "1"),
    ("password", "1233"),
    ("password_change", "1"),
    ("system_ok_1", "Ok`kldsfmdöäüÖÄÜ"),
    ("system_back_1", "Zurück!^^22"),
    ("system_alarm_list_1", "Alarmlistelöö30ßl1{%³²"),
    ("system_alarm_list_2", 'Alarmlist!"§$%&/()=??'),
)


def test_original_display_edits() -> None:
    with _original_project() as project:
        edited = _device(project, EDITED_DEVICE)
        device = _device(project, FRESH_DEVICES[0])
        refs, parameters = _application(project)
        root = ET.fromstring(project.read("P-044D/0.xml"))
    device.object_refs = refs
    device.object_parameter_ids = parameters
    handle, original = _display_handle(device), _display_handle(edited)
    for key, value in EDITS:
        device.set(handle, key, value)
    assert _tree(device, handle) == _tree(edited, original)
    mine = {item.number: item for item in device.objects() if item.owner == handle}
    theirs = {item.number: item for item in edited.objects() if item.owner == original}
    assert sorted(mine) == sorted(theirs) == [2, 3, 4, 5, *range(27, 36)]
    for number in range(27, 36):
        a, b = device.record(mine[number].handle), edited.record(theirs[number].handle)
        assert (a.name, a.params, a.bools, a.strings) == (
            b.name,
            b.params,
            b.bools,
            b.strings,
        )
        assert [part.params for part in map(device.record, device.chain(a.handle))] == [
            part.params for part in map(edited.record, edited.chain(b.handle))
        ]
    instance = _project_device(root, EDITED_DEVICE)
    values = {
        int(element.get("RefId", "").split("_P-")[1].split("_")[0]): int(
            element.get("Value", "")
        )
        for element in instance.iterfind(".//{*}ParameterInstanceRef")
    }
    objects = device.object_parameters()
    for number in range(27, 36):
        assert values[parameters[number]] == objects[number]


def test_original_display_rows_write_back_unchanged() -> None:
    with _original_project() as project:
        for number in (EDITED_DEVICE, *FRESH_DEVICES):
            data = project.read(_blob_name(number))
            blob = read_blob(data)
            assert blob.stream is not None
            device = Device.read(blob.stream, CLASSES)
            for handle, record in device.records().items():
                if record.record_type in DISPLAY_TYPES:
                    for row in device.fields(handle):
                        assert row.kind != Kind.CHOICE or row.value in {
                            str(choice.value) for choice in row.choices
                        }
            assert write_blob(replace(blob, stream=device.stream())) == data
