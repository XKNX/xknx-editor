"""The JRA/S x.x.x.2 actuators against a device that answers as one does, with the
functions of their descriptions limited to what the tests use."""

from __future__ import annotations

from collections.abc import Iterator, Mapping

import pytest

from packages.vendor.tests.ibus_epos_support import FakeEpos, Fn, assert_real, load
from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, _epos, ngfc
from xknxeditor.vendor.ibus._epos import DISABLED, float16
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import Device, IbusError, PageState, Row, Table

# Every description of the range has these functions with the same indexes.
_DEVICE = Fn(
    0xE006,
    inputs={
        "AL_JASDEVICE_COMMON_SCENE_8_BIT": 3,
        "AL_JASDEVICE_COMMON_TRAVEL_UP_DOWN": 4,
        "AL_JASDEVICE_COMMON_TRAVEL_STOP": 6,
        "AL_JASDEVICE_COMMON_HEIGHT": 7,
        "AL_JASDEVICE_COMMON_SLATPOSITION": 8,
    },
    parameters={
        "PID_JASDEVICE_CENTRAL_SCENES_ACTIVATED": (12, 1),
        "PID_JASDEVICE_CENTRAL_DIRECT_ACTIVATED": (13, 1),
        "PID_JASDEVICE_OBJ_CND_SECTOR_CONTROL": (20, 1),
    },
    conditions={
        "AL_JASDEVICE_COMMON_SCENE_8_BIT": "p12",
        "AL_JASDEVICE_COMMON_TRAVEL_UP_DOWN": "p13",
        "AL_JASDEVICE_COMMON_TRAVEL_STOP": "p13",
        "AL_JASDEVICE_COMMON_HEIGHT": "p13",
        "AL_JASDEVICE_COMMON_SLATPOSITION": "p13",
    },
)
_SAFETY = Fn(
    0xE003,
    parameters={
        f"PID_JASSAFETY_SAFETY_ACTIVATED_{n}": (3 * n - 2, 1) for n in range(1, 9)
    },
    texts={f"PID_JASSAFETY_SAFETY_NAME_{n}": (3 * n - 1, 20) for n in range(1, 9)},
)
_LOGIC = Fn(
    0xE004,
    inputs={
        "AL_JASLOGIC_LOGIC_A": 1,
        "AL_JASLOGIC_LOGIC_A_1": 2,
        "AL_JASLOGIC_LOGIC_B": 3,
        "AL_JASLOGIC_THRESHOLD_5": 9,
        "AL_JASLOGIC_THRESHOLD_UPPERLIMIT_5": 21,
        "AL_JASLOGIC_THRESHOLD_LOWERLIMIT_5": 33,
    },
    outputs={
        "AL_JASLOGIC_STATUS_LOGIC": 1,
        "AL_JASLOGIC_STATUS_LOGIC_1": 2,
        "AL_JASLOGIC_STATUS_THRESHOLD": 4,
    },
    parameters={
        "PID_JASLOGIC_FUNCTION_LOGIC": (1, 1),
        "PID_JASLOGIC_INVERT": (6, 1),
        "PID_JASLOGIC_THRESHOLD_TYPE": (10, 1),
        "PID_JASLOGIC_CHANGE_THRESHOLD_BUS": (35, 1),
        "PID_JASLOGIC_CHANGE_THRESHOLD_IBUS_TOOL": (36, 1),
    },
    conditions={
        "AL_JASLOGIC_LOGIC_A": "p1 c1 equal p1 c2 equal p1 c3 equal p1 c4 equal or or or",
        "AL_JASLOGIC_LOGIC_A_1": "p1 c6 equal",
        "AL_JASLOGIC_LOGIC_B": "p1 c1 equal p1 c2 equal p1 c3 equal p1 c4 equal or or or",
        "AL_JASLOGIC_THRESHOLD_5": "p10 c12 equal",
        "AL_JASLOGIC_THRESHOLD_UPPERLIMIT_5": "p35 p10 c12 equal and",
        "AL_JASLOGIC_THRESHOLD_LOWERLIMIT_5": "p35 p10 c12 equal and",
    },
)
# The inputs of a blind; a shutter calls STEP_STOP STOP_STEP and has the inputs from
# HEIGHT_POSITION on one index later.
_BLIND_INPUTS = {
    "UP_DOWN": 1,
    "UP_SHADING": 2,
    "STEP_STOP": 3,
    "HEIGHT_POSITION": 4,
    "SLATPOSITION": 5,
    "REFERENCE_TRAVEL": 6,
    "CALIBRATION_TRAVEL": 7,
    "SCENE_8_BIT": 14,
    "LIMIT_TRAVEL": 19,
    "ACTIVATION_AUTOMATIC": 23,
    "SUN_HEIGHT": 25,
    "SUN_SLAT": 26,
    "AUTOMATIC_MODE_DISABLE": 27,
    "DIRECT_MODE_DISABLE": 28,
}
# The parameters blinds, shutters and their templates have alike, with index and size.
_SHADING = {
    "LOGIC_CHANNEL": (4, 1),
    **{
        f"POS_{kind}_{n}": (29 + 2 * n + k, 1)
        for n in range(1, 6)
        for k, kind in enumerate(("HEIGHT", "SLAT"))
    },
    "TRAVEL_TIME_DETECTION": (44, 1),
    "TRAVEL_TIME_UP": (46, 2),
    "TRAVEL_TIME_DOWN": (47, 2),
    "DUR_OF_TOTAL_SLAT_ADJUST": (56, 2),
    "NUMR_OF_SLAT_TURNS": (57, 1),
    "SLAT_WORKING_POSITON_ENABLED": (62, 1),
    "ENABLE_CHANNEL_ALARM_1": (88, 1),
    "ENABLE_CHANNEL_ALARM_2": (90, 1),
    "ENABLE_FORCED_2BIT": (92, 1),
    **{f"SELECTED_ALARM_{n}": (97 + 2 * n, 1) for n in range(1, 9)},
    "ENABLE_SUN_PROTECTION": (119, 1),
    "POS_SUN_0": (132, 1),
    "SP_SUN_DELAY_0": (133, 2),
    "POS_SUN_1": (134, 1),
    "SP_SUN_DELAY_1": (135, 2),
    "ENABLE_HEATING_COOLING": (136, 1),
    "DELAY_PRESENCE_1": (138, 2),
    "DELAY_PRESENCE_0": (139, 2),
    "POS_HEATING_0": (140, 1),
    "POS_COOLING_0": (141, 1),
    "HC_SUN_DELAY_0": (142, 2),
    "POS_HEATING_1": (143, 1),
    "POS_COOLING_1": (144, 1),
    "HC_SUN_DELAY_1": (145, 2),
    "ENABLE_OVERHEAT_PROTECTION": (146, 1),
    "UPPER_OVERHEAT_LIMIT": (147, 1),
    "POS_OVERHEAT": (149, 1),
    "ENABLE_SCENES": (151, 1),
    **{
        f"{kind}_{n}": (150 + 6 * n + offset, size)
        for n in range(1, 17)
        for kind, offset, size in (
            ("USE_SCENE", 0, 1),
            ("KNX_SCENE_NO", 1, 1),
            ("SCENE_DELAY", 5, 2),
        )
    },
}
_OWN = {
    "SECTOR": (7, 2),
    "USE_TEMPLATE": (8, 1),
    "USE_TEMPLATE_1": (42, 1),
    "USE_TEMPLATE_2": (87, 1),
    "USE_TEMPLATE_3": (120, 1),
    "USE_TEMPLATE_4": (152, 1),
}
_NAMES = {
    "NAME_CHANNEL_ALARM_1": (89, 20),
    "NAME_CHANNEL_ALARM_2": (91, 20),
    "NAME_FORCED_2BIT": (93, 20),
}


