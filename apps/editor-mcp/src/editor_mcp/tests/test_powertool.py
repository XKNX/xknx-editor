"""Native setup, edit and batch use the project service transaction."""

import json

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugin_providers.powertool import configuration
from xknxeditor.app.plugins.project.tests.powertool_support import (
    current,
    native_project,
)


async def test_native_tools_share_project_state(tmp_path, monkeypatch):
    ctx = _build_ctx(tmp_path)
    proj, nid = native_project(tmp_path, monkeypatch, ctx.api.project)
    async with Client(build_server(ctx)) as client:
        capabilities = await _data(
            client, "project_plugin_capabilities", device_address="1.1.1"
        )
        assert capabilities["provider"] == "powertool"
        assert capabilities["supported"] is True
        assert capabilities["configured"] is False
        assert capabilities["preflight"] is False
        assert capabilities["programming_error"]
        assert (await _data(client, "project_setup_plugin", node_id=nid))[
            "lost_links"
        ] == []
        capabilities = await _data(client, "project_plugin_capabilities", node_id=nid)
        assert capabilities["configured"] is True
        assert capabilities["preflight"] is True
        initial = (await _data(client, "project_export_plugin_config", node_id=nid))[
            "config_json"
        ]
        assert json.loads(initial)["format"] == "PowerTool-Config"
        sections = await _data(client, "project_plugin_parameters", node_id=nid)
        assert "powertool:0:function" in str(sections)
        before = len(proj.history())
        result = await _data(
            client,
            "project_set_plugin_parameter",
            node_id=nid,
            ref_id="powertool:0:function",
            value="dim_rocker",
        )
        assert result["changed"]
        assert len(proj.history()) == before + 1
        assert configuration(current(proj, nid)).channels[0].function == "dim_rocker"
        await _data(
            client, "project_import_plugin_config", node_id=nid, config_json=initial
        )
        assert configuration(current(proj, nid)).channels[0].function == "switch_rocker"
        result = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_plugin_parameter",
                    "params": {
                        "node_id": nid,
                        "ref_id": "powertool:0:function",
                        "value": "dim_button",
                    },
                }
            ],
        )
        assert result.get("applied") == 1, result
        assert configuration(current(proj, nid)).channels[0].function == "dim_button"
    proj.close()


async def test_native_batch_setup_import_and_rollback(tmp_path, monkeypatch):
    from xknxeditor.vendor.powertool import BLOB_NAME, default_config, to_json_bytes

    ctx = _build_ctx(tmp_path)
    proj, nid = native_project(tmp_path, monkeypatch, ctx.api.project)
    address = {"device_address": "1.1.1"}
    setup = {"op": "setup_plugin", "params": address}
    edit = {
        "op": "set_plugin_parameter",
        "params": {**address, "ref_id": "powertool:0:function", "value": "dim_rocker"},
    }
    invalid_import = {
        "op": "import_plugin_config",
        "params": {
            **address,
            "config_json": to_json_bytes(default_config("02")).decode(),
        },
    }
    before = proj.cursor
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client, "project_batch", operations=[setup, edit, invalid_import]
        )
        assert result["rolled_back"] is True
        assert result["failed"] == 1
        assert result["ok"] == 2
        assert proj.cursor == before
        assert proj.device_binary_data(current(proj, nid), BLOB_NAME) is None
        valid_import = {
            "op": "import_plugin_config",
            "params": {
                "node_id": nid,
                "config_json": to_json_bytes(default_config("01")).decode(),
            },
        }
        result = await _data(
            client, "project_batch", operations=[setup, edit, valid_import]
        )
        assert result["applied"] is True
        assert result["ok"] == 3
        assert configuration(current(proj, nid)).channels[0].function == "switch_rocker"
        proj.undo()
        assert configuration(current(proj, nid)).channels[0].function == "dim_rocker"
        proj.redo()
        assert configuration(current(proj, nid)).channels[0].function == "switch_rocker"
    proj.close()


async def test_preview_enabled_and_corrupt_configuration_refusal(tmp_path, monkeypatch):
    import xml.etree.ElementTree as ET
    from types import SimpleNamespace
    from unittest.mock import Mock

    from xsdata.formats.dataclass.parsers import XmlParser

    from xknxeditor.app.plugins.project.tests.powertool_support import ROOT
    from xknxeditor.namespaces.intermediate.mask_version_t import MaskVersion
    from xknxeditor.prod import MasterData

    root = ET.parse(ROOT / "mask.xml").getroot()
    for node in root.iter():
        node.tag = node.tag.split("}")[-1]
    mask = XmlParser().from_string(ET.tostring(root, encoding="unicode"), MaskVersion)
    master = MasterData(
        SimpleNamespace(mask_versions=SimpleNamespace(mask_version=[mask]))
    )

    ctx = _build_ctx(tmp_path)
    proj, nid = native_project(tmp_path, monkeypatch, ctx.api.project)
    proj.setup_plugin(current(proj, nid))
    connector = Mock(side_effect=AssertionError("bus access"))
    ctx.api.connection.master = master
    monkeypatch.setattr(ctx.api.connection, "program_device", connector)
    async with Client(build_server(ctx)) as client:
        result = await _data(client, "project_preview_plugin", device_address="1.1.1")
        assert result["programming_allowed"] is True
        assert len(result["resources"]) == 5
        table = next(r for r in result["resources"] if r["object_index"] == 3)
        assert table["allocation_size"] == 40
        assert table["size"] < table["allocation_size"]
        assert len(result["properties"]) == 8
        assert result["controls"]
        from xknxeditor.vendor.powertool import BLOB_NAME

        proj.persist_device_blob(current(proj, nid), BLOB_NAME, b"invalid")
        response = await client.call_tool(
            "connection_program_device",
            {"node_id": nid, "without_plugin": True},
            raise_on_error=False,
        )
        assert response.is_error
        connector.assert_not_called()
    proj.close()


