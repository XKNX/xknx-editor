"""Parameter sets of the DALI devices, their value texts and the group and scene views."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cache

from xknxeditor.dali.beg.blob import (
    DEFAULT_SCENES,
    SCENE_COUNT,
    DaliDevice,
    ParameterRow,
    SceneItem,
    table_has_extras,
)
from xknxeditor.dali.beg.catalog import ParameterDefinition
from xknxeditor.dali.beg.data.device_types import DEVICE_TYPES
from xknxeditor.dali.beg.data.parameters import PARAMETERS
from xknxeditor.dali.beg.texts import DEVICE_NAME_KEYS, Translate, text

MASK = 101
"""Scene level (and level parameter value) that means "not set"."""
BROADCAST = 16
"""Target group value that means broadcast (no group)."""

PB_TYPES = frozenset({19, 24, 102, 132, 133, 134, 135, 136})
SBA_TYPES = frozenset({25, 26})
# Instance type -> parameter category of its copies.
INSTANCE_CATEGORIES: dict[int, int] = {
    1: 205,
    2: 206,
    3: 202,
    4: 203,
    5: 207,
    327: 204,
    330: 208,
    337: 209,
}

_BLE_PART_NUMBER = 92732


def is_light(device_type: int) -> bool:
    """Whether the device is a lamp (control gear of types 0 to 10)."""
    return device_type <= 10


def is_colour(device_type: int) -> bool:
    """Whether the device is a colour control lamp (type 8)."""
    return device_type == 8


def is_pb(device_type: int) -> bool:
    """Whether the device is a push-button coupler."""
    return device_type in PB_TYPES


def is_sba(device_type: int) -> bool:
    """Whether the device is a blind actuator."""
    return device_type in SBA_TYPES


@cache
def _by_category() -> dict[int, tuple[ParameterDefinition, ...]]:
    found: dict[int, list[ParameterDefinition]] = {}
    for definition in PARAMETERS:
        found.setdefault(definition.category, []).append(definition)
    return {category: tuple(rows) for category, rows in found.items()}


@dataclass(frozen=True, slots=True)
class DeviceProfile:
    """What the device type table says about a device."""

    device_type: int
    name: str
    instance_info: str
    parameter_rule: str
    channels: int


def device_profile(
    device_type: int, part_number: int = 0, translate: Translate | None = None
) -> DeviceProfile:
    """The table entry of a device: the last row of its type, unless a row with its
    part number exists, which wins (and may change the device type)."""
    unknown = DeviceProfile(device_type, text("LNG_UNKNOWN", translate), "", "", 0)
    if device_type >= 255:
        return unknown
    by_type = [entry for entry in DEVICE_TYPES if entry.device_type == device_type]
    base = unknown
    if by_type:
        entry = by_type[-1]
        key = DEVICE_NAME_KEYS.get(entry.display_name)
        name = text(key, translate) if key else entry.display_name
        base = DeviceProfile(
            device_type,
            name,
            entry.instance_info,
            entry.parameter_type,
            entry.channels,
        )
    if part_number == 0:
        return base
    for entry in DEVICE_TYPES:
        if entry.part_number != part_number:
            continue
        new_type = device_type
        if part_number != _BLE_PART_NUMBER:
            new_type = entry.device_type
        rule = base.parameter_rule
        if new_type not in (19, 24) or entry.device_type == new_type:
            rule = entry.parameter_type
        return DeviceProfile(
            new_type,
            entry.product_name,
            entry.instance_info,
            rule,
            entry.channels,
        )
    return base


def parameter_categories(rule: str, major: int, minor: int) -> tuple[int, ...]:
    """The parameter categories of a ``version=categories;`` rule for a firmware
    version: the last entry whose version (major * 10 + minor) is reached, or matched
    exactly when written with a minus sign."""
    version = major * 10 + minor
    for part in reversed(rule.split(";")):
        if "=" not in part:
            continue
        key, values = part.split("=")[:2]
        exact = "-" in key
        try:
            wanted = int(key.replace("-", ""))
        except ValueError:
            wanted = 0
        if version == wanted if exact else version >= wanted:
            return tuple(_category(value) for value in values.split(","))
    return ()


def _category(value: str) -> int:
    try:
        return int(value)
    except ValueError:
        return 255


def instance_types(instance_type: str) -> tuple[tuple[int, int], ...]:
    """The (instance number, instance type) pairs of ``n=type,`` (the part after the
    last comma is ignored)."""
    if "," not in instance_type:
        return ()
    found: dict[int, int] = {}
    for part in instance_type.split(",")[:-1]:
        bits = part.split("=")
        try:
            found[int(bits[0])] = int(bits[1])
        except (ValueError, IndexError):
            continue
    return tuple(found.items())


def parameter_definitions(
    device_type: int,
    part_number: int = 0,
    major: int = 0,
    minor: int = 0,
    instance_type: str | None = None,
) -> tuple[ParameterDefinition, ...]:
    """The parameters of a device in the order of the app's parameter list.

    Categories are merged in rule order; a key defined again keeps its position and
    takes the later definition. ``instance_type`` defaults to the table's instance
    info; its instances add copies of their category, named with the instance number.
    Devices with instances list each category by id, which the app ends up doing
    after building the instance copies.
    """
    profile = device_profile(device_type, part_number)
    instances = instance_types(
        profile.instance_info if instance_type is None else instance_type
    )
    by_id = any(kind in INSTANCE_CATEGORIES for _, kind in instances)
    categories = _by_category()
    merged: dict[str, ParameterDefinition] = {}
    rule = parameter_categories(profile.parameter_rule, major, minor)
    for category in rule:
        rows = categories.get(category, ())
        for definition in sorted(rows, key=lambda d: d.id) if by_id else rows:
            merged[definition.key] = definition
    for number, kind in instances:
        category = INSTANCE_CATEGORIES.get(kind)
        if category is None:
            continue
        for definition in sorted(categories.get(category, ()), key=lambda d: d.id):
            copy = replace(
                definition,
                name=f"{definition.name}{number}",
                section=f"{definition.section}{number}",
                instance=number,
            )
            merged[copy.key] = copy
    return tuple(merged.values())


def device_definitions(device: DaliDevice) -> tuple[ParameterDefinition, ...]:
    """The parameters of ``device``."""
    return parameter_definitions(
        device.device_type,
        device.part_number,
        device.major_version,
        device.minor_version,
        device.instance_type or None,
    )


# --- value texts ---------------------------------------------------------------


def _number(value: float) -> str:
    return f"{value:.15g}"


def value_text(
    definition: ParameterDefinition, value: int, translate: Translate | None = None
) -> str:
    """The text the app shows (and stores as ``valueStr``) for a value; numbers use
    a decimal point."""
    if value >= 1 << 31:
        value -= 1 << 32
    name = definition.name
    off = text("LNG_PARAM_DISABLE", translate)
    simple = _special_text(name, value, off)
    if simple is not None:
        return simple
    choices = definition.choices
    if choices is not None and "LNG_PARAM_INSTANCE_FILTER" in name:
        parts: list[str] = []
        for index, choice in enumerate(choices[:5]):
            state = "Enable" if value & (1 << index) else off
            parts.append(f"{text(choice.text, translate)}: {state};")
        return "".join(parts)
    if definition.ui_type == "TIME_SECONDS":
        seconds = value % 3600
        return f"{value // 3600}:{seconds // 60}:{seconds % 60}"
    if choices is not None:
        if definition.ui_type == "MULTI_CHOICE":
            if name == "LNG_PARAM_INSTANCE_GROUP":
                bits = [str(bit) for bit in range(32) if value & (1 << bit)]
            else:
                bits = [
                    text(choice.text, translate)
                    for index, choice in enumerate(choices)
                    if value & (1 << index)
                ]
            return ",".join(bits) if bits else "*"
        found = next((choice for choice in choices if choice.id == value), None)
        if found is None:
            return "" if "LNG_PARAM_MOTION_SENSITIVITY" in name else f"{value}%"
        return text(found.text, translate)
    unit = definition.unit
    if unit == "-":
        return "0%" if value == 0 else f"-{value}%"
    if "LNG_PARAM_SCENE_" in name and value in (MASK, 255):
        return text("LNG_PARAM_DEACTIVE", translate)
    return f"{value}{unit}"


def _special_text(name: str, value: int, off: str) -> str | None:
    if name == "LNG_PARAM_ERRORHOLD":
        return off if value == 255 else f"{value * 10}s"
    if name in ("LNG_PARAM_FTDELAY", "LNG_PARAM_DTDELAY"):
        return f"{value * 15}min"
    if name == "LNG_PARAM_FTINTERVAL":
        return off if value == 0 else f"{value}day"
    if name == "LNG_PARAM_DTINTERVAL":
        return off if value == 0 else f"{value}week"
    if name == "LNG_PARAM_TESTTIMEOUT":
        return "15min" if value == 0 else f"{value}day"
    if name == "LNG_PARAM_PROLONGTIME":
        return f"{_number(value * 0.5)}min"
    if "LNG_PARAM_INSTANCE_REPORT_TIME" in name:
        return off if value == 0 else f"{value}s"
    if (
        "LNG_PARAM_INSTANCE_VALUE_REPORT_TIME" in name
        or "LNG_PARAM_INSTANCE_ALARM_REPORT_TIME" in name
    ):
        return off if value == 0 else f"{value * 5}s"
    if (
        "LNG_PARAM_INSTANCE_DEAD_TIME" in name
        or "LNG_PARAM_INSTANCE_VALUE_DEAD_TIME" in name
    ):
        return off if value == 0 else f"{value * 50}ms"
    if "LNG_PARAM_INSTANCE_HOLD_TIME" in name:
        return "1s" if value == 0 else f"{value * 10}s"
    if "LNG_PARAM_INSTANCE_CHANGE_THRESHOLD" in name:
        return off if value == 0 else f"{_number(value * 0.1)}\u2103"
    if "LNG_PARAM_INSTANCE_DOUBLE_TIME" in name:
        return off if value == 0 else f"{value * 20}ms"
    if (
        "LNG_PARAM_INSTANCE_REPEAT_TIME" in name
        or "LNG_PARAM_INSTANCE_SHORT_TIME" in name
    ):
        return f"{value * 20}ms"
    if name == "LNG_PARAM_REFLECTION_FACTOR_1105":
        return _number(value * 0.01)
    if name == "LNG_PARAM_REFLECTION_FACTOR":
        if value <= 4:
            return f"{1.0 / (value + 1):.2f}"
        if 101 <= value <= 200:
            return f"{(value - 100) / 100.0:.2f}"
        return ""
    if name == "LNG_PARAM_FASTFADETIME":
        return off if value == 0 else f"{_number(value * 0.025)}s"
    return None


def validate(definition: ParameterDefinition, value: int) -> str | None:
    """Why ``value`` is not valid for the parameter, or None when it is."""
    choices = definition.choices
    if definition.ui_type in ("RADIO", "RADIO_G") and choices:
        if all(choice.id != value for choice in choices):
            allowed = ", ".join(str(choice.id) for choice in choices)
            return f"{value} is not one of {allowed}"
        return None
    if definition.ui_type == "SWITCH_PCT" and value == MASK:
        return None
    if not definition.minimum <= value <= definition.maximum:
        return f"{value} is outside {definition.minimum}..{definition.maximum}"
    return None


# --- rows ------------------------------------------------------------------------


def default_row(definition: ParameterDefinition) -> ParameterRow:
    """The row of a parameter at its default value."""
    return ParameterRow(
        definition.section,
        definition.name,
        definition.default,
        value_text=value_text(definition, definition.default),
    )


def _extras_apply(device_type: int, row: ParameterRow) -> bool:
    if not is_colour(device_type) and not is_sba(device_type):
        return False
    return (
        "LNG_PARAM_SCENE_" in row.name
        or "LNG_PARAM_SBA" in row.section
        or row.name in ("LNG_PARAM_POWERON_LEVEL", "LNG_PARAM_SYSFAIL_LEVEL")
    )


# Stored rows the app does not load, and an older name of a parameter.
_NOT_LOADED = frozenset({"LNG_PARAM_INSTANCE_TYPE", "LNG_PARAM_INSTANCE_NUMBER"})
_OLD_BRIGHTNESS = "LNG_PARAM_SET_VALUE_BRIGHTNESS1"

_MOTION_REPORT = "LNG_PARAM_MOTION_PARAMETERS0LNG_PARAM_INSTANCE_REPORT_TIME0"
_MOTION_TARGETS = (
    "LNG_PARAM_ADVANCED1_PARAMETERSLNG_PARAM_MOTION_REPORT_TIME",
    "LNG_PARAM_COMMON_PARAMETERSLNG_PARAM_MOTION_REPORT_TIME",
)


def apply_stored_rows(
    device_type: int,
    rows: dict[str, ParameterRow],
    stored: Iterable[ParameterRow],
    extras: bool,
) -> None:
    """Writes stored table rows over ``rows`` as the app loads a table: only rows of
    known parameters, colour and blind values only for scene and level rows of colour
    lamps and blind actuators (``extras``: the table has those columns)."""
    for row in stored:
        if row.name in _NOT_LOADED:
            continue
        name = row.name
        if name == _OLD_BRIGHTNESS:
            name = "LNG_PARAM_SET_VALUE_BRIGHTNESS"
        key = row.section + name
        current = rows.get(key)
        if current is None:
            continue
        loaded = replace(current, value=row.value)
        if _extras_apply(device_type, loaded):
            if extras:
                loaded = replace(
                    loaded,
                    tc_value=row.tc_value,
                    rgb_value=row.rgb_value,
                    w_value=row.w_value,
                    scene_active=row.scene_active,
                    blind_value=row.blind_value,
                    slat_value=row.slat_value,
                )
                if is_sba(device_type) and "LNG_PARAM_SCENE_" in name:
                    loaded = replace(loaded, value=row.blind_value)
            else:
                loaded = replace(
                    loaded,
                    tc_value=4000,
                    rgb_value=0,
                    w_value=254,
                    scene_active=0,
                    blind_value=0,
                    slat_value=0,
                )
        rows[key] = loaded
    motion = rows.get(_MOTION_REPORT)
    if motion is not None:
        target = next((key for key in _MOTION_TARGETS if key in rows), None)
        if target is not None:
            rows[target] = replace(rows[target], value=motion.value)


_CHANNEL = "LNG_PARAM_ENABLE_CH1"
_OPERATING_MODE = "LNG_PARAM_MASTER_OPERATING_MODE"
# The value of the channel switch that turns channel 1 off; any other value is on.
_CHANNEL_OFF = 3
# Parameters the app keeps equal: editing one sets the other in the same section.
_MIRRORED = {_CHANNEL: _OPERATING_MODE, _OPERATING_MODE: _CHANNEL}


def shown_value(definition: ParameterDefinition, value: int) -> int:
    """The value the app shows and selects for a stored one. Channel 1 of a sensor stores
    its operating mode (0 to 2) while it is on, and shows that as on (0)."""
    if definition.name == _CHANNEL and value != _CHANNEL_OFF:
        return 0
    return value


def parameter_enabled(key: str, rows: Mapping[str, ParameterRow]) -> bool:
    """Whether the app lets the parameter be changed: the operating mode not while
    channel 1 is off."""
    row = rows.get(key)
    if row is None or row.name != _OPERATING_MODE:
        return True
    channel = rows.get(row.section + _CHANNEL)
    return channel is None or channel.value != _CHANNEL_OFF


def linked_keys(key: str, rows: Mapping[str, ParameterRow]) -> tuple[str, ...]:
    """The parameters the app sets to the same value when ``key`` is edited."""
    row = rows.get(key)
    if row is None:
        return ()
    if key == _MOTION_REPORT:
        return tuple(target for target in _MOTION_TARGETS if target in rows)
    if row.name == "LNG_PARAM_MOTION_REPORT_TIME":
        return (_MOTION_REPORT,) if _MOTION_REPORT in rows else ()
    partner = _MIRRORED.get(row.name)
    if partner is not None and row.section + partner in rows:
        return (row.section + partner,)
    return ()


def _key_of(rows: Mapping[str, ParameterRow], name: str) -> str | None:
    return next((key for key, row in rows.items() if row.name == name), None)


def apply_light_limits(rows: dict[str, ParameterRow]) -> tuple[int, int, int]:
    """Keeps a lamp's minimum level at most its maximum level and its warm colour
    temperature limit at most the cool one, as the app does after an edit. Returns
    the minimum level and the colour temperature range (warm, cool) of the device."""
    limits: list[int] = []
    for low_name, high_name, low_default, high_default in (
        ("LNG_PARAM_MIN_LEVEL", "LNG_PARAM_MAX_LEVEL", 0, 0),
        ("LNG_PARAM_PHYSICAL_WARM_COLOR", "LNG_PARAM_PHYSICAL_WHITE_COLOR", 2700, 6535),
    ):
        low_key, high_key = _key_of(rows, low_name), _key_of(rows, high_name)
        low = rows[low_key].value if low_key else low_default
        high = rows[high_key].value if high_key else high_default
        if low > high:
            low = high
            if low_key:
                rows[low_key] = replace(rows[low_key], value=low)
        limits.extend((low, high))
    return limits[0], limits[2], limits[3]


def loaded_rows(device: DaliDevice) -> dict[str, ParameterRow]:
    """The parameters of ``device`` as the app holds them after loading it: the
    defaults of its parameter set with the stored rows written over them, keyed and
    ordered as the parameter list."""
    rows = {
        definition.key: default_row(definition)
        for definition in device_definitions(device)
    }
    if device.parameters:
        raw = device.fields.get("parameters")
        extras = table_has_extras(raw if isinstance(raw, str) else None)
        apply_stored_rows(device.device_type, rows, device.parameters, extras)
    return rows


NO_TEMPERATURE = (0, 15)
"""Colour temperatures a scene parameter stores for a scene without one."""


def scene_key(number: int) -> str:
    """The key of a lamp's scene level parameter."""
    return f"LNG_PARAM_SCENELNG_PARAM_SCENE_{number}"


