"""Group addresses dragged from their tree onto the rows of the Group Objects table, with a real
mouse and keyboard: what is linked, in which order, what is not accepted, and what is told."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.device import ComObject, Device, com_object_display_name
from editor_gui.plugins.project.messages import S
from editor_gui.widgets import group_objects_widgets

from ._tree_user import CTRL, SHIFT, TreeUser, build_project
from .test_bulk_undo import _reserve

_TREE = "group addresses"
_TABLE = "group objects"


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


class _User(TreeUser):
    """The user at a tree, with the group objects of Alpha in the table below it."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, files: Path, folder: Path, tree: str
    ) -> None:
        # Of each row by the number of its object, the place of its checkbox.
        self.boxes: dict[str, tuple[imgui.ImVec2, imgui.ImVec2]] = {}
        real = group_objects_widgets.checkbox

        def checkbox(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real(label, *args, **kwargs)
            self.boxes[label] = (imgui.get_item_rect_min(), imgui.get_item_rect_max())
            return result

        monkeypatch.setattr(group_objects_widgets, "checkbox", checkbox)
        super().__init__(monkeypatch, files, folder, tree, _TABLE)

    def panel(self, tree: str) -> Any:
        return self if tree == _TABLE else super().panel(tree)

    @property
    def table(self) -> Any:
        return self.plugin._configure_panel._group_objects_table

    @property
    def device(self) -> Device:
        device = self.project.find_device_by_node_id(self.id("Alpha"))
        assert device is not None
        return device

    def render(self) -> None:
        self.boxes.clear()
        self.table.render(
            self.device,
            self.device.get_visible_com_objects(),
            self.plugin._links_for_com_object,
            self.plugin._all_group_addresses,
        )

    # -- the table -----------------------------------------------------------------------------

    @property
    def objects(self) -> list[ComObject]:
        return self.device.get_visible_com_objects()

    def check(self, *objects: ComObject) -> None:
        self.table._selected = {co.id for co in objects}
        self.frames()

    @property
    def table_window(self) -> Any:
        """The window the table scrolls in."""
        return next(
            window
            for window in imgui.get_current_context().windows
            if "##group_objects" in window.name and window.active
        )

    def box(self, co: ComObject, flag: str = "") -> tuple[float, float]:
        """The middle of the checkbox of the row of ``co`` (or of its ``flag``)."""
        row = f"{self.device.node_id}_{co.id}"
        low, high = self.boxes[f"##{row}_{flag}" if flag else f"##sel_{row}"]
        return (low.x + high.x) / 2, (low.y + high.y) / 2

    def carry(self, name: str) -> None:
        """Take the row ``name`` of the tree with the mouse."""
        self._to(name)
        self.button(True)
        pos = imgui.get_io().mouse_pos
        self.point(pos.x + 12, pos.y + 4)

    def point(self, x: float, y: float) -> None:
        imgui.get_io().add_mouse_pos_event(x, y)
        self.frames(2)

    def hover(self, co: ComObject, x: float | None = None) -> None:
        """Move over the row of ``co``, at ``x`` in the table."""
        at, y = self.box(co)
        self.point(at if x is None else self.table_window.inner_rect.min.x + x, y)

    @property
    def lit(self) -> bool:
        """Whether the place under the pointer lights up as one that takes the drop."""
        return internal.is_drag_drop_payload_being_accepted()

    @property
    def not_allowed(self) -> bool:
        return imgui.get_mouse_cursor() == imgui.MouseCursor_.not_allowed

    def let_go(self) -> None:
        self.button(False)
        self.frames(3)

    def drop(self, name: str, co: ComObject) -> bool:
        """Drag the row ``name`` onto the row of ``co``; whether it was accepted."""
        self.carry(name)
        self.hover(co)
        lit = self.lit
        assert self.not_allowed is not lit
        self.let_go()
        return lit

    def links(self, *objects: ComObject) -> list[list[str]]:
        """The names of the group addresses of each object as linked, the sending one with "*"."""
        names = {ga.id: ga.name for ga in self.project.group_addresses}
        return [
            [
                names[link.group_address_id] + "*" * link.is_sending
                for link in sorted(
                    self.project.get_links_for_com_object(co.db_id or 0),
                    key=lambda link: link.id,
                )
            ]
            for co in objects
        ]

    def add_addresses(self, count: int) -> list[int]:
        """New group addresses, 2/1/10 "New 10" and on; their ids."""
        made = [
            self.project.create_group_address(f"2/1/{number}", f"New {number}")
            for number in range(10, 10 + count)
        ]
        return [ga_id for ga_id in made if ga_id is not None]

    def types(self) -> dict[str, str | None]:
        return {ga.name: ga.datapoint_type for ga in self.project.group_addresses}


def _user(
    monkeypatch: pytest.MonkeyPatch, files: Path, folder: Path, tree: str
) -> Iterator[_User]:
    from editor_gui.plugins.project.ui import paste_special
    from editor_gui.widgets.tests._tree_input import input_context

    paste_special._Clipboard.copied = None  # pyright: ignore[reportPrivateUsage]
    with input_context():
        made = _User(monkeypatch, files, folder, tree)
        try:
            yield made
        finally:
            made.project.close()


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_User]:
    for made in _user(monkeypatch, files, tmp_path, _TREE):
        for row in ("##gr1", "##gr2", "##gr3", "##gr4", "##gr5"):
            made.arrow(row)
        yield made