def _shading(fid: int, kind: str) -> Fn:
    shutter = kind == "JASSHUTTER"
    inputs = {
        f"AL_{kind}_{'STOP_STEP' if shutter and n == 'STEP_STOP' else n}": index
        + (shutter and index >= 4)
        for n, index in _BLIND_INPUTS.items()
    }
    return Fn(
        fid,
        inputs=inputs,
        parameters={f"PID_{kind}_{n}": p for n, p in (_SHADING | _OWN).items()},
        texts={f"PID_{kind}_DESCRIPTION": (3, 24)}
        | {f"PID_{kind}_{n}": t for n, t in _NAMES.items()},
    )


def _template(fid: int, kind: str) -> Fn:
    return Fn(
        fid,
        parameters={f"PID_{kind}_TEMPLATE_{n}": p for n, p in _SHADING.items()},
        texts={f"PID_{kind}_TEMPLATE_{n}": t for n, t in _NAMES.items()},
    )


_BLIND = _shading(0xE005, "JASBLIND")
_SHUTTER = _shading(0xE007, "JASSHUTTER")
_SWITCH = Fn(
    0xE03E,
    inputs={"AL_JASSWITCH_ON_OFF": 1, "AL_JASSWITCH_FORCED_OPERATION": 4},
    parameters={
        "PID_JASSWITCH_LOGIC_CHANNEL": (13, 1),
        "PID_JASSWITCH_INVERT_OUTPUT": (17, 1),
        "PID_JASSWITCH_STAIRCASE_FUNCTION": (18, 1),
        "PID_JASSWITCH_ENABLE_CHANNEL_ALARM_1": (88, 1),
        "PID_JASSWITCH_ENABLE_CHANNEL_ALARM_2": (90, 1),
        "PID_JASSWITCH_ENABLE_FORCED_2BIT": (92, 1),
        **{f"PID_JASSWITCH_SELECTED_ALARM_{n}": (95 + 2 * n, 1) for n in range(1, 9)},
    },
    texts={"PID_JASSWITCH_DESCRIPTION": (12, 24)}
    | {f"PID_JASSWITCH_{n}": t for n, t in _NAMES.items()},
    conditions={"AL_JASSWITCH_FORCED_OPERATION": "p92"},
)
_BLIND_TEMPLATE = _template(0xE013, "JASBLIND")
_SHUTTER_TEMPLATE = _template(0xE014, "JASSHUTTER")
_FUNCTIONS = (
    _DEVICE,
    _SAFETY,
    _LOGIC,
    _BLIND,
    _SHUTTER,
    _BLIND_TEMPLATE,
    _SHUTTER_TEMPLATE,
    _SWITCH,
)
_SHADING_STATES = {7: 2, 9: 2, 10: 2, 44: 4, 45: 4}
_STATE_SIZES = {_BLIND.id: _SHADING_STATES, _SHUTTER.id: _SHADING_STATES}
_STATE_SIZES[_LOGIC.id] = {1: 4, 2: 4}


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    _epos.clear_descriptions()
    yield
    _epos.clear_descriptions()


