from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import chain, repeat
from typing import TYPE_CHECKING, Protocol, cast

from xknxeditor.namespaces.intermediate import ModuleArg
from xknxeditor.namespaces.intermediate.com_object_instance_ref_t import (
    ComObjectInstanceRef,
)

if TYPE_CHECKING:
    from .application_indexer import ApplicationIndexer
    from .state import AssignDone, ModuleState, ParameterState
    from .ui import UiNode
    from .ui.parameter import UiParameter


@dataclass(frozen=True, slots=True)
class Gate:
    """A condition on the way to a part of the parameter tree: the (instance-qualified) parameter
    ``param`` has to take a value that satisfies the ``when`` test, or, for a default branch
    (``when`` is None), none of the ``unless`` tests. With ``needs_active`` (a choose) the
    parameter itself has to be shown or assigned too, or its choose selects nothing; a repeat
    count does not."""

    param: str
    when: str | None
    unless: tuple[str, ...] = ()
    needs_active: bool = True


@dataclass(frozen=True, slots=True)
class Placement:
    """One place of a parameter in the tree, with the gates leading to it and the headings of the
    tabs and blocks around it (outermost first). ``hidden_section`` is set when a block on the way
    is never shown (Access None)."""

    parameter: UiParameter
    gates: tuple[Gate, ...]
    sections: tuple[str, ...]
    hidden_section: bool = False


class Explorer:
    """Records every parameter placement of a tree evaluated in explore mode: each choose
    evaluates all its branches and each repeat at least one pass, whatever the current values,
    pushing the condition of the branch it is in (see :class:`Gate`). ``check`` is called
    every ``CHECK_EVERY`` branches and placements: an exception it raises ends the pass (the
    pass of a large application takes long)."""

    __slots__ = ("_check", "_gates", "_hidden", "_sections", "_steps", "placements")

    CHECK_EVERY = 256

    def __init__(self, check: Callable[[], None] | None = None) -> None:
        self._gates: list[Gate] = []
        self._sections: list[str] = []
        self._hidden = 0
        self._check = check
        self._steps = 0
        self.placements: list[Placement] = []

    def _step(self) -> None:
        if self._check is not None:
            self._steps += 1
            if self._steps % self.CHECK_EVERY == 0:
                self._check()

    def push_gate(self, gate: Gate) -> None:
        self._step()
        self._gates.append(gate)

    def pop_gate(self) -> None:
        self._gates.pop()

    def enter_section(self, heading: str, *, hidden: bool = False) -> None:
        self._sections.append(heading)
        self._hidden += hidden

    def leave_section(self, *, hidden: bool = False) -> None:
        self._sections.pop()
        self._hidden -= hidden

    def record(self, parameter: UiParameter) -> None:
        self._step()
        self.placements.append(
            Placement(
                parameter,
                tuple(self._gates),
                tuple(s for s in self._sections if s),
                self._hidden > 0,
            )
        )


@dataclass(slots=True)
class ObjectTreeNode:
    """A node of a device's group object tree: a channel or a parameter block shown in the group
    object tree (``kind`` "Channel" or "Folder", ``ref_id`` its instance-qualified id), with its
    group objects (instance-qualified ComObjectRef ids) and its nodes, both in document order.
    ``text`` is the evaluated heading. The tree's root has neither kind nor id."""

    kind: str
    ref_id: str
    objects: list[str]
    nodes: list[ObjectTreeNode]
    text: str = ""


class ObjectTreeCapture:
    """Records a device's group object tree while its parameters are evaluated, as the KNX tool
    builds a device's ``GroupObjectTree``: each active channel is a node (also without objects),
    each active parameter block shown in the group object tree a folder (dropped when it stays
    empty), and each active group object belongs to the nearest of these, else to the tree
    itself, once, in document order."""

    __slots__ = ("_stack", "root")

    def __init__(self) -> None:
        self.root = ObjectTreeNode("", "", [], [])
        self._stack = [self.root]

    def enter(self, kind: str, ref_id: str) -> ObjectTreeNode:
        node = ObjectTreeNode(kind, ref_id, [], [])
        self._stack[-1].nodes.append(node)
        self._stack.append(node)
        return node

    def leave(self) -> None:
        node = self._stack.pop()
        if node.kind == "Folder" and not node.objects and not node.nodes:
            self._stack[-1].nodes.remove(node)

    def record(self, ref_id: str) -> None:
        objects = self._stack[-1].objects
        if ref_id not in objects:
            objects.append(ref_id)


class EvalCapture:
    """Records, per emitted com-object, the gating parameters on its emission path (its "gate
    chain", the outermost first) during a full tree eval.

    Choose/Repeat nodes ``push`` their gating parameter while evaluating their selected branch and
    ``pop`` after; a com-object leaf calls ``record_object`` to snapshot the current gate chain. An
    object is parameter-driven "active" iff some emission has every gate on its chain driven by an
    active parameter (chain-AND); an ungated object has an empty chain and is always active.

    ``tracked=None`` records every object; a str/iterable restricts recording to emissions whose gate
    chain contains one of those parameters (used to find exactly what a single parameter controls)."""

    __slots__ = ("_stack", "_tracked", "chains")

    def __init__(self, tracked: str | Iterable[str] | None = None) -> None:
        if tracked is None:
            self._tracked: frozenset[str] | None = None
        elif isinstance(tracked, str):
            self._tracked = frozenset({tracked})
        else:
            self._tracked = frozenset(tracked)
        self._stack: list[str] = []
        self.chains: dict[str, list[tuple[str, ...]]] = {}

    def push(self, param_ref_id: str) -> None:
        self._stack.append(param_ref_id)

    def pop(self) -> None:
        self._stack.pop()

    def record_object(self, ref_id: str) -> None:
        chain = tuple(self._stack)
        if self._tracked is None or not self._tracked.isdisjoint(chain):
            self.chains.setdefault(ref_id, []).append(chain)

    def controlled_ref_ids(self) -> set[str]:
        """The com-object ref-ids recorded (for a ``tracked`` capture: those the tracked parameter(s)
        gate)."""
        return set(self.chains)

    def active_ref_ids(self, active_params: frozenset[str] | set[str]) -> set[str]:
        """Ref-ids with at least one emission whose entire gate chain is active (chain-AND)."""
        active = frozenset(active_params)
        return {
            ref
            for ref, chains in self.chains.items()
            if any(active.issuperset(chain) for chain in chains)
        }


class _TextArgs(Mapping[str, str]):
    """The module arguments of a scope, plus parameter-ref values by unique number (looked up
    only when a text asks for one). ``{{0}}`` is not a number here: it is the text parameter."""

    __slots__ = ("_args", "_ctx")

    def __init__(self, ctx: EvalContext) -> None:
        self._ctx = ctx
        self._args = ctx.get_arg_defaults()

    def __getitem__(self, key: str) -> str:
        value = self.lookup(key)
        tape = self._ctx._tape  # pyright: ignore[reportPrivateUsage]
        if tape is not None:
            tape.append(("x", key, value))
        if value is None:
            raise KeyError(key)
        return value

    def lookup(
        self, key: str, read: Callable[[str], str | None] | None = None
    ) -> str | None:
        """What ``key`` stands for, None for nothing; read without recording it (a value
        with ``read``, where given)."""
        if key in self._args:
            return self._args[key]
        if self.reads_value(key):
            ctx = self._ctx
            ref = ctx.ref_by_number(int(key))
            if ref is not None:
                return ctx.value_or_default(ref, record=False, read=read) or ""
        return None

    @staticmethod
    def reads_value(key: str) -> bool:
        """Whether ``key`` may stand for a value (by its unique number, see :meth:`lookup`):
        what another key stands for depends on the module arguments alone."""
        return key.isdigit() and int(key) != 0

    def __iter__(self) -> Iterator[str]:
        return iter(self._args)

    def __len__(self) -> int:
        return len(self._args)


# The gate decisions a pass made (see :meth:`EvalContext.is_gate_active`): for each Choose
# evaluated, its scope, its parameter and whether it could select a branch.
GateChecks = list[tuple["ParameterState", str, bool]]

