"""Project-parameter glue for Gira / Insta DALI gateways (``_IBN_S{1,2}_*``).

Decodes a device's saved ``IBN.*`` parameters into :class:`~xknxeditor.dali.gira.GiraDaliProjectLine`,
computes parameter edits needed to sync a bus snapshot back to the project, and persists those
edits as one atomic undo step via :class:`~xknxeditor.app.plugins.project.service.ProjectService`.
"""

from __future__ import annotations

import re
import weakref
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import IntEnum
from typing import TYPE_CHECKING, Any, Literal, cast

from xknxeditor.app.identifying import Identifies, Stop
from xknxeditor.dali.gira import (
    MAX_CONTROL_DEVICES_PER_LINE,
    MAX_ECG_PER_LINE,
    MAX_GROUPS_PER_LINE,
    UNUSED_TYPE_BYTE,
    GiraDaliBusLine,
    GiraDaliEcg,
    GiraDaliLineData,
    GiraDaliProjectLine,
    GiraMisplacedEcgsError,
    GiraProjectId,
    build_project_line,
    decode_ibn_b64,
    encode_ibn_b64,
    generate_project_id,
    line_count,
    move_or_swap_ecg,
    program_group_assignments,
    remove_ecg,
    with_ecg_groups,
    with_group_members,
    with_groups_after_programming,
    with_new_ecgs,
    with_project_id,
    with_project_types,
)
from xknxeditor.dali.gira_codecs import decode_long_addresses
from xknxeditor.dali.gira_model import UNASSIGNED_LONG_ADDRESS
from xknxeditor.dali.gira_test import (
    blink_selected_evgs,
    emergency_ident_selected_evgs,
    identify_control_devices,
)

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.messages import ProjectMessages
    from xknxeditor.app.plugins.project.service import ProjectService


def _strings() -> ProjectMessages:
    from xknxeditor.app.plugins.project.messages import S

    return S


GiraIdentification = Literal["ecg", "sensor", "emergency"]
# What blinks or identifies itself: how, on which line, and its short address.
GiraIdentified = tuple[GiraIdentification, int, int]


async def set_identifying(programmer: Any, what: GiraIdentified, active: bool) -> None:
    """Start or stop the identification of one ECG or sensor."""
    kind, line, short_address = what
    match kind:
        case "ecg":
            send = blink_selected_evgs
        case "sensor":
            send = identify_control_devices
        case "emergency":
            send = emergency_ident_selected_evgs
    await send(programmer, (short_address,), active, line=line)


def gira_identifies(
    *, start: Iterable[GiraIdentified] = (), stop: Iterable[GiraIdentified] = ()
) -> Identifies:
    """What an operation that starts and stops these identifications leaves at the gateway."""

    def stopping(what: GiraIdentified) -> Stop:
        return lambda programmer: set_identifying(programmer, what, False)

    return Identifies({what: stopping(what) for what in start}, tuple(stop))


class GiraAddressingMode(IntEnum):
    """Line addressing mode (``_Allg_S{1,2}_Adressierungsart``)."""

    CENTRAL = 0
    GROUPS_16 = 1
    GROUPS_32 = 2
    GROUPS_16_AND_DEVICES = 3
    GROUPS_32_AND_DEVICES = 4
    DEVICES_64 = 5

    @property
    def is_central(self) -> bool:
        return self == GiraAddressingMode.CENTRAL

    @property
    def allows_groups(self) -> bool:
        return self in (
            GiraAddressingMode.GROUPS_16,
            GiraAddressingMode.GROUPS_32,
            GiraAddressingMode.GROUPS_16_AND_DEVICES,
            GiraAddressingMode.GROUPS_32_AND_DEVICES,
        )

    @property
    def allows_single_devices(self) -> bool:
        return self in (
            GiraAddressingMode.GROUPS_16_AND_DEVICES,
            GiraAddressingMode.GROUPS_32_AND_DEVICES,
            GiraAddressingMode.DEVICES_64,
        )


class GiraGroupScope(IntEnum):
    """Group scope of functions (``_K_A_Gruppentyp``)."""

    DIM = 0
    TW = 1
    RGB = 2
    RGBW = 3


@dataclass(frozen=True, slots=True)
class GiraConfiguredGroup:
    """One active group channel configured in project parameters (``1..32``)."""

    group_no: int
    name: str
    scope: GiraGroupScope = GiraGroupScope.DIM


@dataclass(frozen=True, slots=True)
class GiraConfiguredSingleDevice:
    """One active single-device channel configured in project parameters (``1..64``)."""

    device_no: int
    name: str
    device_type: int = 254  # 254 = Universal
    short_address: int | None = None
    short_address_ref: str | None = None
    # The gateway only controls the ECG of an assigned one; the others just hold an address.
    assigned: bool = True
    assigned_ref: str | None = None


@dataclass(frozen=True, slots=True)
class GiraConfiguredScene:
    """One active scene configured in project parameters."""

    slot: int
    scene_no: int
    name: str


@dataclass(frozen=True, slots=True)
class GiraLineConfig:
    """Project-parameter-driven configuration for one Gira DALI line."""

    line: int
    addressing_mode: GiraAddressingMode | None = None
    groups: tuple[GiraConfiguredGroup, ...] = ()
    single_devices: tuple[GiraConfiguredSingleDevice, ...] = ()
    scenes: tuple[GiraConfiguredScene, ...] = ()
    compatibility_mode: bool = False
    adapt_brightness: bool = True
    allow_multiple_groups: bool = False


@dataclass(frozen=True, slots=True)
class GiraIbnRefs:
    """Top-level parameter ref IDs storing a Gira DALI line's ``IBN.*`` state."""

    line: int
    project_id: str
    long_addresses: str
    groups: str
    device_types: str
    device_subinfo: str
    control_addresses: str | None = None
    control_instance_types: str | None = None
    control_instance_subinfo: str | None = None


@dataclass(frozen=True, slots=True)
class _LineRefIndex:
    """Static top-level & module-def ref index for one Gira DALI line on an ApplicationIndexer."""

    ibn: GiraIbnRefs | None
    ecg_names: dict[int, str]
    sensor_names: dict[int, str]
    group_name_by_md: dict[str, str]
    group_scope_by_md: dict[str, tuple[str, ...]] = field(
        default_factory=dict[str, tuple[str, ...]]
    )
    device_type_dt8_by_md: dict[str, str] = field(default_factory=dict[str, str])
    device_type_nodt8_by_md: dict[str, str] = field(default_factory=dict[str, str])
    # The short address of each single device (1..64) that is loaded into the gateway.
    single_sa_refs: dict[int, str] = field(default_factory=dict[int, str])
    # Whether that address is assigned (1) or only the one it has by default (0).
    single_assigned_refs: dict[int, str] = field(default_factory=dict[int, str])
    addressing_mode_ref: str | None = None
    scene_enable_ref: str | None = None
    scene_count_ref: str | None = None
    scene_name_refs: dict[int, str] = field(default_factory=dict[int, str])
    scene_number_refs: dict[int, str] = field(default_factory=dict[int, str])
    compat_mode_ref: str | None = None
    adapt_brightness_ref: str | None = None
    multi_group_ref: str | None = None
    # All that tells which lamps and sensors are on the line and what they are assigned to.
    lamp_refs: frozenset[str] = frozenset()
    # Calculated from the short address of a single device: that on its page (of the module), and
    # the texts and composed names with it.
    calculated_sa_refs: frozenset[str] = frozenset()


