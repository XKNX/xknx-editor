"""Two editors with the same project open: project_open tells it, and an edit is refused once the
other editor has changed the project, until it is opened again."""

from __future__ import annotations

import os
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui import instances
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.mcp.server import build_server
from xknxeditor.download.download import DownloadResult

from .test_server import _FIXTURE, _build_ctx, _data


def _other_editor(folder: Path, project: Path) -> instances.Registry:
    """Another running editor with ``project`` open."""
    registry = instances.Registry("desktop", "", lambda _: None, folder)
    registry.set_project(str(project))
    return registry


async def test_open_tells_that_another_editor_has_the_project_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entries = tmp_path / "instances"
    monkeypatch.setattr(instances, "_folder", lambda: entries)
    path, elsewhere = tmp_path / "house.xknx", tmp_path / "elsewhere.xknx"
    async with Client(build_server(_build_ctx(tmp_path))) as client:
        for project in (path, elsewhere):
            await _data(client, "project_new", path=str(project))
        other = _other_editor(entries, path)
        try:
            # The other editor is this process here, which does not count itself.
            pid = os.getpid()
            monkeypatch.setattr(instances.os, "getpid", lambda: pid + 1)
            opened = await _data(client, "project_open", path=str(path))
            (notice,) = opened["notices"]
            assert "house.xknx is already open in another XKNX Editor" in notice
            opened = await _data(client, "project_open", path=str(elsewhere))
            assert opened["notices"] == []
        finally:
            other.close()
        assert (await _data(client, "project_open", path=str(path)))["notices"] == []


async def test_an_edit_is_refused_after_another_editor_has_changed_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folders = [tmp_path / name for name in ("a", "b")]
    for folder in folders:
        folder.mkdir()
    path = str(tmp_path / "house.xknx")
    servers = [build_server(_build_ctx(folder)) for folder in folders]
    async with Client(servers[0]) as ours, Client(servers[1]) as theirs:
        await _data(ours, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(ours, "catalog_list_products"))["items"][0]
        await _data(ours, "project_new", path=path)
        await _data(
            ours, "project_add_device", product_ref_id=product["product_ref_id"]
        )
        await _data(theirs, "project_open", path=path)
        await _data(theirs, "project_create_group_address", name="theirs")
        for tool, arguments in (
            ("project_create_group_address", {"name": "ours"}),
            ("project_undo", {}),
            ("project_redo", {}),
        ):
            with pytest.raises(ToolError, match="another editor has changed"):
                await _data(ours, tool, **arguments)
        # A batch says so too, and has nothing to take back.
        batch = await _data(
            ours,
            "project_batch",
            operations=[{"op": "create_group_address", "params": {"name": "ours"}}],
        )
        assert "another editor has changed" in batch["results"][0]["error"]

        # Reading goes on, and no device is written.
        assert (await _data(ours, "project_status"))["open"]
        monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
        (device,) = (await _data(ours, "project_list_devices"))["items"]
        for tool, arguments in (
            ("connection_program_device", {}),
            ("connection_assign_individual_address", {}),
            ("connection_master_reset_device", {"reset": "RESET_LINKS"}),
        ):
            with pytest.raises(ToolError, match="another editor has changed"):
                await _data(ours, tool, node_id=device["node_id"], **arguments)

        await _data(ours, "project_open", path=path)
        await _data(ours, "project_create_group_address", name="ours")
        listed = await _data(ours, "project_list_group_addresses")
        assert [ga["name"] for ga in listed["items"]] == ["theirs", "ours"]


async def test_the_tool_key_of_a_download_is_stored_when_the_rest_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other editor changes the project while the download runs."""
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    path = str(tmp_path / "house.xknx")
    ctx, other = _build_ctx(tmp_path / "a"), _build_ctx(tmp_path / "b")
    async with Client(build_server(ctx)) as ours, Client(build_server(other)) as theirs:
        await _data(ours, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(ours, "catalog_list_products"))["items"][0]
        await _data(ours, "project_new", path=path)
        ctx.api.project.set_project_password("secret")
        node_id = (
            await _data(
                ours, "project_add_device", product_ref_id=product["product_ref_id"]
            )
        )["node_id"]
        await _data(
            ours, "project_set_secure_commissioning", node_id=node_id, activated=True
        )
        await _data(theirs, "project_open", path=path, password="secret")

        def program(*_args: Any, **_kwargs: Any) -> Future[Any]:
            other.api.project.create_group_address("1/1/1", "theirs")
            done: Future[Any] = Future()
            done.set_result(DownloadResult(tool_key_loaded=True, secured=True))
            return done

        monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
        monkeypatch.setattr(ctx.api.connection, "program_device", program)
        with pytest.raises(ToolError, match="another editor has changed"):
            await _data(ours, "connection_program_device", node_id=node_id)

        project = ctx.api.project
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        keys = project.device_keys(device)
        assert keys is not None and keys.loaded_tool_key == keys.tool_key is not None
