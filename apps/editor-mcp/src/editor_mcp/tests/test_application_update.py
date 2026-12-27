"""The application update through MCP: listed, carried out as in the GUI (old defaults of
unchanged settings kept, stored values winning), and undone in one step."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build, _build_ctx, _data
from xknxeditor.app.plugins.project.tests.application_update_defaults_support import (
    NEW,
    OLD,
    STORED,
    project_with_device,
    ref,
)
from xknxeditor.app.plugins.project.tests.application_update_loads_support import (
    DEVICES,
    count_loads,
    fill_project,
)
from xknxeditor.prod import application as applications


async def test_the_update_keeps_the_old_defaults_and_undoes_in_one_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _build(tmp_path)
    project_with_device(tmp_path, monkeypatch, project)
    (device,) = project.devices
    async with Client(mcp) as client:
        listed = (await _data(client, "project_devices_with_update"))["items"]
        assert [item["node_id"] for item in listed] == [device.node_id]
        assert listed[0]["available_version"] == 2

        result = await _data(
            client, "project_update_application", node_id=device.node_id
        )
        assert (result["new_version"], result["kept"]) == (2, len(STORED))

        async def value(n: int) -> str:
            data = await _data(
                client,
                "project_get_parameter",
                node_id=device.node_id,
                parameter_ref_id=ref(NEW, n),
            )
            return data["value"]

        # Unchanged with a new default, stored, the same default in both versions.
        assert [await value(n) for n in (1, 4, 3)] == ["0", "2", "2"]

        await _data(client, "project_undo")
        (device,) = project.devices
        assert device.app is not None and device.app.id == OLD
    project.close()


async def test_the_list_of_devices_with_update_loads_no_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    budget = applications.resident_budget()
    applications.set_resident_budget(0)
    try:
        fill_project(tmp_path, ctx.api.catalog, project)
        loads = count_loads(monkeypatch)
        async with Client(build_server(ctx)) as client:
            listed = (await _data(client, "project_devices_with_update"))["items"]
        assert loads == []
        assert {
            item["name"]: (item["current_version"], item["available_version"])
            for item in listed
        } == {
            name: (version, newer)
            for name, (_, _, version, newer) in DEVICES.items()
            if newer is not None
        }
    finally:
        applications.set_resident_budget(budget)
        project.close()
