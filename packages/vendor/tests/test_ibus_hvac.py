"""The requests of the ABB FCC/S, HCC/S and VC/S against a device that answers them."""

from __future__ import annotations

import struct
from collections.abc import Iterable, Mapping

import pytest

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR, hvac
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.hvac import (
    ACTIVE_WHEN,
    CLOSED,
    CONTINUOUS_FAN,
    DEFINITIONS,
    DISABLED,
    FAN_MODES,
    FULL_RANGE,
    FUNCTIONS,
    HEATING_COOLING_MODES,
    INPUT_TYPES,
    MERGED,
    NO_ALARM,
    NO_ALERTS,
    NO_CONTROLLER,
    NO_MONITORING,
    NOT_AVAILABLE,
    OFF,
    ON,
    OPENED,
    OPERATING_MODES,
    PWM_VALVES,
    RCU_FAN_STAGES,
    REACTIONS,
    READ_ONLY,
    RELAY_TYPES,
    RUNNING,
    SENSOR_TYPES,
    STAGE_FAN,
    STAGE_OUTPUTS,
    SYSTEMS,
    TEMPERATURE_ERROR,
    TOOL_ACCESS,
    VOLTAGE,
    CircuitController,
    RoomController,
    device,
    examples,
)
from xknxeditor.vendor.ibus.model import (
    IbusError,
    Label,
    PageState,
    ParamValue,
    Row,
    Values,
)

COOLING, HEATING = HEATING_COOLING_MODES[0], HEATING_COOLING_MODES[1]


class FakeHvac:
    """Answers as the device: its parameters by part, its states by request (the request
    without its first byte, in hex)."""

    def __init__(
        self,
        parameters: bytes | bytearray,
        states: Mapping[str, bytes] | None = None,
        *,
        defaults: bool = False,
    ) -> None:
        self.parameters = bytes(parameters)
        self.states = dict(states or {})
        self.defaults = defaults
        self.parts: list[int] = []
        self.requests: list[str] = []

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        raise AssertionError("no property read")

    async def write_property(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        count: int = 1,
        start_index: int = 1,
        verify: bool = True,
    ) -> bytes:
        raise AssertionError("no property write")

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        assert object_index == 7
        if property_id == 204:
            assert len(data) == 1
            self.parts.append(data[0])
            return self.parameters[9 * data[0] : 9 * data[0] + 9]
        assert property_id == 201
        assert data[0] == 0
        key = data[1:].hex(" ")
        self.requests.append(key)
        if key in self.states:
            return self.states[key]
        if data[1] >> 4 != 4:
            return b"\x00"
        if self.defaults:
            return bytes(3 if (data[1] & 0xF) in (11, 12) else 9)
        raise AssertionError(f"unexpected request {key}")

    @property
    def commands(self) -> list[str]:
        return [r for r in self.requests if not r.startswith("4")]


class RecordingBus(Bus):
    """A bus that notes its pauses instead of waiting."""

    def __init__(self, fake: FakeHvac) -> None:
        super().__init__(fake, interval=0)
        self.sleeps: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)


def _room(number: int = 0xA0B0) -> RoomController:
    found = device(ABB, number, 0x10)
    assert isinstance(found, RoomController)
    return found


def _circuit(number: int = 0xA0BA) -> CircuitController:
    found = device(ABB, number, 0x10)
    assert isinstance(found, CircuitController)
    return found


async def _read(
    found: RoomController | CircuitController,
    fake: FakeHvac,
    page: str,
    channel: int = 0,
) -> PageState:
    return await found.read(RecordingBus(fake), page, channel)


async def _run(
    found: RoomController | CircuitController,
    fake: FakeHvac,
    page: str,
    action: str,
    channel: int = 0,
    args: Mapping[str, ParamValue] | None = None,
    row: str | None = None,
) -> None:
    result = await found.run(
        RecordingBus(fake), page, action, channel, args or {}, row=row
    )
    assert result is None


def _fccs() -> bytearray:
    """FCC/S 1.1.1.1: a 2-pipe controller, heating on output A, cooling and both additional
    stages on output B, window, dew point and level monitored."""
    data = bytearray(436)
    data[5] = 2
    data[8:14] = bytes((0, 0, 0x00, 0xA9, 0x09, 0x01))
    data[27] = 0x3C
    data[60] = 7
    data[72:75] = bytes((2, 5, 10))
    data[80] = 0
    data[92] = 3
    data[104] = 1
    data[128:130] = bytes((1, 1))
    data[136], data[140] = 5, 1
    data[180], data[185] = 6, 0x11
    data[224], data[228] = 2, 1
    data[268] = 1
    return data


FCCS_STATES = {
    "48 00 00 08": bytes((0, 0x66, 0x08, 0x34, 0x08, 1, 1)),
    "48 00 00 07": bytes((0, 128, 0, 255, 0, 5)),
    "47 00 00 05": bytes((0, 2, 128, 1, 0, 1, 0, 0x42)),
    "45 00 00 01": bytes((0, 191, 0x0C, 1)),
    "49 00 00 00": bytes((0, 0x03)),
    "4b 00 00 00": bytes((0, 1, 0)),
    "48 00 00 0c": bytes((0, 0)),
    "48 00 00 0a": struct.pack("<Bhhhh", 0, 2100, 1900, 1700, 700),
    "48 00 00 09": struct.pack("<BhHhH", 0, 300, 150, 250, 90),
    "46 00 00 00": bytes((0, 0x66, 0x08, 0)),
    "46 01 00 00": bytes((0, 0, 1)),
    "46 02 00 00": bytes((0, 1, 0)),
    "46 03 00 00": bytes((0, 4, 0, 1, 3)),
}


def _vcs() -> bytearray:
    """VC/S 4.2.1, channel C: a 4-pipe controller with relative setpoints and without
    economy mode."""
    data = bytearray(1404)
    data[710] = 0x40
    data[1028:1046] = bytes(
        (21, 25, 3, 5, 2, 4, 17, 15, 26, 28, 0, 0, 0, 0, 0, 0, 0, 0x21)
    )
    data[468] = 8
    data[512] = 1
    return data