# What an evaluation read and did, in order (see :class:`EvalMemo`): ``(kind, key, result)``.
# Reads: "g" a value, "a" whether a Choose may select (a gate decision, recorded as one too),
# "d" whether a union member was reached in the discovery, "t" a text, "o" an instance's
# group object settings, "v" a module argument, "q" / "l" a qualified id, "x" a text
# argument (None: none). Writes: "p" / "c" a parameter / group object marked active, "u" a
# Choose on a union member reached (with its siblings), "h" a node handed out (the node), "s"
# a text set (a Rename of a block), "A" an Assign that applied (the node, see _Redone).
Event = tuple[str, object, object]


class _Redone(Protocol):
    """An Assign node (see :class:`~xknxeditor.prod.parser_v2.nodes.assign.AssignNode`): what
    it writes depends on what earlier evaluations left, so an evaluation taken from the memo
    does it again."""

    @property
    def target(self) -> str: ...

    @property
    def source(self) -> str | None: ...

    @property
    def spec(self) -> tuple[int, str, str | None, str | None]: ...

    def redo(self, scope: ParameterState) -> None: ...

    def written(
        self, scope: ParameterState, get: Callable[[str], str | None]
    ) -> str | None: ...


_READS = frozenset("dxtqlov")

# A recording with at most this many reads is read again rather than told unchanged from
# what changed (see EvalMemo.unchanged).
_READ_AGAIN = 8

_NONE: frozenset[object] = frozenset()


class Recording:
    """What an evaluation of a node read and did (its :data:`Event` s), grouped to check and to
    do again (see :meth:`EvalContext.replay`): none of it depends on the order (the reads give
    the same in any order, the marks are sets, the gate decisions and union chooses are only
    asked whether any or all are so). Gives the UiNodes ``output``.

    The Assigns that applied are done again in their order (``assigns``). Only a recording
    that reads no value an Assign of it wrote before, nor a text argument (a value by unique
    number) after one, is ``replayable``: its reads give at its start what they gave, as
    checked, and its Assigns write what they write now."""

    __slots__ = (
        "all_reads",
        "assigns",
        "checked_by_change",
        "count",
        "discovered_keys",
        "events",
        "gate_keys",
        "gate_parts",
        "gates",
        "handed",
        "handed_ids",
        "object_events",
        "object_reads",
        "object_set",
        "objects",
        "output",
        "parameter_set",
        "parameters",
        "reads",
        "replayable",
        "suppress",
        "text_arg_keys",
        "text_events",
        "text_keys",
        "texts",
        "unions",
        "valid_in",
        "value_keys",
        "values",
    )

    def __init__(
        self,
        suppress: bool,
        events: tuple[Event | Recording, ...],
        output: tuple[UiNode, ...],
    ) -> None:
        self.suppress = suppress
        self.events = events
        self.output = output
        values: list[tuple[object, object]] = []
        gates: list[tuple[object, object]] = []
        # The reads but the texts and group object settings, the texts, and those (which
        # do not hash).
        reads: list[Event] = []
        text_reads: list[Event] = []
        object_reads: list[Event] = []
        texts: list[tuple[object, object]] = []
        handed: list[object] = []
        parameters: list[object] = []
        objects: list[object] = []
        unions: list[tuple[object, object]] = []
        assigns: list[_Redone] = []
        replayable = True
        # The targets of the Assigns so far (see replayable).
        targets: set[str] = set()
        # A text read after the evaluation set it (a block its Rename retitles) gives what
        # was set: nothing to check.
        written: set[object] = set()
        # The reads as the events of the evaluation and those inside it count them.
        count = 0
        for event in events:
            if isinstance(event, Recording):
                # An evaluation inside this one recorded or done again: what it recorded.
                count += event.count
                if targets and replayable:
                    replayable = not any(
                        key in targets for key, _ in event.values
                    ) and not any(kind == "x" for kind, _, _ in event.reads)
                if event.assigns:
                    assigns.extend(event.assigns)
                    targets.update(assign.target for assign in event.assigns)
                    replayable = replayable and event.replayable
                values.extend(event.values)
                gates.extend(event.gates)
                reads.extend(event.reads)
                object_reads.extend(event.object_events)
                if written:
                    for read in event.text_events:
                        if read[1] in written:
                            count -= 1
                        else:
                            text_reads.append(read)
                else:
                    text_reads.extend(event.text_events)
                if event.texts:
                    texts.extend(event.texts)
                    written.update(key for key, _text in event.texts)
                handed.extend(event.handed)
                parameters.extend(event.parameters)
                objects.extend(event.objects)
                unions.extend(event.unions)
                continue
            kind, key, result = event
            # The kinds by how often they come.
            if kind == "g":
                count += 1
                values.append((key, result))
                if targets and key in targets:
                    replayable = False
            elif kind == "p":
                parameters.append(key)
            elif kind == "a":
                count += 1
                gates.append((key, result))
            elif kind == "h":
                handed.append(key)
            elif kind in _READS:
                if kind == "t":
                    if key in written:
                        continue
                    text_reads.append(event)
                elif kind == "o":
                    object_reads.append(event)
                else:
                    if kind == "x" and targets:
                        replayable = False
                    reads.append(event)
                count += 1
            elif kind == "u":
                unions.append((key, result))
            elif kind == "c":
                objects.append(key)
            elif kind == "s":
                written.add(key)
                texts.append((key, result))
            elif kind == "A":
                assigns.append(key)  # type: ignore[arg-type]
                targets.add(key.target)  # type: ignore[attr-defined]
        # The same read twice gives the same: each value, gate decision and read once (in
        # the order first read), but the texts (a text set later in an evaluation around
        # this one leaves out those read after it) and the group object settings.
        self.values = tuple(dict.fromkeys(values))
        self.gates = tuple(dict.fromkeys(gates))
        # The same as their parameters and decisions (to note them in one call).
        self.gate_parts: tuple[tuple[object, ...], tuple[object, ...]] = (
            tuple(key for key, _ in self.gates),
            tuple(active for _, active in self.gates),
        )
        self.reads = tuple(dict.fromkeys(reads))
        self.text_events = tuple(text_reads)
        self.object_events = tuple(object_reads)
        self.all_reads = self.reads + self.text_events + self.object_events
        # How many reads its events make (each value, gate decision and read).
        self.count = count
        # In their order: of two texts set for the same, the last one stays.
        self.texts = tuple(texts)
        self.handed = tuple(handed)
        self.handed_ids = frozenset(map(id, handed))
        # Each marked once (in the order first marked).
        self.parameters = tuple(dict.fromkeys(parameters))
        self.parameter_set = frozenset(self.parameters)
        self.objects = tuple(objects)
        self.object_set = frozenset(objects)
        self.unions = tuple(unions)
        self.assigns = tuple(assigns)
        self.replayable = replayable
        # Per kind of pass (see _Pass.slot), the pass in which each read gave what it gave
        # here last.
        self.valid_in: dict[tuple[bool, bool], int] = {}
        # Whether it is worth telling that the reads give the same without reading again
        # (see EvalMemo.unchanged): reading a few again takes less.
        self.checked_by_change = count > _READ_AGAIN
        # What the reads depend on, to tell so: the values, the gate decisions, the parameters
        # reached in the discovery and the texts read; whether it reads group object
        # settings, and the text arguments read (values by unique number, see
        # EvalMemo.unchanged).
        if self.checked_by_change:
            self.value_keys = frozenset(dict(self.values))
            self.gate_keys = frozenset(dict(self.gates))
            self.discovered_keys = frozenset(
                key for kind, key, _ in self.reads if kind == "d"
            )
            self.text_keys = frozenset(key for _kind, key, _ in text_reads)
            self.object_reads = bool(object_reads)
            self.text_arg_keys = frozenset(
                key for kind, key, _ in self.reads if kind == "x"
            )
        else:
            self.value_keys = self.gate_keys = _NONE
            self.discovered_keys = self.text_keys = self.text_arg_keys = _NONE
            self.object_reads = False


def _flat(events: Iterable[Event | Recording]) -> Iterator[Event]:
    """The events of an evaluation in their order, those of the evaluations inside it in
    their place."""
    for event in events:
        if isinstance(event, Recording):
            yield from _flat(event.events)
        else:
            yield event


