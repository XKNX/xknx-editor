"""Property controls addressed by object type over the extended property services."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest
from xknx.telegram.apci import (
    PropertyDescriptionRead,
    PropertyExtDescriptionRead,
    PropertyExtValueWriteCon,
    PropertyValueRead,
    PropertyValueWrite,
    ReturnCode,
)

from packages.download.tests.extended_properties_support import (
    _IP_OBJECT,
    ExtendedDevice,
)
from xknxeditor.download.errors import PropertyAccessRejected
from xknxeditor.download.image import DownloadImage
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.namespaces.intermediate.load_procedures_t_load_procedure import (
    LoadProceduresLoadProcedure,
)
from xknxeditor.prod import Application

from .conftest import FakeDevice

_NAME = b"\xa0\xa0" + b" " * 14


def _application(*, extended: bool) -> Application:
    control = LdCtrlWriteProp(
        obj_type=_IP_OBJECT,
        prop_id=201,
        count=16,
        verify=True,
        inline_data=_NAME,
    )
    procedure = LoadProceduresLoadProcedure(choice=[control])  # type: ignore[list-item]
    return cast(
        "Application",
        SimpleNamespace(
            load_procedures=LoadProcedures(load_procedure=[procedure]),
            load_procedure_style=LoadProcedureStyle.PRODUCT_PROCEDURE,
            manufacturer_id="M-00FA",
            program=SimpleNamespace(
                pei_type=0,
                application_number=0xA502,
                application_version=0x13,
                mask_version="MV-07B0",
                is_secure_enabled=False,
                static=SimpleNamespace(
                    options=SimpleNamespace(
                        supports_extended_property_services=extended
                    )
                ),
            ),
        ),
    )


def _runner(device: FakeDevice, *, extended: bool) -> LoadProcedureRunner:
    return LoadProcedureRunner(
        _application(extended=extended),
        DownloadImage(segments=(), properties=()),
        DeviceProgrammer(device, max_apdu_length=50),
    )


async def test_object_type_is_written_over_extended_services() -> None:
    device = ExtendedDevice()
    await _runner(device, extended=True).run()

    assert device.ext_values[(_IP_OBJECT, 1, 201)] == _NAME
    (description,) = [
        p for p in device.sent if isinstance(p, PropertyExtDescriptionRead)
    ]
    assert (description.interface_object_type, description.object_instance) == (
        _IP_OBJECT,
        1,
    )
    # Neither the object list nor index based property services are used.
    assert not any(
        isinstance(p, PropertyValueRead | PropertyValueWrite | PropertyDescriptionRead)
        for p in device.sent
    )


async def test_preflight_reads_over_extended_services() -> None:
    device = ExtendedDevice()
    device.ext_values[(_IP_OBJECT, 1, 201)] = bytes(16)

    report = await _runner(device, extended=True).preflight()

    (prop,) = report.properties
    assert (prop.object_type, prop.object_label, prop.property_id) == (
        _IP_OBJECT,
        "type 11",
        201,
    )
    assert prop.current == bytes(16) and prop.planned == _NAME
    assert not any(isinstance(p, PropertyExtValueWriteCon) for p in device.sent)


async def test_rejected_extended_write_fails_the_download() -> None:
    device = ExtendedDevice(return_code=ReturnCode.E_ACCESS_DENIED)
    with pytest.raises(PropertyAccessRejected, match="E_ACCESS_DENIED"):
        await _runner(device, extended=True).run()


async def test_without_the_option_the_object_index_is_used() -> None:
    device = ExtendedDevice()
    await _runner(device, extended=False).run()

    assert not any(
        isinstance(p, PropertyExtDescriptionRead | PropertyExtValueWriteCon)
        for p in device.sent
    )
    write = next(p for p in device.sent if isinstance(p, PropertyValueWrite))
    assert (write.object_index, write.property_id) == (5, 201)
