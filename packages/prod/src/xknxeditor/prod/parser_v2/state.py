from __future__ import annotations

import copy
import re
import weakref
from collections.abc import Iterable, Mapping, Sequence
from functools import cache, lru_cache
from typing import Any, ClassVar, Self, cast

from xknxeditor.namespaces.ids import unpadded_id
from xknxeditor.namespaces.intermediate import (
    ComObjectInstanceRef,
    ModuleArg,
    ModuleInstance,
    ModuleTextArg,
    ParameterInstanceRef,
)
from xknxeditor.namespaces.intermediate.module_t_numeric_arg import ModuleNumericArg

from .application_indexer import ApplicationIndexer


def compute_arg_defaults(
    mod_def_arguments: object, instance_args: list[ModuleArg]
) -> dict[str, str]:
    """Map arg_name to value for a module instance's text args."""
    result: dict[str, str] = {}
    if mod_def_arguments is None:
        return result
    arg_def_by_id = {a.id: a for a in getattr(mod_def_arguments, "argument", [])}
    for arg in instance_args:
        if isinstance(arg, ModuleTextArg):
            arg_def = arg_def_by_id.get(arg.ref_id)
            if arg_def is not None:
                result[arg_def.name] = arg.value
    return result


def compute_param_ref_defaults(
    refs_container: object, idx: ApplicationIndexer
) -> dict[str, str]:
    """Map pr.id to effective value for a static section's ParameterRefs.

    Uses pr.value, else the base Parameter's value via idx.
    """
    result: dict[str, str] = {}
    refs = (
        getattr(refs_container, "parameter_ref", None)
        if refs_container is not None
        else None
    )
    if not refs:
        return result
    for pr in refs:
        value = pr.value
        if value is None:
            base = idx.parameters.get(pr.ref_id)
            if base is not None:
                value = base.value
        if value is not None:
            result[pr.id] = value
    return result


def compute_param_ref_bases(
    refs_container: object, idx: ApplicationIndexer
) -> dict[str, str]:
    """Map pr.id to the module argument its Parameter's ``BaseValue`` names: the parameter
    takes that argument's value."""
    result: dict[str, str] = {}
    refs = getattr(refs_container, "parameter_ref", None)
    if not refs:
        return result
    for pr in refs:
        param = idx.parameters.get(pr.ref_id)
        base = getattr(param, "base_value", None)
        if base is not None:
            result[pr.id] = base
    return result


# The innermost module instance in an instance-qualified ref, e.g. "MD-34_M-15_MI-1" (and
# "MD-34"), or the submodule instance "MD-34_M-15_MI-1_SM-1_M-1_MI-1-1-2" (and "MD-34").
_INSTANCE_IN_REF = re.compile(
    r"(?:^|_)((MD-[^_]+)_M-[^_]+_MI-[^_]+(?:_SM-[^_]+_M-[^_]+_MI-[^_]+)*)_"
)
# A submodule instance in a ref under the id without its enclosing instance, e.g.
# "MD-1_SM-1_M-1_MI-1" (and "MD-1_SM-1").
_LEGACY_SUBMODULE_IN_REF = re.compile(r"(?:^|_)((MD-[^_]+_SM-[^_]+)_M-[^_]+_MI-[^_]+)_")
# A submodule instance id: the enclosing instances' path, then "SM-<n>_M-<m>_MI-<counters>".
_SUBMODULE_INSTANCE = re.compile(
    r"(.*?MD-[^_]+)_M-[^_]+_MI-[^_]+(?:_SM-[^_]+_M-[^_]+_MI-[^_]+)*"
    r"_(SM-[^_]+)_M-[^_]+_MI-[^_]+"
)


def _submodule_definition(instance_id: str) -> tuple[str, str] | None:
    """``(submodule definition, top-level module definition)`` of a submodule instance id,
    e.g. ``("MD-4_SM-1", "MD-4")`` for ``MD-4_M-15_MI-1_SM-1_M-1_MI-1-1-2``; ``None`` for
    the id of a module instance (or a submodule instance id that does not name its
    enclosing instance)."""
    match = _SUBMODULE_INSTANCE.fullmatch(instance_id)
    if match is None:
        return None
    return f"{match.group(1)}_{match.group(2)}", match.group(1)


def _instance_length(scope: ParameterState) -> int:
    """The length of the id of the module instance ``scope`` is (0 for the application)."""
    return len(scope.module_instance_id) if isinstance(scope, ModuleState) else 0


def _counters(path: tuple[int, ...]) -> str:
    """The counters of a repeat path as a submodule instance's id ends with them (``1-1-2``)."""
    return "-".join(str(n) for n in path)


@lru_cache(maxsize=1 << 16)
def _qualified(element_id: str, app_id: str | None) -> str:
    """``element_id`` qualified with the application id, when it is relative to it."""
    if not app_id or element_id.startswith(f"{app_id}_"):
        return element_id
    return f"{app_id}_{element_id}"


@lru_cache(maxsize=1 << 17)
def _qualified_in(module_instance_id: str, ref_id: str) -> str:
    """``ref_id`` (local to a module definition) qualified with the module instance
    ``module_instance_id``: the part they share swapped for the instance's id. Every evaluation
    qualifies each parameter of each instance again."""
    i, n = 0, min(len(module_instance_id), len(ref_id))
    while i < n and module_instance_id[i] == ref_id[i]:
        i += 1
    return module_instance_id + ref_id[i - 1 :]


class _InstanceIds:
    """Module instance ids in their order, to find the first one that is a part of a ref id
    between underscores (or at its start or end) without searching for each of them: such a
    part is a run of the ref id's underscore-separated pieces, which starts with the first
    piece of an instance id and ends with the last piece of one."""

    __slots__ = ("_firsts", "_lasts", "_order", "_owners", "_placed", "routes")

    def __init__(self, ids: Iterable[str]) -> None:
        self._order = {mid: n for n, mid in enumerate(ids)}
        self._firsts = {mid.split("_", 1)[0] for mid in self._order}
        self._lasts = {mid.rsplit("_", 1)[-1] for mid in self._order}
        # The owners found so far: the same instances own the same values seeding after seeding.
        self._owners: dict[str, str | None] = {}
        self._placed: dict[tuple[str, str, str], tuple[str, str]] = {}
        # The routes found so far (see route).
        self.routes: dict[str, tuple[str, str, str, str]] = {}

    def place(self, ref_id: str, owner: str, definition: str) -> tuple[str, str]:
        """For the value of ``ref_id`` its instance ``owner`` owns (a module instance of the
        module definition ``definition``): the instance's id with the application's part of
        ``ref_id`` in front, and the value's ref id in the definition."""
        key = (ref_id, owner, definition)
        placed = self._placed.get(key)
        if placed is None:
            p = f"_{ref_id}_".find(f"_{owner}_")
            app_prefix = ref_id[:p]
            suffix = ref_id[p + len(owner) :]
            placed = self._placed[key] = (
                app_prefix + owner,
                app_prefix + definition + suffix,
            )
        return placed

    def route(self, ref_id: str, bases: Mapping[str, str]) -> tuple[str, str, str, str]:
        """Where the value of ``ref_id`` goes, with ``bases`` the definition the local ids of
        each instance start with: the instance that owns it ("" for the application), its id
        and the value's ref id in it, as :meth:`owner` and :meth:`place` give them, and the
        definition. Kept in :attr:`routes`, found again where the definition is the same."""
        owner = self.owner(ref_id)
        if owner is None:
            found = ("", "", ref_id, "")
        else:
            base = bases[owner]
            found = (owner, *self.place(ref_id, owner, base), base)
        self.routes[ref_id] = found
        return found

    def owner(self, ref_id: str) -> str | None:
        """The first instance id that is such a part of ``ref_id``; None when none is."""
        owners = self._owners
        if ref_id in owners:
            return owners[ref_id]
        found = owners[ref_id] = self._find(ref_id)
        return found

    def _find(self, ref_id: str) -> str | None:
        order = self._order
        if len(order) <= 8:
            wrapped = f"_{ref_id}_"
            return next((mid for mid in order if f"_{mid}_" in wrapped), None)
        pieces = ref_id.split("_")
        found: str | None = None
        rank = len(order)
        for start, first in enumerate(pieces):
            if first not in self._firsts:
                continue
            for end in range(start, len(pieces)):
                if pieces[end] not in self._lasts:
                    continue
                part = "_".join(pieces[start : end + 1])
                n = order.get(part)
                if n is not None and n < rank:
                    found, rank = part, n
        return found


@lru_cache(maxsize=16)
def _instance_ids(ids: tuple[str, ...]) -> _InstanceIds:
    """The :class:`_InstanceIds` of module instance ids in their order (of the last few lists:
    a UI is seeded again and again with the same instances)."""
    return _InstanceIds(ids)


