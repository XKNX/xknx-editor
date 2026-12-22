"""The Timeline reads the telegrams and prepares its list of group addresses again only when they
changed, draws only the rows of the list that show, and its time window moves on by itself."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTArray
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueWrite

from editor_gui.plugins.monitor.service import (
    MonitorKind,
    MonitorService,
    TelegramRecord,
)
from editor_gui.plugins.timeline import ui as timeline_ui
from editor_gui.plugins.timeline.plugin import TimelinePlugin
from editor_gui.plugins.timeline.ui import GaInfo, TimelinePanel

# The panel's points are checked where they are made, not in the drawn picture.
# pyright: reportPrivateUsage=false

_NOW = 1_800_000_000.0


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1000, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _telegram(raw: int, value: int, ago: float = 0.0) -> TelegramRecord:
    return TelegramRecord(
        timestamp=datetime.fromtimestamp(_NOW - ago),
        source="1.1.1",
        destination=str(GroupAddress(raw)),
        service="Write",
        payload=DPTArray((value,)),
        destination_raw=raw,
    )


class _Source:
    """The log and the group addresses a panel shows, and how often it read the telegrams."""

    def __init__(self, info: list[GaInfo]) -> None:
        self.info = info
        self.telegrams: list[TelegramRecord] = []
        self.reads = 0
        self.panel = TimelinePanel(
            self._read, lambda: len(self.telegrams), lambda: self.info, lambda: True
        )

    def _read(self) -> list[TelegramRecord]:
        self.reads += 1
        return list(self.telegrams)

    def values(self) -> dict[int, list[float]]:
        """One frame, and the values the chart then shows of each pinned group address."""
        _frame(self.panel)
        return {
            raw: [value for _time, value in points]
            for raw, points in self.panel._shown_series().items()
        }


def _frame(panel: TimelinePanel) -> None:
    imgui.new_frame()
    imgui.set_next_window_pos(imgui.ImVec2(0, 0))
    imgui.set_next_window_size(imgui.ImVec2(900, 300))
    imgui.begin("Timeline")
    panel.render()
    imgui.end()
    imgui.end_frame()


def _info(count: int, dpt: str = "DPST-5-10") -> list[GaInfo]:
    return [(raw, f"{GroupAddress(raw)}  Light {raw}", dpt) for raw in range(1, count)]


@pytest.mark.usefixtures("context")
def test_the_telegrams_are_read_again_only_when_the_log_changed() -> None:
    source = _Source(_info(5))
    source.telegrams = [_telegram(1, 0), _telegram(2, 1), _telegram(1, 1)]
    source.panel._pinned = {1}
    for _ in range(3):
        assert source.values() == {1: [0.0, 1.0]}
    assert source.reads == 1

    source.telegrams.append(_telegram(1, 0))
    assert source.values() == {1: [0.0, 1.0, 0.0]}
    assert source.reads == 2


@pytest.mark.usefixtures("context")
def test_pinning_another_address_and_another_datapoint_type_show_at_once() -> None:
    source = _Source(_info(5))
    source.telegrams = [_telegram(1, 0), _telegram(2, 1)]
    source.panel._pinned = {1}
    assert source.values() == {1: [0.0]}
    source.panel._pinned.add(2)
    assert source.values() == {1: [0.0], 2: [1.0]}
    source.panel._pinned.discard(1)
    assert source.values() == {2: [1.0]}
    # Another project, or an edit: the address has a type its telegrams do not fit, then none.
    source.info = _info(5, "DPST-9-1")
    assert source.values() == {2: []}
    source.info = []
    assert source.values() == {2: []}
    source.info = _info(5)
    assert source.values() == {2: [1.0]}


@pytest.mark.usefixtures("context")
def test_the_time_window_moves_on_without_new_telegrams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [_NOW]
    monkeypatch.setattr(timeline_ui, "time", SimpleNamespace(time=lambda: now[0]))
    source = _Source(_info(5))
    source.telegrams = [
        _telegram(1, 1, ago=100),
        _telegram(1, 0, ago=50),
        _telegram(1, 1, ago=10),
    ]
    source.panel._pinned = {1}
    source.panel._window_s = 60.0
    assert source.values() == {1: [0.0, 1.0]}
    now[0] += 20
    assert source.values() == {1: [1.0]}
    now[0] += 60
    assert source.values() == {1: []}
    # The older points are not lost: a longer window shows them again.
    source.panel._window_s = 300.0
    assert source.values() == {1: [1.0, 0.0, 1.0]}
    source.panel._window_s = 0.0
    assert source.values() == {1: [1.0, 0.0, 1.0]}
    assert source.reads == 1


@pytest.mark.usefixtures("context")
def test_only_the_rows_that_show_are_drawn(monkeypatch: pytest.MonkeyPatch) -> None:
    drawn: list[int] = []
    pin: set[int] = set()
    scroll_to_end = False

    def checkbox(label: str, value: bool) -> tuple[bool, bool]:
        raw = int(label.removeprefix("##pin"))
        drawn.append(raw)
        imgui.checkbox(label, value)
        if scroll_to_end:
            imgui.set_scroll_y(imgui.get_scroll_max_y())
        return raw in pin, not value

    monkeypatch.setattr(timeline_ui, "checkbox", checkbox)
    source = _Source(_info(1001))
    for _ in range(2):
        drawn.clear()
        _frame(source.panel)
    assert drawn[0] == 1
    assert len(drawn) < 50

    scroll_to_end = True
    for _ in range(3):
        drawn.clear()
        _frame(source.panel)
    # The first one too: Tab goes there from the last one.
    assert (drawn[0], drawn[-1]) == (1, 1000)
    assert len(drawn) < 50

    # The filter shows its matches, whatever was typed and scrolled to before.
    source.panel._filter = " Light 77 "
    for _ in range(3):
        drawn.clear()
        _frame(source.panel)
    assert drawn == [77, *range(770, 780)]
    pin.add(775)
    _frame(source.panel)
    assert source.panel._pinned == {775}

    # Another project's addresses are filtered anew.
    pin.clear()
    source.info = _info(100)
    for _ in range(3):
        drawn.clear()
        _frame(source.panel)
    assert drawn == [77]


@pytest.mark.usefixtures("context")
def test_the_list_does_not_jump_where_a_row_is_not_whole_pixels_high(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The frame padding at 125 % scaling: a checkbox is a fraction of a pixel higher then.
    imgui.get_style().frame_padding = imgui.ImVec2(10.0, 5.0)
    heights: list[float] = []
    scroll_y = 0.0
    real = timeline_ui.checkbox

    def checkbox(label: str, value: bool) -> tuple[bool, bool]:
        heights.append(imgui.get_scroll_max_y())
        imgui.set_scroll_y(scroll_y)
        return real(label, value)

    monkeypatch.setattr(timeline_ui, "checkbox", checkbox)
    source = _Source(_info(1001))
    for _ in range(3):
        _frame(source.panel)
    at_the_top = heights[-1]
    # Now the first row is far above the top of the screen, where imgui rounds the other way.
    scroll_y = at_the_top / 2
    for _ in range(3):
        _frame(source.panel)
    assert heights[-1] == at_the_top


def test_the_group_addresses_are_prepared_once_until_the_project_changes() -> None:
    def address(raw: int, dpt: str | None) -> Any:
        return SimpleNamespace(
            raw=raw,
            address=str(GroupAddress(raw)),
            name=f"Light {raw}",
            datapoint_type=dpt,
        )

    project = SimpleNamespace(
        is_open=True, group_addresses=[address(1, "DPST-1-1"), address(2, None)]
    )
    plugin = TimelinePlugin(cast(Any, SimpleNamespace(project=project)), list, int)
    info = plugin._ga_info()
    assert info == [(1, "0/0/1  Light 1", "DPST-1-1")]
    assert plugin._ga_info() is info
    project.group_addresses = [address(3, "DPST-9-1")]
    project.group_addresses[0].name = "Light\nhall"
    assert plugin._ga_info() == [(3, "0/0/3  Light hall", "DPST-9-1")]


def test_the_log_state_differs_after_every_change_of_the_log() -> None:
    service = MonitorService(connection=cast(Any, object()))

    def receive(value: int) -> None:
        telegram = Telegram(
            destination_address=GroupAddress("1/2/3"),
            payload=GroupValueWrite(DPTArray((value,))),
        )
        data = CEMILData.init_from_telegram(
            telegram, src_addr=IndividualAddress("1.1.1")
        )
        frame = CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data)
        service.on_raw_cemi(frame.to_knx())

    states = [service.group_log_state()]
    assert service.group_log_state() == states[0]
    for value in range(12):
        receive(value)
        states.append(service.group_log_state())
    service.set_max_records(MonitorKind.GROUP, 10)
    states.append(service.group_log_state())
    # At its limit the log keeps its length while records come and go.
    for value in range(5):
        receive(value)
        states.append(service.group_log_state())
    service.clear_log(MonitorKind.GROUP)
    states.append(service.group_log_state())
    assert len(set(states)) == len(states)
    assert service.telegrams() == []
