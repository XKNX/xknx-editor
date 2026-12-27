"""The Siemens DALI MCP tools beside the tab: the same telegrams, the same operations queue and the
same refusals."""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._siemens_dali_window import Window, window
from editor_gui.plugins.project.tests.siemens_dali_window_support import (
    prepared,
    press,
    question,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP, OperationState
from xknxeditor.app.plugins.project.tests._siemens_dali_window import (
    CLASSIC,
    CLASSIC_TWIN,
    LEGACY,
    MODERN,
)
from xknxeditor.app.plugins.project.tests.siemens_dali_window_support import (
    ASKS,
    WRITES,
)
from xknxeditor.dali.connection import DaliCommissioningError

Open = Callable[[str], Window]
_TOOL = "connection_siemens_dali2_"
_CLASSIC = "connection_siemens_dali_scan"


@pytest.fixture
def opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Open]:
    contexts = []

    def show(app_id: str) -> Window:
        context = window(tmp_path, monkeypatch, app_id)
        shown = context.__enter__()
        contexts.append(context)
        return shown

    yield show
    for context in contexts:
        context.__exit__(None, None, None)


@asynccontextmanager
async def _client(shown: Window, folder: Path) -> AsyncIterator[Client[Any]]:
    """An MCP client of the editor, whose window goes on drawing meanwhile."""
    other = folder / "mcp"
    other.mkdir()
    ctx = dataclasses.replace(
        _build_ctx(other), api=shown.api, run_on_ui=shown.executor.run
    )

    async def draw() -> None:
        while True:
            shown.frame()
            await asyncio.sleep(0.001)

    drawing = asyncio.create_task(draw())
    try:
        async with Client(build_server(ctx)) as client:
            yield client
    finally:
        drawing.cancel()


async def _until(done: Callable[[], bool]) -> None:
    async with asyncio.timeout(20):
        while not done():
            await asyncio.sleep(0.001)


def _call(
    action: str, line: int, sensors: bool, random_address: int = 1
) -> tuple[str, dict[str, Any]]:
    """The tool, and its arguments, that does for the device 9 what the button does."""
    lamp = {"node_id": 3, "line": line, "address": 9}
    match action:
        case "read" | "discover":
            return _TOOL + action, {"node_id": 3, "line": line, "sensors": sensors}
        case "blink" | "stop" | "on" | "off":
            return _TOOL + "identify", lamp | {"sensors": sensors, "action": action}
        case "address":
            return _TOOL + action, lamp | {
                "sensors": sensors,
                "new_address": 12,
                "random_address": random_address,
            }
        case "status":
            return _TOOL + action, lamp
        case "level":
            return _TOOL + "set_level", lamp | {"level": 0}
        case "temperature":
            return _TOOL + "color_temperature", lamp | {"kelvin": 4000}
        case "read temperature":
            return _TOOL + "color_temperature", lamp
        case "rgbw":
            return _TOOL + action, lamp | {"channels": [0, 0, 0, 0]}
        case _:
            return _TOOL + "rgbw", lamp


_SAME = [
    *((MODERN, False, action) for action in WRITES),
    *((LEGACY, False, a) for a in WRITES[:8] if a != "blink"),
    *((app, True, a) for app in (MODERN, LEGACY) for a in ("discover", "address")),
    (MODERN, True, "blink"),
    *((app, True, "stop") for app in (MODERN, LEGACY)),
]


@pytest.mark.parametrize(("app", "sensors", "action"), _SAME)
@pytest.mark.parametrize("line", [0, 1])
async def test_a_tool_sends_the_same_as_the_button(
    opened: Open, tmp_path: Path, app: str, sensors: bool, action: str, line: int
) -> None:
    shown = prepared(opened(app), line=line, sensors=sensors)
    devices = shown.gateway.devices
    before = {key: dict(rows) for key, rows in devices.items()}
    press(shown, action)
    shown.finish()
    pressed, shown.gateway.sent = shown.gateway.sent, []
    after = {key: dict(rows) for key, rows in devices.items()}
    devices.update(before)
    async with _client(shown, tmp_path) as client:
        tool, args = _call(action, line, sensors, before[(line, sensors)][9])
        await _data(client, tool, **args)
    assert shown.gateway.sent == pressed
    assert bool(pressed) == (not action.startswith("read "))
    assert devices == after
    assert shown.last.origin == ORIGIN_MCP


