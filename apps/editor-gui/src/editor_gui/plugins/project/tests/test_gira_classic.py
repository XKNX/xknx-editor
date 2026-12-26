"""Classic pages and transactions share the regular project editor services."""

import pytest

from editor_gui.device import Device
from editor_gui.gira_gateway import (
    configuration,
    edit_configuration,
    export_report,
    export_xml,
    import_xml,
    prepare_bus_operation,
    tree_action,
    tree_actions,
)
from editor_gui.plugins.project.tests.test_gira_gateway import project as project
from editor_gui.plugins.project.tests.test_gira_gateway import synthetic_application
from xknxeditor.dali.gira_xml import parse
from xknxeditor.dali.profiles import GIRA_CLASSIC
from xknxeditor.namespaces.intermediate import Access
from xknxeditor.prod.parser_v2.ui import UiParameter, UiParameterBlock, UiTab


def classic_application():
    return synthetic_application(
        {
            721: "0",
            722: "0",
            723: "0",
            737: "16777216",
            742: "0",
            746: "1",
            804: "",
            16100: "0",
            16101: "Group 16",
            16102: "1",
            16103: "173",
            16108: "173",
            16123: "0",
            16420: "89",
            16500: "0",
            32101: "Group 32",
            32123: "0",
            32102: "1",
            32103: "173",
            1601: "Scene",
            16602: "0",
            1641: "173",
            464: "Last gear",
            564: "0",
            664: "0",
        },
        profile=GIRA_CLASSIC,
        objects=True,
    )


def add_classic(project):
    node = project.add_device(
        "P-Classic", "HP-Classic", "Classic", classic_application()
    )
    return project.find_device_by_node_id(node)


def test_classic_transactions_xml_links_report_and_undo(project):
    device = add_classic(project)
    node = device.node_id
    edit_configuration(project, device, action="channel", number=32, name="Window")
    device = project.find_device_by_node_id(node)
    edit_configuration(
        project,
        device,
        action="ecg",
        number=1,
        groups=[1, 32],
        name="Reading",
        long_address=0x123456,
    )
    device = project.find_device_by_node_id(node)
    tree_action(project, device, action="copy", kind="ecg", number=1)
    tree_action(project, device, action="paste", kind="ecg", number=64)
    device = project.find_device_by_node_id(node)
    assert configuration(device)[464] == "Reading"
    edit_configuration(project, device, action="scene", number=1, name="Evening")
    device = project.find_device_by_node_id(node)
    edit_configuration(
        project,
        device,
        action="scene_member",
        number=1,
        target=32,
        brightness=173,
        save_brightness=True,
    )
    device = project.find_device_by_node_id(node)
    co = device.get_visible_com_objects()[0]
    for address in (2051, 2052):
        ga = project.create_group_address_value(address)
        project.link_com_object_to_ga(co.db_id, ga, is_sending=address == 2052)
    device = project.find_device_by_node_id(node)
    before, xml = configuration(device), export_xml(project, device)
    assert parse(xml).application == 0xC00C
    assert "Effects" not in parse(xml).sections
    result = import_xml(project, device, xml)
    restored = project.find_device_by_node_id(node)
    assert not result.changed_parameters and not result.rejected_associations
    assert configuration(restored) == before and export_xml(project, restored) == xml
    report = export_report(project, restored)
    assert "Window" in report and "Evening" in report and "Reading" in report
    assert "Color Temperature" not in report and "2700 K" not in report
    from editor_gui.plugins.project.messages import S as M

    for overview in (False, True):
        report = export_report(project, restored, overview=overview)
        assert "<td>255</td>" not in report
        assert M.GIRA_DALI_SINGLE_DEVICE_TYPES[254] not in report
    assert project.undo()
    restored = project.find_device_by_node_id(node)
    assert configuration(restored) == before and export_xml(project, restored) == xml
    edit_configuration(project, restored, action="channel", number=32, enabled=False)
    values = configuration(project.find_device_by_node_id(node))
    assert values[601] == "16777216" and values[1609] == values[1642] == "0"
    assert project.undo()
    assert configuration(project.find_device_by_node_id(node)) == before


