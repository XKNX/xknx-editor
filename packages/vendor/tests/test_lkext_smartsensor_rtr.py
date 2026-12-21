"""The room temperature controller of the SmartSensor plug-in: the controller function, its
setpoints, functionality and manipulated variable and status output.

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
from xknxeditor.vendor.lkext.smartsensor.catalog import rtr, sz, vk
from xknxeditor.vendor.lkext.smartsensor.model import Device, ModelError

ORIGINALS = Path(__file__).resolve().parents[3] / ".references" / "gira_smartsensor"
PROJECT = ORIGINALS / "smarsensor.knxproj"
DEVICES = (9, 10, 11, 12, 13)

CLASSES = {cls.record_type: cls for module in (sz, vk, rtr) for cls in module.CLASSES}
CONTROLLER = RecordType.CONTROLLER_FUNCTION
SETPOINTS = RecordType.CONTROLLER_SETPOINTS
FUNCTIONALITY = RecordType.CONTROLLER_FUNCTIONALITY
OUTPUTS = RecordType.CONTROLLER_OUTPUT_STATUS
COMPANIONS = (SETPOINTS, FUNCTIONALITY, OUTPUTS)

SYSTEM = Record(1, "SmartSensor", RecordType.SYSTEM, 0, 1)
UNIT = Record(2, "Raumbediengerät", RecordType.ROOM_CONTROL_UNIT, 1, 1)
MODULES = Record(3, "Software-Module", RecordType.SOFTWARE_MODULE_FOLDER, 1, 1)

KONNEX = "KONNEX Betriebsmodusumschaltung"
CONTINUOUS = "Stetige Stellgroesse, EIS 6"
NEW_CONTROLLER = [
    (0, "Betriebsmodusumsch.", KONNEX, 8, 78),
    (1, "Zwangsobjekt-Betriebsmodus", KONNEX, 8, 79),
    (2, "Heizen (Regelkreis 1)", CONTINUOUS, 8, 98),
    (3, "Ist-Temperatur", "Gemessener/angepasster Wert", 9, 143),
    (4, "Fensterstatus", "Fensterkontakt, EIS 1", 1, 85),
]
NEW_SETPOINTS = [
    (5, "Soll-Temperatur", "Temperaturwert, EIS 5", 9, 138),
    (6, "Basis-Sollwertverschiebung", "Basis-Sollwertverschiebung, EIS 5", 9, 77),
    (7, "Basis-Sollwert", "Temperaturvorgabe, EIS 5", 9, 75),
]
NEW_OUTPUTS = [
    (8, "Reglerstatus", "Statusmeldung allgemein", 8, 88),
    (9, "Meldung Heizen", "Meldung, EIS 1", 1, 90),
]


def _controller() -> tuple[Device, int]:
    device = Device.read(
        DBStream(
            version=(("Application", "0x5012"),),
            header=None,
            records=(SYSTEM, UNIT, MODULES),
        ),
        CLASSES,
    )
    return device, _create_controller(device, MODULES.handle)


def _create_controller(device: Device, parent: int) -> int:
    """A controller with its companions, as the default tree of a device has it."""
    controller = device.create(parent, CONTROLLER)
    for record_type in COMPANIONS:
        device.create(controller, record_type)
    return controller


def _child(device: Device, controller: int, record_type: int) -> int:
    (child,) = device.element(controller).children(record_type)
    return child.handle


def _set(device: Device, handle: int, *edits: tuple[str, str]) -> None:
    for key, value in edits:
        device.set(handle, key, value)


def _keys(device: Device, handle: int) -> list[str]:
    return [row.key for row in device.fields(handle)]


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


def _numbers(device: Device, owner: int) -> dict[int, int]:
    """The numbers of an element's objects by ident."""
    return {ident: number for number, *_, ident in _owned(device, owner)}


