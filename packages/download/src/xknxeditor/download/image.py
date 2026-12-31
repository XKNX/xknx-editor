"""The download image: the data a Load Procedure writes into a device.

The image is assembled from the parsed application program. Parameter values are
encoded into their code segments (producing the memory image) and into interface
object properties. Group communication tables (address, association, group object)
are part of the segment data as well; project specific values can be supplied via
``parameter_values``.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import TYPE_CHECKING

from xknx.profile.const import ResourceObjectType

from xknxeditor.namespaces.intermediate.application_program_static_t_code_relative_segment import (
    ApplicationProgramStaticCodeRelativeSegment,
)
from xknxeditor.namespaces.intermediate.application_program_static_t_com_object_table import (
    ApplicationProgramStaticComObjectTable,
)
from xknxeditor.namespaces.intermediate.com_object_t import ComObject
from xknxeditor.namespaces.intermediate.enable_t import Enable
from xknxeditor.namespaces.intermediate.ld_ctrl_abs_segment_t import LdCtrlAbsSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import LdCtrlCompareProp
from xknxeditor.namespaces.intermediate.ld_ctrl_rel_segment_t import LdCtrlRelSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp
from xknxeditor.namespaces.intermediate.resource_addr_space_t import ResourceAddrSpace
from xknxeditor.namespaces.intermediate.resource_name_t import ResourceName
from xknxeditor.prod import Application
from xknxeditor.prod.errors import EncodingError

from .errors import DownloadError, ImageError, TooManyEntries
from .factory_image import FactoryImage, FactoryLocation
from .merge import (
    device_mask_version,
    iter_load_controls,
    procedure_parameter_refs,
    resolve_download_controls,
)
from .project_data import (
    GroupObjectLink,
    SeedDevice,
    com_object_instance_refs_from_device,
    module_instances_from_device,
    parameter_instance_refs_from_device,
    with_sending_links,
)
from .resources import (
    bcu1_association_table,
    bcu1_group_object_table,
    bcu2_association_table,
    bcu2_group_object_table,
    bundled_mask_resources,
    m112_association_table,
    m112_group_object_table,
    mask_number,
    property_group_tables,
    reserved_memory,
    segments_have_inline_checksum,
)
from .secure_config import (
    PROXY_KEPT_MEMORY,
    GroupSecurity,
    SecurityTables,
    security_tables,
)
from .tables import (
    COMMUNICATION_FLAG,
    SEGMENT_SELECTOR_BIT,
    Association,
    ComObjectDescriptor,
    GroupTableContents,
    GroupTableLimits,
    GroupTableMemory,
    association_slots,
    build_association_list,
    build_association_table,
    build_com_object_table,
    build_group_address_table,
    com_object_flag_byte,
    in_table_order,
    memory_size_code,
    size_code,
    table_links,
)
from .tables_system300 import PropertyTables, property_tables
from .tables_systemb import (
    association_table_wide,
    build_association_table_b,
    build_group_address_table_b,
    build_group_object_table_b,
    group_address_index_b,
)

# A coupler's group address filter table lives in the Router object's relative memory
# (PID_TABLE_REFERENCE), so it is written by an ``LdCtrlWriteRelMem ObjType=6``.
_ROUTER_OBJECT_TYPE = ResourceObjectType.OBJECT_ROUTER

logger = logging.getLogger(__name__)


# Fixed bytes a TP1 line coupler (mask version 091x) gets with the application's
# segment data, when the segment covers 0x010D-0x011C.
_COUPLER_BYTES = {
    0x010D: 0xFF,
    0x0112: 0xC3,
    0x0113: 0xC3,
    0x0114: 0xC3,
    0x0115: 0xC3,
    0x0116: 0x01,
    0x011A: 0xFF,
    0x011B: 0xCC,
    0x011C: 0xFF,
}


# Octets of a TP1 line coupler (mask version 091x) the device keeps itself, as the older
# coupler memory layout of the master data names them: RunError (0x010D), LcMode (0x0119)
# and LcError (0x011A). The coupler sets them back after a write (a Zennio ZSYLCCL puts its
# own mode back at 0x0119), so they need not hold what a download wrote.
_COUPLER_STATUS_BYTES = frozenset({0x010D, 0x0119, 0x011A})


def coupler_status_bytes(mask_version: str) -> frozenset[int]:
    """The absolute addresses of the octets a TP1 line coupler of ``mask_version`` keeps
    itself (its run error, mode and line error); empty for any other device."""
    version = mask_number(mask_version)
    if version is None or version & 0xFFE0 != 0x0900:
        return frozenset()
    return _COUPLER_STATUS_BYTES


def coupler_bytes(mask_version: str, base: int, size: int) -> dict[int, int]:
    """The fixed line coupler bytes an absolute segment at ``base`` of ``size`` octets gets
    with its data, by offset in the segment, where no parameter writes them; empty unless
    the device is a TP1 line coupler and the segment covers them."""
    version = mask_number(mask_version)
    if (
        version is None
        or version & 0xFFE0 != 0x0900
        or base > 0x010D
        or base + size <= 0x011C
    ):
        return {}
    return {address - base: value for address, value in _COUPLER_BYTES.items()}


def _coupler_bytes(
    mask_version: str, base: int, data: bytes, mask: bytes, initialized: bytes
) -> tuple[bytes, bytes]:
    """``data`` and ``initialized`` with the fixed line coupler bytes, for a segment
    that covers them; bytes a parameter writes (``mask``) keep its value."""
    fixed = coupler_bytes(mask_version, base, len(data))
    if not fixed:
        return data, initialized
    patched, valid = bytearray(data), bytearray(initialized)
    for offset, value in fixed.items():
        if not mask[offset]:
            patched[offset] = value
        valid[offset] = 0xFF
    return bytes(patched), bytes(valid)


def _unreserved(seed: bytes, base: int, reserved: AbstractSet[int]) -> bytes:
    """``seed`` (a segment's seed mask at ``base``) without the octets the mask reserves for
    itself (``reserved`` addresses): the download never writes them."""
    if not reserved:
        return seed
    return bytes(
        0 if base + offset in reserved else value for offset, value in enumerate(seed)
    )


if TYPE_CHECKING:
    from xknxeditor.namespaces.intermediate.application_program_static_t_code_absolute_segment import (
        ApplicationProgramStaticCodeAbsoluteSegment,
    )
    from xknxeditor.prod import MasterData
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI


@dataclass(frozen=True, slots=True)
class PackedGroupTables:
    """Where an M112 list with dynamic table management places the two group tables.

    The product data declares the address table and the association table at
    their maximum size. The download allocates only the used address table and
    starts the association table on the next octet; that one still ends where its
    ``MaxEntries`` end.
    """

    address_address: int
    address_length: int
    declared_address_size: int
    association_address: int
    association_length: int
    declared_association_address: int
    declared_association_size: int


# Applications (id prefixes) whose group tables stay where the product data declares them,
# also with DynamicTableManagement.
STATIC_GROUP_TABLES = ("M-0004_A-9019-01", "M-00A6_A-0004-10")


def dynamic_tables(application: Application) -> bool:
    """Whether the download places the group tables (``DynamicTableManagement``)."""
    program = application.program
    application_id: str = getattr(program, "id", None) or ""
    return bool(program.dynamic_table_management) and not application_id.startswith(
        STATIC_GROUP_TABLES
    )


@dataclass(frozen=True, slots=True)
class MovedTables:
    """Where a BCU2 download with dynamic table management places the group tables.

    The address table at 0116h is allocated at its used length (plus the segment's
    checksum octet) by the load state machine 1 segment. The association table starts
    after it and still ends where the load state machine 2 segment ends.
    """

    address_length: int
    association_address: int


@dataclass(frozen=True, slots=True)
class GroupTables:
    """The memory segments of the group communication tables, and where a BCU2 download
    moves them (``None``: they stay where the product data declares them)."""

    segments: list[MemorySegment]
    moved: MovedTables | None = None
    # The address of each record's flag byte in the group object table.
    object_flags: frozenset[int] = frozenset()
    contents: GroupTableContents | None = None


def _packs_group_tables(application: Application) -> bool:
    """Whether the download packs the M112 group tables (see :func:`packed_group_tables`)."""
    return dynamic_tables(application) and m112_association_table(
        application.program.mask_version
    )


def _table_segment_initialized(
    application: Application, segment_id: str, initialized: bytes
) -> bytes:
    """The seed octets a full download writes in a group table's code segment.

    The table builders supply the tables themselves. M112 tables that stay where the
    product declares them leave the rest of their segment to its data: the octets
    after the address table's and the association table's ``MaxEntries`` are
    written from the segment, as far as its mask allows. Packed tables end their
    segments. The seed around the group object table comes with the table itself
    (see :func:`_group_communication_segments`).
    """
    static = application.program.static
    com_object_table = static.com_object_table
    if (
        not m112_association_table(device_mask_version(application))
        or _packs_group_tables(application)
        or (
            com_object_table is not None and com_object_table.code_segment == segment_id
        )
    ):
        return bytes(len(initialized))
    result = bytearray(initialized)
    # The count, the device address and two octets per group address; the count
    # and two octets per association.
    for table, head in ((static.address_table, 3), (static.association_table, 1)):
        if table is None or table.code_segment != segment_id:
            continue
        start = table.offset or 0
        end = min(len(result), start + head + 2 * table.max_entries)
        result[start:end] = bytes(end - start)
    return bytes(result)


def packed_group_tables(
    application: Application, address_table_length: int
) -> PackedGroupTables | None:
    """Return the placement of the address and association tables, if packed.

    An application with ``DynamicTableManagement`` whose association flavour is
    ``AssociationTable_M112`` gets the address table at its used length and the
    association table right after it, up to the end of the association table's
    ``MaxEntries``. ``None`` without dynamic table management: both tables stay
    where the product declares them. See the resource comment in ``resources.py``.
    ``address_table_length`` includes the count octet and the device address.
    """
    if not _packs_group_tables(application):
        return None
    if address_table_length <= 0:
        return None
    static = application.program.static
    if static.code is None:
        return None
    address = static.address_table
    association = static.association_table
    if (
        address is None
        or association is None
        or address.code_segment is None
        or association.code_segment is None
        or (address.offset or 0) != 0
    ):
        return None
    segments = {segment.id: segment for segment in static.code.absolute_segment}
    address_segment = segments.get(address.code_segment)
    association_segment = segments.get(association.code_segment)
    if (
        address_segment is None
        or association_segment is None
        or address_segment.size <= 0
        or association_segment.size <= 0
    ):
        return None
    if address_table_length > address_segment.size:
        return None
    start = address_segment.address + address_table_length
    end = (
        association_segment.address
        + (association.offset or 0)
        + 1
        + 2 * association.max_entries
    )
    if start > end:
        raise TooManyEntries(
            f"the address table ({address_table_length} octets) leaves no room for "
            f"the association table before {end:#06x}"
        )
    return PackedGroupTables(
        address_address=address_segment.address,
        address_length=address_table_length,
        declared_address_size=address_segment.size,
        association_address=start,
        association_length=end - start,
        declared_association_address=association_segment.address,
        declared_association_size=association_segment.size,
    )


@dataclass(frozen=True, slots=True)
class GroupCommunication:
    """The data needed to build a device's group communication tables."""

    device_address: int
    links: Sequence[GroupObjectLink]
    # Optional explicit ``{group object number: (flag byte, size code)}``. When set,
    # the group object table uses these instead of resolving flags from the evaluated
    # UI. Recovery needs this: a device can carry objects that its stored (recoverable)
    # parameters no longer activate in the application's UI (e.g. optional channels on a
    # System B device), so the descriptors read off the device are the authoritative
    # source for re-encoding.
    group_object_descriptors: Mapping[int, tuple[int, int]] | None = None
    # For a line/backbone coupler: the pre-built group-address filter-table bitmap (see
    # :mod:`xknxeditor.download.filter_table`). When set, the image writes it into the Router
    # object's relative memory so the coupler's own ``LdCtrlWriteRelMem ObjType=6`` programs it.
    filter_table: bytes | None = None
    # The KNX Data Secure keys and accepted senders of a securely commissioned device; the download
    # writes the security tables (see :mod:`xknxeditor.download.secure_config`) from them.
    security: GroupSecurity | None = None
    domain_address: int | None = None
    repeater_present: bool = False


@dataclass(frozen=True, slots=True)
class MemorySegment:
    """A block of memory to be written at an absolute address.

    ``mask`` (when set) has one byte per data byte: ``0xFF`` for a byte to write,
    ``0x00`` for a byte to leave untouched on the device. With no mask the whole
    block is written. Masking lets a download write only the bytes it actually
    encoded, never overwriting regions it did not produce.
    """

    address: int
    data: bytes
    mask: bytes | None = None
    initialized_mask: bytes | None = None
    # ``(offset, value)`` octets a partial download writes in place of ``data``: the object
    # count of a group object table, where a full download keeps the product's octet (a
    # download of the parameters alone writes no group table at all, see ``group_table``).
    partial_octets: tuple[tuple[int, int], ...] = ()
    # A group communication table (group address, association or group object table) in
    # memory: a download of the parameters alone does not write it, one of the group
    # communication alone writes only these (see ``DownloadImage.masked_writes``).
    group_table: bool = False
    # The seed a full download writes in place of ``initialized_mask``: a code segment the
    # product gives no Mask for is written whole (its data, zeros past it), less the octets
    # the mask reserves for itself. ``None``: ``initialized_mask`` in a full download too,
    # also for a segment without Data, which the parameters alone are written to.
    whole_mask: bytes | None = None

    def __post_init__(self) -> None:
        for mask in (self.mask, self.initialized_mask, self.whole_mask):
            if mask is not None and (
                len(mask) != len(self.data) or any(b not in (0, 255) for b in mask)
            ):
                raise ImageError(
                    "memory image requires one whole-byte mask per data byte"
                )

    @property
    def end(self) -> int:
        """First address past this segment."""
        return self.address + len(self.data)

    def masked_runs(
        self,
        *,
        include_initialized: bool = False,
        partial: bool = False,
        whole: bool = False,
    ) -> list[tuple[int, bytes]]:
        """Return ``(address, data)`` for each contiguous run this segment writes.

        With no mask the whole block is one run; otherwise each maximal run of
        ``0xFF`` mask bytes becomes one write. ``partial`` applies ``partial_octets``;
        ``whole`` (with ``include_initialized``) writes the seed of a full download (see
        ``whole_mask``).
        """
        mask = self.mask
        seed = self.seed_mask(whole=whole)
        if include_initialized and seed is not None and mask is not None:
            mask = bytes(a | b for a, b in zip(mask, seed, strict=True))
        return self._runs(mask, partial)

    def seed_mask(self, *, whole: bool = False) -> bytes | None:
        """The octets of the product's seed a download writes: ``whole_mask`` for a full
        download (``whole``) where there is one, else ``initialized_mask``."""
        if whole and self.whole_mask is not None:
            return self.whole_mask
        return self.initialized_mask

    def seed_runs(
        self, *, partial: bool = False, whole: bool = False
    ) -> list[tuple[int, bytes]]:
        """Return the runs of the product's seed alone: the octets the seed writes (see
        :meth:`seed_mask`) and ``mask`` does not (``masked_runs`` with
        ``include_initialized`` less the encoded octets)."""
        seed = self.seed_mask(whole=whole)
        if self.mask is None or seed is None:
            return []
        return self._runs(
            bytes(b & ~a & 0xFF for a, b in zip(self.mask, seed, strict=True)),
            partial,
        )

    def _runs(self, mask: bytes | None, partial: bool) -> list[tuple[int, bytes]]:
        source = self.data
        if partial and self.partial_octets:
            patched = bytearray(source)
            for offset, value in self.partial_octets:
                patched[offset] = value
            source = bytes(patched)
        if mask is None:
            return [(self.address, source)] if source else []
        runs: list[tuple[int, bytes]] = []
        i, n = 0, len(source)
        while i < n:
            if mask[i]:
                j = i
                while j < n and mask[j]:
                    j += 1
                runs.append((self.address + i, bytes(source[i:j])))
                i = j
            else:
                i += 1
        return runs


@dataclass(frozen=True, slots=True)
class RelativeSegment:
    """A block written relative to an interface object's table base.

    Used by the System B model, where the group communication tables live in
    relative memory addressed through an object's table reference (resolved on
    the device at run time), keyed here by that object's interface object type.
    ``data``/``mask`` follow :class:`MemorySegment` starting at relative offset 0.
    """

    object_type: int
    data: bytes
    mask: bytes | None = None
    # The associations an association table segment encodes, to encode them in another format.
    associations: tuple[Association, ...] | None = None

    def masked_runs(self) -> list[tuple[int, bytes]]:
        """Return ``(relative offset, data)`` for each contiguous written run."""
        return MemorySegment(0, self.data, self.mask).masked_runs()


@dataclass(frozen=True, slots=True)
class PropertyValue:
    """A value to be written to an interface object property."""

    object_index: int | None
    property_id: int
    occurrence: int
    data: bytes
    element_size: int | None = None
    # The object type of an object addressed by type rather than by index.
    object_type: int | None = None
    # The bits of ``data`` a parameter value was written to; the others keep the property's base
    # (the factory contents or zeros). ``None``: all of ``data``.
    mask: bytes | None = None
    # The bytes a parameter covers, active or not: a parameters-only download writes these and
    # keeps the device's own value of the others. ``None``: all of ``data``.
    covered: bytes | None = None


@dataclass(frozen=True, slots=True)
class ObjectMemorySegment:
    """Application memory keyed by LSM index and relative offset, not object type."""

    object_index: int
    memory: MemorySegment


@dataclass(frozen=True, slots=True)
class DownloadImage:
    """The complete set of data to be written into a device."""

    segments: tuple[MemorySegment, ...]
    properties: tuple[PropertyValue, ...]
    relative_segments: tuple[RelativeSegment, ...] = ()
    # Interface object index -> the segment data whose MCB CRC covers it.
    object_segments: Mapping[int, bytes] = MappingProxyType({})
    # A line/backbone coupler's group-address filter-table bitmap. Written by the coupler's own
    # load procedure regardless of realisation: System B via ``LdCtrlWriteRelMem`` on the Router
    # object (type 6, relative memory), BCU1 via ``LdCtrlWriteMem`` in the ``LcFilter`` absolute
    # address space. A single source of truth for both write paths.
    filter_table: bytes | None = None
    application_segments: tuple[ObjectMemorySegment, ...] = ()
    # The security tables, for a device with secured group addresses.
    security_tables: SecurityTables | None = None
    # The contents the device leaves the factory with: the base of the properties the load
    # procedure writes.
    factory_image: FactoryImage | None = None
    # The values of the active parameters a ``choose`` in the load procedure tests, by
    # parameter ref id: they select the controls the procedure runs.
    procedure_parameters: Mapping[str, str] = MappingProxyType({})
    # The load controls of the device's module instances, by the merge id of their module's
    # load procedure: an ``LdCtrlMerge`` of that id runs them, each instance's in the order of
    # the instances, with its arguments applied.
    module_load_controls: Mapping[int, tuple[object, ...]] = MappingProxyType({})
    # The group communication tables of a device that holds them as properties (System 300).
    property_tables: PropertyTables | None = None
    # The memory segments of the mask (start, length), from its master data: part of the
    # image, with nothing to write unless a code segment or table covers them.
    mask_memory: tuple[tuple[int, int], ...] = ()
    # The allocations of a BCU2 download that places the group tables itself.
    moved_tables: MovedTables | None = None
    # Code segments in the device's user memory (``UserMemory``): an address space of its
    # own, which the standard memory writes (``segments``) never reach, even at the same
    # address.
    user_segments: tuple[MemorySegment, ...] = ()
    # The memory (start, end) the group communication tables at absolute addresses write.
    group_table_memory: tuple[tuple[int, int], ...] = ()
    # The address of each record's flag byte in a group object table at an absolute address.
    group_object_flag_memory: frozenset[int] = frozenset()
    # The group addresses and links the group communication tables hold; ``None`` for an image
    # without them, or one another program compiled.
    group_table_contents: GroupTableContents | None = None
    # Absolute address -> the bits of the octet the product data gives (a Mask of the code
    # segment that covers part of an octet): the download reads the octet first and writes
    # these bits only, keeping the others as the device holds them.
    bit_masks: Mapping[int, int] = MappingProxyType({})
    allocation_sizes: Mapping[int, int] = MappingProxyType({})
    # (object index, property id) of the properties the device holds a limited number of
    # elements in, which the product data do not give: before it writes anything, the
    # download refuses writes past the maximum the device describes.
    capacity_properties: frozenset[tuple[int, int]] = frozenset()

    def __post_init__(self) -> None:
        sizes = dict(self.allocation_sizes)
        if any(
            type(index) is not int
            or index not in self.object_segments
            or type(size) is not int
            or not len(self.object_segments[index]) <= size <= 0xFFFFFFFF
            for index, size in sizes.items()
        ):
            raise ImageError("invalid image allocation size")
        object.__setattr__(self, "allocation_sizes", MappingProxyType(sizes))

    def in_group_tables(self, address: int) -> bool:
        """Whether ``address`` lies in a group communication table at an absolute address."""
        return any(start <= address < end for start, end in self.group_table_memory)

    def relative_segment(self, object_type: int) -> RelativeSegment | None:
        """Return the relative segment for an interface object type, if any."""
        for segment in self.relative_segments:
            if segment.object_type == object_type:
                return segment
        return None

    @property
    def has_association_table(self) -> bool:
        """Whether the image carries a System B association table."""
        segment = self.relative_segment(ResourceObjectType.OBJECT_ASSOCIATION_TABLE)
        return segment is not None and segment.associations is not None

    def with_association_table_format(self, wide: bool) -> DownloadImage:
        """This image with its System B association table in format 1 (``wide``, two
        octets per field) or format 0 (one octet per field).

        The download rewrites the association table, so it must use at least the width
        the data needs: a device whose wide table has not been loaded yet reports
        format 0, but narrowing would drop any group object number or address index
        above 255 (e.g. OpenKNX devices with hundreds of objects)."""
        segment = self.relative_segment(ResourceObjectType.OBJECT_ASSOCIATION_TABLE)
        if segment is None or segment.associations is None:
            return self
        wide = wide or any(
            a.group_object_number > 0xFF or a.group_address_index + 1 > 0xFF
            for a in segment.associations
        )
        data = build_association_table_b(segment.associations, wide=wide)
        if data == segment.data:
            return self
        table = replace(segment, data=data, mask=b"\xff" * len(data))
        return replace(
            self,
            relative_segments=tuple(
                table if s is segment else s for s in self.relative_segments
            ),
        )

    def read(self, address: int, size: int) -> bytes:
        """Return ``size`` octets from ``address`` within a single segment.

        Load Procedure steps that reference the image by address (LoadImageMem)
        read their data through here. The requested range has to lie completely
        within one segment.
        """
        for segment in self.segments:
            if segment.address <= address and address + size <= segment.end:
                start = address - segment.address
                return segment.data[start : start + size]
        raise ImageError(
            f"no image data for address range {address:#06x}..{address + size:#06x}"
        )

    def read_optional(self, address: int, size: int) -> bytes | None:
        """Like :meth:`read` but return ``None`` when the range is not in the image."""
        try:
            return self.read(address, size)
        except ImageError:
            return None

    def masked_writes(
        self,
        address: int,
        size: int,
        *,
        include_initialized: bool = False,
        partial: bool = False,
        user: bool = False,
        group_tables: bool = True,
        parameters: bool = True,
        whole: bool = False,
    ) -> list[tuple[int, bytes]] | None:
        """Return the ``(address, data)`` runs to write within ``[address, size)``, in the
        user memory (``user_segments``) with ``user``.

        Collects the masked runs of every segment that *overlaps* the range,
        clipped to it (see :meth:`MemorySegment.masked_runs`; ``partial`` for a
        partial download, ``whole`` for a full one, which writes a code segment without a
        product Mask whole), in ascending address order. Without ``group_tables`` the
        group communication tables (``MemorySegment.group_table``) write nothing: a
        download of the parameters alone leaves them as the device holds them, the
        object count of a group object table too. Without ``parameters`` only they write:
        a download of the group communication alone leaves the parameters (the code
        segments) as the device holds them. Returns ``None`` only when
        no segment overlaps the range at all (as :meth:`read_optional` reports
        missing data), and an empty list when overlapping segments write nothing
        within it.

        Overlap - not full containment - is the right test because an allocation is
        commonly larger than the data that fills it: the group-address and
        association table ``LdCtrlAbsSegment`` controls declare the table's full
        capacity (e.g. 513/511 octets) while the image segment holds only the used
        entries (a handful of octets). Requiring the whole allocation to lie inside
        one segment made ``masked_writes`` return ``None`` for those tables, so the
        write path (``_abs_segment``'s ``if runs``) and the preflight silently
        skipped them and the association table (the group-address links) was never
        written. Clipping to the overlap writes exactly the octets the image
        produced, exactly as a shorter WriteMem/AbsSegment should. (Callers relying
        on a single fully-containing segment - e.g. ``_relative_runs`` - are
        unaffected: a contained range still overlaps exactly that one segment.)

        Segments that overlap each other (a BIM M112 group object table built on the
        code segment that also holds the parameters) are merged: every octet is written
        once, with the data of the last segment that writes it, so the device ends up
        as if the runs had been written one after the other. The group communication
        tables come last: they are laid over the code segments' seed, also over one that
        starts after the table's own segment (a group object table at an offset of a RAM
        segment that reaches into an EEPROM segment, MV-0700 applications of M-00FA).
        The seed of every segment comes before what any segment encodes: an encoded octet
        is never written over by another segment's seed (the parameters of an ABB A01C
        segment inside a larger segment that also holds the group tables).

        A partial download that writes the parameters keeps an octet a parameter encodes
        where a group table would write its ``partial_octets``: the object count a
        parameter of the product sets (a hidden ``Object_Tab`` at the table's start) is
        written as the parameter has it, as a full download does; the group communication
        alone writes the count.
        """
        end = address + size
        data = bytearray(size)
        written = bytearray(size)
        source = self.user_segments if user else self.segments
        overlapping = [
            s
            for s in sorted(source, key=lambda s: (s.group_table, s.address))
            if s.address < end and s.end > address
        ]
        covered = bool(overlapping)
        writing = [
            s for s in overlapping if (group_tables if s.group_table else parameters)
        ]
        if partial and parameters:
            writing = _parameter_octets_kept(writing)
        layers = (
            [s.seed_runs(partial=partial, whole=whole) for s in writing]
            if include_initialized
            else []
        )
        layers += [s.masked_runs(partial=partial) for s in writing]
        for runs in layers:
            for run_address, run_data in runs:
                lo = max(run_address, address)
                hi = min(run_address + len(run_data), end)
                if lo < hi:
                    data[lo - address : hi - address] = run_data[
                        lo - run_address : hi - run_address
                    ]
                    written[lo - address : hi - address] = b"\xff" * (hi - lo)
        if (
            not covered
            and not user
            and any(
                start <= address and end <= start + length
                for start, length in self.mask_memory
            )
        ):
            # The mask's own memory is part of every image, with nothing to write.
            covered = True
        if not covered:
            return None
        return MemorySegment(address, bytes(data), bytes(written)).masked_runs()


def build_image(
    application: Application,
    *,
    ui: DynamicUI | None = None,
    device: SeedDevice | None = None,
    parameter_values: Mapping[str, str] | None = None,
    group_communication: GroupCommunication | None = None,
    factory_image: FactoryImage | None = None,
    project_code_page: str | None = None,
) -> DownloadImage:
    """Assemble the download image for ``application``.

    Provide exactly one parameter state source: ``ui`` (an already-configured
    evaluator, e.g. one an editor mutates live), ``device`` (seed a fresh
    evaluator from a configured project device - parameter values, module
    instances, com object flags and priorities), or neither (the application defaults).
    ``parameter_values`` maps parameter reference ids to values and overrides the
    result before encoding (e.g. individual tweaks). ``group_communication`` adds
    the address and association table segments (needed for a full or group
    communication download); the load procedure writes them only in scope.
    ``factory_image`` (the product's ``LoadedImage``) is the base of the properties the
    procedure writes. ``project_code_page`` is the project's ``CodePage`` for a fresh
    evaluator (``None``: the system language); a given ``ui`` has its own.
    """
    if ui is None and device is not None:
        from xknxeditor.prod.parser_v2.dynamic import DynamicUI

        program, tree_builder, program_pin = application.resolved(pin=True)
        ui = DynamicUI(
            program,
            parameter_instance_refs=parameter_instance_refs_from_device(device),
            module_instances=module_instances_from_device(device),
            com_object_instance_refs=com_object_instance_refs_from_device(device),
            project_code_page=project_code_page,
            tree_builder=tree_builder,
            program_pin=program_pin,
        )
    elif ui is None:
        ui = application.dynamic_ui()
        if ui is None:
            # No parameters (e.g. an interface): nothing to encode, the procedure still loads it.
            from xknxeditor.prod.parser_v2.dynamic import DynamicUI

            program, tree_builder, program_pin = application.resolved(pin=True)
            ui = DynamicUI(program, tree_builder=tree_builder, program_pin=program_pin)
        ui.project_code_page = project_code_page

    if parameter_values:
        for ref_id, value in parameter_values.items():
            ui.set_parameter_ref(ref_id, value)

    base_addresses = ui.segment_base_addrs()
    # A value that cannot encode against its type would leave a cell at the segment seed;
    # refuse to build (and thus flash) a partial image, surfacing it as an ImageError.
    try:
        encoded = ui.encode_to_memory_masked()
    except EncodingError as exc:
        raise ImageError(f"cannot encode memory image: {exc}") from exc
    static = application.program.static
    code = static.code
    declarations = (
        {s.id: s for s in (*code.absolute_segment, *code.relative_segment)}
        if code
        else {}
    )
    table_ids = {
        table.code_segment
        for table in (
            static.address_table,
            static.association_table,
            static.com_object_table,
        )
        if table is not None
    }
    reserved = reserved_memory(device_mask_version(application))
    segments: list[MemorySegment] = []
    user_segments: list[MemorySegment] = []
    application_segments: list[ObjectMemorySegment] = []
    bit_masks: dict[int, int] = {}
    for segment_id, (data, mask) in encoded.items():
        if not data or segment_id not in base_addresses:
            continue
        declaration = declarations.get(segment_id)
        seed = declaration.data if declaration is not None else None
        initialized = bytes([0xFF]) * min(len(seed or b""), len(data))
        initialized = initialized.ljust(len(data), b"\x00")
        if declaration is not None and declaration.mask is not None:
            if len(declaration.mask) > len(data):
                raise ImageError(f"initialized mask length mismatch for {segment_id}")
            # Data (and its mask) may cover only the start of the segment; the rest is not
            # initialized. An octet the mask covers in part is written bit by bit, where no
            # parameter writes it.
            seed_mask, partial = seed_mask_bits(declaration.mask, len(data))
            initialized = bytes(
                a & b for a, b in zip(initialized, seed_mask, strict=True)
            )
            # Kept by standard-memory address, so only for an absolute segment there: a
            # relative segment's offsets and user memory are other address spaces.
            if (
                not isinstance(declaration, ApplicationProgramStaticCodeRelativeSegment)
                and not declaration.user_memory
            ):
                bit_masks.update(
                    (base_addresses[segment_id] + offset, bits)
                    for offset, bits in partial.items()
                    if not mask[offset]
                )
        # A full download writes a code segment without a Mask whole: its data, zeros past it.
        # In a segment without Data either, it writes the parameters alone.
        whole: bytes | None = (
            b"\xff" * len(data)
            if segment_id not in table_ids
            and (
                declaration is None
                or (declaration.mask is None and declaration.data is not None)
            )
            else None
        )
        if segment_id in table_ids:
            # Table builders supply initialized table bytes. Retain any parameters
            # sharing this code segment, as the earlier image builder did.
            initialized = _table_segment_initialized(
                application, segment_id, initialized
            )
        elif not isinstance(
            declaration, ApplicationProgramStaticCodeRelativeSegment
        ) and not (declaration is not None and declaration.user_memory):
            base = base_addresses[segment_id]
            mask_version = device_mask_version(application)
            if reserved:
                initialized = _unreserved(initialized, base, reserved)
            if whole is not None:
                whole = _coupler_bytes(
                    mask_version, base, data, mask, _unreserved(whole, base, reserved)
                )[1]
            data, initialized = _coupler_bytes(
                mask_version, base, data, mask, initialized
            )
        # A declared segment stays in the image even when nothing in it is written (a zero
        # mask and no parameters): a partial download turns its allocation into a WriteMem
        # over the whole segment, which then writes nothing. Table segments get their bytes
        # from the table builders below.
        if not any(mask) and not any(initialized) and segment_id in table_ids:
            continue
        memory = MemorySegment(
            base_addresses[segment_id], data, mask, initialized, whole_mask=whole
        )
        if isinstance(declaration, ApplicationProgramStaticCodeRelativeSegment):
            application_segments.append(
                ObjectMemorySegment(declaration.load_state_machine, memory)
            )
        elif declaration is not None and declaration.user_memory:
            user_segments.append(memory)
        else:
            segments.append(memory)

    relative_segments: list[RelativeSegment] = []
    tables: PropertyTables | None = None
    moved: MovedTables | None = None
    table_memory: list[tuple[int, int]] = []
    object_flag_memory: frozenset[int] = frozenset()
    contents: GroupTableContents | None = None
    first_group_object_number = 0
    if group_communication is not None:
        mask_version = device_mask_version(application)
        if property_group_tables(mask_version):
            first_group_object_number = 1
            tables = _group_communication_properties(
                application, ui, group_communication, factory_image
            )
        elif mask_number(mask_version) == _SYSTEM_300:
            segments = _system300_memory_tables(
                application, ui, group_communication, segments
            )
            table_memory.extend(
                table_ranges([segment for segment in segments if segment.group_table])
            )
        elif _tables_in_memory(application):
            group_tables = _group_communication_segments(
                application,
                ui,
                base_addresses,
                encoded,
                group_communication,
                factory_image,
            )
            segments.extend(
                replace(segment, group_table=True) for segment in group_tables.segments
            )
            table_memory.extend(table_ranges(group_tables.segments))
            object_flag_memory = group_tables.object_flags
            contents = group_tables.contents
            moved = group_tables.moved
        else:
            first_group_object_number = 1
            relative_segments.extend(
                _group_communication_relative_segments(
                    application, ui, group_communication, factory_image
                )
            )
            contents = _relative_contents(relative_segments)
    for address, octets in _identity_octets(
        application, device_mask_version(application)
    ):
        if not _patch_identity(segments, address, octets) and _declared_over(
            declarations, base_addresses, address, len(octets)
        ):
            # The declared segment over the identity left the image (a table segment
            # without data, the tables built on their own): the octets go out alone.
            segments.append(
                MemorySegment(
                    address,
                    octets,
                    mask=bytes(len(octets)),
                    initialized_mask=b"\xff" * len(octets),
                )
            )
    # A coupler's filter table is a distinct interface object (the Router object), not one of the
    # three group-communication tables; it is carried as its own image field and written by the
    # coupler's own load procedure (System B relative memory or BCU1 LcFilter absolute memory).
    filter_table = (
        group_communication.filter_table if group_communication is not None else None
    )
    security = (
        _security_tables(
            application, ui, group_communication, first_group_object_number
        )
        if group_communication is not None and group_communication.security is not None
        else None
    )

    try:
        encoded_properties = ui.encode_to_typed_properties_masked()
    except EncodingError as exc:
        raise ImageError(f"cannot encode property image: {exc}") from exc
    properties = tuple(
        PropertyValue(
            object_index=key[0],
            object_type=key[1],
            property_id=key[2],
            occurrence=key[3],
            data=prop.data,
            mask=prop.mask,
            covered=prop.covered,
        )
        for key, prop in encoded_properties.items()
        if prop.data
    )

    # Keep complete object data for offline validation. Never overwrite an earlier
    # segment, infer identity from an ID string, or invent bytes for gaps.
    object_segments: dict[int, bytes] = {}
    for index in {s.object_index for s in application_segments}:
        data = bytearray()
        for segment in sorted(
            (s.memory for s in application_segments if s.object_index == index),
            key=lambda s: s.address,
        ):
            if segment.address != len(data):
                if segment.address < len(data):
                    raise ImageError(
                        f"overlapping application segments for object {index}"
                    )
                break
            data.extend(segment.data)
        else:
            object_segments[index] = bytes(data)

    if (
        security is not None
        and security.proxy is not None
        and application.program.max_security_proxy_group_key_table_entries
    ):
        segments = _keep_proxy_memory(segments)

    return DownloadImage(
        segments=tuple(segments),
        properties=properties,
        relative_segments=tuple(relative_segments),
        object_segments=MappingProxyType(object_segments),
        filter_table=filter_table,
        application_segments=tuple(application_segments),
        security_tables=security,
        factory_image=factory_image,
        procedure_parameters=MappingProxyType(_procedure_parameters(application, ui)),
        module_load_controls=MappingProxyType(
            {
                merge_id: tuple(controls)
                for merge_id, controls in ui.module_load_controls().items()
            }
        ),
        property_tables=tables,
        moved_tables=moved,
        user_segments=tuple(user_segments),
        group_table_memory=tuple(table_memory),
        group_object_flag_memory=object_flag_memory,
        group_table_contents=contents,
        bit_masks=MappingProxyType(bit_masks),
    )


def with_second_program(
    image: DownloadImage, application2: Application
) -> DownloadImage:
    """``image`` with the code segments of the product's second application program (its PEI
    program, which has no parameters): their data, written in a full download. Relative
    segments belong to the program's load state machine, absolute ones to their address."""
    code = application2.program.static.code
    if code is None:
        return image

    bit_masks = dict(image.bit_masks)

    def memory(
        address: int,
        size: int,
        seed: bytes | None,
        seed_mask: bytes | None,
        standard: bool = False,
    ):
        data = (seed or b"")[:size]
        initialized = bytes([0xFF]) * len(data)
        if seed_mask is not None:
            mask, partial = seed_mask_bits(seed_mask, len(data))
            initialized = bytes(a & b for a, b in zip(initialized, mask, strict=True))
            # Kept by standard-memory address: not for a relative segment or user memory.
            if standard:
                bit_masks.update(
                    (address + offset, bits) for offset, bits in partial.items()
                )
        return MemorySegment(
            address,
            data.ljust(size, b"\x00"),
            bytes(size),
            initialized.ljust(size, b"\x00"),
            # Without a Mask a full download writes a segment with Data whole.
            whole_mask=b"\xff" * size
            if seed_mask is None and seed is not None
            else None,
        )

    relative = [
        ObjectMemorySegment(
            s.load_state_machine,
            memory(s.offset, s.size, s.data, s.mask),
        )
        for s in code.relative_segment
    ]
    absolute = [
        memory(s.address, s.size, s.data, s.mask, standard=True)
        for s in code.absolute_segment
        if s.size and not s.user_memory
    ]
    user = [
        memory(s.address, s.size, s.data, s.mask)
        for s in code.absolute_segment
        if s.size and s.user_memory
    ]
    if not relative and not absolute and not user:
        return image
    object_segments = dict(image.object_segments)
    for segment in relative:
        if segment.memory.address == 0:
            object_segments.setdefault(segment.object_index, segment.memory.data)
    return replace(
        image,
        segments=(*image.segments, *absolute),
        user_segments=(*image.user_segments, *user),
        application_segments=(*image.application_segments, *relative),
        object_segments=MappingProxyType(object_segments),
        bit_masks=MappingProxyType(bit_masks),
    )


def _procedure_parameters(application: Application, ui: DynamicUI) -> dict[str, str]:
    """The current values of the active parameters a ``choose`` in the load procedure tests;
    an inactive one has none, so its ``choose`` selects no controls."""
    refs = procedure_parameter_refs(application)
    if not refs:
        return {}
    active = ui.active_parameter_ref_ids()
    values: dict[str, str] = {}
    for ref in refs & active:
        value = ui.get_value(ref)
        if value is not None:
            values[ref] = value
    return values


# A property as a load control addresses it: object index, object type, occurrence and PID.
PropertyTarget = tuple[int | None, int | None, int, int]


def written_properties(
    application: Application,
    master: MasterData | None,
    ui: DynamicUI | None = None,
) -> frozenset[PropertyTarget]:
    """The properties a full download of ``application`` writes (``LdCtrlWriteProp``) or
    compares with what it would write (``LdCtrlCompareProp``), each as a load control of its
    procedure addresses it: the Load procedure resolved and merged as a download resolves it,
    for the configuration ``ui`` (the values its ``choose`` tests, the controls of its module
    instances). Without ``ui``, the properties every configuration's download writes: a
    ``choose`` selects nothing then, and no module instance adds controls. Raises
    :class:`~xknxeditor.download.errors.DownloadError` when the procedure does not resolve
    (a merged procedure without ``master``)."""
    controls = resolve_download_controls(
        application,
        master.raw if master is not None else None,
        parameter_values=_procedure_parameters(application, ui) if ui else None,
        module_controls={
            merge_id: tuple(controls)
            for merge_id, controls in ui.module_load_controls().items()
        }
        if ui
        else None,
    )
    return frozenset(
        (control.obj_idx, control.obj_type, control.occurrence, control.prop_id)
        for control in controls
        if isinstance(control, LdCtrlWriteProp | LdCtrlCompareProp)
    )


def relative_segment_fills(
    application: Application, master: MasterData | None
) -> dict[str, int]:
    """The octet a full download of ``application`` fills each of its relative segments with
    when it allocates the segment (``LdCtrlRelSegment`` of the segment's load state machine
    with mode bit 0 set), by segment id: what the device holds there where no parameter is
    written (an inactive parameter under ``DownloadInvisibleParameters="None"``). Left out
    are segments filled with zeros, those not filled and those with data of their own (the
    download writes that data, without a Mask the whole segment, see
    ``MemorySegment.whole_mask``). Raises
    :class:`~xknxeditor.download.errors.DownloadError` when the procedure does not
    resolve."""
    code = application.program.static.code
    if code is None or not code.relative_segment:
        return {}
    controls = resolve_download_controls(
        application, master.raw if master is not None else None
    )
    fills: dict[int, int] = {}
    for control in controls:
        if isinstance(control, LdCtrlRelSegment) and control.lsm_idx is not None:
            fills[control.lsm_idx] = control.fill if control.mode & 1 else 0
    return {
        segment.id: fills[segment.load_state_machine]
        for segment in code.relative_segment
        if segment.data is None and fills.get(segment.load_state_machine)
    }


def group_table_bits(application: Application, ui: DynamicUI) -> dict[int, int]:
    """The bits of each octet (by absolute address) that the group communication tables of
    a full download of ``ui`` write from the objects and the links, whatever the parameters
    stored there encode: the flags of a group object table record, the slots of an
    association table. What a parameter stored in those bits encodes never reaches the
    device. Bits a table writes from the code segment's own data (a record's value pointer,
    bit 5 of its flag byte) are the parameters' and are left out. Built without links: a
    download with links writes longer tables, never shorter ones. Empty where the tables
    are not in memory at absolute addresses (System B, System 300, properties) or the image
    does not build."""
    mask_version = device_mask_version(application)
    static = application.program.static
    code = static.code
    relative: set[str] = (
        {segment.id for segment in code.relative_segment} if code else set()
    )
    address_table = static.address_table
    if (
        property_group_tables(mask_version)
        or mask_number(mask_version) == _SYSTEM_300
        or address_table is None
        or address_table.code_segment is None
        or address_table.code_segment in relative
    ):
        return {}
    try:
        encoded = ui.encode_to_memory_masked()
    except (EncodingError, ValueError):
        return {}
    base_addresses = ui.segment_base_addrs()
    communication = GroupCommunication(device_address=0, links=())
    # The tables built over the parameters' encoding and over its inverse: a bit the same
    # in both is the tables' own.
    octets: list[dict[int, int]] = []
    for flip in (0x00, 0xFF):
        seeds = {
            segment_id: (bytes(value ^ flip for value in data), mask)
            for segment_id, (data, mask) in encoded.items()
        }
        try:
            tables = _group_communication_segments(
                application, ui, base_addresses, seeds, communication
            )
        except (ImageError, EncodingError, ValueError):
            return {}
        written: dict[int, int] = {}
        for segment in sorted(tables.segments, key=lambda s: s.address):
            for address, data in segment.masked_runs(include_initialized=True):
                for offset, value in enumerate(data):
                    written[address + offset] = value
        octets.append(written)
    plain, inverse = octets
    return {
        address: bits
        for address, value in plain.items()
        if address in inverse and (bits := ~(value ^ inverse[address]) & 0xFF)
    }


def written_octets(application: Application, ui: DynamicUI) -> dict[str, bytes]:
    """The octets of each absolute code segment (by segment id, ``0xFF`` for each octet
    written) a full download of ``ui`` writes: what its active parameters encode, the
    segment's data where the download initializes the segment with it (all of a segment
    with Data and without a Mask; not outside its mask, see :func:`build_image`), and the
    group communication tables.
    The device keeps what it held in the others (what an earlier download wrote there).
    Built without links: a download with links writes longer address and association tables.
    Empty when the image does not build; user memory (an address space of its own) is left
    out."""
    code = application.program.static.code
    if code is None or not code.absolute_segment:
        return {}
    try:
        image = build_image(
            application,
            ui=ui,
            group_communication=GroupCommunication(device_address=0, links=()),
        )
    except (DownloadError, EncodingError, ValueError):
        return {}
    bases, sizes = ui.segment_base_addrs(), ui.segment_sizes()
    written: dict[str, bytes] = {}
    for segment in code.absolute_segment:
        base = bases.get(segment.id)
        size = sizes.get(segment.id, 0)
        if segment.user_memory or base is None or not size:
            continue
        mask = bytearray(size)
        for address, data in (
            image.masked_writes(base, size, include_initialized=True, whole=True) or []
        ):
            mask[address - base : address - base + len(data)] = b"\xff" * len(data)
        written[segment.id] = bytes(mask)
    return written


def _security_tables(
    application: Application,
    ui: DynamicUI,
    gc: GroupCommunication,
    first_group_object_number: int,
) -> SecurityTables | None:
    """The security tables for the address table the download writes: the same active links,
    so a group key refers to the index its group address gets there."""
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

    assert gc.security is not None
    indexer = ApplicationIndexer(application.program)
    number_of: dict[str, int] = {}
    for ref_id, ref in indexer.com_object_refs.items():
        com_object = indexer.com_objects.get(ref.ref_id)
        if com_object is not None:
            number_of[ref_id] = com_object.number
    links = _active_links(ui, gc, number_of)
    group_addresses = sorted({link.group_address for link in links})
    tables = security_tables(
        group_addresses,
        [(link.group_address, number_of[link.com_object_ref_id]) for link in links],
        gc.security,
        first_group_object_number=first_group_object_number,
    )
    if tables is not None:
        _validate_security_capacity(application, tables)
    return tables


def _keep_proxy_memory(segments: Sequence[MemorySegment]) -> list[MemorySegment]:
    """A coupler used as Security Proxy keeps the octets of its configuration memory as they
    are (:data:`.secure_config.PROXY_KEPT_MEMORY`): the segments covering them leave them out."""
    kept: list[MemorySegment] = []
    for segment in segments:
        end = segment.address + len(segment.data)
        offsets = [
            address - segment.address
            for address in PROXY_KEPT_MEMORY
            if segment.address <= address < end
        ]
        if not offsets:
            kept.append(segment)
            continue
        mask = bytearray(
            segment.mask if segment.mask is not None else b"\xff" * len(segment.data)
        )
        seeds: list[bytes | None] = []
        for seed in (segment.initialized_mask, segment.whole_mask):
            if seed is not None:
                left = bytearray(seed)
                for offset in offsets:
                    left[offset] = 0
                seed = bytes(left)
            seeds.append(seed)
        for offset in offsets:
            mask[offset] = 0
        kept.append(
            replace(
                segment,
                mask=bytes(mask),
                initialized_mask=seeds[0],
                whole_mask=seeds[1],
            )
        )
    return kept


def _validate_security_capacity(
    application: Application, tables: SecurityTables
) -> None:
    """Reject security tables the device cannot hold, before any write (the application declares
    the sizes; 0 = not declared)."""
    program = application.program
    for name, limit, count in (
        (
            "Group Key Table",
            program.max_security_group_key_table_entries,
            len(tables.group_keys),
        ),
        (
            "Security Individual Address Table",
            program.max_security_individual_address_entries,
            len(tables.individual_addresses),
        ),
        (
            "Point-to-point Key Table",
            program.max_security_p2_pkey_table_entries,
            len(tables.p2p_keys),
        ),
        (
            "Security Proxy Group Key Table",
            program.max_security_proxy_group_key_table_entries,
            len(tables.proxy or ()),
        ),
    ):
        if limit and count > limit:
            raise TooManyEntries(
                f"{name} has {count} entries; the device holds {limit}"
            )


def seed_mask_bits(seed_mask: bytes, size: int) -> tuple[bytes, dict[int, int]]:
    """A code segment's product ``Mask`` over ``size`` octets as whole octets (0xFF for each
    octet it covers at all, then 0 past it) and the octets it covers only in part
    (offset -> bits), which a download writes bit by bit (see ``DownloadImage.bit_masks``)."""
    mask = seed_mask.ljust(size, b"\x00")[:size]
    return (
        bytes(0xFF if bits else 0 for bits in mask),
        {offset: bits for offset, bits in enumerate(mask) if bits not in (0, 0xFF)},
    )


def merge_device_bits(
    masks: Mapping[int, int], address: int, data: bytes, held_at: int, held: bytes
) -> bytes:
    """``data`` for ``address``, each octet of ``masks`` (address -> the bits the image gives)
    taking its other bits from ``held``, the device's memory from ``held_at``."""
    merged = bytearray(data)
    for offset in range(len(data)):
        bits = masks.get(address + offset)
        at = address + offset - held_at
        if bits is not None and 0 <= at < len(held):
            merged[offset] = (held[at] & ~bits & 0xFF) | (data[offset] & bits)
    return bytes(merged)


def _parameter_octets_kept(segments: list[MemorySegment]) -> list[MemorySegment]:
    """``segments`` with the ``partial_octets`` of the group tables dropped where another of
    them (a code segment) encodes the octet: a partial download of the parameters writes it
    as encoded (see ``DownloadImage.masked_writes``)."""
    if not any(s.group_table and s.partial_octets for s in segments):
        return segments
    code = [s for s in segments if not s.group_table]

    def encoded(address: int) -> bool:
        return any(
            s.address <= address < s.end
            and (s.mask is None or s.mask[address - s.address] != 0)
            for s in code
        )

    return [
        replace(
            s,
            partial_octets=tuple(
                (offset, value)
                for offset, value in s.partial_octets
                if not encoded(s.address + offset)
            ),
        )
        if s.group_table and s.partial_octets
        else s
        for s in segments
    ]


def table_ranges(segments: Sequence[MemorySegment]) -> list[tuple[int, int]]:
    """The memory (start, end) the group table ``segments`` write: their masked runs and the
    octets only a partial download writes, not their whole data. A group object table's
    segment can be the whole code segment, with parameters behind the table."""
    ranges = [
        (address, address + len(data))
        for segment in segments
        for address, data in segment.masked_runs()
    ]
    ranges += [
        (segment.address + offset, segment.address + offset + 1)
        for segment in segments
        for offset, _value in segment.partial_octets
    ]
    return ranges


def _group_communication_segments(
    application: Application,
    ui: DynamicUI,
    base_addresses: Mapping[str, int],
    encoded: Mapping[str, tuple[bytes, bytes]],
    gc: GroupCommunication,
    factory_image: FactoryImage | None = None,
) -> GroupTables:
    """Build the address, association and com object table segments from links.

    Group addresses come from the links; each association references a group
    address by its address-table index and the com object by its number (read
    from the application's com object table). The com object table overlays each
    resolved com object's flags and size onto the segment seed. The table
    locations come from the application's static table definitions, on BCU1 and
    BCU2 also from the download's own placement (see :func:`_bcu_group_tables`).
    ``factory_image`` decides the communication bits (see
    ``_communication_by_link``).
    """
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

    static = application.program.static
    number_of: dict[str, int] = {}
    indexer = ApplicationIndexer(application.program)
    for ref_id, ref in indexer.com_object_refs.items():
        com_object = indexer.com_objects.get(ref.ref_id)
        if com_object is not None:
            number_of[ref_id] = com_object.number

    links = _active_links(ui, gc, number_of)
    group_addresses = sorted({link.group_address for link in links})
    mask_version = device_mask_version(application)
    system1 = bcu1_association_table(mask_version)
    bcu = system1 or bcu2_association_table(mask_version)
    if not bcu and not _packs_group_tables(application):
        _validate_table_capacity(application, group_addresses, [])
    index_of = {address: i + 1 for i, address in enumerate(group_addresses)}
    linked_numbers = {number_of[link.com_object_ref_id] for link in links}

    result: list[MemorySegment] = []
    object_flags: set[int] = set()
    memory = GroupTableMemory()
    packed: PackedGroupTables | None = None
    com_object_table = static.com_object_table
    referenced_numbers = set(number_of.values())
    # The table has one record per object number up to the highest, holes included.
    record_count = 1 + max(
        {
            com_object.number
            for com_object in (
                com_object_table.com_object if com_object_table is not None else ()
            )
        }
        | referenced_numbers,
        default=-1,
    )
    options = getattr(static, "options", None)
    # Easy controller style: the application's objects all communicate while none of
    # them is active, and the BCU2 association table has no reserved slots.
    easy = bool(
        options is not None
        and options.easy_ctrl_mode_mode_style_empty_group_com_tables
        and not _has_active_objects(ui)
    )
    if com_object_table is not None and com_object_table.code_segment is not None:
        seed = encoded.get(com_object_table.code_segment)
        base = base_addresses.get(com_object_table.code_segment)
        if seed is not None and base is not None:
            by_link = _communication_by_link(
                application,
                factory_image,
                _object_table_address(com_object_table, base),
            )
            # The objects' own communication flags replace the link state when the
            # factory image holds the table.
            product_flags = None if by_link else _product_communication(application)
            if product_flags is not None and easy:
                product_flags = dict.fromkeys(product_flags, True)
            # Descriptors read off a device (recovery) stand for themselves.
            explicit = gc.group_object_descriptors
            active_numbers = (
                {
                    number_of[ref_id]
                    for ref_id in ui.instantiated_com_object_ref_ids()
                    if ref_id in number_of
                }
                if explicit is None
                else set[int]()
            )
            table_offset = com_object_table.offset or 0
            # A count the product data leaves unset is written.
            count_unset = not _seed_initialized(
                application, com_object_table.code_segment, table_offset
            )
            partial_octets: tuple[tuple[int, int], ...] = ()
            initialized: bytearray | None = None
            # GroupObjectTable_Bcu10 / Bcu11 / Bcu1PL keep the address, association
            # and group-object tables inside the one EEPROM segment. A 4-octet
            # record laid out from the segment start overwrites the application id
            # and the table pointers.
            if bcu1_group_object_table(mask_version):
                data, mask, partial_octets = _short_com_object_table(
                    seed[0],
                    ui,
                    linked_numbers,
                    active_numbers or None,
                    product_flags,
                    application,
                    table_offset,
                    record_count,
                    set_flags=BCU1_FLAGS,
                    count_unset=count_unset,
                    explicit=explicit,
                )
                seed_mask = bytearray(b"\xff" * len(data))
                run_control = 0x010D - base
                if 0 <= run_control < len(seed_mask):
                    # Leave the run byte to the procedure's inline stop/start writes.
                    seed_mask[run_control] = 0
                initialized = seed_mask
            elif bcu2_group_object_table(mask_version):
                pointers = not (application.program.id or "").startswith(
                    BCU2_HIDDEN_POINTERS
                )
                data, mask, partial_octets = _short_com_object_table(
                    seed[0],
                    ui,
                    linked_numbers,
                    active_numbers or None,
                    product_flags,
                    application,
                    table_offset,
                    record_count,
                    pointers=pointers,
                    count_unset=count_unset,
                    explicit=explicit,
                )
                # A full download writes the rest of the table's code segment too, as
                # far as the product gives data for it and its Mask allows; the other
                # two tables are taken out again in _bcu_group_tables.
                octets = _data_octets(
                    application, com_object_table.code_segment, len(data)
                )
                if octets is not None:
                    initialized = bytearray(
                        _unreserved(octets, base, reserved_memory(mask_version))
                    )
                    if not pointers:
                        start = table_offset + _SHORT_HEADER
                        end = min(
                            start + record_count * _SHORT_RECORD, len(initialized)
                        )
                        for pointer in range(start, end, _SHORT_RECORD):
                            initialized[pointer] = 0
            elif m112_group_object_table(mask_version):
                # The static table also holds objects with no dynamic ComObjectRef
                # (unused channels, antitheft, …), and a hole has no object at all;
                # their seed still has the communication bit set. Leaving it makes
                # LoadCompleted checksum the wrong image and enter ERROR.
                data, mask = _build_com_object_table(
                    seed[0],
                    ui,
                    linked_numbers,
                    set(range(record_count)) | referenced_numbers,
                    active_numbers or None,
                    product_flags,
                    table_offset,
                    explicit=explicit,
                )
                if count_unset and table_offset < len(data):
                    data = (
                        data[:table_offset]
                        + bytes([record_count & 0xFF])
                        + data[table_offset + 1 :]
                    )
                mask, partial_octets = _m112_table_writes(
                    data, mask, table_offset, record_count
                )
                # GroupObjectTable_M112 sits on the manufacturer seed (header and
                # data pointers). After AllocAbsDataSeg those seed octets must go
                # out too, or the BCU checksums an empty object table. What the
                # product's Mask leaves out stays as the device holds it.
                initialized = bytearray(
                    _product_octets(
                        application, com_object_table.code_segment, len(data)
                    )
                )
            else:
                data, mask = _build_com_object_table(
                    seed[0],
                    ui,
                    linked_numbers,
                    referenced_numbers,
                    active_numbers or None,
                    product_flags,
                    table_offset,
                    explicit=explicit,
                )
            short = bcu1_group_object_table(mask_version) or bcu2_group_object_table(
                mask_version
            )
            first_flags, record_size = (
                (table_offset + _SHORT_HEADER + 1, _SHORT_RECORD)
                if short
                else (table_offset + _COM_OBJECT_HEADER, _COM_OBJECT_RECORD)
            )
            memory = GroupTableMemory(
                objects=(base + first_flags, record_size, record_count)
            )
            object_flags.update(
                base + offset
                for number in range(record_count)
                if (offset := first_flags + number * record_size) < len(data)
            )
            result.append(
                MemorySegment(
                    base,
                    data,
                    mask=mask,
                    initialized_mask=None
                    if initialized is None
                    else bytes(initialized),
                    partial_octets=partial_octets,
                )
            )
    if bcu:
        moved, contents = _bcu_group_tables(
            application,
            base_addresses,
            gc.device_address,
            group_addresses,
            links,
            number_of,
            record_count,
            result,
            system1=system1,
            easy=easy,
        )
        assert contents.memory is not None
        contents = replace(
            contents, memory=replace(contents.memory, objects=memory.objects)
        )
        return GroupTables(result, moved, frozenset(object_flags), contents)
    address_table = static.address_table
    if address_table is not None and address_table.code_segment is not None:
        base = base_addresses.get(address_table.code_segment)
        if base is not None:
            offset = address_table.offset or 0
            data = build_group_address_table(gc.device_address, group_addresses)
            address = base + offset
            result.append(MemorySegment(address, data, mask=_address_table_mask(data)))
            packed = packed_group_tables(application, len(data))
            memory = replace(memory, addresses=(address, address + len(data)))
    contents = GroupTableContents(tuple(group_addresses), None)
    association_table = static.association_table
    if association_table is not None and association_table.code_segment is not None:
        base = base_addresses.get(association_table.code_segment)
        if base is not None:
            associations = [
                Association(
                    index_of[link.group_address],
                    number_of[link.com_object_ref_id],
                    sending=link.sending,
                )
                for link in links
            ]
            data = build_association_table(associations, low_object_octet=True)
            if packed is None:
                _validate_table_capacity(application, group_addresses, associations)
                address = base + (association_table.offset or 0)
            else:
                # Packed tables are bound by the room left, not by MaxEntries.
                if len(data) > packed.association_length:
                    raise TooManyEntries(
                        f"association table has {len(associations)} entries; "
                        f"{packed.association_length} octets are left for it"
                    )
                address = packed.association_address
            result.append(MemorySegment(address, data, mask=b"\xff" * len(data)))
            contents = replace(
                contents,
                links=table_links(
                    in_table_order(associations),
                    group_addresses,
                    first_index=1,
                    low_object_octet=True,
                ),
            )
            memory = replace(memory, associations=((address, address + len(data)),))
    return GroupTables(
        result,
        object_flags=frozenset(object_flags),
        contents=replace(contents, memory=memory),
    )


def _address_table_mask(data: bytes) -> bytes:
    """The download writes only the count and the group address entries of an address
    table; the two own-address octets after the count are written during
    individual-address programming, not by this download, so keep them out of the mask
    (they legitimately differ per realisation, e.g. a 0xffff placeholder)."""
    mask = bytearray(b"\xff" * len(data))
    mask[1] = mask[2] = 0x00
    return bytes(mask)


def _has_active_objects(ui: DynamicUI) -> bool:
    """Whether the device has an active group object: one it instantiated, or else one
    its parameters show."""
    from xknxeditor.prod.parser_v2.ui import UiComObject, UiParameterBlock, UiTab

    if ui.instantiated_com_object_ref_ids():
        return True
    stack: list[object] = list(ui.ui())
    while stack:
        node = stack.pop()
        if isinstance(node, UiComObject):
            return True
        if isinstance(node, (UiTab, UiParameterBlock)):
            stack.extend(node.children)
    return False


def _seed_initialized(application: Application, segment_id: str, offset: int) -> bool:
    """Whether the product data gives the octet at ``offset`` of a code segment."""
    code = application.program.static.code
    for segment in code.absolute_segment if code is not None else ():
        if segment.id == segment_id:
            data: bytes = getattr(segment, "data", None) or b""
            mask: bytes | None = getattr(segment, "mask", None)
            return offset < len(data) and (
                mask is None or (offset < len(mask) and mask[offset] != 0)
            )
    return False


def _data_octets(application: Application, segment_id: str, size: int) -> bytes | None:
    """The octets (0xFF each) of an absolute code segment of ``size`` octets a full
    download writes from the product's data: all of them without a ``Mask`` (zeros past
    the data), else those of the data the ``Mask`` does not leave out. ``None`` when the
    product gives no data for the segment."""
    code = application.program.static.code
    for segment in code.absolute_segment if code is not None else ():
        if segment.id == segment_id and segment.data is not None:
            octets = _product_octets(application, segment_id, size)
            if segment.mask is not None:
                octets = octets[: len(segment.data)].ljust(size, b"\x00")
            return octets
    return None


def _product_octets(application: Application, segment_id: str, size: int) -> bytes:
    """The octets (0xFF each) of a code segment of ``size`` octets that the product's
    ``Mask`` does not leave out: all of them without one."""
    code = application.program.static.code
    for segment in code.absolute_segment if code is not None else ():
        if segment.id == segment_id and segment.mask is not None:
            return seed_mask_bits(segment.mask, size)[0]
    return b"\xff" * size


# GrAssocTabPtr: one octet at 0111h; the association table lies at 100h + its value.
_ASSOCIATION_POINTER = 0x0111
# The BCU1 and BCU2 address table: the count, the device's own address and the group
# addresses from 0119h.
_ADDRESS_TABLE = 0x0116
_GROUP_ADDRESSES = _ADDRESS_TABLE + 3
# The segment flag of an allocation that ends in a checksum octet.
_CHECKSUM_SEGMENT = 0x80


def _bcu_group_tables(
    application: Application,
    base_addresses: Mapping[str, int],
    device_address: int,
    group_addresses: Sequence[int],
    links: Sequence[GroupObjectLink],
    number_of: Mapping[str, int],
    object_count: int,
    result: list[MemorySegment],
    *,
    system1: bool,
    easy: bool,
) -> tuple[MovedTables | None, GroupTableContents]:
    """Add the BCU1 (``system1``) or BCU2 address and association tables to ``result``.

    The address table lies at 0116h. The association list follows the group object
    numbers, each object's links in their order. On BCU1, and on BCU2 unless the
    application keeps its tables in easy controller style (``easy``), it starts with a
    reserved slot per group object (see :func:`association_slots`).

    BCU1 puts a dynamically managed association table right after the address table,
    and always points GrAssocTabPtr at the association table. BCU2 moves a dynamically
    managed one there too, after the checksum octet of the address table's segment;
    it points GrAssocTabPtr at the table when the product declares it in
    0100h..01FFh. The seed octets of the declared table areas are not written.
    Returns the BCU2 placement for the load procedure, and what the tables hold.
    """
    static = application.program.static
    index_of = {address: i + 1 for i, address in enumerate(group_addresses)}
    associations = [
        Association(
            index_of[link.group_address],
            number_of[link.com_object_ref_id],
            sending=link.sending,
        )
        for link in sorted(links, key=lambda link: number_of[link.com_object_ref_id])
    ]
    if system1 or not easy:
        associations = association_slots(associations, object_count)
    address_data = build_group_address_table(device_address, group_addresses)
    association_data = build_association_list(associations)
    contents = GroupTableContents(
        tuple(group_addresses),
        table_links(associations, group_addresses, first_index=1, reserved_slots=True),
        GroupTableMemory((_ADDRESS_TABLE, _ADDRESS_TABLE + len(address_data))),
    )
    address_entries = (
        static.address_table.max_entries if static.address_table is not None else 0
    )
    table = static.association_table
    association_entries = table.max_entries if table is not None else 0
    base = (
        base_addresses.get(table.code_segment)
        if table is not None and table.code_segment is not None
        else None
    )
    nominal = None if base is None or table is None else base + (table.offset or 0)
    dynamic = dynamic_tables(application)
    moved: MovedTables | None = None
    pointer: int | None = None
    if system1:
        if dynamic:
            address = _ADDRESS_TABLE + len(address_data)
            room = 3 + 2 * address_entries + 1 + 2 * association_entries
            if len(address_data) + len(association_data) > room:
                raise TooManyEntries(
                    "group address and association tables need "
                    f"{len(address_data) + len(association_data)} octets from 0116h; "
                    f"the product data declares {room}"
                )
            if nominal is not None and nominal > _GROUP_ADDRESSES:
                _invalidate(
                    result, _GROUP_ADDRESSES, nominal + 1 + 2 * association_entries
                )
        else:
            _check_declared_entries(
                len(group_addresses),
                address_entries,
                len(associations),
                association_entries,
            )
            if nominal is None:
                raise ImageError("the product data has no association table")
            address = nominal
            _invalidate(
                result, _GROUP_ADDRESSES, _GROUP_ADDRESSES + 2 * address_entries
            )
            _invalidate(result, nominal, nominal + 1 + 2 * association_entries)
        pointer = address
    else:
        if len(group_addresses) > 254:
            raise TooManyEntries(
                f"address table has {len(group_addresses)} group addresses; "
                "the device holds 254"
            )
        if not dynamic:
            _check_declared_entries(
                len(group_addresses),
                address_entries,
                len(associations),
                association_entries,
            )
        _invalidate(result, _GROUP_ADDRESSES, _GROUP_ADDRESSES + 2 * address_entries)
        if nominal is None:
            result.append(
                MemorySegment(
                    _ADDRESS_TABLE, address_data, mask=_address_table_mask(address_data)
                )
            )
            return None, replace(contents, links=None)
        end = nominal + 1 + 2 * association_entries
        _invalidate(result, nominal, end)
        address = nominal
        if dynamic:
            address = (
                _ADDRESS_TABLE + len(address_data) + _address_checksum(application)
            )
            if end < address or len(association_data) > end - address:
                raise TooManyEntries(
                    f"association table has {len(associations)} entries; "
                    f"{max(end - address, 0)} octets are left for it after the "
                    "address table"
                )
            moved = MovedTables(len(address_data), address)
        if 0x0100 <= nominal <= 0x01FF:
            pointer = address
    result.append(
        MemorySegment(
            _ADDRESS_TABLE, address_data, mask=_address_table_mask(address_data)
        )
    )
    _check_in_memory(application, address, len(association_data), len(associations))
    result.append(
        MemorySegment(address, association_data, mask=b"\xff" * len(association_data))
    )
    if pointer is not None:
        _set_octet(result, _ASSOCIATION_POINTER, pointer & 0xFF)
    associations_memory = ((address, address + len(association_data)),)
    if pointer is not None:
        associations_memory += ((_ASSOCIATION_POINTER, _ASSOCIATION_POINTER + 1),)
    assert contents.memory is not None
    return moved, replace(
        contents, memory=replace(contents.memory, associations=associations_memory)
    )


def _check_in_memory(
    application: Application, address: int, length: int, entries: int
) -> None:
    """Refuse a BCU association table that starts in the memory of the image and runs past
    its end: the application's code segments and the mask's memory segments, where they
    overlap or touch one memory. Nothing past that end reaches the device. With a reserved
    slot per group object the table is that long without any link (a product that declares
    it at 0317h for 213 objects, on a mask whose memory ends at 046Fh). A table that starts
    outside that memory is left as it is."""
    code = application.program.static.code
    spans = [
        (segment.address, segment.address + segment.size)
        for segment in (code.absolute_segment if code is not None else ())
        if segment.size and not segment.user_memory
    ]
    resources = bundled_mask_resources(device_mask_version(application))
    if resources is not None:
        spans += [(start, start + size) for start, size in resources.memory()]
    merged: list[list[int]] = []
    for start, stop in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], stop)
        else:
            merged.append([start, stop])
    end = next((stop for start, stop in merged if start <= address < stop), None)
    if end is None or address + length <= end:
        return
    plugin = getattr(application.program.static.extension, "ets_download_plugin", None)
    raise TooManyEntries(
        f"association table has {entries} entries ({length} octets from {address:04X}h); "
        f"the device's memory ends at {end - 1:04X}h"
        + (
            "; the product data leaves its tables to the manufacturer's download plug-in"
            if plugin
            else ""
        )
    )


