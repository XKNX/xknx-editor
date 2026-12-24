"""Answers of a device that do not belong to the request, or refuse it."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from xknx.telegram import apci

from xknxeditor.download.errors import TooManyEntries, UnexpectedAnswer
from xknxeditor.download.image import (
    _check_declared_entries,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.tables import (
    Association,
    build_association_table,
    build_group_address_table,
)
from xknxeditor.download.tables_systemb import (
    build_association_table_b,
    build_group_address_table_b,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable


class _Device:
    """Answers every request with ``answer``."""

    def __init__(self, answer: apci.APCI) -> None:
        self.answer = answer

    async def request(self, _payload: apci.APCI, _expected: object = None) -> Any:
        return SimpleNamespace(payload=self.answer)

    async def send_data(self, _payload: apci.APCI, wait_for_ack: bool = True) -> None:
        pass


# What belongs to none of the requests.
_FOREIGN = apci.GroupValueRead()

_REQUESTS: dict[str, Callable[[Any], Awaitable[object]]] = {
    "descriptor": lambda p: p.read_device_descriptor(),
    "authorize": lambda p: p.authorize(),
    "key write": lambda p: p.key_write(0, 1),
    "property": lambda p: p.read_property(0, 11),
    "property write": lambda p: p.write_property(0, 54, b"\1"),
    "extended property": lambda p: p.read_property_ext(17, 1, 5),
    "extended property write": lambda p: p.write_property_ext(17, 1, 5, b"\1"),
    "extended description": lambda p: p.read_property_ext_description(17, 1, 5),
    "memory": lambda p: p._read_block(0x4000, 4),
    "extended memory": lambda p: p._read_extended_block(0x4000, 4),
    "extended memory write": lambda p: p._write_extended_block(
        0x4000, b"\1", verify=False
    ),
    "filter table": lambda p: p._read_filter_table_block(0x0200, 4),
    "filter table write": lambda p: p._write_filter_table_block(0x0200, b"\1"),
    "function property": lambda p: p.read_function_property(0, 5),
    "raw function property": lambda p: p.function_property_raw(0, 5, b"", command=True),
}


@pytest.mark.parametrize("request_of", _REQUESTS.values(), ids=_REQUESTS.keys())
async def test_an_answer_to_something_else(
    request_of: Callable[[Any], Awaitable[object]],
) -> None:
    programmer = DeviceProgrammer(cast(Any, _Device(_FOREIGN)))
    # The device echoes what is written.
    programmer.memory_auto_verify = True
    with pytest.raises(UnexpectedAnswer):
        await request_of(programmer)


@pytest.mark.parametrize(
    "answer",
    [
        apci.MemoryExtendedReadResponse(return_code=0, address=0x5000, data=b"1234"),
        apci.MemoryExtendedReadResponse(return_code=0, address=0x4000, data=b"12345"),
        apci.MemoryExtendedReadResponse(return_code=0xF1, address=0x4000, data=b""),
    ],
    ids=["another address", "too long", "refused"],
)
async def test_an_extended_memory_answer_that_does_not_fit(answer: apci.APCI) -> None:
    programmer = cast(Any, DeviceProgrammer(cast(Any, _Device(answer))))
    with pytest.raises(UnexpectedAnswer):
        await programmer._read_extended_block(0x4000, 4)


@pytest.mark.parametrize(
    "answer",
    [
        apci.MemoryExtendedWriteResponse(return_code=0, address=0x5000),
        apci.MemoryExtendedWriteResponse(return_code=0xF1, address=0x4000),
    ],
    ids=["another address", "refused"],
)
async def test_an_extended_memory_write_answer_that_does_not_fit(
    answer: apci.APCI,
) -> None:
    programmer = cast(Any, DeviceProgrammer(cast(Any, _Device(answer))))
    with pytest.raises(UnexpectedAnswer):
        await programmer._write_extended_block(0x4000, b"1", verify=False)


def _links(count: int) -> list[Association]:
    return [Association(0, 0) for _ in range(count)]


_TABLES: dict[str, tuple[Callable[[Iterable[int]], object], int]] = {
    "addresses": (lambda n: build_group_address_table(0x1105, list(n)), 254),
    "links": (lambda n: build_association_table(_links(len(list(n)))), 255),
    "System B addresses": (lambda n: build_group_address_table_b(list(n)), 65535),
    "System B links": (
        lambda n: build_association_table_b(_links(len(list(n)))),
        65535,
    ),
    "declared addresses": (
        lambda n: _check_declared_entries(len(list(n)), 3, 0, 0),
        3,
    ),
    "declared links": (lambda n: _check_declared_entries(0, 0, len(list(n)), 3), 3),
}


@pytest.mark.parametrize(("build", "most"), _TABLES.values(), ids=_TABLES.keys())
def test_a_table_with_more_entries_than_it_holds(
    build: Callable[[Iterable[int]], object], most: int
) -> None:
    build(range(most))
    with pytest.raises(TooManyEntries):
        build(range(most + 1))
