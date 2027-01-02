"""Round trips of the SmartSensor reconstruction: a configuration made with the model is
compiled into the memories of a device, and the records rebuilt from them must show what was
configured; damaged memories must fail cleanly or name the parameters set to a default."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime

import pytest

from xknxeditor.vendor.lkext import Record, RecordType
from xknxeditor.vendor.lkext.smartsensor.compiler import UNIQUE_ID_SIZE, compile_device
from xknxeditor.vendor.lkext.smartsensor.model import Device, new_device, param
from xknxeditor.vendor.lkext.smartsensor.recover import (
    DeviceImage,
    Reconstruction,
    ReconstructionError,
    reconstruct,
    with_framework,
)

T = RecordType
CHARSET = bytes(range(256)) * 8

type Path = tuple[tuple[int, int], ...]
# A change: record type, number among the elements of that type (from 0), field and value.
type Edit = tuple[RecordType, int, str, str]

# The rows that do not come back: the kinds of heating and cooling, which only preset the
# controller, the names of lines, and language 2 of four texts, which the reconstruction takes
# from language 1 (a known limitation of it).
NOT_KEPT = {
    (T.CONTROLLER_FUNCTION, "heating_type"),
    (T.CONTROLLER_FUNCTION, "cooling_type"),
    (T.DISPLAY, "system_alarm_list_2"),
    (T.DISPLAY, "system_alarm_list_empty_2"),
    (T.DISPLAY, "system_save_2"),
    (T.DISPLAY, "system_back_2"),
    (T.LINE, "name"),
    (T.DISPLAY_LEVEL_0_LINE, "name"),
}
# The rows with a number written with a decimal comma or point.
DECIMALS = {"function.minimum", "function.maximum", "alarm.limit"}
# The rows a preset kind of heating or cooling hides.
PRESET = {"heating_band", "heating_reset_time", "cooling_band", "cooling_reset_time"}


def _new() -> Device:
    return new_device(0x60001, datetime(2026, 1, 1), b"")


def _of_type(device: Device, record_type: RecordType) -> list[int]:
    return [h for h, r in device.records().items() if r.record_type == record_type]


def _edit(device: Device, *edits: Edit) -> Device:
    for record_type, index, key, value in edits:
        handle = _of_type(device, record_type)[index]
        device.set(handle, key, value, confirm=True)
    return device


def _image(records: list[Record]) -> DeviceImage:
    output = compile_device(
        records, physical_address=0, unique_ids=bytes(UNIQUE_ID_SIZE), charset=CHARSET
    )
    return DeviceImage.from_output(output)


def _elements(device: Device) -> dict[Path, int]:
    """The elements by their path: record types and positions among the siblings, for keys,
    rockers and display lines their number."""
    found: dict[Path, int] = {}

    def walk(handles: tuple[int, ...], path: Path) -> None:
        seen: defaultdict[int, int] = defaultdict(int)
        for handle in handles:
            record = device.record(handle)
            seen[record.record_type] += 1
            numbered = record.record_type in (T.BUTTON, T.ROCKER, T.LINE)
            number = record.params[0] if numbered else seen[record.record_type]
            here = (*path, (record.record_type, number))
            found[here] = handle
            walk(device.children(handle), here)

    walk(device.roots(), ())
    return found


def _rows(device: Device) -> dict[tuple[Path, str], str]:
    return {
        (path, row.key): (
            f"{float(row.value.replace(',', '.')):.2f}"
            if row.key in DECIMALS
            else row.value
        )
        for path, handle in _elements(device).items()
        for row in device.fields(handle)
        if (path[-1][0], row.key) not in NOT_KEPT
    }


def _objects(device: Device) -> list[tuple[object, ...]]:
    """The objects with their flags (but "update", which the device does not keep) and group
    addresses."""
    return [
        (
            item.number,
            item.function,
            item.object_type,
            replace(item.flags, update=False),
            item.links,
            len(item.internal_links),
            item.internal_first,
        )
        for item in device.objects()
    ]


def _round_trip(device: Device, *, again: bool = True) -> Device:
    """The device rebuilt from its memories, after comparing it with the original and, with
    ``again``, after a second round trip."""
    records = list(device.stream().records)
    result = reconstruct(_image(records))
    assert result.defaults == ()
    completed = with_framework(result, records)
    rebuilt = Device.read(replace(device.stream(), records=tuple(completed)))
    before, after = _rows(device), _rows(rebuilt)
    shown = {k: v for k, v in after.items() if k in before or k[1] not in PRESET}
    assert shown == before
    assert _objects(rebuilt) == _objects(device)
    # What was rebuilt can be written to the device again and leaves the same records.
    if again:
        assert reconstruct(_image(completed)).records == result.records
    return rebuilt


def test_new_device() -> None:
    _round_trip(_new())


def _line(function: int, *edits: tuple[str, str]) -> tuple[Edit, ...]:
    """The first line of display level 1 with this function."""
    return (
        (T.LINE, 0, "text_1", "Küche"),
        (T.LINE, 0, "text_2", "Kitchen"),
        (T.LINE, 0, "text_x", "2"),
        (T.LINE, 0, "function", str(function)),
        *((T.LINE, 0, key, value) for key, value in edits),
    )


def _value(value_type: int, *edits: tuple[str, str]) -> tuple[Edit, ...]:
    return _line(4, ("function.value_type", str(value_type)), *edits)


KNOB = ("function.knob", "1")
ALARM = (
    ("function.alarm", "1"),
    ("alarm.text_1", "Sturm"),
    ("alarm.text_2", "Storm"),
    ("alarm.priority", "12"),
    ("alarm.illumination", "2"),
    ("alarm.signal", "3"),
    ("alarm.return", "1"),
    ("alarm.acknowledge", "0"),
)


@pytest.mark.parametrize(
    "edits",
    [
        pytest.param(_line(0), id="no function"),
        pytest.param(_line(1, ("function.date_x", "7")), id="date"),
        pytest.param(_line(2, ("function.time_x", "9")), id="time"),
        pytest.param(
            _line(3, ("function.date_x", "12"), ("function.time_x", "3")),
            id="date and time",
        ),
        pytest.param(
            _value(
                2,
                ("function.digits_before", "2"),
                ("function.digits_after", "1"),
                ("function.value_x", "15"),
                KNOB,
                ("function.minimum", "-12.50"),
                ("function.maximum", "99.25"),
                *ALARM,
                ("alarm.limit", "21.50"),
                ("alarm.comparison", "1"),
            ),
            id="EIS 5",
        ),
        pytest.param(
            _value(3, KNOB, ("function.maximum", "60"), *ALARM, ("alarm.limit", "40")),
            id="EIS 6 percent",
        ),
        pytest.param(
            _value(
                3,
                ("function.display_format", "2"),
                KNOB,
                ("function.maximum", "240"),
                *ALARM,
                # The device keeps 360 degrees in one byte, not every number of them.
                ("alarm.limit", "119"),
            ),
            id="EIS 6 degrees",
        ),
        pytest.param(
            _value(
                3,
                ("function.display_format", "0"),
                KNOB,
                ("function.minimum", "10"),
                *ALARM,
                ("alarm.limit", "255"),
            ),
            id="EIS 6 raw",
        ),
        pytest.param(
            _value(
                3,
                ("function.display_format", "4"),
                ("function.bit", "7"),
                ("function.off_1", "zu"),
                ("function.off_2", "closed"),
                ("function.on_1", "offen"),
                ("function.on_2", "open"),
            ),
            id="EIS 6 bit",
        ),
        pytest.param(
            _value(4, KNOB, ("function.minimum", "-0.5"), ("function.maximum", "2.25")),
            id="EIS 9",
        ),
        pytest.param(
            _value(
                6, KNOB, ("function.minimum", "-300"), *ALARM, ("alarm.limit", "-5")
            ),
            id="EIS 10 signed",
        ),
        pytest.param(_value(7, KNOB, ("function.maximum", "65535")), id="EIS 10"),
        pytest.param(
            _value(9, KNOB, ("function.minimum", "-70000"), *ALARM), id="EIS 11 signed"
        ),
        pytest.param(
            _value(10, KNOB, ("function.maximum", "4000000000"), *ALARM), id="EIS 11"
        ),
        pytest.param(
            _value(13, KNOB, ("function.minimum", "-128"), *ALARM), id="EIS 14 signed"
        ),
        pytest.param(_value(14, KNOB, ("function.maximum", "200")), id="EIS 14"),
        pytest.param(
            _line(
                5,
                ("function.off_1", "zu"),
                ("function.on_2", "open"),
                ("function.knob", "0"),
                *ALARM,
                ("alarm.activation", "0"),
            ),
            id="switch, alarm on a 0 telegram",
        ),
        pytest.param(_line(5, *ALARM), id="switch, alarm on a 1 telegram"),
        pytest.param(
            _line(
                6,
                ("function.minimum", "10"),
                ("function.maximum", "90"),
                ("function.step", "5"),
                ("function.value_x", "20"),
            ),
            id="brightness",
        ),
        pytest.param(
            _line(7, ("function.up_1", "Hoch"), ("function.stop_2", "Halt")), id="blind"
        ),
        pytest.param(_line(8, ("function.length", "10")), id="ASCII"),
        pytest.param(
            _line(9, ("function.length", "1"), ("function.polarity", "1")),
            id="ASCII with feedback",
        ),
        pytest.param(
            _line(
                10,
                ("function.scene", "64"),
                ("function.selection", "1"),
                ("function.recall_1", "Los"),
            ),
            id="light scene",
        ),
        pytest.param(
            _line(11, ("function.forced_on_1", "An"), ("function.toggle_2", "Swap")),
            id="forced control",
        ),
        pytest.param(_line(12, ("function.title_x", "8")), id="submenu"),
        pytest.param(
            _line(12, ("function.knob", "5"), ("function.title", "0")),
            id="light scene page",
        ),
        pytest.param(_line(12, ("function.knob", "4")), id="alarm page"),
        pytest.param(_line(12, ("function.knob", "6")), id="back"),
        pytest.param(_line(13, ("function.value_x", "4")), id="access control"),
        pytest.param(_line(13, ("function.shown", "1")), id="access control state"),
    ],
)
def test_line_of_display_level_1(edits: tuple[Edit, ...]) -> None:
    _round_trip(_edit(_new(), *edits))


def test_lines_of_a_submenu() -> None:
    device = _edit(_new(), *_line(12))
    (level_1,) = _of_type(device, T.DISPLAY_LEVEL_1)
    device.add(level_1, T.LINE)
    (level_2,) = _of_type(device, T.DISPLAY_LEVEL_2)
    device.add(level_2, T.LINE)
    below = [h for h in _of_type(device, T.LINE) if device.record(h).parent == level_2]
    assert len(below) == 2
    device.set(below[0], "function", "5", confirm=True)
    device.set(below[1], "function", "4", confirm=True)
    device.set(below[1], "function.alarm", "1", confirm=True)
    rebuilt = _round_trip(device)
    assert len(_of_type(rebuilt, T.LINE)) == 4


def _controller(*edits: tuple[str, str]) -> tuple[Edit, ...]:
    return tuple((T.CONTROLLER_FUNCTION, 0, key, value) for key, value in edits)


def _setpoints(*edits: tuple[str, str]) -> tuple[Edit, ...]:
    return tuple((T.CONTROLLER_SETPOINTS, 0, key, value) for key, value in edits)


HEATING = ("operation_mode", "0")
COOLING = ("operation_mode", "1")
BOTH = ("operation_mode", "2")


@pytest.mark.parametrize(
    "edits",
    [
        pytest.param(
            _controller(
                HEATING,
                ("mode_switching", "1"),
                ("heating_type", "5"),
                ("heating_band", "33"),
                ("heating_reset_time", "77"),
                ("switch_off", "1"),
                ("valve_protection", "1"),
            ),
            id="heating",
        ),
        pytest.param(
            _controller(HEATING, ("heating_control", "1")), id="heating with PWM"
        ),
        pytest.param(
            (
                *_controller(COOLING, ("cooling_control", "2")),
                (T.CONTROLLER_OUTPUT_STATUS, 0, "status", "2"),
                (T.CONTROLLER_OUTPUT_STATUS, 0, "single_status", "6"),
            ),
            id="2-point cooling",
        ),
        pytest.param(
            _controller(
                BOTH,
                ("heating_control", "2"),
                ("heating_lower_hysteresis", "-12"),
                ("cooling_control", "2"),
                ("automatic_transmission", "1"),
                ("cyclical_transmission", "9"),
            ),
            id="2-point heating and cooling",
        ),
        pytest.param(
            (
                *_controller(BOTH, ("switch_over", "1"), ("mode_after_reset", "2")),
                *_setpoints(
                    ("base_temperature", "23.5"),
                    ("shift_permanent", "1"),
                    ("base_setpoint_change", "0"),
                    ("standby_change", "2"),
                    ("night_change", "2"),
                    ("frost_protection", "9"),
                    ("heat_protection", "41"),
                    ("dead_band_position", "1"),
                    ("dead_band", "35"),
                    ("dead_band_shift", "2"),
                    ("transmission_change", "4"),
                    ("cyclical_transmission", "8"),
                    ("standby_lowering", "-128"),
                    ("night_lowering", "0"),
                    ("standby_boost", "11"),
                    ("night_boost", "127"),
                ),
            ),
            id="setpoints",
        ),
        pytest.param(
            (
                *_controller(BOTH, ("common_object", "1")),
                (T.CONTROLLER_OUTPUT_STATUS, 0, "common_output", "0"),
            ),
            id="common inverted output",
        ),
        pytest.param(
            (
                (T.CONTROLLER_FUNCTIONALITY, 0, "mode_after_reset", "4"),
                (T.CONTROLLER_FUNCTIONALITY, 0, "presence_detection", "1"),
                (T.CONTROLLER_FUNCTIONALITY, 0, "comfort_extension_length", "45"),
                (T.CONTROLLER_OUTPUT_STATUS, 0, "heating_message", "0"),
                (T.CONTROLLER_OUTPUT_STATUS, 0, "heating_output", "0"),
                (T.CONTROLLER_OUTPUT_STATUS, 0, "status", "0"),
            ),
            id="functionality and outputs",
        ),
    ],
)
def test_controller(edits: tuple[Edit, ...]) -> None:
    _round_trip(_edit(_new(), *edits))


def _key(function: int, *edits: tuple[str, str]) -> tuple[Edit, ...]:
    """Key 3 with this function."""
    return (
        (T.BUTTON, 2, "function", str(function)),
        *((T.BUTTON, 2, f"function.{key}", value) for key, value in edits),
    )


@pytest.mark.parametrize(
    "edits",
    [
        pytest.param(_key(0, ("status_led", "0")), id="no function, LED off"),
        pytest.param(
            _key(1, ("press", "0"), ("release", "3"), ("status_led", "1")), id="switch"
        ),
        pytest.param(
            _key(
                2,
                ("command", "1"),
                ("brighter", "0"),
                ("stop_telegram", "0"),
                ("dimming_factor", "255"),
            ),
            id="brighter",
        ),
        pytest.param(
            _key(2, ("command", "0"), ("darker", "3"), ("repetition", "1")), id="darker"
        ),
        pytest.param(
            _key(
                3,
                ("long_base", "4"),
                ("long_factor", "20"),
                ("direction", "0"),
                ("slat_base", "0"),
                ("slat_factor", "99"),
            ),
            id="blind",
        ),
        pytest.param(_key(3, ("concept", "0")), id="blind, move and step"),
        pytest.param(_key(4, ("scene", "64"), ("memory", "1")), id="light scene"),
        pytest.param(_key(5, ("value", "128")), id="value"),
        pytest.param(
            _key(5, ("adjustment", "1"), ("interval", "3"), ("step", "1")),
            id="value, adjustable",
        ),
        pytest.param(_key(7, ("mode", "3"), ("status_led", "0")), id="operating mode"),
    ],
)
def test_key_function(edits: tuple[Edit, ...]) -> None:
    _round_trip(_edit(_new(), *edits))


@pytest.mark.parametrize(
    "edits",
    [
        (("function", "0"),),
        (("function", "1"), ("function.command", "3")),
        (
            ("function", "2"),
            ("function.command", "2"),
            ("function.brighter", "2"),
            ("function.darker", "5"),
            ("function.repetition", "1"),
        ),
        (
            ("function", "3"),
            ("function.command", "1"),
            ("function.long_base", "4"),
            ("function.slat_factor", "12"),
        ),
        (("function", "3"), ("function.concept", "0")),
    ],
    ids=["no function", "switch", "dim", "blind", "blind, move and step"],
)
def test_rocker_function(edits: tuple[tuple[str, str], ...]) -> None:
    device = _edit(
        _new(),
        (T.PUSH_BUTTON_ACTUATION, 0, "rocker_1", "2"),
        # An unused rocker stays unused.
        (T.PUSH_BUTTON_ACTUATION, 0, "rocker_4", "0"),
        *((T.ROCKER, 0, key, value) for key, value in edits),
    )
    rebuilt = _round_trip(device)
    assert len(_of_type(rebuilt, T.BUTTON)) == 4


def _analog_key(
    kind: int, led: int = 0, *, linked: bool = True, **fields: str
) -> Device:
    """Key 3 as an analog value transmitter with the value object of its ``kind``, which the
    model does not offer: a configuration of the plug-in has it."""
    device = _edit(_new(), *_key(1))
    key = _of_type(device, T.BUTTON)[2]
    (switch,) = device.element(key).children(T.BUTTON_SWITCH)
    switch.delete()
    function = device.element(device.create(key, T.BUTTON_ANALOG_VALUE))
    function.put(param(4), kind)
    function.put(param(5), led)
    device.element(key).put(param(4), 6)
    device.element(key).put(param(3), function.handle)
    for field, value in fields.items():
        device.set(function.handle, field, value)
    records: list[Record] = []
    for record in device.stream().records:
        if record.record_type == T.COM_OBJECT and record.parent == key:
            if not linked:
                continue
            params = list(record.params)
            params[7], params[8] = 9, 0x13
            strings = list(record.strings)
            strings[1] = ANALOG_KINDS[kind]
            record = replace(record, params=tuple(params), strings=tuple(strings))
        records.append(record)
    return Device.read(replace(device.stream(), records=tuple(records)))


ANALOG_KINDS = (
    "Temperaturwertgeber, EIS 5",
    "Helligkeitswertgeber (EIS 5)",
    "Wertgeber, Eis10",
)


@pytest.mark.parametrize(
    ("kind", "led", "fields"),
    [
        pytest.param(0, 0, {"temperature": "21"}, id="temperature"),
        pytest.param(
            0,
            3,
            {"temperature": "40", "adjustment": "1", "interval": "1"},
            id="temperature, adjustable",
        ),
        pytest.param(1, 1, {"brightness": "1500"}, id="brightness"),
        pytest.param(2, 0, {"value": "65535"}, id="EIS 10"),
        pytest.param(
            2,
            2,
            {"value": "258", "adjustment": "1", "interval": "2", "steps": "11"},
            id="EIS 10, adjustable",
        ),
    ],
)
def test_analog_value_key(kind: int, led: int, fields: dict[str, str]) -> None:
    rebuilt = _round_trip(_analog_key(kind, led, **fields))
    (function,) = _of_type(rebuilt, T.BUTTON_ANALOG_VALUE)
    key = rebuilt.record(rebuilt.record(function).parent)
    assert (key.params[4], key.params[2], key.params[3]) == (3, function, 6)
    (row,) = (r for r in rebuilt.fields(key.handle) if r.key == "function")
    shown = {str(choice.value): choice.text.en for choice in row.choices}
    assert shown[row.value] == "Analog value transmitter"
    # It can be replaced by another function, and is not offered any more then.
    rebuilt.set(key.handle, "function", "1", confirm=True)
    (row,) = (r for r in rebuilt.fields(key.handle) if r.key == "function")
    assert "6" not in {str(choice.value) for choice in row.choices}


def test_analog_value_key_without_an_object() -> None:
    rebuilt = _round_trip(_analog_key(0, linked=False))
    (function,) = _of_type(rebuilt, T.BUTTON_ANALOG_VALUE)
    key = rebuilt.record(function).parent
    assert [item for item in rebuilt.objects() if item.owner == key] == []


def test_the_longest_interval_of_an_analog_value_key_comes_back_as_the_shortest() -> (
    None
):
    """The device gets the same bits for 0.5 s and for 3 s."""
    images = [
        _image(list(_analog_key(1, adjustment="1", interval=i).stream().records))
        for i in ("0", "3")
    ]
    assert images[0] == images[1]


def _controller_rocker() -> Device:
    """Rocker 1 as the operation of the controller, which the model does not offer."""
    device = _edit(_new(), (T.PUSH_BUTTON_ACTUATION, 0, "rocker_1", "2"))
    (rocker,) = _of_type(device, T.ROCKER)
    device.set(rocker, "function", "0", confirm=True)
    (none,) = _of_type(device, T.ROCKER_NONE)
    device.remove(none)
    function = device.create(rocker, T.ROCKER_CONTROLLER)
    device.element(rocker).put(param(4), 4)
    device.element(rocker).put(param(3), function)
    (status,) = _of_type(device, T.ROCKER_STATUS)
    records = [
        r
        for r in device.stream().records
        if not (r.record_type == T.COM_OBJECT and r.parent == status)
    ]
    return Device.read(replace(device.stream(), records=tuple(records)))


def test_controller_rocker() -> None:
    rebuilt = _round_trip(_controller_rocker())
    (function,) = _of_type(rebuilt, T.ROCKER_CONTROLLER)
    rocker = rebuilt.record(rebuilt.record(function).parent)
    assert (rocker.params[4], rocker.params[2], rocker.params[3]) == (1, function, 4)
    (row,) = (r for r in rebuilt.fields(rocker.handle) if r.key == "function")
    shown = {str(choice.value): choice.text.en for choice in row.choices}
    assert shown[row.value] == "Mode-alteration"
    # It can be replaced by another function, and is not offered any more then.
    rebuilt.set(rocker.handle, "function", "1", confirm=True)
    (row,) = (r for r in rebuilt.fields(rocker.handle) if r.key == "function")
    assert "4" not in {str(choice.value) for choice in row.choices}
    assert len(_of_type(rebuilt, T.BUTTON)) == 6


def test_a_rocker_with_an_unknown_function_still_switches() -> None:
    device = _edit(_new(), (T.PUSH_BUTTON_ACTUATION, 0, "rocker_2", "2"))
    result, rebuilt = _damaged(device, (KEY_3, 0, b"\x77"))
    (default,) = result.defaults
    assert default.german == "Wippe 2: Funktion der Wippe = Schalten"
    assert len(_of_type(rebuilt, T.ROCKER_SWITCH)) == 1


@pytest.mark.parametrize("mode", ["0", "1"])
def test_push_button_lock(mode: str) -> None:
    blocked = (
        (T.PUSH_BUTTON_DISABLE, 0, "rocker_2_blocked", "1"),
        (T.PUSH_BUTTON_DISABLE, 0, "rocker_4_blocked", "1"),
    )
    _round_trip(
        _edit(
            _new(),
            (T.PUSH_BUTTON_DISABLE, 0, "blocking", mode),
            (T.PUSH_BUTTON_DISABLE, 0, "polarity", "0"),
            *(blocked if mode == "0" else ()),
        )
    )


@pytest.mark.parametrize(
    "edits",
    [
        (("switching_value", "0"), ("reset_value", "1")),
        (("data_format", "1"), ("value", "42")),
    ],
    ids=["switching", "value"],
)
def test_push_button_module(edits: tuple[tuple[str, str], ...]) -> None:
    device = _new()
    (system,) = _of_type(device, T.SYSTEM)
    folder = device.create(system, T.HARDWARE_MODULE_FOLDER)
    module = device.add(folder, T.MODULE_ROCKERS)
    for key, value in (("alarm", "1"), ("operation_led", "0"), *edits):
        device.set(module, key, value, confirm=True)
    # The compiler needs a register of the module, which the model does not make.
    records = list(device.stream().records)
    register = next(r for r in records if r.record_type == T.REGISTER)
    records.append(replace(register, handle=device.next_handle, parent=module))
    _round_trip(Device.read(replace(device.stream(), records=tuple(records))))


@pytest.mark.parametrize("arrangement", ["0", "1", "2", "3", "4", "5"])
def test_columns_of_display_level_0(arrangement: str) -> None:
    device = _edit(_new(), (T.DISPLAY_LEVEL_0, 0, "arrangement", arrangement))
    for handle in _of_type(device, T.DISPLAY_LEVEL_0_LINE):
        device.set(handle, "function", "1", confirm=True)
        for row in device.fields(handle):
            # The last column for the text, the one before for the value.
            if row.key == "text_x":
                device.set(handle, "text_x", str(row.maximum))
            if row.key == "value_x" and row.maximum is not None:
                device.set(handle, "value_x", str(row.maximum - 1))
        device.set(handle, "digits_before", "2")
        device.set(handle, "digits_after", "0")
    _round_trip(device)


@pytest.mark.parametrize(
    "edits",
    [
        (
            (T.DISPLAY, 0, "standby", "2"),
            (T.DISPLAY, 0, "standby_time", "1"),
            (T.DISPLAY, 0, "backlight", "3"),
            (T.DISPLAY, 0, "backlight_polarity", "0"),
            (T.DISPLAY, 0, "brightness", "1"),
            (T.DISPLAY, 0, "brightness_object", "1"),
            (T.DISPLAY, 0, "brightness_polarity", "0"),
            (T.DISPLAY, 0, "controller_mode", "1"),
            (T.DISPLAY, 0, "fan", "1"),
            (T.DISPLAY, 0, "fan_value", "1"),
            (T.DISPLAY, 0, "language", "1"),
            (T.DISPLAY, 0, "language_object", "1"),
            (T.DISPLAY, 0, "language_polarity", "0"),
        ),
        (
            (T.DISPLAY, 0, "backlight", "2"),
            (T.DISPLAY, 0, "backlight_time", "0"),
            (T.DISPLAY, 0, "release_object", "1"),
            (T.DISPLAY, 0, "house", "1"),
            (T.DISPLAY, 0, "house_polarity", "0"),
            (T.DISPLAY, 0, "controller_symbols", "0"),
            (T.DISPLAY, 0, "knob_light", "2"),
            (T.DISPLAY, 0, "system_ok_1", "Gut"),
            (T.DISPLAY, 0, "system_ok_2", "fine"),
        ),
        (
            (T.DISPLAY_LEVEL_0, 0, "master", "1"),
            (T.DISPLAY_LEVEL_0, 0, "master_switch", "0"),
            (T.DISPLAY_LEVEL_0, 0, "outdoor", "1"),
        ),
        (
            (T.DISPLAY_LEVEL_0, 0, "master", "1"),
            (T.DISPLAY_LEVEL_0, 0, "master_format", "1"),
        ),
        (
            (T.ROOM_CONTROL_UNIT, 0, "date", "3"),
            (T.ROOM_CONTROL_UNIT, 0, "time", "0"),
            (T.ROOM_CONTROL_UNIT, 0, "am_pm", "1"),
            (T.ROOM_CONTROL_UNIT, 0, "signal_2_tone_level", "2"),
            (T.ROOM_CONTROL_UNIT, 0, "signal_3_volume", "3"),
            (T.ROOM_TEMPERATURE, 0, "registration", "2"),
            (T.ROOM_TEMPERATURE, 0, "ratio", "7"),
            (T.ROOM_TEMPERATURE, 0, "adjustment_internal", "-128"),
            (T.ROOM_TEMPERATURE, 0, "adjustment_external", "127"),
            (T.ROOM_TEMPERATURE, 0, "request_time", "255"),
        ),
        (
            (T.ROOM_TEMPERATURE, 0, "registration", "1"),
            (T.ROOM_TEMPERATURE, 0, "cyclical_sending", "0"),
            (T.CALL_SYSTEM, 0, "lcd_illumination", "2"),
            (T.CALL_SYSTEM, 0, "acoustic_signal", "0"),
            (T.CALL_SYSTEM_MESSAGE, 4, "language_2_line_4", "Bye"),
        ),
    ],
    ids=["standby", "backlight", "switching", "values", "room", "call system"],
)
def test_room_unit(edits: tuple[Edit, ...]) -> None:
    _round_trip(_edit(_new(), *edits))


@pytest.mark.parametrize(
    "edits",
    [
        (("switching_value", "0"), ("reset", "1")),
        (("data_format", "1"), ("value", "17")),
    ],
    ids=["switching", "value"],
)
def test_alarm_on_removing_the_application_module(
    edits: tuple[tuple[str, str], ...],
) -> None:
    device = _edit(
        _new(),
        (T.SYSTEM, 0, "alarm", "1"),
        *((T.SYSTEM, 0, key, value) for key, value in edits),
    )
    # A second download gives the object of this alarm another place in the memory.
    _round_trip(device, again=False)


def test_light_scenes() -> None:
    device = _edit(
        _new(),
        (T.SCENE_FUNCTION, 0, "function", "1"),
        (T.SCENE_FUNCTION, 0, "delay", "2.5"),
        (T.SCENE_FUNCTION, 0, "output_1_off_1", "zu"),
        (T.SCENE_FUNCTION, 0, "output_3_data_type", "2"),
        (T.SCENE_FUNCTION, 0, "output_3_value_type", "2"),
        (T.SCENE_FUNCTION, 0, "output_12_data_type", "2"),
        (T.SCENE_FUNCTION, 0, "output_12_value_type", "2"),
    )
    (function,) = _of_type(device, T.SCENE_FUNCTION)
    device.add(function, T.SCENE)
    _edit(
        device,
        (T.SCENE, 0, "request", "1"),
        (T.SCENE, 0, "output_1_send", "1"),
        (T.SCENE, 0, "output_1_switch", "0"),
        (T.SCENE, 1, "text_1", "Kino"),
        (T.SCENE, 1, "output_3_send", "1"),
        (T.SCENE, 1, "output_3_byte", "200"),
        (T.SCENE, 1, "output_12_send", "1"),
        (T.SCENE, 1, "output_12_byte", "1"),
    )
    _round_trip(device)


def test_group_addresses_and_internal_groups() -> None:
    device = _new()
    first, second, third = [
        item.number for item in device.objects() if item.function == "Schalten, EIS 1"
    ][:3]
    device.set_links(first, [0x0901, 0x0A02, 0x7FFF])
    device.set_links(second, [0x0A02])
    group = device.create_internal_group("Kitchen")
    device.link_internal_group(first, group)
    device.link_internal_group(third, group)
    rebuilt = _round_trip(device)
    links = {item.number: item for item in rebuilt.objects()}
    assert links[first].links == ((0x0901, True), (0x0A02, False), (0x7FFF, False))
    # Both objects are still in the same group.
    assert links[first].internal_links == links[third].internal_links
    assert links[third].internal_first and not links[first].internal_first


# Damaged memories. A place is a part of the memories and an offset in it.

LINE, POINT, ALARM_RECORD = "display line 1", "its data point", "its alarm"
DESCRIPTOR, KEY_3 = "its descriptor", "key 3"
CONTROLLER = "temperature controller"
FLASH = "room unit flash"


def _damaged(
    device: Device, *changes: tuple[str, int, bytes]
) -> tuple[Reconstruction, Device]:
    """The device rebuilt after the bytes at these places were changed."""
    records = list(device.stream().records)
    image = _image(records)
    flash, upc = bytearray(image.flash), bytearray(image.upc)

    def module(kind: int) -> int:
        """The offset of the module of this type in the UP controller's software."""
        table = int.from_bytes(image.konfig[0x20:0x24], "little") - 0x6034
        words = [
            int.from_bytes(upc[at : at + 2], "little")
            for at in range(table, table + 0x20, 2)
        ]
        bases = [2 * word - 0x6034 for word in words[1 : words[0] + 1]]
        return next(
            base
            for base in bases
            if int.from_bytes(upc[base : base + 2], "little") == kind
        )

    places = {
        LINE: lambda: (flash, 0xC49),
        POINT: lambda: (flash, 0x13A9 + 0x1A * (flash[0xC49 + 2] - 1)),
        ALARM_RECORD: lambda: (flash, 0x25F2),
        FLASH: lambda: (flash, 0),
        # The display line has the number 4 in the descriptors.
        DESCRIPTOR: lambda: (
            upc,
            next(at for at in range(0x7B46 - 0x6034, len(upc), 8) if upc[at + 1] == 4),
        ),
        KEY_3: lambda: (upc, module(0x43) + 0x5D0 + 2 * 14),
        CONTROLLER: lambda: (upc, module(0x10)),
    }
    for place, offset, data in changes:
        memory, start = places[place]()
        memory[start + offset : start + offset + len(data)] = data
    result = reconstruct(replace(image, flash=bytes(flash), upc=bytes(upc)))
    completed = with_framework(result, records)
    return result, Device.read(replace(device.stream(), records=tuple(completed)))


