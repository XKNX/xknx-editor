"""The import tools return what of a product database could not be converted."""

from __future__ import annotations

import base64
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastmcp import Client

import xknxeditor.prod.vd as vd
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build, _build_ctx, _data
from xknxeditor.app.plugins.catalog.online_catalog import OnlineCatalogHTTPError
from xknxeditor.app.plugins.catalog.tests.vd_import_support import _vd_zip
from xknxeditor.app.tests._product_files import MASTER, knxprod, product_xml
from xknxeditor.prod.openknx import monolithic_to_knxprod
from xknxeditor.prod.vd import LeftOut, ProductWithoutProgram

# pyright: reportPrivateUsage=false


@pytest.mark.parametrize("inline", [False, True], ids=["path", "bytes"])
async def test_the_result_names_what_was_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, inline: bool
) -> None:
    product = ProductWithoutProgram("M-1_P", "Dimmer", "D-1", "Maker", None)
    # As many as there are: only the window cuts a long list short.
    parts = [
        LeftOut("program", "Dimmer v1", "Broken", (product,)),
        *(LeftOut("file", f"{n}.txt", "Broken") for n in range(30)),
    ]

    def convert(source: bytes, master_xml: bytes, **options: Any) -> bytes:
        for part in parts:
            options["left_out"](part)
        return _FIXTURE.read_bytes()

    monkeypatch.setattr(vd, "vd_to_knxprod", convert)
    monkeypatch.setattr(
        "xknxeditor.app.master_data.master_xml_bytes", lambda: b"<KNX/>"
    )
    path = tmp_path / "old.vd5"
    path.write_bytes(_vd_zip())
    if inline:
        tool = "catalog_import_product_bytes"
        data = base64.b64encode(path.read_bytes()).decode()
        arguments = {"filename": path.name, "data_base64": data}
    else:
        tool, arguments = "catalog_import_product", {"path": str(path)}
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        result = await _data(client, tool, **arguments)
        assert result["added_refs"]
        assert len(result["left_out"]) == 31
        assert result["left_out"][0] == {
            "kind": "program",
            "name": "Dimmer v1",
            "reason": "Broken",
            "products": [
                {
                    "product_ref_id": "M-1_P",
                    "name": "Dimmer",
                    "order_number": "D-1",
                    "manufacturer_name": "Maker",
                    "hardware2program_ref_id": None,
                }
            ],
        }
        # Without losses the result is as before.
        parts.clear()
        assert "left_out" not in await _data(client, tool, **arguments)


def _from_project(number: int) -> bytes:
    """The product ``number`` as a project brings it, with another application program."""
    changed = product_xml(number).replace(b'PeiType="0"', b'PeiType="1"')
    return monolithic_to_knxprod(changed, MASTER)


@pytest.mark.parametrize("inline", [False, True], ids=["path", "bytes"])
async def test_the_result_names_products_kept_from_a_project(
    tmp_path: Path, inline: bool
) -> None:
    file = knxprod(1)
    path = tmp_path / "Demo.knxprod"
    path.write_bytes(file)
    if inline:
        tool = "catalog_import_product_bytes"
        data = base64.b64encode(file).decode()
        arguments = {"filename": path.name, "data_base64": data}
    else:
        tool, arguments = "catalog_import_product", {"path": str(path)}
    ctx = _build_ctx(tmp_path)
    ctx.api.catalog.import_project_archive(_from_project(1))
    async with Client(build_server(ctx)) as client:
        result = await _data(client, tool, **arguments)
        assert result["added_refs"] == []
        assert result["differs_from_project"] == ["M-00FA_H-demo1-1_HP-A001-01-0000"]
        (product,) = ctx.api.catalog.get_products()
        await _data(
            client, "catalog_delete_product", product_ref_id=product.product_ref_id
        )
        result = await _data(client, tool, **arguments)
        assert result["added_refs"] and "differs_from_project" not in result


async def test_files_inside_a_zip_name_products_kept_from_a_project(
    tmp_path: Path,
) -> None:
    path = tmp_path / "Products.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for number in (1, 2, 3):
            archive.writestr(f"Demo{number}.knxprod", knxprod(number))
    ctx = _build_ctx(tmp_path)
    for number in (1, 2):
        ctx.api.catalog.import_project_archive(_from_project(number))
    async with Client(build_server(ctx)) as client:
        result = await _data(client, "catalog_import_product", path=str(path))
    assert result["added_refs"] == ["M-00FA_H-demo3-1_P-demo3"]
    assert result["differs_from_project"] == [
        f"M-00FA_H-demo{n}-1_HP-A00{n}-01-0000" for n in (1, 2)
    ]


async def test_a_product_of_other_hardware_is_named_apart(tmp_path: Path) -> None:
    path = tmp_path / "Demo.knxprod"
    path.write_bytes(knxprod(1))
    ctx = _build_ctx(tmp_path)
    xml = product_xml(1).replace(b"demo1", b"other1")
    changed = xml.replace(b'PeiType="0"', b'PeiType="1"')
    ctx.api.catalog.import_project_archive(monolithic_to_knxprod(changed, MASTER))
    async with Client(build_server(ctx)) as client:
        result = await _data(client, "catalog_import_product", path=str(path))
    assert "differs_from_project" not in result
    assert result["application_differs_from_project"] == [
        "M-00FA_H-other1-1_HP-A001-01-0000"
    ]


class _Online:
    """Hands out the product whose number the item is, and refuses to bundle several."""

    def cached_index(self) -> None:
        return None

    def download_product(self, ids: list[str], languages: list[str]) -> bytes:
        if len(ids) > 1:
            raise OnlineCatalogHTTPError("DownloadProduct: 400 Bad Request", 400)
        return knxprod(int(ids[0]))


async def test_downloads_name_products_kept_from_a_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    catalog = ctx.api.catalog
    for number in (1, 2):
        catalog.import_project_archive(_from_project(number))
    monkeypatch.setattr(catalog, "_online_client", _Online())
    catalog.alternative.close()
    catalog.alternative = cast(
        Any, SimpleNamespace(download=lambda entry_id: knxprod(int(entry_id)))
    )
    programs = [f"M-00FA_H-demo{n}-1_HP-A00{n}-01-0000" for n in (1, 2)]
    async with Client(build_server(ctx)) as client:
        online = "catalog_download_online_products"
        # On its own, and item by item after the bundle was refused.
        one = await _data(client, online, catalog_item_ids=["1"])
        assert one["differs_from_project"] == programs[:1]
        both = await _data(client, online, catalog_item_ids=["1", "2", "3"])
        assert both["differs_from_project"] == programs
        assert both["added_refs"] == ["M-00FA_H-demo3-1_P-demo3"]
        assert "differs_from_project" not in await _data(
            client, online, catalog_item_ids=["3"]
        )
        alternative = "catalog_alternative_download"
        result = await _data(client, alternative, entry_id="2")
        assert result["differs_from_project"] == programs[1:]
        assert "differs_from_project" not in await _data(
            client, alternative, entry_id="4"
        )
