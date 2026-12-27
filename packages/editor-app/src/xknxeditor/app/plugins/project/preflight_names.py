"""What the differences a programming test finds mean: which setting, which link and which group
object differs, with the device's and the project's value of each.

A test compares octets (:class:`~xknxeditor.download.preflight.PreflightReport`).
:func:`project_under_test` keeps what the project says about them when the test starts, cheaply;
:func:`explain` turns the configured differences (``PREFLIGHT_CONFIG`` of
:mod:`xknxeditor.app.programming`, whose classes stay as they are) into :class:`Differences`. A setting
is only named where the download writes its value; a difference that belongs to nothing known is
listed as such, with its octets. Without ImGui: the result window, its exported text and the MCP
tools show the same.
"""

from __future__ import annotations

import logging
import sys
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from itertools import accumulate, groupby
from typing import TYPE_CHECKING, Literal

from xknxeditor.app.device import com_object_display_name
from xknxeditor.app.plugins.project.device_diff import walk_parameters
from xknxeditor.app.programming import (
    PREFLIGHT_CONFIG,
    preflight_property_category,
    preflight_segment_ranges,
    segment_keys,
)
from xknxeditor.download.preflight import PropertyDiff, SegmentDiff
from xknxeditor.download.tables import COMMUNICATION_FLAG, SEGMENT_SELECTOR_BIT
from xknxeditor.prod.parser_v2.encode import MemWrite
from xknxeditor.prod.parser_v2.ui import UiParameterBlock, UiTab
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.download.preflight import PreflightReport
    from xknxeditor.download.tables import GroupLink, GroupTableContents
    from xknxeditor.prod.parser_v2.encode import WrittenField, WrittenFields
    from xknxeditor.prod.parser_v2.ui import UiNode, UiParameter

logger = logging.getLogger(__name__)

# The interface object types of the group tables (System B keeps one relative segment in each).
_ADDRESS_TABLE = 1
_ASSOCIATION_TABLE = 2
_GROUP_OBJECT_TABLE = 9


@dataclass(frozen=True, slots=True)
class TestedProject:
    """What the project says about a device's memory, kept when a test starts: it can be edited
    while the test runs or its result is shown. An empty one names nothing."""

    # Not a test case, whatever pytest makes of the name.
    __test__ = False

    fields: WrittenFields | None = None
    # The memory key of the first octet of each code segment.
    segments: Mapping[str, int] = field(default_factory=dict[str, int])
    # The parameter view, whose nodes are never changed.
    view: Sequence[UiNode] = ()
    # The group objects in use, by number.
    objects: Mapping[int, str] = field(default_factory=dict[int, str])
    # The names of the application's own group objects that are not in use, where the number
    # has only one, and every number an object is known to have.
    unused_objects: Mapping[int, str] = field(default_factory=dict[int, str])
    object_numbers: AbstractSet[int] = frozenset()
    # How the project writes group addresses, and the names it has for them.
    style: GroupAddressStyle = GroupAddressStyle.THREE_LEVEL
    address_names: Mapping[int, str] = field(default_factory=dict[int, str])

    def address(self, group_address: int) -> str:
        """``group_address`` as the project writes it."""
        return format_ga(group_address, self.style)


@dataclass(frozen=True, slots=True)
class SettingDifference:
    """A parameter the device holds another value of."""

    parameter: UiParameter
    # The channel and pages the parameter is on, outermost first.
    path: tuple[str, ...]
    # Whether the parameter view shows it; the download writes some it does not.
    shown: bool
    # The value the device's octets stand for, ``None`` when they are none of the parameter's
    # or were not read.
    device_value: str | None
    # The parameter's bits in the device ("" when not read) and in the download, in hex.
    device_bits: str
    planned_bits: str
    # Whether the bits are not all the setting has: the download writes no more of it, or
    # another setting over some of them. ``device_value`` is ``None`` then.
    partly: bool
    # The place in memory belongs to other settings too: a device set up otherwise holds
    # another one's value there.
    shared: bool

    @property
    def project_value(self) -> str:
        return self.parameter.value

    @property
    def reason(self) -> Literal["not_read", "partly", "invalid"] | None:
        """Why there is no ``device_value``: the device did not return it, only a part of it
        is known, or its bits are no value of the parameter."""
        if self.device_value is not None:
            return None
        if not self.device_bits:
            return "not_read"
        return "partly" if self.partly else "invalid"


