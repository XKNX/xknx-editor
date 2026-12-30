from __future__ import annotations

from collections import deque

from xknxeditor.dali.profiles import GIRA_TW, GiraGatewayProfile


class Programmer:
    def __init__(
        self,
        states: list[bytes] | None = None,
        *,
        profile: GiraGatewayProfile = GIRA_TW,
    ) -> None:
        self.profile = profile
        self.states = deque(states or [])
        self.reads: list[tuple[int, int, int, int]] = []
        self.writes: list[tuple[int, int, bytes, int, int, bool]] = []
        self.tables = {
            210: b"\x12\x34\x56" + b"\x00" * 189,
            211: b"\x01\x00\x00\x80" + b"\x00" * 252,
            212: b"ABCDEF",
            214: b"\x08" + b"\x00" * 63,
        }
        self.types: list[int] = []
        self.application = profile.app_info
        self.run_state = b"\x01"
        self.mask = 0x07B0

    async def read_device_descriptor(self) -> int:
        return self.mask

    def property_chunk_size(self, element_size: int) -> int:
        return 10 // element_size

    async def locate_object(self, object_type: int, occurrence: int = 0) -> int:
        assert occurrence == 0
        self.types.append(object_type)
        return 6 if object_type == 3 else 7

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        self.reads.append((object_index, property_id, count, start_index))
        if property_id in (6, 13):
            assert object_index == 6
            return self.run_state if property_id == 6 else self.application
        if property_id == 209:
            return (
                self.states.popleft()
                if self.states
                else bytes(self.profile.command_size)
            )
        size = {210: 3, 211: 4, 212: 6, 214: 1}[property_id]
        return self.tables[property_id][
            (start_index - 1) * size : (start_index + count - 1) * size
        ]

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
    ) -> bytes:
        self.writes.append(
            (object_index, property_id, data, count, start_index, verify)
        )
        return data
