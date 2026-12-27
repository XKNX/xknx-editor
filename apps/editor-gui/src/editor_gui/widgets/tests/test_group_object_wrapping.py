"""The names of the objects and of their group addresses in the Group Objects table are wrapped in
their columns: nothing is cut off, and the whole text is what a click or a menu is for."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, NamedTuple

import pytest
from imgui_bundle import hello_imgui, imgui
from imgui_bundle.imgui import internal

from editor_gui.strings import get_locale, set_locale
from editor_gui.widgets import bidi, text_layout
from editor_gui.widgets import group_objects_widgets as widgets
from editor_gui.widgets.object_jump import ObjectJump
from editor_gui.widgets.strings import S
from xknxeditor.app.device import DPT, ComObject, ComObjectFlags
from xknxeditor.app.languages import TRANSLATED

# The width of the Group Objects tab in the default layout on a screen of 1440 x 900.
_DEFAULT_LAYOUT = 681
_WIDE = 1900
_NAME = "PB1/2: Buttons 1/2 beside the door"
_FUNCTION = "Dimming on/off, status feedback"
_LONG = f"{_NAME}  ·  {_FUNCTION}"
_WORD = "Donaudampfschifffahrtsgesellschaftskapitaenskajuetenbeleuchtung"
_LAMP = "Dining room pendant light above the table"
_HEBREW = "תאורת חדר האוכל מעל השולחן הגדול ליד החלון הדרומי"


class _Text(NamedTuple):
    """A text as drawn: with its line feeds, its rectangle, and the edges of its column."""

    drawn: str
    left: float
    top: float
    right: float
    bottom: float
    column: tuple[float, float]

    @property
    def lines(self) -> list[str]:
        return self.drawn.split("\n")

    def on_line(self, number: int) -> tuple[float, float]:
        """A place on the line ``number``, where also a short one has text."""
        height = (self.bottom - self.top) / len(self.lines)
        return self.left + 4, self.top + (number + 0.5) * height


def _object(number: int, name: str, function: str = "", note: str = "") -> ComObject:
    return ComObject(
        id=f"O-{number}",
        name=name,
        function_text=function,
        dpt=DPT(1, 1, "Switch", "Switch"),
        flags=ComObjectFlags.default_input(),
        number=number,
        object_size="1 Bit",
        priority="Low",
        db_id=number,
        description=note,
    )


class _Table:
    """The table in a window ``width`` wide, used with a real mouse."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.width = _DEFAULT_LAYOUT
        self.objects = [_object(1, _NAME, _FUNCTION)]
        self.links: dict[int, list[widgets.GroupLink]] = {}
        self.values: dict[str, tuple[str, str, float]] = {}
        self.went_to: list[int] = []
        self.menus: set[int] = set()
        self.request: Any = None
        self.texts: list[_Text] = []
        self.buttons: dict[str, tuple[float, float, float, float]] = {}
        self.tips: list[str] = []
        self.items: list[str] = []
        self.tops: dict[int | None, float] = {}
        self.names_end = 0.0
        self.view = (0.0, 0.0)
        self.end = self.field_row = self.button_height = self.gap = 0.0
        self.scrolls_sideways = False
        self.table: Any = None
        jump = ObjectJump(lambda: self.request, self._done, clock=lambda: 0.0)
        mark = jump.mark_row

        def marked(db_id: int | None) -> None:
            self.tops[db_id] = imgui.get_cursor_screen_pos().y
            mark(db_id)

        monkeypatch.setattr(jump, "mark_row", marked)
        self.widget = widgets.GroupObjectsTable(
            set_flag=lambda *_: None,
            on_link=lambda *_: None,
            on_unlink=lambda *_: None,
            on_auto_create_gas=lambda *_: None,
            on_navigate_ga=self.went_to.append,
            on_set_description=lambda *_: None,
            ga_menu=lambda ga_id, _co: self.menus.add(ga_id),
            get_latest_value=lambda address, _token: self.values.get(address),
            jump=jump,
        )
        self._record(monkeypatch)

    def _done(self) -> None:
        self.request = None

    def _record(self, monkeypatch: pytest.MonkeyPatch) -> None:
        text, colored, tooltip = imgui.text, imgui.text_colored, imgui.set_tooltip
        item, button, end = imgui.menu_item, widgets._link_button, imgui.end_table  # pyright: ignore[reportPrivateUsage]

        def note(drawn: str) -> None:
            table = internal.get_current_table()
            if table is None:
                return
            cell = internal.table_get_cell_bg_rect(table, table.current_column)
            padding = imgui.get_style().cell_padding.x
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            edges = cell.min.x + padding, cell.max.x - padding
            self.texts.append(_Text(drawn, low.x, low.y, high.x, high.y, edges))

        def record_text(drawn: str) -> None:
            text(drawn)
            note(drawn)

        def record_colored(color: imgui.ImVec4, drawn: str) -> None:
            colored(color, drawn)
            note(drawn)

        def record_tooltip(tip: str) -> None:
            self.tips.append(tip)
            tooltip(tip)

        def record_item(label: str, *args: Any) -> Any:
            self.items.append(label)
            return item(label, *args)

        def record_button(str_id: str, sign: str) -> bool:
            pressed = button(str_id, sign)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.buttons[str_id] = (low.x, low.y, high.x, high.y)
            return pressed

        def record_end() -> None:
            self.table = internal.get_current_table()
            self.names_end = internal.table_get_cell_bg_rect(self.table, 1).max.x
            self.view = (
                self.table.inner_clip_rect.min.x,
                self.table.inner_clip_rect.max.x,
            )
            self.end = self.table.row_pos_y2
            # The sizes in the current font, which is not set between two frames.
            style = imgui.get_style()
            self.field_row = imgui.get_frame_height() + 2 * style.cell_padding.y
            self.button_height = widgets._link_button_size().y  # pyright: ignore[reportPrivateUsage]
            self.gap = widgets._link_gap()  # pyright: ignore[reportPrivateUsage]
            self.scrolls_sideways = self.table.inner_window.scroll_max.x > 0
            end()

        monkeypatch.setattr(imgui, "text", record_text)
        monkeypatch.setattr(imgui, "text_colored", record_colored)
        monkeypatch.setattr(imgui, "set_tooltip", record_tooltip)
        monkeypatch.setattr(imgui, "menu_item", record_item)
        monkeypatch.setattr(widgets, "_link_button", record_button)
        monkeypatch.setattr(imgui, "end_table", record_end)

    def link(self, com_object: int, *names: str) -> None:
        self.links[com_object] = [
            (
                100 * com_object + n,
                10 * com_object + n,
                f"1/{com_object}/{n}  {name}",
                not n,
            )
            for n, name in enumerate(names)
        ]

    def frames(self, count: int = 3) -> None:
        device: Any = SimpleNamespace(
            node_id=7,
            modules_known=False,
            com_objects=self.objects,
            get_visible_com_objects=lambda: self.objects,
            com_object_instance_refs=[],
        )
        for _ in range(count):
            self.texts, self.tips, self.items, self.tops = [], [], [], {}
            self.buttons.clear()
            self.menus.clear()
            io = imgui.get_io()
            io.delta_time = 1 / 60
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(self.width, 700))
            imgui.push_style_var(imgui.StyleVar_.window_padding, imgui.ImVec2(0, 0))
            imgui.begin("Objects", None, imgui.WindowFlags_.no_title_bar)
            imgui.pop_style_var()
            self.widget.render(
                device, self.objects, lambda db_id: self.links.get(db_id, []), list
            )
            imgui.end()
            imgui.end_frame()

    def text(self, start: str) -> _Text:
        found = [text for text in self.texts if text.drawn.startswith(start)]
        assert len(found) == 1, [text.drawn for text in self.texts]
        return found[0]

    def point(self, place: tuple[float, float]) -> None:
        imgui.get_io().add_mouse_pos_event(*place)
        self.frames()

    def click(self, place: tuple[float, float], button: int = 0) -> None:
        self.point(place)
        for down in (True, False):
            imgui.get_io().add_mouse_button_event(button, down)
            self.frames(1)

    def row_height(self) -> float:
        """The height of the only row."""
        return self.end - self.tops[1]