def _actuator(
    number: int = 0xB101,
    outputs: tuple[int, ...] = (_BLIND.id, _SHUTTER.id, _SWITCH.id),
    central: Mapping[str, int] | None = None,
) -> tuple[Device, FakeEpos, Bus]:
    """A device of ``number`` with the functions ``outputs`` on its first outputs, which
    allow what the real ones allow, and the device parameters ``central``."""
    found = ngfc.device(ABB, number, 0x10)
    assert isinstance(found, ngfc.NgfcDevice)
    layout = found.layout
    running = {1: _DEVICE.id, layout.safety: _SAFETY.id}
    running |= {layout.logic + k: _LOGIC.id for k in range(12)}
    running |= {
        layout.blind_template: _BLIND_TEMPLATE.id,
        layout.shutter_template: _SHUTTER_TEMPLATE.id,
    }
    allowed: dict[int, tuple[int, ...]] = {c: (f,) for c, f in running.items()}
    kinds = (_BLIND.id, _SHUTTER.id, *((_SWITCH.id,) if layout.switches else ()))
    allowed |= {layout.first_output + k: kinds for k in range(len(found.channels))}
    running |= {layout.first_output + k: f for k, f in enumerate(outputs)}
    fake = load(ngfc.FAMILY, found.definition, _FUNCTIONS, running, allowed)
    fake.state_sizes = dict(_STATE_SIZES)
    for name, value in (central or {}).items():
        fake.set(1, f"PID_JASDEVICE_{name}", value)
    return found, fake, Bus(fake, interval=0)


@pytest.mark.parametrize("number", [0xB101, 0xB105, 0xB10B, 0xB10C, 0xB10D, 0xB10E])
def test_the_functions_are_those_of_the_description(number: int) -> None:
    found, _, _ = _actuator(number)
    assert_real("IBUS_NGFC_DLL", ngfc.FAMILY, found.definition)


def test_devices() -> None:
    first = ngfc.device(ABB, 0xB100, 0x10)
    assert first is not None
    assert first.product.name == "JRA/S 2.230.2.2"
    assert first.product.channels == ("A", "B")
    other = ngfc.device(BUSCH_JAEGER, 0xB103, 0x21)
    assert other is not None
    assert other.product.name == "JRA/S 12.230.2.21"
    assert len(other.product.channels) == 12
    assert ngfc.device(ABB, 0xB100, 0x0F) is None
    assert ngfc.device(0x0083, 0xB100, 0x10) is None
    assert ngfc.device(ABB, 0xB10F, 0x10) is None
    assert ngfc.device(ABB, 0xB0FF, 0x10) is None
    names = {n: p[0] for n, p in ngfc.PRODUCTS.items()}
    assert names[0xB10B] == "JRA/S 4.24.5.2"
    assert names[0xB10C] == "JRA/S 4.230.4.2"
    assert names[0xB10E] == "JRA/S 4.230.7.2"
    assert len(ngfc.examples()) == 15


