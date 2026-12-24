"""An MCP client switches a device's programming LED through the editor's operations queue."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from concurrent.futures import Future
from pathlib import Path
from typing import Any, cast

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui import programming_led
from editor_gui import settings as app_settings
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.connection.plugin import ConnectionPlugin
from editor_gui.plugins.connection.tests.led_bus import no_pauses
from editor_gui.plugins.mcp.context import McpContext
from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.project.program_queue import ORIGIN_MCP
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.test_programming_led import LedEditor

_FIRST, _SECOND = "1.1.30", "1.1.31"
_WAIT = 20.0


class _McpEditor(LedEditor):
    def call(self, tool: str, **arguments: Any) -> Any:
        """The tool, called from another thread as by the server."""
        context = McpContext(
            api=self.api,
            run_on_ui=lambda fn, **_: self.main.run(fn, timeout=_WAIT),
            connection_plugin=self.plugin,
            monitor=cast(Any, None),
            keyring=cast(Any, None),
            log=Logger(self.log, "mcp"),
        )
        result: Future[Any] = Future()

        async def call() -> Any:
            async with Client(build_server(context)) as client:
                return (await client.call_tool(tool, arguments)).data

        def run() -> None:
            try:
                result.set_result(asyncio.run(call()))
            except BaseException as exc:
                result.set_exception(exc)

        threading.Thread(target=run, daemon=True).start()
        self.until(result.done)
        return result.result()

    def switch_led(self, on: bool, **device: Any) -> Any:
        return self.call("connection_switch_programming_led", on=on, **device)


@pytest.fixture(name="editor")
def _editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_McpEditor]:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    no_pauses(monkeypatch)
    monkeypatch.setattr(programming_led, "STOP_TIMEOUT", 0.4)
    monkeypatch.setattr(programming_led, "_SCAN_SECONDS", 0.05)
    editor = _McpEditor(tmp_path, monkeypatch)
    editor.api.catalog = CatalogService(tmp_path / "tools.xknxcatalog")
    editor.plugin = cast(Any, ConnectionPlugin(editor.api))
    yield editor
    editor.end()


def test_on_and_off_and_the_status_tells(editor: _McpEditor) -> None:
    assert editor.call("connection_status")["programming_led"] is None
    result = editor.switch_led(True, device_address=_FIRST)
    assert result["status"] == "on" and result["node_id"] == editor.first.node_id
    assert editor.leds.lit == [_FIRST]
    status = editor.call("connection_status")["programming_led"]
    assert 590 <= status.pop("seconds_left") <= 600
    assert status == {
        "node_id": editor.first.node_id,
        "address": _FIRST,
        "name": editor.first.name,
        "unconfirmed": False,
    }
    # Another device's: the one before goes off.
    editor.switch_led(True, node_id=editor.second.node_id)
    assert editor.leds.lit == [_SECOND]
    # Off for one that is not on leaves the other alone.
    assert editor.switch_led(False, device_address=_FIRST)["status"] == "off"
    assert editor.leds.lit == [_SECOND]
    result = editor.switch_led(False, device_address=_SECOND)
    assert result["status"] == "off" and result["programming_led"] is None
    assert editor.leds.lit == []
    history = editor.operations.program_queue.history
    assert [item.origin for item in history] == [ORIGIN_MCP] * 3


def test_refused_with_the_reason(editor: _McpEditor) -> None:
    assert editor.connection.begin_operation("program", _SECOND)
    with pytest.raises(ToolError, match=S.PROGRAMMING_LED_BUS_BUSY):
        editor.switch_led(True, device_address=_FIRST)
    editor.connection.end_operation()
    editor.connection.block_bus_writes = True
    with pytest.raises(ToolError, match="Block Bus Writes"):
        editor.switch_led(True, device_address=_FIRST)
    assert not editor.leds.events


def test_an_unconfirmed_led_is_an_error_and_stays_in_the_status(
    editor: _McpEditor,
) -> None:
    editor.switch_led(True, device_address=_FIRST)
    editor.at_first.stuck = True
    with pytest.raises(ToolError, match="did not switch off"):
        editor.switch_led(False, device_address=_FIRST)
    assert editor.call("connection_status")["programming_led"]["unconfirmed"]
    editor.at_first.stuck = False
    editor.switch_led(False, device_address=_FIRST)
    assert editor.call("connection_status")["programming_led"] is None


def test_without_the_operations_queue(editor: _McpEditor) -> None:
    """A headless server."""
    editor.api.queue_action = None
    editor.api.operations = None
    assert editor.switch_led(True, device_address=_FIRST)["status"] == "on"
    assert editor.leds.lit == [_FIRST]
    assert editor.switch_led(False, device_address=_FIRST)["status"] == "off"
    assert editor.leds.lit == []
