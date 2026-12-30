"""MCP tools and project_batch support for Siemens DALI-2 channel assignments."""

from __future__ import annotations

import json

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.siemens_dali2_support import (
    build_siemens_dali2_app,
    cached_blob,
)
from xknxeditor.app.siemens_dali2_assignments import BLOB_NAME


def _setup(tmp_path, monkeypatch, *, twin: bool = True, version: str = "30"):
    app = build_siemens_dali2_app(
        twin=twin,
        version=version,
        channel_count=4,
        brightness_count=2,
        presence_count=2,
        key_pair_count=2,
    )
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "siemens_mcp.xknx")
    # On the class, so that a dry run's copy of the project finds the application too.
    monkeypatch.setattr(ProjectService, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(ProjectService, "_application_source", lambda *args: None)
    node_id = project.add_device("P-1", "HP-1", "Siemens DALI-2", app)
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    project.persist_device_blob(device, BLOB_NAME, cached_blob())
    return ctx, node_id, device.individual_address


async def test_mcp_siemens_dali2_assignments_read_edit_and_annotations(
    tmp_path, monkeypatch
):
    ctx, node_id, address = _setup(tmp_path, monkeypatch)
    try:
        async with Client(build_server(ctx)) as client:
            tools = {t.name: t for t in await client.list_tools()}
            assert tools["project_siemens_dali2_assignments"].annotations.read_only_hint
            assert not tools[
                "project_siemens_dali2_assignments"
            ].annotations.open_world_hint
            assert not tools["project_siemens_dali2_edit"].annotations.read_only_hint
            assert not tools["project_siemens_dali2_edit"].annotations.destructive_hint
            assert not tools["project_siemens_dali2_edit"].annotations.open_world_hint

            # Read by device_address (offline, no bus connection).
            line0 = await _data(
                client, "project_siemens_dali2_assignments", device_address=address
            )
            assert line0["node_id"] == node_id
            assert line0["writable"] is True
            assert line0["active_counts"] == {
                "ecg": 4,
                "brightness": 2,
                "presence": 2,
                "key": 4,
            }

            # Read line 2 -> read-only.
            line1 = await _data(
                client,
                "project_siemens_dali2_assignments",
                node_id=node_id,
                line=1,
            )
            assert line1["writable"] is False
            assert "Line 2" in line1["writable_reason"]

            # Assign ECG by device_address, then assign brightness sensor using cached Rnd/resolution.
            edited = await _data(
                client,
                "project_siemens_dali2_edit",
                device_address=address,
                action="assign_ecg",
                short_address=3,
                channel=2,
                random_address=0xABCDEF,
            )
            assert edited["ecgs"] == [
                {
                    "slot": 3,
                    "short_address": 3,
                    "random_address": 0xABCDEF,
                    "random_address_hex": "ABCDEF",
                    "channel_idx": 1,
                    "channel": 2,
                }
            ]

            sensor_edited = await _data(
                client,
                "project_siemens_dali2_edit",
                node_id=node_id,
                action="assign_sensor",
                kind="brightness",
                short_address=0,
                instance_number=1,
                channel=1,
            )
            assert sensor_edited["brightness"][0]["resolution"] == 12
            assert sensor_edited["brightness"][0]["channel"] == 1

            # Verify Dali2DcaBinaryData blob updated.
            device = ctx.api.project.find_device_by_node_id(node_id)
            assert device is not None
            blob = json.loads(
                ctx.api.project.device_binary_data(device, BLOB_NAME) or b"{}"
            )
            assert (
                blob["RuntimeDataSensorLine1"][
                    "FoundSensorsWithInstancesSortedByShortAddress"
                ]["0"]["ListOfInstances"]["1"]["LinkedToSensorNumber"]
                == 1
            )

            # Booleans rejected by StrictInt (including node_id=True).
            with pytest.raises(ToolError):
                await client.call_tool(
                    "project_siemens_dali2_assignments", {"node_id": True}
                )
            with pytest.raises(ToolError):
                await client.call_tool(
                    "project_siemens_dali2_edit",
                    {
                        "node_id": True,
                        "action": "assign_ecg",
                        "short_address": 4,
                        "channel": 1,
                        "random_address": 0x111111,
                    },
                )
            with pytest.raises(ToolError):
                await client.call_tool(
                    "project_siemens_dali2_edit",
                    {
                        "node_id": node_id,
                        "action": "assign_ecg",
                        "short_address": True,
                        "channel": 1,
                        "random_address": 0x111111,
                    },
                )

            # expected_project_revision guards concurrent edits.
            assert "expected_project_revision" in tools[
                "project_siemens_dali2_edit"
            ].input_schema.get("properties", {})
            with pytest.raises(ToolError):
                await client.call_tool(
                    "project_siemens_dali2_edit",
                    {
                        "node_id": node_id,
                        "action": "assign_ecg",
                        "short_address": 4,
                        "channel": 1,
                        "random_address": 0x555555,
                        "expected_project_revision": ctx.api.project.revision + 99,
                    },
                )

            # Line 2 write rejected cleanly.
            with pytest.raises(ToolError, match="Line 2"):
                await client.call_tool(
                    "project_siemens_dali2_edit",
                    {
                        "node_id": node_id,
                        "action": "assign_ecg",
                        "line": 1,
                        "short_address": 0,
                        "channel": 1,
                        "random_address": 0x111111,
                    },
                )
    finally:
        ctx.api.project.close()


async def test_mcp_batch_edit_siemens_dali2_atomic_and_rollback(tmp_path, monkeypatch):
    ctx, node_id, address = _setup(tmp_path, monkeypatch)
    try:
        async with Client(build_server(ctx)) as client:
            # Atomic batch assigns two ECGs and one presence sensor in one undo step.
            cursor_before = ctx.api.project.cursor
            result = await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "edit_siemens_dali2",
                        "params": {
                            "device_address": address,
                            "action": "assign_ecg",
                            "short_address": 0,
                            "channel": 1,
                            "random_address": 0x111111,
                        },
                    },
                    {
                        "op": "edit_siemens_dali2",
                        "params": {
                            "node_id": node_id,
                            "action": "assign_ecg",
                            "short_address": 1,
                            "channel": 1,
                            "random_address": 0x222222,
                        },
                    },
                    {
                        "op": "edit_siemens_dali2",
                        "params": {
                            "device_address": address,
                            "action": "assign_sensor",
                            "kind": "presence",
                            "short_address": 0,
                            "instance_number": 0,
                            "channel": 1,
                        },
                    },
                ],
            )
            assert result["applied"] is True
            assert result["ok"] == 3
            assert ctx.api.project.cursor > cursor_before

            # Failing later op rolls back earlier ops in the batch.
            cursor_mid = ctx.api.project.cursor
            failed = await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "edit_siemens_dali2",
                        "params": {
                            "node_id": node_id,
                            "action": "assign_ecg",
                            "short_address": 2,
                            "channel": 2,
                            "random_address": 0x333333,
                        },
                    },
                    {
                        "op": "edit_siemens_dali2",
                        "params": {
                            "node_id": node_id,
                            "action": "assign_ecg",
                            "line": 1,
                            "short_address": 0,
                            "channel": 1,
                            "random_address": 0x444444,
                        },
                    },
                ],
            )
            assert failed["rolled_back"] is True
            assert ctx.api.project.cursor == cursor_mid
            state = await _data(
                client, "project_siemens_dali2_assignments", node_id=node_id
            )
            assert [e["short_address"] for e in state["ecgs"]] == [0, 1]

            # Booleans in batch op (including node_id=True) are rejected cleanly.
            bad_node = await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "edit_siemens_dali2",
                        "params": {
                            "node_id": True,
                            "action": "assign_ecg",
                            "short_address": 2,
                            "channel": 1,
                            "random_address": 0x555555,
                        },
                    }
                ],
            )
            assert bad_node["rolled_back"] is True
            assert "integer" in bad_node["results"][0]["error"]

            bad_bool = await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "edit_siemens_dali2",
                        "params": {
                            "node_id": node_id,
                            "action": "assign_ecg",
                            "short_address": False,
                            "channel": 1,
                            "random_address": 0x555555,
                        },
                    }
                ],
            )
            assert bad_bool["rolled_back"] is True
            assert "integer" in bad_bool["results"][0]["error"]
    finally:
        ctx.api.project.close()


