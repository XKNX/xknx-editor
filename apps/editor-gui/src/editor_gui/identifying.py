"""What the editor started at a DALI gateway to find a device: a lamp that blinks, a sensor that
identifies itself. It is stopped before the project closes, as nobody else would stop it.

An operation that starts or stops something is an :class:`IdentifyingOperation`. The connection
service notes what such an operation started (:class:`Identifying`) and stops what is left when
the project closes or the editor ends."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable, Collection, Hashable, Mapping
from concurrent.futures import Future, wait
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from editor_gui.device import Device
    from editor_gui.plugins.connection.service import ConnectionService

# How long closing waits for the gateways altogether. A gateway that is there answers in well
# under a second, also with KNX Data Secure or behind couplers. One that is not would take four
# attempts of three seconds until it counts as unreachable, too long for closing a project.
STOP_TIMEOUT = 3.0
# How long an operation that was given up may take on top to end its connection to the device, so
# that nothing of it is sent once the project is closed.
_CANCEL_TIMEOUT = 0.5
_POLL = 0.01

# Sends the stop, on what the operation itself gets (a programmer or a commissioner).
Stop = Callable[[Any], Awaitable[object]]
RunnerKind = Literal["dali", "gira_dali", "siemens_dali"]


@dataclass(frozen=True)
class Identifies:
    """What an operation starts or stops, by names that are unique at its gateway."""

    # What goes on after the operation has ended, with how it is stopped.
    starts: Mapping[Hashable, Stop] = field(default_factory=dict[Hashable, Stop])
    stops: Collection[Hashable] = ()
    # The operation lasts as long as what it started, and stops that when it ends or is canceled.
    until_canceled: bool = False


@dataclass(frozen=True)
class IdentifyingOperation[P, T]:
    """The operation ``execute`` of a DALI gateway, and what it starts or stops."""

    execute: Callable[[P], Awaitable[T]]
    identifies: Identifies | None

    async def __call__(self, programmer: P) -> T:
        return await self.execute(programmer)


@dataclass(frozen=True)
class Gateway:
    """The gateway something was started on, as it was then."""

    kind: RunnerKind
    node_id: int
    address: str
    app_id: str | None
    channel: int = 0

    @classmethod
    def of(cls, kind: RunnerKind, device: Device, channel: int = 0) -> Gateway:
        return cls(
            kind,
            device.node_id,
            device.individual_address,
            device.app.id if device.app is not None else None,
            channel,
        )

    def is_still(self, device: Device) -> bool:
        """Whether ``device`` is still this gateway: with another address or application, the
        telegram would reach another device."""
        return Gateway.of(self.kind, device, self.channel) == self


class Identifying:
    """What is blinking or identifying itself, noted by the operations on the bus loop."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: dict[Gateway, dict[Hashable, Stop]] = {}
        # The running operations that stop what they started when they are canceled.
        self._until_canceled: dict[
            asyncio.Task[Any], tuple[asyncio.AbstractEventLoop, Gateway]
        ] = {}
        self._closings = 0

    @property
    def closings(self) -> int:
        """How often a project was closed: an operation of a project closed since is over."""
        return self._closings

    def tracked(
        self, op: Callable[[Any], Awaitable[Any]], gateway: Gateway
    ) -> Callable[[Any], Awaitable[Any]]:
        """``op``, noting what it starts and stops at ``gateway``."""
        identifies: Identifies | None = getattr(op, "identifies", None)
        if identifies is None:
            return op
        closings = self._closings

        async def run(programmer: Any) -> Any:
            task = asyncio.current_task()
            with self._lock:
                if closings != self._closings:
                    raise asyncio.CancelledError("the project was closed")
                # Noted before it is sent: it may have arrived also when no answer comes.
                if identifies.starts:
                    self._active.setdefault(gateway, {}).update(identifies.starts)
                if identifies.until_canceled and task is not None:
                    self._until_canceled[task] = asyncio.get_running_loop(), gateway
            try:
                result = await op(programmer)
            finally:
                if task is not None:
                    with self._lock:
                        self._until_canceled.pop(task, None)
            with self._lock:
                active = self._active.get(gateway, {})
                for what in identifies.stops:
                    active.pop(what, None)
                if not active:
                    self._active.pop(gateway, None)
            return result

        return run

    def stop_all(
        self,
        connection: ConnectionService,
        find: Callable[[int], Device | None],
    ) -> list[Gateway]:
        """Stop everything, on the connection that is open; called while the project closes.
        ``find`` returns its device with a node id. Waits at most :data:`STOP_TIMEOUT`, also for
        an operation that uses the bus. Returns the gateways where it did not succeed."""
        with self._lock:
            self._closings += 1
            running = dict(self._until_canceled)
            if not self._active and not running:
                return []
        if (
            connection.xknx is None
            or connection.interrupted
            or connection.writes_blocked()
        ):
            with self._lock:
                self._active.clear()
            return []
        deadline = time.monotonic() + STOP_TIMEOUT
        for task, (loop, _gateway) in running.items():
            loop.call_soon_threadsafe(task.cancel)
        # What the running operation starts or stops counts too.
        free = _wait_until_free(connection, deadline)
        with self._lock:
            active, self._active = self._active, {}
            failed = [
                gateway
                for task, (_loop, gateway) in running.items()
                if task in self._until_canceled
            ]
        for left, (gateway, stops) in zip(
            range(len(active), 0, -1), active.items(), strict=True
        ):
            device = find(gateway.node_id)
            if device is None or not gateway.is_still(device):
                continue
            # A gateway that does not answer leaves the others their share of the time.
            now = time.monotonic()
            until = now + max(0.0, deadline - now) / left
            free = free or _wait_until_free(connection, until)
            if not free or not _stop(connection, gateway, device, stops, until):
                failed.append(gateway)
            free = False
        return failed


def _wait_until_free(connection: ConnectionService, until: float) -> bool:
    """Whether no operation uses the bus, by ``until`` at the latest."""
    while connection.busy_operation is not None:
        if time.monotonic() >= until:
            return False
        time.sleep(_POLL)
    return True


def _stop(
    connection: ConnectionService,
    gateway: Gateway,
    device: Device,
    stops: Mapping[Hashable, Stop],
    until: float,
) -> bool:
    async def stop(programmer: Any) -> None:
        failed: Exception | None = None
        for send in stops.values():
            try:
                await send(programmer)
            except Exception as exc:
                # The others are stopped all the same.
                failed = exc
        if failed is not None:
            raise failed

    future: Future[Any] | None = connection.run_dali_while_closing(
        gateway.kind, device, stop, channel=gateway.channel
    )
    if future is None:
        return False
    if not wait([future], max(0.0, until - time.monotonic())).done:
        connection.cancel_operation(future)
        wait([future], _CANCEL_TIMEOUT)
        return False
    return not future.cancelled() and future.exception() is None
