"""Choosing the product of a device already read: its result is worked out again for that product
from what a snapshot holds, with no bus."""

from __future__ import annotations

import struct
import threading
import time
import zlib
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.recover import service as recover_service
from editor_gui.plugins.recover.messages import S
from editor_gui.plugins.recover.service import (
    RecoverEntry,
    RecoverService,
    Verification,
)
from xknxeditor.catalog.core.products import ProductFacts, ProductSummary
from xknxeditor.download.preflight import PreflightReport
from xknxeditor.prod import parse_application_xml
from xknxeditor.recover import (
    RecoveredDevice,
    RecoveredParameters,
    snapshots_json,
)

from .test_matching import Catalog

_APP = "M-00FA_A-0009-01-0000"
# A channel, and its delay, which only a channel in use shows: both in one property.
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
    catalog: _Products, *, delay: int = 7
) -> tuple[RecoverService, RecoverEntry]:
    """A device of a snapshot, not in use and with ``delay`` in its property: this fits only a
    product that leaves the factory with it. There is no bus and no open project."""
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


def _finish(service: RecoverService) -> None:
    end = time.monotonic() + 20
    while service.busy:
        assert time.monotonic() < end, "timed out"
        time.sleep(0.002)
    service.poll()


def _result(entry: RecoverEntry) -> tuple[str | None, bool, str]:
    assert entry.recovered is not None
    return entry.product_ref_id, entry.recovered.parameters.complete, entry.state


def test_the_result_is_worked_out_for_the_chosen_product() -> None:
    service, entry = _imported(_Products(a=_image(9), b=_image(7)))
    assert _result(entry) == ("P-a", False, S.STATE_INCOMPLETE)
    entry.error = "could not be added as the first product"
    entry.verify_error = "no answer"
    entry.verification = Verification.of(PreflightReport((), ()))
    service.choose_candidate("1.1.5", 1)
    _finish(service)
    assert _result(entry) == ("P-b", True, S.STATE_RECOVERED)
    assert entry.hardware2program_ref_id == "HP-b"
    assert entry.error is entry.verification is entry.verify_error is None
    # The first product again: its own result, not the last one.
    entry.selected = True
    service.choose_candidate("1.1.5", 0)
    _finish(service)
    assert _result(entry) == ("P-a", False, S.STATE_INCOMPLETE)
    assert entry.recovered is not None
    assert entry.recovered.parameters.differing_bytes == 1
    # The choice does not change what the user selected.
    assert entry.selected


def test_the_result_stays_when_the_products_do_not_differ() -> None:
    service, entry = _imported(_Products(a=_image(9), b=_image(9)))
    assert entry.recovered is not None
    before = entry.recovered.parameters
    entry.verification = checked = Verification.of(PreflightReport((), ()))
    service.choose_candidate("1.1.5", 1)
    assert not service.busy
    assert entry.product_ref_id == "P-b" and entry.recovered.parameters is before
    # Verify compared the group communication, which is the same.
    assert entry.verification is checked


def test_the_product_stays_when_the_result_cannot_be_worked_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, entry = _imported(_Products(a=_image(9), b=_image(7)))

    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("cannot be decoded")

    monkeypatch.setattr(recover_service, "search_again", fail)
    service.choose_candidate("1.1.5", 1)
    _finish(service)
    assert _result(entry) == ("P-a", False, S.STATE_INCOMPLETE)
    assert "cannot be decoded" in service.entry_detail(entry)


def test_a_device_added_during_the_search_keeps_its_product(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, entry = _imported(_Products(a=_image(9), b=_image(7)))
    go_on = threading.Event()
    real = recover_service.search_again

    def search(*args: Any, **kwargs: Any) -> Any:
        assert go_on.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(recover_service, "search_again", search)
    service.choose_candidate("1.1.5", 1)
    with pytest.raises(ValueError, match="still running"):
        service.choose_candidate("1.1.5", 0)
    entry.applied, entry.session = True, 1
    go_on.set()
    _finish(service)
    assert _result(entry) == ("P-a", False, S.STATE_INCOMPLETE)


def test_a_product_of_another_application_needs_a_new_scan() -> None:
    service, entry = _imported(_Products(a=_image(9), b=_image(7)))
    entry.catalog_candidates[1] = recover_service.replace(
        entry.catalog_candidates[1], application_id="M-00FA_A-0009-01-FFFF"
    )
    with pytest.raises(ValueError, match="another application program"):
        service.choose_candidate("1.1.5", 1)
    assert entry.product_ref_id == "P-a" and not service.busy
