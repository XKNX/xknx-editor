"""Stored-blob inspection and conversion through MCP and batch."""

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugin_providers.powertool import configuration
from xknxeditor.app.plugins.project.tests.powertool_blob_support import (
    original_blob,
    stored_blob_cases,
    stored_linked_project,
)
from xknxeditor.app.plugins.project.tests.powertool_dpts_support import stored_project
from xknxeditor.app.plugins.project.tests.powertool_samples_support import flag_project
from xknxeditor.app.plugins.project.tests.powertool_support import (
    assert_current_blob,
    current,
    native_project,
)
from xknxeditor.vendor.powertool import BLOB_NAME


async def test_stored_units_and_object_types_match_gui_without_conversion(
    tmp_path, monkeypatch
):
    from xknxeditor.app import languages

    monkeypatch.setattr(languages, "_product_language", "de-DE")
    ctx = _build_ctx(tmp_path)
    project, nid, original = stored_project(
        tmp_path, monkeypatch, service=ctx.api.project
    )
    device = current(project, nid)
    cursor = project.cursor
    links = project.group_communication_for(device).links
    async with Client(build_server(ctx)) as client:
        result = await _data(client, "project_plugin_parameters", node_id=nid)
        timer = next(
            p
            for section in result["sections"]
            for p in section["parameters"]
            if p["ref_id"] == "powertool:0:duration_of_long_operation_s"
        )
        assert timer["label"] == "Schwelle für langen Tastendruck (ms)"
        assert timer["value"] == "400"
        result = await _data(client, "project_list_com_objects", node_id=nid)
        assert [co["dpt"] for co in result["items"]] == ["1.001", "3.007"]
        assert project.cursor == cursor
        assert project.device_binary_data(device, "PT2EtsPlugin") == original
        assert project.device_binary_data(device, BLOB_NAME) is None
        await _data(
            client,
            "project_set_plugin_parameter",
            node_id=nid,
            ref_id=timer["ref_id"],
            value="500",
        )
    device = current(project, nid)
    assert (
        configuration(device).channels[0].values["duration_of_long_operation_s"] == 500
    )
    assert project.group_communication_for(device).links == links
    assert project.cursor == cursor + 1
    project.close()


@pytest.mark.parametrize(
    "operation", ["import_stored_plugin_config", "set_plugin_parameter"]
)
async def test_first_conversion_keeps_effective_flags_via_batch(
    tmp_path, monkeypatch, operation
):
    ctx = _build_ctx(tmp_path)
    project, nid, original = flag_project(
        tmp_path, monkeypatch, None, False, service=ctx.api.project
    )
    device = current(project, nid)
    links = project.group_communication_for(device).links
    params = {"device_address": "1.1.1"}
    if operation == "set_plugin_parameter":
        params.update(ref_id="powertool:0:duration_of_long_operation_s", value="500")
    cursor = project.cursor
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client, "project_batch", operations=[{"op": operation, "params": params}]
        )
        assert result["applied"] == 1
    assert project.cursor == cursor + 1
    device = current(project, nid)
    assert project.prepared_download(device).image.object_segments[3].hex() == (
        "0006d700d700d700d70047004700"
    )
    assert project.group_communication_for(device).links == links
    assert_current_blob(project, nid)
    project.undo()
    assert project.device_binary_data(current(project, nid), "PT2EtsPlugin") == original
    assert project.group_communication_for(current(project, nid)).links == links
    project.close()


