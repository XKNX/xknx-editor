"""What an MCP client learns when the device at the address has another serial number: the download
it waits for ends, and after a Yes a new one goes on. With a real project and a simulated device."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.operations_support import _devices
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.tests.mcp.server_support import _build_project_plugin
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import SerialNumberDeclined, SerialNumberTakenOver
from xknxeditor.download.scope import DownloadScope

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_STORED = bytes.fromhex("00FA0A0B0C0D")
_FOUND = bytes.fromhex("00FA12345678")
_FOUND_TEXT = "00FA:12345678"


class _Device:
    """The device at the address: it has the serial number ``_FOUND`` and is written only by a
    download that knows it, or whose question gets a Yes."""

    def __init__(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.written: list[DownloadScope] = []

    def program(
        self,
        _device: object,
        scope: DownloadScope,
        *_args: object,
        project_serial_number: bytes | None,
        confirm_other_device: Callable[[bytes, bytes], Awaitable[bool]],
        **_kwargs: object,
    ) -> Future[Any]:
        async def download() -> DownloadResult:
            if project_serial_number not in (None, _FOUND):
                if await confirm_other_device(_FOUND, project_serial_number):
                    raise SerialNumberTakenOver(_FOUND, has_address=True)
                raise SerialNumberDeclined("not taken over")
            self.written.append(scope)
            return DownloadResult(serial_number=_FOUND)

        return asyncio.run_coroutine_threadsafe(download(), self.loop)


class _Bench:
    def __init__(self, client: Client, ctx: Any, node_id: int, device: _Device) -> None:
        self.client = client
        self.on_ui = ctx.run_on_ui
        self.project = ctx.api.project
        self.queue = ctx.api.operations.program_queue
        self.tick = ctx.api.operations.tick
        self.node_id = node_id
        self.device = device

    async def ask(self, scope: str) -> tuple[asyncio.Task[Any], int]:
        """Start a download; its call and its operation_id, once it asks."""
        call = asyncio.create_task(
            self.client.call_tool(
                "connection_program_device", {"node_id": self.node_id, "scope": scope}
            )
        )
        async with asyncio.timeout(60):
            while True:
                if call.done():
                    call.result()
                state = await _data(self.client, "connection_operations")
                for entry in state["active"]:
                    if "awaiting_serial_number_answer" in entry:
                        return call, entry["operation_id"]
                await asyncio.sleep(0.01)

    async def answer(self, operation_id: int, take_over: bool) -> None:
        await _data(
            self.client,
            "connection_answer_serial_number",
            operation_id=operation_id,
            take_over=take_over,
        )

    async def error(self, call: asyncio.Task[Any]) -> str:
        with pytest.raises(ToolError) as raised:
            async with asyncio.timeout(60):
                while not call.done():
                    # As each frame does: an operation that ends while another thread holds the
                    # project is recorded by a later one.
                    await asyncio.to_thread(self.on_ui, self.tick)
                    await asyncio.sleep(0.01)
                await call
        return str(raised.value)

    async def history(self, count: int) -> list[dict[str, Any]]:
        """The ended operations, newest first, once there are ``count`` and none is left."""
        async with asyncio.timeout(60):
            while True:
                state = await _data(self.client, "connection_operations")
                if len(state["history"]) >= count and not state["active"]:
                    return state["history"]
                await asyncio.sleep(0.01)

    def serial_number(self) -> str:
        info = self.on_ui(lambda: self.project.get_device_info(self.node_id))
        assert info is not None
        return info.serial_number


@asynccontextmanager
async def _bench(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[_Bench]:
    ctx = _build_ctx(tmp_path)
    # One thread for the UI, as in the editor: the call that starts a download still holds the
    # project when the device asks, and an answer on another thread would be refused as busy.
    ui = ThreadPoolExecutor(max_workers=1)
    executor = MainThreadExecutor(wake=lambda: ui.submit(executor.drain))
    ctx.api.main_thread = executor
    ctx.run_on_ui = executor.run
    _build_project_plugin(ctx.api)
    device = _Device()
    monkeypatch.setattr(
        type(ctx.api.connection), "xknx", property(lambda self: object())
    )
    monkeypatch.setattr(ctx.api.connection, "program_device", device.program)
    with ui:
        async with Client(build_server(ctx)) as client:
            (node_id,) = await _devices(client, tmp_path, "1.1.5")
            ctx.run_on_ui(
                lambda: ctx.api.project.set_device_commissioning(
                    node_id, serial_number=serial_to_project(_STORED)
                )
            )
            yield _Bench(client, ctx, node_id, device)


@pytest.mark.parametrize(
    ("scope", "again"),
    [
        ("PARAMETERS", DownloadScope.APPLICATION),
        ("APPLICATION", DownloadScope.APPLICATION),
        ("FULL", DownloadScope.FULL),
    ],
)
async def test_after_a_yes_the_error_names_the_download_that_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str, again: DownloadScope
) -> None:
    async with _bench(tmp_path, monkeypatch) as bench:
        call, first = await bench.ask(scope)
        await bench.answer(first, True)
        error = await bench.error(call)
        new, old = await bench.history(2)
        assert old["operation_id"] == first != new["operation_id"]
        assert f"operation_id {new['operation_id']};" in error
        assert "Do not download again" in error
        assert "connection_operations" in error
        assert new["state"] == "finished"
        # The history is read by the user too: it names no tools.
        assert old["state"] == "canceled"
        assert _FOUND_TEXT in old["message"]
        assert "connection_operations" not in old["message"]
        assert error.startswith(old["message"])
        assert bench.device.written == [again]
        assert bench.serial_number() == serial_to_project(_FOUND)


async def test_after_a_no_the_error_names_no_other_operation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _bench(tmp_path, monkeypatch) as bench:
        call, first = await bench.ask("PARAMETERS")
        await bench.answer(first, False)
        error = await bench.error(call)
        (entry,) = await bench.history(1)
        assert entry["operation_id"] == first
        assert "operation_id" not in error and "taken over" not in error
        assert bench.device.written == []
        assert bench.serial_number() == serial_to_project(_STORED)


@pytest.mark.parametrize("reopened", [False, True])
async def test_with_the_project_closed_nothing_is_said_to_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reopened: bool
) -> None:
    async with _bench(tmp_path, monkeypatch) as bench:
        call, first = await bench.ask("PARAMETERS")
        path = bench.project.path
        bench.on_ui(bench.project.close)
        if reopened:
            bench.on_ui(lambda: bench.project.open(path))
        await bench.answer(first, True)
        error = await bench.error(call)
        assert error == (
            f"{S.TAKEOVER_DEVICE_CHANGED} "
            f"{S.SERIAL_NUMBER_NOT_TAKEN_OVER.format(serial=_FOUND_TEXT)}"
        )
        (entry,) = await bench.history(1)
        assert (entry["operation_id"], entry["message"]) == (first, error)
        assert bench.device.written == []
        if not reopened:
            bench.on_ui(lambda: bench.project.open(path))
        assert bench.serial_number() == serial_to_project(_STORED)


async def test_a_serial_number_of_two_devices_addresses_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The address could go to the other one. Without the serial number the download runs, and a
    full one may find the device at its address."""
    async with _bench(tmp_path, monkeypatch) as bench:
        product = (await _data(bench.client, "catalog_list_products"))["items"][0]
        other = await _data(
            bench.client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
        for node_id in (bench.node_id, other["node_id"]):
            await _data(
                bench.client,
                "project_set_serial_number",
                node_id=node_id,
                serial_number=_FOUND_TEXT,
            )
        arguments = {"node_id": bench.node_id, "scope": "INDIVIDUAL_ADDRESS"}
        with pytest.raises(ToolError) as raised:
            await bench.client.call_tool(
                "connection_program_device", {**arguments, "use_serial_number": True}
            )
        assert other["name"] in str(raised.value)
        assert "project_set_serial_number" in str(raised.value)
        assert bench.device.written == []
        assert bench.queue.history == []
        await _data(bench.client, "connection_program_device", **arguments)
        full = {"node_id": bench.node_id, "scope": "FULL", "use_serial_number": True}
        await _data(bench.client, "connection_program_device", **full)
        assert bench.device.written == [
            DownloadScope.INDIVIDUAL_ADDRESS,
            DownloadScope.FULL,
        ]
