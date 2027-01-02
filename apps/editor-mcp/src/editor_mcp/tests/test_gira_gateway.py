"""Gira gateway tools share project edits and address resolution with the GUI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.tests.gira_gateway_support import data
from editor_mcp.tests.server_support import _build_ctx
from xknxeditor.app.gira_gateway import configuration
from xknxeditor.app.plugins.project.program_queue import QueueItem
from xknxeditor.app.plugins.project.tests.gira_gateway_support import (
    add_device,
    synthetic_application,
)


async def test_r3_tools_share_xml_transactions_and_reject_tw_fields(
    tmp_path: Path,
) -> None:
    from xknxeditor.app.gira_gateway import export_xml
    from xknxeditor.app.plugins.project.tests.gira_gateway_support import r3_application

    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "r3.xknx")
    node = ctx.api.project.add_device("P-R3", "HP-R3", "Plus", r3_application())
    device = ctx.api.project.find_device_by_node_id(node)
    assert device is not None
    before = configuration(device)
    async with Client(build_server(ctx)) as client:
        state = await data(
            client,
            "project_gira_gateway_read",
            device_address=device.individual_address,
        )
        assert state["tunable_white"] is False
        assert all(
            "kelvin" not in v and "save_colour" not in v
            for scene in state["scenes"].values()
            for v in scene["values"]
        )
        assert all(
            "colour_delay" not in step
            and all("kelvin" not in v for v in step["values"])
            for steps in state["effects"].values()
            for step in steps
        )
        document = await data(client, "project_gira_gateway_export_xml", node_id=node)
        assert document["xml"].encode() == export_xml(ctx.api.project, device)
        result = await data(
            client,
            "project_gira_gateway_edit",
            device_address=device.individual_address,
            action="import_xml",
            options={"xml": document["xml"]},
        )
        assert result["changed_parameters"] == 0
        assert configuration(ctx.api.project.find_device_by_node_id(node)) == before
        assert ctx.api.project.undo()
        assert configuration(ctx.api.project.find_device_by_node_id(node)) == before
        for action, options, rejected in (
            ("scene_member", {"number": 1, "target": 1, "kelvin": 3000}, "'kelvin'"),
            (
                "effect",
                {"number": 1, "steps": [{"values": [{"channel": 1, "kelvin": 3000}]}]},
                "'steps.values.kelvin'",
            ),
            (
                "effect",
                {"number": 1, "steps": [{"colour_delay": 1}]},
                "'steps.colour_delay'",
            ),
        ):
            with pytest.raises(ToolError, match=rejected):
                await data(
                    client,
                    "project_gira_gateway_edit",
                    node_id=node,
                    action=action,
                    options=options,
                )
        assert configuration(ctx.api.project.find_device_by_node_id(node)) == before


async def test_r3_app_bus_operation_uses_the_selected_profile(tmp_path: Path) -> None:
    from packages.dali.tests.gira_gateway_support import Programmer
    from xknxeditor.app.gira_gateway import prepare_bus_operation
    from xknxeditor.app.plugins.project.tests.gira_gateway_support import r3_application
    from xknxeditor.dali.profiles import GIRA_R3

    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "r3.xknx")
    node = ctx.api.project.add_device("P-R3", "HP-R3", "Plus", r3_application())
    device = ctx.api.project.find_device_by_node_id(node)
    assert device is not None
    programmer = Programmer(profile=GIRA_R3)
    await prepare_bus_operation(device, action="switch", number=64, value=1)(programmer)
    assert programmer.writes[0][2] == bytes((10, 64, 1))


async def test_report_and_xml_tools_share_gui_export(tmp_path: Path) -> None:
    from xknxeditor.app.gira_gateway import export_report, export_xml

    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "p.xknx")
    device = add_device(ctx.api.project)
    async with Client(build_server(ctx)) as client:
        report = await data(
            client,
            "project_gira_gateway_report",
            device_address=device.individual_address,
        )
        assert report["html"] == export_report(ctx.api.project, device)
        document = await data(
            client, "project_gira_gateway_export_xml", node_id=device.node_id
        )
        assert document["xml"].encode() == export_xml(ctx.api.project, device)


async def test_session_update_and_stop_reach_the_shared_session(tmp_path: Path) -> None:
    from xknxeditor.app.gira_gateway import start_selection_test

    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "p.xknx")
    device = add_device(ctx.api.project)
    session, _ = start_selection_test(ctx.api.project, device, [1], function=1, data=1)
    async with Client(build_server(ctx)) as client:
        await data(
            client,
            "connection_gira_gateway_test_session",
            device_address=device.individual_address,
            action="select",
            numbers=[1, 64],
            function=2,
            data=0,
        )
        state = await data(client, "project_gira_gateway_read", node_id=device.node_id)
        assert not state["test_session"]["finished"]
        with pytest.raises(ToolError):
            await data(
                client,
                "connection_gira_gateway_test_session",
                node_id=device.node_id,
                action="select",
                numbers=[65],
            )
        await data(
            client,
            "connection_gira_gateway_test_session",
            node_id=device.node_id,
            action="stop",
        )
        with pytest.raises(ValueError, match="ended"):
            session.select([1], function=1, data=1)


async def test_starting_a_session_returns_its_operation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tool returns at once, so its id is what the client can cancel the session with."""
    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "p.xknx")
    device = add_device(ctx.api.project)
    item = QueueItem(device.node_id, "", "", None)
    ctx.api.queue_action = lambda *_args, **_options: item
    monkeypatch.setattr(type(ctx.api.connection), "can_reach_bus", lambda _: True)
    async with Client(build_server(ctx)) as client:
        started, stopped = [
            await data(
                client,
                "connection_gira_gateway_test_session",
                node_id=device.node_id,
                action=action,
                numbers=[1],
            )
            for action in ("start", "stop")
        ]
    assert started["operation_id"] == item.operation_id
    assert "operation_id" not in stopped


