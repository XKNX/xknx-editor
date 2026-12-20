"""ABB DALI gateways of the first generation: DG/S 1.1, DG/S 1.16.1 and DGN/S 1.16.1 with
emergency lighting.

The parameters of a request are written into the parameter property of the DALI object, then
its command byte into the command property. The gateway sets the command property to a value
above 126 once it has carried the request out, and its answer is read as nine elements of the
parameter property; with the command property's value in front, an answer has the layout of the
DG/S x.64 gateways. Levels and states of the groups come in segments of eight groups. The
emergency requests, the end of an identification and the resolution of conflicts are written
whole into the command property, as to the DG/S x.64 gateways.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.dali import (
    PROPERTY_ID,
    Capabilities,
    DaliDevice,
    Features,
    Gateway,
    OutputState,
    level_percent,
    read_group_names,
    read_property_byte,
)
from xknxeditor.vendor.ibus.model import Device, IbusError, Label, Product, Row, Value

PARAMETER_PROPERTY = 202
_ANSWER = 9
_ATTEMPTS = 3
_INTERVAL = 0.1
_ADDRESSING_TIMEOUT = 100.0
_ADDRESSING_INTERVAL = 1.0
_SEGMENT = 8
_DEVICE_CONFIGURATION = 219
_LAST_GROUP = 0x10
_AUTOMATIC_ADDRESSING = 220
_ECU_OBJECT, _ECU_PROPERTY = 0, 9

_SWAP = 1
_READ = 7
_COMMAND = 8
_DOUBLE = 9
_ON_OFF = 134
_CONFLICTS = 137
_LEVELS = 139
_CONFIGURATION = 140
_STATUSES = 141
_CHANNEL_VALUE, _DEVICE_VALUE, _GROUP_VALUE = 173, 133, 153
_SET_LEVEL = 190
_START_ADDRESSING = 241

_FUNCTION_STATES = {
    0: Label("Inactive"),
    1: Label("Standby"),
    2: Label("Active"),
    3: Label("Basis brightness"),
}


async def read_parameters(gateway: Gateway, request: bytes) -> bytes:
    """The answer to ``request`` in the parameter property."""
    data = await gateway.bus.read(
        gateway.object_index, PARAMETER_PROPERTY, count=_ANSWER
    )
    if len(data) != _ANSWER:
        raise gateway.failed(request, "answer")
    return data


async def wait(
    gateway: Gateway, request: bytes, verb: str, *, timeout: float | None = None
) -> int:
    """Wait until the gateway has carried a request out; its command property's value."""
    try:
        state = await gateway.bus.poll(
            gateway.object_index,
            PROPERTY_ID,
            count=1,
            attempts=_ATTEMPTS,
            interval=_INTERVAL if timeout is None else _ADDRESSING_INTERVAL,
            timeout=timeout,
        )
    except IbusError as exc:
        raise gateway.failed(request, verb) from exc
    return state[0]


async def exchange(gateway: Gateway, request: bytes) -> bytes:
    """Send a request, wait for it and return the command property's value and the
    answer."""
    await gateway.send(request)
    state = await wait(gateway, request, "answer")
    return bytes((state,)) + await read_parameters(gateway, request)


class LegacyGateway(Gateway):
    """One output of a gateway of the first generation."""

    addressing_timeout = _ADDRESSING_TIMEOUT

    async def send(self, request: bytes, *, size: int = 0) -> None:
        """The parameters, then the command byte; requests are not filled up."""
        await self.bus.write(self.object_index, PARAMETER_PROPERTY, request[1:])
        await self.bus.write(self.object_index, PROPERTY_ID, request[:1])

    async def ask(
        self,
        request: bytes,
        kind: int,
        group: int | None = None,
        *,
        item: int | None = None,
        window: int = 1,
        output: int | None = None,
    ) -> bytes:
        """The answer of a list or of a group's members, which tells its output and its
        group; the command property's value does not tell the kind."""
        answer = await exchange(self, request)
        answering = self.output if output is None else output
        if answer[1] & 7 != answering or (
            group is not None and answer[1] >> 4 != group
        ):
            raise self.failed(request, "answer")
        return answer

    async def execute(
        self,
        request: bytes,
        *,
        size: int = 0,
        timeout: float | None = None,
        attempts: int = _ATTEMPTS,
    ) -> None:
        await self.send(request)
        await wait(self, request, "finish", timeout=timeout)

    async def on_off(self) -> frozenset[int]:
        return await self.mask(_ON_OFF, _ON_OFF)

    async def conflicts(self) -> frozenset[int]:
        return await self.mask(_CONFLICTS, _CONFLICTS)

    async def select(
        self,
        number: int,
        *,
        group: bool = False,
        selected: int = 255,
        unselected: int = 0,
    ) -> None:
        """The output at ``unselected`` and the ECG or group at ``selected``: a group
        with one request, an ECG with two."""
        output = self.output
        if group:
            values = (_CHANNEL_VALUE, output, 0, unselected, _GROUP_VALUE, output)
            await self.send(bytes((_DOUBLE, *values, number, selected)))
            return
        await self.send(bytes((_COMMAND, _CHANNEL_VALUE, output, 0, unselected)))
        await self.send(bytes((_COMMAND, _DEVICE_VALUE, output, number, selected)))

    async def swap(self, source: int, target: int) -> None:
        await self.send(bytes((_SWAP, self.output, source, target)))

    async def start_addressing(self, timeout: float | None = None) -> None:
        await self.execute(
            bytes((_COMMAND, _START_ADDRESSING)) + bytes(8),
            timeout=self.addressing_timeout if timeout is None else timeout,
        )

    async def set_level(
        self, number: int, level: int, *, group: bool = False, switch: bool = False
    ) -> None:
        """The level of a group; these gateways set no single ECG."""
        await self.command(_SET_LEVEL, number, level, 0)


