"""The open project as Home Assistant's KNX integration reads it: the same as xknxproject gives
for the project file it was imported from, and what the editor changed since."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
import time
import zipfile
from contextlib import closing
from pathlib import Path
from typing import Any, cast
from unittest.mock import Mock

import pytest
from xknxproject import XKNXProj

from editor_gui.device import Device
from editor_gui.languages import product_language
from editor_gui.plugins.backups.store import BackupError
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.home_assistant.service import HomeAssistantService, LinkState
from editor_gui.plugins.home_assistant.tests.test_service import _Link  # pyright: ignore[reportPrivateUsage]
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.project_model import (
    ProjectModelUnavailable,
    build_project_model,
)
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.tests._replaced_file import (
    HOW,
    not_on_windows,
    take_file,
)
from packages.proj.tests.project_model_fixture import (
    knxproj_fixture as _fixture,
)
from packages.proj.tests.project_model_fixture import (
    with_trades_and_tree as _with_trades_and_tree,
)
from xknxeditor.prod.application import Application
from xknxeditor.proj import ExportInputs, export_knxproj
from xknxeditor.proj.core import application_digest as digests
from xknxeditor.proj.core import export_inputs
from xknxeditor.proj.core.project_model import CREATED_BY

TOOL = "XKNX Editor 1.2.3"


def _import(
    tmp_path: Path, source: Path, password: str | None = None
) -> ProjectService:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.import_knxproj(source, tmp_path / "p.xknx", password=password)
    return project


def _normalized(project: Any) -> Any:
    """A project dictionary without what differs by design between the editor and a project
    file, as JSON values:

    - ``info``: the program (``created_by``, ``tool_version``) is the editor;
    - the group addresses of a group range in their address order: a project keeps no order
      of them within a range;
    - an area's or line's empty description as none: a project does not tell an empty
      description from none.
    """
    data = json.loads(json.dumps(project))
    for key in ("created_by", "tool_version"):
        data["info"].pop(key)

    def ranges(group_ranges: dict[str, Any]) -> None:
        for group_range in group_ranges.values():
            group_range["group_addresses"].sort(
                key=lambda a: [int(p) for p in a.replace("...", "/").split("/")]
            )
            ranges(group_range["group_ranges"])

    ranges(data["group_ranges"])
    for area in data["topology"].values():
        area["description"] = area["description"] or None
        for line in area["lines"].values():
            line["description"] = line["description"] or None
    return data


def _differences(ours: Any, theirs: Any, path: str = "") -> list[str]:
    if isinstance(ours, dict) and isinstance(theirs, dict):
        found: list[str] = []
        for key in sorted({*ours, *theirs}, key=str):
            if key not in ours or key not in theirs:
                found.append(
                    f"{path}/{key}: only in {'ours' if key in ours else 'theirs'}"
                )
            else:
                found += _differences(ours[key], theirs[key], f"{path}/{key}")
        return found
    return [] if ours == theirs else [f"{path}: {ours!r} != {theirs!r}"]


def test_the_model_equals_what_xknxproject_reads_from_the_project_file(
    tmp_path: Path,
) -> None:
    source = _fixture()
    project = _import(tmp_path, source)
    language = product_language()

    model = build_project_model(project, tool_version=TOOL, language_code=language)

    expected = XKNXProj(source, language=language).parse()
    assert _differences(_normalized(model), _normalized(expected)) == []
    assert model["info"]["created_by"] == CREATED_BY
    assert model["info"]["tool_version"] == TOOL
    assert (
        model["info"]["xknxproject_version"] == expected["info"]["xknxproject_version"]
    )


def test_project_model_reuses_digests_after_reopening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _import(tmp_path, _fixture())
    model = build_project_model(project, tool_version=TOOL)
    project.close()
    monkeypatch.setattr(digests, "_cache", {})

    def unexpected(*_args: object, **_kwargs: object) -> None:
        pytest.fail("the cached project model accessed an application program")

    monkeypatch.setattr(Application, "program", property(unexpected))
    monkeypatch.setattr(Application, "_resolve", unexpected)
    monkeypatch.setattr(digests, "digest_program", unexpected)
    reopened = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    reopened.set_logger(Logger(LogService(), "project"))
    reopened.open(tmp_path / "p.xknx")
    assert build_project_model(reopened, tool_version=TOOL) == model
    reopened.close()


def test_trades_and_group_object_trees_equal_what_xknxproject_reads(
    tmp_path: Path,
) -> None:
    source = _with_trades_and_tree(tmp_path)
    project = _import(tmp_path, source)
    language = product_language()

    model = build_project_model(project, tool_version=TOOL, language_code=language)

    expected = XKNXProj(source, language=language).parse()
    assert _differences(_normalized(model), _normalized(expected)) == []
    # What the comparison covers.
    devices = model["devices"]
    assert (devices["1.1.1"]["trade_id"], devices["1.1.2"]["trade_id"]) == (
        "P-01D2-0_T-2",
        "P-01D2-0_T-1",
    )
    assert [t["name"] for t in model["trades"]] == ["Licht", "Licht"]
    assert model["trades"][0]["devices"] == ["1.1.1", "1.1.2"]
    tree = devices["1.1.1"]["group_object_tree"]
    assert [(n["type"], n["identifier"]) for n in tree] == [
        ("Channel", "CH-0"),
        ("Folder", "PB-593"),
    ]
    inner = tree[0]["nodes"][0]["nodes"][0]
    assert (inner["name"], inner["communication_object_ids"]) == (
        "Inner Default",
        ["1.1.1/O-70_R-1505"],
    )
    assert list(devices["1.1.1"]["channels"]) == ["CH-0", "CH-9", "CH-8"]
    assert devices["1.1.1"]["channels"]["CH-0"]["communication_object_ids"] == [
        "1.1.1/O-40_R-1433",
        "1.1.1/O-41_R-1434",
        "1.1.1/O-70_R-1505",
    ]
    objects = model["communication_objects"]
    assert objects["1.1.1/O-71_R-1506"]["channel"] == "CH-9"
    assert objects["1.1.1/O-100_R-1577"]["channel"] is None


def test_trades_edited_in_the_editor_show_in_the_model(tmp_path: Path) -> None:
    project = _import(tmp_path, _with_trades_and_tree(tmp_path))
    device = next(d for d in project.devices if d.individual_address == "1.1.2")
    top = project.create_trade(None, "Heizung")
    assert top is not None
    sub = project.create_trade(top, "Bad")
    assert sub is not None
    project.set_trade_field(sub, "number", "7")
    project.add_trade_device(sub, device.node_id)
    renamed = next(t for t in project.get_trade_tree() if t.name == "Licht")
    project.set_trade_field(renamed.id, "name", "Beleuchtung")

    model = build_project_model(project, tool_version=TOOL)

    trades = model["trades"]
    assert [t["name"] for t in trades] == ["Beleuchtung", "Licht", "Heizung"]
    assert trades[2] == {
        "identifier": f"T-x{top}",
        "name": "Heizung",
        "number": "",
        "description": "",
        "project_uid": None,
        "devices": [],
        "trades": [
            {
                "identifier": f"T-x{sub}",
                "name": "Bad",
                "number": "7",
                "description": "",
                "project_uid": None,
                "devices": ["1.1.2"],
                "trades": [],
            }
        ],
    }
    # The editor moved the device out of the trades it was in.
    assert trades[0]["devices"] == ["1.1.1"]
    assert trades[1]["devices"] == []
    assert model["devices"]["1.1.2"]["trade_id"] == f"T-x{sub}"
    assert model["devices"]["1.1.1"]["trade_id"] == "P-01D2-0_T-2"


_OPT_IN = os.environ.get("XKNX_TEST_HA_KNXPROJ")


@pytest.mark.skipif(not _OPT_IN, reason="set XKNX_TEST_HA_KNXPROJ to a .knxproj")
def test_the_model_of_a_real_project_equals_what_xknxproject_reads(
    tmp_path: Path,
) -> None:
    """Also the product names differ by design here: the editor keeps those of the language
    the products were imported in."""
    assert _OPT_IN
    source = Path(_OPT_IN)
    password = os.environ.get("XKNX_TEST_HA_KNXPROJ_PASSWORD") or None
    project = _import(tmp_path, source, password)
    language = product_language()
    model = _normalized(
        build_project_model(project, tool_version=TOOL, language_code=language)
    )
    snapshot = project.capture_model_snapshot()
    assert snapshot is not None
    built = snapshot.build(threading.Event())
    worker = _normalized(built.data)
    worker["info"]["language_code"] = language
    assert _differences(worker, model) == []
    expected = _normalized(
        XKNXProj(source, password=password, language=language).parse()
    )
    for data in (model, expected):
        for device in data["devices"].values():
            device.pop("hardware_name")
            device.pop("name")
    assert _differences(model, expected) == []


def test_edits_show_in_the_next_model(tmp_path: Path) -> None:
    project = _import(tmp_path, _fixture())
    addresses = {ga.address: ga.id for ga in project.group_addresses}
    device = project.devices[0]
    unlinked = next(
        co
        for co in device.get_visible_com_objects()
        if co.db_id is not None and not project.get_links_for_com_object(co.db_id)
    )
    assert unlinked.db_id is not None

    project.rename_group_address(addresses["1/0/0"], "Renamed")
    project.set_group_address_dpt(addresses["1/0/5"], "DPST-1-8")
    project.link_com_object_to_ga(unlinked.db_id, addresses["2/0/6"], is_sending=True)
    model = build_project_model(project, tool_version=TOOL)

    assert model["group_addresses"]["1/0/0"]["name"] == "Renamed"
    assert model["group_addresses"]["1/0/5"]["dpt"] == {"main": 1, "sub": 8}
    key = f"1.1.1/{unlinked.id.split('_', 2)[2]}"
    assert model["communication_objects"][key]["group_address_links"] == ["2/0/6"]
    assert key in model["group_addresses"]["2/0/6"]["communication_object_ids"]
    assert key in model["devices"]["1.1.1"]["communication_object_ids"]


def test_a_device_added_in_the_editor_gets_its_texts_from_the_program(
    tmp_path: Path,
) -> None:
    project = _import(tmp_path, _fixture())
    source = project.model_source()
    assert source is not None
    row = source.devices[0]
    template = project.devices[0]
    node_id = project.add_device(
        row.product_ref_id,
        row.hardware2program_ref_id,
        "Added",
        template.app,
        segment_id=row.segment_id,
        address=2,
    )
    assert node_id is not None
    added = project.find_device_by_node_id(node_id)
    assert added is not None
    co = next(
        co
        for co in added.get_visible_com_objects()
        if co.db_id is not None and co.id.endswith("_O-4_R-1417")
    )
    assert co.db_id is not None
    addresses = {ga.address: ga.id for ga in project.group_addresses}
    project.link_com_object_to_ga(co.db_id, addresses["2/0/6"], is_sending=True)

    model = build_project_model(project, tool_version=TOOL)

    assert model["devices"]["1.1.2"]["name"] == "Added"
    assert "1.1.2" in model["topology"]["1"]["lines"]["1"]["devices"]
    com_object = model["communication_objects"]["1.1.2/O-4_R-1417"]
    expected = model["communication_objects"]["1.1.1/O-4_R-1417"]
    for key in ("name", "text", "function_text", "number", "object_size", "flags"):
        assert com_object[key] == expected[key]
    # The imported object sets its own datapoint type; this one has the program's object size.
    assert com_object["dpts"] == [{"main": 1, "sub": None}]


_TREE_APP = "M-00FA_A-0005-01-0000"
_TREE_HARDWARE = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20">
  <ManufacturerData><Manufacturer RefId="M-00FA"><Hardware>
    <Hardware Id="M-00FA_H-1" Name="Tree" SerialNumber="1" VersionNumber="1"
        HasIndividualAddress="true" HasApplicationProgram="true">
      <Products><Product Id="M-00FA_H-1_P-1" Text="Tree" OrderNumber="T-1"
          IsRailMounted="true" DefaultLanguage="en-US" /></Products>
      <Hardware2Programs><Hardware2Program Id="M-00FA_H-1_HP-0005-01-0000" MediumTypes="MT-0">
        <ApplicationProgramRef RefId="{_TREE_APP}" />
      </Hardware2Program></Hardware2Programs>
    </Hardware>
  </Hardware></Manufacturer></ManufacturerData>
</KNX>
"""
# The device of the tree application as a project stores it with "Extended" off.
_TREE_DEVICE = (
    '<DeviceInstance Id="P-01D2-0_DI-3" Address="5" Name="Tree" '
    'ProductRefId="M-00FA_H-1_P-1" Hardware2ProgramRefId="M-00FA_H-1_HP-0005-01-0000" '
    'Puid="95"><ParameterInstanceRefs>'
    '<ParameterInstanceRef RefId="P-1_R-1" Value="0" /></ParameterInstanceRefs>'
    '<ComObjectInstanceRefs><ComObjectInstanceRef RefId="O-2_R-2" Links="GA-1" />'
    "</ComObjectInstanceRefs>"
    '<GroupObjectTree GroupObjectInstances="O-1_R-1"><Nodes>'
    '<Node Type="Channel" RefId="CH-1" GroupObjectInstances="O-6_R-6 O-2_R-2"><Nodes>'
    '<Node Type="Folder" RefId="PB-3" GroupObjectInstances="O-3_R-3" />'
    "</Nodes></Node></Nodes></GroupObjectTree></DeviceInstance>"
)