def _told(steps: list[Event | _Redone]) -> tuple[Event | _Redone, ...]:
    """Of the ``steps`` of an :class:`_InOrder` the reads and the Assigns whose writes a read
    after them may give: those whose target such a read reads or whose target is the source
    of such an Assign after them, and all of them before a text argument (it may read any
    value by its unique number)."""
    told: list[Event | _Redone] = []
    needed: set[object] = set()
    every = False
    for step in reversed(steps):
        if isinstance(step, tuple):
            kind, key, _result = step
            if kind == "x":
                every = True
            else:
                needed.add(key)
            told.append(step)
        elif every or step.target in needed:
            told.append(step)
            if step.source is not None:
                needed.add(step.source)
    told.reverse()
    return tuple(told)


class _InOrder:
    """A recording of a node with Assigns in a module instance (see Recording), checked in its
    order: a value read after an Assign of it may have written it gives what that Assign
    writes now, so a recording that is not ``replayable`` is taken again too where it reads
    the same. Its other reads give at its start what they gave (the recording's gate
    decisions, ``values`` and ``reads``: a text read after the evaluation set it gives what
    was set, see Recording); then each of its Assigns in their order is told what it would
    write now (see AssignNode.written), and each read after the first of them of a value
    one of them wrote before it in the evaluation, and each text argument read after the
    first of them (it may stand for such a value, see _TextArgs), gives what it gave
    (``steps``: the Assigns and those reads, as ``(kind, key, result)``). Each read giving
    what it gave, the evaluation would do what it did: the recording is done again (see
    EvalContext.replay).

    That each read gives what it gave is told without reading again (see :meth:`unchanged`)
    where the instance holds all it held when an evaluation it read the same in started
    (``states``, the last ``STATES`` of them, see ModuleState.evaluation_state) and the reads
    of the application's scope (``outer``: the values, gate decisions and parameters reached
    in the union discovery the instance had none of in such a state, and whether it read the
    application's group object settings) give what they gave in the pass before of the same
    kind (``valid``: the last pass it was taken in)."""

    __slots__ = (
        "assigns",
        "numbers",
        "outer",
        "outer_discovered",
        "outer_gates",
        "outer_objects",
        "reads",
        "recording",
        "states",
        "steps",
        "valid",
        "values",
    )

    # An instance seeded with its values and without them (as a search seeds a UI twice)
    # reads the same from other states.
    STATES = 3

    def __init__(
        self,
        recording: Recording,
        values: tuple[tuple[object, object], ...],
        reads: tuple[Event, ...],
        steps: tuple[Event | _Redone, ...],
        numbers: frozenset[str],
        assigns: tuple[AssignDone, ...],
    ) -> None:
        self.recording = recording
        self.values = values
        self.reads = reads
        self.steps = steps
        # The recording's Assigns, each with the value of its source it read (see
        # ParameterState.redo_assigns): what they read again where each read gives what it
        # gave.
        self.assigns = assigns
        # The text arguments it reads that may stand for a value by its unique number (see
        # _TextArgs).
        self.numbers = numbers
        self.states: list[tuple[object, ...]] = []
        self.outer: frozenset[object] = _NONE
        self.outer_gates: frozenset[object] = _NONE
        self.outer_discovered: frozenset[object] = _NONE
        self.outer_objects = False
        self.valid: int | None = None

    @staticmethod
    def of(
        recording: Recording, state: tuple[object, ...] | None, ctx: EvalContext
    ) -> _InOrder:
        """``recording`` checked in its order; ``state``: what the instance held when its
        evaluation in ``ctx`` started (see ModuleState.evaluation_state, copied), where
        known."""
        targets: set[object] = set()
        texts: set[object] = set()
        values: list[tuple[object, object]] = []
        reads: list[Event] = []
        steps: list[Event | _Redone] = []
        numbers: set[str] = set()
        # The value each read last (an Assign reads its source right before it applies).
        last: dict[object, object] = {}
        assigns: list[AssignDone] = []
        for event in _flat(recording.events):
            kind, key, result = event
            if kind == "x" and _TextArgs.reads_value(key):  # type: ignore[arg-type]
                numbers.add(key)  # type: ignore[arg-type]
            if kind == "g":
                last[key] = result
                if key in targets:
                    steps.append(event)
                else:
                    values.append((key, result))
            elif kind == "A":
                assign: _Redone = key  # type: ignore[assignment]
                steps.append(assign)
                targets.add(assign.target)
                number, target, source, fixed = assign.spec
                read = (
                    cast("str | None", last.get(source))
                    if fixed is None and source is not None
                    else None
                )
                assigns.append((number, target, source, fixed, read))
            elif kind == "x" and targets and _TextArgs.reads_value(key):  # type: ignore[arg-type]
                steps.append(event)
            elif kind == "s":
                texts.add(key)
            elif kind in _READS and not (kind == "t" and key in texts):
                reads.append(event)
        in_order = _InOrder(
            recording,
            tuple(dict.fromkeys(values)),
            tuple(reads),
            _told(steps),
            frozenset(numbers),
            tuple(assigns),
        )
        if state is not None:
            in_order.read_from(state, ctx)
        return in_order

    def read_from(self, state: tuple[object, ...], ctx: EvalContext) -> None:
        """Each read of the recording gives what it gave in ``ctx`` with the instance holding
        ``state`` (see ModuleState.evaluation_state, copied) and the application's scope as
        it is now: told so without reading again from then on (see :meth:`unchanged`)."""
        known = cast("dict[object, object]", state[0])
        own = cast("dict[object, object]", state[1])
        gate = cast("frozenset[object] | None", state[3])
        discovered = cast("frozenset[object]", state[4])
        objects = cast("dict[object, object]", state[6])
        # A value the instance holds none of is the application's (else its default), also
        # one read after an Assign that wrote none.
        outer = {
            key
            for key in (
                *(key for key, _ in self.values),
                *(step[1] for step in self.steps if isinstance(step, tuple)),
                # The values the text arguments may stand for.
                *(ctx.ref_by_number(int(key)) for key in self.numbers),
            )
            if known.get(key) is None and own.get(key) is None
        }
        self.outer = self.outer.union(outer)
        if gate is not None:
            self.outer_gates = self.outer_gates.union(
                key for key, _ in self.recording.gates if key not in gate
            )
        self.outer_discovered = self.outer_discovered.union(
            frozenset(key for kind, key, _ in self.reads if kind == "d").difference(
                discovered
            )
        )
        self.outer_objects = self.outer_objects or any(
            kind == "o" and objects.get(key) is None for kind, key, _ in self.reads
        )
        self.states.insert(0, state)
        del self.states[self.STATES :]

    def unchanged(self, ctx: EvalContext) -> bool:
        """Whether each read of the recording gives in ``ctx`` what it gave, told without
        reading again (see above): the instance holds what it held in one of the states it
        read the same in, the recording was taken in the pass before of this kind, and
        nothing it reads of the application's scope differs from that pass at the start of
        this one, was written in that pass or so far in this one (as EvalMemo.unchanged
        tells it)."""
        current = ctx._root_pass  # pyright: ignore[reportPrivateUsage]
        if (
            not self.states
            or current is None
            or current.previous is None
            or self.valid != current.previous
            or (self.outer_objects and not current.objects_same)
        ):
            return False
        # A module instance's scope (only such a one has an instance id).
        scope = cast("ModuleState", ctx._scope)  # pyright: ignore[reportPrivateUsage]
        parent = scope._parent  # pyright: ignore[reportPrivateUsage]
        if (
            parent is None
            or not parent.is_root()
            or scope.evaluation_state(copy=False) not in self.states
        ):
            return False
        outer = self.outer
        if not outer.isdisjoint(current.changed):
            return False
        written, _texts = parent.pass_written()
        if written and not outer.isdisjoint(written):
            return False
        if self.outer_gates and not self.outer_gates.isdisjoint(current.gates_changed):
            return False
        return not self.outer_discovered or self.outer_discovered.isdisjoint(
            current.discovered_changed
        )

    def reads_same(self, ctx: EvalContext) -> bool:
        """Whether each read of the recording gives in ``ctx`` what it gave (see above)."""
        if not ctx.reads_same(self.recording, self.values, self.reads):
            return False
        scope = ctx._scope  # pyright: ignore[reportPrivateUsage]
        get = scope.get
        bases: Mapping[str, str] | None = getattr(scope, "param_ref_bases", None)
        written: dict[object, str] = {}
        args: _TextArgs | None = None

        def read(ref_id: str) -> str | None:
            return written[ref_id] if ref_id in written else get(ref_id)

        for step in self.steps:
            if isinstance(step, tuple):
                kind, key, result = step
                if kind == "g":
                    if (written[key] if key in written else get(key)) != result:  # type: ignore[arg-type]
                        return False
                    continue
                if args is None:
                    args = _TextArgs(ctx)
                if args.lookup(key, read) != result:  # type: ignore[arg-type]
                    return False
                continue
            target = step.target
            if bases and target in bases:
                # Its value may be a module argument's, whatever is written.
                return False
            value = step.written(scope, read)
            if value is not None:
                written[target] = value
        return True