def test_new_controller() -> None:
    device, controller = _controller()
    setpoints, functionality, outputs = (
        _child(device, controller, record_type) for record_type in COMPANIONS
    )
    assert device.children(controller) == (setpoints, functionality, outputs)
    assert [device.record(handle).name for handle in (controller, outputs)] == [
        "Raumtemperaturregler-Funktion",
        "Stellgrößen- und Status-Ausgabe",
    ]
    assert len(device.chain(controller)) == 3
    assert len(device.chain(setpoints)) == 1
    assert _owned(device, controller) == NEW_CONTROLLER
    assert _owned(device, setpoints) == NEW_SETPOINTS
    assert _owned(device, functionality) == []
    assert _owned(device, outputs) == NEW_OUTPUTS
    assert _keys(device, controller) == [
        "mode_switching",
        "operation_mode",
        "heating_control",
        "heating_type",
        "switch_off",
        "valve_protection",
    ]
    captions = {
        row.key: row.caption.en for row in device.fields(controller) if row.caption
    }
    assert captions["heating_type"] == "General"
    assert captions["switch_off"] == "Further options"
    assert _keys(device, setpoints) == [
        "base_temperature",
        "shift_permanent",
        "base_setpoint_change",
        "base_setpoint_permanent",
        "standby_change",
        "night_change",
        "frost_protection",
        "transmission_change",
        "cyclical_transmission",
        "standby_lowering",
        "night_lowering",
    ]
    assert device.value(setpoints, "base_temperature") == "21"
    assert _keys(device, functionality) == ["mode_after_reset", "presence_detection"]
    assert device.value(functionality, "mode_after_reset") == "1"
    assert _keys(device, outputs) == [
        "automatic_transmission",
        "transmission_cycle_time",
        "heating_output",
        "heating_message",
        "status",
    ]
    assert device.value(outputs, "heating_message") == "1"
    flags = {item.number: item.flags for item in device.objects()}
    assert (flags[0].transmit, flags[0].communication, flags[0].write) == (
        False,
        True,
        True,
    )
    assert (flags[2].transmit, flags[2].write) == (True, True)
    assert (flags[5].transmit, flags[5].write) == (True, False)


GENERAL = ["mode_switching", "operation_mode"]
FURTHER = ["switch_off", "valve_protection"]
BOTH_FURTHER = [
    "switch_off",
    "switch_over",
    "automatic_transmission",
    "cyclical_transmission",
    "valve_protection",
]


@pytest.mark.parametrize(
    ("edits", "keys"),
    [
        ((), [*GENERAL, "heating_control", "heating_type", *FURTHER]),
        (
            (("heating_type", "5"),),
            [
                *GENERAL,
                "heating_control",
                "heating_type",
                "heating_band",
                "heating_reset_time",
                *FURTHER,
            ],
        ),
        (
            (("heating_control", "2"),),
            [
                *GENERAL,
                "heating_control",
                "heating_upper_hysteresis",
                "heating_lower_hysteresis",
                *FURTHER,
            ],
        ),
        (
            (("operation_mode", "1"), ("cooling_type", "3")),
            [
                *GENERAL,
                "cooling_control",
                "cooling_type",
                "cooling_band",
                "cooling_reset_time",
                *FURTHER,
            ],
        ),
        (
            (("operation_mode", "1"), ("cooling_control", "2")),
            [
                *GENERAL,
                "cooling_control",
                "cooling_upper_hysteresis",
                "cooling_lower_hysteresis",
                *FURTHER,
            ],
        ),
        (
            (("operation_mode", "2"),),
            [
                *GENERAL,
                "common_object",
                "heating_control",
                "heating_type",
                "cooling_control",
                "cooling_type",
                *BOTH_FURTHER,
            ],
        ),
        (
            (
                ("operation_mode", "2"),
                ("heating_control", "2"),
                ("cooling_control", "2"),
            ),
            [
                *GENERAL,
                "common_object",
                "heating_control",
                "heating_lower_hysteresis",
                "cooling_control",
                "cooling_upper_hysteresis",
                *BOTH_FURTHER,
            ],
        ),
        (
            (("operation_mode", "2"), ("common_object", "1")),
            [
                *GENERAL,
                "common_object",
                "control_type",
                "heating_type",
                "cooling_type",
                *BOTH_FURTHER,
            ],
        ),
        (
            (("operation_mode", "2"), ("common_object", "1"), ("control_type", "2")),
            [
                *GENERAL,
                "common_object",
                "control_type",
                "heating_lower_hysteresis",
                "cooling_upper_hysteresis",
                *BOTH_FURTHER,
            ],
        ),
        (
            (("operation_mode", "2"), ("switch_over", "1")),
            [
                *GENERAL,
                "common_object",
                "heating_control",
                "heating_type",
                "cooling_control",
                "cooling_type",
                "switch_off",
                "switch_over",
                "mode_after_reset",
                "valve_protection",
            ],
        ),
    ],
)
def test_controller_rows(edits: tuple[tuple[str, str], ...], keys: list[str]) -> None:
    device, controller = _controller()
    _set(device, controller, *edits)
    assert _keys(device, controller) == keys


