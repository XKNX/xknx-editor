"""
What ``xknx.io.server`` takes from other parts of xknx that xknx 4.1.1 lacks.

The server comes with the xknx PRs #2025 and #2029, which also add to ``xknx.cemi.CEMIHandler``:
``send_cemi_frame()`` (send a raw cEMI frame under the send lock of ``send_telegram()`` and
return its L_Data.con), and ``register_cemi_received_cb()`` / ``unregister_cemi_received_cb()``
(a raw receive callback run before a frame is handled). #2042 makes those callbacks observe-only
and adds the private ``_register_cemi_consumer()`` the server takes its point-to-point partners'
frames with. Here ``CEMIHandlerWithHooks`` adds them to xknx 4.1.1's ``CEMIHandler``, as they are
there. The editor's ``DiagnosticCEMIHandler`` derives from it; ``hooked_cemi_handler()`` puts one
in place of a plain ``CEMIHandler``. ``usb_interface_info()`` stands for
``KNXIPInterface.usb_interface_info()``.

#2042 also fixes frames of ``xknx.knxip`` the server sends or receives. The subclasses here carry
those fixes under the names of xknx's classes, so the server uses them unchanged:
``ConnectResponse`` (a refusal of 8 octets) and ``TunnellingFeatureResponse`` (an unknown
Interface Feature as int). ``tunneling_slot_status()`` stands for a ``TunnelingSlotStatus``
sending the reserved bits as 1, ``knxip_frame_from_knx()`` for ``KNXIPFrame.from_knx()`` with the
``SRP`` that keeps an unknown type as int. From #2043 come ``CEMIInfo.items()``,
``RF_MEDIUM_INFO_TYPE`` and the parsing of KNX RF L_Data frames whose length octet is void
(``CEMIFrame``).

Drop this module for them once the editor requires an xknx release with those PRs.
"""

from __future__ import annotations

import asyncio
import logging
import struct
from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING, Any, Final, cast

from xknx.cemi import cemi_handler
from xknx.cemi.cemi_frame import CEMIFrame as _CEMIFrame
from xknx.cemi.cemi_frame import CEMIInfo as _CEMIInfo
from xknx.cemi.cemi_handler import CEMIHandler
from xknx.cemi.const import CEMIMessageCode
from xknx.exceptions import (
    ConfirmationError,
    CouldNotParseCEMI,
    CouldNotParseKNXIP,
    IncompleteKNXIPFrame,
)
from xknx.knxip import ConnectResponse as _ConnectResponse
from xknx.knxip import (
    KNXIPFrame,
    KNXIPHeader,
    KNXIPServiceType,
    SearchRequestParameterType,
    TunnellingFeatureType,
)
from xknx.knxip import SearchRequestExtended as _SearchRequestExtended
from xknx.knxip import TunnellingFeatureResponse as _TunnellingFeatureResponse
from xknx.knxip.dib import TunnelingSlotStatus
from xknx.knxip.error_code import ErrorCode
from xknx.knxip.srp import SRP as _SRP
from xknx.telegram.apci import ReturnCode

if TYPE_CHECKING:
    from xknx import XKNX

    from xknxeditor.app.plugins.connection.xknx_usb import USBInterfaceInfo

logger = logging.getLogger("xknx.cemi")


