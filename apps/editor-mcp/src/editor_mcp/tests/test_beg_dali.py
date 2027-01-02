"""The B.E.G. DALI MCP tools read the configuration of a B.E.G. DALI KNX gateway as its tab shows
it and change it as the tab does, also as batch ops."""

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.project.service_mixins.beg_dali import BLOB_NAME
from xknxeditor.app.plugins.project.tests.beg_dali_support import (
    DEVICE_REFS,
    gateway_project,
    set_values,
    store,
    synthetic,
)
from xknxeditor.dali.beg.blob import serialize_blob

_MAX_LEVEL = "LNG_PARAM_VALUELNG_PARAM_MAX_LEVEL"


def _server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_id: str | None = None):
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    app = synthetic() if app_id is None else synthetic(app_id)
    monkeypatch.setattr(project, "_second_application_source", lambda _: None)
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node_id = project.add_device("P-1", "HP-1", "DALI gateway", app)
    assert node_id is not None
    return build_server(ctx), project, node_id


@pytest.fixture
def gateway_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    server, project, node_id = _server(tmp_path, monkeypatch)
    store(project, node_id, gateway_project())
    yield server, project, node_id
    project.close()


def _lamp(read: dict[str, Any]) -> dict[str, Any]:
    return read["devices"][0]


def _parameter(device: dict[str, Any], key: str) -> dict[str, Any]:
    return next(p for p in device["parameters"] if p["key"] == key)


async def test_the_kinds_of_the_tools(gateway_server) -> None:
    server, *_rest = gateway_server
    async with Client(server) as client:
        tools = {t.name: t for t in await client.list_tools()}
    read = tools["project_beg_dali"].annotations
    write = tools["project_beg_dali_edit"].annotations
    assert read is not None and write is not None
    assert (read.read_only_hint, read.destructive_hint, read.open_world_hint) == (
        True,
        False,
        False,
    )
    assert (write.read_only_hint, write.destructive_hint) == (False, False)
    for name in ("project_beg_dali", "project_beg_dali_edit"):
        assert {"node_id", "device_address"} <= set(
            tools[name].input_schema["properties"]
        )


async def test_the_configuration_is_read(gateway_server) -> None:
    server, project, node_id = gateway_server
    address = project.find_device_by_node_id(node_id).individual_address
    async with Client(server) as client:
        read = await _data(client, "project_beg_dali", device_address=address)
        assert read == await _data(client, "project_beg_dali", node_id=node_id)
    assert (read["stored"], read["error"], read["binding_checked"]) == (
        True,
        None,
        True,
    )
    assert read["mismatches"] == [0]
    assert [(d["id"], d["role"]) for d in read["devices"]] == [
        (1, "lamp"),
        (2, "lamp"),
        (3, "control"),
        (4, "push_button"),
    ]
    lamp = _lamp(read)
    assert (lamp["device_number"], lamp["short_address"]) == (0, None)
    level = _parameter(lamp, _MAX_LEVEL)
    assert (level["kind"], level["value"], level["text"]) == ("number", 100, "100%")
    set_values(project, node_id, {DEVICE_REFS[0]: "1"})
    async with Client(server) as client:
        assert (await _data(client, "project_beg_dali", node_id=node_id))[
            "mismatches"
        ] == []


async def test_each_change_is_one_undo_step(gateway_server) -> None:
    server, project, node_id = gateway_server
    async with Client(server) as client:
        before = len(project.history())
        await _data(
            client,
            "project_beg_dali_edit",
            node_id=node_id,
            action="set_parameter",
            dali_device=1,
            key=_MAX_LEVEL,
            value=70,
        )
        await _data(
            client,
            "project_beg_dali_edit",
            node_id=node_id,
            action="set_group",
            dali_device=1,
            group=2,
            member=True,
        )
        await _data(
            client,
            "project_beg_dali_edit",
            node_id=node_id,
            action="set_scene",
            dali_device=1,
            scene=5,
            level=60,
        )
        await _data(
            client,
            "project_beg_dali_edit",
            node_id=node_id,
            action="set_location",
            dali_device=3,
            location="Hall",
        )
        await _data(
            client,
            "project_beg_dali_edit",
            node_id=node_id,
            action="set_device_number",
            dali_device=3,
            device_number=2,
        )
        read = await _data(
            client,
            "project_beg_dali_edit",
            node_id=node_id,
            action="set_gateway",
            name="Floor 1",
        )
    assert len(project.history()) == before + 6
    lamp = _lamp(read)
    assert _parameter(lamp, _MAX_LEVEL)["value"] == 70
    assert (lamp["groups"], lamp["scenes"][5]) == ([2], 60)
    assert (read["devices"][2]["location"], read["devices"][2]["device_number"]) == (
        "Hall",
        2,
    )
    assert read["name"] == "Floor 1"


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        ({"action": "set_parameter", "dali_device": 1, "key": _MAX_LEVEL, "value": 0}, "outside"),
        ({"action": "set_parameter", "dali_device": 9, "key": _MAX_LEVEL, "value": 5}, "no device 9"),
        ({"action": "set_group", "dali_device": 4, "group": 1, "member": True}, "needs a channel"),
        ({"action": "set_scene", "dali_device": 3, "scene": 1, "level": 5}, "has no scenes"),
        ({"action": "set_device_number", "dali_device": 2, "device_number": 0}, "already bound"),
        ({"action": "set_location", "dali_device": 1}, "location is a text"),
        ({"action": "set_scene", "dali_device": 1, "scene": 1, "value": 5}, "either level or remove=true"),
        ({"action": "set_scene", "dali_device": 1, "scene": 1, "level": 5, "remove": True}, "either level or remove=true"),
        ({"action": "set_device_number", "dali_device": 1, "value": 5}, "either device_number or remove=true"),
        ({"action": "set_gateway"}, "needs a name or a description"),
    ],
)  # fmt: skip
async def test_a_refused_change_changes_nothing(
    gateway_server, arguments: dict[str, Any], reason: str
) -> None:
    server, project, node_id = gateway_server
    before = len(project.history())
    async with Client(server) as client:
        with pytest.raises(Exception, match=reason):
            await client.call_tool(
                "project_beg_dali_edit", {"node_id": node_id, **arguments}
            )
    assert len(project.history()) == before


