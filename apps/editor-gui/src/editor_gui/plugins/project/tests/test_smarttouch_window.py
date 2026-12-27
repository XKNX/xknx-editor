"""The SmartTouch window used with the mouse and the keyboard: what it asks before links go, what
it does when another device, project or panel is there meanwhile, its files, and what it refuses."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.smarttouch_window import Window, window_open
from editor_gui.plugins.project.ui import smarttouch as ui
from editor_gui.plugins.project.ui.refused_edit import refused_since
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.smarttouch_panel_support import FileDialog
from xknxeditor.app.plugins.project.tests.smarttouch_support import project_with
from xknxeditor.app.plugins.project.tests.smarttouch_window import (
    GROUND,
    KITCHEN,
    KITCHEN_PAGE,
    LIGHT,
    PAGE,
    clock_ref,
    furnish,
    link_all,
    links,
    outcome,
    window_app,
)
from xknxeditor.vendor.smarttouch import ROOT


@pytest.fixture
def panels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """A project with two equal, linked panels: (project, the one shown, the other one)."""
    app = window_app()
    project, node_id = project_with(tmp_path, monkeypatch, app)
    other = project.add_device("P-1", "HP-1", "SmartTouch", app)
    assert other is not None
    for middle, node in enumerate((node_id, other)):
        furnish(project, node)
        link_all(project, node, middle)
    yield project, node_id, other
    project.close()


@pytest.fixture
def window(panels: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[Window]:
    with window_open(monkeypatch, panels[0], panels[1]) as opened:
        yield opened


def _delete_light(window: Window) -> None:
    window.click(f"##control{LIGHT}", S.SMARTTOUCH_DELETE_BUTTON)


def _shown(state: dict[str, Any]) -> dict[str, Any]:
    """``state`` without which values are stored: one that is its default may be or not."""
    return {key: value for key, value in state.items() if key != "stored"}


# -- links a change removes ------------------------------------------------------------------


@pytest.mark.parametrize("escape", [False, True])
def test_a_change_that_removes_links_names_them_and_can_be_cancelled(
    panels: Any, window: Window, escape: bool
) -> None:
    project, node_id, _other = panels
    before, steps = outcome(project, node_id), len(project.history())
    _delete_light(window)
    window.screen.frames(4)
    assert S.SMARTTOUCH_REMOVES_LINKS in window.screen.texts
    (link,) = window.state.question.links
    assert link in window.screen.texts and link.endswith(": 1/0/1 Group 1")
    if escape:
        window.key(imgui.Key.escape)
    else:
        window.click(S.BTN_CANCEL)
    assert window.dialogs == 0 and window.state.question is None
    assert outcome(project, node_id) == before and len(project.history()) == steps
    # Asked again the next time; Enter confirms.
    window.click(S.SMARTTOUCH_DELETE_BUTTON)
    window.key(imgui.Key.enter)
    assert window.dialogs == 0 and len(project.history()) == steps + 1
    assert len(links(project, node_id)) == len(before["links"]) - 1
    assert project.undo() and outcome(project, node_id) == before


def test_a_parameter_that_removes_a_linked_object_asks_too(
    panels: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, node_id, _other = panels
    edits: list[Callable[[Any, str, str], None]] = []
    monkeypatch.setattr(
        ui, "render_ui_tree", lambda _device, _nodes, change: edits.append(change)
    )
    before = outcome(project, node_id)
    with window_open(monkeypatch, project, node_id) as window:
        window.select("settings4400")
        device = project.find_device_by_node_id(node_id)
        edits[-1](device, clock_ref(), "0")
        assert outcome(project, node_id) == before
        window.accept_links()
        after = outcome(project, node_id)
        assert after["values"][clock_ref()] == "0"
        assert len(after["links"]) == len(before["links"]) - 1
        assert project.undo() and outcome(project, node_id) == before


def test_the_question_ends_when_the_project_changes_meanwhile(
    panels: Any, window: Window
) -> None:
    project, node_id, _other = panels
    _delete_light(window)
    assert window.dialogs == 1
    # Over MCP: the control goes, and another one gets its id.
    project.smarttouch_delete(node_id, LIGHT)
    assert project.smarttouch_add_control(node_id, ROOT, 4, 8, "New") == LIGHT
    changed = outcome(project, node_id)
    assert window.dialogs == 0
    assert window.message == S.SMARTTOUCH_CHANGED_MEANWHILE
    assert outcome(project, node_id) == changed


# -- another device, project or item meanwhile -------------------------------------------------


DIALOGS: dict[str, Callable[[Window], None]] = {
    "clear all": lambda w: w.click(S.SMARTTOUCH_BTN_CLEAR_ALL),
    "name": lambda w: w.click(S.SMARTTOUCH_RENAME_BUTTON),
    "links": _delete_light,
    "building": lambda w: w.click(S.SMARTTOUCH_BTN_IMPORT_BUILDING),
    "import": lambda w: w.click(S.SMARTTOUCH_BTN_IMPORT_PROJECT),
}


def _open(
    name: str,
    window: Window,
    project: ProjectService,
    node_id: int,
    path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project.create_space(project.create_space(None, "Building", "House"), "Floor", "Up")
    path.write_bytes(project.smarttouch_export_project(node_id))
    monkeypatch.setattr(ui.file_dialogs, "open_file", FileDialog([str(path)], []))
    DIALOGS[name](window)
    assert window.dialogs == 1


@pytest.mark.parametrize("name", DIALOGS)
def test_an_open_dialog_does_not_reach_another_device(
    panels: Any,
    window: Window,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    project, node_id, other = panels
    _open(name, window, project, node_id, tmp_path / "panel.stpl", monkeypatch)
    before = outcome(project, node_id), outcome(project, other)
    window.node_id = other
    assert window.dialogs == 0
    window.key(imgui.Key.enter)
    window.node_id = node_id
    # Nor does it come up again by itself.
    assert window.dialogs == 0
    window.key(imgui.Key.enter)
    assert (outcome(project, node_id), outcome(project, other)) == before


@pytest.mark.parametrize("name", DIALOGS)
def test_an_open_dialog_does_not_reach_another_project(
    panels: Any,
    window: Window,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    project, node_id, _other = panels
    _open(name, window, project, node_id, tmp_path / "panel.stpl", monkeypatch)
    # Another project whose panel has the same id.
    project.new(tmp_path / "second.xknx")
    second = project.add_device("P-1", "HP-1", "SmartTouch", window_app())
    furnish(project, second)
    window.node_id = second
    before = outcome(project, second)
    assert window.dialogs == 0
    window.key(imgui.Key.enter)
    assert outcome(project, second) == before


def test_a_file_chosen_for_one_device_is_not_imported_into_another(
    panels: Any, window: Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, node_id, other = panels
    path = tmp_path / "panel.stpl"
    path.write_bytes(project.smarttouch_export_project(node_id))
    dialog = FileDialog([str(path)], [])
    ready = [False]
    monkeypatch.setattr(dialog, "ready", lambda timeout=0: ready[0], raising=False)
    monkeypatch.setattr(ui.file_dialogs, "open_file", dialog)
    window.click(S.SMARTTOUCH_BTN_IMPORT_PROJECT)
    window.node_id = other
    window.screen.frames(3)
    before = outcome(project, other)
    ready[0] = True
    assert window.dialogs == 0
    assert outcome(project, other) == before
    # Shown again, the device it was chosen for asks about it.
    window.node_id = node_id
    assert window.dialogs == 1


def test_the_name_dialog_ends_when_its_item_is_another_one(
    panels: Any, window: Window
) -> None:
    project, node_id, _other = panels
    window.menu(f"item{PAGE}", S.SMARTTOUCH_RENAME_BUTTON)
    assert window.dialogs == 1
    project.smarttouch_delete(node_id, PAGE)
    assert project.smarttouch_add_page(node_id, name="Third") == PAGE
    changed = outcome(project, node_id)
    assert window.dialogs == 0
    assert window.message == S.SMARTTOUCH_CHANGED_MEANWHILE
    window.key(imgui.Key.enter)
    assert outcome(project, node_id) == changed


def test_the_clipboard_forgets_an_item_that_is_gone(
    panels: Any, window: Window
) -> None:
    project, node_id, _other = panels
    window.menu(f"room{KITCHEN}", S.CONTEXT_COPY)
    # Renamed, it is the same room.
    project.smarttouch_rename(node_id, KITCHEN, "Galley")
    window.screen.frames(2)
    assert window.state.clipboard == (KITCHEN, False)
    project.smarttouch_delete(node_id, KITCHEN)
    window.screen.frames(2)
    assert window.state.clipboard is None
    assert project.smarttouch_add_room(node_id, name="Bath") == KITCHEN
    changed = outcome(project, node_id)
    window.click(S.CONTEXT_PASTE)
    assert outcome(project, node_id) == changed


# -- files ---------------------------------------------------------------------------------------


def _answer_files(
    monkeypatch: pytest.MonkeyPatch, path: Path, opened: list[Any] | None = None
) -> None:
    opened = [] if opened is None else opened
    monkeypatch.setattr(ui.file_dialogs, "open_file", FileDialog([str(path)], opened))
    monkeypatch.setattr(ui.file_dialogs, "save_file", FileDialog(str(path), opened))


@pytest.mark.parametrize("assignments", [True, False])
def test_a_panel_exported_and_imported_again_is_the_same(
    panels: Any,
    window: Window,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    assignments: bool,
) -> None:
    project, node_id, _other = panels
    path = tmp_path / "panel.stpl"
    _answer_files(monkeypatch, path)
    before = outcome(project, node_id)
    window.click(S.SMARTTOUCH_BTN_EXPORT_PROJECT)
    window.screen.frames(2)
    exported = path.read_bytes()
    window.click(S.SMARTTOUCH_BTN_CLEAR_ALL, S.SMARTTOUCH_CLEAR_ALL_TITLE)
    cleared, steps = outcome(project, node_id), len(project.history())
    assert cleared["links"] == [] and cleared != before
    window.click(S.SMARTTOUCH_BTN_IMPORT_PROJECT)
    if assignments:
        window.click(S.SMARTTOUCH_WITH_ASSIGNMENTS)
    window.click(S.GA_IMPORT_BUTTON)
    assert window.dialogs == 0 and window.message.startswith(S.SMARTTOUCH_IMPORTED)
    assert len(project.history()) == steps + 1
    after = outcome(project, node_id)
    expected = before if assignments else {**before, "links": []}
    assert _shown(after) == _shown(expected)
    if assignments:
        assert project.smarttouch_export_project(node_id) == exported
    assert project.undo() and outcome(project, node_id) == cleared


def _files(exported: bytes) -> dict[str, bytes]:
    return {
        "empty": b"",
        "other bytes": bytes(range(256)) * 4,
        "a ZIP": b"PK\x03\x04" + bytes(40),
        "other XML": b"<?xml version='1.0'?><KNX/>",
        "not well-formed": exported.replace(b">", b"", 3),
        **{f"cut after {n}/8": exported[: len(exported) * n // 8] for n in range(1, 8)},
        "last byte gone": exported.rstrip()[:-1],
    }


@pytest.mark.parametrize("name", _files(b"<a>" * 8))
def test_a_file_that_is_no_project_file_changes_nothing(
    panels: Any,
    window: Window,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    project, node_id, _other = panels
    path = tmp_path / "panel.stpl"
    path.write_bytes(_files(project.smarttouch_export_project(node_id))[name])
    _answer_files(monkeypatch, path)
    before, steps = outcome(project, node_id), len(project.history())
    window.click(S.SMARTTOUCH_BTN_IMPORT_PROJECT, S.GA_IMPORT_BUTTON)
    assert window.message == M.SMARTTOUCH_INVALID_PROJECT_FILE
    assert outcome(project, node_id) == before and len(project.history()) == steps


def test_a_file_that_cannot_be_read_or_written_is_reported(
    panels: Any, window: Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, node_id, _other = panels
    before = outcome(project, node_id)
    _answer_files(monkeypatch, tmp_path / "missing" / "panel.stpl")
    for button in (
        S.SMARTTOUCH_BTN_IMPORT_PROJECT,
        S.SMARTTOUCH_BTN_EXPORT_PROJECT,
        S.SMARTTOUCH_BTN_EXPORT_PID,
    ):
        window.state.error = ""
        window.click(button)
        assert window.message and window.dialogs == 0
    assert outcome(project, node_id) == before


# -- limits, names and the keyboard ----------------------------------------------------------------


def test_what_is_full_takes_no_more(panels: Any, window: Window) -> None:
    project, node_id, _other = panels
    # The page takes three controls.
    window.state.add_type = 1
    window.click("##cell8")
    before = outcome(project, node_id)
    assert len(before["panel"]["homepages"][0]["controls"]) == 3
    window.click("##cell12")
    assert window.message == M.SMARTTOUCH_LIMIT_REACHED
    assert M.SMARTTOUCH_LIMIT_REACHED in refused_since(0)
    # The panel takes two floors and four pages: the rows that add do nothing then.
    window.add(S.SMARTTOUCH_BTN_ADD_FLOOR)
    window.add(S.SMARTTOUCH_BTN_ADD_HOMEPAGE)
    full, steps = outcome(project, node_id), len(project.history())
    window.add(S.SMARTTOUCH_BTN_ADD_FLOOR)
    window.add(S.SMARTTOUCH_BTN_ADD_HOMEPAGE)
    window.add(S.SMARTTOUCH_BTN_ADD_PAGE, f"room{KITCHEN}")
    # Not even tried.
    assert window.message == ""
    assert outcome(project, node_id) == full and len(project.history()) == steps


def test_a_name_too_long_keeps_the_dialog_open(panels: Any, window: Window) -> None:
    project, node_id, _other = panels
    before = outcome(project, node_id)
    window.menu(f"floor{GROUND}", S.SMARTTOUCH_RENAME_BUTTON)
    # 36 bytes fit: 18 letters of two bytes each.
    window.rename("ü" * 19)
    assert window.dialogs == 1 and window.state.rename_error
    assert outcome(project, node_id) == before
    # Ctrl+S tells it as long as the name is in the field.
    window.screen.frames(2)
    now = imgui.get_frame_count()
    assert refused_since(now - 1) == [window.state.rename_error]
    window.click("##name")
    window.screen.type("!")
    assert "!" in window.state.rename[1]
    assert refused_since(imgui.get_frame_count() - 1) == []
    window.key(imgui.Key.escape)
    assert window.dialogs == 0


def test_arrow_keys_choose_the_item_shown(panels: Any, window: Window) -> None:
    window.select(f"item{ROOT}")
    window.key(imgui.Key.down_arrow)
    assert window.state.selected == ("item", PAGE)
    window.key(imgui.Key.up_arrow)
    assert window.state.selected == ("item", ROOT)


def test_a_floor_moves_and_a_page_moves_among_its_siblings(
    panels: Any, window: Window
) -> None:
    project, node_id, _other = panels
    second = project.smarttouch_add_page(node_id, KITCHEN, "Fridge")

    def pages() -> list[int]:
        (floor,) = project.smarttouch(node_id)["floors"]
        return [page["id"] for page in floor["rooms"][0]["pages"]]

    before = outcome(project, node_id)
    window.menu(f"item{second}", S.SMARTTOUCH_MOVE_DOWN)
    # The last one stays the last.
    assert outcome(project, node_id) == before
    window.key(imgui.Key.escape)
    window.menu(f"item{second}", S.SMARTTOUCH_MOVE_UP)
    assert pages() == [second, KITCHEN_PAGE]
    window.click(S.SMARTTOUCH_MOVE_DOWN)
    assert pages() == [KITCHEN_PAGE, second]
    assert _shown(outcome(project, node_id)) == _shown(before)


def test_nothing_changes_while_the_panel_is_programmed(
    panels: Any, window: Window
) -> None:
    project, node_id, _other = panels
    told: list[str] = []
    before, steps = outcome(project, node_id), len(project.history())
    project.set_programming_guard(lambda _node: "Programming", told.append)
    window.add(S.SMARTTOUCH_BTN_ADD_HOMEPAGE)
    assert window.message == "Programming"
    _delete_light(window)
    assert outcome(project, node_id) == before and len(project.history()) == steps
