import asyncio
import contextlib
from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.operations_service import OperationsService
from editor_gui.plugins.project.program_queue import (
    ORIGIN_MCP,
    OperationState,
    ProgramQueue,
)
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._mdt_firmware_bus import (
    ADDRESS,
    FirmwareWindow,
    firmware_editor,
)
from editor_gui.plugins.project.tests.test_mdt_firmware import INFO
from packages.vendor.tests.test_mdt_firmware import metadata_archive

from .test_server import _build_ctx, _data


@pytest.mark.parametrize("queued", [False, True])
async def test_firmware_read_and_catalog_share_gui_service(
    tmp_path, monkeypatch, queued
):
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "test.xknx")
    device = SimpleNamespace(
        node_id=1,
        individual_address="1.1.1",
        name="Test",
        order_number="AKD-0424R.02",
        app=SimpleNamespace(id="M-0083_A-FFFF-01-0000", manufacturer_id="M-0083"),
    )
    monkeypatch.setattr(
        project, "find_device_by_node_id", lambda node: device if node == 1 else None
    )
    monkeypatch.setattr(type(project), "devices", property(lambda _: [device]))
    future = Future()
    future.set_result(
        replace(
            INFO, version="4.10", bsl_info=bytes.fromhex("0100000c83001440") + bytes(20)
        )
    )
    monkeypatch.setattr(
        ctx.api.connection, "read_mdt_firmware", Mock(return_value=future)
    )
    if queued:
        queue = ProgramQueue(
            is_busy=lambda: False, start=lambda item: item.action.start()
        )
        plugin = SimpleNamespace(_api=ctx.api, program_queue=queue)
        ctx.api.queue_action = lambda *args, **kwargs: OperationsService.enqueue_action(
            plugin, *args, **kwargs
        )
    path = tmp_path / "catalog.zip"
    path.write_bytes(metadata_archive())
    try:
        async with Client(build_server(ctx)) as client:
            tools = {t.name: t for t in await client.list_tools()}
            assert tools["project_read_mdt_firmware"].annotations.read_only_hint
            assert tools["project_read_mdt_firmware"].annotations.open_world_hint
            assert (
                tools["project_import_mdt_firmware_catalog"].annotations.read_only_hint
                is False
            )
            cursor = project.cursor
            view = await _data(client, "project_read_mdt_firmware", node_id=1)
            assert (view.pop("operation_id", None) is not None) is queued
            assert view == project.mdt_firmware(1)
            assert view["installed_version"] == "4.10"
            assert view["latest_compatible_version"] == "4.10"
            assert view["compatibility_status"] == "up_to_date"
            assert view["bootloader"] == {
                "version_code": 1,
                "crc_type_code": 0,
                "max_telegram_length": 12,
                "encryption_type_code": 0,
            }
            assert (
                view["compatible_releases"][-1]["filename"]
                == "AKD-0424R.02_5328_R410.hex"
            )
            assert "latest_listed_version" not in view
            assert "releases" not in view
            assert {v["hardware_key"] for v in view["catalog_variants"]} == {
                "83000340",
                "83000440",
                "83000540",
                "83001440",
                "83001540",
            }
            assert project.cursor == cursor
            view = await _data(
                client, "project_get_mdt_firmware", device_address="1.1.1"
            )
            assert view == project.mdt_firmware(1)
            assert ctx.api.connection.read_mdt_firmware.call_count == 1
            result = await _data(
                client, "project_import_mdt_firmware_catalog", path=str(path)
            )
            assert result["source"] == "catalog.zip"
            assert project.undo()
            assert project.mdt_firmware(1)["catalog_source"] != "catalog.zip"
    finally:
        project.close()


async def test_firmware_newer_than_the_catalog(tmp_path, monkeypatch):
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "test.xknx")
    device = SimpleNamespace(
        node_id=1,
        individual_address="1.1.1",
        name="Test",
        order_number="AKD-0424R.02",
        app=SimpleNamespace(id="M-0083_A-FFFF-01-0000", manufacturer_id="M-0083"),
    )
    monkeypatch.setattr(
        project, "find_device_by_node_id", lambda node: device if node == 1 else None
    )
    monkeypatch.setattr(type(project), "devices", property(lambda _: [device]))
    project.apply_mdt_firmware_read(
        project.prepare_mdt_firmware_read(1),
        replace(
            INFO, version="5.9", bsl_info=bytes.fromhex("0100000c83000440") + bytes(20)
        ),
    )
    try:
        async with Client(build_server(ctx)) as client:
            view = await _data(
                client, "project_get_mdt_firmware", device_address="1.1.1"
            )
            assert view["installed_version"] == "5.9"
            assert view["latest_compatible_version"] == "4.10"
            assert view["compatibility_status"] == "newer_than_catalog"
    finally:
        project.close()


@pytest.fixture
def editor(tmp_path, monkeypatch):
    with firmware_editor(tmp_path, monkeypatch) as made:
        yield made


@pytest.fixture
def window(editor, monkeypatch):
    made = FirmwareWindow(editor, monkeypatch)
    yield made
    made.close()


@contextlib.asynccontextmanager
async def _client(editor, tmp_path):
    """An MCP client of the editor, whose main thread draws frame after frame meanwhile."""
    folder = tmp_path / "mcp"
    folder.mkdir()
    ctx = _build_ctx(folder)
    ctx.api = editor.api
    ctx.run_on_ui = lambda fn, *, timeout=30.0: editor.main_thread.request(fn).result(
        timeout
    )

    async def frames():
        while True:
            editor.frame()
            await asyncio.sleep(0.001)

    main = asyncio.create_task(frames())
    try:
        async with Client(build_server(ctx)) as client:
            yield client
    finally:
        main.cancel()


