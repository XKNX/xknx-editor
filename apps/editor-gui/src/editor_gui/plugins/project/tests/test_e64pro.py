from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest
from imgui_bundle import imgui

from editor_gui import web
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import e64pro as e64pro_ui
from editor_gui.plugins.project.ui.e64pro import Workspace, XmlExchange
from editor_gui.plugins.project.ui.e64pro_colour import Colour
from editor_gui.plugins.project.ui.plugin_params_panel import PluginParamsPanel
from editor_gui.web.server import WebHub
from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro
from xknxeditor.app.plugin_params import mapping_for
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import parse_application_xml
from xknxeditor.prod.application import Application
from xknxeditor.proj import export_knxproj, import_knxproj

ROOT = next(p for p in Path(__file__).parents if (p / "packages/dali").exists())
PAYLOAD = (ROOT / "packages/dali/tests/fixtures/ipas_e64pro_backup.dat").read_bytes()
NAME = "Dalie64-Backup-Store"


@pytest.mark.parametrize(
    ("group_type", "mode", "original", "edited"),
    [
        ("7", "4", "255;127;155;0", "255;64;155;0"),
        ("6", "8", "255;120;57;121", "255;120;57;66"),
    ],
)
def test_rgb_scene_uses_four_byte_dca_encoding(group_type, mode, original, edited):
    payload = f"""<device type="e64pro">
      <groups><Group index="7" ctype="{group_type}" /></groups>
      <scenes><Scene index="9">
        <SceneItem itemtype="Dalie64.DcaApp.Group" itemindex="7" value="50"
                   setting="3" color-type="{mode}" color="{original}" />
      </Scene></scenes>
    </device>""".encode()
    edit = e64pro.Edit("scenes", "9", "colour", 0, mode, edited)
    root = e64pro.document(e64pro.apply(payload, edit))
    assert root.find("scenes/Scene/SceneItem").attrib == {
        "itemtype": "Dalie64.DcaApp.Group",
        "itemindex": "7",
        "value": "50",
        "setting": "3",
        "color-type": mode,
        "color": edited,
    }
    for invalid in ("255;64;155", "255;256;155;0", "1.0;0;0;0"):
        with pytest.raises(ValueError):
            e64pro.apply(payload, replace(edit, value=invalid))


def test_xml_export_flags_populated_slots_without_changing_project_state():
    payload = b"""<device type="e64pro"><scenes>
      <Scene index="0" isDirty="False"><SceneItem value="10" /></Scene>
      <Scene index="1" isDirty="True" />
    </scenes></device>"""
    exported = e64pro.document(e64pro.export_configuration(payload))
    assert [slot.get("isDirty") for slot in exported.findall("scenes/Scene")] == [
        "True",
        "False",
    ]
    assert [
        slot.get("isDirty") for slot in e64pro.document(payload).findall("scenes/Scene")
    ] == ["False", "True"]


@pytest.mark.parametrize("app_id", ["M-00EF_A-DA11-22-A545", "M-0048_A-DA11-21-9400"])
def test_service_undo_export_and_reimport(tmp_path, monkeypatch, app_id):
    sample = parse_application_xml(
        (ROOT / "packages/download/tests/fixtures/powertool/21.xml").read_bytes(),
        "M-0007",
    )[0]
    app = Application(
        replace(sample.program, id=app_id), sample.version, app_id.split("_")[0]
    )
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "fixture.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    try:
        node = project.add_device("P-1", "HP-1", "e64 Pro", app)

        def device():
            return project.find_device_by_node_id(node)

        project.persist_device_blob(device(), NAME, PAYLOAD)
        before = project.cursor
        op = e64pro.Edit("scenes", "0", "colour", 0, "2", "2850")
        project.edit_e64pro(device(), PAYLOAD, op)
        changed = project.device_binary_data(device(), NAME)
        assert changed == e64pro.apply(PAYLOAD, op)
        assert project.cursor == before + 1
        assert project.history()[0].display_text == M.E64_HISTORY_EDIT
        with pytest.raises(ValueError, match="changed"):
            project.edit_e64pro(device(), PAYLOAD, op)
        project.undo()
        assert project.device_binary_data(device(), NAME) == PAYLOAD
        project.redo()
        assert project.device_binary_data(device(), NAME) == changed
        export_knxproj(project.working_path, tmp_path / "copy.knxproj")
        project.close()
        import_knxproj(tmp_path / "copy.knxproj", tmp_path / "copy.xknx")
        project.open(tmp_path / "copy.xknx")
        assert project.device_binary_data(project.devices[0], NAME) == changed
        device = project.devices[0]
        cursor = project.cursor
        xml = ET.fromstring(project.export_e64pro(device))
        xml.set("IndividualAddress", "15.15.255")
        xml.set("Project", "Source project")
        scene = xml.find("scenes/Scene[@index='0']")
        assert scene is not None
        scene.set("description", "Prüfszene")
        with pytest.raises(ValueError, match="complete"):
            project.import_e64pro(device, changed, b'<device type="e64pro" />')
        with pytest.raises(ValueError, match="changed"):
            project.import_e64pro(device, PAYLOAD, ET.tostring(xml, encoding="utf-8"))
        assert project.cursor == cursor
        imported = project.import_e64pro(
            device, changed, ET.tostring(xml, encoding="utf-8")
        )
        assert project.cursor == cursor + 1
        assert project.history()[0].display_text == M.E64_HISTORY_IMPORT
        backup = e64pro.document(imported)
        assert backup.get("IndividualAddress") == device.individual_address
        assert backup.get("Project") != "Source project"
        scene = backup.find("scenes/Scene[@index='0']")
        assert scene is not None and scene.get("description") == "Prüfszene"
        assert ET.tostring(backup) == ET.tostring(
            ET.fromstring(project.export_e64pro(project.devices[0]))
        )
        project.undo()
        assert project.device_binary_data(project.devices[0], NAME) == changed
    finally:
        project.close()


