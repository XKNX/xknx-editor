import zipfile
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _data
from editor_mcp.tests.tool_checks import ToolChecks
from fastmcp import Client
from fastmcp.exceptions import ToolError

from xknxeditor.app.device_plugins import ConfigurationApp
from xknxeditor.app.plugins.project.service_mixins.config_app import (
    ConfigEdit,
    VerifiedEdit,
)
from xknxeditor.app.plugins.project.tests.parameter_reset_support import (
    APP,
    add_device,
    device_of,
    reset_application,
)
from xknxeditor.config_app_host import service
from xknxeditor.config_app_host.wiring import register_tools


class TestConfigAppTools(ToolChecks):
    previous_tool = "config_app_cache_remove"

    def context(self, tmp_path: Path) -> McpContext:
        ctx = super().context(tmp_path)
        ctx.integrations = (service.ConfigAppService(ctx.api),)
        ctx.integration_tools = (register_tools,)
        return ctx

    async def test_permissions_and_dry_run(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(service, "binary", lambda: tmp_path / "host")
        monkeypatch.setattr(service, "load_settings", lambda _: {})
        monkeypatch.setattr(service, "save_settings", lambda *_: True)
        monkeypatch.setattr(service, "config_dir", lambda: tmp_path)
        ctx = self.context(tmp_path)
        apps = ctx.integrations[0]
        assert isinstance(apps, service.ConfigAppService)
        project = ctx.api.project
        project.new(tmp_path / "demo.xknx")
        node = add_device(project, reset_application())
        app = ConfigurationApp("T", "Test", (APP,), data=b"test")
        monkeypatch.setattr(project, "configuration_packages", lambda _=None: [app])
        package = apps.assigned(device_of(project, node))
        path = tmp_path / "another.etsapp"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(
                "AddInManifest.xml",
                f'<Knxapp AppId="T2" Version="2"><DeviceConfiguration><ApplicationProgram Id="{APP}"/></DeviceConfiguration></Knxapp>',
            )

        def never(*args: Any, **kwargs: Any) -> None:
            pytest.fail("No host launch")

        monkeypatch.setattr(service.running_tasks, "start", never)
        async with Client(build_server(ctx)) as client:
            annotations = {
                tool.name: tool.annotations for tool in await client.list_tools()
            }
            for name in (
                "config_app_apply",
                "config_app_discard",
                "config_app_cache_remove",
            ):
                assert annotations[name].destructive_hint is True
                assert annotations[name].read_only_hint is False
            assert (await _data(client, "config_app_list"))["devices"][0]["assigned"][
                "approved"
            ] is False
            with pytest.raises(ToolError, match="Approve"):
                await client.call_tool(
                    "config_app_open", dict(node_id=node, sha256=package.sha256)
                )
            added = await _data(client, "config_app_cache_add", path=str(path))
            assert not added["approved"]
            assert any(
                e["sha256"] == added["sha256"]
                for e in await _data(client, "config_app_cache_list")
            )
            await client.call_tool(
                "config_app_cache_remove", dict(sha256=added["sha256"])
            )
            assert not any(
                e["sha256"] == added["sha256"]
                for e in await _data(client, "config_app_cache_list")
            )
            apps.approve(package)
            queue = []
            monkeypatch.setattr(
                service.running_tasks,
                "start",
                lambda _, work, **kwargs: queue.append(work),
            )
            opened = await _data(
                client, "config_app_open", node_id=node, sha256=package.sha256
            )
            assert opened["run_id"] and len(queue) == 1
            with pytest.raises(ToolError, match="open"):
                await client.call_tool("config_app_use", opened)
            assert apps.current.control.controlled
            apps.current.update("open")
            monkeypatch.setattr(
                apps.current.control,
                "use",
                lambda actions, read: dict(
                    panel="sample", completed=len(actions), read=read
                ),
            )
            reply = await _data(
                client, "config_app_use", **opened, actions=["press 1"], read="all"
            )
            assert reply == dict(panel="sample", completed=1, read="all")
            apps.close()
            queue.pop()()
            stamp = project.config_app_stamp()
            session = service.Session(
                node,
                APP,
                package,
                stamp,
                "en-US",
                {},
                status="review",
                verified=VerifiedEdit(ConfigEdit(node, APP, name="New"), stamp),
            )
            apps.current = session
            with pytest.raises(ToolError, match=r"revision|changed"):
                await client.call_tool(
                    "config_app_apply",
                    dict(run_id=session.run_id, expected_project_revision="stale"),
                )
            with pytest.raises(ToolError, match="config_app_status"):
                await client.call_tool("config_app_apply", dict(run_id=session.run_id))
            ctx.read_only = lambda: True
            with pytest.raises(ToolError, match="read only"):
                await client.call_tool("config_app_use", dict(run_id=session.run_id))
            for name, arguments in [
                ("config_app_open", dict(node_id=node, sha256=package.sha256)),
                ("config_app_cache_add", dict(path=str(path))),
                ("config_app_cache_remove", dict(sha256=package.sha256)),
            ]:
                with pytest.raises(ToolError, match="read only"):
                    await client.call_tool(name, arguments)
            args = dict(run_id=session.run_id)
            before = vars(session).copy()
            report = await _data(client, "config_app_status", **args)
            assert report["can_apply"]
            dry = await _data(client, "config_app_apply", dry_run=True, **args)
            assert not dry["applied"] and dry["receipt"] == report["receipt"]
            assert vars(session) == before
            for name in ("config_app_apply", "config_app_discard"):
                with pytest.raises(ToolError, match="read only"):
                    await client.call_tool(name, args)
            assert device_of(project, node).name == "Lamp"
            ctx.read_only = lambda: False
            async with Client(build_server(ctx)) as writer:
                for extra in ({}, {"receipt": "wrong"}):
                    with pytest.raises(ToolError, match="config_app_status"):
                        await writer.call_tool("config_app_apply", args | extra)
                assert (
                    await _data(
                        writer, "config_app_apply", receipt=report["receipt"], **args
                    )
                )["applied"]
            assert device_of(project, node).name == "New"
            project.close()
            assert apps.current is None


def test_panel_input_stays_out_of_tool_logs():
    from editor_mcp.context import _redact_args

    assert _redact_args(
        "config_app_use", dict(run_id="run", actions=["set 1 = synthetic"], read="all")
    ) == dict(run_id="run", actions="***", read="***")
