"""The flags of a group object say what they do: in the tooltip of the checkbox and of the column's
header, also on a phone."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import hello_imgui, imgui
from imgui_bundle.imgui import internal

from editor_gui.widgets import description, text_layout
from editor_gui.widgets import group_objects_widgets as widgets
from xknxeditor.app import i18n
from xknxeditor.app.device import DPT, FLAG_LABELS, ComObject, ComObjectFlags
from xknxeditor.app.languages import TRANSLATED

_FIRST_FLAG = 6
_DOES = {
    "communication": "Connects the object to the bus. Without it, the other flags have no "
    "effect.",
    "read": "Answers read requests from other devices with the object's value.",
    "write": "Takes over the value when another device sends one.",
    "transmit": "Sends the value to the bus when the device changes it.",
    "update": "Takes over the value from another device's answer to a read request.",
    "read_on_init": "Asks for the value on the bus when the device starts.",
}
_FLAGS = [(attr, name) for attr, _letter, name in FLAG_LABELS]


@pytest.fixture(autouse=True)
def context(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(hello_imgui, "dpi_window_size_factor", lambda: 1.0)
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1300, 500)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    path = text_layout._ASSETS / "fonts/XKNXSans-Regular.ttf"  # pyright: ignore[reportPrivateUsage]
    io.fonts.add_font_from_file_ttf(str(path), 15.0)
    yield
    imgui.destroy_context(ctx)


class _Table:
    """The table with one object, in a window as large as the screen."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, locked: bool = False) -> None:
        flags = ComObjectFlags.default_input()
        if locked:
            for attr, _name in _FLAGS[1:]:
                setattr(flags, f"{attr}_locked", True)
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
        self.changed: list[tuple[Any, ...]] = []
        self.tips: list[str] = []
        self.table: Any = None
        self.widget = widgets.GroupObjectsTable(
            set_flag=lambda *change: self.changed.append(change[1:]),
            on_link=lambda *_: None,
            on_unlink=lambda *_: None,
            on_auto_create_gas=lambda *_: None,
        )
        tooltip, end = widgets.wrapped_tooltip, imgui.end_table

        def shown(text: str) -> None:
            self.tips.append(text)
            tooltip(text)

        def ended() -> None:
            self.table = internal.get_current_table()
            self.header_bottom = self.table.row_pos_y1
            end()

        monkeypatch.setattr(widgets, "wrapped_tooltip", shown)
        monkeypatch.setattr(imgui, "end_table", ended)

    def frame(self, count: int = 1) -> None:
        device: Any = SimpleNamespace(
            node_id=7,
            modules_known=False,
            com_objects=[self.object],
            get_visible_com_objects=lambda: [self.object],
            com_object_instance_refs=[],
        )
        for _ in range(count):
            self.tips = []
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.get_io().display_size)
            imgui.begin("Objects", None, imgui.WindowFlags_.no_title_bar)
            self.widget.render(device, [self.object], lambda _db_id: [], list)
            imgui.end()
            imgui.end_frame()

    def point(self, column: int, *, header: bool) -> list[str]:
        """The tooltip with the mouse on the column's header, or on the object's cell."""
        self.frame(3)
        cell = internal.table_get_cell_bg_rect(self.table, column)
        y = self.header_bottom + (-8 if header else 12)
        imgui.get_io().add_mouse_pos_event((cell.min.x + cell.max.x) / 2, y)
        self.frame(2)
        return self.tips


@pytest.mark.parametrize("header", [False, True], ids=["checkbox", "header"])
def test_a_flag_says_what_it_does(
    monkeypatch: pytest.MonkeyPatch, header: bool
) -> None:
    table = _Table(monkeypatch)
    for column, (attr, name) in enumerate(_FLAGS, start=_FIRST_FLAG):
        assert table.point(column, header=header) == [f"{name}\n{_DOES[attr]}"]
    assert not table.changed


def test_a_locked_flag_says_that_the_product_locks_it_and_what_it_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _Table(monkeypatch, locked=True)
    for column, (attr, name) in enumerate(_FLAGS[1:], start=_FIRST_FLAG + 1):
        assert table.point(column, header=False) == [
            f"{name} (locked by the product)\n{_DOES[attr]}"
        ]
        # The header is about the flag of every object, not of this one.
        assert table.point(column, header=True) == [f"{name}\n{_DOES[attr]}"]


@pytest.mark.parametrize("column", range(_FIRST_FLAG))
def test_the_other_headers_have_no_tooltip_of_a_flag(
    monkeypatch: pytest.MonkeyPatch, column: int
) -> None:
    assert _Table(monkeypatch).point(column, header=True) == []


@pytest.mark.parametrize("language", ["en", *TRANSLATED])
def test_the_tooltips_fit_a_phone(language: str) -> None:
    """On the smallest common one, held upright: whole on the screen, in a few lines."""
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(320, 568)
    io.add_mouse_pos_event(300, 100)
    with i18n.in_locale(language):
        for attr, _name in _FLAGS:
            text = widgets._flag_text(attr, locked=True)  # pyright: ignore[reportPrivateUsage]
            for _ in range(3):
                imgui.new_frame()
                description.wrapped_tooltip(text)
                (window,) = [
                    window
                    for window in imgui.get_current_context().windows
                    if window.flags & imgui.WindowFlags_.tooltip and window.active
                ]
                line = imgui.get_text_line_height()
                imgui.end_frame()
            assert window.pos.x >= 0
            assert window.pos.x + window.size.x <= 320
            # imgui makes the window no wider than the screen, but cuts off a longer line.
            assert window.content_size.x <= window.size.x - 2 * window.window_padding.x
            assert window.content_size.y <= 5 * line