@pytest.mark.parametrize(
    ("function", "value"),
    [
        ("ColourTemp", "3250"),
        ("ColourXY", "0.3450;0.3500;0.7500"),
        ("ColourRGB", "255;127;155;0"),
        ("ColourRGBW", "255;120;57;121"),
        ("ColourHSV", "0.7843;0.3686;0.7490"),
        ("ColourHSVW", "0.1194;0.8400;0.7600;255"),
    ],
)
def test_time_control_colour_edit_preserves_other_command_fields(function, value):
    data = b"""<device type="e64pro"><templates><Tpl index="0"><Commands>
      <TplCmd func="SetValue" value="20" fadeIn="VFadeIn5" time="07:15"
              weekdays="0111111"/>
    </Commands></Tpl></templates></device>"""
    converted = e64pro.apply(
        data, e64pro.Edit("templates", "0", "set", 0, "func", function)
    )
    edit = e64pro.Edit("templates", "0", "set", 0, "value", value)
    result = e64pro.document(e64pro.apply(converted, edit))
    row = result.find("templates/Tpl/Commands/TplCmd")
    assert row is not None
    assert row.attrib == {
        "func": function,
        "value": value,
        "fadeIn": "CFadeIn1",
        "time": "07:15",
        "weekdays": "0111111",
        "scaleMode": "ScaleNormal",
    }
    with pytest.raises(ValueError):
        e64pro.apply(converted, replace(edit, value="bad"))
    if function == "ColourTemp":
        legacy = converted.decode("utf-16le").replace(
            'value="3000"', 'value="3000;0;0;0"'
        )
        updated = e64pro.document(e64pro.apply(legacy.encode("utf-16le"), edit))
        row = updated.find("templates/Tpl/Commands/TplCmd")
        assert row is not None and row.get("value") == "3250;0;0;0"


def test_xml_buttons_export_and_confirm_import(tmp_path, monkeypatch):
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.display_size = imgui.ImVec2(850, 650)
        device = SimpleNamespace(
            node_id=52, individual_address="1.0.52", display_name="Test gateway"
        )
        path = tmp_path / "test.xml"
        exchange = XmlExchange()
        xml = e64pro.export_configuration(PAYLOAD)
        imports = []
        project = SimpleNamespace(
            export_e64pro=lambda _: xml,
            import_e64pro=lambda *args: imports.append(args),
        )
        monkeypatch.setattr(
            e64pro_ui.file_dialogs,
            "open_file",
            lambda *args, **kwargs: SimpleNamespace(
                ready=lambda: True, result=lambda: [str(path)]
            ),
        )
        monkeypatch.setattr(
            e64pro_ui.file_dialogs,
            "save_file",
            lambda *args, **kwargs: SimpleNamespace(
                ready=lambda: True, result=lambda: str(path)
            ),
        )
        original_button = imgui.button
        click = ""
        confirm = False

        def button(label, *args):
            result = original_button(label, *args)
            return result or label == click

        monkeypatch.setattr(imgui, "button", button)
        monkeypatch.setattr(
            e64pro_ui, "dialog_buttons", lambda *_: 0 if confirm else None
        )

        def frame():
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(600, 400))
            imgui.begin("DCA")
            exchange.render(device, PAYLOAD, project)
            imgui.end()
            imgui.render()

        click = S.E64_EXPORT_XML
        frame()
        click = ""
        frame()
        assert path.read_bytes() == xml
        click = M.E64_IMPORT_XML
        frame()
        click = ""
        frame()
        assert not imports
        confirm = True
        frame()
        assert imports == [(device, PAYLOAD, xml)]
    finally:
        imgui.destroy_context(context)


@pytest.mark.parametrize("browser", [False, True])
def test_render_all_views_at_normal_entry(tmp_path, monkeypatch, browser):
    ctx = imgui.create_context()
    try:
        io = imgui.get_io()
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.display_size = imgui.ImVec2(1500, 900)
        if browser:
            monkeypatch.setattr(web, "active_hub", WebHub(tmp_path))
        device = SimpleNamespace(
            node_id=52,
            app=SimpleNamespace(id="M-00EF_A-DA11-22-A545"),
            binary_data=[SimpleNamespace(name=NAME, data=PAYLOAD)],
        )
        panel = PluginParamsPanel(
            _on_edit=lambda *_: pytest.fail("unexpected edit"),
            _mapping_for=lambda device: mapping_for(device.app.id),
            _sections_for=lambda *_: pytest.fail("DCA must render only backup fields"),
            _e64_write=lambda *_: pytest.fail("unexpected write"),
        )
        workspace = Workspace()
        panel._e64_views[52] = workspace
        begin_tab_item = imgui.begin_tab_item
        for view in (
            "ecgs",
            "inputs",
            "scenes",
            "effects",
            "templates",
            "descriptions",
            "raw",
        ):

            def select_view(label, target=view):
                flags = (
                    imgui.TabItemFlags_.set_selected
                    if label.endswith(f"##{target}")
                    else 0
                )
                return begin_tab_item(label, flags=flags)

            monkeypatch.setattr(imgui, "begin_tab_item", select_view)
            for frame in range(3):
                if view == "scenes" and frame == 2:
                    mode, raw = (
                        ("8", "255;120;57;121") if browser else ("4", "255;127;155;0")
                    )
                    colour = Colour.parse(mode, raw)
                    assert colour is not None
                    workspace.colour_origin = ("scenes", 0, colour)
                    workspace.colour_draft = colour
                    workspace.colour_modes = (mode,)
                    workspace.open_colour = True
                imgui.new_frame()
                imgui.set_next_window_size(imgui.ImVec2(650 if browser else 1400, 800))
                imgui.begin("DCA")
                panel.render(device)
                imgui.end()
                imgui.render()
            assert imgui.get_draw_data().total_vtx_count > 0
            if view == "scenes":
                assert workspace.colour_draft is not None
    finally:
        imgui.destroy_context(ctx)