@lru_cache(maxsize=1 << 17)
def _instance_key(ref_id: str, app_id: str | None) -> tuple[str, str, str] | None:
    """The module instance in an instance-qualified ref id (see ``_INSTANCE_IN_REF`` and
    ``_LEGACY_SUBMODULE_IN_REF``) qualified with the application id ``app_id`` (see
    :func:`_qualified`), with the instance as the ref id names it and its module definition;
    None for another ref id."""
    match = _INSTANCE_IN_REF.search(ref_id) or _LEGACY_SUBMODULE_IN_REF.search(ref_id)
    if match is None:
        return None
    return _qualified(match.group(1), app_id), match.group(1), match.group(2)


@cache
def _state_fields(cls: type[ParameterState]) -> tuple[str, ...]:
    """The fields of the state class ``cls`` and its bases."""
    return tuple(
        name
        for klass in cls.__mro__
        for name in klass.__dict__.get("__slots__", ())
        if name != "__weakref__"
    )


class ParameterState:
    """Base of GlobalState/ModuleState; nodes form a root/module/submodule tree.

    Reads climb the parent chain, writes stay local, and Rename text overrides
    never walk parents. Active ref sets survive trim_to_active() and reset only
    on reset_active(), so callers can read them after ui()/evaluate() returns.
    """

    __slots__ = (
        "__weakref__",
        "_active_assigns",
        "_active_com_object_refs",
        "_active_module_keys",
        "_active_param_refs",
        "_alloc_positions",
        "_assign_seen",
        "_assign_targets",
        "_assign_written",
        "_assigned_from",
        "_assigns_gated",
        "_assigns_now",
        "_children",
        "_com_obj_instance_refs",
        "_discovered_active_param_refs",
        "_dormant_children",
        "_evaluation_writes",
        "_gate_param_refs",
        "_known_param_ref_values",
        "_param_ref_defaults",
        "_parent_ref",
        "_pass_changed",
        "_pass_texts",
        "_pass_values",
        "_seeded",
        "_text",
        "_ungated_writes",
        "param_ref_id_to_value",
    )

    # Fields that are replaced, never changed in place (the static defaults of an application or
    # a module definition, tens of thousands of entries): a copy of the state shares them.
    _SHARED_FIELDS: ClassVar[frozenset[str]] = frozenset({"_param_ref_defaults"})

    @property
    def _parent(self) -> ParameterState | None:
        """The scope this one is in. Held weakly: the scope holds its module instances, and a
        reference back would make a cycle, kept until the garbage collector runs (see
        xknxeditor.prod.gc_pause)."""
        ref = self._parent_ref
        return ref() if ref is not None else None

    @_parent.setter
    def _parent(self, parent: ParameterState | None) -> None:
        self._parent_ref = weakref.ref(parent) if parent is not None else None

    def __deepcopy__(self, memo: dict[int, Any]) -> Self:
        """A copy with scopes and containers of its own. What the containers hold is shared: ids
        and texts, the settings of group objects and module arguments, which are replaced and
        never changed in place. Copied one by one, they took most of the time an edit of a device
        with many module instances takes."""
        cls = type(self)
        new = cls.__new__(cls)
        memo[id(self)] = new
        for name in _state_fields(cls):
            if not hasattr(self, name):
                continue
            if name == "_parent_ref":
                # The copy of the scope this one is in (made with it: the copy of a whole state).
                parent = self._parent
                new._parent = None if parent is None else copy.deepcopy(parent, memo)
                continue
            value = getattr(self, name)
            if name in ("_children", "_dormant_children"):
                value = {
                    key: copy.deepcopy(child, memo) for key, child in value.items()
                }
            elif name not in self._SHARED_FIELDS and isinstance(value, dict | set):
                value = cast("dict[Any, Any] | set[Any]", value).copy()
            setattr(new, name, value)
        for name, value in getattr(self, "__dict__", {}).items():
            setattr(new, name, copy.deepcopy(value, memo))
        return new

    def __init__(
        self,
        values: dict[str, str] | None = None,
        parent: ParameterState | None = None,
        param_ref_defaults: dict[str, str] | None = None,
    ) -> None:
        self.param_ref_id_to_value: dict[str, str] = dict(values or {})
        # Durable store of every EXPLICIT value ever imported or set in this scope. Unlike
        # param_ref_id_to_value it is never trimmed to the active set, so a parameter whose block was
        # deactivated (its value dropped from the active/encoding map by trim_to_active) can still be
        # resolved to its real value when the block is reactivated -- otherwise get() falls back to a
        # static default and the eval picks a different Choose branch (different ComObjectRef).
        self._known_param_ref_values: dict[str, str] = dict(values or {})
        self._parent = parent
        self._children: dict[str, ModuleState] = {}
        # The module instances an evaluation no longer reached, by key: an instance that comes
        # back takes their explicit values again, as a device built from its stored values does.
        self._dormant_children: dict[str, ModuleState] = {}
        self._text: dict[str, str] = {}
        self._active_param_refs: set[str] = set()
        # Params marked active during the union-discovery pass (a full eval WITHOUT union
        # suppression). Frozen by snapshot_discovered_active() before the render pass, then read by
        # a Union-member Choose to decide the active overlay order-independently (the reached member
        # wins, not the one carrying a stale explicit value from an inactive branch).
        self._discovered_active_param_refs: set[str] = set()
        # Params that were active in the previous pass; a Choose on any other param renders
        # nothing. None while no pass has run (the first pass is not gated).
        self._gate_param_refs: set[str] | None = None
        # The module instances the current pass reached, in the order it reached them.
        self._active_module_keys: dict[str, None] = {}
        self._active_com_object_refs: set[str] = set()
        self._alloc_positions: dict[str, int] = {}
        self._param_ref_defaults: dict[str, str] = param_ref_defaults or {}
        self._com_obj_instance_refs: dict[str, ComObjectInstanceRef] = {}
        # The values and texts the current pass wrote (an Assign, a Rename), each with what it
        # was before the pass's first write to it: a pass that leaves one different has to be
        # followed by another, as a node read before the write saw the old value.
        self._pass_values: dict[str, str | None] = {}
        # The param-refs the Assigns of the current pass wrote from another one: target ->
        # source (local ids of this scope).
        self._assigned_from: dict[str, str] = {}
        # The targets of the Assigns of the current pass that apply with a value (local ids of
        # this scope), whether they wrote it in the pass or not.
        self._assign_targets: set[str] = set()
        # The targets the Assigns of the current pass wrote (see run_assign).
        self._assign_written: set[str] = set()
        # The Assigns the current pass reached in this scope (see note_assign): those that
        # apply.
        self._active_assigns: set[int] = set()
        # The Assigns that applied after the last pass with gates (the last pass of the last
        # evaluation, see commit_assigns), each with the value of its source then (None for
        # one with a fixed value): an Assign writes when it starts applying or its source
        # changed (see run_assign).
        self._assign_seen: dict[int, str | None] = {}
        # The same of the current pass, and whether it has gates (only a pass with gates
        # tells which Assigns apply).
        self._assigns_now: dict[int, str | None] = {}
        self._assigns_gated = False
        # The param-refs whose values this scope takes as what its Assigns wrote (see
        # mark_seeded) until its first evaluation ends; None otherwise.
        self._seeded: frozenset[str] | None = None
        # The values the targets of the Assigns of a pass without gates (see
        # undo_ungated_assigns) had before (the known value, and the value of the map).
        self._ungated_writes: dict[str, tuple[str | None, str | None]] = {}
        # The values the targets the Assigns of the current evaluation wrote had before its
        # first such write (as _ungated_writes; see give_back_lapsed_assigns).
        self._evaluation_writes: dict[str, tuple[str | None, str | None]] = {}
        self._pass_texts: dict[str, str | None] = {}
        # Whether a write of the current pass changed a value of this scope (an Assign that
        # writes another value than the target holds, a value given back after the pass): a
        # pass that changed none read every value as it started with.
        self._pass_changed = False

    def get(self, ref_id: str) -> str | None:
        # Prefer the durable known value: it survives trim_to_active(), so an inactive block's
        # imported value still drives branch selection when the block is (re)evaluated.
        known = self._known_param_ref_values.get(ref_id)
        if known is not None:
            return known
        val = self.param_ref_id_to_value.get(ref_id)
        if val is not None:
            return val
        # The scope this one is in (see _parent), looked up once: every evaluation reads
        # millions of values.
        ref = self._parent_ref
        parent = ref() if ref is not None else None
        if parent is not None:
            parent_val = parent.get(ref_id)
            if parent_val is not None:
                return parent_val
        return self._param_ref_defaults.get(ref_id)

    def has_explicit_param(self, ref_id: str) -> bool:
        """Whether ``ref_id`` has an explicit (imported or set) value in this scope or a parent.

        Distinguishes a real, chosen value from a mere static default -- used to resolve which member
        of a Union is the active overlay independent of node/source ordering."""
        if ref_id in self._known_param_ref_values:
            return True
        return (
            self._parent.has_explicit_param(ref_id)
            if self._parent is not None
            else False
        )

    def set_param_ref_defaults(self, param_ref_defaults: dict[str, str]) -> None:
        self._param_ref_defaults = param_ref_defaults

    def get_arg(self, ref_id: str) -> ModuleNumericArg | None:
        return None

    def get_arg_defaults(self) -> dict[str, str]:
        return {}

    def is_root(self) -> bool:
        """Whether this is the application's scope (no module instance's)."""
        return self._parent is None

    def set(self, ref_id: str, value: str) -> None:
        if ref_id not in self._pass_values:
            self._pass_values[ref_id] = self._known_param_ref_values.get(ref_id)
        if not self._pass_changed and (
            self._known_param_ref_values.get(ref_id) != value
            or self.param_ref_id_to_value.get(ref_id) != value
        ):
            self._pass_changed = True
        self.param_ref_id_to_value[ref_id] = value
        self._known_param_ref_values[ref_id] = value

    def set_values(self, values: Mapping[str, str]) -> None:
        """:meth:`set` each of ``values``, in their order."""
        if (
            self.param_ref_id_to_value
            or self._known_param_ref_values
            or self._pass_values
        ):
            for ref_id, value in values.items():
                self.set(ref_id, value)
            return
        # Into a scope without values: each is new to all three.
        self._pass_values.update(dict.fromkeys(values))
        self.param_ref_id_to_value.update(values)
        self._known_param_ref_values.update(values)

    def run_assign(
        self,
        key: int,
        target: str,
        value: str | None,
        *,
        from_source: bool,
        always: bool = False,
    ) -> None:
        """The Assign ``key`` (the id of its element) of the current pass applies: its value is
        ``value``, the value of its source (``from_source``) or its fixed one. It writes it into
        ``target`` when it starts applying (it did not apply after the last pass with gates) and
        whenever its source has another value than then; else the target keeps the value it
        has, also one set directly meanwhile. The first evaluation of a scope is the start of
        every Assign it reaches, except in a scope that takes its values as what its Assigns
        wrote (see :meth:`mark_seeded`): an Assign that applies then writes only a target
        without such a value. ``always`` writes it in any case.

        The value is stored like any other value and stays when the Assign no longer applies.
        Nothing is written while the source has no value."""
        self._assigns_now[key] = value if from_source else None
        if value is None:
            return
        self._assign_targets.add(target)
        if not (
            always or self.assign_writes(key, target, value, from_source=from_source)
        ):
            return
        before = (
            self._known_param_ref_values.get(target),
            self.param_ref_id_to_value.get(target),
        )
        if self._gate_param_refs is None:
            self._ungated_writes.setdefault(target, before)
        self._evaluation_writes.setdefault(target, before)
        self.set(target, value)
        self._assign_written.add(target)

    def assign_writes(
        self, key: int, target: str, value: str | None, *, from_source: bool
    ) -> bool:
        """Whether the Assign ``key`` of the current pass writes into ``target`` when its value
        is ``value`` (see :meth:`run_assign`; it writes no value None in any case)."""
        seen = self._assign_seen
        if key in seen:
            return from_source and seen[key] != value
        return self._seeded is None or target not in self._seeded

    @property
    def gated(self) -> bool:
        """Whether the Chooses of the current pass are gated (see :meth:`is_gate_active`)."""
        return self._gate_param_refs is not None

    def commit_assigns(self) -> None:
        """An evaluation ended (this scope and the module scopes below): the Assigns of its
        last pass are those that apply, with the values of their sources then (see
        :meth:`run_assign`), and the scope's seeding is over."""
        self._assign_seen = dict(self._assigns_now)
        self._seeded = None
        self._evaluation_writes.clear()
        for child in self._children.values():
            child.commit_assigns()
        # The Assigns of an instance set aside do not apply: each starts applying again when
        # the instance comes back.
        for child in self._dormant_children.values():
            child.restart_assigns()

    def mark_seeded(self) -> None:
        """Take the values this scope and the module scopes below hold now as what their
        Assigns wrote, until their first evaluation ends (see :meth:`run_assign`)."""
        self._seeded = frozenset(self._known_param_ref_values)
        for child in self._children.values():
            child.mark_seeded()

    def restart_assigns(self) -> None:
        """Take every Assign of this scope and the module scopes below as not applying, so that
        each one the next evaluation reaches starts applying and writes its target (see
        :meth:`run_assign`), as in the first evaluation of a device calculated from its values
        anew."""
        self._assign_seen = {}
        self._assigns_now = {}
        self._assigns_gated = False
        self._seeded = None
        for child in (*self._children.values(), *self._dormant_children.values()):
            child.restart_assigns()

    def note_assign(self, key: int) -> None:
        """The current pass reached the Assign ``key`` (the id of its element) in this scope:
        it applies, whatever it writes."""
        self._active_assigns.add(key)

    def active_assigns(self) -> set[tuple[str, int]]:
        """The Assigns the last pass reached, in this scope and the module scopes below, each
        as the id of the module instance it is in (empty for the application) with its key."""
        instance = getattr(self, "module_instance_id", "")
        result = {(instance, key) for key in self._active_assigns}
        for child in self._children.values():
            result |= child.active_assigns()
        return result

    def undo_ungated_assigns(self) -> None:
        """After a pass with gates, give back the values the Assigns of the pass without gates
        before it wrote that no Assign of this pass writes (this scope and the module scopes
        below). A pass without gates (the first, no parameter known active yet) selects a branch
        of every Choose, also of one whose parameter is not active, which selects none: its
        Assigns do not apply, and leave the values as they were. The pass with gates writes
        again what an Assign that starts applying wrote in it (a pass without gates does not
        tell which Assigns apply, see :meth:`reset_active`). A value given back counts as
        changed by the pass."""
        if self._gate_param_refs is not None and self._ungated_writes:
            for ref_id, (known, value) in self._ungated_writes.items():
                if ref_id in self._assign_written:
                    continue
                self._pass_changed = True
                if ref_id not in self._pass_values:
                    self._pass_values[ref_id] = self._known_param_ref_values.get(ref_id)
                if known is None:
                    self._known_param_ref_values.pop(ref_id, None)
                else:
                    self._known_param_ref_values[ref_id] = known
                if value is None:
                    self.param_ref_id_to_value.pop(ref_id, None)
                else:
                    self.param_ref_id_to_value[ref_id] = value
            self._ungated_writes.clear()
        for child in self._children.values():
            child.undo_ungated_assigns()

    def give_back_lapsed_assigns(self) -> None:
        """After a pass with gates, give back the values Assigns wrote in an earlier pass of the
        evaluation into targets no Assign of this pass applies to (this scope and the module
        scopes below). Such an Assign applied only while the evaluation had not settled (a
        value read before a later write, or one written by an Assign that does not apply
        either): the value it wrote is no value of the device. A value given back counts as
        changed by the pass."""
        if self._gate_param_refs is not None and self._evaluation_writes:
            for ref_id in [
                r for r in self._evaluation_writes if r not in self._assign_targets
            ]:
                known, value = self._evaluation_writes.pop(ref_id)
                self._pass_changed = True
                if ref_id not in self._pass_values:
                    self._pass_values[ref_id] = self._known_param_ref_values.get(ref_id)
                if known is None:
                    self._known_param_ref_values.pop(ref_id, None)
                else:
                    self._known_param_ref_values[ref_id] = known
                if value is None:
                    self.param_ref_id_to_value.pop(ref_id, None)
                else:
                    self.param_ref_id_to_value[ref_id] = value
        for child in self._children.values():
            child.give_back_lapsed_assigns()

    def assign_targets(self) -> set[str]:
        """The (instance-qualified) targets of the Assigns that apply with a value in the last
        pass (written in it or before), in this scope and the module scopes below."""
        result = {self.qualify(ref) for ref in self._assign_targets}
        for child in self._children.values():
            result |= child.assign_targets()
        return result

    def changed_explicit_values(self, before: ParameterState | None) -> dict[str, str]:
        """The explicit values of this scope and the module scopes below that are not in
        ``before`` (a copy of this scope taken earlier; ``None``: none), by instance-qualified
        id."""
        old = before._known_param_ref_values if before is not None else {}
        result = {
            self.qualify(ref): value
            for ref, value in self._known_param_ref_values.items()
            if old.get(ref) != value
        }
        for key, child in self._children.items():
            result.update(
                child.changed_explicit_values(
                    None
                    if before is None
                    else before._children.get(key) or before._dormant_children.get(key)
                )
            )
        return result

    def set_text(self, ref_id: str, text: str) -> None:
        if ref_id not in self._pass_texts:
            self._pass_texts[ref_id] = self._text.get(ref_id)
        self._text[ref_id] = text

    def pass_kept_values(self) -> bool:
        """Whether no write of the pass since :meth:`reset_active` changed a value at any point
        (see ``_pass_changed``) and no value a pass without gates wrote waits to be given back
        (see :meth:`undo_ungated_assigns`), in this scope and the module scopes below: a pass
        after it from the same gates reads every value it read and writes none."""
        if self._pass_changed or self._ungated_writes:
            return False
        return all(child.pass_kept_values() for child in self._children.values())

    def pass_changed_state(self) -> bool:
        """Whether the pass since :meth:`reset_active` left a value or a text different from
        what it was before the pass (this scope or a module scope below)."""
        if any(
            self._known_param_ref_values.get(ref) != old
            for ref, old in self._pass_values.items()
        ) or any(self._text.get(ref) != old for ref, old in self._pass_texts.items()):
            return True
        return any(child.pass_changed_state() for child in self._children.values())

    def get_text(self, ref_id: str) -> str | None:
        return self._text.get(ref_id)

    def mark_active_param(self, ref_id: str) -> None:
        # A rendered widget re-enters the active/encoding map: restore its durable known value so a
        # parameter whose value was trimmed while inactive encodes its real value once reactivated,
        # not a static default.
        if ref_id not in self.param_ref_id_to_value:
            known = self._known_param_ref_values.get(ref_id)
            if known is not None:
                self.param_ref_id_to_value[ref_id] = known
        self._active_param_refs.add(ref_id)

    def mark_active_params(
        self, ref_ids: Sequence[str], as_set: frozenset[str]
    ) -> None:
        """:meth:`mark_active_param` of each of ``ref_ids`` in their order (``as_set``: the
        same as a set)."""
        values = self.param_ref_id_to_value
        if not values.keys() >= as_set:
            for ref_id in ref_ids:
                if ref_id not in values:
                    known = self._known_param_ref_values.get(ref_id)
                    if known is not None:
                        values[ref_id] = known
        self._active_param_refs.update(as_set)

    def mark_active_com_object(self, ref_id: str) -> None:
        self._active_com_object_refs.add(ref_id)

    def mark_active_com_objects(self, ref_ids: frozenset[str]) -> None:
        """:meth:`mark_active_com_object` of each of ``ref_ids``."""
        self._active_com_object_refs.update(ref_ids)

    def pass_start(
        self,
    ) -> tuple[
        dict[str, str],
        dict[str, str],
        dict[str, str],
        frozenset[str] | None,
        frozenset[str],
        dict[str, str],
        dict[str, ComObjectInstanceRef],
    ]:
        """What the reads of a pass over this scope (without a parent) can depend on as it
        starts: copies of the known values, of the values, the defaults (not a copy: they are
        replaced, never changed), the gates (None: not gated), the parameters reached in the
        union discovery, the texts and the group object settings."""
        gate = self._gate_param_refs
        return (
            dict(self._known_param_ref_values),
            dict(self.param_ref_id_to_value),
            self._param_ref_defaults,
            None if gate is None else frozenset(gate),
            frozenset(self._discovered_active_param_refs),
            dict(self._text),
            dict(self._com_obj_instance_refs),
        )

    def pass_written(self) -> tuple[Mapping[str, object], Mapping[str, object]]:
        """The values and the texts the current pass wrote so far in this scope (by key)."""
        return self._pass_values, self._pass_texts

    def pass_writes(self) -> tuple[frozenset[str], frozenset[str]]:
        """:meth:`pass_written`, kept as it is once the pass ended."""
        return frozenset(self._pass_values), frozenset(self._pass_texts)

    def apply_assign(
        self,
        key: int,
        target: str,
        source: str | None,
        value: str | None,
        *,
        marks: bool,
    ) -> None:
        """The Assign ``key`` (the id of its element) of the current pass applies in this
        scope, as it does in a pass that explores nothing (see AssignNode): it is noted,
        with ``marks`` its ``target`` and ``source`` are marked active, and it writes its
        fixed ``value``, else its source's (see :meth:`run_assign`). One call for all of it:
        a pass of a large application runs thousands of Assigns."""
        self._active_assigns.add(key)
        if marks:
            self.mark_active_param(target)
            if source is not None:
                self.mark_active_param(source)
        if value is not None:
            # The last Assign of the pass decides where the target's value comes from.
            self._assigned_from.pop(target, None)
            self.run_assign(key, target, value, from_source=False)
        elif source is not None:
            self._assigned_from[target] = source
            self.run_assign(key, target, self.get(source), from_source=True)

    def redo_assigns(self, assigns: Iterable[AssignDone]) -> None:
        """:meth:`apply_assign` without the marks of each of ``assigns`` in their order (see
        :data:`AssignDone`), with the value its source has now known: one call for all
        those of an evaluation taken again (see EvalMemo), :meth:`run_assign` and
        :meth:`set` done in place (a search takes thousands of them again each pass)."""
        active = self._active_assigns
        assigned_from = self._assigned_from
        seen = self._assign_seen
        seeded = self._seeded
        now = self._assigns_now
        targets = self._assign_targets
        known = self._known_param_ref_values
        values = self.param_ref_id_to_value
        pass_values = self._pass_values
        evaluation = self._evaluation_writes
        ungated = self._ungated_writes if self._gate_param_refs is None else None
        written = self._assign_written
        changed = False
        for key, target, source, fixed, read in assigns:
            active.add(key)
            if fixed is not None:
                # The last Assign of the pass decides where the target's value comes from.
                assigned_from.pop(target, None)
                value, from_source = fixed, False
            elif source is not None:
                assigned_from[target] = source
                value, from_source = read, True
            else:
                continue
            # As run_assign.
            now[key] = value if from_source else None
            if value is None:
                continue
            targets.add(target)
            if key in seen:
                if not (from_source and seen[key] != value):
                    continue
            elif seeded is not None and target in seeded:
                continue
            before = (known.get(target), values.get(target))
            if ungated is not None:
                ungated.setdefault(target, before)
            evaluation.setdefault(target, before)
            # As set.
            if target not in pass_values:
                pass_values[target] = before[0]
            if before[0] != value or before[1] != value:
                changed = True
            values[target] = value
            known[target] = value
            written.add(target)
        if changed:
            self._pass_changed = True

    def mark_assigned_from(self, target: str, source: str) -> None:
        """An Assign of the current pass wrote ``target`` from ``source``."""
        self._assigned_from[target] = source

    def mark_assigned_constant(self, target: str) -> None:
        """An Assign of the current pass wrote a fixed value into ``target``: a copy an
        earlier Assign of the pass made is written over."""
        self._assigned_from.pop(target, None)

    def assigned_from(self) -> dict[str, str]:
        """The param-refs the Assigns of the last pass wrote from another one, in this scope:
        target -> source."""
        return dict(self._assigned_from)

    def set_com_obj_instance_ref(self, ref_id: str, coir: ComObjectInstanceRef) -> None:
        self._com_obj_instance_refs[ref_id] = coir

    def set_com_obj_instance_refs(self, coirs: Iterable[ComObjectInstanceRef]) -> None:
        """Make ``coirs`` the com-object instance refs of this scope, replacing those it had."""
        self._com_obj_instance_refs.clear()
        self._com_obj_instance_refs.update((coir.ref_id, coir) for coir in coirs)

    def get_com_obj_instance_ref(self, ref_id: str) -> ComObjectInstanceRef | None:
        result = self._com_obj_instance_refs.get(ref_id)
        if result is not None:
            return result
        if self._parent is not None:
            return self._parent.get_com_obj_instance_ref(ref_id)
        return None

    def com_obj_instance_ref_ids(self) -> set[str]:
        """Every com-object instance ref id known to this scope and its children.

        These are the com objects the device actually instantiated (its GroupObjectTree),
        provided when reconstructing state from a project. Empty for a device configured
        from scratch (no saved instances)."""
        result = set(self._com_obj_instance_refs)
        for child in self._children.values():
            result |= child.com_obj_instance_ref_ids()
        return result

    def root(self) -> ParameterState:
        """The application's scope: the one all module instances are in."""
        scope: ParameterState = self
        while scope._parent is not None:
            scope = scope._parent
        return scope

    def alloc_position(self, alloc_id: str, default: int) -> int:
        return self._alloc_positions.get(alloc_id, default)

    def set_alloc_position(self, alloc_id: str, position: int) -> None:
        self._alloc_positions[alloc_id] = position

    def alloc_positions(self) -> dict[str, int]:
        """A copy of this scope's allocator positions."""
        return dict(self._alloc_positions)

    def set_alloc_positions(self, positions: dict[str, int]) -> None:
        self._alloc_positions = dict(positions)

    def reset_alloc_positions(self) -> None:
        """Start every allocator of this scope and the module scopes below at its start again."""
        self._alloc_positions.clear()
        for child in self._children.values():
            child.reset_alloc_positions()

    def reset_active(self) -> None:
        """Reset active ref sets ahead of the next traversal.

        The discovered-active snapshot is intentionally NOT cleared: it is set once by the
        discovery pass and consumed by the following render pass (which resets the live active
        sets in between)."""
        self._active_param_refs.clear()
        self._active_module_keys.clear()
        self._active_com_object_refs.clear()
        self._alloc_positions.clear()
        self._pass_values.clear()
        self._pass_texts.clear()
        self._pass_changed = False
        self._assigned_from.clear()
        self._assign_targets.clear()
        self._assign_written.clear()
        self._active_assigns.clear()
        # The Assigns a pass with gates reaches are those that apply; a pass without gates
        # also reaches Assigns that do not.
        if self._assigns_gated:
            self._assign_seen = self._assigns_now
        self._assigns_now = {}
        self._assigns_gated = self._gate_param_refs is not None
        for child in self._children.values():
            child.reset_active()

    def snapshot_discovered_active(self) -> None:
        """Freeze the current per-scope active params as the union-discovery result.

        Called after a full eval with union suppression disabled; the render pass then reads it via
        is_discovered_active() so a Union member's overlay decision does not depend on eval order."""
        self._discovered_active_param_refs = set(self._active_param_refs)
        for child in self._children.values():
            child.snapshot_discovered_active()

    def is_discovered_active(self, ref_id: str) -> bool:
        """Whether ``ref_id`` was reached (marked active) in the union-discovery pass, in this scope
        or a parent. Mirrors is_active_param but reads the frozen discovery snapshot."""
        if ref_id in self._discovered_active_param_refs:
            return True
        return (
            self._parent.is_discovered_active(ref_id)
            if self._parent is not None
            else False
        )

    def clear_gate(self) -> None:
        """Stop gating Chooses (this scope and its children) until the next update."""
        self._gate_param_refs = None
        self._ungated_writes.clear()
        self._evaluation_writes.clear()
        for child in self._children.values():
            child.clear_gate()

    def update_gate_active(self) -> bool:
        """Gate the next pass by the params active now; whether that differs from before."""
        changed = self._gate_param_refs != self._active_param_refs
        self._gate_param_refs = set(self._active_param_refs)
        for child in self._children.values():
            changed = child.update_gate_active() or changed
        return changed

    def is_gate_active(self, ref_id: str) -> bool:
        """Whether a Choose on ``ref_id`` may select a branch: the param was active in the
        previous pass, in this scope or a parent. True for a scope without a previous pass."""
        if self._gate_param_refs is None or ref_id in self._gate_param_refs:
            return True
        return (
            self._parent.is_gate_active(ref_id) if self._parent is not None else False
        )

    def discard_active_refs(
        self, param_ref_ids: set[str], com_object_ref_ids: set[str]
    ) -> None:
        """Drop the given refs from the active sets (this scope and its children).

        Used to deactivate an inactive channel's parameters and com objects after the
        traversal, so a device configured with that channel disabled does not encode
        or expose them (matching the device's instantiated group objects)."""
        self._active_param_refs -= param_ref_ids
        self._active_com_object_refs -= com_object_ref_ids
        for child in self._children.values():
            child.discard_active_refs(param_ref_ids, com_object_ref_ids)

    def trim_to_active(self) -> None:
        """Drop inactive param-ref values, then recurse into module children.

        Unvisited module children are dropped so inactive modules encode nothing; their
        explicit values are kept for the instance to take again when it comes back.
        Active ref sets stay intact here for callers to read post-traversal.
        """
        inactive = self.param_ref_id_to_value.keys() - self._active_param_refs
        for key in inactive:
            del self.param_ref_id_to_value[key]
        self._text.clear()
        inactive_modules = self._children.keys() - self._active_module_keys.keys()
        for key in inactive_modules:
            self._dormant_children[key] = self._children.pop(key)
        for child in self._children.values():
            child.trim_to_active()

    def active_param_refs(self) -> set[str]:
        result = set(self._active_param_refs)
        for child in self._children.values():
            result.update(child.active_param_refs())
        return result

    def local_active_param_refs(self) -> set[str]:
        """The active ParameterRefs of this scope alone, by their local id."""
        return set(self._active_param_refs)

    def active_com_object_refs(self) -> set[str]:
        result = set(self._active_com_object_refs)
        for child in self._children.values():
            result.update(child.active_com_object_refs())
        return result

    def qualify(self, ref_id: str) -> str:
        return ref_id

    def qualify_local(self, ref_id: str) -> str:
        """Qualify ``ref_id`` in the scope that actually OWNS it, not the current one.

        A module-scoped Choose/Repeat can gate on an ancestor/application parameter (its ref is not
        module-def-local): that ref is marked active in the ancestor scope (unqualified), so its gate
        must stay unqualified too. Only a ref owned by THIS module scope (in its local value/default
        stores) gets the module-instance prefix. Prevents mis-qualifying inherited gate params, which
        would drop their com-objects from the chain-AND active set. (Com-object leaves are always
        current-scope-local, so they keep the plain ``qualify``.)"""
        if (
            ref_id in self._known_param_ref_values
            or ref_id in self.param_ref_id_to_value
            or ref_id in self._param_ref_defaults
        ):
            return self.qualify(ref_id)
        if self._parent is not None:
            return self._parent.qualify_local(ref_id)
        return self.qualify(ref_id)

    def find_scope_for_qualified(
        self, ref_id: str
    ) -> tuple[ParameterState, str] | None:
        # A project stores the instances side by side, a submodule instance beside the one it
        # is in, whose id starts its own: the innermost instance the id names is its scope.
        found: tuple[ParameterState, str] | None = None
        for child in self._children.values():
            result = child.find_scope_for_qualified(ref_id)
            if result is not None and (
                found is None
                or _instance_length(result[0]) > _instance_length(found[0])
            ):
                found = result
        return found

    def scopes(self) -> tuple[object, ...]:
        """The module scopes below this one in their order, each with its ids and the scopes
        below it: all :meth:`find_scope_for_qualified` goes by."""
        return tuple(child.scope_ids() for child in self._children.values())

    def scope_ids(self) -> tuple[object, ...]:
        """This scope's part of :meth:`scopes`."""
        return (None, None, self.scopes())

    def explicit_value(self, ref_id: str) -> str | None:
        """The value explicitly set in this scope, ignoring parents and defaults."""
        return self._known_param_ref_values.get(ref_id)

    def own_value(self, ref_id: str) -> str | None:
        """The value of ``ref_id`` as :meth:`get` gives it, but never that of a module argument
        the parameter takes its value from: its own, set or default."""
        return ParameterState.get(self, ref_id)

    def scope_set_aside(self, ref_id: str) -> tuple[ParameterState, str] | None:
        """As :meth:`find_scope_for_qualified`, among the module instances set aside until an
        evaluation reaches them again (see :meth:`trim_to_active`)."""
        if "_MI-" not in ref_id:
            return None
        found: list[tuple[ParameterState, str]] = []
        for children, aside in (
            (self._dormant_children, True),
            (self._children, False),
        ):
            for child in children.values():
                # The id of an instance starts with that of the one it is in.
                if not ref_id.startswith(child.module_instance_id):
                    continue
                if (place := child.scope_set_aside(ref_id)) is not None:
                    found.append(place)
                if aside and (place := child.find_scope_for_qualified(ref_id)):
                    found.append(place)
        # The innermost instance the id names, as in find_scope_for_qualified.
        return max(found, key=lambda place: _instance_length(place[0]), default=None)

    def instances_of(self, definition: str) -> list[tuple[ModuleState, bool]]:
        """The instances of the module definition ``definition`` in this scope at any depth, each
        with whether it is there now (and not set aside, see :meth:`scope_set_aside`)."""
        found: list[tuple[ModuleState, bool]] = []
        for children, there in (
            (self._children, True),
            (self._dormant_children, False),
        ):
            for child in children.values():
                if child.ref_id == definition:
                    found.append((child, there))
                found.extend(
                    (scope, there and below)
                    for scope, below in child.instances_of(definition)
                )
        return found

    def set_instance_ref(self, ref_id: str, value: str) -> None:
        found = self.find_scope_for_qualified(ref_id) or self.scope_set_aside(ref_id)
        if found is not None:
            scope, local = found
            scope.set(local, value)
        else:
            self.set(ref_id, value)

    def clear_instance_ref(self, ref_id: str) -> None:
        found = self.find_scope_for_qualified(ref_id) or self.scope_set_aside(ref_id)
        if found is not None:
            scope, local = found
            scope.param_ref_id_to_value.pop(local, None)
            scope._known_param_ref_values.pop(local, None)
        else:
            self.param_ref_id_to_value.pop(ref_id, None)
            self._known_param_ref_values.pop(ref_id, None)

    def module_child(
        self,
        module_id: str,
        repeat_idx: int = 1,
        arguments: dict[str, ModuleArg] | None = None,
        param_ref_defaults: dict[str, str] | None = None,
        arg_defaults: dict[str, str] | None = None,
        ref_id: str | None = None,
        param_ref_bases: dict[str, str] | None = None,
        repeat_path: tuple[int, ...] = (),
    ) -> ModuleState:
        """Fetch or create the module instance state, linked into the tree.

        ``repeat_path`` holds the iteration of each ``Repeat`` of this scope the ``Module`` is
        reached in, outermost first (empty outside one), ``repeat_idx`` the iteration counted
        through all of them (1 outside one)."""
        key, path, earlier = self._instance_key(module_id, repeat_idx, repeat_path)
        self._active_module_keys[key] = None
        if key not in self._children:
            stored = self._stored_at_root(key)
            legacy = None
            if self._parent is not None and "_SM-" in module_id:
                if earlier[0] != key:
                    legacy = self._stored_legacy(earlier[0])
                if legacy is None:
                    # The innermost iteration: what an instance was numbered by before.
                    legacy = self._stored_legacy(
                        f"{module_id}_MI-{repeat_path[-1] if repeat_path else 1}"
                    )
            if legacy is not None:
                if stored is None:
                    # A copy for each enclosing instance; the stored one is dropped with the
                    # root's instances that no pass reaches.
                    stored = copy.deepcopy(legacy, {id(legacy._parent): legacy._parent})
                    stored.module_instance_id = key
                else:
                    stored.take_missing_values(legacy)
            if stored is not None:
                self._children[key] = stored
        if key not in self._children:
            child = ModuleState(
                key,
                arguments,
                param_ref_defaults=param_ref_defaults,
                arg_defaults=arg_defaults,
                ref_id=ref_id,
                param_ref_bases=param_ref_bases,
            )
            child._parent = self
            child.repeat_path = path
            child.earlier = earlier
            dormant = self._dormant_children.pop(key, None)
            if dormant is not None:
                # The instance comes back with the values it had (its submodule instances
                # too), not with the defaults.
                child.take_missing_values(dormant)
                child._dormant_children.update(dormant._dormant_children)
                child._dormant_children.update(dormant._children)
            self._children[key] = child
        else:
            child = self._children[key]
            ref = child._parent_ref
            if ref is None or ref() is not self:
                child._parent = self
            child.repeat_path = path
            child.earlier = earlier
            if ref_id is not None:
                child.ref_id = ref_id
            if arguments is not None:
                child.arguments = arguments
            if param_ref_defaults is not None:
                child.set_param_ref_defaults(param_ref_defaults)
            if arg_defaults is not None:
                child.set_arg_defaults(arg_defaults)
            if param_ref_bases is not None:
                child.param_ref_bases = param_ref_bases
        return self._children[key]

    def _instance_key(
        self, module_id: str, repeat_idx: int, repeat_path: tuple[int, ...]
    ) -> tuple[str, tuple[int, ...], tuple[str, tuple[int, ...]]]:
        """The id of the instance of ``module_id`` reached here, its repeat path (the
        counters of the ``Repeat`` and ``Module`` elements it is nested in, outermost
        first), and both as they were before each of several nested Repeats had a counter of
        its own (only the innermost one counted). A module instance of the application is
        ``<Module>_MI-<iteration>``, the iteration counted through all its Repeats."""
        return (
            f"{module_id}_MI-{repeat_idx}",
            repeat_path,
            (
                f"{module_id}_MI-{repeat_path[-1] if repeat_path else 1}",
                repeat_path[-1:],
            ),
        )

    def _stored_legacy(self, legacy: str) -> ModuleState | None:
        """The state a project stored at the root for a submodule instance under an earlier
        id ``legacy``, left there: an id without the enclosing instance
        (``..._MD-1_SM-1_M-1_MI-1``), or with only the innermost of several nested Repeats
        counted (``..._MI-1_SM-1_M-1_MI-1-1-2`` for ``..._MI-1_SM-1_M-1_MI-1-1-1-2``). Such
        an id stood for the submodule instance of several instances, so each of them reads
        it. ``None`` when there is none."""
        root = self.root()
        if legacy in root._active_module_keys:
            return None
        # Set aside when the first evaluation did not reach it (see trim_to_active).
        found = root._children.get(legacy) or root._dormant_children.pop(legacy, None)
        if found is not None:
            root._children.setdefault(legacy, found)
        return found

    def take_missing_values(self, other: ParameterState) -> None:
        """Take the explicit values of ``other`` for the param-refs this scope has none for."""
        for ref_id, value in other._known_param_ref_values.items():
            if ref_id not in self._known_param_ref_values:
                self._known_param_ref_values[ref_id] = value
                self.param_ref_id_to_value.setdefault(ref_id, value)

    def _stored_at_root(self, key: str) -> ModuleState | None:
        """The state of the submodule instance ``key`` of this module instance that a project
        or seeding stored at the root (instances are stored side by side, see
        :meth:`GlobalState.from_project`), taken from there; ``None`` if there is none."""
        root = self.root()
        if root is self or key in root._active_module_keys:
            return None
        # A stored instance the first evaluation did not reach was set aside there (see
        # trim_to_active); it comes back with its values when its instance reaches it.
        found = root._children.pop(key, None)
        return found if found is not None else root._dormant_children.pop(key, None)

    def parameter_instance_refs(self) -> dict[str, str]:
        result = dict(self.param_ref_id_to_value)
        for child in self._children.values():
            result.update(child.parameter_instance_refs())
        return result

    def module_children(self) -> list[ModuleState]:
        return list(self._children.values())

    def instance_ids_name_instances(self) -> bool:
        """Whether the id of each module instance below this scope, also of each one set aside
        until an evaluation reaches it again, names a module instance (``_MI-``)."""
        pending = [*self._children.values(), *self._dormant_children.values()]
        while pending:
            scope = pending.pop()
            if "_MI-" not in scope.module_instance_id:
                return False
            pending.extend(scope._children.values())
            pending.extend(scope._dormant_children.values())
        return True

    def with_module_child_of(
        self, other: ParameterState, instance_id: str
    ) -> Self | None:
        """This state with the module instance ``instance_id`` (one of this scope's own) as
        ``other`` holds it, under the same key and in the same place among the instances: the
        instance's scope is ``other``'s, everything else this state's, both shared, not copied.
        ``None`` when either state has no such instance under that key. Only to be read: an
        evaluation of it would change both states."""
        key = next(
            (
                key
                for key, child in self._children.items()
                if child.module_instance_id == instance_id
            ),
            None,
        )
        theirs = other._children.get(key) if key is not None else None
        if theirs is None or theirs.module_instance_id != instance_id:
            return None
        cls = type(self)
        new = cls.__new__(cls)
        for name in _state_fields(cls):
            if hasattr(self, name):
                setattr(new, name, getattr(self, name))
        for name, value in getattr(self, "__dict__", {}).items():
            setattr(new, name, value)
        new._children = {
            own_key: theirs if own_key == key else child
            for own_key, child in self._children.items()
        }
        return new

    def reached_module_children(self) -> list[ModuleState]:
        """The module instances of this scope the last pass reached, in the order it reached
        them: the order of the ``Dynamic`` and of the iterations of a ``Repeat``."""
        return [
            self._children[key]
            for key in self._active_module_keys
            if key in self._children
        ]

    def is_active_in_scope(self, ref_id: str) -> bool:
        """Whether ``ref_id`` (a local id) was active in the last pass, in this scope or a
        parent."""
        if ref_id in self._active_param_refs:
            return True
        return (
            self._parent.is_active_in_scope(ref_id)
            if self._parent is not None
            else False
        )

    def relative_param_values(self) -> list[tuple[str, str]]:
        """(def-relative ref_id, value) pairs across every scope.

        Keys stay unqualified, so they resolve directly in
        ApplicationIndexer.parameter_refs no matter the module nesting.
        """
        result = list(self.param_ref_id_to_value.items())
        for child in self._children.values():
            result.extend(child.relative_param_values())
        return result

    def module_instances(self) -> list[tuple[str, str, dict[str, ModuleArg]]]:
        result: list[tuple[str, str, dict[str, ModuleArg]]] = []
        for child in self._children.values():
            result.extend(child.module_instances())
        return result

    def layout(self) -> tuple[object, ...]:
        """What this scope and the module scopes below hold, each in its order: the scope's
        ids, its values and texts, its group object instances, its defaults and arguments,
        and what an evaluation leaves (active refs, gates, allocator positions). Two states of
        one program with the same layout evaluate alike."""
        # A copy of a mapping with its keys in their order compares like its items in their
        # order, and is made much faster (a state holds thousands of values).
        return (
            type(self).__name__,
            self._own_layout(),
            dict(self.param_ref_id_to_value),
            tuple(self.param_ref_id_to_value),
            dict(self._known_param_ref_values),
            tuple(self._known_param_ref_values),
            tuple(self._text.items()),
            tuple(self._com_obj_instance_refs.items()),
            tuple(self._param_ref_defaults.items()),
            tuple(self._alloc_positions.items()),
            tuple(self._active_param_refs),
            tuple(self._active_module_keys),
            tuple(self._active_com_object_refs),
            tuple(self._discovered_active_param_refs),
            None if self._gate_param_refs is None else tuple(self._gate_param_refs),
            tuple((key, child.layout()) for key, child in self._children.items()),
        )

    def _own_layout(self) -> tuple[object, ...]:
        """The part of :meth:`layout` of a kind of scope."""
        return ()

    def explore_layout(self, refs: frozenset[str]) -> tuple[object, ...]:
        """What an explore pass from this root state (every branch of every choose evaluated,
        see :class:`~xknxeditor.prod.parser_v2.context.Explorer`) reads to know where it goes:
        per module instance (by its path of instance ids) the values of ``refs`` it reads there
        (the counts of repeats and the sources of the assigns that write them, local ids). Two
        root states of one program with the same explore layout are explored alike: the same
        repeats pass as often, so the same instances are made and the same places found,
        whatever their other values.

        An instance reached last (and its instances) is taken again as it is, with its
        allocators at their start; one set aside comes back with the values it keeps for good
        (and its own instances set aside too). A submodule instance stored at the root is taken
        as it is, with its allocators where they stood, unless the last pass reached its id at
        the root."""
        entries: list[
            tuple[
                tuple[str, ...],
                tuple[tuple[str, str], ...],
                tuple[tuple[str, int], ...],
            ]
        ] = []

        def picked(values: dict[str, str]) -> dict[str, str]:
            if len(values) <= len(refs):
                return {key: value for key, value in values.items() if key in refs}
            return {key: values[key] for key in refs if key in values}

        def visit(
            scope: ParameterState, path: tuple[str, ...], revived: bool, stale: bool
        ) -> None:
            values = picked(scope._known_param_ref_values)
            if not revived:
                values = {**picked(scope.param_ref_id_to_value), **values}
            positions = scope._alloc_positions if stale else {}
            if values or positions:
                # An instance without either is explored as one made anew.
                entries.append(
                    (
                        path,
                        tuple(sorted(values.items())),
                        tuple(sorted(positions.items())),
                    )
                )
            for key, child in scope._children.items():
                visit(child, (*path, key), revived, stale)
            for key, child in scope._dormant_children.items():
                stored = scope is self and "_SM-" in key
                visit(child, (*path, key), not stored, stored)

        visit(self, (), False, False)
        return (
            tuple(key for key in self._active_module_keys if "_SM-" in key),
            tuple(sorted(entries, key=lambda entry: entry[0])),
        )


