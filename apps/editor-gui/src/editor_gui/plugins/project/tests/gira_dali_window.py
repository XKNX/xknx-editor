"""The Gira DALI window drawn headless, with scripted input and a simulated gateway.

Input and output are hooked in imgui itself: it does not matter which module draws the window."""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.theme import status_color
from editor_gui.widgets.tabs import forget_shown_tab_bars
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.app.plugins.project.tests.gira_dali_window import Gateway

from .gira_dali_support import _configured_device, _project_svc

Rect = tuple[float, float, float, float]
# The drop-down of the DALI lines.
LINE = f"{M.DALI_CHANNEL}##gira_line"
# Section, kind, text and whether it can be used.
Shown = tuple[str, str, str, bool]


def _usable() -> bool:
    return not (
        imgui.get_current_context().current_item_flags & imgui.ItemFlags_.disabled
    )


def _tone(color: Any) -> str:
    """Which status a text in ``color`` reports, "" if none."""
    for tone in ("error", "warning", "success"):
        status = status_color(tone)
        if (color.x, color.y, color.z) == (status.x, status.y, status.z):
            return tone
    return ""


@dataclass(frozen=True)
class Item:
    """Something the window drew: the section or tab it is in, its label with the id, and what
    is entered or chosen in it, or the tone of a text."""

    section: str
    kind: str
    label: str
    usable: bool
    value: Any
    rect: Rect

    @property
    def text(self) -> str:
        return self.label.partition("##")[0]


@dataclass
class _Table:
    columns: list[str] = field(default_factory=list[str])
    rows: list[list[list[str]]] = field(default_factory=list[list[list[str]]])
    in_header: bool = False


