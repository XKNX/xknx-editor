"""Read and edit Siemens DALI-2 (N 141/14, N 141/32) channel assignment parameters."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, cast

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.dali.profiles import siemens_dali2_line_count

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI

BLOB_NAME = "Dali2DcaBinaryData"

AssignmentKind = Literal["ecg", "brightness", "presence", "key"]
SensorKind = Literal["brightness", "presence", "key"]
AssignmentAction = Literal[
    "assign_ecg", "unassign_ecg", "assign_sensor", "unassign_sensor"
]

SENSOR_KINDS: tuple[SensorKind, ...] = ("brightness", "presence", "key")
ALL_KINDS: tuple[AssignmentKind, ...] = ("ecg", "brightness", "presence", "key")

_PREFIX_BY_KIND: dict[AssignmentKind, str] = {
    "ecg": "Ecg",
    "brightness": "BSens",
    "presence": "PSens",
    "key": "Key",
}
_INSTANCE_TYPE_BY_KIND: dict[SensorKind, int] = {
    "brightness": 4,
    "presence": 3,
    "key": 1,
}
_KIND_BY_INSTANCE_TYPE: dict[int, SensorKind] = {
    4: "brightness",
    3: "presence",
    1: "key",
}
_COUNT_PARAM_BY_KIND: dict[AssignmentKind, str] = {
    "ecg": "ChannelCount",
    "brightness": "BrightnessSensCount",
    "presence": "PresenceSensCount",
    "key": "KeyPairCount",
}
_UNASSIGNED_BYTE = 255
_UNASSIGNED_RND = 0xFFFFFF
_MAX_SLOTS = 64
_MODULE_INSTANCE_RE = re.compile(r"_MD-(\d+)_M-(\d+)_MI-(\d+)_")


@dataclass(frozen=True)
class EcgAssignment:
    """One assigned control gear (ECG) mapping slot."""

    slot: int
    short_address: int
    random_address: int
    channel_idx: int
    channel: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot": self.slot,
            "short_address": self.short_address,
            "random_address": self.random_address,
            "random_address_hex": f"{self.random_address:06X}",
            "channel_idx": self.channel_idx,
            "channel": self.channel,
        }


@dataclass(frozen=True)
class SensorAssignment:
    """One assigned DALI-2 input instance mapping slot."""

    kind: SensorKind
    slot: int
    short_address: int
    instance_number: int
    random_address: int
    channel_idx: int
    channel: int | None
    resolution: int | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "kind": self.kind,
            "slot": self.slot,
            "short_address": self.short_address,
            "instance_number": self.instance_number,
            "random_address": self.random_address,
            "random_address_hex": f"{self.random_address:06X}",
            "channel_idx": self.channel_idx,
            "channel": self.channel,
        }
        if self.kind == "brightness":
            result["resolution"] = self.resolution
        return result


@dataclass(frozen=True)
class SavedFor[T: (EcgAssignment, SensorAssignment)]:
    """What the project has saved for a DALI device that was found."""

    # For this device at this short address.
    here: tuple[T, ...] = ()
    # For this device, but at the short address it had before.
    moved: tuple[T, ...] = ()
    # For another device, which had this short address before.
    other: tuple[T, ...] = ()

    @property
    def to_unassign(self) -> T | None:
        """The assignment to take away for this device: the one saved for its short address,
        whichever device that is for, else the one it was moved away from."""
        return next(iter((*self.here, *self.other, *self.moved)), None)


class SavedAssignments[T: (EcgAssignment, SensorAssignment)]:
    """Tells which of the ``saved`` assignments belong to the devices ``found`` on the line (short
    address: random address; none without a scan). A device keeps its random address when its
    short address changes. Where one of the two random addresses is missing, the short address
    alone decides."""

    def __init__(self, saved: Iterable[T], found: Mapping[int, int]) -> None:
        self._found = found
        self._by_short: dict[int, list[T]] = {}
        self._by_random: dict[int, list[T]] = {}
        for item in saved:
            self._by_short.setdefault(item.short_address, []).append(item)
            if has_random_address(item.random_address):
                self._by_random.setdefault(item.random_address, []).append(item)

    def at(self, short_address: int) -> SavedFor[T]:
        """What is saved for the device found at ``short_address``, or, where none was found, for
        the short address."""
        random = self._found.get(short_address, _UNASSIGNED_RND)
        known = has_random_address(random)
        here: list[T] = []
        other: list[T] = []
        for item in self._by_short.get(short_address, ()):
            fits = (
                not known
                or not has_random_address(item.random_address)
                or item.random_address == random
            )
            (here if fits else other).append(item)
        moved = [
            item
            for item in (self._by_random.get(random, ()) if known else ())
            if item.short_address != short_address
            # Two devices with the same random address: it is for the one at its short address.
            and self._found.get(item.short_address) != random
        ]
        return SavedFor(tuple(here), tuple(moved), tuple(other))


@dataclass(frozen=True)
class CachedEcg:
    """Cached control gear entry from ``Dali2DcaBinaryData`` (no random address stored)."""

    short_address: int
    min_dim_value: str
    types: tuple[int, ...]
    flags: int
    name: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "short_address": self.short_address,
            "min_dim_value": self.min_dim_value,
            "types": list(self.types),
            "flags": self.flags,
            "name": self.name,
        }


@dataclass(frozen=True)
class CachedSensorInstance:
    """One cached input device instance from ``Dali2DcaBinaryData``."""

    number: int
    type: int
    resolution: int
    linked_to_sensor_number: int
    name: str

    @property
    def kind(self) -> SensorKind | None:
        return _KIND_BY_INSTANCE_TYPE.get(self.type)

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "type": self.type,
            "kind": self.kind,
            "resolution": self.resolution,
            "linked_to_sensor_number": self.linked_to_sensor_number,
            "name": self.name,
        }


@dataclass(frozen=True)
class CachedSensor:
    """Cached input device from ``Dali2DcaBinaryData``."""

    short_address: int
    random_address: int
    flags: int
    version: int
    name: str
    instances: tuple[CachedSensorInstance, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "short_address": self.short_address,
            "random_address": self.random_address,
            "random_address_hex": f"{self.random_address:06X}",
            "flags": self.flags,
            "version": self.version,
            "name": self.name,
            "instances": [inst.to_dict() for inst in self.instances],
        }


@dataclass(frozen=True)
class ChannelInfo:
    """One enabled channel on a line."""

    channel: int
    label: str
    name: str

    def display(self) -> str:
        return f"{self.label} - {self.name}" if self.name else self.label

    def to_dict(self) -> dict[str, Any]:
        return {"channel": self.channel, "label": self.label, "name": self.name}


@dataclass(frozen=True)
class SiemensDali2LineAssignments:
    """All saved channel assignments and cached discovery metadata for one DALI-2 line."""

    line: int
    line_count: int
    line_config: int | None
    writable: bool
    writable_reason: str | None
    capacities: dict[AssignmentKind, int]
    active_counts: dict[AssignmentKind, int]
    ecgs: tuple[EcgAssignment, ...]
    brightness: tuple[SensorAssignment, ...]
    presence: tuple[SensorAssignment, ...]
    keys: tuple[SensorAssignment, ...]
    channels: dict[AssignmentKind, tuple[ChannelInfo, ...]]
    cached_ecgs: tuple[CachedEcg, ...]
    cached_sensors: tuple[CachedSensor, ...]

    def sensor_assignments(self, kind: SensorKind) -> tuple[SensorAssignment, ...]:
        if kind == "brightness":
            return self.brightness
        if kind == "presence":
            return self.presence
        return self.keys

    def to_dict(self, node_id: int | None = None) -> dict[str, Any]:
        result: dict[str, Any] = {}
        if node_id is not None:
            result["node_id"] = node_id
        result.update(
            {
                "line": self.line,
                "line_count": self.line_count,
                "line_config": self.line_config,
                "writable": self.writable,
                "writable_reason": self.writable_reason,
                "capacities": dict(self.capacities),
                "active_counts": dict(self.active_counts),
                "ecgs": [item.to_dict() for item in self.ecgs],
                "brightness": [item.to_dict() for item in self.brightness],
                "presence": [item.to_dict() for item in self.presence],
                "keys": [item.to_dict() for item in self.keys],
                "channels": {
                    kind: [ch.to_dict() for ch in items]
                    for kind, items in self.channels.items()
                },
                "cached_ecgs": [item.to_dict() for item in self.cached_ecgs],
                "cached_sensors": [item.to_dict() for item in self.cached_sensors],
            }
        )
        return result


@dataclass(frozen=True)
class _SlotRefs:
    slot: int
    short_address: str
    rnd: str
    channel_idx: str
    instance_number: str | None = None
    resolution: str | None = None


@dataclass(frozen=True)
class PlannedAssignmentEdit:
    """Validated parameter edits and optional updated ``Dali2DcaBinaryData`` blob."""

    edits: list[tuple[str, str]]
    binary_data: bytes | None


def _kind_label(kind: SensorKind) -> str:
    """The localized name of an input device kind, as the device list shows it."""
    return S.GIRA_DALI_INSTANCE_TYPES[_INSTANCE_TYPE_BY_KIND[kind]]


def has_random_address(random_address: int) -> bool:
    """Whether it tells one DALI device from the others: 0 and FFFFFF are none."""
    return 0 < random_address < _UNASSIGNED_RND


def sensor_kind_for_instance_type(instance_type: int) -> SensorKind | None:
    """Map a DALI-2 input instance type (1, 3, 4) to its Siemens mapping kind."""
    return _KIND_BY_INSTANCE_TYPE.get(instance_type)


def channel_label(line: int, kind: AssignmentKind, channel: int) -> str:
    """Human-readable Siemens channel label (e.g. 'A1', 'A BS 1', 'A PD 1', 'A PB 1-1')."""
    letter = "A" if line == 0 else "B"
    if kind == "ecg":
        return f"{letter}{channel}"
    if kind == "brightness":
        return f"{letter} BS {channel}"
    if kind == "presence":
        return f"{letter} PD {channel}"
    pair = (channel - 1) // 2 + 1
    key = (channel - 1) % 2 + 1
    return f"{letter} PB {pair}-{key}"


def _check_int(name: str, value: object, lo: int, hi: int) -> int:
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{name} must be an integer between {lo} and {hi}")
    return value


def _require_gateway(device: Device, line: int) -> tuple[DynamicUI, int]:
    app_id = device.app.id if device.app is not None else None
    count = siemens_dali2_line_count(app_id)
    if not count:
        raise ValueError("Device is not a supported Siemens DALI-2 gateway")
    _check_int("line", line, 0, count - 1)
    ui = device.dynamic_ui
    if ui is None:
        raise ValueError("Device has no loaded application parameters")
    return ui, count


def mapping_parameter_ref_ids(device: Device) -> set[str]:
    """All hidden Siemens DALI-2 physical mapping parameter ref IDs across every line."""
    app_id = device.app.id if device.app is not None else None
    count = siemens_dali2_line_count(app_id)
    if not count:
        return set()
    ui = device.dynamic_ui
    if ui is None:
        return set()
    refs: set[str] = set()
    for line in range(count):
        for kind in ALL_KINDS:
            for slot in _slot_refs(ui, line, kind):
                refs.add(slot.short_address)
                refs.add(slot.rnd)
                refs.add(slot.channel_idx)
                if slot.instance_number is not None:
                    refs.add(slot.instance_number)
                if slot.resolution is not None:
                    refs.add(slot.resolution)
    return refs


def _param_state(ui: DynamicUI, name: str) -> tuple[bool, int | None]:
    """Return ``(exists, parsed_int)`` so a corrupt value is never mistaken for an absent param."""
    ref = ui.find_parameter_ref("name", name)
    if ref is None:
        return False, None
    raw = ui.get_value(ref)
    if raw is None:
        return True, None
    try:
        return True, int(raw)
    except ValueError:
        return True, None


def _slot_refs(ui: DynamicUI, line: int, kind: AssignmentKind) -> list[_SlotRefs]:
    prefix = _PREFIX_BY_KIND[kind]
    is_sensor = kind != "ecg"
    has_resolution = kind == "brightness"
    slots: list[_SlotRefs] = []
    for index in range(_MAX_SLOTS):
        base = f"DaliLine.{line}.{prefix}Mapping.{index}."
        sa_ref = ui.find_parameter_ref("name", base + "ShortAddress")
        if sa_ref is None:
            break
        rnd_ref = ui.find_parameter_ref("name", base + "Rnd")
        ch_ref = ui.find_parameter_ref("name", base + "ChannelIdx")
        inst_ref = (
            ui.find_parameter_ref("name", base + "InstanceNumber")
            if is_sensor
            else None
        )
        res_ref = (
            ui.find_parameter_ref("name", base + "Resolution")
            if has_resolution
            else None
        )
        if rnd_ref is None or ch_ref is None:
            break
        if is_sensor and inst_ref is None:
            break
        if has_resolution and res_ref is None:
            break
        slots.append(
            _SlotRefs(
                slot=index,
                short_address=sa_ref,
                rnd=rnd_ref,
                channel_idx=ch_ref,
                instance_number=inst_ref,
                resolution=res_ref,
            )
        )
    return slots


def _slot_values(
    ui: DynamicUI, slot: _SlotRefs
) -> tuple[int, int, int, int | None, int | None]:
    def get_int(ref: str, default: int) -> int:
        raw = ui.get_value(ref)
        if raw is None:
            return default
        try:
            return int(raw)
        except ValueError:
            return default

    sa = get_int(slot.short_address, _UNASSIGNED_BYTE)
    rnd = get_int(slot.rnd, _UNASSIGNED_RND)
    ch = get_int(slot.channel_idx, _UNASSIGNED_BYTE)
    inst = (
        get_int(slot.instance_number, _UNASSIGNED_BYTE)
        if slot.instance_number is not None
        else None
    )
    res = (
        get_int(slot.resolution, _UNASSIGNED_BYTE)
        if slot.resolution is not None
        else None
    )
    return sa, rnd, ch, inst, res


def _is_slot_free(
    sa: int, rnd: int, ch: int, inst: int | None, res: int | None
) -> bool:
    if sa != _UNASSIGNED_BYTE or ch != _UNASSIGNED_BYTE:
        return False
    if rnd != _UNASSIGNED_RND:
        return False
    if inst is not None and inst != _UNASSIGNED_BYTE:
        return False
    return res is None or res == _UNASSIGNED_BYTE


def _channel_names(ui: DynamicUI, line: int) -> dict[AssignmentKind, dict[int, str]]:
    """Read configured channel names on line A from active module instances."""
    names: dict[AssignmentKind, dict[int, str]] = {kind: {} for kind in ALL_KINDS}
    if line != 0:
        return names
    # Line A module instances are M-1 (ECG), M-2 (Brightness), M-3 (Presence).
    targets: dict[tuple[str, str, str], AssignmentKind] = {
        ("1", "1", "Sw.0.ChName"): "ecg",
        ("2", "2", "BrightnessSens.0.ChName"): "brightness",
        ("3", "3", "Pir.0.ChName"): "presence",
    }
    for ref_id in ui.active_parameter_ref_ids():
        match = _MODULE_INSTANCE_RE.search(ref_id)
        if match is None:
            continue
        pname = ui.indexer.parameter_name(ui.local_ref_id(ref_id))
        if pname is None:
            continue
        kind = targets.get((match.group(1), match.group(2), pname))
        if kind is None:
            continue
        raw = ui.get_value(ref_id)
        if raw:
            text = raw.strip()
            if text:
                names[kind][int(match.group(3))] = text
    return names


def _parse_cached_blob(
    blob: bytes | None, line: int
) -> tuple[tuple[CachedEcg, ...], tuple[CachedSensor, ...]]:
    if not blob:
        return (), ()
    try:
        raw: object = json.loads(blob)
    except (UnicodeDecodeError, ValueError):
        return (), ()
    if not isinstance(raw, dict):
        return (), ()
    root = cast(dict[str, Any], raw)
    ecgs: list[CachedEcg] = []
    raw_ecgs = root.get(f"RuntimeDataEcgLine{line + 1}")
    if isinstance(raw_ecgs, dict):
        for key, entry in cast(dict[str, Any], raw_ecgs).items():
            if not isinstance(entry, dict):
                continue
            try:
                sa = int(key)
            except ValueError:
                continue
            if not 0 <= sa <= 63:
                continue
            row = cast(dict[str, Any], entry)
            raw_types = row.get("TypeOfEcgList")
            types = (
                tuple(int(t) for t in cast(list[object], raw_types) if type(t) is int)
                if isinstance(raw_types, list)
                else ()
            )
            raw_flags = row.get("SearchFlags", 0)
            flags = raw_flags if type(raw_flags) is int else 0
            ecgs.append(
                CachedEcg(
                    short_address=sa,
                    min_dim_value=str(row.get("MinDimmValue", "")),
                    types=types,
                    flags=flags,
                    name=str(row.get("EcgName", "")),
                )
            )
    ecgs.sort(key=lambda item: item.short_address)

    sensors: list[CachedSensor] = []
    raw_sensor_line = root.get(f"RuntimeDataSensorLine{line + 1}")
    if isinstance(raw_sensor_line, dict):
        found = cast(dict[str, Any], raw_sensor_line).get(
            "FoundSensorsWithInstancesSortedByShortAddress"
        )
        if isinstance(found, dict):
            for key, entry in cast(dict[str, Any], found).items():
                if not isinstance(entry, dict):
                    continue
                try:
                    sa = int(key)
                except ValueError:
                    continue
                if not 0 <= sa <= 63:
                    continue
                row = cast(dict[str, Any], entry)
                rnd = row.get("Random")
                if type(rnd) is not int or not 0 <= rnd <= 0xFFFFFF:
                    continue
                flags = row.get("SearchFlags", 0)
                version = row.get("Version", 0)
                instances: list[CachedSensorInstance] = []
                raw_instances = row.get("ListOfInstances")
                if isinstance(raw_instances, dict):
                    for inst_key, inst_entry in cast(
                        dict[str, Any], raw_instances
                    ).items():
                        if not isinstance(inst_entry, dict):
                            continue
                        inst = cast(dict[str, Any], inst_entry)
                        inst_num = inst.get("InstanceNumber")
                        if type(inst_num) is not int:
                            try:
                                inst_num = int(inst_key)
                            except ValueError:
                                continue
                        if not 0 <= inst_num <= 254:
                            continue
                        inst_type_obj = inst.get("InstanceType")
                        inst_type: object = (
                            cast(dict[str, Any], inst_type_obj).get("InstanceNumber")
                            if isinstance(inst_type_obj, dict)
                            else None
                        )
                        if type(inst_type) is not int or not 0 <= inst_type <= 255:
                            continue
                        res = inst.get("InstanceResolution", 0)
                        linked = inst.get("LinkedToSensorNumber", _UNASSIGNED_BYTE)
                        instances.append(
                            CachedSensorInstance(
                                number=inst_num,
                                type=inst_type,
                                resolution=res if type(res) is int else 0,
                                linked_to_sensor_number=(
                                    linked if type(linked) is int else _UNASSIGNED_BYTE
                                ),
                                name=str(inst.get("NameFromEts", "")),
                            )
                        )
                instances.sort(key=lambda item: item.number)
                sensors.append(
                    CachedSensor(
                        short_address=sa,
                        random_address=rnd,
                        flags=flags if type(flags) is int else 0,
                        version=version if type(version) is int else 0,
                        name=str(row.get("NameFromEts", "")),
                        instances=tuple(instances),
                    )
                )
    sensors.sort(key=lambda item: item.short_address)
    return tuple(ecgs), tuple(sensors)


def read_assignments(
    device: Device, line: int = 0, *, blob: bytes | None = None
) -> SiemensDali2LineAssignments:
    """Read current channel assignments, capacities, active counts and cached inventory."""
    ui, count = _require_gateway(device, line)
    line_config_exists, line_config = _param_state(ui, f"DaliLine.{line}.LineConfig")
    normal_bus = (not line_config_exists) or line_config == 1
    writable = line == 0
    writable_reason = None if writable else S.SIEMENS_DALI2_LINE2_READ_ONLY

    slots_by_kind: dict[AssignmentKind, list[_SlotRefs]] = {
        kind: _slot_refs(ui, line, kind) for kind in ALL_KINDS
    }
    capacities: dict[AssignmentKind, int] = {
        kind: len(slots) for kind, slots in slots_by_kind.items()
    }

    active_counts: dict[AssignmentKind, int] = {}
    for kind in ALL_KINDS:
        cap = capacities[kind]
        if cap == 0 or not normal_bus:
            active_counts[kind] = 0
            continue
        count_exists, raw_count = _param_state(
            ui, f"DaliLine.{line}.{_COUNT_PARAM_BY_KIND[kind]}"
        )
        if not count_exists:
            active_counts[kind] = cap
        elif raw_count is None:
            active_counts[kind] = 0
        elif kind == "key":
            max_pairs = cap // 2
            active_counts[kind] = raw_count * 2 if 0 <= raw_count <= max_pairs else 0
        else:
            active_counts[kind] = raw_count if 0 <= raw_count <= cap else 0

    ecgs: list[EcgAssignment] = []
    for slot in slots_by_kind["ecg"]:
        sa, rnd, ch, _, _ = _slot_values(ui, slot)
        if 0 <= sa <= 63 and ch != _UNASSIGNED_BYTE:
            channel = ch + 1 if line == 0 and 0 <= ch < capacities["ecg"] else None
            ecgs.append(
                EcgAssignment(
                    slot=slot.slot,
                    short_address=sa,
                    random_address=rnd,
                    channel_idx=ch,
                    channel=channel,
                )
            )
    ecgs.sort(key=lambda item: (item.short_address, item.slot))

    sensors_by_kind: dict[SensorKind, list[SensorAssignment]] = {
        kind: [] for kind in SENSOR_KINDS
    }
    for kind in SENSOR_KINDS:
        cap = capacities[kind]
        for slot in slots_by_kind[kind]:
            sa, rnd, ch, inst, res = _slot_values(ui, slot)
            if (
                0 <= sa <= 63
                and inst is not None
                and 0 <= inst <= 254
                and ch != _UNASSIGNED_BYTE
            ):
                channel = ch + 1 if line == 0 and 0 <= ch < cap else None
                sensors_by_kind[kind].append(
                    SensorAssignment(
                        kind=kind,
                        slot=slot.slot,
                        short_address=sa,
                        instance_number=inst,
                        random_address=rnd,
                        channel_idx=ch,
                        channel=channel,
                        resolution=res if kind == "brightness" else None,
                    )
                )
        sensors_by_kind[kind].sort(
            key=lambda item: (item.short_address, item.instance_number, item.slot)
        )

    names = _channel_names(ui, line)
    channels: dict[AssignmentKind, tuple[ChannelInfo, ...]] = {}
    for kind in ALL_KINDS:
        if line == 0:
            channels[kind] = tuple(
                ChannelInfo(
                    channel=ch,
                    label=channel_label(line, kind, ch),
                    name=names[kind].get(ch, ""),
                )
                for ch in range(1, active_counts[kind] + 1)
            )
        else:
            channels[kind] = ()

    cached_ecgs, cached_sensors = _parse_cached_blob(blob, line)
    return SiemensDali2LineAssignments(
        line=line,
        line_count=count,
        line_config=line_config,
        writable=writable,
        writable_reason=writable_reason,
        capacities=capacities,
        active_counts=active_counts,
        ecgs=tuple(ecgs),
        brightness=tuple(sensors_by_kind["brightness"]),
        presence=tuple(sensors_by_kind["presence"]),
        keys=tuple(sensors_by_kind["key"]),
        channels=channels,
        cached_ecgs=cached_ecgs,
        cached_sensors=cached_sensors,
    )


def has_assignments(device: Device) -> bool:
    """Whether a lamp or sensor is assigned on any DALI line of the gateway."""
    app_id = device.app.id if device.app is not None else None
    return any(
        state.ecgs or state.brightness or state.presence or state.keys
        for state in (
            read_assignments(device, line)
            for line in range(siemens_dali2_line_count(app_id))
        )
    )


def _diff_edits(ui: DynamicUI, target: dict[str, str]) -> list[tuple[str, str]]:
    return [
        (ref_id, value)
        for ref_id, value in target.items()
        if ui.get_value(ref_id) != value
    ]


def _sync_sensor_links_in_blob(
    blob: bytes | None,
    brightness: tuple[SensorAssignment, ...],
    presence: tuple[SensorAssignment, ...],
    keys: tuple[SensorAssignment, ...],
    *,
    managed_types: set[int],
) -> bytes | None:
    """Keep ``RuntimeDataSensorLine1`` link metadata aligned with Line A sensor parameters."""
    if not blob:
        return None
    try:
        raw: object = json.loads(blob)
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    original = cast(dict[str, Any], raw)
    line1 = original.get("RuntimeDataSensorLine1")
    if not isinstance(line1, dict):
        return None
    sensors_orig = cast(dict[str, Any], line1).get(
        "FoundSensorsWithInstancesSortedByShortAddress"
    )
    if not isinstance(sensors_orig, dict):
        return None

    updated = copy.deepcopy(original)
    sensors = cast(
        dict[str, Any],
        updated["RuntimeDataSensorLine1"][
            "FoundSensorsWithInstancesSortedByShortAddress"
        ],
    )
    for sensor_entry in sensors.values():
        if not isinstance(sensor_entry, dict):
            continue
        instances = cast(dict[str, Any], sensor_entry).get("ListOfInstances")
        if not isinstance(instances, dict):
            continue
        for inst_entry in cast(dict[str, Any], instances).values():
            if not isinstance(inst_entry, dict):
                continue
            inst_dict = cast(dict[str, Any], inst_entry)
            inst_type = inst_dict.get("InstanceType")
            type_num = (
                cast(dict[str, Any], inst_type).get("InstanceNumber")
                if isinstance(inst_type, dict)
                else None
            )
            if type(type_num) is int and type_num in managed_types:
                inst_dict["LinkedToSensorNumber"] = _UNASSIGNED_BYTE

    for items in (brightness, presence, keys):
        for item in items:
            if item.channel is None:
                continue
            sensor_entry = sensors.get(str(item.short_address))
            if not isinstance(sensor_entry, dict):
                continue
            sensor_dict = cast(dict[str, Any], sensor_entry)
            if sensor_dict.get("Random") != item.random_address:
                continue
            instances = sensor_dict.get("ListOfInstances")
            if not isinstance(instances, dict):
                continue
            inst_entry = cast(dict[str, Any], instances).get(str(item.instance_number))
            if not isinstance(inst_entry, dict):
                continue
            inst_dict = cast(dict[str, Any], inst_entry)
            inst_type = inst_dict.get("InstanceType")
            if (
                not isinstance(inst_type, dict)
                or cast(dict[str, Any], inst_type).get("InstanceNumber")
                != _INSTANCE_TYPE_BY_KIND[item.kind]
            ):
                continue
            inst_dict["LinkedToSensorNumber"] = item.channel

    for sensor_entry in sensors.values():
        if not isinstance(sensor_entry, dict):
            continue
        sensor_dict = cast(dict[str, Any], sensor_entry)
        instances = sensor_dict.get("ListOfInstances")
        if not isinstance(instances, dict):
            continue
        sensor_dict["HasUnlinkedInstances"] = any(
            isinstance(inst_entry, dict)
            and cast(dict[str, Any], inst_entry).get("LinkedToSensorNumber")
            == _UNASSIGNED_BYTE
            for inst_entry in cast(dict[str, Any], instances).values()
        )

    if updated == original:
        return None
    return json.dumps(updated).encode()


def _require_writable(device: Device, line: int) -> tuple[DynamicUI, int]:
    ui, count = _require_gateway(device, line)
    if line != 0:
        raise ValueError(S.SIEMENS_DALI2_LINE2_READ_ONLY)
    return ui, count


def _require_normal_bus(ui: DynamicUI, line: int) -> None:
    exists, line_config = _param_state(ui, f"DaliLine.{line}.LineConfig")
    if exists and line_config != 1:
        raise ValueError(S.SIEMENS_DALI2_ERR_LINE_CONFIG)


def _matching_ecg_slots(
    ui: DynamicUI, slots: list[_SlotRefs], short_address: int
) -> list[_SlotRefs]:
    """Every ECG slot referencing ``short_address``, including partially filled slots."""
    return [slot for slot in slots if _slot_values(ui, slot)[0] == short_address]


def _matching_sensor_slots(
    ui: DynamicUI, slots: list[_SlotRefs], short_address: int, instance_number: int
) -> list[_SlotRefs]:
    """Every sensor slot referencing ``(short_address, instance_number)``, including partial slots."""
    result: list[_SlotRefs] = []
    for slot in slots:
        sa, _, _, inst, _ = _slot_values(ui, slot)
        if sa == short_address and inst == instance_number:
            result.append(slot)
    return result


def _managed_sensor_types(capacities: dict[AssignmentKind, int]) -> set[int]:
    return {
        _INSTANCE_TYPE_BY_KIND[kind]
        for kind in SENSOR_KINDS
        if capacities.get(kind, 0) > 0
    }


def _find_free_slot(ui: DynamicUI, slots: list[_SlotRefs], preferred: int) -> _SlotRefs:
    if 0 <= preferred < len(slots) and _is_slot_free(
        *_slot_values(ui, slots[preferred])
    ):
        return slots[preferred]
    for slot in slots:
        if _is_slot_free(*_slot_values(ui, slot)):
            return slot
    raise ValueError(S.SIEMENS_DALI2_ERR_NO_FREE_SLOT)


def plan_assign_ecg(
    device: Device,
    *,
    line: int = 0,
    short_address: int,
    channel: int,
    random_address: int | None = None,
    blob: bytes | None = None,
) -> PlannedAssignmentEdit:
    """Validate and plan parameter edits to assign one ECG to an enabled channel."""
    ui, _ = _require_writable(device, line)
    short_address = _check_int("short_address", short_address, 0, 63)
    state = read_assignments(device, line, blob=blob)
    _require_normal_bus(ui, line)
    active = state.active_counts["ecg"]
    if active <= 0:
        raise ValueError(S.SIEMENS_DALI2_ERR_NO_ECG_CHANNELS)
    channel = _check_int("channel", channel, 1, active)

    existing = [item for item in state.ecgs if item.short_address == short_address]
    if random_address is None:
        if existing and 0 < existing[0].random_address < _UNASSIGNED_RND:
            random_address = existing[0].random_address
        else:
            raise ValueError(S.SIEMENS_DALI2_ERR_ECG_RANDOM_REQUIRED)
    else:
        random_address = _check_int(
            "random_address", random_address, 1, _UNASSIGNED_RND - 1
        )

    for item in state.ecgs:
        if (
            item.short_address != short_address
            and item.random_address == random_address
        ):
            raise ValueError(
                S.SIEMENS_DALI2_ERR_ECG_RANDOM_TAKEN.format(
                    address=f"{random_address:06X}", short_address=item.short_address
                )
            )

    slots = _slot_refs(ui, line, "ecg")
    matching = _matching_ecg_slots(ui, slots, short_address)
    target: dict[str, str] = {}
    if matching:
        chosen = matching[0]
        for duplicate in matching[1:]:
            target[duplicate.short_address] = str(_UNASSIGNED_BYTE)
            target[duplicate.rnd] = str(_UNASSIGNED_RND)
            target[duplicate.channel_idx] = str(_UNASSIGNED_BYTE)
    else:
        chosen = _find_free_slot(ui, slots, short_address)

    target[chosen.short_address] = str(short_address)
    target[chosen.rnd] = str(random_address)
    target[chosen.channel_idx] = str(channel - 1)
    return PlannedAssignmentEdit(edits=_diff_edits(ui, target), binary_data=None)


def plan_unassign_ecg(
    device: Device,
    *,
    line: int = 0,
    short_address: int,
    blob: bytes | None = None,
) -> PlannedAssignmentEdit:
    """Validate and plan parameter edits to clear an ECG assignment."""
    ui, _ = _require_writable(device, line)
    short_address = _check_int("short_address", short_address, 0, 63)
    slots = _slot_refs(ui, line, "ecg")
    matching = _matching_ecg_slots(ui, slots, short_address)
    if not matching:
        raise ValueError(
            S.SIEMENS_DALI2_ERR_ECG_NOT_ASSIGNED.format(
                short_address=short_address, line=line + 1
            )
        )
    target: dict[str, str] = {}
    for slot in matching:
        target[slot.short_address] = str(_UNASSIGNED_BYTE)
        target[slot.rnd] = str(_UNASSIGNED_RND)
        target[slot.channel_idx] = str(_UNASSIGNED_BYTE)
    return PlannedAssignmentEdit(edits=_diff_edits(ui, target), binary_data=None)


def _cached_sensor_lookup(
    state: SiemensDali2LineAssignments, short_address: int, instance_number: int
) -> tuple[CachedSensor | None, CachedSensorInstance | None]:
    for sensor in state.cached_sensors:
        if sensor.short_address == short_address:
            for inst in sensor.instances:
                if inst.number == instance_number:
                    return sensor, inst
            return sensor, None
    return None, None


def plan_assign_sensor(
    device: Device,
    *,
    line: int = 0,
    kind: SensorKind,
    short_address: int,
    instance_number: int,
    channel: int,
    random_address: int | None = None,
    resolution: int | None = None,
    blob: bytes | None = None,
) -> PlannedAssignmentEdit:
    """Validate and plan parameter edits to assign one DALI-2 input instance."""
    ui, _ = _require_writable(device, line)
    if kind not in SENSOR_KINDS:
        raise ValueError("kind must be 'brightness', 'presence' or 'key'")
    if kind != "brightness" and resolution is not None:
        raise ValueError(S.SIEMENS_DALI2_ERR_RESOLUTION_BRIGHTNESS_ONLY)
    short_address = _check_int("short_address", short_address, 0, 63)
    instance_number = _check_int("instance_number", instance_number, 0, 254)

    state = read_assignments(device, line, blob=blob)
    capacity = state.capacities[kind]
    if capacity <= 0:
        raise ValueError(
            S.SIEMENS_DALI2_ERR_KIND_UNSUPPORTED.format(kind=_kind_label(kind))
        )
    _require_normal_bus(ui, line)
    active = state.active_counts[kind]
    if active <= 0:
        param_name = f"DaliLine.{line}.{_COUNT_PARAM_BY_KIND[kind]}"
        raise ValueError(
            S.SIEMENS_DALI2_ERR_NO_CHANNELS_OF_TYPE.format(parameter=param_name)
        )
    channel = _check_int("channel", channel, 1, active)

    all_sensors: list[SensorAssignment] = [
        *state.brightness,
        *state.presence,
        *state.keys,
    ]
    same_kind_existing = [
        item
        for item in state.sensor_assignments(kind)
        if item.short_address == short_address
        and item.instance_number == instance_number
    ]
    for other_kind in SENSOR_KINDS:
        if other_kind == kind:
            continue
        for item in state.sensor_assignments(other_kind):
            if (
                item.short_address == short_address
                and item.instance_number == instance_number
            ):
                raise ValueError(
                    S.SIEMENS_DALI2_ERR_SENSOR_KIND_TAKEN.format(
                        short_address=short_address,
                        instance_number=instance_number,
                        kind=_kind_label(other_kind),
                    )
                )

    cached_sensor, cached_inst = _cached_sensor_lookup(
        state, short_address, instance_number
    )
    if random_address is None:
        if (
            same_kind_existing
            and 0 < same_kind_existing[0].random_address < _UNASSIGNED_RND
        ):
            random_address = same_kind_existing[0].random_address
        else:
            peer = next(
                (
                    item
                    for item in all_sensors
                    if item.short_address == short_address
                    and 0 < item.random_address < _UNASSIGNED_RND
                ),
                None,
            )
            if peer is not None:
                random_address = peer.random_address
            elif (
                cached_sensor is not None
                and 0 < cached_sensor.random_address < _UNASSIGNED_RND
            ):
                random_address = cached_sensor.random_address
            else:
                raise ValueError(S.SIEMENS_DALI2_ERR_SENSOR_RANDOM_REQUIRED)
    else:
        random_address = _check_int(
            "random_address", random_address, 1, _UNASSIGNED_RND - 1
        )

    if (
        cached_sensor is not None
        and cached_inst is not None
        and cached_sensor.random_address == random_address
        and cached_inst.type != _INSTANCE_TYPE_BY_KIND[kind]
    ):
        raise ValueError(
            S.SIEMENS_DALI2_ERR_SENSOR_TYPE.format(
                short_address=short_address,
                instance_number=instance_number,
                actual=cached_inst.type,
                expected=_INSTANCE_TYPE_BY_KIND[kind],
            )
        )

    for item in all_sensors:
        if (
            item.kind == kind
            and item.short_address == short_address
            and item.instance_number == instance_number
        ):
            continue
        if (
            item.short_address == short_address
            and item.random_address != random_address
        ):
            raise ValueError(
                S.SIEMENS_DALI2_ERR_SENSOR_MAPPED.format(
                    short_address=short_address,
                    address=f"{item.random_address:06X}",
                )
            )
        if (
            item.short_address != short_address
            and item.random_address == random_address
        ):
            raise ValueError(
                S.SIEMENS_DALI2_ERR_SENSOR_RANDOM_TAKEN.format(
                    address=f"{random_address:06X}", short_address=item.short_address
                )
            )

    for item in state.sensor_assignments(kind):
        if item.channel == channel and (
            item.short_address != short_address
            or item.instance_number != instance_number
        ):
            raise ValueError(
                S.SIEMENS_DALI2_ERR_CHANNEL_TAKEN.format(
                    channel=channel_label(line, kind, channel),
                    short_address=item.short_address,
                    instance_number=item.instance_number,
                )
            )

    resolved_resolution: int | None = None
    if kind == "brightness":
        if resolution is not None:
            resolved_resolution = _check_int("resolution", resolution, 0, 254)
        elif (
            same_kind_existing
            and same_kind_existing[0].random_address == random_address
            and same_kind_existing[0].resolution is not None
            and 0 <= same_kind_existing[0].resolution <= 254
        ):
            resolved_resolution = same_kind_existing[0].resolution
        elif (
            cached_sensor is not None
            and cached_inst is not None
            and cached_sensor.random_address == random_address
            and 0 <= cached_inst.resolution <= 254
        ):
            resolved_resolution = cached_inst.resolution
        else:
            raise ValueError(S.SIEMENS_DALI2_ERR_RESOLUTION_REQUIRED)

    slots = _slot_refs(ui, line, kind)
    matching = _matching_sensor_slots(ui, slots, short_address, instance_number)
    target: dict[str, str] = {}
    if matching:
        chosen = matching[0]
        for duplicate in matching[1:]:
            target[duplicate.short_address] = str(_UNASSIGNED_BYTE)
            assert duplicate.instance_number is not None
            target[duplicate.instance_number] = str(_UNASSIGNED_BYTE)
            target[duplicate.rnd] = str(_UNASSIGNED_RND)
            target[duplicate.channel_idx] = str(_UNASSIGNED_BYTE)
            if duplicate.resolution is not None:
                target[duplicate.resolution] = str(_UNASSIGNED_BYTE)
    else:
        chosen = _find_free_slot(ui, slots, channel - 1)

    target[chosen.short_address] = str(short_address)
    assert chosen.instance_number is not None
    target[chosen.instance_number] = str(instance_number)
    target[chosen.rnd] = str(random_address)
    target[chosen.channel_idx] = str(channel - 1)
    if chosen.resolution is not None:
        assert resolved_resolution is not None
        target[chosen.resolution] = str(resolved_resolution)

    updated_entry = SensorAssignment(
        kind=kind,
        slot=chosen.slot,
        short_address=short_address,
        instance_number=instance_number,
        random_address=random_address,
        channel_idx=channel - 1,
        channel=channel,
        resolution=resolved_resolution,
    )
    updated_by_kind = {
        k: (
            tuple(
                [
                    *(
                        item
                        for item in state.sensor_assignments(k)
                        if not (
                            item.short_address == short_address
                            and item.instance_number == instance_number
                        )
                    ),
                    updated_entry,
                ]
            )
            if k == kind
            else state.sensor_assignments(k)
        )
        for k in SENSOR_KINDS
    }
    updated_blob = _sync_sensor_links_in_blob(
        blob,
        updated_by_kind["brightness"],
        updated_by_kind["presence"],
        updated_by_kind["key"],
        managed_types=_managed_sensor_types(state.capacities),
    )
    return PlannedAssignmentEdit(
        edits=_diff_edits(ui, target), binary_data=updated_blob
    )


def plan_unassign_sensor(
    device: Device,
    *,
    line: int = 0,
    short_address: int,
    instance_number: int,
    kind: SensorKind | None = None,
    blob: bytes | None = None,
) -> PlannedAssignmentEdit:
    """Validate and plan parameter edits to clear a DALI-2 input instance assignment."""
    ui, _ = _require_writable(device, line)
    if kind is not None and kind not in SENSOR_KINDS:
        raise ValueError("kind must be 'brightness', 'presence' or 'key'")
    short_address = _check_int("short_address", short_address, 0, 63)
    instance_number = _check_int("instance_number", instance_number, 0, 254)
    state = read_assignments(device, line, blob=blob)

    kinds = (kind,) if kind is not None else SENSOR_KINDS
    target: dict[str, str] = {}
    removed = False
    remaining: dict[SensorKind, list[SensorAssignment]] = {
        k: list(state.sensor_assignments(k)) for k in SENSOR_KINDS
    }
    for k in kinds:
        slots = _slot_refs(ui, line, k)
        matching = _matching_sensor_slots(ui, slots, short_address, instance_number)
        if not matching:
            continue
        removed = True
        for slot in matching:
            target[slot.short_address] = str(_UNASSIGNED_BYTE)
            assert slot.instance_number is not None
            target[slot.instance_number] = str(_UNASSIGNED_BYTE)
            target[slot.rnd] = str(_UNASSIGNED_RND)
            target[slot.channel_idx] = str(_UNASSIGNED_BYTE)
            if slot.resolution is not None:
                target[slot.resolution] = str(_UNASSIGNED_BYTE)
        remaining[k] = [
            item
            for item in remaining[k]
            if not (
                item.short_address == short_address
                and item.instance_number == instance_number
            )
        ]

    if not removed:
        raise ValueError(
            S.SIEMENS_DALI2_ERR_SENSOR_NOT_ASSIGNED.format(
                short_address=short_address,
                instance_number=instance_number,
                line=line + 1,
            )
        )

    updated_blob = _sync_sensor_links_in_blob(
        blob,
        tuple(remaining["brightness"]),
        tuple(remaining["presence"]),
        tuple(remaining["key"]),
        managed_types=_managed_sensor_types(state.capacities),
    )
    return PlannedAssignmentEdit(
        edits=_diff_edits(ui, target), binary_data=updated_blob
    )