def test_operation_mode_change() -> None:
    device, controller = _controller()
    outputs = _child(device, controller, OUTPUTS)
    _set(
        device,
        controller,
        ("heating_type", "5"),
        ("heating_band", "30"),
        ("heating_control", "1"),
    )
    _set(device, outputs, ("heating_output", "0"))
    _set(device, controller, ("operation_mode", "1"))
    assert device.value(controller, "mode_after_reset") == "1"
    assert device.value(controller, "heating_band") == "30"
    assert device.value(outputs, "heating_output") == "1"
    assert device.value(outputs, "heating_message") == "0"
    assert _owned(device, controller)[2] == (
        2,
        "Kühlen (Regelkreis 1)",
        CONTINUOUS,
        8,
        116,
    )
    assert _numbers(device, controller) == {78: 0, 79: 1, 116: 2, 143: 3, 85: 4}
    assert _numbers(device, outputs) == {88: 8}

    _set(device, controller, ("operation_mode", "2"))
    assert device.value(controller, "heating_control") == "0"
    assert device.value(controller, "heating_band") == "50"
    assert device.value(controller, "heating_reset_time") == "150"
    assert device.value(controller, "mode_after_reset") == "0"
    assert _numbers(device, controller) == {
        78: 0,
        79: 1,
        116: 2,
        143: 3,
        85: 4,
        98: 9,
        86: 10,
    }
    assert _keys(device, outputs)[-3:] == [
        "heating_message",
        "cooling_message",
        "status",
    ]
    _set(device, outputs, ("cooling_message", "1"))
    assert _numbers(device, outputs) == {88: 8, 91: 11}

    _set(device, controller, ("operation_mode", "0"))
    assert device.value(outputs, "cooling_message") == "0"
    assert _numbers(device, outputs) == {88: 8}
    assert _numbers(device, controller) == {78: 0, 79: 1, 143: 3, 85: 4, 98: 9}


def test_common_object() -> None:
    device, controller = _controller()
    outputs = _child(device, controller, OUTPUTS)
    _set(device, controller, ("operation_mode", "2"))
    _set(device, outputs, ("heating_output", "0"), ("cooling_output", "0"))
    _set(device, controller, ("common_object", "1"))
    assert device.value(outputs, "heating_output") == "1"
    assert device.value(outputs, "cooling_output") == "1"
    assert _owned(device, controller)[2] == (
        2,
        "Heizen/Kuehlen (Regelkreis 1)",
        CONTINUOUS,
        8,
        101,
    )
    assert _numbers(device, controller) == {
        78: 0,
        79: 1,
        101: 2,
        143: 3,
        85: 4,
        86: 11,
    }
    _set(device, controller, ("control_type", "1"))
    assert device.value(controller, "cooling_control") == "1"
    assert [item for item in _owned(device, controller) if item[-1] in (100, 125)] == [
        (2, "Heizen/Kuehlen (Regelkreis 1)", "PWM Stellgroesse, EIS 1", 1, 100),
        (10, "Heizen/Kuehlen (Regelkreis 1)", "PWM Stellgroesse, EIS 6", 8, 125),
    ]
    assert _keys(device, outputs) == [
        "switching_cycle_time",
        "common_output",
        "heating_message",
        "cooling_message",
        "status",
    ]
    _set(device, outputs, ("common_output", "0"))
    assert device.value(outputs, "heating_output") == "0"
    assert device.value(outputs, "cooling_output") == "0"


