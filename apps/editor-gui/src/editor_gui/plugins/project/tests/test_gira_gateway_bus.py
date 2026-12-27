"""What the Gira gateway window sends to the gateway, and what it makes of the outcome."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import gira_gateway as ui
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState
from xknxeditor.dali.gira_gateway_model import (
    COMMISSIONING_COMPLETE,
    GiraGatewayEcg,
    GiraGatewaySceneValue,
    read_ecgs,
)

from .gira_dali_clicks_support import _queued_plugin
from .gira_gateway_window import GatewayWindow, scanned
from .gira_gateway_window import gateway_window as gateway_window

SCAN = M.SIEMENS_DALI_SCAN_BUS.removesuffix("…")
SEARCH = M.GIRA_DALI_SEARCH_FULL.removesuffix("…")
ADDRESSES = M.GIRA_DALI_PROGRAM_SHORT_ADDRESSES.removesuffix("…")
GROUPS = M.DALI_PROGRAM_GROUPS.removesuffix("…")
CLEAR = M.GIRA_DALI_DELETE_GROUPS.removesuffix("…")
RESET = M.GIRA_DALI_RESET_EVGS.removesuffix("…")
SCENES = M.DALI_PROGRAM_SCENES.removesuffix("…")
SYNC_SCENE = S.GIRA_DALI_SYNC_TO_PROJECT + "###sync-scene"
IDENTIFY = M.GIRA_DALI_IDENTIFY + "###test-identify5"
EFFECT_START = S.E64_START + "###effect_start"

# The question of each action that writes, and the command it sends.
WRITES = {
    SEARCH: (S.GIRA_DALI_CONFIRM_SEARCH_FULL, "search"),
    ADDRESSES: (S.GIRA_GATEWAY_CONFIRM_ADDRESSES, "program"),
    GROUPS: (S.DALI_CONFIRM_GROUPS, "program"),
    CLEAR: (S.GIRA_DALI_CONFIRM_DELETE_GROUPS, "clear_groups"),
    RESET: (S.GIRA_DALI_CONFIRM_RESET_EVGS, "reset"),
    SCENES: (S.DALI_CONFIRM_SCENES, "write_scene"),
}


def programmed(window: GatewayWindow) -> bool:
    return window.values[COMMISSIONING_COMPLETE] == "1"


def confirm(window: GatewayWindow, button: str) -> None:
    window.do(button, S.DALI_CONTINUE)
    if button == CLEAR:
        window.do(S.BTN_NO)


@pytest.fixture(autouse=True)
def _bus_section(window: GatewayWindow) -> None:
    window.section = "bus"


# --- nothing without its button and its question -----------------------------------------------


@pytest.mark.parametrize("button", WRITES)
async def test_an_action_that_writes_asks_first(
    window: GatewayWindow, button: str
) -> None:
    question, command = WRITES[button]
    before = window.values
    window.do(button)
    assert question in window.messages
    window.do(S.DALI_CANCEL)
    assert question not in window.messages
    assert S.DALI_CONTINUE not in window.buttons
    assert not window.queued
    confirm(window, button)
    assert not window.gateway.sent
    assert await window.execute()
    assert [sent[0] for sent in window.gateway.sent] == [command]
    assert window.values == before
    window.frame()
    assert programmed(window) == (button in (ADDRESSES, GROUPS, CLEAR, RESET))


async def test_programming_sends_the_configured_ecgs(window: GatewayWindow) -> None:
    configured = read_ecgs(window.values)[:3]
    for button in (ADDRESSES, GROUPS):
        confirm(window, button)
        await window.execute()
        ((name, ecgs),) = window.gateway.sent
        assert (name, tuple(ecgs)) == ("program", configured)
        window.gateway.sent.clear()
        window.frame()


async def test_programming_a_scene_sends_the_one_chosen(window: GatewayWindow) -> None:
    window.inputs = {S.DALI_SCENE: 2}
    confirm(window, SCENES)
    await window.execute()
    ((name, number, entries),) = window.gateway.sent
    assert (name, number) == ("write_scene", 2)
    assert [(e.channel, e.brightness) for e in entries] == [(1, 100), (35, 100)]


@pytest.mark.parametrize("answer", [S.BTN_YES, S.BTN_NO, S.BTN_CANCEL])
async def test_clear_groups_also_asks_about_the_names(
    window: GatewayWindow, answer: str
) -> None:
    window.do(CLEAR, S.DALI_CONTINUE)
    assert not window.queued
    assert S.GIRA_GATEWAY_DELETE_NAMES_CONFIRM in window.messages
    window.do(answer)
    if answer == S.BTN_CANCEL:
        assert not window.queued and not programmed(window)
        return
    before = window.values
    await window.execute()
    window.frame()
    ecgs = read_ecgs(window.values)[:4]
    assert not any(e.assigned for e in ecgs)
    kept = ["Lamp 1", "Lamp 2", "Lamp 3", "Lamp 4"]
    assert [e.name for e in ecgs] == (kept if answer == S.BTN_NO else [""] * 4)
    assert [e.long_address for e in ecgs] == [0x111111, 0x222222, 0x333333, 0x444444]
    assert window.project.undo()
    assert window.values == before


async def test_reset_forgets_the_addresses_in_one_undo_step(
    window: GatewayWindow,
) -> None:
    before, history = window.values, window.steps
    confirm(window, RESET)
    await window.execute()
    window.frame()
    ecgs = read_ecgs(window.values)[:4]
    assert not any(e.assigned or e.long_address or e.found_type for e in ecgs)
    assert window.steps == history + 1
    window.project.undo()
    assert window.values == before


def test_what_the_window_draws_sends_nothing(window: GatewayWindow) -> None:
    for section in ("", "offline", "scenes", "effects", "bus"):
        for _ in range(3):
            window.frame(section=section)
    assert not window.queued


# --- without a connection, and Block Bus Writes ------------------------------------------------


def test_without_a_connection_nothing_is_sent_and_the_window_says_so(
    window: GatewayWindow,
) -> None:
    window.frame()
    buttons = list(window.buttons)
    assert SCAN in buttons and IDENTIFY in buttons and EFFECT_START in buttons
    for button in dict.fromkeys(buttons):
        if button in (S.GIRA_GATEWAY_RESET, "Help") or "…" in button:
            continue
        window.frame(button, connected=False)
        assert not window.clicked, button
        assert S.GIRA_DALI_CONNECT_FIRST in window.messages
    # A question that is still open cannot be answered either.
    window.do(RESET)
    window.frame(S.DALI_CONTINUE, connected=False)
    assert not window.clicked and not window.queued


def test_block_bus_writes_sends_nothing_and_the_window_says_why(
    window: GatewayWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection: Any = ConnectionService()
    connection.set_logger(Logger(LogService(), "connection"))
    connection._xknx = object()
    connection.block_bus_writes = True
    started: list[Any] = []

    def run_async(coro: Any) -> None:
        coro.close()
        started.append(coro)

    monkeypatch.setattr(connection, "run_async", run_async)
    plugin = _queued_plugin(window.project, connection)
    window.panel = ui.GiraGatewayPanel(plugin._run_gira_dali, window.project)
    for button in (*WRITES, IDENTIFY, M.DALI_SWITCH_ON, S.E64_START):
        if button in WRITES:
            confirm(window, button)
        else:
            window.do(button)
        assert any("Block Bus Writes" in text for text in window.messages), button
        window.panel._state(window.device).error = ""
    assert not started and not programmed(window)
    # Reading stays possible.
    window.do(SCAN)
    assert len(started) == 1


# --- failed, refused and canceled --------------------------------------------------------------


@pytest.mark.parametrize("button", WRITES)
@pytest.mark.parametrize("outcome", ["failed", "canceled", "refused", "removed"])
async def test_an_action_that_did_not_finish_is_shown_and_marks_nothing(
    window: GatewayWindow, button: str, outcome: str
) -> None:
    before = window.values
    confirm(window, button)
    command = WRITES[button][1]
    message = {
        "failed": "Gateway offline",
        "canceled": M.OPERATION_CANCELED,
        "refused": "Writing is not allowed",
        "removed": M.OPERATION_CANCELED_BY_USER,
    }[outcome]
    if outcome == "failed":
        window.gateway.failures[command] = OSError(message)
        await window.execute()
    elif outcome == "canceled":
        window.gateway.failures[command] = asyncio.CancelledError()
        await window.execute()
    elif outcome == "refused":
        window.end(OperationState.FAILED, message)
    else:
        window.end(OperationState.CANCELED, message)
    window.frame()
    assert message in window.messages
    assert window.values == before
    # The next one works, and the message is gone.
    window.gateway.failures.clear()
    window.do(SCAN)
    assert message not in window.messages
    assert len(window.queued) == 1


async def test_only_one_operation_at_a_time(window: GatewayWindow) -> None:
    window.do(S.GIRA_GATEWAY_DELETE_NAMES, section="offline")
    window.do(SCAN, section="bus")
    for click in (SCAN, SEARCH, IDENTIFY, M.DALI_SWITCH_ON, S.E64_START, S.BTN_YES):
        window.frame(click)
        assert not window.clicked, click
    await window.execute()
    window.do(IDENTIFY)


# --- a result that comes late ------------------------------------------------------------------


@pytest.mark.parametrize("change", ["device", "address", "project"])
async def test_another_gateway_gets_neither_the_result_nor_the_edit(
    window: GatewayWindow, change: str
) -> None:
    confirm(window, RESET)
    first, node = window.device, window.node
    if change == "device":
        window.node = window.other
    elif change == "address":
        assert window.project.set_device_individual_address(
            node, first.individual_address, "1.1.77"
        )
    else:
        window.project.new(window.folder / "other.xknx")
        # The same node id is another gateway there.
        window.node = window._add_gateway()
        assert window.node == node
    before = window.values
    await window.execute()
    window.frame()
    window.frame()
    assert window.values == before
    assert not window.panel._state(window.device).error
    if change == "device":
        # The gateway it was for gets it.
        window.node = node
        window.frame()
        assert programmed(window)


async def test_a_scan_is_shown_only_for_its_gateway(window: GatewayWindow) -> None:
    window.gateway.results["scan"] = scanned(GiraGatewayEcg(5, long_address=0xABCDEF))
    window.do(SCAN)
    node, window.node = window.node, window.other
    assert not await window.execute()
    window.frame()
    assert "ABCDEF" not in window.messages
    assert S.GIRA_DALI_SYNC_TO_PROJECT not in window.buttons
    window.node = node
    window.frame()
    assert "ABCDEF" in window.messages


@pytest.mark.parametrize("button", [ADDRESSES, SCAN, M.GIRA_DALI_LEARN_SCENE])
async def test_a_result_is_not_stored_in_a_changed_configuration(
    window: GatewayWindow, button: str
) -> None:
    learned = GiraGatewaySceneValue(1, 20, 3500, False, False)
    single = GiraGatewaySceneValue(35, 30, 3500, False, False)
    window.gateway.results = {
        "scan": scanned(GiraGatewayEcg(5, long_address=0xABCDEF)),
        "read_scene": (learned, single),
    }
    if button == ADDRESSES:
        confirm(window, button)
    else:
        window.do(button)
    ui.edit_configuration(
        window.project, window.device, action="channel", number=1, name="Changed"
    )
    before = window.values
    await window.execute()
    window.frame()
    if button == SCAN:
        window.do(S.GIRA_DALI_SYNC_TO_PROJECT)
    elif button != ADDRESSES:
        window.do(SYNC_SCENE)
    assert window.values == before
    assert any("Project configuration changed" in text for text in window.messages)


async def test_a_learned_scene_is_stored_in_one_step(window: GatewayWindow) -> None:
    before, history = window.values, window.steps
    window.gateway.results["read_scene"] = (
        GiraGatewaySceneValue(1, 20, 3500, False, False),
        GiraGatewaySceneValue(35, 30, 900, False, False),
    )
    window.inputs = {S.DALI_SCENE: 2}
    window.do(M.GIRA_DALI_LEARN_SCENE)
    await window.execute()
    window.frame()
    assert "1: 20, 3500 K" in window.messages
    assert f"35: 30, {M.E64_KEEP_COLOR}" in window.messages
    assert window.values == before
    window.do(SYNC_SCENE)
    assert [e.brightness for e in ui.read_scene(window.values, 2)] == [20, 30]
    assert [e.brightness for e in ui.read_scene(window.values, 1)] == [100, 100]
    assert window.steps == history + 1
    window.project.undo()
    assert window.values == before


# --- the test session --------------------------------------------------------------------------


async def _until(condition: Any) -> None:
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


async def test_a_session_takes_tests_and_stops(window: GatewayWindow) -> None:
    # Without a session an effect is not started: nothing would stop it.
    window.do(EFFECT_START)
    assert "Start the test session first" in window.messages
    assert not window.queued

    window.inputs = {M.E64_ECG: "2, 3"}
    window.do(M.DALI_SWITCH_ON)
    session = ui.selection_test(window.project, window.device)
    assert session is not None
    running = asyncio.create_task(window.execute())
    await _until(lambda: window.gateway.sent)
    assert window.gateway.sent == [("selected", (2, 3))]
    window.inputs = {}
    # A programming has to wait for the end of the session.
    window.frame(GROUPS)
    assert not window.clicked
    window.do(EFFECT_START)
    assert not window.queued
    await _until(lambda: ("effect", 1) in window.gateway.sent)
    window.frame()
    window.do(M.DALI_STOP)
    assert await running
    window.frame()
    assert session.finished
    assert window.panel._state(window.device).error == ""
    window.do(IDENTIFY)


async def test_a_test_the_session_did_not_get_to_is_shown_as_canceled(
    window: GatewayWindow,
) -> None:
    window.do(S.E64_START)
    window.do(IDENTIFY)
    session = ui.selection_test(window.project, window.device)
    assert session is not None
    session.stop()
    await window.execute()
    window.frame()
    assert M.OPERATION_CANCELED in window.messages
    assert not any(sent[0] == "identify" for sent in window.gateway.sent)
    window.do(IDENTIFY)
    assert len(window.queued) == 1


async def test_a_session_that_never_started_says_why(window: GatewayWindow) -> None:
    window.do(S.E64_START)
    window.end(OperationState.FAILED, "The device does not answer")
    window.frame()
    assert "The device does not answer" in window.messages
    window.do(S.E64_START)
    assert "The device does not answer" not in window.messages


def test_numbers_that_are_no_ecgs_start_nothing(window: GatewayWindow) -> None:
    for numbers in ("two", "0", "65", "2, 2"):
        window.inputs = {M.E64_ECG: numbers}
        window.do(M.DALI_SWITCH_ON)
        assert window.panel._state(window.device).error in window.messages
    assert not window.queued


def test_a_gateway_removed_meanwhile_does_not_block_the_window(
    window: GatewayWindow,
) -> None:
    plugin = _queued_plugin(window.project, SimpleNamespace())
    ended: list[bool] = []
    device = window.device
    window.project.remove_device(device.node_id)
    plugin._run_gira_dali(device, None, "", lambda: ended.append(True), True)
    assert ended == [True]


# --- tests of ECGs, groups, scenes and effects -------------------------------------------------

_ON, _OFF, _READ = M.DALI_SWITCH_ON, M.DALI_SWITCH_OFF, S.GIRA_DALI_READ_LIVE_STATE


@pytest.mark.parametrize(
    ("button", "command"),
    [
        (IDENTIFY, ("identify", (2,))),
        (S.GIRA_DALI_EMERGENCY_IDENT + "###test-emergency_identify5", None),
        (_ON + "###test-switch1", ("switch", 2, True)),
        (_OFF + "###test-switch0", ("switch", 2, False)),
        (M.E64_BRIGHTNESS + "###test-brightness87", ("brightness", 2, 87)),
        (
            M.E64_COLOR_TEMPERATURE + "###test-colour0",
            ("colour_temperature", 2, 3900),
        ),
        (_READ + "###test-status0", ("read_status", 2)),
        (_READ + " (K)###test-read_colour0", ("read_colour_temperature", 2)),
        (_ON + "###group_switch1", ("switch_group", 4, True)),
        (_OFF + "###group_switch0", ("switch_group", 4, False)),
        (M.E64_BRIGHTNESS + "###group_brightness87", ("group_brightness", 4, 87)),
        (
            M.E64_COLOR_TEMPERATURE + "###group_colour0",
            ("group_colour_temperature", 4, 3900),
        ),
        (_READ + "###group_read_brightness0", ("group_brightness", 4)),
        (_READ + " (K)###group_read_colour0", ("read_colour_temperature", 4)),
        (M.DALI_STOP + "###group_dim0", ("relative_dim", 4)),
        (M.E64_CALL_SCENE, ("recall_scene", 2)),
        (M.DALI_STOP + "###effect_stop", ("effect", 1)),
        # The last step is the stop step, always number 16 on the gateway.
        (M.GIRA_GATEWAY_STEP + "###effect_step", ("effect_step", 1, 16)),
        (S.GIRA_GATEWAY_ACCELERATION + "###effect_speed", ("effect_speed", 1, 7)),
        (_READ + "###effect_status", ("effect_status", 1)),
    ],
)
async def test_a_test_button_sends_its_own_command(
    window: GatewayWindow, button: str, command: tuple[Any, ...] | None
) -> None:
    before = window.values
    window.inputs = {
        M.E64_ECG: 2,
        M.DALI_CHANNEL: 4,
        M.E64_BRIGHTNESS: 87,
        M.E64_COLOR_TEMPERATURE: 3900,
        S.DALI_SCENE: 2,
        M.GIRA_GATEWAY_STEP: 3,
        S.GIRA_GATEWAY_ACCELERATION: 7,
    }
    window.do(button)
    await window.execute()
    assert window.gateway.sent == [command or ("identify", (2,))]
    window.frame()
    assert window.values == before
    assert not window.panel._state(window.device).error


def test_dimming_needs_a_session_that_stops_it(window: GatewayWindow) -> None:
    for button in (
        S.GIRA_DALI_DIM_UP + "###group_dim9",
        S.GIRA_DALI_DIM_DOWN + "###group_dim1",
    ):
        window.do(button)
        assert "Start the test session first" in window.messages
    assert not window.queued


async def test_a_value_read_is_shown(window: GatewayWindow) -> None:
    window.gateway.results["read_colour_temperature"] = 4321
    window.do(_READ + " (K)###test-read_colour0")
    await window.execute()
    window.frame()
    assert "4321" in window.messages
