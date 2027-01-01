"""Per-mask resource map from the KNX master data.

A device mask does not describe its download with a manufacturer id or a nibble
of the mask version. ``MaskVersion`` / ``HawkConfigurationData`` publishes two
catalogues, and the download follows those.

``Features`` are integers on the mask. The one that changes the transport is
``PropertyMappedLsms``. ``1`` means each Load State Machine is
``PID_LOAD_STATE_CONTROL`` (object, property 5, 10 octets). ``0`` means the
mask's memory load-control record. MV-0705 and MV-5705 publish both a
``LoadControl_M112`` address at ``0x0104`` and ``PropertyMappedLsms`` = 1; the
feature wins, and the procedure writes the property. MV-0700 and MV-0701 leave
the feature at 0 and write the 11-octet record. ``memory_mapped_lsm`` still
reports that memory address for the property-mapped M112 masks, because the
product procedure is the absolute-segment one and a partial download has to
run it in full. The transport decision is ``property_mapped_lsms``, which the
procedure checks before it touches the memory record.

``Resources`` name a loadable object (the address table, the association
table, the group-object table, a load control, the individual address). Each
resource has a ``Location`` and a ``ResourceType`` ``Flavour``.

The location's address space says where the bytes sit:

- ``StandardMemory`` / ``UserMemory``: a fixed address (``StartAddress``).
- ``Pointer``: the product XML address is the maximum span. ETS may place the
  used table inside that span. The flavour says whether it slides.
- ``RelativeMemory``: System B, addressed from an interface object.
- ``SystemProperty`` / ``Property``: an interface object and a property id.
- ``Constant``: a fixed value, not a write.
- ``None``: the resource has a flavour and no address. MV-0705's group-object
  table is this: the table lives in the application segment, and the flavour
  says which record to write there.

The flavour is which realisation of that resource this mask uses. The set is
closed; a new device uses one of these, or the master data has grown a new
one and the generator has to learn it.

Address table:

- ``AddressTable_Bcu1`` in standard memory is a one-octet head followed by the
  individual address. On BCU1 the head is the pointer at ``0x0116``. On BIM
  M112 (MV-0700, MV-0701, MV-0705, MV-2705, MV-5705) the head is the count at
  ``0x4000``. Either way the two octets after the head are the device's own
  address and stay out of an application segment write that covers them.
- ``AddressTable_Bcu1PL`` is the same layout for the powerline masks
  (MV-1011..MV-1013), head at ``0x0116``.
- ``AddressTable_Bcu1`` as a ``Pointer`` (BCU2, MV-0020 / MV-0021 / MV-0025)
  has no fixed head. The individual address is the separate
  ``IndividualAddress`` resource at ``0x0117``, length 2, and those two octets
  are the ones a segment write leaves alone.
- ``AddressTable_SystemB`` is relative memory (MV-07B0 and the other System B
  masks). Nothing in the low EEPROM or at ``0x4001`` is reserved for it.

Association table:

- ``AssociationTable_Bcu1`` is the one-octet association list (a count, then
  one ``[address index, object number]`` entry per link), placed at the
  ``GroupAssociationTablePtr`` inside the shared BCU1 EEPROM segment. A second
  link to the same object is another entry. An unlinked object is left out.
  The powerline masks use this same flavour.
- ``AssociationTable_Bcu2`` is the BCU2 table reached through its pointer. It
  is not the BCU1 slot layout and not the M112 list.
- ``AssociationTable_M112`` is the list of ``[address index, object number]``
  pairs. The product data declares it at its maximum size. When the
  application has ``DynamicTableManagement``, the download allocates only the
  used address table and places the association table immediately after it, up
  to the end of the association table's ``MaxEntries``; only the room left
  bounds the tables then. Without it both tables stay at their declared place,
  each bounded by its ``MaxEntries``, and the octets of their segments after
  those entries are written from the segment data.
- ``AssociationTable_SystemB`` is the relative System B table.

Group-object table:

- ``GroupObjectTable_Bcu10``, ``GroupObjectTable_Bcu11`` and
  ``GroupObjectTable_Bcu1PL`` are the 3-octet records inside the shared EEPROM
  segment (a count, then flag in the third octet of each record). Laying a
  4-octet System B record out from the start of that segment overwrites the
  application id and the table pointers.
- ``GroupObjectTable_Bcu2`` is the BCU2 table. MV-002x uses it: the count, the
  RAM flags table pointer, then a 3-octet record per object number (value
  pointer, flags, type). Every record gets a flag byte, also an object the
  device does not instantiate (its own flags) and a hole (none).
- ``GroupObjectTable_M112`` is the count, a 2-octet RAM flags table pointer and
  a 4-octet record per object number (value pointer, flags, size), so a flag at
  ``5 + number * 4`` from the table. The communication bit ``0x04`` is cleared
  for an unused static object and for a hole in the numbering. That rule is the
  encoder, shared by every mask with this record.
- Both counts are the highest object number + 1. A full download keeps the
  product's count octet when it differs; a partial download writes the count.
- ``GroupObjectTable_SystemB`` is the relative System B record.
  ``GroupObjectTable_System300`` is a property: the three tables are written as
  the elements of ``PID_TABLE`` and ``PID_GRPOBJTABLE`` (see ``tables_system300``).

Load control:

- ``LoadControl_Bcu2`` is the property event, including on System B
  (MV-07B0's ``ApplicationLoadControl`` is object 4, property 5) and on
  MV-2705, which is property-mapped M112 tables with this load-control flavour
  rather than the memory record.
- ``LoadControl_M112`` is the 11-octet memory record. Octet 0 is
  ``(lsm << 4) | opcode``. An additional record inserts a reserved 0 after the
  segment type. It is written only when ``PropertyMappedLsms`` is 0. When the
  feature is 1 the events are property writes to the LSM index, and an index
  the device has no load state machine for (5 on MV-0705) is not sent.

A mask can carry two ``HawkConfigurationData`` blocks. The one with
``LegacyVersion`` unset is the mask. The other is an older view of the same
version: MV-07B0's second block is BCU1/M112 tables at ``0x4000`` with
``PropertyMappedLsms`` 0, and MV-091A's first block is the legacy one. The
generator keeps the current block. Inside that block BCU2 lists a pointer
twice, ``MgmtStyle`` ``simple`` (the memory address) and ``lsm`` (the
property). ``PropertyMappedLsms`` selects the ``lsm`` occurrence.

``LegacyPatchManufacturerIdInTaskSegment`` is an application option. It is not
a feature and not a flavour. A memory-mapped mask is not a reason to rewrite
the task-segment manufacturer.

The fixed line-coupler octets at ``0x010D``-``0x011C`` are still chosen by the
091x mask family. No resource flavour describes that map.

When a download mismatches ETS, read this mask's feature and flavours before
editing. A flavour that is already implemented is a regression test. A flavour
the bundled table lacks is a generator change
(``packages/download/tools/gen_mask_resources.py`` against ``knx_master.xml``).
A manufacturer test or a new set of mask ids is the branch this table replaces.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from types import MappingProxyType
from typing import TYPE_CHECKING, cast

from xknxeditor.namespaces.intermediate.hawk_configuration_data_t import (
    HawkConfigurationData,
)
from xknxeditor.namespaces.intermediate.hawk_configuration_data_t_features_feature_name import (
    HawkConfigurationDataFeaturesFeatureName as MaskFeature,
)
from xknxeditor.namespaces.intermediate.hawk_configuration_data_t_resources_resource import (
    HawkConfigurationDataResourcesResource,
)
from xknxeditor.namespaces.intermediate.hawk_configuration_data_t_resources_resource_resource_type_flavour import (
    HawkConfigurationDataResourcesResourceResourceTypeFlavour as ResourceFlavour,
)
from xknxeditor.namespaces.intermediate.resource_addr_space_t import ResourceAddrSpace
from xknxeditor.namespaces.intermediate.resource_location_t import ResourceLocation
from xknxeditor.namespaces.intermediate.resource_mgmt_style_t import ResourceMgmtStyle
from xknxeditor.namespaces.intermediate.resource_name_t import ResourceName

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from xknxeditor.prod import MasterData

# Bundled per-mask resource table (see mask_resources.json / packages/download/tools/gen_mask_resources.py).
# A resource row is [addressSpace, interfaceObjectRef, propertyId, startAddress, flavour, length],
# followed by [addressSpace, interfaceObjectRef, propertyId, startAddress] of its ImgLocation
# when the master data gives it one, then the occurrence of the location's interface object
# when it is not the first (the image fields empty when there is no ImgLocation). ``memory``
# lists the mask's memory segments in standard memory as [start, length].
_BUNDLED_TABLE = "mask_resources.json"
_ROW_SPACE = 0
_ROW_OBJECT = 1
_ROW_PROPERTY = 2
_ROW_START = 3
_ROW_FLAVOUR = 4
_ROW_LENGTH = 5
_ROW_IMAGE_SPACE = 6
_ROW_IMAGE_OBJECT = 7
_ROW_IMAGE_PROPERTY = 8
_ROW_IMAGE_START = 9
_ROW_OCCURRENCE = 10
# Address spaces of a resource in memory.
_MEMORY_SPACES = frozenset(
    {ResourceAddrSpace.STANDARD_MEMORY, ResourceAddrSpace.USER_MEMORY}
)

# BIM M112 loadable-part index to the named LoadStatus resource. Missing names
# mean that LSM has no status byte to poll.
_LSM_STATUS_RESOURCES: MappingProxyType[int, ResourceName] = MappingProxyType(
    {
        1: ResourceName.GROUP_ADDRESS_TABLE_LOAD_STATUS,
        2: ResourceName.GROUP_ASSOCIATION_TABLE_LOAD_STATUS,
        3: ResourceName.APPLICATION_LOAD_STATUS,
        4: ResourceName.GROUP_OBJECT_TABLE_LOAD_STATUS,
        5: ResourceName.PEIPROG_LOAD_STATUS,
    }
)

# The load controls of the load state machines, and their property on a property-mapped
# mask (PID_LOAD_STATE_CONTROL).
_LOAD_CONTROLS = (
    ResourceName.GROUP_ADDRESS_TABLE_LOAD_CONTROL,
    ResourceName.GROUP_ASSOCIATION_TABLE_LOAD_CONTROL,
    ResourceName.APPLICATION_LOAD_CONTROL,
    ResourceName.PEIPROG_LOAD_CONTROL,
    ResourceName.GROUP_OBJECT_TABLE_LOAD_CONTROL,
    ResourceName.GROUP_FILTER_TABLE_LOAD_CONTROL,
)
_PID_LOAD_STATE_CONTROL = 5

# Address spaces that place a resource in interface object relative memory (the
# System B group communication tables and parameter segment).
_RELATIVE_SPACES = frozenset(
    {
        ResourceAddrSpace.RELATIVE_MEMORY,
        ResourceAddrSpace.RELATIVE_MEMORY_BY_OBJECT_TYPE,
    }
)

# 3-octet group-object records in the shared BCU EEPROM segment.
_BCU1_GROUP_OBJECT_FLAVOURS = frozenset(
    {
        ResourceFlavour.GROUP_OBJECT_TABLE_BCU10,
        ResourceFlavour.GROUP_OBJECT_TABLE_BCU11,
        ResourceFlavour.GROUP_OBJECT_TABLE_BCU1_PL,
    }
)

# Standard-memory address tables whose first octet is a head and whose next
# two octets are the individual address.
_ADDRESS_TABLE_WITH_INDIVIDUAL = frozenset(
    {
        ResourceFlavour.ADDRESS_TABLE_BCU1,
        ResourceFlavour.ADDRESS_TABLE_BCU1_PL,
    }
)


@dataclass(frozen=True, slots=True)
class MaskResources:
    """The resolved resources of a single device mask version."""

    _by_name: Mapping[ResourceName, ResourceLocation]
    # Octet length per resource, where the master data gives it.
    _lengths: Mapping[ResourceName, int] = MappingProxyType({})
    _flavours: Mapping[ResourceName, ResourceFlavour] = MappingProxyType({})
    _features: Mapping[MaskFeature, int] = MappingProxyType({})
    # Where the download image keeps a resource the device reports elsewhere (its
    # ImgLocation in the master data).
    _images: Mapping[ResourceName, ResourceLocation] = MappingProxyType({})
    # The mask's memory in standard memory, as (start, length).
    _memory: tuple[tuple[int, int], ...] = ()

    def memory(self) -> tuple[tuple[int, int], ...]:
        """The mask's memory segments in standard memory as ``(start, length)``: with the
        application's code segments, the memory a download image has."""
        return self._memory

    def location(self, name: ResourceName) -> ResourceLocation | None:
        """The raw location of a named resource, or ``None`` if the mask lacks it."""
        return self._by_name.get(name)

    def length(self, name: ResourceName) -> int | None:
        """The octet length of a named resource, if known."""
        return self._lengths.get(name)

    def flavour(self, name: ResourceName) -> ResourceFlavour | None:
        """The realisation of a named resource, or ``None`` if the mask lacks it."""
        return self._flavours.get(name)

    def feature(self, name: MaskFeature) -> int | None:
        """A mask feature value, or ``None`` when the mask does not publish it."""
        return self._features.get(name)

    def property_ref(self, name: ResourceName) -> tuple[int, int] | None:
        """Return ``(interface object ref, property id)`` for a property resource."""
        location = self._by_name.get(name)
        if (
            location is None
            or location.address_space != ResourceAddrSpace.SYSTEM_PROPERTY
            or location.interface_object_ref is None
            or location.property_id is None
        ):
            return None
        return location.interface_object_ref, location.property_id

    def memory_address(self, name: ResourceName) -> int | None:
        """Return the start address for a memory-located resource, else ``None``."""
        location = self._by_name.get(name)
        if location is None or location.address_space not in _MEMORY_SPACES:
            return None
        return location.start_address

    def image_address(self, name: ResourceName) -> int | None:
        """Where the download image keeps a resource in memory: its image location when
        the mask gives one, else its location. A BCU 2 reports its application id as
        property 13 of object 3 and keeps it at 0103h, so a segment over 0103h carries
        it. ``None`` when the resource is not in memory."""
        location = self._images.get(name) or self._by_name.get(name)
        if location is None or location.address_space not in _MEMORY_SPACES:
            return None
        return location.start_address

    def is_relative(self, name: ResourceName) -> bool:
        """Whether a resource lives in interface object relative memory (System B)."""
        location = self._by_name.get(name)
        return location is not None and location.address_space in _RELATIVE_SPACES

    def memory_mapped_lsm(self) -> tuple[int, int] | None:
        """Return ``(control_address, lsm1_status_address)`` when the mask publishes one.

        BIM M112 shares one 11-octet load-control address across LSMs. Status
        bytes are looked up per LSM name, not by arithmetic past the last
        documented LoadStatus resource. The address is reported for MV-0705 as
        well: that mask is property-mapped, and ``property_mapped_lsms`` is what
        stops the procedure from writing the record. Callers that need "this
        product procedure uses absolute segments" keep using this tuple.
        """
        control = self.memory_address(ResourceName.APPLICATION_LOAD_CONTROL)
        if control is None:
            control = self.memory_address(ResourceName.GROUP_ADDRESS_TABLE_LOAD_CONTROL)
        status = self.memory_address(ResourceName.GROUP_ADDRESS_TABLE_LOAD_STATUS)
        if control is None or status is None:
            return None
        return control, status

    def memory_mapped_lsm_status(self, index: int) -> int | None:
        """Return the memory LoadStatus address for ``index``, if the mask has one.

        BIM M112 documents LSM 1-3 as address table, association table and
        application. LSM 4/5 exist only when the mask publishes group-object or
        PEI program status. Inventing consecutive addresses past that (e.g.
        ``0xB6EE`` for LSM 5 on MV-0701) makes the device stop answering.
        """
        name = _LSM_STATUS_RESOURCES.get(index)
        if name is None:
            return None
        return self.memory_address(name)

    def omits_load_event(self, index: int) -> bool:
        """Whether a property-mapped ``LoadControl_M112`` mask has no load state machine
        ``index``.

        MV-0705's procedure still lists an LSM 5 task segment and load after
        restart, and ETS does not send those events. The LSM index is used as the
        object index, which on this mask is the first application object; it rejects
        property 5. The second (PEI) program is LSM 4 there: the mask publishes no
        LoadStatus for it either, but its object, and ETS unloads it.

        Also true for a load state machine only the image has (see :meth:`lsm_object`).
        """
        if self._lsm_not_on_device(index):
            return True
        if self.feature(MaskFeature.PROPERTY_MAPPED_LSMS) != 1:
            return False
        flavour = self.flavour(ResourceName.APPLICATION_LOAD_CONTROL)
        if flavour is None:
            flavour = self.flavour(ResourceName.GROUP_ADDRESS_TABLE_LOAD_CONTROL)
        if flavour is not ResourceFlavour.LOAD_CONTROL_M112:
            return False
        if index == self.m112_second_program():
            return False
        name = _LSM_STATUS_RESOURCES.get(index)
        if name is None:
            return False
        return self.location(name) is None

    def m112_second_program(self) -> int | None:
        """The object of the second (PEI) program on a property-mapped ``LoadControl_M112``
        mask, which is also its load state machine; ``None`` on other masks."""
        if (
            self.feature(MaskFeature.PROPERTY_MAPPED_LSMS) != 1
            or self.memory_mapped_lsm() is None
        ):
            return None
        program = self.property_ref(ResourceName.PEIPROG_ID)
        return None if program is None else program[0]

    def lsm_object(self, index: int) -> int:
        """The device's interface object of the load state machine a load procedure
        numbers ``index``.

        A mask can keep a load state machine on another object than the download image
        numbers it: its load control's ``ImgLocation`` is property 5 of the object the
        image uses, its ``Location`` property 5 of the device's object. The System 300
        configuration 01000000000000000000 keeps the association table's machine on
        object 6 and the application's on object 7; its product procedures number them 2
        and 3, its own procedures as the device does (its Unload: 1, 6 and 7). The load
        state is read where the device keeps it, so it is written there too. ``index``
        itself when no load control maps it (also for a machine only the image has, see
        :meth:`omits_load_event`).
        """
        for name in _LOAD_CONTROLS:
            if _lsm_of(self._images.get(name)) == index:
                device = _lsm_of(self._by_name.get(name))
                if device is not None:
                    return device
        return index

    def _lsm_not_on_device(self, index: int) -> bool:
        """Whether the image numbers a load state machine ``index`` the device does not
        have: its load control has an image location and no location (the PEI program
        of the System 300 configuration 01000000000000000000), and no load control of the
        device is on that object."""
        image_only = any(
            _lsm_of(self._images.get(name)) == index and name not in self._by_name
            for name in _LOAD_CONTROLS
        )
        return image_only and not any(
            _lsm_of(self._by_name.get(name)) == index for name in _LOAD_CONTROLS
        )

    def reserved_addresses(self) -> frozenset[int]:
        """Octets a segment write leaves untouched because the device owns them.

        ``IndividualAddress`` in standard memory (BCU1, BCU2, powerline: 2
        octets at ``0x0117``). And, for ``AddressTable_Bcu1`` /
        ``AddressTable_Bcu1PL`` in standard memory, the two octets after the
        one-octet head: the same individual address on BCU1, the address inside
        the M112 table at ``0x4000``.
        """
        addresses: set[int] = set()
        individual = self.memory_address(ResourceName.INDIVIDUAL_ADDRESS)
        if individual is not None:
            length = self.length(ResourceName.INDIVIDUAL_ADDRESS) or 2
            addresses.update(range(individual, individual + length))
        start = self.memory_address(ResourceName.GROUP_ADDRESS_TABLE)
        if (
            start is not None
            and self.flavour(ResourceName.GROUP_ADDRESS_TABLE)
            in _ADDRESS_TABLE_WITH_INDIVIDUAL
        ):
            addresses.add(start + 1)
            addresses.add(start + 2)
        return frozenset(addresses)