async def read_segment(gateway: Gateway, kind: int, segment: int) -> bytes:
    """The levels or states of eight groups from ``segment``, which the gateway answers
    without being waited for; the first byte tells the output and the segment."""
    request = bytes((_READ, gateway.output, kind, segment))
    await gateway.send(request)
    data = await read_parameters(gateway, request)
    if data[0] & 0xF != gateway.output:
        raise gateway.failed(request, "answer")
    return data


async def read_segments(gateway: Gateway, kind: int) -> dict[int, int]:
    values: dict[int, int] = {}
    for segment in range(0, gateway.group_count, _SEGMENT):
        data = await read_segment(gateway, kind, segment)
        # Levels give their first group in the high nibble, states only their segment.
        upper = _SEGMENT if data[0] & 0x80 else 0
        offset = data[0] >> 4 if kind == _LEVELS else upper
        values |= {offset + i: v for i, v in enumerate(data[1:])}
    return values


async def group_configurations(gateway: Gateway) -> dict[int, int]:
    """The configuration byte of each group from the application."""
    configs: dict[int, int] = {}
    for segment in range(0, gateway.group_count, _SEGMENT):
        # The answer tells neither output nor segment.
        answer = await exchange(
            gateway, bytes((_READ, gateway.output, _CONFIGURATION, segment))
        )
        configs |= {segment + i: v for i, v in enumerate(answer[2:])}
    return configs


def ecu_version(data: bytes) -> str | None:
    if len(data) < 4:
        return None
    return f"ECU{data[2]}.{data[3]} v{data[0]}.{data[1]}"


class LegacyDevice(DaliDevice):
    """A gateway of the first generation: its group names are kept in properties, its
    overview shows the groups only."""

    object_index = 5

    def __init__(self, product: Product, version: int, features: Features) -> None:
        super().__init__(
            product, version, Capabilities(modes=False, select_request=False), features
        )

    def gateway(self, bus: Bus, channel: int) -> Gateway:
        return LegacyGateway(
            bus,
            self.object_index,
            self.check_channel(channel),
            self.capabilities,
            groups=self.features.groups,
            lists=False,
        )

    async def addressing_active(self, gateway: Gateway) -> bool | None:
        if not self.features.addressing:
            return False
        value = await read_property_byte(gateway, _AUTOMATIC_ADDRESSING)
        return None if value is None else bool(value & 1)

    async def last_group(self, gateway: Gateway) -> bool | None:
        if not self.features.last_group:
            return False
        value = await read_property_byte(gateway, _DEVICE_CONFIGURATION)
        return None if value is None else bool(value & _LAST_GROUP)

    async def gateway_values(self, gateway: Gateway) -> dict[str, Value]:
        f = self.features
        ecu = await gateway.bus.read(_ECU_OBJECT, _ECU_PROPERTY, count=9)
        values: dict[str, Value] = {"ecu": ecu_version(ecu)}
        if f.addressing:
            values["automatic_addressing"] = await self.addressing_active(gateway)
        if f.last_group:
            values["automatic_group"] = await self.last_group(gateway)
        return values

    async def group_names(
        self, gateway: Gateway, groups: Iterable[int]
    ) -> dict[int, str]:
        return await read_group_names(gateway, groups)

    async def ecg_names(self, gateway: Gateway, state: OutputState) -> dict[int, str]:
        return {}

    def function_state(self, status: int) -> Value:
        return _FUNCTION_STATES[status & 3]

    async def overview_groups(self, gateway: Gateway, active: list[int]) -> list[Row]:
        configs = await group_configurations(gateway)
        levels = await read_segments(gateway, _LEVELS)
        statuses = await read_segments(gateway, _STATUSES)
        names = await self.group_names(gateway, active)
        return [
            Row(
                str(group),
                group + 1,
                {
                    "name": names.get(group),
                    "level": level_percent(levels.get(group)),
                    **self.overview_cells(configs.get(group), statuses.get(group)),
                },
            )
            for group in active
        ]


_GROUPS = Features(
    on_off=True,
    ecu=True,
    reset=True,
    addressing=True,
    last_group=True,
    overview=True,
    function_status=True,
    group_names=True,
)
_PRODUCTS = {
    0xA019: (
        Product("DG/S 1.1", ("A", "B")),
        Features(groups=0, on_off=True, conflicts=False, ecu=True),
    ),
    0xA057: (Product("DG/S 1.16.1"), replace(_GROUPS, overlapping=True)),
    0xA076: (
        Product("DGN/S 1.16.1"),
        replace(_GROUPS, emergency=True, emergency_level=True),
    ),
}


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The gateways of ABB and Busch-Jaeger; other manufacturers use the same application
    numbers for other devices."""
    known = _PRODUCTS.get(number)
    if known is None or manufacturer not in (ABB, BUSCH_JAEGER):
        return None
    product, features = known
    return LegacyDevice(product, version, features)


def examples() -> tuple[Device, ...]:
    """A device of each kind, for the labels and the tests."""
    versions = {0xA019: 0x11, 0xA057: 0x13, 0xA076: 0x11}
    return tuple(
        found
        for number, version in versions.items()
        if (found := device(ABB, number, version)) is not None
    )
