"""The Carel MCP tools and batch op run the project service's operations: one undo step each,
addressed by node_id or individual address, a question answered with confirm: true."""

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from editor_mcp.tools.carel import state_dict
from packages.vendor.tests.carel_fixtures import synthetic
from packages.vendor.tests.carel_support import PLANT_2CF, PLANT_2CT

# Read only, destructive.
_TOOLS = {
    "project_carel": (True, False),
    "project_carel_import": (False, True),
    "project_carel_add": (False, False),
    "project_carel_delete": (False, True),
    "project_carel_set_knx_type": (False, True),
    "project_carel_set": (False, False),
    "project_carel_set_general": (False, False),
    "project_carel_set_table": (False, True),
    "project_carel_set_entry": (False, False),
}


@pytest.fixture
def gateway_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    app = synthetic()
    monkeypatch.setattr(project, "_second_application_source", lambda _: None)
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node_id = project.add_device("P-1", "HP-1", "Carel", app)
    assert node_id is not None
    (tmp_path / "plant.2cf").write_bytes(PLANT_2CF)
    (tmp_path / "plant.2ct").write_bytes(PLANT_2CT)
    yield build_server(ctx), project, node_id, tmp_path / "plant.2cf"
    project.close()


async def _error(client: Client, tool: str, match: str, **args: Any) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool(tool, args)


async def test_tools_state_what_they_do(gateway_server) -> None:
    server, *_rest = gateway_server
    async with Client(server) as client:
        tools = {t.name: t for t in await client.list_tools()}
    assert {n for n in tools if n.startswith("project_carel")} == set(_TOOLS)
    for name, (read_only, destructive) in _TOOLS.items():
        hints = tools[name].annotations
        assert hints is not None, name
        assert (hints.read_only_hint, hints.destructive_hint) == (
            read_only,
            destructive,
        ), name
        assert hints.open_world_hint is False, name
        assert {"node_id", "device_address"} <= set(
            tools[name].input_schema["properties"]
        ), name
        assert tools[name].description, name


