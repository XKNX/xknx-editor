"""The Group Objects table draws only the rows in view, and is used as if it drew them all: most
tests do the same twice, once with every row drawn, and compare every frame."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, NamedTuple

import pytest
from imgui_bundle import hello_imgui, imgui
from imgui_bundle.imgui import internal

from editor_gui.widgets import group_objects_widgets as widgets
from editor_gui.widgets import text_layout
from editor_gui.widgets.object_jump import ObjectJump
from xknxeditor.app.device import DPT, ComObject, ComObjectFlags
from xknxeditor.app.dpt import dpt_from_token

_LAMP = "Dining room pendant light above the table"
_Script = Callable[["_Table"], None]


class _Row(NamedTuple):
    """Where a row was drawn, in the table's scrolled content, and its place in the stripes."""

    top: float
    stripe: int


class _Frame(NamedTuple):
    """What can be seen of the table in a frame, and where the keyboard and the open menu are."""

    scroll: tuple[float, float]
    scroll_max: tuple[float, float]
    rows: dict[int, _Row]
    focused: int
    active: int
    popups: list[int]


def _object(number: int) -> ComObject:
    """Of different heights, some with flags the keyboard passes over."""
    flags = ComObjectFlags.default_input()
    if number % 40 > 3:
        flags.read_locked = flags.update_locked = True
    name = f"Output {number}" + (", shutter and slats" * (number % 5))
    return ComObject(
        id=f"O-{number}",
        name=name,
        dpt=DPT(1, 1, "Switch", "Switch"),
        flags=flags,
        supported_dpts=[dpt_from_token("DPST-1-1")] if number % 3 else [],
        number=number,
        object_size="1 Bit",
        priority="Low",
        db_id=number,
    )


