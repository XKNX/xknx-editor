"""The Griesser MCP tools and batch op read and change the facade product and motor of an
actuator's channels through the project service, one undo step each."""

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from packages.vendor.tests.griesser_fixtures import synthetic
from xknxeditor.app.plugins.project.service_mixins.griesser import griesser_refs


@pytest.fixture
def actuator_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    app = synthetic()
    monkeypatch.setattr(project, "_second_application_source", lambda _: None)
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node_id = project.add_device("P-1", "HP-1", "Griesser", app)
    assert node_id is not None
    yield build_server(ctx), project, node_id
    project.close()


async def test_the_tools_state_what_they_do(actuator_server) -> None:
    server, *_rest = actuator_server
    async with Client(server) as client:
        tools = {t.name: t for t in await client.list_tools()}
    for name, read_only in (
        ("project_griesser", True),
        ("project_griesser_set", False),
    ):
        hints = tools[name].annotations
        assert hints is not None, name
        assert (hints.read_only_hint, hints.destructive_hint) == (read_only, False)
        assert hints.open_world_hint is False, name
        assert {"node_id", "device_address"} <= set(
            tools[name].input_schema["properties"]
        ), name
    assert (
        "expected_project_revision"
        in (tools["project_griesser_set"].input_schema["properties"])
    )


async def test_a_stale_revision_changes_nothing(actuator_server) -> None:
    server, project, node_id = actuator_server
    async with Client(server) as client:
        stale = project.project_revision
        project.set_project_name("Changed elsewhere")
        before = len(project.history())
        result = await client.call_tool(
            "project_griesser_set",
            {
                "node_id": node_id,
                "channels": [1],
                "library": "GRIESSER",
                "product": 2108,
                "expected_project_revision": stale,
            },
            raise_on_error=False,
        )
        assert result.is_error
        assert "The project changed" in str(result.content[0])
        assert len(project.history()) == before


async def test_the_channels_are_read_and_changed(actuator_server) -> None:
    server, project, node_id = actuator_server
    address = project.find_device_by_node_id(node_id).individual_address
    async with Client(server) as client:
        read = await _data(client, "project_griesser", device_address=address)
        assert read == await _data(client, "project_griesser", node_id=node_id)
        first = read["channels"][0]
        assert (first["channel"], first["description"], first["library"]) == (
            1,
            "Window 1",
            "GENERAL",
        )
        assert (first["product"], first["product_text"], first["motor"]) == (
            2052,
            "",
            1,
        )
        assert not first["product_changed"]
        assert first["motors"] == [1, 2]
        offered = {(p["library"], p["product"]) for p in read["products"]}
        assert ("GRIESSER", 2001) in offered
        assert ("GRIESSER", 2066) not in offered  # hidden
        assert [m["motor"] for m in read["motors"]] == [1, 2]

        before = len(project.history())
        changed = await _data(
            client,
            "project_griesser_set",
            node_id=node_id,
            channels=[1, 2],
            library="GRIESSER",
            product=2108,
        )
        assert len(project.history()) == before + 1
        for channel in changed["channels"]:
            assert (channel["library"], channel["product"]) == ("GRIESSER", 2108)
            assert channel["product_name"] == "Roller shutter"
            assert channel["motors"] == [1]
        with pytest.raises(Exception, match="cannot have this motor"):
            await client.call_tool(
                "project_griesser_set",
                {"node_id": node_id, "channels": [1], "motor": 2},
            )
        assert len(project.history()) == before + 1


async def test_the_batch_op_changes_and_rolls_back(actuator_server) -> None:
    server, project, node_id = actuator_server

    def op(**params: Any) -> dict[str, Any]:
        return {"op": "set_griesser", "params": {"node_id": node_id, **params}}

    async with Client(server) as client:
        before = len(project.history())
        result = await _data(
            client,
            "project_batch",
            operations=[op(channels=[1], motor=2), op(channels=[2], motor=2)],
        )
        assert result["results"][0]["result"] == {"node_id": node_id}
        assert len(project.history()) == before + 2
        assert [c.choice.motor_id for c in project.griesser(node_id)] == [2, 2]
        failed = await _data(
            client,
            "project_batch",
            operations=[
                op(channels=[1], library="GENERAL", product=2055),
                op(channels=[3], motor=1),
            ],
        )
        assert failed["rolled_back"]
        assert project.griesser(node_id)[0].choice.text == ""
        not_a_list = await _data(
            client, "project_batch", operations=[op(channels="1", motor=1)]
        )
        assert not_a_list["rolled_back"]


async def test_a_channel_is_copied_and_wrong_values_are_refused(
    actuator_server,
) -> None:
    server, project, node_id = actuator_server

    def op(**params: Any) -> dict[str, Any]:
        return {"op": "set_griesser", "params": {"node_id": node_id, **params}}

    async with Client(server) as client:
        await _data(
            client,
            "project_griesser_set",
            node_id=node_id,
            channels=[1],
            library="GRIESSER",
            product=2001,
            motor=2,
        )
        device = project.find_device_by_node_id(node_id)
        project.set_param(device, griesser_refs(device)["PID_PR_WIPPDAUER#1"], "8")
        before = len(project.history())
        copied = await _data(
            client,
            "project_griesser_set",
            node_id=node_id,
            channels=[2],
            from_channel=1,
        )
        assert len(project.history()) == before + 1
        second = copied["channels"][1]
        assert (second["product"], second["motor"]) == (2001, 2)
        # The settings as channel 1 has them, not the product's.
        assert second["product_changed"]
        device = project.find_device_by_node_id(node_id)
        assert (
            device.get_param_value(griesser_refs(device)["PID_PR_WIPPDAUER#2"]) == "8"
        )
        with pytest.raises(Exception, match="from_channel copies"):
            await client.call_tool(
                "project_griesser_set",
                {"node_id": node_id, "channels": [2], "from_channel": 1, "motor": 1},
            )
        with pytest.raises(Exception, match="No library has this product"):
            await client.call_tool(
                "project_griesser_set",
                {
                    "node_id": node_id,
                    "channels": [2],
                    "library": "GRIESSER",
                    "product": 2066,
                },
            )
        for wrong in ({"product": 2108.9, "library": "GRIESSER"}, {"motor": True}):
            failed = await _data(
                client, "project_batch", operations=[op(channels=[1], **wrong)]
            )
            assert failed["rolled_back"]
        for wrong in (
            {"product": 2108.9, "library": "GRIESSER"},
            {"motor": True},
            {"from_channel": True},
        ):
            with pytest.raises(Exception):  # noqa: B017
                await client.call_tool(
                    "project_griesser_set",
                    {"node_id": node_id, "channels": [1], **wrong},
                )
        assert len(project.history()) == before + 1
