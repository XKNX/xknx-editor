"""From an entry in Operations to its device, with a real project."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.monitor.strings import S as MONITOR
from editor_gui.plugins.project.tests._tree_user import (
    TreeUser,
    build_project,
    tree_user,
)
from editor_gui.plugins.project.tests.device_config_copy_paste_support import _add
from editor_gui.plugins.project.ui.operation_device import show_device_action
from editor_gui.widgets.menu_action import MenuAction
from xknxeditor.app.plugins.connection.service import EndedBusOperation
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import QueueItem
from xknxeditor.download.scope import DownloadScope

# pyright: reportPrivateUsage=false


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TreeUser]:
    with tree_user(monkeypatch, files, tmp_path, "topology") as made:
        queue = made.plugin.operations.program_queue
        # Nothing reaches a bus: an operation runs until the test ends it.
        monkeypatch.setattr(queue, "_is_busy", lambda: False)
        monkeypatch.setattr(queue, "_start", lambda _item: Future())
        yield made


def _address(user: TreeUser, name: str) -> str:
    device = user.project.find_device_by_node_id(user.id(name))
    assert device is not None and device.individual_address
    return device.individual_address


def _enqueue(user: TreeUser, name: str, address: str | None = None) -> QueueItem:
    address = _address(user, name) if address is None else address
    item = QueueItem(user.id(name), address, name, DownloadScope.FULL)
    user.plugin.operations.program_queue.enqueue(item)
    return item


def _ended(user: TreeUser, name: str, address: str | None = None) -> QueueItem:
    """One in the history: a device can't be changed while it is programmed."""
    item = _enqueue(user, name, address)
    assert item.future is not None
    item.future.set_result(None)
    assert user.plugin.operations.program_queue.history[0] is item
    return item


def _action(user: TreeUser, item: QueueItem | None) -> MenuAction:
    return show_device_action(user.plugin._api, user.plugin.operations, item)


def _label(action: MenuAction) -> str:
    return action.label.split("##")[0]


def test_it_selects_the_device_as_a_click_in_the_tree_does(user: TreeUser) -> None:
    running, waiting = _enqueue(user, "Alpha"), _enqueue(user, "Beta")
    user.plugin.operations.program_queue.cancel_item(waiting)
    for item, name in ((running, "Alpha"), (waiting, "Beta")):
        action = _action(user, item)
        assert action.enabled and _label(action) == f"Show Device {item.address}"
        action.run()
        user.frames(3)
        assert user.marked() == {name}
        device = user.project.selected_device
        assert device is not None and device.node_id == user.id(name)
        assert user.project.take_focus_editor()
    assert user.told == []


def test_the_address_may_be_that_of_another_device_since(user: TreeUser) -> None:
    item = _ended(user, "Alpha")
    alpha, beta, free = user.id("Alpha"), user.id("Beta"), "1.1.200"
    user.project.set_device_individual_address(alpha, item.address, free)
    old = _address(user, "Beta")
    user.project.set_device_individual_address(beta, old, item.address)
    assert _address(user, "Beta") == item.address
    action = _action(user, item)
    assert _label(action) == f"Show Device {free}"
    action.run()
    device = user.project.selected_device
    assert device is not None and device.node_id == alpha


def test_a_deleted_device_is_not_shown(user: TreeUser) -> None:
    item = _ended(user, "Alpha")
    before = _action(user, item)
    user.project.remove_device(item.node_id)
    after = _action(user, item)
    assert not after.enabled and after.why_not == M.OPERATION_DEVICE_DELETED
    # The menu was open when it was deleted.
    before.run()
    assert user.told == [M.OPERATION_DEVICE_DELETED]
    assert user.project.selected_device is None
    user.project.undo()
    assert _action(user, item).enabled


def test_a_new_device_with_the_id_of_the_deleted_one_is_not_shown(
    user: TreeUser, tmp_path: Path
) -> None:
    item = _ended(user, "Golf", "")
    node = item.node_id
    user.project.remove_device(node)
    # The project gives the free id to the next device.
    assert _add(user.project, user.plugin._api.catalog, "New") == node
    assert _action(user, item).why_not == M.OPERATION_DEVICE_DELETED
    new = _ended(user, "New")
    assert _action(user, new).enabled
    # Also after Save As, which goes on with the same project.
    user.project.save_as(tmp_path / "copy.xknx")
    assert _action(user, item).why_not == M.OPERATION_DEVICE_DELETED
    assert _action(user, new).enabled
    # The new one undone and the old one back.
    user.project.undo()
    user.project.undo()
    assert user.id("Golf") == node
    assert _action(user, item).enabled


def test_an_operation_of_a_project_opened_before(
    user: TreeUser, tmp_path: Path
) -> None:
    item = _ended(user, "Alpha")
    user.project.save_as(tmp_path / "copy.xknx")
    # The same project, with the same ids.
    assert _action(user, item).enabled
    user.project.open(tmp_path / "p.xknx")
    assert user.project.find_device_by_node_id(item.node_id) is not None
    action = _action(user, item)
    assert not action.enabled
    assert action.why_not == M.OPERATION_OF_EARLIER_PROJECT
    user.project.close()
    assert _action(user, item).why_not == M.OPERATION_OF_EARLIER_PROJECT


def test_no_operation_on_a_device(user: TreeUser) -> None:
    queue = user.plugin.operations.program_queue
    ended: Any = SimpleNamespace(
        kind="recover",
        address="1.0.1..1.0.20",
        outcome="finished",
        message=None,
        started_at=None,
        ended_at=None,
    )
    assert set(vars(ended)) <= set(EndedBusOperation.__annotations__)
    queue.record_bus_operation(ended)
    # Switching the programming LED off of a device whose project was closed.
    led = QueueItem(0, "1.1.1", "Alpha", None)
    queue.enqueue(led)
    for item in (queue.history[0], led, None):
        action = _action(user, item)
        assert not action.enabled
        assert action.why_not == M.OPERATION_NOT_ON_A_DEVICE
    assert _label(_action(user, None)) == "Show Device"


def test_a_device_without_product_data_says_so(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = _ended(user, "Alpha")
    user.project.remove_device(item.node_id)
    missing = SimpleNamespace(
        node_id=item.node_id, individual_address="", name="Old", display_name="Old"
    )
    monkeypatch.setattr(
        type(user.project), "unloaded_devices", property(lambda _self: [missing])
    )
    action = _action(user, item)
    assert action.enabled and _label(action) == "Show Device Old"
    action.run()
    (told,) = user.told
    assert told.endswith(M.DEVICE_PRODUCT_DATA_MISSING)


def test_nothing_is_said_to_be_missing_while_the_project_is_busy(
    user: TreeUser,
) -> None:
    item = _ended(user, "Alpha")
    actions: list[MenuAction] = []
    render = user.panel("topology").render

    def draw() -> None:
        render()
        actions.append(_action(user, item))
        actions[-1].run()

    user.panel("topology").render = draw
    user.frames_while_busy(1)
    assert actions[0].enabled and _label(actions[0]) == f"Show Device {item.address}"
    assert user.told[0] == MONITOR.SHOW_BUSY
