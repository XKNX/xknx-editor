from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from xknx import XKNX
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from editor_gui.plugins.monitor import table
from editor_gui.plugins.monitor.address_menu import Address, ProjectPlaces
from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.table import TelegramView
from editor_gui.plugins.monitor.tests.screen import Screen
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.monitor.formatting import GroupAddressEntry, ProjectIndex
from xknxeditor.app.plugins.monitor.frames import L_DATA_CON, decode_cemi
from xknxeditor.app.plugins.monitor.records import (
    TICKS_PER_SECOND,
    MonitorRecord,
    RecordKind,
)
from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService
from xknxeditor.app.tests.waiting import wait_until


def telegram(address: str, value: int | None = 1, seconds: float = 0) -> MonitorRecord:
    """A received write of ``value`` (None: a read) to ``address``."""
    payload = GroupValueRead() if value is None else GroupValueWrite(DPTBinary(value))
    raw = CEMIFrame(
        code=CEMIMessageCode.L_DATA_IND,
        data=CEMILData.init_from_telegram(
            Telegram(
                destination_address=GroupAddress(address),
                payload=payload,
                source_address=IndividualAddress("1.1.5"),
            )
        ),
    ).to_knx()
    return MonitorRecord(
        kind=RecordKind.TELEGRAM, ticks=int(seconds * TICKS_PER_SECOND), raw=raw
    )


def confirmed(service: MonitorService, raw: bytes) -> Future[None]:
    """What sending ``raw`` returns, with the interface's confirmation (L_Data.con) received, but
    not recorded."""
    replay = service._replay  # pyright: ignore[reportPrivateUsage]
    if replay is not None:
        replay.sends.heard(decode_cemi(bytes((L_DATA_CON,)) + raw[1:]))
    future: Future[None] = Future()
    future.set_result(None)
    return future


class NotedPlaces(ProjectPlaces):
    """Notes what is shown, of a project that has all but the addresses in ``missing``."""

    def __init__(self) -> None:
        self.shown: list[Address] = []
        self.missing: dict[Address, str] = {}

    def why_not(self, address: Address) -> str:
        return self.missing.get(address, "")

    def show(self, address: Address) -> None:
        self.shown.append(address)


class Monitor:
    """One monitor of a connected editor, on a screen."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, kind: MonitorKind) -> None:
        self.kind = kind
        self.connection = ConnectionService()
        self.connection.set_logger(MagicMock())
        self.connection.set_connection(XKNX(), None)
        self.sent: list[CEMIFrame] = []
        self.on_send: Callable[[], None] = lambda: None
        monkeypatch.setattr(self.connection, "send_cemi", self._send)
        self.service = MonitorService(self.connection)
        self.notices: list[str] = []
        self.view = TelegramView(
            kind, self.service, self.connection, self.notices.append
        )
        self.index = ProjectIndex(
            group_addresses={
                GroupAddress("1/2/3").raw: GroupAddressEntry(
                    "1/2/3", "Kitchen", "DPST-1-1"
                )
            }
        )
        self.screen = Screen(monkeypatch, lambda: self.view.render(self.index, None))

    def _send(self, raw: bytes) -> Future[None]:
        self.sent.append(CEMIFrame.from_knx(raw))
        self.on_send()
        return confirmed(self.service, raw)

    @property
    def log(self):
        return self.service.channel(self.kind).log

    def record(self, *records: MonitorRecord) -> None:
        for record in records:
            self.log.append(record)

    def press(self, icon: str, name: str) -> None:
        """Press a button of the toolbar."""
        self.screen.click(f"{icon}##{name}_{self.kind.value}")

    def clear(self) -> None:
        self.press(table.ICON_CLEAR, S.MONITOR_CLEAR)

    def ask_import(self) -> None:
        self.press(table.ICON_IMPORT, S.TOOL_IMPORT)

    def replay(self) -> None:
        self.press(table.ICON_REPLAY, S.TOOL_REPLAY)

    def replay_ended(self) -> None:
        """Wait for the replay, then draw what it reports."""
        wait_until(lambda: not self.service.replaying, "the end of the replay")
        self.screen.frame()

    def export(self, path: Path, scope: str | None = None) -> None:
        self.press(table.ICON_EXPORT, S.TOOL_EXPORT)
        if scope is not None:
            self.screen.click(scope)
        self.screen.click(S.BTN_OK)
        self.screen.saving[-1].choose(path)
        self.screen.frame()
        self.screen.frame()  # with the message

    def select(self, *records: MonitorRecord) -> None:
        self.screen.frame()  # only what is shown can be selected
        self.view.selected = {record.number for record in records}

    @property
    def sent_to(self) -> list[str]:
        return [
            str(frame.data.dst_addr)
            for frame in self.sent
            if isinstance(frame.data, CEMILData)
        ]
