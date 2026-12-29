""" "Link Group Objects…" in the Group Addresses panel, with a real mouse and keyboard: the group
objects of several devices found, ticked and linked with the selected group address in one step."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._tree_user import (
    CTRL,
    KEY,
    TreeUser,
    build_project,
    tree_user,
)
from editor_gui.plugins.project.ui import link_objects_dialog
from editor_gui.widgets.tests._tree_input import RIGHT
from xknxeditor.app.device import ComObject, device_label
from xknxeditor.app.plugins.project.messages import S as M

_DEVICES = ("Alpha", "Beta", "Gamma", "Delta")
_LINK = "###ga_link_objects"


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


class _Checkboxes:
    """The checkboxes the list of the dialog draws, which :class:`TreeUser` clicks."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.gray: dict[str, bool] = {}
        self.ticked: dict[str, bool] = {}
        self.notes: list[str] = []
        real = link_objects_dialog.checkbox

        def checkbox(label: str, value: bool) -> tuple[bool, bool]:
            text = imgui.get_style_color_vec4(imgui.Col_.text)
            dimmed = imgui.get_style_color_vec4(imgui.Col_.text_disabled)
            self.gray[label] = (text.x, text.y, text.z) == (
                dimmed.x,
                dimmed.y,
                dimmed.z,
            )
            self.ticked[label] = value
            return real(label, value)

        monkeypatch.setattr(link_objects_dialog, "checkbox", checkbox)
        real_text = imgui.text_disabled

        def text_disabled(text: str) -> None:
            self.notes.append(text)
            real_text(text)

        monkeypatch.setattr(imgui, "text_disabled", text_disabled)


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TreeUser]:
    """1/1/1 One is selected."""
    with tree_user(monkeypatch, files, tmp_path, "group addresses") as made:
        made.arrow("##gr1")
        made.arrow("##gr2")
        made.press("One")
        yield made


@pytest.fixture
def boxes(user: TreeUser, monkeypatch: pytest.MonkeyPatch) -> _Checkboxes:
    return _Checkboxes(monkeypatch)


def _ga(user: TreeUser, name: str = "One") -> int:
    return next(ga.id for ga in user.project.group_addresses if ga.name == name)


def _object(user: TreeUser, device: str, index: int = 0) -> ComObject:
    found = user.project.find_device_by_node_id(user.id(device))
    assert found is not None
    objects = sorted(found.get_visible_com_objects(), key=lambda co: co.number)
    return [co for co in objects if co.db_id is not None][index]


def _box(user: TreeUser, device: str, index: int = 0) -> str:
    return f"##link{_object(user, device, index).db_id}"


def _dialog(user: TreeUser) -> Any:
    return user.panel("group addresses")._link_objects_dialog


def _open(user: TreeUser) -> None:
    user.press(f"{S.GA_LINK_OBJECTS}##ga_toolbar")
    user.frames(12)


def _search(user: TreeUser, text: str) -> None:
    """Type ``text`` in place of what the search field holds."""
    if not imgui.get_io().want_text_input:
        # A click on a row took the keyboard from it.
        _dialog(user)._focus_filter = True
        user.frames(3)
    user.key(KEY.a, CTRL)
    imgui.get_io().add_input_characters_utf8(text)
    user.frames(3)
    assert _dialog(user)._filter == text


def _found(user: TreeUser) -> list[ComObject | str]:
    """What the list shows, also out of view: devices by their text, objects by their id."""
    lines = _dialog(user)._lines_shown()
    return [
        line.text if line.row is None else line.row.object.key.db_id
        for line in lines
        if not line.note
    ]


def _linked(user: TreeUser, address: str = "One") -> set[tuple[int, bool]]:
    links = user.project.get_assignments_for_ga(_ga(user, address))
    return {(link.com_object_id, link.is_sending) for link in links}


def _is_open() -> bool:
    return imgui.is_popup_open(
        "", imgui.PopupFlags_.any_popup_id | imgui.PopupFlags_.any_popup_level
    )


def _cannot_link(user: TreeUser) -> None:
    """The button is off: the dialog stays open and nothing is linked with it."""
    before, steps = _linked(user), user.steps()
    user.press(_LINK)
    assert _is_open()
    assert (_linked(user), user.steps()) == (before, steps)


