"""Whether a DALI gateway takes the automatic replacement of an ECG: the commissioner, the plan (and
with it MCP) and the button of the window give the same answer for every profile."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx
from fastmcp import Client

from editor_gui.plugins.project.tests.dali_window import DaliWindow
from editor_gui.plugins.project.tests.dali_window_support import (
    _application as _application,
)
from editor_gui.plugins.project.tests.dali_window_support import _project as _project
from editor_gui.plugins.project.tests.dali_window_support import _window as _window
from xknxeditor.app.plugins.connection.messages import S as C
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.tests.dali_window_support import (
    POST,
    REPLACE,
    TEMPLATES,
)
from xknxeditor.app.programming_dali import prepare_dali_replacement
from xknxeditor.dali import MdtDaliCommissioner, MdtDaliConnection
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.model import DaliBusState
from xknxeditor.dali.profiles import PROFILES, DaliProfile, backup_blob_name
from xknxeditor.prod.application import Application

ROOT = next(p for p in Path(__file__).parents if (p / "packages/dali").exists())
_SUPPORTED = {"mdt", "theben", "ipas", "mdt-pro64", "schneider"}


def _use(
    window: DaliWindow, monkeypatch: pytest.MonkeyPatch, profile: DaliProfile
) -> Any:
    """Make the gateway in the window one of ``profile``, with saved data."""
    device = window.device
    assert device.app is not None
    app_id = f"{profile.app_id_prefixes[0]}-0000"
    program = replace(device.app.program, id=app_id)
    app = Application(program, device.app.version, app_id.split("_")[0])
    monkeypatch.setattr(device, "app", app)
    name = backup_blob_name(profile.backup_blob_base, 0)
    data = b'<device type="gc16"><devecgs/></device>'
    if not profile.gc16:
        fixtures = ROOT / "packages/dali/tests/fixtures"
        data = (fixtures / "ipas_e64pro_backup.dat").read_bytes()
    monkeypatch.setattr(device, "binary_data", [SimpleNamespace(name=name, data=data)])
    return device


async def _commissioner_replaces(profile: DaliProfile) -> bool:
    programmer: Any = SimpleNamespace()
    commissioner = MdtDaliCommissioner(MdtDaliConnection(programmer, profile=profile))
    run: Any = AsyncMock()
    commissioner.connection.run_command = run
    commissioner.scan = AsyncMock(return_value=DaliBusState(0))
    try:
        await commissioner.replace_ecg()
    except DaliCommissioningError:
        run.assert_not_awaited()
        return False
    run.assert_awaited_once()
    return True


@pytest.mark.parametrize("profile", PROFILES, ids=lambda p: p.key)
def test_all_places_agree_whether_an_ecg_can_be_replaced(
    window: DaliWindow, monkeypatch: pytest.MonkeyPatch, profile: DaliProfile
) -> None:
    supported = profile.key in _SUPPORTED
    assert profile.supports_replacement is supported
    assert asyncio.run(_commissioner_replaces(profile)) is supported

    device = _use(window, monkeypatch, profile)
    if supported:
        assert prepare_dali_replacement(device).expected is not None
    else:
        with pytest.raises(ValueError) as refused:
            prepare_dali_replacement(device)
        assert str(refused.value) == (
            C.REFUSED_READ_ONLY if profile.read_only else M.E64_UNSUPPORTED_OPERATION
        )

    window.settle()
    assert (REPLACE in window._rects) is supported
    # The buttons around it stay.
    assert (POST in window._rects) is not profile.read_only
    assert (TEMPLATES in window._rects) is not profile.read_only


def test_a_new_profile_does_not_offer_the_replacement() -> None:
    assert not DaliProfile("new", ("M-0000_A-0000",), 6).supports_replacement


@pytest.mark.parametrize(
    ("tool", "options"),
    [
        ("project_dali_replacement_state", {}),
        ("connection_dali_replace", {"revision": ""}),
    ],
)
def test_mcp_refuses_the_replacement_without_the_bus(
    window: DaliWindow,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    tool: str,
    options: dict[str, Any],
) -> None:
    eelectron = next(p for p in PROFILES if p.key == "eelectron")
    device = _use(window, monkeypatch, eelectron)
    (tmp_path / "mcp").mkdir()
    ctx = _build_ctx(tmp_path / "mcp")
    api = replace(
        ctx.api,
        project=window.project,
        connection=window.connection,
        queue_action=window.plugin.operations.enqueue_action,
    )
    server = build_server(replace(ctx, api=api))

    async def call() -> None:
        async with Client(server) as client:
            await client.call_tool(tool, {"node_id": device.node_id, **options})

    with pytest.raises(Exception, match=M.E64_UNSUPPORTED_OPERATION):
        asyncio.run(call())
    assert window.started == 0
    assert window.gateway.sent == []
