"""Best-effort recovery of parameter values from a device's memory.

Parameter memory has no self-describing structure, so recovery is driven by the
application: :func:`xknxeditor.prod...decode_memory_parameters` re-reads each
memory-backed parameter's field using the application's layout and decodes the
reliable types (integers and enumerations) directly, reusing the forward encoder
as the oracle for enumerations. Lossy types (text, float, colour, date, IP, raw
data) cannot be reconstructed from bytes and are reported as unknown.

The decoder is keyed by parameter id; a project stores values per parameter
*reference*. Since every reference of a parameter shares the same memory cell, a
recovered value is assigned to each of that parameter's references.

Some settings are not on the device at all: a parameter without memory or property
(e.g. "Channel A: active") only decides which channels, parameters and group objects
the application shows. Their values are inferred from the group objects the device's
tables link (see :func:`_infer_unstored`), and then corrected where the memory the result would
write, or the group objects it shows, still differ from the device (see :func:`_refine`).
"""

from __future__ import annotations

import contextlib
import threading
from collections import Counter, OrderedDict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import lru_cache, partial
from itertools import count
from typing import TYPE_CHECKING, NamedTuple, cast

from xknxeditor.prod.gc_pause import gc_paused
from xknxeditor.prod.parser_v2.allocator import AllocatorOverflow
from xknxeditor.prod.parser_v2.calculation import (
    Unmatched,
    edited_by_user,
    report_unmatched,
)
from xknxeditor.prod.script.errors import ScriptAborted
from xknxeditor.prod.script.sandbox import AbortToken

from .differences import DifferingByte, Place, differing_bytes
from .errors import RecoverError
from .instance_counts import CountingSelectors, counting_selectors
from .object_choices import ShownObjects

if TYPE_CHECKING:
    from xknxeditor.download.factory_image import FactoryImage
    from xknxeditor.download.image import PropertyTarget
    from xknxeditor.prod import Application, MasterData
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer
    from xknxeditor.prod.parser_v2.context import EvalMemo, Gate
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI
    from xknxeditor.prod.parser_v2.encode import PropertyLayout, TypedPropertyKey
    from xknxeditor.prod.parser_v2.ui import UiNode, UiParameter


class RecoveryEffort(Enum):
    """How many values the search for the settings a device keeps no copy of tries (see
    :func:`recover_parameters`): more finds settings deep in channels and module instances of
    large applications, but takes longer. ``UNLIMITED`` goes on until no value fits better (or
    it is cancelled)."""

    FAST = "fast"
    MEDIUM = "medium"
    MAXIMUM = "maximum"
    UNLIMITED = "unlimited"


@dataclass(frozen=True, slots=True)
class RecoveredParameters:
    """Recovered parameter reference values plus the parameters left unknown."""

    # parameter reference id -> recovered value.
    values: dict[str, str]
    # parameter ids whose value could not be reconstructed from bytes.
    unknown: list[str]
    # Bytes that differ (of the memory and of the properties a download writes), and missing
    # linked objects or shown objects with a different size.
    differing_bytes: int = 0
    differing_objects: int = 0
    # The search stopped at the limit of its effort, or was cancelled, with values left to try:
    # more effort may find a result that fits the device.
    limited: bool = False
    # Of ``unknown``, those whose type cannot give back a value from bytes at all (a lossy
    # encoding, such as a date without its year).
    lossy: list[str] = field(default_factory=list[str])
    # The bytes counted in ``differing_bytes``, as far as their places are known (see
    # ``unlocated_bytes``).
    differences: tuple[DifferingByte, ...] = ()

    @property
    def unlocated_bytes(self) -> int:
        """How many of the ``differing_bytes`` have no known place: the layout could not be
        compared, the application has a decoder of its own that only counts them, or an older
        snapshot kept only their number."""
        return max(0, self.differing_bytes - len(self.differences))

    @property
    def complete(self) -> bool:
        """Whether the values match the memory, linked objects and observed object sizes."""
        return not (self.differing_bytes or self.differing_objects)

    @property
    def not_found(self) -> list[str]:
        """Of ``unknown``, those whose bytes are no value of their type while the result still
        differs from the device: read with another configuration, they may be (more effort)."""
        if self.complete:
            return []
        lossy = set(self.lossy)
        return [key for key in self.unknown if key not in lossy]

    @property
    def unrecoverable(self) -> list[str]:
        """Of ``unknown``, those the device does not hold a value of: a lossy type, or bytes
        that are no value of the type although the result fits the device."""
        not_found = set(self.not_found)
        return [key for key in self.unknown if key not in not_found]


# Decoding rounds at most, a safeguard only: each one can change which alternatives own memory
# and show the settings behind what it read (a chain of selectors 16 deep in a Siemens push
# button); the decoding ends when nothing changes, or when it comes back to what it read before.
_DECODE_ROUNDS = 256
# Inference rounds at most: each one can only show settings nested one level deeper (a
# channel first, then the settings inside it), or take one setting from the memory (the
# same setting of several channels at once where each does as well, see _with_alike_values).
_INFER_ROUNDS = 16
# Values tried for the memory per round at most, and values tried together with the
# settings they show.
_MEMORY_TRIES = 24
_LOOK_AHEAD_TRIES = 12
# Combinations of the values of the selectors on the way to a group object looked at at most
# (see _nested_values_to_try).
_NESTED_COMBINATIONS = 64
# Corrections of the result at most, the values tried for one (each with the whole inference
# behind it), and how far up the selectors are followed from a byte or group object that differs.
_REFINE_ROUNDS = 4
_REFINE_TRIES = 12
_REFINE_DEPTH = 3
_PAIR_TRIES = 64
_PAIR_ROUNDS = 2
# Selectors computed from the values read compared with them at most to tell whether the search
# of pairs has one to try (see _pairs_to_try).
_ALIKE_TRIES = 16
# Values tried inside the module instances corrections of the fixed values make, all of them
# together (see _refine_fixed).
_SETTLE_TRIES = 64
# Values that fit worse whose own corrections are searched when no value fits better (each the
# start of a search of its own).
_DEEP_STARTS = 2
# The corrections a deeper search makes from its start at most.
_DEEP_ROUNDS = 1
# The results of a deeper search taken at most (the corrections go on from each, and the
# deeper search after the last is left out).
_DEEP_TAKEN = 2
# A linked group object a result does not show weighs as many differing bytes.
_OBJECT_WEIGHT = 3
# Settings that hold a number of instances found one after the other at most (one inside an
# instance of another, see _find_counts), and the values above the current one looked at for a
# setting whose chooses place the instances.
_COUNT_ROUNDS = 32
_COUNT_VALUES = 64
# How many times the corrections, the values tried for one and the deeper starts each effort
# allows (``None``: no limit).
_EFFORT_SCALE: dict[RecoveryEffort, int | None] = {
    RecoveryEffort.FAST: 1,
    RecoveryEffort.MEDIUM: 4,
    RecoveryEffort.MAXIMUM: 16,
    RecoveryEffort.UNLIMITED: None,
}

_ValueMap = dict[str, str]


class _Cancelled(Exception):
    """The search was cancelled (see ``recover_parameters``): it ends with what it has.
    ``partial`` carries the values decoded so far (the values, those left unknown and the
    inferred settings), when there are any: decoding again after a cancel can take as long as
    the search did."""

    partial: tuple[dict[str, str], list[str], dict[str, str]] | None = None


def _stopped() -> bool:
    """A cancel that has been given already."""
    return True


def _check(cancel: Callable[[], bool] | None) -> None:
    """Raise :class:`_Cancelled` when ``cancel`` says so."""
    if cancel is not None and cancel():
        raise _Cancelled


# A byte of a code segment: (segment id, offset).
_Cell = tuple[str, int]
# How far a result is from the device: first the linked objects it does not show and the objects
# it shows with another size than the device's (the device's tables hold them: no number of
# objects shown without a link outweighs one), then what contradicts the device, the differing
# bytes and those objects (each weighing _OBJECT_WEIGHT bytes: the memory read holds the
# settings, no number of objects shown without a link outweighs a byte either; the bytes of
# stored values no settings give back count as differing, see _implausible_cells), then the
# bytes that differ of properties no download writes (the device keeps its own value there,
# such as its hardware type: no result may match both, but the one that does tells the
# variant), then the objects it shows that are not linked, which only tell apart results that
# contradict the device alike (a device can have channels on whose objects it links to
# nothing).
_Score = tuple[int, int, int, int]
# How far a result is from the device, with the bytes it writes otherwise and the group objects
# it shows otherwise.
_Fit = tuple[_Score, set[_Cell], set[int]]
_Trial = tuple[_ValueMap, _ValueMap, list[str], "DynamicUI", _Fit | None]
# A state of the correction step: how far it is from the device (the score, the differing bytes,
# the group objects shown otherwise), the values, those left unknown, the inferred settings and
# the UI seeded with them.
_State = tuple[
    tuple[_Score, set[_Cell], set[int]],
    dict[str, str],
    list[str],
    "_ValueMap",
    "DynamicUI",
]


class _SearchCache:
    """What a search of one application's settings computes again and again from the same
    values: the UIs seeded with them (only read, never changed) and what the calculations make
    of them. Both depend on the application, the values and the code page alone."""

    # UIs and calculated values kept at most (the last used ones): a search asks for the same
    # values again soon after (a decode for the UI it seeded last), each holds thousands of
    # values (a UI megabytes).
    UIS = 8
    CALCULATED = 128
    # Explore passes kept at most (see _explored): their layouts compare, they do not hash.
    EXPLORED = 4
    # Values tried for the memory kept at most (see memory_trials).
    MEMORY_TRIALS = 96
    # UIs whose group objects are kept at most (see objects_of).
    OBJECTS = 16
    # Readings of written over union members kept at most (see written_over).
    WRITTEN_OVER = 256
    # Results with stored values no settings give back kept at most (see unmatched).
    UNMATCHED = 1024
    # UIs whose values are kept at most (see seeded_with).
    SEEDED_WITH = 2

    def __init__(
        self,
        application: Application,
        master: MasterData | None = None,
        factory_image: FactoryImage | None = None,
        editable_parameter_refs: Collection[str] = (),
        known_values: Mapping[str, str] | None = None,
        property_values: Mapping[TypedPropertyKey, bytes] | None = None,
        object_indices: Mapping[tuple[int, int], int] | None = None,
    ) -> None:
        self.application = application
        self.master = master
        self.factory_image = factory_image
        self.editable_parameter_refs = frozenset(editable_parameter_refs)
        self.known_values: Mapping[str, str] = known_values or {}
        # The properties the device read gave (``None``: no read is known, as for a search of
        # memory alone), also by object index and property id alone (an object addressed by
        # index is one object whatever the occurrence), and the param-refs of the last UIs
        # stored in none of them (see unread_refs).
        self.read_properties: frozenset[TypedPropertyKey] | None = (
            None if property_values is None else frozenset(property_values)
        )
        self.read_by_index = frozenset(
            key[:3] for key in self.read_properties or () if key[0] is not None
        )
        self.unread: OrderedDict[int, tuple[DynamicUI, frozenset[str]]] = OrderedDict()
        # The index of each object the device has of a type and occurrence (as a load
        # control addresses it by type), where the read located it: a property addressed by
        # index is the one a control addresses by type only when the indices match.
        self.object_indices: Mapping[tuple[int, int], int] = object_indices or {}
        # The factory contents of each property asked for (``None``: the image holds none).
        self.factory_properties: dict[TypedPropertyKey, bytes | None] = {}
        self.uis: OrderedDict[tuple[object, ...], DynamicUI | None] = OrderedDict()
        self.calculated: OrderedDict[tuple[object, ...], _ValueMap] = OrderedDict()
        # The explore layouts of UIs explored, with the places found (the last used first).
        self.explored: list[
            tuple[tuple[object, ...], list[tuple[str, tuple[Gate, ...]]]]
        ] = []
        # The properties every download writes (``None``: not resolved yet, empty when the
        # procedure does not resolve), and those the download of each of the last UIs writes.
        self.always_written: frozenset[PropertyTarget] | None = None
        self.resolves = True
        self.written: OrderedDict[int, tuple[DynamicUI, frozenset[PropertyTarget]]] = (
            OrderedDict()
        )
        # The octet a full download fills each relative segment with (``None``: not resolved
        # yet, empty when the procedure does not resolve).
        self.fills: dict[str, int] | None = None
        # The fixed bytes of the absolute segments (``None``: not resolved yet).
        self.fixed: dict[str, dict[int, int]] | None = None
        # The bits the group tables of a download write in the code segments, by the objects
        # a UI shows and the ones it instantiates (see :meth:`table_bits`).
        self.tables: OrderedDict[
            tuple[frozenset[int], frozenset[str]], dict[_Cell, int]
        ] = OrderedDict()
        # The code segments the group communication tables are in (``None``: not resolved
        # yet).
        self.table_segments: frozenset[str] | None = None
        # The selectors that count module instances (``None``: not looked for yet).
        self.counting: CountingSelectors | None = None
        # The absolute code segments outside the user memory (``None``: not resolved yet), and
        # the octets of them the download of each of the last UIs writes (see written_octets).
        self.absolute: frozenset[str] | None = None
        self.octets: OrderedDict[int, tuple[DynamicUI, dict[str, bytes]]] = (
            OrderedDict()
        )
        # The UIs values of module instances' settings were tried in for the memory (see
        # _infer_from_memory), by the values they were tried with (see
        # _InstanceValues.kept_key): an inference after another (a correction tried) tries
        # many of them again (the last used ones).
        self.memory_trials: OrderedDict[tuple[object, ...], _Evaluated] = OrderedDict()
        # The group objects of the last UIs asked for (see objects_of).
        self.objects: OrderedDict[int, tuple[list[UiNode], list[tuple[int, str]]]] = (
            OrderedDict()
        )
        # The values of union members read as written over (see _written_over_values), by
        # how the UI they were read in was seeded and the values and the unknown parameters
        # they were read with: a decode reads them again for the same values (the last ones).
        self.written_over: OrderedDict[tuple[object, ...], _ValueMap] = OrderedDict()
        # The stored values no settings give back that the calculations left in each result
        # (see _calculate), by the result: only those of the result a search returns are told
        # (the last ones; the others are values tried).
        self.unmatched: OrderedDict[
            frozenset[tuple[str, str]], tuple[Unmatched, ...]
        ] = OrderedDict()
        # The values each of the last UIs _seeded handed out was seeded with, by the UI's id
        # (with the UI, which keeps the id its own): a result is measured right after its UI is
        # seeded (see _implausible_cells).
        self.seeded_with: OrderedDict[
            int, tuple[DynamicUI, frozenset[tuple[str, str]]]
        ] = OrderedDict()
        # What the nodes of the UIs the search seeds gave (see EvalMemo): most of a UI is
        # evaluated as in another the search seeded with nearly the same values.
        from xknxeditor.prod.parser_v2.context import EvalMemo

        self.eval_memo = EvalMemo()

    def objects_of(self, nodes: list[UiNode]) -> list[tuple[int, str]]:
        """The number and the size of each group object the evaluated UI ``nodes`` (a UI's
        :meth:`~xknxeditor.prod.parser_v2.dynamic.DynamicUI.ui`) show: a search asks for those
        of the same UI again and again. Kept with the nodes, so no other list has their id
        meanwhile (the last ones asked for)."""
        entry = self.objects.get(id(nodes))
        if entry is None or entry[0] is not nodes:
            entry = (nodes, _objects_of(nodes))
            self.objects[id(nodes)] = entry
            if len(self.objects) > self.OBJECTS:
                self.objects.popitem(last=False)
        self.objects.move_to_end(id(nodes))
        return entry[1]

    def unread_refs(self, ui: DynamicUI) -> frozenset[str]:
        """The param-refs of ``ui`` stored in properties only, none of which the device read
        gave (it has no such object or property): the device holds no copy the read could
        decode, so only what they show (the group objects linked) tells their values. Empty
        when no read is known. By the UI itself (kept with its entry, so no other object has
        its id meanwhile)."""
        if self.read_properties is None:
            return frozenset()
        entry = self.unread.get(id(ui))
        if entry is None or entry[0] is not ui:
            layout, _offsets, _owners = _property_layout(ui)
            stored: set[str] = set()
            read: set[str] = set()
            for (key, _offset), refs in layout.cells.items():
                stored |= refs
                if self.was_read(key):
                    read |= refs
            entry = (ui, frozenset(stored - read))
            self.unread[id(ui)] = entry
            if len(self.unread) > self.UIS:
                self.unread.popitem(last=False)
        self.unread.move_to_end(id(ui))
        return entry[1]

    def was_read(self, key: TypedPropertyKey) -> bool:
        """Whether the device read gave the property ``key`` (one of an object addressed by
        index whatever the occurrence)."""
        if self.read_properties is None:
            return False
        return key in self.read_properties or (
            key[0] is not None and key[:3] in self.read_by_index
        )

    def memory_trial(self, key: tuple[object, ...]) -> _Evaluated | None:
        """The UI a value was tried in for the memory before, by ``key`` (see
        :attr:`memory_trials`)."""
        entry = self.memory_trials.get(key)
        if entry is not None:
            self.memory_trials.move_to_end(key)
        return entry

    def keep_memory_trial(self, key: tuple[object, ...], entry: _Evaluated) -> None:
        """Keep the UI ``entry`` a value was tried in for the memory (see
        :attr:`memory_trials`)."""
        self.memory_trials[key] = entry
        if len(self.memory_trials) > self.MEMORY_TRIALS:
            self.memory_trials.popitem(last=False)

    def in_tables(self, segment_id: str) -> bool:
        """Whether a group communication table of the application is in the code segment
        ``segment_id``."""
        if self.table_segments is None:
            static = self.application.program.static
            self.table_segments = frozenset(
                table.code_segment
                for table in (
                    static.address_table,
                    static.association_table,
                    static.com_object_table,
                )
                if table is not None and table.code_segment is not None
            )
        return segment_id in self.table_segments

    def absolute_segments(self) -> frozenset[str]:
        """The absolute code segments of the application outside the user memory."""
        if self.absolute is None:
            code = self.application.program.static.code
            self.absolute = frozenset(
                segment.id
                for segment in (code.absolute_segment if code is not None else ())
                if not segment.user_memory
            )
        return self.absolute

    def written_octets(self, ui: DynamicUI) -> dict[str, bytes]:
        """The octets of each absolute code segment a full download of ``ui`` writes (see
        :func:`~xknxeditor.download.image.written_octets`), by the UI itself (kept with its
        entry, so no other object has its id meanwhile)."""
        entry = self.octets.get(id(ui))
        if entry is None or entry[0] is not ui:
            from xknxeditor.download.image import written_octets

            entry = (ui, written_octets(self.application, ui))
            self.octets[id(ui)] = entry
            if len(self.octets) > self.UIS:
                self.octets.popitem(last=False)
        self.octets.move_to_end(id(ui))
        return entry[1]

    def table_bits(self, ui: DynamicUI) -> dict[_Cell, int]:
        """The bits of the bytes of the code segments that the group communication tables
        of a full download of ``ui`` write from the objects and the links (see
        :func:`~xknxeditor.download.group_table_bits`), by cell: what a setting stored
        there encodes never reaches the device. They depend on the UI only by the objects
        it shows and instantiates (which records get their object's size)."""
        from xknxeditor.download import group_table_bits

        key = (
            frozenset(_shown_objects(ui)),
            frozenset(ui.instantiated_com_object_ref_ids()),
        )
        cells = self.tables.get(key)
        if cells is None:
            bits = group_table_bits(self.application, ui)
            cells = {}
            if bits:
                code = self.application.program.static.code
                bases, sizes = ui.segment_base_addrs(), ui.segment_sizes()
                for segment in code.absolute_segment if code is not None else ():
                    base = bases.get(segment.id)
                    # The user memory is an address space of its own.
                    if segment.user_memory or base is None:
                        continue
                    for offset in range(sizes.get(segment.id, 0)):
                        own = bits.get(base + offset)
                        if own:
                            cells[(segment.id, offset)] = own
            self.tables[key] = cells
            if len(self.tables) > self.CALCULATED:
                self.tables.popitem(last=False)
        self.tables.move_to_end(key)
        return cells

    def segment_fills(self) -> dict[str, int]:
        """The octet a full download fills each relative segment of the application with, by
        segment id (see :func:`~xknxeditor.download.relative_segment_fills`); empty when the
        procedure does not resolve."""
        from xknxeditor.download import relative_segment_fills
        from xknxeditor.download.errors import DownloadError

        if self.fills is None:
            try:
                self.fills = relative_segment_fills(self.application, self.master)
            except (DownloadError, ValueError):
                self.fills = {}
        return self.fills

    def fixed_bytes(self) -> dict[str, dict[int, int]]:
        """The bytes a full download writes with a fixed value into the absolute segments of
        the application where no setting writes them (a line coupler's, see
        :func:`~xknxeditor.download.image.coupler_bytes`), by segment id and offset."""
        if self.fixed is None:
            from xknxeditor.download.image import coupler_bytes
            from xknxeditor.download.merge import device_mask_version

            code = self.application.program.static.code
            segments = code.absolute_segment if code is not None else []
            mask_version = device_mask_version(self.application) if segments else ""
            self.fixed = {}
            for segment in segments:
                if segment.user_memory or self.in_tables(segment.id):
                    continue
                fixed = coupler_bytes(mask_version, segment.address, segment.size or 0)
                if fixed:
                    self.fixed[segment.id] = fixed
        return self.fixed

    def factory_property(self, key: TypedPropertyKey) -> bytes | None:
        """The contents the device leaves the factory with of the property ``key`` (from
        element 1 on), or ``None`` when the factory image holds none of it (or there is
        none)."""
        if self.factory_image is None:
            return None
        if key not in self.factory_properties:
            from xknxeditor.download.merge import device_mask_version
            from xknxeditor.download.resources import bundled_mask_resources
            from xknxeditor.namespaces.intermediate.hawk_configuration_data_t_features_feature_name import (
                HawkConfigurationDataFeaturesFeatureName as MaskFeature,
            )

            resources = bundled_mask_resources(device_mask_version(self.application))
            first_app_object = (
                resources.feature(MaskFeature.FIRST_APP_OBJECT_IDX)
                if resources is not None
                else None
            )
            index, object_type, pid, occurrence = key
            self.factory_properties[key] = self.factory_image.property_data(
                index, object_type, occurrence, pid, first_app_object
            )
        return self.factory_properties[key]

    def unwritten(self, ui: DynamicUI, key: TypedPropertyKey) -> bool:
        """Whether no control of the load procedure a download of ``ui`` runs writes the
        property ``key`` (see :func:`~xknxeditor.download.written_properties`); false for
        every property when the procedure does not resolve."""
        from xknxeditor.download import written_properties
        from xknxeditor.download.errors import DownloadError

        if self.always_written is None:
            try:
                self.always_written = written_properties(self.application, self.master)
            except (DownloadError, ValueError):
                self.always_written, self.resolves = frozenset(), False
        if not self.resolves or _addresses(
            self.always_written, key, self.object_indices
        ):
            return False
        # By the UI itself (kept with its entry, so no other object has its id meanwhile).
        entry = self.written.get(id(ui))
        if entry is None or entry[0] is not ui:
            try:
                entry = (ui, written_properties(self.application, self.master, ui))
            except (DownloadError, ValueError):
                return False
            self.written[id(ui)] = entry
            if len(self.written) > self.UIS:
                self.written.popitem(last=False)
        self.written.move_to_end(id(ui))
        return not _addresses(entry[1], key, self.object_indices)

    @staticmethod
    def get[V](store: OrderedDict[tuple[object, ...], V], key: tuple[object, ...]) -> V:
        value = store[key]
        store.move_to_end(key)
        return value

    @staticmethod
    def put[V](
        store: OrderedDict[tuple[object, ...], V],
        key: tuple[object, ...],
        value: V,
        limit: int,
    ) -> None:
        store[key] = value
        if len(store) > limit:
            store.popitem(last=False)

    def keep_unmatched(
        self, result: Mapping[str, str], found: Sequence[Unmatched]
    ) -> None:
        """Keep the stored values no settings give back of ``result`` (see :attr:`unmatched`)."""
        key = frozenset(result.items())
        self.unmatched[key] = (*self.unmatched.get(key, ()), *found)
        self.unmatched.move_to_end(key)
        if len(self.unmatched) > self.UNMATCHED:
            self.unmatched.popitem(last=False)

    def report_unmatched(self, result: Mapping[str, str]) -> None:
        """Log the stored values no settings give back that the calculations left in
        ``result``, the values a search returns."""
        found = self.unmatched.get(frozenset(result.items()))
        if found:
            report_unmatched(found)

    def keep_seeded(self, ui: DynamicUI, values: frozenset[tuple[str, str]]) -> None:
        """Keep what ``ui`` was seeded with (see :meth:`unmatched_in`)."""
        self.seeded_with[id(ui)] = (ui, values)
        self.seeded_with.move_to_end(id(ui))
        if len(self.seeded_with) > self.SEEDED_WITH:
            self.seeded_with.popitem(last=False)

    def unmatched_in(self, ui: DynamicUI) -> frozenset[str]:
        """The param-refs of the stored values no settings give back in the values one of the
        last UIs :func:`_seeded` handed out was seeded with."""
        entry = self.seeded_with.get(id(ui))
        if entry is None or entry[0] is not ui:
            return frozenset()
        found = self.unmatched.get(entry[1], ())
        return frozenset(ref for item in found for ref in item.refs)


# The cache of the search running in this thread (see recover_parameters).
_SEARCH = threading.local()


def _search_cache(application: Application) -> _SearchCache | None:
    """The cache of the search of ``application`` running in this thread, if any."""
    cache: _SearchCache | None = getattr(_SEARCH, "cache", None)
    return cache if cache is not None and cache.application is application else None


def _seeded(
    application: Application,
    values: Mapping[str, str],
    project_code_page: str | None,
    *,
    module_instances: Sequence[tuple[str, str]] | None = None,
) -> DynamicUI | None:
    """:func:`~xknxeditor.recover.recover.seed_dynamic_ui`, the same UI again for the same
    values within a search: it is only read, never changed. Every reader evaluates it first,
    so it may come evaluated already."""
    from .recover import seed_dynamic_ui

    cache = _search_cache(application)
    if cache is None:
        return seed_dynamic_ui(
            application,
            values,
            project_code_page,
            module_instances=module_instances,
            evaluated=True,
        )
    key = (
        frozenset(values.items()),
        project_code_page,
        None if module_instances is None else tuple(module_instances),
    )
    if key in cache.uis:
        ui = cache.get(cache.uis, key)
    else:
        ui = seed_dynamic_ui(
            application,
            values,
            project_code_page,
            module_instances=module_instances,
            evaluated=True,
            eval_memo=cache.eval_memo,
        )
        cache.put(cache.uis, key, ui, cache.UIS)
    if ui is not None:
        cache.keep_seeded(ui, key[0])
    return ui


def _eval_memo(application: Application) -> EvalMemo | None:
    """What the nodes gave in the evaluations of the search of ``application`` running in
    this thread (see :class:`~xknxeditor.prod.parser_v2.context.EvalMemo`), if any."""
    cache = _search_cache(application)
    return cache.eval_memo if cache is not None else None


def _seeded_for_lookups(
    application: Application, values: Mapping[str, str], project_code_page: str | None
) -> tuple[DynamicUI | None, DynamicUI | None]:
    """:func:`~xknxeditor.recover.recover.seed_dynamic_ui` of ``values`` as it comes back
    without ``evaluated`` (to look settings up in before it is evaluated), and a UI evaluated
    alike when the seeding comes back evaluated with it (see :func:`_seeded`, which hands it
    out within a search)."""
    from .recover import seed_dynamic_ui

    cache = _search_cache(application)
    memo = cache.eval_memo if cache is not None else None
    first = seed_dynamic_ui(
        application, values, project_code_page, evaluated=True, eval_memo=memo
    )
    if first is None or not first.evaluated:
        return first, None
    instances = first.get_module_instances()
    if cache is not None:
        cache.put(
            cache.uis,
            (frozenset(values.items()), project_code_page, None),
            first,
            cache.UIS,
        )
    if not instances:
        # Without module instances the seeding is the first build itself.
        return first, first
    plain = seed_dynamic_ui(
        application,
        values,
        project_code_page,
        module_instances=instances,
        eval_memo=memo,
    )
    return plain, first


def _parameter_to_refs(application: Application) -> Mapping[str, list[str]]:
    """Map each parameter id to the reference ids that point at it (of the last few programs:
    every decode asks for it)."""
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

    program = application.program
    for n, (seen, refs) in enumerate(_PARAMETER_TO_REFS):
        if seen is program:
            _PARAMETER_TO_REFS.insert(0, _PARAMETER_TO_REFS.pop(n))
            return refs
    refs = _refs_by_parameter(ApplicationIndexer(program))
    _PARAMETER_TO_REFS.insert(0, (program, refs))
    del _PARAMETER_TO_REFS[4:]
    return refs


def _refs_by_parameter(indexer: ApplicationIndexer) -> dict[str, list[str]]:
    """The reference ids of each parameter id, in the order of the indexer's references."""
    refs: dict[str, list[str]] = {}
    for ref_id, ref in indexer.parameter_refs.items():
        refs.setdefault(ref.ref_id, []).append(ref_id)
    return refs


def _refs_of_parameters(indexer: ApplicationIndexer) -> Mapping[str, list[str]]:
    """:func:`_refs_by_parameter` of the indexer of a UI (an application's, shared by its UIs),
    of the last few."""
    for n, (seen, refs) in enumerate(_INDEXER_REFS):
        if seen is indexer:
            _INDEXER_REFS.insert(0, _INDEXER_REFS.pop(n))
            return refs
    refs = _refs_by_parameter(indexer)
    _INDEXER_REFS.insert(0, (indexer, refs))
    del _INDEXER_REFS[4:]
    return refs


# The references of each parameter, of the last programs decoded and of the last indexers.
_PARAMETER_TO_REFS: list[tuple[object, Mapping[str, list[str]]]] = []
_INDEXER_REFS: list[tuple[object, Mapping[str, list[str]]]] = []


type ParameterDecoder = Callable[
    [
        Application,
        Mapping[str, bytes],
        Mapping[TypedPropertyKey, bytes],
        str | None,
        Callable[[], bool] | None,
    ],
    RecoveredParameters,
]


