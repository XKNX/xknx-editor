"""The configuration model of the SmartSensor plug-in data: element tree, fields, scenes, logic
gates, communication objects and links.

The synthetic tests build devices from the plug-in's behaviour as described; the original data
(a project with SmartSensor devices) is optional local test data.
"""

import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from xknxeditor.vendor.lkext import (
    DBStream,
    LkExtError,
    Record,
    RecordType,
    read_blob,
    write_blob,
)
from xknxeditor.vendor.lkext.smartsensor import catalog
from xknxeditor.vendor.lkext.smartsensor.catalog import (
    CLASSES,
    display,
    iop_system,
    iopfkt,
    labels,
    rtr,
    sz,
    ts,
    vk,
)
from xknxeditor.vendor.lkext.smartsensor.model import (
    ConfirmationRequired,
    Device,
    ElementClass,
    Field,
    Kind,
    ModelError,
    ObjectFlags,
    ObjectSpec,
    Text,
    new_device,
    param,
    string,
)

ORIGINALS = Path(__file__).resolve().parents[3] / ".references" / "gira_smartsensor"
PROJECT = ORIGINALS / "smarsensor.knxproj"
APPLICATION = "M-0008/M-0008_A-5012-01-E37C-O00F4.xml"
FRESH_DEVICES = (10, 11, 12, 13)
EDITED_DEVICE = 9

SYSTEM = Record(1, "SmartSensor", RecordType.SYSTEM, 0, 1)
UNIT = Record(2, "Raumbediengerät", RecordType.ROOM_CONTROL_UNIT, 1, 1)
MODULES = Record(3, "Software-Module", RecordType.SOFTWARE_MODULE_FOLDER, 1, 1)
SCENE = RecordType.SCENE
GATE = RecordType.LOGIC_GATE
INPUT = RecordType.LOGIC_GATE_INPUT


def _params(**values: int) -> tuple[int, ...]:
    params = [0] * 19
    for key, value in values.items():
        params[int(key[1:]) - 1] = value
    return tuple(params)


# The synthetic system, unit and folder stand for the parents of the scenes and logic gates;
# without their classes they get no objects of their own.
_CLASSES = {
    record_type: cls
    for record_type, cls in CLASSES.items()
    if record_type not in {SYSTEM.record_type, UNIT.record_type, MODULES.record_type}
}


def _device(*records: Record) -> Device:
    return Device.read(
        DBStream(
            version=(("Application", "0x5012"),),
            header=None,
            records=(SYSTEM, UNIT, MODULES, *records),
        ),
        _CLASSES,
    )


def _scene_function(*records: Record) -> tuple[Device, int]:
    device = _device(*records)
    return device, device.create(UNIT.handle, RecordType.SCENE_FUNCTION)


def _logic_folder() -> tuple[Device, int]:
    device = _device()
    return device, device.create(MODULES.handle, RecordType.LOGIC_FOLDER)


def _keys(device: Device, handle: int) -> list[str]:
    return [row.key for row in device.fields(handle)]


def _value(device: Device, handle: int, key: str) -> str:
    value = device.value(handle, key)
    assert [row.value for row in device.fields(handle) if row.key == key] == [value]
    return value


def _chain(device: Device, handle: int) -> list[Record]:
    return [device.record(part) for part in device.chain(handle)]


def _owned(device: Device, owner: int) -> list[tuple[int, str, str, int, int]]:
    return [
        (
            item.number,
            item.name,
            item.function,
            item.object_type,
            device.record(item.handle).params[8],
        )
        for item in device.objects()
        if item.owner == owner
    ]


def test_unchanged_device_writes_back_its_records() -> None:
    records = (
        SYSTEM,
        Record(7, "unbekannt", 4711, 1, 1, 8, _params(p1=3), (True,) + (False,) * 9),
        Record(8, "Next from unbekannt 7", RecordType.CONTINUATION, 7, 1),
        Record(5, "Zeile", RecordType.LINE, 1, 1),
    )
    stream = DBStream(
        version=(("Application", "0x5012"),), header=(("a", "b"),), records=records
    )
    device = Device.read(stream)
    assert device.stream() == stream
    assert device.roots() == (1,)
    assert device.children(1) == (7, 5)
    assert device.fields(7) == ()
    assert device.addable(7) == ()