def _db(co: ComObject) -> int:
    assert co.db_id is not None
    return co.db_id


def test_objects_of_several_devices_are_linked_in_one_step(
    user: TreeUser, boxes: _Checkboxes
) -> None:
    # Alpha's object sends on another address already.
    alpha, gamma = _object(user, "Alpha"), _object(user, "Gamma")
    assert user.project.link_com_object_to_ga(_db(alpha), _ga(user, "Two"))
    steps = user.steps()
    _open(user)
    _cannot_link(user)
    _search(user, f"#{alpha.number} ")
    user.press(_box(user, "Alpha"))
    user.press(_box(user, "Gamma"))
    assert user.label(_LINK).startswith(S.GA_LINK_OBJECTS_LINK(2).format(count=2))
    user.press(_LINK)
    # As with the "+": the first address of an object is the one it sends on.
    assert _linked(user) == {(_db(alpha), False), (_db(gamma), True)}
    assert user.steps() == steps + 1
    assert user.told == []
    user.frames(3)
    assert not _is_open()
    assert user.project.undo()
    assert _linked(user) == set()


def test_the_menu_of_one_group_address_opens_it(user: TreeUser) -> None:
    user.menu("Two", S.GA_LINK_OBJECTS)
    assert "1/1/2  Two" in user.texts
    user.press(S.BTN_CANCEL)
    # Not on several: they have a menu of their own.
    user.mark("One", "Two")
    user.press("Two", button=RIGHT)
    assert S.GA_LINK_OBJECTS not in user.drawn
    assert f"{S.GA_LINK_OBJECTS}##ga_toolbar" not in user.drawn


def test_the_search_finds_words_in_any_order(user: TreeUser) -> None:
    beta = _object(user, "Beta")
    device = user.project.find_device_by_node_id(user.id("Beta"))
    assert device is not None and device.individual_address
    word = beta.name.split()[0]
    _open(user)
    everything = _found(user)
    for name in (*_DEVICES, "Golf"):
        assert _db(_object(user, name)) in everything
    _search(user, f"{word.upper()} #{beta.number} bet {device.individual_address}")
    found = _found(user)
    assert found[0] == device_label(device)
    assert _db(beta) in found
    others = {co.db_id for co in device.get_visible_com_objects()}
    assert set(found[1:]) <= others
    _search(user, "no such object")
    assert _found(user) == []
    assert _dialog(user)._chosen == {}


def test_ticks_stay_while_another_search_is_typed(
    user: TreeUser, boxes: _Checkboxes
) -> None:
    _open(user)
    _search(user, "Alpha")
    user.press(_box(user, "Alpha"))
    _search(user, "Beta")
    assert _db(_object(user, "Alpha")) not in _found(user)
    user.press(_box(user, "Beta"))
    user.press(_LINK)
    assert {i for i, _ in _linked(user)} == {
        _db(_object(user, "Alpha")),
        _db(_object(user, "Beta")),
    }


def test_linked_objects_are_marked_and_cannot_be_ticked(
    user: TreeUser, boxes: _Checkboxes
) -> None:
    alpha = _object(user, "Alpha")
    assert user.project.link_com_object_to_ga(_db(alpha), _ga(user))
    _open(user)
    boxes.notes.clear()
    user.frames()
    label = user.label(_box(user, "Alpha"))
    assert boxes.ticked[label]
    assert S.GA_LINK_OBJECTS_LINKED in boxes.notes
    user.press(label)
    assert _dialog(user)._chosen == {}
    _cannot_link(user)


def test_another_size_is_gray_with_the_reason_and_can_be_chosen(
    user: TreeUser, boxes: _Checkboxes
) -> None:
    alpha = _object(user, "Alpha")
    assert alpha.object_size == "1 Bit"
    _open(user)
    # Without a data type nothing is known to differ.
    assert not boxes.gray[user.label(_box(user, "Alpha"))]
    # It gets one elsewhere while the dialog is open.
    user.project.set_group_address_dpt(_ga(user), "DPST-5-1")
    user.frames(2)
    boxes.notes.clear()
    user.frames()
    assert boxes.gray[user.label(_box(user, "Alpha"))]
    reason = S.GA_LINK_OBJECTS_OTHER_SIZE.format(size="1 Bit", address_size="1 Byte")
    assert reason in boxes.notes
    user.press(_box(user, "Alpha"))
    user.press(_LINK)
    assert _linked(user) == {(_db(alpha), True)}