def test_manipulated_variable_objects() -> None:
    device, controller = _controller()
    _set(device, controller, ("heating_control", "1"))
    assert [item for item in _owned(device, controller) if item[-1] in (97, 123)] == [
        (2, "Heizen (Regelkreis 1)", "PWM Stellgroesse, EIS 1", 1, 97),
        (10, "Heizen (Regelkreis 1)", "PWM Stellgroesse, EIS 6", 8, 123),
    ]
    _set(device, controller, ("heating_control", "2"))
    assert _owned(device, controller)[2] == (
        2,
        "Heizen (Regelkreis 1)",
        "Schaltende Stellgroesse, EIS 1",
        1,
        96,
    )
    _set(device, controller, ("operation_mode", "1"), ("cooling_control", "1"))
    assert _numbers(device, controller) == {
        78: 0,
        79: 1,
        115: 2,
        143: 3,
        85: 4,
        132: 9,
    }
    _set(device, controller, ("cooling_control", "2"))
    assert _numbers(device, controller) == {78: 0, 79: 1, 114: 2, 143: 3, 85: 4}


def test_type_presets() -> None:
    device, controller = _controller()
    for heating, band, reset in (
        ("2", "40", "100"),
        ("5", "40", "100"),
        ("1", "50", "240"),
    ):
        _set(device, controller, ("heating_type", heating))
        assert device.value(controller, "heating_band") == band
        assert device.value(controller, "heating_reset_time") == reset
    _set(device, controller, ("operation_mode", "1"), ("cooling_type", "1"))
    assert device.value(controller, "cooling_band") == "40"
    assert device.value(controller, "cooling_reset_time") == "90"
    _set(device, controller, ("cooling_type", "3"), ("cooling_band", "12"))
    _set(device, controller, ("cooling_type", "0"))
    assert device.value(controller, "cooling_band") == "50"
    assert device.value(controller, "cooling_reset_time") == "240"
    with pytest.raises(ModelError):
        device.set(controller, "heating_band", "9")


def test_switching_objects() -> None:
    device, controller = _controller()
    _set(device, controller, ("mode_switching", "1"))
    assert [item for item in _owned(device, controller) if 80 <= item[-1] <= 83] == [
        (0, "Komfortbetrieb", "Betriebsmodusumschaltung, EIS 1", 1, 80),
        (1, "Standby-Betrieb", "Betriebsmodusumschaltung, EIS 1", 1, 81),
        (10, "Nachtbetrieb", "Betriebsmodusumschaltung, EIS 1", 1, 82),
        (11, "Frost-/Hitzeschutz", "Betriebsmodusumschaltung, EIS 1", 1, 83),
    ]
    _set(device, controller, ("switch_off", "1"))
    assert _owned(device, controller)[-1][1:] == (
        "Regler sperren",
        "Sperrfunktion, EIS 1",
        1,
        93,
    )
    _set(device, controller, ("operation_mode", "2"))
    switch_over = {item.name: item for item in device.objects()}[
        "Heizen/Kühlen Umschaltung"
    ]
    assert switch_over.flags.transmit
    _set(device, controller, ("switch_over", "1"), ("mode_after_reset", "2"))
    assert 87 in _numbers(device, controller)
    assert 86 not in _numbers(device, controller)
    _set(device, controller, ("switch_over", "0"))
    assert device.value(controller, "mode_after_reset") == "0"
    _set(device, controller, ("operation_mode", "0"))
    assert {86, 87}.isdisjoint(_numbers(device, controller))


