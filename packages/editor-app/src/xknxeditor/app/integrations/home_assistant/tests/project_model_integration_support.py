from __future__ import annotations

import zipfile
from pathlib import Path

from packages.proj.tests.project_model_fixture import knxproj_fixture as _fixture
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService


def _import(
    tmp_path: Path, source: Path, password: str | None = None
) -> ProjectService:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.import_knxproj(source, tmp_path / "p.xknx", password=password)
    return project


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


def _reopen(tmp_path: Path, catalog: CatalogService | None = None) -> ProjectService:
    project = ProjectService(catalog or CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.open(tmp_path / "p.xknx")
    return project