def _lsm_of(location: ResourceLocation | None) -> int | None:
    """The object of a load control at property 5 of an interface object, else ``None``."""
    if (
        location is None
        or location.address_space != ResourceAddrSpace.SYSTEM_PROPERTY
        or location.property_id != _PID_LOAD_STATE_CONTROL
    ):
        return None
    return location.interface_object_ref


def mask_resources(
    master: MasterData | None, mask_version_id: str
) -> MaskResources | None:
    """Resolve the resource map for ``mask_version_id``.

    Prefers the loaded master data (the device's own product data); falls back to
    the bundled per-mask table so any known mask can be downloaded even when the
    loaded product data does not describe it. Returns ``None`` when neither has it.
    Flavour dispatch uses the bundled table, which is the current hawk
    configuration of each mask in ``knx_master.xml``.
    """
    resolved = _from_master(master, mask_version_id)
    return resolved if resolved is not None else bundled_mask_resources(mask_version_id)


def _current_configurations(
    configurations: Sequence[HawkConfigurationData],
) -> Sequence[HawkConfigurationData]:
    """Drop ``LegacyVersion`` blocks when the mask also has a current one."""
    current = [cfg for cfg in configurations if cfg.legacy_version is None]
    return current or configurations


def _property_mapped(configuration: HawkConfigurationData) -> bool:
    if configuration.features is None:
        return False
    return any(
        feature.name is MaskFeature.PROPERTY_MAPPED_LSMS and feature.value == 1
        for feature in configuration.features.feature
    )