class _Table:
    """The table in a window of its own; ``whole``: with every row drawn."""

    def __init__(self, scale: float, count: int, whole: bool) -> None:
        self.scale = scale
        self.whole = whole
        self.width, self.height = round(1300 * scale), round(500 * scale)
        self.objects = [_object(n) for n in range(1, count + 1)]
        self.links: dict[int, list[widgets.GroupLink]] = {
            n: [self.link(n, k) for k in range(n % 4)] for n in range(1, count + 1)
        }
        self.values: dict[str, tuple[str, str, float]] = {}
        self.request: Any = None
        self.dragging = False
        self.done: list[tuple[Any, ...]] = []
        self.menus: list[int] = []
        self.drawn: dict[int, _Row] = {}
        self.calls = 0
        self.frames: list[_Frame] = []
        self.table: Any = None
        self.widget = widgets.GroupObjectsTable(
            set_flag=lambda _d, co, attr, on: self.done.append((co, attr, on)),
            on_link=lambda *_: None,
            on_unlink=lambda link: self.done.append(("unlink", link)),
            on_auto_create_gas=lambda *_: None,
            on_set_dpt=lambda _d, co, dpt: self.done.append((co, dpt)),
            on_set_priority=lambda _d, co, value: self.done.append((co, value)),
            on_set_description=lambda *_: None,
            on_navigate_ga=lambda ga: self.done.append(("go", ga)),
            ga_menu=lambda ga, _co: self._menu(ga),
            get_latest_value=lambda address, _dpt: self.values.get(address),
            row_drop=self,
            jump=ObjectJump(lambda: self.request, self._shown, clock=lambda: 0.0),
        )
        self._render_row = self.widget._render_row  # pyright: ignore[reportPrivateUsage]
        self.widget._render_row = self._drawn_row  # pyright: ignore[reportPrivateUsage]

    @staticmethod
    def link(com_object: int, number: int) -> widgets.GroupLink:
        text = f"1/{com_object}/{number}  {_LAMP}"
        return 1000 * com_object + number, 10 * com_object + number, text, not number

    def _shown(self) -> None:
        self.request = None

    def _menu(self, ga: int) -> None:
        self.menus.append(ga)
        imgui.menu_item("Read", "", False)

    def row(
        self, area: internal.ImRect, item_id: int, com_objects: list[ComObject]
    ) -> None:
        """The place to drop on that the table offers."""
        place = area.min.x, area.min.y, area.max.x, area.max.y
        self.done.append(("drop", place, item_id, [co.id for co in com_objects]))

    def _drawn_row(self, device: Any, com_object: ComObject, *args: Any) -> None:
        self._render_row(device, com_object, *args)
        self.calls += 1
        self.table = internal.get_current_table()
        top = self.table.row_pos_y1 - self.table.inner_window.dc.cursor_start_pos.y
        self.drawn[com_object.number] = _Row(top, self.table.row_bg_color_counter % 2)

    @property
    def window(self) -> Any:
        return self.table.inner_window

    def frame(self, count: int = 1) -> None:
        device: Any = SimpleNamespace(
            node_id=7,
            modules_known=False,
            com_objects=self.objects,
            get_visible_com_objects=lambda: self.objects,
            com_object_instance_refs=[],
        )
        for _ in range(count):
            self.drawn, self.menus, self.calls = {}, [], 0
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(self.width, self.height))
            imgui.begin("Objects", None, imgui.WindowFlags_.no_title_bar)
            self.widget.render(
                device, self.objects, lambda db_id: list(self.links[db_id]), list
            )
            imgui.end()
            imgui.end_frame()
            self.frames.append(self._seen())
            if self.whole and self.drawn and not self.widget._object_search:  # pyright: ignore[reportPrivateUsage]
                assert self.calls == len(self.objects), "not every row drawn"

    def _seen(self) -> _Frame:
        context, window = imgui.get_current_context(), self.window
        if not self.drawn:
            return _Frame((0, 0), (0, 0), {}, context.nav_id, context.active_id, [])
        clip, start = self.table.inner_clip_rect, window.dc.cursor_start_pos.y
        ends = [*[row.top for row in self.drawn.values()][1:], window.content_size.y]
        rows = {
            number: row
            for (number, row), end in zip(self.drawn.items(), ends, strict=True)
            if row.top + start < clip.max.y and end + start > clip.min.y
        }
        return _Frame(
            (window.scroll.x, window.scroll.y),
            (window.scroll_max.x, window.scroll_max.y),
            rows,
            context.nav_id,
            context.active_id,
            [popup.popup_id for popup in context.open_popup_stack],
        )

    def scroll(self, y: float) -> None:
        internal.set_scroll_y(
            self.window, min(y * self.scale, self.window.scroll_max.y)
        )
        self.frame(2)

    def key(self, key: imgui.Key, *held: imgui.Key) -> None:
        io = imgui.get_io()
        for modifier in held:
            io.add_key_event(modifier, True)
        for down in (True, False):
            io.add_key_event(key, down)
            self.frame()
        for modifier in held:
            io.add_key_event(modifier, False)
        self.frame(2)

    def cell(self, number: int, column: int) -> tuple[float, float]:
        """The middle of a cell's first line: its field, checkbox or button."""
        cell = internal.table_get_cell_bg_rect(self.table, column)
        top = self.drawn[number].top + self.window.dc.cursor_start_pos.y
        return (cell.min.x + cell.max.x) / 2, top + 14 * self.scale

    def point(self, x: float, y: float) -> None:
        imgui.get_io().add_mouse_pos_event(x, y)
        self.frame()

    def press(self, number: int, column: int, button: int = 0, x: float = 0.0) -> None:
        """Press on a cell, ``x`` from its left edge if given."""
        middle, y = self.cell(number, column)
        left = internal.table_get_cell_bg_rect(self.table, column).min.x
        self.point(left + x * self.scale if x else middle, y)
        imgui.get_io().add_mouse_button_event(button, True)
        self.frame()

    def release(self, button: int = 0) -> None:
        imgui.get_io().add_mouse_button_event(button, False)
        self.frame(2)

    def click(self, number: int, column: int, button: int = 0, x: float = 0.0) -> None:
        self.press(number, column, button, x)
        self.release(button)


