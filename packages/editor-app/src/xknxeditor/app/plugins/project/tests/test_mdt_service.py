"""MDT project operations without a local ETS project or a bus connection."""

from typing import Any

import pytest

from packages.vendor.tests.mdt_firmware_support import metadata_archive
from packages.vendor.tests.mdt_symbol_resources_support import symbol_archive
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.mdt_service_support import add_device
from xknxeditor.app.plugins.project.tests.mdt_service_support import project as project
from xknxeditor.vendor.mdt import encode_symbol
from xknxeditor.vendor.mdt.firmware import FirmwareInfo
from xknxeditor.vendor.mdt.layout import parameter_map
from xknxeditor.vendor.mdt.symbols import recovered_symbol_entries


def test_defaults_overrides_and_library_round_trip(project: ProjectService) -> None:
    node = add_device(project, "M-0083_A-0054-14-0D63")
    project.set_mdt_symbol(node, 0, "ff" * 4096)
    white = encode_symbol(b"\xff" * 4096)
    assert project.mdt_symbol_payload(node) == {0: white}
    project.import_mdt_default_library(node, symbol_archive())
    assert project.mdt_symbols(node)["default_libraries"] == [False]
    effective = project.mdt_symbol_payload(node, include_defaults=True)
    assert len(effective) == 20
    assert effective[0] == effective[1] == white
    archive = project.export_mdt_symbol_library(node)

    project.restore_mdt_symbol(node, 0)
    assert project.mdt_symbol_payload(node) == {0: encode_symbol(bytes(4096))}
    project.load_mdt_default_symbols(node)
    assert project.mdt_symbols(node)["symbols"] == []
    project.import_mdt_symbol_library(node, archive)
    assert project.mdt_symbol_payload(node) == effective
    assert project.undo()
    assert project.mdt_symbols(node)["symbols"] == []
    assert project.redo()
    assert project.mdt_symbol_payload(node) == effective


def test_unavailable_libraries_leave_overrides_intact(project: ProjectService) -> None:
    node = add_device(project, "M-0083_A-0054-14-0D63")
    with pytest.raises(ValueError, match="No custom symbols"):
        project.mdt_symbol_payload(node)
    project.set_mdt_symbol(node, 1, "00" * 4096)
    cursor = project.cursor
    with pytest.raises(ValueError, match="not attached"):
        project.mdt_symbol_payload(node, include_defaults=True)
    with pytest.raises(ValueError, match="not available"):
        project.restore_mdt_symbol(node, 1)
    with pytest.raises(ValueError, match="only one"):
        project.load_mdt_default_symbols(node, new_library=True)
    with pytest.raises(ValueError, match="not attached"):
        project.load_mdt_default_symbols(node)
    with pytest.raises(ValueError, match="Invalid symbol library"):
        project.import_mdt_symbol_library(node, b"bad")
    with pytest.raises(ValueError, match="No pixels"):
        project.export_mdt_symbol_library(node)
    assert project.cursor == cursor
    assert project.mdt_symbol_payload(node) == {1: encode_symbol(bytes(4096))}


def test_read_back_protects_reserved_slots_and_forgets_library_choice(
    project: ProjectService,
) -> None:
    node = add_device(project, "M-0083_A-008A-11-0000")
    project.set_mdt_symbol_library(node, True)
    target = project.prepare_mdt_symbol_read(node)
    symbols = dict.fromkeys(range(36), encode_symbol(bytes(4096)))
    with pytest.raises(ValueError, match="complete"):
        project.apply_mdt_symbol_read(target, {2: symbols[2]})
    assert project.apply_mdt_symbol_read(target, symbols) == 36
    view = project.mdt_symbols(node)
    assert view["new_library"] is None
    assert [s["editable"] for s in view["slot_info"][:3]] == [False, False, True]
    for slot in (0, 1, 36):
        with pytest.raises(ValueError, match="outside"):
            project.set_mdt_symbol(node, slot, None)
    with pytest.raises(ValueError, match="grayscale"):
        project.set_mdt_symbol(node, 2, "00")
    assert project.mdt_symbol_payload(node) == symbols
    assert project.undo()
    assert project.mdt_symbols(node)["new_library"] is True
    assert project.mdt_symbols(node)["symbols"] == []


def test_stale_read_preserves_edits(project: ProjectService) -> None:
    node = add_device(project, "M-0083_A-008A-11-0000")
    target = project.prepare_mdt_symbol_read(node)
    project.set_mdt_symbol(node, 2, "ff" * 4096)
    with pytest.raises(ValueError, match="changed"):
        project.apply_mdt_symbol_read(target, {})
    assert project.mdt_symbol_payload(node) == {2: encode_symbol(b"\xff" * 4096)}
    project.set_mdt_symbol(node, 2, None)
    assert project.mdt_symbols(node)["symbols"] == []