class CEMIHandlerWithHooks(CEMIHandler):
    """xknx 4.1.1's ``CEMIHandler`` with the raw send and receive of the xknx PRs."""

    __slots__ = ("_cemi_consumers", "_cemi_received_cbs", "_raw_confirmation")

    def __init__(self, xknx: XKNX) -> None:
        """Initialize CEMIHandlerWithHooks class."""
        super().__init__(xknx)
        # the L_Data.con awaited by `send_cemi_frame()`
        self._raw_confirmation: asyncio.Future[bytes] | None = None
        self._cemi_received_cbs: list[Callable[[bytes], None]] = []
        self._cemi_consumers: list[Callable[[bytes], bool]] = []

    def register_cemi_received_cb(
        self, cemi_received_cb: Callable[[bytes], None]
    ) -> Callable[[], None]:
        """
        Register a callback observing the raw cEMI frames received from the interface.

        It is called with every frame before the frame is handled - also with frames
        xknx can't parse - except the L_Data.con answering a `send_cemi_frame()`,
        which that call returns instead. The callback can't change or stop the
        handling of the frame. Returns the unregister function.
        """
        self._cemi_received_cbs.append(cemi_received_cb)
        return partial(self.unregister_cemi_received_cb, cemi_received_cb)

    def unregister_cemi_received_cb(
        self, cemi_received_cb: Callable[[bytes], None]
    ) -> None:
        """Unregister a callback observing the raw cEMI frames received from the interface."""
        if cemi_received_cb in self._cemi_received_cbs:
            self._cemi_received_cbs.remove(cemi_received_cb)

    def _register_cemi_consumer(
        self, consumer: Callable[[bytes], bool]
    ) -> Callable[[], None]:
        """
        Register a callback that may take a received raw cEMI frame from xknx.

        Called after the observing callbacks; a frame it returns True for is not
        handled further. For the KNXnet/IP tunnelling server only. Returns the
        unregister function.
        """
        self._cemi_consumers.append(consumer)

        def unregister() -> None:
            if consumer in self._cemi_consumers:
                self._cemi_consumers.remove(consumer)

        return unregister

    async def send_cemi_frame(self, cemi: _CEMIFrame) -> bytes:
        """
        Send a cEMI L_Data.req frame as it is and return the raw L_Data.con for it.

        Unlike `send_telegram()` neither the source address nor Data Secure is
        applied - for frames of another client, e.g. a tunnel of a KNXnet/IP server.
        Sends are serialized with `send_telegram()`, as the L_Data.con is matched
        to its request by order only. Raise CommunicationError or ConversionError
        when the interface can't send the frame, ConfirmationError when no
        L_Data.con arrives in time.
        """
        # the lock of xknx 4.1.1's CEMIHandler, which `send_telegram()` holds as well
        send_lock: asyncio.Lock = self._send_lock  # pyright: ignore[reportPrivateUsage]
        async with send_lock:
            confirmation: asyncio.Future[bytes] = (
                asyncio.get_running_loop().create_future()
            )
            self._raw_confirmation = confirmation
            try:
                await self.xknx.knxip_interface.send_cemi(cemi)
                # read at every send: set_bus_timeouts() changes it while the server runs
                async with asyncio.timeout(
                    cemi_handler.REQUEST_TO_CONFIRMATION_TIMEOUT
                ):
                    return await confirmation
            except TimeoutError:
                raise ConfirmationError(
                    f"L_DATA_CON Data Link Layer confirmation timed out for {cemi}"
                ) from None
            finally:
                self._raw_confirmation = None

    def handle_raw_cemi(self, raw_cemi: bytes) -> None:
        """Parse and handle incoming raw CEMI Frames."""
        if self._raw_confirmation is not None and raw_cemi[:1] == bytes(
            (CEMIMessageCode.L_DATA_CON.value,)
        ):
            if not self._raw_confirmation.done():
                self._raw_confirmation.set_result(raw_cemi)
            logger.debug("Incoming CEMI confirmation: %s", raw_cemi.hex())
            return
        for cemi_received_cb in list(self._cemi_received_cbs):
            try:
                cemi_received_cb(raw_cemi)
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Unexpected error in cEMI received callback")
        for consumer in list(self._cemi_consumers):
            try:
                if consumer(raw_cemi):
                    return
            except Exception:  # pylint: disable=broad-exception-caught
                logger.exception("Unexpected error in cEMI consumer")
        super().handle_raw_cemi(raw_cemi)