def recover_parameters(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None = None,
    project_code_page: str | None = None,
    linked_objects: Collection[int] = (),
    object_sizes: Mapping[int, str] | None = None,
    effort: RecoveryEffort = RecoveryEffort.MEDIUM,
    cancel: Callable[[], bool] | None = None,
    *,
    master: MasterData | None = None,
    factory_image: FactoryImage | None = None,
    editable_parameter_refs: Collection[str] = (),
    parameter_candidates: Sequence[Mapping[str, str]] = (),
    known_values: Mapping[str, str] | None = None,
    object_indices: Mapping[tuple[int, int], int] | None = None,
    parameter_decoder: ParameterDecoder | None = None,
) -> RecoveredParameters:
    """Recover parameter reference values from a device's memory and properties.

    ``parameter_segments`` is ``{segment_id: bytes}`` and ``property_values`` is
    ``{(object_index, object_type, property_id, occurrence): bytes}``, both as read off the
    device (see :mod:`xknxeditor.recover.read_config`). ``project_code_page`` is the
    ``CodePage`` of the project the device goes into (``None``: the system language),
    which some applications encode their text parameters with. ``linked_objects`` are
    the numbers of the group objects the device's tables link. ``object_sizes`` holds sizes
    read from the table, including unlinked objects. A shown object of another size
    contradicts the device; an unlinked table entry alone does not require it to be shown.
    Settings the device keeps no copy of
    take the values that show these objects, or that make the memory fit the union
    members they choose (see :func:`_infer_from_memory`), corrected with as many values as
    ``effort`` allows (see :func:`_refine`), until ``cancel`` returns true. Returns the recovered value for every
    parameter reference whose type is reconstructable, the parameter ids whose
    value is unknown (lossy types / absent data), and how far the result still differs from
    the device. ``master`` is the master data a download resolves the device's load procedure
    with: a property no control of it writes keeps the device's own value whatever the
    configuration, so its bytes only tell apart results alike otherwise, and do not count
    as differing. Without it, a merged procedure does not resolve, and every property counts.
    ``factory_image`` is the image the product's devices leave the factory with: a property
    holds its contents where no active parameter writes it (see
    :func:`_planned_properties`).
    ``editable_parameter_refs`` identifies hidden references edited by a configuration
    app. ``parameter_candidates`` supplies possible values of unstored selectors;
    each is decoded and compared with the captured bytes before one is selected.
    ``known_values`` are values the memory tells beyond the field of each setting (a table in
    it of what is switched on, for settings the device keeps no copy of or whose bytes several
    values share): the search starts from them, with each candidate, and keeps them.
    A setting stored in properties none of which ``property_values`` holds has no copy on
    the device: like one the device keeps no copy of, it takes the values that show the
    linked objects (with ``None`` no property was read, and none counts as missing). ``object_indices`` is the index of
    each object type and occurrence the device has (see
    :func:`~xknxeditor.recover.read_config.read_object_indices`): a property addressed by
    index is one a load control addresses by type only when the indices match.
    ``parameter_decoder`` optionally reconstructs application-specific layouts from the
    same captured data. Unknown values and object contradictions are still classified here.

    Trials that exceed an allocator are skipped. Raises :class:`RecoverError` if the
    stored or known values leave no layout that can be evaluated. Without the layout,
    the bytes cannot safely be attributed to module instances.
    """
    if parameter_decoder is not None:
        try:
            result = parameter_decoder(
                application,
                parameter_segments,
                property_values or {},
                project_code_page,
                cancel,
            )
            seeded = _seeded(application, result.values, project_code_page)
        except AllocatorOverflow as exc:
            raise RecoverError(f"Cannot determine the device layout: {exc}") from exc
        if seeded is None:
            return replace(result, differing_bytes=max(1, result.differing_bytes))
        linked, sizes = set(linked_objects), object_sizes or {}
        if result.unknown and _contradicting_objects(seeded, linked, sizes):
            # The decoder only tells what is stored: a switch without a copy on the device
            # is the one that shows the linked objects.
            searched = recover_parameters(
                application,
                parameter_segments,
                property_values,
                project_code_page,
                linked_objects=linked,
                object_sizes=sizes,
                effort=RecoveryEffort.FAST,
                cancel=cancel,
                master=master,
                factory_image=factory_image,
                editable_parameter_refs=editable_parameter_refs,
                known_values=result.values,
                object_indices=object_indices,
            )
            result, seeded = _completed(
                application, result, seeded, searched, linked, sizes, project_code_page
            )
        lossy = set(_lossy(seeded, result.unknown))
        lossy.update(
            p for p in result.unknown if _keeps_no_copy(seeded.indexer.parameters[p])
        )
        return replace(
            result,
            differing_objects=len(_contradicting_objects(seeded, linked, sizes)),
            lossy=[p for p in result.unknown if p in lossy],
        )
    if cancel is not None:
        requested = cancel
        stopped = False

        def latched_cancel() -> bool:
            nonlocal stopped
            stopped = stopped or requested()
            return stopped

        cancel = latched_cancel

    previous = getattr(_SEARCH, "cache", None)
    _SEARCH.cache = _SearchCache(
        application,
        master,
        factory_image,
        editable_parameter_refs,
        known_values,
        property_values,
        object_indices,
    )
    # The search makes millions of objects that live a short while and next to no reference
    # cycles: a collection while it runs looks at the objects of the application and of the
    # search's caches again and again for next to nothing.
    with gc_paused():
        try:
            known: Mapping[str, str] = known_values or {}
            start: Mapping[str, str] = known
            if parameter_candidates:
                trials: list[tuple[RecoveredParameters, Mapping[str, str]]] = []
                for option in (dict[str, str](), *parameter_candidates):
                    candidate = {**known, **option}
                    try:
                        trial = _search(
                            application,
                            parameter_segments,
                            property_values,
                            project_code_page,
                            linked_objects,
                            object_sizes,
                            RecoveryEffort.FAST,
                            cancel,
                            candidate,
                        )
                    except AllocatorOverflow:
                        continue
                    trials.append((trial, candidate))
                    if trial.complete or (cancel is not None and cancel()):
                        return trial
                if not trials:
                    raise RecoverError("No candidate fits the application's allocators")
                best, start = min(
                    trials,
                    key=lambda item: (
                        item[0].differing_objects * _OBJECT_WEIGHT
                        + item[0].differing_bytes,
                        len(item[0].unknown),
                    ),
                )
                if effort is RecoveryEffort.FAST:
                    return best
            return _search(
                application,
                parameter_segments,
                property_values,
                project_code_page,
                linked_objects,
                object_sizes,
                effort,
                cancel,
                start,
            )
        except AllocatorOverflow as exc:
            raise RecoverError(f"Cannot determine the device layout: {exc}") from exc
        finally:
            _SEARCH.cache = previous


def _completed(
    application: Application,
    decoded: RecoveredParameters,
    seeded: DynamicUI,
    searched: RecoveredParameters,
    linked: set[int],
    sizes: Mapping[int, str],
    project_code_page: str | None,
) -> tuple[RecoveredParameters, DynamicUI]:
    """``decoded`` (and its UI ``seeded``) with the settings it leaves unknown as ``searched``
    has them, where that shows more of the linked objects and writes the same memory; else as
    they are."""
    refs, unknown = seeded.indexer.parameter_refs, set(decoded.unknown)
    found = {
        ref_id: value
        for ref_id, value in searched.values.items()
        if ref_id in refs
        and refs[ref_id].ref_id in unknown
        and seeded.get_value(ref_id) != value
    }
    if not found:
        return decoded, seeded
    values = {**decoded.values, **found}
    try:
        completed = _seeded(application, values, project_code_page)
    except AllocatorOverflow:
        return decoded, seeded
    if (
        completed is None
        or len(_contradicting_objects(completed, linked, sizes))
        >= len(_contradicting_objects(seeded, linked, sizes))
        or completed.encode_to_memory() != seeded.encode_to_memory()
    ):
        return decoded, seeded
    known = {refs[ref_id].ref_id for ref_id in found}
    left = [p for p in decoded.unknown if p not in known]
    return replace(decoded, values=values, unknown=left), completed


def _search(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    linked_objects: Collection[int],
    object_sizes: Mapping[int, str] | None,
    effort: RecoveryEffort,
    cancel: Callable[[], bool] | None,
    start: Mapping[str, str] | None = None,
) -> RecoveredParameters:
    """The search of :func:`recover_parameters`.

    The selectors further out that hidden settings with a fixed value name behind selectors of
    their own (see :func:`_nested_from_fixed`) are read in the inference the search starts
    from, once: what the memory names is read before anything is tried, and kept where the
    device fits it no worse (see :func:`_infer_rounds`). The corrections after
    it, each followed by an inference of its own, name only the selectors whose own branches
    hold such settings: looking further out there would explore the layout of every value
    tried again. A setting that reading took and that the result hides again keeps the value it
    had before (see :func:`_unread_hidden`)."""
    previous = (
        getattr(_SEARCH, "nested", None),
        getattr(_SEARCH, "read_further", None),
    )
    _SEARCH.nested, _SEARCH.read_further = False, {}
    try:
        return _search_once(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            linked_objects,
            object_sizes,
            effort,
            cancel,
            start,
        )
    finally:
        _SEARCH.nested, _SEARCH.read_further = previous


def _search_once(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    linked_objects: Collection[int],
    object_sizes: Mapping[int, str] | None,
    effort: RecoveryEffort,
    cancel: Callable[[], bool] | None,
    start: Mapping[str, str] | None = None,
) -> RecoveredParameters:
    """One search of :func:`_search`."""
    ui = application.dynamic_ui()
    if ui is None:
        return RecoveredParameters(values={}, unknown=[])
    linked = set(linked_objects)
    sizes = dict(object_sizes or {})
    fixed = _fixed_values(application, ui)
    dead: set[tuple[str, str]] = set()
    # The inference the search starts from looks further out (see _search).
    looking = getattr(_SEARCH, "nested", None)
    _SEARCH.nested = True
    try:
        values, unknown, inferred = _infer_all(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            linked,
            sizes,
            fixed,
            start or {},
            dead,
            cancel,
        )
    except _Cancelled as cancelled:
        # Cancelled while inferring: the values so far (else, cancelled at once, the values
        # as read with those of ``start``), measured against the device by a correction step
        # that stops at once.
        if cancelled.partial is not None:
            values, unknown, inferred = cancelled.partial
        else:
            inferred = dict(start or {})
            values, unknown = _decode(
                application,
                parameter_segments,
                property_values,
                project_code_page,
                inferred,
                fixed=fixed,
            )
        # With what the calculations compute from them (the search cancelled before they
        # ran): the measure below, the group objects shown and the values returned agree.
        values = _with_calculated(application, values, project_code_page)
        cancel = _stopped
    finally:
        _SEARCH.nested = looking

    result = _refine(
        application,
        parameter_segments,
        property_values,
        project_code_page,
        linked,
        sizes,
        fixed,
        values,
        unknown,
        inferred,
        dead,
        _EFFORT_SCALE[effort],
        cancel,
    )
    if effort is not RecoveryEffort.FAST and not result.complete:
        result = _refine_pairs(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            linked,
            sizes,
            result,
            _EFFORT_SCALE[effort],
            cancel,
            fixed={},
        )
    try:
        result = _refine_fixed(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            linked,
            sizes,
            result,
            fixed,
            _EFFORT_SCALE[effort],
            cancel,
        )
    except AllocatorOverflow:
        # The layout read from the device fits, but restoring the product's fixed
        # references can require more instances. Its bytes remain unverified.
        return replace(result, differing_bytes=max(1, result.differing_bytes))
    if fixed and effort is not RecoveryEffort.FAST and not result.complete:
        # The searches before decode the memory into hidden settings the product fixes, so a
        # result can fit only that way; with their fixed values kept, the selector that picks
        # another branch can need a setting it shows changed too.
        result = _refine_pairs(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            linked,
            sizes,
            result,
            _EFFORT_SCALE[effort],
            cancel,
            fixed=fixed,
        )
    if (
        effort is RecoveryEffort.FAST
        and not result.complete
        and not result.limited
        and _pairs_to_try(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            linked,
            sizes,
            result,
        )
    ):
        # The fast search leaves out the search of pairs the other efforts make: with
        # selectors left to try, more effort may find a result that fits.
        result = replace(result, limited=True)
    result = _find_counts(
        application,
        parameter_segments,
        property_values,
        project_code_page,
        linked,
        sizes,
        result,
        fixed,
        _EFFORT_SCALE[effort],
        cancel,
    )
    # Told for a result more effort cannot change only (a limited one is searched further).
    cache = _search_cache(application)
    if cache is not None and not result.limited:
        cache.report_unmatched(result.values)
    return _unread_hidden(
        application,
        parameter_segments,
        property_values,
        project_code_page,
        linked,
        sizes,
        result,
        cancel,
    )


class _Count(NamedTuple):
    """A setting holding a number of module instances, where the device holds something in the
    bytes of further ones (see :func:`_further_instances`)."""

    ref_id: str
    label: str
    # The numbers above the current one the product has room for, and the UI with the last.
    numbers: Sequence[int]
    most: DynamicUI
    # The bytes only instances above the current number store settings at, and those of them
    # the device holds something in.
    further: frozenset[_Cell]
    left: frozenset[_Cell]
    # Whether a higher number leaves the settings there are now at their bytes.
    steady: bool


def _find_counts(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    linked: set[int],
    sizes: Mapping[int, str],
    recovered: RecoveredParameters,
    fixed: _ValueMap,
    scale: int | None,
    cancel: Callable[[], bool] | None,
) -> RecoveredParameters:
    """``recovered`` with the numbers of module instances (tiles, messages) the device keeps no
    copy of raised where the bytes of further instances hold something.

    Those bytes belong to no setting of the result, so the search before does not compare
    them. A higher number is taken only when all of them are explained: the instances it makes
    write every byte as the device holds it, those of the instances above hold what a download
    leaves there, and nothing else fits worse (see :func:`_with_count`). Otherwise (bytes of
    another origin, remains of an earlier configuration) the number stays, and the bytes count
    as differing (see :attr:`~.differences.DifferingByte.beyond`). After ``cancel`` no number
    is tried, the bytes are still told."""
    ui = _seeded(application, recovered.values, project_code_page)
    if ui is None:
        return recovered
    result = recovered
    refused: set[tuple[str, frozenset[_Cell]]] = set()
    limited = False
    counts: list[_Count] = []
    for _ in range(_COUNT_ROUNDS):
        counts = _further_instances(
            application, result.values, project_code_page, ui, parameter_segments
        )
        raised = None
        for found in counts:
            others = {
                cell for other in counts if other is not found for cell in other.left
            }
            if (
                not found.steady
                # The bytes are in the instances of two numbers: either can explain them.
                or not found.left.isdisjoint(others)
                or (found.ref_id, found.left) in refused
            ):
                continue
            try:
                _check(cancel)
                raised, stopped = _with_count(
                    application,
                    parameter_segments,
                    property_values,
                    project_code_page,
                    linked,
                    sizes,
                    result,
                    ui,
                    found,
                    fixed,
                    scale,
                    cancel,
                )
            except _Cancelled:
                limited = True
                break
            if raised is not None:
                break
            limited = limited or stopped
            refused.add((found.ref_id, found.left))
        if raised is None:
            break
        result, ui = raised
    else:
        counts = _further_instances(
            application, result.values, project_code_page, ui, parameter_segments
        )
        limited = limited or bool(counts)
    return _with_surplus(result, ui, counts, parameter_segments, limited=limited)


def _further_instances(
    application: Application,
    values: Mapping[str, str],
    project_code_page: str | None,
    ui: DynamicUI,
    parameter_segments: Mapping[str, bytes],
) -> list[_Count]:
    """The settings holding a number of module instances (see :func:`_count_settings`) where
    the device holds something in the bytes only further instances store settings at. ``ui`` is
    seeded with ``values``."""
    planned = _planned_memory(ui, parameter_segments)
    if not planned:
        return []
    stored = ui.stored_parameter_cells()
    free = {cell for cell in planned if cell not in stored}
    if not free:
        # The usual case, told without evaluating anything.
        return []
    # Where a download writes nothing the device keeps what was there: not even an erased byte
    # tells anything.
    free -= {
        cell
        for cell in _unwritten_memory_cells(ui, free)
        if planned[cell][1] in (0x00, 0xFF)
    }
    if not free:
        return []
    made = frozenset(ui.get_module_instances())
    found: list[_Count] = []
    for ref_id, (parameter, repeats) in _count_settings(ui).items():
        numbers = _numbers_above(
            parameter, ui.get_value(ref_id) or parameter.default_value
        )
        if not repeats:
            numbers = numbers[:_COUNT_VALUES]

        def with_number(number: int, ref_id: str = ref_id) -> DynamicUI | None:
            return _with_number(application, values, project_code_page, ref_id, number)

        room = _first(
            len(numbers),
            lambda at, numbers=numbers, seed=with_number: seed(numbers[at]) is None,
        )
        numbers = numbers[:room]
        most = with_number(numbers[-1]) if numbers else None
        if most is None:
            continue
        cells = most.stored_parameter_cells()
        further = frozenset(cells.keys() - stored.keys())
        left = frozenset(free & further)
        if not left:
            continue
        # A number only ever adds instances; what a calculation makes of a setting need not.
        before, adds = made, True
        for number in numbers if not repeats else (numbers[-1],):
            step = with_number(number)
            instances = (
                frozenset(step.get_module_instances())
                if step
                else frozenset[tuple[str, str]]()
            )
            adds = adds and before <= instances
            before = instances
        if not adds or before == made:
            continue
        found.append(
            _Count(
                ref_id,
                parameter.label,
                numbers,
                most,
                further,
                left,
                all(owners <= cells[cell] for cell, owners in stored.items()),
            )
        )
    return found


def _count_settings(ui: DynamicUI) -> dict[str, tuple[UiParameter, bool]]:
    """The shown settings the device keeps no copy of that can hold a number of module
    instances, each with whether a Repeat counts to it: the selectors that count them (see
    :func:`~.instance_counts.counting_selectors`), or what a calculation or an Assign makes
    those from."""
    from xknxeditor.prod.parser_v2.activation import shown_parameters

    cache: _SearchCache | None = getattr(_SEARCH, "cache", None)
    counting = cache.counting if cache is not None else None
    if counting is None:
        counting = counting_selectors(ui)
        if cache is not None:
            cache.counting = counting
    shown = shown_parameters(ui.ui())
    known = _known_values()

    def in_instances(selectors: Collection[str]) -> set[str]:
        """The ``selectors``, those of a module definition in each of its instances."""
        found = {ref_id for ref_id in selectors if "_MD-" not in ref_id}
        for instance in ui.get_module_instances():
            found |= _qualified(
                [
                    ref_id
                    for ref_id in selectors
                    if "_MD-" in ref_id and _definition_of(ref_id) == instance[1]
                ],
                instance,
            )
        return found

    found: dict[str, tuple[UiParameter, bool]] = {}
    for start, repeats in (
        (in_instances(counting.repeated), True),
        (in_instances(counting.chosen), False),
    ):
        frontier = set(start)
        for depth in range(_REFINE_DEPTH):
            sources: set[str] = set()
            for ref_id in sorted(frontier):
                parameter = shown.get(ref_id)
                if parameter is not None and _inferable(ui, ref_id, parameter):
                    if ref_id not in known and not _calculated_from_reads(ui, ref_id):
                        found.setdefault(ref_id, (parameter, repeats and not depth))
                    continue
                if not _is_unstored(ui, ref_id):
                    # Read from the device: what it holds above that number is no instance's.
                    continue
                sources |= _calculation_inputs(ui, ref_id)
                source = ui.assigned_source(ref_id)
                if source is not None:
                    sources.add(source)
            frontier = sources
    return found


def _numbers_above(parameter: UiParameter, current: str) -> Sequence[int]:
    """The numbers above ``current`` a setting can hold, in order; none when it holds others."""
    from xknxeditor.prod.parser_v2.ui import (
        EnumWidget,
        NumberSliderWidget,
        NumberWidget,
    )

    if not current.isdecimal():
        return ()
    now, widget = int(current), parameter.widget
    if isinstance(widget, EnumWidget):
        choices = [str(choice.value) for choice in widget.choices]
        if not all(choice.isdecimal() for choice in choices):
            return ()
        return sorted({int(choice) for choice in choices if int(choice) > now})
    if isinstance(widget, (NumberWidget, NumberSliderWidget)):
        return range(max(now + 1, widget.min), widget.max + 1)
    return ()


def _first(size: int, holds: Callable[[int], bool]) -> int:
    """The first of ``size`` positions ``holds`` is true at (``size``: none), where it is at
    every one after it too. The last is asked first."""
    if not size or not holds(size - 1):
        return size
    low, high = 0, size - 1
    while low < high:
        middle = (low + high) // 2
        if holds(middle):
            high = middle
        else:
            low = middle + 1
    return low


def _with_number(
    application: Application,
    values: Mapping[str, str],
    project_code_page: str | None,
    ref_id: str,
    number: int,
) -> DynamicUI | None:
    """The UI of ``values`` with the setting ``ref_id`` at ``number``, the further instances at
    their defaults; ``None`` when the product has no room for them."""
    try:
        seeded = _seeded(
            application,
            _with_calculated(
                application, {**values, ref_id: str(number)}, project_code_page
            ),
            project_code_page,
        )
        if seeded is not None:
            seeded.ui()
    except AllocatorOverflow:
        return None
    return seeded


def _with_count(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    linked: set[int],
    sizes: Mapping[int, str],
    recovered: RecoveredParameters,
    ui: DynamicUI,
    found: _Count,
    fixed: _ValueMap,
    scale: int | None,
    cancel: Callable[[], bool] | None,
) -> tuple[tuple[RecoveredParameters, DynamicUI] | None, bool]:
    """``recovered`` (``ui`` seeded with it) with the setting ``found`` at the lowest number
    whose instances take in all the bytes left, and its UI; ``None`` when that explains them
    no better. Second, whether the limit of the effort ended the search for the settings of
    the instances."""

    def takes_in(number: int) -> bool:
        seeded = _with_number(
            application, recovered.values, project_code_page, found.ref_id, number
        )
        return (
            seeded is not None and found.left <= seeded.stored_parameter_cells().keys()
        )

    at = _first(len(found.numbers), lambda at: takes_in(found.numbers[at]))
    if at == len(found.numbers):
        return None, False
    number = found.numbers[at]
    default = _with_number(
        application, recovered.values, project_code_page, found.ref_id, number
    )
    before = _misfit(ui, parameter_segments, linked, sizes, property_values)
    if (
        default is None
        or before is None
        or _holds_a_gap(ui, default, found.further, parameter_segments)
    ):
        return None, False

    def measured(
        values: Mapping[str, str],
    ) -> tuple[RecoveredParameters, DynamicUI] | None:
        """The result decoded with the settings of ``values`` the device keeps no copy of, when
        it explains the bytes and fits as well otherwise."""
        seeded = _seeded(application, values, project_code_page)
        if seeded is None:
            return None
        trial = _decode_trial(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            _guessed(seeded, values),
            None,
            linked,
            sizes,
            cancel,
            fixed,
        )
        if trial is None or trial[-1] is None:
            return None
        _chosen, trial_values, unknown, trial_ui, fit = trial
        assert fit is not None
        planned = _planned_memory(trial_ui, parameter_segments)
        if planned is None or trial_ui.get_value(found.ref_id) != str(number):
            return None
        left = planned.keys() & found.further
        left -= {
            cell
            for cell in _unwritten_memory_cells(trial_ui, left)
            if planned[cell][1] in (0x00, 0xFF)
        }
        # The same bytes on both sides: those of the further instances are all explained.
        if (
            left
            or fit[0][0] > before[0][0]
            or len(fit[1] - found.further) > len(before[1] - found.further)
        ):
            return None
        return (
            _with_misfit(
                trial_values,
                unknown,
                (fit[0], fit[1], _contradicting_objects(trial_ui, linked, sizes)),
                trial_ui,
                parameter_segments,
                property_values,
                limited=recovered.limited,
            ),
            trial_ui,
        )

    start = {**_guessed(ui, recovered.values), found.ref_id: str(number)}
    cache = _search_cache(application)
    assert cache is not None
    known = cache.known_values
    # The corrections inside the instances must not take them away again.
    cache.known_values = {**known, found.ref_id: str(number)}
    try:
        values, unknown, inferred = _infer_all(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            linked,
            sizes,
            fixed,
            start,
            set(),
            cancel,
        )
        raised = measured(values)
        if raised is not None:
            return raised, False
        _check(cancel)
        refined = _refine(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            linked,
            sizes,
            fixed,
            values,
            unknown,
            inferred,
            set(),
            scale,
            cancel,
        )
        _check(cancel)
        return measured(refined.values), refined.limited
    except AllocatorOverflow:
        return None, False
    finally:
        cache.known_values = known


def _holds_a_gap(
    ui: DynamicUI,
    default: DynamicUI,
    further: Collection[_Cell],
    parameter_segments: Mapping[str, bytes],
) -> bool:
    """Whether one of the instances ``default`` makes beside those of ``ui`` was never written:
    its settings would write something by default, and the device holds at none of those bytes
    anything else than a download without the instance leaves there. What lies in or behind it
    is no instance's then."""
    without = _planned_memory(ui, parameter_segments, further) or {}
    written = _planned_memory(default, parameter_segments, further) or {}
    touched: dict[str, bool] = {}
    for cell, owners in default.stored_parameter_cells().items():
        if cell not in further or cell not in without or cell not in written:
            continue
        empty, held = without[cell]
        if written[cell][0] == empty:
            continue
        for instance in {_scope_of(owner) for owner in owners}:
            touched[instance] = touched.get(instance, False) or held != empty
    return not all(touched.values())


def _with_surplus(
    result: RecoveredParameters,
    ui: DynamicUI,
    counts: Sequence[_Count],
    parameter_segments: Mapping[str, bytes],
    *,
    limited: bool,
) -> RecoveredParameters:
    """``result`` (``ui`` seeded with it) with the bytes left in further instances of
    ``counts`` counted as differing."""
    surplus: dict[_Cell, _Count] = {}
    for found in counts:
        for cell in found.left:
            surplus.setdefault(cell, found)
    if not surplus:
        return result
    planned = _planned_memory(ui, parameter_segments) or {}
    added: list[DifferingByte] = []
    for found in counts:
        places: dict[Place, tuple[int, int]] = {
            cell: planned[cell] for cell, count in surplus.items() if count is found
        }
        added += (
            replace(place, beyond=found.label)
            for place in differing_bytes(
                found.most, places, (), _hidden_fixed_values(ui.program, ui)
            )
        )
    memory = [place for place in result.differences if place.segment_id is not None]
    return replace(
        result,
        differing_bytes=result.differing_bytes + len(added),
        limited=result.limited or limited,
        differences=(
            *sorted([*memory, *added], key=lambda p: (p.segment_id or "", p.offset)),
            *(place for place in result.differences if place.segment_id is None),
        ),
    )


def _unread_hidden(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    linked: set[int],
    sizes: Mapping[int, str],
    result: RecoveredParameters,
    cancel: Callable[[], bool] | None,
) -> RecoveredParameters:
    """``result`` with each setting the inference the search started from took from a selector
    further out (see :func:`_search`) back at the value it had before, where the result still
    has the value taken there but hides the setting, and the result writes and shows the same
    without it: a value nothing shows that explains no byte of the device is no reading."""
    from xknxeditor.prod.parser_v2.activation import shown_parameters

    read: Mapping[str, tuple[str | None, str]] = (
        getattr(_SEARCH, "read_further", None) or {}
    )
    if not read or (cancel is not None and cancel()):
        return result
    values = result.values
    ui = _seeded(application, values, project_code_page)
    if ui is None:
        return result
    shown = shown_parameters(ui.ui())
    hidden = [
        key
        for key in read
        if key in values and key not in shown and values[key] == read[key][1]
    ]
    if not hidden:
        return result
    try:
        before = _misfit(ui, parameter_segments, linked, sizes, property_values)
    except AllocatorOverflow:
        return result

    def without(keys: Collection[str]) -> dict[str, str] | None:
        """``values`` with ``keys`` back at what they had before, when that writes and shows
        the same."""
        restored: dict[str, str] = {}
        for key, value in values.items():
            if key not in keys:
                restored[key] = value
            elif (earlier := read[key][0]) is not None:
                restored[key] = earlier
        trial = _seeded(application, restored, project_code_page)
        if trial is None:
            return None
        try:
            fit = _misfit(trial, parameter_segments, linked, sizes, property_values)
        except AllocatorOverflow:
            return None
        if fit != before or shown_parameters(trial.ui()).keys() != shown.keys():
            return None
        return restored

    restored = without(hidden)
    if restored is None:
        # One by one: each that explains nothing goes back.
        back: list[str] = []
        for key in hidden:
            if without([*back, key]) is not None:
                back.append(key)
        restored = without(back) if back else None
    return result if restored is None else replace(result, values=restored)


def _pairs_to_try(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    linked: set[int],
    sizes: Mapping[int, str],
    recovered: RecoveredParameters,
) -> bool:
    """Whether the search of pairs (see :func:`_refine_pairs`) has selectors to try where
    ``recovered`` differs from the device: as there, one a calculation computes from the values
    read only with a value that gives them as well (see :func:`_alike_for_reads`)."""
    ui = _seeded(application, recovered.values, project_code_page)
    if ui is None:
        return False
    current = _misfit(ui, parameter_segments, linked, sizes, property_values)
    if current is None:
        return False
    trials = _refinement_trials(
        ui, current[1], _contradicting_objects(ui, linked, sizes)
    )
    calculated = [
        (gate, value) for gate, value in trials if _calculated_from_reads(ui, gate)
    ]
    if len(calculated) < len(trials):
        return True
    # Each comparison builds a configuration: those that explain the most are compared.
    return any(
        _alike_for_reads(application, recovered.values, project_code_page, gate, value)
        for gate, value in calculated[:_ALIKE_TRIES]
    )


def _infer_all(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    linked: set[int],
    sizes: Mapping[int, str],
    fixed: _ValueMap,
    start: Mapping[str, str],
    dead: set[tuple[str, str]],
    cancel: Callable[[], bool] | None = None,
) -> tuple[dict[str, str], list[str], _ValueMap]:
    """The values decoded with the settings the device keeps no copy of inferred, starting with
    those of ``start`` (kept as they are): the values, the parameters left unknown and all the
    inferred settings. ``dead`` collects the values found to show nothing (see
    :func:`_infer_unstored`), and those in it are not tried. Raises :class:`_Cancelled` once
    ``cancel`` says so."""
    inferred: _ValueMap = dict(start)
    values, unknown = _decode(
        application,
        parameter_segments,
        property_values,
        project_code_page,
        inferred,
        cancel,
        fixed={},
    )
    try:
        return _infer_rounds(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            linked,
            sizes,
            fixed,
            dead,
            cancel,
            values,
            unknown,
            inferred,
        )
    except _Cancelled as cancelled:
        if cancelled.partial is None:
            cancelled.partial = (values, unknown, dict(inferred))
        raise


def _infer_rounds(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    linked: set[int],
    sizes: Mapping[int, str],
    fixed: _ValueMap,
    dead: set[tuple[str, str]],
    cancel: Callable[[], bool] | None,
    values: dict[str, str],
    unknown: list[str],
    inferred: _ValueMap,
) -> tuple[dict[str, str], list[str], _ValueMap]:
    """The inference rounds of :func:`_infer_all` from the values decoded first."""
    # The values tried for the memory in a round before, each with its UI: one round takes one
    # setting of one module instance, so most values of the next are tried again where only
    # that instance differs (see _infer_from_memory).
    evaluated: dict[tuple[str, str], _Evaluated] = {}
    further: dict[str, tuple[str | None, str]] | None = getattr(
        _SEARCH, "read_further", None
    )
    for _ in range(_INFER_ROUNDS):
        _check(cancel)
        read_before = set(further) if further is not None else set[str]()
        # The memory names the branch of a selector through a hidden setting with a fixed
        # value behind it first: what it holds there is no guess. Only without such values
        # do the objects and the unions decide.
        named = _infer_from_fixed(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            values,
            linked,
            sizes,
            fixed,
            cancel,
        )
        objects = (
            _infer_unstored(
                application,
                values,
                linked,
                sizes,
                project_code_page,
                dead=dead,
                fixed=fixed,
                segments=parameter_segments,
                cancel=cancel,
            )
            if linked and not named
            else None
        )
        chosen = (
            named
            or objects
            or _infer_from_memory(
                application,
                parameter_segments,
                property_values,
                project_code_page,
                values,
                unknown,
                linked,
                sizes,
                cancel,
                evaluated,
            )
        )
        if not chosen:
            break
        # A value read further out (see _nested_from_fixed) is a guess: its branches can hold
        # the fixed values by chance where other settings are stored. The round is kept only
        # when the device fits it no worse.
        guessed = [key for key in further or () if key not in read_before]
        fit_before = (
            _fit(
                application,
                values,
                project_code_page,
                parameter_segments,
                linked,
                sizes,
                property_values,
            )
            if guessed
            else None
        )
        # The objects can fit a choice before its newly visible settings have
        # been read. A byte that is a level in one mode can be an overflowing
        # repeat count in another. Keep the last layout until the decode succeeds.
        trial = {**inferred, **chosen}
        try:
            trial_values, trial_unknown = _decode(
                application,
                parameter_segments,
                property_values,
                project_code_page,
                trial,
                cancel,
                fixed={},
            )
        except AllocatorOverflow:
            if further is not None:
                for key in guessed:
                    del further[key]
            if not objects:
                # The marker and memory passes do not consult dead. Let the
                # refinement search try alternatives from the last usable layout.
                break
            # For several choices, retry without the last addition. The rest
            # may fit on their own even when the combination overflows.
            rejected = next(reversed(objects.items()))
            if rejected in dead:
                break
            dead.add(rejected)
            continue
        if guessed and further is not None:
            fit_after = _fit(
                application,
                trial_values,
                project_code_page,
                parameter_segments,
                linked,
                sizes,
                property_values,
            )
            if fit_after is None or (fit_before is not None and fit_after > fit_before):
                for key in guessed:
                    del further[key]
                # No further reading for the rest of this inference.
                _SEARCH.nested = False
                continue
        values, unknown, inferred = trial_values, trial_unknown, trial
    return values, unknown, inferred


