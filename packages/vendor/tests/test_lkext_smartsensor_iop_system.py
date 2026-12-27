"""The system part of the SmartSensor configuration model (system, room control unit, heating
timer, room temperature measurement, call system, folders, memory records, internal group
addresses) and the data of a new device.

The original data (a project with fresh and configured SmartSensor devices, and the plug-in's
character set file) is optional local test data.
"""

import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime

import pytest

from packages.vendor.tests.lkext_blob_support import ORIGINALS, PROJECT
from xknxeditor.vendor.lkext import (
    Blob,
    DBStream,
    Record,
    RecordType,
    read_blob,
    read_stream,
    write_blob,
    write_stream,
)
from xknxeditor.vendor.lkext.smartsensor import catalog, defaults
from xknxeditor.vendor.lkext.smartsensor.catalog import iop_system, sz, vk
from xknxeditor.vendor.lkext.smartsensor.model import (
    Device,
    ElementClass,
    ModelError,
    ObjectSpec,
    Text,
    new_device,
)

APPLICATION = "M-0008/M-0008_A-5012-01-E37C-O00F4.xml"
CHARSET = ORIGINALS / "plugin_ets3_3v00/app/8/LkExt/SmartSensor/CharacterSet"
FRESH_DEVICES = (10, 11, 12, 13)
EDITED_DEVICE = 9
DEVICE_ID = 0x6000A
CREATED = datetime(2026, 12, 20, 21, 35, 59)
CLASSES = {
    cls.record_type: cls for module in (iop_system, sz, vk) for cls in module.CLASSES
}
SYSTEM = Record(1, "SmartSensor 501201", RecordType.SYSTEM, 0, 1)
MEMORY = (RecordType.REGISTER, RecordType.MEMORY_TIMER, RecordType.VARIABLE)
FOREIGN = (
    RecordType.DISPLAY,
    RecordType.DEVICE_ROCKERS,
    RecordType.CONTROLLER_FUNCTION,
    RecordType.CONTROLLER_SETPOINTS,
    RecordType.CONTROLLER_FUNCTIONALITY,
    RecordType.CONTROLLER_OUTPUT_STATUS,
)
# Params that hold the handle of another record: the function of a key or rocker.
HANDLE_PARAMS = {RecordType.BUTTON: 2, RecordType.ROCKER: 2}


def _loaded(*records: Record) -> Device:
    return Device.read(
        DBStream(version=(("Application", "0x5012"),), header=None, records=records),
        CLASSES,
    )


def _element(record_type: int) -> tuple[Device, int]:
    """A new element of this type; every type but the system below a system."""
    if record_type == RecordType.SYSTEM:
        device = _loaded()
        return device, device.create(0, record_type)
    device = _loaded(SYSTEM)
    return device, device.create(SYSTEM.handle, record_type)


def _keys(device: Device, handle: int) -> list[str]:
    return [row.key for row in device.fields(handle)]


def _objects(device: Device, owner: int) -> list[tuple[int, str, str, int]]:
    return [
        (item.number, item.name, item.function, item.object_type)
        for item in device.objects()
        if item.owner == owner
    ]


def _of_type(device: Device, record_type: int) -> list[Record]:
    return [
        record
        for record in device.records().values()
        if record.record_type == record_type
    ]


def _stub(record_type: int, *idents: tuple[int, int]) -> ElementClass:
    """A class of another module whose elements own objects of these idents and types."""
    specs = [
        ObjectSpec(ident, object_type, None, Text("", ""), (1, 1, 0, 1, 0, 0), 0)
        for ident, object_type in idents
    ]
    return ElementClass(
        record_type, Text("Stub", "Stub"), objects=lambda element: specs
    )


def _stubs(**idents: tuple[tuple[int, int], ...]) -> dict[int, ElementClass]:
    return {
        record_type: _stub(record_type, *idents.get(record_type.name, ()))
        for record_type in FOREIGN
    }


