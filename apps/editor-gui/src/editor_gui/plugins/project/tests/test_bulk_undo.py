"""A bulk action is one undo step (#445): one Undo takes back all the links of "Link All",
every copy of Extended Copy with its group addresses, and all group addresses created for a
device's group objects."""

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest
from imgui_bundle import imgui

from editor_gui.concurrency import raise_on_refusal
from editor_gui.device import ComObject
from editor_gui.plugins.catalog.tests.test_delete_product import _project_with_device
from editor_gui.plugins.project.extended_copy import ExtendedCopyOptions, General
from editor_gui.plugins.project.medium_text import medium_error_text
from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.operations_service import OperationsService
from editor_gui.plugins.project.paste import (
    GroupAddressCopy,
    PasteOptions,
    PasteTarget,
)
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._mass_linker_frame import (
    frame,
    mass_linker_context,
)
from editor_gui.plugins.project.ui import mass_linker
from editor_gui.plugins.project.ui.mass_linker import _Row  # pyright: ignore[reportPrivateUsage]
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.medium import MediumError


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


def _plugin(proj: ProjectService) -> ProjectPlugin:
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    log = SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None)
    plugin._api = SimpleNamespace(project=proj, log=log, run_short=None)  # type: ignore[attr-defined]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return plugin


def _device(proj: ProjectService) -> Any:
    return proj.devices[0]


def _links_of(proj: ProjectService) -> Callable[[int], list[Any]]:
    """The links of a group object as the table gets them."""
    return lambda db_id: [
        (a.id, a.group_address_id, "", a.is_sending)
        for a in proj.get_links_for_com_object(db_id)
    ]


def _linked(proj: ProjectService, objects: list[Any]) -> int:
    return sum(len(proj.get_links_for_com_object(co.db_id)) for co in objects)


