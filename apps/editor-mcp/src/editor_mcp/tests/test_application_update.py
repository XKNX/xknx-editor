"""The application update through MCP: listed, carried out as in the GUI (old defaults of
unchanged settings kept, stored values winning), and undone in one step."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build, _build_ctx, _data
from xknxeditor.app.device import device_label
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


async def test_several_devices_are_updated_in_one_step(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    fill_project(tmp_path, ctx.api.catalog, project)
    ids = {device.name: device.node_id for device in project.devices}
    address = {d.node_id: d.individual_address for d in project.devices}
    versions = {d.node_id: d.app and d.app.id for d in project.devices}
    several, not_first, newest, only, oem = (
        ids[name]
        for name in (
            "Several newer versions",
            "Not the first version",
            "Newest version",
            "Only version",
            "OEM product",
        )
    )
    # Being programmed while the others are updated.
    project.set_programming_guard(
        lambda node: "it is being programmed" if node in (None, oem) else None
    )
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client,
            "project_update_application",
            node_ids=[several, newest, oem],
            device_addresses=[address[not_first], address[only]],
        )
        assert result.pop("note").startswith("project updated")
        lost = {
            key: list[str]()
            for key in (
                "parameters",
                "links",
                "group_objects",
                "channels",
                "plugin_data",
            )
        }
        assert result == {
            "updated": [
                {
                    "node_id": node_id,
                    "new_version": 3,
                    "kept": 0,
                    "dropped": 0,
                    "removed": lost,
                }
                for node_id in (several, not_first)
            ],
            "without_update": [newest, only],
            "not_updated": [{"node_id": oem, "reason": "it is being programmed"}],
            # Version 4 replaces 3 only.
            "update_again": [several, not_first],
        }
        # Alone, the refusal is the error.
        with pytest.raises(ToolError, match="it is being programmed"):
            await _data(client, "project_update_application", node_id=oem)
        with pytest.raises(ToolError, match="no newer application version"):
            await _data(client, "project_update_application", node_id=newest)

        await _data(client, "project_undo")
        assert {d.node_id: d.app and d.app.id for d in project.devices} == versions
        nothing = await _data(client, "project_update_application", node_ids=[only])
        assert (nothing["updated"], nothing["note"]) == ([], "nothing was changed")
    project.close()


async def test_which_devices_to_update_has_to_be_clear(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    fill_project(tmp_path, ctx.api.catalog, project)
    start = project.cursor
    node_id = next(
        d.node_id for d in project.devices if d.name == "Several newer versions"
    )
    async with Client(build_server(ctx)) as client:
        for given, message in (
            ({"node_id": node_id, "node_ids": [node_id]}, "not both"),
            ({"node_ids": []}, "at least one device"),
            # One that does not exist: none is updated.
            ({"node_ids": [node_id, 9999]}, "no device with node_id 9999"),
        ):
            with pytest.raises(ToolError, match=message):
                await _data(client, "project_update_application", **given)
    assert project.cursor == start
    project.close()


async def test_the_results_can_be_read_again(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    fill_project(tmp_path, ctx.api.catalog, project)
    ids = {device.name: device.node_id for device in project.devices}
    first, newest = ids["Not the first version"], ids["Newest version"]
    several = ids["Several newer versions"]
    names = {d.node_id: device_label(d) for d in project.devices}
    async with Client(build_server(ctx)) as client:

        async def results() -> list[Any]:
            data = await _data(client, "project_application_update_results")
            assert data["count"] == len(data["items"])
            return data["items"]

        assert await results() == []
        one = await _data(client, "project_update_application", node_id=first)
        project.set_programming_guard(
            lambda node: "it is being programmed" if node in (None, several) else None
        )
        # In the window.
        project.update_applications([newest, several])
        project.set_programming_guard(lambda _node: None)
        refused, updated = await results()
        assert refused["updated"] == []
        assert refused["without_update"] == [{"node_id": newest, "name": names[newest]}]
        assert refused["not_updated"] == [
            {
                "node_id": several,
                "name": names[several],
                "reason": "it is being programmed",
            }
        ]
        one.pop("note")
        assert updated["updated"] == [{**one, "name": names[first]}]
        assert datetime.fromisoformat(updated["time"]).utcoffset() == timedelta(0)
        await _data(client, "project_undo")
        assert [r["undone"] for r in await results()] == [False, True]
        await _data(client, "project_redo")
        assert [r["undone"] for r in await results()] == [False, False]
    project.close()
