from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.namespaces.intermediate.load_procedures_t_load_procedure import (
    LoadProceduresLoadProcedure,
)

from .conftest import FakeDevice

if True:  # keep import used for typing without a runtime dependency cycle
    from xknxeditor.prod import Application

_ADDRESS_TABLE_TYPE = 1


def _application(*controls: object) -> Application:
    """Wrap Load Controls into a minimal application stand-in."""
    procedure = LoadProceduresLoadProcedure(choice=list(controls))  # type: ignore[arg-type]
    load_procedures = LoadProcedures(load_procedure=[procedure])
    fake = SimpleNamespace(
        load_procedures=load_procedures,
        load_procedure_style=LoadProcedureStyle.PRODUCT_PROCEDURE,
        manufacturer_id="M-0072",
        program=SimpleNamespace(
            id="M-0072_A-0001-01-0000",
            original_manufacturer=None,
            pei_type=1,
            application_number=1,
            application_version=1,
            mask_version="MV-07B0",
        ),
    )
    return cast("Application", fake)


def _device(object_types: dict[int, int] | None = None) -> FakeDevice:
    """System B test device matching ``_application``'s MV-07B0 mask."""
    types = (
        object_types
        if object_types is not None
        else {0: 0x0000, 1: _ADDRESS_TABLE_TYPE}
    )
    return FakeDevice(object_types=types, descriptor=0x07B0)


class _FakeManager:
    """Connection manager handing out one fake device, counting open/close."""

    def __init__(self, device: FakeDevice) -> None:
        self.device = device
        self.opens = 0
        self.closes = 0

    async def open(self) -> FakeDevice:
        self.opens += 1
        return self.device

    async def close(self) -> None:
        self.closes += 1