@pytest.mark.parametrize(
    ("encoded", "active_days"),
    [
        ("0000001", {0}),
        ("0000010", {1}),
        ("0000100", {2}),
        ("0001000", {3}),
        ("0010000", {4}),
        ("0100000", {5}),
        ("1000000", {6}),
        ("0011111", {0, 1, 2, 3, 4}),
        ("1100000", {5, 6}),
        ("0000000", set()),
        ("1111111", set(range(7))),
    ],
)
def test_template_weekday_checkboxes_and_xml_exchange(
    monkeypatch, encoded, active_days
):
    root = deepcopy(e64pro.document(PAYLOAD))
    slot = root.find("templates/Tpl")
    commands = slot.find("Commands")
    command = commands[0]
    commands[:] = [command]
    command.set("weekdays", encoded)
    original = ET.tostring(root)
    shown = {}
    edits = []
    clicked = ""

    def checkbox(label, value):
        if label.startswith("##day"):
            shown[int(label.removeprefix("##day"))] = value
        return (True, not value) if label == clicked else (False, value)

    def submit(action, row, field, value):
        edits.append(e64pro.Edit("templates", "0", action, row, field, value))

    monkeypatch.setattr(e64pro_ui, "checkbox", checkbox)
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.display_size = imgui.ImVec2(1400, 900)
        workspace = Workspace()

        def render():
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(1300, 800))
            imgui.begin("Template")
            workspace.editor(root, "templates", slot, {}, submit)
            imgui.end()
            imgui.render()

        render()
        assert shown == {day: day in active_days for day in range(7)}
        assert not edits
        assert ET.tostring(root) == original
        for day in range(7):
            clicked = f"##day{day}"
            edits.clear()
            render()
            assert len(edits) == 1
            updated = e64pro.apply(original, edits[0])
            expected = sum(1 << value for value in active_days ^ {day})
            for exported in (
                e64pro.export_configuration(updated),
                e64pro.export_slot(updated, "templates", "0"),
            ):
                row = ET.fromstring(exported).find(".//Commands/TplCmd")
                assert row is not None
                assert int(row.get("weekdays"), 2) == expected
            imported = e64pro.import_configuration(
                e64pro.export_configuration(updated), "1.1.5", "Test"
            )
            row = e64pro.document(imported).find("templates/Tpl/Commands/TplCmd")
            assert int(row.get("weekdays"), 2) == expected
            single_xml = e64pro.export_slot(updated, "templates", "0")
            imported = e64pro.apply(
                original,
                e64pro.Edit("templates", "0", "import", value=single_xml.decode()),
            )
            row = e64pro.document(imported).find("templates/Tpl/Commands/TplCmd")
            assert int(row.get("weekdays"), 2) == expected
    finally:
        imgui.destroy_context(context)


@pytest.mark.parametrize("confirm", [False, True])
def test_colour_popup_writes_only_after_apply(monkeypatch, confirm):
    from editor_gui.plugins.project.ui import e64pro as panel_module

    ctx = imgui.create_context()
    try:
        io = imgui.get_io()
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.display_size = imgui.ImVec2(850, 650)
        workspace = Workspace()
        writes = []
        keys = {"open": False, "close": False}
        original_tab = imgui.begin_tab_item
        original_button = imgui.button

        def tab(label):
            flags = (
                imgui.TabItemFlags_.set_selected if label.endswith("##scenes") else 0
            )
            return original_tab(label, flags=flags)

        def button(label, *args):
            result = original_button(label, *args)
            if label.endswith("##colour") and keys["open"]:
                keys["open"] = False
                return True
            if keys["close"] and label == ("Apply" if confirm else "Cancel"):
                keys["close"] = False
                return True
            return result

        monkeypatch.setattr(imgui, "begin_tab_item", tab)
        monkeypatch.setattr(imgui, "button", button)
        monkeypatch.setattr(
            panel_module, "edit_colour", lambda colour: colour.with_component(0, "2850")
        )
        root = e64pro.document(PAYLOAD)
        device = SimpleNamespace(node_id=52)
        for frame in range(8):
            keys["open"] = frame == 3
            keys["close"] = frame == 6
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(760, 590))
            imgui.begin("DCA")
            workspace.render(
                device, PAYLOAD, root, lambda _device, _data, edit: writes.append(edit)
            )
            imgui.end()
            imgui.render()
            if frame < 6:
                assert not writes
        assert not keys["close"]
        assert writes == (
            [e64pro.Edit("scenes", "0", "colour", 0, "2", "2850")] if confirm else []
        )
    finally:
        imgui.destroy_context(ctx)


