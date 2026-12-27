from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from xknxeditor.namespaces.intermediate.application_program_static_t_options import (
    ApplicationProgramStaticOptions,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_connect_t import LdCtrlConnect
from xknxeditor.namespaces.intermediate.ld_ctrl_disconnect_t import LdCtrlDisconnect
from xknxeditor.namespaces.intermediate.ld_ctrl_mem_addr_space_t import (
    LdCtrlMemAddrSpace,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem

from .conftest import FakeDevice
from .procedure_support import _application

if TYPE_CHECKING:
    from xknxeditor.prod import Application

_ROUTER = 6


def _app(mask: str, *controls: object, legacy: bool = False) -> Application:
    application = _application(LdCtrlConnect(), *controls, LdCtrlDisconnect())
    program = cast("SimpleNamespace", application.program)
    program.mask_version = mask
    if legacy:
        program.static = SimpleNamespace(
            options=ApplicationProgramStaticOptions(legacy_no_memory_verify_mode=True)
        )
    return application


def _coupler() -> FakeDevice:
    return FakeDevice(object_types={0: 0, 1: _ROUTER}, descriptor=0x0912)


def _filter_write(size: int) -> LdCtrlWriteMem:
    return LdCtrlWriteMem(
        address=0x200,
        size=size,
        verify=True,
        inline_data=None,
        address_space=LdCtrlMemAddrSpace.LC_FILTER,
    )
