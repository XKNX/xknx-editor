"""The Griesser JAX MCP tool reads the configuration of a JAX actuator as its tab shows it."""

from pathlib import Path

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from packages.vendor.tests.griesser_jax_support import synthetic
from xknxeditor.app.plugins.project.tests.griesser_jax_support import (
    app_values,
    config_data,
    set_values,
    store_config,
)


@pytest.fixture
def jax_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    app = synthetic()
    monkeypatch.setattr(project, "_second_application_source", lambda _: None)
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node_id = project.add_device("P-1", "HP-1", "JAX", app)
    assert node_id is not None
    yield build_server(ctx), project, node_id
    project.close()


async def test_the_tool_reads_only(jax_server) -> None:
    server, *_rest = jax_server
    async with Client(server) as client:
        tools = {t.name: t for t in await client.list_tools()}
    hints = tools["project_griesser_jax"].annotations
    assert hints is not None
    assert (hints.read_only_hint, hints.destructive_hint) == (True, False)
    assert hints.open_world_hint is False
    assert {"node_id", "device_address"} <= set(
        tools["project_griesser_jax"].input_schema["properties"]
    )


async def test_the_configuration_is_read(jax_server) -> None:
    server, project, node_id = jax_server
    store_config(project, node_id, config_data())
    set_values(project, node_id, app_values())
    address = project.find_device_by_node_id(node_id).individual_address
    async with Client(server) as client:
        read = await _data(client, "project_griesser_jax", device_address=address)
        assert read == await _data(client, "project_griesser_jax", node_id=node_id)
    assert (read["app_mode"], read["stored"], read["in_sync"]) == (True, True, True)
    assert read["storage_version"] == 10
    assert [c["number"] for c in read["channels"]] == [1, 2]
    operation = read["channels"][0]["functions"][0]
    assert (operation["kind"], operation["shared"], operation["channels"]) == (
        "OperationFunction",
        True,
        [1, 2],
    )
    first = operation["settings"][0]
    assert (first["key"], first["value"], first["known"]) == (
        "operation.input",
        "Wire",
        True,
    )
    assert [i["group_object"] for i in operation["inputs"]] == [12, None]
    assert [c["bit"] for c in read["capabilities"]] == [0, 2]


async def test_an_input_and_an_output_of_two_channels(jax_server) -> None:
    server, project, node_id = jax_server
    store_config(project, node_id, config_data(shared=True))
    set_values(project, node_id, app_values())
    async with Client(server) as client:
        read = await _data(client, "project_griesser_jax", node_id=node_id)
    one, two = read["channels"]
    for channel in (one, two):
        assert [i["group_object"] for i in channel["functions"][0]["inputs"]] == [
            12,
            None,
        ]
    assert [o["group_object"] for o in one["functions"][1]["outputs"]] == [13]
    assert [o["group_object"] for o in two["functions"][1]["outputs"]] == [13, 14]


async def test_another_device_is_refused(tmp_path: Path, monkeypatch) -> None:
    from packages.vendor.tests.griesser_fixtures import synthetic as msx

    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    app = msx()
    monkeypatch.setattr(project, "_second_application_source", lambda _: None)
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node_id = project.add_device("P-1", "HP-1", "Griesser", app)
    try:
        async with Client(build_server(ctx)) as client:
            result = await client.call_tool(
                "project_griesser_jax", {"node_id": node_id}, raise_on_error=False
            )
        assert result.is_error
        assert "not a Griesser JAX actuator" in str(result.content[0])
    finally:
        project.close()
