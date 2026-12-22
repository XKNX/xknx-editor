"""Run the editor's download against a device played back from an ETS recording.

The recording's own writes and the editor's go through the same simulated device, so both
leave a memory, a list of steps and the place of each write behind to compare. Nothing here
opens a connection: the editor talks to :class:`SimulatedDevice` instead of a bus.
"""

from __future__ import annotations

import difflib
from bisect import bisect
from collections.abc import Generator, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal

from xknx import XKNX
from xknx.exceptions import ManagementConnectionError
from xknx.telegram import Telegram
from xknx.telegram.address import IndividualAddress
from xknx.telegram.apci import (
    APCI,
    ADCRead,
    AuthorizeRequest,
    AuthorizeResponse,
    DeviceDescriptorRead,
    DeviceDescriptorResponse,
    FilterTableRead,
    FilterTableResponse,
    FilterTableWrite,
    FunctionPropertyExtStateRead,
    FunctionPropertyStateRead,
    GroupPropValueRead,
    LinkRead,
    MemoryExtendedRead,
    MemoryExtendedReadResponse,
    MemoryExtendedWrite,
    MemoryExtendedWriteResponse,
    MemoryRead,
    MemoryResponse,
    MemoryWrite,
    NetworkParameterRead,
    PropertyDescriptionRead,
    PropertyDescriptionResponse,
    PropertyExtDescriptionRead,
    PropertyExtDescriptionResponse,
    PropertyExtValueRead,
    PropertyExtValueResponse,
    PropertyExtValueWriteCon,
    PropertyExtValueWriteConRes,
    PropertyExtValueWriteUnCon,
    PropertyValueRead,
    PropertyValueResponse,
    PropertyValueWrite,
    Restart,
    RestartMasterReset,
    RestartMasterResetResponse,
    ReturnCode,
    RouterMemoryRead,
    RouterStatusRead,
    SystemNetworkParameterRead,
    UserManufacturerInfoRead,
    UserMemoryRead,
    UserMemoryResponse,
    UserMemoryWrite,
)

from xknxeditor.download.download import download
from xknxeditor.download.errors import DownloadError
from xknxeditor.download.load_state import (
    LoadEvent,
    LoadState,
    SegmentType,
)
from xknxeditor.download.merge import device_mask_version, legacy_configuration
from xknxeditor.download.preflight import memory_key
from xknxeditor.download.programmer import FREE_ACCESS_KEY, DeviceProgrammer
from xknxeditor.download.resources import (
    bundled_mask_resources,
    property_mapped_lsms,
)
from xknxeditor.download.scope import DownloadScope, mask_object_types

if TYPE_CHECKING:
    from xknxeditor.download.image import DownloadImage
    from xknxeditor.prod import Application, MasterData

# Telegrams of one device in order, each with whether the device sent it.
Exchange = Sequence[tuple[bool, APCI]]

# An interface object: its index, or its type and instance with the extended services.
type ObjectKey = int | tuple[int, int]
# One element of a property.
type ElementKey = tuple[ObjectKey, int, int]
# The last load event of an object and which one of its kind it was; None before the first.
type Phase = tuple[int, int] | None

_PID_OBJECT_TYPE = 1
_PID_LOAD_STATE_CONTROL = 5
_PID_TABLE_REFERENCE = 7
_PID_DEVICE_CONTROL = 14
_PID_TABLE = 23
_ASSOCIATION_TABLE = 2
_USER_MEMORY_BOUNDARY = 0x10000

_MEMORY_WRITES = (MemoryWrite, MemoryExtendedWrite, UserMemoryWrite, FilterTableWrite)
_MEMORY_ANSWERS = (
    MemoryResponse,
    MemoryExtendedReadResponse,
    UserMemoryResponse,
    FilterTableResponse,
)
# Services that only ask.
READS = (
    ADCRead,
    AuthorizeRequest,
    DeviceDescriptorRead,
    FilterTableRead,
    FunctionPropertyExtStateRead,
    FunctionPropertyStateRead,
    GroupPropValueRead,
    LinkRead,
    MemoryExtendedRead,
    MemoryRead,
    NetworkParameterRead,
    PropertyDescriptionRead,
    PropertyExtDescriptionRead,
    PropertyExtValueRead,
    PropertyValueRead,
    RouterMemoryRead,
    RouterStatusRead,
    SystemNetworkParameterRead,
    UserManufacturerInfoRead,
    UserMemoryRead,
)
_NO_ACCESS = 15
# The property data type of one octet less than PDT_GENERIC_01, and "up to many elements".
_GENERIC = 16
_MANY = 0x0FFF
# Return codes of an extended memory write: with a checksum, and the first of the errors.
_WITH_CHECKSUM = 1
_REFUSED = 0x80
_ALLOCATED = LoadEvent.ADDITIONAL
_STATES = {
    LoadEvent.START_LOADING: LoadState.LOADING,
    LoadEvent.LOAD_COMPLETE: LoadState.LOADED,
    LoadEvent.ADDITIONAL: LoadState.LOADING,
    LoadEvent.UNLOAD: LoadState.UNLOADED,
}
# States a device passes through after an event, with the one it is on the way to.
_ON_THE_WAY = {
    (LoadEvent.UNLOAD, LoadState.UNLOADING),
    (LoadEvent.LOAD_COMPLETE, LoadState.LOADING),
    (LoadEvent.LOAD_COMPLETE, LoadState.LOAD_COMPLETING),
}
_EVENT_NAMES = {
    LoadEvent.START_LOADING: "LOAD",
    LoadEvent.LOAD_COMPLETE: "COMPLETE",
    LoadEvent.ADDITIONAL: "ADDITIONAL",
    LoadEvent.UNLOAD: "UNLOAD",
}


@dataclass(frozen=True)
class LoadControl:
    """Where a mask takes load events in memory and shows the load states (BIM M112)."""

    address: int | None = None
    # Status address -> load state machine.
    status: Mapping[int, int] = field(default_factory=dict[int, int])


