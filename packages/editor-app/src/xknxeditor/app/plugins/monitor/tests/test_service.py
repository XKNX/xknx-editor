"""Tests for the monitor service: recordings, sessions and latest-value tracking."""

from __future__ import annotations

import time
from datetime import datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import (
    DeviceDescriptorRead,
    DeviceDescriptorResponse,
    GroupValueRead,
    GroupValueWrite,
    IndividualAddressRead,
)

from xknxeditor.app.plugins.connection.busmonitor import (
    TP1Acknowledgement,
    build_busmon_ind,
    encode_tp1,
)
from xknxeditor.app.plugins.connection.messages import S as CONNECTION_S
from xknxeditor.app.plugins.connection.service import (
    SECURED_OPERATION_RUNS,
    BusmonitorState,
    LinkInfo,
)
from xknxeditor.app.plugins.monitor.records import Mode, MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import (
    LINK_LAYER_KINDS,
    MonitorKind,
    MonitorService,
)
from xknxeditor.app.plugins.monitor.tests.service_support import (
    FakeConnection,
    FakeXknx,
    _raw,
)


def _service() -> MonitorService:
    svc = MonitorService(connection=object())  # type: ignore[arg-type]  # on_raw_cemi ignores it
    return svc


def test_write_recorded_in_log_and_latest() -> None:
    svc = _service()
    svc.on_raw_cemi(_raw("1/2/3", GroupValueWrite(DPTBinary(1))), None)  # type: ignore[arg-type]
    log = svc.telegrams()
    assert len(log) == 1
    assert log[0].destination == "1/2/3"
    assert log[0].service == "Write"
    assert log[0].source == "1.1.1"
    assert svc.latest("1/2/3") is not None


def test_read_logged_but_not_a_latest_value() -> None:
    svc = _service()
    svc.on_raw_cemi(_raw("0/0/1", GroupValueRead()), None)  # type: ignore[arg-type]
    assert len(svc.telegrams()) == 1
    assert svc.telegrams()[0].service == "Read"
    assert svc.latest("0/0/1") is None  # a read carries no value


def test_clear_empties_log_and_values() -> None:
    svc = _service()
    svc.on_raw_cemi(_raw("1/2/3", GroupValueWrite(DPTBinary(1))), None)  # type: ignore[arg-type]
    svc.clear()
    assert svc.telegrams() == []
    assert svc.latest("1/2/3") is None


def _connected() -> tuple[MonitorService, FakeConnection]:
    connection = FakeConnection()
    service = MonitorService(connection)  # type: ignore[arg-type]
    connection.xknx = FakeXknx("1.1.250")
    service.on_connected()
    return service, connection


def _kinds(service: MonitorService, kind: MonitorKind) -> list[RecordKind]:
    return [record.kind for record in service.channel(kind).log.snapshot()]


def _frame(code: CEMIMessageCode, destination: Any, payload: Any, src: str) -> bytes:
    telegram = Telegram(destination_address=destination, payload=payload)
    data = CEMILData.init_from_telegram(telegram, src_addr=IndividualAddress(src))
    return CEMIFrame(code=code, data=data).to_knx()


def test_sessions_write_start_and_stop_entries() -> None:
    service, connection = _connected()
    start = service.channel(MonitorKind.GROUP).log.snapshot()[0]
    assert start.kind is RecordKind.START
    assert start.mode is Mode.LINK_LAYER
    assert start.connection_options.startswith("Type=IpTunneling;HostAddress=10.0.0.2")
    service.on_raw_cemi(_raw("1/2/3", GroupValueWrite(DPTBinary(1))))
    service.on_link_state(False)
    service.on_link_state(True)
    service.stop(MonitorKind.GROUP)
    service.on_raw_cemi(_raw("1/2/3", GroupValueWrite(DPTBinary(0))))
    assert _kinds(service, MonitorKind.GROUP) == [
        RecordKind.START,
        RecordKind.TELEGRAM,
        RecordKind.CONNECTION_LOST,
        RecordKind.CONNECTION_ESTABLISHED,
        RecordKind.STOP,
    ]
    telegram = service.channel(MonitorKind.GROUP).log.snapshot()[1]
    assert telegram.connection_name == "IP Tunneling (10.0.0.2:3671 Udp)"
    service.start(MonitorKind.GROUP)
    connection.xknx = None
    service.on_disconnected()
    assert _kinds(service, MonitorKind.GROUP)[-2:] == [
        RecordKind.START,
        RecordKind.STOP,
    ]