def layouts_alike(first: tuple[object, ...], second: tuple[object, ...]) -> bool:
    """Whether two root states of one program with the layouts ``first`` and ``second`` (see
    :meth:`ParameterState.layout`), neither evaluated yet, evaluate alike: the same layouts but
    for the order of the module instances at the root, and for instances only one of them has
    that hold nothing but their ids. An evaluation reads no instance it does not reach, and one
    it reaches it makes so when it is not there (an evaluation that reaches it in the other
    state too); the root's instances are looked up by their ids, never in their order."""
    if first[:-1] != second[:-1]:
        return False

    def children(layout: tuple[object, ...]) -> dict[object, object]:
        return dict(cast("tuple[tuple[object, object], ...]", layout[-1]))

    ours, theirs = children(first), children(second)
    for key in ours.keys() | theirs.keys():
        mine, other = ours.get(key), theirs.get(key)
        if mine == other:
            continue
        if mine is not None and other is not None:
            return False
        held = mine if mine is not None else other
        if not _holds_nothing(held):
            return False
    return True


def _holds_nothing(layout: object) -> bool:
    """Whether a module instance's layout (see :meth:`ParameterState.layout`) is that of an
    instance made with its ids alone (as :meth:`GlobalState.from_project` makes one for a
    listed instance without values)."""
    if not isinstance(layout, tuple):
        return False
    parts = cast("tuple[object, ...]", layout)
    if len(parts) < 2 or parts[0] != "ModuleState" or not isinstance(parts[1], tuple):
        return False
    own = cast("tuple[object, ...]", parts[1])
    if len(own) < 2:
        return False
    instance_id, ref_id = own[0], own[1]
    if not isinstance(instance_id, str) or not (
        ref_id is None or isinstance(ref_id, str)
    ):
        return False
    return parts == ModuleState(instance_id, ref_id=ref_id).layout()