@pytest.fixture(
    params=[
        ("groups", "ModuleGRP", "DCA1-Description", "Group"),
        ("ecgs", "ModuleECG", "DCE1-Description", "ECG"),
        ("mds", "ModuleMD", "DCM1-Description", "MdInput"),
        ("gis", "ModuleGI", "DCG1-Description", "GenInput"),
    ]
)
def description_project(tmp_path, monkeypatch, request):
    app_id = "M-00EF_A-DA11-22-A545"
    xml = f'''<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData><Manufacturer RefId="M-00EF"><ApplicationPrograms>
    <ApplicationProgram Id="{app_id}" Name="Descriptions" ApplicationNumber="55825" ApplicationVersion="34" ProgramType="ApplicationProgram" MaskVersion="MV-07B0" LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
    <Static><ParameterTypes><ParameterType Id="{app_id}_PT-1" Name="Description"><TypeText SizeInBit="480" /></ParameterType></ParameterTypes>
    <Parameters><Parameter Id="{app_id}_P-1" Name="DPB1-Description" ParameterType="{app_id}_PT-1" Text="Button" Value="Original button" /></Parameters>
    <ParameterRefs><ParameterRef Id="{app_id}_P-1_R-1" RefId="{app_id}_P-1" /></ParameterRefs></Static>
    <ModuleDefs><ModuleDef Id="{app_id}_MD-2" Name="ModuleGRP"><Arguments><Argument Id="{app_id}_MD-2_A-1" Name="Index" /></Arguments>
    <Static><Parameters><Parameter Id="{app_id}_MD-2_P-1" Name="DCA1-Description" ParameterType="{app_id}_PT-1" Text="Group" Value="Original group" /></Parameters>
    <ParameterRefs><ParameterRef Id="{app_id}_MD-2_P-1_R-1" RefId="{app_id}_MD-2_P-1" /></ParameterRefs></Static>
    <Dynamic><ParameterBlock Id="{app_id}_MD-2_PB-1" Text="Group"><ParameterRefRef RefId="{app_id}_MD-2_P-1_R-1" /></ParameterBlock></Dynamic></ModuleDef></ModuleDefs>
    <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app_id}_PB-1" Text="Button"><ParameterRefRef RefId="{app_id}_P-1_R-1" /></ParameterBlock>
    <Module Id="{app_id}_MD-2_M-1" RefId="{app_id}_MD-2"><NumericArg RefId="{app_id}_MD-2_A-1" Value="1" /></Module>
    <Module Id="{app_id}_MD-2_M-2" RefId="{app_id}_MD-2"><NumericArg RefId="{app_id}_MD-2_A-1" Value="2" /></Module>
    </ChannelIndependentBlock></Dynamic></ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>'''
    section, module, parameter, tag = request.param
    xml = xml.replace("ModuleGRP", module).replace("DCA1-Description", parameter)
    xml = xml.replace(
        "</ParameterTypes>",
        f'<ParameterType Id="{app_id}_PT-2" Name="Mode"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="2" /></ParameterType></ParameterTypes>',
        1,
    )
    xml = xml.replace(
        "</Parameters>",
        "".join(
            f'<Parameter Id="{app_id}_P-{i + 10}" Name="PROP-TEMPLATE_MODE.{i + 1}" ParameterType="{app_id}_PT-2" Text="Mode" Value="1" />'
            for i in range(16)
        )
        + "</Parameters>",
        1,
    )
    xml = xml.replace(
        "</ParameterRefs>",
        "".join(
            f'<ParameterRef Id="{app_id}_P-{i + 10}_R-{i + 10}" RefId="{app_id}_P-{i + 10}" />'
            for i in range(16)
        )
        + "</ParameterRefs>",
        1,
    )
    xml = xml.replace(
        "</ChannelIndependentBlock>",
        '<ParameterBlock Id="'
        + app_id
        + '_PB-99" Text="Modes">'
        + "".join(
            f'<ParameterRefRef RefId="{app_id}_P-{i + 10}_R-{i + 10}" />'
            for i in range(16)
        )
        + "</ParameterBlock></ChannelIndependentBlock>",
    )
    app = parse_application_xml(xml.encode(), "M-00EF")[0]
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "fixture.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node = project.add_device("P-1", "HP-1", "e64 Pro", app)
    project.persist_device_blob(project.find_device_by_node_id(node), NAME, PAYLOAD)
    try:
        yield project, node, section, parameter, tag
    finally:
        project.close()


@pytest.mark.parametrize("name", ["Second group", "x" * 60, "ä" * 60])
def test_bulk_description_mirrors_parameters_and_undo(description_project, name):
    project, node, section, parameter, tag = description_project
    device = project.find_device_by_node_id(node)
    edits = [
        e64pro.Edit(section, "1", "description", value=name),
        e64pro.Edit("pbs", "0", "description", value="Front door"),
    ]
    data = project.edit_e64pro(device, PAYLOAD, edits)
    current = project.find_device_by_node_id(node)
    dynamic = current.dynamic_ui
    instances = current.get_module_instances()
    group = next(i for i, _ in instances if i.startswith(current.app.id + "_MD-2_M-2"))
    ref = dynamic.find_parameter_ref("name", parameter, group)
    button = dynamic.find_parameter_ref("name", "DPB1-Description")
    assert current.get_param_value(ref) == name
    assert current.get_param_value(button) == "Front door"
    assert (
        e64pro.document(data).find(f"{section}/{tag}[@index='1']").get("description")
        == name
    )
    project.undo()
    current = project.find_device_by_node_id(node)
    assert project.device_binary_data(current, NAME) == PAYLOAD
    assert current.get_param_value(ref) == "Original group"
    assert current.get_param_value(button) == "Original button"
    project.redo()
    current = project.find_device_by_node_id(node)
    assert current.get_param_value(ref) == name
    assert current.get_param_value(button) == "Front door"


@pytest.mark.parametrize("path", ["param", "script"])
@pytest.mark.parametrize("name", ["Room", "Valid description with 25"])
def test_parameter_descriptions_update_dca_and_undo(description_project, path, name):
    project, node, section, parameter, tag = description_project
    device = project.find_device_by_node_id(node)
    instance = next(
        i
        for i, _ in device.get_module_instances()
        if i.startswith(device.app.id + "_MD-2_M-2")
    )
    ref = device.dynamic_ui.find_parameter_ref("name", parameter, instance)
    button = device.dynamic_ui.find_parameter_ref("name", "DPB1-Description")
    cursor = project.cursor
    if path == "param":
        project.edit_params(device, [(ref, name), (button, "Door")])
    else:
        changes = {
            ref: (device.get_param_value(ref), name),
            button: (device.get_param_value(button), "Door"),
        }
        device.apply_param_values({ref: name, button: "Door"})
        project.persist_script_changes(node, changes, "Descriptions")
        project.finish_script_changes(node, set())
    current = project.find_device_by_node_id(node)
    root = e64pro.document(project.device_binary_data(current, NAME))
    assert root.find(f"{section}/{tag}[@index='1']").get("description") == name
    assert root.find("pbs/BtnInput[@index='0']").get("description") == "Door"
    assert project.cursor == cursor + 1
    project.undo()
    current = project.find_device_by_node_id(node)
    assert project.device_binary_data(current, NAME) == PAYLOAD
    assert current.get_param_value(ref) == "Original group"
    project.redo()
    current = project.find_device_by_node_id(node)
    assert current.get_param_value(ref) == name