def test_group_monitor_records_own_telegrams_as_to_bus() -> None:
    service, _ = _connected()
    con = _frame(
        CEMIMessageCode.L_DATA_CON,
        GroupAddress("1/2/3"),
        GroupValueWrite(DPTBinary(1)),
        "1.1.250",
    )
    service.on_raw_cemi(con)
    record = service.channel(MonitorKind.GROUP).log.snapshot()[-1]
    assert record.is_telegram
    assert not record.from_bus


def _telegram_raws(service: MonitorService, kind: MonitorKind) -> list[bytes]:
    return [r.raw for r in service.channel(kind).log.snapshot() if r.is_telegram]


def _negative(raw: bytes) -> bytes:
    """``raw`` (an L_Data.con) with the confirm error bit set in Ctrl1."""
    data = bytearray(raw)
    data[2 + data[1]] |= 0x01
    return bytes(data)


def test_bus_activity_records_everything_but_group_telegrams() -> None:
    service, _ = _connected()
    request = _frame(
        CEMIMessageCode.L_DATA_REQ,
        IndividualAddress("1.1.5"),
        DeviceDescriptorRead(),
        "0.0.0",
    )
    service.on_sent_cemi(request)
    answer = _frame(
        CEMIMessageCode.L_DATA_IND,
        IndividualAddress("1.1.250"),
        DeviceDescriptorResponse(value=0x07B0),
        "1.1.5",
    )
    service.on_raw_cemi(answer)
    other = _frame(
        CEMIMessageCode.L_DATA_IND,
        IndividualAddress("1.1.7"),
        DeviceDescriptorRead(),
        "1.1.5",
    )
    service.on_raw_cemi(other)
    broadcast = _frame(
        CEMIMessageCode.L_DATA_IND,
        GroupAddress("0/0/0"),
        IndividualAddressRead(),
        "1.1.9",
    )
    service.on_raw_cemi(broadcast)
    service.on_raw_cemi(_raw("1/2/3", GroupValueWrite(DPTBinary(1))))
    records = service.channel(MonitorKind.ACTIVITY).log.snapshot()
    assert [r.kind for r in records] == [RecordKind.START] + [RecordKind.TELEGRAM] * 4
    assert [r.raw for r in records[1:]] == [request, answer, other, broadcast]
    assert not records[1].from_bus
    assert all(r.from_bus for r in records[2:])
    assert _telegram_raws(service, MonitorKind.GROUP) == [
        _raw("1/2/3", GroupValueWrite(DPTBinary(1)))
    ]


def test_bus_activity_confirmations() -> None:
    service, _ = _connected()
    request = _frame(
        CEMIMessageCode.L_DATA_REQ,
        IndividualAddress("1.1.5"),
        DeviceDescriptorRead(),
        "1.1.250",
    )
    service.on_sent_cemi(request)
    confirmation = _frame(
        CEMIMessageCode.L_DATA_CON,
        IndividualAddress("1.1.5"),
        DeviceDescriptorRead(),
        "1.1.250",
    )
    # A positive confirmation repeats the request: recorded once.
    service.on_raw_cemi(confirmation)
    assert _telegram_raws(service, MonitorKind.ACTIVITY) == [request]
    # A negative confirmation of a non-group or a group frame is kept.
    failed = _negative(confirmation)
    service.on_raw_cemi(failed)
    group_failed = _negative(
        _frame(
            CEMIMessageCode.L_DATA_CON,
            GroupAddress("1/2/3"),
            GroupValueWrite(DPTBinary(1)),
            "1.1.250",
        )
    )
    service.on_raw_cemi(group_failed)
    assert _telegram_raws(service, MonitorKind.ACTIVITY) == [
        request,
        failed,
        group_failed,
    ]
    assert _telegram_raws(service, MonitorKind.GROUP) == []