def _rgb_text(rgb: int) -> str:
    return f"#FF{rgb & 0xFF:02X}{rgb >> 8 & 0xFF:02X}{rgb >> 16 & 0xFF:02X}"


def _rgb_value(colour: str) -> int:
    try:
        argb = int(colour.removeprefix("#"), 16)
    except ValueError:
        argb = 0
    parts = [(argb >> shift) & 0xFF for shift in (16, 8, 0)]
    red, green, blue = (254 if part == 255 else part for part in parts)
    return red | green << 8 | blue << 16


def scene_items(
    device_type: int,
    rows: Mapping[str, ParameterRow],
    base: Sequence[SceneItem] = DEFAULT_SCENES,
) -> tuple[SceneItem, ...]:
    """The scene list of a lamp from its scene parameters (a level of 101 or 255 is
    no scene); other fields keep their values in ``base``."""
    if not is_light(device_type):
        return tuple(base)
    items = list(base) + list(DEFAULT_SCENES[len(base) :])
    for number in range(SCENE_COUNT):
        row = rows.get(scene_key(number))
        item = replace(items[number], active=False)
        if row is not None and row.value not in (MASK, 255):
            item = replace(item, active=True, value=row.value)
            if is_colour(device_type):
                tc = row.tc_value or 0
                item = replace(
                    item,
                    tc_enabled=tc not in NO_TEMPERATURE,
                    tc_value=4000 if tc in NO_TEMPERATURE else tc,
                    rgb_value=_rgb_text(row.rgb_value),
                    w_value=row.w_value,
                )
        items[number] = item
    return tuple(items)