def load_control(mask_version: str) -> LoadControl:
    """The memory-mapped load control of ``mask_version``, empty when it uses properties."""
    resources = bundled_mask_resources(mask_version)
    mapped = resources.memory_mapped_lsm() if resources is not None else None
    if resources is None or mapped is None or property_mapped_lsms(mask_version):
        return LoadControl()
    status = {
        address: lsm
        for lsm in range(1, 6)
        if (address := resources.memory_mapped_lsm_status(lsm)) is not None
    }
    return LoadControl(mapped[0], status)


def _address(payload: Any) -> int:
    """The memory key of a memory service: one number for all address spaces."""
    if isinstance(payload, FilterTableRead | FilterTableWrite | FilterTableResponse):
        return memory_key(payload.filter_table_address, filter_table=True)
    user = isinstance(payload, UserMemoryRead | UserMemoryWrite | UserMemoryResponse)
    # Above 64 KiB the user memory services reach the same memory as the extended ones.
    return memory_key(
        payload.address, user=user and payload.address < _USER_MEMORY_BOUNDARY
    )


def _load_event(payload: APCI, control: LoadControl) -> tuple[int, bytes] | None:
    """The object or load state machine a telegram drives, and with which event."""
    if isinstance(payload, PropertyValueWrite):
        if payload.property_id != _PID_LOAD_STATE_CONTROL or not payload.data:
            return None
        index, event = payload.object_index, payload.data
    elif isinstance(payload, MemoryWrite) and payload.address == control.address:
        if not payload.data:
            return None
        index = payload.data[0] >> 4
        event = bytes([payload.data[0] & 0x0F]) + payload.data[1:]
    else:
        return None
    return (index, event) if event[0] in _EVENT_NAMES else None


@dataclass(frozen=True)
class _PropertyWrite:
    """A property write of the classic or the extended services."""

    obj: ObjectKey
    pid: int
    count: int
    start: int
    data: bytes


def _property_write(payload: APCI) -> _PropertyWrite | None:
    if isinstance(payload, PropertyValueWrite):
        return _PropertyWrite(
            payload.object_index,
            payload.property_id,
            payload.count,
            payload.start_index,
            bytes(payload.data),
        )
    if isinstance(payload, PropertyExtValueWriteCon | PropertyExtValueWriteUnCon):
        return _PropertyWrite(
            (payload.interface_object_type, payload.object_instance),
            payload.property_id,
            payload.nr_of_elem,
            payload.start_index,
            bytes(payload.data),
        )
    return None


class _Progress:
    """How far a download got: what a device answers depends on it."""

    def __init__(self) -> None:
        # Load events and restarts so far.
        self.boundaries = 0
        # Those and all other steps but memory writes.
        self.actions = 0
        self._last: _PropertyWrite | None = None
        # Writes of each octet, and of each element since the last load event of its object.
        self.octets: dict[int, int] = {}
        self.elements: dict[ElementKey, int] = {}
        self._phases: dict[int, tuple[int, int]] = {}
        self._events: dict[tuple[int, int], int] = {}

    def phase(self, obj: ObjectKey) -> Phase:
        return self._phases.get(obj) if isinstance(obj, int) else None

    def load_event(self, index: int, event: int) -> None:
        number = self._events.get((index, event), 0) + 1
        self._events[index, event] = number
        self._phases[index] = (event, number)
        self.elements = {
            key: count for key, count in self.elements.items() if key[0] != index
        }

    def act(self, *, boundary: bool = False) -> None:
        self.actions += 1
        self.boundaries += boundary
        self._last = None

    def continues(self, write: _PropertyWrite) -> bool:
        """Take a property write; whether it goes on where the last step ended. It belongs
        to that step then, as the longest telegram decides how many elements one carries."""
        last, self._last = self._last, write
        if (
            last is not None
            and last.start
            and (last.obj, last.pid, last.start + last.count)
            == (write.obj, write.pid, write.start)
            and len(last.data) * write.count == len(write.data) * last.count
        ):
            return True
        self.actions += 1
        return False

    def write_element(self, key: ElementKey) -> None:
        self.elements[key] = self.elements.get(key, 0) + 1

    def write_octet(self, key: int) -> None:
        self.octets[key] = self.octets.get(key, 0) + 1


