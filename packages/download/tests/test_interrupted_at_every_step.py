"""A download disturbed at each of its steps. It never reports success for a device that differs,
says when the device may be partially loaded, and a full download afterwards restores the device.
A secure one tells which Tool Key the device can hold, so it is still reached with another key in
the project."""

from __future__ import annotations

import asyncio
import contextlib
import functools
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionError
from xknx.telegram import IndividualAddress

from packages.download.tests.interrupted_at_every_step_support import (
    _FDSK,
    _Device,
    _Disturbance,
    _Disturbed,
    _download,
    _SecureDevice,
)
from packages.download.tests.interrupted_at_every_step_support import (
    _connect as _connect,
)
from xknxeditor.download.data_secure import DeviceSecurity, SecureProgrammingError
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import DownloadError, PartialDownloadError
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod import MasterData, load
from xknxeditor.prod.application import parse_application_xml

from .parameters_download_tables_support import _XML as _BCU2_XML
from .parameters_download_tables_support import _image as _bcu2_image
from .wire_audit_support import WIRE, capture_application, capture_master

_ADDRESS = "1.1.5"
_FIRST_KEY = bytes(range(16))
_SECOND_KEY = bytes(range(16, 32))

# Read once for all tests: they only read them.
_application = functools.cache(capture_application)
_master = functools.cache(capture_master)


# What the System B device goes through.
_LOST_OR_CANCELED = [d for d in _Disturbance if d is not _Disturbance.REFUSED]


async def _run(device: _Device, scope: DownloadScope, **options: Any) -> DownloadResult:
    app, image = _application()
    task = asyncio.create_task(
        _download.download(
            cast(XKNX, device),
            _ADDRESS,
            app,
            image=image,
            master=cast(MasterData, SimpleNamespace(raw=_master())),
            scope=scope,
            **{"max_apdu_length": 15, "expected_descriptor": 0x07B0, **options},
        )
    )
    device.cancel = task.cancel
    try:
        return await task
    except Exception as error:
        error.add_note(f"disturbed at telegram {device.count}: {device.disturbed}")
        raise


@pytest.mark.parametrize("disturbance", _LOST_OR_CANCELED)
@pytest.mark.parametrize("scope", [DownloadScope.FULL, DownloadScope.PARAMETERS])
async def test_a_disturbed_download_is_told_and_can_be_repeated(
    scope: DownloadScope, disturbance: _Disturbance
) -> None:
    undisturbed, full = _Device(), _Device()
    before = undisturbed.state()
    await _run(undisturbed, scope)
    await _run(full, DownloadScope.FULL)
    # Else a write that gets lost would not show.
    assert undisturbed.state() != before
    for row in WIRE.values():
        data = bytes.fromhex(row["data"])
        assert [full.memory[row["base"] + n] for n in range(len(data))] == list(data)
    wrong: list[str] = []
    for step in range(1, undisturbed.count + 1):
        device = _Device(step, disturbance)
        said = ""
        try:
            await _run(device, scope)
        except PartialDownloadError:
            pass
        except (ManagementConnectionError, asyncio.CancelledError):
            if device.state() != before:
                said = "did not say that it had begun to write"
        else:
            if device.state() != undisturbed.state():
                said = "reported success for another content"
        if said:
            wrong.append(f"step {step} ({device.disturbed}): {said}")
        device.recover()
        await _run(device, DownloadScope.FULL)
        if device.state() != full.state():
            wrong.append(f"step {step} ({device.disturbed}): not restored afterwards")
    assert wrong == []


class _Bcu2Device(_Disturbed):
    """It holds the product's parameters and group addresses, except for one parameter."""

    ADDRESS_TABLE_LENGTH = 0x0116
    PARAMETER = 0x0168

    def __init__(
        self, step: int | None = None, disturbance: _Disturbance | None = None
    ) -> None:
        super().__init__(descriptor=0x0020)
        self.load_states[3] = LoadState.LOADED
        self.properties[3, 13] = bytes.fromhex("00FA200010")
        self.memory.update(dict.fromkeys(range(0x00C8, 0x0500), 0))
        # The device's address and two group addresses.
        for offset, octet in enumerate(bytes.fromhex("03110508010802")):
            self.memory[self.ADDRESS_TABLE_LENGTH + offset] = octet
        self.disturb(step, disturbance)