def test_setpoints() -> None:
    device, controller = _controller()
    setpoints = _child(device, controller, SETPOINTS)
    _set(device, setpoints, ("base_temperature", "21.3"))
    assert device.record(setpoints).params[2] == 213
    assert device.value(setpoints, "base_temperature") == "21.3"
    with pytest.raises(ModelError):
        device.set(setpoints, "base_temperature", "40.1")
    _set(device, setpoints, ("base_setpoint_change", "0"))
    assert "base_setpoint_permanent" not in _keys(device, setpoints)
    assert _numbers(device, setpoints) == {138: 5, 77: 6}
    _set(device, setpoints, ("standby_change", "2"), ("night_change", "2"))
    assert _owned(device, setpoints)[2:] == [
        (7, "Standby-Temperatur", "Temperaturvorgabe, EIS 5", 9, 140),
        (10, "Nacht-Temperatur", "Temperaturvorgabe, EIS 5", 9, 141),
    ]
    assert not {item.name: item for item in device.objects()}[
        "Standby-Temperatur"
    ].flags.transmit

    _set(device, controller, ("operation_mode", "1"))
    assert _keys(device, setpoints)[4:] == [
        "night_change",
        "heat_protection",
        "transmission_change",
        "cyclical_transmission",
        "standby_boost",
        "night_boost",
    ]
    _set(device, controller, ("operation_mode", "2"))
    assert _keys(device, setpoints)[5:11] == [
        "frost_protection",
        "heat_protection",
        "dead_band_position",
        "dead_band",
        "dead_band_shift",
        "transmission_change",
    ]
    _set(device, setpoints, ("dead_band_shift", "2"))
    assert 142 in _numbers(device, setpoints)


def test_functionality() -> None:
    device, controller = _controller()
    functionality = _child(device, controller, FUNCTIONALITY)
    _set(device, functionality, ("presence_detection", "1"))
    assert _owned(device, functionality) == [
        (10, "Präsenzobjekt", "Präsenztaster/-melder, EIS 1", 1, 84)
    ]
    assert _keys(device, functionality)[2:] == [
        "presence_type",
        "comfort_extension",
        "comfort_extension_length",
    ]
    assert device.value(functionality, "comfort_extension_length") == "30"
    _set(device, functionality, ("comfort_extension", "0"))
    assert _keys(device, functionality)[2:] == ["presence_type", "comfort_extension"]
    _set(device, functionality, ("presence_type", "1"))
    assert _keys(device, functionality)[2:] == ["presence_type"]
    _set(device, functionality, ("presence_detection", "0"))
    assert _owned(device, functionality) == []


def test_outputs() -> None:
    device, controller = _controller()
    outputs = _child(device, controller, OUTPUTS)
    _set(device, controller, ("heating_control", "1"))
    assert _keys(device, outputs)[:2] == ["switching_cycle_time", "heating_output"]
    _set(device, controller, ("operation_mode", "2"), ("heating_control", "1"))
    assert _keys(device, outputs)[:5] == [
        "automatic_transmission",
        "switching_cycle_time",
        "transmission_cycle_time",
        "heating_output",
        "cooling_output",
    ]
    _set(device, outputs, ("status", "2"))
    assert _keys(device, outputs)[-2:] == ["status", "single_status"]
    assert _owned(device, outputs)[0][1:] == (
        "Reglerstatus",
        "Statusmeldung einzeln, EIS 1",
        1,
        89,
    )
    _set(device, outputs, ("single_status", "7"), ("status", "0"))
    assert _numbers(device, outputs) == {90: 9}
    with pytest.raises(ModelError):
        device.set(outputs, "single_status", "1")


def test_labels() -> None:
    texts = catalog.labels()
    assert texts["Room temperature controller function"] == (
        "Raumtemperaturregler-Funktion"
    )
    assert texts["Admit via bus"] == "Über Bus zulassen"


# Original data


def _original_project() -> zipfile.ZipFile:
    if not PROJECT.is_file():
        pytest.skip("Optional original LkExt project is not installed")
    return zipfile.ZipFile(PROJECT)


def _blob_name(device: int) -> str:
    return f"P-044D/BinaryData/P-044D-0_DI-{device}_244.5FInfo.dat"


def _original_device(project: zipfile.ZipFile, device: int) -> Device:
    stream = read_blob(project.read(_blob_name(device))).stream
    assert stream is not None
    return Device.read(stream, CLASSES)