def _new_device(classes: Mapping[int, ElementClass]) -> Device:
    device = Device.read(defaults.new_stream(DEVICE_ID, CREATED), classes)
    defaults.build_tree(device, DEVICE_ID)
    return device


def _types(device: Device, handles: tuple[int, ...]) -> list[int]:
    return [device.record(handle).record_type for handle in handles]


def test_system_rows_follow_the_alarm_settings() -> None:
    device, system = _element(RecordType.SYSTEM)
    record = device.record(system)
    assert (record.params[0], record.params[4], record.params[6]) == (1, -1, 255)
    assert record.bools[4]
    assert _keys(device, system) == ["alarm"]
    assert [choice.value for choice in device.fields(system)[0].choices] == [1, 0]
    device.set(system, "alarm", "1")
    assert _keys(device, system) == ["alarm", "data_format", "switching_value", "reset"]
    device.set(system, "data_format", "1")
    assert _keys(device, system) == ["alarm", "data_format", "value", "reset"]
    device.set(system, "reset", "1")
    assert _keys(device, system) == [
        "alarm",
        "data_format",
        "value_with_reset",
        "reset",
    ]
    with pytest.raises(ModelError, match="from 1 to 255"):
        device.set(system, "value_with_reset", "0")
    device.set(system, "value_with_reset", "7")
    assert device.record(system).params[6] == 7
    with pytest.raises(ModelError, match="not shown"):
        device.set(system, "value", "0")


def test_alarm_object_follows_the_data_format() -> None:
    device, system = _element(RecordType.SYSTEM)
    assert _objects(device, system) == []
    device.set(system, "alarm", "1")
    assert _objects(device, system) == [(0, "Alarmmeldung", "Schalten, EIS 1", 1)]
    (item,) = device.objects()
    assert device.record(item.handle).params[0] == -1000
    assert (item.flags.transmit, item.flags.write, item.flags.read) == (
        True,
        True,
        False,
    )
    device.set(system, "data_format", "1")
    assert _objects(device, system) == [(0, "Alarmmeldung", "Wert, EIS 6", 8)]
    device.set(system, "alarm", "0")
    assert _objects(device, system) == []
    assert list(device.records()) == [system]


def test_reset_starts_the_value_at_255() -> None:
    device, system = _element(RecordType.SYSTEM)
    device.set(system, "alarm", "1")
    device.set(system, "data_format", "1")
    device.set(system, "value", "0")
    device.set(system, "reset", "1")
    assert device.value(system, "value_with_reset") == "255"
    device.set(system, "value_with_reset", "9")
    device.set(system, "reset", "0")
    device.set(system, "reset", "1")
    assert device.value(system, "value_with_reset") == "9"


def test_room_controller() -> None:
    device, unit = _element(RecordType.ROOM_CONTROL_UNIT)
    record = device.record(unit)
    assert record.params[:5] == (2, 0, 0, 0, 1)
    assert record.params[5:17] == (1, 2, 10, 10) * 3
    assert record.bools[3:6] == (False, False, True)
    keys = _keys(device, unit)
    assert keys[:6] == [
        "date",
        "time",
        "signal_1_tone_level",
        "signal_1_volume",
        "signal_1_tone_duration",
        "signal_1_tone_pause",
    ]
    assert len(keys) == 14
    device.set(unit, "time", "0")
    assert _keys(device, unit)[2] == "am_pm"
    rows = {row.key: row for row in device.fields(unit)}
    assert rows["signal_3_volume"].caption is not None
    assert rows["signal_3_volume"].caption.de == "Signal 3"
    assert device.value(unit, "signal_2_tone_duration") == "1"
    device.set(unit, "signal_2_tone_pause", "0,35")
    assert device.record(unit).params[12] == 4
    assert device.value(unit, "signal_2_tone_pause") == "0.4"
    with pytest.raises(ModelError, match=re.escape("from 0.3 to 25.5")):
        device.set(unit, "signal_1_tone_duration", "0.2")
    assert _objects(device, unit) == [
        (0, "Zeitsignal", "Zeit, EIS 3", 10),
        (1, "Datum", "Datum, EIS 4", 10),
    ]
    time_signal = device.objects()[0]
    assert time_signal.flags.status_request
    assert not time_signal.flags.update
    assert [device.record(item.handle).params[10] for item in device.objects()] == [
        0,
        3,
    ]