_PRODUCT = (
    Path(__file__).parents[2]
    / "prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)


@pytest.mark.parametrize(
    "disturbance", [_Disturbance.ANSWER_LOST, _Disturbance.TELEGRAM_LOST]
)
async def test_a_repeated_parameter_download_keeps_the_group_addresses(
    disturbance: _Disturbance,
) -> None:
    """The procedure of the mask sets the length of the address table to 1 while it loads: the
    repetition after a lost answer must not take that for the length to write back."""
    master = load(_PRODUCT).master
    xml = _BCU2_XML.replace("ProductProcedure", "DefaultProcedure")
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    image = _bcu2_image(app)

    async def run(device: _Bcu2Device) -> DownloadResult:
        return await _download.download(
            cast(XKNX, device),
            _ADDRESS,
            app,
            image=image,
            master=master,
            scope=DownloadScope.PARAMETERS,
            max_apdu_length=15,
        )

    undisturbed = _Bcu2Device()
    await run(undisturbed)
    assert undisturbed.memory[undisturbed.PARAMETER] == 42
    assert undisturbed.memory[undisturbed.ADDRESS_TABLE_LENGTH] == 3
    repeated = 0
    wrong: list[str] = []
    for step in range(1, undisturbed.count + 1):
        device = _Bcu2Device(step, disturbance)
        try:
            await run(device)
        except (PartialDownloadError, ManagementConnectionError):
            continue
        repeated += device.count > undisturbed.count
        if device.memory != undisturbed.memory:
            length = device.memory[device.ADDRESS_TABLE_LENGTH]
            wrong.append(f"step {step} ({device.disturbed}): length {length}")
    assert repeated > 1
    assert wrong == []


async def _secure(
    device: _Device, tool_key: bytes, held: bytes | None
) -> DownloadResult:
    """Download as the editor does: with the key the project noted for the device, else its FDSK,
    then the other keys it knows."""
    keys = [key for key in (tool_key, _FDSK, held) if key is not None]
    security = DeviceSecurity(IndividualAddress(_ADDRESS), held or _FDSK, keys)
    return await _run(
        device,
        DownloadScope.FULL,
        security=security,
        tool_key=tool_key,
        max_apdu_length=50,
        expected_descriptor=None,
    )


@pytest.mark.parametrize("disturbance", _LOST_OR_CANCELED)
async def test_a_device_is_reached_after_a_disturbed_secure_commissioning(
    disturbance: _Disturbance,
) -> None:
    undisturbed = _SecureDevice()
    result = await _secure(undisturbed, _FIRST_KEY, None)
    assert result.tool_key_loaded
    assert undisturbed.key == result.answered_key == _FIRST_KEY
    # The result may be logged.
    assert repr(_FIRST_KEY) not in repr(result)
    locked_out: list[str] = []
    for step in range(1, undisturbed.count + 1):
        device = _SecureDevice(step, disturbance)
        # The project notes the key as the device's when the device can hold it.
        try:
            noted = (await _secure(device, _FIRST_KEY, None)).tool_key_loaded
        except PartialDownloadError as error:
            noted = error.tool_key_sent
        except (ManagementConnectionError, asyncio.CancelledError):
            noted = False
        device.recover()
        # Secure commissioning switched off and on again gives the project another Tool Key.
        try:
            await _secure(device, _SECOND_KEY, _FIRST_KEY if noted else None)
        except SecureProgrammingError:
            locked_out.append(f"step {step} ({device.disturbed})")
        else:
            assert device.key == _SECOND_KEY, f"step {step} ({device.disturbed})"
    assert locked_out == []


async def _plain(
    device: _Device, held: bytes, factory_key: bytes | None
) -> DownloadResult:
    """Switch the device to plain communication, as the editor does once its secure commissioning
    is deactivated."""
    keys = [factory_key] if factory_key is not None else []
    return await _run(
        device,
        DownloadScope.FULL,
        security=DeviceSecurity(IndividualAddress(_ADDRESS), held, keys),
        disable_security=True,
        factory_key=factory_key,
        max_apdu_length=50,
        expected_descriptor=None,
    )


def _held(device: _SecureDevice) -> _SecureDevice:
    device.key = _FIRST_KEY
    return device


async def test_a_device_without_a_certificate_keeps_its_tool_key() -> None:
    device = _held(_SecureDevice())
    result = await _plain(device, _FIRST_KEY, None)
    assert not result.factory_key_restored
    assert device.key == result.answered_key == _FIRST_KEY


async def test_only_a_device_switched_to_plain_gets_its_factory_key() -> None:
    with pytest.raises(DownloadError, match="FDSK"):
        await _run(_Device(), DownloadScope.FULL, factory_key=_FDSK)


@pytest.mark.parametrize("disturbance", _LOST_OR_CANCELED)
@pytest.mark.parametrize("secure_again", [False, True])
async def test_a_device_is_reached_after_switching_to_plain_was_disturbed(
    disturbance: _Disturbance, secure_again: bool
) -> None:
    undisturbed = _held(_SecureDevice())
    result = await _plain(undisturbed, _FIRST_KEY, _FDSK)
    assert result.factory_key_restored
    assert undisturbed.key == _FDSK
    assert repr(_FDSK) not in repr(result)
    wrong: list[str] = []
    for step in range(1, undisturbed.count + 1):
        device = _held(_SecureDevice(step, disturbance))
        restored = False
        with contextlib.suppress(
            PartialDownloadError, ManagementConnectionError, asyncio.CancelledError
        ):
            restored = (await _plain(device, _FIRST_KEY, _FDSK)).factory_key_restored
        if restored and device.key != _FDSK:
            wrong.append(f"step {step} ({device.disturbed}): said it has its FDSK")
        device.recover()
        # The project gives up the Tool Key only when the device is known to have its FDSK.
        held = None if restored else _FIRST_KEY
        try:
            if secure_again:
                await _secure(device, _SECOND_KEY, held)
            elif held is not None:
                await _plain(device, held, _FDSK)
        except SecureProgrammingError:
            wrong.append(f"step {step} ({device.disturbed}): locked out")
        else:
            assert device.key == (_SECOND_KEY if secure_again else _FDSK)
    assert wrong == []
