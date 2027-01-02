"""Unit tests for Gira/Insta DALI bus scan, IBN.* codecs, diffing, PID 213 test/control, PID 209 commissioning, and offline mutations."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from datetime import datetime

import pytest

from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.gira_codecs import (
    build_project_line,
    compare_bus_with_project,
    decode_device_type_entry,
    decode_device_types_table,
    decode_group_assignments,
    decode_ibn_b64,
    decode_long_addresses,
    decode_project_id,
    decode_short_address_bitmap,
    encode_device_type_entry,
    encode_device_types_table,
    encode_group_assignments,
    encode_ibn_b64,
    encode_long_addresses,
    encode_project_id,
    encode_short_address_bitmap,
    generate_project_id,
    groups_with_ecg_of,
    misplaced_ecgs,
    move_or_swap_ecg,
    remove_ecg,
    with_ecg_groups,
    with_group_members,
    with_groups_after_programming,
    with_new_ecgs,
    with_project_id,
    with_project_types,
)
from xknxeditor.dali.gira_commissioning import (
    GiraMisplacedEcgsError,
    commissioning_lock,
    delete_group_assignments,
    program_group_assignments,
    program_short_addresses,
    read_commissioning_state,
    read_table,
    reset_control_devices,
    reset_evgs,
    scan_gira_dali,
    search_control_devices,
    search_evgs,
    update_group_assignments,
    update_short_addresses,
    write_evg_addresses,
    write_group_assignments,
    write_project_id,
    write_table,
)
from xknxeditor.dali.gira_model import (
    DEVICE_TYPES_ENTRY_BYTES,
    GROUP_BITMAP_BYTES,
    LONG_ADDRESS_BYTES,
    MAX_CONTROL_DEVICES_PER_LINE,
    MAX_ECG_PER_LINE,
    MAX_GROUPS_PER_LINE,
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
    UNUSED_TYPE_BYTE,
    GiraChannelType,
    GiraColourType,
    GiraCommissioningCommand,
    GiraDaliProjectLine,
    GiraDimmDirection,
    GiraEvgStatusFlag,
    GiraFunctionState,
    GiraLockState,
    GiraProjectId,
    GiraSearchFlag,
    GiraTestFunction,
    is_gira_dali,
    line_count,
    object_index_for_line,
    supports_dali2_sensors,
)
from xknxeditor.dali.gira_test import (
    activate_scene,
    blink_selected_evgs,
    dimm_channel,
    emergency_ident_selected_evgs,
    identify_control_devices,
    learn_scene,
    read_channel_brightness,
    read_channel_colour,
    read_channel_colour_temp,
    read_evg_colour,
    read_evg_colour_temp,
    read_evg_live_state,
    read_line_evg_live_states,
    set_channel_brightness,
    set_channel_colour,
    set_channel_colour_temp,
    set_evg_brightness,
    set_evg_colour,
    set_evg_colour_temp,
    switch_channel,
    switch_evg,
    switch_selected_evgs,
)


class _ChunkedFakeProgrammer:
    """Fake programmer that simulates Gira's 1-based property tables and 55-octet limit."""

    def __init__(self, *, max_chunk: int = 15) -> None:
        self._max_chunk = max_chunk
        self._tables: dict[tuple[int, int], tuple[bytes, int]] = {}
        self.reads: list[tuple[int, int, int, int]] = []
        self.func_calls: list[tuple[int, int, bytes, bool]] = []
        self._func_responses: list[bytes] = []

    def property_chunk_size(self, element_size: int) -> int:
        return self._max_chunk

    def set_table(
        self, object_index: int, property_id: int, payload: bytes, element_size: int
    ) -> None:
        self._tables[(object_index, property_id)] = (payload, element_size)

    def queue_func_response(self, *responses: bytes) -> None:
        self._func_responses.extend(responses)

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        self.reads.append((object_index, property_id, start_index, count))
        payload, size = self._tables[(object_index, property_id)]
        assert count * size <= 50, f"Exceeded 50-byte payload ceiling: {count * size}"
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
        raise AssertionError("Read-only scan must never call write_property")

    async def function_property_raw(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        command: bool,
    ) -> bytes:
        self.func_calls.append((object_index, property_id, data, command))
        if command:
            assert data[0] in (
                GiraTestFunction.READ_EVG_STATE,
                GiraTestFunction.READ_EVG_BRIGHTNESS,
            ), f"Non-read-only PID 213 function sent: {data!r}"
            return bytes([data[0]])
        return self._func_responses.pop(0)


