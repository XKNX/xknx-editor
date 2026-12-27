import asyncio
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import AsyncMock

from editor_mcp.tests.server_support import _build_ctx
from xknxeditor.app.plugins.project.tests.siemens_dali2_support import APP, inventory
from xknxeditor.dali.siemens_dali2 import ColorTemperatureState, GearState, RgbwState


def setup(tmp_path, monkeypatch):
    ctx = _build_ctx(tmp_path)
    gateway = SimpleNamespace(
        node_id=7, individual_address="1.1.20", app=SimpleNamespace(id=APP)
    )
    project = ctx.api.project
    monkeypatch.setattr(project, "find_device_by_node_id", lambda _: gateway)
    monkeypatch.setattr(type(project), "devices", property(lambda _: [gateway]))
    monkeypatch.setattr(ctx.api.connection, "can_reach_bus", lambda: True)
    commissioner = SimpleNamespace(
        read_cached=AsyncMock(return_value=inventory()),
        discover=AsyncMock(return_value=inventory()),
        identify=AsyncMock(),
        identify_legacy=AsyncMock(),
        change_short_address=AsyncMock(return_value=inventory()),
        read_gear_state=AsyncMock(return_value=GearState(1, 7, 2, None, 0, 1)),
        set_level=AsyncMock(return_value=GearState(1, 7, 0, 180, 0, 0)),
        color_temperature=AsyncMock(return_value=ColorTemperatureState(1, 7, 370)),
        rgbw=AsyncMock(return_value=RgbwState(1, 7, 12, 34, 56, 78)),
    )
    monkeypatch.setattr(
        "xknxeditor.app.programming_siemens_dali2.SiemensDali2Commissioner",
        lambda *args: commissioner,
    )
    calls = []

    def run(device, op, *, writes=False):
        calls.append((device, op, writes))
        future = Future()
        try:
            future.set_result(asyncio.run(op(object())))
        except Exception as exc:
            future.set_exception(exc)
        return future

    monkeypatch.setattr(ctx.api.connection, "run_siemens_dali", run)
    return ctx, gateway, commissioner, calls
