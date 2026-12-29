"""Which parameter values show a parameter the current configuration hides.

A parameter is shown when every choose on its way selects the branch it sits in, and a repeat
runs often enough to reach it. Working backwards from the parameter, :func:`plan_goals` picks
a value for each gate whose current value selects another branch, first showing that gate's own
parameter the same way. Every plan is applied to a copy of the device's state before it is
returned, through the same edit path a user's change takes, so a returned plan shows the parameter
(and takes the value, when one is given).

Several parameters are planned one after the other on the copy, the switches among them first. A
gate may then only get values that keep those reached before shown.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from itertools import islice
from typing import TYPE_CHECKING

from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.namespaces.intermediate.com_object_instance_ref_t import (
    ComObjectInstanceRef,
)

from ..script.values import check_value
from .nodes.choose import satisfies
from .ui import UiNode, UiParameter, UiParameterBlock, UiTab
from .ui.parameter import (
    CheckBoxWidget,
    EnumWidget,
    NumberSliderWidget,
    NumberWidget,
    TimeWidget,
)

if TYPE_CHECKING:
    from .context import Gate, Placement
    from .dynamic import DynamicUI

# How deep gates may nest through other hidden gates, how many plans are built and how many of
# them are tried on a copy of the device's state.
_MAX_DEPTH = 8
_MAX_PLANS = 24
_MAX_TRIES = 8
# How many values of calculation inputs are tried per plan, and how many values of one number
# input (a larger range is tried at its ends and around its current value).
_MAX_TRIALS = 48
_MAX_RANGE = 16
# The same for all parameters planned together: a try takes some 10 ms on a large device.
_MAX_ALL_TRIALS = 600
# How many gates one search looks at: the values of independent switches multiply.
_MAX_LOOKS = 20_000
# How often one of several parameters is shown or set, as another edit can take that back.
_MAX_TURNS = 4
_NUMBER = re.compile(r"-?\d+")


@dataclass(frozen=True, slots=True)
class PlanStep:
    """One edit of a plan: ``value`` for the parameter ``ref_id``, shown under ``sections``.
    ``label`` is the parameter's text, or its name when the widget shows none."""

    ref_id: str
    value: str
    parameter: UiParameter
    sections: tuple[str, ...]
    label: str

    @property
    def value_label(self) -> str | None:
        """The text of an enumeration's ``value``."""
        return value_label(self.parameter, self.value)


@dataclass(frozen=True, slots=True)
class Goal:
    """A parameter to show, and to set to ``value`` when one is given. ``refs`` are the refs that
    will do: one, or all of a parameter that is shown under another ref by e.g. its time base."""

    refs: tuple[str, ...]
    value: str | None = None


@dataclass(frozen=True, slots=True)
class GoalsPlan:
    """The edits, in order, that reach all goals. ``targets`` are the refs the goals are shown
    with, in the order of the goals, ``labels`` their texts; ``shown`` and ``hidden`` the other parameters the plan shows
    or hides."""

    targets: tuple[str, ...]
    labels: tuple[str, ...]
    steps: tuple[PlanStep, ...]
    shown: tuple[str, ...]
    hidden: tuple[str, ...]


class ActivationError(ValueError):
    """No plan shows the parameter; the message says why."""


class OutOfTime(ActivationError):
    """The search took longer than its caller waits."""


def value_label(parameter: UiParameter, value: str) -> str | None:
    """The text of an enumeration's ``value`` (``None`` for other widgets)."""
    widget = parameter.widget
    if isinstance(widget, EnumWidget):
        for choice in widget.choices:
            if str(choice.value) == value:
                return choice.label
    return None


def shown_parameters(nodes: Iterable[UiNode]) -> dict[str, UiParameter]:
    """The parameters a UI shows, by ref id: those in tabs and blocks, not in a hidden block."""
    result: dict[str, UiParameter] = {}
    for node in nodes:
        if isinstance(node, UiParameter):
            result.setdefault(node.ref_id, node)
        elif isinstance(node, UiParameterBlock):
            if not node.hidden:
                result.update(
                    (k, v)
                    for k, v in shown_parameters(node.children).items()
                    if k not in result
                )
        elif isinstance(node, UiTab):
            result.update(
                (k, v)
                for k, v in shown_parameters(node.children).items()
                if k not in result
            )
    return result


