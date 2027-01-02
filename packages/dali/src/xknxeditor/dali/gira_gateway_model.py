"""Shared parameter storage for Gira gateways."""

from __future__ import annotations

import math
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from xknxeditor.dali.profiles import GIRA_TW, GiraGatewayProfile

ECG_NAME_BASE = 400
ECG_ADDRESS_BASE = 500
ECG_GROUPS_BASE = 600
EFFECT_OBJECT_DISABLED = 716
PROJECT_ID_RANDOM = 721
PROJECT_ID_DAY_MONTH = 722
PROJECT_ID_YEAR = 723
ERROR_FEEDBACK = 724
MANUAL_CONTROL = 727
SCENE_FEEDBACK = 735
RECOVER_GROUPS = 737
MANUAL_CONTROL_LOCK = 739
MANUAL_CONTROL_STATUS = 740
SCENE_OBJECT_DISABLED = 741
COMMISSIONING_COMPLETE = 742
HIDE_ASSIGNED = 746
COMPATIBILITY_MODE = 747
PARTIAL_COMMISSIONING = 65224
PROJECT_METADATA = frozenset(
    (COMMISSIONING_COMPLETE, HIDE_ASSIGNED, COMPATIBILITY_MODE, PARTIAL_COMMISSIONING)
)
EFFECT_COUNT_BASE = 12700
EFFECT_REPEAT_BASE = 13700
EFFECT_TRIGGER_BASE = 11700
EFFECT_NUMBER_BASE = 10700
EFFECT_ENABLED_BASE = 14700
EFFECT_NAME_BASE = 15700
EFFECT_GROUPS_BASE = 16700
EFFECT_SINGLES_LOW_BASE = 17700
EFFECT_SINGLES_HIGH_BASE = 18700
EFFECT_SCENES_BASE = 19700
EFFECT_INDEX_BASE = 20700
EFFECT_BEHAVIOUR_BASE = 21700
EFFECT_MINUTES_BASE = 22700
EFFECT_SECONDS_BASE = 23700
EFFECT_TENTHS_BASE = 24700
EFFECT_BRIGHTNESS_BASE = 25700
ECG_FOUND_TYPE_BASE = 26700
ECG_ASSIGNED_BASE = 27700
ECG_STORED_TYPE_BASE = 28700
ECG_LOCATION_BASE = 710000
RECOVER_SINGLES_LOW = 65000
RECOVER_SINGLES_HIGH = 65001
COLLECTIVE_FEEDBACK = 65006
COLLECTIVE_FEEDBACK_MODE = 65007
ADDRESSING_MODE = 65014
DOWNLOAD_REVISION = 65015
GLOBAL_FEEDBACK = 65017
GLOBAL_FEEDBACK_MODE = 65018
GLOBAL_FEEDBACK_DELAY = 65019
GLOBAL_FEEDBACK_CYCLIC = 65020
GLOBAL_FEEDBACK_UPDATE = 65021
STANDBY_OFF_DELAY = 65022
STANDBY_ON_DELAY = 65023
EMERGENCY_ENABLED = 65024
EMERGENCY_INDIVIDUAL = 65026
EMERGENCY_SCOPE = 65027
EMERGENCY_DETECT_INTERNAL = 65028
EMERGENCY_DETECT_EXTERNAL = 65029
EMERGENCY_FAILED_DEVICES = 65030
EMERGENCY_DETECTION = 65031
EMERGENCY_SUPPLY_FEEDBACK = 65032
EMERGENCY_EXTERNAL_REACTION = 65033
EMERGENCY_OVERALL_FEEDBACK = 65034
EMERGENCY_STATUS_FEEDBACK = 772
EMERGENCY_SCENE_INTEGRATION = 65057
EMERGENCY_DEVICE_TYPE_ENABLED = 65048
ERROR_FEEDBACK_MODE = 65043
ERROR_FEEDBACK_CYCLIC = 65046
CHECK_DEVICE_TYPES = 65047
ERROR_OBJECT = 65049
GROUP_FEEDBACK_BASE = 65051
SINGLE_FEEDBACK_BASE = 65053
TW_CHECK_DEVICE_TYPES = 65212
TW_ENABLED = 65221
EFFECT_IMAGE_ENABLED = 65225
EFFECT_COLOUR_IMAGE_ENABLED = 65226
CHANNEL_COLOUR_ENABLED_BASE = 65300
GROUP_COLOUR_BASE = 100000
SINGLE_COLOUR_BASE = 200000
SCENE_GROUP_COLOUR_BASE = 300000
SCENE_SINGLE_COLOUR_BASE = 400000
EFFECT_COLOUR_INDEX_BASE = 600000
EFFECT_SCHEDULE_BASE = 500000
EFFECT_COLOUR_DELAY_BASE = 600001
EFFECT_COLOUR_VALUES_BASE = 700000
CHANNEL_NAME = 101
CHANNEL_ENABLED = 123
CHANNEL_MIN_BRIGHTNESS = 102
CHANNEL_MAX_BRIGHTNESS = 103
CHANNEL_BUS_RETURN = 115
STAIRCASE_ENABLED = 408
STAIRCASE_RETRIGGER = 405
STAIRCASE_PREWARNING = 411
STAIRCASE_END = 426
STAIRCASE_INFINITE = 427
STAIRCASE_EXTRA = 428
CHANNEL_BRIGHTNESS_VALUES = (*range(104, 111), 230, 335, 420)
COLOUR_MAXIMUM = 1
COLOUR_MINIMUM = 2
COLOUR_SWITCH_ON = 3
COLOUR_EMERGENCY = 4
COLOUR_AFTER_DOWNLOAD = 32
COLOUR_BUS_FAILURE = 34
COLOUR_BUS_RETURN = 36
SINGLE_EMERGENCY_OBJECT = 274
CHANNEL_EMERGENCY_INCLUDED = 234
CHANNEL_EMERGENCY_SEPARATE_LEVEL = 235
ECG_DEVICE_TYPE = 597
ECG_SHORT_ADDRESS = 598
SCENE_NAME = 601
SCENE_ENABLED = 602
SCENE_NUMBER = 20600
RETAIN_COLOUR = 900
COMMON_PAGE = 700
MANUAL_PAGE = 701
COMMISSIONING_PAGE = 705
GROUP_SETTINGS = tuple(range(760, 765))
EFFECT_START_DATE = 65222
EFFECT_START_TIME = 65223
EFFECT_SCHEDULE_MODE = 25
MESSAGE_CONFIGURATION_OUTDATED = 904
MESSAGE_DOWNLOAD_REQUIRED = 905
MESSAGE_WRONG_DEVICE = 943
MESSAGE_DELETE_ASSOCIATIONS = 933
MESSAGE_CONTINUE = 934
MESSAGE_DELETE_CHANNELS = 966
MESSAGE_DELETE_ASSIGNMENTS = 979
MESSAGE_RESET = 935
MESSAGE_RENUMBER = 965
MESSAGE_IMPORT = (926, 927, 928)
MESSAGE_CLEAR_ASSIGNMENTS = (915, 916, 934)
MESSAGE_IMPORT_EMERGENCY = (65230, 65231, 65232)
MESSAGE_BRIGHTNESS_MINIMUM = 939
MESSAGE_BRIGHTNESS_MAXIMUM = 938
MESSAGE_BRIGHTNESS_CLAMP = 940
MESSAGE_COLOUR_MINIMUM = 65213
MESSAGE_COLOUR_MAXIMUM = 65214
MESSAGE_COLOUR_CLAMP = 65215
MESSAGE_ASSOCIATION_CONFLICT = 968
MESSAGE_REJECTED_ADDRESSES = 969
MESSAGE_GEAR_ASSIGNMENT_FAILURE = (971, 972, 973, 974)
MESSAGE_GATEWAY_ASSIGNMENT_FAILURE = (977, 978)
MESSAGE_ASSIGNMENTS_INVALID = 998
MESSAGE_REMEMBER_NAMES = 65206
MESSAGE_DELETE_ALL_NAMES = 65208
MESSAGE_DELETE_REMOVED_NAMES = 65210
REPORT_OVERVIEW_TITLE = 908
REPORT_COMPLETE_TITLE = 910

CHANNEL_PARAMETER_OFFSETS = (
    *range(100, 130),
    *range(200, 210),
    *range(230, 244),
    *range(300, 340),
    *range(400, 440),
    *range(580, 586),
)
FADE_PARAMETERS = ((301, 313), (304, 316), (307, 319), (310, 322))
COLOUR_DURATION_PARAMETERS = ((37, 6), (40, 10))
CHANNEL_COLOUR_COPY_OFFSETS = (
    1,
    2,
    26,
    3,
    14,
    15,
    16,
    19,
    29,
    21,
    20,
    27,
    37,
    38,
    39,
    40,
    41,
    42,
    10,
    6,
    17,
    18,
    22,
    30,
    24,
    23,
    13,
)

MAX_ECG = 64
MAX_GROUPS = 32
MAX_SCENES = 16
MAX_EFFECTS = 16
MAX_EFFECT_STEPS = 16
MAX_EFFECT_VALUES = 1000


def bounded(value: int, minimum: int, maximum: int, name: str) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be in {minimum}..{maximum}")
    return value


