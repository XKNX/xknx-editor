"""A user at the Home Assistant menu and its windows, headless: clicks what is drawn with the
mouse and reads what is shown. A disabled item, or one below a dialog, does nothing."""

from __future__ import annotations

from typing import Any

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.plugins.home_assistant import plugin as plugin_module
from editor_gui.plugins.home_assistant.plugin import HomeAssistantPlugin

# An item by the id of its row ("" outside of one) and its label.
type _Item = tuple[str | int, str]


class Screen:
    """What the last frame showed: ``rects`` of the items, ``ticks`` of the checkboxes, the
    menu's items with whether they are offered (``menu``), and the ``texts``, also by row."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, plugin: HomeAssistantPlugin
    ) -> None:
        self.plugin = plugin
        self.rects: dict[_Item, tuple[float, float, float, float]] = {}
        self.ticks: dict[_Item, bool] = {}
        self.menu: dict[str, bool] = {}
        self.texts: list[str] = []
        self.rows: dict[str | int, list[str]] = {}
        self._row: list[str | int] = []
        self._menu_shown = False
        self._dialog: str | None = None
        real_begin_dialog = plugin_module.begin_dialog

        def begin_dialog(title: str, **kwargs: Any) -> bool:
            opened = real_begin_dialog(title, **kwargs)
            if opened:
                self._dialog = title
            return opened

        monkeypatch.setattr(plugin_module, "begin_dialog", begin_dialog)
        real_push, real_pop = imgui.push_id, imgui.pop_id

        def push_id(row: Any, *args: Any) -> None:
            self._row.append(row)
            real_push(row, *args)

        def pop_id() -> None:
            self._row.pop()
            real_pop()

        monkeypatch.setattr(imgui, "push_id", push_id)
        monkeypatch.setattr(imgui, "pop_id", pop_id)
        for name in ("button", "checkbox", "menu_item", "selectable", "begin_combo"):
            self._record_item(monkeypatch, name)
        for name, index in (
            ("text", 0),
            ("text_wrapped", 0),
            ("text_disabled", 0),
            ("text_colored", 1),
        ):
            self._record_text(monkeypatch, name, index)

    def _current_row(self) -> str | int:
        return self._row[-1] if self._row else ""

    def _record_item(self, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
        real = getattr(imgui, name)

        def item(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            key = (self._current_row(), label)
            # An open drop-down is a window of its own.
            if not (name == "begin_combo" and result):
                self.rects[key] = (low.x, low.y, high.x, high.y)
            if name == "checkbox":
                self.ticks[key] = args[0]
            elif name == "menu_item":
                self.menu[label] = args[2] if len(args) > 2 else True
            return result

        monkeypatch.setattr(imgui, name, item)

    def _record_text(
        self, monkeypatch: pytest.MonkeyPatch, name: str, index: int
    ) -> None:
        real = getattr(imgui, name)

        def text(*args: Any) -> None:
            self.texts.append(args[index])
            self.rows.setdefault(self._current_row(), []).append(args[index])
            real(*args)

        monkeypatch.setattr(imgui, name, text)

    def frames(self, count: int = 1) -> None:
        """Frames as the app draws them: the integration's messages, the menu, the windows."""
        for _ in range(count):
            for shown in (self.rects, self.ticks, self.menu, self.texts, self.rows):
                shown.clear()
            self._dialog = None
            self.plugin.service.poll()
            imgui.new_frame()
            if self._menu_shown:
                imgui.set_next_window_pos(imgui.ImVec2(0, 0))
                imgui.begin("Menu")
                self.plugin.render_menu()
                imgui.end()
            self.plugin.render_window()
            imgui.end_frame()
            imgui.render()

    def _click_at(self, x: float, y: float) -> None:
        io = imgui.get_io()
        io.add_mouse_pos_event(x, y)
        self.frames(2)
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()
        # Not the first half of a double click.
        self.frames(30)

    def click(self, label: str, row: str | int = "") -> None:
        # A dialog takes some frames to appear at its place and size.
        self.frames(10)
        x0, y0, x1, y1 = self.rects[row, label]
        self._click_at((x0 + x1) / 2, (y0 + y1) / 2)

    def tick(self, row: str | int) -> None:
        self.click("##chosen", row)

    def ticked(self) -> set[str | int]:
        """The rows whose checkbox is ticked."""
        self.frames()
        return {row for (row, _label), on in self.ticks.items() if on}

    def choose(self, combo: str, entry: str) -> None:
        """Choose ``entry`` in the drop-down ``combo``."""
        self.click(combo)
        self.click(next(e for _, e in self.rects if e.split("##")[0] == entry))

    def show_menu(self, shown: bool = True) -> None:
        self._menu_shown = shown
        self.frames(4)

    def choose_in_menu(self, label: str) -> None:
        self.show_menu()
        self.click(label)
        self.show_menu(False)
        self.frames(10)

    def dialog(self) -> str | None:
        """The id of the open dialog (after its title's ###)."""
        self.frames()
        return self._dialog.partition("###")[2] if self._dialog else None

    def press_escape(self) -> None:
        self.frames(10)
        for down in (True, False):
            imgui.get_io().add_key_event(imgui.Key.escape, down)
            self.frames(2)

    def click_title_close_button(self) -> None:
        self.frames(10)
        assert self._dialog is not None
        window = internal.find_window_by_name(self._dialog)
        bar = window.title_bar_rect()
        middle = (bar.max.y - bar.min.y) / 2
        self._click_at(bar.max.x - middle, bar.min.y + middle)
