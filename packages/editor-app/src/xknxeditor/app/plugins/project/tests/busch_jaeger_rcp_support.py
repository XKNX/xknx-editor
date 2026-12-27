from __future__ import annotations

from pathlib import Path

import pytest

from packages.vendor.tests.rcp_fixtures import panel_blob
from xknxeditor.app.device import Device
from xknxeditor.app.plugin_providers import busch_jaeger_rcp as rcp
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import parse_application_xml

APP = "M-0007_A-6136-22-0000"
SIZES = {1: "1 Bit", 8: "1 Byte", 9: "2 Bytes", 15: "14 Bytes"}
_FLAGS = (
    'ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled" '
    'TransmitFlag="Disabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled"'
)


def application_xml(sizes: dict[int, str] = SIZES) -> bytes:
    """A made-up SMARTtouch (RCP) application: one group object per size, as the real one has."""
    objects = "".join(
        f'<ComObject Id="{APP}_O-{n}" Name="Object {n}" Text="Object {n}" Number="{n}" '
        f'FunctionText="" ObjectSize="{size}" {_FLAGS} />'
        for n, size in sizes.items()
    )
    refs = "".join(
        f'<ComObjectRef Id="{APP}_O-{n}_R-{n}" RefId="{APP}_O-{n}" />' for n in sizes
    )
    used = "".join(f'<ComObjectRefRef RefId="{APP}_O-{n}_R-{n}" />' for n in sizes)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-0007">
      <ApplicationPrograms>
        <ApplicationProgram Id="{APP}" ApplicationNumber="24886" ApplicationVersion="34"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Switch/Value/1"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <Code>
              <AbsoluteSegment Id="{APP}_AS-0000" Address="0" Size="8"><Data>AAAAAAAAAAA=</Data></AbsoluteSegment>
            </Code>
            <ComObjectTable>{objects}</ComObjectTable>
            <ComObjectRefs>{refs}</ComObjectRefs>
          </Static>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{APP}_PB-1" Text="General">{used}</ParameterBlock>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
""".encode()


def rcp_project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    service: ProjectService | None = None,
    sizes: dict[int, str] = SIZES,
    addresses: bool = True,
) -> tuple[ProjectService, int]:
    """A project with a SMARTtouch (RCP) that holds the made-up panel's SystemBDownload data and,
    with ``addresses``, the panel's group addresses."""
    app = parse_application_xml(application_xml(sizes), "M-0007")[0]
    proj = service or ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "project.xknx")
    monkeypatch.setattr(proj, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(proj, "_application_source", lambda *args: None)
    node_id = proj.add_device("P-1", "HP-1", "SMARTtouch", app)
    assert node_id is not None
    if addresses:
        for ga in ("1/0/1", "1/0/2", "1/0/3", "1/2/3"):
            assert proj.create_group_address(ga, f"GA {ga}") is not None
    proj.persist_device_blob(current(proj, node_id), rcp.STORED_BLOB_NAME, panel_blob())
    return proj, node_id


def current(proj: ProjectService, node_id: int) -> Device:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device


def links(proj: ProjectService, node_id: int) -> dict[str, set[tuple[int, bool]]]:
    """The device's links by object size: (raw group address, sending)."""
    result: dict[str, set[tuple[int, bool]]] = {}
    for co in current(proj, node_id).com_objects:
        if co.db_id is None:
            continue
        for link in proj.get_links_for_com_object(co.db_id):
            ga = proj.get_group_address(link.group_address_id)
            assert ga is not None
            result.setdefault(co.object_size, set()).add((ga.raw, link.is_sending))
    return result