def apply_scene_items(
    device_type: int, rows: dict[str, ParameterRow], items: Sequence[SceneItem]
) -> None:
    """Writes a lamp's scene list into its scene parameters (no scene is 101)."""
    if not is_light(device_type):
        return
    for number, item in enumerate(items[:SCENE_COUNT]):
        key = scene_key(number)
        row = rows.get(key)
        if row is None:
            continue
        if not item.active:
            rows[key] = replace(row, value=MASK)
            continue
        row = replace(row, value=item.value)
        if is_colour(device_type):
            row = replace(
                row,
                tc_value=item.tc_value if item.tc_enabled else None,
                rgb_value=_rgb_value(item.rgb_value),
                w_value=item.w_value,
            )
        rows[key] = row


def reset_out_of_range(device: DaliDevice, rows: dict[str, ParameterRow]) -> None:
    """Sets visible parameters whose value is outside their range back to the
    default (the level after power on and system failure of colour lamps may hold
    any value)."""
    for definition in device_definitions(device):
        row = rows.get(definition.key)
        if row is None or not definition.dca:
            continue
        if (
            definition.instance is None
            and is_colour(device.device_type)
            and row.name in ("LNG_PARAM_POWERON_LEVEL", "LNG_PARAM_SYSFAIL_LEVEL")
        ):
            continue
        if not definition.minimum <= row.value <= definition.maximum:
            rows[definition.key] = replace(row, value=definition.default)


