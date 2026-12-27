"""Products that came with a project without ``Catalog.xml``, over MCP."""

from __future__ import annotations

from pathlib import Path

from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.catalog.tests._catalog_window import BLACK, OLD, WHITE
from xknxeditor.app.plugins.catalog.tests.project_products_support import (
    project_archive,
)


async def test_a_projects_power_supply_is_listed_and_added(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    ctx.api.catalog.import_project_archive(
        project_archive((BLACK, OLD), needs_none=True)
    )
    async with Client(build_server(ctx)) as client:
        (product,) = (await _data(client, "catalog_list_products"))["items"]
        assert (product["product_ref_id"], product["name"]) == (BLACK, "Black")
        assert product["application_id"] is None
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "project_add_device", product_ref_id=BLACK)
        assert len(ctx.api.project.devices) == 1
    ctx.api.project.close()


async def test_a_projects_product_is_listed_added_and_deleted(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    ctx.api.catalog.import_project_archive(project_archive((WHITE, OLD), (BLACK, OLD)))
    async with Client(build_server(ctx)) as client:
        listed = await _data(client, "catalog_list_products", name_contains="5192 01")
        assert listed["count"] == 1
        product = listed["items"][0]
        assert (product["name"], product["order_number"]) == ("Black", "5192 01")
        assert product["application_version"] == 33
        assert product["hardware2program_ref_id"] == OLD

        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "project_add_device", product_ref_id=BLACK)
        assert len(ctx.api.project.devices) == 1

        for ref in (BLACK, WHITE):
            deleted = await _data(client, "catalog_delete_product", product_ref_id=ref)
            assert deleted["affected_devices"] == 0
            assert deleted["removed_programs"] == deleted["removed_files"] == []
        assert (await _data(client, "catalog_list_products"))["count"] == 0
        assert len(ctx.api.project.devices) == 1
        assert ctx.api.project.unloaded_devices == []
    ctx.api.project.close()
