"""The push buttons and rockers of the SmartSensor plug-in: rockers, blocking, actuation, keys,
rockers and their functions.

The synthetic tests follow the plug-in's behaviour as described; the original data (a project
with SmartSensor devices) is optional local test data.
"""

import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from xknxeditor.vendor.lkext import DBStream, Record, RecordType, read_blob, write_blob
from xknxeditor.vendor.lkext.smartsensor import catalog
from xknxeditor.vendor.lkext.smartsensor.catalog import sz, ts, vk
from xknxeditor.vendor.lkext.smartsensor.model import (
    ConfirmationRequired,
    Device,
    ElementClass,
    Kind,
    ModelError,
    ObjectFlags,
    param,
)

ORIGINALS = Path(__file__).resolve().parents[3] / ".references" / "gira_smartsensor"
PROJECT = ORIGINALS / "smarsensor.knxproj"
APPLICATION = "M-0008/M-0008_A-5012-01-E37C-O00F4.xml"
FRESH_DEVICES = (10, 11, 12, 13)
EDITED_DEVICE = 9

CLASSES = {cls.record_type: cls for module in (sz, vk, ts) for cls in module.CLASSES}
TS_TYPES = frozenset(cls.record_type for cls in ts.CLASSES)
SYSTEM = Record(1, "SmartSensor", RecordType.SYSTEM, 0, 1)
UNIT = Record(2, "Raumbediengerät", RecordType.ROOM_CONTROL_UNIT, 1, 1)
FOLDER = Record(3, "e2i-Module", RecordType.HARDWARE_MODULE_FOLDER, 1, 1)
FOLDER_CLASS = catalog.CLASSES[RecordType.HARDWARE_MODULE_FOLDER]


def _device(classes: dict[int, ElementClass] = CLASSES) -> Device:
    return Device.read(
        DBStream(
            version=(("Application", "0x5012"),),
            header=None,
            records=(SYSTEM, UNIT, FOLDER),
        ),
        classes,
    )


def _rockers(record_type: int = RecordType.DEVICE_ROCKERS) -> tuple[Device, int]:
    device = _device()
    parent = UNIT.handle if record_type == RecordType.DEVICE_ROCKERS else FOLDER.handle
    return device, device.create(parent, record_type)


def _child(device: Device, handle: int, record_type: int) -> int:
    (child,) = (
        child
        for child in device.children(handle)
        if device.record(child).record_type == record_type
    )
    return child


def _actuation(device: Device, rockers: int) -> int:
    return _child(device, rockers, RecordType.PUSH_BUTTON_ACTUATION)


def _blocking(device: Device, rockers: int) -> int:
    return _child(device, rockers, RecordType.PUSH_BUTTON_DISABLE)


def _containers(device: Device, rockers: int, record_type: int) -> dict[int, int]:
    """The keys or rockers by number."""
    actuation = _actuation(device, rockers)
    return {
        device.record(handle).params[4]: handle
        for handle in device.children(actuation)
        if device.record(handle).record_type == record_type
    }


def _function(device: Device, container: int) -> int:
    (function,) = (
        child.handle
        for child in device.element(container).children()
        if child.record.record_type != RecordType.ROCKER_STATUS
    )
    return function


def _owned(device: Device, owner: int) -> list[tuple[str, str, int, int, int]]:
    return [
        (
            item.name,
            item.function,
            item.object_type,
            device.record(item.handle).params[8],
            device.record(item.handle).params[0] - item.number,
        )
        for item in device.objects()
        if item.owner == owner
    ]


def _keys(device: Device, handle: int) -> list[str]:
    return [row.key for row in device.fields(handle)]