def refresh_scene_flags(device: DaliDevice, rows: dict[str, ParameterRow]) -> None:
    """Sets the scene flag of each visible level that can be switched off to whether
    it is on (101 and 255 are off), as the app does when it shows a device. Blind
    actuators keep their flags, which their scene list sets."""
    if is_sba(device.device_type):
        return
    for definition in device_definitions(device):
        row = rows.get(definition.key)
        if row is not None and definition.dca and definition.ui_type == "SWITCH_PCT":
            active = int(row.value not in (MASK, 255))
            rows[definition.key] = replace(row, scene_active=active)


def opened_rows(device: DaliDevice) -> dict[str, ParameterRow]:
    """The parameters as the app holds them once the device is opened for editing:
    the scene parameters of a lamp go through its scene list, out-of-range values
    fall back to the default and the scene flags follow the levels."""
    rows = loaded_rows(device)
    apply_scene_items(device.device_type, rows, scene_items(device.device_type, rows))
    reset_out_of_range(device, rows)
    refresh_scene_flags(device, rows)
    return rows


def numeric_part(name: str) -> int:
    """The first number in a name, or -1."""
    found = re.search(r"\d+", name)
    return int(found.group()) if found else -1


def _section_key(section: str) -> tuple[tuple[int, str], ...]:
    # Punctuation sorts before digits, digits before letters.
    return tuple(
        (2 if char.isalpha() else 1 if char.isdigit() else 0, char.upper())
        for char in section
    )