def validate_parameters(
    values: Mapping[int, str],
    changed: set[int],
    *,
    profile: GiraGatewayProfile = GIRA_TW,
) -> None:
    """Validate configuration rules shared by native pages and direct parameter edits."""
    if profile.classic:
        from .gira_classic_model import validate_parameters as validate_classic

        validate_classic(values, changed)
        return
    emergency = values.get(EMERGENCY_ENABLED) == "1" and values.get(
        EMERGENCY_INDIVIDUAL
    ) in ("1", "2")
    if not emergency and any(
        individual_emergency_type(number, values.get(number, "")) for number in changed
    ):
        raise ValueError("Enable individual battery emergency lighting first")
    for scene in range(1, MAX_SCENES + 1):
        for entry in read_scene(values, scene):
            mask, _ = scene_mask_parameter(scene, entry.channel)
            if mask in changed and not scene_channel_allowed(values, entry.channel):
                raise ValueError(
                    "Emergency channels cannot participate in scenes or effects"
                )
    effect_masks = {
        base + n
        for base in (
            EFFECT_GROUPS_BASE,
            EFFECT_SINGLES_LOW_BASE,
            EFFECT_SINGLES_HIGH_BASE,
        )
        for n in range(1, MAX_EFFECTS * MAX_EFFECT_STEPS + 1)
    }
    if changed & effect_masks:
        for effect in range(1, MAX_EFFECTS + 1):
            for step in read_effect(values, effect, profile=profile):
                if any(
                    not scene_channel_allowed(values, v.channel) for v in step.values
                ):
                    raise ValueError(
                        "Emergency channels cannot participate in scenes or effects"
                    )
    for channel in range(1, MAX_GROUPS + MAX_ECG + 1):
        brightness_limits = (
            channel_parameter(channel, CHANNEL_MIN_BRIGHTNESS),
            channel_parameter(channel, CHANNEL_MAX_BRIGHTNESS),
        )
        if changed.intersection(brightness_limits) and all(
            n in values for n in brightness_limits
        ):
            minimum, maximum = (int(values[n]) for n in brightness_limits)
            if minimum > maximum:
                raise ValueError("Minimum brightness exceeds maximum")
        limits = (
            colour_parameter(channel, COLOUR_MINIMUM),
            colour_parameter(channel, COLOUR_MAXIMUM),
        )
        if changed.intersection(limits) and all(n in values for n in limits):
            minimum, maximum = (int(values[n]) for n in limits)
            bounded(minimum, 1000, 10000, "Minimum colour temperature")
            bounded(maximum, 1000, 10000, "Maximum colour temperature")
            if minimum > maximum:
                raise ValueError("Minimum colour temperature exceeds maximum")


def change_warnings(
    before: Mapping[int, str],
    after: Mapping[int, str],
    *,
    profile: GiraGatewayProfile = GIRA_TW,
) -> tuple[tuple[int, int | None], ...]:
    """Product messages for destructive dependencies, with an optional limit parameter."""
    changed = {n for n in before.keys() & after.keys() if before[n] != after[n]}
    warnings: list[tuple[int, int | None]] = []
    if ADDRESSING_MODE in changed:
        if any(
            before.get(channel_parameter(c, CHANNEL_ENABLED)) == "1"
            and after.get(channel_parameter(c, CHANNEL_ENABLED)) != "1"
            for c in range(1, MAX_GROUPS + MAX_ECG + 1)
        ):
            warnings.append((MESSAGE_DELETE_CHANNELS, None))
        if any(
            set(old.groups) - set(new.groups)
            for old, new in zip(read_ecgs(before), read_ecgs(after), strict=True)
        ):
            warnings.append((MESSAGE_DELETE_ASSIGNMENTS, None))
    membership_changed = bool(
        changed
        & {
            ADDRESSING_MODE,
            EMERGENCY_ENABLED,
            EMERGENCY_INDIVIDUAL,
            EMERGENCY_SCOPE,
            EMERGENCY_SCENE_INTEGRATION,
        }
    ) or any(n % 1000 == ECG_DEVICE_TYPE for n in changed)
    if membership_changed and (
        any(
            {v.channel for v in read_scene(before, s)}
            - {v.channel for v in read_scene(after, s)}
            for s in range(1, MAX_SCENES + 1)
        )
        or any(
            {
                (i, v.channel)
                for i, s in enumerate(read_effect(before, e, profile=profile))
                for v in s.values
            }
            - {
                (i, v.channel)
                for i, s in enumerate(read_effect(after, e, profile=profile))
                for v in s.values
            }
            for e in range(1, MAX_EFFECTS + 1)
        )
    ):
        warnings.append((MESSAGE_ASSIGNMENTS_INVALID, None))
    for c in range(1, MAX_GROUPS + MAX_ECG + 1):
        for number, message, clamp in (
            (
                channel_parameter(c, CHANNEL_MIN_BRIGHTNESS),
                MESSAGE_BRIGHTNESS_MINIMUM,
                brightness_limit_edits,
            ),
            (
                channel_parameter(c, CHANNEL_MAX_BRIGHTNESS),
                MESSAGE_BRIGHTNESS_MAXIMUM,
                brightness_limit_edits,
            ),
            (
                colour_parameter(c, COLOUR_MINIMUM),
                MESSAGE_COLOUR_MINIMUM,
                colour_limit_edits,
            ),
            (
                colour_parameter(c, COLOUR_MAXIMUM),
                MESSAGE_COLOUR_MAXIMUM,
                colour_limit_edits,
            ),
        ):
            if number in changed and clamp(
                dict(before) | {number: after[number]}, {number}, profile=profile
            ):
                warnings.append((message, number))
    return tuple(warnings)


def individual_emergency_type(number: int, value: str) -> bool:
    """Whether the parameter selects the optional individual-battery gear type."""
    return (
        number % 1000 == ECG_DEVICE_TYPE
        and 1000 < number < RECOVER_SINGLES_LOW
        and value == "1"
    )


def channel_parameter(channel: int, offset: int) -> int:
    """Parameter number for a group (1..32) or single device (33..96)."""
    bounded(channel, 1, 96, "Channel")
    if channel <= MAX_GROUPS:
        return channel * 1000 + offset
    for lower, upper, delta in (
        (100, 129, 40),
        (200, 209, 20),
        (230, 243, 30),
        (300, 339, 50),
        (400, 422, 40),
        (423, 423, 70),
        (425, 429, 45),
        (430, 439, 50),
        (580, 585, 6),
    ):
        if lower <= offset <= upper:
            offset += delta
            break
    return (channel - MAX_GROUPS) * 1000 + offset


def colour_parameter(channel: int, offset: int) -> int:
    bounded(channel, 1, 96, "Channel")
    return (
        GROUP_COLOUR_BASE + channel * 1000 + offset
        if channel <= MAX_GROUPS
        else SINGLE_COLOUR_BASE + (channel - MAX_GROUPS) * 1000 + offset
    )


def is_emergency_channel(values: Mapping[int, str], channel: int) -> bool:
    """Whether a configured channel participates in emergency operation."""
    if (
        values.get(EMERGENCY_ENABLED) != "1"
        or values.get(channel_parameter(channel, CHANNEL_ENABLED)) != "1"
    ):
        return False
    system = int(values.get(EMERGENCY_INDIVIDUAL, "0"))
    if (
        system
        and channel > MAX_GROUPS
        and values.get((channel - MAX_GROUPS) * 1000 + ECG_DEVICE_TYPE) == "1"
    ):
        return True
    if system == 1:
        return False
    offset = (
        CHANNEL_EMERGENCY_INCLUDED
        if values.get(EMERGENCY_SCOPE) == "2"
        else CHANNEL_EMERGENCY_SEPARATE_LEVEL
    )
    return values.get(channel_parameter(channel, offset)) == "1"


def scene_channel_allowed(values: Mapping[int, str], channel: int) -> bool:
    """Whether a channel can be selected in a scene or effect."""
    return values.get(EMERGENCY_SCENE_INTEGRATION) == "1" or not is_emergency_channel(
        values, channel
    )


def reset_channel(
    values: Mapping[int, str], defaults: Mapping[int, str], channel: int
) -> dict[int, str]:
    """Clear a channel, retaining discovered gear for later assignment."""
    bounded(channel, 1, MAX_GROUPS + MAX_ECG, "Channel")
    result = {
        channel_parameter(channel, offset): defaults[source]
        for offset in CHANNEL_PARAMETER_OFFSETS
        if (source := channel_parameter(1, offset)) in defaults
        and channel_parameter(channel, offset) in values
    }
    result[channel_parameter(channel, CHANNEL_ENABLED)] = "0"
    if channel > MAX_GROUPS:
        result.update(reset_ecg(values, defaults, channel - MAX_GROUPS))
    return {n: v for n, v in result.items() if n in values}


def reset_ecg(
    values: Mapping[int, str], defaults: Mapping[int, str], number: int
) -> dict[int, str]:
    """Remove projected gear while keeping a discovered address available."""
    bounded(number, 1, MAX_ECG, "ECG")
    return {
        n: v
        for n, v in {
            ECG_NAME_BASE + number: defaults.get(ECG_NAME_BASE + number, ""),
            ECG_LOCATION_BASE + number: defaults.get(ECG_LOCATION_BASE + number, ""),
            ECG_GROUPS_BASE + number: "0",
            ECG_ASSIGNED_BASE + number: "0",
            number * 1000 + ECG_DEVICE_TYPE: "0",
        }.items()
        if n in values
    }