def test_date_and_time_request_object() -> None:
    bools = (False,) * 4 + (True,) + (False,) * 5
    unit = Record(2, "Raumbediengerät", RecordType.ROOM_CONTROL_UNIT, 1, 1, bools=bools)
    device = _loaded(SYSTEM, unit)
    device.set(unit.handle, "date", "3")
    assert _objects(device, unit.handle) == [
        (0, "Zeitsignal", "Zeit, EIS 3", 10),
        (1, "Datum", "Datum, EIS 4", 10),
        (2, "Anfordern Datum/Uhrzeit", "Raumbediengerät", 1),
    ]


def test_room_temperature_measurement() -> None:
    device, measurement = _element(RecordType.ROOM_TEMPERATURE)
    assert device.record(measurement).params[:9] == (3, 0, 0, 4, 0, 0, 0, 3, 15)
    assert _keys(device, measurement) == [
        "registration",
        "adjustment_internal",
        "send_on_change",
        "cyclical_sending",
    ]
    assert _objects(device, measurement) == [
        (0, "Ist-Temperatur", "Temperaturwert, EIS 5", 9)
    ]
    device.set(measurement, "registration", "1")
    assert _keys(device, measurement) == [
        "registration",
        "adjustment_external",
        "request_time",
        "send_on_change",
        "cyclical_sending",
    ]
    assert [item.name for item in device.objects()] == [
        "Ist-Temperatur",
        "Externer Temp.-Fuehler",
    ]
    device.set(measurement, "registration", "2")
    assert _keys(device, measurement)[:5] == [
        "registration",
        "ratio",
        "adjustment_internal",
        "adjustment_external",
        "request_time",
    ]
    (ratio,) = (row for row in device.fields(measurement) if row.key == "ratio")
    assert ratio.value == "4"
    assert ratio.choices[4].text.de == "50% zu 50%"
    device.set(measurement, "adjustment_internal", "-128")
    assert device.record(measurement).params[4] == -128
    with pytest.raises(ModelError, match="from -128 to 127"):
        device.set(measurement, "adjustment_external", "128")
    device.set(measurement, "registration", "0")
    assert len(device.objects()) == 1


def test_call_system_and_its_messages() -> None:
    device, call_system = _element(RecordType.CALL_SYSTEM)
    assert device.record(call_system).params[:5] == (6, 0, 0, 1, 1)
    assert _keys(device, call_system) == ["lcd_illumination", "acoustic_signal"]
    assert _objects(device, call_system) == [
        (0, "Rufsystem", "Meldungsnummer, EIS 6", 8),
        (1, "Rufsystem", "Text, EIS 15", 15),
    ]
    assert not device.objects()[0].flags.transmit
    messages = device.children(call_system)
    assert len(messages) == iop_system.MESSAGE_COUNT
    for number, message in enumerate(messages, 1):
        record = device.record(message)
        (part,) = device.chain(message)
        assert (record.name, record.params[0]) == ("Meldung", number)
        assert record.strings[1:] == ("Zeile 1", "Zeile 2", "Zeile 3", "Zeile 4")
        assert device.record(part).strings[1:] == (
            "Line 1",
            "Line 2",
            "Line 3",
            "Line 4",
        )
        assert device.record(part).name == f"Next from Meldung {number} {message}"
    assert _keys(device, messages[0]) == [
        *(f"language_1_line_{n}" for n in range(1, 5)),
        *(f"language_2_line_{n}" for n in range(1, 5)),
    ]
    device.set(messages[2], "language_2_line_4", "x" * 22)
    assert device.record(device.chain(messages[2])[0]).strings[4] == "x" * 22
    with pytest.raises(ModelError, match="longer than 22"):
        device.set(messages[2], "language_1_line_1", "x" * 23)


