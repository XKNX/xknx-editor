"""ABB DALI gateways DG/S x.64.1.1 (Basic) and DG/S x.64.5.1 (Premium), and the DALI part of the
light controllers DLR/S 8.16.1M and DLR/A 4.8.1.1.

A request is written into a byte array property of the gateway's DALI object from element 1,
and the answer is read back as ten elements from element 1. An answer starts with its kind and
its output; a list of ECGs follows as a 64-bit mask with ECG 0 in the highest bit. ECGs and
groups are numbered from 0 in requests and from 1 on the pages; levels are shown and entered in
percent.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import (
    Action,
    Block,
    Choice,
    Column,
    Device,
    Edits,
    Field,
    IbusError,
    Label,
    Page,
    PageState,
    Param,
    ParamValue,
    Product,
    Report,
    ReportPart,
    Row,
    Table,
    Value,
    Values,
)

ECG_COUNT = 64
GROUP_COUNT = 16
PROPERTY_ID = 201

_ANSWER = 10
_ATTEMPTS = 15
_RESET_ALL_ATTEMPTS = 10
_ADDRESSING_TIMEOUT = 1000.0
_ADDRESSING_INTERVAL = 1.0
_ADDRESSING_PAUSE = 0.5
_RESOLVE_TIMEOUT = 1000.0
_RESOLVE_PAUSE = 1.5
# Levels, statuses and configurations come in packages of seven items.
_PACKAGE = 7
_CONVERTER_WINDOW = 4
# A name is read with its request and then from these elements (start, count).
_NAME_READS = ((11, 10), (21, 10), (31, 10), (41, 3))

# Requests and the kind of their answers.
_SWAP = 1
_USED, _USED_ANSWER = 2, 130
_LAMP_FAILURES, _LAMP_FAILURES_ANSWER = 3, 131
_ECG_FAILURES, _ECG_FAILURES_ANSWER = 4, 132
_MONITORED, _MONITORED_ANSWER = 5, 133
_ON_OFF, _ON_OFF_ANSWER = 6, 134
_READ = 7
_COMMAND = 8
_DOUBLE = 9
_ADD_TO_GROUP, _REMOVE_FROM_GROUP = 10, 11
_SELECT = 12
_DIMMING_MODE = 13
_SWITCH_MASK = 15
# Kinds read with request 7.
_GROUP_MEMBERSHIP = 135
_CONFLICTS = 137
_FRAMING_ERRORS = 138
_LEVELS = 139
_CONFIGURATION = 140
_STATUSES = 141
_ENABLED_GROUPS = 149
_EMERGENCY = 220
_EMERGENCY_LEVEL = 221
_EMERGENCY_CAPABILITIES = 222
_EMERGENCY_TEST_STATUS = 223
_EMERGENCY_TEST_RESULT = 224
_EMERGENCY_CONFIGURED = 227
_COLOUR_CONFIGURED = 228
_COLOUR_CAPABLE = 229
_COLOUR_CONFIGURATION = 230
_COLOUR_STATUS = 231
_DEVICE_TYPE = 236
_INDIVIDUAL = 237
_NAME = 244
_TIMERS = 245
_CHANNEL_STATUS = 246
_DEVICE_INFO = 247
# Commands (request 8) and the values of a double command (request 9).
_OPERATING_HOURS = 155
_CHANNEL_VALUE, _DEVICE_VALUE, _GROUP_VALUE = 173, 133, 153
_ADDITIONAL_FUNCTION = 180
_SET_COLOUR = 185
_SET_LEVEL = 190
_BURN_IN = 191
_CENTRAL_VALUE = 203
_MONITORING = 218
_RESOLVE_CONFLICTS = 219
_SET_EMERGENCY_LEVEL = 230
_EMERGENCY_TEST = 232
_RESET = 240
_START_ADDRESSING = 241
_CONFIGURATION_MODE, _SELECTION_MODE = 243, 244
_ACKNOWLEDGE = 245
_EVERY_ECG = 255
_RESET_ECG, _SAVE_VARIABLES, _IDENTIFY_CONVERTERS = 1, 2, 3
_COLOUR_TEMPERATURE, _RGB, _RGBW = 1, 4, 5
# Additional functions the overview cannot switch, and those the detail pages switch.
_NOTHING_TO_SWITCH = (0, 3)
_SLAVE, _STAIRCASE = 1, 4
_BASIS_CONFIGURED, _FORCED_CONFIGURED, _BURN_IN_CONFIGURED = 0x10, 0x20, 0x40
# An ECG that is an emergency converter only, unless it is switched maintained.
_EMERGENCY_ONLY_TYPES = 2
_SWITCHED_MAINTAINED = 4
# Group names of the DLR and the old gateways: one property per group.
GROUP_NAME_PROPERTY = 203
_GROUP_NAME_LENGTH = 40
AUTOMATIC_ADDRESSING_PROPERTY = 220


def output_name(output: int) -> str:
    return "AB"[output]


def ecg_name(ecg: int) -> str:
    return f"ECG {ecg + 1} (short address {ecg})"


def members(answer: bytes) -> frozenset[int]:
    """The ECGs of a list answer."""
    return frozenset(
        8 * index + bit
        for index, octet in enumerate(answer[2:_ANSWER])
        for bit in range(8)
        if octet & (0x80 >> bit)
    )


def switch_mask(ecgs: Iterable[int]) -> bytes:
    """The ECGs to switch on with request 15, ECG 0 in the lowest bit."""
    octets = bytearray(8)
    for ecg in ecgs:
        octets[ecg // 8] |= 1 << (ecg % 8)
    return bytes(octets)


def to_percent(value: int, full: int = 255) -> int:
    """A level in percent, rounded up and below 100 unless it is full."""
    if value == full:
        return 100
    return min(99, math.ceil(100 * value / full))


def from_percent(percent: int, full: int = 255) -> int:
    return math.floor(full * percent / 100)


def number_of(row: str | None, count: int, what: str) -> int:
    """The number of a row key, which is written without leading zeros."""
    if (
        row is None
        or not (row.isascii() and row.isdigit())
        or str(int(row)) != row
        or not 0 <= int(row) < count
    ):
        raise ValueError(f"Unknown {what}")
    return int(row)


def item_of(number: int, group: bool) -> int:
    """An ECG or a group (with the highest bit) in a request."""
    return number | (0x80 if group else 0)


def package_of(number: int) -> int:
    return number // _PACKAGE * _PACKAGE


def package_values(answer: bytes) -> dict[int, int]:
    """The values of a package answer by item: from its first item at byte 3."""
    offset = answer[2] & 0x7F
    return {offset + index: value for index, value in enumerate(answer[3:_ANSWER])}


def name_text(data: bytes) -> str:
    """A name up to its first zero byte, else without its outer spaces."""
    text = data.decode("cp1252", "replace")
    return text.split("\0", 1)[0] if "\0" in text else text.strip()


def property_text(data: bytes) -> str:
    """A name read from a property: without its zero bytes and outer spaces."""
    return data.replace(b"\0", b"").decode("cp1252", "replace").strip()


@dataclass(frozen=True)
class Capabilities:
    """What a gateway version can do."""

    # Selection (244) and configuration mode (243) around changes.
    modes: bool
    # Selects an ECG or group with request 12; before, with two channel/device values.
    select_request: bool


@dataclass(frozen=True)
class Features:
    """What the pages of a gateway show and offer."""

    groups: int = GROUP_COUNT
    channel_status: bool = False
    memory: bool = False
    on_off: bool = False
    conflicts: bool = True
    framing: bool = False
    # The lists of the application (ECGs controlled individually, groups used, emergency
    # converters configured) and the configuration of each ECG and group.
    configuration: bool = False
    # The overview shows the state of the additional function.
    function_status: bool = False
    emergency: bool = False
    rest_inhibit: bool = False
    immediate_battery: bool = False
    emergency_level: bool = False
    colour: bool = False
    device_types: bool = False
    unaddressed: bool = False
    type_conflict: bool = False
    reset: bool = False
    reset_all_at_once: bool = False
    addressing: bool = False
    clear_monitoring: bool = False
    single_monitoring: bool = False
    move_monitored: bool = True
    overlapping: bool = False
    acknowledge: bool = False
    broadcast: bool = False
    converter_identification: bool = False
    save_variables: bool = False
    binary_search: bool = False
    new_identification: bool = False
    dimming_mode: bool = False
    operating_hours: bool = False
    group_timers: bool = False
    burn_in: bool = False
    functions: bool = False
    overview: bool = False
    overview_ecgs: bool = False
    detail: bool = False
    report: bool = False
    group_names: bool = False
    ecu: bool = False
    # The gateway can keep the ECGs without a group in its last group (its configuration
    # says whether it does).
    last_group: bool = False


def covers(first: int, item: int, window: int) -> bool:
    """Whether an answer for ``window`` items from ``first`` has ``item``: ECGs and
    groups (with the highest bit) are told apart."""
    return (
        first & 0x80 == item & 0x80
        and first & 0x7F <= item & 0x7F < (first & 0x7F) + window
    )


class Gateway:
    """One output of a gateway. :meth:`send`, :meth:`ask` and :meth:`execute` carry the
    requests of the gateway's own operations; the ``_whole`` ones write a request in one
    piece, as the emergency requests, the end of an identification and the resolution of
    conflicts are written to every gateway."""

    addressing_timeout = _ADDRESSING_TIMEOUT

    def __init__(
        self,
        bus: Bus,
        object_index: int,
        output: int,
        capabilities: Capabilities,
        *,
        groups: int = GROUP_COUNT,
        lists: bool = True,
    ) -> None:
        self.bus = bus
        self.object_index = object_index
        self.output = output
        self.capabilities = capabilities
        self.group_count = groups
        # Reads the list of ECGs the parameters control individually (237).
        self.lists = lists

    async def write_whole(self, request: bytes, *, size: int = 0) -> None:
        """Write a request, filled up with zeros to ``size`` bytes."""
        await self.bus.write(self.object_index, PROPERTY_ID, request.ljust(size, b"\0"))

    async def send(self, request: bytes, *, size: int = 0) -> None:
        await self.write_whole(request, size=size)

    def failed(self, request: bytes, verb: str) -> IbusError:
        return IbusError(
            f"The DALI gateway did not {verb} request {request[0]} on output "
            f"{output_name(self.output)}"
        )

    async def ask_whole(
        self,
        request: bytes,
        kind: int,
        group: int | None = None,
        *,
        item: int | None = None,
        window: int = 1,
        output: int | None = None,
        device: int | None = None,
    ) -> bytes:
        """Write a request and return its answer of ``kind``: for ``group``, for ``item``
        (an answer for ``window`` items from the one in its third byte) or for ``device``
        (in its fourth byte)."""
        answering = self.output if output is None else output

        def accept(answer: bytes) -> bool:
            return (
                len(answer) == _ANSWER
                and answer[0] == kind
                and answer[1] & 7 == answering
                and (group is None or answer[1] >> 4 == group)
                and (item is None or covers(answer[2], item, window))
                and (device is None or answer[3] == device)
            )

        await self.write_whole(request)
        try:
            return await self.bus.poll(
                self.object_index,
                PROPERTY_ID,
                count=_ANSWER,
                accept=accept,
                attempts=_ATTEMPTS,
            )
        except IbusError as exc:
            raise self.failed(request, "answer") from exc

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
        """Send a request and return its answer (see :meth:`ask_whole`)."""
        return await self.ask_whole(
            request, kind, group, item=item, window=window, output=output
        )

    async def execute_whole(
        self,
        request: bytes,
        *,
        size: int = 0,
        timeout: float | None = None,
        attempts: int = _ATTEMPTS,
    ) -> None:
        """Write a request the gateway carries out and wait until it has: ``timeout``
        seconds, else a few attempts."""
        await self.write_whole(request, size=size)
        try:
            await self.bus.poll(
                self.object_index,
                PROPERTY_ID,
                count=_ANSWER,
                attempts=attempts,
                interval=None if timeout is None else _ADDRESSING_INTERVAL,
                timeout=timeout,
            )
        except IbusError as exc:
            raise self.failed(request, "finish") from exc

    async def execute(
        self,
        request: bytes,
        *,
        size: int = 0,
        timeout: float | None = None,
        attempts: int = _ATTEMPTS,
    ) -> None:
        await self.execute_whole(request, size=size, timeout=timeout, attempts=attempts)

    async def mask(self, request: int, kind: int) -> frozenset[int]:
        return members(await self.ask(bytes((request, self.output)), kind))

    async def read_list(self, kind: int, *, short: bool = False) -> frozenset[int]:
        """A list the gateway keeps as answer kind ``kind`` (request 7)."""
        request = bytes((_READ, self.output, kind)) + (b"" if short else b"\0")
        return members(await self.ask(request, kind))

    async def lookup(
        self, kind: int, item: int, *, check: bool = True, window: int = 1
    ) -> bytes:
        """The answer of request 7 for ``item``, which a checked answer covers."""
        return await self.ask(
            bytes((_READ, self.output, kind, item)),
            kind,
            item=item if check else None,
            window=window,
        )

    async def emergency_converters(self) -> frozenset[int]:
        return members(
            await self.ask_whole(bytes((_READ, self.output, _EMERGENCY)), _EMERGENCY)
        )

    async def converter_value(self, kind: int, ecg: int) -> int:
        """A value of an emergency converter, which comes with those of the next three."""
        answer = await self.ask_whole(
            bytes((_READ, self.output, kind, ecg)),
            kind,
            item=ecg,
            window=_CONVERTER_WINDOW,
        )
        return answer[3 + ecg - answer[2]]

    async def test_result(self, ecg: int) -> bytes:
        """The result of the last test of an emergency converter."""
        answer = await self.ask_whole(
            bytes((_READ, self.output, _EMERGENCY_TEST_RESULT, ecg)),
            _EMERGENCY_TEST_RESULT,
            device=ecg,
        )
        return answer[4:8]

    async def emergency_command(self, code: int, *args: int, size: int = 0) -> None:
        await self.write_whole(bytes((_COMMAND, code, self.output, *args)), size=size)

    async def on_off(self) -> frozenset[int]:
        return await self.mask(_ON_OFF, _ON_OFF_ANSWER)

    async def conflicts(self) -> frozenset[int]:
        return await self.read_list(_CONFLICTS, short=True)

    async def members_of(self, group: int) -> frozenset[int]:
        return members(
            await self.ask(
                bytes((_READ, self.output, _GROUP_MEMBERSHIP, 0, group)),
                _GROUP_MEMBERSHIP,
                group,
            )
        )

    async def groups(self) -> tuple[frozenset[int], ...]:
        return tuple(
            [await self.members_of(group) for group in range(self.group_count)]
        )

    async def command(self, code: int, *args: int, size: int = 0) -> None:
        """A command for the output (request 8)."""
        await self.send(bytes((_COMMAND, code, self.output, *args)), size=size)

    async def run_command(
        self, code: int, *args: int, attempts: int = _ATTEMPTS
    ) -> None:
        """A command the gateway carries out before it takes the next request."""
        await self.execute(
            bytes((_COMMAND, code, self.output, *args)), attempts=attempts
        )

    async def _mode(self, mode: int, active: bool) -> None:
        await self.command(mode, 0, int(active))

    async def enter(self, *, selection: bool = True) -> None:
        if selection:
            await self._mode(_SELECTION_MODE, True)
        await self._mode(_CONFIGURATION_MODE, True)

    async def _leave_modes(self, selection: bool) -> Exception | None:
        """Leave each mode also when leaving the one before fails or is cancelled; a
        cancellation is raised at the end, a failure returned."""
        failure: Exception | None = None
        cancelled: BaseException | None = None
        for mode in (_CONFIGURATION_MODE, _SELECTION_MODE)[: 2 if selection else 1]:
            try:
                await self._mode(mode, False)
            except Exception as exc:
                failure = failure or exc
            except BaseException as exc:
                cancelled = cancelled or exc
        if cancelled is not None:
            raise cancelled
        return failure

    async def leave(self, *, selection: bool = True, quiet: bool = False) -> None:
        """Leave the configuration mode and with ``selection`` the selection mode, the
        second also when leaving the first fails. A cancellation waits until both are
        left and is raised then; ``quiet`` keeps a failure from replacing the error being
        handled."""
        leaving = asyncio.ensure_future(self._leave_modes(selection))
        cancelled: asyncio.CancelledError | None = None
        while not leaving.done():
            try:
                await asyncio.shield(leaving)
            except asyncio.CancelledError as exc:
                cancelled = cancelled or exc
        failure = leaving.result()
        if cancelled is not None:
            raise cancelled
        if failure is not None and not quiet:
            raise failure

    @contextlib.asynccontextmanager
    async def configuration(self, *, selection: bool = True) -> AsyncGenerator[None]:
        """Changes are made in the gateway's configuration mode, those of the DALI page
        also in its selection mode, as long as its version has them."""
        if not self.capabilities.modes:
            yield
            return
        try:
            await self.enter(selection=selection)
            yield
        except BaseException:
            await self.leave(selection=selection, quiet=True)
            raise
        await self.leave(selection=selection)

    async def in_modes(self, request: bytes) -> None:
        """Send a request in the modes, which stay on until the identification ends."""
        if not self.capabilities.modes:
            await self.send(request)
            return
        try:
            await self.enter()
            await self.send(request)
        except BaseException:
            await self.leave(quiet=True)
            raise

    def select_request(
        self, number: int, *, group: bool = False, selected: int, unselected: int
    ) -> bytes:
        """Request 12, else two values: ``unselected`` for the output, ``selected`` for
        the ECG or group."""
        output = self.output
        if self.capabilities.select_request:
            return bytes((_SELECT, output, item_of(number, group)))
        target = _GROUP_VALUE if group else _DEVICE_VALUE
        return bytes(
            (_DOUBLE, _CHANNEL_VALUE, output, 0, unselected, target, output, number)
            + (selected,)
            + ((0,) if group else ())
        )

    async def select(
        self,
        number: int,
        *,
        group: bool = False,
        selected: int = 255,
        unselected: int = 0,
    ) -> None:
        await self.in_modes(
            self.select_request(
                number, group=group, selected=selected, unselected=unselected
            )
        )

    async def deselect(self, unselected: int = 0) -> None:
        await self.write_whole(bytes((_CHANNEL_VALUE, self.output, 0, unselected)))

    async def add(self, ecg: int, group: int) -> None:
        await self.execute(bytes((_ADD_TO_GROUP, self.output, 128, ecg, group)))

    async def remove(self, ecg: int, group: int) -> None:
        await self.execute(
            bytes((_REMOVE_FROM_GROUP, self.output, 128, ecg, group)), size=_ANSWER
        )

    async def swap(self, source: int, target: int) -> None:
        await self.execute(bytes((_SWAP, self.output, source, target)))

    async def start_addressing(self, timeout: float | None = None) -> None:
        await self.execute(
            bytes((_COMMAND, _START_ADDRESSING, self.output, 0, 0)),
            timeout=self.addressing_timeout if timeout is None else timeout,
        )

    async def set_level(
        self, number: int, level: int, *, group: bool = False, switch: bool = False
    ) -> None:
        await self.command(_SET_LEVEL, item_of(number, group), level, int(switch))

    async def identification(
        self, selected: int, unselected: int, mode: int, *, central: bool
    ) -> None:
        """How the gateway shows a selection; ``central`` also sets the value of the ECGs
        not selected."""
        await self.send(
            bytes((_DIMMING_MODE, selected, unselected, mode)), size=_ANSWER
        )
        if central:
            await self.send(
                bytes((_COMMAND, _CENTRAL_VALUE, 0, 0, unselected)), size=_ANSWER
            )

    async def resolve_conflicts(self, device_values: bool) -> None:
        await self.bus.sleep(_RESOLVE_PAUSE)
        await self.execute_whole(
            bytes((_COMMAND, _RESOLVE_CONFLICTS, self.output, 0, int(device_values))),
            timeout=_RESOLVE_TIMEOUT,
        )
        await self.bus.sleep(_RESOLVE_PAUSE)


@dataclass(frozen=True)
class OutputState:
    """The ECGs of one output as the gateway knows them, and the members of its groups."""

    output: int
    ecgs: frozenset[int]
    monitored: frozenset[int]
    lamp_failures: frozenset[int]
    ecg_failures: frozenset[int]
    groups: tuple[frozenset[int], ...]
    # ECGs the parameters control individually: they join no group.
    individual: frozenset[int] = frozenset()

    @property
    def known(self) -> frozenset[int]:
        """The ECGs present, monitored or failed."""
        return self.ecgs | self.monitored | self.lamp_failures | self.ecg_failures

    def group_of(self, ecg: int) -> int | None:
        """The group ``ecg`` is in (the lowest, should it be in several), else None."""
        return next(
            (g for g, members in enumerate(self.groups) if ecg in members), None
        )

    def groups_of(self, ecg: int) -> list[int]:
        return [g for g, members in enumerate(self.groups) if ecg in members]

    def exists(self, ecg: int) -> bool:
        """An ECG with an address on the bus: present, or present with a failed lamp."""
        return ecg in self.lamp_failures or (
            ecg in self.ecgs and ecg not in self.ecg_failures
        )


async def read_output(gateway: Gateway) -> OutputState:
    """Read the ECGs of the output, their failures and the members of every group."""
    ecgs, monitored, lamps, failures = [
        await gateway.mask(request, kind)
        for request, kind in (
            (_USED, _USED_ANSWER),
            (_MONITORED, _MONITORED_ANSWER),
            (_LAMP_FAILURES, _LAMP_FAILURES_ANSWER),
            (_ECG_FAILURES, _ECG_FAILURES_ANSWER),
        )
    ]
    individual = (
        await gateway.read_list(_INDIVIDUAL) if gateway.lists else frozenset[int]()
    )
    return OutputState(
        gateway.output,
        ecgs,
        monitored,
        lamps,
        failures,
        await gateway.groups(),
        individual,
    )


async def assign(
    gateway: Gateway, groups: Mapping[int, int | None], *, last_group: bool = False
) -> OutputState:
    """Put each ECG of ``groups`` into its group (None: into no group), out of any other
    group, and return the output as the gateway has it then. An ECG the parameters control
    individually can only leave its groups. With ``last_group`` the gateway keeps the ECGs
    without a group in its last group: it cannot be chosen, and the gateway takes ECGs in
    and out of it itself."""
    last = gateway.group_count - 1
    for ecg, group in groups.items():
        if type(ecg) is not int or not 0 <= ecg < ECG_COUNT:
            raise ValueError(f"ECG must be between 0 and {ECG_COUNT - 1}")
        if group is not None and (type(group) is not int or not 0 <= group <= last):
            raise ValueError(f"Group must be between 0 and {last}")
        if last_group and group == last:
            raise ValueError(f"Group {last + 1} takes the ECGs without a group")

    def kept(group: int | None) -> set[int]:
        groups = {last} if last_group else set[int]()
        return groups if group is None else groups | {group}

    output = gateway.output
    async with gateway.configuration():
        state = await read_output(gateway)
        missing = sorted(set(groups) - state.ecgs)
        if missing:
            raise IbusError(
                f"{ecg_name(missing[0])} is not on output {output_name(output)}"
            )
        individual = sorted(
            ecg
            for ecg, group in groups.items()
            if group is not None
            and ecg in state.individual
            and ecg not in state.groups[group]
        )
        if individual:
            raise IbusError(
                f"{ecg_name(individual[0])} is controlled individually and joins no group"
            )
        for ecg, group in groups.items():
            for old, current in enumerate(state.groups):
                if ecg in current and old not in kept(group):
                    await gateway.remove(ecg, old)
            if group is not None and ecg not in state.groups[group]:
                await gateway.add(ecg, group)
        result = await read_output(gateway)
    # The gateway may not have changed its last group yet.
    wrong = [
        ecg
        for ecg, group in groups.items()
        if not set(result.groups_of(ecg)) <= kept(group)
        or (group is not None and group not in result.groups_of(ecg))
    ]
    if wrong:
        raise IbusError(
            f"The DALI gateway did not take the group of {ecg_name(wrong[0])}"
        )
    return result


async def identify(
    gateway: Gateway,
    number: int,
    *,
    group: bool = False,
    selected: int = 255,
    unselected: int = 0,
) -> None:
    """Select an ECG or a group so it can be found, in the gateway's modes, which stay
    on until the identification ends; a gateway without request 12 is given the levels
    of the selection and of the other ECGs."""
    if type(number) is not int or not 0 <= number < (
        gateway.group_count if group else ECG_COUNT
    ):
        raise ValueError("Invalid ECG or group")
    await gateway.select(number, group=group, selected=selected, unselected=unselected)


async def end_identification(gateway: Gateway, unselected: int = 0) -> None:
    """End a selection; the ECGs of the output get the level ``unselected``."""
    try:
        await gateway.deselect(unselected)
    except BaseException:
        if gateway.capabilities.modes:
            await gateway.leave(quiet=True)
        raise
    if gateway.capabilities.modes:
        await gateway.leave()


async def start_addressing(
    gateway: Gateway, *, timeout: float | None = None
) -> OutputState:
    """Let the gateway address the DALI devices of the output again, which can take
    minutes, and return the output as it is then."""
    async with gateway.configuration():
        await gateway.bus.sleep(_ADDRESSING_PAUSE)
        await gateway.start_addressing(timeout)
        return await read_output(gateway)


def next_search_range(first: int, last: int, lamp_on: bool) -> tuple[int, int]:
    """The range of the next search step after ``first`` to ``last`` (from 0): the first
    half of the range when a lamp was on in it, else the first half of the range after
    it; from a single ECG the ECG found. A range of the search starts at a multiple of
    twice its size."""
    size = last - first + 1
    if not 1 <= size <= ECG_COUNT // 2 or size & (size - 1) or first % (2 * size):
        raise ValueError("Not a range of the search")
    start = first if lamp_on else last + 1
    return start, start + max(1, size // 2) - 1


async def read_group_names(gateway: Gateway, groups: Iterable[int]) -> dict[int, str]:
    """Group names of the gateways that keep each in a property of its own."""
    names: dict[int, str] = {}
    for group in groups:
        text = property_text(
            await gateway.bus.read(
                gateway.object_index,
                GROUP_NAME_PROPERTY + group,
                count=_GROUP_NAME_LENGTH,
            )
        )
        if text:
            names[group] = text
    return names


async def read_property_byte(gateway: Gateway, property_id: int) -> int | None:
    data = await gateway.bus.read(gateway.object_index, property_id)
    return data[0] if data else None


# Texts of the pages.
_FUNCTIONS = {
    0: Label("None"),
    1: Label("Slave"),
    2: Label("Sequence"),
    3: Label("Light controller"),
    4: Label("Staircase"),
}
_FUNCTION_STATES = {0: Label("Inactive"), 2: Label("Standby"), 3: Label("Active")}
_TEST_TYPES = {
    1: Label("Function test"),
    2: Label("Partial duration test"),
    3: Label("Duration test"),
    4: Label("Battery test"),
}
_TEST_STATES = {
    0: Label("Idle"),
    1: Label("Pending"),
    2: Label("Running"),
    3: Label("Interrupted"),
}
_PASSED, _NOT_PASSED = Label("Passed"), Label("Not passed")
_COLOUR_TYPES = {
    0: Label("No colour"),
    1: Label("Colour temperature"),
    2: Label("XY coordinates"),
    3: Label("Primary colours"),
    4: Label("RGB"),
    5: Label("RGBW"),
}
_COLOUR_FUNCTIONS = {0: Label("None"), 1: Label("Dim to warm"), 2: Label("Circadian")}
_INDIVIDUAL_IN_GROUP = Label("Controlled individually but in a group")
_GROUP_WITHOUT_GROUP = Label("Controlled by group but in no group")
_EMERGENCY_MISSING = Label("Configured as emergency converter but not found")
_COLOUR_MISSING = Label("Colour control configured but not supported")
_COLOUR_UNCONFIGURED = Label("Colour control supported but not configured")
_NOT_ON_OUTPUT = Label("The ECG is not on the output")
_EMPTY_GROUP = Label("The group has no ECGs")
_EMERGENCY_ONLY = Label("An emergency converter: its values are on the emergency page")
_SEVERAL_GROUPS = Label("Some ECGs are in more than one group")
_OUTPUTS = (Label("Output A"), Label("Output B"))

_NO_GROUP = 0
_GROUP_CHOICES = (
    Choice(_NO_GROUP, "No group"),
    *(Choice(n + 1, f"Group {n + 1}") for n in range(GROUP_COUNT)),
)
_ECG_PARAM = Param("ecg", "ECG", minimum=1, maximum=ECG_COUNT, default=1)
_TARGET_PARAM = Param("target", "With ECG", minimum=1, maximum=ECG_COUNT, default=1)
_LEVEL_PARAM = Param("level", "Brightness", maximum=100, default=100, unit="%")
_VALUE_PARAM = Param("level", "Brightness Value", maximum=255, default=255)
_LEVEL_CHOICES = tuple(
    Choice(raw, f"{percent} %")
    for raw, percent in (
        (0, 0),
        (3, 1),
        (13, 5),
        (26, 10),
        (52, 20),
        (102, 40),
        (153, 60),
        (204, 80),
        (255, 100),
    )
)
_NO_CHANGE = 253
_SELECTED_PERCENT = Param(
    "selected", "Brightness Selected", maximum=100, default=100, unit="%"
)
_UNSELECTED_PERCENT = Param(
    "unselected", "Brightness Not Selected", maximum=100, unit="%"
)
_SELECTED_LEVEL = Param(
    "selected", "Brightness Selected", "choice", choices=_LEVEL_CHOICES, default=255
)
_UNSELECTED_LEVEL = Param(
    "unselected",
    "Brightness Not Selected",
    "choice",
    choices=(*_LEVEL_CHOICES, Choice(_NO_CHANGE, "No change")),
)
_SWITCHING, _DIMMING, _BLINKING = 0, 1, 2
_MODES = (
    Choice(_SWITCHING, "Switching"),
    Choice(_DIMMING, "Dimming"),
    Choice(_BLINKING, "Blinking"),
)
_NEW_FADE_TIMES = (
    Choice(0, "0 s"),
    Choice(2, "1 s"),
    Choice(4, "2 s"),
    Choice(6, "4 s"),
)
_FADE_TIMES = tuple(
    Choice(key + 1, f"{seconds} s")
    for key, seconds in enumerate(
        (
            0.7,
            1.0,
            1.4,
            2.0,
            2.8,
            4.0,
            5.7,
            8.0,
            11.7,
            16.0,
            22.6,
            32.0,
            45.3,
            64.0,
            90.5,
        )
    )
)
_FLASH_PERIODS = tuple(
    Choice(key, f"{seconds} s") for key, seconds in enumerate((1, 2, 4, 8))
)
_CONVERTERS = (Choice(0, "By identification"), Choice(1, "By function test"))
_FUNCTION_TEST, _PARTIAL_TEST, _DURATION_TEST, _BATTERY_TEST = 1, 2, 3, 4
_TESTS = (
    Choice(_FUNCTION_TEST, "Function test"),
    Choice(_DURATION_TEST, "Duration test"),
    Choice(_PARTIAL_TEST, "Partial duration test"),
    Choice(_BATTERY_TEST, "Battery test"),
)
_STOP_TEST = 0
# Test states in which a test can be started: idle and interrupted.
_TEST_STARTABLE = (0, 3)

_START_ADDRESSING_ACTION = Action(
    "start_addressing",
    "Start New Addressing",
    confirm=(
        "The gateway gives each DALI device of the output without an address the "
        "first free one and separates devices with the same address. It does so "
        "only while automatic DALI addressing is off in the parameters, and it can "
        "take up to 5 minutes. Continue?"
    ),
    renumbers=True,
)
_ASSIGN = Action(
    "assign",
    "Write Groups",
    confirm=(
        "Write the group assignment into the DALI gateway? An ECG given another group "
        "leaves the group it is in."
    ),
)
_LAST_GROUP_ERROR = "Group {group} takes the ECGs without a group"


def group_param(count: int) -> Param:
    return Param("group", "Group", "choice", choices=_GROUP_CHOICES[1 : count + 1])


def _switch_actions(suffix: str, functions: bool) -> tuple[Action, ...]:
    """Switching an ECG or group of the overview."""
    return (
        Action(f"switch_on_{suffix}", "Switch On"),
        Action(f"switch_off_{suffix}", "Switch Off"),
        Action(f"set_{suffix}_level", "Set Brightness", (_LEVEL_PARAM,)),
        *(
            (
                Action(f"activate_{suffix}_function", "Activate Function"),
                Action(f"deactivate_{suffix}_function", "Deactivate Function"),
            )
            if functions
            else ()
        ),
    )


def level_percent(value: int | None) -> int | None:
    return None if value is None else to_percent(value)


def battery_percent(value: int) -> float | None:
    if value == 255:
        return None
    if value == 0:
        return 0.0
    return round(0.39367588932806324 * value + 0.006324110671936759, 1)


def members_text(ecgs: Iterable[int]) -> str:
    return ", ".join(str(ecg + 1) for ecg in sorted(ecgs))


def device_type_text(types: int) -> str:
    return ", ".join(f"DALI DT{bit}" for bit in range(14) if types >> bit & 1)


def search_page(end: Action) -> Page:
    return Page(
        "binary_search",
        "Binary Search",
        (
            Values(
                "search",
                "Search",
                (
                    Field("first", "First ECG"),
                    Field("last", "Last ECG"),
                    Field("found", "Found ECG"),
                ),
            ),
        ),
        (
            Action("start_search", "Start Search"),
            Action(
                "search_step",
                "Next Step",
                (
                    Param(
                        "first", "First ECG", minimum=1, maximum=ECG_COUNT, default=1
                    ),
                    Param("last", "Last ECG", minimum=1, maximum=ECG_COUNT, default=32),
                    Param("lamp_on", "A Lamp Was On", "bool"),
                ),
            ),
            end,
        ),
    )


@dataclass(frozen=True)
class Call:
    """An action as the device runs it."""

    page: str
    action: str
    args: Mapping[str, ParamValue]
    row: str | None = None
    edits: Edits = field(default_factory=dict[str, Mapping[str, ParamValue]])
    item: ParamValue | None = None


Handler = Callable[["Gateway", Call], Awaitable["PageState | Report | None"]]


@dataclass(frozen=True)
class DaliLists:
    """What the DALI page shows besides the output state."""

    on: frozenset[int] = frozenset()
    conflicts: frozenset[int] = frozenset()
    framing: frozenset[int] = frozenset()
    emergency: frozenset[int] = frozenset()
    emergency_configured: frozenset[int] = frozenset()
    colour_configured: frozenset[int] = frozenset()
    colour_capable: frozenset[int] = frozenset()
    names: Mapping[int, str] = field(default_factory=dict[int, str])


def mismatches(state: OutputState, lists: DaliLists, ecg: int) -> dict[str, Value]:
    """What the configuration of an ECG and the gateway's findings disagree on: its group
    assignment, and an emergency converter configured but not found (the configuration
    tells only the converters configured)."""
    in_group, individual = bool(state.groups_of(ecg)), ecg in state.individual
    assignment: Label | None = None
    if in_group and individual:
        assignment = _INDIVIDUAL_IN_GROUP
    elif not in_group and not individual:
        assignment = _GROUP_WITHOUT_GROUP
    missing = ecg in lists.emergency_configured and ecg not in lists.emergency
    return {
        "assignment_warning": assignment,
        "emergency_warning": _EMERGENCY_MISSING if missing else None,
    }


_DALI_COMMANDS = {
    "acknowledge_faults": (_ACKNOWLEDGE, 0, 1),
    "broadcast_on": (_CHANNEL_VALUE, 0, 255),
    "broadcast_off": (_CHANNEL_VALUE, 0, 0),
    "identify_converters": (_RESET, _EVERY_ECG, _IDENTIFY_CONVERTERS),
    "save_variables": (_RESET, _EVERY_ECG, _SAVE_VARIABLES),
}


class DaliDevice(Device):
    """The DALI part of a gateway: its pages follow its :class:`Features`. A subclass adds
    pages by extending :meth:`pages`, :meth:`read` and :meth:`run` and passing the pages
    it does not know on to this class."""

    object_index = 7

    def __init__(
        self,
        product: Product,
        version: int,
        capabilities: Capabilities,
        features: Features,
    ) -> None:
        super().__init__(product, version)
        self.capabilities = capabilities
        self.features = features
        self._pages = self._build_pages()
        self._handlers = self._build_handlers()

    # Pages.

    def pages(self) -> tuple[Page, ...]:
        return self._pages

    def _build_pages(self) -> tuple[Page, ...]:
        f = self.features
        pages = [self._dali_page(), self._general_page()]
        if f.binary_search:
            pages.append(search_page(self._end_action()))
        if f.overview:
            pages.append(self._overview_page())
        if f.detail:
            pages.extend(self._detail_pages())
        if f.emergency:
            pages.append(self._emergency_page())
        if f.report:
            pages.append(self._report_page())
        return tuple(pages)

    def _general_page(self) -> Page:
        f = self.features
        output = [
            Field("ecgs", "DALI Devices"),
            Field("lamp_failures", "Lamp Failures"),
            Field("ecg_failures", "ECG Failures"),
            Field("monitored", "Monitored"),
        ]
        if f.conflicts:
            output.append(Field("conflict", "Conflict"))
        status: list[Field] = []
        if f.ecu:
            status.append(Field("ecu", "ECU Version"))
        if f.addressing or f.channel_status:
            status.append(Field("automatic_addressing", "Automatic Addressing"))
        if f.last_group or f.channel_status:
            status.append(
                Field("automatic_group", "Automatic Assignment to Last Group")
            )
        if f.channel_status:
            output.append(Field("dali_fault", "DALI Fault"))
            status += [
                Field("test_button_locked", "Test Button Locked"),
                Field("manual_operation", "Manual Operation"),
                Field("supply_failure", "Supply Voltage Failure"),
                Field("more_than_64", "More Than 64 ECGs"),
                Field("burn_in", "Burn-In Running"),
                Field("standby_shutdown", "Standby Shutdown"),
                Field("faults_to_acknowledge", "Faults to Acknowledge"),
            ]
            if f.unaddressed:
                status.append(Field("unaddressed", "ECG Without Short Address"))
            if f.type_conflict:
                status.append(Field("type_conflict", "Device Type Conflict"))
        if f.memory:
            status += [
                Field("memory_used", "Memory Used", "%"),
                Field("out_of_memory", "Out of Memory"),
            ]
        blocks: list[Block] = [Values("output", "Output", tuple(output))]
        if status:
            blocks.append(Values("gateway", "Gateway", tuple(status)))
        if f.new_identification:
            params = (
                Param("mode", "Mode", "choice", choices=(_MODES[0], _MODES[2])),
                Param("fade_time", "Fade Time", "choice", choices=_NEW_FADE_TIMES),
                Param(
                    "flash_period", "Flashing Period", "choice", choices=_FLASH_PERIODS
                ),
                _SELECTED_LEVEL,
                _UNSELECTED_LEVEL,
                Param(
                    "converters", "Emergency Converters", "choice", choices=_CONVERTERS
                ),
            )
        else:
            params = (
                Param(
                    "mode",
                    "Mode",
                    "choice",
                    choices=_MODES if f.dimming_mode else _MODES[:1],
                ),
                Param("fade_time", "Fade Time", "choice", choices=_FADE_TIMES),
                Param(
                    "flash_period", "Flashing Period", "choice", choices=_FLASH_PERIODS
                ),
                _SELECTED_PERCENT,
                _UNSELECTED_PERCENT,
            )
        actions = [
            Action(
                "set_identification",
                "Set Identification Behaviour",
                params,
                confirm=(
                    "Blinking can damage some lamps. Set how the gateway shows an "
                    "identified ECG or group?"
                ),
            )
        ]
        if f.report:
            actions.append(Action("save_report", "Save Report…", changes=False))
        return Page("general", "General", tuple(blocks), tuple(actions))

    def _selection_params(self) -> tuple[Param, ...]:
        """The levels an identification without request 12 sends with the selection."""
        if self.capabilities.select_request:
            return ()
        return (_SELECTED_PERCENT, _UNSELECTED_PERCENT)

    def _end_action(self) -> Action:
        unselected = (
            _UNSELECTED_LEVEL
            if self.features.new_identification
            else _UNSELECTED_PERCENT
        )
        return Action("end_identification", "End Identification", (unselected,))

    def _dali_page(self) -> Page:
        f = self.features
        columns: list[Column] = []
        ecg_actions = [
            Action("identify_ecg", "Identify", self._selection_params()),
            Action(
                "swap",
                "Swap Address",
                (_TARGET_PARAM,),
                confirm=(
                    "The ECG gets the chosen address. An ECG that has this address "
                    "already gets the old address of the selected one. Swap the "
                    "addresses?"
                ),
                renumbers=True,
            ),
        ]
        apply: Action | None = None
        if f.groups and f.overlapping:
            choosable = group_param(f.groups)
            columns.append(Column("groups", "Groups"))
            ecg_actions += [
                Action("add_to_group", "Add to Group", (choosable,)),
                Action("remove_from_group", "Remove from Group", (choosable,)),
            ]
        elif f.groups:
            columns.append(
                Column(
                    "group",
                    "Group",
                    edit=Param(
                        "group",
                        "Group",
                        "choice",
                        choices=_GROUP_CHOICES[: f.groups + 1],
                    ),
                )
            )
            apply = _ASSIGN
        columns.append(Column("present", "Present"))
        if f.on_off:
            columns.append(Column("on", "On"))
        columns += [
            Column("lamp_failure", "Lamp Failure"),
            Column("ecg_failure", "ECG Failure"),
            Column("monitored", "Monitored"),
        ]
        if f.conflicts:
            columns.append(Column("conflict", "Conflict"))
        if f.framing:
            columns.append(Column("framing_errors", "Framing Errors"))
        if f.emergency:
            columns.append(Column("emergency", "Emergency"))
        if f.colour:
            columns.append(Column("colour", "Colour Control"))
        if f.configuration:
            columns += [
                Column("individual", "Individual Control"),
                Column("assignment_warning", "Group Warning"),
                Column("emergency_warning", "Emergency Warning"),
            ]
            if f.colour:
                columns.append(Column("colour_warning", "Colour Warning"))
        if f.groups:
            ecg_actions.append(
                Action(
                    "clear_ecg",
                    "Remove from Groups",
                    confirm="Remove the ECG from all its groups?",
                )
            )
        if f.reset:
            ecg_actions.append(
                Action("reset_ecg", "Reset", confirm="Reset the DALI device?")
            )
        if f.single_monitoring:
            ecg_actions += [
                Action("monitor_ecg", "Monitor"),
                Action("stop_monitoring_ecg", "Stop Monitoring"),
            ]
        blocks: list[Block] = [
            Table("ecgs", "ECGs", tuple(columns), tuple(ecg_actions), apply)
        ]
        actions: list[Action] = []
        if f.groups:
            group_actions = [
                Action(
                    "clear_group",
                    "Remove All ECGs",
                    confirm="Remove every ECG from the group?",
                )
            ]
            if f.reset:
                group_actions.append(
                    Action(
                        "reset_group",
                        "Reset ECGs",
                        confirm="Reset every DALI device of the group?",
                    )
                )
            names = (Column("name", "Name"),) if f.group_names else ()
            blocks.append(
                Table(
                    "groups",
                    "Groups",
                    (*names, Column("members", "ECGs")),
                    tuple(group_actions),
                )
            )
            actions.append(
                Action(
                    "identify_group",
                    "Identify Group",
                    (group_param(f.groups), *self._selection_params()),
                )
            )
        actions.append(self._end_action())
        if f.addressing:
            actions.append(_START_ADDRESSING_ACTION)
        actions.append(
            Action(
                "detect",
                "Detect ECGs",
                confirm=(
                    "The gateway monitors the DALI devices it finds now and reports a "
                    "missing one as ECG failure. Continue?"
                ),
            )
        )
        if f.clear_monitoring:
            actions.append(
                Action(
                    "clear_monitoring",
                    "Clear Monitoring",
                    confirm="The gateway stops monitoring the DALI devices. Continue?",
                )
            )
        if f.conflicts:
            actions += [
                Action(
                    "use_gateway_values",
                    "Use Gateway Values",
                    confirm=(
                        "The group assignment of the gateway is written into the DALI "
                        "devices with conflicts. Continue?"
                    ),
                ),
                Action(
                    "use_device_values",
                    "Use DALI Device Values",
                    confirm=(
                        "The gateway takes the group assignment of the DALI devices "
                        "with conflicts. Continue?"
                    ),
                ),
            ]
        if f.groups:
            actions.append(
                Action(
                    "clear_all",
                    "Remove All ECGs from Groups",
                    confirm="Remove every ECG from every group of the output?",
                )
            )
        if f.reset:
            actions.append(
                Action(
                    "reset_all",
                    "Reset All ECGs",
                    confirm="Reset every DALI device of the output?",
                )
            )
        if f.acknowledge:
            actions.append(Action("acknowledge_faults", "Acknowledge Faults"))
        if f.broadcast:
            actions += [
                Action("broadcast_on", "Broadcast On"),
                Action("broadcast_off", "Broadcast Off"),
            ]
        if f.converter_identification:
            actions.append(
                Action("identify_converters", "Identify Emergency Converters")
            )
        if f.save_variables:
            actions.append(Action("save_variables", "Save Persistent Variables"))
        return Page("dali", "DALI", tuple(blocks), tuple(actions))

    def _overview_page(self) -> Page:
        f = self.features
        common = [Column("level", "Brightness", "%"), Column("function", "Function")]
        if f.function_status:
            common.append(Column("function_status", "Function Status"))
        if f.burn_in:
            common += [
                Column("forced", "Forced Operation"),
                Column("burn_in", "Burn-In"),
            ]
        names = (Column("name", "Name"),) if f.group_names else ()
        blocks: list[Block] = [
            Table(
                "groups",
                "Groups",
                (*names, *common),
                _switch_actions("group", f.functions),
            )
        ]
        if f.overview_ecgs:
            extra: list[Column] = []
            if f.device_types:
                extra.append(Column("device_type", "Device Type"))
            if f.emergency:
                extra.append(Column("emergency", "Emergency"))
            blocks.append(
                Table(
                    "ecgs",
                    "ECGs",
                    (
                        Column("name", "Name"),
                        Column("group", "Group"),
                        *common,
                        *extra,
                    ),
                    _switch_actions("ecg", f.functions),
                )
            )
        return Page("overview", "Overview", tuple(blocks))

    def _detail_pages(self) -> tuple[Page, ...]:
        f = self.features
        state = [
            Field("present", "Present"),
            Field("on", "On"),
            Field("level", "Brightness", "%"),
            Field("level_value", "Brightness Value"),
            Field("lamp_failure", "Lamp Failure"),
            Field("ecg_failure", "ECG Failure"),
            Field("function", "Function"),
            Field("function_status", "Function Status"),
            Field("basis_brightness", "Basis Brightness"),
            Field("forced", "Forced Operation"),
        ]
        timers: list[Field] = []
        if f.burn_in:
            timers += [
                Field("burn_in_configured", "Burn-In Configured"),
                Field("burn_in", "Burn-In"),
                Field("burn_in_left", "Burn-In Time Left", "h"),
            ]
        if f.operating_hours:
            timers.append(Field("operating_hours", "Operating Hours", "h"))
        colour: tuple[Block, ...] = ()
        actions = [
            Action("switch_on", "Switch On"),
            Action("switch_off", "Switch Off"),
            Action("set_level", "Set Brightness", (_VALUE_PARAM,)),
            Action("activate_function", "Activate Function"),
            Action("deactivate_function", "Deactivate Function"),
        ]
        if f.colour:
            colour = (
                Values(
                    "colour",
                    "Colour",
                    (
                        Field("colour_configured", "Colour Control Configured"),
                        Field("colour_capable", "Colour Control Supported"),
                        Field("colour_type", "Colour Type"),
                        Field("colour_function", "Colour Function"),
                        Field("colour_function_active", "Colour Function Active"),
                        Field("colour_temperature", "Colour Temperature", "K"),
                        Field("coolest", "Coolest Colour Temperature", "K"),
                        Field("warmest", "Warmest Colour Temperature", "K"),
                        Field("rgb", "RGB"),
                        Field("temperature_capable", "Colour Temperature Supported"),
                        Field("xy_capable", "XY Coordinates Supported"),
                        Field("rgbw_channels", "RGBW Channels"),
                    ),
                ),
            )
            actions += [
                Action(
                    "set_colour_temperature",
                    "Set Colour Temperature",
                    (
                        Param(
                            "temperature",
                            "Colour Temperature",
                            minimum=1,
                            maximum=65535,
                            default=4000,
                            unit="K",
                        ),
                    ),
                ),
                Action(
                    "set_colour",
                    "Set Colour",
                    (
                        Param("red", "Red"),
                        Param("green", "Green"),
                        Param("blue", "Blue"),
                        Param("white", "White", maximum=100, unit="%"),
                    ),
                ),
            ]

        def page(key: str, title: str, item: Param, with_timers: bool) -> Page:
            timer_actions: list[Action] = []
            if with_timers and f.burn_in:
                timer_actions += [
                    Action("start_burn_in", "Start Burn-In"),
                    Action("stop_burn_in", "Stop Burn-In"),
                ]
            if with_timers and f.operating_hours:
                timer_actions.append(
                    Action(
                        "set_operating_hours",
                        "Set Operating Hours",
                        (Param("hours", "Operating Hours", maximum=65535, unit="h"),),
                    )
                )
            fields = [*state, *(timers if with_timers else ())]
            if key == "ecg_detail" and f.device_types:
                fields.append(Field("device_type", "Device Type"))
            return Page(
                key,
                title,
                (Values("state", "State", tuple(fields)), *colour),
                (*actions, *timer_actions),
                item,
            )

        return (
            page("ecg_detail", "ECG Detail", _ECG_PARAM, True),
            page("group_detail", "Group Detail", group_param(f.groups), f.group_timers),
        )

    def _emergency_page(self) -> Page:
        f = self.features
        columns = [
            Column("lamp_failure", "Lamp Failure"),
            Column("level", "Emergency Level", "%"),
            Column("test", "Last Test"),
            Column("test_status", "Test Status"),
            Column("manual", "Started Manually"),
        ]
        if f.rest_inhibit:
            columns += [Column("rest", "Rest Mode"), Column("inhibit", "Inhibit Mode")]
        columns += [
            Column("automatic_test", "Automatic Test"),
            Column("result", "Result"),
            Column("timeout", "Timeout"),
            Column("converter_failure", "Converter Failure"),
            Column("battery", "Battery", "%"),
        ]
        tests = _TESTS[:3] if f.immediate_battery else _TESTS
        actions = [
            Action(
                "start_test",
                "Start Test",
                (Param("test", "Test", "choice", choices=tests),),
            ),
            Action("stop_test", "Stop Test"),
        ]
        if f.emergency_level:
            actions.append(
                Action(
                    "set_emergency_level",
                    "Set Emergency Level",
                    (Param("level", "Emergency Level", maximum=100, unit="%"),),
                )
            )
        return Page(
            "emergency",
            "Emergency",
            (Table("devices", "Emergency Converters", tuple(columns), tuple(actions)),),
        )

    def _report_page(self) -> Page:
        return Page(
            "report",
            "Report",
            (
                Table(
                    "ecgs",
                    "ECGs",
                    (
                        Column("name", "Name"),
                        Column("group", "Group"),
                        Column("device_type", "Device Type"),
                    ),
                ),
                Table(
                    "groups",
                    "Groups",
                    (Column("name", "Name"), Column("members", "ECGs")),
                ),
            ),
        )

    # Reading.

    def gateway(self, bus: Bus, channel: int) -> Gateway:
        return Gateway(
            bus,
            self.object_index,
            self.check_channel(channel),
            self.capabilities,
            groups=self.features.groups,
            lists=self.features.configuration,
        )

    def _item(self, page: Page, item: ParamValue | None) -> int:
        """The ECG or group (from 0) of a page about one item."""
        if page.item is None:
            return 0
        return int(page.item.check(page.item.default if item is None else item)) - 1

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        found = self.page(page)
        number = self._item(found, item)
        gateway = self.gateway(bus, channel)
        if page == "general":
            return await self.read_general(gateway)
        if page == "dali":
            return await self.read_dali(gateway)
        if page == "binary_search":
            return PageState(values={"search": {}})
        if page == "overview":
            return await self.read_overview(gateway)
        if page in ("ecg_detail", "group_detail"):
            return await self.read_detail(gateway, number, page == "group_detail")
        if page == "emergency":
            return await self.read_emergency(gateway)
        if page == "report":
            return await self.read_report(gateway)
        raise ValueError(f"Unknown page {page}")

    async def addressing_active(self, gateway: Gateway) -> bool | None:
        """Whether the gateway addresses new DALI devices itself; None if it does not
        tell."""
        if self.features.channel_status:
            return bool((await self._channel_status(gateway))[2] & 2)
        return False

    async def last_group(self, gateway: Gateway) -> bool | None:
        """Whether the gateway keeps the ECGs without a group in its last group; None if
        it does not tell."""
        if self.features.channel_status:
            return bool((await self._channel_status(gateway))[2] & 1)
        return False

    async def _keeps_last_group(self, gateway: Gateway) -> bool:
        kept = await self.last_group(gateway)
        if kept is None:
            raise IbusError(
                "The gateway does not tell whether it keeps the ECGs without a group in "
                "its last group"
            )
        return kept

    async def _channel_status(self, gateway: Gateway) -> bytes:
        return await gateway.ask(
            bytes((_READ, gateway.output, _CHANNEL_STATUS)), _CHANNEL_STATUS
        )

    async def gateway_values(self, gateway: Gateway) -> dict[str, Value]:
        """The values of the gateway block of the general page."""
        values: dict[str, Value] = {}
        if self.features.channel_status:
            b2, b3 = (await self._channel_status(gateway))[2:4]
            values |= {
                "automatic_group": bool(b2 & 1),
                "automatic_addressing": bool(b2 & 2),
                "test_button_locked": bool(b2 & 4),
                "manual_operation": bool(b2 & 8),
                "supply_failure": bool(b2 & 0x10),
                "dali_fault": bool(b2 & 0x20),
                "more_than_64": bool(b2 & 0x40),
                "burn_in": bool(b2 & 0x80),
                "standby_shutdown": bool(b3 & 1),
                "unaddressed": bool(b3 & 2),
                "type_conflict": bool(b3 & 4),
                "faults_to_acknowledge": bool(b3 & 8),
            }
        if self.features.memory:
            info = await gateway.ask(
                bytes((_READ, 0, _DEVICE_INFO)), _DEVICE_INFO, output=0
            )
            requested = info[2] | info[3] << 8
            available = info[4] | info[5] << 8
            values["memory_used"] = (
                round(100 * requested / available, 1) if available else None
            )
            values["out_of_memory"] = requested > available
        return values

    async def read_general(self, gateway: Gateway) -> PageState:
        used = await gateway.mask(_USED, _USED_ANSWER)
        output: dict[str, Value] = {
            "ecgs": len(used),
            "monitored": len(await gateway.mask(_MONITORED, _MONITORED_ANSWER)),
            "lamp_failures": len(
                await gateway.mask(_LAMP_FAILURES, _LAMP_FAILURES_ANSWER)
            ),
            "ecg_failures": len(
                await gateway.mask(_ECG_FAILURES, _ECG_FAILURES_ANSWER)
            ),
        }
        if self.features.conflicts:
            output["conflict"] = bool(
                await gateway.conflicts() & used
            ) or await self._configuration_conflict(gateway, used)
        values = await self.gateway_values(gateway)
        if "dali_fault" in values:
            output["dali_fault"] = values.pop("dali_fault")
        return PageState(values={"output": output, "gateway": values})

    async def _configuration_conflict(
        self, gateway: Gateway, used: frozenset[int]
    ) -> bool:
        """Whether an ECG's configuration disagrees with what the gateway found, apart
        from an emergency converter configured as one."""
        if not self.features.configuration:
            return False
        state = await read_output(gateway)
        lists = DaliLists(
            emergency=await gateway.emergency_converters(),
            emergency_configured=await gateway.read_list(
                _EMERGENCY_CONFIGURED, short=True
            ),
        )
        return any(
            any(mismatches(state, lists, ecg).values())
            for ecg in used
            if not (ecg in lists.emergency and ecg in lists.emergency_configured)
        )

    async def dali_lists(self, gateway: Gateway) -> DaliLists:
        f = self.features
        lists = DaliLists()
        if f.on_off:
            lists = replace(lists, on=await gateway.on_off())
        if f.conflicts:
            lists = replace(lists, conflicts=await gateway.conflicts())
        if f.framing:
            lists = replace(lists, framing=await gateway.read_list(_FRAMING_ERRORS))
        if f.emergency:
            lists = replace(lists, emergency=await gateway.emergency_converters())
        if f.configuration:
            lists = replace(
                lists,
                emergency_configured=await gateway.read_list(
                    _EMERGENCY_CONFIGURED, short=True
                ),
            )
        if f.colour:
            lists = replace(
                lists,
                colour_configured=await gateway.read_list(
                    _COLOUR_CONFIGURED, short=True
                ),
                colour_capable=await gateway.read_list(_COLOUR_CAPABLE, short=True),
            )
        if f.groups and f.group_names:
            lists = replace(
                lists, names=await self.group_names(gateway, range(f.groups))
            )
        return lists

    async def group_names(
        self, gateway: Gateway, groups: Iterable[int]
    ) -> dict[int, str]:
        """The names of the groups the application uses."""
        if not self.features.group_names:
            return {}
        enabled = await gateway.read_list(_ENABLED_GROUPS)
        return {
            group: await self._name(gateway, group, True)
            for group in groups
            if group in enabled
        }

    async def ecg_names(self, gateway: Gateway, state: OutputState) -> dict[int, str]:
        """The names of the ECGs the application controls individually."""
        return {
            ecg: await self._name(gateway, ecg, False)
            for ecg in sorted(state.individual & (state.ecgs | state.ecg_failures))
        }

    async def _name(self, gateway: Gateway, number: int, group: bool) -> str:
        item = item_of(number, group)
        data = await gateway.lookup(_NAME, item)
        for start, count in _NAME_READS:
            part = await gateway.bus.read(
                gateway.object_index, PROPERTY_ID, count=count, start=start
            )
            if len(part) != count:
                raise gateway.failed(
                    bytes((_READ, gateway.output, _NAME, item)), "answer"
                )
            data += part
        return name_text(data[3:])

    async def read_dali(self, gateway: Gateway) -> PageState:
        """Every short address, also one without an ECG: each can be identified."""
        f = self.features
        state = await read_output(gateway)
        lists = await self.dali_lists(gateway)
        page = PageState(
            rows={"ecgs": [self.ecg_row(state, lists, e) for e in range(ECG_COUNT)]}
        )
        if (
            f.groups
            and not f.overlapping
            and any(len(state.groups_of(e)) > 1 for e in range(ECG_COUNT))
        ):
            page.notes.append(_SEVERAL_GROUPS)
        if f.groups:
            page.rows["groups"] = [
                Row(
                    str(group),
                    group + 1,
                    {
                        **({"name": lists.names.get(group)} if f.group_names else {}),
                        "members": members_text(ecgs),
                    },
                )
                for group, ecgs in enumerate(state.groups)
            ]
        return page

    def ecg_row(self, state: OutputState, lists: DaliLists, ecg: int) -> Row:
        f = self.features
        cells: dict[str, Value] = {}
        if f.groups and f.overlapping:
            cells["groups"] = ", ".join(str(g + 1) for g in state.groups_of(ecg))
        elif f.groups:
            group = state.group_of(ecg)
            cells["group"] = _NO_GROUP if group is None else group + 1
        cells |= {
            "present": ecg in state.ecgs,
            "lamp_failure": ecg in state.lamp_failures,
            "ecg_failure": ecg in state.ecg_failures,
            "monitored": ecg in state.monitored,
        }
        if f.on_off:
            cells["on"] = ecg in lists.on
        if f.conflicts:
            cells["conflict"] = ecg in lists.conflicts
        if f.framing:
            cells["framing_errors"] = ecg in lists.framing
        if f.emergency:
            cells["emergency"] = ecg in lists.emergency
        if f.colour:
            cells["colour"] = ecg in lists.colour_capable
        if f.configuration:
            cells["individual"] = ecg in state.individual
            cells |= self.warnings(state, lists, ecg)
        return Row(str(ecg), ecg + 1, cells)

    def warnings(
        self, state: OutputState, lists: DaliLists, ecg: int
    ) -> dict[str, Value]:
        """What the application and the DALI device disagree on, for an ECG present
        without failure; nothing for an emergency converter configured as one."""
        cells: dict[str, Value] = {
            "assignment_warning": None,
            "emergency_warning": None,
        }
        if self.features.colour:
            cells["colour_warning"] = None
        if (
            ecg not in state.ecgs
            or ecg in state.lamp_failures
            or ecg in state.ecg_failures
            or (ecg in lists.emergency_configured and ecg in lists.emergency)
        ):
            return cells
        cells |= mismatches(state, lists, ecg)
        if self.features.colour:
            if ecg in lists.colour_configured and ecg not in lists.colour_capable:
                cells["colour_warning"] = _COLOUR_MISSING
            elif ecg in lists.colour_capable and ecg not in lists.colour_configured:
                cells["colour_warning"] = _COLOUR_UNCONFIGURED
        return cells

    async def _packages(
        self, gateway: Gateway, kind: int, numbers: Iterable[int], group: bool
    ) -> dict[int, int]:
        """Levels or statuses of ECGs or groups, a package of seven at a time."""
        values: dict[int, int] = {}
        for offset in sorted({package_of(n) for n in numbers}):
            values |= package_values(await gateway.lookup(kind, item_of(offset, group)))
        return values

    async def configurations(
        self, gateway: Gateway, numbers: Iterable[int], group: bool
    ) -> dict[int, int]:
        """The configuration byte of each ECG or group from the application."""
        if not self.features.configuration:
            return {}
        values: dict[int, int] = {}
        for offset in sorted({package_of(n) for n in numbers}):
            answer = await gateway.lookup(
                _CONFIGURATION, item_of(offset, group), check=False
            )
            values |= {offset + i: v for i, v in enumerate(answer[3:_ANSWER])}
        return values

    def function_state(self, status: int) -> Value:
        return _FUNCTION_STATES.get(status & 3)

    def overview_cells(
        self, config: int | None, status: int | None
    ) -> dict[str, Value]:
        """The function and the status of a group or ECG; burn-in only where it is
        configured."""
        f = self.features
        cells: dict[str, Value] = {
            "function": None if config is None else _FUNCTIONS.get(config & 0xF)
        }
        if f.function_status:
            cells["function_status"] = (
                None if status is None else self.function_state(status)
            )
        if f.burn_in:
            burn_in = config is not None and bool(config & _BURN_IN_CONFIGURED)
            cells["forced"] = None if status is None else bool(status & 0x20)
            cells["burn_in"] = (
                bool(status & 0x40) if status is not None and burn_in else None
            )
        return cells

    async def device_types(self, gateway: Gateway, ecg: int) -> int:
        """The DALI device types of an ECG, one bit each; the two highest bits are
        flags."""
        answer = await gateway.lookup(_DEVICE_TYPE, ecg)
        return answer[3] << 8 | answer[4]

    async def device_type(self, gateway: Gateway, ecg: int) -> str:
        return device_type_text(await self.device_types(gateway, ecg))

    async def switched_maintained(self, gateway: Gateway, ecg: int) -> bool:
        """Whether an emergency converter also switches its lamp as a normal ECG."""
        capabilities = await gateway.converter_value(_EMERGENCY_CAPABILITIES, ecg)
        return bool(capabilities & _SWITCHED_MAINTAINED)

    async def emergency_only(self, gateway: Gateway, ecg: int) -> bool:
        """Whether an ECG is an emergency converter only, by its device types."""
        if not self.features.device_types:
            return False
        if await self.device_types(gateway, ecg) != _EMERGENCY_ONLY_TYPES:
            return False
        return not await self.switched_maintained(gateway, ecg)

    async def check_overview_item(
        self, gateway: Gateway, number: int, group: bool
    ) -> None:
        """The overview switches the groups with ECGs and the ECGs on the output but no
        emergency converter that is not switched maintained."""
        if group:
            if not await gateway.members_of(number):
                raise IbusError(f"Group {number + 1} has no ECGs")
            return
        self._check_present(gateway, number, await gateway.mask(_USED, _USED_ANSWER))
        if (
            self.features.emergency
            and number in await gateway.emergency_converters()
            and not await self.switched_maintained(gateway, number)
        ):
            raise IbusError(f"{ecg_name(number)} is an emergency converter")

    async def check_detail_item(
        self, gateway: Gateway, number: int, group: bool
    ) -> None:
        """The detail pages are about the groups with ECGs and the ECGs on the output but
        no emergency converter only."""
        if group:
            if not await gateway.members_of(number):
                raise IbusError(f"Group {number + 1} has no ECGs")
            return
        self._check_present(gateway, number, await gateway.mask(_USED, _USED_ANSWER))
        if await self.emergency_only(gateway, number):
            raise IbusError(f"{ecg_name(number)} is an emergency converter")

    def _check_present(self, gateway: Gateway, ecg: int, used: frozenset[int]) -> None:
        if ecg not in used:
            raise IbusError(
                f"{ecg_name(ecg)} is not on output {output_name(gateway.output)}"
            )

    async def overview_groups(self, gateway: Gateway, active: list[int]) -> list[Row]:
        configs = await self.configurations(gateway, active, True)
        levels = await self._packages(gateway, _LEVELS, active, True)
        statuses = await self._packages(gateway, _STATUSES, active, True)
        names = await self.group_names(gateway, active)
        return [
            Row(
                str(group),
                group + 1,
                {
                    **({"name": names.get(group)} if self.features.group_names else {}),
                    "level": level_percent(levels.get(group)),
                    **self.overview_cells(configs.get(group), statuses.get(group)),
                },
            )
            for group in active
        ]

    async def read_overview(self, gateway: Gateway) -> PageState:
        f = self.features
        state = await read_output(gateway)
        active = [g for g, ecgs in enumerate(state.groups) if ecgs]
        page = PageState(rows={"groups": await self.overview_groups(gateway, active)})
        if not f.overview_ecgs:
            return page
        used = sorted(state.ecgs)
        emergency = (
            await gateway.emergency_converters() if f.emergency else frozenset[int]()
        )
        # An emergency converter shows its values on the emergency page only.
        only_emergency = {
            ecg
            for ecg in sorted(emergency & state.ecgs)
            if not await self.switched_maintained(gateway, ecg)
        }
        configs = await self.configurations(gateway, used, False)
        levels = await self._packages(gateway, _LEVELS, used, False)
        statuses = await self._packages(gateway, _STATUSES, used, False)
        names = await self.ecg_names(gateway, state)
        rows: list[Row] = []
        for ecg in used:
            group = state.group_of(ecg)
            shown = ecg not in only_emergency
            cells: dict[str, Value] = {
                "name": names.get(ecg),
                "group": None if group is None else group + 1,
                "level": level_percent(levels.get(ecg)) if shown else None,
                **self.overview_cells(
                    configs.get(ecg) if shown else None,
                    statuses.get(ecg) if shown else None,
                ),
            }
            if f.device_types:
                cells["device_type"] = await self.device_type(gateway, ecg)
            if f.emergency:
                cells["emergency"] = ecg in emergency
            rows.append(Row(str(ecg), ecg + 1, cells))
        page.rows["ecgs"] = rows
        return page

    async def read_detail(
        self, gateway: Gateway, number: int, group: bool
    ) -> PageState:
        f = self.features
        item = item_of(number, group)
        state = await read_output(gateway)
        ecgs = state.groups[number] if group else frozenset({number})
        # An answer may start at the package of the ECG or group.
        level = package_values(await gateway.lookup(_LEVELS, item, window=_PACKAGE))[
            number
        ]
        status = package_values(await gateway.lookup(_STATUSES, item, window=_PACKAGE))[
            number
        ]
        config = (await self.configurations(gateway, (number,), group)).get(number)
        function = None if config is None else config & 0xF
        enabled = 0 if config is None else config
        values: dict[str, Value] = {
            "present": bool(ecgs & state.ecgs),
            "on": bool(status & 0x80),
            "level": round(100 * level / 255),
            "level_value": level,
            "lamp_failure": bool(ecgs & state.lamp_failures),
            "ecg_failure": bool(ecgs & state.ecg_failures),
            "function": None if function is None else _FUNCTIONS.get(function),
            "function_status": self.function_state(status)
            if function in (_SLAVE, _STAIRCASE)
            else None,
            "basis_brightness": bool(enabled & _BASIS_CONFIGURED and status & 8),
            "forced": bool(enabled & _FORCED_CONFIGURED and status & 0x20),
        }
        if f.burn_in:
            values["burn_in"] = bool(status & 0x40)
        if f.burn_in and config is not None:
            values["burn_in_configured"] = bool(config & _BURN_IN_CONFIGURED)
        if not group or f.group_timers:
            timers = await gateway.lookup(_TIMERS, item)
            if f.operating_hours:
                values["operating_hours"] = int.from_bytes(
                    timers[3:7], "little", signed=True
                )
            if f.burn_in:
                left = int.from_bytes(timers[7:9], "little", signed=True)
                values["burn_in_left"] = round(left * 5 / 60, 2)
        page = PageState(values={"state": values})
        if not group and f.device_types:
            types = await self.device_types(gateway, number)
            values["device_type"] = device_type_text(types)
            if types == _EMERGENCY_ONLY_TYPES and not await self.switched_maintained(
                gateway, number
            ):
                page.notes.append(_EMERGENCY_ONLY)
        if f.colour:
            page.values["colour"] = await self._colour(gateway, number, group)
        if not group and number not in state.ecgs:
            page.notes.append(_NOT_ON_OUTPUT)
        elif group and not ecgs:
            page.notes.append(_EMPTY_GROUP)
        return page

    async def colour_capable(self, gateway: Gateway, number: int, group: bool) -> bool:
        """Whether an ECG reports colour control; a group does once it answers with its
        colour configuration."""
        if group:
            return True
        return number in await gateway.read_list(_COLOUR_CAPABLE, short=True)

    async def _colour(
        self, gateway: Gateway, number: int, group: bool
    ) -> dict[str, Value]:
        item = item_of(number, group)
        config = await gateway.lookup(_COLOUR_CONFIGURATION, item)
        status = await gateway.lookup(_COLOUR_STATUS, item)
        kind, shown = config[3], status[3]
        values: dict[str, Value] = {
            "colour_configured": kind != 0,
            "colour_capable": await self.colour_capable(gateway, number, group),
            "colour_type": _COLOUR_TYPES.get(kind),
            "colour_function": _COLOUR_FUNCTIONS.get(config[8]),
            "colour_function_active": bool(status[8] & 1),
            "temperature_capable": bool(config[9] & 2),
            "xy_capable": bool(config[9] & 1),
            "rgbw_channels": config[9] >> 5,
        }
        if kind == _COLOUR_TEMPERATURE:
            values |= {
                "warmest": config[4] | config[5] << 8,
                "coolest": config[6] | config[7] << 8,
            }
        # The status tells its own colour type.
        if shown == _COLOUR_TEMPERATURE:
            values["colour_temperature"] = status[4] | status[5] << 8
        elif shown in (_RGB, _RGBW):
            values["rgb"] = status[4:8].hex().upper()
        return values

    async def read_emergency(self, gateway: Gateway) -> PageState:
        devices = sorted(await gateway.emergency_converters())
        lamps = await gateway.mask(_LAMP_FAILURES, _LAMP_FAILURES_ANSWER)
        rows: list[Row] = []
        for ecg in devices:
            level = await gateway.converter_value(_EMERGENCY_LEVEL, ecg)
            status = await gateway.converter_value(_EMERGENCY_TEST_STATUS, ecg)
            result = await gateway.test_result(ecg)
            capabilities = await gateway.converter_value(_EMERGENCY_CAPABILITIES, ecg)
            rows.append(
                Row(
                    str(ecg),
                    ecg + 1,
                    self.emergency_cells(
                        ecg in lamps, level, status, result, capabilities
                    ),
                )
            )
        return PageState(rows={"devices": rows})

    def emergency_cells(
        self,
        lamp_failure: bool,
        level: int,
        status: int,
        result: bytes,
        capabilities: int,
    ) -> dict[str, Value]:
        """An emergency converter; a result is shown once its test has ended."""
        test, idle = status & 7, status >> 3 & 3 == 0
        cells: dict[str, Value] = {
            "lamp_failure": lamp_failure,
            "level": None if level == 255 else to_percent(level, 254),
            "test": _TEST_TYPES.get(test),
            "test_status": _TEST_STATES[status >> 3 & 3],
            "manual": bool(status & 0x20),
            "automatic_test": bool(capabilities & 8),
            "result": None,
            "timeout": None,
            "converter_failure": None,
            "battery": None,
        }
        if self.features.rest_inhibit:
            cells |= {"rest": bool(status & 0x40), "inhibit": bool(status & 0x80)}
        ended, faults = result[0], result[1]
        if idle and test == _FUNCTION_TEST:
            cells |= {
                "result": _NOT_PASSED if faults & 0x40 else _PASSED,
                "timeout": bool(faults & 0x10),
                "converter_failure": bool(faults & 1),
            }
        elif idle and test in (_PARTIAL_TEST, _DURATION_TEST):
            cells |= {
                "result": _NOT_PASSED if faults & 0x80 else _PASSED,
                "timeout": bool(faults & 0x20),
                "converter_failure": bool(faults & 1),
            }
        elif idle and test == _BATTERY_TEST:
            cells["result"] = _NOT_PASSED if ended & 8 else _PASSED
        if self.features.immediate_battery:
            cells["battery"] = battery_percent(result[3])
        elif idle and test in (_PARTIAL_TEST, _DURATION_TEST, _BATTERY_TEST):
            cells["battery"] = battery_percent(result[2])
        return cells

    async def read_report(self, gateway: Gateway) -> PageState:
        f = self.features
        state = await read_output(gateway)
        emergency = await gateway.emergency_converters()
        colour = (
            await gateway.read_list(_COLOUR_CAPABLE, short=True)
            if f.colour
            else frozenset[int]()
        )
        names = await self.group_names(gateway, range(f.groups))
        ecg_names = await self.ecg_names(gateway, state)
        rows: list[Row] = []
        for ecg in sorted(state.ecgs | state.ecg_failures):
            group = state.group_of(ecg)
            if f.device_types:
                kind = await self.device_type(gateway, ecg)
            elif ecg in colour:
                kind = "DALI DT8"
            else:
                kind = "DALI DT1" if ecg in emergency else "DALI DT0"
            rows.append(
                Row(
                    str(ecg),
                    ecg + 1,
                    {
                        "name": ecg_names.get(ecg),
                        "group": None if group is None else group + 1,
                        "device_type": kind,
                    },
                )
            )
        groups = [
            Row(
                str(group),
                group + 1,
                {"name": names.get(group), "members": members_text(ecgs)},
            )
            for group, ecgs in enumerate(state.groups)
            if ecgs
        ]
        return PageState(rows={"ecgs": rows, "groups": groups})

    # Actions.

    async def run(
        self,
        bus: Bus,
        page: str,
        action: str,
        channel: int,
        args: Mapping[str, ParamValue],
        *,
        row: str | None = None,
        edits: Edits | None = None,
        item: ParamValue | None = None,
    ) -> PageState | Report | None:
        found = self.page(page)
        target, table = found.action(action)
        checked = target.check(args)
        number = self._item(found, item)
        applies = table is not None and target is table.apply
        if table is None or applies:
            if row is not None:
                raise ValueError(f"{action} does not run on a row")
        else:
            self._row_number(table, row)
        if edits and not applies:
            raise ValueError(f"{action} does not write changed cells")
        if table is not None and applies:
            self._check_edits(table, edits or {})
        gateway = self.gateway(bus, channel)
        call = Call(page, action, checked, row, edits or {}, number)
        return await self._handlers[action](gateway, call)

    def _row_number(self, table: Table, row: str | None) -> int:
        if table.key == "groups":
            return number_of(row, self.features.groups, "group")
        return number_of(row, ECG_COUNT, "ECG")

    def _check_edits(self, table: Table, edits: Edits) -> None:
        editable = {c.key: c.edit for c in table.columns if c.edit is not None}
        for key, cells in edits.items():
            self._row_number(table, key)
            for column, value in cells.items():
                if column not in editable:
                    raise ValueError(f"The column {column} cannot be edited")
                editable[column].check(value)

    def _build_handlers(self) -> dict[str, Handler]:
        handlers: dict[str, Handler] = {
            "set_identification": self._set_identification,
            "save_report": self._save_report,
            "assign": self._assign,
            "identify_ecg": self._identify_ecg,
            "identify_group": self._identify_group,
            "end_identification": self._end_identification,
            "start_addressing": self._start_addressing,
            "swap": self._swap,
            "add_to_group": self._change_group,
            "remove_from_group": self._change_group,
            "clear_ecg": self._clear_ecg,
            "clear_group": self._clear_group,
            "clear_all": self._clear_all,
            "reset_ecg": self._reset_ecg,
            "reset_group": self._reset_group,
            "reset_all": self._reset_all,
            "monitor_ecg": self._monitor_ecg,
            "stop_monitoring_ecg": self._monitor_ecg,
            "detect": self._detect,
            "clear_monitoring": self._detect,
            "use_gateway_values": self._resolve,
            "use_device_values": self._resolve,
            "start_search": self._search,
            "search_step": self._search,
            "start_test": self._emergency_test,
            "stop_test": self._emergency_test,
            "set_emergency_level": self._set_emergency_level,
        }
        handlers |= dict.fromkeys(_DALI_COMMANDS, self._dali_command)
        for suffix in ("group", "ecg"):
            for key in (
                f"switch_on_{suffix}",
                f"switch_off_{suffix}",
                f"set_{suffix}_level",
                f"activate_{suffix}_function",
                f"deactivate_{suffix}_function",
            ):
                handlers[key] = self._switch_row
        for key in (
            "switch_on",
            "switch_off",
            "set_level",
            "activate_function",
            "deactivate_function",
            "start_burn_in",
            "stop_burn_in",
            "set_operating_hours",
            "set_colour_temperature",
            "set_colour",
        ):
            handlers[key] = self._detail_action
        return handlers

    async def _save_report(self, gateway: Gateway, call: Call) -> Report:
        """The ECGs and groups of every output, whichever output is shown."""
        page = self.page("report")
        parts = [
            ReportPart(
                _OUTPUTS[channel],
                page,
                await self.read_report(self.gateway(gateway.bus, channel)),
            )
            for channel in range(max(1, len(self.channels)))
        ]
        name = datetime.now().strftime("DaliReport_%Y_%m_%d_%H_%M_%S")
        return Report(name, tuple(parts))

    async def _set_identification(self, gateway: Gateway, call: Call) -> None:
        args = call.args
        mode, fade = int(args["mode"]), int(args["fade_time"])
        if self.features.new_identification:
            selected, unselected = int(args["selected"]), int(args["unselected"])
            converters = int(args["converters"])
        else:
            selected = from_percent(int(args["selected"]))
            unselected = from_percent(int(args["unselected"]))
            converters = 0
            if mode == _SWITCHING:
                fade = 0
        code = (
            (fade & 0xF)
            | (int(args["flash_period"]) & 3) << 6
            | (0x10 if mode == _BLINKING else 0)
            | (0x20 if converters else 0)
        )
        async with gateway.configuration(selection=False):
            await gateway.identification(
                selected, unselected, code, central=not self.features.new_identification
            )

    def _ecg(self, call: Call) -> int:
        return number_of(call.row, ECG_COUNT, "ECG")

    def _group(self, call: Call) -> int:
        return number_of(call.row, self.features.groups, "group")

    def _selection(self, args: Mapping[str, ParamValue]) -> tuple[int, int]:
        """The levels of the selection and of the other ECGs, which request 12 does not
        take."""
        if self.capabilities.select_request:
            return 255, 0
        return from_percent(int(args["selected"])), from_percent(
            int(args["unselected"])
        )

    def _unselected(self, args: Mapping[str, ParamValue]) -> int:
        value = int(args["unselected"])
        return value if self.features.new_identification else from_percent(value)

    async def _refuse_last_group(self, gateway: Gateway, group: int) -> None:
        if group == gateway.group_count - 1 and await self._keeps_last_group(gateway):
            raise IbusError(_LAST_GROUP_ERROR.format(group=group + 1))

    async def _assign(self, gateway: Gateway, call: Call) -> PageState:
        groups = {
            number_of(key, ECG_COUNT, "ECG"): None
            if int(cells["group"]) == _NO_GROUP
            else int(cells["group"]) - 1
            for key, cells in call.edits.items()
            if "group" in cells
        }
        if not groups:
            raise ValueError("No group assignment given")
        await assign(gateway, groups, last_group=await self._keeps_last_group(gateway))
        return await self.read_dali(gateway)

    async def _identify_ecg(self, gateway: Gateway, call: Call) -> None:
        # Any short address can be selected, also one without an ECG.
        selected, unselected = self._selection(call.args)
        await identify(
            gateway, self._ecg(call), selected=selected, unselected=unselected
        )

    async def _identify_group(self, gateway: Gateway, call: Call) -> None:
        selected, unselected = self._selection(call.args)
        await identify(
            gateway,
            int(call.args["group"]) - 1,
            group=True,
            selected=selected,
            unselected=unselected,
        )

    async def _end_identification(self, gateway: Gateway, call: Call) -> None:
        await end_identification(gateway, self._unselected(call.args))

    async def _refuse_while_addressing(self, gateway: Gateway) -> None:
        active = await self.addressing_active(gateway)
        if active is None:
            raise IbusError(
                "The gateway does not tell whether it addresses new DALI devices itself"
            )
        if active:
            raise IbusError(
                "The gateway addresses new DALI devices itself (automatic DALI "
                "addressing in the parameters): it cannot reset or address them now"
            )

    async def _start_addressing(self, gateway: Gateway, call: Call) -> PageState:
        await self._refuse_while_addressing(gateway)
        await start_addressing(gateway)
        return await self.read_dali(gateway)

    async def _swap(self, gateway: Gateway, call: Call) -> PageState:
        source = self._ecg(call)
        target = int(call.args["target"]) - 1
        if target == source:
            raise ValueError("An ECG cannot swap its address with itself")
        async with gateway.configuration():
            state = await read_output(gateway)
            if not state.exists(source):
                raise IbusError(
                    f"{ecg_name(source)} is not on output {output_name(gateway.output)}"
                )
            if not self.features.move_monitored and {source, target} & state.monitored:
                raise IbusError(
                    "A monitored ECG cannot get another address: clear the monitoring "
                    "first"
                )
            await gateway.swap(source, target)
        return await self.read_dali(gateway)

    async def _change_group(self, gateway: Gateway, call: Call) -> PageState:
        ecg, group = self._ecg(call), int(call.args["group"]) - 1
        adding = call.action == "add_to_group"
        await self._refuse_last_group(gateway, group)
        async with gateway.configuration():
            state = await read_output(gateway)
            if adding and ecg not in state.ecgs:
                raise IbusError(
                    f"{ecg_name(ecg)} is not on output {output_name(gateway.output)}"
                )
            if adding and ecg in state.individual:
                raise IbusError(
                    f"{ecg_name(ecg)} is controlled individually and joins no group"
                )
            if adding and ecg not in state.groups[group]:
                await gateway.add(ecg, group)
            elif not adding and ecg in state.groups[group]:
                await gateway.remove(ecg, group)
        return await self.read_dali(gateway)

    async def _clear(
        self,
        gateway: Gateway,
        pairs: Callable[[OutputState, int | None], Iterable[tuple[int, int]]],
    ) -> PageState:
        """Remove ECGs from groups: ``pairs`` gives them for the output state and the
        last group the gateway keeps."""
        last = (
            gateway.group_count - 1 if await self._keeps_last_group(gateway) else None
        )
        async with gateway.configuration():
            state = await read_output(gateway)
            for ecg, group in list(pairs(state, last)):
                await gateway.remove(ecg, group)
        return await self.read_dali(gateway)

    async def _clear_ecg(self, gateway: Gateway, call: Call) -> PageState:
        ecg = self._ecg(call)
        return await self._clear(
            gateway,
            lambda state, last: ((ecg, g) for g in state.groups_of(ecg) if g != last),
        )

    async def _clear_group(self, gateway: Gateway, call: Call) -> PageState:
        group = self._group(call)
        return await self._clear(
            gateway,
            lambda state, last: ((e, group) for e in sorted(state.groups[group])),
        )

    async def _clear_all(self, gateway: Gateway, call: Call) -> PageState:
        return await self._clear(
            gateway,
            lambda state, last: (
                (e, g)
                for g, ecgs in enumerate(state.groups)
                if g != last
                for e in sorted(ecgs)
            ),
        )

    async def _reset(self, gateway: Gateway, ecgs: Iterable[int]) -> PageState:
        await self._refuse_while_addressing(gateway)
        async with gateway.configuration():
            for ecg in ecgs:
                await gateway.run_command(_RESET, ecg, _RESET_ECG)
        return await self.read_dali(gateway)

    async def _reset_ecg(self, gateway: Gateway, call: Call) -> PageState:
        return await self._reset(gateway, (self._ecg(call),))

    async def _reset_group(self, gateway: Gateway, call: Call) -> PageState:
        group = self._group(call)
        if group == gateway.group_count - 1:
            raise IbusError("The ECGs of the last group cannot be reset")
        return await self._reset(gateway, sorted(await gateway.members_of(group)))

    async def _reset_all(self, gateway: Gateway, call: Call) -> PageState:
        if not self.features.reset_all_at_once:
            return await self._reset(
                gateway, sorted(await gateway.mask(_USED, _USED_ANSWER))
            )
        await self._refuse_while_addressing(gateway)
        async with gateway.configuration():
            await gateway.run_command(
                _RESET, _EVERY_ECG, _RESET_ECG, attempts=_RESET_ALL_ATTEMPTS
            )
        return await self.read_dali(gateway)

    async def _monitor_ecg(self, gateway: Gateway, call: Call) -> PageState:
        ecg = self._ecg(call)
        async with gateway.configuration():
            await gateway.command(
                _MONITORING, 0x80 | ecg, int(call.action == "monitor_ecg")
            )
        return await self.read_dali(gateway)

    async def _detect(self, gateway: Gateway, call: Call) -> PageState:
        async with gateway.configuration():
            await gateway.command(_MONITORING, 0, int(call.action == "detect"))
        return await self.read_dali(gateway)

    async def _resolve(self, gateway: Gateway, call: Call) -> PageState:
        async with gateway.configuration():
            await gateway.resolve_conflicts(call.action == "use_device_values")
        return await self.read_dali(gateway)

    async def _dali_command(self, gateway: Gateway, call: Call) -> None:
        code, *args = _DALI_COMMANDS[call.action]
        async with gateway.configuration():
            await gateway.command(code, *args)

    async def _search(self, gateway: Gateway, call: Call) -> PageState:
        if call.action == "start_search":
            first, last, found = 0, ECG_COUNT // 2 - 1, None
        else:
            current = int(call.args["first"]) - 1, int(call.args["last"]) - 1
            first, last = next_search_range(*current, bool(call.args["lamp_on"]))
            found = first + 1 if current[0] == current[1] else None
        await gateway.in_modes(
            bytes((_SWITCH_MASK, gateway.output)) + switch_mask(range(first, last + 1))
        )
        return PageState(
            values={"search": {"first": first + 1, "last": last + 1, "found": found}}
        )

    async def _emergency_device(self, gateway: Gateway, call: Call) -> int:
        ecg = self._ecg(call)
        if ecg not in await gateway.emergency_converters():
            raise IbusError(f"{ecg_name(ecg)} is no emergency converter")
        return ecg

    async def _emergency_test(self, gateway: Gateway, call: Call) -> PageState:
        ecg = await self._emergency_device(gateway, call)
        state = await gateway.converter_value(_EMERGENCY_TEST_STATUS, ecg) >> 3 & 3
        starting = call.action == "start_test"
        if starting and state not in _TEST_STARTABLE:
            raise IbusError(f"A test of {ecg_name(ecg)} is pending or running")
        if not starting and state in _TEST_STARTABLE:
            raise IbusError(f"No test of {ecg_name(ecg)} is pending or running")
        test = int(call.args["test"]) if starting else _STOP_TEST
        async with gateway.configuration(selection=False):
            await gateway.emergency_command(_EMERGENCY_TEST, ecg, test)
        return await self.read_emergency(gateway)

    async def _set_emergency_level(self, gateway: Gateway, call: Call) -> PageState:
        ecg = await self._emergency_device(gateway, call)
        level = from_percent(int(call.args["level"]), 254)
        async with gateway.configuration(selection=False):
            await gateway.emergency_command(
                _SET_EMERGENCY_LEVEL, ecg, level, size=_ANSWER
            )
        return await self.read_emergency(gateway)

    async def _toggle_function(
        self, gateway: Gateway, number: int, group: bool, active: bool, *, detail: bool
    ) -> None:
        """The detail pages switch a slave or staircase function, the overview any
        function but a light controller."""
        config = (await self.configurations(gateway, (number,), group)).get(number)
        function = None if config is None else config & 0xF
        if (
            function is None
            or (detail and function not in (_SLAVE, _STAIRCASE))
            or function in _NOTHING_TO_SWITCH
        ):
            raise IbusError("The ECG or group has no additional function to switch")
        await self._write_command(
            gateway,
            _ADDITIONAL_FUNCTION,
            item_of(number, group),
            int(active),
            size=_ANSWER,
        )

    async def _write_command(
        self, gateway: Gateway, code: int, *args: int, size: int = 0
    ) -> None:
        """A command of a page other than the DALI page, in the configuration mode."""
        async with gateway.configuration(selection=False):
            await gateway.command(code, *args, size=size)

    async def switch(
        self,
        gateway: Gateway,
        action: str,
        number: int,
        group: bool,
        level: int,
        *,
        switching: bool,
        detail: bool,
    ) -> None:
        """Switch an ECG or group (``switching``: as a switch, else by its level), give
        it ``level`` or switch its additional function."""
        if action.startswith(("activate", "deactivate")):
            await self._toggle_function(
                gateway, number, group, action.startswith("activate"), detail=detail
            )
            return
        if action.startswith("switch_"):
            level = 255 if action.startswith("switch_on") else 0
        async with gateway.configuration(selection=False):
            await gateway.set_level(
                number,
                level,
                group=group,
                switch=switching and action.startswith("switch_"),
            )

    async def _switch_row(self, gateway: Gateway, call: Call) -> None:
        group = "group" in call.action
        number = self._group(call) if group else self._ecg(call)
        await self.check_overview_item(gateway, number, group)
        level = from_percent(int(call.args["level"])) if "level" in call.args else 0
        # The overview switches a group by its level.
        await self.switch(
            gateway,
            call.action,
            number,
            group,
            level,
            switching=not group,
            detail=False,
        )

    async def _detail_action(self, gateway: Gateway, call: Call) -> None:
        group = call.page == "group_detail"
        number = int(call.item or 0)
        item = item_of(number, group)
        action = call.action
        await self.check_detail_item(gateway, number, group)
        if action in ("start_burn_in", "stop_burn_in"):
            config = (await self.configurations(gateway, (number,), group)).get(number)
            if config is None or not config & _BURN_IN_CONFIGURED:
                raise IbusError("Burn-in is not configured for the ECG or group")
            active = int(action == "start_burn_in")
            await self._write_command(gateway, _BURN_IN, item, active, size=_ANSWER)
        elif action == "set_operating_hours":
            hours = int(call.args["hours"])
            await self._write_command(
                gateway, _OPERATING_HOURS, item, hours & 0xFF, hours >> 8
            )
        elif action == "set_colour_temperature":
            config = await gateway.lookup(_COLOUR_CONFIGURATION, item)
            if config[3] != _COLOUR_TEMPERATURE:
                raise IbusError("The ECG or group has no colour temperature")
            if not await self.colour_capable(gateway, number, group):
                raise IbusError("The ECG does not report colour control")
            warmest, coolest = config[4] | config[5] << 8, config[6] | config[7] << 8
            low, high = sorted((warmest, coolest))
            value = int(call.args["temperature"])
            if not low <= value <= high:
                raise ValueError(f"temperature must be between {low} and {high}")
            await self._write_command(
                gateway,
                _SET_COLOUR,
                item,
                _COLOUR_TEMPERATURE,
                value & 0xFF,
                value >> 8,
            )
        elif action == "set_colour":
            kind = (await gateway.lookup(_COLOUR_CONFIGURATION, item))[3]
            if kind not in (_RGB, _RGBW):
                raise IbusError("The ECG or group has no RGB colour")
            white = int(int(call.args["white"]) / 100 * 255) if kind == _RGBW else 0
            colour = (int(call.args[c]) for c in ("red", "green", "blue"))
            await self._write_command(gateway, _SET_COLOUR, item, kind, *colour, white)
        else:
            level = int(call.args["level"]) if "level" in call.args else 0
            await self.switch(
                gateway, action, number, group, level, switching=True, detail=True
            )


def _dgsx_features(premium: bool, version: int) -> Features:
    # Basic 1.4 and Premium 1.6 select with request 12 and have the newer identification;
    # Basic 1.4 and Premium 2.0 report their memory and time their groups.
    newer = version >= (0x16 if premium else 0x14)
    newest = version >= (0x20 if premium else 0x14)
    from_1_3 = premium or version >= 0x13
    return Features(
        channel_status=True,
        memory=newest,
        function_status=True,
        on_off=True,
        framing=True,
        configuration=True,
        emergency=True,
        rest_inhibit=True,
        immediate_battery=newer,
        colour=premium,
        device_types=True,
        unaddressed=from_1_3,
        type_conflict=premium,
        reset=True,
        reset_all_at_once=premium,
        addressing=True,
        clear_monitoring=True,
        single_monitoring=newer,
        move_monitored=not newest,
        acknowledge=from_1_3,
        broadcast=from_1_3,
        converter_identification=newer,
        save_variables=newest,
        binary_search=from_1_3,
        new_identification=newer,
        dimming_mode=True,
        operating_hours=premium or version >= 0x14,
        group_timers=newest,
        burn_in=True,
        functions=True,
        overview=True,
        overview_ecgs=True,
        detail=True,
        report=True,
        group_names=True,
    )


class DaliGateway(DaliDevice):
    """A DG/S x.64 gateway; Premium versions before 1.6 select with two commands."""

    object_index = 7

    def __init__(self, product: Product, version: int, *, premium: bool) -> None:
        self.premium = premium
        super().__init__(
            product,
            version,
            Capabilities(
                modes=premium or version >= 0x14,
                select_request=version >= (0x16 if premium else 0x14),
            ),
            _dgsx_features(premium, version),
        )


class DlrxDevice(DaliDevice):
    """The DALI part of a DLR/S 8.16.1M or DLR/A 4.8.1.1 light controller: one output,
    one light controller output per group. The light controller part adds its pages in a
    subclass."""

    object_index = 5

    def __init__(self, product: Product, version: int, *, groups: int) -> None:
        super().__init__(
            product,
            version,
            Capabilities(modes=False, select_request=False),
            Features(
                groups=groups,
                reset=True,
                addressing=True,
                report=True,
                group_names=True,
            ),
        )

    async def addressing_active(self, gateway: Gateway) -> bool | None:
        value = await read_property_byte(gateway, AUTOMATIC_ADDRESSING_PROPERTY)
        return None if value is None else bool(value)

    async def gateway_values(self, gateway: Gateway) -> dict[str, Value]:
        return {"automatic_addressing": await self.addressing_active(gateway)}

    async def group_names(
        self, gateway: Gateway, groups: Iterable[int]
    ) -> dict[int, str]:
        return await read_group_names(gateway, groups)

    async def ecg_names(self, gateway: Gateway, state: OutputState) -> dict[int, str]:
        return {}


_PRODUCTS = {
    0xA0AA: (Product("DG/S 1.64.1.1", ("A",)), False),
    0xA0AB: (Product("DG/S 2.64.1.1", ("A", "B")), False),
    0xA0AC: (Product("DG/S 1.64.5.1", ("A",)), True),
    0xA0AD: (Product("DG/S 2.64.5.1", ("A", "B")), True),
}


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The DG/S x.64 gateways of ABB and Busch-Jaeger; Vimar sells the DG/S 1.64.1.1.
    The DLR light controllers are devices of the module ``light``."""
    if manufacturer not in (
        (ABB, BUSCH_JAEGER, VIMAR) if number == 0xA0AA else (ABB, BUSCH_JAEGER)
    ):
        return None
    known = _PRODUCTS.get(number)
    if known is None:
        return None
    product, premium = known
    return DaliGateway(product, version, premium=premium)


def examples() -> tuple[Device, ...]:
    """A device of each kind and version branch, for the labels and the tests."""
    versions = {0xA0AA: (0x10, 0x13, 0x14), 0xA0AC: (0x14, 0x16, 0x20)}
    versions[0xA0AB], versions[0xA0AD] = versions[0xA0AA], versions[0xA0AC]
    return tuple(
        found
        for app, branches in versions.items()
        for version in branches
        if (found := device(ABB, app, version)) is not None
    )
