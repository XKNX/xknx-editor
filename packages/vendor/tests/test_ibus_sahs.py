"""The SA/S and SAH/S actuators against a device that answers as one does, with a description
built for the tests."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import replace

import pytest

from packages.vendor.tests.ibus_epos_support import FakeEpos, Fn, assert_real, load
from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, _epos, sahs
from xknxeditor.vendor.ibus._epos import (
    DISABLED,
    OFF,
    ON,
    compressed_energy,
    float16,
    float32,
)
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import IbusError, Label, PageState, Row

_SW, _SH = "PID_SAHSWITCH_CHANNEL_", "PID_SAHSHUTTER_CHANNEL_"
_EM, _GM = "PID_ENERGY_MEASUREMENT_", "PID_GROUP_MONITORING_"
# The parameters of scene n = 1 to 16: index base + step * n + offset, and size.
_SCENE = {"ASSIGN_SCENE_NO": (0, 1), "SCENE_DELAY": (1, 2)}


def _scenes(
    prefix: str, base: int, step: int, kinds: Mapping[str, tuple[int, int]]
) -> dict[str, tuple[int, int]]:
    return {
        f"{prefix}{kind}_{n}": (base + step * n + offset, size)
        for n in range(1, 17)
        for kind, (offset, size) in kinds.items()
    }


# The functions of the descriptions H_8_1_0 (shutters) and P_2_1_0 (energy), limited
# to what the tests use; "pS.", "pH." and "pE." refer to the switch, shutter and energy
# templates.
_DEVICE_H = Fn(
    0xE006,
    inputs={
        "AL_SAHDEVICE_COMMON_SWITCHING": 2,
        "AL_SAHDEVICE_LOAD_SHEDDING_STAGE": 3,
        "AL_SAHDEVICE_COMMON_TRAVEL_UP_DOWN": 4,
        "AL_SAHDEVICE_COMMON_TRAVEL_STOP": 5,
        "AL_SAHDEVICE_COMMON_HEIGHT": 6,
        "AL_SAHDEVICE_COMMON_SLATPOSITION": 7,
        "AL_SAHDEVICE_COMMON_SCENE_8_BIT": 8,
    },
    parameters={
        "PID_SAHDEVICE_CENTRAL_SWITCHING_ACTIVATED": (6, 1),
        "PID_SAHDEVICE_LOADSHEDDING_ACTIVATED": (7, 1),
        "PID_SAHDEVICE_CENTRAL_SHUTTER_ACTIVATED": (8, 1),
        "PID_SAHDEVICE_SCENES_ACTIVATED": (9, 1),
    },
    conditions={
        "AL_SAHDEVICE_COMMON_SWITCHING": "p6",
        "AL_SAHDEVICE_LOAD_SHEDDING_STAGE": "p7",
        "AL_SAHDEVICE_COMMON_TRAVEL_UP_DOWN": "p8",
        "AL_SAHDEVICE_COMMON_TRAVEL_STOP": "p8",
        "AL_SAHDEVICE_COMMON_HEIGHT": "p8",
        "AL_SAHDEVICE_COMMON_SLATPOSITION": "p8",
        "AL_SAHDEVICE_COMMON_SCENE_8_BIT": "p9",
    },
)

_SECURITY_H = Fn(
    0xE003,
    inputs={
        "AL_SAHSECURITY_SECURITY_1": 1,
        "AL_SAHSECURITY_SECURITY_2": 2,
        "AL_SAHSECURITY_SECURITY_3": 3,
        "AL_SAHSECURITY_WINDALARM_1": 4,
        "AL_SAHSECURITY_WINDALARM_2": 5,
        "AL_SAHSECURITY_WINDALARM_3": 6,
        "AL_SAHSECURITY_RAINALARM": 7,
        "AL_SAHSECURITY_FROSTALARM": 8,
    },
    parameters={
        "PID_SAHSECURITY_SECURITY_ACTIVATED_1": (2, 1),
        "PID_SAHSECURITY_SECURITY_ACTIVATED_2": (4, 1),
        "PID_SAHSECURITY_SECURITY_ACTIVATED_3": (6, 1),
        "PID_SAHSECURITY_WIND_ACTIVATED_1": (9, 1),
        "PID_SAHSECURITY_WIND_ACTIVATED_2": (10, 1),
        "PID_SAHSECURITY_WIND_ACTIVATED_3": (11, 1),
        "PID_SAHSECURITY_RAIN_ACTIVATED": (13, 1),
        "PID_SAHSECURITY_FROST_ACTIVATED": (15, 1),
    },
    conditions={
        "AL_SAHSECURITY_SECURITY_1": "p2",
        "AL_SAHSECURITY_SECURITY_2": "p4",
        "AL_SAHSECURITY_SECURITY_3": "p6",
        "AL_SAHSECURITY_WINDALARM_1": "p9",
        "AL_SAHSECURITY_WINDALARM_2": "p10",
        "AL_SAHSECURITY_WINDALARM_3": "p11",
        "AL_SAHSECURITY_RAINALARM": "p13",
        "AL_SAHSECURITY_FROSTALARM": "p15",
    },
)

_LOGIC = Fn(
    0xE004,
    inputs={
        "AL_SAHLOGIC_LOGIC_A": 1,
        "AL_SAHLOGIC_LOGIC_A_1": 2,
        "AL_SAHLOGIC_LOGIC_B": 3,
        "AL_SAHLOGIC_THRESHOLD_3": 7,
        "AL_SAHLOGIC_THRESHOLD_UPPERLIMIT_3": 18,
        "AL_SAHLOGIC_THRESHOLD_LOWERLIMIT_3": 29,
    },
    outputs={
        "AL_SAHLOGIC_STATUS_LOGIC": 1,
        "AL_SAHLOGIC_STATUS_LOGIC_1": 2,
        "AL_SAHLOGIC_STATUS_THRESHOLD": 4,
    },
    parameters={
        "PID_SAHLOGIC_FUNCTION_LOGIC": (1, 1),
        "PID_SAHLOGIC_INVERT": (6, 1),
        "PID_SAHLOGIC_THRESHOLD_TYPE": (10, 1),
        "PID_SAHLOGIC_CHANGE_THRESHOLD_BUS": (33, 1),
        "PID_SAHLOGIC_CHANGE_THRESHOLD_IBUS_TOOL": (35, 1),
    },
    conditions={
        "AL_SAHLOGIC_LOGIC_A": "p1 c1 equal p1 c2 equal p1 c3 equal p1 c4 equal or or or",
        "AL_SAHLOGIC_LOGIC_A_1": "p1 c6 equal",
        "AL_SAHLOGIC_LOGIC_B": "p1 c1 equal p1 c2 equal p1 c3 equal p1 c4 equal or or or",
        "AL_SAHLOGIC_THRESHOLD_3": "p10 c4 equal",
        "AL_SAHLOGIC_THRESHOLD_UPPERLIMIT_3": "p33 p10 c4 equal and",
        "AL_SAHLOGIC_THRESHOLD_LOWERLIMIT_3": "p33 p10 c4 equal and",
    },
)

_SWITCH = Fn(
    0xE001,
    inputs={
        "AL_SAHSWITCH_CHANNEL_SWITCHING": 1,
        "AL_SAHSWITCH_CHANNEL_BLOCKING": 2,
        "AL_SAHSWITCH_CHANNEL_FORCE_OPERATION": 3,
        "AL_SAHSWITCH_CHANNEL_FORCE_OPERATION_1": 4,
        "AL_SAHSWITCH_CHANNEL_LOAD_SHEDDING_STAGE": 5,
        "AL_SAHSWITCH_CHANNEL_STAIRCASE_DISABLE": 6,
        "AL_SAHSWITCH_CHANNEL_DISABLE_TIME_FUNCTION": 7,
        "AL_SAHSWITCH_CHANNEL_STAIRCASE_ON": 8,
        "AL_SAHSWITCH_CHANNEL_STAIRCASE_DURATION": 9,
        "AL_SAHSWITCH_CHANNEL_BLINKING": 10,
        "AL_SAHSWITCH_CHANNEL_SCENE_8_BIT": 11,
    },
    parameters={
        "PID_SAHSWITCH_CHANNEL_SECURITY_ACTIVE": (3, 1),
        "PID_SAHSWITCH_CHANNEL_TIME_FUNCTION": (4, 1),
        "PID_SAHSWITCH_CHANNEL_SCENES_ACTIVATED": (5, 1),
        "PID_SAHSWITCH_CHANNEL_LOAD_SHEDDING": (6, 1),
        "PID_SAHSWITCH_CHANNEL_LOGIC_IF_ACTIV": (8, 1),
        "PID_SAHSWITCH_CHANNEL_USE_TEMPLATE": (11, 1),
        "PID_SAHSWITCH_CHANNEL_OUTPUT_BEHAVIOUR": (12, 1),
        "PID_SAHSWITCH_CHANNEL_USE_TEMPLATE_1": (22, 1),
        "PID_SAHSWITCH_CHANNEL_ENABLE_FORCED_OPERATION": (24, 1),
        "PID_SAHSWITCH_CHANNEL_ACTION_BLOCKING": (28, 1),
        "PID_SAHSWITCH_CHANNEL_USE_TEMPLATE_LS": (30, 1),
        "PID_SAHSWITCH_CHANNEL_CHANGE_VIA_GO": (32, 1),
        "PID_SAHSWITCH_CHANNEL_CHANGE_VIA_IBUS": (33, 1),
        "PID_SAHSWITCH_CHANNEL_USE_TEMPLATE_2": (39, 1),
        "PID_SAHSWITCH_CHANNEL_DISABLE_DELAY_FUNCTION": (42, 1),
        "PID_SAHSWITCH_CHANNEL_USE_TEMPLATE_3": (44, 1),
        "PID_SAHSWITCH_CHANNEL_DISABLE_STAIRCASE_FUNCTION": (52, 1),
        "PID_SAHSWITCH_CHANNEL_CHANGE_STAIRCASE_TIME": (54, 1),
        "PID_SAHSWITCH_CHANNEL_CHANGE_STAIRCASE_TIME_IBUS": (55, 1),
        "PID_SAHSWITCH_CHANNEL_USE_TEMPLATE_4": (58, 1),
        "PID_SAHSWITCH_CHANNEL_BLINKING_ACTIV": (59, 1),
        "PID_SAHSWITCH_CHANNEL_USE_TEMPLATE_5": (64, 1),
    }
    | _scenes("PID_SAHSWITCH_CHANNEL_", 63, 4, _SCENE),
    conditions={
        "AL_SAHSWITCH_CHANNEL_BLOCKING": "p22 not p28 and p22 pS.27 and or",
        "AL_SAHSWITCH_CHANNEL_FORCE_OPERATION": (
            "p22 not p24 p24 c3 notequal and and p22 pS.23 pS.23 c3 notequal and and or"
        ),
        "AL_SAHSWITCH_CHANNEL_FORCE_OPERATION_1": "p22 not p24 c3 equal and p22 pS.23 c3 equal and or",
        "AL_SAHSWITCH_CHANNEL_LOAD_SHEDDING_STAGE": "p30 not p32 and p30 pS.31 and or",
        "AL_SAHSWITCH_CHANNEL_STAIRCASE_DISABLE": (
            "p44 not p4 c1 equal p52 and and p44 p4 c1 equal pS.51 and and or"
        ),
        "AL_SAHSWITCH_CHANNEL_DISABLE_TIME_FUNCTION": (
            "p39 not p4 c2 equal p42 and and p39 p4 c2 equal pS.41 and and or"
        ),
        "AL_SAHSWITCH_CHANNEL_STAIRCASE_ON": "p4 c1 equal",
        "AL_SAHSWITCH_CHANNEL_STAIRCASE_DURATION": (
            "p44 not p4 c1 equal p54 and and p44 p4 c1 equal pS.53 and and or"
        ),
        "AL_SAHSWITCH_CHANNEL_BLINKING": "p4 c3 equal",
        "AL_SAHSWITCH_CHANNEL_SCENE_8_BIT": "p5",
    },
)

_SHUTTER = Fn(
    0xE005,
    inputs={
        "AL_SAHSHUTTER_CHANNEL_TRAVEL_UP_DOWN": 1,
        "AL_SAHSHUTTER_CHANNEL_STOP_TRAVEL": 2,
        "AL_SAHSHUTTER_CHANNEL_STOP_TRAVEL_1": 3,
        "AL_SAHSHUTTER_CHANNEL_LIMIT_TRAVEL": 4,
        "AL_SAHSHUTTER_CHANNEL_HEIGH": 6,
        "AL_SAHSHUTTER_CHANNEL_SLATPOSTION": 7,
        "AL_SAHSHUTTER_CHANNEL_REFERENCE_TRAVEL": 8,
        "AL_SAHSHUTTER_CHANNEL_BLOCKING": 9,
        "AL_SAHSHUTTER_CHANNEL_FORCE_OPERATION": 10,
        "AL_SAHSHUTTER_CHANNEL_FORCE_OPERATION_1": 11,
        "AL_SAHSHUTTER_CHANNEL_ACTIVATION_AUTOMATIC": 12,
        "AL_SAHSHUTTER_CHANNEL_SUN": 13,
        "AL_SAHSHUTTER_CHANNEL_SUN_HEIGHT": 14,
        "AL_SAHSHUTTER_CHANNEL_SUN_SLAT": 15,
        "AL_SAHSHUTTER_CHANNEL_AUTOMATIC_DISABLE": 16,
        "AL_SAHSHUTTER_CHANNEL_DIRECT_MODE_DISABLE": 17,
        "AL_SAHSHUTTER_CHANNEL_SCENE_8_BIT": 18,
    },
    parameters={
        "PID_SAHSHUTTER_CHANNEL_OPERATION_MODE": (2, 1),
        "PID_SAHSHUTTER_CHANNEL_WEATHER_ALARM_ACTIVE": (3, 1),
        "PID_SAHSHUTTER_CHANNEL_SUN_PROTECTION_ACTIVE": (4, 1),
        "PID_SAHSHUTTER_CHANNEL_SCENES_ACTIVATED": (5, 1),
        "PID_SAHSHUTTER_CHANNEL_LOGIC_IF_ACTIV": (6, 1),
        "PID_SAHSHUTTER_CHANNEL_USE_TEMPLATE_1": (26, 1),
        "PID_SAHSHUTTER_CHANNEL_ENABLE_OBJECT_REFERENCE_TRAVEL": (30, 1),
        "PID_SAHSHUTTER_CHANNEL_USE_TEMPLATE_2": (37, 1),
        "PID_SAHSHUTTER_CHANNEL_ENABLE_OBJECTS_POSS": (39, 1),
        "PID_SAHSHUTTER_CHANNEL_REDUCE_DRIVE_RANGE": (47, 1),
        "PID_SAHSHUTTER_CHANNEL_USE_TEMPLATE_3": (61, 1),
        "PID_SAHSHUTTER_CHANNEL_ENABLE_WIND_1": (62, 1),
        "PID_SAHSHUTTER_CHANNEL_ENABLE_WIND_2": (63, 1),
        "PID_SAHSHUTTER_CHANNEL_ENABLE_WIND_3": (64, 1),
        "PID_SAHSHUTTER_CHANNEL_ENABLE_FORCED_OP": (77, 1),
        "PID_SAHSHUTTER_CHANNEL_POS_BLOCKING": (82, 1),
        "PID_SAHSHUTTER_CHANNEL_PRIO_ORDER": (91, 1),
        "PID_SAHSHUTTER_CHANNEL_USE_TEMPLATE_4": (92, 1),
        "PID_SAHSHUTTER_CHANNEL_SWITCH_TO_AUTOMATIC_MODE": (96, 1),
        "PID_SAHSHUTTER_CHANNEL_SWITCH_TO_DIRECT_MODE": (97, 1),
        "PID_SAHSHUTTER_CHANNEL_POS_SUN_1": (98, 1),
        "PID_SAHSHUTTER_CHANNEL_POS_SUN_0": (103, 1),
        "PID_SAHSHUTTER_CHANNEL_USE_TEMPLATE_6": (120, 1),
    }
    | _scenes("PID_SAHSHUTTER_CHANNEL_", 118, 5, _SCENE),
    conditions={
        "AL_SAHSHUTTER_CHANNEL_STOP_TRAVEL": "p2",
        "AL_SAHSHUTTER_CHANNEL_STOP_TRAVEL_1": "p2 not",
        "AL_SAHSHUTTER_CHANNEL_LIMIT_TRAVEL": "p37 not p47 c2 equal and p37 pH.47 c2 equal and or",
        "AL_SAHSHUTTER_CHANNEL_HEIGH": "p37 not p39 and p37 pH.39 and or",
        "AL_SAHSHUTTER_CHANNEL_SLATPOSTION": "p37 not p39 p2 not and and p37 pH.39 p2 not and and or",
        "AL_SAHSHUTTER_CHANNEL_REFERENCE_TRAVEL": "p26 not p30 and p26 pH.30 and or",
        "AL_SAHSHUTTER_CHANNEL_BLOCKING": "p61 not p82 and p61 pH.82 and or",
        "AL_SAHSHUTTER_CHANNEL_FORCE_OPERATION": (
            "p61 not p77 p77 c3 notequal and and p61 pH.77 pH.77 c3 notequal and and or"
        ),
        "AL_SAHSHUTTER_CHANNEL_FORCE_OPERATION_1": "p61 not p77 c3 equal and p61 pH.77 c3 equal and or",
        "AL_SAHSHUTTER_CHANNEL_ACTIVATION_AUTOMATIC": "p4",
        "AL_SAHSHUTTER_CHANNEL_SUN": "p4",
        "AL_SAHSHUTTER_CHANNEL_SUN_HEIGHT": (
            "p92 not p4 p98 c7 equal and and p92 not p4 p103 c7 equal and "
            "and p92 p4 pH.98 c7 equal and and p92 p4 pH.103 c7 equal and "
            "and or or or"
        ),
        "AL_SAHSHUTTER_CHANNEL_SUN_SLAT": (
            "p92 not p4 p98 c7 equal p2 not and and and p92 not p4 p98 c8 "
            "equal p2 not and and and p92 not p4 p103 c7 equal p2 not and "
            "and and p92 not p4 p103 c8 equal p2 not and and and p92 p4 "
            "pH.98 c7 equal p2 not and and and p92 p4 pH.98 c8 equal p2 "
            "not and and and p92 p4 pH.103 c7 equal p2 not and and and "
            "p92 p4 pH.103 c8 equal p2 not and and and or or or or or or "
            "or"
        ),
        "AL_SAHSHUTTER_CHANNEL_AUTOMATIC_DISABLE": "p92 not p96 p4 and and p92 pH.96 p4 and and or",
        "AL_SAHSHUTTER_CHANNEL_DIRECT_MODE_DISABLE": "p92 not p97 p4 and and p92 pH.97 p4 and and or",
        "AL_SAHSHUTTER_CHANNEL_SCENE_8_BIT": "p5",
    },
)

_SWITCH_TEMPLATE = Fn(
    0xE011,
    parameters={
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_SECURITY_ACTIVE": (3, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_TIME_FUNCTION": (4, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_SCENES_ACTIVATED": (5, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_LOAD_SHEDDING": (6, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_LOGIC_IF_ACTIV": (7, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_OUTPUT_BEHAVIOUR": (11, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_ENABLE_FORCED_OPERATION": (23, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_ACTION_BLOCKING": (27, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_CHANGE_VIA_GO": (31, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_CHANGE_VIA_IBUS": (32, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_DISABLE_DELAY_FUNCTION": (41, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_DISABLE_STAIRCASE_FUNCTION": (51, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_CHANGE_STAIRCASE_TIME": (53, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_CHANGE_STAIRCASE_TIME_IBUS": (54, 1),
        "PID_SAHSWITCH_CHANNEL_TEMPLATE_BLINKING_ACTIV": (58, 1),
    }
    | _scenes("PID_SAHSWITCH_CHANNEL_TEMPLATE_", 62, 4, _SCENE),
)

_SHUTTER_TEMPLATE = Fn(
    0xE015,
    parameters={
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_OPERATION_MODE": (2, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_WEATHER_ALARM_ACTIVE": (3, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_SUN_PROTECTION_ACTIVE": (4, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_SCENES_ACTIVATED": (5, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_LOGIC_IF_ACTIV": (6, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_ENABLE_OBJECT_REFERENCE_TRAVEL": (30, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_ENABLE_OBJECTS_POSS": (39, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_REDUCE_DRIVE_RANGE": (47, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_ENABLE_WIND_1": (62, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_ENABLE_WIND_2": (63, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_ENABLE_WIND_3": (64, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_ENABLE_FORCED_OP": (77, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_POS_BLOCKING": (82, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_PRIO_ORDER": (91, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_SWITCH_TO_AUTOMATIC_MODE": (96, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_SWITCH_TO_DIRECT_MODE": (97, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_POS_SUN_1": (98, 1),
        "PID_SAHSHUTTER_CHANNEL_TEMPLATE_POS_SUN_0": (103, 1),
    }
    | _scenes("PID_SAHSHUTTER_CHANNEL_TEMPLATE_", 118, 5, _SCENE),
)


_DEVICE_S = Fn(
    0xE006,
    inputs={
        "AL_SAHDEVICE_COMMON_SWITCHING": 2,
        "AL_SAHDEVICE_LOAD_SHEDDING_STAGE": 3,
        "AL_SAHDEVICE_COMMON_SCENE_8_BIT": 4,
    },
    parameters={
        "PID_SAHDEVICE_CENTRAL_SWITCHING_ACTIVATED": (6, 1),
        "PID_SAHDEVICE_LOADSHEDDING_ACTIVATED": (7, 1),
        "PID_SAHDEVICE_SCENES_ACTIVATED": (8, 1),
    },
    conditions={
        "AL_SAHDEVICE_COMMON_SWITCHING": "p6",
        "AL_SAHDEVICE_LOAD_SHEDDING_STAGE": "p7",
        "AL_SAHDEVICE_COMMON_SCENE_8_BIT": "p8",
    },
)

_SECURITY_S = Fn(
    0xE003,
    inputs={
        "AL_SAHSECURITY_SECURITY_1": 1,
        "AL_SAHSECURITY_SECURITY_2": 2,
        "AL_SAHSECURITY_SECURITY_3": 3,
    },
    parameters={
        "PID_SAHSECURITY_SECURITY_ACTIVATED_1": (2, 1),
        "PID_SAHSECURITY_SECURITY_ACTIVATED_2": (4, 1),
        "PID_SAHSECURITY_SECURITY_ACTIVATED_3": (6, 1),
    },
    conditions={
        "AL_SAHSECURITY_SECURITY_1": "p2",
        "AL_SAHSECURITY_SECURITY_2": "p4",
        "AL_SAHSECURITY_SECURITY_3": "p6",
    },
)

_ENERGY = Fn(
    0xE017,
    inputs={
        "AL_ENERGY_MEASUREMENT_VOLTAGE_VALUE": 1,
        "AL_ENERGY_MEASUREMENT_POWER_FACTOR": 2,
        "AL_ENERGY_MEASUREMENT_RESET_TOTAL_ENERGY_CONSUMPTION": 3,
        "AL_ENERGY_MEASUREMENT_START_STOP_INTERMEDIATE_METER": 4,
        "AL_ENERGY_MEASUREMENT_MAXIMUM_THRESHOLD": 5,
        "AL_ENERGY_MEASUREMENT_MAXIMUM_THRESHOLD_1": 6,
        "AL_ENERGY_MEASUREMENT_OVERLOAD_THRESHOLD": 7,
        "AL_ENERGY_MEASUREMENT_OVERLOAD_THRESHOLD_1": 8,
        "AL_ENERGY_MEASUREMENT_IN_OPERATION_THRESHOLD": 9,
        "AL_ENERGY_MEASUREMENT_IN_OPERATION_THRESHOLD_1": 10,
        "AL_ENERGY_MEASUREMENT_STAND_BY_THRESHOLD": 11,
        "AL_ENERGY_MEASUREMENT_STAND_BY_THRESHOLD_1": 12,
        "AL_ENERGY_MEASUREMENT_CONTACT_STATUS_SUPERVISION_ACKNOWLEDGE": 13,
    },
    parameters={
        "PID_ENERGY_MEASUREMENT_POWER_CALCULATION": (9, 1),
        "PID_ENERGY_MEASUREMENT_ENERGY_CONSUMPTION": (10, 1),
        "PID_ENERGY_MEASUREMENT_MONITOR_LOAD_STATUS": (11, 1),
        "PID_ENERGY_MEASUREMENT_CONTACT_SUPERVISON": (12, 1),
        "PID_ENERGY_MEASUREMENT_GROUP_ASSIGN_1": (13, 1),
        "PID_ENERGY_MEASUREMENT_GROUP_ASSIGN_2": (14, 1),
        "PID_ENERGY_MEASUREMENT_GROUP_ASSIGN_3": (15, 1),
        "PID_ENERGY_MEASUREMENT_GROUP_ASSIGN_4": (16, 1),
        "PID_ENERGY_MEASUREMENT_USE_TEMPLATE_1": (18, 1),
        "PID_ENERGY_MEASUREMENT_CHANGE_VIA_GO": (22, 1),
        "PID_ENERGY_MEASUREMENT_CHANGE_VIA_IBUS": (23, 1),
        "PID_ENERGY_MEASUREMENT_USE_TEMPLATE_2": (30, 1),
        "PID_ENERGY_MEASUREMENT_RESET_VIA_GO": (41, 1),
        "PID_ENERGY_MEASUREMENT_INTERMEDIATE_METERS": (43, 1),
        "PID_ENERGY_MEASUREMENT_USE_TEMPLATE_3": (44, 1),
        "PID_ENERGY_MEASUREMENT_MONITORING_OPTION": (45, 1),
        "PID_ENERGY_MEASUREMENT_MEASUREMENT_UNIT_1": (46, 1),
        "PID_ENERGY_MEASUREMENT_MEASUREMENT_UNIT_2": (47, 1),
        "PID_ENERGY_MEASUREMENT_CHANGE_VIA_GO_1": (56, 1),
        "PID_ENERGY_MEASUREMENT_CHANGE_VIA_IBUS_1": (57, 1),
        "PID_ENERGY_MEASUREMENT_USE_TEMPLATE_4": (67, 1),
        "PID_ENERGY_MEASUREMENT_ENABLE_RESET": (72, 1),
    },
    conditions={
        "AL_ENERGY_MEASUREMENT_VOLTAGE_VALUE": "p18 not p9 p22 and and p18 p9 pE.22 and and or",
        "AL_ENERGY_MEASUREMENT_POWER_FACTOR": "p18 not p9 p22 and and p18 p9 pE.22 and and or",
        "AL_ENERGY_MEASUREMENT_RESET_TOTAL_ENERGY_CONSUMPTION": "p30 not p41 and p30 pE.41 and or",
        "AL_ENERGY_MEASUREMENT_START_STOP_INTERMEDIATE_METER": "p30 not p43 and p30 pE.43 and or",
        "AL_ENERGY_MEASUREMENT_MAXIMUM_THRESHOLD": (
            "p44 not p46 not p56 p45 c1 equal and and and p44 not p46 not "
            "p56 p45 c2 equal and and and p44 pE.46 not pE.56 pE.45 c1 "
            "equal and and and p44 pE.46 not pE.56 pE.45 c2 equal and and "
            "and p44 not p47 not p56 p45 c1 equal and and and p44 not p47 "
            "not p56 p45 c2 equal and and and p44 pE.47 not pE.56 pE.45 "
            "c1 equal and and and p44 pE.47 not pE.56 pE.45 c2 equal and "
            "and and or or or or or or or"
        ),
        "AL_ENERGY_MEASUREMENT_MAXIMUM_THRESHOLD_1": (
            "p44 not p46 p56 p45 c1 equal and and and p44 not p46 p56 p45 "
            "c2 equal and and and p44 pE.46 pE.56 pE.45 c1 equal and and "
            "and p44 pE.46 pE.56 pE.45 c2 equal and and and or or or"
        ),
        "AL_ENERGY_MEASUREMENT_OVERLOAD_THRESHOLD": (
            "p44 not p46 not p56 p45 c1 equal and and and p44 not p46 not "
            "p56 p45 c3 equal and and and p44 pE.46 not pE.56 pE.45 c1 "
            "equal and and and p44 pE.46 not pE.56 pE.45 c3 equal and and "
            "and p44 not p47 not p56 p45 c1 equal and and and p44 not p47 "
            "not p56 p45 c3 equal and and and p44 pE.47 not pE.56 pE.45 "
            "c1 equal and and and p44 pE.47 not pE.56 pE.45 c3 equal and "
            "and and or or or or or or or"
        ),
        "AL_ENERGY_MEASUREMENT_OVERLOAD_THRESHOLD_1": (
            "p44 not p46 p56 p45 c1 equal and and and p44 not p46 p56 p45 "
            "c3 equal and and and p44 pE.46 pE.56 pE.45 c1 equal and and "
            "and p44 pE.46 pE.56 pE.45 c3 equal and and and or or or"
        ),
        "AL_ENERGY_MEASUREMENT_IN_OPERATION_THRESHOLD": (
            "p44 not p46 not p56 p45 c1 equal and and and p44 not p46 not "
            "p56 p45 c3 equal and and and p44 pE.46 not pE.56 pE.45 c1 "
            "equal and and and p44 pE.46 not pE.56 pE.45 c3 equal and and "
            "and p44 not p47 not p56 p45 c1 equal and and and p44 not p47 "
            "not p56 p45 c3 equal and and and p44 pE.47 not pE.56 pE.45 "
            "c1 equal and and and p44 pE.47 not pE.56 pE.45 c3 equal and "
            "and and or or or or or or or"
        ),
        "AL_ENERGY_MEASUREMENT_IN_OPERATION_THRESHOLD_1": (
            "p44 not p46 p56 p45 c1 equal and and and p44 not p46 p56 p45 "
            "c3 equal and and and p44 pE.46 pE.56 pE.45 c1 equal and and "
            "and p44 pE.46 pE.56 pE.45 c3 equal and and and or or or"
        ),
        "AL_ENERGY_MEASUREMENT_STAND_BY_THRESHOLD": (
            "p44 not p46 not p56 p45 c1 equal and and and p44 not p46 not "
            "p56 p45 c4 equal and and and p44 pE.46 not pE.56 pE.45 c1 "
            "equal and and and p44 pE.46 not pE.56 pE.45 c4 equal and and "
            "and p44 not p47 not p56 p45 c1 equal and and and p44 not p47 "
            "not p56 p45 c4 equal and and and p44 pE.47 not pE.56 pE.45 "
            "c1 equal and and and p44 pE.47 not pE.56 pE.45 c4 equal and "
            "and and or or or or or or or"
        ),
        "AL_ENERGY_MEASUREMENT_STAND_BY_THRESHOLD_1": (
            "p44 not p46 p56 p45 c1 equal and and and p44 not p46 p56 p45 "
            "c4 equal and and and p44 pE.46 pE.56 pE.45 c1 equal and and "
            "and p44 pE.46 pE.56 pE.45 c4 equal and and and or or or"
        ),
        "AL_ENERGY_MEASUREMENT_CONTACT_STATUS_SUPERVISION_ACKNOWLEDGE": "p67 not p72 and p67 pE.72 and or",
    },
)

_GROUP = Fn(
    0xE019,
    inputs={
        "AL_GROUP_MONITORING_RESET_TOTAL_ENERGY_CONSUMPTION": 1,
        "AL_GROUP_MONITORING_MAXIMUM_THRESHOLD": 2,
        "AL_GROUP_MONITORING_MAXIMUM_THRESHOLD_1": 3,
        "AL_GROUP_MONITORING_OVERLOAD_THRESHOLD": 4,
        "AL_GROUP_MONITORING_OVERLOAD_THRESHOLD_1": 5,
        "AL_GROUP_MONITORING_IN_OPERATION_THRESHOLD": 6,
        "AL_GROUP_MONITORING_IN_OPERATION_THRESHOLD_1": 7,
        "AL_GROUP_MONITORING_STAND_BY_THRESHOLD": 8,
        "AL_GROUP_MONITORING_STAND_BY_THRESHOLD_1": 9,
    },
    parameters={
        "PID_GROUP_MONITORING_ENABLE_ENERGY_CONSUMPTION": (10, 1),
        "PID_GROUP_MONITORING_MONITOR_LOAD_STATUS": (11, 1),
        "PID_GROUP_MONITORING_RESET_VIA_GO": (27, 1),
        "PID_GROUP_MONITORING_MONITORING_OPTION": (29, 1),
        "PID_GROUP_MONITORING_MEASUREMENT_UNIT_1": (30, 1),
        "PID_GROUP_MONITORING_MEASUREMENT_UNIT_2": (31, 1),
        "PID_GROUP_MONITORING_CHANGE_VIA_GO": (40, 1),
        "PID_GROUP_MONITORING_CHANGE_VIA_IBUS": (41, 1),
    },
    conditions={
        "AL_GROUP_MONITORING_RESET_TOTAL_ENERGY_CONSUMPTION": "p27",
        "AL_GROUP_MONITORING_MAXIMUM_THRESHOLD": (
            "p30 not p40 p29 c1 equal and and p30 not p40 p29 c2 equal "
            "and and p31 not p40 p29 c1 equal and and p31 not p40 p29 c2 "
            "equal and and or or or"
        ),
        "AL_GROUP_MONITORING_MAXIMUM_THRESHOLD_1": "p30 p40 p29 c1 equal and and p30 p40 p29 c2 equal and and or",
        "AL_GROUP_MONITORING_OVERLOAD_THRESHOLD": (
            "p30 not p40 p29 c1 equal and and p30 not p40 p29 c3 equal "
            "and and p31 not p40 p29 c1 equal and and p31 not p40 p29 c3 "
            "equal and and or or or"
        ),
        "AL_GROUP_MONITORING_OVERLOAD_THRESHOLD_1": "p30 p40 p29 c1 equal and and p30 p40 p29 c3 equal and and or",
        "AL_GROUP_MONITORING_IN_OPERATION_THRESHOLD": (
            "p30 not p40 p29 c1 equal and and p30 not p40 p29 c3 equal "
            "and and p31 not p40 p29 c1 equal and and p31 not p40 p29 c3 "
            "equal and and or or or"
        ),
        "AL_GROUP_MONITORING_IN_OPERATION_THRESHOLD_1": "p30 p40 p29 c1 equal and and p30 p40 p29 c3 equal and and or",
        "AL_GROUP_MONITORING_STAND_BY_THRESHOLD": (
            "p30 not p40 p29 c1 equal and and p30 not p40 p29 c4 equal "
            "and and p31 not p40 p29 c1 equal and and p31 not p40 p29 c4 "
            "equal and and or or or"
        ),
        "AL_GROUP_MONITORING_STAND_BY_THRESHOLD_1": "p30 p40 p29 c1 equal and and p30 p40 p29 c4 equal and and or",
    },
)

_ENERGY_TEMPLATE = Fn(
    0xE018,
    parameters={
        "PID_ENERGY_MEASUREMENT_TEMPLATE_MONITOR_LOAD_STATUS": (11, 1),
        "PID_ENERGY_MEASUREMENT_TEMPLATE_CONTACT_SUPERVISON": (12, 1),
        "PID_ENERGY_MEASUREMENT_TEMPLATE_CHANGE_VIA_GO": (22, 1),
        "PID_ENERGY_MEASUREMENT_TEMPLATE_CHANGE_VIA_IBUS": (23, 1),
        "PID_ENERGY_MEASUREMENT_TEMPLATE_RESET_VIA_GO": (41, 1),
        "PID_ENERGY_MEASUREMENT_TEMPLATE_INTERMEDIATE_METERS": (43, 1),
        "PID_ENERGY_MEASUREMENT_TEMPLATE_MONITORING_OPTION": (45, 1),
        "PID_ENERGY_MEASUREMENT_TEMPLATE_MEASUREMENT_UNIT_1": (46, 1),
        "PID_ENERGY_MEASUREMENT_TEMPLATE_MEASUREMENT_UNIT_2": (47, 1),
        "PID_ENERGY_MEASUREMENT_TEMPLATE_CHANGE_VIA_GO_1": (56, 1),
        "PID_ENERGY_MEASUREMENT_TEMPLATE_CHANGE_VIA_IBUS_1": (57, 1),
        "PID_ENERGY_MEASUREMENT_TEMPLATE_ENABLE_RESET": (72, 1),
    },
)


_STATE_SIZES = {
    _SWITCH.id: {4: 2, 5: 2, 12: 4},
    _SHUTTER.id: {3: 2, 4: 2},
    _ENERGY.id: {
        **dict.fromkeys(range(2, 9), 2),
        **{10: 2, 11: 2, 12: 4, 13: 2, 14: 2, 15: 4, 16: 2, 17: 2, 18: 4},
        **dict.fromkeys((20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 33), 4),
    },
    _GROUP.id: {
        **dict.fromkeys(range(2, 9), 2),
        **dict.fromkeys((*range(10, 15), *range(16, 20)), 4),
    },
    _LOGIC.id: {1: 4, 2: 4},
}

_H8 = 0xA0C9  # SAH/S 8.6.7.1: security 3, logic 4, templates 28/29, outputs from 30
_S2 = 0xA0D2  # SA/S 2.6.2.2: security 2, logic 3, template 27, outputs from 28
_P2 = 0xA0E2  # SA/S 2.16.6.2: security 2, groups 3-6, logic 7, outputs 33 and 35


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    _epos.clear_descriptions()
    yield
    _epos.clear_descriptions()


def _actuator(
    number: int, outputs: Mapping[int, int]
) -> tuple[sahs.SahsDevice, FakeEpos, Bus]:
    """A device of ``number`` running the functions ``outputs`` by channel, which its
    description allows where the real one does."""
    found = sahs.device(ABB, number, 0x12)
    assert isinstance(found, sahs.SahsDevice)
    layout = found.layout
    templates = {
        "pS.": layout.switch_template,
        "pH.": layout.shutter_template,
        "pE.": layout.energy_template,
    }

    def placed(fn: Fn) -> Fn:
        conditions: dict[str, str] = {}
        for handle, condition in fn.conditions.items():
            for holder, channel in templates.items():
                condition = condition.replace(holder, f"p{channel}.")
            conditions[handle] = condition
        return replace(fn, conditions=conditions)

    device, security = (
        (_DEVICE_H, _SECURITY_H) if layout.shutters else (_DEVICE_S, _SECURITY_S)
    )
    functions = [
        placed(fn)
        for fn in (
            device,
            security,
            _LOGIC,
            _SWITCH,
            _SHUTTER,
            _ENERGY,
            _GROUP,
            _SWITCH_TEMPLATE,
            _SHUTTER_TEMPLATE,
            _ENERGY_TEMPLATE,
        )
    ]
    running = {1: device.id, layout.security: security.id}
    running |= {layout.logic + k: _LOGIC.id for k in range(24)}
    running[layout.switch_template] = _SWITCH_TEMPLATE.id
    if layout.shutters:
        running[layout.shutter_template] = _SHUTTER_TEMPLATE.id
    if layout.energy:
        running[layout.energy_template] = _ENERGY_TEMPLATE.id
    allowed: dict[int, tuple[int, ...]] = {c: (f,) for c, f in running.items()}
    if layout.energy:
        allowed |= {3 + n: (_GROUP.id,) for n in range(4)}
    for k in range(len(found.channels)):
        shutter = layout.shutters and k % 2 == 0
        allowed[layout.output(k)] = (
            (_SHUTTER.id, _SWITCH.id) if shutter else (_SWITCH.id,)
        )
        if layout.energy:
            allowed[layout.output(k) + 1] = (_ENERGY.id,)
    running |= outputs
    fake = load(sahs.FAMILY, found.definition, functions, running, allowed)
    fake.state_sizes = dict(_STATE_SIZES)
    return found, fake, Bus(fake, interval=0)


def _settings(
    fake: FakeEpos, channel: int, prefix: str, values: Mapping[str, int]
) -> None:
    for name, value in values.items():
        fake.set(channel, prefix + name, value)


@pytest.mark.parametrize("number", [_H8, _S2, _P2])
def test_the_functions_are_those_of_the_description(number: int) -> None:
    found, _, _ = _actuator(number, {})
    assert_real("IBUS_SAHS_DLL", sahs.FAMILY, found.definition)


def test_devices() -> None:
    first = sahs.device(ABB, 0xA0C9, 0x12)
    assert isinstance(first, sahs.SahsDevice)
    assert first.product.name == "SAH/S 8.6.7.1"
    assert first.definition == "H_8_1_0"
    other = sahs.device(BUSCH_JAEGER, 0xA0DD, 0x20)
    assert isinstance(other, sahs.SahsDevice)
    assert other.product.name == "SA/S 12.16.2.21"
    assert other.product.channels[-1] == "L"
    assert other.definition == "S_12_1_0"
    last = sahs.device(ABB, 0xA0E5, 0x12)
    assert isinstance(last, sahs.SahsDevice)
    assert (last.product.name, last.definition) == ("SA/S 12.16.6.2", "P_12_1_0")
    assert sahs.device(ABB, 0xA0C9, 0x11) is None
    assert sahs.device(0x0083, 0xA0C9, 0x12) is None
    assert sahs.device(ABB, 0xA0C8, 0x12) is None
    assert sahs.device(ABB, 0xA0E6, 0x12) is None
    assert sahs.PRODUCTS[0xA0DE][0] == "SA/S 2.16.5.2"
    assert len(sahs.examples()) == 29
    pages = {
        key: [p.key for p in d.pages()]
        for key, d in (("H", first), ("S", other), ("P", last))
    }
    assert pages["H"] == ["status", "details", "logic", "switch", "shutter"]
    assert pages["S"] == ["status", "details", "logic", "switch"]
    assert pages["P"][4:] == ["energy_overview", "energy", "groups"]
    status = other.page("status")
    assert "move_all_height" not in [a.key for a in status.actions]


async def test_device_status_of_switch_and_shutter_outputs() -> None:
    found, fake, bus = _actuator(_H8, {30: _SHUTTER.id, 32: _SWITCH.id})
    fake.state(32, 3, 1)
    fake.state(32, 12, 1 << 14, 4)
    fake.set(30, _SH + "WEATHER_ALARM_ACTIVE", 1)
    fake.state(30, 3, 510, 2)
    fake.state(30, 4, 1020, 2)
    fake.state(30, 2, 0x01)
    fake.state(30, 45, 0x04)
    fake.set(3, "PID_SAHSECURITY_SECURITY_ACTIVATED_1", 1)
    fake.set(3, "PID_SAHSECURITY_WIND_ACTIVATED_1", 1)
    fake.state(3, 3, 0x01)
    fake.state(3, 6, 0x10)
    fake.state(1, 2, 3)
    state = await found.read(bus, "status", 0)
    rows = state.rows["outputs"]
    assert rows[:3] == [
        Row(
            "0",
            "A/B",
            {
                "application": sahs.SHUTTER_OUTPUT,
                "height": 50,
                "slat": 100,
                "moving": True,
                "priority": sahs.WARNING,
            },
        ),
        Row(
            "2",
            "C",
            {
                "application": sahs.SWITCH_OUTPUT,
                "switching": ON,
                "priority": sahs.ACTIVE,
            },
        ),
        Row("3", "D", {"application": sahs.DEACTIVATED}),
    ]
    assert len(rows) == 7
    assert state.values == {"central": {"load_shedding": 3}}
    assert [(r.key, r.cells) for r in state.rows["alarms"]] == [
        ("safety_1", {"status": sahs.ACTIVE}),
        ("wind_1", {"status": sahs.WARNING}),
    ]


async def test_device_status_details() -> None:
    found, fake, bus = _actuator(_H8, {30: _SHUTTER.id, 32: _SWITCH.id})
    fake.state(32, 1, 0x10)
    fake.state(32, 7, 1)
    fake.state(32, 8, 0x30)
    fake.state(32, 12, 1 << 17 | 1 << 9, 4)
    fake.set(30, _SH + "OPERATION_MODE", 1)
    fake.state(30, 2, 0x18)
    fake.state(30, 5, 0x16)
    fake.state(30, 3, 1020, 2)
    fake.state(30, 44, 0x02)
    fake.state(3, 1, 0x05)
    fake.state(3, 9, 0x01)
    state = await found.read(bus, "details", 0)
    shutter, switch = state.rows["outputs"][:2]
    assert switch.cells == {
        "application": sahs.SWITCH_OUTPUT,
        "switching": OFF,
        "manual": True,
        "time_function_blocked": True,
        "load_shedding": 3,
        "blocked": sahs.WARNING,
        "forced": sahs.ACTIVE,
        "safety_1": sahs.INACTIVE,
        "safety_2": sahs.INACTIVE,
        "safety_3": sahs.INACTIVE,
    }
    assert shutter.cells == {
        "application": sahs.SHUTTER_OUTPUT,
        "height": 100,
        "slat": None,
        "manual": True,
        "forced": sahs.INACTIVE,
        "blocked": sahs.ACTIVE,
        "automatic": True,
        "automatic_blocked": True,
        "sun": True,
        "direct_blocked": True,
    }
    device = state.values["device"]
    assert (device["safety_1"], device["safety_2"], device["safety_3"]) == (
        sahs.ACTIVE,
        sahs.INACTIVE,
        sahs.ACTIVE,
    )
    assert device["rain"] == sahs.ACTIVE
    assert device["frost"] == sahs.INACTIVE
    assert device["load_shedding"] == 0


def _staircase(fake: FakeEpos, channel: int) -> None:
    _settings(
        fake,
        channel,
        _SW,
        {
            "OUTPUT_BEHAVIOUR": 1,
            "TIME_FUNCTION": 1,
            "LOGIC_IF_ACTIV": 2,
            "SECURITY_ACTIVE": 1,
            "SCENES_ACTIVATED": 1,
            "LOAD_SHEDDING": 1,
            "CHANGE_VIA_IBUS": 1,
            "USE_TEMPLATE_1": 1,
            "CHANGE_STAIRCASE_TIME_IBUS": 1,
            "ASSIGN_SCENE_NO_1": 5,
            "SCENE_DELAY_1": 10,
        },
    )
    _settings(
        fake,
        27,
        _SW + "TEMPLATE_",
        {"ENABLE_FORCED_OPERATION": 3, "ACTION_BLOCKING": 1},
    )


async def test_switch_output() -> None:
    found, fake, bus = _actuator(_S2, {28: _SWITCH.id})
    _staircase(fake, 28)
    fake.set(2, "PID_SAHSECURITY_SECURITY_ACTIVATED_2", 1)
    for index, value, size in (
        (1, 0x30, 1),
        (2, 0x20, 1),
        (3, 1, 1),
        (4, 120, 2),
        (5, 0x01, 2),
        (7, 1, 1),
        (8, 0x50, 1),
        (12, 1 << 17 | 1 << 9 | 1 << 11, 4),
    ):
        fake.state(28, index, value, size)
    fake.state(1, 2, 4)
    state = await found.read(bus, "switch", 0)
    assert state.values["status"] == {
        "switching": ON,
        "contact": sahs.CONTACTS[1],
        "logic": 2,
        "manual": True,
        "time_function": sahs.TIME_FUNCTIONS[1],
        "time_function_blocked": True,
        "staircase_running": True,
        "staircase_permanently_on": True,
        "staircase_time": 120,
        "load_shedding": 5,
        "central_load_shedding": 4,
    }
    assert state.values["priorities"] == {
        "blocked": sahs.WARNING,
        "forced": sahs.ACTIVE,
        "safety_2": sahs.WARNING,
    }
    scenes = state.rows["scenes"]
    assert len(scenes) == 16
    assert scenes[0] == Row("1", 1, {"number": 5, "value": ON, "delay": 10})
    assert scenes[1].cells == {"number": None, "value": None, "delay": 0}


async def test_switch_page_without_time_function_or_scenes() -> None:
    found, fake, bus = _actuator(_S2, {28: _SWITCH.id})
    fake.set(28, _SW + "TIME_FUNCTION", 3)
    fake.state(28, 2, 0x01)
    state = await found.read(bus, "switch", 0)
    assert state.values["status"]["contact"] == sahs.CONTACTS[0]
    assert state.values["status"]["flashing"] is True
    assert "staircase_time" not in state.values["status"]
    assert state.values["priorities"] == {}
    assert state.rows["scenes"] == []
    assert await found.read(bus, "switch", 1) == PageState(notes=[sahs.NOT_SWITCH])


async def test_switch_actions() -> None:
    """Staircase time and load shedding stage are written although the group object
    settings disable their inputs."""
    found, fake, bus = _actuator(_S2, {28: _SWITCH.id})
    _staircase(fake, 28)
    for action, args in (
        ("switch_on", {}),
        ("block", {}),
        ("forced_on", {}),
        ("forced_release", {}),
        ("staircase_permanently_on", {}),
        ("set_staircase_time", {"seconds": 300}),
        ("set_load_shedding_stage", {"stage": 7}),
        ("store_scene", {"scene": 3}),
        ("recall_scene", {"scene": 3}),
    ):
        await found.run(bus, "switch", action, 0, args)
    assert [(h.removeprefix("AL_SAHSWITCH_CHANNEL_"), v) for _, h, v in fake.sent] == [
        ("SWITCHING", 1),
        ("BLOCKING", 1),
        ("FORCE_OPERATION_1", 3),
        ("FORCE_OPERATION_1", 0),
        ("STAIRCASE_ON", 1),
        ("STAIRCASE_DURATION", 300),
        ("LOAD_SHEDDING_STAGE", 7),
        ("SCENE_8_BIT", 130),
        ("SCENE_8_BIT", 2),
    ]
    assert fake.sends[5] == bytes((0, 134, 6, 0, 28, 9, 2, 0x01, 0x2C))
    for action in (
        "activate_forced",
        "block_time_function",
        "block_staircase",
        "start_flashing",
    ):
        with pytest.raises(IbusError, match=DISABLED):
            await found.run(bus, "switch", action, 0, {})
    with pytest.raises(ValueError):
        await found.run(bus, "switch", "set_staircase_time", 0, {"seconds": 0})
    assert len(fake.sent) == 9


async def test_priorities_active_via_the_bus() -> None:
    found, fake, bus = _actuator(_S2, {28: _SWITCH.id})
    _staircase(fake, 28)
    fake.set(28, _SW + "SECURITY_ACTIVE", 0)
    for action in ("block", "forced_on"):
        with pytest.raises(IbusError, match=DISABLED):
            await found.run(bus, "switch", action, 0, {})
    fake.set(28, _SW + "SECURITY_ACTIVE", 1)
    fake.state(28, 12, 1 << 14 | 1 << 12, 4)
    with pytest.raises(IbusError, match="active via the bus"):
        await found.run(bus, "switch", "block", 0, {})
    await found.run(bus, "switch", "forced_on", 0, {})
    fake.state(28, 12, 1 << 17 | 1 << 9, 4)
    with pytest.raises(IbusError, match="active via the bus"):
        await found.run(bus, "switch", "forced_on", 0, {})
    await found.run(bus, "switch", "block", 0, {})
    assert [(h.removeprefix("AL_SAHSWITCH_CHANNEL_"), v) for _, h, v in fake.sent] == [
        ("FORCE_OPERATION_1", 3),
        ("BLOCKING", 1),
    ]
    state = await found.read(bus, "switch", 0)
    assert state.values["priorities"]["forced"] == sahs.ACTIVE


@pytest.mark.parametrize(("mode", "activate", "deactivate"), [(1, 0, 1), (2, 1, 0)])
async def test_one_bit_forced_operation(
    mode: int, activate: int, deactivate: int
) -> None:
    found, fake, bus = _actuator(_S2, {28: _SWITCH.id})
    fake.set(28, _SW + "ENABLE_FORCED_OPERATION", mode)
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "switch", "activate_forced", 0, {})
    fake.set(28, _SW + "SECURITY_ACTIVE", 1)
    await found.run(bus, "switch", "activate_forced", 0, {})
    await found.run(bus, "switch", "deactivate_forced", 0, {})
    handle = "AL_SAHSWITCH_CHANNEL_FORCE_OPERATION"
    assert fake.sent == [(28, handle, activate), (28, handle, deactivate)]
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "switch", "forced_on", 0, {})


@pytest.mark.parametrize(("blinking", "start"), [(1, 1), (2, 0)])
async def test_flashing(blinking: int, start: int) -> None:
    found, fake, bus = _actuator(_S2, {28: _SWITCH.id})
    fake.set(28, _SW + "TIME_FUNCTION", 3)
    fake.set(28, _SW + "BLINKING_ACTIV", blinking)
    await found.run(bus, "switch", "start_flashing", 0, {})
    await found.run(bus, "switch", "stop_flashing", 0, {})
    handle = "AL_SAHSWITCH_CHANNEL_BLINKING"
    assert fake.sent == [(28, handle, start), (28, handle, 1 - start)]


def _shutter(fake: FakeEpos) -> None:
    _settings(
        fake,
        30,
        _SH,
        {
            "SUN_PROTECTION_ACTIVE": 1,
            "WEATHER_ALARM_ACTIVE": 1,
            "SCENES_ACTIVATED": 1,
            "USE_TEMPLATE_3": 1,
            "ASSIGN_SCENE_NO_1": 8,
            "SCENE_DELAY_1": 3,
            "ENABLE_OBJECTS_POSS": 1,
            "POS_SUN_1": 7,
        },
    )
    _settings(
        fake,
        29,
        _SH + "TEMPLATE_",
        {"ENABLE_FORCED_OP": 3, "POS_BLOCKING": 1, "ENABLE_WIND_1": 1},
    )
    for key in ("WIND_ACTIVATED_1", "WIND_ACTIVATED_2", "RAIN_ACTIVATED"):
        fake.set(3, "PID_SAHSECURITY_" + key, 1)


async def test_shutter_output() -> None:
    found, fake, bus = _actuator(_H8, {30: _SHUTTER.id})
    _shutter(fake)
    for index, value, size in (
        (1, 0x23, 1),
        (2, 0x18, 1),
        (3, 1020, 2),
        (4, 0, 2),
        (5, 0x16, 1),
        (6, 128, 1),
        (7, 255, 1),
        (12, 255, 1),
        (44, 0x04, 1),
        (45, 0x02, 1),
    ):
        fake.state(30, index, value, size)
    fake.state(3, 6, 0x01)
    fake.state(3, 9, 0x10)
    state = await found.read(bus, "shutter", 0)
    assert state.values["status"] == {
        "mode": sahs.OPERATING_MODES[0],
        "moving": False,
        "manual": True,
        "height": 100,
        "slat": 0,
        "upper_end": False,
        "lower_end": True,
        "position_valid": True,
        "slat_valid": True,
        "limited": True,
        "logic": None,
    }
    assert state.values["sun"] == {
        "automatic": True,
        "automatic_blocked": True,
        "direct_blocked": True,
        "sun": True,
        "sun_height": 50,
        "sun_slat": 100,
    }
    assert state.values["priorities"] == {
        "forced": sahs.ACTIVE,
        "blocked": sahs.WARNING,
    }
    # Wind alarm 2 is activated but not enabled for this output.
    assert [(r.key, r.cells) for r in state.rows["weather"]] == [
        ("wind_1", {"status": sahs.ACTIVE}),
        ("rain", {"status": sahs.WARNING}),
    ]
    scenes = state.rows["scenes"]
    assert scenes[0].cells == {"number": 8, "delay": 3, "height": 100, "slat": 0}
    assert scenes[1].cells == {"number": None, "delay": 0}
    assert await found.read(bus, "shutter", 2) == PageState(notes=[sahs.NOT_SHUTTER])


async def test_shutter_actions() -> None:
    found, fake, bus = _actuator(_H8, {30: _SHUTTER.id})
    _shutter(fake)
    fake.state(30, 2, 0x02)
    for action, args in (
        ("move_down", {}),
        ("step_down", {}),
        ("stop", {}),
        ("move_to_slat", {"position": 50}),
        ("set_sun_height", {"position": 100}),
        ("sun_on", {}),
        ("block", {}),
        ("store_scene", {"scene": 1}),
    ):
        await found.run(bus, "shutter", action, 0, args)
    assert [(h.removeprefix("AL_SAHSHUTTER_CHANNEL_"), v) for _, h, v in fake.sent] == [
        ("TRAVEL_UP_DOWN", 1),
        ("STOP_TRAVEL_1", 1),
        ("STOP_TRAVEL_1", 1),
        ("SLATPOSTION", 127),
        ("SUN_HEIGHT", 255),
        ("SUN", 1),
        ("BLOCKING", 1),
        ("SCENE_8_BIT", 128),
    ]
    fake.state(30, 44, 0x04)
    with pytest.raises(IbusError, match="active via the bus"):
        await found.run(bus, "shutter", "forced_on", 0, {})
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "shutter", "activate_forced", 0, {})
    with pytest.raises(IbusError, match=str(sahs.NOT_SHUTTER)):
        await found.run(bus, "shutter", "move_up", 2, {})
    assert len(fake.sent) == 8


async def test_shutter_without_slats_sun_or_alarms() -> None:
    found, fake, bus = _actuator(_H8, {30: _SHUTTER.id})
    fake.set(30, _SH + "OPERATION_MODE", 1)
    fake.set(30, _SH + "ENABLE_OBJECTS_POSS", 1)
    await found.run(bus, "shutter", "step_up", 0, {})
    await found.run(bus, "shutter", "move_to_height", 0, {"position": 50})
    assert fake.sent == [
        (30, "AL_SAHSHUTTER_CHANNEL_STOP_TRAVEL", 0),
        (30, "AL_SAHSHUTTER_CHANNEL_HEIGH", 127),
    ]
    with pytest.raises(IbusError, match="not moving"):
        await found.run(bus, "shutter", "stop", 0, {})
    for action, args in (
        ("move_to_slat", {"position": 1}),
        ("set_sun_height", {"position": 1}),
        ("activate_automatic", {}),
        ("block", {}),
        ("recall_scene", {"scene": 1}),
    ):
        with pytest.raises(IbusError, match=DISABLED):
            await found.run(bus, "shutter", action, 0, args)
    state = await found.read(bus, "shutter", 0)
    assert state.values["status"]["slat"] is None
    assert set(state.values) == {"status"}
    assert state.rows == {"weather": [], "scenes": []}


async def test_alarms() -> None:
    found, fake, bus = _actuator(_H8, {30: _SHUTTER.id, 32: _SWITCH.id})
    fake.set(3, "PID_SAHSECURITY_WIND_ACTIVATED_1", 1)
    fake.set(3, "PID_SAHSECURITY_SECURITY_ACTIVATED_2", 1)
    # The weather alarms of a shutter need its alarms and, for wind, its enable.
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "shutter", "activate_alarm", 0, {}, row="wind_1")
    fake.set(30, _SH + "WEATHER_ALARM_ACTIVE", 1)
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "shutter", "activate_alarm", 0, {}, row="wind_1")
    fake.set(30, _SH + "ENABLE_WIND_1", 1)
    with pytest.raises(IbusError, match=str(sahs.NOT_SHUTTER)):
        await found.run(bus, "shutter", "activate_alarm", 2, {}, row="wind_1")
    requests = len(fake.requests)
    with pytest.raises(ValueError, match="Unknown alarm"):
        await found.run(bus, "shutter", "activate_alarm", 0, {}, row="safety_2")
    assert len(fake.requests) == requests
    assert fake.sent == []
    await found.run(bus, "shutter", "activate_alarm", 0, {}, row="wind_1")
    await found.run(bus, "status", "deactivate_alarm", 0, {}, row="safety_2")
    assert fake.sent == [
        (3, "AL_SAHSECURITY_WINDALARM_1", 1),
        (3, "AL_SAHSECURITY_SECURITY_2", 0),
    ]
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "status", "activate_alarm", 0, {}, row="rain")
    fake.state(3, 6, 0x01)
    with pytest.raises(IbusError, match="active via the bus"):
        await found.run(bus, "status", "deactivate_alarm", 0, {}, row="wind_1")
    requests = len(fake.requests)
    for row in ("wind_4", None):
        with pytest.raises(ValueError, match=r"Unknown alarm|needs a row"):
            await found.run(bus, "status", "activate_alarm", 0, {}, row=row)
    assert len(fake.requests) == requests
    switches, _, _ = _actuator(_S2, {})
    with pytest.raises(ValueError, match="Unknown alarm"):
        await switches.run(bus, "status", "activate_alarm", 0, {}, row="wind_1")


async def test_device_status_actions() -> None:
    found, fake, bus = _actuator(_H8, {30: _SHUTTER.id, 32: _SWITCH.id})
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "status", "all_on", 0, {})
    for name in ("SWITCHING", "LOADSHEDDING", "SHUTTER", "SCENES"):
        prefix = "" if name in ("LOADSHEDDING", "SCENES") else "CENTRAL_"
        fake.set(1, f"PID_SAHDEVICE_{prefix}{name}_ACTIVATED", 1)
    for action, args, row in (
        ("switch_off", {}, "2"),
        ("move_down", {}, "0"),
        ("all_on", {}, None),
        ("all_up", {}, None),
        ("stop_all", {}, None),
        ("set_load_shedding", {"stage": 0}, None),
        ("move_all_height", {"position": 100}, None),
        ("move_all_slat", {"position": 0}, None),
        ("store_scene", {"scene": 1}, None),
    ):
        await found.run(bus, "status", action, 0, args, row=row)
    assert fake.sent == [
        (32, "AL_SAHSWITCH_CHANNEL_SWITCHING", 0),
        (30, "AL_SAHSHUTTER_CHANNEL_TRAVEL_UP_DOWN", 1),
        (1, "AL_SAHDEVICE_COMMON_SWITCHING", 1),
        (1, "AL_SAHDEVICE_COMMON_TRAVEL_UP_DOWN", 0),
        (1, "AL_SAHDEVICE_COMMON_TRAVEL_STOP", 1),
        (1, "AL_SAHDEVICE_LOAD_SHEDDING_STAGE", 0),
        (1, "AL_SAHDEVICE_COMMON_HEIGHT", 255),
        (1, "AL_SAHDEVICE_COMMON_SLATPOSITION", 0),
        (1, "AL_SAHDEVICE_COMMON_SCENE_8_BIT", 128),
    ]
    with pytest.raises(IbusError, match=str(sahs.NOT_SWITCH)):
        await found.run(bus, "status", "switch_on", 0, {}, row="0")
    with pytest.raises(IbusError, match=str(sahs.NOT_SHUTTER)):
        await found.run(bus, "status", "move_up", 0, {}, row="2")
    requests = len(fake.requests)
    for row in ("8", "00", None):
        with pytest.raises(ValueError, match=r"Unknown output|needs a row"):
            await found.run(bus, "status", "switch_on", 0, {}, row=row)
    with pytest.raises(ValueError):
        await found.run(bus, "status", "set_load_shedding", 0, {"stage": 16})
    assert len(fake.requests) == requests
    await found.run(bus, "status", "revoke", 0, {})
    assert fake.requests[requests:] == [(208, bytes((0, 18, 3, 0, 0, 2)))]
    fake.session = 1
    with pytest.raises(IbusError, match="no write access"):
        await found.run(bus, "status", "all_off", 0, {})
    assert len(fake.sent) == 9


def _date(day: int, month: int, year: int, hour: int, minute: int, second: int) -> int:
    return (
        (year - 2020) << 26
        | month << 22
        | day << 17
        | second << 11
        | minute << 5
        | hour
    )


async def test_energy_function() -> None:
    found, fake, bus = _actuator(_P2, {33: _SWITCH.id, 34: _ENERGY.id})
    _settings(
        fake,
        34,
        _EM,
        {
            "ENERGY_CONSUMPTION": 1,
            "MONITOR_LOAD_STATUS": 0,
            "CONTACT_SUPERVISON": 1,
            "INTERMEDIATE_METERS": 1,
            "USE_TEMPLATE_3": 1,
        },
    )
    _settings(
        fake,
        32,
        _EM + "TEMPLATE_",
        {"MONITOR_LOAD_STATUS": 1, "MONITORING_OPTION": 1, "MEASUREMENT_UNIT_1": 1},
    )
    since = _date(20, 12, 2026, 14, 30, 5)
    for index, value, size in (
        (2, 1000, 2),
        (3, 5 << 11 | 1000, 2),
        (9, 1, 1),
        (10, 2 << 11 | 300, 2),
        (11, 90, 2),
        (12, since, 4),
        (16, 1, 2),
        (17, 0xFFFF, 2),
        (19, 0, 1),
        (20, 1500, 4),
        (21, 230000, 4),
        (22, 1234, 4),
        (23, 100000, 4),
        (27, 950, 4),
        (28, 230500, 4),
        (29, 5000000, 4),
        (30, since, 4),
        (31, 1, 1),
        (32, 0x08, 1),
        (33, 2500, 4),
    ):
        fake.state(34, index, value, size)
    state = await found.read(bus, "energy", 0)
    assert state.values["meter"] == {
        "current": 1500,
        "power": 230.0,
        "today": 1.234,
        "total": 5000.0,
        "since": "20.12.2026 / 14:30:05",
        "power_factor": 0.95,
        "voltage": 230,
        "contact_open": True,
        "contact_closed": False,
        "intermediate": 2.5,
    }
    assert [r.cells["energy"] for r in state.rows["history"]] == [
        0.32,
        0.01,
        0,
        0,
        0,
        0,
        0,
    ]
    assert [r.cells for r in state.rows["periods"]] == [
        {
            "energy": compressed_energy(2 << 11 | 300),
            "duration": 90,
            "start": "20.12.2026 / 14:30:05",
        },
        {"energy": compressed_energy(1), "duration": sahs.LONG_PERIOD, "start": None},
    ]
    thresholds = state.rows["thresholds"]
    assert [(r.key, r.label, r.cells) for r in thresholds[:2]] == [
        ("1", sahs.THRESHOLD_NAMES[0], {"value": 100.0, "unit": "W"}),
        ("2", sahs.THRESHOLD_NAMES[1], {"value": 0.0, "unit": "W"}),
    ]
    assert await found.read(bus, "energy", 1) == PageState(notes=[sahs.NO_ENERGY])


async def test_energy_without_options() -> None:
    found, fake, bus = _actuator(_P2, {33: _SWITCH.id, 34: _ENERGY.id})
    _settings(fake, 34, _EM, {"MONITOR_LOAD_STATUS": 1, "INTERMEDIATE_METERS": 1})
    state = await found.read(bus, "energy", 0)
    assert set(state.values["meter"]) == {"current", "power", "power_factor", "voltage"}
    assert state.rows == {"periods": [], "thresholds": [], "history": []}
    fake.set(34, _EM + "ENERGY_CONSUMPTION", 1)
    fake.state(34, 9, 7)
    state = await found.read(bus, "energy", 0)
    assert set(state.values["meter"]) == {
        "current",
        "power",
        "today",
        "total",
        "since",
        "power_factor",
        "voltage",
        "intermediate",
    }
    assert state.values["meter"]["since"] is None
    assert state.rows == {"periods": [], "thresholds": [], "history": []}


@pytest.mark.parametrize(
    ("option", "rows"),
    [(0, []), (1, ["1", "2", "3", "4"]), (2, ["1"]), (3, ["2", "3"]), (4, ["4"])],
)
async def test_the_monitoring_option_picks_the_thresholds(
    option: int, rows: list[str]
) -> None:
    found, fake, bus = _actuator(_P2, {33: _SWITCH.id, 34: _ENERGY.id})
    _settings(
        fake,
        34,
        _EM,
        {"MONITOR_LOAD_STATUS": 1, "MONITORING_OPTION": option, "CHANGE_VIA_IBUS": 1},
    )
    state = await found.read(bus, "energy", 0)
    assert [r.key for r in state.rows["thresholds"]] == rows
    if len(rows) == 4:
        return
    unused = next(str(n) for n in range(1, 5) if str(n) not in rows)
    requests = len(fake.requests)
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(
            bus, "energy", "set_thresholds", 0, {}, edits={unused: {"value": 100}}
        )
    assert fake.sent == []
    assert (208, bytes((0, 18, 3, 0, 0, 0))) in fake.requests[requests:]


async def test_energy_actions() -> None:
    found, fake, bus = _actuator(_P2, {33: _SWITCH.id, 34: _ENERGY.id})
    _settings(
        fake,
        34,
        _EM,
        {
            "ENERGY_CONSUMPTION": 1,
            "MONITOR_LOAD_STATUS": 1,
            "MONITORING_OPTION": 1,
            "CHANGE_VIA_IBUS_1": 1,
            "MEASUREMENT_UNIT_1": 1,
            "INTERMEDIATE_METERS": 1,
            "CONTACT_SUPERVISON": 1,
            "RESET_VIA_GO": 1,
            "ENABLE_RESET": 1,
        },
    )
    results = [
        await found.run(bus, "energy", action, 0, args)
        for action, args in (
            ("switch_on", {}),
            ("start_intermediate_meter", {}),
            ("reset_total_meter", {}),
            ("set_voltage", {"voltage": 230}),
            ("set_power_factor", {"power_factor": 0.5}),
            ("acknowledge_contact", {}),
            ("stop_intermediate_meter", {}),
        )
    ]
    edits = {"1": {"value": 100}, "4": {"value": 10}}
    await found.run(bus, "energy", "set_thresholds", 0, {}, edits=edits)
    assert [
        (c, h.removeprefix("AL_ENERGY_MEASUREMENT_"), v) for c, h, v in fake.sent
    ] == [
        (33, "AL_SAHSWITCH_CHANNEL_SWITCHING", 1),
        (34, "START_STOP_INTERMEDIATE_METER", 1),
        (34, "RESET_TOTAL_ENERGY_CONSUMPTION", 1),
        (34, "VOLTAGE_VALUE", float32(230)),
        (34, "POWER_FACTOR", float32(0.5)),
        (34, "CONTACT_STATUS_SUPERVISION_ACKNOWLEDGE", 1),
        (34, "START_STOP_INTERMEDIATE_METER", 0),
        (34, "MAXIMUM_THRESHOLD_1", float32(100)),
        (34, "STAND_BY_THRESHOLD_1", float32(10)),
    ]
    assert fake.sends[3][5:7] == bytes((1, 4))
    refreshed = [n for n, r in enumerate(results) if r is not None]
    assert refreshed == [2, 6]
    for n in refreshed:
        state = results[n]
        assert state is not None
        assert "total" in state.values["meter"]
    requests = len(fake.requests)
    for wrong in (
        {"1": {"value": 100}, "2": {"value": "much"}},
        {"5": {"value": 100}},
        {"01": {"value": 100}},
        {"1": {"value": 100, "unit": 1}},
        {},
    ):
        with pytest.raises(ValueError):
            await found.run(bus, "energy", "set_thresholds", 0, {}, edits=wrong)
    assert len(fake.requests) == requests
    with pytest.raises(ValueError, match="between 10 and 4600"):
        await found.run(
            bus, "energy", "set_thresholds", 0, {}, edits={"2": {"value": 4601}}
        )
    with pytest.raises(ValueError):
        await found.run(bus, "energy", "set_voltage", 0, {"voltage": 300})
    assert len(fake.sent) == 9


async def test_only_reset_and_acknowledge_follow_their_inputs() -> None:
    """Voltage, power factor, intermediate meter and thresholds are written whatever the
    group object settings say; reset and acknowledgement only while their inputs are
    enabled."""
    found, fake, bus = _actuator(_P2, {33: _SWITCH.id, 34: _ENERGY.id})
    _settings(
        fake,
        34,
        _EM,
        {
            "ENERGY_CONSUMPTION": 1,
            "MONITOR_LOAD_STATUS": 1,
            "MONITORING_OPTION": 2,
            "CHANGE_VIA_IBUS": 1,
            "INTERMEDIATE_METERS": 1,
            "CONTACT_SUPERVISON": 1,
        },
    )
    for action, args in (
        ("set_voltage", {"voltage": 230}),
        ("set_power_factor", {"power_factor": 0.5}),
        ("start_intermediate_meter", {}),
    ):
        await found.run(bus, "energy", action, 0, args)
    edits = {"1": {"value": 100}}
    await found.run(bus, "energy", "set_thresholds", 0, {}, edits=edits)
    assert len(fake.sent) == 4
    for action in ("reset_total_meter", "acknowledge_contact"):
        with pytest.raises(IbusError, match=DISABLED):
            await found.run(bus, "energy", action, 0, {})
    assert len(fake.sent) == 4


async def test_the_energy_templates() -> None:
    found, fake, bus = _actuator(_P2, {33: _SWITCH.id, 34: _ENERGY.id})
    _settings(
        fake,
        34,
        _EM,
        {
            "INTERMEDIATE_METERS": 1,
            "CONTACT_SUPERVISON": 1,
            "ENABLE_RESET": 1,
            "USE_TEMPLATE_2": 1,
            "USE_TEMPLATE_4": 1,
        },
    )
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "energy", "start_intermediate_meter", 0, {})
    fake.set(34, _EM + "ENERGY_CONSUMPTION", 1)
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "energy", "start_intermediate_meter", 0, {})
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "energy", "acknowledge_contact", 0, {})
    state = await found.read(bus, "energy", 0)
    assert "intermediate" not in state.values["meter"]
    assert "contact_open" not in state.values["meter"]
    _settings(
        fake,
        32,
        _EM + "TEMPLATE_",
        {"INTERMEDIATE_METERS": 1, "CONTACT_SUPERVISON": 1, "ENABLE_RESET": 1},
    )
    await found.run(bus, "energy", "start_intermediate_meter", 0, {})
    await found.run(bus, "energy", "acknowledge_contact", 0, {})
    state = await found.read(bus, "energy", 0)
    assert {"intermediate", "contact_open"} <= set(state.values["meter"])
    assert [h for _, h, _ in fake.sent] == [
        "AL_ENERGY_MEASUREMENT_START_STOP_INTERMEDIATE_METER",
        "AL_ENERGY_MEASUREMENT_CONTACT_STATUS_SUPERVISION_ACKNOWLEDGE",
    ]


async def test_energy_thresholds_in_milliampere_and_refusals() -> None:
    found, fake, bus = _actuator(_P2, {33: _SWITCH.id, 34: _ENERGY.id})
    edits = {"2": {"value": 5000}}
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "energy", "set_thresholds", 0, {}, edits=edits)
    for action in ("start_intermediate_meter", "acknowledge_contact"):
        with pytest.raises(IbusError, match=DISABLED):
            await found.run(bus, "energy", action, 0, {})
    _settings(
        fake,
        34,
        _EM,
        {"MONITOR_LOAD_STATUS": 1, "MONITORING_OPTION": 3, "CHANGE_VIA_IBUS_1": 1},
    )
    await found.run(bus, "energy", "set_thresholds", 0, {}, edits=edits)
    assert fake.sent == [(34, "AL_ENERGY_MEASUREMENT_OVERLOAD_THRESHOLD", float32(5.0))]
    with pytest.raises(ValueError, match="between 20 and 20000"):
        await found.run(
            bus, "energy", "set_thresholds", 0, {}, edits={"3": {"value": 10}}
        )
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(
            bus, "energy", "set_thresholds", 0, {}, edits={"1": {"value": 100}}
        )
    assert len(fake.sent) == 1
    with pytest.raises(IbusError, match=str(sahs.NO_ENERGY)):
        await found.run(bus, "energy", "reset_total_meter", 1, {})


async def test_energy_groups() -> None:
    found, fake, bus = _actuator(
        _P2, {3: _GROUP.id, 33: _SWITCH.id, 34: _ENERGY.id, 36: _ENERGY.id}
    )
    fake.set(34, _EM + "GROUP_ASSIGN_1", 1)
    fake.set(36, _EM + "GROUP_ASSIGN_2", 1)
    _settings(
        fake,
        3,
        _GM,
        {
            "ENABLE_ENERGY_CONSUMPTION": 1,
            "MONITOR_LOAD_STATUS": 1,
            "MONITORING_OPTION": 3,
            "CHANGE_VIA_IBUS": 1,
        },
    )
    for index, value, size in (
        (9, 0, 1),
        (2, 1000, 2),
        (10, 300, 4),
        (11, 69000, 4),
        (12, 500, 4),
        (13, 7000, 4),
        (18, 16000, 4),
    ):
        fake.state(3, index, value, size)
    state = await found.read(bus, "groups", 0, item=1)
    assert state.values["group"] == {
        "outputs": "A",
        "current": 300,
        "power": 69.0,
        "today": 0.5,
        "total": 7.0,
        "since": None,
    }
    assert state.rows["history"][0].cells == {"energy": 0.01}
    assert [(r.key, r.cells) for r in state.rows["thresholds"]] == [
        ("2", {"value": 0, "unit": "mA"}),
        ("3", {"value": 16000, "unit": "mA"}),
    ]
    assert await found.read(bus, "groups", 0, item=2) == PageState(
        notes=[sahs.NO_GROUP]
    )
    with pytest.raises(ValueError):
        await found.read(bus, "groups", 0, item=5)
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "groups", "reset_total_meter", 0, {}, item=1)
    fake.set(3, _GM + "RESET_VIA_GO", 1)
    reset = await found.run(bus, "groups", "reset_total_meter", 0, {}, item=1)
    assert reset is not None
    assert reset.values["group"]["total"] == 7.0
    edits = {"3": {"value": 240000}}
    await found.run(bus, "groups", "set_thresholds", 0, {}, edits=edits, item=1)
    assert fake.sent == [
        (3, "AL_GROUP_MONITORING_RESET_TOTAL_ENERGY_CONSUMPTION", 1),
        (3, "AL_GROUP_MONITORING_IN_OPERATION_THRESHOLD", float32(240.0)),
    ]
    with pytest.raises(IbusError, match=str(sahs.NO_GROUP)):
        await found.run(bus, "groups", "reset_total_meter", 0, {}, item=2)
    with pytest.raises(ValueError):
        await found.run(bus, "groups", "set_thresholds", 0, {}, edits={}, item=1)


async def test_energy_overview() -> None:
    found, fake, bus = _actuator(_P2, {3: _GROUP.id, 5: _GROUP.id, 34: _ENERGY.id})
    fake.state(34, 29, 5000000, 4)
    fake.state(34, 21, 230000, 4)
    fake.state(3, 13, 7000, 4)
    fake.state(5, 11, 69000, 4)
    state = await found.read(bus, "energy_overview", 0)
    assert state.rows == {
        "outputs": [Row("0", "A", {"total": 5000.0, "power": 230.0})],
        "groups": [
            Row("1", 1, {"total": 7.0, "power": 0.0}),
            Row("3", 3, {"total": 0.0, "power": 69.0}),
        ],
    }


async def test_the_outputs_of_an_energy_actuator_take_two_channels() -> None:
    found, fake, bus = _actuator(_P2, {33: _SWITCH.id, 35: _SWITCH.id})
    fake.state(35, 3, 1)
    state = await found.read(bus, "status", 0)
    assert [r.cells.get("switching") for r in state.rows["outputs"]] == [OFF, ON]
    await found.run(bus, "switch", "switch_on", 1, {})
    assert fake.sent == [(35, "AL_SAHSWITCH_CHANNEL_SWITCHING", 1)]


async def test_logic_temperature_threshold() -> None:
    found, fake, bus = _actuator(_S2, {})
    fake.set(3, "PID_SAHLOGIC_FUNCTION_LOGIC", 5)
    fake.set(3, "PID_SAHLOGIC_THRESHOLD_TYPE", 4)
    fake.set(3, "PID_SAHLOGIC_CHANGE_THRESHOLD_IBUS_TOOL", 1)
    fake.state(3, 2, 2150, 4)
    fake.states[(3, 1)] = bytes.fromhex("fffffe0b")
    state = await found.read(bus, "logic", 0)
    assert len(state.rows["channels"]) == 24
    logic = state.values["logic"]
    assert (logic["upper"], logic["lower"], logic["unit"]) == (21.5, -5.0, "°C")
    await found.run(bus, "logic", "threshold_input", 0, {"value": -2.5})
    await found.run(bus, "logic", "upper_threshold", 0, {"value": 25})
    assert fake.sent == [
        (3, "AL_SAHLOGIC_THRESHOLD_3", float16(-250)),
        (3, "AL_SAHLOGIC_THRESHOLD_UPPERLIMIT_3", float16(2500)),
    ]


@pytest.mark.parametrize(
    ("alarms", "knx", "tool", "weather", "priority"),
    [
        (0, 0x04, 0x02, 0x00, sahs.INACTIVE),
        (0, 0x00, 0x00, 0x01, sahs.ACTIVE),
        (1, 0x04, 0x00, 0x00, sahs.ACTIVE),
        (1, 0x00, 0x02, 0x00, sahs.WARNING),
        (1, 0x00, 0x00, 0x10, sahs.WARNING),
        (1, 0x00, 0x00, 0x00, sahs.INACTIVE),
    ],
)
async def test_the_priority_summary_of_a_shutter(
    alarms: int, knx: int, tool: int, weather: int, priority: Label
) -> None:
    found, fake, bus = _actuator(_H8, {30: _SHUTTER.id})
    fake.set(30, _SH + "WEATHER_ALARM_ACTIVE", alarms)
    fake.state(30, 44, knx)
    fake.state(30, 45, tool)
    fake.state(3, 8, weather)
    state = await found.read(bus, "status", 0)
    assert state.rows["outputs"][0].cells["priority"] == priority


def test_periods_without_a_valid_newest_period() -> None:
    assert sahs.periods([b"\x00\x01"] * 9 + [b"\x03"]) == []


async def test_group_thresholds_need_the_parameters() -> None:
    found, fake, bus = _actuator(_P2, {3: _GROUP.id})
    fake.set(3, _GM + "MONITOR_LOAD_STATUS", 1)
    edits = {"1": {"value": 100}}
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "groups", "set_thresholds", 0, {}, edits=edits, item=1)
    assert fake.sent == []


async def test_a_group_without_energy_consumption() -> None:
    found, fake, bus = _actuator(_P2, {3: _GROUP.id})
    fake.set(3, _GM + "RESET_VIA_GO", 1)
    fake.state(3, 11, 69000, 4)
    state = await found.read(bus, "groups", 0, item=1)
    assert state.values["group"] == {"outputs": "", "current": 0, "power": 69.0}
    assert state.rows == {"history": [], "thresholds": []}
    with pytest.raises(IbusError, match=DISABLED):
        await found.run(bus, "groups", "reset_total_meter", 0, {}, item=1)
    assert fake.sent == []