async def test_a_scene_and_a_device_number_are_removed_when_asked(
    gateway_server,
) -> None:
    server, project, node_id = gateway_server
    project.beg_dali_set_scene(node_id, 1, 5, 60)
    async with Client(server) as client:
        for arguments in (
            {"action": "set_scene", "scene": 5},
            {"action": "set_device_number"},
        ):
            read = await _data(
                client,
                "project_beg_dali_edit",
                node_id=node_id,
                dali_device=1,
                remove=True,
                **arguments,
            )
    lamp = _lamp(read)
    assert lamp["scenes"][5] is None and lamp["device_number"] is None


_CHANNEL = "LNG_PARAM_COMMON_PARAMETERSLNG_PARAM_ENABLE_CH1"
_MODE = "LNG_PARAM_COMMON_PARAMETERSLNG_PARAM_MASTER_OPERATING_MODE"


async def test_channel_1_and_the_operating_mode(gateway_server) -> None:
    server, _project, node_id = gateway_server

    async def change(key: str, value: int) -> tuple[tuple[int, int, bool], ...]:
        read = await _data(
            client,
            "project_beg_dali_edit",
            node_id=node_id,
            action="set_parameter",
            dali_device=3,
            key=key,
            value=value,
        )
        sensor = read["devices"][2]
        return tuple(
            (p["value"], p["shown_value"], p["enabled"])
            for k in (_CHANNEL, _MODE)
            for p in [_parameter(sensor, k)]
        )

    async with Client(server) as client:
        # Semi-automatic: channel 1 stores it and shows "on".
        assert await change(_MODE, 1) == ((1, 0, True), (1, 1, True))
        assert await change(_CHANNEL, 0) == ((1, 0, True), (1, 1, True))
        assert await change(_CHANNEL, 3) == ((3, 3, True), (3, 3, False))
        with pytest.raises(Exception, match="while channel 1 is off"):
            await change(_MODE, 2)
        assert await change(_CHANNEL, 0) == ((0, 0, True), (0, 0, True))
        assert await change(_MODE, 2) == ((2, 0, True), (2, 2, True))


async def test_the_batch_op_changes_and_rolls_back(gateway_server) -> None:
    server, project, node_id = gateway_server

    def op(**params: Any) -> dict[str, Any]:
        return {"op": "edit_beg_dali", "params": {"node_id": node_id, **params}}

    async with Client(server) as client:
        result = await _data(
            client,
            "project_batch",
            operations=[
                op(action="set_group", dali_device=1, group=4, member=True),
                op(action="set_scene", dali_device=2, scene=0, level=30),
            ],
        )
        assert result["results"][0]["result"] == {"node_id": node_id}
        summary = project.beg_dali(node_id)
        assert summary.devices[0].groups == (4,)
        assert summary.devices[1].scenes[0] == 30
        failed = await _data(
            client,
            "project_batch",
            operations=[
                op(action="set_location", dali_device=1, location="Hall"),
                op(action="set_scene", dali_device=1, scene=0, level=500),
            ],
        )
    assert failed["rolled_back"]
    assert project.beg_dali(node_id).devices[0].location == ""


async def test_another_device_is_refused(tmp_path: Path, monkeypatch) -> None:
    server, project, node_id = _server(tmp_path, monkeypatch, "M-00C8_A-7415-10-0000")
    try:
        async with Client(server) as client:
            result = await client.call_tool(
                "project_beg_dali", {"node_id": node_id}, raise_on_error=False
            )
        assert result.is_error
        assert "not a B.E.G. DALI KNX gateway" in str(result.content[0])
    finally:
        project.close()


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        (
            "project_batch",
            lambda node_id: {
                "operations": [
                    {
                        "op": "set_individual_address",
                        "params": {"node_id": node_id, "address": "1.1.44"},
                    }
                ]
            },
        ),
        (
            "project_shift_individual_addresses",
            lambda node_id: {"node_ids": [node_id], "offset": 43},
        ),
    ],
)
async def test_a_new_address_keeps_a_configuration_under_the_older_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, arguments: Any
) -> None:
    server, project, node_id = _server(tmp_path, monkeypatch)
    device = project.find_device_by_node_id(node_id)
    assert device is not None and device.individual_address == "1.1.1"
    older = f"{BLOB_NAME}_1.1.1"
    project.persist_device_blob(device, older, serialize_blob(gateway_project()))
    steps = len(project.history())
    async with Client(server) as client:
        await _data(client, tool, **arguments(node_id))
        read = await _data(client, "project_beg_dali", device_address="1.1.44")
        assert (read["stored"], len(read["devices"])) == (True, 4)
        assert len(project.history()) == steps + 1
        await _data(client, "project_undo")
        read = await _data(client, "project_beg_dali", device_address="1.1.1")
    assert (read["stored"], len(read["devices"])) == (True, 4)
    project.close()