def test_class_hooks() -> None:
    thing = ElementClass(
        4711,
        Text("Thing", "Ding"),
        (
            Field("serial", Text("Serial", "Seriennummer"), Kind.READ_ONLY, string(2)),
            Field(
                "count",
                Text("Count", "Anzahl"),
                Kind.INTEGER,
                param(2, 1),
                minimum=Decimal(1),
                maximum=Decimal(9),
                editable=lambda element: bool(element.get(param(3))),
            ),
        ),
        chain=1,
        objects=lambda element: [
            ObjectSpec(1, 9, None, Text("Value", "Wert"), (1, 1, 1, 0, 0, 0), 0),
            ObjectSpec(
                2, 1, None, Text("Switching", "Schalten"), (1, 1, 0, 0, 0, 0), 0
            ),
        ],
        created=lambda element: element.put(string(2), "A-1"),
        chain_label=lambda element: f"{element.name} - Typ",
    )
    device = Device.read(
        DBStream(version=(), header=None, records=(SYSTEM,)), {4711: thing}
    )
    handle = device.create(SYSTEM.handle, 4711)
    assert [(row.key, row.value, row.editable) for row in device.fields(handle)] == [
        ("serial", "A-1", False),
        ("count", "0", False),
    ]
    with pytest.raises(ModelError, match="cannot be changed"):
        device.set(handle, "serial", "B-2")
    with pytest.raises(ModelError, match="cannot be changed"):
        device.set(handle, "count", "2")
    device.element(handle).put(param(3), 1)
    with pytest.raises(ModelError, match=re.escape("Enter a number.")):
        device.set(handle, "count", "2.5")
    device.set(handle, "count", "2")
    (part,) = _chain(device, handle)
    assert (part.params[1], part.name) == (2, f"Next from Ding - Typ {handle}")
    with pytest.raises(LkExtError, match="no continuation record 2"):
        device.element(handle).get(param(1, 2))
    assert [device.record(item.handle).params[5] for item in device.objects()] == [1, 3]
    with pytest.raises(LkExtError, match="No record with handle 999"):
        device.record(999)
    assert device.deletable(SYSTEM.handle) is None


def test_object_numbers_run_out() -> None:
    taken = [
        Record(
            10 + n,
            f"Objekt {n}",
            RecordType.COM_OBJECT,
            2,
            1,
            params=_params(p4=n, p8=8, p11=n),
        )
        for n in range(102)
    ]
    device = _device(*taken)
    folder = device.create(MODULES.handle, RecordType.LOGIC_FOLDER)
    with pytest.raises(ModelError, match=re.escape("No object number is free.")):
        device.add(folder, GATE)


def test_conflicting_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        catalog,
        "_texts",
        lambda: iter((Text("Value", "Wert"), Text("Value", "Wertgeber"))),
    )
    with pytest.raises(LkExtError, match="two German texts"):
        labels()


def test_handles_must_be_unique() -> None:
    with pytest.raises(LkExtError, match="used twice"):
        _device(Record(2, "doppelt", 4711, 1, 1))


def test_group_addresses_outside_the_range_of_any_object_record() -> None:
    device = _device(
        Record(4, "Objekt", RecordType.COM_OBJECT, 2, 1, params=_params(P15=0x0A03)),
        Record(
            5, "Intern", RecordType.INTERNAL_OBJECT, 2, 1, 6, params=_params(P15=-1)
        ),
        Record(6, "", RecordType.CONTINUATION, 5, 1, params=_params(P15=0x10000)),
    )
    assert device.invalid_group_addresses() == [-1, 0x10000]


def test_scene_function_defaults() -> None:
    device, function = _scene_function()
    record = device.record(function)
    assert (record.name, record.parent, record.system) == (
        "Lichtszenen-Funktion",
        UNIT.handle,
        1,
    )
    assert record.params == _params(p1=4)
    assert not any(record.bools)
    chain = _chain(device, function)
    assert len(chain) == 24
    assert {part.name for part in chain} == {
        f"Next from Lichtszenen-Funktion {function}"
    }
    for n in range(1, 13):
        first, second = chain[2 * n - 2], chain[2 * n - 1]
        assert first.params == _params(p4=1, p5=1)
        assert first.strings == ("", f"Ausgang {n}", f"Port {n}", "", "")
        assert second.strings == ("", "Aus", "Off", "Ein", "On")
    assert _keys(device, function) == ["function"]
    assert device.objects() == ()


def test_scene_function_rows() -> None:
    device, function = _scene_function()
    device.set(function, "function", "1")
    rows = {row.key: row for row in device.fields(function)}
    assert list(rows)[:11] == [
        "function",
        "delay",
        "output_1_data_type",
        "output_1_text_1",
        "output_1_text_2",
        "output_1_off_1",
        "output_1_off_2",
        "output_1_on_1",
        "output_1_on_2",
        "output_2_data_type",
        "output_2_text_1",
    ]
    delay = rows["delay"]
    assert (delay.kind, delay.value, delay.decimals) == (Kind.DECIMAL, "0", 1)
    assert (delay.minimum, delay.maximum, delay.step) == (
        Decimal(0),
        Decimal("25.5"),
        Decimal("0.1"),
    )
    assert delay.caption == Text("General", "Allgemein")
    data_type = rows["output_3_data_type"]
    assert data_type.caption is not None and data_type.caption.de == "Ausgang 3"
    assert [(choice.value, choice.text.en) for choice in data_type.choices] == [
        (1, "Switching"),
        (2, "Value"),
        (3, "Blinds"),
    ]
    assert rows["output_1_off_1"].label.en == "Display text for '0' (Language 1)"
    assert rows["output_1_text_1"].max_length == 16
    device.set(function, "output_1_data_type", "3")
    keys = _keys(device, function)
    assert "output_1_up_1" in keys and "output_1_off_1" not in keys
    assert rows["output_1_data_type"].label.de == "Datentyp"
    device.set(function, "output_1_data_type", "2")
    keys = _keys(device, function)
    assert "output_1_value_type" in keys and "output_1_up_1" not in keys