def hooked_cemi_handler(xknx: XKNX) -> CEMIHandlerWithHooks:
    """
    Return the cEMI handler of `xknx`, with the raw send and receive.

    A plain ``CEMIHandler`` of xknx 4.1.1 is replaced by a ``CEMIHandlerWithHooks``
    with its Data Secure; any other handler has to have them already. Raise TypeError
    when it hasn't.
    """
    handler: Any = xknx.cemi_handler
    if isinstance(handler, CEMIHandlerWithHooks):
        return handler
    if type(handler) is not CEMIHandler:
        raise TypeError(
            f"The cEMI handler {type(handler).__name__} has no raw send and receive"
        )
    hooked = CEMIHandlerWithHooks(xknx)
    hooked.data_secure = handler.data_secure
    xknx.cemi_handler = hooked
    return hooked


def usb_interface_info(xknx: XKNX) -> USBInterfaceInfo | None:
    """Return what a connected KNX USB interface reported about itself (the editor's
    connection's ``usb_info()``), None for any other connection."""
    usb_info: Callable[[], USBInterfaceInfo | None] | None = getattr(
        xknx.knxip_interface, "usb_info", None
    )
    return usb_info() if usb_info is not None else None


####################
#
# xknx.knxip (xknx #2042)
#
####################


class ConnectResponse(_ConnectResponse):
    """xknx 4.1.1's ``ConnectResponse``, sending a refusal without data endpoint and CRD."""

    def calculated_length(self) -> int:
        """Get length of KNX/IP body."""
        if self.status_code is not ErrorCode.E_NO_ERROR:
            return 2
        return super().calculated_length()

    def to_knx(self) -> bytes:
        """
        Serialize to KNX/IP raw data.

        Only a successful CONNECT_RESPONSE carries the data endpoint and the CRD -
        KNX v01.06.02 - Core 03.08.02 - §7.8.2.
        """
        if self.status_code is not ErrorCode.E_NO_ERROR:
            return bytes((self.communication_channel, self.status_code.value))
        return super().to_knx()


def tunneling_slot_status(
    usable: bool, authorized: bool, free: bool
) -> TunnelingSlotStatus:
    """A ``TunnelingSlotStatus`` sending the reserved bits as 1, for ``DIBTunnelingInfo``."""
    return _ReservedBitsSlotStatus(usable=usable, authorized=authorized, free=free)


class _ReservedBitsSlotStatus(TunnelingSlotStatus):
    """xknx 4.1.1's ``TunnelingSlotStatus``, sending the reserved bits as 1."""

    __slots__ = ()

    def __bytes__(self) -> bytes:
        """
        Serialize to KNX/IP raw data.

        The reserved bits 15 to 3 are set to 1 - KNX v01.06.02 - Core 03.08.02 - §7.5.4.8.
        """
        return bytes(
            (
                0xFF,  # reserved
                0xF8 | self.usable << 2 | self.authorized << 1 | self.free,
            )
        )


class SRP(_SRP):
    """xknx 4.1.1's ``SRP``, keeping a type code xknx doesn't know as int."""

    def __init__(
        self,
        srp_type: SearchRequestParameterType | int,
        mandatory: bool = True,
        data: bytes = b"",
    ) -> None:
        """
        Initialize a SRP.

        A type code xknx doesn't know is kept as int: a server ignores such an SRP
        unless its mandatory bit is set - KNX v01.06.02 - Core 03.08.02 - §7.6.3.3.1.
        """
        if isinstance(srp_type, SearchRequestParameterType):
            super().__init__(srp_type, mandatory, data)
            return
        # xknx 4.1.1 declares a SearchRequestParameterType
        self.type = srp_type  # pyright: ignore[reportAttributeAccessIssue]
        self.mandatory = mandatory
        self.data = data
        self.payload_size = _SRP.SRP_HEADER_SIZE + len(self.data)

    @property
    def type_code(self) -> int:
        """Return the type code."""
        srp_type = cast(SearchRequestParameterType | int, self.type)
        return (
            srp_type.value
            if isinstance(srp_type, SearchRequestParameterType)
            else srp_type
        )

    def __bytes__(self) -> bytes:
        """Convert this SRP to a bytes object."""
        return (
            bytes(
                [
                    self.payload_size,
                    (
                        self.mandatory << _SRP.MANDATORY_BIT_INDEX
                        | self.type_code & 0x7F
                    ),
                ]
            )
            + self.data
        )

    @staticmethod
    def from_knx(data: bytes) -> SRP:
        """Convert the bytes to a SRP object."""
        if len(data) < _SRP.SRP_HEADER_SIZE:
            raise CouldNotParseKNXIP("Data too short for SRP object.")

        size: int = data[0]
        if size > len(data):
            raise CouldNotParseKNXIP("SRP is larger than actual data size.")

        srp_type: SearchRequestParameterType | int
        try:
            srp_type = SearchRequestParameterType(data[1] & 0x7F)
        except ValueError:
            srp_type = data[1] & 0x7F
        return SRP(
            srp_type=srp_type,
            mandatory=bool(data[1] >> _SRP.MANDATORY_BIT_INDEX),
            data=data[2:size],
        )