def initialized_items(
    current: Mapping[int, str], edits: Mapping[int, str]
) -> dict[int, str]:
    """Give newly enabled scenes and effects their first unused KNX number."""
    result = dict(edits)
    for gates, numbers in (
        (
            [n * 1000 + SCENE_ENABLED for n in range(1, MAX_SCENES + 1)],
            [n * 1000 + SCENE_NUMBER for n in range(1, MAX_SCENES + 1)],
        ),
        (
            [EFFECT_ENABLED_BASE + n for n in range(1, MAX_EFFECTS + 1)],
            [EFFECT_NUMBER_BASE + n for n in range(1, MAX_EFFECTS + 1)],
        ),
    ):
        used = {
            int(result.get(number, current.get(number, "0")))
            for gate, number in zip(gates, numbers, strict=True)
            if result.get(gate, current.get(gate)) == "1"
            and (current.get(gate) == "1" or number in result)
        }
        for gate, number in zip(gates, numbers, strict=True):
            if (
                result.get(gate) == "1"
                and current.get(gate) != "1"
                and number not in result
            ):
                value = next(n for n in range(1, 65) if n not in used)
                used.add(value)
                if number in current:
                    result[number] = str(value)
    return result


def clear_ecg_names(
    values: Mapping[int, str], defaults: Mapping[int, str]
) -> dict[int, str]:
    """Restore both configured and discovered ECG names to their declared defaults."""
    return {
        number: defaults.get(number, "")
        for base in (ECG_NAME_BASE, ECG_LOCATION_BASE)
        for ecg in range(1, MAX_ECG + 1)
        if (number := base + ecg) in values
    }


def swap_word(value: int, size: int = 4) -> int:
    if not 0 <= value < 1 << 8 * size:
        raise ValueError(f"Value {value} does not fit in {size} bytes")
    return int.from_bytes(value.to_bytes(size, "little"), "big")


def bitmap(numbers: Sequence[int], size: int = 32) -> int:
    result = 0
    for number in numbers:
        result |= 1 << (bounded(number, 1, size, "Number") - 1)
    return result


def members(value: int, size: int = 32) -> tuple[int, ...]:
    return tuple(n + 1 for n in range(size) if value & (1 << n))


def _float32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _rounded(value: float) -> int:
    return math.trunc(value + (0.5 if value >= 0 else -0.5))


def dimming_time(hours: int, minutes: int, seconds: int) -> tuple[int, int, int]:
    """Encode a brightness fade into its time word, increment and correction."""
    bounded(hours, 0, 15, "Hours")
    bounded(minutes, 0, 59, "Minutes")
    bounded(seconds, 0, 59, "Seconds")
    ticks = (hours * 3600 + minutes * 60 + seconds) * 10
    if ticks == 0:
        return 0, 0, 0
    if ticks >= 173:
        increment = 1
        time = math.trunc(_float32(ticks / 173))
        up = _rounded(_float32((ticks % 173) / 173 * 10)) >= 5
        time += up
        sign = 128 if up else 0
        numerator = ticks / time
    else:
        time = 1
        increment = _rounded(_float32(173 / ticks))
        sign = 128 if 173 // increment >= ticks else 0
        numerator = ticks * increment
    difference = 173 - numerator
    correction = abs(_rounded(_float32(numerator / difference))) if difference else 128
    return (
        swap_word(time, 2),
        increment,
        (correction | sign) if correction <= 127 else 0,
    )


def decoded_dimming_time(
    time: int, increment: int, correction: int
) -> tuple[int, int, int]:
    """Recover the displayed duration from the stored fade coefficients."""
    if not increment:
        if time or correction:
            raise ValueError("A nonzero fade needs an increment")
        return 0, 0, 0
    factor = 1.0
    if correction > 128:
        factor -= 1 / (correction - 128)
    elif correction:
        factor += 1 / correction
    seconds = _rounded(
        _float32(swap_word(time, 2) * 173 / (increment * 10) * _float32(factor))
    )
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return hours, minutes, seconds


def reconstructed_parameters(stored: Mapping[int, str]) -> dict[int, str]:
    """Rebuild unstored controls only from retained configuration values."""
    result: dict[int, str] = {}
    for flags, output in (
        (
            {n * 1000 + SCENE_ENABLED for n in range(1, MAX_SCENES + 1)},
            SCENE_OBJECT_DISABLED,
        ),
        (
            {EFFECT_ENABLED_BASE + n for n in range(1, MAX_EFFECTS + 1)},
            EFFECT_OBJECT_DISABLED,
        ),
    ):
        enabled = any(stored.get(n) == "1" for n in flags)
        if enabled or flags <= stored.keys():
            result[output] = str(int(not enabled))
    effect_disabled = stored.get(
        EFFECT_OBJECT_DISABLED, result.get(EFFECT_OBJECT_DISABLED)
    )
    if effect_disabled is not None:
        result[EFFECT_IMAGE_ENABLED] = str(int(effect_disabled != "1"))
        if effect_disabled == "1" or TW_ENABLED in stored:
            result[EFFECT_COLOUR_IMAGE_ENABLED] = str(
                int(effect_disabled != "1" and stored.get(TW_ENABLED) == "1")
            )
    if {ERROR_FEEDBACK, ERROR_FEEDBACK_MODE} <= stored.keys():
        mode = int(stored[ERROR_FEEDBACK])
        result[ERROR_OBJECT] = str(
            (3, 1, 5)[int(stored[ERROR_FEEDBACK_MODE])] + (mode == 2) if mode else 0
        )
    if {
        COLLECTIVE_FEEDBACK,
        COLLECTIVE_FEEDBACK_MODE,
        ADDRESSING_MODE,
    } <= stored.keys():
        mode = int(stored[ADDRESSING_MODE])
        groups = (1, 16, 32, 16, 32, 0)[mode]
        singles = MAX_ECG if mode in (3, 4, 5) else 0
        feedback = (
            1 + int(stored[COLLECTIVE_FEEDBACK_MODE])
            if int(stored[COLLECTIVE_FEEDBACK])
            else 0
        )
        for base, count, banks in (
            (GROUP_FEEDBACK_BASE, groups, 2),
            (SINGLE_FEEDBACK_BASE, singles, 4),
        ):
            result.update(
                (base + bank, str(feedback if count > bank * 16 else 0))
                for bank in range(banks)
            )
    for channel in range(1, MAX_GROUPS + MAX_ECG + 1):
        warning = channel_parameter(channel, STAIRCASE_PREWARNING)
        infinite = channel_parameter(channel, STAIRCASE_INFINITE)
        if warning in stored and infinite in stored:
            result[channel_parameter(channel, STAIRCASE_END)] = (
                "0"
                if stored[warning] == "0"
                else "2"
                if stored[infinite] == "1"
                else "1"
            )
        for first, output in FADE_PARAMETERS:
            inputs = [channel_parameter(channel, output + i) for i in range(3)]
            if all(n in stored for n in inputs):
                try:
                    duration = decoded_dimming_time(*(int(stored[n]) for n in inputs))
                except ValueError:
                    continue
                result.update(
                    (channel_parameter(channel, first + i), str(v))
                    for i, v in enumerate(duration)
                )
        for first, output in COLOUR_DURATION_PARAMETERS:
            value = stored.get(colour_parameter(channel, output))
            if value is not None:
                hours, seconds = divmod(int(value), 3600)
                minutes, seconds = divmod(seconds, 60)
                result.update(
                    (colour_parameter(channel, first + i), str(v))
                    for i, v in enumerate((hours, minutes, seconds))
                )
    for ecg in range(1, MAX_ECG + 1):
        if (value := stored.get(ECG_FOUND_TYPE_BASE + ecg)) is not None:
            result[ECG_STORED_TYPE_BASE + ecg] = value
    if {TW_ENABLED, TW_CHECK_DEVICE_TYPES, ADDRESSING_MODE} <= stored.keys():
        for channel in range(1, MAX_GROUPS + MAX_ECG + 1):
            gate = stored.get(channel_parameter(channel, CHANNEL_ENABLED))
            if gate is None:
                continue
            capable = stored[TW_CHECK_DEVICE_TYPES] == "0"
            if channel <= MAX_GROUPS:
                capable |= channel == 1 and stored[ADDRESSING_MODE] == "0"
                inputs = {n * 1000 + ECG_DEVICE_TYPE for n in range(1, MAX_ECG + 1)}
                inputs.update(ECG_GROUPS_BASE + n for n in range(1, MAX_ECG + 1))
                if not capable and not inputs <= stored.keys():
                    continue
                capable |= any(
                    channel in e.groups and e.device_type in (8, 255)
                    for e in read_ecgs(stored)
                )
            else:
                parameter = (channel - MAX_GROUPS) * 1000 + ECG_DEVICE_TYPE
                if not capable and parameter not in stored:
                    continue
                capable |= stored.get(parameter) in ("8", "255")
            result[CHANNEL_COLOUR_ENABLED_BASE + channel] = str(
                int(stored[TW_ENABLED] == "1" and gate == "1" and capable)
            )
    return {n: v for n, v in result.items() if n not in stored}