def _refuse_security(user: _User, *objects: ComObject) -> None:
    """These objects require KNX Secure, and their device is commissioned in the clear."""
    ids = {co.db_id for co in objects}
    user.project.com_object_requires_security = lambda db_id: db_id in ids  # type: ignore[method-assign]


# -- one address -------------------------------------------------------------------------------


def test_an_address_is_linked_as_with_the_plus(user: _User) -> None:
    co, other = user.objects[:2]
    steps = user.steps()
    assert user.drop("One", co)
    # The first one sends, and gets the type of the object.
    assert user.links(co, other) == [["One*"], []]
    assert user.types()["One"] == co.dpt.token is not None
    assert user.steps() == steps + 1
    dropped = user.project.history()[0].display_text
    assert user.drop("Two", co)
    assert user.links(co) == [["One*", "Two"]]
    assert user.steps() == steps + 2

    # Each is one step, named as the plus names it.
    assert user.project.undo() and user.project.undo()
    assert user.links(co) == [[]]
    assert user.types()["One"] is None
    one = next(ga.id for ga in user.project.group_addresses if ga.name == "One")
    user.table._on_link(co.db_id, one)
    assert user.project.history()[0].display_text == dropped
    assert user.links(co) == [["One*"]]
    assert user.told == []


@pytest.mark.parametrize("place", [3, 0.25, 0.5, 0.75, -3])
def test_the_whole_row_takes_the_drop_and_lights_up(user: _User, place: float) -> None:
    co = user.objects[1]
    area = user.table_window.inner_rect
    width = area.max.x - area.min.x
    x = place * width if 0 < place < 1 else place % width
    user.carry("One")
    user.hover(co, x)
    assert user.lit and not user.not_allowed
    rect = imgui.get_current_context().drag_drop_target_rect
    assert (rect.min.x, rect.max.x) == (area.min.x, area.max.x)
    # As high as the row: the next one begins where it ends.
    _, above = user.box(user.objects[0])
    _, y = user.box(co)
    assert rect.max.y - rect.min.y == pytest.approx(y - above, abs=1)
    assert rect.min.y < y < rect.max.y
    user.let_go()
    assert user.links(*user.objects[:3]) == [[], ["One*"], []]