def _passes(gate: Gate, value: str) -> bool:
    if gate.when is not None:
        return satisfies(gate.when, value)
    return not any(satisfies(condition, value) for condition in gate.unless)


def _test_numbers(gates: Sequence[Gate]) -> list[int]:
    """The numbers the gates' tests name, with their neighbours (for ``<`` / ``>`` tests)."""
    tests = [
        test
        for gate in gates
        for test in ([gate.when] if gate.when is not None else gate.unless)
    ]
    numbers: list[int] = []
    for test in tests:
        for token in str(test).split():
            match = _NUMBER.search(token)
            if match is not None:
                n = int(match.group())
                numbers.extend((n, n + 1, n - 1))
    return numbers


def _candidates(
    parameter: UiParameter, current: str, gates: Sequence[Gate]
) -> list[str]:
    """The values of ``parameter`` to choose from: the current and the default value first, for
    numbers and texts those the ``gates`` test for."""
    widget = parameter.widget
    pool: list[str] = [current, parameter.default_value]
    if isinstance(widget, EnumWidget):
        pool += [str(choice.value) for choice in widget.choices]
        allowed: set[str] | None = {str(choice.value) for choice in widget.choices}
    elif isinstance(widget, CheckBoxWidget):
        pool += ["1", "0"]
        allowed = {"0", "1"}
    elif isinstance(widget, (NumberWidget, NumberSliderWidget, TimeWidget)):
        low, high = widget.min, widget.max
        pool += [str(n) for n in _test_numbers(gates) if low <= n <= high]
        pool += [str(low), str(high)]
        allowed = None
    else:
        pool += [
            t for gate in gates for t in (gate.when or "").split() if t[:1].isalnum()
        ]
        allowed = None
    result: list[str] = []
    for value in pool:
        if value and value not in result and (allowed is None or value in allowed):
            result.append(value)
    return result


def values_to_try(
    parameter: UiParameter, current: str, tested: Iterable[str] = ()
) -> list[str]:
    """The values other than ``current`` worth trying for a parameter (a calculation input, a
    setting a recovered device keeps no copy of): every choice, or the numbers of a small range
    (the ends and the neighbours of the current value of a larger one). For a larger range,
    ``tested`` (the values the chooses on the parameter test for, see
    :meth:`DynamicUI.tested_values`) come first: a selector shows something else only at them."""
    widget = parameter.widget
    if isinstance(widget, EnumWidget):
        values = [str(choice.value) for choice in widget.choices]
    elif isinstance(widget, CheckBoxWidget):
        values = ["1", "0"]
    elif isinstance(widget, (NumberWidget, NumberSliderWidget, TimeWidget)):
        low, high = widget.min, widget.max
        if high - low < _MAX_RANGE:
            values = [str(n) for n in range(low, high + 1)]
        else:
            around = int(current) if current.lstrip("-").isdigit() else low
            selected = [
                int(value)
                for value in tested
                if value.lstrip("-").isdigit() and low <= int(value) <= high
            ]
            values = [
                str(n)
                for n in (*selected, around + 1, around - 1, high, low)
                if low <= n <= high
            ]
    else:
        values = []
    return [v for v in dict.fromkeys(values) if v != current]


class _Clock:
    """Stops a search after ``limit`` seconds (``None``: never)."""

    def __init__(self, limit: float | None) -> None:
        self._limit = limit
        self._started = time.monotonic()

    def check(self) -> None:
        """Raise :class:`OutOfTime` once the time is up."""
        if self._limit is not None and time.monotonic() - self._started > self._limit:
            raise OutOfTime(f"no plan was found within {self._limit:g} s")


@dataclass(slots=True)
class _Budget:
    """How long a search may take, and how many values of calculation inputs it may still try."""

    clock: _Clock
    trials: int = _MAX_ALL_TRIALS


