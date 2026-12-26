"""Synthetic parameter application: pages, memory, persistence and undo."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from editor_gui.device import Device
from editor_gui.gira_gateway import (
    configuration,
    edit_configuration,
    parameter_refs,
    sync_inventory,
    sync_scene,
)
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.dali.gira_gateway import GiraGatewayBusState
from xknxeditor.dali.gira_gateway_model import (
    RETAIN_COLOUR,
    GiraGatewayEcg,
    GiraGatewaySceneValue,
)
from xknxeditor.dali.profiles import GIRA_R3, GIRA_TW, GiraGatewayProfile
from xknxeditor.prod import Application, parse_application_xml
from xknxeditor.prod.parser_v2.ui import UiParameter, UiParameterBlock, UiTab

APP = "M-0008_A-C020-12-1234"


def ref(n: int) -> str:
    return f"{APP}_P-{n}_R-{n}"


def synthetic_application(
    extra: Mapping[int, str] | None = None,
    *,
    profile: GiraGatewayProfile = GIRA_TW,
    objects: bool = False,
    object_size: str = "1 Byte",
    conditional_object: bool = False,
    dummy_page: bool = False,
) -> Application:
    manufacturer = f"M-{profile.manufacturer:04X}"
    app_id = (
        f"{manufacturer}_A-{profile.application_number:04X}-{profile.version:02X}-1234"
    )

    def reference(n: int) -> str:
        return f"{app_id}_P-{n}_R-{n}"

    defaults = {
        65014: "4",
        65015: "255",
        1123: "1",
        2123: "0",
        1163: "0",
        2163: "0",
        1100: "0",
        1300: "0",
        700: "0",
        735: "0",
        65046: "0",
        1301: "0",
        1302: "0",
        1303: "5",
        1313: "256",
        1314: "3",
        1315: "135",
        65221: "1",
        65212: "1",
        65301: "0",
        65024: "0",
        65026: "0",
        65047: "0",
        1602: "0",
        1609: "0",
        1642: "0",
        301033: "0",
        1610: "173",
        301001: "2700",
        741: "1",
    }
    defaults.update(GiraGatewayEcg(1).parameters())
    defaults.update(GiraGatewayEcg(2).parameters())
    defaults[1101] = "Desk"
    defaults.update(extra or {})
    if not profile.tunable_white:
        defaults = {n: v for n, v in defaults.items() if n < 65100}
    if profile.classic:
        defaults = {
            n: v
            for n, v in defaults.items()
            if n < 33000
            and n not in (1163, 2163, 1597, 2597, 1598, 2598)
            and not 26700 < n < 28800
        }
    if dummy_page:
        defaults[700] = ""
    text_ids = {
        n
        for n in defaults
        if 400 < n <= 464
        or 15700 < n <= 15716
        or (n > 1000 and n % 1000 in (101, 141, 601))
    }
    params, refs = [], []
    for n, value in defaults.items():
        kind = "D" if dummy_page and n == 700 else "T" if n in text_ids else "N"
        hidden = n in (700, 1100, 1300, 735, 65046, 1313, 1314, 1315)
        memory = (
            f'<Memory CodeSegment="{app_id}_AS-0000" Offset="{(n - 1313) * 4}" BitOffset="0" />'
            if n in (1313, 1314, 1315)
            else ""
        )
        params.append(
            f'<Parameter Id="{app_id}_P-{n}" Name="Field{n}" Text="Field {n}" Value="{value}" ParameterType="{app_id}_PT-{kind}" Access="{"None" if hidden else "ReadWrite"}">{memory}</Parameter>'
        )
        refs.append(f'<ParameterRef Id="{reference(n)}" RefId="{app_id}_P-{n}" />')
    visible = "".join(
        f'<ParameterRefRef RefId="{reference(n)}" />'
        for n in defaults
        if n not in (700, 1100, 1300, 735, 65046)
    )
    xml = f'''<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData><Manufacturer RefId="{manufacturer}"><ApplicationPrograms>
      <ApplicationProgram Id="{app_id}" ApplicationNumber="{profile.application_number}" ApplicationVersion="{profile.version}" ProgramType="ApplicationProgram" MaskVersion="MV-{profile.mask_version:04X}" Name="Test" LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static><Code><AbsoluteSegment Id="{app_id}_AS-0000" Name="Data" Address="0" Size="12" /></Code>
      <ParameterTypes><ParameterType Id="{app_id}_PT-N" Name="Number"><TypeNumber SizeInBit="32" Type="unsignedInt" minInclusive="0" maxInclusive="4294967295" /></ParameterType><ParameterType Id="{app_id}_PT-T" Name="Text"><TypeText SizeInBit="160" /></ParameterType></ParameterTypes>
      <Parameters>{"".join(params)}</Parameters><ParameterRefs>{"".join(refs)}</ParameterRefs>
      <Options DownloadInvisibleParameters="Background" /></Static>
      <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app_id}_PB-1" ParamRefId="{reference(700)}">{visible}</ParameterBlock></ChannelIndependentBlock></Dynamic>
      </ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>'''
    if objects:
        xml = xml.replace(
            "<Options ",
            f'''<ComObjectTable><ComObject Id="{app_id}_O-17" Name="Light" Text="Light" FunctionText="Value" Number="17" ObjectSize="{object_size}" CommunicationFlag="Enabled" ReadFlag="Enabled" WriteFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled" DatapointType="DPST-5-1" /></ComObjectTable><ComObjectRefs><ComObjectRef Id="{app_id}_O-17_R-17" RefId="{app_id}_O-17" /></ComObjectRefs><Options ''',
        )
        object_ref = f'<ComObjectRefRef RefId="{app_id}_O-17_R-17" />'
        if conditional_object:
            object_ref = f'<choose ParamRefId="{reference(735)}"><when test="0">{object_ref}</when></choose>'
        xml = xml.replace(
            "</ChannelIndependentBlock>",
            object_ref + "</ChannelIndependentBlock>",
        )
    if dummy_page:
        xml = xml.replace(
            "</ParameterTypes>",
            f'<ParameterType Id="{app_id}_PT-D" Name="Page"><TypeNone /></ParameterType></ParameterTypes>',
        )
    return parse_application_xml(xml.encode(), manufacturer)[0]


def add_device(project: ProjectService) -> Device:
    node_id = project.add_device("P-1", "HP-1", "TW", synthetic_application())
    assert node_id is not None
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    return device


@pytest.mark.parametrize("structured", [False, True])
def test_link_loss_requires_confirmation_without_partial_edit(
    project: ProjectService, structured: bool
) -> None:
    from editor_gui.native_pages import (
        NativeConfirmationRequired,
        confirmed_native_changes,
    )

    node_id = project.add_device(
        "P-1",
        "HP-1",
        "TW",
        synthetic_application(objects=True, conditional_object=True),
    )
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    co = device.get_visible_com_objects()[0]
    assert co.db_id is not None
    ga = project.create_group_address_value(2051)
    assert ga is not None
    project.link_com_object_to_ga(co.db_id, ga)
    before, history = configuration(device), len(project.history())

    def edit() -> None:
        if structured:
            edit_configuration(
                project, device, action="parameters", parameters={735: "1"}
            )
        else:
            project.set_param(device, ref(735), "1")

    with pytest.raises(NativeConfirmationRequired, match="associations"):
        edit()
    assert len(project.history()) == history
    assert configuration(device) == before
    assert device.param_inputs == {}
    assert project.get_links_for_com_object(co.db_id)
    with confirmed_native_changes():
        edit()
    assert len(project.history()) == history + 1
    assert not project.get_links_for_com_object(co.db_id)
    assert project.undo()
    restored = project.find_device_by_node_id(node_id)
    assert restored is not None and configuration(restored) == before
    assert project.get_links_for_com_object(co.db_id)


@pytest.mark.parametrize("include_associations", [True, False])
def test_manufacturer_xml_restores_values_associations_and_undo(
    project: ProjectService,
    include_associations: bool,
) -> None:
    from dataclasses import replace

    from editor_gui.gira_gateway import export_xml, import_xml
    from xknxeditor.dali.gira_xml import parse

    node_id = project.add_device(
        "P-1", "HP-1", "TW", synthetic_application(objects=True)
    )
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    co = device.get_visible_com_objects()[0]
    assert co.db_id is not None
    first = project.create_group_address_value(2051)
    second = project.create_group_address_value(2052)
    assert first is not None and second is not None
    project.link_com_object_to_ga(co.db_id, first)
    project.link_com_object_to_ga(co.db_id, second, is_sending=True)
    exported = export_xml(project, device)
    document = parse(exported)
    assert document.objects[0].addresses == ("1/0/4", "1/0/3")
    project.edit_params(device, [(ref(1101), "Changed")])
    for link in project.get_links_for_com_object(co.db_id):
        project.unlink_com_object_from_ga(link.id)
    project.set_flag(device, co.id, "transmit", False)
    before = configuration(device)
    import_xml(project, device, exported, include_associations=include_associations)
    restored = project.find_device_by_node_id(node_id)
    assert restored is not None
    assert configuration(restored)[1101] == "Desk"
    assert parse(export_xml(project, restored)).objects == tuple(
        obj if include_associations else replace(obj, addresses=())
        for obj in document.objects
    )
    assert project.undo()
    restored = project.find_device_by_node_id(node_id)
    assert restored is not None
    assert configuration(restored) == before
    assert not project.get_links_for_com_object(co.db_id)
    assert not restored.get_visible_com_objects()[0].flags.transmit


def test_hager_gateway_is_edited_and_exports_its_own_manufacturer(
    project: ProjectService,
) -> None:
    from dataclasses import replace

    from editor_gui.gira_gateway import export_xml, import_xml
    from xknxeditor.dali.gira_xml import parse, serialize
    from xknxeditor.dali.profiles import gira_gateway_profile

    hager = gira_gateway_profile("M-0009_A-C020-11-FB62-O000A")
    assert hager is not None
    node_id = project.add_device(
        "P-1", "HP-1", "TYA670W", synthetic_application(profile=hager)
    )
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    edit_configuration(project, device, action="parameters", parameters={1303: "30"})
    values = configuration(device)
    # The fade time is stored in hidden parameters, which only the profile works out.
    assert values[1303] == "30" and values[1313] != "256"
    document = parse(export_xml(project, device))
    assert (document.manufacturer, document.application, document.version) == (
        9,
        0xC020,
        0x11,
    )
    edit_configuration(project, device, action="parameters", parameters={1303: "5"})
    import_xml(project, device, serialize(document))
    assert configuration(device) == values
    with pytest.raises(ValueError, match="does not match"):
        import_xml(project, device, serialize(replace(document, manufacturer=8)))


@pytest.mark.parametrize("conflict_from_link", [False, True])
def test_xml_format_conflicts_keep_valid_links_and_undo(
    project: ProjectService, conflict_from_link: bool
) -> None:
    from editor_gui.gira_gateway import import_xml
    from xknxeditor.dali.gira_xml import GatewayXml, ObjectAssociation, serialize

    node_id = project.add_device(
        "P-1", "HP-1", "TW", synthetic_application(objects=True)
    )
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    co = device.get_visible_com_objects()[0]
    assert co.db_id is not None
    good = project.create_group_address_value(2051)
    bad = project.create_group_address_value(2052)
    assert good is not None and bad is not None
    project.set_group_address_dpt(good, "DPST-5-3")
    if conflict_from_link:
        other_id = project.add_device(
            "P-1",
            "HP-2",
            "Other",
            synthetic_application(objects=True, object_size="2 Bytes"),
        )
        other = project.find_device_by_node_id(other_id)
        assert other is not None
        other_co = other.get_visible_com_objects()[0]
        assert other_co.db_id is not None
        project.link_com_object_to_ga(other_co.db_id, bad)
        project.set_group_address_dpt(bad, None)
    else:
        project.set_group_address_dpt(bad, "DPST-9-1")
    before, history = configuration(device), len(project.history())
    result = import_xml(
        project,
        device,
        serialize(
            GatewayXml(
                49184,
                18,
                8,
                {"Group1": {1101: "Imported"}},
                (ObjectAssociation(17, 4, ("1/0/3", "1/0/4"), 5, 1),),
            )
        ),
    )
    assert result.rejected_associations == ("17: 1/0/4",)
    assert "data format conflict" in result.message
    assert [a.group_address_id for a in project.get_links_for_com_object(co.db_id)] == [
        good
    ]
    current = project.find_device_by_node_id(node_id)
    assert current is not None and configuration(current)[1101] == "Imported"
    assert len(project.history()) == history + 1
    assert project.undo()
    current = project.find_device_by_node_id(node_id)
    assert current is not None and configuration(current) == before
    assert project.get_links_for_com_object(co.db_id) == []


def test_xml_unavailable_object_is_reported_without_discarding_parameters(
    project: ProjectService,
) -> None:
    from editor_gui.gira_gateway import import_xml
    from xknxeditor.dali.gira_xml import GatewayXml, ObjectAssociation, serialize

    device = add_device(project)
    before, history = configuration(device), len(project.history())
    data = serialize(
        GatewayXml(
            49184,
            18,
            8,
            {"Group1": {1101: "Replacement"}},
            (ObjectAssociation(999, 4),),
        )
    )
    result = import_xml(project, device, data)
    assert result.rejected_associations == ("999: ",)
    assert "Could not import" in result.message
    restored = project.find_device_by_node_id(device.node_id)
    assert restored is not None
    assert configuration(restored)[1101] == "Replacement"
    assert len(project.history()) == history + 1
    assert project.undo()
    restored = project.find_device_by_node_id(device.node_id)
    assert restored is not None
    assert configuration(restored) == before


def test_xml_import_removes_configuration_and_links_absent_from_file(
    project: ProjectService,
) -> None:
    from editor_gui.gira_gateway import import_xml
    from xknxeditor.dali.gira_xml import GatewayXml, serialize

    node_id = project.add_device(
        "P-1", "HP-1", "TW", synthetic_application(objects=True)
    )
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    edit_configuration(project, device, action="channel", number=2, enabled=True)
    edit_configuration(
        project,
        device,
        action="ecg",
        number=1,
        name="Extra gear",
        long_address=123,
        found_type=8,
    )
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    co = device.get_visible_com_objects()[0]
    ga_id = project.create_group_address_value(2051)
    assert co.db_id is not None and ga_id is not None
    project.link_com_object_to_ga(co.db_id, ga_id)
    before = configuration(device)
    data = serialize(
        GatewayXml(0xC020, 18, 8, {"Group1": {1123: "1", 1101: "Imported"}})
    )
    import_xml(project, device, data)
    after = project.find_device_by_node_id(node_id)
    assert after is not None
    assert configuration(after)[2123] == "0"
    assert configuration(after)[501] == "0"
    assert not project.get_links_for_com_object(co.db_id)
    assert project.undo()
    after = project.find_device_by_node_id(node_id)
    assert after is not None and configuration(after) == before
    assert len(project.get_links_for_com_object(co.db_id)) == 1


def test_report_contains_labels_values_and_escaped_user_text(
    project: ProjectService,
) -> None:
    from editor_gui.gira_gateway import export_report

    device = add_device(project)
    edit_configuration(
        project,
        device,
        action="ecg",
        number=1,
        name="<Desk & lamp>",
        groups=[1],
        device_type=8,
    )
    device = project.find_device_by_node_id(device.node_id)
    assert device is not None
    before = len(project.history())
    report = export_report(project, device)
    assert "&lt;Desk &amp; lamp&gt;" in report and "<Desk" not in report
    assert "Field 1303" in report and "<td>5</td>" in report
    assert '<meta charset="utf-8">' in report
    overview = export_report(project, device, overview=True)
    assert "&lt;Desk &amp; lamp&gt;" in overview
    assert "<td>1</td><td>&lt;Desk &amp; lamp&gt;</td><td>1</td>" in overview
    assert "Field 1303" not in overview
    assert len(project.history()) == before


def test_renumber_is_one_undo_step(project: ProjectService) -> None:
    device = add_device(project)
    edit_configuration(
        project,
        device,
        action="ecg",
        number=1,
        name="Desk",
        groups=[1],
        long_address=123,
    )
    device = project.find_device_by_node_id(device.node_id)
    assert device is not None
    before = configuration(device)
    edit_configuration(project, device, action="renumber_ecg", number=1, target=2)
    after = project.find_device_by_node_id(device.node_id)
    assert after is not None
    assert configuration(after)[402] == "Desk"
    assert configuration(after)[502] == "0"
    assert project.undo()
    after = project.find_device_by_node_id(device.node_id)
    assert after is not None and configuration(after) == before


@pytest.fixture
def project(tmp_path: Path) -> ProjectService:
    service = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "test.xknx")
    return service


def test_visible_pages_do_not_modify_shared_template() -> None:
    app = synthetic_application()
    device = Device(node_id=1, name="TW", individual_address="1.1.1", app=app)
    dyn = device.dynamic_ui
    assert dyn is not None
    assert dyn.indexer.parameters[f"{APP}_P-700"].access.value == "None"
    seen: list[UiParameter] = []

    def walk(nodes: list | tuple) -> None:
        for node in nodes:
            if isinstance(node, (UiTab, UiParameterBlock)):
                if isinstance(node, UiParameterBlock):
                    assert not node.hidden
                walk(node.children)
            elif isinstance(node, UiParameter):
                seen.append(node)

    walk(device.get_ui())
    assert {ref(65014), ref(735), ref(65046)} <= {p.ref_id for p in seen}
    assert dyn.indexer.parameters[f"{APP}_P-700"].access.value == "None"


def test_calculated_memory_persisted_and_undone_together(
    project: ProjectService,
) -> None:
    device = add_device(project)
    before = device.encode_to_memory()
    project.edit_params(device, [(ref(1303), "30")])
    assert configuration(device)[1313] == "512"
    assert configuration(device)[65015] == "0"
    image = device.encode_to_memory()[f"{APP}_AS-0000"]
    assert image == bytes.fromhex("000002000000000100000087")
    project._refresh_device(device.node_id)
    loaded = project.find_device_by_node_id(device.node_id)
    assert loaded is not None
    assert loaded.encode_to_memory() == device.encode_to_memory()
    assert project.undo()
    restored = project.find_device_by_node_id(device.node_id)
    assert restored is not None
    assert restored.encode_to_memory() == before


def test_invalid_multi_edit_is_atomic(project: ProjectService) -> None:
    device = add_device(project)
    before, count = configuration(device), len(project.history())
    with pytest.raises(ValueError):
        edit_configuration(
            project,
            device,
            action="parameters",
            parameters={1303: "30", 1101: "x" * 21},
        )
    assert configuration(device) == before
    assert len(project.history()) == count
    with pytest.raises(ValueError):
        edit_configuration(
            project, device, action="parameters", parameters={65014: "999"}
        )
    assert configuration(device) == before


def test_ecg_scene_round_trip_and_single_undo(project: ProjectService) -> None:
    device = add_device(project)
    edit_configuration(
        project,
        device,
        action="ecg",
        number=1,
        groups=[1],
        device_type=8,
        name="Reading",
        long_address=123,
    )
    assert configuration(device)[65301] == "1"
    assert project.undo()
    device = project.find_device_by_node_id(device.node_id)
    assert device is not None
    assert configuration(device)[401] == ""
    edit_configuration(project, device, action="scene", number=1)
    edit_configuration(
        project,
        device,
        action="scene_member",
        number=1,
        target=1,
        brightness=80,
        kelvin=900,
        save_brightness=True,
    )
    device = project.find_device_by_node_id(device.node_id)
    assert device is not None
    assert configuration(device)[301001] == "900"
    assert configuration(device)[741] == "0"


def test_stale_inventory_is_rejected(project: ProjectService) -> None:
    device = add_device(project)
    expected = configuration(device)
    project._refresh_device(device.node_id)
    current = project.find_device_by_node_id(device.node_id)
    assert current is not None and current is not device
    edit_configuration(project, current, action="parameters", parameters={1303: "30"})
    scan = GiraGatewayBusState(7, b"123456", (GiraGatewayEcg(1, long_address=123),))
    with pytest.raises(ValueError, match="changed"):
        sync_inventory(project, device, scan, expected=expected)
    assert configuration(device)[501] == "0"


def test_learned_scene_is_one_undo_step_and_rejects_stale_input(
    project: ProjectService,
) -> None:
    device = add_device(project)
    edit_configuration(project, device, action="scene", number=1)
    edit_configuration(
        project,
        device,
        action="scene_member",
        number=1,
        target=1,
        brightness=80,
        kelvin=2700,
    )
    current = project.find_device_by_node_id(device.node_id)
    assert current is not None
    expected = configuration(current)
    entries = (GiraGatewaySceneValue(1, 100, 3500, False, False),)
    sync_scene(project, device, 1, entries, expected=expected)
    current = project.find_device_by_node_id(device.node_id)
    assert current is not None
    assert configuration(current)[1610] == "100"
    assert configuration(current)[301001] == "3500"
    with pytest.raises(ValueError, match="changed"):
        sync_scene(project, device, 1, entries, expected=expected)
    assert project.undo()
    current = project.find_device_by_node_id(device.node_id)
    assert current is not None
    assert configuration(current) == expected


def test_resize_multiple_effects_preserves_stop_steps_and_other_effects() -> None:
    from editor_gui.gira_gateway import _effect_count_edits
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        read_effect,
        set_effects,
    )

    first = GiraGatewayEffectStep((GiraGatewayEffectValue(1, 100, 3000),))
    stop = GiraGatewayEffectStep((GiraGatewayEffectValue(1, 0, 900),))
    other = GiraGatewayEffectStep((GiraGatewayEffectValue(32, 123, 4000),))
    values = set_effects({}, {1: (first, stop), 2: (other, stop), 3: (other,)})
    values[14702] = "0"
    values.update(_effect_count_edits(values, {12701: "3", 12702: "1"}))
    assert read_effect(values, 1) == (first, GiraGatewayEffectStep(), stop)
    assert read_effect(values, 2) == (stop,)
    assert read_effect(values, 3) == (other,)
    assert values[14702] == "0"


@pytest.mark.parametrize("count", [1, 3])
def test_panel_resizes_effect_without_losing_stop_step_or_enabling_it(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    from editor_gui.plugins.project.ui import gira_gateway as ui
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        read_effect,
        set_effects,
    )

    first = GiraGatewayEffectStep((GiraGatewayEffectValue(1, 100, 3000),))
    stop = GiraGatewayEffectStep((GiraGatewayEffectValue(1, 0, 900),))
    other = GiraGatewayEffectStep((GiraGatewayEffectValue(1, 123, 4000),))
    initial = set_effects({}, {1: (first, GiraGatewayEffectStep(), stop), 2: (other,)})
    initial.update(set_effects(initial, {1: (first, stop)}))
    initial[14701] = "0"
    node_id = project.add_device("P-1", "HP-1", "TW", synthetic_application(initial))
    assert node_id is not None
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    panel = ui.GiraGatewayPanel(lambda *_: None, project)
    state = panel._state(device)
    state.values = configuration(device)
    before = dict(state.values)
    history = len(project.history())
    monkeypatch.setattr(ui, "checkbox", lambda _label, value: (False, value))
    monkeypatch.setattr(
        ui.imgui,
        "slider_int",
        lambda label, value, *_: (
            (True, count) if label == ui.S.E64_COUNT else (False, value)
        ),
    )
    panel._effects(device, state)
    assert state.error == ""
    current = project.find_device_by_node_id(node_id)
    assert current is not None
    values = configuration(current)
    expected = (stop,) if count == 1 else (first, GiraGatewayEffectStep(), stop)
    assert read_effect(values, 1) == expected
    assert read_effect(values, 2) == (other,)
    assert values[14701] == "0"
    assert len(project.history()) == history + 1
    assert project.undo()
    current = project.find_device_by_node_id(node_id)
    assert current is not None
    assert configuration(current) == before


def test_removing_last_channel_rejected_in_both_entry_points(
    project: ProjectService,
) -> None:
    device = add_device(project)
    with pytest.raises(ValueError, match="At least one"):
        edit_configuration(project, device, action="channel", number=1, enabled=False)
    with pytest.raises(ValueError, match="At least one"):
        project.edit_params(device, [(ref(1123), "0")])
    assert configuration(device)[1123] == "1"


@pytest.mark.parametrize("direct", [False, True])
def test_clearing_channel_restores_defaults_and_undo(
    project: ProjectService, direct: bool
) -> None:
    device = add_device(project)
    edit_configuration(project, device, action="channel", number=2)
    edit_configuration(project, device, action="parameters", parameters={1303: "30"})
    current = project.find_device_by_node_id(device.node_id)
    assert current is not None
    device = current
    before = configuration(device)
    if direct:
        project.edit_params(device, [(ref(1123), "0")])
    else:
        edit_configuration(project, device, action="channel", number=1, enabled=False)
    current = project.find_device_by_node_id(device.node_id)
    assert current is not None
    assert configuration(current)[1303] == "5"
    assert configuration(current)[1313] == "256"
    assert configuration(current)[1123] == "0"
    assert project.undo()
    current = project.find_device_by_node_id(device.node_id)
    assert current is not None
    assert configuration(current) == before


def test_parameter_refs_cover_declared_numbers() -> None:
    dyn = Device(
        node_id=1, name="TW", individual_address="1.1.1", app=synthetic_application()
    ).dynamic_ui
    assert dyn is not None
    assert parameter_refs(dyn)[65014] == ref(65014)


def test_direct_set_and_recalculation_use_the_same_time_encoding() -> None:
    device = Device(
        node_id=1, name="TW", individual_address="1.1.1", app=synthetic_application()
    )
    device.set_param_value(ref(1303), "30")
    assert configuration(device)[1313] == "512"
    device.apply_param_values({ref(1303): "5"})
    changes = device.recalculate_params([ref(1303)])
    assert changes[ref(1313)] == ("512", "256")
    assert configuration(device)[1314] == "3"


def test_all_panel_sections_render_with_inventory(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from imgui_bundle import imgui

    from editor_gui.plugins.project.ui import gira_gateway as ui

    device = add_device(project)
    panel = ui.GiraGatewayPanel(lambda *_: None, project)
    state = panel._state(device)
    state.scan = GiraGatewayBusState(
        7, b"123456", (GiraGatewayEcg(1, long_address=123, found_type=8),)
    )
    state.scene_readback = (
        1,
        (GiraGatewaySceneValue(1, 80, 2700, False, False),),
        configuration(device),
    )
    state.pending = "search"
    monkeypatch.setattr(ui, "collapsing_header", lambda *_args, **_kwargs: True)
    ctx = imgui.create_context()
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
    finally:
        imgui.destroy_context(ctx)


@pytest.mark.parametrize(
    ("mac", "key", "pending"),
    [
        (False, "delete", "delete"),
        (False, "backspace", ""),
        (True, "delete", "delete"),
        # The Delete key of a Mac's keyboard sends Backspace.
        (True, "backspace", "delete"),
    ],
)
def test_the_delete_key_deletes_in_the_tree_but_not_in_a_text_field(
    project: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
    mac: bool,
    key: str,
    pending: str,
) -> None:
    from imgui_bundle import imgui

    from editor_gui.plugins.project.ui import gira_gateway as ui

    device = add_device(project)
    node_id = device.node_id
    # The last channel cannot be deleted.
    edit_configuration(project, device, action="channel", number=2)
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    panel = ui.GiraGatewayPanel(lambda *_: None, project)
    state = panel._state(device)
    state.selected_item = ("channel", 1, 1)
    monkeypatch.setattr(ui, "mac_keys", lambda: mac)
    focus = ""
    real_child, real_input = imgui.begin_child, imgui.input_text

    def begin_child(*args: Any) -> bool:
        if focus == "tree":
            imgui.set_next_window_focus()
        return real_child(*args)

    def input_text(*args: Any) -> tuple[bool, str]:
        if focus == "field":
            imgui.set_keyboard_focus_here()
        return real_input(*args)

    monkeypatch.setattr(imgui, "begin_child", begin_child)
    monkeypatch.setattr(imgui, "input_text", input_text)
    ctx = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(900, 700)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures

        def frames(count: int) -> None:
            for _ in range(count):
                imgui.new_frame()
                imgui.begin("Test")
                panel._tree(device, state)
                imgui.end()
                imgui.end_frame()

        def press() -> None:
            io.add_key_event(imgui.Key[key], True)
            frames(1)
            io.add_key_event(imgui.Key[key], False)
            frames(1)

        focus = "tree"
        frames(2)
        press()
        assert state.tree_pending == pending

        # The name typed for "Rename" is edited; the channel stays.
        state.tree_pending, state.tree_name = "rename", "Desk"
        focus = "field"
        frames(2)
        focus = ""
        frames(2)
        assert io.want_text_input
        press()
        assert state.tree_pending == "rename"
    finally:
        imgui.destroy_context(ctx)


def test_native_page_dispatch_leaves_siblings_disabled() -> None:
    from editor_gui.native_pages import native_pages

    assert native_pages(APP) is not None
    assert native_pages("M-0008_A-C00D-12-1234") is native_pages(APP)
    assert native_pages("M-0008_A-C00C-13-1234") is native_pages(APP)
    assert native_pages("M-0008_A-C020-11-1234") is native_pages(APP)
    assert native_pages("M-0009_A-C020-11-1234") is native_pages(APP)
    for application in (None, "M-0008_A-C00D-21-1234", "M-0008_A-C00C-12-1234"):
        assert native_pages(application) is None


@pytest.mark.parametrize("profile", [GIRA_R3, GIRA_TW])
@pytest.mark.parametrize("kelvin", [2700, RETAIN_COLOUR])
def test_scene_readback_shows_colour_only_for_tunable_white(
    project: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
    profile: GiraGatewayProfile,
    kelvin: int,
) -> None:
    from imgui_bundle import imgui

    from editor_gui.plugins.project.ui import gira_gateway as ui

    node = project.add_device(
        "P-Test", "HP-Test", "Test", synthetic_application(profile=profile)
    )
    device = project.find_device_by_node_id(node)
    assert device is not None
    panel = ui.GiraGatewayPanel(lambda *_: None, project)
    state = panel._state(device)
    state.scene_readback = (
        1,
        (GiraGatewaySceneValue(1, 80, kelvin, False, False),),
        configuration(device),
    )
    texts: list[str] = []
    monkeypatch.setattr(imgui, "text_unformatted", texts.append)
    ctx = imgui.create_context()
    try:
        io = imgui.get_io()
        io.set_ini_filename("")
        io.display_size = imgui.ImVec2(900, 2400)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        for _ in range(2):
            imgui.new_frame()
            imgui.begin("Test")
            panel._commissioning(device, state, connected=True)
            imgui.end()
            imgui.end_frame()
    finally:
        imgui.destroy_context(ctx)
    colour = ui.M.E64_KEEP_COLOR if kelvin == RETAIN_COLOUR else f"{kelvin} K"
    expected = "1: 80" + (f", {colour}" if profile.tunable_white else "")
    assert [text for text in texts if text.startswith("1: 80")] == [expected] * 2


def r3_application() -> Application:
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        set_effect,
        set_scene_member,
    )
    from xknxeditor.dali.profiles import GIRA_R3

    extra = {
        65026: "2",
        65024: "1",
        65028: "1",
        65029: "1",
        65031: "2",
        65030: "12",
        65048: "1",
        1602: "1",
        3163: "1",
        3141: "0",
        3597: "1",
        3274: "1",
        775: "4",
        776: "12",
        777: "45",
        2163: "1",
        65057: "1",
    }
    extra.update(
        GiraGatewayEcg(
            2, device_type=6, long_address=0x123456, assigned=True
        ).parameters()
    )
    extra.update(
        GiraGatewayEcg(
            3, device_type=1, long_address=0x234567, assigned=True
        ).parameters()
    )
    extra.update(
        set_scene_member(
            extra,
            1,
            34,
            included=True,
            brightness=110,
            save_brightness=True,
            profile=GIRA_R3,
        )
    )
    extra.update(
        set_effect(
            extra,
            1,
            [
                GiraGatewayEffectStep((GiraGatewayEffectValue(1, 81),)),
                GiraGatewayEffectStep((GiraGatewayEffectValue(34, 45),)),
            ],
            profile=GIRA_R3,
        )
    )
    return synthetic_application(extra, objects=True, profile=GIRA_R3)


def test_r3_xml_roundtrip_preserves_emergency_scenes_effects_and_links(project) -> None:
    from editor_gui.gira_gateway import (
        export_report,
        export_xml,
        import_xml,
        prepare_bus_operation,
    )
    from xknxeditor.dali.gira_xml import parse

    node = project.add_device("P-R3", "HP-R3", "Plus", r3_application())
    device = project.find_device_by_node_id(node)
    co = device.get_visible_com_objects()[0]
    for address in (2051, 2052):
        ga = project.create_group_address_value(address)
        project.link_com_object_to_ga(co.db_id, ga, is_sending=address == 2052)
    device = project.find_device_by_node_id(node)
    before = configuration(device)
    cursor = project.cursor
    xml = export_xml(project, device)
    assert parse(xml).application == 0xC00D
    assert parse(xml).parameters[65026] == "2"
    result = import_xml(project, device, xml)
    restored = project.find_device_by_node_id(node)
    assert result.changed_parameters == 0
    assert not result.rejected_associations
    assert configuration(restored) == before
    assert export_xml(project, restored) == xml
    assert project.undo() and project.cursor == cursor
    assert export_xml(project, project.find_device_by_node_id(node)) == xml
    report = export_report(project, restored)
    assert "Color Temperature" not in report and "2700 K" not in report
    for action in ("colour", "read_colour", "group_colour", "group_read_colour"):
        with pytest.raises(ValueError, match="does not support colour"):
            prepare_bus_operation(restored, action=action)
    with pytest.raises(ValueError, match="partial commissioning"):
        prepare_bus_operation(restored, action="search", partial=True)


def test_r3_panel_hides_unavailable_controls(project, monkeypatch) -> None:
    from imgui_bundle import imgui

    from editor_gui.plugins.project.messages import S as M
    from editor_gui.plugins.project.strings import S
    from editor_gui.plugins.project.ui import gira_gateway as ui

    node = project.add_device("P-R3", "HP-R3", "Plus", r3_application())
    device = project.find_device_by_node_id(node)
    panel = ui.GiraGatewayPanel(lambda *_: None, project)
    labels = []
    for name in ("slider_int", "button"):
        original = getattr(imgui, name)

        def record(label, *args, _original=original, **kwargs):
            labels.append(label)
            return _original(label, *args, **kwargs)

        monkeypatch.setattr(imgui, name, record)
    monkeypatch.setattr(ui, "collapsing_header", lambda *_args, **_kwargs: True)
    ctx = imgui.create_context()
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
        assert not any(M.E64_COLOR_TEMPERATURE in label for label in labels)
        assert S.GIRA_GATEWAY_SAVE_COLOUR not in labels
    finally:
        imgui.destroy_context(ctx)


def test_direct_parameter_edits_share_emergency_validation(
    project: ProjectService,
) -> None:
    device = add_device(project)
    before = configuration(device)
    with pytest.raises(ValueError, match="individual battery"):
        project.edit_params(device, [(ref(1597), "1")])
    assert configuration(device) == before


def test_recovered_parameters_are_added_and_undone_through_shared_recovery(
    project: ProjectService,
) -> None:
    from types import SimpleNamespace

    from editor_gui.plugin_providers.gira_gateway_recovery import decode
    from editor_gui.plugins.recover.service import RecoverEntry, RecoverService
    from editor_gui.plugins.recover.tests.test_gira_gateway_recovery import (
        ref as recovered_ref,
    )
    from editor_gui.plugins.recover.tests.test_gira_gateway_recovery import sample
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI
    from xknxeditor.recover.parameters import recover_parameters
    from xknxeditor.recover.recover import RecoveredDevice

    application, values = sample()
    ui = DynamicUI(application.program)
    ui.apply_parameter_values({recovered_ref(n): value for n, value in values.items()})
    image = ui.encode_to_memory()
    recovered = RecoveredDevice(
        address="1.1.8",
        application_id=application.id,
        device_address=None,
        group_addresses=[],
        links=[],
        group_objects={},
        parameters=recover_parameters(
            application,
            image,
            property_values={(0, None, 78, 0): bytes.fromhex("00000005")},
            parameter_decoder=decode,
        ),
        parameter_segments=image,
    )
    entry = RecoverEntry(
        address="1.1.8",
        mask_version=0x07B0,
        application=application,
        product_ref_id="P-1",
        hardware2program_ref_id="HP-1",
        recovered=recovered,
    )
    service = RecoverService(SimpleNamespace(project=project))
    cursor = project.cursor
    assert service._add_recovered(entry), entry.error
    device = project.find_device_by_address("1.1.8")
    assert device is not None
    current = configuration(device)
    assert all(current[n] == value for n, value in values.items())
    assert current[1303] == "30"
    assert device.encode_to_memory() == image
    assert project.undo()
    assert project.find_device_by_address("1.1.8") is None
    assert project.cursor == cursor


def test_tree_ecg_clipboard_is_shared_and_paste_is_atomic(
    project: ProjectService,
) -> None:
    from editor_gui.gira_gateway import clipboard, tree_action

    device = add_device(project)
    edit_configuration(
        project, device, action="ecg", number=1, name="Desk", device_type=8, groups=[1]
    )
    before = configuration(device)
    tree_action(project, device, action="copy", kind="ecg", number=1)
    assert clipboard(project) is not None
    assert configuration(device) == before
    tree_action(project, device, action="paste", kind="ecg", number=2)
    device = project.find_device_by_node_id(device.node_id)
    assert device is not None
    assert configuration(device)[402] == "Desk"
    assert configuration(device)[2597] == "8"
    assert configuration(device)[502] == before[502]
    project.undo()
    assert configuration(project.find_device_by_node_id(device.node_id)) == before


def test_tree_reset_removes_links_and_restores_flags_in_one_step(
    project: ProjectService,
) -> None:
    from editor_gui.gira_gateway import export_xml, tree_action

    node = project.add_device("P-1", "HP-1", "TW", synthetic_application(objects=True))
    device = project.find_device_by_node_id(node)
    assert device is not None
    co = device.get_visible_com_objects()[0]
    assert co.db_id is not None
    ga = project.create_group_address_value(1)
    assert ga is not None
    project.link_com_object_to_ga(co.db_id, ga, is_sending=True)
    project.set_flag(device, co.id, "read", False)
    edit_configuration(project, device, action="parameters", parameters={1303: "19"})
    before = export_xml(project, device)
    tree_action(project, device, action="reset_all", kind="channel")
    current = project.find_device_by_node_id(node)
    assert current is not None
    assert configuration(current)[1303] == "5"
    assert current.get_visible_com_objects()[0].flags.read
    assert not project.get_links_for_com_object(co.db_id)
    project.undo()
    current = project.find_device_by_node_id(node)
    assert current is not None
    assert export_xml(project, current) == before


def test_parameter_limit_change_persists_dependencies_in_one_undo_step(
    project: ProjectService,
) -> None:
    from editor_gui.gira_gateway import save_configuration
    from editor_gui.native_pages import (
        NativeConfirmationRequired,
        confirmed_native_changes,
    )

    app = synthetic_application({1102: "1", 1103: "173", 1104: "170", 1610: "150"})
    node_id = project.add_device("P-1", "HP-1", "TW", app)
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    before = configuration(device)
    with pytest.raises(NativeConfirmationRequired, match="limit"):
        project.edit_params(device, [(ref(1103), "100")])
    assert configuration(device) == before
    with confirmed_native_changes():
        project.edit_params(device, [(ref(1103), "100")])
    live = project.find_device_by_node_id(device.node_id)
    assert live is not None
    assert configuration(live)[1104] == "100"
    assert configuration(live)[1610] == "100"
    project.undo()
    live = project.find_device_by_node_id(device.node_id)
    assert live is not None and configuration(live) == before
    with pytest.raises(NativeConfirmationRequired, match="limit"):
        save_configuration(project, live, {1103: "100"})
    with confirmed_native_changes():
        save_configuration(project, live, {1103: "100"})
    live = project.find_device_by_node_id(device.node_id)
    assert live is not None and configuration(live)[1104] == "100"


@pytest.mark.parametrize("decision", ["yes", "cancel", "other_device"])
def test_parameter_page_confirmation_changes_only_the_approved_device(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, decision: str
) -> None:
    from editor_gui.plugins.project.ui import configure

    app = synthetic_application({1102: "1", 1103: "173", 1104: "170"})
    node_id = project.add_device("P-1", "HP-1", "TW", app)
    other_id = project.add_device("P-1", "HP-1", "Other TW", app)
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    other = project.find_device_by_node_id(other_id)
    assert other is not None
    before = configuration(device)
    history = len(project.history())
    panel = configure.ConfigurePanel(
        get_devices=lambda: [device, other],
        get_selected_device=lambda: device,
        set_selected_device=lambda _device: None,
        on_param_change=project.set_param,
        on_individual_address_change=lambda *_: None,
        on_name_change=lambda *_: None,
        on_description_change=lambda *_: None,
        set_flag=lambda *_: None,
        get_links_for_com_object=lambda _: [],
        get_all_group_addresses=lambda: [],
        on_link_com_object=lambda *_: None,
        on_unlink_com_object=lambda *_: None,
        on_auto_create_gas=lambda *_: None,
        get_device_info=lambda _: None,
    )
    monkeypatch.setattr(configure.imgui, "text_wrapped", lambda _: None)
    monkeypatch.setattr(configure.imgui, "same_line", lambda: None)
    monkeypatch.setattr(
        configure.imgui,
        "button",
        lambda label: label.endswith(
            "###native-confirm" if decision == "yes" else "###native-cancel"
        ),
    )
    panel._dispatch_param(device, ref(1103), "100")
    assert panel._native_confirmation is not None
    assert configuration(device) == before
    assert len(project.history()) == history
    panel._render_native_confirmation(other if decision == "other_device" else device)
    assert panel._native_confirmation is None
    assert device.param_inputs == {}
    current = project.find_device_by_node_id(node_id)
    assert current is not None
    if decision == "yes":
        assert configuration(current)[1104] == "100"
        assert len(project.history()) == history + 1
        assert project.undo()
        current = project.find_device_by_node_id(node_id)
        assert current is not None
    else:
        assert len(project.history()) == history
    assert configuration(current) == before


def test_bulk_clear_names_is_one_undo_step(project: ProjectService) -> None:
    device = add_device(project)
    edit_configuration(
        project,
        device,
        action="ecg",
        number=1,
        name="Desk",
        groups=[1],
        long_address=123,
    )
    current = project.find_device_by_node_id(device.node_id)
    assert current is not None
    before = configuration(current)
    edit_configuration(project, current, action="clear_names")
    current = project.find_device_by_node_id(device.node_id)
    assert current is not None
    assert configuration(current)[401] == ""
    assert configuration(current)[501] == "123"
    assert configuration(current)[601] == before[601]
    assert project.undo()
    current = project.find_device_by_node_id(device.node_id)
    assert current is not None and configuration(current) == before


def test_commissioning_and_view_metadata_keep_download_identity() -> None:
    from editor_gui.gira_gateway import parameter_values

    app = synthetic_application(
        {721: "42", 722: "513", 723: "2026", 742: "0", 746: "1", 747: "0"}
    )
    device = Device(node_id=1, name="TW", individual_address="1.1.1", app=app)
    before = configuration(device)
    device.change_param_values(
        [(ref(742), "1"), (ref(746), "0"), (ref(747), "1")], validate=True
    )
    assert device.dynamic_ui is not None
    after = parameter_values(device.dynamic_ui)
    assert all(after[n] == before[n] for n in (721, 722, 723, 65015))
    assert after[742] == "1"


def test_xml_roundtrip_with_valueless_page_selector(project: ProjectService) -> None:
    from editor_gui.gira_gateway import export_xml, import_xml

    node_id = project.add_device(
        "P-1", "HP-1", "TW", synthetic_application(dummy_page=True)
    )
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    data = export_xml(project, device)
    import_xml(project, device, data)
    current = project.find_device_by_node_id(node_id)
    assert current is not None
    assert configuration(current)[1101] == "Desk"


def test_direct_edit_skips_unchanged_valueless_selector(
    project: ProjectService,
) -> None:
    node_id = project.add_device(
        "P-1", "HP-1", "TW", synthetic_application(dummy_page=True)
    )
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    before = configuration(device)
    changes = device.change_param_values([(ref(700), "")], validate=True)
    assert not changes
    assert configuration(device) == before
    device.change_param_values([(ref(700), ""), (ref(1101), "Changed")], validate=True)
    assert configuration(device)[1101] == "Changed"


@pytest.mark.asyncio
@pytest.mark.parametrize("override", [None, False, True])
async def test_bus_action_uses_saved_commissioning_options(
    override: bool | None,
) -> None:
    from unittest.mock import AsyncMock

    from editor_gui.gira_gateway import prepare_bus_operation
    from xknxeditor.dali.gira_gateway import GiraGateway

    device = Device(
        node_id=1,
        name="TW",
        individual_address="1.1.1",
        app=synthetic_application({747: "1", 65224: "1"}),
    )
    operation = prepare_bus_operation(device, action="search", partial=override)
    gateway = AsyncMock(spec=GiraGateway)
    await operation.execute(gateway)
    gateway.search.assert_awaited_once_with(
        compatibility=True,
        partial=True if override is None else override,
        progress=None,
    )


def test_cut_defers_change_and_paste_moves_only_selected_membership(
    project: ProjectService,
) -> None:
    from editor_gui.gira_gateway import clipboard, tree_action, tree_actions
    from xknxeditor.dali.gira_gateway_model import read_ecgs

    device = add_device(project)
    edit_configuration(project, device, action="channel", number=2)
    edit_configuration(
        project,
        device,
        action="ecg",
        number=1,
        groups=[1, 2],
        name="Desk",
        device_type=8,
    )
    device = project.find_device_by_node_id(device.node_id)
    assert device is not None
    before, history = configuration(device), len(project.history())
    tree_action(project, device, action="cut", kind="ecg", number=1, group=1)
    assert configuration(device) == before and len(project.history()) == history
    assert "paste" in tree_actions(project, device, kind="members", number=2)
    tree_action(project, device, action="paste", kind="members", number=2)
    device = project.find_device_by_node_id(device.node_id)
    assert device is not None
    gear = read_ecgs(configuration(device))
    assert gear[0].groups == (2,) and gear[1].groups == (2,)
    assert gear[1].name == "Desk" and gear[1].device_type == 8
    assert clipboard(project) is None
    assert len(project.history()) == history + 1
    assert project.undo()
    device = project.find_device_by_node_id(device.node_id)
    assert device is not None and configuration(device) == before


def test_scene_creation_uses_first_free_knx_number_in_one_undo_step(
    project: ProjectService,
) -> None:
    from editor_gui.gira_gateway import tree_action

    node_id = project.add_device(
        "P-1",
        "HP-1",
        "TW",
        synthetic_application(
            {
                n * 1000 + offset: value
                for n in range(1, 17)
                for offset, value in ((20600, "1"), (602, "0"))
            }
        ),
    )
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    tree_action(project, device, action="create_all", kind="scenes")
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    assert configuration(device)[21600] == "1"
    assert configuration(device)[22600] == "2"
    assert project.undo()
    device = project.find_device_by_node_id(node_id)
    assert device is not None and configuration(device)[1602] == "0"


def test_saved_commissioning_options_do_not_invalidate_stamp(
    project: ProjectService,
) -> None:
    node_id = project.add_device(
        "P-1", "HP-1", "TW", synthetic_application({721: "123", 65224: "0"})
    )
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    before = configuration(device)
    edit_configuration(project, device, action="parameters", parameters={65224: "1"})
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    assert configuration(device) == before | {65224: "1"}
    assert project.undo()
    device = project.find_device_by_node_id(node_id)
    assert device is not None and configuration(device) == before


def test_report_includes_empty_effect_steps_and_scene_calls(
    project: ProjectService,
) -> None:
    from editor_gui.gira_gateway import export_report
    from editor_gui.plugins.project.messages import S as M
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        set_effects,
    )

    values = set_effects(
        {},
        {
            1: (
                GiraGatewayEffectStep(
                    scenes=(2, 13),
                    minutes=4,
                    seconds=35,
                    milliseconds=6,
                    colour_delay=7,
                ),
                GiraGatewayEffectStep(
                    (GiraGatewayEffectValue(1, 0, 900),), behaviour=3
                ),
            )
        },
    )
    values.update({10701: "9", 13701: "4", 11701: "1"})
    node = project.add_device("P-1", "HP-1", "TW", synthetic_application(values))
    device = project.find_device_by_node_id(node)
    assert device is not None
    report = export_report(project, device)
    assert "04:35.6" in report and "2, 13" in report
    assert "Field 601011</td><td>7" in report
    assert "Field 21716</td><td>3" in report
    assert M.E64_KEEP_COLOR in report and "900 K" not in report
    overview = export_report(project, device, overview=True)
    assert "04:35.6" not in overview


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_emergency_flags_are_consistent_on_creation_edits_and_rebuild(project, mode):
    app = synthetic_application({65031: str(mode), 65028: "0", 65029: "0", 65030: "12"})
    node = project.add_device("P-1", "HP-1", "TW", app)
    device = project.find_device_by_node_id(node)
    before = configuration(device)
    assert before[65028] == str(int(mode != 1))
    assert before[65029] == str(int(mode != 0))
    edit_configuration(
        project,
        device,
        action="parameters",
        parameters={65028: "0", 65029: "0", 65030: "12"},
    )
    assert configuration(project.find_device_by_node_id(node)) == before
    device.release_dynamic_ui()
    assert configuration(device) == before


def test_unchanged_xml_preserves_full_configuration_and_objects(project):
    from editor_gui.gira_gateway import export_xml, import_xml
    from xknxeditor.dali.gira_gateway_model import (
        PROJECT_METADATA,
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
        set_effect,
        set_scene_member,
    )
    from xknxeditor.dali.gira_xml import parse

    extra = {
        1102: "1",
        1103: "173",
        65028: "0",
        65029: "0",
        65030: "64",
        65031: "0",
        65047: "1",
        3163: "1",
        3141: "0",
    }
    extra.update(GiraGatewayEcg(3, device_type=8, long_address=0x135790).parameters())
    extra.update(
        set_scene_member(
            extra,
            1,
            35,
            included=True,
            brightness=99,
            kelvin=900,
            save_brightness=True,
            save_colour=True,
        )
    )
    extra.update(
        set_effect(
            extra,
            1,
            [
                GiraGatewayEffectStep((GiraGatewayEffectValue(1, 201, 3200),)),
                GiraGatewayEffectStep((GiraGatewayEffectValue(35, 45, 900),)),
            ],
        )
    )
    node = project.add_device(
        "P-1", "HP-1", "TW", synthetic_application(extra, objects=True)
    )
    device = project.find_device_by_node_id(node)
    for action, args in (
        ("channel", {"number": 2}),
        (
            "ecg",
            {
                "number": 1,
                "groups": (1, 2),
                "device_type": 8,
                "long_address": 0x123456,
                "found_type": 8,
            },
        ),
        ("scene", {"number": 1}),
        (
            "scene_member",
            {
                "number": 1,
                "target": 1,
                "brightness": 200,
                "kelvin": 3000,
                "save_brightness": True,
                "save_colour": True,
            },
        ),
        ("parameters", {"parameters": {65024: "1", 65031: "2"}}),
    ):
        edit_configuration(project, device, action=action, **args)
        device = project.find_device_by_node_id(node)
    co = device.get_visible_com_objects()[0]
    for address in (2051, 2052):
        ga = project.create_group_address_value(address)
        project.link_com_object_to_ga(co.db_id, ga, is_sending=address == 2052)
    project.set_flag(device, co.id, "read", False)
    device = project.find_device_by_node_id(node)
    before = configuration(device)
    assert before[1610] == "200"
    exported = export_xml(project, device)
    result = import_xml(project, device, exported)
    assert not result.rejected_associations
    restored = project.find_device_by_node_id(node)
    after = configuration(restored)
    assert {n: v for n, v in after.items() if n not in PROJECT_METADATA} == {
        n: v for n, v in before.items() if n not in PROJECT_METADATA
    }
    assert parse(export_xml(project, restored)).objects == parse(exported).objects


def test_report_uses_display_name_and_combines_emergency_delay(project):
    from editor_gui.gira_gateway import export_report

    app = synthetic_application({766: "1", 767: "0"})
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI

    idx = DynamicUI(app.program).indexer
    for n in (766, 767):
        idx.parameters[f"{APP}_P-{n}"].text = "Delay time\r\nat the end"
    device = Device(
        node_id=1,
        name="",
        product_name="Sample Gateway",
        individual_address="1.1.1",
        app=app,
    )
    report = export_report(project, device)
    assert "<h1>Sample Gateway (1.1.1)</h1>" in report
    assert "\r" not in report and "\n" not in report
    assert report.count("Delay time at the end") == 1
    assert "[mm:ss]</td><td>01:00</td>" in report


@pytest.mark.parametrize("mode", [1, 2])
def test_r3_individual_battery_preserves_external_detection_reset(project, mode):
    from xknxeditor.dali.profiles import GIRA_R3

    node = project.add_device(
        "P-1",
        "HP-1",
        "R3",
        synthetic_application(
            {
                747: "0",
                65024: "1",
                65026: "0",
                65031: str(mode),
                65028: "0",
                65029: "0",
            },
            profile=GIRA_R3,
        ),
    )
    device = project.find_device_by_node_id(node)
    assert configuration(device)[65029] == "1"
    edit_configuration(project, device, action="parameters", parameters={65026: "1"})
    device = project.find_device_by_node_id(node)
    assert configuration(device)[65029] == "0"
    edit_configuration(project, device, action="parameters", parameters={747: "1"})
    device = project.find_device_by_node_id(node)
    assert configuration(device)[65029] == "0"
    device.release_dynamic_ui()
    assert configuration(device)[65029] == "0"
    edit_configuration(project, device, action="parameters", parameters={65026: "2"})
    assert configuration(project.find_device_by_node_id(node))[65029] == "1"


@pytest.mark.parametrize(("level", "maximum"), [("90", "100"), ("170", "173")])
def test_a_rejected_input_is_not_applied_with_the_approval_of_another_edit(
    project: ProjectService, level: str, maximum: str
) -> None:
    from editor_gui.native_pages import confirmed_native_changes

    node_id = project.add_device(
        "P-1",
        "HP-1",
        "TW",
        synthetic_application({1102: "120", 1103: "173", 1104: level, 1610: "90"}),
    )
    assert node_id is not None

    def current() -> Device:
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        return device

    with pytest.raises(ValueError):
        project.set_param(current(), ref(1103), "100")
    assert current().param_inputs == {ref(1103): "100"}
    # Above the new minimum, the maximum is allowed. It would cut a power-on level of 170,
    # which needs an approval of its own.
    with confirmed_native_changes():
        project.set_param(current(), ref(1102), "50")
    values = configuration(current())
    assert (values[1103], values[1104]) == (maximum, level)
    assert current().param_inputs == {}
