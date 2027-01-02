"""An MCP server with a simulated DALI gateway, for the tests of its tools."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx
from xknxeditor.app.plugins.project.tests.dali_window import Gateway

_GROUPS = "connection_dali_program_groups"
_SCENES = "connection_dali_program_scenes"


class _Editor:
    """An MCP server for a project with one gateway of two channels."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ctx = _build_ctx(tmp_path)
        self.service: Any = self.ctx.api.connection
        self.project: Any = self.ctx.api.project
        self.gateway = Gateway()
        self.started = 0
        self.saved: list[tuple[int, dict[int, int], list[int]]] = []
        self.device = SimpleNamespace(
            node_id=7,
            name="Gateway",
            individual_address="1.1.20",
            app=SimpleNamespace(id="M-0083_A-0155-11-FA68"),
            binary_data=[],
            dynamic_ui=None,
        )
        monkeypatch.setattr(self.service, "_xknx", object())
        monkeypatch.setattr(
            self.project, "find_device_by_node_id", {7: self.device}.get
        )
        monkeypatch.setattr(
            self.project,
            "get_device_info",
            lambda _: SimpleNamespace(order_number="SCN-DA642"),
        )
        monkeypatch.setattr(
            "xknxeditor.app.programming_dali.run_dali_operation",
            lambda _xknx, _address, _security, channel, op, **_: (op, channel),
        )
        # No coupler on the way.
        monkeypatch.setattr(
            self.service, "_over_route", lambda _device, operation: operation(None)
        )
        monkeypatch.setattr(self.service, "run_async", self._run)
        monkeypatch.setattr(
            "xknxeditor.app.programming_dali.persist_dali_backup", self._persist
        )
        self.server = build_server(self.ctx)

    def _run(self, operation: tuple[Any, int]) -> Future[Any]:
        op, channel = operation
        self.started += 1
        future: Future[Any] = Future()
        try:
            future.set_result(asyncio.run(op(self.gateway.on(channel))))
        except Exception as exc:
            future.set_exception(exc)
        return future

    def _persist(
        self,
        _project: Any,
        _device: Any,
        _scan: Any,
        assignments: list[Any],
        scenes: list[Any],
        channel: int,
        **_: Any,
    ) -> bool:
        groups = {a.slot: a.group_index for a in assignments}
        self.saved.append((channel, groups, [s.index for s in scenes]))
        return True