async def test_tools_edit_by_address_and_undo(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "p.xknx")
    device = add_device(ctx.api.project)
    async with Client(build_server(ctx)) as client:
        result = await data(
            client,
            "project_gira_gateway_edit",
            device_address=device.individual_address,
            action="ecg",
            options={"number": 1, "groups": [1], "device_type": 8, "name": "Desk"},
        )
        assert result["changed_parameters"] > 0
        result = await data(
            client,
            "project_gira_gateway_read",
            node_id=device.node_id,
            parameter_numbers=[65301],
        )
        assert result["ecgs"][0]["name"] == "Desk"
        assert result["parameters"]["65301"] == "1"
        assert ctx.api.project.undo()
        result = await data(client, "project_gira_gateway_read", node_id=device.node_id)
        assert result["ecgs"][0]["name"] == ""


async def test_confirmation_is_shared_by_tool_and_batch(tmp_path: Path) -> None:
    from xknxeditor.app.plugins.project.tests.gira_gateway_support import (
        synthetic_application,
    )

    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "p.xknx")
    node_id = project.add_device(
        "P-1",
        "HP-1",
        "TW",
        synthetic_application(objects=True, conditional_object=True),
    )
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    co = device.get_visible_com_objects()[0]
    assert co.db_id is not None
    ga = project.create_group_address_value(2051)
    assert ga is not None
    project.link_com_object_to_ga(co.db_id, ga)
    before, history = configuration(device), len(project.history())
    async with Client(build_server(ctx)) as client:
        with pytest.raises(ToolError, match="associations"):
            await data(
                client,
                "project_gira_gateway_edit",
                node_id=node_id,
                action="parameters",
                options={"parameters": {"735": "1"}},
            )
        assert len(project.history()) == history
        current = project.find_device_by_node_id(node_id)
        assert current is not None and configuration(current) == before
        await data(
            client,
            "project_gira_gateway_edit",
            node_id=node_id,
            action="parameters",
            options={"parameters": {"735": "1"}, "confirm": True},
        )
        assert len(project.history()) == history + 1
        assert project.undo()
        assert project.get_links_for_com_object(co.db_id)
        result = await data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_gira_gateway",
                    "params": {
                        "node_id": node_id,
                        "action": "parameters",
                        "options": {"parameters": {"735": "1"}, "confirm": True},
                    },
                }
            ],
        )
        assert result["applied"]
        assert not project.get_links_for_com_object(co.db_id)


async def test_invalid_options_and_unknown_parameters_leave_project_unchanged(
    tmp_path: Path,
) -> None:
    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "p.xknx")
    device = add_device(ctx.api.project)
    before = configuration(device)
    count = len(ctx.api.project.history())
    async with Client(build_server(ctx)) as client:
        for action, options, rejected in (
            ("ecg", {"number": 65}, "ECG"),
            ("ecg", {"misspelled": 1}, "ecg.*misspelled"),
            ("misspelled_action", {}, "misspelled_action"),
            ("parameters", {"parameters": {"99999999": "1"}}, "99999999"),
            ("parameters", {"parameters": {"1303": "30", "1101": "x" * 21}}, None),
        ):
            with pytest.raises(ToolError, match=rejected):
                await data(
                    client,
                    "project_gira_gateway_edit",
                    node_id=device.node_id,
                    action=action,
                    options=options,
                )
    assert len(ctx.api.project.history()) == count
    current = ctx.api.project.find_device_by_node_id(device.node_id)
    assert current is not None
    assert configuration(current) == before


