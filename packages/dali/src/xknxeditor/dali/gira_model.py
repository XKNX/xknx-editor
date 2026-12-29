"""Data models, constants, enums, and transport protocols for Gira/Insta DALI gateways."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import IntEnum, IntFlag
from typing import Literal, Protocol

_APP = re.compile(r"(M-[0-9A-F]{4}_A-[0-9A-F]{4})-([0-9A-F]{2})-[0-9A-F]{4}(?:-.*)?$")

# The supported applications: how many DALI lines, in which versions, and which of those versions
# carry the DALI-2 control device (sensor) tables. The manufacturer belongs to it, Eelectron and
# Johnson Controls have other gateways with the same numbers. Insta makes all of these gateways:
# the product data of the siblings has the parameters, group objects and load procedure of Gira's
# C030/C031 v2.1 or v2.2 (v2.A those of v2.2), only names, hint texts and pictures differ. That they
# take the same DALI commands is assumed from this. Even of Gira's C030-22, only scan, test and
# search were tried on a real gateway. Compare the product data before adding another one.
_LINES: dict[str, tuple[int, frozenset[str], frozenset[str]]] = {
    "M-0008_A-C030": (2, frozenset(("21", "22")), frozenset(("22",))),  # Gira 2112 00
    "M-0008_A-C031": (1, frozenset(("21", "22")), frozenset(("22",))),  # Gira 2111 00
    "M-0004_A-C030": (
        2,
        frozenset(("21", "22")),
        frozenset(("22",)),
    ),  # Jung 30128 1S DA2 R
    "M-0004_A-C031": (
        1,
        frozenset(("21", "22")),
        frozenset(("22",)),
    ),  # Jung 30064 1S DA2 R
    "M-0009_A-E80A": (2, frozenset(("21", "22")), frozenset(("22",))),  # Hager TYFS672D
    "M-0009_A-E809": (1, frozenset(("21", "22")), frozenset(("22",))),  # Hager TYFS671D
    "M-008E_A-C030": (
        2,
        frozenset(("21", "22")),
        frozenset(("22",)),
    ),  # Steinel DALI128 KNX-S
    "M-008E_A-C031": (
        1,
        frozenset(("21", "22")),
        frozenset(("22",)),
    ),  # Steinel DALI64 KNX-S
    "M-001E_A-C030": (
        2,
        frozenset(("21", "22")),
        frozenset(("22",)),
    ),  # Feller 36163-02-A.REG
    "M-001E_A-C031": (
        1,
        frozenset(("21", "22")),
        frozenset(("22",)),
    ),  # Feller 36163-01-A.REG
    "M-00C9_A-10CB": (
        2,
        frozenset(("10", "11")),
        frozenset(("11",)),
    ),  # Elsner 70583 (KNX DALI L2)
    "M-00C9_A-10CA": (
        1,
        frozenset(("10", "11")),
        frozenset(("11",)),
    ),  # Elsner 70584 (KNX DALI L1)
    "M-000A_A-C030": (2, frozenset(("2A",)), frozenset(("2A",))),  # Insta 64546032
    "M-000A_A-C031": (1, frozenset(("2A",)), frozenset(("2A",))),  # Insta 64545032
    "M-021B_A-C030": (2, frozenset(("2A",)), frozenset(("2A",))),  # Stiliger 15006.2
    "M-021B_A-C031": (1, frozenset(("2A",)), frozenset(("2A",))),  # Stiliger 15006.1
    "M-00A0_A-C030": (
        2,
        frozenset(("22",)),
        frozenset(("22",)),
    ),  # Blumotix BX-DALIPRO2
    "M-0346_A-C030": (2, frozenset(("22",)), frozenset(("22",))),  # Casambi CGW-KNX-02
    "M-0346_A-C031": (1, frozenset(("22",)), frozenset(("22",))),  # Casambi CGW-KNX-01
}

# Interface-object index per DALI line (object type 0xC352): object 11 = line 0 (S1), 12 = S2.
LINE_OBJECT_INDEX_BASE = 11
LINE_OBJECT_TYPE = 0xC352

MAX_ECG_PER_LINE = 64
MAX_GROUPS_PER_LINE = 32
MAX_CONTROL_DEVICES_PER_LINE = 64
MAX_INSTANCES_PER_CONTROL_DEVICE = 32
DEVICE_TYPES_SLOTS_PER_ECG = 10

UNASSIGNED_LONG_ADDRESS = 0xFFFFFF
UNUSED_TYPE_BYTE = 0xFF
PROJECT_ID_LENGTH = 6
LONG_ADDRESS_BYTES = 3
GROUP_BITMAP_BYTES = 8
DEVICE_TYPES_ENTRY_BYTES = DEVICE_TYPES_SLOTS_PER_ECG

# Property IDs on interface objects 11 and 12 (object type 0xC352).
PID_COMMISSIONING = 209
PID_EVG_ADDRESSES = 210
PID_EVG_GROUP_ASSIGNMENTS = 211
PID_PROJECT_DEVICE_ID = 212
PID_TEST = 213
PID_DEVICETYPES = 214
PID_DEVICETYPES_SUBINFO = 215
PID_CONTROL_DEVICE_ADDRESSES = 216
PID_CONTROL_DEVICE_INSTANCE_TYPES = 217
PID_CONTROL_DEVICE_INSTANCE_SUBINFO = 218


class GiraCommissioningCommand(IntEnum):
    """Commissioning commands exposed via ``PID 209``."""

    IDLE = 0
    SEARCH_DALI_EVGS = 1
    DELETE_GROUP_ASSIGNMENTS = 2
    UPDATE_GROUP_ASSIGNMENTS = 3
    UPDATE_SHORT_ADDRESSES = 4
    RESET_DALI_EVGS = 5
    LOCK = 6
    SEARCH_DALI_CONTROL_DEVICES = 9
    RESET_DALI_CONTROL_DEVICES = 11


class GiraFunctionState(IntEnum):
    """Execution state byte returned by ``PID 209`` and ``PID 213`` status readbacks."""

    ACTIVE = 0
    COMPLETE = 1
    ERROR = 2


class GiraLockState(IntEnum):
    """Lock state returned in ``PID 209`` byte 3 when command is ``LOCK``."""

    FREE = 0
    ACTIVE = 1
    RELEASING = 2
    REQUESTING = 3
    ERROR = 4


class GiraTestFunction(IntEnum):
    """``PID 213`` function codes for EVG/channel/scene/control-device testing and queries."""

    SWITCH_SELECTED_EVGS = 1
    BLINK_SELECTED_EVGS = 2
    EMERGENCY_IDENT_SELECTED_EVGS = 3
    SWITCH_EVG = 10
    SET_EVG_BRIGHTNESS = 12
    READ_EVG_BRIGHTNESS = 13
    READ_EVG_STATE = 14
    SET_EVG_CT_BRIGHTNESS = 15
    READ_EVG_COLOUR_TEMP = 16
    SET_EVG_COLOUR_BRIGHTNESS = 17
    READ_EVG_COLOUR = 18
    SWITCH_CHANNEL = 20
    SET_CHANNEL_BRIGHTNESS = 22
    READ_CHANNEL_BRIGHTNESS = 23
    DIMM_CHANNEL = 24
    SET_CHANNEL_CT = 25
    READ_CHANNEL_COLOUR_TEMP = 26
    SET_CHANNEL_COLOUR = 27
    READ_CHANNEL_COLOUR = 28
    ACTIVATE_SCENE = 40
    LEARN_SCENE = 41
    IDENTIFY_SELECTED_CONTROL_DEVICES = 80


class GiraChannelType(IntEnum):
    """Channel target selector for ``PID 213`` channel commands (``20..28``)."""

    GROUP = 0
    SINGLE_DEVICE = 1


class GiraColourType(IntEnum):
    """Colour format selector for ``PID 213`` colour commands (``17, 18, 27, 28``)."""

    RGB = 0
    RGBW = 1


class GiraDimmDirection(IntEnum):
    """Relative dimming direction bits for ``PID 213`` ``DIMM_CHANNEL`` (``24``)."""

    DOWN = 0
    UP = 8


class GiraSearchFlag(IntFlag):
    """Bitflags for ``PID 209`` ``SEARCH_DALI_EVGS`` (command ``1``)."""

    COMPATIBILITY = 0x01
    PARTIAL = 0x02
    ADAPT_BRIGHTNESS = 0x04


class GiraEvgStatusFlag(IntFlag):
    """Bitflags returned by ``PID 213`` ``READ_EVG_STATE`` (DALI IEC 62386-102 status byte)."""

    GEAR_FAILURE = 0x01
    LAMP_FAILURE = 0x02
    LAMP_ON = 0x04
    LIMIT_ERROR = 0x08
    FADE_RUNNING = 0x10
    RESET_STATE = 0x20
    MISSING_SHORT_ADDRESS = 0x40
    POWER_CYCLE_SEEN = 0x80


class FunctionProgrammer(Protocol):
    """Transport subset needed for read-only scans plus ``PID 213`` function property queries."""

    def property_chunk_size(self, element_size: int) -> int: ...

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes: ...

    async def function_property_raw(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        command: bool,
    ) -> bytes: ...


class GiraDaliProgrammer(FunctionProgrammer, Protocol):
    """Full transport protocol needed for Gira DALI scans, ``PID 213`` commands, and commissioning."""

    async def write_property(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        count: int = 1,
        start_index: int = 1,
        verify: bool = True,
        resend: bool = True,
    ) -> bytes: ...


def line_count(app_id: str | None) -> int:
    """Return number of DALI lines for a supported Gira/Insta gateway app, else 0."""
    match = _APP.fullmatch(app_id.upper()) if app_id else None
    if match is None:
        return 0
    entry = _LINES.get(match[1])
    return entry[0] if entry is not None and match[2] in entry[1] else 0


def is_gira_dali(app_id: str | None) -> bool:
    """Whether ``app_id`` is a supported Gira/Insta DALI gateway application."""
    return line_count(app_id) > 0


def supports_dali2_sensors(app_id: str | None) -> bool:
    """Whether ``app_id`` corresponds to an application with DALI-2 control device tables."""
    match = _APP.fullmatch(app_id.upper()) if app_id else None
    if match is None:
        return False
    entry = _LINES.get(match[1])
    return entry is not None and match[2] in entry[2]


def object_index_for_line(line: int, *, total_lines: int = 2) -> int:
    """Return KNX interface object index for zero-based ``line`` (11 = S1, 12 = S2)."""
    if total_lines not in (1, 2):
        raise ValueError(f"Gira DALI total_lines must be 1 or 2, got {total_lines}")
    if line < 0 or line >= total_lines:
        raise ValueError(f"Gira DALI line must be in 0..{total_lines - 1}, got {line}")
    return LINE_OBJECT_INDEX_BASE + line


def validate_short_address(short_address: int) -> int:
    """Validate 0-based short address ``0..63`` and return its 1-based EVG number."""
    if not 0 <= short_address < MAX_ECG_PER_LINE:
        raise ValueError(
            f"Short address must be in 0..{MAX_ECG_PER_LINE - 1}, got {short_address}"
        )
    return short_address + 1


@dataclass(frozen=True, slots=True)
class GiraCommissioningState:
    """Decoded 4-byte state from ``PID 209`` (``COMMISSIONING``)."""

    command: int
    arg1: int
    arg2: int
    state: int
    raw: bytes

    @property
    def is_idle(self) -> bool:
        """Whether the gateway commissioning state machine is currently idle."""
        if self.command == GiraCommissioningCommand.IDLE:
            return True
        if self.command == GiraCommissioningCommand.LOCK:
            return self.state in (GiraLockState.FREE, GiraLockState.ACTIVE)
        return self.state != GiraFunctionState.ACTIVE


@dataclass(frozen=True, slots=True)
class GiraProjectId:
    """6-byte commissioning timestamp ``[YY, MM, DD, hh, mm, ss]`` from ``PID 212`` / ``_IBN_S*_Projekt ID``."""

    raw: bytes = b"\x00" * PROJECT_ID_LENGTH

    def __post_init__(self) -> None:
        if len(self.raw) != PROJECT_ID_LENGTH:
            raise ValueError(
                f"ProjektID must be {PROJECT_ID_LENGTH} bytes, got {len(self.raw)}"
            )

    @property
    def is_set(self) -> bool:
        """True when any byte is non-zero."""
        return any(self.raw)

    def as_tuple(self) -> tuple[int, int, int, int, int, int]:
        """Return ``(year_2digit, month, day, hour, minute, second)``."""
        return (
            self.raw[0],
            self.raw[1],
            self.raw[2],
            self.raw[3],
            self.raw[4],
            self.raw[5],
        )

    @property
    def timestamp_text(self) -> str | None:
        """Human-readable ``YYYY-MM-DD HH:MM:SS`` string, hex if non-calendar, or None when unset."""
        if not self.is_set:
            return None
        yy, mm, dd, hh, mi, ss = self.as_tuple()
        if 1 <= mm <= 12 and 1 <= dd <= 31 and hh <= 23 and mi <= 59 and ss <= 59:
            return f"20{yy:02d}-{mm:02d}-{dd:02d} {hh:02d}:{mi:02d}:{ss:02d}"
        return self.raw.hex()


@dataclass(frozen=True, slots=True)
class GiraDaliEcg:
    """One commissioned or present DALI ECG on a line (short address ``0..63``)."""

    short_address: int
    long_address: int
    device_types: tuple[int, ...] = ()
    device_subinfo: tuple[int, ...] = ()
    groups: tuple[int, ...] = ()
    device_types_raw: bytes = b"\xff" * DEVICE_TYPES_ENTRY_BYTES
    device_subinfo_raw: bytes = b"\xff" * DEVICE_TYPES_ENTRY_BYTES

    @property
    def present(self) -> bool:
        return self.long_address != UNASSIGNED_LONG_ADDRESS

    @property
    def long_address_hex(self) -> str:
        return f"{self.long_address:06X}"


@dataclass(frozen=True, slots=True)
class GiraDaliControlDeviceInstance:
    """One DALI-2 control device instance (``0..31``) from ``PID 217`` / ``PID 218``."""

    instance: int
    instance_type: int
    subinfo: int

    @property
    def subinfo_bytes(self) -> tuple[int, int]:
        return (self.subinfo >> 8) & 0xFF, self.subinfo & 0xFF


@dataclass(frozen=True, slots=True)
class GiraDaliControlDevice:
    """One DALI-2 control device (sensor) on a line (short address ``0..63``)."""

    short_address: int
    long_address: int
    instances: tuple[GiraDaliControlDeviceInstance, ...] = ()

    @property
    def present(self) -> bool:
        return self.long_address != UNASSIGNED_LONG_ADDRESS

    @property
    def long_address_hex(self) -> str:
        return f"{self.long_address:06X}"


@dataclass(frozen=True, slots=True)
class GiraDaliLineData:
    """Decoded DALI line state + raw property images (common to bus scan and project storage)."""

    line: int
    project_id: GiraProjectId
    long_addresses_raw: bytes
    groups_raw: bytes
    device_types_raw: bytes
    device_subinfo_raw: bytes
    control_addresses_raw: bytes = b""
    control_instance_types_raw: bytes = b""
    control_instance_subinfo_raw: bytes = b""
    ecgs: tuple[GiraDaliEcg, ...] = ()
    groups: dict[int, tuple[int, ...]] = field(
        default_factory=dict[int, tuple[int, ...]]
    )
    control_devices: tuple[GiraDaliControlDevice, ...] = ()

    @property
    def has_control_device_tables(self) -> bool:
        return bool(self.control_addresses_raw)

    def ecg_by_short_address(self, short_address: int) -> GiraDaliEcg | None:
        """Return the ECG at *short_address* if present on this line."""
        for ecg in self.ecgs:
            if ecg.short_address == short_address:
                return ecg
        return None


@dataclass(frozen=True, slots=True)
class GiraDaliBusLine(GiraDaliLineData):
    """Read-only snapshot scanned from a live Gira/Insta DALI gateway interface object."""

    object_index: int = LINE_OBJECT_INDEX_BASE
    commissioning: GiraCommissioningState = field(
        default_factory=lambda: GiraCommissioningState(0, 0, 0, 0, b"\x00\x00\x00\x00")
    )


@dataclass(frozen=True, slots=True)
class GiraDaliProjectLine(GiraDaliLineData):
    """Decoded DALI line state read from a project's ``_IBN_S{1,2}_*`` parameters."""


