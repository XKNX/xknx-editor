"""Verify builds the group object table from the objects read, where they are read."""

from __future__ import annotations

import pytest

from xknxeditor.download.image import build_image
from xknxeditor.prod import Application
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.recover.parameters import RecoveredParameters
from xknxeditor.recover.read_config import reads_group_objects
from xknxeditor.recover.recover import RecoveredDevice
from xknxeditor.recover.tables_decode import DecodedLink
from xknxeditor.recover.verify import build_group_communication

_APP = "M-00FD_A-4301-10-0000"
_SYSTEM_300 = "MV-0300-01000001000000000000"
_SYSTEM_300_MEMORY = "MV-0300-01000000000000000000"
_GA = 0x0901


def _application(mask: str) -> Application:
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FD">
      <ApplicationPrograms>
        <ApplicationProgram Id="{_APP}" ApplicationNumber="17153" ApplicationVersion="16"
            ProgramType="ApplicationProgram" MaskVersion="{mask}" Name="Objects"
            LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <ComObjectTable>
              <ComObject Id="{_APP}_O-1" Name="Switch" Text="Switch" Number="1" FunctionText="Switch" ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled" DatapointType="DPST-1-1" />
            </ComObjectTable>
            <ComObjectRefs>
              <ComObjectRef Id="{_APP}_O-1_R-1" RefId="{_APP}_O-1" />
            </ComObjectRefs>
            <AddressTable MaxEntries="40" />
            <AssociationTable MaxEntries="40" />
            <LoadProcedures>
              <LoadProcedure>
                <LdCtrlRestart />
              </LoadProcedure>
            </LoadProcedures>
          </Static>
          <Dynamic>
            <ChannelIndependentBlock>
              <ComObjectRefRef RefId="{_APP}_O-1_R-1" />
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
"""
    return parse_application_xml(xml.encode(), "M-00FD")[0]


def _recovered() -> RecoveredDevice:
    """A device read back with one link and, as read, no group object."""
    return RecoveredDevice(
        address="1.1.5",
        application_id=_APP,
        device_address=0x1105,
        group_addresses=[_GA],
        links=[DecodedLink(_GA, 1, sending=True)],
        group_objects={},
        parameters=RecoveredParameters(values={}, unknown=[]),
    )


@pytest.mark.parametrize(
    ("mask", "read"),
    [
        (_SYSTEM_300, False),
        (_SYSTEM_300_MEMORY, False),
        ("MV-07B0", True),
        ("MV-0705", True),
        ("MV-0701", True),
    ],
)
def test_system_300_is_read_without_its_group_objects(mask: str, read: bool) -> None:
    assert reads_group_objects(_application(mask)) is read


def test_system_300_links_survive_without_group_objects_read() -> None:
    """System 300 reads no group object: Verify takes the application's objects, so the
    links read stay in the tables it compares with the device."""
    app = _application(_SYSTEM_300)
    communication = build_group_communication(_recovered(), app)
    assert communication.group_object_descriptors is None
    tables = build_image(app, group_communication=communication).property_tables
    assert tables is not None
    assert tables.group_addresses == (_GA,)
    assert len(tables.associations) == 1


def test_no_group_object_read_on_system_b_stays_authoritative() -> None:
    """System B reads its group objects; none read (records of 00 00 left out) means none,
    not the application's."""
    communication = build_group_communication(_recovered(), _application("MV-07B0"))
    assert communication.group_object_descriptors == {}