def _check_declared_entries(
    addresses: int, address_entries: int, associations: int, association_entries: int
) -> None:
    """Refuse tables longer than the product data declares them (``MaxEntries``)."""
    if addresses > address_entries:
        raise TooManyEntries(
            f"address table has {addresses} entries; MaxEntries={address_entries}"
        )
    if associations > association_entries:
        raise TooManyEntries(
            f"association table has {associations} entries; "
            f"MaxEntries={association_entries}"
        )


def _address_checksum(application: Application) -> int:
    """1 when the address table's segment (load state machine 1) ends in a checksum
    octet, else 0."""
    if not segments_have_inline_checksum(device_mask_version(application)):
        return 0
    control = lsm_segment(application, 1)
    return 1 if control is not None and control.seg_flags & _CHECKSUM_SEGMENT else 0


def lsm_segment(application: Application, lsm: int) -> LdCtrlAbsSegment | None:
    """The first ``LdCtrlAbsSegment`` of load state machine ``lsm`` in the application's
    load procedures."""
    procedures = getattr(application, "load_procedures", None)
    for procedure in procedures.load_procedure if procedures is not None else ():
        for control in iter_load_controls(procedure.choice):
            if isinstance(control, LdCtrlAbsSegment) and control.lsm_idx == lsm:
                return control
    return None