def test_message_takes_the_lowest_free_number() -> None:
    device, call_system = _element(RecordType.CALL_SYSTEM)
    device.remove(device.children(call_system)[1])
    message = device.create(call_system, RecordType.CALL_SYSTEM_MESSAGE)
    assert device.record(message).params[0] == 2


def test_heating_timer() -> None:
    device, timer = _element(RecordType.HEATING_CLOCK)
    assert len(device.chain(timer)) == 2
    assert device.record(timer).params[2] == 1
    assert _keys(device, timer) == ["heating_timer"]
    assert _objects(device, timer) == []
    device.set(timer, "heating_timer", "1")
    assert _keys(device, timer) == ["heating_timer", "block"]
    assert _objects(device, timer) == [(0, "Betriebsmodus, KONNEX", "", 8)]
    device.set(timer, "block", "1")
    assert _keys(device, timer) == ["heating_timer", "block", "polarity"]
    assert _objects(device, timer) == [
        (0, "Betriebsmodus, KONNEX", "", 8),
        (1, "Heizungsuhr deaktivieren", "", 1),
    ]
    device.set(timer, "heating_timer", "0")
    assert _objects(device, timer) == []


@pytest.mark.parametrize(
    ("record_type", "name", "position"),
    [
        (RecordType.SOFTWARE_MODULE_FOLDER, "Software-Module", 40),
        (RecordType.HARDWARE_MODULE_FOLDER, "e2i-Module", 45),
    ],
)
def test_folders(record_type: int, name: str, position: int) -> None:
    device, folder = _element(record_type)
    record = device.record(folder)
    assert (record.name, record.params[0]) == (name, position)
    assert device.fields(folder) == ()


def test_new_stream() -> None:
    stream = defaults.new_stream(DEVICE_ID, CREATED, b"S0\r\nS9")
    assert stream.version == (
        ("Application", "0x5012"),
        ("Version", "SX Version: 1. 6 Typ:ECON/Smartsensor"),
        ("SW-Created-Version", "3.0.1.1"),
        ("SW-Created-Date", "20/12/2026 21:35:59"),
        (
            "SW-Name",
            r"C:\Program Files (x86)\Ets3PlugIn\Ets3LkExt\8\LkExt\x008_rbg.exe",
        ),
        ("SW-Version", "3.0.1.1"),
    )
    assert stream.header == (
        ("fCompilerDataExtern", "0"),
        ("CompilerFile", "SmartSensor393226.cmp"),
    )
    assert [(section.tag, section.body) for section in stream.sections] == [
        ("Image", b"\r\n\r\n"),
        ("CompData", b"\r\n\r\n"),
        ("CharSet", b"\r\nS0\r\nS9\r\n"),
    ]
    assert read_stream(write_stream(stream)) == stream


def test_build_tree() -> None:
    device = _new_device(CLASSES | _stubs())
    system, folder = device.roots()
    assert _types(device, (system, folder)) == [
        RecordType.SYSTEM,
        RecordType.INTERNAL_ADDRESS_FOLDER,
    ]
    assert (device.record(system).name, device.record(system).params[3]) == (
        "SmartSensor 501201",
        DEVICE_ID,
    )
    unit, software = device.children(system)
    assert _types(device, device.children(unit)) == [
        RecordType.DISPLAY,
        RecordType.DEVICE_ROCKERS,
        RecordType.ROOM_TEMPERATURE,
        RecordType.SCENE_FUNCTION,
        RecordType.CALL_SYSTEM,
    ]
    controller, logic = device.children(software)
    assert _types(device, (controller, logic)) == [
        RecordType.CONTROLLER_FUNCTION,
        RecordType.LOGIC_FOLDER,
    ]
    assert _types(device, device.children(controller)) == [
        RecordType.CONTROLLER_SETPOINTS,
        RecordType.CONTROLLER_FUNCTIONALITY,
        RecordType.CONTROLLER_OUTPUT_STATUS,
    ]
    counts = {
        (owner, record_type): sum(
            record.parent == owner for record in _of_type(device, record_type)
        )
        for owner in (unit, controller, logic)
        for record_type in MEMORY
    }
    assert counts == {
        (unit, RecordType.REGISTER): 63,
        (unit, RecordType.MEMORY_TIMER): 12,
        (unit, RecordType.VARIABLE): 21,
        (controller, RecordType.REGISTER): 0,
        (controller, RecordType.MEMORY_TIMER): 12,
        (controller, RecordType.VARIABLE): 26,
        (logic, RecordType.REGISTER): 0,
        (logic, RecordType.MEMORY_TIMER): 0,
        (logic, RecordType.VARIABLE): 4,
    }
    assert _of_type(device, RecordType.INTERNAL_ADDRESS) == []