def _fit(
    application: Application,
    values: Mapping[str, str],
    project_code_page: str | None,
    parameter_segments: Mapping[str, bytes],
    linked: set[int],
    sizes: Mapping[int, str],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
) -> _Score | None:
    """How far the settings ``values`` are from the device (see :func:`_misfit`); ``None``
    when they cannot be encoded."""
    try:
        seeded = _seeded(application, values, project_code_page)
    except AllocatorOverflow:
        return None
    if seeded is None:
        return None
    misfit = _misfit(seeded, parameter_segments, linked, sizes, property_values)
    return misfit[0] if misfit is not None else None


def _compared(ui: DynamicUI, cells: set[_Cell]) -> set[_Cell]:
    """Of the differing bytes ``cells``, those that tell the device apart: of the memory where
    a parameter is stored or ``ui`` writes (a device can keep other data in its segments, which
    changes at run time), and of the properties."""
    stored = ui.stored_parameter_cells()
    found: set[_Cell] = set()
    rest: list[_Cell] = []
    for cell in cells:
        if cell in stored or _is_property_cell(cell):
            found.add(cell)
        else:
            rest.append(cell)
    # What the UI writes is worked out only for the bytes no parameter is stored at.
    if rest:
        written = ui.memory_param_map()
        found.update(cell for cell in rest if cell[1] in written.get(cell[0], {}))
    return found


# A byte of a property in place of one of a code segment: the key of the property spelled out
# after this prefix, which no segment id has.
_PROPERTY = "property:"


def _property_cell(key: TypedPropertyKey, offset: int) -> _Cell:
    """The byte ``offset`` of the property ``key`` as a cell of its own."""
    return (
        _PROPERTY + ",".join("" if part is None else str(part) for part in key),
        offset,
    )


def _is_property_cell(cell: _Cell) -> bool:
    """Whether ``cell`` is a byte of a property (see :func:`_property_cell`)."""
    return cell[0].startswith(_PROPERTY)


# The property layout of each UI, of the last few (a search asks again and again for the same):
# the layout, the offsets of each property it stores parameters at, and (once asked for) the
# param-refs of each byte as cells.
_PROPERTY_LAYOUTS: list[
    tuple[
        DynamicUI,
        PropertyLayout,
        dict[TypedPropertyKey, list[int]],
        list[dict[_Cell, set[str]]],
    ]
] = []


def _property_layout(
    ui: DynamicUI,
) -> tuple[
    PropertyLayout, dict[TypedPropertyKey, list[int]], list[dict[_Cell, set[str]]]
]:
    """The layout of the properties of ``ui`` (see :meth:`DynamicUI.stored_property_layout`),
    the offsets of each property it stores parameters at, and a slot for the param-refs of
    each byte as cells (see :func:`_property_owners`)."""
    for seen, layout, offsets, owners in _PROPERTY_LAYOUTS:
        if seen is ui:
            return layout, offsets, owners
    layout = ui.stored_property_layout()
    offsets: dict[TypedPropertyKey, list[int]] = {}
    for key, offset in layout.cells:
        offsets.setdefault(key, []).append(offset)
    entry = (ui, layout, offsets, list[dict[_Cell, set[str]]]())
    _PROPERTY_LAYOUTS.insert(0, entry)
    del _PROPERTY_LAYOUTS[8:]
    return entry[1:]


def _property_owners(ui: DynamicUI) -> dict[_Cell, set[str]]:
    """The param-refs stored at each byte of a property of ``ui``, as cells (see
    :func:`_property_cell`)."""
    layout, _offsets, owners = _property_layout(ui)
    if not owners:
        owners.append(
            {
                _property_cell(key, offset): refs
                for (key, offset), refs in layout.cells.items()
            }
        )
    return owners[0]


def _planned_properties(
    ui: DynamicUI, properties: Mapping[TypedPropertyKey, bytes]
) -> dict[_Cell, tuple[int, int]] | None:
    """The bytes of the ``properties`` read off the device that ``ui`` does not give back, as
    cells (see :func:`_property_cell`) with the value that fits ``ui`` there (the bits that are
    not compared as the device holds them) and the one the device holds, where a parameter is
    stored: the bits its active parameters write, and the other bits of the byte as the parameters there (no member of a
    union) write them with their default values. The bits a parameter covers without writing
    a value (an inactive one downloaded in the background, or the rest of an active one's
    byte) a download that writes the property (see :meth:`_SearchCache.unwritten`) writes
    with the property's base: the contents the device leaves the factory with where the
    search knows them (see :meth:`_SearchCache.factory_property`), else zeros; only that
    fits there. A property holds its parameter's default until a download writes it, so
    another value in the bits nothing covers, or in a property not known to be written, is
    one a configuration that writes it gave (a setting shown behind a switch the device
    keeps no copy of); the factory contents fit there as well (a device that was never
    written holds them), and zeros where a parameter covers the byte. An object addressed by
    index is one object whatever the occurrence (as
    :func:`~xknxeditor.prod.parser_v2.encode.property_data` reads it). ``None`` when ``ui``
    cannot be encoded."""
    from xknxeditor.prod.errors import EncodingError

    try:
        written = ui.encode_to_typed_properties_masked()
    except (EncodingError, ValueError):
        return None
    layout, offsets, _owners = _property_layout(ui)
    cache: _SearchCache | None = getattr(_SEARCH, "cache", None)
    by_index: dict[tuple[int | None, int | None, int], bytes] = {}
    for (index, object_type, pid, _occurrence), value in properties.items():
        if index is not None:
            by_index.setdefault((index, object_type, pid), value)
    differing: dict[_Cell, tuple[int, int]] = {}
    for key, stored in offsets.items():
        device = properties.get(key)
        if device is None and key[0] is not None:
            device = by_index.get(key[:3])
        if device is None:
            continue
        mine = written.get(key)
        default = layout.defaults.get(key)
        factory = cache.factory_property(key) if cache is not None else None
        # The download writes the base only where it is known to write the property: one no
        # load control writes keeps the device's own value (see _unwritten_property_cells),
        # and without a procedure that resolves, either may be.
        writes_base = (
            cache is not None and not cache.unwritten(ui, key) and cache.resolves
        )
        for offset in stored:
            if offset >= len(device):
                continue
            held = planned = device[offset]
            ours = 0
            covered = 0
            if mine is not None and offset < len(mine.mask):
                ours = mine.mask[offset]
                planned = planned & ~ours | mine.data[offset] & ours
                if offset < len(mine.covered):
                    covered = mine.covered[offset]
            # Covered (by an inactive parameter downloaded in the background, or beside an
            # active one), the download writes the property's base where no value is: the
            # factory contents, else zeros.
            base = covered & ~ours if writes_base else 0
            if base:
                bits = (
                    factory[offset]
                    if factory is not None and offset < len(factory)
                    else 0
                )
                planned = planned & ~base | bits & base
            # The bits no active parameter writes otherwise: the default, unless a
            # configuration wrote another value, or the factory contents.
            rest = (
                default.mask[offset] & ~ours & ~base
                if default is not None and offset < len(default.mask)
                else 0
            )
            if (
                default is not None
                and rest
                and not (
                    factory is not None
                    and offset < len(factory)
                    and not (factory[offset] ^ held) & rest
                )
                and not (covered and not writes_base and not held & rest)
            ):
                planned = planned & ~rest | default.data[offset] & rest
            if planned != held:
                differing[_property_cell(key, offset)] = (planned, held)
    return differing


def _addresses(
    targets: Collection[PropertyTarget],
    key: TypedPropertyKey,
    object_indices: Mapping[tuple[int, int], int] | None = None,
) -> bool:
    """Whether one of the load controls' ``targets`` (see
    :func:`~xknxeditor.download.written_properties`) is the property ``key``: the same index,
    or the same object type and occurrence. One addressed by index and the other by type is
    the same object when the device has the type's object at that index (``object_indices``:
    the index of each object type and occurrence the device read located), and may be one
    where that is not known, which counts."""
    index, object_type, pid, occurrence = key
    indices = object_indices or {}
    if index is None and object_type is not None:
        index = indices.get((object_type, occurrence or 0))
    for target_index, target_type, target_occurrence, target_pid in targets:
        if target_pid != pid:
            continue
        if target_index is None and target_type is not None:
            target_index = indices.get((target_type, target_occurrence or 0))
        if index is not None and target_index is not None:
            if index == target_index:
                return True
        elif object_type is not None and target_type is not None:
            if object_type == target_type and (occurrence or 0) == target_occurrence:
                return True
        else:
            return True
    return False


def _unwritten_property_cells(ui: DynamicUI, cells: Collection[_Cell]) -> set[_Cell]:
    """Of ``cells``, the bytes of properties no control of the load procedure a download of
    ``ui`` runs writes (see :meth:`_SearchCache.unwritten`): the device keeps its own value
    there whatever a download writes (a hardware type), so they only tell apart results that
    fit the device alike otherwise. None outside a search."""
    names = {cell[0] for cell in cells if _is_property_cell(cell)}
    cache: _SearchCache | None = getattr(_SEARCH, "cache", None)
    if not names or cache is None:
        return set()
    _layout, offsets, _owners = _property_layout(ui)
    keys = {_property_cell(key, 0)[0]: key for key in offsets}
    unwritten = {
        name for name in names if name in keys and cache.unwritten(ui, keys[name])
    }
    return {cell for cell in cells if cell[0] in unwritten}


def _unwritten_memory_cells(ui: DynamicUI, cells: Collection[_Cell]) -> set[_Cell]:
    """Of ``cells``, the bytes of absolute code segments a full download of ``ui`` writes
    nothing into (see :meth:`_SearchCache.written_octets`): no active setting is stored
    there, and the download writes neither the segment's data nor a group table there. The
    device keeps what an earlier download left there, so they only tell apart results that
    fit the device alike otherwise. None outside a search."""
    cache: _SearchCache | None = getattr(_SEARCH, "cache", None)
    if cache is None:
        return set()
    absolute = cache.absolute_segments()
    candidates = [cell for cell in cells if cell[0] in absolute]
    if not candidates:
        return set()
    written = cache.written_octets(ui)
    return {
        cell
        for cell in candidates
        if cell[0] in written
        and cell[1] < len(written[cell[0]])
        and not written[cell[0]][cell[1]]
    }


def _nothing_differs(score: _Score) -> bool:
    """Whether a result with ``score`` contradicts no byte or object of the device, not even
    one of a property no download writes, nor a stored value no settings give back (only
    objects it shows without a link)."""
    return not score[1] and not score[2]


def _planned_memory(
    ui: DynamicUI,
    parameter_segments: Mapping[str, bytes],
    also: Collection[_Cell] = (),
) -> dict[_Cell, tuple[int, int]] | None:
    """The bytes ``ui`` writes otherwise than the device holds them, each with the value it
    writes there and the one the device holds, and the bytes ``also`` whether they differ or
    not; ``None`` when it cannot be encoded. A byte a parameter of the application is stored at
    differs only in the bits a setting is stored at: its other bits are no setting's (the flags of a group object table
    record the product places a parameter in, which the download writes from the links), and
    no result writes them otherwise. One a module instance's setting is stored at as well
    counts as a whole. A byte no active setting writes in a relative segment a full download
    fills when it allocates it holds the fill (see :meth:`_SearchCache.segment_fills`), and
    one of an absolute segment the download writes a fixed value into where no setting
    writes it holds that value (see :meth:`_SearchCache.fixed_bytes`). The
    bits the group communication tables write from the objects and the links (see
    :meth:`_SearchCache.table_bits`) hold the tables, not what a setting stored there
    encodes: they do not count either, and are the device's in both values."""
    from xknxeditor.prod.errors import EncodingError

    try:
        encoded = ui.encode_to_memory()
    except (EncodingError, ValueError):
        return None
    cache: _SearchCache | None = getattr(_SEARCH, "cache", None)
    fills = cache.segment_fills() if cache is not None else {}
    fixed_bytes = cache.fixed_bytes() if cache is not None else {}
    tables: dict[_Cell, int] | None = None
    bits: dict[str, bytes] | None = None
    written: dict[str, bytes] | None = None
    cells: dict[_Cell, frozenset[str]] | None = None
    differing: dict[_Cell, tuple[int, int]] = {}
    for segment_id, device in parameter_segments.items():
        fill = fills.get(segment_id, 0)
        fixed = fixed_bytes.get(segment_id, {})
        own_bytes = encoded.get(segment_id, b"")
        offsets = _offsets_differing(device, own_bytes)
        if fill or fixed:
            # A byte the encoding leaves as the device holds it still differs where the
            # download writes the fill or a fixed value into it.
            size = min(len(device), len(own_bytes))
            unwritten = {offset for offset in fixed if offset < size}
            if fill:
                unwritten.update(_offsets_differing(device, bytes((fill,)) * size))
            unwritten.difference_update(offsets)
            if unwritten:
                offsets = sorted({*offsets, *unwritten})
        for offset in offsets:
            mine, theirs = own_bytes[offset], device[offset]
            if fill or offset in fixed:
                if written is None:
                    written = ui.written_bit_mask()
                mask = written.get(segment_id, b"")
                if not (mask[offset] if offset < len(mask) else 0):
                    # No active setting writes the byte: the download leaves the fill, or
                    # writes the byte's fixed value.
                    mine = fixed.get(offset, fill)
                if mine == theirs:
                    continue
            diff = mine ^ theirs
            if cache is not None and cache.in_tables(segment_id):
                if tables is None:
                    tables = cache.table_bits(ui)
                diff &= ~tables.get((segment_id, offset), 0)
                if not diff:
                    continue
                mine = theirs ^ diff
            if bits is None:
                bits = ui.stored_bit_mask()
            stored = bits.get(segment_id, b"")
            own = stored[offset] if offset < len(stored) else 0
            if own and not diff & own:
                if cells is None:
                    cells = ui.stored_parameter_cells()
                if not any(
                    "_MI-" in ref for ref in cells.get((segment_id, offset), ())
                ):
                    continue
            differing[(segment_id, offset)] = (mine, theirs)
    for cell in also:
        segment_id, offset = cell
        device = parameter_segments.get(segment_id, b"")
        own_bytes = encoded.get(segment_id, b"")
        if cell in differing or offset >= min(len(device), len(own_bytes)):
            continue
        theirs = device[offset]
        diff = own_bytes[offset] ^ theirs
        if cache is not None and cache.in_tables(segment_id):
            if tables is None:
                tables = cache.table_bits(ui)
            diff &= ~tables.get(cell, 0)
        differing[cell] = (theirs ^ diff, theirs)
    return differing


def _gates_of(
    ui: DynamicUI,
    ref_id: str,
    gates_of: Callable[[str], frozenset[str]] | None = None,
) -> set[str]:
    """The selectors right on the way to the placements of the param-ref ``ref_id`` (with
    ``gates_of`` of another reference, e.g. a group object's), qualified like it: those of a
    module instance's reference with that instance. One shown wherever its instance is has
    the selectors on the way to the instance's module."""
    local = ui.local_ref_id(ref_id)
    gates = (gates_of or ui.parameter_gates)(local)
    instance = _instance_of(ref_id, local)
    if instance is not None and not gates and "_MI-" in instance[0]:
        return _module_gates_of(ui, instance)
    return _qualified(gates, instance)


def _module_gates_of(ui: DynamicUI, instance: tuple[str, str]) -> set[str]:
    """The selectors on the way to the module of the module instance ``instance`` (see
    :func:`_instance_of`): of its Module, its definition's id with the module's number
    (``..._MD-7_SM-1_M-1`` for ``..._MD-7_M-30_MI-1_SM-1_M-1_MI-1-1``). Those of a submodule
    are settings of the instance its Module is placed in: qualified with that one."""
    module = instance[0][: instance[0].rindex("_MI-")]
    gates = ui.module_gates(instance[1] + module[module.rindex("_M-") :])
    return _qualified(gates, _enclosing_instance(module, instance[1]))


def _enclosing_instance(module: str, definition: str) -> tuple[str, str] | None:
    """For the module ``module`` (a module instance's id without its ``_MI-`` part) of the
    definition ``definition``, the instance its Module element is placed in, as
    :func:`_instance_of` gives it (``("..._MD-7_M-30_MI-1", "..._MD-7")`` for
    ``..._MD-7_M-30_MI-1_SM-1_M-1``); None for a module the application places."""
    if "_SM-" not in definition:
        return None
    top = definition[: definition.index("_SM-")]
    enclosing = module[: module.rindex("_SM-")]
    if "_SM-" not in enclosing:
        return enclosing, top
    # A submodule placed in another submodule: the ids of that one's elements carry its
    # definition's part (``..._MI-1-1_SM-2_P-1_R-1`` for ``..._MD-7_SM-2_P-1_R-1``).
    submodule = enclosing[enclosing.rindex("_SM-") + 1 :].split("_")[0]
    return f"{enclosing}_{submodule}", f"{top}_{submodule}"


def _outer_gates(
    ui: DynamicUI,
    ref_id: str,
    gates_of: Callable[[str], frozenset[str]] | None = None,
) -> set[str]:
    """For the param-ref ``ref_id`` of a module instance that has selectors of its own on the
    way to it, the selectors on the way to the instance's module (:func:`_gates_of` gives
    them only for one without): whether the instance is there at all (another module in
    its place)."""
    local = ui.local_ref_id(ref_id)
    instance = _instance_of(ref_id, local)
    if instance is None or "_MI-" not in instance[0]:
        return set()
    if not (gates_of or ui.parameter_gates)(local):
        return set()
    return _module_gates_of(ui, instance)


def _calculation_inputs(ui: DynamicUI, ref_id: str) -> set[str]:
    """The param-refs a parameter calculation computes ``ref_id`` from, qualified like it: what
    decides a selector the application calculates."""
    local = ui.local_ref_id(ref_id)
    indexer = ui.indexer
    known: dict[str, set[str]] | None = next(
        (cache for seen, cache in _CALCULATION_INPUTS if seen is indexer), None
    )
    if known is None:
        known = {}
        _CALCULATION_INPUTS.insert(0, (indexer, known))
        del _CALCULATION_INPUTS[4:]
    inputs = known.get(local)
    if inputs is None:
        inputs = set[str]()
        for calculation in indexer.calculations_for_r(local):
            inputs |= {ref.ref_id for ref in calculation.lparameters.parameter_ref_ref}
        for calculation in indexer.calculations_for_l(local):
            inputs |= {ref.ref_id for ref in calculation.rparameters.parameter_ref_ref}
        inputs.discard(local)
        known[local] = inputs
    return _qualified(inputs, _instance_of(ref_id, local))


# The calculation inputs of each local param-ref, per indexer (an application's, shared by its
# UIs) of the last few applications searched.
_CALCULATION_INPUTS: list[tuple[object, dict[str, set[str]]]] = []


def _calculated_from_reads(ui: DynamicUI, ref_id: str) -> bool:
    """Whether a parameter calculation computes ``ref_id`` from a value read from the device
    (one of its inputs has a copy there): the decode gives the selector already, it is not
    guessed. Computed only from settings the device keeps no copy of either (a hidden "show
    the disabling function" switch computed from the settings that show it), it is guessed
    like any of them; so is one on the left side of a calculation whose stored values on the
    right ``ui`` does not give the device (a switch that shows the times the calculation
    downloads: they are read once it has the right value), and one on the left side of a
    calculation with a setting on its right the device keeps no copy of either (the shown
    copy of a hidden switch, beside the copies of settings read): the values read need not be
    what it is computed from."""
    local = ui.local_ref_id(ref_id)
    instance = _instance_of(ref_id, local)
    indexer = ui.indexer
    right = _qualified(
        {
            ref.ref_id
            for calculation in indexer.calculations_for_l(local)
            for ref in calculation.rparameters.parameter_ref_ref
        },
        instance,
    )
    if any(_is_unstored(ui, ref) for ref in right):
        # The values read on the right do not decide it: only a stored setting an LR
        # transformation computes it from still does.
        right_reads: frozenset[str] = frozenset()
    else:
        right_reads = ui.active_parameter_ref_ids() if right else frozenset[str]()
    return any(
        not _is_unstored(ui, ref) and (ref not in right or ref in right_reads)
        for ref in _calculation_inputs(ui, ref_id)
    )


def _alike_for_reads(
    application: Application,
    values: Mapping[str, str],
    project_code_page: str | None,
    ref_id: str,
    value: str,
) -> bool:
    """Whether ``value`` of a setting a calculation computes from the values read (see
    :func:`_calculated_from_reads`) gives the stored settings the values ``values`` has: the
    calculation computes the same for several of its values (two functions of a button with
    one function code), which only the settings they show tell apart. One a calculation
    computes from a stored setting (on its right side) has the one value it computes."""
    from .recover import seed_dynamic_ui

    try:
        trial = seed_dynamic_ui(
            application,
            {**values, ref_id: value},
            project_code_page,
            evaluated=True,
            eval_memo=_eval_memo(application),
        )
    except AllocatorOverflow:
        return False
    if trial is None:
        return False
    local = trial.local_ref_id(ref_id)
    instance = _instance_of(ref_id, local)
    if any(
        not _is_unstored(trial, source)
        for calculation in trial.indexer.calculations_for_r(local)
        for source in _qualified(
            [ref.ref_id for ref in calculation.lparameters.parameter_ref_ref], instance
        )
    ):
        return False
    try:
        changes = trial.recalculate([ref_id])
    except (ScriptAborted, AllocatorOverflow):
        return False
    return not any(
        new is not None
        and new != values.get(changed)
        and not _is_unstored(trial, changed)
        for changed, (_old, new) in changes.items()
    )


def _instance_of(ref_id: str, local: str) -> tuple[str, str] | None:
    """For the param-ref ``ref_id`` of a module instance (``local`` its definition's), the
    instance's part of the id and the definition's; None for one of the application."""
    if local == ref_id or "_MD-" not in local:
        return None
    definition = _definition_of(local)
    return ref_id[: len(ref_id) - (len(local) - len(definition))], definition


def _of_module_definition(element_id: str) -> bool:
    """Whether the id ``element_id`` of a parameter or param-ref is one of a module definition
    itself, not of an instance of it (which names the instance, ``_MI-``). A decode of the
    application's own settings tells one value of it, whichever instance was read last: the
    instances' own are read one by one (``DynamicUI.decode_module_parameters``), and an
    instance without a value of its own would take this one for its default."""
    return "_MD-" in element_id and "_MI-" not in element_id


def _definition_of(local: str) -> str:
    """The module definition the id ``local`` (of an element of a module definition) belongs
    to: ``..._MD-7`` for ``..._MD-7_P-1_R-1``, the submodule definition ``..._MD-7_SM-1`` for
    ``..._MD-7_SM-1_P-10_R-10``."""
    start = local.rindex("_MD-")
    parts = local[start + 1 :].split("_")
    taken = 1
    while taken < len(parts) and parts[taken].startswith("SM-"):
        taken += 1
    return local[:start] + "_" + "_".join(parts[:taken])


def _qualified(refs: Collection[str], instance: tuple[str, str] | None) -> set[str]:
    """``refs`` (local to a module definition or the application) as the references of the
    module instance ``instance`` (see :func:`_instance_of`): the definition's part of each id
    swapped for the instance's."""
    if instance is None:
        return set(refs)
    part, definition = instance
    return {
        part + ref[len(definition) :] if ref.startswith(definition + "_") else ref
        for ref in refs
    }


def _objects_by_number(ui: DynamicUI) -> dict[int, list[str]]:
    """The group object references of each number: of the application, and of the module
    instances ``ui`` makes, qualified with the instance and numbered from its base."""
    indexer = ui.indexer
    numbered: list[tuple[str, int, str | None]] = []
    for ref_id, ref in indexer.com_object_refs.items():
        com_object = indexer.com_objects.get(ref.ref_id)
        number = getattr(com_object, "number", None)
        if isinstance(number, int):
            numbered.append((ref_id, number, getattr(com_object, "base_number", None)))
    definitions = tuple(f"{definition}_" for definition in indexer.module_defs)
    result: dict[int, list[str]] = {}
    for ref_id, number, _base in numbered:
        if not ref_id.startswith(definitions):
            result.setdefault(number, []).append(ref_id)
    arguments = ui.get_module_instance_arguments()
    for instance, definition in ui.get_module_instances():
        # Arguments are stored relative to the application, the base of an object in full.
        application_id = definition[: definition.rindex("_MD-")]
        # The objects of a submodule instance (named after the instance it is in) keep their
        # ids below the top-level definition: ``..._MI-1-1`` + ``_SM-1_O-3-0_R-1``.
        submodule = definition.find("_SM-")
        local_base = definition[:submodule] if submodule != -1 else definition
        values = {
            f"{application_id}_{argument}": value
            for argument, value in arguments.get(instance, [])
        }
        for ref_id, number, base in numbered:
            # Not one of a submodule definition inside it (``..._MD-7_SM-1_O-...``).
            if "_MD-" not in ref_id or _definition_of(ref_id) != definition:
                continue
            try:
                offset = int(values.get(base, "0")) if base else 0
            except ValueError:
                continue
            result.setdefault(number + offset, []).append(
                instance + ref_id[len(local_base) :]
            )
    return result


def _absent_module_gates(ui: DynamicUI, *, objects: bool = True) -> set[str]:
    """The selectors on the way to the application's modules that ``ui`` makes no instance of
    and whose definition has group objects (in a submodule too; without ``objects`` any); of a
    submodule, in each module instance that makes none of it, those of that instance."""
    instances = ui.get_module_instances()
    made = {instance[: instance.rindex("_MI-")] for instance, _ in instances}
    with_objects = {
        _definition_of(ref_id)
        for ref_id in ui.indexer.com_object_refs
        if "_MD-" in ref_id
    }

    def has_objects(definition: str) -> bool:
        return not objects or any(
            seen == definition or seen.startswith(f"{definition}_SM-")
            for seen in with_objects
        )

    gates: set[str] = set()
    for module_id, module_gates in ui.gated_modules().items():
        if "_M-" not in module_id or not has_objects(
            module_id[: module_id.rindex("_M-")]
        ):
            continue
        if "_SM-" not in module_id:
            if module_id not in made:
                gates |= module_gates
            continue
        # A submodule's Module placed in a module definition (``..._MD-7_SM-1_M-1``, local to
        # ``..._MD-7``): in each instance of that definition (``..._MD-7_M-30_MI-1``, its
        # Module then ``..._MD-7_M-30_MI-1_SM-1_M-1``).
        for instance, definition in instances:
            if not module_id.startswith(f"{definition}_SM-"):
                continue
            rest = module_id[len(definition) :]
            if rest.count("_SM-") != 1 or f"{instance}{rest}" in made:
                continue
            gates |= _qualified(
                module_gates,
                _enclosing_instance(
                    f"{instance}{rest}", f"{definition}{rest[: rest.rindex('_M-')]}"
                ),
            )
    return gates


def _count_selectors(
    ui: DynamicUI,
    gates: Collection[str],
    shown: Collection[str],
    weight: Counter[str],
    beyond: Counter[str] | None = None,
) -> None:
    """Count the selectors ``gates`` in ``weight``, and for one not ``shown`` those on its own way,
    ``_REFINE_DEPTH`` selectors up; for one a parameter calculation sets, the parameters it is
    calculated from, and for one an Assign copies from another param-ref, that one (shown or
    not: the selector follows them; a module's hidden copy of an application setting is decided
    by that setting). With ``beyond``, for a shown one the device keeps a copy of, those right
    on its way in ``beyond``: it has the value read, what shows it decides too (a channel switch
    above a stored mode whose choose places modules beside the switch)."""
    frontier = set(gates)
    for _depth in range(_REFINE_DEPTH):
        above: set[str] = set()
        # In a fixed order: selectors counted as often are tried in the order counted first.
        for gate in sorted(frontier):
            weight[gate] += 1
            if gate not in shown:
                above |= _gates_of(ui, gate)
            elif beyond is not None and not _is_unstored(ui, gate):
                for outside in sorted(_gates_of(ui, gate)):
                    beyond[outside] += 1
            above |= _calculation_inputs(ui, gate)
            source = ui.assigned_source(gate)
            if source is not None:
                above.add(source)
        frontier = above