def test_switching_on_creates_a_scene_and_the_objects() -> None:
    device, function = _scene_function()
    device.set(function, "function", "1")
    (scene,) = device.children(function)
    assert device.record(scene).name == "Lichtszene 1"
    owned = _owned(device, function)
    assert owned[0] == (0, "Lichtszenennebenstellen-Eingang", "Wert, EIS 6", 8, 0x14)
    assert owned[1:] == [
        (n, f"Lichtszenen-Ausgang {n}", "Schalten, EIS 1", 1, 0x92 + n)
        for n in range(1, 13)
    ]
    objects = device.objects()
    assert objects[0].flags == ObjectFlags(True, False, True, False, False, False)
    assert objects[1].flags == ObjectFlags(True, False, True, True, False, False)
    positions = [device.record(item.handle).params[10:12] for item in objects]
    assert positions == [
        (0, 0),
        *((1, bit) for bit in range(8)),
        *((2, bit) for bit in range(4)),
    ]
    record = device.record(objects[1].handle)
    assert record.params == _params(
        p1=-2000 + 1, p4=1, p8=1, p9=0x93, p11=1, p13=-1, p16=1001, p17=1, p18=47
    )
    assert [part.name for part in _chain(device, record.handle)] == [
        f"Next from Lichtszenen-Ausgang 1 [Schalten, EIS 1] {record.handle}"
    ]


def test_the_flags_an_object_is_created_with_are_known_after_a_change() -> None:
    device = new_device(1, datetime(2026, 1, 1), b"")
    created = {item.number: item.flags for item in device.objects()}
    assert created and device.default_flags() == created
    number, flags = next(iter(created.items()))
    device.set_flags(number, replace(flags, read=not flags.read))
    assert device.objects()[0].flags != flags
    assert device.default_flags() == created


def test_objects_take_the_first_free_number_and_ram() -> None:
    elsewhere = Record(
        12, "Extern", RecordType.COM_OBJECT, 2, 1, 13, _params(p8=8, p11=3)
    )
    device, function = _scene_function(
        Record(10, "Puffer", RecordType.VARIABLE, 2, 1, params=_params(p8=2)),
        Record(
            11,
            "Anderer Bereich",
            RecordType.VARIABLE,
            2,
            1,
            params=_params(p8=1, p10=3, p11=2),
        ),
        elsewhere,
        Record(
            13,
            "Next from Extern 12",
            RecordType.CONTINUATION,
            12,
            1,
            params=_params(p1=1),
        ),
    )
    device.set(function, "function", "1")
    created = [item for item in device.objects() if item.owner == function]
    assert [item.number for item in created] == list(range(1, 14))
    positions = [device.record(item.handle).params[10:12] for item in created]
    assert positions == [
        (2, 0),
        *((3, bit) for bit in range(8)),
        *((4, bit) for bit in range(4)),
    ]


def test_scenes_up_to_eight() -> None:
    device, function = _scene_function()
    rule = device.addable(function)[0]
    assert (rule.record_type, rule.add.de, rule.delete.en) == (
        SCENE,
        "Lichtszene hinzufügen",
        "Delete lightscene",
    )
    scenes = [device.add(function, SCENE) for _ in range(8)]
    with pytest.raises(
        ModelError, match=re.escape("Max. number of lightscenes is reached.")
    ):
        device.add(function, SCENE)
    assert [device.record(scene).params[0] for scene in scenes] == list(range(1, 9))
    assert device.deletable(scenes[2]) == rule.delete
    assert device.deletable(function) is None
    device.delete(scenes[2])
    added = device.add(function, SCENE)
    assert device.record(added).name == "Lichtszene 3"
    assert device.record(added).params[0] == 3
    with pytest.raises(LkExtError, match="cannot be deleted"):
        device.delete(function)


def test_scene_records() -> None:
    device, function = _scene_function()
    scene = device.add(function, SCENE)
    record = device.record(scene)
    assert (record.name, record.parent) == ("Lichtszene 1", function)
    assert record.params == _params(p1=1, p4=1)
    assert record.strings == ("", "", "", "Lichtszene 1", "Lichtszene 1")
    chain = _chain(device, scene)
    assert len(chain) == 12
    for part in chain:
        assert part.name == f"Next from Lichtszene 1 {scene}"
        assert part.params == _params(p5=1)
        assert part.bools == (False, False, False, True) + (False,) * 6
    assert _keys(device, scene)[:6] == [
        "name",
        "text_1",
        "text_2",
        "request",
        "output_1_send",
        "output_2_send",
    ]
    device.set(scene, "name", "Abend")
    assert {part.name for part in _chain(device, scene)} == {f"Next from Abend {scene}"}


