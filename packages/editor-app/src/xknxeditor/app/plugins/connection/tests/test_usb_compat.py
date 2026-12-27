"""Tests for what the copy of ``xknx.io.usb`` takes from xknx PRs that xknx 4.1.1 lacks (its
``compat``): the tests of ``xknx.cemi.rf`` and of the RF parts of ``CEMIInfo`` and ``CEMIFrame``
as they are upstream, on the functions standing in for them."""

import pytest
from xknx.cemi.cemi_frame import CEMIFrame, CEMIInfo, CEMILData
from xknx.cemi.const import CEMIErrorCode, CEMIMessageCode
from xknx.cemi.flags import CEMIFrameType
from xknx.dpt import DPTArray, DPTBinary
from xknx.exceptions import CouldNotParseCEMI
from xknx.telegram import GroupAddress, IndividualAddress
from xknx.telegram.apci import GroupValueWrite
from xknx.telegram.tpci import TConnect

from xknxeditor.app.plugins.connection.xknx_usb import tunnel as usb_tunnel
from xknxeditor.app.plugins.connection.xknx_usb.compat import (
    CEMI_ERROR_ACCESS_DENIED,
    RFMediumInfo,
    RFSignalStrength,
    cemi_info_items,
    check_rf_domain_address,
    rf_medium_info,
    with_rf_medium_info,
    with_rf_npdu_length,
)

DOMAIN_ADDRESS = bytes.fromhex("00fa12345678")
RF_INFO = bytes.fromhex("0208 32 00fa12345678 03")
VOID_RF_INFO = bytes.fromhex("0208 02 000000000000 ff")
# a group write 1/2/3 from 1.1.5 as a cEMI server is specified to map it from KNX RF:
# FT = 0 (extended) and the NPDU length 'L' void (00h) - KNX v01.04.02 - External
# Message Interface 03.06.03 - §4.1.5.4.3 (L_Data.ind), §4.1.5.4.2 (L_Data.con)
RF_IND = bytes.fromhex("290a") + RF_INFO + bytes.fromhex("3ce011050a0300 0081")
RF_CON = bytes.fromhex("2e0a") + RF_INFO + bytes.fromhex("3ce011050a0300 0081")


def _from_knx(raw: bytes) -> CEMIFrame:
    """Parse a received frame as the copy passes it to xknx 4.1.1."""
    return CEMIFrame.from_knx(with_rf_npdu_length(raw))


class TestRFMediumInfo:
    """Test RFMediumInfo."""

    def test_round_trip(self) -> None:
        """Test every field is kept."""
        info = RFMediumInfo(
            serial_number_or_domain_address=DOMAIN_ADDRESS,
            frame_number=5,
            route_last=True,
            signal_strength=RFSignalStrength.MEDIUM,
            retransmitter_signal_strength=RFSignalStrength.WEAK,
            battery_ok=False,
            unidirectional=True,
        )
        raw = info.to_knx()
        assert raw == bytes.fromhex("0208a5") + DOMAIN_ADDRESS + b"\x05"
        assert RFMediumInfo.from_knx(raw[2:]) == info

    def test_void(self) -> None:
        """Test the information the interface completes on sending."""
        assert RFMediumInfo().to_knx() == VOID_RF_INFO

    def test_unused_bit_dropped(self) -> None:
        """Test bit 6 of the RF-Info octet, unused in cEMI, is not kept."""
        assert RFMediumInfo.from_knx(bytes.fromhex("42") + bytes(6) + b"\xff") == (
            RFMediumInfo(serial_number_or_domain_address=bytes(6))
        )

    def test_wrong_length(self) -> None:
        """Test the information has 8 octets."""
        with pytest.raises(ValueError, match="8 octets"):
            RFMediumInfo.from_knx(bytes(7))

    @pytest.mark.parametrize("frame_number", [0, 7, 255])
    def test_valid_frame_numbers(self, frame_number: int) -> None:
        """Test 0…7 and the void 255 are serialized."""
        assert RFMediumInfo(frame_number=frame_number).to_knx()[-1] == frame_number

    @pytest.mark.parametrize("frame_number", [8, 100, 254, -1, 256])
    def test_reserved_frame_numbers(self, frame_number: int) -> None:
        """Test a frame number the interface discards the frame for is refused."""
        with pytest.raises(ValueError, match="reserved"):
            RFMediumInfo(frame_number=frame_number).to_knx()

    def test_serial_number_or_domain_address_length(self) -> None:
        """Test a KNX Serial Number / Domain Address has 6 octets."""
        with pytest.raises(ValueError, match="6 octets"):
            RFMediumInfo(serial_number_or_domain_address=bytes(5)).to_knx()


