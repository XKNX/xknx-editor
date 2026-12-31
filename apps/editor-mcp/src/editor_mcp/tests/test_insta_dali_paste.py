"""Pasting a configuration over MCP onto a Gira / Insta DALI gateway that has lamps."""

from __future__ import annotations

from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.gira_dali import read_project_line
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.insta_gateway_support import (
    insta_gateway_app,
    long_addresses,
)


async def test_the_lamps_of_the_target_stay_and_it_is_told(tmp_path, monkeypatch):
    app = insta_gateway_app(1)
    monkeypatch.setattr(ProjectService, "_resolve_app", lambda *_args: app)
    monkeypatch.setattr(ProjectService, "_application_source", lambda *_args: None)
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "insta_mcp.xknx")

    def gateway(name: str, lamp: int | None) -> int:
        node_id = project.add_device("P-1", "HP-1", name, app)
        if lamp is not None:
            device = project.find_device_by_node_id(node_id)
            ref = f"{app.id}_P-1002_R-1002"
            project.edit_params(device, [(ref, long_addresses({5: lamp}))])
        return node_id

    def lamps(node_id: int) -> list[int]:
        line = read_project_line(project.find_device_by_node_id(node_id), 0)
        assert line is not None
        return [ecg.long_address for ecg in line.ecgs]

    try:
        source = gateway("Source", 0x111111)
        target, empty = gateway("Target", 0x222222), gateway("Empty", None)
        address = project.find_device_by_node_id(source).individual_address
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client,
                "project_copy_device_configuration",
                source_node_id=source,
                target_node_ids=[target, empty],
            )
        assert [item["ok"] for item in result["items"]] == [True, True]
        assert [item["not_copied"] for item in result["items"]] == [
            [
                {
                    "device": f"{address} Source",
                    "what": "Found DALI devices and their assignments",
                }
            ],
            [],
        ]
        assert (lamps(target), lamps(empty)) == ([0x222222], [0x111111])
        assert project.undo()
        assert (lamps(target), lamps(empty)) == ([0x222222], [])
    finally:
        project.close()