def test_only_an_accepted_telegram_changes_the_latest_value() -> None:
    service, _ = _connected()

    def confirmed(value: int) -> bytes:
        return _frame(
            CEMIMessageCode.L_DATA_CON,
            GroupAddress("1/2/3"),
            GroupValueWrite(DPTBinary(value)),
            "1.1.250",
        )

    # Nobody on the bus took the first one: there is no value yet.
    service.on_raw_cemi(_negative(confirmed(1)))
    assert service.latest("1/2/3") is None
    service.on_raw_cemi(confirmed(1))
    before = service.latest("1/2/3")
    assert before is not None and before.payload == DPTBinary(1)

    version = service.values_version
    service.on_raw_cemi(_negative(confirmed(0)))
    assert service.latest("1/2/3") is before
    assert service.values_version == version
    # It was on the bus all the same, and Bus Activity has it.
    assert service.bus_load() > 0
    assert _telegram_raws(service, MonitorKind.ACTIVITY)[-1] == _negative(confirmed(0))


def test_bus_activity_records_other_message_codes() -> None:
    service, _ = _connected()
    reset = bytes.fromhex("F0")  # M_Reset.ind
    malformed = bytes.fromhex("2900BC")
    service.on_raw_cemi(reset)
    service.on_raw_cemi(malformed)
    assert _telegram_raws(service, MonitorKind.ACTIVITY) == [reset, malformed]
    assert _telegram_raws(service, MonitorKind.GROUP) == []


def test_activity_follows_its_recording_state() -> None:
    service, _ = _connected()
    service.stop(MonitorKind.ACTIVITY)
    service.on_raw_cemi(
        _frame(
            CEMIMessageCode.L_DATA_IND,
            IndividualAddress("1.1.7"),
            DeviceDescriptorRead(),
            "1.1.5",
        )
    )
    assert _telegram_raws(service, MonitorKind.ACTIVITY) == []


def test_merged_log_and_limited_telegrams() -> None:
    ticks = iter(range(100, 200))
    connection = FakeConnection()
    service = MonitorService(connection, clock=lambda: next(ticks))  # type: ignore[arg-type]
    connection.xknx = FakeXknx("1.1.250")
    service.on_connected()
    service.on_raw_cemi(_raw("1/2/3", GroupValueWrite(DPTBinary(1))))
    request = _frame(
        CEMIMessageCode.L_DATA_REQ,
        IndividualAddress("1.1.5"),
        DeviceDescriptorRead(),
        "1.1.250",
    )
    service.on_sent_cemi(request)
    service.on_raw_cemi(_raw("1/2/4", GroupValueWrite(DPTBinary(0))))
    merged = service.merged_log(LINK_LAYER_KINDS)
    assert [kind for kind, _record in merged] == [
        MonitorKind.GROUP,
        MonitorKind.ACTIVITY,
        MonitorKind.GROUP,
    ]
    assert [record.ticks for _kind, record in merged] == sorted(
        record.ticks for _kind, record in merged
    )
    newest = service.telegrams(limit=1)
    assert [t.destination for t in newest] == ["1/2/4"]
    assert newest[0].destination_raw == GroupAddress("1/2/4").raw
    assert [t.destination for t in service.telegrams()] == ["1/2/3", "1/2/4"]


def test_bus_monitor_records_frames_and_iack() -> None:
    service, connection = _connected()
    service.start(MonitorKind.BUS)
    assert connection.busmonitor_requests == ["start"]
    service.on_busmonitor_cemi(build_busmon_ind(b"\xcc"))  # not running yet: ignored
    service.on_busmonitor_state(BusmonitorState.RUNNING)
    frame = encode_tp1(source=0x1101, destination=0x0A03, group=True, tpdu=b"\x00\x81")
    service.on_busmonitor_cemi(build_busmon_ind(frame))
    service.on_busmonitor_cemi(build_busmon_ind(b"\xcc"))
    service.on_busmonitor_state(BusmonitorState.OFF)
    records = service.channel(MonitorKind.BUS).log.snapshot()
    assert [r.kind for r in records] == [
        RecordKind.START,
        RecordKind.TELEGRAM,
        RecordKind.TELEGRAM,
        RecordKind.STOP,
    ]
    assert records[0].mode is Mode.BUSMONITOR
    assert records[1].iack is TP1Acknowledgement.ACK
    assert records[2].frame is not None
    assert records[2].frame.type_name == "ACK"