def test_the_second_line_of_a_name_takes_the_drop(
    user: _User, monkeypatch: pytest.MonkeyPatch
) -> None:
    long = "Buttons 1/2 beside the door to the garden, " * 4
    monkeypatch.setattr(
        group_objects_widgets,
        "com_object_display_name",
        lambda co: f"{long}{co.number}",  # pyright: ignore[reportUnknownLambdaType]
    )
    user.frames(3)
    first, second = user.objects[:2]
    x, top = user.box(first)
    _, below = user.box(second)
    assert below - top > 3 * imgui.get_text_line_height()
    user.carry("One")
    user.point(x + 80, below - 1.5 * imgui.get_text_line_height())
    assert user.lit
    user.let_go()
    assert user.links(first, second) == [["One*"], []]


def test_nothing_is_linked_beside_the_rows(user: _User) -> None:
    user.carry("One")
    area = user.table_window.inner_rect
    user.point(area.min.x + 60, area.min.y + 5)
    assert not user.lit
    user.let_go()
    assert not any(user.links(*user.objects))
    # Below the last row of a short list.
    user.table._object_search = com_object_display_name(user.objects[0])
    user.frames(2)
    user.carry("One")
    user.point(area.min.x + 60, area.max.y - 20)
    assert not user.lit
    user.let_go()
    assert not any(user.links(*user.objects))


def test_a_search_without_results_takes_nothing(user: _User) -> None:
    user.table._object_search = "no such object"
    user.frames(2)
    user.carry("One")
    area = user.table_window.inner_rect
    user.point(area.min.x + 60, (area.min.y + area.max.y) / 2)
    assert not user.lit
    user.let_go()
    assert not any(user.links(*user.objects))


@pytest.mark.parametrize("held", [CTRL, SHIFT])
def test_ctrl_and_shift_make_no_difference(user: _User, held: imgui.Key) -> None:
    co = user.objects[0]
    groups = user.groups()
    user.carry("One")
    imgui.get_io().add_key_event(held, True)
    user.hover(co)
    assert user.lit
    user.let_go()
    imgui.get_io().add_key_event(held, False)
    user.frames()
    assert user.links(co) == [["One*"]]
    assert user.groups() == groups


# -- what is not accepted ----------------------------------------------------------------------


def test_a_link_that_exists_is_not_accepted(user: _User) -> None:
    co = user.objects[0]
    assert user.drop("One", co)
    steps = user.steps()
    assert not user.drop("One", co)
    assert user.links(co) == [["One*"]]
    assert user.steps() == steps


def test_a_group_is_not_accepted(user: _User) -> None:
    state, steps = user.state(), user.steps()
    assert not user.drop("##gr2", user.objects[0])
    assert (user.state(), user.steps()) == (state, steps)
    assert not any(user.links(*user.objects))


