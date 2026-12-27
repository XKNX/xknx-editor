"""The MCP tools that make a lamp or sensor blink tell the connection service, which stops it when
the project closes (see ``project/tests/test_identification_stop.py``)."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.gira_dali_support import (
    _attach_fake_gira_device,
    _FakeGiraProgrammer,
)
from editor_mcp.tests.server_support import _build_ctx
from editor_mcp.tests.siemens_dali2_commissioning_support import setup
from xknxeditor.app.identifying import Identifies


async def _marks(ctx: Any, tool: str, **arguments: Any) -> Identifies | None:
    """What the operation the tool starts says it leaves blinking."""
    marks: list[Identifies | None] = []
    stub = getattr(ctx.api.connection, _RUNNERS[tool])

    def run(device: Any, op: Any, **options: Any) -> Future[Any]:
        marks.append(getattr(op, "identifies", None))
        return stub(device, op, **options)

    setattr(ctx.api.connection, _RUNNERS[tool], run)
    try:
        async with Client(build_server(ctx)) as client:
            await client.call_tool(tool, arguments)
    finally:
        setattr(ctx.api.connection, _RUNNERS[tool], stub)
    (mark,) = marks
    return mark


_RUNNERS = {
    "connection_gira_dali_identify": "run_gira_dali",
    "connection_dali_identify": "run_dali",
    "connection_siemens_dali2_identify": "run_siemens_dali",
}


def _runner(target: Any) -> Any:
    def run(_device: Any, op: Any, **_: Any) -> Future[Any]:
        done: Future[Any] = Future()
        done.set_result(asyncio.run(op(target)))
        return done

    return run


@pytest.mark.parametrize(
    ("start", "stop", "sensors", "kind"),
    [
        ("blink", "stop", False, "ecg"),
        ("blink", "stop", True, "sensor"),
        ("emergency_ident", "emergency_ident_stop", False, "emergency"),
    ],
)
async def test_gira(
    tmp_path: Path, start: str, stop: str, sensors: bool, kind: str
) -> None:
    ctx = _build_ctx(tmp_path)
    _attach_fake_gira_device(ctx)
    connection: Any = ctx.api.connection
    connection.can_reach_bus = lambda: True
    connection.run_gira_dali = _runner(_FakeGiraProgrammer())
    tool = "connection_gira_dali_identify"
    options: dict[str, Any] = {
        "node_id": 30,
        "short_addresses": [1, 2],
        "sensors": sensors,
    }
    started = await _marks(ctx, tool, action=start, **options)
    assert started is not None
    assert list(started.starts) == [(kind, 0, 1), (kind, 0, 2)]
    stopped = await _marks(ctx, tool, action=stop, **options)
    assert stopped is not None and not stopped.starts
    assert list(stopped.stops) == list(started.starts)
    on = await _marks(ctx, tool, node_id=30, action="on", short_address=1)
    assert on is None


@pytest.mark.parametrize("what", ["slot", "group"])
async def test_mdt_and_theben(
    tmp_path: Path, what: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, int, bool]] = []

    async def blink_ecg(slot: int, start: bool) -> None:
        calls.append(("slot", slot, start))

    async def blink_group(group: int, start: bool) -> None:
        calls.append(("group", group, start))

    async def broadcast(_on: bool) -> None:
        pass

    commissioner = SimpleNamespace(
        blink_ecg=blink_ecg, blink_group=blink_group, broadcast=broadcast
    )
    ctx = _build_ctx(tmp_path)
    gateway = SimpleNamespace(
        node_id=7,
        individual_address="1.1.20",
        app=SimpleNamespace(id="M-0083_A-0153-11-ABCD"),
        binary_data=[],
    )
    monkeypatch.setattr(
        ctx.api.project, "find_device_by_node_id", lambda _node_id: gateway
    )
    connection: Any = ctx.api.connection
    connection._xknx = object()
    connection.run_dali = _runner(commissioner)
    tool = "connection_dali_identify"
    started = await _marks(ctx, tool, node_id=7, action="blink", **{what: 5})
    assert started is not None
    ((name, stop),) = started.starts.items()
    await stop(commissioner)
    assert calls == [(what, 5, True), (what, 5, False)]
    stopped = await _marks(ctx, tool, node_id=7, action="stop_blink", **{what: 5})
    assert stopped is not None and list(stopped.stops) == [name]
    assert await _marks(ctx, tool, node_id=7, action="on") is None


async def test_siemens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, gateway, commissioner, _calls = setup(tmp_path, monkeypatch)
    tool = "connection_siemens_dali2_identify"
    started = await _marks(ctx, tool, node_id=7, address=7)
    assert started is not None
    ((name, stop),) = started.starts.items()
    commissioner.identify.reset_mock()
    await stop(object())
    commissioner.identify.assert_awaited_once_with(
        7, sensors=False, start=False, mode=0, timeout=15
    )
    stopped = await _marks(ctx, tool, node_id=7, address=7, action="stop")
    assert stopped is not None and list(stopped.stops) == [name]
    # An older gateway blinks only while the operation runs.
    gateway.app.id = "M-0001_A-9A1C-01-33CF"
    older = await _marks(ctx, tool, node_id=7, address=7)
    assert older == Identifies(until_canceled=True)
