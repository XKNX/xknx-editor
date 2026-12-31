"""MCP tells the bus current of a line, and what Health finds about it, as numbers."""

from __future__ import annotations

from pathlib import Path

from fastmcp import Client

from editor_mcp.tests.security_tables_full_support import _server
from editor_mcp.tests.server_support import _data
from xknxeditor.app.plugins.project.tests._couplers import (
    add,
    open_project,
    segment_of,
)
from xknxeditor.proj.core.medium import MEDIUM_TP


async def test_the_element_and_health_give_the_same_numbers(tmp_path: Path) -> None:
    project = open_project(tmp_path)
    segment = segment_of(project, 1, 1)
    line = next(
        ln.id
        for area in project.get_areas()
        for ln in project.get_lines(area.id)
        if ln.main_segment_id == segment
    )

    async def element(client: Client, kind: str, element_id: int) -> tuple[str, object]:
        found = await _data(
            client, "project_get_element", kind=kind, element_id=element_id
        )
        return found["bus_current"], found["bus_currents"]

    async with Client(_server(tmp_path, project)) as client:
        for number, product in enumerate(("actuator", "actuator", "sensor"), 1):
            add(project, product, segment, address=number)
        numbers: dict[str, object] = {
            "needed_ma": 710.0,
            "known_ma": 700.0,
            "supplied_ma": None,
            "power_supplies": 0,
        }
        assert await element(client, "line", line) == ("710 mA (estimated)", numbers)
        check = {"checks": ["bus_current_too_low"]}
        assert (await _data(client, "project_health", **check))["count"] == 0

        add(project, "power supply", segment, address=4)
        numbers |= {"supplied_ma": 640.0, "power_supplies": 1}
        shown = ("710 mA (estimated) of 640 mA", numbers)
        assert await element(client, "line", line) == shown
        (item,) = (await _data(client, "project_health", **check))["items"]
        assert item["bus_currents"] == numbers
        assert (item["line_id"], item["segment_id"]) == (line, segment)
        assert (item["severity"], item["category"]) == ("warning", "bus-current")

        annex = project.add_segment(line, "Annex", MEDIUM_TP)
        assert annex is not None
        nothing = {"needed_ma": 0.0, "known_ma": 0.0}
        nothing |= {"supplied_ma": None, "power_supplies": 0}
        assert await element(client, "segment", annex) == ("-", nothing)

        await _data(client, "project_health_set_checks_hidden", **check)
        listed = await _data(client, "project_health", include_hidden=False, **check)
        assert listed["count"] == 0
    project.close()