_ECG_NAME_PARAM = "_Allg_IBN Bezeichnung EVG"
_SENSOR_NAME_PARAM = "_IBN_Sensoren Bezeichnung"
_GROUP_NAME_PARAM = "_K_A_Bezeichnung"
_GROUP_SCOPE_PARAM = "_K_A_Gruppentyp"
_SINGLE_TYPE_DT8_PARAM = "_K_A_Ger\u00e4tetyp_mit DT8"
_SINGLE_TYPE_NODT8_PARAM = "_K_A_Ger\u00e4tetyp_ohne DT8"
# The parameter loaded into the gateway (1..64, there is no "unassigned"). ``_K_A_Kurzadresse`` of
# the module only shows it, and ``… (Adr. 0)`` with the same tag is for a device that is not there.
_SINGLE_SA_PARAM = re.compile(r"_Allg_S([12])_E(\d+)_Kurzadresse")
# One bit, the highest of the octet with the short address of that single device.
_SINGLE_STATUS_PARAM = re.compile(r"E\d+_Status Zuordnung")
# Of the module of the groups and single devices. Other modules have a composed name too, which is
# none of a single device.
_CALCULATED_SA_PARAMS = frozenset(
    {"_K_A_Kurzadresse", "_K_A_Kurzadresse Text", "_K_A_Bezeichnung zusammengesetzt"}
)
_CALCULATED_SA_TEXTS = frozenset(
    {"_Allg_Ex_Kurzadresse Text", "_Allg_Bezeichnung zusammengesetzt"}
)
_ABSENT_SA_SUFFIX = " (Adr. 0)"
_LAMP_TABLES = (
    "Projekt ID",
    "Langadressen",
    "Gruppenzuordnungen",
    "Ger\u00e4tetypen",
    "Ger\u00e4tetypen Sub",
    "Sensoren Langadressen",
    "Sensoren Instanztypen",
    "Sensoren Subinfo",
)
# The module instances in a reference, e.g. "_M-2_MI-1" of "..._MD-1_M-2_MI-1_P-13_R-15".
_MODULE_INSTANCE = re.compile(r"_M-[^_]+_MI-[^_]+")
_SINGLE_ASSIGNED_PARAM = re.compile(r"_IBN_S\d_E(\d+)_Status Zuordnung")
_ECG_NAME_TAG_PREFIX: dict[int, str] = {0: "9", 1: "12"}
_ECG_NAME_TAG_SUFFIX = "14"
_SENSOR_NAME_TAG_PREFIX: dict[int, str] = {0: "41", 1: "51"}
_SENSOR_NAME_TAG_SUFFIX = "05"
_SCENE_TAG_PREFIX: dict[int, str] = {0: "50", 1: "53"}
_ADDRESSING_MODE_TAG: dict[int, str] = {0: "90074", 1: "120074"}
_SCENE_ENABLE_TAG: dict[int, str] = {0: "500000", 1: "530000"}
_SCENE_COUNT_TAG: dict[int, str] = {0: "500080", 1: "530080"}
_COMPAT_MODE_TAG: dict[int, str] = {0: "90021", 1: "120021"}
_ADAPT_BRIGHTNESS_TAG: dict[int, str] = {0: "90023", 1: "120023"}
_MULTI_GROUP_TAG: dict[int, str] = {0: "90025", 1: "120025"}
_GENERIC_GROUP_NAMES = frozenset({"group", "gruppe"})
_GENERIC_DEVICE_NAMES = frozenset(
    {"device", "ger\u00e4t", "single device", "einzelger\u00e4t"}
)
MAX_NAME_BYTES = 40
MAX_ECGS_HIGH_GROUP = 5  # Groups 17..32 are short-address addressed (max 5 ECGs).
MAX_CONFIGURED_SCENES = 16

# Keyed by ApplicationIndexer; immutable for the lifetime of the loaded application.
_LINE_INDEX_CACHE: weakref.WeakKeyDictionary[object, dict[int, _LineRefIndex]] = (
    weakref.WeakKeyDictionary()
)


_GROUP_SCOPE_NAMES: dict[GiraGroupScope, str] = {
    GiraGroupScope.DIM: "DIM",
    GiraGroupScope.TW: "TW",
    GiraGroupScope.RGB: "RGB",
    GiraGroupScope.RGBW: "RGBW",
}


def group_scope_label(scope: GiraGroupScope) -> str:
    """Short label for a configured group's function scope (``DIM``, ``TW``, ``RGB``, ``RGBW``)."""
    return _GROUP_SCOPE_NAMES.get(scope, str(int(scope)))


def single_device_type_label(code: int) -> str:
    """Human-readable label for a configured single-device parameter type code."""
    S = _strings()
    return S.GIRA_DALI_SINGLE_DEVICE_TYPES.get(
        code, S.GIRA_DALI_TYPE_FALLBACK.format(code=code)
    )


def instance_type_label(instance_type: int) -> str:
    """Human-readable label for a DALI-2 control device instance type (IEC 62386-30x)."""
    name = _strings().GIRA_DALI_INSTANCE_TYPES.get(instance_type)
    return f"{instance_type} ({name})" if name else str(instance_type)


def _dt8_subinfo_byte(
    device_types: tuple[int, ...], device_subinfo: tuple[int, ...]
) -> int | None:
    if 8 not in device_types:
        return None
    idx = device_types.index(8)
    if idx < len(device_subinfo):
        val = device_subinfo[idx]
        if val != UNUSED_TYPE_BYTE:
            return val
    return None


def ecg_colour_capabilities(ecg: GiraDaliEcg) -> tuple[bool, bool, bool]:
    """Return ``(supports_tw, supports_rgb, supports_rgbw)`` for an ECG from its DT8 subinfo.

    When DT8 is present without a populated IEC 62386-209 colour-type-features byte (0 or
    missing), conservatively returns ``(True, True, True)`` so controls remain usable.
    """
    if 8 not in ecg.device_types:
        return False, False, False
    sub = _dt8_subinfo_byte(ecg.device_types, ecg.device_subinfo)
    if sub is None or sub == 0:
        return True, True, True
    supports_tw = bool(sub & 0x02)
    rgbwaf_channels = (sub >> 5) & 0x07
    supports_rgb = rgbwaf_channels >= 3
    supports_rgbw = rgbwaf_channels >= 4
    return supports_tw, supports_rgb, supports_rgbw


def device_type_label(
    device_types: tuple[int, ...],
    device_subinfo: tuple[int, ...] = (),
) -> str:
    """Compact display label for an ECG's DALI device type list (e.g. ``DT8 Colour (Tc)``)."""
    if not device_types:
        return "-"
    type_names = _strings().GIRA_DALI_DEVICE_TYPES
    parts: list[str] = []
    for idx, code in enumerate(device_types):
        if code == UNUSED_TYPE_BYTE:
            continue
        name = type_names.get(code)
        label = f"DT{code} {name}" if name else f"DT{code}"
        if code == 8 and idx < len(device_subinfo):
            sub = device_subinfo[idx]
            if sub not in (0, UNUSED_TYPE_BYTE):
                modes: list[str] = []
                if sub & 0x02:
                    modes.append("Tc")
                rgbwaf = (sub >> 5) & 0x07
                if rgbwaf >= 4:
                    modes.append("RGBW")
                elif rgbwaf >= 3:
                    modes.append("RGB")
                elif sub & 0x01:
                    modes.append("XY")
                if modes:
                    label = f"{label} ({', '.join(modes)})"
        parts.append(label)
    return ", ".join(parts) if parts else "-"


def validate_group_assignment(
    ecg: GiraDaliEcg,
    group_no: int,
    current_members: tuple[int, ...],
    *,
    group_config: GiraConfiguredGroup | None = None,
    allow_multiple_groups: bool = False,
    single_device_sas: frozenset[int] = frozenset(),
) -> str | None:
    """Return an error reason if assigning ``ecg`` to ``group_no`` violates DCA rules, else None."""
    S = _strings()
    if not 1 <= group_no <= MAX_GROUPS_PER_LINE:
        return S.GIRA_DALI_ERR_GROUP_RANGE.format(max_group=MAX_GROUPS_PER_LINE)
    if ecg.short_address in single_device_sas:
        return S.GIRA_DALI_ERR_ECG_IN_SINGLE_DEVICE.format(sa=ecg.short_address)
    if (
        not allow_multiple_groups
        and ecg.groups
        and any(g != group_no for g in ecg.groups)
    ):
        other = ", ".join(str(g) for g in ecg.groups if g != group_no)
        return S.GIRA_DALI_ERR_ECG_MULTI_GROUP.format(
            sa=ecg.short_address, groups=other
        )
    if (
        group_no >= 17
        and ecg.short_address not in current_members
        and len(current_members) >= MAX_ECGS_HIGH_GROUP
    ):
        return S.GIRA_DALI_ERR_HIGH_GROUP_LIMIT.format(
            group=group_no, max_ecgs=MAX_ECGS_HIGH_GROUP
        )
    has_types = any(code != UNUSED_TYPE_BYTE for code in ecg.device_types)
    if group_config is not None and has_types:
        tw, rgb, rgbw = ecg_colour_capabilities(ecg)
        type_lbl = device_type_label(ecg.device_types, ecg.device_subinfo)
        if group_config.scope == GiraGroupScope.TW and not tw:
            return S.GIRA_DALI_ERR_NO_DT8_TW.format(
                sa=ecg.short_address, device_type=type_lbl
            )
        if group_config.scope == GiraGroupScope.RGB and not rgb:
            return S.GIRA_DALI_ERR_NO_DT8_RGB.format(
                sa=ecg.short_address, device_type=type_lbl
            )
        if group_config.scope == GiraGroupScope.RGBW and not rgbw:
            return S.GIRA_DALI_ERR_NO_DT8_RGBW.format(
                sa=ecg.short_address, device_type=type_lbl
            )
    return None