@dataclass(frozen=True, slots=True)
class LinkDifference:
    """A group address linked to a group object only in the device or only in the project, or
    sent on in only one of them. ``None``: not linked there, else whether the object sends on
    it. Without a group object: an address in the device's table nothing is linked to."""

    group_address: int
    number: int | None
    # The object's name; "" when the project knows none.
    name: str
    in_device: bool | None
    in_project: bool | None


@dataclass(frozen=True, slots=True)
class ObjectDifference:
    """A group object whose flags, priority or size differ: the two octets of its record in the
    group object table, without what is no setting."""

    number: int
    name: str
    device: tuple[int, int]
    project: tuple[int, int]
    # Bit 5 of the flags is "read on initialisation" (System B); elsewhere it belongs to the
    # product.
    read_on_init: bool


@dataclass(frozen=True, slots=True)
class UnassignedBytes:
    """Octets that differ and belong to no setting, link or group object known."""

    location: SegmentDiff | PropertyDiff
    offset: int
    # Shorter than ``planned`` where the device returned no octets.
    current: bytes
    planned: bytes


@dataclass(frozen=True, slots=True)
class Differences:
    """The configured differences of a test by what they are."""

    settings: tuple[SettingDifference, ...] = ()
    links: tuple[LinkDifference, ...] = ()
    objects: tuple[ObjectDifference, ...] = ()
    unassigned: tuple[UnassignedBytes, ...] = ()

    def __len__(self) -> int:
        return (
            len(self.settings)
            + len(self.links)
            + len(self.objects)
            + len(self.unassigned)
        )


def project_under_test(
    device: Device,
    style: GroupAddressStyle = GroupAddressStyle.THREE_LEVEL,
    address_names: Mapping[int, str] | None = None,
) -> TestedProject:
    """What the project says about ``device``'s memory now; ``style`` and ``address_names`` are
    the project's. Reads the device's parameters, so it runs on the UI thread."""
    ui = device.dynamic_ui
    objects = {
        co.number: com_object_display_name(co)
        for co in device.get_visible_com_objects()
    }
    if ui is None or device.app is None:
        return TestedProject(
            objects=objects, style=style, address_names=address_names or {}
        )
    table = device.app.program.static.com_object_table
    # Not those of module definitions: an instance counts them from a base of its own.
    names: dict[int, set[str]] = {}
    for co in table.com_object if table is not None else ():
        name = "  ·  ".join(dict.fromkeys(filter(None, (co.text, co.function_text))))
        names.setdefault(co.number, set()).add(name)
    return TestedProject(
        fields=ui.written_fields(),
        segments=segment_keys(device, ui),
        view=device.get_ui(),
        objects=objects,
        unused_objects={
            number: next(iter(found))
            for number, found in names.items()
            if len(found) == 1 and number not in objects
        },
        object_numbers={*objects, *names},
        style=style,
        address_names=address_names or {},
    )


def project_tested_with(project: ProjectService, device: Device) -> TestedProject:
    """:func:`project_under_test` of a device of the open project; an empty one when that fails, as
    a test must not fail for the names: its differences are listed by their octets then."""
    try:
        return project_under_test(
            device, project.group_address_style, project.group_address_names()
        )
    except Exception:
        logger.warning("the differences of a test cannot be named", exc_info=True)
        return TestedProject()


def explain(
    report: PreflightReport,
    runtime_addresses: AbstractSet[int],
    driven_bits: Mapping[int, int],
    project: TestedProject,
) -> Differences:
    """What the configured differences of ``report`` mean in ``project``, the one the test
    started with; ``runtime_addresses`` and ``driven_bits`` as for ``classify_preflight``. If
    that fails, all of them are listed by their octets: the test has its result."""
    try:
        return _explain(report, runtime_addresses, driven_bits, project)
    except Exception:
        logger.warning("the differences of a test cannot be named", exc_info=True)
        return _explain(
            replace(report, planned_tables=None),
            runtime_addresses,
            driven_bits,
            TestedProject(),
        )