@pytest.mark.parametrize(
    ("number", "definition", "safety", "first", "switches", "calibration"),
    [
        (0xB101, "S_230_2_4_1_0", 3, 19, True, False),
        (0xB105, "S_230_5_4_1_0", 3, 19, True, True),
        (0xB10B, "S_24_5_4_1_0", 3, 19, True, False),
        (0xB10D, "S_230_4_8_1_0", 2, 18, False, False),
        (0xB10E, "S_230_7_4_1_0", 3, 19, False, False),
    ],
)
def test_layouts(
    number: int,
    definition: str,
    safety: int,
    first: int,
    switches: bool,
    calibration: bool,
) -> None:
    found = ngfc.device(ABB, number, 0x10)
    assert isinstance(found, ngfc.NgfcDevice)
    assert found.definition == definition
    assert found.layout.safety == safety
    assert found.layout.first_output == first
    assert found.layout.calibration is calibration
    pages = [p.key for p in found.pages()]
    assert ("switch" in pages) is switches
    outputs = found.page("status").blocks[0]
    assert isinstance(outputs, Table)
    assert ("switch_on" in [a.key for a in outputs.actions]) is switches


async def test_device_status() -> None:
    found, fake, bus = _actuator(
        central={"OBJ_CND_SECTOR_CONTROL": 1, "CENTRAL_SCENES_ACTIVATED": 1}
    )
    fake.set(19, "PID_JASBLIND_SECTOR", 7)
    fake.set(20, "PID_JASSHUTTER_SECTOR", 9)
    fake.state(19, 9, 510, 2)
    fake.state(19, 10, 1020, 2)
    fake.state(19, 8, 0x05)
    fake.state(20, 9, 0, 2)
    fake.state(21, 1, 1)
    fake.state(21, 2, 0x02)
    fake.state(3, 1, 0x81)
    fake.set(3, "PID_JASSAFETY_SAFETY_NAME_1", "Wind")
    state = await found.read(bus, "status", 0)
    assert state.rows["outputs"] == [
        Row(
            "0",
            "A",
            {
                "application": ngfc.BLIND,
                "sector": 7,
                "height": 50,
                "slat": 100,
                "moving": True,
                "priority": True,
            },
        ),
        Row(
            "1",
            "B",
            {
                "application": ngfc.SHUTTER,
                "sector": 9,
                "height": 0,
                "slat": None,
                "moving": False,
                "priority": False,
            },
        ),
        Row("2", "C", {"application": ngfc.SWITCH, "flap": True, "priority": True}),
        Row("3", "D", {"application": ngfc.DEACTIVATED}),
    ]
    assert state.values["central"] == {"shutter_actuator": False, "scenes": True}
    safety = state.rows["safety"]
    assert [r.key for r in safety] == [str(n) for n in range(1, 9)]
    assert safety[0].cells == {"name": "Wind", "status": ngfc.ACTIVE}
    assert safety[1].cells == {"name": None, "status": ngfc.INACTIVE}
    assert safety[7].cells["status"] == ngfc.ACTIVE
    assert fake.requests[0] == (208, bytes((0, 18, 3, 0, 0, 1)))


async def test_sectors_are_only_shown_when_sector_control_is_on() -> None:
    found, fake, bus = _actuator()
    fake.set(19, "PID_JASBLIND_SECTOR", 7)
    state = await found.read(bus, "status", 0)
    assert state.rows["outputs"][0].cells["sector"] is None


async def test_device_status_actions() -> None:
    found, fake, bus = _actuator(
        central={"CENTRAL_SCENES_ACTIVATED": 1, "CENTRAL_DIRECT_ACTIVATED": 1}
    )
    fake.state(19, 8, 0x01)
    await found.run(bus, "status", "move_down", 0, {}, row="0")
    await found.run(bus, "status", "stop", 0, {}, row="0")
    await found.run(bus, "status", "move_up", 0, {}, row="1")
    await found.run(bus, "status", "switch_on", 0, {}, row="2")
    await found.run(bus, "status", "all_up", 0, {})
    await found.run(bus, "status", "stop_all", 0, {})
    await found.run(bus, "status", "recall_scene", 0, {"scene": 5})
    await found.run(bus, "status", "store_scene", 0, {"scene": 5})
    assert fake.sent == [
        (19, "AL_JASBLIND_UP_DOWN", 1),
        (19, "AL_JASBLIND_STEP_STOP", 1),
        (20, "AL_JASSHUTTER_UP_DOWN", 0),
        (21, "AL_JASSWITCH_ON_OFF", 1),
        (1, "AL_JASDEVICE_COMMON_TRAVEL_UP_DOWN", 0),
        (1, "AL_JASDEVICE_COMMON_TRAVEL_STOP", 1),
        (1, "AL_JASDEVICE_COMMON_SCENE_8_BIT", 4),
        (1, "AL_JASDEVICE_COMMON_SCENE_8_BIT", 132),
    ]
    assert fake.sends[0] == bytes((0, 134, 5, 0, 19, 1, 1, 1))


