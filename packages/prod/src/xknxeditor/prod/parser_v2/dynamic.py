from __future__ import annotations

import contextlib
import copy
import logging
from array import array
from collections import Counter
from collections.abc import (
    Callable,
    Collection,
    Generator,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from dataclasses import replace
from functools import lru_cache
from typing import TYPE_CHECKING, cast

from xknxeditor.namespaces.intermediate import (
    ApplicationProgram,
    ApplicationProgramChannel,
    ApplicationProgramDynamic,
    ApplicationProgramStaticParametersUnion,
    Assign,
    BinaryDataRef,
    Button,
    ChannelChoose,
    ChannelIndependentBlock,
    ComObjectInstanceRef,
    ComObjectParameterBlock,
    ComObjectParameterChoose,
    ComObjectRefRef,
    DependentChannelChoose,
    Module,
    ModuleArg,
    ModuleDefStaticParametersUnion,
    ModuleInstance,
    ParameterInstanceRef,
    ParameterRefRef,
    ParameterSeparator,
    Rename,
    Repeat,
)
from xknxeditor.namespaces.intermediate.module_def_static_t_parameters_union_property import (
    ModuleDefStaticParametersUnionProperty,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_float import (
    ParameterTypeTypeFloat,
)
from xknxeditor.namespaces.intermediate.property_union_t import PropertyUnion
from xknxeditor.namespaces.intermediate.union_parameter_t import UnionParameter

from ..application import EvaluationPin, pin_program
from ..errors import EncodingError
from ..script.errors import ParameterValidationError
from ..script.values import check_value, has_value
from ._repeat import count_parameter
from .allocator import AllocatorOverflow
from .application_indexer import ApplicationIndexer
from .calculation import (
    VALIDATION_FAILED,
    CalculationScope,
    ChangeSet,
    Journal,
    Unmatched,
    run_calculations,
    run_calculations_many,
    run_validations,
)
from .context import (
    EvalCapture,
    EvalContext,
    EvalMemo,
    Explorer,
    GateChecks,
    ObjectTreeCapture,
    ObjectTreeNode,
    Placement,
)
from .converted_pages import pages_by_display_order, place_hidden_parameters
from .encode import (
    MaskedProperty,
    MemWrite,
    PropertyKey,
    PropertyLayout,
    PropWrite,
    StoredParameter,
    TypedPropertyKey,
    Writes,
    WrittenField,
    WrittenFields,
    build_memory_param_map,
    build_property_param_map,
    collect_writes,
    decode_memory_fields,
    decode_memory_parameters,
    decode_memory_values,
    decode_module_parameters,
    decode_property_parameters,
    decode_writes,
    download_param_values,
    encode_to_memory,
    encode_to_memory_masked,
    encode_to_properties,
    encode_to_typed_properties,
    encode_to_typed_properties_masked,
    parameter_ref_order,
    parameters_stored_at,
    resolve_param_values,
    segment_seed,
    stored_bit_mask,
    stored_parameter_cells,
    stored_property_layout,
    type_size_in_bit,
    validate_parameter_value,
    written_bit_mask,
    written_parameter_cells,
)
from .nodes import (
    AssignNode,
    BinaryDataRefNode,
    ButtonNode,
    ChannelNode,
    ChooseWhenNode,
    ComObjectParameterBlockNode,
    ComObjectRefRefNode,
    DynamicNode,
    GenericCollectionNode,
    ModuleNode,
    ParameterRefRefNode,
    ParameterSeparatorNode,
    RenameNode,
    RepeatNode,
)
from .nodes.choose import tested_values
from .state import (
    GlobalState,
    ModuleState,
    ParameterState,
    compute_arg_defaults,
    compute_param_ref_bases,
    compute_param_ref_defaults,
    layouts_alike,
)
from .text_encoding import text_parameter_encoding
from .ui import UiNode

if TYPE_CHECKING:
    from .ui import UiParameter
    from .ui.parameter import Widget

if TYPE_CHECKING:
    from ..script.compat.runtime import JScriptEnv
    from ..script.sandbox import AbortToken

# Passes after which the active parameters are taken as settled.
_MAX_GATE_PASSES = 5

__all__ = [
    "AssignNode",
    "BinaryDataRefNode",
    "ButtonNode",
    "ChooseWhenNode",
    "ComObjectRefRefNode",
    "DynamicNode",
    "DynamicTreeBuilder",
    "DynamicUI",
    "EvalContext",
    "GenericCollectionNode",
    "MemWrite",
    "ModuleNode",
    "ParameterRefRefNode",
    "ParameterSeparatorNode",
    "PropWrite",
    "PropertyKey",
    "RenameNode",
    "RepeatNode",
    "StoredParameter",
    "TypedPropertyKey",
    "Writes",
    "WrittenField",
    "WrittenFields",
    "build_memory_param_map",
    "build_property_param_map",
    "collect_writes",
    "decode_memory_parameters",
    "decode_module_parameters",
    "decode_property_parameters",
    "download_param_values",
    "encode_to_memory",
    "encode_to_memory_masked",
    "encode_to_properties",
    "encode_to_typed_properties",
    "encode_to_typed_properties_masked",
    "resolve_param_values",
    "written_bit_mask",
    "written_parameter_cells",
]


logger = logging.getLogger(__name__)


class _AppNode(DynamicNode):
    """Top wrapper that seeds global param-ref defaults before the app tree evaluates."""

    __slots__ = ("_param_ref_defaults", "_subtree")

    def __init__(
        self, subtree: DynamicNode, param_ref_defaults: dict[str, str]
    ) -> None:
        self._subtree = subtree
        self._param_ref_defaults = param_ref_defaults

    def eval(self, ctx: EvalContext) -> list[UiNode]:
        ctx.seed_param_ref_defaults(self._param_ref_defaults)
        return self._subtree.eval(ctx)


_EMPTY_GATES = frozenset[str]()


class _GateIndex:
    """Distinct gate rows, with selectors numbered in the tree's shared ID table."""

    __slots__ = ("_ids", "_members", "_offsets", "_rows")

    def __init__(
        self,
        placements: dict[str, set[str]],
        ids: list[str],
        numbers: dict[str, int],
    ) -> None:
        self._ids = ids
        self._rows: dict[str, int] = {}
        self._offsets = array("I", [0])
        self._members = array("I")
        rows: dict[frozenset[str], int] = {}
        for key, gates in placements.items():
            selectors = frozenset(gates)
            row = rows.get(selectors)
            if row is None:
                row = rows[selectors] = len(rows)
                for ref in gates:
                    number = numbers.setdefault(ref, len(ids))
                    if number == len(ids):
                        ids.append(ref)
                    self._members.append(number)
                self._offsets.append(len(self._members))
            self._rows[key] = row

    def read_row(self, row: int) -> frozenset[str]:
        start, end = self._offsets[row], self._offsets[row + 1]
        if start == end:
            return _EMPTY_GATES
        ids = self._ids
        return frozenset(ids[number] for number in self._members[start:end])

    def as_dict(self) -> dict[str, frozenset[str]]:
        read_row = lru_cache(maxsize=256)(self.read_row)
        return {key: read_row(row) for key, row in self._rows.items()}

    def get(
        self, key: str, read_row: Callable[[_GateIndex, int], frozenset[str]]
    ) -> frozenset[str]:
        row = self._rows.get(key)
        return _EMPTY_GATES if row is None else read_row(self, row)


# Entries of the later() memo of _UnionCompetitors before it starts over.
_LATER_MEMO_SIZE = 4096


class _UnionCompetitors:
    """Union members grouped by union, with each member's aliases contiguous in the ID table."""

    __slots__ = (
        "_groups",
        "_ids",
        "_later",
        "_member_of",
        "_member_offsets",
        "_numbers",
        "_ref_ranks",
        "_sizes",
        "_starts",
        "_union_offsets",
    )

    def __init__(
        self,
        members: dict[str, tuple[int, int, int | None]],
        member_refs: dict[str, set[str]],
        ref_ranks: dict[str, tuple[int, int]],
        ids: list[str],
    ) -> None:
        by_union: dict[int, list[str]] = {}
        for member in member_refs:
            by_union.setdefault(members[member][0], []).append(member)

        # Positions in ``ids`` index ``_member_of`` and ``_ref_ranks``, so the table starts empty.
        assert not ids
        self._ids = ids
        # later() of each param-ref asked for: a recovery search asks for the same refs in every UI.
        self._later: dict[str, frozenset[str]] = {}
        self._member_of = array("I")
        self._member_offsets = array("I", [0])
        self._union_offsets = array("I", [0])
        self._groups = array("I")
        # Compress write-order tuples to ordinals, keeping equal ranks equal.
        ranks = {rank: i for i, rank in enumerate(sorted(set(ref_ranks.values())), 1)}
        self._ref_ranks = array("I")
        starts: list[int] = []
        sizes: list[int | None] = []
        for group, union_members in enumerate(by_union.values()):
            for member in union_members:
                _, start, size = members[member]
                self._groups.append(group)
                for ref in member_refs[member]:
                    ids.append(ref)
                    self._member_of.append(len(starts))
                    rank = ref_ranks.get(ref)
                    self._ref_ranks.append(ranks[rank] if rank is not None else 0)
                starts.append(start)
                sizes.append(size)
                self._member_offsets.append(len(ids))
            self._union_offsets.append(len(starts))
        self._starts = tuple(starts)
        self._sizes = tuple(sizes)
        self._numbers = {ref: i for i, ref in enumerate(ids)}

    def _overlap(self, a: int, b: int) -> bool:
        s1, z1 = self._starts[a], self._sizes[a]
        s2, z2 = self._starts[b], self._sizes[b]
        # Unknown size (e.g. a value type whose width is implicit/encoding-derived, like a
        # float): compete only when the start bit is identical. Conservative on purpose — this
        # can miss a genuine overlap (two overlapping members both render = duplicate content),
        # but it never over-suppresses (never hides an active member). Under-suppression is the
        # safe failure mode; guessing an implicit width could wrongly hide content.
        if z1 is None or z2 is None:
            return s1 == s2
        return s1 < s2 + z2 and s2 < s1 + z1

    def _competing_refs(self, member: int) -> Iterator[int]:
        group = self._groups[member]
        for other in range(self._union_offsets[group], self._union_offsets[group + 1]):
            if other != member and self._overlap(member, other):
                yield from range(
                    self._member_offsets[other], self._member_offsets[other + 1]
                )

    def get(self, ref_id: str, cache: dict[int, set[str] | None]) -> set[str] | None:
        """The parameter-refs competing with ``ref_id``'s union member, or None if none do."""
        number = self._numbers.get(ref_id)
        if number is None:
            return None
        member = self._member_of[number]
        # The builder drops this cache once it has built the Chooses and selector closures.
        if member not in cache:
            cache[member] = {self._ids[r] for r in self._competing_refs(member)} or None
        return cache[member]

    def later(self, ref_id: str) -> frozenset[str]:
        """The parameter-refs of the other members of ``ref_id``'s union whose bits overlap its
        own and that a download writes after ``ref_id`` (ParameterRef order, see
        :func:`parameter_ref_order`): one of them active, its value is what the memory holds."""
        found = self._later.get(ref_id)
        if found is not None:
            return found
        number = self._numbers.get(ref_id)
        if number is None:
            return _EMPTY_GATES
        own = self._ref_ranks[number]
        found = frozenset(
            self._ids[r]
            for r in self._competing_refs(self._member_of[number])
            if self._ref_ranks[r] > own
        )
        if len(self._later) >= _LATER_MEMO_SIZE:
            self._later.clear()
        self._later[ref_id] = found
        return found

    def covered(self, ref_id: str, by: Iterable[str]) -> bool:
        """Whether the members of the param-refs ``by`` together cover every bit of
        ``ref_id``'s member (one of unknown width: when one starts at the same bit, as
        :meth:`_overlap` counts it)."""
        number = self._numbers.get(ref_id)
        if number is None:
            return False
        member = self._member_of[number]
        group = self._groups[member]
        start, size = self._starts[member], self._sizes[member]
        spans: list[tuple[int, int]] = []
        for other in by:
            other_number = self._numbers.get(other)
            if other_number is None:
                continue
            m2 = self._member_of[other_number]
            if m2 == member or self._groups[m2] != group:
                continue
            s2, z2 = self._starts[m2], self._sizes[m2]
            if size is None or z2 is None:
                if s2 == start:
                    return True
                continue
            spans.append((s2, s2 + z2))
        if size is None:
            return False
        reached = start
        for begin, end in sorted(spans):
            if begin > reached:
                break
            reached = max(reached, end)
        return reached >= start + size


class _Tested:
    """A test of a choose's when, on the stack of a walk through the tree (see _depth_first)."""

    __slots__ = ("param_ref_id", "test")

    def __init__(self, param_ref_id: str, test: str) -> None:
        self.param_ref_id = param_ref_id
        self.test = test


# _depth_first: the walks through a tree here take what they visit from a stack, children pushed
# in reverse, which visits them as a function calling itself for each child would, in the same
# order. Such a nested function would be a reference cycle (it refers to itself) that keeps all
# it refers to until the garbage collector runs, and the long-lived objects of an application
# are left out of the collections (see xknxeditor.prod.gc_pause).


def _modules(elems: Iterable[object]) -> Iterator[Module]:
    """Every Module element in ``elems`` and below them (choose branches, repeats, blocks), not
    inside the module definitions they instantiate."""
    for elem in elems:
        if isinstance(elem, Module):
            yield elem
        elif isinstance(
            elem, (DependentChannelChoose, ChannelChoose, ComObjectParameterChoose)
        ):
            for when in elem.when:
                yield from _modules(when.choice)
        else:
            yield from _modules(getattr(elem, "choice", None) or [])


class DynamicTreeBuilder:
    """Constructs an ApplicationProgram's eval tree, pre-resolving Module refs into
    subtrees so evaluation never re-reads the IR."""

    def __init__(self, app: ApplicationProgram) -> None:
        self.idx = ApplicationIndexer(app)
        self._app_id = app.id
        self._pre_ets4_style = app.pre_ets4_style
        # Param-refs rendered as a widget somewhere in the app, collected during _build. A Choose/Repeat
        # gate parameter that is never a widget (a purely structural/dummy selector) can never be marked
        # active, so it must not gate the capture chain (would wrongly disqualify every object under it).
        # This set is shared by reference into the Choose/Repeat nodes and is complete once _build ends.
        self._widget_param_refs: set[str] = set()
        # The param-refs the application's own tree (outside its modules) marks active where it
        # shows or assigns them, collected during _build (see DynamicUI.never_active); and how
        # deep in module definitions _build is.
        self.application_marked_refs: set[str] = set()
        self._module_depth = 0
        # Resolve widgets on first use, after translations have been applied to the IR. All
        # placements of a ParameterType in this tree share its immutable widget.
        self._widgets: dict[str, Widget] = {}
        self._plugin_warned: set[str] = set()
        # A module definition's subtree, built once and shared by all its instances: nodes hold no
        # per-instance state (the instance comes from the evaluation context).
        self._module_subtrees: dict[str, GenericCollectionNode] = {}
        # Canonical tuples for the repeated test values and DPT codes of this tree.
        self._shared_values: dict[tuple[str, ...], tuple[str, ...]] = {}
        # Union members share the same memory offset; only one is the "active" overlay at a time.
        # Map each of a union member's parameter-refs to its union siblings' parameter-refs, so a
        # Choose on an inactive union member renders nothing (see ChooseWhenNode). Without this we
        # render every union member's Choose branch, duplicating content (issue: MDT Glas push
        # button "Display mode" — two ViewMode union members both rendered).
        ref_ids: list[str] = []
        self.union_competitors = self._build_union_sibling_refs(app, ref_ids)
        self._union_sibling_cache: dict[int, set[str] | None] = {}
        # Whether the tree holds an Assign anywhere (set by _build).
        self.has_assigns = False
        # Some applications (e.g. simple power supplies / couplers) carry no <Dynamic> section, or
        # one that produces no tree. Such a device has no parameters/objects to show — build an
        # empty tree so it still appears in the project instead of failing to load.
        node = self._build(app.dynamic) if app.dynamic is not None else None
        if node is None:
            node = GenericCollectionNode([])
        global_param_ref_defaults = compute_param_ref_defaults(
            app.static.parameter_refs, self.idx
        )
        self.tree: DynamicNode = _AppNode(node, global_param_ref_defaults)
        # Page membership of a converted application with its own parameter dialog: a parameter's
        # page is the innermost of its enclosing chooses (or its block) whose selector names a
        # ParameterBlock (its ParamRefId). ``_page_params`` are those block refs;
        # ``_enclosing_selectors`` maps each placed ref to the selectors around each of its
        # ParameterRefRefs, innermost first. Computed once; used by :meth:`page_param_for`.
        self._page_params, self._enclosing_selectors = self._build_page_maps(app)
        # Param-refs (local to their application or module definition) whose value can change
        # which allocating module instances the tree makes; no other value can make an allocator
        # overflow. Those whose value can change which group objects and module instances the
        # tree makes. And per param-ref, the selectors right on the way to its placements, and
        # per group object reference those on the way to where it is placed.
        self.allocation_param_refs: frozenset[str]
        self.object_param_refs: frozenset[str]
        self.selector_param_refs: frozenset[str] = frozenset()
        # The param-refs (local) whose values an explore pass reads to know where it goes: the
        # counts of repeats and the sources of the assigns that write them (see
        # DynamicUI.explore_layout).
        self.explore_param_refs: frozenset[str] = frozenset()
        # Per choose param-ref (local), the values its when tests name (see tested_values).
        self.selector_tested_values: dict[str, tuple[str, ...]] = {}
        (
            self.allocation_param_refs,
            self.object_param_refs,
            self.parameter_gates,
            self.object_gates,
            self.module_gates,
        ) = self._build_selector_refs(app, ref_ids)
        del self._union_sibling_cache
        del self._shared_values

    def _shared(self, value: tuple[str, ...]) -> tuple[str, ...]:
        return self._shared_values.setdefault(value, value)

    def _build_selector_refs(
        self, app: ApplicationProgram, ref_ids: list[str]
    ) -> tuple[
        frozenset[str],
        frozenset[str],
        _GateIndex,
        _GateIndex,
        _GateIndex,
    ]:
        """The selectors (choose parameters, repeat counts) on the way to a module that
        allocates (an argument with an Allocator, or such a module inside it), and those on the
        way to a group object or any module. Both closed over what makes a selector count: a
        choose renders only while its parameter is active, so the selectors on the way to the
        parameter's placements and assigns count too, as do the sources of its assigns and its
        union siblings (a choose on an inactive union member renders nothing). Third, per
        param-ref the selectors on the way to its placements and assigns, fourth, per group
        object reference those on the way to its placements, and fifth, per module those on the
        way to it."""
        defs = self.idx.module_defs
        allocates: dict[str, bool] = {}

        seeds: set[str] = set()
        object_seeds: set[str] = set()
        placements: dict[str, set[str]] = {}
        object_placements: dict[str, set[str]] = {}
        module_placements: dict[str, set[str]] = {}
        sources: dict[str, set[str]] = {}
        tests: dict[str, list[str]] = {}
        explored: set[str] = set()

        # Depth first in document order, the application's tree and then each definition's (see
        # _depth_first): a choose's tests in the order of its whens, each before what it holds.
        walking: list[tuple[object, tuple[str, ...]]] = [
            (definition.dynamic, ()) for definition in reversed(defs.values())
        ]
        walking.append((app.dynamic, ()))
        while walking:
            elem, gates = walking.pop()
            if isinstance(elem, _Tested):
                tests.setdefault(elem.param_ref_id, []).append(elem.test)
                continue
            if isinstance(
                elem, (DependentChannelChoose, ChannelChoose, ComObjectParameterChoose)
            ):
                inner = (*gates, elem.param_ref_id)
                for when in reversed(elem.when):
                    walking.extend((child, inner) for child in reversed(when.choice))
                    if when.test is not None:
                        walking.append((_Tested(elem.param_ref_id, when.test), ()))
                continue
            if isinstance(elem, Repeat):
                count_param = count_parameter(elem)
                inner = (*gates, count_param) if count_param else gates
                if count_param:
                    explored.add(count_param)
                walking.extend((child, inner) for child in reversed(elem.choice))
                continue
            if isinstance(elem, Module):
                object_seeds.update(gates)
                module_placements.setdefault(elem.id, set()).update(gates)
                if self._module_allocates(elem, allocates):
                    seeds.update(gates)
                continue
            if isinstance(elem, ComObjectRefRef):
                object_seeds.update(gates)
                object_placements.setdefault(elem.ref_id, set()).update(gates)
                continue
            if isinstance(elem, ParameterRefRef):
                placements.setdefault(elem.ref_id, set()).update(gates)
                continue
            if isinstance(elem, Assign):
                target = elem.target_param_ref_ref
                placements.setdefault(target, set()).update(gates)
                if elem.source_param_ref_ref is not None:
                    placements.setdefault(elem.source_param_ref_ref, set()).update(
                        gates
                    )
                    sources.setdefault(target, set()).add(elem.source_param_ref_ref)
                continue
            children: Sequence[object] = getattr(elem, "choice", None) or []
            walking.extend((child, gates) for child in reversed(children))

        def closed(start: set[str]) -> frozenset[str]:
            relevant: set[str] = set()
            pending = list(start)
            while pending:
                ref = pending.pop()
                if ref in relevant:
                    continue
                relevant.add(ref)
                pending.extend(placements.get(ref, ()))
                pending.extend(sources.get(ref, ()))
                pending.extend(
                    self.union_competitors.get(ref, self._union_sibling_cache) or ()
                )
            return frozenset(relevant)

        # Every selector, and the sources its Assigns copy into it: no other value can change
        # what the tree shows.
        selectors = set[str]().union(
            *placements.values(),
            *object_placements.values(),
            *module_placements.values(),
        )
        pending = list(selectors)
        while pending:
            for source in sources.get(pending.pop(), ()):
                if source not in selectors:
                    selectors.add(source)
                    pending.append(source)
        self.selector_param_refs = frozenset(selectors)
        # A count an assign writes is read with the value of the assign's source.
        pending = list(explored)
        while pending:
            for source in sources.get(pending.pop(), ()):
                if source not in explored:
                    explored.add(source)
                    pending.append(source)
        self.explore_param_refs = frozenset(explored)
        self.selector_tested_values = {
            ref: self._shared(
                tuple(dict.fromkeys(v for test in found for v in tested_values(test)))
            )
            for ref, found in tests.items()
        }
        # The union members already occupy the first IDs. Only the gate selectors
        # can extend the table, and the reverse lookup for those is build-only.
        numbers = {ref: i for i, ref in enumerate(ref_ids)}
        return (
            closed(seeds),
            closed(object_seeds),
            _GateIndex(placements, ref_ids, numbers),
            _GateIndex(object_placements, ref_ids, numbers),
            _GateIndex(module_placements, ref_ids, numbers),
        )

    def _module_allocates(self, module: Module, allocates: dict[str, bool]) -> bool:
        """Whether ``module`` allocates: an argument of it with an Allocator, or such a module
        inside its definition (``allocates``: what is known per definition)."""
        if any(getattr(arg, "allocator_ref_id", None) for arg in module.choice):
            return True
        def_id = module.ref_id
        if def_id not in allocates:
            allocates[def_id] = (
                False  # a definition that contains itself allocates nothing
            )
            definition = self.idx.module_defs.get(def_id)
            allocates[def_id] = definition is not None and any(
                self._module_allocates(m, allocates)
                for m in _modules(getattr(definition.dynamic, "choice", None) or [])
            )
        return allocates[def_id]

    def _build_page_maps(
        self, app: ApplicationProgram
    ) -> tuple[set[str], dict[str, list[tuple[str, ...]]]]:
        """``(page-parameter refs, the enclosing selectors of each placement of a ref, innermost
        first)`` for the page assignment of :meth:`page_param_for`."""
        page_params: set[str] = set()
        placement: dict[str, list[tuple[str, ...]]] = {}
        # Depth first in document order (see _depth_first).
        pending: list[tuple[object, tuple[str, ...]]] = (
            [(app.dynamic, ())] if app.dynamic is not None else []
        )
        while pending:
            elem, selectors = pending.pop()
            if isinstance(elem, ComObjectParameterBlock):
                ctx = selectors
                if elem.param_ref_id:
                    page_params.add(elem.param_ref_id)
                    # A parameter placed in this block belongs to it, not to a page whose choose
                    # gates the block from outside; a choose inside the block can still name one.
                    ctx = (elem.param_ref_id,)
                pending.extend((child, ctx) for child in reversed(elem.choice))
            elif isinstance(
                elem, (DependentChannelChoose, ChannelChoose, ComObjectParameterChoose)
            ):
                inner = (
                    (elem.param_ref_id, *selectors) if elem.param_ref_id else selectors
                )
                for when in reversed(elem.when):
                    pending.extend((child, inner) for child in reversed(when.choice))
            elif isinstance(elem, ParameterRefRef):
                placement.setdefault(elem.ref_id, []).append(selectors)
            elif isinstance(
                elem,
                (
                    ApplicationProgramDynamic,
                    ChannelIndependentBlock,
                    ApplicationProgramChannel,
                    Repeat,
                ),
            ):
                pending.extend((child, selectors) for child in reversed(elem.choice))
            # Modules are instanced at runtime (their ref ids become qualified), so their internal
            # page assignment stays with the XML nesting; we do not descend into them here.
        return page_params, placement

    def page_param_for(self, ref_id: str) -> str | None:
        """The ParamRefId of the ParameterBlock that owns ``ref_id``: the innermost selector around
        its placement that names a block, or ``None`` when none does or its placements name
        different ones (it keeps its XML-nested placement). Where a selector is itself placed does
        not matter: a choose on a channel's switch on another page does not take the parameter
        there."""
        pages = {
            next((s for s in selectors if s in self._page_params), None)
            for selectors in self._enclosing_selectors.get(ref_id, ())
        }
        return pages.pop() if len(pages) == 1 else None

    def _build_union_sibling_refs(
        self, app: ApplicationProgram, ref_ids: list[str]
    ) -> _UnionCompetitors:
        """``parameter_ref_id -> the parameter-ref ids that compete with it for the same union memory``.

        Union members overlay shared memory; only the *active* overlay's Choose should render (else
        both members render, duplicating content — MDT Glas push button "Display mode"). Two members
        of the same Union compete only when their bit ranges OVERLAP — that is how KNX memory-overlays
        are mutually exclusive; members at disjoint offsets are independent sub-fields that can be
        active simultaneously (so they must NOT suppress each other). Multiple ParameterRefs to the
        SAME member are *aliases*, not competitors, so a ref never lists another ref of its own
        member. Covers both application-level and module-definition unions."""
        # member id -> (union key, start_bit, size_bits or None if unknown)
        members: dict[str, tuple[int, int, int | None]] = {}

        def _add_union(union: object, key: int) -> None:
            # RawData reserves a 4-octet length prefix only in a memory address space, not in
            # a property (see type_size_in_bit); use the union's storage kind so a property
            # RawData member is not treated as 4 octets wider than it is (which would let it
            # falsely overlap - and so suppress - an independent neighbouring member).
            for_property = isinstance(
                getattr(union, "choice", None),
                (PropertyUnion, ModuleDefStaticParametersUnionProperty),
            )
            for up in getattr(union, "parameter", []):
                start = (getattr(up, "offset", 0) or 0) * 8 + (
                    getattr(up, "bit_offset", 0) or 0
                )
                size: int | None = None
                pt_id = getattr(up, "parameter_type", None)
                pt = self.idx.parameter_types.get(pt_id) if pt_id else None
                choice = getattr(pt, "choice", None) if pt is not None else None
                if choice is not None:
                    # Sizeless types (Float/Date/IPAddress/Color/RawData) carry no
                    # size_in_bit attribute; derive their width the same way the writer
                    # does so union overlap detection sees the real octet span.
                    size = type_size_in_bit(choice, for_property=for_property)
                members[up.id] = (key, start, size)

        params = app.static.parameters
        if params is not None:
            for p in params.choice:
                if isinstance(p, ApplicationProgramStaticParametersUnion):
                    _add_union(p, id(p))
        for md in self.idx.module_defs.values():
            mstatic = getattr(md, "static", None)
            mparams = getattr(mstatic, "parameters", None) if mstatic else None
            if mparams is not None:
                for p in mparams.choice:
                    if isinstance(p, ModuleDefStaticParametersUnion):
                        _add_union(p, id(p))
        # member id -> its parameter-ref ids
        member_refs: dict[str, set[str]] = {}
        ref_ranks: dict[str, tuple[int, int]] = {}
        for pr in self.idx.parameter_refs.values():
            if pr.ref_id in members:  # pr.ref_id is the underlying member id
                member_refs.setdefault(pr.ref_id, set()).add(pr.id)
                ref_ranks[pr.id] = parameter_ref_order(pr.id, pr.tag)
        return _UnionCompetitors(members, member_refs, ref_ranks, ref_ids)

    def _build(self, elem: object) -> DynamicNode | None:
        if isinstance(elem, ApplicationProgramDynamic):
            return GenericCollectionNode([self._build(child) for child in elem.choice])
        elif isinstance(elem, ChannelIndependentBlock):
            return ChannelNode(
                [self._build(child) for child in elem.choice],
                id=f"{self._app_id}_general",
                name="General",
                independent=True,
            )
        elif isinstance(elem, ApplicationProgramChannel):
            return ChannelNode(
                [self._build(child) for child in elem.choice],
                id=elem.id,
                elem=elem,
                number=elem.number,
                icon=elem.icon,
                text_parameter_ref_id=elem.text_parameter_ref_id,
                # A converted application's dummy channel is no channel: its pages and group
                # objects belong to the level around it, as the channel-independent block's do.
                independent=self._pre_ets4_style
                and elem.name == "Generic"
                and not elem.text
                and elem.number == "0",
            )
        elif isinstance(elem, ComObjectParameterBlock):
            # The importer labels a block with its heading parameter's (ParamRefId) Text when it has one — e.g.
            # a channel-prefixed "A: Drive" — in preference to the block's generic Name ("Jalousie X: …").
            pr = (
                self.idx.parameter_refs.get(elem.param_ref_id)
                if elem.param_ref_id
                else None
            )
            param = self.idx.parameters.get(pr.ref_id) if pr else None
            if elem.param_ref_id and not self._module_depth:
                self.application_marked_refs.add(elem.param_ref_id)
            return ComObjectParameterBlockNode(
                elem,
                [self._build(child) for child in elem.choice],
                (pr, param) if pr is not None or param is not None else None,
            )
        elif isinstance(
            elem, (DependentChannelChoose, ChannelChoose, ComObjectParameterChoose)
        ):
            # Choose blocks pick content by parameter value: DependentChannelChoose
            # toggles root-level channels, ChannelChoose the content inside a channel,
            # ComObjectParameterChoose the content inside a parameter block.
            default_nodes: list[DynamicNode | None] | None = None
            # Every when is a branch of its own, in document order: the content of every when is
            # shown where it stands, also when an earlier sibling has the same test.
            condition_to_nodes: list[tuple[str, list[DynamicNode | None]]] = []
            for when in elem.when:
                built = [self._build(node) for node in when.choice]
                if when.default:
                    # Module definitions can repeat a branch (e.g. the same test resolves per
                    # module instance); merge rather than assert so the device still loads.
                    default_nodes = (default_nodes or []) + built
                if when.test is not None:
                    condition_to_nodes.append((when.test, built))
            return ChooseWhenNode(
                elem.param_ref_id,
                condition_to_nodes,
                default_nodes,
                self._widget_param_refs,
                self.union_competitors.get(
                    elem.param_ref_id, self._union_sibling_cache
                ),
                share=self._shared,
            )
        elif isinstance(elem, Repeat):
            # TODO: index substitution for non-Module children still missing
            return RepeatNode(
                elem,
                [self._build(child) for child in elem.choice],
                self._widget_param_refs,
            )
        elif isinstance(elem, Module):
            ref_id = elem.ref_id
            mod_def = self.idx.module_defs.get(ref_id)
            if mod_def is None:
                return None
            subtree = self._module_subtrees.get(ref_id)
            if subtree is None:
                # A definition without a Dynamic section (a placeholder that only reserves
                # its arguments' Allocates) still takes its allocator ranges, so the modules
                # after it keep their addresses.
                choice = mod_def.dynamic.choice if mod_def.dynamic is not None else []
                self._module_depth += 1
                try:
                    subtree = GenericCollectionNode(
                        [self._build(child) for child in choice]
                    )
                finally:
                    self._module_depth -= 1
                self._module_subtrees[ref_id] = subtree
            arguments: dict[str, ModuleArg] = {arg.ref_id: arg for arg in elem.choice}
            param_ref_defaults = compute_param_ref_defaults(
                mod_def.static.parameter_refs if mod_def.static else None, self.idx
            )
            arg_defaults = compute_arg_defaults(mod_def.arguments, list(elem.choice))
            arg_names = (
                {a.id: a.name for a in mod_def.arguments.argument if a.name}
                if mod_def.arguments is not None
                else {}
            )
            return ModuleNode(
                elem.id,
                subtree,
                ref_id,
                arguments,
                param_ref_defaults,
                arg_defaults,
                arg_names,
                compute_param_ref_bases(
                    mod_def.static.parameter_refs if mod_def.static else None, self.idx
                ),
            )
        elif isinstance(elem, ParameterRefRef):
            # Leaf parameter widget; resolve ParameterRef/Parameter/ParameterType now
            pr = self.idx.parameter_refs.get(elem.ref_id)
            assert pr is not None, f"ParameterRef {elem.ref_id!r} not found in static"
            param = self.idx.parameters.get(pr.ref_id)
            assert param is not None, f"Parameter {pr.ref_id!r} not found in static"
            pt = self.idx.parameter_types.get(param.parameter_type)
            assert pt is not None, (
                f"ParameterType {param.parameter_type!r} not found in static"
            )
            if pt.plugin and pt.id not in self._plugin_warned:
                self._plugin_warned.add(pt.id)
                logger.warning(
                    "ParameterType %s uses unsupported plugin %s; shown read-only",
                    pt.id,
                    pt.plugin,
                )
            # Record this ref as widget-rendered so Choose/Repeat gates on it count toward activeness.
            self._widget_param_refs.add(elem.ref_id)
            if not self._module_depth:
                self.application_marked_refs.add(elem.ref_id)
            return ParameterRefRefNode(elem, pr, param, pt, widgets=self._widgets)
        elif isinstance(elem, ComObjectRefRef):
            cor = self.idx.com_object_refs.get(elem.ref_id)
            co = self.idx.com_objects.get(cor.ref_id) if cor else None
            return ComObjectRefRefNode(elem, cor, co, share=self._shared)
        elif isinstance(elem, ParameterSeparator):
            # Leaf: label or divider between parameters
            return ParameterSeparatorNode(elem)
        elif isinstance(elem, Button):
            # Leaf: button wired to a load-procedure action
            return ButtonNode(elem)
        elif isinstance(elem, BinaryDataRef):
            # Leaf: binary blob from the application's Static section
            return BinaryDataRefNode(elem)
        elif isinstance(elem, Assign):
            # Leaf: pins a parameter to a fixed value; state-only, no UI
            self.has_assigns = True
            if not self._module_depth:
                self.application_marked_refs.add(elem.target_param_ref_ref)
                if elem.source_param_ref_ref is not None:
                    self.application_marked_refs.add(elem.source_param_ref_ref)
            return AssignNode(elem)
        elif isinstance(elem, Rename):
            # Leaf: renames a channel or element inside a choose branch
            return RenameNode(elem)
        return None


def _local_ids_of(
    idx: ApplicationIndexer, scopes: tuple[object, ...]
) -> dict[str, str]:
    """The local ids looked up in UIs of the application of ``idx`` with the module scopes
    ``scopes`` (of the last few kinds of scopes, kept with the indexer)."""
    local_ids = idx.local_ids
    found = local_ids.get(scopes)
    if found is None:
        if len(local_ids) >= 64:
            local_ids.clear()
        found = local_ids[scopes] = {}
    elif len(found) >= 1 << 17:
        found.clear()
    return found


class _Placed:
    """The scopes of an evaluated state in their order (the application's first, then the
    module instances level by level), with what UIs of the application with the same module
    scopes (``key``, see :meth:`ParameterState.scopes`) found in theirs, kept with the indexer
    (of the last few kinds of scopes): the position of the scope of each ref looked up and its
    local id, and the refs grouped by their scopes (see :meth:`DynamicUI._group_by_scope`)."""

    __slots__ = ("_positions", "key", "places", "scopes")

    def __init__(self, idx: ApplicationIndexer, state: ParameterState) -> None:
        self.key = state.scopes()
        scopes: list[ParameterState] = [state]
        n = 0
        while n < len(scopes):
            scopes.extend(scopes[n].module_children())
            n += 1
        self.scopes = scopes
        self._positions: dict[int, int] | None = None
        places = idx.scope_places.get(self.key)
        if places is None:
            if len(idx.scope_places) >= 64:
                idx.scope_places.clear()
            places = idx.scope_places[self.key] = {}
        self.places = places

    def position(self, scope: ParameterState) -> int | None:
        """Where ``scope`` is among the scopes; None for another one."""
        positions = self._positions
        if positions is None:
            positions = self._positions = {
                id(found): n for n, found in enumerate(self.scopes)
            }
        return positions.get(id(scope))


def _com_object_number(ref_id: str) -> str:
    """A com-object ref canonicalized by dropping ONLY the terminal ComObjectRef qualifier
    (``_R-<m>``), while preserving any module-instance path (``MD-…_M-…_MI-…_O-…``).

    Two refs of the SAME object differ only in ``R-``; the imported instance and the parameter-driven
    derivation can pick a different ``R-`` for one object (e.g. after a channel is deactivated and
    re-activated), so section activeness is matched on this identity, not the full ref. Stripping
    ONLY the terminal ``_R-<m>`` (not down to ``O-<n>``) keeps distinct module instances distinct —
    otherwise one stored ``O-2`` would keep every repeated module instance's ``O-2`` section alive."""
    head, sep, tail = ref_id.rpartition("_")
    if sep and tail.startswith("R-"):
        return head
    return ref_id


def _subtree_activeness(
    node: UiNode, instantiated: set[str], instantiated_nums: set[str]
) -> tuple[bool, bool]:
    """Return ``(has_com_object, has_instantiated_com_object)`` for ``node``'s subtree.

    A subtree com-object counts as instantiated if its full ref matches, OR its ComObject id
    (``O-<n>``) matches an instantiated object (see :func:`_com_object_number`)."""
    from .ui import UiComObject, UiParameterBlock, UiTab

    has_co = has_inst = False
    stack: list[UiNode] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, UiComObject):
            has_co = True
            if (
                current.ref_id in instantiated
                or _com_object_number(current.ref_id) in instantiated_nums
            ):
                has_inst = True
        elif isinstance(current, (UiTab, UiParameterBlock)):
            stack.extend(current.children)
    return has_co, has_inst


def _collect_refs(node: UiNode, params: set[str], cos: set[str]) -> None:
    """Add every UiParameter and UiComObject ref id in ``node``'s subtree."""
    from .ui import UiComObject, UiParameter, UiParameterBlock, UiTab

    stack: list[UiNode] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, UiComObject):
            cos.add(current.ref_id)
        elif isinstance(current, UiParameter):
            params.add(current.ref_id)
        elif isinstance(current, (UiTab, UiParameterBlock)):
            stack.extend(current.children)


