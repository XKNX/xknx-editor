"""
What ``xknx.io.usb`` takes from other parts of xknx that xknx 4.1.1 lacks.

- The xknx PR #2025 (KNX USB interfaces): ``xknx.exceptions.CouldNotParseUSBFrame``,
  ``ResourceCEMIServerPropertyId.PID_CEMI_SERVER_SNA`` and
  ``ResourceRFMediumPropertyId.PID_RF_DOMAIN_ADDRESS``.
- The xknx PR #2043 (KNX RF): ``xknx.cemi.rf`` (``RFMediumInfo``, ``RFSignalStrength``,
  ``check_rf_domain_address()``), and ``CEMIInfo.items()``, ``CEMIInfo.rf_medium_info()``
  and ``CEMIInfo.with_rf_medium_info()``, here functions taking the ``CEMIInfo``. Its
  ``CEMIFrame.from_knx()`` takes the NPDU length of a frame mapped from KNX RF from the
  frame; for xknx 4.1.1 ``with_rf_npdu_length()`` puts it into a received frame.
- The xknx PR #2044 (cEMI Transport Layer): ``CEMIErrorCode.CEMI_ERROR_ACCESS_DENIED``.

Drop this module for them once the editor requires an xknx release with those PRs.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

from xknx.cemi.cemi_frame import CEMIInfo
from xknx.cemi.const import CEMIMessageCode
from xknx.exceptions import CouldNotParseCEMI, XKNXException
from xknx.profile.const import ResourcePropertyId


class CouldNotParseUSBFrame(XKNXException):
    """Exception class for a wrong HID report or KNX USB transfer frame."""

    def __init__(self, description: str = "") -> None:
        """Initialize CouldNotParseUSBFrame class."""
        super().__init__()
        self.description = description

    def __str__(self) -> str:
        """Return object as readable string."""
        return f'<CouldNotParseUSBFrame description="{self.description}" />'


class CEMIServerPropertyId(ResourcePropertyId):
    """The cEMI Server Object property xknx 4.1.1's ``ResourceCEMIServerPropertyId`` lacks."""

    PID_CEMI_SERVER_SNA = 57  # PDT_UNSIGNED_CHAR


class RFMediumPropertyId(ResourcePropertyId):
    """The RF Medium Object properties of the copy, as xknx 4.1.1's
    ``ResourceRFMediumPropertyId`` lacks PID_RF_DOMAIN_ADDRESS."""

    PID_RF_MULTI_TYPE = 51  # PDT_GENERIC_01
    PID_RF_DOMAIN_ADDRESS = 56  # PDT_GENERIC_06


# xknx PR #2044: CEMIErrorCode.CEMI_ERROR_ACCESS_DENIED - KNX v03 - USB TL for Secure
# devices AN203 - §2.5.2: property access not allowed due to enabled security
CEMI_ERROR_ACCESS_DENIED = 0x0B
CEMI_ERROR_ACCESS_DENIED_NAME = "CEMI_ERROR_ACCESS_DENIED"


# xknx PR #2043: xknx.cemi.rf

# cEMI additional information type "RF medium information" and its length
RF_MEDIUM_INFO_TYPE = 0x02
RF_MEDIUM_INFO_LENGTH = 8
# KNX Serial Number / Domain Address: void, the interface inserts its own
VOID_SERIAL_NUMBER_OR_DOMAIN_ADDRESS = bytes(6)
# Data Link Layer frame number: void, the interface inserts its own
VOID_FRAME_NUMBER = 0xFF
# valid frame numbers besides the void one; 8…254 are reserved
_MAX_FRAME_NUMBER = 7


class RFSignalStrength(IntEnum):
    """Received signal strength of an RF frame."""

    VOID = 0b00
    WEAK = 0b01
    MEDIUM = 0b10
    STRONG = 0b11