HUGE = b"\xff\xff\xff\x7f"
_ALARM_LINE = _line(5, *ALARM)
_FLOAT_ALARM_LINE = _value(2, *ALARM)


@pytest.mark.parametrize(
    ("edits", "place", "offset", "data", "default"),
    [
        # A display line: its columns, digits, text length and function.
        (_line(5), LINE, 3, b"\x40", "Zeile 1: X-Position des Textes (1..22) = 1"),
        (_line(5), LINE, 4, b"\x40", "Zeile 1: X-Position des Wertes (1..22) = 1"),
        (_line(12), LINE, 4, b"\x40", "X-Position der Überschrift (1..22) = 3"),
        (_line(1), LINE, 0, b"\xa0", "Zeile 1: Zeilenfunktion = Keine Funktion"),
        (_line(5), LINE, 1, b"\x60", "Zeile 1: Service-Zeile = Nein"),
        (_line(8), LINE, 6, b"\0", "Länge des ASCII-Textes (1..14) = 14"),
        (_value(2), LINE, 7, b"\x03", "Nachkommastellen (0..2) = 1"),
        (_value(2), LINE, 6, b"\x02", "Vorkommastellen (1..8) = 3"),
        # Its data point: limits, step, bit, scene.
        (_line(6), POINT, 5, HUGE, "Zeile 1: Maximalwert = 100"),
        (_line(6), POINT, 0x12, bytes(4), "Zeile 1: Schrittweite = 1"),
        (_line(10), DESCRIPTOR, 2, b"\x40", "Lichtszenennummer (1..64) = 1"),
        (_line(10), POINT, 4, b"\x02", "Zeile 1: Auswahlfunktionen = Abrufen"),
        (
            _value(3, ("function.display_format", "4")),
            DESCRIPTOR,
            2,
            b"\x08",
            "Zeile 1: Auszuwertendes Bit = 0",
        ),
        # Its alarm.
        (_ALARM_LINE, ALARM_RECORD, 0, b"\x0c", "Priorität (1..12); 1=niedrigste = 1"),
        (_ALARM_LINE, ALARM_RECORD, 0x11, b"\x61", "Eintreffen eines Alarms = Ein"),
        (_ALARM_LINE, ALARM_RECORD, 0x11, b"\x04", "Akustisches Signal = Signal 1"),
        (_ALARM_LINE, ALARM_RECORD, 0x13, b"\x01\0", "zur Wiedervorlage = 10 min"),
        (_ALARM_LINE, ALARM_RECORD, 6, b"\x02", "Aktivierung des Alarms = 1-Telegramm"),
        (_FLOAT_ALARM_LINE, ALARM_RECORD, 0xA, b"\0", "wenn Objektwert = >="),
        # A key: its function, LED and the settings of its function.
        (_key(1), KEY_3, 0, b"\x77", "Taste 3: Funktion der Taste = Schalten/Tasten"),
        (_key(1), KEY_3, 1, b"\x07", "Funktion der Status-LED = Betätigungsanzeige"),
        (_key(2), KEY_3, 4, b"\0", "Schalten und Dimmen, Faktor (1..255) = 4"),
        (_key(2), KEY_3, 2, b"\x10", "Taste 3: Heller dimmen um = 100%"),
        (_key(3), KEY_3, 2, b"\x03", "Kurz- und Langzeitbetrieb, Basis = 100 ms"),
        (_key(4), KEY_3, 3, b"\x40", "Taste 3: Lichtszene (1..64) = 1"),
        (
            _key(5, ("adjustment", "1")),
            KEY_3,
            2,
            b"\0",
            "Taste 3: Schrittweite (1..10) = 10",
        ),
        # The temperature controller.
        ((), CONTROLLER, 0x50, b"\x0f", "Betriebsart = Heizen"),
        ((), CONTROLLER, 0x50, b"\xc1", "Bedienung Regler sperrbar = Nein"),
        ((), CONTROLLER, 0x56, b"\x03", "Art der Heizregelung = Stetige PI-Regelung"),
        ((), CONTROLLER, 0x57, b"\x09", "Heizen (10..127) * 0.1 K = 50"),
        ((), CONTROLLER, 0x6C, b"\x30", "Anwesenheitserfassung = Keine"),
        ((), CONTROLLER, 0x55, b"\x30", "Status Regler = Kein Status"),
        ((), CONTROLLER, 0x6E, b"\0\0", "nach Reset (7,0..40,0) * 1 °C = 21"),
        # The room unit.
        ((), FLASH, 0x53, b"\0\0", "Raumbediengerät: Tonhöhe = Mittel"),
        ((), FLASH, 0x55, b"\x09", "Raumbediengerät: Lautstärke = Mittel"),
        ((), FLASH, 0x56, b"\x02", "Tondauer (0,3..25,5) * 1 sek = 1"),
        ((), FLASH, 0xDB, b"\x07", "Display: Zeit ohne Bedienung = 30 min"),
        ((), FLASH, 0xD9, b"\x07", "Display: Kontrast = Mittel"),
        ((), FLASH, 0xDA, b"\x07", "Automatisch zur Display-Ebene 0 = 5 min"),
        ((), FLASH, 0xD8, b"\x07", "Display: Sprachen-Vorgabe = Sprache 1"),
        ((), FLASH, 0x4D, b"\xff", "'Langen Tastendruck' (0,4..5) * 1 sek = 0.6"),
        ((), FLASH, 0x4F, b"\0", "Empfindlichkeit des Drehknopfes = Hoch"),
        ((), FLASH, 0xC29, b"\x50", "Zeile 1: Zeilenfunktion = Datum + Uhrzeit"),
        ((), FLASH, 0x26FA, b"\x67", "Eintreffen eines Rufes = Ein"),
        ((), FLASH, 0x26FA, b"\x04", "Rufsystem: Akustisches Signal = Signal 1"),
    ],
)
def test_a_value_without_a_meaning_becomes_the_default_and_is_named(
    edits: tuple[Edit, ...], place: str, offset: int, data: bytes, default: str
) -> None:
    device = _edit(_new(), *edits)
    result, rebuilt = _damaged(device, (place, offset, data))
    assert any(default in line.german for line in result.defaults), result.defaults
    # Every value shown is one that can be chosen.
    for handle in _elements(rebuilt).values():
        for row in rebuilt.fields(handle):
            if row.choices:
                assert row.value in {str(c.value) for c in row.choices}, row.key