def test_a_device_is_not_accepted(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for user in _user(monkeypatch, files, tmp_path, "topology"):
        state, steps = user.state(), user.steps()
        assert not user.drop("Beta", user.objects[0])
        assert (user.state(), user.steps()) == (state, steps)


def test_an_address_deleted_while_it_is_dragged_is_not_accepted(user: _User) -> None:
    co = user.objects[0]
    one = next(ga.id for ga in user.project.group_addresses if ga.name == "One")
    user.carry("One")
    user.hover(co)
    assert user.lit
    assert user.project.remove_group_addresses([one]) is None
    user.frames(2)
    assert not user.lit
    user.let_go()
    assert user.links(co) == [[]]


# -- several -----------------------------------------------------------------------------------


def test_several_addresses_are_linked_in_the_order_of_the_tree(user: _User) -> None:
    co, other = user.objects[:2]
    assert user.drop("Two", co)
    steps = user.steps()
    # Marked in another order than the tree has them.
    user.mark("Three", "Two", "One")
    assert user.drop("Two", co)
    assert user.links(co, other) == [["Two*", "One", "Three"], []]
    assert user.steps() == steps + 1
    assert user.project.history()[0].display_text == S.HISTORY_EV_LINK
    # All of them are linked now.
    assert not user.drop("Two", co)
    assert user.drop("Two", other)
    assert user.links(other) == [["One*", "Two", "Three"]]
    assert user.project.undo() and user.project.undo()
    assert user.links(co, other) == [["Two*"], []]
    assert user.told == []


def test_an_address_goes_to_all_checked_objects(user: _User) -> None:
    a, b, c, d = user.objects[:4]
    assert user.drop("One", b)
    user.check(a, b, d)
    steps = user.steps()
    assert user.drop("One", a)
    assert user.links(a, b, c, d) == [["One*"], ["One*"], [], ["One*"]]
    assert user.steps() == steps + 1
    label = S.ML_LINK_GA_CO_DONE(2).format(count=2)
    assert user.project.history()[0].display_text == label
    assert not user.drop("One", d)
    assert user.project.undo()
    assert user.links(a, b, c, d) == [[], ["One*"], [], []]
    # Not all of the objects are linked: also the row that is takes it.
    assert user.drop("One", b)
    assert user.links(a, b, c, d) == [["One*"], ["One*"], [], ["One*"]]
    assert user.told == []


def test_an_object_that_is_not_checked_is_linked_alone(user: _User) -> None:
    a, b, c = user.objects[:3]
    user.check(a, b)
    assert user.drop("One", c)
    assert user.links(a, b, c) == [[], [], ["One*"]]
    user.mark("One", "Two")
    assert user.drop("One", c)
    assert user.links(a, b, c) == [[], [], ["One*", "Two"]]


def test_several_addresses_do_not_go_to_several_objects(user: _User) -> None:
    a, b = user.objects[:2]
    user.mark("One", "Two")
    user.check(a, b)
    steps = user.steps()
    assert not user.drop("One", a)
    assert user.links(a, b) == [[], []]
    assert user.steps() == steps
    # Only one checked: they go to it.
    user.check(a)
    assert user.drop("One", a)
    assert user.links(a, b) == [["One*", "Two"], []]


# -- refused -----------------------------------------------------------------------------------


def test_one_refused_link_is_told_as_with_the_plus(
    user: _User, monkeypatch: pytest.MonkeyPatch
) -> None:
    co = user.objects[0]
    _refuse_security(user, co)
    errors: list[str] = []
    log = user.project._log  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(log, "error", lambda text, **_: errors.append(text))
    steps = user.steps()
    assert user.drop("One", co)
    assert errors == [S.GA_SECURE_REQUIRED]
    assert user.told == []
    assert (user.links(co), user.steps()) == ([[]], steps)


def test_refused_objects_are_named_and_the_others_linked(user: _User) -> None:
    a, b, c = user.objects[:3]
    _refuse_security(user, b)
    user.check(a, b, c)
    steps = user.steps()
    assert user.drop("One", a)
    assert user.links(a, b, c) == [["One*"], [], ["One*"]]
    name = f"#{b.number} {com_object_display_name(b)}"
    assert user.told == [f"1 link was not made:\n{name}: {S.GA_SECURE_REQUIRED}"]
    assert user.steps() == steps + 1
    assert user.project.undo()
    assert user.links(a, b, c) == [[], [], []]


def test_refused_addresses_are_named(user: _User) -> None:
    co = user.objects[0]
    _refuse_security(user, co)
    user.mark("One", "Three")
    steps = user.steps()
    assert user.drop("One", co)
    assert user.told == [
        "2 links were not made:\n"
        f"1/1/1 One: {S.GA_SECURE_REQUIRED}\n1/2/1 Three: {S.GA_SECURE_REQUIRED}"
    ]
    assert (user.links(co), user.steps()) == ([[]], steps)


def test_a_long_list_of_refused_addresses_is_shortened(user: _User) -> None:
    co = user.objects[0]
    _refuse_security(user, co)
    ga_ids = user.add_addresses(7)
    user.plugin._link_dropped([co], ga_ids)
    lines = user.told[0].split("\n")
    assert lines[0] == "7 links were not made:"
    assert [line.split(":")[0] for line in lines[1:6]] == [
        f"2/1/{number} New {number}" for number in range(10, 15)
    ]
    assert lines[6:] == [S.PARAMETER_REMOVED_LINKS_MORE.format(count=2)]


def test_a_device_being_programmed_refuses_with_its_reason(user: _User) -> None:
    a, b = user.objects[:2]
    refused = _reserve(user.project, user.device.node_id)
    steps = user.steps()
    # One, as the plus: told by the project.
    assert user.drop("One", a)
    assert (refused, user.told) == (["busy"], [])
    user.check(a, b)
    assert user.drop("One", a)
    assert user.links(a, b) == [[], []]
    assert user.steps() == steps
    names = [f"#{co.number} {com_object_display_name(co)}" for co in (a, b)]
    assert user.told == [f"2 links were not made:\n{names[0]}: busy\n{names[1]}: busy"]
    # Not told a second time by the project.
    assert refused == ["busy"]


# -- the table ---------------------------------------------------------------------------------


def test_the_table_scrolls_near_its_edges_so_that_every_object_is_reached(
    user: _User,
) -> None:
    # Linked with many, the rows are high.
    ga_ids = user.add_addresses(8)
    for co in user.objects[:-1]:
        for ga_id in ga_ids:
            assert user.project.link_com_object_to_ga(co.db_id or 0, ga_id)
    user.frames(3)
    window = user.table_window
    first, last = user.objects[0], user.objects[-1]
    before = user.links(first, last)
    x = window.inner_rect.min.x + 60
    # Without a drag nothing scrolls.
    user.point(x, window.inner_rect.max.y - 3)
    user.frames(20)
    assert window.scroll.y == 0
    # Where the header ends and the first row begins.
    row = f"##sel_{user.device.node_id}_{first.id}"
    header = user.boxes[row][0].y - imgui.get_style().cell_padding.y

    user.carry("One")
    user.point(x, window.inner_rect.max.y - 3)
    user.frames(600)
    assert window.scroll.y == window.scroll_max.y > 0
    user.hover(last)
    assert user.lit
    # Over the header nothing is let go on a row behind it, and the rows come back down.
    user.point(x, header - 6)
    assert not user.lit
    user.frames(5)
    assert not user.lit
    assert window.scroll.y < window.scroll_max.y
    user.let_go()
    assert user.links(first, last) == before

    user.carry("One")
    # The first row in view and half of the next one count as the edge, without the header.
    user.point(x, header + 1.3 * imgui.get_frame_height_with_spacing())
    user.frames(1500)
    assert window.scroll.y == 0
    user.hover(first)
    user.let_go()
    assert user.links(first, last) == [[*before[0], "One"], []]


def test_the_rows_work_as_before(user: _User) -> None:
    """Without a drag, a press in a row is one on what is there."""
    co = user.objects[0]
    user.point(*user.box(co))
    user.button(True)
    user.button(False)
    assert user.table._selected == {co.id}
    before = co.flags.read
    user.table_window.scroll.x = user.table_window.scroll_max.x
    user.frames(2)
    user.point(*user.box(co, "read"))
    user.button(True)
    user.button(False)
    user.frames(2)
    locked = getattr(co.flags, "read_locked", False)
    assert user.objects[0].flags.read is (before if locked else not before)
    assert user.links(co) == [[]]


def test_the_places_of_the_rows_are_worked_out_only_during_a_drag(
    user: _User, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    real = user.table._drop_on_row
    monkeypatch.setattr(
        user.table, "_drop_on_row", lambda *args: (calls.append(1), real(*args))
    )
    user.hover(user.objects[0])
    user.frames(5)
    assert calls == []
    user.carry("One")
    assert calls
    user.let_go()