@dataclass(frozen=True, slots=True)
class RFMediumInfo:
    """
    RF medium information of a cEMI L_Data frame - KNX v01.04.02 - External Message Interface 03.06.03 - §4.1.4.3.2.

    `serial_number_or_domain_address` is the sender's KNX Serial Number when the
    frame is a system broadcast (the cEMI "system broadcast" flag is 0) and the
    Domain Address otherwise. `signal_strength` is measured by the interface on
    reception, `retransmitter_signal_strength` the lowest one a retransmitter saw.
    `frame_number` is 0…7, or 255 (void) for the interface's own one.
    """

    serial_number_or_domain_address: bytes = VOID_SERIAL_NUMBER_OR_DOMAIN_ADDRESS
    frame_number: int = VOID_FRAME_NUMBER
    route_last: bool = False
    signal_strength: RFSignalStrength = RFSignalStrength.VOID
    retransmitter_signal_strength: RFSignalStrength = RFSignalStrength.VOID
    battery_ok: bool = True
    unidirectional: bool = False

    @classmethod
    def from_knx(cls, data: bytes) -> RFMediumInfo:
        """
        Parse the 8 octets of the information (without type and length).

        The RF-Info octet: bit 7 Route Last, bit 6 unused in cEMI (always 0), bits 5…4
        the signal strength at the interface, bits 3…2 the lowest one of a
        retransmitter, bit 1 battery ok, bit 0 unidirectional sender - KNX v01.04.02 -
        External Message Interface 03.06.03 - §4.1.4.3.2.
        """
        if len(data) != RF_MEDIUM_INFO_LENGTH:
            raise ValueError(f"RF medium information has 8 octets, not {len(data)}")
        info = data[0]
        return cls(
            serial_number_or_domain_address=bytes(data[1:7]),
            frame_number=data[7],
            route_last=bool(info & 0x80),
            signal_strength=RFSignalStrength((info >> 4) & 0x03),
            retransmitter_signal_strength=RFSignalStrength((info >> 2) & 0x03),
            battery_ok=bool(info & 0x02),
            unidirectional=bool(info & 0x01),
        )

    def to_knx(self) -> bytes:
        """
        Serialize with type and length, as additional information of a cEMI frame.

        Raise ValueError for a frame number of 8…254, with which an interface
        discards the L_Data.req, and for a KNX Serial Number / Domain Address that
        is not 6 octets.
        """
        if len(self.serial_number_or_domain_address) != 6:
            raise ValueError(
                "A KNX Serial Number or Domain Address has 6 octets, not "
                f"{len(self.serial_number_or_domain_address)}"
            )
        if (
            not 0 <= self.frame_number <= _MAX_FRAME_NUMBER
            and self.frame_number != VOID_FRAME_NUMBER
        ):
            raise ValueError(
                f"RF frame number {self.frame_number} is reserved: 0…7 or 255 (void)"
            )
        info = (
            (0x80 if self.route_last else 0)
            | self.signal_strength << 4
            | self.retransmitter_signal_strength << 2
            | (0x02 if self.battery_ok else 0)
            | (0x01 if self.unidirectional else 0)
        )
        return (
            bytes((RF_MEDIUM_INFO_TYPE, RF_MEDIUM_INFO_LENGTH, info))
            + self.serial_number_or_domain_address
            + bytes((self.frame_number,))
        )


def check_rf_domain_address(rf_domain_address: bytes) -> bytes:
    """
    Return a Domain Address to set; raise ValueError when it is none.

    A Domain Address has 6 octets (PDT_GENERIC_06 - KNX v01.10.01 - Resources
    03.05.01 - §4.3.32), and 000000000000h is the void one ("no valid DoA" -
    KNX v01.04.02 - External Message Interface 03.06.03 - §4.1.4.3.2).
    """
    if len(rf_domain_address) != 6:
        raise ValueError(
            f"An RF Domain Address has 6 octets, not {len(rf_domain_address)}"
        )
    if rf_domain_address == VOID_SERIAL_NUMBER_OR_DOMAIN_ADDRESS:
        raise ValueError("The RF Domain Address 000000000000 is the void one")
    return bytes(rf_domain_address)


# xknx PR #2043: CEMIInfo.items(), .rf_medium_info() and .with_rf_medium_info()