class _Planner:
    """Plans for one parameter in the state ``ui`` has now. ``wanted`` are the values asked for,
    which no plan changes, ``reached`` the parameters every plan has to keep shown."""

    def __init__(
        self,
        ui: DynamicUI,
        placements: dict[str, list[Placement]],
        wanted: Mapping[str, str],
        reached: Iterable[str],
        budget: _Budget,
    ) -> None:
        self._ui = ui
        self._placements = placements
        self._wanted = wanted
        self._budget = budget
        self._shown = shown_parameters(ui.ui())
        self._active = ui.active_parameter_ref_ids()
        # Why the last search found nothing, for the error message.
        self.blocked: str | None = None
        # Why it excludes others asked for, and whether the search was cut short.
        self.conflict: str | None = None
        self.cut_short = False
        # Values of calculation inputs tried on a copy of the state (see _calculated), and what
        # came of them: the same calculation is on the way of many plans.
        self._trials = 0
        self._computed: dict[tuple[str, tuple[str | None, ...]], str] = {}
        self._sources: dict[str, tuple[str, ...]] = {}
        self._looks = 0
        # The parameters to keep shown, by each parameter that decides about it, and the gates
        # on those.
        self._kept: dict[str, list[str]] = {}
        self._kept_gates: dict[str, list[Gate]] = {}
        for ref_id in reached:
            # One whose placements do not tell why it is shown is only looked at when a plan is
            # tried.
            if self._stays(ref_id, {}):
                self._keep(ref_id)

    @property
    def shown(self) -> dict[str, UiParameter]:
        """The parameters the device shows now."""
        return self._shown

    def placements(self, ref_id: str) -> list[Placement]:
        return [
            p
            for p in self._placements.get(ref_id, [])
            if not p.hidden_section and p.parameter.access is not Access.NONE
        ]

    def parameter(self, ref_id: str) -> UiParameter | None:
        shown = self._shown.get(ref_id)
        if shown is not None:
            return shown
        placements = self.placements(ref_id)
        return placements[0].parameter if placements else None

    def sections(self, ref_id: str) -> tuple[str, ...]:
        placements = self.placements(ref_id)
        return placements[0].sections if placements else ()

    def current(self, ref_id: str) -> str:
        value = self._ui.get_value(ref_id)
        if value is not None:
            return value
        parameter = self.parameter(ref_id)
        return parameter.default_value if parameter is not None else ""

    def known(self, ref_id: str) -> bool:
        """Whether ``ref_id`` is a parameter-ref of the application."""
        return self._ui.local_ref_id(ref_id) in self._ui.indexer.parameter_refs

    def label(self, ref_id: str) -> str:
        parameter = self.parameter(ref_id)
        if parameter is None:
            placements = self._placements.get(ref_id)
            parameter = placements[0].parameter if placements else None
        if parameter is not None and parameter.label:
            return parameter.label
        idx = self._ui.indexer
        ref = idx.parameter_refs.get(self._ui.local_ref_id(ref_id))
        base = idx.parameters.get(ref.ref_id) if ref is not None else None
        text = (
            (ref.text if ref is not None else None)
            or (base.text if base is not None else None)
            or (base.name if base is not None else None)
        )
        return text or ref_id

    def name(self, ref_id: str) -> str:
        """The label with the ref: labels repeat, e.g. in each channel."""
        return f"{self.label(ref_id)!r} ({ref_id})"

    def _keep(self, ref_id: str) -> None:
        queue, seen = [ref_id], {ref_id}
        while queue:
            for placement in self.placements(queue.pop()):
                for gate in placement.gates:
                    self._kept_gates.setdefault(gate.param, []).append(gate)
                    if gate.param not in seen:
                        seen.add(gate.param)
                        queue.append(gate.param)
                        self._kept.setdefault(gate.param, []).append(ref_id)

    def _stays(
        self, ref_id: str, edits: Mapping[str, str], stack: tuple[str, ...] = ()
    ) -> bool:
        """Whether one of the places of ``ref_id`` is shown with ``edits`` and the values asked
        for."""

        def value(param: str) -> str:
            return edits.get(param) or self._wanted.get(param) or self.current(param)

        def selects(gate: Gate) -> bool:
            if not _passes(gate, value(gate.param)):
                return False
            if not gate.needs_active or gate.param in stack:
                return gate.param not in stack
            if gate.param not in self._shown and gate.param in self._active:
                return True  # assigned by the application
            return self._stays(gate.param, edits, (*stack, ref_id))

        return any(
            all(selects(gate) for gate in placement.gates)
            for placement in self.placements(ref_id)
        )

    def hides(self, edits: Mapping[str, str]) -> str | None:
        """A parameter to keep shown that ``edits`` hide."""
        concerned = dict.fromkeys(
            ref_id for param in edits for ref_id in self._kept.get(param, ())
        )
        return next((ref for ref in concerned if not self._stays(ref, edits)), None)

    def _text(self, ref_id: str, value: str) -> str:
        """``value`` as the parameter shows it."""
        parameter = self.parameter(ref_id)
        text = value_label(parameter, value) if parameter is not None else None
        return repr(text or value)

    def plans(
        self, ref_id: str, fixed: dict[str, str], stack: frozenset[str]
    ) -> Iterator[list[tuple[str, str]]]:
        """Edit lists that show ``ref_id``, given the values earlier edits set (``fixed``)."""
        if len(stack) > _MAX_DEPTH or ref_id in stack:
            return
        if ref_id in self._shown:
            yield []
            return
        placements = self.placements(ref_id)
        if not placements:
            if self._placements.get(ref_id):
                self.blocked = f"{self.label(ref_id)!r} is never shown to users"
            elif self.known(ref_id):
                self.blocked = (
                    f"{self.label(ref_id)!r} is set by the application, not by the user"
                )
            else:
                self.blocked = "it is not a parameter of this device"
            return

        # Placements whose gates already pass first: they need the fewest edits.
        def unmet(placement: Placement) -> int:
            return sum(
                not _passes(g, fixed.get(g.param, self.current(g.param)))
                for g in placement.gates
            )

        for placement in sorted(placements, key=unmet):
            if any(self._excluded(gate) for gate in placement.gates):
                continue
            yield from self._gates(placement.gates, fixed, stack | {ref_id})

    def _excluded(self, gate: Gate) -> bool:
        """Whether the value asked for ``gate``'s parameter does not pass it."""
        value = self._wanted.get(gate.param)
        if value is None or _passes(gate, value):
            return False
        label = self.label(gate.param)
        self.conflict = f"{label!r} = {self._text(gate.param, value)} hides it"
        return True

    def _gates(
        self, gates: Sequence[Gate], fixed: dict[str, str], stack: frozenset[str]
    ) -> Iterator[list[tuple[str, str]]]:
        if not gates:
            yield []
            return
        self._budget.clock.check()
        self._looks += 1
        if self._looks > _MAX_LOOKS:
            self.cut_short = True
            return
        gate, rest = gates[0], gates[1:]
        param = gate.param
        if param in fixed:
            if _passes(gate, fixed[param]):
                yield from self._gates(rest, fixed, stack)
            return
        current = self.current(param)
        if _passes(gate, current):
            if not gate.needs_active or param in self._active:
                yield from self._gates(rest, fixed, stack)
                return
            # The value selects the branch, but a choose on a hidden parameter selects nothing.
            for shown in self.plans(param, fixed, stack):
                after = {**fixed, **dict(shown)}
                for tail in self._gates(rest, after, stack):
                    yield shown + tail
            return
        parameter = self.parameter(param)
        if parameter is None or parameter.access is not Access.READ_WRITE:
            found = False
            for steps in self._calculated(gate, fixed, stack):
                found = True
                after = {**fixed, **dict(steps)}
                for tail in self._gates(rest, after, stack):
                    yield steps + tail
            if not found:
                self.blocked = (
                    f"{self.label(param)!r} is set by the application, not by the user"
                    if parameter is None
                    else f"{self.label(param)!r} cannot be changed"
                )
            return
        if param in self._wanted:
            values = [self._wanted[param]]
        else:
            kept = self._kept_gates.get(param, [])
            values = [
                value
                for value in _candidates(parameter, current, [gate, *kept])
                if _passes(gate, value)
            ]
            # First those that hide nothing, but another switch may make up for the others.
            values.sort(key=lambda v: self.hides({**fixed, param: v}) is not None)
        if not values:
            self.blocked = f"no value of {self.label(param)!r} selects that part"
            return
        for shown in self.plans(param, fixed, stack):
            for value in values:
                after = {**fixed, **dict(shown), param: value}
                for tail in self._gates(rest, after, stack):
                    yield [*shown, (param, value), *tail]

    def inputs(self, param: str) -> list[str]:
        """The parameters a calculation computes ``param`` from (instance-qualified like it)."""
        local = self._ui.local_ref_id(param)
        prefix = param[: -len(local)] if param.endswith(local) else ""
        idx = self._ui.indexer
        result: list[str] = []
        sides = [
            (calc, calc.lparameters.parameter_ref_ref)
            for calc in idx.calculations_for_r(local)
        ] + [
            (calc, calc.rparameters.parameter_ref_ref)
            for calc in idx.calculations_for_l(local)
            if calc.rltransformation_func or calc.rltransformation is not None
        ]
        for _, refs in sides:
            for ref in refs:
                qualified = (
                    prefix + ref.ref_id
                    if prefix and idx.ref_owner.get(ref.ref_id) is not None
                    else ref.ref_id
                )
                if qualified != param and qualified not in result:
                    result.append(qualified)
        return result

    def all_inputs(self, params: Iterable[str]) -> list[str]:
        """The parameters ``params`` are calculated from, also through others."""
        queue, found = list(params), dict[str, None]()
        while queue:
            new = [ref for ref in self.inputs(queue.pop()) if ref not in found]
            found.update(dict.fromkeys(new))
            queue += new
        return list(found)

    def _calculated(
        self, gate: Gate, fixed: dict[str, str], stack: frozenset[str]
    ) -> Iterator[list[tuple[str, str]]]:
        """Edits of a calculation's inputs after which it gives ``gate``'s parameter a passing
        value, each found by trying the input's values on a copy of the device's state."""
        # An edit made earlier in the plan may have set an input so that it does.
        if not fixed.keys().isdisjoint(self.all_inputs([gate.param])):
            result = self._calculate(gate.param, list(fixed.items()))
            if result is not None and _passes(gate, result):
                yield []
                return
        for source in self.inputs(gate.param):
            parameter = self.parameter(source)
            if source in fixed or parameter is None:
                continue
            if parameter.access is not Access.READ_WRITE:
                continue
            for shown in islice(self.plans(source, fixed, stack | {gate.param}), 1):
                for value in (
                    [self._wanted[source]]
                    if source in self._wanted
                    else values_to_try(parameter, self.current(source))
                ):
                    steps = [*shown, (source, value)]
                    result = self._calculate(gate.param, [*fixed.items(), *steps])
                    if result is not None and _passes(gate, result):
                        yield steps

    def _calculate(self, param: str, edits: list[tuple[str, str]]) -> str | None:
        """The value ``param`` has after ``edits`` (``None``: one of them is rejected, or too many
        were tried)."""
        if param not in self._sources:
            self._sources[param] = tuple(self.all_inputs([param]))
        values = dict(edits)
        key = (param, tuple(map(values.get, self._sources[param])))
        if key not in self._computed:
            if self._trials >= _MAX_TRIALS or self._budget.trials <= 0:
                self.cut_short = True
                return None
            self._trials += 1
            self._budget.trials -= 1
            with self._ui.simulation():
                if _apply(self._ui, edits, self._budget.clock) is not None:
                    return None
                self._computed[key] = self._ui.get_value(param) or ""
        return self._computed[key]


