"""Another project opened while a menu or the file dialog of the Health panel is open: the menu
is about a finding of the project before, and the file gets what the list showed when "Export…"
was clicked."""

from __future__ import annotations

import csv
from collections.abc import Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.health import HealthPlugin
from editor_gui.plugins.health.strings import S
from editor_gui.plugins.health.ui import HealthPanel
from editor_gui.plugins.project.tests.application_change_support import _setup
from xknxeditor.app.csv_file import separator
from xknxeditor.app.plugins.base import API_VERSION, PluginAPI
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.health.messages import S as M
from xknxeditor.app.plugins.health.service import CHECK_NO_VALUE_SOURCE
from xknxeditor.app.plugins.logger.service import LogService

# pyright: reportPrivateUsage=false


class Editor:
    """The Health panel with project A open. In A and B the same id is a group address without a
    value source, only the names differ."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        catalog, self.project, _ = _setup(folder)
        receiver = next(
            co
            for co in self.project.devices[0].get_visible_com_objects()
            if not co.flags.transmit
        )
        ga_id = self.project.create_group_address("1/1/1", "A light", "1.001")
        assert ga_id is not None and receiver.db_id is not None
        self.ga_id = ga_id
        assert self.project.link_com_object_to_ga(receiver.db_id, ga_id) is not None
        for letter in "AB":
            self.project.save_as(folder / f"{letter}.xknx")
            self.project.rename_group_address(ga_id, f"{letter} light")
        self.open("A")
        self.plugin = HealthPlugin(
            PluginAPI(
                api_version=API_VERSION,
                project=self.project,
                catalog=catalog,
                connection=ConnectionService(),
                log=LogService(),
            )
        )

    @property
    def panel(self) -> HealthPanel:
        return self.plugin._panel

    def open(self, letter: str) -> None:
        self.project.open(self.folder / f"{letter}.xknx")

    def marked(self) -> bool:
        return any(
            g.has_another_program_sender
            for g in self.project.group_addresses
            if g.id == self.ga_id
        )

    def frames(self, count: int = 2) -> None:
        for _ in range(count):
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(700, 600))
            imgui.begin("Health")
            self.panel.render()
            imgui.end()
            imgui.end_frame()


@pytest.fixture
def editor(tmp_path: Path) -> Iterator[Editor]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    made = Editor(tmp_path)
    yield made
    made.project.close()
    imgui.destroy_context(context)


def _popup_open() -> bool:
    return bool(imgui.get_current_context().open_popup_stack)


def _open_menu(editor: Editor, popup: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Open the first context menu whose id starts with ``popup``, as a right click does."""
    real = imgui.begin_popup_context_item
    asked = [popup]

    def begin_popup_context_item(str_id: str, *args: int) -> bool:
        if asked and str_id.startswith(popup):
            asked.clear()
            imgui.open_popup(str_id)
        return real(str_id, *args)

    with monkeypatch.context() as patch:
        patch.setattr(imgui, "begin_popup_context_item", begin_popup_context_item)
        editor.frames()
    assert not asked and _popup_open()


def _click(editor: Editor, item: str, monkeypatch: pytest.MonkeyPatch) -> bool:
    """Click the menu item ``item``; whether a menu showed it."""
    real = imgui.menu_item_simple
    shown: list[str] = []

    def menu_item_simple(label: str) -> bool:
        clicked = real(label)
        if label == item and not shown:
            shown.append(label)
            imgui.close_current_popup()
            return True
        return clicked

    with monkeypatch.context() as patch:
        patch.setattr(imgui, "menu_item_simple", menu_item_simple)
        editor.frames()
    return bool(shown)


_MENUS = pytest.mark.parametrize(
    ("popup", "item"),
    [
        (f"##health_group_menu_{CHECK_NO_VALUE_SOURCE}", "HEALTH_MARK_ALL_WRITTEN"),
        (f"##health_row_menu{CHECK_NO_VALUE_SOURCE}_", "HEALTH_MARK_WRITTEN"),
    ],
    ids=["group", "row"],
)


@_MENUS
def test_an_open_menu_does_not_mark_addresses_of_the_project_opened_meanwhile(
    editor: Editor, popup: str, item: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor.frames()
    _open_menu(editor, popup, monkeypatch)
    editor.open("B")
    assert not _click(editor, getattr(S, item), monkeypatch)
    assert not editor.marked()
    assert not _popup_open()


@_MENUS
def test_an_open_menu_stays_after_save_as(
    editor: Editor, popup: str, item: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor.frames()
    _open_menu(editor, popup, monkeypatch)
    editor.project.save_as(editor.folder / "copy.xknx")
    assert _click(editor, getattr(S, item), monkeypatch)
    assert editor.marked()


@pytest.mark.parametrize("closed", [False, True], ids=["other project", "closed"])
def test_an_export_has_the_names_of_the_project_it_was_asked_for_in(
    editor: Editor, closed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = editor.folder / "health.csv"
    answered: list[bool] = []

    class _Dialog:
        def ready(self, _timeout: int = 0) -> bool:
            return bool(answered)

        def kill(self) -> bool:
            return True

        def result(self) -> str:
            return str(target)

    monkeypatch.setattr(file_dialogs, "save_file", lambda *_a, **_k: _Dialog())
    panel = editor.panel
    panel.export(panel.visible(editor.plugin.service.findings()))
    editor.frames()
    if closed:
        editor.project.close()
    else:
        editor.open("B")
    answered.append(True)
    editor.frames()
    rows = list(
        csv.DictReader(
            target.read_text(encoding="utf-8-sig").splitlines(), delimiter=separator()
        )
    )
    names = {row[M.EXPORT_GROUP_ADDRESS] for row in rows}
    assert "1/1/1 A light" in names
    assert names <= {"", "1/1/1 A light"}
    # The device's name is resolved too.
    assert any(row[M.EXPORT_DEVICE] for row in rows)