def test_invalid_bulk_description_is_atomic(description_project):
    project, node, *_ = description_project
    device = project.find_device_by_node_id(node)
    before = project.cursor
    edits = [
        e64pro.Edit("groups", "0", "description", value="Good"),
        e64pro.Edit("pbs", "0", "description", value="x" * 61),
    ]
    with pytest.raises(ValueError):
        project.edit_e64pro(device, PAYLOAD, edits)
    assert project.cursor == before
    assert (
        project.device_binary_data(project.find_device_by_node_id(node), NAME)
        == PAYLOAD
    )


def test_multibyte_description_checks_parameter_capacity_atomically(
    description_project, monkeypatch
):
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI

    project, node, section, *_ = description_project
    monkeypatch.setattr(DynamicUI, "text_encoding", property(lambda _: "utf-8"))
    device = project.find_device_by_node_id(node)
    before = project.cursor
    with pytest.raises(ValueError, match="60"):
        project.edit_e64pro(
            device,
            PAYLOAD,
            [
                e64pro.Edit(section, "1", "description", value="Valid"),
                e64pro.Edit("pbs", "0", "description", value="ä" * 31),
            ],
        )
    current = project.find_device_by_node_id(node)
    assert project.device_binary_data(current, NAME) == PAYLOAD
    assert project.cursor == before
    value = "ä" * 30
    data = project.edit_e64pro(
        current, PAYLOAD, e64pro.Edit("pbs", "0", "description", value=value)
    )
    current = project.find_device_by_node_id(node)
    ref = current.dynamic_ui.find_parameter_ref("name", "DPB1-Description")
    assert current.get_param_value(ref) == value
    assert e64pro.document(data).find("pbs/BtnInput").get("description") == value


def test_report_cache_rejects_late_result_from_closed_project(description_project):
    from xknxeditor.dali.report import DiagnosticReport, FailureSummary

    project, node, *_ = description_project
    device = project.find_device_by_node_id(node)
    report = DiagnosticReport(
        "2026-11-20T12:00:00+00:00", FailureSummary.decode(bytes(10)), ()
    )
    generation = project.generation
    cursor = project.cursor
    project.store_dali_report(device, 0, generation, report)
    assert project.dali_report(device) == report
    assert project.cursor == cursor
    project.close()
    with pytest.raises(ValueError):
        project.store_dali_report(device, 0, generation, report)
    assert project.dali_report(device) is None


async def test_report_view_stores_results_on_ui_completion(
    description_project, monkeypatch
):
    from editor_gui.plugins.project.ui.e64pro_report import ReportView
    from xknxeditor.dali.report import DiagnosticReport, FailureSummary

    project, node, *_ = description_project
    device = project.find_device_by_node_id(node)
    report = DiagnosticReport(
        "2026-11-20T12:00:00+00:00", FailureSummary.decode(bytes(10)), ()
    )
    view = ReportView()
    queued = []
    monkeypatch.setattr(imgui, "begin_disabled", lambda *a: None)
    monkeypatch.setattr(imgui, "end_disabled", lambda: None)
    monkeypatch.setattr(imgui, "button", lambda label: label == M.E64_READ_REPORT)
    monkeypatch.setattr(imgui, "text_wrapped", lambda *a: None)
    view.render(device, project, lambda *args: queued.append(args))
    assert view.busy and project.dali_report(device) is None

    async def read_report():
        return report

    await queued[0][1](SimpleNamespace(read_report=read_report))
    assert project.dali_report(device) is None
    queued[0][4]()
    assert not view.busy and project.dali_report(device) == report
    assert queued[0][5] is False


def test_report_view_queue_cancellation_releases_busy_state(
    description_project, monkeypatch
):
    from editor_gui.plugins.project.ui.e64pro_report import ReportView

    project, node, *_ = description_project
    device = project.find_device_by_node_id(node)
    view = ReportView()
    monkeypatch.setattr(imgui, "begin_disabled", lambda *a: None)
    monkeypatch.setattr(imgui, "end_disabled", lambda: None)
    monkeypatch.setattr(imgui, "button", lambda label: label == M.E64_READ_REPORT)
    monkeypatch.setattr(imgui, "text_wrapped", lambda *a: None)
    view.render(device, project, lambda *args: args[4]())
    assert not view.busy and project.dali_report(device) is None


@pytest.mark.parametrize("browser", [False, True])
def test_diagnostic_report_render_and_export(tmp_path, monkeypatch, browser):
    from editor_gui.plugins.project.ui.e64pro_report import ReportView
    from xknxeditor.dali.report import DiagnosticReport, EmergencyTest, FailureSummary

    ctx = imgui.create_context()
    try:
        io = imgui.get_io()
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.display_size = imgui.ImVec2(1000, 700)
        if browser:
            monkeypatch.setattr(web, "active_hub", WebHub(tmp_path))
        test = EmergencyTest.decode(
            0,
            0,
            bytes([127, 1, 16, 0, 16, 23, 45, 20, 11, 26]),
            bytes([0xC7, 1, 2, 3, 0]),
        )
        report = DiagnosticReport(
            "2026-11-20T12:00:00+00:00", FailureSummary.decode(bytes(10)), (test,)
        )
        device = SimpleNamespace(
            node_id=52,
            individual_address="1.1.1",
            app=SimpleNamespace(id="M-00EF_A-DA11-22-A545"),
            binary_data=[SimpleNamespace(name=NAME, data=PAYLOAD)],
        )
        project = SimpleNamespace(dali_report=lambda _: report)
        view = ReportView()
        from editor_gui.plugins.project.ui import e64pro_report

        path = tmp_path / "report.xml"
        monkeypatch.setattr(
            e64pro_report.file_dialogs,
            "save_file",
            lambda *a, **kw: SimpleNamespace(
                ready=lambda: True, result=lambda: str(path)
            ),
        )
        original = imgui.button
        click = True

        def button(label):
            result = original(label)
            return result or (click and label == S.E64_EXPORT_XML)

        monkeypatch.setattr(imgui, "button", button)
        for _ in range(3):
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(650 if browser else 990, 680))
            imgui.begin("DCA")
            view.render(device, project, lambda *a: pytest.fail("unexpected bus read"))
            imgui.end()
            imgui.render()
            click = False
        xml = ET.fromstring(path.read_bytes())
        assert xml.find("TestResults/Test").get("ecg-index") == "1"
        assert xml.find("TestResults/Test").get("fail-delay") == "True"
    finally:
        imgui.destroy_context(ctx)


