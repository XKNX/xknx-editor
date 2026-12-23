"""A user at the Backups window, headless: clicks what is drawn with the mouse, types, and reads
the texts shown."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.backups import plugin as plugin_mod
from editor_gui.plugins.backups.plugin import BackupsPlugin, when
from editor_gui.plugins.backups.store import Backup

_Rect = tuple[float, float, float, float]


class Screen:
    """What the last frame showed: ``rects`` of the items by their label, ``texts``. Everything
    is done with the mouse and the keyboard, so a disabled button, or one below a dialog, does
    nothing."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        render: Callable[[], None],
        plugin: BackupsPlugin,
    ) -> None:
        self.rects: dict[str, _Rect] = {}
        self.texts: list[str] = []
        self._render = render
        self._plugin = plugin
        for name in ("button", "input_text"):
            self._record_item(monkeypatch, imgui, name)
        self._record_item(monkeypatch, plugin_mod, "row_selectable")
        for name, index in (
            ("text", 0),
            ("text_wrapped", 0),
            ("text_disabled", 0),
            ("text_colored", 1),
        ):
            self._record_text(monkeypatch, name, index)

    def _record_item(
        self, monkeypatch: pytest.MonkeyPatch, module: Any, name: str
    ) -> None:
        real = getattr(module, name)

        def item(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.rects[label] = (low.x, low.y, high.x, high.y)
            return result

        monkeypatch.setattr(module, name, item)

    def _record_text(
        self, monkeypatch: pytest.MonkeyPatch, name: str, index: int
    ) -> None:
        real = getattr(imgui, name)

        def text(*args: Any) -> None:
            self.texts.append(args[index])
            real(*args)

        monkeypatch.setattr(imgui, name, text)

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.rects.clear()
            self.texts.clear()
            imgui.new_frame()
            self._render()
            imgui.end_frame()
            imgui.render()

    def _point_at(self, label: str) -> None:
        # A dialog takes some frames to appear at its place and size.
        self.frames(4)
        x0, y0, x1, y1 = self.rects[label]
        # Not the middle: a row's cells reach over all columns.
        imgui.get_io().add_mouse_pos_event(min(x0 + 12, (x0 + x1) / 2), (y0 + y1) / 2)
        self.frames(2)

    def _press(self) -> None:
        io = imgui.get_io()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()

    def click(self, label: str) -> None:
        self._point_at(label)
        self._press()
        # Not the first half of a double click.
        self.frames(30)

    def double_click(self, label: str) -> None:
        self._point_at(label)
        self._press()
        self._press()
        self.frames(4)

    def type(self, text: str, *, replace: bool = False) -> None:
        """Type ``text`` into the field with the keyboard focus, or ``replace`` what is there."""
        io = imgui.get_io()
        self.frames(4)
        if replace:
            for down in (True, False):
                io.add_key_event(imgui.Key.mod_ctrl, down)
                io.add_key_event(imgui.Key.a, down)
                self.frames(2)
        io.add_input_characters_utf8(text)
        self.frames(4)

    def leave_field(self) -> None:
        """Click beside everything, so a field loses the keyboard focus."""
        size = imgui.get_io().display_size
        imgui.get_io().add_mouse_pos_event(size.x - 5, size.y - 5)
        self.frames(2)
        self._press()
        self.frames(2)

    @staticmethod
    def row(backup: Backup) -> str:
        """The label of the row of ``backup`` in the list."""
        return f"{when(backup.info.created)}##{backup.path.name}"

    def open_list(self) -> None:
        self._plugin.show_window()
        self.frames(2)
        # The list is read in the background.
        assert self._plugin.service.wait_idle(30)
        self.frames(4)

    def choose(self, backup: Backup) -> None:
        """Click the row of ``backup`` in the list, opened if need be."""
        self.open_list()
        self.click(self.row(backup))
