"""What reaches the project when Gira DALI operations fail or finish late."""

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
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.project.tests.gira_dali_support import _gateway_app
from xknxeditor.app.tests.gira_bus import UNLOCK, LockProgrammer, gira_bus
from xknxeditor.dali.gira import encode_ibn_b64
from xknxeditor.dali.gira_codecs import encode_group_assignments
from xknxeditor.dali.gira_model import (
    PID_COMMISSIONING,
    PID_EVG_GROUP_ASSIGNMENTS,
    PID_PROJECT_DEVICE_ID,
)


@pytest.mark.parametrize("failure", ["disconnect", "truncated", "oversized"])
async def test_failed_readback_discards_even_the_new_project_id(
    tmp_path: Path, failure: str
) -> None:
    ctx = _build_ctx(tmp_path)
    _, values, edits = _attach_fake_gira_device(ctx)
    before = values.copy()

    class Interrupted(_FakeGiraProgrammer):
        async def read_property(
            self, object_index: int, property_id: int, **kwargs: Any
        ) -> bytes:
            if property_id == PID_PROJECT_DEVICE_ID:
                return bytes([26, 11, 30, 12, 0, 0])
            data = await super().read_property(object_index, property_id, **kwargs)
            if property_id != PID_EVG_GROUP_ASSIGNMENTS:
                return data
            if failure == "disconnect":
                raise ConnectionError("KNX connection lost")
            return data[:-1] if failure == "truncated" else data + bytes(8)

    gateway = Interrupted()
    _bind_programmer(ctx, gateway, expected_writes=True)
    message = (
        "KNX connection lost"
        if failure == "disconnect"
        else f"Incomplete Gira property 11/{PID_EVG_GROUP_ASSIGNMENTS}"
    )
    async with Client(build_server(ctx)) as client:
        with pytest.raises(ToolError, match=message):
            await _data(
                client, "connection_gira_dali_search", node_id=30, sync_to_project=True
            )
    assert gateway.writes[-1] == (11, PID_COMMISSIONING, 1, UNLOCK)
    assert edits == []
    assert values == before


async def test_cancel_search_releases_line_without_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    _, values, edits = _attach_fake_gira_device(ctx)
    before = values.copy()
    gateway = _FakeGiraProgrammer()
    programmer = LockProgrammer(gateway, "hangs", releases=True)
    async with Client(build_server(ctx)) as client:
        with gira_bus(monkeypatch, ctx.api.connection, programmer):
            with pytest.raises(ToolError, match="was canceled"):
                await _data(
                    client,
                    "connection_gira_dali_search",
                    node_id=30,
                    sync_to_project=True,
                    timeout=1,
                )
            assert programmer.reached.is_set()
            assert gateway.writes[-1] == (11, PID_COMMISSIONING, 1, UNLOCK)
            scan = await _data(client, "connection_gira_dali_scan", node_id=30)
            assert scan["ecg_count"] == 1
    assert edits == []
    assert values == before