def _explain(
    report: PreflightReport,
    runtime_addresses: AbstractSet[int],
    driven_bits: Mapping[int, int],
    project: TestedProject,
) -> Differences:
    runtime = set(runtime_addresses) | report.device_written
    places = [
        *(
            _Place(s, _start(s), _configured(s, runtime, driven_bits))
            for s in report.changed_segments
        ),
        *(
            _Place(
                p,
                _start(p),
                {
                    i: _held(p, i) ^ p.planned[i]
                    for r in p.changed_ranges
                    for i in range(r.start, r.start + r.length)
                },
            )
            for p in report.changed_properties
            if preflight_property_category(p) == PREFLIGHT_CONFIG
        ),
    ]
    places = [place for place in places if place.bits]
    if not places:
        return Differences()
    settings = _settings(report, places, project)
    objects = _objects(report, places, project)
    links = _links(report, places, project)
    return Differences(
        settings,
        links,
        tuple(o for o in objects if not (links and _told_by_link(o, report))),
        tuple(_unassigned(places)),
    )


@dataclass(slots=True)
class _Place:
    """A location of the report with the bits that differ and are not explained yet."""

    diff: SegmentDiff | PropertyDiff
    # Where its first octet is for the parameters: a memory key, or the offset in the property.
    start: int
    # The bits by the offset of their octet, ascending.
    bits: dict[int, int]

    def explained(self, offset: int, bits: int = 0xFF) -> None:
        """Take ``bits`` of the octet at ``offset`` out."""
        if left := self.bits.get(offset, 0) & ~bits:
            self.bits[offset] = left
        else:
            self.bits.pop(offset, None)


def _held(diff: SegmentDiff | PropertyDiff, offset: int) -> int:
    """The device's octet at ``offset``, 0 where it returned none (as the test compares it)."""
    return diff.current[offset] if offset < len(diff.current) else 0


def _configured(
    segment: SegmentDiff, runtime: AbstractSet[int], driven: Mapping[int, int]
) -> dict[int, int]:
    """The bits of ``segment`` that differ and count as configured, by the offset of their
    octet: of an octet that is configured for its parameters only the bits they write, as the
    others are defaults."""
    result: dict[int, int] = {}
    for changed, category in preflight_segment_ranges(segment, runtime, driven):
        if category != PREFLIGHT_CONFIG:
            continue
        for i in range(changed.start, changed.start + changed.length):
            bits = _held(segment, i) ^ segment.planned[i]
            if not segment.configuration and i not in segment.table_bytes:
                bits &= driven.get(segment.parameter_key(i), 0)
            result[i] = bits
    return result


# --- settings ---------------------------------------------------------------------------------


class _Octets:
    """The octets of one address space the report has, by their address for the parameters."""

    def __init__(self, diffs: Iterable[tuple[int, SegmentDiff | PropertyDiff]]) -> None:
        self._diffs = sorted(diffs, key=lambda d: d[0])
        self._starts = [start for start, _ in self._diffs]

    def _at(self, address: int) -> tuple[SegmentDiff | PropertyDiff, int] | None:
        """The last location that has the octet ``address``, and its offset there."""
        for index in range(bisect_right(self._starts, address) - 1, -1, -1):
            first, diff = self._diffs[index]
            if address - first < len(diff.planned):
                return diff, address - first
        return None

    def read(self, start: int, size: int) -> tuple[bytes | None, bytes] | None:
        """The ``size`` octets from ``start`` in the device (``None`` when it did not return
        them all) and in the download, ``None`` unless the report has them all. Octets left out
        at the end of a property's value are zeros, as the test compares them."""
        current, planned = bytearray(), bytearray()
        read = True
        while len(planned) < size:
            found = self._at(start + len(planned))
            if found is None:
                return None
            diff, offset = found
            part = diff.planned[offset : offset + size - len(planned)]
            held = diff.current[offset : offset + len(part)]
            if len(held) < len(part):
                read = read and not diff.unread_bytes
                held = held.ljust(len(part), b"\x00")
            current += held
            planned += part
        return bytes(current) if read else None, bytes(planned)


