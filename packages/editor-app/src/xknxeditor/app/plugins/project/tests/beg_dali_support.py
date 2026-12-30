"""A B.E.G. DALI KNX gateway in a project: a synthetic application with the "Device" and "Device
Type" parameters of the first two device numbers, and a small configuration built as the app
stores it."""

from datetime import datetime

from xknxeditor.app.plugins.project.service_mixins.beg_dali import BLOB_NAME
from xknxeditor.app.plugins.project.tests.smarttouch_support import (
    current,
    project_with,
)
from xknxeditor.dali.beg import editing
from xknxeditor.dali.beg.blob import Project, parse_blob, serialize_blob
from xknxeditor.prod import Application, parse_application_xml

APPLICATION_ID = "M-00C8_A-7405-12-10BC"
# "Device<n>" and "DeviceType<n>" of device numbers 0 and 1, by their parameter refs.
DEVICE_REFS = (f"{APPLICATION_ID}_P-180_R-180", f"{APPLICATION_ID}_P-204_R-204")
TYPE_REFS = (f"{APPLICATION_ID}_P-181_R-181", f"{APPLICATION_ID}_P-205_R-205")


def synthetic_xml(application_id: str = APPLICATION_ID) -> bytes:
    a = application_id
    parameters: list[str] = []
    refs: list[str] = []
    ref_refs: list[str] = []
    for slot, number in enumerate((180, 204)):
        for offset, name, kind in ((0, "Device", "Active"), (1, "DeviceType", "Type")):
            parameter = f"{a}_P-{number + offset}"
            ref = f"{parameter}_R-{number + offset}"
            parameters.append(
                f'<Parameter Id="{parameter}" Name="{name}{slot}" '
                f'ParameterType="{a}_PT-{kind}" Text="{name}{slot}" Value="0" />'
            )
            refs.append(f'<ParameterRef Id="{ref}" RefId="{parameter}" />')
            ref_refs.append(f'<ParameterRefRef RefId="{ref}" />')
    types = (
        f'<ParameterType Id="{a}_PT-Active" Name="DeactivatedActivated"><TypeNumber '
        'SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="1" />'
        f'</ParameterType><ParameterType Id="{a}_PT-Type" Name="DeviceType"><TypeNumber '
        'SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="3" />'
        "</ParameterType>"
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00C8"><ApplicationPrograms>
    <ApplicationProgram Id="{a}" ApplicationNumber="29701" ApplicationVersion="18"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="B.E.G. test"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <ParameterTypes>{types}</ParameterTypes>
        <Parameters>{"".join(parameters)}</Parameters>
        <ParameterRefs>{"".join(refs)}</ParameterRefs>
      </Static>
      <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{a}_PB-1" Name="Devices"
          Text="Devices">{"".join(ref_refs)}</ParameterBlock></ChannelIndependentBlock></Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>""".encode()


def synthetic(application_id: str = APPLICATION_ID) -> Application:
    return parse_application_xml(synthetic_xml(application_id), "M-00C8")[0]


def gateway_project() -> Project:
    """A configuration with a lamp (id 1), a colour lamp (2), a sensor (3) and a push-button
    coupler (4); the lamp is bound to device number 0."""
    project = editing.new_project(APPLICATION_ID, "1.1.1", datetime(2026, 12, 30))
    for device_type in (0, 8, 101, 102):
        project = editing.add_virtual_devices(project, device_type)
    return editing.bind_device_number(project, 1, 1)


def beg_project(tmp_path, monkeypatch, app: Application | None = None):
    """A project with a gateway of ``app`` (the synthetic one by default) and no
    configuration stored yet."""
    return project_with(tmp_path, monkeypatch, app or synthetic())


def store(proj, node_id, project: Project | bytes) -> None:
    """Store a configuration as the app stores it."""
    data = project if isinstance(project, bytes) else serialize_blob(project)
    proj.persist_device_blob(current(proj, node_id), BLOB_NAME, data)


def stored(proj, node_id) -> Project:
    data = proj.device_binary_data(current(proj, node_id), BLOB_NAME)
    assert data is not None
    return parse_blob(data)


def set_values(proj, node_id, values: dict[str, str]) -> None:
    """Set parameters of the gateway by ref id."""
    proj.edit_params(current(proj, node_id), list(values.items()), mode="raw")