def _with_tree_application(tmp_path: Path) -> Path:
    """The fixture with a device of the test application whose channels and folders
    (``object_tree_application.xml``) depend on a parameter."""
    application = next(
        parent / "packages/prod/tests/fixtures/object_tree_application.xml"
        for parent in Path(__file__).resolve().parents
        if (parent / "packages/prod/tests/fixtures").is_dir()
    )
    source = tmp_path / "tree.knxproj"
    with (
        zipfile.ZipFile(_fixture()) as original,
        zipfile.ZipFile(source, "w") as copy,
    ):
        for info in original.infolist():
            data = original.read(info)
            if info.filename.endswith("/0.xml"):
                text = data.decode("utf-8")
                text = text.replace(
                    "</DeviceInstance>", f"</DeviceInstance>{_TREE_DEVICE}", 1
                )
                data = text.encode("utf-8")
            copy.writestr(info, data)
        copy.writestr(f"M-00FA/{_TREE_APP}.xml", application.read_bytes())
        copy.writestr("M-00FA/Hardware.xml", _TREE_HARDWARE)
    return source


def _activate_tree_objects(project: ProjectService) -> None:
    device = next(d for d in project.devices if d.individual_address == "1.1.5")
    # Activates the folder "Extra" of channel A and channel C.
    project.set_param(device, f"{_TREE_APP}_P-1_R-1", "1")
    device = next(d for d in project.devices if d.individual_address == "1.1.5")
    addresses = {ga.address: ga.id for ga in project.group_addresses}
    for suffix, address in (("_O-4_R-4", "2/0/6"), ("_O-5_R-5", "1/0/5")):
        co = next(
            co
            for co in device.get_visible_com_objects()
            if co.db_id is not None and co.id.endswith(suffix)
        )
        assert co.db_id is not None
        project.link_com_object_to_ga(co.db_id, addresses[address], is_sending=True)


