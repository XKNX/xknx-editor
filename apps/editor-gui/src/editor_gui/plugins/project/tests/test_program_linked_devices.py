""" "Program Linked Devices" in the menu of the group addresses, with a real mouse: which devices
are queued for a download, and when it is grayed out. Nothing reaches a bus."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._tree_user import (
    RIGHT,
    TreeUser,
    build_project,
    tree_user,
)
from xknxeditor.app.plugins.connection.messages import S as CONNECTION_S
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem
from xknxeditor.download.scope import DownloadScope

_FULL, _PARTIAL = "##all_full", "##all_partial"
_PENDING_FULL, _PENDING_PARTIAL = "##pending_full", "##pending_partial"


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TreeUser]:
    with tree_user(monkeypatch, files, tmp_path, "group addresses") as made:
        for row in ("##gr1", "##gr2", "##gr3", "##gr4", "##gr5"):
            made.arrow(row)
        connection = made.plugin._api.connection
        monkeypatch.setattr(connection, "can_reach_bus", lambda: True)

        def start(_item: QueueItem) -> Future[Any]:
            return Future()

        made.plugin.operations.program_queue = ProgramQueue(
            is_busy=lambda: False, start=start
        )
        yield made


@pytest.fixture
def tooltips(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    shown: list[str] = []
    monkeypatch.setattr(imgui, "set_item_tooltip", shown.append)
    return shown


@pytest.fixture
def hints(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    shown: list[str] = []
    real = imgui.text_disabled

    def text_disabled(text: str) -> None:
        shown.append(text)
        real(text)

    monkeypatch.setattr(imgui, "text_disabled", text_disabled)
    return shown


def _link(user: TreeUser, device: str, *names: str) -> None:
    """Link a group object of ``device`` of its own with each of the group addresses."""
    found = user.project.find_device_by_node_id(user.id(device))
    assert found is not None
    free = [co.db_id for co in found.com_objects if co.db_id is not None]
    used = {link.com_object_id for link in user.project.device_links()}
    ids = {ga.name: ga.id for ga in user.project.group_addresses}
    for name, object_id in zip(names, [i for i in free if i not in used], strict=False):
        assert user.project.link_com_object_to_ga(object_id, ids[name]) is not None


def _queued(user: TreeUser) -> list[tuple[str, DownloadScope | None]]:
    return [(i.name, i.scope) for i in user.plugin.operations.program_queue.active]


def test_a_full_download_takes_every_linked_device_once(user: TreeUser) -> None:
    _link(user, "Beta", "One")
    _link(user, "Alpha", "One", "One")
    _link(user, "Gamma", "Two")
    user.menu("One", S.GA_PROGRAM_LINKED, _FULL)
    full = DownloadScope.FULL
    assert _queued(user) == [("Alpha", full), ("Beta", full)]


def test_several_selected_addresses_queue_each_device_once(user: TreeUser) -> None:
    _link(user, "Beta", "One", "Two")
    _link(user, "Alpha", "Two")
    _link(user, "Delta", "Four")
    user.mark("One", "Two")
    user.menu("Two", S.GA_PROGRAM_LINKED, _FULL)
    assert [name for name, _ in _queued(user)] == ["Alpha", "Beta"]


def test_a_partial_download_loads_what_each_device_needs(user: TreeUser) -> None:
    for name in ("Alpha", "Beta"):
        user.project.record_download(user.id(name), "full")
    _link(user, "Alpha", "One")
    _link(user, "Gamma", "One")
    user.menu("One", S.GA_PROGRAM_LINKED, _PARTIAL)
    assert _queued(user) == [
        ("Alpha", DownloadScope.GROUP_COMMUNICATION),
        ("Gamma", DownloadScope.FULL),
    ]


def test_only_the_pending_ones_can_be_chosen_when_some_are_up_to_date(
    user: TreeUser,
) -> None:
    _link(user, "Alpha", "One")
    _link(user, "Beta", "One")
    user.press("One", button=RIGHT)
    user.press(S.GA_PROGRAM_LINKED)
    # All need a download: there is nothing to choose.
    assert not any(label.endswith(_PENDING_FULL) for label in user.drawn)
    user.hit(imgui.Key.escape)
    user.hit(imgui.Key.escape)
    user.project.record_download(user.id("Alpha"), "full")
    user.menu("One", S.GA_PROGRAM_LINKED, _PENDING_FULL)
    assert _queued(user) == [("Beta", DownloadScope.FULL)]


def test_a_device_without_an_address_is_left_out(
    user: TreeUser, hints: list[str]
) -> None:
    _link(user, "Alpha", "One")
    _link(user, "Golf", "One")  # on no line
    user.press("One", button=RIGHT)
    user.press(S.GA_PROGRAM_LINKED)
    assert S.GA_LINKED_LEFT_OUT(1).format(count=1) in hints
    user.press(_FULL)
    assert [name for name, _ in _queued(user)] == ["Alpha"]


@pytest.mark.parametrize("linked", [None, "Golf"])
def test_it_is_gray_without_a_device_to_program(
    user: TreeUser, tooltips: list[str], linked: str | None
) -> None:
    if linked:
        _link(user, linked, "One")
    user.press("One", button=RIGHT)
    assert not user.enabled[S.GA_PROGRAM_LINKED]
    assert S.GA_NO_LINKED_TO_PROGRAM in tooltips


@pytest.mark.parametrize("why", ["blocked", "disconnected", "busmonitor"])
def test_it_is_gray_with_the_reason_when_nothing_can_be_written(
    user: TreeUser, tooltips: list[str], why: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _link(user, "Alpha", "One")
    connection = user.plugin._api.connection
    expected = S.GA_NOT_CONNECTED
    if why == "blocked":
        connection.block_bus_writes = True
        expected = CONNECTION_S.REFUSED_WRITES_BLOCKED
    else:
        monkeypatch.setattr(connection, "can_reach_bus", lambda: False)
    if why == "busmonitor":
        expected = CONNECTION_S.STATUS_BUSMONITOR_BLOCKED
        monkeypatch.setattr(connection, "no_connection_reason", lambda: expected)
    user.press("One", button=RIGHT)
    assert not user.enabled[S.GA_PROGRAM_LINKED]
    assert expected in tooltips
    user.press(S.GA_PROGRAM_LINKED)
    assert _queued(user) == []


def test_it_is_gray_without_a_reason_while_the_project_is_busy(
    user: TreeUser, tooltips: list[str]
) -> None:
    _link(user, "Alpha", "One")
    panel = user.panel("group addresses")
    panel._linked_downloads = replace(
        panel._linked_downloads, devices=lambda _ga_ids: None
    )
    user.press("One", button=RIGHT)
    assert not user.enabled[S.GA_PROGRAM_LINKED]
    assert S.GA_NO_LINKED_TO_PROGRAM not in tooltips


def _allow_only_full(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch, *names: str
) -> None:
    """The devices ``names`` are programmed from a plugin's configuration, and all are loaded."""
    nodes = {user.id(name) for name in names}
    only_full = SimpleNamespace(download_scopes=(DownloadScope.FULL,))
    monkeypatch.setattr(
        user.project,
        "plugin_capabilities",
        lambda device: only_full if device.node_id in nodes else None,
    )
    for device in user.project.devices:
        if device.individual_address:
            user.project.record_download(device.node_id, "full")


def test_a_partial_download_leaves_out_what_takes_only_a_full_one(
    user: TreeUser, hints: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _allow_only_full(user, monkeypatch, "Alpha")
    _link(user, "Alpha", "One")
    _link(user, "Beta", "One")
    user.press("One", button=RIGHT)
    user.press(S.GA_PROGRAM_LINKED)
    assert M.ONLY_FULL_DOWNLOAD in hints
    user.press(_PARTIAL)
    assert _queued(user) == [("Beta", DownloadScope.GROUP_COMMUNICATION)]


def test_only_a_full_download_is_offered_when_no_device_takes_a_partial_one(
    user: TreeUser, hints: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _allow_only_full(user, monkeypatch, "Alpha")
    _link(user, "Alpha", "One")
    user.press("One", button=RIGHT)
    user.press(S.GA_PROGRAM_LINKED)
    assert M.ONLY_FULL_DOWNLOAD in hints
    user.press(_PARTIAL)
    assert _queued(user) == []
    user.press(_FULL)
    assert _queued(user) == [("Alpha", DownloadScope.FULL)]
