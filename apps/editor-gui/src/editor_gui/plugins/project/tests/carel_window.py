"""The Carel tab used with mouse and keyboard: a headless window that finds what is drawn by its
label, and what the gateway and the project hold before and after."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, NamedTuple

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.tests.smarttouch_panel_support import imgui_context
from editor_gui.plugins.project.ui.carel import CarelPanel
from xknxeditor.app.plugins.project.carel.strings import S
from xknxeditor.app.plugins.project.tests.carel_support import com_object, device

_ITEMS = (
    "button",
    "input_text",
    "input_text_with_hint",
    "selectable",
    "begin_combo",
    "begin_tab_item",
    "radio_button",
)
_TEXTS = ("text", "text_wrapped", "text_disabled")
TYPE_NAMES = {
    "DPT-1": "1-bit",
    "DPST-1-1": "switch",
    "DPT-7": "2-byte unsigned value",
    "DPT-9": "2-byte float value",
    "DPST-9-1": "temperature (°C)",
    "DPT-16": "character string",
}

Rect = tuple[float, float, float, float]


class Contents(NamedTuple):
    """Everything the Carel tab can change."""

    general: Any
    points: tuple[Any, ...]
    tables: tuple[Any, ...]
    variables: Any
    objects: dict[int, tuple[Any, ...]]


def contents(proj: Any, node_id: int) -> Contents:
    state = proj.carel(node_id)
    return Contents(
        state.general,
        tuple(state.datapoints),
        state.tables,
        state.catalogue.variables,
        {
            co.number: (
                co.id,
                co.flags,
                co.datapoint_type_override,
                co.priority,
                links(proj, node_id, co.number),
            )
            for co in device(proj, node_id).com_objects
        },
    )


def links(proj: Any, node_id: int, number: int) -> list[tuple[int, bool]]:
    return [
        (link.group_address_id, link.is_sending)
        for link in proj.get_links_for_com_object(
            com_object(proj, node_id, number).db_id
        )
    ]


class CarelWindow:
    """The Carel tab of the device ``node_id``. The file dialog has its files once
    ``files_ready``."""

    def __init__(self, proj: Any, node_id: int, chosen_files: list[list[str]]) -> None:
        self.proj = proj
        self.node_id = node_id
        self.panel = CarelPanel()
        self.rects: dict[str, list[Rect]] = {}
        self.texts: list[str] = []
        self.chosen_files = chosen_files
        self.files_ready = True

    @property
    def state(self) -> Any:
        return self.panel._states[self.node_id]  # pyright: ignore[reportPrivateUsage]

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.rects.clear()
            self.texts.clear()
            io = imgui.get_io()
            io.delta_time = 1 / 60
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(io.display_size)
            imgui.begin("Configuration")
            self.panel.render(device(self.proj, self.node_id), self.proj, TYPE_NAMES)
            imgui.end()
            imgui.end_frame()
            imgui.render()

    # -- mouse

    def press(self, label: str, nth: int = 0) -> None:
        """Press the mouse button on the ``nth`` item with ``label``, and let it go."""
        self.frames(12)  # a dialog takes some frames to appear at its place and size
        x0, y0, x1, y1 = self.rects[label][nth]
        io = imgui.get_io()
        # Not the middle: a row reaches over all columns.
        io.add_mouse_pos_event(min(x0 + 10, (x0 + x1) / 2), (y0 + y1) / 2)
        self.frames(2)
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()

    def click(self, label: str, nth: int = 0) -> None:
        self.press(label, nth)
        self.frames(30)  # not the first half of a double click

    def double_click(self, label: str) -> None:
        self.press(label)
        io = imgui.get_io()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()
        self.frames(4)

    def tab(self, name: str, text: str) -> None:
        self.click(f"{text}###{name}")

    def general(self) -> None:
        self.tab("general", S.TAB_GENERAL)

    def datapoints(self) -> None:
        self.tab("datapoints", S.TAB_DATAPOINTS)

    def tables(self) -> None:
        self.tab("tables", S.TAB_STRING_TABLES)

    def row(self, number: int) -> None:
        self.click(f"{number}##row{number}")

    def choose(self, field: str, entry: str, nth: int = 0) -> None:
        """Choose ``entry`` in the ``nth`` drop-down ``field``."""
        self.click(f"##{field}", nth)
        self.click(
            next(k for k in self.rects if k.startswith(f"{entry}##") and k != entry)
        )

    def labels(self, part: str) -> list[str]:
        return [label for label in self.rects if part in label]

    # -- keyboard

    def key(self, key: imgui.Key, *held: imgui.Key) -> None:
        io = imgui.get_io()
        for modifier in held:
            io.add_key_event(modifier, True)
        io.add_key_event(key, True)
        self.frames()
        io.add_key_event(key, False)
        for modifier in held:
            io.add_key_event(modifier, False)
        self.frames(2)

    def type(self, field: str, text: str) -> None:
        """Type ``text`` in place of what the field shows, and stay in it."""
        self.click(f"##{field}")
        self.key(imgui.Key.a, imgui.Key.mod_ctrl)
        self.key(imgui.Key.delete)
        imgui.get_io().add_input_characters_utf8(text)
        self.frames(3 + len(text))

    def enter(self, field: str, text: str) -> None:
        self.type(field, text)
        self.key(imgui.Key.enter)

    # -- what is asserted

    def contents(self) -> Contents:
        return contents(self.proj, self.node_id)

    def _steps(self) -> int:
        return sum(not step.reverted for step in self.proj.history())

    @contextmanager
    def one_step(self) -> Iterator[None]:
        """What happens inside is one undo step, and undo brings back all of what was there."""
        before = self.contents()
        steps = self._steps()
        yield
        assert self.state.error == ""
        assert self._steps() == steps + 1
        after = self.contents()
        assert after != before
        self.proj.undo()
        assert self.contents() == before
        self.proj.redo()
        assert self.contents() == after
        self.frames(2)

    @contextmanager
    def nothing_changes(self) -> Iterator[None]:
        before = self.contents()
        steps = self._steps()
        yield
        assert self._steps() == steps
        assert self.contents() == before


class _Chosen:
    def __init__(self, window: CarelWindow, paths: list[str]) -> None:
        self._window = window
        self._paths = paths

    def ready(self) -> bool:
        return self._window.files_ready

    def result(self) -> list[str]:
        return self._paths


@contextmanager
def carel_window(
    monkeypatch: pytest.MonkeyPatch, proj: Any, node_id: int
) -> Iterator[CarelWindow]:
    """The window; Import 2CF… gives the first of its ``chosen_files`` (cancel: [])."""
    chosen: list[list[str]] = []
    window = CarelWindow(proj, node_id, chosen)

    def item(real: Callable[..., Any]) -> Callable[..., Any]:
        def drawn(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            window.rects.setdefault(label, []).append((low.x, low.y, high.x, high.y))
            return result

        return drawn

    def text(real: Callable[..., Any]) -> Callable[..., Any]:
        def drawn(shown: str, *args: Any) -> None:
            window.texts.append(shown)
            real(shown, *args)

        return drawn

    for name in _ITEMS:
        monkeypatch.setattr(imgui, name, item(getattr(imgui, name)))
    for name in _TEXTS:
        monkeypatch.setattr(imgui, name, text(getattr(imgui, name)))
    monkeypatch.setattr(
        file_dialogs, "open_file", lambda *_a, **_k: _Chosen(window, chosen.pop(0))
    )
    with imgui_context(1100, 1500):
        # Ctrl is the shortcut key on every system.
        imgui.get_io().config_mac_osx_behaviors = False
        window.frames(3)
        yield window