class _Pass:
    """A pass over the application's scope evaluated with an :class:`EvalMemo`: what its reads
    can depend on when it starts (the values, the gates, the parameters reached in the union
    discovery, the texts and the group object settings), and once it ends what it wrote.
    Compared with the pass before of the same kind (``slot``: with union suppression, and
    whether Chooses are gated), it tells what may read otherwise than there (see
    :meth:`EvalMemo.unchanged`)."""

    __slots__ = (
        "changed",
        "clean",
        "defaults",
        "discovered",
        "discovered_changed",
        "gate",
        "gates_changed",
        "known",
        "number",
        "objects",
        "objects_same",
        "previous",
        "slot",
        "text",
        "texts_changed",
        "texts_written",
        "values",
        "written",
    )

    def __init__(self, number: int, scope: ParameterState, suppress: bool) -> None:
        known, values, defaults, gate, discovered, text, objects = scope.pass_start()
        self.number = number
        self.known = known
        self.values = values
        self.defaults = defaults
        self.gate = gate
        self.discovered = discovered
        self.text = text
        self.objects = objects
        self.slot = (suppress, gate is None)
        # Whether no other pass ran while this one did (a UI evaluated inside the evaluation
        # of another): only such a pass is compared with.
        self.clean = True
        # Of the pass before of the same kind: its number (None: none to compare with),
        # then the values written in either or that differ at the start, the gates, the
        # parameters reached in the discovery and the texts that differ, and whether the
        # group object settings are the same.
        self.previous: int | None = None
        self.changed: frozenset[object] = frozenset()
        self.gates_changed: frozenset[object] = frozenset()
        self.discovered_changed: frozenset[object] = frozenset()
        self.texts_changed: frozenset[object] = frozenset()
        self.objects_same = False
        self.written: frozenset[str] = frozenset()
        self.texts_written: frozenset[str] = frozenset()

    def compare(self, before: _Pass) -> None:
        """Take what may read otherwise than in ``before``, a clean pass of the same kind."""
        if self.defaults is not before.defaults and self.defaults != before.defaults:
            return
        self.changed = frozenset(
            {key for key, _ in self.known.items() ^ before.known.items()}
            | {key for key, _ in self.values.items() ^ before.values.items()}
            | before.written
        )
        if self.gate is not None and before.gate is not None:
            self.gates_changed = frozenset(self.gate ^ before.gate)
        self.discovered_changed = frozenset(self.discovered ^ before.discovered)
        self.texts_changed = frozenset(
            {key for key, _ in self.text.items() ^ before.text.items()}
            | before.texts_written
        )
        self.objects_same = self.objects == before.objects
        self.previous = before.number


