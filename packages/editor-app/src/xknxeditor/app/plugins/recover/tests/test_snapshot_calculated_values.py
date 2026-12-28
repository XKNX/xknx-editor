"""A snapshot from before the calculations ran gets what they compute when it is imported."""

from __future__ import annotations

import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from xknxeditor.app.plugins.recover.messages import S
from xknxeditor.app.plugins.recover.service import RecoverService
from xknxeditor.app.plugins.recover.tests.service_support import _FakeAPI, _FakeProject
from xknxeditor.catalog.core.products import ProductFacts
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.recover import (
    RecoveredDevice,
    RecoveredParameters,
    snapshots_json,
)
from xknxeditor.recover.tables_decode import DecodedLink

_APP = "M-00FA_A-0007-01-0000"
_CHANNELS = f"{_APP}_P-1_R-1"
_COUNT = f"{_APP}_P-2_R-2"
_CHANNEL = f"{_APP}_MD-1"
_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FA">
      <ApplicationPrograms>
        <ApplicationProgram Id="{_APP}" ApplicationNumber="7" ApplicationVersion="1"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Calculated repeat count"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <Code>
              <AbsoluteSegment Id="{_APP}_AS-0000" Address="0" Size="4"><Data>AAAAAA==</Data></AbsoluteSegment>
            </Code>
            <ParameterTypes>
              <ParameterType Id="{_APP}_PT-N" Name="N">
                <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="1" maxInclusive="8" />
              </ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{_APP}_P-1" Name="Channels" ParameterType="{_APP}_PT-N" Text="Number of channels" Value="1">
                <Memory CodeSegment="{_APP}_AS-0000" Offset="0" BitOffset="0" />
              </Parameter>
              <Parameter Id="{_APP}_P-2" Name="Count" ParameterType="{_APP}_PT-N" Text="" Access="None" Value="1" />
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{_CHANNELS}" RefId="{_APP}_P-1" />
              <ParameterRef Id="{_COUNT}" RefId="{_APP}_P-2" />
            </ParameterRefs>
            <ParameterCalculations>
              <ParameterCalculation Id="{_APP}_PC-1" Name="Count" Language="JavaScript">
                <LRTransformation>n = c;</LRTransformation>
                <LParameters><ParameterRefRef RefId="{_CHANNELS}" AliasName="c" /></LParameters>
                <RParameters><ParameterRefRef RefId="{_COUNT}" AliasName="n" /></RParameters>
              </ParameterCalculation>
            </ParameterCalculations>
            <Allocators>
              <Allocator Id="{_APP}_L-1" Name="Objects" Start="1" maxInclusive="9" />
            </Allocators>
          </Static>
          <ModuleDefs>
            <ModuleDef Id="{_CHANNEL}" Name="Channel">
              <Arguments>
                <Argument Id="{_CHANNEL}_A-1" Name="ObjectBase" Allocates="1" />
              </Arguments>
              <Static>
                <ComObjects>
                  <ComObject Id="{_CHANNEL}_O-3-0" Name="Switch" Text="Switch" Number="0" FunctionText=""
                      ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled"
                      TransmitFlag="Disabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled"
                      BaseNumber="{_CHANNEL}_A-1" />
                </ComObjects>
                <ComObjectRefs>
                  <ComObjectRef Id="{_CHANNEL}_O-3-0_R-1" RefId="{_CHANNEL}_O-3-0" />
                </ComObjectRefs>
              </Static>
              <Dynamic>
                <ParameterBlock Id="{_CHANNEL}_PB-1" Text="Channel">
                  <ComObjectRefRef RefId="{_CHANNEL}_O-3-0_R-1" />
                </ParameterBlock>
              </Dynamic>
            </ModuleDef>
          </ModuleDefs>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{_APP}_PB-1" Text="General">
                <ParameterRefRef RefId="{_CHANNELS}" />
              </ParameterBlock>
              <Repeat Id="{_APP}_X-1" Name="Channels" ParameterRefId="{_COUNT}">
                <Module Id="{_CHANNEL}_M-1" RefId="{_CHANNEL}">
                  <NumericArg RefId="{_CHANNEL}_A-1" AllocatorRefId="{_APP}_L-1" />
                </Module>
              </Repeat>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
"""


def _service(xml: str) -> RecoverService:
    application = parse_application_xml(xml.encode(), "M-00FA")[0]
    product = SimpleNamespace(
        hardware_name=None,
        manufacturer_name=None,
        product_ref_id="P-1",
        hardware2program_ref_id="HP-1",
        name="Channels",
        order_number="",
        application_id=application.id,
        application_version=application.program.application_version,
        has_catalog_item=True,
    )
    api = _FakeAPI(_FakeProject(refs=[]))
    api.connection.master = None
    api.catalog = SimpleNamespace(  # type: ignore[attr-defined]
        io_lock=threading.RLock(),
        generation=0,
        find_products_for_application=lambda **_kwargs: [product],
        get_application=lambda _id: application,
        factory_image=lambda _id: None,
        product_name=lambda product: product.name or "",
        product_facts=lambda _id: ProductFacts(
            application.program.mask_version, False, None, None, ()
        ),
    )
    return RecoverService(api)  # type: ignore[arg-type]


def _device(number: int, channels: int) -> RecoveredDevice:
    return RecoveredDevice(
        address=f"1.1.{number}",
        application_id=_APP,
        device_address=0x1100 + number,
        group_addresses=[0x0A00 + n for n in range(1, channels + 1)],
        links=[
            DecodedLink(0x0A00 + n, n, sending=True) for n in range(1, channels + 1)
        ],
        group_objects={},
        parameters=RecoveredParameters(values={_CHANNELS: str(channels)}, unknown=[]),
        mask_version=0x07B0,
    )


def test_a_snapshot_gets_the_calculated_values_before_its_objects() -> None:
    """Three channels read, the repeat count they compute missing (an older snapshot): the
    import computes it, so the objects of all three channels have their references."""
    service = _service(_XML)
    device = _device(3, 3)
    assert service.import_snapshot(snapshots_json([device]), "old.json") == 1
    (entry,) = service.entries
    assert entry.recovered is not None
    assert entry.recovered.parameters.values[_COUNT] == "3"
    refs = entry.recovered.com_object_refs
    assert refs is not None
    assert {1, 2, 3} <= set(refs)


@pytest.mark.parametrize("calculated", [False, True])
def test_an_impossible_channel_count_does_not_stop_the_snapshot_import(
    calculated: bool,
) -> None:
    service = _service(_XML.replace('maxInclusive="9"', 'maxInclusive="2"'))
    bad = _device(1, 3)
    if calculated:
        bad = replace(
            bad, parameters=RecoveredParameters({_CHANNELS: "3", _COUNT: "3"}, [])
        )
    snapshot = snapshots_json([bad, _device(2, 2)])
    assert service.import_snapshot(snapshot, "site.json") == 2
    failed, valid = service.entries
    assert failed.address == "1.1.1"
    assert failed.state == S.STATE_ERROR
    assert failed.recovered is None
    assert failed.error and "allocator" in failed.error
    assert valid.address == "1.1.2"
    assert valid.recovered is not None
    assert valid.recovered.parameters.values[_COUNT] == "2"
    assert {1, 2} <= set(valid.recovered.com_object_refs or {})
