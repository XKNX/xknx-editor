"""What the user chooses in the Recover window is what is scanned, read, added and saved, and what
was found stays until the next scan."""

from __future__ import annotations

import dataclasses
import threading
from typing import Any

import pytest

from editor_gui.plugins.recover.strings import S
from editor_gui.strings import S as APP_S
from xknxeditor.app.plugins.recover import service as recover_service
from xknxeditor.app.plugins.recover.messages import S as M
from xknxeditor.app.plugins.recover.service import Verification
from xknxeditor.download.preflight import PreflightReport, SegmentDiff
from xknxeditor.recover import (
    AppId,
    DifferingByte,
    LinkWarning,
    RecoveredDevice,
    RecoveredParameters,
    devices_from_snapshot,
)

from ._window import KNOWN, Window, device_names, files, variants, window

__all__ = ["files", "window"]

_NAME = "Button interface, 2-gang Komfort"
_NEWER = dataclasses.replace(KNOWN, application_version=0x22)
_UNKNOWN = AppId("M-0008", 0x1234, 0x10)


class _Gate:
    """Holds the bus at ``address`` until it is opened."""

    def __init__(self, address: str) -> None:
        self._address = address
        self.reached = threading.Event()
        self._open = threading.Event()

    def __call__(self, address: str) -> None:
        if address == self._address:
            self.reached.set()
            assert self._open.wait(60)

    def open(self) -> None:
        self._open.set()


def _raise(address: str, error: Exception) -> Any:
    def at(current: str) -> None:
        if current == address:
            raise error

    return at


# --- scan -------------------------------------------------------------------------------


def test_the_chosen_range_is_scanned(window: Window) -> None:
    window.bus.devices = {"1.1.3": KNOWN, "1.1.5": KNOWN, "1.1.6": KNOWN}
    window.range("1.1.2", "1.1.5")
    window.click(S.BTN_SCAN)
    window.finish()
    assert window.bus.probed == ["1.1.2", "1.1.3", "1.1.4", "1.1.5"]
    assert window.addresses() == ["1.1.3", "1.1.5"]
    # Only read when asked for, and the bus is free again.
    assert window.bus.read == []
    assert window.connection.begin_operation("test", "1.1.1")


def test_stop_keeps_what_the_scan_found(window: Window) -> None:
    gate = window.bus.before_probe = _Gate("1.1.4")
    window.bus.devices = {"1.1.2": KNOWN, "1.1.4": KNOWN, "1.1.5": KNOWN}
    window.range("1.1.1", "1.1.9")
    window.click(S.BTN_SCAN)
    window.wait(gate.reached.is_set)
    window.frame()
    # Shown while the scan goes on.
    assert "1.1.2" in window.texts
    window.click(S.BTN_STOP)
    gate.open()
    window.finish()
    assert window.bus.probed[-1] == "1.1.4"
    assert window.addresses() == ["1.1.2", "1.1.4"]
    (ended,) = window.connection.take_ended_operations()
    assert ended.outcome == "canceled"
    # They can be read.
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    assert window.recovered() == ["1.1.2", "1.1.4"]


def test_a_scan_that_breaks_off_keeps_what_it_found(window: Window) -> None:
    window.bus.before_probe = _raise("1.1.4", RuntimeError("tunnel closed"))
    window.scan(d2=KNOWN, d5=KNOWN)
    assert window.addresses() == ["1.1.2"]
    assert "tunnel closed" in window.texts
    (ended,) = window.connection.take_ended_operations()
    assert (ended.outcome, ended.message) == ("failed", "tunnel closed")


@pytest.mark.parametrize(
    ("start", "end"), [("1.1.9", "1.1.1"), ("1.1.1", "1.1.x")], ids=["order", "typo"]
)
def test_a_range_that_cannot_be_scanned_keeps_the_results(
    window: Window, start: str, end: str
) -> None:
    window.read(d3=KNOWN)
    window.connection.take_ended_operations()
    window.range(start, end)
    window.click(S.BTN_SCAN)
    window.finish()
    assert window.recovered() == ["1.1.3"]
    assert window.service.error and window.service.error in window.texts
    # Nothing was started.
    assert window.connection.take_ended_operations() == []
    assert window.connection.busy_operation is None


