"""Keys in recorded telegrams do not leave the monitors."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTArray, DPTBinary
from xknx.secure.data_secure_asdu import (
    SecureData,
    SecurityAlgorithmIdentifier,
    SecurityALService,
    SecurityControlField,
)
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    AuthorizeRequest,
    FunctionPropertyCommand,
    FunctionPropertyExtCommand,
    GroupValueWrite,
    KeyWrite,
    MemoryWrite,
    PropertyExtValueResponse,
    PropertyExtValueWriteCon,
    PropertyExtValueWriteUnCon,
    PropertyValueResponse,
    PropertyValueWrite,
    SecureAPDU,
)
from xknx.telegram.tpci import TDataConnected

from xknxeditor.app.plugins.connection.busmonitor import (
    build_busmon_ind,
    encode_rf,
    encode_tp1,
)
from xknxeditor.app.plugins.monitor import frames
from xknxeditor.app.plugins.monitor.formatting import (
    COLUMN_INDEX,
    ProjectIndex,
    format_cells,
    shared_cells,
)
from xknxeditor.app.plugins.monitor.keys import (
    key_removed,
    text_without_key,
    without_key,
)
from xknxeditor.app.plugins.monitor.messages import S
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.replay import build_plan
from xknxeditor.app.plugins.monitor.xmlio import export_xml, import_xml
from xknxeditor.download.log_text import payload_text

ACCESS_KEY = bytes.fromhex("1234ABCD")
SECURE_KEY = bytes.fromhex("A1B2C3D4E5F60718293A4B5C6D7E8F90")
SOURCE, DEVICE = IndividualAddress("1.1.5"), IndividualAddress("1.1.7")

_ACCESS = int.from_bytes(ACCESS_KEY, "big")
_FREE = 0xFFFFFFFF
#: Telegrams with a key, and the octets of it.
WITH_KEY: dict[str, tuple[APCI, bytes]] = {
    "authorize": (AuthorizeRequest(key=_ACCESS), ACCESS_KEY),
    "key write": (KeyWrite(level=2, key=_ACCESS), ACCESS_KEY),
    "property write": (
        PropertyValueWrite(
            object_index=5, property_id=56, count=1, start_index=1, data=SECURE_KEY
        ),
        SECURE_KEY,
    ),
    "property response": (
        PropertyValueResponse(
            object_index=5, property_id=56, count=1, start_index=1, data=SECURE_KEY
        ),
        SECURE_KEY,
    ),
    "function property": (
        FunctionPropertyCommand(object_index=5, property_id=56, data=SECURE_KEY),
        SECURE_KEY,
    ),
    "extended write": (
        PropertyExtValueWriteCon(
            interface_object_type=17,
            object_instance=1,
            property_id=53,
            nr_of_elem=1,
            start_index=3,
            data=b"\x00\x04" + SECURE_KEY,
        ),
        SECURE_KEY,
    ),
    "extended write without answer": (
        PropertyExtValueWriteUnCon(
            interface_object_type=11,
            object_instance=1,
            property_id=91,
            nr_of_elem=1,
            start_index=1,
            data=SECURE_KEY,
        ),
        SECURE_KEY,
    ),
    "extended response": (
        PropertyExtValueResponse(
            interface_object_type=17,
            object_instance=1,
            property_id=56,
            nr_of_elem=1,
            start_index=1,
            data=SECURE_KEY,
        ),
        SECURE_KEY,
    ),
    "extended function property": (
        FunctionPropertyExtCommand(
            interface_object_type=17,
            object_instance=1,
            property_id=56,
            data=SECURE_KEY,
        ),
        SECURE_KEY,
    ),
}
WITHOUT_KEY: dict[str, APCI] = {
    "free access key": AuthorizeRequest(key=_FREE),
    "key write of the free key": KeyWrite(level=2, key=_FREE),
    "maximum APDU length of the Device Object": PropertyValueWrite(
        object_index=0, property_id=56, count=1, start_index=1, data=b"\x00\xfe"
    ),
    "another property": PropertyValueWrite(
        object_index=5, property_id=57, count=1, start_index=1, data=SECURE_KEY
    ),
    "memory": MemoryWrite(address=0x4000, count=16, data=SECURE_KEY),
    "group value": GroupValueWrite(DPTArray(tuple(ACCESS_KEY))),
}


def _tpdu(payload: APCI) -> bytes:
    apdu = bytes(payload.to_knx())
    return bytes((apdu[0] | TDataConnected(sequence_number=3).to_knx(),)) + apdu[1:]


def _ldata(payload: APCI, info: bytes = b"") -> bytes:
    telegram = Telegram(
        destination_address=DEVICE,
        source_address=SOURCE,
        payload=payload,
        tpci=TDataConnected(sequence_number=3),
    )
    raw = CEMIFrame(
        code=CEMIMessageCode.L_DATA_IND, data=CEMILData.init_from_telegram(telegram)
    ).to_knx()
    return raw[:1] + bytes((len(info),)) + info + raw[2:]


def _tp1(payload: APCI, *, extended: bool = False) -> bytes:
    frame = encode_tp1(
        source=SOURCE.raw,
        destination=DEVICE.raw,
        group=False,
        tpdu=_tpdu(payload),
        extended=extended,
    )
    return build_busmon_ind(frame, status=3, timestamp=0x1234)


def _rf(payload: APCI) -> bytes:
    frame = encode_rf(
        source=SOURCE.raw, destination=DEVICE.raw, group=False, tpdu=_tpdu(payload)
    )
    return build_busmon_ind(frame, status=3)


def _rf_over_ip(payload: APCI) -> bytes:
    """As a cEMI server maps it from KNX RF: with the RF medium information and 0 as length."""
    raw = bytearray(_ldata(payload, bytes.fromhex("020822AABBCCDDEEFF03")))
    raw[18] = 0
    return bytes(raw)


FRAMES = {
    "L_Data": _ldata,
    "L_Data with additional information": lambda payload: _ldata(  # pyright: ignore[reportUnknownLambdaType]
        payload, b"\x03\x01\x00"
    ),
    "TP1": _tp1,
    "TP1 extended": lambda payload: _tp1(payload, extended=True),  # pyright: ignore[reportUnknownLambdaType]
    "RF": _rf,
}


def _record(raw: bytes, ticks: int = 0) -> MonitorRecord:
    return MonitorRecord(kind=RecordKind.TELEGRAM, ticks=ticks, raw=raw)


def _info(cells: tuple[str, ...]) -> str:
    return cells[COLUMN_INDEX["info"]]


@pytest.fixture(autouse=True)
def _keys() -> Iterator[None]:
    yield
    frames.secure_group_keys = None


@pytest.mark.parametrize("layout", FRAMES)
@pytest.mark.parametrize("name", WITH_KEY)
def test_the_key_is_replaced_by_zeros(name: str, layout: str) -> None:
    payload, key = WITH_KEY[name]
    raw = FRAMES[layout](payload)
    before = frames.decode_cemi(raw)
    assert before is not None and before.apci == payload

    clean = without_key(raw)

    assert len(clean) == len(raw)
    after = frames.decode_cemi(clean)
    assert after is not None
    assert not after.checksum_error
    # Everything but the key is the same, whatever the layout of the frame.
    assert after.tpdu == before.tpdu.replace(key, bytes(len(key)))
    assert (after.ctrl1, after.ctrl2, after.source, after.destination) == (
        before.ctrl1,
        before.ctrl2,
        before.source,
        before.destination,
    )
    assert after.link_flags == before.link_flags
    assert key_removed(clean) and not key_removed(raw)
    assert without_key(clean) is clean


@pytest.mark.parametrize(
    ("property_id", "before", "after"),
    [(52, "0004", "0003"), (53, "0004", ""), (81, "0A01", "BF")],
)
def test_the_rest_of_a_key_table_stays(
    property_id: int, before: str, after: str
) -> None:
    """The address or index beside each key, also with several elements in a telegram."""

    def raw(key: bytes) -> bytes:
        element = bytes.fromhex(before) + key + bytes.fromhex(after)
        return _ldata(
            PropertyExtValueWriteCon(
                interface_object_type=17,
                object_instance=1,
                property_id=property_id,
                nr_of_elem=2,
                start_index=1,
                data=element * 2,
            )
        )

    assert without_key(raw(SECURE_KEY)) == raw(bytes(16))


def test_a_key_table_of_another_width_loses_everything() -> None:
    raw = _ldata(
        PropertyValueWrite(
            object_index=5,
            property_id=53,
            count=1,
            start_index=1,
            data=b"\x07" + SECURE_KEY + b"\x09\x09",
        )
    )
    assert without_key(raw) == raw[:-19] + bytes(19)


@pytest.mark.parametrize("name", WITH_KEY)
def test_only_the_octets_of_the_key_change_in_a_cemi_frame(name: str) -> None:
    payload, key = WITH_KEY[name]
    raw = _ldata(payload)
    assert without_key(raw) == raw.replace(key, bytes(len(key)))


@pytest.mark.parametrize("layout", FRAMES)
@pytest.mark.parametrize("name", WITHOUT_KEY)
def test_other_telegrams_stay_as_they_are(name: str, layout: str) -> None:
    raw = FRAMES[layout](WITHOUT_KEY[name])
    assert without_key(raw) is raw
    assert not key_removed(raw)
    assert f'RawData="{raw.hex().upper()}"'.encode() in export_xml([_record(raw)])


@pytest.mark.parametrize("name", [*WITH_KEY, *WITHOUT_KEY])
def test_it_removes_what_the_log_removes(name: str) -> None:
    payload = WITHOUT_KEY[name] if name in WITHOUT_KEY else WITH_KEY[name][0]
    raw = _ldata(payload)
    assert (without_key(raw) != raw) == (payload_text(payload) != str(payload))


def test_the_check_octets_do_not_give_the_key_away() -> None:
    other = AuthorizeRequest(key=0x55667788)
    for layout in (_tp1, _rf):
        assert without_key(layout(WITH_KEY["authorize"][0])) == without_key(
            layout(other)
        )


@pytest.mark.parametrize("layout", ["TP1", "RF"])
def test_a_wrong_check_octet_stays_wrong(layout: str) -> None:
    raw = FRAMES[layout](WITH_KEY["authorize"][0])
    raw = raw[:-1] + bytes((raw[-1] ^ 0x40,))
    clean = without_key(raw)
    assert ACCESS_KEY not in clean
    frame = frames.decode_cemi(clean)
    assert frame is not None and frame.checksum_error


@pytest.mark.parametrize("name", ["authorize", "property write", "extended write"])
def test_a_frame_that_was_cut_loses_what_it_has_of_the_key(name: str) -> None:
    payload, key = WITH_KEY[name]
    rf_info = bytes.fromhex("020822AABBCCDDEEFF03")
    for raw in (_ldata(payload), _ldata(payload, rf_info), _tp1(payload)):
        start = raw.index(key)
        cut = raw[: start + 3]
        assert without_key(cut) == cut[:start] + bytes(3)
        for length in range(len(raw)):
            assert key[:3] not in without_key(raw[:length])


@pytest.mark.parametrize("name", WITH_KEY)
def test_an_rf_frame_that_was_cut_loses_what_it_has_of_the_key(name: str) -> None:
    raw = _rf(WITH_KEY[name][0])
    clean = without_key(raw)
    first = next(i for i, octet in enumerate(raw) if octet != clean[i])
    for length in range(len(raw)):
        # The same octets as in the complete frame, also the first octet of a CRC alone.
        assert without_key(raw[:length]) == clean[:length]
        assert key_removed(clean[:length]) == (length > first)


def test_a_cut_rf_frame_with_a_wrong_crc_loses_its_key() -> None:
    raw = bytearray(_rf(WITH_KEY["authorize"][0]))
    start = raw.index(b"\x44\xff") - 1
    raw[start + 10] ^= 0x40  # the CRC of the first block
    assert without_key(bytes(raw[:-1])) == without_key(bytes(raw))[:-1]
    assert ACCESS_KEY not in without_key(bytes(raw[:-1]))


@pytest.mark.parametrize("extended", [False, True])
def test_a_tp1_frame_that_begins_like_an_rf_frame_loses_its_key(extended: bool) -> None:
    """The source address 4.4.255 has the octets of an RF frame's fixed fields."""
    payload, key = WITH_KEY["authorize"]
    raw = build_busmon_ind(
        encode_tp1(
            source=IndividualAddress("4.4.255").raw,
            destination=DEVICE.raw,
            group=False,
            tpdu=_tpdu(payload),
            extended=extended,
        ),
        status=3,
    )
    for length in (len(raw), len(raw) - 1):
        cut = raw[:length]
        assert key not in without_key(cut)
        assert without_key(cut)[: raw.index(key)] == raw[: raw.index(key)]