def cemi_info_items(info: CEMIInfo) -> list[tuple[int, bytes]]:
    """
    Return the additional information as (type id, information) pairs.

    Each one is a type id, a length octet and that many octets - KNX v01.04.02 -
    External Message Interface 03.06.03 - §4.1.4.3.1. Raise CouldNotParseCEMI
    when the octets are not made up of such entries.
    """
    entries: list[tuple[int, bytes]] = []
    position = 0
    end = len(info.raw)
    while position < end:
        if position + 2 > end:
            raise CouldNotParseCEMI(
                f"Additional information ends within an entry: {info.raw.hex()}"
            )
        length = info.raw[position + 1]
        if position + 2 + length > end:
            raise CouldNotParseCEMI(
                f"Additional information longer than its block: {info.raw.hex()}"
            )
        entries.append(
            (info.raw[position], info.raw[position + 2 : position + 2 + length])
        )
        position += 2 + length
    return entries


def rf_medium_info(info: CEMIInfo) -> RFMediumInfo | None:
    """
    Return the RF medium information (type 02h); None without one.

    KNX v01.04.02 - External Message Interface 03.06.03 - §4.1.4.3.2. Raise
    CouldNotParseCEMI when the additional information is malformed.
    """
    for info_type, data in cemi_info_items(info):
        if info_type != RF_MEDIUM_INFO_TYPE:
            continue
        if len(data) != RF_MEDIUM_INFO_LENGTH:
            raise CouldNotParseCEMI(
                f"RF medium information has 8 octets, not {len(data)}: {info.raw.hex()}"
            )
        return RFMediumInfo.from_knx(data)
    return None


def with_rf_medium_info(info: CEMIInfo, medium_info: RFMediumInfo) -> CEMIInfo:
    """
    Return `info` with `medium_info` in place of an RF medium information it has.

    The entries stay sorted in ascending order of their type ids - KNX v01.04.02 -
    External Message Interface 03.06.03 - §4.1.4.3.1. Raise CouldNotParseCEMI
    when the additional information is malformed.
    """
    entries = [
        (info_type, data)
        for info_type, data in cemi_info_items(info)
        if info_type != RF_MEDIUM_INFO_TYPE
    ]
    added = medium_info.to_knx()
    raw = b""
    for info_type, data in entries:
        if added and info_type > RF_MEDIUM_INFO_TYPE:
            raw += added
            added = b""
        raw += bytes((info_type, len(data))) + data
    return CEMIInfo(raw + added)


# xknx PR #2043: CEMIFrame.from_knx() of an L_Data frame mapped to or from KNX RF

_L_DATA_CODES = frozenset(
    {
        CEMIMessageCode.L_DATA_REQ.value,
        CEMIMessageCode.L_DATA_CON.value,
        CEMIMessageCode.L_DATA_IND.value,
    }
)


def with_rf_npdu_length(raw_cemi: bytes) -> bytes:
    """
    Return a cEMI L_Data frame mapped from KNX RF with its NPDU length 'L' as the frame has it.

    A frame mapped to or from KNX RF - one with RF medium information - carries 00h in
    'L' - KNX v01.04.02 - External Message Interface 03.06.03 - §4.1.5.3.2 NOTE 1,
    §4.1.5.4.2, §4.1.5.4.3. The xknx PR #2043 ignores 'L' of such a frame and takes
    the length from the frame; xknx 4.1.1's ``CEMIFrame.from_knx()`` refuses it. So
    the length is put in before the frame reaches xknx. Any other frame, and one
    with a malformed additional information, is returned as it is.
    """
    if len(raw_cemi) < 2 or raw_cemi[0] not in _L_DATA_CODES:
        return raw_cemi
    # message code, additional information length and the information
    info_end = 2 + raw_cemi[1]
    # control fields, source and destination address, 'L', TPCI
    if len(raw_cemi) < info_end + 8:
        return raw_cemi
    try:
        items = cemi_info_items(CEMIInfo(raw_cemi[2:info_end]))
    except CouldNotParseCEMI:
        return raw_cemi
    if not any(info_type == RF_MEDIUM_INFO_TYPE for info_type, _ in items):
        return raw_cemi
    # the TPCI octet is not part of the NPDU length
    npdu_length = len(raw_cemi) - info_end - 8
    if npdu_length > 0xFF or raw_cemi[info_end + 6] == npdu_length:
        return raw_cemi
    return raw_cemi[: info_end + 6] + bytes((npdu_length,)) + raw_cemi[info_end + 7 :]