def test_load_stops_recording_and_marks_saved() -> None:
    service, _ = _connected()
    service.on_raw_cemi(_raw("1/2/3", GroupValueWrite(DPTBinary(1))))
    log = service.channel(MonitorKind.GROUP).log
    assert log.has_unsaved
    service.load(
        MonitorKind.GROUP, [MonitorRecord(kind=RecordKind.COMMENT, ticks=0, text="x")]
    )
    assert not service.channel(MonitorKind.GROUP).recording
    assert not log.has_unsaved
    service.on_raw_cemi(_raw("1/2/3", GroupValueWrite(DPTBinary(0))))
    assert _kinds(service, MonitorKind.GROUP) == [RecordKind.COMMENT]


def test_replay_skips_secure_telegrams() -> None:
    service, _ = _connected()
    secure = MonitorRecord(
        kind=RecordKind.TELEGRAM,
        ticks=0,
        raw=bytes.fromhex("2900BCE0110108010A03F1100000000000"),
    )
    plan = service.start_replay([secure])
    assert plan.skipped_secure == 1
    assert not plan.items
    assert not service.replaying


_HOME_ASSISTANT = LinkInfo("Home Assistant", "224.0.23.12", 3671, "IpRouting")


def _ha_frame(address: str, value: int) -> bytes:
    return _frame(
        CEMIMessageCode.L_DATA_IND,
        GroupAddress(address),
        GroupValueWrite(DPTBinary(value)),
        "1.1.7",
    )


def test_home_assistants_telegrams_while_not_connected() -> None:
    connection = FakeConnection()
    service = MonitorService(connection)  # type: ignore[arg-type]
    when = datetime(2026, 11, 6, 10, 0, 0)
    assert service.on_foreign_cemi(_ha_frame("1/2/3", 1), when, _HOME_ASSISTANT)
    latest = service.latest("1/2/3")
    assert latest is not None and latest.timestamp == when
    # An older value (the latest values at the start) does not replace a newer one.
    service.on_foreign_cemi(
        _ha_frame("1/2/3", 0), datetime(2026, 11, 6, 9, 0), _HOME_ASSISTANT, log=False
    )
    assert service.latest("1/2/3").timestamp == when  # type: ignore[union-attr]
    assert _kinds(service, MonitorKind.GROUP) == [RecordKind.START, RecordKind.TELEGRAM]
    group = service.channel(MonitorKind.GROUP)
    assert group.connection_name == _HOME_ASSISTANT.endpoint_name

    # The app's own connection: its session replaces Home Assistant's, whose telegrams it
    # carries itself now.
    connection.xknx = FakeXknx("1.1.250")
    service.on_connected()
    assert _kinds(service, MonitorKind.GROUP)[-2:] == [
        RecordKind.STOP,
        RecordKind.START,
    ]
    assert group.connection_name == connection.link_info.endpoint_name
    assert not service.on_foreign_cemi(_ha_frame("1/2/4", 1), when, _HOME_ASSISTANT)


def test_home_assistants_history_replaces_the_group_monitor() -> None:
    service = MonitorService(FakeConnection())  # type: ignore[arg-type]
    frames = [
        (_ha_frame("1/2/4", 1), datetime(2026, 11, 6, 10, 0, 2)),
        (_ha_frame("1/2/3", 1), datetime(2026, 11, 6, 10, 0, 1)),
        # Not a group telegram: left out.
        (b"\x29\x00", datetime(2026, 11, 6, 10, 0, 3)),
    ]
    assert service.load_foreign(frames, _HOME_ASSISTANT) == 2
    records = service.channel(MonitorKind.GROUP).log.snapshot()
    assert [r.kind for r in records] == [
        RecordKind.START,
        RecordKind.TELEGRAM,
        RecordKind.TELEGRAM,
    ]
    assert records[1].ticks < records[2].ticks
    assert records[0].connector_type == "IpRouting"
    assert not service.channel(MonitorKind.GROUP).recording


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="no tzset on Windows")
def test_another_programs_telegrams_in_the_hour_repeated_when_summer_time_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    try:
        first = datetime(2026, 10, 25, 2, 50)
        second = datetime(2026, 10, 25, 2, 5, fold=1)
        older, newer = _ha_frame("1/2/3", 0), _ha_frame("1/2/3", 1)

        service = MonitorService(FakeConnection())  # type: ignore[arg-type]
        for raw, when in ((older, first), (newer, second), (older, first)):
            service.on_foreign_cemi(raw, when, _HOME_ASSISTANT)
        latest = service.latest("1/2/3")
        assert latest is not None
        assert (latest.timestamp, latest.timestamp.fold) == (second, 1)
        assert latest.payload == DPTBinary(1)

        service.load_foreign([(newer, second), (older, first)], _HOME_ASSISTANT)
        assert [t.timestamp.timestamp() for t in service.telegrams()] == [
            first.timestamp(),
            second.timestamp(),
        ]
    finally:
        monkeypatch.undo()
        time.tzset()


