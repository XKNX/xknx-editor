"""What the user changed in the MDT layout window stays until it is saved or discarded."""

import threading
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.mdt_service_support import project as project

from .mdt_layout_window_support import add_display, expected, page, previewed
from .mdt_window import Window
from .mdt_window import window as window

NAME = S.PLUGIN_PARAMS_NAME
PAGE = S.MDT_LAYOUT_FIELDS["page"]
TILE = dict(x=30, y=40, kind=2, function=1, transparency=255, color=0)
ADDED = dict(x=19, y=29, kind=2, function=0, transparency=255, color=0)


@pytest.fixture
def node(project: ProjectService) -> int:
    return add_display(project, pages=2)


def edit(window: Window, **values: Any) -> list[str]:
    """Set fields of the page shown; the texts of the window afterwards."""
    window.enter = {NAME if k == "name" else k: values[k] for k in values}
    window.frame()
    assert window.enter == {}
    return window.frame()


def show(window: Window, place: int) -> list[str]:
    window.enter = {PAGE: place}
    window.frame()
    return window.frame()


def store(project: ProjectService, node: int, name: str, number: int = 1) -> None:
    """Another change of the stored page, as an MCP client makes it."""
    project.set_mdt_layout(node, number, name, "V", [TILE])


def unsaved(*pages: str) -> str:
    return S.MDT_UNSAVED_PAGES.format(pages=", ".join(pages))


def test_unsaved_pages_stay_when_something_else_changes(
    project: ProjectService, node: int, window: Window
) -> None:
    assert not any("Not saved" in text for text in window.frame())
    window.click(S.BTN_ADD)
    assert unsaved("1 (Hall)") in edit(window, name="Hall")
    project.set_device_text(node, name="Display")
    assert unsaved("1 (Hall)") in window.frame()
    assert S.MDT_PAGE_CHANGED not in window.texts
    assert window.values[NAME] == "Hall"
    assert previewed(window) == expected([ADDED])


def test_unsaved_pages_stay_when_another_page_is_saved(
    project: ProjectService, node: int, window: Window
) -> None:
    edit(window, name="Hall")
    show(window, 2)
    assert unsaved("1 (Hall)", "2 (Bath)") in edit(window, name="Bath")
    cursor = project.cursor
    assert unsaved("1 (Hall)") in window.click(S.BTN_SAVE)
    assert project.cursor == cursor + 1
    assert page(project, node, 1)["name"] == "Home"
    assert page(project, node, 2)["name"] == "Bath"
    show(window, 1)
    assert window.values[NAME] == "Hall"
    assert S.MDT_PAGE_CHANGED not in window.texts
    assert unsaved("1 (Hall)") not in window.click(S.BTN_SAVE)
    assert page(project, node, 1)["name"] == "Hall"
    assert project.cursor == cursor + 2
    assert project.undo()
    assert page(project, node, 1)["name"] == "Home"
    assert page(project, node, 2)["name"] == "Bath"


def test_a_page_stored_by_someone_else_is_not_overwritten_silently(
    project: ProjectService, node: int, window: Window
) -> None:
    edit(window, name="Hall")
    store(project, node, "Room")
    assert S.MDT_PAGE_CHANGED in window.frame()
    assert window.values[NAME] == "Hall"
    # There is no plain Save now.
    assert S.BTN_SAVE not in window._items
    # The other page is not affected.
    assert S.MDT_PAGE_CHANGED not in show(window, 2)
    show(window, 1)
    cursor = project.cursor
    texts = window.click(S.MDT_OVERWRITE_PAGE)
    assert S.MDT_PAGE_CHANGED not in texts
    assert page(project, node)["name"] == "Hall"
    assert page(project, node)["tiles"] == ()
    assert project.cursor == cursor + 1
    # What the other one stored is one undo step away.
    assert project.undo()
    assert page(project, node)["name"] == "Room"