def validate_single_device_assignment(
    ecg: GiraDaliEcg,
    single_config: GiraConfiguredSingleDevice,
) -> str | None:
    """Return an error reason if assigning ``ecg`` to ``single_config`` violates DCA rules, else None."""
    S = _strings()
    if ecg.groups:
        grp = ", ".join(str(g) for g in ecg.groups)
        return S.GIRA_DALI_ERR_ECG_IN_GROUPS.format(sa=ecg.short_address, groups=grp)
    has_types = any(code != UNUSED_TYPE_BYTE for code in ecg.device_types)
    if not has_types or single_config.device_type == 254:
        return None
    tw, rgb, rgbw = ecg_colour_capabilities(ecg)
    dt_map = {0: 0, 1: 2, 2: 3, 3: 4, 4: 6, 5: 7}
    code = single_config.device_type
    type_lbl = device_type_label(ecg.device_types, ecg.device_subinfo)
    if code in dt_map:
        expected_dt = dt_map[code]
        if expected_dt not in ecg.device_types:
            return S.GIRA_DALI_ERR_SINGLE_TYPE_MISMATCH.format(
                sa=ecg.short_address,
                device_type=type_lbl,
                expected_type=single_device_type_label(code),
            )
    elif code == 6 and not tw:
        return S.GIRA_DALI_ERR_NO_DT8_TC.format(
            sa=ecg.short_address, device_type=type_lbl
        )
    elif code == 7 and not rgb:
        return S.GIRA_DALI_ERR_NO_DT8_RGB.format(
            sa=ecg.short_address, device_type=type_lbl
        )
    elif code == 8 and not rgbw:
        return S.GIRA_DALI_ERR_NO_DT8_RGBW.format(
            sa=ecg.short_address, device_type=type_lbl
        )
    return None


def _parse_slot_tag(
    tag: object, prefix: str, suffix: str, *, max_slot: int = MAX_ECG_PER_LINE
) -> int | None:
    if not isinstance(tag, str):
        return None
    if len(tag) != len(prefix) + 2 + len(suffix):
        return None
    if not (tag.startswith(prefix) and tag.endswith(suffix)):
        return None
    slot_str = tag[len(prefix) : len(prefix) + 2]
    if not slot_str.isdigit():
        return None
    slot = int(slot_str)
    if 1 <= slot <= max_slot:
        return slot - 1
    return None


def _target_group_module_defs(device: Device, line: int, lines: int) -> set[str]:
    app = device.app
    program = getattr(app, "program", None) if app is not None else None
    module_defs_container = (
        getattr(program, "module_defs", None) if program is not None else None
    )
    module_defs = (
        getattr(module_defs_container, "module_def", None)
        if module_defs_container is not None
        else None
    )
    if not module_defs:
        return set()
    wanted_name = f"ModuleDef_S{line + 1}_GruppeGer\u00e4t"
    matched = {md.id for md in module_defs if getattr(md, "name", None) == wanted_name}
    if not matched and lines == 1 and line == 0:
        matched = {
            md.id
            for md in module_defs
            if isinstance(getattr(md, "name", None), str)
            and md.name.endswith("GruppeGer\u00e4t")
        }
    return matched


def _build_line_index(device: Device, line: int, lines: int) -> _LineRefIndex:
    dynamic = device.dynamic_ui
    assert dynamic is not None
    indexer = dynamic.indexer

    ibn_prefix = f"_IBN_S{line + 1}_"
    allg_prefix = f"_Allg_S{line + 1}_"
    ecg_prefix = _ECG_NAME_TAG_PREFIX.get(line)
    sensor_prefix = _SENSOR_NAME_TAG_PREFIX.get(line)
    scene_prefix = _SCENE_TAG_PREFIX.get(line)
    mode_tag = _ADDRESSING_MODE_TAG.get(line)
    scene_en_tag = _SCENE_ENABLE_TAG.get(line)
    scene_cnt_tag = _SCENE_COUNT_TAG.get(line)
    compat_tag = _COMPAT_MODE_TAG.get(line)
    adapt_tag = _ADAPT_BRIGHTNESS_TAG.get(line)
    multi_tag = _MULTI_GROUP_TAG.get(line)
    target_mds = _target_group_module_defs(device, line, lines)

    by_ibn_name: dict[str, str] = {}
    ecg_names: dict[int, str] = {}
    sensor_names: dict[int, str] = {}
    group_name_by_md: dict[str, str] = {}
    group_scope_by_md: dict[str, list[str]] = {}
    device_type_dt8_by_md: dict[str, str] = {}
    device_type_nodt8_by_md: dict[str, str] = {}
    single_sa_refs: dict[int, str] = {}
    single_assigned_refs: dict[int, str] = {}
    addressing_mode_ref: str | None = None
    scene_enable_ref: str | None = None
    scene_count_ref: str | None = None
    scene_name_refs: dict[int, str] = {}
    scene_number_refs: dict[int, str] = {}
    compat_mode_ref: str | None = None
    adapt_brightness_ref: str | None = None
    multi_group_ref: str | None = None
    tables = {f"{ibn_prefix}{name}" for name in _LAMP_TABLES}
    lamp_refs: set[str] = set()
    calculated_sa_refs: set[str] = set()

    for local, pref in indexer.parameter_refs.items():
        owner = indexer.ref_owner.get(local)
        param = indexer.parameters.get(pref.ref_id)
        if param is None:
            continue
        pname = param.name
        tag = getattr(pref, "tag", None)
        if pname in _CALCULATED_SA_TEXTS:
            calculated_sa_refs.add(local)
        if owner is None:
            if pname in tables or _SINGLE_STATUS_PARAM.fullmatch(
                pname.removeprefix(ibn_prefix)
            ):
                lamp_refs.add(local)
            if pname.startswith(ibn_prefix):
                by_ibn_name.setdefault(pname, local)
                if assigned := _SINGLE_ASSIGNED_PARAM.fullmatch(pname):
                    single_assigned_refs.setdefault(int(assigned[1]), local)
                if tag == compat_tag and compat_mode_ref is None:
                    compat_mode_ref = local
                elif tag == adapt_tag and adapt_brightness_ref is None:
                    adapt_brightness_ref = local
                elif tag == multi_tag and multi_group_ref is None:
                    multi_group_ref = local
            elif pname == _ECG_NAME_PARAM and ecg_prefix is not None:
                sa = _parse_slot_tag(tag, ecg_prefix, _ECG_NAME_TAG_SUFFIX)
                if sa is not None:
                    lamp_refs.add(local)
                    ecg_names.setdefault(sa, local)
            elif pname == _SENSOR_NAME_PARAM and sensor_prefix is not None:
                sa = _parse_slot_tag(tag, sensor_prefix, _SENSOR_NAME_TAG_SUFFIX)
                if sa is not None:
                    lamp_refs.add(local)
                    sensor_names.setdefault(sa, local)
            elif single_sa := _SINGLE_SA_PARAM.fullmatch(
                pname.removesuffix(_ABSENT_SA_SUFFIX)
            ):
                if int(single_sa[1]) == line + 1:
                    lamp_refs.add(local)
                    if not pname.endswith(_ABSENT_SA_SUFFIX):
                        single_sa_refs.setdefault(int(single_sa[2]), local)
            elif tag == mode_tag or pname == f"{allg_prefix}Adressierungsart":
                if addressing_mode_ref is None:
                    addressing_mode_ref = local
            elif tag == scene_en_tag or pname == f"{allg_prefix}Szenen_A_Freigabe":
                if scene_enable_ref is None:
                    scene_enable_ref = local
            elif (
                tag == scene_cnt_tag or pname == f"{allg_prefix}Szenen_A_Anzahl Szenen"
            ):
                if scene_count_ref is None:
                    scene_count_ref = local
            elif scene_prefix is not None and isinstance(tag, str):
                name_slot = _parse_slot_tag(
                    tag, scene_prefix, "01", max_slot=MAX_CONFIGURED_SCENES
                )
                if name_slot is not None and "Bezeichnung" in pname:
                    scene_name_refs.setdefault(name_slot + 1, local)
                else:
                    num_slot = _parse_slot_tag(
                        tag, scene_prefix, "02", max_slot=MAX_CONFIGURED_SCENES
                    )
                    if num_slot is not None and "Szenennummer" in pname:
                        scene_number_refs.setdefault(num_slot + 1, local)
        elif owner in target_mds:
            if pname in _CALCULATED_SA_PARAMS:
                calculated_sa_refs.add(local)
            elif pname == _GROUP_NAME_PARAM:
                group_name_by_md.setdefault(owner, local)
            elif pname == _GROUP_SCOPE_PARAM:
                group_scope_by_md.setdefault(owner, []).append(local)
            elif pname == _SINGLE_TYPE_DT8_PARAM:
                device_type_dt8_by_md.setdefault(owner, local)
            elif pname == _SINGLE_TYPE_NODT8_PARAM:
                device_type_nodt8_by_md.setdefault(owner, local)

    required = (
        f"{ibn_prefix}Projekt ID",
        f"{ibn_prefix}Langadressen",
        f"{ibn_prefix}Gruppenzuordnungen",
        f"{ibn_prefix}Ger\u00e4tetypen",
        f"{ibn_prefix}Ger\u00e4tetypen Sub",
    )
    ibn: GiraIbnRefs | None = None
    if all(name in by_ibn_name for name in required):
        ibn = GiraIbnRefs(
            line=line,
            project_id=by_ibn_name[f"{ibn_prefix}Projekt ID"],
            long_addresses=by_ibn_name[f"{ibn_prefix}Langadressen"],
            groups=by_ibn_name[f"{ibn_prefix}Gruppenzuordnungen"],
            device_types=by_ibn_name[f"{ibn_prefix}Ger\u00e4tetypen"],
            device_subinfo=by_ibn_name[f"{ibn_prefix}Ger\u00e4tetypen Sub"],
            control_addresses=by_ibn_name.get(f"{ibn_prefix}Sensoren Langadressen"),
            control_instance_types=by_ibn_name.get(
                f"{ibn_prefix}Sensoren Instanztypen"
            ),
            control_instance_subinfo=by_ibn_name.get(f"{ibn_prefix}Sensoren Subinfo"),
        )

    return _LineRefIndex(
        ibn=ibn,
        ecg_names=ecg_names,
        sensor_names=sensor_names,
        group_name_by_md=group_name_by_md,
        group_scope_by_md={k: tuple(v) for k, v in group_scope_by_md.items()},
        device_type_dt8_by_md=device_type_dt8_by_md,
        device_type_nodt8_by_md=device_type_nodt8_by_md,
        single_sa_refs=single_sa_refs,
        single_assigned_refs=single_assigned_refs,
        addressing_mode_ref=addressing_mode_ref,
        scene_enable_ref=scene_enable_ref,
        scene_count_ref=scene_count_ref,
        scene_name_refs=scene_name_refs,
        scene_number_refs=scene_number_refs,
        compat_mode_ref=compat_mode_ref,
        adapt_brightness_ref=adapt_brightness_ref,
        multi_group_ref=multi_group_ref,
        lamp_refs=frozenset(lamp_refs),
        calculated_sa_refs=frozenset(calculated_sa_refs),
    )