def test_without_a_connection_group_telegrams_go_over_another_programs() -> None:
    connection = FakeConnection()
    service = MonitorService(connection)  # type: ignore[arg-type]
    assert not service.can_send()
    sent: list[tuple[str, object]] = []
    available = [True]

    def elsewhere(address: str, apci: object) -> bool:
        sent.append((address, apci))
        return True

    service.send_elsewhere = elsewhere
    service.elsewhere_available = lambda: available[0]
    assert service.can_send()
    service.send_read("1/2/3")
    assert service.send_payload("1/2/4", DPTBinary(1))
    assert [address for address, _ in sent] == ["1/2/3", "1/2/4"]
    assert connection.sent == []
    available[0] = False
    assert not service.can_send()

    # With a connection of its own: over that one.
    connection.xknx = FakeXknx("1.1.250")
    connection.send_group_telegram = lambda address, payload: connection.sent.append(
        b"x"
    )  # type: ignore[attr-defined]
    service.send_read("1/2/5")
    assert connection.sent == [b"x"]
    assert len(sent) == 2


def test_a_telegram_another_program_could_not_send_is_not_told_as_sent() -> None:
    connection = FakeConnection()
    service = MonitorService(connection)  # type: ignore[arg-type]
    tried: list[str] = []
    connection.send_group_telegram = lambda address, _payload: tried.append(address)  # type: ignore[attr-defined]
    service.send_elsewhere = lambda _address, _apci: False
    service.elsewhere_available = lambda: True
    assert not service.send_payload("1/2/3", DPTBinary(1))
    assert not service.send_read("1/2/4")
    # The connection tells the user that there is none.
    assert tried == ["1/2/3", "1/2/4"]


def test_a_telegram_recorded_in_the_clear_is_not_replayed_to_a_secured_address() -> (
    None
):
    service, connection = _connected()
    connection.secured = frozenset({"1/2/3"})
    records = [
        MonitorRecord(
            kind=RecordKind.TELEGRAM,
            ticks=0,
            raw=_raw(address, GroupValueWrite(DPTBinary(1))),
        )
        for address in ("1/2/3", "1/2/4")
    ]
    plan = service.start_replay(records)
    assert plan.skipped_secure == 1
    assert [
        str(CEMIFrame.from_knx(item.raw).data.dst_addr)  # type: ignore[union-attr]
        for item in plan.items
    ] == ["1/2/4"]


def test_nothing_is_sent_or_replayed_through_local_device_access() -> None:
    """While the connection reaches only a USB interface's own device, no group telegram is
    sent, and a replay does not start."""
    connection = FakeConnection()
    connection.xknx = FakeXknx("1.0.2")
    connection.local_reason = "only the own device"
    service = MonitorService(connection)  # type: ignore[arg-type]
    service.on_connected()
    service.send_read("1/2/3")
    assert not service.send_payload("1/2/3", DPTBinary(1))
    plan = service.start_replay(
        [
            MonitorRecord(
                kind=RecordKind.TELEGRAM,
                ticks=0,
                raw=_raw("1/2/3", GroupValueWrite(DPTBinary(1))),
            )
        ]
    )
    assert plan.refused == "only the own device"
    assert not plan.items and not service.replaying
    assert connection.sent == []


