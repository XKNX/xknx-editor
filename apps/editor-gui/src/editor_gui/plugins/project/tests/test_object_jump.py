"""The jump from the list of a group address to a group object in the Group Objects tab."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._tree_user import (
    TreeUser,
    build_project,
    tree_user,
)
from editor_gui.widgets import icons
from editor_gui.widgets.group_objects_widgets import LinkFilter
from editor_gui.widgets.strings import S as WIDGET_S
from xknxeditor.app.device import Device


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


class _Editor:
    """The Group Addresses tree above the editor. The last object of Beta is linked with 1/1/1
    One, which is selected; Alpha is open in the editor."""

    def __init__(self, user: TreeUser, monkeypatch: pytest.MonkeyPatch) -> None:
        self.user = user
        self.now = 100.0
        self.jump = user.plugin._configure_panel._object_jump
        self.table = user.plugin._configure_panel._group_objects_table
        monkeypatch.setattr(self.jump, "_clock", lambda: self.now)
        # The rows highlighted in the last frame, as their screen positions, and the scrolls.
        self.scrolls = 0
        self.highlights = 0
        self._record(monkeypatch)
        user.project.selected_device = self.device("Alpha")
        self.wanted = self.objects("Beta")[-1]
        ga = user.project.group_addresses[0]
        assert ga.name == "One"
        assert user.project.link_com_object_to_ga(self.wanted, ga.id)
        user.arrow("##gr1")
        user.arrow("##gr2")
        user.press("One")

    def _record(self, monkeypatch: pytest.MonkeyPatch) -> None:
        color, scroll = imgui.table_set_bg_color, imgui.set_scroll_here_y

        def set_color(*args: Any) -> None:
            self.highlights += 1
            color(*args)

        def set_scroll(*args: Any) -> None:
            self.scrolls += 1
            scroll(*args)

        monkeypatch.setattr(imgui, "table_set_bg_color", set_color)
        monkeypatch.setattr(imgui, "set_scroll_here_y", set_scroll)

    def device(self, name: str) -> Device:
        found = self.user.project.find_device_by_node_id(self.user.id(name))
        assert found is not None
        return found

    def objects(self, device: str) -> list[int]:
        return [
            co.db_id
            for co in self.device(device).get_visible_com_objects()
            if co.db_id is not None
        ]

    def shows_objects(self) -> bool:
        """Whether the Group Objects tab is the open one."""
        return "##objects_all" in self.user.drawn

    def show(self) -> None:
        self.user.menu(f"##ga_asg{self.wanted}", S.GA_LINK_SHOW_OBJECT)

    def highlighted(self) -> bool:
        self.highlights = 0
        self.user.frames()
        return self.highlights == 1


@pytest.fixture
def editor(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_Editor]:
    # A texture needs a window.
    monkeypatch.setattr(icons, "_texture", lambda *_args: None)
    monkeypatch.setattr(icons, "_cache", {})
    with tree_user(monkeypatch, files, tmp_path, "group addresses", "editor") as user:
        yield _Editor(user, monkeypatch)


def test_the_menu_shows_the_object(editor: _Editor) -> None:
    user = editor.user
    assert not editor.shows_objects()
    editor.show()
    device = user.project.selected_device
    assert device is not None and device.name == "Beta"
    assert user.project.take_focus_editor()
    assert editor.shows_objects()
    # Scrolled to once, highlighted for a moment.
    assert editor.scrolls == 1
    assert editor.highlighted()
    editor.now += 1.9
    assert editor.highlighted()
    editor.now += 0.2
    assert not editor.highlighted()
    assert (editor.scrolls, user.project.requested_group_object) == (1, None)


def test_the_right_row_is_highlighted(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor.show()
    rows: list[int | None] = []
    mark = editor.jump.mark_row

    def marked(db_id: int | None) -> None:
        editor.highlights = 0
        mark(db_id)
        if editor.highlights:
            rows.append(db_id)

    monkeypatch.setattr(editor.jump, "mark_row", marked)
    editor.user.frames()
    assert rows == [editor.wanted]


def test_the_table_scrolls_to_the_row(editor: _Editor) -> None:
    editor.show()
    table = next(
        window
        for window in imgui.get_current_context().windows
        if "group_objects" in window.name and window.scroll_max.y > 0
    )
    # The last object: as far down as it goes.
    assert table.scroll.y > 0


def test_filters_that_hide_the_object_are_cleared(editor: _Editor) -> None:
    editor.show()
    wanted = next(
        c for c in editor.device("Beta").com_objects if c.db_id == editor.wanted
    )
    device = editor.device("Beta")
    # All modules but its own.
    editor.table._module_ids = {
        key
        for key in device.get_com_object_modules()
        if wanted not in device.get_filtered_com_objects([key])
    }
    editor.table._object_search = "nothing has this text"
    editor.now += 10
    editor.user.frames(2)
    assert not editor.highlighted()
    editor.show()
    assert editor.highlighted()
    assert (editor.table._module_ids, editor.table._object_search) == (None, "")


def test_a_filter_that_leaves_the_object_stays(editor: _Editor) -> None:
    editor.show()
    editor.table._object_search = "One"  # the group address it is linked with
    editor.user.frames(2)
    editor.show()
    assert editor.highlighted()
    assert editor.table._object_search == "One"


def test_the_jump_waits_until_the_objects_are_there(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready: list[bool] = []
    monkeypatch.setattr(
        editor.user.plugin._configure_panel, "_ready", lambda _device: bool(ready)
    )
    editor.show()
    assert not editor.shows_objects() and editor.scrolls == 0
    ready.append(True)
    editor.user.frames(4)
    assert editor.shows_objects()
    assert editor.scrolls == 1 and editor.highlighted()


def test_the_jump_waits_for_the_rows_too(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    beta = editor.device("Beta")
    listed = beta.get_visible_com_objects
    monkeypatch.setattr(beta, "get_visible_com_objects", list)
    editor.show()
    assert editor.user.told == [] and editor.scrolls == 0
    assert editor.user.project.requested_group_object is not None
    # The user can open another tab meanwhile: the tab is selected once only.
    assert editor.jump.tab_flags(beta) == 0
    monkeypatch.setattr(beta, "get_visible_com_objects", listed)
    editor.user.frames(3)
    assert editor.scrolls == 1 and editor.highlighted()


def test_nothing_jumps_when_another_device_is_selected_meanwhile(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = editor.user.project
    ready: list[bool] = []
    monkeypatch.setattr(
        editor.user.plugin._configure_panel, "_ready", lambda _device: bool(ready)
    )
    editor.show()
    project.selected_device = editor.device("Alpha")
    project.selected_device = editor.device("Beta")
    ready.append(True)
    editor.user.frames(4)
    assert editor.scrolls == 0
    assert not editor.highlighted()
    assert not editor.shows_objects()


def test_an_object_deleted_meanwhile_is_forgotten(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    beta = editor.device("Beta")
    left = [co for co in beta.com_objects if co.db_id != editor.wanted]
    assert editor.user.project.request_group_object(editor.wanted)
    monkeypatch.setattr(beta, "com_objects", left)
    editor.user.frames(4)
    assert editor.user.project.requested_group_object is None
    assert editor.scrolls == 0 and editor.user.told == []
    assert not editor.user.project.request_group_object(9999)


def test_an_object_the_parameters_hide_is_told(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    beta = editor.device("Beta")
    left = [c for c in beta.get_visible_com_objects() if c.db_id != editor.wanted]
    monkeypatch.setattr(beta, "get_visible_com_objects", lambda: left)
    editor.show()
    assert editor.user.told == [WIDGET_S.GROUP_OBJECTS_HIDDEN_BY_PARAMETERS]
    assert editor.scrolls == 0
    assert editor.user.project.requested_group_object is None


def test_another_project_does_not_jump(editor: _Editor, tmp_path: Path) -> None:
    project = editor.user.project
    assert project.request_group_object(editor.wanted)
    project.new(tmp_path / "other.xknx")
    assert project.requested_group_object is None
    editor.user.frames(3)
    assert editor.scrolls == 0


def test_a_choice_that_hides_the_object_is_cleared(editor: _Editor) -> None:
    editor.show()
    editor.table._choose_links(LinkFilter.LINKED)
    editor.user.frames(2)
    editor.show()
    # It has a link: the choice stays.
    assert editor.highlighted()
    assert editor.table._link_filter is LinkFilter.LINKED
    editor.table._choose_links(LinkFilter.WITHOUT_LINK)
    editor.now += 10
    editor.user.frames(2)
    assert not editor.highlighted()
    editor.show()
    assert editor.highlighted()
    assert editor.table._link_filter is LinkFilter.ALL


def test_the_objects_without_a_link_are_shown_on_request(editor: _Editor) -> None:
    project, table = editor.user.project, editor.table
    beta = editor.device("Beta")
    assert project.request_objects_without_link(beta.node_id)
    editor.user.frames(4)
    assert project.selected_device is not None
    assert project.selected_device.node_id == beta.node_id
    assert project.take_focus_editor()
    assert editor.shows_objects() and editor.scrolls == 0
    assert project.requested_group_object is None
    assert table._link_filter is LinkFilter.WITHOUT_LINK
    assert table._link_shown == {
        co.id for co in beta.get_visible_com_objects() if co.db_id != editor.wanted
    }
    # Asked for again: what was searched for meanwhile hides none of them.
    table._object_search, table._module_ids = "nothing has this text", set()
    assert project.request_objects_without_link(beta.node_id)
    editor.user.frames(2)
    assert (table._object_search, table._module_ids) == ("", None)
    # Not kept for the next device.
    project.selected_device = editor.device("Alpha")
    editor.user.frames(4)
    assert table._link_filter is LinkFilter.ALL
    assert not project.request_objects_without_link(9999)


def test_the_objects_without_a_link_wait_until_there_are_objects(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    beta = editor.device("Beta")
    listed = beta.get_visible_com_objects
    monkeypatch.setattr(beta, "get_visible_com_objects", list)
    project = editor.user.project
    assert project.request_objects_without_link(beta.node_id)
    editor.user.frames(4)
    assert project.requested_group_object is not None
    monkeypatch.setattr(beta, "get_visible_com_objects", listed)
    editor.user.frames(3)
    assert project.requested_group_object is None
    assert editor.table._link_filter is LinkFilter.WITHOUT_LINK
