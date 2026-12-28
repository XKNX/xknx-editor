"""The import tools take a ZIP with product files, as manufacturers hand them out."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.tests.server_support import _build, _data
from xknxeditor.app.tests._product_files import (
    MASTER,
    knxprod,
    product_xml,
    release_zip,
    vd_file,
    zip_of,
)
from xknxeditor.prod.vd import archive

# pyright: reportPrivateUsage=false


@pytest.fixture(autouse=True)
def surroundings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("xknxeditor.app.master_data.master_xml_bytes", lambda: MASTER)
    monkeypatch.setattr(archive, "configured_passwords", lambda: ())


def _call(inline: bool, path: Path, data: bytes) -> tuple[str, dict[str, Any]]:
    if inline:
        encoded = base64.b64encode(data).decode()
        return "catalog_import_product_bytes", {
            "filename": path.name,
            "data_base64": encoded,
        }
    path.write_bytes(data)
    return "catalog_import_product", {"path": str(path)}


_WAYS = pytest.mark.parametrize("inline", [False, True], ids=["path", "bytes"])


@_WAYS
async def test_every_product_file_of_a_zip(tmp_path: Path, inline: bool) -> None:
    data = zip_of(
        {
            "manual.pdf": b"%PDF",
            "a.knxprod": knxprod(1),
            "sub/b.knxprod": knxprod(2),
            "bad.knxprod": b"broken",
            "old.vd5": vd_file(b"dump", "secret"),
            "House.knxproj": b"x",
        }
    )
    tool, arguments = _call(inline, tmp_path / "all.zip", data)
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        result = await _data(client, tool, **arguments)
    assert len(result["added_refs"]) == 2
    reasons = {part["name"]: part["reason"] for part in result["not_imported"]}
    assert set(reasons) == {"bad.knxprod", "old.vd5", "House.knxproj"}
    assert "password" in reasons["old.vd5"]
    assert "ETS project" in reasons["House.knxproj"]
    if inline:
        assert result["filename"] == "all.zip"


@_WAYS
async def test_a_release_and_a_plain_file_as_before(
    tmp_path: Path, inline: bool
) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        for number, data in ((1, release_zip(1)), (2, knxprod(2))):
            tool, arguments = _call(inline, tmp_path / f"{number}.zip", data)
            result = await _data(client, tool, **arguments)
            assert len(result["added_refs"]) == 1
            assert "not_imported" not in result


async def test_a_product_xml_at_a_path(tmp_path: Path) -> None:
    tool, arguments = _call(False, tmp_path / "a.xml", product_xml(1))
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        assert len((await _data(client, tool, **arguments))["added_refs"]) == 1


@_WAYS
@pytest.mark.parametrize(
    ("entries", "reason"),
    [
        ({"photo.jpg": b"x"}, "neither a .knxprod"),
        ({"House.knxproj": b"x"}, "ETS project"),
        ({"in.zip": zip_of({"a.knxprod": b"x"})}, "a ZIP inside a ZIP"),
    ],
    ids=["nothing", "project", "zip"],
)
async def test_nothing_to_import_is_an_error(
    tmp_path: Path, inline: bool, entries: dict[str, bytes], reason: str
) -> None:
    tool, arguments = _call(inline, tmp_path / "a.zip", zip_of(entries))
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        with pytest.raises(ToolError, match=reason):
            await client.call_tool(tool, arguments)