@pytest.mark.parametrize(
    ("edits", "place", "offset", "data"),
    [
        pytest.param(
            _line(5), POINT, 1, b"\xff\xff\xff\0", id="texts outside the flash"
        ),
        pytest.param(_line(5), LINE, 2, b"\xff", id="data point outside its table"),
        pytest.param(_line(5), DESCRIPTOR, 1, b"\xff", id="line without descriptor"),
        pytest.param(_line(5), DESCRIPTOR, 0, b"\x63", id="unknown data point type"),
    ],
)
def test_a_line_that_leads_nowhere_fails_the_reconstruction(
    edits: tuple[Edit, ...], place: str, offset: int, data: bytes
) -> None:
    device = _edit(_new(), *edits)
    with pytest.raises(ReconstructionError, match="room unit could not"):
        _damaged(device, (place, offset, data))


def test_an_alarm_the_up_controller_does_not_know_is_left_out() -> None:
    device = _edit(_new(), *_ALARM_LINE)
    # Alarm record 1 names a data point no alarm of the UP controller has.
    result, rebuilt = _damaged(device, (ALARM_RECORD, 0x15, b"\xfe"))
    assert result.defaults == ()
    assert not _of_type(rebuilt, T.ALARM_MESSAGE)
    (line,) = _of_type(rebuilt, T.LINE)
    assert rebuilt.value(line, "function.alarm") == "0"
    assert rebuilt.value(line, "function.off_1") == "Aus"
