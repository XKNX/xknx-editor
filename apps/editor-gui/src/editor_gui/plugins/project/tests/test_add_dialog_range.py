"""The "Add …" dialogs refuse a start, count or capacity out of range, and a start with too little
room behind it: the reason is shown, what was typed stays and nothing is added. With real clicks
and keys on the trees of a real project."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import add_dialog
from editor_gui.plugins.project.ui.add_dialog import (
    AddDialog,
    AddRequest,
    AddRow,
)
from editor_gui.plugins.project.ui.group_addresses import (
    TOOLBAR_ID,
    chosen_start_range,
    fit_from_start,
    group_choice,
)
from editor_gui.widgets.tests._tree_input import TreeInput, input_context
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.paste import Allocation
from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo

from ._tree_user import CTRL, KEY, TreeUser, build_project, tree_user

# Each dialog with numbers: its tree, the way to it, and the numbers "Start with" takes.
_DIALOGS = {
    "areas": (
        "topology",
        ("##area_ctx", S.SPACES_ADD_MENU, S.TOPOLOGY_ADD_AREAS),
        (1, 15),
    ),
    "lines": (
        "topology",
        ("##area_2", S.SPACES_ADD_MENU, S.TOPOLOGY_ADD_LINES),
        (1, 15),
    ),
    "main groups": (
        "group addresses",
        (f"{S.GA_ADD_MAIN_GROUPS}{TOOLBAR_ID}",),
        (0, 31),
    ),
    "middle groups": ("group addresses", ("##gr1", S.GA_ADD_MIDDLE_GROUPS), (0, 7)),
    "group addresses": (
        "group addresses",
        (f"{S.GA_ADD_GROUP_ADDRESSES}{TOOLBAR_ID}",),
        (0, 255),
    ),
}


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


class _Fields:
    """Where the dialog's radio buttons and number fields are, and the reason it shows."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.at: dict[str, tuple[float, float]] = {}
        self.told: list[str] = []

        def note(module: Any, name: str) -> None:
            real = getattr(module, name)

            def draw(label: str, *args: Any, **kwargs: Any) -> Any:
                result = real(label, *args, **kwargs)
                low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                self.at[label] = low.x + 8, (low.y + high.y) / 2
                return result

            monkeypatch.setattr(module, name, draw)

        note(imgui, "input_text")
        note(imgui, "input_int")
        note(imgui, "button")
        note(add_dialog, "radio_beside_field")
        note(add_dialog, "radio_button")
        colored, real_text = imgui.text_colored, add_dialog.status_text

        def text_colored(color: Any, text: str) -> None:
            self.told.append(text)
            colored(color, text)

        def status_text(text: str, kind: str) -> None:
            self.told.append(text)
            real_text(text, kind)

        monkeypatch.setattr(imgui, "text_colored", text_colored)
        monkeypatch.setattr(add_dialog, "status_text", status_text)

    def click(self, user: TreeInput, label: str) -> None:
        user.frames()
        imgui.get_io().add_mouse_pos_event(*self.at[label])
        user.frames(2)
        user.button(True)
        user.button(False)
        user.frames(25)

    def type(self, user: TreeInput, label: str, text: str) -> None:
        """Replace what is in the field ``label``; it keeps the keyboard."""
        self.click(user, label)
        user.key(KEY.a, CTRL)
        if text:
            imgui.get_io().add_input_characters_utf8(text)
            user.frames(2)
        else:
            user.key(KEY.delete)

    def reason(self, user: TreeInput) -> str:
        self.told.clear()
        user.frames()
        return "\n".join(self.told)


_START = "##add_start"
_START_WITH = f"{S.PASTE_START_WITH}##add"


def _allowed(name: str, low: object, high: object) -> str:
    return M.RANGE_ALLOWED.format(field=name, low=low, high=high)


def _open(user: TreeUser, dialog: str) -> Any:
    tree, path, _range = _DIALOGS[dialog]
    if dialog == "areas":
        # The backbone is no row of its own while it has no device.
        user.panel(tree)._start_add_areas()
        user.frames(12)
    elif len(path) > 1:
        user.menu(*path)
    else:
        user.press(path[0])
    return user.panel(tree)._adder


@pytest.mark.parametrize("way", ["mouse", "enter"])
@pytest.mark.parametrize("dialog", _DIALOGS)
def test_a_start_out_of_range_adds_nothing(
    files: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    dialog: str,
    way: str,
) -> None:
    fields = _Fields(monkeypatch)
    tree, _path, (low, high) = _DIALOGS[dialog]
    with tree_user(monkeypatch, files, tmp_path, tree) as user:
        before, steps = user.state(), user.steps()
        adder = _open(user, dialog)
        fields.click(user, _START_WITH)
        for text in ("300", "-5", "", str(high + 1), "4294967301", "+1"):
            fields.type(user, _START, text)
            # Changed since the reason was shown.
            assert fields.reason(user) == ""
            if way == "enter":
                user.key(KEY.enter)
            else:
                fields.click(user, S.BTN_OK)
            assert fields.reason(user) == _allowed(S.PASTE_START_WITH, low, high)
            assert adder.start_text == text
            assert user.open_menus == 1
            assert (user.state(), user.steps()) == (before, steps)
        # The last number it takes is one more element.
        fields.type(user, _START, str(high))
        user.hit(KEY.enter)
        assert user.open_menus == 0
        assert user.steps() == steps + 1 and user.state() != before