def test_link_all_keeps_device_cache_and_is_undone_in_one_step(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = _device(proj)
    objects = [co for co in device.get_visible_com_objects() if co.db_id is not None][
        :2
    ]
    assert len(objects) == 2
    gas = [proj.create_group_address(None, name) for name in ("A", "B")]
    assert all(ga is not None for ga in gas)
    devices = proj.devices
    sync_product_data = Mock()
    monkeypatch.setattr(proj, "_sync_product_data", sync_product_data)

    count, errors = _plugin(proj)._ml_link_ga_co(  # pyright: ignore[reportPrivateUsage]
        [(co, ga) for co, ga in zip(objects, gas, strict=True)]
    )
    assert (count, errors) == (2, [])
    assert _linked(proj, objects) == 2
    assert proj.history()[0].display_text == "Linked 2 objects to group addresses"
    assert proj.devices is devices
    sync_product_data.assert_not_called()

    assert proj.undo()
    assert _linked(proj, objects) == 0
    # The group addresses were there before: only the links are taken back.
    assert {g.id for g in proj.group_addresses} >= set(gas)  # type: ignore[arg-type]
    assert proj.redo()
    assert _linked(proj, objects) == 2


def test_mass_linking_two_objects_keeps_device_cache(proj: ProjectService) -> None:
    devices = proj.devices
    src, dst = [
        co for co in devices[0].get_visible_com_objects() if co.db_id is not None
    ][:2]

    assert _plugin(proj).mass_link_objects([(src, dst, "", "Link")]) == (1, [])
    assert proj.devices is devices
    assert len(proj.group_addresses) == 1
    assert _linked(proj, [src, dst]) == 2


@mass_linker_context()
def test_link_all_creates_the_previewed_pairs_in_one_undo_step(
    proj: ProjectService,
) -> None:
    plugin = _plugin(proj)
    panel = mass_linker.MassLinkerPanel(
        lambda: proj.devices,
        proj.get_group_range_tree,
        lambda: True,
        plugin._ml_link_ga_co,  # pyright: ignore[reportPrivateUsage]
        plugin.mass_link_objects,
        lambda: None,
        lambda: GroupAddressStyle.THREE_LEVEL,
    )
    target, first, second = [
        co for co in proj.devices[0].get_visible_com_objects() if co.db_id is not None
    ][:3]
    node = proj.devices[0].node_id
    assert proj.create_group_address("0/0/1", "Hall") is not None
    panel._name_template = "Hall"  # pyright: ignore[reportPrivateUsage]
    panel._rows2.extend(  # pyright: ignore[reportPrivateUsage]
        [
            _Row("Device", first, target_co=target, node_id=node, target_node=node),
            _Row("Device", target, node_id=node),
            _Row(
                "Device",
                second,
                target_co=target,
                node_id=node,
                target_node=node,
                ga_addr="0/0/2",
                ga_name="Landing",
            ),
        ]
    )
    hints: list[str] = []
    begin_tab_item = imgui.begin_tab_item

    def field(_id: str, hint: str, value: str, *_args: object) -> tuple[bool, str]:
        hints.append(value or hint)
        return False, value

    with (
        patch.object(
            imgui,
            "begin_tab_item",
            side_effect=lambda label: (
                (False, False)
                if label != S.ML_TAB_CO_CO
                else begin_tab_item(label, None, imgui.TabItemFlags_.set_selected)
            ),
        ),
        patch.object(imgui, "input_text_with_hint", side_effect=field),
    ):
        frame(panel, S.ML_LINK_ALL.format(count=2))
    assert hints == ["0/0/3", "Hall (2)", "", "", "0/0/2", "Landing"]

    def addresses() -> dict[str, str]:
        return {ga.address: ga.name for ga in proj.group_addresses}

    def links(co: ComObject) -> set[int]:
        assert co.db_id is not None
        return {a.group_address_id for a in proj.get_links_for_com_object(co.db_id)}

    expected = {"0/0/1": "Hall", "0/0/2": "Landing", "0/0/3": "Hall (2)"}
    assert addresses() == expected
    ids = {ga.address: ga.id for ga in proj.group_addresses}
    assert links(first) == {ids["0/0/3"]}
    assert links(second) == {ids["0/0/2"]}
    assert links(target) == links(first) | links(second)
    assert proj.undo()
    assert addresses() == {"0/0/1": "Hall"}
    assert not any(links(co) for co in (target, first, second))
    assert proj.redo()
    assert addresses() == expected


def test_empty_undo_step_keeps_device_cache_and_redo(proj: ProjectService) -> None:
    assert proj.create_group_address(None, "A") is not None
    assert proj.undo()
    devices = proj.devices
    revision = proj.revision

    with proj.one_undo_step():
        pass

    assert proj.devices is devices
    assert proj.revision == revision
    assert proj.redo()
    assert len(proj.group_addresses) == 1


def test_extended_copy_is_undone_in_one_step(proj: ProjectService) -> None:
    device = _device(proj)
    # A linked object, so each copy gets a new group address of its own.
    first = next(co for co in device.get_visible_com_objects() if co.db_id is not None)
    ga = proj.create_group_address("1/1/10", "Switch")
    assert ga is not None
    proj.link_com_object_to_ga(first.db_id, ga, is_sending=True)
    before_devices = len(proj.devices)
    before_gas = len(proj.group_addresses)

    created, errors = _plugin(proj).tools_extended_copy(
        [device.node_id],
        ExtendedCopyOptions(count=2, associations=General.CREATE),
    )
    assert (created, errors) == (2, [])
    assert len(proj.devices) == before_devices + 2
    assert len(proj.group_addresses) > before_gas
    assert proj.history()[0].display_text == "Created 2 copies"

    assert proj.undo()
    assert len(proj.devices) == before_devices
    assert len(proj.group_addresses) == before_gas
    assert proj.redo()
    assert len(proj.devices) == before_devices + 2


def test_created_group_addresses_are_undone_in_one_step(proj: ProjectService) -> None:
    devices = proj.devices
    device = devices[0]
    objects = [co for co in device.get_visible_com_objects() if co.db_id is not None][
        :3
    ]
    before = len(proj.group_addresses)

    _plugin(proj).auto_create_gas(device, objects)
    assert len(proj.group_addresses) == before + len(objects)
    assert proj.devices is devices

    assert proj.undo()
    assert len(proj.group_addresses) == before
    assert _linked(proj, objects) == 0


@contextmanager
def _hold_io_lock(proj: ProjectService) -> Iterator[None]:
    # The lock is reentrant, so a background thread must own it.
    with ThreadPoolExecutor(max_workers=1) as worker:
        assert worker.submit(proj.io_lock.acquire, timeout=5).result()
        try:
            yield
        finally:
            worker.submit(proj.io_lock.release).result()


@pytest.mark.parametrize("release_before_failure", [False, True])
def test_atomic_rollback_while_importing(
    proj: ProjectService, release_before_failure: bool
) -> None:
    assert proj.create_group_address("1/1/1", "Keep") is not None
    assert proj.create_group_address("1/1/2", "Redo") is not None
    assert proj.undo()
    history = proj.history()

    with ExitStack() as stack:
        stack.enter_context(_hold_io_lock(proj))
        with (
            pytest.raises(ValueError, match="rejected"),
            proj.one_undo_step(atomic=True),
        ):
            assert proj.create_group_address("2/2/2", "Failed") is not None
            if release_before_failure:
                stack.close()
            raise ValueError("rejected")

    assert [ga.address for ga in proj.group_addresses] == ["1/1/1"]
    assert proj.history() == history
    assert proj.redo()
    assert [ga.address for ga in proj.group_addresses] == ["1/1/1", "1/1/2"]
    assert not proj.redo()


def test_reservation_covers_links_their_history_and_parent_removals(
    proj: ProjectService,
) -> None:
    device = _device(proj)
    co = next(c for c in device.get_visible_com_objects() if c.db_id is not None)
    ga = proj.create_group_address("1/1/1", "Test")
    assert ga is not None
    link = proj.link_com_object_to_ga(co.db_id, ga)
    assert link is not None
    before = proj.cursor
    proj.set_programming_guard(
        lambda node: "busy" if node in (None, device.node_id) else None
    )
    with pytest.raises(ValueError, match="busy"):
        proj.unlink_com_object_from_ga(link)
    with pytest.raises(ValueError, match="busy"):
        proj.remove_group_address(ga)
    with pytest.raises(ValueError, match="busy"):
        proj.remove_group_range(proj.get_group_range_tree()[0].id)
    with pytest.raises(ValueError, match="busy"):
        proj.undo()
    with pytest.raises(ValueError, match="busy"):
        proj.remove_area(
            next(area.id for area in proj.get_areas() if area.area_number == 1)
        )
    assert proj.cursor == before
    assert _linked(proj, [co]) == 1


@pytest.mark.parametrize("remove_range", [False, True])
def test_undo_cannot_restore_links_to_a_reserved_device(
    proj: ProjectService, remove_range: bool
) -> None:
    device = _device(proj)
    co = next(c for c in device.get_visible_com_objects() if c.db_id is not None)
    ga = proj.create_group_address("1/1/1", "Test")
    assert ga is not None
    assert proj.link_com_object_to_ga(co.db_id, ga) is not None
    linked = proj.cursor
    if remove_range:
        proj.remove_group_range(proj.get_group_range_tree()[0].id)
    else:
        proj.remove_group_address(ga)
    removed = proj.cursor
    proj.set_programming_guard(
        lambda node: "busy" if node in (None, device.node_id) else None
    )
    with pytest.raises(ValueError, match="busy"):
        proj.undo()
    with pytest.raises(ValueError, match="busy"):
        proj.jump_to(linked)
    assert proj.cursor == removed
    assert _linked(proj, [co]) == 0
    proj.set_programming_guard(lambda _: None)
    assert proj.undo()
    assert _linked(proj, [co]) == 1


def test_reserved_peer_on_a_secure_group_address(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.proj.core import events

    device = _device(proj)
    other_id = proj.clone_device(device.node_id)[0]
    other = next(d for d in proj.devices if d.node_id == other_id)
    first = next(
        c.db_id for c in device.get_visible_com_objects() if c.db_id is not None
    )
    second = next(
        c.db_id for c in other.get_visible_com_objects() if c.db_id is not None
    )
    ga = proj.create_group_address("1/1/1", "Test")
    assert ga is not None
    assert proj.link_com_object_to_ga(first, ga) is not None
    proj.set_programming_guard(
        lambda node: "busy" if node in (None, device.node_id) else None
    )
    # A plain link only affects its own device.
    link = proj.link_com_object_to_ga(second, ga)
    assert link is not None
    monkeypatch.setattr(events, "secure_commissioned", lambda _: True)
    with pytest.raises(ValueError, match="busy"):
        proj.unlink_com_object_from_ga(link)
    with pytest.raises(ValueError, match="busy"):
        proj.undo()
    proj.set_programming_guard(lambda _: None)
    proj.unlink_com_object_from_ga(link)
    proj.set_programming_guard(
        lambda node: "busy" if node in (None, device.node_id) else None
    )
    with pytest.raises(ValueError, match="busy"):
        proj.link_com_object_to_ga(second, ga)
    with pytest.raises(ValueError, match="busy"):
        proj.undo()


def _join_group(proj: ProjectService, node_id: int, ga_id: int) -> None:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    obj = next(c.db_id for c in device.get_visible_com_objects() if c.db_id is not None)
    assert proj.link_com_object_to_ga(obj, ga_id) is not None


def _reserve(proj: ProjectService, node_id: int) -> list[str]:
    refused: list[str] = []
    proj.set_programming_guard(
        lambda node: "busy" if node in (None, node_id) else None, refused.append
    )
    return refused


@pytest.mark.parametrize("groups", [False, True])
def test_shift_aborts_before_moving_the_unreserved_address(
    proj: ProjectService, groups: bool
) -> None:
    plugin = _plugin(proj)
    node = _device(proj).node_id
    if groups:
        first = proj.create_group_address("0/0/1", "First")
        second = proj.create_group_address("0/0/2", "Second")
        assert first is not None and second is not None
        _join_group(proj, node, first)
        shift = plugin.tools_shift_group_addresses
    else:
        first, second = node, proj.clone_device(node)[0]
        shift = plugin.tools_shift_addresses
    _reserve(proj, node)
    before = proj.cursor
    assert shift([first, second], 1) == (0, ["busy"])
    assert proj.cursor == before
    proj.set_programming_guard(lambda _: None)
    assert shift([first, second], 1) == (2, [])


def _device_builds(proj: ProjectService) -> list[str]:
    """Filled with an entry for each time all devices are built from now on."""
    builds: list[str] = []
    proj.build_progress = lambda done, _total, label: (
        builds.append(label) if done == 1 else None
    )
    return builds


def test_a_group_address_shift_builds_the_devices_once(proj: ProjectService) -> None:
    node = _device(proj).node_id
    nodes = [node, *proj.clone_device(node, 2)]
    ids: list[int] = []
    for number, each in enumerate(nodes, start=1):
        ga_id = proj.create_group_address(f"0/0/{number}", f"GA {number}")
        assert ga_id is not None
        _join_group(proj, each, ga_id)
        ids.append(ga_id)
    assert len(proj.devices) == 3
    builds = _device_builds(proj)
    steps = len(proj.history())
    assert _plugin(proj).tools_shift_group_addresses(ids, 1) == (3, [])
    assert len(proj.devices) == 3
    assert len(builds) <= 1
    assert [ga.address for ga in proj.group_addresses] == ["0/0/2", "0/0/3", "0/0/4"]
    assert len(proj.history()) == steps + 1
    newest = max(proj.history(), key=lambda entry: entry.id)
    assert newest.display_text == M.TOOLS_SHIFT_GA_DONE(3).format(count=3)


def _addresses_of(proj: ProjectService, nodes: list[int]) -> list[str]:
    by_id = {d.node_id: d.individual_address for d in proj.devices}
    return [by_id[node] for node in nodes]


def test_an_address_shift_builds_the_devices_once(proj: ProjectService) -> None:
    node = _device(proj).node_id
    nodes = [node, *proj.clone_device(node, 3)]
    before = _addresses_of(proj, nodes)
    assert before == ["1.1.1", "1.1.2", "1.1.3", "1.1.4"]
    builds, steps = _device_builds(proj), len(proj.history())
    assert _plugin(proj).tools_shift_addresses(nodes, 1) == (4, [])
    after = _addresses_of(proj, nodes)
    assert len(builds) <= 1
    assert after == ["1.1.2", "1.1.3", "1.1.4", "1.1.5"]
    assert len(proj.history()) == steps + 1
    assert proj.undo() and _addresses_of(proj, nodes) == before
    assert proj.redo() and _addresses_of(proj, nodes) == after


def _new_segment(proj: ProjectService, number: int, medium: str) -> int:
    """The main segment of a new line 1.``number``."""
    area = next(a.id for a in proj.get_areas() if a.area_number == 1)
    line_id = proj.create_line(area, number, "", medium)
    segment = next(ln for ln in proj.get_lines(area) if ln.id == line_id)
    assert segment.main_segment_id is not None
    return segment.main_segment_id


@pytest.mark.parametrize("secure", [False, True])
@pytest.mark.parametrize("by", ["Move to", "drop on the line"])
def test_moving_devices_to_a_line_builds_the_devices_once(
    proj: ProjectService, by: str, secure: bool
) -> None:
    if secure:
        nodes = list(_secure_pair(proj))
        nodes += proj.clone_device(nodes[0], 2)
        # Each of them is a sender in the security table of the others.
        ga = proj.create_group_address("0/0/1", "Shared")
        assert ga is not None
        for node in nodes:
            _join_group(proj, node, ga)
    else:
        nodes = [_device(proj).node_id]
        nodes += proj.clone_device(nodes[0], 3)
    segment = _new_segment(proj, 2, "MT-0")
    before = _addresses_of(proj, nodes)
    plugin = _plugin(proj)
    devices = {d.node_id: d for d in proj.devices}
    builds, steps = _device_builds(proj), len(proj.history())
    with proj.one_undo_step():
        for node in nodes:
            if by == "Move to":
                proj.move_device_to_segment(node, segment)
            else:
                plugin._on_move_device(devices[node], 1, 2)  # pyright: ignore[reportPrivateUsage]
    after = _addresses_of(proj, nodes)
    assert len(builds) <= 1
    assert after == ["1.2.1", "1.2.2", "1.2.3", "1.2.4"]
    assert len(proj.history()) == steps + 1
    assert proj.undo() and _addresses_of(proj, nodes) == before
    assert proj.redo() and _addresses_of(proj, nodes) == after


@pytest.mark.parametrize("by", ["segment", "address"])
def test_a_refused_move_names_the_device_as_the_step_has_it(
    proj: ProjectService, by: str
) -> None:
    """An edit before it in the same step gave the device another address."""
    device = _device(proj)
    node, name = device.node_id, device.display_name
    line, rf_line = _new_segment(proj, 2, "MT-0"), _new_segment(proj, 3, "MT-2")
    before = proj.history()
    with (
        pytest.raises(MediumError) as refused,
        proj.one_undo_step(atomic=True),
    ):
        proj.move_device_to_segment(node, line)
        if by == "segment":
            proj.move_device_to_segment(node, rf_line)
        else:
            proj.set_device_individual_address(node, "1.2.1", "1.3.1")
    assert medium_error_text(refused.value) == medium_error_text(
        MediumError("device_line_medium", device=f"1.2.1  {name}")
    )
    assert proj.history() == before
    assert _addresses_of(proj, [node]) == ["1.1.1"]


@pytest.mark.parametrize("raising", [False, True], ids=["window", "MCP"])
def test_a_group_address_shift_refused_midway_changes_nothing(
    proj: ProjectService, raising: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step for the second address would change a device being programmed."""
    first = proj.create_group_address("0/0/1", "First")
    second = proj.create_group_address("0/0/2", "Second")
    assert first is not None and second is not None
    proj.rename_group_address(first, "Undone")
    assert proj.undo() and proj.can_redo()
    before = proj.history()
    told: list[str] = []
    proj.set_programming_guard(lambda _: None, told.append)
    reasons = iter((None, "busy"))
    monkeypatch.setattr(proj, "_step_conflict", lambda _step: next(reasons, None))
    shift = _plugin(proj).tools_shift_group_addresses
    if raising:
        token = raise_on_refusal.set(True)
        try:
            with pytest.raises(ValueError, match="busy"):
                shift([first, second], 1)
        finally:
            raise_on_refusal.reset(token)
        assert told == []
    else:
        refused = f"0/0/2: {M.OPERATION_FAILED}"
        assert shift([first, second], 1) == (0, [refused])
        assert told == ["busy"]
    assert proj.history() == before and proj.can_redo()
    assert [ga.address for ga in proj.group_addresses] == ["0/0/1", "0/0/2"]


def test_zero_device_shift_leaves_a_reserved_address_in_place(
    proj: ProjectService,
) -> None:
    node = _device(proj).node_id
    _reserve(proj, node)
    before = proj.cursor
    assert _plugin(proj).tools_shift_addresses([node], 0) == (0, [])
    assert proj.cursor == before


def test_replace_preflights_secure_peers_before_removing_target(
    proj: ProjectService,
) -> None:
    plugin = _plugin(proj)
    peer = _device(proj).node_id
    target = proj.clone_device(peer)[0]
    ga = proj.create_group_address("0/0/1", "Shared")
    assert ga is not None
    _join_group(proj, peer, ga)
    _join_group(proj, target, ga)
    proj.set_project_password("test")
    proj.set_secure_commissioning(_device(proj), True)
    _reserve(proj, peer)
    before = proj.cursor
    assert plugin.tools_replace_device(target, peer) == (0, ["busy"])
    assert proj.cursor == before
    assert proj.find_device_by_node_id(target) is not None
    assert len(proj.get_assignments_for_ga(ga)) == 2
    proj.set_programming_guard(lambda _: None)
    assert plugin.tools_replace_device(target, peer) == (1, [])
    assert len(proj.get_assignments_for_ga(ga)) == 2


def test_replace_rolls_back_if_relinking_fails(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _device(proj).node_id
    template = proj.clone_device(target)[0]
    ga = proj.create_group_address("0/0/1", "Test")
    assert ga is not None
    _join_group(proj, target, ga)
    before = proj.history()
    monkeypatch.setattr(proj, "link_com_object_to_ga", lambda *a, **kw: None)
    mapped, errors = _plugin(proj).tools_replace_device(target, template)
    assert mapped == 0 and errors
    assert proj.history() == before
    assert {d.node_id for d in proj.devices} == {target, template}
    assert len(proj.get_assignments_for_ga(ga)) == 1


def test_secure_commissioning_checks_peers_without_loaded_flags(
    proj: ProjectService,
) -> None:
    peer = _device(proj).node_id
    other_id = proj.clone_device(peer)[0]
    ga = proj.create_group_address("0/0/1", "Shared")
    assert ga is not None
    _join_group(proj, peer, ga)
    _join_group(proj, other_id, ga)
    proj.set_project_password("test")
    other = proj.find_device_by_node_id(other_id)
    assert other is not None
    refused = _reserve(proj, peer)
    before = proj.cursor
    proj.set_secure_commissioning(other, True)
    assert refused == ["busy"] and proj.cursor == before
    proj.set_programming_guard(lambda _: None)
    proj.set_secure_commissioning(other, True)
    after = proj.cursor
    # The peer was not loaded, so it is absent from the event's cleared flags.
    _reserve(proj, peer)
    assert not proj.undo() and proj.cursor == after
    proj.set_programming_guard(lambda _: None)
    assert proj.undo()
    _reserve(proj, peer)
    assert not proj.redo() and proj.cursor == before


@pytest.mark.parametrize("range_only", [False, True])
def test_group_import_and_history_check_reserved_addresses(
    proj: ProjectService, tmp_path: Path, range_only: bool
) -> None:
    node = _device(proj).node_id
    ga = proj.create_group_address("0/0/1", "Test")
    assert ga is not None
    _join_group(proj, node, ga)
    source = tmp_path / "groups.xml"
    security = ' Security="Off"' if range_only else ""
    address = "0/0/2" if range_only else "0/0/1"
    source.write_text(
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        '<GroupRange Name="Main" RangeStart="1" RangeEnd="2047">'
        f'<GroupRange Name="Middle" RangeStart="1" RangeEnd="255"{security}>'
        f'<GroupAddress Name="Updated" Address="{address}" DPTs="DPST-5-1" />'
        "</GroupRange></GroupRange></GroupAddress-Export>"
    )
    before = proj.cursor
    _reserve(proj, node)
    with pytest.raises(ValueError, match="busy"):
        proj.import_group_addresses(source)
    assert proj.cursor == before
    proj.set_programming_guard(lambda _: None)
    proj.import_group_addresses(source)
    after = proj.cursor
    _reserve(proj, node)
    assert not proj.undo()
    proj.jump_to(before)
    assert proj.cursor == after
    proj.set_programming_guard(lambda _: None)
    assert proj.undo()
    _reserve(proj, node)
    assert not proj.redo() and proj.cursor == before


def test_replace_brings_the_device_back_if_no_copy_can_be_made(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _device(proj).node_id
    template = proj.clone_device(target)[0]
    before = proj.history()
    monkeypatch.setattr(proj, "clone_device", lambda *_a, **_k: [])
    mapped, errors = _plugin(proj).tools_replace_device(target, template)
    assert mapped == 0 and errors
    assert proj.history() == before
    assert {d.node_id for d in proj.devices} == {target, template}


@pytest.mark.parametrize("groups", [False, True])
def test_shift_rolls_back_the_first_write_if_the_next_is_rejected(
    proj: ProjectService, groups: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = _plugin(proj)
    if groups:
        first = proj.create_group_address("0/0/1", "First")
        second = proj.create_group_address("0/0/2", "Second")
        assert first is not None and second is not None
        shift = plugin.tools_shift_group_addresses
        setter = "_renumber_group_address"
    else:
        first = _device(proj).node_id
        second = proj.clone_device(first)[0]
        shift = plugin.tools_shift_addresses
        setter = "set_device_individual_address"
    original = getattr(proj, setter)
    before = proj.history()
    written: list[int] = []

    def refuse_lower_address(key: int, *args: Any, **kwargs: Any) -> bool:
        if key == first:
            return False
        assert original(key, *args, **kwargs)
        written.append(key)
        return True

    monkeypatch.setattr(proj, setter, refuse_lower_address)
    changed, errors = shift([first, second], 1)
    assert written == [second]
    assert changed == 0 and errors
    assert proj.history() == before


def test_sender_address_and_history_check_reserved_secure_peer(
    proj: ProjectService,
) -> None:
    peer = _device(proj).node_id
    sender = proj.clone_device(peer)[0]
    ga = proj.create_group_address("0/0/1", "Shared")
    assert ga is not None
    _join_group(proj, peer, ga)
    _join_group(proj, sender, ga)
    _reserve(proj, peer)
    # A plain group address does not put the sender into its peer's security table.
    assert proj.set_device_individual_address(sender, "1.1.2", "1.1.3")
    proj.set_programming_guard(lambda _: None)
    proj.set_project_password("test")
    for node in (peer, sender):
        device = proj.find_device_by_node_id(node)
        assert device is not None
        proj.set_secure_commissioning(device, True)
    before = proj.cursor
    _reserve(proj, peer)
    assert not proj.set_device_individual_address(sender, "1.1.3", "1.1.4")
    assert _plugin(proj).tools_shift_addresses([sender], 1) == (0, ["busy"])
    assert proj.cursor == before
    proj.set_programming_guard(lambda _: None)
    assert proj.set_device_individual_address(sender, "1.1.3", "1.1.4")
    _reserve(proj, peer)
    assert not proj.undo()
    proj.set_programming_guard(lambda _: None)
    assert proj.undo()
    _reserve(proj, peer)
    assert not proj.redo()


@pytest.mark.parametrize("parked", [True, False])
def test_replace_preserves_an_unassigned_address(
    proj: ProjectService, parked: bool
) -> None:
    target = _device(proj).node_id
    template = proj.clone_device(target)[0]
    if parked:
        proj.park_device(target)
    else:
        proj.unlink_device(target)
    segment = proj.device_segments().get(target)
    assert _plugin(proj).tools_replace_device(target, template) == (0, [])
    replacement = next(d for d in proj.devices if d.node_id != template)
    assert not replacement.individual_address
    assert proj.device_segments().get(replacement.node_id) == segment


def test_reserved_device_metadata_is_editable_in_both_directions(
    proj: ProjectService,
) -> None:
    plugin = _plugin(proj)
    device = _device(proj)
    obj = next(c for c in device.get_visible_com_objects() if c.db_id is not None)
    ga = proj.create_group_address("1/1/1", "Test")
    assert ga is not None
    _join_group(proj, device.node_id, ga)
    building = proj.create_space(None, "Building", "House")
    space = proj.create_space(building, "Room", "Hall")
    assert space is not None
    refused = _reserve(proj, device.node_id)
    before = proj.cursor
    plugin._handle_name_change(device, device.name, "New")  # pyright: ignore[reportPrivateUsage]
    plugin._handle_description_change(device, device.description, "More")  # pyright: ignore[reportPrivateUsage]
    assert (device.name, device.description) == ("New", "More")
    proj.rename_group_address(ga, "Changed")
    proj.set_com_object_description(device, obj.id, "Note")
    assert proj.set_device_space(device.node_id, space) is None
    for _ in range(5):
        assert proj.undo()
    assert proj.cursor == before
    for _ in range(5):
        assert proj.redo()
    assert (_device(proj).name, _device(proj).description) == ("New", "More")
    assert not refused


def test_reserved_device_project_settings(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from editor_gui.plugins.project.program_queue import ProgramQueue, QueueItem
    from xknxeditor.download.scope import DownloadScope

    device = _device(proj)
    proj.set_project_code_page("utf-8")
    refused: list[str] = []
    queue = ProgramQueue(is_busy=lambda: True, start=lambda _: None)
    proj.set_programming_guard(queue.programming, refused.append)
    item = QueueItem(device.node_id, "1.1.1", "Switch", DownloadScope.FULL)
    queue.enqueue(item)
    proj.set_project_code_page("iso-8859-5")
    assert proj.undo() and proj.project_code_page() == "utf-8"
    assert proj.redo() and proj.project_code_page() == "iso-8859-5"
    assert not refused
    # A TP device does not use the installation's IP settings.
    proj.set_ip_routing(latency=1000)
    proj.set_backbone_security("Off")
    assert proj.backbone_security() == "Off"
    monkeypatch.setattr(proj._catalog, "hardware_is_ip_enabled", lambda _: True)  # pyright: ignore[reportPrivateUsage]
    before = proj.cursor
    proj.set_backbone_security(None)
    proj.set_ip_routing(latency=2000)
    assert not proj.undo()
    assert proj.cursor == before
    assert proj.backbone_security() == "Off"
    assert refused == [item.conflict_message()] * 3


def test_certificate_guard_follows_serial_and_history(proj: ProjectService) -> None:
    from editor_gui.device_info import serial_to_project
    from xknxeditor.proj.core.fdsk import Fdsk

    device = _device(proj)
    proj.set_project_password("test")
    cert = Fdsk(b"123456", bytes(16))
    proj.set_device_commissioning(
        device.node_id, serial_number=serial_to_project(cert.serial_number)
    )
    proj.add_device_certificate(cert.label)
    refused = _reserve(proj, device.node_id)
    before = proj.cursor
    with pytest.raises(ValueError, match="busy"):
        proj.add_device_certificate(cert.label)
    proj.remove_device_certificate(cert.serial_number)
    assert not proj.undo()
    assert proj.cursor == before
    other = Fdsk(b"654321", bytes(16))
    proj.add_device_certificate(other.label)
    assert proj.undo()
    assert proj.redo()
    proj.remove_device_certificate(other.serial_number)
    assert refused == ["busy", "busy"]


@pytest.mark.parametrize("operation", ["remove", "undo_add", "remove_line"])
def test_deleting_a_secure_sender_checks_reserved_peers(
    proj: ProjectService, operation: str
) -> None:
    peer = _device(proj)
    proj.set_project_password("test")
    proj.set_secure_commissioning(peer, True)
    ga = proj.create_group_address("0/0/1", "Shared")
    assert ga is not None
    _join_group(proj, peer.node_id, ga)
    area = next(a.id for a in proj.get_areas() if a.area_number == 1)
    line = proj.create_line(area, 2, medium_type="MT-0")
    assert line is not None
    with proj.one_undo_step("Add sender"):
        sender = proj.clone_device(peer.node_id)[0]
        assert proj.set_device_individual_address(sender, "1.1.2", "1.2.2")
        device = proj.find_device_by_node_id(sender)
        assert device is not None
        proj.set_secure_commissioning(device, True)
        _join_group(proj, sender, ga)
    before = proj.cursor
    refused = _reserve(proj, peer.node_id)

    def remove() -> None:
        if operation == "remove_line":
            proj.remove_line(line)
        elif operation == "undo_add":
            assert not proj.undo()
        else:
            proj.remove_device(sender)

    remove()
    assert refused == ["busy"]
    assert proj.cursor == before
    assert proj.find_device_by_node_id(sender) is not None
    if operation != "undo_add":
        proj.set_programming_guard(lambda _: None)
        remove()
        assert proj.find_device_by_node_id(sender) is None
        _reserve(proj, peer.node_id)
        assert not proj.undo()
        proj.set_programming_guard(lambda _: None)
        assert proj.undo()
        _reserve(proj, peer.node_id)
        assert not proj.redo()


@pytest.mark.parametrize("source", ["explicit", "deferred", "button"])
@pytest.mark.parametrize("secure", [False, True])
def test_certificate_guard_checks_queue_only_serial(
    proj: ProjectService, source: str, secure: bool
) -> None:
    from editor_gui.plugins.project.program_queue import ProgramQueue, QueueItem
    from editor_gui.plugins.project.tests.test_code_page import add_text_device
    from xknxeditor.download.scope import DownloadScope
    from xknxeditor.proj.core.fdsk import Fdsk

    proj.set_project_password("test")
    node = _device(proj).node_id if secure else add_text_device(proj)
    device = proj.find_device_by_node_id(node)
    assert device is not None
    assert device.individual_address
    assert (proj.secure_commissioning(device) is not None) == secure
    cert = Fdsk(b"123456", bytes(16))
    proj.add_device_certificate(cert.label)
    queue = ProgramQueue(is_busy=lambda: True, start=lambda _: None)
    proj.set_programming_guard(
        queue.programming, certificate=queue.certificate_conflict
    )
    item = QueueItem(
        device.node_id,
        device.individual_address,
        "Switch",
        DownloadScope.INDIVIDUAL_ADDRESS,
        serial_number=cert.serial_number if source == "explicit" else None,
        read_serial="required" if source == "deferred" else None,
        waiting_for_button=source == "button",
    )
    queue.enqueue(item)
    if not secure and source != "explicit":
        proj.remove_device_certificate(cert.serial_number)
        assert not proj.device_certificate_list()
        assert proj.undo() and proj.device_certificate_list()
        assert proj.redo() and not proj.device_certificate_list()
        proj.add_device_certificate(cert.label)
        assert proj.device_certificate_list()
        return
    before = proj.cursor
    with pytest.raises(ValueError, match=re.escape(item.conflict_message())):
        proj.add_device_certificate(cert.label)
    with pytest.raises(ValueError, match=re.escape(item.conflict_message())):
        proj.remove_device_certificate(cert.serial_number)
    with pytest.raises(ValueError, match=re.escape(item.conflict_message())):
        proj.undo()
    assert proj.cursor == before
    queue.cancel_item(item)
    proj.remove_device_certificate(cert.serial_number)
    assert not proj.device_certificate_list()


def test_gui_dali_read_fails_when_its_backup_would_change_a_reserved_device(
    proj: ProjectService,
) -> None:
    from concurrent.futures import Future

    from editor_gui.plugins.project.program_queue import (
        OperationState,
        ProgramQueue,
        QueueItem,
    )
    from xknxeditor.download.scope import DownloadScope

    device = _device(proj)
    plugin: Any = _plugin(proj)
    plugin._api.connection = Mock()
    future: Future[Any] = Future()
    queue = ProgramQueue(is_busy=lambda: future.done(), start=lambda _: future)
    plugin.operations = OperationsService.__new__(OperationsService)
    plugin.operations._api = plugin._api
    plugin.operations.program_queue = queue
    proj.set_programming_guard(queue.programming, Mock())
    before = proj.cursor
    item = plugin.operations.enqueue_action(
        device.node_id,
        "dali",
        op=None,
        text="Scan",
        ended=lambda: proj.persist_device_blob(
            device, "DaliGC16-Backup-Store", b"backup"
        ),
    )
    download = QueueItem(device.node_id, "1.1.1", "Gateway", DownloadScope.FULL)
    queue.enqueue(download)
    future.set_result("scan")
    assert item.ended.result(timeout=0).state is OperationState.FAILED
    assert item.message == download.conflict_message()
    assert item.result is None
    assert proj.cursor == before


def test_secure_peer_allows_line_medium_and_domain_changes_but_not_removal(
    proj: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xknxeditor.proj.core.medium import MEDIUM_IP, MEDIUM_RF, MEDIUM_TP

    peer = _device(proj)
    proj.set_project_password("test")
    proj.set_secure_commissioning(peer, True)
    ga = proj.create_group_address("0/0/1", "Shared")
    assert ga is not None
    _join_group(proj, peer.node_id, ga)
    area = next(a.id for a in proj.get_areas() if a.area_number == 1)
    line = proj.create_line(area, 2, medium_type=MEDIUM_TP)
    assert line is not None
    # The main segment must be empty for its medium to change.
    segment = proj.add_segment(line, medium_type=MEDIUM_RF)
    assert segment is not None
    sender = proj.clone_device(peer.node_id)[0]
    monkeypatch.setattr(
        proj._catalog,  # pyright: ignore[reportPrivateUsage]
        "program_media",
        lambda _: ({MEDIUM_TP, MEDIUM_RF}, False),
    )
    proj.move_device_to_segment(sender, segment)
    assert proj.device_segments()[sender] == segment
    _join_group(proj, sender, ga)
    refused = _reserve(proj, peer.node_id)
    proj.set_line_medium(line, MEDIUM_IP)
    assert proj.undo()
    assert proj.redo()
    current = proj.find_line(line)
    assert current is not None and current.medium_type == MEDIUM_IP
    assert proj.set_element_domain_address("segment", segment, "0002:00000001") is None
    assert proj.undo()
    assert proj.redo()
    details = proj.element_details("segment", segment)
    assert details is not None and details.domain_address == "0002:00000001"
    assert not refused
    proj.remove_line(line)
    assert refused == ["busy"]
    assert proj.find_line(line) is not None
    own_refused = _reserve(proj, sender)
    assert not proj.undo()
    proj.set_line_medium(line, MEDIUM_TP)
    proj.set_element_domain_address("segment", segment, "0002:00000002")
    assert own_refused == ["busy"] * 3


# -- devices a step reaches over KNX Data Secure ----------------------------------------------


def _object(proj: ProjectService, node_id: int) -> Any:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return next(c for c in device.get_visible_com_objects() if c.db_id is not None)


def _loaded_groups(proj: ProjectService, *nodes: int) -> list[bool]:
    infos = [proj.get_device_info(node) for node in nodes]
    return [info is not None and info.communication_part_loaded for info in infos]


def _secure_pair(proj: ProjectService) -> tuple[int, int]:
    """Two devices commissioned securely, the second one a copy of the first."""
    first = _device(proj).node_id
    second = proj.clone_device(first)[0]
    proj.set_project_password("test")
    for node in (first, second):
        device = proj.find_device_by_node_id(node)
        assert device is not None
        proj.set_secure_commissioning(device, True)
    return first, second


def _refused_both_ways(
    proj: ProjectService, peer: int, step: Callable[[], object]
) -> None:
    """``step`` is refused while ``peer`` is programmed, and so are its undo and redo."""
    before, history = proj.cursor, proj.history()
    refused = _reserve(proj, peer)
    step()
    assert refused == ["busy"]
    assert (proj.cursor, proj.history()) == (before, history)
    proj.set_programming_guard(lambda _: None)
    step()
    after = proj.cursor
    assert after != before
    refused = _reserve(proj, peer)
    assert not proj.undo()
    proj.jump_to(before)
    assert refused == ["busy", "busy"] and proj.cursor == after
    proj.set_programming_guard(lambda _: None)
    assert proj.undo()
    refused = _reserve(proj, peer)
    assert not proj.redo()
    assert refused == ["busy"] and proj.cursor == before
    # Programming that cannot reach the step does not stop it.
    proj.set_programming_guard(lambda node: "busy" if node is None else None)
    assert proj.redo()
    assert proj.undo()


def test_a_link_waits_for_a_peer_on_another_group_address(
    proj: ProjectService,
) -> None:
    """The first device has both group addresses on one object: in the clear on one of them, it
    is on the other too, which the second device takes part in."""
    first, second = _secure_pair(proj)
    plain = proj.clone_device(first)[0]
    device = proj.find_device_by_node_id(plain)
    assert device is not None
    proj.set_secure_commissioning(device, False)
    one, two = (proj.create_group_address(None, name) for name in ("One", "Two"))
    assert one is not None and two is not None
    _join_group(proj, first, one)
    _join_group(proj, first, two)
    _join_group(proj, second, two)
    joining = _object(proj, plain).db_id
    _refused_both_ways(proj, second, lambda: proj.link_com_object_to_ga(joining, one))
    link = proj.link_com_object_to_ga(joining, one)
    assert link is not None
    _refused_both_ways(proj, second, lambda: proj.unlink_com_object_from_ga(link))
    _refused_both_ways(proj, second, lambda: proj.remove_device(plain))


def test_a_flag_that_makes_a_sender_waits_for_its_receiver(
    proj: ProjectService,
) -> None:
    sender, receiver = _secure_pair(proj)
    ga = proj.create_group_address("0/0/1", "Shared")
    assert ga is not None

    def communicate(value: bool) -> None:
        device = proj.find_device_by_node_id(sender)
        assert device is not None
        proj.set_flag(device, _object(proj, sender).id, "communication", value)

    for flag in ("transmit", "communication"):
        device = proj.find_device_by_node_id(sender)
        assert device is not None
        proj.set_flag(device, _object(proj, sender).id, flag, flag == "transmit")
    _join_group(proj, sender, ga)
    _join_group(proj, receiver, ga)
    for node in (sender, receiver):
        proj.record_download(node, "full")
    _refused_both_ways(proj, receiver, lambda: communicate(True))
    assert _loaded_groups(proj, sender, receiver) == [True, True]
    communicate(True)
    assert _loaded_groups(proj, sender, receiver) == [False, False]
    # The live object was not left with a flag the project refused.
    proj.record_download(receiver, "full")
    _reserve(proj, receiver)
    communicate(False)
    assert _object(proj, sender).flags.communication is True


def test_a_parameter_that_hides_a_linked_object_waits_for_the_peer(
    proj: ProjectService,
) -> None:
    # The Gira push-button's "combine K1/K2" selector: 1 replaces the two single-key channels.
    combine = "M-0008_A-7072-21-5CC3-O000A_P-106_R-153"
    first, second = _secure_pair(proj)
    ga = proj.create_group_address("0/0/1", "Shared")
    assert ga is not None
    _join_group(proj, first, ga)
    _join_group(proj, second, ga)
    for node in (first, second):
        proj.record_download(node, "full")
    device = proj.find_device_by_node_id(first)
    assert device is not None
    value, before = device.get_param_value(combine), proj.cursor
    objects = {co.id for co in device.get_visible_com_objects()}
    _reserve(proj, second)
    with pytest.raises(ValueError, match="busy"):
        proj.edit_params(device, [(combine, "1")])
    device = proj.find_device_by_node_id(first)
    assert device is not None and proj.cursor == before
    assert device.get_param_value(combine) == value
    assert {co.id for co in device.get_visible_com_objects()} == objects
    proj.set_programming_guard(lambda _: None)
    assert proj.edit_params(device, [(combine, "1")])
    assert len(proj.get_assignments_for_ga(ga)) == 1
    assert _loaded_groups(proj, first, second) == [False, False]
    _reserve(proj, second)
    assert not proj.undo()
    proj.set_programming_guard(lambda _: None)
    assert proj.undo()
    assert len(proj.get_assignments_for_ga(ga)) == 2
    assert _loaded_groups(proj, first, second) == [True, True]


@pytest.mark.parametrize("on_group", [False, True])
def test_an_import_the_devices_cannot_take_is_refused(
    proj: ProjectService, tmp_path: Path, on_group: bool
) -> None:
    from editor_gui.plugins.project.messages import S as M

    node = _device(proj).node_id
    ga = proj.create_group_address("0/0/1", "Test")
    assert ga is not None
    _join_group(proj, node, ga)
    proj.record_download(node, "full")

    def source(mode: str) -> Path:
        security = f' Security="{mode}"'
        group, address = (security, "") if on_group else ("", security)
        path = tmp_path / "groups.xml"
        path.write_text(
            '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
            '<GroupRange Name="Main" RangeStart="1" RangeEnd="2047">'
            f'<GroupRange Name="Middle" RangeStart="1" RangeEnd="255"{group}>'
            f'<GroupAddress Name="New" Address="0/0/1"{address} />'
            "</GroupRange></GroupRange></GroupAddress-Export>"
        )
        return path

    before = proj.history()
    with pytest.raises(ValueError) as refused:
        proj.import_group_addresses(source("On"))
    assert str(refused.value) == (
        M.GROUP_SECURE_ON_REFUSED if on_group else M.GA_SECURE_ON_REFUSED
    )
    proj.com_object_requires_security = lambda _: True  # type: ignore[method-assign]
    with pytest.raises(ValueError) as refused:
        proj.import_group_addresses(source("Off"))
    assert str(refused.value) == M.GA_SECURE_REQUIRED
    assert proj.history() == before
    assert _loaded_groups(proj, node) == [True]
    del proj.com_object_requires_security
    proj.import_group_addresses(source("Off"))
    assert _loaded_groups(proj, node) == [False]
    assert proj.undo()
    assert _loaded_groups(proj, node) == [True]


_COMBINE = "M-0008_A-7072-21-5CC3-O000A_P-106_R-153"


def _pair_on_a_group_address(proj: ProjectService) -> tuple[int, int]:
    first, second = _secure_pair(proj)
    ga = proj.create_group_address("0/0/1", "Shared")
    assert ga is not None
    for node in (first, second):
        _join_group(proj, node, ga)
        proj.record_download(node, "full")
    return first, second


def test_a_button_script_that_is_refused_ends(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import Future

    from editor_gui.plugins.project import button_runner
    from xknxeditor.prod.parser_v2.ui import UiButton

    first, second = _pair_on_a_group_address(proj)
    device = proj.find_device_by_node_id(first)
    assert device is not None
    value, before = device.get_param_value(_COMBINE), proj.cursor
    monkeypatch.setattr(
        button_runner,
        "run_offline_button",
        lambda *_a, **_k: device.change_param_values([(_COMBINE, "1")], validate=False),
    )
    _reserve(proj, second)
    log: Any = SimpleNamespace(info=Mock(), warning=Mock(), error=Mock())
    runner = button_runner.ButtonRunner(proj, log)
    ended: Future[Any] = Future()
    button = UiButton(id="B-1", text="Run", handler="h", handler_parameters=None)
    assert runner.start(device, button, ended=ended)
    while runner.busy:
        runner.poll()
    assert ended.result(timeout=0).error == "busy"
    assert proj.cursor == before
    device = proj.find_device_by_node_id(first)
    assert device is not None
    assert device.get_param_value(_COMBINE) == value
    assert proj.param_error(first, "B-1") == "busy"


def test_a_pasted_configuration_that_is_refused_is_told(proj: ProjectService) -> None:
    first, second = _pair_on_a_group_address(proj)
    source = proj.find_device_by_node_id(proj.clone_device(first)[0])
    assert source is not None
    proj.edit_params(source, [(_COMBINE, "1")])
    clip = proj.copy_device_config(source.node_id)
    assert clip is not None
    plugin: Any = _plugin(proj)
    told: list[str] = []
    plugin._api.tell_refused = told.append
    plugin._device_config_clipboard = clip
    plugin._paste_config_targets = lambda node: [node]
    before = proj.cursor
    _reserve(proj, second)
    plugin._on_paste_config(first, True, False)
    assert told == ["busy"] and proj.cursor == before


def test_a_configuration_pasted_to_several_devices_is_undone_in_one_step(
    proj: ProjectService,
) -> None:
    source = _device(proj).node_id
    targets = proj.clone_device(source, 2)
    device = proj.find_device_by_node_id(source)
    assert device is not None
    old = device.get_param_value(_COMBINE)
    proj.edit_params(device, [(_COMBINE, "1")])
    plugin: Any = _plugin(proj)
    plugin._device_config_clipboard = proj.copy_device_config(source)
    plugin._paste_config_targets = lambda _node: targets
    before = len(proj.history())

    def values() -> list[str | None]:
        devices = [proj.find_device_by_node_id(node) for node in targets]
        return [device and device.get_param_value(_COMBINE) for device in devices]

    plugin._on_paste_config(targets[0], True, True)
    assert values() == ["1", "1"]
    assert len(proj.history()) == before + 1
    assert proj.history()[0].display_text == M.HISTORY_EV_PASTED_CONFIG
    assert proj.undo()
    assert values() == [old, old]
    assert proj.redo()
    assert values() == ["1", "1"]


def test_a_refused_device_keeps_the_configuration_pasted_to_the_others(
    proj: ProjectService,
) -> None:
    first, second = _pair_on_a_group_address(proj)
    source, free = proj.clone_device(first, 2)
    device = proj.find_device_by_node_id(source)
    assert device is not None
    proj.edit_params(device, [(_COMBINE, "1")])
    plugin: Any = _plugin(proj)
    told: list[str] = []
    plugin._api.tell_refused = told.append
    plugin._device_config_clipboard = proj.copy_device_config(source)
    plugin._paste_config_targets = lambda _node: [first, free]
    before = len(proj.history())
    _reserve(proj, second)
    plugin._on_paste_config(first, True, False)
    assert told == ["busy"]
    pasted = proj.find_device_by_node_id(free)
    assert pasted is not None and pasted.get_param_value(_COMBINE) == "1"
    assert len(proj.history()) == before + 1


def test_a_configuration_pasted_to_one_device_is_named_so(
    proj: ProjectService,
) -> None:
    source = _device(proj)
    target = proj.clone_device(source.node_id)[0]
    ga = proj.create_group_address("1/1/1", "Light")
    assert ga is not None
    for co in source.get_visible_com_objects()[:2]:
        assert proj.link_com_object_to_ga(co.db_id, ga)
    plugin: Any = _plugin(proj)
    plugin._device_config_clipboard = proj.copy_device_config(source.node_id)
    plugin._paste_config_targets = lambda _node: [target]
    before = len(proj.history())
    plugin._on_paste_config(target, True, True)
    assert len(proj.history()) == before + 1
    assert proj.history()[0].display_text == M.HISTORY_EV_PASTED_CONFIG


@pytest.mark.parametrize("merge", [False, True])
@pytest.mark.parametrize("count", [1, 2])
def test_pasted_group_objects_are_undone_in_one_step(
    tmp_path_factory: pytest.TempPathFactory,
    proj: ProjectService,
    merge: bool,
    count: int,
) -> None:
    from dataclasses import replace

    from editor_gui.plugins.mcp.tests.test_server import _build_ctx

    api = replace(_build_ctx(tmp_path_factory.mktemp("editor")).api, project=proj)
    api.operations = OperationsService(api)
    table: Any = ProjectPlugin(api)._configure_panel._group_objects_table  # pyright: ignore[reportPrivateUsage]
    table._paste_merge = merge
    source = _device(proj)
    target_id = proj.clone_device(source.node_id)[0]
    objects = [co for co in source.get_visible_com_objects() if co.db_id is not None]
    copied = objects[:count]
    for number, co in enumerate(copied, 1):
        ga = proj.create_group_address(f"1/1/{number}", f"Light {number}")
        assert ga is not None and proj.link_com_object_to_ga(co.db_id, ga)
        for flag in ("read", "update"):
            proj.set_flag(source, co.id, flag, not getattr(co.flags, flag))

    def state() -> list[tuple[int, bool, bool]]:
        device = proj.find_device_by_node_id(target_id)
        assert device is not None
        found = [device.find_com_object(co.id) for co in copied]
        return [
            (
                len(proj.get_links_for_com_object(co.db_id)),
                co.flags.read,
                co.flags.update,
            )  # type: ignore[union-attr, arg-type]  # pyright: ignore[reportOptionalMemberAccess, reportArgumentType]
            for co in found
        ]

    before, history = state(), len(proj.history())
    table._selected = {co.id for co in copied}
    table._copy_checked(source.get_visible_com_objects(), _links_of(proj))
    target = proj.find_device_by_node_id(target_id)
    assert target is not None
    devices = proj.devices
    if count == 1:
        # "Paste" in the object's context menu.
        table._paste_to_object(target, target.find_com_object(copied[0].id))
    else:
        table._paste_to_checked(target, target.get_visible_com_objects())
    # The devices are not built again, which is slow in a large project.
    assert proj.devices is devices
    after = state()
    assert after == [(1, co.flags.read, co.flags.update) for co in copied]
    assert len(proj.history()) == history + 1
    assert proj.history()[0].display_text == S.HISTORY_EV_PASTED_GROUP_OBJECTS
    assert proj.undo()
    assert state() == before
    assert proj.redo()
    assert state() == after


def test_links_are_replaced_all_or_none(proj: ProjectService) -> None:
    first, second = _secure_pair(proj)
    plain = proj.clone_device(first)[0]
    device = proj.find_device_by_node_id(plain)
    assert device is not None
    proj.set_secure_commissioning(device, False)
    one, two, own = (
        proj.create_group_address(None, name) for name in ("One", "Two", "Own")
    )
    assert one is not None and two is not None and own is not None
    _join_group(proj, first, one)
    _join_group(proj, first, two)
    _join_group(proj, second, two)
    _join_group(proj, plain, own)
    target = _object(proj, plain).db_id
    plugin: Any = _plugin(proj)

    def linked() -> list[int]:
        return [a.group_address_id for a in proj.get_links_for_com_object(target)]

    history = proj.history()
    refused = _reserve(proj, second)
    plugin._paste_com_object_links(target, [(one, True)], True)
    assert refused == ["busy"]
    assert linked() == [own] and proj.history() == history
    proj.set_programming_guard(lambda _: None)
    before = len(history)
    plugin._paste_com_object_links(target, [(one, True)], True)
    assert linked() == [one] and len(proj.history()) == before + 1
    assert proj.undo()
    assert linked() == [own]


def test_a_module_object_sends_by_its_own_flags(tmp_path: Path) -> None:
    """Its stored id has the module instance in it, that of the application has not."""
    from editor_gui.plugins.base import Logger
    from editor_gui.plugins.catalog.service import CatalogService
    from editor_gui.plugins.logger.service import LogService
    from editor_gui.plugins.project.tests import test_module_instance_objects as modules
    from xknxeditor.prod.application import parse_application_xml

    xml = modules._XML.replace(  # pyright: ignore[reportPrivateUsage]
        'MinEtsVersion="5.0"', 'MinEtsVersion="5.0" IsSecureEnabled="true"'
    )
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    service.set_project_password("test")
    ga = service.create_group_address("0/0/1", "Shared")
    assert ga is not None
    nodes = [
        node
        for name in "AB"
        if (node := service.add_device("P-1", "HP-1", name, app)) is not None
    ]
    for node in nodes:
        device = service.find_device_by_node_id(node)
        assert device is not None
        service.set_secure_commissioning(device, True)
        _join_group(service, node, ga)
        service.record_download(node, "full")
    sender = service.find_device_by_node_id(nodes[0])
    assert sender is not None
    service.set_flag(sender, _object(service, nodes[0]).id, "transmit", True)
    assert _loaded_groups(service, *nodes) == [False, False]
    service.close()


def _interface(proj: ProjectService) -> tuple[int, int]:
    """A secure device whose tunnel the shared group address is assigned to, and its peer."""
    from xknxeditor.proj.models import Device, GroupAddress

    interface, peer = _secure_pair(proj)
    ga = proj.create_group_address("0/0/1", "Shared")
    assert ga is not None
    _join_group(proj, peer, ga)
    core, pid = proj._svc, proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    core.set_additional_address(pid, interface, 1, 100)
    session = core._state(pid).session  # pyright: ignore[reportPrivateUsage]
    session.get_one(GroupAddress, ga).source_id = "P-1_GA-1"
    row = session.get_one(Device, interface)
    row.extra_subtrees = {
        **(row.extra_subtrees or {}),
        "BusInterfaces": '<BusInterfaces><BusInterface RefId="BI-1"><Connectors>'
        '<Connector GroupAddressRefId="GA-1" /></Connectors></BusInterface>'
        "</BusInterfaces>",
    }
    session.commit()
    context = session.info["security_context"]
    context.interface_index = lambda *_: 1
    context.interface_secure = lambda _device, _ref, stored: stored
    # The next change of the devices would put another one in its place.
    core.set_security_context = lambda *_: None
    for node in (interface, peer):
        proj.record_download(node, "full")
    return interface, peer


def test_a_tunnelling_address_waits_for_its_receivers(proj: ProjectService) -> None:
    interface, peer = _interface(proj)
    _refused_both_ways(
        proj, peer, lambda: proj.set_additional_address(interface, 1, "101")
    )
    device = proj.find_device_by_node_id(interface)
    assert device is not None
    proj.set_additional_address(interface, 1, None)
    _refused_both_ways(proj, peer, lambda: proj.assign_additional_addresses(device, 1))


def test_an_assignment_to_a_tunnel_waits_for_the_receivers(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from .test_tunnel_group_addresses import with_tunnels

    with_tunnels(monkeypatch)
    interface, peer = _interface(proj)
    (shared,) = [ga.id for ga in proj.group_addresses if ga.name == "Shared"]
    change = functools.partial(
        proj.change_bus_interface_group_addresses, interface, "BI-1"
    )
    _refused_both_ways(proj, peer, lambda: change(remove=[shared]))
    change(remove=[shared])
    _refused_both_ways(proj, peer, lambda: change(add=[shared]))


def test_secure_tunnelling_waits_for_the_receivers(proj: ProjectService) -> None:
    interface, peer = _interface(proj)
    device = proj.find_device_by_node_id(interface)
    assert device is not None
    refused = _reserve(proj, peer)
    proj.set_ip_secure_settings(device, secure_tunnelling=False)
    assert refused == ["busy"]
    assert _loaded_groups(proj, peer) == [True]
    # A password is the interface's own matter.
    proj.set_ip_secure_settings(device, authentication_code="code-1")
    assert refused == ["busy"]
    proj.set_programming_guard(lambda _: None)
    proj.set_ip_secure_settings(device, secure_tunnelling=False)
    assert _loaded_groups(proj, peer) == [False]


def test_a_plugin_configuration_waits_for_the_peers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from editor_gui.plugins.project.tests.test_powertool import current, native_project

    proj, node = native_project(tmp_path, monkeypatch)
    app = proj._resolve_app()  # type: ignore[call-arg]
    peer = proj.add_device("P-1", "HP-1", "Peer", app)
    assert peer is not None
    for one in (node, peer):
        proj.setup_plugin(current(proj, one))
    proj.set_project_password("test")
    proj.set_secure_commissioning(current(proj, peer), True)
    ga = proj.create_group_address("1/1/1", "LED")
    assert ga is not None
    for one in (node, peer):
        db_id = current(proj, one).com_objects[1].db_id
        assert proj.link_com_object_to_ga(db_id, ga) is not None
        proj.record_download(one, "full")
    before = proj.cursor
    refused = _reserve(proj, peer)
    # It switches the object off that keeps the group address in the clear.
    proj.edit_plugin_parameter(current(proj, node), "powertool:2:function", "inactive")
    assert refused == ["busy"] and proj.cursor == before
    assert len(proj.get_assignments_for_ga(ga)) == 2
    proj.set_programming_guard(lambda _: None)
    proj.close()


def test_a_group_s_new_number_waits_for_the_security_proxy(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The coupler is on none of the group's addresses, but translates them."""
    outside = proj.clone_device(_device(proj).node_id)[0]
    coupler, inside = _secure_pair(proj)
    ga = proj.create_group_address("0/0/1", "Shared")
    assert ga is not None
    for node in (inside, outside):
        _join_group(proj, node, ga)
    core, pid = proj._svc, proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    area = core.create_area(pid, 0, 2, "Area")
    for line in (0, 1):
        core.create_line(pid, area, line, "Line")
    for node, address in ((coupler, "2.1.0"), (inside, "2.1.5"), (outside, "2.0.5")):
        core.set_individual_address(pid, node, address)
    # Of the class: a structural change makes a new context.
    context = type(core._state(pid).session.info["security_context"])  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(
        context,
        "coupler",
        lambda _self, device: (device.id == coupler, device.id == coupler),
    )
    monkeypatch.setattr(context, "can_send", lambda _self, _object: True)
    for node in (coupler, inside, outside):
        proj.record_download(node, "full")
    middle = proj.get_group_range_tree()[0].children[0].id

    def renumber() -> None:
        assert proj.set_element_address("group_range", middle, "3") is None

    _refused_both_ways(proj, coupler, renumber)
    renumber()
    assert _loaded_groups(proj, coupler, inside, outside) == [False] * 3
    main = proj.get_group_range_tree()[0].id
    proj.record_download(coupler, "full")
    _refused_both_ways(
        proj, coupler, lambda: proj.set_element_address("group_range", main, "2")
    )


@pytest.mark.parametrize("how", ["paste", "extended copy"])
@pytest.mark.parametrize("raises", [False, True])
def test_a_copy_that_sends_to_a_peer_waits_for_it(
    proj: ProjectService, how: str, raises: bool
) -> None:
    """The copies are made in many steps; the one that would add a sender to the peer's table
    ends them, and nothing is left of the ones before."""
    source, peer = _secure_pair(proj)
    alone, shared = (proj.create_group_address(a, "Group") for a in ("0/0/1", "0/0/2"))
    assert alone is not None and shared is not None
    for node, ga in ((source, alone), (source, shared), (peer, shared)):
        _join_group(proj, node, ga)
    for node in (source, peer):
        proj.record_download(node, "full")
    segment = proj.device_segments()[source]

    def copy() -> list[int]:
        if how == "paste":
            return proj.paste(
                "device",
                [source],
                PasteTarget("segment", segment),
                PasteOptions(count=2, group_addresses=GroupAddressCopy.KEEP),
            )
        return proj.extended_copy(
            [source], ExtendedCopyOptions(count=2, associations=General.KEEP)
        )

    proj.rename_group_address(alone, "Undone")
    assert proj.undo()
    before, history = proj.cursor, proj.history()
    refused = _reserve(proj, peer)
    token = raise_on_refusal.set(raises)
    try:
        if raises:
            with pytest.raises(ValueError, match="busy"):
                copy()
        else:
            assert copy() == []
            assert refused == ["busy"]
    finally:
        raise_on_refusal.reset(token)
    assert (proj.cursor, proj.history()) == (before, history)
    assert {device.node_id for device in proj.devices} == {source, peer}
    assert _loaded_groups(proj, source, peer) == [True, True]
    # One that does not reach the device being programmed is made.
    _reserve(proj, 999)
    made = copy()
    assert len(made) == 2
    assert _loaded_groups(proj, source, peer) == [False, False]
    assert proj.undo()
    assert proj.cursor == before
    assert _loaded_groups(proj, source, peer) == [True, True]


def test_a_new_security_proxy_waits_for_the_devices_behind_it(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = proj.clone_device(_device(proj).node_id)[0]
    spare, inside = _secure_pair(proj)
    ga = proj.create_group_address("0/0/1", "Shared")
    assert ga is not None
    for node in (inside, outside):
        _join_group(proj, node, ga)
    core, pid = proj._svc, proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    area = core.create_area(pid, 0, 2, "Area")
    for line in (0, 1):
        core.create_line(pid, area, line, "Line")
    core.set_individual_address(pid, inside, "2.1.5")
    core.set_individual_address(pid, outside, "2.0.5")
    context = core._state(pid).session.info["security_context"]  # pyright: ignore[reportPrivateUsage]
    context.coupler = lambda device: (device.address == 0, device.address == 0)
    context.can_send = lambda _object: True
    # The test product fits no coupler's place.
    monkeypatch.setattr(proj, "check_device_medium", lambda *_a, **_k: None)
    for node in (inside, outside):
        proj.record_download(node, "full")
    row = next(d for d in core.devices(pid) if d.id == spare)
    app = proj.find_device_by_node_id(spare)
    assert app is not None
    segment = proj.device_segments()[inside]

    def add() -> int | None:
        return proj.add_device(
            row.product_ref_id,
            row.hardware2program_ref_id,
            "Coupler",
            app.app,
            segment_id=segment,
            address=0,
            secure_commissioning=True,
        )

    _refused_both_ways(proj, inside, add)
    assert add() is not None
    assert _loaded_groups(proj, inside, outside) == [False, True]