@dataclass(frozen=True, slots=True)
class _Bits:
    """What the device and the download have in the field of a setting (see
    :class:`SettingDifference`)."""

    device_value: str | None
    device_bits: str
    planned_bits: str
    partly: bool


class _Fields:
    """The fields of one address space, in the order the download writes them."""

    def __init__(self, written: WrittenFields) -> None:
        self.written = written
        # The index of each in ``written``, and its first bit in the address space.
        self.members: list[tuple[int, int]] = []
        self._by_start: list[tuple[int, int, int]] | None = None
        self._reach: list[int] = []

    def later_bits(self, n: int) -> int:
        """The bits of the ``n``-th field that fields written after it hold."""
        if self._by_start is None:
            self._by_start = sorted(
                (start, start + self.written.fields[index].written_bits, m)
                for m, (index, start) in enumerate(self.members)
            )
            # How far the fields up to each one reach.
            self._reach = list(accumulate((f[1] for f in self._by_start), max))
        index, start = self.members[n]
        size = self.written.fields[index].written_bits
        bits = 0
        at = bisect_left(self._by_start, (start + size,)) - 1
        while at >= 0 and self._reach[at] > start:
            first, end, m = self._by_start[at]
            low, high = max(first - start, 0), min(end - start, size)
            if m > n and low < high:
                bits |= (1 << (size - low)) - (1 << (size - high))
            at -= 1
        return bits


def _settings(
    report: PreflightReport, places: Sequence[_Place], project: TestedProject
) -> tuple[SettingDifference, ...]:
    """The settings whose bits differ; the octets they explain are taken from ``places``."""
    written = project.fields
    if written is None:
        return ()
    found: dict[int, _Bits] = {}
    # The memory, and each property the parameters are stored in: an address space each.
    spaces: dict[object, list[_Place]] = {}
    for place in places:
        spaces.setdefault(_space(place.diff), []).append(place)
    fields: dict[object, _Fields] = {}
    for index, item in enumerate(written.fields):
        key = item.property_key
        if key is None:
            assert isinstance(item.write, MemWrite)
            base = project.segments.get(item.write.seg_id)
            if base is None:
                continue
            start = base * 8 + item.start_bit
        else:
            start = item.start_bit
        if key in spaces:
            if key not in fields:
                fields[key] = _Fields(written)
            fields[key].members.append((index, start))
    for space, own_fields in fields.items():
        members = own_fields.members
        diffs = [*report.segments] if space is None else [*report.properties]
        octets = _Octets(
            (_start(diff), diff)
            for diff in diffs
            if _space(diff) == space and not diff.procedure_step
        )
        changed = {
            place.start + offset: bits
            for place in spaces[space]
            for offset, bits in place.bits.items()
        }
        addresses = sorted(changed)
        # The last written field holds the bits several fields share.
        for n in range(len(members) - 1, -1, -1):
            index, start = members[n]
            item = written.fields[index]
            first, last = start // 8, (start + item.written_bits - 1) // 8
            at = bisect_left(addresses, first)
            if at >= len(addresses) or addresses[at] > last:
                continue
            own: dict[int, int] = {}
            for address in addresses[at : bisect_right(addresses, last)]:
                bits = changed[address] & _bits_at(address, start, item.written_bits)
                if bits:
                    changed[address] &= ~bits
                    own[address] = bits
            if not own:
                continue
            bits_there = _setting(own_fields, n, octets)
            if bits_there is None:
                continue
            found[index] = bits_there
            for place in spaces[space]:
                size = len(place.diff.planned)
                for address, bits in own.items():
                    if 0 <= address - place.start < size:
                        place.explained(address - place.start, bits)
    if not found:
        return ()
    return _named(
        written, [(written.fields[i], found[i]) for i in sorted(found)], project.view
    )


def _space(diff: SegmentDiff | PropertyDiff) -> object:
    """The address space the parameters address ``diff`` in: ``None`` for the memory, else the
    property (as ``WrittenField.property_key``); a property no parameter is in is its own."""
    if isinstance(diff, SegmentDiff):
        return None
    return diff if diff.parameter_place is None else diff.parameter_place[0]


