"""Property-value commissioning for parameter-backed Gira gateways."""

from __future__ import annotations

import asyncio
import contextlib
import queue
import threading
from collections.abc import Awaitable, Callable, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Protocol

from xknx.exceptions import ManagementConnectionTimeout, XKNXException

from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.gira_gateway_model import (
    MESSAGE_CONFIGURATION_OUTDATED,
    MESSAGE_DOWNLOAD_REQUIRED,
    MESSAGE_GATEWAY_ASSIGNMENT_FAILURE,
    MESSAGE_GEAR_ASSIGNMENT_FAILURE,
    MESSAGE_WRONG_DEVICE,
    GiraGatewayEcg,
    GiraGatewayEffectValue,
    GiraGatewaySceneValue,
    bitmap,
    bounded,
    members,
)
from xknxeditor.dali.gira_model import (
    PID_COMMISSIONING,
    PID_DEVICETYPES,
    PID_EVG_ADDRESSES,
    PID_EVG_GROUP_ASSIGNMENTS,
    PID_PROJECT_DEVICE_ID,
    PID_TEST,
)
from xknxeditor.dali.profiles import GIRA_TW, GiraGatewayProfile

OBJECT_TYPE = 0xC351


class GiraGatewayProgrammer(Protocol):
    def property_chunk_size(self, element_size: int) -> int: ...

    async def read_device_descriptor(self) -> int: ...

    async def locate_object(self, object_type: int, occurrence: int = 0) -> int: ...

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes: ...

    async def write_property(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        count: int = 1,
        start_index: int = 1,
        verify: bool = True,
        resend: bool = True,
    ) -> bytes: ...


@dataclass(frozen=True, slots=True)
class GiraGatewayBusState:
    object_index: int
    project_id: bytes
    ecgs: tuple[GiraGatewayEcg, ...]