@pytest.mark.parametrize(
    "action,options,rejected",
    [
        ("channel", {"number": 33}, "Channel"),
        ("effect", {}, "'effect'"),
        ("ecg", {"single": True}, "'single'"),
        ("ecg", {"device_type": 0}, "'device_type'"),
        ("ecg", {"device_type": 6}, "'device_type'"),
        ("ecg", {"found_type": 0}, "'found_type'"),
        ("renumber_ecg", {}, "'renumber_ecg'"),
        ("exchange", {}, "'exchange'"),
        ("scene_member", {"kelvin": 3000}, "'kelvin'"),
        ("scene_member", {"save_colour": True}, "'save_colour'"),
    ],
)
def test_unavailable_edits_name_the_rejection_and_are_atomic(
    project, action, options, rejected
):
    device = add_classic(project)
    before = configuration(device)
    history = project.history()
    with pytest.raises(ValueError, match=rejected):
        edit_configuration(project, device, action=action, **options)
    assert configuration(project.find_device_by_node_id(device.node_id)) == before
    assert project.history() == history


@pytest.mark.parametrize("kind", ["singles", "effects", "effect", "step"])
def test_unavailable_tree_items_name_the_kind_and_leave_project_unchanged(
    project, kind
):
    device = add_classic(project)
    before = configuration(device)
    history = project.history()
    with pytest.raises(ValueError, match=f"'{kind}'"):
        tree_action(project, device, action="new", kind=kind)
    assert configuration(project.find_device_by_node_id(device.node_id)) == before
    assert project.history() == history


@pytest.mark.parametrize("option", ["compatibility", "partial"])
def test_unavailable_bus_options_name_the_option(project, option):
    device = add_classic(project)
    with pytest.raises(ValueError, match=f"'{option}'"):
        prepare_bus_operation(device, action="search", **{option: True})


def test_classic_pages_expose_hidden_group16_fields_without_duplicates():
    app = classic_application()
    from xknxeditor.prod.parser_v2.dynamic import DynamicTreeBuilder

    for parameter in DynamicTreeBuilder(app.program).idx.parameters.values():
        if parameter.id.rsplit("_P-", 1)[1] in ("16103", "16108", "16420"):
            parameter.access = Access.NONE
    device = Device(node_id=1, name="Classic", individual_address="1.1.1", app=app)
    seen = []

    def walk(nodes):
        for node in nodes:
            if isinstance(node, UiParameter):
                seen.append(node.ref_id)
            elif isinstance(node, (UiParameterBlock, UiTab)):
                assert node.children
                walk(node.children)

    walk(device.get_ui())
    # Page construction is also checked with the hidden fields in their own groups.
    from editor_gui.gira_gateway import _ParameterPages

    builder = DynamicTreeBuilder(app.program)
    pages = _ParameterPages(builder)
    assert {p.ref_id for entries in pages.additional.values() for p in entries} >= {
        f"{app.id}_P-{n}_R-{n}" for n in (16103, 16108, 16420)
    }
    assert len(seen) == len(set(seen))


def test_classic_visible_scene_feedback_stays_on_its_own_page():
    from xknxeditor.namespaces.intermediate import ParameterRefRef
    from xknxeditor.prod.parser_v2.dynamic import DynamicTreeBuilder

    app = classic_application()
    parameter = DynamicTreeBuilder(app.program).idx.parameters[f"{app.id}_P-735"]
    parameter.access = Access.READ_WRITE
    block = app.program.dynamic.choice[0].choice[0]
    block.choice.append(ParameterRefRef(ref_id=f"{app.id}_P-735_R-735"))
    device = Device(node_id=1, name="Classic", individual_address="1.1.1", app=app)

    def parameters(nodes):
        for node in nodes:
            if isinstance(node, UiParameter):
                yield node.ref_id
            elif isinstance(node, (UiParameterBlock, UiTab)):
                yield from parameters(node.children)

    assert list(parameters(device.get_ui())).count(f"{app.id}_P-735_R-735") == 1


