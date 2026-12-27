"""Pasting links that were copied before some of their group addresses were deleted: those still
there are linked, and the others are named."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.tests.bulk_undo_support import _hold_io_lock
from editor_gui.plugins.project.tests.device_config_copy_paste_support import (
    _add,
    _project,
)
from editor_gui.widgets.group_objects_widgets import GroupObjectsTable
from editor_gui.widgets.strings import S
from xknxeditor.app.device import ComObject, Device
from xknxeditor.app.plugins.project.service import MissingLinks, SecurityTablesFull

Links = list[tuple[str, bool]]


class _Api:
    def __init__(self, project: Any) -> None:
        self.project = project
        self.told: list[str] = []

    def tell_refused(self, reason: str | None) -> None:
        if reason is not None:
            self.told.append(reason)


class _Editor:
    """Two equal devices. The first two objects of the first one are linked to three addresses:
    #0 receives on 1/1/1 and sends on 5/0/1, #1 sends on 5/0/1 only."""

    def __init__(self, path: Path) -> None:
        self.project, catalog = _project(path)
        self.api = _Api(self.project)
        self.told = self.api.told
        self.nodes = [_add(self.project, catalog, name) for name in ("A", "B")]
        self.light = self.create("1/1/1", "Light")
        self.own = self.create("2/0/1", "Own")
        self.garage = self.create("5/0/1", "Garage door")
        self.link(0, 0, self.garage, sending=True)
        self.link(0, 0, self.light)
        self.link(0, 1, self.garage, sending=True)
        self.plugin = ProjectPlugin.__new__(ProjectPlugin)
        self.plugin._api = self.api  # pyright: ignore[reportAttributeAccessIssue]
        table: Any = GroupObjectsTable.__new__(GroupObjectsTable)
        table._get_session = lambda: self.project.download_generation
        table._paste_whole = self.plugin._paste_whole
        table._on_paste_links = self.plugin._paste_com_object_links
        table._product_flags = self.project.product_flags
        table._set_flag = lambda *_args: None
        table._paste_merge = False
        self.table = table

    def create(self, address: str, name: str) -> int:
        created = self.project.create_group_address(address, name)
        assert created is not None
        return created

    def device(self, index: int) -> Device:
        device = self.project.find_device_by_node_id(self.nodes[index])
        assert device is not None
        return device

    def object(self, device: int, index: int) -> ComObject:
        return self.device(device).get_visible_com_objects()[index]

    def link(self, device: int, index: int, ga: int, *, sending: bool = False) -> None:
        db_id = self.object(device, index).db_id
        assert db_id is not None
        assert self.project.link_com_object_to_ga(db_id, ga, is_sending=sending)

    def links(self, device: int, index: int) -> Links:
        db_id = self.object(device, index).db_id
        assert db_id is not None
        result: Links = []
        for link in self.project.get_links_for_com_object(db_id):
            ga = self.project.get_group_address(link.group_address_id)
            assert ga is not None
            result.append((ga.address, link.is_sending))
        return sorted(result)

    def name(self, device: int, index: int) -> str:
        co = self.object(device, index)
        return f"{self.device(device).individual_address} #{co.number} {co.name}"

    def copy(self) -> None:
        """Copy the first two objects of the first device and its configuration."""
        objects = self.device(0).get_visible_com_objects()
        # The device shown, which is not read anew for the paste.
        self.shown = self.device(1)
        self.table._selected = {co.id for co in objects[:2]}
        self.table._copy_checked(
            self.device(0), objects, self.plugin._links_for_com_object
        )
        self.plugin._device_config_clipboard = self.project.copy_device_config(
            self.nodes[0]
        )

    def paste_links(self) -> None:
        self.table._paste_to_checked(self.shown, self.shown.get_visible_com_objects())

    def paste_config(self) -> None:
        self.plugin._paste_config_into([self.nodes[1]], True, True, True)


Paste = Callable[[_Editor], None]


@pytest.fixture
def editor(tmp_path: Path) -> _Editor:
    return _Editor(tmp_path)


@pytest.fixture(
    params=[_Editor.paste_links, _Editor.paste_config], ids=["links", "config"]
)
def paste(request: pytest.FixtureRequest) -> Paste:
    return request.param


