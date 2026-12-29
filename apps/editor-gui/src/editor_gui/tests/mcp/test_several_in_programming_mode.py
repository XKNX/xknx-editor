"""An operation that finds several devices in programming mode names them: in the Operations
panel, over MCP and, without the names given to them, in the bug report."""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.operations_support import _devices
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from fastmcp import Client
from fastmcp.exceptions import ToolError
from xknx.telegram import IndividualAddress

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.tests.mcp.server_support import _build_project_plugin
from xknxeditor.app.plugins.project.program_queue import QueueItem
from xknxeditor.download.errors import (
    PartialDownloadError,
    SeveralDevicesInProgrammingMode,
    SeveralDevicesToAddress,
)

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_ASSIGN = "connection_assign_individual_address"
_WHAT_TO_DO = "End the programming mode of the others, then start the operation again."


class _Editor:
    """The editor with its real operations queue, whose operations end with ``error``."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ctx: Any = _build_ctx(tmp_path)
        self.project = self.ctx.api.project
        self.plugin: ProjectPlugin = _build_project_plugin(self.ctx.api)
        self.error: Exception = RuntimeError()
        queue = self.plugin.program_queue
        monkeypatch.setattr(queue, "_start", self._start)
        monkeypatch.setattr(
            self.ctx.api, "queue_program", self.plugin.operations.enqueue_program
        )
        monkeypatch.setattr(
            type(self.ctx.api.connection), "can_reach_bus", lambda _: True
        )

    def _start(self, _item: QueueItem) -> Future[Any]:
        ended: Future[Any] = Future()
        ended.set_exception(self.error)
        return ended

    def answered(self, *addresses: str) -> None:
        self.error = SeveralDevicesToAddress(IndividualAddress(a) for a in addresses)

    async def refused(self, client: Client, node_id: int) -> str:
        """The error of an assignment; the Operations panel shows the same."""
        with pytest.raises(ToolError) as error:
            await client.call_tool(_ASSIGN, {"node_id": node_id})
        entry = (await _data(client, "connection_operations"))["history"][0]
        assert (entry["state"], entry["message"]) == ("failed", str(error.value))
        return entry["message"]


async def test_the_devices_are_named_with_their_rooms(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = _Editor(tmp_path, monkeypatch)
    project = editor.project
    async with Client(build_server(editor.ctx)) as client:
        first, second = await _devices(client, tmp_path, "1.1.5", "1.1.6")
        for node_id, name in (first, "Dimmer {left}"), (second, "Sensor"):
            await _data(client, "project_rename_device", node_id=node_id, name=name)
        house = project.create_space(None, "Building", "Villa Miller")
        room = project.create_space(house, "Room", "Kids Room")
        project.set_device_space(first, room)

        editor.answered("15.15.255", "1.1.6", "1.1.5", "1.1.9", "15.15.255")
        assert await editor.refused(client, first) == (
            "More than one device is in programming mode: 1.1.5 Dimmer {left} "
            "(Villa Miller / Kids Room), 1.1.6 Sensor, 1.1.9, several new devices "
            f"(15.15.255). {_WHAT_TO_DO}"
        )
        editor.answered("1.1.6", "1.1.6", "15.15.255")
        assert await editor.refused(client, first) == (
            "More than one device is in programming mode: several devices with the address "
            f"1.1.6 Sensor, a new device (15.15.255). {_WHAT_TO_DO}"
        )
        # Also as the cause of what an unload left behind.
        cause = SeveralDevicesInProgrammingMode(
            [IndividualAddress("1.1.5"), IndividualAddress("1.1.6")]
        )
        editor.error = PartialDownloadError("x")
        editor.error.__cause__ = cause
        assert "1.1.5 Dimmer {left} (Villa Miller / Kids Room), 1.1.6 Sensor" in (
            await editor.refused(client, first)
        )
        # What the message names is not in the link of the bug report.
        item = editor.plugin.program_queue.history[0]
        url = editor.plugin.operations.problem_report(item).url
        (text,) = parse_qs(urlsplit(url).query)["what-happened"]
        assert "1.1.5 " in text
        for name in "Dimmer", "Sensor", "Villa", "Miller", "Kids":
            assert name not in text


async def test_only_new_devices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor = _Editor(tmp_path, monkeypatch)
    async with Client(build_server(editor.ctx)) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        editor.answered("15.15.255", "15.15.255")
        message = await editor.refused(client, node_id)
        assert "several new devices (15.15.255)" in message
        assert message.count("15.15.255") == 1


async def test_a_project_opened_meanwhile_names_no_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its device at the address is another one than that of the project the operation is of."""
    editor = _Editor(tmp_path, monkeypatch)
    queue = editor.plugin.program_queue
    async with Client(build_server(editor.ctx)) as client:
        (node_id,) = await _devices(client, tmp_path, "1.1.5")
        await _data(client, "project_rename_device", node_id=node_id, name="Dimmer")
        ended: Future[Any] = Future()
        monkeypatch.setattr(queue, "_start", lambda _item: ended)
        item = QueueItem(node_id=node_id, address="1.1.5", name="Dimmer", scope=None)
        queue.enqueue(item)
        item.generation -= 1
        editor.answered("1.1.5", "1.1.6")
        ended.set_exception(editor.error)
        assert item.message is not None
        assert ": 1.1.5, 1.1.6. " in item.message


async def test_a_project_that_cannot_be_read_does_not_hold_the_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The names are left out then; the operation ends, and the next one starts."""
    editor = _Editor(tmp_path, monkeypatch)
    queue = editor.plugin.program_queue
    async with Client(build_server(editor.ctx)) as client:
        first, second = await _devices(client, tmp_path, "1.1.5", "1.1.6")
        await _data(client, "project_rename_device", node_id=first, name="Dimmer")

        def locked() -> None:
            raise OSError("locked")

        monkeypatch.setattr(editor.project, "get_space_tree", locked)
        running: list[Future[Any]] = []

        def start(_item: QueueItem) -> Future[Any]:
            running.append(Future())
            return running[-1]

        monkeypatch.setattr(queue, "_start", start)
        items = [
            QueueItem(node_id=node_id, address=address, name=address, scope=None)
            for node_id, address in ((first, "1.1.5"), (second, "1.1.6"))
        ]
        for item in items:
            item.generation = editor.project.download_generation
            queue.enqueue(item)
        editor.answered("1.1.5", "1.1.6")
        running[0].set_exception(editor.error)

        assert queue.history == [items[0]]
        assert items[0].message == (
            f"More than one device is in programming mode: 1.1.5, 1.1.6. {_WHAT_TO_DO}"
        )
        assert queue.current is items[1]
        assert len(running) == 2
