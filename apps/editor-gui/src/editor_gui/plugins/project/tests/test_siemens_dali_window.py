"""The DALI (Siemens) tab: each action reaches the lamp, line and gateway shown and nothing else,
and what did not work is told."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.program_queue import OperationState
from editor_gui.plugins.project.strings import S
from xknxeditor.dali.connection import DaliCommissioningError

from ._siemens_dali_window import (
    CLASSIC,
    CLASSIC_TWIN,
    LEGACY,
    MODERN,
    MODERN_SINGLE,
    Window,
    window,
)

Open = Callable[[str], Window]
GATEWAY = "1.1.20"


@pytest.fixture
def opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Open]:
    """Opens the tab of a gateway with an application; once per test."""
    contexts = []

    def show(app_id: str) -> Window:
        context = window(tmp_path, monkeypatch, app_id)
        shown = context.__enter__()
        contexts.append(context)
        return shown

    yield show
    for context in contexts:
        context.__exit__(None, None, None)


def frame(*data: int) -> bytes:
    """The gateway command that sends ``data`` on the DALI line, without its flags."""
    return bytes(data).rjust(4, b"\x00")


def frames(shown: Window) -> list[bytes]:
    """What was sent on the DALI line."""
    return [data[4:8] for data in shown.gateway.commands if data[1] == 65]


# The actions that ask first.
ASKS = ("discover", "address")


def press(shown: Window, action: str, answer: str | None = S.DALI_CONTINUE) -> None:
    """Press the button of an action, and ``answer`` its question if it asks one; the fields
    keep what they hold."""
    _press(shown, action)
    if answer is not None and shown.rects(answer):
        shown.click(answer)


def _press(shown: Window, action: str) -> None:
    if action == "read":
        shown.click(M.E64_BUS_ACTIONS["read"], index=0)
    elif action == "level":
        shown.click(S.E64_TEST, index=0)
    elif action == "address":
        shown.click(f"{S.E64_APPLY}…")
    elif action.startswith("read "):
        shown.click(M.E64_BUS_ACTIONS["read"], action.removeprefix("read "))
    elif action in ("temperature", "rgbw"):
        shown.click(S.E64_TEST, action)
    else:
        shown.click(
            {
                "discover": f"{M.DALI_SCAN}…",
                "blink": M.DALI_BLINK,
                "stop": M.DALI_STOP,
                "on": M.DALI_SWITCH_ON,
                "off": M.DALI_SWITCH_OFF,
                "status": M.E64_STATUS,
            }[action]
        )


# Every action that writes, with 9 selected and 12 as the new short address.
WRITES = (
    "discover",
    "blink",
    "stop",
    "on",
    "off",
    "status",
    "level",
    "address",
    "read temperature",
    "temperature",
    "read rgbw",
    "rgbw",
)


def prepared(
    shown: Window, *, line: int = 0, sensors: bool = False, address: int = 9
) -> Window:
    """The inventory is read, and a device of it and a new address are chosen."""
    shown.select(line=line, sensors=sensors)
    shown.scan()
    shown.click(str(address))
    shown.type("12", M.E64_SHORT_ADDRESS)
    shown.gateway.sent.clear()
    return shown


# What the newer gateways get for the device 9.
_MODERN = {
    "blink": (0, 96, 16, 9, 0, 20),
    "stop": (0, 96, 17, 9, 0),
    "on": (0, 96, 16, 9, 1, 20),
    "off": (0, 96, 16, 9, 2, 20),
    "temperature": (0, 96, 6, 9, 0, 250),
    "rgbw": (0, 96, 2, 9, 0, 0, 0, 0),
}
# The commands that switch off a lamp, and end the identification of the sensors.
_LAMP_OFF, _SENSORS_END = frame(19, 0), frame(193, 0, 0)


@pytest.mark.parametrize(
    ("app", "line"), [(MODERN, 0), (MODERN, 1), (MODERN_SINGLE, 0)]
)
@pytest.mark.parametrize("action", [*_MODERN])
def test_newer_gateway_gets_the_action_for_the_lamp_shown(
    opened: Open, app: str, line: int, action: str
) -> None:
    shown = prepared(opened(app), line=line)
    press(shown, action)
    shown.finish()
    assert shown.gateway.sent == [(GATEWAY, line, bytes(_MODERN[action]))]
    assert shown.last.state is OperationState.FINISHED
    # The gateway goes on with its own polling.
    assert shown.gateway.polling == {0: 1, 1: 1}


@pytest.mark.parametrize("line", [0, 1])
@pytest.mark.parametrize(
    ("action", "data"),
    [
        ("blink", (0, 96, 18, 9, 0, 20)),
        ("stop", (0, 96, 17, 9, 0)),
        ("on", (0, 96, 18, 9, 1, 20)),
        ("off", (0, 96, 18, 9, 2, 20)),
    ],
)
def test_newer_gateway_gets_the_action_for_the_sensor_shown(
    opened: Open, line: int, action: str, data: tuple[int, ...]
) -> None:
    shown = prepared(opened(MODERN), line=line, sensors=True)
    # Lamps only.
    assert not shown.rects(M.E64_STATUS) and not shown.rects(S.E64_TEST)
    press(shown, action)
    shown.finish()
    assert shown.gateway.sent == [(GATEWAY, line, bytes(data))]


@pytest.mark.parametrize("line", [0, 1])
@pytest.mark.parametrize(
    ("sensors", "action", "sent"),
    [
        (False, "on", [frame(19, 5)]),
        (False, "off", [_LAMP_OFF]),
        (False, "stop", [_LAMP_OFF]),
        (True, "stop", [_SENSORS_END]),
    ],
)
def test_older_gateway_gets_the_action_for_the_device_shown(
    opened: Open, line: int, sensors: bool, action: str, sent: list[bytes]
) -> None:
    shown = prepared(opened(LEGACY), line=line, sensors=sensors)
    press(shown, action)
    shown.finish()
    assert frames(shown) == sent == [d[4:8] for d in shown.gateway.commands]
    assert {(a, n) for a, n, _ in shown.gateway.sent} == {(GATEWAY, line)}
    assert shown.gateway.polling == {0: 1, 1: 1}


def test_older_gateway_offers_only_what_it_can(opened: Open) -> None:
    shown = prepared(opened(LEGACY))
    assert shown.rects(M.DALI_SWITCH_ON) and shown.rects(M.E64_STATUS)
    # Its color commands are not known.
    assert not shown.rects("RGBW (0..255)")
    shown.choose(M.E64_INPUT_DEVICES, S.E64_DEVICE)
    shown.scan()
    assert shown.rects(M.DALI_BLINK)
    assert not shown.rects(M.DALI_SWITCH_ON) and not shown.rects(M.DALI_SWITCH_OFF)


@pytest.mark.parametrize("line", [0, 1])
@pytest.mark.parametrize(
    ("sensors", "first", "last"),
    [
        (False, frame(19, 5), _LAMP_OFF),
        (True, frame(19, 254, 0), _SENSORS_END),
    ],
)
@pytest.mark.parametrize("end", ["stop", "duration", "cancel"])
def test_older_gateway_blinks_until_it_is_ended(
    opened: Open, line: int, sensors: bool, first: bytes, last: bytes, end: str
) -> None:
    shown = prepared(opened(LEGACY), line=line, sensors=sensors)
    if end == "duration":
        shown.type("0.05", f"{S.E64_DURATION} (s)")
    press(shown, "blink")
    if end != "duration":
        shown.wait_until(lambda: bool(shown.gateway.sent))
        shown.frame()
        if end == "stop":
            shown.click(M.DALI_STOP, index=0)
        else:
            shown.operations.program_queue.cancel_current()
    shown.finish()
    assert frames(shown) == [first, last]
    assert {(a, n) for a, n, _ in shown.gateway.sent} == {(GATEWAY, line)}
    assert shown.shows(M.OPERATION_CANCELED_BY_USER) == (end == "cancel")
    # Another one can start.
    press(shown, "stop")
    shown.finish()
    assert frames(shown) == [first, last, last]


@pytest.mark.parametrize("app", [MODERN, LEGACY])
@pytest.mark.parametrize("line", [0, 1])
def test_lamp_status_and_level(opened: Open, app: str, line: int) -> None:
    shown = prepared(opened(app), line=line)
    shown.gateway.lamp_status, shown.gateway.level = 2, 99
    press(shown, "status")
    shown.finish()
    status, level = frame(19, 144), frame(19, 160)
    assert frames(shown) == [status, level]
    result = f"{M.E64_STATUS}: 0x02   {M.E64_BRIGHTNESS}: 99"
    assert shown.shows(result) and shown.shows(f"{S.E64_ERRORS}: {S.E64_LAMPS}")
    # The values belong to that lamp.
    shown.click("7")
    assert not shown.shows(result)
    shown.click("9")
    shown.type("200", f"{M.E64_BRIGHTNESS} (DALI 0..254)")
    shown.gateway.lamp_status, shown.gateway.level = 0, 180
    press(shown, "level")
    shown.finish()
    assert frames(shown)[2:] == [frame(18, 200), status, level]
    # What the lamp has, not what was asked for.
    assert shown.shows(f"{M.E64_STATUS}: 0x00   {M.E64_BRIGHTNESS}: 180")
    assert not shown.shows(S.E64_ERRORS)
    assert {(a, n) for a, n, _ in shown.gateway.sent} == {(GATEWAY, line)}


@pytest.mark.parametrize("line", [0, 1])
def test_colors_are_read_and_set_for_the_lamp_shown(opened: Open, line: int) -> None:
    shown = prepared(opened(MODERN), line=line)
    press(shown, "read temperature")
    shown.finish()
    press(shown, "read rgbw")
    shown.finish()
    assert not shown.gateway.sent
    assert shown.shows(f"{M.E64_STATUS}: 4000 K")
    assert shown.shows(f"{M.E64_STATUS}: 12, 34, 56, 78")
    shown.click("7")
    assert not shown.shows("4000 K") and not shown.shows("12, 34")
    shown.type("2700", f"{M.E64_COLOR_TEMPERATURE} (K)")
    press(shown, "temperature")
    shown.finish()
    shown.type("5", "RGBW (0..255)")
    press(shown, "rgbw")
    shown.finish()
    assert shown.gateway.sent == [
        (GATEWAY, line, bytes((0, 96, 6, 7, *(1_000_000 // 2700).to_bytes(2, "big")))),
        (GATEWAY, line, bytes((0, 96, 2, 7, 5, 0, 0, 0))),
    ]


@pytest.mark.parametrize("app", [MODERN, LEGACY])
@pytest.mark.parametrize("line", [0, 1])
@pytest.mark.parametrize("sensors", [False, True])
def test_scan_and_new_address_reach_the_line_shown(
    opened: Open, app: str, line: int, sensors: bool
) -> None:
    shown = prepared(opened(app), line=line, sensors=sensors)
    before = {key: dict(rows) for key, rows in shown.gateway.devices.items()}
    random = before[(line, sensors)][9]
    scan = bytes((0, 33 if sensors else 17, 0))
    press(shown, "discover")
    shown.finish()
    assert shown.gateway.sent == [(GATEWAY, line, scan)]

    shown.gateway.sent.clear()
    press(shown, "address")
    shown.finish()
    high, middle, low = random.to_bytes(3, "big")
    moved = (
        [
            frame(193, 48, 255),
            frame(19, 254, 20),
            frame(193, 1, 255),
            frame(193, 5, high),
            frame(193, 6, middle),
            frame(193, 7, low),
            frame(193, 8, 12),
            frame(193, 0, 0),
        ]
        if sensors
        else [
            frame(163, 255),
            frame(19, 128),
            frame(165, 0),
            frame(177, high),
            frame(179, middle),
            frame(181, low),
            frame(183, 25),
            frame(161, 0),
        ]
    )
    assert frames(shown) == moved
    # Checked with a fresh scan before and after.
    assert shown.gateway.commands[0] == shown.gateway.commands[-1] == scan
    assert {(a, n) for a, n, _ in shown.gateway.sent} == {(GATEWAY, line)}
    before[(line, sensors)] = {7: before[(line, sensors)][7], 12: random}
    assert shown.gateway.devices == before
    # The device moved stays the selected one.
    assert shown.rects("12") and not shown.rects("9")
    shown.gateway.sent.clear()
    press(shown, "stop")
    shown.finish()
    if app == MODERN:
        assert shown.gateway.commands == [bytes((0, 96, 17, 12, 0))]
    elif not sensors:
        assert frames(shown) == [frame(25, 0)]


def test_a_moved_device_does_not_take_the_place_of_another_one_selected(
    opened: Open,
) -> None:
    shown = prepared(opened(MODERN))
    shown.gateway.hold = True
    requests = shown.gateway.requests
    press(shown, "address")
    shown.wait_until(lambda: shown.gateway.requests > requests)
    shown.click("7")
    shown.gateway.hold = False
    shown.finish()
    assert shown.rects("12")
    shown.gateway.sent.clear()
    press(shown, "blink")
    shown.finish()
    assert shown.gateway.commands == [bytes((0, 96, 16, 7, 0, 20))]


def test_another_device_at_the_old_address_is_not_moved(opened: Open) -> None:
    shown = prepared(opened(MODERN))
    shown.gateway.devices[(0, False)][9] = 0x123456
    press(shown, "address")
    shown.finish()
    assert shown.gateway.commands == [bytes((0, 17, 0))]
    assert shown.shows("identity changed")
    assert shown.last.state is OperationState.FAILED


@pytest.mark.parametrize(
    ("field", "value", "action", "reason"),
    [
        (S.E64_ADDRESS, "64", "blink", "between 0 and 63"),
        (S.E64_ADDRESS, "-1", "status", "between 0 and 63"),
        (M.E64_SHORT_ADDRESS, "64", "address", "Invalid DALI-2 target"),
        (M.E64_SHORT_ADDRESS, "9", "address", "Invalid DALI-2 target"),
        # Not in the inventory, so its identity is unknown.
        (S.E64_ADDRESS, "20", "address", "Invalid DALI-2 target"),
        (f"{M.E64_BRIGHTNESS} (DALI 0..254)", "255", "level", "between 0 and 254"),
        (f"{M.E64_COLOR_TEMPERATURE} (K)", "999", "temperature", "between 1000"),
        ("RGBW (0..255)", "256", "rgbw", "between 0 and 255"),
    ],
)
def test_a_value_out_of_range_is_refused_with_the_reason(
    opened: Open, field: str, value: str, action: str, reason: str
) -> None:
    shown = prepared(opened(MODERN))
    shown.type(value, field)
    history = len(shown.operations.program_queue.history)
    press(shown, action)
    shown.finish()
    assert shown.shows(reason)
    assert not shown.gateway.sent
    assert len(shown.operations.program_queue.history) == history


@pytest.mark.parametrize("duration", ["0", "301"])
def test_an_older_gateway_does_not_blink_for_an_impossible_time(
    opened: Open, duration: str
) -> None:
    shown = prepared(opened(LEGACY))
    shown.type(duration, f"{S.E64_DURATION} (s)")
    press(shown, "blink")
    shown.finish()
    assert shown.shows("between 0 and 300 seconds") and not shown.gateway.sent


# --- what did not work -------------------------------------------------------------------------


def values_shown(shown: Window) -> bool:
    return any(
        shown.shows(text)
        for text in (f"{M.E64_STATUS}: 0x", f"{M.E64_STATUS}: 4000", "12, 34, 56, 78")
    )


@pytest.mark.parametrize("action", ["read", *WRITES])
@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (DaliCommissioningError("The gateway refused it"), "The gateway refused it"),
        # No answer in time; Python gives it no text.
        (TimeoutError(), "TimeoutError"),
        (ConnectionError("The connection was lost"), "The connection was lost"),
    ],
)
def test_a_failed_action_is_told_and_does_not_count(
    opened: Open, action: str, error: Exception, reason: str
) -> None:
    shown = prepared(opened(MODERN))
    before = {key: dict(rows) for key, rows in shown.gateway.devices.items()}
    if action not in ("read", "discover"):
        # What the lamp had before the action may not be true after it.
        for earlier in ("status", "read temperature", "read rgbw"):
            press(shown, earlier)
            shown.finish()
        assert values_shown(shown)
    shown.gateway.fail = error
    shown.gateway.fail_reads = action == "read" or action.startswith("read ")
    press(shown, action)
    shown.finish()
    assert shown.gateway.fail is None
    assert shown.shows(reason)
    assert shown.last.state is OperationState.FAILED
    if action in ("read temperature", "read rgbw"):
        # Reading one color changes nothing about the lamp's other values.
        assert not shown.shows(
            "4000 K" if action == "read temperature" else "12, 34, 56, 78"
        )
    else:
        assert not values_shown(shown)
    assert shown.gateway.devices == before
    if action in ASKS:
        # The gateway may have given other addresses before it failed.
        assert shown.shows(M.SIEMENS_DALI2_OUTDATED) and not shown.rects("9")
        shown.scan()
    # The inventory read before stays, and nothing was moved.
    assert not shown.shows(M.SIEMENS_DALI2_OUTDATED)
    assert shown.rects("7") and shown.rects("9") and not shown.rects("12")
    # The next one works, and the reason goes.
    press(shown, "status")
    shown.finish()
    assert values_shown(shown) and not shown.shows(reason)


@pytest.mark.parametrize("app", [MODERN, LEGACY])
@pytest.mark.parametrize("action", ["read", "discover", "status", "on", "address"])
def test_a_canceled_action_is_told_and_does_not_count(
    opened: Open, app: str, action: str
) -> None:
    shown = prepared(opened(app))
    shown.gateway.hold = True
    requests = shown.gateway.requests
    press(shown, action)
    shown.wait_until(lambda: shown.gateway.requests > requests)
    shown.operations.program_queue.cancel_current()
    shown.wait_until(lambda: shown.gateway_is_free)
    shown.gateway.hold = False
    shown.finish()
    assert shown.last.state is OperationState.CANCELED
    assert shown.shows(M.OPERATION_CANCELED_BY_USER)
    assert not values_shown(shown)
    assert bool(shown.rects("9")) == (action not in ASKS)
    if action in ASKS:
        assert shown.shows(M.SIEMENS_DALI2_OUTDATED)
        shown.scan()
    press(shown, "status")
    shown.finish()
    assert values_shown(shown) and not shown.shows(M.OPERATION_CANCELED_BY_USER)


def test_an_action_canceled_while_it_waits_is_told(opened: Open) -> None:
    shown = prepared(opened(MODERN))
    shown.gateway.hold = True
    press(shown, "status")
    shown.show(shown.second)
    press(shown, "discover")
    assert shown.operations.program_queue.waiting_count == 1
    shown.operations.program_queue.cancel(shown.second.node_id)
    shown.frame(2)
    assert shown.shows(M.OPERATION_CANCELED_BY_USER)
    shown.gateway.hold = False
    shown.finish()
    assert {address for address, _, _ in shown.gateway.sent} == {GATEWAY}


@pytest.mark.parametrize(
    ("app", "action"),
    [(MODERN, action) for action in WRITES] + [(LEGACY, a) for a in WRITES[:8]],
)
def test_block_bus_writes_sends_nothing_and_says_why(
    opened: Open, app: str, action: str
) -> None:
    shown = prepared(opened(app))
    shown.connection.block_bus_writes = True
    sessions, requests = len(shown.sessions), shown.gateway.requests
    press(shown, action)
    shown.finish()
    assert shown.shows("Block Bus Writes is on")
    assert not shown.gateway.sent
    assert (len(shown.sessions), shown.gateway.requests) == (sessions, requests)
    # Reading what the gateway holds is still possible.
    shown.scan()
    assert shown.last.state is OperationState.FINISHED
    assert not shown.shows("Block Bus Writes is on")


@pytest.mark.parametrize("app", [MODERN, LEGACY])
def test_without_a_connection_nothing_is_sent_and_the_tab_says_why(
    opened: Open, app: str
) -> None:
    shown = prepared(opened(app))
    sessions, history = len(shown.sessions), shown.operations.program_queue.history
    shown.disconnect()
    shown.frame()
    assert shown.shows(S.SIEMENS_DALI_CONNECT_FIRST)
    for action in ("read", *(WRITES if app == MODERN else WRITES[:8])):
        press(shown, action)
    shown.finish()
    assert len(shown.sessions) == sessions and not shown.gateway.sent
    assert shown.operations.program_queue.history == history
    # What was read stays to be looked at.
    assert shown.rects("9")


def test_a_connection_lost_while_the_action_waits(opened: Open) -> None:
    shown = prepared(opened(MODERN))
    shown.gateway.hold = True
    press(shown, "status")
    shown.show(shown.second)
    press(shown, "discover")
    shown.disconnect()
    shown.gateway.hold = False
    shown.finish()
    assert shown.shows(M.SCRIPT_NOT_CONNECTED)
    assert shown.sessions[-1] == GATEWAY


# --- the questions before addresses change ------------------------------------------------------


def question(action: str) -> str:
    if action == "discover":
        return S.SIEMENS_DALI2_CONFIRM_SCAN
    return S.SIEMENS_DALI2_CONFIRM_ADDRESS.format(old=9, new=12)


@pytest.mark.parametrize("app", [MODERN, LEGACY])
@pytest.mark.parametrize("sensors", [False, True])
@pytest.mark.parametrize("action", ASKS)
def test_an_action_that_changes_addresses_asks_first(
    opened: Open, app: str, sensors: bool, action: str
) -> None:
    shown = prepared(opened(app), line=1, sensors=sensors)
    history = len(shown.operations.program_queue.history)
    requests = shown.gateway.requests
    for answer in (S.DALI_CANCEL, S.DALI_CONTINUE):
        press(shown, action, None)
        assert question(action) in shown.texts
        shown.frame(5)
        assert shown.gateway.requests == requests
        assert len(shown.operations.program_queue.history) == history
        shown.click(answer)
        shown.finish()
        assert question(action) not in shown.texts
        # A No sends nothing and keeps the list; a Yes does it once.
        done = answer == S.DALI_CONTINUE
        assert bool(shown.gateway.sent) == done
        assert len(shown.operations.program_queue.history) == history + done
        assert shown.rects("9") or done
    assert shown.last.state is OperationState.FINISHED
    assert {(a, n) for a, n, _ in shown.gateway.sent} == {(GATEWAY, 1)}


@pytest.mark.parametrize("app", [MODERN, LEGACY])
def test_no_other_action_asks(opened: Open, app: str) -> None:
    shown = prepared(opened(app))
    for action in ("read", *(WRITES if app == MODERN else WRITES[:8])):
        if action in ("blink", *ASKS):
            continue
        press(shown, action, None)
        assert not shown.rects(S.DALI_CONTINUE)
        shown.finish()
        assert shown.last.state is OperationState.FINISHED
    press(shown, "blink", None)
    assert not shown.rects(S.DALI_CONTINUE)
    if app == LEGACY:
        shown.click(M.DALI_STOP, index=0)
    shown.finish()


def test_an_impossible_address_is_refused_without_a_question(opened: Open) -> None:
    shown = prepared(opened(MODERN))
    shown.type("9", M.E64_SHORT_ADDRESS)
    press(shown, "address", None)
    assert not shown.rects(S.DALI_CONTINUE)
    assert shown.shows("Invalid DALI-2 target")


@pytest.mark.parametrize("action", ASKS)
def test_a_yes_does_nothing_once_the_connection_is_lost(
    opened: Open, action: str
) -> None:
    shown = prepared(opened(MODERN))
    press(shown, action, None)
    shown.disconnect()
    shown.frame()
    shown.click(S.DALI_CONTINUE)
    shown.finish()
    assert question(action) in shown.texts and not shown.gateway.sent
    shown.click(S.DALI_CANCEL)
    assert question(action) not in shown.texts and shown.rects("9")


# --- something else chosen meanwhile -----------------------------------------------------------


@pytest.mark.parametrize("app", [MODERN, LEGACY])
def test_while_an_action_runs_neither_the_line_nor_another_action_can_be_chosen(
    opened: Open, app: str
) -> None:
    shown = prepared(opened(app))
    shown.gateway.hold = True
    requests = shown.gateway.requests
    press(shown, "status")
    shown.wait_until(lambda: shown.gateway.requests > requests)
    shown.click(M.DALI_CHANNEL)
    assert not shown.rects(M.DALI_CHANNEL_N.format(n=2))
    shown.click(S.E64_DEVICE)
    assert not shown.rects(M.E64_INPUT_DEVICES)
    for action in ("read", *WRITES[:8]):
        press(shown, action)
    assert shown.operations.program_queue.waiting_count == 0
    # Another row can be looked at; the result stays with the lamp asked for.
    shown.click("7")
    shown.gateway.hold = False
    shown.finish()
    assert not values_shown(shown)
    shown.click("9")
    assert values_shown(shown)
    assert frames(shown) == [frame(19, 144), frame(19, 160)]


def test_each_line_keeps_its_own_inventory_and_no_reason_of_the_other(
    opened: Open,
) -> None:
    shown = prepared(opened(MODERN))
    shown.gateway.fail = DaliCommissioningError("The gateway refused it")
    press(shown, "blink")
    shown.finish()
    shown.choose(M.DALI_CHANNEL_N.format(n=2), M.DALI_CHANNEL)
    assert shown.shows(S.SIEMENS_DALI2_NO_SCAN)
    assert not shown.rects("9") and not shown.shows("The gateway refused it")
    shown.scan()
    assert shown.shows("300009")
    shown.choose(M.E64_INPUT_DEVICES, S.E64_DEVICE)
    assert shown.shows(S.SIEMENS_DALI2_NO_SCAN)
    shown.choose(M.DALI_CHANNEL_N.format(n=1), M.DALI_CHANNEL)
    shown.choose(M.E64_ECG, S.E64_DEVICE)
    assert shown.shows("100009") and not shown.shows("300009")


@pytest.mark.parametrize("app", [MODERN, LEGACY, CLASSIC])
def test_a_result_belongs_to_the_gateway_asked(opened: Open, app: str) -> None:
    shown = opened(app)
    shown.gateway.hold = True
    shown.click(
        M.SIEMENS_DALI_SCAN_BUS if app == CLASSIC else M.E64_BUS_ACTIONS["read"]
    )
    shown.show(shown.second)
    shown.gateway.hold = False
    shown.finish()
    assert not shown.shows("100009")
    shown.show(shown.first)
    assert shown.shows("100009") and shown.sessions == [GATEWAY]


@pytest.mark.parametrize("app", [MODERN, LEGACY, CLASSIC])
def test_a_result_does_not_reach_another_project(
    opened: Open, tmp_path: Path, app: str
) -> None:
    shown = opened(app)
    shown.gateway.hold = True
    shown.click(
        M.SIEMENS_DALI_SCAN_BUS if app == CLASSIC else M.E64_BUS_ACTIONS["read"]
    )
    shown.project.new(tmp_path / "other.xknx")
    shown.gateway.hold = False
    shown.finish()
    assert not shown.shows("100009")
    shown.scan()
    assert shown.shows("100009")


@pytest.mark.parametrize("change", ["project", "address", "application", "deleted"])
@pytest.mark.parametrize("app", [MODERN, LEGACY])
def test_a_waiting_action_does_not_reach_a_changed_gateway(
    opened: Open, tmp_path: Path, app: str, change: str
) -> None:
    shown = prepared(opened(app))
    shown.show(shown.second)
    shown.gateway.hold = True
    shown.scan_starts()
    shown.show(shown.first)
    press(shown, "off")
    assert shown.operations.program_queue.waiting_count == 1
    if change == "project":
        shown.project.new(tmp_path / "other.xknx")
    elif change == "address":
        shown.first.individual_address = "1.1.30"
    elif change == "application":
        shown.first.app.id = MODERN_SINGLE
    else:
        del shown.devices[shown.first.node_id]
    shown.gateway.hold = False
    shown.finish()
    assert not shown.gateway.sent
    assert shown.last.state is OperationState.FAILED
    assert shown.sessions == [GATEWAY, "1.1.21"]


@pytest.mark.parametrize("app", [MODERN, CLASSIC])
def test_a_gateway_deleted_before_the_click_does_not_stay_busy(
    opened: Open, app: str
) -> None:
    shown = opened(app)
    del shown.devices[shown.first.node_id]
    shown.scan()
    assert not shown.sessions
    # An undo brings it back.
    shown.devices[shown.first.node_id] = shown.first
    shown.scan()
    assert shown.shows("100009")


# --- the classic gateways ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("app", "line"), [(CLASSIC, 0), (CLASSIC_TWIN, 0), (CLASSIC_TWIN, 1)]
)
def test_classic_scan_lists_the_lamps_of_the_line_and_writes_nothing(
    opened: Open, app: str, line: int
) -> None:
    shown = opened(app)
    # Reading is possible with it.
    shown.connection.block_bus_writes = True
    assert shown.shows(S.SIEMENS_DALI_NO_SCAN)
    assert bool(shown.rects(M.DALI_CHANNEL)) == (app == CLASSIC_TWIN)
    shown.select(line=line)
    shown.scan()
    base = 0x300000 if line else 0x100000
    row = ["1", "9", "LED", f"{base + 9:06X}", "85", "-"]
    assert shown.texts[-6:] == row
    assert shown.shows(S.SIEMENS_DALI_PRESENT_COUNT(2).format(count=2, line=line + 1))
    assert shown.sessions == [GATEWAY] and not shown.gateway.sent
    if app == CLASSIC_TWIN:
        # The other line has not been read.
        shown.choose(M.DALI_CHANNEL_N.format(n=2 - line), M.DALI_CHANNEL)
        assert shown.shows(S.SIEMENS_DALI_NO_SCAN) and not shown.shows(row[3])


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (ValueError("Incomplete table"), "Incomplete table"),
        (TimeoutError(), "TimeoutError"),
        (ConnectionError("The connection was lost"), "The connection was lost"),
    ],
)
def test_classic_scan_that_fails_is_told(
    opened: Open, error: Exception, reason: str
) -> None:
    shown = opened(CLASSIC_TWIN)
    shown.gateway.fail, shown.gateway.fail_reads = error, True
    shown.scan()
    assert shown.shows(reason) and shown.shows(S.SIEMENS_DALI_NO_SCAN)
    shown.choose(M.DALI_CHANNEL_N.format(n=2), M.DALI_CHANNEL)
    assert not shown.shows(reason)
    shown.scan()
    assert shown.shows("300009")


def test_classic_scan_canceled_is_told(opened: Open) -> None:
    shown = opened(CLASSIC_TWIN)
    shown.gateway.hold = True
    shown.click(M.SIEMENS_DALI_SCAN_BUS)
    shown.wait_until(lambda: shown.gateway.requests > 0)
    # A second click starts nothing, and the line stays.
    shown.click(M.SIEMENS_DALI_SCAN_BUS)
    shown.click(M.DALI_CHANNEL)
    assert not shown.rects(M.DALI_CHANNEL_N.format(n=2))
    assert shown.operations.program_queue.waiting_count == 0
    shown.operations.program_queue.cancel_current()
    shown.finish()
    assert shown.shows(M.OPERATION_CANCELED_BY_USER)
    assert shown.shows(S.SIEMENS_DALI_NO_SCAN)


def test_classic_gateway_without_a_connection_keeps_what_was_read(opened: Open) -> None:
    shown = opened(CLASSIC)
    shown.scan()
    shown.disconnect()
    shown.frame()
    shown.click(M.SIEMENS_DALI_SCAN_BUS)
    shown.finish()
    assert shown.shows(S.SIEMENS_DALI_CONNECT_FIRST) and shown.shows("100009")
    assert shown.sessions == [GATEWAY]
    assert len(shown.operations.program_queue.history) == 1


def test_classic_scan_that_lost_its_connection_says_so(opened: Open) -> None:
    shown = opened(CLASSIC)
    shown.gateway.hold = True
    shown.gateway.fail_reads = True
    shown.gateway.fail = ConnectionError("The connection was lost")
    shown.click(M.SIEMENS_DALI_SCAN_BUS)
    shown.disconnect()
    shown.gateway.hold = False
    shown.finish()
    assert shown.shows(S.SIEMENS_DALI_CONNECT_FIRST)
    assert shown.shows("The connection was lost")