class EvalMemo:
    """What the nodes that change nothing but the active marks (a Choose, block or tab holding
    parameters, group objects, separators, blocks and Chooses only, see
    :attr:`~xknxeditor.prod.parser_v2.nodes.base.DynamicNode.pure`) gave in earlier
    evaluations, with all they read and did on the way (see :data:`Event`): an evaluation in
    which each read gives the same gets the same, and does the same. Kept by whoever
    evaluates many alike states (a search of a device's settings), for the last ``ENTRIES``
    evaluations of each node; only used in the thread that made it.

    That each read gives the same is told without reading again where it gave the same in the
    pass before of the same kind and nothing it reads differs from then (see
    :meth:`unchanged`): a search evaluates thousands of states that differ in a few values."""

    __slots__ = (
        "_count",
        "_entries",
        "_in_order",
        "_in_order_nodes",
        "_last",
        "_no_record",
        "_open",
        "_parts",
        "_parts_taken",
        "_unreplayable",
        "thread",
    )

    # A node of a channel a search tries values in takes turns between a few states (its
    # selector's values, with and without gates): fewer are evaluated again and again.
    ENTRIES = 4
    # The recordings of a node that were not replayable after which it is evaluated without
    # recording (a block that reads what its Assigns wrote in most states).
    UNREPLAYABLE = 3

    def __init__(self) -> None:
        # By node and module instance (empty for the application's scope): a module
        # definition's nodes are evaluated once for each of its instances.
        self._entries: dict[tuple[int, str], tuple[object, list[Recording]]] = {}
        # Of each node of a module definition whose evaluation in an instance did Assigns,
        # the last ``ENTRIES`` evaluations in each instance and kind of pass (with union
        # suppression, and whether the instance's Chooses are gated), checked in their order
        # (see _InOrder): an instance the values of a search do not change reads the same
        # pass after pass. By node and instance as the entries, and the kind; and the nodes
        # that have them.
        self._in_order: dict[
            tuple[int, str, bool, bool], tuple[object, list[_InOrder]]
        ] = {}
        self._in_order_nodes: dict[int, object] = {}
        # Of each block whose children are taken in parts (see eval_children), by the block
        # and kind of pass, their evaluations; how many times children were taken in parts
        # (an evaluation around them reads more than its tape holds then), and the nodes such
        # an evaluation was of (evaluated without the memo from then on).
        self._parts: dict[tuple[int, tuple[bool, bool]], _Parts] = {}
        self._parts_taken = 0
        self._no_record: dict[int, object] = {}
        # How many evaluations of each node (by the same key as the entries) were recorded
        # without being replayable (see Recording): one that is so again and again is
        # evaluated without recording from then on (see UNREPLAYABLE).
        self._unreplayable: dict[tuple[int, str], tuple[object, int]] = {}
        # The thread it is used in (a UI evaluated with it may be evaluated in another).
        self.thread = threading.get_ident()
        self._count = 0
        # The passes running now, and the last clean pass that ended of each kind.
        self._open: list[_Pass] = []
        self._last: dict[tuple[bool, bool], _Pass] = {}

    def begin_pass(self, scope: ParameterState, suppress: bool) -> _Pass:
        """A pass over the application's scope ``scope`` starts (``suppress``: with union
        suppression); to be ended with :meth:`end_pass`."""
        self._count += 1
        current = _Pass(self._count, scope, suppress)
        if self._open:
            for running in self._open:
                running.clean = False
            current.clean = False
        else:
            before = self._last.get(current.slot)
            if before is not None:
                current.compare(before)
        self._open.append(current)
        return current

    def end_pass(self, current: _Pass, scope: ParameterState) -> None:
        """The pass ``current`` over ``scope`` ended: what it wrote is kept with it, and a clean
        one is the pass the next of its kind is compared with."""
        if current in self._open:
            self._open.remove(current)
        current.written, current.texts_written = scope.pass_writes()
        if current.clean:
            self._last[current.slot] = current

    @staticmethod
    def unchanged(recording: Recording, ctx: EvalContext) -> bool:
        """Whether each read of ``recording`` gives what it gave, told without reading again:
        it gave that in the pass before of this kind, and nothing it reads differs from that
        pass at the start of this one, was written in that pass or so far in this one. A text
        argument by unique number reads the value of the parameter-ref with that number (in
        a scope without module arguments, where the number alone tells which)."""
        current = ctx._pass  # pyright: ignore[reportPrivateUsage]
        if (
            current is None
            or current.previous is None
            or recording.valid_in.get(current.slot) != current.previous
            or (recording.object_reads and not current.objects_same)
        ):
            return False
        keys = recording.value_keys
        changed = current.changed
        if not keys.isdisjoint(changed):
            return False
        scope = ctx._scope  # pyright: ignore[reportPrivateUsage]
        written, texts_written = scope.pass_written()
        if written and not keys.isdisjoint(written):
            return False
        if recording.text_arg_keys:
            if scope.get_arg_defaults():
                return False
            for key in recording.text_arg_keys:
                if not isinstance(key, str) or not key.isdigit() or int(key) == 0:
                    continue
                ref = ctx.ref_by_number(int(key))
                if ref is not None and (ref in changed or (written and ref in written)):
                    return False
        if recording.gate_keys and not recording.gate_keys.isdisjoint(
            current.gates_changed
        ):
            return False
        if recording.discovered_keys and not recording.discovered_keys.isdisjoint(
            current.discovered_changed
        ):
            return False
        texts = recording.text_keys
        return not texts or (
            texts.isdisjoint(current.texts_changed)
            and (not texts_written or texts.isdisjoint(texts_written))
        )

    def evaluate(
        self,
        node: object,
        ctx: EvalContext,
        evaluate: Callable[[EvalContext], list[UiNode]],
    ) -> list[UiNode]:
        """What ``evaluate`` gives ``node`` in ``ctx``: what it gave before where each read
        gives what it gave then (its effects done again), else evaluated, and kept."""
        if self._no_record.get(id(node)) is node:
            return evaluate(ctx)
        instance = ctx._instance  # pyright: ignore[reportPrivateUsage]
        slot: tuple[int, str, bool, bool] | None = None
        # The state of the module instance the evaluation starts from, where it is checked in
        # its order (see _InOrder).
        state: tuple[object, ...] | None = None
        root = ctx._root_pass  # pyright: ignore[reportPrivateUsage]
        if instance and self._in_order_nodes.get(id(node)) is node:
            scope = ctx._scope  # pyright: ignore[reportPrivateUsage]
            slot = (id(node), instance, ctx.union_suppress, scope.gated)
            kept_in_order = self._in_order.get(slot)
            if kept_in_order is not None and kept_in_order[0] is node:
                handed = ctx._handed  # pyright: ignore[reportPrivateUsage]
                assert handed is not None
                in_orders = kept_in_order[1]
                for at, in_order in enumerate(in_orders):
                    recording = in_order.recording
                    if in_order.unchanged(ctx):
                        same = True
                    elif in_order.reads_same(ctx):
                        same = True
                        # Told so without reading again from this state on.
                        in_order.read_from(
                            cast("ModuleState", scope).evaluation_state(copy=True), ctx
                        )
                    else:
                        same = False
                    if same and ctx._redo(  # pyright: ignore[reportPrivateUsage]
                        recording, scope, handed, in_order.assigns
                    ):
                        in_order.valid = None if root is None else root.number
                        if at:
                            # The states a node takes turns between (a UI seeded twice
                            # with other module instances), the last first.
                            del in_orders[at]
                            in_orders.insert(0, in_order)
                        return list(recording.output)
            # A module instance's scope (only such a one has an instance id).
            state = cast("ModuleState", scope).evaluation_state(copy=True)
        key = (id(node), instance)
        kept = self._entries.get(key)
        if kept is not None and kept[0] is not node:
            kept = None
        suppress = ctx.union_suppress
        current = ctx._pass  # pyright: ignore[reportPrivateUsage]
        if kept is not None:
            recordings = kept[1]
            if current is not None:
                # One told to read the same without reading again first.
                for recording in recordings:
                    if (
                        recording.suppress is suppress
                        and recording.checked_by_change
                        and self.unchanged(recording, ctx)
                        and ctx.replay(recording, checked=True)
                    ):
                        recording.valid_in[current.slot] = current.number
                        return list(recording.output)
            for recording in recordings:
                if recording.suppress is suppress and ctx.replay(recording):
                    if current is not None:
                        recording.valid_in[current.slot] = current.number
                    return list(recording.output)
        unreplayable = self._unreplayable.get(key)
        if (
            unreplayable is not None
            and unreplayable[0] is node
            and unreplayable[1] >= self.UNREPLAYABLE
        ):
            return evaluate(ctx)
        # What the evaluation reads and does is recorded on the tape: of the outermost
        # evaluation a new one, those inside it record on the same.
        outermost = ctx._tape is None  # pyright: ignore[reportPrivateUsage]
        if outermost:
            ctx._tape = []  # pyright: ignore[reportPrivateUsage]
        tape = ctx._tape  # pyright: ignore[reportPrivateUsage]
        assert tape is not None
        start = len(tape)
        taken = self._parts_taken
        try:
            output = evaluate(ctx)
            if self._parts_taken != taken:
                # Children in it were taken in parts (see eval_children): not all it read
                # is on the tape.
                del tape[start:]
                self._no_record[id(node)] = node
                return output
            entry = Recording(suppress, tuple(tape[start:]), tuple(output))
            if not outermost:
                # The evaluation around it takes what it recorded as recorded.
                del tape[start:]
                tape.append(entry)
        finally:
            if outermost:
                ctx._tape = None  # pyright: ignore[reportPrivateUsage]
        if entry.assigns and instance:
            # In a module instance a node with Assigns reads what they wrote too often: it is
            # checked in its order, or where that cannot be told, each instance evaluates it
            # as it is from then on.
            if slot is None:
                slot = (id(node), instance, suppress, ctx._scope.gated)  # pyright: ignore[reportPrivateUsage]
            in_order = _InOrder.of(entry, state, ctx)
            in_order.valid = None if root is None else root.number
            kept_in_order = self._in_order.get(slot)
            if kept_in_order is None or kept_in_order[0] is not node:
                self._in_order[slot] = (node, [in_order])
            else:
                kept_in_order[1].insert(0, in_order)
                del kept_in_order[1][self.ENTRIES :]
            self._in_order_nodes[id(node)] = node
            return output
        if not entry.replayable:
            # Its reads cannot tell that its Assigns write the same (see Recording).
            strikes = (
                unreplayable[1] + 1
                if unreplayable is not None and unreplayable[0] is node
                else 1
            )
            self._unreplayable[key] = (node, strikes)
            return output
        if current is not None:
            entry.valid_in[current.slot] = current.number
        if kept is None:
            self._entries[key] = (node, [entry])
        else:
            kept[1].insert(0, entry)
            del kept[1][self.ENTRIES :]
        return output

    def eval_children(
        self,
        owner: object,
        ctx: EvalContext,
        children: Sequence[_Evaluated | None],
    ) -> list[UiNode]:
        """The UiNodes of ``children`` (of the block ``owner``) evaluated in ``ctx`` in the
        application's scope, taken in parts: each child recorded on its own, and of those
        taken in the pass before of this kind, those whose reads give what they gave (told
        by what changed since, see _Parts.affected, else read again) done again together,
        the others evaluated (a block of tens of thousands of Chooses, a search trying one
        setting of it at a time).

        No child may change what another one reads, reach a Choose on a union member or
        share a node with another one (no Assign, Rename or such a Choose in them): what each
        does is the same in whichever order they are done then, and so is what they do
        together (the marks are sets, the gate decisions are asked whether all are so). An
        evaluation around them is not recorded (see evaluate)."""
        current = ctx._pass  # pyright: ignore[reportPrivateUsage]
        nodes = [child for child in children if child]
        if (
            current is None
            or ctx._instance  # pyright: ignore[reportPrivateUsage]
            or not ctx._scope.is_root()  # pyright: ignore[reportPrivateUsage]
        ):
            result: list[UiNode] = []
            for node in nodes:
                result.extend(node.eval(ctx))
            return result
        key = (id(owner), current.slot)
        kept = self._parts.get(key)
        if kept is not None and (
            kept.node is not owner or len(kept.recordings) != len(nodes)
        ):
            kept = None
        self._parts_taken += 1
        tape = ctx._tape  # pyright: ignore[reportPrivateUsage]
        ctx._tape = None  # pyright: ignore[reportPrivateUsage]
        try:
            if kept is None or not self._take_again(kept, nodes, ctx, current):
                kept = self._parts[key] = _Parts(
                    owner, [_recorded(node, ctx) for node in nodes]
                )
            kept.valid = current.number
            return list(chain.from_iterable(kept.outputs))
        finally:
            ctx._tape = tape  # pyright: ignore[reportPrivateUsage]

    @staticmethod
    def _take_again(
        parts: _Parts, nodes: list[_Evaluated], ctx: EvalContext, current: _Pass
    ) -> bool:
        """Take ``nodes`` again in parts (see eval_children): whether it was done (else
        nothing was, as a node of the others is handed out in this pass already)."""
        scope = ctx._scope  # pyright: ignore[reportPrivateUsage]
        recordings = parts.recordings
        if current.previous is not None and parts.valid == current.previous:
            affected = parts.affected(current, scope)
        else:
            affected = {
                at
                for at, recording in enumerate(recordings)
                if not ctx.reads_same(recording)
            }
        # What the others do: what is done by the affected ones alone left out.
        totals = (parts.parameters, parts.objects, parts.gates, parts.handed)
        alone: list[Counter[object]] = [Counter(), Counter(), Counter(), Counter()]
        for at in affected:
            recording = recordings[at]
            for counted, keys in zip(
                alone,
                (
                    recording.parameter_set,
                    recording.object_set,
                    recording.gates,
                    recording.handed_ids,
                ),
                strict=True,
            ):
                counted.update(keys)
        parameters, objects, gates, handed_ids = (
            total.keys() - {key for key, n in counted.items() if total[key] == n}  # type: ignore[index]
            for total, counted in zip(totals, alone, strict=True)
        )
        handed = ctx._handed  # pyright: ignore[reportPrivateUsage]
        assert handed is not None
        if not handed.isdisjoint(handed_ids):
            return False
        if parameters:
            scope.mark_active_params(tuple(parameters), frozenset(parameters))  # type: ignore[arg-type]
        if objects:
            scope.mark_active_com_objects(frozenset(objects))  # type: ignore[arg-type]
        checks = ctx._gate_checks  # pyright: ignore[reportPrivateUsage]
        if checks is not None and gates:
            checks.extend((scope, key, active) for key, active in gates)  # type: ignore[misc]
        handed.update(handed_ids)  # type: ignore[arg-type]
        for at in sorted(affected):
            recording = _recorded(nodes[at], ctx)
            parts.count(at, recordings[at], -1)
            recordings[at] = recording
            parts.outputs[at] = recording.output
            parts.count(at, recording, 1)
        return True