def test_objects_activated_in_the_editor_are_where_the_export_puts_them(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _import(tmp_path, _with_tree_application(tmp_path))
    _activate_tree_objects(project)
    device = next(d for d in project.devices if d.individual_address == "1.1.5")
    # Only that device has a stored tree not listing all its objects.
    assert list(project.group_object_trees()) == [device.node_id]
    language = product_language()

    trees = Mock(wraps=export_inputs.group_object_tree_xml)
    monkeypatch.setattr(export_inputs, "group_object_tree_xml", trees)
    model = build_project_model(project, tool_version=TOOL, language_code=language)
    trees.assert_called_once()

    out = tmp_path / "out.knxproj"
    assert project.working_path is not None
    inputs = project.export_inputs()
    # The export takes what the model evaluated.
    trees.assert_called_once()
    export_knxproj(
        project.working_path,
        out,
        module_arguments=inputs.module_arguments,
        group_object_trees=inputs.group_object_trees,
    )
    exported = _normalized(XKNXProj(out, language=language).parse())
    ours = _normalized(model)
    tree = ours["devices"]["1.1.5"]
    assert _differences(tree, exported["devices"]["1.1.5"]) == []
    for key in tree["communication_object_ids"]:
        assert (
            _differences(
                ours["communication_objects"][key],
                exported["communication_objects"][key],
            )
            == []
        )
    # What the comparison covers: the activated object is in its folder.
    channel_a = next(n for n in tree["group_object_tree"] if n["identifier"] == "CH-1")
    assert [
        (n["type"], n["identifier"], n["communication_object_ids"])
        for n in channel_a["nodes"]
    ] == [("Folder", "PB-4", ["1.1.5/O-4_R-4"])]
    assert "CH-3" in tree["channels"]


def _with_allocator_application(
    tmp_path: Path, *, visible: bool, base: Path | None = None
) -> Path:
    manufacturer = "M-00FA" if base is None else "M-00FB"
    device_id, address = (3, 5) if base is None else (4, 6)
    app = f"{manufacturer}_A-0004-01-0000"
    module = f"{app}_MD-1"
    instance = "MD-1_M-1_MI-2"
    object_ref = f"{instance}_O-1_R-1"
    application = (
        (_fixture().parents[3] / "prod/tests/fixtures/allocator_application.xml")
        .read_text(encoding="utf-8")
        .replace("M-00FA", manufacturer)
    )
    # The second instance draws two numbers starting at 12. Add a linked object
    # to the product with and without a reference in the dynamic UI.
    application = application.replace(
        "</ParameterRefs>\n              </Static>",
        f'</ParameterRefs><ComObjects><ComObject Id="{module}_O-1" Name="Switch" '
        f'Text="Switch" FunctionText="Switch" Number="1" BaseNumber="{module}_A-1" '
        'ObjectSize="1 Bit" CommunicationFlag="Enabled" ReadFlag="Disabled" '
        'WriteFlag="Enabled" TransmitFlag="Disabled" UpdateFlag="Disabled" '
        'ReadOnInitFlag="Disabled" /></ComObjects>'
        f'<ComObjectRefs><ComObjectRef Id="{module}_O-1_R-1" RefId="{module}_O-1" />'
        "</ComObjectRefs></Static>",
    )
    if visible:
        application = application.replace(
            "</ParameterBlock>\n              </Dynamic>",
            f'<ComObjectRefRef RefId="{module}_O-1_R-1" /></ParameterBlock></Dynamic>',
        )
    device_xml = (
        f'<DeviceInstance Id="P-01D2-0_DI-{device_id}" Address="{address}" Name="Allocator" '
        f'ProductRefId="{manufacturer}_H-1_P-1" Hardware2ProgramRefId="{manufacturer}_H-1_HP-0004-01-0000">'
        f'<ModuleInstances><ModuleInstance Id="{instance}" RefId="MD-1_M-1" RepeatIndex="2">'
        '<Arguments><Argument RefId="MD-1_A-1" Value="L-1" /></Arguments>'
        "</ModuleInstance></ModuleInstances><ComObjectInstanceRefs>"
        f'<ComObjectInstanceRef RefId="{object_ref}" Links="GA-1" />'
        f'</ComObjectInstanceRefs><GroupObjectTree GroupObjectInstances="{object_ref}" />'
        "</DeviceInstance>"
    )
    source = tmp_path / "allocator.knxproj"
    with (
        zipfile.ZipFile(base or _fixture()) as original,
        zipfile.ZipFile(source, "w") as archive,
    ):
        for info in original.infolist():
            data = original.read(info)
            if info.filename.endswith("/0.xml"):
                data = data.replace(
                    b"</DeviceInstance>", ("</DeviceInstance>" + device_xml).encode(), 1
                )
            archive.writestr(info, data)
        archive.writestr(f"{manufacturer}/{app}.xml", application)
        archive.writestr(
            f"{manufacturer}/Hardware.xml",
            _TREE_HARDWARE.replace("0005-01-0000", "0004-01-0000").replace(
                "M-00FA", manufacturer
            ),
        )
    return source


@pytest.mark.parametrize("visible", [False, True])
def test_linked_module_object_keeps_its_allocated_number(
    tmp_path: Path,
    visible: bool,
) -> None:
    source = _with_allocator_application(tmp_path, visible=visible)
    object_ref = "MD-1_M-1_MI-2_O-1_R-1"
    project = _import(tmp_path, source)
    device = next(d for d in project.devices if d.individual_address == "1.1.5")
    assert [co.number for co in device.get_visible_com_objects()] == (
        [13] if visible else []
    )

    out = tmp_path / "out.knxproj"
    assert project.working_path is not None
    export_knxproj(
        project.working_path,
        out,
        module_arguments=project.module_arguments(),
        group_object_trees=project.group_object_trees(),
    )
    language = product_language()
    key = f"1.1.5/{object_ref}"
    exported = XKNXProj(out, language=language).parse()["communication_objects"][key]
    assert exported["number"] == 13
    model = build_project_model(project, tool_version=TOOL, language_code=language)
    assert model["communication_objects"][key]["number"] == exported["number"]


@pytest.mark.parametrize(
    ("object_ref", "number"),
    [
        # Two Module elements draw from "L-1" (start 10, 4 each): each instance takes its
        # own index, the second of the repeat 10 + 4, the other module's first 10.
        ("MD-1_M-1_MI-2_O-1_R-1", 1 + 14),
        ("MD-1_M-2_MI-1_O-1_R-1", 1 + 10),
        # A submodule: its channel's base (14) through BaseValue, plus its own allocator
        # "MD-1_L-1" (start 2, 1 each) for the second input.
        ("MD-1_M-1_MI-2_SM-1_M-1_MI-2-1-2_SM-1_O-1_R-1", 0 + 14 + 3),
    ],
)
def test_module_object_numbers_equal_xknxproject_s_for_shared_allocators_and_submodules(
    tmp_path: Path, object_ref: str, number: int
) -> None:
    app = "M-00FA_A-0007-01-0000"
    application = (
        _fixture().parents[3]
        / "prod/tests/fixtures/allocator_submodule_application.xml"
    ).read_bytes()
    instances = (
        ("MD-1_M-1_MI-2_SM-1_M-1_MI-2-1-2", "SM-1_A-1", "MD-1_L-1"),
        ("MD-1_M-1_MI-2", "MD-1_A-1", "L-1"),
        ("MD-1_M-2_MI-1", "MD-1_A-1", "L-1"),
    )
    # The instances as a project file lists them: a submodule instance before its module's.
    module_instances = "".join(
        f'<ModuleInstance Id="{instance}" RefId="{instance.split("_MI-", 1)[0]}">'
        f'<Arguments><Argument RefId="{argument}" Value="{value}" /></Arguments>'
        "</ModuleInstance>"
        for instance, argument, value in instances
    )
    device_xml = (
        '<DeviceInstance Id="P-01D2-0_DI-3" Address="5" Name="Allocator" '
        'ProductRefId="M-00FA_H-1_P-1" Hardware2ProgramRefId="M-00FA_H-1_HP-0007-01-0000">'
        f"<ModuleInstances>{module_instances}</ModuleInstances><ComObjectInstanceRefs>"
        f'<ComObjectInstanceRef RefId="{object_ref}" Links="GA-1" />'
        f'</ComObjectInstanceRefs><GroupObjectTree GroupObjectInstances="{object_ref}" />'
        "</DeviceInstance>"
    )
    source = tmp_path / "allocator.knxproj"
    with (
        zipfile.ZipFile(_fixture()) as original,
        zipfile.ZipFile(source, "w") as archive,
    ):
        for info in original.infolist():
            data = original.read(info)
            if info.filename.endswith("/0.xml"):
                data = data.replace(
                    b"</DeviceInstance>", ("</DeviceInstance>" + device_xml).encode(), 1
                )
            archive.writestr(info, data)
        archive.writestr(f"M-00FA/{app}.xml", application)
        archive.writestr(
            "M-00FA/Hardware.xml",
            _TREE_HARDWARE.replace("0005-01-0000", "0007-01-0000"),
        )
    project = _import(tmp_path, source)
    out = tmp_path / "out.knxproj"
    assert project.working_path is not None
    export_knxproj(
        project.working_path,
        out,
        module_arguments=project.module_arguments(),
        group_object_trees=project.group_object_trees(),
    )
    language = product_language()
    key = f"1.1.5/{object_ref}"
    exported = XKNXProj(out, language=language).parse()["communication_objects"][key]
    assert exported["number"] == number
    model = build_project_model(project, tool_version=TOOL, language_code=language)
    assert model["communication_objects"][key]["number"] == exported["number"]


@pytest.mark.parametrize("fixture", ["edited-tree", "allocator", "combined"])
def test_reopen_reuses_evaluated_export_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixture: str
) -> None:
    base = None if fixture == "allocator" else _with_tree_application(tmp_path)
    source = (
        base
        if fixture == "edited-tree"
        else _with_allocator_application(tmp_path, visible=False, base=base)
    )
    assert source is not None
    project = _import(tmp_path, source)
    if base is not None:
        _activate_tree_objects(project)
    before = (
        project.history(),
        project.revision,
        project.state_key(),
        project.edited_since_open(),
    )
    original = build_project_model(project, tool_version=TOOL)
    assert (
        project.history(),
        project.revision,
        project.state_key(),
        project.edited_since_open(),
    ) == before
    evaluated = ExportInputs(project.group_object_trees(), project.module_arguments())
    exported = _export_with_inputs(project, tmp_path / "evaluated.knxproj", evaluated)
    project.close()
    monkeypatch.setattr(digests, "_cache", {})

    def unexpected(*_args: object, **_kwargs: object) -> None:
        pytest.fail("the reopened export accessed an application or device evaluator")

    monkeypatch.setattr(Application, "program", property(unexpected))
    monkeypatch.setattr(Application, "_resolve", unexpected)
    monkeypatch.setattr(digests, "digest_program", unexpected)
    monkeypatch.setattr(Device, "dynamic_ui", property(unexpected))
    reopened = _reopen(tmp_path)
    assert build_project_model(reopened, tool_version=TOOL) == original
    inputs = reopened.export_inputs()
    assert inputs == evaluated
    assert (
        _export_with_inputs(reopened, tmp_path / "cached.knxproj", inputs) == exported
    )
    with (
        zipfile.ZipFile(tmp_path / "evaluated.knxproj") as fresh_archive,
        zipfile.ZipFile(tmp_path / "cached.knxproj") as cached_archive,
    ):
        project_member = next(
            name for name in fresh_archive.namelist() if name.endswith("/0.xml")
        )
        assert cached_archive.read(project_member) == fresh_archive.read(project_member)
    assert not reopened.edited_since_open()
    reopened.close()