async def test_scene_readback_and_bus_request_validation(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "p.xknx")
    device = add_device(ctx.api.project)
    async with Client(build_server(ctx)) as client:
        await data(
            client,
            "project_gira_gateway_edit",
            node_id=device.node_id,
            action="scene",
            options={"number": 1},
        )
        await data(
            client,
            "project_gira_gateway_edit",
            node_id=device.node_id,
            action="scene_member",
            options={
                "number": 1,
                "target": 1,
                "brightness": 80,
                "kelvin": 900,
                "save_colour": True,
            },
        )
        result = await data(
            client,
            "project_gira_gateway_read",
            device_address=device.individual_address,
        )
        assert result["scenes"]["1"]["values"] == [
            {
                "channel": 1,
                "brightness": 80,
                "kelvin": 900,
                "save_brightness": False,
                "save_colour": True,
            }
        ]
        with pytest.raises(ToolError, match="Unknown Gira bus action"):
            await data(
                client,
                "connection_gira_gateway_control",
                node_id=device.node_id,
                action="unsupported",
            )
        with pytest.raises(ToolError, match="distinct discovered"):
            await data(
                client,
                "connection_gira_gateway_control",
                node_id=device.node_id,
                action="program_addresses",
                numbers=[1],
            )


async def test_batch_uses_shared_edit_and_rolls_back_on_error(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "p.xknx")
    device = add_device(ctx.api.project)
    async with Client(build_server(ctx)) as client:
        result = await data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_gira_gateway",
                    "params": {
                        "device_address": device.individual_address,
                        "action": "ecg",
                        "options": {"number": 1, "name": "Desk"},
                    },
                },
                {
                    "op": "edit_gira_gateway",
                    "params": {
                        "node_id": device.node_id,
                        "action": "ecg",
                        "options": {"number": 65},
                    },
                },
            ],
        )
        assert result["rolled_back"]
        read = await data(client, "project_gira_gateway_read", node_id=device.node_id)
        assert read["ecgs"][0]["name"] == ""


async def test_scene_bus_readback_uses_common_transaction_and_stale_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from editor_mcp.tools import gira_dali
    from xknxeditor.app.gira_gateway import edit_configuration
    from xknxeditor.dali.gira_gateway_model import GiraGatewaySceneValue

    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "p.xknx")
    device = add_device(ctx.api.project)
    edit_configuration(ctx.api.project, device, action="scene", number=1)
    edit_configuration(
        ctx.api.project, device, action="scene_member", number=1, target=1
    )
    changed_during_read = False

    def run(*args: Any, **kwargs: Any) -> tuple[GiraGatewaySceneValue, ...]:
        assert kwargs["writes"]
        if changed_during_read:
            edit_configuration(
                ctx.api.project, device, action="parameters", parameters={1303: "30"}
            )
        return (GiraGatewaySceneValue(1, 120, 3500, False, False),)

    monkeypatch.setattr(gira_dali, "_run_bus_op", run)
    async with Client(build_server(ctx)) as client:
        result = await data(
            client,
            "connection_gira_gateway_control",
            device_address=device.individual_address,
            action="scene_read",
            number=1,
            save_scene=True,
        )
        assert result["changed_parameters"] > 0
        read = await data(client, "project_gira_gateway_read", node_id=device.node_id)
        assert read["scenes"]["1"]["values"][0]["kelvin"] == 3500
        assert ctx.api.project.undo()
        changed_during_read = True
        with pytest.raises(ToolError, match="changed"):
            await data(
                client,
                "connection_gira_gateway_control",
                node_id=device.node_id,
                action="scene_read",
                number=1,
                save_scene=True,
            )