def test_discarding_shows_the_page_stored_meanwhile(
    project: ProjectService, node: int, window: Window
) -> None:
    edit(window, name="Hall")
    store(project, node, "Room")
    cursor = project.cursor
    texts = window.click(S.MDT_DISCARD_PAGE)
    assert S.MDT_PAGE_CHANGED not in texts
    assert unsaved("1 (Hall)") not in texts
    assert window.values[NAME] == "Room"
    assert previewed(window) == expected([TILE])
    assert project.cursor == cursor


def test_undo_of_the_stored_page_is_a_conflict_until_redo(
    project: ProjectService, node: int, window: Window
) -> None:
    store(project, node, "Room")
    edit(window, name="Hall")
    assert project.undo()
    assert S.MDT_PAGE_CHANGED in window.frame()
    assert window.values[NAME] == "Hall"
    assert project.redo()
    assert S.MDT_PAGE_CHANGED not in window.frame()
    assert unsaved("1 (Hall)") in window.texts


def test_a_page_not_changed_here_follows_the_stored_one(
    project: ProjectService, node: int, window: Window
) -> None:
    window.frame()
    store(project, node, "Room")
    assert S.MDT_PAGE_CHANGED not in window.frame()
    assert window.values[NAME] == "Room"
    # Changed and changed back: nothing to save.
    edit(window, name="Hall")
    assert not any("Not saved" in text for text in edit(window, name="Room"))
    # Also when the stored page was changed meanwhile: that one shows then.
    edit(window, name="Hall")
    store(project, node, "Bath")
    assert S.MDT_PAGE_CHANGED in window.frame()
    edit(window, name="Room")
    assert window.values[NAME] == "Bath"
    assert not any("Not saved" in text for text in window.texts)
    # The same change stored by someone else: nothing to save either.
    edit(window, name="Hall")
    store(project, node, "Hall")
    window.frame()
    assert S.MDT_PAGE_CHANGED not in window.texts
    assert not any("Not saved" in text for text in window.texts)


def test_discard_is_off_without_changes(
    project: ProjectService, node: int, window: Window
) -> None:
    cursor = project.cursor
    window.click(S.MDT_DISCARD_PAGE)
    assert project.cursor == cursor
    assert window.values[NAME] == "Home"


def test_a_refused_overwrite_keeps_the_changes_and_the_conflict(
    project: ProjectService, node: int, window: Window
) -> None:
    edit(window, name="Hall")
    store(project, node, "Room")
    refused: list[str] = []
    project.set_programming_guard(lambda _node: "Being programmed", refused.append)
    assert S.MDT_PAGE_CHANGED in window.click(S.MDT_OVERWRITE_PAGE)
    assert refused == ["Being programmed"]
    assert window.values[NAME] == "Hall"
    assert page(project, node)["name"] == "Room"


def test_changes_stay_with_their_device(
    project: ProjectService, node: int, window: Window
) -> None:
    other = add_display(project, pages=2, address=6)
    edit(window, name="Hall")
    window.shown = 1
    assert window.device.node_id == other
    assert not any("Not saved" in text for text in window.frame())
    assert window.values[NAME] == "Home"
    edit(window, name="Bath")
    window.click(S.BTN_SAVE)
    window.shown = 0
    assert unsaved("1 (Hall)") in window.frame()
    assert window.values[NAME] == "Hall"
    assert page(project, node)["name"] == "Home"
    assert page(project, other)["name"] == "Bath"


def test_a_new_device_does_not_get_the_changes_of_a_deleted_one(
    project: ProjectService, node: int, window: Window
) -> None:
    edit(window, name="Hall")
    project.remove_device(node)
    # No device is shown: only what the plugin calls in every frame.
    window.panel.tick(project)
    # The database gives the id again.
    assert add_display(project, pages=2) == node
    assert not any("Not saved" in text for text in window.frame())
    assert window.values[NAME] == "Home"


def test_save_as_keeps_the_changes_and_opening_a_project_drops_them(
    project: ProjectService, node: int, window: Window, tmp_path: Path
) -> None:
    edit(window, name="Hall")
    path = project.save_as(tmp_path / "copy.xknx")
    assert path is not None
    assert unsaved("1 (Hall)") in window.frame()
    assert window.values[NAME] == "Hall"
    # The same ids in the same file: still another session.
    project.close()
    project.open(path)
    assert window.device.node_id == node
    assert not any("Not saved" in text for text in window.frame())
    assert window.values[NAME] == "Home"