class GlobalState(ParameterState):
    """Root parameter state; module children hang beneath it."""

    @classmethod
    def from_project(
        cls,
        parameter_instance_refs: list[ParameterInstanceRef] | None = None,
        module_instances: list[ModuleInstance] | None = None,
        com_object_instance_refs: list[ComObjectInstanceRef] | None = None,
        app_id: str | None = None,
        padded_ref_ids: Mapping[str, str] | None = None,
        parameter_values: Mapping[str, str] | None = None,
    ) -> GlobalState:
        """Rebuild a GlobalState tree from saved project data.

        ``parameter_values`` holds values by ref id as ``parameter_instance_refs`` do (after
        them): a seeding with thousands of values needs no instance ref made for each.

        A module instance id is either qualified with the application id ``app_id`` or relative to
        it (``MD-1_M-1_MI-1``, as a ``.knxproj`` stores it); its state is keyed by the qualified id,
        the key the evaluated Module looks it up by (see :meth:`module_child`).

        ``padded_ref_ids`` maps the unpadded id of each parameter ref the application writes
        with leading zeros to the application's spelling (see
        :attr:`ApplicationIndexer.padded_ref_ids`): a value stored under another spelling of such
        an id is the value of that parameter ref. When both spellings are stored, the value under
        the application's spelling counts."""
        root = cls()

        # Instance id -> (its state, the definition its parameters' local ids start with). A
        # submodule instance's parameters keep their ids below the top-level module definition
        # (``MD-4_SM-1_P-1_R-1``, qualified ``MD-4_M-15_MI-1_SM-1_M-1_MI-1-1-1_SM-1_P-1_R-1``).
        stored: dict[str, tuple[ModuleState, str]] = {}

        def add(instance_id: str, definition: str) -> None:
            key = _qualified(instance_id, app_id)
            submodule = _submodule_definition(instance_id)
            if submodule is not None:
                definition, base = submodule
            else:
                base = definition
            ms = ModuleState(key, ref_id=_qualified(definition, app_id))
            ms._parent = root
            root._children[key] = ms
            stored[instance_id] = (ms, base)

        for mi in module_instances or []:
            if mi.id is None or mi.ref_id is None:
                continue
            add(mi.id, mi.ref_id)
        # A value of a module instance the saved list lacks (created by a later edit) still belongs
        # to that instance, not to the application.
        known = {_qualified(mid, app_id) for mid in stored}
        pairs: Iterable[tuple[str, str | None]] = (
            parameter_values.items()
            if parameter_instance_refs is None and parameter_values is not None
            else [
                *((pir.ref_id, pir.value) for pir in parameter_instance_refs or []),
                *(parameter_values or {}).items(),
            ]
        )
        for ref_id, value in pairs:
            if value is None:
                continue
            match = _instance_key(ref_id, app_id)
            if match is None or match[0] in known:
                continue
            known.add(match[0])
            add(match[1], match[2])
        # The innermost instance a value is of: a submodule instance's id starts with that of
        # its enclosing instance. With many instances, the parts of the value's ref id are
        # looked up instead of every instance being searched for.
        by_length = sorted(stored.items(), key=lambda item: len(item[0]), reverse=True)
        instances = _instance_ids(tuple(mid for mid, _ in by_length))
        bases = {mid: base for mid, (_ms, base) in stored.items()}
        routes = instances.routes
        # The values of each scope (by its instance, "" for the application's), in the order
        # they come: every scope is new, so they are set at once, as one after another.
        scoped: dict[str, dict[str, str]] = {}
        instance_ids: dict[str, str] = {}
        exact: dict[str, set[str]] = {}
        for ref_id, value in pairs:
            if value is None:
                continue
            found = routes.get(ref_id)
            if found is None or (found[0] and bases[found[0]] != found[3]):
                found = instances.route(ref_id, bases)
            owner, instance_id, local, _base = found
            if owner:
                instance_ids[owner] = instance_id
            into = scoped.get(owner)
            if into is None:
                into = scoped[owner] = {}
            if padded_ref_ids:
                own = padded_ref_ids.get(unpadded_id(local))
                if own is not None and own != local:
                    if own in exact.get(owner, ()):
                        continue
                    local = own
                else:
                    exact.setdefault(owner, set()).add(local)
            into[local] = value
        for owner, into in scoped.items():
            if not owner:
                root.set_values(into)
                continue
            ms = stored[owner][0]
            ms.module_instance_id = instance_ids[owner]
            ms.set_values(into)

        for coir in com_object_instance_refs or []:
            root._com_obj_instance_refs[coir.ref_id] = coir

        return root