def test_new_rockers_have_eight_switching_keys() -> None:
    device, rockers = _rockers()
    record = device.record(rockers)
    assert record.name == "Bedienwippen Raumbediengerät"
    assert record.params[:6] == (2, 0, 0, 255, 2, 8)
    assert record.bools[2:6] == (False, True, False, True)
    blocking = device.record(_blocking(device, rockers))
    assert (blocking.params[:4], blocking.bools[2]) == ((1, 0, 2, 1), True)
    assert device.record(_actuation(device, rockers)).params[:6] == (2, 0, 1, 1, 1, 1)
    keys = _containers(device, rockers, RecordType.BUTTON)
    assert sorted(keys) == list(range(1, 9))
    for number, key in keys.items():
        record = device.record(key)
        function = _function(device, key)
        assert record.name == f"Taste {number}"
        assert record.params[:5] == (number, 0, function, 1, number)
        assert device.record(function).record_type == RecordType.BUTTON_SWITCH
        assert device.record(function).name == "Schalten/Tasten"
        assert device.record(function).params[2:5] == (2, 0, 4)
        assert _owned(device, key) == [
            (f"Taste {number}", "Schalten, EIS 1", 1, 3, -1100)
        ]
    (item,) = (item for item in device.objects() if item.owner == keys[1])
    assert item.flags == ObjectFlags(
        communication=True,
        read=False,
        write=True,
        transmit=True,
        update=False,
        status_request=False,
    )
    assert len(device.objects()) == 8


KEY_FUNCTIONS = [
    (0, RecordType.BUTTON_NONE, [("Status", 1, 32, -100)]),
    (1, RecordType.BUTTON_SWITCH, [("Schalten, EIS 1", 1, 3, -1100)]),
    (
        2,
        RecordType.BUTTON_DIM,
        [("Schalten, EIS 1", 1, 31, -1000), ("Dimmen", 4, 8, -900)],
    ),
    (
        3,
        RecordType.BUTTON_BLIND,
        [("Kurzzeitbetrieb", 1, 11, -800), ("Langzeitbetrieb", 1, 12, -700)],
    ),
    (4, RecordType.BUTTON_SCENE_EXTENSION, [("Lichtszenennebenstelle", 8, 20, -500)]),
    (5, RecordType.BUTTON_VALUE, [("Dimmwertgeber", 8, 9, -600)]),
    (7, RecordType.BUTTON_CONTROLLER, [("Betriebsmodusumsch.", 8, 78, -100)]),
]


@pytest.mark.parametrize(("number", "record_type", "objects"), KEY_FUNCTIONS)
def test_key_function_replaces_function_and_objects(
    number: int, record_type: int, objects: list[tuple[str, int, int, int]]
) -> None:
    device, rockers = _rockers()
    key = _containers(device, rockers, RecordType.BUTTON)[3]
    device.set(key, "function", "2" if number == 1 else "1")
    device.set(key, "function", str(number))
    function = _function(device, key)
    assert device.record(function).record_type == record_type
    assert device.record(key).params[2:4] == (function, number)
    assert _owned(device, key) == [("Taste 3", *item) for item in objects]


def test_key_function_defaults() -> None:
    device, rockers = _rockers()
    key = _containers(device, rockers, RecordType.BUTTON)[1]
    defaults = {
        "0": (2,),
        "2": (0, 1, 2, 4, 6, 6, 0, 4, 0),
        "3": (1, 1, 4, 1, 6, 1, 3),
        "4": (0, 4, 1),
        "5": (0, 0, 4, 1, 10, 255),
        "7": (4, 0, 0),
    }
    for number, params in defaults.items():
        device.set(key, "function", number)
        record = device.record(_function(device, key))
        assert record.params[2 : 2 + len(params)] == params
        assert not any(record.bools)
    assert device.value(_function(device, key), "status_led") == "4"


def test_key_function_rows() -> None:
    device, rockers = _rockers()
    key = _containers(device, rockers, RecordType.BUTTON)[1]
    assert device.children(key) == ()
    assert _keys(device, key) == [
        "name",
        "function",
        "function.status_led",
        "function.press",
        "function.release",
    ]
    device.set(key, "function", "2")
    dim = _function(device, key)
    assert _keys(device, key)[2:] == [f"function.{k}" for k in _keys(device, dim)]
    assert _keys(device, dim) == [
        "status_led",
        "command",
        "brighter",
        "darker",
        "stop_telegram",
        "dimming_base",
        "dimming_factor",
        "repetition",
    ]
    device.set(key, "function.command", "0")
    assert device.value(dim, "command") == device.value(key, "function.command") == "0"
    device.set(dim, "repetition", "1")
    assert "brighter" not in _keys(device, dim)
    assert _keys(device, dim)[-1] == "repetition_interval"
    device.set(dim, "command", "1")
    assert "darker" not in _keys(device, dim)
    device.set(key, "function", "3")
    blind = _function(device, key)
    device.set(blind, "concept", "0")
    assert _keys(device, blind) == [
        "status_led",
        "concept",
        "direction",
        "slat_base",
        "slat_factor",
    ]
    assert [choice.value for choice in device.fields(blind)[0].choices] == [0, 1, 4]
    device.set(key, "function", "5")
    value = _function(device, key)
    assert _keys(device, value) == ["status_led", "value", "adjustment"]
    device.set(value, "adjustment", "1")
    assert _keys(device, value)[-2:] == ["interval", "step"]
    with pytest.raises(ModelError):
        device.set(value, "step", "11")


