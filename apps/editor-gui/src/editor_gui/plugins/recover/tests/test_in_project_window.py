"""Whether the devices found are in the open project and run its application, as the Recover window
and MCP show it: with a real project and catalog, on a bus made up in the test."""

from __future__ import annotations

import dataclasses
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.tools.recover import (
    _state,  # pyright: ignore[reportPrivateUsage]
)
from imgui_bundle import imgui

from editor_gui.plugins.project.tests.device_config_copy_paste_support import _add
from editor_gui.plugins.project.tests.test_device_compare_window import (
    _NEWER_HARDWARE,
    _newer_product,
)
from editor_gui.plugins.recover import ui
from editor_gui.plugins.recover.strings import S
from xknxeditor.app.plugins.recover import service as recover_service
from xknxeditor.app.plugins.recover.tests._scan_bus import DEVICE, MUTE, ScanBus
from xknxeditor.recover import (
    AppId,
    RecoveredDevice,
    probe_and_identify,
    snapshots_json,
)

from ._window import KNOWN, Window, files, window

# pyright: reportPrivateUsage=false

__all__ = ["files", "window"]

_NEWER = dataclasses.replace(KNOWN, application_version=0x22)
_OTHER = AppId("M-0083", 0x1234, 0x10)
_HIDE = f"##{S.HIDE_SAME}"


def _device(window: Window, name: str, address: str) -> int:
    node_id = _add(window.project, window.catalog, name)
    _move(window, node_id, address)
    return node_id


def _move(window: Window, node_id: int, address: str) -> None:
    device = window.project.find_device_by_node_id(node_id)
    assert device is not None
    if device.individual_address != address:
        assert window.project.set_device_individual_address(
            node_id, device.individual_address, address
        )


def _shown(window: Window) -> dict[str, str | None]:
    """The Project column by address, None for a row without it."""
    window.frame()
    matches = window.service.project_matches()
    rows: dict[str, str | None] = {}
    for index, text in enumerate(window.texts):
        if text in window.addresses() and window.texts[index + 1].startswith("0x"):
            # Address, mask, product and, where there is one, the project. The window records a
            # text that can be cut off twice: as such, and as the text drawn.
            rows[text] = window.texts[index + 4] if matches is not None else None
    return rows


def _mcp(window: Window, address: str) -> Any:
    state = _state(window.service, True, False)
    return next(e["in_project"] for e in state["entries"] if e["address"] == address)


@pytest.fixture
def project(window: Window) -> Window:
    window.open("A")
    return window


@contextmanager
def _held(window: Window) -> Iterator[None]:
    """A background task holds the project."""
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with window.project.io_lock:
            held.set()
            assert done.wait(20)

    task = threading.Thread(target=hold)
    task.start()
    try:
        assert held.wait(20)
        yield
    finally:
        done.set()
        task.join(20)


def _change_rows(window: Window, letter: str, statement: str) -> None:
    """Change the devices in the file of a project that is not open."""
    with closing(sqlite3.connect(window.folder / f"{letter}.xknx")) as db:
        db.execute(statement)
        db.commit()


def test_each_row_says_what_the_project_has(project: Window) -> None:
    window = project
    ids = {
        address: _device(window, name, address)
        for name, address in (
            ("Same", "1.1.2"),
            ("Older", "1.1.3"),
            ("Swapped", "1.1.4"),
            ("Secure", "1.1.5"),
        )
    }
    window.scan(d2=KNOWN, d3=_NEWER, d4=_OTHER, d5=None, d6=KNOWN)
    assert _shown(window) == {
        "1.1.2": "Same",
        "1.1.3": "Older: Other version (project 2.1, device 2.2)",
        "1.1.4": "Swapped: Other application",
        "1.1.5": "Secure: No application reported",
        "1.1.6": "Not in the project",
    }
    application = {
        "manufacturer_id": "M-0008",
        "application_number": 0x7072,
        "application_version": 0x21,
        "application_version_text": "2.1",
    }
    for address, name, comparison in (
        ("1.1.2", "Same", "same"),
        ("1.1.3", "Older", "other_version"),
        ("1.1.4", "Swapped", "other_application"),
        ("1.1.5", "Secure", "no_application_reported"),
    ):
        assert _mcp(window, address) == [
            {
                "node_id": ids[address],
                "name": name,
                "comparison": comparison,
                **application,
            }
        ]
    assert _mcp(window, "1.1.6") == []


