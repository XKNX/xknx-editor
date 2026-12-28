"""Drives the Dali Control e64 Pro window of a real project with a real mouse and keyboard: a click
only counts where imgui accepts it, not on a disabled button or behind a dialog."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import e64pro as ui
from editor_gui.plugins.project.ui import e64pro_bus, e64pro_colour, e64pro_report
from editor_gui.plugins.project.ui.plugin_params_panel import PluginParamsPanel
from xknxeditor.app.device import Device
from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro as dca
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.app.plugins.project.service import ProjectService

Rect = tuple[float, float, float, float]
# (where, attribute, before, after); None where the element or the attribute is not there.
Change = tuple[str, str, str | None, str | None]


def changes(before: bytes, after: bytes) -> set[Change]:
    """Every attribute that differs, but for the marks that a slot has to be programmed."""

    def flat(data: bytes) -> dict[tuple[str, str], str]:
        found: dict[tuple[str, str], str] = {}

        def visit(element: ET.Element, path: str) -> None:
            found[path, ""] = str(element.tag)
            for name, value in element.attrib.items():
                found[path, name] = value
            for number, child in enumerate(element):
                visit(child, f"{path}/{child.get('index', f'#{number}')}")

        for section in dca.document(data):
            visit(section, str(section.tag))
        return found

    old, new = flat(before), flat(after)
    return {
        (*key, old.get(key), new.get(key))
        for key in old.keys() | new.keys()
        if old.get(key) != new.get(key) and key[1] != "isDirty"
    }


def dirty(data: bytes) -> set[str]:
    """The slots marked as not programmed yet."""
    root = dca.document(data)
    return {
        f"{section}/{slot.get('index')}"
        for section in dca.SLOTS
        for slot in root.findall(section + "/*")
        if slot.get("isDirty") == "True"
    }


class FileDialogs:
    """The file dialogs the window opened. They stay open until ``answer`` is called."""

    def __init__(self) -> None:
        self.opened: list[tuple[str, str]] = []
        # The files told as written, which the browser UI downloads then.
        self.written: list[str] = []
        self._ready = False
        self._result: Any = None

    def open_file(self, title: str, **_options: Any) -> Any:
        return self._show(title, "", [])

    def save_file(self, title: str, *, default_path: str, **_options: Any) -> Any:
        return self._show(title, default_path, "")

    def _show(self, title: str, path: str, canceled: Any) -> Any:
        self.opened.append((title, path))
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


class E64Window:
    """The Plugin Config panel for one gateway at a time, as the device editor shows it."""

    def __init__(
        self,
        project: ProjectService,
        monkeypatch: pytest.MonkeyPatch,
        runner: Any = None,
    ) -> None:
        self.project = project
        self.shown = 0
        self.view = "scenes"
        self.dialogs = FileDialogs()
        # What was queued: the operation, what to call when it ended, whether it writes.
        self.queued: list[tuple[Any, Callable[[], None], bool]] = []
        self.items: list[QueueItem] = []
        # What the user sets in a drop-down, slider or colour picker in the next frame.
        self._choose: tuple[str, int, Any] | None = None
        # What these showed in the last frame, by label.
        self.values: dict[str, list[Any]] = {}
        self.texts: list[str] = []
        self._rects: dict[str, list[Rect]] = {}
        self.panel = PluginParamsPanel(
            _on_edit=lambda *_: pytest.fail("unexpected edit"),
            _mapping_for=lambda _: SimpleNamespace(
                blob_reader="dali_backup", provider="", title="e64"
            ),
            _generation=lambda: project.generation,
            _e64_write=project.edit_e64pro,
            _e64_project=project,
            _e64_run=runner or self._queue,
        )
        for module in (ui, e64pro_report):
            monkeypatch.setattr(module, "file_dialogs", self.dialogs)
        tab_item = imgui.begin_tab_item

        def begin_tab_item(label: str) -> Any:
            chosen = label.endswith(f"##{self.view}")
            return tab_item(
                label, flags=imgui.TabItemFlags_.set_selected if chosen else 0
            )

        monkeypatch.setattr(imgui, "begin_tab_item", begin_tab_item)
        for name in (
            *("button", "selectable", "arrow_button"),
            *("input_text", "input_text_with_hint", "input_int"),
        ):
            monkeypatch.setattr(imgui, name, self._recorded(getattr(imgui, name)))
        number_field = e64pro_bus.number_field

        def number(label: str, *args: Any) -> Any:
            result = number_field(label, *args)
            # The text field in it: the range may be drawn last.
            self._rects.setdefault(label, []).append(self._rects["##number"][-1])
            return result

        monkeypatch.setattr(e64pro_bus, "number_field", number)
        for name in ("checkbox", "x_button"):
            monkeypatch.setattr(ui, name, self._recorded(getattr(ui, name)))
        for name in ("text_wrapped", "text_unformatted", "text_disabled"):
            monkeypatch.setattr(imgui, name, self._text(getattr(imgui, name)))
        monkeypatch.setattr(ui, "combo", self._combo)
        monkeypatch.setattr(ui, "collapsing_header", lambda *_: True)
        for name in ("slider_int", "drag_float", "color_picker3"):
            monkeypatch.setattr(e64pro_colour.imgui, name, self._field)
        assert e64pro_bus.pick is ui.pick

    # --- what is drawn ---

    def _recorded(self, widget: Any) -> Any:
        def call(label: str, *args: Any, **kwargs: Any) -> Any:
            result = widget(label, *args, **kwargs)
            a, b = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self._rects.setdefault(label.split("##revision")[0], []).append(
                (a.x, a.y, b.x, b.y)
            )
            return result

        return call

    def _text(self, widget: Any) -> Any:
        def call(text: str) -> None:
            self.texts.append(text)
            widget(text)

        return call

    def _field(self, label: str, value: Any, *_: Any, **__: Any) -> tuple[bool, Any]:
        """A drop-down, slider or picker: it shows ``value`` and takes what the test chose."""
        imgui.dummy(imgui.ImVec2(1, 1))
        shown = self.values.setdefault(label, [])
        shown.append(value)
        flags = imgui.get_current_context().current_item_flags
        if (
            self._choose is None
            or self._choose[:2] != (label, len(shown) - 1)
            or flags & imgui.ItemFlags_.disabled
        ):
            return False, value
        chosen, self._choose = self._choose[2], None
        return True, chosen

    def _combo(self, label: str, current: int, options: list[str]) -> tuple[bool, int]:
        changed, chosen = self._field(label, options[current])
        return (True, options.index(chosen)) if changed else (False, current)

    # --- the project ---

    @property
    def device(self) -> Device:
        return self.project.devices[self.shown]

    @property
    def data(self) -> bytes:
        saved = self.project.device_binary_data(self.device, dca.BACKUP_NAME)
        assert saved is not None
        return saved

    # --- what the user does ---

    def frame(self) -> list[str]:
        """Draw one frame; the texts it shows."""
        self.texts = []
        self.values = {}
        self._rects = {}
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.get_io().display_size)
        imgui.begin("DCA")
        self.panel.render(self.device)
        imgui.end()
        imgui.end_frame()
        return self.texts

    def settle(self) -> list[str]:
        """Draw until everything is where it stays; a dialog shows once its size settled."""
        for _ in range(12):
            self.frame()
        return self.texts

    def show(self, view: str) -> list[str]:
        self.view = view
        return self.settle()

    def choose(self, label: str, value: Any, nth: int = 0) -> bool:
        """Set the ``nth`` drop-down, slider or picker of this label. Whether it took it."""
        self._choose = (label, nth, value)
        self.frame()
        taken, self._choose = self._choose is None, None
        self.frame()
        return taken

    def drawn(self, label: str) -> int:
        return len(self._rects.get(label, []))

    def click(self, label: str, nth: int = 0) -> list[str]:
        self.settle()
        x0, y0, _, y1 = self._rects[label][nth]
        # At the left: a field's rectangle takes in the label beside it.
        return self.click_at(x0 + 8, (y0 + y1) / 2)

    def click_at(self, x: float, y: float) -> list[str]:
        io = imgui.get_io()
        io.add_mouse_pos_event(x, y)
        self.frame()
        io.add_mouse_button_event(0, True)
        self.frame()
        io.add_mouse_button_event(0, False)
        self.frame()
        return self.frame()

    def key(self, key: imgui.Key) -> list[str]:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frame()
        return self.frame()

    def type(self, label: str, text: str, nth: int = 0) -> None:
        """Replace the text of a field, which keeps the keyboard focus."""
        self.click(label, nth)
        io = imgui.get_io()
        io.add_key_event(imgui.Key.mod_ctrl, True)
        self.key(imgui.Key.a)
        io.add_key_event(imgui.Key.mod_ctrl, False)
        self.key(imgui.Key.delete)
        io.add_input_characters_utf8(text)
        self.frame()
        self.frame()

    def enter(self, label: str, text: str, nth: int = 0) -> list[str]:
        self.type(label, text, nth)
        self.key(imgui.Key.enter)
        return self.frame()

    # --- the queue ---

    def _queue(
        self,
        device: Device,
        op: Any,
        channel: int,
        text: str,
        ended: Callable[[], None],
        writes: bool,
    ) -> QueueItem:
        assert channel == 0 and text
        item = QueueItem(device.node_id, device.individual_address, device.name, None)
        self.queued.append((op, ended, writes))
        self.items.append(item)
        return item

    def end(self, state: OperationState, message: str | None = None) -> None:
        """End the queued operation as the queue does, without running it."""
        ((_, ended, _),) = self.queued
        self.queued.clear()
        self.items[-1].message = message
        ended()
        self.items[-1].state = state

    def execute(self, gateway: Any) -> None:
        """Run the queued operation as the queue does."""
        ((op, _, _),) = self.queued
        state, message = OperationState.FINISHED, None
        try:
            asyncio.run(op(gateway))
        except asyncio.CancelledError:
            state = OperationState.CANCELED
        except Exception as exc:
            state, message = OperationState.FAILED, str(exc)
        self.end(state, message)


@contextmanager
def imgui_screen() -> Iterator[None]:
    """An imgui context to draw in without a screen."""
    context = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename(None)
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard  # as the app does
    io.display_size = imgui.ImVec2(1900, 1800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    # Ctrl+A selects all on every system.
    io.config_mac_osx_behaviors = False
    try:
        yield
    finally:
        imgui.destroy_context(context)


def undone(window: E64Window, before: bytes) -> bool:
    """Whether one undo takes back everything since ``before``."""
    assert window.project.history()[0].display_text in (
        S.E64_HISTORY_EDIT,
        S.E64_HISTORY_IMPORT,
    )
    window.project.undo()
    return window.data == before
