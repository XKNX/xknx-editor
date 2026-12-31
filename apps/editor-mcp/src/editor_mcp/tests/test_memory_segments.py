"""project_memory_segments lists the group tables a full download writes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastmcp import Client

from editor_mcp.tests.server_support import _build, _data
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.tests.planned_memory_support import (
    APP,
    link,
    packed_application,
)


async def test_the_segments_hold_the_tables_and_name_what_is_open(
    tmp_path: Path,
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        app = packed_application()
        assert project.add_device("P-1", "HP-1", "A", app, address=5) is not None
        node = project.devices[0].node_id

        async def addresses() -> dict[str, Any]:
            listing = await _data(client, "project_memory_segments", node_id=node)
            return listing | {"segments": {s["id"]: s for s in listing["segments"]}}

        listing = await addresses()
        assert listing["tables_error"] is None
        table = listing["segments"][f"{APP}_AS-4000"]
        assert (table["address"], table["size"]) == (0x4000, 64)
        assert table["planned"][:8] == "01000000"
        # The device's own address, then all behind the packed association table's count.
        assert table["undetermined"] == [
            {"offset": 1, "size": 2},
            {"offset": 4, "size": 60},
        ]
        link(project, node, 2, "5/0/1")
        table = (await addresses())["segments"][f"{APP}_AS-4000"]
        assert table["planned"][:16] == "0200002801010102"
        assert table["undetermined"][-1] == {"offset": 8, "size": 56}

        project.park_device(node)
        listing = await addresses()
        assert listing["tables_error"] == S.MEMORY_TABLES_NO_ADDRESS
        table = listing["segments"][f"{APP}_AS-4000"]
        assert table["planned"] == "00" * 64
        assert table["undetermined"] == [{"offset": 0, "size": 64}]
    project.close()