async def test_help_tool_returns_imported_file_or_availability(tmp_path, monkeypatch):
    from zipfile import ZipFile

    from xknxeditor.app import i18n, manufacturer_help

    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "p.xknx")
    device = add_device(ctx.api.project)
    archive = tmp_path / "product.knxprod"
    monkeypatch.setattr(manufacturer_help, "cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(i18n, "_current_locale", "de")
    monkeypatch.setattr(
        ctx.api.catalog, "get_program_source", lambda _: (str(archive), "M-0008")
    )
    async with Client(build_server(ctx)) as client:
        result = await data(client, "project_gira_gateway_help", node_id=device.node_id)
        assert (
            result["available"] is False and result["path"] is None and result["error"]
        )
        with ZipFile(archive, "w") as content:
            content.writestr(
                "M-0008/Baggages/KnxDaliGatewayTW_0407.chm", b"sample German help"
            )
            content.writestr(
                "M-0008/Baggages/KnxDaliGatewayTW_0409.chm", b"sample English help"
            )
        result = await data(
            client,
            "project_gira_gateway_help",
            device_address=device.individual_address,
        )
        assert result["available"] is True and result["language"] == "de"
        assert Path(result["path"]).read_bytes() == b"sample German help"
        assert "topics" not in result and "text" not in result


async def test_r3_scene_bus_result_omits_colour_and_saves_one_undo_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    from editor_mcp.tools import gira_dali
    from xknxeditor.app.plugins.project.tests.gira_gateway_support import r3_application
    from xknxeditor.dali.gira_gateway_model import read_scene

    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "r3.xknx")
    node = ctx.api.project.add_device("P-R3", "HP-R3", "Plus", r3_application())
    device = ctx.api.project.find_device_by_node_id(node)
    assert device is not None
    before = configuration(device)
    entries = tuple(replace(v, brightness=90) for v in read_scene(before, 1))
    monkeypatch.setattr(gira_dali, "_run_bus_op", lambda *args, **kwargs: entries)
    async with Client(build_server(ctx)) as client:
        result = await data(
            client,
            "connection_gira_gateway_control",
            device_address=device.individual_address,
            action="scene_read",
            number=1,
            save_scene=True,
        )
        assert result["changed_parameters"] > 0
        assert result["values"] == [
            {
                "channel": v.channel,
                "brightness": 90,
                "save_brightness": v.save_brightness,
            }
            for v in entries
        ]
        assert ctx.api.project.undo()
        restored = ctx.api.project.find_device_by_node_id(node)
        assert restored is not None
        assert configuration(restored) == before


async def test_classic_tools_batch_ranges_xml_and_undo(tmp_path: Path) -> None:
    from xknxeditor.app.gira_gateway import discovery_callback
    from xknxeditor.app.plugins.project.tests.gira_classic_support import add_classic

    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "classic.xknx")
    device = add_classic(ctx.api.project)
    node = device.node_id
    discovery_callback(ctx.api.project, device)(3, 2)
    async with Client(build_server(ctx)) as client:
        state = await data(
            client,
            "project_gira_gateway_read",
            device_address=device.individual_address,
        )
        assert state["classic"] and state["channel_count"] == 32
        assert state["discovery_counts"] == [3, 2]
        assert state["scene_brightness_range"] == [0, 173]
        assert not state["effects"]
        await data(
            client,
            "project_gira_gateway_edit",
            node_id=node,
            action="scene",
            options={"number": 1, "name": "Evening"},
        )
        await data(
            client,
            "project_gira_gateway_edit",
            node_id=node,
            action="scene_member",
            options={"number": 1, "target": 1, "brightness": 173},
        )
        before = configuration(ctx.api.project.find_device_by_node_id(node))
        for action, options in (
            ("scene_member", {"number": 1, "target": 1, "brightness": 174}),
            ("effect", {}),
            ("channel", {"number": 33}),
        ):
            with pytest.raises(ToolError):
                await data(
                    client,
                    "project_gira_gateway_edit",
                    node_id=node,
                    action=action,
                    options=options,
                )
        assert configuration(ctx.api.project.find_device_by_node_id(node)) == before
        document = await data(client, "project_gira_gateway_export_xml", node_id=node)
        result = await data(
            client,
            "project_gira_gateway_edit",
            node_id=node,
            action="import_xml",
            options={"xml": document["xml"]},
        )
        assert result["changed_parameters"] == 0
        assert configuration(ctx.api.project.find_device_by_node_id(node)) == before
        await data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_gira_gateway",
                    "params": {
                        "node_id": node,
                        "action": "channel",
                        "options": {"number": 32, "name": "Window"},
                    },
                }
            ],
        )
        assert (
            configuration(ctx.api.project.find_device_by_node_id(node))[32101]
            == "Window"
        )
        assert ctx.api.project.undo()
        assert configuration(ctx.api.project.find_device_by_node_id(node)) == before
        tools = {tool.name: tool for tool in await client.list_tools()}
        description = tools["project_gira_gateway_edit"].description
        assert "0..173" in description and "C00C-13/14 and C00D-11..1A" in description