def test_changes_stay_while_the_project_is_busy(
    project: ProjectService, node: int, window: Window
) -> None:
    """A background thread holds the project: it shows no devices then."""
    edit(window, name="Hall")
    project.set_device_text(node, name="Display")
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with project.io_lock:
            held.set()
            done.wait(10)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert held.wait(10)
        assert project.devices == []
        window.panel.tick(project)
    finally:
        done.set()
        thread.join()
    assert unsaved("1 (Hall)") in window.frame()


def test_changes_of_a_page_that_is_not_enabled_stay(
    project: ProjectService,
    node: int,
    window: Window,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    show(window, 2)
    edit(window, name="Bath")
    view = project.mdt_layout(node)
    pages = view["pages"]
    shown = 1
    monkeypatch.setattr(
        project, "mdt_layout", lambda _node: {**view, "pages": pages[:shown]}
    )
    assert unsaved("Bath") in window.frame()
    assert window.values[NAME] == "Home"
    shown = 0
    assert window.frame() == [S.MDT_NO_PAGES, unsaved("Bath")]
    shown = 2
    assert unsaved("2 (Bath)") in show(window, 2)
    assert window.values[NAME] == "Bath"


def test_the_page_shown_stays_when_one_before_it_is_enabled(
    project: ProjectService,
    node: int,
    window: Window,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    edit(window, name="Hall")
    view = project.mdt_layout(node)
    standby = {**view["pages"][0], "number": 0, "name": "", "status": True}
    monkeypatch.setattr(
        project,
        "mdt_layout",
        lambda _node: {**view, "pages": [standby, *view["pages"]]},
    )
    assert unsaved("2 (Hall)") in window.frame()
    assert window.values[PAGE] == 2
    assert window.values[NAME] == "Hall"
    show(window, 1)
    window.click(S.BTN_ADD)
    assert unsaved(f"1 ({S.MDT_STATUS_DAY})", "2 (Hall)") in window.texts


def test_another_orientation_is_a_conflict(
    project: ProjectService,
    node: int,
    window: Window,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The tiles of the other orientation are stored apart from these."""
    edit(window, name="Hall")
    view = project.mdt_layout(node)
    turned = [{**p, "orientation": "H"} for p in view["pages"]]
    monkeypatch.setattr(project, "mdt_layout", lambda _node: {**view, "pages": turned})
    assert S.MDT_PAGE_CHANGED in window.frame()


def test_tiles_added_in_another_order_are_saved(
    project: ProjectService, node: int, window: Window
) -> None:
    """The project stores the tiles by position."""
    window.click(S.BTN_ADD)
    edit(window, X=300)
    window.click(S.BTN_ADD)
    assert not any("Not saved" in text for text in window.click(S.BTN_SAVE))
    assert page(project, node)["tiles"] == (ADDED, {**ADDED, "x": 300})
    assert S.MDT_PAGE_CHANGED not in window.texts


def test_an_error_shows_only_on_its_page(
    project: ProjectService, node: int, window: Window
) -> None:
    error = "Tile coordinates are outside the display"
    window.click(S.BTN_ADD)
    edit(window, Y=1400)
    assert error in window.click(S.BTN_SAVE)
    assert error not in show(window, 2)


def test_the_name_field_is_another_one_for_each_device_and_page(
    project: ProjectService,
    node: int,
    window: Window,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """imgui keeps the text being typed by the id of the field."""
    add_display(project, pages=2, address=6)
    ids: list[int] = []

    def input_text(label: str, value: str) -> tuple[bool, str]:
        ids.append(imgui.get_id(label))
        return False, value

    monkeypatch.setattr(imgui, "input_text", input_text)
    for shown in (0, 1):
        window.shown = shown
        for place in (1, 2):
            show(window, place)
    assert len(set(ids)) == 4
