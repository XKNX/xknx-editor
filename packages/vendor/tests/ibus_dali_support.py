from __future__ import annotations

import asyncio

_LIST_KINDS = frozenset({137, 138, 149, 220, 227, 228, 229})


def _mask(ecgs: set[int]) -> bytes:
    octets = bytearray(8)
    for ecg in ecgs:
        octets[ecg // 8] |= 0x80 >> (ecg % 8)
    return bytes(octets)


class FakeGateway:
    """Answers requests as the gateway does: the answer replaces the property's content."""

    def __init__(
        self,
        ecgs: set[int],
        groups: dict[int, set[int]] | None = None,
        *,
        object_index: int = 7,
    ) -> None:
        self.object_index = object_index
        self.ecgs = ecgs
        self.groups = {g: set(m) for g, m in (groups or {}).items()}
        self.monitored = set(ecgs)
        self.lamp_failures: set[int] = set()
        self.ecg_failures: set[int] = set()
        self.individual: set[int] = set()
        self.on: set[int] = set()
        # Lists of request 7 by kind, answers of request 7 by kind and item (from byte 3).
        self.lists: dict[int, set[int]] = {}
        self.items: dict[tuple[int, int], bytes] = {}
        self.channel_status = (0, 0)
        self.device_info = bytes(4)
        self.names: dict[int, str] = {}
        self.properties: dict[int, bytes] = {}
        # Requests answered with an empty confirmation, requests that fail on the bus and
        # requests during which the operation is cancelled.
        self.refused: set[bytes] = set()
        self.failing: set[bytes] = set()
        self.cancelling: set[bytes] = set()
        self.content = bytes(10)
        self.name = bytes(40)
        self.writes: list[bytes] = []
        # Writes that wait for their event, and the writes that were confirmed.
        self.pausing: dict[bytes, asyncio.Event] = {}
        self.completed: list[bytes] = []
        self.busy_reads = 0
        self.ignore: set[int] = set()
        # The gateway keeps the ECGs without a group in group 16 itself.
        self.automatic_last = False
        # Kinds answered from the first item of the package of seven.
        self.aligned: set[int] = set()
        # Starts of name parts that read as nothing.
        self.missing_name_parts: set[int] = set()
        # Answers read first after a request, as of an earlier request.
        self.stale: dict[bytes, list[bytes]] = {}
        self._stale: list[bytes] = []

    def _answer(self, kind: int, flags: int, ecgs: set[int]) -> bytes:
        return bytes((kind, flags)) + _mask(ecgs)

    def _respond(self, data: bytes) -> None:
        output = data[1] if len(data) > 1 else 0
        lists = {2: (130, self.ecgs), 3: (131, self.lamp_failures)}
        lists |= {4: (132, self.ecg_failures), 5: (133, self.monitored)}
        lists |= {6: (134, self.on)}
        if data[0] in lists and len(data) == 2:
            kind, ecgs = lists[data[0]]
            self.content = self._answer(kind, output, ecgs)
        elif data[:4] == bytes((7, output, 237, 0)):
            self.content = self._answer(237, output, self.individual)
        elif data[0] == 7 and data[2] == 135:
            group = data[4]
            self.content = self._answer(
                135, group << 4 | output, self.groups.get(group, set())
            )
        elif data[0] == 7:
            self._lookup(output, data[2], data[3] if len(data) > 3 else 0)
        elif data[0] in (10, 11) and data[3] not in self.ignore:
            members = self.groups.setdefault(data[4], set())
            (members.add if data[0] == 10 else members.discard)(data[3])
            if self.automatic_last:
                self._keep_in_last_group(data[3])
            self.content = bytes((126,)) + bytes(9)
        elif data[:2] == bytes((8, 232)):
            # A test is pending until it is stopped.
            ecg, test = data[3], data[4]
            self.items[(223, ecg)] = bytes((0x08 | test if test else 0,))
        elif data[0] == 1 or (data[0] == 8 and data[1] in (219, 240, 241)):
            self.content = bytes((125,)) + bytes(9)

    def _keep_in_last_group(self, ecg: int) -> None:
        last = self.groups.setdefault(15, set())
        if any(ecg in m for g, m in self.groups.items() if g != 15):
            last.discard(ecg)
        else:
            last.add(ecg)

    def _lookup(self, output: int, kind: int, item: int) -> None:
        if kind in self.aligned:
            item = item & 0x80 | (item & 0x7F) // 7 * 7
        if kind in _LIST_KINDS:
            self.content = self._answer(kind, output, self.lists.get(kind, set()))
        elif kind == 246:
            self.content = bytes((246, output, *self.channel_status)) + bytes(6)
        elif kind == 247:
            self.content = bytes((247, 0)) + self.device_info + bytes(4)
        elif kind == 244:
            self.name = self.names.get(item, "").encode("cp1252").ljust(40, b"\0")
            self.content = bytes((244, output, item)) + self.name[:7]
        else:
            # A test result tells its converter.
            default = bytes((item,)) if kind == 224 else b""
            payload = self.items.get((kind, item), default)
            self.content = bytes((kind, output, item)) + payload.ljust(7, b"\0")

    async def write_property(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        count: int = 1,
        start_index: int = 1,
        verify: bool = True,
    ) -> bytes:
        assert (object_index, property_id, count, start_index, verify) == (
            self.object_index,
            201,
            len(data),
            1,
            False,
        )
        self.writes.append(data)
        if data in self.pausing:
            await self.pausing[data].wait()
        if data in self.cancelling:
            raise asyncio.CancelledError
        if data in self.failing:
            raise OSError("no confirmation")
        if data in self.refused:
            return b""
        self._respond(data)
        self._stale = list(self.stale.get(data, []))
        self.completed.append(data)
        return data

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        assert object_index == self.object_index
        if property_id != 201:
            return self.properties.get(property_id, b"")[:count]
        if start_index > 1:
            if start_index in self.missing_name_parts:
                return b""
            offset = 7 + start_index - 11
            return self.name[offset : offset + count]
        assert count == 10
        if self._stale:
            return self._stale.pop(0)
        content = self.content
        if content[0] in (125, 126):
            if self.busy_reads:
                self.busy_reads -= 1
            else:
                self.content = bytes((128,)) + content[1:]
        return content

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        raise AssertionError("no function property")