VCS_STATES = {
    "48 00 02 08": bytes((0, 0x34, 0x08, 0xFF, 0x7F, 2, 0)),
    "48 00 02 0c": bytes((0, 0x12)),
    "48 00 02 0b": struct.pack("<Bhhhh", 0, 2400, 2600, 2800, 3500),
    "48 00 02 0a": struct.pack("<Bhhhh", 0, 2100, 1900, 1700, 700),
    "48 00 02 09": struct.pack("<BhHhH", 0, 300, 150, 250, 90),
    "48 00 02 07": bytes((0, 0, 64, 0, 0, 0)),
    "48 01 01 08": bytes((0, 0xFF, 0x7F, 0, 0, 0, 0)),
    "46 02 01 00": bytes((0, 4, 0, 0, 2)),
}


def _hccs(*, merged: bool = False) -> bytearray:
    """HCC/S 2.2.2.1: channel B a controller with a flow, an external return flow temperature
    and binary pump status and failure inputs."""
    data = bytearray(724)
    data[5] = 2
    data[17] = 1 if merged else 0
    data[184] = 7
    data[338:340] = bytes((16, 24))
    data[398] = 2
    data[448], data[452] = 5, 1
    data[492] = 8
    data[536] = 7
    data[580] = 7
    data[690:692] = bytes((18, 26))
    return data


HCCS_STATES = {
    "48 00 01 08": bytes((0, 0x66, 0x08, 0x98, 0x08, 1, 1)),
    "45 00 01 01": bytes((0, 255, 0x08, 0)),
    "46 00 01 00": bytes((0, 0x10, 0x0E, 0)),
    "48 01 01 08": bytes((0, 0x34, 0x0B, 0, 0, 0, 1)),
    "48 00 01 0c": bytes((0, 1)),
    "48 00 01 09": struct.pack("<BhHhH", 0, 300, 120, 250, 90),
    "4c 00 01 00": bytes((0, 1, 1)),
    "46 02 01 00": bytes((0, 1, 0)),
    "46 03 01 00": bytes((0, 0, 0)),
    "48 00 00 08": bytes((0, 0xFF, 0x7F, 0xFF, 0x7F, 0, 0)),
    "45 00 00 01": bytes((0, 0, 0, 1)),
    "48 00 00 0c": bytes((0, 0)),
    "48 00 00 09": struct.pack("<BhHhH", 0, 100, 10, 200, 20),
    "4c 00 00 00": bytes((0, 0, 0)),
    "46 02 00 00": bytes((0, 0, 0)),
}


@pytest.mark.parametrize(
    ("number", "name", "channels", "kind"),
    [
        (0xA0B0, "FCC/S 1.1.1.1", (), RoomController),
        (0xA0C5, "FCC/S 1.5.2.1", (), RoomController),
        (0xA0B7, "HCC/S 2.1.1.1", ("A", "B"), CircuitController),
        (0xA0BC, "VC/S 4.2.1", ("A", "B", "C", "D"), RoomController),
    ],
)
def test_device(
    number: int, name: str, channels: tuple[str, ...], kind: type[object]
) -> None:
    for manufacturer in (ABB, BUSCH_JAEGER):
        found = device(manufacturer, number, 0x01)
        assert isinstance(found, kind)
        assert found.product.name == name
        assert found.channels == channels
    assert device(VIMAR, number, 0x10) is None
    assert device(0x0083, number, 0x10) is None


def test_unknown_numbers() -> None:
    assert device(ABB, 0xA0BD, 0x10) is None
    assert device(ABB, 0xA0C3, 0x10) is None
    assert len(examples()) == 15


@pytest.mark.parametrize(
    ("number", "size"),
    [
        (0xA0B0, 436),
        (0xA0B1, 440),
        (0xA0B5, 432),
        (0xA0B6, 408),
        (0xA0C4, 428),
        (0xA0BB, 1400),
        (0xA0BC, 1404),
        (0xA0B7, 724),
        (0xA0BA, 724),
    ],
)
def test_parameter_sizes(number: int, size: int) -> None:
    found = device(ABB, number, 0x10)
    assert isinstance(found, RoomController | CircuitController)
    assert found.size == size


def test_layouts() -> None:
    fccs = _room(0xA0B0).layouts[0]
    assert (fccs.application, fccs.device, fccs.fan, fccs.valves, fccs.purges) == (
        8,
        20,
        52,
        80,
        104,
    )
    assert (fccs.relay, fccs.inputs, fccs.controller) == (128, 136, 312)
    vcs = _room(0xA0BC).layouts
    assert [layout.setpoints for layout in vcs] == [332, 680, 1028, 1376]
    assert (vcs[0].valves, vcs[0].purges, vcs[0].inputs, vcs[0].controller) == (
        46,
        58,
        76,
        208,
    )
    hccs = _circuit().layouts
    assert (hccs[0].application, hccs[0].valves, hccs[0].pump, hccs[0].inputs) == (
        20,
        56,
        84,
        96,
    )
    assert (hccs[0].controller, hccs[1].application) == (316, 372)


async def test_fccs_status() -> None:
    fake = FakeHvac(_fccs(), FCCS_STATES)
    bus = RecordingBus(fake)
    state = await _room().read(bus, "status", 0)
    assert state.values == {
        "status": {
            "function": FUNCTIONS[0],
            "tool_access": TOOL_ACCESS[2],
            "room_temperature": 21.5,
            "fan_automatic": True,
            "window_open": True,
            "forced_operation": True,
            "valve_purge": True,
        },
        "heating_cooling": {
            "mode": HEATING,
            "system": SYSTEMS[0],
            "basic_stage_heating": 50,
            "additional_stage_heating": 100,
            "additional_heating_output": STAGE_OUTPUTS[2],
        },
        "alerts": {"dew_point": False, "level_sensor": True},
        "cyclical_monitoring": {"activated": True},
        "exceeded_cycle_time": {
            "control_value": True,
            "heating_cooling": True,
            "window_contact": False,
        },
    }
    assert state.notes == []
    assert fake.requests == [
        "48 00 00 08",
        "48 00 00 07",
        "47 00 00 05",
        "45 00 00 01",
        "49 00 00 00",
    ]
    assert fake.parts == [0, 1, 3, 8, 10]
    assert bus.sleeps == [0.1] * (len(fake.parts) + len(fake.requests))


