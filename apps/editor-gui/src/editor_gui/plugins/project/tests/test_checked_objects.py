"""Flags, priority and links of all checked group objects changed at once: with a real mouse on the
Group Objects table, and by the service with an application of many objects."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import astuple
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui
from sqlalchemy import event

from editor_gui.plugins.project.tests import (
    device_links_reads_support as test_device_links_reads,
)
from editor_gui.plugins.project.tests import object_drop_support as test_object_drop
from editor_gui.widgets import group_objects_widgets
from editor_gui.widgets.strings import S as WIDGET_S
from editor_gui.widgets.tests._tree_input import input_context
from xknxeditor.app.device import ComObject, Device
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.group_links import ObjectsChanged
from xknxeditor.app.plugins.project.tests.com_object_edit_reads_support import (
    _wait_for_product_data,
)
from xknxeditor.app.plugins.project.tests.powertool_support import (
    current,
    native_project,
)
from xknxeditor.app.plugins.project.tests.sending_address_support import (
    _full_receiver,
    _output,
)
from xknxeditor.vendor.powertool.native import compile_native, from_original

from .bulk_undo_support import _reserve
from .object_drop_support import _TREE, _User

files = test_object_drop.files
new_project = test_device_links_reads.new_project
NewProject = Callable[..., ProjectService]


class _CheckingUser(_User):
    """The user at the table, who also gets notices and can open the priority of a row."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *args: Any) -> None:
        self.combos: dict[str, tuple[imgui.ImVec2, imgui.ImVec2]] = {}
        self.noticed: list[str] = []
        real = group_objects_widgets.begin_combo

        def begin_combo(label: str, *rest: Any, **kwargs: Any) -> bool:
            low = imgui.get_cursor_screen_pos()
            opened = real(label, *rest, **kwargs)
            if not opened:
                self.combos[label] = (low, imgui.get_item_rect_max())
            return opened

        monkeypatch.setattr(group_objects_widgets, "begin_combo", begin_combo)
        super().__init__(monkeypatch, *args)
        self.plugin._api.notify = self.noticed.append

    def click_at(self, x: float, y: float) -> None:
        self.point(x, y)
        self.button(True)
        self.button(False)
        self.frames(25)

    def click_flag(self, co: ComObject, flag: str) -> None:
        self._show_flags(True)
        self.click_at(*self.box(co, flag))
        self._show_flags(False)

    def _show_flags(self, shown: bool) -> None:
        """Scroll the narrow table to its last columns or back to the first ones."""
        window = self.table_window
        window.scroll.x = window.scroll_max.x if shown else 0.0
        self.frames(2)

    def choose_priority(self, co: ComObject, text: str) -> None:
        self.frames()
        low, high = self.combos[f"##prio_{co.id}"]
        self.click_at((low.x + high.x) / 2, (low.y + high.y) / 2)
        self.press(text)

    def flags(self, flag: str) -> list[bool]:
        return [getattr(co.flags, flag) for co in self.objects]

    def overrides(self) -> list[str | None]:
        """The priority the project stores for each object."""
        rows = [self.project._find_com_object_row(co.db_id or 0) for co in self.objects]
        return [row.priority if row is not None else None for row in rows]


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_CheckingUser]:
    with input_context():
        made = _CheckingUser(monkeypatch, files, tmp_path, _TREE)
        made.frames(3)
        try:
            yield made
        finally:
            made.project.close()


# -- in the table ------------------------------------------------------------------------------


def test_a_flag_goes_to_all_checked_objects_in_one_step(user: _CheckingUser) -> None:
    # They differ before: two are read, two are not.
    assert user.flags("read") == [False, True, False, True]
    user.check(*user.objects[:3])
    steps = user.steps()
    user.click_flag(user.objects[0], "read")
    assert user.flags("read") == [True, True, True, True]
    assert user.steps() == steps + 1
    assert user.project.history()[0].display_text == (
        "Turn on flag R of 2 group objects"
    )
    user.click_flag(user.objects[1], "read")
    assert user.flags("read") == [False, False, False, True]
    assert user.project.history()[0].display_text == (
        "Turn off flag R of 3 group objects"
    )
    assert user.project.undo() and user.project.undo()
    assert user.flags("read") == [False, True, False, True]
    assert user.project.redo()
    assert user.flags("read") == [True, True, True, True]
    assert user.told == user.noticed == []


