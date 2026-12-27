"""How long the MCP tools wait for an MDT symbol transfer before canceling it."""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.project_tools_support import _device
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from editor_mcp.tools import connection as connection_tools
from editor_mcp.tools.project_tools import symbol_timeout
from xknxeditor.app.programming_mdt import SymbolReadTarget

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

# An application of the Glass Push Button II Smart: 36 symbol slots.
_SMART_APP = "M-0083_A-008A-11-1234"


def test_a_given_timeout_is_kept_and_the_default_grows_with_the_symbols() -> None:
    assert symbol_timeout(42.0, 36) == 42.0
    assert symbol_timeout(None, 1) == 190.0
    # The whole library of a Glass Push Button II Smart: about 6 s per symbol on a tunnel.
    assert symbol_timeout(None, 36) == 540.0
    assert symbol_timeout(None, 36) > 2 * 6 * 36


def _done(result: Any) -> Future[Any]:
    future: Future[Any] = Future()
    future.set_result(result)
    return future


def _record_timeouts(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    timeouts: list[float] = []

    def await_operation(
        service: Any, future: Future[Any], timeout: float, what: str
    ) -> Any:
        timeouts.append(timeout)
        return future.result()

    monkeypatch.setattr(connection_tools, "await_operation", await_operation)
    return timeouts


@pytest.mark.parametrize(
    ("symbols", "args", "expected"),
    [
        (36, {"include_defaults": True}, 540.0),
        (3, {}, 210.0),
        (36, {"include_defaults": True, "timeout": 900}, 900.0),
    ],
)
async def test_programming_waits_by_the_number_of_symbols(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    symbols: int,
    args: dict[str, Any],
    expected: float,
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    timeouts = _record_timeouts(monkeypatch)
    payload = {slot: bytes(516) for slot in range(symbols)}
    monkeypatch.setattr(
        project, "mdt_symbol_payload", lambda node_id, include_defaults: payload
    )
    monkeypatch.setattr(
        ctx.api.connection,
        "run_mdt_symbols",
        lambda device, symbols, *, writes, synchronize: _done(len(symbols)),
    )
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _device(client, "1.1.3")
        written = await _data(
            client, "project_program_mdt_symbols", device_address="1.1.3", **args
        )
    assert written == {"written": symbols}
    assert timeouts == [expected]


async def test_comparing_keeps_its_own_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    timeouts = _record_timeouts(monkeypatch)
    payload = {slot: bytes(516) for slot in range(36)}
    monkeypatch.setattr(
        project, "mdt_symbol_payload", lambda node_id, include_defaults: payload
    )
    monkeypatch.setattr(
        ctx.api.connection,
        "run_mdt_symbols",
        lambda device, symbols, *, writes, synchronize: _done(
            dict.fromkeys(symbols, True)
        ),
    )
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _device(client, "1.1.3")
        await _data(client, "project_compare_mdt_symbols", device_address="1.1.3")
        await _data(client, "project_synchronize_mdt_symbols", device_address="1.1.3")
    assert timeouts == [120.0, 120.0]


@pytest.mark.parametrize(
    ("app", "args", "expected"),
    [
        (_SMART_APP, {}, 540.0),
        ("M-0083_A-0054-10-1234", {}, 380.0),
        (_SMART_APP, {"timeout": 60}, 60.0),
    ],
)
async def test_reading_waits_by_the_symbol_slots_of_the_device(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    app: str,
    args: dict[str, Any],
    expected: float,
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    timeouts = _record_timeouts(monkeypatch)
    applied: list[dict[int, bytes]] = []
    monkeypatch.setattr(
        project,
        "prepare_mdt_symbol_read",
        lambda node_id: SymbolReadTarget(0, node_id, "1.1.3", app, ()),
    )
    monkeypatch.setattr(
        project,
        "apply_mdt_symbol_read",
        lambda target, symbols: applied.append(symbols),
    )
    monkeypatch.setattr(project, "mdt_symbols", lambda node_id: {"symbols": []})
    monkeypatch.setattr(
        ctx.api.connection, "read_mdt_symbols", lambda device: _done({0: b"\x00"})
    )
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _device(client, "1.1.3")
        view = await _data(
            client, "project_read_mdt_symbols", device_address="1.1.3", **args
        )
    assert view == {"symbols": []}
    assert applied == [{0: b"\x00"}]
    assert timeouts == [expected]