class Recording:
    """What a recorded device answered, to answer the same questions again.

    An answer can change in the course of a download (a table's place, a busy flag, a load
    state), so answers are kept by how far the download had got, in the order they came.
    ``None`` as the answer to a question about something written stands for the written value:
    the editor gets its own back, unless the device told ETS another one."""

    def __init__(self, exchange: Exchange, control: LoadControl) -> None:
        self.descriptor: int | None = None
        # Octets the device told before anything was written there.
        self.memory: dict[int, int] = {}
        self.descriptions: dict[tuple[int, int], PropertyDescriptionResponse] = {}
        # Properties whose write the device rejected, with the extended services' reason.
        self.refused: dict[tuple[ObjectKey, int], ReturnCode | None] = {}
        # The access level each key was granted, and the keys in their order.
        self.levels: dict[int, int] = {}
        # (octet, its writes before): answers that are not just what it held or was written,
        # each with the steps (:attr:`_Progress.actions`) before.
        self.octets: dict[tuple[int, int], list[tuple[int, int | None]]] = {}
        # (octet, its writes): the answer to the write, where it is another value.
        self.octet_echoes: dict[tuple[int, int], int] = {}
        # What the device told of each octet: its writes and the steps before, and the value.
        self.seen: dict[int, list[tuple[int, int, int]]] = {}
        # (octet, its writes): the return code an extended write was refused with.
        self.octets_refused: dict[tuple[int, int], int] = {}
        # Whether the device answers the extended memory services, as far as ETS used any.
        self.extended_memory: bool | None = None
        # (object, load event): the states told after it.
        self.states: dict[tuple[int, tuple[int, int]], list[int]] = {}
        self._elements: dict[
            ElementKey, dict[tuple[Phase, int], list[tuple[int, bytes | None]]]
        ] = {}
        self._written: dict[
            ElementKey, dict[tuple[Phase, int], list[tuple[int, bytes | None]]]
        ] = {}
        self._element_echoes: dict[tuple[ElementKey, Phase, int], bytes] = {}
        self._widths: dict[tuple[ObjectKey, int], int] = {}
        self._replies: dict[bytes, APCI] = {}
        self._control = control
        self._progress = _Progress()
        # What ETS wrote last.
        self._octet: dict[int, int] = {}
        self._element: dict[ElementKey, bytes] = {}
        request: APCI | None = None
        for from_device, payload in exchange:
            if from_device:
                self._learn(request, payload)
            else:
                request = payload
                self._sent(payload)
        self._finish()

    def _sent(self, payload: APCI) -> None:
        progress = self._progress
        if (event := _load_event(payload, self._control)) is not None:
            progress.load_event(event[0], event[1][0])
            progress.act(boundary=True)
        elif isinstance(payload, Restart | RestartMasterReset):
            progress.act(boundary=True)
        elif (write := _property_write(payload)) is not None:
            if (write.obj, write.pid) != (0, _PID_DEVICE_CONTROL):
                progress.continues(write)
            elements = _elements(write.count, write.start, write.data)
            for element, data in elements.items():
                key = (write.obj, write.pid, element)
                progress.write_element(key)
                self._element[key] = data
                if element:
                    self._widths.setdefault((write.obj, write.pid), len(data))
        elif isinstance(payload, _MEMORY_WRITES):
            if not isinstance(payload, MemoryExtendedWrite):
                self.extended_memory = self.extended_memory or False
            for key, octet in enumerate(payload.data, _address(payload)):
                progress.write_octet(key)
                self._octet[key] = octet
        elif not isinstance(payload, READS):
            progress.act()

    def _learn(self, request: APCI | None, payload: APCI) -> None:
        if request is not None:
            self._replies[bytes(request.to_knx())] = payload
        if isinstance(payload, DeviceDescriptorResponse) and payload.descriptor == 0:
            self.descriptor = payload.value
        elif isinstance(payload, AuthorizeResponse):
            if isinstance(request, AuthorizeRequest):
                self.levels[request.key] = payload.level
        elif isinstance(payload, PropertyDescriptionResponse):
            self.descriptions[payload.object_index, payload.property_id] = payload
        elif isinstance(payload, MemoryExtendedWriteResponse):
            self.extended_memory = True
            if payload.return_code >= _REFUSED and isinstance(
                request, MemoryExtendedWrite
            ):
                start = _address(request)
                for key in range(start, start + len(request.data)):
                    writes = self._progress.octets[key]
                    self.octets_refused[key, writes] = payload.return_code
        elif isinstance(payload, _MEMORY_ANSWERS):
            if isinstance(payload, MemoryExtendedReadResponse):
                self.extended_memory = True
            self._learn_memory(payload, echo=isinstance(request, _MEMORY_WRITES))
        elif isinstance(payload, PropertyExtValueWriteConRes):
            if payload.return_code != ReturnCode.E_SUCCESS:
                obj = (payload.interface_object_type, payload.object_instance)
                self.refused[obj, payload.property_id] = payload.return_code
        elif isinstance(payload, PropertyValueResponse):
            obj, pid = payload.object_index, payload.property_id
            if isinstance(request, PropertyValueWrite):
                if payload.count == 0:
                    self.refused[obj, pid] = None
                    return
                asked = (payload.start_index, payload.count)
            elif isinstance(request, PropertyValueRead):
                asked = (request.start_index, max(1, request.count))
            else:
                return
            self._learn_property(
                (obj, pid),
                asked,
                _elements(payload.count, payload.start_index, payload.data),
                echo=isinstance(request, PropertyValueWrite),
            )
        elif isinstance(payload, PropertyExtValueResponse) and isinstance(
            request, PropertyExtValueRead
        ):
            self._learn_property(
                (
                    (payload.interface_object_type, payload.object_instance),
                    payload.property_id,
                ),
                (request.start_index, max(1, request.nr_of_elem)),
                _elements(payload.nr_of_elem, payload.start_index, payload.data),
                echo=False,
            )

    def _learn_property(
        self,
        prop: tuple[ObjectKey, int],
        asked: tuple[int, int],
        values: Mapping[int, bytes],
        *,
        echo: bool,
    ) -> None:
        obj, pid = prop
        phase = self._progress.phase(obj)
        if pid == _PID_LOAD_STATE_CONTROL and isinstance(obj, int) and phase:
            if data := values.get(asked[0]):
                self._learn_state(obj, phase, data[0])
            return
        for element in range(asked[0], asked[0] + asked[1]):
            key = (obj, pid, element)
            value = values.get(element)
            if value is not None and element:
                self._widths.setdefault(prop, len(value))
            writes = self._progress.elements.get(key, 0)
            if echo:
                if value is not None and value != self._element.get(key):
                    self._element_echoes[key, phase, writes] = value
                continue
            kept = self._written if writes else self._elements
            if writes and value == self._element.get(key):
                value = None
            told = kept.setdefault(key, {}).setdefault((phase, writes), [])
            if not told or told[-1][1] != value:
                told.append((self._progress.actions, value))

    def _learn_state(self, index: int, phase: tuple[int, int], state: int) -> None:
        told = self.states.setdefault((index, phase), [])
        if not told or told[-1] != state:
            told.append(state)

    def _learn_memory(self, payload: Any, *, echo: bool) -> None:
        progress = self._progress
        for key, octet in enumerate(payload.data, _address(payload)):
            writes = progress.octets.get(key, 0)
            lsm = self._control.status.get(key)
            if lsm is not None and (phase := progress.phase(lsm)):
                self._learn_state(lsm, phase, octet)
                continue
            if echo:
                if octet != self._octet.get(key):
                    self.octet_echoes[key, writes] = octet
                continue
            if not writes:
                self.memory.setdefault(key, octet)
            self.seen.setdefault(key, []).append((writes, progress.boundaries, octet))
            value = None if writes and octet == self._octet[key] else octet
            told = self.octets.setdefault((key, writes), [])
            if not told or told[-1][1] != value:
                told.append((progress.actions, value))

    def _finish(self) -> None:
        # What tells no more than the octet's own value is left out.
        self.octets = {
            (key, writes): told
            for (key, writes), told in self.octets.items()
            if len(told) > 1 or (writes and told[0][1] is not None)
        }
        # A device ETS did not ask again got there all the same, as ETS went on.
        for (_index, (event, _number)), told in self.states.items():
            if (event, told[-1]) in _ON_THE_WAY:
                told.append(_STATES[LoadEvent(event)])

    def told(
        self, key: ElementKey, phase: Phase, writes: int
    ) -> Sequence[tuple[int, bytes | None]] | None:
        """What the device told of this element at this point, in order, each with the
        steps before. Before a write,
        ``None`` as an answer means that there is no such element."""
        kept = self._written if writes else self._elements
        return kept.get(key, {}).get((phase, writes))

    def element_echo(self, key: ElementKey, phase: Phase, writes: int) -> bytes | None:
        """The answer to this write of the element, where it is another value."""
        return self._element_echoes.get((key, phase, writes))

    def values(self, key: ElementKey) -> dict[Phase, bytes | None]:
        """What the device told last of this element after each load event, but for what it
        had been written since (``None``: it has no such element)."""
        return {
            phase: told[-1][1]
            for (phase, _), told in self._elements.get(key, {}).items()
        }

    def width(self, obj: ObjectKey, pid: int) -> int | None:
        """The size of a property's elements, as far as one was read or written."""
        return self._widths.get((obj, pid))

    @property
    def level(self) -> int | None:
        """The best access level ETS was granted, ``None`` when it did not ask."""
        return min(self.levels.values(), default=None)

    @property
    def key(self) -> int:
        """The key that got it."""
        return min(self.levels, key=self.levels.__getitem__, default=FREE_ACCESS_KEY)

    def reply(self, request: APCI) -> APCI | None:
        """The answer to a request sent just like this in the recording."""
        return self._replies.get(bytes(request.to_knx()))


