"""MCP tool tests for Gira / Insta DALI project & live bus tools."""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.mcp.tests.test_server import _build_ctx
from xknxeditor.dali.gira import (
    MAX_CONTROL_DEVICES_PER_LINE,
    MAX_ECG_PER_LINE,
    UNUSED_TYPE_BYTE,
    encode_ibn_b64,
)
from xknxeditor.dali.gira_codecs import (
    encode_device_types_table,
    encode_group_assignments,
    encode_long_addresses,
)
from xknxeditor.dali.gira_model import (
    MAX_INSTANCES_PER_CONTROL_DEVICE,
    PID_COMMISSIONING,
    PID_CONTROL_DEVICE_ADDRESSES,
    PID_CONTROL_DEVICE_INSTANCE_SUBINFO,
    PID_CONTROL_DEVICE_INSTANCE_TYPES,
    PID_DEVICETYPES,
    PID_DEVICETYPES_SUBINFO,
    PID_EVG_ADDRESSES,
    PID_EVG_GROUP_ASSIGNMENTS,
    PID_PROJECT_DEVICE_ID,
    PID_TEST,
    UNASSIGNED_LONG_ADDRESS,
    GiraCommissioningCommand,
    GiraFunctionState,
)


class _FakeGiraProgrammer:
    def __init__(self) -> None:
        odx = 11
        self._tables: dict[tuple[int, int], tuple[bytes, int]] = {
            (odx, PID_COMMISSIONING): (bytes([0, 0, 0, 0]), 4),
            (odx, PID_PROJECT_DEVICE_ID): (bytes([26, 10, 18, 12, 29, 49]), 6),
            (odx, PID_EVG_ADDRESSES): (
                encode_long_addresses([0x0BB930] + [UNASSIGNED_LONG_ADDRESS] * 63),
                3,
            ),
            (odx, PID_EVG_GROUP_ASSIGNMENTS): (
                encode_group_assignments({1: (0,)}),
                8,
            ),
            (odx, PID_DEVICETYPES): (
                encode_device_types_table([[8]] + [[]] * 63),
                10,
            ),
            (odx, PID_DEVICETYPES_SUBINFO): (
                encode_device_types_table([[2]] + [[]] * 63),
                10,
            ),
            (odx, PID_CONTROL_DEVICE_ADDRESSES): (
                encode_long_addresses(
                    [UNASSIGNED_LONG_ADDRESS, UNASSIGNED_LONG_ADDRESS, 0xABCDEF]
                    + [UNASSIGNED_LONG_ADDRESS] * (MAX_CONTROL_DEVICES_PER_LINE - 3)
                ),
                3,
            ),
            (odx, PID_CONTROL_DEVICE_INSTANCE_TYPES): (
                bytes(
                    [UNUSED_TYPE_BYTE] * (2 * MAX_INSTANCES_PER_CONTROL_DEVICE)
                    + [3]
                    + [UNUSED_TYPE_BYTE] * (MAX_INSTANCES_PER_CONTROL_DEVICE - 1)
                    + [UNUSED_TYPE_BYTE]
                    * (
                        (MAX_CONTROL_DEVICES_PER_LINE - 3)
                        * MAX_INSTANCES_PER_CONTROL_DEVICE
                    )
                ),
                1,
            ),
            (odx, PID_CONTROL_DEVICE_INSTANCE_SUBINFO): (
                bytes(
                    MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE * 2
                ),
                2,
            ),
        }
        self.writes: list[tuple[int, int, int, bytes]] = []
        self.test_commands: list[bytes] = []
        self._last_func_payload = b""
        self._last_bitmap = bytes(8)
        self._comm_state = bytes([0, 0, 0, 0])

    def property_chunk_size(self, element_size: int) -> int:
        return 15

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        if (object_index, property_id) == (11, PID_COMMISSIONING):
            return self._comm_state
        payload, size = self._tables[(object_index, property_id)]
        begin = (start_index - 1) * size
        end = begin + count * size
        return payload[begin : min(end, len(payload))]

    async def write_property(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        count: int = 1,
        start_index: int = 1,
        verify: bool = True,
    ) -> bytes:
        self.writes.append((object_index, property_id, start_index, data))
        if property_id == PID_COMMISSIONING:
            cmd, arg1, arg2, state = data[0], data[1], data[2], data[3]
            if cmd == GiraCommissioningCommand.LOCK:
                # Lock acquire (state=1) -> ACTIVE(1), lock release (state=0) -> FREE(0)
                self._comm_state = bytes([cmd, 0, 0, 1 if state == 1 else 0])
            elif cmd == GiraCommissioningCommand.SEARCH_DALI_EVGS:
                # SEARCH_DALI_EVGS
                self._comm_state = bytes([cmd, 2, 1, GiraFunctionState.COMPLETE])
            elif cmd == GiraCommissioningCommand.SEARCH_DALI_CONTROL_DEVICES:
                # SEARCH_DALI_CONTROL_DEVICES
                self._comm_state = bytes([cmd, 1, 1, GiraFunctionState.COMPLETE])
            else:
                self._comm_state = bytes([cmd, arg1, arg2, GiraFunctionState.COMPLETE])
            return data
        payload, size = self._tables[(object_index, property_id)]
        buf = bytearray(payload)
        begin = (start_index - 1) * size
        buf[begin : begin + len(data)] = data
        self._tables[(object_index, property_id)] = (bytes(buf), size)
        return data

    async def function_property_raw(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        command: bool,
    ) -> bytes:
        assert property_id == PID_TEST
        if command:
            self.test_commands.append(data)
            self._last_func_payload = data
            if data[0] in (2, 80) and len(data) >= 9:
                self._last_bitmap = data[1:9]
            return bytes([data[0]])

        fn = self._last_func_payload[0]
        if fn in (2, 80):
            active = (
                self._last_func_payload[9] if len(self._last_func_payload) > 9 else 0
            )
            return bytes([fn]) + self._last_bitmap + bytes([active])
        if fn == 14:
            return bytes([14, 1, 0x04, GiraFunctionState.COMPLETE])
        if fn == 13:
            return bytes([13, 1, 180, GiraFunctionState.COMPLETE])
        if fn == 16:
            return bytes([16, 1, 4500 >> 8, 4500 & 0xFF, GiraFunctionState.COMPLETE])
        if fn == 18:
            ct = self._last_func_payload[2] if len(self._last_func_payload) > 2 else 1
            return bytes([18, 1, ct, 11, 22, 33, 44, GiraFunctionState.COMPLETE])
        if fn == 23:
            ct, ch = self._last_func_payload[1], self._last_func_payload[2]
            return bytes([23, ct, ch, 150, GiraFunctionState.COMPLETE])
        if fn == 26:
            ct, ch = self._last_func_payload[1], self._last_func_payload[2]
            return bytes(
                [26, ct, ch, 3000 >> 8, 3000 & 0xFF, GiraFunctionState.COMPLETE]
            )
        if fn == 28:
            ct, ch, col_t = (
                self._last_func_payload[1],
                self._last_func_payload[2],
                self._last_func_payload[3],
            )
            return bytes(
                [28, ct, ch, col_t, 50, 60, 70, 80, GiraFunctionState.COMPLETE]
            )
        return b""