def test_scene_output_rows_follow_the_output_types() -> None:
    device, function = _scene_function()
    device.set(function, "function", "1")
    (scene,) = device.children(function)
    device.set(scene, "output_1_send", "1")
    assert "output_1_switch" in _keys(device, scene)
    device.set(function, "output_1_data_type", "2", confirm=True)
    device.set(scene, "output_1_send", "1")
    assert "output_1_percent" in _keys(device, scene)
    device.set(scene, "output_1_percent", "55")
    with pytest.raises(ModelError, match="from 0 to 100"):
        device.set(scene, "output_1_percent", "101")
    device.set(function, "output_1_value_type", "2", confirm=True)
    keys = _keys(device, scene)
    assert "output_1_byte" in keys and "output_1_percent" not in keys
    device.set(function, "output_1_data_type", "3", confirm=True)
    device.set(scene, "output_1_send", "1")
    assert [
        row.value for row in device.fields(scene) if row.key == "output_1_blind"
    ] == ["1"]
    with pytest.raises(ModelError, match="not shown"):
        device.set(scene, "output_2_switch", "0")


def test_switching_off_asks_and_deletes_the_scenes() -> None:
    device, function = _scene_function()
    device.set(function, "function", "1")
    device.set(function, "output_1_data_type", "3")
    device.set(function, "output_1_text_1", "Rollo")
    with pytest.raises(ConfirmationRequired) as asked:
        device.set(function, "function", "0")
    assert asked.value.message(german=True).startswith("Durch das Ausschalten")
    assert device.children(function)
    device.set(function, "function", "0", confirm=True)
    assert device.children(function) == ()
    assert device.objects() == ()
    assert device.chain(function) and _chain(device, function)[0].strings == (
        "",
        "Ausgang 1",
        "Port 1",
        "",
        "",
    )
    assert _chain(device, function)[1].strings == ("", "Aus", "Off", "Ein", "On")
    device.set(function, "function", "1")
    device.delete(device.children(function)[0])
    device.set(function, "function", "0")


def test_scenes_can_be_added_while_the_function_is_off() -> None:
    device, function = _scene_function()
    device.add(function, SCENE)
    assert len(device.children(function)) == 1
    assert device.objects() == ()


def test_changing_a_data_type_resets_the_scenes() -> None:
    device, function = _scene_function()
    device.set(function, "function", "1")
    (scene,) = device.children(function)
    device.add(function, SCENE)
    device.set(scene, "output_1_send", "1")
    device.set(scene, "output_1_switch", "0")
    with pytest.raises(ConfirmationRequired) as asked:
        device.set(function, "output_1_data_type", "2")
    assert asked.value.parts[2:3] == ("Lichtszene 1",)
    assert asked.value.message().endswith("Change data type?")
    device.set(function, "output_1_data_type", "2", confirm=True)
    first = _chain(device, scene)[0]
    assert (first.bools[2], first.bools[3]) == (False, True)
    assert _chain(device, function)[1].strings == ("", "Auf", "Up", "Ab", "Down")
    output = next(
        item for item in device.objects() if item.name == "Lichtszenen-Ausgang 1"
    )
    assert (output.object_type, output.function) == (8, "Wertgeber, EIS 6")
    assert device.record(output.handle).params[8] == 0x9F + 1
    device.set(function, "output_2_data_type", "3")


def test_changing_a_value_type_keeps_sending() -> None:
    device, function = _scene_function()
    device.set(function, "function", "1")
    (scene,) = device.children(function)
    device.set(function, "output_1_data_type", "2")
    device.set(scene, "output_1_send", "1")
    device.set(scene, "output_1_percent", "40")
    with pytest.raises(ConfirmationRequired, match="Value type changing of output 1"):
        device.set(function, "output_1_value_type", "2")
    device.set(function, "output_1_value_type", "2", confirm=True)
    first = _chain(device, scene)[0]
    assert first.bools[2] and first.params[2] == 0


def test_value_output_texts_are_stored_padded() -> None:
    device, function = _scene_function()
    device.set(function, "function", "1")
    device.set(function, "output_1_data_type", "2")
    first = _chain(device, function)[0]
    assert first.strings[1:3] == (
        "Ausgang 1" + " " * 12 + "%",
        "Port 1" + " " * 15 + "%",
    )
    assert _value(device, function, "output_1_text_1") == "Ausgang 1       "
    device.set(function, "output_1_text_1", "Licht")
    assert _chain(device, function)[0].strings[1] == "Licht" + " " * 16 + "%"
    device.set(function, "output_1_value_type", "2")
    assert _chain(device, function)[0].strings[1:3] == (
        "Licht" + " " * 11,
        "Port 1" + " " * 10,
    )


def test_text_lengths() -> None:
    device, function = _scene_function()
    device.set(function, "function", "1")
    with pytest.raises(ModelError, match=re.escape("Text of the line is too long.")):
        device.set(function, "output_1_text_1", "x" * 17)
    with pytest.raises(ModelError, match="too long"):
        device.set(function, "output_1_on_1", "1234567")
    device.set(function, "output_1_on_1", "123456")
    with pytest.raises(ModelError, match="cannot be stored"):
        device.set(function, "output_1_on_2", "a\nb")
    with pytest.raises(ModelError, match="cannot be stored"):
        device.set(function, "output_1_on_2", "\u4e2d")
    scene = device.children(function)[0]
    device.set(scene, "text_1", "y" * 22)
    with pytest.raises(ModelError, match="too long"):
        device.set(scene, "text_1", "y" * 23)


