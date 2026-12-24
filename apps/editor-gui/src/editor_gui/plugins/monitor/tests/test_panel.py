"""The Group Monitor's and the Group Objects tab's Write and Read: what they send, to which group
address, and what they refuse. Nothing reaches a bus."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui
from xknx import XKNX
from xknx.dpt import DPTBinary
from xknx.telegram import GroupAddress
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.connection.write_guard import set_protected
from editor_gui.plugins.monitor.formatting import GroupAddressEntry, ProjectIndex
from editor_gui.plugins.monitor.records import MonitorRecord, RecordKind
from editor_gui.plugins.monitor.service import MonitorKind, MonitorService
from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.screen import Screen
from editor_gui.plugins.monitor.ui import MonitorPanel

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
        addresses = [("3/0/32", "Kitchen"), ("1/2/4", "Garage")]
        index = ProjectIndex(
            group_addresses={
                GroupAddress(address).raw: GroupAddressEntry(address, name, "DPST-1-1")
                for address, name in addresses
            }
        )
        group_addresses = [
            SimpleNamespace(
                id=number, address=address, name=name, datapoint_type="DPST-1-1"
            )
            for number, (address, name) in enumerate(addresses)
        ]
        self.panel = MonitorPanel(
            self.service,
            self.connection,
            lambda: cast(Any, group_addresses),
            lambda: index,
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


def test_write_and_read_use_the_clicked_telegram(panel: Panel) -> None:
    panel.screen.frame()
    assert not panel.screen.buttons[_WRITE] and not panel.screen.buttons[_READ]
    _focus_telegram(panel)
    panel.screen.click(_WRITE)
    panel.screen.click(_READ)
    assert panel.sent == [
        ("3/0/32", GroupValueWrite(DPTBinary(1))),
        ("3/0/32", GroupValueRead()),
    ]


@pytest.mark.parametrize("objects", [False, True])
def test_a_protected_group_address_is_neither_written_nor_read(
    panel: Panel, objects: bool
) -> None:
    set_protected(["3/0/"])
    panel.objects = objects
    if objects:
        panel.panel._selected = "3/0/32"  # pyright: ignore[reportPrivateUsage]
        panel.screen.frame()
        write, read = S.MONITOR_WRITE, S.MONITOR_READ
    else:
        _focus_telegram(panel)
        write, read = _WRITE, _READ
    assert not panel.screen.buttons[write] and not panel.screen.buttons[read]
    assert panel.screen.shows(S.MONITOR_PROTECTED)


def test_without_a_connection_nothing_can_be_sent(panel: Panel) -> None:
    panel.connection.set_connection(None, None)
    _focus_telegram(panel)
    assert not panel.screen.buttons[_WRITE] and not panel.screen.buttons[_READ]
    assert panel.screen.shows(S.MONITOR_DISCONNECTED)


def test_the_group_objects_tab_shows_and_reads_values(panel: Panel) -> None:
    panel.objects = True
    panel.screen.frame()
    assert not panel.screen.buttons[S.MONITOR_READ]  # no group address selected
    panel.service.on_raw_cemi(_RAW)
    panel.panel._selected = "1/2/4"  # pyright: ignore[reportPrivateUsage]
    panel.screen.frame()
    latest = panel.service.latest("3/0/32")
    assert latest is not None and panel.screen.shows(latest.time_str)
    panel.screen.click(S.MONITOR_READ)
    assert panel.sent == [("1/2/4", GroupValueRead())]


def test_extended_shows_in_every_monitor(panel: Panel) -> None:
    panel.panel.set_layout_toggler(panel.panel.toggle_monitor_extended)
    panel.screen.click(S.MONITOR_SHOW_EXTENDED)
    assert panel.panel.monitor_extended
    views = panel.panel._views  # pyright: ignore[reportPrivateUsage]
    assert all(view.extended for view in views.values())
    panel.screen.click(S.MONITOR_HIDE_EXTENDED)
    assert not panel.panel.monitor_extended


def test_the_group_objects_tab_finds_every_word_in_any_order(panel: Panel) -> None:
    panel.objects = True
    listed: list[list[str]] = []
    draw = panel.panel._render_table  # pyright: ignore[reportPrivateUsage]

    def record(shown: list[Any]) -> None:
        listed.append([ga.address for ga in shown])
        draw(shown)

    panel.panel._render_table = record  # pyright: ignore[reportPrivateUsage]
    for text, expected in (
        ("kitchen 3/0", ["3/0/32"]),
        ("3/0 KITCHEN", ["3/0/32"]),
        ("garage", ["1/2/4"]),
        ("garage 3/0", []),
        (" ", ["3/0/32", "1/2/4"]),
    ):
        panel.panel._filter = text  # pyright: ignore[reportPrivateUsage]
        panel.screen.frame()
        assert listed[-1] == expected, text
