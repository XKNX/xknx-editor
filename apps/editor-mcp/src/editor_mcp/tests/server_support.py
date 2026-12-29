from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypeVar
from unittest.mock import patch

import pytest
from fastmcp import Client

from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.runtime import RuntimeHooks, build_runtime
from xknxeditor.prod import MasterData

T = TypeVar("T")

_FIXTURE = (
    Path(__file__).parents[5]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)


def _build_ctx(tmp_path: Path) -> McpContext:
    # No frame loop here. Run queued callbacks as soon as the executor wakes.
    rt = build_runtime(
        tmp_path / "catalog.xknxcatalog",
        RuntimeHooks(wake_for_request=lambda: rt.executor.drain()),
        master=MasterData(raw=None),
    )
    # Bus tests run their stubs directly unless they build the Operations panel.
    rt.api.queue_action = rt.api.queue_program = None

    def run_on_ui(fn: Callable[[], T], *, timeout: float = 30.0) -> T:
        return fn()

    return McpContext(
        api=rt.api,
        run_on_ui=run_on_ui,
        live_connection=None,
        monitor=rt.monitor,
        keyring=rt.keyring,
        backups=rt.backups,
        recover=rt.recover,
        log=Logger(rt.log, "mcp"),
    )


def _all_tools_ctx(tmp_path: Path) -> McpContext:
    from editor_mcp.tools import home_assistant
    from xknxeditor.app.integrations.home_assistant.service import HomeAssistantService

    ctx = _build_ctx(tmp_path)
    ctx.integrations = (
        HomeAssistantService(ctx.api.project, lambda: None, persist=False),
    )
    ctx.integration_tools = (home_assistant.register,)
    return ctx


def _build(tmp_path: Path) -> tuple[Any, ProjectService]:
    ctx = _build_ctx(tmp_path)
    return build_server(ctx), ctx.api.project


async def _data(client: Client, tool: str, /, **args: Any) -> Any:
    result = await client.call_tool(tool, args)
    return result.data


async def _schemas(client: Client) -> dict[str, Any]:
    return {
        tool.name: [tool.input_schema, tool.output_schema]
        for tool in await client.list_tools()
    }


async def _headless_server() -> None:
    from fastmcp.exceptions import ToolError
    from xknx.io.gateway_scanner import GatewayDescriptor

    from xknxeditor.app.log_file import set_session_log
    from xknxeditor.app.plugins.connection import controller
    from xknxeditor.app.settings_model import Setting, SettingsModel, SettingsPage

    # This process loads no conftest, which keeps the other tests out of the user's log folder.
    set_session_log(open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115 - kept for the run
    ctx = _all_tools_ctx(Path.cwd())
    setting = Setting("language", lambda: "Language", "text", get=lambda: "en")
    page = SettingsPage("general", lambda: "General", [setting])
    ctx.settings = SettingsModel(lambda: [page])
    async with Client(build_server(ctx)) as client:
        Path("tools.json").write_text(
            json.dumps(await _schemas(client)), encoding="utf-8"
        )
        assert (await _data(client, "connection_status"))["state"] == "disconnected"
        assert (await _data(client, "connection_list_configured"))["connections"] == []
        ip = "192.0.2.10"
        await _data(client, "connection_configure", controller_ip=ip)
        assert (await _data(client, "connection_status"))["controller_ip"] == ip
        for tool in ("connection_connect", "connection_disconnect"):
            with pytest.raises(ToolError, match="requires the editor"):
                await client.call_tool(tool, {})
        assert (await _data(client, "status"))["connection"]["controller_ip"] == ip
        await _data(client, "connection_add_configured", host=ip)
        configured = await _data(client, "connection_list_configured")
        assert configured["connections"][0]["host"] == ip
        gateway = GatewayDescriptor(ip, 3671, name="Test gateway")
        with (
            patch.object(controller, "search_usb_interfaces", return_value=[]),
            patch.object(controller, "scan_addresses", return_value=[]),
            patch.object(controller, "search_gateways", return_value=[gateway]),
        ):
            scan = await _data(client, "connection_scan")
        assert scan["complete"] and scan["gateways"][0]["ip"] == ip
        found = await _data(client, "settings_get", query="general lang")
        assert found["pages"][0]["settings"][0]["value"] == "en"
        path = str(Path.cwd() / "p.xknx")
        await _data(client, "project_new", path=path)
        status = await _data(client, "project_status")
        assert (status["open"], status["path"]) == (True, path)
        await _data(client, "project_create_group_address", address="1/1/1")
        shifted = await _data(
            client, "project_shift_group_addresses", group_addresses=["1/1/1"], offset=1
        )
        assert shifted == {"changed": 1, "errors": []}
        assert (await _data(client, "project_undo"))["undone"]
        restored = await _data(
            client, "project_get_group_address", group_address="1/1/1"
        )
        assert restored["address"] == "1/1/1"
        ctx.api.project.close()


def _ids(nodes: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for nd in nodes:
        if nd.get("id"):
            out.append(nd["id"])
        out += _ids(nd.get("children", []))
    return out


@contextmanager
def _hold_project_lock(ctx: McpContext) -> Iterator[None]:
    lock = ctx.api.catalog.io_lock
    holding, release = threading.Event(), threading.Event()

    def _hold() -> None:  # stand-in for a background import/open worker
        with lock:
            holding.set()
            release.wait(5.0)

    worker = threading.Thread(target=_hold)
    worker.start()
    try:
        assert holding.wait(5.0)
        yield
    finally:
        release.set()
        worker.join(5.0)