@pytest.mark.parametrize("dialog", _DIALOGS)
def test_too_little_room_from_the_start_is_told_before_anything_is_added(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dialog: str
) -> None:
    fields = _Fields(monkeypatch)
    tree, _path, (_low, high) = _DIALOGS[dialog]
    with tree_user(monkeypatch, files, tmp_path, tree) as user:
        before, steps = user.state(), user.steps()
        _open(user, dialog)
        fields.click(user, _START_WITH)
        fields.type(user, "##count", "2")
        fields.type(user, _START, str(high))
        fields.click(user, S.BTN_OK)
        assert fields.reason(user) == S.NO_ROOM_FROM.format(start=high)
        assert (user.state(), user.steps()) == (before, steps)
        assert user.open_menus == 1
        fields.type(user, _START, str(high - 1))
        fields.click(user, S.BTN_OK)
        assert user.open_menus == 0
        assert user.steps() == steps + 1


def test_a_start_that_is_not_chosen_does_not_matter(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fields = _Fields(monkeypatch)
    with tree_user(monkeypatch, files, tmp_path, "topology") as user:
        steps = user.steps()
        _open(user, "lines")
        fields.click(user, _START_WITH)
        fields.type(user, _START, "20")
        fields.click(user, S.PASTE_APPEND)
        fields.click(user, S.BTN_OK)
        assert user.open_menus == 0
        assert user.steps() == steps + 1


def test_group_addresses_of_a_function_refuse_a_start_out_of_range(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fields = _Fields(monkeypatch)
    with tree_user(monkeypatch, files, tmp_path, "buildings") as user:
        before = user.groups()
        panel = user.panel("buildings")
        spaces = list(user.project.get_space_tree())
        for space in spaces:
            spaces.extend(space.children)
        (light,) = [function for space in spaces for function in space.functions]
        panel._start_add_function_gas(light)
        user.frames(12)
        fields.click(user, _START_WITH)
        fields.type(user, _START, "300")
        user.key(KEY.enter)
        assert fields.reason(user) == _allowed(S.PASTE_START_WITH, 0, 255)
        fields.type(user, "##count", "2")
        fields.type(user, _START, "255")
        user.key(KEY.enter)
        assert fields.reason(user) == S.NO_ROOM_FROM.format(start=255)
        assert user.groups() == before
        fields.type(user, _START, "254")
        user.hit(KEY.enter)
        added = {text.split()[0] for text in set(user.groups()) - set(before)}
        assert added == {"1/1/254", "1/1/255"}


# -- the dialog on its own ---------------------------------------------------------------------


class _Dialog(TreeInput):
    def __init__(self, monkeypatch: pytest.MonkeyPatch, **options: Any) -> None:
        self.fields = _Fields(monkeypatch)
        # Ctrl+A selects on every system.
        imgui.get_io().config_mac_osx_behaviors = False
        self.dialog = AddDialog("test")
        self.added: list[AddRequest] = []
        super().__init__(self.dialog.render, "Tree")
        self.dialog.open("Add", "here", self.added.append, **options)
        self.frames(12)

    def type(self, label: str, text: str) -> None:
        self.fields.type(self, label, text)

    def ok(self) -> str:
        """Click OK; the reason it is refused."""
        self.fields.click(self, S.BTN_OK)
        return self.fields.reason(self)


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., _Dialog]]:
    with input_context():
        yield lambda **options: _Dialog(monkeypatch, **options)


@pytest.mark.parametrize(
    ("label", "name", "highest"),
    [("##count", S.SPACES_COUNT, 100), ("##capacity", S.ADD_CAPACITY, 65535)],
)
def test_a_count_or_capacity_out_of_range_is_refused(
    opened: Callable[..., _Dialog], label: str, name: str, highest: int
) -> None:
    user = opened(capacity=10)
    for text in ("0", "-3", str(highest + 1), "4294967301", "1.5", ""):
        user.type(label, text)
        assert user.ok() == _allowed(name, 1, highest)
        assert user.added == []
        row = user.dialog.request.rows[0]
        assert text in (row.count_text, row.capacity_text)
    user.type(label, str(highest))
    assert user.ok() == ""
    (request,) = user.added
    assert highest in (request.rows[0].count, request.rows[0].capacity)