@pytest.mark.parametrize("checked", [(1, 2), (0,), ()])
def test_a_row_changes_only_itself(user: _CheckingUser, checked: tuple[int]) -> None:
    """One that is not checked, whatever else is, and the only one that is."""
    user.check(*(user.objects[index] for index in checked))
    single = user.project.history
    before = user.flags("write")
    user.click_flag(user.objects[0], "write")
    assert user.flags("write") == [not before[0], *before[1:]]
    user.choose_priority(user.objects[0], WIDGET_S.GROUP_OBJECTS_PRIORITY_HIGH)
    assert user.overrides() == ["High", None, None, None]
    # The step names the object, as before.
    assert "Set priority of 1.1.1 #" in single()[0].display_text


def test_the_priority_goes_to_all_checked_objects(user: _CheckingUser) -> None:
    a, b, c, _ = user.objects
    user.project.set_com_object_priority(user.device, a.id, "High")
    user.check(a, b, c)
    steps = user.steps()
    # The row clicked has it already: the others get it.
    user.choose_priority(a, WIDGET_S.GROUP_OBJECTS_PRIORITY_HIGH)
    assert user.overrides() == ["High", "High", "High", None]
    assert user.steps() == steps + 1
    assert user.project.history()[0].display_text == (
        "Set priority of 2 group objects to High"
    )
    user.choose_priority(user.objects[1], WIDGET_S.GROUP_OBJECTS_DPT_DEFAULT)
    assert user.overrides() == [None] * 4
    assert [co.priority for co in user.objects] == ["Low"] * 4
    assert user.project.history()[0].display_text == "Reset priority of 3 group objects"
    assert user.project.undo()
    assert user.overrides() == ["High", "High", "High", None]
    assert user.project.undo()
    assert user.overrides() == ["High", None, None, None]


