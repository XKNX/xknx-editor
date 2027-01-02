"""The ABB i-bus tab used with the mouse and the keyboard: what it shows belongs to the device
shown, and it writes only after its button and, where there is one, its question."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.tests._abb_ibus_window import Window, window
from editor_gui.plugins.project.tests.abb_ibus_support import APP
from xknxeditor.app.plugins.project.abb_ibus.strings import S
from xknxeditor.app.plugins.project.messages import S as PROJECT
from xknxeditor.app.plugins.project.program_queue import OperationState
from xknxeditor.app.plugins.project.tests.abb_ibus_support import ibus_sessions
from xknxeditor.vendor.ibus import device_for, light, ngfc, sahs
from xknxeditor.vendor.ibus.model import (
    Action,
    Device,
    Field,
    IbusError,
    Page,
    PageState,
    Param,
    Row,
    Values,
)


@pytest.fixture
def shown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Window]:
    with window(tmp_path, monkeypatch) as found:
        yield found


def test_a_page_is_read_only_after_its_button(shown: Window) -> None:
    shown.open("Items")
    assert shown.shows(S.READ_FIRST) and not shown.sessions
    shown.read()
    assert shown.sessions == ["1.1.20"]
    assert shown.device.requests == ["read items 0 None", "read the rest"]
    assert shown.shows("Lamp") and not shown.shows(S.READ_FIRST)


# What is typed into a cell of the page Groups, and what the device gets (None: nothing).
@pytest.mark.parametrize(
    ("column", "typed", "written"),
    [
        ("level", "55", 55),
        ("level", "250", None),
        ("level", "-3", None),
        ("level", "4294967301", None),
        ("level", "", None),
        ("factor", "1.25", 1.25),
        ("factor", "7", 2.0),
        ("factor", "-1", 0.0),
        ("factor", "", None),
    ],
)
def test_a_number_of_a_table(
    shown: Window, column: str, typed: str, written: float | None
) -> None:
    shown.open("Groups")
    shown.read()
    shown.allow_changes()
    shown.type(typed, f"##{column}", "0", column)
    assert not shown.device.ran
    shown.click("Store")
    shown.finish()
    assert shown.device.ran == (
        []
        if written is None
        else [("groups", "store", 0, {}, None, {"0": {column: written}}, 0)]
    )


def test_a_choice_and_a_checkbox_of_a_table(shown: Window) -> None:
    shown.allow_changes()
    shown.open("Groups")
    shown.read()
    shown.choose("B", "##mode", "0", "mode")
    shown.click("Store")
    shown.finish()
    shown.open("Items")
    shown.read()
    shown.click("##value", "1", "on")
    shown.click("Write Levels")
    shown.finish()
    assert [call[5] for call in shown.device.ran] == [
        {"0": {"mode": 2}},
        {"1": {"on": True}},
    ]


def test_a_cell_set_back_or_discarded_is_not_written(shown: Window) -> None:
    shown.allow_changes()
    shown.open("Items")
    shown.read()
    shown.type("55", "##level", "0", "level")
    shown.type("40", "##level", "0", "level")
    shown.click("Write Levels")
    shown.type("55", "##level", "0", "level")
    shown.click(S.DISCARD_CHANGES)
    shown.click("Write Levels")
    shown.finish()
    assert not shown.device.ran


@pytest.mark.parametrize(
    ("typed", "sent"), [("1", 1), ("2", 2), ("3", 3), ("4", 4), ("5", 5)]
)
def test_the_input_of_an_action(shown: Window, typed: str, sent: int) -> None:
    shown.type(typed, "##times", "blink", "times")
    assert not shown.sessions
    shown.click("Blink")
    shown.finish()
    assert shown.device.ran == [("status", "blink", 0, {"times": sent}, None, {}, None)]


@pytest.mark.parametrize("typed", ["9", "0", "-4", "", "4294967301"])
def test_an_input_out_of_range_starts_no_action(shown: Window, typed: str) -> None:
    shown.type(typed, "##times", "blink", "times")
    assert shown.shows("Enter a value from 1 to 5.")
    shown.click("Blink")
    shown.finish()
    assert not shown.sessions and not shown.device.ran
    assert shown.shows("Enter a value from 1 to 5.")
    shown.type("3", "##times", "blink", "times")
    assert not shown.shows("Enter a value")
    shown.click("Blink")
    shown.finish()
    assert shown.device.ran == [("status", "blink", 0, {"times": 3}, None, {}, None)]


def test_a_cell_out_of_range_holds_back_the_other_changes(shown: Window) -> None:
    shown.open("Items")
    shown.read()
    shown.allow_changes()
    shown.type("55", "##level", "0", "level")
    shown.type("101", "##level", "1", "level")
    assert shown.shows("Enter a value from 0 to 100.")
    shown.click("Write Levels")
    shown.finish()
    assert not shown.device.ran
    shown.click(S.DISCARD_CHANGES)
    assert not shown.shows("Enter a value")


@pytest.mark.parametrize(
    ("typed", "sent"), [("1.2", 1.2), ("8", 1.5), ("-8", 0.0), ("", 0.0)]
)
def test_the_input_of_an_action_on_the_chosen_item(
    shown: Window, typed: str, sent: float
) -> None:
    shown.allow_changes()
    shown.open("Detail")
    shown.choose("Second", "##item", "detail", "item")
    shown.type(typed, "##level", "set", "level")
    shown.click("Set")
    shown.finish()
    assert shown.device.ran == [("detail", "set", 0, {"level": sent}, None, {}, 1)]


def test_what_changes_the_installation_needs_the_consent(shown: Window) -> None:
    shown.open("Items")
    shown.read()
    shown.click("1", "0")
    shown.type("55", "##level", "0", "level")
    for button in ("Identify", "Swap", "Write Levels"):
        shown.click(button)
    # The consent refused.
    shown.click(S.ALLOW_CHANGES_OPTION)
    assert shown.shows(S.ALLOW_CHANGES_WARNING)
    shown.click(S.CANCEL)
    shown.click("Identify")
    shown.finish()
    assert not shown.device.ran
    shown.allow_changes()
    # What was typed before the consent changed nothing.
    shown.click("Write Levels")
    shown.finish()
    assert not shown.device.ran
    # Only on the row selected.
    shown.click("2", "1")
    shown.click("Identify")
    shown.finish()
    assert shown.device.ran == [("items", "identify", 0, {}, "1", {}, None)]
    # Taken back.
    shown.click(S.ALLOW_CHANGES_OPTION)
    shown.click("Identify")
    shown.finish()
    assert len(shown.device.ran) == 1


def test_a_row_action_needs_a_row(shown: Window) -> None:
    shown.allow_changes()
    shown.open("Items")
    shown.read()
    assert shown.shows(S.SELECT_ROW)
    shown.click("Switch")
    shown.finish()
    assert not shown.device.ran and not shown.shows("needs a row")


def test_an_action_with_a_question_runs_only_when_it_is_confirmed(
    shown: Window,
) -> None:
    shown.allow_changes()
    shown.click("Reset…")
    assert shown.shows("Reset the device?")
    # Nothing behind the question can be pressed.
    shown.click("Blink")
    shown.click(S.CANCEL)
    shown.finish()
    assert not shown.sessions and not shown.shows("Reset the device?")
    shown.click("Reset…")
    shown.click(S.CONTINUE)
    shown.finish()
    assert shown.device.ran == [("status", "reset", 0, {}, None, {}, None)]


def _real(app_id: str) -> Device:
    found = device_for(app_id)
    assert found is not None
    return found


# Actions that overwrite what the device or a lamp keeps, on the pages of the real devices. The
# tests of xknxeditor.vendor.ibus check the telegrams each call sends.
_OVERWRITING: list[tuple[Device, str, str, dict[str, Any], str | None, Any]] = [
    (_real("M-0002_A-A0AB-14-D37B"), "dali", "swap", {"target": 1}, "4", None),
    (light.examples()[0], "output", "artificial_light_calibration", {}, None, 0),
    (light.examples()[0], "output", "daylight_calibration", {}, None, 0),
    (sahs.examples()[0], "status", "store_scene", {"scene": 1}, None, None),
    (ngfc.examples()[0], "status", "store_scene", {"scene": 1}, None, None),
]


@pytest.mark.parametrize(
    ("real", "page", "key", "args", "row", "item"),
    _OVERWRITING,
    ids=[f"{case[0].product.name} {case[2]}" for case in _OVERWRITING],
)
def test_what_overwrites_something_asks_first(
    shown: Window,
    monkeypatch: pytest.MonkeyPatch,
    real: Device,
    page: str,
    key: str,
    args: dict[str, Any],
    row: str | None,
    item: Any,
) -> None:
    definition = real.page(page)
    action, table = definition.action(key)
    # Only this action, so that its button is always inside the window.
    only = replace(
        definition,
        blocks=() if table is None else (replace(table, actions=(action,)),),
        actions=(action,) if table is None else (),
    )
    monkeypatch.setattr(shown.device, "pages", lambda: (only,))

    async def read(*_: Any, **__: Any) -> PageState:
        assert table is not None
        return PageState(rows={table.key: [Row("4", 5)]})

    monkeypatch.setattr(shown.device, "read", read)
    shown.frame()
    shown.allow_changes()
    if row is not None:
        shown.read()
        shown.click("5", row)
    button = f"{action.label}…"
    shown.click(button)
    assert shown.shows(action.confirm)
    shown.click(S.CANCEL)
    shown.finish()
    assert not shown.device.ran and not shown.shows(action.confirm)
    shown.click(button)
    shown.click(S.CONTINUE)
    shown.finish()
    assert shown.device.ran == [(page, key, 0, args, row, {}, item)]


def test_what_the_device_refuses_is_shown(shown: Window) -> None:
    shown.allow_changes()
    shown.open("Items")
    shown.read()
    shown.type("55", "##level", "0", "level")
    shown.click("1", "0")
    shown.device.fail[3] = IbusError("The device refused request 7")
    shown.click("Identify")
    shown.finish()
    assert shown.shows("The device refused request 7")
    # Nothing was written: what was read and changed stays.
    assert shown.shows("Lamp")
    shown.read()
    assert not shown.shows("refused")
    shown.click("Write Levels")
    shown.finish()
    assert shown.device.ran[-1][5] == {"0": {"level": 55}}


def test_a_write_that_ends_midway_does_not_leave_the_old_values(shown: Window) -> None:
    shown.allow_changes()
    shown.open("Items")
    shown.read()
    shown.type("55", "##level", "0", "level")
    shown.device.fail[4] = IbusError("No answer")
    shown.click("Write Levels")
    shown.finish()
    # Part of it may be in the device, so the page has to be read again.
    assert shown.shows("No answer") and shown.shows(S.READ_FIRST)
    assert not shown.shows("Lamp")
    # The change is still there to be written.
    shown.read()
    shown.click("Write Levels")
    shown.finish()
    assert [call[5] for call in shown.device.ran] == [{"0": {"level": 55}}] * 2


@pytest.mark.parametrize(
    "error", [IbusError("No answer"), ConnectionError("The connection was lost")]
)
def test_a_read_that_fails_halfway_leaves_the_values_as_they_were(
    shown: Window, error: Exception
) -> None:
    shown.read()
    assert shown.shows("3")
    shown.device.count = 77
    shown.device.fail[4] = error
    shown.click(S.READ)
    shown.finish()
    assert shown.shows(str(error)) and "3" in shown.texts and "77" not in shown.texts
    shown.read()
    assert "77" in shown.texts and "3" not in shown.texts
    assert not shown.shows(str(error))


def test_a_canceled_read_leaves_the_values_as_they_were(shown: Window) -> None:
    shown.read()
    shown.device.count = 77
    shown.device.hold = True
    shown.click(S.READ)
    shown.wait_for(3)
    shown.operations.program_queue.cancel_current()
    shown.finish()
    assert shown.last.state is OperationState.CANCELED
    assert shown.shows(PROJECT.OPERATION_CANCELED_BY_USER)
    assert not shown.shows("CancelledError")
    assert "3" in shown.texts and "77" not in shown.texts


def test_nothing_is_sent_without_a_connection(shown: Window) -> None:
    shown.allow_changes()
    shown.disconnect()
    shown.frame()
    assert shown.shows(S.CONNECT_FIRST)
    for button in (S.READ, "Blink", "Reset…"):
        shown.click(button)
    shown.finish()
    assert not shown.sessions and not shown.operations.program_queue.history


def test_a_connection_lost_during_the_question_sends_nothing(shown: Window) -> None:
    shown.allow_changes()
    shown.click("Reset…")
    shown.disconnect()
    shown.click(S.CONTINUE)
    shown.finish()
    assert not shown.sessions
    assert shown.last.message and shown.shows(shown.last.message)
    assert shown.shows(S.CONNECT_FIRST)


@pytest.mark.parametrize("button", [S.READ, "Blink"])
def test_block_bus_writes_sends_nothing_and_says_why(
    shown: Window, button: str
) -> None:
    shown.connection.block_bus_writes = True
    shown.click(button)
    shown.finish()
    assert not shown.sessions
    assert shown.shows("Block Bus Writes is on (Settings > Connection)")
    # Gone with the next operation that is allowed.
    shown.connection.block_bus_writes = False
    shown.click(button)
    shown.finish()
    assert shown.sessions == ["1.1.20"] and not shown.shows("Block Bus Writes")


def test_the_tab_can_be_used_again_after_a_refusal(shown: Window) -> None:
    shown.connection.block_bus_writes = True
    shown.allow_changes()
    shown.click("Reset…")
    shown.click(S.CONTINUE)
    shown.finish()
    assert not shown.sessions and shown.shows("Block Bus Writes")
    shown.connection.block_bus_writes = False
    shown.read()
    assert shown.shows("21.5 °C")


def test_a_device_without_an_address_gets_nothing(shown: Window) -> None:
    shown.first.individual_address = ""
    shown.frame()
    assert shown.shows(S.NO_ADDRESS)
    shown.click(S.READ)
    shown.finish()
    assert not shown.sessions


def test_another_device_chosen_meanwhile_gets_no_values(shown: Window) -> None:
    shown.device.hold = True
    shown.click(S.READ)
    shown.wait_for(1)
    shown.shown = shown.second
    shown.device.hold = False
    shown.finish()
    assert shown.sessions == ["1.1.20"]
    assert shown.shows(S.READ_FIRST) and "3" not in shown.texts
    shown.shown = shown.first
    shown.frame()
    assert "3" in shown.texts


def test_another_device_chosen_meanwhile_gets_no_error(shown: Window) -> None:
    shown.device.fail[1] = IbusError("No answer")
    shown.click(S.READ)
    shown.shown = shown.second
    shown.finish()
    assert not shown.shows("No answer")
    shown.shown = shown.first
    shown.frame()
    assert shown.shows("No answer")


def test_a_question_belongs_to_the_device_it_was_asked_for(shown: Window) -> None:
    shown.allow_changes()
    shown.click("Reset…")
    shown.shown = shown.second
    shown.frame(3)
    assert not shown.shows("Reset the device?")
    # The other device was given no consent either.
    shown.click("Reset…")
    assert not shown.shows("Reset the device?")
    shown.finish()
    assert not shown.sessions


def test_changes_stay_with_their_device(shown: Window) -> None:
    shown.allow_changes()
    shown.open("Items")
    shown.read()
    shown.type("55", "##level", "0", "level")
    shown.shown = shown.second
    shown.frame(2)
    shown.allow_changes()
    shown.open("Items")
    shown.read()
    shown.click("Write Levels")
    shown.finish()
    assert not shown.device.ran and shown.sessions == ["1.1.20", "1.1.21"]


def test_another_page_chosen_meanwhile_gets_no_values(shown: Window) -> None:
    shown.device.hold = True
    shown.click(S.READ)
    shown.wait_for(1)
    shown.open("Detail")
    shown.device.hold = False
    shown.finish()
    assert shown.shows(S.READ_FIRST)
    shown.open("Status")
    assert "3" in shown.texts and shown.device.requests[0] == "read status 0 None"


def test_another_item_or_channel_does_not_show_the_values(shown: Window) -> None:
    shown.open("Detail")
    shown.read()
    assert not shown.shows(S.READ_FIRST)
    shown.choose("Second", "##item", "detail", "item")
    assert shown.shows(S.READ_FIRST)
    shown.choose("First", "##item", "detail", "item")
    assert not shown.shows(S.READ_FIRST)
    shown.choose("B", S.CHANNEL)
    assert shown.shows(S.READ_FIRST)
    shown.read()
    assert shown.device.requests[2] == "read detail 1 0"


@pytest.mark.parametrize(
    ("field", "first", "second"),
    [((S.CHANNEL,), "A", "B"), (("##group", "groups", "item"), "First", "Second")],
)
def test_a_number_out_of_range_stays_with_its_channel_and_item(
    shown: Window, field: tuple[str, ...], first: str, second: str
) -> None:
    shown.allow_changes()
    shown.open("Groups")
    shown.read()
    shown.type("101", "##level", "0", "level")
    shown.choose(second, *field)
    shown.read()
    assert shown.numbers == ["5"]
    shown.type("102", "##level", "0", "level")
    shown.choose(first, *field)
    assert shown.numbers == ["101"]


def test_the_channel_cannot_change_while_an_operation_runs(shown: Window) -> None:
    shown.device.hold = True
    shown.click(S.READ)
    shown.wait_for(1)
    shown.click(S.CHANNEL)
    assert not shown.rects("B")
    shown.click(S.READ)
    shown.device.hold = False
    shown.finish()
    shown.read()
    assert [r for r in shown.device.requests if r != "read the rest"] == [
        "read status 0 None"
    ] * 2


def _waiting(shown: Window) -> None:
    """Confirm Reset while the bus is busy with the other device."""
    shown.shown = shown.second
    shown.frame(2)
    shown.device.hold = True
    shown.click(S.READ)
    shown.wait_for(1)
    shown.shown = shown.first
    shown.frame(2)
    shown.allow_changes()
    shown.click("Reset…")
    shown.click(S.CONTINUE)
    assert shown.operations.program_queue.waiting_count == 1


@pytest.mark.parametrize("change", ["address", "application"])
def test_a_device_changed_while_the_action_waited_does_not_get_it(
    shown: Window, change: str
) -> None:
    _waiting(shown)
    if change == "address":
        shown.first.individual_address = "1.1.30"
    else:
        shown.first.app.id = "M-0002_A-1234-14-0000"
    shown.device.hold = False
    shown.finish()
    assert shown.sessions == ["1.1.21"] and not shown.device.ran
    assert shown.last.state is OperationState.FAILED


def test_another_project_gets_neither_the_action_nor_the_values(
    shown: Window, tmp_path: Path
) -> None:
    _waiting(shown)
    shown.project.new(tmp_path / "other.xknx")
    shown.device.hold = False
    shown.finish()
    assert shown.sessions == ["1.1.21"] and not shown.device.ran
    for device in (shown.first, shown.second):
        shown.shown = device
        shown.frame(2)
        assert shown.shows(S.READ_FIRST)
    # Its devices were given no consent.
    shown.click("Reset…")
    assert not shown.shows("Reset the device?")


def test_a_refresh_repeats_the_page_until_it_is_switched_off(
    shown: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [100.0]
    monkeypatch.setattr(shown.panel.sessions, "clock", lambda: now[0])
    shown.click(S.AUTO_REFRESH)
    shown.finish()
    assert len(shown.sessions) == 1 and shown.last.background
    now[0] += 6
    shown.frame()
    shown.finish()
    assert len(shown.sessions) == 2
    # Not while a question is open, nor without a connection.
    shown.allow_changes()
    shown.click("Reset…")
    now[0] += 6
    shown.frame(3)
    shown.finish()
    assert len(shown.sessions) == 2
    shown.click(S.CANCEL)
    shown.finish()
    assert len(shown.sessions) == 3 and not shown.device.ran
    shown.disconnect()
    now[0] += 6
    shown.frame(3)
    shown.finish()
    assert len(shown.sessions) == 3
    shown.connect()
    shown.frame()
    shown.finish()
    shown.click(S.AUTO_REFRESH)
    sessions = len(shown.sessions)
    now[0] += 6
    shown.frame(3)
    shown.finish()
    assert len(shown.sessions) == sessions


# A page for the ECG with the number entered, as "ECG Detail" of the ABB DALI gateways.
_ECG = Page(
    "ecg",
    "ECG Detail",
    (Values("item", "Item", (Field("value", "Value"),)),),
    (Action("on", "Switch On", changes=False),),
    item=Param("ecg", "ECG", maximum=63),
)


@pytest.mark.parametrize("before", ["", "64"])
def test_a_refresh_does_not_cut_off_a_number_being_typed(
    shown: Window, monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    now = [100.0]
    monkeypatch.setattr(shown.panel.sessions, "clock", lambda: now[0])
    monkeypatch.setattr(shown.device, "pages", lambda: (_ECG,))
    shown.frame(2)
    shown.click(S.AUTO_REFRESH)
    shown.finish()
    assert len(shown.sessions) == 1
    # What is there is no number in the range for longer than a refresh takes to be due.
    shown.type(before, "##ecg", "ecg", "item")
    now[0] += 6
    shown.frame(3)
    shown.click("##ecg", "ecg", "item")
    for _ in before:
        shown.press(imgui.Key.backspace)
    for digit in "12":
        imgui.get_io().add_input_characters_utf8(digit)
        for _ in range(3):
            now[0] += 0.1
            shown.frame()
            shown.finish()
    now[0] += 6
    shown.frame(3)
    shown.finish()
    assert len(shown.sessions) == 1
    shown.press(imgui.Key.enter)
    shown.click("Switch On")
    shown.finish()
    assert shown.device.ran == [("ecg", "on", 0, {}, None, {}, 12)]
    now[0] += 6
    shown.frame()
    shown.finish()
    asked = [r for r in shown.device.requests if r.startswith("read ecg")]
    assert asked == ["read ecg 0 0", "read ecg 0 12"]


def test_a_refresh_does_not_cut_off_the_input_of_an_action(
    shown: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [100.0]
    monkeypatch.setattr(shown.panel.sessions, "clock", lambda: now[0])
    shown.click(S.AUTO_REFRESH)
    shown.finish()
    shown.click("##times", "blink", "times")
    now[0] += 6
    shown.frame(3)
    shown.finish()
    assert len(shown.sessions) == 1
    shown.press(imgui.Key.enter)
    now[0] += 6
    shown.frame()
    shown.finish()
    assert len(shown.sessions) == 2


async def test_an_addressing_that_fails_forgets_what_the_rows_were() -> None:
    """The gateway may have given lamps other addresses before it failed."""
    calls: list[tuple[Any, ...]] = []
    sessions = ibus_sessions(lambda *args: calls.append(args))
    device: Any = SimpleNamespace(
        node_id=3, name="", individual_address="1.1.20", app=SimpleNamespace(id=APP)
    )
    state = sessions.of(device)
    state.allow(True)
    key = ("dali", 0, None, "ecgs")
    state.edits[key] = {"0": {"group": 1}}
    state.selected[key] = "0"
    state.run("dali", "start_addressing", seen=state.seen)
    assert state.question is not None
    state.answer(state.question.number, True)
    with pytest.raises(IbusError):
        await calls[-1][1](_Unplugged())
    assert not state.edits and not state.selected and state.error


class _Unplugged:
    async def read_property(self, *_: Any, **__: Any) -> bytes:
        raise ConnectionError("The connection was lost")