@stored_blob_cases("matrix/01-00018-App_DimmenWippeTBA")
async def test_mcp_imports_stored_blob_and_batch_rolls_back(
    tmp_path, monkeypatch, case
):
    ctx = _build_ctx(tmp_path)
    project, nid, original = stored_linked_project(
        tmp_path,
        monkeypatch,
        ctx.api.project,
        function="dim_rocker",
        case=case,
    )
    links = project.group_communication_for(current(project, nid)).links
    async with Client(build_server(ctx)) as client:
        rows = await _data(client, "project_plugin_parameters", device_address="1.1.1")
        assert rows["sections"]
        assert all(p["writable"] for s in rows["sections"] for p in s["parameters"])
        capabilities = await _data(client, "project_plugin_capabilities", node_id=nid)
        assert capabilities["importable_blob"] == "PT2EtsPlugin"
        before = project.cursor
        result = await _data(
            client, "project_import_stored_plugin_config", device_address="1.1.1"
        )
        assert result == {"lost_links": []}
        assert project.group_communication_for(current(project, nid)).links == links
        assert project.cursor == before + 1
        assert configuration(current(project, nid)).channels[0].function == "dim_rocker"
        project.undo()
        before = project.cursor
        await _data(
            client,
            "project_batch",
            operations=[
                {"op": "import_stored_plugin_config", "params": {"node_id": nid}},
                {
                    "op": "set_plugin_parameter",
                    "params": {
                        "node_id": nid,
                        "ref_id": "powertool:0:function",
                        "value": "unknown",
                    },
                },
            ],
        )
        assert project.cursor == before
        assert project.group_communication_for(current(project, nid)).links == links
        assert project.device_binary_data(current(project, nid), BLOB_NAME) is None
        assert (
            project.device_binary_data(current(project, nid), "PT2EtsPlugin")
            == original
        )
        result = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "import_stored_plugin_config",
                    "params": {"device_address": "1.1.1"},
                },
            ],
        )
        assert result["applied"] == 1
        assert project.group_communication_for(current(project, nid)).links == links
        assert configuration(current(project, nid)).channels[0].function == "dim_rocker"
    project.close()


async def test_corrupt_original_reports_actionable_error_and_normalized_edit(
    tmp_path, monkeypatch
):
    ctx = _build_ctx(tmp_path)
    project, nid = native_project(tmp_path, monkeypatch, ctx.api.project)
    project.persist_device_blob(current(project, nid), "PT2EtsPlugin", b"\x00invalid")
    async with Client(build_server(ctx)) as client:
        with pytest.raises(Exception, match="Invalid or oversized PowerTool blob"):
            await _data(client, "project_plugin_parameters", node_id=nid)
        project.persist_device_blob(
            current(project, nid),
            "PT2EtsPlugin",
            original_blob("matrix/01-00001-default"),
        )
        result = await _data(
            client,
            "project_set_plugin_parameter",
            node_id=nid,
            ref_id="powertool:0:working_mode_of_the_rocker_switch_for_switching",
            value="00",
        )
        assert result["value"] == "0"
        assert result["changed"] is False
    project.close()


async def test_mcp_edits_saved_config_directly_and_batch_undoes_conversion(
    tmp_path, monkeypatch
):
    ctx = _build_ctx(tmp_path)
    project, nid = native_project(tmp_path, monkeypatch, ctx.api.project)
    original = original_blob()
    project.persist_device_blob(current(project, nid), "PT2EtsPlugin", original)
    before = project.cursor
    async with Client(build_server(ctx)) as client:
        capabilities = await _data(client, "project_plugin_capabilities", node_id=nid)
        assert capabilities["configured"] and capabilities["readable"]
        assert capabilities["stored_configuration"] and capabilities["preflight"]
        rows = await _data(client, "project_plugin_parameters", node_id=nid)
        assert any(
            p["value"] == "dim_rocker"
            for s in rows["sections"]
            for p in s["parameters"]
        )
        assert project.cursor == before
        response = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_plugin_parameter",
                    "params": {
                        "node_id": nid,
                        "ref_id": "powertool:0:function",
                        "value": "switch_rocker",
                    },
                },
                {
                    "op": "set_plugin_parameter",
                    "params": {
                        "node_id": nid,
                        "ref_id": "powertool:0:function",
                        "value": "invalid",
                    },
                },
            ],
        )
        assert response["applied"] == 0
        assert project.cursor == before
        assert project.device_binary_data(current(project, nid), BLOB_NAME) is None
        assert (
            project.device_binary_data(current(project, nid), "PT2EtsPlugin")
            == original
        )
        result = await _data(
            client,
            "project_set_plugin_parameter",
            node_id=nid,
            ref_id="powertool:0:function",
            value="switch_rocker",
        )
        assert result["changed"]
        assert project.cursor == before + 1
        assert (
            configuration(current(project, nid)).channels[0].function == "switch_rocker"
        )
        assert assert_current_blob(project, nid) != original
    project.close()


