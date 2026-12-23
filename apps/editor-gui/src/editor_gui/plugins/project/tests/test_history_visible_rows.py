"""The History panel draws only the steps in view; the others keep their room, and the keyboard
and an open context menu still reach the steps they need."""

from __future__ import annotations

import datetime
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import history as history_ui
from editor_gui.plugins.project.ui.history import HistoryEntry, HistoryPanel

_WIDTH = 500
_HEIGHT = 400
# As high as every step of _steps(_FEW) together.
_ALL = 6000
_FEW = 120


@pytest.fixture(autouse=True)
def _context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
    # Every input reaches the next frame.
    io.config_input_trickle_event_queue = False
    yield
    imgui.destroy_context(ctx)


def _steps(count: int, *, tall: bool = True) -> list[HistoryEntry]:
    """Newest first. With ``tall``, every seventh has a text of several lines; the oldest one
    was made on another day, so its time is the widest."""
    now = datetime.datetime.now(datetime.UTC)
    return [
        HistoryEntry(
            id,
            f"Step {id}" + ("\nsecond line\nthird line" if tall and not id % 7 else ""),
            reverted=id > count - 2,
            timestamp=now - datetime.timedelta(days=400) if id == 1 else now,
        )
        for id in range(count, 0, -1)
    ]


@dataclass
class _Row:
    """Where a step was drawn, in the table's scrolled content."""

    top: float
    text_x: float
    text_y: float
    background: int


class _List:
    """The panel in a window ``height`` high, and what its last frame drew."""

    def __init__(
        self,
        entries: list[HistoryEntry],
        monkeypatch: pytest.MonkeyPatch,
        height: int = _HEIGHT,
    ) -> None:
        self.entries = entries
        self.cursor = entries[0].id
        self.jumps: list[int] = []
        self.panel = HistoryPanel(lambda: self.entries, lambda: self.cursor, self._jump)
        self.drawn: dict[int, _Row] = {}
        # The imgui id of every step drawn so far.
        self.ids: dict[int, int] = {}
        self.menu: list[str] = []
        self.arrows = 0
        self._height = height
        self._name = f"History {height} {len(entries)}"
        imgui.get_io().display_size = imgui.ImVec2(_WIDTH, height)
        self._monkeypatch = monkeypatch
        self._record()
        self.frames(3)

    def _jump(self, entry_id: int) -> None:
        self.jumps.append(entry_id)
        self.cursor = entry_id

    def _record(self) -> None:
        row_selectable, text = history_ui.row_selectable, imgui.text
        arrow, menu_item = history_ui.header_arrow, imgui.menu_item
        current: list[int] = []

        def record_row(label: str, *args: Any) -> tuple[bool, bool]:
            current[:] = [int(label.rsplit("_", 1)[1])]
            top = imgui.get_cursor_pos_y()
            counter = internal.get_current_table().row_bg_color_counter
            self.drawn[current[0]] = _Row(top, 0.0, 0.0, counter % 2)
            result = row_selectable(label, *args)
            self.ids[imgui.get_item_id()] = current[0]
            return result

        def record_text(value: str) -> None:
            row = self.drawn[current[0]]
            row.text_x, row.text_y = imgui.get_cursor_pos_x(), imgui.get_cursor_pos_y()
            text(value)

        def record_arrow(*args: Any) -> None:
            self.arrows += 1
            arrow(*args)

        def record_menu_item(label: str, *args: Any) -> tuple[bool, bool]:
            self.menu.append(label)
            return menu_item(label, *args)

        self._monkeypatch.setattr(history_ui, "row_selectable", record_row)
        self._monkeypatch.setattr(history_ui, "header_arrow", record_arrow)
        self._monkeypatch.setattr(imgui, "text", record_text)
        self._monkeypatch.setattr(imgui, "menu_item", record_menu_item)

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.drawn.clear()
            self.menu.clear()
            self.arrows = 0
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(_WIDTH, self._height))
            imgui.begin(self._name)
            self.panel.render()
            imgui.end()
            imgui.end_frame()

    @property
    def table(self) -> Any:
        """The window the rows scroll in."""
        return next(
            window
            for window in imgui.get_current_context().windows
            if window.name.startswith(f"{self._name}/##history")
        )

    def scroll(self, y: float) -> None:
        internal.set_scroll_y(self.table, min(y, self.table.scroll_max.y))
        self.frames(3)

    def in_view(self, entry_id: int) -> bool:
        """Whether the step's first line is in the visible part."""
        row, scroll = self.drawn.get(entry_id), self.table.scroll.y
        return (
            row is not None
            and scroll - 1 <= row.text_y <= scroll + self.table.inner_rect.get_height()
        )

    def key(self, key: imgui.Key, *held: imgui.Key) -> None:
        io = imgui.get_io()
        for modifier in held:
            io.add_key_event(modifier, True)
        io.add_key_event(key, True)
        self.frames()
        io.add_key_event(key, False)
        self.frames()
        for modifier in held:
            io.add_key_event(modifier, False)
        self.frames(3)

    def click(self, entry_id: int, button: int = 0) -> None:
        row, table = self.drawn[entry_id], self.table
        io = imgui.get_io()
        io.add_mouse_pos_event(
            table.pos.x + row.text_x + 2, table.pos.y + row.text_y - table.scroll.y + 2
        )
        self.frames()
        io.add_mouse_button_event(button, True)
        self.frames()
        io.add_mouse_button_event(button, False)
        self.frames(2)

    @property
    def focused(self) -> int | None:
        """The step the keyboard is on, drawn or not."""
        return self.ids.get(imgui.get_current_context().nav_id)