def test_function_choice_order() -> None:
    device, rockers = _rockers()
    key = _containers(device, rockers, RecordType.BUTTON)[1]
    function = device.fields(key)[1]
    assert [choice.value for choice in function.choices] == [0, 1, 2, 3, 5, 4, 7]
    device.set(key, "function", "2")
    stop = next(
        row
        for row in device.fields(_function(device, key))
        if row.key == "stop_telegram"
    )
    assert [choice.text.de for choice in stop.choices] == ["Nein", "Ja"]
    with pytest.raises(ModelError):
        device.set(key, "function", "6")


def test_rocker_mode_replaces_keys() -> None:
    device, rockers = _rockers()
    actuation = _actuation(device, rockers)
    keys = _containers(device, rockers, RecordType.BUTTON)
    device.set(actuation, "rocker_2", "2")
    assert sorted(_containers(device, rockers, RecordType.BUTTON)) == [1, 2, 5, 6, 7, 8]
    assert {item.owner for item in device.objects()}.isdisjoint({keys[3], keys[4]})
    (rocker,) = _containers(device, rockers, RecordType.ROCKER).values()
    record = device.record(rocker)
    assert record.name == "Wippe 2"
    assert record.params[:5] == (3, 0, _function(device, rocker), 1, 2)
    assert device.record(_function(device, rocker)).params[2] == 2
    status = _child(device, rocker, RecordType.ROCKER_STATUS)
    assert device.record(status).name == "Status Wippe"
    assert device.record(status).params[:3] == (1, 0, 0)
    assert _owned(device, rocker) == [("Wippe 2", "Schalten, EIS 1", 1, 3, -1100)]
    assert _owned(device, status) == [("Wippe 2", "Status", 1, 32, -100)]
    device.set(actuation, "rocker_2", "0")
    assert not _containers(device, rockers, RecordType.ROCKER)
    assert len(device.objects()) == 6
    device.set(actuation, "rocker_2", "1")
    keys = _containers(device, rockers, RecordType.BUTTON)
    assert sorted(keys) == list(range(1, 9))
    assert device.record(keys[3]).name == "Taste 3"
    assert _owned(device, keys[4]) == [("Taste 4", "Schalten, EIS 1", 1, 3, -1100)]


@pytest.mark.parametrize(
    ("number", "objects"),
    [
        (0, []),
        (2, [("Schalten, EIS 1", 1, 31, -1000), ("Dimmen", 4, 8, -900)]),
        (3, [("Kurzzeitbetrieb", 1, 11, -800), ("Langzeitbetrieb", 1, 12, -700)]),
    ],
)
def test_rocker_function_objects(
    number: int, objects: list[tuple[str, int, int, int]]
) -> None:
    device, rockers = _rockers()
    device.set(_actuation(device, rockers), "rocker_1", "2")
    rocker = _containers(device, rockers, RecordType.ROCKER)[1]
    device.set(rocker, "function", str(number))
    assert _owned(device, rocker) == [("Wippe 1", *item) for item in objects]
    status = _child(device, rocker, RecordType.ROCKER_STATUS)
    assert len(_owned(device, status)) == 1


