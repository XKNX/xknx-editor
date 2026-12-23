"""The IP settings of an IP device as the MCP tools read and change them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.plugins.project.strings import S

from .test_details import _device
from .test_server import _FIXTURE, _build, _data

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
    monkeypatch.setattr("editor_gui.settings.config_dir", lambda: tmp_path / "settings")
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