def _tree(device: Device) -> dict[int, list[tuple[object, ...]]]:
    """The records of the controller and its companions without their handles, by record type.
    The plug-in leaves two values of the first continuation record of the controller
    uninitialized; they are left out."""
    elements = [
        record
        for record in device.records().values()
        if record.record_type in (CONTROLLER, *COMPANIONS)
    ]
    tree: dict[int, list[tuple[object, ...]]] = {}
    for record in elements:
        parts = [record, *map(device.record, device.chain(record.handle))]
        if record.record_type == CONTROLLER:
            params = list(parts[1].params)
            params[11:13] = [0, 0]
            parts[1] = replace(parts[1], params=tuple(params))
        parent = device.record(record.parent).record_type
        tree[record.record_type] = [
            (
                part.name.replace(str(record.handle), "#"),
                part.record_type,
                parent,
                part.params,
                part.bools,
                part.strings,
            )
            for part in parts
        ]
    return tree


def _objects(device: Device) -> dict[int, tuple[object, ...]]:
    """The controller's objects by number, without their RAM positions and internal links."""
    owners = {
        record.handle: record.record_type
        for record in device.records().values()
        if record.record_type in (CONTROLLER, *COMPANIONS)
    }
    objects: dict[int, tuple[object, ...]] = {}
    for item in device.objects():
        if item.owner in owners:
            record = device.record(item.handle)
            params = [*record.params[:10], *record.params[12:18]]
            part = device.record(device.chain(item.handle)[0])
            objects[item.number] = (
                owners[item.owner],
                record.name,
                tuple(params),
                record.bools[:9],
                record.strings,
                part.params[:18],
            )
    return objects


def test_original_controller_defaults() -> None:
    with _original_project() as project:
        for number in DEVICES:
            original = _original_device(project, number)
            device = Device.read(original.stream(), CLASSES)
            (old,) = (
                record
                for record in device.records().values()
                if record.record_type == CONTROLLER
            )
            device.remove(old.handle)
            _create_controller(device, old.parent)
            assert set(_tree(original)) == {CONTROLLER, *COMPANIONS}
            assert _tree(device) == _tree(original)
            assert sorted(_objects(original)) == list(range(17, 27))
            assert _objects(device) == _objects(original)
            assert device.object_parameters() == original.object_parameters()


def test_original_objects_match_the_project() -> None:
    flags = ("Communication", "Read", "Write", "Transmit", "Update")
    enabled = {"Communication", "Write", "Transmit"}
    with _original_project() as project:
        root = ET.fromstring(project.read("P-044D/0.xml"))
        application = ET.fromstring(
            project.read("M-0008/M-0008_A-5012-01-E37C-O00F4.xml")
        )
        parameters = {
            int(match.group(1)): int(element.get("Id", "").rsplit("_P-", 1)[1])
            for element in application.iterfind(".//{*}Parameter")
            if (match := re.fullmatch(r"Objekt (\d+)", element.get("Name", "")))
        }
        for number in DEVICES:
            device = _original_device(project, number)
            (old,) = (
                record
                for record in device.records().values()
                if record.record_type == CONTROLLER
            )
            device.remove(old.handle)
            _create_controller(device, old.parent)
            instance = next(
                element
                for element in root.iterfind(".//{*}DeviceInstance")
                if element.get("Id") == f"P-044D-0_DI-{number}"
            )
            refs = {
                int(element.get("RefId", "").split("_")[0][2:]): element
                for element in instance.iterfind(".//{*}ComObjectInstanceRef")
            }
            for item in device.objects():
                for name in flags:
                    expected = refs[item.number].get(
                        f"{name}Flag", "Enabled" if name in enabled else "Disabled"
                    )
                    assert getattr(item.flags, name.lower()) == (expected == "Enabled")
            values = {
                int(element.get("RefId", "").split("_P-")[1].split("_")[0]): int(
                    element.get("Value", "")
                )
                for element in instance.iterfind(".//{*}ParameterInstanceRef")
            }
            for object_number, value in device.object_parameters().items():
                assert values.get(parameters[object_number], 0) == value


def test_original_devices_write_back_unchanged() -> None:
    with _original_project() as project:
        for number in DEVICES:
            data = project.read(_blob_name(number))
            blob = read_blob(data)
            assert blob.stream is not None
            device = Device.read(blob.stream, CLASSES)
            assert write_blob(replace(blob, stream=device.stream())) == data