def test_rocker_function_rows() -> None:
    device, rockers = _rockers()
    device.set(_actuation(device, rockers), "rocker_1", "2")
    rocker = _containers(device, rockers, RecordType.ROCKER)[1]
    function = device.fields(rocker)[1]
    assert function.label.en == "Function of the rocker"
    assert [choice.value for choice in function.choices] == [0, 1, 2, 3]
    switch = _function(device, rocker)
    assert _keys(device, switch) == ["command"]
    device.set(switch, "command", "3")
    assert _keys(device, switch) == ["command", "single_surface"]
    device.set(rocker, "function", "2")
    dim = _function(device, rocker)
    assert device.record(dim).params[2:10] == (0, 1, 0, 6, 6, 0, 4, 0)
    device.set(dim, "command", "2")
    assert _keys(device, dim)[:4] == ["command", "single_surface", "brighter", "darker"]
    device.set(rocker, "function", "3")
    blind = _function(device, rocker)
    assert device.record(blind).params[2:8] == (1, 1, 3, 0, 1, 6)
    assert "single_surface" not in _keys(device, blind)
    device.set(rocker, "function", "0")
    assert _keys(device, _function(device, rocker)) == []


def test_rocker_status_object_follows_the_led() -> None:
    device, rockers = _rockers()
    device.set(_actuation(device, rockers), "rocker_4", "2")
    rocker = _containers(device, rockers, RecordType.ROCKER)[4]
    status = _child(device, rocker, RecordType.ROCKER_STATUS)
    assert [choice.value for choice in device.fields(status)[0].choices] == list(
        range(8)
    )
    device.set(status, "status_led", "6")
    assert _owned(device, status) == []
    device.set(status, "status_led", "5")
    assert _owned(device, status) == [("Wippe 4", "Status", 1, 32, -100)]
    device.set(status, "status_led", "7")
    assert _owned(device, status) == []


def test_blocking_object_and_rows() -> None:
    device, rockers = _rockers()
    blocking = _blocking(device, rockers)
    assert _keys(device, blocking) == ["blocking"]
    device.set(blocking, "blocking", "0")
    assert _keys(device, blocking) == [
        "blocking",
        "rocker_1_blocked",
        "rocker_2_blocked",
        "rocker_3_blocked",
        "rocker_4_blocked",
        "polarity",
    ]
    assert _owned(device, blocking) == [("Tastsensor", "Sperren, EIS 1", 1, 25, -7900)]
    (item,) = (item for item in device.objects() if item.owner == blocking)
    assert (item.flags.transmit, item.flags.write) == (False, True)
    device.set(blocking, "rocker_3_blocked", "1")
    assert device.record(blocking).bools[5]
    device.set(blocking, "blocking", "1")
    assert _keys(device, blocking) == ["blocking", "polarity"]
    assert len(_owned(device, blocking)) == 1
    device.element(blocking).put(param(3), 3)
    assert _keys(device, blocking) == ["blocking", "like_rocker", "polarity"]
    device.set(blocking, "blocking", "2")
    assert _owned(device, blocking) == []


def test_rows_of_the_rockers() -> None:
    device, rockers = _rockers()
    assert _keys(device, rockers) == ["name", "display_duration"]
    assert _keys(device, _actuation(device, rockers)) == [
        "rocker_1",
        "rocker_2",
        "rocker_3",
        "rocker_4",
    ]
    module = device.create(FOLDER.handle, RecordType.MODULE_ROCKERS)
    assert device.record(module).name == "Modul Bedienwippen"
    assert _keys(device, module) == [
        "name",
        "rockers",
        "alarm",
        "operation_led",
        "display_duration",
    ]
    assert [choice.value for choice in device.fields(module)[1].choices] == [2, 4, 8]


def test_module_alarm_object() -> None:
    device, module = _rockers(RecordType.MODULE_ROCKERS)
    device.set(module, "alarm", "1")
    assert _keys(device, module)[2:6] == [
        "alarm",
        "data_format",
        "switching_value",
        "reset_value",
    ]
    assert _owned(device, module) == [("Alarmmeldung", "Schalten, EIS 1", 1, 30, -1000)]
    device.set(module, "data_format", "1")
    assert _owned(device, module) == [("Alarmmeldung", "Wert, EIS 6", 8, 30, -1000)]
    assert "value" in _keys(device, module)
    device.set(module, "value", "0")
    device.set(module, "reset_value", "1")
    assert device.value(module, "nonzero_value") == "255"
    assert "value" not in _keys(device, module)
    with pytest.raises(ModelError):
        device.set(module, "nonzero_value", "0")
    device.set(module, "alarm", "0")
    assert _owned(device, module) == []
    assert _keys(device, module) == [
        "name",
        "rockers",
        "alarm",
        "operation_led",
        "display_duration",
    ]


