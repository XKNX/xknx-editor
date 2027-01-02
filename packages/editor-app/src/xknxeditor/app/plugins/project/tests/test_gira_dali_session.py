"""The DALI (Gira) tab without a window: what a user interface cannot be relied on to prevent."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.gira_dali import (
    GiraLineConfig,
    edit_ecg_groups,
    read_line_config,
    read_project_line,
    save_ecg_name,
)
from xknxeditor.app.plugins.project.gira_dali import session as session_module
from xknxeditor.app.plugins.project.gira_dali.session import (
    GiraDaliSession,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.program_queue import OperationState
from xknxeditor.app.plugins.project.tests.gira_dali_session_support import Desk
from xknxeditor.app.tests.gira_commissioning_support import Gateway, gateway_project
from xknxeditor.dali.gira_model import PID_COMMISSIONING, PID_PROJECT_DEVICE_ID

Command = Callable[[GiraDaliSession], None]
_BLINK, _SENSOR = 2, 80


@pytest.fixture(name="gateway")
def _gateway(tmp_path: Path) -> Iterator[Gateway]:
    with gateway_project(tmp_path) as gateway:
        yield gateway


@pytest.fixture(name="desk")
def _desk(gateway: Gateway) -> Desk:
    return Desk(gateway)


_FOR_A_NUMBER: dict[str, tuple[session_module.Number, Command]] = {
    "blink": ("lamp", lambda s: s.identify("ecg", True)),
    "emergency": ("lamp", lambda s: s.identify("emergency", True)),
    "sensor": ("sensor", lambda s: s.identify("sensor", True)),
    "switch": ("lamp", lambda s: s.switch("lamp", True)),
    "switch group": ("group", lambda s: s.switch("group", True)),
    "dim": ("single", lambda s: s.dim("single", "up")),
    "set brightness": ("lamp", lambda s: s.set_brightness("lamp")),
    "read brightness": ("group", lambda s: s.read_brightness("group")),
    "read state": ("lamp", lambda s: s.read_brightness("lamp")),
    "set kelvin": ("group", lambda s: s.set_kelvin("group")),
    "read kelvin": ("lamp", lambda s: s.read_kelvin("lamp")),
    "set colour": ("group", lambda s: s.set_colour("group")),
    "read colour": ("group", lambda s: s.read_colour("group")),
    "call scene": ("scene", lambda s: s.call_scene()),
    "learn scene": ("scene", lambda s: s.learn_scene()),
}
_ON_THE_BUS: dict[str, Command] = {
    **{name: command for name, (_, command) in _FOR_A_NUMBER.items()},
    "all on": lambda s: s.switch_all(True),
    "live states": lambda s: s.read_live_states(),
    "scan": lambda s: s.commission("scan"),
    "search": lambda s: s.commission("search_new"),
    "program": lambda s: s.commission("program_groups"),
}


# --- refused -----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", _ON_THE_BUS)
def test_nothing_is_queued_while_it_cannot_be_sent(desk: Desk, name: str) -> None:
    command, session = _ON_THE_BUS[name], desk.session
    desk.connected = False
    command(session)
    assert not desk.queued and session.question is None
    desk.connected = True
    # Also for a session kept after the device got another address.
    desk.gateway.move()
    session.device = desk.gateway.device
    command(session)
    assert not desk.queued and session.question is None
    session = desk.session
    session.commission("scan")
    command(session)
    assert [q.text for q in desk.queued] == [S.SIEMENS_DALI_SCAN_BUS]
    assert session.question is None
    desk.run()
    command(session)
    assert len(desk.queued) + (session.question is not None) == 1


@pytest.mark.parametrize("name", _FOR_A_NUMBER)
@pytest.mark.parametrize("value", [None, -1, 65])
def test_nothing_is_sent_to_a_number_that_is_none(
    desk: Desk, name: str, value: int | None
) -> None:
    number, command = _FOR_A_NUMBER[name]
    session = desk.session
    session.choose(number, value)
    if number == "single":
        # One of those configured stays chosen.
        assert session.numbers[number] == 1
        return
    command(session)
    assert session.numbers[number] is None and not desk.queued
    session.choose(number, 1)
    desk.connected = True
    command(session)
    # Lamp 1 is unknown and takes everything.
    assert len(desk.queued) == 1


def test_project_edits_wait_for_the_operation_and_a_valid_number(desk: Desk) -> None:
    session = desk.session
    session.choose("target", 9)
    edits: list[Command] = [
        lambda s: s.move_or_swap(),
        lambda s: s.remove_lamp(),
        lambda s: s.rename_lamp(),
        lambda s: s.save_groups(),
        lambda s: s.add_to_group(3),
        lambda s: s.assign_to_single(1),
    ]
    session.update()

    def typed() -> None:
        session.name, session.groups = "Other", "4"

    revision = desk.gateway.project.revision
    session.commission("scan")
    typed()
    for edit in edits:
        edit(session)
    desk.run()
    session.choose("lamp", 64)
    typed()
    for edit in edits:
        edit(session)
    session.choose("lamp", 0)
    session.choose("target", None)
    session.move_or_swap()
    session.take_out_of_group(3, 0)  # which it is not in
    assert desk.gateway.project.revision == revision


def test_without_project_data_nothing_is_programmed_or_edited(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "read_project_line", lambda *_: None)
    session, revision = desk.session, desk.gateway.project.revision
    for action in ("program_groups", "program_short_addresses"):
        session.commission(action)
        assert session.question is None
    session.remove_lamp()
    session.choose("target", 9)
    session.move_or_swap()
    assert not desk.queued and desk.gateway.project.revision == revision


def test_an_outdated_scan_is_neither_saved_nor_programmed(desk: Desk) -> None:
    desk.scan()
    session = desk.session
    lamps, node_id = desk.gateway.project.dali_lamps, desk.gateway.node_id
    revision = desk.gateway.project.revision
    lamps.changed(node_id, 0)
    session.sync_to_project()
    session.commission("program_groups")
    state = session.update()
    assert state.outdated and state.scan is None
    assert session.question is None and desk.gateway.project.revision == revision
    desk.scan()
    lamps.tables_written(node_id, 0)
    session.sync_to_project()
    assert session.update().other_groups
    assert desk.gateway.project.revision == revision


def test_a_sync_the_project_refuses_says_why(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(*_: Any, **__: Any) -> None:
        raise ValueError("The device is being programmed")

    desk.scan()
    session, revision = desk.session, desk.gateway.project.revision
    with monkeypatch.context() as patch:
        patch.setattr(session_module, "sync_bus_to_project", refused)
        session.sync_to_project()
    assert session.update().error == "The device is being programmed"
    assert desk.gateway.project.revision == revision
    session.sync_to_project()
    assert not session.update().error
    assert desk.gateway.project.revision > revision


@pytest.mark.parametrize(
    ("device_type", "sent"),
    [
        (1, []),
        (6, ["set kelvin", "read kelvin"]),
        (7, ["set colour", "read colour"]),
    ],
)
def test_a_light_gets_only_the_colours_it_takes(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, device_type: int, sent: list[str]
) -> None:
    """A single device of type 1 only dims."""

    def config(device: Device, line: int) -> GiraLineConfig:
        found = read_line_config(device, line)
        singles = tuple(
            replace(d, device_type=device_type) for d in found.single_devices
        )
        return replace(found, single_devices=singles)

    monkeypatch.setattr(session_module, "read_line_config", config)
    session = desk.session
    commands: dict[str, Command] = {
        "set kelvin": lambda s: s.set_kelvin("single"),
        "read kelvin": lambda s: s.read_kelvin("single"),
        "set colour": lambda s: s.set_colour("single"),
        "read colour": lambda s: s.read_colour("single"),
    }
    queued: list[str] = []
    for name, command in commands.items():
        command(session)
        if desk.queued:
            queued.append(name)
            desk.end(OperationState.FINISHED, "")
    assert queued == sent


def test_the_line_and_a_sensor_s_name_wait_for_the_operation(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved: list[str] = []

    def save(*args: Any, **_: Any) -> int:
        saved.append(args[-1])
        return 1

    monkeypatch.setattr(session_module, "save_sensor_name", save)
    session = desk.session
    session.commission("scan")
    session.choose_line(1)
    session.sensor_name = "Hall"
    session.rename_sensor()
    assert session.line == 0 and not saved
    desk.run()
    session.sensor_name = "Hall"
    session.rename_sensor()
    session.choose_line(1)
    assert session.line == 1 and saved == ["Hall"]


def test_a_lamp_the_project_does_not_have_joins_nothing(desk: Desk) -> None:
    session, revision = desk.session, desk.gateway.project.revision
    session.choose("lamp", 5)
    state = session.update()
    assert not session.can_join(state, 3) and not session.can_become_single(state, 1)
    session.add_to_group(3)
    session.assign_to_single(1)
    assert desk.gateway.project.revision == revision
    session.choose("lamp", 0)
    session.add_to_group(3)
    assert desk.gateway.project.revision > revision


def test_an_edit_the_application_does_not_offer_says_why(desk: Desk) -> None:
    session, revision = desk.session, desk.gateway.project.revision
    session.rename_sensor()
    assert session.update().error == S.GIRA_DALI_ERR_NO_SENSOR_NAME_PARAM.format(
        line=0, sa=0
    )
    session.choose("lamp", 3)
    session.rename_lamp()
    assert session.update().error == S.GIRA_DALI_ERR_NO_ECG_NAME_PARAM.format(
        line=0, sa=3
    )
    assert desk.gateway.project.revision == revision


def test_a_gateway_with_central_control_gets_no_groups(desk: Desk) -> None:
    project, device = desk.gateway.project, desk.gateway.device
    assert device.app is not None
    project.edit_params(device, [(f"{device.app.id}_P-8_R-8", "0")], mode="raw")
    session, revision = desk.session, project.revision
    assert session.update().central
    session.groups = "3"
    session.save_groups()
    assert session.update().error == S.GIRA_DALI_CENTRAL_MODE
    assert project.revision == revision


def test_what_is_entered_stays_in_its_range(desk: Desk) -> None:
    session = desk.session
    session.enter_brightness(300)
    session.enter_kelvin(1)
    session.enter_colour([-1, 256, 3, 4])
    session.enter_colour([1, 999, 3])
    assert (session.brightness, session.kelvin) == (254, 1000)
    assert session.rgbw == (1, 255, 3, 4)
    for line in (-1, 2):
        session.choose_line(line)
        assert session.line == 0


def test_an_operation_that_cannot_be_queued_does_not_block_the_session(
    desk: Desk,
) -> None:
    def fails(*_: Any) -> None:
        raise OSError("No queue")

    session = desk.session
    desk.sessions.run = fails
    session.switch("lamp", True)
    state = session.update()
    assert (state.busy, state.error) == ("", "No queue")


def test_the_queue_may_call_back_at_once(desk: Desk) -> None:
    """The session does not hold its lock while it queues an operation."""
    session, queue = desk.session, desk.queue

    def refuses(device: Any, op: Any, text: str, ended: Any, writes: bool) -> Any:
        assert session.update().busy == text
        item = queue(device, op, text, ended, writes)
        desk.end(OperationState.FAILED, "Refused")
        return item

    desk.sessions.run = refuses
    session.switch("lamp", True)
    state = session.update()
    assert (state.busy, state.error) == ("", "Refused")


# --- the fields follow the project -------------------------------------------------------------


def test_the_fields_follow_an_undo_and_an_edit_elsewhere(desk: Desk) -> None:
    project, session = desk.gateway.project, desk.session
    session.update()
    assert (session.name, session.groups) == ("Mirror", "")
    session.name = "Lamp"
    session.rename_lamp()
    assert session.name == "Lamp"
    # Typed, but not saved: a command does not lose it.
    session.groups = "2"
    session.choose("scene", 5)
    assert session.groups == "2"
    session.save_groups()
    edit_ecg_groups(project, desk.gateway.device, 0, 0, (7,), label="MCP")
    desk.session.update()
    assert (session.name, session.groups) == ("Lamp", "7")
    for _ in range(3):
        assert project.undo()
    desk.session.update()
    assert (session.name, session.groups) == ("Mirror", "")


def test_an_edit_uses_what_the_project_has_since(desk: Desk) -> None:
    """Changed elsewhere after the session was last shown."""
    session = desk.session
    session.update()
    edit_ecg_groups(desk.gateway.project, desk.gateway.device, 0, 0, (7,), label="MCP")
    assert desk.session is session
    session.add_to_group(3)
    line = read_project_line(desk.gateway.device, 0)
    assert line is not None and line.groups == {7: (0,)}
    assert session.update().error  # one group only, as the project says
    session.allow_multiple_groups = True
    session.add_to_group(3)
    line = read_project_line(desk.gateway.device, 0)
    assert line is not None and line.groups == {3: (0,), 7: (0,)}


# --- a result that comes late ------------------------------------------------------------------


def test_a_result_for_the_old_address_is_not_the_new_one_s(desk: Desk) -> None:
    before = desk.session
    before.commission("program_groups")
    assert before.question is not None
    before.answer(before.question.number, True)
    desk.gateway.move()
    session, revision = desk.session, desk.gateway.project.revision
    assert session is not before and not session.update().busy
    with pytest.raises(ValueError, match="changed"):
        desk.queued[0].op.validate_device(desk.gateway.device)
    desk.run()
    state = session.update()
    assert state.scan is None and not state.needs_download
    assert desk.gateway.project.revision == revision


def test_a_result_is_saved_after_the_address_was_taken_back(desk: Desk) -> None:
    before = desk.session
    before.commission("program_groups")
    assert before.question is not None
    before.answer(before.question.number, True)
    desk.gateway.move()
    desk.session.update()
    assert desk.gateway.project.undo()
    revision = desk.gateway.project.revision
    desk.run()
    assert desk.gateway.project.revision > revision
    assert desk.session is not before


def test_another_project_gets_new_sessions(desk: Desk, tmp_path: Path) -> None:
    before = desk.session
    before.identify_by_itself("ecg", True)
    desk.tick()
    desk.run()
    before.commission("scan")
    (late,) = desk.queued
    desk.queued.clear()
    desk.gateway.project.new(tmp_path / "other.xknx")
    desk.sessions.identify_shown({before: None}, connected=True)
    desk.sessions.identify_shown({}, connected=True)
    assert not desk.queued
    with pytest.raises(ValueError, match="changed"):
        late.op.validate_device(late.device)
    late.ended()
    assert not desk.queued


def test_an_old_session_does_not_change_the_project(desk: Desk) -> None:
    before = desk.session
    before.update()
    desk.gateway.move()
    before.name = "Lamp"
    revision = desk.gateway.project.revision
    before.rename_lamp()
    assert before.update().error == S.TAKEOVER_DEVICE_CHANGED
    assert desk.gateway.project.revision == revision


# --- questions ---------------------------------------------------------------------------------


def _asked(desk: Desk, action: Any) -> int:
    session = desk.session
    session.commission(action)
    assert session.question is not None and not desk.queued
    assert session.question.action == action and session.question.text
    return session.question.number


def test_only_the_current_question_can_be_answered(desk: Desk) -> None:
    session = desk.session
    old = _asked(desk, "reset_evgs")
    new = _asked(desk, "delete_groups")
    session.answer(old, True)
    session.answer(old, False)
    assert not desk.queued and session.question is not None
    session.answer(new, False)
    session.answer(new, True)
    assert not desk.queued and session.question is None


@pytest.mark.parametrize("action", ["reset_evgs", "program_groups", "search_new"])
def test_a_question_warns_of_another_project_id(desk: Desk, action: Any) -> None:
    """The question before a search for new ones says it itself."""
    desk.scan()
    session = desk.session
    if action != "search_new":
        _asked(desk, action)
        assert session.question is not None and not session.question.warning
    desk.bus._tables[11, PID_PROJECT_DEVICE_ID] = (bytes(6), 6)
    desk.scan()
    _asked(desk, action)
    assert session.question is not None
    assert session.question.warning == (
        "" if action == "search_new" else S.GIRA_DALI_PROJECT_ID_MISMATCH
    )


def test_a_question_lapses_with_the_line_the_device_and_the_tab(desk: Desk) -> None:
    session = desk.session
    number = _asked(desk, "reset_evgs")
    session.choose_line(1)
    session.answer(number, True)
    session.choose_line(0)
    assert session.question is None and not desk.queued
    number = _asked(desk, "reset_evgs")
    desk.tick(shown=False)
    session.answer(number, True)
    assert session.question is None and not desk.queued
    number = _asked(desk, "reset_evgs")
    desk.gateway.move()
    session.answer(number, True)
    desk.session.answer(number, True)
    assert desk.session.question is None and not desk.queued


def test_a_question_waits_for_the_connection_and_the_gateway(desk: Desk) -> None:
    session = desk.session
    number = _asked(desk, "reset_evgs")
    desk.connected = False
    session.answer(number, True)
    assert not desk.queued and session.question is not None
    desk.connected = True
    session.switch("lamp", True)
    session.answer(number, True)
    assert len(desk.queued) == 1 and session.question is not None
    desk.run()
    session.answer(number, True)
    assert [q.text for q in desk.queued] == ["Reset ECGs"]


def test_a_question_is_answered_with_the_options_it_was_asked_for(desk: Desk) -> None:
    session = desk.session
    session.update()
    session.compatibility, session.adapt_brightness = True, False
    number = _asked(desk, "search_full")
    session.compatibility, session.adapt_brightness = False, True
    session.answer(number, True)
    desk.run()
    commands = [d for _, pid, d in desk.bus.writes if pid == PID_COMMISSIONING]
    assert bytes([1, 1, 0, 0]) in commands


@pytest.mark.parametrize("action", ["program_groups", "program_short_addresses"])
def test_other_project_data_than_asked_about_is_not_programmed(
    desk: Desk, action: str
) -> None:
    session = desk.session
    number = _asked(desk, action)
    save_ecg_name(desk.gateway.project, desk.gateway.device, 0, 0, "Lamp", label="MCP")
    edit_ecg_groups(desk.gateway.project, desk.gateway.device, 0, 0, (7,), label="MCP")
    desk.session.answer(number, True)
    assert not desk.queued and session.question is None
    assert session.update().error == S.TAKEOVER_DEVICE_CHANGED
    session.answer(_asked(desk, action), True)
    assert len(desk.queued) == 1 and not session.update().error


@pytest.mark.parametrize("action", ["program_groups", "reset_evgs"])
def test_a_question_about_anything_else_stays(desk: Desk, action: str) -> None:
    session = desk.session
    number = _asked(desk, action)
    save_ecg_name(desk.gateway.project, desk.gateway.device, 0, 0, "Lamp", label="MCP")
    if action == "reset_evgs":
        edit_ecg_groups(
            desk.gateway.project, desk.gateway.device, 0, 0, (7,), label="MCP"
        )
    desk.session.answer(number, True)
    assert len(desk.queued) == 1 and not session.update().error


# --- identifying by itself ---------------------------------------------------------------------


def _blinking(desk: Desk) -> GiraDaliSession:
    """Both functions are on: lamp 0 blinks and sensor 0 is identified."""
    session = desk.session
    session.identify_by_itself("ecg", True)
    session.identify_by_itself("sensor", True)
    desk.tick()
    desk.run()
    desk.tick()
    desk.run()
    assert desk.sent() == [(_BLINK, 0, True), (_SENSOR, 0, True)]
    desk.tick()
    assert not desk.queued
    return session


def test_identifying_moves_one_after_the_other(desk: Desk) -> None:
    session = _blinking(desk)
    session.choose("lamp", 5)
    session.choose("sensor", 6)
    desk.tick()
    desk.tick()
    assert [q.text for q in desk.queued] == [S.DALI_BLINK]
    queued = desk.run()
    # The connection knows what to stop when it closes.
    identifies = queued.op.identifies
    assert set(identifies.starts) == {("ecg", 0, 5)}
    assert identifies.stops == (("ecg", 0, 0),)
    desk.tick()
    desk.run()
    assert desk.sent() == [
        (_BLINK, 0, False),
        (_BLINK, 5, True),
        (_SENSOR, 0, False),
        (_SENSOR, 6, True),
    ]
    session.choose("lamp", None)
    desk.tick()
    desk.run()
    assert desk.sent() == [(_BLINK, 5, False)]


def test_part_of_a_number_is_not_identified(desk: Desk) -> None:
    session = _blinking(desk)
    session.choose("lamp", 1)
    session.choose("sensor", 1)
    desk.tick(typing="ecg")
    desk.run()
    assert [function for function, _, _ in desk.sent()] == [_SENSOR, _SENSOR]
    desk.tick(typing="ecg")
    assert not desk.queued
    session.choose("lamp", 12)
    desk.tick()
    desk.run()
    assert desk.sent() == [(_BLINK, 0, False), (_BLINK, 12, True)]


def test_hiding_stops_both_once_the_gateway_is_free(desk: Desk) -> None:
    session = _blinking(desk)
    session.commission("scan")
    desk.tick(shown=False)
    assert len(desk.queued) == 1 and not session.automatic
    desk.run()
    desk.bus.sent.clear()
    desk.tick(shown=False)
    queued = desk.run()
    assert queued.op.identifies.stops == (("ecg", 0, 0), ("sensor", 0, 0))
    assert desk.sent() == [(_BLINK, 0, False), (_SENSOR, 0, False)]
    desk.tick(shown=False)
    desk.tick()
    assert not desk.queued


@pytest.mark.parametrize("shown", [True, False])
def test_a_new_connection_does_not_start_it_again(desk: Desk, shown: bool) -> None:
    session = _blinking(desk)
    desk.connected = False
    desk.tick(shown=shown)
    desk.connected = True
    desk.tick(shown=False)
    desk.tick()
    assert not desk.queued and not session.automatic
    desk.connected = False
    session.identify_by_itself("ecg", True)
    desk.connected = True
    desk.tick()
    assert not desk.queued


def test_a_failure_is_not_repeated(desk: Desk) -> None:
    session = desk.session
    session.identify_by_itself("ecg", True)
    desk.tick()
    desk.end(OperationState.FAILED, "No answer")
    for _ in range(3):
        desk.tick()
        assert session.update().error == "No answer"
    assert not desk.queued
    # It may have arrived all the same.
    session.choose("lamp", 5)
    desk.tick()
    desk.run()
    assert desk.sent() == [(_BLINK, 0, False), (_BLINK, 5, True)]


@contextmanager
def _project_held(desk: Desk) -> Iterator[None]:
    """Another thread holds the project, as an export does."""
    lock = desk.gateway.project.io_lock
    with ThreadPoolExecutor(1) as thread:
        thread.submit(lock.acquire).result()
        try:
            yield
        finally:
            thread.submit(lock.release).result()


@pytest.mark.parametrize("shown", [True, False])
def test_the_stop_waits_while_the_project_is_held(desk: Desk, shown: bool) -> None:
    session = _blinking(desk)
    sessions = {session: None} if shown else {}
    with _project_held(desk):
        desk.sessions.identify_shown(sessions, connected=True)
    assert not desk.queued and session.automatic == {"ecg", "sensor"}
    desk.tick(shown=False)
    desk.run()
    assert desk.sent() == [(_BLINK, 0, False), (_SENSOR, 0, False)]


@pytest.mark.parametrize("shown", [True, False])
def test_a_device_with_another_address_gets_no_stop(desk: Desk, shown: bool) -> None:
    _blinking(desk)
    desk.gateway.move()
    desk.sessions.identify_shown(
        {desk.session: None} if shown else {}, connected=desk.connected
    )
    desk.tick()
    desk.tick(shown=False)
    assert not desk.queued


def test_an_application_without_sensors_identifies_none(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "supports_dali2_sensors", lambda _: False)
    session = desk.session
    session.identify_by_itself("sensor", True)
    session.identify("sensor", True)
    for action in ("search_sensors_new", "search_sensors_full", "reset_sensors"):
        session.commission(action)
    desk.tick()
    assert not desk.queued and session.question is None


# --- two user interfaces -----------------------------------------------------------------------


def test_two_user_interfaces_do_not_disturb_each_other(gateway: Gateway) -> None:
    first, second = Desk(gateway), Desk(gateway)
    first.scan()
    _blinking(first)
    second.session.choose("lamp", 5)
    number = _asked(second, "reset_evgs")
    second.tick(shown=False)
    second.tick()
    assert not second.queued
    assert first.session.numbers["lamp"] == 0
    assert second.session.update().scan is None
    first.session.commission("delete_groups")
    assert first.session.question is not None
    second.session.answer(first.session.question.number, True)
    second.session.answer(number, True)
    assert not second.queued
    # A search of one makes the scan of the other old.
    second.session.commission("search_new")
    second.run()
    assert first.session.update().outdated and not second.session.update().outdated
    first.tick()
    assert not first.queued  # its lamp goes on blinking