@dataclass(frozen=True, slots=True)
class GiraEvgLiveState:
    """Live EVG operational state and brightness read via ``PID 213`` (strictly read-only)."""

    line: int
    short_address: int
    status_flags: int
    state_complete: bool
    state_error: bool
    brightness: int | None = None
    brightness_complete: bool = False
    brightness_error: bool = False

    @property
    def gear_failure(self) -> bool:
        return bool(self.status_flags & GiraEvgStatusFlag.GEAR_FAILURE)

    @property
    def lamp_failure(self) -> bool:
        return bool(self.status_flags & GiraEvgStatusFlag.LAMP_FAILURE)

    @property
    def lamp_on(self) -> bool:
        return bool(self.status_flags & GiraEvgStatusFlag.LAMP_ON)

    @property
    def limit_error(self) -> bool:
        return bool(self.status_flags & GiraEvgStatusFlag.LIMIT_ERROR)

    @property
    def fade_running(self) -> bool:
        return bool(self.status_flags & GiraEvgStatusFlag.FADE_RUNNING)

    @property
    def reset_state(self) -> bool:
        return bool(self.status_flags & GiraEvgStatusFlag.RESET_STATE)

    @property
    def missing_short_address(self) -> bool:
        return bool(self.status_flags & GiraEvgStatusFlag.MISSING_SHORT_ADDRESS)

    @property
    def power_cycle_seen(self) -> bool:
        return bool(self.status_flags & GiraEvgStatusFlag.POWER_CYCLE_SEEN)

    @property
    def has_fault(self) -> bool:
        return self.gear_failure or self.lamp_failure or self.missing_short_address