@pytest.mark.parametrize("sensors", [False, True])
async def test_the_older_gateway_blinks_for_a_tool_until_the_tab_stops_it(
    opened: Open, tmp_path: Path, sensors: bool
) -> None:
    shown = prepared(opened(LEGACY), line=1, sensors=sensors)
    async with _client(shown, tmp_path) as client:
        tool, args = _call("blink", 1, sensors)
        blinking = asyncio.create_task(_data(client, tool, **args))
        await _until(lambda: bool(shown.gateway.sent))
        # The stop of another line is not for it.
        shown.choose(M.DALI_CHANNEL_N.format(n=1), M.DALI_CHANNEL)
        shown.scan_starts()
        assert not blinking.done() and len(shown.gateway.sent) == 1
        shown.operations.program_queue.cancel(3)
        shown.choose(M.DALI_CHANNEL_N.format(n=2), M.DALI_CHANNEL)
        press(shown, "stop")
        assert (await blinking)["action"] == "blink"
    last = (193, 0, 0) if sensors else (19, 0)
    assert len(shown.gateway.sent) == 2
    assert shown.gateway.commands[-1][4:8] == bytes(last).rjust(4, b"\x00")


@pytest.mark.parametrize("action", ["read", *WRITES])
async def test_a_tool_that_fails_tells_the_reason(
    opened: Open, tmp_path: Path, action: str
) -> None:
    shown = prepared(opened(MODERN))
    before = {key: dict(rows) for key, rows in shown.gateway.devices.items()}
    tool, args = _call(action, 0, False, before[(0, False)][9])
    async with _client(shown, tmp_path) as client:
        for error in (DaliCommissioningError("The gateway refused it"), TimeoutError()):
            shown.gateway.fail = error
            shown.gateway.fail_reads = action.startswith("read")
            with pytest.raises(ToolError, match=str(error) or "TimeoutError"):
                await _data(client, tool, **args)
            assert shown.gateway.fail is None
            assert shown.last.state is OperationState.FAILED
    assert shown.gateway.devices == before
    # The tab started nothing, so it shows no reason.
    assert not shown.shows("refused")


@pytest.mark.parametrize(
    ("app", "action"),
    [(MODERN, action) for action in WRITES] + [(LEGACY, a) for a in WRITES[:8]],
)
async def test_block_bus_writes_refuses_a_tool_with_the_reason(
    opened: Open, tmp_path: Path, app: str, action: str
) -> None:
    shown = opened(app)
    shown.connection.block_bus_writes = True
    async with _client(shown, tmp_path) as client:
        tool, args = _call(action, 0, False)
        # What was refused does not keep the next one from its turn.
        for _ in range(2):
            with pytest.raises(ToolError, match="Block Bus Writes is on"):
                await _data(client, tool, **args)
        assert not shown.sessions
        assert (await _data(client, _TOOL + "read", node_id=3))["available"]


@pytest.mark.parametrize("app", [MODERN, LEGACY, CLASSIC])
async def test_a_tool_sends_nothing_without_a_connection_or_an_address(
    opened: Open, tmp_path: Path, app: str
) -> None:
    shown = opened(app)
    calls = (
        [(_CLASSIC, {"node_id": 3})]
        if app == CLASSIC
        else [_call(a, 0, False) for a in ("read", "blink", "stop", "address")]
    )
    async with _client(shown, tmp_path) as client:
        for tool, args in calls:
            shown.connect()
            shown.first.individual_address = ""
            with pytest.raises(ToolError, match="no individual address"):
                await _data(client, tool, **args)
            shown.first.individual_address = "1.1.20"
            shown.disconnect()
            with pytest.raises(ToolError, match=r"(?i)connect"):
                await _data(client, tool, **args)
    assert not shown.sessions and not shown.operations.program_queue.history
    if app == LEGACY:
        # What could not start does not keep the line from blinking later.
        assert not shown.connection.siemens_dali2_identification._sessions  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("app", [MODERN, LEGACY, CLASSIC])
async def test_a_tool_canceled_in_the_editor_says_so(
    opened: Open, tmp_path: Path, app: str
) -> None:
    shown = opened(app)
    shown.gateway.hold = True
    tool, args = (
        (_CLASSIC, {"node_id": 3}) if app == CLASSIC else _call("blink", 0, False)
    )
    async with _client(shown, tmp_path) as client:
        for _ in range(2):
            requests = shown.gateway.requests
            call = asyncio.create_task(_data(client, tool, **args))
            await _until(lambda n=requests: shown.gateway.requests > n)
            shown.operations.program_queue.cancel_current()
            with pytest.raises(ToolError, match=M.OPERATION_CANCELED_BY_USER):
                await call