def test_two_devices_at_one_address_are_both_named(project: Window) -> None:
    window = project
    first = _device(window, "First", "1.1.3")
    second = _device(window, "Second", "1.1.4")
    # The editor refuses a second one, an imported project can have it.
    window.project.close()
    _change_rows(
        window,
        "A",
        f"UPDATE devices SET address = 3 WHERE id = {second}",
    )
    window.open("A")
    window.scan(d3=_NEWER)
    text = _shown(window)["1.1.3"]
    assert text is not None
    assert text.split("; ") == [
        "First: Other version (project 2.1, device 2.2)",
        "Second: Other version (project 2.1, device 2.2)",
    ]
    assert [d["node_id"] for d in _mcp(window, "1.1.3")] == [first, second]


def _address_of_b(window: Window) -> str:
    window.open("B")
    (device,) = window.project.devices
    window.project.close()
    return device.individual_address


@pytest.mark.parametrize(
    ("application", "reported", "expected", "code"),
    [
        ("M-0008_A-7072-21-FFFF", KNOWN, "B device", "same"),
        (
            "M-0008_A-7072-22-FFFF",
            KNOWN,
            "B device: Other version (project 2.2, device 2.1)",
            "other_version",
        ),
        (None, KNOWN, "B device: Nothing to compare", "nothing_to_compare"),
        (None, None, "B device: Nothing to compare", "nothing_to_compare"),
    ],
)
def test_a_device_without_product_data_is_compared(
    window: Window,
    application: str | None,
    reported: AppId | None,
    expected: str,
    code: str,
) -> None:
    address = _address_of_b(window)
    value = "NULL" if application is None else f"'{application}'"
    _change_rows(
        window,
        "B",
        "UPDATE devices SET hardware2program_ref_id = 'M-0099_H-1_HP-0001-01-0000', "
        f"application_program_ref_id = {value}",
    )
    window.open("B")
    assert window.project.devices == []
    (device,) = window.project.unloaded_devices
    assert device.application_ref == application
    window.bus.devices = {address: reported}
    window.range(address, address)
    window.click(S.BTN_SCAN)
    window.finish()
    assert _shown(window) == {address: expected}
    (match,) = _mcp(window, address)
    assert match["comparison"] == code
    assert (match["application_version"] is None) == (application is None)


