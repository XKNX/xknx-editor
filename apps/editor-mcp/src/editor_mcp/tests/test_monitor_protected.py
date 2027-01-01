"""MCP: nothing is sent to a protected group address (Settings > Connection), to a secured
one no device can send, nor to the broadcast address."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx
from xknxeditor.app.plugins.connection.write_guard import set_protected


async def test_a_protected_group_address_is_refused(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    sent: list[str] = []
    ctx.monitor.send_elsewhere = lambda address, _apci: sent.append(address) or True
    ctx.monitor.elsewhere_available = lambda: True
    mcp = build_server(ctx)
    set_protected(["7/0/"])
    try:
        async with Client(mcp) as client:
            for tool, args in (
                ("monitor_send_read", {"address": "7/0/1"}),
                ("monitor_send_read", {"address": "14337"}),
                ("monitor_read_value", {"address": "7/1", "timeout": 5.0}),
                (
                    "monitor_send_write",
                    {"address": "7/0/1", "value": "1", "dpt": "1.001"},
                ),
            ):
                with pytest.raises(Exception, match="protected group 7/0/"):
                    await client.call_tool(tool, args)
            await client.call_tool("monitor_send_read", {"address": "1/0/1"})
        assert sent == ["1/0/1"]
    finally:
        set_protected([])


async def test_a_protected_main_group_0_is_refused(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    sent: list[str] = []
    ctx.monitor.send_elsewhere = lambda address, _apci: sent.append(address) or True
    ctx.monitor.elsewhere_available = lambda: True
    mcp = build_server(ctx)
    set_protected(["0/"])
    try:
        async with Client(mcp) as client:
            for address, reason in (
                ("0/0/1", "protected group 0/"),
                ("261", "0/1/5 is in the protected group 0/"),
                ("0/0/0", "0/0/0 is"),
            ):
                for tool, args in (
                    ("monitor_send_read", {}),
                    ("monitor_read_value", {"timeout": 0.0}),
                    ("monitor_send_write", {"value": "1", "dpt": "1.001"}),
                ):
                    with pytest.raises(Exception, match=reason):
                        await client.call_tool(tool, {"address": address, **args})
        assert sent == []
    finally:
        set_protected([])


async def test_a_secured_group_address_without_a_device_to_send_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    sent: list[str] = []
    ctx.monitor.send_elsewhere = lambda address, _apci: sent.append(address) or True
    ctx.monitor.elsewhere_available = lambda: True
    refused = "No suitable device available for sending this secure group value write"
    monkeypatch.setattr(
        ctx.monitor,
        "secure_sender_refusal",
        lambda address, *, write: refused if address == "1/0/1" else "",
    )
    mcp = build_server(ctx)
    async with Client(mcp) as client:
        for tool, args in (
            ("monitor_send_read", {"address": "1/0/1"}),
            ("monitor_read_value", {"address": "1/0/1", "timeout": 5.0}),
            ("monitor_send_write", {"address": "1/0/1", "value": "1", "dpt": "1.001"}),
        ):
            with pytest.raises(Exception, match="No suitable device available"):
                await client.call_tool(tool, args)
        await client.call_tool("monitor_send_read", {"address": "1/0/2"})
    assert sent == ["1/0/2"]


@pytest.mark.parametrize("address", ["0/0/0", "0/0", "0"])
async def test_the_broadcast_address_is_refused(tmp_path: Path, address: str) -> None:
    ctx = _build_ctx(tmp_path)
    sent: list[str] = []
    ctx.monitor.send_elsewhere = lambda address, _apci: sent.append(address) or True
    ctx.monitor.elsewhere_available = lambda: True
    mcp = build_server(ctx)
    async with Client(mcp) as client:
        for tool, args in (
            ("monitor_send_read", {}),
            ("monitor_read_value", {"timeout": 0.0}),
            ("monitor_send_write", {"value": "1", "dpt": "1.001"}),
            # refused for its address, also when the type is not known
            ("monitor_send_write", {"value": "1"}),
        ):
            with pytest.raises(Exception, match="0/0/0 is the broadcast address"):
                await client.call_tool(tool, {"address": address, **args})
        assert sent == []
        # the lowest group address there is
        await client.call_tool("monitor_send_read", {"address": "0/0/1"})
    assert sent == ["0/0/1"]


async def test_what_home_assistant_could_not_send_is_an_error(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    ctx.monitor.send_elsewhere = lambda _address, _apci: False
    ctx.monitor.elsewhere_available = lambda: True
    async with Client(build_server(ctx)) as client:
        for tool, args in (
            ("monitor_send_read", {"address": "1/0/1"}),
            ("monitor_read_value", {"address": "1/0/1", "timeout": 5.0}),
            ("monitor_send_write", {"address": "1/0/1", "value": "1", "dpt": "1.001"}),
        ):
            with pytest.raises(Exception, match="not sent: the connection refused it"):
                await client.call_tool(tool, args)
