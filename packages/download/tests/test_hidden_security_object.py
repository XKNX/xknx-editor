"""A secure device that shows its Security Interface Object at no one-octet index (seen on a
mask 0021 push button): it is addressed by type and instance over the extended services."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest
from xknx.telegram import Telegram
from xknx.telegram.apci import (
    APCI,
    FunctionPropertyCommand,
    FunctionPropertyExtCommand,
    MemoryExtendedWrite,
    MemoryWrite,
    PropertyExtValueRead,
    PropertyExtValueResponse,
    PropertyExtValueWriteCon,
    PropertyExtValueWriteConRes,
    PropertyValueWrite,
    ReturnCode,
)

from xknxeditor.download.errors import LoadStateError, PropertyAccessRejected
from xknxeditor.download.image import DownloadImage
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer, extended_object
from xknxeditor.download.secure_config import (
    PID_GO_SECURITY_FLAGS,
    PID_SECURITY_MODE,
    PID_TOOL_KEY,
    SECURITY_OBJECT,
    SecurityTables,
    commissioning_controls,
    plain_controls,
    table_controls,
)
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.namespaces.intermediate.load_procedures_t_load_procedure import (
    LoadProceduresLoadProcedure,
)
from xknxeditor.prod import Application

from .test_extended_objects import _SYSTEM, RecordsDevice

# Where the fake keeps the object: past a gap, so no scan of the indexes reaches it.
_HIDDEN = 300


def _device() -> RecordsDevice:
    return RecordsDevice(object_types={**_SYSTEM, _HIDDEN: SECURITY_OBJECT})


async def test_a_hidden_security_object_is_located_by_type() -> None:
    device = _device()
    index = await DeviceProgrammer(device).locate_object(SECURITY_OBJECT)
    assert extended_object(index) == (SECURITY_OBJECT, 1)
    assert isinstance(device.ext_sent()[-1], PropertyExtValueRead)


async def test_a_device_without_a_security_object_still_fails() -> None:
    device = RecordsDevice(object_types=dict(_SYSTEM))
    with pytest.raises(LoadStateError, match="object type 17 occurrence 0 not found"):
        await DeviceProgrammer(device).locate_object(SECURITY_OBJECT)


async def test_a_visible_security_object_keeps_its_index() -> None:
    device = RecordsDevice(object_types={**_SYSTEM, 5: SECURITY_OBJECT})
    assert await DeviceProgrammer(device).locate_object(SECURITY_OBJECT) == 5
    assert device.ext_sent() == []


async def _run(device: RecordsDevice, mask: str, *, go_flags: bytes) -> None:
    tables = SecurityTables(
        group_keys=((1, bytes(range(16))),),
        individual_addresses=((0x1101, 5),),
        go_flags=go_flags,
        p2p_keys=(),
    )
    await _run_controls(
        device, mask, [*commissioning_controls(bytes(16)), *table_controls(tables)]
    )


async def _run_controls(
    device: RecordsDevice, mask: str, controls: list[object]
) -> None:
    procedure = LoadProceduresLoadProcedure(choice=controls)  # type: ignore[arg-type]
    application = cast(
        "Application",
        SimpleNamespace(
            load_procedures=LoadProcedures(load_procedure=[procedure]),
            load_procedure_style=LoadProcedureStyle.PRODUCT_PROCEDURE,
            manufacturer_id="M-00E1",
            program=SimpleNamespace(
                pei_type=0,
                application_number=0xE024,
                application_version=0x30,
                mask_version=mask,
                is_secure_enabled=True,
                static=SimpleNamespace(
                    options=SimpleNamespace(supports_extended_property_services=True)
                ),
            ),
        ),
    )

    runner = LoadProcedureRunner(
        application,
        DownloadImage(segments=(), properties=()),
        DeviceProgrammer(device, max_apdu_length=50),
    )
    # The device is commissioned already and uses the project's Tool Key.
    runner._manager = SimpleNamespace(active_key=bytes(16))  # type: ignore[assignment]
    await runner.run()


class KeepsFlagsDevice(RecordsDevice):
    """Rejects the reset of its group object security flags to 0 elements, as the devices the
    hidden object was seen on; an empty table grows as flags are written."""

    def __init__(
        self,
        flags: bytes = b"\x03" * 71,
        *,
        reset_code: ReturnCode = ReturnCode.E_DATA_TYPE_CONFLICT,
    ) -> None:
        super().__init__(object_types={**_SYSTEM, _HIDDEN: SECURITY_OBJECT})
        self.flags = bytearray(flags)  # of an earlier download
        self.grows = not flags
        self.reset_code = reset_code

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if getattr(payload, "property_id", None) != PID_GO_SECURITY_FLAGS:
            return await super().request(payload, expected)
        self.sent.append(payload)
        if isinstance(payload, PropertyExtValueRead):
            assert payload.start_index == 0
            return self._telegram(
                PropertyExtValueResponse(
                    interface_object_type=SECURITY_OBJECT,
                    object_instance=1,
                    property_id=PID_GO_SECURITY_FLAGS,
                    nr_of_elem=1,
                    start_index=0,
                    data=len(self.flags).to_bytes(2, "big"),
                )
            )
        assert isinstance(payload, PropertyExtValueWriteCon)
        start, count = payload.start_index, payload.nr_of_elem
        code = ReturnCode.E_SUCCESS
        if start == 0:
            code = self.reset_code
        else:
            if self.grows:
                self.flags.extend(bytes(max(0, start + count - 1 - len(self.flags))))
            assert start + count - 1 <= len(self.flags)
            self.flags[start - 1 : start - 1 + count] = payload.data
        return self._telegram(
            PropertyExtValueWriteConRes(
                interface_object_type=SECURITY_OBJECT,
                object_instance=1,
                property_id=PID_GO_SECURITY_FLAGS,
                return_code=code,
                nr_of_elem=count,
                start_index=start,
            )
        )


async def test_flags_that_cannot_be_reset_are_zeroed() -> None:
    device = KeepsFlagsDevice()
    await _run(device, "MV-0021", go_flags=b"\x00" * 32 + b"\x03\x03")
    assert device.flags == b"\x00" * 32 + b"\x03\x03" + b"\x00" * 37


async def test_an_empty_table_that_rejects_its_reset_is_filled() -> None:
    device = KeepsFlagsDevice(flags=b"")
    await _run(device, "MV-0021", go_flags=b"\x00" * 8 + b"\x03")
    assert device.flags == b"\x00" * 8 + b"\x03"


async def test_switching_security_off_zeroes_flags_that_cannot_be_reset() -> None:
    device = KeepsFlagsDevice()
    await _run_controls(device, "MV-0021", plain_controls(p2p=False))
    assert device.flags == bytes(71)
    assert device.load_states[_HIDDEN] == LoadState.LOADED
    assert (_HIDDEN, PID_SECURITY_MODE) in device.function_properties


async def test_another_rejection_of_the_flags_reset_stops_the_download() -> None:
    device = KeepsFlagsDevice(reset_code=ReturnCode.E_ACCESS_READ_ONLY)
    with pytest.raises(PropertyAccessRejected, match="E_ACCESS_READ_ONLY"):
        await _run(device, "MV-0021", go_flags=b"\x03")
    assert device.flags == b"\x03" * 71


@pytest.mark.parametrize("mask", ["MV-0021", "MV-0012"])
async def test_the_secure_steps_reach_a_hidden_security_object(mask: str) -> None:
    device = _device()
    await _run(device, mask, go_flags=b"\x03")
    assert (_HIDDEN, PID_SECURITY_MODE) in device.function_properties
    assert device.load_states[_HIDDEN] == LoadState.LOADED
    # The Tool Key it uses already is not written again.
    assert (_HIDDEN, PID_TOOL_KEY) not in device.properties
    # Nothing of it goes to a one-octet object index or to a memory address.
    assert any(isinstance(p, FunctionPropertyExtCommand) for p in device.sent)
    assert not any(
        isinstance(
            p,
            FunctionPropertyCommand
            | PropertyValueWrite
            | MemoryWrite
            | MemoryExtendedWrite,
        )
        for p in device.sent
    )
