"""What the Group Monitor does not send: the user gets the message of the Write Value dialog, once
and in their language, and the log has one entry (#2097)."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from xknx import XKNX
from xknx.dpt import DPTBinary
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.telegram_view_support import (
    Monitor,
    confirmed,
    telegram,
)
from editor_gui.strings import get_locale, set_locale
from editor_gui.widgets.toasts import log_toast
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.connection.messages import S as M
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.write_guard import set_protected
from xknxeditor.app.plugins.logger.service import LogRecord, LogService
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.replay import Replayer, ReplaySends, RunningReplay
from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService
from xknxeditor.app.tests.waiting import wait_until

# pyright: reportPrivateUsage=false

_WRITE = GroupValueWrite(DPTBinary(1))
_SECURE = bytes.fromhex("2900BCE0110108010A03F1100000000000")


class _Editor:
    """A connected editor with its log, and every message the user sees: ``told``, then toasts
    of the log."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.log = LogService()
        self.connection = ConnectionService()
        self.connection.set_logger(Logger(self.log, "connection"))
        self.connection.set_connection(XKNX(), None)
        self.sent: list[bytes] = []
        monkeypatch.setattr(self.connection, "send_cemi", self._send)
        self.told: list[str] = []
        self.connection.tell = self.told.append
        self.monitor = MonitorService(self.connection)
        self.monitor.set_logger(Logger(self.log, "monitor"))
        self.log.take_new()

    def _send(self, raw: bytes) -> object:
        self.sent.append(raw)
        return confirmed(self.monitor, raw)

    def take(self) -> tuple[list[str], list[LogRecord]]:
        for text in self.told:
            self.log.log_told(text)  # as its toast does: logs what has no entry yet
        records = [r for r in self.log.take_new() if r.level in ("warning", "error")]
        toasts = [log_toast(r.level, r.plugin, r.event, r.payload) for r in records]
        shown = [*self.told, *(toast for toast in toasts if toast is not None)]
        self.told.clear()
        return shown, records

    def dialog(self, address: str, payload: GroupValueRead | GroupValueWrite) -> str:
        """What Read Value and the Write Value dialog tell."""
        assert self.connection.send_group_value(address, payload) is None
        (text,), _records = self.take()
        return text


