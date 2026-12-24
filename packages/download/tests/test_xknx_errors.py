"""What xknx's address procedures report only in a text is told by the class of the error."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import pytest
from xknx.exceptions import ManagementConnectionError, ManagementConnectionTimeout
from xknx.telegram import IndividualAddress

from xknxeditor.download import commissioning, unload
from xknxeditor.download.errors import (
    AddressNotTaken,
    NoDeviceInProgrammingMode,
    SeveralDevicesInProgrammingMode,
    SeveralDevicesToAddress,
)
from xknxeditor.download.rf_commissioning import wait_for_rf_programming_mode

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from xknx import XKNX

_XKNX = cast("XKNX", object())
_SERIAL = bytes.fromhex("00FA12345678")
_ADDRESS = IndividualAddress("1.1.5")


def _raising(error: Exception) -> Callable[..., Awaitable[Any]]:
    async def procedure(*_args: object, **_options: object) -> None:
        raise error

    return procedure


async def _assign(serial: bytes | None) -> object:
    return await commissioning.program_individual_address(
        _XKNX, _ADDRESS, serial_number=serial, serial_number_known=True
    )


async def _unload(serial: bytes | None) -> object:
    guard = unload.ProgrammingModeGuard(_ADDRESS, None)
    return await unload.write_unloaded_address(
        _XKNX, _ADDRESS, serial, current=_ADDRESS, guard=guard
    )


@pytest.mark.parametrize("write", [_assign, _unload])
async def test_the_errors_of_xknx(
    monkeypatch: pytest.MonkeyPatch, write: Callable[[bytes | None], Awaitable[object]]
) -> None:
    monkeypatch.setattr(unload, "_ADDRESS_WRITE_DELAY_S", 0)

    def fail(error: Exception) -> None:
        for module in commissioning, unload:
            for name in "read", "serial_number_write":
                monkeypatch.setattr(
                    module, f"nm_individual_address_{name}", _raising(error)
                )

    fail(ManagementConnectionError("More than one"))
    with pytest.raises(SeveralDevicesToAddress, match="More than one"):
        await write(None)
    fail(ManagementConnectionError("No reply"))
    with pytest.raises(AddressNotTaken, match="No reply") as raised:
        await write(_SERIAL)
    assert raised.value.serial_number == _SERIAL
    assert raised.value.address == _ADDRESS
    # An error of the connection itself is another one.
    fail(ManagementConnectionTimeout("no response"))
    for serial in None, _SERIAL:
        with pytest.raises(ManagementConnectionTimeout):
            await write(serial)


async def test_how_many_devices_are_in_programming_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xknxeditor.download import rf_commissioning

    found: list[IndividualAddress] = []

    async def read(*_args: object, **_options: object) -> list[IndividualAddress]:
        return found

    monkeypatch.setattr(commissioning, "nm_individual_address_read", read)
    monkeypatch.setattr(rf_commissioning, "rf_devices_in_programming_mode", read)
    waits = commissioning.wait_for_programming_mode, wait_for_rf_programming_mode
    for wait in waits:
        with pytest.raises(NoDeviceInProgrammingMode):
            await wait(_XKNX, None)
    found += [_ADDRESS, IndividualAddress("1.1.6")]
    for wait in waits:
        with pytest.raises(SeveralDevicesInProgrammingMode):
            await wait(_XKNX, None)