async def test_status_of_an_actuator_channel() -> None:
    data = _fccs()
    data[8] = 1
    data[27] = 0x60
    fake = FakeHvac(data, FCCS_STATES)
    state = await _read(_room(), fake, "status")
    assert state.values["status"]["function"] == FUNCTIONS[1]
    assert "room_temperature" not in state.values["status"]
    assert state.values["status"]["window_open"] is True
    assert state.values["heating_cooling"] == {
        "mode": HEATING,
        "system": SYSTEMS[0],
        "basic_stage_heating": 50,
    }
    # The alarms follow the monitoring parameters, the cycle times only on a controller.
    assert state.values["alerts"] == {"dew_point": False, "level_sensor": True}
    assert state.values["exceeded_cycle_time"] == {"info": NO_MONITORING}
    assert "49 00 00 00" not in fake.requests


async def test_no_alerts_without_monitoring() -> None:
    data = _fccs()
    data[12] = 0x01
    data[13] = 0
    state = await _read(_room(), FakeHvac(data, FCCS_STATES), "status")
    assert state.values["alerts"] == {"info": NO_ALERTS}
    assert state.values["status"]["window_open"] is True


async def test_vcs_status_has_no_fan_and_no_tool_access() -> None:
    fake = FakeHvac(_vcs(), {**VCS_STATES, "45 00 02 01": bytes((0, 0, 0, 0))})
    state = await _read(_room(0xA0BC), fake, "status", 2)
    assert state.values["status"] == {
        "function": FUNCTIONS[0],
        "room_temperature": 21.0,
        "forced_operation": False,
        "valve_purge": False,
    }
    assert state.values["heating_cooling"] == {
        "mode": COOLING,
        "system": SYSTEMS[1],
        "basic_stage_cooling": 25,
        "additional_stage_cooling": 0,
    }
    assert not any(r.startswith("47") for r in fake.requests)


async def test_vcs_controller() -> None:
    fake = FakeHvac(_vcs(), VCS_STATES)
    state = await _read(_room(0xA0BC), fake, "controller", 2)
    assert state.values == {
        "controller": {
            "room_temperature": 21.0,
            "operating_mode": OPERATING_MODES[2],
            "operating_mode_overwritten": True,
            "setpoint": NOT_AVAILABLE,
            "setpoint_overwritten": False,
        },
        "control_values": {
            "p_component": 2.5,
            "p_overwritten": True,
            "i_component": 90,
            "i_overwritten": False,
        },
        "setpoints": {
            "comfort": 24.0,
            "protection": 35.0,
            "definition": DEFINITIONS[1],
            "standby_offset": 2,
            "economy_offset": 4,
        },
        "heating_cooling": {
            "mode": COOLING,
            "system": SYSTEMS[1],
            "basic_stage_cooling": 25,
            "additional_stage_cooling": 0,
        },
    }
    assert fake.requests == [
        "48 00 02 08",
        "48 00 02 0c",
        "48 00 02 0b",
        "48 00 02 07",
        "48 00 02 09",
    ]


async def test_vcs_absolute_setpoints_while_heating() -> None:
    data = _vcs()
    data[1045] = 0x01
    states = {**VCS_STATES, "48 00 02 08": bytes((0, 0x34, 0x08, 0x34, 0x08, 1, 1))}
    state = await _read(_room(0xA0BC), FakeHvac(data, states), "controller", 2)
    assert state.values["setpoints"] == {
        "comfort": 21.0,
        "protection": 7.0,
        "definition": DEFINITIONS[0],
        "standby": 17,
        "economy": 15,
    }
    assert state.values["control_values"]["p_component"] == 3.0


async def test_fccs_controller_setpoints_come_from_the_device() -> None:
    state = await _read(_room(), FakeHvac(_fccs(), FCCS_STATES), "controller")
    assert state.values["setpoints"] == {
        "comfort": 21.0,
        "protection": 7.0,
        "standby": 19.0,
        "economy": 17.0,
    }
    assert state.values["control_values"] == {
        "p_component": 3.0,
        "p_overwritten": False,
        "i_component": 150,
        "i_overwritten": False,
    }


async def test_actuator_channel_has_no_controller() -> None:
    data = _fccs()
    data[8] = 1
    fake = FakeHvac(data, FCCS_STATES)
    state = await _read(_room(), fake, "controller")
    assert state.notes == [NO_CONTROLLER]
    assert state.values == {}
    with pytest.raises(IbusError):
        await _run(_room(), fake, "controller", "reset_setpoint")
    assert fake.commands == []


@pytest.mark.parametrize(
    ("action", "args", "command"),
    [
        ("set_setpoint", {"value": 20.29}, "08 00 00 00 ed 07"),
        ("set_setpoint", {"value": 21.499}, "08 00 00 00 65 08"),
        ("set_p_component", {"value": 2.999}, "08 00 00 02 2b 01"),
        ("reset_setpoint", {}, "18 00 00 00"),
        ("set_operating_mode", {"mode": 3}, "08 00 00 01 03"),
        ("reset_operating_mode", {}, "18 00 00 01"),
        ("reset_p_component", {}, "18 00 00 02"),
        ("set_i_component", {"value": 45}, "08 00 00 03 2d 00"),
        ("reset_i_component", {}, "18 00 00 03"),
    ],
)
async def test_controller_actions(
    action: str, args: dict[str, ParamValue], command: str
) -> None:
    fake = FakeHvac(_fccs(), FCCS_STATES)
    await _run(_room(), fake, "controller", action, args=args)
    assert fake.commands == [command]


