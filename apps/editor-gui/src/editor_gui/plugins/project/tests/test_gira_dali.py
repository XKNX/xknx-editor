"""Tests for Gira DALI project parameter codec/sync, UI panel, and ConfigurePanel wiring."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from editor_gui.dali_lamps import LampNumbers
from editor_gui.gira_dali import (
    build_line_edits,
    device_type_label,
    edit_ecg_groups,
    edit_group_members,
    format_group_labels,
    move_or_swap_project_ecg,
    parse_group_list,
    read_ecg_names,
    read_group_names,
    read_project_line,
    read_sensor_names,
    remove_project_ecg,
    resolve_ecg_name_refs,
    resolve_ibn_refs,
    resolve_sensor_name_refs,
    save_ecg_name,
    sync_bus_to_project,
)
from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import configure as configure_module
from editor_gui.plugins.project.ui.configure import ConfigurePanel
from editor_gui.plugins.project.ui.gira_dali import (
    GiraDaliPanel,
    _confirm_message,
    _live_status_text,
    _merged_ecgs,
)
from xknxeditor.dali.gira import (
    MAX_CONTROL_DEVICES_PER_LINE,
    MAX_ECG_PER_LINE,
    UNUSED_TYPE_BYTE,
    GiraDaliBusLine,
    GiraEvgLiveState,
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
    GiraCommissioningState,
    GiraFunctionState,
    GiraProjectId,
)


def _fake_gira_device(
    app_id: str = "M-0008_A-C030-22-8D1A-O000A",
    *,
    line: int = 0,
    with_sensors: bool = True,
) -> tuple[Any, dict[str, str]]:
    prefix = f"_IBN_S{line + 1}_"
    param_names = {
        f"R_{line}_1": f"{prefix}Projekt ID",
        f"R_{line}_2": f"{prefix}Langadressen",
        f"R_{line}_3": f"{prefix}Gruppenzuordnungen",
        f"R_{line}_4": f"{prefix}Gerätetypen",
        f"R_{line}_5": f"{prefix}Gerätetypen Sub",
    }
    if with_sensors:
        param_names.update(
            {
                f"R_{line}_6": f"{prefix}Sensoren Langadressen",
                f"R_{line}_7": f"{prefix}Sensoren Instanztypen",
                f"R_{line}_8": f"{prefix}Sensoren Subinfo",
            }
        )
    # Include a non-top-level module ref that must be ignored by resolve_ibn_refs.
    param_names["M_R_99"] = f"{prefix}Langadressen"

    pid_raw = bytes([26, 10, 18, 12, 29, 49])
    la_raw = encode_long_addresses([0x0BB930] + [UNASSIGNED_LONG_ADDRESS] * 63)
    grp_raw = encode_group_assignments({1: (0,)})
    dt_raw = encode_device_types_table([[8]] + [[]] * 63)
    sub_raw = encode_device_types_table([[2]] + [[]] * 63)

    values: dict[str, str] = {
        f"R_{line}_1": encode_ibn_b64(pid_raw),
        f"R_{line}_2": encode_ibn_b64(la_raw),
        f"R_{line}_3": encode_ibn_b64(grp_raw),
        f"R_{line}_4": encode_ibn_b64(dt_raw),
        f"R_{line}_5": encode_ibn_b64(sub_raw),
        "M_R_99": encode_ibn_b64(b"\xff" * (MAX_ECG_PER_LINE * 3)),
    }
    if with_sensors:
        values[f"R_{line}_6"] = encode_ibn_b64(
            encode_long_addresses(
                [UNASSIGNED_LONG_ADDRESS] * MAX_CONTROL_DEVICES_PER_LINE
            )
        )
        values[f"R_{line}_7"] = encode_ibn_b64(
            bytes(
                [UNUSED_TYPE_BYTE]
                * (MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE)
            )
        )
        values[f"R_{line}_8"] = encode_ibn_b64(
            bytes(MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE * 2)
        )

    parameter_refs = {k: SimpleNamespace(ref_id=f"P_{k}") for k in param_names}
    parameters = {f"P_{k}": SimpleNamespace(name=v) for k, v in param_names.items()}
    ref_owner = {k: ("MD-1" if k == "M_R_99" else None) for k in param_names}

    indexer = SimpleNamespace(
        parameter_refs=parameter_refs,
        parameters=parameters,
        ref_owner=ref_owner,
        default_value=lambda _local: None,
    )
    dynamic_ui = SimpleNamespace(
        indexer=indexer,
        parameter_ref_ids=lambda: list(param_names.keys()),
        local_ref_id=lambda full: full,
        get_parameter_ref=lambda full: values.get(full),
    )
    device = SimpleNamespace(
        node_id=30,
        individual_address="1.1.30",
        name="DALI Gateway",
        app=SimpleNamespace(id=app_id),
        dynamic_ui=dynamic_ui,
        get_ui=lambda: [],
        get_visible_com_objects=lambda: [],
    )
    return device, values


def _project_svc(
    device: Any, values: dict[str, str]
) -> tuple[Any, list[tuple[list[tuple[str, str]], str, str | None]]]:
    recorded: list[tuple[list[tuple[str, str]], str, str | None]] = []

    def edit_params(
        _dev: Any,
        patch: list[tuple[str, str]],
        *,
        mode: str = "edit",
        label: str | None = None,
    ) -> dict[str, Any]:
        recorded.append((patch, mode, label))
        for k, v in patch:
            values[k] = v
        svc.revision += 1
        return {}

    svc = SimpleNamespace(
        generation=1,
        revision=1,
        dali_lamps=LampNumbers(),
        find_device_by_node_id=lambda nid: device if nid == 30 else None,
        edit_params=edit_params,
    )
    return svc, recorded


def test_resolve_and_read_project_line() -> None:
    device, _ = _fake_gira_device(line=0)
    refs = resolve_ibn_refs(device, 0)
    assert refs is not None
    assert refs.long_addresses == "R_0_2"
    assert resolve_ibn_refs(device, 1) is None  # no S2 params in fake

    proj = read_project_line(device, 0)
    assert proj is not None
    assert proj.project_id.timestamp_text == "2026-10-18 12:29:49"
    assert len(proj.ecgs) == 1
    assert proj.ecgs[0].long_address_hex == "0BB930"
    assert proj.ecgs[0].device_types == (8,)
    assert proj.ecgs[0].groups == (1,)
    assert device_type_label(proj.ecgs[0].device_types) == "DT8 Colour"


def test_sync_bus_to_project_writes_changed_ibn_params_once() -> None:
    device, values = _fake_gira_device(line=0)
    new_pid = bytes([26, 11, 5, 14, 0, 0])
    new_la = encode_long_addresses(
        [0x0BB930, 0x123456] + [UNASSIGNED_LONG_ADDRESS] * 62
    )
    new_grp = encode_group_assignments({1: (0,), 2: (1,)})
    new_dt = encode_device_types_table([[8], [6]] + [[]] * 62)
    new_sub = encode_device_types_table([[2], [0]] + [[]] * 62)

    bus = GiraDaliBusLine(
        line=0,
        object_index=11,
        commissioning=GiraCommissioningState(0, 0, 0, 0, b"\x00\x00\x00\x00"),
        project_id=GiraProjectId(new_pid),
        long_addresses_raw=new_la,
        groups_raw=new_grp,
        device_types_raw=new_dt,
        device_subinfo_raw=new_sub,
    )
    edits = build_line_edits(device, bus)
    assert len(edits) == 5

    project_svc, recorded = _project_svc(device, values)
    updated = sync_bus_to_project(
        cast(Any, project_svc), device, bus, label="Sync Gira DALI"
    )
    assert updated == 5
    assert len(recorded) == 1
    assert recorded[0][1] == "raw"
    assert recorded[0][2] == "Sync Gira DALI"

    # Second sync is a no-op because project already matches bus.
    assert (
        sync_bus_to_project(cast(Any, project_svc), device, bus, label="Sync Gira DALI")
        == 0
    )


def test_parse_group_list() -> None:
    assert parse_group_list("") == ()
    assert parse_group_list("   ") == ()
    assert parse_group_list("8, 1 8, 32") == (1, 8, 32)
    with pytest.raises(ValueError):
        parse_group_list("0")
    with pytest.raises(ValueError):
        parse_group_list("33")
    with pytest.raises(ValueError):
        parse_group_list("1, foo")


def test_offline_project_edits_persist_atomically() -> None:
    device, values = _fake_gira_device(line=0)
    project_svc, recorded = _project_svc(device, values)

    # Multi-group assignment is rejected unless enabled
    with pytest.raises(ValueError, match="multiple"):
        edit_ecg_groups(
            cast(Any, project_svc),
            device,
            0,
            0,
            (2, 5),
            update_project_id=False,
            label="Edit groups",
        )

    # Set groups for ECG 0 to (2, 5) with multi-group enabled
    updated = edit_ecg_groups(
        cast(Any, project_svc),
        device,
        0,
        0,
        (2, 5),
        allow_multiple_groups=True,
        update_project_id=False,
        label="Edit groups",
    )
    assert updated.ecgs[0].groups == (2, 5)
    assert len(recorded) == 1
    assert recorded[0][1] == "raw"
    assert recorded[0][2] == "Edit groups"

    # Replace group 8 members with ECG 0
    updated2 = edit_group_members(
        cast(Any, project_svc),
        device,
        0,
        8,
        (0,),
        allow_multiple_groups=True,
        update_project_id=True,
        label="Edit group 8",
    )
    assert updated2.groups[8] == (0,)
    assert len(recorded) == 2
    assert any(ref == "R_0_1" for ref, _ in recorded[1][0])

    # Move ECG from SA 0 to SA 5
    moved = move_or_swap_project_ecg(
        cast(Any, project_svc),
        device,
        0,
        0,
        5,
        label="Move ECG",
    )
    assert [e.short_address for e in moved.ecgs] == [5]
    assert moved.ecgs[0].long_address_hex == "0BB930"
    assert moved.ecgs[0].groups == (2, 5, 8)

    # Remove ECG 5
    removed = remove_project_ecg(
        cast(Any, project_svc),
        device,
        0,
        5,
        label="Remove ECG",
    )
    assert removed.ecgs == ()


class _PanelFakeProgrammer:
    def __init__(self) -> None:
        odx = 11
        self.writes: list[tuple[int, int, bytes]] = []
        self.funcs: list[bytes] = []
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
                    [UNASSIGNED_LONG_ADDRESS] * MAX_CONTROL_DEVICES_PER_LINE
                ),
                3,
            ),
            (odx, PID_CONTROL_DEVICE_INSTANCE_TYPES): (
                bytes(
                    [UNUSED_TYPE_BYTE]
                    * (MAX_CONTROL_DEVICES_PER_LINE * MAX_INSTANCES_PER_CONTROL_DEVICE)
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
        self._last_func = 0
        self._last_cmd = b""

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
        payload, size = self._tables[(object_index, property_id)]
        begin = (start_index - 1) * size
        return payload[begin : min(begin + count * size, len(payload))]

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
        self.writes.append((object_index, property_id, data))
        if property_id == PID_COMMISSIONING:
            cmd, arg1, arg2, state = data[0], data[1], data[2], data[3]
            if cmd == GiraCommissioningCommand.LOCK:
                next_state = bytes([cmd, 0, 0, 1 if state == 1 else 0])
            elif cmd == GiraCommissioningCommand.SEARCH_DALI_EVGS:
                next_state = bytes([cmd, 2, 1, GiraFunctionState.COMPLETE])
            elif cmd == GiraCommissioningCommand.SEARCH_DALI_CONTROL_DEVICES:
                next_state = bytes([cmd, 1, 1, GiraFunctionState.COMPLETE])
            else:
                next_state = bytes([cmd, arg1, arg2, GiraFunctionState.COMPLETE])
            self._tables[(object_index, PID_COMMISSIONING)] = (next_state, 4)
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
            self._last_func = data[0]
            self._last_cmd = data
            self.funcs.append(data)
            return bytes([data[0]])
        if self._last_func in (2, 80):
            return self._last_cmd
        if self._last_func == 14:
            return bytes([14, 1, 0x04, GiraFunctionState.COMPLETE])
        if self._last_func == 13:
            return bytes([13, 1, 200, GiraFunctionState.COMPLETE])
        if self._last_func == 16:
            return bytes([16, 1, 4000 >> 8, 4000 & 0xFF, GiraFunctionState.COMPLETE])
        if self._last_func == 18:
            return bytes([18, 1, 1, 10, 20, 30, 40, GiraFunctionState.COMPLETE])
        return b""


def test_gira_dali_panel_lifecycle() -> None:
    device, values = _fake_gira_device()
    project_svc, _recorded = _project_svc(device, values)
    runs: list[tuple[Any, Any, str, Callable[[], None], bool]] = []

    def runner(
        dev: Any, op: Any, text: str, ended: Callable[[], None], writes: bool
    ) -> None:
        runs.append((dev, op, text, ended, writes))

    panel = GiraDaliPanel(runner, cast(Any, project_svc))
    panel._scan_bus(device, 0)
    assert len(runs) == 1
    assert runs[0][2] == M.SIEMENS_DALI_SCAN_BUS
    assert runs[0][4] is False
    assert panel._state(device).busy == M.SIEMENS_DALI_SCAN_BUS
    runs[0][3]()  # ended callback clears busy state
    assert panel._state(device).busy == ""

    # Changing device.individual_address creates a fresh UI state entry (drops cached scan)
    panel._state(device).scans[0] = GiraDaliBusLine(
        line=0,
        object_index=11,
        commissioning=GiraCommissioningState(0, 0, 0, 0, b"\x00\x00\x00\x00"),
        project_id=GiraProjectId(bytes(6)),
        long_addresses_raw=b"",
        groups_raw=b"",
        device_types_raw=b"",
        device_subinfo_raw=b"",
    )
    assert 0 in panel._state(device).scans
    device.individual_address = "1.1.31"
    assert panel._state(device).scans == {}

    err_label, err_tone = _live_status_text(
        GiraEvgLiveState(
            line=0,
            short_address=0,
            status_flags=0,
            state_complete=True,
            state_error=True,
        )
    )
    assert (err_label, err_tone) == (M.LOAD_STATE_ERROR, "error")


async def test_gira_dali_panel_test_edit_and_commissioning() -> None:
    device, values = _fake_gira_device()
    project_svc, _recorded = _project_svc(device, values)
    programmer = _PanelFakeProgrammer()
    executed: list[tuple[str, bool]] = []

    def runner(
        dev: Any, op: Any, text: str, ended: Callable[[], None], writes: bool
    ) -> None:
        executed.append((text, writes))
        panel._pending_ops.append((op, ended))

    panel: Any = GiraDaliPanel(runner, cast(Any, project_svc))
    panel._pending_ops = []

    # Read colour temp (writes=False) and set colour temp (writes=True)
    panel._read_colour_temp(device, 0, 0)
    op, ended = panel._pending_ops.pop()
    await op(programmer)
    ended()
    assert panel._state(device).colour_temps[(0, 0)].kelvin == 4000

    panel._read_colour(device, 0, 0)
    op, ended = panel._pending_ops.pop()
    await op(programmer)
    ended()
    col = panel._state(device).colours[(0, 0)]
    assert (col.red, col.green, col.blue, col.white) == (10, 20, 30, 40)

    panel._set_colour_temp(device, 0, 0, 3500, 200)
    op, ended = panel._pending_ops.pop()
    await op(programmer)
    ended()

    panel._set_colour(device, 0, 0, (1, 2, 3, 4), 254)
    op, ended = panel._pending_ops.pop()
    await op(programmer)
    ended()
    assert [w for _t, w in executed] == [False, False, True, True]

    # Offline editing helpers & error handling
    proj = read_project_line(device, 0)
    assert proj is not None
    panel._apply_ecg_groups(device, proj, 0, "invalid")
    assert panel._state(device).error != ""
    panel._apply_ecg_groups(device, proj, 0, "1, 4")
    assert "multiple" in panel._state(device).error
    panel._state(device).allow_multi_groups = True
    panel._apply_ecg_groups(device, proj, 0, "1, 4")
    assert panel._state(device).error == ""
    assert read_project_line(device, 0).ecgs[0].groups == (1, 4)  # type: ignore[union-attr]

    proj2 = read_project_line(device, 0)
    assert proj2 is not None
    panel._move_or_swap_project_ecg(device, proj2, 0, 3)
    assert panel._state(device).selected_sa == 3
    proj3 = read_project_line(device, 0)
    assert proj3 is not None
    panel._remove_project_ecg(device, proj3, 3)
    assert read_project_line(device, 0).ecgs == ()  # type: ignore[union-attr]

    # Commissioning actions (all writes=True)
    for action in (
        "search_new",
        "search_full",
        "program_groups",
        "program_short_addresses",
        "delete_groups",
        "reset_evgs",
        "search_sensors_new",
        "search_sensors_full",
        "reset_sensors",
    ):
        if action in (
            "search_full",
            "program_groups",
            "program_short_addresses",
            "delete_groups",
            "reset_evgs",
            "search_sensors_full",
            "reset_sensors",
        ):
            assert _confirm_message(action)
        panel._run_commissioning_action(device, 0, action, proj2)
        op, ended = panel._pending_ops.pop()
        await op(programmer)
        ended()
        assert panel._state(device).scans[0].line == 0
        assert executed[-1][1] is True


def test_configure_panel_shows_gira_dali_tab_for_supported_apps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tabs: list[str] = []
    rendered: list[Any] = []
    device, _ = _fake_gira_device("M-0008_A-C031-21-ABCD")

    def tab(label: str, *_args: Any) -> tuple[bool, bool]:
        tabs.append(label)
        return label.endswith("###editor_tab_gira_dali"), False

    monkeypatch.setattr(configure_module, "begin_tab_bar", lambda _id: True)
    monkeypatch.setattr(configure_module.imgui, "begin_tab_item", tab)
    for name in ("separator", "end_tab_item", "end_tab_bar"):
        monkeypatch.setattr(configure_module.imgui, name, lambda: None)

    panel = SimpleNamespace(
        _current_device=lambda: device,
        _begin_details=lambda: None,
        _follow_project=lambda _window: None,
        _render_title_row=lambda _device: None,
        _joint_devices=lambda device: [device],
        _render_native_confirmation=lambda _device: None,
        _render_while_loading=lambda _device, _joint: False,
        _ready=lambda _device: True,
        _object_jump=None,
        _ui_derived_tables=lambda _ui: (0, []),
        _render_dali=None,
        _render_siemens_dali=None,
        _render_abb_ibus=None,
        _render_carel=None,
        _render_griesser=None,
        _render_gira_dali=rendered.append,
        _render_plugin_params=None,
    )
    ConfigurePanel.render(cast(Any, panel))
    assert rendered == [device]
    assert any("editor_tab_gira_dali" in t for t in tabs)


def test_gira_dali_ecg_sensor_and_group_names() -> None:
    device, values = _fake_gira_device(line=0)
    idx = device.dynamic_ui.indexer

    # Add line 0 & line 1 ECG name refs, a template *18 tag (must be ignored), sensor name ref,
    # and a group module def name ref.
    extra_params = {
        "R_EVG_0": ("_Allg_IBN Bezeichnung EVG", "90114", None),
        "R_EVG_5": ("_Allg_IBN Bezeichnung EVG", "90614", None),
        "R_EVG_0_TPL": ("_Allg_IBN Bezeichnung EVG", "90118", None),
        "R_EVG_S2_0": ("_Allg_IBN Bezeichnung EVG", "120114", None),
        "R_SENS_2": ("_IBN_Sensoren Bezeichnung", "410305", None),
        "MD-1_P-9_R-11": ("_K_A_Bezeichnung", None, "MD-1"),
    }
    for ref_id, (name, tag, owner) in extra_params.items():
        idx.parameter_refs[ref_id] = SimpleNamespace(ref_id=f"P_{ref_id}", tag=tag)
        idx.parameters[f"P_{ref_id}"] = SimpleNamespace(name=name)
        idx.ref_owner[ref_id] = owner

    values["R_EVG_0"] = "Bad E"
    values["R_EVG_5"] = "Electronic ballast"
    values["R_EVG_0_TPL"] = "Electronic ballast 1"
    values["R_EVG_S2_0"] = "Line 2 Spot"
    values["R_SENS_2"] = "Hallway Motion"
    values["MD-1_M-4_MI-1_P-9_R-11"] = "Diele"
    values["MD-1_M-4_MI-2_P-9_R-11"] = "Group"  # generic placeholder -> ignored
    values["MD-1_M-4_MI-3_P-9_R-11"] = "Single Light"  # A-7 == "1" -> not a group

    device.app = SimpleNamespace(
        id="M-0008_A-C030-22-8D1A-O000A",
        program=SimpleNamespace(
            module_defs=SimpleNamespace(
                module_def=[
                    SimpleNamespace(id="MD-1", name="ModuleDef_S1_GruppeGer\u00e4t")
                ]
            )
        ),
    )
    device.dynamic_ui.get_module_instances = lambda: [
        ("MD-1_M-4_MI-1", "MD-1"),
        ("MD-1_M-4_MI-2", "MD-1"),
        ("MD-1_M-4_MI-3", "MD-1"),
    ]
    device.dynamic_ui.get_module_instance_arguments = lambda: {
        "MD-1_M-4_MI-1": [("MD-1_A-3", "1"), ("MD-1_A-7", "0")],
        "MD-1_M-4_MI-2": [("MD-1_A-3", "2"), ("MD-1_A-7", "0")],
        "MD-1_M-4_MI-3": [("MD-1_A-3", "3"), ("MD-1_A-7", "1")],
    }

    assert resolve_ecg_name_refs(device, 0) == {0: "R_EVG_0", 5: "R_EVG_5"}
    assert resolve_ecg_name_refs(device, 1) == {0: "R_EVG_S2_0"}
    assert read_ecg_names(device, 0) == {0: "Bad E", 5: "Electronic ballast"}
    assert read_ecg_names(device, 1) == {0: "Line 2 Spot"}
    assert resolve_sensor_name_refs(device, 0) == {2: "R_SENS_2"}
    assert read_sensor_names(device, 0) == {2: "Hallway Motion"}
    assert read_group_names(device, 0) == {1: "Diele"}
    assert format_group_labels((1, 2), {1: "Diele"}) == "1 (Diele), 2"
    assert format_group_labels(()) == "-"

    project_svc, recorded = _project_svc(device, values)
    assert (
        save_ecg_name(cast(Any, project_svc), device, 0, 0, "Bad E", label="Rename")
        == 0
    )
    assert (
        save_ecg_name(cast(Any, project_svc), device, 0, 0, "Bad Ost", label="Rename")
        == 1
    )
    assert values["R_EVG_0"] == "Bad Ost"
    assert len(recorded) == 1
    assert recorded[0][1] == "raw"

    with pytest.raises(ValueError, match="maximum length"):
        save_ecg_name(cast(Any, project_svc), device, 0, 0, "x" * 41, label="Rename")
    with pytest.raises(ValueError, match="Short address"):
        save_ecg_name(cast(Any, project_svc), device, 0, 64, "Bad", label="Rename")

    # Moving SA 0 -> SA 5 atomically swaps the saved ECG names in the same edit_params call.
    moved = move_or_swap_project_ecg(
        cast(Any, project_svc), device, 0, 0, 5, label="Move ECG"
    )
    assert [e.short_address for e in moved.ecgs] == [5]
    assert values["R_EVG_5"] == "Bad Ost"
    assert values["R_EVG_0"] == "Electronic ballast"
    assert len(recorded) == 2

    # GiraDaliPanel _apply_ecg_name and _move_or_swap_project_ecg via ProjectService
    panel = GiraDaliPanel(lambda *_a: None, cast(Any, project_svc))
    panel._apply_ecg_name(device, 0, 5, "Bad West")
    assert values["R_EVG_5"] == "Bad West"
    assert panel._state(device).error == ""

    panel._apply_ecg_name(device, 0, 5, "y" * 50)
    assert "maximum length" in panel._state(device).error

    proj_now = read_project_line(device, 0)
    assert proj_now is not None
    panel._move_or_swap_project_ecg(device, proj_now, 5, 0)
    assert values["R_EVG_0"] == "Bad West"
    assert panel._state(device).selected_sa == 0
    assert panel._state(device).error == ""


def _configured_device() -> tuple[Any, dict[str, str]]:
    device, values = _fake_gira_device(line=0)
    idx = device.dynamic_ui.indexer

    extra_params = {
        "R_MODE": ("_Allg_S1_Adressierungsart", "90074", None),
        "R_COMPAT": ("_IBN_S1_Kompatibilitaetsmodus", "90021", None),
        "R_ADAPT": ("_IBN_S1_Helligkeit", "90023", None),
        "R_MULTI": ("_IBN_S1_Mehrfachzuordnung", "90025", None),
        "R_SC_EN": ("_Allg_S1_Szenen_A_Freigabe", "500000", None),
        "R_SC_CNT": ("_Allg_S1_Szenen_A_Anzahl Szenen", "500080", None),
        "R_SC1_NAME": ("_Allg_S1_Szenen_A_Bezeichnung", "500101", None),
        "R_SC1_NUM": ("_Allg_S1_Szenen_Sz1_Szenennummer", "500102", None),
        "R_SC2_NAME": ("_Allg_S1_Szenen_A_Bezeichnung", "500201", None),
        "R_SC2_NUM": ("_Allg_S1_Szenen_Sz2_Szenennummer", "500202", None),
        "R_SENS_1": ("_IBN_Sensoren Bezeichnung", "410205", None),
        "MD-1_P-9_R-11": ("_K_A_Bezeichnung", None, "MD-1"),
        "MD-1_P-277_R-429": ("_K_A_Gruppentyp", "90002", "MD-1"),
        "MD-1_P-274_R-426": ("_K_A_Ger\u00e4tetyp_mit DT8", None, "MD-1"),
        "MD-1_P-13_R-15": ("_K_A_Kurzadresse", None, "MD-1"),
    }
    for ref_id, (name, tag, owner) in extra_params.items():
        idx.parameter_refs[ref_id] = SimpleNamespace(ref_id=f"P_{ref_id}", tag=tag)
        idx.parameters[f"P_{ref_id}"] = SimpleNamespace(name=name)
        idx.ref_owner[ref_id] = owner

    values.update(
        {
            "R_MODE": "3",  # GROUPS_16_AND_DEVICES
            "R_COMPAT": "1",
            "R_ADAPT": "0",
            "R_MULTI": "1",
            "R_SC_EN": "1",
            "R_SC_CNT": "2",
            "R_SC1_NAME": "Verlassen",
            "R_SC1_NUM": "1",
            "R_SC2_NAME": "Nacht",
            "R_SC2_NUM": "12",
            "R_SENS_1": "Hallway",
            "MD-1_M-4_MI-1_P-9_R-11": "Bad",
            "MD-1_M-4_MI-1_P-277_R-429": "1",  # TW
            "MD-1_M-4_MI-2_P-9_R-11": "Accent",
            "MD-1_M-4_MI-2_P-277_R-429": "3",  # RGBW
            "MD-1_M-4_MI-10_P-9_R-11": "Mirror Spot",
            "MD-1_M-4_MI-10_P-274_R-426": "6",  # DT8 Tc
            "MD-1_M-4_MI-10_P-13_R-15": "0",  # Unassigned
            "MD-1_M-4_MI-11_P-9_R-11": "Step Light",
            "MD-1_M-4_MI-11_P-274_R-426": "254",  # Universal
            "MD-1_M-4_MI-11_P-13_R-15": "5",  # SA 4
        }
    )
    device.app = SimpleNamespace(
        id="M-0008_A-C030-22-8D1A-O000A",
        program=SimpleNamespace(
            module_defs=SimpleNamespace(
                module_def=[
                    SimpleNamespace(id="MD-1", name="ModuleDef_S1_GruppeGer\u00e4t")
                ]
            )
        ),
    )
    device.dynamic_ui.get_module_instances = lambda: [
        ("MD-1_M-4_MI-1", "MD-1"),
        ("MD-1_M-4_MI-2", "MD-1"),
        ("MD-1_M-4_MI-10", "MD-1"),
        ("MD-1_M-4_MI-11", "MD-1"),
    ]
    device.dynamic_ui.get_module_instance_arguments = lambda: {
        "MD-1_M-4_MI-1": [("MD-1_A-3", "1"), ("MD-1_A-7", "0")],
        "MD-1_M-4_MI-2": [("MD-1_A-3", "17"), ("MD-1_A-7", "0")],
        "MD-1_M-4_MI-10": [("MD-1_A-3", "1"), ("MD-1_A-7", "1")],
        "MD-1_M-4_MI-11": [("MD-1_A-3", "2"), ("MD-1_A-7", "1")],
    }

    return device, values


def test_line_config_validation_sensor_rename_and_single_device_assign() -> None:
    from editor_gui.gira_dali import (
        GiraAddressingMode,
        GiraConfiguredGroup,
        GiraConfiguredSingleDevice,
        GiraGroupScope,
        assign_single_device_sa,
        ecg_colour_capabilities,
        group_scope_label,
        instance_type_label,
        read_line_config,
        save_sensor_name,
        single_device_type_label,
        validate_group_assignment,
        validate_single_device_assignment,
    )
    from xknxeditor.dali.gira import GiraDaliEcg

    device, values = _configured_device()
    cfg = read_line_config(device, 0)
    assert cfg.addressing_mode == GiraAddressingMode.GROUPS_16_AND_DEVICES
    assert cfg.compatibility_mode is True
    assert cfg.adapt_brightness is False
    assert cfg.allow_multiple_groups is True
    assert [(g.group_no, g.name, g.scope) for g in cfg.groups] == [
        (1, "Bad", GiraGroupScope.TW),
        (17, "Accent", GiraGroupScope.RGBW),
    ]
    assert [
        (sd.device_no, sd.name, sd.device_type, sd.short_address)
        for sd in cfg.single_devices
    ] == [
        (1, "Mirror Spot", 6, None),
        (2, "Step Light", 254, 4),
    ]
    assert [(sc.slot, sc.scene_no, sc.name) for sc in cfg.scenes] == [
        (1, 1, "Verlassen"),
        (2, 12, "Nacht"),
    ]

    # DT8 capability decoding and labels
    assert device_type_label((8,), (0x02,)) == "DT8 Colour (Tc)"
    assert device_type_label((8,), (0x82,)) == "DT8 Colour (Tc, RGBW)"
    assert device_type_label((8,), (0x60,)) == "DT8 Colour (RGB)"
    assert group_scope_label(GiraGroupScope.TW) == "TW"
    assert single_device_type_label(6) == "DT8 Tc"
    assert instance_type_label(3) == "3 (Presence)"
    assert instance_type_label(99) == "99"

    ecg_tw = GiraDaliEcg(0, 0x0BB930, (8,), (0x02,), ())
    ecg_led = GiraDaliEcg(1, 0x0BB931, (6,), (0,), (1,))
    ecg_rgbw = GiraDaliEcg(2, 0x0BB932, (8,), (0x82,), ())
    assert ecg_colour_capabilities(ecg_tw) == (True, False, False)
    assert ecg_colour_capabilities(ecg_led) == (False, False, False)
    assert ecg_colour_capabilities(ecg_rgbw) == (True, True, True)

    grp_tw = GiraConfiguredGroup(1, "Bad", GiraGroupScope.TW)
    grp_hi = GiraConfiguredGroup(17, "Accent", GiraGroupScope.RGBW)
    assert validate_group_assignment(ecg_tw, 1, (), group_config=grp_tw) is None
    assert "TW" in (
        validate_group_assignment(ecg_led, 1, (), group_config=grp_tw) or ""
    )
    assert "multiple" in (
        validate_group_assignment(ecg_led, 2, (), allow_multiple_groups=False) or ""
    )
    assert validate_group_assignment(ecg_led, 2, (), allow_multiple_groups=True) is None
    assert "at most 5" in (
        validate_group_assignment(
            ecg_rgbw, 17, (10, 11, 12, 13, 14), group_config=grp_hi
        )
        or ""
    )
    assert "single-device" in (
        validate_group_assignment(
            ecg_tw, 1, (), group_config=grp_tw, single_device_sas=frozenset({0})
        )
        or ""
    )

    sd_tc = GiraConfiguredSingleDevice(1, "Mirror", 6, None, "MD-1_M-4_MI-10_P-13_R-15")
    assert validate_single_device_assignment(ecg_tw, sd_tc) is None
    assert "group" in (validate_single_device_assignment(ecg_led, sd_tc) or "")
    assert "DT8" in (
        validate_single_device_assignment(
            GiraDaliEcg(3, 0x0BB933, (6,), (0,), ()), sd_tc
        )
        or ""
    )

    project_svc, recorded = _project_svc(device, values)
    assert (
        save_sensor_name(cast(Any, project_svc), device, 0, 1, "Hallway", label="Ren")
        == 0
    )
    assert (
        save_sensor_name(
            cast(Any, project_svc), device, 0, 1, "Hallway PIR", label="Ren"
        )
        == 1
    )
    assert values["R_SENS_1"] == "Hallway PIR"
    with pytest.raises(ValueError, match="maximum length"):
        save_sensor_name(cast(Any, project_svc), device, 0, 1, "z" * 41, label="Ren")

    with pytest.raises(ValueError, match="group"):
        assign_single_device_sa(cast(Any, project_svc), device, 0, 1, 0, label="Assign")
    edit_ecg_groups(cast(Any, project_svc), device, 0, 0, (), label="Clear groups")
    assert (
        assign_single_device_sa(cast(Any, project_svc), device, 0, 1, 0, label="Assign")
        == 1
    )
    assert values["MD-1_M-4_MI-10_P-13_R-15"] == "1"
    with pytest.raises(ValueError, match="already assigned"):
        assign_single_device_sa(cast(Any, project_svc), device, 0, 1, 4, label="Assign")
    assert (
        assign_single_device_sa(
            cast(Any, project_svc), device, 0, 1, None, label="Unassign"
        )
        == 1
    )
    assert values["MD-1_M-4_MI-10_P-13_R-15"] == "0"
    assert len(recorded) == 4


async def test_gira_dali_panel_auto_blink_channel_tests_and_auto_sync() -> None:
    from editor_gui.gira_dali import (
        GiraConfiguredGroup,
        GiraGroupScope,
    )
    from editor_gui.plugins.project.ui.gira_dali import live_status_details
    from xknxeditor.dali.gira import (
        GiraChannelState,
        GiraChannelType,
        GiraColourType,
    )
    from xknxeditor.dali.gira_model import GiraEvgStatusFlag

    device, values = _fake_gira_device()
    # Add ECG 1 (LED, no TW) and configure Group 2 as Tunable White on device.
    values["R_0_2"] = encode_ibn_b64(
        encode_long_addresses([0x0BB930, 0x0BB931] + [UNASSIGNED_LONG_ADDRESS] * 62)
    )
    values["R_0_4"] = encode_ibn_b64(encode_device_types_table([[8], [6]] + [[]] * 62))
    values["R_0_5"] = encode_ibn_b64(encode_device_types_table([[2], [0]] + [[]] * 62))
    idx = device.dynamic_ui.indexer
    idx.parameter_refs["MD-1_P-9_R-11"] = SimpleNamespace(ref_id="P_GRP_NAME", tag=None)
    idx.parameters["P_GRP_NAME"] = SimpleNamespace(name="_K_A_Bezeichnung")
    idx.ref_owner["MD-1_P-9_R-11"] = "MD-1"
    idx.parameter_refs["MD-1_P-277_R-429"] = SimpleNamespace(
        ref_id="P_GRP_TYPE", tag="90002"
    )
    idx.parameters["P_GRP_TYPE"] = SimpleNamespace(name="_K_A_Gruppentyp")
    idx.ref_owner["MD-1_P-277_R-429"] = "MD-1"
    values["MD-1_M-4_MI-2_P-9_R-11"] = "TW Group"
    values["MD-1_M-4_MI-2_P-277_R-429"] = "1"  # TW
    device.app = SimpleNamespace(
        id="M-0008_A-C030-22-8D1A-O000A",
        program=SimpleNamespace(
            module_defs=SimpleNamespace(
                module_def=[
                    SimpleNamespace(id="MD-1", name="ModuleDef_S1_GruppeGer\u00e4t")
                ]
            )
        ),
    )
    device.dynamic_ui.get_module_instances = lambda: [("MD-1_M-4_MI-2", "MD-1")]
    device.dynamic_ui.get_module_instance_arguments = lambda: {
        "MD-1_M-4_MI-2": [("MD-1_A-3", "2"), ("MD-1_A-7", "0")],
    }

    project_svc, recorded = _project_svc(device, values)
    programmer = _PanelFakeProgrammer()
    pending_ops: list[tuple[Any, Callable[[], None], bool]] = []

    def runner(
        _dev: Any, op: Any, _text: str, ended: Callable[[], None], writes: bool
    ) -> None:
        pending_ops.append((op, ended, writes))

    panel = GiraDaliPanel(runner, cast(Any, project_svc))

    # Full 8-bit status details
    full_live = GiraEvgLiveState(
        line=0,
        short_address=0,
        status_flags=(
            GiraEvgStatusFlag.LAMP_ON
            | GiraEvgStatusFlag.LIMIT_ERROR
            | GiraEvgStatusFlag.FADE_RUNNING
            | GiraEvgStatusFlag.RESET_STATE
            | GiraEvgStatusFlag.POWER_CYCLE_SEEN
        ),
        state_complete=True,
        state_error=False,
        brightness=120,
    )
    details = live_status_details(full_live)
    for token in (
        S.GIRA_DALI_LAMP_ON,
        S.GIRA_DALI_FLAG_LIMIT_ERROR,
        S.GIRA_DALI_FLAG_FADE_RUNNING,
        S.GIRA_DALI_FLAG_RESET_STATE,
        S.GIRA_DALI_FLAG_POWER_CYCLE,
    ):
        assert token in details

    assert _confirm_message("search_new") == S.GIRA_DALI_CONFIRM_SEARCH_NEW

    # Auto-blink lifecycle: enable -> switch SA -> disable -> disconnect
    state = panel._state(device)
    state.auto_blink = True
    state.selected_sa = 0
    panel._sync_auto_blink(device, state, 0, can_bus=True, busy=False)
    assert len(pending_ops) == 1
    op, ended, writes = pending_ops.pop()
    assert writes is True
    await op(programmer)
    ended()
    assert state.blinking_sa == (0, 0)
    assert len(programmer.funcs) == 1  # start SA 0

    state.selected_sa = 2
    panel._sync_auto_blink(device, state, 0, can_bus=True, busy=False)
    op, ended, _w = pending_ops.pop()
    await op(programmer)
    ended()
    assert state.blinking_sa == (0, 2)
    assert len(programmer.funcs) == 3  # stop SA 0 + start SA 2

    state.auto_blink = False
    panel._sync_auto_blink(device, state, 0, can_bus=True, busy=False)
    op, ended, _w = pending_ops.pop()
    await op(programmer)
    ended()
    assert state.blinking_sa is None
    assert len(programmer.funcs) == 4  # stop SA 2

    # Disconnecting clears blinking_sa without issuing a bus op
    state.blinking_sa = (0, 2)
    panel._sync_auto_blink(device, state, 0, can_bus=False, busy=False)
    assert state.blinking_sa is None
    assert not pending_ops

    # Validated group assignment via panel helper
    proj = read_project_line(device, 0)
    assert proj is not None
    ecg_tw = proj.ecg_by_short_address(0)
    ecg_led = proj.ecg_by_short_address(1)
    assert ecg_tw is not None and ecg_led is not None
    panel._assign_ecg_to_group(
        device,
        proj,
        ecg_led,
        GiraConfiguredGroup(2, "TW Group", GiraGroupScope.TW),
        allow_multiple_groups=True,
    )
    assert "TW" in state.error
    assert not recorded

    panel._assign_ecg_to_group(
        device,
        proj,
        ecg_tw,
        GiraConfiguredGroup(2, "TW Group", GiraGroupScope.TW),
        allow_multiple_groups=True,
    )
    assert state.error == ""
    assert len(recorded) == 1
    assert state.needs_download is True

    # Commissioning program_groups queues pending_auto_sync, flushed on GUI thread
    proj_after = read_project_line(device, 0)
    assert proj_after is not None
    panel._run_commissioning_action(device, 0, "program_groups", proj_after)
    op, ended, _w = pending_ops.pop()
    await op(programmer)
    ended()
    assert state.pending_auto_sync is not None
    prev_edits = len(recorded)
    panel._flush_pending_auto_sync(device, state)
    assert state.pending_auto_sync is None
    assert len(recorded) == prev_edits + 1

    # RGB mode read/set colour
    panel._read_colour(device, 0, 0, colour_type=GiraColourType.RGB)
    op, ended, _w = pending_ops.pop()
    await op(programmer)
    ended()
    panel._set_colour(
        device, 0, 0, (10, 20, 30, 99), 200, colour_type=GiraColourType.RGB
    )
    op, ended, _w = pending_ops.pop()
    await op(programmer)
    ended()
    assert programmer.funcs[-1][2] == GiraColourType.RGB
    assert programmer.funcs[-1][6] == 0  # white forced to 0 for RGB

    # Channel brightness/CT/colour readbacks merge into channel_states
    panel._merge_channel_state(
        state,
        0,
        GiraChannelType.GROUP,
        1,
        GiraChannelState(
            line=0,
            channel_type=GiraChannelType.GROUP,
            channel_no=1,
            brightness=150,
            kelvin=None,
            colour=None,
            colour_type=None,
            complete=True,
            error=False,
        ),
    )
    panel._merge_channel_state(
        state,
        0,
        GiraChannelType.GROUP,
        1,
        GiraChannelState(
            line=0,
            channel_type=GiraChannelType.GROUP,
            channel_no=1,
            brightness=None,
            kelvin=3500,
            colour=None,
            colour_type=None,
            complete=True,
            error=False,
        ),
    )
    merged = state.channel_states[(0, GiraChannelType.GROUP, 1)]
    assert merged.brightness == 150
    assert merged.kelvin == 3500


def test_shared_edit_validation_and_single_device_kurzadresse_sync() -> None:
    from editor_gui.gira_dali import read_line_config

    device, values = _fake_gira_device(line=0)
    idx = device.dynamic_ui.indexer

    # Seed two ECGs: SA 0 (DT8 Tc, no groups), SA 1 (DT6 LED, no groups),
    # plus 5 ECGs SA 10..14 in group 17 (full high-group limit).
    addrs = [UNASSIGNED_LONG_ADDRESS] * 64
    addrs[0] = 0x0BB930
    addrs[1] = 0x0BB931
    for sa in range(10, 15):
        addrs[sa] = 0x0BB900 + sa
    dts: list[list[int]] = [[] for _ in range(64)]
    subs: list[list[int]] = [[] for _ in range(64)]
    dts[0], subs[0] = [8], [0x02]
    dts[1], subs[1] = [6], [0]
    for sa in range(10, 15):
        dts[sa], subs[sa] = [8], [0x82]
    values["R_0_2"] = encode_ibn_b64(encode_long_addresses(addrs))
    values["R_0_3"] = encode_ibn_b64(
        encode_group_assignments({17: (10, 11, 12, 13, 14)})
    )
    values["R_0_4"] = encode_ibn_b64(encode_device_types_table(dts))
    values["R_0_5"] = encode_ibn_b64(encode_device_types_table(subs))

    extra_params = {
        "R_MODE": ("_Allg_S1_Adressierungsart", "90074", None),
        "R_MULTI": ("_IBN_S1_Mehrfachzuordnung", "90025", None),
        "R_EVG_0": ("_Allg_IBN Bezeichnung EVG", "90114", None),
        "R_EVG_5": ("_Allg_IBN Bezeichnung EVG", "90614", None),
        "MD-1_P-9_R-11": ("_K_A_Bezeichnung", None, "MD-1"),
        "MD-1_P-277_R-429": ("_K_A_Gruppentyp", "90002", "MD-1"),
        "MD-1_P-274_R-426": ("_K_A_Gerätetyp_mit DT8", None, "MD-1"),
        "MD-1_P-13_R-15": ("_K_A_Kurzadresse", None, "MD-1"),
    }
    for ref_id, (name, tag, owner) in extra_params.items():
        idx.parameter_refs[ref_id] = SimpleNamespace(ref_id=f"P_{ref_id}", tag=tag)
        idx.parameters[f"P_{ref_id}"] = SimpleNamespace(name=name)
        idx.ref_owner[ref_id] = owner

    values.update(
        {
            "R_MODE": "3",  # GROUPS_16_AND_DEVICES
            "R_MULTI": "0",
            "R_EVG_0": "Mirror",
            "R_EVG_5": "Spot 5",
            "MD-1_M-4_MI-1_P-9_R-11": "TW Group",
            "MD-1_M-4_MI-1_P-277_R-429": "1",  # TW
            "MD-1_M-4_MI-2_P-9_R-11": "High Group",
            "MD-1_M-4_MI-2_P-277_R-429": "3",  # RGBW
            "MD-1_M-4_MI-10_P-9_R-11": "Single 1",
            "MD-1_M-4_MI-10_P-274_R-426": "6",  # DT8 Tc
            "MD-1_M-4_MI-10_P-13_R-15": "1",  # SA 0
            "MD-1_M-4_MI-11_P-9_R-11": "Single 2",
            "MD-1_M-4_MI-11_P-274_R-426": "254",
            "MD-1_M-4_MI-11_P-13_R-15": "2",  # SA 1
        }
    )
    device.app = SimpleNamespace(
        id="M-0008_A-C030-22-8D1A-O000A",
        program=SimpleNamespace(
            module_defs=SimpleNamespace(
                module_def=[SimpleNamespace(id="MD-1", name="ModuleDef_S1_GruppeGerät")]
            )
        ),
    )
    device.dynamic_ui.get_module_instances = lambda: [
        ("MD-1_M-4_MI-1", "MD-1"),
        ("MD-1_M-4_MI-2", "MD-1"),
        ("MD-1_M-4_MI-10", "MD-1"),
        ("MD-1_M-4_MI-11", "MD-1"),
    ]
    device.dynamic_ui.get_module_instance_arguments = lambda: {
        "MD-1_M-4_MI-1": [("MD-1_A-3", "1"), ("MD-1_A-7", "0")],
        "MD-1_M-4_MI-2": [("MD-1_A-3", "17"), ("MD-1_A-7", "0")],
        "MD-1_M-4_MI-10": [("MD-1_A-3", "1"), ("MD-1_A-7", "1")],
        "MD-1_M-4_MI-11": [("MD-1_A-3", "2"), ("MD-1_A-7", "1")],
    }
    project_svc, recorded = _project_svc(device, values)

    # Single-device exclusion enforced in edit_ecg_groups and edit_group_members
    with pytest.raises(ValueError, match="single-device"):
        edit_ecg_groups(cast(Any, project_svc), device, 0, 0, (1,), label="Edit")
    with pytest.raises(ValueError, match="single-device"):
        edit_group_members(cast(Any, project_svc), device, 0, 1, (0,), label="Edit")

    # Free SA 1 from Single 2, then verify DT8 scope rejection for DT6 LED in TW group
    values["MD-1_M-4_MI-11_P-13_R-15"] = "0"
    with pytest.raises(ValueError, match="TW"):
        edit_ecg_groups(cast(Any, project_svc), device, 0, 1, (1,), label="Edit")

    # Group 17 already has 5 members -> adding a 6th is rejected; removing a member succeeds
    values["MD-1_M-4_MI-10_P-13_R-15"] = "0"
    with pytest.raises(ValueError, match="at most 5"):
        edit_group_members(
            cast(Any, project_svc),
            device,
            0,
            17,
            (0, 10, 11, 12, 13, 14),
            label="Edit",
        )
    shrunk = edit_group_members(
        cast(Any, project_svc),
        device,
        0,
        17,
        (10, 11, 12, 13),
        label="Shrink",
    )
    assert shrunk.groups[17] == (10, 11, 12, 13)

    # Central mode blocks group edits
    values["R_MODE"] = "0"
    with pytest.raises(ValueError, match="Central"):
        edit_ecg_groups(cast(Any, project_svc), device, 0, 0, (1,), label="Edit")
    values["R_MODE"] = "3"

    # Move & swap update _K_A_Kurzadresse atomically with IBN + ECG name
    values["MD-1_M-4_MI-10_P-13_R-15"] = "1"  # Single 1 -> SA 0
    values["MD-1_M-4_MI-11_P-13_R-15"] = "2"  # Single 2 -> SA 1
    recorded.clear()
    move_or_swap_project_ecg(cast(Any, project_svc), device, 0, 0, 5, label="Move")
    assert len(recorded) == 1
    assert values["MD-1_M-4_MI-10_P-13_R-15"] == "6"  # SA 5 + 1
    assert values["R_EVG_5"] == "Mirror"

    # Swap SA 5 and SA 1 -> Single 1 becomes SA 1 ("2") and Single 2 becomes SA 5 ("6")
    move_or_swap_project_ecg(cast(Any, project_svc), device, 0, 5, 1, label="Swap")
    assert len(recorded) == 2
    assert values["MD-1_M-4_MI-10_P-13_R-15"] == "2"
    assert values["MD-1_M-4_MI-11_P-13_R-15"] == "6"
    cfg_after_swap = read_line_config(device, 0)
    assert [
        (sd.device_no, sd.short_address) for sd in cfg_after_swap.single_devices
    ] == [
        (1, 1),
        (2, 5),
    ]

    # Removing SA 1 clears Single 1's _K_A_Kurzadresse back to "0" in the same edit_params call
    remove_project_ecg(cast(Any, project_svc), device, 0, 1, label="Remove")
    assert len(recorded) == 3
    assert values["MD-1_M-4_MI-10_P-13_R-15"] == "0"
    assert values["MD-1_M-4_MI-11_P-13_R-15"] == "6"


async def test_merged_ecgs_meta_cache_and_end_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from editor_gui.plugins.project.ui import gira_dali as ui_mod
    from xknxeditor.dali.gira import GiraDaliEcg, GiraDaliProjectLine

    # _merged_ecgs keeps project_line authoritative over stale bus_scan while keeping bus-only ECGs
    bus_line = GiraDaliBusLine(
        line=0,
        object_index=11,
        commissioning=GiraCommissioningState(0, 0, 0, 0, b"\x00\x00\x00\x00"),
        project_id=GiraProjectId(bytes(6)),
        long_addresses_raw=encode_long_addresses(
            [0x0BB930, 0x0BB931] + [UNASSIGNED_LONG_ADDRESS] * 62
        ),
        groups_raw=encode_group_assignments({1: (0,), 2: (1,)}),
        device_types_raw=encode_device_types_table([[8], [6]] + [[]] * 62),
        device_subinfo_raw=encode_device_types_table([[2], [0]] + [[]] * 62),
        ecgs=(
            GiraDaliEcg(0, 0x0BB930, (8,), (2,), (1,)),
            GiraDaliEcg(1, 0x0BB931, (6,), (0,), (2,)),
        ),
    )
    proj_line = GiraDaliProjectLine(
        line=0,
        project_id=GiraProjectId(bytes(6)),
        long_addresses_raw=encode_long_addresses(
            [0x0BB930] + [UNASSIGNED_LONG_ADDRESS] * 63
        ),
        groups_raw=encode_group_assignments({3: (0,)}),
        device_types_raw=encode_device_types_table([[8]] + [[]] * 63),
        device_subinfo_raw=encode_device_types_table([[2]] + [[]] * 63),
        ecgs=(GiraDaliEcg(0, 0x0BB930, (8,), (2,), (3,)),),
    )
    merged = _merged_ecgs(bus_line, proj_line)
    assert [(e.short_address, e.groups) for e in merged] == [(0, (3,)), (1, (2,))]

    # Per-revision _load_line_meta caching
    device, values = _fake_gira_device(line=0)
    project_svc, _recorded = _project_svc(device, values)
    read_calls = [0]
    orig_read_project_line = ui_mod.read_project_line

    def counting_read(dev: Any, line: int = 0) -> Any:
        read_calls[0] += 1
        return orig_read_project_line(dev, line)

    monkeypatch.setattr(ui_mod, "read_project_line", counting_read)

    pending_ops: list[tuple[Any, Callable[[], None], bool]] = []

    def runner(
        _dev: Any, op: Any, _text: str, ended: Callable[[], None], writes: bool
    ) -> None:
        pending_ops.append((op, ended, writes))

    panel = GiraDaliPanel(runner, cast(Any, project_svc))
    state = panel._state(device)
    m1 = panel._load_line_meta(device, state, 0)
    m2 = panel._load_line_meta(device, state, 0)
    assert m1 is m2
    assert read_calls[0] == 1

    project_svc.revision = 2
    m3 = panel._load_line_meta(device, state, 0)
    assert m3 is not m1
    assert read_calls[0] == 2

    # end_frame stops auto-blink & auto-identify when tab did not render, and defers when busy
    programmer = _PanelFakeProgrammer()
    key = panel._key(device)
    state.auto_blink = True
    state.blinking_sa = (0, 0)
    state.auto_identify_sensor = True
    state.identifying_sensor_sa = (0, 2)

    # Tab rendered this frame -> keep blinking/identifying
    panel._rendered_keys.add(key)
    panel.end_frame(connected=True)
    assert not pending_ops
    assert state.blinking_sa == (0, 0)
    assert state.identifying_sensor_sa == (0, 2)

    # Next frame: not rendered, but busy -> clears auto_* flags and defers stop op
    state.busy = "Working"
    panel.end_frame(connected=True)
    assert not pending_ops
    assert state.auto_blink is False
    assert state.auto_identify_sensor is False
    assert state.blinking_sa == (0, 0)
    assert state.identifying_sensor_sa == (0, 2)

    # Next frame: idle and not rendered -> stops both blink & sensor identify in one op
    state.busy = ""
    panel.end_frame(connected=True)
    assert len(pending_ops) == 1
    assert state.blinking_sa is None
    assert state.identifying_sensor_sa is None
    op, ended, writes = pending_ops.pop()
    assert writes is True
    await op(programmer)
    ended()
    assert len(programmer.funcs) == 2
    assert programmer.funcs[0][0] == 2  # blink stop
    assert programmer.funcs[1][0] == 80  # sensor identify stop


def _gateway_app() -> Any:
    """A one-ECG gateway application with real parameters, to be edited in a real project."""
    from xknxeditor.prod.application import parse_application_xml

    app_id = "M-0008_A-C030-22-0000"
    pid_b64 = encode_ibn_b64(bytes([26, 10, 18, 12, 29, 49]))
    la_b64 = encode_ibn_b64(
        encode_long_addresses([0x0BB930] + [UNASSIGNED_LONG_ADDRESS] * 63)
    )
    grp_b64 = encode_ibn_b64(encode_group_assignments({}))
    dt_b64 = encode_ibn_b64(encode_device_types_table([[8]] + [[]] * 63))
    sub_b64 = encode_ibn_b64(encode_device_types_table([[2]] + [[]] * 63))

    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-0008">
      <ApplicationPrograms>
        <ApplicationProgram Id="{app_id}" Name="DALI Gateway Colour"
            ApplicationNumber="49200" ApplicationVersion="34"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0"
            LoadProcedureStyle="MergedProcedure" PeiType="0"
            DefaultLanguage="en-US" DynamicTableManagement="false"
            Linkable="false" MinEtsVersion="5.0">
          <Static>
            <Code><AbsoluteSegment Id="{app_id}_AS-0000" Address="0" Size="4"><Data>AAAAAA==</Data></AbsoluteSegment></Code>
            <ParameterTypes>
              <ParameterType Id="{app_id}_PT-Raw" Name="Raw"><TypeRawData MaxSize="640" /></ParameterType>
              <ParameterType Id="{app_id}_PT-Text" Name="Text"><TypeText SizeInBit="320" /></ParameterType>
              <ParameterType Id="{app_id}_PT-Num" Name="Num"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" /></ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{app_id}_P-1" Name="_IBN_S1_Projekt ID" Text="PID" Value="{pid_b64}" ParameterType="{app_id}_PT-Raw" />
              <Parameter Id="{app_id}_P-2" Name="_IBN_S1_Langadressen" Text="LA" Value="{la_b64}" ParameterType="{app_id}_PT-Raw" />
              <Parameter Id="{app_id}_P-3" Name="_IBN_S1_Gruppenzuordnungen" Text="GRP" Value="{grp_b64}" ParameterType="{app_id}_PT-Raw" />
              <Parameter Id="{app_id}_P-4" Name="_IBN_S1_Ger&#228;tetypen" Text="DT" Value="{dt_b64}" ParameterType="{app_id}_PT-Raw" />
              <Parameter Id="{app_id}_P-5" Name="_IBN_S1_Ger&#228;tetypen Sub" Text="SUB" Value="{sub_b64}" ParameterType="{app_id}_PT-Raw" />
              <Parameter Id="{app_id}_P-6" Name="_Allg_IBN Bezeichnung EVG" Text="EVG 0" Value="Mirror" ParameterType="{app_id}_PT-Text" />
              <Parameter Id="{app_id}_P-7" Name="_Allg_IBN Bezeichnung EVG" Text="EVG 5" Value="" ParameterType="{app_id}_PT-Text" />
              <Parameter Id="{app_id}_P-8" Name="_Allg_S1_Adressierungsart" Text="Mode" Value="3" ParameterType="{app_id}_PT-Num" />
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{app_id}_P-1_R-1" RefId="{app_id}_P-1" />
              <ParameterRef Id="{app_id}_P-2_R-2" RefId="{app_id}_P-2" />
              <ParameterRef Id="{app_id}_P-3_R-3" RefId="{app_id}_P-3" />
              <ParameterRef Id="{app_id}_P-4_R-4" RefId="{app_id}_P-4" />
              <ParameterRef Id="{app_id}_P-5_R-5" RefId="{app_id}_P-5" />
              <ParameterRef Id="{app_id}_P-6_R-6" RefId="{app_id}_P-6" Tag="90114" />
              <ParameterRef Id="{app_id}_P-7_R-7" RefId="{app_id}_P-7" Tag="90614" />
              <ParameterRef Id="{app_id}_P-8_R-8" RefId="{app_id}_P-8" Tag="90074" />
            </ParameterRefs>
          </Static>
          <ModuleDefs>
            <ModuleDef Id="{app_id}_MD-1" Name="ModuleDef_S1_GruppeGer&#228;t">
              <Arguments>
                <Argument Id="{app_id}_MD-1_A-3" Name="CHANNEL_NO" />
                <Argument Id="{app_id}_MD-1_A-7" Name="IS_SINGLE" />
              </Arguments>
              <Static>
                <Parameters>
                  <Parameter Id="{app_id}_MD-1_P-9" Name="_K_A_Bezeichnung" Text="Name" Value="Channel" ParameterType="{app_id}_PT-Text" />
                  <Parameter Id="{app_id}_MD-1_P-274" Name="_K_A_Ger&#228;tetyp_mit DT8" Text="Type" Value="6" ParameterType="{app_id}_PT-Num" />
                  <Parameter Id="{app_id}_MD-1_P-13" Name="_K_A_Kurzadresse" Text="SA" Value="0" ParameterType="{app_id}_PT-Num" />
                </Parameters>
                <ParameterRefs>
                  <ParameterRef Id="{app_id}_MD-1_P-9_R-11" RefId="{app_id}_MD-1_P-9" />
                  <ParameterRef Id="{app_id}_MD-1_P-274_R-426" RefId="{app_id}_MD-1_P-274" />
                  <ParameterRef Id="{app_id}_MD-1_P-13_R-15" RefId="{app_id}_MD-1_P-13" />
                </ParameterRefs>
              </Static>
              <Dynamic>
                <ParameterBlock Id="{app_id}_MD-1_PB-1" Text="Single">
                  <ParameterRefRef RefId="{app_id}_MD-1_P-9_R-11" />
                  <ParameterRefRef RefId="{app_id}_MD-1_P-274_R-426" />
                  <ParameterRefRef RefId="{app_id}_MD-1_P-13_R-15" />
                </ParameterBlock>
              </Dynamic>
            </ModuleDef>
          </ModuleDefs>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{app_id}_PB-1" Text="General">
                <ParameterRefRef RefId="{app_id}_P-1_R-1" />
                <ParameterRefRef RefId="{app_id}_P-2_R-2" />
                <ParameterRefRef RefId="{app_id}_P-3_R-3" />
                <ParameterRefRef RefId="{app_id}_P-4_R-4" />
                <ParameterRefRef RefId="{app_id}_P-5_R-5" />
                <ParameterRefRef RefId="{app_id}_P-6_R-6" />
                <ParameterRefRef RefId="{app_id}_P-7_R-7" />
                <ParameterRefRef RefId="{app_id}_P-8_R-8" />
              </ParameterBlock>
              <Module Id="{app_id}_MD-1_M-1" RefId="{app_id}_MD-1">
                <NumericArg RefId="{app_id}_MD-1_A-3" Value="1" />
                <NumericArg RefId="{app_id}_MD-1_A-7" Value="1" />
              </Module>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>""".encode()

    return parse_application_xml(xml, "M-0008")[0]


