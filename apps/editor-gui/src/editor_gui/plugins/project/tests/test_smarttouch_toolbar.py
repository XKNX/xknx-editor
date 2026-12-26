"""The toolbar of a SmartTouch panel through the project service: project files, the image
file, clear all, repair, copy and paste, favourite controls and the building structure, each
one undo step."""

from dataclasses import replace
from unittest.mock import patch

import pytest

from editor_gui.plugins.project.messages import S
from editor_gui.plugins.project.smarttouch import Live, link_fits, touch_of
from editor_gui.plugins.project.tests.test_smarttouch import (
    APP_ID,
    blob,
    current,
    expected_blob,
    latest_label,
    project_with,
    stored_values,
    synthetic_app,
    values,
)
from editor_gui.plugins.project.tests.test_smarttouch_genuine import SOURCE
from packages.vendor.tests.smarttouch_fixtures import (
    PRODUCT,
    fixture_path,
    product,
    synthetic_xml,
)
from packages.vendor.tests.smarttouch_fixtures import S as SYNTHETIC
from xknxeditor.download.image import build_image, with_second_program
from xknxeditor.prod import Application, load, parse_application_xml
from xknxeditor.vendor.smarttouch import (
    ROOT,
    SmartTouchError,
    image_resources,
    layout,
    load_properties,
    pid_file,
    read_stpl,
    write_stpl,
)
from xknxeditor.vendor.smarttouch.blob import Connector, ProjectData, read_project_data

CONTROL = f"{APP_ID}_MD-1"
APP_OBJECT = f"{APP_ID}_O-1_R-1"


def _object(object_id: str) -> str:
    return (
        f'<ComObject Id="{object_id}" Name="O" Text="O" Number="1" FunctionText="f" '
        'ObjectSize="1 Bit" DatapointType="DPST-1-1" ReadFlag="Disabled" '
        'WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled" '
        'UpdateFlag="Disabled" ReadOnInitFlag="Disabled" />'
    )


def objects_xml() -> str:
    """The synthetic application with a group object of its own (in the system settings)
    and one of each switch control."""
    xml = synthetic_xml().decode().replace(SYNTHETIC, APP_ID)
    xml = xml.replace('RefId="M-00FA"', 'RefId="M-0007"')
    end = xml.index("</ParameterRefs>") + len("</ParameterRefs>")
    xml = (
        xml[:end]
        + f"<ComObjectTable>{_object(f'{APP_ID}_O-1')}</ComObjectTable><ComObjectRefs>"
        f'<ComObjectRef Id="{APP_OBJECT}" RefId="{APP_ID}_O-1" /></ComObjectRefs>'
        + xml[end:]
    )
    start = xml.index(f'<ModuleDef Id="{CONTROL}"')
    end = xml.index("</ParameterRefs>", start) + len("</ParameterRefs>")
    xml = (
        xml[:end]
        + f"<ComObjects>{_object(f'{CONTROL}_O-2')}</ComObjects><ComObjectRefs>"
        f'<ComObjectRef Id="{CONTROL}_O-2_R-3" RefId="{CONTROL}_O-2" /></ComObjectRefs>'
        + xml[end:]
    )
    dynamic = xml.index("<Dynamic>", start)
    switch = xml.index('<when test="1">', dynamic) + len('<when test="1">')
    xml = xml[:switch] + f'<ComObjectRefRef RefId="{CONTROL}_O-2_R-3" />' + xml[switch:]
    settings = xml.index('Text="Settings 4400"')
    block = xml.index('Text="Settings">', settings) + len('Text="Settings">')
    xml = xml[:block] + f'<ComObjectRefRef RefId="{APP_OBJECT}" />' + xml[block:]
    return xml


def objects_app() -> Application:
    return parse_application_xml(objects_xml().encode(), "M-0007")[0]


@pytest.fixture
def synthetic(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, synthetic_app())
    yield proj, node_id
    proj.close()


@pytest.fixture
def with_objects(tmp_path, monkeypatch):
    app = objects_app()
    proj, node_id = project_with(tmp_path, monkeypatch, app)
    other = proj.add_device("P-1", "HP-1", "SmartTouch", app)
    assert other is not None
    yield proj, node_id, other
    proj.close()


def panel_of(proj, node_id) -> dict:
    """The panel's structure as names and positions, without ids."""
    panel = proj.smarttouch(node_id)

    def page(p):
        return (
            p["name"],
            [(c["name"], c["position"], c["columns"]) for c in p["controls"]],
        )

    def room(r):
        return (r["name"], [page(p) for p in r["pages"]])

    return {
        "homepages": [page(p) for p in panel["homepages"]],
        "rooms": [room(r) for r in panel["rooms"]],
        "floors": [(f["name"], [room(r) for r in f["rooms"]]) for f in panel["floors"]],
        "logic": [f["name"] for f in panel["logic_functions"]],
    }


def set_up(proj, node_id) -> None:
    """A panel with two controls, a floor with a room and a logic function."""
    if not proj.smarttouch(node_id)["has_main_homepage"]:
        proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0, "Light")
    proj.smarttouch_resize_control(node_id, 1011, 2)
    proj.smarttouch_add_control(node_id, ROOT, 9, 5, "Evening")
    floor = proj.smarttouch_add_floor(node_id, "Ground")
    proj.smarttouch_add_room(node_id, floor, "Kitchen")
    proj.smarttouch_add_logic_function(node_id, "Gate")


def control_ref(proj, node_id, control_id: int, suffix: str) -> str:
    device = current(proj, node_id)
    found = layout(device.app.program)
    page = (control_id - 11) // 100 * 100
    slot = found.channels[page].slots[control_id - page - 11]
    return next(r for r in found.suffixed(slot, suffix) if r in active(proj, node_id))


