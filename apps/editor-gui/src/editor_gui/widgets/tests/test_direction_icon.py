"""The arrow for the direction of a group object: its shape tells it without the colour, in the
Group Objects table it follows the flags at once, and its tooltip names it."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui.widgets import direction_icon as icons
from editor_gui.widgets import group_objects_widgets as widgets
from editor_gui.widgets import text_layout
from xknxeditor.app import i18n
from xknxeditor.app.device import DPT, ComObject, ComObjectFlags, ObjectDirection
from xknxeditor.app.languages import TRANSLATED


@pytest.fixture(autouse=True, params=[1.0, 1.5, 2.0])
def context(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    monkeypatch.setattr(hello_imgui, "dpi_window_size_factor", lambda: request.param)
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1300 * request.param, 500 * request.param)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    path = text_layout._ASSETS / "fonts/XKNXSans-Regular.ttf"  # pyright: ignore[reportPrivateUsage]
    io.fonts.add_font_from_file_ttf(str(path), 15.0 * request.param)
    yield
    imgui.destroy_context(ctx)


def _window() -> None:
    imgui.get_io().delta_time = 1 / 60
    imgui.new_frame()
    imgui.set_next_window_pos(imgui.ImVec2(0, 0))
    imgui.set_next_window_size(imgui.get_io().display_size)
    imgui.begin("Test", None, imgui.WindowFlags_.no_title_bar)


def _drawn(direction: ObjectDirection) -> tuple[set[tuple[float, float]], set[int]]:
    """The corners of the icon, from its left upper one, and its colours."""
    _window()
    start = imgui.get_cursor_screen_pos()
    draw = imgui.get_window_draw_list()
    before = draw.vtx_buffer.size()
    icons.direction_icon(direction)
    found = [draw.vtx_buffer[i] for i in range(before, draw.vtx_buffer.size())]
    corners = {(v.pos.x - start.x, v.pos.y - start.y) for v in found}
    colors = {v.col for v in found if v.col >> 24}
    imgui.end()
    imgui.end_frame()
    return corners, colors


def test_the_directions_differ_in_shape_and_colour() -> None:
    drawn = [_drawn(direction) for direction in ObjectDirection]
    assert all(corners for corners, _colors in drawn)
    assert len({frozenset(corners) for corners, _colors in drawn}) == 4
    assert len({frozenset(colors) for _corners, colors in drawn}) == 4


def test_the_arrows_are_readable_on_light_themes() -> None:
    dark = [_drawn(direction)[1] for direction in ObjectDirection]
    imgui.style_colors_light()
    light = [_drawn(direction)[1] for direction in ObjectDirection]
    assert all(not (a & b) for a, b in zip(dark, light, strict=True))


@pytest.mark.parametrize(
    ("direction", "up", "down"),
    [
        (ObjectDirection.INPUT, False, True),
        (ObjectDirection.OUTPUT, True, False),
        (ObjectDirection.INPUT_OUTPUT, True, True),
        (ObjectDirection.NONE, False, False),
    ],
)
def test_an_input_points_down_and_an_output_up(
    monkeypatch: pytest.MonkeyPatch, direction: ObjectDirection, up: bool, down: bool
) -> None:
    heads: list[bool] = []

    def arrow(_pos: Any, _side: int, _color: int, *, up: bool, down: bool) -> None:
        heads.extend((up, down))

    monkeypatch.setattr(icons, "draw_direction_arrow", arrow)
    _drawn(direction)
    assert heads == [up, down]


class _Table:
    """The table with one object, whose direction icons are noted."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, flags: ComObjectFlags) -> None:
        self.object = ComObject(
            id="O-1",
            name="Switch",
            dpt=DPT(1, 1, "Switch", "Switch"),
            flags=flags,
            number=1,
            object_size="1 Bit",
            priority="Low",
            db_id=1,
        )
        self.shown: list[ObjectDirection] = []
        self.tips: list[str] = []
        self.place = imgui.ImVec2(0, 0)
        self.widget = widgets.GroupObjectsTable(
            set_flag=lambda *_: None, on_link=lambda *_: None, on_unlink=lambda *_: None
        )
        real, tooltip = widgets.direction_icon, imgui.set_tooltip

        def icon(direction: ObjectDirection) -> None:
            self.shown.append(direction)
            real(direction)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.place = imgui.ImVec2((low.x + high.x) / 2, (low.y + high.y) / 2)

        def tip(text: str) -> None:
            self.tips.append(text)
            tooltip(text)

        monkeypatch.setattr(widgets, "direction_icon", icon)
        monkeypatch.setattr(imgui, "set_tooltip", tip)

    def frame(self) -> list[ObjectDirection]:
        device: Any = SimpleNamespace(
            node_id=7,
            modules_known=False,
            com_objects=[self.object],
            get_visible_com_objects=lambda: [self.object],
            com_object_instance_refs=[],
        )
        self.shown, self.tips = [], []
        _window()
        self.widget.render(device, [self.object], lambda _db_id: [], list)
        imgui.end()
        imgui.end_frame()
        return self.shown