async def test_every_operation_through_the_tools(gateway_server) -> None:
    server, project, node_id, variables = gateway_server
    address = project.find_device_by_node_id(node_id).individual_address
    async with Client(server) as client:
        read = await _data(client, "project_carel", device_address=address)
        assert read == await _data(client, "project_carel", node_id=node_id)
        assert (read["objects"], read["imported"], read["datapoints"]) == (4, False, [])

        async def step(tool: str, **args: Any) -> dict[str, Any]:
            before = len(project.history())
            result = await _data(client, tool, device_address=address, **args)
            assert len(project.history()) == before + 1, tool
            return result

        await _error(
            client,
            "project_carel_import",
            "asks for a crosstable",
            node_id=node_id,
            path=str(variables),
        )
        imported = await step("project_carel_import", path=str(variables), crosstable=1)
        assert imported == {"variables": 3, "crosstable": 1}
        read = await _data(
            client, "project_carel", node_id=node_id, variable_filter="alarm"
        )
        assert read["variable_count"] == 3
        assert [
            (v["variable"], v["mnemonic"], v["description"]) for v in read["variables"]
        ] == [(1, "Alarm", "General alarm")]
        assert read["variables"][0]["modbus_type"] == "discrete_input"

        assert (await step("project_carel_add", variable=0))["number"] == 1
        assert (await step("project_carel_add", variable=1))["number"] == 2
        await step("project_carel_set_knx_type", number=1, datapoint_type="DPST-9-1")
        await step("project_carel_set", number=1, field="factor", value="0.5")
        await step("project_carel_set", number=1, field="cyclic", value=True)
        await step("project_carel_set", number=1, field="interval", value=60)
        await step("project_carel_set", number=1, field="send_condition", value=2)
        await step("project_carel_set", number=1, field="difference", value="0.25")
        await _error(
            client,
            "project_carel_set",
            "no setting",
            node_id=node_id,
            number=1,
            field="string_table",
            value=2,
        )
        await _error(
            client,
            "project_carel_set",
            "from 1 to 65535",
            node_id=node_id,
            number=1,
            field="interval",
            value=0,
        )
        point = (await _data(client, "project_carel", node_id=node_id))["datapoints"][0]
        assert point["datapoint_type"] == "DPST-9-1"
        assert (point["factor"], point["cyclic"], point["interval"]) == (
            "0.5",
            True,
            60,
        )
        assert (point["send_condition"], point["difference"]) == (2, "0.25")
        assert point["endianness_choices"] == [0, 2]
        assert "truth_value" not in point

        await step("project_carel_set_general", setting="baud", value=19200)
        await _error(
            client,
            "project_carel_set_general",
            "not a baud rate",
            node_id=node_id,
            setting="baud",
            value=19250,
        )
        await step("project_carel_set_table", table=1, name="Modes", count=2)
        await step("project_carel_set_entry", table=1, entry=2, value=5, text="Auto")
        read = await _data(client, "project_carel", node_id=node_id)
        assert read["general"]["baud"] == 19200
        assert read["string_tables"][0] == {
            "table": 1,
            "name": "Modes",
            "entries": [
                {"entry": 1, "value": 0, "text": ""},
                {"entry": 2, "value": 5, "text": "Auto"},
            ],
        }

        device = project.find_device_by_node_id(node_id)
        co = next(c for c in device.com_objects if c.number == 1)
        ga = project.create_group_address_value(2051)
        project.link_com_object_to_ga(co.db_id, ga)
        await _error(
            client,
            "project_carel_delete",
            "confirm: true",
            node_id=node_id,
            number=1,
        )
        await step("project_carel_delete", number=1, confirm=True)
        read = await _data(client, "project_carel", node_id=node_id)
        assert [p["varname"] for p in read["datapoints"]] == ["Alarm"]
        assert read == state_dict(project.carel(node_id), "", 100)


async def test_batch_changes_and_their_rollback(gateway_server) -> None:
    server, project, node_id, variables = gateway_server
    async with Client(server) as client:
        await _data(
            client,
            "project_carel_import",
            node_id=node_id,
            path=str(variables),
            crosstable=2,
        )
        before = len(project.history())
        result = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_carel",
                    "params": {"node_id": node_id, "action": "add", "variable": 0},
                },
                {
                    "op": "edit_carel",
                    "params": {
                        "node_id": node_id,
                        "action": "set",
                        "number": 1,
                        "field": "name",
                        "value": "Supply",
                    },
                },
                {
                    "op": "edit_carel",
                    "params": {
                        "node_id": node_id,
                        "action": "set_general",
                        "setting": "slave_address",
                        "value": 7,
                    },
                },
            ],
        )
        assert len(project.history()) == before + 3
        assert result["results"][0]["result"]["number"] == 1
        state = project.carel(node_id)
        assert (state.datapoints[0].name, state.general.slave_address) == ("Supply", 7)
        # A failing op takes back the ones before it.
        failed = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_carel",
                    "params": {"node_id": node_id, "action": "add", "variable": 2},
                },
                {
                    "op": "edit_carel",
                    "params": {"node_id": node_id, "action": "delete", "number": 4},
                },
            ],
        )
        assert failed["rolled_back"]
        assert len(project.carel(node_id).datapoints) == 1
        # Only true confirms the removal of links.
        device = project.find_device_by_node_id(node_id)
        co = next(c for c in device.com_objects if c.number == 1)
        project.link_com_object_to_ga(
            co.db_id, project.create_group_address_value(2051)
        )
        unconfirmed = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_carel",
                    "params": {
                        "node_id": node_id,
                        "action": "delete",
                        "number": 1,
                        "confirm": "false",
                    },
                }
            ],
        )
        assert unconfirmed["rolled_back"]
        assert len(project.carel(node_id).datapoints) == 1


