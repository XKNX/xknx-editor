"""Read-only pre-flight check: what a download would change on the device.

Before writing anything, walk the resolved Load Procedure and, for every control
that would write, read the device's current bytes and compare them against the
data the download would write. Nothing is written and no load state is changed -
only reads (memory, properties, table references, object lookup) happen, plus the
procedure's own compare controls, which act as a fingerprint gate.

The resulting :class:`PreflightReport` lists, per memory segment and per property,
how many bytes would change (and the changed ranges), so an operator can confirm a
download does what they expect before committing it to hardware. It also tells the load
states of the device's parts: after an unload, or a download that ended before its end, the
device can hold every byte and still not run them.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .load_state import LoadState
from .tables import GroupTableContents


@dataclass(frozen=True, slots=True)
class ByteRange:
    """A contiguous run of changed bytes within a diff, by offset from its start."""

    start: int
    length: int


def _changed_ranges(current: bytes, planned: bytes) -> tuple[ByteRange, ...]:
    """Return the contiguous runs where ``planned`` differs from ``current``.

    The device's length is authoritative: beyond it, a planned octet counts as a
    change only when it is non-zero. Trailing zero padding (a property carried at
    its maximum element size while the device stores a shorter value) is therefore
    not reported as a change. Memory the device did not return is told by
    :attr:`SegmentDiff.unread_bytes`.
    """
    ranges: list[ByteRange] = []
    run_start: int | None = None
    for offset in range(len(planned)):
        if offset < len(current):
            differs = current[offset] != planned[offset]
        else:
            differs = planned[offset] != 0
        if differs and run_start is None:
            run_start = offset
        elif not differs and run_start is not None:
            ranges.append(ByteRange(run_start, offset - run_start))
            run_start = None
    if run_start is not None:
        ranges.append(ByteRange(run_start, len(planned) - run_start))
    return tuple(ranges)


# The user memory is an address space of its own (A_UserMemory services, 20-bit addresses):
# where memory addresses of both spaces are kept by address (``device_written``, the runtime
# and parameter maps of a preflight's view), a user memory address is kept above every address
# of the standard memory (24 bits at most), so the two never meet.
USER_MEMORY_KEY = 1 << 24
# A coupler's filter table is another address space of its own (A_FilterTable services, 16-bit
# addresses), kept above the user memory's keys.
FILTER_TABLE_KEY = 1 << 25
# The relative segments of each interface object (System B) are an address space of their own
# too: the product gives an octet's offset, only the device knows its address. They are kept
# above the filter table's keys, one range of this size per object index.
RELATIVE_MEMORY_KEY = 1 << 26


def memory_key(
    address: int,
    *,
    user: bool = False,
    filter_table: bool = False,
    relative_object: int | None = None,
) -> int:
    """The key of ``address`` (of the user memory with ``user``, of a coupler's filter table
    with ``filter_table``, an offset in the relative memory of the object with the index
    ``relative_object``) among memory addresses of all spaces (see ``USER_MEMORY_KEY``)."""
    if relative_object is not None:
        return address + RELATIVE_MEMORY_KEY * (relative_object + 1)
    if filter_table:
        return address + FILTER_TABLE_KEY
    return address + USER_MEMORY_KEY if user else address


@dataclass(frozen=True, slots=True)
class SegmentDiff:
    """The current versus planned bytes for one memory write."""

    address: int
    current: bytes
    planned: bytes
    # A step of the procedure, not a setting: the procedure writes this memory more than once
    # with different inline data (e.g. a download handshake flag set to 01 at the start and 02
    # at the end), so the device can never hold what one of the writes plans.
    procedure_step: bool = False
    configuration: bool = False
    # Offsets (from ``address``) of the bytes that belong to a group communication table (the
    # group address, association or group object table): configuration, as a parameter's.
    table_bytes: frozenset[int] = frozenset()
    # Offsets of the flag bytes of group objects not in use: their communication bit is off
    # in the device and in the download, so the object neither sends nor receives either
    # way, and the rest of the flags does not matter.
    unused_object_flags: frozenset[int] = frozenset()
    # Offsets of octets a full download writes from the product data and a partial download
    # from the application (a group object table's object count): no setting changes them.
    corrected_bytes: frozenset[int] = frozenset()
    # A write in the user memory (``AddressSpace="User"``), not in the standard memory.
    user_memory: bool = False
    # A write in a coupler's filter table (``AddressSpace="LcFilter"``), not in the standard
    # memory.
    filter_table: bool = False
    # Where a write in a relative segment lies for the product: the index of the segment's
    # object and the offset there. ``address`` is where the device keeps it (the offset when
    # it has no segment there yet).
    relative_address: tuple[int, int] | None = None
    # The interface object type a relative segment belongs to (1, 2 and 9: the group address,
    # association and group object table), ``None`` for an absolute one or when not known.
    object_type: int | None = None

    @property
    def unread_bytes(self) -> int:
        """Number of planned octets the device returned nothing for (a segment smaller than the
        planned data, or none at all): they were not compared, also where ``planned`` is zero
        and so shows no change. A step of the procedure tells nothing either way."""
        if self.procedure_step:
            return 0
        return max(0, len(self.planned) - len(self.current))

    @property
    def space(self) -> str:
        """The address space the write is in, as plain text for a summary or an export."""
        if self.filter_table:
            return "filter table"
        return "user memory" if self.user_memory else "memory"

    def memory_key(self, offset: int) -> int:
        """The key (see :func:`memory_key`) of the byte at ``offset`` from ``address``."""
        return memory_key(
            self.address + offset,
            user=self.user_memory,
            filter_table=self.filter_table,
        )

    def parameter_key(self, offset: int) -> int:
        """The key of the byte at ``offset`` from ``address`` as the product's parameters have
        it: by object and offset in a relative segment, else its :meth:`memory_key`."""
        if self.relative_address is None:
            return self.memory_key(offset)
        index, start = self.relative_address
        return memory_key(start + offset, relative_object=index)

    @property
    def changed_ranges(self) -> tuple[ByteRange, ...]:
        """Contiguous runs (offset from ``address``) that would change."""
        return _changed_ranges(self.current, self.planned)

    @property
    def changed_bytes(self) -> int:
        """Number of bytes that would change."""
        return sum(r.length for r in self.changed_ranges)

    @property
    def changed(self) -> bool:
        """Whether this write would change anything."""
        return self.changed_bytes > 0


@dataclass(frozen=True, slots=True)
class PropertyDiff:
    """The current versus planned bytes for one property write."""

    object_index: int
    property_id: int
    current: bytes
    planned: bytes
    # Set for a property addressed by object type over the extended property services.
    object_type: int | None = None
    # A step of the procedure, not a setting: the procedure writes this property more than once
    # with different values (e.g. a download handshake the device resets afterwards), or it is
    # the device's own record of the segments loaded (the MCB, whose CRCs the device computes),
    # so the device can never hold what one of the writes plans.
    procedure_step: bool = False
    # The procedure's own fixed value (its inline data), which no parameter of the application
    # sets: the default of the mask or the product. The device's application may keep the
    # setting itself (e.g. among its parameters in memory, written after the property), so a
    # device can differ from it after a download as well.
    fixed: bool = False
    # Where the application's parameters have this value: the property, as they address it
    # (object index, object type, property id, occurrence), and the offset of the first octet
    # there. ``None`` when no parameter is stored in the property.
    parameter_place: tuple[tuple[int | None, int | None, int, int], int] | None = None

    @property
    def object_label(self) -> str:
        """The object as shown: its index, or ``type N`` when addressed by type."""
        if self.object_type is not None:
            return f"type {self.object_type}"
        return str(self.object_index)

    @property
    def unread_bytes(self) -> int:
        """Number of planned octets not compared because the device returned no value at all: it
        answers a property it lacks, or keeps to itself, with no elements. A shorter value is
        compared (see :func:`_changed_ranges`), and a step of the procedure tells nothing
        either way."""
        return 0 if self.current or self.procedure_step else len(self.planned)

    @property
    def changed_ranges(self) -> tuple[ByteRange, ...]:
        """Contiguous runs (element offset) that would change."""
        return _changed_ranges(self.current, self.planned)

    @property
    def changed_bytes(self) -> int:
        """Number of bytes that would change."""
        return sum(r.length for r in self.changed_ranges)

    @property
    def changed(self) -> bool:
        """Whether this write would change anything."""
        return self.changed_bytes > 0


@dataclass(frozen=True, slots=True)
class FunctionCall:
    """A function property the download calls. A preview does not call it, as a call can change
    the device, so it cannot tell whether the device already holds what the call sets."""

    property_id: int
    # As the procedure addresses the object: by its index, or by its type and the number of
    # the object among those of the type, from zero.
    object_index: int | None = None
    object_type: int | None = None
    occurrence: int = 0

    @property
    def object_label(self) -> str:
        """The object as shown: its index, or ``type N`` when addressed by type, with
        ``#2`` for the second object of the type and so on."""
        if self.object_index is not None:
            return str(self.object_index)
        number = f" #{self.occurrence + 1}" if self.occurrence else ""
        return f"type {self.object_type}{number}"