def test_a_product_without_an_application_leaves_nothing_to_compare(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    address = _address_of_b(window)
    program = "M-0099_H-1_HP-0000-00-0000"
    _change_rows(
        window,
        "B",
        f"UPDATE devices SET hardware2program_ref_id = '{program}', "
        "application_program_ref_id = NULL",
    )
    monkeypatch.setattr(
        window.catalog, "is_program_without_application", lambda ref: ref == program
    )
    window.open("B")
    assert [device.app for device in window.project.devices] == [None]
    window.bus.devices = {address: None}
    window.range(address, address)
    window.click(S.BTN_SCAN)
    window.finish()
    assert _shown(window) == {address: "B device: Nothing to compare"}


def test_without_a_project_the_table_is_as_before(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    tables: list[tuple[str, int]] = []
    real = ui.begin_data_table

    def begin(str_id: str, columns: int, *args: Any, **kwargs: Any) -> bool:
        tables.append((str_id, columns))
        return real(str_id, columns, *args, **kwargs)

    monkeypatch.setattr(ui, "begin_data_table", begin)
    window.scan(d3=KNOWN)
    assert _shown(window) == {"1.1.3": None}
    assert not window.shows(_HIDE)
    assert _mcp(window, "1.1.3") is None
    without = tables[-1]
    window.open("A")
    assert _shown(window) == {"1.1.3": "Not in the project"}
    assert window.shows(_HIDE)
    # Another id: the saved settings of the columns go by it and their position.
    assert without[1] == 6 and tables[-1][1] == 7 and without[0] != tables[-1][0]
    # Hidden rows are there again once the project is closed.
    _device(window, "Kitchen", "1.1.3")
    window.click(_HIDE)
    assert _shown(window) == {}
    window.project.close()
    assert _shown(window) == {"1.1.3": None}
    assert not window.shows(_HIDE)


def test_the_column_follows_the_project(project: Window, tmp_path: Path) -> None:
    window = project
    kitchen = _device(window, "Kitchen", "1.1.3")
    window.scan(d3=KNOWN, d4=_NEWER)
    probed = list(window.bus.probed)
    assert _shown(window) == {"1.1.3": "Kitchen", "1.1.4": "Not in the project"}
    window.project.set_device_name(kitchen, "Kitchen", "Pantry")
    assert _shown(window)["1.1.3"] == "Pantry"
    _move(window, kitchen, "1.1.4")
    assert _shown(window) == {
        "1.1.3": "Not in the project",
        "1.1.4": "Pantry: Other version (project 2.1, device 2.2)",
    }
    # The application changed to the version the device has.
    window.catalog.import_knxprod(_newer_product(tmp_path / "newer.knxprod"))
    device = window.project.find_device_by_node_id(kitchen)
    assert device is not None
    (newer,) = window.catalog.hardware_programs(f"M-0008_{_NEWER_HARDWARE}")
    assert window.project.change_application(device, newer)
    window.finish()
    assert _shown(window)["1.1.4"] == "Pantry"
    window.project.remove_device(kitchen)
    assert set(_shown(window).values()) == {"Not in the project"}
    assert window.bus.probed == probed


def test_another_project_is_compared_anew(project: Window) -> None:
    window = project
    _device(window, "Kitchen", "1.1.3")
    window.scan(d3=KNOWN)
    assert _shown(window) == {"1.1.3": "Kitchen"}
    window.open("B")
    (garage,) = window.project.devices
    _move(window, garage.node_id, "1.1.7")
    assert _shown(window) == {"1.1.3": "Not in the project"}
    _move(window, garage.node_id, "1.1.3")
    assert _shown(window) == {"1.1.3": "B device"}


def test_the_last_result_stays_while_a_background_task_holds_the_project(
    project: Window,
) -> None:
    window = project
    _device(window, "Kitchen", "1.1.3")
    window.scan(d3=KNOWN, d4=KNOWN)
    before = _shown(window)
    assert before == {"1.1.3": "Kitchen", "1.1.4": "Not in the project"}
    with _held(window):
        assert _shown(window) == before
        # A device found meanwhile is compared, too.
        window.service.entries = [
            dataclasses.replace(entry, app_id=_NEWER)
            for entry in window.service.entries
        ]
        assert _shown(window)["1.1.3"] == (
            "Kitchen: Other version (project 2.1, device 2.2)"
        )


def test_nothing_is_said_of_a_project_that_cannot_be_read_yet(project: Window) -> None:
    window = project
    _device(window, "Kitchen", "1.1.3")
    window.scan(d3=KNOWN)
    # Not drawn since the project was opened, and held by a task by then.
    with _held(window):
        assert _shown(window)["1.1.3"] == "Kitchen"
    window.service._project_devices = None
    with _held(window):
        assert _shown(window) == {"1.1.3": ""}
        assert _mcp(window, "1.1.3") is None
    assert _shown(window) == {"1.1.3": "Kitchen"}
    window.open("B")
    with _held(window):
        assert _shown(window) == {"1.1.3": ""}
        assert window.shows(_HIDE)


def test_devices_added_are_in_the_project(project: Window) -> None:
    window = project
    window.read(d3=KNOWN)
    assert _shown(window) == {"1.1.3": "Not in the project"}
    window.click(S.BTN_ADD_MERGE)
    window.finish()
    (device,) = window.project.devices
    assert _shown(window) == {"1.1.3": device.display_name}
    assert _mcp(window, "1.1.3")[0]["node_id"] == device.node_id
    window.answer(S.BTN_ADD_NEW, window.folder / "new.xknx")
    window.finish()
    assert window.project.path == window.folder / "new.xknx"
    (added,) = window.project.devices
    assert _shown(window) == {"1.1.3": added.display_name}
    assert _mcp(window, "1.1.3")[0]["comparison"] == "same"


def test_the_devices_of_a_snapshot_are_compared(project: Window) -> None:
    window = project
    _device(window, "Kitchen", "1.1.3")
    window.read(d3=KNOWN)
    recovered = window.entry("1.1.3").recovered
    assert isinstance(recovered, RecoveredDevice)
    window.service.reset()
    snapshot = window.folder / "site.json"
    snapshot.write_text(
        snapshots_json([recovered, dataclasses.replace(recovered, address="1.1.8")]),
        encoding="utf-8",
    )
    window.service.start_import_snapshot(
        snapshot.read_text(encoding="utf-8"), snapshot.name
    )
    window.finish()
    assert _shown(window) == {"1.1.3": "Kitchen", "1.1.8": "Not in the project"}


def test_the_rows_with_the_same_application_can_be_hidden(project: Window) -> None:
    window = project
    _device(window, "One", "1.1.2")
    _device(window, "Two", "1.1.3")
    _device(window, "Older", "1.1.4")
    _device(window, "Secure", "1.1.5")
    window.scan(d2=KNOWN, d3=KNOWN, d4=_NEWER, d5=None, d6=KNOWN)
    window.entry("1.1.3").selected = False
    selected = {e.address: e.selected for e in window.service.entries}
    assert (selected["1.1.2"], selected["1.1.6"]) == (True, True)
    window.click(_HIDE)
    assert list(_shown(window)) == ["1.1.4", "1.1.5", "1.1.6"]
    assert "2 devices hidden, 1 of them selected" in window.texts
    assert {e.address: e.selected for e in window.service.entries} == selected
    # The checkbox in the header changes the rows shown only.
    for every in (True, False):
        window.click("##recover_all")
        assert window.entry("1.1.4").selected == window.entry("1.1.6").selected == every
        assert window.entry("1.1.2").selected and not window.entry("1.1.3").selected
    window.click(_HIDE)
    assert len(_shown(window)) == 5
    assert not any("hidden" in text for text in window.texts)


def test_a_row_of_two_devices_is_hidden_only_when_both_are_the_same(
    project: Window,
) -> None:
    window = project
    _device(window, "First", "1.1.3")
    second = _device(window, "Second", "1.1.4")
    window.project.close()
    _change_rows(window, "A", f"UPDATE devices SET address = 3 WHERE id = {second}")
    window.open("A")
    window.scan(d3=KNOWN)
    window.click(_HIDE)
    assert _shown(window) == {}
    assert "1 device hidden, 1 of them selected" in window.texts
    window.project.close()
    _change_rows(
        window,
        "A",
        "UPDATE devices SET hardware2program_ref_id = 'M-0099_H-1_HP-0001-01-0000', "
        f"application_program_ref_id = 'M-0008_A-7072-22-FFFF' WHERE id = {second}",
    )
    window.open("A")
    assert _shown(window) == {
        "1.1.3": "First; Second: Other version (project 2.2, device 2.1)"
    }


def test_the_comparison_is_not_worked_out_in_every_frame(
    project: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = project
    kitchen = _device(window, "Kitchen", "1.1.3")
    window.scan(d3=KNOWN, d4=KNOWN)
    window.frame()
    calls: list[str] = []

    def counted(name: str) -> None:
        real: Callable[..., Any] = getattr(recover_service, name)

        def call(*args: Any) -> Any:
            calls.append(name)
            return real(*args)

        monkeypatch.setattr(recover_service, name, call)

    counted("devices_by_address")
    counted("project_matches")
    window.frame(10)
    assert calls == []
    window.project.set_device_name(kitchen, "Kitchen", "Pantry")
    window.frame(10)
    assert calls == ["devices_by_address", "project_matches"]


def test_a_text_cut_off_is_whole_in_the_tooltip(
    project: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = project
    name = "A device with a long name " * 12
    _device(window, name, "1.1.3")
    window.scan(d3=_NEWER)
    full = f"{name}: Other version (project 2.1, device 2.2)"
    at: list[imgui.ImVec2] = []
    real = ui.text_clipped_tooltip

    def cell(text: str, **kwargs: Any) -> None:
        if text == full:
            start = imgui.get_cursor_screen_pos()
            at[:] = [imgui.ImVec2(start.x + 5, start.y + 5)]
        real(text, **kwargs)

    monkeypatch.setattr(ui, "text_clipped_tooltip", cell)
    tooltips: list[str] = []
    monkeypatch.setattr(imgui, "set_tooltip", tooltips.append)
    window.frame(2)
    imgui.get_io().add_mouse_pos_event(at[0].x, at[0].y)
    window.frame(3)
    assert full in tooltips


def test_a_scan_sends_the_same_with_and_without_a_project(
    project: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = project
    # The window's own bus takes the place of the real exchange with a device.
    monkeypatch.setattr(recover_service, "probe_and_identify", probe_and_identify)
    _device(window, "Same", "1.1.1")
    _device(window, "Silent", "1.1.2")
    _device(window, "Mute", "1.1.3")
    devices = {"1.1.1": DEVICE, "1.1.3": MUTE, "1.1.5": DEVICE}

    def telegrams() -> tuple[list[tuple[float, str, str]], ScanBus]:
        bus = ScanBus(monkeypatch, devices, window.project)
        # The window shows the comparison while the scan runs, too.
        bus.on_connect = lambda _address: bool(bus.service.project_matches())
        try:
            bus.scan("1.1.1", "1.1.6")
        finally:
            bus.close()
        return bus.sent, bus

    with_project, bus = telegrams()
    matches = bus.service.project_matches()
    assert matches is not None
    assert {a: len(found) for a, found in matches.items()} == {"1.1.1": 1, "1.1.5": 0}
    window.project.close()
    without, bus = telegrams()
    assert bus.service.project_matches() is None
    assert with_project and with_project == without
