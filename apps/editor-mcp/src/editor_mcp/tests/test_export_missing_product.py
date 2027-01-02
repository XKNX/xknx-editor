"""An export over MCP names the devices whose product no file of the catalog has."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from packages.catalog.tests.variants_support import (
    APP,
    BLACK,
    PROGRAM,
    WHITE,
    black,
    white,
)


@pytest.mark.parametrize("imported", [True, False])
async def test_a_device_without_its_product_is_named(
    tmp_path: Path, imported: bool
) -> None:
    ctx = _build_ctx(tmp_path)
    catalog, project = ctx.api.catalog, ctx.api.project
    for name, content in (("white", white()), ("black", black())):
        file = tmp_path / f"{name}.knxprod"
        file.write_bytes(content)
        catalog.import_knxprod(file)
    path = tmp_path / "p.xknx"
    project.new(path)
    app = catalog.get_application(APP)
    assert app is not None
    node_id = project.add_device(BLACK, PROGRAM, "Button", app)
    project.close()
    if not imported:
        source = catalog.get_product_source(BLACK, PROGRAM)
        assert source is not None
        Path(source[0]).unlink()
        catalog.refresh()
        with sqlite3.connect(path) as db:
            db.execute("DELETE FROM product_data")
    project.open(path)
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client, "project_export_knxproj", dest=str(tmp_path / "out.knxproj")
            )
    finally:
        project.close()
    if imported:
        assert "missing_product" not in result["ets_result"]["reasons"]
        assert result["status"] == "exported" and "missing_products" not in result
        return
    assert result["status"] == "incomplete"
    # Whether ETS takes it is not known. (Without a signing key here, that comes first.)
    assert result["ets_result"]["opens"] != "yes"
    (missing,) = result["missing_products"]
    assert missing["node_id"] == node_id
    assert missing["product_ref_id"] == BLACK
    assert "Button" in missing["device"]


async def test_a_damaged_product_file_is_named(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    catalog, project = ctx.api.catalog, ctx.api.project
    file = tmp_path / "white.knxprod"
    file.write_bytes(white())
    catalog.import_knxprod(file)
    path = tmp_path / "p.xknx"
    project.new(path)
    app = catalog.get_application(APP)
    assert app is not None
    project.add_device(WHITE, PROGRAM, "Button", app)
    project.close()
    source = catalog.get_program_source(PROGRAM)
    assert source is not None
    Path(source[0]).write_bytes(b"damaged")
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM product_data")
    project.open(path)
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client, "project_export_knxproj", dest=str(tmp_path / "out.knxproj")
            )
    finally:
        project.close()
    assert result["damaged_product_files"] == [source[0]]
    assert result["status"] == "incomplete"