def _unique(steps: list[tuple[str, str]]) -> list[tuple[str, str]] | None:
    """The steps without repeats, or ``None`` when one parameter needs two values."""
    seen: dict[str, str] = {}
    result: list[tuple[str, str]] = []
    for ref_id, value in steps:
        if ref_id in seen:
            if seen[ref_id] != value:
                return None
            continue
        seen[ref_id] = value
        result.append((ref_id, value))
    return result


def _instantiate_new_objects(ui: DynamicUI, before: set[str]) -> None:
    """Instantiate the group objects an edit activated, as the project does after a change: the
    device then shows the channels they belong to."""
    if not ui.instantiated_com_object_ref_ids():
        return
    for ref_id in sorted(ui.active_parameter_driven_com_object_ref_ids() - before):
        ui.set_com_obj_instance_ref(ref_id, ComObjectInstanceRef(ref_id=ref_id))


def _apply(
    ui: DynamicUI, edits: Iterable[tuple[str, str]], clock: _Clock
) -> str | None:
    """Make ``edits`` on ``ui`` one by one, as a user would: why one is rejected, else ``None``.
    These take most of the time of a search, so each looks at the ``clock``."""
    for ref_id, value in edits:
        clock.check()
        before = ui.active_parameter_driven_com_object_ref_ids()
        try:
            ui.edit_parameters([(ref_id, value)])
        except ValueError as exc:
            return str(exc)
        _instantiate_new_objects(ui, before)
    return None