async def test_mcp_batch_preview_of_siemens_dali2_works_on_a_copy(
    tmp_path, monkeypatch
):
    ctx, node_id, address = _setup(tmp_path, monkeypatch)
    try:
        async with Client(build_server(ctx)) as client:
            read_before = await _data(
                client, "project_siemens_dali2_assignments", device_address=address
            )
            cursor_before = ctx.api.project.cursor
            preview = await _data(
                client,
                "project_batch",
                dry_run=True,
                operations=[
                    {
                        "op": "edit_siemens_dali2",
                        "params": {
                            "device_address": address,
                            "action": "assign_ecg",
                            "short_address": 0,
                            "channel": 1,
                            "random_address": 0x111111,
                        },
                    },
                    # Only the copy has the ECG 0 assignment above, so ECG 3 is still unassigned there.
                    {
                        "op": "edit_siemens_dali2",
                        "params": {
                            "node_id": node_id,
                            "action": "unassign_ecg",
                            "short_address": 3,
                        },
                    },
                ],
            )
            assert preview["dry_run"] is True
            assert preview["results"][0]["valid"] is True
            assert preview["results"][1]["valid"] is False
            assert preview["results"][1]["issue"] == "ECG 3 is not assigned on line 1."
            assert preview["valid"] is False
            # The open project is untouched by the preview.
            assert ctx.api.project.cursor == cursor_before
            assert (
                await _data(
                    client, "project_siemens_dali2_assignments", device_address=address
                )
                == read_before
            )
    finally:
        ctx.api.project.close()


async def test_mcp_copies_leave_out_the_assigned_lamps_and_say_so(
    tmp_path, monkeypatch
):
    ctx, node_id, address = _setup(tmp_path, monkeypatch)
    project = ctx.api.project
    try:
        async with Client(build_server(ctx)) as client:
            await _data(
                client,
                "project_siemens_dali2_edit",
                node_id=node_id,
                action="assign_ecg",
                short_address=2,
                random_address=0xABCDEF,
                channel=2,
            )
            told = [
                {"device": f"{address} Siemens DALI-2", "what": what}
                for what in (
                    "Found DALI devices and their assignments",
                    f"Plugin data {BLOB_NAME}",
                )
            ]
            copied = await _data(client, "project_copy_device", node_id=node_id)
            assert copied["not_copied"] == told
            pasted = await _data(
                client,
                "project_paste_special",
                kind="device",
                ids=[node_id],
                target_kind="segment",
                target_id=project.device_segments()[node_id],
            )
            assert pasted["not_copied"] == told
            extended = await _data(
                client, "project_extended_copy", node_ids=[node_id], count=1
            )
            assert told[0]["what"] in extended["errors"][0]
            (target,) = copied["node_ids"]
            result = await _data(
                client,
                "project_copy_device_configuration",
                source_node_id=node_id,
                target_node_ids=[target],
            )
            assert result["items"][0]["not_copied"] == told
            for copy in (target, *pasted["created"], *extended["ids"]):
                state = await _data(
                    client, "project_siemens_dali2_assignments", node_id=copy
                )
                assert state["ecgs"] == []
    finally:
        project.close()
