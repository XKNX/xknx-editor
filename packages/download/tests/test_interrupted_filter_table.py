"""The download of a coupler's filter table disturbed at each of its steps, as the one of a System B
device in :mod:`.test_interrupted_at_every_step`.

The coupler and its load controls follow the recording of a Zennio ZSYLCCL (MV-0912) in #430: the
Router object is unloaded and loaded, the coupler verifies what is written to it, clears its table
with function property 56 and echoes each A_FilterTable_Write. Not recorded, so assumed: how the
coupler refuses a telegram (no elements, no octets, a return code, as in the other tests), that it
ignores a refused A_FilterTable_Open, that the table is shut again on a new connection, and that it
takes the table in any load state.

A coupler with the extended memory services gets the table with those instead, as ETS writes it to
a Schneider MTN6500-0101 (MV-0912)."""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable
from types import SimpleNamespace
from typing import cast

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionError
from xknx.telegram import Telegram
from xknx.telegram.apci import (
    APCI,
    AuthorizeRequest,
    AuthorizeResponse,
    DeviceDescriptorRead,
    DeviceDescriptorResponse,
    FilterTableOpen,
    FilterTableRead,
    FilterTableResponse,
    FilterTableWrite,
    FunctionPropertyCommand,
    FunctionPropertyStateResponse,
    MemoryExtendedWrite,
    MemoryExtendedWriteResponse,
    MemoryRead,
    MemoryResponse,
    MemoryWrite,
    PropertyDescriptionRead,
    PropertyDescriptionResponse,
    PropertyValueRead,
    PropertyValueResponse,
    PropertyValueWrite,
    ReturnCode,
)