def _prefer_lsm(
    kept: HawkConfigurationDataResourcesResource,
    candidate: HawkConfigurationDataResourcesResource,
    property_mapped: bool,
) -> bool:
    """Replace a ``simple`` pointer with the ``lsm`` property on a property-mapped mask."""
    if not property_mapped:
        return False
    return (
        ResourceMgmtStyle.LSM in candidate.mgmt_style
        and ResourceMgmtStyle.LSM not in kept.mgmt_style
    )


def _from_master(
    master: MasterData | None, mask_version_id: str
) -> MaskResources | None:
    """Build the resource map for ``mask_version_id`` from loaded master data."""
    if master is None:
        return None
    raw = master.raw
    if raw is None or raw.mask_versions is None:
        return None
    for mask_version in raw.mask_versions.mask_version:
        if mask_version.id != mask_version_id:
            continue
        by_name: dict[ResourceName, ResourceLocation] = {}
        images: dict[ResourceName, ResourceLocation] = {}
        lengths: dict[ResourceName, int] = {}
        flavours: dict[ResourceName, ResourceFlavour] = {}
        features: dict[MaskFeature, int] = {}
        chosen: dict[ResourceName, HawkConfigurationDataResourcesResource] = {}
        memory: list[tuple[int, int]] = []
        for configuration in _current_configurations(
            mask_version.hawk_configuration_data
        ):
            property_mapped = _property_mapped(configuration)
            memory += [
                segment
                for segment in _memory_segments(configuration)
                if segment not in memory
            ]
            if configuration.features is not None:
                for feature in configuration.features.feature:
                    features.setdefault(feature.name, feature.value)
            if configuration.resources is None:
                continue
            picked: dict[ResourceName, HawkConfigurationDataResourcesResource] = {}
            for resource in configuration.resources.resource:
                previous = picked.get(resource.name)
                if previous is None or _prefer_lsm(previous, resource, property_mapped):
                    picked[resource.name] = resource
            for name, resource in picked.items():
                chosen.setdefault(name, resource)
        for name, resource in chosen.items():
            location = resource.location
            if location is not None:
                by_name.setdefault(name, location)
            if resource.img_location is not None:
                images.setdefault(name, resource.img_location)
            lengths.setdefault(name, resource.resource_type.length)
            flavour = resource.resource_type.flavour
            if flavour is not None:
                flavours.setdefault(name, flavour)
        if by_name:
            return MaskResources(
                _by_name=by_name,
                _lengths=lengths,
                _flavours=flavours,
                _features=features,
                _images=images,
                _memory=tuple(sorted(memory)),
            )
    return None