@pytest.mark.parametrize(
    ("action", "value", "command", "tool"),
    [
        ("set_setpoint", -0.29, "08 00 00 00 e3 ff", "08 00 00 00 e4 ff"),
        ("set_p_component", 2.3, "08 00 00 02 e6 00", "08 00 00 02 e5 00"),
    ],
)
async def test_hundredths_deviate_from_the_tool_on_purpose(
    action: str, value: float, command: str, tool: str
) -> None:
    """The tool cuts the float product (-28.999... to -28, 229.999... to 229); the port
    cuts the hundredths without that error."""
    fake = FakeHvac(_fccs(), FCCS_STATES)
    await _run(_room(), fake, "controller", action, args={"value": value})
    assert fake.commands == [command]
    assert command != tool


@pytest.mark.parametrize(
    ("mode", "command"), [(255, "08 00 00 02 fa 00"), (0, "08 00 00 04 fa 00")]
)
async def test_control_values_of_an_unknown_mode_are_heating(
    mode: int, command: str
) -> None:
    states = {**FCCS_STATES, "48 00 00 08": bytes((0, 0x66, 0x08, 0x34, 0x08, 1, mode))}
    fake = FakeHvac(_fccs(), states)
    await _run(_room(), fake, "controller", "set_p_component", args={"value": 2.5})
    assert fake.commands == [command]


async def test_invalid_heating_cooling_mode_is_refused() -> None:
    states = {**FCCS_STATES, "48 00 00 08": bytes((0, 0x66, 0x08, 0x34, 0x08, 1, 2))}
    fake = FakeHvac(_fccs(), states)
    for action, args in (("set_p_component", {"value": 2}), ("reset_i_component", {})):
        with pytest.raises(IbusError, match="mode 2"):
            await _run(_room(), fake, "controller", action, args=args)
    assert fake.commands == []


@pytest.mark.parametrize(
    ("action", "args", "command"),
    [
        ("set_p_component", {"value": 1}, "08 00 00 04 64 00"),
        ("reset_p_component", {}, "18 00 00 04"),
        ("set_i_component", {"value": 100}, "08 00 00 05 64 00"),
        ("reset_i_component", {}, "18 00 00 05"),
    ],
)
async def test_control_values_while_cooling(
    action: str, args: dict[str, ParamValue], command: str
) -> None:
    states = {**FCCS_STATES, "48 00 00 08": bytes((0, 0x66, 0x08, 0x34, 0x08, 1, 0))}
    fake = FakeHvac(_fccs(), states)
    await _run(_room(), fake, "controller", action, args=args)
    assert fake.commands == [command]


async def test_setpoint_only_in_comfort_mode() -> None:
    states = {**FCCS_STATES, "48 00 00 08": bytes((0, 0x66, 0x08, 0x34, 0x08, 3, 1))}
    fake = FakeHvac(_fccs(), states)
    with pytest.raises(IbusError, match="comfort"):
        await _run(_room(), fake, "controller", "set_setpoint", args={"value": 21})
    assert fake.commands == []


async def test_vcs_operating_modes_of_the_parameters() -> None:
    fake = FakeHvac(_vcs(), VCS_STATES)
    with pytest.raises(ValueError, match="operating mode 3"):
        await _run(
            _room(0xA0BC), fake, "controller", "set_operating_mode", 2, {"mode": 3}
        )
    await _run(_room(0xA0BC), fake, "controller", "set_operating_mode", 2, {"mode": 2})
    assert fake.commands == ["08 00 02 01 02"]
    data = _vcs()
    data[1045] = 0x22
    fake = FakeHvac(data, VCS_STATES)
    with pytest.raises(ValueError):
        await _run(
            _room(0xA0BC), fake, "controller", "set_operating_mode", 2, {"mode": 2}
        )
    await _run(_room(0xA0BC), fake, "controller", "set_operating_mode", 2, {"mode": 4})
    assert fake.commands == ["08 00 02 01 04"]


async def test_fccs_outputs() -> None:
    fake = FakeHvac(_fccs(), FCCS_STATES)
    state = await _read(_room(), fake, "outputs")
    assert state.rows["valves"] == [
        Row(
            "0",
            "A",
            {
                "type": PWM_VALVES[0],
                "mode": HEATING,
                "value": 75,
                "overwritten": True,
                "purge": True,
                "fault": False,
                "forced": True,
            },
        ),
        Row("1", "B", {"type": DISABLED}),
    ]
    assert state.values == {
        "fan": {
            "speed": 50,
            "overwritten": True,
            "fault": True,
            "limitation": True,
            "active_limitation": 2,
            "type": STAGE_FAN,
            "operating_mode": FAN_MODES[1],
            "stage": 2,
            "enabled_stages": "1",
        },
        "relay": {
            "output": "F",
            "type": RELAY_TYPES[1],
            "state": ON,
            "overwritten": False,
        },
    }
    assert fake.requests == [
        "45 00 00 01",
        "48 00 00 08",
        "48 00 00 07",
        "47 00 00 05",
        "4b 00 00 00",
    ]


@pytest.mark.parametrize(("additional", "mode"), [(255, HEATING), (0, COOLING)])
async def test_valve_of_the_additional_stage(additional: int, mode: Label) -> None:
    data = _fccs()
    data[92] = 0
    states = {
        **FCCS_STATES,
        "45 01 00 01": bytes((0, 0, 0, 0)),
        "48 00 00 07": bytes((0, 128, 0, additional, 0, 0)),
    }
    state = await _read(_room(), FakeHvac(data, states), "outputs")
    assert state.rows["valves"][1].cells["mode"] == mode


async def test_valve_of_an_actuator_follows_the_channel() -> None:
    data = _fccs()
    data[8] = 1
    data[11] = 0
    state = await _read(_room(), FakeHvac(data, FCCS_STATES), "outputs")
    assert state.rows["valves"][0].cells["mode"] == HEATING