def _refine(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    linked: set[int],
    sizes: Mapping[int, str],
    fixed: _ValueMap,
    values: dict[str, str],
    unknown: list[str],
    inferred: _ValueMap,
    dead: set[tuple[str, str]],
    scale: int | None,
    cancel: Callable[[], bool] | None = None,
) -> RecoveredParameters:
    """Correct settings the device keeps no copy of where the result still differs from the
    device: in the bytes it would write, or in the group objects it shows (with linked objects).
    Returns the result with how far it still differs.

    A setting deep in a channel only shows once the selector of the channel has the right value,
    and that value alone fits worse until the channel's own settings are inferred too. So each
    value tried is followed by the whole inference behind it, and taken when the result fits
    better (see ``_Score``: each linked group object it does not show weighing ``_OBJECT_WEIGHT``
    differing bytes, the objects it shows that are not linked only telling apart results alike
    otherwise; the search ends once no byte differs and every linked object shows). The
    values tried are those of the selectors on the way to the parameters stored at
    the differing bytes (of module instances too) and to the group objects shown otherwise
    (``_REFINE_DEPTH`` selectors up),
    those of the most such places first. In each module instance, and in the application's
    own settings, the first that fits better is taken; ``_REFINE_TRIES`` values per round,
    ``_REFINE_ROUNDS`` rounds at most, both ``scale`` times (``None``: until no value fits better).
    When no value fits better, the corrections behind the values that fit worse are searched,
    those that fit best first (``_DEEP_STARTS`` of them, ``scale`` times): a channel selector whose
    right value fits worse until the channel's own selectors are corrected as well. One that ends
    better than the result is taken, and the search goes on from there (``_DEEP_TAKEN`` times,
    ``scale`` times).
    The values the inference found to show nothing (``dead``) are not tried again behind them.
    When ``cancel`` returns true the search stops with the result so far."""
    ui = _seeded(application, values, project_code_page)
    if ui is None:
        return RecoveredParameters(values=values, unknown=unknown)

    def misfit(seeded: DynamicUI) -> tuple[_Score, set[_Cell], set[int]] | None:
        return _misfit(seeded, parameter_segments, linked, sizes, property_values)

    def finish(
        fit: tuple[_Score, set[_Cell], set[int]] | None,
        seeded: DynamicUI,
        values: dict[str, str],
        unknown: list[str],
        *,
        limited: bool,
    ) -> RecoveredParameters:
        """The result, with the bytes it still writes otherwise counted only where a parameter
        is stored (a device can keep other data in its segments, which changes at run time),
        and objects that contradict the links or sizes read from the device."""
        if fit is not None and fit[1]:
            fit = (fit[0], _compared(seeded, fit[1]), fit[2])
        if fit is not None:
            fit = (fit[0], fit[1], _contradicting_objects(seeded, linked, sizes))
        return _with_misfit(
            values,
            unknown,
            fit,
            seeded,
            parameter_segments,
            property_values,
            limited=limited,
        )

    first = misfit(ui)
    if first is None or _nothing_differs(first[0]):
        return finish(first, ui, values, unknown, limited=False)
    tries = None if scale is None else _REFINE_TRIES * scale
    rounds = None if scale is None else _REFINE_ROUNDS * scale
    starts = None if scale is None else _DEEP_STARTS * scale
    deep_rounds = None if scale is None else _DEEP_ROUNDS * scale
    taken = None if scale is None else _DEEP_TAKEN * scale

    def descend(
        state: _State,
        worse: list[tuple[_Score, str, _State]] | None,
        locked: str = "",
        rounds: int | None = rounds,
    ) -> tuple[_State, bool, bool]:
        """The corrections from ``state`` on, each taken when it fits better, until none does:
        the state reached, whether the effort's limit stopped it and whether ``cancel`` did. The
        values that fit worse go to ``worse`` (with their selector and the state they lead to),
        the starts of a deeper search; the selector ``locked`` keeps its value. ``rounds``
        bounds the rounds of corrections."""
        current, values, unknown, inferred, ui = state
        tried: set[tuple[str, str]] = set()
        limited = False
        for _ in count() if rounds is None else range(rounds):
            score, differing, wrong = current
            # The settings a trial of a calculated selector changes together (see
            # :func:`_joint_values_to_try`).
            joint: dict[tuple[str, str], _ValueMap] = {}
            try:
                trials = [
                    trial
                    for trial in _refinement_trials(
                        ui,
                        differing,
                        wrong,
                        cancel,
                        hidden=_hidden_fixed_values(application.program, ui),
                        joint=joint,
                        beyond_stored=True,
                        application=application,
                    )
                    if trial[0] != locked and trial not in tried
                ]
            except _Cancelled:
                return (current, values, unknown, inferred, ui), True, True
            # A module instance's settings are independent of another's: a correction is
            # taken in each (and one of the application's own), the values of the others are
            # tried behind it.
            corrected: set[str] = set()
            evaluated = 0
            limited = False
            for gate, value in trials:
                scope = _scope_of(gate)
                if scope in corrected:
                    continue
                if evaluated == tries:
                    limited = True
                    break
                try:
                    _check(cancel)
                    evaluated += 1
                    tried.add((gate, value))
                    trial_values, trial_unknown, trial_inferred = _infer_all(
                        application,
                        parameter_segments,
                        property_values,
                        project_code_page,
                        linked,
                        sizes,
                        fixed,
                        {**inferred, **joint.get((gate, value), {gate: value})},
                        set(dead),
                        cancel,
                    )
                    # Cancelled during the last inference round: not measured (an encode
                    # of a large application takes seconds).
                    _check(cancel)
                    seeded = _seeded(application, trial_values, project_code_page)
                    if seeded is None:
                        continue
                    result = misfit(seeded)
                except _Cancelled:
                    return (current, values, unknown, inferred, ui), True, True
                except AllocatorOverflow:
                    continue
                if result is None:
                    continue
                trial = (result, trial_values, trial_unknown, trial_inferred, seeded)
                if result[0] < score:
                    current, values, unknown, inferred, ui = trial
                    score = result[0]
                    corrected.add(scope)
                    if _nothing_differs(score):
                        break
                elif worse is not None:
                    worse.append((result[0], gate, trial))
            if not corrected or _nothing_differs(current[0]):
                break
        else:
            # Every correction was taken, and the result still differs.
            limited = True
        return (current, values, unknown, inferred, ui), limited, False

    state: _State = (first, values, unknown, inferred, ui)
    while True:
        worse: list[tuple[_Score, str, _State]] = []
        state, limited, stopped = descend(state, worse)
        if stopped or _nothing_differs(state[0][0]):
            break
        # A selector whose value alone fits worse, as a channel that only fits once its own
        # settings are corrected too: the corrections behind the values that fit worse (the
        # selector keeping its value), those that fit best first, taken when they end better
        # than the result.
        worse.sort(key=lambda entry: entry[0])
        better = None
        # A selector a calculation computes from the values read is not guessed.
        worse = [
            entry
            for entry in worse
            if not _calculated_from_reads(entry[2][4], entry[1])
        ]
        if worse and taken == 0:
            # The deeper searches behind the result are left to more effort.
            limited = True
            break
        for n, (_score, gate, start) in enumerate(worse):
            if starts is not None and n == starts:
                limited = True
                break
            deep, _deep_limited, stopped = descend(start, None, gate, deep_rounds)
            if deep[0][0] < state[0][0]:
                better = deep
            if better is not None or stopped:
                break
        if better is not None:
            state = better
        if better is None or stopped:
            limited = limited or stopped
            break
        if taken is not None:
            taken -= 1
    return finish(state[0], state[4], state[1], state[2], limited=limited)


def _misfit(
    seeded: DynamicUI,
    parameter_segments: Mapping[str, bytes],
    linked: set[int],
    sizes: Mapping[int, str],
    properties: Mapping[TypedPropertyKey, bytes] | None = None,
) -> tuple[_Score, set[_Cell], set[int]] | None:
    """How far ``seeded`` is from the device (see ``_Score``), the bytes it differs in (of the
    memory where a parameter is stored, and of the ``properties`` read, see
    :func:`_planned_properties`) and the group objects it shows otherwise; ``None`` when
    it cannot be encoded."""
    planned = _planned_memory(seeded, parameter_segments)
    if planned is None:
        return None
    differing = set(planned)
    if differing:
        differing = _compared(seeded, differing)
    # Bytes no download writes are kept with the others, so the search tries the selectors
    # behind them too.
    unwritten = (
        _unwritten_memory_cells(seeded, differing) if differing else set[_Cell]()
    )
    if properties:
        planned_properties = _planned_properties(seeded, properties)
        if planned_properties is None:
            return None
        in_properties = set(planned_properties)
        unwritten |= _unwritten_property_cells(seeded, in_properties)
        differing |= in_properties
    objects: set[int] = _shown_objects(seeded) if linked or sizes else set()
    matching = _shown_objects(seeded, sizes) if sizes else objects
    conflicts = objects - matching
    wrong = (linked ^ objects) | conflicts if linked else conflicts
    # Missing linked objects and size conflicts contradict the device, and count first: a
    # channel whose linked objects show is on, however many objects it shows without a link.
    # The differing bytes count next: a channel whose settings the memory holds is on, however
    # many objects it shows without a link. Those only tell apart results alike otherwise, after
    # the bytes of properties and memory no download writes.
    contradicted = len((linked - objects) | conflicts)
    contradiction = _OBJECT_WEIGHT * contradicted + len(differing) - len(unwritten)
    unlinked = len(objects - linked) if linked else 0
    # The bytes of stored values no settings give back differ as well: no edit of the settings
    # makes such a configuration, so the device holds other settings there (the search tries
    # the selectors behind them).
    implausible = _implausible_cells(seeded) - differing
    contradiction += len(implausible)
    return (
        (contradicted, contradiction, len(unwritten), unlinked),
        differing | implausible,
        wrong,
    )


def _implausible_cells(ui: DynamicUI) -> set[_Cell]:
    """The bytes of the active stored values in ``ui`` that no settings give back by the
    calculations computing them (see
    :func:`~xknxeditor.prod.parser_v2.calculation.run_calculations_many`), within a search: a
    value no download writes, so the device holds another setting there (a union member another
    value of a selector places at those bytes)."""
    cache: _SearchCache | None = getattr(_SEARCH, "cache", None)
    refs = cache.unmatched_in(ui) if cache is not None else frozenset[str]()
    if not refs:
        return set()
    refs = refs & ui.active_parameter_ref_ids()
    if not refs:
        return set()
    return {
        cell
        for cell, owners in ui.stored_parameter_cells().items()
        if not owners.isdisjoint(refs)
    }


def _refinement_trials(
    ui: DynamicUI,
    differing: set[_Cell],
    wrong: set[int],
    cancel: Callable[[], bool] | None = None,
    *,
    hidden: Mapping[str, str] | None = None,
    joint: dict[tuple[str, str], _ValueMap] | None = None,
    beyond_stored: bool = False,
    application: Application | None = None,
) -> list[tuple[str, str]]:
    """Candidate selectors, ordered by how many mismatching cells and objects they gate; with
    ``hidden`` (local param-ref -> fixed value, see :func:`_hidden_fixed_values`) a hidden
    selector's fixed value too. With ``joint``, a hidden selector a calculation computes from
    several shown settings the device keeps no copy of is tried with those changed together
    (see :func:`_joint_values_to_try`), after the other trials: the trial
    ``(selector, value)`` stands for the settings ``joint`` maps it to. With
    ``beyond_stored``, the selectors right on the way to a shown selector the device keeps a
    copy of (see :func:`_count_selectors`) are tried after all the others. With
    ``application``, a shown selector with a range too large to try every value first tries
    the values of the branches that place the settings stored at the mismatching cells (see
    :func:`_branch_values`). Raises :class:`_Cancelled` once ``cancel`` says so."""
    from xknxeditor.prod.parser_v2.activation import shown_parameters, values_to_try

    shown = shown_parameters(ui.ui())
    weight: Counter[str] = Counter()
    # The selectors that decide whether a module instance is there, tried after the others.
    outer: Counter[str] = Counter()
    # The selectors above the stored ones, tried after both (see _count_selectors).
    beyond: Counter[str] | None = Counter() if beyond_stored else None
    cells = ui.stored_parameter_cells()
    active_refs: frozenset[str] | None = None
    unowned = False
    # The settings stored at the mismatching cells.
    owning: set[str] = set()
    for cell in sorted(differing):
        _check(cancel)
        owners = (
            _property_owners(ui).get(cell, set[str]())
            if _is_property_cell(cell)
            else cells.get(cell, ())
        )
        owning.update(owners)
        for ref_id in sorted(owners):
            _count_selectors(ui, _gates_of(ui, ref_id), shown, weight, beyond)
            _count_selectors(ui, _outer_gates(ui, ref_id), shown, outer, beyond)
        if not unowned and not _is_property_cell(cell):
            if active_refs is None:
                active_refs = ui.active_parameter_ref_ids()
            unowned = not any(ref_id in active_refs for ref_id in owners)
    if unowned:
        # A byte no active setting writes (only settings shown otherwise are stored there): a
        # module instance the tree does not make can own it (a submodule another function of
        # a button places), whose settings are not known before it is there.
        _count_selectors(
            ui, _absent_module_gates(ui, objects=False), shown, outer, beyond
        )
    objects_of = _objects_by_number(ui) if wrong else {}
    for number in sorted(wrong):
        _check(cancel)
        for ref_id in objects_of.get(number, ()):
            _count_selectors(
                ui, _gates_of(ui, ref_id, ui.object_gates), shown, weight, beyond
            )
            _count_selectors(
                ui, _outer_gates(ui, ref_id, ui.object_gates), shown, outer, beyond
            )
    if any(number not in objects_of for number in wrong):
        # A linked object no reference of the instances there are now has (its number is one
        # of a further repetition): the selectors on the way to the modules of those
        # instances, the repeat counts among them, make more of them. Or one of a module
        # instance the tree does not make at all (a function switched off), whose numbers are
        # not known before it is there: the selectors on the way to such modules with group
        # objects.
        for instance in ui.get_module_instances():
            _check(cancel)
            _count_selectors(ui, _module_gates_of(ui, instance), shown, outer, beyond)
        _count_selectors(ui, _absent_module_gates(ui), shown, outer, beyond)
    trials: list[tuple[str, str]] = []
    together: list[tuple[str, str]] = []
    actives: frozenset[str] | None = None
    branches: dict[str, list[str]] | None = None
    ranked = [
        *weight.most_common(),
        *((gate, n) for gate, n in outer.most_common() if gate not in weight),
        *(
            (gate, n)
            for gate, n in (beyond.most_common() if beyond is not None else [])
            if gate not in weight and gate not in outer
        ),
    ]
    for gate, _count in ranked:
        parameter = shown.get(gate)
        if parameter is None:
            # A hidden setting nobody edits keeps the value the product gives it, even where
            # the memory holds another's (a later member of its union).
            value = hidden.get(ui.local_ref_id(gate)) if hidden else None
            if value is not None and ui.get_value(gate) != value:
                trials.append((gate, value))
            elif value is None:
                kept = _kept_values_to_try(ui, gate, shown)
                trials.extend((gate, other) for other in kept)
                if not kept and joint is not None:
                    for other, change in _joint_values_to_try(ui, gate, shown):
                        joint[(gate, other)] = change
                        together.append((gate, other))
            continue
        if actives is None:
            actives = ui.active_parameter_ref_ids()
        # A union member a later active member writes over in part keeps only some of its
        # bits: the memory holds several of its values alike.
        if _inferable(ui, gate, parameter) or (
            _editable(parameter) and _written_over_in_part(ui, gate, actives)
        ):
            now = ui.get_value(gate) or parameter.default_value
            tried = values_to_try(parameter, now)
            if application is not None and not set(
                values_to_try(parameter, now, ui.tested_values(gate))
            ) <= set(tried):
                # A range too large to try every value (a channel number choosing which
                # channel's settings show): the values of the branches the settings at the
                # mismatching cells are placed in first.
                if branches is None:
                    branches = _branch_values(application, ui, owning, cancel)
                tried = values_to_try(parameter, now, branches.get(gate, ()))
            trials.extend((gate, value) for value in tried)
    # The settings changed together after every one alone: those decide more often. A known
    # value is not tried again (see recover_parameters).
    known = _known_values()
    return [trial for trial in trials + together if trial[0] not in known]


def _branch_values(
    application: Application,
    ui: DynamicUI,
    refs: Collection[str],
    cancel: Callable[[], bool] | None = None,
) -> dict[str, list[str]]:
    """Per selector, the values its ``when`` tests name on the way to the places of the
    param-refs ``refs`` (see :func:`_explored`), in the order of those places: the values that
    show them. Raises :class:`_Cancelled` once ``cancel`` says so."""
    from xknxeditor.prod.parser_v2.nodes.choose import tested_values

    found: dict[str, list[str]] = {}
    if not refs:
        return found
    for ref_id, gates in _explored(application, ui, cancel):
        if ref_id not in refs:
            continue
        for gate in gates:
            if gate.when is not None:
                found.setdefault(gate.param, []).extend(tested_values(gate.when))
    return {gate: list(dict.fromkeys(values)) for gate, values in found.items()}


def _kept_values_to_try(
    ui: DynamicUI, ref_id: str, shown: Collection[str]
) -> list[str]:
    """The other values of a hidden setting the device keeps no copy of that a parameter
    calculation computes from settings of which not all are read: one of them hidden (the
    device keeps no copy of it, or another setting of its union is the one written), the
    setting keeps the value computed before (a "show the lead objects" switch computed from
    functions a configuration no longer shows), which only the objects it shows tell. Empty for
    any other setting: the values read decide it, or a shown input the device keeps no copy of,
    whose values are tried instead.

    The same for a hidden setting only Assigns of constants set, none of which is in effect:
    it keeps the value the last one assigned (a "show the total objects" switch the Assigns of
    functions a configuration no longer shows set): the values the Assigns give it."""
    from xknxeditor.prod.parser_v2.activation import values_to_try
    from xknxeditor.prod.parser_v2.ui.parameter import UiParameter, resolve_widget

    local = ui.local_ref_id(ref_id)
    indexer = ui.indexer
    calculations = indexer.calculations_for_r(local)
    if not calculations:
        assigned = _assigned_constants(ui).get(local)
        if (
            not assigned
            or not _is_unstored(ui, ref_id)
            or ref_id in ui.assign_targets()
        ):
            return []
        now = ui.get_value(ref_id) or indexer.default_value(local) or ""
        return sorted(value for value in assigned if not _same_value(value, now))
    if not _is_unstored(ui, ref_id):
        return []
    instance = _instance_of(ref_id, local)
    inputs = _qualified(
        {
            ref.ref_id
            for calculation in calculations
            for ref in calculation.lparameters.parameter_ref_ref
        },
        instance,
    )
    actives = ui.active_parameter_ref_ids()
    ref = indexer.parameter_refs.get(local)
    # A hidden copy of a setting the calculation copies from another reference of the same
    # parameter (a hidden "extended status" switch beside its shown copy) follows that copy
    # alone: only when the copy is shown are its values tried instead. Hidden (the branch
    # that shows it is off), it keeps the value set before, which only the objects tell.
    # Only a reference the user edits is such a copy: hidden references of one shared
    # condition parameter computed from each other are not.
    copies = {
        other
        for other in inputs
        if ref is not None
        and (copy := indexer.parameter_refs.get(ui.local_ref_id(other))) is not None
        and copy.ref_id == ref.ref_id
        and _user_edits(ui, ui.local_ref_id(other))
    }
    if copies:
        if any(copy in shown for copy in copies):
            return []
    elif any(other in shown and _is_unstored(ui, other) for other in inputs) or all(
        other in actives and not _is_unstored(ui, other) for other in inputs
    ):
        return []
    base = indexer.parameters.get(ref.ref_id) if ref is not None else None
    parameter_type = (
        indexer.parameter_types.get(base.parameter_type) if base is not None else None
    )
    if parameter_type is None:
        return []
    default = indexer.default_value(local) or ""
    parameter = UiParameter(
        ref_id=ref_id,
        label="",
        value=ui.get_value(ref_id) or default,
        widget=resolve_widget(parameter_type),
        default_value=default,
    )
    return values_to_try(parameter, parameter.value, ui.tested_values(ref_id))


# The constants the Assigns write into each local param-ref, per indexer of the last few
# applications searched (see _assigned_constants).
_ASSIGNED_CONSTANTS: list[tuple[object, dict[str, frozenset[str]]]] = []


def _assigned_constants(ui: DynamicUI) -> dict[str, frozenset[str]]:
    """The values the Assigns of the application and its module definitions write into each
    param-ref (local to its application or module definition), of those only Assigns of
    constants write: one an Assign copies another setting into takes that one's value."""
    from xknxeditor.namespaces.intermediate import Assign

    indexer = ui.indexer
    for seen, known in _ASSIGNED_CONSTANTS:
        if seen is indexer:
            return known
    constants: dict[str, set[str]] = {}
    copied: set[str] = set()
    stack: list[object] = [
        getattr(getattr(ui, "_app", None), "dynamic", None),
        *(definition.dynamic for definition in indexer.module_defs.values()),
    ]
    while stack:
        element = stack.pop()
        if element is None:
            continue
        if isinstance(element, Assign):
            if element.source_param_ref_ref is not None or element.value is None:
                copied.add(element.target_param_ref_ref)
            else:
                constants.setdefault(element.target_param_ref_ref, set()).add(
                    element.value
                )
            continue
        stack.extend(getattr(element, "when", None) or [])
        stack.extend(getattr(element, "choice", None) or [])
    known = {
        target: frozenset(values)
        for target, values in constants.items()
        if target not in copied
    }
    _ASSIGNED_CONSTANTS.insert(0, (indexer, known))
    del _ASSIGNED_CONSTANTS[4:]
    return known


def _joint_values_to_try(
    ui: DynamicUI, ref_id: str, shown: Mapping[str, UiParameter]
) -> list[tuple[str, _ValueMap]]:
    """For a hidden setting a parameter calculation computes from several shown settings of
    one type the device keeps no copy of (a channel shown while any of its groups is switched
    on), those settings changed together: for each value of the type, every one of them that
    has another one set to it (all groups switched off), as ``(value, settings)``. Each of
    them changed alone can leave the calculated setting as it is, and with it what the device
    holds. Empty when fewer than two such settings change."""
    from xknxeditor.prod.parser_v2.activation import values_to_try

    local = ui.local_ref_id(ref_id)
    indexer = ui.indexer
    inputs = _qualified(
        {
            ref.ref_id
            for calculation in indexer.calculations_for_r(local)
            for ref in calculation.lparameters.parameter_ref_ref
        },
        _instance_of(ref_id, local),
    )
    by_type: dict[str, list[str]] = {}
    for ref in sorted(inputs):
        if ref not in shown or not _inferable(ui, ref, shown[ref]):
            continue
        parameter_ref = indexer.parameter_refs.get(ui.local_ref_id(ref))
        parameter = (
            indexer.parameters.get(parameter_ref.ref_id)
            if parameter_ref is not None
            else None
        )
        if parameter is not None:
            by_type.setdefault(parameter.parameter_type, []).append(ref)
    found: list[tuple[str, _ValueMap]] = []
    for refs in by_type.values():
        if len(refs) < 2:
            continue
        others = {
            ref: values_to_try(
                shown[ref], ui.get_value(ref) or shown[ref].default_value
            )
            for ref in refs
        }
        for value in dict.fromkeys(value for ref in refs for value in others[ref]):
            change = {ref: value for ref in refs if value in others[ref]}
            if len(change) > 1:
                found.append((value, change))
    return found


def _known_values() -> Mapping[str, str]:
    """The known values of the search running (see :func:`recover_parameters`)."""
    cache: _SearchCache | None = getattr(_SEARCH, "cache", None)
    return cache.known_values if cache is not None else {}


def _guessed(ui: DynamicUI, values: Mapping[str, str]) -> _ValueMap:
    """The values of ``values`` the memory does not decide alone: those of settings the device
    keeps no copy of (see :func:`_is_unstored`), of union members a later active member
    writes over in part (see :func:`_written_over_in_part`) and the known ones (see
    :func:`recover_parameters`)."""
    from xknxeditor.prod.parser_v2.activation import shown_parameters

    actives = ui.active_parameter_ref_ids()
    known = _known_values()
    # A hidden calculation output follows its input in each trial. Keep it only
    # when the input is hidden too and the output can retain an earlier value.
    shown = None
    guesses: _ValueMap = {}
    for key, value in values.items():
        if key not in known:
            if not _is_unstored(ui, key) and not _written_over_in_part(
                ui, key, actives
            ):
                continue
            if _computed_hidden(ui, key):
                if shown is None:
                    shown = shown_parameters(ui.ui())
                if not _kept_values_to_try(ui, key, shown):
                    continue
        guesses[key] = value
    return guesses


def _decode_trial(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    chosen: _ValueMap,
    before: DynamicUI | None,
    linked: set[int],
    sizes: Mapping[int, str],
    cancel: Callable[[], bool] | None,
    fixed: Mapping[str, str],
) -> _Trial | None:
    """A trial of the search: the values decoded with the settings ``chosen`` (the guessed
    ones of the result so far, ``before``, and the value tried), those left unknown, the UI
    seeded with them and how far it is from the device; with the settings chosen. A setting
    guessed because a later ref of its parameter set the memory (see :func:`_shadowed`) that
    is the last one the trial's UI writes is read from the memory instead, when that fits at
    least as well: a switch with a fixed value for some of its values (Busch-Jaeger 6324's
    operating mode of a rocker with "no function" as 0) no longer writes over the setting it
    hides for another value. With no previous UI, keep all choices. Return None if the
    trial cannot be laid out, including when several choices together overflow an
    allocator even though each fits alone."""
    try:
        values, unknown = _decode(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            chosen,
            cancel,
            fixed=fixed,
        )
        seeded = _seeded(application, values, project_code_page)
        if seeded is None:
            return None
        fit = _misfit(seeded, parameter_segments, linked, sizes, property_values)
    except AllocatorOverflow:
        return None
    if before is None:
        return chosen, values, unknown, seeded, fit
    indexer = seeded.indexer
    actives = seeded.active_parameter_ref_ids()
    freed = [
        key
        for key in chosen
        if key in actives
        and key in values
        and _shadowed(before, key)
        and not _shadowed(seeded, key)
        and not _keeps_no_copy(
            indexer.parameters.get(
                getattr(
                    indexer.parameter_refs.get(seeded.local_ref_id(key)), "ref_id", ""
                )
            )
        )
    ]
    if not freed:
        return chosen, values, unknown, seeded, fit
    read = {key: value for key, value in chosen.items() if key not in freed}
    alternative = _decode_trial(
        application,
        parameter_segments,
        property_values,
        project_code_page,
        read,
        None,
        linked,
        sizes,
        cancel,
        fixed,
    )
    if alternative is not None:
        read_fit = alternative[-1]
        if read_fit is not None and (fit is None or read_fit[0] <= fit[0]):
            return alternative
    return chosen, values, unknown, seeded, fit


def _computed_hidden(ui: DynamicUI, ref_id: str) -> bool:
    """Whether a parameter calculation computes the param-ref ``ref_id`` (it is on the right
    side of one) and the user cannot change it (no edit ever sets it otherwise)."""
    from xknxeditor.namespaces.intermediate.access_t import Access

    local = ui.local_ref_id(ref_id)
    indexer = ui.indexer
    if not indexer.calculations_for_r(local):
        return False
    ref = indexer.parameter_refs.get(local)
    parameter = indexer.parameters.get(ref.ref_id) if ref is not None else None
    access = getattr(ref, "access", None) or getattr(parameter, "access", None)
    return access is not None and access is not Access.READ_WRITE


def _user_edits(ui: DynamicUI, local: str) -> bool:
    """Whether the user can change the local param-ref ``local`` where it is shown: its access,
    or else its parameter's, is read-write or not given."""
    return edited_by_user(ui.indexer, local)


def _written_over_in_part(ui: DynamicUI, ref_id: str, actives: Collection[str]) -> bool:
    """Whether later active members of ``ref_id``'s union write over some of its bits, but not
    all (see :meth:`DynamicUI.later_union_members`)."""
    later = ui.later_union_members(ref_id)
    if not later:
        # No member of a union (most settings): nothing to compare the active ones with.
        return False
    later = later & (
        actives if isinstance(actives, set | frozenset) else frozenset(actives)
    )
    return bool(later) and not ui.union_member_covered(ref_id, later)


def _gates_and_sources(ui: DynamicUI, ref_id: str) -> set[str]:
    """The selectors on the way to the param-ref ``ref_id`` (see :func:`_gates_of`), the
    param-refs their Assigns copy them from and those a parameter calculation computes them
    from: a module placed behind a hidden copy of a shown setting is shown by that setting, a
    setting behind a hidden selector calculated from a switch by that switch."""
    gates = _gates_of(ui, ref_id)
    sources = {ui.assigned_source(gate) for gate in gates}
    inputs = {ref for gate in gates for ref in _calculation_inputs(ui, gate)}
    return gates | inputs | {source for source in sources if source is not None}


def _refine_pairs(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    linked: set[int],
    sizes: Mapping[int, str],
    recovered: RecoveredParameters,
    scale: int | None,
    cancel: Callable[[], bool] | None = None,
    *,
    fixed: Mapping[str, str] | None = None,
) -> RecoveredParameters:
    """Try selectors alone and with a dependent selector after the ordinary search.

    Only unstored, non-calculated selectors are guessed. Stored values are decoded again
    for each layout. A pair can improve the result even when its first change alone does
    not. Each round accepts the first improvement; attempts and rounds scale with the
    effort, and cancellation keeps the last accepted result.
    """
    from xknxeditor.prod.parser_v2.activation import shown_parameters, values_to_try

    if cancel is not None and cancel():
        # Cancelled: the result so far, measured already.
        return recovered
    ui: DynamicUI | None = _seeded(application, recovered.values, project_code_page)
    if ui is None:
        return recovered
    current: _Fit | None = _misfit(
        ui, parameter_segments, linked, sizes, property_values
    )
    if current is None:
        return recovered
    values: dict[str, str] = recovered.values
    unknown: list[str] = recovered.unknown
    if fixed is None:
        fixed = _fixed_values(application, ui)
    inferred: _ValueMap = _guessed(ui, values)
    limited = recovered.limited
    budget = None if scale is None else _PAIR_TRIES * scale

    def finish() -> RecoveredParameters:
        assert current is not None
        assert ui is not None
        fit = (
            current[0],
            _compared(ui, current[1]),
            _contradicting_objects(ui, linked, sizes),
        )
        return _with_misfit(
            values,
            unknown,
            fit,
            ui,
            parameter_segments,
            property_values,
            limited=limited,
        )

    def decode(chosen: _ValueMap, before: DynamicUI | None) -> _Trial | None:
        assert fixed is not None
        return _decode_trial(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            chosen,
            before,
            linked,
            sizes,
            cancel,
            fixed,
        )

    def accept(trial: _Trial) -> bool:
        nonlocal current, ui, values, unknown, inferred
        assert current is not None
        fit = trial[-1]
        if fit is None or fit[0] >= current[0]:
            return False
        inferred, values, unknown, ui, current = trial
        return True

    def alike(gate: str, value: str) -> bool:
        return _alike_for_reads(application, values, project_code_page, gate, value)

    rounds = count() if scale is None else range(_PAIR_ROUNDS * scale)
    try:
        for _ in rounds:
            _check(cancel)
            evaluated = 0
            improved = False
            # Selectors whose value alone leaves as many bytes differing, in fewer bits, with
            # its fewest bits and that value: tried together after the others.
            partial: dict[str, tuple[int, str]] = {}
            current_bits: int | None = None
            for gate, value in _refinement_trials(
                ui, current[1], _contradicting_objects(ui, linked, sizes), cancel
            ):
                # Before the filter too: it builds a configuration for each value it leaves
                # out.
                _check(cancel)
                if _calculated_from_reads(ui, gate) and not alike(gate, value):
                    continue
                if evaluated == budget:
                    limited = True
                    return finish()
                evaluated += 1
                trial = decode({**inferred, gate: value}, ui)
                if trial is None:
                    continue
                if accept(trial):
                    improved = True
                    break
                _, _, _, first, fit = trial
                if fit is not None and fit[0][:2] == current[0][:2]:
                    if current_bits is None:
                        current_bits = _differing_bits(
                            ui, parameter_segments, current[1]
                        )
                    bits = _differing_bits(first, parameter_segments, fit[1])
                    if bits < current_bits and (
                        gate not in partial or bits < partial[gate][0]
                    ):
                        partial[gate] = (bits, value)
                # The settings the value shows, corrected one after the other: one that
                # brings the result closer to the device (with as many bytes differing, in
                # fewer bits) stays behind the value while the next is tried, and the
                # settings it shows are tried too (a function whose two inputs each fit only
                # with the other one, a button's function whose two assignments do).
                kept: dict[str, str] = {}
                base, base_ui = fit, first
                base_bits: int | None = None
                done: set[str] = {gate}
                while base is not None and not improved:
                    owners = {gate, *kept}
                    children = [
                        (child, parameter)
                        for child, parameter in shown_parameters(base_ui.ui()).items()
                        if child not in done
                        and _inferable(base_ui, child, parameter)
                        and owners & _gates_and_sources(base_ui, child)
                        and not _calculated_from_reads(base_ui, child)
                    ]
                    moved = False
                    for child, parameter in children:
                        done.add(child)
                        now = base_ui.get_value(child) or parameter.default_value
                        # The value of the setting that brings the result closest, of all
                        # it can take: one that fits only a little better is no reason to
                        # leave out one that fits.
                        best: tuple[str, _Fit, DynamicUI, int | None] | None = None
                        for child_value in values_to_try(parameter, now):
                            _check(cancel)
                            if evaluated == budget:
                                limited = True
                                return finish()
                            evaluated += 1
                            chosen = {
                                **inferred,
                                gate: value,
                                **kept,
                                child: child_value,
                            }
                            trial = decode(chosen, None)
                            if trial is None:
                                continue
                            if accept(trial):
                                improved = True
                                break
                            _, _, _, seeded, fit = trial
                            if fit is None:
                                continue
                            trial_bits: int | None = None
                            # As many bytes differing and objects contradicting, whatever
                            # it shows that is not linked: two settings behind settings of
                            # their own share a byte, the first one shown and read alone
                            # leaves the byte differing, in fewer bits.
                            if fit[0][:2] == base[0][:2]:
                                if base_bits is None:
                                    base_bits = _differing_bits(
                                        base_ui, parameter_segments, base[1]
                                    )
                                trial_bits = _differing_bits(
                                    seeded, parameter_segments, fit[1]
                                )
                            closer = fit[0] < base[0] or (
                                trial_bits is not None
                                and base_bits is not None
                                and trial_bits < base_bits
                            )
                            if closer and (
                                best is None
                                or fit[0] < best[1][0]
                                or (
                                    fit[0] == best[1][0]
                                    and trial_bits is not None
                                    and best[3] is not None
                                    and trial_bits < best[3]
                                )
                            ):
                                best = (child_value, fit, seeded, trial_bits)
                        if improved:
                            break
                        if best is not None:
                            kept[child] = best[0]
                            base, base_ui, base_bits = best[1], best[2], best[3]
                            moved = True
                            break
                    if not moved:
                        break
                if improved:
                    break
            if not improved and len(partial) > 1:
                # Selectors each of which alone fits only some bits of the bytes that
                # differ (the switches of several channels whose settings share bytes, a
                # few bits each): taken one after the other, each that fits fewer bits
                # with those before it stays.
                stacked: _ValueMap = dict(inferred)
                stacked_bits: int | None = current_bits
                for gate, (_bits, value) in partial.items():
                    _check(cancel)
                    if evaluated == budget:
                        limited = True
                        return finish()
                    evaluated += 1
                    together: _ValueMap = {**stacked, gate: value}
                    trial = decode(together, None)
                    if trial is None:
                        continue
                    if accept(trial):
                        improved = True
                        break
                    _, _, _, stack_ui, stack_fit = trial
                    if stack_fit is None:
                        continue
                    if stack_fit[0][:2] == current[0][:2]:
                        bits = _differing_bits(
                            stack_ui, parameter_segments, stack_fit[1]
                        )
                        if stacked_bits is None or bits < stacked_bits:
                            stacked, stacked_bits = together, bits
            if not improved or finish().complete:
                return finish()
        limited = True
    except _Cancelled:
        limited = True
    return finish()