def _elements(count: int, start: int, data: bytes) -> dict[int, bytes]:
    if count <= 0 or not data:
        return {}
    width = len(data) // count
    return {start + n: data[n * width : (n + 1) * width] for n in range(count)}


def _object_name(obj: ObjectKey, *, short: bool = False) -> str:
    if isinstance(obj, int):
        return str(obj) if short else f"object {obj}"
    return f"object type {obj[0]} instance {obj[1]}"


@dataclass(frozen=True)
class Step:
    """One telegram that changes the device other than by writing memory."""

    text: str
    data: bytes
    # A load event or a restart: memory written before it is not written after it.
    boundary: bool = False
    # (object, property, first element, elements) of a property write.
    target: tuple[ObjectKey, int, int, int] | None = None

    def __str__(self) -> str:
        return f"{self.text} {self.data.hex()}".rstrip()


type EventKind = Literal["written", "filled", "held"]


@dataclass
class Event:
    """An octet got a value: by a write, by the fill of an allocation, or because a write
    that compares first found it there."""

    value: int
    # Load events and restarts before.
    step: int
    how: EventKind
    # Its place among all events of the device.
    time: int
    # The first and the last write of the octet it stands for.
    first: int
    last: int


def _octets_of(payload: Any) -> range:
    start = _address(payload)
    return range(start, start + len(payload.data))


