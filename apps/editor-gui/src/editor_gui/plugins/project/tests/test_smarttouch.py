"""SmartTouch panels through the project service: each operation is one undo step that keeps
the navigation data blob in step with the parameters."""

import json
from dataclasses import replace

import pytest

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import ProjectService
from packages.vendor.tests.smarttouch_fixtures import S as SYNTHETIC
from packages.vendor.tests.smarttouch_fixtures import product, synthetic_xml
from xknxeditor.prod import Application, parse_application_xml
from xknxeditor.vendor.smarttouch import ROOT, SmartTouch, layout
from xknxeditor.vendor.smarttouch.blob import (
    BLOB_NAME,
    ProjectData,
    read_project_data,
    write_project_data,
)
from xknxeditor.vendor.smarttouch.project_data import project_data

APP_ID = "M-0007_A-6136-32-0000"
CONTROL = f"{APP_ID}_MD-1_M-1_MI-1"


def synthetic_app(app_id: str = APP_ID) -> Application:
    """The small synthetic SmartTouch application, under the application id ``app_id``."""
    manufacturer = app_id.split("_", 1)[0]
    xml = (
        synthetic_xml()
        .replace(SYNTHETIC.encode(), app_id.encode())
        .replace(b'RefId="M-00FA"', f'RefId="{manufacturer}"'.encode())
    )
    return parse_application_xml(xml, manufacturer)[0]


def project_with(tmp_path, monkeypatch, app: Application):
    proj = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "project.xknx")
    monkeypatch.setattr(proj, "_second_application_source", lambda _: None)
    monkeypatch.setattr(proj, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(proj, "_application_source", lambda *args: None)
    node_id = proj.add_device("P-1", "HP-1", "SmartTouch", app)
    assert node_id is not None
    return proj, node_id


@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, synthetic_app())
    yield proj, node_id
    proj.close()


def current(proj, node_id):
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device


def touch(proj, node_id) -> SmartTouch:
    device = current(proj, node_id)
    dyn = device.dynamic_ui
    active = dyn.active_parameter_ref_ids()
    return SmartTouch(device.app.program, dyn.get_parameter_ref, active.__contains__)


def blob(proj, node_id) -> bytes | None:
    return proj.device_binary_data(current(proj, node_id), BLOB_NAME)


def expected_blob(proj, node_id, previous: ProjectData | None = None) -> bytes:
    device = current(proj, node_id)
    data = project_data(
        touch(proj, node_id),
        device.dynamic_ui.get_parameter_ref,
        device.app.id,
        previous,
    )
    return write_project_data(data)


def values(proj, node_id) -> dict[str, str | None]:
    device = current(proj, node_id)
    return {r: device.get_param_value(r) for r in device.dynamic_ui.parameter_ref_ids()}


def latest_label(proj) -> str:
    return proj.history()[0].display_text


def test_detection(synthetic, tmp_path, monkeypatch):
    proj, node_id = synthetic
    assert proj.is_smarttouch(current(proj, node_id))
    assert not proj.is_smarttouch(None)
    (tmp_path / "other").mkdir()
    other, other_id = project_with(
        tmp_path / "other", monkeypatch, synthetic_app("M-00FA_A-6136-99-0000")
    )
    try:
        device = current(other, other_id)
        assert not other.is_smarttouch(device)
        with pytest.raises(ValueError, match="not a touch panel"):
            other.smarttouch(other_id)
        with pytest.raises(ValueError, match="not a touch panel"):
            other.smarttouch_add_main_homepage(other_id)
        # Set up by its parameters as a panel would be, it still gets no navigation data.
        edits = SmartTouch(
            device.app.program,
            device.dynamic_ui.get_parameter_ref,
            device.dynamic_ui.active_parameter_ref_ids().__contains__,
        ).add_main_homepage()
        other.edit_params(device, edits, mode="transfer")
        assert other.device_binary_data(current(other, other_id), BLOB_NAME) is None
    finally:
        other.close()


def test_no_navigation_data_before_the_main_homepage(synthetic):
    proj, node_id = synthetic
    assert proj.smarttouch(node_id)["has_main_homepage"] is False
    clock = layout(current(proj, node_id).app.program).named(4400, "Clock")[0]
    before = proj.cursor
    proj.edit_params(current(proj, node_id), [(clock, "1")], mode="edit")
    assert proj.cursor == before + 1
    assert current(proj, node_id).get_param_value(clock) == "1"
    assert blob(proj, node_id) is None