async def test_device_status_refusals() -> None:
    found, fake, bus = _actuator()
    with pytest.raises(IbusError, match="not moving"):
        await found.run(bus, "status", "stop", 0, {}, row="1")
    with pytest.raises(IbusError, match=str(ngfc.NOT_SWITCH)):
        await found.run(bus, "status", "switch_on", 0, {}, row="0")
    with pytest.raises(IbusError, match=str(ngfc.NO_SHADING)):
        await found.run(bus, "status", "move_up", 0, {}, row="3")
    for action, args in (
        ("move_all_height", {"position": 50}),
        ("all_up", {}),
        ("stop_all", {}),
        ("recall_scene", {"scene": 5}),
    ):
        with pytest.raises(IbusError, match=DISABLED):
            await found.run(bus, "status", action, 0, args)
    requests = len(fake.requests)
    for row in ("4", "01", None):
        with pytest.raises(ValueError, match=r"Unknown output|needs a row"):
            await found.run(bus, "status", "move_up", 0, {}, row=row)
    with pytest.raises(ValueError):
        await found.run(bus, "status", "recall_scene", 0, {"scene": 65})
    assert len(fake.requests) == requests
    fake.set(1, "PID_JASDEVICE_CENTRAL_DIRECT_ACTIVATED", 1)
    fake.session = 1
    with pytest.raises(IbusError, match="no write access"):
        await found.run(bus, "status", "all_up", 0, {})
    assert fake.sent == []


async def test_central_height_when_enabled_and_revoke() -> None:
    found, fake, bus = _actuator(central={"CENTRAL_DIRECT_ACTIVATED": 1})
    await found.run(bus, "status", "move_all_height", 0, {"position": 50})
    await found.run(bus, "status", "move_all_slat", 0, {"position": 100})
    assert fake.sent == [
        (1, "AL_JASDEVICE_COMMON_HEIGHT", 127),
        (1, "AL_JASDEVICE_COMMON_SLATPOSITION", 255),
    ]
    requests = len(fake.requests)
    await found.run(bus, "status", "revoke", 0, {})
    assert fake.requests[requests:] == [(208, bytes((0, 18, 3, 0, 0, 2)))]


def _blind_settings(fake: FakeEpos, channel: int, prefix: str) -> None:
    for name, value in {
        "ENABLE_SUN_PROTECTION": 1,
        "ENABLE_OVERHEAT_PROTECTION": 1,
        "POS_SUN_0": 11,
        "SP_SUN_DELAY_0": 60,
        "POS_SUN_1": 1,
        "POS_OVERHEAT": 20,
        "UPPER_OVERHEAT_LIMIT": 28,
        "DELAY_PRESENCE_1": 30,
        "TRAVEL_TIME_DETECTION": 1,
        "SLAT_WORKING_POSITON_ENABLED": 1,
        "DUR_OF_TOTAL_SLAT_ADJUST": 1200,
        "NUMR_OF_SLAT_TURNS": 5,
        "SELECTED_ALARM_1": 1,
        "SELECTED_ALARM_2": 2,
        "SELECTED_ALARM_3": 9,
        "SELECTED_ALARM_4": 10,
        "SELECTED_ALARM_5": 11,
        "ENABLE_CHANNEL_ALARM_1": 1,
        "ENABLE_FORCED_2BIT": 1,
        "POS_HEIGHT_1": 253,
        "POS_SLAT_1": 51,
        "POS_HEIGHT_5": 255,
        "ENABLE_SCENES": 1,
        "USE_SCENE_1": 1,
        "KNX_SCENE_NO_1": 10,
        "SCENE_DELAY_1": 5,
    }.items():
        fake.set(channel, prefix + name, value)
    fake.set(channel, prefix + "NAME_CHANNEL_ALARM_1", "Local")
    fake.set(channel, prefix + "NAME_FORCED_2BIT", "Forced")


def _blind_states(fake: FakeEpos) -> None:
    for index, value, size in (
        (1, 0x03, 1),
        (2, 0x2A, 1),
        (6, 0x11, 1),
        (7, -150, 2),
        (8, 0x08, 1),
        (9, 1020, 2),
        (10, 0, 2),
        (11, 128, 1),
        (12, 255, 1),
        (43, 0x05, 1),
        (44, 30000, 4),
        (45, 0xFFFFFFFF, 4),
        (46, 1, 1),
    ):
        fake.state(19, index, value, size)