def _invalidate(segments: list[MemorySegment], start: int, end: int) -> None:
    """Leave the seed octets in ``[start, end)`` of ``segments`` unwritten."""
    for i, segment in enumerate(segments):
        low, high = max(start, segment.address), min(end, segment.end)
        if low >= high:
            continue
        segments[i] = replace(
            segment,
            initialized_mask=_cleared(segment.initialized_mask, low, high, segment),
            whole_mask=_cleared(segment.whole_mask, low, high, segment),
        )


def _cleared(
    seed: bytes | None, low: int, high: int, segment: MemorySegment
) -> bytes | None:
    """``seed`` (a seed mask of ``segment``) without the octets at ``[low, high)``."""
    if seed is None:
        return None
    valid = bytearray(seed)
    valid[low - segment.address : high - segment.address] = bytes(high - low)
    return bytes(valid)


def _identity_octets(
    application: Application, mask_version: str
) -> list[tuple[int, bytes]]:
    """``(address, octets)`` of the application's identity where the mask keeps it in
    memory, also when the device reports it as a property: the application id (4 octets
    with a one-octet manufacturer, or 5) and the PEI type (e.g. BCU1 at 0x0104 and 0x0109,
    BCU2 at 0x0103 and 0x0109)."""
    from .partial import application_id

    resources = bundled_mask_resources(mask_version)
    if resources is None:
        return []
    octets: list[tuple[int, bytes]] = []
    address = resources.image_address(ResourceName.APPLICATION_ID)
    length = resources.length(ResourceName.APPLICATION_ID)
    if address is not None and length in (4, 5):
        octets.append((address, application_id(application, length)))
    address = resources.image_address(ResourceName.APPLICATION_PEI_TYPE)
    if address is not None:
        octets.append((address, bytes([application.program.pei_type & 0xFF])))
    return octets