from xknxeditor.download.download import download
from xknxeditor.download.errors import DownloadError, PartialDownloadError
from xknxeditor.download.filter_table import build_filter_table
from xknxeditor.download.image import DownloadImage
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.application_program_static_t_options import (
    ApplicationProgramStaticOptions,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_base_t import LdCtrlBase
from xknxeditor.namespaces.intermediate.ld_ctrl_clear_lcfilter_table_t import (
    LdCtrlClearLcfilterTable,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import LdCtrlCompareProp
from xknxeditor.namespaces.intermediate.ld_ctrl_connect_t import LdCtrlConnect
from xknxeditor.namespaces.intermediate.ld_ctrl_disconnect_t import LdCtrlDisconnect
from xknxeditor.namespaces.intermediate.ld_ctrl_load_completed_t import (
    LdCtrlLoadCompleted,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_t import LdCtrlLoad
from xknxeditor.namespaces.intermediate.ld_ctrl_mem_addr_space_t import (
    LdCtrlMemAddrSpace,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp
from xknxeditor.namespaces.intermediate.mask_version_t_management_model import (
    MaskVersionManagementModel,
)
from xknxeditor.prod import Application, MasterData

from .test_interrupted_at_every_step import (
    _connect,  # noqa: F401  # pyright: ignore[reportPrivateUsage, reportUnusedImport]
    _Disturbance,  # pyright: ignore[reportPrivateUsage]
    _Disturbed,  # pyright: ignore[reportPrivateUsage]
)
from .test_procedure import _application  # pyright: ignore[reportPrivateUsage]

_MASK = "MV-0912"
_ROUTER = 1
_ROUTER_TYPE = 6
_CLEAR = (_ROUTER, 56, b"\x00\x01")
_VERIFY_MODE = (0, 14)
_START = 0x0200
# Five blocks of the A_FilterTable services: the whole table takes 745, with nothing new in them.
_SIZE = 50
_MEMORY = bytes(range(1, 31))
# In the first and last octet, two in a row, and across the end of a block.
_NEW = build_filter_table([1, 80, 88, 200, 201, 399], length=_SIZE)
# Routed before: some of the same octets, some that the new table has empty.
_OLD = build_filter_table([2, 40, 88, 300, 398], length=_SIZE)

_EXPECTED = (DownloadError, ManagementConnectionError, asyncio.CancelledError)


class _Coupler(_Disturbed):
    """A line coupler of mask MV-0912 as recorded in #430, loaded with another table before."""

    def __init__(self, *, clears: bool, verifies: bool) -> None:
        super().__init__({0: 0, _ROUTER: _ROUTER_TYPE}, 0x0912)
        self._clears = clears
        self.properties[0, 12] = b"\x00\x71"
        # Without the property there is no verify mode.
        self.properties[_VERIFY_MODE] = b"\x00" if verifies else b""
        for property_id in (52, 53, 54, 55):
            self.properties[_ROUTER, property_id] = b"\x01"
        self.load_states[_ROUTER] = LoadState.LOADED
        self.memory = dict.fromkeys(range(0x0108, 0x0108 + len(_MEMORY)), 0xFF)
        self.filter_table = {_START + n: octet for n, octet in enumerate(_OLD)}
        # Whether anything that changes the coupler was sent to it.
        self.sent_a_change = False

    @property
    def table(self) -> bytes:
        return bytes(self.filter_table[_START + n] for n in range(_SIZE))

    @property
    def _echoes(self) -> bool:
        return self.properties.get(_VERIFY_MODE) == b"\x04"

    def connected(self) -> None:
        super().connected()
        self.filter_table_open = False

    def state(self) -> tuple[object, ...]:
        return (*super().state(), self.table)

    async def _exchange(self, payload: APCI, send: Callable[[], object]) -> object:
        if isinstance(
            payload,
            PropertyValueWrite
            | MemoryWrite
            | MemoryExtendedWrite
            | FilterTableWrite
            | FunctionPropertyCommand,
        ) and not (
            isinstance(payload, PropertyValueWrite)
            and (payload.object_index, payload.property_id) == _VERIFY_MODE
        ):
            self.sent_a_change = True
        return await super()._exchange(payload, send)

    async def answer(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if isinstance(payload, FunctionPropertyCommand):
            if not self._clears:
                return cast(Telegram, self.refusal(payload))
            assert (payload.object_index, payload.property_id, payload.data) == _CLEAR
            self.filter_table = dict.fromkeys(self.filter_table, 0)
        if isinstance(payload, MemoryExtendedWrite) and payload.address >= _START:
            for n, octet in enumerate(payload.data):
                self.filter_table[payload.address + n] = octet
            return self._telegram(MemoryExtendedWriteResponse(0, payload.address))
        if isinstance(payload, FilterTableWrite):
            assert self._echoes
            # The echo in verify mode, with no octets while the table is shut. (The one of
            # FakeDevice counts as a second telegram.)
            if not self.filter_table_open:
                return cast(Telegram, self.refusal(payload))
            await self.take(payload, True)
            return self._telegram(
                FilterTableResponse(
                    filter_table_address=payload.filter_table_address, data=payload.data
                )
            )
        return await super().answer(payload, expected)

    def refusal(self, payload: APCI) -> Telegram | None:
        if isinstance(payload, PropertyValueRead | PropertyValueWrite):
            return self._telegram(
                PropertyValueResponse(
                    object_index=payload.object_index,
                    property_id=payload.property_id,
                    count=0,
                    start_index=payload.start_index,
                    data=b"",
                )
            )
        if isinstance(payload, PropertyDescriptionRead):
            return self._telegram(
                PropertyDescriptionResponse(
                    object_index=payload.object_index,
                    property_id=payload.property_id,
                    type_=0,
                    max_count=0,
                )
            )
        if isinstance(payload, MemoryExtendedWrite):
            return self._telegram(
                MemoryExtendedWriteResponse(ReturnCode.E_ERROR.value, payload.address)
            )
        if isinstance(payload, MemoryRead) or (
            isinstance(payload, MemoryWrite) and self._echoes
        ):
            return self._telegram(MemoryResponse(address=payload.address, data=b""))
        if isinstance(payload, FilterTableRead) or (
            isinstance(payload, FilterTableWrite) and self._echoes
        ):
            return self._telegram(
                FilterTableResponse(
                    filter_table_address=payload.filter_table_address, data=b""
                )
            )
        if isinstance(payload, FunctionPropertyCommand):
            return self._telegram(
                FunctionPropertyStateResponse(
                    object_index=payload.object_index,
                    property_id=payload.property_id,
                    return_code=1,
                    data=b"",
                )
            )
        if isinstance(payload, AuthorizeRequest):
            return self._telegram(AuthorizeResponse(level=15))
        if isinstance(payload, DeviceDescriptorRead):  # every device answers it
            return self._telegram(
                DeviceDescriptorResponse(descriptor=0, value=self.descriptor)
            )
        assert isinstance(payload, FilterTableOpen | FilterTableWrite | MemoryWrite)
        return None


@functools.cache
def _coupler_application(extended: bool) -> Application:
    """The load controls recorded in #430, with made-up data."""
    controls: list[LdCtrlBase] = [
        LdCtrlConnect(),
        LdCtrlCompareProp(
            obj_idx=0, prop_id=12, start_element=1, count=1, inline_data=b"\x00\x71"
        ),
        LdCtrlUnload(lsm_idx=_ROUTER),
        LdCtrlLoad(lsm_idx=_ROUTER),
        *(
            LdCtrlWriteProp(
                obj_idx=_ROUTER,
                prop_id=property_id,
                start_element=1,
                count=1,
                verify=True,
                inline_data=b"\x17",
            )
            for property_id in (52, 53, 54, 55)
        ),
        LdCtrlWriteMem(
            address=0x0108, size=len(_MEMORY), verify=True, inline_data=_MEMORY
        ),
        LdCtrlClearLcfilterTable(use_function_prop=True),
        LdCtrlWriteMem(
            address=_START,
            size=_SIZE,
            verify=True,
            inline_data=None,
            address_space=LdCtrlMemAddrSpace.LC_FILTER,
        ),
        LdCtrlLoadCompleted(lsm_idx=_ROUTER),
        LdCtrlDisconnect(),
    ]
    application = _application(*controls)
    program = cast(SimpleNamespace, application.program)
    program.mask_version = _MASK
    program.static = SimpleNamespace(
        options=ApplicationProgramStaticOptions(
            line_coupler0912_new_programming_style=True,
            supports_extended_memory_services=extended,
        )
    )
    return application


async def _run(coupler: _Coupler, extended: bool) -> None:
    mask = SimpleNamespace(
        id=_MASK,
        management_model=MaskVersionManagementModel.BCU1,
        hawk_configuration_data=[
            SimpleNamespace(
                legacy_version=None,
                interface_objects=SimpleNamespace(
                    interface_object=[
                        SimpleNamespace(index=0, object_type=0),
                        SimpleNamespace(index=_ROUTER, object_type=_ROUTER_TYPE),
                    ]
                ),
                features=SimpleNamespace(
                    feature=[SimpleNamespace(name="AuthorizeLevels", value=4)]
                ),
                memory_segments=None,
                procedures=None,
                resources=None,
            )
        ],
    )
    raw = SimpleNamespace(mask_versions=SimpleNamespace(mask_version=[mask]))
    task = asyncio.create_task(
        download(
            cast(XKNX, coupler),
            "1.1.0",
            _coupler_application(extended),
            image=DownloadImage((), (), filter_table=_NEW),
            master=cast(MasterData, SimpleNamespace(raw=raw)),
            scope=DownloadScope.FULL,
            max_apdu_length=15,
            expected_descriptor=0x0912,
        )
    )
    coupler.cancel = task.cancel
    await task


@pytest.mark.parametrize("disturbance", _Disturbance)
@pytest.mark.parametrize(
    ("verifies", "extended"),
    [(True, False), (False, False), (True, True)],
    ids=["echo", "read back", "extended"],
)
@pytest.mark.parametrize("clears", [True, False], ids=["cleared", "written whole"])
async def test_a_disturbed_filter_table_download_is_told_and_can_be_repeated(
    clears: bool, verifies: bool, extended: bool, disturbance: _Disturbance
) -> None:
    undisturbed = _Coupler(clears=clears, verifies=verifies)
    before = undisturbed.state()
    await _run(undisturbed, extended)
    loaded = undisturbed.state()
    assert undisturbed.table == _NEW != _OLD
    assert undisturbed.load_states == {_ROUTER: LoadState.LOADED}
    if extended:
        assert undisturbed.properties[_VERIFY_MODE] == b"\x00"
    wrong: list[str] = []
    for step in range(1, undisturbed.count + 1):
        coupler = _Coupler(clears=clears, verifies=verifies)
        coupler.disturb(step, disturbance)
        said = ""
        try:
            await _run(coupler, extended)
        except PartialDownloadError as error:
            # Not a mistake of the simulated coupler.
            assert isinstance(error.__cause__, _EXPECTED), error
            if not coupler.sent_a_change:
                said = "said that it had begun to write"
        except _EXPECTED:
            if coupler.state() != before:
                said = "did not say that it had begun to write"
        else:
            if coupler.state() != loaded:
                said = "reported success for another content"
        assert coupler.disturbed is not None
        if said:
            wrong.append(f"step {step} ({coupler.disturbed}): {said}")
        coupler.recover()
        await _run(coupler, extended)
        if coupler.state() != loaded:
            wrong.append(f"step {step} ({coupler.disturbed}): not restored afterwards")
    assert wrong == []