def table_order(rows: Iterable[ParameterRow]) -> tuple[ParameterRow, ...]:
    """The rows in the order the app writes its table: by section, then by the
    first number in the name, keeping the list order otherwise."""
    return tuple(
        sorted(
            rows, key=lambda row: (_section_key(row.section), numeric_part(row.name))
        )
    )


def table_rows(
    device: DaliDevice, rows: Mapping[str, ParameterRow]
) -> tuple[ParameterRow, ...]:
    """The table to store for ``rows``: in table order, each row with its value text;
    a row equal to the stored one keeps the stored text. Stored rows of parameters that
    are not known here (another version of the app may have them) stay."""
    definitions = {
        definition.key: definition for definition in device_definitions(device)
    }
    stored = {row.key: row for row in device.parameters or ()}
    out: list[ParameterRow] = []
    for key, row in rows.items():
        before = stored.get(key)
        if before is not None and replace(before, value_text="") == replace(
            row, value_text=""
        ):
            out.append(before)
        else:
            out.append(replace(row, value_text=value_text(definitions[key], row.value)))
    out.extend(
        row
        for key, row in stored.items()
        if key not in rows
        and row.name not in _NOT_LOADED
        and row.name != _OLD_BRIGHTNESS
    )
    return table_order(out)


# --- groups and scenes -----------------------------------------------------------


