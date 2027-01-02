"""MCP tool tests for Gira / Insta DALI project & live bus tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.tests.gira_dali_support import (
    _attach_fake_gira_device,
    _bind_programmer,
    _FakeGiraProgrammer,
)
from editor_mcp.tests.server_support import _build_ctx
from xknxeditor.app.gira_dali import read_project_line
from xknxeditor.dali.gira_model import (
    PID_PROJECT_DEVICE_ID,
    GiraFunctionState,
)


async def test_mcp_project_gira_dali_read(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    _attach_fake_gira_device(ctx)
    mcp = build_server(ctx)

    async with Client(mcp) as client:
        res = await client.call_tool(
            "project_gira_dali_read",
            {"device_address": "1.1.30", "line": 0},
        )
        cfg_res = await client.call_tool(
            "project_gira_dali_config",
            {"device_address": "1.1.30", "line": 0},
        )
    data = json.loads(res.content[0].text)  # type: ignore[union-attr]
    assert data["node_id"] == 30
    assert data["project_id"] == "2026-10-18 12:29:49"
    assert data["ecg_count"] == 1
    assert data["ecgs"][0]["name"] == "Bad E"
    assert data["ecgs"][0]["device_type_label"] == "DT8 Colour (Tc)"
    assert data["ecgs"][0]["long_address_hex"] == "0BB930"
    assert data["groups"] == {"1": [0]}
    assert data["group_names"] == {"1": "Diele"}
    assert data["single_devices"] == [
        {
            "device_no": 1,
            "name": "Mirror Spot",
            "device_type": 6,
            "device_type_label": "DT8 Tc",
            "short_address": 9,
            "assigned": True,
        }
    ]
    assert data["control_device_count"] == 1
    assert data["control_devices"][0]["name"] == "Hallway PIR"
    assert (
        data["control_devices"][0]["instances"][0]["instance_type_label"]
        == "3 (Presence)"
    )

    cfg = json.loads(cfg_res.content[0].text)  # type: ignore[union-attr]
    assert cfg["addressing_mode"] == "groups_16_and_devices"
    assert cfg["compatibility_mode"] is True
    assert cfg["adapt_brightness"] is True
    assert cfg["allow_multiple_groups"] is False
    assert cfg["groups"] == [
        {"group_no": 1, "name": "Diele", "scope": "TW", "scope_code": 1, "max_ecgs": 64}
    ]
    assert cfg["single_devices"] == data["single_devices"]
    assert cfg["scenes"] == [{"slot": 1, "scene_no": 4, "name": "Evening"}]


async def test_mcp_project_gira_dali_edit(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    _dev, _values, recorded = _attach_fake_gira_device(ctx)
    mcp = build_server(ctx)

    async with Client(mcp) as client:
        # Multi-group is rejected when disabled on the line
        with pytest.raises(ToolError, match="multiple"):
            await client.call_tool(
                "project_gira_dali_edit",
                {
                    "action": "set_ecg_groups",
                    "device_address": "1.1.30",
                    "short_address": 0,
                    "groups": [2, 4],
                },
            )

        res = await client.call_tool(
            "project_gira_dali_edit",
            {
                "action": "set_ecg_groups",
                "device_address": "1.1.30",
                "short_address": 0,
                "groups": [2, 4],
                "allow_multiple_groups": True,
            },
        )
        data = json.loads(res.content[0].text)  # type: ignore[union-attr]
        assert data["ecgs"][0]["groups"] == [2, 4]

        res2 = await client.call_tool(
            "project_gira_dali_edit",
            {
                "action": "set_group_members",
                "node_id": 30,
                "group": 6,
                "members": [0],
                "allow_multiple_groups": True,
                "update_project_id": True,
            },
        )
        data2 = json.loads(res2.content[0].text)  # type: ignore[union-attr]
        assert data2["groups"]["6"] == [0]

        # Clear groups, then assign single-device channel 1, which always has a short address
        await client.call_tool(
            "project_gira_dali_edit",
            {
                "action": "set_ecg_groups",
                "node_id": 30,
                "short_address": 0,
                "groups": [],
            },
        )
        res_sd = await client.call_tool(
            "project_gira_dali_edit",
            {
                "action": "assign_single_device",
                "node_id": 30,
                "device_no": 1,
                "short_address": 0,
            },
        )
        data_sd = json.loads(res_sd.content[0].text)  # type: ignore[union-attr]
        assert data_sd["single_devices"][0]["short_address"] == 0

        with pytest.raises(ToolError, match="always has a short address"):
            await client.call_tool(
                "project_gira_dali_edit",
                {"action": "assign_single_device", "node_id": 30, "device_no": 1},
            )

        res3 = await client.call_tool(
            "project_gira_dali_edit",
            {
                "action": "move_or_swap_ecg",
                "node_id": 30,
                "short_address": 0,
                "target_short_address": 7,
            },
        )
        data3 = json.loads(res3.content[0].text)  # type: ignore[union-attr]
        assert data3["ecgs"][0]["short_address"] == 7
        assert data3["ecgs"][0]["name"] == "Bad E"

        res_rename = await client.call_tool(
            "project_gira_dali_edit",
            {
                "action": "rename_ecg",
                "node_id": 30,
                "short_address": 7,
                "name": "Kitchen Spot",
            },
        )
        data_rename = json.loads(res_rename.content[0].text)  # type: ignore[union-attr]
        assert data_rename["ecgs"][0]["name"] == "Kitchen Spot"

        res_rename_sensor = await client.call_tool(
            "project_gira_dali_edit",
            {
                "action": "rename_sensor",
                "node_id": 30,
                "short_address": 2,
                "name": "Entry Motion",
            },
        )
        data_sensor = json.loads(res_rename_sensor.content[0].text)  # type: ignore[union-attr]
        assert data_sensor["control_devices"][0]["name"] == "Entry Motion"

        res4 = await client.call_tool(
            "project_gira_dali_edit",
            {
                "action": "remove_ecg",
                "node_id": 30,
                "short_address": 7,
            },
        )
        data4 = json.loads(res4.content[0].text)  # type: ignore[union-attr]
        assert data4["ecg_count"] == 0
        assert data4["single_devices"][0]["short_address"] == 7

        with pytest.raises(ToolError):
            await client.call_tool(
                "project_gira_dali_edit",
                {"action": "remove_ecg", "node_id": 30},
            )
        with pytest.raises(ToolError):
            await client.call_tool(
                "project_gira_dali_edit",
                {"action": "rename_ecg", "node_id": 30, "short_address": 0},
            )
        with pytest.raises(ToolError):
            await client.call_tool(
                "project_gira_dali_edit",
                {"action": "rename_sensor", "node_id": 30, "short_address": 2},
            )
        with pytest.raises(ToolError):
            await client.call_tool(
                "project_gira_dali_edit",
                {"action": "assign_single_device", "node_id": 30},
            )

    assert len(recorded) == 8
    # The short address of a single device is copied to its parameter page by calculation,
    # which "raw" leaves out.
    assert "raw" not in {
        mode for patch, mode in recorded if any(ref == "R_SA_1" for ref, _ in patch)
    }


async def test_mcp_connection_gira_dali_scan_with_live_state_and_diff(
    tmp_path: Path,
) -> None:
    ctx = _build_ctx(tmp_path)
    _attach_fake_gira_device(ctx)
    programmer = _FakeGiraProgrammer()
    _bind_programmer(ctx, programmer, expected_writes=False)
    mcp = build_server(ctx)

    async with Client(mcp) as client:
        res = await client.call_tool(
            "connection_gira_dali_scan",
            {
                "node_id": 30,
                "line": 0,
                "include_live_state": True,
                "compare_with_project": True,
            },
        )
    data = json.loads(res.content[0].text)  # type: ignore[union-attr]
    assert data["object_index"] == 11
    assert data["commissioning"]["is_idle"] is True
    assert data["ecgs"][0]["name"] == "Bad E"
    assert data["ecgs"][0]["device_type_label"] == "DT8 Colour (Tc)"
    assert data["group_names"] == {"1": "Diele"}
    assert data["diff"]["in_sync"] is True
    live = data["live_states"][0]
    assert live["lamp_on"] is True
    assert live["brightness"] == 180
    assert live["limit_error"] is False
    assert live["fade_running"] is False
    assert live["reset_state"] is False
    assert live["power_cycle_seen"] is False


async def test_mcp_connection_gira_dali_sync(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    _dev, _values, recorded = _attach_fake_gira_device(ctx)
    programmer = _FakeGiraProgrammer()
    programmer._tables[(11, PID_PROJECT_DEVICE_ID)] = (
        bytes([26, 11, 30, 12, 0, 0]),
        6,
    )
    _bind_programmer(ctx, programmer, expected_writes=False)
    mcp = build_server(ctx)

    async with Client(mcp) as client:
        res = await client.call_tool(
            "connection_gira_dali_sync",
            {"device_address": "1.1.30", "line": 0},
        )
    data = json.loads(res.content[0].text)  # type: ignore[union-attr]
    assert data["updated_parameters"] == 1
    assert len(recorded) == 1
    assert recorded[0][1] == "raw"
    assert recorded[0][0][0][0] == "R_0_1"


async def test_mcp_connection_gira_dali_identify_and_scene(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    _attach_fake_gira_device(ctx)
    programmer = _FakeGiraProgrammer()
    _bind_programmer(ctx, programmer, expected_writes=True)
    mcp = build_server(ctx)

    async with Client(mcp) as client:
        r1 = await client.call_tool(
            "connection_gira_dali_identify",
            {"device_address": "1.1.30", "action": "blink", "short_address": 0},
        )
        assert json.loads(r1.content[0].text)["active"] is True  # type: ignore[union-attr]

        r2 = await client.call_tool(
            "connection_gira_dali_identify",
            {"node_id": 30, "action": "on", "all_ecgs": True},
        )
        assert json.loads(r2.content[0].text)["all_ecgs"] is True  # type: ignore[union-attr]

        r3 = await client.call_tool(
            "connection_gira_dali_identify",
            {
                "node_id": 30,
                "action": "blink",
                "sensors": True,
                "short_addresses": [1, 2],
            },
        )
        d3 = json.loads(r3.content[0].text)  # type: ignore[union-attr]
        assert d3["sensors"] is True
        assert d3["short_addresses"] == [1, 2]

        r4 = await client.call_tool(
            "connection_gira_dali_scene",
            {"node_id": 30, "scene": 3, "action": "learn"},
        )
        assert json.loads(r4.content[0].text)["action"] == "learn"  # type: ignore[union-attr]

        with pytest.raises(ToolError):
            await client.call_tool(
                "connection_gira_dali_identify",
                {"node_id": 30, "action": "blink", "all_ecgs": True},
            )
        with pytest.raises(ToolError):
            await client.call_tool(
                "connection_gira_dali_scene",
                {"node_id": 30, "scene": 65},
            )


async def test_mcp_connection_gira_dali_brightness_ct_rgbw(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    _attach_fake_gira_device(ctx)
    programmer = _FakeGiraProgrammer()
    seen_writes = _bind_programmer(ctx, programmer)
    mcp = build_server(ctx)

    async with Client(mcp) as client:
        # Brightness EVG write + channel read
        rb1 = await client.call_tool(
            "connection_gira_dali_brightness",
            {"device_address": "1.1.30", "short_address": 0, "brightness": 180},
        )
        db1 = json.loads(rb1.content[0].text)  # type: ignore[union-attr]
        assert db1["written"] is True
        assert db1["live_state"]["brightness"] == 180

        rb2 = await client.call_tool(
            "connection_gira_dali_brightness",
            {"node_id": 30, "channel_type": "group", "channel_no": 1},
        )
        db2 = json.loads(rb2.content[0].text)  # type: ignore[union-attr]
        assert db2["written"] is False
        assert db2["brightness"] == 150

        # Color temperature EVG read & channel write
        rct1 = await client.call_tool(
            "connection_gira_dali_color_temperature",
            {"node_id": 30, "short_address": 0},
        )
        assert json.loads(rct1.content[0].text)["kelvin"] == 4500  # type: ignore[union-attr]

        rct2 = await client.call_tool(
            "connection_gira_dali_color_temperature",
            {"node_id": 30, "channel_type": "single", "channel_no": 1, "kelvin": 3000},
        )
        dct2 = json.loads(rct2.content[0].text)  # type: ignore[union-attr]
        assert dct2["written"] is True
        assert dct2["kelvin"] == 3000

        # RGBW EVG write & channel read
        rc1 = await client.call_tool(
            "connection_gira_dali_rgbw",
            {
                "node_id": 30,
                "short_address": 0,
                "channels": [11, 22, 33, 44],
                "colour_type": "rgbw",
            },
        )
        dc1 = json.loads(rc1.content[0].text)  # type: ignore[union-attr]
        assert dc1["written"] is True
        assert dc1["channels"] == [11, 22, 33, 44]

        rc2 = await client.call_tool(
            "connection_gira_dali_rgbw",
            {
                "node_id": 30,
                "channel_type": "group",
                "channel_no": 2,
                "colour_type": "rgb",
            },
        )
        dc2 = json.loads(rc2.content[0].text)  # type: ignore[union-attr]
        assert dc2["written"] is False
        assert dc2["colour_type"] == "rgb"
        assert dc2["channels"] == [50, 60, 70, 80]

        with pytest.raises(ToolError):
            await client.call_tool(
                "connection_gira_dali_brightness",
                {
                    "node_id": 30,
                    "short_address": 0,
                    "channel_type": "group",
                    "channel_no": 1,
                },
            )
    assert seen_writes == [True, False, False, True, True, False]


async def test_mcp_connection_gira_dali_commissioning_tools(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    _dev, _values, recorded = _attach_fake_gira_device(ctx)
    programmer = _FakeGiraProgrammer()
    seen_writes = _bind_programmer(ctx, programmer)
    mcp = build_server(ctx)

    async with Client(mcp) as client:
        # Search ECGs + sync_to_project
        rs1 = await client.call_tool(
            "connection_gira_dali_search",
            {"device_address": "1.1.30", "partial": True, "sync_to_project": True},
        )
        ds1 = json.loads(rs1.content[0].text)  # type: ignore[union-attr]
        assert ds1["search"] == {
            "sensors": False,
            "partial": True,
            "total_found": 2,
            "new_found": 1,
            "state": int(GiraFunctionState.COMPLETE),
        }
        assert "updated_parameters" in ds1

        # Search DALI-2 control devices
        rs2 = await client.call_tool(
            "connection_gira_dali_search",
            {"node_id": 30, "sensors": True, "partial": False},
        )
        ds2 = json.loads(rs2.content[0].text)  # type: ignore[union-attr]
        assert ds2["search"]["sensors"] is True
        assert ds2["search"]["total_found"] == 1

        # Program all (short addresses + groups + ProjectID + sync)
        rp = await client.call_tool(
            "connection_gira_dali_program",
            {
                "node_id": 30,
                "mode": "all",
                "update_project_id": True,
                "sync_to_project": True,
            },
        )
        dp = json.loads(rp.content[0].text)  # type: ignore[union-attr]
        assert dp["mode"] == "all"
        assert dp["diff"]["in_sync"] is True
        assert len(recorded) >= 1

        # The gateway leaves the types at the old short address.
        await client.call_tool(
            "project_gira_dali_edit",
            {
                "node_id": 30,
                "action": "move_or_swap_ecg",
                "short_address": 0,
                "target_short_address": 7,
            },
        )
        rp = await client.call_tool(
            "connection_gira_dali_program", {"node_id": 30, "mode": "all"}
        )
        dp = json.loads(rp.content[0].text)  # type: ignore[union-attr]
        assert dp["download_for_types"] == [7]
        saved = read_project_line(_dev, 0)
        assert saved is not None and saved.ecgs[0].device_types == (8,)
        assert dp["diff"]["in_sync"] is False
        # Also when the line is taken over again, or nothing is saved after programming.
        for tool, arguments in (
            ("connection_gira_dali_sync", {}),
            ("connection_gira_dali_search", {"sync_to_project": True}),
            (
                "connection_gira_dali_program",
                {"mode": "short_addresses", "sync_to_project": False},
            ),
        ):
            again = await client.call_tool(tool, {"node_id": 30, **arguments})
            data = json.loads(again.content[0].text)  # type: ignore[union-attr]
            assert data["download_for_types"] == [7], tool
            saved = read_project_line(_dev, 0)
            assert saved is not None and saved.ecgs[0].device_types == (8,), tool
        assert seen_writes[-3:] == [False, True, True]
        assert all(seen_writes[:-3])

        # Reset targets
        for target in ("groups", "evgs", "control_devices"):
            rr = await client.call_tool(
                "connection_gira_dali_reset",
                {"node_id": 30, "target": target},
            )
            assert json.loads(rr.content[0].text)["target"] == target  # type: ignore[union-attr]


async def test_mcp_project_batch_edit_gira_dali(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    try:
        dev, values, recorded = _attach_fake_gira_device(ctx)
        snapshots: list[dict[str, str]] = []
        orig_edit_params = project.edit_params

        def tracked_edit_params(
            target: Any,
            patch: list[tuple[str, str]],
            *,
            mode: str = "edit",
            label: str | None = None,
        ) -> dict[str, Any]:
            snapshots.append(dict(values))
            return orig_edit_params(target, patch, mode=mode, label=label)

        def tracked_undo() -> bool:
            if not snapshots:
                return False
            prev = snapshots.pop()
            values.clear()
            values.update(prev)
            return True

        monkeypatch.setattr(project, "edit_params", tracked_edit_params)
        monkeypatch.setattr(project, "undo", tracked_undo)
        # The rollback reads the stored history position, not the GUI property.
        monkeypatch.setattr(project._svc, "cursor", lambda _pid: len(snapshots))

        mcp = build_server(ctx)
        async with Client(mcp) as client:
            dry = await client.call_tool(
                "project_batch",
                {
                    "operations": [
                        {
                            "op": "edit_gira_dali",
                            "params": {
                                "device_address": dev.individual_address,
                                "action": "set_ecg_groups",
                                "short_address": 0,
                                "groups": [2, 4],
                            },
                        },
                        {
                            "op": "edit_gira_dali",
                            "params": {"node_id": 30},
                        },
                    ],
                    "dry_run": True,
                },
            )
            dry_data = json.loads(dry.content[0].text)  # type: ignore[union-attr]
            assert dry_data["valid"] is False
            # The copy the first one is tried on does not have the stand-in device.
            assert dry_data["results"][1]["valid"] is False
            assert "action" in dry_data["results"][1]["issue"]

            # Atomic rollback on second op validation/execution error
            failed = await client.call_tool(
                "project_batch",
                {
                    "operations": [
                        {
                            "op": "edit_gira_dali",
                            "params": {
                                "node_id": 30,
                                "action": "set_ecg_groups",
                                "short_address": 0,
                                "groups": [3, 5],
                                "allow_multiple_groups": True,
                            },
                        },
                        {
                            "op": "edit_gira_dali",
                            "params": {
                                "node_id": 30,
                                "action": "move_or_swap_ecg",
                                "line": True,
                                "short_address": 0,
                                "target_short_address": 4,
                            },
                        },
                    ],
                },
            )
            failed_data = json.loads(failed.content[0].text)  # type: ignore[union-attr]
            assert failed_data["failed"] == 1
            assert failed_data["rolled_back"] is True
            assert "line must be an integer" in failed_data["results"][1]["error"]

            after_rollback = await client.call_tool(
                "project_gira_dali_read",
                {"node_id": 30, "line": 0},
            )
            rb_data = json.loads(after_rollback.content[0].text)  # type: ignore[union-attr]
            assert rb_data["groups"] == {"1": [0]}

            # Successful multi-op batch: clear groups -> assign_single_device -> move -> set_ecg_groups
            done = await client.call_tool(
                "project_batch",
                {
                    "operations": [
                        {
                            "op": "edit_gira_dali",
                            "params": {
                                "device_address": "1.1.30",
                                "action": "set_ecg_groups",
                                "short_address": 0,
                                "groups": [],
                            },
                        },
                        {
                            "op": "edit_gira_dali",
                            "params": {
                                "node_id": 30,
                                "action": "assign_single_device",
                                "device_no": 1,
                                "short_address": 0,
                            },
                        },
                        {
                            "op": "edit_gira_dali",
                            "params": {
                                "node_id": 30,
                                "action": "move_or_swap_ecg",
                                "short_address": 0,
                                "target_short_address": 7,
                                "update_project_id": True,
                            },
                        },
                    ],
                },
            )
            done_data = json.loads(done.content[0].text)  # type: ignore[union-attr]
            assert done_data["ok"] == 3
            assert done_data["failed"] == 0
            assert done_data["rolled_back"] is False
            final_line = done_data["results"][2]["result"]
            assert [ecg["short_address"] for ecg in final_line["ecgs"]] == [7]
            assert final_line["single_devices"][0]["short_address"] == 7
            assert [mode for _p, mode in recorded[-3:]] == ["raw", "transfer", "edit"]
    finally:
        project.close()


@pytest.mark.parametrize(
    ("tool", "arguments", "refused"),
    [
        ("connection_gira_dali_sync", {}, True),
        ("connection_gira_dali_program", {"mode": "all"}, True),
        ("connection_gira_dali_search", {"sync_to_project": True}, True),
        ("connection_gira_dali_program", {"sync_to_project": False}, False),
        ("connection_gira_dali_search", {}, False),
    ],
)
async def test_nothing_is_saved_in_a_project_opened_meanwhile(
    tmp_path: Path, tool: str, arguments: dict[str, Any], refused: bool
) -> None:
    """Its device of the same number is another one."""
    ctx = _build_ctx(tmp_path)
    _dev, _values, recorded = _attach_fake_gira_device(ctx)
    programmer = _FakeGiraProgrammer()
    programmer._tables[(11, PID_PROJECT_DEVICE_ID)] = (bytes([26, 11, 30, 12, 0, 0]), 6)
    _bind_programmer(ctx, programmer)
    run = ctx.api.connection.run_gira_dali

    def switching(*args: Any, **kwargs: Any) -> Any:
        future = run(*args, **kwargs)
        ctx.api.project._download_generation += 1
        return future

    ctx.api.connection.run_gira_dali = switching  # type: ignore[method-assign]
    async with Client(build_server(ctx)) as client:
        call = client.call_tool(tool, {"node_id": 30, **arguments})
        if refused:
            with pytest.raises(ToolError, match="nothing was saved in the project"):
                await call
        else:
            data = json.loads((await call).content[0].text)  # type: ignore[union-attr]
            # Without the names of the other project's device.
            assert data["ecgs"] and not data["group_names"]
            assert "diff" not in data and "updated_parameters" not in data
    assert recorded == []


async def test_programming_a_gira_gateway_takes_the_revision_read(
    tmp_path: Path,
) -> None:
    ctx = _build_ctx(tmp_path)
    _attach_fake_gira_device(ctx)
    writes = _bind_programmer(ctx, _FakeGiraProgrammer())
    async with Client(build_server(ctx)) as client:
        with pytest.raises(ToolError, match="changed since you read it"):
            await client.call_tool(
                "connection_gira_dali_program",
                {"node_id": 30, "expected_project_revision": "stale"},
            )
    assert writes == []