class SimulatedDevice:
    """A device that answers from a :class:`Recording` and keeps what is written to it."""

    def __init__(
        self,
        recording: Recording,
        control: LoadControl,
        object_types: Mapping[int, int],
        *,
        descriptor: int,
        memory: Mapping[int, int] | None = None,
        association_width: int | None = None,
    ) -> None:
        self.memory = dict(recording.memory if memory is None else memory)
        self.steps: list[Step] = []
        # Octets written, with the number of load events and restarts before the last write.
        self.written: dict[int, int] = {}
        # What became of each octet, in order.
        self.events: dict[int, list[Event]] = {}
        # What a write under way is to write, while it compares first (:func:`_planning`).
        self.planned: Mapping[int, int] = {}
        # The access level the last key presented got.
        self.level: int | None = None
        # Octets a relative allocation filled.
        self.filled: set[int] = set()
        # Size of the last relative allocation of each object.
        self.allocated: dict[int, int] = {}
        # Questions the recording has no answer to.
        self.unanswered: dict[str, None] = {}
        # Octets read that the recording does not tell.
        self.unread: set[int] = set()
        self._recording = recording
        self._control = control
        self._object_types = {0: 0, **object_types}
        self._descriptor = recording.descriptor or descriptor
        self._association_width = association_width
        self._progress = _Progress()
        self._time = 0
        # How often each of the recording's lists of answers was asked.
        self._asked: dict[object, int] = {}
        # Property elements written since the last load event of their object, and before it.
        self._properties: dict[ElementKey, bytes] = {}
        self._earlier: dict[ElementKey, bytes] = {}

    # The bus side: what the editor's connection calls.

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        self.take(payload)

    async def request(self, payload: APCI) -> Telegram:
        if (
            isinstance(payload, MemoryExtendedRead | MemoryExtendedWrite)
            and self._recording.extended_memory is False
        ):
            self.unanswered["extended memory services"] = None
            raise ManagementConnectionError(
                "the recording shows no answer to the extended memory services"
            )
        self.take(payload)
        return Telegram(IndividualAddress(0), payload=self._answer(payload))

    # What a telegram changes.

    def take(self, payload: APCI) -> None:
        """Change the device as ``payload`` does."""
        if isinstance(payload, READS):
            return
        event = _load_event(payload, self._control)
        if event is not None:
            by_property = isinstance(payload, PropertyValueWrite)
            index, data = event
            name = _EVENT_NAMES[LoadEvent(data[0])]
            where = "object" if by_property else "LSM"
            self._step(Step(f"{where} {index} {name}", data, boundary=True))
            key = (index, _PID_LOAD_STATE_CONTROL)
            if not by_property or key not in self._recording.refused:
                self._load(index, data)
            else:
                self._progress.load_event(index, data[0])
        elif isinstance(payload, _MEMORY_WRITES):
            if self._refusal(payload) is None:
                self._store(_address(payload), payload.data)
            else:
                for key in _octets_of(payload):
                    self._progress.write_octet(key)
        elif (write := _property_write(payload)) is not None:
            self._take_property(write)
        elif isinstance(payload, Restart):
            self._step(Step("restart", b"", boundary=True))
        elif isinstance(payload, RestartMasterReset):
            data = bytes([payload.erase_code, payload.channel_number])
            self._step(Step("master reset", data, boundary=True))
        else:
            self._step(Step(type(payload).__name__, bytes(payload.to_knx())))

    def _step(self, step: Step) -> None:
        self.steps.append(step)
        self._progress.act(boundary=step.boundary)

    def _store(self, start: int, data: bytes) -> None:
        for key, octet in enumerate(data, start):
            self.memory[key] = octet
            self.written[key] = self._progress.boundaries
            self._progress.write_octet(key)
            self._note(key, octet, "written")

    def _note(self, key: int, octet: int, how: EventKind) -> None:
        """Add an event of an octet; what repeats the last one in the same step is none."""
        step = self._progress.boundaries
        number = self._progress.octets.get(key, 0)
        events = self.events.setdefault(key, [])
        self._time += 1
        if events:
            last = events[-1]
            if (last.value, last.step) == (octet, step) and not (
                # The device changed it since: a command given again.
                number > last.last
                and any(
                    writes == last.last and value != octet
                    for writes, _, value in self._recording.seen.get(key, ())
                )
            ):
                last.last = number
                if how == "written" and last.how == "held":
                    last.how = how
                return
        events.append(Event(octet, step, how, self._time, number, number))

    def _refusal(self, payload: Any, *, taken: bool = False) -> int | None:
        """The code the device refuses a memory write with (``taken``: that was just taken)."""
        if not isinstance(payload, MemoryExtendedWrite):
            return None
        for key in _octets_of(payload):
            number = self._progress.octets.get(key, 0) + (not taken)
            code = self._recording.octets_refused.get((key, number))
            if code is not None:
                return code
        return None

    def _load(self, index: int, event: bytes) -> None:
        self._progress.load_event(index, event[0])
        for key in [key for key in self._properties if key[0] == index]:
            self._earlier[key] = self._properties.pop(key)
        if (
            event[0] != LoadEvent.ADDITIONAL
            or len(event) < 8
            or event[1] != SegmentType.DATA_RELATIVE_ALLOCATION
        ):
            return
        size = int.from_bytes(event[2:6], "big")
        self.allocated[index] = size
        base = self.base(index)
        if event[6] & 1 and base is not None:
            for key in range(base, base + size):
                self.memory[key] = event[7]
                self.filled.add(key)
                self._note(key, event[7], "filled")

    def _take_property(self, write: _PropertyWrite) -> None:
        if (write.obj, write.pid) != (0, _PID_DEVICE_CONTROL):
            # That one is only how writes are confirmed.
            self._property_step(write)
        if (write.obj, write.pid) in self._recording.refused:
            return
        for element, data in _elements(write.count, write.start, write.data).items():
            key = (write.obj, write.pid, element)
            self._properties[key] = data
            self._progress.write_element(key)

    def _property_step(self, write: _PropertyWrite) -> None:
        """Note a property write, together with the one it goes on from."""
        start, count, data = write.start, write.count, write.data
        if self._progress.continues(write):
            last = self.steps.pop()
            assert last.target is not None
            start, count = last.target[2], last.target[3] + count
            data = last.data + data
        self.steps.append(
            Step(
                f"{_object_name(write.obj)} property {write.pid} element {start} "
                f"count {count}",
                data,
                target=(write.obj, write.pid, start, count),
            )
        )

    # What the device answers.

    def base(self, index: int) -> int | None:
        """Where the device placed the relative segment of object ``index``."""
        places = self._recording.values((index, _PID_TABLE_REFERENCE, 1))
        if not places:
            return None
        data = places.get(self._progress.phase(index))
        if data is None:
            allocated = [d for p, d in places.items() if p and p[0] == _ALLOCATED and d]
            data = (allocated or list(places.values()))[-1]
        return int.from_bytes(data, "big") if data else None

    def association_width(self) -> int | None:
        """The octets per link of the association table, from the size it was given."""
        for index, size in self.allocated.items():
            base = self.base(index)
            if self._object_types.get(index) != _ASSOCIATION_TABLE or base is None:
                continue
            count = int.from_bytes(self._octets(base, 2), "big")
            if count and size - 2 in (2 * count, 4 * count):
                return (size - 2) // count
        return None

    def _octets(self, start: int, count: int) -> bytes:
        return bytes(self.memory.get(key, 0) for key in range(start, start + count))

    def _next[T](self, question: object, answers: Sequence[T]) -> T:
        """The recorded answers one after the other, then the last one again and again."""
        number = self._asked.get(question, 0)
        self._asked[question] = number + 1
        return answers[min(number, len(answers) - 1)]

    def _read(self, start: int, count: int) -> bytes:
        return bytes(self._octet(key) for key in range(start, start + count))

    def _octet(self, key: int) -> int:
        octet = self._octet_told(key)
        if self.planned.get(key) == octet:
            self._note(key, octet, "held")
        return octet

    def _octet_told(self, key: int) -> int:
        lsm = self._control.status.get(key)
        if lsm is not None and (phase := self._progress.phase(lsm)):
            return self._load_state(lsm, phase)
        writes = self._progress.octets.get(key, 0)
        if key not in self.memory:
            self.unread.add(key)
        held = self.memory.get(key, 0)
        told = self._recording.octets.get((key, writes))
        if told is None or (not writes and key in self.filled):
            echo = self._recording.octet_echoes.get((key, writes))
            return held if echo is None else echo
        value = self._pick((key, writes), told, own=bool(writes))
        return held if value is None else value

    def _pick[T](
        self, question: object, told: Sequence[tuple[int, T]], *, own: bool
    ) -> T | None:
        """The recorded answer for this step: those given in it one after the other, else
        the last one from before. One from later only tells something when the device does
        not have an ``own`` value, written by this download."""
        now = self._progress.actions
        here = [value for step, value in told if step == now]
        if here:
            return self._next((question, now), here)
        earlier = [value for step, value in told if step < now]
        if earlier:
            return earlier[-1]
        return None if own else told[0][1]

    def _confirmed(self, start: int, data: bytes) -> bytes:
        """The answer to a memory write just taken."""
        writes = self._progress.octets
        echoes = self._recording.octet_echoes
        return bytes(
            echoes.get((key, writes.get(key, 0)), octet)
            for key, octet in enumerate(data, start)
        )

    def _load_state(self, index: int, phase: tuple[int, int]) -> int:
        told = self._recording.states.get((index, phase))
        if not told:
            return _STATES[LoadEvent(phase[0])]
        return self._next((index, phase), told)

    def _property(
        self, obj: ObjectKey, pid: int, element: int, *, echo: bool = False
    ) -> bytes | None:
        phase = self._progress.phase(obj)
        if pid == _PID_LOAD_STATE_CONTROL and isinstance(obj, int) and phase:
            return bytes([self._load_state(obj, phase)])
        key = (obj, pid, element)
        writes = self._progress.elements.get(key, 0)
        told = None if echo else self._recording.told(key, phase, writes)
        if told is not None:
            value = self._pick((key, phase, writes), told, own=bool(writes))
            return self._properties[key] if writes and value is None else value
        if key in self._properties:
            other = self._recording.element_echo(key, phase, writes)
            return self._properties[key] if other is None else other
        if key in self._earlier:
            return self._earlier[key]
        recorded = self._recording.values(key)
        if recorded:
            alike = [
                value
                for other, value in recorded.items()
                if other and phase and other[0] == phase[0]
            ]
            return (alike or list(recorded.values()))[-1]
        if pid == _PID_OBJECT_TYPE and isinstance(obj, int):
            object_type = self._object_types.get(obj)
            return None if object_type is None else object_type.to_bytes(2, "big")
        self.unanswered[f"property {_object_name(obj, short=True)}/{pid}"] = None
        return None

    def _values(
        self, obj: ObjectKey, pid: int, count: int, start: int, *, echo: bool = False
    ) -> bytes | None:
        elements = [
            self._property(obj, pid, start + n, echo=echo) for n in range(count)
        ]
        found = [data for data in elements if data is not None]
        return b"".join(found) if len(found) == len(elements) else None

    def _property_response(
        self, index: int, pid: int, count: int, start: int, *, echo: bool = False
    ) -> PropertyValueResponse:
        data = self._values(index, pid, count, start, echo=echo)
        if data is None:
            return PropertyValueResponse(index, pid, 0, start, b"")
        return PropertyValueResponse(index, pid, count, start, data)

    def _ext_property_response(
        self, asked: PropertyExtValueRead
    ) -> PropertyExtValueResponse:
        obj = (asked.interface_object_type, asked.object_instance)
        data = self._values(obj, asked.property_id, asked.nr_of_elem, asked.start_index)
        return PropertyExtValueResponse(
            interface_object_type=asked.interface_object_type,
            object_instance=asked.object_instance,
            property_id=asked.property_id,
            nr_of_elem=0 if data is None else asked.nr_of_elem,
            start_index=asked.start_index,
            data=data or b"",
        )

    def _description(self, index: int, pid: int) -> PropertyDescriptionResponse:
        known = self._recording.descriptions.get((index, pid))
        if known is not None:
            return known
        if (
            pid == _PID_TABLE
            and self._object_types.get(index) == _ASSOCIATION_TABLE
            and self._association_width is not None
        ):
            width: int | None = self._association_width
        else:
            width = self._width(index, pid)
        if width is None:
            return PropertyDescriptionResponse(index, pid, max_count=0)
        return PropertyDescriptionResponse(
            index, pid, type_=_GENERIC + width, max_count=_MANY
        )

    def _ext_description(
        self, asked: PropertyExtDescriptionRead
    ) -> PropertyExtDescriptionResponse:
        obj = (asked.interface_object_type, asked.object_instance)
        width = self._width(obj, asked.property_id)
        return PropertyExtDescriptionResponse(
            interface_object_type=asked.interface_object_type,
            object_instance=asked.object_instance,
            property_id=asked.property_id,
            description_type=asked.description_type,
            property_index=asked.property_index,
            pdt=_GENERIC + (width or 0),
            max_nr_of_elem=0 if width is None else _MANY,
        )

    def _width(self, obj: ObjectKey, pid: int) -> int | None:
        width = self._recording.width(obj, pid)
        if width is None:
            name = _object_name(obj, short=True)
            self.unanswered[f"description of property {name}/{pid}"] = None
        return width

    def _authorize(self, key: int) -> int:
        """The level ``key`` gets: a key ETS did not present opens nothing it needed one
        for."""
        levels = self._recording.levels
        if not levels:
            self.unanswered["access level of a key"] = None
        self.level = levels.get(key, _NO_ACCESS if levels else 0)
        return self.level

    def _answer(self, payload: APCI) -> APCI:
        match payload:
            case PropertyValueRead():
                return self._property_response(
                    payload.object_index,
                    payload.property_id,
                    payload.count,
                    payload.start_index,
                )
            case PropertyValueWrite():
                index, pid = payload.object_index, payload.property_id
                refused = (index, pid) in self._recording.refused
                count = 0 if refused else payload.count
                return self._property_response(
                    index, pid, count, payload.start_index, echo=True
                )
            case PropertyExtValueWriteCon():
                obj = (payload.interface_object_type, payload.object_instance)
                code = self._recording.refused.get((obj, payload.property_id))
                return PropertyExtValueWriteConRes(
                    interface_object_type=payload.interface_object_type,
                    object_instance=payload.object_instance,
                    property_id=payload.property_id,
                    return_code=code or ReturnCode.E_SUCCESS,
                    nr_of_elem=payload.nr_of_elem,
                    start_index=payload.start_index,
                )
            case PropertyExtValueRead():
                return self._ext_property_response(payload)
            case PropertyExtDescriptionRead():
                known = self._recording.reply(payload)
                return known or self._ext_description(payload)
            case PropertyDescriptionRead():
                return self._description(payload.object_index, payload.property_id)
            case MemoryRead():
                data = self._read(_address(payload), payload.count)
                return MemoryResponse(payload.address, data)
            case UserMemoryRead():
                data = self._read(_address(payload), payload.count)
                return UserMemoryResponse(payload.address, data)
            case MemoryExtendedRead():
                data = self._read(_address(payload), payload.count)
                return MemoryExtendedReadResponse(0, payload.address, data)
            case FilterTableRead():
                data = self._read(_address(payload), payload.number)
                return FilterTableResponse(payload.filter_table_address, data)
            case MemoryWrite():
                data = self._confirmed(_address(payload), payload.data)
                return MemoryResponse(payload.address, data)
            case UserMemoryWrite():
                data = self._confirmed(_address(payload), payload.data)
                return UserMemoryResponse(payload.address, data)
            case MemoryExtendedWrite():
                code = self._refusal(payload, taken=True)
                known = self._recording.reply(payload)
                if (
                    code is None
                    and isinstance(known, MemoryExtendedWriteResponse)
                    and known.return_code == _WITH_CHECKSUM
                ):
                    return known
                return MemoryExtendedWriteResponse(code or 0, payload.address)
            case FilterTableWrite():
                data = self._confirmed(_address(payload), payload.data)
                return FilterTableResponse(payload.filter_table_address, data)
            case DeviceDescriptorRead() if payload.descriptor == 0:
                return DeviceDescriptorResponse(0, self._descriptor)
            case AuthorizeRequest():
                return AuthorizeResponse(self._authorize(payload.key))
            case RestartMasterReset():
                known = self._recording.reply(payload)
                return known or RestartMasterResetResponse(0, 0)
            case _:
                known = self._recording.reply(payload)
        if known is None:
            self.unanswered[type(payload).__name__] = None
            raise ManagementConnectionError(
                f"the recording has no answer to {type(payload).__name__}"
            )
        return known