class SearchRequestExtended(_SearchRequestExtended):
    """xknx 4.1.1's ``SearchRequestExtended``, with the ``SRP`` above."""

    def from_knx(self, raw: bytes) -> int:
        """Parse/deserialize from KNX/IP raw data."""
        pos: int = self.discovery_endpoint.from_knx(raw)
        while raw[pos:]:
            srp = SRP.from_knx(raw[pos:])
            pos += len(srp)
            self.srps.append(srp)

        return pos


def knxip_frame_from_knx(data: bytes) -> tuple[KNXIPFrame, bytes]:
    """
    ``KNXIPFrame.from_knx()``, parsing a SEARCH_REQUEST_EXTENDED with the ``SRP`` above.

    Returns a tuple of the KNXIPFrame and the rest of the data.

    Raises IncompleteKNXIPFrame if the data is not enough to parse the KNXIPFrame
    or CouldNotParseKNXIP on parsing error.
    """
    header = KNXIPHeader()
    pos_body = header.from_knx(data)
    if header.service_type_ident is not KNXIPServiceType.SEARCH_REQUEST_EXTENDED:
        return KNXIPFrame.from_knx(data)
    if len(data) < header.total_length:
        raise IncompleteKNXIPFrame("Incomplete data for KNXIPFrame")
    body = SearchRequestExtended()
    try:
        body.from_knx(data[pos_body : header.total_length])
    except (IndexError, ValueError, struct.error) as err:
        raise CouldNotParseKNXIP(
            f"Could not parse {body.__class__.__name__}: {err!r}"
        ) from err
    return KNXIPFrame(header=header, body=body), data[header.total_length :]


class TunnellingFeatureResponse(_TunnellingFeatureResponse):
    """
    xknx 4.1.1's ``TunnellingFeatureResponse``, taking an Interface Feature xknx doesn't know as int.

    `feature_type` is an int for an Interface Feature xknx doesn't know, e.g. in
    the E_ADDRESS_VOID response of a server - KNX v01.07.01 - Tunnelling 03.08.04
    - §3.5.
    """

    def __init__(
        self,
        communication_channel_id: int = 1,
        sequence_counter: int = 0,
        feature_type: TunnellingFeatureType
        | int = TunnellingFeatureType.SUPPORTED_EMI_TYPE,
        return_code: ReturnCode = ReturnCode.E_SUCCESS,
        data: bytes = b"",
    ) -> None:
        """Initialize TunnellingFeatureResponse object."""
        super().__init__(
            communication_channel_id=communication_channel_id,
            sequence_counter=sequence_counter,
            # xknx 4.1.1 declares a TunnellingFeatureType
            feature_type=cast(TunnellingFeatureType, feature_type),
            return_code=return_code,
            data=data,
        )

    @property
    def feature_id(self) -> int:
        """Return the Interface Feature identifier."""
        feature_type = cast(TunnellingFeatureType | int, self.feature_type)
        return (
            feature_type.value
            if isinstance(feature_type, TunnellingFeatureType)
            else feature_type
        )

    def to_knx(self) -> bytes:
        """Serialize to KNX/IP raw data."""
        data_size = len(self.data) + (len(self.data) % 2) if self._has_data() else 0
        return struct.pack(
            # Append a NUL byte if data size is uneven
            f"!BBBBBB{data_size}s",
            _TunnellingFeatureResponse.HEADER_LENGTH,
            self.communication_channel_id,
            self.sequence_counter,
            self.status_code.value,
            self.feature_id,
            self.return_code.value,
            self.data,
        )