@pytest.mark.parametrize("name", WITH_KEY)
def test_an_rf_telegram_over_ip_loses_its_key(name: str) -> None:
    payload, key = WITH_KEY[name]
    raw = _rf_over_ip(payload)
    clean = without_key(raw)
    assert clean == raw.replace(key, bytes(len(key)))
    assert key_removed(clean) and not key_removed(raw)
    record = _record(raw)
    (opened,) = import_xml(export_xml([record])).records
    assert opened.raw == clean
    cells = shared_cells(record, ProjectIndex())
    assert key.hex() not in "".join(cells).replace(" ", "").lower()
    assert _info(cells).startswith(S.INFO_KEY_REMOVED.format(data=""))


@pytest.mark.parametrize("name", WITHOUT_KEY)
def test_another_rf_telegram_over_ip_stays_as_it_is(name: str) -> None:
    raw = _rf_over_ip(WITHOUT_KEY[name])
    assert without_key(raw) is raw


def _secured(payload: APCI, algorithm: SecurityAlgorithmIdentifier) -> bytes:
    """``payload`` for 1/0/1 in A_SecureService, secured with ``SECURE_KEY``."""
    from xknx.cemi.flags import CEMIAddressType, CEMIFrameFormat
    from xknx.telegram.tpci import TDataGroup

    address = GroupAddress("1/0/1")
    scf = SecurityControlField(
        algorithm=algorithm,
        service=SecurityALService.S_A_DATA,
        system_broadcast=False,
        tool_access=False,
    )
    secured = SecureData.init_from_plain_apdu(
        key=SECURE_KEY,
        apdu=payload.to_knx(),
        scf=scf,
        sequence_number=7,
        address_fields_raw=SOURCE.to_knx() + address.to_knx(),
        address_type=CEMIAddressType.GROUP,
        frame_format=CEMIFrameFormat(0),
        tpci=TDataGroup(),
    )
    telegram = Telegram(
        destination_address=address,
        source_address=SOURCE,
        payload=SecureAPDU(scf=scf, secured_data=secured),
    )
    return CEMIFrame(
        code=CEMIMessageCode.L_DATA_IND, data=CEMILData.init_from_telegram(telegram)
    ).to_knx()