def test_memory_records_take_the_first_free_position_of_their_area() -> None:
    device = _new_device(CLASSES | _stubs())
    variable = _of_type(device, RecordType.VARIABLE)[0]
    # The time signal and date objects of the room control unit take bytes 0 to 5.
    assert (variable.name, variable.params[3], variable.params[7]) == (
        "externe Temperatur",
        0,
        2,
    )
    assert (variable.params[9], variable.params[10]) == (0, 6)
    assert variable.params[13:16] == (3, 4, 1)
    registers = _of_type(device, RecordType.REGISTER)
    assert (registers[0].params[9], registers[0].params[10]) == (4, 0)
    assert (registers[1].name, registers[1].params[10], registers[1].params[15]) == (
        "Slave-Adresse",
        131,
        3,
    )
    assert [n for n, value in enumerate(registers[1].bools) if value] == [3, 5, 6]
    area_3 = [
        record.params[10]
        for record in device.records().values()
        if record.record_type in MEMORY and record.params[9] == 3
    ]
    assert area_3 == sorted(area_3)
    assert area_3[:3] == [0, 8, 16]
    temperature = next(
        item for item in device.objects() if item.name == "Ist-Temperatur"
    )
    timers = _of_type(device, RecordType.MEMORY_TIMER)
    assert device.record(temperature.handle).params[10] == timers[11].params[10] + 2
    assert [timer.params[14] for timer in timers[9:13]] == [19, 19, 4, 12]


def test_internal_addresses_link_their_objects() -> None:
    stubs = _stubs(
        DISPLAY=((0x37, 1),),
        CONTROLLER_FUNCTION=((0x8F, 9),),
        CONTROLLER_OUTPUT_STATUS=((0x58, 8), (0x5A, 1)),
    )
    device = _new_device(CLASSES | stubs)
    addresses = _of_type(device, RecordType.INTERNAL_ADDRESS)
    assert [
        (record.name, record.params[0], record.params[9], record.params[10])
        for record in addresses
    ] == [("Ist-Temperatur", 1, 0x8001, 8), ("Meldung Heizen", 3, 0x8003, 0)]
    first, third = (record.handle for record in addresses)
    assert {record.parent for record in addresses} == {device.roots()[1]}
    linked = {
        device.record(item.handle).params[8]: (item.internal_links, item.internal_first)
        for item in device.objects()
        if item.internal_links
    }
    assert linked == {
        0x48: ((first,), True),
        0x8F: ((first,), True),
        0x5A: ((third,), True),
        0x37: ((third,), True),
    }


def test_build_tree_needs_the_classes_of_the_other_modules() -> None:
    with pytest.raises(ModelError, match="record type 6332"):
        _new_device(CLASSES)


def test_labels() -> None:
    texts = catalog.labels()
    assert texts["Alarm function after pulling off the user module"] == (
        "Alarmfunktion nach Abziehen des Anwendermoduls"
    )
    assert texts["Enabled"] == "Freigegeben"
    assert texts["Tone duration (0,3..25,5) * 1 sec"] == "Tondauer (0,3..25,5) * 1 sek"
    assert texts["Signal {n}"] == "Signal {n}"
    assert texts["Line 4"] == "Zeile 4"
    assert texts["Language 2"] == "Sprache 2"
    assert texts["90% to 10%"] == "90% zu 10%"