def _message(
    addresses: list[str], sends: list[str] | None = None, kept: list[str] | None = None
) -> str:
    lines = [S.PASTE_ADDRESSES_GONE(len(addresses)).format(count=len(addresses))]
    lines += addresses
    if sends:
        lines += [S.PASTE_SENDS_ELSEWHERE(len(sends)).format(count=len(sends)), *sends]
    if kept:
        lines += [S.PASTE_LINKS_KEPT(len(kept)).format(count=len(kept)), *kept]
    return "\n".join(lines)


def test_addresses_still_there_are_linked_and_the_others_named(
    editor: _Editor, paste: Paste
) -> None:
    editor.link(1, 0, editor.own, sending=True)
    editor.link(1, 1, editor.own, sending=True)
    editor.copy()
    editor.project.remove_group_address(editor.garage)
    steps = len(editor.project.history())

    paste(editor)

    # An object always sends on one of its addresses.
    assert editor.links(1, 0) == [("1/1/1", True)]
    # None of the copied ones is left.
    assert editor.links(1, 1) == [("2/0/1", True)]
    assert editor.told == [
        _message(
            ["5/0/1 Garage door"],
            sends=[f"{editor.name(1, 0)}: 1/1/1 Light"],
            kept=[editor.name(1, 1)],
        )
    ]
    assert len(editor.project.history()) == steps + 1
    assert editor.project.undo()
    assert editor.links(1, 0) == editor.links(1, 1) == [("2/0/1", True)]


def test_a_missing_address_that_only_received_leaves_the_sending_one(
    editor: _Editor, paste: Paste
) -> None:
    editor.copy()
    editor.project.remove_group_address(editor.light)
    paste(editor)
    assert editor.links(1, 0) == editor.links(1, 1) == [("5/0/1", True)]
    assert editor.told == [_message(["1/1/1 Light"])]


def test_a_new_address_is_not_linked_in_place_of_a_deleted_one(
    editor: _Editor, paste: Paste
) -> None:
    editor.copy()
    editor.project.remove_group_address(editor.garage)
    editor.create("6/0/1", "Front door bell")
    paste(editor)
    assert editor.links(1, 0) == [("1/1/1", True)]
    assert editor.links(1, 1) == []
    assert len(editor.told) == 1 and "5/0/1 Garage door" in editor.told[0]
    assert "Front door bell" not in editor.told[0]


def test_nor_after_save_as(editor: _Editor, paste: Paste, tmp_path: Path) -> None:
    """Save As continues the session: what was copied can still be pasted."""
    editor.copy()
    editor.project.remove_group_address(editor.garage)
    for name in ("one", "two"):
        editor.project.save_as(tmp_path / f"{name}.xknx")
    assert editor.create("6/0/1", "Front door bell") != editor.garage
    editor.shown = editor.device(1)
    paste(editor)
    assert editor.links(1, 0) == [("1/1/1", True)]
    assert editor.links(1, 1) == []
    assert len(editor.told) == 1 and "5/0/1 Garage door" in editor.told[0]
    assert "Front door bell" not in editor.told[0]


def test_a_renamed_or_moved_address_is_linked(editor: _Editor, paste: Paste) -> None:
    editor.copy()
    editor.project.rename_group_address(editor.garage, "Gate")
    assert editor.project.set_group_address_address(editor.garage, "5/0/9")
    paste(editor)
    assert editor.links(1, 0) == [("1/1/1", False), ("5/0/9", True)]
    assert editor.links(1, 1) == [("5/0/9", True)]
    assert editor.told == []


def test_a_deletion_undone_before_pasting_leaves_nothing_out(
    editor: _Editor, paste: Paste
) -> None:
    editor.copy()
    editor.project.remove_group_address(editor.garage)
    assert editor.project.undo()
    paste(editor)
    assert editor.links(1, 0) == [("1/1/1", False), ("5/0/1", True)]
    assert editor.links(1, 1) == [("5/0/1", True)]
    assert editor.told == []


@pytest.mark.parametrize("own", [False, True])
def test_merge_names_what_is_missing(editor: _Editor, own: bool) -> None:
    """With an address of its own that it sends on, an object goes on sending on that."""
    if own:
        editor.link(1, 0, editor.own, sending=True)
    editor.table._paste_merge = True
    editor.copy()
    editor.project.remove_group_address(editor.garage)
    editor.paste_links()
    kept = [editor.name(1, 1)]
    if own:
        assert editor.links(1, 0) == [("1/1/1", False), ("2/0/1", True)]
        assert editor.told == [_message(["5/0/1 Garage door"], kept=kept)]
    else:
        assert editor.links(1, 0) == [("1/1/1", True)]
        sends = [f"{editor.name(1, 0)}: 1/1/1 Light"]
        assert editor.told == [_message(["5/0/1 Garage door"], sends, kept)]