def _group_key(group: int) -> str:
    return f"LNG_PARAM_GROUPLNG_PARAM_GROUP_{group}"


TARGET_GROUP_KEY = "LNG_PARAM_COMMON_PARAMETERSLNG_PARAM_TARGET_GROUP"


def pb_target_key(channel: int) -> str:
    """The key of a push-button channel's target (channels count from 1)."""
    return f"LNG_PARAM_PB{channel}LNG_PARAM_TARGET_ADDRESS"


def device_groups(device: DaliDevice) -> tuple[int, ...]:
    """The DALI groups (0 to 15) the device is in or sends to."""
    rows = loaded_rows(device)
    if is_light(device.device_type):
        return tuple(
            group
            for group in range(16)
            if (row := rows.get(_group_key(group))) is not None and row.value == 1
        )
    if is_pb(device.device_type):
        found = {
            row.value
            for channel in range(1, device.channels + 1)
            if (row := rows.get(pb_target_key(channel))) is not None and row.value < 16
        }
        return tuple(sorted(found))
    row = rows.get(TARGET_GROUP_KEY)
    return (row.value,) if row is not None and row.value < 16 else ()


def device_scenes(device: DaliDevice) -> dict[int, int]:
    """Scene number -> level of the scenes a lamp takes part in."""
    rows = loaded_rows(device)
    found: dict[int, int] = {}
    if not is_light(device.device_type):
        return found
    for number in range(SCENE_COUNT):
        row = rows.get(scene_key(number))
        if row is not None and row.value not in (MASK, 255):
            found[number] = row.value
    return found


