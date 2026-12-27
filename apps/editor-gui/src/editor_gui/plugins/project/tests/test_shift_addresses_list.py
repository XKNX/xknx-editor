"""The list of group addresses in Shift Addresses: only the rows in view are drawn, and every
address still counts, keeps its check mark and is within reach of the mouse and the keyboard."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import tools
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga

_LONG = "Living room ceiling light, second group from the window, dimmed value " * 3
_STYLE = GroupAddressStyle.THREE_LEVEL


@pytest.fixture(autouse=True)
def _context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(800, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
    # Every input reaches the next frame.
    io.config_input_trickle_event_queue = False
    yield
    imgui.destroy_context(ctx)


def _addresses(count: int, first: int = 1) -> list[Any]:
    return [
        SimpleNamespace(
            id=1000 + n,
            raw=first + n,
            address=format_ga(first + n, _STYLE),
            name=_LONG if n % 9 == 4 else f"Light {n}",
        )
        for n in range(count)
    ]


class _Window:
    """The tab with real mouse and keyboard input. ``drawn`` are the rows of the last frame, by
    the address's place in the list, each with its place in the scrolled content; ``texts`` what
    was written after each check mark."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, addresses: list[Any]) -> None:
        def unused(*_args: Any) -> Any:
            raise AssertionError("not called")

        self.addresses = addresses
        self.drawn: dict[int, float] = {}
        self.texts: dict[int, list[str]] = {}
        self.notes: list[str] = []
        self.warnings: list[str] = []
        self.shifted: list[tuple[list[int], int]] = []
        self.enabled = False
        self.pressed = ""
        self._places: dict[int, imgui.ImVec2] = {}
        self.panel: Any = tools.ToolsPanel(
            get_devices=list,
            get_device_info=unused,
            is_open=lambda: True,
            on_extended_copy=unused,
            on_shift_addresses=unused,
            on_navigate=unused,
            on_replace_device=unused,
            get_space_path=unused,
            get_device_gas=unused,
            get_group_addresses=lambda: self.addresses,
            get_group_address_style=lambda: _STYLE,
            on_shift_group_addresses=self._shift,
            on_diff_projects=unused,
        )
        self._record(monkeypatch)
        self.frames(3)

    def _shift(self, ids: list[int], offset: int) -> tuple[int, list[str]]:
        self.shifted.append((ids, offset))
        return len(ids), []

    def _record(self, monkeypatch: pytest.MonkeyPatch) -> None:
        checkbox, text, colored = tools.checkbox, imgui.text, imgui.text_colored
        button, disabled = imgui.button, imgui.text_disabled
        row: list[int] = []

        def record_checkbox(label: str, value: bool, **kwargs: Any) -> Any:
            row[:] = [int(label.removeprefix("##shga")) - 1000]
            self.drawn[row[0]] = imgui.get_cursor_pos_y()
            self.texts[row[0]] = []
            result = checkbox(label, value, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self._places[row[0]] = imgui.ImVec2(low.x + 5, (low.y + high.y) / 2)
            return result

        def record_text(value: str) -> None:
            self.texts[row[0]].append(value)
            text(value)

        def record_colored(color: Any, value: str) -> None:
            if value.startswith("  ->"):
                self.texts[row[0]].append(value)
            else:
                self.warnings.append(value)
            colored(color, value)

        def record_button(label: str, *args: Any) -> bool:
            if label == S.TOOLS_SHIFT_GA_RUN:
                # What is disabled is drawn paler.
                self.enabled = imgui.get_style().alpha == 1.0
            return button(label, *args) or label == self.pressed

        def record_disabled(value: str) -> None:
            self.notes.append(value)
            disabled(value)

        monkeypatch.setattr(tools, "checkbox", record_checkbox)
        monkeypatch.setattr(imgui, "text", record_text)
        monkeypatch.setattr(imgui, "text_colored", record_colored)
        monkeypatch.setattr(imgui, "button", record_button)
        monkeypatch.setattr(imgui, "text_disabled", record_disabled)

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.drawn.clear()
            self.texts.clear()
            self.notes.clear()
            self.warnings.clear()
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(500, 700))
            imgui.begin("Tools")
            self.panel._render_shift_ga_tab()
            imgui.end()
            imgui.end_frame()

    def press(self, label: str) -> None:
        self.pressed = label
        self.frames()
        self.pressed = ""
        self.frames()

    @property
    def list(self) -> Any:
        return next(
            window
            for window in imgui.get_current_context().windows
            if "shift_ga_list" in window.name
        )

    @property
    def counts(self) -> tuple[str, str]:
        """The texts with the number of selected ones and of those that are shifted."""
        return self.notes[-2], self.notes[-1]

    def scroll(self, y: float) -> None:
        internal.set_scroll_y(self.list, min(y, self.list.scroll_max.y))
        self.frames(3)

    def click(self, index: int) -> None:
        io, place = imgui.get_io(), self._places[index]
        io.add_mouse_pos_event(place.x, place.y)
        self.frames()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()

    def key(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frames()
        self.frames()

    @property
    def selected(self) -> set[int]:
        return {ident - 1000 for ident in self.panel._selected_gas}


def _counts(selected: int, total: int, valid: int) -> tuple[str, str]:
    return (
        S.TOOLS_SELECTED_COUNT.format(sel=selected, total=total),
        S.TOOLS_SHIFT_COUNT(valid).format(count=valid),
    )


def _hidden(count: int) -> str:
    return S.TOOLS_SHIFT_HIDDEN(count).format(count=count)


def test_as_many_rows_are_drawn_with_many_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    drawn: list[int] = []
    for count in (200, 5000):
        with monkeypatch.context() as patch:
            window = _Window(patch, _addresses(count))
            window.scroll(1000)
            drawn.append(len(window.drawn))
    assert drawn[0] == drawn[1]
    assert 5 < drawn[0] < 40


def test_nothing_is_counted_again_without_a_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The counts look at every address; a frame does so only after a change."""
    window = _Window(monkeypatch, _addresses(5000))
    window.press(f"{S.TOOLS_SELECT_ALL}##ga_all")
    calls: list[int] = []
    shifted = tools.shifted_ga

    def count(raw: int, offset: int, style: GroupAddressStyle) -> str | None:
        calls.append(raw)
        return shifted(raw, offset, style)

    monkeypatch.setattr(tools, "shifted_ga", count)
    window.frames()
    assert len(calls) == len(window.drawn) < 40


@pytest.mark.parametrize("scale", [1.0, 1.1, 1.25])
def test_every_row_is_where_it_is_with_all_of_them_drawn(
    monkeypatch: pytest.MonkeyPatch, scale: float
) -> None:
    imgui.get_style().font_scale_main = scale
    addresses = _addresses(150)
    # The rows of a plain list without the clipper.
    plain: list[float] = []
    imgui.new_frame()
    imgui.begin("Plain")
    imgui.begin_child("rows")
    for ga in addresses:
        plain.append(imgui.get_cursor_pos_y())
        tools.checkbox(f"##{ga.id}", False)
        imgui.same_line()
        imgui.text(f"{ga.address}  {ga.name}")
    imgui.end_child()
    imgui.end()
    imgui.end_frame()

    window = _Window(monkeypatch, addresses)
    size = window.list.content_size.y
    seen: set[int] = set()
    y = 0.0
    while True:
        window.scroll(y)
        assert window.list.content_size.y == size
        high = y + window.list.inner_rect.get_height()
        offset = window.list.window_padding.y
        for index, top in window.drawn.items():
            assert top - offset == plain[index] - plain[0]
        assert {
            index
            for index, top in enumerate(plain)
            if y <= top - plain[0] + offset <= high - 5
        } <= window.drawn.keys()
        seen |= window.drawn.keys()
        if y >= window.list.scroll_max.y:
            break
        y = min(y + 100, window.list.scroll_max.y)
    assert seen == set(range(150))


def test_a_checked_address_out_of_view_is_kept_counted_and_shifted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, _addresses(500))
    # Past the others: next to them, one would get an address that is in use.
    window.panel._shift_offset = 1000
    window.frames()
    assert not window.enabled
    window.click(2)
    window.scroll(1e9)
    window.click(497)
    window.frames()
    assert 2 not in window.drawn
    assert window.selected == {2, 497}
    assert window.counts == _counts(2, 500, 2)
    assert window.enabled
    window.scroll(0.0)
    assert window.texts[2] == ["0/0/3  Light 2", "  ->  0/3/235"]
    assert window.texts[3] == ["0/0/4  Light 3"]
    window.press(S.TOOLS_SHIFT_GA_RUN)
    assert window.shifted == [([1002, 1497], 1000)]
    # Shifted: none is checked any more, so a second click moves nothing.
    assert window.selected == set()
    assert not window.enabled


def test_all_and_none_take_what_the_filter_shows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, _addresses(500))
    window.panel._shift_offset = 1000
    window.press(f"{S.TOOLS_SELECT_ALL}##ga_all")
    assert window.selected == set(range(500))
    assert window.counts == _counts(500, 500, 500)
    window.panel._ga_filter = " LIGHT 49 "
    window.frames(2)
    found = {n for n in (49, *range(490, 500)) if n % 9 != 4}
    assert window.drawn.keys() == found
    # Every checked one is shifted, also those the filter hides.
    assert window.counts == _counts(500, 500, 500)
    assert window.warnings == [_hidden(500 - len(found))]
    window.press(f"{S.TOOLS_SELECT_NONE}##ga_none")
    assert window.selected == set(range(500)) - found
    # No row shown is checked, and the click still shifts all the others.
    left = 500 - len(found)
    assert window.counts == _counts(left, 500, left)
    assert window.warnings == [_hidden(left)]
    assert window.enabled
    window.press(S.TOOLS_SHIFT_GA_RUN)
    assert [len(ids) for ids, _offset in window.shifted] == [left]
    assert window.warnings == [] and not window.enabled


def test_the_offset_and_the_project_change_what_is_valid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, _addresses(300, first=65535 - 299))
    window.press(f"{S.TOOLS_SELECT_ALL}##ga_all")
    # One would leave the range: none is shifted then. The click tells which one.
    assert window.counts == _counts(300, 300, 0)
    assert window.warnings == [M.TOOLS_SHIFT_INVALID]
    assert window.enabled
    window.scroll(1e9)
    assert window.texts[299][1] == f"  ->  {M.TOOLS_SHIFT_INVALID}"
    window.panel._shift_offset = 10
    window.frames()
    assert window.counts == _counts(300, 300, 0)
    # The service returns another list after a change.
    window.addresses = window.addresses[:-100]
    window.frames(2)
    assert window.counts == _counts(200, 200, 200)
    assert window.warnings == []
    window.panel._shift_offset = 0
    window.frames()
    assert window.counts == _counts(200, 200, 0)
    assert not window.enabled


def test_an_address_in_use_is_told_until_it_is_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, _addresses(300))
    window.click(2)
    window.frames()
    assert window.counts == _counts(1, 300, 0)
    assert window.warnings == [M.TOPOLOGY_ADDRESS_IN_USE.format(address="0/0/4")]
    assert window.enabled
    # Another offset, and the project without the address that is in the way.
    window.panel._shift_offset = 500
    window.frames()
    assert window.counts == _counts(1, 300, 1)
    window.panel._shift_offset = 1
    window.addresses = [g for g in window.addresses if g.id != 1003]
    window.frames(2)
    assert window.counts == _counts(1, 299, 1)
    assert window.warnings == []


def test_the_keyboard_reaches_the_rows_out_of_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, _addresses(300))
    window.click(0)
    for _ in range(30):
        window.key(imgui.Key.down_arrow)
    window.key(imgui.Key.space)
    assert window.selected == {0, 30}
    # The row in focus keeps it while it is scrolled out of view.
    window.scroll(1e9)
    window.key(imgui.Key.down_arrow)
    window.key(imgui.Key.space)
    assert window.selected == {0, 30, 31}
    window.key(imgui.Key.end)
    window.key(imgui.Key.space)
    assert window.selected == {0, 30, 31, 299}
    # Tab goes from the last row to the first, which is out of view.
    window.key(imgui.Key.tab)
    window.key(imgui.Key.space)
    assert window.selected == {30, 31, 299}


def test_a_name_with_line_breaks_takes_one_row(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Window(monkeypatch, _addresses(50))
    height = window.list.content_size.y
    window.addresses = _addresses(50)
    window.addresses[0].name = "Light\nHall\nleft"
    window.frames(3)
    assert window.texts[0] == ["0/0/1  Light Hall left"]
    assert window.list.content_size.y == height
