import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.plugin_blob_cache_support import FIXTURES
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client

from editor_gui.tests.mcp.server_support import _build_project_plugin
from xknxeditor.app import plugin_params
from xknxeditor.app.plugins.project.tests.powertool_support import (
    current,
    native_project,
)


@pytest.mark.parametrize(
    ("filename", "blob_name", "reader"),
    [
        ("siemens_n141_blob_para.dat", "BLOB_PARA", "siemens_dali"),
        ("dali_gc16_backup.dat", "DaliGC16-Backup-Store", "dali_backup"),
        ("dali_e64pro_backup.dat", "DaliE64Pro-Backup-Store", "dali_backup"),
    ],
)
async def test_blob_edits_refresh_gui_and_mcp(
    tmp_path, monkeypatch, filename, blob_name, reader
):
    ctx = _build_ctx(tmp_path)
    project, node_id = native_project(tmp_path, monkeypatch, ctx.api.project)
    plugin = _build_project_plugin(ctx.api)
    mapping = plugin_params.PluginMapping((), "DALI", (), blob_reader=reader)
    monkeypatch.setattr(plugin_params, "mapping_for_device", lambda _: mapping)
    original = (FIXTURES / filename).read_bytes()
    project.persist_device_blob(current(project, node_id), blob_name, original)

    def sections():
        return project.plugin_sections(current(project, node_id), mapping)

    initial = sections()
    parameter = next(
        p
        for section in initial
        for p in section.parameters
        if p.writable
        and (
            (p.ref_id.startswith("siemens_blob:") and p.value.isdigit())
            or (
                p.ref_id.startswith("dali_backup:")
                and p.ref_id.endswith(":description")
            )
        )
    )

    def value():
        return next(
            p.value
            for section in sections()
            for p in section.parameters
            if p.ref_id == parameter.ref_id
        )

    async with Client(build_server(ctx)) as client:
        await _data(client, "project_plugin_parameters", node_id=node_id)
        cursor = project.cursor
        changed_value = (
            str(int(parameter.value) + 1) if reader == "siemens_dali" else "Hall"
        )
        plugin.handle_param_change(
            current(project, node_id), parameter.ref_id, changed_value
        )
        assert project.cursor == cursor + 1
        assert value() == changed_value
        listed = await _data(client, "project_plugin_parameters", node_id=node_id)
        assert (
            next(
                p["value"]
                for s in listed["sections"]
                for p in s["parameters"]
                if p["ref_id"] == parameter.ref_id
            )
            == changed_value
        )
        next_value = (
            str(int(changed_value) + 1) if reader == "siemens_dali" else "Office"
        )
        result = await _data(
            client,
            "project_set_plugin_parameter",
            node_id=node_id,
            ref_id=parameter.ref_id,
            value=next_value,
        )
        assert result["changed"] and value() == next_value
        edited = project.device_binary_data(current(project, node_id), blob_name)
        project.undo()
        assert value() == changed_value
        project.undo()
        assert value() == parameter.value
        assert (
            project.device_binary_data(current(project, node_id), blob_name) == original
        )
        project.redo()
        project.redo()
        assert value() == next_value
        project.close()
        project.open(tmp_path / "project.xknx")
        assert value() == next_value
        assert (
            project.device_binary_data(current(project, node_id), blob_name) == edited
        )
    project.close()