def test_real_project_service_persistence_and_undo(tmp_path: Path) -> None:
    from editor_gui.gira_dali import (
        assign_single_device_sa,
        read_line_config,
    )
    from editor_gui.plugins.base import Logger
    from editor_gui.plugins.catalog.service import CatalogService
    from editor_gui.plugins.logger.service import LogService
    from editor_gui.plugins.project.service import ProjectService

    app = _gateway_app()
    app_id = app.id
    cat_path = tmp_path / "catalog.xknxcatalog"
    proj_path = tmp_path / "gira.xknx"
    cat = CatalogService(cat_path)
    proj = ProjectService(cat)
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(proj_path)
    try:
        assert proj.add_device(
            "M-0008_H-C030-1_P-1", "M-0008_H-C030-1_HP-C030-22-0000", "Gira GW", app
        )
        (device,) = proj.devices

        # Assign SA 0 to Single Device 1, then move SA 0 -> SA 5 atomically
        assert assign_single_device_sa(proj, device, 0, 1, 0, label="Assign") == 1
        cur = proj.find_device_by_node_id(device.node_id)
        assert cur is not None
        assert read_line_config(cur, 0).single_devices[0].short_address == 0

        move_or_swap_project_ecg(proj, cur, 0, 0, 5, label="Move SA 0->5")
        cur = proj.find_device_by_node_id(device.node_id)
        assert cur is not None
        moved_line = read_project_line(cur, 0)
        assert moved_line is not None
        assert [e.short_address for e in moved_line.ecgs] == [5]
        assert read_ecg_names(cur, 0).get(5) == "Mirror"
        assert read_line_config(cur, 0).single_devices[0].short_address == 5

        # Single undo reverts IBN table, ECG name, and single-device Kurzadresse together
        assert proj.undo() is True
        reverted_dev = proj.find_device_by_node_id(device.node_id)
        assert reverted_dev is not None
        reverted_line = read_project_line(reverted_dev, 0)
        assert reverted_line is not None
        assert [e.short_address for e in reverted_line.ecgs] == [0]
        assert read_ecg_names(reverted_dev, 0).get(0) == "Mirror"
        assert read_line_config(reverted_dev, 0).single_devices[0].short_address == 0

        # Redo, close, and reopen in a fresh ProjectService to verify SQLite persistence
        assert proj.redo() is True
    finally:
        proj.close()

    class _TestCatalog(CatalogService):
        def get_program_application_id(self, hardware_program_id: str) -> str | None:
            if hardware_program_id == "M-0008_H-C030-1_HP-C030-22-0000":
                return app_id
            return super().get_program_application_id(hardware_program_id)

        def get_application(self, application_id: str) -> Any:
            if application_id == app_id:
                return app
            return super().get_application(application_id)

    proj2 = ProjectService(_TestCatalog(cat_path))
    proj2.set_logger(Logger(LogService(), "project"))
    proj2.open(proj_path)
    try:
        (reloaded,) = proj2.devices
        reloaded_line = read_project_line(reloaded, 0)
        assert reloaded_line is not None
        assert [e.short_address for e in reloaded_line.ecgs] == [5]
        assert read_ecg_names(reloaded, 0).get(5) == "Mirror"
        assert read_line_config(reloaded, 0).single_devices[0].short_address == 5
    finally:
        proj2.close()