def _declared_over(
    declarations: Mapping[
        str,
        ApplicationProgramStaticCodeAbsoluteSegment
        | ApplicationProgramStaticCodeRelativeSegment,
    ],
    base_addresses: Mapping[str, int],
    address: int,
    length: int,
) -> bool:
    """Whether a declared code segment in standard memory covers ``length`` octets at
    ``address``."""
    for segment_id, declaration in declarations.items():
        if (
            isinstance(declaration, ApplicationProgramStaticCodeRelativeSegment)
            or declaration.user_memory
        ):
            continue
        base = base_addresses.get(segment_id)
        if base is not None and base <= address <= base + declaration.size - length:
            return True
    return False


def _patch_identity(segments: list[MemorySegment], address: int, octets: bytes) -> bool:
    """Put ``octets`` at ``address`` into the segments that cover it (a code segment and a
    table segment can share the memory): a full download writes them; a download that
    writes any of these octets writes them all. Without such a segment nothing is
    patched. Whether a segment took them."""
    took = False
    for i, segment in enumerate(segments):
        offset = address - segment.address
        if offset < 0 or offset + len(octets) > len(segment.data):
            continue
        took = True
        span = slice(offset, offset + len(octets))
        data = bytearray(segment.data)
        data[span] = octets
        whole = b"\xff" * len(octets)
        mask = segment.mask
        if mask is not None and any(mask[span]):
            patched = bytearray(mask)
            patched[span] = whole
            mask = bytes(patched)
        initialized = bytearray(segment.initialized_mask or bytes(len(data)))
        initialized[span] = whole
        written = segment.whole_mask
        if written is not None:
            full = bytearray(written)
            full[span] = whole
            written = bytes(full)
        segments[i] = replace(
            segment,
            data=bytes(data),
            mask=mask,
            initialized_mask=bytes(initialized),
            whole_mask=written,
        )
    return took