def _memory_segments(configuration: HawkConfigurationData) -> list[tuple[int, int]]:
    """The memory segments of a mask configuration in standard memory."""
    segments = configuration.memory_segments
    return [
        (segment.location.start_address, segment.length)
        for segment in (segments.memory_segment if segments is not None else ())
        if segment.location is not None
        and segment.location.address_space is ResourceAddrSpace.STANDARD_MEMORY
        and segment.location.start_address is not None
        and segment.length
    ]


@cache
def _bundled_table() -> Mapping[str, object]:
    """Load the bundled per-mask resource table (cached)."""
    text = (files("xknxeditor.download") / _BUNDLED_TABLE).read_text("utf-8")
    table = _object_dict(json.loads(text))
    return table if table is not None else {}


def mask_number(mask_version: str) -> int | None:
    """The mask version number of a mask id: ``0x0705`` for ``MV-0705``, also with the
    management descriptor some ids carry (``MV-0300-01000001000000000000`` is 0x0300).
    None for an id that does not start with four hex digits."""
    digits = mask_version.removeprefix("MV-")[:4]
    if len(digits) != 4:
        return None
    try:
        return int(digits, 16)
    except ValueError:
        return None


def property_mapped_lsms(mask_version: str) -> bool:
    """Whether ``mask_version`` drives load state machines through a property.

    Reads ``PropertyMappedLsms`` from the bundled table. False for MV-0700 and
    MV-0701, and for any mask the table does not list.
    """
    resources = bundled_mask_resources(mask_version)
    return (
        resources is not None
        and resources.feature(MaskFeature.PROPERTY_MAPPED_LSMS) == 1
    )


