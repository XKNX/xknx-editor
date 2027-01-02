"""A connection service with a loop of its own, and a Gira DALI gateway that keeps its lock."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from xknx import XKNX

from xknxeditor.app import programming_dali
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import ProgramQueue
from xknxeditor.dali import gira_commissioning
from xknxeditor.dali.gira_model import PID_COMMISSIONING, GiraCommissioningCommand

UNLOCK = bytes([6, 0, 0, 0])
APPLICATION = bytes.fromhex("0008C03022")  # what the gateway runs
RELEASE_ERROR = "The release was not answered"
FIRST_ERROR = "The command was not answered"


class LockProgrammer:
    """Stands in for the programmer of ``gateway``, a simulated one. ``command`` is what happens
    to the commands after the lock: "ends", "fails", "hangs" or "idle" (the register shows
    nothing of them); ``releases`` whether the lock can be released."""

    max_apdu_length = 55

    def __init__(self, gateway: Any, command: str, *, releases: bool) -> None:
        self.gateway = gateway
        self.command = command
        self.releases = releases
        self.application = APPLICATION
        # A command that hangs has reached the gateway.
        self.reached = threading.Event()

    async def read_max_apdu_length(self) -> int:
        return 55

    def property_chunk_size(self, element_size: int) -> int:
        return self.gateway.property_chunk_size(element_size)

    async def locate_object(self, object_type: int) -> int:
        assert object_type == 3  # the application program
        return 4

    async def read_property(
        self, object_index: int, property_id: int, **kwargs: Any
    ) -> bytes:
        if (object_index, property_id) == (4, 13):
            return self.application
        return await self.gateway.read_property(object_index, property_id, **kwargs)

    async def write_property(
        self, object_index: int, property_id: int, data: bytes, **kwargs: Any
    ) -> bytes:
        if property_id == PID_COMMISSIONING and data == UNLOCK and not self.releases:
            raise ConnectionError(RELEASE_ERROR)
        if property_id == PID_COMMISSIONING and data[0] != 6:
            if self.command == "fails":
                raise ConnectionError(FIRST_ERROR)
            if self.command == "hangs":
                self.reached.set()
                await asyncio.Event().wait()
            if self.command == "idle":
                await self.gateway.write_property(
                    object_index, property_id, bytes(4), **kwargs
                )
                return data
        return await self.gateway.write_property(
            object_index, property_id, data, **kwargs
        )

    async def function_property_raw(self, *args: Any, **kwargs: Any) -> bytes:
        return await self.gateway.function_property_raw(*args, **kwargs)


class _Manager:
    async def open(self) -> object:
        return object()

    async def close(self) -> None:
        pass


@contextmanager
def gira_bus(
    monkeypatch: pytest.MonkeyPatch,
    service: ConnectionService,
    programmer: LockProgrammer,
) -> Iterator[None]:
    """Let ``service`` run its operations on ``programmer``."""
    hidden: Any = service
    hidden._xknx = XKNX()
    monkeypatch.setattr(service, "_update_installation", lambda: None)
    monkeypatch.setattr(service, "_security_for", lambda device: None)
    monkeypatch.setattr(service, "can_reach_bus", lambda: True)
    monkeypatch.setattr(service, "local_device_refused", lambda *_: False)
    monkeypatch.setattr(programming_dali, "management_session", lambda *_: _Manager())
    monkeypatch.setattr(
        programming_dali, "DeviceProgrammer", lambda *_, **__: programmer
    )
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    hidden._loop = loop
    try:
        yield
    finally:
        hidden._loop = None
        hidden._xknx = None
        loop.call_soon_threadsafe(loop.stop)
        thread.join()
        loop.close()


def command_timeouts(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Gets how long each command may take, without locking the line."""
    timeouts: list[float] = []
    run = gira_commissioning._run_commissioning_command

    async def noting(*args: Any, **kwargs: Any) -> Any:
        if args[2][0] != GiraCommissioningCommand.LOCK:
            timeouts.append(kwargs["timeout"])
        return await run(*args, **kwargs)

    monkeypatch.setattr(gira_commissioning, "_run_commissioning_command", noting)
    return timeouts


def queued_operations(api: Any) -> OperationsService:
    """The operations of the editor with their real queue, for the services of ``api``."""
    operations: Any = OperationsService.__new__(OperationsService)
    operations._api = api
    operations.program_queue = ProgramQueue(
        is_busy=lambda: False,
        start=operations._start_program,
        cancel=api.connection.cancel_operation,
        describe_error=operations._describe_error,
        error_text=operations.program_error_text,
    )
    return operations