@pytest.mark.parametrize("app", [MODERN, LEGACY, CLASSIC])
@pytest.mark.parametrize("change", ["address", "project"])
async def test_a_waiting_tool_does_not_reach_a_changed_gateway(
    opened: Open, tmp_path: Path, app: str, change: str
) -> None:
    shown = opened(app)
    shown.gateway.hold = True

    def call(action: str, node_id: int) -> tuple[str, dict[str, Any]]:
        if app == CLASSIC:
            return _CLASSIC, {"node_id": node_id}
        tool, args = _call(action, 0, False)
        return tool, args | {"node_id": node_id}

    async with _client(shown, tmp_path) as client:
        tool, args = call("read", 4)
        first = asyncio.create_task(_data(client, tool, **args))
        await _until(lambda: shown.gateway.requests > 0)
        tool, args = call("blink", 3)
        waiting = asyncio.create_task(_data(client, tool, **args))
        await _until(lambda: shown.operations.program_queue.waiting_count == 1)
        if change == "address":
            shown.first.individual_address = "1.1.30"
        else:
            shown.project.new(tmp_path / "other.xknx")
        shown.gateway.hold = False
        await first
        with pytest.raises(ToolError, match="changed"):
            await waiting
    assert shown.sessions == ["1.1.21"] and not shown.gateway.sent


_BOTH = pytest.mark.parametrize("app", [MODERN, LEGACY])


async def _renumber(
    client: Client[Any], shown: Window, change: str, *, sensors: bool = False
) -> None:
    """The device 9 of the first line becomes 12 through a tool: its address is changed, or a
    discovery finds it there."""
    devices = shown.gateway.devices[(0, sensors)]
    tool, args = _call(change, 0, sensors, devices[9])
    if change == "discover":
        devices[12] = devices.pop(9)
    result = await _data(client, tool, **args)
    assert [d["short_address"] for d in result["devices"]] == [7, 12]


@_BOTH
@pytest.mark.parametrize("sensors", [False, True])
@pytest.mark.parametrize("change", ASKS)
async def test_the_tab_drops_its_list_when_a_tool_changed_the_addresses(
    opened: Open, tmp_path: Path, app: str, sensors: bool, change: str
) -> None:
    shown = prepared(opened(app), sensors=sensors)
    async with _client(shown, tmp_path) as client:
        # Reading changes no address.
        await _data(client, _TOOL + "read", node_id=3, sensors=sensors)
        shown.frame()
        assert shown.rects("9") and not shown.shows(M.SIEMENS_DALI2_OUTDATED)
        await _renumber(client, shown, change, sensors=sensors)
    shown.frame()
    assert shown.shows(M.SIEMENS_DALI2_OUTDATED) and not shown.rects("9")
    # Nothing can be sent to a device that was listed.
    assert not shown.rects(M.DALI_BLINK) and not shown.rects(f"{S.E64_APPLY}…")
    shown.scan()
    assert shown.rects("12") and not shown.shows(M.SIEMENS_DALI2_OUTDATED)


@pytest.mark.parametrize("change", ASKS)
async def test_the_other_lists_stay(opened: Open, tmp_path: Path, change: str) -> None:
    shown = opened(MODERN)
    shown.scan()
    shown.select(sensors=True)
    shown.scan()
    shown.select(line=1)
    shown.scan()
    shown.choose(M.E64_ECG, S.E64_DEVICE)
    shown.scan()
    async with _client(shown, tmp_path) as client:
        await _renumber(client, shown, change)
    shown.frame()
    assert shown.shows("300009")
    shown.choose(M.E64_INPUT_DEVICES, S.E64_DEVICE)
    assert shown.shows("400009")
    shown.choose(M.DALI_CHANNEL_N.format(n=1), M.DALI_CHANNEL)
    assert shown.shows("200009") and not shown.shows(M.SIEMENS_DALI2_OUTDATED)
    shown.choose(M.E64_ECG, S.E64_DEVICE)
    assert shown.shows(M.SIEMENS_DALI2_OUTDATED) and not shown.shows("100009")


@pytest.mark.parametrize("change", ASKS)
async def test_a_question_about_a_listed_device_goes_with_the_list(
    opened: Open, tmp_path: Path, change: str
) -> None:
    shown = prepared(opened(MODERN))
    press(shown, "address", None)
    assert question("address") in shown.texts
    async with _client(shown, tmp_path) as client:
        await _renumber(client, shown, change)
        shown.gateway.sent.clear()
    shown.frame(3)
    assert question("address") not in shown.texts
    assert not shown.rects(S.DALI_CONTINUE)
    assert shown.shows(M.SIEMENS_DALI2_OUTDATED) and not shown.gateway.sent
    # The tab can be used again.
    shown.scan()
    assert shown.rects("12")


async def test_the_question_before_a_scan_is_still_right_after_another_one(
    opened: Open, tmp_path: Path
) -> None:
    shown = prepared(opened(MODERN))
    press(shown, "discover", None)
    async with _client(shown, tmp_path) as client:
        await _renumber(client, shown, "discover")
        shown.gateway.sent.clear()
    shown.frame()
    assert question("discover") in shown.texts and not shown.rects("9")
    shown.click(S.DALI_CONTINUE)
    shown.finish()
    assert shown.gateway.commands == [bytes((0, 17, 0))]
    assert shown.rects("12") and not shown.shows(M.SIEMENS_DALI2_OUTDATED)