def test_set_up_is_one_step_with_its_navigation_data(synthetic):
    proj, node_id = synthetic
    before = proj.cursor
    assert proj.smarttouch_add_main_homepage(node_id) == ROOT
    assert proj.cursor == before + 1
    assert latest_label(proj).endswith(": Add main homepage")
    stored = blob(proj, node_id)
    assert stored is not None and stored == expected_blob(proj, node_id)
    assert [p.id for p in read_project_data(stored).start_pages] == [ROOT]
    assert proj.undo()
    assert blob(proj, node_id) is None
    assert proj.smarttouch(node_id)["has_main_homepage"] is False
    assert proj.redo()
    assert blob(proj, node_id) == stored
    assert proj.smarttouch(node_id)["has_main_homepage"] is True


def test_every_operation_is_one_step_and_undo_restores_parameters_and_blob(synthetic):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    # (history label, operation, whether the navigation data changes with it)
    steps = [
        ("Add homepage", lambda: proj.smarttouch_add_page(node_id), True),
        ("Add floor", lambda: proj.smarttouch_add_floor(node_id, "Ground"), True),
        (
            "Add room",
            lambda: proj.smarttouch_add_room(node_id, 3001, "Kitchen"),
            True,
        ),
        ("Add room page", lambda: proj.smarttouch_add_page(node_id, 10000), True),
        (
            "Add control",
            lambda: proj.smarttouch_add_control(node_id, ROOT, 1, 0),
            True,
        ),
        (
            "Add control",
            lambda: proj.smarttouch_add_control(node_id, ROOT, 9, 2, "Eve"),
            True,
        ),
        (
            "Rename Kitchen to Küche",
            lambda: proj.smarttouch_rename(node_id, 10000, "Küche"),
            True,
        ),
        ("Move Küche", lambda: proj.smarttouch_move(node_id, 10000, 0, ROOT), True),
        (
            "Move control Switch",
            lambda: proj.smarttouch_move_control(node_id, 1011, 4),
            True,
        ),
        (
            "Resize control Switch",
            lambda: proj.smarttouch_resize_control(node_id, 1011, 2),
            True,
        ),
        (
            "Add logic function",
            lambda: proj.smarttouch_add_logic_function(node_id),
            True,
        ),
        (
            "Enable fault and alarm messages",
            lambda: proj.smarttouch_set_alarms_enabled(node_id, True),
            False,
        ),
        (
            "Add fault or alarm message",
            lambda: proj.smarttouch_add_alarm(node_id),
            True,
        ),
        ("Delete Küche", lambda: proj.smarttouch_delete(node_id, 10000), True),
        (
            "Disable fault and alarm messages",
            lambda: proj.smarttouch_set_alarms_enabled(node_id, False),
            True,
        ),
    ]
    added: list[object] = []
    for label, step, navigation in steps:
        before = (proj.cursor, values(proj, node_id), blob(proj, node_id))
        added.append(step())
        assert proj.cursor == before[0] + 1, label
        assert latest_label(proj).endswith(f": {label}"), latest_label(proj)
        after = (values(proj, node_id), blob(proj, node_id))
        assert after[0] != before[1], label
        assert (after[1] != before[2]) is navigation, label
        assert after[1] == expected_blob(proj, node_id), label
        assert proj.undo()
        assert values(proj, node_id) == before[1], label
        assert blob(proj, node_id) == before[2], label
        assert proj.redo()
        assert (values(proj, node_id), blob(proj, node_id)) == after, label
    assert added[:6] == [10100, 3001, 10000, 10300, 1011, 1012]
    assert added[10] == 5100 and added[12] == 5201
    panel = proj.smarttouch(node_id)
    assert [p["id"] for p in panel["homepages"]] == [ROOT, 10100]
    assert panel["rooms"] == [] and panel["floors"][0]["rooms"] == []
    assert not panel["alarms_enabled"] and panel["alarms"] == []
    assert [c["position"] for c in panel["homepages"][0]["controls"]] == [4, 2]