def _refine_fixed(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    linked: set[int],
    sizes: Mapping[int, str],
    recovered: RecoveredParameters,
    fixed: _ValueMap,
    scale: int | None,
    cancel: Callable[[], bool] | None,
) -> RecoveredParameters:
    """Validate a candidate without overwriting the application's immutable references.

    The initial search can decode shared fields into all their references. Only its
    unstored choices seed this pass: immutable markers keep their branch values, and
    their conflicting cells direct local corrections before the result is returned.
    """
    if not fixed:
        return recovered
    ui = _seeded(application, recovered.values, project_code_page)
    if ui is None:
        return recovered
    inferred = _guessed(ui, recovered.values)
    decoded: tuple[_ValueMap, list[str]] | None = None
    if cancel is None or not cancel():
        with contextlib.suppress(_Cancelled):
            decoded = _decode(
                application,
                parameter_segments,
                property_values,
                project_code_page,
                inferred,
                cancel,
                fixed=fixed,
            )
    if decoded is None:
        # Cancelled before or during the decode that validates the result (with the
        # calculations of a large application it takes as long as a step of the search):
        # the result so far with the immutable references at their own values, measured.
        decoded = (
            {
                key: value
                for key, value in recovered.values.items()
                if ui.local_ref_id(key) not in fixed
            },
            list(recovered.unknown),
        )
    values, unknown = decoded
    ui = _seeded(application, values, project_code_page)
    assert ui is not None
    current = _misfit(ui, parameter_segments, linked, sizes, property_values)
    if current is None:
        raise RecoverError("Cannot validate recovered parameters with fixed values")
    limited = recovered.limited
    budget = None if scale is None else _PAIR_TRIES * scale
    rounds = count() if scale is None else range(_PAIR_ROUNDS * scale)
    # The values the corrections inside new module instances (see settle) try, all together.
    settle_left = None if scale is None else _SETTLE_TRIES * scale
    # Settings of several selectors can share a byte (the bits of two hidden settings with a
    # fixed value each): a value that corrects the bits of one leaves the byte differing until
    # the other is corrected too. Of two results that differ in as many bytes, the one that
    # differs in fewer bits fits better.
    bits: int | None = None

    def better(
        chosen: _ValueMap,
        now: DynamicUI,
        fit_now: tuple[_Score, set[_Cell], set[int]],
    ) -> (
        tuple[
            _ValueMap,
            dict[str, str],
            list[str],
            DynamicUI,
            tuple[_Score, set[_Cell], set[int]],
            int | None,
        ]
        | None
    ):
        """The values decoded with ``chosen`` and the fixed values kept, when they fit better
        than the result so far (``now``, as far from the device as ``fit_now``): the settings
        chosen (``chosen``, with those of module instances it makes, see :func:`settle`), the
        values, those left unknown, the UI seeded with them, how far it is from the device
        and the bits it differs in (when as far as the result)."""
        nonlocal bits
        decoded_trial = _decode_trial(
            application,
            parameter_segments,
            property_values,
            project_code_page,
            chosen,
            now,
            linked,
            sizes,
            cancel,
            fixed,
        )
        if decoded_trial is None:
            return None
        chosen, trial_values, trial_unknown, seeded, fit = decoded_trial
        if fit is not None and fit[0] > fit_now[0]:
            settled = settle(chosen, now, seeded, fit)
            if settled is not None:
                chosen, trial_values, trial_unknown, seeded, fit = settled
        if fit is None or fit[0] > fit_now[0]:
            return None
        trial_bits: int | None = None
        if fit[0] == fit_now[0]:
            if bits is None:
                bits = _differing_bits(now, parameter_segments, fit_now[1])
            trial_bits = _differing_bits(seeded, parameter_segments, fit[1])
            if trial_bits >= bits:
                return None
        return chosen, trial_values, trial_unknown, seeded, fit, trial_bits

    def settle(
        chosen: _ValueMap,
        now: DynamicUI,
        seeded: DynamicUI,
        fit: tuple[_Score, set[_Cell], set[int]],
    ) -> (
        tuple[
            _ValueMap,
            dict[str, str],
            list[str],
            DynamicUI,
            tuple[_Score, set[_Cell], set[int]],
        ]
        | None
    ):
        """``chosen`` with the selectors of the module instances it makes (``seeded`` has them,
        ``now`` not) corrected where only their settings differ, while that fits better: a
        function that adds a channel differs in all of that channel's bytes until the
        channel's own mode, which the device keeps no copy of, is corrected too. None when
        it makes no instance, or no correction inside one fits better. Each value tried, with
        the whole inference behind it, counts against ``settle_left``, shared by every call
        (``_SETTLE_TRIES`` values, ``scale`` times; ``None``: no limit)."""
        nonlocal limited, settle_left
        before = {instance for instance, _ in now.get_module_instances()}
        found = None
        for _ in range(_REFINE_ROUNDS):
            made = {instance for instance, _ in seeded.get_module_instances()} - before
            cells = seeded.stored_parameter_cells()
            inside = {
                cell
                for cell in fit[1]
                if (owners := cells.get(cell))
                and all(_scope_of(owner) in made for owner in owners)
            }
            if not inside:
                break
            best = None
            for gate, value in _refinement_trials(seeded, inside, set(), cancel):
                if _scope_of(gate) not in made:
                    continue
                if settle_left == 0:
                    limited = True
                    break
                if settle_left is not None:
                    settle_left -= 1
                _check(cancel)
                # With the settings the inference finds behind the value (the channel's
                # mode shows settings of its own the device keeps no copy of either).
                trial = behind({**chosen, gate: value}) or {**chosen, gate: value}
                decoded_trial = _decode_trial(
                    application,
                    parameter_segments,
                    property_values,
                    project_code_page,
                    trial,
                    None,
                    linked,
                    sizes,
                    cancel,
                    fixed,
                )
                if decoded_trial is None:
                    continue
                _, trial_values, trial_unknown, trial_ui, trial_fit = decoded_trial
                if trial_fit is not None and trial_fit[0] < (best or (fit,))[-1][0]:
                    best = (trial, trial_values, trial_unknown, trial_ui, trial_fit)
            if best is None:
                break
            chosen, _values, _unknown, seeded, fit = best
            found = best
            if _nothing_differs(fit[0]):
                break
        return found

    def behind(chosen: _ValueMap) -> _ValueMap | None:
        """``chosen`` with the settings the device keeps no copy of that the inference finds
        behind it (as the search before measures a value): a channel's function shows the
        settings the channel's linked objects need only once they are inferred too."""
        try:
            inferred_values, _unknown, _inferred = _infer_all(
                application,
                parameter_segments,
                property_values,
                project_code_page,
                linked,
                sizes,
                fixed,
                chosen,
                set(),
                cancel,
            )
            seeded = _seeded(application, inferred_values, project_code_page)
        except AllocatorOverflow:
            return None
        if seeded is None:
            return None
        return {**_guessed(seeded, inferred_values), **chosen}

    try:
        for _ in rounds:
            _check(cancel)
            if _nothing_differs(current[0]):
                break
            differing = current[1] & _fixed_cells(
                ui,
                fixed,
                properties=any(_is_property_cell(cell) for cell in current[1]),
            )
            improved = False
            exhausted = False
            evaluated = 0
            # The settings a trial of a calculated selector changes together (see
            # :func:`_joint_values_to_try`): what they compute is no guess of the selector.
            joint: dict[tuple[str, str], _ValueMap] = {}
            trials = _refinement_trials(ui, differing, set(), cancel, joint=joint)
            # The values alone first. When none fits better, each with the settings it shows
            # inferred behind it, taken when it fits better: a value that fits worse alone (a
            # channel's function without the settings that show its linked objects) can fit
            # with them.
            for wide in (False, True):
                for gate, value in trials:
                    # Before the filter too: it builds a configuration for each value it
                    # leaves out, and a selector can have many.
                    _check(cancel)
                    change = joint.get((gate, value))
                    if (
                        change is None
                        and _calculated_from_reads(ui, gate)
                        and not _alike_for_reads(
                            application, values, project_code_page, gate, value
                        )
                    ):
                        continue
                    if evaluated == budget:
                        exhausted = True
                        break
                    evaluated += 1
                    chosen = {**inferred, **(change or {gate: value})}
                    if wide:
                        wider = behind(chosen)
                        if wider is None or wider == chosen:
                            continue
                        chosen = wider
                        _check(cancel)
                    found = better(chosen, ui, current)
                    if found is None:
                        continue
                    chosen, trial_values, trial_unknown, seeded, fit, trial_bits = found
                    values, unknown, inferred, ui, current = (
                        trial_values,
                        trial_unknown,
                        chosen,
                        seeded,
                        fit,
                    )
                    bits = trial_bits
                    improved = True
                if improved or exhausted:
                    break
            if exhausted:
                limited = True
            if not improved:
                break
        else:
            limited = True
    except _Cancelled:
        limited = True
    current = (current[0], current[1], _contradicting_objects(ui, linked, sizes))
    return _with_misfit(
        values,
        unknown,
        current,
        ui,
        parameter_segments,
        property_values,
        limited=limited,
    )


def _scope_of(ref_id: str) -> str:
    """The module instance a (qualified) param-ref belongs to, empty for the application's."""
    if "_MI-" not in ref_id:
        return ""
    end = ref_id.find("_", ref_id.rindex("_MI-") + 1)
    return ref_id if end < 0 else ref_id[:end]


def _with_misfit(
    values: dict[str, str],
    unknown: list[str],
    misfit: tuple[_Score, set[_Cell], set[int]] | None,
    seeded: DynamicUI,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    *,
    limited: bool,
) -> RecoveredParameters:
    """The result with how far it differs from the device (``misfit``: its score, the bytes it
    writes otherwise and the group objects it shows otherwise; ``None`` when it cannot be
    encoded, which tells nothing), and which of the unknown parameters ``seeded`` has a lossy
    type."""
    lossy = _lossy(seeded, unknown)
    if misfit is None:
        return RecoveredParameters(values=values, unknown=unknown, lossy=lossy)
    _score, differing, wrong = misfit
    # The bytes of properties and memory no download writes are the device's own: no result
    # has to match.
    differing = (
        differing
        - _unwritten_property_cells(seeded, differing)
        - _unwritten_memory_cells(seeded, differing)
    )
    return RecoveredParameters(
        values=values,
        unknown=unknown,
        lossy=lossy,
        differing_bytes=len(differing),
        differing_objects=len(wrong),
        limited=limited and bool(differing or wrong),
        differences=_located(seeded, differing, parameter_segments, property_values),
    )


def _located(
    seeded: DynamicUI,
    differing: Collection[_Cell],
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
) -> tuple[DifferingByte, ...]:
    """The bytes ``differing`` of a result with their values and what is stored there (see
    :class:`~xknxeditor.recover.differences.DifferingByte`)."""
    if not differing:
        return ()
    memory = [cell for cell in differing if not _is_property_cell(cell)]
    values = _planned_memory(seeded, parameter_segments) or {}
    # The bytes of stored values no settings give back count although they may be equal.
    implausible = {cell for cell in memory if cell not in values}
    if implausible:
        values = _planned_memory(seeded, parameter_segments, implausible) or {}
    found: dict[Place, tuple[int, int]] = {
        cell: values[cell] for cell in memory if cell in values
    }
    if property_values and len(memory) < len(differing):
        planned = _planned_properties(seeded, property_values) or {}
        _layout, offsets, _owners = _property_layout(seeded)
        for key, stored in offsets.items():
            for offset in stored:
                cell = _property_cell(key, offset)
                if cell in differing and cell in planned:
                    found[(key, offset)] = planned[cell]
    fixed = _hidden_fixed_values(seeded.program, seeded)
    return differing_bytes(seeded, found, implausible, fixed)


def _lossy(ui: DynamicUI, unknown: Collection[str]) -> list[str]:
    """The parameters of ``unknown`` (top-level ones by id, those of module instances by their
    qualified param-ref) whose type cannot give back a value from bytes at all."""
    from xknxeditor.prod.parser_v2.encode import decodable_type, type_size_in_bit

    if not unknown:
        return []
    indexer = ui.indexer
    lossy: list[str] = []
    for key in unknown:
        parameter = indexer.parameters.get(key)
        if parameter is None:
            ref = indexer.parameter_refs.get(ui.local_ref_id(key))
            parameter = indexer.parameters.get(ref.ref_id) if ref is not None else None
        type_id = getattr(parameter, "parameter_type", None)
        parameter_type = indexer.parameter_types.get(type_id) if type_id else None
        if parameter_type is None or not decodable_type(
            parameter_type.choice, type_size_in_bit(parameter_type.choice) or 0
        ):
            lossy.append(key)
    return lossy


def _decode(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    inferred: Mapping[str, str],
    cancel: Callable[[], bool] | None = None,
    *,
    fixed: Mapping[str, str] | None = None,
) -> tuple[_ValueMap, list[str]]:
    """Decode the memory and properties against a UI seeded with ``inferred``, returning the
    values (``inferred`` included) and the parameters left unknown. Raises :class:`_Cancelled`
    between rounds once ``cancel`` says so."""
    # The settings with a fixed value are looked up in the UI as it is seeded, before it is
    # evaluated (which drops the module instances it does not show): a UI of its own then,
    # and one evaluated alike, if there is one, to decode with.
    alike: DynamicUI | None = None
    # How ``ui`` was seeded: the readings of written over members are kept by it.
    seeding: tuple[object, ...]
    if not inferred:
        ui = application.dynamic_ui()
        seeding = ("default",)
    elif fixed is None or fixed:
        ui, alike = _seeded_for_lookups(application, inferred, project_code_page)
        seeding = ("lookups", frozenset(inferred.items()))
    else:
        ui = _seeded(application, inferred, project_code_page)
        seeding = ("seeded", frozenset(inferred.items()))
    assert ui is not None
    ui.project_code_page = project_code_page
    if fixed is None:
        fixed = _fixed_values(application, ui)
    if fixed:
        clean = {
            key: value
            for key, value in inferred.items()
            if ui.local_ref_id(key) not in fixed
        }
        if clean != inferred:
            inferred = clean
            ui = _seeded(application, inferred, project_code_page)
            seeding = ("seeded", frozenset(inferred.items()))
            assert ui is not None
        elif alike is not None:
            ui = alike
            seeding = ("alike", *seeding[1:])
    elif alike is not None:
        ui = alike
        seeding = ("alike", *seeding[1:])
    parameter_to_refs = _parameter_to_refs(application)
    values: _ValueMap = {}
    unknown: list[str] = []
    seen: set[frozenset[tuple[str, str]]] = set()

    def calculated(decoded: Mapping[str, str]) -> _ValueMap:
        """``decoded`` with what the calculations compute from it; cancelled, with the
        values decoded so far."""
        try:
            return _with_calculated(application, decoded, project_code_page, cancel)
        except _Cancelled as cancelled:
            if cancelled.partial is None:
                cancelled.partial = ({**inferred, **values}, unknown, dict(inferred))
            raise

    # Which parameters own a memory field depends on the values (the active alternative of
    # a union): decode again with a UI seeded with what was read until nothing changes.
    for n in range(_DECODE_ROUNDS):
        try:
            _check(cancel)
        except _Cancelled as cancelled:
            if n:
                cancelled.partial = ({**inferred, **values}, unknown, dict(inferred))
            raise
        # Memory and property parameters are disjoint, so a plain merge is safe.
        decoded = ui.decode_stored_parameters(parameter_segments, property_values or {})
        read: _ValueMap = {}
        unknown = []
        # The value the memory holds is not that of a ref a hidden ref with a fixed value of
        # the same parameter is written after (see _shadowed), nor that of an inferred one.
        for parameter_id, value in decoded.items():
            if _of_module_definition(parameter_id):
                continue
            if value is None:
                unknown.append(parameter_id)
                continue
            for ref_id in parameter_to_refs.get(parameter_id, []):
                if (
                    ref_id not in fixed
                    and ref_id not in inferred
                    and not _shadowed(ui, ref_id)
                ):
                    read[ref_id] = value
        # A setting read before that the layout its value chose now writes over (a switch
        # that shows a member of its union written after it over all of its bits) keeps the
        # value read: the memory holds nothing of it any more, and its default would choose
        # the layout back where the memory gives that value again.
        for ref_id, value in values.items():
            if (
                ref_id not in read
                and ref_id not in fixed
                and ref_id not in inferred
                and _shadowed(ui, ref_id)
            ):
                read[ref_id] = value
        written_over = _written_over_read(
            application,
            ui,
            seeding,
            parameter_segments,
            {**inferred, **read},
            unknown,
            project_code_page,
            property_values or {},
            cancel,
        )
        if written_over:
            read.update(written_over)
            resolved = {ui.indexer.parameter_refs[ref].ref_id for ref in written_over}
            unknown = [parameter for parameter in unknown if parameter not in resolved]
        read.update(_assigned_from(ui, read, inferred))
        if read == values:
            break
        state = frozenset(read.items())
        if state in seen:
            # Values that keep alternating (two alternatives each showing the other): the
            # last read, as with a round limit.
            values = read
            break
        seen.add(state)
        values = read
        # With what the calculations make of them too: a parameter shown behind a calculated
        # switch is decoded once the switch has its value.
        seeding_values = calculated({**inferred, **values})
        seeded_ui = _seeded(application, seeding_values, project_code_page)
        if seeded_ui is None:
            break
        ui = seeded_ui
        seeding = ("seeded", frozenset(seeding_values.items()))

    # Module-instance parameters: decode against a UI seeded with the just-recovered
    # top-level values so the module instances match the device. The module decoder
    # already returns instance-qualified reference ids, which is what a project
    # stores, so they merge straight into values. Which member of a module union owns a
    # field depends on the instance's own values too (a member shown behind another setting
    # of the instance): decode again with a UI seeded with what was read until nothing
    # changes, as above. What the calculations compute before the instances' settings are read
    # is no value read: a calculation of an instance with an output given computes the other
    # outputs from the instance's settings as they are then (defaults, or what running back
    # from that output sets them to), so they are computed again with the instances' settings
    # read, not kept.
    given = {**inferred, **values}
    values = calculated(given)
    top_unknown = unknown
    module_values: _ValueMap = {}
    seen_modules: set[frozenset[tuple[str, str]]] = set()
    for n in range(_DECODE_ROUNDS):
        if n:
            try:
                _check(cancel)
            except _Cancelled as cancelled:
                cancelled.partial = (
                    {**values, **module_values},
                    unknown,
                    dict(inferred),
                )
                raise
        seeded = _seeded(
            application,
            calculated({**given, **module_values}) if module_values else values,
            project_code_page,
        )
        if seeded is None:
            break
        module_read: _ValueMap = {}
        unknown = list(top_unknown)
        for ref_id, value in seeded.decode_module_parameters(
            parameter_segments, property_values or {}
        ).items():
            # Most decodes keep no fixed values: no ref is looked up then. An inferred
            # value is kept, as for the application's settings above (the bytes of an
            # enumeration can stand for several of its values).
            if (fixed and seeded.local_ref_id(ref_id) in fixed) or ref_id in inferred:
                continue
            if value is None:
                unknown.append(ref_id)
            else:
                module_read[ref_id] = value
        # The settings of the instances the device keeps no copy of that an Assign copies
        # into their stored settings, as for the application's above; and those of the
        # application an Assign of an instance copies into the instance's stored settings
        # (one the values read give already is left as it is).
        module_read.update(_assigned_from(seeded, {**values, **module_read}, inferred))
        # Seeding again changes nothing unless a value the UI was seeded with otherwise
        # decides what it shows.
        if module_read == module_values or not any(
            _steers(seeded, ref_id, value) for ref_id, value in module_read.items()
        ):
            module_values = module_read
            break
        state = frozenset(module_read.items())
        module_values = module_read
        if state in seen_modules:
            break
        seen_modules.add(state)
    return calculated({**given, **module_values}), unknown


def _steers(ui: DynamicUI, ref_id: str, value: str) -> bool:
    """Whether ``value`` of ``ref_id`` would change what ``ui`` shows: it is not the value
    ``ui`` has, and the ref is a selector or an input of a calculation."""
    local = ui.local_ref_id(ref_id)
    indexer = ui.indexer
    return ui.get_value(ref_id) != value and (
        local in ui.selector_param_refs
        or bool(indexer.calculations_for_r(local))
        or bool(indexer.calculations_for_l(local))
    )


class _CancelToken(AbortToken):
    """The abort of the calculations the search runs, given once ``cancel`` says so: a
    calculation stops at its next script call (the calculations of a large application
    can take longer than the rest of a search)."""

    def __init__(self, cancel: Callable[[], bool]) -> None:
        super().__init__()
        self._cancel = cancel

    @property
    def requested(self) -> bool:
        return super().requested or self._cancel()


def with_calculated_values(
    application: Application,
    values: Mapping[str, str],
    project_code_page: str | None = None,
) -> dict[str, str]:
    """``values`` recovered from a device plus what the application's calculations compute
    from them, as a search returns them (values from before a search computed them, such as
    those of an older snapshot). A value given is kept, but one of a module definition (see
    :func:`_of_module_definition`), which older snapshots have too."""
    given = {
        ref_id: value
        for ref_id, value in values.items()
        if not _of_module_definition(ref_id)
    }
    return dict(_with_calculated(application, given, project_code_page))


def _with_calculated(
    application: Application,
    values: Mapping[str, str],
    project_code_page: str | None,
    cancel: Callable[[], bool] | None = None,
) -> _ValueMap:
    """``values`` plus what the application's calculations compute from them (a shown setting
    the device keeps no copy of, computed from a stored one). A read value is kept. A computed
    value can show a read one (a channel switch computed from another setting): the settings
    that read value is computed from are then computed too. Raises :class:`_Cancelled` once
    ``cancel`` says so. Within a search, computed once for the same values."""
    cache = _search_cache(application)
    if cache is None:
        return _calculate(application, values, project_code_page, cancel)
    key = (frozenset(values.items()), project_code_page)
    if key in cache.calculated:
        return dict(cache.get(cache.calculated, key))
    result = _calculate(application, values, project_code_page, cancel)
    cache.put(cache.calculated, key, dict(result), cache.CALCULATED)
    return result


def _calculate(
    application: Application,
    values: Mapping[str, str],
    project_code_page: str | None,
    cancel: Callable[[], bool] | None,
) -> _ValueMap:
    """:func:`_with_calculated`, computed. The stored values no settings give back are kept
    with the result in a search (only those of the result it returns are logged), else
    logged."""
    unmatched: list[Unmatched] = []
    result = _calculated(application, values, project_code_page, cancel, unmatched)
    if unmatched:
        cache = _search_cache(application)
        if cache is None:
            report_unmatched(unmatched)
        else:
            cache.keep_unmatched(result, unmatched)
    return result


def _calculated(
    application: Application,
    values: Mapping[str, str],
    project_code_page: str | None,
    cancel: Callable[[], bool] | None,
    unmatched: list[Unmatched],
) -> _ValueMap:
    """:func:`_calculate`, collecting the stored values no settings give back in
    ``unmatched``."""
    from .recover import seed_dynamic_ui

    result = dict(values)
    # Only an active read value is a stored input of the calculations it is an output of: run
    # those again while the values computed show more of them (each round shows more, so this
    # ends).
    stored: set[str] = set()
    refs: list[str] | None = None
    guesses_run = False
    while True:
        # Changed below (the calculations run in it): a UI of its own, evaluated first.
        ui = seed_dynamic_ui(
            application,
            result,
            project_code_page,
            evaluated=True,
            eval_memo=_eval_memo(application),
        )
        if ui is None:
            return result
        if cancel is not None:
            ui.script_abort = _CancelToken(cancel)
        if not guesses_run:
            guesses_run = True
            sources, targets = _guessed_sources(ui, values)
            if sources:
                # A calculation with values read on its right side runs from that side below,
                # from the default of a setting on that side the device keeps no copy of (a
                # hidden copy of a shown switch): it is computed from the given settings first,
                # as an edit of them computes it. A guessed value can be one the calculation
                # does not compute the others from (it is tried, not read): not reported.
                try:
                    changes = ui.recalculate(sources, report=False)
                except ScriptAborted:
                    raise _Cancelled from None
                computed = {
                    ref_id: new
                    for ref_id, (_old, new) in changes.items()
                    if new is not None and ref_id in targets
                }
                if computed:
                    result.update(computed)
                    continue
        before = len(stored)
        stored |= ui.active_parameter_ref_ids() & values.keys()
        if refs is not None and len(stored) == before:
            return result
        written: set[str] = set()
        try:
            changes = ui.recalculate(
                _copies_first(ui, list(values) if refs is None else refs),
                stored=True,
                written=written,
                unmatched=unmatched,
            )
        except ScriptAborted:
            raise _Cancelled from None
        for ref_id, (_old, new) in changes.items():
            if new is not None and ref_id not in values:
                result[ref_id] = new
        indexer = ui.indexer
        if _shows_no_more(ui, written, values.keys() - stored):
            return result
        shown = (ui.active_parameter_ref_ids() & values.keys()) - stored
        again = {
            id(calculation)
            for ref_id in shown
            for calculation in indexer.calculations_for_r(ui.local_ref_id(ref_id))
        }
        if not again:
            return result
        refs = [
            ref_id
            for ref_id in values
            if any(
                id(calculation) in again
                for calculation in indexer.calculations_for_r(ui.local_ref_id(ref_id))
            )
        ]


def _shows_no_more(
    ui: DynamicUI, written: Collection[str], others: Collection[str]
) -> bool:
    """Whether the calculations that wrote ``written`` in ``ui`` cannot show a setting of
    ``others`` (the values not active before) that a calculation computes from: they wrote no
    selector (the same parameters are active), none of ``others`` is such a setting, or no
    evaluation makes one of those active (settings of a module definition no instance names,
    see :meth:`~xknxeditor.prod.parser_v2.dynamic.DynamicUI.never_active`) and the
    calculations wrote nothing that can make an allocator overflow. The evaluation that would
    tell is then left out."""
    kinds = _ref_kinds(ui)
    if not any(kinds.selector(ref_id) for ref_id in written):
        return True
    computed = [ref_id for ref_id in others if kinds.computed_from(ref_id)]
    return not computed or (
        not any(kinds.allocating(ref_id) for ref_id in written)
        and ui.never_active(computed)
    )


@lru_cache(maxsize=1 << 18)
def _ref_tail(ref_id: str) -> str:
    """The part of a param-ref id that a module instance's qualified id of it keeps: from its
    parameter (``_P-5_R-5`` of ``..._MD-1_M-2_MI-3_P-5_R-5`` and of ``..._MD-1_P-5_R-5``).
    Asked for millions of times in a search, of the same refs."""
    start = max(ref_id.rfind("_P-"), ref_id.rfind("_UP-"))
    return ref_id if start < 0 else ref_id[start:]


@dataclass(frozen=True, slots=True)
class _RefKinds:
    """Which param-refs of an application can decide which parameters are active (a selector:
    the parameter of a choose or the count of a repeat, the source or the target of an assign),
    and which can be on the right side of a parameter calculation (what it computes from) or on
    its left side, told by :func:`_ref_tail`: of a module instance, the tail of its definition's
    ref, whatever the instances there are."""

    selectors: frozenset[str]
    computed: frozenset[str]
    # Those on the left side of a calculation (what it computes).
    left: frozenset[str] = frozenset()
    # Those whose value can change which allocating module instances the tree makes.
    allocation: frozenset[str] = frozenset()
    # What computing told of each ref asked for (searches ask for thousands, again and again).
    computing_refs: dict[str, bool] = field(
        default_factory=dict[str, bool], compare=False
    )
    # Whether the device keeps no copy of the parameter of each local ref asked for (see
    # _copies_first).
    no_copy_refs: dict[str, bool] = field(
        default_factory=dict[str, bool], compare=False
    )

    def selector(self, ref_id: str) -> bool:
        return _ref_tail(ref_id) in self.selectors

    def computed_from(self, ref_id: str) -> bool:
        return _ref_tail(ref_id) in self.computed

    def allocating(self, ref_id: str) -> bool:
        return _ref_tail(ref_id) in self.allocation

    def computing(self, ref_id: str) -> bool:
        found = self.computing_refs.get(ref_id)
        if found is None:
            found = self.computing_refs[ref_id] = _ref_tail(ref_id) in self.left
        return found


def _ref_kinds(ui: DynamicUI) -> _RefKinds:
    """The :class:`_RefKinds` of the application of ``ui`` (of the last few)."""
    from xknxeditor.namespaces.intermediate import Assign, Repeat

    indexer = ui.indexer
    for seen, kinds in _REF_KINDS:
        if seen is indexer:
            return kinds
    selectors = set(ui.selector_param_refs)
    stack: list[object] = [
        getattr(getattr(ui, "_app", None), "dynamic", None),
        *(definition.dynamic for definition in indexer.module_defs.values()),
    ]
    while stack:
        element = stack.pop()
        if element is None:
            continue
        if isinstance(element, Assign):
            selectors.add(element.target_param_ref_ref)
            if element.source_param_ref_ref is not None:
                selectors.add(element.source_param_ref_ref)
            continue
        if isinstance(element, Repeat) and element.parameter_ref_id:
            selectors.add(element.parameter_ref_id)
        when = getattr(element, "when", None)
        if when:
            # A choose: its parameter, and the content of each branch.
            choose = getattr(element, "param_ref_id", None)
            if choose:
                selectors.add(choose)
            stack.extend(when)
        stack.extend(getattr(element, "choice", None) or [])
    kinds = _RefKinds(
        frozenset(_ref_tail(ref) for ref in selectors),
        frozenset(
            _ref_tail(ref)
            for ref in indexer.parameter_refs
            if indexer.calculations_for_r(ref)
        ),
        frozenset(
            _ref_tail(ref)
            for ref in indexer.parameter_refs
            if indexer.calculations_for_l(ref)
        ),
        frozenset(_ref_tail(ref) for ref in ui.allocation_param_refs),
    )
    _REF_KINDS.insert(0, (indexer, kinds))
    del _REF_KINDS[4:]
    return kinds


# The kinds of param-refs of the last few applications (see _ref_kinds).
_REF_KINDS: list[tuple[object, _RefKinds]] = []