def _in_view(table: _Table) -> list[int]:
    return list(table.frames[-1].rows)


def _middle(table: _Table) -> int:
    """An object in the middle of the view."""
    seen = _in_view(table)
    return seen[len(seen) // 2]


@pytest.fixture(params=[1.0, 2.0], ids=["100%", "200%"])
def scale(request: pytest.FixtureRequest) -> float:
    return float(request.param)


class _Player:
    """Plays a script on a new table in a new imgui context."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch

    def play(
        self, script: _Script, scale: float = 1.0, count: int = 200, whole: bool = False
    ) -> _Table:
        with self.monkeypatch.context() as patch:
            patch.setattr(hello_imgui, "dpi_window_size_factor", lambda: scale)
            if whole:
                patch.setattr(widgets, "_key_looks_for_target", lambda _window: True)
            ctx = imgui.create_context()
            try:
                self._set_up(scale)
                table = _Table(scale, count, whole)
                table.frame(3)
                script(table)
                return table
            finally:
                imgui.destroy_context(ctx)

    def compare(self, script: _Script, scale: float = 1.0, count: int = 200) -> _Table:
        """Play it with all rows drawn and with those in view: every frame looks the same, and
        the same was done."""
        whole = self.play(script, scale, count, whole=True)
        part = self.play(script, scale, count)
        assert len(whole.frames) == len(part.frames)
        for number, (expected, seen) in enumerate(
            zip(whole.frames, part.frames, strict=True)
        ):
            assert seen == expected, f"frame {number}"
        assert part.done == whole.done
        return part

    @staticmethod
    def _set_up(scale: float) -> None:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(4000, 3000)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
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


@pytest.fixture
def player(monkeypatch: pytest.MonkeyPatch) -> _Player:
    return _Player(monkeypatch)


# --- which rows are drawn -------------------------------------------------------------------


def test_only_the_rows_in_view_are_drawn(player: _Player, scale: float) -> None:
    def script(table: _Table) -> None:
        for y in (0, 1500, 1e6):
            table.scroll(y)
            assert table.calls == len(_in_view(table))
            assert 3 < table.calls < 20

    player.play(script, scale)
    player.play(script, scale, count=600)


def test_the_row_in_use_is_drawn_out_of_view(player: _Player, scale: float) -> None:
    def script(table: _Table) -> None:
        number = _middle(table)
        table.click(number, 0, x=16)
        table.scroll(3000)
        assert number in table.drawn and number not in _in_view(table)
        assert table.calls == len(_in_view(table)) + 1
        # Another one in its place.
        other = _middle(table)
        table.click(other, 0, x=16)
        assert number not in table.drawn

    player.play(script, scale)


def test_a_changed_row_out_of_view_is_drawn_once(player: _Player) -> None:
    def script(table: _Table) -> None:
        table.links[150] = [table.link(150, n) for n in range(5)]
        seen = len(_in_view(table))
        table.frame()
        assert table.calls == seen + 1 and 150 in table.drawn
        table.frame()
        assert table.calls == seen

    player.play(script)


def test_a_window_too_low_for_the_table_changes_nothing(player: _Player) -> None:
    def script(table: _Table) -> None:
        height, table.height = table.height, 10
        table.frame(3)
        table.height = height
        table.frame(3)
        table.scroll(2000)

    player.compare(script)


# --- where the rows are ---------------------------------------------------------------------


def _scroll_through(table: _Table) -> None:
    table.frame(2)
    seen: set[int] = set()
    y = 0.0
    while True:
        table.scroll(y)
        seen |= set(_in_view(table))
        if table.window.scroll.y >= table.window.scroll_max.y:
            break
        y += 350
    assert seen == {co.number for co in table.objects} or table.widget._object_search  # pyright: ignore[reportPrivateUsage]
    table.scroll(0)


def test_every_row_is_where_it_is_with_all_drawn(player: _Player, scale: float) -> None:
    player.compare(_scroll_through, scale, count=80)


def test_rows_stay_in_place_at_a_scaling_with_fractions(player: _Player) -> None:
    """There imgui makes a row a pixel higher or lower where it starts above the screen."""

    def script(table: _Table) -> None:
        tops: dict[int, set[float]] = {}
        lengths: set[float] = set()
        table.frames.clear()
        _scroll_through(table)
        for frame in table.frames:
            lengths.add(frame.scroll_max[1])
            for number, row in frame.rows.items():
                tops.setdefault(number, set()).add(row.top)
        assert len(tops) == 200
        assert max(lengths) - min(lengths) <= 1
        assert all(max(seen) - min(seen) <= 1 for seen in tops.values())

    player.play(script, 1.25)


def test_rows_are_in_place_after_a_column_was_made_narrower(
    player: _Player, scale: float
) -> None:
    def script(table: _Table) -> None:
        widget: Any = table.widget
        headers = widget._render_headers

        def narrower(com_objects: list[ComObject]) -> None:
            internal.table_set_column_width(1, 90 * scale)
            headers(com_objects)

        before = table.window.scroll_max.y
        # As a drag of its border does, before the first row.
        widget._render_headers = narrower
        table.frame(3)
        widget._render_headers = headers
        table.frame(2)
        assert table.window.scroll_max.y > before
        _scroll_through(table)

    player.compare(script, scale, count=80)


def test_rows_are_in_place_after_links_and_values_changed(
    player: _Player, scale: float
) -> None:
    def script(table: _Table) -> None:
        table.scroll(1500)
        for number, links in ((2, 6), (3, 0), (70, 5), (71, 0)):
            before = table.window.scroll_max.y
            table.links[number] = [table.link(number, n) for n in range(links)]
            table.frame(2)
            assert table.window.scroll_max.y != before
        # A value that does not fit beside its address goes below it.
        before = table.window.scroll_max.y
        table.values["1/6/0"] = ("a text the device sent to all", "", 1.0)
        table.frame(2)
        assert table.window.scroll_max.y > before
        _scroll_through(table)

    player.compare(script, scale, count=80)


def test_rows_are_in_place_after_the_filter_changed(
    player: _Player, scale: float
) -> None:
    def script(table: _Table) -> None:
        for text in ("slats", "1/7", ""):
            table.widget._object_search = text  # pyright: ignore[reportPrivateUsage]
            _scroll_through(table)

    player.compare(script, scale, count=80)


def test_rows_are_in_place_in_a_larger_font_and_after_a_rename(player: _Player) -> None:
    def script(table: _Table) -> None:
        table.scroll(1500)
        imgui.get_style().font_scale_main = 1.1
        table.frame(2)
        table.objects[1].name = f"{_LAMP} " * 4
        table.frame(2)
        _scroll_through(table)

    player.compare(script, count=80)


# --- the keyboard ---------------------------------------------------------------------------

_KEYS = (
    imgui.Key.down_arrow,
    imgui.Key.up_arrow,
    imgui.Key.left_arrow,
    imgui.Key.right_arrow,
    imgui.Key.page_down,
    imgui.Key.page_up,
    imgui.Key.home,
    imgui.Key.end,
    imgui.Key.tab,
)


@pytest.mark.parametrize("key", _KEYS, ids=lambda key: key.name)
def test_a_key_goes_on_from_the_same_place(
    player: _Player, scale: float, key: imgui.Key
) -> None:
    def script(table: _Table) -> None:
        moved: set[int] = set()
        for start in (0, 1500):
            # The checkbox of the row, its priority and a flag that is locked in most rows.
            for column in (0, 4, 7):
                table.scroll(start)
                number = _middle(table)
                table.click(number, column, x=16 if not column else 0)
                for away in (start, 0, 1e6):
                    table.scroll(away)
                    before = imgui.get_current_context().nav_id
                    table.key(key)
                    moved.add(before)
                    table.key(key)
                table.key(imgui.Key.escape)
        assert len(moved) > 3

    player.compare(script, scale, count=80)


def test_tab_goes_backwards_from_out_of_view(player: _Player) -> None:
    def script(table: _Table) -> None:
        table.click(_middle(table), 0, x=16)
        for _ in range(3):
            table.scroll(3000)
            table.key(imgui.Key.tab, imgui.Key.mod_shift)

    player.compare(script)


def test_an_arrow_passes_over_far_more_locked_flags_than_are_in_view(
    player: _Player,
) -> None:
    """From the last of the first rows with an open flag to the next one 37 rows on."""

    def script(table: _Table) -> None:
        table.click(3, 7)
        assert table.done.pop()[:2] == ("O-3", "read")
        table.key(imgui.Key.down_arrow)
        table.key(imgui.Key.space)
        table.key(imgui.Key.end)

    player.compare(script)


def test_space_presses_the_focused_item_out_of_view(player: _Player) -> None:
    def script(table: _Table) -> None:
        number = _middle(table)
        table.click(number, 8)
        # An item reached with the keyboard.
        table.key(imgui.Key.left_arrow)
        table.scroll(3000)
        assert number not in _in_view(table)
        table.key(imgui.Key.space)
        assert len(table.done) == 2

    player.compare(script)


# --- menus, drop-downs and pressed buttons --------------------------------------------------


@pytest.mark.parametrize(
    ("number", "column", "x"), [(4, 1, 20), (5, 5, 60)], ids=["object", "address"]
)
def test_an_open_menu_stays_open_out_of_view(
    player: _Player, scale: float, number: int, column: int, x: float
) -> None:
    def script(table: _Table) -> None:
        table.click(number, column, 1, x)
        assert table.frames[-1].popups
        table.scroll(3000)
        table.frame(3)
        assert number not in _in_view(table)
        assert table.frames[-1].popups
        assert bool(table.menus) == (column == 5)
        # Its entries still take the keyboard.
        table.key(imgui.Key.down_arrow)
        table.key(imgui.Key.enter)
        table.key(imgui.Key.escape)
        assert not table.frames[-1].popups
        table.key(imgui.Key.down_arrow)

    player.compare(script, scale)


@pytest.mark.parametrize("column", [2, 4], ids=["type", "priority"])
def test_an_open_drop_down_does_as_with_all_rows_drawn(
    player: _Player, scale: float, column: int
) -> None:
    """It stays open while its field is in view; imgui itself closes it once the field is not."""

    def script(table: _Table) -> None:
        table.click(4, column)
        table.scroll(40)
        assert table.frames[-1].popups
        table.key(imgui.Key.down_arrow)
        table.scroll(3000)
        assert not table.frames[-1].popups
        table.key(imgui.Key.down_arrow)

    player.compare(script, scale)


def test_the_keyboard_goes_back_to_its_row_after_the_menu_of_another(
    player: _Player,
) -> None:
    def script(table: _Table) -> None:
        table.click(2, 8)
        table.key(imgui.Key.left_arrow)
        table.click(4, 1, 1, 20)
        table.scroll(3000)
        table.key(imgui.Key.escape)
        # The menu's row is no longer needed.
        assert table.whole or 4 not in table.drawn
        table.key(imgui.Key.space)
        table.key(imgui.Key.space)
        table.key(imgui.Key.left_arrow)

    done = player.compare(script).done
    assert len(done) > 1


def test_a_pressed_button_stays_pressed_out_of_view(player: _Player) -> None:
    def script(table: _Table) -> None:
        table.press(4, 4)
        active = imgui.get_current_context().active_id
        table.scroll(3000)
        assert 4 not in _in_view(table)
        assert active and imgui.get_current_context().active_id == active
        table.release()

    player.compare(script)


# --- the mouse, the jump and the columns ----------------------------------------------------


def test_checkboxes_flags_and_links_far_down(player: _Player, scale: float) -> None:
    def script(table: _Table) -> None:
        table.scroll(3000)
        number = next(n for n in _in_view(table)[2:] if n % 4)
        table.click(number, 0, x=16)
        assert table.widget._selected == {f"O-{number}"}  # pyright: ignore[reportPrivateUsage]
        table.click(number, 8)
        table.click(number, 5, x=14)
        assert table.done == [
            (f"O-{number}", "write", False),
            ("unlink", 1000 * number),
        ]

    player.compare(script, scale)


def test_a_drop_goes_to_the_row_under_the_pointer(
    player: _Player, scale: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(imgui, "get_drag_drop_payload_py_id", lambda: object())

    def script(table: _Table) -> None:
        table.scroll(3000)
        number = _middle(table)
        table.dragging = True
        table.point(*table.cell(number, 1))
        assert table.done[-1][3] == [f"O-{number}"]
        # Near the lower edge the table scrolls on, and each time another row is offered.
        table.done.clear()
        before = table.window.scroll.y
        clip = table.table.inner_clip_rect
        table.point(clip.min.x + 50, clip.max.y - 3)
        table.frame(60)
        assert table.window.scroll.y > before
        assert len({tuple(done[3]) for done in table.done}) > 3
        # Below the last row nothing else is offered, above the first one nothing.
        table.scroll(1e6)
        table.point(clip.min.x + 50, clip.min.y + 2)
        table.frame(5)

    player.compare(script, scale)


def test_a_drop_is_offered_where_the_row_is_at_a_scaling_with_fractions(
    player: _Player,
) -> None:
    def script(table: _Table) -> None:
        # The row with the keyboard is drawn above the screen, a pixel higher than in it.
        table.click(4, 8)
        table.dragging = True
        for y in range(900, 1900, 45):
            table.scroll(y)
            number = _middle(table)
            table.done.clear()
            table.point(*table.cell(number, 1))
            _drop, area, _id, offered = table.done[-1]
            assert offered == [f"O-{number}"]
            top = table.drawn[number].top + table.window.dc.cursor_start_pos.y
            assert area[1] == top

    player.play(script, 1.25)


@pytest.mark.parametrize("number", [1, 2, 120, 200])
def test_the_jump_scrolls_to_the_object(
    player: _Player, scale: float, number: int
) -> None:
    def script(table: _Table) -> None:
        for start in (0, 2000, 1e6):
            table.scroll(start)
            table.request = SimpleNamespace(node_id=7, com_object_id=number)
            table.frame(4)
            assert number in _in_view(table)

    player.compare(script, scale)


@pytest.mark.parametrize("column", [1, 2, 3, 5], ids=["name", "type", "size", "links"])
def test_a_column_is_fitted_to_the_widest_row_out_of_view(
    player: _Player, scale: float, column: int
) -> None:
    widths: list[float] = []

    def script(table: _Table) -> None:
        # So wide that every column has more room than it needs.
        table.width = round(2800 * scale)
        for com_object in table.objects:
            com_object.supported_dpts = []  # A drop-down is as wide as its column.
        table.links[150] = [table.link(150, 0)]
        table.frame(2)
        # Changed after the rows were measured.
        table.objects[149].name = _LAMP * 2
        table.objects[150].dpt = DPT(9, 1, _LAMP * 2, _LAMP)
        table.objects[151].object_size = "14 Bytes and more"
        table.values["1/150/0"] = (_LAMP, "", 1.0)
        # The first frame draws them, imgui goes by the last ones.
        table.frame(4)
        internal.table_set_column_width_auto_single(table.table, column)
        table.frame(3)
        cell = internal.table_get_cell_bg_rect(table.table, column)
        widths.append(cell.get_width())

    player.compare(script, scale)
    assert widths[0] == widths[1]
    assert widths[0] > (90 if column == 3 else 450) * scale


def test_another_device_starts_without_the_sizes_of_the_last(player: _Player) -> None:
    def script(table: _Table) -> None:
        table.click(4, 0, x=16)
        table.scroll(3000)
        table.objects = [_object(n) for n in range(1, 31)]
        for com_object in table.objects:
            com_object.name = _LAMP * 3
        table.frame(3)
        _scroll_through(table)

    player.compare(script)