@dataclass(frozen=True, slots=True)
class GiraGatewayEcg:
    """One project slot, numbered 1..64; a zero long address is unassigned."""

    number: int
    name: str = ""
    long_address: int = 0
    device_type: int = 0
    found_type: int = 0
    assigned: bool = False
    groups: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        bounded(self.number, 1, MAX_ECG, "ECG number")
        bounded(self.long_address, 0, 0xFFFFFF, "Long address")
        bounded(self.device_type, 0, 255, "Device type")
        bounded(self.found_type, 0, 255, "Found device type")
        bitmap(self.groups)
        if self.device_type not in (0, 1, 2, 3, 4, 6, 7, 8, 255):
            raise ValueError("Unsupported configured device type")

    def parameters(self) -> dict[int, str]:
        n = self.number
        return {
            ECG_NAME_BASE + n: self.name,
            ECG_ADDRESS_BASE + n: str(self.long_address),
            ECG_GROUPS_BASE + n: str(swap_word(bitmap(self.groups))),
            n * 1000 + ECG_DEVICE_TYPE: str(self.device_type),
            ECG_FOUND_TYPE_BASE + n: str(self.found_type),
            ECG_STORED_TYPE_BASE + n: str(self.found_type),
            ECG_ASSIGNED_BASE + n: str(int(self.assigned)),
        }


def read_ecgs(
    values: Mapping[int, str], *, profile: GiraGatewayProfile = GIRA_TW
) -> tuple[GiraGatewayEcg, ...]:
    if profile.classic:
        from .gira_classic_model import read_ecgs as read_classic

        return read_classic(values)
    return tuple(
        GiraGatewayEcg(
            number=n,
            name=values.get(ECG_NAME_BASE + n, ""),
            long_address=int(values.get(ECG_ADDRESS_BASE + n, "0")),
            device_type=int(values.get(n * 1000 + ECG_DEVICE_TYPE, "0")),
            found_type=int(values.get(ECG_FOUND_TYPE_BASE + n, "0")),
            assigned=values.get(ECG_ASSIGNED_BASE + n, "0") == "1",
            groups=members(swap_word(int(values.get(ECG_GROUPS_BASE + n, "0")))),
        )
        for n in range(1, MAX_ECG + 1)
    )


def configure_ecg(
    values: Mapping[int, str],
    ecg: GiraGatewayEcg,
    *,
    single: bool = False,
    profile: GiraGatewayProfile = GIRA_TW,
) -> dict[int, str]:
    """Assign a slot to groups or to individual control, preserving unrelated settings."""
    if profile.classic:
        from .gira_classic_model import configure_ecg as configure_classic

        if single:
            raise ValueError("This gateway supports group control only")
        return configure_classic(values, ecg)
    if not ecg.assigned:
        ecg = replace(ecg, groups=())
        single = False
    mode = bounded(int(values.get(ADDRESSING_MODE, "1")), 0, 5, "Addressing mode")
    group_limit = {0: 0, 1: 16, 2: 32, 3: 16, 4: 32, 5: 0}[mode]
    if single and (ecg.groups or mode not in (3, 4, 5)):
        raise ValueError("Individual control is unavailable or conflicts with groups")
    if any(g > group_limit for g in ecg.groups):
        raise ValueError("Group is unavailable in the addressing mode")
    if any(
        values.get(channel_parameter(g, CHANNEL_ENABLED), "0") != "1"
        for g in ecg.groups
    ):
        raise ValueError("Create the assigned groups first")
    if values.get(CHECK_DEVICE_TYPES, "0") == "1" and ecg.long_address:
        found = ecg.found_type & 127
        if ecg.device_type not in (found, 255) and ecg.found_type != 255:
            raise ValueError("Discovered and configured device types differ")
    if (
        not single
        and ecg.groups
        and values.get(channel_parameter(32 + ecg.number, CHANNEL_ENABLED), "0") == "1"
    ):
        raise ValueError("Remove individual control before assigning groups")
    if ecg.device_type == 1 and not (
        values.get(EMERGENCY_ENABLED) == "1"
        and values.get(EMERGENCY_INDIVIDUAL) in ("1", "2")
    ):
        raise ValueError("Enable individual battery emergency lighting first")
    result = ecg.parameters()
    if not ecg.assigned:
        result[channel_parameter(32 + ecg.number, CHANNEL_ENABLED)] = "0"
    if single and ecg.assigned:
        result[channel_parameter(32 + ecg.number, CHANNEL_ENABLED)] = "1"
        result[channel_parameter(32 + ecg.number, CHANNEL_NAME)] = ecg.name
    return result


def exchange_ecg(values: Mapping[int, str], number: int, source: int) -> dict[int, str]:
    """Replace a configured slot with discovered gear without losing its group assignment."""
    bounded(number, 1, 64, "Target ECG")
    bounded(source, 1, 64, "Source ECG")
    if source == number:
        raise ValueError("Source and target must differ")
    ecgs = read_ecgs(values)
    old, new = ecgs[number - 1], ecgs[source - 1]
    if not 0 < new.long_address < 0xFFFFFF:
        raise ValueError("Source has no discovered long address")
    if (
        new.assigned
        or new.groups
        or values.get(channel_parameter(32 + source, CHANNEL_ENABLED), "0") == "1"
    ):
        raise ValueError("Source is already configured")
    replacement = replace(
        old, long_address=new.long_address, found_type=new.found_type, assigned=True
    )
    result = configure_ecg(
        values,
        replacement,
        single=values.get(channel_parameter(32 + number, CHANNEL_ENABLED), "0") == "1",
    )
    result.update(
        replace(new, long_address=0, found_type=0, assigned=False).parameters()
    )
    return result


def copy_channel(values: Mapping[int, str], source: int, target: int) -> dict[int, str]:
    """Copy channel settings without moving discovered gear or assignments."""
    bounded(source, 1, 96, "Source channel")
    bounded(target, 1, 96, "Target channel")
    result: dict[int, str] = {}
    for mapper, offsets in (
        (channel_parameter, CHANNEL_PARAMETER_OFFSETS),
        (colour_parameter, CHANNEL_COLOUR_COPY_OFFSETS),
    ):
        for offset in offsets:
            first, second = mapper(source, offset), mapper(target, offset)
            if first in values and second in values and offset != CHANNEL_ENABLED:
                result[second] = values[first]
    return result


def copy_scene(values: Mapping[int, str], source: int, target: int) -> dict[int, str]:
    """Copy scene settings and memberships, retaining the destination's scene number."""
    bounded(source, 1, MAX_SCENES, "Source scene")
    bounded(target, 1, MAX_SCENES, "Target scene")
    offsets = (
        *range(SCENE_NAME, 669),
        *range(20601, 20669),
        *range(SCENE_GROUP_COLOUR_BASE + 1, SCENE_GROUP_COLOUR_BASE + 34),
        *range(SCENE_SINGLE_COLOUR_BASE + 1, SCENE_SINGLE_COLOUR_BASE + 67),
    )
    return {
        target * 1000 + offset: values[source * 1000 + offset]
        for offset in offsets
        if source * 1000 + offset in values
    }


@dataclass(frozen=True, slots=True)
class GiraGatewayLeftOut:
    """Channels and scenes a pasted item names and the gateway does not have."""

    channels: tuple[int, ...] = ()
    scenes: tuple[int, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.channels or self.scenes)


def existing_members(
    values: Mapping[int, str], steps: Sequence[GiraGatewayEffectStep]
) -> tuple[tuple[GiraGatewayEffectStep, ...], GiraGatewayLeftOut]:
    """``steps`` with only the channels and scenes ``values`` has, and what they lost."""
    channels = {v.channel for step in steps for v in step.values}
    scenes = {s for step in steps for s in step.scenes}
    left_out = GiraGatewayLeftOut(
        tuple(n for n in sorted(channels) if not _channel_exists(values, n)),
        tuple(n for n in sorted(scenes) if not _scene_exists(values, n)),
    )
    return tuple(
        replace(
            step,
            values=tuple(v for v in step.values if v.channel not in left_out.channels),
            scenes=tuple(s for s in step.scenes if s not in left_out.scenes),
        )
        for step in steps
    ), left_out


def _channel_exists(values: Mapping[int, str], channel: int) -> bool:
    return values.get(channel_parameter(channel, CHANNEL_ENABLED), "0") == "1"


def _scene_exists(values: Mapping[int, str], scene: int) -> bool:
    return values.get(scene * 1000 + SCENE_ENABLED, "0") == "1"


def paste_scene(
    source_values: Mapping[int, str],
    values: Mapping[int, str],
    source: int,
    target: int,
    *,
    profile: GiraGatewayProfile = GIRA_TW,
) -> tuple[dict[int, str], GiraGatewayLeftOut]:
    """:func:`copy_scene` with only the channels ``values`` has, and those left out."""
    result = copy_scene(source_values, source, target)
    missing = tuple(
        entry.channel
        for entry in read_scene(source_values, source)
        if not _channel_exists(values, entry.channel)
    )
    for channel in missing:
        result.update(
            set_scene_member(result, target, channel, included=False, profile=profile)
        )
    return result, GiraGatewayLeftOut(missing)


