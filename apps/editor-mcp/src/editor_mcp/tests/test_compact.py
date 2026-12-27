"""project_compact over MCP: the preview names what is removed, and a refusal says why."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.tests.server_support import _build, _data
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.product_data import zip_members

# pyright: reportPrivateUsage=false

_M = "M-0083"
_HARDWARE = (
    '<KNX xmlns="http://knx.org/xml/project/23"><ManufacturerData>'
    f'<Manufacturer RefId="{_M}"><Hardware><Hardware Id="{_M}_H-1" Name="One"><Products>'
    f'<Product Id="{_M}_H-1_P-1" Text="Dimmer"/></Products><Hardware2Programs>'
    f'<Hardware2Program Id="{_M}_H-1_HP-1"/></Hardware2Programs></Hardware></Hardware>'
    "</Manufacturer></ManufacturerData></KNX>"
)


def _store_unused(project: ProjectService) -> None:
    assert project._pid is not None
    data = zip_members(
        {f"{_M}/Hardware.xml": _HARDWARE.encode(), f"{_M}/{_M}_A-1.xml": b"<KNX/>"}
    )
    project._svc.store_product_rows(
        project._pid, {f"{_M}_H-1_HP-1": ([f"{_M}_H-1_P-1"], data)}
    )


async def test_the_preview_names_what_is_removed(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        _store_unused(project)
        preview = await _data(client, "project_compact")
        assert project._pid is not None
        assert project._svc.stored_products(project._pid)
        done = await _data(client, "project_compact", dry_run=False)
        again = await _data(client, "project_compact")
    assert (preview["status"], done["status"]) == ("analysed", "compacted")
    assert done["removed"] == preview["removed"]
    assert preview["removed"] == {
        "application_programs": [f"{_M}_A-1"],
        "products": [f"{_M}_H-1_P-1"],
        "hardware": [f"{_M}_H-1"],
        "catalog_items": [],
        "baggages": [],
        "manufacturers": [_M],
    }
    assert not project._svc.stored_products(project._pid)
    assert again["nothing_unused"]
    project.close()


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="permissions do not stop this user from writing",
)
@pytest.mark.parametrize("unused", [True, False])
async def test_a_write_protected_project_is_refused(
    tmp_path: Path, unused: bool
) -> None:
    """Also with nothing to remove, when only the file would be shrunk."""
    mcp, project = _build(tmp_path)
    path = tmp_path / "p.xknx"
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        if unused:
            _store_unused(project)
        project.close()
        path.chmod(0o444)
        await _data(client, "project_open", path=str(path))
        with pytest.raises(ToolError, match="write-protected"):
            await client.call_tool("project_compact", {"dry_run": False})
    assert project._pid is not None
    assert bool(project._svc.stored_products(project._pid)) is unused
    project.close()


async def test_without_a_project_it_is_refused(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        with pytest.raises(ToolError):
            await client.call_tool("project_compact", {})