def _try(
    ui: DynamicUI,
    steps: list[tuple[str, str]],
    target: str,
    value: str | None,
    clock: _Clock,
) -> tuple[dict[str, UiParameter], str | None]:
    """Apply ``steps`` (and the target's ``value``) to ``ui``: the shown parameters afterwards, and
    why the plan fails (``None`` when it shows the target)."""
    edits = [*steps, (target, value)] if value is not None else steps
    rejected = _apply(ui, edits, clock)
    if rejected is not None:
        return {}, rejected
    shown = shown_parameters(ui.ui())
    parameter = shown.get(target)
    if parameter is None:
        return shown, "the edits do not show it"
    if parameter.access is not Access.READ_WRITE:
        return shown, "it is shown read-only"
    return shown, None


class _Unreached(Exception):
    """A goal no plan reaches in the state the ones before it left."""

    def __init__(self, goal: Goal, reason: str, *, cut_short: bool = False) -> None:
        super().__init__(reason)
        self.goal = goal
        self.reason = reason
        self.cut_short = cut_short


def _shown_ref(goal: Goal, shown: Mapping[str, UiParameter]) -> str | None:
    """The ref the goal's parameter is shown with, one that can be set when it has a value."""
    return next(
        (
            ref_id
            for ref_id in goal.refs
            if ref_id in shown
            and (goal.value is None or shown[ref_id].access is Access.READ_WRITE)
        ),
        None,
    )