def test_refused_objects_are_named_and_the_others_linked(
    user: TreeUser, boxes: _Checkboxes
) -> None:
    gone, busy = user.id("Gamma"), user.id("Beta")
    names = {}
    for name in ("Beta", "Gamma"):
        device = user.project.find_device_by_node_id(user.id(name))
        assert device is not None
        names[name] = device_label(device)
    _open(user)
    for name in ("Alpha", "Beta", "Gamma"):
        _search(user, name)
        user.press(_box(user, name))
    user.project.remove_device(gone)
    user.project.set_programming_guard(
        lambda node: "being programmed" if node in (None, busy) else None,
        user.told.append,
    )
    steps = user.steps()
    user.press(_LINK)
    assert _linked(user) == {(_db(_object(user, "Alpha")), True)}
    assert user.steps() == steps + 1
    (told,) = user.told
    first, beta, gamma = told.splitlines()
    assert first == S.GA_DROP_NOT_LINKED(2).format(count=2)
    assert beta.startswith(names["Beta"]) and beta.endswith(": being programmed")
    assert gamma.startswith(names["Gamma"])
    assert gamma.endswith(f": {S.GA_LINK_OBJECTS_GONE}")


def test_a_link_knx_secure_refuses_is_named(
    user: TreeUser, boxes: _Checkboxes, monkeypatch: pytest.MonkeyPatch
) -> None:
    beta = _db(_object(user, "Beta"))
    monkeypatch.setattr(
        user.project, "_link_would_unsecure", lambda object_id, _ga: object_id == beta
    )
    _open(user)
    for name in ("Alpha", "Beta"):
        _search(user, name)
        user.press(_box(user, name))
    steps = user.steps()
    user.press(_LINK)
    assert _linked(user) == {(_db(_object(user, "Alpha")), True)}
    assert user.steps() == steps + 1
    (told,) = user.told
    first, reason = told.split("\n", 1)
    assert first == S.GA_DROP_NOT_LINKED(1).format(count=1)
    assert reason.endswith(f": {M.GA_SECURE_REQUIRED}")


def test_an_object_linked_meanwhile_is_no_longer_chosen(
    user: TreeUser, boxes: _Checkboxes
) -> None:
    _open(user)
    user.press(_box(user, "Alpha"))
    assert user.project.link_com_object_to_ga(
        _db(_object(user, "Alpha")), _ga(user, "One")
    )
    user.frames(2)
    _cannot_link(user)


def test_it_closes_when_the_group_address_is_deleted(user: TreeUser) -> None:
    _open(user)
    assert _is_open()
    user.project.remove_group_address(_ga(user))
    user.frames(3)
    assert not _is_open()


def test_nothing_is_lost_while_another_task_has_the_project(
    user: TreeUser, boxes: _Checkboxes
) -> None:
    _open(user)
    user.press(_box(user, "Alpha"))
    before = _found(user)
    user.frames_while_busy()
    assert _found(user) == before
    user.press(_LINK)
    assert _linked(user) == {(_db(_object(user, "Alpha")), True)}


def test_linking_waits_for_the_project(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    from contextlib import nullcontext

    monkeypatch.setattr(user.project, "reading", lambda: nullcontext(False))
    assert not user.plugin._link_chosen(_ga(user), [])
    assert user.told == [S.GA_LINK_OBJECTS_BUSY]


def test_only_the_rows_in_view_are_drawn_on_a_phone_too(
    user: TreeUser, boxes: _Checkboxes
) -> None:
    """All within the screen, and the buttons in reach."""
    io = imgui.get_io()
    size = imgui.ImVec2(io.display_size.x, io.display_size.y)
    io.display_size = imgui.ImVec2(360.0, 640.0)
    try:
        _open(user)
        dialog = _dialog(user)
        dialog._rows = dialog._rows * 200
        dialog._lines = None
        boxes.ticked.clear()
        user.frames(4)
        assert len(dialog._lines) > 1000
        assert 0 < len(boxes.ticked) < 60
        for name in (_LINK, S.BTN_CANCEL):
            low, high = user.drawn[user.label(name)]
            assert low.x >= 0 and high.x <= 360 and high.y <= 640
    finally:
        io.display_size = size
