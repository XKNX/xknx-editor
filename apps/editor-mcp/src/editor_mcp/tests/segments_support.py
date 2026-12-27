from __future__ import annotations

from typing import Any

from fastmcp import Client

from editor_mcp.tests.server_support import _data


async def _line(client: Client, address: str) -> dict[str, Any]:
    """The line "1.1" as project_topology lists it."""
    area_number, line_number = (int(part) for part in address.split("."))
    areas = (await _data(client, "project_topology"))["items"]
    return next(
        line
        for area in areas
        if area["area_number"] == area_number
        for line in area["lines"]
        if line["line_number"] == line_number
    )