def _guessed_sources(
    ui: DynamicUI, values: Mapping[str, str]
) -> tuple[list[str], set[str]]:
    """The settings of ``values`` the device keeps no copy of that are on the left side of a
    calculation with settings on its right side the device keeps no copy of either and that
    ``values`` does not give, and those settings: what they are computed from."""
    indexer = ui.indexer
    kinds = _ref_kinds(ui)
    sources: list[str] = []
    targets: set[str] = set()
    computing = kinds.computing
    for ref_id in values:
        if not computing(ref_id):
            # On the left side of no calculation (most settings).
            continue
        local = ui.local_ref_id(ref_id)
        calculations = indexer.calculations_for_l(local)
        if not calculations or not _is_unstored(ui, ref_id):
            continue
        instance = _instance_of(ref_id, local)
        rights = {
            right
            for calculation in calculations
            for right in _qualified(
                [ref.ref_id for ref in calculation.rparameters.parameter_ref_ref],
                instance,
            )
            if right not in values and _is_unstored(ui, right)
        }
        if rights:
            sources.append(ref_id)
            targets |= rights
    return sources, targets


def _copies_first(ui: DynamicUI, refs: list[str]) -> list[str]:
    """``refs`` with those of parameters the device keeps a copy of first. A calculation runs
    from the side of the first of the refs it takes: one with a value read on its right side
    computes its left side from that value, also where a setting it computes the value from
    (an inferred switch) is among the refs too."""
    indexer = ui.indexer
    local_ref_id = ui.local_ref_id
    known = _ref_kinds(ui).no_copy_refs

    def no_copy(ref_id: str) -> bool:
        local = local_ref_id(ref_id)
        found = known.get(local)
        if found is None:
            ref = indexer.parameter_refs.get(local)
            found = known[local] = ref is not None and _keeps_no_copy(
                indexer.parameters.get(ref.ref_id)
            )
        return found

    return sorted(refs, key=no_copy)


def _shown_objects(ui: DynamicUI, sizes: Mapping[int, str] | None = None) -> set[int]:
    """The numbers of the group objects a UI shows; with ``sizes`` (number -> object size the
    device's table gives) not those of another size (the same object with another datapoint
    type)."""
    nodes = ui.ui()
    cache: _SearchCache | None = getattr(_SEARCH, "cache", None)
    shown = cache.objects_of(nodes) if cache is not None else _objects_of(nodes)
    if not sizes:
        return {number for number, _ in shown}
    numbers: set[int] = set()
    for number, object_size in shown:
        size = sizes.get(number)
        if size is None or object_size == size:
            numbers.add(number)
    return numbers


def _objects_of(nodes: Sequence[object]) -> list[tuple[int, str]]:
    """The number and the size of each group object the UI nodes ``nodes`` show."""
    from xknxeditor.prod.parser_v2.ui import UiComObject, UiParameterBlock, UiTab

    found: list[tuple[int, str]] = []
    stack: list[object] = list(nodes)
    while stack:
        node = stack.pop()
        if isinstance(node, UiComObject):
            found.append((node.number, node.object_size))
        elif isinstance(node, UiTab | UiParameterBlock):
            stack.extend(node.children)
    return found


def _shown_objects_split(
    ui: DynamicUI, sizes: Mapping[int, str], instance: str
) -> tuple[set[int], set[int]]:
    """:func:`_shown_objects` of ``ui`` with ``sizes``, those of other module instances and the
    application's apart from those of the module instance ``instance``."""
    from xknxeditor.prod.parser_v2.ui import UiComObject, UiParameterBlock, UiTab

    outside: set[int] = set()
    inside: set[int] = set()
    prefix = instance + "_"
    stack: list[object] = list(ui.ui())
    while stack:
        node = stack.pop()
        if isinstance(node, UiComObject):
            size = sizes.get(node.number) if sizes else None
            if size is None or node.object_size == size:
                (inside if node.ref_id.startswith(prefix) else outside).add(node.number)
        elif isinstance(node, UiTab | UiParameterBlock):
            stack.extend(node.children)
    return outside, inside


class _Evaluated(NamedTuple):
    """A UI a value of a module instance's setting was tried in for the memory (see
    :func:`_infer_from_memory`), with what it was seeded with: its module instances, the
    values of the application's scope and those of the value's instance."""

    instances: frozenset[tuple[str, str]]
    shared: Mapping[str, str]
    own: Mapping[str, str]
    ui: DynamicUI


def _top_instance(key: str, ids: Collection[str]) -> str | None:
    """The module instance of ``ids`` the application places itself that the (qualified) id
    ``key`` belongs to, or is; None when it belongs to none of them."""
    start = key.find("_MI-")
    if start < 0:
        return None
    end = key.find("_", start + 1)
    prefix = key if end < 0 else key[:end]
    return prefix if prefix in ids else None


class _InstanceValues:
    """Values split into those of each module instance the application places itself (with
    its instances' values) and the others (the application's scope), as a UI seeded with
    them makes the module instances ``instances``. Drops what ``evaluated`` holds that was
    seeded with other instances or other values of the application's scope. With ``kept``,
    the values tried in the search before (see :meth:`kept_key`)."""

    def __init__(
        self,
        values: Mapping[str, str],
        instances: Sequence[tuple[str, str]],
        evaluated: dict[tuple[str, str], _Evaluated],
        kept: _SearchCache | None = None,
    ) -> None:
        self.instances = frozenset(instances)
        self.ids = {instance_id for instance_id, _ in self.instances}
        self.shared: _ValueMap = {}
        self.own: dict[str, _ValueMap] = {}
        for key, value in values.items():
            instance = _top_instance(key, self.ids)
            if instance is None:
                self.shared[key] = value
            else:
                self.own.setdefault(instance, {})[key] = value
        # The instances with instances of their own.
        self.nested = {
            top
            for instance_id in self.ids
            if (top := _top_instance(instance_id, self.ids)) not in (None, instance_id)
        }
        self.kept = kept
        self._scope: frozenset[tuple[str, str]] | None = None
        alike: dict[int, bool] = {}
        for key, entry in list(evaluated.items()):
            same = alike.get(id(entry.shared))
            if same is None:
                same = alike[id(entry.shared)] = entry.shared == self.shared
            if same and entry.instances == self.instances:
                evaluated[key] = entry._replace(shared=self.shared)
            else:
                del evaluated[key]

    def kept_key(
        self, own: Mapping[str, str], ref_id: str
    ) -> tuple[object, ...] | None:
        """What the evaluation of a module instance with its values ``own`` (a value of its
        setting ``ref_id`` tried among them) depends on: those values, the instances and the
        values of the application's scope. Two UIs alike in it evaluate the instance alike
        (see :func:`_infer_from_memory`). None without ``kept``."""
        if self.kept is None:
            return None
        if self._scope is None:
            self._scope = frozenset(self.shared.items())
        return (ref_id, frozenset(own.items()), self.instances, self._scope)

    def instance(self, ref_id: str) -> str | None:
        """The module instance the setting ``ref_id`` belongs to, when the application places
        it itself, it has no instances of its own and values of it are given; None otherwise.
        A UI seeded with the values places the instances with values in the order the values
        give them first, then those it makes: with a value of such an instance added, it
        places them as it does without."""
        instance = _top_instance(ref_id, self.ids)
        if instance is None or instance in self.nested or instance not in self.own:
            return None
        return instance


def _contradicting_objects(
    ui: DynamicUI, linked: set[int], sizes: Mapping[int, str]
) -> set[int]:
    """Missing linked objects and shown objects whose size contradicts the device."""
    if not linked and not sizes:
        return set()
    shown = _shown_objects(ui)
    matching = _shown_objects(ui, sizes) if sizes else shown
    return (linked | shown) - matching


def _is_unstored(ui: DynamicUI, ref_id: str) -> bool:
    """Whether the device keeps no copy of a parameter: no memory, no property, not in a
    union; or of this ref of it, when another active ref sets its memory (see
    :func:`_shadowed`). One that a calculation computes from the values read is in the values
    already."""
    indexer = ui.indexer
    ref = indexer.parameter_refs.get(ui.local_ref_id(ref_id))
    parameter = indexer.parameters.get(ref.ref_id) if ref is not None else None
    return _keeps_no_copy(parameter) or _shadowed(ui, ref_id)


def _inferable(ui: DynamicUI, ref_id: str, parameter: UiParameter) -> bool:
    """Whether the search may try other values of a shown setting: the device keeps no copy
    of it (see :func:`_is_unstored`), or none the read gave (a property the device has not,
    see :meth:`_SearchCache.unread_refs`), and the user can change it. A read-only one keeps
    the value the product gives it."""
    if not _editable(parameter):
        return False
    if _is_unstored(ui, ref_id):
        return True
    cache: _SearchCache | None = getattr(_SEARCH, "cache", None)
    return cache is not None and ref_id in cache.unread_refs(ui)


def _editable(parameter: UiParameter) -> bool:
    """Whether the user can change a shown setting (a read-only one keeps its value)."""
    from xknxeditor.namespaces.intermediate.access_t import Access

    return parameter.access is Access.READ_WRITE


# The active refs of each parameter written after another active ref of it, per UI (the last
# few: a search asks again and again for the same UI).
_SHADOWED: list[tuple[DynamicUI, frozenset[str]]] = []


def _shadowed(ui: DynamicUI, ref_id: str) -> bool:
    """Whether an active ParameterRef of the application comes before an active hidden one with a
    fixed value (see :func:`_fixed_values`) of the same parameter in the order a download writes
    them (``parameter_ref_order``), or its union member before active ones of the union over
    all of its bits: those set the memory, so the device keeps no copy of this one's value,
    which can still decide what is shown."""
    for seen, shadowed in _SHADOWED:
        if seen is ui:
            return ref_id in shadowed
    from xknxeditor.prod.parser_v2.encode import parameter_ref_order

    indexer = ui.indexer
    program = getattr(ui, "_app", None)
    hidden: frozenset[str] = (
        _hidden_fixed(program, ui) if program is not None else frozenset()
    )
    actives = ui.active_parameter_ref_ids()
    by_parameter: dict[str, list[tuple[tuple[int, int], str]]] = {}
    candidates = _shadow_candidates(ui, hidden)
    # Only the refs that can be shadowed at all (a parameter with a hidden ref with a fixed
    # value among others, a union member with later ones): of thousands of active refs, few.
    for active in actives & candidates:
        ref = indexer.parameter_refs.get(active)
        if ref is not None and ref.ref_id:
            by_parameter.setdefault(ref.ref_id, []).append(
                (parameter_ref_order(active, ref.tag), active)
            )
    found: set[str] = set()
    for refs in by_parameter.values():
        ordered = [active for _order, active in sorted(refs)]
        for n, active in enumerate(ordered):
            if any(later in hidden for later in ordered[n + 1 :]):
                found.add(active)
    for refs in by_parameter.values():
        for _order, active in refs:
            # Bits no later member writes still hold this one's.
            later = ui.later_union_members(active) & actives
            if later and ui.union_member_covered(active, later):
                found.add(active)
    # A union of a module definition: each instance's members are written over by the later
    # members of the same instance.
    in_modules = frozenset(
        ref
        for ref in candidates
        if indexer.ref_owner.get(ref) is not None and ui.later_union_members(ref)
    )
    if in_modules:
        for active in actives:
            if (
                active in indexer.parameter_refs
                or ui.local_ref_id(active) not in in_modules
            ):
                continue
            later = ui.later_union_members(active) & actives
            if later and ui.union_member_covered(active, later):
                found.add(active)
    _SHADOWED.insert(0, (ui, frozenset(found)))
    del _SHADOWED[8:]
    return ref_id in found


def _shadow_candidates(ui: DynamicUI, hidden: frozenset[str]) -> frozenset[str]:
    """The param-refs of the application of ``ui`` that :func:`_shadowed` can find: of a
    parameter with several refs, one of them in ``hidden``, and union members with later
    members (of the last few applications). ``hidden`` is compared by its refs: each call
    of :func:`_hidden_fixed` makes a set of its own."""
    indexer = ui.indexer
    for seen, seen_hidden, candidates in _SHADOW_CANDIDATES:
        if seen is indexer and seen_hidden == hidden:
            return candidates
    refs_of: dict[str, list[str]] = {}
    for ref_id, ref in indexer.parameter_refs.items():
        if ref.ref_id:
            refs_of.setdefault(ref.ref_id, []).append(ref_id)
    found: set[str] = set()
    for refs in refs_of.values():
        if len(refs) > 1 and any(ref_id in hidden for ref_id in refs):
            found.update(refs)
    found.update(
        ref_id for ref_id in indexer.parameter_refs if ui.later_union_members(ref_id)
    )
    candidates = frozenset(found)
    _SHADOW_CANDIDATES.insert(0, (indexer, hidden, candidates))
    del _SHADOW_CANDIDATES[4:]
    return candidates


# The refs _shadowed can find, of the last few applications (see _shadow_candidates).
_SHADOW_CANDIDATES: list[tuple[object, frozenset[str], frozenset[str]]] = []


def _assigned_from(
    ui: DynamicUI, read: Mapping[str, str], inferred: Mapping[str, str]
) -> _ValueMap:
    """The values of the settings the device keeps no copy of that an Assign of ``ui`` copies
    into stored settings read (a "virtual" setting shown in their place): the value read, for
    a source of the same type. A union member the active members written after it write over
    in full (see :func:`_shadowed`) keeps no copy either: an Assign that copies it into one of
    those gives it the value read when its own type has that value (a member with fewer
    choices for the same bits). Where the targets of a source were read with different values
    (one of them assigned in another branch on the device), the value most of them hold."""
    indexer = ui.indexer
    votes: dict[str, Counter[str]] = {}
    for target, source in ui.assigned_from().items():
        value = read.get(target)
        if value is None or source in read or source in inferred:
            continue
        # A module instance's are qualified with the instance: the indexer knows them by
        # their local ids.
        target_ref = indexer.parameter_refs.get(ui.local_ref_id(target))
        source_ref = indexer.parameter_refs.get(ui.local_ref_id(source))
        if target_ref is None or source_ref is None:
            continue
        target_parameter = indexer.parameters.get(target_ref.ref_id)
        source_parameter = indexer.parameters.get(source_ref.ref_id)
        alike = getattr(source_parameter, "parameter_type", None) == getattr(
            target_parameter, "parameter_type", None
        )
        if (_keeps_no_copy(source_parameter) and alike) or (
            _shadowed(ui, source)
            and (alike or _type_has_value(indexer, source_parameter, value))
        ):
            votes.setdefault(source, Counter())[value] += 1
    found: _ValueMap = {}
    for source, counted in votes.items():
        ranked = counted.most_common(2)
        if len(ranked) == 1 or ranked[0][1] > ranked[1][1]:
            found[source] = ranked[0][0]
    return found


def _type_has_value(indexer: ApplicationIndexer, parameter: object, value: str) -> bool:
    """Whether the type of ``parameter`` has the value ``value``: one of its choices, or a
    number in its range."""
    from xknxeditor.namespaces.intermediate.parameter_type_t_type_number import (
        ParameterTypeTypeNumber,
    )
    from xknxeditor.namespaces.intermediate.parameter_type_t_type_restriction import (
        ParameterTypeTypeRestriction,
    )

    type_id = getattr(parameter, "parameter_type", None)
    parameter_type = indexer.parameter_types.get(type_id) if type_id else None
    kind = parameter_type.choice if parameter_type is not None else None
    if isinstance(kind, ParameterTypeTypeRestriction):
        return any(str(entry.value) == value for entry in kind.enumeration)
    if isinstance(kind, ParameterTypeTypeNumber):
        try:
            number = int(value)
        except ValueError:
            return False
        return kind.min_inclusive <= number <= kind.max_inclusive
    return False


def _written_over_read(
    application: Application,
    ui: DynamicUI,
    seeding: tuple[object, ...],
    segments: Mapping[str, bytes],
    values: Mapping[str, str],
    unknown: Collection[str],
    project_code_page: str | None,
    properties: Mapping[TypedPropertyKey, bytes],
    cancel: Callable[[], bool] | None = None,
) -> _ValueMap:
    """:func:`_written_over_values`, read once within a search for the same UI (by how it
    was ``seeding``: the same values seed the same UI), memory, properties, values and
    unknown parameters."""
    cache = _search_cache(application)
    if cache is None or not unknown:
        return _written_over_values(
            application,
            ui,
            segments,
            values,
            unknown,
            project_code_page,
            properties,
            cancel,
        )
    key = (
        seeding,
        project_code_page,
        frozenset(segments.items()),
        frozenset(properties.items()),
        frozenset(values.items()),
        frozenset(unknown),
    )
    if key in cache.written_over:
        return dict(cache.get(cache.written_over, key))
    found = _written_over_values(
        application,
        ui,
        segments,
        values,
        unknown,
        project_code_page,
        properties,
        cancel,
    )
    cache.put(cache.written_over, key, dict(found), cache.WRITTEN_OVER)
    return found


def _written_over_values(
    application: Application,
    ui: DynamicUI,
    segments: Mapping[str, bytes],
    values: Mapping[str, str],
    unknown: Collection[str],
    project_code_page: str | None,
    properties: Mapping[TypedPropertyKey, bytes],
    cancel: Callable[[], bool] | None = None,
) -> _ValueMap:
    """The values of the active shown union members that a later active member writes over
    in part (see :meth:`DynamicUI.later_union_members`), read as no value of theirs: the
    value whose bytes, written in ``ui`` with ``values``, are those of ``segments`` (memory)
    and ``properties`` (property members). A later member the value itself shows (a switch
    whose "yes" shows an option stored in one of its bits) is written with the value the
    memory holds for it; so a member whose bytes hold a later member's value, with no later
    member active, takes the value that shows one whose value they are (a "role" whose
    "slave" shows the slave's type on the same bits). A member with no byte the device was
    read at stays unknown. Raises :class:`_Cancelled` once ``cancel`` says so."""
    if not unknown:
        return {}
    from xknxeditor.prod.parser_v2.activation import shown_parameters, values_to_try

    lost = set(unknown)
    actives = ui.active_parameter_ref_ids()
    shown: Mapping[str, UiParameter] | None = None
    cells: Mapping[_Cell, Collection[str]] = {}
    property_cells: Mapping[tuple[TypedPropertyKey, int], Collection[str]] = {}
    found: _ValueMap = {}
    for ref_id in actives:
        ref = ui.indexer.parameter_refs.get(ref_id)
        if ref is None or ref.ref_id not in lost:
            continue
        later = ui.later_union_members(ref_id)
        if not later:
            continue
        # A member the active later ones write over in full keeps no bit of its own (see
        # _shadowed). With none active, of one later ones can write over in full only a
        # value a choose on it tests can show one.
        tested: tuple[str, ...] | None = None
        if later & actives:
            if ui.union_member_covered(ref_id, later & actives):
                continue
        elif ui.union_member_covered(ref_id, later):
            tested = ui.tested_values(ref_id)
            if not tested:
                continue
        if shown is None:
            shown = shown_parameters(ui.ui())
            cells = ui.stored_parameter_cells()
            property_cells = ui.stored_property_layout().cells
        parameter = shown.get(ref_id)
        if parameter is None:
            continue
        own = [
            cell
            for cell, refs in cells.items()
            if ref_id in refs and cell[1] < len(segments.get(cell[0], b""))
        ]
        own_properties = [
            cell
            for cell, refs in property_cells.items()
            if ref_id in refs and cell[1] < len(properties.get(cell[0], b""))
        ]
        if not own and not own_properties:
            # Nothing the device was read at holds a bit of it: no value can be told.
            continue
        if tested is not None and not _later_member_can_hold(
            application,
            ui,
            ref_id,
            ref.ref_id,
            later,
            segments,
            values,
            project_code_page,
            own,
        ):
            # No later member that a value shows can hold the bits read: none fits.
            continue
        # Several values may fit the bits left; the one already given (a search's trial)
        # stays when it fits.
        given = values.get(ref_id)
        candidates = values_to_try(parameter, "")
        if tested is not None:
            candidates = [value for value in candidates if value in tested]
        if given is not None:
            candidates = [given, *(value for value in candidates if value != given)]

        # Of a wide range only some values are tried: then those the bits the later members
        # leave give, with each setting of the bits they write.
        readings = (
            partial(
                _readings_under, application, ui, ref.ref_id, later & actives, segments
            )
            if tested is None
            else None
        )
        for value in _then_read(candidates, readings):
            _check(cancel)
            trial = {**values, ref_id: value}
            seeded = _seeded(application, trial, project_code_page)
            if seeded is None:
                continue
            if (
                not seeded.later_union_members(ref_id)
                & seeded.active_parameter_ref_ids()
            ):
                continue
            behind = _later_members_read(seeded, ref_id, segments, trial)
            if behind and any(
                seeded.get_value(ref) != value for ref, value in behind.items()
            ):
                # Seeded with the values they have already, the UI would be this one again.
                seeded = _seeded(application, {**trial, **behind}, project_code_page)
                if seeded is None:
                    continue
            memory = seeded.encode_to_memory()
            written = seeded.encode_to_typed_properties() if own_properties else {}
            if all(
                memory.get(segment, b"")[offset : offset + 1]
                == segments[segment][offset : offset + 1]
                for segment, offset in own
            ) and all(
                written.get(key, b"")[offset : offset + 1]
                == properties[key][offset : offset + 1]
                for key, offset in own_properties
            ):
                found[ref_id] = value
                break
    return found


def _then_read(
    candidates: list[str], readings: Callable[[], list[str]] | None
) -> Iterator[str]:
    """``candidates``, then (computed only when they are used up) the values ``readings``
    gives that are not among them."""
    yield from candidates
    if readings is not None:
        yield from (value for value in readings() if value not in candidates)


# The bits of a union member a later member writes over that are tried with each setting at most
# (see _readings_under).
_COVERED_BITS = 4


