"""A download writes nothing into a device of another type (mask version) than its application's."""

from __future__ import annotations

import contextlib
import importlib
from collections.abc import AsyncIterator
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionTimeout
from xknx.telegram.address import IndividualAddress
from xknx.telegram.apci import (
    DeviceDescriptorRead,
    DeviceDescriptorResponse,
)

import xknxeditor.download.commissioning as commissioning
from packages.download.tests.device_mask_support import _writes
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.errors import ManagementAckTimeout
from xknxeditor.download.mask_check import (
    COMPATIBLE_MASKS,
    DeviceMaskCheck,
    IncompatibleMaskVersion,
)
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod import Application, MasterData, load

from .conftest import FakeDevice
from .wire_audit_support import CaptureDevice, capture_application, capture_master

dl = importlib.import_module("xknxeditor.download.download")


async def _download(
    monkeypatch: pytest.MonkeyPatch,
    device: CaptureDevice,
    scope: DownloadScope = DownloadScope.FULL,
    **options: Any,
) -> None:
    app, image = capture_application()

    async def open_() -> CaptureDevice:
        return device

    async def close() -> None:
        return None

    monkeypatch.setattr(
        dl, "_connection_manager", lambda *_: SimpleNamespace(open=open_, close=close)
    )
    await dl.download(
        cast(XKNX, object()),
        "1.1.5",
        app,
        image=image,
        master=cast(MasterData, SimpleNamespace(raw=capture_master())),
        scope=scope,
        commission=True,
        max_apdu_length=15,
        **options,
    )