def _original_project() -> zipfile.ZipFile:
    if not PROJECT.is_file():
        pytest.skip("Optional original LkExt project is not installed")
    return zipfile.ZipFile(PROJECT)


def _blob_name(device: int) -> str:
    return f"P-044D/BinaryData/P-044D-0_DI-{device}_244.5FInfo.dat"


def _original_blob(project: zipfile.ZipFile, device: int) -> Blob:
    return read_blob(project.read(_blob_name(device)))


def _original_device(project: zipfile.ZipFile, device: int) -> Device:
    stream = _original_blob(project, device).stream
    assert stream is not None
    return Device.read(stream, CLASSES)


def _application(
    project: zipfile.ZipFile,
) -> tuple[dict[tuple[int, int], int], dict[int, int]]:
    """The ComObjectRef tags by (object number, object type) and the ids of the parameters
    ``Objekt N`` by N."""
    sizes = {"1 Bit": 1, "2 Bit": 2, "4 Bit": 4, "1 Byte": 8, "2 Bytes": 9}
    sizes |= {"3 Bytes": 10, "4 Bytes": 11, "10 Bytes": 14, "14 Bytes": 15}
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
        object_type = sizes[size] if size else object_sizes[ref_id]
        refs[number, object_type] = int(element.get("Tag", ""))
    parameters: dict[int, int] = {}
    for element in root.iterfind(".//{*}Parameter"):
        match = re.fullmatch(r"Objekt (\d+)", element.get("Name", ""))
        if match:
            parameter_id = element.get("Id", "").rsplit("_P-", 1)[1]
            parameters[int(match.group(1))] = int(parameter_id)
    return refs, parameters


def _normalized(device: Device) -> dict[tuple[object, ...], tuple[object, ...]]:
    """The records by their place in the tree (parent, type and rank among the siblings of
    that type; a continuation record by its owner and index), with the handles in them
    replaced by places. Left out are String2 of the system (a text like '01.01.001' that
    differs between the devices of the project) and two values of the first continuation
    record of the controller, which the plug-in leaves uninitialized."""
    records = device.records()
    places: dict[int, tuple[object, ...]] = {}

    def place(handle: int) -> tuple[object, ...]:
        if handle not in places:
            record = records[handle]
            if record.record_type == RecordType.CONTINUATION:
                owner = record.parent
                places[handle] = (place(owner), device.chain(owner).index(handle))
            else:
                siblings = sorted(
                    other.handle
                    for other in records.values()
                    if other.parent == record.parent
                    and other.record_type == record.record_type
                    and other.handle != other.parent
                )
                parent = place(record.parent) if record.parent in records else ()
                places[handle] = (parent, record.record_type, siblings.index(handle))
        return places[handle]

    normalized: dict[tuple[object, ...], tuple[object, ...]] = {}
    for handle, record in records.items():
        params: list[object] = list(record.params)
        strings = record.strings
        linked = record.record_type in (RecordType.COM_OBJECT, RecordType.CONTINUATION)
        if linked and record.params[18]:
            params[18] = place(record.params[18])
        if record.record_type in HANDLE_PARAMS:
            index = HANDLE_PARAMS[record.record_type]
            params[index] = place(record.params[index])
        if record.record_type == RecordType.SYSTEM:
            strings = (strings[0], "", *strings[2:])
        name = record.name
        if record.record_type == RecordType.CONTINUATION:
            name = name.removesuffix(f" {record.parent}")
            owner = records[record.parent]
            if (
                owner.record_type == RecordType.CONTROLLER_FUNCTION
                and device.chain(owner.handle).index(handle) == 0
            ):
                params[11:13] = [0, 0]
        normalized[place(handle)] = (
            name,
            place(record.system),
            tuple(params),
            record.bools,
            strings,
        )
    return normalized


