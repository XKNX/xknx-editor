"""Property requests to a device: most take a request written into a property and an answer
read back from it, some a function property."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Protocol, TypeVar

from xknxeditor.vendor.ibus.model import IbusError

_T = TypeVar("_T")
# The application id the tool identifies a device by: object 4, else 3, property 13.
_APPLICATION_OBJECTS = (4, 3)
_APPLICATION_PROPERTY = 13


class Programmer(Protocol):
    """Transport of the requests (the download package's ``Programmer``)."""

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
    ) -> bytes: ...

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes: ...


def finished(answer: bytes) -> bool:
    """An answer below 127 is the device still working on the request."""
    return bool(answer) and answer[0] > 126


class Bus:
    """Requests to one device; ``interval`` is the wait between two reads of an answer."""

    def __init__(self, programmer: Programmer, *, interval: float = 0.5) -> None:
        self._programmer = programmer
        self.interval = interval

    @staticmethod
    async def _transfer(
        request: Awaitable[_T], object_index: int, property_id: int
    ) -> _T:
        """Errors of the transport become an :class:`IbusError`."""
        try:
            return await request
        except IbusError:
            raise
        except Exception as exc:
            raise IbusError(
                f"Object {object_index}, property {property_id}: {exc or type(exc).__name__}"
            ) from exc

    async def read(
        self, object_index: int, property_id: int, *, count: int = 1, start: int = 1
    ) -> bytes:
        """The elements read; empty for a property the device does not have."""
        return await self._transfer(
            self._programmer.read_property(
                object_index, property_id, count=count, start_index=start
            ),
            object_index,
            property_id,
        )

    async def application(self) -> tuple[int, int, int] | None:
        """Manufacturer, application number and version the device runs; None when it
        reports none."""
        for object_index in _APPLICATION_OBJECTS:
            try:
                answer = await self.read(object_index, _APPLICATION_PROPERTY)
            except IbusError:
                continue
            if len(answer) >= 5:
                return (
                    answer[0] << 8 | answer[1],
                    answer[2] << 8 | answer[3],
                    answer[4],
                )
        return None

    async def write(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        start: int = 1,
        count: int | None = None,
    ) -> None:
        """Write ``data`` as ``count`` elements, by default one per byte."""
        # The confirmation carries the property's content, not the request; an empty one
        # is a refusal.
        if not await self._transfer(
            self._programmer.write_property(
                object_index,
                property_id,
                data,
                count=len(data) if count is None else count,
                start_index=start,
                verify=False,
            ),
            object_index,
            property_id,
        ):
            raise IbusError(
                f"The device refused request {data[0] if data else ''} "
                f"(object {object_index}, property {property_id})"
            )

    async def function(self, object_index: int, property_id: int, data: bytes) -> bytes:
        return await self._transfer(
            self._programmer.invoke_function_property(object_index, property_id, data),
            object_index,
            property_id,
        )

    async def sleep(self, seconds: float) -> None:
        if seconds > 0:
            await asyncio.sleep(seconds)

    async def poll(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int,
        accept: Callable[[bytes], bool] = finished,
        attempts: int = 15,
        interval: float | None = None,
        timeout: float | None = None,
        what: str = "request",
    ) -> bytes:
        """Read ``count`` elements until ``accept`` takes them: ``attempts`` times, or for
        ``timeout`` seconds."""
        wait = self.interval if interval is None else interval
        deadline = None if timeout is None else time.monotonic() + timeout
        attempt = 0
        while True:
            answer = await self.read(object_index, property_id, count=count)
            if accept(answer):
                return answer
            attempt += 1
            left = (
                attempts - attempt if deadline is None else deadline - time.monotonic()
            )
            if left <= 0:
                raise IbusError(f"The device did not answer {what}")
            await self.sleep(wait if deadline is None else min(wait, left))

    async def request(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        count: int = 10,
        accept: Callable[[bytes], bool] = finished,
        attempts: int = 15,
        interval: float | None = None,
        timeout: float | None = None,
    ) -> bytes:
        """Write ``data`` into the property and read its answer from there."""
        await self.write(object_index, property_id, data)
        return await self.poll(
            object_index,
            property_id,
            count=count,
            accept=accept,
            attempts=attempts,
            interval=interval,
            timeout=timeout,
            what=f"request {data[0] if data else ''}",
        )
