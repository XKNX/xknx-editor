"""Whoever adds something types its name right away: the "Add …" dialog of the trees and "New
Project" give the name the keyboard, with real key presses and clicks."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.app.project_files import ProjectFilesMixin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.add_dialog import (
    AddChoice,
    AddDialog,
    AddRequest,
)
from editor_gui.plugins.project.ui.group_addresses import TOOLBAR_ID
from editor_gui.widgets.tests._tree_input import TreeInput, input_context
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.proj.core.addressing import GroupAddressStyle

from ._tree_user import KEY, SHIFT, build_project, tree_user

# Frames until a dialog shows and takes the keyboard.
_DIALOG_FRAMES = 12


def _type(user: TreeInput, text: str) -> None:
    imgui.get_io().add_input_characters_utf8(text)
    user.frames(2)


# -- the dialog of the three trees -------------------------------------------------------------


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.mark.parametrize(
    ("tree", "row", "path"),
    [
        ("topology", "##area_2", (S.SPACES_ADD_MENU, S.TOPOLOGY_ADD_LINES)),
        ("buildings", "Ground", (S.SPACES_ADD_MENU, S.SPACES_ADD_FUNCTIONS)),
        ("buildings", "##spaces_root", (M.SPACES_ADD_BUILDINGS,)),
        ("group addresses", "##gr1", (S.GA_ADD_MIDDLE_GROUPS,)),
        ("group addresses", f"{S.GA_ADD_GROUP_ADDRESSES}{TOOLBAR_ID}", ()),
    ],
)
def test_typing_and_enter_add_the_element_with_that_name(
    files: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tree: str,
    row: str,
    path: tuple[str, ...],
) -> None:
    with tree_user(monkeypatch, files, tmp_path, tree) as user:
        steps = user.steps()
        if path:
            user.menu(row, *path)
        else:
            user.press(row)
        _type(user, "Bathroom")
        user.hit(KEY.enter)
        added = (user.state(), [part.name for part in user.project.get_space_tree()])
        assert str(added).count("Bathroom") == 1
        assert user.steps() == steps + 1
        assert user.open_menus == 0


@pytest.mark.parametrize("key", [KEY.enter, KEY.escape])
def test_nothing_typed_adds_the_default_name_or_nothing(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: imgui.Key
) -> None:
    with tree_user(monkeypatch, files, tmp_path, "group addresses") as user:
        steps = user.steps()
        user.menu("##gr1", S.GA_ADD_MIDDLE_GROUPS)
        user.hit(key)
        if user.open_menus:
            # The first Escape leaves the field.
            user.hit(key)
        assert user.open_menus == 0
        added = key == KEY.enter
        assert user.steps() == steps + added
        assert (M.GA_DEFAULT_MIDDLE_GROUP in str(user.groups())) == added


def test_shift_click_adds_without_the_dialog(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with tree_user(monkeypatch, files, tmp_path, "group addresses") as user:
        user.press(f"{S.GA_ADD_GROUP_ADDRESSES}{TOOLBAR_ID}", SHIFT)
        assert user.open_menus == 0
        assert M.GA_DEFAULT_GROUP_ADDRESS in str(user.groups())


class _Dialog(TreeInput):
    """The user at an open "Add …" dialog with every field a row can have. ``drawn``: where each
    button and field is, a field by its row and label."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.dialog = AddDialog("test")
        self.added: list[AddRequest] = []
        self.drawn: dict[str, tuple[imgui.ImVec2, imgui.ImVec2]] = {}
        self._row = -1
        for name in ("input_text", "input_text_with_hint", "button"):
            self._record(monkeypatch, name)
        super().__init__(self._render_dialog, "Tree")

    def _render_dialog(self) -> None:
        self._row = -1
        self.drawn.clear()
        self.dialog.render()

    def _record(self, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
        real: Any = getattr(imgui, name)

        def item(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            self._row += label == "##count"
            place = f"{self._row}{label}" if "##" in label else label
            self.drawn[place] = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            return result

        monkeypatch.setattr(imgui, name, item)

    def open(self) -> None:
        self.dialog.open(
            "Add Lines",
            "1.1",
            self.added.append,
            default_name="New line",
            choice=AddChoice("Medium", [("MT-0", "TP"), ("MT-2", "RF")], "MT-0"),
            numbered=True,
            capacity=10,
        )
        self.frames(_DIALOG_FRAMES)

    def press(self, place: str) -> None:
        low, high = self.drawn[place]
        # Left in a number field, whose buttons are at the right.
        imgui.get_io().add_mouse_pos_event(low.x + 8, (low.y + high.y) / 2)
        self.frames()
        self.button(True)
        self.button(False)
        self.frames(25)

    @property
    def names(self) -> list[str]:
        return [row.name for row in self.dialog.request.rows]


@pytest.fixture
def dialog(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Dialog]:
    with input_context():
        yield _Dialog(monkeypatch)


def test_the_first_name_has_the_cursor_every_time_the_dialog_opens(
    dialog: _Dialog,
) -> None:
    for name in ("Garden", "Cellar"):
        dialog.open()
        _type(dialog, name)
        assert dialog.names == [name]
        dialog.key(KEY.enter)
        dialog.frames(3)
    assert [[row.name for row in each.rows] for each in dialog.added] == [
        ["Garden"],
        ["Cellar"],
    ]
    assert [row.count for each in dialog.added for row in each.rows] == [1, 1]


def test_the_name_of_an_added_row_gets_the_cursor(dialog: _Dialog) -> None:
    dialog.open()
    _type(dialog, "Garden")
    for name in ("Cellar", "Attic"):
        dialog.press(S.ADD_ROW)
        _type(dialog, name)
    assert dialog.names == ["Garden", "Cellar", "Attic"]
    dialog.key(KEY.enter)
    assert [row.name for row in dialog.added[0].rows] == ["Garden", "Cellar", "Attic"]


def test_another_field_keeps_the_cursor(dialog: _Dialog) -> None:
    dialog.open()
    dialog.press(S.ADD_ROW)
    dialog.press("0##count")
    dialog.key(KEY.a, KEY.mod_ctrl)
    _type(dialog, "7")
    dialog.frames(10)
    _type(dialog, "2")
    dialog.key(KEY.tab)
    assert [row.count for row in dialog.dialog.request.rows] == [72, 1]
    assert dialog.names == ["", ""]


def test_a_removed_row_moves_the_cursor_into_no_field(dialog: _Dialog) -> None:
    dialog.open()
    _type(dialog, "Garden")
    dialog.press(S.ADD_ROW)
    _type(dialog, "Cellar")
    dialog.press("0-##remove")
    _type(dialog, "x")
    assert dialog.names == ["Cellar"]
    assert not imgui.is_any_item_active()


# -- "New Project" -----------------------------------------------------------------------------


def _new_project() -> tuple[list[str], Any]:
    """The names of the projects created, and the app whose "New Project" creates them."""
    created: list[str] = []
    app: Any = SimpleNamespace(
        _new_project_requested=False,
        _new_project_name=M.PROJECT_DEFAULT_NAME,
        _new_project_style=GroupAddressStyle.THREE_LEVEL,
        _open_new_project_save_dialog=lambda: created.append(app._new_project_name),
    )
    return created, app


def _new_project_user(app: Any) -> TreeInput:
    return TreeInput(
        lambda: ProjectFilesMixin._render_new_project_modal(app),  # pyright: ignore[reportPrivateUsage]
        "Tree",
    )


def test_the_name_is_selected_again_after_the_dialog_was_cancelled() -> None:
    created, app = _new_project()
    with input_context():
        user = _new_project_user(app)
        app._new_project_requested = True
        user.frames(_DIALOG_FRAMES)
        # The cursor somewhere in the name, nothing selected.
        user.key(KEY.home)
        user.key(KEY.escape)
        user.key(KEY.escape)
        user.frames(3)
        assert user.open_menus == 0
        app._new_project_requested = True
        user.frames(_DIALOG_FRAMES)
        _type(user, "Villa")
        user.key(KEY.enter)
    assert created == ["Villa"]


def test_typing_replaces_the_name_suggested_for_a_project() -> None:
    created, app = _new_project()
    with input_context():
        user = _new_project_user(app)
        # The second time the field is one that had the keyboard before.
        for name in ("Villa", "Office"):
            app._new_project_name = M.PROJECT_DEFAULT_NAME
            app._new_project_requested = True
            user.frames(_DIALOG_FRAMES)
            assert app._new_project_name == M.PROJECT_DEFAULT_NAME
            _type(user, name[0])
            # Only the suggestion is selected, not what is typed.
            _type(user, name[1:])
            user.key(KEY.enter)
            user.frames(3)
    assert created == ["Villa", "Office"]


def test_the_name_suggested_for_a_project_can_be_kept() -> None:
    created, app = _new_project()
    app._new_project_requested = True
    with input_context():
        user = _new_project_user(app)
        user.frames(_DIALOG_FRAMES)
        user.key(KEY.enter)
    assert created == [M.PROJECT_DEFAULT_NAME]