def test_a_telegram_that_is_only_authenticated_loses_its_key() -> None:
    raw = _secured(
        WITH_KEY["authorize"][0], SecurityAlgorithmIdentifier.CCM_AUTHENTICATION
    )
    assert ACCESS_KEY in raw
    assert without_key(raw) == raw.replace(ACCESS_KEY, bytes(4))


def test_a_decrypted_telegram_shows_no_key() -> None:
    frames.secure_group_keys = lambda: {GroupAddress("1/0/1").raw: SECURE_KEY}
    raw = _secured(WITH_KEY["authorize"][0], SecurityAlgorithmIdentifier.CCM_ENCRYPTION)
    record = _record(raw)
    assert record.frame is not None and record.frame.decrypted
    assert record.frame.apci == WITH_KEY["authorize"][0]
    # It leaves as it was on the bus: encrypted.
    assert without_key(raw) is raw
    text = "\t".join(shared_cells(record, ProjectIndex()))
    for form in (ACCESS_KEY.hex(" ").upper(), str(_ACCESS)):
        assert form not in text


@pytest.mark.parametrize("layout", FRAMES)
@pytest.mark.parametrize("name", WITH_KEY)
def test_an_exported_recording_has_no_key_and_opens_again(
    name: str, layout: str
) -> None:
    payload, key = WITH_KEY[name]
    record = _record(FRAMES[layout](payload), ticks=638_000_000_000_000_000)
    data = export_xml([record])
    assert key.hex().upper() not in data.decode().upper()
    (opened,) = import_xml(data).records
    assert (opened.raw, opened.ticks) == (without_key(record.raw), record.ticks)
    cells = format_cells(opened, ProjectIndex())
    assert _info(cells).startswith(S.INFO_KEY_REMOVED.format(data=""))
    assert cells[COLUMN_INDEX["service"]] == S.ROW_FROM_BUS