def memory_load_states(mask_version: str) -> MaskResources | None:
    """The resources of ``mask_version`` when its load states are read from memory, at
    ``memory_mapped_lsm_status``; None for every other mask.

    Only mask 0701 (0xB6EA to 0xB6EC): real devices answer that read. Mask 0700 lists the
    same addresses, but was not tried on a device.
    """
    if mask_version != "MV-0701":
        return None
    return bundled_mask_resources(mask_version)


def reserved_memory(mask_version: str) -> frozenset[int]:
    """Addresses ``mask_version`` keeps out of application segment data."""
    resources = bundled_mask_resources(mask_version)
    if resources is None:
        return frozenset()
    return resources.reserved_addresses()


def bcu1_group_object_table(mask_version: str) -> bool:
    """Whether the group-object table is the 3-octet BCU1 record."""
    resources = bundled_mask_resources(mask_version)
    if resources is None:
        return False
    return (
        resources.flavour(ResourceName.GROUP_OBJECT_TABLE)
        in _BCU1_GROUP_OBJECT_FLAVOURS
    )


def bcu2_group_object_table(mask_version: str) -> bool:
    """Whether the group-object table is ``GroupObjectTable_Bcu2``: the count, the RAM
    flags table pointer and 3-octet records (value pointer, flags, type)."""
    resources = bundled_mask_resources(mask_version)
    if resources is None:
        return False
    return (
        resources.flavour(ResourceName.GROUP_OBJECT_TABLE)
        is ResourceFlavour.GROUP_OBJECT_TABLE_BCU2
    )