def test_delay() -> None:
    device, function = _scene_function()
    device.set(function, "function", "1")
    device.set(function, "delay", "2.55")
    assert device.record(function).params[2] == 25
    assert _value(device, function, "delay") == "2.5"
    device.set(function, "delay", "25,5")
    assert device.record(function).params[2] == 255
    with pytest.raises(ModelError, match=re.escape("from 0 to 25.5")):
        device.set(function, "delay", "25.6")
    with pytest.raises(ModelError, match=re.escape("Enter a number.")):
        device.set(function, "delay", "lang")
    with pytest.raises(ModelError, match="Choose one"):
        device.set(function, "function", "2")
    with pytest.raises(ModelError, match="Choose one"):
        device.set(function, "function", "Ein")
    with pytest.raises(LkExtError, match="no field"):
        device.set(function, "missing", "1")


def test_scene_request_object() -> None:
    device, function = _scene_function()
    scene = device.add(function, SCENE)
    assert "polarity" not in _keys(device, scene)
    device.set(scene, "request", "1")
    assert _owned(device, scene) == [
        (0, "Lichtszene 1", "Lichtszenenabruf, EIS 1", 1, 0x10)
    ]
    assert [
        (choice.value, choice.text.en)
        for row in device.fields(scene)
        if row.key == "polarity"
        for choice in row.choices
    ] == [
        (0, "Inverted (object = 0: ON)"),
        (1, "Not inverted (object = 1: ON)"),
    ]
    device.set(scene, "name", "Abend")
    (request,) = [item for item in device.objects() if item.owner == scene]
    assert request.name == "Abend"
    assert (
        _chain(device, request.handle)[0].name
        == f"Next from Abend [Lichtszenenabruf, EIS 1] {request.handle}"
    )
    device.set(scene, "request", "0")
    assert device.objects() == ()


def test_logic_gate_defaults() -> None:
    device, folder = _logic_folder()
    assert device.record(folder).params[0] == 4
    gate = device.add(folder, GATE)
    record = device.record(gate)
    assert record.name == "Logikgatter"
    assert record.params == _params(p1=1, p4=1, p5=2, p7=1, p9=1, p10=1)
    children = [device.record(child) for child in device.children(gate)]
    assert [
        (child.name, child.params[0], child.params[3], child.params[4])
        for child in children
    ] == [
        ("Eingang", 1, 1, 1),
        ("Eingang", 2, 2, 1),
        ("Ausgang", 9, 1, 1),
    ]
    assert [
        (item.name, item.function, item.object_type) for item in device.objects()
    ] == [
        ("Eingang", "Logikgatter-Eingang", 1),
        ("Eingang", "Logikgatter-Eingang", 1),
        ("Ausgang", "Logikgatter-Ausgang", 1),
    ]
    output = device.objects()[2]
    assert output.flags == ObjectFlags(True, True, True, True, False, False)
    assert device.record(output.handle).params[:9] == (
        -10 + 2,
        0,
        0,
        2,
        0,
        2,
        0,
        1,
        0x1B,
    )
    assert _keys(device, gate) == ["name", "logic", "send"]
    assert _keys(device, children[0].handle) == ["behaviour", "name"]


def test_logic_gates_up_to_four() -> None:
    device, folder = _logic_folder()
    gates = [device.add(folder, GATE) for _ in range(4)]
    with pytest.raises(
        ModelError, match=re.escape("max. number of logic gates is reached")
    ):
        device.add(folder, GATE)
    device.delete(gates[1])
    assert len(device.objects()) == 9
    again = device.add(folder, GATE)
    assert device.record(again).params[0] == 2
    assert [item.number for item in device.objects()] == list(range(12))
    with pytest.raises(ModelError, match="longer than 33"):
        device.set(again, "name", "x" * 34)


def test_logic_gate_inputs() -> None:
    device, folder = _logic_folder()
    gate = device.add(folder, GATE)
    for _ in range(6):
        device.add(gate, INPUT)
    with pytest.raises(ModelError, match=re.escape("max. number of inputs is reached")):
        device.add(gate, INPUT)
    inputs = [
        child
        for child in device.children(gate)
        if device.record(child).record_type == INPUT
    ]
    assert [device.record(child).params[0] for child in inputs] == list(range(1, 9))
    output = device.children(gate)[2]
    assert device.deletable(output) is None
    with pytest.raises(LkExtError, match="cannot be deleted"):
        device.delete(output)
    for child in inputs[:-1]:
        device.delete(child)
    with pytest.raises(ModelError, match=re.escape("must have one input min.")):
        device.delete(inputs[-1])
    assert len(device.objects()) == 2
    with pytest.raises(LkExtError, match="cannot get a child"):
        device.add(gate, GATE)


