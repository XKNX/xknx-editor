from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from xknx.dpt.payload import DPTArray, DPTBinary

from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from editor_mcp.tools import monitor
from xknxeditor.app import local_time
from xknxeditor.app.dpt_fields import CompoundField, compound_type
from xknxeditor.app.plugins.monitor import formatting
from xknxeditor.app.plugins.monitor.service import LiveValue
from xknxeditor.app.regional import RegionalFormat

Payload = DPTBinary | DPTArray
ADDRESS = "1/2/3"


class Editor:
    """The MCP server of an editor whose telegrams end in :attr:`sent`."""

    def __init__(self, ctx: McpContext, client: Client) -> None:
        self.ctx = ctx
        self.client = client
        self.sent: list[tuple[str, Payload]] = []
        self.answer: dict[str, Any] = {}  # to the last value sent
        ctx.monitor.elsewhere_available = lambda: True
        ctx.monitor.send_elsewhere = self._send

    def _send(self, address: str, apci: Any) -> bool:
        self.sent.append((address, getattr(apci, "value", None)))
        return True

    async def send(self, value: Any, dpt: str | None = None) -> Payload:
        self.sent.clear()
        result = await _data(
            self.client, "monitor_send_write", address=ADDRESS, value=value, dpt=dpt
        )
        [(address, payload)] = self.sent
        assert address == ADDRESS
        assert (result["status"], result["address"]) == ("queued", ADDRESS)
        assert result["payload"] == str(payload)
        self.answer = result
        return payload

    async def refused(self, value: Any, dpt: str | None = None) -> str:
        self.sent.clear()
        with pytest.raises(Exception) as error:
            await _data(
                self.client, "monitor_send_write", address=ADDRESS, value=value, dpt=dpt
            )
        assert self.sent == []
        return str(error.value)

    def seen(self, payload: Payload) -> None:
        """A device wrote ``payload``."""
        self.ctx.monitor._values[ADDRESS] = LiveValue(payload, datetime.now(), "Write")


@pytest.fixture
async def editor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Editor]:
    german = RegionalFormat(decimal=",", group=".", short_date="dd.MM.yyyy")
    for module in (monitor, formatting, local_time):
        monkeypatch.setattr(module, "regional_format", lambda: german)
    ctx = _build_ctx(tmp_path)
    async with Client(build_server(ctx)) as client:
        yield Editor(ctx, client)


def _fields(dpt: str) -> list[CompoundField]:
    compound = compound_type(dpt, {})
    assert compound is not None
    return compound.fields


def _values(item: CompoundField) -> list[Any]:
    """Values of ``item``: the smallest, one between and the largest, or each option."""
    if item.kind == "enum":
        return [item.options[0], item.options[len(item.options) // 2], item.options[-1]]
    if item.kind in ("boolean", "switch"):
        return [False, True, True]
    low, high = item.minimum, item.maximum
    assert low is not None and high is not None
    if item.kind == "float":
        return [low, 0.5 if low <= 0.5 <= high else (low + high) / 2, high]
    middle = int((low + high) // 2)
    step = int(item.resolution or 1)
    return [int(low), middle - middle % step, int(high)]