def test_fewer_rockers_ask_and_remove_keys() -> None:
    device, module = _rockers(RecordType.MODULE_ROCKERS)
    actuation = _actuation(device, module)
    blocking = _blocking(device, module)
    device.set(actuation, "rocker_3", "2")
    device.set(blocking, "blocking", "0")
    device.set(blocking, "rocker_4_blocked", "1")
    device.element(blocking).put(param(4), 2)
    with pytest.raises(ConfirmationRequired) as error:
        device.set(module, "rockers", "4")
    assert error.value.message(german=True).startswith(
        "Der folgende Vorgang entfernt Tasten bzw. Wippen"
    )
    assert len(_containers(device, module, RecordType.BUTTON)) == 6
    device.set(module, "rockers", "4", confirm=True)
    assert sorted(_containers(device, module, RecordType.BUTTON)) == [1, 2, 3, 4]
    assert not _containers(device, module, RecordType.ROCKER)
    assert device.record(actuation).params[2:6] == (1, 1, 0, 0)
    assert _keys(device, actuation) == ["rocker_1", "rocker_2"]
    assert device.record(blocking).bools[5:7] == (False, False)
    assert device.record(blocking).params[3] == 0
    assert _keys(device, blocking) == [
        "blocking",
        "rocker_1_blocked",
        "rocker_2_blocked",
        "polarity",
    ]
    assert len(device.objects()) == 5
    device.set(module, "rockers", "8")
    assert device.record(actuation).params[2:6] == (1, 1, 1, 1)
    assert sorted(_containers(device, module, RecordType.BUTTON)) == list(range(1, 9))
    assert len(device.objects()) == 9


def test_rocker_count_resets_like_rocker_blocking() -> None:
    device, module = _rockers(RecordType.MODULE_ROCKERS)
    blocking = _blocking(device, module)
    device.set(blocking, "blocking", "1")
    device.element(blocking).put(param(3), 3)
    device.set(module, "rockers", "2", confirm=True)
    assert device.record(blocking).params[2] == 2
    assert sorted(_containers(device, module, RecordType.BUTTON)) == [1, 2]
    assert _keys(device, _actuation(device, module)) == ["rocker_1"]


def test_module_limit() -> None:
    device = _device({**CLASSES, RecordType.HARDWARE_MODULE_FOLDER: FOLDER_CLASS})
    for _ in range(ts.MODULE_RULE.limit):
        device.add(FOLDER.handle, RecordType.MODULE_ROCKERS)
    with pytest.raises(ModelError) as error:
        device.add(FOLDER.handle, RecordType.MODULE_ROCKERS)
    assert error.value.message().endswith("Number of existing modules: 6")
    (rule,) = device.addable(FOLDER.handle)
    assert rule.add.de == "Tastsensormodul hinzufügen"
    module = device.element(FOLDER.handle).children()[0].handle
    assert device.deletable(module) == rule.delete
    device.delete(module)
    device.add(FOLDER.handle, RecordType.MODULE_ROCKERS)


def test_unknown_function_keeps_its_objects() -> None:
    device, rockers = _rockers()
    key = _containers(device, rockers, RecordType.BUTTON)[2]
    device.remove(_function(device, key))
    analog = device.create(key, RecordType.BUTTON_ANALOG_VALUE)
    device.set(key, "name", "Analog")
    assert device.record(key).params[2] == analog
    assert _owned(device, key) == [("Taste 2", "Schalten, EIS 1", 1, 3, -1100)]
    (function_as,) = (row for row in device.fields(analog) if row.key == "function_as")
    assert not function_as.editable
    assert _keys(device, analog) == [
        "status_led",
        "function_as",
        "temperature",
        "adjustment",
    ]