async def test_blind() -> None:
    found, fake, bus = _actuator()
    _blind_settings(fake, 19, "PID_JASBLIND_")
    fake.set(19, "PID_JASBLIND_LOGIC_CHANNEL", 3)
    fake.set(19, "PID_JASBLIND_DESCRIPTION", "Living room")
    fake.set(3, "PID_JASSAFETY_SAFETY_ACTIVATED_1", 1)
    fake.set(3, "PID_JASSAFETY_SAFETY_NAME_1", "Wind")
    _blind_states(fake)
    state = await found.read(bus, "blind", 0)
    assert state.values["general"] == {
        "name": "Living room",
        "logic": 3,
        "sun_protection": True,
        "moving": False,
        "priority": True,
    }
    assert state.values["control"] == {
        "height": 100,
        "slat": 0,
        "position_valid": True,
        "slat_valid": True,
        "upper_end": False,
        "lower_end": True,
        "limited": True,
        "travel_time_up": 30.0,
        "travel_time_down": ngfc.UNKNOWN,
        "working_position": True,
        "slat_turn_time": 1200,
        "slat_steps": 5,
    }
    assert state.values["shading"] == {
        "glare_protection": True,
        "heating_cooling": False,
        "overheat_protection": True,
        "mode": ngfc.GLARE_PROTECTION,
        "automatic": True,
        "automatic_blocked": True,
        "direct_blocked": False,
        "sun": True,
        "presence": True,
        "room_temperature": -1.5,
        "presence_delay": 30,
        "absence_delay": 0,
        "overheat_limit": 28,
    }
    priorities = [r.cells for r in state.rows["priorities"]]
    assert priorities[:6] == [
        {
            "assigned": ngfc.CENTRAL_SAFETY,
            "number": 1,
            "name": "Wind",
            "status": ngfc.ACTIVE,
        },
        {
            "assigned": ngfc.CENTRAL_SAFETY,
            "number": 2,
            "name": ngfc.NOT_ENABLED,
            "status": ngfc.INACTIVE,
        },
        {
            "assigned": ngfc.OUTPUT_SAFETY,
            "number": 1,
            "name": "Local",
            "status": ngfc.ACTIVE,
        },
        {
            "assigned": ngfc.OUTPUT_SAFETY,
            "number": 2,
            "name": ngfc.NOT_ENABLED,
            "status": ngfc.INACTIVE,
        },
        {
            "assigned": ngfc.FORCED_2BIT,
            "number": None,
            "name": "Forced",
            "status": ngfc.INACTIVE,
        },
        {
            "assigned": ngfc.UNUSED,
            "number": None,
            "name": None,
            "status": ngfc.INACTIVE,
        },
    ]
    assert [(r.key, r.cells) for r in state.rows["reactions"]] == [
        ("glare_sun", {"reaction": ngfc.POSITION, "number": 2, "delay": 60}),
        ("glare_no_sun", {"reaction": ngfc.REACTIONS[1], "number": None, "delay": 0}),
        ("overheat", {"reaction": ngfc.SCENE_ASSIGNMENT, "number": 7}),
    ]
    positions = state.rows["positions"]
    assert positions[0].cells == {"height": ngfc.UNCHANGED, "slat": 20}
    assert positions[4].label == ngfc.WORKING_POSITION
    assert positions[4].cells == {"height": 100, "slat": 0}
    scenes = state.rows["scenes"]
    assert len(scenes) == 16
    assert scenes[0].cells == {
        "used": True,
        "number": 10,
        "height": 50,
        "delay": 5,
        "slat": 100,
    }
    assert scenes[1].cells == {"used": False}


async def test_shutter_with_templates() -> None:
    found, fake, bus = _actuator(outputs=(_BLIND.id, _SHUTTER.id))
    for flag in ("USE_TEMPLATE_2", "USE_TEMPLATE_3", "USE_TEMPLATE_4"):
        fake.set(20, f"PID_JASSHUTTER_{flag}", 1)
    _blind_settings(fake, 18, "PID_JASSHUTTER_TEMPLATE_")
    fake.set(20, "PID_JASSHUTTER_TRAVEL_TIME_UP", 45)
    fake.set(20, "PID_JASSHUTTER_SELECTED_ALARM_1", 9)
    fake.set(20, "PID_JASSHUTTER_NAME_CHANNEL_ALARM_1", "Own name")
    state = await found.read(bus, "shutter", 1)
    control = state.values["control"]
    assert "slat" not in control
    assert control["travel_time_up"] == 45
    assert state.values["shading"]["glare_protection"] is True
    assert state.rows["priorities"][2].cells["name"] == "Local"
    # Glare protection at sun is position 2 from the template.
    assert state.rows["reactions"][0].cells["number"] == 2
    assert state.rows["scenes"] == []
    fake.set(20, "PID_JASSHUTTER_ENABLE_SCENES", 1)
    state = await found.read(bus, "shutter", 1)
    assert state.rows["scenes"][0].cells == {
        "used": True,
        "number": 10,
        "height": 0,
        "delay": 5,
    }