class _SimulatedManagement:
    """Stands in for xknx's management: the one device, no interface, no bus."""

    def __init__(self, address: IndividualAddress, device: SimulatedDevice) -> None:
        self._address = address
        self._device = device

    async def connect(self, address: IndividualAddress) -> SimulatedDevice:
        if address != self._address:
            raise ManagementConnectionError(f"{address} is not in the recording")
        return self._device

    async def disconnect(self, address: IndividualAddress) -> None:
        """Nothing to close."""


@dataclass
class Comparison:
    """How the device differs after the editor's download from after the ETS one."""

    # (address, editor, ETS) of octets both wrote.
    diffs: list[tuple[int, int, int]]
    # ETS wrote them, the editor neither writes them nor finds them right when it is to.
    uncovered: list[int]
    # Both leave them the same, but by way of other values.
    rewritten: list[int]
    # The editor writes others over what ETS read and left, be it for a time.
    clobber: list[int]
    # The editor writes them, ETS neither wrote nor read them.
    extra: list[int]
    # The editor reads them, ETS neither wrote nor read them: a write that depends on what
    # is there already, or a check ETS does not make.
    unread: list[int]
    # Written between other load events than ETS writes them, or on the other side of a write
    # to an octet that gets several values (a flag that stops and starts the application).
    misplaced: list[int]
    # Load events, property writes and restarts that differ: "- " only ETS, "+ " only the
    # editor.
    sequence: list[str]
    # Octets ETS wrote that the editor leaves the same.
    compared: int
    # Why the editor's download did not get to its end.
    stopped: str | None
    # The access level the editor gets and the better one ETS got.
    access: tuple[int, int] | None
    # What else the editor asked the device and the recording does not tell.
    unanswered: list[str]
    ets: SimulatedDevice
    editor: SimulatedDevice

    @property
    def matches(self) -> bool:
        return not (
            self.diffs
            or self.uncovered
            or self.rewritten
            or self.clobber
            or self.extra
            or self.unread
            or self.misplaced
            or self.sequence
            or self.stopped
            or self.access
        )