def test_universal_value_rows() -> None:
    device, rockers = _rockers()
    device.set(_actuation(device, rockers), "rocker_1", "2")
    rocker = _containers(device, rockers, RecordType.ROCKER)[1]
    universal = device.create(rocker, RecordType.ROCKER_UNIVERSAL_VALUE)
    rows = device.fields(universal)
    assert len(rows) == 9
    assert all(row.kind in (Kind.CHOICE, Kind.INTEGER) for row in rows)
    with pytest.raises(ModelError):
        device.set(universal, "destination", "1")


def test_labels() -> None:
    texts = catalog.labels()
    assert texts["Function of the key"] == "Funktion der Taste"
    assert texts["Rocker {n}: rocker or key function"] == (
        "Wippe {n}: Wippen- oder Tastenfunktion"
    )
    assert texts["12.5 %"] == "12,5 %"
    assert texts["Add pushsensor module"] == "Tastsensormodul hinzufügen"


# Original data


def _original_project() -> zipfile.ZipFile:
    if not PROJECT.is_file():
        pytest.skip("Optional original LkExt project is not installed")
    return zipfile.ZipFile(PROJECT)


def _blob_name(device: int) -> str:
    return f"P-044D/BinaryData/P-044D-0_DI-{device}_244.5FInfo.dat"


def _original_stream(project: zipfile.ZipFile, device: int) -> DBStream:
    stream = read_blob(project.read(_blob_name(device))).stream
    assert stream is not None
    return stream


def _tree(device: Device) -> list[int]:
    """The push-button elements: rockers, blocking, actuation, then each key or rocker with its
    function (and status)."""
    (rockers,) = (
        handle
        for handle, record in device.records().items()
        if record.record_type == RecordType.DEVICE_ROCKERS
    )
    handles = [rockers, _blocking(device, rockers), _actuation(device, rockers)]
    for record_type in (RecordType.BUTTON, RecordType.ROCKER):
        for _, container in sorted(_containers(device, rockers, record_type).items()):
            children = device.element(container).children()
            handles += [container, *(child.handle for child in children)]
    return handles


def _normalized(device: Device, handle: int) -> list[tuple[object, ...]]:
    """The records of an element without their handles; a key or rocker refers to its
    function."""
    parts = [device.record(handle), *map(device.record, device.chain(handle))]
    normalized: list[tuple[object, ...]] = []
    for part in parts:
        params = part.params
        if part.record_type in (RecordType.BUTTON, RecordType.ROCKER):
            assert params[2] == _function(device, handle)
            params = (*params[:2], 0, *params[3:])
        normalized.append(
            (
                part.name.replace(str(handle), "#"),
                part.record_type,
                params,
                part.bools,
                part.strings,
            )
        )
    return normalized


def _objects(device: Device, owners: list[int]) -> dict[int, list[tuple[object, ...]]]:
    return {
        item.number: _normalized(device, item.handle)
        for item in device.objects()
        if item.owner in owners
    }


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
        size = element.get("ObjectSize")
        object_type = sizes[size] if size else object_sizes[ref_id]
        refs[int(ref_id.rsplit("_O-", 1)[1]), object_type] = int(element.get("Tag", ""))
    parameters: dict[int, int] = {}
    for element in root.iterfind(".//{*}Parameter"):
        match = re.fullmatch(r"Objekt (\d+)", element.get("Name", ""))
        if match:
            parameters[int(match.group(1))] = int(
                element.get("Id", "").rsplit("_P-", 1)[1]
            )
    return refs, parameters