@pytest.mark.asyncio
async def test_app_routes_bus_profile_and_rejects_unsupported_operations(project):
    from packages.dali.tests.test_gira_classic import ClassicConnection
    from xknxeditor.download import DeviceProgrammer

    device = add_classic(project)
    c = ClassicConnection()
    await prepare_bus_operation(device, action="switch", number=64, value=1)(
        DeviceProgrammer(c)
    )
    assert c.writes[0].object_index == 5 and c.writes[0].data == bytes((10, 64, 1))
    for action in (
        "program_addresses",
        "reset",
        "effect_start",
        "effect_stop",
        "effect_step",
        "effect_speed",
        "effect_status",
        "emergency_identify",
        "colour",
        "read_colour",
        "group_colour",
        "group_read_colour",
    ):
        with pytest.raises(ValueError, match=f"'{action}'"):
            prepare_bus_operation(device, action=action)
    assert tree_actions(project, device, kind="effects") == ()


@pytest.mark.asyncio
async def test_discovery_reports_shared_counts_and_discards_old_project(project):
    from editor_gui.gira_gateway import discovery_callback, discovery_counts
    from packages.dali.tests.test_gira_classic import ClassicConnection
    from xknxeditor.dali.gira_gateway import GiraGateway
    from xknxeditor.download import DeviceProgrammer

    device = add_classic(project)
    callback = discovery_callback(project, device)
    assert discovery_counts(project, device) is None
    connection = ClassicConnection([bytes(3), bytes((1, 2, 1)), bytes((0, 2, 1))])
    operation = prepare_bus_operation(device, action="search", progress=callback)
    await operation.execute(
        GiraGateway(DeviceProgrammer(connection), profile=GIRA_CLASSIC, poll_interval=0)
    )
    assert discovery_counts(project, device) == (2, 1)
    project.close()
    callback(8, 3)
    assert discovery_counts(project, device) is None


def test_classic_panel_renders_only_supported_controls(project, monkeypatch):
    from imgui_bundle import imgui

    from editor_gui.plugins.project.messages import S as M
    from editor_gui.plugins.project.strings import S
    from editor_gui.plugins.project.ui import gira_gateway as ui

    device = add_classic(project)
    panel = ui.GiraGatewayPanel(lambda *_: None, project)
    labels = []
    for name in ("button", "slider_int"):
        original = getattr(imgui, name)

        def record(label, *args, _original=original, **kwargs):
            labels.append(label)
            return _original(label, *args, **kwargs)

        monkeypatch.setattr(imgui, name, record)
    monkeypatch.setattr(ui, "collapsing_header", lambda *_args, **_kwargs: True)
    original_checkbox = ui.checkbox

    def record_checkbox(label, *args, **kwargs):
        labels.append(label)
        return original_checkbox(label, *args, **kwargs)

    monkeypatch.setattr(ui, "checkbox", record_checkbox)
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.set_ini_filename("")
        io.display_size = imgui.ImVec2(900, 2400)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        for _ in range(2):
            imgui.new_frame()
            imgui.begin("Test")
            panel.render(device, connected=True)
            imgui.end()
            imgui.end_frame()
        assert not panel._state(device).error
        assert S.GIRA_GATEWAY_CONTINUOUS_BLINK in labels
        assert S.GIRA_DALI_EMERGENCY_IDENT not in labels
        assert not any(label.startswith(M.E64_EFFECTS) for label in labels)
        assert not any(label.startswith(M.E64_COLOR_TEMPERATURE) for label in labels)
        assert M.GIRA_DALI_PROGRAM_SHORT_ADDRESSES.removesuffix("…") not in labels
    finally:
        imgui.destroy_context(context)