class _Parts:
    """The evaluations of the children of a block (see EvalMemo.eval_children), each
    recorded on its own (``recordings``, with their UiNodes ``outputs``), and what they do
    together: the parameters and group objects they mark active, their gate decisions and
    the nodes they hand out, each with how many of them do so; by each read (its kind and
    key), which of them read it; those that read a text argument (``always``) or group object
    settings. ``valid``: the pass they were taken in last. In the application's scope, as
    they are, a qualified id, a module argument and a text argument but a value by its
    unique number read the same in every pass."""

    __slots__ = (
        "always",
        "gates",
        "handed",
        "node",
        "object_readers",
        "objects",
        "outputs",
        "parameters",
        "readers",
        "recordings",
        "valid",
    )

    def __init__(self, node: object, recordings: list[Recording]) -> None:
        self.node = node
        self.recordings = recordings
        self.outputs = [recording.output for recording in recordings]
        self.valid: int | None = None
        self.parameters: dict[object, int] = {}
        self.objects: dict[object, int] = {}
        self.gates: dict[tuple[object, object], int] = {}
        self.handed: dict[int, int] = {}
        self.readers: dict[tuple[str, object], set[int]] = {}
        self.always: set[int] = set()
        self.object_readers: set[int] = set()
        for at, recording in enumerate(recordings):
            self.count(at, recording, 1)

    def count(self, at: int, recording: Recording, step: int) -> None:
        """Count in (``step`` 1) or out (-1) what the child ``at`` with ``recording`` does
        and reads."""
        for counts, keys in (
            (self.parameters, recording.parameter_set),
            (self.objects, recording.object_set),
            (self.gates, recording.gates),
            (self.handed, recording.handed_ids),
        ):
            for key in keys:
                left = counts.get(key, 0) + step  # type: ignore[call-overload]
                if left:
                    counts[key] = left  # type: ignore[index]
                else:
                    del counts[key]  # type: ignore[arg-type]
        reads = [("g", key) for key, _ in recording.values]
        reads += [("a", key) for key, _ in recording.gates]
        reads += [(kind, key) for kind, key, _ in recording.text_events]
        for kind, key, _ in recording.reads:
            if kind == "d":
                reads.append((kind, key))
            elif kind == "x" and _TextArgs.reads_value(key):  # type: ignore[arg-type]
                # A value by its unique number (the others stand for the application's
                # arguments, which are none).
                (self.always.add if step > 0 else self.always.discard)(at)
        if recording.object_events:
            (self.object_readers.add if step > 0 else self.object_readers.discard)(at)
        for read in reads:
            if step > 0:
                self.readers.setdefault(read, set()).add(at)
            else:
                readers = self.readers.get(read)
                if readers is not None:
                    readers.discard(at)

    def affected(self, current: _Pass, scope: ParameterState) -> set[int]:
        """The children whose reads may give otherwise than in the pass before of this kind,
        in which each read what it reads (as EvalMemo.unchanged tells it, by each read)."""
        written, texts_written = scope.pass_written()
        found = set(self.always)
        readers = self.readers
        for kind, keys in (
            ("g", current.changed),
            ("g", written),
            ("a", current.gates_changed),
            ("d", current.discovered_changed),
            ("t", current.texts_changed),
            ("t", texts_written),
        ):
            for key in keys:
                these = readers.get((kind, key))
                if these:
                    found |= these
        if not current.objects_same:
            found |= self.object_readers
        return found


class _Evaluated(Protocol):
    """A node of the tree (see DynamicNode)."""

    def eval(self, ctx: EvalContext) -> list[UiNode]: ...


def _recorded(node: _Evaluated, ctx: EvalContext) -> Recording:
    """``node`` evaluated in ``ctx``, recorded on a tape of its own (see EvalMemo)."""
    ctx._tape = []  # pyright: ignore[reportPrivateUsage]
    try:
        output = node.eval(ctx)
        tape = ctx._tape  # pyright: ignore[reportPrivateUsage]
    finally:
        ctx._tape = None  # pyright: ignore[reportPrivateUsage]
    return Recording(ctx.union_suppress, tuple(tape), tuple(output))