####################
#
# xknx.cemi (xknx #2043)
#
####################

# cEMI additional information type "RF medium information" - KNX v01.04.02 - External
# Message Interface 03.06.03 - §4.1.4.3.2
RF_MEDIUM_INFO_TYPE: Final = 0x02
# message code, additional information length; the L_Data header after the additional
# information: control fields 1 and 2, source and destination address, length octet
_L_DATA_HEADER_LENGTH: Final = 7
_L_DATA_CODES: Final = frozenset(
    (
        CEMIMessageCode.L_DATA_REQ.value,
        CEMIMessageCode.L_DATA_CON.value,
        CEMIMessageCode.L_DATA_IND.value,
    )
)


class CEMIInfo(_CEMIInfo):
    """xknx 4.1.1's ``CEMIInfo`` with ``items()``."""

    def items(self) -> list[tuple[int, bytes]]:
        """
        Return the additional information as (type id, information) pairs.

        Each one is a type id, a length octet and that many octets - KNX v01.04.02 -
        External Message Interface 03.06.03 - §4.1.4.3.1. Raise CouldNotParseCEMI
        when the octets are not made up of such entries.
        """
        entries: list[tuple[int, bytes]] = []
        position = 0
        end = len(self.raw)
        while position < end:
            if position + 2 > end:
                raise CouldNotParseCEMI(
                    f"Additional information ends within an entry: {self.raw.hex()}"
                )
            length = self.raw[position + 1]
            if position + 2 + length > end:
                raise CouldNotParseCEMI(
                    f"Additional information longer than its block: {self.raw.hex()}"
                )
            entries.append(
                (self.raw[position], self.raw[position + 2 : position + 2 + length])
            )
            position += 2 + length
        return entries


def _maps_to_rf(info: CEMIInfo) -> bool:
    """
    Return whether an L_Data frame is mapped to or from KNX RF.

    That is indicated by the RF medium information in its additional information -
    KNX v01.04.02 - External Message Interface 03.06.03 - §4.1.5.3.2 NOTE 1. A
    malformed additional information is left to the receiver that reads it.
    """
    try:
        return any(info_type == RF_MEDIUM_INFO_TYPE for info_type, _ in info.items())
    except CouldNotParseCEMI:
        return False


class CEMIFrame(_CEMIFrame):
    """xknx 4.1.1's ``CEMIFrame``, parsing KNX RF L_Data frames whose length octet is void."""

    @staticmethod
    def from_knx(raw: bytes) -> _CEMIFrame:
        """
        Parse/deserialize from KNX/IP raw data.

        A frame mapped to or from KNX RF carries 00h in the length octet: with RF
        medium information the length is taken from the frame - KNX v01.04.02 -
        External Message Interface 03.06.03 - §4.1.5.3.2 NOTE 1, §4.1.5.4.2,
        §4.1.5.4.3. xknx 4.1.1 rejects such a frame, so it gets the length octet
        of its TPDU before it is parsed; xknx keeps no length octet in the frame.
        """
        if len(raw) >= 2 and raw[0] in _L_DATA_CODES:
            length_octet = 2 + raw[1] + _L_DATA_HEADER_LENGTH - 1
            if len(raw) > length_octet + 1 and _maps_to_rf(
                CEMIInfo(raw[2 : 2 + raw[1]])
            ):
                raw = (
                    raw[:length_octet]
                    + bytes((len(raw) - length_octet - 2,))
                    + raw[length_octet + 1 :]
                )
        return _CEMIFrame.from_knx(raw)