def steps(proj) -> int:
    """The undo steps of the history."""
    return len(proj.history())


def active(proj, node_id) -> frozenset[str]:
    return frozenset(current(proj, node_id).dynamic_ui.active_parameter_ref_ids())


def link_count(proj, node_id) -> int:
    return sum(
        len(proj.get_links_for_com_object(co.db_id))
        for co in current(proj, node_id).com_objects
        if co.db_id is not None
    )


# -- project files ---------------------------------------------------------------------------


def test_export_then_import_into_another_panel(synthetic):
    proj, node_id = synthetic
    set_up(proj, node_id)
    minimum = control_ref(proj, node_id, 1011, "Val_Min")
    proj.smarttouch_set_parameter(node_id, minimum, "12")
    proj.smarttouch_add_favourite(node_id, 1011)
    data = proj.smarttouch_export_project(node_id)
    assert read_stpl(data).favourites[0].name == "Light Template 1"
    other = proj.add_device("P-1", "HP-1", "SmartTouch", synthetic_app())
    assert other is not None
    before = steps(proj)
    assert proj.smarttouch_import_project(other, data) == {
        "linked": 0,
        "created_group_addresses": 0,
        "not_linked": 0,
    }
    assert steps(proj) == before + 1
    assert latest_label(proj).endswith(": Import project file")
    assert panel_of(proj, other) == panel_of(proj, node_id)
    assert current(proj, other).get_param_value(minimum) == "12"
    stored = read_project_data(blob(proj, other))
    assert [f.name for f in stored.favourites] == ["Light Template 1"]
    assert blob(proj, other) == expected_blob(proj, other, read_stpl(data))
    assert proj.undo()
    assert not proj.smarttouch(other)["has_main_homepage"]
    assert blob(proj, other) is None


def test_import_replaces_the_configuration(synthetic):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_room(node_id, name="Bath")
    empty = proj.smarttouch_export_project(node_id)
    set_up(proj, node_id)
    configured = (values(proj, node_id), blob(proj, node_id))
    proj.smarttouch_import_project(node_id, empty)
    assert panel_of(proj, node_id) == {
        "homepages": [("Homepage", [])],
        "rooms": [("Bath", [("Page 1", [])])],
        "floors": [],
        "logic": [],
    }
    assert proj.undo()
    assert (values(proj, node_id), blob(proj, node_id)) == configured


def test_import_uses_the_supplied_navigation(synthetic):
    from editor_gui.plugins.project import smarttouch

    project, node_id = synthetic
    set_up(project, node_id)
    favourite = project.smarttouch_add_favourite(node_id, 1011, "Imported Light")
    incoming = project.smarttouch_export_project(node_id)
    expected = blob(project, node_id)
    project.smarttouch_rename_favourite(node_id, favourite, "Existing Light")
    previous = blob(project, node_id)
    assert previous != expected
    previous_steps = steps(project)

    with patch.object(
        smarttouch, "read_project_data", wraps=read_project_data
    ) as parse:
        project.smarttouch_import_project(node_id, incoming)

    parse.assert_not_called()
    assert blob(project, node_id) == expected
    assert steps(project) == previous_steps + 1
    assert project.undo()
    assert blob(project, node_id) == previous


def test_import_refuses_other_files(synthetic, tmp_path, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    before = steps(proj)
    with pytest.raises(ValueError, match=S.SMARTTOUCH_INVALID_PROJECT_FILE):
        proj.smarttouch_import_project(node_id, b"<Other />")
    (tmp_path / "other").mkdir()
    other, other_id = project_with(
        tmp_path / "other", monkeypatch, synthetic_app("M-0007_A-6136-32-0001")
    )
    try:
        other.smarttouch_add_main_homepage(other_id)
        data = other.smarttouch_export_project(other_id)
    finally:
        other.close()
    # A newer version of the application.
    data = data.replace(b"v0007_6136_0032", b"v0007_6136_0033")
    with pytest.raises(ValueError, match=S.SMARTTOUCH_INCOMPATIBLE_PROJECT):
        proj.smarttouch_import_project(node_id, data)
    assert steps(proj) == before


def test_import_of_an_older_version(synthetic):
    proj, node_id = synthetic
    set_up(proj, node_id)
    expected = panel_of(proj, node_id)
    # As an older version of the application writes it: its version, its ids.
    data = (
        proj.smarttouch_export_project(node_id)
        .replace(b"v0007_6136_0032", b"v0007_6136_0031")
        .replace(APP_ID.encode(), b"M-0007_A-6136-31-0000")
    )
    other = proj.add_device("P-1", "HP-1", "SmartTouch", synthetic_app())
    assert other is not None
    before = steps(proj)
    proj.smarttouch_import_project(other, data)
    assert steps(proj) == before + 1
    assert panel_of(proj, other) == expected


def test_favourite_of_an_older_version_is_placed_with_its_values(synthetic):
    proj, node_id = synthetic
    set_up(proj, node_id)
    minimum = control_ref(proj, node_id, 1011, "Val_Min")
    proj.smarttouch_set_parameter(node_id, minimum, "13")
    proj.smarttouch_add_favourite(node_id, 1011, "Mine")
    data = (
        proj.smarttouch_export_project(node_id)
        .replace(b"v0007_6136_0032", b"v0007_6136_0031")
        .replace(APP_ID.encode(), b"M-0007_A-6136-31-0000")
    )
    other = proj.add_device("P-1", "HP-1", "SmartTouch", synthetic_app())
    assert other is not None
    proj.smarttouch_import_project(other, data)
    (stored,) = read_project_data(blob(proj, other)).favourites
    assert len(stored.parameters) == len(read_stpl(data).favourites[0].parameters)
    page = proj.smarttouch_add_page(other)
    placed = proj.smarttouch_place_favourite(other, 1, page, 0)
    value = current(proj, other).get_param_value(
        control_ref(proj, other, placed, "Val_Min")
    )
    assert value == "13"


def _state(proj, node_id) -> tuple:
    """What an import that fails must leave as it is: the device's values, live and stored,
    its navigation data, its links and the history."""
    return (
        values(proj, node_id),
        stored_values(proj, node_id),
        blob(proj, node_id),
        link_count(proj, node_id),
        steps(proj),
        proj.can_redo(),
    )


def _linked_panel(proj, node_id) -> None:
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0, "Light")
    proj.smarttouch_add_favourite(node_id, 1011, "Mine")
    co = current(proj, node_id).find_com_object(APP_OBJECT)
    proj.link_com_object_to_ga(co.db_id, proj.create_group_address("1/1/1"))