def property_group_tables(mask_version: str) -> bool:
    """Whether the group communication tables are properties (``GroupObjectTable_System300``,
    see :mod:`.tables_system300`)."""
    resources = bundled_mask_resources(mask_version)
    if resources is None:
        return False
    return (
        resources.flavour(ResourceName.GROUP_OBJECT_TABLE)
        is ResourceFlavour.GROUP_OBJECT_TABLE_SYSTEM300
    )


def m112_group_object_table(mask_version: str) -> bool:
    """Whether the group-object table is the 4-octet M112 record.

    Only this flavour has the per-slot communication-bit rule: the bit is cleared
    on static objects without a ComObjectRef and on holes in the numbering.
    ``GroupObjectTable_Bcu2`` (MV-0020/0021/0025) is a different record.
    """
    resources = bundled_mask_resources(mask_version)
    if resources is None:
        return False
    return (
        resources.flavour(ResourceName.GROUP_OBJECT_TABLE)
        is ResourceFlavour.GROUP_OBJECT_TABLE_M112
    )


def bcu1_association_table(mask_version: str) -> bool:
    """Whether the association table is the BCU1 list at its pointer."""
    resources = bundled_mask_resources(mask_version)
    if resources is None:
        return False
    return (
        resources.flavour(ResourceName.GROUP_ASSOCIATION_TABLE)
        is ResourceFlavour.ASSOCIATION_TABLE_BCU1
    )


