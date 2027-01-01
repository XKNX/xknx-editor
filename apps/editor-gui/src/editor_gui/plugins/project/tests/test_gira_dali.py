"""Tests for Gira DALI project parameter codec/sync and ConfigurePanel wiring."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from editor_gui.plugins.project.tests.gira_dali_support import (
    _configured_device,
    _fake_gira_device,
    _project_svc,
)
from editor_gui.plugins.project.ui import configure as configure_module
from editor_gui.plugins.project.ui.configure import ConfigurePanel
from editor_gui.widgets.parameter_jump import ParameterJump
from xknxeditor.app.gira_dali import (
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
from xknxeditor.app.plugins.project.tests.gira_dali_support import (
    _gateway_app,
)
from xknxeditor.dali.gira import (
    GiraDaliBusLine,
    encode_ibn_b64,
)
from xknxeditor.dali.gira_codecs import (
    encode_device_types_table,
    encode_group_assignments,
    encode_long_addresses,
)
from xknxeditor.dali.gira_model import (
    UNASSIGNED_LONG_ADDRESS,
    GiraCommissioningState,
    GiraProjectId,
)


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
    assert updated == (5, ())
    assert len(recorded) == 1
    assert recorded[0][1] == "raw"
    assert recorded[0][2] == "Sync Gira DALI"

    # Second sync is a no-op because project already matches bus.
    assert sync_bus_to_project(
        cast(Any, project_svc), device, bus, label="Sync Gira DALI"
    ) == (0, ())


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


def _shown_tabs(
    monkeypatch: pytest.MonkeyPatch, device: Any, opened: str, **renders: Any
) -> list[str]:
    """The tabs the device editor shows for ``device``; the one whose key is ``opened`` open."""
    tabs: list[str] = []

    def tab(label: str, *_args: Any) -> tuple[bool, bool]:
        tabs.append(label)
        return label.endswith(f"###{opened}"), False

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
        _parameter_jump=ParameterJump(),
        _ui_derived_tables=lambda _ui: (0, []),
        _render_dali=None,
        _render_siemens_dali=None,
        _render_abb_ibus=None,
        _render_carel=None,
        _render_griesser=None,
        _render_griesser_jax=None,
        _render_beg_dali=None,
        _render_gira_dali=None,
        _render_plugin_params=None,
        _integration_tabs=lambda _device: (),
    )
    for name, render in renders.items():
        setattr(panel, name, render)
    ConfigurePanel.render(cast(Any, panel))
    return tabs


def test_configure_panel_shows_gira_dali_tab_for_supported_apps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rendered: list[Any] = []
    device, _ = _fake_gira_device("M-0008_A-C031-21-ABCD")
    tabs = _shown_tabs(
        monkeypatch, device, "editor_tab_gira_dali", _render_gira_dali=rendered.append
    )
    assert rendered == [device]
    assert any("editor_tab_gira_dali" in t for t in tabs)


def test_configure_panel_shows_the_tabs_of_integrations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rendered: list[Any] = []
    device, _ = _fake_gira_device("M-0008_A-F010-10-83A8")
    tabs = _shown_tabs(
        monkeypatch,
        device,
        "editor_tab_integration_gira_x1",
        _integration_tabs=lambda shown: (
            [
                (
                    "Gira X1",
                    SimpleNamespace(name="gira_x1", render_device_tab=rendered.append),
                )
            ]
            if shown is device
            else []
        ),
    )
    assert "Gira X1###editor_tab_integration_gira_x1" in tabs
    assert rendered == [device]


def test_integration_tabs_come_after_plugin_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device, _ = _fake_gira_device("M-0008_A-F010-10-83A8")
    tabs = _shown_tabs(
        monkeypatch,
        device,
        "",
        _render_plugin_params=lambda _device: None,
        _has_plugin_tab=lambda _device: True,
        _plugin_tab_flags=lambda _device: 0,
        _integration_tabs=lambda _device: [
            ("ETSApp", SimpleNamespace(name="config_app_host"))
        ],
    )
    keys = [tab.split("###")[1] for tab in tabs]
    assert keys[-2:] == [
        "editor_tab_plugin_params",
        "editor_tab_integration_config_app_host",
    ]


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


def test_line_config_validation_sensor_rename_and_single_device_assign() -> None:
    from xknxeditor.app.gira_dali import (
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
        (1, "Mirror Spot", 6, 9),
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

    sd_tc = GiraConfiguredSingleDevice(1, "Mirror", 6, None, "R_SA_1")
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
    assert values["R_SA_1"] == "1"
    with pytest.raises(ValueError, match="always has a short address"):
        assign_single_device_sa(
            cast(Any, project_svc), device, 0, 1, None, label="Unassign"
        )
    assert values["R_SA_1"] == "1"
    assert len(recorded) == 3


def test_shared_edit_validation_and_single_device_kurzadresse_sync() -> None:
    from xknxeditor.app.gira_dali import read_line_config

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
        "R_SA_1": ("_Allg_S1_E1_Kurzadresse", "90101", None),
        "R_SA_2": ("_Allg_S1_E2_Kurzadresse", "90201", None),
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
            "R_SA_1": "1",  # SA 0
            "MD-1_M-4_MI-11_P-9_R-11": "Single 2",
            "MD-1_M-4_MI-11_P-274_R-426": "254",
            "R_SA_2": "2",  # SA 1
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
    values["R_SA_2"] = "64"
    with pytest.raises(ValueError, match="TW"):
        edit_ecg_groups(cast(Any, project_svc), device, 0, 1, (1,), label="Edit")

    # Group 17 already has 5 members -> adding a 6th is rejected; removing a member succeeds
    values["R_SA_1"] = "63"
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

    # Move & swap update the single devices atomically with IBN + ECG name
    values["R_SA_1"] = "1"  # Single 1 -> SA 0
    values["R_SA_2"] = "2"  # Single 2 -> SA 1
    recorded.clear()
    move_or_swap_project_ecg(cast(Any, project_svc), device, 0, 0, 5, label="Move")
    assert len(recorded) == 1
    assert values["R_SA_1"] == "6"  # SA 5 + 1
    assert values["R_EVG_5"] == "Mirror"

    # Swap SA 5 and SA 1 -> Single 1 becomes SA 1 ("2") and Single 2 becomes SA 5 ("6")
    move_or_swap_project_ecg(cast(Any, project_svc), device, 0, 5, 1, label="Swap")
    assert len(recorded) == 2
    assert values["R_SA_1"] == "2"
    assert values["R_SA_2"] == "6"
    cfg_after_swap = read_line_config(device, 0)
    assert [
        (sd.device_no, sd.short_address) for sd in cfg_after_swap.single_devices
    ] == [
        (1, 1),
        (2, 5),
    ]

    # Single 1 keeps its short address, as it always has one
    remove_project_ecg(cast(Any, project_svc), device, 0, 1, label="Remove")
    assert len(recorded) == 3
    assert values["R_SA_1"] == "2"
    assert values["R_SA_2"] == "6"


def test_real_project_service_persistence_and_undo(tmp_path: Path) -> None:
    from xknxeditor.app.gira_dali import (
        assign_single_device_sa,
        read_line_config,
    )
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.logger.service import LogService
    from xknxeditor.app.plugins.project.service import ProjectService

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
        assert assign_single_device_sa(proj, device, 0, 1, 9, label="Assign") == 1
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
