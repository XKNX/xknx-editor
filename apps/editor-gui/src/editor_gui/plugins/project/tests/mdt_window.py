"""Drives the MDT panel with a real mouse: a click only counts where imgui accepts it, not on a
disabled button or behind a dialog."""

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import mdt_dca
from editor_gui.tests.slider_input import taken
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.service import ProjectService

Rect = tuple[float, float, float, float]


class FileDialogs:
    """The file dialogs the panel opened. They stay open until ``answer`` is called."""

    def __init__(self) -> None:
        self.opened: list[str] = []
        # The files told as written, which the browser UI downloads then.
        self.written: list[str] = []
        self._ready = False
        self._result: Any = None

    def open_file(self, *, title: str, **_options: Any) -> Any:
        return self._show(title, [])

    def save_file(self, *, title: str, **_options: Any) -> Any:
        return self._show(title, "")

    def _show(self, title: str, canceled: Any) -> Any:
        self.opened.append(title)
        self._ready = False
        return SimpleNamespace(
            ready=lambda: self._ready,
            result=lambda: canceled if self._result is None else self._result,
        )

    def answer(self, result: Any) -> None:
        """Close the open dialog with what the user chose; None: canceled."""
        self._ready, self._result = True, result

    def saved(self, path: str) -> None:
        self.written.append(path)


class DrawList:
    """Passes everything on, and keeps the filled rectangles."""

    def __init__(self, target: Any, rects: list[tuple[Rect, int]]) -> None:
        self._target = target
        self._rects = rects

    def __getattr__(self, name: str) -> Any:
        return getattr(self._target, name)

    def add_rect_filled(self, a: Any, b: Any, color: int) -> None:
        self._rects.append(((a.x, a.y, b.x, b.y), color))
        self._target.add_rect_filled(a, b, color)


class Window:
    """The panel for one device at a time, as the device editor shows it."""

    def __init__(self, project: ProjectService, monkeypatch: pytest.MonkeyPatch):
        self.project = project
        self.panel = mdt_dca.MdtDcaPanel()
        self.shown = 0
        self.dialogs = FileDialogs()
        # What the user sets in a slider, drop-down or number field in the next frame.
        self.enter: dict[str, Any] = {}
        # What these showed in the last frame.
        self.values: dict[str, Any] = {}
        self.texts: list[str] = []
        self.rects: list[tuple[Rect, int]] = []
        self._items: dict[str, Rect] = {}
        monkeypatch.setattr(mdt_dca, "file_dialogs", self.dialogs)
        monkeypatch.setattr(mdt_dca, "collapsing_header", lambda *_: True)
        for name in ("button", "invisible_button", "selectable"):
            monkeypatch.setattr(imgui, name, self._recorded(getattr(imgui, name)))
        for name in ("checkbox", "wrapped_checkbox"):
            monkeypatch.setattr(mdt_dca, name, self._recorded(getattr(mdt_dca, name)))
        for name in ("text", "text_wrapped"):
            monkeypatch.setattr(imgui, name, self._text(getattr(imgui, name)))
        for name in ("slider_int", "input_int", "input_text"):
            monkeypatch.setattr(imgui, name, self._field)
        monkeypatch.setattr(mdt_dca, "combo", self._field)
        draw_list = imgui.get_window_draw_list
        monkeypatch.setattr(
            imgui, "get_window_draw_list", lambda: DrawList(draw_list(), self.rects)
        )

    def _recorded(self, widget: Any) -> Any:
        def call(label: str, *args: Any, **kwargs: Any) -> Any:
            result = widget(label, *args, **kwargs)
            a, b = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self._items[label] = (a.x, a.y, b.x, b.y)
            return result

        return call

    def _text(self, widget: Any) -> Any:
        def call(text: str) -> None:
            self.texts.append(text)
            widget(text)

        return call

    def _field(self, label: str, value: Any, *args: Any) -> tuple[bool, Any]:
        changed = label in self.enter
        if changed:
            value = taken(self.enter.pop(label), args)
        self.values[label] = value
        return changed, value

    @property
    def device(self) -> Device:
        return self.project.devices[self.shown]

    def frame(self) -> list[str]:
        """Draw one frame; the texts it shows."""
        self.texts = []
        self.values = {}
        self.rects.clear()
        self._items = {}
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.get_io().display_size)
        imgui.begin("MDT")
        self.panel.render(self.device, self.project)
        imgui.end()
        imgui.end_frame()
        return self.texts

    def press(self, label: str, x: float = 0.5, y: float = 0.5) -> None:
        """Press the mouse button on the item, at this part of its width and height."""
        self.move(label, x, y)
        imgui.get_io().add_mouse_button_event(0, True)
        self.frame()

    def move(self, label: str, x: float, y: float) -> None:
        if label not in self._items:
            # A dialog shows once its size settled.
            for _ in range(12):
                self.frame()
        x0, y0, x1, y1 = self._items[label]
        imgui.get_io().add_mouse_pos_event(x0 + (x1 - x0) * x, y0 + (y1 - y0) * y)
        self.frame()

    def release(self) -> list[str]:
        imgui.get_io().add_mouse_button_event(0, False)
        self.frame()
        return self.frame()

    def click(self, label: str, x: float = 0.5, y: float = 0.5) -> list[str]:
        for _ in range(12):
            self.frame()
        self.press(label, x, y)
        return self.release()

    def draw(self, *points: tuple[int, int]) -> None:
        """A stroke over these pixels of the symbol shown, the button still held."""
        self.frame()
        for index, (x, y) in enumerate(points):
            at = ((x + 0.5) / 64, (y + 0.5) / 64)
            if index:
                self.move("##symbol", *at)
            else:
                self.press("##symbol", *at)


@pytest.fixture
def window(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Window]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 2400)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename(None)
    try:
        yield Window(project, monkeypatch)
    finally:
        imgui.destroy_context(context)