async def replay(
    exchange: Exchange,
    address: str,
    application: Application,
    image: DownloadImage,
    *,
    application2: Application | None = None,
    master: MasterData | None = None,
    scope: DownloadScope = DownloadScope.FULL,
    access_key: int = FREE_ACCESS_KEY,
) -> Comparison:
    """Download ``image`` into the recorded device, offline, and compare with ``exchange``."""
    mask = device_mask_version(application)
    control = load_control(mask)
    object_types = (
        mask_object_types(master.raw, mask, legacy=legacy_configuration(application))
        if master is not None
        else {}
    )
    recording = Recording(exchange, control)
    descriptor = int(mask.split("-")[1], 16)
    ets = SimulatedDevice(recording, control, object_types, descriptor=descriptor)
    for from_device, payload in exchange:
        if not from_device:
            ets.take(payload)
    before = _memory_before(recording, ets)
    editor = SimulatedDevice(
        recording,
        control,
        object_types,
        descriptor=descriptor,
        memory=before,
        association_width=ets.association_width(),
    )
    stopped = await _download(
        editor, address, application, image, application2, master, scope, access_key
    )
    return _compare(recording, ets, editor, stopped)


def _memory_before(recording: Recording, ets: SimulatedDevice) -> dict[int, int]:
    """The device's memory before the download. Where the recording does not tell what ETS
    replaced, it holds a value ETS did not write there: the editor reads the device first and
    leaves out what is there already, so only a write of its own can make it the same."""
    before = dict(recording.memory)
    for key in ets.written.keys() | ets.filled:
        if key in ets.filled or key not in before:
            inverse = ets.memory[key] ^ 0xFF
            written = {event.value for event in ets.events[key]}
            others = (inverse, *range(256))
            before[key] = next((o for o in others if o not in written), inverse)
    return before


@contextmanager
def _planning(device: SimulatedDevice) -> Generator[None]:
    """Tell ``device`` what a write that compares first is about to write: what it finds in
    place and leaves out counts as written, a read for another purpose does not."""
    original = DeviceProgrammer.write_memory_optimistic

    async def write(
        self: DeviceProgrammer, address: int, data: bytes, *, user: bool = False
    ) -> bool:
        start = memory_key(address, user=user and address < _USER_MEMORY_BOUNDARY)
        device.planned = dict(enumerate(data, start))
        try:
            return await original(self, address, data, user=user)
        finally:
            device.planned = {}

    DeviceProgrammer.write_memory_optimistic = write
    try:
        yield
    finally:
        DeviceProgrammer.write_memory_optimistic = original


