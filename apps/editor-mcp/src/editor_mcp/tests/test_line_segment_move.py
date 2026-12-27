"""project_move_line and project_move_segment: a sub line into another area and a sub-segment
onto another line, as their "Move to" does; refusals with the editor's reasons."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp import Client

from editor_mcp.tests.segments_support import _line
from editor_mcp.tests.server_support import _FIXTURE, _build, _data


async def test_a_line_and_a_segment_move(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        area = (await _data(client, "project_create_area", area_number=2, name="B"))[
            "area_id"
        ]
        # The area comes with its main line 2.0.
        await _data(client, "project_create_line", area_id=area, line_number=1)
        line = await _line(client, "1.1")
        segment = (await _data(client, "project_add_segment", line_id=line["id"]))["id"]
        # 2.1 is taken: the line becomes 2.2, with its segment.
        moved = await _data(
            client, "project_move_line", line_id=line["id"], area_id=area
        )
        assert (moved["address"], moved["area_id"]) == ("2.2", area)
        assert [s["id"] for s in moved["segments"]] == [segment]
        # The segment onto 2.1.
        target = await _line(client, "2.1")
        landed = await _data(
            client, "project_move_segment", segment_id=segment, line_id=target["id"]
        )
        assert landed["address"] == "2.1"
        assert [(s["id"], s["number"]) for s in landed["segments"]] == [(segment, 1)]
        assert (await _line(client, "2.2"))["segments"] == []
        await _data(client, "project_undo")
        assert [s["id"] for s in (await _line(client, "2.2"))["segments"]] == [segment]
        # A main line stays, and a line is moved only into another area.
        main = await _line(client, "2.0")
        with pytest.raises(Exception, match="main line cannot be moved"):
            await client.call_tool(
                "project_move_line", {"line_id": main["id"], "area_id": area}
            )
        with pytest.raises(Exception, match="already assigned to an area"):
            await client.call_tool(
                "project_move_line", {"line_id": line["id"], "area_id": area}
            )
        with pytest.raises(Exception, match="main segment cannot be moved"):
            await client.call_tool(
                "project_move_segment",
                {"segment_id": main["main_segment_id"], "line_id": target["id"]},
            )


async def test_undo_gives_every_device_of_a_moved_line_its_address(
    tmp_path: Path,
) -> None:
    """Also with only some of its devices loaded: the undo then restores their loaded state."""
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        for name in ("A", "B", "C"):
            await _data(
                client,
                "project_add_device",
                product_ref_id=product["product_ref_id"],
                name=name,
            )
        pid = project._pid  # pyright: ignore[reportPrivateUsage]
        assert pid is not None
        second = project.devices[1].node_id
        project._svc.set_device_commissioning(  # pyright: ignore[reportPrivateUsage]
            pid, second, individual_address_loaded=True, download=True
        )

        async def addresses() -> list[str]:
            devices = (await _data(client, "project_list_devices"))["items"]
            return sorted(d["individual_address"] for d in devices)

        area = (await _data(client, "project_create_area", area_number=3, name="C"))[
            "area_id"
        ]
        line = await _line(client, "1.1")
        await _data(client, "project_move_line", line_id=line["id"], area_id=area)
        assert await addresses() == ["3.1.1", "3.1.2", "3.1.3"]
        await _data(client, "project_undo")
        assert await addresses() == ["1.1.1", "1.1.2", "1.1.3"]
        await _data(client, "project_redo")
        assert await addresses() == ["3.1.1", "3.1.2", "3.1.3"]