@pytest.mark.parametrize("batch", [False, True], ids=["tool", "batch"])
async def test_classic_rejected_options_reach_client_without_changes(
    tmp_path: Path, batch: bool
) -> None:
    from xknxeditor.app.plugins.project.tests.gira_classic_support import add_classic

    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "classic.xknx")
    device = add_classic(project)
    before = configuration(device)
    history = project.history()
    async with Client(build_server(ctx)) as client:
        for action, options, rejected in (
            ("effect", {}, "effect"),
            ("renumber_ecg", {}, "renumber_ecg"),
            ("exchange", {}, "exchange"),
            ("ecg", {"single": True}, "single"),
            ("ecg", {"device_type": 6}, "device_type"),
            ("ecg", {"found_type": 0}, "found_type"),
        ):
            params = {
                "device_address": device.individual_address,
                "action": action,
                "options": options,
            }
            if batch:
                result = await data(
                    client,
                    "project_batch",
                    operations=[{"op": "edit_gira_gateway", "params": params}],
                )
                assert result["rolled_back"]
                assert f"'{rejected}'" in json.dumps(result)
            else:
                with pytest.raises(ToolError, match=f"'{rejected}'"):
                    await data(client, "project_gira_gateway_edit", **params)
            assert (
                configuration(project.find_device_by_node_id(device.node_id)) == before
            )
            assert project.history() == history


async def test_a_hager_gateway_opens_its_french_help(tmp_path, monkeypatch) -> None:
    from zipfile import ZipFile

    from xknxeditor.app import i18n as strings
    from xknxeditor.app import manufacturer_help
    from xknxeditor.app.plugins.project.tests.gira_gateway_support import (
        synthetic_application,
    )
    from xknxeditor.dali.profiles import gira_gateway_profile

    hager = gira_gateway_profile("M-0009_A-C020-13-D343-O000A")
    assert hager is not None
    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "p.xknx")
    node = ctx.api.project.add_device(
        "P-1", "HP-1", "TYA670W", synthetic_application(profile=hager)
    )
    archive = tmp_path / "product.knxprod"
    with ZipFile(archive, "w") as content:
        content.writestr("M-0009/Baggages/KnxDaliGatewayTW_040C.chm", b"aide")
    monkeypatch.setattr(manufacturer_help, "cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(
        ctx.api.catalog, "get_program_source", lambda _: (str(archive), "M-0009")
    )
    async with Client(build_server(ctx)) as client:
        for language in ("fr", "de"):  # the only file there is, whatever the language
            monkeypatch.setattr(strings, "get_locale", lambda chosen=language: chosen)
            result = await data(client, "project_gira_gateway_help", node_id=node)
            assert result["available"] is True and result["language"] == "fr"
            assert Path(result["path"]).read_bytes() == b"aide"


async def test_paste_names_the_channels_it_left_out(tmp_path: Path) -> None:
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.dali.gira_gateway_model import read_scene

    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "p.xknx")
    scene = {600: "0", 602: "0", 609: "0", 610: "173", 611: "173", 642: "0"}
    colour = {300001: "2700", 300002: "2700", 300033: "0"}
    app = synthetic_application(
        {n * 1000 + k: v for n in (1, 2, 3) for k, v in (scene | colour).items()}
    )
    node = ctx.api.project.add_device("P-1", "HP-1", "TW", app)
    assert node is not None
    async with Client(build_server(ctx)) as client:

        async def edit(action: str, /, **options: Any) -> dict[str, Any]:
            return await data(
                client,
                "project_gira_gateway_edit",
                node_id=node,
                action=action,
                options=options,
            )

        await edit("channel", number=2)
        await edit("scene", number=1)
        for channel in (1, 2):
            await edit("scene_member", number=1, target=channel, brightness=100)
        await edit("tree", action="copy", kind="scene", number=1)
        complete = await edit("tree", action="paste", kind="scenes")
        assert complete.keys() == {"node_id", "changed_parameters"}
        await edit("channel", number=2, enabled=False, confirm=True)
        pasted = await edit("tree", action="paste", kind="scenes")
    assert (pasted["left_out_channels"], pasted["left_out_scenes"]) == ([2], [])
    assert pasted["message"] == S.GIRA_GATEWAY_LEFT_OUT([2], [])
    device = ctx.api.project.find_device_by_node_id(node)
    assert device is not None
    assert [v.channel for v in read_scene(configuration(device), 3)] == [1]