def test_parameter_edits_keep_the_blob_in_step(synthetic):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0)
    stored = blob(proj, node_id)
    name = f"{CONTROL}_P-5_R-5"
    assert layout(current(proj, node_id).app.program).slot_of(name) is not None
    # An edit as the generic parameter view and MCP project_set_parameter make it.
    before = proj.cursor
    proj.edit_params(current(proj, node_id), [(name, "Lamp")], mode="edit")
    assert proj.cursor == before + 1
    assert blob(proj, node_id) != stored
    assert blob(proj, node_id) == expected_blob(proj, node_id)
    controls = read_project_data(blob(proj, node_id)).start_pages[0].controls
    assert controls is not None and controls[0].display_name == "Lamp"
    assert proj.undo()
    assert blob(proj, node_id) == stored
    # A parameter the panel's navigation data does not hold changes nothing there.
    clock = layout(current(proj, node_id).app.program).named(4400, "Clock")[0]
    proj.edit_params(current(proj, node_id), [(clock, "1")], mode="edit")
    assert blob(proj, node_id) == stored


def test_set_parameter_checks_the_panel_rules(synthetic):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0)
    proj.smarttouch_add_control(node_id, ROOT, 1, 1)
    low, size = f"{CONTROL}_P-9_R-9", f"{CONTROL}_P-8_R-8"
    for ref, value, message in (
        (f"{CONTROL}_P-2_R-2", "1", "kept by the configuration"),
        (low, "21", "minimum must not be above its maximum"),
        (size, "1", "overlaps"),
        (f"{CONTROL}_P-5_R-5", "x" * 37, "longer than 36"),
    ):
        before = (proj.cursor, values(proj, node_id), blob(proj, node_id))
        with pytest.raises(ValueError, match=message):
            proj.smarttouch_set_parameter(node_id, ref, value)
        assert (proj.cursor, values(proj, node_id), blob(proj, node_id)) == before
    before = proj.cursor
    proj.smarttouch_set_parameter(node_id, low, "15")
    assert proj.cursor == before + 1
    assert current(proj, node_id).get_param_value(low) == "15"
    assert blob(proj, node_id) == expected_blob(proj, node_id)


def test_invalid_operations_raise_and_change_nothing(synthetic):
    proj, node_id = synthetic
    with pytest.raises(ValueError, match="No page"):
        proj.smarttouch_add_control(node_id, ROOT, 1, 0)
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 4, 0)
    for operation, message in (
        (lambda: proj.smarttouch_add_main_homepage(node_id), "exists already"),
        (lambda: proj.smarttouch_add_control(node_id, ROOT, 1, 1), "overlaps"),
        (lambda: proj.smarttouch_add_control(node_id, ROOT, 4, 3), "does not fit"),
        (lambda: proj.smarttouch_add_control(node_id, ROOT, 99, 8), "Unknown control"),
        (lambda: proj.smarttouch_rename(node_id, ROOT, "x" * 37), "longer than 36"),
        (lambda: proj.smarttouch_rename(node_id, 4711, "x"), "No page, room"),
        (lambda: proj.smarttouch_delete(node_id, ROOT), "cannot be deleted"),
        (lambda: proj.smarttouch_move(node_id, ROOT, 1), "cannot be moved"),
        (lambda: proj.smarttouch_move_control(node_id, 1011, 15), "does not fit"),
        (lambda: proj.smarttouch_resize_control(node_id, 1011, 4), "cannot be 4"),
        (lambda: proj.smarttouch_add_alarm(node_id), "not enabled"),
        (lambda: proj.smarttouch_add_scene_actuator(node_id), "no channel 5300"),
    ):
        before = (proj.cursor, values(proj, node_id), blob(proj, node_id))
        with pytest.raises(ValueError, match=message):
            operation()
        assert (proj.cursor, values(proj, node_id), blob(proj, node_id)) == before
    # An operation that changes nothing is no step.
    before = proj.cursor
    proj.smarttouch_rename(node_id, ROOT, "Homepage")
    proj.smarttouch_set_alarms_enabled(node_id, False)
    assert proj.cursor == before


def test_navigation_only_state_is_kept_and_unreadable_data_rebuilt(
    synthetic, monkeypatch
):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_floor(node_id)
    data = read_project_data(blob(proj, node_id))
    expanded = replace(
        data,
        floors=(replace(data.floors[0], is_expanded=True),),
        panel_root_expanded=False,
    )
    proj.persist_device_blob(
        current(proj, node_id), BLOB_NAME, write_project_data(expanded)
    )
    proj.smarttouch_rename(node_id, 3001, "Upstairs")
    kept = read_project_data(blob(proj, node_id))
    assert kept.floors[0].is_expanded and not kept.panel_root_expanded
    assert blob(proj, node_id) == expected_blob(proj, node_id, expanded)

    warnings: list[str] = []
    monkeypatch.setattr(
        proj._log, "warning", lambda message, **_kw: warnings.append(message)
    )
    proj.persist_device_blob(current(proj, node_id), BLOB_NAME, b"not navigation data")
    proj.smarttouch_rename(node_id, 3001, "Attic")
    assert warnings == ["unreadable SmartTouch navigation data rebuilt"]
    assert blob(proj, node_id) == expected_blob(proj, node_id)