def test_import_of_a_panel_not_set_up_changes_nothing(with_objects):
    proj, node_id, other = with_objects
    # Exported before its panel was set up.
    data = proj.smarttouch_export_project(other)
    _linked_panel(proj, node_id)
    before = _state(proj, node_id)
    for assignments in (False, True):
        with pytest.raises(ValueError, match=S.SMARTTOUCH_PROJECT_NOT_SET_UP):
            proj.smarttouch_import_project(node_id, data, assignments)
        assert _state(proj, node_id) == before


def test_import_failing_on_the_way_stores_nothing(with_objects, monkeypatch):
    proj, node_id, other = with_objects
    proj.smarttouch_add_main_homepage(other)
    proj.smarttouch_add_room(other, name="Bath")
    co = current(proj, other).find_com_object(APP_OBJECT)
    proj.link_com_object_to_ga(co.db_id, proj.create_group_address("1/1/2"))
    exported = read_stpl(proj.smarttouch_export_project(other))
    (own,) = exported.group_object_refs
    missing = Connector(0x0A03, False, "New")
    data = write_stpl(
        replace(
            exported,
            group_object_refs=(replace(own, connectors=(*own.connectors, missing)),),
        )
    )
    _linked_panel(proj, node_id)
    before = _state(proj, node_id)

    def fail(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(proj, "_store_smarttouch_navigation", fail)
    with pytest.raises(RuntimeError, match="disk full"):
        proj.smarttouch_import_project(node_id, data, assignments=True)
    assert _state(proj, node_id) == before
    assert proj._svc.find_group_address(proj._pid, 0x0A03) is None
    assert panel_of(proj, node_id)["rooms"] == []
    monkeypatch.undo()
    proj.smarttouch_import_project(node_id, data, assignments=True)
    assert panel_of(proj, node_id)["rooms"] == [("Bath", [("Page 1", [])])]
    assert proj._svc.find_group_address(proj._pid, 0x0A03) is not None


def test_import_failing_on_the_way_keeps_the_undone_steps(with_objects, monkeypatch):
    proj, node_id, other = with_objects
    proj.smarttouch_add_main_homepage(other)
    proj.smarttouch_add_room(other, name="Bath")
    data = proj.smarttouch_export_project(other)
    _linked_panel(proj, node_id)
    # An undone edit of something else, to be redone after the failed import.
    proj.create_group_address("2/2/2")
    assert proj.undo()
    before, history = _state(proj, node_id), proj.history()
    assert proj.can_redo()

    def fail(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(proj, "_store_smarttouch_navigation", fail)
    with pytest.raises(RuntimeError, match="disk full"):
        proj.smarttouch_import_project(node_id, data)
    assert _state(proj, node_id) == before
    assert proj.history() == history
    assert proj.redo()
    assert proj._svc.find_group_address(proj._pid, 0x1202) is not None
    # A successful import drops the undone steps as any edit does.
    assert proj.undo()
    monkeypatch.undo()
    proj.smarttouch_import_project(node_id, data)
    assert not proj.can_redo()
    assert proj._svc.find_group_address(proj._pid, 0x1202) is None
    assert panel_of(proj, node_id)["rooms"] == [("Bath", [("Page 1", [])])]


def test_import_with_assignments_links_and_creates_group_addresses(with_objects):
    proj, node_id, other = with_objects
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0, "Light")
    device = current(proj, node_id)
    objects = {co.id: co for co in device.com_objects}
    assert set(objects) == {APP_OBJECT, f"{CONTROL}_M-1_MI-1_O-2_R-3"}
    light = proj.create_group_address("1/1/1", "Light")
    typed = proj.create_group_address("1/1/2", "Value", "5.001")
    proj.link_com_object_to_ga(objects[APP_OBJECT].db_id, light, True)
    control = objects[f"{CONTROL}_M-1_MI-1_O-2_R-3"]
    proj.link_com_object_to_ga(control.db_id, light)
    proj.set_flag(device, control.id, "read", True)
    data = proj.smarttouch_export_project(node_id)
    exported = read_stpl(data)
    entry = exported.module_instances[0].group_objects[0]
    assert entry.flags == 0x04 | 0x08 | 0x10 | 0x40
    assert [c.address for c in entry.connectors] == [0x0901]
    # Links to a group address the project lacks and to one of another size.
    (own,) = exported.group_object_refs
    extra = (Connector(0x0903, False, "New"), Connector(0x0902, False, "Value"))
    stored = write_stpl(
        replace(
            exported,
            group_object_refs=(replace(own, connectors=(*own.connectors, *extra)),),
        )
    )
    assert typed is not None
    before = steps(proj)
    assert proj.smarttouch_import_project(other, stored, assignments=True) == {
        "linked": 3,
        "created_group_addresses": 1,
        "not_linked": 1,
    }
    assert steps(proj) == before + 1
    target = current(proj, other)

    def links(device) -> dict[str, list[tuple[str, bool]]]:
        return {
            co.id: sorted(
                (proj.get_group_address(a.group_address_id).address, a.is_sending)
                for a in proj.get_links_for_com_object(co.db_id)
            )
            for co in device.com_objects
        }

    source = links(current(proj, node_id))
    assert links(target) == {
        **source,
        APP_OBJECT: sorted([*source[APP_OBJECT], ("1/1/3", False)]),
    }
    assert target.find_com_object(control.id).flags.read
    assert (
        proj.get_group_address(proj._svc.find_group_address(proj._pid, 0x0903)).name
        == "New"
    )
    # Without assignments the links of the panel go, those of the file are not made.
    proj.smarttouch_import_project(other, stored)
    assert link_count(proj, other) == 0
    assert proj.undo() and link_count(proj, other) == 3


def test_link_fits():
    assert link_fits("1 Bit", None)
    assert link_fits("1 Bit", "DPST-1-1")
    assert not link_fits("1 Bit", "DPST-5-1")
    assert link_fits("1 Byte", "DPST-5-1")
    assert link_fits("2 Bytes", "DPT-9")
    assert link_fits("4 Bit", "DPST-3-7")
    assert link_fits("LegacyVarData", "DPST-5-1")


# -- clear all and repair --------------------------------------------------------------------


def test_clear_all_keeps_the_favourites_and_is_undone(with_objects):
    from editor_gui.plugins.project import smarttouch

    proj, node_id, _other = with_objects
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0, "Light")
    proj.smarttouch_add_room(node_id, name="Bath")
    proj.smarttouch_add_favourite(node_id, 1011, "Mine")
    co = current(proj, node_id).find_com_object(APP_OBJECT)
    proj.link_com_object_to_ga(co.db_id, proj.create_group_address("1/1/1"))
    proj.smarttouch_rename(node_id, ROOT, "Start")
    before = (values(proj, node_id), blob(proj, node_id), link_count(proj, node_id))
    cursor = steps(proj)
    with patch.object(
        smarttouch, "read_project_data", wraps=read_project_data
    ) as parse:
        proj.smarttouch_clear_all(node_id)
    parse.assert_called_once_with(before[1])
    assert steps(proj) == cursor + 1
    assert latest_label(proj).endswith(": Set all parameters to their defaults")
    assert panel_of(proj, node_id)["homepages"] == [("Homepage", [])]
    assert panel_of(proj, node_id)["rooms"] == []
    assert link_count(proj, node_id) == 0
    stored = read_project_data(blob(proj, node_id))
    assert [f.name for f in stored.favourites] == ["Mine"]
    assert stored.home_room.is_expanded
    found = layout(current(proj, node_id).app.program)
    kept = (
        {r for r in found.named(ROOT, "FunctionCode")}
        | set(found.named(ROOT, "ControlId"))
        | set(found.named(ROOT, "ControlName"))
    )
    for ref_id, value in values(proj, node_id).items():
        if ref_id not in kept and ref_id in found.refs:
            assert value == found.refs[ref_id].default, ref_id
    assert proj.undo()
    assert (
        values(proj, node_id),
        blob(proj, node_id),
        link_count(proj, node_id),
    ) == before


