"""The programming LED the editor switched on to find a device.

While it is on, the device also takes an individual address written by broadcast. So the editor keeps
only one on at a time, switches it off before any download or address assignment, before the project
or the connection closes, and after :data:`ON_SECONDS`. When the device does not confirm that, the
LED stays noted (``unconfirmed``) and the user is told."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from xknx import XKNX

    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.download.data_secure import DeviceSecurity
    from xknxeditor.prod import MasterData

# How long the LED stays on: enough to walk to the distribution board and look, a set value.
ON_SECONDS = 600.0
# How long closing (the project, the connection or the editor) waits for the device: as for a lamp
# that blinks (see :data:`xknxeditor.app.identifying.STOP_TIMEOUT`).
STOP_TIMEOUT = 3.0
# On top, for an operation that was given up to end its connection to the device.
CANCEL_TIMEOUT = 0.5
# How long of that another operation is waited for that uses the bus. Then the LED is switched off
# beside it, over a connection of its own.
_SLOT_TIMEOUT = 1.0
_POLL = 0.01
# How long the devices in programming mode are asked for when one can't be reached itself.
_SCAN_SECONDS = 3.0

# Switches the LED of a noted device: on or off, and what to call right before it is written.
Switch = Callable[["Led", bool, Callable[[], None] | None], Awaitable[None]]
# Whether the device at an individual address reports itself in programming mode.
Scan = Callable[[str], Awaitable[bool]]


class ProgrammingLedStillOn(Exception):
    """The device ``label`` is still in programming mode and can't be switched off, so nothing that
    may assign an address starts. With ``answers`` False it did not even answer: it may be off the
    bus, so the user is asked to look, and the next attempt goes on."""

    def __init__(self, label: str, *, answers: bool) -> None:
        super().__init__(
            f"The programming LED of {label} is on and could not be switched off. The device would "
            "take the address meant for another one."
            if answers
            else f"{label} did not confirm that its programming LED is off, and may take the "
            "address meant for another device. Check the LED on the device, then try again."
        )
        self.label = label
        self.answers = answers


@dataclass(frozen=True, slots=True)
class Led:
    """The device whose LED is on, as it was when it was switched on: the project may change its
    address or key, or lose it, before the LED goes off."""

    # None once its project is closed: the id may be another device's in the next one.
    node_id: int | None
    name: str
    address: str
    security: DeviceSecurity | None = None
    # The connection it was switched on through (``LinkInfo.target``): the same address on another
    # bus is another device.
    link: object = None
    # When the editor switches it off (``time.monotonic``).
    until: float = 0.0
    # The device did not confirm that the LED went off (or on): it may be on.
    unconfirmed: bool = False

    def is_at(self, device: Device) -> bool:
        """Whether ``device`` of the open project is the one: by its address when the LED was
        switched on in another project."""
        if self.node_id is None:
            return self.address == device.individual_address
        return self.node_id == device.node_id

    @property
    def label(self) -> str:
        return f"{self.address} {self.name}".strip()

    @property
    def seconds_left(self) -> int:
        return max(0, round(self.until - time.monotonic()))


class ProgrammingLed:
    """The one LED the editor may have on. It is switched on the bus loop, read on any thread."""

    def __init__(self) -> None:
        self._led: Led | None = None
        # Held while the LED is switched, and while a download or an address assignment runs.
        self._lock = asyncio.Lock()
        self._lighting: asyncio.Task[Any] | None = None
        # How often something closed: an LED that was to go on before does not any more. Counted on
        # the main thread and compared on the bus loop, under ``_stopping``.
        self._stops = 0
        self._stopping = threading.Lock()
        self._timer: asyncio.TimerHandle | None = None
        # Called once the LED was on for its time, after every change, and when the device did not
        # confirm that its LED is off. On the bus loop or the main thread.
        self.on_expired: Callable[[], None] = lambda: None
        self.on_change: Callable[[], None] = lambda: None
        self.on_unconfirmed: Callable[[Led], None] = lambda _led: None

    @property
    def led(self) -> Led | None:
        """The device whose LED the editor switched on, None when none is."""
        return self._led

    @property
    def switching_on(self) -> bool:
        return self._lighting is not None

    @property
    def stops(self) -> int:
        """For :meth:`switch_on`, read when the user asks for it."""
        return self._stops

    def begin_stop(self) -> bool:
        """Something closes: no LED goes on any more that was asked for before. Returns whether
        there is one to switch off."""
        with self._stopping:
            self._stops += 1
            return self._led is not None or self._lighting is not None

    def _note(self, led: Led | None) -> None:
        self._led = led
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if led is not None:
            self._timer = asyncio.get_running_loop().call_later(
                led.until - time.monotonic(), lambda: self.on_expired()
            )
        self.on_change()

    def give_up(self) -> None:
        """The LED could not be switched off: it stays noted as one that may be on."""
        led = self._led
        if led is not None:
            self._led = replace(led, unconfirmed=True)
            self.on_change()
            self.on_unconfirmed(led)

    def forget(self, address: str | None = None) -> None:
        """Nothing is left to switch off, e.g. as the device at ``address`` was reset."""
        if self._led is not None and address in (None, self._led.address):
            self._led = None
            self.on_change()

    def project_closed(self) -> None:
        """An LED that could not be switched off stays noted: its device would take an address
        that is assigned in the next project."""
        if self._led is not None and not self._led.unconfirmed:
            self.give_up()
        if self._led is not None:
            self._led = replace(self._led, node_id=None)

    async def switch_on(
        self, led: Led, switch: Switch, scan: Scan, *, stops: int
    ) -> Led:
        """Switch the LED of ``led`` on, another one off before; not when something closed since
        :attr:`stops` was read."""
        self._lighting = asyncio.current_task()
        try:
            async with self._lock:
                if self._led is not None and self._led.address != led.address:
                    await self._off_first(switch, scan, led.link)
                led = replace(led, until=time.monotonic() + ON_SECONDS)
                noted = False

                def note() -> None:
                    nonlocal noted
                    with self._stopping:
                        if stops != self._stops:
                            raise asyncio.CancelledError("something closed meanwhile")
                        noted = True
                        self._led = led
                    self._note(led)

                try:
                    await switch(led, True, note)
                except BaseException:
                    if noted:
                        # It may have arrived all the same.
                        await self._off_after_failure(switch)
                    raise
                return led
        finally:
            self._lighting = None

    async def _off_after_failure(self, switch: Switch) -> None:
        assert self._led is not None
        try:
            async with asyncio.timeout(STOP_TIMEOUT):
                await switch(self._led, False, None)
        except Exception:
            self.give_up()
        else:
            self._note(None)

    async def switch_off(self, switch: Switch) -> None:
        """Switch the LED off that is on, if any. It stays noted when this fails."""
        async with self._lock:
            await self._off(switch)

    async def _off(self, switch: Switch) -> None:
        if self._led is None:
            return
        try:
            await switch(self._led, False, None)
        except BaseException:
            self.give_up()
            raise
        self._note(None)

    @asynccontextmanager
    async def off_during(
        self, switch: Switch, scan: Scan, link: object
    ) -> AsyncGenerator[None]:
        """For what may assign an individual address through the connection ``link``: the LED is
        off before and stays off."""
        async with self._lock:
            await self._off_first(switch, scan, link)
            yield

    async def _off_first(self, switch: Switch, scan: Scan, link: object) -> None:
        """Switch the LED off. When the device does not answer, the user has to look at it first;
        asked again, that keeps nothing from starting unless the device reports itself in
        programming mode after all.

        Through another connection than its own nothing is switched, as the address may be another
        device's there. The LED stays noted then."""
        led = self._led
        if led is None:
            return
        elsewhere = led.link != link
        error: Exception | None = None
        if not elsewhere:
            try:
                await self._off(switch)
                return
            except Exception as exc:
                error = exc
        elif not led.unconfirmed:
            self.give_up()
        try:
            answers = await scan(led.address)
        except Exception:
            # E.g. a coupler on the way that does not answer.
            answers = False
        if answers or not (led.unconfirmed or elsewhere):
            raise ProgrammingLedStillOn(led.label, answers=answers) from error
        if not elsewhere:
            self._note(None)

    async def stop(self, connection: ConnectionService, switch: Switch) -> None:
        """Switch the LED off before something closes or when its time is over, on the bus loop.
        Takes at most :data:`STOP_TIMEOUT` and :data:`CANCEL_TIMEOUT`, whatever the device does
        and whatever else uses the bus."""
        if self._lighting is not None:
            self._lighting.cancel()

        async def off() -> None:
            address = self._led.address if self._led is not None else ""
            until = time.monotonic() + _SLOT_TIMEOUT
            while not (
                free := connection.begin_operation("programming_mode_off", address)
            ):
                if time.monotonic() >= until:
                    break
                await asyncio.sleep(_POLL)
            try:
                await self.switch_off(switch)
            finally:
                if free:
                    connection.end_operation()

        task = asyncio.create_task(off())
        done, _ = await asyncio.wait({task}, timeout=STOP_TIMEOUT)
        if not done:
            task.cancel()
            await asyncio.wait({task}, timeout=CANCEL_TIMEOUT)
        # ``give_up`` told of a failure; asyncio reports one that nobody asked for.
        task.add_done_callback(lambda ended: ended.cancelled() or ended.exception())
        if self._led is not None and not self._led.unconfirmed:
            # It never came to that.
            self.give_up()


def switches_with(
    xknx: XKNX, master: Callable[[], Awaitable[MasterData | None]], access_key: int
) -> Switch:
    """Switch over ``xknx``."""

    async def switch(
        led: Led, on: bool, before_write: Callable[[], None] | None
    ) -> None:
        from xknxeditor.download.commissioning import switch_programming_mode

        await switch_programming_mode(
            xknx,
            led.address,
            on,
            security=led.security,
            master=await master(),
            access_key=access_key,
            before_write=before_write,
            verify=True,
        )

    return switch


def scans_with(xknx: XKNX) -> Scan:
    async def scan(address: str) -> bool:
        from xknx.management.procedures.network.nm_individual_address_read import (
            nm_individual_address_read,
        )
        from xknx.telegram import IndividualAddress

        from xknxeditor.download.communication_path import KnxMedium, broadcast_path

        device = IndividualAddress(address)
        # Through the couplers that an address download opens too.
        async with broadcast_path(
            xknx, device, system_broadcast=False, medium=KnxMedium.TP
        ):
            return device in await nm_individual_address_read(xknx, _SCAN_SECONDS)

    return scan