def test_blob_edits_preserve_attachment_metadata(description_project):
    project, node, *_ = description_project
    device = project.find_device_by_node_id(node)
    entry = next(e for e in device.binary_data if e.name == NAME)
    # Seed attachment metadata, then alternate edits with and without parameter mirrors.
    project._svc.upsert_device_binary_data(
        project._pid, node, NAME, PAYLOAD, ref_id="R-1", do_not_copy=True
    )
    project._refresh_device(node)
    current = project.find_device_by_node_id(node)
    data = project.edit_e64pro(
        current, PAYLOAD, e64pro.Edit("scenes", "0", "description", value="Updated")
    )
    current = project.find_device_by_node_id(node)
    entry = next(e for e in current.binary_data if e.name == NAME)
    assert entry.ref_id == "R-1" and entry.do_not_copy
    assert entry.data == data
    changed = project.edit_e64pro(
        current, data, e64pro.Edit("pbs", "0", "description", value="Mirror")
    )
    current = project.find_device_by_node_id(node)
    entry = next(e for e in current.binary_data if e.name == NAME)
    assert entry.ref_id == "R-1" and entry.do_not_copy
    assert entry.data == changed
    project.undo()
    current = project.find_device_by_node_id(node)
    entry = next(e for e in current.binary_data if e.name == NAME)
    assert entry.ref_id == "R-1" and entry.do_not_copy
    assert entry.data == data


def test_bus_scene_persistence_uses_latest_blob_and_is_undoable(description_project):
    from xknxeditor.app.programming_dali import persist_dali_backup
    from xknxeditor.dali.model import DaliBusState, Scene, SceneValue

    project, node, *_ = description_project
    stale = project.find_device_by_node_id(node)
    changed = project.edit_e64pro(
        stale, PAYLOAD, e64pro.Edit("scenes", "0", "description", value="Updated scene")
    )
    cursor = project.cursor
    assert persist_dali_backup(
        project,
        stale,
        DaliBusState(0),
        [],
        [Scene(0, values=[SceneValue(0, 0, 128)])],
        0,
        label="Program scenes",
    )
    current = project.find_device_by_node_id(node)
    root = e64pro.document(project.device_binary_data(current, NAME))
    scene = root.find("scenes/Scene[@index='0']")
    assert scene.get("description") == "Updated scene"
    assert scene.find("SceneItem[@itemindex='0']").get("value") == "50"
    assert scene.find("SceneItem[@itemindex='0']").get("color") == "3000"
    assert len(scene) == 3
    assert project.cursor == cursor + 1
    project.undo()
    assert (
        project.device_binary_data(project.find_device_by_node_id(node), NAME)
        == changed
    )


@pytest.mark.parametrize("path", ["full", "single", "edit", "param", "script"])
def test_template_mode_sync_is_one_undo_step(description_project, path):
    project, node, *_ = description_project
    device = project.find_device_by_node_id(node)
    ref = device.dynamic_ui.find_parameter_ref("name", "PROP-TEMPLATE_MODE.1")
    assert ref is not None and device.get_param_value(ref) == "1"
    root = deepcopy(e64pro.document(PAYLOAD))
    root.find("templates/Tpl").set("mode", "Controlled")
    cursor = project.cursor
    if path == "full":
        project.import_e64pro(device, PAYLOAD, ET.tostring(root))
    elif path == "single":
        project.edit_e64pro(
            device,
            PAYLOAD,
            e64pro.Edit(
                "templates",
                "0",
                "import",
                value=ET.tostring(root.find("templates/Tpl"), encoding="unicode"),
            ),
        )
    elif path == "edit":
        project.edit_e64pro(
            device,
            PAYLOAD,
            e64pro.Edit("templates", "0", "header", field="mode", value="Controlled"),
        )
    elif path == "param":
        project.edit_params(device, [(ref, "2")])
    else:
        device.apply_param_values({ref: "2"})
        project.persist_script_changes(node, {ref: ("1", "2")}, "Mode")
        project.finish_script_changes(node, set())
    current = project.find_device_by_node_id(node)
    assert current.get_param_value(ref) == "2"
    assert project.device_binary_data(current, NAME).startswith(
        "<device ".encode("utf-16-le")
    )
    assert (
        e64pro.document(project.device_binary_data(current, NAME))
        .find("templates/Tpl")
        .get("mode")
        == "Controlled"
    )
    assert project.cursor == cursor + 1
    project.undo()
    current = project.find_device_by_node_id(node)
    assert current.get_param_value(ref) == "1"
    assert project.device_binary_data(current, NAME) == PAYLOAD
    project.redo()
    current = project.find_device_by_node_id(node)
    assert current.get_param_value(ref) == "2"
    assert (
        e64pro.document(project.device_binary_data(current, NAME))
        .find("templates/Tpl")
        .get("mode")
        == "Controlled"
    )