class GiraGateway:
    """One serialized management session. ECG numbers are 1..64, groups 1..32."""

    def __init__(
        self,
        programmer: GiraGatewayProgrammer,
        *,
        profile: GiraGatewayProfile = GIRA_TW,
        poll_interval: float = 1.0,
        project_id: bytes | None = None,
        messages: Mapping[int, str] | None = None,
    ) -> None:
        if project_id is not None and len(project_id) != 6:
            raise ValueError("Project identifier must contain six bytes")
        self.programmer = programmer
        self.profile = profile
        self.poll_interval = poll_interval
        self.project_id = project_id
        self.messages = messages or {}
        self._object_index: int | None = None
        self._test_effects: set[int] = set()
        self._test_dimmers: dict[int, bool] = {}

    def _failure(self, fallback: str, *numbers: int) -> DaliCommissioningError:
        message = "\n".join(self.messages[n] for n in numbers if self.messages.get(n))
        return DaliCommissioningError(message or fallback)

    async def check_project(self, expected: bytes) -> None:
        if await self._read(PID_PROJECT_DEVICE_ID, 6) != expected:
            raise self._failure(
                "Gateway project configuration differs; download the current application parameters first",
                MESSAGE_CONFIGURATION_OUTDATED,
                MESSAGE_DOWNLOAD_REQUIRED,
            )

    async def close_test(self) -> None:
        """Stop every effect and dimming movement started through this connection."""
        failures: list[Exception] = []
        for number in sorted(self._test_effects):
            try:
                await self.effect(number, start=False)
            except Exception as exc:
                failures.append(exc)
        for number, up in tuple(self._test_dimmers.items()):
            try:
                await self.relative_dim(number, up=up, start=False)
            except Exception as exc:
                failures.append(exc)
        if failures:
            raise ExceptionGroup("Could not stop all test commands", failures)

    async def test_status(self) -> dict[int, dict[str, int]]:
        return {
            number: await self.effect_status(number)
            for number in sorted(self._test_effects)
        }

    async def validate_connection(self) -> None:
        """Check identity and application state before entering a test session."""
        await self._object()

    async def _object(self) -> int:
        if self._object_index is None:
            if (
                await self.programmer.read_device_descriptor()
                != self.profile.mask_version
            ):
                raise self._failure(
                    "Unexpected gateway mask version", MESSAGE_WRONG_DEVICE
                )
            app = 3 if self.profile.classic else await self.programmer.locate_object(3)
            if await self.programmer.read_property(app, 6) != b"\x01":
                raise self._failure(
                    "Gateway application is not running; download it first",
                    MESSAGE_DOWNLOAD_REQUIRED,
                )
            if await self.programmer.read_property(app, 13) != self.profile.app_info:
                raise self._failure(
                    f"Gateway application does not match {self.profile.application_number:04X}-{self.profile.version:02X} (M-{self.profile.manufacturer:04X})",
                    MESSAGE_WRONG_DEVICE,
                )
            index = (
                5
                if self.profile.classic
                else await self.programmer.locate_object(self.profile.object_type)
            )
            if (
                self.project_id is not None
                and await self.programmer.read_property(index, PID_PROJECT_DEVICE_ID)
                != self.project_id
            ):
                raise self._failure(
                    "Gateway project configuration differs; download the current application parameters first",
                    MESSAGE_CONFIGURATION_OUTDATED,
                    MESSAGE_DOWNLOAD_REQUIRED,
                )
            self._object_index = index
        return self._object_index

    async def _read(
        self, pid: int, size: int, *, count: int = 1, start: int = 1
    ) -> bytes:
        index = await self._object()
        for attempt in range(2):
            try:
                data = await self.programmer.read_property(
                    index, pid, count=count, start_index=start
                )
                break
            except (XKNXException, TimeoutError):
                if attempt:
                    raise
                await asyncio.sleep(0.1)
        else:
            raise AssertionError("No property read attempted")
        if len(data) != size * count:
            raise DaliCommissioningError(
                f"Property {pid}, element {start}: expected {size * count} bytes, received {len(data)}"
            )
        return data

    async def _write(
        self,
        pid: int,
        data: bytes,
        *,
        start: int = 1,
        count: int = 1,
        verify: bool = False,
        resend: bool = True,
    ) -> None:
        await self.programmer.write_property(
            await self._object(),
            pid,
            data,
            start_index=start,
            count=count,
            verify=verify,
            resend=resend,
        )

    async def _send(self, function: int, *data: int, resend: bool = True) -> None:
        size = self.profile.command_size - 1
        if len(data) > size:
            raise ValueError(f"A command has at most {size} data bytes")
        await self._write(
            PID_COMMISSIONING,
            bytes((function, *data, *([0] * (size - len(data))))),
            resend=resend,
        )

    async def _state(self) -> bytes:
        return await self._read(PID_COMMISSIONING, self.profile.command_size)

    async def _start(
        self, function: int, *data: int, number: int | None = None
    ) -> bytes:
        """Send a command that starts something once, and return the first state after it.

        A second one would start it again. When the answer got lost, the register tells whether
        the gateway took the command: it shows the function, and with ``number`` that ECG, as it
        keeps the result of the ECG before. A register at 0 can mean finished or never arrived,
        so the lost answer stays an error."""
        sent = (function,) if number is None else (function, number)
        try:
            await self._send(*sent, *data, resend=False)
        except ManagementConnectionTimeout:
            state = await self._state()
            if state[0] == 100:
                return state
            if state[: len(sent)] != bytes(sent):
                raise
            # The late answer to the write can have been read here, and it repeats the data sent
            # where the gateway puts its result. So the state is read again.
        return await self._state()

    def _require_colour(self) -> None:
        if not self.profile.tunable_white:
            raise ValueError("This gateway does not support colour temperature")

    def _require_partial(self, partial: bool) -> None:
        if partial and not self.profile.tunable_white:
            raise ValueError("This gateway does not support partial commissioning")

    async def _idle(self) -> None:
        for _ in range(5):
            state = await self._state()
            if state[0] == 0:
                return
            await asyncio.sleep(self.poll_interval)
        raise DaliCommissioningError("The DALI gateway is busy")

    async def _command(
        self,
        function: int,
        *data: int,
        timeout: float = 40,
        require_response: bool = False,
        once: bool = False,
    ) -> bytes:
        async with asyncio.timeout(timeout):
            await self._idle()
            if once:
                state = await self._start(function, *data)
            else:
                await self._send(function, *data)
                state = await self._state()
            last = bytes((*data, *([0] * (self.profile.command_size - 1 - len(data)))))
            received = False
            while True:
                if state[0] == 0:
                    if require_response and not received:
                        raise DaliCommissioningError(
                            f"DALI command {function} returned no result"
                        )
                    return last
                if state[0] == 100:
                    raise DaliCommissioningError(
                        f"DALI command {function} failed: {state.hex()}"
                    )
                if state[0] != function:
                    raise DaliCommissioningError(
                        f"Unexpected DALI command response: {state.hex()}"
                    )
                last = state[1:]
                received = True
                await asyncio.sleep(self.poll_interval)
                state = await self._state()

    async def _table(self, pid: int, size: int, batch: int) -> bytes:
        limit = min(batch, self.programmer.property_chunk_size(size))
        if limit < 1:
            raise ValueError("Property element does not fit the connection")
        result = bytearray()
        for start in range(1, 65, limit):
            result.extend(
                await self._read(pid, size, count=min(limit, 65 - start), start=start)
            )
        return bytes(result)

    async def _clear_table(self, pid: int, size: int, batch: int) -> None:
        limit = min(batch, self.programmer.property_chunk_size(size))
        if limit < 1:
            raise ValueError("Property element does not fit the connection")
        for start in range(1, 65, limit):
            count = min(limit, 65 - start)
            await self._write(pid, bytes(size * count), start=start, count=count)

    async def scan(self) -> GiraGatewayBusState:
        """Read the stored address/type/group tables without issuing a DALI search."""
        addresses = await self._table(PID_EVG_ADDRESSES, 3, 3)
        types = (
            bytes([255] * 64)
            if self.profile.classic
            else await self._table(PID_DEVICETYPES, 1, 8)
        )
        groups = await self._table(PID_EVG_GROUP_ASSIGNMENTS, 4, 2)
        project_id = await self._read(PID_PROJECT_DEVICE_ID, 6)
        return GiraGatewayBusState(
            await self._object(),
            project_id,
            tuple(
                GiraGatewayEcg(
                    n + 1,
                    long_address=int.from_bytes(addresses[n * 3 : n * 3 + 3], "big"),
                    found_type=types[n],
                    device_type=types[n] & 0x7F
                    if types[n] & 0x7F in (0, 1, 2, 3, 4, 6, 7, 8)
                    else 255,
                    groups=members(int.from_bytes(groups[n * 4 : n * 4 + 4], "little")),
                )
                for n in range(64)
            ),
        )

    async def search(
        self,
        *,
        compatibility: bool = False,
        partial: bool = False,
        progress: Callable[[int, int], None] | None = None,
    ) -> GiraGatewayBusState:
        """Search and address DALI gear; cancellation aborts the running command."""
        self._require_partial(partial)
        if compatibility and self.profile.classic:
            raise ValueError("This gateway does not support compatibility mode")
        await self._idle()
        sent = False
        try:
            sent = True
            state = await self._start(1, int(compatibility) | (int(partial) << 1))
            loop = asyncio.get_running_loop()
            maximum = loop.time() + 600
            previous = b""
            async with asyncio.timeout(300) as deadline:
                while True:
                    counts = state[1:3]
                    if counts != previous:
                        previous = counts
                        if progress is not None:
                            progress(*counts)
                        remaining = deadline.when()
                        if (
                            compatibility
                            and remaining is not None
                            and remaining - loop.time() < 60
                        ):
                            deadline.reschedule(min(maximum, loop.time() + 60))
                    if state[0] == 0:
                        break
                    if state[0] != 1:
                        raise DaliCommissioningError(
                            f"DALI search failed: {state.hex()}"
                        )
                    await asyncio.sleep(self.poll_interval)
                    state = await self._state()
            sent = False
            return await self.scan()
        finally:
            if sent:
                await self._send(255)

    async def selected(
        self, numbers: Sequence[int], *, function: int, data: int
    ) -> None:
        """Switch (1), blink (2, zero means continuous) or emergency-identify (3) gear."""
        bounded(function, 1, 3, "Selection function")
        if self.profile.classic and function == 3:
            raise ValueError("This gateway does not support emergency identification")
        bounded(data, 0, 255 if function == 2 else 1, "Selection data")
        mask = bitmap(numbers, 64).to_bytes(8, "little")
        await self._write(
            PID_TEST, bytes((function,)) + mask + bytes((data,)), verify=True
        )

    async def keep_test_alive(self) -> None:
        await self._send(60, 1)

    async def switch(self, number: int, on: bool) -> None:
        if number != 255:
            bounded(number, 1, 64, "ECG number")
        await self._command(10, number, int(on))

    async def brightness(self, number: int, value: int) -> None:
        bounded(number, 1, 64, "ECG number")
        bounded(value, 0, 254, "Brightness")
        await self._command(12, number, value)

    async def colour_temperature(
        self, number: int, kelvin: int, brightness: int = 255
    ) -> None:
        self._require_colour()
        bounded(number, 1, 64, "ECG number")
        bounded(kelvin, 1000, 10000, "Colour temperature")
        bounded(brightness, 0, 255, "Brightness")
        await self._command(101, number, kelvin >> 8, kelvin & 255, brightness)

    async def read_status(self, number: int) -> dict[str, int]:
        bounded(number, 1, 64, "ECG number")
        state = await self._command(14, number, require_response=True)
        brightness = await self._command(13, number, require_response=True)
        return {"status": state[1], "brightness": brightness[1]}

    async def read_colour_temperature(self, number: int, *, group: bool = False) -> int:
        self._require_colour()
        bounded(number, 1, 32 if group else 64, "Target number")
        state = await self._command(
            104 if group else 102, number, require_response=True
        )
        return state[1] << 8 | state[2]

    async def switch_group(self, number: int, on: bool) -> None:
        bounded(number, 1, 32, "Group number")
        await self._command(20, number, int(on))

    async def group_brightness(
        self, number: int, value: int | None = None
    ) -> int | None:
        bounded(number, 1, 32, "Group number")
        if value is None:
            return (await self._command(23, number, require_response=True))[1]
        bounded(value, 0, 254, "Brightness")
        await self._command(22, number, value)
        return None

    async def group_colour_temperature(self, number: int, kelvin: int) -> None:
        self._require_colour()
        bounded(number, 1, 32, "Group number")
        bounded(kelvin, 1000, 10000, "Colour temperature")
        await self._command(103, number, kelvin >> 8, kelvin & 255)

    async def relative_dim(self, number: int, *, up: bool, start: bool) -> None:
        """Start or stop relative dimming of a group."""
        bounded(number, 1, 32, "Group number")
        if start:
            self._test_dimmers[number] = up
        await self._send(24, number, (8 if up else 0) | int(start))
        if not start:
            self._test_dimmers.pop(number, None)

    def _require_effects(self) -> None:
        if self.profile.classic:
            raise ValueError("This gateway does not support effects")

    async def effect(self, number: int, *, start: bool) -> None:
        self._require_effects()
        bounded(number, 1, 16, "Effect")
        if start:
            self._test_effects.add(number)
        await self._send(40, number, int(start))
        if not start:
            self._test_effects.discard(number)

    async def effect_step(self, number: int, step: int) -> None:
        """Select a physical effect step; slot 16 always contains the stop step."""
        bounded(number, 1, 16, "Effect")
        self._require_effects()
        bounded(step, 1, 16, "Step")
        await self._send(41, number, step)

    async def effect_speed(self, number: int, value: int) -> None:
        self._require_effects()
        bounded(number, 1, 16, "Effect")
        bounded(value, 1, 10, "Acceleration")
        await self._send(42, number, value)

    async def effect_status(self, number: int) -> dict[str, int]:
        self._require_effects()
        bounded(number, 1, 16, "Effect")
        step = await self._command(43, number, require_response=True)
        passes = await self._command(44, number, require_response=True)
        return {"step": step[0], "passes": int.from_bytes(passes[:2], "big")}

    async def recall_scene(self, number: int) -> None:
        bounded(number, 1, 16, "Scene slot")
        await self._command(30, number)

    async def write_scene(
        self, number: int, values: Sequence[GiraGatewaySceneValue]
    ) -> None:
        """Write the participating channels to a scene slot in one bounded transaction."""
        bounded(number, 1, 16, "Scene slot")
        if not values or len({v.channel for v in values}) != len(values):
            raise ValueError("Select distinct scene channels")
        for entry in values:
            bounded(entry.channel, 1, self.profile.channel_count, "Channel")
            GiraGatewayEffectValue(entry.channel, entry.brightness, entry.kelvin)
        async with asyncio.timeout(60):
            await self._idle()
            try:
                await self._send(31, number, 1)
                for entry in values:
                    colour = (
                        (entry.kelvin >> 8, entry.kelvin & 255)
                        if self.profile.tunable_white
                        else ()
                    )
                    await self._send(32, entry.channel, entry.brightness, *colour)
                    while True:
                        state = await self._state()
                        if state[0] == 0:
                            break
                        if state[0] == 100:
                            raise DaliCommissioningError(
                                f"Scene write failed: {state.hex()}"
                            )
                        await asyncio.sleep(self.poll_interval)
            finally:
                await self._send(31, number, 0)

    async def read_scene(
        self, values: Sequence[GiraGatewaySceneValue]
    ) -> tuple[GiraGatewaySceneValue, ...]:
        """Read current channel levels for learning, preserving membership and save flags."""
        if not values or len({v.channel for v in values}) != len(values):
            raise ValueError("Select distinct scene channels")
        for entry in values:
            bounded(entry.channel, 1, self.profile.channel_count, "Channel")
        result: list[GiraGatewaySceneValue] = []
        async with asyncio.timeout(60):
            for entry in values:
                data = await self._command(23, entry.channel, require_response=True)
                result.append(
                    GiraGatewaySceneValue(
                        entry.channel,
                        data[1],
                        data[2] << 8 | data[3]
                        if self.profile.tunable_white
                        else entry.kelvin,
                        entry.save_brightness,
                        entry.save_colour,
                    )
                )
        return tuple(result)

    async def clear_groups(self) -> None:
        async with asyncio.timeout(300):
            await self._idle()
            await self._clear_table(PID_EVG_GROUP_ASSIGNMENTS, 4, 2)
            await self._command(2, timeout=300, once=True)

    async def reset(self) -> None:
        if self.profile.classic:
            raise ValueError(
                "This gateway supports clearing groups, not resetting the address table"
            )
        async with asyncio.timeout(300):
            await self._idle()
            await self._clear_table(PID_EVG_ADDRESSES, 3, 3)
            await self._clear_table(PID_EVG_GROUP_ASSIGNMENTS, 4, 2)
            await self._clear_table(PID_DEVICETYPES, 1, 8)
            await self._command(5, timeout=300, once=True)

    async def identify(
        self, numbers: Sequence[int], *, seconds: int = 5, emergency: bool = False
    ) -> None:
        """Identify temporarily and release the selection on completion or cancellation."""
        bounded(seconds, 1, 60, "Identification duration")
        bitmap(numbers, 64)
        try:
            await self.selected(
                numbers, function=3 if emergency else 2, data=1 if emergency else 0
            )
            remaining = seconds
            while remaining:
                delay = min(remaining, 20)
                await asyncio.sleep(delay)
                remaining -= delay
                if remaining:
                    await self._send(60, 1)
        finally:
            with contextlib.suppress(XKNXException, TimeoutError):
                await self.selected(numbers, function=3 if emergency else 1, data=0)

    async def program(
        self,
        ecgs: Sequence[GiraGatewayEcg],
        *,
        addresses: bool,
        compatibility: bool = False,
        partial: bool = False,
    ) -> None:
        """Write and apply address/type or group assignments, checking each ECG result."""
        self._require_partial(partial)
        if self.profile.classic and (addresses or compatibility):
            raise ValueError(
                "This gateway assigns addresses through search and supports normal group commissioning only"
            )
        if len({e.number for e in ecgs}) != len(ecgs):
            raise ValueError("Duplicate ECG numbers")
        if addresses and (
            any(not 0 < e.long_address < 0xFFFFFF for e in ecgs)
            or len({e.long_address for e in ecgs}) != len(ecgs)
        ):
            raise ValueError(
                "Address assignment requires distinct discovered long addresses"
            )
        if not ecgs:
            raise ValueError("No ECGs selected")
        function = 4 if addresses else 3
        flags = int(compatibility) | (int(partial) << 1)
        await self._idle()
        started = False
        failures: list[tuple[GiraGatewayEcg, int]] = []
        try:
            async with asyncio.timeout(300):
                for ecg in ecgs:
                    if addresses:
                        await self._write(
                            PID_EVG_ADDRESSES,
                            ecg.long_address.to_bytes(3, "big"),
                            start=ecg.number,
                        )
                        await self._write(
                            PID_DEVICETYPES, bytes((ecg.found_type,)), start=ecg.number
                        )
                    else:
                        await self._write(
                            PID_EVG_GROUP_ASSIGNMENTS,
                            bitmap(ecg.groups).to_bytes(4, "little"),
                            start=ecg.number,
                        )
                await self._idle()
                for ecg in ecgs:
                    started = True
                    state = await self._start(function, flags, number=ecg.number)
                    while True:
                        if state[:2] != bytes((function, ecg.number)):
                            raise self._failure(
                                f"Unexpected assignment response: {state.hex()}",
                                *MESSAGE_GATEWAY_ASSIGNMENT_FAILURE,
                            )
                        if state[2] != 0:
                            if state[2] != 1:
                                failures.append((ecg, state[2]))
                            break
                        await asyncio.sleep(self.poll_interval)
                        state = await self._state()
        finally:
            if started:
                await self._send(255)
        if failures:
            message = self._failure(
                "The following ECGs did not accept their assignments",
                *MESSAGE_GEAR_ASSIGNMENT_FAILURE,
            )
            details = "\n".join(
                f"{ecg.number}: {ecg.name} ({code})" for ecg, code in failures
            )
            raise DaliCommissioningError(f"{message}\n{details}")