class GiraWindow:
    """Render the panel with scripted input and execute queued operations on a gateway. Every
    section and tree node is open."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        project: Any = None,
        runner: Any = None,
    ) -> None:
        self.device, self.values = _configured_device()
        service, self.edits = _project_svc(self.device, self.values)
        self.project = project or service
        self.gateway = Gateway()
        self.pending: list[tuple[Any, Callable[[], None], bool]] = []
        # What was queued: the device and its entry in the queue.
        self.queued: list[tuple[Any, QueueItem]] = []
        self.connected = True
        self.run_with(runner or self.queue)
        self.tab = "ecg"
        # What is entered in a field (by its label) or chosen in a drop-down (by its index).
        self.inputs: dict[str, Any] = {}
        # What the last frame showed.
        self.items: list[Item] = []
        self.messages: list[str] = []
        self.headings: list[str] = []
        self.tooltips: list[str] = []
        self._click = ""
        self._skip = 0
        self._hover = ""
        self._ids: list[str] = []
        self._sections = [""]
        self._tables: list[_Table] = []
        self._tables_shown: list[_Table] = []
        self._field_label = ""
        # The entry to choose and the entries passed, while a drop-down is open.
        self._choosing: list[int] | None = None
        self._hook(monkeypatch)

    def run_with(self, runner: Any) -> None:
        """Start with a new panel, whose operations go to ``runner``."""
        plugin: Any = ProjectPlugin.__new__(ProjectPlugin)
        plugin._api = SimpleNamespace(
            project=self.project,
            connection=SimpleNamespace(can_reach_bus=lambda: self.connected),
        )
        plugin._run_gira_dali = runner
        self.plugin = plugin

    # --- what the last frame showed ----------------------------------------------------------

    def shown(self, *sections: str) -> list[Shown]:
        """What can be seen, in the order of the window, of ``sections`` only if any is given."""
        return [
            (i.section, i.kind, i.text, i.usable)
            for i in self.items
            if i.kind != "step" and (not sections or i.section in sections)
        ]

    def find(self, label: str, skip: int = 0) -> Item:
        """The first item ``label`` after ``skip`` others."""
        found = [i for i in self.items if i.label == label]
        assert len(found) > skip, (
            f"{label} is not shown: {[i.label for i in self.items]}"
        )
        return found[skip]

    def offers(self, label: str) -> bool:
        return any(i.label == label for i in self.items)

    def usable(self, label: str, skip: int = 0) -> bool:
        """Of a control: the text that tells what runs can be the same as that of its button."""
        found = [i for i in self.items if i.label == label and i.kind != "text"]
        assert len(found) > skip, f"no control {label}"
        return found[skip].usable

    def value(self, label: str) -> Any:
        """What is entered in a field, chosen in a drop-down or ticked."""
        return self.find(label).value

    def tone(self, text: str) -> str:
        """ "error", "warning", "success", or "" for a text in no such color."""
        return self.find(text).value

    def columns(self, column: str) -> list[str]:
        """The headings of the table with the column ``column``."""
        return next((t.columns for t in self._tables_shown if column in t.columns), [])

    def rows(self, column: str) -> list[list[str]]:
        """The texts of the table with the column ``column``, row by row."""
        table = next((t for t in self._tables_shown if column in t.columns), _Table())
        return [[", ".join(cell) for cell in row] for row in table.rows]

    # --- imgui -------------------------------------------------------------------------------

    def _hook(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name, hook in {
            "push_id": self._push_id,
            "pop_id": self._pop_id,
            "button": self._button,
            "checkbox": self._checkbox,
            "radio_button": self._radio_button,
            "selectable": self._selectable,
            "input_text": self._input_text,
            "input_int": functools.partial(self._input, "number"),
            "input_int3": functools.partial(self._input, "numbers"),
            "input_int4": functools.partial(self._input, "numbers"),
            "begin_combo": self._begin_combo,
            "end_combo": self._end_combo,
            "begin_tab_bar": self._begin_tab_bar,
            "end_tab_bar": self._end_tab_bar,
            "begin_tab_item": self._begin_tab_item,
            "end_tab_item": self._end_tab_item,
            "separator_text": self._separator_text,
            "collapsing_header": self._collapsing_header,
            "tree_node_ex": self._tree_node,
            "begin_child": self._begin_child,
            "end_child": self._end_section,
            "begin_popup_modal": self._begin_popup_modal,
            "end_popup": self._end_section,
            "begin_table": self._begin_table,
            "end_table": self._end_table,
            "table_setup_column": self._table_setup_column,
            "table_next_row": self._table_next_row,
            "table_next_column": self._table_next_column,
            "text": self._text,
            "text_unformatted": self._text,
            "text_disabled": self._text,
            "text_wrapped": self._text,
            "text_colored": self._text_colored,
            "is_item_hovered": self._is_item_hovered,
            "set_tooltip": self._set_tooltip,
            "set_item_tooltip": self._set_item_tooltip,
        }.items():
            monkeypatch.setattr(
                imgui, name, functools.partial(hook, getattr(imgui, name))
            )

    def _note(self, kind: str, label: str, usable: bool, value: Any = None) -> None:
        low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
        rect = (low.x, low.y, high.x, high.y)
        item = Item(self._sections[-1], kind, label, usable, value, rect)
        self.items.append(item)
        if kind in ("text", "row") and self._tables:
            table = self._tables[-1]
            if table.rows and table.rows[-1] and not table.in_header:
                table.rows[-1][-1].append(item.text)

    def _pressed(self, label: str, usable: bool, _pressed: bool) -> bool:
        """Whether ``label`` is clicked in this frame."""
        if label != self._click or not usable:
            return False
        if self._skip:
            self._skip -= 1
            return False
        self._click = ""
        return True

    def _entered(
        self, label: str, usable: bool, current: Any, _entered: tuple[bool, Any]
    ) -> tuple[bool, Any]:
        """What is entered into the field ``label`` in this frame."""
        if not usable:
            return False, current
        new = self.inputs.pop(label, current)
        return new != current, new

    def _push_id(self, real: Any, key: Any) -> None:
        self._ids.append(str(key))
        real(key)

    def _pop_id(self, real: Any) -> None:
        self._ids.pop()
        real()

    def _button(self, real: Any, label: str, *args: Any) -> bool:
        usable = _usable()
        pressed = real(label, *args)
        if label in ("+", "-"):  # of a number field
            self._note("step", self._ids[-1] + label, usable)
            return pressed
        self._note("button", label, usable)
        return self._pressed(label, usable, pressed)

    def _checkbox(self, real: Any, label: str, value: bool) -> tuple[bool, bool]:
        usable = _usable()
        pressed = real(label, value)[0]
        self._note("checkbox", label, usable, value)
        pressed = self._pressed(label, usable, pressed)
        return pressed, value != pressed

    def _radio_button(self, real: Any, label: str, active: bool) -> bool:
        usable = _usable()
        pressed = real(label, active)
        self._note("radio", label, usable, active)
        return self._pressed(label, usable, pressed)

    def _selectable(
        self, real: Any, label: str, selected: bool = False, *args: Any
    ) -> tuple[bool, bool]:
        if self._choosing is not None:
            self._choosing[1] += 1
            return self._choosing[0] == self._choosing[1] - 1, selected
        usable = _usable()
        pressed = real(label, selected, *args)[0]
        self._note("row", label, usable, selected)
        return self._pressed(label, usable, pressed), selected

    def _input(
        self, kind: str, real: Any, label: str, value: Any, *args: Any
    ) -> tuple[bool, Any]:
        usable = _usable()
        entered = real(label, value, *args)
        self._note(kind, label, usable, value)
        return self._entered(label, usable, value, entered)

    def _input_text(
        self, real: Any, label: str, value: str, *args: Any
    ) -> tuple[bool, str]:
        if label != "##number":
            return self._input("field", real, label, value, *args)
        # A number field: its label is its id, and is drawn beside it.
        usable = _usable()
        entered = real(label, value, *args)
        label = self._ids[-1]
        self._note("number", label, usable, value)
        self._field_label = label.partition("##")[0]
        changed, new = self._entered(label, usable, value, entered)
        return changed, str(new)

    def _begin_combo(self, real: Any, label: str, preview: str, *args: Any) -> bool:
        usable = _usable()
        opened = real(label, preview, *args)
        self._note("drop-down", label, usable, preview)
        if usable and label in self.inputs:
            self._choosing = [self.inputs.pop(label), 0]
            return True
        return opened

    def _end_combo(self, real: Any) -> None:
        if self._choosing is None:
            real()
        self._choosing = None

    def _begin_tab_bar(self, _real: Any, _label: str, *_: Any) -> bool:
        return True

    def _end_tab_bar(self, _real: Any) -> None:
        pass

    def _tab_chosen(self, _real: Any, _label: str, chosen: bool) -> bool:
        return chosen

    def _begin_tab_item(self, real: Any, label: str) -> tuple[bool, bool | None]:
        usable = _usable()
        chosen = self._tab_chosen(
            real, label, label.endswith("###gira_test_" + self.tab)
        )
        self._note("tab", label, usable, chosen)
        if chosen:
            self._sections.append(f"{self._sections[-1]}: {label.partition('##')[0]}")
        return chosen, None

    def _end_tab_item(self, _real: Any) -> None:
        self._sections.pop()

    def _separator_text(self, real: Any, label: str) -> None:
        self._sections[-1] = label
        self.headings.append(label)
        real(label)

    def _collapsing_header(self, real: Any, label: str, *args: Any) -> bool:
        imgui.set_next_item_open(True)
        opened = real(label, *args)
        # The title is the id of the header, and is drawn over it.
        self._sections[-1] = self._ids[-1]
        return opened

    def _tree_node(self, real: Any, label: str, *args: Any) -> bool:
        usable = _usable()
        imgui.set_next_item_open(True)
        opened = real(label, *args)
        self._note("tree node", label, usable)
        return opened

    def _begin_child(self, real: Any, *args: Any, **kwargs: Any) -> bool:
        self._sections.append(self._sections[-1])
        return real(*args, **kwargs)

    def _begin_popup_modal(self, real: Any, title: str, *args: Any) -> Any:
        opened = real(title, *args)
        if opened[0]:
            self._sections.append(title)
        return opened

    def _end_section(self, real: Any) -> None:
        self._sections.pop()
        real()

    def _begin_table(self, real: Any, *args: Any) -> bool:
        opened = real(*args)
        if opened:
            self._tables.append(_Table())
            self._tables_shown.append(self._tables[-1])
        return opened

    def _end_table(self, real: Any) -> None:
        self._tables.pop()
        real()

    def _table_setup_column(self, real: Any, label: str, *args: Any) -> None:
        self._tables[-1].columns.append(label)
        real(label, *args)

    def _table_next_row(self, real: Any, flags: int = 0, *args: Any) -> None:
        table = self._tables[-1]
        table.in_header = bool(flags & imgui.TableRowFlags_.headers)
        if not table.in_header:
            table.rows.append([])
        real(flags, *args)

    def _table_next_column(self, real: Any) -> bool:
        self._tables[-1].rows[-1].append([])
        return real()

    def _text(self, real: Any, text: str, color: Any = None) -> None:
        real(text)
        label, self._field_label = self._field_label, ""
        if text == label:
            return
        self.messages.append(text)
        shown = color or imgui.get_style_color_vec4(imgui.Col_.text)
        self._note("text", text, _usable(), _tone(shown))

    def _text_colored(self, real: Any, color: Any, text: str) -> None:
        self._text(functools.partial(real, color), text, color)

    def _is_item_hovered(self, real: Any, *args: Any) -> bool:
        last = self.items[-1].text if self.items else ""
        return bool(self._hover and last == self._hover) or real(*args)

    def _set_tooltip(self, _real: Any, text: str) -> None:
        self.tooltips.append(text)

    def _set_item_tooltip(self, _real: Any, text: str) -> None:
        if imgui.is_item_hovered():
            self.tooltips.append(text)

    # --- the operations ----------------------------------------------------------------------

    def queue(
        self, device: Any, op: Any, text: str, ended: Callable[[], None], writes: bool
    ) -> QueueItem:
        self.pending.append((op, ended, writes))
        item = QueueItem(device.node_id, device.individual_address, device.name, None)
        self.queued.append((device, item))
        return item

    def end(self, state: OperationState, message: str | None = None) -> None:
        """End the queued operation as the queue does, without running it."""
        ((_, ended, _),) = self.pending
        self.pending.clear()
        item = self.queued[-1][1]
        item.message = message
        ended()
        item.state = state

    async def execute(self, *, writes: bool) -> None:
        ((op, ended, actual),) = self.pending
        self.pending.clear()
        assert actual == writes
        item = self.queued[-1][1]
        state = OperationState.FAILED
        try:
            await op(self.gateway)
            state = OperationState.FINISHED
        except asyncio.CancelledError:
            state = OperationState.CANCELED
            raise
        except Exception as exc:
            item.message = str(exc)
            raise
        finally:
            ended()
            item.state = state

    def frame(
        self,
        click: str = "",
        *,
        connected: bool = True,
        skip: int = 0,
        shown: bool = True,
        hover: str = "",
    ) -> None:
        """Draw one frame. ``click`` is the label of what is clicked, after ``skip`` others with
        the same label; ``shown`` whether the tab is open; ``hover`` the text the mouse is over."""
        self.connected = connected
        self._click = click
        self._skip = skip
        self._hover = hover
        for noted in (
            self.items,
            self.messages,
            self.headings,
            self.tooltips,
            self._tables_shown,
        ):
            noted.clear()
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(1300, 1700))
        imgui.begin("DALI")
        if shown:
            self._sections = [""]
            self.plugin._render_gira_dali_tab(self.device)
        imgui.end()
        imgui.end_frame()
        self.plugin._end_gira_dali_frame()

    async def scan(self) -> None:
        """Read the DALI line from the gateway and show it."""
        self.frame(M.SIEMENS_DALI_SCAN_BUS)
        await self.execute(writes=False)
        self.frame()

    @property
    def clicked(self) -> bool:
        """Whether what the last frame was to click was there and enabled."""
        return not self._click


@contextmanager
def imgui_screen() -> Iterator[None]:
    """An imgui context to draw in without a screen."""
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename(None)
    io.display_size = imgui.ImVec2(1400, 1800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        yield
    finally:
        imgui.destroy_context(ctx)
        forget_shown_tab_bars()


@pytest.fixture(name="window")
def gira_window(monkeypatch: pytest.MonkeyPatch) -> Iterator[GiraWindow]:
    with imgui_screen():
        yield GiraWindow(monkeypatch)