def test_blocking_object_of_a_gate() -> None:
    device, folder = _logic_folder()
    gate = device.add(folder, GATE)
    device.element(gate).put(param(6), 1)
    device.set(gate, "name", "Sperre")
    assert _owned(device, gate) == [(3, "Sperre", "Sperrobjekt", 1, 0x19)]


def test_renaming_a_gate_input_renames_its_object() -> None:
    device, folder = _logic_folder()
    gate = device.add(folder, GATE)
    first = device.children(gate)[0]
    device.set(first, "name", "Fenster")
    item = next(item for item in device.objects() if item.owner == first)
    assert item.name == "Fenster"
    assert (
        _chain(device, item.handle)[0].name
        == f"Next from Fenster [Logikgatter-Eingang] {item.handle}"
    )
    device.set(first, "behaviour", "2")
    assert device.record(first).params[4] == 2


def test_links() -> None:
    device, folder = _logic_folder()
    device.add(folder, GATE)
    device.group_ids[0x0901] = 0x10005
    device.set_links(0, [0x0901, 0x0902, 0x0903])
    item = device.objects()[0]
    assert item.links == ((0x0901, True), (0x0902, False), (0x0903, False))
    parts = [device.record(item.handle), *_chain(device, item.handle)]
    assert [(part.params[13], part.params[14]) for part in parts] == [
        (0x10005, 0x0901),
        (0, 0x0902),
        (0, 0x0903),
    ]
    assert {part.name for part in parts[1:]} == {
        f"Next from Eingang [Logikgatter-Eingang] {item.handle}"
    }
    device.set_links(0, [0x0902])
    parts = [device.record(item.handle), *_chain(device, item.handle)]
    assert [part.params[14] for part in parts] == [0x0902, 0]
    assert parts[-1].next == 0
    device.set_links(0, [])
    assert device.objects()[0].links == ()
    with pytest.raises(LkExtError, match="Invalid group addresses"):
        device.set_links(0, [0x10000])
    with pytest.raises(LkExtError, match="Invalid group addresses"):
        device.set_links(0, [1, 1])
    with pytest.raises(LkExtError, match="No object with number 50"):
        device.set_links(50, [1])


def test_internal_links() -> None:
    owner = Record(
        10,
        "Symbol",
        RecordType.COM_OBJECT,
        2,
        1,
        11,
        _params(p4=3, p8=1, p15=7, p19=40),
        (False,) * 9 + (True,),
    )
    device = _device(
        owner, Record(11, "Next from Symbol [x] 10", RecordType.CONTINUATION, 10, 1)
    )
    (item,) = device.objects()
    assert (item.links, item.internal_links, item.internal_first) == (
        ((7, False),),
        (40,),
        True,
    )
    device.set_links(3, [8, 9])
    assert [part.params[18] for part in [device.record(10), *_chain(device, 10)]] == [
        40,
        0,
    ]


def test_object_parameters() -> None:
    device, folder = _logic_folder()
    device.add(folder, GATE)
    values = device.object_parameters()
    assert len(values) == 102
    assert [values[n] for n in range(4)] == [1, 1, 1, 0]


def test_set_internal_links() -> None:
    address = Record(20, "Ist-Temperatur", RecordType.INTERNAL_ADDRESS, 0, 1)
    device = _device(address)
    folder = device.create(MODULES.handle, RecordType.LOGIC_FOLDER)
    device.add(folder, GATE)
    device.set_links(0, [0x0901, 0x0902])
    device.set_internal_links(0, [20])
    item = device.objects()[0]
    assert (item.links, item.internal_links, item.internal_first) == (
        ((0x0901, False), (0x0902, False)),
        (20,),
        True,
    )
    assert device.record(item.handle).params[18] == 20
    device.set_links(0, [0x0903])
    assert device.objects()[0].internal_links == (20,)
    device.set_internal_links(0, [])
    item = device.objects()[0]
    assert (item.links, item.internal_links, item.internal_first) == (
        ((0x0903, True),),
        (),
        False,
    )
    for handles in ([20, 20], [SYSTEM.handle], [99]):
        with pytest.raises(LkExtError, match="Invalid internal group addresses"):
            device.set_internal_links(0, handles)


def test_set_flags() -> None:
    device, folder = _logic_folder()
    device.add(folder, GATE)
    flags = ObjectFlags(
        communication=False,
        read=True,
        write=False,
        transmit=True,
        update=True,
        status_request=True,
    )
    device.set_flags(0, flags)
    item = device.objects()[0]
    assert item.flags == flags
    assert device.record(item.handle).bools[2:8] == (
        True,
        False,
        True,
        True,
        False,
        True,
    )
    with pytest.raises(LkExtError, match="No object with number 50"):
        device.set_flags(50, flags)