def bcu2_association_table(mask_version: str) -> bool:
    """Whether the association table is the BCU2 list at its pointer."""
    resources = bundled_mask_resources(mask_version)
    if resources is None:
        return False
    return (
        resources.flavour(ResourceName.GROUP_ASSOCIATION_TABLE)
        is ResourceFlavour.ASSOCIATION_TABLE_BCU2
    )


def segments_have_inline_checksum(mask_version: str) -> bool:
    """Whether a segment allocation of ``mask_version`` gets an extra octet for its
    checksum (``AllocExtraByte``)."""
    resources = bundled_mask_resources(mask_version)
    return bool(
        resources is not None and resources.feature(MaskFeature.ALLOC_EXTRA_BYTE)
    )


def m112_association_table(mask_version: str) -> bool:
    """Whether the association table is the property-mapped M112 list.

    Only this flavour declares the address and association tables at their
    maximum size, so only it is a candidate for packing the association table
    against the used address table (see
    :func:`xknxeditor.download.image.packed_group_tables`).
    ``AssociationTable_Bcu2`` (MV-0020/0021/0025) is also property-mapped but
    is a different table reached through its own pointer; it is not packed.
    """
    resources = bundled_mask_resources(mask_version)
    if resources is None:
        return False
    return (
        resources.flavour(ResourceName.GROUP_ASSOCIATION_TABLE)
        is ResourceFlavour.ASSOCIATION_TABLE_M112
    )