def _prune_inactive(
    nodes: list[UiNode],
    instantiated: set[str],
    instantiated_nums: set[str],
    dropped_params: set[str],
    dropped_cos: set[str],
    kept_params: set[str],
    kept_cos: set[str],
) -> list[UiNode]:
    """Drop inactive-channel sections; record dropped vs kept parameter/com-object refs.

    A ``UiTab``/``UiParameterBlock`` whose subtree carries com objects but none is
    instantiated is dropped (its refs go to ``dropped_*``). Surviving containers are
    pruned recursively; their leaf refs go to ``kept_*`` so a ref shared with a live
    section is never deactivated."""
    import dataclasses

    from .ui import UiComObject, UiParameter, UiParameterBlock, UiTab

    result: list[UiNode] = []
    for node in nodes:
        if isinstance(node, (UiTab, UiParameterBlock)):
            has_co, has_inst = _subtree_activeness(
                node, instantiated, instantiated_nums
            )
            if has_co and not has_inst:
                _collect_refs(node, dropped_params, dropped_cos)
                continue
            pruned = _prune_inactive(
                list(node.children),
                instantiated,
                instantiated_nums,
                dropped_params,
                dropped_cos,
                kept_params,
                kept_cos,
            )
            result.append(dataclasses.replace(node, children=tuple(pruned)))
        else:
            if isinstance(node, UiComObject):
                kept_cos.add(node.ref_id)
            elif isinstance(node, UiParameter):
                kept_params.add(node.ref_id)
            result.append(node)
    return result