def test_allocate_memory() -> None:
    device, folder = _logic_folder()
    assert device.allocate_memory(0, 2) == 0
    device.add(folder, GATE)
    ram = {device.record(item.handle).params[10] for item in device.objects()}
    assert device.allocate_memory(0, 2) == max(ram) + 1
    variable = Record(
        30, "Gatter1", RecordType.VARIABLE, 3, 1, params=_params(p8=4, p10=3, p11=1)
    )
    device = _device(variable)
    assert [device.allocate_memory(3, size) for size in (1, 2)] == [0, 5]
    assert device.allocate_memory(0, 8) == 0


def test_new_device() -> None:
    with pytest.raises(ModelError, match="record type 109"):
        new_device(0x60001, datetime(2026, 12, 20), classes={})
    device = new_device(0x60001, datetime(2026, 12, 20, 21, 35, 59), b"S0")
    stream = device.stream()
    assert dict(stream.version)["SW-Created-Date"] == "20/12/2026 21:35:59"
    assert dict(stream.header or ())["CompilerFile"] == "SmartSensor393217.cmp"
    system, folder = device.roots()
    record = device.record(system)
    assert (record.handle, record.system, record.params[3]) == (1, 1, 0x60001)
    assert device.record(folder).record_type == RecordType.INTERNAL_ADDRESS_FOLDER
    assert sorted(item.number for item in device.objects()) == list(range(27))


def test_labels() -> None:
    texts = labels()
    assert texts["Lightscene function"] == "Lichtszenen-Funktion"
    assert texts["Output {n}"] == "Ausgang {n}"
    assert (
        texts["Max. number of lightscenes is reached."]
        == "Maximale Anzahl an Lichtszenen ist erreicht."
    )
    assert texts["Change data type?"] == "Soll der Datentyp geändert werden?"
    assert texts["Enter a value from {minimum} to {maximum}."].startswith("Bitte")
    assert texts["Logicgate input add"] == "Logikgatter-Eingang hinzufügen"
    modules = (iop_system, display, iopfkt, ts, rtr, sz, vk)
    assert len(CLASSES) == sum(len(module.CLASSES) for module in modules)
    roles = {cls.record_type: cls.role for cls in CLASSES.values() if cls.role}
    assert set(roles) == {
        *range(RecordType.BUTTON_NONE, RecordType.BUTTON_CONTROLLER + 1),
        *range(RecordType.ROCKER_NONE, RecordType.ROCKER_UNIVERSAL_VALUE + 1),
        *(cls.record_type for cls in iopfkt.CLASSES),
    }
    assert roles[RecordType.ALARM_MESSAGE] == "alarm"


def _original_project() -> zipfile.ZipFile:
    if not PROJECT.is_file():
        pytest.skip("Optional original LkExt project is not installed")
    return zipfile.ZipFile(PROJECT)


def _blob_name(device: int) -> str:
    return f"P-044D/BinaryData/P-044D-0_DI-{device}_244.5FInfo.dat"


def _original_device(project: zipfile.ZipFile, device: int) -> Device:
    stream = read_blob(project.read(_blob_name(device))).stream
    assert stream is not None
    return Device.read(stream)


def _normalized(device: Device, handle: int) -> list[tuple[object, ...]]:
    """The records of an element without their handles."""
    parts = [device.record(handle), *_chain(device, handle)]
    return [
        (
            part.name.replace(str(handle), "#"),
            part.record_type,
            part.params,
            part.bools,
            part.strings,
        )
        for part in parts
    ]


def _project_device(root: ET.Element, device: int) -> ET.Element:
    return next(
        element
        for element in root.iterfind(".//{*}DeviceInstance")
        if element.get("Id") == f"P-044D-0_DI-{device}"
    )


def _application(
    project: zipfile.ZipFile,
) -> tuple[dict[tuple[int, int], int], dict[int, int]]:
    """The ComObjectRef tags by (object number, object type) and the ids of the parameters
    ``Objekt N`` by N."""
    sizes = {
        "1 Bit": 1,
        "2 Bit": 2,
        "4 Bit": 4,
        "1 Byte": 8,
        "2 Bytes": 9,
        "3 Bytes": 10,
    }
    sizes |= {"4 Bytes": 11, "10 Bytes": 14, "14 Bytes": 15}
    root = ET.fromstring(project.read(APPLICATION))
    object_sizes = {
        element.get("Id"): sizes[element.get("ObjectSize", "")]
        for element in root.iterfind(".//{*}ComObject")
    }
    refs: dict[tuple[int, int], int] = {}
    for element in root.iterfind(".//{*}ComObjectRef"):
        ref_id = element.get("RefId", "")
        number = int(ref_id.rsplit("_O-", 1)[1])
        size = element.get("ObjectSize")
        refs[number, sizes[size] if size else object_sizes[ref_id]] = int(
            element.get("Tag", "")
        )
    parameters: dict[int, int] = {}
    for element in root.iterfind(".//{*}Parameter"):
        match = re.fullmatch(r"Objekt (\d+)", element.get("Name", ""))
        if match:
            parameters[int(match.group(1))] = int(
                element.get("Id", "").rsplit("_P-", 1)[1]
            )
    return refs, parameters