def test_repair_sets_the_ids_and_rebuilds_the_navigation_data(synthetic):
    proj, node_id = synthetic
    set_up(proj, node_id)
    proj.smarttouch_add_favourite(node_id, 1011)
    assert not proj.smarttouch_repair(node_id)
    device = current(proj, node_id)
    found = layout(device.app.program)
    room_slot = found.channels[10000].slots[0]
    room_code = found.suffixed(room_slot, "FunctionCode")[0]
    control_id = control_ref(proj, node_id, 1011, "ControlId")
    # As a project of another tool may have them: a room switched off by its code, a
    # control with another id, and stale navigation data.
    proj.edit_params(device, [(room_code, "0"), (control_id, "7")], mode="raw")
    assert [r["name"] for r in proj.smarttouch(node_id)["floors"][0]["rooms"]] == []
    cursor = steps(proj)
    assert proj.smarttouch_repair(node_id)
    assert steps(proj) == cursor + 1
    assert latest_label(proj).endswith(": Repair panel")
    assert [r["name"] for r in proj.smarttouch(node_id)["floors"][0]["rooms"]] == [
        "Kitchen"
    ]
    assert current(proj, node_id).get_param_value(control_id) == "1011"
    stored = read_project_data(blob(proj, node_id))
    assert [f.name for f in stored.favourites] == ["Light Template 1"]
    assert blob(proj, node_id) == expected_blob(proj, node_id, stored)
    assert proj.undo()
    assert current(proj, node_id).get_param_value(control_id) == "7"


def test_repair_needs_a_panel_set_up(synthetic):
    proj, node_id = synthetic
    with pytest.raises(ValueError, match=S.SMARTTOUCH_NOT_SET_UP):
        proj.smarttouch_repair(node_id)


# -- copy, cut and paste ----------------------------------------------------------------------