async def test_scenes_follow_the_setting_of_the_output() -> None:
    """The template only gives the assignments; the output itself enables scenes."""
    found, fake, bus = _actuator()
    fake.set(19, "PID_JASBLIND_USE_TEMPLATE_4", 1)
    fake.set(17, "PID_JASBLIND_TEMPLATE_ENABLE_SCENES", 1)
    fake.set(17, "PID_JASBLIND_TEMPLATE_USE_SCENE_2", 1)
    fake.set(19, "PID_JASBLIND_USE_SCENE_1", 1)
    assert (await found.read(bus, "blind", 0)).rows["scenes"] == []
    for action in ("recall_scene", "store_scene"):
        with pytest.raises(IbusError, match=DISABLED):
            await found.run(bus, "blind", action, 0, {"scene": 2})
    fake.set(19, "PID_JASBLIND_ENABLE_SCENES", 1)
    fake.set(17, "PID_JASBLIND_TEMPLATE_ENABLE_SCENES", 0)
    scenes = (await found.read(bus, "blind", 0)).rows["scenes"]
    assert [r.cells["used"] for r in scenes[:3]] == [False, True, False]
    await found.run(bus, "blind", "recall_scene", 0, {"scene": 2})
    assert fake.sent == [(19, "AL_JASBLIND_SCENE_8_BIT", 1)]


async def test_pages_of_other_functions_show_a_note() -> None:
    found, _, bus = _actuator(outputs=(_BLIND.id, _SHUTTER.id, _SWITCH.id))
    assert await found.read(bus, "shutter", 0) == PageState(notes=[ngfc.NOT_SHUTTER])
    assert await found.read(bus, "blind", 2) == PageState(notes=[ngfc.NOT_BLIND])
    assert await found.read(bus, "switch", 1) == PageState(notes=[ngfc.NOT_SWITCH])
    with pytest.raises(IbusError, match=str(ngfc.NOT_BLIND)):
        await found.run(bus, "blind", "move_up", 1, {})
    with pytest.raises(IbusError, match=str(ngfc.NOT_SWITCH)):
        await found.run(bus, "switch", "switch_on", 0, {})
    with pytest.raises(ValueError):
        await found.read(bus, "blind", 4)


async def test_blind_actions() -> None:
    found, fake, bus = _actuator()
    fake.set(19, "PID_JASBLIND_ENABLE_SCENES", 1)
    for action, args in (
        ("move_up", {}),
        ("step_down", {}),
        ("move_to_height", {"position": 50}),
        ("move_to_slat", {"position": 20}),
        ("limit_travel_on", {}),
        ("limit_travel_off", {}),
        ("reference_travel", {}),
        ("activate_automatic", {}),
        ("block_automatic", {}),
        ("release_direct", {}),
        ("set_sun_height", {"position": 100}),
        ("set_sun_slat", {"position": 0}),
        ("store_scene", {"scene": 1}),
    ):
        await found.run(bus, "blind", action, 0, args)
    assert [(h.removeprefix("AL_JASBLIND_"), v) for _, h, v in fake.sent] == [
        ("UP_DOWN", 0),
        ("STEP_STOP", 1),
        ("HEIGHT_POSITION", 127),
        ("SLATPOSITION", 51),
        ("LIMIT_TRAVEL", 1),
        ("LIMIT_TRAVEL", 0),
        ("REFERENCE_TRAVEL", 0),
        ("ACTIVATION_AUTOMATIC", 1),
        ("AUTOMATIC_MODE_DISABLE", 1),
        ("DIRECT_MODE_DISABLE", 0),
        ("SUN_HEIGHT", 255),
        ("SUN_SLAT", 0),
        ("SCENE_8_BIT", 128),
    ]
    with pytest.raises(IbusError, match="not moving"):
        await found.run(bus, "blind", "stop", 0, {})
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "blind", "working_position", 0, {})
    fake.set(19, "PID_JASBLIND_USE_TEMPLATE_1", 1)
    fake.set(17, "PID_JASBLIND_TEMPLATE_SLAT_WORKING_POSITON_ENABLED", 1)
    await found.run(bus, "blind", "working_position", 0, {})
    assert fake.sent[-1] == (19, "AL_JASBLIND_UP_SHADING", 1)
    with pytest.raises(ValueError, match="Unknown action"):
        await found.run(bus, "shutter", "move_to_slat", 1, {"position": 1})