class ModuleState(ParameterState):
    """One module instance's state, keyed by local (def-relative) ref IDs.

    parameter_instance_refs() qualifies keys by swapping module_instance_id for
    the shared prefix, e.g. M-..._MD-1_P-5_R-5 -> M-..._MD-1_M-100_MI-2_P-5_R-5.
    """

    __slots__ = (
        "_arg_defaults",
        "arguments",
        "earlier",
        "module_instance_id",
        "param_ref_bases",
        "ref_id",
        "repeat_path",
    )

    _SHARED_FIELDS: ClassVar[frozenset[str]] = ParameterState._SHARED_FIELDS | {
        "_arg_defaults",
        "param_ref_bases",
    }

    def __init__(
        self,
        module_instance_id: str,
        arguments: dict[str, ModuleArg] | None = None,
        param_ref_defaults: dict[str, str] | None = None,
        arg_defaults: dict[str, str] | None = None,
        ref_id: str | None = None,
        param_ref_bases: dict[str, str] | None = None,
    ) -> None:
        super().__init__(param_ref_defaults=param_ref_defaults)
        self.module_instance_id = module_instance_id
        self.ref_id: str | None = ref_id
        self.arguments: dict[str, ModuleArg] = arguments or {}
        self._arg_defaults: dict[str, str] = arg_defaults or {}
        # ParameterRef -> the argument whose value is the parameter's value (its Parameter's
        # BaseValue). While the argument has a value, the parameter's own value, stored or
        # default, does not count.
        self.param_ref_bases: dict[str, str] = param_ref_bases or {}
        # The counters of the Repeat and Module elements the instance is nested in, outermost
        # first (see ``RepeatIndex`` of a project's ModuleInstance): set when it is evaluated.
        self.repeat_path: tuple[int, ...] = ()
        # The id and the repeat path as they were before each of several nested Repeats had
        # a counter of its own (the same unless the instance is in such Repeats): the earlier
        # ids of its submodule instances are made of them.
        self.earlier: tuple[str, tuple[int, ...]] = (module_instance_id, ())

    def _instance_key(
        self, module_id: str, repeat_idx: int, repeat_path: tuple[int, ...]
    ) -> tuple[str, tuple[int, ...], tuple[str, tuple[int, ...]]]:
        """A submodule instance is named after its enclosing instance, as a project stores it:
        ``MD-4_M-15_MI-1`` + ``_SM-1_M-1_MI-<counters>``, the counters being those of every
        Repeat and Module it is nested in (``1-1-2``: the first iteration of the enclosing
        instance, its Module, the second iteration of the submodule's Repeat; in two nested
        Repeats one counter for each, ``1-1-2-1``)."""
        at = module_id.rfind("_SM-")
        if at == -1:
            return super()._instance_key(module_id, repeat_idx, repeat_path)
        module = module_id[at + 1 :]
        path = (*self.repeat_path, 1, *repeat_path)
        earlier_id, earlier_outer = self.earlier
        earlier_path = (*earlier_outer, 1, *repeat_path[-1:])
        return (
            f"{self.module_instance_id}_{module}_MI-{_counters(path)}",
            path,
            (f"{earlier_id}_{module}_MI-{_counters(earlier_path)}", earlier_path),
        )

    def _local_base(self) -> str | None:
        """The id the local ids of this instance's parameters and objects start with: its
        definition, or for a submodule instance named after its enclosing instance, the
        top-level module definition (``MD-4`` for ``MD-4_SM-1_P-1_R-1``)."""
        ref_id = self.ref_id
        if ref_id is None:
            return None
        at = ref_id.find("_SM-")
        if at != -1 and "_SM-" in self.module_instance_id.partition("_MI-")[2]:
            return ref_id[:at]
        return ref_id

    def get(self, ref_id: str) -> str | None:
        bases = self.param_ref_bases
        if bases:
            base = bases.get(ref_id)
            if base is not None:
                # As get_arg: a numeric argument with a value is the value.
                arg = self.arguments.get(base)
                if isinstance(arg, ModuleNumericArg) and arg.value is not None:
                    return str(arg.value)
        return ParameterState.get(self, ref_id)

    def evaluation_state(self, *, copy: bool) -> tuple[object, ...]:
        """All an evaluation of a node in this instance reads of the instance itself (see
        EvalMemo; the scope it is in left out): its values and defaults, its gates, the
        parameters it reached in the union discovery, its texts and group object settings,
        its arguments and ids, and what its Assigns apply by. With ``copy`` as it is now, to
        be compared with what it is later (each part compares equal where it is the same)."""
        gate = self._gate_param_refs
        if not copy:
            return (
                self._known_param_ref_values,
                self.param_ref_id_to_value,
                self._param_ref_defaults,
                gate,
                self._discovered_active_param_refs,
                self._text,
                self._com_obj_instance_refs,
                self.arguments,
                self.param_ref_bases,
                self._arg_defaults,
                self.module_instance_id,
                self.ref_id,
                self._assign_seen,
                self._seeded,
            )
        return (
            dict(self._known_param_ref_values),
            dict(self.param_ref_id_to_value),
            self._param_ref_defaults,
            None if gate is None else frozenset(gate),
            frozenset(self._discovered_active_param_refs),
            dict(self._text),
            dict(self._com_obj_instance_refs),
            dict(self.arguments),
            dict(self.param_ref_bases),
            dict(self._arg_defaults),
            self.module_instance_id,
            self.ref_id,
            dict(self._assign_seen),
            self._seeded,
        )

    def get_arg_defaults(self) -> dict[str, str]:
        return self._arg_defaults

    def set_arg_defaults(self, arg_defaults: dict[str, str]) -> None:
        self._arg_defaults = arg_defaults

    def get_arg(self, ref_id: str) -> ModuleNumericArg | None:
        arg = self.arguments.get(ref_id)
        return arg if isinstance(arg, ModuleNumericArg) else None

    def _own_layout(self) -> tuple[object, ...]:
        return (
            self.module_instance_id,
            self.ref_id,
            tuple(self.arguments.items()),
            tuple(self._arg_defaults.items()),
            tuple(self.param_ref_bases.items()),
        )

    def as_module_instance(self) -> tuple[str, str, dict[str, ModuleArg]]:
        instance_id = self.module_instance_id
        ref_id = (
            self.ref_id if self.ref_id is not None else instance_id.rsplit("_MI-", 1)[0]
        )
        args = {k[k.find("_MD-") + 1 :]: v for k, v in self.arguments.items()}
        return instance_id, ref_id, args

    def qualify(self, ref_id: str) -> str:
        return self._qualify(ref_id)

    def scope_ids(self) -> tuple[object, ...]:
        return (self.module_instance_id, self.ref_id, self.scopes())

    def find_scope_for_qualified(
        self, ref_id: str
    ) -> tuple[ParameterState, str] | None:
        # A submodule instance's ids start with its parent instance's
        # (``..._MD-7_M-30_MI-1_SM-1_M-1_MI-1-1_SM-1_P-1_R-1`` inside ``..._MD-7_M-30_MI-1``):
        # the innermost scope is looked for first.
        for child in self._children.values():
            result = child.find_scope_for_qualified(ref_id)
            if result is not None:
                return result
        return self.own_scope_for_qualified(ref_id)

    def own_scope_for_qualified(self, ref_id: str) -> tuple[ParameterState, str] | None:
        """:meth:`find_scope_for_qualified` of this instance itself, the instances in it left
        out."""
        mid = self.module_instance_id
        if not ref_id.startswith(mid + "_"):
            return None
        suffix = ref_id[len(mid) :]
        base = self._local_base()
        if base is None:
            return None
        return (self, base + suffix)

    def _qualify(self, ref_id: str) -> str:
        base = self._local_base()
        if base is not None and ref_id.startswith(base + "_"):
            return self.module_instance_id + ref_id[len(base) :]
        return _qualified_in(self.module_instance_id, ref_id)

    def active_param_refs(self) -> set[str]:
        # Each qualified as by _qualify, looked up in what the instances with the same id and
        # base qualified before (a search asks for the active refs of thousands of states,
        # each with hundreds of instances).
        result = set(
            map(
                _qualifying(self.module_instance_id, self._local_base()).__getitem__,
                self._active_param_refs,
            )
        )
        for child in self._children.values():
            result.update(child.active_param_refs())
        return result

    def active_com_object_refs(self) -> set[str]:
        result = {self.qualify(ref) for ref in self._active_com_object_refs}
        for child in self._children.values():
            result.update(child.active_com_object_refs())
        return result

    def parameter_instance_refs(self) -> dict[str, str]:
        result = {self._qualify(k): v for k, v in self.param_ref_id_to_value.items()}
        for child in self._children.values():
            result.update(child.parameter_instance_refs())
        return result

    def module_instances(self) -> list[tuple[str, str, dict[str, ModuleArg]]]:
        result: list[tuple[str, str, dict[str, ModuleArg]]] = [
            self.as_module_instance()
        ]
        for child in self._children.values():
            result.extend(child.module_instances())
        return result