def _line_index(device: Device, line: int) -> _LineRefIndex | None:
    if device.app is None:
        return None
    lines = line_count(device.app.id)
    if line < 0 or line >= lines:
        return None
    dynamic = device.dynamic_ui
    if dynamic is None:
        return None
    indexer = dynamic.indexer
    try:
        per_line = _LINE_INDEX_CACHE.get(indexer)
        if per_line is None:
            per_line = {}
            _LINE_INDEX_CACHE[indexer] = per_line
        cached = per_line.get(line)
        if cached is None:
            cached = _build_line_index(device, line, lines)
            per_line[line] = cached
        return cached
    except TypeError:
        return _build_line_index(device, line, lines)


def resolve_ibn_refs(device: Device, line: int) -> GiraIbnRefs | None:
    """Resolve the top-level ``_IBN_S{line + 1}_*`` parameter ref IDs on ``device``."""
    idx = _line_index(device, line)
    return idx.ibn if idx is not None else None


def resolve_ecg_name_refs(device: Device, line: int) -> dict[int, str]:
    """Resolve ``{short_address: ref_id}`` for per-ECG ``_Allg_IBN Bezeichnung EVG`` names."""
    idx = _line_index(device, line)
    return dict(idx.ecg_names) if idx is not None else {}


def resolve_sensor_name_refs(device: Device, line: int) -> dict[int, str]:
    """Resolve ``{short_address: ref_id}`` for per-sensor ``_IBN_Sensoren Bezeichnung`` names."""
    idx = _line_index(device, line)
    return dict(idx.sensor_names) if idx is not None else {}


def _read_text_param(device: Device, ref_id: str, local_ref: str | None = None) -> str:
    dynamic = device.dynamic_ui
    if dynamic is None:
        return ""
    value = dynamic.get_parameter_ref(ref_id)
    if value is None:
        local = local_ref if local_ref is not None else dynamic.local_ref_id(ref_id)
        value = dynamic.indexer.default_value(local)
    return value if isinstance(value, str) else ""


def _read_int_param(
    device: Device, ref_id: str | None, local_ref: str | None = None
) -> int | None:
    if ref_id is None:
        return None
    raw = _read_text_param(device, ref_id, local_ref).strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _module_full_ref(inst_id: str, md_id: str, local: str) -> str:
    return (
        inst_id + local[len(md_id) :]
        if local.startswith(md_id + "_")
        else f"{inst_id}_{local}"
    )


def read_ecg_names(device: Device, line: int = 0) -> dict[int, str]:
    """Read saved per-ECG names (``short_address -> name``) for ``line``."""
    idx = _line_index(device, line)
    if idx is None or not idx.ecg_names:
        return {}
    names: dict[int, str] = {}
    for sa, ref_id in idx.ecg_names.items():
        val = _read_text_param(device, ref_id, ref_id)
        if val:
            names[sa] = val
    return names


def read_sensor_names(device: Device, line: int = 0) -> dict[int, str]:
    """Read saved per-sensor names (``short_address -> name``) for ``line``."""
    idx = _line_index(device, line)
    if idx is None or not idx.sensor_names:
        return {}
    names: dict[int, str] = {}
    for sa, ref_id in idx.sensor_names.items():
        val = _read_text_param(device, ref_id, ref_id)
        if val:
            names[sa] = val
    return names


def read_group_names(device: Device, line: int = 0) -> dict[int, str]:
    """Read saved per-group names (``1..32 -> name``) from active group module instances."""
    return {
        grp.group_no: grp.name
        for grp in read_line_config(device, line).groups
        if grp.name
    }


def _read_group_scope(
    device: Device,
    inst_id: str,
    md_id: str,
    scope_locals: tuple[str, ...],
) -> GiraGroupScope:
    dynamic = device.dynamic_ui
    if dynamic is None or not scope_locals:
        return GiraGroupScope.DIM
    for local in scope_locals:
        full_ref = _module_full_ref(inst_id, md_id, local)
        stored = dynamic.get_parameter_ref(full_ref)
        if isinstance(stored, str) and stored.strip().isdigit():
            try:
                return GiraGroupScope(int(stored.strip()))
            except ValueError:
                pass
    first = scope_locals[0]
    val = _read_int_param(device, _module_full_ref(inst_id, md_id, first), first)
    if val is not None:
        try:
            return GiraGroupScope(val)
        except ValueError:
            pass
    return GiraGroupScope.DIM


def _read_single_device_type(
    device: Device,
    inst_id: str,
    md_id: str,
    dt8_local: str | None,
    nodt8_local: str | None,
) -> int:
    dynamic = device.dynamic_ui
    if dynamic is None:
        return 254
    for local in (dt8_local, nodt8_local):
        if local is None:
            continue
        full_ref = _module_full_ref(inst_id, md_id, local)
        stored = dynamic.get_parameter_ref(full_ref)
        if isinstance(stored, str) and stored.strip().isdigit():
            return int(stored.strip())
    for local in (dt8_local, nodt8_local):
        if local is None:
            continue
        val = _read_int_param(device, _module_full_ref(inst_id, md_id, local), local)
        if val is not None:
            return val
    return 254


