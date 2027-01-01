"""Blob edits refresh the shared parameter view and survive undo and reopening."""

import re

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.tests.plugin_blob_cache_support import FIXTURES
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app import plugin_params
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.tests.powertool_support import (
    current,
    native_project,
)


async def test_dali_fade_choice_keeps_wire_code_through_mcp(tmp_path, monkeypatch):
    ctx = _build_ctx(tmp_path)
    project, node = native_project(tmp_path, monkeypatch, ctx.api.project)
    mapping = plugin_params.PluginMapping((), "DALI", (), blob_reader="dali_backup")
    monkeypatch.setattr(plugin_params, "mapping_for_device", lambda _: mapping)
    name = "DaliGC16-Backup-Store"
    original = (FIXTURES / "dali_gc16_backup.dat").read_bytes()
    project.persist_device_blob(current(project, node), name, original)
    try:
        async with Client(build_server(ctx)) as client:
            listed = await _data(client, "project_plugin_parameters", node_id=node)
            row = next(
                p
                for s in listed["sections"]
                for p in s["parameters"]
                if p["ref_id"].endswith(":fadeTime")
            )
            assert {v["value"]: v["label"] for v in row["choices"]}["9"] == "10 s"
            await _data(
                client,
                "project_set_plugin_parameter",
                node_id=node,
                ref_id=row["ref_id"],
                value="9",
            )
            data = project.device_binary_data(current(project, node), name)
            from xknxeditor.app.plugin_blob_readers.dali_backup import read

            changed = next(
                p
                for s in read(data, name)
                for p in s.parameters
                if p.ref_id == row["ref_id"]
            )
            assert changed.value == "9"
            project.undo()
            assert project.device_binary_data(current(project, node), name) == original
    finally:
        project.close()


async def test_scene_value_out_of_range_is_refused_through_mcp(tmp_path, monkeypatch):
    ctx = _build_ctx(tmp_path)
    project, node = native_project(tmp_path, monkeypatch, ctx.api.project)
    mapping = plugin_params.PluginMapping((), "DALI", (), blob_reader="dali_backup")
    monkeypatch.setattr(plugin_params, "mapping_for_device", lambda _: mapping)
    name = "DaliGC16-Backup-Store"
    original = (FIXTURES / "dali_gc16_backup.dat").read_bytes()
    project.persist_device_blob(current(project, node), name, original)
    cursor = project.cursor
    try:
        async with Client(build_server(ctx)) as client:
            listed = await _data(client, "project_plugin_parameters", node_id=node)
            refs = [
                p["ref_id"]
                for s in listed["sections"]
                for p in s["parameters"]
                if ":scenes:" in p["ref_id"]
            ]
            scene = next(ref for ref in refs if ref.endswith(":knxScene"))
            level = next(ref for ref in refs if ref.endswith(":value"))
            for ref, values, minimum, maximum in (
                (level, ("101", "-1", "abc"), 0, 100),
                (scene, ("0", "65", "abc"), 1, 64),
            ):
                message = S.E64_NUMBER_RANGE.format(minimum=minimum, maximum=maximum)
                for value in values:
                    with pytest.raises(ToolError, match=re.escape(message)):
                        await _data(
                            client,
                            "project_set_plugin_parameter",
                            node_id=node,
                            ref_id=ref,
                            value=value,
                        )
                    stored = project.device_binary_data(current(project, node), name)
                    assert stored == original
                    assert project.cursor == cursor
    finally:
        project.close()


async def test_collection_add_remove_refreshes_cache_and_is_undoable(
    tmp_path, monkeypatch
):
    ctx = _build_ctx(tmp_path)
    project, node_id = native_project(tmp_path, monkeypatch, ctx.api.project)
    mapping = plugin_params.PluginMapping((), "DALI", (), blob_reader="siemens_dali")
    monkeypatch.setattr(plugin_params, "mapping_for_device", lambda _: mapping)
    original = (FIXTURES / "siemens_n141_blob_para.dat").read_bytes()
    project.persist_device_blob(current(project, node_id), "BLOB_PARA", original)

    def section():
        return next(
            s
            for s in project.plugin_sections(current(project, node_id), mapping)
            if s.collection and s.collection.container_tag == "SensorList"
        )

    initial = section()
    async with Client(build_server(ctx)) as client:
        cursor = project.cursor
        added = await _data(
            client,
            "project_add_plugin_item",
            node_id=node_id,
            section=initial.section,
            item_type=initial.collection.item_types[0][0],
            name="Sensor",
        )
        assert added["added"] and project.cursor == cursor + 1
        assert len(section().parameters) == added["count"] > len(initial.parameters)
        added_label = next(
            p.label for p in section().parameters if p not in initial.parameters
        )
        listed = await _data(client, "project_plugin_parameters", node_id=node_id)
        added_id = next(
            p["item_id"]
            for s in listed["sections"]
            if s["section"] == initial.section
            for p in s["parameters"]
            if p["label"] == added_label
        )
        project.undo()
        assert section().parameters == initial.parameters
        project.redo()
        added_blob = project.device_binary_data(current(project, node_id), "BLOB_PARA")
        removed = await _data(
            client,
            "project_remove_plugin_item",
            node_id=node_id,
            section=initial.section,
            item_id=added_id,
        )
        assert removed["removed"] and section().parameters == initial.parameters
        cursor = project.cursor
        with pytest.raises(Exception, match="no item"):
            await _data(
                client,
                "project_remove_plugin_item",
                node_id=node_id,
                section=initial.section,
                item_id=added_id,
            )
        assert project.cursor == cursor
        project.undo()
        assert len(section().parameters) == added["count"]
        assert (
            project.device_binary_data(current(project, node_id), "BLOB_PARA")
            == added_blob
        )
        project.redo()
        assert section().parameters == initial.parameters
    project.close()