def _readings_under(
    application: Application,
    ui: DynamicUI,
    parameter_id: str,
    later: Collection[str],
    segments: Mapping[str, bytes],
) -> list[str]:
    """The values of the application's union member ``parameter_id`` in memory that ``ui``
    decodes from ``segments`` with the bits of it the members of the param-refs ``later``
    write set each way (``_COVERED_BITS`` of them at most): what it held before they were
    written over it."""
    layout = _memory_union_bits(application, ui.indexer)
    own = layout.get(parameter_id)
    if own is None:
        return []
    segment, start, size = own
    data = segments.get(segment)
    if data is None or size is None:
        return []
    covered: set[int] = set()
    for ref in later:
        local = ui.indexer.parameter_refs.get(ui.local_ref_id(ref))
        other = layout.get(local.ref_id) if local is not None else None
        if other is None or other[0] != segment:
            continue
        _segment, other_start, other_size = other
        if other_size is None:
            return []
        covered.update(
            range(max(start, other_start), min(start + size, other_start + other_size))
        )
    bits = sorted(covered)
    if not bits or len(bits) > _COVERED_BITS or bits[-1] // 8 >= len(data):
        return []
    found: list[str] = []
    for setting in range(1 << len(bits)):
        variant = bytearray(data)
        for n, bit in enumerate(bits):
            # The first bit of a byte is its most significant one.
            mask = 0x80 >> (bit % 8)
            if setting >> n & 1:
                variant[bit // 8] |= mask
            else:
                variant[bit // 8] &= ~mask & 0xFF
        value = ui.decode_stored_parameters(
            {**segments, segment: bytes(variant)}, {}
        ).get(parameter_id)
        if value is not None and value not in found:
            found.append(value)
    return found


def _memory_union_bits(
    application: Application, indexer: ApplicationIndexer
) -> Mapping[str, tuple[str, int, int | None]]:
    """For each member of the application's unions in memory, its code segment, its first bit
    in it (eight per byte, the most significant first) and its width in bits (``None``:
    unknown); of the last few applications."""
    from xknxeditor.namespaces.intermediate.application_program_static_t_parameters_union import (
        ApplicationProgramStaticParametersUnion,
    )
    from xknxeditor.namespaces.intermediate.memory_union_t import MemoryUnion
    from xknxeditor.prod.parser_v2.encode import type_size_in_bit

    program = application.program
    for seen, layout in _MEMORY_UNION_BITS:
        if seen is program:
            return layout
    found: dict[str, tuple[str, int, int | None]] = {}
    parameters = program.static.parameters
    for item in parameters.choice if parameters is not None else []:
        if not isinstance(item, ApplicationProgramStaticParametersUnion):
            continue
        storage = item.choice
        if not isinstance(storage, MemoryUnion):
            continue
        base = storage.offset * 8 + storage.bit_offset
        for member in item.parameter:
            parameter_type = indexer.parameter_types.get(member.parameter_type)
            size = (
                type_size_in_bit(parameter_type.choice)
                if parameter_type is not None
                else None
            )
            found[member.id] = (
                storage.code_segment,
                base + (member.offset or 0) * 8 + (member.bit_offset or 0),
                size or None,
            )
    _MEMORY_UNION_BITS.insert(0, (program, found))
    del _MEMORY_UNION_BITS[4:]
    return found


# The union members in memory of the last few programs (see _memory_union_bits).
_MEMORY_UNION_BITS: list[tuple[object, Mapping[str, tuple[str, int, int | None]]]] = []


def _later_member_can_hold(
    application: Application,
    ui: DynamicUI,
    ref_id: str,
    parameter_id: str,
    later: Collection[str],
    segments: Mapping[str, bytes],
    values: Mapping[str, str],
    project_code_page: str | None,
    own: Collection[tuple[str, int]],
) -> bool:
    """Whether a value of the application's union member ``parameter_id`` (of the param-ref
    ``ref_id``) can show one of the members of the param-refs ``later`` (written after it over
    all of its bits) whose bits hold those of ``segments``, the bytes ``own`` of it compared,
    with ``values``. False only when that cannot be:

    - no other parameter writes its bits (no module, no parameter outside the union), and each
      later member writes all of them;
    - the value of a member comes from ``values`` or its default alone (no Assign sets
      ``ref_id`` or a later member or copies ``ref_id``, no calculation of it or of
      ``ref_id``, no module definition);
    - each later member either has a restricted type whose choices (from ``values`` and its
      default too) have other bits there, with any setting of its bits around them (see
      :func:`_choice_with_bits`); or it is not active with ``values``, and ``ref_id`` decides
      nothing on the way to it (see :func:`_deciding`).

    Whatever its value, the last later member active writes all of the bits then, with other
    bits than those read: the bytes differ."""
    indexer = ui.indexer
    if indexer.module_defs:
        return True
    local = ui.local_ref_id(ref_id)
    if ui.has_assigns:
        targets, sources = _assign_links(ui)
        # An Assign that sets the member or a later one, or copies the member's value into
        # another setting (which can decide whether a later one is shown): the values are
        # not those of ``values`` alone.
        if local in sources or any(
            ui.local_ref_id(ref) in targets for ref in (ref_id, *later)
        ):
            return True
    if indexer.calculations_for_l(local) or indexer.calculations_for_r(local):
        return True
    layout = _memory_union_bits(application, indexer)
    mine = layout.get(parameter_id)
    if mine is None:
        return True
    segment, start, size = mine
    data = segments.get(segment)
    if size is None or data is None or (start + size + 7) // 8 > len(data):
        return True
    compared = set(own)
    if any(
        (segment, byte) not in compared
        for byte in range(start // 8, (start + size + 7) // 8)
    ):
        return True
    if _memory_writers_over(application, indexer, segment, start, size) != frozenset(
        {_union_of(application, parameter_id)}
    ):
        return True
    raw = _bits_of(data, start, size)
    holding: list[str] = []
    for other_ref in sorted(later):
        ref = indexer.parameter_refs.get(ui.local_ref_id(other_ref))
        parameter = indexer.parameters.get(ref.ref_id) if ref is not None else None
        other = layout.get(ref.ref_id) if ref is not None else None
        if ref is None or parameter is None or other is None:
            return True
        other_segment, other_start, other_size = other
        if (
            other_size is None
            or other_segment != segment
            or other_start > start
            or other_start + other_size < start + size
        ):
            return True
        if indexer.calculations_for_l(ref.id) or indexer.calculations_for_r(ref.id):
            return True
        if _member_can_hold(
            application,
            indexer,
            parameter,
            (ref.value, values.get(other_ref)),
            other_size,
            start - other_start,
            size,
            raw,
        ):
            holding.append(ref.id)
    if not holding:
        return False
    try:
        seeded = _seeded(application, values, project_code_page)
    except AllocatorOverflow:
        return True
    if seeded is None:
        return True
    actives = seeded.active_parameter_ref_ids()
    for member in holding:
        deciding = _deciding(application, ui, member)
        if member in actives or deciding is None or local in deciding:
            return True
    return False


# The param-refs the Assigns of an application write and those they copy from, per indexer of
# the last few applications searched (see _assign_links).
_ASSIGN_LINKS: list[tuple[object, tuple[frozenset[str], frozenset[str]]]] = []


def _assign_links(ui: DynamicUI) -> tuple[frozenset[str], frozenset[str]]:
    """The param-refs any Assign of the application writes, and those any Assign copies from
    (whatever the values select)."""
    from xknxeditor.namespaces.intermediate import Assign

    indexer = ui.indexer
    for seen, known in _ASSIGN_LINKS:
        if seen is indexer:
            return known
    targets: set[str] = set()
    sources: set[str] = set()
    stack: list[object] = [getattr(getattr(ui, "_app", None), "dynamic", None)]
    while stack:
        element = stack.pop()
        if element is None:
            continue
        if isinstance(element, Assign):
            targets.add(element.target_param_ref_ref)
            if element.source_param_ref_ref is not None:
                sources.add(element.source_param_ref_ref)
            continue
        stack.extend(getattr(element, "when", None) or [])
        stack.extend(getattr(element, "choice", None) or [])
    known = (frozenset(targets), frozenset(sources))
    _ASSIGN_LINKS.insert(0, (indexer, known))
    del _ASSIGN_LINKS[4:]
    return known


def _member_can_hold(
    application: Application,
    indexer: ApplicationIndexer,
    parameter: object,
    given: tuple[object, ...],
    type_size: int,
    at: int,
    size: int,
    raw: int,
) -> bool:
    """Whether the union member ``parameter`` (``type_size`` bits) can write the bits ``raw``
    (``size`` of them) from its bit ``at`` on: a type other than a restricted one, a value of
    ``given`` (those of its param-ref) or its default that is none of its choices, or a choice
    with those bits (see :func:`_choice_with_bits`)."""
    from xknxeditor.namespaces.intermediate.parameter_type_t_type_restriction import (
        ParameterTypeTypeRestriction,
    )

    type_id = getattr(parameter, "parameter_type", None)
    parameter_type = indexer.parameter_types.get(type_id) if type_id else None
    if type_id is None or parameter_type is None:
        return True
    if not isinstance(parameter_type.choice, ParameterTypeTypeRestriction):
        return True
    for value in (*given, getattr(parameter, "value", None)):
        if value is not None and not _type_has_value(indexer, parameter, str(value)):
            return True
    return _choice_with_bits(application, indexer, type_id, type_size, at, size, raw)


def _deciding(
    application: Application, ui: DynamicUI, local_ref_id: str
) -> frozenset[str] | None:
    """The param-refs (local) whose values can decide whether the application's param-ref
    ``local_ref_id`` is active: the selectors on the way to its placements, and what decides
    whether those are active (a choose selects nothing while its parameter is not active),
    with the siblings of a union member among them (a choose on a member renders nothing
    while a sibling is the one reached). ``None`` when a block heading is among them (active
    wherever its block is shown, which the selectors do not tell). Of the last few
    applications."""
    indexer = ui.indexer
    known = next((cache for seen, cache in _DECIDING if seen is indexer), None)
    if known is None:
        known = dict[str, frozenset[str] | None]()
        _DECIDING.insert(0, (indexer, known))
        del _DECIDING[4:]
    if local_ref_id in known:
        return known[local_ref_id]
    siblings = _union_sibling_refs(application, indexer)
    headings = _block_headings(application)
    seen: set[str] = set()
    pending = list(ui.parameter_gates(local_ref_id))
    found: frozenset[str] | None = None
    if local_ref_id not in headings:
        while pending:
            gate = pending.pop()
            if gate in seen:
                continue
            if gate in headings:
                break
            seen.add(gate)
            pending.extend(ui.parameter_gates(gate))
            pending.extend(siblings.get(gate, ()))
        else:
            found = frozenset(seen)
    known[local_ref_id] = found
    return found


# What decides whether a param-ref is active, per indexer, of the last few (see _deciding).
_DECIDING: list[tuple[object, dict[str, frozenset[str] | None]]] = []


def _block_headings(application: Application) -> frozenset[str]:
    """The param-refs that head a parameter block of the application (its ``ParamRefId``):
    active while the block is shown. Of the last few applications."""
    from xknxeditor.namespaces.intermediate import ComObjectParameterBlock

    program = application.program
    for seen, known in _BLOCK_HEADINGS:
        if seen is program:
            return known
    found: set[str] = set()
    pending: list[object] = [program.dynamic]
    while pending:
        elem = pending.pop()
        if isinstance(elem, ComObjectParameterBlock) and elem.param_ref_id:
            found.add(elem.param_ref_id)
        for name in ("choice", "when"):
            children = getattr(elem, name, None)
            if isinstance(children, list):
                pending.extend(cast("list[object]", children))
    headings = frozenset(found)
    _BLOCK_HEADINGS.insert(0, (program, headings))
    del _BLOCK_HEADINGS[4:]
    return headings


# The block headings of the last few programs (see _block_headings).
_BLOCK_HEADINGS: list[tuple[object, frozenset[str]]] = []


def _union_sibling_refs(
    application: Application, indexer: ApplicationIndexer
) -> Mapping[str, frozenset[str]]:
    """For each param-ref of a member of one of the application's unions (in memory or in a
    property), the param-refs of the other members of its union. Of the last few
    applications."""
    from xknxeditor.namespaces.intermediate.application_program_static_t_parameters_union import (
        ApplicationProgramStaticParametersUnion,
    )

    for seen, known in _UNION_SIBLING_REFS:
        if seen is indexer:
            return known
    refs_of: dict[str, list[str]] = {}
    for ref in indexer.parameter_refs.values():
        refs_of.setdefault(ref.ref_id, []).append(ref.id)
    found: dict[str, frozenset[str]] = {}
    parameters = application.program.static.parameters
    for item in parameters.choice if parameters is not None else []:
        if not isinstance(item, ApplicationProgramStaticParametersUnion):
            continue
        members = frozenset(
            ref for member in item.parameter for ref in refs_of.get(member.id, ())
        )
        for ref in members:
            found[ref] = members - {ref}
    _UNION_SIBLING_REFS.insert(0, (indexer, found))
    del _UNION_SIBLING_REFS[4:]
    return found


# The union siblings of the param-refs of the last few applications (see _union_sibling_refs).
_UNION_SIBLING_REFS: list[tuple[object, Mapping[str, frozenset[str]]]] = []


def _bits_of(data: bytes, start: int, size: int) -> int:
    """The ``size`` bits of ``data`` from bit ``start`` on (eight per byte, the most
    significant first)."""
    first, last = start // 8, (start + size + 7) // 8
    return (int.from_bytes(data[first:last], "big") >> (last * 8 - start - size)) & (
        (1 << size) - 1
    )


# The bits of a member around those compared that are tried with each setting at most (see
# _choice_with_bits).
_AROUND_BITS = 8


def _choice_with_bits(
    application: Application,
    indexer: ApplicationIndexer,
    type_id: str,
    type_size: int,
    at: int,
    size: int,
    raw: int,
) -> bool:
    """Whether a choice of the parameter type ``type_id`` (``type_size`` bits) has the bits
    ``raw`` (``size`` of them) from its bit ``at`` on; also when that cannot be told (more
    than ``_AROUND_BITS`` bits around them, a type that cannot be decoded). Of the last few
    programs."""
    from xknxeditor.prod.parser_v2.encode import (
        MemWrite,
        Writes,
        decode_memory_parameters,
    )

    program = application.program
    known = next((cache for seen, cache in _CHOICE_BITS if seen is program), None)
    if known is None:
        known = dict[tuple[str, int, int, int, int], bool]()
        _CHOICE_BITS.insert(0, (program, known))
        del _CHOICE_BITS[4:]
    key = (type_id, type_size, at, size, raw)
    found = known.get(key)
    if found is not None:
        return found
    around = type_size - size
    found = True
    if around <= _AROUND_BITS:
        # Each setting of the bits around in a field of its own, all decoded at once (the
        # decode keys them by the id given).
        width = (type_size + 7) // 8
        settings = 1 << around
        window = bytearray(width * settings)
        writes = Writes()
        for setting in range(settings):
            low = setting & ((1 << (type_size - at - size)) - 1)
            high = setting >> (type_size - at - size)
            field = (
                high << (type_size - at) | raw << (type_size - at - size) | low
            ) << (width * 8 - type_size)
            window[setting * width : (setting + 1) * width] = field.to_bytes(
                width, "big"
            )
            writes.mem.append(
                MemWrite("", setting * width, 0, str(setting), type_id, "")
            )
        try:
            decoded = decode_memory_parameters(
                program, indexer, {"": bytes(window)}, writes=writes
            )
        except Exception:
            decoded = None
        found = decoded is None or any(
            decoded.get(str(setting)) is not None for setting in range(settings)
        )
    known[key] = found
    return found


# Whether a choice of a type has some bits, per program, of the last few (see
# _choice_with_bits).
_CHOICE_BITS: list[tuple[object, dict[tuple[str, int, int, int, int], bool]]] = []


def _union_of(application: Application, parameter_id: str) -> int | None:
    """The position of the union in memory holding the parameter ``parameter_id`` among the
    application's parameters (``None``: none)."""
    return _memory_fields(application).unions.get(parameter_id)


def _memory_writers_over(
    application: Application,
    indexer: ApplicationIndexer,
    segment: str,
    start: int,
    size: int,
) -> frozenset[int | None]:
    """What writes any of the ``size`` bits from bit ``start`` on of the code segment
    ``segment``: the position of each union in memory (see :func:`_union_of`), ``None`` for
    a parameter outside a union or one of unknown size."""
    from xknxeditor.prod.parser_v2.encode import type_size_in_bit

    fields = _memory_fields(application)
    key = (segment, start, size)
    known = fields.writers.get(key)
    if known is not None:
        return known
    found: set[int | None] = set()
    for field_segment, field_start, type_id, union in fields.fields:
        if field_segment != segment:
            continue
        parameter_type = indexer.parameter_types.get(type_id)
        field_size = (
            type_size_in_bit(parameter_type.choice)
            if parameter_type is not None
            else None
        )
        if not field_size:
            found.add(None)
        elif field_start < start + size and start < field_start + field_size:
            found.add(union)
    known = frozenset(found)
    fields.writers[key] = known
    return known


class _MemoryFields(NamedTuple):
    """The parameters of a program in memory: code segment, first bit, type and the union
    each is in (``None``: none), the union of each union member, and what writes the bits
    asked for so far (see :func:`_memory_writers_over`)."""

    fields: list[tuple[str, int, str, int | None]]
    unions: dict[str, int]
    writers: dict[tuple[str, int, int], frozenset[int | None]]


def _memory_fields(application: Application) -> _MemoryFields:
    """The parameters of the application in memory (see :class:`_MemoryFields`); of the last
    few applications."""
    from xknxeditor.namespaces.intermediate.application_program_static_t_parameters_union import (
        ApplicationProgramStaticParametersUnion,
    )
    from xknxeditor.namespaces.intermediate.memory_parameter_t import MemoryParameter
    from xknxeditor.namespaces.intermediate.memory_union_t import MemoryUnion

    program = application.program
    for seen, known in _MEMORY_FIELDS:
        if seen is program:
            return known
    fields: list[tuple[str, int, str, int | None]] = []
    unions: dict[str, int] = {}
    parameters = program.static.parameters
    for position, item in enumerate(
        parameters.choice if parameters is not None else []
    ):
        if isinstance(item, ApplicationProgramStaticParametersUnion):
            storage = item.choice
            if not isinstance(storage, MemoryUnion):
                continue
            base = storage.offset * 8 + storage.bit_offset
            for member in item.parameter:
                unions[member.id] = position
                fields.append(
                    (
                        storage.code_segment,
                        base + (member.offset or 0) * 8 + (member.bit_offset or 0),
                        member.parameter_type,
                        position,
                    )
                )
        else:
            storage = item.choice
            if isinstance(storage, MemoryParameter):
                fields.append(
                    (
                        storage.code_segment,
                        storage.offset * 8 + storage.bit_offset,
                        item.parameter_type,
                        None,
                    )
                )
    known = _MemoryFields(fields, unions, {})
    _MEMORY_FIELDS.insert(0, (program, known))
    del _MEMORY_FIELDS[4:]
    return known


# The parameters in memory of the last few programs (see _memory_fields).
_MEMORY_FIELDS: list[tuple[object, _MemoryFields]] = []


def _later_members_read(
    ui: DynamicUI, ref_id: str, segments: Mapping[str, bytes], values: Mapping[str, str]
) -> _ValueMap:
    """The values the memory holds for the active later members of ``ref_id``'s union (see
    :meth:`DynamicUI.later_union_members`) that ``values`` gives none."""
    later = ui.later_union_members(ref_id) & ui.active_parameter_ref_ids()
    missing = [ref for ref in sorted(later) if ref not in values]
    if not missing:
        return {}
    parameters = {
        ref: local.ref_id
        for ref in missing
        if (local := ui.indexer.parameter_refs.get(ui.local_ref_id(ref))) is not None
    }
    # Only these are read (a decode of the whole memory lays out every field).
    decoded = ui.decode_memory_values(segments, set(parameters.values()))
    read: _ValueMap = {}
    for ref in missing:
        parameter = parameters.get(ref)
        value = decoded.get(parameter) if parameter is not None else None
        if value is not None:
            read[ref] = value
    return read


def _keeps_no_copy(parameter: object) -> bool:
    """Whether a parameter has no memory, no property and is no member of a union. One
    kept as an IoT point has neither: a memory and property read does not give it."""
    from xknxeditor.namespaces.intermediate.io_tpoint_parameter_t import (
        IoPointParameter,
    )

    storage = getattr(parameter, "choice", None)
    return isinstance(parameter, _plain_parameter_types()) and (
        storage is None or isinstance(storage, IoPointParameter)
    )


def _plain_parameter_types() -> tuple[type, ...]:
    """The types of a parameter that is no member of a union (asked for again and again: the
    imports looked up once)."""
    if not _PLAIN_PARAMETER_TYPES:
        from xknxeditor.namespaces.intermediate.application_program_static_t_parameters_parameter import (
            ApplicationProgramStaticParametersParameter,
        )
        from xknxeditor.namespaces.intermediate.module_def_static_t_parameters_parameter import (
            ModuleDefStaticParametersParameter,
        )

        _PLAIN_PARAMETER_TYPES.extend(
            (
                ApplicationProgramStaticParametersParameter,
                ModuleDefStaticParametersParameter,
            )
        )
    return tuple(_PLAIN_PARAMETER_TYPES)


_PLAIN_PARAMETER_TYPES: list[type] = []


def _fixed_values(application: Application, ui: DynamicUI) -> _ValueMap:
    """The values the application fixes for settings the device stores but nobody edits
    (local param-ref -> value): a hidden setting whose references each carry their own value,
    which tells the device what a setting it keeps no copy of chose (e.g. the datapoint type
    of a status value, the kind of a button function). References an assign or a calculation
    writes are left out, their value is not the fixed one."""
    return _without_editable(
        application.program, _program_fixed_values(application.program, ui)
    )


def _without_editable(program: object, values: Mapping[str, str]) -> _ValueMap:
    cache: _SearchCache | None = getattr(_SEARCH, "cache", None)
    editable = (
        cache.editable_parameter_refs
        if cache is not None and cache.application.program is program
        else frozenset[str]()
    )
    return {ref: value for ref, value in values.items() if ref not in editable}


def _program_fixed_values(program: object, ui: DynamicUI) -> _ValueMap:
    """:func:`_fixed_values` of the application program ``program``."""
    from xknxeditor.namespaces.intermediate import Assign
    from xknxeditor.namespaces.intermediate.access_t import Access

    indexer = ui.indexer
    assigned: set[str] = set()
    stack: list[object] = [
        getattr(program, "dynamic", None),
        *(definition.dynamic for definition in indexer.module_defs.values()),
    ]
    while stack:
        element = stack.pop()
        if isinstance(element, Assign):
            assigned.add(element.target_param_ref_ref)
            continue
        stack.extend(getattr(element, "choice", None) or [])
        stack.extend(getattr(element, "when", None) or [])
    fixed: _ValueMap = {}
    for ref_id, ref in indexer.parameter_refs.items():
        parameter = indexer.parameters.get(ref.ref_id)
        if (
            parameter is None
            or (ref.access or parameter.access) is not Access.NONE
            or ref_id in assigned
            or indexer.calculations_for_l(ref_id)
            or indexer.calculations_for_r(ref_id)
            or _keeps_no_copy(parameter)
        ):
            continue
        value = indexer.default_value(ref_id)
        if value is not None:
            fixed[ref_id] = value
    return fixed


# The hidden settings with a fixed value of the last programs decoded (see _hidden_fixed).
_HIDDEN: list[tuple[object, Mapping[str, str]]] = []


def _hidden_fixed(program: object, ui: DynamicUI) -> frozenset[str]:
    """The refs of the application program's hidden settings with a fixed value (see
    :func:`_fixed_values`): the product's data gives them, not the memory. The same set for
    the same program and search (a search asks for it with every UI it judges)."""
    cache: _SearchCache | None = getattr(_SEARCH, "cache", None)
    editable = (
        cache.editable_parameter_refs
        if cache is not None and cache.application.program is program
        else None
    )
    for seen, seen_editable, refs in _HIDDEN_REFS:
        if seen is program and seen_editable is editable:
            return refs
    refs = frozenset(_hidden_fixed_values(program, ui))
    _HIDDEN_REFS.insert(0, (program, editable, refs))
    del _HIDDEN_REFS[4:]
    return refs


# The refs of _hidden_fixed of the last programs, with the editable refs of their search.
_HIDDEN_REFS: list[tuple[object, object, frozenset[str]]] = []


def _hidden_fixed_values(program: object, ui: DynamicUI) -> Mapping[str, str]:
    """:func:`_hidden_fixed` with the value of each (local param-ref -> value)."""
    for n, (seen, values) in enumerate(_HIDDEN):
        if seen is program:
            _HIDDEN.insert(0, _HIDDEN.pop(n))
            return _without_editable(program, values)
    values = _program_fixed_values(program, ui)
    _HIDDEN.insert(0, (program, values))
    del _HIDDEN[4:]
    return _without_editable(program, values)


def _fixed_cells(
    ui: DynamicUI, fixed: _ValueMap, *, properties: bool = False
) -> set[_Cell]:
    """The bytes the active hidden settings with a fixed value (see :func:`_fixed_values`) take
    in ``ui``, also the ones they share with other settings (a few bits of a byte each); with
    ``properties`` those of properties too."""
    indexer = ui.indexer
    active_refs = ui.active_parameter_ref_ids()
    active = {ui.local_ref_id(ref_id) for ref_id in active_refs}
    parameters = {indexer.parameter_refs[ref].ref_id for ref in active & fixed.keys()}
    # A parameter another active reference of writes (an assign, a calculation) is left out.
    parameters -= {
        indexer.parameter_refs[ref].ref_id
        for ref in active - fixed.keys()
        if ref in indexer.parameter_refs
    }
    if not parameters:
        return set()
    refs = {
        ref_id
        for ref_id in active_refs
        if (local := ui.local_ref_id(ref_id)) in fixed
        and indexer.parameter_refs[local].ref_id in parameters
    }
    cells = {
        cell for cell, owners in ui.stored_parameter_cells().items() if owners & refs
    }
    if properties:
        # Those stored in a property, as cells of their own (see _property_cell).
        cells |= {
            cell for cell, owners in _property_owners(ui).items() if owners & refs
        }
    return cells


def _mismatches(
    ui: DynamicUI, parameter_segments: Mapping[str, bytes], cells: set[_Cell]
) -> int:
    """How many of the bytes ``cells`` the device holds otherwise than ``ui`` writes them
    (compared as written, so that the members of a union in a module instance count too)."""
    from xknxeditor.prod.errors import EncodingError

    if not cells:
        return 0
    try:
        encoded = ui.encode_to_memory()
    except (EncodingError, ValueError):
        return 0
    count = 0
    for segment_id, offset in cells:
        device = parameter_segments.get(segment_id)
        mine = encoded.get(segment_id)
        if (
            device is not None
            and mine is not None
            and offset < min(len(device), len(mine))
            and device[offset] != mine[offset]
        ):
            count += 1
    return count


def _differing_bits(
    ui: DynamicUI, parameter_segments: Mapping[str, bytes], cells: Collection[_Cell]
) -> int:
    """How many bits of the bytes ``cells`` the device holds otherwise than ``ui`` writes them,
    leaving out those the group communication tables write (see
    :meth:`_SearchCache.table_bits`). A byte no active setting writes holds the fill or the
    fixed value the download writes there (see :func:`_planned_memory`)."""
    from xknxeditor.prod.errors import EncodingError

    if not cells:
        return 0
    try:
        encoded = ui.encode_to_memory()
    except (EncodingError, ValueError):
        return 8 * len(cells)
    cache: _SearchCache | None = getattr(_SEARCH, "cache", None)
    tables = (
        cache.table_bits(ui)
        if cache is not None
        and any(cache.in_tables(segment_id) for segment_id, _offset in cells)
        else {}
    )
    fills = cache.segment_fills() if cache is not None else {}
    fixed_bytes = cache.fixed_bytes() if cache is not None else {}
    written: dict[str, bytes] | None = None
    count = 0
    for segment_id, offset in cells:
        device = parameter_segments.get(segment_id, b"")
        mine = encoded.get(segment_id, b"")
        if offset < min(len(device), len(mine)):
            own = mine[offset]
            fill = fills.get(segment_id, 0)
            fixed = fixed_bytes.get(segment_id, {})
            if fill or offset in fixed:
                if written is None:
                    written = ui.written_bit_mask()
                mask = written.get(segment_id, b"")
                if not (mask[offset] if offset < len(mask) else 0):
                    own = fixed.get(offset, fill)
            diff = (device[offset] ^ own) & ~tables.get((segment_id, offset), 0)
            count += diff.bit_count()
    return count


def _undecodable_cells(
    ui: DynamicUI, parameter_segments: Mapping[str, bytes], own: set[str]
) -> int:
    """How many bytes the parameters ``own`` take in ``ui`` whose memory is no value of their
    type: the device holds another setting there. A byte one of them shares with another
    setting (a few bits each) counts too."""
    if not own:
        return 0
    decoded = ui.decode_memory_parameters(parameter_segments)
    failed = {
        parameter_id for parameter_id in own if decoded.get(parameter_id, "") is None
    }
    if not failed:
        return 0
    return sum(1 for owners in ui.written_parameter_cells().values() if owners & failed)


def _fixed_clashes(
    uis: Mapping[str, DynamicUI],
    parameter_segments: Mapping[str, bytes],
    fixed: _ValueMap,
) -> dict[str, int]:
    """For configurations that show the same objects (a pair of buttons or two single ones, the
    datapoint types of a status value), how many bytes the device holds against each: of the
    hidden settings with a fixed value, the ones it holds otherwise than each writes them,
    compared on the bytes such settings take in any of them (a configuration that leaves the
    other one's bytes at their initial value counts those too, the device holds the other one's
    values there); and of the settings only some of them have, the ones whose memory is no
    value of the setting's type (e.g. a function selection the device holds another one's value
    in)."""
    cells: set[_Cell] = set()
    written: dict[str, set[str]] = {}
    for key, ui in uis.items():
        cells |= _fixed_cells(ui, fixed)
        # Every parameter written, also one that shares all of its bytes with others.
        written[key] = set[str]().union(*ui.written_parameter_cells().values())
    common: set[str] = set[str].intersection(*written.values()) if written else set()
    return {
        key: _mismatches(ui, parameter_segments, cells)
        + _undecodable_cells(ui, parameter_segments, written[key] - common)
        for key, ui in uis.items()
    }


def _infer_unstored(
    application: Application,
    values: Mapping[str, str],
    linked: set[int],
    sizes: Mapping[int, str],
    project_code_page: str | None,
    *,
    known: frozenset[str] = frozenset(),
    look_ahead: bool = True,
    dead: set[tuple[str, str]] | None = None,
    fixed: _ValueMap | None = None,
    segments: Mapping[str, bytes] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> _ValueMap:
    """Values for shown settings the device keeps no copy of, chosen to show more of the
    ``linked`` group objects (in their ``sizes``) than ``values`` alone.

    Every other value of each such setting (but those in ``known``) is tried; a setting takes
    the one that shows the most linked objects more (net of the ones it hides). Of several
    that show as many, it takes the one whose hidden settings with a ``fixed`` value hold that
    value in the memory ``segments`` read, then the one that shows the fewest objects that are
    not linked, then the first. Best first, each is taken that shows
    more together with those taken before it. When no value shows more, a value that shows
    other such settings is taken together with theirs if those show more (``look_ahead``: a
    channel whose own objects are not linked, but one behind a setting inside it; the first
    ``_LOOK_AHEAD_TRIES`` such values). Values
    that show no more linked objects and no other setting, or none that shows more, are added
    to ``dead`` and not tried again. Empty when nothing shows more.
    """
    from xknxeditor.prod.parser_v2.activation import shown_parameters, values_to_try

    ui = _seeded(application, values, project_code_page)
    assert ui is not None
    base = _shown_objects(ui, sizes) & linked
    if base == linked:
        return {}
    shown_settings = shown_parameters(ui.ui())
    # A trial value only adds settings of the instances it makes, which have no values yet:
    # seeding with the instances there are now is enough.
    instances = ui.get_module_instances()
    # A setting whose chooses hold group objects only: what another of its values shows is
    # told from the UI, once an evaluation of one of its values showed it alike.
    told = ShownObjects(application, ui, sizes, linked)

    def reveals_in(
        seeded: DynamicUI, parameters: Iterable[tuple[str, UiParameter]]
    ) -> bool:
        """Whether of the settings ``parameters`` ``seeded`` shows one is such a setting that
        is not shown now."""
        return any(
            ref_id not in shown_settings
            and ref_id not in known
            and seeded.local_ref_id(ref_id) in seeded.object_param_refs
            and _inferable(seeded, ref_id, parameter)
            for ref_id, parameter in parameters
        )

    # What values of module instances' settings tried one at a time show, told from UIs
    # seeded with a value tried in each of several instances (see _instance_trials).
    in_instances: dict[tuple[str, str], tuple[set[int], int, bool]] = {}

    def shown(trial: Mapping[str, str]) -> tuple[set[int], int, bool]:
        """The linked objects ``values`` with ``trial`` show, how many others, and whether
        they show such settings that are not shown now."""
        alone = next(iter(trial.items())) if len(trial) == 1 else None
        if alone is not None:
            guess = told.guess(*alone)
            if guess is not None:
                return guess
            found = in_instances.get(alone)
            if found is not None:
                return found
        seeded = _seeded(
            application,
            {**values, **trial},
            project_code_page,
            module_instances=instances,
        )
        assert seeded is not None
        objects = _shown_objects(seeded, sizes)
        reveals = reveals_in(seeded, shown_parameters(seeded.ui()).items())
        result = objects & linked, len(objects - linked), reveals
        if alone is not None:
            told.learn(*alone, seeded, result)
        return result

    def clashes(trials: Mapping[str, Mapping[str, str]]) -> dict[str, int]:
        """For trials that show the same objects, how many bytes of the hidden settings with a
        fixed value the device holds otherwise (see :func:`_fixed_clashes`)."""
        assert fixed is not None and segments is not None
        uis: dict[str, DynamicUI] = {}
        for key, trial in trials.items():
            _check(cancel)
            seeded = _seeded(
                application,
                {**values, **trial},
                project_code_page,
                module_instances=instances,
            )
            assert seeded is not None
            uis[key] = seeded
        return _fixed_clashes(uis, segments, fixed)

    # The settings tried, each with the values tried.
    tried: list[tuple[str, list[str]]] = []
    for ref_id, parameter in shown_settings.items():
        if (
            ref_id in values
            or ref_id in known
            or ui.local_ref_id(ref_id) not in ui.object_param_refs
            or not _inferable(ui, ref_id, parameter)
        ):
            continue
        current = ui.get_value(ref_id) or parameter.default_value
        tried.append((ref_id, values_to_try(parameter, current)))
    in_instances.update(
        _instance_trials(
            application,
            ui,
            values,
            instances,
            [
                (ref_id, candidate)
                for ref_id, candidates in tried
                if not told.tells(ref_id)
                for candidate in candidates
                if dead is None or (ref_id, candidate) not in dead
            ],
            sizes,
            linked,
            project_code_page,
            reveals_in,
            cancel,
        )
    )
    best: list[tuple[tuple[int, int], str, str]] = []
    neutral: list[tuple[str, str]] = []
    for ref_id, candidates in tried:
        gaining: list[tuple[int, int, str]] = []
        for candidate in candidates:
            _check(cancel)
            if dead is not None and (ref_id, candidate) in dead:
                continue
            try:
                objects, unlinked, reveals = shown({ref_id: candidate})
            except AllocatorOverflow:
                # More than the product has room for: no configuration of the device.
                if dead is not None:
                    dead.add((ref_id, candidate))
                continue
            gain = len(objects - base) - len(base - objects)
            if gain > 0:
                gaining.append((gain, -unlinked, candidate))
            elif objects == base and reveals:
                neutral.append((ref_id, candidate))
            elif dead is not None:
                dead.add((ref_id, candidate))
        if not gaining:
            continue
        top = max(gain for gain, _, _ in gaining)
        ties = [entry for entry in gaining if entry[0] == top]
        # Several values show the same objects (datapoint types of the same size, a pair of
        # buttons or two single ones): the hidden settings they come with tell them apart.
        clash: dict[str, int] = (
            clashes({candidate: {ref_id: candidate} for _, _, candidate in ties})
            if fixed and segments is not None and len(ties) > 1
            else {}
        )
        gain, fewest, value = max(
            ties, key=lambda entry: (-clash.get(entry[2], 0), entry[1])
        )
        best.append(((gain, fewest), ref_id, value))
    if best:
        # Settings that show the same objects (several channels each showing a shared
        # object) are not all taken: only the one that shows them first.
        best.sort(key=lambda entry: entry[0], reverse=True)
        (gain, _), first_ref, first_value = best[0]
        chosen: _ValueMap = {first_ref: first_value}
        covered = len(base) + gain
        for _, ref_id, value in best[1:]:
            _check(cancel)
            try:
                count = len(shown({**chosen, ref_id: value})[0])
            except AllocatorOverflow:
                # The settings share an allocator. Keep the ones that fit together.
                continue
            if count > covered:
                chosen[ref_id] = value
                covered = count
        return chosen
    if not look_ahead:
        return {}
    # Only the settings a neutral value shows are tried behind it.
    seen = known | shown_settings.keys()
    found: _ValueMap = {}
    found_count = len(base)
    for ref_id, candidate in neutral[:_LOOK_AHEAD_TRIES]:
        _check(cancel)
        nested = _infer_unstored(
            application,
            {**values, ref_id: candidate},
            linked,
            sizes,
            project_code_page,
            known=seen,
            look_ahead=False,
            fixed=fixed,
            segments=segments,
            cancel=cancel,
        )
        if not nested:
            # Nothing it shows shows more either.
            if dead is not None:
                dead.add((ref_id, candidate))
            continue
        trial = {ref_id: candidate, **nested}
        count = len(shown(trial)[0])
        if count > found_count:
            found, found_count = trial, count
        elif count == found_count and found and fixed and segments is not None:
            # As many shown either way (a pair of buttons or two single ones): the hidden
            # settings with a fixed value tell them apart.
            clash = clashes({"found": found, "trial": trial})
            if clash["trial"] < clash["found"]:
                found = trial
    if found:
        return found
    # Linked objects behind nested chooses on several such settings, each shown on its own (a
    # choose in a choose in a choose): none of them alone shows the objects, nor any other
    # setting, only all of them together. The first _LOOK_AHEAD_TRIES such changes at most.
    fewest = 0
    tries = 0
    for trial in _nested_values_to_try(
        ui, shown_settings, values, known, linked - base
    ):
        if tries == _LOOK_AHEAD_TRIES:
            break
        key = (_JOINT, repr(sorted(trial.items())))
        if dead is not None and key in dead:
            continue
        _check(cancel)
        tries += 1
        try:
            objects, unlinked, _reveals = shown(trial)
        except AllocatorOverflow:
            objects, unlinked = set[int](), 0
        count = len(objects)
        if count > found_count or (
            count == found_count and found and unlinked < fewest
        ):
            found, found_count, fewest = trial, count, unlinked
        elif count <= len(base) and dead is not None:
            dead.add(key)
    return found


def _instance_trials(
    application: Application,
    ui: DynamicUI,
    values: Mapping[str, str],
    instances: Sequence[tuple[str, str]],
    trials: Sequence[tuple[str, str]],
    sizes: Mapping[int, str],
    linked: set[int],
    project_code_page: str | None,
    reveals_in: Callable[[DynamicUI, Iterable[tuple[str, UiParameter]]], bool],
    cancel: Callable[[], bool] | None,
) -> dict[tuple[str, str], tuple[set[int], int, bool]]:
    """What ``ui`` (seeded with ``values``, making the module ``instances``) shows with each
    of ``trials`` (a setting of a module instance and a value for it) as
    :func:`_infer_unstored` tells it: the linked objects, how many others and whether
    ``reveals_in`` the settings it shows in the instance. Told for the settings of the
    instances the application places itself that have no instances of their own and values
    of their own given (see :class:`_InstanceValues`), where several such instances have
    values to try.

    An instance's evaluation reads only its own values and those of the application's
    scope, which reads none of an instance's (see
    :meth:`~xknxeditor.prod.parser_v2.dynamic.DynamicUI.decode_parameters_with_instance`):
    a UI seeded with a value tried in each of several instances shows in each of them what
    a UI seeded with that value alone shows there, and that UI shows outside the instance
    what ``ui`` does, its settings too. So the values are tried a value of each instance at a
    time. A UI that makes other instances, or more than the product has room for, tells none
    of its values (they are tried alone then)."""
    from xknxeditor.prod.parser_v2.activation import shown_parameters

    split = _InstanceValues(values, instances, {})
    by_instance: dict[str, list[tuple[str, str]]] = {}
    for ref_id, candidate in trials:
        instance = split.instance(ref_id)
        if instance is not None:
            by_instance.setdefault(instance, []).append((ref_id, candidate))
    found: dict[tuple[str, str], tuple[set[int], int, bool]] = {}
    if len(by_instance) < 2:
        return found
    outside: dict[str, set[int]] = {}
    for at in range(max(len(tried) for tried in by_instance.values())):
        together = {
            instance: tried[at]
            for instance, tried in by_instance.items()
            if at < len(tried)
        }
        if len(together) < 2:
            break
        _check(cancel)
        try:
            seeded = _seeded(
                application,
                {**values, **dict(together.values())},
                project_code_page,
                module_instances=instances,
            )
            assert seeded is not None
            if frozenset(seeded.get_module_instances()) != split.instances:
                continue
            parameters = shown_parameters(seeded.ui())
        except AllocatorOverflow:
            continue
        for instance, trial in together.items():
            if instance not in outside:
                outside[instance] = _shown_objects_split(ui, sizes, instance)[0]
            _, inside = _shown_objects_split(seeded, sizes, instance)
            objects = outside[instance] | inside
            prefix = instance + "_"
            found[trial] = (
                objects & linked,
                len(objects - linked),
                reveals_in(
                    seeded,
                    (
                        (ref_id, parameter)
                        for ref_id, parameter in parameters.items()
                        if ref_id.startswith(prefix)
                    ),
                ),
            )
    return found


# The first part of the ``dead`` entry of settings changed together (see _infer_unstored):
# no param-ref has this id.
_JOINT = ""


def _nested_values_to_try(
    ui: DynamicUI,
    shown: Mapping[str, UiParameter],
    values: Mapping[str, str],
    known: Collection[str],
    missing: Collection[int],
) -> list[_ValueMap]:
    """For the group objects ``missing`` that several selectors on the way to them decide, each
    a shown setting the device keeps no copy of (not in ``values`` or ``known``), those
    selectors changed together: every combination of their values (the values their chooses
    test first) that changes at least two of them, of each set of selectors once."""
    from itertools import islice, product

    from xknxeditor.prod.parser_v2.activation import values_to_try

    if not missing:
        return []
    objects_of = _objects_by_number(ui)
    seen: set[tuple[str, ...]] = set()
    found: list[_ValueMap] = []
    for number in sorted(missing):
        for ref_id in objects_of.get(number, ()):
            gates = tuple(
                sorted(
                    gate
                    for gate in _gates_of(ui, ref_id, ui.object_gates)
                    if gate in shown
                    and gate not in values
                    and gate not in known
                    and ui.local_ref_id(gate) in ui.object_param_refs
                    and _inferable(ui, gate, shown[gate])
                )
            )
            if len(gates) < 2 or gates in seen:
                continue
            seen.add(gates)
            options: list[list[str]] = []
            for gate in gates:
                current = ui.get_value(gate) or shown[gate].default_value
                options.append(
                    [
                        current,
                        *values_to_try(shown[gate], current, ui.tested_values(gate)),
                    ]
                )
            # The first combination is the values there are now.
            for combination in islice(product(*options), 1, _NESTED_COMBINATIONS):
                trial = {
                    gate: value
                    for gate, value, own in zip(
                        gates, combination, options, strict=True
                    )
                    if value != own[0]
                }
                if len(trial) > 1:
                    found.append(trial)
    return found


def _decode_once(
    ui: DynamicUI,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
) -> dict[str, str | None]:
    """One decode pass over the memory and properties against ``ui``: top-level parameters
    by id, module parameters by their instance's ref, ``None`` where the bytes are no value
    of the type."""
    decoded = ui.decode_stored_parameters(parameter_segments, property_values or {})
    decoded.update(
        ui.decode_module_parameters(parameter_segments, property_values or {})
    )
    return decoded


def _union_fit(
    ui: DynamicUI, decoded: Mapping[str, str | None]
) -> tuple[int, list[str]]:
    """How many members of unions a decode pass read a value of, and the (local) param-refs
    of those whose bytes it found no value of their type in."""
    from xknxeditor.namespaces.intermediate.union_parameter_t import UnionParameter

    indexer = ui.indexer

    def local_refs(key: str) -> list[str]:
        # A top-level parameter is reported by its id, a module parameter by its ref.
        if isinstance(indexer.parameters.get(key), UnionParameter):
            return _refs_of_parameters(indexer).get(key, [])
        local = ui.local_ref_id(key)
        ref = indexer.parameter_refs.get(local)
        parameter = indexer.parameters.get(ref.ref_id) if ref is not None else None
        return [local] if isinstance(parameter, UnionParameter) else []

    fitting = 0
    misfits: list[str] = []
    for key, value in decoded.items():
        refs = local_refs(key)
        if refs and value is None:
            misfits.extend(refs)
        elif refs:
            fitting += 1
    return fitting, misfits


def _infer_from_memory(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    values: Mapping[str, str],
    unknown: Collection[str],
    linked: set[int],
    sizes: Mapping[int, str],
    cancel: Callable[[], bool] | None = None,
    evaluated: dict[tuple[str, str], _Evaluated] | None = None,
) -> _ValueMap:
    """A value for a shown setting the device keeps no copy of that leads to a member of a
    union whose bytes are no value of its type, chosen so fewer union members do so (and no
    smaller share fits) without hiding a linked object: an inactive channel, whose memory
    holds what an inactive channel writes, is not taken for an active one. The settings that
    lead to the most such members are tried first, ``_MEMORY_TRIES`` values at most. Empty
    when no value does better, or when every union member's bytes fit.

    ``evaluated`` keeps the UIs a value of a module instance's setting is tried in, from one
    call to the next: a value tried before with the same values of the application's scope
    and of its own instance is not evaluated again (only the values of other instances
    differ, whose evaluation it does not change). Within a search, those an inference before
    tried with the same values of the application's scope are taken alike.

    The values of other module instances doing as well as the chosen one are taken with it
    where they fit together as they do alone (see :func:`_with_alike_values`).
    """
    from xknxeditor.prod.parser_v2.activation import shown_parameters, values_to_try

    if not unknown:
        return {}
    ui = _seeded(application, values, project_code_page)
    assert ui is not None
    fitting, misfits = _union_fit(
        ui, _decode_once(ui, parameter_segments, property_values)
    )
    if not misfits:
        return {}
    weight = Counter(gate for local in misfits for gate in ui.parameter_gates(local))
    candidates: list[tuple[int, str, str]] = []
    for ref_id, parameter in shown_parameters(ui.ui()).items():
        local = ui.local_ref_id(ref_id)
        if (
            ref_id in values
            or local not in weight
            or not _inferable(ui, ref_id, parameter)
        ):
            continue
        current = ui.get_value(ref_id) or parameter.default_value
        candidates += [
            (weight[local], ref_id, candidate)
            for candidate in values_to_try(parameter, current)
        ]
    candidates.sort(key=lambda entry: entry[0], reverse=True)
    base = _shown_objects(ui, sizes) & linked
    best: _ValueMap = {}
    fewest = len(misfits)
    share = fitting / (fitting + fewest)
    instances = ui.get_module_instances()
    split = (
        None
        if evaluated is None
        else _InstanceValues(
            values,
            instances,
            evaluated,
            _search_cache(application),
        )
    )
    # The values doing better than none, each with the union members it leaves with no value
    # of their type.
    doing_better: list[tuple[str, str, int]] = []
    tried = candidates[:_MEMORY_TRIES]
    # The UIs values still to try were seeded in together with one tried before (see
    # _tried_together), by the value.
    pending: dict[tuple[str, str], _Evaluated] = {}

    for at, (_, ref_id, candidate) in enumerate(tried):
        _check(cancel)
        instance = None if split is None else split.instance(ref_id)
        own: _ValueMap = {}
        kept_key: tuple[object, ...] | None = None
        if split is not None and instance is not None:
            own = {**split.own[instance], ref_id: candidate}
            kept_key = split.kept_key(own, ref_id)
        before = evaluated.get((ref_id, candidate)) if evaluated is not None else None
        if (before is None or before.own != own) and kept_key is not None:
            assert split is not None and split.kept is not None
            before = split.kept.memory_trial(kept_key)
        if (
            split is not None
            and instance is not None
            and before is not None
            and before.own == own
        ):
            # Tried in a round before, seeded alike but for other instances' values: that
            # UI's instance in this round's UI is what seeding this round's values with the
            # value evaluates to (see DynamicUI.decode_parameters_with_instance).
            outside, _ = _shown_objects_split(ui, sizes, instance)
            _, inside = _shown_objects_split(before.ui, sizes, instance)
            if not base <= outside | inside:
                continue
            decoded = ui.decode_parameters_with_instance(
                parameter_segments, property_values or {}, instance, before.ui
            )
            assert decoded is not None
            trial_fitting, trial_misfits = _union_fit(ui, decoded)
        elif (
            split is not None
            and evaluated is not None
            and instance is not None
            and (
                entry := _tried_together(
                    application,
                    values,
                    project_code_page,
                    instances,
                    split,
                    evaluated,
                    pending,
                    tried,
                    at,
                    own,
                )
            )
            is not None
        ):
            # Evaluated with values of other instances, as one seeded with the value alone
            # would be: kept as that one.
            evaluated[(ref_id, candidate)] = entry
            if kept_key is not None and split.kept is not None:
                split.kept.keep_memory_trial(kept_key, entry)
            outside, _ = _shown_objects_split(ui, sizes, instance)
            _, inside = _shown_objects_split(entry.ui, sizes, instance)
            if not base <= outside | inside:
                continue
            decoded = ui.decode_parameters_with_instance(
                parameter_segments, property_values or {}, instance, entry.ui
            )
            assert decoded is not None
            trial_fitting, trial_misfits = _union_fit(ui, decoded)
        else:
            seeded = _seeded(
                application, {**values, ref_id: candidate}, project_code_page
            )
            assert seeded is not None
            try:
                shown = _shown_objects(seeded, sizes)
                if (
                    split is not None
                    and evaluated is not None
                    and instance is not None
                    and frozenset(seeded.get_module_instances()) == split.instances
                ):
                    entry = _Evaluated(split.instances, split.shared, own, seeded)
                    evaluated[(ref_id, candidate)] = entry
                    if kept_key is not None and split.kept is not None:
                        split.kept.keep_memory_trial(kept_key, entry)
                if not base <= shown:
                    continue
                trial_fitting, trial_misfits = _union_fit(
                    seeded, _decode_once(seeded, parameter_segments, property_values)
                )
            except AllocatorOverflow:
                # More than the product has room for: no configuration of the device.
                continue
        total = trial_fitting + len(trial_misfits)
        if len(trial_misfits) < len(misfits) and (
            not total or trial_fitting / total >= share
        ):
            doing_better.append((ref_id, candidate, len(trial_misfits)))
        if len(trial_misfits) < fewest and (
            not total or trial_fitting / total >= share
        ):
            best, fewest = {ref_id: candidate}, len(trial_misfits)
            if not fewest:
                # Every union member fits: no value after it can do better.
                break
    return _with_alike_values(
        application,
        parameter_segments,
        property_values,
        project_code_page,
        values,
        ui,
        best,
        doing_better,
        _AlikeFit(len(misfits), fewest, share, base),
        sizes,
        cancel,
    )


def _tried_together(
    application: Application,
    values: Mapping[str, str],
    project_code_page: str | None,
    instances: Sequence[tuple[str, str]],
    split: _InstanceValues,
    evaluated: Mapping[tuple[str, str], _Evaluated],
    pending: dict[tuple[str, str], _Evaluated],
    tried: Sequence[tuple[int, str, str]],
    at: int,
    own: _ValueMap,
) -> _Evaluated | None:
    """The UI :func:`_infer_from_memory` evaluates the value ``tried[at]`` of a setting of a
    module instance in (with the values ``own`` of its instance; ``values`` split by
    ``split``, making the module ``instances``) where it was tried in no UI before
    (``evaluated``): seeded with it and with the first value still to try of each other
    instance that was tried in none either, as the values after it are then tried in it
    (``pending``, by the value). An instance's evaluation reads only its own values and
    those of the application's scope, which reads none of an instance's (see
    DynamicUI.decode_parameters_with_instance): each instance of it is what seeding the
    values with its value alone evaluates to. None where no other instance has such a
    value, or where the UI makes other instances or more than the product has room for
    (each value is tried alone then)."""
    _, ref_id, candidate = tried[at]
    found = pending.pop((ref_id, candidate), None)
    if found is not None:
        return found
    instance = split.instance(ref_id)
    others: dict[str, tuple[str, str, _ValueMap]] = {}
    for _, other_ref, other_value in tried[at + 1 :]:
        other = split.instance(other_ref)
        if (
            other is None
            or other == instance
            or other in others
            or (other_ref, other_value) in pending
        ):
            continue
        other_own = {**split.own[other], other_ref: other_value}
        before = evaluated.get((other_ref, other_value))
        if before is not None and before.own == other_own:
            continue
        other_key = split.kept_key(other_own, other_ref)
        if other_key is not None and split.kept is not None:
            kept = split.kept.memory_trials.get(other_key)
            if kept is not None and kept.own == other_own:
                continue
        others[other] = (other_ref, other_value, other_own)
    if not others:
        return None
    try:
        seeded = _seeded(
            application,
            {
                **values,
                ref_id: candidate,
                **{key: value for key, value, _ in others.values()},
            },
            project_code_page,
            module_instances=instances,
        )
        assert seeded is not None
        if frozenset(seeded.get_module_instances()) != split.instances:
            return None
    except AllocatorOverflow:
        return None
    for other_ref, other_value, other_own in others.values():
        pending[(other_ref, other_value)] = _Evaluated(
            split.instances, split.shared, other_own, seeded
        )
    return _Evaluated(split.instances, split.shared, own, seeded)


class _AlikeFit(NamedTuple):
    """How a round of :func:`_infer_from_memory` fits: the union members whose bytes are no
    value of their type before it, after its best value, the share of union members fitting
    before it and the linked objects shown before it."""

    misfits: int
    fewest: int
    share: float
    linked: set[int]


def _with_alike_values(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    values: Mapping[str, str],
    ui: DynamicUI,
    best: _ValueMap,
    tried: Sequence[tuple[str, str, int]],
    fit: _AlikeFit,
    sizes: Mapping[int, str],
    cancel: Callable[[], bool] | None,
) -> _ValueMap:
    """The best value of a round of :func:`_infer_from_memory` together with the values of
    other module instances that do as well alone (the first of each instance in the order
    ``tried`` gives them, each with the union members it leaves with no value of their type),
    when they do so together too: as many members fewer as each makes alone, no smaller share
    fitting and no linked object hidden. Otherwise the best value alone: the next rounds take
    the others one by one, and a value that only fits alone is not taken with another.

    One round so takes the same setting of every channel the memory shows it in, where one
    round per channel would take the same values one after another."""
    if len(best) != 1 or not fit.fewest:
        return best
    ids = {instance_id for instance_id, _ in ui.get_module_instances()}
    ((best_ref, _),) = best.items()
    first = _top_instance(best_ref, ids)
    if first is None:
        return best
    taken = {first}
    together = dict(best)
    for ref_id, candidate, misfits in tried:
        instance = _top_instance(ref_id, ids)
        if misfits != fit.fewest or instance is None or instance in taken:
            continue
        taken.add(instance)
        together[ref_id] = candidate
    if len(together) == 1:
        return best
    _check(cancel)
    try:
        seeded = _seeded(application, {**values, **together}, project_code_page)
        if seeded is None or not fit.linked <= _shown_objects(seeded, sizes):
            return best
        fitting, left = _union_fit(
            seeded, _decode_once(seeded, parameter_segments, property_values)
        )
    except AllocatorOverflow:
        return best
    total = fitting + len(left)
    each = fit.misfits - fit.fewest
    if len(left) > fit.misfits - each * len(together) or (
        total and fitting / total < fit.share
    ):
        return best
    return together


def _same_value(a: str, b: str) -> bool:
    """Whether two values of a setting are the same: as written, or as numbers."""
    if a == b:
        return True
    try:
        return float(a) == float(b)
    except ValueError:
        return False


def _gate_holds(
    ui: DynamicUI, gate: Gate, shown: Collection[str], active: Collection[str]
) -> bool:
    """Whether ``ui`` takes the branch the gate ``gate`` stands for (see
    :class:`~xknxeditor.prod.parser_v2.context.Gate`)."""
    from xknxeditor.prod.parser_v2.nodes.choose import satisfies

    if gate.needs_active and gate.param not in shown and gate.param not in active:
        return False
    value = ui.get_value(gate.param) or ""
    if gate.when is not None:
        return satisfies(gate.when, value)
    return not any(satisfies(test, value) for test in gate.unless)


def _infer_from_fixed(
    application: Application,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
    project_code_page: str | None,
    values: Mapping[str, str],
    linked: set[int],
    sizes: Mapping[int, str],
    fixed: _ValueMap,
    cancel: Callable[[], bool] | None = None,
    *,
    depth: int = 0,
) -> _ValueMap:
    """Values for shown settings the device keeps no copy of, read from the hidden settings
    with a fixed value (see :func:`_fixed_values`) their branches hold: a datapoint's type
    picks one of the references of a hidden setting the device stores (or one of the members
    of a union), each with its own value, so the value the memory holds names the branch, and
    with it the type.

    A setting whose branches' hidden settings the memory holds otherwise than its value now
    writes them takes the value whose branch has the most of them with the value held and
    none with another. Where several values have as many (the same value for several types),
    the one whose group objects have the sizes the device's table gives, when only one does.
    Taken together when they make fewer bytes of the hidden settings differ from the memory
    and hide no linked group object shown now; empty otherwise, or when nothing differs.
    ``values`` are decoded with no fixed values kept (each reference of a hidden setting of a
    module instance has the value the device holds); the application's own hidden settings
    are each read as if they were the one written. Where no selector's own branches name a
    value, one further out may (see :func:`_nested_from_fixed`; not in the corrections of a
    search, see :func:`_search`), with the selectors it shows named in turn (``depth``: how
    far out this already looks, ``_FIXED_NESTING`` at most).
    """
    from xknxeditor.prod.errors import EncodingError
    from xknxeditor.prod.parser_v2.activation import shown_parameters, values_to_try
    from xknxeditor.prod.parser_v2.nodes.choose import satisfies, tested_values

    if not fixed:
        return {}
    seeded = _seeded(application, values, project_code_page)
    assert seeded is not None
    # The hidden settings at the values the product fixes, as a download writes them.
    clean = {
        key: value
        for key, value in values.items()
        if seeded.local_ref_id(key) not in fixed
    }
    ui = _seeded(application, clean, project_code_page)
    assert ui is not None
    indexer = ui.indexer
    shown = shown_parameters(ui.ui())
    gating = {gate for local in fixed for gate in ui.parameter_gates(local)}
    selectors = {
        ref_id: parameter
        for ref_id, parameter in shown.items()
        if ref_id not in values
        and ui.local_ref_id(ref_id) in gating
        and _inferable(ui, ref_id, parameter)
    }
    if not selectors:
        return {}
    _check(cancel)
    try:
        written = ui.encode_to_memory()
    except (EncodingError, ValueError, AllocatorOverflow):
        return {}
    held = _held_values(application, ui, parameter_segments, property_values)
    stored = ui.stored_parameter_cells()
    # The settings stored at a byte the device holds otherwise than the UI writes it.
    owning: set[str] = set()
    for segment_id, mine in written.items():
        for offset in _offsets_differing(parameter_segments.get(segment_id, b""), mine):
            owning.update(stored.get((segment_id, offset), ()))
    if not any(ui.local_ref_id(owner) in fixed for owner in owning):
        # No byte of a hidden setting with a fixed value differs: no selector has a branch
        # to correct (the placements below are not looked for).
        return {}
    _check(cancel)
    active = ui.active_parameter_ref_ids()
    # Per selector and value, how many of the hidden settings its branch holds have the value
    # held and how many another; and the selectors whose branches' bytes differ.
    evidence: dict[str, dict[str, list[int]]] = {}
    differing: set[str] = set()
    # A qualified ref keeps the tail of its local one: only a ref with the tail of a hidden
    # setting with a fixed value is looked up (a large application places tens of thousands).
    tails: set[str] | None = {_ref_tail(local) for local in fixed}
    if any(tail in fixed for tail in tails or ()):
        tails = None  # a ref without a parameter's part in its id
    for ref_id, gates in _explored(application, ui, cancel):
        if not gates or (tails is not None and _ref_tail(ref_id) not in tails):
            continue
        local = ui.local_ref_id(ref_id)
        own = fixed.get(local)
        if own is None or not gates:
            continue
        inner = gates[-1]
        test = inner.when
        parameter = selectors.get(inner.param)
        if parameter is None or not all(
            _gate_holds(ui, gate, shown, active) for gate in gates[:-1]
        ):
            continue
        value = (
            held.get(indexer.parameter_refs[local].ref_id)
            if ref_id == local
            else values.get(ref_id)
        )
        if value is None:
            continue
        if ref_id in owning:
            differing.add(inner.param)
        current = ui.get_value(inner.param) or parameter.default_value
        # The values to try and the value now (counted too: one that fits as well is kept).
        allowed = [
            *values_to_try(parameter, current, ui.tested_values(inner.param)),
            current,
        ]
        # A default branch takes every value its choose tests for nothing else.
        taken = (
            [name for name in tested_values(test) if satisfies(test, name)]
            if test is not None
            else [
                name
                for name in allowed
                if not any(satisfies(other, name) for other in inner.unless)
            ]
        )
        counts = evidence.setdefault(inner.param, {})
        for name in taken:
            if name in allowed:
                tally = counts.setdefault(name, [0, 0])
                tally[0 if _same_value(value, own) else 1] += 1
    candidates: dict[str, set[str]] = {}
    for selector in differing:
        fitting = {
            name: fit
            for name, (fit, misfit) in evidence.get(selector, {}).items()
            if fit and not misfit
        }
        if not fitting:
            continue
        most = max(fitting.values())
        best = {name for name, fit in fitting.items() if fit == most}
        current = ui.get_value(selector) or selectors[selector].default_value
        if current not in best:
            candidates[selector] = best
    chosen: _ValueMap = {
        selector: next(iter(names))
        for selector, names in candidates.items()
        if len(names) == 1
    }
    ties = {selector: names for selector, names in candidates.items() if len(names) > 1}
    if ties and sizes:
        chosen.update(
            _sized(application, clean, project_code_page, sizes, ties, cancel)
        )

    def improves(chosen: _ValueMap) -> bool:
        """Whether ``chosen`` makes fewer bytes of the hidden settings differ from the memory
        and hides no linked group object shown now."""
        _check(cancel)
        try:
            trial = _seeded(application, {**clean, **chosen}, project_code_page)
            assert trial is not None
            if not _shown_objects(ui, sizes) & linked <= _shown_objects(trial, sizes):
                return False
            cells = _fixed_cells(ui, fixed) | _fixed_cells(trial, fixed)
            before = _mismatches(ui, parameter_segments, cells)
            after = _mismatches(trial, parameter_segments, cells)
        except AllocatorOverflow:
            # More than the product has room for: no configuration of the device.
            return False
        return after < before

    if chosen and improves(chosen):
        return chosen
    if depth == _FIXED_NESTING:
        return {}
    if getattr(_SEARCH, "nested", None) is False:
        # In a correction of a search (see _search).
        return {}
    # No selector names a branch whose own hidden settings fit: one further out may, whose
    # branches hold them behind selectors of their own the device keeps no copy of either
    # (the mode of a rocker, then the evaluation of its buttons). Those it shows are named by
    # their branches in turn, and taken together with it.
    chosen = _nested_from_fixed(
        application, ui, values, shown, active, selectors, owning, held, fixed, cancel
    )
    if not chosen:
        return {}
    try:
        chosen.update(
            _infer_from_fixed(
                application,
                parameter_segments,
                property_values,
                project_code_page,
                {**values, **chosen},
                linked,
                sizes,
                fixed,
                cancel,
                depth=depth + 1,
            )
        )
        # A selector the values taken together hide again (one further out picks another branch)
        # keeps the value it has: only the settings shown with them are taken.
        _check(cancel)
        together = _seeded(application, {**clean, **chosen}, project_code_page)
        assert together is not None
        visible = shown_parameters(together.ui())
    except AllocatorOverflow:
        return {}
    chosen = {key: value for key, value in chosen.items() if key in visible}
    if not chosen or not improves(chosen):
        return {}
    read: dict[str, tuple[str | None, str]] | None = getattr(
        _SEARCH, "read_further", None
    )
    if depth == 0 and read is not None:
        # What each setting had before and the value taken, for the end of the search (see
        # _unread_hidden).
        for key, value in chosen.items():
            read.setdefault(key, (values.get(key), value))
    return chosen


# How many selectors further out than the one a hidden setting with a fixed value sits behind
# _infer_from_fixed looks at most (each one with the selectors it shows named in turn).
_FIXED_NESTING = 3


def _nested_from_fixed(
    application: Application,
    ui: DynamicUI,
    values: Mapping[str, str],
    shown: Mapping[str, UiParameter],
    active: Collection[str],
    selectors: Mapping[str, UiParameter],
    owning: Collection[str],
    held: Mapping[str, str | None],
    fixed: _ValueMap,
    cancel: Callable[[], bool] | None,
) -> _ValueMap:
    """Values for the ``selectors`` (shown settings the device keeps no copy of) of
    :func:`_infer_from_fixed` whose branches hold hidden settings with a fixed value behind
    further selectors the device keeps no copy of, which are not shown yet: a branch fits a
    hidden setting when one of its places there has the value the device holds (``held``, or
    the instance's value in ``values``), whatever the selectors after it choose. A selector on
    the way to a hidden setting with a fixed value stored at a byte that differs (``owning``)
    takes the value whose branches fit the most such settings (those at bytes that differ),
    when that is one value only and it fits more than the value now; empty when none does."""
    from xknxeditor.prod.parser_v2.activation import values_to_try
    from xknxeditor.prod.parser_v2.nodes.choose import satisfies, tested_values

    indexer = ui.indexer

    def setting_of(ref_id: str) -> str:
        """The setting (of its instance) of the (qualified) param-ref ``ref_id``."""
        return ref_id[: ref_id.rindex("_R-")] if "_R-" in ref_id else ref_id

    # The hidden settings stored at a byte that differs: only they tell the branches apart.
    wrong = {setting_of(ref_id) for ref_id in owning}
    # Per selector and value, the hidden settings (each of each instance once) a branch fits.
    fitting: dict[str, dict[str, set[str]]] = {}
    differing: set[str] = set()
    free: dict[str, bool] = {}

    def is_free(param: str) -> bool:
        """Whether the selector ``param`` may take any value: the device keeps no copy of it,
        and it has no value read."""
        known = free.get(param)
        if known is None:
            known = free[param] = param not in values and _is_unstored(ui, param)
        return known

    for ref_id, gates in _explored(application, ui, cancel):
        local = ui.local_ref_id(ref_id)
        own = fixed.get(local)
        if own is None or not gates:
            continue
        if ref_id in owning:
            differing.update(gate.param for gate in gates if gate.param in selectors)
        value = (
            held.get(indexer.parameter_refs[local].ref_id)
            if ref_id == local
            else values.get(ref_id)
        )
        setting = setting_of(ref_id)
        if value is None or setting not in wrong or not _same_value(value, own):
            continue
        holding = [_gate_holds(ui, gate, shown, active) for gate in gates]
        for n, gate in enumerate(gates):
            parameter = selectors.get(gate.param)
            if parameter is not None and all(
                holds or (later.param != gate.param and is_free(later.param))
                for later, holds in zip(gates[n + 1 :], holding[n + 1 :], strict=True)
            ):
                current = ui.get_value(gate.param) or parameter.default_value
                allowed = [
                    *values_to_try(parameter, current, ui.tested_values(gate.param)),
                    current,
                ]
                # A default branch takes every value its choose tests for nothing else.
                taken = (
                    [
                        name
                        for name in tested_values(gate.when)
                        if satisfies(gate.when, name)
                    ]
                    if gate.when is not None
                    else [
                        name
                        for name in allowed
                        if not any(satisfies(other, name) for other in gate.unless)
                    ]
                )
                branches = fitting.setdefault(gate.param, {})
                for name in taken:
                    if name in allowed:
                        branches.setdefault(name, set()).add(setting)
            if not holding[n]:
                break
    _check(cancel)
    chosen: _ValueMap = {}
    for selector in differing:
        branches = fitting.get(selector)
        if not branches:
            continue
        current = ui.get_value(selector) or selectors[selector].default_value
        most = max(len(settings) for settings in branches.values())
        best = [name for name, settings in branches.items() if len(settings) == most]
        if (
            len(best) == 1
            and best[0] != current
            and most > len(branches.get(current, ()))
        ):
            chosen[selector] = best[0]
    return chosen


def _offsets_differing(device: bytes, mine: bytes) -> list[int]:
    """The offsets of the bytes both ``device`` and ``mine`` have that differ."""
    size = min(len(device), len(mine))
    found: list[int] = []
    for start in range(0, size, _COMPARED_AT_ONCE):
        end = min(start + _COMPARED_AT_ONCE, size)
        if device[start:end] != mine[start:end]:
            found.extend(n for n in range(start, end) if device[n] != mine[n])
    return found


# Bytes compared in one go before they are compared one by one (see _offsets_differing).
_COMPARED_AT_ONCE = 256


def _explored(
    application: Application,
    ui: DynamicUI,
    cancel: Callable[[], bool] | None = None,
) -> list[tuple[str, tuple[Gate, ...]]]:
    """Every place of every parameter in ``ui``'s tree with the gates leading there (see
    :meth:`DynamicUI.explore_parameters`): its ref id and the gates. Within a search, explored
    once for the UIs explored alike (see :meth:`DynamicUI.explore_layout`): exploring a large
    application takes far longer than evaluating it, and the values a search tries seldom
    change where an explore pass goes. Raises :class:`_Cancelled` once ``cancel`` says so,
    also while exploring."""
    cache = _search_cache(application)
    layout: tuple[object, ...] = ()
    if cache is not None:
        layout = ui.explore_layout()
        for n, (seen, placements) in enumerate(cache.explored):
            if seen == layout:
                cache.explored.insert(0, cache.explored.pop(n))
                return placements
    placements = [
        (placement.parameter.ref_id, placement.gates)
        for placement in ui.explore_parameters(
            None if cancel is None else lambda: _check(cancel)
        )
    ]
    if cache is not None:
        cache.explored.insert(0, (layout, placements))
        del cache.explored[cache.EXPLORED :]
    return placements


# The stored settings of the last device read, decoded each on its own (see _held_values).
_HELD: list[tuple[object, object, object, dict[str, str | None]]] = []


def _held_values(
    application: Application,
    ui: DynamicUI,
    parameter_segments: Mapping[str, bytes],
    property_values: Mapping[TypedPropertyKey, bytes] | None,
) -> dict[str, str | None]:
    """Every stored setting of the application (not those of module instances) decoded from
    the device as if it were the one written, the members of a union each on its own:
    parameter id -> value (None: the bytes are no value of its type). The last device read
    is kept: a search asks again and again."""
    from xknxeditor.namespaces.intermediate.application_program_static_t_parameters_union import (
        ApplicationProgramStaticParametersUnion,
    )
    from xknxeditor.prod.parser_v2.encode import (
        collect_writes,
        decode_memory_parameters,
        decode_property_parameters,
    )

    program = application.program
    segments = dict(parameter_segments)
    properties = dict(property_values or {})
    for seen, seen_segments, seen_properties, held in _HELD:
        if (
            seen is program
            and seen_segments == segments
            and seen_properties == properties
        ):
            return held
    parameters = program.static.parameters
    members = {
        member.id: member.value or ""
        for item in (parameters.choice if parameters is not None else [])
        if isinstance(item, ApplicationProgramStaticParametersUnion)
        for member in item.parameter
    }
    writes = collect_writes(program, ui.indexer, members, None)
    held = decode_memory_parameters(
        program, ui.indexer, parameter_segments, None, ui.text_encoding, writes=writes
    )
    if property_values:
        held.update(
            decode_property_parameters(
                program,
                ui.indexer,
                property_values,
                None,
                ui.text_encoding,
                writes=writes,
            )
        )
    _HELD[:] = [(program, segments, properties, held)]
    return held


def _sized(
    application: Application,
    values: Mapping[str, str],
    project_code_page: str | None,
    sizes: Mapping[int, str],
    ties: Mapping[str, set[str]],
    cancel: Callable[[], bool] | None,
) -> _ValueMap:
    """Of the values ``ties`` names for each selector, the one with which no group object it
    shows has another size than the device's table gives (``sizes``), when only one has none.
    The selectors take each value together (one UI per value)."""
    good: dict[str, set[str]] = {}
    for value in sorted({value for names in ties.values() for value in names}):
        _check(cancel)
        trial = {selector: value for selector, names in ties.items() if value in names}
        try:
            seeded = _seeded(application, {**values, **trial}, project_code_page)
            assert seeded is not None
            wrong = _shown_objects(seeded) - _shown_objects(seeded, sizes)
        except AllocatorOverflow:
            continue
        objects_of = _objects_by_number(seeded) if wrong else {}
        blamed: set[str] = set()
        for number in wrong:
            for ref_id in objects_of.get(number, ()):
                blamed |= _gates_of(seeded, ref_id, seeded.object_gates)
        for selector in trial:
            if selector not in blamed:
                good.setdefault(selector, set()).add(value)
    return {
        selector: next(iter(names))
        for selector, names in good.items()
        if len(names) == 1
    }