def _reopen(tmp_path: Path, catalog: CatalogService | None = None) -> ProjectService:
    project = ProjectService(catalog or CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.open(tmp_path / "p.xknx")
    return project


def _export_with_inputs(
    project: ProjectService, destination: Path, inputs: ExportInputs
) -> Any:
    assert project.working_path is not None
    export_knxproj(
        project.working_path,
        destination,
        group_object_trees=inputs.group_object_trees,
        module_arguments=inputs.module_arguments,
    )
    return _normalized(XKNXProj(destination, language=product_language()).parse())


def _export_cache_key(database: Path) -> str:
    with closing(sqlite3.connect(database)) as connection:
        return str(
            connection.execute("SELECT key FROM device_export_inputs").fetchone()[0]
        )


def test_parameter_edit_drops_the_old_export_tree(tmp_path: Path) -> None:
    project = _import(tmp_path, _with_tree_application(tmp_path))
    _activate_tree_objects(project)
    active = build_project_model(project, tool_version=TOOL)
    assert "CH-3" in active["devices"]["1.1.5"]["channels"]
    device = next(d for d in project.devices if d.individual_address == "1.1.5")
    project.set_param(device, f"{_TREE_APP}_P-1_R-1", "0")
    edited = build_project_model(project, tool_version=TOOL)
    assert "CH-3" not in edited["devices"]["1.1.5"]["channels"]
    project.close()

    reopened = _reopen(tmp_path)
    assert build_project_model(reopened, tool_version=TOOL) == edited
    reopened.close()


@pytest.mark.parametrize(
    ("change", "number"), [("argument", 43), ("product", 33), ("schema", 13)]
)
def test_reopen_refreshes_export_inputs_when_the_key_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    number: int,
) -> None:
    source = _with_allocator_application(tmp_path, visible=False)
    project = _import(tmp_path, source)
    object_key = "1.1.5/MD-1_M-1_MI-2_O-1_R-1"
    original = build_project_model(project, tool_version=TOOL)
    assert original["communication_objects"][object_key]["number"] == 13
    project.close()
    database = tmp_path / "p.xknx"
    old_key = _export_cache_key(database)

    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    if change == "argument":
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute(
                "UPDATE module_instances SET arguments = ?",
                (json.dumps([{"ref_id": "MD-1_A-1", "value": "42"}]),),
            )
    elif change == "product":
        replacement = tmp_path / "replacement.knxproj"
        with (
            zipfile.ZipFile(source) as original_archive,
            zipfile.ZipFile(replacement, "w") as archive,
        ):
            for info in original_archive.infolist():
                data = original_archive.read(info)
                if info.filename.endswith("M-00FA_A-0004-01-0000.xml"):
                    data = data.replace(
                        b'Start="10" maxInclusive="13"', b'Start="30" maxInclusive="33"'
                    )
                archive.writestr(info, data)
        catalog = CatalogService(tmp_path / "replacement.xknxcatalog")
        catalog.import_project_archive(replacement.read_bytes())
    else:
        monkeypatch.setattr(
            export_inputs,
            "EXPORT_INPUTS_VERSION",
            export_inputs.EXPORT_INPUTS_VERSION + 1,
        )

    reopened = _reopen(tmp_path, catalog)
    model = build_project_model(reopened, tool_version=TOOL)
    assert model["communication_objects"][object_key]["number"] == number
    assert _export_cache_key(database) != old_key
    assert not reopened.edited_since_open()
    reopened.close()