def _has_value(ui: DynamicUI, ref_id: str, value: str) -> bool:
    """Whether ``ref_id`` has ``value``, which a device may store in another form."""
    current = ui.get_value(ref_id)
    if current == value:
        return True
    try:
        stored = check_value(
            value,
            ui.indexer.type_of(ui.local_ref_id(ref_id)),
            text_encoding=ui.text_encoding,
        )
    except ValueError:
        return False
    return current == stored


class _Search:
    """Reaches goals one after the other on a copy of the device's state."""

    def __init__(self, ui: DynamicUI, placements: dict[str, list[Placement]]) -> None:
        self._ui = ui
        self._placements = placements

    def reach(self, goals: Sequence[Goal], budget: _Budget) -> list[tuple[str, str]]:
        """The edits that reach ``goals`` in this order; a parameter can be edited more than
        once. Raises :class:`_Unreached`."""
        ui = self._ui
        wanted = {
            ref_id: goal.value
            for goal in goals
            if goal.value is not None
            for ref_id in goal.refs
        }
        edits: list[tuple[str, str]] = []
        turns = Counter[Goal]()
        # Those that had their turn, and are kept shown from then on.
        done = dict[Goal, None]()
        with ui.simulation():
            while True:
                shown = shown_parameters(ui.ui())
                # The value of one that had its turn may be calculated anew by each other edit:
                # it is set again at the end.
                goal = next((g for g in goals if g not in done), None) or next(
                    (g for g in goals if not self._reached(g, shown)), None
                )
                if goal is None:
                    return edits
                ref_id = _shown_ref(goal, shown)
                turns[goal] += 1
                budget.clock.check()
                if turns[goal] > _MAX_TURNS:
                    raise _Unreached(
                        goal,
                        "another edit hides it"
                        if ref_id is None
                        else f"its value becomes {ui.get_value(ref_id)!r}",
                    )
                if ref_id is None:
                    kept = [g for g in done if _shown_ref(g, shown) is not None]
                    edits += self._show(goal, wanted, kept, budget)
                    continue
                if goal.value is not None:
                    edit = [(ref_id, goal.value)]
                    needed = not _has_value(ui, ref_id, goal.value)
                    # One that is there may still be a value a user cannot set, so it is tried.
                    with nullcontext() if needed else ui.simulation():
                        rejected = _apply(ui, edit, budget.clock)
                    if rejected is not None:
                        raise _Unreached(goal, rejected)
                    if needed:
                        edits += edit
                done[goal] = None

    def _reached(self, goal: Goal, shown: Mapping[str, UiParameter]) -> bool:
        ref_id = _shown_ref(goal, shown)
        return ref_id is not None and (
            goal.value is None or _has_value(self._ui, ref_id, goal.value)
        )

    def _show(
        self,
        goal: Goal,
        wanted: Mapping[str, str],
        reached: Sequence[Goal],
        budget: _Budget,
    ) -> list[tuple[str, str]]:
        """Make and return the edits that show ``goal`` and keep ``reached`` shown."""
        ui = self._ui
        # One that may be shown under another ref too needs no certain gates.
        kept = [other.refs[0] for other in reached if len(other.refs) == 1]
        hidden: str | None = None
        planner = _Planner(ui, self._placements, wanted, kept, budget)
        failure: str | None = None
        for ref_id in goal.refs:
            candidates: list[list[tuple[str, str]]] = []
            for steps in islice(planner.plans(ref_id, {}, frozenset()), _MAX_PLANS):
                unique = _unique(steps)
                if unique is None or unique in candidates:
                    continue
                if (ref := planner.hides(dict(unique))) is not None:
                    hidden = ref
                else:
                    candidates.append(unique)
            if len(candidates) > _MAX_TRIES:
                planner.cut_short = True
            for steps in sorted(candidates, key=len)[:_MAX_TRIES]:
                with ui.simulation():
                    shown, failure = _try(ui, steps, ref_id, goal.value, budget.clock)
                    if failure is None:
                        lost = [o for o in reached if _shown_ref(o, shown) is None]
                        if lost:
                            hidden = lost[0].refs[0]
                            failure = f"{planner.name(hidden)} is not shown with it"
                if failure is None:
                    _apply(ui, steps, budget.clock)
                    return steps
        raise _Unreached(
            goal,
            planner.conflict
            or failure
            or (hidden and f"{planner.name(hidden)} is not shown with it")
            or planner.blocked
            or "it is not a parameter of this device",
            cut_short=planner.cut_short,
        )

    def holds(
        self, edits: Iterable[tuple[str, str]], goals: Sequence[Goal], clock: _Clock
    ) -> dict[str, UiParameter] | None:
        """The shown parameters after ``edits``, or ``None`` when they do not reach ``goals``."""
        ui = self._ui
        with ui.simulation():
            if _apply(ui, edits, clock) is not None:
                return None
            shown = shown_parameters(ui.ui())
            for goal in goals:
                if not self._reached(goal, shown):
                    return None
        return shown