async def _download(
    device: SimulatedDevice,
    address: str,
    application: Application,
    image: DownloadImage,
    application2: Application | None,
    master: MasterData | None,
    scope: DownloadScope,
    access_key: int,
) -> str | None:
    """Run the editor's download; returns why it stopped, ``None`` at its end."""
    # Never started, so without a connection, and its management is the simulated one.
    xknx = XKNX()
    target = IndividualAddress(address)
    xknx.management = _SimulatedManagement(target, device)  # type: ignore[assignment]
    try:
        with _planning(device):
            await download(
                xknx,
                target,
                application,
                master=master,
                image=image,
                application2=application2,
                scope=scope,
                access_key=access_key,
            )
    except (DownloadError, ManagementConnectionError) as error:
        return str(error) or type(error).__name__
    return None


def _compare(
    recording: Recording,
    ets: SimulatedDevice,
    editor: SimulatedDevice,
    stopped: str | None,
) -> Comparison:
    result = Comparison(
        diffs=[],
        uncovered=[],
        rewritten=[],
        clobber=[],
        extra=[],
        unread=sorted(editor.unread - editor.written.keys()),
        misplaced=[],
        sequence=_sequence(ets.steps, editor.steps),
        compared=0,
        stopped=stopped,
        access=_access(recording, editor),
        unanswered=list(editor.unanswered),
        ets=ets,
        editor=editor,
    )
    # The steps only compare when both count the same load events.
    in_step = _boundaries(ets.steps) == _boundaries(editor.steps)
    pairs: dict[int, list[tuple[Event, Event]]] = {}
    for key in sorted(ets.events.keys() | editor.events.keys()):
        theirs, ours = ets.events.get(key, []), editor.events.get(key, [])
        seen = recording.seen.get(key, ())
        paired = _pair(theirs, ours, seen, in_step=in_step)
        if not theirs:
            if paired is None:
                known = key in recording.memory
                (result.clobber if known else result.extra).append(key)
            continue
        if not ours:
            result.uncovered.append(key)
            continue
        result.compared += 1
        if editor.memory[key] != ets.memory[key]:
            result.diffs.append((key, editor.memory[key], ets.memory[key]))
        elif paired is not None:
            pairs[key] = paired
        elif _values(theirs) == _values(ours):
            result.misplaced.append(key)
        else:
            result.rewritten.append(key)
    if in_step:
        result.misplaced = sorted({*result.misplaced, *_out_of_order(pairs)})
    return result


def _values(events: Iterable[Event]) -> list[int]:
    """The values an octet got, a repeated one once."""
    values: list[int] = []
    for event in events:
        if not values or values[-1] != event.value:
            values.append(event.value)
    return values


def _pair(
    theirs: Sequence[Event],
    ours: Sequence[Event],
    seen: Iterable[tuple[int, int, int]],
    *,
    in_step: bool,
) -> list[tuple[Event, Event]] | None:
    """The writes of an octet by ETS, each with the editor's of the same value in the same
    step; ``None`` when they do not go together.

    The editor may write what ETS saw to be there already, and may find a value there that it
    would write otherwise."""
    if not in_step:
        theirs, ours = _merged(theirs), _merged(ours)
    pairs: list[tuple[Event, Event]] = []
    position = 0
    for event in ours:
        other = theirs[position] if position < len(theirs) else None
        if (
            other is not None
            and other.value == event.value
            and (other.step == event.step or not in_step)
        ):
            pairs.append((other, event))
            position += 1
            continue
        if event.how == "held":
            continue
        before = theirs[position - 1] if position else None
        if not any(
            value == event.value
            and (before is None or (writes >= before.last and step >= before.step))
            and (other is None or (writes < other.first and step <= other.step))
            and (step <= event.step or not in_step)
            for writes, step, value in seen
        ):
            return None
    return pairs if position == len(theirs) else None


def _merged(events: Iterable[Event]) -> list[Event]:
    """``events`` with a value repeated in another step as one."""
    merged: list[Event] = []
    for event in events:
        if merged and merged[-1].value == event.value:
            merged[-1] = replace(merged[-1], last=event.last)
        else:
            merged.append(event)
    return merged


def _access(recording: Recording, editor: SimulatedDevice) -> tuple[int, int] | None:
    """The access level the editor ends up with and ETS's, when that is better."""
    theirs, ours = recording.level, editor.level
    if theirs is None:
        return None
    if ours is None:
        # A device takes who presents no key like one with the free key.
        ours = theirs if recording.key == FREE_ACCESS_KEY else _NO_ACCESS
    return (ours, theirs) if ours > theirs else None


def _out_of_order(pairs: Mapping[int, list[tuple[Event, Event]]]) -> set[int]:
    """The octets written on the other side of a write to one that gets several values, such
    as the flag that stops and starts an application."""
    several: list[tuple[int, int, int]] = []
    single: dict[int, tuple[Event, Event]] = {}
    for key, paired in pairs.items():
        writes = [pair for pair in paired if pair[0].how != "filled"]
        if len(writes) > 1:
            several += [(ets.time, editor.time, key) for ets, editor in writes]
        elif writes:
            single[key] = writes[0]
    by_ets = sorted(several)
    by_editor = sorted(several, key=lambda write: write[1])
    if by_ets != by_editor:
        return {
            write[2]
            for pair in zip(by_ets, by_editor, strict=True)
            if pair[0] != pair[1]
            for write in pair
        }
    ets_times = [write[0] for write in by_ets]
    editor_times = [write[1] for write in by_editor]
    return {
        key
        for key, (ets, editor) in single.items()
        if bisect(ets_times, ets.time) != bisect(editor_times, editor.time)
    }


def _boundaries(steps: Iterable[Step]) -> list[str]:
    return [str(step) for step in steps if step.boundary]


def _sequence(ets: Sequence[Step], editor: Sequence[Step]) -> list[str]:
    theirs, ours = [str(step) for step in ets], [str(step) for step in editor]
    matcher = difflib.SequenceMatcher(None, theirs, ours, autojunk=False)
    lines: list[str] = []
    for tag, first, last, start, end in matcher.get_opcodes():
        if tag != "equal":
            lines += [f"- {text}" for text in theirs[first:last]]
            lines += [f"+ {text}" for text in ours[start:end]]
    return lines