@pytest.mark.parametrize(
    "scope",
    [
        DownloadScope.FULL,
        DownloadScope.APPLICATION,
        DownloadScope.UNLOAD,
        DownloadScope.UNLOAD_ALL,
    ],
)
async def test_nothing_is_written_to_a_device_of_another_type(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    device = CaptureDevice()
    device.descriptor = 0x0701
    with pytest.raises(IncompatibleMaskVersion) as error:
        await _download(monkeypatch, device, scope)
    assert (error.value.found, error.value.expected) == ("MV-0701", "MV-07B0")
    assert _writes(device) == []


def _descriptor_reads(device: CaptureDevice) -> int:
    return sum(isinstance(p, DeviceDescriptorRead) for p in device.sent)


@pytest.mark.usefixtures("no_programming_mode")
@pytest.mark.parametrize("scope", [DownloadScope.FULL, DownloadScope.APPLICATION])
async def test_the_right_device_is_asked_for_its_mask_once(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    device = CaptureDevice()
    await _download(monkeypatch, device, scope)
    assert _writes(device)
    assert _descriptor_reads(device) == 1


@pytest.mark.usefixtures("no_programming_mode")
async def test_a_device_that_does_not_tell_its_mask_is_downloaded_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Silent(CaptureDevice):
        async def request(self, payload: Any, expected: Any) -> Any:
            if isinstance(payload, DeviceDescriptorRead):
                self.sent.append(payload)
                raise ManagementConnectionTimeout("no response")
            return await super().request(payload, expected)

    silent = Silent()
    await _download(monkeypatch, silent, DownloadScope.APPLICATION)
    assert _writes(silent)
    assert _descriptor_reads(silent) == 1

    # A device that only takes secured management answers no mask in the clear.
    class Locked(CaptureDevice):
        async def request(self, payload: Any, expected: Any) -> Any:
            telegram = await super().request(payload, expected)
            if isinstance(payload, DeviceDescriptorRead):
                telegram.payload = DeviceDescriptorResponse(descriptor=0, value=0xFFFF)
            return telegram

    locked = Locked()
    await _download(monkeypatch, locked)
    assert _writes(locked)


async def test_a_device_that_is_not_there_fails_as_any_first_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Absent(CaptureDevice):
        async def request(self, payload: Any, expected: Any) -> Any:
            raise ManagementAckTimeout("no ACK received")

    with pytest.raises(ManagementAckTimeout):
        await _download(monkeypatch, Absent(), DownloadScope.APPLICATION)


# The rule


def _application(mask: str, linkable: bool = False) -> Application:
    return cast(
        Application,
        SimpleNamespace(program=SimpleNamespace(mask_version=mask, linkable=linkable)),
    )


_PRODUCT = (
    Path(__file__).parents[2]
    / "prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)


@pytest.fixture(name="master", scope="module")
def _master() -> MasterData:
    master = load(_PRODUCT).master
    assert master is not None
    return master


def test_every_mask_of_the_master_data_takes_its_own_and_its_compatible_applications(
    master: MasterData,
) -> None:
    assert master.raw is not None and master.raw.mask_versions is not None
    masks = master.raw.mask_versions.mask_version
    assert len(masks) > 30
    for mask in masks:
        accepted = (mask.id, *master.compatible_masks(mask.id))
        for expected in accepted:
            # Also without master data, or with one that lists no compatible masks.
            for known in (master, None):
                check = DeviceMaskCheck(_application(expected), known)
                assert check.fits(mask.mask_version), (mask.id, expected)
        assert COMPATIBLE_MASKS.get(mask.id, ()) == accepted[1:]
        others = {m.id for m in masks} - set(accepted) - {"MV-0001"}
        for expected in others:
            fits = DeviceMaskCheck(_application(expected), master).fits(
                mask.mask_version
            )
            # A System 300 device tells its configuration in a property, not in the mask.
            assert fits == (expected[:7] == mask.id[:7]), (mask.id, expected)


def test_a_mask_compatible_in_newer_master_data_only(master: MasterData) -> None:
    newer = deepcopy(master)
    assert newer.raw is not None and newer.raw.mask_versions is not None
    masks = {m.id: m for m in newer.raw.mask_versions.mask_version}
    masks["MV-07B0"].downward_compatible_masks = deepcopy(
        masks["MV-0701"].downward_compatible_masks
    )
    application = _application("MV-0700")
    assert DeviceMaskCheck(application, newer).fits(0x07B0)
    assert not DeviceMaskCheck(application, master).fits(0x07B0)


def test_applications_for_any_device() -> None:
    assert DeviceMaskCheck(_application("MV-0705", linkable=True)).fits(0x0012)
    assert DeviceMaskCheck(_application("MV-0001")).fits(0x07B0)


# A new device, which gets its address first

_NEW = "15.15.255"


class _Bus:
    """The management of xknx for the devices in programming mode or found by serial number:
    ``devices`` are the descriptors at an address, by whether they answer connectionless."""

    def __init__(self, devices: dict[str, list[tuple[int, bool]]]) -> None:
        self.devices = devices
        self.current_address = IndividualAddress("1.1.250")
        self.management = self
        self.broadcast = SimpleNamespace(send=self._broadcast)
        self.asked: list[str] = []
        self.written: list[object] = []

    async def _broadcast(self, payload: object) -> None:
        self.written.append(payload)

    @contextlib.asynccontextmanager
    async def connectionless(
        self, address: IndividualAddress, rate_limit: int
    ) -> AsyncIterator[Any]:
        self.asked.append(f"all {address}")

        async def send(payload: object) -> None:
            assert isinstance(payload, DeviceDescriptorRead)

        async def receive(expected: object, timeout: float) -> AsyncIterator[Any]:
            for value, connectionless in self.devices.get(str(address), []):
                if connectionless:
                    yield SimpleNamespace(
                        payload=DeviceDescriptorResponse(descriptor=0, value=value)
                    )

        yield SimpleNamespace(send=send, receive=receive)

    def session(self, _xknx: object, address: IndividualAddress, _s: object) -> Any:
        self.asked.append(str(address))
        found = self.devices.get(str(address))

        async def open_() -> FakeDevice:
            if not found:
                raise ManagementConnectionTimeout("no ACK received")
            return FakeDevice(descriptor=found[0][0])

        async def close() -> None:
            return None

        return SimpleNamespace(open=open_, close=close)


async def _refuse(
    monkeypatch: pytest.MonkeyPatch,
    bus: _Bus,
    current: str,
    mask: str = "MV-07B0",
    address: str = "1.1.5",
) -> str | None:
    """The mask the device at ``current`` is refused for, None when it gets the address."""
    monkeypatch.setattr("xknxeditor.download.session.management_session", bus.session)
    try:
        await commissioning._refuse_other_type(  # pyright: ignore[reportPrivateUsage]
            cast(XKNX, bus),
            IndividualAddress(address),
            IndividualAddress(current),
            DeviceMaskCheck(_application(mask)),
        )
    except IncompatibleMaskVersion as error:
        return error.found
    return None


async def test_a_used_device_of_another_type_gets_no_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bus = _Bus({"1.1.9": [(0x0012, False)]})
    assert await _refuse(monkeypatch, bus, "1.1.9") == "MV-0012"
    assert await _refuse(monkeypatch, bus, "1.1.9", "MV-0011") is None
    assert bus.asked == ["1.1.9", "1.1.9"]
    # One that does not answer gets the address, its mask is read afterwards.
    assert await _refuse(monkeypatch, bus, "1.1.10") is None
    # So does one that only answers secured.
    bus.devices["1.1.10"] = [(0xFFFF, False)]
    assert await _refuse(monkeypatch, bus, "1.1.10") is None


async def test_a_device_behind_a_coupler_is_only_asked_where_it_is_reached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bus = _Bus({"1.2.9": [(0x0012, True)], _NEW: [(0x0012, True)]})
    assert await _refuse(monkeypatch, bus, "1.2.9", address="1.2.5") == "MV-0012"
    bus.asked.clear()
    # Its frames go to line 1.2 or 15.15, it is on line 1.3.
    assert await _refuse(monkeypatch, bus, "1.2.9", address="1.3.5") is None
    assert await _refuse(monkeypatch, bus, _NEW, address="1.3.5") is None
    assert bus.asked == []


async def test_a_new_device_of_another_type_gets_no_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bus = _Bus({_NEW: [(0x0705, True)]})
    assert await _refuse(monkeypatch, bus, _NEW) == "MV-0705"
    # Another new device of the right type may be the one in programming mode.
    bus.devices[_NEW].append((0x07B0, True))
    assert await _refuse(monkeypatch, bus, _NEW) is None
    # One of a type that may not answer connectionless is not asked for among them.
    bus.devices[_NEW] = [(0x07B0, True), (0x0012, False)]
    bus.asked.clear()
    assert await _refuse(monkeypatch, bus, _NEW, "MV-0012") is None
    assert bus.asked == []
    bus.devices[_NEW] = [(0x0012, False)]
    assert await _refuse(monkeypatch, bus, _NEW) is None


@pytest.mark.parametrize("by_serial", [False, True])
async def test_the_address_is_not_written_to_a_device_of_another_type(
    monkeypatch: pytest.MonkeyPatch, by_serial: bool
) -> None:
    bus = _Bus({"1.1.9": [(0x0012, False)]})
    monkeypatch.setattr("xknxeditor.download.session.management_session", bus.session)

    async def read(*_: Any, **__: Any) -> list[IndividualAddress]:
        return [IndividualAddress("1.1.9")]

    async def by_number(*_: Any) -> IndividualAddress:
        return IndividualAddress("1.1.9")

    @contextlib.asynccontextmanager
    async def path(*_: Any, **__: Any) -> AsyncIterator[Any]:
        yield SimpleNamespace(system_broadcast=False)

    async def write(*_: Any) -> None:
        bus.written.append("by serial number")

    monkeypatch.setattr(commissioning, "nm_individual_address_read", read)
    monkeypatch.setattr(
        commissioning, "nm_individual_address_serial_number_read", by_number
    )
    monkeypatch.setattr(
        commissioning, "nm_individual_address_serial_number_write", write
    )
    monkeypatch.setattr(commissioning, "broadcast_path", path)
    with pytest.raises(IncompatibleMaskVersion):
        await commissioning.program_individual_address(
            cast(XKNX, bus),
            "1.1.5",
            serial_number=bytes.fromhex("00FA12345678") if by_serial else None,
            serial_number_known=by_serial,
            mask_check=DeviceMaskCheck(_application("MV-07B0")),
        )
    assert bus.written == []


async def test_a_device_that_got_its_address_is_checked_before_it_is_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new device that could not be asked before: nothing answers at the address at first."""
    device = CaptureDevice()
    device.descriptor = 0x0701
    addressed: list[object] = []

    async def absent(*_: Any) -> None:
        return None

    async def program(_xknx: object, address: object, **_: Any) -> None:
        addressed.append(address)

    monkeypatch.setattr(dl, "_device_descriptor", absent)
    monkeypatch.setattr(commissioning, "program_individual_address", program)
    with pytest.raises(IncompatibleMaskVersion):
        await _download(monkeypatch, device)
    assert addressed == [IndividualAddress("1.1.5")]
    assert _writes(device) == []


async def test_a_secured_device_of_another_type_gets_no_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = CaptureDevice()
    device.descriptor = 0x0701
    for scope in (DownloadScope.FULL, DownloadScope.APPLICATION):
        with pytest.raises(IncompatibleMaskVersion):
            await _download(
                monkeypatch,
                device,
                scope,
                security=DeviceSecurity(IndividualAddress("1.1.5"), bytes(range(16))),
                tool_key=bytes(range(16)),
            )
    assert _writes(device) == []


@pytest.mark.parametrize("hops", [5, 6])
async def test_descriptor_from_another_line_at_the_old_address(
    monkeypatch: pytest.MonkeyPatch, hops: int
) -> None:
    from xknx.cemi.cemi_frame import CEMILData

    from .address_bus import AddressBus, Device, jump_to_the_next_timer

    jump_to_the_next_timer(monkeypatch)
    old = IndividualAddress("1.1.9")
    new = IndividualAddress("1.1.5")
    other = Device(old, bytes.fromhex("00FA00000001"), mask=0x0012)
    pressed = Device(old, bytes.fromhex("00FA00000002"), programming_mode=True)

    class RoutedBus(AddressBus):
        def _receive(self, data: CEMILData, delay: float = 0.0) -> None:
            if data.src_addr == old and isinstance(
                data.payload, DeviceDescriptorResponse
            ):
                data.flags.hop_count = hops
            super()._receive(data, delay)

        def _to_one_address(self, data: CEMILData) -> None:
            # At the old address only the device on its original line is routed to.
            pressed.answers = data.dst_addr != old
            pressed.acknowledges = pressed.answers
            super()._to_one_address(data)

    bus = RoutedBus(other, pressed)
    assign = commissioning.program_individual_address(
        bus.xknx, new, mask_check=DeviceMaskCheck(_application("MV-07B0"))
    )
    if hops == 6:
        with pytest.raises(IncompatibleMaskVersion):
            await assign
        assert pressed.address == old
    else:
        await assign
        assert pressed.address == new
    assert other.address == old
    await bus.assert_closed()