@pytest.mark.parametrize("layout", FRAMES)
@pytest.mark.parametrize("name", WITH_KEY)
def test_a_copy_and_a_printout_have_no_key(name: str, layout: str) -> None:
    payload, key = WITH_KEY[name]
    record = _record(FRAMES[layout](payload))
    index = ProjectIndex()
    shown, shared = format_cells(record, index), shared_cells(record, index)
    assert key.hex() in "".join(shown).replace(" ", "").lower()
    assert key.hex() not in "".join(shared).replace(" ", "").lower()
    assert _info(shared).startswith(S.INFO_KEY_REMOVED.format(data=""))
    differing = {i for i, cell in enumerate(shown) if cell != shared[i]}
    assert differing == {COLUMN_INDEX["info"], COLUMN_INDEX["raw_data"]}
    # The recording itself keeps it.
    assert record.raw == FRAMES[layout](payload)


def test_a_telegram_whose_key_was_removed_is_not_replayed() -> None:
    def to_group(payload: APCI) -> bytes:
        telegram = Telegram(destination_address=GroupAddress("1/2/3"), payload=payload)
        return CEMIFrame(
            code=CEMIMessageCode.L_DATA_IND,
            data=CEMILData.init_from_telegram(telegram),
        ).to_knx()

    records = [
        _record(to_group(payload))
        for payload in (
            *(payload for payload, _key in WITH_KEY.values()),
            GroupValueWrite(DPTBinary(1)),
        )
    ]
    opened = import_xml(export_xml(records)).records
    assert len(opened) == len(records)
    (item,) = build_plan(opened).items
    data = CEMIFrame.from_knx(item.raw).data
    assert isinstance(data, CEMILData)
    assert data.payload == GroupValueWrite(DPTBinary(1))