def _set_octet(segments: list[MemorySegment], address: int, value: int) -> None:
    """Write ``value`` at ``address``: into the segment that covers it, or as a segment
    of its own."""
    for i, segment in enumerate(segments):
        offset = address - segment.address
        if 0 <= offset < len(segment.data):
            data = bytearray(segment.data)
            data[offset] = value
            mask = bytearray(segment.mask or b"\xff" * len(data))
            mask[offset] = 0xFF
            segments[i] = replace(segment, data=bytes(data), mask=bytes(mask))
            return
    segments.append(MemorySegment(address, bytes([value]), mask=b"\xff"))


def _group_communication_relative_segments(
    application: Application,
    ui: DynamicUI,
    gc: GroupCommunication,
    factory_image: FactoryImage | None = None,
) -> list[RelativeSegment]:
    """Build the System B group communication tables as relative segments.

    The address, association and group object tables live in relative memory
    (System B), keyed here by interface object type. Group addresses come from
    the links; associations reference a group address by its address-table index
    and a group object by its number; the group object table carries flags and
    size for every active object, including unlinked objects with communication disabled.
    """
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

    indexer = ApplicationIndexer(application.program)
    number_of: dict[str, int] = {}
    for ref_id, ref in indexer.com_object_refs.items():
        com_object = indexer.com_objects.get(ref.ref_id)
        if com_object is not None:
            number_of[ref_id] = com_object.number

    links = _active_links(ui, gc, number_of)
    group_addresses = sorted({link.group_address for link in links})
    index_of = group_address_index_b(group_addresses)

    associations = [
        Association(
            index_of[link.group_address] - 1,
            number_of[link.com_object_ref_id],
            sending=link.sending,
        )
        for link in links
    ]
    _validate_table_capacity(application, group_addresses, associations)
    linked_numbers = {association.group_object_number for association in associations}

    # Prefer explicit descriptors (recovered off the device) over UI resolution: a
    # recovered device can link objects the application's UI no longer activates.
    by_link = _communication_by_link(application, factory_image, None)
    if gc.group_object_descriptors is not None:
        descriptors = dict(gc.group_object_descriptors)
    else:
        descriptors = _resolved_group_object_descriptors(
            ui, linked_numbers, by_link=by_link
        )
        if not by_link:
            # An object the device does not instantiate keeps only its own
            # communication flag.
            for number, communication in _product_communication(application).items():
                if communication and number not in descriptors:
                    descriptors[number] = (COMMUNICATION_FLAG, 0)
    # The objects of module instances are numbered after the application's own.
    highest_number = max(
        {
            *(c.number for c in indexer.com_objects.values()),
            *descriptors,
            *linked_numbers,
        },
        default=0,
    )

    address_data = build_group_address_table_b(group_addresses)
    association_data = build_association_table_b(
        associations,
        wide=association_table_wide(len(group_addresses), highest_number),
    )
    group_object_data = build_group_object_table_b(descriptors, highest_number)

    return [
        RelativeSegment(
            ResourceObjectType.OBJECT_ADDRESS_TABLE,
            address_data,
            b"\xff" * len(address_data),
        ),
        RelativeSegment(
            ResourceObjectType.OBJECT_ASSOCIATION_TABLE,
            association_data,
            b"\xff" * len(association_data),
            associations=tuple(associations),
        ),
        RelativeSegment(
            ResourceObjectType.OBJECT_GROUP_OBJECT_TABLE,
            group_object_data,
            b"\xff" * len(group_object_data),
        ),
    ]