def test_a_changed_flag_changes_the_arrow_in_the_next_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flags = ComObjectFlags()
    table = _Table(monkeypatch, flags)
    for _ in range(3):
        table.frame()
    for attr, on, direction in (
        ("write", True, ObjectDirection.INPUT),
        ("transmit", True, ObjectDirection.INPUT_OUTPUT),
        ("write", False, ObjectDirection.OUTPUT),
        ("update", True, ObjectDirection.INPUT_OUTPUT),
        ("communication", False, ObjectDirection.NONE),
        ("communication", True, ObjectDirection.INPUT_OUTPUT),
        ("update", False, ObjectDirection.OUTPUT),
        ("transmit", False, ObjectDirection.NONE),
        ("read", True, ObjectDirection.OUTPUT),
    ):
        setattr(flags, attr, on)
        assert table.frame() == [direction], (attr, on)


def test_the_tooltip_of_the_arrow_names_the_direction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _Table(monkeypatch, ComObjectFlags.default_input())
    for _ in range(3):
        table.frame()
    assert table.tips == []
    imgui.get_io().add_mouse_pos_event(table.place.x, table.place.y)
    for _ in range(2):
        table.frame()
    assert table.tips == ["Input (receives)"]


@pytest.mark.parametrize("direction", list(ObjectDirection))
def test_the_value_has_the_colour_of_the_arrow(direction: ObjectDirection) -> None:
    flags = {
        ObjectDirection.INPUT: ComObjectFlags(update=True),
        ObjectDirection.OUTPUT: ComObjectFlags(read=True),
        ObjectDirection.INPUT_OUTPUT: ComObjectFlags(write=True, transmit=True),
        # Without Communication the object does nothing with a value.
        ObjectDirection.NONE: ComObjectFlags(communication=False, write=True),
    }[direction]
    com_object = ComObject("O-1", "Switch", DPT(1, 1, "", ""), flags)
    text, color = widgets._value_role(com_object)  # pyright: ignore[reportPrivateUsage]
    assert color == icons.direction_color(direction)
    assert (
        text
        == {
            ObjectDirection.INPUT: "received",
            ObjectDirection.OUTPUT: "sent",
            ObjectDirection.INPUT_OUTPUT: "sent & received",
            ObjectDirection.NONE: "",
        }[direction]
    )


@pytest.mark.parametrize("language", ["en", *TRANSLATED])
def test_the_tooltips_fit_a_phone(language: str) -> None:
    room = 320 * hello_imgui.dpi_window_size_factor()
    room -= 2 * imgui.get_style().window_padding.x
    with i18n.in_locale(language):
        texts = [icons.direction_text(direction) for direction in ObjectDirection]
        assert len(set(texts)) == 4
        _window()
        widths = [imgui.calc_text_size(text).x for text in texts]
        imgui.end()
        imgui.end_frame()
    assert max(widths) <= room
