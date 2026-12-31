"""The 10-byte frames the gateway exchanges through the properties of its DALI object:
requests (DALI commands, B.E.G. commands and values, gateway control), the answers
and the information frames of an addressing run. Pure encoding and decoding."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import IntEnum

from xknxeditor.dali.beg.blob import DaliDevice, Gateway
from xknxeditor.dali.beg.parameters import group_word

FRAME_LENGTH = 10

# Properties of the DALI object; frames are read and written one element at a time.
PID_BASE_INFO = 101
PID_SERIAL = 102
PID_STATUS = 103
PID_COMMAND = 104
PID_ANSWER = 105
PID_ADDITIONAL_INFO = 106
PID_ADDITIONAL_INFO2 = 107
PID_CG_PRESENCE = 108
PID_CD_PRESENCE = 109
# Properties of the device object (object index 0).
PID_ORDER_NUMBER = 15
PID_HARDWARE_TYPE = 78

DEVICES_PER_BUS = 64
CD_OFFSET = 64
"""Index offset of control devices in the information frames and presence lists."""

_SINGLE = 0x30
_TWICE = 0x20
_STANDARD = 0x00
_BEG = 0x08

_HARDWARE_VERSIONS = {1: "1.1", 5: "1.2", 2: "2.0", 21: "2.1", 22: "2.2", 23: "2.3"}

# DALI device types an announced "next device type" may name.
_KNOWN_DEVICE_TYPES = frozenset(
    {
        *range(11),
        *range(19, 27),
        *range(100, 115),
        119,
        120,
        121,
        *range(123, 130),
        *range(132, 137),
        140,
        141,
        254,
    }
)


class ControlCode(IntEnum):
    """Codes of the gateway control frames."""

    START_ADDRESSING_NEW_INIT = 0x00
    START_ADDRESSING = 0x01
    STOP_ADDRESSING = 0x02
    RESET_DALI = 0x03
    QUERY_VERSION = 0x04
    QUERY_BUS_STATUS = 0x08
    QUERY_PB_GROUP = 0x0B
    DOWNLOAD_TC_INFO = 0x64
    RESET_DEVICE = 0xEF
    INIT_DEVICE = 0xF0
    EXTEND_QUERY_TIME = 0xF1
    MASS_SET_EEPROM = 0xF2
    SET_EEPROM = 0xF3
    READ_EEPROM = 0xF4
    RESET_UPLOAD_FRAMES = 0xF5
    READ_UPLOAD_FRAMES = 0xF6
    REMOTE_READ_START = 0xF7
    REMOTE_READ_STOP = 0xF8
    SEND_ONE_BYTE_ANSWER = 0xF9
    SEND_THREE_BYTES_ANSWER = 0xFA
    DOWNLOAD_START = 0xFB
    DOWNLOAD_BASE_INFO = 0xFC
    DOWNLOAD_GROUP_INFO = 0xFD
    DOWNLOAD_COMPLETE = 0xFE
    RESET_BUS_LOCK = 0xFF


CONTROL_ANSWERS = frozenset(
    {
        ControlCode.QUERY_VERSION,
        ControlCode.QUERY_BUS_STATUS,
        ControlCode.QUERY_PB_GROUP,
        ControlCode.READ_EEPROM,
        ControlCode.READ_UPLOAD_FRAMES,
    }
)
"""Control codes the gateway answers in the answer property."""


def object_index(hw_version: str) -> int:
    """The interface object index of the DALI object for a gateway hardware version."""
    return 101 if hw_version in ("1.1", "1.2") else 7


def device_index(bus: int, index: int) -> int:
    """The property element of device ``index`` (0 to 63 control gear, 64 to 127
    control devices) in the information properties."""
    return bus * DEVICES_PER_BUS + 1 + index


def bus_index(bus: int) -> int:
    """The property element of a DALI line in the status, answer and presence
    properties."""
    return bus + 1


def cg_address(address: int, *, command: bool = True) -> int:
    """The address byte of a control gear frame: short address 0 to 63, group
    0x80 to 0x8F or broadcast 254; ``command`` False gives the direct arc power form."""
    base = 1 if command else 0
    if address == 254:
        return base | 254
    if address & 0x80:
        return base | (0x1E & (address << 1)) | 0x80
    return base | (0x7E & (address << 1))


def cd_address(address: int) -> int:
    """The address byte of a control device frame: short address 0 to 63, group
    0x80 to 0x9F, broadcast 254 or unaddressed broadcast 253."""
    if address in (254, 253):
        return 1 | address
    if address & 0x80:
        return 1 | (0x3E & (address << 1)) | 0x80
    return 1 | (0x7E & (address << 1))


def _frame(bus: int, twice: bool, kind: int, length: int, data: Sequence[int]) -> bytes:
    head = (bus << 4) | (5 if twice else 1)
    second = (_TWICE if twice else _SINGLE) | kind | length
    body = [value & 0xFF for value in data]
    return bytes([head & 0xFF, second, *body, *([0] * (8 - len(body)))])


def cg_frame(bus: int, address: int, opcode: int, *, twice: bool = False) -> bytes:
    """A 16-bit control gear command; ``address`` is the address byte."""
    return _frame(bus, twice, _STANDARD, 2, (address, opcode))


def cd_frame(
    bus: int, address: int, first: int, second: int, *, twice: bool = False
) -> bytes:
    """A 24-bit control device command; ``address`` is the address byte."""
    return _frame(bus, twice, _STANDARD, 3, (address, first, second))


BEG_QUERIES = frozenset({*range(29, 73), *range(95, 102)})
"""B.E.G. command codes that are answered."""

_BEG_VALUES_TWICE = frozenset({*range(3, 44), 46})


def beg_command_frame(bus: int, address: int, code: int, *, cd: bool = True) -> bytes:
    """A B.E.G. command (code 0x00 to 0x67) to a device by short address, group or
    broadcast, for a control device or a control gear."""
    byte = cg_address(address)
    if not cd:
        byte &= 0xFE
    return _frame(bus, False, _BEG, 3, (byte, code, 0xFF))


def beg_value_frame(
    bus: int, address: int, code: int, values: Sequence[int], *, cd: bool = True
) -> bytes:
    """A B.E.G. value (code 0x00 to 0x2F, up to three bytes) to a device; parameter
    values and the start of a test are sent twice."""
    byte = cg_address(address, command=False)
    if not cd:
        byte |= 1
    data = (*values, 0, 0, 0)[:3]
    return _frame(bus, code in _BEG_VALUES_TWICE, _BEG, 6, (byte, code, *data, 0xFF))


def control_frame(bus: int, code: int, value: int = 0) -> bytes:
    """A gateway control frame with a 32-bit value."""
    return control_bytes_frame(
        bus, code, (*(value & 0xFFFFFFFF).to_bytes(4, "little"), 0, 0)
    )


def control_bytes_frame(bus: int, code: int, data: Sequence[int]) -> bytes:
    """A gateway control frame with six data bytes."""
    if len(data) != 6:
        raise ValueError("a control frame carries six data bytes")
    return bytes(
        [((bus << 4) | 3) & 0xFF, 6, 1, code, *(value & 0xFF for value in data)]
    )


def binding_device_frames(
    gateway: Gateway, device: DaliDevice, *, single: bool = False
) -> tuple[bytes, ...]:
    """The device-number table entries of one device: base, group and colour
    temperature information, and when only this device is downloaded the request to
    initialise it. Empty for a device that is virtual, not addressed or not bound."""
    if device.virtual or device.short_address == 255 or device.device_number == 0:
        return ()
    slot = device.device_number - 1
    bus = device.line
    group = group_word(device)
    kind = device.next_type2 if gateway.main_type in (3, 4, 6) else 12
    tc_min = 2700 if device.tc_min in (0, 65535) else device.tc_min
    tc_max = 6500 if device.tc_max in (0, 65535) else device.tc_max
    frames = [
        control_bytes_frame(
            bus,
            ControlCode.DOWNLOAD_BASE_INFO,
            (
                slot,
                device.short_address,
                device.device_type,
                device.min_level,
                device.next_type1,
                0,
            ),
        ),
        control_bytes_frame(
            bus,
            ControlCode.DOWNLOAD_GROUP_INFO,
            (slot, group, group >> 8, kind, device.feature, 0),
        ),
        control_bytes_frame(
            bus,
            ControlCode.DOWNLOAD_TC_INFO,
            (slot, tc_min, tc_min >> 8, tc_max, tc_max >> 8, 0),
        ),
    ]
    if single:
        frames.append(
            control_bytes_frame(bus, ControlCode.INIT_DEVICE, (slot, 0, 0, 0, 0, 0))
        )
    return tuple(frames)


def binding_frames(gateway: Gateway, bus: int = 0) -> tuple[bytes, ...]:
    """The download of the whole device-number table: start, the entries of every
    bound device in device order, complete."""
    frames = [control_frame(bus, ControlCode.DOWNLOAD_START)]
    for device in gateway.devices:
        frames.extend(binding_device_frames(gateway, device))
    frames.append(control_frame(bus, ControlCode.DOWNLOAD_COMPLETE))
    return tuple(frames)


def unbinding_frames(bus: int, device_number: int) -> tuple[bytes, ...]:
    """The removal of a device number (1 to 64) from the table: reset, then
    initialise the entry."""
    data = (device_number - 1, 0, 0, 0, 0, 0)
    return (
        control_bytes_frame(bus, ControlCode.RESET_DEVICE, data),
        control_bytes_frame(bus, ControlCode.INIT_DEVICE, data),
    )


def _valid(frame: bytes) -> bool:
    return len(frame) == FRAME_LENGTH


def _kind(frame: bytes) -> int:
    return frame[0] & 0x0F


def _type(frame: bytes) -> int:
    return frame[1] >> 4


def _length(frame: bytes) -> int:
    return frame[1] & 7


@dataclass(frozen=True, slots=True)
class CommandAnswer:
    """The answer to a DALI or B.E.G. command. ``answer_type``: 0 none, 1 not
    received, 2 received, 3 invalid frame. The address and command bytes echo the
    request."""

    bus: int
    beg: bool
    answer_type: int
    data: bytes
    address: int
    command: int
    command2: int

    @property
    def received(self) -> bool:
        return self.answer_type == 2


def decode_command_answer(frame: bytes) -> CommandAnswer | None:
    """The answer to a command read from the answer property, or None for another
    frame."""
    if not _valid(frame) or _kind(frame) != 2 or _type(frame) not in (7, 8):
        return None
    length = _length(frame)
    if length < 3:
        return None
    end = 2 + length - 3
    data = frame[2:end]
    return CommandAnswer(
        bus=frame[0] >> 4,
        beg=_type(frame) == 8,
        answer_type=data[0] if data else 0,
        data=bytes(data[1:]),
        address=frame[end],
        command=frame[end + 1],
        command2=frame[end + 2],
    )


@dataclass(frozen=True, slots=True)
class ControlAnswer:
    """The answer to a gateway control frame."""

    bus: int
    address: int
    code: int
    data: bytes


def decode_control_answer(frame: bytes) -> ControlAnswer | None:
    """The answer to a control frame read from the answer property, or None for
    another frame."""
    if not _valid(frame) or _kind(frame) != 4 or frame[1] & 0x80 or _length(frame) < 3:
        return None
    return ControlAnswer(
        bus=frame[0] >> 4,
        address=frame[2],
        code=frame[3],
        data=bytes(frame[4 : 4 + _length(frame) - 2]),
    )


def confirm_device_type(next_type1: int, next_type2: int) -> int:
    """The device type of a device that announces two "next device types": the
    higher of two control gear types, else the control gear type, else a known
    type (the second first), else 255."""
    if next_type1 <= 10 and next_type2 <= 10:
        return max(next_type1, next_type2)
    if next_type1 <= 10:
        return next_type1
    if next_type2 <= 10:
        return next_type2
    if next_type2 in _KNOWN_DEVICE_TYPES:
        return next_type2
    if next_type1 in _KNOWN_DEVICE_TYPES:
        return next_type1
    return 255


def _address(index: int) -> tuple[int, bool]:
    return (index - CD_OFFSET, True) if index >= CD_OFFSET else (index, False)


@dataclass(frozen=True, slots=True)
class BaseInfo:
    """The base information of a device found by addressing."""

    short_address: int
    cd: bool
    device_type: int
    reported_type: int
    """The type byte as sent; 255 when the type came from the next device types."""
    status: int
    next_type1: int
    next_type2: int
    major_version: int
    minor_version: int


@dataclass(frozen=True, slots=True)
class AddressingFinished:
    """The end of an addressing run. ``code``: 0 normal, 1 address programming
    error, 2 procedure error, 3 stopped, 4 bus locked, 5 bus error, 6 unknown,
    7 compare error, 8 compare endless loop, 9 more than 64 devices, 10 randomise
    error, 11 Bluetooth dropped."""

    code: int

    @property
    def failed(self) -> bool:
        """Whether the run ended with an error the app reports (not 0 or 4)."""
        return self.code not in (0, 4)


@dataclass(frozen=True, slots=True)
class SerialNumber:
    """The serial number of a device found by addressing."""

    short_address: int
    cd: bool
    serial0: int
    serial1: int


@dataclass(frozen=True, slots=True)
class AdditionalInfo:
    """Part number, random address and colour features of a device."""

    short_address: int
    cd: bool
    part_number: int
    random_h: int
    random_m: int
    random_l: int
    feature: int
    """The colour features; the app keeps them only for colour control lamps."""


@dataclass(frozen=True, slots=True)
class ColourTemperatureRange:
    """The colour temperature range of a device in Kelvin (both 0 when unknown)."""

    short_address: int
    cd: bool
    tc_min: int
    tc_max: int


type InfoFrame = (
    BaseInfo
    | AddressingFinished
    | SerialNumber
    | AdditionalInfo
    | ColourTemperatureRange
)


def _base_info(frame: bytes) -> BaseInfo | AddressingFinished:
    index, reported, old_version, status, next1, next2, major, minor = frame[2:10]
    if index == 0xFF:
        return AddressingFinished(reported)
    if major == 0 and minor == 0:
        major, minor = divmod(old_version, 10)
    short_address, cd = _address(index)
    device_type = reported if reported != 0xFF else confirm_device_type(next1, next2)
    return BaseInfo(
        short_address, cd, device_type, reported, status, next1, next2, major, minor
    )


def _additional_info(frame: bytes) -> AdditionalInfo:
    short_address, cd = _address(frame[2])
    part_number = frame[5] | frame[4] << 8 | frame[3] << 16
    if part_number > 99999:
        part_number = int((part_number - 5745728) / 10)
    return AdditionalInfo(
        short_address, cd, part_number, frame[6], frame[7], frame[8], frame[9]
    )


def _colour_range(frame: bytes) -> ColourTemperatureRange:
    short_address, cd = _address(frame[2])
    mirek_max = (frame[3] << 8) + frame[4]
    mirek_min = (frame[5] << 8) + frame[6]
    if mirek_max == 0 or mirek_min == 0:
        return ColourTemperatureRange(short_address, cd, 0, 0)
    return ColourTemperatureRange(
        short_address, cd, 1000000 // mirek_max, 1000000 // mirek_min
    )


def _serial(frame: bytes) -> SerialNumber:
    short_address, cd = _address(frame[1] & 0x7F)
    return SerialNumber(
        short_address,
        cd,
        int.from_bytes(frame[2:6], "little"),
        int.from_bytes(frame[6:10], "little"),
    )


def decode_info_frame(frame: bytes) -> InfoFrame | None:
    """A frame of the base information, serial number, additional information or
    status property, or None for any other frame."""
    if not _valid(frame):
        return None
    if _kind(frame) == 2:
        kind = _type(frame)
        if kind == 2:
            return _base_info(frame)
        if kind == 11:
            return _additional_info(frame)
        if kind == 15:
            return _colour_range(frame)
    elif _kind(frame) == 4 and frame[1] & 0x80:
        return _serial(frame)
    return None


def device_present(base_info: bytes) -> bool:
    """Whether a base information frame read for an address describes a device."""
    return (
        len(base_info) == FRAME_LENGTH
        and base_info[0] != 0
        and any(base_info[i] for i in (3, 4, 6, 7, 8, 9))
    )


def present_indexes(cg: bytes, cd: bytes = b"") -> tuple[int, ...]:
    """The device indexes (control gear 0 to 63, control devices 64 to 127) the
    presence bitmaps mark."""
    found: list[int] = []
    for offset, bitmap in ((0, cg), (CD_OFFSET, cd)):
        for byte_index, byte in enumerate(bitmap[:8]):
            found.extend(
                offset + 8 * byte_index + bit for bit in range(8) if byte & (1 << bit)
            )
    return tuple(found)


@dataclass(frozen=True, slots=True)
class AddressingStatus:
    """The addressing status property: ``code`` is meaningful once finished."""

    finished: bool
    code: int


def decode_status(data: bytes) -> AddressingStatus:
    """The value of the addressing status property."""
    if len(data) < 4:
        return AddressingStatus(False, 0)
    return AddressingStatus(data[0] != 0, data[3])


def hardware_version(data: bytes) -> str | None:
    """The gateway hardware version from the hardware type property, or None when the
    value does not belong to a known DALI gateway."""
    if len(data) != 6 or data[2] != 0x74:
        return None
    return _HARDWARE_VERSIONS.get(data[3])