def test_panel_read(synthetic):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_room(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 4, 0, "Dimmer")
    panel = proj.smarttouch(node_id)
    json.dumps(panel)
    assert panel["has_main_homepage"] and panel["door_communication"]
    (control,) = panel["homepages"][0]["controls"]
    assert control == {
        "id": 1011,
        "page": ROOT,
        "slot": 1,
        "function_code": 4,
        "name": "Dimmer",
        "position": 0,
        "columns": 2,
        "rows": 1,
        "color_scheme": 0,
        "instance": CONTROL,
        "resize_columns": [2, 3],
        "sizes": [[2, 1], [3, 1]],
    }
    (room,) = panel["rooms"]
    assert (room["id"], room["parent"], room["name"]) == (10000, ROOT, "Room 1")
    assert [p["id"] for p in room["pages"]] == [10100]
    types = {t["function_code"]: t for t in panel["control_types"]}
    assert types[1]["column_choices"] == [1, 2] and types[1]["resizable"]
    assert types[4]["column_choices"] == [2, 3]
    assert types[9] == {
        "function_code": 9,
        "name": "Scene",
        "min_columns": 1,
        "min_rows": 2,
        "color_scheme": 4,
        "resizable": False,
        "column_choices": [1],
        "sizes": [],
        "extra_row": False,
        "max_page_columns": 0,
    }
    assert panel["limits"] | {
        "homepages": 0,
        "pages_per_room": 0,
        "rooms_per_floor": 0,
    } == {
        "columns": 4,
        "rows": 4,
        "pages": 4,
        "homepages": 0,
        "pages_per_room": 0,
        "rooms_per_floor": 0,
        "controls_per_page": 3,
        "controls": 0,
        "floors": 2,
        "rooms": 3,
        "alarms": 2,
        "logic_functions": 2,
        "scene_actuators": 0,
    }
    assert [t["id"] for t in panel["page_link_targets"]] == [
        ROOT,
        10100,
        4400,
        4300,
        4200,
    ]
    assert panel["page_link_targets"][1]["name"] == "Page 1"
    assert [g["number"] for g in panel["settings"]] == [4400, 4200]
    assert panel["orphans"] == []
    # The read is shared until the next change.
    assert proj.smarttouch(node_id) is panel
    proj.smarttouch_rename(node_id, 1011, "Light")
    assert proj.smarttouch(node_id)["homepages"][0]["controls"][0]["name"] == "Light"


# -- the real SmartTouch 7 application (optional local product file) -----------------------


@pytest.fixture
def smarttouch7(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, product())
    yield proj, node_id
    proj.close()


def test_real_panel_every_control_type_and_undo(smarttouch7):
    proj, node_id = smarttouch7
    proj.smarttouch_add_main_homepage(node_id)
    room = proj.smarttouch_add_room(node_id, name="Küche")
    pages = [ROOT, proj.smarttouch(node_id)["rooms"][0]["pages"][0]["id"]]
    pages.append(proj.smarttouch_add_page(node_id, room))
    places = {1: (0, 0), 2: (0, 1), 3: (0, 2), 4: (0, 4), 5: (1, 0), 6: (1, 1)}
    places |= {7: (1, 3), 8: (1, 4), 9: (2, 0), 10: (2, 1), 11: (2, 2)}
    places |= {12: (2, 5), 13: (2, 3)}
    objects = len(current(proj, node_id).com_objects)
    for function_code, (page, position) in places.items():
        proj.smarttouch_add_control(node_id, pages[page], function_code, position)
    assert len(current(proj, node_id).com_objects) > objects
    panel = proj.smarttouch(node_id)
    json.dumps(panel)
    controls = [
        c
        for p in (panel["homepages"][0], *panel["rooms"][0]["pages"])
        for c in p["controls"]
    ]
    assert sorted(c["function_code"] for c in controls) == list(range(1, 14))
    assert blob(proj, node_id) == expected_blob(proj, node_id)
    data = read_project_data(blob(proj, node_id))
    assert [p.id for p in data.start_pages] == [ROOT]
    assert [r.id for r in data.rooms] == [room]
    assert sum(len(p.controls or ()) for p in (*data.start_pages, *data.pages)) == 13
    # A group object of a control on a room page, linked to a group address.
    instance = panel["rooms"][0]["pages"][0]["controls"][0]["instance"]
    linked = next(
        co for co in current(proj, node_id).com_objects if co.id.startswith(instance)
    )
    group_address = proj.create_group_address("1/1/1")
    assert group_address is not None
    assert proj.link_com_object_to_ga(linked.db_id, group_address) is not None
    with_controls = (
        values(proj, node_id),
        blob(proj, node_id),
        {co.id for co in current(proj, node_id).com_objects},
    )
    proj.smarttouch_delete(node_id, room)
    assert [r["id"] for r in proj.smarttouch(node_id)["rooms"]] == []
    assert read_project_data(blob(proj, node_id)).rooms == ()
    assert linked.id not in {co.id for co in current(proj, node_id).com_objects}
    assert proj.undo()
    assert (
        values(proj, node_id),
        blob(proj, node_id),
        {co.id for co in current(proj, node_id).com_objects},
    ) == with_controls
    restored = next(
        co for co in current(proj, node_id).com_objects if co.id == linked.id
    )
    assert [
        a.group_address_id for a in proj.get_links_for_com_object(restored.db_id)
    ] == [group_address]


