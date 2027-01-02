from __future__ import annotations

import struct
import threading
import zlib
from types import SimpleNamespace
from typing import Any

from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService
from xknxeditor.app.plugins.recover.tests.matching_support import Catalog
from xknxeditor.catalog.core.products import ProductFacts, ProductSummary
from xknxeditor.download.factory_image import parse_factory_image
from xknxeditor.prod import parse_application_xml
from xknxeditor.recover import RecoveredDevice, RecoveredParameters, snapshots_json

_APP = "M-00FA_A-0009-01-0000"
_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_APP}" ApplicationNumber="9" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-0701" Name="Property"
        LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="4.0">
      <Static>
        <ParameterTypes>
          <ParameterType Id="{_APP}_PT-B" Name="B">
            <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="1" />
          </ParameterType>
          <ParameterType Id="{_APP}_PT-D" Name="D">
            <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="60" />
          </ParameterType>
        </ParameterTypes>
        <Parameters>
          <Parameter Id="{_APP}_P-1" Name="C" ParameterType="{_APP}_PT-B" Text="C" Value="0">
            <Property ObjectIndex="6" PropertyId="52" Offset="0" BitOffset="0" />
          </Parameter>
          <Parameter Id="{_APP}_P-2" Name="D" ParameterType="{_APP}_PT-D" Text="D" Value="5">
            <Property ObjectIndex="6" PropertyId="52" Offset="1" BitOffset="0" />
          </Parameter>
        </Parameters>
        <ParameterRefs>
          <ParameterRef Id="{_APP}_P-1_R-1" RefId="{_APP}_P-1" />
          <ParameterRef Id="{_APP}_P-2_R-2" RefId="{_APP}_P-2" />
        </ParameterRefs>
      </Static>
      <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{_APP}_PB-1" Text="General">
        <ParameterRefRef RefId="{_APP}_P-1_R-1" />
        <choose ParamRefId="{_APP}_P-1_R-1"><when test="1">
          <ParameterRefRef RefId="{_APP}_P-2_R-2" />
        </when></choose>
      </ParameterBlock></ChannelIndependentBlock></Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>"""


def _image(delay: int) -> bytes:
    """A product's factory image: the property with ``delay`` in it (the first application
    object)."""
    data = bytes([0, delay])
    segment = struct.pack("<IHHII", 5, 1, 52, 0, len(data)) + b"\x01" + data
    packer = zlib.compressobj(wbits=-15)
    return packer.compress(struct.pack("<Ii", 0x00010001, 1) + segment) + packer.flush()


class _Products(Catalog):
    """Products of one application, each with its factory image."""

    def __init__(self, **images: bytes) -> None:
        super().__init__(
            *(
                (
                    ProductSummary(
                        f"P-{key}", f"HP-{key}", key, key, _APP, "M-00FA", "Maker", 1
                    ),
                    ProductFacts("MV-0701", False, None, None, ()),
                )
                for key in images
            )
        )
        self._images = images
        self._application = parse_application_xml(_XML.encode(), "M-00FA")[0]

    def get_application(self, app_id: str) -> Any:
        assert app_id == _APP
        return self._application

    def factory_image(self, program_id: str) -> Any:
        return SimpleNamespace(image=self._images[program_id.removeprefix("HP-")])


def _imported(
    catalog: _Products, *, delay: int = 7, factory: bytes | None = None
) -> tuple[RecoverService, RecoverEntry]:
    """A device of a snapshot, not in use and with ``delay`` in its property: this fits only a
    product that leaves the factory with it. ``factory`` is the factory image the snapshot
    holds. There is no bus and no open project."""
    device = RecoveredDevice(
        address="1.1.5",
        application_id=_APP,
        device_address=0x1105,
        group_addresses=[],
        links=[],
        group_objects={},
        parameters=RecoveredParameters(values={}, unknown=[], differing_bytes=1),
        mask_version=0x0701,
        property_values={(6, None, 52, 0): bytes([0, delay])},
        factory_image=parse_factory_image(factory),
    )
    service = RecoverService(
        SimpleNamespace(  # type: ignore[arg-type]
            catalog=catalog,
            connection=SimpleNamespace(master=None, xknx=None),
            project=SimpleNamespace(
                download_generation=1,
                is_open=False,
                io_lock=threading.RLock(),
                project_code_page=lambda: None,
            ),
        )
    )
    assert service.import_snapshot(snapshots_json([device]), "site.json") == 1
    return service, service.entries[0]