@dataclass(frozen=True, slots=True)
class ExceededCapacity:
    """A property the device holds fewer elements in than the download writes: the download
    refuses to start, so the writes past the end are not compared."""

    object_index: int
    property_id: int
    # The last element the download writes, and the last one the device has room for.
    planned: int
    capacity: int

    def __str__(self) -> str:
        return (
            f"holds at most {self.capacity} elements in object {self.object_index} "
            f"property {self.property_id}, the download writes {self.planned}"
        )


class LoadablePart(Enum):
    """The parts of a device whose load state a preview tells, in the order it lists them."""

    APPLICATION_PROGRAM = "application_program"
    ADDRESS_TABLE = "address_table"
    ASSOCIATION_TABLE = "association_table"
    GROUP_OBJECT_TABLE = "group_object_table"
    # Of a coupler: which group addresses it passes on.
    FILTER_TABLE = "filter_table"

    @property
    def label(self) -> str:
        """The part as plain text for a summary or an export."""
        return self.value.replace("_", " ")


@dataclass(frozen=True, slots=True)
class PartLoadState:
    """The load state of a part the full download loads; ``None`` when the device did not
    tell it (no answer, or a mask whose load states are not read, such as 0700)."""

    part: LoadablePart
    state: LoadState | None


@dataclass(frozen=True, slots=True)
class PreflightReport:
    """The full set of changes a download would make, without making them."""

    segments: tuple[SegmentDiff, ...]
    properties: tuple[PropertyDiff, ...]
    # Absolute memory addresses whose device value changed between two reads during the
    # preview, i.e. the firmware is writing them itself at runtime. A difference there is
    # not a real configuration change and should be classified as device-managed. A user
    # memory address is kept by its :func:`memory_key`.
    device_written: frozenset[int] = frozenset()
    # The parts the full download loads, with the load state the device tells. Empty for an
    # unload, and for a device without load states (BCU 1).
    load_states: tuple[PartLoadState, ...] = ()
    # What the download writes to the group tables, whatever the scope; ``None`` when the image
    # does not tell.
    planned_tables: GroupTableContents | None = None
    # What the device holds there, read as far as its tables count when the caller asked for it
    # (see ``read_more`` of ``preflight``): the diffs leave out what the device has more.
    device_tables: GroupTableContents | None = None
    # The function properties the download calls, each once: not compared.
    function_calls: tuple[FunctionCall, ...] = ()
    # The properties the device has too little room in: a download is refused before it writes
    # anything. The rest of the report tells what it would change otherwise.
    exceeded_capacities: tuple[ExceededCapacity, ...] = ()

    @property
    def nothing_compared(self) -> bool:
        """Whether no octet at all was compared: no sign of a match."""
        return not any(diff.current for diff in (*self.segments, *self.properties))

    @property
    def unread_segments(self) -> tuple[SegmentDiff, ...]:
        """The memory writes the device did not return all octets of."""
        return tuple(s for s in self.segments if s.unread_bytes)

    @property
    def unread_properties(self) -> tuple[PropertyDiff, ...]:
        """The property writes the device did not return the property for."""
        return tuple(p for p in self.properties if p.unread_bytes)

    @property
    def incomplete(self) -> bool:
        """Whether some of what the download writes or calls was not compared."""
        return bool(
            self.unread_segments
            or self.unread_properties
            or self.function_calls
            or self.exceeded_capacities
        )

    @property
    def not_loaded(self) -> tuple[PartLoadState, ...]:
        """The parts the device tells are not loaded: it does not run the configuration, even
        with every byte as planned. A full download loads them."""
        return tuple(
            p for p in self.load_states if p.state not in (None, LoadState.LOADED)
        )

    @property
    def load_state_unknown(self) -> tuple[LoadablePart, ...]:
        """The parts the device did not tell the load state of."""
        return tuple(p.part for p in self.load_states if p.state is None)

    @property
    def changed_segments(self) -> tuple[SegmentDiff, ...]:
        """The memory writes that would actually change bytes."""
        return tuple(s for s in self.segments if s.changed)

    @property
    def changed_properties(self) -> tuple[PropertyDiff, ...]:
        """The property writes that would actually change bytes."""
        return tuple(p for p in self.properties if p.changed)

    @property
    def total_changed_bytes(self) -> int:
        """Total number of bytes that would change across all writes."""
        return sum(s.changed_bytes for s in self.segments) + sum(
            p.changed_bytes for p in self.properties
        )

    @property
    def has_changes(self) -> bool:
        """Whether the download would change any byte on the device. A device without changes
        still needs a full download when a part is :attr:`not_loaded`."""
        return self.total_changed_bytes > 0

    def summary(self) -> str:
        """Return a human readable, multi-line summary of the pending changes.

        Only locations that would actually change are listed; unchanged segments and
        properties are collapsed into a trailing count rather than enumerated, so the
        output stays compact even on a device with many memory segments.
        """
        changed_segments = self.changed_segments
        changed_properties = self.changed_properties
        lines = [
            f"Pre-flight: {self.total_changed_bytes} byte(s) would change "
            f"({len(changed_segments)} memory segment(s), "
            f"{len(changed_properties)} property write(s))."
        ]
        for exceeded in self.exceeded_capacities:
            lines.append(f"  download refused: the device {exceeded}")
        if self.not_loaded:
            parts = ", ".join(
                f"{p.part.label} ({p.state.name.lower().replace('_', ' ')})"
                for p in self.not_loaded
                if p.state is not None
            )
            lines.append(f"  not loaded: {parts}; the device needs a full download")
        if self.load_state_unknown:
            unknown = ", ".join(part.label for part in self.load_state_unknown)
            lines.append(f"  load state unknown: {unknown}")
        if self.nothing_compared:
            lines.append("  nothing was compared")
        for segment in self.unread_segments:
            lines.append(
                f"  not compared: {segment.unread_bytes}/{len(segment.planned)} of "
                f"{segment.space} {segment.address:#06x}, not read from the device"
            )
        for prop in self.unread_properties:
            lines.append(
                f"  not compared: object {prop.object_label} property "
                f"{prop.property_id}, not read from the device"
            )
        for call in self.function_calls:
            lines.append(
                f"  not compared: object {call.object_label} function property "
                f"{call.property_id}, only a download calls it"
            )
        for segment in changed_segments:
            lines.append(
                f"  {segment.space} {segment.address:#06x}: "
                f"{segment.changed_bytes}/{len(segment.planned)} changed"
                + (" (procedure step)" if segment.procedure_step else "")
            )
        for prop in changed_properties:
            lines.append(
                f"  object {prop.object_label} property {prop.property_id}: "
                f"{prop.changed_bytes}/{len(prop.planned)} changed"
                + (
                    " (procedure step)"
                    if prop.procedure_step
                    else " (fixed value)"
                    if prop.fixed
                    else ""
                )
            )
        unchanged = sum(
            not diff.changed and not diff.unread_bytes
            for diff in (*self.segments, *self.properties)
        )
        if unchanged:
            lines.append(f"  ({unchanged} unchanged location(s) omitted)")
        return "\n".join(lines)