def test_the_export_reads_stored_values_while_a_button_script_runs(
    tmp_path: Path,
) -> None:
    """A button script changes its device's evaluator on another thread until it ends: an
    export meanwhile evaluates the device's stored values, not the script's half-done ones."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    project = _import(tmp_path, _with_tree_application(tmp_path))
    _activate_tree_objects(project)
    expected = project.export_inputs()
    (node_id,) = expected.group_object_trees
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    evaluator = device.begin_script()
    assert evaluator is not None
    changed, finish = Event(), Event()

    def script() -> None:
        evaluator.set_parameter_ref(f"{_TREE_APP}_P-1_R-1", "0")
        changed.set()
        assert finish.wait(30)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(script)
        try:
            assert changed.wait(30)
            assert project.export_inputs() == expected
            # Also when nothing is cached: the stored values are evaluated.
            with (
                closing(sqlite3.connect(tmp_path / "p.xknx")) as connection,
                connection,
            ):
                connection.execute("DELETE FROM device_export_inputs")
            assert project.export_inputs() == expected
        finally:
            finish.set()
            pending.result()
            device.end_script()
            project.close()


def test_no_project_no_model(tmp_path: Path) -> None:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    with pytest.raises(ProjectModelUnavailable):
        build_project_model(project, tool_version=TOOL)


def test_sending_a_cold_project_evaluates_only_on_the_worker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = _import(tmp_path, _with_tree_application(tmp_path))
    _activate_tree_objects(project)
    live_devices = {id(device) for device in project.devices}
    caller = threading.current_thread()
    program = Application.program.fget
    evaluator = Device.dynamic_ui.fget
    assert program is not None and evaluator is not None
    accessed: set[str] = set()

    def worker_program(app: Application) -> Any:
        assert threading.current_thread() is not caller
        accessed.add("program")
        return program(app)

    def worker_evaluator(device: Device) -> Any:
        assert threading.current_thread() is not caller
        assert id(device) not in live_devices
        accessed.add("evaluator")
        return evaluator(device)

    link = _Link(inbox=[{"type": "knx", "loaded": True, "project": None}])
    service = HomeAssistantService(project, lambda: cast("Any", link), persist=False)
    with monkeypatch.context() as guarded:
        guarded.setattr(Application, "program", property(worker_program))
        guarded.setattr(Device, "dynamic_ui", property(worker_evaluator))
        guarded.setattr(digests, "_cache", {})
        service.poll()
        assert service.send_now()
        assert service.state is LinkState.BUILDING
        deadline = time.monotonic() + 10
        while service.state is LinkState.BUILDING and time.monotonic() < deadline:
            service.poll()
            time.sleep(0.01)
        assert service.state is LinkState.SENDING, service.error
    assert accessed == {"program", "evaluator"}
    assert project.model_export_cache()
    sent = link.sent[-1]["project"]
    expected = build_project_model(project, tool_version=sent["info"]["tool_version"])
    adapted = service.adapted(expected)
    assert adapted is not None
    adapted["info"]["last_modified"] = sent["info"]["last_modified"]
    assert sent == adapted
    project.close()


@pytest.fixture
def temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder of the temporary files."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@not_on_windows
@pytest.mark.parametrize("how", HOW)
def test_the_open_project_is_sent_without_its_file(
    tmp_path: Path, temp: Path, how: str
) -> None:
    project = _import(tmp_path, _fixture())
    link = _Link(inbox=[{"type": "knx", "loaded": True, "project": None}])
    service = HomeAssistantService(
        project,
        lambda: cast("Any", link),
        start_worker=lambda run: run(),
        persist=False,
    )
    service.poll()
    expected = service.adapted(build_project_model(project, tool_version=TOOL))
    assert expected is not None

    take_file(tmp_path / "p.xknx", how)
    assert service.send_now(), service.error

    sent = link.sent[-1]["project"]
    assert sent["info"]["name"] == expected["info"]["name"]
    assert sent["group_addresses"] == expected["group_addresses"]
    assert sent["devices"] == expected["devices"]
    assert list(temp.iterdir()) == []
    project.close()


@not_on_windows
def test_a_file_replaced_after_the_capture_is_not_read(tmp_path: Path) -> None:
    project = _import(tmp_path, _fixture())
    snapshot = project.capture_model_snapshot()
    assert snapshot is not None
    take_file(tmp_path / "p.xknx", "replaced")
    with pytest.raises(BackupError, match="was replaced"):
        snapshot.build(threading.Event())
    project.close()


@not_on_windows
def test_a_project_that_cannot_be_copied_is_not_sent(
    tmp_path: Path, temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_project: ProjectService, _dest: Path) -> None:
        raise sqlite3.OperationalError("disk full")

    project = _import(tmp_path, _fixture())
    take_file(tmp_path / "p.xknx", "deleted")
    monkeypatch.setattr(ProjectService, "copy_to", fail)
    snapshot = project.capture_model_snapshot()
    assert snapshot is not None
    with pytest.raises(BackupError, match="disk full"):
        snapshot.build(threading.Event())
    assert list(temp.iterdir()) == []
    project.close()