@pytest.mark.parametrize("tall", [False, True])
def test_as_many_steps_are_drawn_with_a_long_history(
    monkeypatch: pytest.MonkeyPatch, tall: bool
) -> None:
    counts = [
        len(_List(_steps(count, tall=tall), monkeypatch).drawn) for count in (200, 5000)
    ]
    assert counts[0] == counts[1]
    assert 5 < counts[0] < 40


def test_every_step_is_where_it_is_with_all_of_them_drawn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entries = _steps(_FEW)
    whole = _List(entries, monkeypatch, _ALL)
    expected, size = dict(whole.drawn), whole.table.content_size.y
    assert list(expected) == [e.id for e in entries]
    assert whole.table.scroll_max.y == 0

    part = _List(entries, monkeypatch)
    assert part.table.content_size.y == pytest.approx(size, abs=1)
    seen: set[int] = set()
    y = 0.0
    while True:
        part.scroll(y)
        for entry_id, row in part.drawn.items():
            there = expected[entry_id]
            assert row.top == pytest.approx(there.top, abs=1)
            assert row.text_y == pytest.approx(there.text_y, abs=1)
            # The column of the times is as wide as the widest, also when that one is not drawn.
            assert row.text_x == there.text_x
            assert row.background == there.background
        # No step in view is left out.
        low, high = (
            part.table.scroll.y,
            part.table.scroll.y + part.table.inner_rect.get_height(),
        )
        ends = [row.top for row in list(expected.values())[1:]] + [size]
        for (entry_id, row), end in zip(expected.items(), ends, strict=True):
            if row.top < high and end > low:
                assert entry_id in part.drawn
        seen |= part.drawn.keys()
        if y >= part.table.scroll_max.y:
            break
        y += 150
    assert seen == expected.keys()