def test_real_panel_extra_row_must_fit(smarttouch7):
    proj, node_id = smarttouch7
    proj.smarttouch_add_main_homepage(node_id)
    rgbw = proj.smarttouch_add_control(node_id, ROOT, 5, 0)
    proj.smarttouch_add_control(node_id, ROOT, 1, 4)
    instance = proj.smarttouch(node_id)["homepages"][0]["controls"][0]["instance"]
    proj.smarttouch_set_parameter(node_id, f"{instance}_UP-235_R-279", "1")
    before = (proj.cursor, values(proj, node_id), blob(proj, node_id))
    with pytest.raises(ValueError, match="overlaps"):
        proj.smarttouch_set_parameter(node_id, f"{instance}_UP-238_R-283", "1")
    assert (proj.cursor, values(proj, node_id), blob(proj, node_id)) == before
    proj.smarttouch_move_control(node_id, 1012, 8)
    proj.smarttouch_set_parameter(node_id, f"{instance}_UP-238_R-283", "1")
    (control, _) = proj.smarttouch(node_id)["homepages"][0]["controls"]
    assert (control["id"], control["rows"]) == (rgbw, 2)
    assert blob(proj, node_id) == expected_blob(proj, node_id)


# -- regressions -----------------------------------------------------------------------------


def stored_values(proj, node_id) -> dict[str, str]:
    (row,) = (r for r in proj._svc.devices(proj._pid) if r.id == node_id)
    return {p.ref_id: p.value for p in row.parameters}


def stored_blob(proj, node_id) -> bytes | None:
    (row,) = (r for r in proj._svc.devices(proj._pid) if r.id == node_id)
    return next((bytes(r.data) for r in row.binary_data if r.name == BLOB_NAME), None)


def test_delete_sets_hidden_values_back_in_one_step(synthetic):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    logic = proj.smarttouch_add_logic_function(node_id)
    instance = proj.smarttouch(node_id)["logic_functions"][0]["instance"]
    fc, operation = f"{instance}_P-2_R-2", f"{instance}_P-5_R-5"
    proj.smarttouch_set_parameter(node_id, operation, "1")
    proj.smarttouch_set_parameter(node_id, fc, "2")
    before = (proj.cursor, values(proj, node_id), blob(proj, node_id))
    proj.smarttouch_delete(node_id, logic)
    assert proj.cursor == before[0] + 1
    assert stored_values(proj, node_id)[operation] == "0"
    assert blob(proj, node_id) == expected_blob(proj, node_id)
    assert proj.smarttouch_add_logic_function(node_id) == logic
    assert current(proj, node_id).get_param_value(operation) == "0"
    assert proj.undo() and proj.undo()
    assert (proj.cursor, values(proj, node_id), blob(proj, node_id)) == before
    assert stored_values(proj, node_id)[operation] == "1"