def test_nothing_is_sent_or_replayed_to_a_protected_group_address() -> None:
    from xknxeditor.app.plugins.connection.write_guard import set_protected

    connection = FakeConnection()
    service = MonitorService(connection)  # type: ignore[arg-type]
    sent: list[str] = []
    service.send_elsewhere = lambda address, _apci: sent.append(address) or True
    set_protected(["7/0/"])
    try:
        # Not even a read, also not through another program's connection.
        service.send_read("7/0/1")
        assert not service.send_payload("7/0/2", DPTBinary(1))
        service.send_read("1/2/3")
        assert sent == ["1/2/3"]
        # Every spelling of 7/0/1, which Home Assistant would parse itself.
        for spelling in ("7/1", "14337", "07/0/1"):
            assert service.protected_reason(spelling)
            service.send_read(spelling)
            assert not service.send_payload(spelling, DPTBinary(1))
        assert sent == ["1/2/3"]
        # A replay holding one does not start at all.
        connection.xknx = FakeXknx("1.1.250")
        service.on_connected()
        records = [
            MonitorRecord(
                kind=RecordKind.TELEGRAM,
                ticks=0,
                raw=_raw("1/2/3", GroupValueWrite(DPTBinary(1))),
            ),
            MonitorRecord(
                kind=RecordKind.TELEGRAM,
                ticks=1,
                raw=_raw("7/0/1", GroupValueWrite(DPTBinary(1))),
            ),
        ]
        plan = service.start_replay(records)
        assert plan.refused == "7/0/1 is in the protected group 7/0/"
        assert not plan.items
        assert not service.replaying
        assert connection.sent == []
    finally:
        set_protected([])


@pytest.mark.parametrize("address", ["0/0/0", "0/0/1", "0/1/5"])
def test_nothing_is_sent_or_replayed_to_a_protected_main_group_0(address: str) -> None:
    from xknxeditor.app.plugins.connection.write_guard import set_protected

    service, connection = _connected()
    set_protected(["0/"])
    try:
        assert service.protected_reason(address)
        service.send_read(address)
        assert not service.send_payload(address, DPTBinary(1))
        for payload in (GroupValueRead(), GroupValueWrite(DPTBinary(1))):
            plan = service.start_replay(
                [
                    MonitorRecord(
                        kind=RecordKind.TELEGRAM, ticks=0, raw=_raw(address, payload)
                    )
                ]
            )
            assert not plan.items
            # A replay leaves out what was sent to the broadcast address in any case.
            refused = f"{address} is in the protected group 0/"
            assert plan.refused == ("" if address == "0/0/0" else refused)
        assert connection.sent == []
    finally:
        set_protected([])


def test_nothing_is_sent_without_a_device_to_send_it_secured() -> None:
    service, connection = _connected()
    connection.send_group_telegram = lambda address, payload: connection.sent.append(  # type: ignore[attr-defined]
        b"x"
    )
    connection.secure_reason = "No suitable device available"
    assert (
        service.secure_sender_refusal("1/2/3", write=True) == connection.secure_reason
    )
    assert not service.send_payload("1/2/3", DPTBinary(1))
    service.send_read("1/2/3")
    assert connection.sent == []
    # The user is told what is in the way.
    told: list[str] = []
    connection.log_and_tell = lambda log, event, text, **fields: told.append(text)  # type: ignore[method-assign]
    service.set_logger(cast(Any, SimpleNamespace(warning=None)))
    for reason in (connection.secure_reason, SECURED_OPERATION_RUNS):
        connection.secure_reason = reason
        assert not service.send_payload("1/2/3", DPTBinary(1))
    assert told == [
        CONNECTION_S.NO_SECURE_SENDER_WRITE.format(address="1/2/3"),
        CONNECTION_S.REFUSED_BUSY,
    ]
    assert connection.sent == []
    connection.secure_reason = ""
    assert service.send_payload("1/2/3", DPTBinary(1))
    assert connection.sent == [b"x"]
    # Without a connection of its own, nothing of the editor's is in the way.
    connection.xknx = None
    connection.secure_reason = "No suitable device available"
    assert service.secure_sender_refusal("1/2/3", write=True) == ""