@pytest.fixture(params=[1.0, 2.0], ids=["100%", "200%"])
def scale(request: pytest.FixtureRequest) -> float:
    return float(request.param)


def _context(monkeypatch: pytest.MonkeyPatch, scale: float) -> Iterator[_Table]:
    monkeypatch.setattr(hello_imgui, "dpi_window_size_factor", lambda: scale)
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(4000, 1600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_input_trickle_event_queue = False
    io.config_mac_osx_behaviors = False
    io.set_ini_filename("")
    path = text_layout._ASSETS / "fonts/XKNXSans-Regular.ttf"  # pyright: ignore[reportPrivateUsage]
    io.fonts.add_font_from_file_ttf(str(path), 14.0)
    style = imgui.get_style()
    style.frame_padding = imgui.ImVec2(8.0, 4.0)
    style.item_spacing = imgui.ImVec2(8.0, 6.0)
    style.cell_padding = imgui.ImVec2(6.0, 4.0)
    style.scale_all_sizes(scale)
    style.font_scale_dpi = scale
    table = _Table(monkeypatch)
    table.width = round(_DEFAULT_LAYOUT * scale)
    yield table
    imgui.destroy_context(ctx)


@pytest.fixture
def scaled(monkeypatch: pytest.MonkeyPatch, scale: float) -> Iterator[_Table]:
    yield from _context(monkeypatch, scale)


@pytest.fixture
def table(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Table]:
    yield from _context(monkeypatch, 1.0)


def _whole(text: _Text) -> str:
    """The text without its line breaks (nor the spaces a line lost at its end)."""
    return "".join(text.drawn.split())


def _is_inside(table: _Table, text: _Text) -> bool:
    return (
        text.column[0] <= text.left
        and text.right <= text.column[1]
        and table.view[0] <= text.left
        and text.right <= table.view[1]
    )


def test_every_text_can_be_read_in_the_default_layout(scaled: _Table) -> None:
    # So many that the table has a scrollbar, which takes some of the width.
    scaled.objects = [_object(n, _NAME, f"{_FUNCTION} {n}") for n in range(1, 60)]
    for n in range(1, 60):
        scaled.link(n, f"{_LAMP}, switching {n}", _LAMP)
    scaled.frames()
    assert scaled.scrolls_sideways
    assert scaled.table.inner_window.scrollbar_y
    # Each text once, from all places the table can be scrolled to: only rows in view are drawn.
    window = scaled.table.inner_window
    drawn: dict[str, _Text] = {}
    for y in range(0, round(window.scroll_max.y) + 300, 300):
        internal.set_scroll_y(window, min(y, window.scroll_max.y))
        scaled.frames(2)
        drawn |= {_whole(t): t for t in scaled.texts}
    names = [t for text, t in drawn.items() if text.startswith("PB1/2")]
    addresses = [t for text, t in drawn.items() if text.startswith("1/")]
    assert (len(names), len(addresses)) == (59, 118)
    assert _whole(names[4]) == "".join(f"{_LONG} 5".split())
    assert _whole(addresses[8]) == "".join(f"1/5/0 {_LAMP}, switching 5".split())
    assert all(len(t.lines) > 1 for t in names + addresses)
    assert all(_is_inside(scaled, t) for t in names + addresses)


@pytest.mark.parametrize("language", ("en", *TRANSLATED))
def test_the_addresses_are_in_view_in_every_language(
    table: _Table, language: str
) -> None:
    table.objects = [_object(n, _NAME, _FUNCTION) for n in range(1, 60)]
    table.link(1, _LAMP)
    before = get_locale()
    set_locale(language)
    try:
        table.frames()
    finally:
        set_locale(before)
    assert _is_inside(table, table.text("1/1/0"))


def test_a_wide_table_keeps_short_texts_on_one_line(scaled: _Table) -> None:
    scaled.width = round(_WIDE * (scaled.width / _DEFAULT_LAYOUT))
    scaled.link(1, _LAMP)
    scaled.frames()
    assert scaled.text("PB1/2").drawn == _LONG
    assert scaled.text("1/1/0").drawn == f"1/1/0  {_LAMP}"


def test_a_row_of_short_texts_is_as_high_as_a_row_of_fields(scaled: _Table) -> None:
    scaled.objects = [_object(1, "Switch")]
    scaled.frames()
    padding = imgui.get_style().cell_padding.y
    assert scaled.row_height() + padding == pytest.approx(scaled.field_row, abs=1)
    # An address on one line is as high as its button.
    scaled.link(1, "Lamp")
    scaled.frames()
    step = scaled.buttons["add1"][1] - scaled.buttons["unlink100"][1]
    assert step == scaled.button_height + scaled.gap


def test_a_long_word_is_cut_into_lines(scaled: _Table) -> None:
    scaled.objects = [_object(1, _WORD)]
    scaled.link(1, _WORD)
    scaled.frames()
    name, address = scaled.text(_WORD[:5]), scaled.text("1/1/0")
    assert len(name.lines) > 1 and len(address.lines) > 1
    assert (_whole(name), _whole(address)) == (_WORD, f"1/1/0{_WORD}")
    assert _is_inside(scaled, name) and _is_inside(scaled, address)


def test_addresses_buttons_and_values_stay_together_and_apart(scaled: _Table) -> None:
    scaled.link(1, _LAMP, "All off", _WORD)
    scaled.values = {
        "1/1/0": ("21.5 °C", "", 3.0),
        "1/1/1": ("On", "", 2.0),
        "1/1/2": ("a text the device sent to all", "", 1.0),
    }
    scaled.frames()
    entries = [
        (scaled.buttons["unlink100"], scaled.text("1/1/0"), scaled.text("21.5")),
        (scaled.buttons["unlink101"], scaled.text("1/1/1"), scaled.text("On")),
        (scaled.buttons["unlink102"], scaled.text("1/1/2"), scaled.text("a text")),
    ]
    below = [scaled.buttons["unlink101"], scaled.buttons["unlink102"]]
    below.append(scaled.buttons["add1"])
    for (button, text, value), following in zip(entries, below, strict=True):
        assert text.top == button[1]
        assert text.left > button[2]
        assert _is_inside(scaled, text) and _is_inside(scaled, value)
        assert following[1] - max(button[3], value.bottom) == pytest.approx(
            scaled.gap, abs=1
        )
    # Beside a text that leaves it room, else right below, where the text starts.
    _, short, on = entries[1]
    assert on.top == short.top and on.left > short.right
    for _, text, value in (entries[0], entries[2]):
        assert value.left == text.left
        assert value.top == pytest.approx(text.bottom, abs=1)


def test_the_font_and_the_width_wrap_anew(table: _Table) -> None:
    table.frames()
    narrow = table.text("PB1/2").drawn
    table.width = _WIDE
    table.frames()
    assert table.text("PB1/2").drawn == _LONG
    table.width = _DEFAULT_LAYOUT
    imgui.get_style().font_scale_main = 1.5
    table.frames()
    larger = table.text("PB1/2")
    assert len(larger.lines) > len(narrow.split("\n"))
    assert _is_inside(table, larger)


def test_no_line_is_wider_than_its_cell(
    scaled: _Table, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lines are drawn a little wider than they are measured to be broken."""
    checked: list[int] = []

    def check() -> None:
        font = widgets._current_font()  # pyright: ignore[reportPrivateUsage]
        for text in (_LONG, f"1/1/1  {_LAMP}", _WORD, "AVAVAVAV To Ty We Wa. " * 5):
            for width in range(round(imgui.get_font_size() * 3), 700, 7):
                lines, whole = widgets._wrapped(text, width, font)  # pyright: ignore[reportPrivateUsage]
                assert imgui.calc_text_size(lines).x <= width
                assert whole == imgui.calc_text_size(text).x
                assert "".join(lines.split()) == "".join(text.split())
                checked.append(width)

    monkeypatch.setattr(widgets, "data_table_headers", check)
    monkeypatch.setattr(scaled.widget, "_on_auto_create_gas", None)
    scaled.frames(1)
    larger = imgui.get_style().font_scale_dpi * 1.4
    imgui.get_style().font_scale_dpi = larger
    scaled.frames(1)
    assert len(checked) > 400


def test_right_to_left_text_is_broken_in_reading_order(scaled: _Table) -> None:
    scaled.objects = [_object(1, _HEBREW)]
    bidi.install()
    try:
        scaled.frames()
    finally:
        bidi.uninstall()
    name = scaled.texts[0]
    assert len(name.lines) > 1
    # Each line is turned for the screen, and the first one has the first words.
    logical = [bidi.visual_order(line) for line in name.lines]
    assert logical != name.lines
    assert " ".join(logical) == _HEBREW
    assert _is_inside(scaled, name)


def test_the_second_line_of_an_address_is_the_address(table: _Table) -> None:
    table.link(1, _LAMP, "All off")
    table.frames()
    second = table.text("1/1/0").on_line(1)
    table.point(second)
    assert table.tips == [S.GA_SENDING]
    table.click(second)
    assert table.went_to == [10]
    table.click(second, button=1)
    table.frames()
    assert table.menus == {10}


def test_the_second_line_of_a_name_is_the_object(table: _Table) -> None:
    table.objects = [_object(1, _NAME, _FUNCTION, note="Behind the cupboard")]
    table.frames()
    second = table.text("PB1/2").on_line(1)
    table.point(second)
    assert table.tips == ["Behind the cupboard"]
    table.click(second, button=1)
    table.frames()
    assert S.GROUP_OBJECTS_CTX_EDIT_DESCRIPTION in table.items


def test_a_jump_brings_an_object_among_high_rows_into_view(table: _Table) -> None:
    table.objects = [_object(n, _NAME, _FUNCTION) for n in range(1, 301)]
    for n in range(1, 301):
        table.link(n, _LAMP, _LAMP)
    # The table is drawn for the first time.
    table.request = SimpleNamespace(node_id=7, com_object_id=200)
    table.frames(5)
    clip = table.table.inner_clip_rect
    assert clip.min.y < table.tops[200]
    assert table.tops[201] < clip.max.y


def test_a_column_is_sized_to_its_texts_on_one_line(table: _Table) -> None:
    table.width = 1300
    table.frames()
    assert len(table.text("PB1/2").lines) > 1
    internal.table_set_column_width_auto_single(table.table, 1)
    table.frames()
    assert len(table.text("PB1/2").lines) == 1


def test_the_rows_keep_their_height_when_the_names_are_scrolled_away(
    table: _Table,
) -> None:
    table.width = 340
    table.link(1, "Lamp")
    table.frames()
    height = table.row_height()
    window = table.table.inner_window
    internal.set_scroll_x(window, window.scroll_max.x)
    table.frames()
    assert table.names_end < table.view[0]
    assert table.row_height() == height