async def test_continuous_fan() -> None:
    data = bytearray(428)
    data[5] = 2
    data[62:68] = bytes((20, 70, 30, 80, 0, 100))
    data[72] = data[84] = 3
    states = {"47 00 00 05": bytes((0, 0, 102, 0, 1, 0, 0, 0))}
    fake = FakeHvac(data, states)
    state = await _read(_room(0xA0C4), fake, "outputs")
    assert state.values == {
        "fan": {
            "speed": 40,
            "overwritten": False,
            "fault": False,
            "limitation": True,
            "active_limitation": 1,
            "type": CONTINUOUS_FAN,
            "operating_mode": VOLTAGE,
            "enabled_range": "20% - 70%",
        },
        "relay": {"output": "D", "type": DISABLED},
    }
    assert fake.requests == ["47 00 00 05"]
    states = {"47 00 00 05": bytes(8)}
    state = await _read(_room(0xA0C4), FakeHvac(data, states), "outputs")
    assert state.values["fan"]["enabled_range"] == FULL_RANGE
    fake = FakeHvac(data, states)
    await _run(_room(0xA0C4), fake, "outputs", "set_fan_speed", args={"speed": 40})
    await _run(_room(0xA0C4), fake, "outputs", "reset_fan")
    assert fake.commands == ["07 00 00 02 66", "17 00 00 02"]


@pytest.mark.parametrize(
    ("action", "args", "row", "command"),
    [
        ("set_valve", {"value": 50}, "0", "05 00 00 00 7f"),
        ("set_valve", {"value": 100}, "0", "05 00 00 00 ff"),
        ("reset_valve", {}, "0", "15 00 00 00"),
        ("purge_valve", {}, "0", "05 00 00 02"),
        ("reset_valve_fault", {}, "0", "05 00 00 03"),
        ("set_fan_stage", {"stage": 1}, None, "07 00 00 00 01"),
        ("reset_fan", {}, None, "17 00 00 00"),
        ("relay_on", {}, None, "0b 00 00 00 01"),
        ("relay_off", {}, None, "0b 00 00 00 00"),
        ("relay_reset", {}, None, "1b 00 00 00"),
    ],
)
async def test_output_actions(
    action: str, args: dict[str, ParamValue], row: str | None, command: str
) -> None:
    fake = FakeHvac(_fccs(), FCCS_STATES)
    await _run(_room(), fake, "outputs", action, args=args, row=row)
    assert fake.commands == [command]


async def test_output_refusals() -> None:
    data = _fccs()
    data[104] = 0
    data[128] = 0
    fake = FakeHvac(data, FCCS_STATES)
    with pytest.raises(ValueError, match="Output B"):
        await _run(_room(), fake, "outputs", "set_valve", args={"value": 1}, row="1")
    with pytest.raises(ValueError, match="purge"):
        await _run(_room(), fake, "outputs", "purge_valve", row="0")
    with pytest.raises(ValueError, match="stage 2"):
        await _run(_room(), fake, "outputs", "set_fan_stage", args={"stage": 2})
    with pytest.raises(ValueError, match="Output F"):
        await _run(_room(), fake, "outputs", "relay_on")
    assert fake.commands == []


async def test_unknown_value_of_the_active_fan_limitation() -> None:
    data = _fccs()
    data[73] = 0xFF
    fake = FakeHvac(data, FCCS_STATES)
    state = await _read(_room(), fake, "outputs")
    assert state.values["fan"]["active_limitation"] == 2
    assert state.values["fan"]["enabled_stages"] == hvac.UNKNOWN
    with pytest.raises(IbusError, match="limitation"):
        await _run(_room(), fake, "outputs", "set_fan_stage", args={"stage": 0})
    assert fake.commands == []


async def test_inactive_fan_limitation_leaves_every_stage() -> None:
    data = _fccs()
    data[72:75] = bytes((0xFF, 0xFF, 0xFF))
    states = {**FCCS_STATES, "47 00 00 05": bytes((0, 2, 128, 1, 0, 0, 0, 0x42))}
    fake = FakeHvac(data, states)
    state = await _read(_room(), fake, "outputs")
    assert state.values["fan"]["enabled_stages"] == "0,1,2,3"
    assert "active_limitation" not in state.values["fan"]
    await _run(_room(), fake, "outputs", "set_fan_stage", args={"stage": 3})
    assert fake.commands == ["07 00 00 00 03"]


async def test_fccs_without_relay() -> None:
    found = _room(0xA0B6)
    assert [block.key for block in found.page("outputs").blocks] == ["valves", "fan"]
    data = bytearray(408)
    data[5] = 2
    fake = FakeHvac(data, defaults=True)
    with pytest.raises(ValueError):
        await _run(found, fake, "outputs", "relay_on")
    state = await _read(found, fake, "outputs")
    assert [row.label for row in state.rows["valves"]] == ["A"]
    assert "relay" not in state.values


@pytest.mark.parametrize("row", [None, "", "00", "+0", " 0", "0 ", "2", "-1", "0x0"])
async def test_valve_rows_must_be_canonical(row: str | None) -> None:
    fake = FakeHvac(_fccs(), FCCS_STATES)
    with pytest.raises(ValueError):
        await _run(_room(), fake, "outputs", "set_valve", args={"value": 1}, row=row)
    assert fake.parts == []
    assert fake.requests == []


@pytest.mark.parametrize("row", [None, "4", "03", "1.0"])
async def test_input_rows_must_be_canonical(row: str | None) -> None:
    fake = FakeHvac(_fccs(), FCCS_STATES)
    with pytest.raises(ValueError):
        await _run(_room(), fake, "inputs", "input_on", row=row)
    assert fake.parts == []
    assert fake.requests == []