def _as_int(value: object) -> int | None:
    try:
        number = float(str(value))
    except ValueError:
        return None
    return int(number) if number.is_integer() else None


def _same_value(value: str, current: str, tc: object, text_encoding: str) -> bool:
    """Whether ``value`` (as the parameter type ``tc`` writes it) is the value ``current``: the
    same value of the type, numbers of a float type compared as numbers."""
    try:
        current = check_value(current, tc, text_encoding=text_encoding)
    except ValueError:
        return False
    if isinstance(tc, ParameterTypeTypeFloat):
        return float(value) == float(current)
    return value == current


def _has_parameter_dialog(app: ApplicationProgram) -> bool:
    """Whether the application brings its own parameter dialog (a manufacturer UI plug-in)."""
    extension = app.static.extension
    return bool(extension is not None and extension.ets_ui_plugin)


def _param_page_ids(
    nodes: Sequence[UiNode],
    page: str | None = None,
    acc: dict[str, str | None] | None = None,
) -> dict[str, str | None]:
    """Map each parameter's ref id to the id of the ParameterBlock it currently sits under (``None``
    when directly under a tab or the root). Used to tell which parameters a re-home moved."""
    from .ui import UiParameter, UiParameterBlock, UiTab

    if acc is None:
        acc = {}
    for node in nodes:
        if isinstance(node, UiParameter):
            acc[node.ref_id] = page
        elif isinstance(node, UiParameterBlock):
            _param_page_ids(node.children, node.id, acc)
        elif isinstance(node, UiTab):
            _param_page_ids(node.children, page, acc)
    return acc


def _rehome_to_pages(
    nodes: list[UiNode],
    page_for: Callable[[str], str | None],
    display_order: Callable[[str], int | None],
) -> list[UiNode]:
    """Move each parameter onto the page its enclosing selectors name, rather than the
    ParameterBlock it is nested under in the dynamic XML.

    A parameter's page is the block whose ParamRefId is the innermost of its enclosing ``choose``
    selectors naming a block (``page_for``), which can differ from the block it physically sits in.
    This re-homes such parameters so the displayed pages match the selector model.
    Presentation-only: it reorders an already-settled UI tree and changes neither which
    parameters/objects are active nor their values.

    Guards keep it safe to run on every application:

    * a destination must be a NON-inline, NON-hidden block whose ParamRefId is unique among the
      present blocks — an ambiguous ParamRefId (e.g. repeated blocks) is skipped so a parameter is
      never duplicated across several blocks;
    * a parameter keeps its enclosing NON-inline page, so one already on the right page is not pulled
      out of an inline/read-only group inside it;
    * a parameter under a hidden block is left where it is (a hidden page's own relocation stands);
    * moved parameters merge into the destination by display order without disturbing the block's
      existing children."""
    from .ui import UiParameter, UiParameterBlock, UiTab

    # The single eligible destination block per ParamRefId: a block is eligible only when it is a
    # real page (not inline), is shown (not hidden, nor under a hidden ancestor). A ParamRefId
    # carried by more than one such block is ambiguous and excluded (value ``None``). Insertion keys
    # on this exact block instance, so an inline/hidden namesake sharing the ParamRefId never
    # receives a copy.
    eligible_block: dict[str, UiParameterBlock | None] = {}
    # Depth first in document order (see _depth_first).
    found: list[tuple[UiNode, bool]] = [(n, False) for n in reversed(nodes)]
    while found:
        n, hidden_anc = found.pop()
        if isinstance(n, UiParameterBlock):
            hidden = hidden_anc or n.hidden
            if n.param_ref_id and not n.inline and not hidden:
                eligible_block[n.param_ref_id] = (
                    None if n.param_ref_id in eligible_block else n
                )
            found.extend((c, hidden) for c in reversed(n.children))
        elif isinstance(n, UiTab):
            found.extend((c, hidden_anc) for c in reversed(n.children))
    eligible = {ref for ref, block in eligible_block.items() if block is not None}
    if not eligible:
        return nodes

    moved_ids: set[int] = set()
    moved_by_target: dict[str, list[UiParameter]] = {}
    planned: list[tuple[UiNode, str | None, bool]] = [
        (n, None, False) for n in reversed(nodes)
    ]
    while planned:
        n, page, hidden_anc = planned.pop()
        if isinstance(n, UiParameter):
            target = page_for(n.ref_id)
            if (
                not hidden_anc
                and target is not None
                and target in eligible
                and target != page
            ):
                moved_ids.add(id(n))
                moved_by_target.setdefault(target, []).append(n)
        elif isinstance(n, UiParameterBlock):
            # A non-inline block is the page for its contents; an inline group keeps the
            # enclosing page so its members are not lifted out of it.
            inner = n.param_ref_id if (n.param_ref_id and not n.inline) else page
            planned.extend(
                (c, inner, hidden_anc or n.hidden) for c in reversed(n.children)
            )
        elif isinstance(n, UiTab):
            planned.extend((c, page, hidden_anc) for c in reversed(n.children))
    if not moved_ids:
        return nodes

    def merge(kept: tuple[UiNode, ...], extra: list[UiParameter]) -> tuple[UiNode, ...]:
        # Insert the moved parameters among the kept children by display order, leaving the existing
        # children (and any separators/sub-blocks) in their original relative positions.
        extra = sorted(extra, key=lambda p: display_order(p.ref_id) or 0)
        out: list[UiNode] = []
        i = 0
        for child in kept:
            if isinstance(child, UiParameter):
                order = display_order(child.ref_id) or 0
                while i < len(extra) and (display_order(extra[i].ref_id) or 0) < order:
                    out.append(extra[i])
                    i += 1
            out.append(child)
        out.extend(extra[i:])
        return tuple(out)

    return [
        _rebuild_rehomed(n, moved_ids, eligible_block, moved_by_target, merge)
        for n in nodes
        if id(n) not in moved_ids
    ]


def _rebuild_rehomed(
    n: UiNode,
    moved_ids: set[int],
    eligible_block: Mapping[str, object],
    moved_by_target: Mapping[str, list[UiParameter]],
    merge: Callable[[tuple[UiNode, ...], list[UiParameter]], tuple[UiNode, ...]],
) -> UiNode:
    """``n`` without the moved parameters (``moved_ids``), and with those moved to it when it is
    their page's one eligible block (see _rehome_to_pages)."""
    import dataclasses

    from .ui import UiParameterBlock, UiTab

    if isinstance(n, UiParameterBlock | UiTab):
        kept = tuple(
            _rebuild_rehomed(c, moved_ids, eligible_block, moved_by_target, merge)
            for c in n.children
            if id(c) not in moved_ids
        )
        # Insert only into the one eligible block instance for this ParamRefId - not every
        # block that happens to share it (an inline/hidden namesake would otherwise duplicate).
        if (
            isinstance(n, UiParameterBlock)
            and n.param_ref_id
            and eligible_block.get(n.param_ref_id) is n
        ):
            extra = moved_by_target.get(n.param_ref_id, [])
            if extra:
                kept = merge(kept, extra)
        return dataclasses.replace(n, children=kept)
    return n