def _same_edits(project: zipfile.ZipFile) -> tuple[Device, Device]:
    """The edited device and a fresh one with the same push-button edits. The fresh device
    first gets the objects the edited one created before them."""
    edited = Device.read(_original_stream(project, EDITED_DEVICE), CLASSES)
    earlier = [
        part
        for item in edited.objects()
        if 27 <= item.number <= 35
        for part in (
            edited.record(item.handle),
            *map(edited.record, edited.chain(item.handle)),
        )
    ]
    fresh = _original_stream(project, FRESH_DEVICES[0])
    device = Device.read(replace(fresh, records=(*fresh.records, *earlier)), CLASSES)
    device.object_refs, device.object_parameter_ids = _application(project)
    (rockers,) = (
        handle
        for handle, record in device.records().items()
        if record.record_type == RecordType.DEVICE_ROCKERS
    )
    keys = _containers(device, rockers, RecordType.BUTTON)
    device.set(_blocking(device, rockers), "blocking", "0")
    device.set(keys[1], "function", "3")
    device.set(keys[1], "name", edited.record(_tree(edited)[3]).name)
    for key, function in ((2, 7), (3, 7), (4, 2), (5, 0), (6, 4)):
        device.set(keys[key], "function", str(function))
    device.set(_function(device, keys[7]), "status_led", "2")
    device.set(_function(device, keys[8]), "press", "1")
    device.set(_function(device, keys[8]), "release", "3")
    return edited, device


def test_original_rockers_match_a_new_tree() -> None:
    with _original_project() as project:
        streams = [_original_stream(project, number) for number in FRESH_DEVICES]
    for stream in streams:
        original = Device.read(stream, CLASSES)
        device = Device.read(stream, CLASSES)
        (rockers, *_) = _tree(device)
        parent = device.record(rockers).parent
        device.remove(rockers)
        device.create(parent, RecordType.DEVICE_ROCKERS)
        assert [_normalized(device, handle) for handle in _tree(device)] == [
            _normalized(original, handle) for handle in _tree(original)
        ]
        assert _objects(device, _tree(device)) == _objects(original, _tree(original))
        assert sorted(_objects(device, _tree(device))) == list(range(6, 14))


def test_original_rockers_match_the_same_edits() -> None:
    with _original_project() as project:
        edited, device = _same_edits(project)
    assert [_normalized(device, handle) for handle in _tree(device)] == [
        _normalized(edited, handle) for handle in _tree(edited)
    ]
    objects = _objects(device, _tree(device))
    assert objects == _objects(edited, _tree(edited))
    assert sorted(objects) == [6, 7, 8, 9, 10, 11, 12, 13, 36, 37, 38]


def test_original_new_rocker_objects_match_the_project() -> None:
    flags = ("Communication", "Read", "Write", "Transmit", "Update")
    defaults = {"Communication": True, "Write": True, "Transmit": True}
    with _original_project() as project:
        _, device = _same_edits(project)
        _, parameters = _application(project)
        root = ET.fromstring(project.read("P-044D/0.xml"))
    (instance,) = (
        element
        for element in root.iterfind(".//{*}DeviceInstance")
        if element.get("Id") == f"P-044D-0_DI-{EDITED_DEVICE}"
    )
    refs = {
        int(element.get("RefId", "").split("_")[0][2:]): element
        for element in instance.iterfind(".//{*}ComObjectInstanceRef")
    }
    values = {
        int(element.get("RefId", "").split("_P-")[1].split("_")[0]): int(
            element.get("Value", "")
        )
        for element in instance.iterfind(".//{*}ParameterInstanceRef")
    }
    owners = _tree(device)
    items = [item for item in device.objects() if item.owner in owners]
    assert len(items) == 11
    for item in items:
        ref = refs[item.number]
        tag = device.object_refs[item.number, item.object_type]
        assert ref.get("RefId", "").endswith(f"_R-{tag}")
        for name in flags:
            expected = ref.get(
                f"{name}Flag", "Enabled" if name in defaults else "Disabled"
            )
            assert getattr(item.flags, name.lower()) == (expected == "Enabled")
        assert values.get(parameters[item.number], 0) == item.object_type


def test_original_devices_write_back_unchanged() -> None:
    with _original_project() as project:
        for number in (EDITED_DEVICE, *FRESH_DEVICES):
            data = project.read(_blob_name(number))
            blob = read_blob(data)
            assert blob.stream is not None
            device = Device.read(blob.stream, CLASSES)
            for handle, record in device.records().items():
                if record.record_type not in TS_TYPES:
                    continue
                for row in device.fields(handle):
                    if row.kind == Kind.CHOICE:
                        assert int(row.value) in {
                            choice.value for choice in row.choices
                        }
            assert write_blob(replace(blob, stream=device.stream())) == data