def test_paste_controls_with_their_parameters(synthetic):
    proj, node_id = synthetic
    set_up(proj, node_id)
    minimum = control_ref(proj, node_id, 1011, "Val_Min")
    proj.smarttouch_set_parameter(node_id, minimum, "12")
    page = proj.smarttouch_add_page(node_id)
    cursor = steps(proj)
    copy = proj.smarttouch_paste(node_id, 1011, page, 4)
    assert steps(proj) == cursor + 1
    assert latest_label(proj).endswith(": Paste Light")
    assert panel_of(proj, node_id)["homepages"][1] == ("Homepage 1", [("Light", 4, 2)])
    assert (
        current(proj, node_id).get_param_value(
            control_ref(proj, node_id, copy, "Val_Min")
        )
        == "12"
    )
    assert blob(proj, node_id) == expected_blob(
        proj, node_id, read_project_data(blob(proj, node_id))
    )
    # Two columns wide, it does not fit at the last column.
    with pytest.raises(SmartTouchError, match="does not fit"):
        proj.smarttouch_paste(node_id, 1011, page, 7)
    with pytest.raises(SmartTouchError, match="overlaps"):
        proj.smarttouch_paste(node_id, 1011, ROOT, 1)
    assert steps(proj) == cursor + 1
    # Cut onto the same page moves it; onto another page it goes there.
    proj.smarttouch_paste(node_id, 1012, ROOT, 9, cut=True)
    assert panel_of(proj, node_id)["homepages"][0][1] == [
        ("Light", 0, 2),
        ("Evening", 9, 1),
    ]
    moved = proj.smarttouch_paste(node_id, 1012, page, 2, cut=True)
    assert panel_of(proj, node_id)["homepages"][0][1] == [("Light", 0, 2)]
    assert panel_of(proj, node_id)["homepages"][1][1] == [
        ("Light", 4, 2),
        ("Evening", 2, 1),
    ]
    assert moved != 1012
    assert proj.undo()
    assert panel_of(proj, node_id)["homepages"][0][1] == [
        ("Light", 0, 2),
        ("Evening", 9, 1),
    ]


def test_paste_tree_items_with_everything_in_them(synthetic):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    floor = proj.smarttouch_add_floor(node_id, "Ground")
    room = proj.smarttouch_add_room(node_id, floor, "Kitchen")
    page = proj.smarttouch(node_id)["floors"][0]["rooms"][0]["pages"][0]["id"]
    proj.smarttouch_add_control(node_id, page, 9, 3, "Evening")
    logic = proj.smarttouch_add_logic_function(node_id, "Gate")
    cursor = steps(proj)
    copy = proj.smarttouch_paste(node_id, room, ROOT)
    assert steps(proj) == cursor + 1
    assert panel_of(proj, node_id)["rooms"] == [
        ("Kitchen", [("Page 1", [("Evening", 3, 1)])])
    ]
    assert proj.smarttouch(node_id)["rooms"][0]["id"] == copy
    proj.smarttouch_paste(node_id, logic, 5100)
    assert panel_of(proj, node_id)["logic"] == ["Gate", "Gate"]
    with pytest.raises(ValueError, match="channel 5100"):
        proj.smarttouch_paste(node_id, logic, 5200)
    with pytest.raises(ValueError, match="main homepage"):
        proj.smarttouch_paste(node_id, ROOT, ROOT)
    # Cut moves a room or page; a floor is copied only.
    proj.smarttouch_paste(node_id, copy, floor, cut=True)
    assert panel_of(proj, node_id)["rooms"] == []
    assert [r[0] for r in panel_of(proj, node_id)["floors"][0][1]] == [
        "Kitchen",
        "Kitchen",
    ]
    with pytest.raises(ValueError, match="cannot be cut"):
        proj.smarttouch_paste(node_id, floor, ROOT, cut=True)


def test_paste_a_floor_needs_free_modules(synthetic):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    floor = proj.smarttouch_add_floor(node_id, "Ground")
    proj.smarttouch_add_room(node_id, floor, "Kitchen")
    proj.smarttouch_add_room(node_id, floor, "Bath")
    before = (steps(proj), values(proj, node_id))
    # The synthetic panel has three rooms only.
    with pytest.raises(SmartTouchError):
        proj.smarttouch_paste(node_id, floor, ROOT)
    assert (steps(proj), values(proj, node_id)) == before


# -- favourite controls ------------------------------------------------------------------------


def test_favourites(synthetic):
    proj, node_id = synthetic
    set_up(proj, node_id)
    minimum = control_ref(proj, node_id, 1011, "Val_Min")
    proj.smarttouch_set_parameter(node_id, minimum, "13")
    cursor = steps(proj)
    assert proj.smarttouch_add_favourite(node_id, 1011) == 1
    assert steps(proj) == cursor + 1
    assert latest_label(proj).endswith(
        ": Add Light Template 1 to the favourite controls"
    )
    assert proj.smarttouch_add_favourite(node_id, 1012, "Scene") == 2
    assert [
        (f["index"], f["name"], f["function_code"], f["columns"], f["rows"])
        for f in proj.smarttouch(node_id)["favourites"]
    ] == [(1, "Light Template 1", 1, 2, 1), (2, "Scene", 9, 1, 2)]
    stored = read_project_data(blob(proj, node_id))
    assert stored.favourites[0].control_size_column == 2
    assert len(stored.favourites[0].parameters) == len(
        layout(current(proj, node_id).app.program).definitions[f"{APP_ID}_MD-1"].refs
    )
    proj.smarttouch_rename_favourite(node_id, 1, "Wide light")
    page = proj.smarttouch_add_page(node_id)
    placed = proj.smarttouch_place_favourite(node_id, 1, page, 2)
    assert latest_label(proj).endswith(": Place Wide light")
    assert panel_of(proj, node_id)["homepages"][1][1] == [("Wide light", 2, 2)]
    assert (
        current(proj, node_id).get_param_value(
            control_ref(proj, node_id, placed, "Val_Min")
        )
        == "13"
    )
    with pytest.raises(SmartTouchError, match="does not fit"):
        proj.smarttouch_place_favourite(node_id, 1, page, 3)
    proj.smarttouch_delete_favourite(node_id, 1)
    assert [f["index"] for f in proj.smarttouch(node_id)["favourites"]] == [2]
    # A new one takes the index left free, at its place.
    assert proj.smarttouch_add_favourite(node_id, 1011, "Again") == 1
    assert [f["name"] for f in proj.smarttouch(node_id)["favourites"]] == [
        "Again",
        "Scene",
    ]
    with pytest.raises(SmartTouchError, match="longer than"):
        proj.smarttouch_rename_favourite(node_id, 1, "x" * 37)
    with pytest.raises(ValueError, match="no favourite control 9"):
        proj.smarttouch_delete_favourite(node_id, 9)
    assert proj.undo()
    assert [f["index"] for f in proj.smarttouch(node_id)["favourites"]] == [2]


