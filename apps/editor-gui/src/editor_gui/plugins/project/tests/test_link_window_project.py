"""The window for linking a group object in a real project: what is typed and entered is linked and
shown in the table, a refusal is told and keeps the window open, and it is remembered whether the
window stays open."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import group_objects_widgets
from editor_gui.widgets.strings import S as WIDGET_S
from xknxeditor.app import settings
from xknxeditor.app.settings import load_settings, save_settings

from ._tree_user import KEY
from .object_drop_support import _refuse_security, _User
from .object_drop_support import files as files
from .object_drop_support import user as user


def _open(user: _User, index: int = 0) -> Any:
    """Click the "+" of an object of Alpha; the object."""
    com_object = user.objects[index]
    user.press(f"##add{com_object.db_id}")
    assert user.table._add_open
    return com_object


def _type(user: _User, text: str) -> None:
    for character in text:
        imgui.get_io().add_input_character(ord(character))
        user.frames()
    user.frames(2)


def test_plus_type_enter_links(user: _User) -> None:
    com_object = _open(user)
    _type(user, "three")
    user.key(KEY.enter)
    user.frames(3)
    assert user.links(com_object) == [["Three*"]]
    assert not user.table._add_open
    # The table shows it, and it is one undo step.
    assert user.told == []
    user.project.undo()
    assert user.links(com_object) == [[]]


def test_the_table_shows_the_link_once_the_window_closes(
    user: _User, monkeypatch: pytest.MonkeyPatch
) -> None:
    com_object = _open(user)
    _type(user, "three")
    user.key(KEY.enter)
    shown = [
        text for _a, _g, text, _s in user.plugin._links_for_com_object(com_object.db_id)
    ]
    assert len(shown) == 1 and "Three" in shown[0]
    link_ids = [link[0] for link in user.plugin._links_for_com_object(com_object.db_id)]
    drawn: list[str] = []
    real = group_objects_widgets._link_button

    def noted(str_id: str, sign: str) -> bool:
        drawn.append(str_id)
        return real(str_id, sign)

    monkeypatch.setattr(group_objects_widgets, "_link_button", noted)
    user.frames()
    assert f"unlink{link_ids[0]}" in drawn


def test_a_refusal_by_knx_secure_keeps_the_window(user: _User) -> None:
    _refuse_security(user, user.objects[0])
    com_object = _open(user)
    _type(user, "three")
    user.key(KEY.enter)
    user.frames(3)
    assert user.links(com_object) == [[]]
    assert user.table._add_open and user.table._picker_filter == "three"


def test_a_device_being_programmed_refuses_and_is_told(
    user: _User, monkeypatch: pytest.MonkeyPatch
) -> None:
    com_object = _open(user)
    _type(user, "three")
    monkeypatch.setattr(
        user.project, "programming_conflict", lambda _node: "programmed"
    )
    user.key(KEY.enter)
    user.frames(3)
    assert user.told == ["programmed"]
    assert user.links(com_object) == [[]]
    assert user.table._add_open and user.table._picker_filter == "three"


def test_what_was_searched_becomes_the_name_of_a_new_address(user: _User) -> None:
    com_object = _open(user)
    _type(user, "Pantry lamp")
    user.press(WIDGET_S.GA_LINK_CREATE_SEARCHED)
    assert user.links(com_object) == [["Pantry lamp*"]]
    assert not user.table._add_open


def test_staying_open_is_remembered(
    user: _User, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path / "settings")
    save_settings("app", {"other": 1})
    assert user.plugin._keep_link_window() is False
    com_object = _open(user)
    user.table._set_keep_link_window(True)
    assert load_settings("app") == {"other": 1, "keep_link_window": True}
    # Read when the window opens.
    user.table._add_open = False
    com_object = _open(user)
    for name in ("three", "four"):
        _type(user, name)
        user.key(KEY.enter)
        user.frames(3)
        assert user.table._add_open
        user.key(KEY.escape)
        user.frames(2)
    assert user.links(com_object) == [["Three*", "Four"]]
    # A damaged entry counts as not kept open.
    save_settings("app", {"keep_link_window": "x"})
    assert user.plugin._keep_link_window() is False


def test_the_groups_stay_open_when_they_are_renamed(user: _User) -> None:
    _open(user)
    user.arrow("##grpick1")
    user.arrow("##grpick2")

    def rows() -> list[str]:
        user.frames(3)
        return [label.rsplit("#", 1)[1] for label in user.drawn if "##" in label]

    before = rows()
    assert any(row.startswith("pick") for row in before)
    for ident in (1, 2):
        user.project.rename_group_range(ident, "Another Name")
        assert rows() == before
    user.table._picker_filter = "three"
    assert rows() != before
    user.table._picker_filter = ""
    assert rows() == before