@pytest.mark.parametrize("path", ["full", "single"])
def test_reimport_repairs_mode_mismatch_even_with_identical_xml(
    description_project, path
):
    project, node, *_ = description_project
    device = project.find_device_by_node_id(node)
    ref = device.dynamic_ui.find_parameter_ref("name", "PROP-TEMPLATE_MODE.1")
    project._svc.set_parameters(project._pid, node, [(ref, "0")])
    project._refresh_device(node)
    device = project.find_device_by_node_id(node)
    if path == "full":
        project.import_e64pro(device, PAYLOAD, e64pro.export_configuration(PAYLOAD))
    else:
        project.edit_e64pro(
            device,
            PAYLOAD,
            e64pro.Edit(
                "templates",
                "0",
                "import",
                value=e64pro.export_slot(PAYLOAD, "templates", "0").decode(),
            ),
        )
    assert project.find_device_by_node_id(node).get_param_value(ref) == "1"


@pytest.mark.parametrize("section", ["scenes", "templates"])
def test_slot_import_does_not_overwrite_unrelated_parameters(
    description_project, section
):
    project, node, *_ = description_project
    device = project.find_device_by_node_id(node)
    button = device.dynamic_ui.find_parameter_ref("name", "DPB1-Description")
    mode = device.dynamic_ui.find_parameter_ref("name", "PROP-TEMPLATE_MODE.2")
    project._svc.set_parameters(
        project._pid, node, [(button, "Keep button"), (mode, "2")]
    )
    project._refresh_device(node)
    device = project.find_device_by_node_id(node)
    project.edit_e64pro(
        device,
        PAYLOAD,
        e64pro.Edit(
            section,
            "0",
            "import",
            value=e64pro.export_slot(PAYLOAD, section, "0").decode(),
        ),
    )
    current = project.find_device_by_node_id(node)
    assert current.get_param_value(button) == "Keep button"
    assert current.get_param_value(mode) == "2"


def test_mode_database_failure_rolls_back_blob_parameter_and_live_cache(
    description_project, monkeypatch
):
    project, node, *_ = description_project
    device = project.find_device_by_node_id(node)
    ref = device.dynamic_ui.find_parameter_ref("name", "PROP-TEMPLATE_MODE.1")
    cursor = project.cursor

    def fail(*args, **kwargs):
        raise RuntimeError("store failed")

    monkeypatch.setattr(project._svc, "set_parameters", fail)
    with pytest.raises(RuntimeError, match="store failed"):
        project.edit_params(device, [(ref, "2")])
    current = project.find_device_by_node_id(node)
    assert current.get_param_value(ref) == "1"
    assert project.device_binary_data(current, NAME) == PAYLOAD
    assert project.cursor == cursor


@pytest.mark.parametrize("func", ["CallScene", "CallEffect"])
def test_template_call_selector_uses_zero_based_values_and_effect_action(
    monkeypatch, func
):
    data = e64pro.apply(PAYLOAD, e64pro.Edit("templates", "0", "set", 0, "func", func))
    root = e64pro.document(data)
    slot = e64pro.slot_element(root, "templates", "0")
    choices_seen = {}
    writes = []

    def pick(label, current, choices):
        choices_seen[label] = choices
        if label == "##value":
            return "15"
        if label == "##effect-action":
            return "ScaleNoneEffectStart"
        return current

    monkeypatch.setattr(e64pro_ui, "pick", pick)
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.display_size = imgui.ImVec2(1400, 900)
        workspace = Workspace()
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(1300, 800))
        imgui.begin("Template")
        workspace.editor(root, "templates", slot, {}, lambda *args: writes.append(args))
        imgui.end()
        imgui.render()
        assert choices_seen["##value"]["15"].startswith("16:")
        assert ("set", 0, "value", "15") in writes
        assert {"CallScene", "CallEffect"} <= choices_seen["##func"].keys()
        assert "Controlled" in choices_seen[S.E64_MODE]
        if func == "CallEffect":
            assert ("set", 0, "scaleMode", "ScaleNoneEffectStart") in writes
    finally:
        imgui.destroy_context(context)


def test_mode_import_updates_hidden_internal_parameter(
    description_project, monkeypatch
):
    project, node, *_ = description_project
    device = project.find_device_by_node_id(node)
    ref = device.dynamic_ui.find_parameter_ref("name", "PROP-TEMPLATE_MODE.1")
    original = device.change_param_values

    def visible_edits(edits, **kwargs):
        assert all(key != ref for key, _ in edits)
        return original(edits, **kwargs)

    monkeypatch.setattr(
        type(device),
        "change_param_values",
        lambda self, edits, **kw: visible_edits(edits, **kw),
    )
    root = deepcopy(e64pro.document(PAYLOAD))
    root.find("templates/Tpl").set("mode", "Controlled")
    project.import_e64pro(device, PAYLOAD, ET.tostring(root))
    assert project.find_device_by_node_id(node).get_param_value(ref) == "2"


@pytest.mark.parametrize("format", ["xml", "txt"])
@pytest.mark.parametrize("browser", [False, True])
def test_description_file_dialog_exchange(tmp_path, monkeypatch, format, browser):
    from editor_gui import web
    from editor_gui.web.server import WebHub
    from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro_descriptions import (
        export_descriptions,
    )

    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.display_size = imgui.ImVec2(850, 650)
        if browser:
            monkeypatch.setattr(web, "active_hub", WebHub(tmp_path))
        device = SimpleNamespace(
            node_id=52, individual_address="1.0.52", display_name="Gateway"
        )
        path = tmp_path / ("descriptions." + format)
        exchange = XmlExchange(descriptions=True, format=format)
        edits = []
        project = SimpleNamespace(edit_e64pro=lambda *args: edits.append(args))
        for name in ["open_file", "save_file"]:
            monkeypatch.setattr(
                e64pro_ui.file_dialogs,
                name,
                lambda *args, op=name, **kw: SimpleNamespace(
                    ready=lambda: True,
                    result=lambda: [str(path)] if op == "open_file" else str(path),
                ),
            )
        original = imgui.button
        click = ""
        confirm = False
        monkeypatch.setattr(
            imgui,
            "button",
            lambda label, *args: original(label, *args) or label == click,
        )
        monkeypatch.setattr(
            e64pro_ui, "dialog_buttons", lambda *_: 0 if confirm else None
        )

        def frame():
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(450 if browser else 800, 600))
            imgui.begin("DCA")
            exchange.render(device, PAYLOAD, project, ("groups", ""))
            imgui.end()
            imgui.render()

        click = S.E64_EXPORT_DESCRIPTIONS
        frame()
        click = ""
        frame()
        assert path.read_bytes() == export_descriptions(PAYLOAD, "groups", format)
        click = S.E64_IMPORT_DESCRIPTIONS
        frame()
        click = ""
        frame()
        assert not edits
        confirm = True
        frame()
        assert len(edits) == 1
        assert edits[0][:2] == (device, PAYLOAD)
        operation = edits[0][2]
        assert (
            operation.section == "groups" and operation.action == "import_descriptions"
        )
        assert operation.field == format
        assert e64pro.apply(PAYLOAD, operation) == PAYLOAD
    finally:
        imgui.destroy_context(context)


