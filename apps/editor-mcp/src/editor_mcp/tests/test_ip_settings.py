"""The IP settings of an IP device as the MCP tools read and change them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.tests.details_support import _device
from editor_mcp.tests.server_support import _FIXTURE, _build, _build_ctx, _data
from xknxeditor.app.plugins.project.messages import S

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


def _ip_device(
    monkeypatch: pytest.MonkeyPatch, project: Any, ip_config: str = "Tool"
) -> None:
    """Make the fixture's product an IP device whose application leaves its IP settings to the
    tool (or sets them itself, ``ip_config`` "Custom")."""
    monkeypatch.setattr(project._catalog, "hardware_is_ip_enabled", lambda _ref: True)
    monkeypatch.setattr(project._catalog, "ip_config", lambda _ref: ip_config)


async def test_other_devices_have_none(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        for tool, args in (
            ("project_get_ip_settings", {"node_id": node}),
            ("project_set_ip_settings", {"node_id": node, "assign": "Fixed"}),
        ):
            with pytest.raises(Exception, match="is no IP device"):
                await client.call_tool(tool, args)
        for tool, args in (
            ("project_get_ip_secure", {"node_id": node}),
            ("project_set_ip_secure", {"node_id": node, "secure_tunnelling": True}),
        ):
            with pytest.raises(
                ToolError, match=f"device {node} is no KNX IP Secure device"
            ):
                await client.call_tool(tool, args)
        with pytest.raises(
            ToolError, match="give interface_ref_id and interface_password together"
        ):
            await client.call_tool(
                "project_set_ip_secure", {"node_id": node, "interface_ref_id": "BI-1"}
            )


async def test_static_address_and_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _build(tmp_path)
    _ip_device(monkeypatch, project)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        assert await _data(client, "project_get_ip_settings", node_id=node) == {
            "node_id": node,
            "tool_managed": True,
            "assign": "Auto",
            "ip_address": None,
            "subnet_mask": None,
            "default_gateway": None,
            "mac_address": None,
            "multicast_address": None,
        }
        fixed = await _data(
            client,
            "project_set_ip_settings",
            node_id=node,
            assign="Fixed",
            ip_address="192.168.1.10",
            subnet_mask="255.255.255.0",
            default_gateway="192.168.1",
        )
        assert fixed["assign"] == "Fixed"
        assert fixed["default_gateway"] == "192.168.0.1"
        # Back to automatic keeps the addresses.
        auto = await _data(
            client, "project_set_ip_settings", node_id=node, assign="Auto"
        )
        assert (auto["assign"], auto["ip_address"]) == ("Auto", "192.168.1.10")
        await _data(client, "project_undo")
        undone = await _data(client, "project_get_ip_settings", node_id=node)
        assert undone["assign"] == "Fixed"


async def test_unreadable_addresses_change_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _build(tmp_path)
    _ip_device(monkeypatch, project, "Custom")
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        with pytest.raises(Exception, match="An invalid IP address was specified"):
            await client.call_tool(
                "project_set_ip_settings", {"node_id": node, "ip_address": "1.2.3."}
            )
        settings = await _data(client, "project_get_ip_settings", node_id=node)
        assert settings["tool_managed"] is False
        assert settings["ip_address"] is None


async def test_a_value_that_is_never_right_is_refused_with_its_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _build(tmp_path)
    _ip_device(monkeypatch, project)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        for args, message in (
            ({"ip_address": "224.0.23.12"}, S.IP_MULTICAST),
            ({"subnet_mask": "1.2.3.4"}, S.IP_INVALID_MASK),
        ):
            (value,) = args.values()
            with pytest.raises(ToolError) as refused:
                await client.call_tool(
                    "project_set_ip_settings",
                    {"node_id": node, "assign": "Fixed", **args},
                )
            assert str(refused.value) == message.format(address=value, mask=value)
        settings = await _data(client, "project_get_ip_settings", node_id=node)
        assert (settings["assign"], settings["ip_address"]) == ("Auto", None)


async def test_health_reports_what_is_missing_or_does_not_fit_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "xknxeditor.app.settings.config_dir", lambda: tmp_path / "settings"
    )
    mcp, project = _build(tmp_path)
    _ip_device(monkeypatch, project)
    checks = [
        "incomplete_ip_settings",
        "duplicate_ip_address",
        "invalid_ip_address",
        "invalid_subnet_mask",
        "gateway_outside_network",
    ]

    async def _found(client: Client) -> list[tuple[str, str, int]]:
        health = await _data(client, "project_health", checks=checks)
        return [
            (i["check"], i["severity"], i["device_node_id"]) for i in health["items"]
        ]

    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        assert await _found(client) == []
        await _data(client, "project_set_ip_settings", node_id=node, assign="Fixed")
        assert await _found(client) == [("incomplete_ip_settings", "error", node)] * 2
        await _data(
            client,
            "project_set_ip_settings",
            node_id=node,
            ip_address="192.168.1.255",
            subnet_mask="255.255.255.0",
            default_gateway="10.0.0.1",
        )
        assert await _found(client) == [
            ("invalid_ip_address", "error", node),
            ("gateway_outside_network", "warning", node),
        ]
        health = await _data(client, "project_health", category="ip-settings")
        assert health["count"] == 2


async def test_a_new_multicast_address_has_to_be_downloaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _build(tmp_path)
    _ip_device(monkeypatch, project)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        project.record_download(node, "full")

        async def pending() -> list[str]:
            listed = await _data(
                client, "project_list_devices", download_pending_only=True
            )
            (device,) = listed["items"] or [{"pending_download_parts": []}]
            read = await _data(client, "project_get_device", node_id=node)
            assert read["pending_download_parts"] == device["pending_download_parts"]
            return device["pending_download_parts"]

        assert await pending() == []
        await _data(client, "project_set_backbone", multicast_address="239.0.0.7")
        assert await pending() == ["medium_config"]
        await _data(client, "project_undo")
        assert await pending() == []
        await _data(client, "project_redo")
        assert await pending() == ["medium_config"]


async def test_copies_have_a_fixed_address_of_their_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    mcp, project = build_server(ctx), ctx.api.project
    _ip_device(monkeypatch, project)

    async def copy(tool: str, node: int, segment: int) -> tuple[int, Any]:
        """The copy and what it lacks; its new IP address has to be the one told."""
        new, missing, told = await run(tool, node, segment)
        address = (project._device_row(new).ip_config or {}).get("IPAddress")
        assert told == ([{"node_id": new, "ip_address": address}] if address else [])
        return new, missing

    async def run(tool: str, node: int, segment: int) -> tuple[int, Any, Any]:
        if tool == "project_copy_device":
            result = await _data(client, tool, node_id=node)
            ips = result["new_ip_addresses"]
            return result["node_ids"][0], result["not_copied"], ips
        if tool == "project_paste_special":
            result = await _data(
                client,
                tool,
                kind="device",
                ids=[node],
                target_kind="segment",
                target_id=segment,
            )
            ips = result["new_ip_addresses"]
            return result["created"][0], result["not_copied"], ips
        before = {d.node_id for d in project.devices}
        result = await _data(client, tool, node_ids=[node])
        (new,) = {d.node_id for d in project.devices} - before
        return new, result["errors"], result["new_ip_addresses"]

    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        segment = project.device_segments()[node]
        tools = (
            "project_copy_device",
            "project_paste_special",
            "project_extended_copy",
        )
        await _data(
            client,
            "project_set_ip_settings",
            node_id=node,
            assign="Fixed",
            ip_address="192.168.1.10",
            subnet_mask="255.255.255.0",
        )
        for tool in tools:
            new, missing = await copy(tool, node, segment)
            assert missing == []
            settings = await _data(client, "project_get_ip_settings", node_id=new)
            assert (settings["assign"], settings["ip_address"]) == (
                "Fixed",
                "192.168.1.11",
            )
            # One undo step.
            await _data(client, "project_undo")
            assert len(project.devices) == 1
            await _data(client, "project_redo")
            again = await _data(client, "project_get_ip_settings", node_id=new)
            assert again == settings
            await _data(client, "project_undo")

        # A network without another address.
        await _data(
            client,
            "project_set_ip_settings",
            node_id=node,
            subnet_mask="255.255.255.252",
            ip_address="192.168.1.9",
            default_gateway="192.168.1.10",
        )
        for tool in tools:
            new, missing = await copy(tool, node, segment)
            assert S.CONFIGURE_IP_ADDRESS in str(missing)
            settings = await _data(client, "project_get_ip_settings", node_id=new)
            assert settings["ip_address"] is None
            await _data(client, "project_undo")


async def test_ip_secure_credentials_require_explicit_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.project.service_mixins.security_rules import (
        IpSecureInterface,
        IpSecureSettings,
    )

    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        settings = IpSecureSettings(
            "auth",
            "commission",
            True,
            [IpSecureInterface("BI-1", "Tunneling", 2, "1.1.50", "tunnel")],
        )
        monkeypatch.setattr(project, "ip_secure_settings", lambda device: settings)
        interface = {
            "ref_id": "BI-1",
            "kind": "Tunneling",
            "user_id": 2,
            "address": "1.1.50",
        }
        public = {"node_id": node, "secure_tunnelling": True, "interfaces": [interface]}
        tool = "project_get_ip_secure"
        assert await _data(client, tool, node_id=node) == public
        assert await _data(client, tool, node_id=node, include_passwords=True) == {
            **public,
            "commissioning_password": "commission",
            "authentication_code": "auth",
            "interfaces": [{**interface, "password": "tunnel"}],
        }
        assert await _data(client, tool, node_id=node) == public
