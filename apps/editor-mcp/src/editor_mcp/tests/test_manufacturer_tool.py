"""project_get_device tells what the editor covers of the manufacturer's tool, like the notes above
the parameters."""

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from packages.vendor.tests import griesser_fixtures
from xknxeditor.app.plugins.project.tests.smarttouch_support import synthetic_app


@pytest.mark.parametrize(
    ("app", "configuration_app", "expected"),
    [
        (
            griesser_fixtures.synthetic(),
            None,
            {"coverage": "partial", "tab": "Griesser"},
        ),
        # An app in the project that the editor does not cover, and a device without any tool.
        (
            synthetic_app("M-00FB_A-0001-10-0000"),
            "Unknown DCA",
            {"coverage": "none", "tab": None},
        ),
        (synthetic_app("M-00FB_A-0001-10-0000"), None, None),
    ],
    ids=["covered", "not covered", "no tool"],
)
async def test_project_get_device(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    app: Any,
    configuration_app: str | None,
    expected: dict[str, str | None] | None,
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr(project, "_second_application_source", lambda _: None)
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node_id = project.add_device("P-1", "HP-1", "Device", app)
    assert node_id is not None
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    device.configuration_app = configuration_app
    try:
        async with Client(build_server(ctx)) as client:
            read = await _data(client, "project_get_device", node_id=node_id)
        assert read["manufacturer_tool"] == expected
    finally:
        project.close()