def _relative_contents(segments: Sequence[RelativeSegment]) -> GroupTableContents:
    """What the System B address and association tables ``segments`` hold."""
    addresses: list[int] = []
    associations: tuple[Association, ...] = ()
    for segment in segments:
        if segment.object_type == ResourceObjectType.OBJECT_ADDRESS_TABLE:
            data = segment.data
            addresses = [
                int.from_bytes(data[at : at + 2], "big")
                for at in range(2, len(data), 2)
            ]
        elif segment.associations is not None:
            associations = segment.associations
    return GroupTableContents(
        tuple(addresses),
        table_links(in_table_order(associations), addresses, first_index=0),
    )


_SYSTEM_300 = 0x0300
# Where the group address table of a System 300 memory configuration is, unless the
# procedure allocates its segment (load state machine 1) elsewhere.
_SYSTEM_300_ADDRESS_TABLE = 0x0116
_ADDRESS_TABLE_LSM = 1


def _system300_memory_tables(
    application: Application,
    ui: DynamicUI,
    gc: GroupCommunication,
    segments: list[MemorySegment],
) -> list[MemorySegment]:
    """The group address table count of a System 300 device that keeps its tables in memory
    (the configuration without property tables).

    Its procedures allocate the table segments and write only the EEPROM segments, which reach
    the first octet of the group address table: its count, 1 + the number of group addresses.
    That octet is set in the image segment that holds it (or a segment of its own); the rest of
    the tables is not written.
    """
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

    indexer = ApplicationIndexer(application.program)
    number_of: dict[str, int] = {}
    for ref_id, ref in indexer.com_object_refs.items():
        com_object = indexer.com_objects.get(ref.ref_id)
        if com_object is not None:
            number_of[ref_id] = com_object.number
    links = _active_links(ui, gc, number_of)
    group_addresses = sorted({link.group_address for link in links})
    index_of = group_address_index_b(group_addresses)
    _validate_table_capacity(
        application,
        group_addresses,
        [
            Association(
                index_of[link.group_address] - 1,
                number_of[link.com_object_ref_id],
                sending=link.sending,
            )
            for link in links
        ],
    )
    address = _allocated_address(application, _ADDRESS_TABLE_LSM)
    if address is None:
        address = _SYSTEM_300_ADDRESS_TABLE
    count = 1 + len(group_addresses)
    if count > 0xFF:
        raise TooManyEntries(f"group address table has too many entries: {count - 1}")
    result: list[MemorySegment] = []
    for segment in segments:
        if segment.address <= address < segment.end:
            # The segment's own data holds the count too (a write of its seed).
            data = bytearray(segment.data)
            data[address - segment.address] = count
            segment = replace(segment, data=bytes(data))
        result.append(segment)
    # The count is written as a group table of its own: by a download of the group
    # communication, not by one of the parameters alone.
    result.append(MemorySegment(address, bytes([count]), b"\xff", group_table=True))
    return result


