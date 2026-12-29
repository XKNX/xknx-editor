from __future__ import annotations

import asyncio
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any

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
        resend: bool = True,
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
        "R_SA_1": "_Allg_S1_E1_Kurzadresse",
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
        "R_SA_1": "90101",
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
        "R_SA_1": "10",  # SA 9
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