@dataclass(frozen=True, slots=True)
class GiraEvgColourTemp:
    """Live EVG colour temperature (Kelvin) read via ``PID 213`` ``READ_EVG_COLOUR_TEMP``."""

    line: int
    short_address: int
    kelvin: int | None
    complete: bool
    error: bool


@dataclass(frozen=True, slots=True)
class GiraEvgColour:
    """Live EVG RGB/RGBW colour read via ``PID 213`` ``READ_EVG_COLOUR``."""

    line: int
    short_address: int
    colour_type: GiraColourType
    red: int
    green: int
    blue: int
    white: int
    complete: bool
    error: bool


@dataclass(frozen=True, slots=True)
class GiraBlinkState:
    """Active/stopped identification state returned by ``PID 213`` functions ``2`` and ``80``."""

    line: int
    short_addresses: tuple[int, ...]
    active: bool


@dataclass(frozen=True, slots=True)
class GiraSearchResult:
    """Decoded discovery summary returned by ``PID 209`` ``SEARCH_DALI_*`` commands.

    The numbers and the state are ``None`` when the gateway was idle again before it showed them:
    the search has ended then, and only a scan tells what is there."""

    line: int
    total_found: int | None
    new_found: int | None
    state: GiraFunctionState | None
    raw: bytes


