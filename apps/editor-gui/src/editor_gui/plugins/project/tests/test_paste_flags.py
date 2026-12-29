"""Pasting links leaves the target the flags it needs, and leaves out objects of another size:
with a real mouse and keyboard on the Group Objects table.

The test device has two channels, each with an object that receives (C W U, like an actuator's) and
one that sends (C R T U, like a push-button's)."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import astuple
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.tests import object_drop_support
from editor_gui.widgets.group_objects_widgets import _sizes_differ
from editor_gui.widgets.strings import S
from editor_gui.widgets.tests._tree_input import RIGHT, input_context
from xknxeditor.app.device import ComObject, Device
from xknxeditor.app.plugins.project.tests._light import DIM_STEPS, make_dimming

from ._tree_user import CTRL, KEY
from .object_drop_support import _TREE, _User

files = object_drop_support.files

BUTTON, KEYS, MENU = "button", "keys", "menu"
# Two objects of the first channel, and the same of the second.
IN_1, OUT_1 = "M-100_MI-1_O-2-1_R-2", "M-100_MI-1_O-2-0_R-1"
IN_2, OUT_2 = "M-200_MI-1_O-2-1_R-2", "M-200_MI-1_O-2-0_R-1"


class _Pasting(_User):
    def __init__(self, *args: Any) -> None:
        # Of each object by its id, the place of its name.
        self.names: dict[str, tuple[imgui.ImVec2, imgui.ImVec2]] = {}
        super().__init__(*args)
        real = self.table._render_row_context_menu

        def menu(device: Device, co: ComObject, get_links: Any) -> None:
            self.names[co.id] = (imgui.get_item_rect_min(), imgui.get_item_rect_max())
            real(device, co, get_links)

        self.table._render_row_context_menu = menu

    def of(self, suffix: str) -> ComObject:
        (found,) = [co for co in self.objects if co.id.endswith(suffix)]
        return found

    def flags(self, co: ComObject) -> str:
        """The flags as the project stores them once the device is built again."""
        found = self.device.find_com_object(co.id)
        assert found is not None
        return "".join(
            letter
            for letter, on in zip("CRWTUI", astuple(found.flags), strict=False)
            if on
        )

    def row_menu(self, co: ComObject, item: str) -> None:
        """Choose ``item`` in the menu of the row of ``co``."""
        self.frames()
        low, high = self.names[co.id]
        self.point(low.x + 5, (low.y + high.y) / 2)
        self.button(True, RIGHT)
        self.button(False, RIGHT)
        self.frames(25)
        self.press(item)

    def keyed(self, key: imgui.Key) -> None:
        """Ctrl and ``key`` with the table clicked before, beside its rows."""
        area = self.table_window.inner_rect
        self.point(area.max.x - 30, area.max.y - 5)
        self.button(True)
        self.button(False)
        self.frames(25)
        self.key(key, CTRL)

    def copy(self, way: str, *sources: ComObject) -> None:
        if way == MENU:
            (source,) = sources
            self.row_menu(source, "Copy Links")
            return
        self.check(*sources)
        if way == BUTTON:
            self.press(f"Copy Links ({len(sources)})")
        else:
            self.keyed(KEY.c)
        assert len(self.table._link_clipboard) == len(sources)

    def paste(self, way: str, *targets: ComObject) -> None:
        if way == MENU:
            (target,) = targets
            self.row_menu(target, "Paste Links")
            return
        self.check(*targets)
        if way == BUTTON:
            count = min(len(targets), len(self.table._link_clipboard))
            self.press(f"Paste Links ({count})")
        else:
            self.keyed(KEY.v)

    def link(self, co: ComObject, name: str) -> None:
        (ga_id,) = [ga.id for ga in self.project.group_addresses if ga.name == name]
        assert co.db_id is not None
        assert self.project.link_com_object_to_ga(co.db_id, ga_id, is_sending=True)

    def set_flags(self, co: ComObject, **flags: bool) -> None:
        for name, value in flags.items():
            self.project.set_flag(self.device, co.id, name, value)


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_Pasting]:
    with input_context():
        made = _Pasting(monkeypatch, files, tmp_path, _TREE)
        made.frames(3)
        try:
            yield made
        finally:
            made.project.close()


ways = pytest.mark.parametrize("way", [BUTTON, KEYS, MENU])
merges = pytest.mark.parametrize("merge", [False, True], ids=["replace", "merge"])


@ways
@merges
@pytest.mark.parametrize(
    ("source", "target", "kept"),
    [(OUT_1, IN_2, "CWU"), (IN_1, OUT_2, "CRTU")],
    ids=["button to actuator", "actuator to button"],
)
def test_a_target_with_other_flags_in_its_product_keeps_them(
    user: _Pasting, way: str, merge: bool, source: str, target: str, kept: str
) -> None:
    user.table._paste_merge = merge
    user.link(user.of(source), "One")
    user.link(user.of(target), "Two")
    user.copy(way, user.of(source))
    steps = user.steps()
    user.paste(way, user.of(target))
    assert user.links(user.of(target)) == [["Two*", "One"] if merge else ["One*"]]
    assert user.flags(user.of(target)) == kept
    assert user.told == []
    assert user.steps() == steps + 1
    assert user.project.undo()
    assert user.links(user.of(target)) == [["Two*"]]
    assert user.flags(user.of(target)) == kept


@ways
@merges
def test_flags_set_by_hand_go_along_between_two_channels(
    user: _Pasting, way: str, merge: bool
) -> None:
    user.table._paste_merge = merge
    user.link(user.of(OUT_1), "One")
    user.set_flags(user.of(OUT_1), read=False, read_on_init=True)
    user.copy(way, user.of(OUT_1))
    steps = user.steps()
    user.paste(way, user.of(OUT_2))
    assert user.links(user.of(OUT_2)) == [["One*"]]
    assert user.flags(user.of(OUT_2)) == "CTUI"
    assert user.steps() == steps + 1
    assert user.project.undo()
    assert user.links(user.of(OUT_2)) == [[]]
    assert user.flags(user.of(OUT_2)) == "CRTU"


def test_flags_set_by_hand_do_not_make_two_products_alike(user: _Pasting) -> None:
    """The target looks like the source, but is another kind of object, and the other way."""
    user.link(user.of(OUT_1), "One")
    user.set_flags(user.of(IN_2), read=True, write=False, transmit=True)
    user.copy(MENU, user.of(OUT_1))
    user.set_flags(user.of(IN_2), transmit=False)
    user.paste(MENU, user.of(IN_2))
    assert user.flags(user.of(IN_2)) == "CRU"


def test_flags_go_along_between_two_like_devices(user: _Pasting) -> None:
    user.link(user.of(OUT_1), "One")
    user.set_flags(user.of(OUT_1), update=False)
    user.copy(MENU, user.of(OUT_1))
    beta = user.project.find_device_by_node_id(user.id("Beta"))
    assert beta is not None
    target = next(co for co in beta.get_visible_com_objects() if co.id.endswith(OUT_1))
    assert target.flags.update
    user.table._paste_to_object(beta, target)
    assert not target.flags.update
    assert user.links(target) == [["One*"]]


def test_a_locked_flag_stays(user: _Pasting) -> None:
    user.link(user.of(OUT_1), "One")
    user.set_flags(user.of(OUT_1), read=False, update=False)
    target = user.of(OUT_2)
    target.flags.read_locked = True
    user.copy(MENU, user.of(OUT_1))
    user.paste(MENU, target)
    assert user.flags(target) == "CRT"
    assert user.links(target) == [["One*"]]


def test_an_object_of_an_unknown_product_keeps_its_flags(
    user: _Pasting, monkeypatch: pytest.MonkeyPatch
) -> None:
    user.link(user.of(OUT_1), "One")
    user.set_flags(user.of(OUT_1), read=False)
    monkeypatch.setattr(user.table, "_product_flags", lambda _device, _ids: {})
    user.copy(MENU, user.of(OUT_1))
    user.paste(MENU, user.of(OUT_2))
    assert user.links(user.of(OUT_2)) == [["One*"]]
    assert user.flags(user.of(OUT_2)) == "CRTU"


def _numbers(copied: int, targets: int, pasted: int) -> str:
    return S.PASTE_NUMBERS_DIFFER.format(copied=copied, targets=targets, pasted=pasted)


@pytest.mark.parametrize("way", [BUTTON, KEYS])
def test_it_is_told_how_many_were_pasted(user: _Pasting, way: str) -> None:
    user.link(user.of(IN_1), "One")
    user.link(user.of(OUT_1), "Two")
    user.copy(way, user.of(IN_1), user.of(OUT_1))
    user.paste(way, user.of(IN_2))
    assert user.links(user.of(IN_2), user.of(OUT_2)) == [["One*"], []]
    assert user.told == [_numbers(2, 1, 1)]
    user.copy(way, user.of(IN_1))
    user.paste(way, user.of(IN_2), user.of(OUT_2))
    assert user.links(user.of(OUT_2)) == [[]]
    assert user.told[1:] == [_numbers(1, 2, 1)]


def test_the_menu_tells_that_only_the_first_was_pasted(user: _Pasting) -> None:
    user.link(user.of(IN_1), "One")
    user.copy(BUTTON, user.of(IN_1), user.of(OUT_1))
    user.paste(MENU, user.of(IN_2))
    assert user.links(user.of(IN_2)) == [["One*"]]
    assert user.told == [_numbers(2, 1, 1)]


@pytest.fixture
def dimming(user: _Pasting) -> _Pasting:
    """The first channel dims: its second object has 4 bits."""
    make_dimming(user.project, user.device.node_id)
    user.frames(3)
    return user


@ways
@merges
def test_an_object_of_another_size_is_left_out(
    dimming: _Pasting, way: str, merge: bool
) -> None:
    user = dimming
    user.table._paste_merge = merge
    steps_of = user.of(DIM_STEPS)
    (source,) = [
        co for co in user.objects if co.object_size == "1 Bit" and co.id != steps_of.id
    ][:1]
    assert steps_of.object_size == "4 Bit"
    user.link(source, "One")
    user.link(steps_of, "Two")
    user.set_flags(steps_of, read_on_init=True)
    flags = user.flags(steps_of)
    user.copy(way, source)
    user.paste(way, steps_of)
    assert user.links(steps_of) == [["Two*"]]
    assert user.flags(steps_of) == flags
    (told,) = user.told
    headline, pair = told.split("\n")
    assert headline == S.PASTE_SIZES_DIFFER(1).format(count=1)
    assert pair.startswith(f"#{source.number} {source.name}")
    assert f"(1 Bit) → #{steps_of.number} {steps_of.name}" in pair
    assert pair.endswith("(4 Bit)")


def test_one_message_tells_everything(dimming: _Pasting) -> None:
    """A deleted address, another size and another number of objects."""
    user = dimming
    steps_of, switching, value = user.objects
    assert [co.object_size for co in user.objects] == ["4 Bit", "1 Bit", "1 Byte"]
    user.link(steps_of, "One")
    user.link(value, "Two")
    user.link(switching, "Three")
    user.copy(BUTTON, steps_of, value)
    (gone,) = [ga for ga in user.project.group_addresses if ga.name == "One"]
    user.project.remove_group_address(gone.id)
    user.paste(BUTTON, steps_of, switching, value)
    (told,) = user.told
    lines = told.split("\n")
    assert lines[0] == _numbers(2, 3, 0)
    assert lines[1] == S.PASTE_SIZES_DIFFER(1).format(count=1)
    assert lines[2].startswith(f"#{value.number} ")
    assert lines[3:5] == [S.PASTE_ADDRESSES_GONE(1).format(count=1), "1/1/1 One"]
    assert lines[5] == S.PASTE_LINKS_KEPT(1).format(count=1) and len(lines) == 7
    assert user.links(switching) == [["Three*"]]


@pytest.mark.parametrize(
    ("first", "second", "differ"),
    [
        ("1 Bit", "4 Bit", True),
        ("1 Byte", "2 Bytes", True),
        ("1 Bit", "1 Bit", False),
        ("", "4 Bit", False),
        ("1 Bit", "", False),
        ("LegacyVarData", "4 Bytes", False),
    ],
)
def test_only_known_sizes_differ(first: str, second: str, differ: bool) -> None:
    assert _sizes_differ(first, second) is differ


def test_the_hints_say_what_is_taken_over(
    user: _Pasting, monkeypatch: pytest.MonkeyPatch
) -> None:
    from editor_gui.widgets import group_objects_widgets as widgets

    shown: list[str] = []
    real: Callable[[str], Any] = widgets.wrapped_tooltip

    def tooltip(text: str) -> None:
        shown.append(text)
        real(text)

    monkeypatch.setattr(widgets, "wrapped_tooltip", tooltip)
    user.copy(BUTTON, user.of(OUT_1))
    for label, hint in (
        ("Paste Links (1)", S.GROUP_OBJECTS_PASTE_LINKS_HINT),
        (S.GROUP_OBJECTS_PASTE_MERGE, S.GROUP_OBJECTS_PASTE_MERGE_HINT),
    ):
        shown.clear()
        user._to(label)
        assert shown[-1] == f"{hint}\n{S.GROUP_OBJECTS_PASTE_FLAGS_HINT}"