# -- building structure -------------------------------------------------------------------------


def test_building_structure_import(synthetic):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    building = proj.create_space(None, "Building", "House")
    hall = proj.create_space(building, "Room", "Hall")
    ground = proj.create_space(building, "Floor", "Ground")
    kitchen = proj.create_space(ground, "Room", "Kitchen")
    corridor = proj.create_space(ground, "Corridor", "Corridor")
    part = proj.create_space(ground, "BuildingPart", "Wing")
    proj.create_space(part, "Room", "Bath")
    wing = proj.create_space(building, "BuildingPart", "Annex")
    attic = proj.create_space(wing, "Floor", "Attic " + "x" * 40)
    proj.create_space(wing, "Room", "Store")
    assert corridor is not None and attic is not None
    bath = next(
        r["id"]
        for entry in proj.smarttouch_building_structure()
        for r in entry["rooms"]
        if r["name"] == "Bath"
    )
    # The rooms right in the building, then the floors in the order of the tree; rooms of a
    # floor at any depth, a room outside a floor (the store in the annex) not at all.
    assert proj.smarttouch_building_structure() == [
        {"floor": None, "rooms": [{"id": hall, "name": "Hall"}]},
        {"floor": {"id": attic, "name": "Attic " + "x" * 40}, "rooms": []},
        {
            "floor": {"id": ground, "name": "Ground"},
            "rooms": [
                {"id": kitchen, "name": "Kitchen"},
                {"id": bath, "name": "Bath"},
            ],
        },
    ]
    proj.smarttouch_add_room(node_id, name="Hall")
    cursor = steps(proj)
    result = proj.smarttouch_import_building(node_id, {ground, kitchen})
    assert steps(proj) == cursor + 1
    assert latest_label(proj).endswith(": Import building structure")
    assert result == {"floors": [3001], "rooms": [10000 + 1000], "skipped": []}
    assert panel_of(proj, node_id)["floors"] == [("Ground", [("Kitchen", [])])]
    result = proj.smarttouch_import_building(node_id)
    # Hall and Kitchen are there; Bath takes the last room module, the attic its floor.
    assert result["rooms"] == [12000] and result["floors"] == [3002]
    assert panel_of(proj, node_id)["floors"][1][0] == "Attic " + "x" * 30
    assert panel_of(proj, node_id)["rooms"] == [("Hall", [("Page 1", [])])]


# -- the image file ------------------------------------------------------------------------------


def test_pid_needs_an_individual_address(synthetic, monkeypatch):
    proj, node_id = synthetic
    proj.smarttouch_add_main_homepage(node_id)
    device = current(proj, node_id)
    monkeypatch.setattr(device, "individual_address", "1.1.-")
    with pytest.raises(ValueError, match=S.SMARTTOUCH_NO_ADDRESS):
        proj.smarttouch_pid(node_id)


@pytest.fixture
def smarttouch7(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, product())
    yield proj, node_id
    proj.close()


def test_pid_file_of_the_real_panel(smarttouch7):
    proj, node_id = smarttouch7
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 2, 0, "Rocker")
    device = current(proj, node_id)
    pei = load(fixture_path(PRODUCT)).applications["M-0007_A-6136-33-C695"]
    device.second_application = lambda: pei
    area, line, number = (int(n) for n in device.individual_address.split("."))
    address = area << 12 | line << 8 | number
    name, data = proj.smarttouch_pid(node_id)
    assert name == f"{area:02d}{line:02d}{number:02d}.pid"
    image = with_second_program(
        build_image(
            device.app,
            ui=device.dynamic_ui,
            group_communication=proj.group_communication_for(device),
        ),
        pei,
    )
    assert any(s.object_index == 5 for s in image.application_segments)
    assert data == pid_file(
        image_resources(image), load_properties(device.app.program), address
    )


# -- the genuine project file (optional local fixtures) ----------------------------------------

PROJECT = SOURCE
GENUINE = fixture_path("genuine_project.stpl")