def test_it_is_said_before_the_click(
    user: _CheckingUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = user.box(user.objects[0])
    hint = WIDGET_S.GROUP_OBJECTS_CHECK_SEVERAL
    assert hint in user.texts
    user.check(user.objects[0])
    assert hint in user.texts
    user.check(*user.objects[:3])
    assert hint not in user.texts
    assert any("all 3 checked objects" in text for text in user.texts)
    # The rows stay where they are while they are checked, also when one text has more lines.
    assert user.box(user.objects[0]) == rows
    long = property(lambda _self: "Check several " * 30)
    monkeypatch.setattr(type(WIDGET_S), "GROUP_OBJECTS_CHECK_SEVERAL", long)
    user.check()
    rows = user.box(user.objects[0])
    user.check(*user.objects[:3])
    assert user.box(user.objects[0]) == rows


def test_locked_flags_are_left_out_and_counted(user: _CheckingUser) -> None:
    objects = user.objects
    objects[2].flags.read_locked = True
    # Locked too, but it has the value already.
    objects[3].flags.read_locked = True
    user.check(*objects)
    user.click_flag(objects[0], "read")
    assert user.flags("read") == [True, True, False, True]
    assert user.noticed == ["1 group object was left out, as its flag is locked."]
    assert user.told == []


def test_objects_a_filter_hides_are_not_changed(user: _CheckingUser) -> None:
    first, second = user.objects[0], user.objects[2]
    user.check(*user.objects)
    # Only what is found stays checked.
    user.table._object_search = str(first.number)
    user.frames(3)
    assert f"##sel_{user.device.node_id}_{second.id}" not in user.boxes
    user.click_flag(first, "read")
    assert user.flags("read") == [True, True, False, True]
    assert user.steps() == len(user.project.history())
    assert "#" in user.project.history()[0].display_text


def test_a_device_being_programmed_changes_nothing_and_says_so_once(
    user: _CheckingUser,
) -> None:
    user.project.link_com_object_to_ga(user.objects[0].db_id or 0, _ga(user, "One"))
    user.project.link_com_object_to_ga(user.objects[1].db_id or 0, _ga(user, "Two"))
    user.check(*user.objects)
    refused = _reserve(user.project, user.device.node_id)
    before = (user.steps(), user.flags("read"), user.overrides())
    user.click_flag(user.objects[0], "read")
    assert user.told == ["busy"]
    user.choose_priority(user.objects[0], WIDGET_S.GROUP_OBJECTS_PRIORITY_ALERT)
    assert user.told == ["busy"] * 2
    _remove_links(user)
    assert user.told == ["busy"] * 3
    assert (user.steps(), user.flags("read"), user.overrides()) == before
    assert user.links(*user.objects[:2]) == [["One*"], ["Two*"]]
    # Not told a second time by the project.
    assert refused == []


# -- links -------------------------------------------------------------------------------------


def _ga(user: _CheckingUser, name: str) -> int:
    return next(ga.id for ga in user.project.group_addresses if ga.name == name)


def _remove_links(user: _CheckingUser, answer: str | None = None) -> None:
    user.press("###remove_links")
    user.frames(12)
    if answer is None:
        # The button of the question has the name of its title.
        answer = WIDGET_S.GROUP_OBJECTS_REMOVE_LINKS_TITLE
    user.press(answer)


def test_all_links_of_the_checked_objects_are_removed_after_asking(
    user: _CheckingUser,
) -> None:
    a, b, c, d = user.objects
    for co, names in ((a, ("One", "Two")), (b, ("Two", "Three")), (d, ("Four",))):
        for name in names:
            assert user.project.link_com_object_to_ga(co.db_id or 0, _ga(user, name))
    # It sends on its second one.
    assert user.project.set_com_object_sending(b.db_id or 0, _ga(user, "Three"))
    linked = user.links(a, b, c, d)
    assert linked == [["One*", "Two"], ["Two", "Three*"], [], ["Four*"]]
    user.check(a, b, c)
    steps = user.steps()

    assert any(label.startswith("Remove Links (4)…") for label in user.drawn)
    _remove_links(user, WIDGET_S.GROUP_OBJECTS_BATCH_CANCEL)
    assert user.links(a, b, c, d) == linked
    assert user.steps() == steps

    _remove_links(user)
    assert user.links(a, b, c, d) == [[], [], [], ["Four*"]]
    assert user.steps() == steps + 1
    assert user.project.history()[0].display_text == "Remove 4 links of group objects"
    assert user.project.undo()
    assert user.links(a, b, c, d) == linked
    assert user.project.redo()
    assert user.links(a, b, c, d) == [[], [], [], ["Four*"]]
    assert user.told == []


def test_the_question_names_the_links_and_objects(
    user: _CheckingUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    texts: list[str] = []
    real = imgui.text
    monkeypatch.setattr(imgui, "text", lambda text: (texts.append(text), real(text)))
    a, b, c, _ = user.objects
    for co, name in ((a, "One"), (a, "Two"), (b, "Two")):
        assert user.project.link_com_object_to_ga(co.db_id or 0, _ga(user, name))
    user.check(a, b, c)
    user.press("###remove_links")
    user.frames(12)
    assert {"Links: 3", "Group objects: 2"} <= set(texts)
    # Links removed elsewhere leave nothing to ask.
    assert user.project.remove_links(_links(user.project)) is None
    user.frames(5)
    assert not imgui.is_popup_open("", imgui.PopupFlags_.any_popup)


def test_nothing_can_be_removed_without_links(
    user: _CheckingUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(imgui, "open_popup", asked.append)
    assert user.project.link_com_object_to_ga(
        user.objects[3].db_id or 0, _ga(user, "One")
    )
    for checked in ((), user.objects[:3]):
        user.check(*checked)
        user.press("###remove_links")
        user.frames(12)
        assert asked == []
        assert user.links(user.objects[3]) == [["One*"]]


# -- the service -------------------------------------------------------------------------------


def _device(project: ProjectService) -> Device:
    return min(project.devices, key=lambda device: device.node_id)


def _links(project: ProjectService) -> list[int]:
    """The ids of all links of the device's group objects."""
    return [
        link.id
        for co in _device(project).com_objects
        for link in project.get_links_for_com_object(co.db_id or 0)
    ]


def _refs(project: ProjectService) -> list[str]:
    return [co.id for co in _device(project).get_visible_com_objects()]


def _state(project: ProjectService) -> list[tuple[object, ...]]:
    """Of every object of every device what the edits change, as shown and as stored."""
    state: list[tuple[object, ...]] = []
    for device in project.devices:
        for co in device.com_objects:
            row = project._find_com_object_row(co.db_id or 0)
            assert row is not None
            links = project.get_links_for_com_object(co.db_id or 0)
            state.append(
                (
                    astuple(co.flags),
                    co.priority,
                    (row.priority, row.read_flag, row.read_flag_override),
                    [
                        (link.id, link.group_address_id, link.is_sending)
                        for link in links
                    ],
                )
            )
    return state


Edit = Callable[[ProjectService], object]
_EDITS: dict[str, Edit] = {
    "flag": lambda p: p.set_com_object_flags(_device(p), _refs(p), "read", True),
    "priority": lambda p: p.set_com_object_priorities(_device(p), _refs(p), "High"),
    "default priority": lambda p: p.set_com_object_priorities(
        _device(p), _refs(p), None
    ),
    "links": lambda p: p.remove_links(_links(p)),
}


def _prepare(project: ProjectService, name: str) -> None:
    if name == "default priority":
        _EDITS["priority"](project)
    _wait_for_product_data(project)
    assert project.devices


@pytest.mark.parametrize("name", _EDITS)
def test_undo_redo_and_opening_again_show_what_is_stored(
    new_project: NewProject, name: str
) -> None:
    project = new_project(6, devices=2)
    _prepare(project, name)
    before, steps = _state(project), len(project.history())
    _EDITS[name](project)
    after = _state(project)
    # Only the objects of the one device.
    changed = [index for index, state in enumerate(after) if state != before[index]]
    assert changed and max(changed) < 6
    assert len(project.history()) == steps + 1
    assert project.undo()
    assert _state(project) == before
    assert project.redo()
    assert _state(project) == after

    # The same again changes nothing: no undo step.
    revision = project.revision
    _EDITS[name](project)
    assert (len(project.history()), project.revision) == (steps + 1, revision)


@pytest.mark.parametrize("name", _EDITS)
def test_each_object_adds_a_fixed_number_of_statements(
    new_project: NewProject, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    def cost(objects: int) -> tuple[int, int]:
        """The statements of the edit, and how often a device was built with the views after."""
        project = new_project(objects, devices=2)
        _prepare(project, name)
        statements = 0
        built: list[object] = []
        build = project._build_device

        def count(*_args: object) -> None:
            nonlocal statements
            statements += 1

        def building(*args: Any, **kwargs: Any) -> Any:
            built.append(args)
            return build(*args, **kwargs)

        monkeypatch.setattr(project, "_build_device", building)
        assert project.pid is not None
        engine = project._svc._state(project.pid).engine
        event.listen(engine, "before_cursor_execute", count)
        try:
            _EDITS[name](project)
            assert not built
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert project.devices
        return statements, len(built)

    few, built_few = cost(5)
    more, built_more = cost(20)
    # Links: 5 objects have 5 of them, 20 have 21.
    added = 16 if name == "links" else 15
    limit = {"links": 28}.get(name, 9)
    assert 0 < more - few <= added * limit
    assert built_few == built_more <= 1


def test_a_refused_object_leaves_all_as_they_were(
    new_project: NewProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = new_project(6)
    before, history = _state(project), project.history()
    device, refs = _device(project), _refs(project)
    real, asked = project.set_flag, 0

    def refuse_the_fourth(*args: Any) -> None:
        nonlocal asked
        asked += 1
        if asked == 4:
            raise ValueError("no room")
        real(*args)

    monkeypatch.setattr(project, "set_flag", refuse_the_fourth)
    result = project.set_com_object_flags(device, refs, "read", True)
    assert result == ObjectsChanged(0, 0, "no room")
    assert _state(project) == before
    assert project.history() == history


def test_the_undone_steps_stay_when_it_is_refused(new_project: NewProject) -> None:
    project = new_project(3)
    _EDITS["priority"](project)
    _EDITS["flag"](project)
    assert project.undo()
    before = _state(project)
    _reserve(project, _device(project).node_id)
    for name in ("flag", "default priority"):
        assert _EDITS[name](project) == ObjectsChanged(0, 0, "busy")
    assert _state(project) == before
    assert project.can_redo()


def test_links_that_cannot_be_removed_are_named_or_told_once(
    new_project: NewProject,
) -> None:
    project = new_project(3)
    _reserve(project, _device(project).node_id)
    links = _links(project)
    named = project.remove_links(links)
    assert named is not None and named.count("busy") == len(links) == 3
    assert "O1" in named and "O2" in named
    assert project.remove_links(links, name_refused=False) == "busy"
    assert len(project.device_links()) == 3
    # Gone meanwhile: nothing is removed.
    assert project.remove_links([links[0], 9999]) == S.ELEMENT_DELETED


def test_unknown_objects_are_left_out(new_project: NewProject) -> None:
    project = new_project(3)
    device, refs = _device(project), _refs(project)
    asked = [refs[0], "unknown", refs[0], refs[1]]
    result = project.set_com_object_flags(device, asked, "read", True)
    assert result == ObjectsChanged(2)


# -- a device with its own configuration page ----------------------------------------------------


def test_a_device_with_its_own_page_is_changed_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, node = native_project(tmp_path, monkeypatch)
    try:
        project.setup_plugin(current(project, node))
        objects = [c for c in current(project, node).com_objects if c.db_id is not None]
        # All that it has.
        refs = [co.id for co in objects]
        assert len(refs) == 2

        def shown() -> list[tuple[object, ...]]:
            return [
                (co.id, astuple(co.flags), co.priority)
                for co in current(project, node).com_objects
            ]

        def blobs() -> list[tuple[str, bytes]]:
            return [(b.name, b.data) for b in current(project, node).binary_data]

        def compiled() -> object:
            """What a download would write: the stored data has a new id after each edit."""
            data = project.device_binary_data(current(project, node), "PT2EtsPlugin")
            assert data
            return compile_native(from_original(data)).pid

        before, stored, steps = shown(), blobs(), len(project.history())
        value = not objects[0].flags.read
        wanted = [co for co in objects if co.flags.read != value]
        refreshed: list[int] = []
        refresh = project._refresh_device
        monkeypatch.setattr(
            project,
            "_refresh_device",
            lambda node_id: (refreshed.append(node_id), refresh(node_id)),
        )
        result = project.set_com_object_flags(
            current(project, node), refs, "read", value
        )
        assert result == ObjectsChanged(len(wanted))
        result = project.set_com_object_priorities(current(project, node), refs, "High")
        assert result == ObjectsChanged(2)
        found = {co.id: co for co in current(project, node).com_objects}
        assert [found[r].flags.read for r in refs] == [value] * 2
        assert [found[r].priority for r in refs] == ["High"] * 2
        assert len(project.history()) == steps + 2
        assert "2 group objects" in project.history()[0].display_text
        # Built again once for each edit.
        assert refreshed == [node] * 2
        after = (shown(), compiled())

        # What a single change of each stores.
        assert project.undo() and project.undo()
        assert (shown(), blobs()) == (before, stored)
        for ref in refs:
            project.set_flag(current(project, node), ref, "read", value)
        for ref in refs:
            project.set_com_object_priority(current(project, node), ref, "High")
        assert (shown(), compiled()) == after
    finally:
        project.close()


def test_a_page_that_decides_refuses_with_its_reason_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugin_providers import provider_for

    project, node = native_project(tmp_path, monkeypatch)
    try:
        project.setup_plugin(current(project, node))
        device = current(project, node)
        refs = [co.id for co in device.com_objects if co.db_id is not None]
        asked: list[dict[str, object]] = []

        def refuse(_self: object, _device: Device, changes: dict[str, object]) -> None:
            asked.append(changes)
            raise ValueError("set it on the page")

        project.set_com_object_priorities(device, refs, "Alert")
        device = current(project, node)
        provider = type(provider_for(device))
        monkeypatch.setattr(provider, "validate_object_edit", refuse, raising=False)
        # Refused also when the project has the value already, as a single one is.
        monkeypatch.setattr(provider, "fixed_priority", "Low", raising=False)
        history = project.history()
        result = project.set_com_object_priorities(device, refs, "Alert")
        assert result == ObjectsChanged(0, 0, "set it on the page")
        assert asked == [{"priority": "Alert"}]
        assert project.history() == history
    finally:
        project.close()


# -- KNX Secure ----------------------------------------------------------------------------------


def test_the_security_tables_are_checked_once_for_all_objects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, project, _ = _project_with_device(tmp_path)
    try:
        _receiver, shared, co_id = _full_receiver(project, monkeypatch)

        def sender() -> Device:
            return project._objects_by_id()[co_id][0]

        node = sender().node_id
        ref = _output(project, node).id
        refs = [co.id for co in sender().com_objects if co.db_id is not None]
        for flag in ("read", "transmit", "update"):
            project.set_com_object_flags(sender(), refs, flag, False)
        # Silent, it takes no place in the full table of the device that listens.
        assert project.link_com_object_to_ga(co_id, shared) is not None
        before, history = _state(project), project.history()

        def objects_that_send() -> list[bool]:
            return [
                co.flags.transmit for co in sender().com_objects if co.db_id is not None
            ]

        sizes: list[object] = []
        real = project._svc.security_table_sizes
        monkeypatch.setattr(
            project._svc,
            "security_table_sizes",
            lambda *args: (sizes.append(args), real(*args))[1],
        )
        result = project.set_com_object_flags(sender(), refs, "transmit", True)
        assert result.changed == 0
        assert (result.refused or "").startswith("The security tables of ")
        assert (_state(project), project.history()) == (before, history)
        assert not any(objects_that_send())
        assert len(sizes) <= 3

        # Those that take no place there can be changed.
        others = [other for other in refs if other != ref]
        result = project.set_com_object_flags(sender(), others, "transmit", True)
        assert result == ObjectsChanged(len(others))
        assert objects_that_send().count(True) == len(others) > 1
    finally:
        project.close()