def test_set_parameter_not_stored_leaves_the_device_as_stored(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0)
    name = f"{CONTROL}_P-5_R-5"
    before = (proj.cursor, values(proj, node_id))

    def fail(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(proj._svc, "set_parameters", fail)
    with pytest.raises(RuntimeError, match="disk full"):
        proj.smarttouch_set_parameter(node_id, name, "Lamp")
    assert (proj.cursor, values(proj, node_id)) == before
    assert current(proj, node_id).get_param_value(name) == "Switch"


def test_script_changes_keep_the_blob_in_step(synthetic):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0)
    device = current(proj, node_id)
    active = proj.parameter_driven_com_objects(device)
    changes = device.change_param_values(
        [(f"{CONTROL}_P-5_R-5", "Script")], validate=False
    )
    proj.persist_script_changes(node_id, changes, "Script")
    stored = stored_blob(proj, node_id)
    assert stored == expected_blob(proj, node_id)
    controls = read_project_data(stored).start_pages[0].controls
    assert controls is not None and controls[0].display_name == "Script"
    proj.finish_script_changes(node_id, active)
    assert blob(proj, node_id) == stored


def test_calculated_values_keep_the_blob_in_step(synthetic):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0)
    device = current(proj, node_id)
    assert device.calculated_anew is not None
    active = device.active_parameter_driven_com_object_ref_ids()
    changes = device.change_param_values(
        [(f"{CONTROL}_P-5_R-5", "Calculated")], validate=False
    )
    cursor = proj.cursor
    device.calculated_anew(device, changes, active)
    proj.take_calculated_values()
    # Stored as a calculation stores its values: no undo step.
    assert proj.cursor == cursor
    stored = stored_blob(proj, node_id)
    assert stored == expected_blob(proj, node_id)
    controls = read_project_data(stored).start_pages[0].controls
    assert controls is not None and controls[0].display_name == "Calculated"


def test_application_update_makes_the_navigation_data_anew(tmp_path, monkeypatch):
    from xknxeditor.catalog.core.hardware import ProgramSummary

    new_id = "M-0007_A-6136-32-0001"
    old, new = synthetic_app(), synthetic_app(new_id)
    proj, node_id = project_with(tmp_path, monkeypatch, old)
    try:
        monkeypatch.setattr(
            proj,
            "_resolve_app",
            lambda program_ref, *_args: new if program_ref == "HP-2" else old,
        )
        monkeypatch.setattr(
            proj,
            "local_update_target",
            lambda _device: ProgramSummary(
                id="HP-2",
                hardware_id="H-1",
                application_id=new_id,
                application_name="SmartTouch test",
                application_number=1,
                application_version=2,
                registration_status="Registered",
            ),
        )
        monkeypatch.setattr(
            proj._catalog,
            "get_application",
            lambda app_id: new if app_id == new_id else None,
        )
        proj.smarttouch_add_main_homepage(node_id)
        proj.smarttouch_add_control(node_id, ROOT, 1, 0, "Lamp")
        data = read_project_data(blob(proj, node_id))
        folded = write_project_data(replace(data, panel_root_expanded=False))
        proj.persist_device_blob(current(proj, node_id), BLOB_NAME, folded)
        assert proj.update_application(current(proj, node_id)) is not None
        assert current(proj, node_id).app.id == new_id
        updated = blob(proj, node_id)
        assert updated is not None
        assert updated == expected_blob(proj, node_id, read_project_data(folded))
        data = read_project_data(updated)
        assert not data.panel_root_expanded
        controls = data.start_pages[0].controls
        assert controls is not None and controls[0].display_name == "Lamp"
        assert proj.undo()
        assert current(proj, node_id).app.id == APP_ID
        assert blob(proj, node_id) == folded
    finally:
        proj.close()


def test_panel_texts_follow_the_language_of_the_program(synthetic):
    from editor_gui.plugins.project.smarttouch import panel_dict

    proj, node_id = synthetic
    english = panel_dict(touch(proj, node_id))
    xml = (
        synthetic_xml()
        .replace(SYNTHETIC.encode(), APP_ID.encode())
        .replace(b'RefId="M-00FA"', b'RefId="M-0007"')
        .replace(b'Text="Settings 4400"', b'Text="Einstellungen 4400"')
        .replace(b'Text="Scene" Value="9" Id', b'Text="Szene" Value="9" Id')
    )
    german = parse_application_xml(xml, "M-0007")[0]
    panel = panel_dict(SmartTouch(german.program, lambda _r: None, lambda _r: True))
    names = {t["function_code"]: t["name"] for t in panel["control_types"]}
    assert names[9] == "Szene"
    assert {t["function_code"]: t["name"] for t in english["control_types"]}[
        9
    ] == "Scene"
    targets = {t["id"]: t["name"] for t in panel["page_link_targets"]}
    assert targets[4400] == "Einstellungen 4400"
    assert panel["settings"][0]["text"] == "Einstellungen 4400"