def read_line_config(device: Device, line: int = 0) -> GiraLineConfig:
    """Read project-parameter-driven line config (mode, groups, single devices, scenes, defaults)."""
    idx = _line_index(device, line)
    dynamic = device.dynamic_ui
    if idx is None or dynamic is None:
        return GiraLineConfig(line=line)

    mode_int = _read_int_param(device, idx.addressing_mode_ref, idx.addressing_mode_ref)
    addressing_mode: GiraAddressingMode | None = None
    if mode_int is not None:
        try:
            addressing_mode = GiraAddressingMode(mode_int)
        except ValueError:
            addressing_mode = None

    compat_int = _read_int_param(device, idx.compat_mode_ref, idx.compat_mode_ref)
    adapt_int = _read_int_param(
        device, idx.adapt_brightness_ref, idx.adapt_brightness_ref
    )
    multi_int = _read_int_param(device, idx.multi_group_ref, idx.multi_group_ref)

    groups_by_no: dict[int, GiraConfiguredGroup] = {}
    singles_by_no: dict[int, GiraConfiguredSingleDevice] = {}
    get_instances = getattr(dynamic, "get_module_instances", None)
    get_args = getattr(dynamic, "get_module_instance_arguments", None)
    if callable(get_instances) and callable(get_args):
        instances: Any = get_instances()
        args_map: Any = get_args()
        for inst_id, md_id in instances:
            if md_id not in idx.group_name_by_md and md_id not in idx.group_scope_by_md:
                continue
            inst_args = args_map.get(inst_id, ())
            kind: str | None = None
            channel_no: int | None = None
            for arg_ref, arg_val in inst_args:
                if arg_ref.endswith("_A-7"):
                    kind = arg_val
                elif arg_ref.endswith("_A-3") and arg_val.isdigit():
                    channel_no = int(arg_val)
            if channel_no is None:
                continue
            name_local = idx.group_name_by_md.get(md_id)
            raw_name = (
                _read_text_param(
                    device, _module_full_ref(inst_id, md_id, name_local), name_local
                ).strip()
                if name_local is not None
                else ""
            )
            if kind == "0" and 1 <= channel_no <= MAX_GROUPS_PER_LINE:
                name = "" if raw_name.lower() in _GENERIC_GROUP_NAMES else raw_name
                scope = _read_group_scope(
                    device, inst_id, md_id, idx.group_scope_by_md.get(md_id, ())
                )
                groups_by_no[channel_no] = GiraConfiguredGroup(
                    group_no=channel_no, name=name, scope=scope
                )
            elif kind == "1" and 1 <= channel_no <= MAX_ECG_PER_LINE:
                name = "" if raw_name.lower() in _GENERIC_DEVICE_NAMES else raw_name
                dev_type = _read_single_device_type(
                    device,
                    inst_id,
                    md_id,
                    idx.device_type_dt8_by_md.get(md_id),
                    idx.device_type_nodt8_by_md.get(md_id),
                )
                sa_ref = idx.single_sa_refs.get(channel_no)
                assigned_ref = idx.single_assigned_refs.get(channel_no)
                sa_val = _read_int_param(device, sa_ref, sa_ref)
                short_address = (
                    sa_val - 1
                    if sa_val is not None and 1 <= sa_val <= MAX_ECG_PER_LINE
                    else None
                )
                singles_by_no[channel_no] = GiraConfiguredSingleDevice(
                    device_no=channel_no,
                    name=name,
                    device_type=dev_type,
                    short_address=short_address,
                    short_address_ref=sa_ref,
                    assigned=assigned_ref is None
                    or _read_int_param(device, assigned_ref, assigned_ref) == 1,
                    assigned_ref=assigned_ref,
                )

    scenes: list[GiraConfiguredScene] = []
    scenes_enabled = (
        _read_int_param(device, idx.scene_enable_ref, idx.scene_enable_ref) == 1
    )
    if scenes_enabled:
        scene_count = (
            _read_int_param(device, idx.scene_count_ref, idx.scene_count_ref) or 0
        )
        scene_count = max(0, min(MAX_CONFIGURED_SCENES, scene_count))
        for slot in range(1, scene_count + 1):
            name_ref = idx.scene_name_refs.get(slot)
            num_ref = idx.scene_number_refs.get(slot)
            scene_name = (
                _read_text_param(device, name_ref, name_ref).strip()
                if name_ref is not None
                else ""
            )
            scene_no = _read_int_param(device, num_ref, num_ref)
            if scene_no is None or not 1 <= scene_no <= 64:
                scene_no = slot
            scenes.append(
                GiraConfiguredScene(slot=slot, scene_no=scene_no, name=scene_name)
            )

    return GiraLineConfig(
        line=line,
        addressing_mode=addressing_mode,
        groups=tuple(groups_by_no[no] for no in sorted(groups_by_no)),
        single_devices=tuple(singles_by_no[no] for no in sorted(singles_by_no)),
        scenes=tuple(scenes),
        compatibility_mode=compat_int == 1,
        adapt_brightness=True if adapt_int is None else adapt_int == 1,
        allow_multiple_groups=multi_int == 1,
    )


def format_group_labels(
    groups: Iterable[int],
    group_names: Mapping[int, str] | None = None,
) -> str:
    """Format 1-based group numbers with optional names (e.g. ``8 (Bad), 16``)."""
    parts: list[str] = []
    for grp in groups:
        name = group_names.get(grp, "").strip() if group_names else ""
        parts.append(f"{grp} ({name})" if name else str(grp))
    return ", ".join(parts) if parts else "-"


def _max_name_bytes(device: Device, ref_id: str) -> int:
    dynamic = device.dynamic_ui
    if dynamic is None:
        return MAX_NAME_BYTES
    indexer = dynamic.indexer
    pref = indexer.parameter_refs.get(ref_id)
    param = indexer.parameters.get(pref.ref_id) if pref is not None else None
    param_types = getattr(indexer, "parameter_types", None)
    pt: object = (
        cast("Mapping[str, object]", param_types).get(param.parameter_type)
        if param is not None and isinstance(param_types, Mapping)
        else None
    )
    choice = getattr(pt, "choice", None)
    size_in_bit = getattr(choice, "size_in_bit", None)
    if isinstance(size_in_bit, int) and size_in_bit >= 8:
        return size_in_bit // 8
    return MAX_NAME_BYTES


def save_ecg_name(
    project: ProjectService,
    device: Device,
    line: int,
    short_address: int,
    name: str,
    *,
    label: str,
) -> int:
    """Persist one ECG's ``_Allg_IBN Bezeichnung EVG`` name as a single undo step."""
    S = _strings()
    if not 0 <= short_address < MAX_ECG_PER_LINE:
        raise ValueError(
            S.GIRA_DALI_ERR_SHORT_ADDRESS_RANGE.format(
                max_sa=MAX_ECG_PER_LINE - 1, sa=short_address
            )
        )
    current = project.find_device_by_node_id(device.node_id)
    if current is None:
        raise ValueError(f"Device {device.node_id} not found")
    refs = resolve_ecg_name_refs(current, line)
    ref_id = refs.get(short_address)
    if ref_id is None:
        raise ValueError(
            S.GIRA_DALI_ERR_NO_ECG_NAME_PARAM.format(line=line, sa=short_address)
        )
    max_bytes = _max_name_bytes(current, ref_id)
    if len(name.encode("utf-8")) > max_bytes:
        raise ValueError(S.GIRA_DALI_ERR_ECG_NAME_TOO_LONG.format(max_bytes=max_bytes))
    if _read_text_param(current, ref_id, ref_id) == name:
        return 0
    project.edit_params(current, [(ref_id, name)], mode="raw", label=label)
    return 1


def save_sensor_name(
    project: ProjectService,
    device: Device,
    line: int,
    short_address: int,
    name: str,
    *,
    label: str,
) -> int:
    """Persist one DALI-2 control device's ``_IBN_Sensoren Bezeichnung`` name as one undo step."""
    S = _strings()
    if not 0 <= short_address < MAX_CONTROL_DEVICES_PER_LINE:
        raise ValueError(
            S.GIRA_DALI_ERR_SHORT_ADDRESS_RANGE.format(
                max_sa=MAX_CONTROL_DEVICES_PER_LINE - 1, sa=short_address
            )
        )
    current = project.find_device_by_node_id(device.node_id)
    if current is None:
        raise ValueError(f"Device {device.node_id} not found")
    refs = resolve_sensor_name_refs(current, line)
    ref_id = refs.get(short_address)
    if ref_id is None:
        raise ValueError(
            S.GIRA_DALI_ERR_NO_SENSOR_NAME_PARAM.format(line=line, sa=short_address)
        )
    max_bytes = _max_name_bytes(current, ref_id)
    if len(name.encode("utf-8")) > max_bytes:
        raise ValueError(
            S.GIRA_DALI_ERR_SENSOR_NAME_TOO_LONG.format(max_bytes=max_bytes)
        )
    if _read_text_param(current, ref_id, ref_id) == name:
        return 0
    project.edit_params(current, [(ref_id, name)], mode="raw", label=label)
    return 1