def _allocated_address(application: Application, lsm: int) -> int | None:
    """The address of the first segment the application's own procedure allocates for the
    load state machine ``lsm``, if it allocates one."""
    from xknxeditor.namespaces.intermediate.ld_ctrl_abs_segment_t import (
        LdCtrlAbsSegment,
    )

    procedures = application.load_procedures
    for procedure in procedures.load_procedure if procedures is not None else ():
        for control in procedure.choice:
            if isinstance(control, LdCtrlAbsSegment) and control.lsm_idx == lsm:
                return control.address
    return None


def _group_communication_properties(
    application: Application,
    ui: DynamicUI,
    gc: GroupCommunication,
    factory_image: FactoryImage | None = None,
) -> PropertyTables:
    """Build the group communication tables of a device that holds them as properties
    (System 300, see :mod:`.tables_system300`).

    The group addresses and links are those of the System B tables. Every group object
    number up to the highest gets its flags: an active object from its configuration, any
    other object from its own flags (its communication flag only while linked, unless the
    factory image holds the table), a hole in the numbering none.
    """
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

    indexer = ApplicationIndexer(application.program)
    number_of: dict[str, int] = {}
    for ref_id, ref in indexer.com_object_refs.items():
        com_object = indexer.com_objects.get(ref.ref_id)
        if com_object is not None:
            number_of[ref_id] = com_object.number

    links = _active_links(ui, gc, number_of)
    group_addresses = sorted({link.group_address for link in links})
    index_of = group_address_index_b(group_addresses)
    associations = [
        Association(
            index_of[link.group_address] - 1,
            number_of[link.com_object_ref_id],
            sending=link.sending,
        )
        for link in links
    ]
    _validate_table_capacity(application, group_addresses, associations)
    linked_numbers = {association.group_object_number for association in associations}

    by_link = _communication_by_link(application, factory_image, None)
    product_flags = None if by_link else _product_communication(application)
    if gc.group_object_descriptors is not None:
        visible = dict(gc.group_object_descriptors)
    else:
        visible = _resolved_group_object_descriptors(
            ui, linked_numbers, by_link=by_link
        )
    # Objects the device instantiates; recovered descriptors stand for themselves.
    active_numbers = (
        {
            number_of[ref_id]
            for ref_id in ui.instantiated_com_object_ref_ids()
            if ref_id in number_of
        }
        if gc.group_object_descriptors is None
        else set(visible)
    )
    static_objects = {
        com_object.number: com_object for com_object in indexer.com_objects.values()
    }
    highest_number = max(
        {*static_objects, *number_of.values(), *visible, *linked_numbers}, default=0
    )
    flags: dict[int, int] = {}
    for number in range(1, highest_number + 1):
        descriptor = visible.get(number)
        if active_numbers and number not in active_numbers:
            descriptor = None
        if descriptor is not None:
            flags[number] = descriptor[0]
        elif number in static_objects:
            flags[number] = _static_flag_byte(
                static_objects[number],
                _inactive_communication(number, linked_numbers, product_flags),
            )
        else:
            flags[number] = _HOLE_FLAGS
    return property_tables(group_addresses, associations, flags, highest_number)


def _active_links(
    ui: DynamicUI, gc: GroupCommunication, number_of: dict[str, int]
) -> list[GroupObjectLink]:
    from xknxeditor.prod.parser_v2.ui import UiComObject, UiParameterBlock, UiTab

    active: set[str] = set()
    stack: list[object] = list(ui.ui())
    while stack:
        node = stack.pop()
        if isinstance(node, UiComObject):
            active.add(node.ref_id)
            number_of[node.ref_id] = node.number
        elif isinstance(node, (UiTab, UiParameterBlock)):
            stack.extend(node.children)
    active = ui.instantiated_com_object_ref_ids() or active
    result: list[GroupObjectLink] = []
    for link in gc.links:
        number = number_of.get(link.com_object_ref_id)
        if number is None:
            raise ImageError(
                f"unknown communication object ref {link.com_object_ref_id!r}"
            )
        if gc.group_object_descriptors is not None:
            enabled = number in gc.group_object_descriptors
        else:
            enabled = link.com_object_ref_id in active
        if enabled:
            result.append(link)
    return with_sending_links(result)


def _validate_table_capacity(
    application: Application,
    addresses: Sequence[int],
    associations: Sequence[Association],
) -> None:
    for name, table, count in (
        ("address", application.program.static.address_table, len(addresses)),
        (
            "association",
            application.program.static.association_table,
            len(associations),
        ),
    ):
        if table is not None and count > table.max_entries:
            raise TooManyEntries(
                f"{name} table has {count} entries; MaxEntries={table.max_entries}"
            )


def group_table_limits(application: Application) -> GroupTableLimits:
    """How many group addresses and links :func:`build_image` accepts for a device of
    ``application``, told without building the image. It mirrors the checks of the table
    builders, and tells nothing where they depend on more than the two numbers: the reserved
    slots of a BCU1 or BCU2 association list can take up places of their own."""
    static = application.program.static
    address_table, association_table = static.address_table, static.association_table
    addresses = None if address_table is None else address_table.max_entries
    links = None if association_table is None else association_table.max_entries
    mask_version = device_mask_version(application)
    if property_group_tables(mask_version):
        return GroupTableLimits(addresses, links)
    if mask_number(mask_version) == _SYSTEM_300:
        return GroupTableLimits(_at_most(addresses, _OCTET_ADDRESSES), links)
    code = static.code
    segments = {s.id: s for s in code.absolute_segment} if code is not None else {}
    relative = {s.id for s in code.relative_segment} if code is not None else set[str]()
    if (
        address_table is None
        or address_table.code_segment is None
        or address_table.code_segment in relative
    ):
        # System B: the counts have two octets.
        return GroupTableLimits(_at_most(addresses, 0xFFFF), _at_most(links, 0xFFFF))
    system1 = bcu1_association_table(mask_version)
    if system1 or bcu2_association_table(mask_version):
        return _bcu_table_limits(application, segments, system1=system1)
    if address_table.code_segment in segments:
        addresses = _at_most(addresses, _OCTET_ADDRESSES)
    if (
        association_table is None
        or association_table.code_segment is None
        or association_table.code_segment not in segments
    ):
        # No association table is written, and nothing is packed.
        return GroupTableLimits(
            _OCTET_ADDRESSES if _packs_group_tables(application) else addresses
        )
    try:
        # Where the tables are without a group address.
        packed = packed_group_tables(application, _ADDRESS_TABLE_HEAD)
    except TooManyEntries:
        return GroupTableLimits()
    if packed is None:
        return GroupTableLimits(addresses, _at_most(links, 0xFF))
    # The address table is packed while it fits into its declared segment, else MaxEntries
    # counts.
    packed_to = (packed.declared_address_size - _ADDRESS_TABLE_HEAD) // 2
    return GroupTableLimits(
        addresses=min(_OCTET_ADDRESSES, max(packed_to, address_table.max_entries)),
        links=0xFF,
        # Without the count octet of the association table.
        shared=packed.association_length - 1,
        links_known_to=packed_to,
    )


# The count and the device address before the group addresses of an address table, and how many
# of them its count octet, which includes the device address, allows.
_ADDRESS_TABLE_HEAD = 3
_OCTET_ADDRESSES = 0xFE


def _at_most(entries: int | None, most: int) -> int | None:
    return None if entries is None else min(entries, most)


def _bcu_table_limits(
    application: Application,
    segments: Mapping[str, ApplicationProgramStaticCodeAbsoluteSegment],
    *,
    system1: bool,
) -> GroupTableLimits:
    """The limits of :func:`_bcu_group_tables`. An association list has at least one entry for
    each link, so more links than places are refused whatever its reserved slots are."""
    static = application.program.static
    addresses, associations = static.address_table, static.association_table
    if addresses is None or associations is None:
        return GroupTableLimits()
    if not dynamic_tables(application):
        return GroupTableLimits(
            _at_most(addresses.max_entries, _OCTET_ADDRESSES),
            _at_most(associations.max_entries, 0xFF),
        )
    if system1:
        shared = 2 * (addresses.max_entries + associations.max_entries)
        return GroupTableLimits(_OCTET_ADDRESSES, 0xFF, shared)
    segment = segments.get(associations.code_segment or "")
    if segment is None:
        return GroupTableLimits(_OCTET_ADDRESSES, 0xFF)
    end = (
        segment.address + (associations.offset or 0) + 1 + 2 * associations.max_entries
    )
    start = _GROUP_ADDRESSES + _address_checksum(application) + 1
    return GroupTableLimits(_OCTET_ADDRESSES, 0xFF, max(0, end - start))


def _tables_in_memory(application: Application) -> bool:
    """Whether the group tables lie in a code segment of the standard memory. Tables in a
    relative segment live in their objects' relative memory, as without a code segment."""
    static = application.program.static
    table = static.address_table
    if table is None or table.code_segment is None:
        return False
    relative = static.code.relative_segment if static.code is not None else ()
    return all(segment.id != table.code_segment for segment in relative)


def _object_table_address(
    table: ApplicationProgramStaticComObjectTable, base: int
) -> int:
    """The address of the group object table in the code segment that starts at ``base``."""
    return base + (table.offset or 0)