_READ_ONLY = (
    "M-0064_A-7311-21-35AD-O00EF",
    "M-006C_A-C031-21-DA28-O00EF",
    "M-019C_A-C031-21-9348-O00EF",
    "M-0077_A-DA11-21-A287-O00EF",
)


@pytest.mark.parametrize("app_id", _READ_ONLY)
def test_a_read_only_gateway_keeps_its_saved_data(tmp_path, monkeypatch, app_id):
    app = _with_template_modes(app_id)
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "fixture.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    try:
        node = project.add_device("P-1", "HP-1", "Gateway", app)
        project.persist_device_blob(project.find_device_by_node_id(node), NAME, PAYLOAD)
        device = project.find_device_by_node_id(node)

        # A parameter that the saved data mirrors changes alone.
        ref = device.dynamic_ui.find_parameter_ref("name", "PROP-TEMPLATE_MODE.1")
        project.edit_params(device, [(ref, "2")])
        device = project.find_device_by_node_id(node)
        assert device.get_param_value(ref) == "2"
        cursor = project.cursor

        root = e64pro.document(PAYLOAD)
        scene = ET.tostring(root.find("scenes/Scene"), encoding="unicode")
        effect = ET.tostring(root.find("effects/Effect"), encoding="unicode")
        template = ET.tostring(root.find("templates/Tpl"), encoding="unicode")
        for edit in (
            e64pro.Edit("scenes", "0", "header", field="knxScene", value="7"),
            e64pro.Edit("effects", "1", "add", target="groups", index="0"),
            e64pro.Edit("templates", "0", "clear"),
            e64pro.Edit("gis", "0", "assign", row=0, index=""),
            e64pro.Edit("groups", "0", "description", value="Hall"),
            e64pro.Edit("groups", "", "clear_descriptions"),
            e64pro.Edit("groups", "", "import_descriptions", field="txt", value="Hall"),
            e64pro.Edit("scenes", "1", "import", value=scene),
            e64pro.Edit("effects", "1", "import", value=effect),
            e64pro.Edit("templates", "1", "import", value=template),
        ):
            for edits in (edit, [edit]):
                with pytest.raises(ValueError, match="not supported"):
                    project.edit_e64pro(device, PAYLOAD, edits)
        with pytest.raises(ValueError, match="not supported"):
            project.import_e64pro(device, PAYLOAD, project.export_e64pro(device))
        with pytest.raises(ValueError, match="not supported"):
            project.apply_e64pro_readback(device, PAYLOAD, PAYLOAD)
        with pytest.raises(ValueError, match="read-only"):
            project.persist_dali_backup(device, NAME, PAYLOAD, strict=True)
        plugin = ProjectPlugin.__new__(ProjectPlugin)
        plugin._api = SimpleNamespace(project=project)
        with pytest.raises(ValueError, match="read-only"):
            plugin.handle_param_change(
                device,
                f"dali_backup:{NAME}:groups:0:description",
                "Hall",
                raise_on_error=True,
            )
        assert project.cursor == cursor
        device = project.find_device_by_node_id(node)
        assert project.device_binary_data(device, NAME) == PAYLOAD

        # Nor is anything imported when nothing is saved yet.
        node = project.add_device("P-1", "HP-1", "Without", app)
        device = project.find_device_by_node_id(node)
        with pytest.raises(ValueError, match="not supported"):
            project.import_e64pro(device, None, e64pro.export_configuration(PAYLOAD))
        assert not project.find_device_by_node_id(node).binary_data
    finally:
        project.close()


def _with_template_modes(app_id):
    """An application with the parameter of the first time control's mode."""
    manufacturer = app_id.split("_")[0]
    return parse_application_xml(
        f'''<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData><Manufacturer RefId="{manufacturer}"><ApplicationPrograms>
    <ApplicationProgram Id="{app_id}" Name="Modes" ApplicationNumber="1" ApplicationVersion="33" ProgramType="ApplicationProgram" MaskVersion="MV-07B0" LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
    <Static><ParameterTypes><ParameterType Id="{app_id}_PT-2" Name="Mode"><TypeNumber Type="unsignedInt" SizeInBit="8" minInclusive="0" maxInclusive="2" /></ParameterType></ParameterTypes>
    <Parameters><Parameter Id="{app_id}_P-10" Name="PROP-TEMPLATE_MODE.1" ParameterType="{app_id}_PT-2" Text="Mode" Value="1" /></Parameters>
    <ParameterRefs><ParameterRef Id="{app_id}_P-10_R-10" RefId="{app_id}_P-10" /></ParameterRefs></Static>
    <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app_id}_PB-1" Text="Modes"><ParameterRefRef RefId="{app_id}_P-10_R-10" /></ParameterBlock></ChannelIndependentBlock></Dynamic>
    </ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>'''.encode(),
        manufacturer,
    )[0]