@pytest.mark.parametrize(
    ("label", "highest"), [("##count", 100), ("##capacity", 65535)]
)
def test_the_buttons_of_a_count_or_capacity_stay_in_range(
    opened: Callable[..., _Dialog], label: str, highest: int
) -> None:
    user = opened(capacity=10)

    def number() -> int:
        row = user.dialog.request.rows[0]
        return row.count if label == "##count" else row.capacity

    for text, button, expected in (
        ("5", "+", 6),
        ("5", "-", 4),
        ("1", "-", 1),
        (str(highest), "+", highest),
        ("4294967301", "+", highest),
        ("", "-", 1),
    ):
        user.type(label, text)
        user.fields.click(user, f"{button}{label}")
        assert number() == expected
    assert user.ok() == ""


def test_the_rows_together_never_ask_for_more_than_there_is_room_for(
    opened: Callable[..., _Dialog],
) -> None:
    user = opened(limit=5)
    rows = user.dialog.request.rows
    # The minus button of a row makes no room for the others.
    for _ in range(3):
        user.fields.click(user, "-##count")
    user.fields.click(user, S.ADD_ROW)
    user.type("##count", "9")
    assert M.ADD_LIMIT_REACHED in user.fields.reason(user)
    assert [row.count for row in rows] == [1, 4]
    # Leaving the field shows the number that is left.
    user.key(KEY.tab)
    assert rows[1].count_text is None
    assert user.ok() == ""
    assert [row.count for row in user.added[0].rows] == [1, 4]


def test_everything_out_of_range_is_named(opened: Callable[..., _Dialog]) -> None:
    user = opened(capacity=10, numbered=True, start_range=(1, 15))
    user.fields.click(user, _START_WITH)
    user.type("##count", "101")
    user.type("##capacity", "0")
    user.type(_START, "")
    assert user.ok().splitlines() == [
        _allowed(S.SPACES_COUNT, 1, 100),
        _allowed(S.ADD_CAPACITY, 1, 65535),
        _allowed(S.PASTE_START_WITH, 1, 15),
    ]


@pytest.mark.parametrize(
    ("text", "button", "shown"),
    [
        ("5", "+", "6"),
        ("5", "-", "4"),
        ("15", "+", "15"),
        ("1", "-", "1"),
        ("300", "+", "15"),
        ("", "+", "1"),
    ],
)
def test_the_buttons_of_the_start_stay_in_range(
    opened: Callable[..., _Dialog], text: str, button: str, shown: str
) -> None:
    user = opened(numbered=True, start_range=(1, 15))
    user.fields.click(user, _START_WITH)
    user.type(_START, text)
    user.fields.click(user, f"{button}{_START}")
    assert user.ok() == ""
    assert user.added[0].start_with == int(shown)


def test_an_untouched_start_is_the_first_number_of_the_rows(
    opened: Callable[..., _Dialog],
) -> None:
    user = opened(numbered=True, start_range=lambda rows: (len(rows) * 100, 999))
    user.fields.click(user, _START_WITH)
    user.fields.click(user, S.ADD_ROW)
    assert user.ok() == ""
    assert user.added[0].start_with == 200


# -- the groups of the free style --------------------------------------------------------------


def _range(id_: int, start: int, end: int, *used: int) -> GroupRangeInfo:
    addresses = [
        GroupAddressInfo(n, n, str(n), "", None, [], "", "", False) for n in used
    ]
    return GroupRangeInfo(id_, f"Range {id_}", start, end, [], addresses)


def test_in_the_free_style_the_start_is_in_the_group_chosen() -> None:
    groups = [_range(1, 1, 99, 98), _range(2, 5000, 5099)]
    free = GroupAddressStyle.FREE

    def allowed(*choices: str) -> tuple[int, int]:
        return chosen_start_range(groups, [AddRow(choice=c) for c in choices], free)

    assert allowed("1") == (1, 99)
    assert allowed("2") == (5000, 5099)
    # Rows for several groups: each has to have the room.
    assert allowed("1", "2") == (1, 5099)

    def fits(start: int, *rows: tuple[str, int]) -> bool:
        request = AddRequest(
            [AddRow(count, choice=choice) for choice, count in rows],
            Allocation.START_WITH,
            start,
        )
        return fit_from_start(request, group_choice(groups), groups, free)

    assert fits(97, ("1", 2)) and not fits(98, ("1", 2))
    # The rows of one group share its room.
    assert not fits(5099, ("2", 1), ("2", 1)) and fits(5098, ("2", 1), ("2", 1))
    assert fits(50, ("1", 1), ("2", 1)) and not fits(100, ("1", 1), ("2", 1))
    # A group that is gone is told when adding.
    assert fits(5000, ("3", 1))


def test_the_reserved_address_is_no_start() -> None:
    three = GroupAddressStyle.THREE_LEVEL
    groups = [_range(1, 0, 255), _range(2, 0x900, 0x9FF)]
    assert chosen_start_range(groups, [AddRow(choice="1")], three) == (1, 255)
    assert chosen_start_range(groups, [AddRow(choice="2")], three) == (0, 255)