def communication_follows_links(
    application: Application, factory_image: FactoryImage | None
) -> bool:
    """Whether the group object table :func:`build_image` makes has the communication flag
    of an object without a link off, whatever the object's own flag is.

    Read off a device, such a flag then says nothing about the object's own. False when the
    objects keep their own flag (see ``_communication_by_link``) and when a download does
    not write the table.
    """
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

    mask_version = device_mask_version(application)
    if not property_group_tables(mask_version):
        if mask_number(mask_version) == _SYSTEM_300:
            return False
        if _tables_in_memory(application):
            table = application.program.static.com_object_table
            if table is None or table.code_segment is None:
                return False
            indexer = ApplicationIndexer(application.program)
            if table.code_segment not in indexer.code_segments:
                return False
            base = indexer.segment_base_addr(table.code_segment)
            return _communication_by_link(
                application, factory_image, _object_table_address(table, base)
            )
    return _communication_by_link(application, factory_image, None)


def _communication_by_link(
    application: Application,
    factory_image: FactoryImage | None,
    table_address: int | None,
) -> bool:
    """Whether only active, linked objects get the communication bit.

    That is the rule unless the product's factory image holds the group object table
    (at the mask's resource location, or at ``table_address`` in memory): then every
    object keeps its own communication flag.
    """
    if factory_image is None:
        return True
    resources = bundled_mask_resources(device_mask_version(application))
    location = (
        resources.location(ResourceName.GROUP_OBJECT_TABLE) if resources else None
    )
    for segment in factory_image.segments:
        if (
            location is not None
            and location.address_space is ResourceAddrSpace.RELATIVE_MEMORY
            and segment.location is FactoryLocation.RELATIVE_MEMORY
            and segment.object_ref == location.interface_object_ref
            and segment.property_id == location.property_id
            and segment.address == (location.start_address or 0)
        ):
            return False
        if segment.location is FactoryLocation.MEMORY and segment.address in (
            table_address,
            location.start_address
            if location is not None
            and location.address_space is ResourceAddrSpace.STANDARD_MEMORY
            else None,
        ):
            return False
    return True


def _product_communication(application: Application) -> dict[int, bool]:
    """The communication flag of each group object of the application, by number."""
    table = application.program.static.com_object_table
    return {
        com_object.number: com_object.communication_flag is Enable.ENABLED
        for com_object in (table.com_object if table is not None else ())
    }


def _resolved_group_object_descriptors(
    ui: DynamicUI,
    linked_numbers: set[int],
    *,
    by_link: bool = True,
    memory_sizes: bool = False,
) -> dict[int, tuple[int, int]]:
    """Map each active object's number to its ``(flag byte, size code)``.

    Walks the configured UI so flags and size come from the resolved com object
    reference. With ``by_link``, unlinked active objects retain all flags except
    communication. ``memory_sizes`` takes the size codes of a BCU1/BCU2 record (see
    :func:`memory_size_code`); otherwise an object without a size code is left out.
    """
    from xknxeditor.prod.parser_v2.ui import UiComObject, UiParameterBlock, UiTab

    descriptors: dict[int, tuple[int, int]] = {}
    stack: list[object] = list(ui.ui())
    while stack:
        node = stack.pop()
        if isinstance(node, UiComObject):
            if memory_sizes:
                size = memory_size_code(node.object_size)
            else:
                try:
                    size = size_code(node.object_size)
                except ImageError:
                    continue
            flags = com_object_flag_byte(
                priority=node.priority or "Low",
                communication=node.communication
                and (not by_link or node.number in linked_numbers),
                read=node.read,
                write=node.write,
                transmit=node.transmit,
                update=node.update,
                read_on_init=node.read_on_init,
            )
            descriptors[node.number] = (flags, size)
        elif isinstance(node, (UiTab, UiParameterBlock)):
            stack.extend(node.children)
    return descriptors


# Layout of a com object table record: 5 octet header, then 4 octet records; the
# flag byte is the first octet of each record (offset 5 + number*4).
_COM_OBJECT_HEADER = 5
_COM_OBJECT_RECORD = 4


def _build_com_object_table(
    seed: bytes,
    ui: DynamicUI,
    linked_numbers: set[int],
    object_numbers: set[int],
    active_numbers: set[int] | None = None,
    product_flags: Mapping[int, bool] | None = None,
    table_offset: int = 0,
    explicit: Mapping[int, tuple[int, int]] | None = None,
) -> tuple[bytes, bytes]:
    """Overlay each com object's flags onto the table seed (the segment, with the table at
    ``table_offset``).

    ``explicit`` (``GroupCommunication.group_object_descriptors``, read off a device)
    gives the ``(flag byte, size code)`` of its objects instead of the UI.

    Follows the Group Object Table definition (3/5/1 Resources, 4.18): an *active*
    com object gets its full flag byte and size recomputed (communication bit set
    only when the object is linked); every other defined object keeps the
    manufacturer's seed flags with just the communication bit toggled by link
    state. This second, seed-preserving path is what a byte-exact download needs
    for realisations whose seed already carries the real per-object flags.
    ``object_numbers`` bounds the table to the objects the application defines, so
    the pass never touches bytes past the table (some products share the segment
    with parameter data).

    ``active_numbers`` is the set of com objects the device actually instantiated
    (its GroupObjectTree). When given, only those are recomputed; the rest are
    seed-preserved even if the parameter-driven UI still shows them. This matches
    genuine implementations, whose table follows the group object's ``Active`` flag: a device in,
    say, "2x Tunable White" mode does not carry the individual per-channel objects
    that the raw parameter defaults would otherwise activate. When ``None`` (a device
    configured from scratch, with no saved instances) every visible object is active.

    ``product_flags`` (the objects' own communication flags, used when the factory
    image holds the table) replaces the link state as the source of the communication
    bit, for active and other objects alike.
    """
    from xknxeditor.prod.parser_v2.ui import UiComObject, UiParameterBlock, UiTab

    descriptors: list[ComObjectDescriptor] = [
        ComObjectDescriptor(number=number, flags=flags, size=size)
        for number, (flags, size) in (explicit or {}).items()
    ]
    stack: list[object] = list(ui.ui()) if explicit is None else []
    while stack:
        node = stack.pop()
        if isinstance(node, UiComObject):
            if active_numbers is not None and node.number not in active_numbers:
                # Not instantiated by this device: leave to the seed-preserving pass.
                continue
            try:
                size = size_code(node.object_size)
            except ImageError:
                continue
            flags = com_object_flag_byte(
                priority=node.priority or "Low",
                communication=node.communication
                and (product_flags is not None or node.number in linked_numbers),
                read=node.read,
                write=node.write,
                transmit=node.transmit,
                update=node.update,
                read_on_init=node.read_on_init,
            )
            descriptors.append(
                ComObjectDescriptor(number=node.number, flags=flags, size=size)
            )
        elif isinstance(node, (UiTab, UiParameterBlock)):
            stack.extend(node.children)

    data, mask = build_com_object_table(
        seed, descriptors, header_size=table_offset + _COM_OBJECT_HEADER
    )
    visible = {descriptor.number for descriptor in descriptors}
    data, mask = bytearray(data), bytearray(mask)
    for number in object_numbers:
        if number in visible:
            continue
        offset = table_offset + _COM_OBJECT_HEADER + number * _COM_OBJECT_RECORD
        if offset >= len(data):
            continue
        flags = seed[offset] & ~COMMUNICATION_FLAG
        if _inactive_communication(number, linked_numbers, product_flags):
            flags |= COMMUNICATION_FLAG
        data[offset] = flags
        mask[offset] = 0xFF
    return bytes(data), bytes(mask)


def _inactive_communication(
    number: int, linked_numbers: set[int], product_flags: Mapping[int, bool] | None
) -> bool:
    """The communication bit of an object the device does not instantiate: its own flag
    when ``product_flags`` is given, else whether it is linked."""
    if product_flags is not None:
        return product_flags.get(number, False)
    return number in linked_numbers


def _object_count(
    data: bytes, mask: bytearray, at: int, count: int
) -> tuple[tuple[int, int], ...]:
    """Mark the object count at ``at`` for writing, and return the partial octets for it.

    The count is the number of records. A full download keeps the product's octet when it
    differs (the product data is inconsistent then); a partial download of the group
    communication writes the count, one of the parameters alone neither (the table is not
    written then, see ``MemorySegment.group_table``).
    """
    if at >= len(data):
        return ()
    mask[at] = 0xFF
    count &= 0xFF
    return () if data[at] == count else ((at, count),)


def _m112_table_writes(
    data: bytes, mask: bytes, table_offset: int, record_count: int
) -> tuple[bytes, tuple[tuple[int, int], ...]]:
    """Mask the whole GroupObjectTable_M112 up to the last record for writing.

    The table is the object count, the RAM flags table pointer (2 octets) and a 4-octet
    record per object number. A partial download writes the count and the pointers from
    the seed along with the flags and sizes, not just those.
    """
    written = bytearray(mask)
    partial = _object_count(data, written, table_offset, record_count)
    end = min(len(written), table_offset + 3 + record_count * _COM_OBJECT_RECORD)
    for offset in range(table_offset + 1, end):
        written[offset] = 0xFF
    return bytes(written), partial


# GroupObjectTable_Bcu1x and GroupObjectTable_Bcu2: the object count, the RAM flags table
# pointer and a 3-octet record per object number: the value pointer, the flag byte and
# the type byte. Which masks those are is the flavour, not a nibble of the mask version
# (see resources.py).
_SHORT_HEADER = 2
_SHORT_RECORD = 3
# Bit 7 of every BCU1 flag byte is set.
BCU1_FLAGS = 0x80
# Applications (id prefixes) whose value pointers in a BCU2 table are not written.
BCU2_HIDDEN_POINTERS = (
    "M-00FD_A-0006-10",
    "M-00FD_A-0001-11",
    "M-00FD_A-0001-1B",
    "M-00FD_A-0003-10",
    "M-00FD_A-0007-10",
    "M-00FD_A-0008-10",
    "M-00FD_A-0009-10",
    "M-00FD_A-000A-10",
    "M-00FD_A-000B-10",
    "M-00FD_A-000C-10",
)
# The flag byte of a hole in the numbering: no flags, low priority.
_HOLE_FLAGS = 0x03


def _static_flag_byte(com_object: ComObject, communication: bool) -> int:
    """The flag byte of an object the device does not instantiate, from its own flags."""
    return com_object_flag_byte(
        priority=com_object.priority.value,
        communication=communication,
        read=com_object.read_flag is Enable.ENABLED,
        write=com_object.write_flag is Enable.ENABLED,
        transmit=com_object.transmit_flag is Enable.ENABLED,
        update=com_object.update_flag is Enable.ENABLED,
        read_on_init=com_object.read_on_init_flag is Enable.ENABLED,
    )


def _short_com_object_table(
    seed: bytes,
    ui: DynamicUI,
    linked_numbers: set[int],
    active_numbers: set[int] | None,
    product_flags: Mapping[int, bool] | None,
    application: Application,
    table_offset: int,
    record_count: int,
    *,
    set_flags: int = 0,
    pointers: bool = True,
    count_unset: bool = False,
    explicit: Mapping[int, tuple[int, int]] | None = None,
) -> tuple[bytes, bytes, tuple[tuple[int, int], ...]]:
    """Write a table of 3-octet records at ``table_offset`` of its segment seed.

    Every record gets its flag byte: an active object from its configuration (or from
    ``explicit``, the descriptors read off a device), any other
    object from its own flags, a hole in the numbering none; ``set_flags`` are set in
    each. Bit 5 of the flag byte stays as the seed has it. An active object also gets its
    size in the type byte, whose top two bits stay. The count, the RAM flags table
    pointer and the value pointers (with ``pointers``) are written from the seed; a count
    the product data leaves unset (``count_unset``) is the number of records.
    """
    data, mask = bytearray(seed), bytearray(len(seed))
    if table_offset >= len(data):
        logger.warning(
            "group object table at offset %d lies past its code segment of %d octets: "
            "it is not written",
            table_offset,
            len(data),
        )
    if count_unset and table_offset < len(data):
        data[table_offset] = record_count & 0xFF
    partial = _object_count(bytes(data), mask, table_offset, record_count)
    if table_offset + 1 < len(mask):
        mask[table_offset + 1] = 0xFF
    table = application.program.static.com_object_table
    static_objects = {
        com_object.number: com_object
        for com_object in (table.com_object if table is not None else ())
    }
    visible = (
        dict(explicit)
        if explicit is not None
        else _resolved_group_object_descriptors(
            ui, linked_numbers, by_link=product_flags is None, memory_sizes=True
        )
    )
    for number in range(record_count):
        record = table_offset + _SHORT_HEADER + number * _SHORT_RECORD
        if record + _SHORT_RECORD > len(data):
            break
        descriptor = visible.get(number)
        if active_numbers is not None and number not in active_numbers:
            descriptor = None
        if descriptor is not None:
            flags, size = descriptor
            data[record + 2] = (data[record + 2] & 0xC0) | (size & 0x3F)
        elif number in static_objects:
            flags = _static_flag_byte(
                static_objects[number],
                _inactive_communication(number, linked_numbers, product_flags),
            )
        else:
            flags = _HOLE_FLAGS
        data[record + 1] = (
            (data[record + 1] & SEGMENT_SELECTOR_BIT)
            | (flags & ~SEGMENT_SELECTOR_BIT)
            | set_flags
        )
        if pointers:
            mask[record] = 0xFF
        mask[record + 1] = mask[record + 2] = 0xFF
    return bytes(data), bytes(mask), partial