def _attach_fake_gira_device(
    ctx: Any,
) -> tuple[Any, dict[str, str], list[tuple[list[tuple[str, str]], str]]]:
    param_names = {
        "R_0_1": "_IBN_S1_Projekt ID",
        "R_0_2": "_IBN_S1_Langadressen",
        "R_0_3": "_IBN_S1_Gruppenzuordnungen",
        "R_0_4": "_IBN_S1_Ger\u00e4tetypen",
        "R_0_5": "_IBN_S1_Ger\u00e4tetypen Sub",
        "R_0_6": "_IBN_S1_Sensoren Langadressen",
        "R_0_7": "_IBN_S1_Sensoren Instanztypen",
        "R_0_8": "_IBN_S1_Sensoren Subinfo",
        "R_NAME_0": "_Allg_IBN Bezeichnung EVG",
        "R_NAME_7": "_Allg_IBN Bezeichnung EVG",
        "R_SENS_2": "_IBN_Sensoren Bezeichnung",
        "R_MODE": "_Allg_S1_Adressierungsart",
        "R_COMPAT": "_IBN_S1_Kompatibilitaetsmodus",
        "R_ADAPT": "_IBN_S1_Helligkeit",
        "R_MULTI": "_IBN_S1_Mehrfachzuordnung",
        "R_SC_EN": "_Allg_S1_Szenen_A_Freigabe",
        "R_SC_CNT": "_Allg_S1_Szenen_A_Anzahl Szenen",
        "R_SC1_NAME": "_Allg_S1_Szenen_A_Bezeichnung",
        "R_SC1_NUM": "_Allg_S1_Szenen_Sz1_Szenennummer",
        "MD-1_P-9_R-11": "_K_A_Bezeichnung",
        "MD-1_P-277_R-429": "_K_A_Gruppentyp",
        "MD-1_P-274_R-426": "_K_A_Ger\u00e4tetyp_mit DT8",
        "MD-1_P-13_R-15": "_K_A_Kurzadresse",
    }
    param_tags = {
        "R_NAME_0": "90114",
        "R_NAME_7": "90814",
        "R_SENS_2": "410305",
        "R_MODE": "90074",
        "R_COMPAT": "90021",
        "R_ADAPT": "90023",
        "R_MULTI": "90025",
        "R_SC_EN": "500000",
        "R_SC_CNT": "500080",
        "R_SC1_NAME": "500101",
        "R_SC1_NUM": "500102",
        "MD-1_P-277_R-429": "90002",
    }
    values = {
        "R_0_1": encode_ibn_b64(bytes([26, 10, 18, 12, 29, 49])),
        "R_0_2": encode_ibn_b64(
            encode_long_addresses([0x0BB930] + [UNASSIGNED_LONG_ADDRESS] * 63)
        ),
        "R_0_3": encode_ibn_b64(encode_group_assignments({1: (0,)})),
        "R_0_4": encode_ibn_b64(encode_device_types_table([[8]] + [[]] * 63)),
        "R_0_5": encode_ibn_b64(encode_device_types_table([[2]] + [[]] * 63)),
        "R_0_6": encode_ibn_b64(
            encode_long_addresses(
                [UNASSIGNED_LONG_ADDRESS, UNASSIGNED_LONG_ADDRESS, 0xABCDEF]
                + [UNASSIGNED_LONG_ADDRESS] * (MAX_ECG_PER_LINE - 3)
            )
        ),
        "R_0_7": encode_ibn_b64(
            bytes(
                [UNUSED_TYPE_BYTE] * (2 * MAX_INSTANCES_PER_CONTROL_DEVICE)
                + [3]
                + [UNUSED_TYPE_BYTE] * (MAX_INSTANCES_PER_CONTROL_DEVICE - 1)
                + [UNUSED_TYPE_BYTE]
                * (
                    (MAX_CONTROL_DEVICES_PER_LINE - 3)
                    * MAX_INSTANCES_PER_CONTROL_DEVICE
                )
            )
        ),
        "R_0_8": encode_ibn_b64(
            bytes(MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE * 2)
        ),
        "R_NAME_0": "Bad E",
        "R_NAME_7": "Electronic ballast",
        "R_SENS_2": "Hallway PIR",
        "R_MODE": "3",  # GROUPS_16_AND_DEVICES
        "R_COMPAT": "1",
        "R_ADAPT": "1",
        "R_MULTI": "0",
        "R_SC_EN": "1",
        "R_SC_CNT": "1",
        "R_SC1_NAME": "Evening",
        "R_SC1_NUM": "4",
        "MD-1_M-4_MI-1_P-9_R-11": "Diele",
        "MD-1_M-4_MI-1_P-277_R-429": "1",  # TW
        "MD-1_M-4_MI-10_P-9_R-11": "Mirror Spot",
        "MD-1_M-4_MI-10_P-274_R-426": "6",  # DT8 Tc
        "MD-1_M-4_MI-10_P-13_R-15": "0",  # Unassigned
    }
    ref_owner = {k: ("MD-1" if k.startswith("MD-1_") else None) for k in param_names}
    indexer = SimpleNamespace(
        parameter_refs={
            k: SimpleNamespace(ref_id=f"P_{k}", tag=param_tags.get(k))
            for k in param_names
        },
        parameters={f"P_{k}": SimpleNamespace(name=v) for k, v in param_names.items()},
        ref_owner=ref_owner,
        default_value=lambda _local: None,
    )
    dynamic_ui = SimpleNamespace(
        indexer=indexer,
        parameter_ref_ids=lambda: list(param_names.keys()),
        local_ref_id=lambda full: full,
        get_parameter_ref=lambda full: values.get(full),
        get_module_instances=lambda: [
            ("MD-1_M-4_MI-1", "MD-1"),
            ("MD-1_M-4_MI-10", "MD-1"),
        ],
        get_module_instance_arguments=lambda: {
            "MD-1_M-4_MI-1": [("MD-1_A-3", "1"), ("MD-1_A-7", "0")],
            "MD-1_M-4_MI-10": [("MD-1_A-3", "1"), ("MD-1_A-7", "1")],
        },
    )
    device = SimpleNamespace(
        node_id=30,
        individual_address="1.1.30",
        name="DALI Gateway",
        app=SimpleNamespace(
            id="M-0008_A-C030-22-8D1A-O000A",
            program=SimpleNamespace(
                module_defs=SimpleNamespace(
                    module_def=[
                        SimpleNamespace(id="MD-1", name="ModuleDef_S1_GruppeGer\u00e4t")
                    ]
                )
            ),
        ),
        dynamic_ui=dynamic_ui,
    )
    ctx.api.project._devices_cache = [device]
    ctx.api.project._devices_cache_version = ctx.api.project._version
    ctx.api.project.find_device_by_node_id = lambda nid: device if nid == 30 else None
    ctx.api.project.find_device_by_address = lambda addr: (
        device if addr == "1.1.30" else None
    )

    recorded: list[tuple[list[tuple[str, str]], str]] = []

    def edit_params(
        _dev: Any,
        patch: list[tuple[str, str]],
        *,
        mode: str = "edit",
        label: str | None = None,
    ) -> dict[str, Any]:
        assert label is not None
        recorded.append((patch, mode))
        for k, v in patch:
            values[k] = v
        return {}

    ctx.api.project.edit_params = edit_params  # type: ignore[method-assign]
    return device, values, recorded


