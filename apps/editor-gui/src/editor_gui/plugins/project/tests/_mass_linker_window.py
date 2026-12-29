"""The Mass Linker as a user drives it: a real project behind it, the mouse and keyboard in front.

Nothing of the panel is called or set directly. A click goes to the middle of the item with that
label, so a disabled button or an entry that is not shown cannot be clicked, and the tables are
read as they are drawn."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import mass_linker
from xknxeditor.app.device import ComObject
from xknxeditor.app.plugins.project.service import ProjectService

type Row = tuple[str, ...]


class MassLinkerWindow:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, project: ProjectService):
        self.project = project
        self.selected: int | None = None  # the device selected in the tree
        self.calls = 0  # how often Link All reached the project
        self.width = 1500.0
        plugin = ProjectPlugin.__new__(ProjectPlugin)
        log = SimpleNamespace(info=lambda *_a, **_k: None)
        plugin._api = SimpleNamespace(project=project, log=log)  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]

        def counted(link: Callable[..., Any]) -> Callable[..., Any]:
            def run(*request: Any) -> Any:
                self.calls += 1
                return link(*request)

            return run

        # Wired as in ProjectPlugin.
        self.panel = mass_linker.MassLinkerPanel(
            get_devices=lambda: project.devices,
            get_range_tree=project.get_group_range_tree,
            is_open=lambda: project.is_open,
            on_link_ga_co=counted(plugin.mass_link_group_addresses),
            on_link_co_co=counted(plugin.mass_link_objects),
            get_selected_node_id=lambda: self.selected,
            group_style=lambda: project.group_address_style,
            get_links_for_co=project.get_links_for_com_object,
            get_session=lambda: project.download_generation,
            is_loading=lambda: project.loading,
        )
        # What the last frame showed.
        self.texts: list[str] = []
        self._places: dict[str, tuple[float, float]] = {}
        self._table: list[list[str]] | None = None
        self._rows: list[Row] = []
        self._record(monkeypatch)

    def _record(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def place(label: str) -> None:
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self._places[label] = (low.x + high.x) / 2, (low.y + high.y) / 2

        def show(text: str) -> None:
            self.texts.append(text)
            if self._table:
                self._table[-1].append(text)

        def patch(name: str, after: Callable[..., None], module: Any = imgui) -> None:
            real = getattr(module, name)

            def call(*args: Any, **kwargs: Any) -> Any:
                result = real(*args, **kwargs)
                after(*args, result=result)
                return result

            monkeypatch.setattr(module, name, call)

        for name in ("button", "begin_tab_item", "selectable", "checkbox"):
            patch(name, lambda label, *_args, result: place(label))
        for name in ("text_unformatted", "text_disabled", "text_wrapped"):
            patch(name, lambda text, result: show(text))
        patch("text_colored", lambda _color, text, result: show(text))
        # Not in its middle, as the label beside it counts as part of it.
        real_input = imgui.input_text

        def input_text(label: str, value: str) -> tuple[bool, str]:
            at = imgui.get_cursor_screen_pos()
            result = real_input(label, value)
            self._places[label] = at.x + 10, at.y + imgui.get_frame_height() / 2
            return result

        monkeypatch.setattr(imgui, "input_text", input_text)

        def field(
            label: str, hint: str, value: str, *_args: Any, result: Any, **_kwargs: Any
        ) -> None:
            place(label)
            show(result[1] or hint)
            # By the cell too, as the id of a field says nothing about its row.
            if self._table:
                place(f"{len(self._table) - 2}:{len(self._table[-1])}")

        patch("input_text_with_hint", field)

        real_combo = mass_linker.begin_combo

        def begin_combo(label: str, preview: str, *args: Any) -> bool:
            cell = f"{len(self._table) - 2}:target" if self._table else label
            # Placed before it is drawn: an open one makes its popup the current window.
            at = imgui.get_cursor_screen_pos()
            self._places[cell] = at.x + 10, at.y + imgui.get_frame_height() / 2
            show(preview)
            table, self._table = self._table, None  # its entries are no cells
            opened = real_combo(label, preview, *args)
            self._open_table = table
            if not opened:
                self._table = table
            return opened

        real_end = mass_linker.end_combo

        def end_combo() -> None:
            real_end()
            self._table = self._open_table

        monkeypatch.setattr(mass_linker, "begin_combo", begin_combo)
        monkeypatch.setattr(mass_linker, "end_combo", end_combo)

        real_table = mass_linker.begin_data_table

        def begin_data_table(*args: Any, **kwargs: Any) -> bool:
            shown = real_table(*args, **kwargs)
            self._table = [] if shown else None
            return shown

        def end_table(*, result: None) -> None:
            # Without the headers, which are the first row.
            self._rows = [tuple(row) for row in (self._table or [])[1:]]
            self._table = None

        def next_row(*_args: Any, result: None) -> None:
            if self._table is not None:
                self._table.append([])

        monkeypatch.setattr(mass_linker, "begin_data_table", begin_data_table)
        patch("end_table", end_table)
        patch("table_next_row", next_row)

    def frame(self, count: int = 1) -> None:
        for _ in range(count):
            self.texts, self._places, self._rows = [], {}, []
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(self.width, 1100))
            imgui.begin("Mass Linker")
            self.panel.render()
            imgui.end()
            imgui.end_frame()

    # -- what the user does --------------------------------------------------

    def click(self, label: str) -> None:
        """Click the item with this label (its text before ``##`` is enough)."""
        self.frame(2)
        found = [
            at
            for name, at in self._places.items()
            if label in (name, name.partition("##")[0])
        ]
        assert len(found) == 1, f"{label!r}: {len(found)} of {sorted(self._places)}"
        io = imgui.get_io()
        io.add_mouse_pos_event(*found[0])
        self.frame()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frame()
        self.frame(2)

    def enter(self, label: str, text: str) -> None:
        """Replace the text of a field."""
        self.start_typing(label, text)
        self.key(imgui.Key.enter)

    def start_typing(self, label: str, text: str) -> None:
        self.click(label)
        io = imgui.get_io()
        # On a Mac imgui takes Cmd for Ctrl.
        mac = io.config_mac_osx_behaviors
        modifier = imgui.Key.mod_super if mac else imgui.Key.mod_ctrl
        io.add_key_event(modifier, True)
        self.key(imgui.Key.a)
        io.add_key_event(modifier, False)
        self.frame()
        if text:
            io.add_input_characters_utf8(text)
            self.frame(2)
        else:
            self.key(imgui.Key.delete)

    def key(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frame(2)

    def add_device(self, node_id: int) -> None:
        self.selected = node_id
        self.click(S.ML_ADD_DEVICE)

    def pick(self, row: int, entry: str) -> None:
        """Choose the target of a row in its drop-down."""
        self.click(f"{row}:target")
        self.click(entry)

    def link_all(self, count: int) -> list[str]:
        """Click Link All, which says how many it links; the texts of the result, closed."""
        self.click(S.ML_LINK_ALL.format(count=count))
        # The dialog comes after the panel, its texts last.
        texts = self.texts[-1 - len(self.panel._result_errors) :]  # pyright: ignore[reportPrivateUsage]
        self.click(S.ML_OK)
        return texts

    # -- what the user sees --------------------------------------------------

    def place(self, label: str) -> tuple[float, float]:
        """Where the item with this label is."""
        self.frame(2)
        return self._places[label]

    def rows(self) -> list[Row]:
        """The cells of the table shown."""
        self.frame(2)
        return self._rows

    def shows(self, text: str) -> bool:
        self.frame(2)
        return text in self.texts

    # -- the project ---------------------------------------------------------

    def links(self) -> dict[tuple[str, int], list[str]]:
        """The group addresses of every linked object, by its device's name and its number; the
        one it sends on has a star."""
        text = {ga.id: ga.address for ga in self.project.group_addresses}
        return {
            (device.name, co.number): [
                text[link.group_address_id] + "*" * link.is_sending for link in links
            ]
            for device in self.project.devices
            for co in device.get_visible_com_objects()
            if (links := self.project.get_links_for_com_object(_id(co)))
        }


def _id(co: ComObject) -> int:
    assert co.db_id is not None
    return co.db_id