async def test_sync_only_changes_scanned_tables_once(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    _, values, edits = _attach_fake_gira_device(ctx)
    before = values.copy()
    gateway = _FakeGiraProgrammer()
    stamp = bytes([26, 11, 30, 12, 0, 0])
    groups = encode_group_assignments({2: (0,)})
    gateway._tables[11, PID_PROJECT_DEVICE_ID] = (stamp, 6)
    gateway._tables[11, PID_EVG_GROUP_ASSIGNMENTS] = (groups, 8)
    _bind_programmer(ctx, gateway, expected_writes=False)
    async with Client(build_server(ctx)) as client:
        for count in (2, 0):
            result = await _data(
                client, "connection_gira_dali_sync", node_id=30, include_sensors=False
            )
            assert result["updated_parameters"] == count
        saved = await _data(client, "project_gira_dali_read", node_id=30)
    assert saved["groups"] == {"2": [0]}
    assert saved["control_devices"][0]["name"] == "Hallway PIR"
    expected = {"R_0_1": encode_ibn_b64(stamp), "R_0_3": encode_ibn_b64(groups)}
    [(patch, mode)] = edits
    assert mode == "raw"
    assert dict(patch) == expected
    assert values == before | expected
    assert gateway.writes == []


@pytest.mark.parametrize(
    ("tool", "args", "saves"),
    [
        ("scan", {}, False),
        ("search", {}, False),
        ("reset", {"target": "groups"}, False),
        ("sync", {}, True),
        ("program", {}, True),
        ("search", {"sync_to_project": True}, True),
    ],
)
async def test_device_removed_during_readback(
    tmp_path: Path, tool: str, args: dict[str, Any], saves: bool
) -> None:
    ctx = _build_ctx(tmp_path)
    _, _, edits = _attach_fake_gira_device(ctx)

    class RemovingGateway(_FakeGiraProgrammer):
        async def read_property(
            self, object_index: int, property_id: int, **kwargs: Any
        ) -> bytes:
            if property_id == PID_PROJECT_DEVICE_ID:
                ctx.api.project.find_device_by_node_id = lambda _: None
            return await super().read_property(object_index, property_id, **kwargs)

    _bind_programmer(ctx, RemovingGateway())
    name = "connection_gira_dali_" + tool
    async with Client(build_server(ctx)) as client:
        if saves:
            with pytest.raises(ToolError, match="Device 30 disappeared"):
                await _data(client, name, node_id=30, **args)
        else:
            result = await _data(client, name, node_id=30, **args)
            assert result["ecgs"][0]["long_address_hex"] == "0BB930"
            assert result["ecgs"][0]["name"] == ""
            assert result["group_names"] == {}
            assert "diff" not in result
            assert "updated_parameters" not in result
    assert edits == []


async def test_sync_reports_connection_lost_before_start(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    _, _, edits = _attach_fake_gira_device(ctx)
    connection = ctx.api.connection
    async with Client(build_server(ctx)) as client:
        with pytest.raises(ToolError, match="No KNX connection"):
            await _data(client, "connection_gira_dali_sync", node_id=30)
        connection.can_reach_bus = lambda: True
        connection.run_gira_dali = lambda *args, **kwargs: None
        with pytest.raises(ToolError, match=r"could not start.*no KNX connection"):
            await _data(client, "connection_gira_dali_sync", node_id=30)
    assert edits == []


async def test_invalid_commands_never_reach_gateway(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    device, _, edits = _attach_fake_gira_device(ctx)
    started = _bind_programmer(ctx, _FakeGiraProgrammer())
    async with Client(build_server(ctx)) as client:

        async def refused(tool: str, reason: str, **args: Any) -> None:
            with pytest.raises(ToolError, match=reason):
                await _data(client, "connection_gira_dali_" + tool, node_id=30, **args)

        required: dict[str, dict[str, Any]] = {
            "scene": {"scene": 1},
            "reset": {"target": "evgs"},
        }
        for tool in (
            "scan",
            "sync",
            "search",
            "program",
            "identify",
            "brightness",
            "color_temperature",
            "rgbw",
            "scene",
            "reset",
        ):
            await refused(
                tool, "timeout must be positive", timeout=0, **required.get(tool, {})
            )
        await refused("brightness", "not both", short_address=1, channel_no=1)
        await refused(
            "brightness", "both channel_type and channel_no", channel_type="single"
        )
        await refused(
            "brightness", "channel_no for group", channel_type="group", channel_no=33
        )
        await refused(
            "brightness", "brightness must be", short_address=0, brightness=255
        )
        await refused(
            "color_temperature", "kelvin must be", short_address=0, kelvin=999
        )
        await refused(
            "rgbw", "channel values", short_address=0, channels=[0, 0, 0, 256]
        )
        for colour_tool in ("color_temperature", "rgbw"):
            await refused(
                colour_tool, "brightness must be", short_address=0, brightness=255
            )
        await refused("program", "short_address must be", short_address=64)
        await refused("program", "only supported", short_address=0, mode="all")
        await refused("identify", "Specify short_address")
        await refused("identify", "not both", short_address=0, short_addresses=[1])
        await refused("identify", "cannot be combined", all_ecgs=True, sensors=True)
        await refused("identify", "cannot be combined", all_ecgs=True, short_address=0)
        await refused("identify", "short_address must be", short_addresses=[0, 64])
        await refused(
            "identify", "only supports", sensors=True, short_address=0, action="on"
        )
        device.app.id = "M-0008_A-C031-21-8D1A"
        await refused("search", "does not support DALI-2", sensors=True)
        await refused("scan", "line must be", line=1)
        device.app.id = "M-00C9_A-10CA-10-E73A-O000A"
        await refused("search", "does not support DALI-2", sensors=True)
        await refused("scan", "line must be", line=1)
        device.app = None
        await refused("scan", "not a supported Gira")
        device.individual_address = ""
        await refused("scan", "no individual address")
    assert started == []
    assert edits == []


async def test_elsner_v11_allows_dali2_sensor_search(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    device, _, _ = _attach_fake_gira_device(ctx)
    device.app.id = "M-00C9_A-10CB-11-3754-O000A"
    async with Client(build_server(ctx)) as client:
        # Passes line=1 and DALI-2 sensor checks and proceeds to the connection check.
        with pytest.raises(ToolError, match="No KNX connection"):
            await _data(
                client,
                "connection_gira_dali_search",
                node_id=30,
                line=1,
                sensors=True,
            )


@pytest.mark.parametrize(("action", "sa"), [("rename_ecg", 0), ("rename_sensor", 2)])
async def test_nothing_is_renamed_when_the_line_cannot_be_read(
    tmp_path: Path, action: str, sa: int
) -> None:
    ctx = _build_ctx(tmp_path)
    _, values, edits = _attach_fake_gira_device(ctx)
    missing = values.pop("R_0_2")
    call = {
        "node_id": 30,
        "action": action,
        "short_address": sa,
        "name": "Kitchen",
    }
    async with Client(build_server(ctx)) as client:
        with pytest.raises(ToolError, match="has no value"):
            await _data(client, "project_gira_dali_edit", **call)
        assert edits == []
        values["R_0_2"] = missing
        await _data(client, "project_gira_dali_edit", **call)
    assert len(edits) == 1


async def test_invalid_edits_leave_project_untouched(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    _, values, edits = _attach_fake_gira_device(ctx)
    async with Client(build_server(ctx)) as client:

        async def refused(action: str, message: str, **args: Any) -> None:
            with pytest.raises(ToolError, match=message):
                await _data(
                    client, "project_gira_dali_edit", node_id=30, action=action, **args
                )

        for action in (
            "set_ecg_groups",
            "set_group_members",
            "move_or_swap_ecg",
            "rename_ecg",
            "rename_sensor",
        ):
            await refused(action, action + " requires", short_address=0)
        await refused("rename_ecg", "no ECG name", short_address=3, name="Spot")
        await refused("rename_sensor", "no sensor name", short_address=3, name="PIR")
        await refused("rename_sensor", "Short address", short_address=-1, name="PIR")
        await refused("assign_single_device", "device number", device_no=0)
        await refused(
            "assign_single_device", "not configured", device_no=2, short_address=0
        )
        await refused(
            "assign_single_device", "Short address", device_no=1, short_address=64
        )
        await refused("set_group_members", "group number", group=33, members=[])
        await refused("set_group_members", "Short address", group=1, members=[1, 64])
        await refused("set_ecg_groups", "group number", groups=[1, 0], short_address=0)
        await refused("set_ecg_groups", "Short address", groups=[], short_address=64)

        values["R_MODE"] = "0"
        await refused("set_group_members", "Central addressing", group=1, members=[])
        await refused(
            "set_ecg_groups", "Central addressing", groups=[], short_address=0
        )
        await refused(
            "assign_single_device", "Central addressing", device_no=1, short_address=0
        )
    assert edits == []


async def test_tunable_white_ecg_rejects_incompatible_channels(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    _, values, edits = _attach_fake_gira_device(ctx)
    values["R_0_3"] = encode_ibn_b64(encode_group_assignments({}))
    async with Client(build_server(ctx)) as client:
        for code, reason in [
            (4, "does not match"),
            (7, "DT8 RGB colour"),
            (8, "DT8 RGBW colour"),
        ]:
            values["MD-1_M-4_MI-10_P-274_R-426"] = str(code)
            with pytest.raises(ToolError, match=reason):
                await _data(
                    client,
                    "project_gira_dali_edit",
                    action="assign_single_device",
                    device_no=1,
                    node_id=30,
                    short_address=0,
                )
        values["MD-1_M-4_MI-1_P-277_R-429"] = "2"
        with pytest.raises(ToolError, match="DT8 RGB colour"):
            await _data(
                client,
                "project_gira_dali_edit",
                action="set_group_members",
                group=1,
                members=[0],
                node_id=30,
            )
    assert edits == []


async def test_missing_commissioning_data_blocks_programming(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    device, values, edits = _attach_fake_gira_device(ctx)
    started = _bind_programmer(ctx, _FakeGiraProgrammer())
    async with Client(build_server(ctx)) as client:
        del values["R_0_2"]
        with pytest.raises(ToolError, match=r"R_0_2.*has no value"):
            await _data(client, "connection_gira_dali_program", node_id=30)
        device.dynamic_ui = None
        for tool, args in [
            ("project_gira_dali_read", {}),
            ("connection_gira_dali_program", {}),
            ("project_gira_dali_edit", {"action": "remove_ecg", "short_address": 0}),
        ]:
            with pytest.raises(ToolError, match="no readable Gira IBN"):
                await _data(client, tool, node_id=30, **args)
    assert started == []
    assert edits == []


async def test_unknown_settings_fall_back_without_rewriting_project(
    tmp_path: Path,
) -> None:
    ctx = _build_ctx(tmp_path)
    _, values, edits = _attach_fake_gira_device(ctx)
    values["R_MODE"] = "99"
    values["R_SC1_NUM"] = "invalid"
    values["MD-1_M-4_MI-1_P-277_R-429"] = "99"
    del values["MD-1_M-4_MI-10_P-274_R-426"]
    async with Client(build_server(ctx)) as client:
        config = await _data(client, "project_gira_dali_config", node_id=30)
    assert config["addressing_mode"] is None
    assert config["groups"][0]["scope"] == "DIM"
    assert config["single_devices"][0]["device_type"] == 254
    assert config["scenes"] == [{"slot": 1, "scene_no": 1, "name": "Evening"}]
    assert edits == []


async def test_removal_and_new_project_id_undo_together(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "gira.xknx")
    try:
        node = project.add_device("P", "HP", "Gateway", _gateway_app())
        async with Client(build_server(ctx)) as client:
            before = await _data(client, "project_gira_dali_read", node_id=node)
            assert before["ecgs"][0]["name"] == "Mirror"
            await _data(
                client,
                "project_gira_dali_edit",
                node_id=node,
                action="remove_ecg",
                short_address=0,
                update_project_id=True,
            )
            after = await _data(client, "project_gira_dali_read", node_id=node)
            assert after["ecgs"] == []
            assert after["project_id_hex"] != before["project_id_hex"]
            assert (await _data(client, "project_undo"))["undone"]
            assert await _data(client, "project_gira_dali_read", node_id=node) == before
    finally:
        project.close()