@pytest.fixture(params=["en", "de"])
def editor(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[_Editor]:
    before = get_locale()
    set_locale(request.param)
    yield _Editor(monkeypatch)
    set_protected([])
    set_locale(before)


def _secured(editor: _Editor, monkeypatch: pytest.MonkeyPatch) -> None:
    """1/2/3 is sent secured, and no device can."""
    monkeypatch.setattr(
        editor.connection, "_sent_secured", lambda address: address == "1/2/3"
    )


def test_a_secured_address_no_device_can_send_to(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    _secured(editor, monkeypatch)
    text = editor.dialog("1/2/3", _WRITE)
    assert text == M.NO_SECURE_SENDER_WRITE.format(address="1/2/3")
    assert not editor.monitor.send_payload("1/2/3", DPTBinary(1))
    shown, (record,) = editor.take()
    assert shown == [text]
    assert (record.plugin, record.event) == ("monitor", "not sent")
    assert record.payload["address"] == "1/2/3"
    # The reason in the log and over MCP stays the technical one.
    reason = editor.monitor.secure_sender_refusal("1/2/3", write=True)
    assert record.payload["reason"] == reason
    assert reason.startswith("No suitable device available")

    text = editor.dialog("1/2/3", GroupValueRead())
    assert text == M.NO_SECURE_SENDER_READ.format(address="1/2/3")
    editor.monitor.send_read("1/2/3")
    shown, records = editor.take()
    assert shown == [text] and len(records) == 1
    assert editor.sent == []


def test_a_protected_address(editor: _Editor, monkeypatch: pytest.MonkeyPatch) -> None:
    _secured(editor, monkeypatch)
    set_protected(["1/2/"])
    text = editor.dialog("1/2/3", _WRITE)
    assert text == M.SEND_PROTECTED
    for address in ("1/2/3", "1/2/4"):
        assert not editor.monitor.send_payload(address, DPTBinary(1))
        shown, records = editor.take()
        assert shown == [text] and len(records) == 1
        editor.monitor.send_read(address)
        shown, (record,) = editor.take()
        assert shown == [text]
        assert record.payload["reason"] == f"{address} is in the protected group 1/2/"
    assert editor.sent == []


def test_a_replay_with_a_protected_address(editor: _Editor) -> None:
    set_protected(["7/0/"])
    plan = editor.monitor.start_replay([telegram("1/2/3"), telegram("7/0/1")])
    assert plan.refused and not plan.items
    shown, (record,) = editor.take()
    assert shown == [M.SEND_PROTECTED]
    assert record.event == "replay not started"
    assert record.payload["reason"] == plan.refused
    assert editor.sent == []


def test_a_replay_while_bus_writes_are_blocked(editor: _Editor) -> None:
    editor.connection.block_bus_writes = True
    assert editor.monitor.start_replay([telegram("1/2/3")]).blocked
    shown, records = editor.take()
    assert shown == [M.REFUSED_WRITES_BLOCKED] and len(records) == 1


def test_a_replay_through_local_device_access(editor: _Editor) -> None:
    editor.connection.local_device = cast(Any, SimpleNamespace(address="1.0.2"))
    plan = editor.monitor.start_replay([telegram("1/2/3")])
    shown, records = editor.take()
    assert shown == [M.LOCAL_DEVICE_NO_GROUP_TELEGRAMS.format(local="1.0.2")]
    assert plan.refused == shown[0] and len(records) == 1


def test_secured_telegrams_left_out_of_a_replay_are_told_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Replay in the window, with a recording that has a secured telegram: the toast of the
    window alone, and one entry in the log."""
    context = imgui.create_context()
    imgui.get_io().set_ini_filename("")
    imgui.get_io().display_size = imgui.ImVec2(1280, 800)
    imgui.get_io().backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        monitor = Monitor(monkeypatch, MonitorKind.GROUP)
        log = LogService()
        monitor.service.set_logger(Logger(log, "monitor"))
        monitor.record(
            MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0, raw=_SECURE),
            telegram("1/2/3"),
        )
        log.take_new()
        monitor.replay()
        monitor.replay_ended()
    finally:
        imgui.destroy_context(context)
    assert monitor.sent_to == ["1/2/3"]
    assert monitor.notices == [S.REPLAY_SECURE_SKIPPED(1).format(count=1)]
    (record,) = (r for r in log.take_new() if r.level in ("warning", "error"))
    assert record.event == "Data Secure telegrams are not replayed"
    assert record.payload["count"] == "1"
    assert log_toast(record.level, record.plugin, record.event, record.payload) is None


def _raw(address: str) -> bytes:
    return telegram(address).raw


def test_each_replay_tells_why_it_left_telegrams_out(editor: _Editor) -> None:
    def send(raw: bytes) -> object:
        editor.connection.block_bus_writes = True
        return confirmed(editor.monitor, raw)

    editor.connection.send_cemi = cast(Any, send)
    for _ in range(2):
        editor.connection.block_bus_writes = False
        plan = editor.monitor.start_replay([telegram(f"1/2/{n}") for n in range(1, 5)])
        assert len(plan.items) == 4
        wait_until(lambda: not editor.monitor.replaying, "the end of the replay")
        assert editor.monitor.replay_result == (1, False)
        shown, records = editor.take()
        assert shown == [M.REFUSED_WRITES_BLOCKED] and len(records) == 3


def test_telegrams_refused_during_a_replay_are_told_once(editor: _Editor) -> None:
    """Protected, and Block Bus Writes switched on, while it runs: each reason is told with its
    first telegram, and the log has every telegram."""
    monitor = editor.monitor
    replay = RunningReplay(
        Replayer(lambda _raw: None),
        ReplaySends(editor.connection.cancel_operation),
        None,
    )
    set_protected(["7/0/"])
    assert monitor._send_replayed(replay, _raw("1/2/3"))
    assert not monitor._send_replayed(replay, _raw("7/0/1"))
    assert not monitor._send_replayed(replay, _raw("7/0/2"))
    editor.connection.block_bus_writes = True
    assert not monitor._send_replayed(replay, _raw("1/2/3"))
    assert not monitor._send_replayed(replay, _raw("1/2/4"))
    shown, records = editor.take()
    assert shown == [M.SEND_PROTECTED, M.REFUSED_WRITES_BLOCKED]
    assert [r.event for r in records] == ["replayed telegram not sent"] * 4
    assert ["7/0/2" in r.payload["reason"] for r in records] == [
        False,
        True,
        False,
        False,
    ]
    assert editor.sent == [_raw("1/2/3")]