@asynccontextmanager
async def _busy(client: Client[Any], shown: Window) -> AsyncIterator[asyncio.Task[Any]]:
    """The other gateway is being read until ``hold`` ends, so what is asked for now waits."""
    shown.gateway.hold = True
    requests = shown.gateway.requests
    reading = asyncio.create_task(_data(client, _TOOL + "read", node_id=4))
    await _until(lambda: shown.gateway.requests > requests)
    yield reading


_ADDRESSED = [
    *((MODERN, a) for a in WRITES if a != "discover"),
    *((LEGACY, a) for a in WRITES[1:8]),
]


@pytest.mark.parametrize(("app", "action"), _ADDRESSED)
async def test_an_action_of_the_tab_that_waited_for_new_addresses_is_refused(
    opened: Open, tmp_path: Path, app: str, action: str
) -> None:
    shown = prepared(opened(app))
    devices = shown.gateway.devices[(0, False)]
    async with _client(shown, tmp_path) as client, _busy(client, shown) as other:
        renumbering = asyncio.create_task(_data(client, _TOOL + "discover", node_id=3))
        await _until(lambda: shown.operations.program_queue.waiting_count == 1)
        press(shown, action)
        assert shown.operations.program_queue.waiting_count == 2
        devices[12] = devices.pop(9)
        shown.gateway.hold = False
        await other
        await renumbering
    shown.finish()
    assert shown.last.state is OperationState.FAILED
    assert shown.gateway.commands == [bytes((0, 17, 0))]
    # Told once, and the list is gone.
    assert shown.texts.count(M.SIEMENS_DALI2_OUTDATED) == 1
    assert not shown.rects("9")
    if app == LEGACY:
        assert not shown.connection.siemens_dali2_identification._sessions  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize(("app", "action"), _ADDRESSED)
async def test_a_tool_that_waited_for_new_addresses_is_refused(
    opened: Open, tmp_path: Path, app: str, action: str
) -> None:
    shown = prepared(opened(app))
    async with _client(shown, tmp_path) as client, _busy(client, shown) as other:
        press(shown, "discover")
        tool, args = _call(action, 0, False, 0x100009)
        waiting = asyncio.create_task(_data(client, tool, **args))
        await _until(lambda: shown.operations.program_queue.waiting_count == 2)
        shown.gateway.hold = False
        await other
        with pytest.raises(ToolError, match=M.SIEMENS_DALI2_OUTDATED):
            await waiting
        assert shown.gateway.commands == [bytes((0, 17, 0))]
        # Asked again, it is for the addresses of now.
        if action != "blink":
            await _data(client, tool, **args)
            assert len(shown.gateway.commands) > 1 or action.startswith("read ")


@_BOTH
async def test_reading_is_not_refused_after_new_addresses(
    opened: Open, tmp_path: Path, app: str
) -> None:
    shown = opened(app)
    shown.gateway.hold = True
    async with _client(shown, tmp_path) as client:
        calls = [
            asyncio.create_task(_data(client, _TOOL + action, node_id=3))
            for action in ("discover", "discover", "read")
        ]
        await _until(lambda: shown.operations.program_queue.waiting_count == 2)
        shown.gateway.hold = False
        for result in await asyncio.gather(*calls):
            assert result["available"]


@_BOTH
@pytest.mark.parametrize("change", ASKS)
async def test_the_tools_say_to_ask_the_user(
    opened: Open, tmp_path: Path, app: str, change: str
) -> None:
    async with _client(opened(app), tmp_path) as client:
        tools = {
            tool.name: tool.description or "" for tool in await client.list_tools()
        }
    assert "get the user's consent" in " ".join(tools[_TOOL + change].split())


@pytest.mark.parametrize("line", [0, 1])
async def test_the_classic_tool_reads_what_the_tab_shows(
    opened: Open, tmp_path: Path, line: int
) -> None:
    shown = opened(CLASSIC_TWIN)
    shown.select(line=line)
    shown.scan()
    async with _client(shown, tmp_path) as client:
        result = await _data(client, _CLASSIC, node_id=3, line=line)
        assert result["line"] == line
        for ecg in result["ecgs"]:
            random = ecg["random_address"]
            assert shown.shows(random if isinstance(random, str) else f"{random:06X}")
        assert [e["short_address"] for e in result["ecgs"]] == [7, 9]
        shown.gateway.fail, shown.gateway.fail_reads = ValueError("Incomplete"), True
        with pytest.raises(ToolError, match="Incomplete"):
            await _data(client, _CLASSIC, node_id=3, line=line)
    assert not shown.gateway.sent