async def test_product_language_in_plugin_parameters(tmp_path, monkeypatch):
    from xknxeditor.app import i18n, languages

    monkeypatch.setattr(languages, "_product_language", "de-DE")
    monkeypatch.setattr(i18n, "_current_locale", "de")
    ctx = _build_ctx(tmp_path)
    project, nid = native_project(tmp_path, monkeypatch, ctx.api.project)
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_setup_plugin", node_id=nid)
        before = project.cursor
        result = await _data(client, "project_plugin_parameters", node_id=nid)
        assert "Schaltaktion der Wippe" in str(result)
        assert "Oben / Wippe" in str(result)
        monkeypatch.setattr(i18n, "_current_locale", "en")
        result = await _data(client, "project_plugin_parameters", node_id=nid)
        assert "Schaltaktion der Wippe" in str(result)
        assert "Upper / Rocker" in str(result)
        assert project.cursor == before
    project.close()


async def test_text_default_suggestions_match_gui(tmp_path, monkeypatch):
    from xknxeditor.app import languages
    from xknxeditor.app.plugin_blob_readers.powertool import read_family
    from xknxeditor.vendor.powertool.family import FamilyConfig

    ctx = _build_ctx(tmp_path)
    project, nid = native_project(tmp_path, monkeypatch, ctx.api.project)
    config = FamilyConfig("SmartTouch", database_code=20)
    monkeypatch.setattr(project, "plugin_sections", lambda *args: read_family(config))
    before = project.cursor
    async with Client(build_server(ctx)) as client:
        for language, expected in (("de-DE", "Startseite"), ("en-US", "Homepage")):
            monkeypatch.setattr(languages, "_product_language", language)
            result = await _data(client, "project_plugin_parameters", node_id=nid)
            row = next(
                p
                for section in result["sections"]
                for p in section["parameters"]
                if p["value"] == "Homepage"
            )
            assert row["default_value"] == expected
            assert row["raw_value"] == "Homepage"
    assert project.cursor == before
    project.close()


async def test_programming_reuses_cached_capabilities_before_the_fresh_image(
    tmp_path, monkeypatch
):
    import asyncio
    from concurrent.futures import Future
    from unittest.mock import AsyncMock, Mock

    from xknx import XKNX

    from xknxeditor.app import programming
    from xknxeditor.app.plugin_providers import powertool
    from xknxeditor.download.download import DownloadResult

    ctx = _build_ctx(tmp_path)
    project, node = native_project(tmp_path, monkeypatch, ctx.api.project)
    project.setup_plugin(current(project, node))
    assert project.plugin_capabilities(current(project, node)).preflight
    service = ctx.api.connection
    monkeypatch.setattr(service, "_xknx", XKNX())

    def run_now(coro):
        future = Future()
        future.set_result(asyncio.run(coro))
        return future

    monkeypatch.setattr(service, "run_async", run_now)
    load_config = Mock(wraps=powertool.from_json_bytes)
    monkeypatch.setattr(powertool, "from_json_bytes", load_config)
    bus = AsyncMock(return_value=DownloadResult())
    monkeypatch.setattr(programming, "download", bus)
    monkeypatch.setattr(programming, "_route_limited", AsyncMock(return_value=None))

    async with Client(build_server(ctx)) as client:
        for expected_reads in (1, 2):
            load_config.reset_mock()
            result = await _data(
                client, "connection_program_device", node_id=node, scope="FULL"
            )
            assert result["status"] == "programmed"
            assert load_config.call_count == expected_reads

    assert bus.await_count == 2
    project.close()


async def test_a_scope_the_device_does_not_allow_names_those_it_does(
    tmp_path, monkeypatch
):
    from concurrent.futures import Future
    from unittest.mock import Mock

    from fastmcp.exceptions import ToolError

    from xknxeditor.download.download import DownloadResult
    from xknxeditor.download.scope import DownloadScope

    ctx = _build_ctx(tmp_path)
    project, node_id = native_project(tmp_path, monkeypatch, ctx.api.project)
    project.setup_plugin(current(project, node_id))
    connection = ctx.api.connection
    monkeypatch.setattr(connection, "can_reach_bus", lambda: True)
    future = Future()
    future.set_result(DownloadResult())
    program, evaluate = Mock(return_value=future), Mock()
    monkeypatch.setattr(connection, "program_device", program)
    monkeypatch.setattr(connection, "evaluate_device", evaluate)
    async with Client(build_server(ctx)) as client:
        # Never loaded: PARTIAL is a full download, which the device allows.
        tool = "connection_program_device"
        result = await _data(client, tool, node_id=node_id, scope="PARTIAL")
        assert result["scope"] == "FULL"
        assert program.call_args.args[1] is DownloadScope.FULL
        program.reset_mock()
        for scope, named in (
            ("PARTIAL", r"PARTIAL \(here PARAMETERS\)"),
            ("GROUP_COMMUNICATION", "GROUP_COMMUNICATION"),
            ("UNLOAD", "UNLOAD"),
        ):
            for tool in ("connection_program_device", "connection_evaluate_device"):
                with pytest.raises(ToolError, match=f"{named}.* allows: FULL"):
                    await client.call_tool(tool, {"node_id": node_id, "scope": scope})
    program.assert_not_called()
    evaluate.assert_not_called()
    project.close()
