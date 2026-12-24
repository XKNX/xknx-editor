"""The devices of the project that did not answer the scan, as the Recover window lists them: with
a real project, on a bus made up in the test."""

from __future__ import annotations

import threading
from typing import Any

import pytest
from xknx.telegram import IndividualAddress

from editor_gui.plugins.mcp.tools.recover import (
    _scan_result,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.plugins.project.tests.test_device_config_copy_paste import _add
from editor_gui.plugins.recover.strings import S
from editor_gui.plugins.recover.unanswered import ScannedDevice

from ._window import KNOWN, Window, files, window

__all__ = ["files", "window"]


def _device(window: Window, name: str, address: str, *, programmed: bool = True) -> int:
    node_id = _add(window.project, window.catalog, name)
    _move(window, node_id, address)
    window.project.set_device_commissioning(
        node_id, individual_address_loaded=programmed
    )
    return node_id


def _move(window: Window, node_id: int, address: str) -> None:
    device = window.project.find_device_by_node_id(node_id)
    assert device is not None
    if device.individual_address != address:
        assert window.project.set_device_individual_address(
            node_id, device.individual_address, address
        )


def _silent(window: Window) -> list[tuple[str, str]]:
    """The first list, as the window shows it now."""
    window.frame()
    devices = window.service.scan_lists().silent
    for device in devices:
        assert device.name in window.texts
        assert _row("silent", device) in window._places  # pyright: ignore[reportPrivateUsage]
    title = S.SILENT_TITLE % {"count": len(devices)}
    assert (title in window.texts) == (S.SILENT_HINT in window.texts) == bool(devices)
    return [(device.address, device.name) for device in devices]


def _row(key: str, device: ScannedDevice) -> str:
    return f"{device.address}##{key}{device.node_id}"


@pytest.fixture
def project(window: Window) -> Window:
    window.open("A")
    return window


def test_the_silent_devices_of_the_project_are_listed_and_open(project: Window) -> None:
    window = project
    _device(window, "Answers", "1.1.3")
    kitchen = _device(window, "Kitchen", "1.1.5")
    _device(window, "Elsewhere", "1.1.20")
    hall = _device(window, "Hall", "1.1.2")
    window.scan(d3=KNOWN)
    assert _silent(window) == [("1.1.2", "Hall"), ("1.1.5", "Kitchen")]
    assert S.SCAN_PARTIAL not in window.texts
    for node_id, address in ((kitchen, "1.1.5"), (hall, "1.1.2")):
        window.click(f"{address}##silent{node_id}")
        selected = window.project.selected_device
        assert selected is not None and selected.node_id == node_id


def test_there_is_no_list_when_every_device_answers(project: Window) -> None:
    _device(project, "Answers", "1.1.3")
    project.scan(d3=KNOWN)
    assert _silent(project) == []


def test_a_device_never_programmed_is_marked(project: Window) -> None:
    window = project
    node_id = _device(window, "New", "1.1.4", programmed=False)
    window.scan()
    assert _silent(window) == [("1.1.4", "New")]
    assert S.SILENT_NOT_PROGRAMMED in window.texts
    window.project.set_device_commissioning(node_id, individual_address_loaded=True)
    window.frame()
    assert S.SILENT_NOT_PROGRAMMED not in window.texts


def test_a_device_that_could_not_be_read_is_told_on_its_own(project: Window) -> None:
    window = project
    node_id = _device(window, "Mute", "1.1.4")
    # The project has nothing at 1.1.6.
    window.bus.mute = {"1.1.4", "1.1.6"}
    window.scan()
    assert _silent(window) == []
    assert S.UNREADABLE_TITLE % {"count": 2} in window.texts
    assert S.UNREADABLE_HINT in window.texts
    assert "1.1.6" in window.texts and "Mute" in window.texts
    window.click(f"1.1.4##unreadable{node_id}")
    selected = window.project.selected_device
    assert selected is not None and selected.node_id == node_id


def test_without_a_project_only_the_unreadable_are_told(window: Window) -> None:
    window.bus.mute = {"1.1.4"}
    window.scan()
    assert _silent(window) == []
    assert window.service.scan_lists().unreadable == (ScannedDevice("1.1.4"),)
    # Nor does a project opened afterwards get them: it need not be this installation's.
    window.open("A")
    _device(window, "Kitchen", "1.1.5")
    assert _silent(window) == []


def test_stop_says_that_a_part_was_scanned(project: Window) -> None:
    window = project
    _device(window, "Asked", "1.1.2")
    _device(window, "Being asked", "1.1.4")
    _device(window, "Not asked", "1.1.6")
    reached, go_on = threading.Event(), threading.Event()

    def hold(address: str) -> None:
        if address == "1.1.4":
            reached.set()
            assert go_on.wait(20)

    window.bus.before_probe = hold
    window.range("1.1.1", "1.1.9")
    window.click(S.BTN_SCAN)
    window.wait(reached.is_set)
    # Told once the scan has ended.
    assert _silent(window) == []
    assert S.SCAN_PARTIAL not in window.texts
    window.click(S.BTN_STOP)
    go_on.set()
    window.finish()
    assert _silent(window) == [("1.1.2", "Asked")]
    assert S.SCAN_PARTIAL in window.texts
    assert S.SCAN_INTERRUPTED not in window.texts


def test_a_lost_connection_is_told(project: Window) -> None:
    from xknx.core.connection_state import XknxConnectionState

    window = project
    _device(window, "Before", "1.1.2")
    _device(window, "After", "1.1.6")
    xknx = window.connection.xknx
    assert xknx is not None

    def lose(address: str) -> None:
        if address == "1.1.4":
            xknx.connection_manager.connection_state_changed(
                XknxConnectionState.DISCONNECTED
            )

    window.bus.before_probe = lose
    window.scan()
    assert _silent(window) == [("1.1.2", "Before")]
    assert S.SCAN_PARTIAL in window.texts and S.SCAN_INTERRUPTED in window.texts


def test_the_list_follows_the_project(project: Window) -> None:
    window = project
    kitchen = _device(window, "Kitchen", "1.1.5")
    hall = _device(window, "Hall", "1.1.6")
    window.scan(d3=KNOWN)
    window.project.set_device_name(kitchen, "Kitchen", "Pantry")
    assert _silent(window) == [("1.1.5", "Pantry"), ("1.1.6", "Hall")]
    # At another address that was silent, at one that answered and at one never asked.
    _move(window, kitchen, "1.1.7")
    assert _silent(window) == [("1.1.6", "Hall"), ("1.1.7", "Pantry")]
    _move(window, kitchen, "1.1.3")
    assert _silent(window) == [("1.1.6", "Hall")]
    _move(window, kitchen, "1.1.20")
    assert _silent(window) == [("1.1.6", "Hall")]
    window.project.remove_device(hall)
    assert _silent(window) == []


def test_another_project_does_not_get_the_list(project: Window) -> None:
    window = project
    _device(window, "Kitchen", "1.1.5")
    window.scan()
    assert _silent(window) == [("1.1.5", "Kitchen")]
    window.open("B")
    _device(window, "Garage", "1.1.5")
    assert _silent(window) == []
    window.project.close()
    assert _silent(window) == []


def test_the_list_stays_while_a_background_task_holds_the_project(
    project: Window,
) -> None:
    window = project
    _device(window, "Kitchen", "1.1.5")
    window.scan()
    before = _silent(window)
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with window.project.io_lock:
            held.set()
            assert done.wait(20)

    task = threading.Thread(target=hold)
    task.start()
    try:
        assert held.wait(20)
        assert _silent(window) == before == [("1.1.5", "Kitchen")]
    finally:
        done.set()
        task.join(20)


def test_a_scan_that_cannot_start_keeps_the_list(
    project: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = project
    _device(window, "Kitchen", "1.1.5")
    window.scan()

    def not_started(coroutine: Any) -> None:
        coroutine.close()

    monkeypatch.setattr(window.connection, "run_async", not_started)
    window.click(S.BTN_SCAN)
    assert _silent(window) == [("1.1.5", "Kitchen")]
    assert S.SCAN_PARTIAL not in window.texts


def test_mcp_gives_the_same(project: Window) -> None:
    window = project
    kitchen = _device(window, "Kitchen", "1.1.5", programmed=False)
    assert _scan_result(window.service) == {
        "scan_complete": None,
        "scan_interrupted": None,
        "not_answering": [],
        "not_readable": [],
    }
    window.bus.mute = {"1.1.6"}
    window.scan(d3=KNOWN)
    assert _scan_result(window.service) == {
        "scan_complete": True,
        "scan_interrupted": False,
        "not_answering": [
            {
                "address": "1.1.5",
                "node_id": kitchen,
                "name": "Kitchen",
                "programmed": False,
            }
        ],
        "not_readable": [{"address": "1.1.6", "node_id": None, "name": None}],
    }


def test_the_address_the_editor_sends_from_is_left_out(project: Window) -> None:
    """That of a USB interface is one of the project's devices."""
    window = project
    _device(window, "Interface", "1.1.4")
    kitchen = _device(window, "Kitchen", "1.1.5")
    xknx = window.connection.xknx
    assert xknx is not None
    xknx.current_address = IndividualAddress("1.1.4")
    window.scan(d3=KNOWN)
    assert "1.1.4" in window.bus.probed
    assert _silent(window) == [("1.1.5", "Kitchen")]
    result = _scan_result(window.service)
    assert [device["node_id"] for device in result["not_answering"]] == [kitchen]
    assert result["scan_complete"] is True