def test_recovery_requires_matching_complete_data(project: ProjectService) -> None:
    node = add_device(project, "M-0083_A-0054-14-0D63")
    profile = project.mdt_dca_profile(project.devices[0])
    assert profile is not None
    symbols = dict.fromkeys(range(20), encode_symbol(bytes(4096)))
    entries = recovered_symbol_entries(symbols, profile)
    with pytest.raises(ValueError, match="does not match"):
        project.recover_mdt_dca(node, {"M0083-A0041": entries})
    with pytest.raises(ValueError, match="Invalid recovered"):
        project.recover_mdt_dca(node, {profile.app_id: {**entries, "Lib": b"\x01"}})
    project.recover_mdt_dca(node, {profile.app_id: entries})
    assert project.mdt_symbol_payload(node) == symbols


def test_firmware_catalog_requires_open_project(project: ProjectService) -> None:
    bundled = project.mdt_firmware_catalog()
    project.import_mdt_firmware_catalog(metadata_archive(), "sample.zip")
    assert project.mdt_firmware_catalog().source == "sample.zip"
    project.close()
    with pytest.raises(ValueError, match="No project open"):
        project.import_mdt_firmware_catalog(metadata_archive(), "other.zip")
    assert project.mdt_firmware_catalog() == bundled


def test_layout_validates_function_and_undo_restores_page(
    project: ProjectService,
) -> None:
    app_id = "M-0083_A-018C-10-0000"
    # One vertical page, with a single named function available to its tiles.
    fields = {}
    for (param, ref), (field, _, orientation) in parameter_map().items():
        if orientation != "H":
            suffix = f"P-{param}_R-{max(1, ref)}"
            fields[suffix] = "Home" if field == "PageName" else "0"
    node = add_device(project, app_id, {2: {"P-1_R-1": "Light"}, 3: fields})
    before = project.mdt_layout(node)
    assert before["functions"] == [{"number": 1, "name": "Light"}]
    assert before["pages"][0]["tiles"] == ()
    tile = {"x": 10, "y": 20, "kind": 2, "function": 1}
    with pytest.raises(ValueError, match="not available"):
        project.set_mdt_layout(node, 1, "Room", "V", [{**tile, "function": 2}])
    with pytest.raises(ValueError, match="Orientation"):
        project.set_mdt_layout(node, 1, "Room", "X", [tile])
    project.set_mdt_layout(node, 1, "Room", "V", [tile])
    page = project.mdt_layout(node)["pages"][0]
    assert page["name"] == "Room"
    assert page["tiles"] == ({**tile, "transparency": 255, "color": 0},)
    assert project.undo()
    assert project.mdt_layout(node) == before


def test_removed_device_rejects_pending_reads(project: ProjectService) -> None:
    node = add_device(project, "M-0083_A-0054-14-0D63")
    firmware = project.prepare_mdt_firmware_read(node)
    symbols = project.prepare_mdt_symbol_read(node)
    assert project.undo()
    with pytest.raises(ValueError, match="not an MDT device"):
        project.apply_mdt_firmware_read(
            firmware, FirmwareInfo(131, "1.2.3", None, None, None)
        )
    with pytest.raises(ValueError, match="no MDT symbol configuration"):
        project.apply_mdt_symbol_read(symbols, {})
    assert project.redo()
    assert project.mdt_firmware(node)["installed_version"] is None
    assert project.mdt_symbols(node)["symbols"] == []


def test_loading_defaults_switches_the_active_library(project: ProjectService) -> None:
    app_id = "M-0083_A-008A-11-0000"
    node = add_device(project, app_id)
    archive = symbol_archive(app_id="M0083-A0041", application=app_id)
    project.import_mdt_default_library(node, archive)

    project.load_mdt_default_symbols(node, new_library=True)
    assert project.mdt_symbols(node)["new_library"] is True
    assert project.mdt_symbol_payload(node, include_defaults=True)[2] == encode_symbol(
        b"\xff" * 4096
    )
    project.load_mdt_default_symbols(node, new_library=False)
    assert project.mdt_symbols(node)["new_library"] is False
    assert project.mdt_symbol_payload(node, include_defaults=True)[2] == encode_symbol(
        bytes(4096)
    )


def _gts_status_device(
    project: ProjectService,
    app_id: str = "M-0083_A-018C-30-9DCB",
    *,
    device_choice: str = "2",
    orientation: str = "0",
    standby: str = "1",
    night: str = "1",
) -> int:
    from xknxeditor.vendor.mdt.layout import status_map

    page_fields = {}
    for (param, ref), (field, _, _ori) in parameter_map().items():
        suffix = f"P-{param}_R-{max(1, ref)}"
        page_fields[suffix] = "Home" if field == "PageName" else "0"
    top_params = {
        "P-646_R-1": device_choice,
        "P-28_R-128": orientation,
        "P-569_R-352": standby,
        "P-336_R-353": night,
        "P-570_R-408": "0",
        **{f"P-{param}_R-{ref}": "0" for param, ref in status_map()},
    }
    return add_device(
        project,
        app_id,
        {1: {"P-7_R-1": "Status 1"}, 2: {"P-1_R-1": "Light"}, 3: page_fields},
        top_params=top_params,
    )


