"""The address a coupler gets through the MCP tools, and the health finding of one without its
coupler address."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.project.tests._couplers import segment_of, write_products


async def test_couplers_get_the_coupler_address(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    write_products(tmp_path / "couplers.knxprod")
    ctx.api.catalog.import_knxprod(tmp_path / "couplers.knxprod")
    products = {p.name: p.product_ref_id for p in ctx.api.catalog.get_products()}
    project = ctx.api.project

    async with Client(build_server(ctx)) as client:

        async def call(tool: str, **args: Any) -> Any:
            return await _data(client, tool, **args)

        await call("project_new", path=str(tmp_path / "p.xknx"))
        first = segment_of(project, 1, 1)
        coupler = await call(
            "project_add_device",
            product_ref_id=products["line coupler"],
            segment_id=first,
        )
        assert coupler["individual_address"] == "1.1.0"
        sensor = await call(
            "project_add_device", product_ref_id=products["sensor"], segment_id=first
        )
        assert sensor["individual_address"] == "1.1.1"
        copied = await call("project_copy_device", node_id=coupler["node_id"])
        (copy,) = copied["node_ids"]
        device = project.find_device_by_node_id(copy)
        assert device is not None and device.individual_address == "1.1.2"

        area = next(a for a in project.get_areas() if a.area_number == 1)
        project.create_line(area.id, 2, "", "MT-0")
        moved = await call(
            "project_move_device_to_segment",
            node_id=copy,
            segment_id=segment_of(project, 1, 2),
        )
        assert moved["individual_address"] == "1.2.0"

        # The same in a batch, on the line a device goes to by default.
        await call("project_remove_device", node_id=coupler["node_id"])
        batch = await call(
            "project_batch",
            operations=[
                {"op": "add_device", "params": {"product_ref_id": products[name]}}
                for name in ("ip router", "line coupler")
            ],
        )
        added = [
            project.find_device_by_node_id(r["result"]["node_id"])
            for r in batch["results"]
        ]
        assert [d.individual_address for d in added if d] == ["1.1.0", "1.1.2"]

        check = "coupler_without_filter_table"
        assert (await call("project_health", checks=[check]))["count"] == 0
        router = batch["results"][0]["result"]["node_id"]
        await call("project_set_individual_address", node_id=router, address="1.1.9")
        (finding,) = (await call("project_health", checks=[check]))["items"]
        assert finding["device_node_id"] == router
        assert "1.1.0" in finding["message"]

        # From a sub-segment to the main segment of the same line.
        line = next(ln for ln in project.get_lines(area.id) if ln.line_number == 2)
        sub = project.add_segment(line.id, medium_type="MT-0")
        await call("project_move_device_to_segment", node_id=copy, segment_id=sub)
        await call("project_set_individual_address", node_id=copy, address="1.2.9")
        moved = await call(
            "project_move_device_to_segment",
            node_id=copy,
            segment_id=line.main_segment_id,
        )
        assert moved["individual_address"] == "1.2.0"
