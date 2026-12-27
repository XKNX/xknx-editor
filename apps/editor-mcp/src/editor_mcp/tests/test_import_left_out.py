"""The import tools return what of a product database could not be converted."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

import xknxeditor.prod.vd as vd
from editor_mcp.tests.server_support import _FIXTURE, _build, _data
from xknxeditor.app.plugins.catalog.tests.vd_import_support import _vd_zip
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