def _healthy(editor):
    pass


def _without_identity(editor):
    editor.device.identity = None


def _identity_breaks_off(editor):
    editor.device.fail("hang up", 6)


def _without_version(editor):
    editor.device.properties[15] = b""


def _damaged_catalog(editor):
    editor.store_catalog(b"{")


def _another_product(editor):
    """An AKH-0800.02 answers instead of the AKD-0424R.02."""
    editor.device.properties[15] = bytes.fromhex("2230383030ffff020f31")
    editor.device.identity = None


@pytest.mark.parametrize(
    "prepare",
    [
        _healthy,
        _without_identity,
        _identity_breaks_off,
        _without_version,
        _damaged_catalog,
        _another_product,
    ],
)
async def test_a_read_over_mcp_gives_what_the_window_reads(
    editor, window, tmp_path, prepare
):
    prepare(editor)
    window.click(M.MDT_FIRMWARE_READ)
    item = window.item()
    editor.wait_for(item)
    assert item.state is OperationState.FINISHED
    in_window = window.draw()
    by_window = editor.project.mdt_firmware(editor.node)
    editor.device.work()
    prepare(editor)
    async with _client(editor, tmp_path) as client:
        view = await _data(client, "project_read_mdt_firmware", node_id=editor.node)
        # Only a read is an operation.
        assert view.pop("operation_id")
        assert view == await _data(
            client, "project_get_mdt_firmware", device_address=ADDRESS
        )
    other = prepare is _another_product
    assert view["other_product"] is other
    assert view["reported_product"] == ("0800" if other else None)
    # The time it was read is the only difference.
    assert view["read_at"] != by_window["read_at"]
    assert {**view, "read_at": None} == {**by_window, "read_at": None}

    def without_time(texts):
        return [t for t in texts if not t.startswith(S.MDT_FIRMWARE_READ_AT)]

    assert without_time(window.draw()) == without_time(in_window)


@pytest.mark.parametrize(
    "prepare",
    [
        lambda e: e.device.fail("silent", 1),
        lambda e: e.device.fail("silent", 2),
        lambda e: e.device.properties.update({12: b"\x00\x07"}),
        lambda e: e.connection.set_connection(None, None),
    ],
    ids=["silent", "silent later", "other manufacturer", "no bus"],
)
async def test_a_failed_read_over_mcp_tells_what_the_window_shows(
    editor, window, tmp_path, prepare
):
    editor.read()
    before = editor.project.mdt_firmware(editor.node)
    prepare(editor)
    window.click(M.MDT_FIRMWARE_READ)
    message = editor.wait_for(window.item()).message
    assert message in window.draw()
    if editor.device.failure:
        prepare(editor)
    async with _client(editor, tmp_path) as client:
        with pytest.raises(ToolError) as error:
            await _data(client, "project_read_mdt_firmware", node_id=editor.node)
        assert message in str(error.value)
        assert before == await _data(
            client, "project_get_mdt_firmware", node_id=editor.node
        )


async def test_a_read_over_mcp_canceled_in_the_editor(editor, tmp_path):
    editor.read()
    before = editor.project.mdt_firmware(editor.node)
    editor.device.fail("wait", 3)
    async with _client(editor, tmp_path) as client:
        call = asyncio.create_task(
            client.call_tool("project_read_mdt_firmware", {"node_id": editor.node})
        )
        while not editor.device.waiting.is_set():
            assert not call.done()
            await asyncio.sleep(0.001)
        running = editor.operations.program_queue.current
        assert running.origin == ORIGIN_MCP
        editor.operations.cancel(running)
        with pytest.raises(ToolError, match=M.OPERATION_CANCELED_BY_USER):
            await call
        assert editor.project.mdt_firmware(editor.node) == before
        editor.device.work()
        view = await _data(client, "project_read_mdt_firmware", node_id=editor.node)
        assert view["installed_version"] == "4.10"


async def test_a_read_over_mcp_that_takes_too_long_is_canceled(editor, tmp_path):
    """Wherever the read is by then: the device answers only a part of it."""
    editor.device.fail("wait", 3)
    queue = editor.operations.program_queue
    async with _client(editor, tmp_path) as client:
        with pytest.raises(ToolError, match="was canceled"):
            await _data(
                client, "project_read_mdt_firmware", node_id=editor.node, timeout=0.2
            )
        while not queue.history:
            await asyncio.sleep(0.001)
        assert queue.history[0].state is OperationState.CANCELED
        assert editor.project.mdt_firmware(editor.node)["read_at"] is None
        editor.device.work()
        view = await _data(client, "project_read_mdt_firmware", node_id=editor.node)
        assert view["installed_version"] == "4.10"


async def test_a_catalog_that_cannot_be_imported_over_mcp_changes_nothing(
    editor, tmp_path
):
    (tmp_path / "bad.zip").write_bytes(b"no archive")
    stored = editor.stored()
    before = editor.project.mdt_firmware_catalog()
    async with _client(editor, tmp_path) as client:
        with pytest.raises(ToolError, match=M.MDT_FIRMWARE_CATALOG_INVALID):
            await _data(
                client,
                "project_import_mdt_firmware_catalog",
                path=str(tmp_path / "bad.zip"),
            )
        with pytest.raises(ToolError):
            await _data(
                client,
                "project_import_mdt_firmware_catalog",
                path=str(tmp_path / "missing.zip"),
            )
    assert editor.stored() == stored
    assert editor.project.mdt_firmware_catalog() == before