async def test_fccs_inputs() -> None:
    state = await _read(_room(), FakeHvac(_fccs(), FCCS_STATES), "inputs")
    assert state.rows["inputs"] == [
        Row(
            "0",
            "a",
            {"type": INPUT_TYPES[5], "sensor": SENSOR_TYPES[1], "temperature": 21.5},
        ),
        Row(
            "1",
            "b",
            {
                "type": INPUT_TYPES[6],
                "reaction_0": REACTIONS[1],
                "reaction_1": REACTIONS[2],
                "state": CLOSED,
                "overwritten": True,
            },
        ),
        Row(
            "2",
            "c",
            {
                "type": INPUT_TYPES[2],
                "state": OPENED,
                "active_when": ACTIVE_WHEN[1],
                "overwritten": False,
            },
        ),
        Row(
            "3",
            "d",
            {
                "type": INPUT_TYPES[1],
                "fan_stage": RCU_FAN_STAGES[4],
                "increased": True,
                "adjustment": 3,
            },
        ),
    ]


async def test_temperature_input_error() -> None:
    states = {**FCCS_STATES, "46 00 00 00": bytes((0, 0xFF, 0xFF, 0))}
    state = await _read(_room(), FakeHvac(_fccs(), states), "inputs")
    assert state.rows["inputs"][0].cells["temperature"] == TEMPERATURE_ERROR


async def test_switch_sensor_without_known_state() -> None:
    data = _fccs()
    data[185] = 3 | 3 << 3
    state = await _read(_room(), FakeHvac(data, FCCS_STATES), "inputs")
    assert "state" not in state.rows["inputs"][1].cells


async def test_vcs_inputs() -> None:
    fake = FakeHvac(_vcs(), VCS_STATES)
    state = await _read(_room(0xA0BC), fake, "inputs", 1)
    assert state.rows["inputs"] == [
        Row("0", "d", {"type": DISABLED}),
        Row("1", "e", {"type": INPUT_TYPES[8]}),
        Row("2", "f", {"type": INPUT_TYPES[1], "increased": False, "adjustment": 2}),
    ]
    assert fake.requests == ["46 02 01 00"]


# Input types the inputs page of a family neither shows with a state nor switches.
_OTHER_INPUTS = [(0xA0B0, 0, 136, kind) for kind in (7, 8)] + [
    (0xA0BA, 1, 448, kind) for kind in (1, 2, 3, 4)
]


@pytest.mark.parametrize(("number", "channel", "offset", "kind"), _OTHER_INPUTS)
async def test_input_types_of_another_family(
    number: int, channel: int, offset: int, kind: int
) -> None:
    found = device(ABB, number, 0x10)
    assert isinstance(found, RoomController | CircuitController)
    data = bytearray(found.size)
    data[5] = 2
    data[offset] = kind
    data[offset + 4] = 1
    data[offset + 5] = 1 | 2 << 3
    fake = FakeHvac(data, defaults=True)
    state = await found.read(RecordingBus(fake), "inputs", channel)
    assert state.rows["inputs"][0].cells == {"type": INPUT_TYPES[kind]}
    assert fake.requests == []
    for action in ("input_on", "input_off", "input_reset"):
        with pytest.raises(ValueError, match="cannot be switched"):
            await _run(found, fake, "inputs", action, channel, row="0")
    assert fake.requests == []


@pytest.mark.parametrize(("number", "channel", "offset"), [(0xA0BA, 1, 448)])
async def test_hccs_switches_binary_inputs(
    number: int, channel: int, offset: int
) -> None:
    data = _hccs()
    data[offset] = 7
    fake = FakeHvac(data, {**HCCS_STATES, "46 00 01 00": bytes((0, 1, 1))})
    state = await _read(_circuit(number), fake, "inputs", channel)
    assert state.rows["inputs"][0].cells == {
        "type": INPUT_TYPES[7],
        "state": OPENED,
        "overwritten": True,
    }
    fake.requests.clear()
    await _run(_circuit(number), fake, "inputs", "input_on", channel, row="0")
    await _run(_circuit(number), fake, "inputs", "input_reset", channel, row="0")
    assert fake.commands == ["06 00 01 00 00 00 00 01", "16 00 01 00"]


@pytest.mark.parametrize(
    ("action", "row", "command"),
    [
        ("input_on", "1", "06 01 00 00 00 00 00 00"),
        ("input_off", "1", "06 01 00 00 00 00 00 01"),
        ("input_reset", "1", "16 01 00 00"),
        ("input_on", "2", "06 02 00 00 00 00 00 01"),
        ("input_off", "2", "06 02 00 00 00 00 00 00"),
    ],
)
async def test_input_actions(action: str, row: str, command: str) -> None:
    fake = FakeHvac(_fccs(), FCCS_STATES)
    await _run(_room(), fake, "inputs", action, row=row)
    assert fake.commands == [command]


async def test_input_refusals() -> None:
    data = _fccs()
    data[185] = 3 | 3 << 3
    fake = FakeHvac(data, FCCS_STATES)
    with pytest.raises(ValueError, match="Input a"):
        await _run(_room(), fake, "inputs", "input_on", row="0")
    with pytest.raises(ValueError, match="switches on"):
        await _run(_room(), fake, "inputs", "input_on", row="1")
    await _run(_room(), fake, "inputs", "input_reset", row="1")
    assert fake.commands == ["16 01 00 00"]


async def test_hccs_channel() -> None:
    fake = FakeHvac(_hccs(), HCCS_STATES)
    state = await _read(_circuit(), fake, "channel", 1)
    assert state.values == {
        "status": {
            "function": FUNCTIONS[0],
            "tool_access": TOOL_ACCESS[2],
            "mode": HEATING,
            "room_temperature": 21.5,
            "cyclical_monitoring": True,
            "valve_purge": True,
            "forced_operation": False,
        },
        "actuator": {"value": 100, "overwritten": False},
        "temperatures": {"flow": 36.0, "return_flow": 28.68},
        "setpoint": {
            "setpoint": 22.0,
            "overwritten": True,
            "lower_limit": 18,
            "upper_limit": 26,
        },
        "control_values": {
            "p_component": 3.0,
            "p_overwritten": False,
            "i_component": 120,
            "i_overwritten": False,
        },
    }
    assert state.rows == {
        "pumps": [
            Row(
                "0",
                "B",
                {
                    "state": ON,
                    "overwritten": True,
                    "status_input": RUNNING,
                    "failure_input": NO_ALARM,
                },
            )
        ]
    }
    assert state.notes == []


