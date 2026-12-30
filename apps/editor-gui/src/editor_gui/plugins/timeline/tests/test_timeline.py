"""The Timeline reads each telegram once and prepares its list of group addresses again only when
they changed, draws only the rows of the list that show, and its time window moves on by itself."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from xknx.dpt import DPTArray, DPTBinary
from xknx.telegram import GroupAddress
from xknx.telegram.apci import GroupValueWrite

from editor_gui.plugins.timeline import scales
from editor_gui.plugins.timeline import ui as timeline_ui
from editor_gui.plugins.timeline.plugin import TimelinePlugin
from editor_gui.plugins.timeline.ui import GaInfo, TimelinePanel
from xknxeditor.app.dpt import transcoder_for
from xknxeditor.app.plugins.monitor.records import (
    TICKS_PER_SECOND,
    LogPart,
    MonitorRecord,
    RecordKind,
    TelegramLog,
)
from xknxeditor.app.plugins.monitor.tests.service_support import _raw
from xknxeditor.app.plugins.project.service_mixins.linked_objects import ValueType
from xknxeditor.app.regional import RegionalFormat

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


def _telegram(raw: int, value: int, ago: float = 0.0) -> MonitorRecord:
    return MonitorRecord(
        kind=RecordKind.TELEGRAM,
        ticks=int((_NOW - ago) * TICKS_PER_SECOND),
        raw=_raw(str(GroupAddress(raw)), GroupValueWrite(DPTArray((value,)))),
    )


class _Source:
    """The log and the group addresses a panel shows, and how many entries it read."""

    def __init__(self, info: list[GaInfo], *telegrams: MonitorRecord) -> None:
        self.info = info
        self.log = TelegramLog()
        self.log.replace(telegrams)
        self.reads = 0
        self.panel = TimelinePanel(
            self._read, lambda: True, lambda: self.info, lambda: True
        )

    def _read(self, last: MonitorRecord | None) -> LogPart:
        part = self.log.read_on(last)
        self.reads += len(part.records)
        return part

    def values(self) -> dict[int, list[float]]:
        """One frame, and the values the chart then shows of each pinned group address."""
        _frame(self.panel)
        return {
            raw: [value for piece in pieces for _time, value in piece.points]
            for raw, pieces in self.panel._chart().pieces.items()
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
def test_each_telegram_is_read_once() -> None:
    source = _Source(_info(5), _telegram(1, 0), _telegram(2, 1), _telegram(1, 1))
    source.panel._pinned = {1}
    for _ in range(3):
        assert source.values() == {1: [0.0, 1.0]}
    assert source.reads == 3

    source.log.append(_telegram(1, 0))
    assert source.values() == {1: [0.0, 1.0, 0.0]}
    assert source.reads == 4


@pytest.mark.usefixtures("context")
def test_pinning_another_address_and_another_datapoint_type_show_at_once() -> None:
    source = _Source(_info(5), _telegram(1, 0), _telegram(2, 1))
    source.panel._pinned = {1}
    assert source.values() == {1: [0.0]}
    source.panel._pinned.add(2)
    assert source.values() == {1: [0.0], 2: [1.0]}
    source.panel._pinned.discard(1)
    assert source.values() == {2: [1.0]}
    # Another project, or an edit: the address has a type its telegrams do not fit, then none.
    source.info = _info(5, "DPST-9-1")
    assert source.values() == {}
    source.info = []
    assert source.values() == {}
    source.info = _info(5)
    assert source.values() == {2: [1.0]}


@pytest.mark.usefixtures("context")
def test_the_time_window_moves_on_without_new_telegrams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [_NOW]
    monkeypatch.setattr(timeline_ui, "time", SimpleNamespace(time=lambda: now[0]))
    source = _Source(
        _info(5),
        _telegram(1, 1, ago=100),
        _telegram(1, 0, ago=50),
        _telegram(1, 1, ago=10),
    )
    source.panel._pinned = {1}
    source.panel._window_s = 60.0
    # Each time with the value from before the window, which still holds when it begins.
    assert source.values() == {1: [1.0, 0.0, 1.0]}
    now[0] += 20
    assert source.values() == {1: [0.0, 1.0]}
    now[0] += 60
    assert source.values() == {1: [1.0]}
    # The older points are not lost: a longer window shows them again.
    source.panel._window_s = 300.0
    assert source.values() == {1: [1.0, 0.0, 1.0]}
    source.panel._window_s = 0.0
    assert source.values() == {1: [1.0, 0.0, 1.0]}
    assert source.reads == 3


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize(
    ("telegrams", "window", "told"),
    [
        ([], 0.0, "TIMELINE_NO_DATA"),
        ([_telegram(2, 1)], 60.0, "TIMELINE_NO_DATA"),
        ([_telegram(1, 1, ago=90)], 60.0, "TIMELINE_NOT_IN_WINDOW"),
        ([_telegram(1, 1, ago=90)], 0.0, None),
    ],
)
def test_it_tells_no_values_at_all_from_none_in_the_window(
    monkeypatch: pytest.MonkeyPatch,
    telegrams: list[MonitorRecord],
    window: float,
    told: str | None,
) -> None:
    monkeypatch.setattr(timeline_ui, "time", SimpleNamespace(time=lambda: _NOW))
    texts: list[str] = []
    real = imgui.text_disabled

    def text_disabled(text: str) -> None:
        texts.append(text)
        real(text)

    monkeypatch.setattr(timeline_ui.imgui, "text_disabled", text_disabled)
    source = _Source(_info(5), *telegrams)
    source.panel._is_recording = lambda: False
    source.panel._pinned = {1}
    source.panel._window_s = window
    _frame(source.panel)
    assert texts == ([getattr(timeline_ui.S, told)] if told else [])


class _DrawList:
    """Notes what is drawn into the real draw list."""

    def __init__(self, real: imgui.ImDrawList) -> None:
        self._real = real
        self.bars: list[tuple[float, float, float, float]] = []
        self.texts: list[tuple[float, float, str]] = []
        self.frames: list[tuple[float, float, float, float]] = []

    def add_rect_filled(self, a: imgui.ImVec2, b: imgui.ImVec2, color: int) -> None:
        self.bars.append((a.x, a.y, b.x, b.y))
        self._real.add_rect_filled(a, b, color)

    def add_rect(self, a: imgui.ImVec2, b: imgui.ImVec2, color: int) -> None:
        self.frames.append((a.x, a.y, b.x, b.y))
        self._real.add_rect(a, b, color)

    def add_text(self, at: imgui.ImVec2, color: int, text: str) -> None:
        self.texts.append((at.x, at.y, text))
        self._real.add_text(at, color, text)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


def _drawn(monkeypatch: pytest.MonkeyPatch, source: _Source) -> _DrawList:
    lists: list[_DrawList] = []
    real = imgui.get_window_draw_list

    def window_draw_list() -> _DrawList:
        lists.append(_DrawList(real()))
        return lists[-1]

    monkeypatch.setattr(timeline_ui.imgui, "get_window_draw_list", window_draw_list)
    _frame(source.panel)
    return next(drawn for drawn in lists if drawn.bars)


@pytest.mark.usefixtures("context")
def test_a_value_is_drawn_level_until_the_next_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(timeline_ui, "time", SimpleNamespace(time=lambda: _NOW))
    source = _Source(
        _info(5),
        _telegram(1, 0, ago=100),
        _telegram(1, 50, ago=75),
        _telegram(1, 20, ago=25),
    )
    source.panel._pinned = {1}
    drawn = _drawn(monkeypatch, source)
    thick = 2 * timeline_ui.px(0.9) + 0.01
    # Every bar is level or upright, none a slope.
    assert all(x1 - x0 <= thick or y1 - y0 <= thick for x0, y0, x1, y1 in drawn.bars)
    levels = [bar for bar in drawn.bars if bar[2] - bar[0] > thick]
    left, right = levels[0][0], levels[-1][2]
    shares = [round((bar[2] - left) / (right - left), 2) for bar in levels]
    assert shares == [0.25, 0.75, 1.0]
    lowest, highest, middle = (bar[1] for bar in levels)
    assert highest < middle < lowest
    # The times stand below it.
    numbers = [text for x, _y, text in drawn.texts if x < left]
    assert numbers == ["50", "0"]
    times = [y for x, y, _text in drawn.texts if x >= left]
    assert times and all(y > lowest for y in times)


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


def _value(raw: int, dpt: str, value: float, ago: float) -> MonitorRecord:
    transcoder = transcoder_for(dpt)
    assert transcoder is not None
    return MonitorRecord(
        kind=RecordKind.TELEGRAM,
        ticks=int((_NOW - ago) * TICKS_PER_SECOND),
        raw=_raw(str(GroupAddress(raw)), GroupValueWrite(transcoder.to_knx(value))),
    )


def _within(
    bars: list[tuple[float, float, float, float]],
    frame: tuple[float, float, float, float],
) -> list[tuple[float, float, float, float]]:
    return [bar for bar in bars if frame[1] <= bar[1] and bar[3] <= frame[3]]


@pytest.mark.usefixtures("context")
def test_a_light_beside_a_brightness_reads_as_on_and_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(timeline_ui, "time", SimpleNamespace(time=lambda: _NOW))
    monkeypatch.setattr(scales, "regional_format", lambda: RegionalFormat(decimal=","))
    source = _Source(
        [(1, "Light", "DPST-1-1"), (2, "Brightness", "DPST-9-4")],
        MonitorRecord(
            RecordKind.TELEGRAM,
            ticks=int((_NOW - 100) * TICKS_PER_SECOND),
            raw=_raw(str(GroupAddress(1)), GroupValueWrite(DPTBinary(0))),
        ),
        _value(2, "DPST-9-4", 100, 100),
        MonitorRecord(
            RecordKind.TELEGRAM,
            ticks=int((_NOW - 50) * TICKS_PER_SECOND),
            raw=_raw(str(GroupAddress(1)), GroupValueWrite(DPTBinary(1))),
        ),
        _value(2, "DPST-9-4", 20480, 50),
    )
    source.panel._pinned = {1, 2}
    drawn = _drawn(monkeypatch, source)
    measured, strip = drawn.frames
    assert measured[3] < strip[1]
    assert strip[3] - strip[1] < (measured[3] - measured[1]) / 2
    # The light goes nearly from the bottom of its strip to the top: more than half of it.
    thick = 2 * timeline_ui.px(0.9) + 0.01
    [upright] = [
        bar
        for bar in _within(drawn.bars, strip)
        if bar[2] - bar[0] <= thick and bar[3] - bar[1] > 2 * 3.5 + 0.01
    ]
    assert upright[3] - upright[1] > (strip[3] - strip[1]) / 2
    left = measured[0]
    assert [text for x, _y, text in drawn.texts if x < left] == [
        "20480,00 lx",
        "100,00 lx",
        "0 … 1",
    ]


@pytest.mark.usefixtures("context")
def test_repeated_telegrams_have_a_mark_each(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(timeline_ui, "time", SimpleNamespace(time=lambda: _NOW))
    times = [100.0, 80.0, 60.0, 40.0, 40.0 - 1e-3, 20.0]
    source = _Source(_info(5), *(_telegram(1, 7, ago=ago) for ago in times))
    source.panel._pinned = {1}

    def marks() -> list[float]:
        drawn = _drawn(monkeypatch, source)
        [frame] = drawn.frames
        return [
            round((bar[0] + bar[2]) / 2 - frame[0]) / round(frame[2] - frame[0])
            for bar in drawn.bars
            if bar[3] - bar[1] > 2 * 3.5 - 0.01
        ]

    # Two within a pixel are one.
    assert marks() == pytest.approx([0, 0.2, 0.4, 0.6, 0.8], abs=0.01)
    # The one from before the window has none where the window begins.
    source.panel._window_s = 60.0
    monkeypatch.setattr(timeline_ui, "time", SimpleNamespace(time=lambda: _NOW + 10))
    assert marks() == pytest.approx([1 / 6, 0.5], abs=0.01)


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("width", [900, 560, 300])
def test_everything_fits_beside_each_other_in_any_width(
    monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    monkeypatch.setattr(timeline_ui, "time", SimpleNamespace(time=lambda: _NOW))
    dpts = ["DPST-14-76", "DPST-9-1", "DPST-5-1"]
    info = [(i + 1, f"Room {i + 1} with a name", dpts[i % 3]) for i in range(12)]
    source = _Source(
        info, *(_value(raw, dpt, 90 + raw % 4, 50) for raw, _label, dpt in info)
    )
    source.panel._pinned = {raw for raw, _label, _dpt in info}
    rights: list[float] = []
    names: list[str] = []
    real = imgui.text_colored

    def text_colored(color: imgui.ImVec4, label: str) -> None:
        real(color, label)
        edge = imgui.get_window_pos().x + imgui.get_window_width()
        rights.append(edge - imgui.get_item_rect_max().x)
        names.append(label)

    real_size = imgui.set_next_window_size
    monkeypatch.setattr(
        timeline_ui.imgui,
        "set_next_window_size",
        lambda _size: real_size(imgui.ImVec2(width, 600)),
    )
    _frame(source.panel)
    source.panel._filter = "nothing"  # only the legend
    monkeypatch.setattr(timeline_ui.imgui, "text_colored", text_colored)
    drawn = _drawn(monkeypatch, source)
    assert names == [label for _raw, label, _dpt in info]
    assert min(rights) >= 0
    # A scale for each unit, one above the other.
    assert len(drawn.frames) == 3
    assert all(
        above[3] < below[1]
        for above, below in zip(drawn.frames, drawn.frames[1:], strict=False)
    )


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize(("width", "inside"), [(900, False), (220, True)])
def test_long_numbers_stand_in_the_chart_where_it_is_narrow(
    monkeypatch: pytest.MonkeyPatch, width: int, inside: bool
) -> None:
    monkeypatch.setattr(timeline_ui, "time", SimpleNamespace(time=lambda: _NOW))
    monkeypatch.setattr(scales, "regional_format", lambda: RegionalFormat(decimal=","))
    source = _Source(
        [(1, "Water", "DPST-14-76")],
        _value(1, "DPST-14-76", 1234567, 100),
        _value(1, "DPST-14-76", 1234640, 50),
    )
    source.panel._pinned = {1}
    real_size = imgui.set_next_window_size
    monkeypatch.setattr(
        timeline_ui.imgui,
        "set_next_window_size",
        lambda _size: real_size(imgui.ImVec2(width, 600)),
    )
    drawn = _drawn(monkeypatch, source)
    [(left, _top, right, _bottom)] = drawn.frames
    numbers = {text: x for x, _y, text in drawn.texts if text.endswith("m³")}
    assert [*numbers] == ["1234640,000 m³", "1234567,000 m³"]
    assert all((left < x < right) == inside for x in numbers.values())


def _colors_of_rows(
    monkeypatch: pytest.MonkeyPatch, panel: TimelinePanel
) -> dict[str, tuple[float, ...] | None]:
    """One frame, and the color of each text of the list and the legend (None for the normal
    text color)."""
    seen: dict[str, list[tuple[float, ...] | None]] = {}
    real_text, real_colored = imgui.text, imgui.text_colored

    def text(label: str) -> None:
        seen.setdefault(label, []).append(None)
        real_text(label)

    def text_colored(color: imgui.ImVec4, label: str) -> None:
        seen.setdefault(label, []).append((color.x, color.y, color.z))
        real_colored(color, label)

    with monkeypatch.context() as patch:
        patch.setattr(timeline_ui.imgui, "text", text)
        patch.setattr(timeline_ui.imgui, "text_colored", text_colored)
        _frame(panel)
    # The list and the legend agree.
    assert all(len(set(colors)) == 1 for colors in seen.values())
    return {label: colors[0] for label, colors in seen.items()}


@pytest.mark.usefixtures("context")
def test_ticked_addresses_have_colors_of_their_own_wherever_they_are(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Six per room, the temperature last: these had one color for all rooms.
    rooms = [6, 12, 18, 24]
    source = _Source(_info(31), *(_telegram(raw, raw) for raw in rooms))
    for raw in rooms:
        source.panel._pinned.add(raw)
        _frame(source.panel)
    _frame(source.panel)
    source.panel._filter = "light"
    colors = _colors_of_rows(monkeypatch, source.panel)
    ticked = {raw: colors[f"{GroupAddress(raw)}  Light {raw}"] for raw in rooms}
    assert None not in ticked.values()
    assert len(set(ticked.values())) == 4
    assert colors[f"{GroupAddress(1)}  Light 1"] is None

    # An address added before them, and one unticked, change no other color.
    source.info = [(500, "New light", "DPST-5-10"), *_info(31)]
    source.panel._pinned.discard(6)
    colors = _colors_of_rows(monkeypatch, source.panel)
    assert colors["New light"] is None
    for raw in rooms[1:]:
        assert colors[f"{GroupAddress(raw)}  Light {raw}"] == ticked[raw]
    # The next one gets the color that is free now.
    source.panel._pinned.add(500)
    assert _colors_of_rows(monkeypatch, source.panel)["New light"] == ticked[6]


def test_the_group_addresses_are_prepared_once_until_the_project_changes() -> None:
    def address(raw: int, dpt: str | None) -> Any:
        return SimpleNamespace(
            id=raw + 100,
            raw=raw,
            address=str(GroupAddress(raw)),
            name=f"Light {raw}",
            datapoint_type=dpt,
        )

    types = {101: ValueType("DPST-1-1")}
    project = SimpleNamespace(
        is_open=True,
        group_addresses=[address(1, "DPST-1-1"), address(2, None)],
        value_types=lambda: types,
    )
    plugin = TimelinePlugin(
        cast(Any, SimpleNamespace(project=project)), TelegramLog().read_on, bool
    )
    info = plugin._ga_info()
    assert info == [(1, "0/0/1  Light 1", "DPST-1-1")]
    assert plugin._ga_info() is info
    types = dict(types)  # an edit that changes nothing of it
    assert plugin._ga_info() is info
    # The group objects linked with the other one have a type.
    types = {**types, 102: ValueType("DPST-9-1", from_objects=True)}
    assert plugin._ga_info() == [
        (1, "0/0/1  Light 1", "DPST-1-1"),
        (2, "0/0/2  Light 2  9.001 (from group objects)", "DPST-9-1"),
    ]
    types = {103: ValueType("DPST-9-1")}
    project.group_addresses = [address(3, "DPST-9-1")]
    project.group_addresses[0].name = "Light\nhall"
    assert plugin._ga_info() == [(3, "0/0/3  Light hall", "DPST-9-1")]