@pytest.mark.parametrize(
    ("number", "shutter", "blind"),
    [
        (0xB101, "AL_JASSHUTTER_REFERENCE_TRAVEL", "AL_JASBLIND_REFERENCE_TRAVEL"),
        (0xB105, "AL_JASSHUTTER_CALIBRATION_TRAVEL", "AL_JASBLIND_REFERENCE_TRAVEL"),
    ],
)
async def test_reference_and_calibration_travel(
    number: int, shutter: str, blind: str
) -> None:
    found, fake, bus = _actuator(number, outputs=(_BLIND.id, _SHUTTER.id))
    await found.run(bus, "shutter", "reference_travel", 1, {})
    await found.run(bus, "blind", "reference_travel", 0, {})
    assert fake.sent == [(20, shutter, 0), (19, blind, 0)]


async def test_switch() -> None:
    found, fake, bus = _actuator(outputs=(_SWITCH.id,))
    fake.state(19, 1, 1)
    fake.set(19, "PID_JASSWITCH_INVERT_OUTPUT", 1)
    fake.set(19, "PID_JASSWITCH_DESCRIPTION", "Fan")
    fake.set(19, "PID_JASSWITCH_SELECTED_ALARM_1", 11)
    fake.set(19, "PID_JASSWITCH_ENABLE_FORCED_2BIT", 1)
    fake.set(19, "PID_JASSWITCH_NAME_FORCED_2BIT", "Fire")
    state = await found.read(bus, "switch", 0)
    assert state.values["general"] == {
        "name": "Fan",
        "flap": _epos.ON,
        "inverted": True,
        "staircase": False,
        "logic": None,
        "priority": False,
    }
    assert state.rows["priorities"][0].cells == {
        "assigned": ngfc.FORCED_2BIT,
        "number": None,
        "name": "Fire",
        "status": ngfc.INACTIVE,
    }
    for action in ("switch_off", "forced_on", "forced_off", "forced_release"):
        await found.run(bus, "switch", action, 0, {})
    assert fake.sent == [
        (19, "AL_JASSWITCH_ON_OFF", 0),
        (19, "AL_JASSWITCH_FORCED_OPERATION", 3),
        (19, "AL_JASSWITCH_FORCED_OPERATION", 2),
        (19, "AL_JASSWITCH_FORCED_OPERATION", 0),
    ]


async def test_switch_forced_operation_disabled_by_the_parameters() -> None:
    found, fake, bus = _actuator(outputs=(_SWITCH.id,))
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "switch", "forced_on", 0, {})
    assert fake.sent == []


async def test_logic_wind_speed_threshold() -> None:
    found, fake, bus = _actuator()
    fake.set(5, "PID_JASLOGIC_FUNCTION_LOGIC", 5)
    fake.set(5, "PID_JASLOGIC_THRESHOLD_TYPE", 12)
    fake.state(5, 2, 1250, 4)
    state = await found.read(bus, "logic", 0, item=1)
    assert len(state.rows["channels"]) == 12
    assert state.values["logic"]["upper"] == 12.5
    assert state.values["logic"]["unit"] == "m/s"
    await found.run(bus, "logic", "threshold_input", 0, {"value": 7.5}, item=1)
    assert fake.sent == [(5, "AL_JASLOGIC_THRESHOLD_5", float16(750))]


async def test_the_shifted_layout_of_the_4_230_4_2() -> None:
    found, fake, bus = _actuator(0xB10C, outputs=(_BLIND.id,))
    fake.state(2, 1, 0x02)
    fake.set(2, "PID_JASSAFETY_SAFETY_NAME_2", "Rain")
    state = await found.read(bus, "status", 0)
    assert state.rows["outputs"][0].cells["application"] == ngfc.BLIND
    assert state.rows["safety"][1].cells == {"name": "Rain", "status": ngfc.ACTIVE}
    fake.set(4, "PID_JASLOGIC_FUNCTION_LOGIC", 2)
    logic = await found.read(bus, "logic", 0)
    assert logic.values["logic"]["function"] == _epos.LOGIC_FUNCTIONS[2]


def test_reactions_and_modes() -> None:
    assert ngfc.reaction(10) == (ngfc.POSITION, 1)
    assert ngfc.reaction(29) == (ngfc.SCENE_ASSIGNMENT, 16)
    assert ngfc.reaction(31) == (ngfc.WORKING_POSITION, None)
    assert ngfc.reaction(30) == (None, None)
    assert ngfc.shading_mode(0x00, ngfc.GLARE_PROTECTION) == ngfc.NOT_ACTIVE
    assert ngfc.shading_mode(0x01, ngfc.HEATING_COOLING) == ngfc.HEATING_COOLING
    assert ngfc.shading_mode(0x91, None) == ngfc.OVERHEAT_PROTECTION
    assert ngfc.shading_mode(0x03, None) == ngfc.STANDBY
    assert ngfc.shading_mode(0x07, None) == ngfc.OVERRIDDEN