@pytest.mark.skipif(
    not (PROJECT.is_file() and GENUINE.is_file()),
    reason="Optional SmartTouch project and project file are not installed",
)
def test_genuine_project_file_reproduces_its_device(tmp_path):
    from editor_gui.plugins.base import Logger
    from editor_gui.plugins.catalog.service import CatalogService
    from editor_gui.plugins.logger.service import LogService
    from editor_gui.plugins.project.service import ProjectService

    data = GENUINE.read_bytes()
    genuine = read_stpl(data)
    wanted = {
        f"{m.module_id.split('-0000_')[1]}_MI-1"
        for m in genuine.module_instances
        if m.module_id
    }
    proj = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.import_knxproj(PROJECT, tmp_path / "touch.xknx")
    try:
        panels = [d for d in proj.devices if proj.is_smarttouch(d)]

        def instances(device) -> set[str]:
            return {i.split("_", 2)[2] for i, _ in device.get_module_instances()}

        (made,) = (d.node_id for d in panels if instances(d) == wanted)
        (other,) = (d.node_id for d in panels if d.node_id != made)
        exported = read_stpl(proj.smarttouch_export_project(made))
        assert exported.parameter_refs == genuine.parameter_refs
        assert exported.module_instances == genuine.module_instances
        proj.smarttouch_import_project(other, data)
        assert values(proj, other) == values(proj, made)
        stored = read_project_data(blob(proj, other))
        assert stored.favourites == genuine.favourites
        assert [p.is_expanded for p in stored.start_pages] == [
            p.is_expanded for p in genuine.start_pages
        ]
        assert isinstance(stored, ProjectData)
    finally:
        proj.close()


# -- several steps on the live device -----------------------------------------------------------


class _Stepwise:
    """The steps of a several-step operation (see ``smarttouch.Live``) each stored on its
    own, as single edits are: what the operation must give."""

    def __init__(self, proj, node_id) -> None:
        self.proj, self.node_id = proj, node_id
        self.changes = {}

    @property
    def device(self):
        return current(self.proj, self.node_id)

    def touch(self):
        return touch_of(self.device)[1]

    def value(self, ref_id):
        return self.device.get_param_value(ref_id)

    def _store(self, apply) -> None:
        device = self.device
        old_active = self.proj.parameter_driven_com_objects(device)
        self.proj.commit_param_changes(device, apply(device), old_active)

    def edit(self, edits) -> None:
        if edits:
            self._store(lambda d: d.change_param_values(edits, validate=False))

    def set(self, edits, calculate=True) -> None:
        values = dict(edits)

        def apply(device):
            changes = {r: (device.get_param_value(r), v) for r, v in values.items()}
            device.apply_param_values(values)
            if calculate:
                changes.update(device.recalculate_params(values))
            return changes

        if values:
            self._store(apply)

    add = Live.add


def stepwise(proj, monkeypatch) -> None:
    """Make the several-step operations of ``proj`` store each of their steps on its own."""

    def run(node_id, label, steps, *, sync_navigation=True):
        with proj.one_undo_step(label):
            return steps(_Stepwise(proj, node_id))

    monkeypatch.setattr(proj, "_smarttouch_live", run)


def outcome(proj, node_id) -> tuple:
    """The device's values, panel, group objects and navigation data."""
    return (
        values(proj, node_id),
        panel_of(proj, node_id),
        sorted(co.id for co in current(proj, node_id).com_objects),
        blob(proj, node_id),
    )


KITCHEN = ("Kitchen", [("Page 1", [("A", 0, 1), ("B", 1, 2), ("C", 4, 1)])])


def with_controls(proj, node_id) -> None:
    """A control on the main homepage and a room whose page holds controls of three types."""
    proj.smarttouch_add_main_homepage(node_id)
    proj.smarttouch_add_control(node_id, ROOT, 1, 0, "Light")
    proj.smarttouch_add_room(node_id, name="Kitchen")
    page = proj.smarttouch(node_id)["rooms"][0]["pages"][0]["id"]
    for function_code, position, name in ((1, 0, "A"), (4, 1, "B"), (9, 4, "C")):
        proj.smarttouch_add_control(node_id, page, function_code, position, name)
    assert panel_of(proj, node_id)["rooms"] == [KITCHEN]


@pytest.fixture(params=["synthetic", "real"])
def two_panels(request, tmp_path, monkeypatch):
    """Two panels set up alike (see :func:`with_controls`) with group objects in the
    application and in the controls (in the synthetic application: in its switch control)."""
    app = objects_app() if request.param == "synthetic" else product()
    proj, node_id = project_with(tmp_path, monkeypatch, app)
    other = proj.add_device("P-1", "HP-1", "SmartTouch", app)
    assert other is not None
    for panel in (node_id, other):
        with_controls(proj, panel)
    yield proj, node_id, other
    proj.close()


def _is_one_step(proj, node_id, operation) -> tuple:
    """Run ``operation``, check that it is one undo step, undone and done again as a whole;
    the device's outcome."""
    before = outcome(proj, node_id)
    cursor = steps(proj)
    operation(node_id)
    assert steps(proj) == cursor + 1
    after = outcome(proj, node_id)
    assert proj.undo()
    assert outcome(proj, node_id) == before
    assert proj.redo()
    assert outcome(proj, node_id) == after
    return after


def test_paste_of_a_room_with_controls_is_stored_as_single_edits_are(
    two_panels, monkeypatch
):
    proj, node_id, other = two_panels
    room = proj.smarttouch(node_id)["rooms"][0]["id"]
    objects = len(current(proj, node_id).com_objects)
    pasted = _is_one_step(proj, node_id, lambda n: proj.smarttouch_paste(n, room, ROOT))
    assert panel_of(proj, node_id)["rooms"] == [KITCHEN, KITCHEN]
    assert len(current(proj, node_id).com_objects) > objects
    stepwise(proj, monkeypatch)
    proj.smarttouch_paste(other, room, ROOT)
    assert outcome(proj, other) == pasted