def assign_single_device_sa(
    project: ProjectService,
    device: Device,
    line: int,
    device_no: int,
    short_address: int | None,
    *,
    label: str,
) -> int:
    """Give the single device ``1..64`` the ECG with this short address (``0..63``).

    A single device always has a short address, so ``None`` is refused, and one that another single
    device has is swapped with it, as no two may have the same. The other one stays assigned only
    when both were: else it gets an address no ECG was given to it for."""
    S = _strings()
    if not 1 <= device_no <= MAX_ECG_PER_LINE:
        raise ValueError(
            S.GIRA_DALI_ERR_DEVICE_NO_RANGE.format(
                max_device=MAX_ECG_PER_LINE, device_no=device_no
            )
        )
    if short_address is None:
        raise ValueError(S.GIRA_DALI_SINGLE_DEVICE_KEEPS_ADDRESS)
    if not 0 <= short_address < MAX_ECG_PER_LINE:
        raise ValueError(
            S.GIRA_DALI_ERR_SHORT_ADDRESS_RANGE.format(
                max_sa=MAX_ECG_PER_LINE - 1, sa=short_address
            )
        )
    current = project.find_device_by_node_id(device.node_id)
    if current is None:
        raise ValueError(f"Device {device.node_id} not found")
    cfg = read_line_config(current, line)
    if cfg.addressing_mode is not None and cfg.addressing_mode.is_central:
        raise ValueError(S.GIRA_DALI_CENTRAL_MODE)
    target = next((sd for sd in cfg.single_devices if sd.device_no == device_no), None)
    if target is None or target.short_address_ref is None:
        raise ValueError(
            S.GIRA_DALI_ERR_SINGLE_DEVICE_NOT_CONFIGURED.format(
                device_no=device_no, line=line + 1
            )
        )
    if target.short_address == short_address and target.assigned:
        return 0
    given = [(target, short_address, True)]
    if target.short_address is not None:
        given += [
            (sd, target.short_address, sd.assigned and target.assigned)
            for sd in cfg.single_devices
            if sd.short_address == short_address and sd is not target
        ]
    project_line = read_project_line(current, line)
    if project_line is not None:
        for single, sa, assigned in given:
            ecg = project_line.ecg_by_short_address(sa) if assigned else None
            if ecg is not None and (
                err := validate_single_device_assignment(ecg, single)
            ):
                raise ValueError(err)
    edits = [
        (single.short_address_ref, str(sa + 1))
        for single, sa, _ in given
        if single.short_address_ref is not None
    ]
    edits += [
        (single.assigned_ref, str(int(assigned)))
        for single, _, assigned in given
        if single.assigned_ref is not None and assigned != single.assigned
    ]
    # With calculation: it copies the value to the parameter page of the single device. Not
    # checked like an entry of the user: no page shows whether a single device is assigned.
    project.edit_params(current, edits, mode="transfer", label=label)
    return 1


def _read_raw_param(device: Device, ref_id: str) -> bytes:
    dynamic = device.dynamic_ui
    if dynamic is None:
        raise ValueError("Device dynamic UI is not loaded")
    value = dynamic.get_parameter_ref(ref_id)
    if value is None:
        local = dynamic.local_ref_id(ref_id)
        value = dynamic.indexer.default_value(local)
    if not value:
        raise ValueError(f"Gira IBN parameter {ref_id!r} has no value")
    return decode_ibn_b64(value)


def read_project_line(device: Device, line: int = 0) -> GiraDaliProjectLine | None:
    """Decode one DALI line's saved ``IBN.*`` state from ``device``."""
    refs = resolve_ibn_refs(device, line)
    if refs is None:
        return None
    ctrl_addr = (
        _read_raw_param(device, refs.control_addresses)
        if refs.control_addresses is not None
        else b""
    )
    ctrl_types = (
        _read_raw_param(device, refs.control_instance_types)
        if refs.control_instance_types is not None
        else b""
    )
    ctrl_sub = (
        _read_raw_param(device, refs.control_instance_subinfo)
        if refs.control_instance_subinfo is not None
        else b""
    )
    return build_project_line(
        line,
        project_id_raw=_read_raw_param(device, refs.project_id),
        long_addresses_raw=_read_raw_param(device, refs.long_addresses),
        groups_raw=_read_raw_param(device, refs.groups),
        device_types_raw=_read_raw_param(device, refs.device_types),
        device_subinfo_raw=_read_raw_param(device, refs.device_subinfo),
        control_addresses_raw=ctrl_addr,
        control_instance_types_raw=ctrl_types,
        control_instance_subinfo_raw=ctrl_sub,
    )


def _has_long_addresses(device: Device, ref_id: str | None) -> bool:
    """Whether the table names a lamp or sensor; also when it cannot be read, as it may."""
    value = _read_text_param(device, ref_id) if ref_id is not None else ""
    if not value:
        return False
    try:
        addresses = decode_long_addresses(decode_ibn_b64(value))
    except ValueError:
        return True
    return any(address != UNASSIGNED_LONG_ADDRESS for address in addresses)


def lines_with_devices(device: Device) -> frozenset[int]:
    """The DALI lines (from 0) on which the gateway has long addresses of lamps or sensors; none
    for another device."""
    found: set[int] = set()
    for line in range(line_count(device.app.id if device.app is not None else None)):
        refs = resolve_ibn_refs(device, line)
        if refs is not None and (
            _has_long_addresses(device, refs.long_addresses)
            or _has_long_addresses(device, refs.control_addresses)
        ):
            found.add(line)
    return frozenset(found)


def _has_line_data(device: Device, line: int) -> bool:
    try:
        project_line = read_project_line(device, line)
    except ValueError:
        project_line = None
    if project_line is not None and (project_line.ecgs or project_line.control_devices):
        return True
    if read_ecg_names(device, line) or read_sensor_names(device, line):
        return True
    dynamic = device.dynamic_ui
    idx = _line_index(device, line)
    return (
        dynamic is not None
        and idx is not None
        and any(
            _read_text_param(device, ref) != (dynamic.indexer.default_value(ref) or "")
            for ref in idx.single_sa_refs.values()
        )
    )


def lines_with_device_data(device: Device) -> frozenset[int]:
    """The DALI lines (from 0) for which the gateway has lamps or sensors, names or groups of
    them, or single devices with another short address than the application gives them."""
    lines = line_count(device.app.id if device.app is not None else None)
    return lines_with_devices(device) | {
        line for line in range(lines) if _has_line_data(device, line)
    }


def without_line_data(
    device: Device, params: Iterable[tuple[str, str]], lines: Iterable[int]
) -> list[tuple[str, str]]:
    """The parameter values ``params`` of a gateway with the application of ``device``, without
    what tells for the DALI ``lines`` which lamps and sensors are there and what controls them:
    the project ID, the tables, the names and the short addresses of all single devices, each with
    its status. Never among them is what is calculated from these short addresses: those on the
    pages of the single devices, and the texts and composed names with them."""
    kept = set(lines)
    left_out: set[str] = set()
    for line in range(line_count(device.app.id if device.app is not None else None)):
        idx = _line_index(device, line)
        if idx is not None:
            left_out |= idx.calculated_sa_refs
            if line in kept:
                left_out |= idx.lamp_refs
    return [
        (ref, value)
        for ref, value in params
        if _MODULE_INSTANCE.sub("", ref) not in left_out
    ]


def single_device_values(
    device: Device, params: Iterable[tuple[str, str]], lines: Iterable[int]
) -> dict[str, str]:
    """The short addresses of all single devices of the DALI ``lines``, each with its status, by
    reference, as a gateway with the application of ``device`` and the stored values ``params``
    has them: what is not stored there is at its default."""
    dynamic = device.dynamic_ui
    if dynamic is None:
        return {}
    stored = dict(params)
    values: dict[str, str] = {}
    for line in lines:
        idx = _line_index(device, line)
        if idx is None:
            continue
        for ref in (*idx.single_sa_refs.values(), *idx.single_assigned_refs.values()):
            value = stored.get(ref, dynamic.indexer.default_value(ref))
            if value is not None:
                values[ref] = value
    return values


