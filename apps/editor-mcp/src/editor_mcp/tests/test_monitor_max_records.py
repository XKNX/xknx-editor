"""MCP tools for the most telegrams each monitor keeps and for what is missing because
of that."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.monitor.records import (
    TICKS_PER_SECOND,
    MonitorRecord,
    RecordKind,
)
from xknxeditor.app.plugins.monitor.service import MonitorKind


async def test_the_caps_are_read_and_set(tmp_path: Path) -> None:
    mcp = build_server(_build_ctx(tmp_path))
    async with Client(mcp) as client:
        caps = await _data(client, "monitor_max_records")
        assert caps == {"group": 10_000, "bus": 10_000, "activity": 10_000}
        changed = await _data(client, "monitor_set_max_records", name="bus", value=3)
        assert changed == {"group": 10_000, "bus": 10, "activity": 10_000}
        with pytest.raises(Exception, match="unknown monitor"):
            await client.call_tool("monitor_set_max_records", {"name": "x", "value": 5})


async def test_the_missing_entries_are_read(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    nothing = {"count": 0, "complete_from": None}
    async with Client(build_server(ctx)) as client:
        assert (await _data(client, "monitor_telegrams"))["missing"] == nothing
        for kind in (MonitorKind.GROUP, MonitorKind.BUS):
            ctx.monitor.set_max_records(kind, 10)
            for second in range(11):
                ctx.monitor.channel(kind).log.append(
                    MonitorRecord(
                        RecordKind.TELEGRAM, second * TICKS_PER_SECOND, b"\x29"
                    )
                )
        dropped = {
            "count": 1,
            "complete_from": datetime.fromtimestamp(1).isoformat(),
        }
        assert await _data(client, "monitor_missing_entries") == {
            "group": dropped,
            "bus": dropped,
            "activity": nothing,
        }
        assert (await _data(client, "monitor_telegrams"))["missing"] == dropped
        await client.call_tool("monitor_clear", {})
        assert (await _data(client, "monitor_telegrams"))["missing"] == nothing