def bundled_mask_resources(mask_version_id: str) -> MaskResources | None:
    """Build a resource map for ``mask_version_id`` from the bundled table."""
    entry = _object_dict(_bundled_table().get(mask_version_id))
    if entry is None:
        return None
    features = _features(entry.get("features"))
    resources = _object_dict(entry.get("resources"))
    if resources is None:
        return None
    by_name: dict[ResourceName, ResourceLocation] = {}
    images: dict[ResourceName, ResourceLocation] = {}
    lengths: dict[ResourceName, int] = {}
    flavours: dict[ResourceName, ResourceFlavour] = {}
    for name, values in resources.items():
        row = _object_list(values)
        if row is None:
            continue
        try:
            resource_name = ResourceName(name)
        except ValueError:
            continue
        address_space = _address_space(_at(row, _ROW_SPACE))
        if address_space is not None:
            by_name[resource_name] = ResourceLocation(
                address_space=address_space,
                interface_object_ref=_as_int(_at(row, _ROW_OBJECT)),
                property_id=_as_int(_at(row, _ROW_PROPERTY)),
                start_address=_as_int(_at(row, _ROW_START)),
                occurrence=_as_int(_at(row, _ROW_OCCURRENCE)) or 0,
            )
        image_space = _address_space(_at(row, _ROW_IMAGE_SPACE))
        if image_space is not None:
            images[resource_name] = ResourceLocation(
                address_space=image_space,
                interface_object_ref=_as_int(_at(row, _ROW_IMAGE_OBJECT)),
                property_id=_as_int(_at(row, _ROW_IMAGE_PROPERTY)),
                start_address=_as_int(_at(row, _ROW_IMAGE_START)),
            )
        flavour = _flavour(_at(row, _ROW_FLAVOUR))
        if flavour is not None:
            flavours[resource_name] = flavour
        length = _at(row, _ROW_LENGTH)
        if isinstance(length, int):
            lengths[resource_name] = length
    if not by_name and not flavours and not features:
        return None
    return MaskResources(
        _by_name=by_name,
        _lengths=lengths,
        _flavours=flavours,
        _features=features,
        _images=images,
        _memory=_memory_rows(entry.get("memory")),
    )


def _memory_rows(value: object) -> tuple[tuple[int, int], ...]:
    """The ``[start, length]`` rows of a bundled-table ``memory`` field."""
    rows = _object_list(value)
    result: list[tuple[int, int]] = []
    for row in rows if rows is not None else ():
        pair = _object_list(row)
        if pair is None or len(pair) != 2:
            continue
        start, length = _as_int(pair[0]), _as_int(pair[1])
        if start is not None and length:
            result.append((start, length))
    return tuple(result)


def _address_space(value: object) -> ResourceAddrSpace | None:
    """The address space a bundled-table field names, else ``None``."""
    if not isinstance(value, str):
        return None
    try:
        return ResourceAddrSpace(value)
    except ValueError:
        return None


def _object_dict(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    return cast(dict[str, object], value)


def _object_list(value: object) -> list[object] | None:
    if not isinstance(value, list):
        return None
    return cast(list[object], value)


def _at(row: list[object], index: int) -> object:
    return row[index] if index < len(row) else None


def _flavour(value: object) -> ResourceFlavour | None:
    if not isinstance(value, str):
        return None
    try:
        return ResourceFlavour(value)
    except ValueError:
        return None


def _features(value: object) -> dict[MaskFeature, int]:
    raw = _object_dict(value)
    if raw is None:
        return {}
    features: dict[MaskFeature, int] = {}
    for name, number in raw.items():
        if not isinstance(number, int):
            continue
        try:
            features[MaskFeature(name)] = number
        except ValueError:
            continue
    return features


def _as_int(value: object) -> int | None:
    """Coerce a bundled-table field to ``int``; ``None`` for anything else."""
    return value if isinstance(value, int) else None