def test_a_scan_that_cannot_start_keeps_the_results(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.read(d3=KNOWN)

    def not_started(coroutine: Any) -> None:
        coroutine.close()

    monkeypatch.setattr(window.connection, "run_async", not_started)
    window.click(S.BTN_SCAN)
    assert window.recovered() == ["1.1.3"]
    assert window.service.phase == "recovered"
    assert window.connection.busy_operation is None


def test_a_new_scan_replaces_the_results_and_their_messages(window: Window) -> None:
    window.open("A")
    window.read(d3=KNOWN)
    window.click(S.BTN_ADD_MERGE)
    assert window.service.apply_status in window.texts
    window.scan(d4=KNOWN)
    assert window.addresses() == ["1.1.4"] and window.recovered() == []
    assert not window.service.apply_status
    assert window.in_project() == ["1.1.3"]


def test_closing_or_changing_the_project_keeps_the_results(window: Window) -> None:
    window.open("A")
    window.read(d3=KNOWN, d4=KNOWN)
    window.click("##sel1")
    window.project.close()
    window.frame()
    assert S.STATUS_NO_PROJECT in window.texts
    window.click(S.BTN_ADD_MERGE)  # Off: there is no project.
    assert not window.entry("1.1.3").applied
    window.open("B")
    window.frame()
    assert window.recovered() == ["1.1.3", "1.1.4"]
    window.click(S.BTN_ADD_MERGE)
    assert "1.1.3" in window.in_project() and "1.1.4" not in window.in_project()


# --- read back --------------------------------------------------------------------------


def test_only_the_selected_devices_are_read(window: Window) -> None:
    window.scan(d3=KNOWN, d4=KNOWN, d5=KNOWN)
    window.click("##sel1")
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    assert [address for address, _app in window.bus.read] == ["1.1.3", "1.1.5"]


def test_stop_keeps_the_devices_read(window: Window) -> None:
    window.scan(d3=KNOWN, d4=KNOWN, d5=KNOWN)
    gate = window.bus.before_read = _Gate("1.1.4")
    window.click(S.BTN_RECOVER_SELECTED)
    window.wait(gate.reached.is_set)
    window.frame()
    progress = {"address": "1.1.4", "done": 2, "total": 3, "stage": "…"}
    assert S.STATUS_RECOVER_PROGRESS % progress in window.texts
    # Nothing can be chosen or added while it reads.
    window.click("##sel0")
    window.click(S.BTN_ADD_NEW)
    assert window.entry("1.1.3").selected and window.asked == []
    window.click(S.BTN_STOP)
    gate.open()
    window.finish()
    assert window.recovered() == ["1.1.3", "1.1.4"]
    assert window.state("1.1.5") == M.STATE_FOUND


def test_devices_that_cannot_be_read_say_why(window: Window) -> None:
    window.bus.before_read = _raise("1.1.4", TimeoutError("no answer"))
    window.read(d3=KNOWN, d4=KNOWN, d5=_UNKNOWN, d6=None)
    assert window.recovered() == ["1.1.3"]
    assert window.state("1.1.4") == M.STATE_ERROR
    assert window.state("1.1.5") == M.STATE_NO_APP
    assert window.state("1.1.6") == M.STATE_UNPROGRAMMED
    for text in (M.STATE_ERROR, "no answer", M.STATE_NO_APP, M.STATE_UNPROGRAMMED):
        assert any(text in shown for shown in window.texts), text
    # A device without a product can neither be selected by itself nor with all others.
    window.click("##sel2")
    window.click("##recover_all")
    window.click("##recover_all")
    assert [e.selected for e in window.service.entries] == [True, True, False, False]
    # Read again, the reason is gone.
    window.bus.before_read = lambda _address: None
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    assert window.recovered() == ["1.1.3", "1.1.4"]
    assert not any("no answer" in shown for shown in window.texts)


def test_a_device_read_in_part_is_shown_and_searched_again(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.bus.parameters = RecoveredParameters({}, [], differing_bytes=3, limited=True)
    window.read(d3=KNOWN)
    assert M.STATE_INCOMPLETE in window.texts
    differs = M.DETAIL_INCOMPLETE % {"what": M.BYTES(3) % {"count": 3}}
    assert any(
        differs in shown and M.DETAIL_MORE_EFFORT in shown for shown in window.texts
    )
    searching, go_on = threading.Event(), threading.Event()

    def search(device: RecoveredDevice, *_args: Any, **_kwargs: Any) -> RecoveredDevice:
        searching.set()
        assert go_on.wait(60)
        return dataclasses.replace(device, parameters=RecoveredParameters({}, []))

    monkeypatch.setattr(recover_service, "search_again", search)
    # Needs no bus.
    window.disconnect()
    window.click(S.BTN_SEARCH_AGAIN)
    window.wait(searching.is_set)
    window.frame()
    progress = {"address": "1.1.3", "done": 1, "total": 1}
    assert S.STATUS_SEARCH_PROGRESS % progress in window.texts
    go_on.set()
    window.finish()
    assert M.STATE_RECOVERED in window.texts
    assert M.STATE_INCOMPLETE not in window.texts


def test_a_device_that_holds_a_loaded_key_stays_and_the_row_says_why(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.open("A")
    window.bus.parameters = RecoveredParameters({}, [], differing_bytes=3, limited=True)
    window.read(d3=KNOWN)
    window.click(S.BTN_ADD_MERGE)
    (device,) = window.project.devices
    window.project.set_project_password("test")
    assert window.project.set_secure_commissioning(device, True)
    stored = window.project.device_keys(device)
    assert stored is not None and stored.tool_key is not None
    window.project.set_tool_key_loaded(device, stored.tool_key)

    def search(device: RecoveredDevice, *_args: Any, **_kwargs: Any) -> RecoveredDevice:
        return dataclasses.replace(device, parameters=RecoveredParameters({}, []))

    monkeypatch.setattr(recover_service, "search_again", search)
    cursor = window.project.cursor
    window.click(S.BTN_SEARCH_AGAIN)
    window.finish()
    assert window.project.cursor == cursor
    assert window.project.loaded_key_ids() == {device.node_id}
    # The new result is shown, with the reason next to it.
    assert M.STATE_RECOVERED in window.texts
    assert any(M.NOT_REPLACED_LOADED_KEY in shown for shown in window.texts)
    window.click(S.BTN_ADD_MERGE)
    assert window.project.cursor == cursor
    assert any(M.NOT_REPLACED_LOADED_KEY in shown for shown in window.texts)


def test_reading_again_keeps_the_earlier_result_when_the_device_does_not_answer(
    window: Window,
) -> None:
    window.read(d3=KNOWN, d4=KNOWN)
    earlier = window.entry("1.1.3").recovered
    checked = Verification.of(PreflightReport((), ()))
    window.entry("1.1.3").verification = window.entry("1.1.4").verification = checked
    window.bus.before_read = _raise("1.1.3", TimeoutError("no answer"))
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    assert window.entry("1.1.3").recovered is earlier
    assert window.state("1.1.3") == M.STATE_RECOVERED
    why = M.KEPT_FAILED % {"error": "no answer"}
    assert any(why in shown for shown in window.texts)
    assert window.entry("1.1.4").kept_reason is None
    # What Verify found belongs to the result it checked.
    assert window.entry("1.1.3").verification is checked
    assert window.entry("1.1.4").verification is None
    # It is a result like before, and adding it does not hide the reason.
    window.open("A")
    window.click(S.BTN_ADD_MERGE)
    assert "1.1.3" in window.in_project()
    assert window.service.apply_error == ""
    assert any(why in shown for shown in window.texts)
    # Read again with an answer, the new result counts.
    window.bus.before_read = lambda _address: None
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    assert window.entry("1.1.3").recovered is not earlier
    assert not any("no answer" in shown for shown in window.texts)


def test_an_incomplete_result_does_not_replace_a_complete_one(window: Window) -> None:
    complete = window.bus.parameters
    in_part = RecoveredParameters({}, [], differing_bytes=3)
    window.bus.parameters = in_part
    window.read(d3=KNOWN)
    # One that is not complete either is replaced.
    window.bus.parameters = dataclasses.replace(in_part, differing_bytes=2)
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    found = window.entry("1.1.3").recovered
    assert found is not None and found.parameters.differing_bytes == 2
    window.bus.parameters = complete
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    earlier = window.entry("1.1.3").recovered
    assert earlier is not None and earlier.parameters.complete
    assert not any(M.KEPT_COMPLETE in shown for shown in window.texts)
    window.bus.parameters = in_part
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    assert window.entry("1.1.3").recovered is earlier
    assert window.state("1.1.3") == M.STATE_RECOVERED
    assert any(M.KEPT_COMPLETE in shown for shown in window.texts)


def test_the_row_of_an_incomplete_device_names_the_differing_bytes(
    window: Window,
) -> None:
    found = DifferingByte(
        offset=96,
        device=0,
        planned=255,
        segment_id="M-0008_A-7072-21-0000_AS-5000",
        address=0x5060,
        parameters=("ETS-Download",),
        setting=False,
    )
    window.bus.parameters = RecoveredParameters(
        {}, [], differing_bytes=1, differences=(found,)
    )
    window.read(d3=KNOWN)
    window.frame()
    assert any(
        "offset 96 in memory area AS-5000 (address 0x5060): device 0x00, planned 0xFF"
        in shown
        for shown in window.texts
    )


_UNREAD = ("association table", "memory segment M-0008_A-7072-21-0000_AS-4400")
_UNREAD_TEXT = M.DETAIL_UNREAD % {
    "what": f"{M.UNREAD_LINKS}, {M.UNREAD_MEMORY % {'name': 'AS-4400'}}"
}


def _row(window: Window, address: str) -> tuple[str, str]:
    """The state and the details the window shows for a device."""
    window.frame()
    entry = window.entry(address)
    state, detail = (
        window.service.entry_state(entry),
        window.service.entry_detail(entry),
    )
    assert {state, detail} <= set(window.texts)
    return state, detail


def test_the_row_names_what_could_not_be_read(window: Window) -> None:
    window.bus.unread["1.1.4"] = _UNREAD
    window.read(d3=KNOWN, d4=KNOWN)
    state, detail = _row(window, "1.1.3")
    assert state == M.STATE_RECOVERED and "Could not be read" not in detail
    state, detail = _row(window, "1.1.4")
    assert state == M.STATE_UNREAD and detail.startswith(f"{_UNREAD_TEXT} | ")
    # Nothing more can be found in what was read.
    assert not window.service.can_search_again()


def test_a_device_not_read_whole_does_not_replace_one_that_is(window: Window) -> None:
    window.read(d3=KNOWN)
    whole = window.entry("1.1.3").recovered
    window.bus.unread["1.1.3"] = _UNREAD
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    assert window.entry("1.1.3").recovered is whole
    state, detail = _row(window, "1.1.3")
    assert state == M.STATE_RECOVERED and M.KEPT_COMPLETE in detail


def test_a_device_read_whole_replaces_one_that_is_not(window: Window) -> None:
    window.bus.unread["1.1.3"] = _UNREAD
    window.read(d3=KNOWN)
    del window.bus.unread["1.1.3"]
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    state, detail = _row(window, "1.1.3")
    assert state == M.STATE_RECOVERED and _UNREAD_TEXT not in detail


@pytest.mark.parametrize("read_now", [_UNREAD[:1], ()])
def test_complete_parameters_of_a_device_with_a_protected_part_are_kept(
    window: Window, read_now: tuple[str, ...]
) -> None:
    window.bus.unread["1.1.3"] = _UNREAD[:1]
    window.read(d3=KNOWN)
    earlier = window.entry("1.1.3").recovered
    assert earlier is not None and earlier.parameters.complete
    # The search is canceled or finds less.
    window.bus.parameters = RecoveredParameters({}, [], differing_bytes=3, limited=True)
    window.bus.unread["1.1.3"] = read_now
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    assert window.entry("1.1.3").recovered is earlier
    state, detail = _row(window, "1.1.3")
    assert state == M.STATE_UNREAD and M.KEPT_COMPLETE in detail


@pytest.mark.parametrize(
    ("before", "now", "kept"),
    [
        (_UNREAD[:1], _UNREAD, True),
        (_UNREAD, _UNREAD, False),
        (_UNREAD, _UNREAD[:1], False),
        (_UNREAD[:1], _UNREAD[1:], False),
    ],
)
def test_a_result_that_lacks_further_parts_does_not_replace_the_earlier_one(
    window: Window, before: tuple[str, ...], now: tuple[str, ...], kept: bool
) -> None:
    window.bus.unread["1.1.3"] = before
    window.read(d3=KNOWN)
    earlier = window.entry("1.1.3").recovered
    window.bus.unread["1.1.3"] = now
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    assert (window.entry("1.1.3").recovered is earlier) is kept
    assert (M.KEPT_COMPLETE in _row(window, "1.1.3")[1]) is kept


@pytest.mark.parametrize("way", ["open project", "new project", "by itself"])
def test_adding_a_device_not_read_whole_says_so(window: Window, way: str) -> None:
    window.bus.unread["1.1.4"] = window.bus.unread["1.1.5"] = _UNREAD
    if way != "new project":
        window.open("A")
    if way == "by itself":
        window.click(S.AUTO_APPLY)
    window.scan(d3=KNOWN, d4=KNOWN, d5=KNOWN)
    window.click("##sel2")
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    warning = M.ADDED_UNREAD(1) % {"count": 1}
    if way == "open project":
        assert warning not in window.texts
        window.click(S.BTN_ADD_MERGE)
    elif way == "new project":
        assert warning not in window.texts
        window.answer(S.BTN_ADD_NEW, window.folder / "House")
    window.frame()
    assert window.in_project() == ["1.1.3", "1.1.4"]
    assert warning in window.texts
    # The row still tells what is missing.
    state, detail = _row(window, "1.1.4")
    assert state == M.STATE_UNREAD and _UNREAD_TEXT in detail
    # It is about the devices in the project open now.
    window.open("B")
    window.frame()
    assert warning not in window.texts


def test_a_device_found_in_the_project_was_not_added(window: Window) -> None:
    window.open("A")
    window.read(d3=KNOWN)
    window.click(S.BTN_ADD_MERGE)
    window.bus.unread["1.1.3"] = _UNREAD
    window.read(d3=KNOWN)
    window.click(S.BTN_ADD_MERGE)
    state, detail = _row(window, "1.1.3")
    assert state == M.STATE_EXISTS and _UNREAD_TEXT in detail
    assert window.service.apply_warning() == ""


def test_a_snapshot_keeps_what_could_not_be_read(window: Window) -> None:
    window.bus.unread["1.1.3"] = _UNREAD
    window.read(d3=KNOWN)
    before = _row(window, "1.1.3")
    path = window.folder / "site.json"
    window.answer(S.BTN_EXPORT_SNAPSHOT, path)
    window.scan(d5=KNOWN)
    window.answer(S.BTN_IMPORT_SNAPSHOT, [str(path)])
    assert _row(window, "1.1.3") == before


def test_verify_checks_the_selected_devices(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.read(d3=KNOWN, d4=KNOWN, d5=KNOWN)
    window.click("##sel2")
    checked: list[str] = []

    async def verify(
        _xknx: Any, recovered: RecoveredDevice, *_args: Any, **_kwargs: Any
    ) -> PreflightReport:
        checked.append(recovered.address)
        same = recovered.address == "1.1.3"
        planned = b"\x01" if same else b"\x02"
        segment = SegmentDiff(0x4400, b"\x01", planned, table_bytes=frozenset({0}))
        return PreflightReport(segments=(segment,), properties=())

    monkeypatch.setattr(recover_service, "verify_recovered", verify)
    window.click(S.BTN_VERIFY)
    window.finish()
    assert checked == ["1.1.3", "1.1.4"]
    details = [window.service.entry_detail(e) for e in window.service.entries]
    assert M.DETAIL_VERIFIED in details[0]
    assert M.DETAIL_VERIFY_DIFFERS(1) % {"count": 1} in details[1]
    assert M.DETAIL_VERIFIED not in details[2]
    assert set(details) <= set(window.texts)

    # A later check that fails does not leave the earlier result standing.
    async def fail(*_args: Any, **_kwargs: Any) -> PreflightReport:
        raise TimeoutError("no answer")

    monkeypatch.setattr(recover_service, "verify_recovered", fail)
    window.click(S.BTN_VERIFY)
    window.finish()
    assert window.recovered() == ["1.1.3", "1.1.4", "1.1.5"]
    assert window.entry("1.1.3").verification is None
    # The window says why, for the devices checked only, until a check succeeds.
    failed = M.DETAIL_VERIFY_FAILED % {"error": "no answer"}
    details = [window.service.entry_detail(e) for e in window.service.entries]
    assert [failed in detail for detail in details] == [True, True, False]
    assert set(details) <= set(window.texts)
    monkeypatch.setattr(recover_service, "verify_recovered", verify)
    window.click(S.BTN_VERIFY)
    window.finish()
    assert failed not in window.service.entry_detail(window.entry("1.1.3"))


def test_group_addresses_without_one_sender_are_counted(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    warnings = [LinkWarning(1, "no_sender", [], ["1.1.3"])] * 2
    monkeypatch.setattr(window.service, "link_warnings", lambda: warnings)
    window.read(d3=KNOWN)
    assert S.OVERVIEW_WARNINGS(2) % {"count": 2} in window.texts


# --- without the bus --------------------------------------------------------------------


def test_without_a_connection_the_bus_buttons_are_off(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.read(d3=KNOWN)
    window.disconnect()
    pressed: list[str] = []
    for start in ("start_scan", "start_recover", "start_verify"):
        monkeypatch.setattr(
            window.service, start, lambda *_args, name=start: pressed.append(name)
        )
    probed, read = list(window.bus.probed), list(window.bus.read)
    for button in (S.BTN_SCAN, S.BTN_RECOVER_SELECTED, S.BTN_VERIFY):
        window.click(button)
        assert (window.service.phase, window.service.busy) == ("recovered", False)
    assert pressed == []
    assert (window.bus.probed, window.bus.read) == (probed, read)
    assert S.STATUS_NOT_CONNECTED in window.texts
    assert window.recovered() == ["1.1.3"]


@pytest.mark.parametrize("button", ["BTN_SCAN", "BTN_RECOVER_SELECTED", "BTN_VERIFY"])
def test_another_operation_on_the_bus_is_told(window: Window, button: str) -> None:
    window.read(d3=KNOWN)
    assert window.connection.begin_operation("program", "1.1.7")
    window.click(getattr(S, button))
    assert window.service.error and window.service.error in window.texts
    assert not window.service.busy and window.recovered() == ["1.1.3"]
    # The other operation is left alone.
    assert window.connection.busy_operation == ("program", "1.1.7")
    # Once it has ended the button works, and the reason is gone.
    window.connection.end_operation()
    window.click(getattr(S, button))
    window.finish()
    assert window.service.error is None


def test_nothing_is_added_while_a_background_task_holds_the_project(
    window: Window,
) -> None:
    window.open("A")
    window.read(d3=KNOWN)
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with window.project.io_lock:
            held.set()
            release.wait(60)

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(60)
    try:
        window.click(S.BTN_ADD_MERGE)
    finally:
        release.set()
        thread.join()
    assert window.in_project() == []
    window.click(S.BTN_ADD_MERGE)
    assert window.in_project() == ["1.1.3"]


# --- add to the open project ------------------------------------------------------------


def test_the_chosen_devices_are_added_and_can_be_undone(window: Window) -> None:
    window.open("A")
    window.read(d3=KNOWN, d4=KNOWN, d5=KNOWN)
    window.click("##sel1")
    window.click(S.BTN_ADD_MERGE)
    assert window.in_project() == ["1.1.3", "1.1.5"]
    status = M.APPLY_MERGED(2) % {"count": 2, "target": "A.xknx"}
    assert status in window.texts
    # One undo step for each device.
    assert window.project.undo()
    assert window.in_project() == ["1.1.3"]
    assert window.project.undo()
    assert window.in_project() == []
    assert not window.project.undo()


def test_the_chosen_product_is_added(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    variants(window, monkeypatch, "white", "black")
    window.open("A")
    window.scan(d3=KNOWN, d4=KNOWN)
    # Nothing is read before the user has chosen.
    assert not any(e.selected for e in window.service.entries)
    choices = window.entry("1.1.3").catalog_candidates
    # The list tells the products apart, though they have the same name and application.
    assert len({choice.label for choice in choices}) == 3
    window.click("##product0")
    window.click(f"{choices[2].label}##2")
    window.click("##sel0")
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    assert window.recovered() == ["1.1.3"]
    # The products have the same application: another one can still be chosen.
    window.click("##product0")
    window.click(f"{choices[1].label}##1")
    assert window.recovered() == ["1.1.3"]
    window.click(S.BTN_ADD_MERGE)
    assert _products_in_project(window) == [choices[1].product_ref_id]
    # In the project, it stays this product.
    window.click("##product0")
    assert not window.shows(f"{choices[0].label}##0")
    # Another project does not have the device.
    window.open("B")
    window.click("##product0")
    window.click(f"{choices[0].label}##0")
    assert window.entry("1.1.3").product_ref_id == choices[0].product_ref_id


def _products_in_project(window: Window) -> list[str | None]:
    infos = [window.project.get_device_info(d.node_id) for d in window.project.devices]
    return [info.product_ref_id for info in infos if info is not None]


def test_a_device_read_keeps_to_products_of_its_application(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    variants(window, monkeypatch, "white", "black")
    window.scan(d3=KNOWN)
    window.click("##sel0")
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    entry = window.entry("1.1.3")
    first, white, black = entry.catalog_candidates
    other = dataclasses.replace(black, application_id="M-0008_A-7072-21-FFFF")
    entry.catalog_candidates = [first, white, other]
    window.click("##product0")
    window.click(f"{other.label}##2")
    assert entry.product_ref_id == first.product_ref_id
    window.click(f"{white.label}##1")
    assert entry.product_ref_id == white.product_ref_id
    # Nothing else to choose.
    entry.catalog_candidates = [white, other]
    window.frame(3)
    window.click("##product0")
    assert not window.shows(f"{other.label}##1")


def test_another_version_is_only_added_when_chosen(window: Window) -> None:
    window.open("A")
    window.service.auto_apply = True
    window.scan(d3=_NEWER)
    entry = window.entry("1.1.3")
    warning = window.service.version_warning(entry)
    assert not entry.selected and M.STATE_AMBIGUOUS in window.texts
    assert any(warning in shown for shown in window.texts)
    window.click(S.BTN_RECOVER_SELECTED)
    assert window.bus.read == []
    window.click("##sel0")
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    assert window.in_project() == []
    window.click(S.BTN_ADD_MERGE)
    assert window.in_project() == ["1.1.3"]


def test_devices_are_added_when_read_only_with_the_option(window: Window) -> None:
    window.open("A")
    window.read(d3=KNOWN)
    assert window.in_project() == []
    # Ticked later, it adds what was read before too.
    window.click(S.AUTO_APPLY)
    assert window.in_project() == ["1.1.3"]
    window.scan(d4=KNOWN, d5=KNOWN)
    window.click("##sel1")
    window.click(S.BTN_RECOVER_SELECTED)
    window.finish()
    assert window.in_project() == ["1.1.3", "1.1.4"]


# --- save as a new project --------------------------------------------------------------


def test_a_new_project_gets_everything_found(window: Window) -> None:
    window.read(d3=KNOWN, d4=KNOWN, d5=KNOWN)
    window.answer(S.BTN_ADD_NEW, window.folder / "House")
    path = window.folder / "House.xknx"
    assert window.project.path == path
    assert window.in_project() == ["1.1.3", "1.1.4", "1.1.5"]
    status = M.APPLY_NEW(3) % {"count": 3, "target": "House.xknx"}
    assert status in window.texts
    window.project.close()
    assert device_names(path) == [_NAME] * 3


def test_a_canceled_file_dialog_changes_nothing(window: Window) -> None:
    window.read(d3=KNOWN)
    for button, nothing in (
        (S.BTN_ADD_NEW, ""),
        (S.BTN_EXPORT_SNAPSHOT, ""),
        (S.BTN_IMPORT_SNAPSHOT, list[str]()),
    ):
        window.answer(button, nothing)
    assert not window.project.is_open and window.recovered() == ["1.1.3"]
    assert not window.service.apply_error


def test_an_existing_project_is_replaced_only_after_overwrite(window: Window) -> None:
    path = window.folder / "B.xknx"
    window.read(d3=KNOWN, d4=KNOWN)
    window.answer(S.BTN_ADD_NEW, path)
    # The question is open: the window behind it does not react.
    window.click(S.BTN_ADD_NEW)
    assert window.asked == [S.BTN_ADD_NEW]
    window.click(APP_S.BTN_CANCEL)
    assert device_names(path) == ["B device"] and not window.project.is_open
    window.answer(S.BTN_ADD_NEW, path)
    window.click(APP_S.BTN_OVERWRITE)
    assert window.in_project() == ["1.1.3", "1.1.4"]
    window.project.close()
    assert device_names(path) == [_NAME] * 2


def test_a_project_that_cannot_be_written_keeps_the_results(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.open("A")
    window.read(d3=KNOWN, d4=KNOWN)

    def full(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr("xknxeditor.proj.core.service.seed_new_project", full)
        window.answer(S.BTN_ADD_NEW, window.folder / "House.xknx")
    message = M.NEW_FAILED % {"error": "disk full"}
    assert message in window.texts
    assert window.recovered() == ["1.1.3", "1.1.4"]
    assert window.project.path == window.folder / "A.xknx"
    # Nothing is lost: it works once there is room.
    window.answer(S.BTN_ADD_NEW, window.folder / "House.xknx")
    assert window.in_project() == ["1.1.3", "1.1.4"]
    assert message not in window.texts


def test_a_new_project_gets_no_device_that_is_not_chosen(window: Window) -> None:
    window.open("A")
    window.click(S.AUTO_APPLY)
    window.read(d3=KNOWN, d4=KNOWN)
    assert window.in_project() == ["1.1.3", "1.1.4"]
    window.click("##sel1")
    window.answer(S.BTN_ADD_NEW, window.folder / "House.xknx")
    window.frame(3)
    assert window.in_project() == ["1.1.3"]
    # Nor when it is selected later: the user adds it.
    window.click("##sel1")
    assert window.in_project() == ["1.1.3"]
    window.click(S.BTN_ADD_MERGE)
    assert window.in_project() == ["1.1.3", "1.1.4"]


# --- snapshots --------------------------------------------------------------------------


def test_a_snapshot_brings_the_results_back(window: Window) -> None:
    window.read(d3=KNOWN, d4=KNOWN)
    path = window.folder / "site.json"
    window.answer(S.BTN_EXPORT_SNAPSHOT, path)
    saved = devices_from_snapshot(path.read_text(encoding="utf-8"))
    assert [device.address for device in saved] == ["1.1.3", "1.1.4"]
    window.scan(d5=KNOWN)
    window.disconnect()
    window.answer(S.BTN_IMPORT_SNAPSHOT, [str(path)])
    assert window.addresses() == ["1.1.5", "1.1.3", "1.1.4"]
    assert window.recovered() == ["1.1.3", "1.1.4"]
    window.answer(S.BTN_ADD_NEW, window.folder / "House.xknx")
    assert window.in_project() == ["1.1.3", "1.1.4"]


def test_a_snapshot_with_several_products_waits_for_the_user(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.read(d3=KNOWN)
    path = window.folder / "site.json"
    window.answer(S.BTN_EXPORT_SNAPSHOT, path)
    variants(window, monkeypatch, "white")
    window.scan(d5=None)
    window.open("A")
    window.click(S.AUTO_APPLY)
    window.answer(S.BTN_IMPORT_SNAPSHOT, [str(path)])
    assert not window.entry("1.1.3").selected
    assert window.in_project() == []
    # The product can be chosen without the bus, and is the one added.
    window.disconnect()
    choices = window.entry("1.1.3").catalog_candidates
    window.click("##product1")
    window.click(f"{choices[1].label}##1")
    assert window.state("1.1.3") == M.STATE_RECOVERED
    # Choosing the product alone adds nothing.
    assert not window.entry("1.1.3").selected and window.in_project() == []
    window.click("##sel1")
    window.click(S.BTN_ADD_MERGE)
    assert _products_in_project(window) == [choices[1].product_ref_id]


# --- other versions, and the panel ------------------------------------------------------


def test_the_chosen_version_is_loaded(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.scan(d3=KNOWN, d4=_UNKNOWN)
    window.entry("1.1.4").online_versions = (
        recover_service.OnlineVersion("v2", "Actuator", "SA/S", 0x20),
        recover_service.OnlineVersion("v3", "Actuator", "SA/S", 0x30),
    )
    loaded: list[tuple[str, str]] = []
    monkeypatch.setattr(
        window.service,
        "start_load_other_version",
        lambda address, item: loaded.append((address, item)),
    )
    other = f"{S.BTN_OTHER_VERSIONS}##versions1"
    window.click(other)
    window.click(APP_S.BTN_CLOSE)
    assert loaded == [] and not window.shows(APP_S.BTN_CLOSE)
    window.click(other)
    window.click(S.BTN_LOAD_VERSION % {"version": "3.0"})
    assert loaded == [("1.1.4", "v3")] and not window.shows(APP_S.BTN_CLOSE)


def test_the_panel_is_asked_to_the_front_once(window: Window) -> None:
    plugin = window.plugin
    (panel,) = plugin.panels
    assert (panel.label, panel.dock) == (M.WINDOW_TITLE, "MainDockSpace")
    assert not plugin.take_focus_request()
    plugin.open_window()
    assert plugin.take_focus_request() and not plugin.take_focus_request()
