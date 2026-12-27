"""A device that may have taken a new Tool Key without its answer arriving stays reachable, whatever
the project does with that key meanwhile. With a real project, the real queue and connection, and a
simulated device behind the interface."""

from __future__ import annotations

import asyncio
import base64
import sqlite3
from collections.abc import Callable
from contextlib import closing
from enum import StrEnum
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from xknx import XKNX
from xknx.management import management
from xknx.telegram import IndividualAddress

from packages.download.tests.wire_audit_support import capture_master
from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.plugins.base import Logger, PluginAPI
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.tests.secured_device import SecuredDevice
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.app.plugins.project.service_mixins.security import FACTORY_RESET
from xknxeditor.app.runtime.wiring import use_project_lookups
from xknxeditor.download import management_transport, secure_session
from xknxeditor.download.scope import DownloadScope
from xknxeditor.proj.core.fdsk import Fdsk

_FDSK = Fdsk(bytes.fromhex("00FA12345678"), bytes(range(16)))
_OTHER_SERIAL = bytes.fromhex("00FA87654321")


class _House:
    """A project with a device that has KNX Data Secure, on the bus in factory state."""

    def __init__(self, tmp_path: Path) -> None:
        self.catalog, self.project, _ = _project_with_device(tmp_path)
        self.path = tmp_path / "p.xknx"
        self.password = "test"
        self.project.set_project_password(self.password)
        self.project.add_device_certificate(_FDSK.label)
        self.project.set_device_commissioning(
            self.device.node_id, serial_number=serial_to_project(_FDSK.serial_number)
        )
        self.xknx = XKNX()
        self.xknx.current_address = IndividualAddress("1.1.250")
        self.bus = SecuredDevice(self.xknx, self.device.individual_address, _FDSK.key)
        self.log = LogService()
        self.connection = ConnectionService()
        self.connection.set_logger(Logger(self.log, "connection"))
        self.connection.set_connection(self.xknx, asyncio.get_running_loop())
        self.connection.master = SimpleNamespace(raw=capture_master())  # type: ignore[assignment]
        use_project_lookups(self.connection, self.project)
        self.operations = OperationsService(
            PluginAPI(1, self.project, self.catalog, self.connection, self.log)
        )

    @property
    def device(self) -> Any:
        (device,) = self.project.devices
        return device

    def secure(self, activated: bool) -> None:
        self.project.set_secure_commissioning(self.device, activated)

    def reopen(self) -> None:
        self.project.open(self.path, self.password)

    def stored(self) -> str:
        """The security data of the device, as the project file has it."""
        with closing(sqlite3.connect(self.path)) as db:
            (row,) = db.execute("SELECT extra_subtrees FROM devices").fetchall()
        return str(row[0])

    async def load(self) -> QueueItem:
        item = self.operations.enqueue_program(
            self.device.node_id, DownloadScope.FULL, origin="MCP"
        )
        assert item is not None and item.ended is not None
        await asyncio.wrap_future(item.ended)
        return item

    async def loaded(self) -> None:
        item = await self.load()
        assert item.state is OperationState.FINISHED, item.message


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(management, "MANAGEMENT_ACK_TIMEOUT", 0.05)
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 0.05)
    # Else each request waits for 50 ms after the one before.
    monkeypatch.setattr(management.Management.connect, "__defaults__", (0,))
    monkeypatch.setattr(management_transport, "_RECONNECT_DELAY", 0.0)
    monkeypatch.setattr(management_transport, "_RESTARTED_AT", {})
    monkeypatch.setattr(secure_session, "_SYNC_INTERVAL", 0.0)
    monkeypatch.setattr(secure_session, "_SYNC_RETRY_DELAY", 0.0)


@pytest.fixture
async def house(tmp_path: Path):
    result = _House(tmp_path)
    yield result
    result.project.close()


class _Loss(StrEnum):
    # The device takes the key, its answer is lost.
    ANSWER = "answer lost"
    # The device takes the key, then the connection is gone.
    CONNECTION = "connection lost"
    # Canceled once the device has taken the key, waiting for its answer.
    CANCELED = "canceled"
    # The project closes while the device takes the key: how the download ends is not recorded.
    CLOSED = "project closed"
    # The project closes before the download has done anything. It goes on, and succeeds.
    CLOSED_EARLY = "project closed early"
    # The key does not reach the device, which says nothing.
    NOT_TAKEN = "not taken"


async def _lose(house: _House, loss: _Loss) -> None:
    """Load the device, which leaves open whether it has the project's Tool Key."""
    bus = house.bus

    def on_tool_key() -> bool:
        if loss is _Loss.CONNECTION:
            bus.present = False
        if loss is _Loss.CANCELED:
            current = house.operations.program_queue.current
            assert current is not None
            house.operations.cancel(current)
        if loss is _Loss.CLOSED:
            house.project.close()
        return loss is _Loss.CLOSED_EARLY

    bus.frames.clear()
    before, bus.on_tool_key = bus.tool_key, on_tool_key
    bus.takes_tool_key = loss is not _Loss.NOT_TAKEN
    loading = asyncio.ensure_future(house.load())
    if loss is _Loss.CLOSED_EARLY:
        await asyncio.sleep(0)
        assert house.operations.program_queue.current is not None and not bus.frames
        house.project.close()
    item = await loading
    assert item.state is not OperationState.FINISHED
    assert (bus.tool_key == before) == (loss is _Loss.NOT_TAKEN)
    bus.on_tool_key, bus.present, bus.takes_tool_key = lambda: True, True, True
    if loss in (_Loss.CLOSED, _Loss.CLOSED_EARLY):
        house.reopen()