def test_the_arrow_keys_reach_every_step(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = _steps(60)
    steps = _List(entries, monkeypatch)
    steps.click(60)
    reached = [60]
    for _ in entries[1:]:
        steps.key(imgui.Key.down_arrow)
        reached.append(steps.focused or 0)
        assert steps.in_view(reached[-1])
    assert reached == [e.id for e in entries]
    for entry in reversed(entries[:-1]):
        steps.key(imgui.Key.up_arrow)
        assert steps.focused == entry.id


def test_home_end_and_the_page_keys_go_through_the_whole_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = _List(_steps(500), monkeypatch)
    steps.click(500)
    steps.key(imgui.Key.end)
    assert steps.focused == 1
    steps.key(imgui.Key.home)
    assert steps.focused == 500
    steps.key(imgui.Key.page_down)
    steps.key(imgui.Key.page_down)
    page = steps.focused
    assert page is not None and 440 < page < 490
    assert steps.in_view(page)
    steps.key(imgui.Key.page_up)
    steps.key(imgui.Key.page_up)
    assert steps.focused == 500


def test_tab_goes_round_the_list(monkeypatch: pytest.MonkeyPatch) -> None:
    steps = _List(_steps(200), monkeypatch)
    steps.click(200)
    steps.key(imgui.Key.down_arrow)
    steps.key(imgui.Key.tab)
    assert steps.focused == 198
    for expected in (199, 200, 1):
        steps.key(imgui.Key.tab, imgui.Key.mod_shift)
        assert steps.focused == expected
    steps.key(imgui.Key.tab)
    assert steps.focused == 200


def test_a_step_scrolled_out_of_view_stays_selected_and_focused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = _List(_steps(500), monkeypatch)
    steps.click(495)
    steps.scroll(5000)
    assert steps.panel.selected == 495
    assert not steps.in_view(495)
    # The keyboard still acts on it, and goes on from it.
    assert steps.focused == 495
    steps.key(imgui.Key.down_arrow)
    assert steps.focused == 494
    assert steps.in_view(494)
    steps.scroll(5000)
    assert not steps.in_view(494)
    steps.key(imgui.Key.space)
    assert steps.panel.selected == 494


def test_a_step_out_of_view_is_drawn_only_while_it_is_in_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = _List(_steps(500), monkeypatch)
    steps.click(495)
    steps.scroll(5000)
    assert min(steps.drawn) < 300 and 495 in steps.drawn
    assert len(steps.drawn) < 40
    # Another click moves the focus.
    steps.click(next(i for i in steps.drawn if steps.in_view(i)))
    assert 495 not in steps.drawn


def test_a_context_menu_stays_open_when_its_step_is_scrolled_away(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = _List(_steps(500), monkeypatch)
    steps.click(495, button=1)
    assert steps.menu == [S.HISTORY_REVERT]
    assert steps.panel.selected == 495
    steps.scroll(5000)
    assert not steps.in_view(495)
    assert steps.menu == [S.HISTORY_REVERT]
    steps.key(imgui.Key.escape)
    assert steps.menu == []


def test_the_context_menu_restores_a_step_far_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = _List(_steps(500), monkeypatch)
    steps.scroll(5000)
    target = next(i for i in steps.drawn if steps.in_view(i))
    steps.click(target, button=1)
    # The first entry of the menu, chosen with the keyboard.
    steps.key(imgui.Key.down_arrow)
    steps.key(imgui.Key.enter)
    assert steps.jumps == [target]


def test_the_list_stays_where_it_is_after_a_jump_undo_and_redo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = _List(_steps(500), monkeypatch)
    assert steps.arrows == 1
    steps.scroll(5000)
    y = steps.table.scroll.y
    target = next(i for i in steps.drawn if steps.in_view(i))
    steps.panel.restore(target)
    for cursor in (target, target - 1, target):
        steps.cursor = cursor
        # As the service does it: a new list after each change.
        steps.entries = [
            HistoryEntry(e.id, e.display_text, e.id > cursor, e.timestamp)
            for e in steps.entries
        ]
        steps.frames(3)
        assert steps.table.scroll.y == y
        assert steps.arrows == 1


def test_a_shorter_history_and_a_larger_font_are_laid_out_anew(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = _List(_steps(500), monkeypatch)
    steps.scroll(1e6)
    assert steps.in_view(1)
    steps.entries = _steps(30)
    steps.frames(3)
    assert steps.in_view(1)
    height = steps.table.content_size.y
    imgui.get_style().font_scale_main = 2.0
    steps.frames(3)
    assert steps.table.content_size.y > 1.5 * height
    steps.scroll(1e6)
    assert steps.in_view(1)