# An Assign of an evaluation taken again (see ParameterState.redo_assigns): its key (the id of
# its element), target, source and fixed value, and the value its source had when it read it.
AssignDone = tuple[int, str, str | None, str | None, str | None]


class _Qualified(dict[str, str]):
    """The local ids of a module definition qualified with a module instance (as
    :meth:`ModuleState._qualify` does): each qualified when first asked for."""

    __slots__ = ("_base", "_instance")

    def __init__(self, instance: str, base: str | None) -> None:
        super().__init__()
        self._instance = instance
        self._base = base

    def __missing__(self, ref_id: str) -> str:
        base, instance = self._base, self._instance
        if base is not None and ref_id.startswith(base + "_"):
            qualified = instance + ref_id[len(base) :]
        else:
            qualified = _qualified_in(instance, ref_id)
        self[ref_id] = qualified
        return qualified


# The qualified ids of the module instances by instance id and base (see _qualifying).
_QUALIFIED: dict[tuple[str, str | None], _Qualified] = {}


def _qualifying(instance: str, base: str | None) -> _Qualified:
    """The local ids qualified with the module instance ``instance`` whose local ids start
    with ``base`` (see ModuleState._local_base), of the last several hundred instances."""
    table = _QUALIFIED.get((instance, base))
    if table is None:
        if len(_QUALIFIED) >= 512:
            _QUALIFIED.clear()
        table = _QUALIFIED[instance, base] = _Qualified(instance, base)
    return table


__all__ = [
    "GlobalState",
    "ModuleState",
    "compute_arg_defaults",
    "compute_param_ref_defaults",
]
