"""A System B parameter segment is read where the download writes it: its object's table
reference plus the segment's own offset (a Siemens 5WG1 510 segment starts at 4096)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from xknxeditor.recover.read_config import read_parameter_memory


class _Programmer:
    def __init__(self) -> None:
        self.reads: list[tuple[int, int]] = []

    async def read_table_reference(self, object_index: int) -> int:
        return {4: 0x10000}[object_index]

    async def read_memory(self, address: int, size: int) -> bytes:
        self.reads.append((address, size))
        return bytes(size)


_SEGMENTS = {
    "M-0001_A-9838-01-3974_RS-04-01000": 256,
    "M-0001_A-9838-01-3974_RS-04-00000": 8,
}


def _application() -> Any:
    segments = _SEGMENTS
    return cast(
        Any,
        SimpleNamespace(
            dynamic_ui=lambda: SimpleNamespace(
                segment_sizes=lambda: segments, segment_base_addrs=lambda: {}
            ),
            program=SimpleNamespace(
                static=SimpleNamespace(
                    address_table=None,
                    # Each segment holds a parameter, else it would not be read.
                    parameters=SimpleNamespace(
                        choice=[
                            SimpleNamespace(
                                choice=SimpleNamespace(code_segment=segment)
                            )
                            for segment in segments
                        ]
                    ),
                    code=SimpleNamespace(
                        relative_segment=[
                            SimpleNamespace(
                                id="M-0001_A-9838-01-3974_RS-04-01000", offset=4096
                            ),
                            SimpleNamespace(
                                id="M-0001_A-9838-01-3974_RS-04-00000", offset=None
                            ),
                        ]
                    ),
                )
            ),
        ),
    )


async def test_a_relative_segment_is_read_at_its_offset() -> None:
    programmer = _Programmer()
    read = await read_parameter_memory(cast(Any, programmer), _application())
    assert set(read) == set(_SEGMENTS)
    assert programmer.reads == [(0x10000 + 4096, 256), (0x10000, 8)]


async def test_a_segment_reader_reads_the_segments() -> None:
    asked: list[tuple[str, int, int]] = []

    async def read_segment(
        _programmer: Any, segment_id: str, address: int, size: int
    ) -> bytes | None:
        asked.append((segment_id, address, size))
        return None if segment_id.endswith("01000") else b"\x01" * size

    programmer = _Programmer()
    read = await read_parameter_memory(
        cast(Any, programmer), _application(), read_segment=read_segment
    )
    # What it leaves out is not there; the device is read by the reader only.
    assert read == {"M-0001_A-9838-01-3974_RS-04-00000": b"\x01" * 8}
    assert asked == [
        ("M-0001_A-9838-01-3974_RS-04-01000", 0x10000 + 4096, 256),
        ("M-0001_A-9838-01-3974_RS-04-00000", 0x10000, 8),
    ]
    assert programmer.reads == []