def _each_once(
    edits: list[tuple[str, str]],
    goals: Sequence[Goal],
    shown: Mapping[str, UiParameter],
) -> Iterator[list[tuple[str, str]]]:
    """``edits`` with each parameter set once, to its last value: where it was set first, else
    where it was set last. ``edits`` themselves come last."""
    last = dict(edits)
    # Set before the parameter was shown under another ref.
    for goal in goals:
        target = _shown_ref(goal, shown)
        for ref_id in goal.refs:
            if ref_id != target:
                last.pop(ref_id, None)
    for order in (edits, edits[::-1]):
        refs = [ref_id for ref_id in dict(order) if ref_id in last]
        yield [(r, last[r]) for r in (refs if order is edits else reversed(refs))]
    yield edits


def plan_goals(
    ui: DynamicUI, goals: Sequence[Goal], *, limit: float | None = None
) -> GoalsPlan:
    """The edits that show the parameters of all ``goals`` on ``ui``'s device together, each with
    its value when it has one. The order of the goals does not matter. A parameter that is shown
    and has its value gets no edit, unless another edit takes that back.

    Raises :class:`ActivationError` when no plan does, naming every goal that cannot be reached
    (the parameter is unknown, never shown to users, behind a parameter the application sets
    itself, or every plan tried fails on the copy of the device's state), or why they cannot be
    reached together. A search that takes longer than ``limit`` seconds is stopped with that error
    too, for a caller that holds up a window. ``ui`` is left as it was."""
    before = shown_parameters(ui.ui())
    values: dict[str, str] = {}
    for goal in goals:
        for ref_id in goal.refs if goal.value is not None else ():
            assert goal.value is not None
            if values.setdefault(ref_id, goal.value) != goal.value:
                raise ActivationError(
                    f"{ref_id} is asked to be both {values[ref_id]!r} and {goal.value!r}"
                )
    clock = _Clock(limit)
    budget = _Budget(clock)
    placements = _explore(ui)
    search = _Search(ui, placements)
    missing = [g for g in goals if placements.keys().isdisjoint(g.refs)]
    while 0 < len(missing) < len(goals):
        # Others may make them: the number of channels decides which of them there are.
        rest = [g for g in goals if g not in missing]
        try:
            edits = search.reach(_in_order(ui, placements, rest, clock), budget)
        except _Unreached:
            break
        with ui.simulation():
            _apply(ui, edits, clock)
            placements.update(_explore(ui))
        before_it = missing
        missing = [g for g in missing if placements.keys().isdisjoint(g.refs)]
        if len(missing) == len(before_it):
            break
    planner = _Planner(ui, placements, {}, (), budget)
    order = _in_order(ui, placements, goals, clock)
    moved = set[Goal]()
    while True:
        try:
            edits = search.reach(order, budget)
            break
        except _Unreached as exc:
            if len(order) == 1:
                name = repr(planner.label(exc.goal.refs[0]))
                raise ActivationError(_not_shown(name, exc)) from exc
            if exc.goal in moved:
                all_checked = _check_alone(search, planner, order, clock)
                raise ActivationError(
                    (
                        "no plan for all of them was found within the limits of the search, "
                        "plan fewer at a time: "
                        if exc.cut_short or not all_checked
                        else "these cannot be set together: "
                    )
                    + f"{planner.name(exc.goal.refs[0])}: {exc.reason}"
                ) from exc
            # The ones before it may be shown in a way that leaves room for it.
            moved.add(exc.goal)
            order = [exc.goal, *(goal for goal in order if goal != exc.goal)]
    after = before
    if edits:
        with ui.simulation():
            _apply(ui, edits, _Clock(None))
            after = shown_parameters(ui.ui())
        try:
            for steps in _each_once(edits, order, after):
                if (found := search.holds(steps, order, clock)) is not None:
                    edits, after = steps, found
                    break
        except OutOfTime:
            pass  # They reach the goals, only with some set more than once.
    targets = tuple(_shown_ref(goal, after) or goal.refs[0] for goal in goals)
    return _plan(planner, targets, edits, before, after)