async def test_mcp_rtc_pages_raw_values_and_search_match_gui(tmp_path, monkeypatch):
    from xknxeditor.app.plugin_blob_readers.powertool import read_original
    from xknxeditor.app.plugins.project.tests.powertool_blob_support import host_blob

    ctx = _build_ctx(tmp_path)
    project, nid = native_project(tmp_path, monkeypatch, ctx.api.project)
    data = host_blob()
    project.persist_device_blob(current(project, nid), "PT2EtsPlugin", data)
    gui = read_original(data)
    async with Client(build_server(ctx)) as client:
        result = await _data(client, "project_plugin_parameters", node_id=nid)
        assert [(s["section"], len(s["parameters"])) for s in result["sections"]] == [
            (s.section, len(s.parameters)) for s in gui
        ]
        rtc = next(
            s
            for s in result["sections"]
            if s["section"] == "2: Room Temperature Control"
        )
        assert any(p.get("group") == "Heating Control" for p in rtc["parameters"])
        assert any(s.get("collapsed") for s in result["sections"])
        result = await _data(
            client, "project_plugin_parameters", node_id=nid, search="257"
        )
        assert any(
            p["value"] == "257" for s in result["sections"] for p in s["parameters"]
        )
    project.close()


@stored_blob_cases()
async def test_mcp_archive_export_uses_plugin_writeback(tmp_path, monkeypatch, case):

    from xknxeditor.app.plugins.project.plugin_export import binary_data_for_export
    from xknxeditor.proj import export_knxproj

    ctx = _build_ctx(tmp_path)
    project, nid, _ = stored_linked_project(
        tmp_path, monkeypatch, ctx.api.project, case=case
    )
    # The export evaluates a copy of the project, which resolves the application itself.
    from xknxeditor.app.plugins.project.service import ProjectService

    app = project._resolve_app("", None)
    second = project._second_application_source("")
    monkeypatch.setattr(ProjectService, "_resolve_app", lambda *_args: app)
    monkeypatch.setattr(
        ProjectService, "_second_application_source", lambda *_args: second
    )
    monkeypatch.setattr(ProjectService, "_application_source", lambda *_args: None)
    project.import_stored_plugin_config(current(project, nid))
    active_blob = assert_current_blob(project, nid)
    captured = {}

    def export(source, dest, **kwargs):
        assert kwargs["binary_data_transform"] is binary_data_for_export
        kwargs["fetch_master"] = False
        result = export_knxproj(source, dest, **kwargs)
        captured["result"] = result
        return result

    monkeypatch.setattr("xknxeditor.app.export_snapshot.export_knxproj", export)
    async with Client(build_server(ctx)) as client:
        await _data(
            client, "project_export_knxproj", dest=str(tmp_path / "mcp.knxproj")
        )
    import zipfile

    from xknxeditor.vendor.powertool.native import from_original

    with zipfile.ZipFile(tmp_path / "mcp.knxproj") as archive:
        active = next(n for n in archive.namelist() if n.endswith("_PT2EtsPlugin.dat"))
        assert not any(
            n.endswith("_PowerTool.2DOriginal.dat") for n in archive.namelist()
        )
        assert archive.read(active) == active_blob
        assert from_original(archive.read(active)).channels
    assert captured
    project.close()