def copy_effect(
    source_values: Mapping[int, str],
    values: Mapping[int, str],
    source: int,
    target: int,
    *,
    profile: GiraGatewayProfile = GIRA_TW,
) -> tuple[dict[int, str], GiraGatewayLeftOut]:
    """Copy an effect and its schedule while repacking the destination's shared tables. Channels
    and scenes that ``values`` does not have are left out and returned."""
    bounded(source, 1, MAX_EFFECTS, "Source effect")
    bounded(target, 1, MAX_EFFECTS, "Target effect")
    steps, left_out = existing_members(
        values, read_effect(source_values, source, profile=profile)
    )
    result = set_effect(values, target, steps, profile=profile)
    for base in (
        EFFECT_NAME_BASE,
        EFFECT_REPEAT_BASE,
        EFFECT_TRIGGER_BASE,
        EFFECT_NUMBER_BASE,
    ):
        if base + source in source_values:
            result[base + target] = source_values[base + source]
    for offset in range(1, 29):
        n = EFFECT_SCHEDULE_BASE + source * 1000 + offset
        if n in source_values:
            result[EFFECT_SCHEDULE_BASE + target * 1000 + offset] = source_values[n]
    return result, left_out


def renumber_ecg(
    values: Mapping[int, str],
    source: int,
    target: int,
    *,
    profile: GiraGatewayProfile = GIRA_TW,
) -> dict[int, str]:
    """Swap logical slots and references, leaving discovered addresses in their slots."""
    bounded(source, 1, MAX_ECG, "Source ECG")
    bounded(target, 1, MAX_ECG, "Target ECG")
    if source == target:
        return {}
    result: dict[int, str] = {}
    for first, second in ((source, target), (target, source)):
        for base in (ECG_NAME_BASE, ECG_GROUPS_BASE):
            if base + first in values and base + second in values:
                result[base + second] = values[base + first]
        if first * 1000 + ECG_DEVICE_TYPE in values:
            result[second * 1000 + ECG_DEVICE_TYPE] = values[
                first * 1000 + ECG_DEVICE_TYPE
            ]
        result[ECG_ASSIGNED_BASE + second] = "0"
    a, b = source + MAX_GROUPS, target + MAX_GROUPS
    if any(values.get(channel_parameter(n, CHANNEL_ENABLED)) == "1" for n in (a, b)):
        result.update(copy_channel(values, a, b))
        result.update(copy_channel(values, b, a))
        for first, second in ((a, b), (b, a)):
            result[channel_parameter(second, CHANNEL_ENABLED)] = values.get(
                channel_parameter(first, CHANNEL_ENABLED), "0"
            )
        mapping = {a: b, b: a}
        for scene in range(1, MAX_SCENES + 1):
            if values.get(scene * 1000 + SCENE_ENABLED) != "1":
                continue
            entries = read_scene(values, scene)
            for channel in (a, b):
                result.update(
                    set_scene_member(
                        dict(values) | result,
                        scene,
                        channel,
                        included=False,
                        profile=profile,
                    )
                )
            for entry in entries:
                if entry.channel in mapping:
                    result.update(
                        set_scene_member(
                            dict(values) | result,
                            scene,
                            mapping[entry.channel],
                            included=True,
                            brightness=entry.brightness,
                            kelvin=entry.kelvin,
                            save_brightness=entry.save_brightness,
                            save_colour=entry.save_colour,
                            profile=profile,
                        )
                    )
        effects = {
            effect: tuple(
                replace(
                    step,
                    values=tuple(
                        replace(v, channel=mapping.get(v.channel, v.channel))
                        for v in step.values
                    ),
                )
                for step in read_effect(values, effect, profile=profile)
            )
            for effect in range(1, MAX_EFFECTS + 1)
            if values.get(EFFECT_ENABLED_BASE + effect) == "1"
        }
        if effects:
            result.update(set_effects(dict(values) | result, effects, profile=profile))
    return result


def scene_parameter(scene: int, channel: int, *, colour: bool = False) -> int:
    bounded(scene, 1, MAX_SCENES, "Scene")
    bounded(channel, 1, 96, "Channel")
    if colour:
        return (
            (SCENE_GROUP_COLOUR_BASE if channel <= 32 else SCENE_SINGLE_COLOUR_BASE)
            + scene * 1000
            + (channel if channel <= 32 else channel - 32)
        )
    return scene * 1000 + (609 + channel if channel <= 32 else 20570 + channel)


def scene_mask_parameter(
    scene: int, channel: int, *, save: bool = False, colour: bool = False
) -> tuple[int, int]:
    bounded(scene, 1, MAX_SCENES, "Scene")
    bounded(channel, 1, 96, "Channel")
    bank, bit = divmod(channel - 1, 32)
    if colour:
        if not save:
            raise ValueError("Colour and brightness share scene membership")
        parameter = scene * 1000 + (300033 if bank == 0 else 400064 + bank)
    else:
        offset = (
            (642 if bank == 0 else 20666 + bank)
            if save
            else (609 if bank == 0 else 20600 + bank)
        )
        parameter = scene * 1000 + offset
    return parameter, bit


def set_scene_member(
    values: Mapping[int, str],
    scene: int,
    channel: int,
    *,
    included: bool,
    brightness: int | None = None,
    kelvin: int | None = None,
    save_brightness: bool = False,
    save_colour: bool = False,
    profile: GiraGatewayProfile = GIRA_TW,
) -> dict[int, str]:
    """Change one scene member, preserving other channels' membership and save flags."""
    bounded(channel, 1, profile.channel_count, "Channel")
    if profile.classic and brightness is not None:
        bounded(brightness, 0, profile.scene_brightness_maximum, "Scene brightness")
    if included and not scene_channel_allowed(values, channel):
        raise ValueError(
            "Emergency lighting excludes this channel from scenes and effects"
        )
    result: dict[int, str] = {}
    for enabled, save, colour in (
        (included, False, False),
        (included and save_brightness, True, False),
        (included and save_colour, True, True),
    ):
        if colour and not profile.tunable_white:
            continue
        parameter, bit = scene_mask_parameter(scene, channel, save=save, colour=colour)
        mask = swap_word(int(values.get(parameter, "0")))
        mask = mask | (1 << bit) if enabled else mask & ~(1 << bit)
        result[parameter] = str(swap_word(mask))
    if brightness is not None:
        result[scene_parameter(scene, channel)] = str(
            bounded(brightness, 0, 254, "Brightness")
        )
    if kelvin is not None and profile.tunable_white:
        validate_colour(kelvin)
        result[scene_parameter(scene, channel, colour=True)] = str(kelvin)
    return result


@dataclass(frozen=True, slots=True)
class GiraGatewaySceneValue:
    channel: int
    brightness: int
    kelvin: int
    save_brightness: bool
    save_colour: bool


def read_scene(
    values: Mapping[int, str], scene: int
) -> tuple[GiraGatewaySceneValue, ...]:
    """Decode participating channels and their independent save flags."""
    bounded(scene, 1, MAX_SCENES, "Scene")
    result: list[GiraGatewaySceneValue] = []
    for channel in range(1, 97):
        parameter, bit = scene_mask_parameter(scene, channel)
        if not swap_word(int(values.get(parameter, "0"))) & (1 << bit):
            continue
        save, _ = scene_mask_parameter(scene, channel, save=True)
        colour, _ = scene_mask_parameter(scene, channel, save=True, colour=True)
        result.append(
            GiraGatewaySceneValue(
                channel,
                int(values.get(scene_parameter(scene, channel), "173")),
                int(values.get(scene_parameter(scene, channel, colour=True), "2700")),
                bool(swap_word(int(values.get(save, "0"))) & (1 << bit)),
                bool(swap_word(int(values.get(colour, "0"))) & (1 << bit)),
            )
        )
    return tuple(result)


@dataclass(frozen=True, slots=True)
class GiraGatewayEffectValue:
    channel: int
    brightness: int = 173
    kelvin: int = 2700

    def __post_init__(self) -> None:
        bounded(self.channel, 1, 96, "Channel")
        bounded(self.brightness, 0, 254, "Brightness")
        validate_colour(self.kelvin)


def validate_colour(kelvin: int) -> None:
    if kelvin != RETAIN_COLOUR:
        bounded(kelvin, 1000, 10000, "Colour temperature")


@dataclass(frozen=True, slots=True)
class GiraGatewayEffectStep:
    values: tuple[GiraGatewayEffectValue, ...] = ()
    scenes: tuple[int, ...] = ()
    behaviour: int = 1
    minutes: int = 0
    seconds: int = 10
    milliseconds: int = 0
    colour_delay: int = 0

    def __post_init__(self) -> None:
        bitmap(self.scenes, 16)
        if len({v.channel for v in self.values}) != len(self.values):
            raise ValueError("Duplicate effect channels")
        bounded(self.behaviour, 0, 15, "Effect behaviour")
        bounded(self.minutes, 0, 59, "Minutes")
        bounded(self.seconds, 0, 59, "Seconds")
        bounded(self.milliseconds, 0, 9, "Tenths of a second")
        bounded(self.colour_delay, 0, 23, "Colour delay")


def effect_parameter(effect: int, step: int, base: int) -> int:
    bounded(effect, 1, MAX_EFFECTS, "Effect")
    bounded(step, 1, MAX_EFFECT_STEPS, "Step")
    return base + (effect - 1) * 16 + step