def _explore(ui: DynamicUI) -> dict[str, list[Placement]]:
    """Every place of each parameter in the tree."""
    placements: dict[str, list[Placement]] = {}
    for placement in ui.explore_parameters():
        placements.setdefault(placement.parameter.ref_id, []).append(placement)
    return placements


def _in_order(
    ui: DynamicUI,
    placements: dict[str, list[Placement]],
    goals: Iterable[Goal],
    clock: _Clock,
) -> list[Goal]:
    """``goals``, each once: the switches among them first, with what they are calculated from, as
    they decide what else is shown. Last those that only have to be shown and are: they may be
    shown at another place then."""
    planner = _Planner(ui, placements, {}, (), _Budget(clock))
    first = {g.param for ps in placements.values() for p in ps for g in p.gates}
    first.update(planner.all_inputs(first))
    return sorted(
        dict.fromkeys(goals),
        key=lambda goal: (
            goal.value is None and _shown_ref(goal, planner.shown) is not None,
            first.isdisjoint(goal.refs),
        ),
    )


def _not_shown(name: str, exc: _Unreached) -> str:
    more = " (not every way was tried)" if exc.cut_short else ""
    return f"{name} cannot be shown: {exc.reason}{more}"


def _check_alone(
    search: _Search, planner: _Planner, goals: Sequence[Goal], clock: _Clock
) -> bool:
    """Raise :class:`ActivationError` naming the goals that cannot even be reached alone. Whether
    there was the time to check all."""
    failed: list[str] = []
    for goal in goals:
        try:
            search.reach([goal], _Budget(clock))
        except OutOfTime:
            if not failed:
                return False
            failed.append("there was no time to check the others")
            break
        except _Unreached as exc:
            failed.append(_not_shown(planner.name(goal.refs[0]), exc))
    if failed:
        raise ActivationError("; ".join(failed))
    return True


def _plan(
    planner: _Planner,
    targets: tuple[str, ...],
    edits: list[tuple[str, str]],
    before: dict[str, UiParameter],
    after: dict[str, UiParameter],
) -> GoalsPlan:
    steps: list[PlanStep] = []
    for ref_id, value in edits:
        parameter = after.get(ref_id) or planner.parameter(ref_id)
        assert parameter is not None
        steps.append(
            PlanStep(
                ref_id,
                value,
                parameter,
                planner.sections(ref_id),
                planner.label(ref_id),
            )
        )
    edited = {ref_id for ref_id, _ in edits} | set(targets)
    return GoalsPlan(
        targets,
        tuple(planner.label(ref_id) for ref_id in targets),
        tuple(steps),
        tuple(r for r in after if r not in before and r not in edited),
        tuple(r for r in before if r not in after and r not in edited),
    )