def _bind_programmer(
    ctx: Any, programmer: _FakeGiraProgrammer, *, expected_writes: bool | None = None
) -> list[bool]:
    ctx.api.connection.can_reach_bus = lambda: True  # type: ignore[method-assign]
    seen_writes: list[bool] = []

    def run_gira_dali(_dev: Any, op: Any, *, writes: bool = False) -> Future[Any]:
        seen_writes.append(writes)
        if expected_writes is not None:
            assert writes is expected_writes
        future: Future[Any] = Future()
        future.set_result(asyncio.run(op(programmer)))
        return future

    ctx.api.connection.run_gira_dali = run_gira_dali  # type: ignore[method-assign]
    return seen_writes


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
            "short_address": None,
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

        # Clear groups, then assign & unassign single-device channel 1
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

        res_sd_clear = await client.call_tool(
            "project_gira_dali_edit",
            {
                "action": "assign_single_device",
                "node_id": 30,
                "device_no": 1,
            },
        )
        data_sd_clear = json.loads(res_sd_clear.content[0].text)  # type: ignore[union-attr]
        assert data_sd_clear["single_devices"][0]["short_address"] is None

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

    assert len(recorded) == 9
    assert all(mode == "raw" for _p, mode in recorded)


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
    _bind_programmer(ctx, programmer, expected_writes=True)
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
            assert dry_data["results"][0]["valid"] is True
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
            assert all(mode == "raw" for _p, mode in recorded)
    finally:
        project.close()