async def test_hccs_merged_pumps() -> None:
    fake = FakeHvac(_hccs(merged=True), HCCS_STATES)
    state = await _read(_circuit(), fake, "channel", 0)
    assert state.rows["pumps"] == [
        Row("0", "A", {"state": OFF, "overwritten": False, "status_input": OFF}),
        Row(
            "1",
            "B",
            {
                "state": ON,
                "overwritten": True,
                "status_input": RUNNING,
                "failure_input": NO_ALARM,
            },
        ),
    ]
    assert state.values["control_values"]["p_component"] == 2.0
    assert state.values["temperatures"] == {}
    state = await _read(_circuit(), fake, "channel", 1)
    assert state == PageState(notes=[MERGED])
    fake.requests.clear()
    await _run(_circuit(), fake, "channel", "pump_on", 0, row="1")
    await _run(_circuit(), fake, "channel", "pump_on", 0, row="0")
    assert fake.commands == ["0c 00 01 00 01", "0c 00 00 00 01"]
    with pytest.raises(IbusError):
        await _run(_circuit(), fake, "channel", "pump_off", 1, row="0")
    with pytest.raises(IbusError):
        await _run(_circuit(), fake, "channel", "purge_valve", 1)
    assert len(fake.commands) == 2


@pytest.mark.parametrize(
    ("action", "args", "row", "command"),
    [
        ("pump_off", {}, "0", "0c 00 01 00 00"),
        ("pump_reset", {}, "0", "1c 00 01 00"),
        ("set_setpoint", {"value": 22.5}, None, "08 00 01 00 ca 08"),
        ("set_actuating_value", {"value": 100}, None, "05 00 01 00 ff"),
        ("reset_actuating_value", {}, None, "15 00 01 00"),
        ("purge_valve", {}, None, "05 00 01 02"),
        ("set_i_component", {"value": 30}, None, "08 00 01 03 1e 00"),
        ("reset_p_component", {}, None, "18 00 01 02"),
    ],
)
async def test_hccs_actions(
    action: str, args: dict[str, ParamValue], row: str | None, command: str
) -> None:
    fake = FakeHvac(_hccs(), HCCS_STATES)
    await _run(_circuit(), fake, "channel", action, 1, args, row)
    assert fake.commands == [command]


async def test_hccs_refusals() -> None:
    fake = FakeHvac(_hccs(), HCCS_STATES)
    with pytest.raises(ValueError, match="between 18 and 26"):
        await _run(_circuit(), fake, "channel", "set_setpoint", 1, {"value": 30})
    with pytest.raises(ValueError, match="row 1"):
        await _run(_circuit(), fake, "channel", "pump_on", 0, row="1")
    assert fake.commands == []


@pytest.mark.parametrize(
    ("action", "channel", "args", "row"),
    [
        ("pump_on", 1, {}, "1"),
        ("pump_reset", 1, {}, "1"),
        ("pump_on", 0, {}, "2"),
        ("set_setpoint", 1, {"value": -0.5}, None),
        ("set_setpoint", 1, {"value": 255.5}, None),
        ("set_operating_mode", 1, {"mode": 1}, None),
    ],
)
async def test_hccs_static_refusals(
    action: str, channel: int, args: dict[str, ParamValue], row: str | None
) -> None:
    fake = FakeHvac(_hccs(merged=True), HCCS_STATES)
    with pytest.raises(ValueError):
        await _run(_circuit(), fake, "channel", action, channel, args, row)
    assert fake.parts == []
    assert fake.requests == []


async def test_hccs_pump_inputs_need_three_bytes() -> None:
    states = {**HCCS_STATES, "46 02 01 00": bytes((0, 1, 0, 0))}
    with pytest.raises(IbusError, match="46 02 01 00"):
        await _read(_circuit(), FakeHvac(_hccs(), states), "channel", 1)


async def test_hccs_inputs_of_channel_b() -> None:
    state = await _read(_circuit(), FakeHvac(_hccs(), HCCS_STATES), "inputs", 1)
    assert [row.label for row in state.rows["inputs"]] == ["f", "g", "h", "i", "j"]
    assert state.rows["inputs"][2].cells == {
        "type": INPUT_TYPES[7],
        "state": OPENED,
        "overwritten": False,
    }


async def test_read_only_tool_access() -> None:
    data = _fccs()
    data[5] = 1
    fake = FakeHvac(data, FCCS_STATES)
    state = await _read(_room(), fake, "status")
    assert state.notes == [READ_ONLY]
    assert state.values["status"]["tool_access"] == TOOL_ACCESS[1]
    with pytest.raises(IbusError, match="no write access"):
        await _run(_room(), fake, "controller", "reset_setpoint")
    data = _hccs()
    data[5] = 0
    fake = FakeHvac(data, HCCS_STATES)
    assert (await _read(_circuit(), fake, "inputs", 1)).notes == [READ_ONLY]
    with pytest.raises(IbusError):
        await _run(_circuit(), fake, "channel", "pump_reset", 1, row="0")
    assert fake.commands == []


async def test_vcs_has_no_tool_access_gate() -> None:
    data = _vcs()
    fake = FakeHvac(data, VCS_STATES)
    await _run(_room(0xA0BC), fake, "controller", "reset_setpoint", 2)
    assert fake.commands == ["18 00 02 00"]


async def test_short_answers() -> None:
    with pytest.raises(IbusError, match="part 1"):
        await _read(_room(), FakeHvac(bytes(7), FCCS_STATES), "status")
    states = {**FCCS_STATES, "48 00 00 08": bytes(3)}
    with pytest.raises(IbusError, match="48 00 00 08"):
        await _read(_room(), FakeHvac(_fccs(), states), "status")
    states = {**FCCS_STATES, "4b 00 00 00": bytes(4)}
    with pytest.raises(IbusError, match="with 4 bytes"):
        await _read(_room(), FakeHvac(_fccs(), states), "outputs")