class TestCEMIInfo:
    """Test the additional information of cEMI frames."""

    def test_items(self) -> None:
        """Test the entries are listed."""
        assert not cemi_info_items(CEMIInfo())
        assert cemi_info_items(CEMIInfo(bytes.fromhex("030100") + RF_INFO)) == [
            (0x03, b"\x00"),
            (0x02, RF_INFO[2:]),
        ]
        assert cemi_info_items(CEMIInfo(bytes.fromhex("0400"))) == [(0x04, b"")]

    @pytest.mark.parametrize(
        "raw",
        [
            # a single octet: no length
            "02",
            # a trailing octet after an entry
            "03010002",
            # an entry longer than the block
            "020832",
        ],
    )
    def test_malformed(self, raw: str) -> None:
        """Test an additional information not made up of entries is refused."""
        info = CEMIInfo(bytes.fromhex(raw))
        with pytest.raises(CouldNotParseCEMI):
            cemi_info_items(info)
        with pytest.raises(CouldNotParseCEMI):
            rf_medium_info(info)
        with pytest.raises(CouldNotParseCEMI):
            with_rf_medium_info(info, RFMediumInfo())

    def test_rf_medium_info(self) -> None:
        """Test reading the RF medium information."""
        expected = RFMediumInfo(
            serial_number_or_domain_address=DOMAIN_ADDRESS,
            frame_number=3,
            signal_strength=RFSignalStrength.STRONG,
        )
        assert rf_medium_info(CEMIInfo(RF_INFO)) == expected
        # other information before it
        assert rf_medium_info(CEMIInfo(bytes.fromhex("010200aa") + RF_INFO)) == (
            expected
        )
        assert rf_medium_info(CEMIInfo()) is None
        assert rf_medium_info(CEMIInfo(bytes.fromhex("030100"))) is None
        with pytest.raises(CouldNotParseCEMI, match="8 octets"):
            rf_medium_info(CEMIInfo(bytes.fromhex("020132")))

    def test_with_rf_medium_info(self) -> None:
        """Test the RF medium information is added in the order of the type ids."""
        void = RFMediumInfo()
        assert with_rf_medium_info(CEMIInfo(), void) == CEMIInfo(VOID_RF_INFO)
        assert with_rf_medium_info(CEMIInfo(bytes.fromhex("030100")), void) == (
            CEMIInfo(VOID_RF_INFO + bytes.fromhex("030100"))
        )
        assert with_rf_medium_info(CEMIInfo(bytes.fromhex("010200aa")), void) == (
            CEMIInfo(bytes.fromhex("010200aa") + VOID_RF_INFO)
        )
        # an RF medium information it has is replaced
        assert with_rf_medium_info(
            CEMIInfo(RF_INFO + bytes.fromhex("030100")), void
        ) == CEMIInfo(VOID_RF_INFO + bytes.fromhex("030100"))


