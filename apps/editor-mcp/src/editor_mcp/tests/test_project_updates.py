"""Project changes made through the GUI service reach MCP subscribers."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastmcp import Client
from mcp.client.subscriptions import ResourceUpdated

from editor_mcp.tests.server_support import _build, _data
from editor_mcp.tools.project import PROJECT_URI
from packages.proj.tests.project_model_fixture import knxproj_fixture
from xknxeditor.app.runtime.projects import ProjectFiles


async def test_project_updates(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with (
        Client(mcp) as client,
        client.listen(resource_subscriptions=[PROJECT_URI]) as updates,
    ):

        async def check(name: str | None) -> None:
            content = await client.read_resource(PROJECT_URI)
            status = await _data(client, "project_status")
            assert json.loads(content[0].text) == {
                "open": name is not None,
                "name": name,
                "project_revision": status["project_revision"],
            }

        async def updated(name: str | None) -> None:
            assert await asyncio.wait_for(anext(updates), 30) == ResourceUpdated(
                uri=PROJECT_URI
            )
            await check(name)

        await check(None)
        project.new(tmp_path / "first.xknx", name="First")
        await updated("First")
        project.set_project_name("Renamed")
        await updated("Renamed")
        project.selected_space_id = 1
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(anext(updates), 0.1)
        assert project.undo()
        await updated("First")
        assert project.redo()
        await updated("Renamed")
        await asyncio.to_thread(project.new, tmp_path / "second.xknx", name="Second")
        await updated("Second")
        project.close()
        await updated(None)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(anext(updates), 0.1)


async def test_background_switch_is_readable_on_update(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    first = tmp_path / "first.xknx"
    project.new(first, name="First")
    project.new(tmp_path / "second.xknx", name="Second")
    async with (
        Client(mcp) as client,
        client.listen(resource_subscriptions=[PROJECT_URI]) as updates,
        asyncio.TaskGroup() as group,
    ):
        files = ProjectFiles(project, lambda _: None, project.prepare_views)
        group.create_task(asyncio.to_thread(files.open, first))
        assert await asyncio.wait_for(anext(updates), 30) == ResourceUpdated(
            uri=PROJECT_URI
        )
        content = await client.read_resource(PROJECT_URI)
        assert json.loads(content[0].text)["name"] == "First"
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(anext(updates), 0.1)


def test_switch_wakes_once_and_unsubscribe_is_idempotent(tmp_path: Path) -> None:
    _, project = _build(tmp_path)
    project.new(tmp_path / "first.xknx")
    changes: list[str] = []
    unsubscribe = project.subscribe_changes(
        lambda: changes.append(project.project_revision)
    )
    project.new(tmp_path / "second.xknx")
    assert changes == [project.project_revision]
    unsubscribe()
    unsubscribe()
    project.close()
    assert len(changes) == 1


def test_import_signals_once_after_preparing_views(tmp_path: Path) -> None:
    _, project = _build(tmp_path)
    project.new(tmp_path / "first.xknx")
    events: list[str] = []
    files = ProjectFiles(project, lambda _: None, lambda: events.append("prepared"))
    unsubscribe = project.subscribe_changes(lambda: events.append("updated"))
    files.import_knxproj(
        knxproj_fixture(),
        tmp_path / "imported.xknx",
        password=None,
        project_password=None,
    )
    unsubscribe()
    project.close()
    assert events == ["prepared", "updated"]