def build_line_edits(
    device: Device, line_data: GiraDaliLineData
) -> list[tuple[str, str]]:
    """Return minimal ``(ref_id, base64_value)`` pairs to align ``IBN.*`` params with ``line_data``."""
    refs = resolve_ibn_refs(device, line_data.line)
    if refs is None:
        return []

    desired: list[tuple[str, bytes]] = [
        (refs.project_id, line_data.project_id.raw),
        (refs.long_addresses, line_data.long_addresses_raw),
        (refs.groups, line_data.groups_raw),
        (refs.device_types, line_data.device_types_raw),
        (refs.device_subinfo, line_data.device_subinfo_raw),
    ]
    if line_data.control_addresses_raw and refs.control_addresses is not None:
        desired.append((refs.control_addresses, line_data.control_addresses_raw))
    if line_data.control_instance_types_raw and refs.control_instance_types is not None:
        desired.append(
            (refs.control_instance_types, line_data.control_instance_types_raw)
        )
    if (
        line_data.control_instance_subinfo_raw
        and refs.control_instance_subinfo is not None
    ):
        desired.append(
            (refs.control_instance_subinfo, line_data.control_instance_subinfo_raw)
        )

    dynamic = device.dynamic_ui
    if dynamic is None:
        return []
    edits: list[tuple[str, str]] = []
    for ref_id, payload in desired:
        encoded = encode_ibn_b64(payload)
        if dynamic.get_parameter_ref(ref_id) != encoded:
            edits.append((ref_id, encoded))
    return edits