@pytest.mark.parametrize("name", WITH_KEY)
def test_a_text_with_the_frame_or_a_part_of_it_shows_no_key(name: str) -> None:
    payload, key = WITH_KEY[name]
    for raw in (_ldata(payload), _rf_over_ip(payload)):
        clean = without_key(raw)
        for start in (0, 2, raw.index(key) - 2):
            text = f"<error in {raw[start:].hex()}, dropped>"
            expected = f"<error in {clean[start:].hex()}, dropped>"
            assert text_without_key(text, raw) == expected
        assert text_without_key(f"06100420{raw.hex()}", raw) == f"06100420{clean.hex()}"


def test_a_text_with_a_frame_that_was_cut_within_the_key() -> None:
    raw = _ldata(AuthorizeRequest(key=_ACCESS))
    for received in range(1, len(ACCESS_KEY)):
        cut = raw[: received - len(ACCESS_KEY)]
        assert text_without_key(cut.hex(), cut) == without_key(cut).hex()


def test_the_same_octets_elsewhere_in_a_text_stay() -> None:
    raw = _ldata(AuthorizeRequest(key=_ACCESS))
    cut = raw[: 1 - len(ACCESS_KEY)]
    other = f"length={cut[-1]:02x} key={ACCESS_KEY.hex()}"
    text = text_without_key(f"{cut.hex()} {other}", cut)
    assert text == f"{without_key(cut).hex()} {other}"


def test_every_key_of_a_table_is_removed_from_a_text() -> None:
    table = b"".join(bytes((0x11, n)) + SECURE_KEY + bytes(2) for n in range(1, 4))
    raw = _ldata(PropertyValueWrite(object_index=5, property_id=52, data=table))
    text = text_without_key(raw.hex(), raw)
    assert text == without_key(raw).hex()
    assert SECURE_KEY.hex() not in text


@pytest.mark.parametrize("name", WITH_KEY)
def test_a_telegram_with_a_wrong_length_loses_its_key(name: str) -> None:
    payload, key = WITH_KEY[name]
    raw = _ldata(payload)
    for length in range(raw[8]):
        wrong = raw[:8] + bytes((length,)) + raw[9:]
        assert key not in without_key(wrong)
        assert without_key(wrong)[: raw.index(key)] == wrong[: raw.index(key)]


@pytest.mark.parametrize("name", WITHOUT_KEY)
def test_a_text_about_a_frame_without_a_key_stays_as_it_is(name: str) -> None:
    raw = _ldata(WITHOUT_KEY[name])
    text = f"warning cemi_raw={raw.hex()} length={len(raw)}"
    assert text_without_key(text, raw) == text