class TestRFFrames:
    """Test parsing L_Data frames mapped from KNX RF."""

    @pytest.mark.parametrize(
        ("raw", "code"),
        [(RF_IND, CEMIMessageCode.L_DATA_IND), (RF_CON, CEMIMessageCode.L_DATA_CON)],
    )
    def test_void_npdu_length(self, raw: bytes, code: CEMIMessageCode) -> None:
        """Test the NPDU length is taken from the frame when 'L' is void (00h)."""
        with pytest.raises(CouldNotParseCEMI):
            # what the copy works around
            CEMIFrame.from_knx(raw)
        cemi = _from_knx(raw)
        assert cemi.code is code
        assert rf_medium_info(cemi.info) == RFMediumInfo(
            serial_number_or_domain_address=DOMAIN_ADDRESS,
            frame_number=3,
            signal_strength=RFSignalStrength.STRONG,
        )
        assert isinstance(cemi.data, CEMILData)
        assert cemi.data.flags.frame_type is CEMIFrameType.EXTENDED
        assert cemi.data.src_addr == IndividualAddress("1.1.5")
        assert cemi.data.dst_addr == GroupAddress("1/2/3")
        assert cemi.data.payload == GroupValueWrite(DPTBinary(1))

    def test_real_npdu_length_kept_working(self) -> None:
        """Test a frame with RF medium information and the NPDU length in 'L' parses."""
        raw = bytes.fromhex("290a") + RF_INFO + bytes.fromhex("bce011050a0301 0081")
        assert with_rf_npdu_length(raw) is raw
        cemi = _from_knx(raw)
        assert isinstance(cemi.data, CEMILData)
        assert cemi.data.payload == GroupValueWrite(DPTBinary(1))

    def test_longer_payload(self) -> None:
        """Test a frame with more than the TPCI octet after 'L'."""
        cemi = _from_knx(
            bytes.fromhex("290a") + RF_INFO + bytes.fromhex("3ce011050a0300 0080 1234")
        )
        assert isinstance(cemi.data, CEMILData)
        assert cemi.data.payload == GroupValueWrite(DPTArray((0x12, 0x34)))

    def test_control_tpdu(self) -> None:
        """Test a control TPDU with a void 'L'."""
        cemi = _from_knx(
            bytes.fromhex("290a") + RF_INFO + bytes.fromhex("1c6011051003 00 80")
        )
        assert isinstance(cemi.data, CEMILData)
        assert cemi.data.tpci == TConnect()
        assert cemi.data.payload is None

    def test_void_npdu_length_needs_rf(self) -> None:
        """Test a frame without RF medium information still needs the NPDU length."""
        with pytest.raises(CouldNotParseCEMI, match="APDU LEN should be 0 but is 1"):
            _from_knx(bytes.fromhex("2900 3ce011050a0300 0081"))
        # a malformed additional information is no RF medium information
        with pytest.raises(CouldNotParseCEMI, match="APDU LEN should be 0 but is 1"):
            _from_knx(bytes.fromhex("2901 02 3ce011050a0300 0081"))

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            # no L_Data frame
            "fb000001391001 10",
            # the additional information longer than the frame
            "2905 0208",
            # shorter than an L_Data frame after the information
            "290a" + RF_INFO.hex() + "3ce011050a03",
        ],
    )
    def test_other_frames_left_as_they_are(self, raw: str) -> None:
        """Test what is no complete L_Data frame from KNX RF is passed on unchanged."""
        frame = bytes.fromhex(raw)
        assert with_rf_npdu_length(frame) is frame


class TestCheckRFDomainAddress:
    """Test the check of a Domain Address to set."""

    def test_valid(self) -> None:
        """Test a Domain Address of 6 octets."""
        assert check_rf_domain_address(bytearray(DOMAIN_ADDRESS)) == DOMAIN_ADDRESS

    @pytest.mark.parametrize("value", [bytes(5), bytes(7), b""])
    def test_length(self, value: bytes) -> None:
        """Test a Domain Address has 6 octets."""
        with pytest.raises(ValueError, match="6 octets"):
            check_rf_domain_address(value)

    def test_void(self) -> None:
        """Test the void Domain Address is refused."""
        with pytest.raises(ValueError, match="void"):
            check_rf_domain_address(bytes(6))


class TestAccessDenied:
    """Test the cEMI error code of a property access refused because of enabled security."""

    def test_named(self) -> None:
        """Test it is named as the xknx PR #2044 names it."""
        assert CEMI_ERROR_ACCESS_DENIED == 0x0B
        assert (
            usb_tunnel._error_text(CEMI_ERROR_ACCESS_DENIED)
            == "CEMI_ERROR_ACCESS_DENIED"
        )
        assert usb_tunnel._error_text(0x0C) == "0ch"
        assert (
            usb_tunnel._error_text(CEMIErrorCode.CEMI_ERROR_VOID_DP)
            == "CEMI_ERROR_VOID_DP"
        )