def test_an_object_copied_without_links_still_clears_the_target(
    editor: _Editor,
) -> None:
    editor.link(1, 1, editor.own, sending=True)
    for link in editor.project.get_links_for_com_object(editor.object(0, 1).db_id or 0):
        editor.project.unlink_com_object_from_ga(link.id)
    editor.copy()
    editor.paste_links()
    assert editor.links(1, 1) == []
    assert editor.told == []


def test_a_paste_without_room_tells_only_that(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing is pasted then, so nothing is missing either."""
    editor.link(1, 0, editor.own, sending=True)
    editor.copy()
    editor.project.remove_group_address(editor.garage)

    def full(*_args: object) -> bool:
        raise SecurityTablesFull("full")

    monkeypatch.setattr(editor.project, "replace_com_object_links", full)
    editor.paste_links()
    assert editor.told == ["full"]
    assert editor.links(1, 0) == [("2/0/1", True)]
    # The next one tells what is missing again.
    monkeypatch.undo()
    editor.paste_links()
    assert len(editor.told) == 2 and "5/0/1 Garage door" in editor.told[1]


@pytest.mark.parametrize("deleted", [False, True])
def test_a_project_in_use_is_told_instead_of_deleted_addresses(
    editor: _Editor, paste: Paste, deleted: bool
) -> None:
    """While another thread has the project, nothing says which addresses are left."""
    editor.link(1, 0, editor.own, sending=True)
    editor.copy()
    if deleted:
        editor.project.remove_group_address(editor.garage)
    steps = len(editor.project.history())
    with _hold_io_lock(editor.project):
        paste(editor)
    assert editor.told == [S.PASTE_PROJECT_IN_USE]
    assert editor.links(1, 0) == [("2/0/1", True)]
    assert editor.links(1, 1) == []
    assert len(editor.project.history()) == steps
    # The clipboard is still there for the next try.
    paste(editor)
    assert editor.links(1, 0) == (
        [("1/1/1", True)] if deleted else [("1/1/1", False), ("5/0/1", True)]
    )
    assert len(editor.told) == (2 if deleted else 1)


def test_one_object_is_not_linked_while_the_project_is_in_use(editor: _Editor) -> None:
    target = editor.object(1, 0).db_id
    assert target is not None
    links = [(editor.garage, True)]
    missing: list[MissingLinks] = []
    with _hold_io_lock(editor.project):
        editor.plugin._paste_com_object_links(target, links, replace=True)
        assert not editor.project.paste_com_object_links(
            target, links, {}, missing=missing
        )
    assert editor.told == [S.PASTE_PROJECT_IN_USE]
    assert not missing and editor.links(1, 0) == []


def test_a_long_list_is_cut(editor: _Editor) -> None:
    missing = [
        MissingLinks("1.1.1 #1 A", tuple(f"1/0/{n} L" for n in range(1, 14))),
        # The same address missing at another object is counted once.
        MissingLinks("1.1.1 #2 B", ("1/0/1 L",)),
    ]
    editor.plugin._tell_missing_links(missing)
    lines = editor.told[0].splitlines()
    assert lines[0] == S.PASTE_ADDRESSES_GONE(13).format(count=13)
    assert lines[1:11] == [f"1/0/{n} L" for n in range(1, 11)]
    assert lines[11] == "+ 3 more" and len(lines) == 12


def test_a_paste_while_the_project_is_in_use_counts_nothing_as_pasted(
    editor: _Editor,
) -> None:
    """Two objects copied, one target: the numbers are told once it was pasted."""
    editor.copy()
    editor.table._selected = {editor.shown.get_visible_com_objects()[0].id}
    with _hold_io_lock(editor.project):
        editor.paste_links()
    assert editor.told == [S.PASTE_PROJECT_IN_USE]
    editor.paste_links()
    assert editor.told[1:] == [
        S.PASTE_NUMBERS_DIFFER.format(copied=2, targets=1, pasted=1)
    ]