def group_text(device: DaliDevice, rows: Mapping[str, ParameterRow]) -> str:
    """The group summary the app stores in ``group_str``."""
    device_type = device.device_type
    if device_type <= 10:
        return ",".join(
            str(group)
            for group in range(16)
            if (row := rows.get(_group_key(group))) is not None and row.value == 1
        )
    if is_pb(device_type):
        parts: list[str] = []
        for channel in range(1, device.channels + 1):
            row = rows.get(pb_target_key(channel))
            if row is not None:
                parts.append(f"{row.value if row.value < 16 else 'BC'};")
        return "".join(parts)
    if device_type > 100:
        row = rows.get(TARGET_GROUP_KEY)
        return str(row.value) if row is not None and row.value < 16 else "BC"
    return ""


def scene_text(device: DaliDevice, active: Iterable[int]) -> str:
    """The scene summary the app stores in ``scene_str``."""
    if not is_light(device.device_type):
        return "*"
    listed = [str(number) for number in active]
    return ",".join(listed) if listed else "*"


def group_word(device: DaliDevice) -> int:
    """The group information the gateway gets in the device-number table: the group
    bits of a lamp, the target group of a control device (16 is broadcast), and for
    a push-button coupler the target of its last channel, as the app sends it; 0 when
    the device has no such parameter."""
    rows = loaded_rows(device)
    if is_light(device.device_type):
        word = 0
        for group in range(16):
            row = rows.get(_group_key(group))
            if row is not None and row.value == 1:
                word |= 1 << group
        return word
    if is_pb(device.device_type):
        value = 0
        for channel in range(1, device.channels + 1):
            row = rows.get(pb_target_key(channel))
            if row is not None:
                value = row.value
        return value
    row = rows.get(TARGET_GROUP_KEY)
    return row.value if row is not None else 0