def _rebuilt(project: zipfile.ZipFile, number: int) -> tuple[Device, Device]:
    """An original fresh device and a new one with the same id, built with every class and
    the ids of the product data."""
    stream = _original_blob(project, number).stream
    assert stream is not None
    refs, parameters = _application(project)
    device_id = _original_blob(project, number).device_id
    device = new_device(
        device_id, CREATED, object_refs=refs, object_parameter_ids=parameters
    )
    return Device.read(stream), device


def test_original_default_tree() -> None:
    with _original_project() as project:
        rebuilt = [_rebuilt(project, number) for number in FRESH_DEVICES]
    for original, device in rebuilt:
        mine, theirs = _normalized(device), _normalized(original)
        assert mine.keys() == theirs.keys()
        assert [place for place in theirs if mine[place] != theirs[place]] == []


def test_original_memory_records() -> None:
    def pool(device: Device) -> list[tuple[object, ...]]:
        return [
            (
                device.record(record.parent).record_type,
                record.record_type,
                record.name,
                record.params,
                record.bools,
            )
            for record in sorted(device.records().values(), key=lambda r: r.handle)
            if record.record_type in MEMORY
        ]

    with _original_project() as project:
        original, device = _rebuilt(project, FRESH_DEVICES[0])
    assert pool(device) == pool(original)


def test_original_objects_match_the_project() -> None:
    flags = ("Communication", "Read", "Write", "Transmit", "Update")
    enabled = {"Communication", "Write", "Transmit"}
    with _original_project() as project:
        root = ET.fromstring(project.read("P-044D/0.xml"))
        _, parameters = _application(project)
        _, device = _rebuilt(project, FRESH_DEVICES[0])
    instance = next(
        element
        for element in root.iterfind(".//{*}DeviceInstance")
        if element.get("Id") == f"P-044D-0_DI-{FRESH_DEVICES[0]}"
    )
    project_refs = {
        int(element.get("RefId", "").split("_")[0][2:]): element
        for element in instance.iterfind(".//{*}ComObjectInstanceRef")
    }
    objects = device.objects()
    assert objects
    for item in objects:
        ref = project_refs[item.number]
        record = device.record(item.handle)
        assert ref.get("RefId", "").endswith(f"_R-{record.params[9] - 0x20000}")
        for name in flags:
            default = "Enabled" if name in enabled else "Disabled"
            expected = ref.get(f"{name}Flag", default) == "Enabled"
            assert getattr(item.flags, name.lower()) == expected, (item.number, name)
    values = {
        int(element.get("RefId", "").split("_P-")[1].split("_")[0]): int(
            element.get("Value", "")
        )
        for element in instance.iterfind(".//{*}ParameterInstanceRef")
    }
    for number, value in device.object_parameters().items():
        assert values.get(parameters[number], 0) == value, number


def test_original_stream_lines_and_sections() -> None:
    charset_file = CHARSET / "CharsetSmartSensor.ezs"
    if not charset_file.is_file():
        pytest.skip("Optional plug-in character set file is not installed")
    charset = charset_file.read_bytes()
    with _original_project() as project:
        blobs = [_original_blob(project, number) for number in FRESH_DEVICES]
    for blob in blobs:
        assert blob.stream is not None
        created = datetime.strptime(
            dict(blob.stream.version)["SW-Created-Date"], "%d/%m/%Y %H:%M:%S"
        )
        stream = defaults.new_stream(blob.device_id, created, charset)
        assert stream == replace(blob.stream, records=())


def test_original_devices_write_back_unchanged_with_these_classes() -> None:
    own = {cls.record_type for cls in iop_system.CLASSES}
    with _original_project() as project:
        for number in (EDITED_DEVICE, *FRESH_DEVICES):
            data = project.read(_blob_name(number))
            blob = read_blob(data)
            assert blob.stream is not None
            device = Device.read(blob.stream, CLASSES)
            elements = [
                handle
                for handle, record in device.records().items()
                if record.record_type in own
            ]
            assert elements
            for handle in elements:
                for row in device.fields(handle):
                    assert row.value == device.value(handle, row.key)
            assert write_blob(replace(blob, stream=device.stream())) == data