def _edits_for_moved_ecgs(
    device: Device, line: int, places: Mapping[int, int]
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """The edits that take the names and the single devices along with ECGs that move, by their
    old short addresses in ``places``, each to another one. What was at a place taken goes where
    one got free."""
    places = dict(places)
    for start in places.keys() - set(places.values()):
        end = places[start]
        while end in places:
            end = places[end]
        places[end] = start
    refs = resolve_ecg_name_refs(device, line)
    names = {
        places[sa]: _read_text_param(device, ref, ref)
        for sa, ref in refs.items()
        if sa in places
    }
    name_edits = [
        (refs[sa], name)
        for sa, name in names.items()
        if sa in refs and name != _read_text_param(device, refs[sa], refs[sa])
    ]
    single_edits = [
        (single.short_address_ref, str(places[single.short_address] + 1))
        for single in read_line_config(device, line).single_devices
        if single.short_address_ref is not None
        and single.short_address is not None
        and places.get(single.short_address, single.short_address)
        != single.short_address
    ]
    return name_edits, single_edits


def save_project_line(
    project: ProjectService,
    device: Device,
    line_data: GiraDaliLineData,
    *,
    label: str,
    places: Mapping[int, int] | None = None,
) -> int:
    """Persist ``line_data`` into ``device``'s ``IBN.*`` project parameters as one undo step,
    with the names and single devices of the ECGs that move (``places``: new short addresses by
    old ones).

    Returns the number of parameter references updated (0 if already identical or unsupported).
    """
    current = project.find_device_by_node_id(device.node_id)
    if current is None:
        return 0
    names, singles = (
        _edits_for_moved_ecgs(current, line_data.line, places) if places else ([], [])
    )
    edits = build_line_edits(current, line_data) + names + singles
    if not edits:
        return 0
    # The short address of a single device is copied to its parameter page by calculation.
    project.edit_params(current, edits, mode="edit" if singles else "raw", label=label)
    return len(edits)


@dataclass(frozen=True, slots=True)
class GiraProgrammed:
    """What a scan was made after: the project's line when the programming began, and what of it
    the gateway got."""

    line: GiraDaliProjectLine
    addresses: bool = False
    groups: bool = True
    # Only this ECG got its groups.
    short_address: int | None = None


def scan_for_project(
    project: ProjectService,
    device: Device,
    scan: GiraDaliBusLine,
    *,
    programmed: GiraProgrammed | None = None,
) -> tuple[GiraDaliLineData, tuple[int, ...]]:
    """``scan`` as the project takes it over, and the short addresses at which the gateway has
    other types than the project until the next download.

    ``programmed``: the scan was made after this. Groups alone leave the project as it is, also
    what was changed there since then: it only takes over the project id and ECGs it does not
    know yet. Short addresses just programmed are those of the gateway, also when that was
    undone, and the ECGs keep groups changed meanwhile. They also keep the types of the project
    (see :func:`~xknxeditor.dali.gira.with_project_types`). Those for which the gateway told
    other ones then keep them in later scans too, while the project is open."""
    lamps = project.dali_lamps
    only = (
        None if programmed is not None else lamps.own_types(device.node_id, scan.line)
    )
    current = project.find_device_by_node_id(device.node_id)
    project_line = None if current is None else read_project_line(current, scan.line)
    if project_line is None or (only is not None and not only):
        return scan, ()
    line_data, kept = with_project_types(scan, project_line, only=only)
    if programmed is not None:
        lamps.keep_own_types(
            device.node_id,
            scan.line,
            (ecg.long_address for ecg in line_data.ecgs if ecg.short_address in kept),
        )
        if not programmed.addresses:
            known = with_new_ecgs(
                project_line,
                scan,
                programmed.line,
                short_address=programmed.short_address,
            )
            return with_project_id(known, scan.project_id), kept
        line_data = with_groups_after_programming(
            line_data, programmed.line, project_line, written=programmed.groups
        )
    return line_data, kept


def sync_bus_to_project(
    project: ProjectService,
    device: Device,
    scan: GiraDaliBusLine,
    *,
    label: str,
    programmed: GiraProgrammed | None = None,
) -> tuple[int, tuple[int, ...]]:
    """Persist ``scan`` into ``device``'s ``IBN.*`` project parameters as one undo step, with the
    types of :func:`scan_for_project`. Returns the number of parameters updated and the short
    addresses at which the gateway has other types until the next download."""
    line_data, kept = scan_for_project(project, device, scan, programmed=programmed)
    places: dict[int, int] = {}
    current = project.find_device_by_node_id(device.node_id)
    if programmed is not None and programmed.addresses and current is not None:
        # Moved back in the project, such as with an undo, while they were programmed.
        now = read_project_line(current, scan.line)
        ecgs = [ecg for ecg in now.ecgs if ecg.present] if now is not None else []
        new = {ecg.long_address: ecg.short_address for ecg in line_data.ecgs}
        known = Counter(ecg.long_address for ecg in ecgs)
        places = {
            ecg.short_address: new[ecg.long_address]
            for ecg in ecgs
            # Which one moved is not known for two with the same long address.
            if known[ecg.long_address] == 1
            and new.get(ecg.long_address, ecg.short_address) != ecg.short_address
        }
    return (
        save_project_line(project, device, line_data, label=label, places=places),
        kept,
    )


async def program_groups(
    programmer: Any,
    project_line: GiraDaliProjectLine,
    *,
    project_id: GiraProjectId | None,
    short_address: int | None = None,
    include_sensors: bool = False,
    timeout: float = 60.0,
    on_write: Callable[[], object] = lambda: None,
) -> GiraDaliBusLine:
    """Give the ECGs, or only the one at ``short_address``, the groups of ``project_line``, and
    scan the line. Nothing is written when the gateway has other ECGs at these short addresses,
    as after a search that was not taken over, or a move in the project that was not programmed;
    ``on_write`` is called before the first write otherwise."""
    try:
        return await program_group_assignments(
            programmer,
            project_line.groups_raw,
            long_addresses_raw=project_line.long_addresses_raw,
            line=project_line.line,
            project_id=project_id,
            short_address=short_address,
            include_sensors=include_sensors,
            timeout=timeout,
            on_write=on_write,
        )
    except GiraMisplacedEcgsError as exc:
        text, found = (
            # Programming the short addresses does not help an ECG the gateway does not know.
            (_strings().GIRA_DALI_ERR_ECGS_UNKNOWN, exc.unknown)
            if exc.unknown
            else (_strings().GIRA_DALI_ERR_ECGS_MOVED, exc.moved)
        )
        raise ValueError(text.format(addresses=", ".join(map(str, found)))) from exc


def _load_project_line_for_edit(
    project: ProjectService,
    device: Device,
    line: int,
) -> tuple[Device, GiraDaliProjectLine, GiraLineConfig]:
    current = project.find_device_by_node_id(device.node_id)
    if current is None:
        raise ValueError(f"Device {device.node_id} not found")
    project_line = read_project_line(current, line)
    if project_line is None:
        raise ValueError(_strings().GIRA_DALI_ERR_NO_IBN_PARAMS)
    return current, project_line, read_line_config(current, line)


def edit_ecg_groups(
    project: ProjectService,
    device: Device,
    line: int,
    short_address: int,
    groups: Iterable[int],
    *,
    allow_multiple_groups: bool | None = None,
    update_project_id: bool = False,
    label: str,
) -> GiraDaliProjectLine:
    """Update group memberships for ``short_address`` on ``line`` and persist atomically."""
    S = _strings()
    if not 0 <= short_address < MAX_ECG_PER_LINE:
        raise ValueError(
            S.GIRA_DALI_ERR_SHORT_ADDRESS_RANGE.format(
                max_sa=MAX_ECG_PER_LINE - 1, sa=short_address
            )
        )
    target_groups = tuple(sorted(set(groups)))
    for grp_no in target_groups:
        if not 1 <= grp_no <= MAX_GROUPS_PER_LINE:
            raise ValueError(
                S.GIRA_DALI_ERR_GROUP_NUMBER_RANGE.format(
                    max_group=MAX_GROUPS_PER_LINE, group=grp_no
                )
            )
    current, project_line, cfg = _load_project_line_for_edit(project, device, line)
    if cfg.addressing_mode is not None and cfg.addressing_mode.is_central:
        raise ValueError(S.GIRA_DALI_CENTRAL_MODE)
    existing = project_line.ecg_by_short_address(short_address)
    existing_groups = existing.groups if existing is not None else ()
    added_groups = [g for g in target_groups if g not in existing_groups]
    if added_groups:
        allow_multi = (
            cfg.allow_multiple_groups
            if allow_multiple_groups is None
            else allow_multiple_groups
        )
        group_cfgs = {g.group_no: g for g in cfg.groups}
        single_sas = frozenset(
            sd.short_address
            for sd in cfg.single_devices
            if sd.short_address is not None and sd.assigned
        )
        candidate_ecg = GiraDaliEcg(
            short_address=short_address,
            long_address=existing.long_address if existing is not None else 0,
            device_types=existing.device_types if existing is not None else (),
            device_subinfo=existing.device_subinfo if existing is not None else (),
            groups=target_groups,
        )
        for grp_no in added_groups:
            err = validate_group_assignment(
                candidate_ecg,
                grp_no,
                project_line.groups.get(grp_no, ()),
                group_config=group_cfgs.get(grp_no),
                allow_multiple_groups=allow_multi,
                single_device_sas=single_sas,
            )
            if err is not None:
                raise ValueError(err)
    updated = with_ecg_groups(project_line, short_address, target_groups)
    if update_project_id and updated != project_line:
        updated = with_project_id(updated, generate_project_id())
    save_project_line(project, current, updated, label=label)
    return updated


def edit_group_members(
    project: ProjectService,
    device: Device,
    line: int,
    group: int,
    members: Iterable[int],
    *,
    allow_multiple_groups: bool | None = None,
    update_project_id: bool = False,
    label: str,
) -> GiraDaliProjectLine:
    """Replace the member bitmap for ``group`` (``1..32``) on ``line`` and persist atomically."""
    S = _strings()
    if not 1 <= group <= MAX_GROUPS_PER_LINE:
        raise ValueError(
            S.GIRA_DALI_ERR_GROUP_NUMBER_RANGE.format(
                max_group=MAX_GROUPS_PER_LINE, group=group
            )
        )
    target_members = tuple(sorted(set(members)))
    for sa in target_members:
        if not 0 <= sa < MAX_ECG_PER_LINE:
            raise ValueError(
                S.GIRA_DALI_ERR_SHORT_ADDRESS_RANGE.format(
                    max_sa=MAX_ECG_PER_LINE - 1, sa=sa
                )
            )
    current, project_line, cfg = _load_project_line_for_edit(project, device, line)
    if cfg.addressing_mode is not None and cfg.addressing_mode.is_central:
        raise ValueError(S.GIRA_DALI_CENTRAL_MODE)
    existing_members = project_line.groups.get(group, ())
    added_members = [sa for sa in target_members if sa not in existing_members]
    if added_members:
        allow_multi = (
            cfg.allow_multiple_groups
            if allow_multiple_groups is None
            else allow_multiple_groups
        )
        group_cfg = next((g for g in cfg.groups if g.group_no == group), None)
        single_sas = frozenset(
            sd.short_address
            for sd in cfg.single_devices
            if sd.short_address is not None and sd.assigned
        )
        running_members = [sa for sa in existing_members if sa in target_members]
        for sa in added_members:
            existing = project_line.ecg_by_short_address(sa)
            ecg = (
                existing
                if existing is not None
                else GiraDaliEcg(short_address=sa, long_address=0)
            )
            err = validate_group_assignment(
                ecg,
                group,
                tuple(running_members),
                group_config=group_cfg,
                allow_multiple_groups=allow_multi,
                single_device_sas=single_sas,
            )
            if err is not None:
                raise ValueError(err)
            running_members.append(sa)
    updated = with_group_members(project_line, group, target_members)
    if update_project_id and updated != project_line:
        updated = with_project_id(updated, generate_project_id())
    save_project_line(project, current, updated, label=label)
    return updated


def move_or_swap_project_ecg(
    project: ProjectService,
    device: Device,
    line: int,
    source_sa: int,
    target_sa: int,
    *,
    update_project_id: bool = False,
    label: str,
) -> GiraDaliProjectLine:
    """Move or swap an ECG short address (plus saved name and single-device SA) atomically."""
    current, project_line, _ = _load_project_line_for_edit(project, device, line)
    updated = move_or_swap_ecg(project_line, source_sa, target_sa)
    if update_project_id and updated != project_line:
        updated = with_project_id(updated, generate_project_id())
    places = {source_sa: target_sa} if source_sa != target_sa else {}
    save_project_line(project, current, updated, label=label, places=places)
    return updated


def remove_project_ecg(
    project: ProjectService,
    device: Device,
    line: int,
    short_address: int,
    *,
    update_project_id: bool = False,
    label: str,
) -> GiraDaliProjectLine:
    """Remove an ECG from ``line``'s project tables. A single device keeps its short address, as it
    always has one, but is no longer assigned: assign another ECG to it."""
    current, project_line, cfg = _load_project_line_for_edit(project, device, line)
    updated = remove_ecg(project_line, short_address)
    if update_project_id and updated != project_line:
        updated = with_project_id(updated, generate_project_id())
    edits = build_line_edits(current, updated)
    edits += [
        (sd.assigned_ref, "0")
        for sd in cfg.single_devices
        if sd.assigned_ref is not None
        and sd.assigned
        and sd.short_address == short_address
    ]
    if edits:
        project.edit_params(current, edits, mode="raw", label=label)
    return updated


def parse_group_list(text: str) -> tuple[int, ...]:
    """Parse comma/space-separated 1-based group numbers (``1..32``) into sorted unique ints."""
    stripped = text.strip()
    if not stripped:
        return ()
    S = _strings()
    groups: set[int] = set()
    for token in stripped.replace(",", " ").split():
        try:
            num = int(token)
        except ValueError as exc:
            raise ValueError(
                S.GIRA_DALI_ERR_INVALID_GROUP_NUMBER.format(token=token)
            ) from exc
        if not 1 <= num <= MAX_GROUPS_PER_LINE:
            raise ValueError(
                S.GIRA_DALI_ERR_GROUP_NUMBER_RANGE.format(
                    max_group=MAX_GROUPS_PER_LINE, group=num
                )
            )
        groups.add(num)
    return tuple(sorted(groups))


__all__ = [
    "MAX_CONFIGURED_SCENES",
    "MAX_ECGS_HIGH_GROUP",
    "MAX_NAME_BYTES",
    "GiraAddressingMode",
    "GiraConfiguredGroup",
    "GiraConfiguredScene",
    "GiraConfiguredSingleDevice",
    "GiraGroupScope",
    "GiraIbnRefs",
    "GiraLineConfig",
    "assign_single_device_sa",
    "build_line_edits",
    "device_type_label",
    "ecg_colour_capabilities",
    "edit_ecg_groups",
    "edit_group_members",
    "format_group_labels",
    "group_scope_label",
    "instance_type_label",
    "lines_with_device_data",
    "lines_with_devices",
    "move_or_swap_project_ecg",
    "parse_group_list",
    "read_ecg_names",
    "read_group_names",
    "read_line_config",
    "read_project_line",
    "read_sensor_names",
    "remove_project_ecg",
    "resolve_ecg_name_refs",
    "resolve_ibn_refs",
    "resolve_sensor_name_refs",
    "save_ecg_name",
    "save_project_line",
    "save_sensor_name",
    "scan_for_project",
    "single_device_type_label",
    "single_device_values",
    "sync_bus_to_project",
    "validate_group_assignment",
    "validate_single_device_assignment",
    "without_line_data",
]