def test_paste_of_a_page_with_controls_is_stored_as_single_edits_are(
    two_panels, monkeypatch
):
    proj, node_id, other = two_panels
    page = proj.smarttouch(node_id)["rooms"][0]["pages"][0]["id"]
    pasted = _is_one_step(proj, node_id, lambda n: proj.smarttouch_paste(n, page, ROOT))
    assert panel_of(proj, node_id)["homepages"][1] == KITCHEN[1][0]
    stepwise(proj, monkeypatch)
    proj.smarttouch_paste(other, page, ROOT)
    assert outcome(proj, other) == pasted


def _empty_page(proj, node_id, other) -> int:
    """A homepage without controls, added to both panels."""
    page = proj.smarttouch_add_page(node_id)
    assert proj.smarttouch_add_page(other) == page
    return page


def test_cut_of_a_control_onto_an_empty_page_is_stored_as_single_edits_are(
    two_panels, monkeypatch
):
    proj, node_id, other = two_panels
    page = _empty_page(proj, node_id, other)
    control = proj.smarttouch(node_id)["rooms"][0]["pages"][0]["controls"][0]["id"]
    objects = len(current(proj, node_id).com_objects)
    moved = _is_one_step(
        proj, node_id, lambda n: proj.smarttouch_paste(n, control, page, 3, cut=True)
    )
    panel = panel_of(proj, node_id)
    assert panel["homepages"][1][1] == [("A", 3, 1)]
    assert panel["rooms"][0][1][0][1] == KITCHEN[1][0][1][1:]
    assert len(current(proj, node_id).com_objects) == objects
    stepwise(proj, monkeypatch)
    proj.smarttouch_paste(other, control, page, 3, cut=True)
    assert outcome(proj, other) == moved


def test_favourite_placed_on_an_empty_page_is_stored_as_single_edits_are(
    two_panels, monkeypatch
):
    proj, node_id, other = two_panels
    page = _empty_page(proj, node_id, other)
    for panel in (node_id, other):
        proj.smarttouch_add_favourite(panel, 1011, "Mine")
    placed = _is_one_step(
        proj, node_id, lambda n: proj.smarttouch_place_favourite(n, 1, page, 3)
    )
    assert panel_of(proj, node_id)["homepages"][1][1] == [("Mine", 3, 1)]
    stepwise(proj, monkeypatch)
    proj.smarttouch_place_favourite(other, 1, page, 3)
    assert outcome(proj, other) == placed


def test_building_import_into_a_panel_with_controls_is_stored_as_single_edits_are(
    two_panels, monkeypatch
):
    proj, node_id, other = two_panels
    building = proj.create_space(None, "Building", "House")
    proj.create_space(building, "Room", "Hall")
    upper = proj.create_space(building, "Floor", "Upper")
    proj.create_space(upper, "Room", "Bath")
    imported = _is_one_step(proj, node_id, proj.smarttouch_import_building)
    panel = panel_of(proj, node_id)
    assert panel["rooms"] == [KITCHEN, ("Hall", [])]
    assert panel["floors"] == [("Upper", [("Bath", [])])]
    stepwise(proj, monkeypatch)
    proj.smarttouch_import_building(other)
    assert outcome(proj, other) == imported


@pytest.mark.skipif(
    not (PROJECT.is_file() and GENUINE.is_file()),
    reason="Optional SmartTouch project and project file are not installed",
)
def test_genuine_project_file_into_a_panel_with_linked_controls(tmp_path, monkeypatch):
    """The genuine project file imported with its assignments into a panel with controls of
    its own, linked to group addresses, gives the device the file was made of."""
    from editor_gui.plugins.base import Logger
    from editor_gui.plugins.catalog.service import CatalogService
    from editor_gui.plugins.logger.service import LogService
    from editor_gui.plugins.project.service import ProjectService

    data = GENUINE.read_bytes()
    proj = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.import_knxproj(PROJECT, tmp_path / "touch.xknx")
    try:
        made, other = sorted(
            (d for d in proj.devices if proj.is_smarttouch(d)),
            key=lambda d: -len(d.get_module_instances()),
        )
        made, other = made.node_id, other.node_id

        def links(node_id) -> dict[str, list[tuple[str, bool]]]:
            return {
                co.id: sorted(
                    (proj.get_group_address(a.group_address_id).address, a.is_sending)
                    for a in proj.get_links_for_com_object(co.db_id)
                )
                for co in current(proj, node_id).com_objects
                if co.db_id is not None
            }

        page = proj.smarttouch_add_page(other)
        for function_code, position in ((2, 0), (4, 1), (13, 3)):
            control = proj.smarttouch_add_control(other, page, function_code, position)
            instance = touch_of(current(proj, other))[1].item(control).instance
            co = next(
                co
                for co in current(proj, other).com_objects
                if co.id.startswith(f"{instance}_")
            )
            group_address = proj.create_group_address(f"9/0/{position}")
            assert proj.link_com_object_to_ga(co.db_id, group_address) is not None
        before = (outcome(proj, other), links(other))
        cursor = steps(proj)
        proj.smarttouch_import_project(other, data, assignments=True)
        assert steps(proj) == cursor + 1
        imported = (outcome(proj, other), links(other))
        assert imported[0][0] == values(proj, made)
        assert imported[0][1] == panel_of(proj, made)
        assert imported[0][2] == outcome(proj, made)[2]
        assert {co: found for co, found in imported[1].items() if found} == {
            co: found for co, found in links(made).items() if found
        }
        assert proj.undo()
        assert (outcome(proj, other), links(other)) == before
        stepwise(proj, monkeypatch)
        proj.smarttouch_import_project(other, data, assignments=True)
        assert (outcome(proj, other), links(other)) == imported
    finally:
        proj.close()