def test_glass_touch_smart_4_inch_layout_and_recovery_refs(
    project: ProjectService,
) -> None:
    from xknxeditor.app.plugins.recover.mdt import (
        editable_parameter_refs,
        parameter_candidates,
    )

    node = _gts_status_device(project, "M-0083_A-018C-30-9DCB", device_choice="2")
    view = project.mdt_layout(node)
    assert view["width"] == 720
    assert view["height"] == 720
    assert [p["number"] for p in view["pages"]] == [-1, 0, 1]
    assert view["status_functions"] == [{"number": 1, "name": "Status 1"}]

    # Fits inside 4" display (720x720).
    project.set_mdt_layout(
        node, 1, "Room", "V", [{"x": 19, "y": 19, "kind": 2, "function": 1}]
    )
    assert len(project.mdt_layout(node)["pages"][2]["tiles"]) == 1

    # Outside 4" height (720) is rejected cleanly without touching project state.
    before = project.mdt_layout(node)
    cursor = project.cursor
    with pytest.raises(ValueError, match="outside the display"):
        project.set_mdt_layout(
            node, 1, "Room", "V", [{"x": 19, "y": 500, "kind": 2, "function": 1}]
        )
    assert project.cursor == cursor and project.mdt_layout(node) == before

    # Recovery helpers recognize 018C-30 as a layout device.
    device = project.find_device_by_node_id(node)
    assert device is not None and device.app is not None
    assert len(editable_parameter_refs(device.app)) > 200
    assert len(parameter_candidates(device.app)) == 3


def test_status_page_wrong_orientation_is_refused_and_broken_page_can_be_cleared(
    project: ProjectService,
) -> None:
    # 6" vertical device: Tile(10, 1200, 5) fits H but not V.
    node = _gts_status_device(
        project, "M-0083_A-018C-23-81D7", device_choice="0", orientation="0", night="1"
    )
    before = project.mdt_layout(node)
    cursor = project.cursor
    with pytest.raises(ValueError, match="orientation must match"):
        project.set_mdt_layout(
            node, 0, "", "H", [{"x": 10, "y": 1200, "kind": 5, "function": 1}]
        )
    assert project.cursor == cursor
    assert project.mdt_layout(node) == before

    # Even if a status page becomes out-of-bounds after switching orientation in Parameters,
    # mdt_layout() stays readable and set_mdt_layout() can clear or repair it.
    project.set_mdt_layout(
        node, 0, "", "V", [{"x": 19, "y": 1200, "kind": 6, "function": 1}]
    )
    device = project.find_device_by_node_id(node)
    assert device is not None and device.dynamic_ui is not None
    ori_ref = next(
        r for r in device.dynamic_ui.parameter_ref_ids() if r.endswith("_P-28_R-128")
    )
    project.edit_params(device, [(ori_ref, "1")])
    flipped = project.mdt_layout(node)
    assert flipped["orientation"] == "H"
    assert len(flipped["pages"][1]["tiles"]) == 1
    project.set_mdt_layout(node, 0, "", "H", [])
    assert project.mdt_layout(node)["orientation"] == "H"
    assert project.mdt_layout(node)["pages"][1]["tiles"] == ()


def test_set_mdt_layout_rejects_malformed_inputs(project: ProjectService) -> None:
    node = _gts_status_device(project, "M-0083_A-018C-30-9DCB", device_choice="2")
    project.set_mdt_layout(
        node, 1, "Living", "V", [{"x": 19, "y": 19, "kind": 2, "function": 1}]
    )
    before = project.mdt_layout(node)
    cursor = project.cursor
    bad_calls: list[tuple[Any, Any, Any, Any]] = [
        (False, "Living", "V", []),
        (1, None, "V", []),
        (1, 123, "V", []),
        (1, "Living", "V", {}),
        (1, "Living", "V", ""),
        (1, "Living", "V", ["not-a-tile"]),
        (1, "Living", "V", [{"x": 19, "y": 19}]),
        (1, "Living", "V", [{"x": True, "y": 19, "kind": 2}]),
    ]
    for page_number, name, orientation, tiles in bad_calls:
        with pytest.raises(ValueError):
            project.set_mdt_layout(node, page_number, name, orientation, tiles)
        assert project.cursor == cursor
        assert project.mdt_layout(node) == before