@dataclass(frozen=True, slots=True)
class GiraChannelState:
    """Live DALI group or single-device channel readback from ``PID 213`` functions ``23, 26, 28``."""

    line: int
    channel_type: GiraChannelType
    channel_no: int
    brightness: int | None = None
    kelvin: int | None = None
    colour: tuple[int, int, int, int] | None = None
    colour_type: GiraColourType | None = None
    complete: bool = False
    error: bool = False


@dataclass(frozen=True, slots=True)
class GiraDaliEcgDiff:
    """Difference for one ECG short address between bus scan and saved project."""

    short_address: int
    status: Literal["only_on_bus", "only_in_project", "changed"]
    bus_long_address: int | None
    project_long_address: int | None
    bus_device_types: tuple[int, ...] = ()
    project_device_types: tuple[int, ...] = ()
    bus_subinfo: tuple[int, ...] = ()
    project_subinfo: tuple[int, ...] = ()
    bus_groups: tuple[int, ...] = ()
    project_groups: tuple[int, ...] = ()
    changed_fields: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class GiraDaliGroupDiff:
    """Group membership delta for one DALI group (``1..32``)."""

    group: int
    only_on_bus: tuple[int, ...] = ()
    only_in_project: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class GiraDaliLineDiff:
    """Comparison summary between a bus scan and a project's saved ``IBN.*`` state."""

    line: int
    project_id_matches: bool
    bus_project_id: GiraProjectId
    project_project_id: GiraProjectId
    ecg_diffs: tuple[GiraDaliEcgDiff, ...] = ()
    group_diffs: tuple[GiraDaliGroupDiff, ...] = ()
    sensors_differ: bool = False

    @property
    def in_sync(self) -> bool:
        return (
            self.project_id_matches
            and not self.ecg_diffs
            and not self.group_diffs
            and not self.sensors_differ
        )