async def test_last_part_may_be_short_or_full() -> None:
    for size in (436, 441):
        fake = FakeHvac(bytes(size))
        session = hvac._Session(RecordingBus(fake), 436)
        assert await session.parameters(430, 6) == bytes(6)
        assert fake.parts == [47, 48]
    session = hvac._Session(RecordingBus(FakeHvac(bytes(435))), 436)
    with pytest.raises(IbusError, match="part 49"):
        await session.parameters(432, 4)


def _module_labels() -> set[str]:
    found: set[str] = set()

    def collect(value: object) -> None:
        if isinstance(value, Label):
            found.add(value.text)
        elif isinstance(value, tuple | list):
            for item in value:
                collect(item)
        elif isinstance(value, dict):
            for item in value.values():
                collect(item)

    for name, value in vars(hvac).items():
        if not name.startswith("__"):
            collect(value)
    return found


def _labels_of(state: PageState) -> Iterable[Label]:
    yield from state.notes
    for values in state.values.values():
        yield from (v for v in values.values() if isinstance(v, Label))
    for rows in state.rows.values():
        for row in rows:
            yield from (v for v in row.cells.values() if isinstance(v, Label))


def _valid(found: RoomController | CircuitController) -> bytearray:
    """Parameters under which every action of every channel is allowed: full tool access,
    controller channels, valves, purges and the relay in use, switch sensors on every
    input (0 switches on, 1 off) and a setpoint band of 18 to 26 °C."""
    data = bytearray(found.size)
    data[5] = 2
    inputs = hvac._INPUTS_PER_CHANNEL[found.variant.family]
    for layout in found.layouts:
        for index in range(found.variant.valves):
            data[layout.purges + 8 * index] = 1
        if found.variant.relay == 8:
            data[layout.relay] = 1
        for index in range(inputs):
            data[layout.inputs + 44 * index] = 6
            data[layout.inputs + 44 * index + 5] = 1 | 2 << 3
        if found.variant.family == "HCC/S":
            data[layout.controller + 22 : layout.controller + 24] = bytes((18, 26))
    return data


# Comfort mode, heating, on every channel.
_COMFORT_HEATING = bytes((0, 0x34, 0x08, 0x34, 0x08, 1, 1))

_ARGS: dict[str, dict[str, ParamValue]] = {
    "set_setpoint": {"value": 21.0},
    "set_operating_mode": {"mode": 1},
    "set_p_component": {"value": 2.5},
    "set_i_component": {"value": 30},
    "set_valve": {"value": 50},
    "set_fan_stage": {"stage": 1},
    "set_fan_speed": {"speed": 40},
    "set_actuating_value": {"value": 100},
}

# The command of each action: access and function, instance, channel, task, payload.
_COMMANDS = {
    "set_setpoint": "08 00 {c} 00 34 08",
    "reset_setpoint": "18 00 {c} 00",
    "set_operating_mode": "08 00 {c} 01 01",
    "reset_operating_mode": "18 00 {c} 01",
    "set_p_component": "08 00 {c} 02 fa 00",
    "reset_p_component": "18 00 {c} 02",
    "set_i_component": "08 00 {c} 03 1e 00",
    "reset_i_component": "18 00 {c} 03",
    "set_valve": "05 {i} {c} 00 7f",
    "reset_valve": "15 {i} {c} 00",
    "purge_valve": "05 {i} {c} 02",
    "reset_valve_fault": "05 {i} {c} 03",
    "set_fan_stage": "07 00 {c} 00 01",
    "set_fan_speed": "07 00 {c} 02 66",
    "relay_on": "0b 00 {c} 00 01",
    "relay_off": "0b 00 {c} 00 00",
    "relay_reset": "1b 00 {c} 00",
    "input_on": "06 {i} {c} 00 00 00 00 00",
    "input_off": "06 {i} {c} 00 00 00 00 01",
    "input_reset": "16 {i} {c} 00",
    "pump_on": "0c 00 {c} 00 01",
    "pump_off": "0c 00 {c} 00 00",
    "pump_reset": "1c 00 {c} 00",
    "set_actuating_value": "05 00 {c} 00 ff",
    "reset_actuating_value": "15 00 {c} 00",
}


def _rows(found: RoomController | CircuitController, table: str) -> list[str]:
    count = {
        "valves": found.variant.valves,
        "inputs": hvac._INPUTS_PER_CHANNEL[found.variant.family],
        "pumps": 1,
    }[table]
    return [str(index) for index in range(count)]


async def test_examples() -> None:
    """Every page of every product reads, and every action on every channel and row sends
    exactly its command."""
    known = _module_labels()
    for found in examples():
        assert isinstance(found, RoomController | CircuitController)
        data = _valid(found)
        channels = range(max(1, len(found.channels)))
        states = {f"48 00 {c:02x} 08": _COMFORT_HEATING for c in channels}
        for channel in channels:
            for page in found.pages():
                fake = FakeHvac(data, states, defaults=True)
                state = await _read(found, fake, page.key, channel)
                assert {label.text for label in _labels_of(state)} <= known
                actions = [(a, None) for a in page.actions]
                for block in page.blocks:
                    if not isinstance(block, Values):
                        actions += [
                            (a, row)
                            for a in block.actions
                            for row in _rows(found, block.key)
                        ]
                for action, row in actions:
                    assert page.action(action.key)[0] is action
                    if action.key == "reset_fan":
                        stages = found.variant.fan == hvac._STAGES
                        template = "17 00 {c} 00" if stages else "17 00 {c} 02"
                    else:
                        template = _COMMANDS[action.key]
                    fake = FakeHvac(data, states, defaults=True)
                    args = _ARGS.get(action.key, {})
                    await _run(found, fake, page.key, action.key, channel, args, row)
                    command = template.format(
                        c=f"{channel:02x}", i=f"{int(row or 0):02x}"
                    )
                    assert fake.commands == [command], (found.product.name, action.key)