class _WritableFakeProgrammer(_ChunkedFakeProgrammer):
    """Writable fake programmer supporting PID 213 test commands and PID 209 commissioning."""

    def __init__(self, *, max_chunk: int = 15) -> None:
        super().__init__(max_chunk=max_chunk)
        self.writes: list[tuple[int, int, int, int, bytes]] = []
        self.write_verifies: list[bool] = []
        self._comm_reads: list[bytes | BaseException] = []
        self._comm_write_responses: list[bytes | BaseException] = []
        self._func_cmd_responses: list[bytes] = []
        self.write_response_override: bytes | None = None

    def queue_comm_read(self, *responses: bytes | BaseException) -> None:
        self._comm_reads.extend(responses)

    def queue_comm_write_response(self, *responses: bytes | BaseException) -> None:
        self._comm_write_responses.extend(responses)

    def queue_func_cmd_response(self, *responses: bytes) -> None:
        self._func_cmd_responses.extend(responses)

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        if property_id == PID_COMMISSIONING and self._comm_reads:
            self.reads.append((object_index, property_id, start_index, count))
            item = self._comm_reads.pop(0)
            if isinstance(item, BaseException):
                raise item
            return item
        return await super().read_property(
            object_index, property_id, count=count, start_index=start_index
        )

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
        assert count <= 15, f"Exceeded 15-element count limit: {count}"
        assert len(data) <= 50, f"Exceeded 50-byte write ceiling: {len(data)}"
        self.writes.append((object_index, property_id, start_index, count, data))
        self.write_verifies.append(verify)

        if (object_index, property_id) in self._tables:
            existing, size = self._tables[(object_index, property_id)]
            assert len(data) == count * size
            buf = bytearray(existing)
            begin = (start_index - 1) * size
            if begin + len(data) > len(buf):
                buf.extend(b"\x00" * (begin + len(data) - len(buf)))
            buf[begin : begin + len(data)] = data
            self._tables[(object_index, property_id)] = (bytes(buf), size)
        else:
            assert len(data) % count == 0
            self._tables[(object_index, property_id)] = (data, len(data) // count)

        if self.write_response_override is not None:
            return self.write_response_override
        if property_id == PID_COMMISSIONING and self._comm_write_responses:
            resp = self._comm_write_responses.pop(0)
            if isinstance(resp, BaseException):
                raise resp
            if verify and resp != data:
                raise AssertionError(
                    f"write echo mismatch, wrote {data.hex()} read {resp.hex()}"
                )
            return resp
        return data

    async def function_property_raw(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        command: bool,
    ) -> bytes:
        self.func_calls.append((object_index, property_id, data, command))
        if command:
            if self._func_cmd_responses:
                return self._func_cmd_responses.pop(0)
            return bytes([data[0]])
        if self._func_responses:
            return self._func_responses.pop(0)
        return b""


@pytest.mark.parametrize(
    ("app_id", "expected_lines", "expected_sensors"),
    [
        ("M-0008_A-C030-22-8D1A-O000A", 2, True),
        ("M-0008_A-C030-21-1234", 2, False),
        ("m-0008_a-c031-22-abcd", 1, True),
        ("M-0008_A-C031-21-9ABC-O000A", 1, False),
        ("M-0008_A-C030-20-1234", 0, False),
        ("M-0004_A-C030-22-EE1A-O000A", 2, True),  # Jung
        ("M-0009_A-E80A-22-7594-O000A", 2, True),  # Hager
        ("M-008E_A-C030-22-0932-O000A", 2, True),  # Steinel
        ("M-001E_A-C030-22-BDB1-O000A", 2, True),  # Feller 2-fold v2.2
        ("M-001E_A-C030-21-C85B-O000A", 2, False),  # Feller 2-fold v2.1
        ("M-00C9_A-10CB-11-3754-O000A", 2, True),  # Elsner L2 v1.1
        ("M-00C9_A-10CB-10-CAAB-O000A", 2, False),  # Elsner L2 v1.0
        ("M-0004_A-C031-22-FA35-O000A", 1, True),
        ("M-0009_A-E809-22-A083-O000A", 1, True),
        ("M-008E_A-C031-22-853A-O000A", 1, True),
        ("M-001E_A-C031-22-BA41-O000A", 1, True),  # Feller 1-fold v2.2
        ("M-001E_A-C031-21-7C13-O000A", 1, False),  # Feller 1-fold v2.1
        ("M-00C9_A-10CA-11-7410-O000A", 1, True),  # Elsner L1 v1.1
        ("M-00C9_A-10CA-10-E73A-O000A", 1, False),  # Elsner L1 v1.0
        ("M-0004_A-C030-21-3B95-O000A", 2, False),  # Jung 2-fold v2.1
        ("M-0004_A-C031-21-B116-O000A", 1, False),
        ("M-0009_A-E80A-21-6BD2-O000A", 2, False),  # Hager 2-fold v2.1
        ("M-0009_A-E809-21-C2A6-O000A", 1, False),
        ("M-008E_A-C030-21-BA4B-O000A", 2, False),  # Steinel 2-fold v2.1
        ("M-008E_A-C031-21-636E-O000A", 1, False),
        ("M-000A_A-C030-2A-3E2B", 2, True),  # Insta itself, no original manufacturer
        ("M-000A_A-C031-2A-6B1C", 1, True),
        ("M-021B_A-C030-2A-3F26-O000A", 2, True),  # Stiliger
        ("M-021B_A-C031-2A-3F10-O000A", 1, True),
        ("M-00A0_A-C030-22-EB00-O000A", 2, True),  # Blumotix
        ("M-0346_A-C030-22-DD40-O000A", 2, True),  # Casambi
        ("M-0346_A-C031-22-F207-O000A", 1, True),
        # Their product data was not compared, or they are other gateways.
        ("M-000A_A-C030-22-0000", 0, False),
        ("M-000A_A-C02F-22-BB9A", 0, False),  # Insta DALI actuator
        ("M-00A0_A-B120-06-0DA0", 0, False),  # Blumotix's own gateway
        ("M-001E_A-C030-20-0000-O000A", 0, False),
        ("M-00C9_A-10CB-12-0000-O000A", 0, False),
        ("M-00C9_A-1089-0A-3CE0", 0, False),  # Elsner L4 bc: another kind of gateway
        ("M-006C_A-C030-40-CD03-O00EF", 0, False),  # Eelectron: another kind of gateway
        ("M-006C_A-C030-22-0000-O00EF", 0, False),
        ("M-0001_A-9A1C-30-B1F5", 0, False),
        ("M-0083_A-0154-40-0F69-O00EF", 0, False),
        (None, 0, False),
    ],
)
def test_app_matching(
    app_id: str | None, expected_lines: int, expected_sensors: bool
) -> None:
    assert line_count(app_id) == expected_lines
    assert is_gira_dali(app_id) == (expected_lines > 0)
    assert supports_dali2_sensors(app_id) is expected_sensors


def test_object_index_for_line() -> None:
    assert object_index_for_line(0) == 11
    assert object_index_for_line(1) == 12
    assert object_index_for_line(0, total_lines=1) == 11
    with pytest.raises(ValueError):
        object_index_for_line(1, total_lines=1)
    with pytest.raises(ValueError):
        object_index_for_line(2)
    with pytest.raises(ValueError):
        object_index_for_line(-1)


def test_ibn_b64_roundtrip() -> None:
    raw = bytes(range(16))
    b64 = encode_ibn_b64(raw)
    assert decode_ibn_b64(b64) == raw
    with pytest.raises(ValueError):
        decode_ibn_b64("not-valid-base64!!!")


def test_ibn_codecs_lossless_roundtrip() -> None:
    pid = bytes([26, 10, 18, 12, 29, 49])
    decoded_pid = decode_project_id(pid)
    assert decoded_pid.is_set
    assert decoded_pid.timestamp_text == "2026-10-18 12:29:49"
    assert encode_project_id(decoded_pid) == pid
    assert not decode_project_id(b"\x00" * 6).is_set
    assert decode_project_id(b"\x00" * 6).timestamp_text is None

    long_addrs = [0x0BB930, 0x14497F] + [UNASSIGNED_LONG_ADDRESS] * 62
    raw_la = encode_long_addresses(long_addrs)
    assert len(raw_la) == MAX_ECG_PER_LINE * LONG_ADDRESS_BYTES
    assert raw_la[:6] == bytes.fromhex("0bb93014497f")
    assert decode_long_addresses(raw_la) == tuple(long_addrs)

    groups = {1: (0, 1, 63), 12: (5, 10)}
    raw_grp = encode_group_assignments(groups)
    assert len(raw_grp) == MAX_GROUPS_PER_LINE * GROUP_BITMAP_BYTES
    assert decode_group_assignments(raw_grp) == groups

    dt_entry = encode_device_type_entry([8, 6])
    assert dt_entry == bytes([8, 6] + [UNUSED_TYPE_BYTE] * 8)
    assert decode_device_type_entry(dt_entry) == (8, 6)

    # Internal 0xFF bytes stay in place so subinfo pairs with device types by index.
    sub_entry = encode_device_type_entry([UNUSED_TYPE_BYTE, 0x02])
    assert sub_entry == bytes([UNUSED_TYPE_BYTE, 0x02] + [UNUSED_TYPE_BYTE] * 8)
    assert decode_device_type_entry(sub_entry) == (UNUSED_TYPE_BYTE, 0x02)
    assert decode_device_type_entry(bytes([UNUSED_TYPE_BYTE] * 10)) == ()

    table = [[8]] * 2 + [[]] * 62
    raw_dt = encode_device_types_table(table)
    assert len(raw_dt) == MAX_ECG_PER_LINE * DEVICE_TYPES_ENTRY_BYTES
    assert decode_device_types_table(raw_dt)[:3] == ((8,), (8,), ())


async def test_read_table_respects_50_byte_payload_cap() -> None:
    prog = _ChunkedFakeProgrammer(max_chunk=15)
    payload = bytes(i % 251 for i in range(64 * 10))
    prog.set_table(11, PID_DEVICETYPES, payload, 10)

    result = await read_table(prog, 11, PID_DEVICETYPES, 10, 64)
    assert result == payload
    # 10-byte elements -> at most 5 elements (50 bytes) per read
    assert all(count <= 5 for _, _, _, count in prog.reads)


async def test_scan_gira_dali_decodes_ecgs_groups_and_active_sensors() -> None:
    prog = _ChunkedFakeProgrammer()
    odx = 11

    prog.set_table(odx, PID_COMMISSIONING, bytes([0, 0, 0, 0]), 4)
    prog.set_table(odx, PID_PROJECT_DEVICE_ID, bytes([26, 10, 18, 12, 29, 49]), 6)

    long_addrs = [UNASSIGNED_LONG_ADDRESS] * MAX_ECG_PER_LINE
    long_addrs[0] = 0x0BB930
    long_addrs[5] = 0x22341F
    prog.set_table(odx, PID_EVG_ADDRESSES, encode_long_addresses(long_addrs), 3)

    groups_raw = encode_group_assignments({1: (0,), 3: (0, 5)})
    prog.set_table(odx, PID_EVG_GROUP_ASSIGNMENTS, groups_raw, 8)

    dt_entries: list[list[int]] = [[] for _ in range(MAX_ECG_PER_LINE)]
    sub_entries: list[list[int]] = [[] for _ in range(MAX_ECG_PER_LINE)]
    dt_entries[0] = [8]
    sub_entries[0] = [2]
    dt_entries[5] = [6, 8]
    sub_entries[5] = [0, 3]
    prog.set_table(odx, PID_DEVICETYPES, encode_device_types_table(dt_entries), 10)
    prog.set_table(
        odx, PID_DEVICETYPES_SUBINFO, encode_device_types_table(sub_entries), 10
    )

    # One DALI-2 control device at slot 2
    ctrl_addrs = [UNASSIGNED_LONG_ADDRESS] * MAX_CONTROL_DEVICES_PER_LINE
    ctrl_addrs[2] = 0xAA0011
    prog.set_table(
        odx, PID_CONTROL_DEVICE_ADDRESSES, encode_long_addresses(ctrl_addrs), 3
    )

    inst_types = bytearray(
        [UNUSED_TYPE_BYTE]
        * (MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE)
    )
    inst_sub = bytearray(
        MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE * 2
    )
    t_off = 2 * MAX_INSTANCES_PER_CONTROL_DEVICE
    inst_types[t_off + 0] = 3  # occupancy sensor instance
    inst_types[t_off + 1] = 4  # light sensor instance
    s_off = t_off * 2
    inst_sub[s_off : s_off + 2] = (0x0102).to_bytes(2, "big")
    inst_sub[s_off + 2 : s_off + 4] = (0x0304).to_bytes(2, "big")
    prog.set_table(odx, PID_CONTROL_DEVICE_INSTANCE_TYPES, bytes(inst_types), 1)
    prog.set_table(odx, PID_CONTROL_DEVICE_INSTANCE_SUBINFO, bytes(inst_sub), 2)

    bus = await scan_gira_dali(prog, line=0, include_sensors=True)
    assert bus.line == 0
    assert bus.object_index == 11
    assert bus.commissioning.is_idle
    assert bus.project_id == GiraProjectId(bytes([26, 10, 18, 12, 29, 49]))
    assert [e.short_address for e in bus.ecgs] == [0, 5]
    assert bus.ecgs[0].long_address_hex == "0BB930"
    assert bus.ecgs[0].device_types == (8,)
    assert bus.ecgs[0].device_subinfo == (2,)
    assert bus.ecgs[0].groups == (1, 3)
    assert bus.ecgs[1].device_types == (6, 8)
    assert bus.groups == {1: (0,), 3: (0, 5)}

    assert len(bus.control_devices) == 1
    sensor = bus.control_devices[0]
    assert sensor.short_address == 2
    assert sensor.long_address_hex == "AA0011"
    assert [(i.instance, i.instance_type, i.subinfo) for i in sensor.instances] == [
        (0, 3, 0x0102),
        (1, 4, 0x0304),
    ]

    # Instance arrays were only queried for active sensor slot 2 (start_index=65..96)
    inst_reads = [r for r in prog.reads if r[1] == PID_CONTROL_DEVICE_INSTANCE_TYPES]
    assert all(65 <= r[2] <= 96 for r in inst_reads)


async def test_scan_without_sensors_and_project_comparison() -> None:
    prog = _ChunkedFakeProgrammer()
    odx = 12

    pid_raw = bytes([26, 11, 1, 9, 0, 0])
    long_addrs = encode_long_addresses(
        [0x111111, 0x222222] + [UNASSIGNED_LONG_ADDRESS] * 62
    )
    groups_raw = encode_group_assignments({2: (0, 1)})
    dt_raw = encode_device_types_table([[6], [8]] + [[]] * 62)
    sub_raw = encode_device_types_table([[0], [2]] + [[]] * 62)

    prog.set_table(odx, PID_COMMISSIONING, bytes([0, 0, 0, 0]), 4)
    prog.set_table(odx, PID_PROJECT_DEVICE_ID, pid_raw, 6)
    prog.set_table(odx, PID_EVG_ADDRESSES, long_addrs, 3)
    prog.set_table(odx, PID_EVG_GROUP_ASSIGNMENTS, groups_raw, 8)
    prog.set_table(odx, PID_DEVICETYPES, dt_raw, 10)
    prog.set_table(odx, PID_DEVICETYPES_SUBINFO, sub_raw, 10)

    bus = await scan_gira_dali(prog, line=1, include_sensors=False)
    assert bus.line == 1
    assert bus.object_index == 12
    assert not any(r[1] == PID_CONTROL_DEVICE_ADDRESSES for r in prog.reads)

    # Identical project matches cleanly
    proj_same = build_project_line(
        1,
        project_id_raw=pid_raw,
        long_addresses_raw=long_addrs,
        groups_raw=groups_raw,
        device_types_raw=dt_raw,
        device_subinfo_raw=sub_raw,
    )
    diff_same = compare_bus_with_project(bus, proj_same)
    assert diff_same.in_sync

    # Modified project: ECG 1 moved long address & group 2 lost ECG 1, added ECG 2
    proj_mod = build_project_line(
        1,
        project_id_raw=bytes([26, 11, 1, 8, 0, 0]),
        long_addresses_raw=encode_long_addresses(
            [0x111111, 0x333333, 0x444444] + [UNASSIGNED_LONG_ADDRESS] * 61
        ),
        groups_raw=encode_group_assignments({2: (0, 2)}),
        device_types_raw=encode_device_types_table([[6], [8], [6]] + [[]] * 61),
        device_subinfo_raw=sub_raw,
    )
    diff = compare_bus_with_project(bus, proj_mod)
    assert not diff.in_sync
    assert not diff.project_id_matches
    assert [(d.short_address, d.status, d.changed_fields) for d in diff.ecg_diffs] == [
        (1, "changed", ("long_address", "groups")),
        (2, "only_in_project", ("presence",)),
    ]
    assert len(diff.group_diffs) == 1
    assert diff.group_diffs[0].group == 2
    assert diff.group_diffs[0].only_on_bus == (1,)
    assert diff.group_diffs[0].only_in_project == (2,)


async def test_read_evg_live_state_polls_until_complete() -> None:
    prog = _ChunkedFakeProgrammer()
    # First state poll returns ACTIVE (0), second returns COMPLETE (1) with LAMP_ON
    prog.queue_func_response(
        bytes([14, 6, 0x04, GiraFunctionState.ACTIVE]),
        bytes(
            [
                14,
                6,
                GiraEvgStatusFlag.LAMP_ON | GiraEvgStatusFlag.LAMP_FAILURE,
                GiraFunctionState.COMPLETE,
            ]
        ),
        bytes([13, 6, 200, GiraFunctionState.COMPLETE]),
    )
    state = await read_evg_live_state(prog, line=0, short_address=5)
    assert state.short_address == 5
    assert state.state_complete
    assert not state.state_error
    assert state.lamp_on
    assert state.lamp_failure
    assert not state.gear_failure
    assert state.has_fault
    assert state.brightness == 200
    assert state.brightness_complete
    assert prog.func_calls[0] == (11, PID_TEST, bytes([14, 6, 0, 0]), True)
    assert prog.func_calls[1] == (11, PID_TEST, b"\x00", False)
    assert prog.func_calls[3] == (11, PID_TEST, bytes([13, 6, 0, 0]), True)


async def test_read_line_evg_live_states_and_error_code() -> None:
    prog = _ChunkedFakeProgrammer()
    prog.queue_func_response(
        bytes([14, 1, 0x00, GiraFunctionState.COMPLETE]),
        bytes([13, 1, 0, GiraFunctionState.COMPLETE]),
    )
    states = await read_line_evg_live_states(prog, line=0, short_addresses=[0, 0])
    assert len(states) == 1
    assert states[0].brightness == 0

    prog.queue_func_response(bytes([253, 0, 0, 0]))
    with pytest.raises(DaliCommissioningError):
        await read_evg_live_state(prog, line=0, short_address=0)


def test_commissioning_enum_present() -> None:
    assert GiraCommissioningCommand.IDLE == 0
    assert GiraCommissioningCommand.SEARCH_DALI_EVGS == 1
    assert GiraSearchFlag.COMPATIBILITY == 0x01
    assert GiraSearchFlag.PARTIAL == 0x02
    assert GiraSearchFlag.ADAPT_BRIGHTNESS == 0x04


def test_short_address_bitmap_and_generate_project_id() -> None:
    mask = encode_short_address_bitmap([63, 0, 5, 5])
    assert len(mask) == GROUP_BITMAP_BYTES
    assert decode_short_address_bitmap(mask) == (0, 5, 63)
    assert decode_short_address_bitmap(encode_short_address_bitmap([])) == ()

    with pytest.raises(ValueError):
        encode_short_address_bitmap([-1])
    with pytest.raises(ValueError):
        encode_short_address_bitmap([64])
    with pytest.raises(ValueError):
        decode_short_address_bitmap(b"\x00" * 7)

    pid = generate_project_id(datetime(2026, 11, 30, 14, 5, 9))
    assert pid.raw == bytes([26, 11, 30, 14, 5, 9])
    assert pid.timestamp_text == "2026-11-30 14:05:09"

    now_pid = generate_project_id()
    assert len(now_pid.raw) == 6
    assert now_pid.is_set


async def test_write_table_chunking_and_validation() -> None:
    prog = _WritableFakeProgrammer(max_chunk=15)
    # 10-byte elements -> max 5 elements (50 bytes) per write
    payload_10 = bytes(i % 251 for i in range(64 * 10))
    await write_table(prog, 11, PID_DEVICETYPES, 10, payload_10)
    assert all(count <= 5 and len(data) <= 50 for _, _, _, count, data in prog.writes)
    assert prog._tables[(11, PID_DEVICETYPES)] == (payload_10, 10)

    # 1-byte elements -> max 15 elements per write (_MAX_PROPERTY_ELEMENTS)
    prog2 = _WritableFakeProgrammer(max_chunk=64)
    payload_1 = bytes(range(32))
    await write_table(prog2, 11, 217, 1, payload_1, start_index=10)
    assert [(start, count) for _, _, start, count, _ in prog2.writes] == [
        (10, 15),
        (25, 15),
        (40, 2),
    ]

    # Empty response is allowed; mismatched non-empty response raises
    prog2.write_response_override = b""
    await write_table(prog2, 11, 217, 1, b"\x01\x02")
    prog2.write_response_override = b"\x01"
    with pytest.raises(DaliCommissioningError):
        await write_table(prog2, 11, 217, 1, b"\x01\x02")

    # Validation errors
    with pytest.raises(ValueError):
        await write_table(prog, 11, 210, 0, b"\x01")
    with pytest.raises(ValueError):
        await write_table(prog, 11, 210, 3, b"\x01\x02\x03", start_index=0)
    with pytest.raises(ValueError):
        await write_table(prog, 11, 210, 3, b"")
    with pytest.raises(ValueError):
        await write_table(prog, 11, 210, 3, b"\x01\x02")
    with pytest.raises(ValueError):
        await write_table(prog, 11, 210, 51, bytes(51))
    prog_zero = _WritableFakeProgrammer(max_chunk=0)
    with pytest.raises(ValueError):
        await write_table(prog_zero, 11, 210, 3, bytes(3))


async def test_pid213_evg_commands_and_readbacks() -> None:
    prog = _WritableFakeProgrammer()

    await switch_selected_evgs(prog, [0, 63], True, line=0)
    assert prog.func_calls[-1] == (
        11,
        PID_TEST,
        bytes([1]) + encode_short_address_bitmap([0, 63]) + bytes([1]),
        True,
    )

    # Blink with 9-byte readback
    bm = encode_short_address_bitmap([2, 4])
    prog.queue_func_response(bytes([2]) + bm + bytes([1]))
    blink = await blink_selected_evgs(prog, [2, 4], True, line=1)
    assert blink.line == 1
    assert blink.short_addresses == (2, 4)
    assert blink.active is True
    assert prog.func_calls[-2] == (12, PID_TEST, bytes([2]) + bm + bytes([1]), True)
    assert prog.func_calls[-1] == (12, PID_TEST, b"\x00", False)

    # Blink with empty readback raises DaliCommissioningError (empty response = refusal)
    with pytest.raises(DaliCommissioningError, match="empty response"):
        await blink_selected_evgs(prog, [1], False, line=0)

    # Empty response on command=True also raises DaliCommissioningError
    prog.queue_func_cmd_response(b"")
    with pytest.raises(DaliCommissioningError, match="empty response"):
        await switch_evg(prog, 0, True)

    # Stale COMPLETE reply for another ECG is skipped until matching ECG arrives
    prog.queue_func_response(
        bytes([14, 1, 0x04, GiraFunctionState.COMPLETE]),  # stale reply for EVG 1
        bytes([14, 6, 0x00, GiraFunctionState.COMPLETE]),  # real reply for EVG 6 (SA 5)
    )
    live = await read_evg_live_state(
        prog, line=0, short_address=5, include_brightness=False
    )
    assert live.short_address == 5
    assert live.status_flags == 0x00
    assert live.state_complete is True

    # Stale reply that never matches before timeout raises DaliCommissioningError
    prog.queue_func_response(bytes([14, 1, 0x04, GiraFunctionState.COMPLETE]))
    with pytest.raises(DaliCommissioningError, match="did not match expected"):
        await read_evg_live_state(
            prog, line=0, short_address=5, include_brightness=False, timeout=0.0
        )

    # Blink error return code
    prog.queue_func_response(bytes([255]) + bm + bytes([0]))
    with pytest.raises(DaliCommissioningError):
        await blink_selected_evgs(prog, [1], True)

    await emergency_ident_selected_evgs(prog, [3], True)
    assert prog.func_calls[-1] == (
        11,
        PID_TEST,
        bytes([3]) + encode_short_address_bitmap([3]) + bytes([1]),
        True,
    )

    await switch_evg(prog, 0, True)
    assert prog.func_calls[-1] == (11, PID_TEST, bytes([10, 1, 1]), True)
    await switch_evg(prog, None, False)
    assert prog.func_calls[-1] == (11, PID_TEST, bytes([10, 255, 0]), True)

    await set_evg_brightness(prog, 5, 254)
    assert prog.func_calls[-1] == (11, PID_TEST, bytes([12, 6, 254]), True)

    await set_evg_colour_temp(prog, 5, 4000, 180)
    assert prog.func_calls[-1] == (
        11,
        PID_TEST,
        bytes([15, 6, 0x0F, 0xA0, 180]),
        True,
    )

    prog.queue_func_response(bytes([16, 6, 0x0F, 0xA0, GiraFunctionState.COMPLETE]))
    ct = await read_evg_colour_temp(prog, 5)
    assert ct.kelvin == 4000
    assert ct.complete is True
    assert ct.error is False

    prog.queue_func_response(bytes([16, 6, 0, 0, GiraFunctionState.ERROR]))
    ct_err = await read_evg_colour_temp(prog, 5)
    assert ct_err.kelvin is None
    assert ct_err.error is True

    await set_evg_colour(prog, 2, 10, 20, 30, 40, 200, colour_type=GiraColourType.RGBW)
    assert prog.func_calls[-1] == (
        11,
        PID_TEST,
        bytes([17, 3, 1, 10, 20, 30, 40, 200]),
        True,
    )

    prog.queue_func_response(
        bytes([18, 3, GiraColourType.RGB, 11, 22, 33, 0, GiraFunctionState.COMPLETE])
    )
    col = await read_evg_colour(prog, 2, colour_type=GiraColourType.RGB)
    assert (col.colour_type, col.red, col.green, col.blue, col.white) == (
        GiraColourType.RGB,
        11,
        22,
        33,
        0,
    )
    assert col.complete is True


async def test_pid213_channel_scene_control_and_errors() -> None:
    prog = _WritableFakeProgrammer()

    await switch_channel(prog, GiraChannelType.GROUP, 1, True)
    assert prog.func_calls[-1] == (11, PID_TEST, bytes([20, 0, 1, 1]), True)

    await set_channel_brightness(prog, GiraChannelType.SINGLE_DEVICE, 64, 128)
    assert prog.func_calls[-1] == (11, PID_TEST, bytes([22, 1, 64, 128]), True)

    # Stale reply for another channel is skipped until requested channel arrives
    prog.queue_func_response(
        bytes([23, 0, 1, 99, GiraFunctionState.COMPLETE]),
        bytes([23, 0, 3, 210, GiraFunctionState.COMPLETE]),
    )
    ch_b = await read_channel_brightness(prog, GiraChannelType.GROUP, 3)
    assert ch_b.brightness == 210
    assert ch_b.complete is True

    await dimm_channel(prog, GiraChannelType.GROUP, 2, GiraDimmDirection.UP, True)
    assert prog.func_calls[-1] == (11, PID_TEST, bytes([24, 0, 2, 9]), True)
    await dimm_channel(prog, GiraChannelType.GROUP, 2, GiraDimmDirection.DOWN, False)
    assert prog.func_calls[-1] == (11, PID_TEST, bytes([24, 0, 2, 0]), True)

    await set_channel_colour_temp(prog, GiraChannelType.GROUP, 4, 2700)
    assert prog.func_calls[-1] == (11, PID_TEST, bytes([25, 0, 4, 0x0A, 0x8C]), True)

    prog.queue_func_response(bytes([26, 0, 4, 0x0A, 0x8C, GiraFunctionState.COMPLETE]))
    ch_ct = await read_channel_colour_temp(prog, GiraChannelType.GROUP, 4)
    assert ch_ct.kelvin == 2700
    assert ch_ct.complete is True

    await set_channel_colour(
        prog,
        GiraChannelType.SINGLE_DEVICE,
        10,
        255,
        100,
        50,
        0,
        colour_type=GiraColourType.RGB,
    )
    assert prog.func_calls[-1] == (
        11,
        PID_TEST,
        bytes([27, 1, 10, 0, 255, 100, 50, 0]),
        True,
    )

    prog.queue_func_response(
        bytes([28, 1, 10, 1, 1, 2, 3, 4, GiraFunctionState.COMPLETE])
    )
    ch_col = await read_channel_colour(prog, GiraChannelType.SINGLE_DEVICE, 10)
    assert ch_col.colour == (1, 2, 3, 4)
    assert ch_col.colour_type == GiraColourType.RGBW
    assert ch_col.complete is True

    await activate_scene(prog, 1)
    assert prog.func_calls[-1] == (11, PID_TEST, bytes([40, 1]), True)
    await learn_scene(prog, 64)
    assert prog.func_calls[-1] == (11, PID_TEST, bytes([41, 64]), True)

    ctrl_bm = encode_short_address_bitmap([0, 7])
    prog.queue_func_response(bytes([80]) + ctrl_bm + bytes([1]))
    ctrl_ident = await identify_control_devices(prog, [0, 7], True)
    assert ctrl_ident.short_addresses == (0, 7)
    assert ctrl_ident.active is True

    # Command return code errors (253, 255, wrong code)
    for bad_code in (253, 255, 99):
        prog.queue_func_cmd_response(bytes([bad_code]))
        with pytest.raises(DaliCommissioningError):
            await switch_evg(prog, 0, True)

    # Readback wrong return code and short body
    prog.queue_func_response(bytes([99, 0, 0, 0, 1]))
    with pytest.raises(DaliCommissioningError):
        await read_evg_colour_temp(prog, 0)

    prog.queue_func_response(bytes([16, 0, 0]))
    with pytest.raises(DaliCommissioningError):
        await read_evg_colour_temp(prog, 0)

    # Range validations
    with pytest.raises(ValueError):
        await set_evg_brightness(prog, 64, 100)
    with pytest.raises(ValueError):
        await set_evg_brightness(prog, 0, 255)
    with pytest.raises(ValueError):
        await set_evg_colour_temp(prog, 0, 999, 100)
    with pytest.raises(ValueError):
        await set_evg_colour_temp(prog, 0, 20001, 100)
    with pytest.raises(ValueError):
        await set_evg_colour(prog, 0, 256, 0, 0, 0, 100)
    with pytest.raises(ValueError):
        await switch_channel(prog, GiraChannelType.GROUP, 33, True)
    with pytest.raises(ValueError):
        await switch_channel(prog, GiraChannelType.SINGLE_DEVICE, 65, True)
    with pytest.raises(ValueError):
        await activate_scene(prog, 0)
    with pytest.raises(ValueError):
        await learn_scene(prog, 65)


async def test_commissioning_lock_acquire_release_errors_and_exception_cleanup(
    caplog: pytest.LogCaptureFixture,
) -> None:
    prog = _WritableFakeProgrammer()
    # Gateway replies with transitioned state bytes on PID 209 writes (not exact echoes).
    prog.queue_comm_write_response(
        bytes([6, 0, 0, GiraLockState.REQUESTING]),
        bytes([6, 0, 0, GiraLockState.RELEASING]),
    )
    # Acquire: REQUESTING -> ACTIVE; Release: RELEASING -> FREE
    prog.queue_comm_read(
        bytes([6, 0, 0, GiraLockState.REQUESTING]),
        bytes([6, 0, 0, GiraLockState.ACTIVE]),
        bytes([6, 0, 0, GiraLockState.RELEASING]),
        bytes([6, 0, 0, GiraLockState.FREE]),
    )
    async with commissioning_lock(prog, line=0, poll_interval=0.0):
        assert prog.writes[-1][4] == bytes([6, 0, 0, 1])
    assert prog.writes[-1][4] == bytes([6, 0, 0, 0])
    assert prog.write_verifies == [False, False]

    # Empty (count=0) PID 209 acquire response raises DaliCommissioningError and still releases
    prog_empty = _WritableFakeProgrammer()
    prog_empty.queue_comm_write_response(b"")
    prog_empty.queue_comm_read(bytes([6, 0, 0, GiraLockState.FREE]))
    with pytest.raises(DaliCommissioningError, match="expected 4"):
        async with commissioning_lock(prog_empty, line=0, poll_interval=0.0):
            pass
    assert [w[4] for w in prog_empty.writes] == [
        bytes([6, 0, 0, 1]),
        bytes([6, 0, 0, 0]),
    ]

    # Timeout/transport error during acquire write still writes release 06000000
    prog_write_timeout = _WritableFakeProgrammer()
    prog_write_timeout.queue_comm_write_response(TimeoutError("ack timeout"))
    prog_write_timeout.queue_comm_read(bytes([6, 0, 0, GiraLockState.FREE]))
    with pytest.raises(TimeoutError, match="ack timeout"):
        async with commissioning_lock(prog_write_timeout, line=0, poll_interval=0.0):
            pass
    assert [w[4] for w in prog_write_timeout.writes] == [
        bytes([6, 0, 0, 1]),
        bytes([6, 0, 0, 0]),
    ]

    # Lock still releases even when body raises; original exception wins and failed release is logged
    prog2 = _WritableFakeProgrammer()
    prog2.queue_comm_read(
        bytes([6, 0, 0, GiraLockState.ACTIVE]),
        bytes([6, 0, 0, GiraLockState.RELEASING]),
    )
    with (
        caplog.at_level(logging.WARNING, logger="xknxeditor.dali.gira_commissioning"),
        pytest.raises(RuntimeError, match="boom"),
    ):
        async with commissioning_lock(prog2, line=0, timeout=0.0, poll_interval=0.0):
            raise RuntimeError("boom")
    assert [w[4] for w in prog2.writes] == [bytes([6, 0, 0, 1]), bytes([6, 0, 0, 0])]
    assert "Failed to release Gira DALI line 0 commissioning lock" in caplog.text

    # Acquire ERROR still writes release 06000000
    prog3 = _WritableFakeProgrammer()
    prog3.queue_comm_read(
        bytes([6, 0, 0, GiraLockState.ERROR]),
        bytes([6, 0, 0, GiraLockState.FREE]),
    )
    with pytest.raises(DaliCommissioningError, match="rejected"):
        async with commissioning_lock(prog3, line=0, poll_interval=0.0):
            pass
    assert [w[4] for w in prog3.writes] == [bytes([6, 0, 0, 1]), bytes([6, 0, 0, 0])]

    # Acquire timeout still writes release 06000000
    prog4 = _WritableFakeProgrammer()
    prog4.queue_comm_read(
        bytes([6, 0, 0, GiraLockState.REQUESTING]),
        bytes([6, 0, 0, GiraLockState.FREE]),
    )
    with pytest.raises(DaliCommissioningError, match="Timed out acquiring"):
        async with commissioning_lock(prog4, line=0, timeout=0.0, poll_interval=0.0):
            pass
    assert [w[4] for w in prog4.writes] == [bytes([6, 0, 0, 1]), bytes([6, 0, 0, 0])]

    # Acquire transport error still writes release 06000000
    prog_err = _WritableFakeProgrammer()
    prog_err.queue_comm_read(
        OSError("bus disconnect"),
        bytes([6, 0, 0, GiraLockState.FREE]),
    )
    with pytest.raises(OSError, match="bus disconnect"):
        async with commissioning_lock(prog_err, line=0, poll_interval=0.0):
            pass
    assert [w[4] for w in prog_err.writes] == [bytes([6, 0, 0, 1]), bytes([6, 0, 0, 0])]

    # Acquire cancellation still writes release 06000000
    prog_cancel = _WritableFakeProgrammer()
    prog_cancel.queue_comm_read(
        asyncio.CancelledError(),
        bytes([6, 0, 0, GiraLockState.FREE]),
    )
    with pytest.raises(asyncio.CancelledError):
        async with commissioning_lock(prog_cancel, line=0, poll_interval=0.0):
            pass
    assert [w[4] for w in prog_cancel.writes] == [
        bytes([6, 0, 0, 1]),
        bytes([6, 0, 0, 0]),
    ]

    # Release ERROR when body succeeded raises
    prog5 = _WritableFakeProgrammer()
    prog5.queue_comm_read(
        bytes([6, 0, 0, GiraLockState.ACTIVE]),
        bytes([6, 0, 0, GiraLockState.ERROR]),
    )
    with pytest.raises(DaliCommissioningError, match="failed releasing"):
        async with commissioning_lock(prog5, line=0, poll_interval=0.0):
            pass


async def test_pid209_commands_errors_and_high_level_flows() -> None:
    prog = _WritableFakeProgrammer()
    prog.set_table(11, PID_COMMISSIONING, bytes([0, 0, 0, 0]), 4)
    st = await read_commissioning_state(prog, line=0)
    assert st.is_idle

    # search_evgs with all flags and lock — must ignore stale LOCK ACTIVE (06000001) readback
    prog.queue_comm_read(
        bytes([6, 0, 0, GiraLockState.ACTIVE]),
        bytes(
            [6, 0, 0, GiraLockState.ACTIVE]
        ),  # stale lock readback before cmd 1 appears
        bytes([1, 0, 0, GiraFunctionState.ACTIVE]),
        bytes([1, 12, 3, GiraFunctionState.COMPLETE]),
        bytes([6, 0, 0, GiraLockState.FREE]),
    )
    res = await search_evgs(
        prog,
        partial=True,
        compatibility=True,
        adapt_brightness=True,
        poll_interval=0.0,
    )
    assert (res.total_found, res.new_found, res.state) == (
        12,
        3,
        GiraFunctionState.COMPLETE,
    )
    assert prog.writes[1][4] == bytes([1, 0x07, 0, 0])

    # Stale LOCK ACTIVE readbacks alone never finish a command — must time out
    prog_stale = _WritableFakeProgrammer()
    prog_stale.queue_comm_read(bytes([6, 0, 0, GiraLockState.ACTIVE]))
    with pytest.raises(DaliCommissioningError, match="timed out"):
        await search_evgs(
            prog_stale, acquire_lock=False, timeout=0.0, poll_interval=0.0
        )

    # delete_group_assignments, update_group_assignments, update_short_addresses, reset_evgs,
    # search_control_devices, reset_control_devices (acquire_lock=False)
    prog.queue_comm_read(bytes([2, 0, 0, GiraFunctionState.COMPLETE]))
    await delete_group_assignments(prog, acquire_lock=False, poll_interval=0.0)
    assert prog.writes[-1][4] == bytes([2, 0, 0, 0])

    # Returning to IDLE (command=0, state=0) also completes cleanly
    prog.queue_comm_read(
        bytes([2, 0, 0, GiraFunctionState.ACTIVE]),
        bytes([0, 0, 0, 0]),
    )
    idle_done = await delete_group_assignments(
        prog, acquire_lock=False, poll_interval=0.0
    )
    assert idle_done.is_idle

    prog.queue_comm_read(bytes([3, 4, 0, GiraFunctionState.COMPLETE]))
    await update_group_assignments(
        prog, short_address=3, acquire_lock=False, poll_interval=0.0
    )
    assert prog.writes[-1][4] == bytes([3, 4, 0, 0])

    # Echoing arg1=0xFF when targeting all EVGs (evg_no=255) must not raise
    prog.queue_comm_read(bytes([4, 255, 0, GiraFunctionState.COMPLETE]))
    await update_short_addresses(
        prog, compatibility=True, acquire_lock=False, poll_interval=0.0
    )
    assert prog.writes[-1][4] == bytes([4, 255, 1, 0])

    prog.queue_comm_read(bytes([5, 0, 0, GiraFunctionState.COMPLETE]))
    await reset_evgs(prog, acquire_lock=False, poll_interval=0.0)
    assert prog.writes[-1][4] == bytes([5, 0, 0, 0])

    prog.queue_comm_read(bytes([9, 4, 1, GiraFunctionState.COMPLETE]))
    ctrl_res = await search_control_devices(
        prog, partial=True, acquire_lock=False, poll_interval=0.0
    )
    assert (ctrl_res.total_found, ctrl_res.new_found) == (4, 1)
    assert prog.writes[-1][4] == bytes([9, 1, 0, 0])

    prog.queue_comm_read(bytes([11, 0, 0, GiraFunctionState.COMPLETE]))
    await reset_control_devices(prog, acquire_lock=False, poll_interval=0.0)
    assert prog.writes[-1][4] == bytes([11, 0, 0, 0])

    # 0xFF sentinel error on cmds 1..4, ERROR state on cmd 5, and timeout
    prog.queue_comm_read(bytes([2, 0xFF, 0, GiraFunctionState.COMPLETE]))
    with pytest.raises(DaliCommissioningError, match="0xFF"):
        await delete_group_assignments(prog, acquire_lock=False, poll_interval=0.0)

    prog.queue_comm_read(bytes([5, 0, 0, GiraFunctionState.ERROR]))
    with pytest.raises(DaliCommissioningError, match="ERROR"):
        await reset_evgs(prog, acquire_lock=False, poll_interval=0.0)

    prog.queue_comm_read(bytes([5, 0, 0, GiraFunctionState.ACTIVE]))
    with pytest.raises(DaliCommissioningError, match="timed out"):
        await reset_evgs(prog, acquire_lock=False, timeout=0.0, poll_interval=0.0)

    # Table writer length validation
    with pytest.raises(ValueError):
        await write_evg_addresses(prog, b"\x00" * 10)
    with pytest.raises(ValueError):
        await write_group_assignments(prog, b"\x00" * 10)
    with pytest.raises(ValueError):
        await write_project_id(prog, b"\x00" * 5)

    # High-level program_group_assignments & program_short_addresses
    long_addrs_raw = encode_long_addresses(
        [0x112233, 0x445566] + [UNASSIGNED_LONG_ADDRESS] * 62
    )
    groups_raw = encode_group_assignments({1: (0,), 2: (0, 1)})
    dt_raw = encode_device_types_table([[8], [6]] + [[]] * 62)
    sub_raw = encode_device_types_table([[2], [0]] + [[]] * 62)
    pid = generate_project_id(datetime(2026, 11, 30, 15, 0, 0))

    prog_flow = _WritableFakeProgrammer()
    prog_flow.set_table(11, PID_COMMISSIONING, bytes([0, 0, 0, 0]), 4)
    prog_flow.set_table(11, PID_PROJECT_DEVICE_ID, bytes(6), 6)
    prog_flow.set_table(
        11, PID_EVG_ADDRESSES, encode_long_addresses([UNASSIGNED_LONG_ADDRESS] * 64), 3
    )
    prog_flow.set_table(11, PID_EVG_GROUP_ASSIGNMENTS, bytes(256), 8)
    prog_flow.set_table(11, PID_DEVICETYPES, dt_raw, 10)
    prog_flow.set_table(11, PID_DEVICETYPES_SUBINFO, sub_raw, 10)

    prog_flow.queue_comm_read(
        bytes([6, 0, 0, GiraLockState.ACTIVE]),
        bytes([4, 0, 0, GiraFunctionState.COMPLETE]),
        bytes([3, 0, 0, GiraFunctionState.COMPLETE]),
        bytes([6, 0, 0, GiraLockState.FREE]),
    )
    bus = await program_short_addresses(
        prog_flow,
        long_addrs_raw,
        groups_raw=groups_raw,
        project_id=pid,
        include_sensors=False,
        poll_interval=0.0,
    )
    assert bus.project_id == pid
    assert [e.short_address for e in bus.ecgs] == [0, 1]
    assert bus.groups == {1: (0,), 2: (0, 1)}

    groups_raw_2 = encode_group_assignments({3: (1,)})
    pid2 = generate_project_id(datetime(2026, 11, 30, 15, 1, 0))
    prog_flow.queue_comm_read(
        bytes([6, 0, 0, GiraLockState.ACTIVE]),
        bytes([3, 2, 0, GiraFunctionState.COMPLETE]),
        bytes([6, 0, 0, GiraLockState.FREE]),
    )
    bus2 = await program_group_assignments(
        prog_flow,
        groups_raw_2,
        long_addresses_raw=long_addrs_raw,
        project_id=pid2,
        short_address=1,
        include_sensors=False,
        poll_interval=0.0,
    )
    assert bus2.project_id == pid2
    # The ECG at 0 keeps its groups.
    assert bus2.groups == {1: (0,), 2: (0,), 3: (1,)}


def _sample_project_line() -> GiraDaliProjectLine:
    return build_project_line(
        0,
        project_id_raw=bytes([26, 11, 30, 12, 0, 0]),
        long_addresses_raw=encode_long_addresses(
            [0x111111, 0x222222] + [UNASSIGNED_LONG_ADDRESS] * 62
        ),
        groups_raw=encode_group_assignments({1: (0, 1), 2: (0,), 5: (1,)}),
        device_types_raw=encode_device_types_table([[8], [6]] + [[]] * 62),
        device_subinfo_raw=encode_device_types_table([[2], [0]] + [[]] * 62),
    )


def test_ecgs_keep_their_types_when_the_gateway_leaves_them_behind() -> None:
    """As seen on a real gateway after two ECGs had changed places."""
    project = _sample_project_line()
    swapped = move_or_swap_ecg(project, 0, 1)
    # Addresses and groups moved, the types did not.
    scan = replace(
        swapped,
        device_types_raw=project.device_types_raw,
        device_subinfo_raw=project.device_subinfo_raw,
    )
    assert with_project_types(scan, swapped) == (swapped, (0, 1))
    # To a free short address: the types left at the old one are no ECG.
    moved = move_or_swap_ecg(project, 0, 10)
    scan = replace(
        moved,
        device_types_raw=project.device_types_raw,
        device_subinfo_raw=project.device_subinfo_raw,
    )
    assert with_project_types(scan, moved) == (moved, (10,))
    # The project still has it at the old one, as after an undo.
    line, kept = with_project_types(scan, project)
    assert (line.ecgs, kept) == (moved.ecgs, (10,))
    # Only the ECGs asked for.
    line, kept = with_project_types(scan, moved, only=())
    assert (line.device_types_raw[100:110], kept) == (b"\xff" * 10, ())
    # Nothing differs.
    assert with_project_types(swapped, swapped) == (swapped, ())


def test_the_gateway_tells_the_types_of_an_ecg_new_to_the_project() -> None:
    scan = _sample_project_line()
    # Another ECG at the short address, and one whose types the project does not have.
    addresses = b"\x99\x99\x99" + scan.long_addresses_raw[3:]
    types = scan.device_types_raw[:10] + b"\xff" * 10 + scan.device_types_raw[20:]
    project = build_project_line(
        scan.line,
        project_id_raw=scan.project_id.raw,
        long_addresses_raw=addresses,
        groups_raw=scan.groups_raw,
        device_types_raw=b"\x01" + types[1:],
        device_subinfo_raw=scan.device_subinfo_raw,
        control_addresses_raw=scan.control_addresses_raw,
        control_instance_types_raw=scan.control_instance_types_raw,
        control_instance_subinfo_raw=scan.control_instance_subinfo_raw,
    )
    line, kept = with_project_types(scan, project)
    assert (line.ecgs, kept) == (scan.ecgs, ())


def test_offline_project_line_mutations() -> None:
    proj = _sample_project_line()

    # with_ecg_groups updates only target ECG
    updated_ecg_grp = with_ecg_groups(proj, 0, [2, 3])
    assert updated_ecg_grp.groups == {1: (1,), 2: (0,), 3: (0,), 5: (1,)}
    assert proj.groups == {1: (0, 1), 2: (0,), 5: (1,)}

    # with_group_members replaces only target group
    updated_grp = with_group_members(proj, 1, [1, 10])
    assert updated_grp.groups == {1: (1, 10), 2: (0,), 5: (1,)}

    # move_or_swap_ecg: no-op when same address
    assert move_or_swap_ecg(proj, 0, 0) is proj

    # move_or_swap_ecg: move to empty slot 10
    moved = move_or_swap_ecg(proj, 0, 10)
    assert [
        (e.short_address, e.long_address, e.device_types, e.device_subinfo, e.groups)
        for e in moved.ecgs
    ] == [
        (1, 0x222222, (6,), (0,), (1, 5)),
        (10, 0x111111, (8,), (2,), (1, 2)),
    ]
    assert moved.groups == {1: (1, 10), 2: (10,), 5: (1,)}

    # move_or_swap_ecg: swap two occupied slots (0 and 1)
    swapped = move_or_swap_ecg(proj, 0, 1)
    assert [
        (e.short_address, e.long_address, e.device_types, e.device_subinfo, e.groups)
        for e in swapped.ecgs
    ] == [
        (0, 0x222222, (6,), (0,), (1, 5)),
        (1, 0x111111, (8,), (2,), (1, 2)),
    ]
    assert swapped.groups == {1: (0, 1), 2: (1,), 5: (0,)}

    # remove_ecg clears long address, device types, subinfo, and all group bits
    removed = remove_ecg(proj, 0)
    assert [e.short_address for e in removed.ecgs] == [1]
    assert removed.groups == {1: (1,), 5: (1,)}
    assert (
        decode_long_addresses(removed.long_addresses_raw)[0] == UNASSIGNED_LONG_ADDRESS
    )
    assert decode_device_type_entry(removed.device_types_raw[:10]) == ()
    assert decode_device_type_entry(removed.device_subinfo_raw[:10]) == ()

    # with_project_id updates only project_id
    new_pid = generate_project_id(datetime(2026, 12, 1, 8, 30, 0))
    re_id = with_project_id(proj, new_pid)
    assert re_id.project_id == new_pid
    assert re_id.ecgs == proj.ecgs
    assert re_id.groups == proj.groups

    with pytest.raises(ValueError):
        with_ecg_groups(proj, 0, [33])
    with pytest.raises(ValueError):
        with_group_members(proj, 0, [0])
    with pytest.raises(ValueError):
        move_or_swap_ecg(proj, -1, 0)
    with pytest.raises(ValueError):
        remove_ecg(proj, 64)


@pytest.mark.parametrize(
    ("gateway", "groups", "misplaced"),
    [
        # Short address -> ECG in the gateway; the project has 0x111111 at 0 and 0x222222 at 1.
        ({0: 0x111111, 1: 0x222222}, {1: (0,)}, ((), ())),
        # They changed places, as after a full search, or only one has another place.
        ({0: 0x222222, 1: 0x111111}, {1: (0,)}, ((0, 1), ())),
        ({0: 0x111111, 9: 0x222222}, {}, ((1,), ())),
        # Another ECG in place of one, or none: then it matters whether it has groups.
        ({0: 0x111111, 1: 0x999999}, {}, ((), (1,))),
        ({0: 0x111111}, {1: (1,)}, ((), (1,))),
        ({0: 0x111111}, {1: (0,)}, ((), ())),
        # An ECG found by a search for new ones, not in the project yet, but with groups there,
        # and groups planned for a short address without an ECG.
        ({0: 0x111111, 1: 0x222222, 5: 0x999999}, {1: (5,), 2: (40,)}, ((), ())),
    ],
)
def test_the_ecgs_that_keep_the_groups_from_being_written(
    gateway: dict[int, int],
    groups: dict[int, tuple[int, ...]],
    misplaced: tuple[tuple[int, ...], tuple[int, ...]],
) -> None:
    held = encode_long_addresses(
        [gateway.get(sa, UNASSIGNED_LONG_ADDRESS) for sa in range(64)]
    )
    project = _sample_project_line().long_addresses_raw
    assert misplaced_ecgs(held, project, encode_group_assignments(groups)) == misplaced


def test_only_what_matters_for_one_ecg_keeps_its_groups_from_being_written() -> None:
    project = _sample_project_line()
    held = encode_long_addresses(
        [0x111111, 0x999999, 0x222222] + [UNASSIGNED_LONG_ADDRESS] * 61
    )
    # The ECG of 1 is at 2 in the gateway, so the groups of neither can be written.
    for sa, moved in ((0, ()), (1, (1,)), (2, (1,)), (3, ())):
        found = misplaced_ecgs(
            held, project.long_addresses_raw, project.groups_raw, short_address=sa
        )
        assert found == (moved, ())


def test_groups_of_one_ecg_are_taken_over() -> None:
    held = encode_group_assignments({1: (0, 1), 2: (63,)})
    planned = encode_group_assignments({1: (5,), 2: (0,), 32: (0, 63)})
    assert decode_group_assignments(groups_with_ecg_of(held, planned, 0)) == {
        1: (1,),
        2: (0, 63),
        32: (0,),
    }
    for wrong in (bytes(255), bytes(257)):
        with pytest.raises(ValueError, match="256"):
            groups_with_ecg_of(held, wrong, 0)
        with pytest.raises(ValueError, match="256"):
            groups_with_ecg_of(wrong, planned, 0)


async def test_groups_for_other_ecgs_are_not_written() -> None:
    project = _sample_project_line()
    programmer = _WritableFakeProgrammer()
    programmer.set_table(11, PID_COMMISSIONING, bytes([0, 0, 0, 0]), 4)
    programmer.set_table(
        11, PID_EVG_ADDRESSES, move_or_swap_ecg(project, 0, 1).long_addresses_raw, 3
    )
    programmer.queue_comm_read(
        bytes([6, 0, 0, GiraLockState.ACTIVE]), bytes([6, 0, 0, GiraLockState.FREE])
    )
    with pytest.raises(GiraMisplacedEcgsError) as told:
        await program_group_assignments(
            programmer,
            project.groups_raw,
            long_addresses_raw=project.long_addresses_raw,
            project_id=generate_project_id(),
            poll_interval=0.0,
        )
    assert (told.value.moved, told.value.unknown) == ((0, 1), ())
    # Only the lock was taken and released.
    assert [(write[1], write[-1]) for write in programmer.writes] == [
        (PID_COMMISSIONING, bytes([6, 0, 0, state])) for state in (1, 0)
    ]


def _line_of(
    ecgs: dict[int, int], groups: dict[int, tuple[int, ...]]
) -> GiraDaliProjectLine:
    return replace(
        _sample_project_line(),
        long_addresses_raw=encode_long_addresses(
            [ecgs.get(sa, UNASSIGNED_LONG_ADDRESS) for sa in range(64)]
        ),
        groups_raw=encode_group_assignments(groups),
    )


@pytest.mark.parametrize(
    ("scan", "sent", "now", "written", "expected"),
    [
        # ECGs by short address and groups. Nothing changed: what the gateway tells.
        (
            ({0: 1, 1: 2}, {1: (0,)}),
            ({0: 1, 1: 2}, {1: (0, 1)}),
            ({0: 1, 1: 2}, {1: (0, 1)}),
            True,
            {1: (0,)},
        ),
        # The groups of one ECG changed meanwhile, also to none.
        (
            ({0: 1, 1: 2}, {1: (0, 1)}),
            ({0: 1, 1: 2}, {1: (0, 1)}),
            ({0: 1, 1: 2}, {1: (0,), 4: (0,)}),
            True,
            {1: (0,), 4: (0,)},
        ),
        # A move was undone while it was programmed, and the groups changed or not.
        (
            ({7: 1}, {1: (7,)}),
            ({7: 1}, {1: (7,)}),
            ({0: 1}, {1: (0,)}),
            True,
            {1: (7,)},
        ),
        (
            ({7: 1}, {1: (7,)}),
            ({7: 1}, {1: (7,)}),
            ({0: 1}, {2: (0,)}),
            True,
            {2: (7,)},
        ),
        # Only the addresses were written: the gateway's groups are still at the old ones.
        (
            ({7: 1}, {1: (0,)}),
            ({7: 1}, {1: (7,)}),
            ({7: 1}, {1: (7,)}),
            False,
            {1: (7,)},
        ),
        # An ECG only the gateway knows, with groups given to its short address or without.
        (
            ({5: 3}, {2: (5,)}),
            ({}, {2: (5,)}),
            ({}, {2: (5,), 3: (5,)}),
            True,
            {2: (5,), 3: (5,)},
        ),
        (({5: 3}, {2: (5,)}), ({5: 4}, {}), ({5: 4}, {}), True, {2: (5,)}),
        # The same move undone meanwhile: no groups are left at the place that got free.
        (
            ({7: 1}, {1: (0,)}),
            ({7: 1}, {1: (7,)}),
            ({0: 1}, {1: (0,)}),
            False,
            {1: (7,)},
        ),
        # Groups planned for that place were taken back with it.
        (
            ({7: 1}, {1: (0,)}),
            ({7: 1}, {1: (7,), 5: (0,)}),
            ({0: 1}, {1: (0,)}),
            False,
            {1: (7,)},
        ),
        # The ECG was removed from the project meanwhile.
        (({7: 1}, {1: (0,)}), ({7: 1}, {1: (7,)}), ({}, {}), False, {}),
        # Groups planned for a short address without an ECG.
        (({}, {}), ({}, {2: (40,)}), ({}, {2: (40,)}), False, {2: (40,)}),
    ],
)
def test_the_groups_for_the_project_after_programming(
    scan: tuple[dict[int, int], dict[int, tuple[int, ...]]],
    sent: tuple[dict[int, int], dict[int, tuple[int, ...]]],
    now: tuple[dict[int, int], dict[int, tuple[int, ...]]],
    written: bool,
    expected: dict[int, tuple[int, ...]],
) -> None:
    line = with_groups_after_programming(
        _line_of(*scan), _line_of(*sent), _line_of(*now), written=written
    )
    assert line.groups == expected
    assert decode_group_assignments(line.groups_raw) == expected
    assert {ecg.short_address: ecg.groups for ecg in line.ecgs if ecg.groups} == {
        sa: tuple(group for group, members in expected.items() if sa in members)
        for members in expected.values()
        for sa in members
    }


def test_only_ecgs_new_to_the_project_are_taken_over() -> None:
    project = _line_of({0: 0x111111, 1: 0x222222}, {1: (0, 1), 2: (5,)})
    scan = replace(
        # The first is gone, the second elsewhere, and two are new, one at a place taken.
        _line_of({0: 0x999999, 3: 0x222222, 5: 0x555555, 6: 0x666666}, {9: (5,)}),
        device_types_raw=encode_device_types_table(
            [[8] if sa in (5, 6) else [] for sa in range(64)]
        ),
    )
    line = with_new_ecgs(project, scan, project)
    assert {
        ecg.short_address: (ecg.long_address, ecg.device_types, ecg.groups)
        for ecg in line.ecgs
    } == {
        0: (0x111111, (8,), (1,)),
        1: (0x222222, (6,), (1,)),
        5: (0x555555, (8,), (2,)),
        6: (0x666666, (8,), ()),
    }
    assert line.groups_raw == project.groups_raw
    one = with_new_ecgs(project, scan, project, short_address=5)
    assert [ecg.short_address for ecg in one.ecgs] == [0, 1, 5]
    assert with_new_ecgs(project, scan, project, short_address=3) == with_new_ecgs(
        project, project, project
    )
    # One of them was in the project before.
    sent = _line_of({5: 0x555555}, {})
    line = with_new_ecgs(project, scan, sent)
    assert [ecg.short_address for ecg in line.ecgs if ecg.present] == [0, 1, 6]