async def _rekeyed(house: _House, loss: _Loss) -> None:
    """The device was loaded with a first Tool Key, and may or may not have taken a second."""
    house.secure(True)
    await house.loaded()
    house.secure(False)
    house.secure(True)
    await _lose(house, loss)


def _on(house: _House) -> None:
    house.secure(True)


def _nothing(house: _House) -> None:
    pass


def _restored(house: _House) -> None:
    """Undone and restored."""
    while house.project.undo():
        pass
    while house.project.redo():
        pass


def _reopened(house: _House) -> None:
    house.project.close()
    house.reopen()


def _another_password(house: _House) -> None:
    house.password = "another"
    house.project.set_project_password(house.password)
    _reopened(house)


def _another_device_and_back(house: _House) -> None:
    """Another device takes its place in the project, and it comes back."""
    for serial in (_OTHER_SERIAL, _FDSK.serial_number):
        house.project.set_device_commissioning(
            house.device.node_id, serial_number=serial_to_project(serial)
        )


@pytest.mark.parametrize("loss", _Loss)
@pytest.mark.parametrize("first", [False, True], ids=["second key", "first key"])
async def test_security_switched_off_and_on_again_after_a_lost_answer(
    house: _House, loss: _Loss, first: bool
) -> None:
    if first:
        house.secure(True)
        await _lose(house, loss)
    else:
        await _rekeyed(house, loss)
    house.secure(False)
    await house.loaded()
    assert not house.bus.security_mode
    house.secure(True)
    await house.loaded()
    assert house.bus.security_mode
    # The project knows the key the device has: it is reached with that one at once.
    house.bus.unanswered = 0
    await house.loaded()
    assert house.bus.unanswered == 0


@pytest.mark.parametrize("loss", [_Loss.ANSWER, _Loss.NOT_TAKEN])
@pytest.mark.parametrize(
    "meanwhile",
    [
        _nothing,
        _restored,
        _reopened,
        _another_password,
        _another_device_and_back,
    ],
)
async def test_the_device_is_reached_with_a_third_key_in_the_project(
    house: _House, loss: _Loss, meanwhile: Callable[[_House], None]
) -> None:
    await _rekeyed(house, loss)
    house.secure(False)
    house.secure(True)
    meanwhile(house)
    await house.loaded()


@pytest.mark.parametrize("loss", _Loss)
async def test_undoing_the_new_key_does_not_lose_it(house: _House, loss: _Loss) -> None:
    await _rekeyed(house, loss)
    # The new key, and that the one before was removed.
    assert house.project.undo() and house.project.undo()
    await house.loaded()


@pytest.mark.parametrize("ends_connection", [True, False])
async def test_every_key_that_got_lost_is_kept(
    house: _House, ends_connection: bool
) -> None:
    """Whether or not the device ends the connection after each wrong key."""
    house.bus.ends_connection = ends_connection
    await _rekeyed(house, _Loss.ANSWER)
    second = house.bus.tool_key
    for _ in range(2):
        house.secure(False)
        house.secure(True)
        await _lose(house, _Loss.NOT_TAKEN)
    assert house.bus.tool_key == second
    house.secure(False)
    await house.loaded()


@pytest.mark.parametrize("loss", [_Loss.ANSWER, _Loss.NOT_TAKEN])
async def test_a_restart_and_a_read_try_the_keys_too(
    house: _House, loss: _Loss
) -> None:
    await _rekeyed(house, loss)
    house.secure(False)
    restarts = house.bus.restarts
    restart = house.connection.restart_device(house.device)
    assert restart is not None
    await asyncio.wrap_future(restart)
    await asyncio.sleep(0.01)
    assert house.bus.restarts == restarts + 1
    read = house.connection.device_info(
        house.device, group_communication=False, resolve_application=lambda _: None
    )
    assert read is not None
    info = await asyncio.wrap_future(read)
    assert info.mask_version is not None


async def test_the_other_device_does_not_get_the_keys(house: _House) -> None:
    await _rekeyed(house, _Loss.ANSWER)
    house.secure(False)
    house.project.set_device_commissioning(
        house.device.node_id, serial_number=serial_to_project(_OTHER_SERIAL)
    )
    assert house.connection.security_for(house.device) is None


async def test_a_confirmed_factory_reset_ends_it(house: _House) -> None:
    await _rekeyed(house, _Loss.ANSWER)
    house.secure(False)
    assert house.connection.security_for(house.device) is not None
    house.project.record_master_reset(house.device, FACTORY_RESET, confirmed=False)
    assert house.connection.security_for(house.device) is not None
    house.project.record_master_reset(house.device, FACTORY_RESET)
    assert house.connection.security_for(house.device) is None
    assert "enc1:" not in house.stored()


async def test_no_key_is_shown(house: _House, capfd: Any) -> None:
    keys = [_FDSK.key]
    house.secure(True)
    await house.loaded()
    for _ in range(2):
        house.secure(False)
        house.secure(True)
        await _lose(house, _Loss.ANSWER)
        keys.append(house.bus.tool_key or b"")
    house.secure(False)
    await house.loaded()
    out = capfd.readouterr()
    shown = [
        out.out,
        out.err,
        *(repr(entry) for entry in house.log._records),
        repr(house.project.history()),
        *(repr(item) for item in house.operations.program_queue.history),
    ]
    with closing(sqlite3.connect(house.path)) as db:
        shown.append("\n".join(db.iterdump()))
    for key in keys:
        for text in (repr(key), key.hex(), base64.b64encode(key).decode()):
            for place in shown:
                assert text not in place and text.upper() not in place