class DynamicUI:
    __slots__ = (
        "_active_refs",
        "_active_snapshot",
        "_allocation_param_refs",
        "_app",
        "_application_marked_refs",
        "_explore_param_refs",
        "_gate_row",
        "_has_assigns",
        "_idx",
        "_local_ids",
        "_located",
        "_module_gates",
        "_object_gates",
        "_object_param_refs",
        "_page_for",
        "_parameter_gates",
        "_program_pin",
        "_scope_ids",
        "_scope_places",
        "_selector_param_refs",
        "_selector_tested_values",
        "_state",
        "_tree",
        "_ui",
        "_union_competitors",
        "eval_memo",
        "project_code_page",
        "script_abort",
        "script_env",
    )

    def __init__(
        self,
        app: ApplicationProgram,
        parameter_instance_refs: list[ParameterInstanceRef] | None = None,
        module_instances: list[ModuleInstance] | None = None,
        com_object_instance_refs: list[ComObjectInstanceRef] | None = None,
        tree_builder: DynamicTreeBuilder | None = None,
        project_code_page: str | None = None,
        parameter_values: Mapping[str, str] | None = None,
        *,
        keep_assigned: bool = False,
        program_pin: EvaluationPin | None = None,
    ) -> None:
        """``parameter_values``: values by ref id, as ``parameter_instance_refs`` give them
        (after them; see :meth:`GlobalState.from_project`). When resolving an application,
        pass the ``program_pin`` returned with its program and tree by ``resolved(pin=True)``.

        An Assign writes its target when it starts applying and whenever its source changes;
        in between the target keeps its value, also one set directly. The first evaluation
        starts every Assign that applies: each writes its target, as when a device is
        calculated from its stored values anew. With ``keep_assigned`` the values are those an
        earlier evaluation of the device left (a device built again after an edit): an
        Assign that applies keeps a given value of its target and writes only a target
        without one, as if that evaluation went on."""
        # The builder (indexer + node tree) is a pure function of the app program and is read-only
        # during eval, so callers share one across all devices of the same app (see
        # Application.tree_builder) instead of rebuilding it per device.
        self._app = app
        self._program_pin = program_pin if program_pin is not None else pin_program(app)
        builder = tree_builder if tree_builder is not None else DynamicTreeBuilder(app)
        # The device's project ``CodePage`` (None: the system language); some applications encode
        # their text parameters with it (see :attr:`text_encoding`).
        self.project_code_page = project_code_page
        self._tree = builder.tree
        self._idx = builder.idx
        self._allocation_param_refs = builder.allocation_param_refs
        self._application_marked_refs = builder.application_marked_refs
        self._object_param_refs = builder.object_param_refs
        self._parameter_gates = builder.parameter_gates
        self._object_gates = builder.object_gates
        self._module_gates = builder.module_gates
        self._gate_row: Callable[[_GateIndex, int], frozenset[str]] | None = None
        self._selector_param_refs = builder.selector_param_refs
        self._has_assigns = builder.has_assigns
        self._explore_param_refs = builder.explore_param_refs
        self._selector_tested_values = builder.selector_tested_values
        self._union_competitors = builder.union_competitors
        self._page_for = builder.page_param_for
        self._state: GlobalState = GlobalState.from_project(
            parameter_instance_refs=parameter_instance_refs,
            module_instances=module_instances,
            com_object_instance_refs=com_object_instance_refs,
            app_id=app.id,
            padded_ref_ids=self._idx.padded_ref_ids,
            parameter_values=parameter_values,
        )
        if keep_assigned:
            self._state.mark_seeded()
        self._ui: list[UiNode] | None = None
        # The parameter-driven active com-object set, snapshotted from the same settle that builds
        # ``_ui`` (before the inactive-channel prune, matching the standalone derivation). Lets a
        # read of the active set reuse the UI settle instead of running its own, and is cleared
        # together with ``_ui`` on every state change (see ``_invalidate``).
        self._active_snapshot: tuple[EvalCapture | None, frozenset[str]] | None = None
        # The active parameter refs of the last evaluation, read again and again (see
        # :meth:`active_parameter_ref_ids`); cleared with ``_ui``.
        self._active_refs: frozenset[str] | None = None
        # The scope and local id of each ref looked up in the evaluated state (see _locate);
        # cleared with ``_ui``.
        self._located: dict[str, tuple[ParameterState, str]] = {}
        # The module instances of the evaluated state by their ids (see _locate); cleared
        # with ``_located``.
        self._scope_ids: dict[str, list[ModuleState]] | None = None
        # The local ids of the refs looked up, shared by the UIs with the same module scopes
        # (see local_ref_id); cleared with ``_ui``.
        self._local_ids: dict[str, str] | None = None
        # The scopes of the evaluated state in their order, with where the UIs with the same
        # module scopes found refs (see _placed); cleared with ``_ui``.
        self._scope_places: _Placed | None = None
        self.script_env: JScriptEnv | None = None
        self.script_abort: AbortToken | None = None
        # What the nodes gave in evaluations of other UIs of the program alike (see
        # EvalMemo), set by whoever evaluates many of them; None: each evaluated anew.
        self.eval_memo: EvalMemo | None = None

    def _invalidate(self) -> None:
        """Drop the cached UI and the active-set snapshot after a state change."""
        self._ui = None
        self._active_snapshot = None
        self._active_refs = None
        self._located = {}
        self._scope_ids = None
        self._local_ids = None
        self._scope_places = None

    def _discover_union_activity(self) -> list[UiNode] | None:
        """Discovery pass ahead of a render eval: evaluate the tree WITHOUT union suppression so every
        reached Union member is marked active, then freeze that as the discovery snapshot. The render
        pass reads it (is_discovered_active) to pick each Union's active overlay order-independently —
        the reached member wins, not a sibling carrying a stale explicit value from an inactive
        branch (which would drop a freshly-activated member's content).

        The discovery is settled like the render pass (see :meth:`_settle`), so the members
        reached are those of the settled values and active parameters: a Choose on a parameter
        that is not active selects nothing here either, and a member selected by a value an Assign
        writes later in the tree is reached; a single traversal order does not decide which
        overlay wins.

        Returns the tree of the last pass when a render pass would evaluate it the same way:
        the discovery settled, and no Choose on a union member it reached is suppressed by the
        snapshot (the only difference between the two kinds of pass). The render pass would then
        repeat that last pass: from the same values, gated by the same parameters. Settled, the
        snapshot holds the parameters the gates hold: a Choose it suppresses is on a parameter
        that is not active, which selected nothing in the last pass and selects nothing in the
        render pass either way. So the render pass repeats the last pass with such Chooses too
        when no write of that pass changed a value at any point and nothing is left to give back
        (see :meth:`ParameterState.pass_kept_values`): its Assigns, which write where their
        source has another value than in that pass, write nothing then, and each read gives what
        it gave."""
        self._state.clear_gate()
        chooses: list[tuple[ParameterState, str, Collection[str]]] = []

        def make_ctx() -> EvalContext:
            chooses.clear()
            return EvalContext(
                self._state,
                idx=self._idx,
                union_suppress=False,
                union_chooses=chooses,
                handed=set(),
                memo=self.eval_memo,
            )

        tree, settled = self._settle(make_ctx)
        self._state.snapshot_discovered_active()
        if not settled or (
            any(
                not scope.is_discovered_active(param)
                and any(scope.is_discovered_active(sibling) for sibling in siblings)
                for scope, param, siblings in chooses
            )
            and not self._state.pass_kept_values()
        ):
            return None
        return tree

    def _settle(self, make_ctx: Callable[[], EvalContext]) -> tuple[list[UiNode], bool]:
        """Evaluate the tree until a pass changes neither the active parameters nor a value or
        text that an Assign or a Rename writes, at most ``_MAX_GATE_PASSES`` times; the tree of
        the last pass, and whether it settled before the limit. Each pass gates Chooses by the
        parameters active in the pass before, so a Choose renders nothing when its parameter is
        not active, wherever in the tree it is shown or assigned; and a node read before a write
        saw the old value, so the pass after it sees the new one.

        A pass that changed no value or text, after which each Choose it reached would select
        what it selected (its parameter as active, or as inactive, as before), is what the next
        pass would do again: that pass would settle, and is left out.

        The Assigns of the last pass are those that apply from then on: one writes its target
        again only when it starts applying or its source changes (see
        :meth:`ParameterState.run_assign`)."""
        tree: list[UiNode] = []
        settled = False
        for n in range(_MAX_GATE_PASSES):
            self._state.reset_active()
            ctx = make_ctx()
            checks: GateChecks = []
            ctx.record_gate_checks(checks)
            try:
                tree = self._tree.eval(ctx)
            finally:
                ctx.end_pass()
            self._state.undo_ungated_assigns()
            self._state.give_back_lapsed_assigns()
            gate_changed = self._state.update_gate_active()
            if self._state.pass_changed_state():
                continue
            if not gate_changed or (
                n + 1 < _MAX_GATE_PASSES
                and all(
                    scope.is_gate_active(ref_id) is active
                    for scope, ref_id, active in checks
                )
            ):
                settled = True
                break
        self._state.commit_assigns()
        return tree, settled

    def _eval_settled(
        self, capture: Callable[[], EvalCapture] | None = None
    ) -> tuple[list[UiNode], EvalCapture | None]:
        """Evaluate until settled (see :meth:`_settle`), after the union discovery.
        ``capture`` makes a fresh capture for each pass; the one of the last pass is returned."""
        discovered = self._discover_union_activity()
        if discovered is not None and capture is None:
            # The render pass would repeat the last pass of the discovery, and settle with it.
            return discovered, None
        result: EvalCapture | None = None

        def make_ctx() -> EvalContext:
            nonlocal result
            result = capture() if capture is not None else None
            return EvalContext(
                self._state,
                idx=self._idx,
                capture=result,
                handed=set(),
                memo=self.eval_memo,
            )

        tree, _settled = self._settle(make_ctx)
        return tree, result

    def _build_ui(self, *, capture_active: bool) -> None:
        """Settle the tree and cache the pruned UI. When ``capture_active`` is set, also record
        the parameter-driven active com-object set from the SAME settle (before the prune), so a
        following :meth:`active_parameter_driven_com_object_ref_ids` reuses this evaluation instead
        of running another full settle."""
        capture = (lambda: EvalCapture(None)) if capture_active else None
        self._active_refs = None
        self._located = {}
        self._scope_ids = None
        self._local_ids = None
        self._scope_places = None
        self._ui, result = self._eval_settled(capture)
        self._state.trim_to_active()
        if capture_active:
            active = frozenset(self._state.active_param_refs() or set())
            self._active_snapshot = (result, active)
        self._prune_inactive_channels()
        # Final presentation step: a parameter is on the page it is nested in. An application
        # converted from the older product format builds its pages by display order instead.
        if not self._app.pre_ets4_style:
            return
        if not _has_parameter_dialog(self._app):
            self._ui = pages_by_display_order(self._ui, self._display_order)
            return
        # A converted application with a parameter dialog of its own (a UI plug-in) has no generic
        # pages to follow; its display orders do not express its pages. It keeps the editor's own
        # layout: a parameter's page is named by an enclosing choose on a page's heading where that
        # is another page than the block it is nested under, and display order places the
        # parameters the re-home did not move (e.g. a threshold setting left inline on its channel).
        before = _param_page_ids(self._ui)
        self._ui = _rehome_to_pages(self._ui, self._page_for, self._display_order)
        rehomed = frozenset(
            ref
            for ref, page in _param_page_ids(self._ui).items()
            if before.get(ref) != page
        )
        self._ui = place_hidden_parameters(
            self._ui, self._display_order, pinned=rehomed
        )

    @property
    def evaluated(self) -> bool:
        """Whether the UI is evaluated for its state (see :meth:`ui`)."""
        return self._ui is not None

    def ui(self) -> list[UiNode]:
        if self._ui is None:
            self._build_ui(capture_active=False)
        assert self._ui is not None
        return self._ui

    def _display_order(self, ref_id: str) -> int | None:
        ref = self._idx.parameter_refs.get(ref_id)
        return ref.display_order if ref is not None else None

    def _prune_inactive_channels(self) -> None:
        """Drop UI sections of channels the device did not instantiate.

        When a project provides the instantiated com objects (an imported device),
        a section that carries com objects of which none is instantiated is an
        inactive channel: the parameter-driven UI over-activates it at its defaults
        (e.g. the individual A/B/C/D channels of a dimmer set to "2x Tunable White"),
        but activeness is derived from the stored group objects. Such sections are
        removed from the UI and their parameters/com objects (those exclusive to the
        dropped sections) are deactivated, so they are neither shown nor encoded."""
        instantiated = self._state.com_obj_instance_ref_ids()
        if not instantiated or self._ui is None:
            return
        instantiated_nums = {_com_object_number(r) for r in instantiated}
        dropped_params: set[str] = set()
        dropped_cos: set[str] = set()
        kept_params: set[str] = set()
        kept_cos: set[str] = set()
        self._ui = _prune_inactive(
            self._ui,
            instantiated,
            instantiated_nums,
            dropped_params,
            dropped_cos,
            kept_params,
            kept_cos,
        )
        # Only deactivate refs that do not also occur in a surviving section.
        self._state.discard_active_refs(
            dropped_params - kept_params, dropped_cos - kept_cos
        )

    def eval_unpruned_ui(self) -> list[UiNode]:
        """Evaluate the dynamic tree against the CURRENT parameters WITHOUT the inactive-channel
        prune, returning the resulting UI nodes. Used to compute the parameter-driven "should-exist"
        com-object set — ``_prune_inactive_channels`` biases toward the stale saved instances, so it
        must be skipped here. Invalidates the cached ``ui()`` so the next call recomputes (and
        re-prunes) cleanly."""
        tree, _ = self._eval_settled()
        self._state.trim_to_active()
        self._invalidate()
        return tree

    def com_objects_controlled_by(self, param_ref_id: str) -> set[str]:
        """The (instance-qualified) com-object ref-ids that ``param_ref_id`` gates at the CURRENT
        parameter value: every com-object emitted under a Choose/Repeat driven by that parameter.
        Invalidates the cached ``ui()`` so the next call recomputes cleanly."""
        _, capture = self._eval_settled(lambda: EvalCapture(param_ref_id))
        self._state.trim_to_active()
        self._invalidate()
        return capture.controlled_ref_ids() if capture is not None else set()

    def parameters_controlling(self, com_object_ref_id: str) -> list[str]:
        """The other way round of :meth:`com_objects_controlled_by`: the (instance-qualified)
        parameters that decide whether the device has the com-object ``com_object_ref_id`` now,
        those of the Chooses and Repeats around it from the outer to the inner one. Of an object
        listed in several places, those of each place the current values reach, in the order of
        the tree. Selectors no page ever shows are not among them; the others may be on a page
        that is not shown now. Evaluated on a copy of the settled state."""
        self.ui()
        snapshot = self._active_snapshot
        capture = snapshot[0] if snapshot is not None else None
        if capture is None:
            capture = EvalCapture()
            state = copy.deepcopy(self._state)
            state.reset_alloc_positions()
            self._tree.eval(EvalContext(state, idx=self._idx, capture=capture))
        chains = capture.chains.get(com_object_ref_id, ())
        return list(dict.fromkeys(param for chain in chains for param in chain))

    def active_parameter_driven_com_object_ref_ids(self) -> set[str]:
        """The com-object ref-ids the device should instantiate for its CURRENT parameter values —
        the parameter-driven active set, matching what a genuine import materialises.

        Computed in a single eval via chain-AND: an object is included iff some emission of it has EVERY
        Choose/Repeat gate on its path driven by an ACTIVE parameter (a parameter is active iff it is
        rendered as a widget somewhere), or it is ungated (an unconditional/global object). This keeps
        channels a function genuinely activates (their selector parameter is active) and the
        always-present objects, while excluding the channel over-activation of the raw tree — e.g. an
        individual channel whose objects sit under an outer selector that is NOT active because its
        widget only lives in a different function branch. Shares the UI settle via the active-set
        snapshot (see :meth:`_build_ui`), so it does not run its own evaluation when ``ui()`` is
        current for the same state."""
        if self._active_snapshot is None:
            self._build_ui(capture_active=True)
        assert self._active_snapshot is not None
        capture, active = self._active_snapshot
        return capture.active_ref_ids(active) if capture is not None else set()

    def get_module_instances(self) -> list[tuple[str, str]]:
        """After eval, list ``(instance_id, ref_id)`` per top-level module instance."""
        self.ui()
        return [(iid, rid) for iid, rid, _ in self._state.module_instances()]

    def parameter_ref_ids(self) -> list[str]:
        """Every ParameterRef of the device, set or not, qualified: the application's in the
        order it lists them, then each module instance's (a submodule instance's after the
        instance it is in) in the order its definition lists them."""
        self.ui()
        idx = self._idx
        by_owner: dict[str | None, list[str]] = {}
        for ref_id in idx.parameter_refs:
            by_owner.setdefault(idx.ref_owner.get(ref_id), []).append(ref_id)
        result = list(by_owner.get(None, ()))
        # Each instance before the instances in it (see _depth_first).
        pending = list(reversed(list(self._state.module_children())))
        while pending:
            child = pending.pop()
            if child.ref_id is not None:
                result.extend(
                    child.qualify(ref) for ref in by_owner.get(child.ref_id, ())
                )
            pending.extend(reversed(list(child.module_children())))
        return result

    def get_module_instance_arguments(self) -> dict[str, list[tuple[str, str]]]:
        """After eval, the arguments of each top-level module instance as a project stores them:
        ``(argument ref id relative to the application, value)``, numbers resolved (allocators and
        base values applied)."""
        self.ui()
        result: dict[str, list[tuple[str, str]]] = {}
        for iid, _, args in self._state.module_instances():
            values: list[tuple[str, str]] = []
            for ref_id, arg in args.items():
                value = getattr(arg, "value", None)
                if value is not None:
                    values.append((ref_id, str(value)))
            result[iid] = values
        return result

    def module_load_controls(self) -> dict[int, list[object]]:
        """After eval, the load controls of the module instances by the merge id of their
        definition's load procedure: each instance's in the order of the instances, with its
        arguments applied and its parameters' ``choose`` resolved (see
        :mod:`.module_procedures`)."""
        from .module_procedures import module_load_controls

        self.ui()
        return module_load_controls(self._state, self._idx)

    def set_com_obj_instance_ref(self, ref_id: str, coir: ComObjectInstanceRef) -> None:
        self._state.set_com_obj_instance_ref(ref_id, coir)
        self._invalidate()

    def set_com_obj_instance_refs(self, coirs: Iterable[ComObjectInstanceRef]) -> None:
        """Make ``coirs`` the com objects the device instantiated (see
        :meth:`instantiated_com_object_ref_ids`), replacing those it had."""
        self._state.set_com_obj_instance_refs(coirs)
        self._invalidate()

    def instantiated_com_object_ref_ids(self) -> set[str]:
        """Com-object ref ids the device actually instantiated (from saved project state).

        Empty for a device configured from scratch. A download uses this as the
        authoritative set of active com objects (matching the device GroupObjectTree),
        rather than the parameter-driven visible set, which can over-activate objects
        of channel modes the device is not in."""
        return self._state.com_obj_instance_ref_ids()

    def product_com_object_flags(self, ref_id: str) -> dict[str, bool] | None:
        """The flags the product gives a (possibly module-qualified) com-object, without what
        the device changed: those of its ComObjectRef, else of the ComObject. None when the
        application has no such object."""
        from .nodes.com_object_ref_ref import product_flags

        cor = self._idx.com_object_refs.get(self.local_ref_id(ref_id))
        if cor is None:
            return None
        return product_flags(cor, self._idx.com_objects.get(cor.ref_id))

    def declared_com_objects(self) -> list[dict[str, object]]:
        """Every com-object the application DECLARES (application- and module-level), read from the
        static index — a SUPERSET of the currently active objects, for planning before switching a
        function. Values are the static declarations: ``name``/``function_text`` are templates (no
        parameter or module-argument substitution) and ``number`` is the base (a module instance
        offsets it). This is NOT a reachability proof — a declared object may never be activatable in
        a given configuration; the active, linkable set is the UI's own com-objects."""
        from .nodes.com_object_ref_ref import dpt_codes

        out: list[dict[str, object]] = []
        for ref_id, cor in self._idx.com_object_refs.items():
            co = self._idx.com_objects.get(cor.ref_id)
            size = cor.object_size or (co.object_size if co else None)
            out.append(
                {
                    "ref_id": ref_id,
                    "number": co.number if co else 0,
                    "name": cor.text
                    or (co.text if co else None)
                    or cor.name
                    or (co.name if co else None)
                    or "",
                    "function_text": cor.function_text
                    or (co.function_text if co else None)
                    or "",
                    "dpt": list(
                        dpt_codes(
                            cor.datapoint_type or [],
                            co.datapoint_type if co else [],
                        )
                    ),
                    "object_size": size.value if size is not None else "",
                }
            )
        return out

    def segment_base_addrs(self) -> dict[str, int]:
        return {
            sid: self._idx.segment_base_addr(sid) for sid in self._idx.code_segments
        }

    def segment_sizes(self) -> dict[str, int]:
        """Byte length of each code segment, independent of parameter encoding.

        Recover sizes its read-back from these (how many bytes to read at each segment
        base, and the com object table extent). Unlike :meth:`encode_to_memory_masked`
        this runs no value encoding, so a default that cannot be encoded never blanks out
        the whole read.
        """
        return {
            sid: len(segment_seed(seg)) for sid, seg in self._idx.code_segments.items()
        }

    def encode_to_memory(self) -> dict[str, bytes]:
        """Pack the current parameter state into per-segment byte buffers."""
        self.ui()  # refresh state
        self.validate_parameter_values()
        return encode_to_memory(
            self._app,
            self._idx,
            download_param_values(self._app, self._idx, self._state),
            self._state,
            self.text_encoding,
        )

    def encode_to_memory_masked(self) -> dict[str, tuple[bytes, bytes]]:
        """Encode into ``{segment_id: (data, mask)}``; mask marks written bytes."""
        self.ui()  # refresh state
        self.validate_parameter_values()
        return encode_to_memory_masked(
            self._app,
            self._idx,
            download_param_values(self._app, self._idx, self._state),
            self._state,
            self.text_encoding,
        )

    def decode_memory_parameters(
        self, segments: Mapping[str, bytes]
    ) -> dict[str, str | None]:
        """Best-effort inverse of :meth:`encode_to_memory` for recovering values.

        Decodes each top-level static memory parameter's value from the given
        segment bytes (read off a device). ``None`` marks a parameter whose type
        cannot be reconstructed from bytes alone; module-instanced parameters are
        skipped (see :func:`decode_memory_parameters`).
        """
        self.ui()
        return decode_memory_parameters(
            self._app, self._idx, segments, self._state, self.text_encoding
        )

    def decode_property_parameters(
        self, properties: Mapping[TypedPropertyKey, bytes]
    ) -> dict[str, str | None]:
        """Best-effort inverse of :meth:`encode_to_typed_properties` for recovering values.

        Decodes each top-level static property-backed parameter's value from the
        given property bytes (read off a device, keyed as by
        :meth:`encode_to_typed_properties`). ``None`` marks an unreconstructable
        value; module-instanced parameters are skipped (see
        :func:`decode_property_parameters`).
        """
        self.ui()
        return decode_property_parameters(
            self._app, self._idx, properties, self._state, self.text_encoding
        )

    def state_layout(self) -> tuple[object, ...]:
        """What the parameter state holds (see :meth:`ParameterState.layout`), with the code page:
        two UIs of one program, neither evaluated yet, with the same layout evaluate alike."""
        return (self.project_code_page, self._state.layout())

    @staticmethod
    def layouts_alike(first: tuple[object, ...], second: tuple[object, ...]) -> bool:
        """Whether two UIs of one program with the state layouts ``first`` and ``second`` (see
        :meth:`state_layout`), neither evaluated yet, evaluate alike: the same code page, and
        states alike (see :func:`~xknxeditor.prod.parser_v2.state.layouts_alike`)."""
        return first[0] == second[0] and layouts_alike(
            cast("tuple[object, ...]", first[1]), cast("tuple[object, ...]", second[1])
        )

    def decode_stored_parameters(
        self,
        segments: Mapping[str, bytes],
        properties: Mapping[TypedPropertyKey, bytes],
    ) -> dict[str, str | None]:
        """:meth:`decode_memory_parameters`, with :meth:`decode_property_parameters` (of
        non-empty ``properties``) merged over it: the fields both read laid out once."""
        self.ui()
        writes = decode_writes(self._app, self._idx, self._state)
        decoded = decode_memory_parameters(
            self._app,
            self._idx,
            segments,
            self._state,
            self.text_encoding,
            writes=writes,
        )
        if properties:
            decoded.update(
                decode_property_parameters(
                    self._app,
                    self._idx,
                    properties,
                    self._state,
                    self.text_encoding,
                    writes=writes,
                )
            )
        return decoded

    def decode_memory_values(
        self, segments: Mapping[str, bytes], parameter_ids: Collection[str]
    ) -> dict[str, str | None]:
        """What :meth:`decode_memory_parameters` gives the parameters ``parameter_ids`` (those
        it decodes): of the application's own read at their fields alone where that tells
        (see :func:`~xknxeditor.prod.parser_v2.encode.decode_memory_values`)."""
        self.ui()
        found = decode_memory_values(
            self._app,
            self._idx,
            segments,
            self._state,
            parameter_ids,
            self.text_encoding,
        )
        if found is None:
            decoded = self.decode_memory_parameters(segments)
            found = {
                parameter: decoded[parameter]
                for parameter in parameter_ids
                if parameter in decoded
            }
        return found

    def decode_memory_fields(
        self, segments: Mapping[str, bytes], parameter_ids: Collection[str]
    ) -> dict[str, str | None]:
        """The value of each of ``parameter_ids`` read at its field whatever the state (see
        :func:`~xknxeditor.prod.parser_v2.encode.decode_memory_fields`)."""
        return decode_memory_fields(
            self._app, self._idx, segments, parameter_ids, self.text_encoding
        )

    def decode_module_parameters(
        self,
        segments: Mapping[str, bytes],
        properties: Mapping[TypedPropertyKey, bytes],
    ) -> dict[str, str | None]:
        """Decode module-instance parameter values from device memory/properties (keyed as
        by :meth:`encode_to_typed_properties`).

        Uses this UI's evaluated module instances (seed it from the recovered
        top-level parameters first, so the instances match the device). Returns
        ``{qualified_parameter_ref_id: value}``; ``None`` marks unreconstructable
        values.
        """
        self.ui()
        return decode_module_parameters(
            self._app, self._idx, self._state, segments, properties, self.text_encoding
        )

    def decode_parameters_with_instance(
        self,
        segments: Mapping[str, bytes],
        properties: Mapping[TypedPropertyKey, bytes],
        instance_id: str,
        other: DynamicUI,
    ) -> dict[str, str | None] | None:
        """:meth:`decode_stored_parameters` merged with :meth:`decode_module_parameters` of
        this UI's evaluated state with the module instance ``instance_id`` (one the application
        places itself) as ``other`` evaluated it, without evaluating anything; ``None`` when
        either UI makes no such instance.

        An instance's nodes write into the instance's own scope alone, and read only its own
        values and those of the application's scope, which reads none of an instance's. So
        when a UI of the same program, code page and module instances is seeded with this
        UI's values but those of an instance without instances of its own, which it takes from
        ``other``'s seeding, it evaluates to this state with that instance as ``other`` has it,
        and decodes what this returns."""
        other.ui()
        self.ui()
        state = self._state.with_module_child_of(other._state, instance_id)
        if state is None:
            return None
        writes = decode_writes(self._app, self._idx, state)
        decoded = decode_memory_parameters(
            self._app,
            self._idx,
            segments,
            state,
            self.text_encoding,
            writes=writes,
        )
        if properties:
            decoded.update(
                decode_property_parameters(
                    self._app,
                    self._idx,
                    properties,
                    state,
                    self.text_encoding,
                    writes=writes,
                )
            )
        decoded.update(
            decode_module_parameters(
                self._app, self._idx, state, segments, properties, self.text_encoding
            )
        )
        return decoded

    def memory_param_map(self) -> dict[str, dict[int, tuple[str, str]]]:
        """Map {seg_id: {byte_offset: (param_id, value)}} for hex-viewer hovers."""
        self.ui()
        return build_memory_param_map(
            self._app,
            self._idx,
            download_param_values(self._app, self._idx, self._state),
            self._state,
        )

    def written_fields(self) -> WrittenFields:
        """The fields a download writes the parameters' values to, as they are now (see
        :class:`~xknxeditor.prod.parser_v2.encode.WrittenFields`)."""
        self.ui()
        return WrittenFields(
            self._app,
            self._idx,
            download_param_values(self._app, self._idx, self._state),
            self._state,
            self.text_encoding,
        )

    def written_parameter_cells(self) -> dict[tuple[str, int], set[str]]:
        """The parameter ids each byte the active parameters write is written by, all of them
        (see :func:`~xknxeditor.prod.parser_v2.encode.written_parameter_cells`)."""
        self.ui()
        return written_parameter_cells(
            self._app,
            self._idx,
            download_param_values(self._app, self._idx, self._state),
            self._state,
        )

    def stored_parameter_cells(self) -> dict[tuple[str, int], frozenset[str]]:
        """The param-refs stored at each byte, active or not (module instances' qualified); see
        :func:`~xknxeditor.prod.parser_v2.encode.stored_parameter_cells`."""
        self.ui()
        return stored_parameter_cells(self._app, self._idx, self._state)

    def stored_bit_mask(self) -> dict[str, bytes]:
        """The bits the application's own parameters are stored at, active or not, per code
        segment (without module instances); see
        :func:`~xknxeditor.prod.parser_v2.encode.stored_bit_mask`."""
        return stored_bit_mask(self._app, self._idx)

    def parameters_stored_at(
        self, cells: Collection[tuple[str | TypedPropertyKey, int]]
    ) -> dict[tuple[str | TypedPropertyKey, int], list[StoredParameter]]:
        """The parameters stored at each of the bytes ``cells`` of memory and properties,
        active or not; see :func:`~xknxeditor.prod.parser_v2.encode.parameters_stored_at`."""
        self.ui()
        return parameters_stored_at(self._app, self._idx, self._state, cells)

    def stored_property_layout(self) -> PropertyLayout:
        """The param-refs stored at each byte of each property, active or not, and what the
        parameters that are no member of a union write with their default values (module
        instances' qualified); see
        :func:`~xknxeditor.prod.parser_v2.encode.stored_property_layout`."""
        self.ui()
        return stored_property_layout(
            self._app, self._idx, self._state, self.text_encoding
        )

    def written_bit_mask(self) -> dict[str, bytes]:
        """Return {seg_id: bit_mask} marking the bits an active parameter writes.

        Bit granular (one bit per written bit), unlike the byte-granular mask of
        :meth:`encode_to_memory_masked`. A pre-flight uses it to tell a real
        parameter value apart from a bit only rewritten to the segment seed.
        """
        self.ui()
        return written_bit_mask(
            self._app,
            self._idx,
            download_param_values(self._app, self._idx, self._state),
            self._state,
        )

    def encode_to_properties(self) -> dict[PropertyKey, bytes]:
        """Pack PropertyParameter-backed values into interface-object property data."""
        self.ui()
        self.validate_parameter_values()
        return encode_to_properties(
            self._app,
            self._idx,
            download_param_values(self._app, self._idx, self._state),
            self._state,
            self.text_encoding,
        )

    def encode_to_typed_properties(self) -> dict[TypedPropertyKey, bytes]:
        """:meth:`encode_to_properties` keyed with the object type of objects addressed by type."""
        self.ui()
        self.validate_parameter_values()
        return encode_to_typed_properties(
            self._app,
            self._idx,
            download_param_values(self._app, self._idx, self._state),
            self._state,
            self.text_encoding,
        )

    def encode_to_typed_properties_masked(
        self,
    ) -> dict[TypedPropertyKey, MaskedProperty]:
        """:meth:`encode_to_typed_properties` with what the parameters cover."""
        self.ui()
        self.validate_parameter_values()
        return encode_to_typed_properties_masked(
            self._app,
            self._idx,
            download_param_values(self._app, self._idx, self._state),
            self._state,
            self.text_encoding,
        )

    def property_param_map(self) -> dict[PropertyKey, dict[int, tuple[str, str]]]:
        """Map {(object_index, property_id, occurrence): {byte_offset: (param_id, value)}}."""
        self.ui()
        return build_property_param_map(
            self._app,
            self._idx,
            download_param_values(self._app, self._idx, self._state),
            self._state,
        )

    def get_parameter_ref(self, ref_id: str) -> str | None:
        """Current value of a parameter ref in this UI state."""
        return self.get_value(ref_id)

    def _locate(self, ref_id: str) -> tuple[ParameterState, str]:
        # The module scopes of an evaluated state stay as they are until the next evaluation
        # (which clears this), and a search looks up the same refs again and again.
        if self._ui is not None:
            located = self._located.get(ref_id)
            if located is None:
                located = self._located[ref_id] = self._find_placed(ref_id)
            return located
        return self._find_scope(ref_id)

    def _placed(self) -> _Placed:
        """The scopes of the evaluated state, with where the UIs with the same module scopes
        found refs (see :class:`_Placed`)."""
        placed = self._scope_places
        if placed is None:
            placed = self._scope_places = _Placed(self._idx, self._state)
        return placed

    def _find_placed(self, ref_id: str) -> tuple[ParameterState, str]:
        """:meth:`_find_evaluated_scope`, where UIs with the same module scopes found it before
        (it depends on the module scopes alone: their ids, in their order)."""
        placed = self._placed()
        place = placed.places.get(ref_id)
        if place is not None:
            return placed.scopes[place[0]], place[1]
        scope, local = self._find_evaluated_scope(ref_id)
        n = placed.position(scope)
        if n is not None:
            if len(placed.places) >= 1 << 17:
                placed.places.clear()
            placed.places[ref_id] = (n, local)
        return scope, local

    def _find_evaluated_scope(self, ref_id: str) -> tuple[ParameterState, str]:
        """:meth:`_find_scope` in the evaluated state, told by the ids of its module instances
        (collected once per evaluation; a search looks up thousands of refs in states with
        hundreds of instances): an instance is the scope of ``ref_id`` only where its id
        followed by "_" starts it (see
        :meth:`~xknxeditor.prod.parser_v2.state.ParameterState.find_scope_for_qualified`),
        so where one instance alone is, it is the one, and where none is, the application's
        scope is."""
        scopes = self._scope_ids
        if scopes is None:
            scopes = self._scope_ids = {}
            pending = self._state.module_children()
            while pending:
                scope = pending.pop()
                scopes.setdefault(scope.module_instance_id, []).append(scope)
                pending.extend(scope.module_children())
        if not scopes:
            return (self._state, ref_id)
        found: list[ModuleState] | None = None
        end = ref_id.find("_")
        while end != -1:
            named = scopes.get(ref_id[:end])
            if named is not None:
                if found is not None:
                    # Several: as the instances nest.
                    return self._find_scope(ref_id)
                found = named
            end = ref_id.find("_", end + 1)
        if found is None:
            return (self._state, ref_id)
        if len(found) > 1:
            return self._find_scope(ref_id)
        own = found[0].own_scope_for_qualified(ref_id)
        return own if own is not None else (self._state, ref_id)

    def _find_scope(self, ref_id: str) -> tuple[ParameterState, str]:
        found = self._state.find_scope_for_qualified(ref_id)
        if (
            found is None
            and ref_id not in self._idx.parameter_refs
            and self._ui is None
        ):
            self.ui()
            found = self._state.find_scope_for_qualified(ref_id)
        return found if found is not None else (self._state, ref_id)

    def get_value(self, ref_id: str) -> str | None:
        """Value of a (possibly module-qualified) parameter ref, falling back to its default."""
        scope, local = self._locate(ref_id)
        value = scope.get(local)
        return value if value is not None else self._idx.default_value(local)

    def kept_value(self, ref_id: str) -> str | None:
        """As :meth:`get_value`, also for a parameter of a module instance the current values
        switch off: the value it keeps until the instance comes back, else its default.
        ``None`` where the state never had the instance."""
        value = self.get_value(ref_id)
        if value is not None or (found := self._set_aside(ref_id)) is None:
            return value
        scope, local = found
        value = scope.get(local)
        return value if value is not None else self._idx.default_value(local)

    def _set_aside(self, ref_id: str) -> tuple[ParameterState, str] | None:
        """The place of a value of a module instance that is not there now. Looked for without
        an evaluation."""
        if self._state.find_scope_for_qualified(ref_id) is not None:
            return None
        return self._state.scope_set_aside(ref_id)

    def validate_parameter_values(self) -> None:
        """Check resolved values, including selectors without storage.

        A number has to be a whole number, but not in its type's range: a value set in the
        editor is checked when it is set, and any other (a product's own default or Assign, a
        value imported as it was stored) is written as its two's complement bits, cut to the
        parameter's size (-2147483648 of an unsigned 32-bit parameter as 0x80000000).
        """
        for ref_id, value in self._state.relative_param_values():
            ref = self._idx.parameter_refs.get(ref_id)
            if ref is None:
                raise EncodingError(f"unknown parameter ref {ref_id!r}")
            parameter = self._idx.parameters[ref.ref_id]
            tc = self._idx.parameter_types[parameter.parameter_type].choice
            try:
                validate_parameter_value(value, tc, check_range=False)
            except ValueError as exc:
                raise EncodingError(f"parameter {ref_id}: {exc}") from exc

    @property
    def text_encoding(self) -> str:
        """The codec of this device's ``Text`` parameters (see :func:`text_parameter_encoding`)."""
        return text_parameter_encoding(self._app, self.project_code_page)

    def _can_change_allocation(self, local: str) -> bool:
        """Whether a write of ``local``, or a calculation it runs, can change the allocating
        module instances (see :attr:`DynamicTreeBuilder.allocation_param_refs`)."""
        allocation = self._allocation_param_refs
        if local in allocation:
            return True
        return any(
            ref.ref_id in allocation
            for calc, direction in self._idx.calculation_plan(local)
            for ref in (
                calc.rparameters if direction == "LR" else calc.lparameters
            ).parameter_ref_ref
        )

    def _journal(self) -> Journal:
        # Looked for without an evaluation: only some of the change's values are written yet.
        aside = self._set_aside

        def read(ref_id: str) -> str | None:
            found = aside(ref_id)
            return self.get_value(ref_id) if found is None else found[0].get(found[1])

        def explicit(ref_id: str) -> str | None:
            scope, local = aside(ref_id) or self._locate(ref_id)
            return scope.explicit_value(local)

        def write(ref_id: str, value: str | None) -> None:
            if value is None:
                self._state.clear_instance_ref(ref_id)
            else:
                self._state.set_instance_ref(ref_id, value)

        return Journal(read, explicit, write)

    def _validate(
        self, scope: ParameterState, local: str, ref_id: str, value: str
    ) -> None:
        try:
            run_validations(
                self._idx,
                local,
                value,
                self._calc_scope(scope),
                self.script_env,
                self.script_abort,
            )
        except ParameterValidationError as exc:
            exc.ref_id = ref_id
            raise

    def _change(
        self,
        ref_id: str,
        value: str,
        *,
        strict: bool,
        validate: bool,
        raise_calc_errors: bool,
        require_active: bool,
    ) -> ChangeSet:
        scope, local = self._locate(ref_id)
        tc = self._idx.type_of(local)
        if local not in self._idx.parameter_refs or tc is None:
            raise ValueError(f"unknown parameter ref {ref_id!r}")
        if strict:
            try:
                value = check_value(value, tc, text_encoding=self.text_encoding)
            except ValueError as exc:
                text = self._idx.type_error_text(local)
                raise ParameterValidationError(text or str(exc), ref_id=ref_id) from exc
        else:
            value = validate_parameter_value(value, tc)
        if require_active:
            # Settle the tree so active_param_refs() reflects the CURRENT configuration — the
            # non-strict path (script set_parameter_ref) used to skip this and relied on a truthiness
            # fallthrough when the active set was still empty.
            self.ui()
            active = self._state.active_param_refs()
            # Reject when the ref is not active; a settled device with an EMPTY active set must not
            # bypass the guard (the older truthiness fallthrough did).
            if ref_id not in active:
                raise ValueError(
                    f"parameter ref {ref_id!r} is not active in the current UI state"
                )
        # A script write (no ``require_active``) settles only where it can make an allocator
        # overflow. The next read settles anyway, and a script writing many values in a row (a
        # DALI gateway's "select all" button sets 64) would otherwise evaluate the tree once per
        # value.
        settle = strict and (require_active or self._can_change_allocation(local))
        # The settle below also runs the Assigns of what the value turns on; a rejection returns
        # to this state, as the journal undoes only the values the change wrote.
        before = copy.deepcopy(self._state) if settle else None
        journal = self._journal()
        try:
            if validate:
                self._validate(scope, local, ref_id, value)
            journal.set(ref_id, value)
            run_calculations(
                self._idx,
                local,
                self._calc_scope(scope),
                journal,
                self.script_env,
                raise_errors=raise_calc_errors,
                abort=self.script_abort,
            )
            self._invalidate()
            if settle:
                # A value that leaves an allocator too few numbers (e.g. more channels than it
                # holds) is rejected with the allocator's message, as a failed validation. The
                # settle is the one the next read needs anyway.
                self._build_ui(capture_active=True)
                if before is not None and require_active:
                    self._store_assigns(journal, before, (ref_id,))
        except AllocatorOverflow as exc:
            journal.rollback()
            if before is not None:
                self._state = before
            self._invalidate()
            raise self._overflow_rejection(exc, ref_id) from exc
        except BaseException:
            journal.rollback()
            self._invalidate()
            raise
        return journal.changes()

    def calculate_anew(self) -> ChangeSet:
        """Calculate the device anew from the values it has, as a device built without
        ``keep_assigned`` is: every Assign that applies starts applying and writes its target
        once (a target that has the value already does not change), which runs the target's
        calculations as an edit of it does. A target no Assign writes any more keeps its value.
        Returns the values that changed. Values that leave an allocator too few numbers leave
        the device as it was: no change."""
        if not self._has_assigns:
            return {}
        journal = self._journal()
        self.ui()
        before = copy.deepcopy(self._state)
        try:
            self._state.restart_assigns()
            self._invalidate()
            self._build_ui(capture_active=True)
            calculated: dict[str, str | None] = {}
            for _ in range(_MAX_GATE_PASSES):
                self._note_assigned(journal, before)
                if not self._calculate_assigned(
                    journal, self._state.assign_targets(), calculated, before
                ):
                    break
                self._build_ui(capture_active=True)
            self._note_assigned(journal, before)
        except AllocatorOverflow:
            self._state = before
            self._invalidate()
            return {}
        return journal.changes()

    def _store_assigns(
        self, journal: Journal, before: ParameterState, edited: Iterable[str]
    ) -> None:
        """Make what the Assigns did part of an edit, in ``journal``: the tree is settled for the
        edited values, ``before`` is a copy of the state settled before the edit, ``edited`` the
        parameters the edit sets.

        An Assign that applies writes its value into its target, which is stored like a value the
        user set: the values the Assigns wrote go into the change. A target no Assign writes any
        more, though one did before the edit, gets its default (the value of its ParameterRef,
        else of its Parameter), however it is shown, unless the edit sets it; and the tree is
        settled again, until no further Assign stops applying. A value an Assign writes or a reset
        gives runs the calculations of its target, as an edit of it does (a hidden setting an
        Assign copies that a calculation shows a channel's settings with). A UI seeded from the
        stored values (a device opened, an undo) runs the Assigns without these resets and keeps
        the stored values."""
        keep = set(edited)
        was = before.assign_targets() - keep
        # The value of each target its calculations last ran with.
        calculated: dict[str, str | None] = {}
        for _ in range(_MAX_GATE_PASSES):
            self._note_assigned(journal, before)
            now = self._state.assign_targets()
            reset = False
            for ref_id in sorted(was - now):
                local = self.local_ref_id(ref_id)
                default = self._idx.default_value(local)
                # A target of a module instance that ended has nothing to reset.
                if (
                    local in self._idx.parameter_refs
                    and default is not None
                    and self.get_value(ref_id) != default
                ):
                    journal.set(ref_id, default)
                    reset = True
            recalculated = self._calculate_assigned(
                journal, (was | now) - keep, calculated, before
            )
            if not reset and not recalculated:
                return
            was = now - keep
            self._invalidate()
            self._build_ui(capture_active=True)
        self._note_assigned(journal, before)

    def _calculate_assigned(
        self,
        journal: Journal,
        targets: Iterable[str],
        calculated: dict[str, str | None],
        before: ParameterState,
    ) -> bool:
        """Run the calculations of the Assign ``targets`` whose value changed since ``before``
        and since their calculations last ran (``calculated``, updated), in ``journal``: whether
        any ran."""
        changed: list[str] = []
        for ref_id in sorted(targets):
            local = self.local_ref_id(ref_id)
            if local not in self._idx.parameter_refs or not (
                self._idx.calculations_for_l(local)
                or self._idx.calculations_for_r(local)
            ):
                continue
            value = self.get_value(ref_id)
            found = before.find_scope_for_qualified(ref_id)
            scope, old_local = found if found is not None else (before, local)
            old = scope.get(old_local)
            if old is None:
                old = self._idx.default_value(old_local)
            if calculated.get(ref_id, old) == value:
                continue
            calculated[ref_id] = value
            changed.append(ref_id)
        for scope, locals_ in self._group_by_scope(changed):
            run_calculations_many(
                self._idx,
                locals_,
                self._calc_scope(scope),
                journal,
                self.script_env,
                raise_errors=False,
                abort=self.script_abort,
            )
        if changed:
            self._invalidate()
        return bool(changed)

    def _note_assigned(self, journal: Journal, before: ParameterState) -> None:
        """Journal the values the evaluations since ``before`` wrote (the Assigns), with what they
        were in ``before``."""
        for ref_id in self._state.changed_explicit_values(before):
            if ref_id in journal.before:
                continue
            found = before.find_scope_for_qualified(ref_id)
            scope, local = found if found is not None else (before, ref_id)
            old = scope.get(local)
            journal.note(
                ref_id,
                old if old is not None else self._idx.default_value(local),
                scope.explicit_value(local),
            )

    def _overflow_rejection(
        self, exc: AllocatorOverflow, ref_id: str
    ) -> ParameterValidationError:
        """The rejection of an edit an allocator has too few numbers for, with its message."""
        message = self._idx.messages.get(exc.message_ref or "")
        return ParameterValidationError(
            (message.text if message is not None else None) or VALIDATION_FAILED,
            ref_id=ref_id,
        )

    def _calc_scope(self, scope: ParameterState) -> CalculationScope:
        def instance(module: ModuleState, there: bool) -> CalculationScope:
            def has_own(ref: str) -> bool:
                if module.explicit_value(ref) is not None:
                    return True
                return there and self._idx.ref_owner.get(ref) != module.ref_id

            return replace(self._calc_scope(module), has_own=has_own, there=there)

        def instances(definition: str) -> list[CalculationScope]:
            return [instance(*found) for found in scope.instances_of(definition)]

        def get(local_ref: str) -> str | None:
            v = scope.get(local_ref)
            return v if v is not None else self._idx.default_value(local_ref)

        env = self.script_env
        return CalculationScope(
            get=get,
            qualify=scope.qualify_local,
            locale=env.locale if env is not None else None,
            text_encoding=self.text_encoding,
            module=scope.ref_id if isinstance(scope, ModuleState) else None,
            instances=instances,
        )

    def recalculate(
        self,
        ref_ids: Iterable[str],
        *,
        stored: bool = False,
        written: set[str] | None = None,
        report: bool = True,
        unmatched: list[Unmatched] | None = None,
        keep: bool = False,
    ) -> ChangeSet:
        """Run the calculation plans of ``ref_ids`` without changing them; errors are logged
        (not with ``report`` false: the values of ``ref_ids`` are a guess).

        One union plan per scope, so a calculation shared by several of ``ref_ids`` runs once over
        their combined state instead of once per ref (which would feed intermediates back in).
        ``stored``: the values of ``ref_ids`` were read from a device, and the settings a
        calculation computes them from are set to values it gives them back from (see
        ``run_calculations_many``; stored values none give back are logged, or collected in
        ``unmatched`` where given). ``written`` collects every ref a calculation wrote, also
        with the value it had. ``keep``: the values of ``ref_ids`` stay as they are, only the
        other settings take what the calculations compute (the settings of a device read back,
        which holds them so: a calculation whose RL transformation sets them all when a switch
        is on leaves them as they are when one of them was changed after it)."""
        ref_ids = list(ref_ids)
        # A value the device holds for a parameter it is not given (an inactive one) says
        # nothing about the settings it is computed from, nor does one an Assign that applies
        # gives (a fixed value in another mode).
        active = (
            self.active_parameter_ref_ids() - self.assign_targets()
            if stored
            else frozenset[str]()
        )
        journal = self._journal()
        idx = self._idx
        for scope, locals_ in self._group_by_scope(ref_ids):
            run_calculations_many(
                idx,
                locals_,
                self._calc_scope(scope),
                journal,
                self.script_env,
                raise_errors=False,
                abort=self.script_abort,
                # Only asked for the refs on the right side of a calculation.
                stored={
                    local
                    for local in locals_
                    if idx.calculations_for_r(local)
                    and scope.qualify_local(local) in active
                }
                if stored
                else None,
                report=report,
                unmatched=unmatched,
            )
        if keep:
            given = set(ref_ids)
            for ref_id, (_value, explicit) in journal.before.items():
                if ref_id in given:
                    journal.write(ref_id, explicit)
        self._invalidate()
        if written is not None:
            written.update(journal.before)
        return journal.changes()

    def _group_by_scope(
        self, ref_ids: Iterable[str]
    ) -> list[tuple[ParameterState, list[str]]]:
        """The local ids of the param-refs of ``ref_ids`` by their scopes, in the order the
        scopes and the ids first come. Evaluated, each ref is placed where UIs with the same
        module scopes found it (see :meth:`_find_placed`): a search recalculates thousands of
        values in many."""
        if self._ui is None:
            return self._grouped(ref_ids)
        ref_ids = list(ref_ids)
        placed = self._placed()
        places = placed.places
        parameter_refs = self._idx.parameter_refs
        groups: dict[int, list[str]] = {}
        for ref_id in ref_ids:
            place = places.get(ref_id)
            if place is None:
                self._locate(ref_id)
                place = places.get(ref_id)
                if place is None:
                    # Not in a scope of the state: as it is found.
                    return self._grouped(ref_ids)
            n, local = place
            if local in parameter_refs:
                found = groups.get(n)
                if found is None:
                    found = groups[n] = []
                found.append(local)
        scopes = placed.scopes
        return [(scopes[n], locals_) for n, locals_ in groups.items()]

    def _grouped(
        self, ref_ids: Iterable[str]
    ) -> list[tuple[ParameterState, list[str]]]:
        """:meth:`_group_by_scope`, worked out."""
        groups: dict[int, tuple[ParameterState, list[str]]] = {}
        for ref_id in ref_ids:
            scope, local = self._locate(ref_id)
            if local in self._idx.parameter_refs:
                groups.setdefault(id(scope), (scope, []))[1].append(local)
        return list(groups.values())

    def _apply_direct_edit(
        self, journal: Journal, ref_id: str, value: str, *, validate: bool
    ) -> tuple[ParameterState, str]:
        """Strict-check, validate and journal one user edit (no calculations). The caller
        invalidates the evaluated tree."""
        scope, local, value = self._check_direct_edit(ref_id, value, validate=validate)
        journal.set(ref_id, value)
        return scope, local

    def check_edit(self, ref_id: str, value: str) -> None:
        """Raise the ``ValueError`` :meth:`edit_parameters` rejects a user edit with before it
        changes anything. One that passes can still be rejected, by a calculation or an
        allocator."""
        self._check_direct_edit(ref_id, value, validate=True)

    def _check_direct_edit(
        self, ref_id: str, value: str, *, validate: bool
    ) -> tuple[ParameterState, str, str]:
        """The scope and local id of an edited parameter, and the value to store."""
        scope, local = self._locate(ref_id)
        tc = self._idx.type_of(local)
        if local not in self._idx.parameter_refs or tc is None:
            raise ValueError(f"unknown parameter ref {ref_id!r}")
        try:
            value = check_value(value, tc, text_encoding=self.text_encoding)
        except ValueError as exc:
            text = self._idx.type_error_text(local)
            raise ParameterValidationError(text or str(exc), ref_id=ref_id) from exc
        self.ui()
        active = self._state.active_param_refs()
        # Reject when the ref is not active; a settled device with an EMPTY active set must not
        # bypass the guard (an older truthiness fallthrough did).
        if ref_id not in active:
            raise ValueError(
                f"parameter ref {ref_id!r} is not active in the current UI state"
            )
        if validate:
            self._validate(scope, local, ref_id, value)
        return scope, local, value

    def edit_parameters(
        self,
        edits: Sequence[tuple[str, str]],
        *,
        validate: bool = True,
        skip_invalid: bool = False,
        together: bool = False,
    ) -> ChangeSet:
        """Apply a batch of user edits, then run each affected calculation once.

        All direct edits are applied before any calculation runs, so a calculation reached by more
        than one edit's chain is evaluated a single time over the final input values instead of once
        per edit. ``skip_invalid`` drops the edits that fail (each applied and calculated on its own,
        so one rejected edit does not discard the rest); otherwise the batch is all-or-nothing.

        The tree is evaluated after each edit, as one can show the parameter of the next.
        ``together`` evaluates it once for all, for edits that do not depend on each other (the
        same parameter of many channels), and gives what they give one after another: each runs its
        calculations before the next, and the batch is rejected when one may decide what another
        shows or allows (see :meth:`_check_independent`)."""
        if skip_invalid:
            return self._edit_best_effort(edits, validate=validate)
        journal = self._journal()
        groups: dict[int, tuple[ParameterState, list[str]]] = {}
        # The parameters each edit wrote with its calculations (``together``).
        written: dict[str, set[str]] = {}
        before: GlobalState | None = None
        try:
            # The state settled before the edit (see _change and _store_assigns).
            self.ui()
            before = copy.deepcopy(self._state)
            for ref_id, value in edits:
                if together:
                    journal.on_set = written.setdefault(ref_id, set()).add
                scope, local = self._apply_direct_edit(
                    journal, ref_id, value, validate=validate
                )
                if together:
                    self._run_calculations(scope, [local], journal)
                else:
                    self._invalidate()
                    groups.setdefault(id(scope), (scope, []))[1].append(local)
            self._invalidate()
            for scope, locals_ in groups.values():
                self._run_calculations(scope, locals_, journal)
            values = {ref: self.get_value(ref) for ref in journal.before}
            calculated = set[str]()
            journal.on_set = calculated.add
            # Evaluated inside the batch, so an allocator overflow rejects it (see _change).
            self._invalidate()
            self._build_ui(capture_active=True)
            self._store_assigns(journal, before, (ref for ref, _ in edits))
            if together:
                late = calculated | {
                    ref
                    for ref in journal.before
                    if ref not in values or self.get_value(ref) != values[ref]
                }
                self._check_independent(
                    written, late, calculated, before.assign_targets()
                )
        except AllocatorOverflow as exc:
            journal.rollback()
            if before is not None:
                self._state = before
            self._invalidate()
            raise self._overflow_rejection(exc, edits[-1][0]) from exc
        except BaseException:
            journal.rollback()
            # The values of module instances an evaluated edit ended are gone from the state.
            if before is not None:
                self._state = before
            self._invalidate()
            raise
        return journal.changes()

    def _run_calculations(
        self, scope: ParameterState, locals_: Iterable[str], journal: Journal
    ) -> None:
        """Run the calculations of the edited parameters ``locals_`` of ``scope``."""
        run_calculations_many(
            self._idx,
            locals_,
            self._calc_scope(scope),
            journal,
            self.script_env,
            raise_errors=True,
            abort=self.script_abort,
        )

    def _check_independent(
        self,
        written: Mapping[str, set[str]],
        late: set[str],
        calculated: set[str],
        assigned: set[str],
    ) -> None:
        """Raise ``ValueError`` when edits made together may give something else than one after
        another, as the evaluations between them are left out.

        ``written``: what each edit wrote with its calculations, ``late``: what the evaluation
        after all of them wrote, the Assigns and what was then ``calculated`` from them,
        ``assigned``: the targets of the Assigns that applied before.

        An evaluation in between matters where another edit decides whether an edited parameter
        is shown, or writes what its validations and calculations read; not where its own edit
        hides it (shown under another ref for the new value), as it is hidden either way. It
        also matters where several edits decide a value written late, or change what the tree
        shows or allocates (a total of all channels), as a value in between may count.

        Not seen are orders no known product depends on: a page heading (ParamRefId) that another
        channel hides, and two Assigns that apply to the same target at once."""
        sources = self.assigned_from()
        assigned = late | assigned | self._state.assign_targets()
        rivals: dict[int, set[str] | None] = {}

        def deciding(ref_id: str, *, shown: bool = False) -> set[str]:
            """The edits that may decide ``ref_id`` (``shown``: only whether it is shown)."""
            decide = self._decided_by(
                ref_id, sources, late, calculated, rivals, shown=shown
            )
            return {edited for edited, refs in written.items() if decide(refs)}

        for ref_id in written:
            scope, local = self._locate(ref_id)
            if local not in self._idx.parameter_refs:
                raise ValueError(f"the edits end the module instance of {ref_id!r}")
            if ref_id in late and (
                self._idx.calculations_for_l(local)
                or self._idx.calculations_for_r(local)
            ):
                # Its calculations run with the new value only in the next edit.
                raise ValueError(f"an Assign changes {ref_id!r} after its edit")
            others = deciding(ref_id, shown=ref_id not in assigned)
            for read in self._read_with(local):
                if (qualified := scope.qualify_local(read)) in assigned:
                    others |= deciding(qualified)
            if others - {ref_id}:
                raise ValueError(f"another edit may decide {ref_id!r}")
        for ref_id in late - written.keys():
            if len(deciding(ref_id)) > 1:
                raise ValueError(f"several edits may decide {ref_id!r}")
        allocating = 0
        for refs in written.values():
            local_refs = {self._locate(ref)[1] for ref in refs}
            allocating += not local_refs.isdisjoint(self._allocation_param_refs)
        if allocating > 1:
            raise ValueError("several edits may change what modules allocate")
        times = Counter(ref for refs in written.values() for ref in refs)
        for ref_id, count in times.items():
            if count > 1 and self._locate(ref_id)[1] in self._selector_param_refs:
                raise ValueError(f"several edits change {ref_id!r}")

    def _read_with(self, local: str) -> set[str]:
        """The param-refs the validations and calculations of ``local`` read or write."""
        sections = [v.parameters for v in self._idx.validations_for(local)]
        refs = {pr.ref_id for section in sections for pr in section.parameter_ref_ref}
        for calculation in (
            *self._idx.calculations_for_l(local),
            *self._idx.calculations_for_r(local),
        ):
            for side in (calculation.lparameters, calculation.rparameters):
                refs.update(pr.ref_id for pr in side.parameter_ref_ref)
        return refs

    def _decided_by(
        self,
        ref_id: str,
        sources: Mapping[str, str],
        late: set[str],
        calculated: set[str],
        rivals: dict[int, set[str] | None],
        *,
        shown: bool,
    ) -> Callable[[set[str]], bool]:
        """Tells of a set of written parameters whether one of them may decide whether ``ref_id``
        is shown, or its value when an evaluation writes it (not with ``shown``), see
        :meth:`_check_independent`. ``rivals``: a cache for the members of unions."""
        scope, _ = self._locate(ref_id)
        # In its own scope: the selectors on the way to it, those on the way to them, what an
        # Assign copies and what a calculation reads. A selector counts only while no other
        # member of its union is active.
        found: set[str] = set()
        unknown = False
        pending = [ref_id]
        if shown:
            # Not itself: another edit may write it before its own does.
            local = self._locate(ref_id)[1]
            pending = [scope.qualify_local(g) for g in self.parameter_gates(local)]
        while pending:
            ref = pending.pop()
            if ref in found:
                continue
            found.add(ref)
            owner, local = self._locate(ref)
            if owner is not scope:
                unknown = unknown or ref in late
                continue
            if ref in sources:
                pending.append(sources[ref])
            others: set[str] = set(self.parameter_gates(local))
            if ref != ref_id:
                others |= self._union_competitors.get(local, rivals) or set()
            if ref in calculated:
                others |= self._read_with(local)
            pending.extend(map(scope.qualify_local, others))

        def encloses(ref: str) -> bool:
            """Whether ``ref`` selects in a scope ``ref_id``'s module instance is in: it may
            decide whether the instance is there."""
            owner, local = self._locate(ref)
            if owner is scope or not isinstance(scope, ModuleState):
                return False
            if local not in self._selector_param_refs:
                return False
            return not isinstance(owner, ModuleState) or (
                scope.module_instance_id.startswith(f"{owner.module_instance_id}_")
            )

        unknown = unknown or any(map(encloses, late))
        return lambda written: (
            unknown or bool(written & found) or any(map(encloses, written))
        )

    def _edit_best_effort(
        self, edits: Sequence[tuple[str, str]], *, validate: bool
    ) -> ChangeSet:
        """Apply edits one at a time, dropping any that fail (value, validation or calculation)."""
        done: ChangeSet = {}
        # Values a module instance got as its own though it showed them before.
        own: set[str] = set()
        try:
            for ref_id, value in edits:
                try:
                    changes = self.edit_parameter(ref_id, value, validate=validate)
                except ValueError:
                    continue
                for ref, (old, new) in changes.items():
                    if old == new:
                        own.add(ref)
                    done[ref] = (done[ref][0] if ref in done else old, new)
        except BaseException:
            self.apply_parameter_values({ref: old for ref, (old, _) in done.items()})
            raise
        return {
            ref: change
            for ref, change in done.items()
            if change[0] != change[1] or ref in own
        }

    def set_parameter_ref(self, ref_id: str, value: str) -> ChangeSet:
        """Set an active parameter and run its calculations; calculation errors are logged."""
        return self._change(
            ref_id,
            value,
            strict=False,
            validate=False,
            raise_calc_errors=False,
            require_active=True,
        )

    def edit_parameter(
        self, ref_id: str, value: str, *, validate: bool = True
    ) -> ChangeSet:
        """A user edit: strict type check, validations and calculations, atomic on error."""
        return self._change(
            ref_id,
            value,
            strict=True,
            validate=validate,
            raise_calc_errors=True,
            require_active=True,
        )

    def write_parameter(self, ref_id: str, value: str) -> ChangeSet:
        """A script write: like an edit, but inactive parameters may be written."""
        return self._change(
            ref_id,
            value,
            strict=True,
            validate=True,
            raise_calc_errors=True,
            require_active=False,
        )

    def apply_parameter_values(self, values: Mapping[str, str | None]) -> None:
        """Set (or clear, for ``None``) values without checks or calculations."""
        for ref_id, value in values.items():
            if value is None:
                self._state.clear_instance_ref(ref_id)
            else:
                self._state.set_instance_ref(ref_id, value)
        self._invalidate()

    def carry_value(
        self,
        ref_id: str,
        value: str,
        written: Callable[[str], None] | None = None,
    ) -> ChangeSet | None:
        """Take over ``value`` for the (possibly module-qualified) parameter ``ref_id``, as an
        application update carries a value of the old device over.

        The value is checked by the parameter's type and its validations, as an edit is: a
        refusal raises :class:`ParameterValidationError`. A value the parameter has already
        (its own one, not that of a module argument it takes its value from) changes nothing:
        ``None``. Any other is set, whether the parameter is active or not, and runs the
        parameter's calculations, which write their outputs one after another; returns the
        changes. ``written`` is told the ref of the value, once it is set, and of each output
        a calculation changes, once it is written (the tree evaluates them, read then). A
        calculation that fails raises :class:`CalculationError` and ends the calculations: the
        value and the outputs written before stay. An Assign that stops applying leaves its
        target as it is."""
        scope, local = self._locate(ref_id)
        tc = self._idx.type_of(local)
        if local not in self._idx.parameter_refs or tc is None:
            raise ValueError(f"unknown parameter ref {ref_id!r}")
        try:
            value = check_value(value, tc, text_encoding=self.text_encoding)
        except ValueError as exc:
            text = self._idx.type_error_text(local)
            raise ParameterValidationError(text or str(exc), ref_id=ref_id) from exc
        self._validate(scope, local, ref_id, value)
        own = scope.own_value(local)
        if own is None:
            own = self._idx.default_value(local)
        if own is not None and _same_value(value, own, tc, self.text_encoding):
            return None
        journal = self._journal()
        if written is not None:

            def noted(ref: str) -> None:
                self._invalidate()
                written(ref)

            journal.on_set = noted
        try:
            journal.set(ref_id, value)
            run_calculations(
                self._idx,
                local,
                self._calc_scope(scope),
                journal,
                self.script_env,
                raise_errors=True,
                abort=self.script_abort,
            )
        finally:
            self._invalidate()
        return journal.changes()

    def has_parameter(self, ref_id: str) -> bool:
        """Whether the device has the (possibly module-qualified) parameter ref ``ref_id``: one
        of the application's, or one of a module instance the evaluated tree makes."""
        idx = self._idx
        if ref_id in idx.parameter_refs:
            return idx.ref_owner.get(ref_id) is None
        self.ui()
        found = self._state.find_scope_for_qualified(ref_id)
        return found is not None and found[1] in idx.parameter_refs

    def holds_no_value(self, ref_id: str) -> bool:
        """Whether the type of the (possibly module-qualified) parameter ref ``ref_id`` holds no
        value at all (a picture, ``TypeNone``); ``False`` for an unknown ref."""
        tc = self._idx.type_of(self.local_ref_id(ref_id))
        return tc is not None and not has_value(tc)

    def same_value(self, ref_id: str, first: str | None, second: str | None) -> bool:
        """Whether two values of the (possibly module-qualified) parameter ref ``ref_id`` are the
        same one for its type, however they are written (``1`` and ``1.0`` of a float)."""
        if first == second:
            return True
        tc = self._idx.type_of(self.local_ref_id(ref_id))
        if first is None or second is None or tc is None:
            return False
        try:
            first = check_value(first, tc, text_encoding=self.text_encoding)
        except ValueError:
            return False
        return _same_value(first, second, tc, self.text_encoding)

    def initial_texts(self) -> list[tuple[str, str]]:
        """The texts a new device in this state starts with (see
        :meth:`~xknxeditor.prod.parser_v2.application_indexer.ApplicationIndexer.initial_texts`),
        by qualified ref: hidden and read-only ones too, and those of the module instances the
        tree makes. Not evaluated for an application without any.

        Left out are a text an Assign writes, one that is the value of a module argument, and
        a hidden member of a union of the application: a download writes the bytes of such a
        member as soon as it has a value of its own."""
        texts = self._idx.initial_texts()
        if not texts:
            return []
        active = self.active_parameter_ref_ids()
        assigned = self.assign_targets()
        result: list[tuple[str, str]] = []
        for ref_id in self.parameter_ref_ids():
            local = self.local_ref_id(ref_id)
            text = texts.get(local)
            if (
                text is None
                or ref_id in assigned
                or self.argument_value(ref_id) is not None
            ):
                continue
            parameter = self._idx.parameters.get(self._idx.parameter_refs[local].ref_id)
            if (
                isinstance(parameter, UnionParameter)
                and self._idx.ref_owner.get(local) is None
                and ref_id not in active
            ):
                continue
            result.append((ref_id, text))
        return result

    def argument_value(self, ref_id: str) -> str | None:
        """The value of the module argument the module-qualified parameter ``ref_id`` takes its
        value from (its Parameter's ``BaseValue``); ``None`` for a parameter without one, or
        while the argument has no value."""
        self.ui()
        scope, local = self._locate(ref_id)
        if not isinstance(scope, ModuleState):
            return None
        base = scope.param_ref_bases.get(local)
        arg = scope.get_arg(base) if base is not None else None
        return str(arg.value) if arg is not None and arg.value is not None else None

    def explicit_values(self) -> dict[str, str]:
        """The values set in the evaluated state (stored, edited, or written by an Assign or a
        calculation), of the application and of the module instances the tree makes, by
        qualified ref."""
        self.ui()
        return self._state.changed_explicit_values(None)

    @property
    def has_assigns(self) -> bool:
        """Whether the application has an Assign anywhere."""
        return self._has_assigns

    def active_assigns(self) -> frozenset[tuple[str, int]]:
        """The Assigns of the evaluated tree that apply, each as the module instance it is in
        (empty for the application) with a key of its own."""
        self.ui()
        return frozenset(self._state.active_assigns())

    def active_parameter_ref_ids(self) -> frozenset[str]:
        self.ui()
        if self._active_refs is None:
            self._active_refs = frozenset(self._state.active_param_refs())
        return self._active_refs

    def later_union_members(self, ref_id: str) -> frozenset[str]:
        """The param-refs of the members of ``ref_id``'s union written after its own member over
        the same bits (empty for a ref outside a union): when one is active, the memory holds
        its value, not ``ref_id``'s. For a param-ref of a module instance, those of the same
        instance."""
        competitors = self._union_competitors
        instance = self._module_scope_of(ref_id)
        if instance is None:
            return competitors.later(ref_id)
        scope, local = instance
        later = competitors.later(local)
        return frozenset(map(scope.qualify, later)) if later else later

    def union_member_covered(self, ref_id: str, by: Iterable[str]) -> bool:
        """Whether the union members of the param-refs ``by`` together write every bit of
        ``ref_id``'s member (see :meth:`later_union_members`): the memory then holds nothing
        of ``ref_id``'s value. For a param-ref of a module instance, only the members of the
        same instance count."""
        competitors = self._union_competitors
        instance = self._module_scope_of(ref_id)
        if instance is None:
            return competitors.covered(ref_id, by)
        scope, local = instance
        same: list[str] = []
        for other in by:
            other_scope, other_local = self._locate(other)
            if other_scope is scope:
                same.append(other_local)
        return competitors.covered(local, same)

    def _module_scope_of(self, ref_id: str) -> tuple[ModuleState, str] | None:
        """The module instance of the module-qualified param-ref ``ref_id`` with its local id;
        ``None`` for one of the application (or a module definition's own id)."""
        if ref_id in self._idx.parameter_refs:
            return None
        scope, local = self._locate(ref_id)
        if not isinstance(scope, ModuleState) or local == ref_id:
            return None
        return scope, local

    def explore_parameters(
        self, check: Callable[[], None] | None = None
    ) -> list[Placement]:
        """Every place of every parameter in the tree, whatever the current values select, with
        the gates leading there (see :class:`Explorer`). Evaluated on a copy of the state.
        ``check`` is called now and then while exploring: an exception it raises ends it."""
        explorer = Explorer(check)
        state = copy.deepcopy(self._state)
        # The copy holds the allocator positions where the last evaluation ended.
        state.reset_alloc_positions()
        self._tree.eval(
            EvalContext(state, idx=self._idx, union_suppress=False, explore=explorer)
        )
        return explorer.placements

    def explore_layout(self) -> tuple[object, ...]:
        """What decides where :meth:`explore_parameters` goes (see
        :meth:`ParameterState.explore_layout`): two UIs of one program with the same explore
        layout give the same parameters (by ref id) in the same places, under the same gates.
        Their labels, values and sections can differ."""
        return self._state.explore_layout(self._explore_param_refs)

    def group_object_tree(self) -> ObjectTreeNode:
        """The device's group object tree as the current values select it (see
        :class:`ObjectTreeCapture`). Evaluated on a copy of the settled state."""
        self.ui()
        capture = ObjectTreeCapture()
        state = copy.deepcopy(self._state)
        state.reset_alloc_positions()
        self._tree.eval(EvalContext(state, idx=self._idx, object_tree=capture))
        return capture.root

    @contextlib.contextmanager
    def simulation(self) -> Generator[None]:
        """Edits made inside the block are undone when it is left: the state, the UI and the
        active set are the ones from before."""
        state = self._state
        ui = self._ui
        snapshot = self._active_snapshot
        active_refs = self._active_refs
        self._state = copy.deepcopy(state)
        self._invalidate()
        try:
            yield
        finally:
            self._state = state
            self._ui = ui
            self._active_snapshot = snapshot
            self._active_refs = active_refs
            self._located = {}
            self._scope_ids = None
            self._local_ids = None
            self._scope_places = None

    @property
    def program(self) -> ApplicationProgram:
        return self._app

    @property
    def indexer(self) -> ApplicationIndexer:
        return self._idx

    @property
    def allocation_param_refs(self) -> frozenset[str]:
        """Param-refs (local to their application or module definition) whose value can change
        which allocating module instances the tree makes: no other value can make an allocator
        overflow."""
        return self._allocation_param_refs

    def never_active(self, ref_ids: Iterable[str]) -> bool:
        """Whether no evaluation of this state, also after its values change, makes any of
        ``ref_ids`` active: none names a module instance (``_MI-``) or is a ref the
        application's own tree (outside its modules) shows or assigns, and the id of each
        module instance the state holds names one. The refs active in a module instance start
        with its id, and an evaluation makes an instance only with an id that names one."""
        marked = self._application_marked_refs
        if any("_MI-" in ref_id or ref_id in marked for ref_id in ref_ids):
            return False
        return self._state.instance_ids_name_instances()

    @property
    def object_param_refs(self) -> frozenset[str]:
        """Param-refs (local to their application or module definition) whose value can change
        which group objects and module instances the tree makes."""
        return self._object_param_refs

    @property
    def selector_param_refs(self) -> frozenset[str]:
        """Param-refs (local to their application or module definition) whose value can change
        what the tree shows: the selectors on the way to any parameter, group object or module,
        and the sources their Assigns copy from."""
        return self._selector_param_refs

    def tested_values(self, ref_id: str) -> tuple[str, ...]:
        """The values the chooses on a param-ref (of a module instance too) test for, in the
        order of the product's when tests (see :func:`~.nodes.choose.tested_values`): what
        changes what such a selector shows. Empty for a param-ref no choose is on."""
        return self._selector_tested_values.get(self.local_ref_id(ref_id), ())

    def parameter_gates(self, local_ref_id: str) -> frozenset[str]:
        """The selectors (local param-refs) right on the way to the placements of a param-ref
        (local to its application or module definition)."""
        return self._gates(self._parameter_gates, local_ref_id)

    def _gates(self, index: _GateIndex, key: str) -> frozenset[str]:
        if self._gate_row is None:
            # Recovery repeatedly reads the same gate rows. Keep the memo with the evaluator
            # so warming it cannot increase the size of the shared or pickled tree.
            self._gate_row = lru_cache(maxsize=256)(_GateIndex.read_row)
        return index.get(key, self._gate_row)

    def assigned_from(self) -> dict[str, str]:
        """The param-refs the Assigns of the evaluated tree write from another one: target ->
        source, those of the module instances it reaches too, each qualified in the scope
        that owns it (as :meth:`assigned_source` gives it)."""
        self.ui()
        found = self._state.assigned_from()
        pending = self._state.reached_module_children()
        while pending:
            scope = pending.pop()
            found.update(
                {
                    scope.qualify_local(target): scope.qualify_local(source)
                    for target, source in scope.assigned_from().items()
                }
            )
            pending.extend(scope.reached_module_children())
        return found

    def assign_targets(self) -> frozenset[str]:
        """The param-refs the Assigns of the evaluated tree write (a constant or a copy), those
        of the module instances it reaches qualified with their instance."""
        self.ui()
        return frozenset(self._state.assign_targets())

    def assigned_source(self, ref_id: str) -> str | None:
        """The param-ref an Assign of the evaluated tree writes the (possibly module-qualified)
        ``ref_id`` from, qualified in the scope that owns it: a module instance's own one with
        the instance, one of the application (an Assign in a module copying an application
        setting) as it is. None when no Assign copies another param-ref into it."""
        self.ui()
        scope, local = self._locate(ref_id)
        source = scope.assigned_from().get(local)
        return scope.qualify_local(source) if source is not None else None

    def object_gates(self, com_object_ref_id: str) -> frozenset[str]:
        """The selectors (local param-refs) right on the way to the placements of a group object
        reference (local to its application or module definition)."""
        return self._gates(self._object_gates, com_object_ref_id)

    def module_gates(self, module_id: str) -> frozenset[str]:
        """The selectors (local param-refs) right on the way to a module (its id, local to its
        application or module definition)."""
        return self._gates(self._module_gates, module_id)

    def gated_modules(self) -> dict[str, frozenset[str]]:
        """Every module (its id, local to its application or module definition) with the
        selectors (local param-refs) right on the way to it, also the modules the evaluated
        tree does not make."""
        return self._module_gates.as_dict()

    @property
    def application_name(self) -> str:
        return self._app.name

    def local_ref_id(self, ref_id: str) -> str:
        """The ParameterRef id a (possibly module-qualified) ref id stands for."""
        if self._ui is None:
            return self._locate(ref_id)[1]
        # Evaluated, the module scopes decide it alone: UIs with the same scopes (a search
        # seeds many) look up each ref once.
        local_ids = self._local_ids
        if local_ids is None:
            local_ids = self._local_ids = _local_ids_of(self._idx, self._placed().key)
        local = local_ids.get(ref_id)
        if local is None:
            local = local_ids[ref_id] = self._locate(ref_id)[1]
        return local

    def find_parameter_ref(
        self, kind: str, key: object, instance_id: str | None = None
    ) -> str | None:
        """Qualified ref for a script lookup by ``name``, ``id`` or ``number``: the module
        instance's definition is searched first, then the application."""
        scopes: list[tuple[str | None, ParameterState]] = []
        if instance_id:
            found = self._state.find_scope_for_qualified(instance_id + "_")
            if (
                found is not None
                and isinstance(found[0], ModuleState)
                and found[0].ref_id is not None
            ):
                scopes.append((found[0].ref_id, found[0]))
        scopes.append((None, self._state))
        idx = self._idx
        for owner, scope in scopes:
            local: str | None = None
            if kind == "name":
                local = idx.refs_by_name.get(owner, {}).get(str(key))
            elif kind == "number":
                number = _as_int(key)
                if number is not None:
                    local = idx.refs_by_number.get(owner, {}).get(number)
            else:
                text = str(key)
                # Full, owner-relative ("P-1_R-1") or application-relative ("MD-1_P-1_R-1").
                for cand in (
                    text,
                    f"{owner or self._app.id}_{text}",
                    f"{self._app.id}_{text}",
                ):
                    if cand in idx.parameter_refs and idx.ref_owner.get(cand) == owner:
                        local = cand
                        break
            if local is not None:
                return scope.qualify(local) if owner is not None else local
        return None

    def is_parameter_active(self, ref_id: str) -> bool:
        return ref_id in self.active_parameter_ref_ids()
