"""Damaged and unknown frames in the Bus Monitor: shown as such, and nothing stops for them."""

from __future__ import annotations

import random

import pytest

from xknxeditor.app.plugins.connection.busmonitor import (
    TP1Acknowledgement,
    build_busmon_ind,
    encode_rf,
    encode_tp1,
)
from xknxeditor.app.plugins.connection.service import BusmonitorState
from xknxeditor.app.plugins.monitor.formatting import (
    COLUMN_INDEX,
    ProjectIndex,
    format_cells,
)
from xknxeditor.app.plugins.monitor.messages import S
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService
from xknxeditor.app.plugins.monitor.tests.service_support import FakeConnection
from xknxeditor.app.plugins.monitor.xmlio import export_xml, import_xml

_TP1 = encode_tp1(source=0x1101, destination=0x0A03, group=True, tpdu=b"\x00\x81")
_RF = encode_rf(source=0x1101, destination=0x0A03, group=True, tpdu=b"\x00\x81")


def _running() -> MonitorService:
    service = MonitorService(FakeConnection())  # type: ignore[arg-type]
    service.on_busmonitor_state(BusmonitorState.RUNNING)
    return service


def _telegrams(service: MonitorService) -> list[MonitorRecord]:
    log = service.channel(MonitorKind.BUS).log.snapshot()
    return [record for record in log if record.is_telegram]


def _cell(record: MonitorRecord, column: str) -> str:
    return format_cells(record, ProjectIndex())[COLUMN_INDEX[column]]


@pytest.mark.parametrize(
    "raw",
    [
        build_busmon_ind(_TP1[:4]),  # cut off
        build_busmon_ind(_TP1[:-1] + b"\x00"),  # wrong check octet
        build_busmon_ind(_RF[:-1] + bytes((_RF[-1] ^ 1,))),  # wrong CRC
        build_busmon_ind(b"\x55"),  # no acknowledgement there is
        build_busmon_ind(b"\xf0" + _TP1[1:]),  # L_Poll_Data
        build_busmon_ind(b""),  # nothing in it
        bytes.fromhex("2B0903"),  # additional information longer than the frame
        b"\x2b",
    ],
)
def test_a_damaged_frame_is_marked_and_recording_goes_on(raw: bytes) -> None:
    service = _running()
    service.on_busmonitor_cemi(raw)
    service.on_busmonitor_cemi(build_busmon_ind(_TP1))
    damaged, good = _telegrams(service)
    assert _cell(damaged, "service") == S.ROW_INVALID_FRAME
    assert _cell(damaged, "raw_data") == raw.hex(" ").upper()
    assert _cell(good, "service") == S.ROW_FROM_BUS
    assert _cell(good, "destination_address") == "1/2/3"


def test_an_unknown_message_is_shown_by_its_code() -> None:
    service = _running()
    service.on_busmonitor_cemi(bytes.fromhex("FC000001"))
    (record,) = _telegrams(service)
    assert _cell(record, "service") == S.ROW_FROM_BUS
    assert _cell(record, "message_code") == "$FC"
    assert _cell(record, "raw_data") == "FC 00 00 01"


def test_an_empty_frame_is_not_recorded() -> None:
    service = _running()
    service.on_busmonitor_cemi(b"")
    assert _telegrams(service) == []
    # One of a file is shown as damaged.
    empty = MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0)
    assert _cell(empty, "service") == S.ROW_INVALID_FRAME


def test_an_acknowledgement_after_a_damaged_frame_belongs_to_no_frame() -> None:
    service = _running()
    for frame in (_TP1, _TP1[:4], b"\xcc"):
        service.on_busmonitor_cemi(build_busmon_ind(frame))
    assert [record.iack for record in _telegrams(service)] == [None, None, None]


def test_any_octets_are_recorded_and_shown() -> None:
    chance = random.Random(1121)
    service = _running()
    count = 3000
    for _ in range(count):
        frame = bytearray(chance.choice((_TP1, _RF)))
        for _ in range(chance.randrange(4)):
            frame[chance.randrange(len(frame))] = chance.randrange(256)
        raw = bytearray(
            build_busmon_ind(
                bytes(frame[: chance.randrange(len(frame) + 1)]),
                status=chance.randrange(256),
                timestamp=chance.randrange(1 << 16),
            )
        )
        if chance.random() < 0.3:
            raw[chance.randrange(9)] = chance.randrange(256)
        service.on_busmonitor_cemi(bytes(raw))
    records = _telegrams(service)
    assert len(records) == count
    for record in records:
        assert _cell(record, "raw_data") == record.raw.hex(" ").upper()


def test_a_loaded_recording_has_the_same_acknowledgements() -> None:
    service = _running()
    data, ack = build_busmon_ind(_TP1), build_busmon_ind(b"\xcc")
    nak, busy = build_busmon_ind(b"\x0c"), build_busmon_ind(b"\xc0")
    service.on_busmonitor_cemi(ack)  # follows the start entry
    for raw in (data, ack, ack, data, data, nak, build_busmon_ind(_RF), busy):
        service.on_busmonitor_cemi(raw)
    service.on_busmonitor_cemi(build_busmon_ind(_TP1[:4]))  # cut off
    service.on_busmonitor_cemi(ack)
    # Another entry between a frame and the next acknowledgement.
    service.on_busmonitor_cemi(data)
    service.on_link_state(False)
    service.on_link_state(True)
    service.on_busmonitor_cemi(ack)

    recorded = service.channel(MonitorKind.BUS).log.snapshot()
    before = [record.iack for record in recorded]
    assert [iack for iack in before if iack is not None] == [
        TP1Acknowledgement.ACK,
        TP1Acknowledgement.NAK,
        TP1Acknowledgement.BUSY,
    ]
    cells = [_cell(record, "iack") for record in recorded]
    exported = export_xml(recorded)
    loaded = import_xml(exported).records
    assert [record.iack for record in loaded] == before
    service.load(MonitorKind.BUS, loaded)
    shown = service.channel(MonitorKind.BUS).log.snapshot()
    assert [_cell(record, "iack") for record in shown] == cells
    assert export_xml(shown) == exported


def test_an_acknowledgement_after_a_skipped_telegram_belongs_to_no_frame() -> None:
    service = _running()
    for raw in (_TP1, b"\xcc"):
        service.on_busmonitor_cemi(build_busmon_ind(raw))
    lines = export_xml(_telegrams(service)).decode().splitlines(keepends=True)
    other = lines[2].replace("CommonEmi", "Other")
    result = import_xml("".join([*lines[:3], other, *lines[3:]]).encode())
    assert result.skipped == 1
    assert [record.iack for record in result.records] == [None, None]