def read_effect(
    values: Mapping[int, str], effect: int, *, profile: GiraGatewayProfile = GIRA_TW
) -> tuple[GiraGatewayEffectStep, ...]:
    bounded(effect, 1, MAX_EFFECTS, "Effect")
    count = bounded(
        int(values.get(EFFECT_COUNT_BASE + effect, "1")), 1, 16, "Step count"
    )
    result: list[GiraGatewayEffectStep] = []
    for position in range(1, count + 1):
        slot = 16 if position == count else position

        def get(base: int, slot: int = slot) -> int:
            return int(values.get(effect_parameter(effect, slot, base), "0"))

        channels = tuple(
            bank * 32 + n
            for bank, base in enumerate(
                (EFFECT_GROUPS_BASE, EFFECT_SINGLES_LOW_BASE, EFFECT_SINGLES_HIGH_BASE)
            )
            for n in members(swap_word(get(base)))
        )
        index = get(EFFECT_INDEX_BASE) - 1
        if channels and (index < 0 or index + len(channels) > MAX_EFFECT_VALUES):
            raise ValueError("Invalid effect value table index")
        entries: list[GiraGatewayEffectValue] = []
        for channel in channels:
            brightness = (
                swap_word(int(values.get(EFFECT_BRIGHTNESS_BASE + index // 4, "0")))
                >> (8 * (index % 4))
                & 255
            )
            kelvin = (
                (
                    swap_word(
                        int(values.get(EFFECT_COLOUR_VALUES_BASE + index // 2, "0"))
                    )
                    >> (16 * (index % 2))
                    & 65535
                )
                if profile.tunable_white
                else 2700
            )
            entries.append(GiraGatewayEffectValue(channel, brightness, kelvin))
            index += 1
        result.append(
            GiraGatewayEffectStep(
                tuple(entries),
                members(swap_word(get(EFFECT_SCENES_BASE), 2), 16),
                get(EFFECT_BEHAVIOUR_BASE),
                get(EFFECT_MINUTES_BASE),
                get(EFFECT_SECONDS_BASE),
                get(EFFECT_TENTHS_BASE),
                int(
                    values.get(
                        EFFECT_COLOUR_DELAY_BASE + effect * 1000 + slot * 10, "0"
                    )
                ),
            )
        )
    return tuple(result)


def set_effect(
    values: Mapping[int, str],
    effect: int,
    steps: Sequence[GiraGatewayEffectStep],
    *,
    profile: GiraGatewayProfile = GIRA_TW,
) -> dict[int, str]:
    """Repack the shared brightness and temperature tables, with the last step in slot 16."""
    return set_effects(values, {effect: steps}, profile=profile)


def reset_effect(
    values: Mapping[int, str],
    defaults: Mapping[int, str],
    effect: int,
    *,
    profile: GiraGatewayProfile = GIRA_TW,
) -> dict[int, str]:
    """Remove an effect and restore its identifying parameters and regular steps."""
    result = set_effect(values, effect, [GiraGatewayEffectStep()], profile=profile)
    for base in (
        EFFECT_NUMBER_BASE,
        EFFECT_TRIGGER_BASE,
        EFFECT_COUNT_BASE,
        EFFECT_REPEAT_BASE,
        EFFECT_NAME_BASE,
    ):
        number = base + effect
        if number in defaults:
            result[number] = defaults[number]
    for slot in range(1, MAX_EFFECT_STEPS):
        for base in (
            EFFECT_GROUPS_BASE,
            EFFECT_SINGLES_LOW_BASE,
            EFFECT_SINGLES_HIGH_BASE,
            EFFECT_SCENES_BASE,
            EFFECT_BEHAVIOUR_BASE,
            EFFECT_MINUTES_BASE,
            EFFECT_SECONDS_BASE,
            EFFECT_TENTHS_BASE,
        ):
            result[effect_parameter(effect, slot, base)] = "0"
        result[EFFECT_COLOUR_DELAY_BASE + effect * 1000 + slot * 10] = "0"
    result[EFFECT_ENABLED_BASE + effect] = "0"
    result[EFFECT_OBJECT_DISABLED] = str(
        int(
            not any(
                values.get(EFFECT_ENABLED_BASE + n) == "1"
                for n in range(1, MAX_EFFECTS + 1)
                if n != effect
            )
        )
    )
    return {n: v for n, v in result.items() if n in values}


def set_effects(
    values: Mapping[int, str],
    updates: Mapping[int, Sequence[GiraGatewayEffectStep]],
    *,
    profile: GiraGatewayProfile = GIRA_TW,
) -> dict[int, str]:
    """Repack multiple effects together so shared table indices stay consistent."""
    for effect, steps in updates.items():
        bounded(effect, 1, MAX_EFFECTS, "Effect")
        bounded(len(steps), 1, MAX_EFFECT_STEPS, "Step count")
        if not profile.tunable_white and any(step.colour_delay for step in steps):
            raise ValueError("This gateway supports effect delays below one hour")
        if any(
            not scene_channel_allowed(values, entry.channel)
            for step in steps
            for entry in step.values
        ):
            raise ValueError(
                "Emergency lighting excludes this channel from scenes and effects"
            )
    effects = {
        n: tuple(updates[n])
        if n in updates
        else read_effect(values, n, profile=profile)
        for n in range(1, MAX_EFFECTS + 1)
    }
    if (
        sum(len(step.values) for entries in effects.values() for step in entries)
        > MAX_EFFECT_VALUES
    ):
        raise ValueError("Effects exceed the shared limit of 1000 channel values")
    result = {EFFECT_OBJECT_DISABLED: "0"}
    for effect, steps in updates.items():
        result.update(
            {
                EFFECT_COUNT_BASE + effect: str(len(steps)),
                EFFECT_ENABLED_BASE + effect: "1",
            }
        )
    brightness_table = bytearray(1000)
    colour_table = bytearray(2000)
    index = 0
    for n, entries in effects.items():
        for position, step in enumerate(entries, 1):
            slot = 16 if position == len(entries) else position
            channels = sorted(step.values, key=lambda v: v.channel)
            for bank, base in enumerate(
                (EFFECT_GROUPS_BASE, EFFECT_SINGLES_LOW_BASE, EFFECT_SINGLES_HIGH_BASE)
            ):
                mask = bitmap(
                    [
                        v.channel - bank * 32
                        for v in channels
                        if bank * 32 < v.channel <= (bank + 1) * 32
                    ]
                )
                result[effect_parameter(n, slot, base)] = str(swap_word(mask))
            for base, value in (
                (EFFECT_SCENES_BASE, swap_word(bitmap(step.scenes, 16), 2)),
                (EFFECT_INDEX_BASE, index + 1 if index < 1000 else 0),
                (EFFECT_BEHAVIOUR_BASE, step.behaviour),
                (EFFECT_MINUTES_BASE, step.minutes),
                (EFFECT_SECONDS_BASE, step.seconds),
                (EFFECT_TENTHS_BASE, step.milliseconds),
            ):
                result[effect_parameter(n, slot, base)] = str(value)
            if profile.tunable_white:
                result[EFFECT_COLOUR_INDEX_BASE + n * 1000 + slot * 10] = str(index + 1)
                result[EFFECT_COLOUR_DELAY_BASE + n * 1000 + slot * 10] = str(
                    step.colour_delay
                )
            for entry in channels:
                brightness_table[index] = entry.brightness
                colour_table[index * 2 : index * 2 + 2] = entry.kelvin.to_bytes(
                    2, "little"
                )
                index += 1
    for base, table in (
        (EFFECT_BRIGHTNESS_BASE, brightness_table),
        (EFFECT_COLOUR_VALUES_BASE, colour_table),
    ):
        if base == EFFECT_COLOUR_VALUES_BASE and not profile.tunable_white:
            continue
        result.update(
            (base + i // 4, str(int.from_bytes(table[i : i + 4], "big")))
            for i in range(0, len(table), 4)
        )
    return result


def reconcile_channels(
    values: Mapping[int, str],
    changed: set[int],
    *,
    defaults: Mapping[int, str] | None = None,
    profile: GiraGatewayProfile = GIRA_TW,
) -> dict[int, str]:
    """Keep addressing mode, channel activation and memberships consistent after an edit."""
    gates = {channel_parameter(n, CHANNEL_ENABLED): n for n in range(1, 97)}
    if not changed.intersection({ADDRESSING_MODE, *gates}):
        return {}
    mode = bounded(int(values.get(ADDRESSING_MODE, "1")), 0, 5, "Addressing mode")
    maximum = (1, 16, 32, 16, 32, 0)[mode]
    result: dict[int, str] = {}
    for parameter, channel in gates.items():
        allowed = channel <= maximum or (channel > 32 and mode in (3, 4, 5))
        if not allowed and values.get(parameter) == "1":
            if ADDRESSING_MODE not in changed:
                raise ValueError("Channel is unavailable in the addressing mode")
            result[parameter] = "0"
    current = dict(values) | result
    if not any(current.get(p) == "1" for p in gates):
        if ADDRESSING_MODE not in changed:
            raise ValueError("At least one channel must remain configured")
        result[channel_parameter(33 if mode == 5 else 1, CHANNEL_ENABLED)] = "1"
        current.update(result)
    removed = {
        n
        for p, n in gates.items()
        if p in changed | result.keys() and current.get(p) == "0"
    }
    for ecg in read_ecgs(current):
        groups = tuple(g for g in ecg.groups if g not in removed)
        single = current.get(channel_parameter(32 + ecg.number, CHANNEL_ENABLED)) == "1"
        if single and groups:
            raise ValueError(
                "Remove group assignments before enabling individual control"
            )
        if groups != ecg.groups:
            result[ECG_GROUPS_BASE + ecg.number] = str(swap_word(bitmap(groups)))
            if not groups and not single:
                result.update(reset_ecg(current, defaults or {}, ecg.number))
    for scene in range(1, 17):
        for channel in removed:
            result.update(
                set_scene_member(
                    current | result, scene, channel, included=False, profile=profile
                )
            )
    result.update(
        _remove_effect_members(current | result, channels=removed, profile=profile)
    )
    return result


def _remove_effect_members(
    values: Mapping[int, str],
    *,
    channels: set[int] | None = None,
    scenes: set[int] | None = None,
    profile: GiraGatewayProfile = GIRA_TW,
) -> dict[int, str]:
    cleaned: dict[int, Sequence[GiraGatewayEffectStep]] = {}
    for effect in range(1, 17):
        steps = read_effect(values, effect, profile=profile)
        entries = tuple(
            replace(
                step,
                values=tuple(
                    v for v in step.values if v.channel not in (channels or ())
                ),
                scenes=tuple(s for s in step.scenes if s not in (scenes or ())),
            )
            for step in steps
        )
        if entries != steps:
            cleaned[effect] = entries
    if not cleaned:
        return {}
    result = set_effects(values, cleaned, profile=profile)
    for effect in cleaned:
        result[EFFECT_ENABLED_BASE + effect] = values.get(
            EFFECT_ENABLED_BASE + effect, "0"
        )
    result[EFFECT_OBJECT_DISABLED] = str(
        int(not any(values.get(EFFECT_ENABLED_BASE + n) == "1" for n in range(1, 17)))
    )
    return result


def emergency_detection(values: Mapping[int, str]) -> dict[int, str]:
    """Derive the internal and external monitoring flags from their selector."""
    if values.get(EMERGENCY_INDIVIDUAL) == "1":
        return (
            {EMERGENCY_DETECT_EXTERNAL: "0"}
            if values.get(EMERGENCY_DETECT_EXTERNAL) != "0"
            else {}
        )
    mode = values.get(EMERGENCY_DETECTION)
    if mode is None:
        return {}
    result = {
        EMERGENCY_DETECT_INTERNAL: str(int(mode != "1")),
        EMERGENCY_DETECT_EXTERNAL: str(int(mode != "0")),
    }
    if mode == "1":
        result[EMERGENCY_FAILED_DEVICES] = str(MAX_ECG)
    return {n: v for n, v in result.items() if values.get(n) != v}


def dependent_parameters(
    values: Mapping[int, str], changed: set[int]
) -> dict[int, str]:
    """Keep dependent selectors consistent after changes to their controlling fields."""
    result: dict[int, str] = {}
    if MANUAL_CONTROL in changed and values.get(MANUAL_CONTROL) == "0":
        result.update({MANUAL_CONTROL_LOCK: "0", MANUAL_CONTROL_STATUS: "0"})
    if EMERGENCY_ENABLED in changed:
        if values.get(EMERGENCY_ENABLED) == "1":
            if values.get(GLOBAL_FEEDBACK) == "1":
                result.update({STANDBY_OFF_DELAY: "0", STANDBY_ON_DELAY: "0"})
        else:
            result.update(
                {EMERGENCY_STATUS_FEEDBACK: "0", EMERGENCY_OVERALL_FEEDBACK: "0"}
            )
    if EMERGENCY_INDIVIDUAL in changed and values.get(EMERGENCY_INDIVIDUAL) == "1":
        result.update(
            {
                EMERGENCY_DETECT_EXTERNAL: "0",
                EMERGENCY_SUPPLY_FEEDBACK: "0",
                EMERGENCY_EXTERNAL_REACTION: "0",
                EMERGENCY_STATUS_FEEDBACK: "0",
            }
        )
    result.update(emergency_detection(values))
    if GLOBAL_FEEDBACK in changed and values.get(EMERGENCY_ENABLED) == "1":
        result.update({STANDBY_OFF_DELAY: "0", STANDBY_ON_DELAY: "0"})
    if changed & {
        GLOBAL_FEEDBACK,
        STANDBY_OFF_DELAY,
        STANDBY_ON_DELAY,
    } and any(
        (dict(values) | result).get(n) == "1"
        for n in (STANDBY_OFF_DELAY, STANDBY_ON_DELAY)
    ):
        result.update(
            {
                GLOBAL_FEEDBACK_MODE: "0",
                GLOBAL_FEEDBACK_DELAY: "0",
                GLOBAL_FEEDBACK_CYCLIC: "0",
                GLOBAL_FEEDBACK_UPDATE: "1",
            }
        )
    if EFFECT_START_TIME in changed and values.get(EFFECT_START_TIME) == "0":
        result.update(
            (EFFECT_SCHEDULE_BASE + n * 1000 + EFFECT_SCHEDULE_MODE, "0")
            for n in range(1, MAX_EFFECTS + 1)
        )
    for channel in range(1, MAX_GROUPS + MAX_ECG + 1):
        enabled = channel_parameter(channel, STAIRCASE_ENABLED)
        bus_return = channel_parameter(channel, CHANNEL_BUS_RETURN)
        if (
            enabled in changed
            and values.get(enabled) == "0"
            and values.get(bus_return) == "7"
        ):
            result[bus_return] = "3"
        ending = channel_parameter(channel, STAIRCASE_END)
        if ending in changed:
            result[channel_parameter(channel, STAIRCASE_PREWARNING)] = str(
                int(values.get(ending) != "0")
            )
            result[channel_parameter(channel, STAIRCASE_INFINITE)] = str(
                int(values.get(ending) == "2")
            )
        extra = channel_parameter(channel, STAIRCASE_EXTRA)
        if extra in changed and values.get(extra) == "2":
            result[channel_parameter(channel, STAIRCASE_RETRIGGER)] = "0"
    return {n: v for n, v in result.items() if values.get(n) != v}


def calculated_parameters(
    values: Mapping[int, str],
    changed: set[int],
    *,
    defaults: Mapping[int, str] | None = None,
    profile: GiraGatewayProfile = GIRA_TW,
) -> dict[int, str]:
    """Update derived values after a batch; unrelated stored values are preserved."""
    if profile.classic:
        from .gira_classic_model import calculated_parameters as calculate_classic

        return calculate_classic(values, changed, defaults)
    result = dependent_parameters(values, changed)
    values = dict(values) | result
    changed = changed | result.keys()
    result.update(
        reconcile_channels(values, changed, defaults=defaults, profile=profile)
    )
    values = dict(values) | result
    changed = changed | result.keys()
    emergency_selection_inputs = {
        EMERGENCY_ENABLED,
        EMERGENCY_INDIVIDUAL,
        EMERGENCY_SCOPE,
        EMERGENCY_SCENE_INTEGRATION,
        *(
            channel_parameter(n, offset)
            for n in range(1, MAX_GROUPS + MAX_ECG + 1)
            for offset in (CHANNEL_EMERGENCY_INCLUDED, CHANNEL_EMERGENCY_SEPARATE_LEVEL)
        ),
        *(n * 1000 + ECG_DEVICE_TYPE for n in range(1, MAX_ECG + 1)),
    }
    if changed & emergency_selection_inputs:
        excluded = {
            n
            for n in range(1, MAX_GROUPS + MAX_ECG + 1)
            if not scene_channel_allowed(values, n)
        }
        for scene in range(1, MAX_SCENES + 1):
            for channel in excluded:
                result.update(
                    set_scene_member(
                        values | result, scene, channel, included=False, profile=profile
                    )
                )
        result.update(
            _remove_effect_members(values | result, channels=excluded, profile=profile)
        )
        values = dict(values) | result
    if EMERGENCY_INDIVIDUAL in changed and values.get(EMERGENCY_INDIVIDUAL) in (
        "1",
        "2",
    ):
        result[EMERGENCY_DEVICE_TYPE_ENABLED] = "1"
    commissioning_inputs = {
        *(
            channel_parameter(n, CHANNEL_ENABLED)
            for n in range(1, MAX_GROUPS + MAX_ECG + 1)
        ),
        *(
            base + n
            for base in (ECG_ADDRESS_BASE, ECG_GROUPS_BASE, ECG_ASSIGNED_BASE)
            for n in range(1, MAX_ECG + 1)
        ),
        *(n * 1000 + ECG_DEVICE_TYPE for n in range(1, MAX_ECG + 1)),
    }
    if changed & commissioning_inputs and COMMISSIONING_COMPLETE not in changed:
        result[COMMISSIONING_COMPLETE] = "0"
    if defaults is not None:
        for channel in range(1, MAX_GROUPS + MAX_ECG + 1):
            gate = channel_parameter(channel, CHANNEL_ENABLED)
            if gate in changed and values.get(gate) == "0":
                cleared = reset_channel(values, defaults, channel)
                number = channel - MAX_GROUPS
                if number > 0 and values.get(ECG_GROUPS_BASE + number, "0") != "0":
                    # An ECG with individual control has no groups: this one came to the slot
                    # in the same edit (a swap, an import) and stays.
                    for n in reset_ecg(values, defaults, number):
                        cleared.pop(n, None)
                result.update(cleared)
        values = dict(values) | result
        changed = changed | result.keys()

    def integer(n: int, default: int = 0) -> int:
        return int(values.get(n, str(default)))

    if changed & {ERROR_FEEDBACK, ERROR_FEEDBACK_MODE}:
        mode = integer(ERROR_FEEDBACK)
        result[ERROR_OBJECT] = str(
            (3, 1, 5)[integer(ERROR_FEEDBACK_MODE, 1)] + (mode == 2) if mode else 0
        )
    if changed & {COLLECTIVE_FEEDBACK, COLLECTIVE_FEEDBACK_MODE, ADDRESSING_MODE}:
        mode = integer(ADDRESSING_MODE, 1)
        groups = (1, 16, 32, 16, 32, 0)[mode]
        singles = 64 if mode in (3, 4, 5) else 0
        feedback = (
            1 + integer(COLLECTIVE_FEEDBACK_MODE) if integer(COLLECTIVE_FEEDBACK) else 0
        )
        for bank in range(2):
            result[GROUP_FEEDBACK_BASE + bank] = str(
                feedback if groups > bank * 16 else 0
            )
        for bank in range(4):
            result[SINGLE_FEEDBACK_BASE + bank] = str(
                feedback if singles > bank * 16 else 0
            )
    scene_flags = {n * 1000 + SCENE_ENABLED for n in range(1, 17)}
    if changed & scene_flags:
        result[SCENE_OBJECT_DISABLED] = str(
            int(not any(integer(n) for n in scene_flags))
        )
        result.update(
            _remove_effect_members(
                values,
                scenes={n // 1000 for n in changed & scene_flags if not integer(n)},
                profile=profile,
            )
        )
    effect_flags = set(
        range(EFFECT_ENABLED_BASE + 1, EFFECT_ENABLED_BASE + MAX_EFFECTS + 1)
    )
    if changed & effect_flags:
        result[EFFECT_OBJECT_DISABLED] = str(
            int(not any(integer(n) for n in effect_flags))
        )

    emergency_inputs = {EMERGENCY_ENABLED, EMERGENCY_INDIVIDUAL}
    emergency_inputs.update(
        n * 1000 + offset for n in range(1, 65) for offset in (163, ECG_DEVICE_TYPE)
    )
    if changed & emergency_inputs:
        for number in range(1, 65):
            result[number * 1000 + SINGLE_EMERGENCY_OBJECT] = str(
                int(
                    bool(
                        integer(number * 1000 + 163)
                        and integer(EMERGENCY_ENABLED)
                        and integer(EMERGENCY_INDIVIDUAL)
                        and integer(number * 1000 + ECG_DEVICE_TYPE) == 1
                    )
                )
            )

    for channel in range(1, 97):
        for first, output in FADE_PARAMETERS:
            inputs = tuple(channel_parameter(channel, first + i) for i in range(3))
            if changed.intersection(inputs):
                encoded = dimming_time(*(integer(n) for n in inputs))
                result.update(
                    (channel_parameter(channel, output + i), str(value))
                    for i, value in enumerate(encoded)
                )
        for first, output in COLOUR_DURATION_PARAMETERS:
            inputs = tuple(colour_parameter(channel, first + i) for i in range(3))
            if changed.intersection(inputs):
                h, m, s = (integer(n) for n in inputs)
                result[colour_parameter(channel, output)] = str(h * 3600 + m * 60 + s)

    availability_inputs = {TW_ENABLED, TW_CHECK_DEVICE_TYPES, ADDRESSING_MODE}
    availability_inputs.update(
        channel_parameter(n, CHANNEL_ENABLED) for n in range(1, 97)
    )
    availability_inputs.update(n * 1000 + ECG_DEVICE_TYPE for n in range(1, 65))
    availability_inputs.update(range(601, 665))
    if changed & availability_inputs:
        ecgs = read_ecgs(values)
        for channel in range(1, 97):
            capable = not integer(TW_CHECK_DEVICE_TYPES, 1)
            if channel <= 32:
                capable |= channel == 1 and integer(ADDRESSING_MODE, 1) == 0
                capable |= any(
                    channel in e.groups and e.device_type in (8, 255) for e in ecgs
                )
            else:
                capable |= ecgs[channel - 33].device_type in (8, 255)
            result[CHANNEL_COLOUR_ENABLED_BASE + channel] = str(
                int(
                    bool(
                        integer(TW_ENABLED)
                        and integer(channel_parameter(channel, CHANNEL_ENABLED))
                        and capable
                    )
                )
            )
    if changed & ({EFFECT_OBJECT_DISABLED, TW_ENABLED} | effect_flags):
        effects = (
            int(
                result.get(
                    EFFECT_OBJECT_DISABLED, str(integer(EFFECT_OBJECT_DISABLED, 1))
                )
            )
            != 1
        )
        result[EFFECT_IMAGE_ENABLED] = str(int(effects))
        result[EFFECT_COLOUR_IMAGE_ENABLED] = str(
            int(effects and bool(integer(TW_ENABLED)))
        )
    result.update(
        brightness_limit_edits(dict(values) | result, changed, profile=profile)
    )
    result.update(colour_limit_edits(dict(values) | result, changed, profile=profile))
    return result


def brightness_limit_edits(
    values: Mapping[int, str],
    changed: set[int],
    *,
    profile: GiraGatewayProfile = GIRA_TW,
) -> dict[int, str]:
    """Clamp channel, scene and effect levels when a channel's limits change."""
    limits: dict[int, tuple[int, int]] = {}
    result: dict[int, str] = {}
    for channel in range(1, MAX_GROUPS + MAX_ECG + 1):
        low = channel_parameter(channel, CHANNEL_MIN_BRIGHTNESS)
        high = channel_parameter(channel, CHANNEL_MAX_BRIGHTNESS)
        if changed.intersection((low, high)):
            limits[channel] = (int(values.get(low, "1")), int(values.get(high, "173")))

    def clamp(channel: int, value: int, sentinels: tuple[int, ...] = ()) -> int:
        if channel not in limits or value in sentinels:
            return value
        low, high = limits[channel]
        return max(low, min(high, value))

    for channel in limits:
        for offset in CHANNEL_BRIGHTNESS_VALUES:
            number = channel_parameter(channel, offset)
            if number in values:
                result[number] = str(clamp(channel, int(values[number])))
        for scene in range(1, MAX_SCENES + 1):
            number = scene_parameter(scene, channel)
            if number in values:
                result[number] = str(clamp(channel, int(values[number]), (254,)))
    if not limits:
        return result
    effects: dict[int, Sequence[GiraGatewayEffectStep]] = {}
    for effect in range(1, MAX_EFFECTS + 1):
        before = read_effect(values, effect, profile=profile)
        after = tuple(
            replace(
                step,
                values=tuple(
                    replace(
                        value,
                        brightness=clamp(value.channel, value.brightness, (254, 255)),
                    )
                    for value in step.values
                ),
            )
            for step in before
        )
        if before != after:
            effects[effect] = after
    if effects:
        result.update(set_effects(values, effects, profile=profile))
        for effect in effects:
            result[EFFECT_ENABLED_BASE + effect] = values.get(
                EFFECT_ENABLED_BASE + effect, "0"
            )
        result[EFFECT_OBJECT_DISABLED] = values.get(EFFECT_OBJECT_DISABLED, "1")
    return {n: v for n, v in result.items() if values.get(n) != v}


def colour_limit_edits(
    values: Mapping[int, str],
    changed: set[int],
    *,
    profile: GiraGatewayProfile = GIRA_TW,
) -> dict[int, str]:
    """Apply changed channel limits to its stored values, scenes and effect steps."""
    limits: dict[int, tuple[int, int]] = {}
    result: dict[int, str] = {}
    for channel in range(1, MAX_GROUPS + MAX_ECG + 1):
        low = colour_parameter(channel, COLOUR_MINIMUM)
        high = colour_parameter(channel, COLOUR_MAXIMUM)
        if not changed.intersection((low, high)):
            continue
        limits[channel] = (int(values.get(low, "1000")), int(values.get(high, "10000")))

    def clamp(channel: int, value: int) -> int:
        if value in (0, RETAIN_COLOUR) or channel not in limits:
            return value
        low, high = limits[channel]
        return max(low, min(high, value))

    for channel in limits:
        parameters = [
            colour_parameter(channel, n)
            for n in (
                COLOUR_SWITCH_ON,
                COLOUR_EMERGENCY,
                COLOUR_AFTER_DOWNLOAD,
                COLOUR_BUS_FAILURE,
                COLOUR_BUS_RETURN,
            )
        ]
        parameters.extend(
            scene_parameter(scene, channel, colour=True)
            for scene in range(1, MAX_SCENES + 1)
        )
        for number in parameters:
            if number in values:
                result[number] = str(clamp(channel, int(values[number])))
    if not limits:
        return result
    effects: dict[int, Sequence[GiraGatewayEffectStep]] = {}
    for effect in range(1, MAX_EFFECTS + 1):
        before = read_effect(values, effect, profile=profile)
        after = tuple(
            replace(
                step,
                values=tuple(
                    replace(value, kelvin=clamp(value.channel, value.kelvin))
                    for value in step.values
                ),
            )
            for step in before
        )
        if before != after:
            effects[effect] = after
    if effects:
        result.update(set_effects(values, effects, profile=profile))
        for effect in effects:
            result[EFFECT_ENABLED_BASE + effect] = values.get(
                EFFECT_ENABLED_BASE + effect, "0"
            )
        result[EFFECT_OBJECT_DISABLED] = values.get(EFFECT_OBJECT_DISABLED, "1")
    return {n: v for n, v in result.items() if values.get(n) != v}