def _start(diff: SegmentDiff | PropertyDiff) -> int:
    """Where the first octet of ``diff`` is in its address space."""
    if isinstance(diff, SegmentDiff):
        return diff.parameter_key(0)
    return 0 if diff.parameter_place is None else diff.parameter_place[1]


def _bits_at(address: int, start: int, size: int) -> int:
    """The bits of the octet ``address`` a field of ``size`` bits from bit ``start`` has."""
    first = max(start - address * 8, 0)
    end = min(start + size - address * 8, 8)
    return (0xFF >> first) & (0xFF << (8 - end)) & 0xFF


def _setting(fields: _Fields, n: int, octets: _Octets) -> _Bits | None:
    """What the ``n``-th of ``fields`` holds, ``None`` where the download writes something else
    than the setting's value: then the octets are not its."""
    index, start = fields.members[n]
    written = fields.written
    item = written.fields[index]

    def bits(size: int) -> tuple[int | None, int] | None:
        first, end = start // 8, start + size
        data = octets.read(first, (end + 7) // 8 - first)
        if data is None:
            return None
        shift, mask = -end % 8, (1 << size) - 1
        device, planned = data
        return (
            None if device is None else int.from_bytes(device, "big") >> shift & mask,
            int.from_bytes(planned, "big") >> shift & mask,
        )

    size = item.written_bits
    held, encoded = bits(size), written.encoded(item)
    if held is None or encoded is None:
        return None
    partly = False
    device = held[0]
    if other := held[1] ^ encoded:
        if other & ~fields.later_bits(n):
            return None
        # Some of its bits are another setting's: they are no value of its own.
        partly = True
    value: str | None = None
    if device is not None and not partly:
        # The end of a field the download does not write is not in the report: raw data ends
        # before it when the device's length says so.
        rest = item.size_in_bit - size
        whole = bits(item.size_in_bit) if rest else held
        if whole is not None and whole[0] is not None:
            value = written.decoded(item, whole[0])
        else:
            value = written.decoded(item, device << rest)
            if value is None or not written.fits(item, value):
                value, partly = None, True
    digits = (size + 3) // 4
    return _Bits(
        value,
        "" if device is None else f"{device:0{digits}x}",
        f"{held[1]:0{digits}x}",
        partly,
    )


def _named(
    written: WrittenFields,
    found: Sequence[tuple[WrittenField, _Bits]],
    view: Sequence[UiNode],
) -> tuple[SettingDifference, ...]:
    """The differences with the label and the pages of the parameter view, in its order; those
    it does not show come last, in the order the download writes them."""
    wanted = {ref for item, _ in found for ref in item.ref_ids}
    hidden = set(_hidden_parameters(view))
    nodes: dict[str, tuple[int, UiParameter, tuple[str, ...]]] = {}
    for order, (parameter, path) in enumerate(walk_parameters(view, [])):
        if parameter.ref_id in wanted and parameter.ref_id not in hidden:
            # A page named as its channel is told once.
            pages = tuple(name for name, _ in groupby(path))
            nodes.setdefault(parameter.ref_id, (order, parameter, pages))
    result: list[tuple[int, SettingDifference]] = []
    for item, bits in found:
        # Of a parameter shown in several places the one whose value the download writes.
        place = next(
            (
                nodes[ref]
                for ref in item.ref_ids
                if ref in nodes and nodes[ref][1].value == item.write.value
            ),
            None,
        )
        order, parameter, path = place or (sys.maxsize, written.ui_parameter(item), ())
        result.append(
            (
                order,
                SettingDifference(
                    parameter,
                    path,
                    place is not None,
                    bits.device_value,
                    bits.device_bits,
                    bits.planned_bits,
                    bits.partly,
                    written.shares_memory(item),
                ),
            )
        )
    result.sort(key=lambda r: r[0])
    return tuple(difference for _, difference in result)


def _hidden_parameters(nodes: Iterable[UiNode]) -> Iterator[str]:
    """The parameters on pages the parameter view hides."""
    for node in nodes:
        if isinstance(node, UiParameterBlock) and node.hidden:
            yield from (p.ref_id for p, _ in walk_parameters(node.children, []))
        elif isinstance(node, (UiTab, UiParameterBlock)):
            yield from _hidden_parameters(node.children)


# --- group objects and links ------------------------------------------------------------------


def _record(
    diff: SegmentDiff, offset: int, planned: GroupTableContents | None
) -> tuple[int, int, int] | None:
    """The number of the group object whose record the octet at ``offset`` is in, the offset of
    its flags, and that of the octet from there; ``None`` for an octet outside the records of
    the group object table, or where the table is not known."""
    if diff.relative_address is not None:
        if diff.object_type != _GROUP_OBJECT_TABLE:
            return None
        # Two octets for the highest number, then two per object from 1 on.
        number, octet = divmod(diff.relative_address[1] + offset, 2)
        return (number, offset - octet, octet) if number else None
    memory = planned.memory if planned is not None else None
    if (
        memory is None
        or memory.objects is None
        or diff.user_memory
        or offset not in diff.table_bytes
    ):
        return None
    first, size, count = memory.objects
    number, octet = divmod(diff.address + offset - first, size)
    return (number, offset - octet, octet) if 0 <= number < count else None


def _objects(
    report: PreflightReport, places: Sequence[_Place], project: TestedProject
) -> tuple[ObjectDifference, ...]:
    """The group objects whose record differs; the bits they explain are taken from
    ``places``."""
    found: dict[int, ObjectDifference] = {}
    for place in places:
        diff = place.diff
        if not isinstance(diff, SegmentDiff):
            continue
        for offset in list(place.bits):
            record = _record(diff, offset, report.planned_tables)
            if record is None:
                continue
            number, at, octet = record
            if (
                octet > 1
                or at < 0
                or at + 2 > min(len(diff.current), len(diff.planned))
            ):
                continue
            system_b = diff.relative_address is not None
            masks = (0xFF if system_b else 0xFF & ~SEGMENT_SELECTOR_BIT, 0x3F)
            device, planned = (
                (data[at] & masks[0], data[at + 1] & masks[1])
                for data in (diff.current, diff.planned)
            )
            if device == planned:
                continue
            found[number] = ObjectDifference(
                number, _object_name(number, project), device, planned, system_b
            )
            place.explained(offset, masks[octet])
    return tuple(found[number] for number in sorted(found))


def _told_by_link(difference: ObjectDifference, report: PreflightReport) -> bool:
    """Whether the object only communicates on the one side that links it, which its link tells
    already. A record without flags is one of an object the device does not use."""
    device, project = difference.device, difference.project
    if (0, 0) not in (device, project) and (
        device[1] != project[1] or device[0] ^ project[0] != COMMUNICATION_FLAG
    ):
        return False
    sides: list[bool] = []
    for record, tables in (
        (device, report.device_tables),
        (project, report.planned_tables),
    ):
        if tables is None or tables.links is None:
            return False
        # An object number above 255 has only its low octet in the device's table.
        numbers = {link.group_object_number for link in tables.links}
        linked = (
            difference.number in numbers
            if tables is report.planned_tables or difference.read_on_init
            else difference.number & 0xFF in numbers
        )
        if linked != bool(record[0] & COMMUNICATION_FLAG):
            return False
        sides.append(linked)
    # Linked on neither side it has no link to tell it.
    return sides[0] != sides[1]


def _table_of(
    diff: SegmentDiff, offset: int, planned: GroupTableContents
) -> int | None:
    """The table (its interface object type) the octet at ``offset`` is in: the group address
    or the association table, else ``None``."""
    if diff.relative_address is not None:
        return diff.object_type
    if planned.memory is None or offset not in diff.table_bytes:
        return None
    address = diff.address + offset
    addresses = planned.memory.addresses
    if addresses is not None and addresses[0] <= address < addresses[1]:
        return _ADDRESS_TABLE
    if any(start <= address < end for start, end in planned.memory.associations):
        return _ASSOCIATION_TABLE
    return None


def _links(
    report: PreflightReport, places: Sequence[_Place], project: TestedProject
) -> tuple[LinkDifference, ...]:
    """The links that differ, when the group address or the association table does. They explain
    all octets of a table that differ, as one entry more moves all that follow, unless some of
    its differences cannot be told as links."""
    planned, device = report.planned_tables, report.device_tables
    if planned is None or device is None:
        return ()
    octets = [
        (place, offset, table)
        for place in places
        if isinstance(place.diff, SegmentDiff)
        for offset in place.bits
        if (table := _table_of(place.diff, offset, planned))
        in (_ADDRESS_TABLE, _ASSOCIATION_TABLE)
    ]
    if not octets:
        return ()
    links, associations_told = _link_differences(planned, device, project)
    addresses = set(planned.group_addresses) ^ set(device.group_addresses)
    addresses_told = bool(addresses) and addresses <= {x.group_address for x in links}
    for place, offset, table in octets:
        if addresses_told if table == _ADDRESS_TABLE else associations_told:
            place.explained(offset)
    return links


def _link_differences(
    planned: GroupTableContents, device: GroupTableContents, project: TestedProject
) -> tuple[tuple[LinkDifference, ...], bool]:
    """The links and addresses only one side has or sends on, and whether they tell all the
    association tables differ in."""
    result: list[LinkDifference] = []
    unused = set(device.group_addresses) - set(planned.group_addresses)
    told = planned.links is not None and device.links is not None
    if planned.links is None or device.links is None:
        result.extend(
            LinkDifference(address, None, "", None, True)
            for address in planned.group_addresses
            if address not in device.group_addresses
        )
    else:
        # A table at an absolute address has one octet per object number: the low one of a
        # number above 255.
        mask = 0xFF if planned.memory is not None else 0xFFFF
        linked = {link.group_object_number for link in planned.links}
        sharing = Counter(n & mask for n in project.object_numbers | linked)
        ours: dict[tuple[int, int], list[GroupLink]] = {}
        theirs: dict[tuple[int, int], list[GroupLink]] = {}
        for link in planned.links:
            key = (link.group_object_number & mask, link.group_address)
            ours.setdefault(key, []).append(link)
        for link in device.links:
            key = (link.group_object_number, link.group_address)
            theirs.setdefault(key, []).append(link)
            unused.discard(link.group_address)
        for key in sorted(ours.keys() | theirs.keys()):
            here, there = ours.get(key, []), theirs.get(key, [])
            if not there:
                result.extend(_link(x, project, None, x.sending) for x in here)
            elif len(here) > 1 or len(there) > 1:
                # Objects with the same octet, or a link listed twice.
                told = told and [x.sending for x in here] == [x.sending for x in there]
            elif not here or here[0].sending != there[0].sending:
                if sharing[key[0]] > 1:
                    told = False
                    continue
                known = here[0] if here else there[0]
                in_project = here[0].sending if here else None
                result.append(_link(known, project, there[0].sending, in_project))
    result.extend(
        LinkDifference(address, None, "", True, None) for address in sorted(unused)
    )
    return tuple(result), told and bool(result)


def _link(
    link: GroupLink,
    project: TestedProject,
    in_device: bool | None,
    in_project: bool | None,
) -> LinkDifference:
    number = link.group_object_number
    return LinkDifference(
        link.group_address,
        number,
        _object_name(number, project),
        in_device,
        in_project,
    )


def _object_name(number: int, project: TestedProject) -> str:
    """The name of group object ``number``; "" when none is known for certain."""
    return project.objects.get(number) or project.unused_objects.get(number, "")


# --- the rest ---------------------------------------------------------------------------------


def _unassigned(places: Iterable[_Place]) -> Iterable[UnassignedBytes]:
    """The octets nothing explained, each run of them once."""
    for place in places:
        diff = place.diff
        runs: list[list[int]] = []
        for offset in place.bits:
            if runs and offset == runs[-1][1]:
                runs[-1][1] += 1
            else:
                runs.append([offset, offset + 1])
        for start, end in runs:
            yield UnassignedBytes(
                diff, start, diff.current[start:end], diff.planned[start:end]
            )