class GiraGatewaySelectionTest:
    """A serialized, interruptible ECG test with a thread-safe selection queue."""

    def __init__(self, *, profile: GiraGatewayProfile = GIRA_TW) -> None:
        self.profile = profile
        self._updates: queue.SimpleQueue[tuple[tuple[int, ...], int, int]] = (
            queue.SimpleQueue()
        )
        self._stop = threading.Event()
        self.active = False
        self.finished = False
        self.error = ""
        self.numbers: tuple[int, ...] = ()
        self.function = 1
        self.data = 0
        self.effect_status: dict[int, dict[str, int]] = {}
        self._commands_lock = threading.Lock()
        self._commands: queue.SimpleQueue[
            tuple[Callable[[GiraGateway], Awaitable[object]], Future[object]]
        ] = queue.SimpleQueue()

    def submit(
        self, operation: Callable[[GiraGateway], Awaitable[object]]
    ) -> Future[object]:
        """Queue a test command on the session's management connection."""
        with self._commands_lock:
            if self.finished or self._stop.is_set():
                raise ValueError("The test session has ended")
            result: Future[object] = Future()
            self._commands.put((operation, result))
        return result

    def select(self, numbers: Sequence[int], *, function: int, data: int) -> None:
        if self.finished or self._stop.is_set():
            raise ValueError("The test session has ended")
        bitmap(numbers, 64)
        if not numbers or len(numbers) != len(set(numbers)):
            raise ValueError("Select distinct ECGs")
        bounded(function, 1, 3, "Selection function")
        if self.profile.classic and function == 3:
            raise ValueError("This gateway does not support emergency identification")
        bounded(data, 0, 255 if function == 2 else 1, "Selection data")
        self._updates.put((tuple(numbers), function, data))

    def stop(self) -> None:
        self._stop.set()

    async def run(
        self,
        gateway: GiraGateway,
        *,
        valid: Callable[[], bool] = lambda: True,
        tick: float = 0.1,
        watchdog: float = 20,
    ) -> None:
        if self.active or self.finished:
            raise ValueError("The test session has already been started")
        affected: set[int] = set()
        emergency: set[int] = set()
        self.active = True
        loop = asyncio.get_running_loop()
        deadline = loop.time() + watchdog
        next_poll = loop.time() + 1
        try:
            if not self._stop.is_set() and valid():
                await gateway.validate_connection()
            while not self._stop.is_set() and valid():
                while not self._updates.empty():
                    numbers, function, data = self._updates.get_nowait()
                    affected.update(numbers)
                    if function == 3:
                        emergency.update(numbers)
                    await gateway.selected(numbers, function=function, data=data)
                    self.numbers, self.function, self.data = numbers, function, data
                while not self._commands.empty() and not self._stop.is_set():
                    operation, result = self._commands.get_nowait()
                    if not result.set_running_or_notify_cancel():
                        continue
                    try:
                        result.set_result(await operation(gateway))
                    except BaseException as exc:
                        result.set_exception(exc)
                        raise
                if loop.time() >= next_poll:
                    self.effect_status = await gateway.test_status()
                    next_poll = loop.time() + 1
                if loop.time() >= deadline:
                    await gateway.keep_test_alive()
                    deadline = loop.time() + watchdog
                await asyncio.sleep(tick)
        except BaseException as exc:
            self.error = str(exc) or type(exc).__name__
            raise
        finally:
            with self._commands_lock:
                self._stop.set()
            while not self._commands.empty():
                _, pending = self._commands.get_nowait()
                pending.cancel()
            try:
                await gateway.close_test()
            finally:
                try:
                    if emergency:
                        await gateway.selected(sorted(emergency), function=3, data=0)
                finally:
                    try:
                        if affected:
                            await gateway.selected(sorted(affected), function=1, data=0)
                    finally:
                        self.active = False
                        self.finished = True
