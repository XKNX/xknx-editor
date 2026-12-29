"""The Group Monitor's panel over a connection that only records what would be sent."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui
from xknx import XKNX
from xknx.telegram import GroupAddress

from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.screen import Screen
from editor_gui.plugins.monitor.ui import MonitorPanel
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.write_guard import set_protected
from xknxeditor.app.plugins.monitor.formatting import GroupAddressEntry, ProjectIndex
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService

# A received write of 1 to 3/0/32.
_RAW = bytes.fromhex("2900BCE0102F1820010081")
_WRITE = f"{S.MONITOR_WRITE}##mon_cmd_write"
_READ = f"{S.MONITOR_READ}##mon_cmd_read"


class Panel:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.connection = ConnectionService()
        self.connection.set_logger(MagicMock())
        self.connection.set_connection(XKNX(), None)
        self.sent: list[tuple[str, object]] = []
        monkeypatch.setattr(
            self.connection,
            "send_group_telegram",
            lambda address, payload: self.sent.append((address, payload)),
        )
        self.service = MonitorService(self.connection)
        self.session = 1
        addresses = [("3/0/32", "Kitchen"), ("1/2/4", "Garage"), ("1/1/44", "Lamp")]
        self.index = index = ProjectIndex(
            group_addresses={
                GroupAddress(address).raw: GroupAddressEntry(address, name, "DPST-1-1")
                for address, name in addresses
            }
        )
        self.group_addresses = group_addresses = [
            SimpleNamespace(
                id=number,
                address=address,
                raw=GroupAddress(address).raw,
                name=name,
                datapoint_type="DPST-1-1",
            )
            for number, (address, name) in enumerate(addresses)
        ]
        self.panel = MonitorPanel(
            self.service,
            self.connection,
            lambda: cast(Any, group_addresses),
            lambda: index,
            get_session=lambda: self.session,
        )

        self.screen = Screen(monkeypatch, self._draw)
        self.objects = False

    def _draw(self) -> None:
        # The Group Objects tab apart: a click would have to select its tab first.
        if self.objects:
            self.panel._render_group_objects()  # pyright: ignore[reportPrivateUsage]
        else:
            self.panel.render()


@pytest.fixture
def panel(monkeypatch: pytest.MonkeyPatch) -> Iterator[Panel]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield Panel(monkeypatch)
    set_protected([])
    imgui.destroy_context(ctx)


def _focus_telegram(panel: Panel) -> None:
    """Click the row of a received telegram: the command bar takes its address and value."""
    record = MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0, raw=_RAW)
    panel.service.channel(MonitorKind.GROUP).log.append(record)
    panel.panel._views[MonitorKind.GROUP].focused = record  # pyright: ignore[reportPrivateUsage]
    panel.screen.frame()


def _type_address(panel: Panel, text: str) -> None:
    panel.panel._cmd_address = text  # pyright: ignore[reportPrivateUsage]
    panel.screen.frame()


def _press_enter_in_the_value_field(panel: Panel, monkeypatch: Any) -> None:
    """Enter as the value field reports it; without a field nothing can be pressed."""
    value = panel.panel._cmd_value  # pyright: ignore[reportPrivateUsage]
    real = value.render

    def render(*args: Any, **kwargs: Any) -> bool:
        real(*args, **kwargs)
        return True

    with monkeypatch.context() as patch:
        patch.setattr(value, "render", render)
        panel.screen.frame()