class EvalContext:
    """Scope handle wrapping the active state node and the repeat index for the next module_child.

    Reads fall through the state's parent chain (submodule → module → global); writes hit only the active state.
    """

    __slots__ = (
        "_capture",
        "_explore",
        "_gate_checks",
        "_handed",
        "_idx",
        "_instance",
        "_memo",
        "_object_tree",
        "_outer",
        "_pass",
        "_repeat_idx",
        "_repeat_path",
        "_root_pass",
        "_scope",
        "_tape",
        "_union_chooses",
        "_union_suppress",
    )

    def __init__(
        self,
        scope: ParameterState,
        repeat_idx: int = 1,
        idx: ApplicationIndexer | None = None,
        capture: EvalCapture | None = None,
        union_suppress: bool = True,
        explore: Explorer | None = None,
        object_tree: ObjectTreeCapture | None = None,
        repeat_path: tuple[int, ...] = (),
        union_chooses: list[tuple[ParameterState, str, Collection[str]]] | None = None,
        handed: set[int] | None = None,
        gate_checks: GateChecks | None = None,
        memo: EvalMemo | None = None,
    ) -> None:
        self._scope = scope
        # The context of the scope this module instance's scope is in (see module_ctx): a scope
        # holds the one it is in only weakly.
        self._outer: EvalContext | None = None
        # The iteration of the Repeats of this scope it is in, counted through all of them
        # (the third iteration of a Repeat of 2 in the second of another: 5); 1 outside one.
        self._repeat_idx = repeat_idx
        # The iteration of each Repeat of this scope it is in, outermost first (empty outside
        # one).
        self._repeat_path = repeat_path
        self._idx = idx
        self._capture = capture
        # False during the union-discovery pass (render both overlapping members so the reached one
        # is recorded); True during the render pass (suppress the inactive overlay).
        self._union_suppress = union_suppress
        # Set for an explore pass (see Explorer): every branch is evaluated and recorded.
        self._explore = explore
        # Set to record the device's group object tree (see ObjectTreeCapture).
        self._object_tree = object_tree
        # Set to record the Chooses on a union member the pass reaches (see note_union_choose).
        self._union_chooses = union_chooses
        # Set when the nodes may hand out what they made in an earlier pass again: the ids of
        # what this pass has handed out (none twice in one tree, see :attr:`handed`).
        self._handed = handed
        # Set to record the gate decisions of the pass (see :meth:`record_gate_checks`).
        self._gate_checks = gate_checks
        # Set to take what nodes gave before with the same reads (see EvalMemo): what a
        # node's evaluation reads and does is recorded on the tape then, while one is.
        self._memo = memo
        # The module instance it evaluates (empty for the application's scope), as the memo
        # keys what it keeps by.
        mid = getattr(scope, "module_instance_id", None)
        self._instance = mid if isinstance(mid, str) else ""
        self._tape: list[Event | Recording] | None = None
        # The pass this context evaluates the application's scope in for the memo (see
        # EvalMemo.begin_pass), ended with end_pass.
        self._pass: _Pass | None = None
        if memo is not None and scope.is_root() and self.memo is not None:
            self._pass = memo.begin_pass(scope, union_suppress)
        # That pass, also in the contexts made from this one (the Repeats and the module
        # instances in it, see _InOrder.unchanged).
        self._root_pass = self._pass

    @property
    def capture(self) -> EvalCapture | None:
        return self._capture

    @property
    def explore(self) -> Explorer | None:
        return self._explore

    @property
    def object_tree(self) -> ObjectTreeCapture | None:
        return self._object_tree

    @property
    def handed(self) -> set[int] | None:
        """The ids of the UiNodes this pass handed out that a node made in an earlier pass
        (an evaluation of the same values again); None when every node is made anew. A node
        hands out none twice in one pass, as a tree may tell its nodes apart by identity."""
        return self._handed

    @property
    def union_suppress(self) -> bool:
        return self._union_suppress

    @property
    def memo(self) -> EvalMemo | None:
        """What nodes gave before (see :class:`EvalMemo`), where a node may take it: in a pass
        that records nothing but the active marks and the gate decisions and hands out nodes
        made before, outside a Repeat."""
        memo = self._memo
        if (
            memo is None
            or self._explore is not None
            or self._capture is not None
            or self._object_tree is not None
            or self._handed is None
            or self._repeat_path
            or self._repeat_idx != 1
            or memo.thread != threading.get_ident()
        ):
            return None
        return memo

    def end_pass(self) -> None:
        """The pass this context evaluated ended (see :meth:`EvalMemo.end_pass`)."""
        if self._pass is not None and self._memo is not None:
            self._memo.end_pass(self._pass, self._scope)
        self._pass = None

    def replay(self, recording: Recording, *, checked: bool = False) -> bool:
        """Do again what ``recording`` records when each read gives what it gave then (else
        nothing; ``checked``: known to give the same): whether it was done."""
        handed = self._handed
        assert handed is not None
        if not checked and not self.reads_same(recording):
            return False
        return self._redo(recording, self._scope, handed)

    def reads_same(
        self,
        recording: Recording,
        values: tuple[tuple[object, object], ...] | None = None,
        reads: tuple[Event, ...] | None = None,
    ) -> bool:
        """Whether each read of ``recording`` gives what it gave then, read again (of the
        values only ``values`` and of the other reads but the gate decisions only ``reads``,
        where given)."""
        scope = self._scope
        # The gate decisions first: of the reads that give otherwise, most are one (a
        # Choose of a channel taking turns with and without gates), and they are fewer.
        gate = scope.is_gate_active
        for key, active in recording.gates:
            if gate(key) is not active:  # type: ignore[arg-type]
                return False
        get = scope.get
        for key, value in recording.values if values is None else values:
            if get(key) != value:  # type: ignore[arg-type]
                return False
        args: _TextArgs | None = None
        for kind, key, result in recording.all_reads if reads is None else reads:
            if kind == "d":
                same = scope.is_discovered_active(key) is result  # type: ignore[arg-type]
            elif kind == "x":
                if args is None:
                    args = _TextArgs(self)
                same = args.lookup(key) == result  # type: ignore[arg-type]
            elif kind == "t":
                same = scope.get_text(key) == result  # type: ignore[arg-type]
            elif kind == "q":
                same = scope.qualify(key) == result  # type: ignore[arg-type]
            elif kind == "l":
                same = scope.qualify_local(key) == result  # type: ignore[arg-type]
            elif kind == "o":
                same = scope.get_com_obj_instance_ref(key) == result  # type: ignore[arg-type]
            else:
                arg = scope.get_arg(key)  # type: ignore[arg-type]
                value = arg.value if arg is not None and arg.value is not None else 0
                same = value == result
            if not same:
                return False
        return True

    def _redo(
        self,
        recording: Recording,
        scope: ParameterState,
        handed: set[int],
        assigns: Sequence[AssignDone] | None = None,
    ) -> bool:
        """Do again what ``recording`` records, unless a node it hands out is handed out in
        this pass already: whether it was done. ``assigns``: its Assigns with what they read
        (see ParameterState.redo_assigns), where each read gives what it gave."""
        if recording.handed_ids and not handed.isdisjoint(recording.handed_ids):
            return False
        tape = self._tape
        if tape is not None:
            # Inside the evaluation of a node being recorded: part of what it does.
            tape.append(recording)
        if recording.parameters:
            scope.mark_active_params(recording.parameters, recording.parameter_set)  # type: ignore[arg-type]
        if recording.objects:
            scope.mark_active_com_objects(recording.object_set)  # type: ignore[arg-type]
        for key, text in recording.texts:
            scope.set_text(key, text)  # type: ignore[arg-type]
        checks = self._gate_checks
        if checks is not None:
            keys, decisions = recording.gate_parts
            checks.extend(zip(repeat(scope), keys, decisions))  # type: ignore[arg-type]
        chooses = self._union_chooses
        if chooses is not None:
            chooses.extend((scope, key, siblings) for key, siblings in recording.unions)  # type: ignore[misc]
        handed.update(recording.handed_ids)
        # The Assigns write as they would now (each in its order, after the marks: an Assign
        # marks its target and source before it writes).
        if assigns is not None:
            scope.redo_assigns(assigns)
        else:
            for assign in recording.assigns:
                assign.redo(scope)
        return True

    def hand(self, node: UiNode) -> None:
        """Hand out ``node``, made in an earlier pass (see :attr:`handed`)."""
        handed = self._handed
        assert handed is not None
        handed.add(id(node))
        if self._tape is not None:
            self._tape.append(("h", node, None))

    def is_discovered_active(self, ref_id: str) -> bool:
        active = self._scope.is_discovered_active(ref_id)
        if self._tape is not None:
            self._tape.append(("d", ref_id, active))
        return active

    def note_union_choose(self, param_ref_id: str, siblings: Collection[str]) -> None:
        """A Choose on the union member ``param_ref_id`` (competing with ``siblings``) is reached
        in this scope; recorded when the pass records them."""
        if self._tape is not None:
            self._tape.append(("u", param_ref_id, siblings))
        if self._union_chooses is not None:
            self._union_chooses.append((self._scope, param_ref_id, siblings))

    def record_gate_checks(self, checks: GateChecks) -> None:
        """Record in ``checks`` each gate decision this pass makes (see :data:`GateChecks`), in
        this context and those made from it."""
        self._gate_checks = checks

    def is_gate_active(self, ref_id: str) -> bool:
        scope = self._scope
        active = scope.is_gate_active(ref_id)
        checks = self._gate_checks
        if checks is not None:
            checks.append((scope, ref_id, active))
        if self._tape is not None:
            self._tape.append(("a", ref_id, active))
        return active

    def get(self, ref_id: str) -> str | None:
        value = self._scope.get(ref_id)
        if self._tape is not None:
            self._tape.append(("g", ref_id, value))
        return value

    def qualify(self, ref_id: str) -> str:
        qualified = self._scope.qualify(ref_id)
        if self._tape is not None:
            self._tape.append(("q", ref_id, qualified))
        return qualified

    @property
    def module_instance_id(self) -> str | None:
        """Id of the innermost module instance being evaluated, if any."""
        return self._instance or None

    def qualify_local(self, ref_id: str) -> str:
        qualified = self._scope.qualify_local(ref_id)
        if self._tape is not None:
            self._tape.append(("l", ref_id, qualified))
        return qualified

    def set(self, ref_id: str, value: str) -> None:
        self._scope.set(ref_id, value)

    def run_assign(
        self, key: int, target: str, value: str | None, *, from_source: bool
    ) -> None:
        """The Assign ``key`` that applies writes ``value`` into ``target`` when it is its time
        (see :meth:`ParameterState.run_assign`). An explore pass writes it every time."""
        self._scope.run_assign(
            key,
            target,
            value,
            from_source=from_source,
            always=self._explore is not None,
        )

    def note_assign(self, key: int) -> None:
        """The pass reached an Assign (see :meth:`ParameterState.note_assign`)."""
        self._scope.note_assign(key)

    def unrecorded_scope(self) -> ParameterState | None:
        """The scope, where nothing is recorded (no memo, no explore): what a node does there
        needs no step of this context."""
        return self._scope if self._tape is None and self._explore is None else None

    def note_assign_node(self, node: _Redone) -> None:
        """The Assign ``node`` applied: done again where the evaluation it is in is taken from
        the memo (see Recording)."""
        if self._tape is not None:
            self._tape.append(("A", node, None))

    def set_text(self, ref_id: str, text: str) -> None:
        self._scope.set_text(ref_id, text)
        if self._tape is not None:
            self._tape.append(("s", ref_id, text))

    def get_text(self, ref_id: str) -> str | None:
        text = self._scope.get_text(ref_id)
        if self._tape is not None:
            self._tape.append(("t", ref_id, text))
        return text

    def mark_active_param(self, ref_id: str) -> None:
        self._scope.mark_active_param(ref_id)
        if self._tape is not None:
            self._tape.append(("p", ref_id, None))

    def mark_active_com_object(self, ref_id: str) -> None:
        self._scope.mark_active_com_object(ref_id)
        if self._tape is not None:
            self._tape.append(("c", ref_id, None))

    def mark_assigned_from(self, target: str, source: str) -> None:
        self._scope.mark_assigned_from(target, source)

    def mark_assigned_constant(self, target: str) -> None:
        self._scope.mark_assigned_constant(target)

    def get_com_obj_instance_ref(self, ref_id: str) -> ComObjectInstanceRef | None:
        settings = self._scope.get_com_obj_instance_ref(ref_id)
        if self._tape is not None:
            self._tape.append(("o", ref_id, settings))
        return settings

    def allocate(
        self, def_ref_id: str, alloc_id: str, arg_ref_id: str, base: int = 0
    ) -> int:
        """Take the next address from the pool, bump its position, and return it. All modules
        of the device share an allocator of the application, also those placed inside another
        module's instances; one of a module definition starts anew in each of its instances."""
        if self._idx is None:
            raise RuntimeError("allocate() requires an ApplicationIndexer")
        # A module argument's Allocator may be defined on the module definition, on the
        # definition a submodule is in (``..._MD-4_L-1`` for ``..._MD-4_SM-1``) OR on the
        # application (all are valid); look in the module def first, then in the enclosing
        # ones, then fall back to the application-level allocators.
        alloc = None
        owner = def_ref_id
        while alloc is None:
            alloc = (self._idx.allocators.get(owner) or {}).get(alloc_id)
            at = owner.rfind("_SM-")
            if at == -1:
                break
            owner = owner[:at]
        alloc = alloc or self._idx.app_allocators.get(alloc_id)
        arg_allocs = self._idx.arg_alloc.get(def_ref_id)
        if alloc is None or arg_allocs is None or arg_ref_id not in arg_allocs:
            # Truly unresolved (e.g. partial module data) — don't crash the device load; fall back
            # to the base address so the module's content still renders.
            return base
        allocates, alignment = arg_allocs[arg_ref_id]
        scope = self._scope
        if alloc_id in self._idx.app_allocators:
            scope = scope.root()
        position = scope.alloc_position(alloc_id, alloc.start)
        # An explore pass evaluates every branch, also those no configuration has together
        # (each placing a module): its allocations may run past the allocator's end.
        address, next_position = alloc.resolve(
            position, allocates, alignment, base, bounded=self._explore is None
        )
        scope.set_alloc_position(alloc_id, next_position)
        return address

    def alloc_positions(self) -> dict[str, int]:
        """The positions of the allocators a module placed here can take from: those of this
        scope and, in a module instance, those of the application."""
        positions = self._scope.alloc_positions()
        root = self._scope.root()
        return (
            positions
            if root is self._scope
            else {**root.alloc_positions(), **positions}
        )

    def set_alloc_positions(self, positions: dict[str, int]) -> None:
        """Set the positions :meth:`alloc_positions` gave, each in the scope it is of."""
        root = self._scope.root()
        if root is self._scope or self._idx is None:
            self._scope.set_alloc_positions(positions)
            return
        shared = self._idx.app_allocators
        root.set_alloc_positions({k: v for k, v in positions.items() if k in shared})
        self._scope.set_alloc_positions(
            {k: v for k, v in positions.items() if k not in shared}
        )

    @property
    def repeat_idx(self) -> int:
        return self._repeat_idx

    def repeat_ctx(self, repeat_idx: int, count: int) -> EvalContext:
        """The context of the iteration ``repeat_idx`` of a Repeat of ``count`` iterations
        reached in this one."""
        number = (
            (self._repeat_idx - 1) * count + repeat_idx
            if self._repeat_path
            else repeat_idx
        )
        ctx = EvalContext(
            self._scope,
            number,
            self._idx,
            self._capture,
            self._union_suppress,
            self._explore,
            self._object_tree,
            repeat_path=(*self._repeat_path, repeat_idx),
            union_chooses=self._union_chooses,
            handed=self._handed,
            gate_checks=self._gate_checks,
            # Not taken in the iteration itself (see memo), but in the scope of each module
            # instance it places: an instance of its own.
            memo=self._memo,
        )
        ctx._root_pass = self._root_pass
        return ctx

    def get_arg_value(self, ref_id: str) -> int:
        arg = self._scope.get_arg(ref_id)
        value = arg.value if arg is not None and arg.value is not None else 0
        if self._tape is not None:
            self._tape.append(("v", ref_id, value))
        return value

    def get_arg_defaults(self) -> dict[str, str]:
        return self._scope.get_arg_defaults()

    def text_args(self) -> Mapping[str, str]:
        """What ``{{name}}`` placeholders in texts stand for: the module arguments, and for a
        number the value of the parameter-ref with that unique number (``…_R-<number>``) in the
        scope's module definition, else in the application ("Channel A: {{5889}}")."""
        return _TextArgs(self)

    def ref_by_number(self, number: int) -> str | None:
        """The parameter-ref with unique number ``number`` of this scope (see :meth:`text_args`)."""
        if self._idx is None:
            return None
        owner = getattr(self._scope, "ref_id", None)
        for scope_owner in (owner, None) if owner is not None else (None,):
            ref = self._idx.refs_by_number.get(scope_owner, {}).get(number)
            if ref is not None:
                return ref
        return None

    def value_or_default(
        self,
        ref_id: str,
        *,
        record: bool = True,
        read: Callable[[str], str | None] | None = None,
    ) -> str | None:
        """The value of ``ref_id`` in this scope, else its default (without ``record`` read
        without recording it, see EvalMemo; with ``read``, where given)."""
        value = self.get(ref_id) if record else (read or self._scope.get)(ref_id)
        if value is None and self._idx is not None:
            value = self._idx.default_value(ref_id)
        return value

    def seed_param_ref_defaults(self, param_ref_defaults: dict[str, str]) -> None:
        self._scope.set_param_ref_defaults(param_ref_defaults)

    def module_ctx(
        self,
        module_id: str,
        default_arguments: dict[str, ModuleArg] | None = None,
        param_ref_defaults: dict[str, str] | None = None,
        arg_defaults: dict[str, str] | None = None,
        ref_id: str | None = None,
        param_ref_bases: dict[str, str] | None = None,
    ) -> EvalContext:
        ms = self._scope.module_child(
            module_id,
            self._repeat_idx,
            default_arguments,
            param_ref_defaults=param_ref_defaults,
            arg_defaults=arg_defaults,
            ref_id=ref_id,
            param_ref_bases=param_ref_bases,
            repeat_path=self._repeat_path,
        )
        ctx = EvalContext(
            ms,
            idx=self._idx,
            capture=self._capture,
            union_suppress=self._union_suppress,
            explore=self._explore,
            object_tree=self._object_tree,
            union_chooses=self._union_chooses,
            handed=self._handed,
            gate_checks=self._gate_checks,
            memo=self._memo,
        )
        ctx._outer = self
        ctx._root_pass = self._root_pass
        return ctx