def test_original_devices_write_back_unchanged() -> None:
    with _original_project() as project:
        for device_number in (EDITED_DEVICE, *FRESH_DEVICES):
            data = project.read(_blob_name(device_number))
            blob = read_blob(data)
            assert blob.stream is not None
            device = Device.read(blob.stream)
            assert write_blob(replace(blob, stream=device.stream())) == data


def test_original_scene_function_defaults() -> None:
    with _original_project() as project:
        original = _original_device(project, FRESH_DEVICES[0])
    (handle,) = (
        h
        for h, record in original.records().items()
        if record.record_type == RecordType.SCENE_FUNCTION
    )
    device, function = _scene_function()
    assert _normalized(device, function) == _normalized(original, handle)


def test_original_scenes_match_the_same_edits() -> None:
    with _original_project() as project:
        edited = _original_device(project, EDITED_DEVICE)
        device = _original_device(project, FRESH_DEVICES[0])
    records = edited.records()
    (function,) = (
        h
        for h, record in records.items()
        if record.record_type == RecordType.SCENE_FUNCTION
    )
    originals = sorted(
        edited.children(function), key=lambda handle: records[handle].params[0]
    )
    assert originals
    for original in originals:
        scene = device.add(function, SCENE)
        record = records[original]
        device.set(scene, "name", record.name)
        device.set(scene, "text_1", record.strings[3])
        device.set(scene, "text_2", record.strings[4])
        for n, part in enumerate(_chain(edited, original), 1):
            if part.bools[2]:
                device.set(scene, f"output_{n}_send", "1")
        assert _normalized(device, scene) == _normalized(edited, original)
        assert device.record(scene).parent == record.parent


def test_original_objects_match_the_project() -> None:
    flags = ("Communication", "Read", "Write", "Transmit", "Update")
    defaults = {
        "Communication": True,
        "Read": False,
        "Write": True,
        "Transmit": True,
        "Update": False,
    }
    with _original_project() as project:
        root = ET.fromstring(project.read("P-044D/0.xml"))
        _, parameters = _application(project)
        addresses = {
            element.get("Id", "").rsplit("_", 1)[1]: int(element.get("Address", ""))
            for element in root.iterfind(".//{*}GroupAddress")
        }
        for device_number in (EDITED_DEVICE, *FRESH_DEVICES):
            device = _original_device(project, device_number)
            instance = _project_device(root, device_number)
            refs = {
                int(element.get("RefId", "").split("_")[0][2:]): element
                for element in instance.iterfind(".//{*}ComObjectInstanceRef")
            }
            for item in device.objects():
                ref = refs[item.number]
                assert ref.get("RefId", "").endswith(
                    f"_R-{device.object_refs[item.number, item.object_type]}"
                )
                for name in flags:
                    expected = ref.get(
                        f"{name}Flag", "Enabled" if defaults[name] else "Disabled"
                    )
                    assert getattr(item.flags, name.lower()) == (expected == "Enabled")
                links = [addresses[link] for link in ref.get("Links", "").split()]
                assert item.links == tuple(
                    (address, index == 0) for index, address in enumerate(links)
                )
            values = {
                int(element.get("RefId", "").split("_P-")[1].split("_")[0]): int(
                    element.get("Value", "")
                )
                for element in instance.iterfind(".//{*}ParameterInstanceRef")
            }
            for number, value in device.object_parameters().items():
                assert values.get(parameters[number], 0) == value


def test_original_new_objects_match_the_plugin() -> None:
    with _original_project() as project:
        edited = _original_device(project, EDITED_DEVICE)
        device = _original_device(project, FRESH_DEVICES[0])
        refs, parameters = _application(project)
    device.object_refs = refs
    device.object_parameter_ids = parameters
    (folder,) = (
        h
        for h, record in device.records().items()
        if record.record_type == RecordType.LOGIC_FOLDER
    )
    device.add(folder, GATE)
    created = {item.number: item for item in device.objects() if item.number >= 27}
    plugin = {item.number: item for item in edited.objects()}
    columns = (2, 3, 4, 6, 7, 9, 10, 11, 12, 15, 16, 17, 18)
    for number, item in created.items():
        mine, theirs = device.record(item.handle), edited.record(plugin[number].handle)
        assert [mine.params[column] for column in columns] == [
            theirs.params[column] for column in columns
        ]
        assert [part.params for part in _chain(device, item.handle)] == [
            part.params for part in _chain(edited, theirs.handle)
        ]
    assert sorted(created) == [27, 28, 29]


def test_original_links_write_back_unchanged() -> None:
    with _original_project() as project:
        device = _original_device(project, EDITED_DEVICE)
    before = device.stream()
    for item in device.objects():
        device.set_links(item.number, [address for address, _ in item.links])
        device.set_internal_links(item.number, item.internal_links)
        device.set_flags(item.number, item.flags)
    assert device.stream() == before


def test_original_devices_are_up_to_date() -> None:
    with _original_project() as project:
        devices = [
            _original_device(project, number)
            for number in (EDITED_DEVICE, *FRESH_DEVICES)
        ]
    for device in devices:
        before = device.stream()
        for handle in list(device.records()):
            device.update(handle)
        assert device.stream() == before