@pytest.mark.parametrize("batch", [False, True])
async def test_delete_moves_priority_and_description(gateway_server, batch) -> None:
    server, project, node_id, variables = gateway_server

    def objects() -> dict[int, tuple[str, str]]:
        found = project.find_device_by_node_id(node_id).com_objects
        return {co.number: (co.priority, co.description) for co in found}

    async with Client(server) as client:
        await _data(
            client,
            "project_carel_import",
            node_id=node_id,
            path=str(variables),
            crosstable=1,
        )
        for variable in (0, 2, 1):
            await _data(client, "project_carel_add", node_id=node_id, variable=variable)
        await _data(
            client,
            "project_carel_set_knx_type",
            node_id=node_id,
            number=2,
            datapoint_type="DPT-9",
        )
        device = project.find_device_by_node_id(node_id)
        second = next(co for co in device.com_objects if co.number == 2)
        project.set_com_object_priority(device, second.id, "High")
        project.set_com_object_description(device, second.id, "Note")
        before = objects()
        assert before == {1: ("Low", ""), 2: ("High", "Note"), 3: ("Low", "")}
        steps = len(project.history())
        if batch:
            params = {"node_id": node_id, "action": "delete", "number": 1}
            await _data(
                client,
                "project_batch",
                operations=[{"op": "edit_carel", "params": params}],
            )
        else:
            await _data(client, "project_carel_delete", node_id=node_id, number=1)
        assert len(project.history()) == steps + 1
        assert objects() == {1: ("High", "Note"), 2: ("Low", "")}
        project.undo()
        assert objects() == before


def test_a_string_table_is_one_of_eight_or_none() -> None:
    from editor_mcp.tools.carel import _field_value  # pyright: ignore[reportPrivateUsage]

    assert [_field_value("string_table", v) for v in (1, "8", None)] == [
        "0",
        "7",
        "255",
    ]
    for wrong in (0, 9, 256, True, False, "", "none"):
        with pytest.raises(ValueError):
            _field_value("string_table", wrong)
    assert _field_value("cyclic", True) == "1"


async def test_a_configuration_is_pasted_and_a_gateway_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    app = synthetic()
    monkeypatch.setattr(project, "_second_application_source", lambda _: None)
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    source, target, old = (
        project.add_device("P-1", "HP-1", name, app) for name in ("A", "B", "C")
    )
    project.carel_import(source, PLANT_2CF, PLANT_2CT, 1)
    for variable in (0, 1, 2):
        project.carel_add(source, variable)
    project.carel_set_knx_type(source, 3, "DPST-7-7")

    def flags(node_id: int) -> list[Any]:
        return [co.flags for co in project.find_device_by_node_id(node_id).com_objects]

    async with Client(build_server(ctx)) as client:

        async def gateway(node_id: int) -> dict[str, Any]:
            read = await _data(client, "project_carel", node_id=node_id)
            return {k: v for k, v in read.items() if k != "node_id"}

        wanted = await gateway(source)
        assert wanted["datapoints"][2]["name"] == "Hours"
        steps = len(project.history())
        pasted = await _data(
            client,
            "project_copy_device_configuration",
            source_node_id=source,
            target_node_ids=[target],
        )
        assert (pasted["items"][0]["ok"], pasted["items"][0]["not_copied"]) == (
            True,
            [],
        )
        assert await gateway(target) == wanted
        assert flags(target) == flags(source)
        assert len(project.history()) == steps + 1

        replaced = await _data(
            client, "project_replace_device", node_id=old, template_node_id=source
        )
        assert (replaced["replaced"], replaced["errors"]) == (True, [])
        (new,) = (d.node_id for d in project.devices if d.name == "C")
        assert await gateway(new) == wanted
        assert flags(new) == flags(source)
        assert len(project.history()) == steps + 2
