"""ParameterCalculation and ParameterValidation execution."""

from __future__ import annotations

import functools
import json
import logging
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import islice
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.namespaces.intermediate.parameter_calculation_t import (
    ParameterCalculation,
)
from xknxeditor.namespaces.intermediate.parameter_calculation_t_language import (
    ParameterCalculationLanguage,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_float import (
    ParameterTypeTypeFloat,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_number import (
    ParameterTypeTypeNumber,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_restriction import (
    ParameterTypeTypeRestriction,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_text import (
    ParameterTypeTypeText,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_time import (
    ParameterTypeTypeTime,
)

from ...script import (
    CalculationError,
    ParameterValidationError,
    ScriptAborted,
    ScriptContext,
    ScriptError,
)
from ...script.literal import parse_literal
from ...script.values import (
    ScriptValueError,
    coerce_script_value,
    to_js,
    to_vbscript,
)

if TYPE_CHECKING:
    from ...script.compat.runtime import JScriptEnv
    from ...script.sandbox import AbortToken
    from ..application_indexer import ApplicationIndexer

log = logging.getLogger(__name__)
# Calculation failures already logged (calculation id, error): a product's broken calculation
# fails again on every recalculation (each recovery round, each edit), logged once.
_failures_logged: set[tuple[str, str]] = set()

ChangeSet = dict[str, tuple[str | None, str | None]]

# Calculations and validations run synchronously on an edit and cannot be canceled by the user, so a
# runaway script is stopped by this wall-clock limit (enforced via the immutable loop-abort hook).
_SCRIPT_DEADLINE = 5.0

_IDENT = re.compile(r"^[A-Za-z_$][\w$]*$")


@dataclass
class Journal:
    """Values written during one change, with their previous explicit values."""

    read: Callable[[str], str | None]
    explicit: Callable[[str], str | None]
    write: Callable[[str, str | None], None]
    before: dict[str, tuple[str | None, str | None]] = field(
        default_factory=dict[str, tuple[str | None, str | None]]
    )
    # Told the ref of each value set, once it is written.
    on_set: Callable[[str], None] | None = None
    # The values a module instance got as its own: a change also where it showed the same.
    own: set[str] = field(default_factory=set[str])

    def set(self, ref_id: str, value: str) -> None:
        if ref_id not in self.before:
            self.before[ref_id] = (self.read(ref_id), self.explicit(ref_id))
        self.write(ref_id, value)
        if self.on_set is not None:
            self.on_set(ref_id)

    def note(self, ref_id: str, old: str | None, explicit: str | None) -> None:
        """Record a value the change wrote without the journal (an Assign), with its value
        (``old``) and explicit value before the change; a value journaled already keeps
        what it had before."""
        self.before.setdefault(ref_id, (old, explicit))

    def rollback(self) -> None:
        for ref_id, (_, explicit) in reversed(self.before.items()):
            self.write(ref_id, explicit)
        self.before.clear()
        self.own.clear()

    def changes(self) -> ChangeSet:
        out: ChangeSet = {}
        for ref_id, (old, _) in self.before.items():
            new = self.read(ref_id)
            if new != old or ref_id in self.own:
                out[ref_id] = (old, new)
        return out


@dataclass
class CalculationScope:
    """Parameter access inside the scope (application or module instance) of a change."""

    get: Callable[[str], str | None]
    qualify: Callable[[str], str]
    locale: str | None = None
    text_encoding: str = "latin-1"
    # The module definition of the instance the scope is (None: the application's scope), and the
    # scopes of the instances of a module definition inside it.
    module: str | None = None
    instances: Callable[[str], Sequence[CalculationScope]] | None = None
    # For one of ``instances``: whether an output has a value of its own there (or is none of the
    # instance's), and whether the instance is there now. One that is not (its values wait
    # for it to come back) only takes a new value for one of its own, and rejects none.
    has_own: Callable[[str], bool] | None = None
    there: bool = True


def _instances(
    idx: ApplicationIndexer, calc: ParameterCalculation, scope: CalculationScope
) -> Sequence[CalculationScope]:
    """The scopes of the module instances ``calc`` is run for after a change in ``scope``, the
    one around them: a calculation of a module definition is one of each of its instances."""
    owner = idx.calculation_owner.get(calc.id)
    if owner is None or owner == scope.module or scope.instances is None:
        return ()
    return scope.instances(owner)


def _alias(idx: ApplicationIndexer, pr: Any) -> str:
    return pr.alias_name or idx.parameter_name(pr.ref_id) or pr.ref_id


def _as_dict(value: object) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _context_object(text: str | None, calc_id: str) -> dict[str, Any]:
    if not text:
        return {}
    try:
        value = parse_literal(text)
    except ValueError:
        log.warning("invalid transformation parameters in %s: %r", calc_id, text)
        return {}
    return _as_dict(value)


def run_calculations(
    idx: ApplicationIndexer,
    local_ref: str,
    scope: CalculationScope,
    journal: Journal,
    env: JScriptEnv | None,
    *,
    raise_errors: bool,
    abort: AbortToken | None = None,
) -> None:
    """Run the calculation plan a change of ``local_ref`` triggers."""
    run_calculations_many(
        idx, (local_ref,), scope, journal, env, raise_errors=raise_errors, abort=abort
    )


def run_calculations_many(
    idx: ApplicationIndexer,
    local_refs: Iterable[str],
    scope: CalculationScope,
    journal: Journal,
    env: JScriptEnv | None,
    *,
    raise_errors: bool,
    abort: AbortToken | None = None,
    stored: Collection[str] | None = None,
    report: bool = True,
    unmatched: list[Unmatched] | None = None,
) -> None:
    """Run the union calculation plan of a batch of changed parameters, each calculation once.

    Without ``raise_errors`` a failing calculation is logged (not with ``report`` false: the
    values it runs from are a guess), and an output it computes that its parameter does not
    take is left out (the other outputs are written). ``stored``: those of
    ``local_refs`` whose values were read from a device (and are downloaded); where the RL
    transformation of a calculation they are on the R side of does not give L values its LR
    transformation gives them back from, such L values are searched (see :func:`_match_stored`).
    Stored values no L values give back are logged, or collected in ``unmatched`` (for
    :func:`report_unmatched`) where given: a search of a device's settings tries values that
    are not the device's."""
    refs = tuple(dict.fromkeys(local_refs))
    # The stored values a calculation of the plan gives back, and those another one does not.
    given: set[str] = set()
    pending: list[tuple[ParameterCalculation, list[str]]] = []
    for calc, direction in idx.calculation_plan_many(refs):
        # What the RL transformation fails to compute is searched for below: not a failure yet.
        matching = stored is not None and direction == "RL"
        # Each instance keeps the result as a value of its own, as ETS stores it. One made
        # later takes that of the definition, computed in ``scope`` below. The values read
        # from a device are those of its instances already.
        instances = () if stored is not None else _instances(idx, calc, scope)
        for instance in instances:
            try:
                _run_one(
                    idx,
                    calc,
                    direction,
                    instance,
                    journal,
                    env,
                    abort,
                    strict=raise_errors and instance.there,
                    report=report and instance.there,
                )
            except CalculationError as exc:
                if raise_errors and instance.there:
                    raise
                if report and instance.there:
                    _log_failure(calc.id, exc)
        if instances and scope.module is not None:
            # The definition's value counts in the whole application: a result of the
            # submodules of one module is none for those of the others.
            continue
        try:
            _run_one(
                idx,
                calc,
                direction,
                scope,
                journal,
                env,
                abort,
                strict=raise_errors,
                report=report and not matching,
            )
        except CalculationError as exc:
            if raise_errors:
                raise
            if report and not matching:
                _log_failure(calc.id, exc)
        if stored is None or not matching:
            continue
        try:
            not_given = _match_stored(idx, calc, stored, scope, journal, env, abort)
        except CalculationError as exc:
            _log_failure(calc.id, exc)
            continue
        given.update(
            pr.ref_id
            for pr in calc.rparameters.parameter_ref_ref
            if pr.ref_id in stored and pr.ref_id not in not_given
        )
        # A setting the user edits holds a value of their own (one entered there, which the
        # calculation computes the others from, not the other way round), and a setting at
        # its default one no settings give (the product's defaults do not agree; a device
        # keeps it until a setting it is computed from is edited): no fault.
        missing = [
            ref
            for ref in not_given
            if not edited_by_user(idx, ref)
            and not _same_value(scope.get(ref) or "", idx.default_value(ref) or "")
        ]
        if missing and report:
            pending.append((calc, missing))
    for calc, missing in pending:
        # One another calculation gives back is computed by that one (a copy of a setting
        # another mode shows): no fault either.
        missing = [ref for ref in missing if ref not in given]
        if not missing:
            continue
        found = Unmatched(
            f"parameter calculation {calc.id} gives no settings for the stored values "
            + ", ".join(f"{ref}={scope.get(ref)}" for ref in missing),
            tuple(scope.qualify(ref) for ref in missing),
        )
        if unmatched is not None:
            unmatched.append(found)
        else:
            report_unmatched((found,))


@dataclass(frozen=True, slots=True)
class Unmatched:
    """Stored values of a calculation no settings give back (see
    :func:`run_calculations_many`): what to tell, and the param-refs (module instances'
    qualified)."""

    message: str
    refs: tuple[str, ...]


def edited_by_user(idx: ApplicationIndexer, local_ref: str) -> bool:
    """Whether the user edits ``local_ref`` (its access is to read and write)."""
    ref = idx.parameter_refs.get(local_ref)
    parameter = idx.parameters.get(ref.ref_id) if ref is not None else None
    access = getattr(ref, "access", None) or getattr(parameter, "access", None)
    return access is None or access is Access.READ_WRITE


def report_unmatched(found: Iterable[Unmatched]) -> None:
    """Log the stored values no settings give back that :func:`run_calculations_many` collected
    (each message once)."""
    for item in found:
        if ("", item.message) not in _failures_logged:
            _failures_logged.add(("", item.message))
            log.warning("%s", item.message)


def _log_failure(calc_id: str, exc: CalculationError) -> None:
    if (calc_id, str(exc)) not in _failures_logged:
        _failures_logged.add((calc_id, str(exc)))
        log.warning("parameter calculation %s failed", calc_id, exc_info=exc)


def _run_one(
    idx: ApplicationIndexer,
    calc: ParameterCalculation,
    direction: str,
    scope: CalculationScope,
    journal: Journal,
    env: JScriptEnv | None,
    abort: AbortToken | None,
    *,
    strict: bool = True,
    report: bool = True,
) -> None:
    computed = _compute(idx, calc, direction, scope, env, abort)
    if computed is not None:
        _write_outputs(
            idx,
            calc,
            direction,
            computed,
            scope,
            journal,
            strict=strict,
            report=report,
        )


def _sides(calc: ParameterCalculation, direction: str) -> tuple[list[Any], list[Any]]:
    """The input and output ParameterRefRefs of ``calc`` in ``direction``."""
    left = calc.lparameters.parameter_ref_ref
    right = calc.rparameters.parameter_ref_ref
    return (left, right) if direction == "LR" else (right, left)


def _compute(
    idx: ApplicationIndexer,
    calc: ParameterCalculation,
    direction: str,
    scope: CalculationScope,
    env: JScriptEnv | None,
    abort: AbortToken | None,
    trial: Mapping[str, str] | None = None,
) -> dict[str, Any] | None:
    """What ``calc`` computes in ``direction``, by output alias (None: no code for it), with the
    values of ``trial`` (by local ref) in place of the current ones.

    The code sees nothing but the values of its parameters (and the product's script and
    messages), so what it computed from the same values is computed once per application (with
    the script environment of the system, ``env`` None); a search of a device's settings runs the
    same calculations on the same values again and again."""

    def get(ref_id: str) -> str | None:
        if trial is not None and ref_id in trial:
            return trial[ref_id]
        return scope.get(ref_id)

    ins, outs = _sides(calc, direction)
    if env is not None:
        return _compute_now(idx, calc, direction, scope, env, abort, get)
    key = (
        _COMPUTED,
        calc.id,
        direction,
        scope.locale,
        tuple(get(pr.ref_id) for pr in ins),
        tuple(get(pr.ref_id) for pr in outs),
    )
    results = idx.calculation_results
    found = results.get(key, _NOT_COMPUTED)
    if found is not _NOT_COMPUTED:
        cached = cast("dict[str, Any] | None", found)
        return dict(cached) if cached is not None else None
    computed = _compute_now(idx, calc, direction, scope, env, abort, get)
    if len(results) >= _MAX_RESULTS:
        results.clear()
    results[key] = dict(computed) if computed is not None else None
    return computed


# Marks the results of _compute among the calculation results an indexer keeps, and stands
# for one not computed yet.
_COMPUTED = "_compute"
_NOT_COMPUTED = object()


def _compute_now(
    idx: ApplicationIndexer,
    calc: ParameterCalculation,
    direction: str,
    scope: CalculationScope,
    env: JScriptEnv | None,
    abort: AbortToken | None,
    get: Callable[[str], str | None],
) -> dict[str, Any] | None:
    """:func:`_compute`, run: the values of the parameters read with ``get``."""
    lr = direction == "LR"
    ins, outs = _sides(calc, direction)
    if calc.language == ParameterCalculationLanguage.VBSCRIPT:
        code = calc.lrtransformation if lr else calc.rltransformation
        if not code:
            return None
        return _run_vbscript(idx, calc, code, ins, outs, get, scope.locale, abort)
    func = calc.lrtransformation_func if lr else calc.rltransformation_func
    inline = calc.lrtransformation if lr else calc.rltransformation
    params = (
        calc.lrtransformation_parameters if lr else calc.rltransformation_parameters
    )
    inputs = {
        _alias(idx, pr): to_js(get(pr.ref_id), idx.type_of(pr.ref_id)) for pr in ins
    }
    output = {
        _alias(idx, pr): to_js(get(pr.ref_id), idx.type_of(pr.ref_id)) for pr in outs
    }
    host = {"a.message": idx.message_text}
    jscript: Any = env if env is not None else True
    try:
        if func:
            ctx = ScriptContext(
                script=idx.script or "",
                get_message=True,
                host=host,
                jscript=jscript,
                abort=abort,
                values=idx.message_values(),
                deadline=_SCRIPT_DEADLINE,
            )
            result = ctx.invoke(
                func, [inputs, output, _context_object(params, calc.id)], readback=[1]
            )
            return _as_dict(result.readback[0])
        if inline:
            return _run_inline(
                inline, inputs, output, host, jscript, abort, idx.message_values()
            )
        return None
    except ScriptAborted:
        raise
    except ScriptError as exc:
        raise CalculationError(exc.message, calculation_id=calc.id) from exc


def _run_vbscript(
    idx: ApplicationIndexer,
    calc: ParameterCalculation,
    code: str,
    ins: list[Any],
    outs: list[Any],
    get: Callable[[str], str | None],
    locale: str | None,
    abort: AbortToken | None,
) -> dict[str, Any]:
    """Run inline VBScript code; the aliases are its variables, the outputs hold their current
    values when it starts."""
    # Only now: few applications calculate with VBScript.
    from ...script.vbscript import culture_for, run_script

    inputs = {
        _alias(idx, pr): to_vbscript(get(pr.ref_id), idx.type_of(pr.ref_id))
        for pr in ins
    }
    current = {
        _alias(idx, pr): to_vbscript(get(pr.ref_id), idx.type_of(pr.ref_id))
        for pr in outs
    }
    try:
        return run_script(
            code,
            inputs,
            current,
            culture=culture_for(locale),
            abort=abort,
            deadline=_SCRIPT_DEADLINE,
        )
    except ScriptAborted:
        raise
    except ScriptError as exc:
        raise CalculationError(exc.message, calculation_id=calc.id) from exc


def _coerced_outputs(
    idx: ApplicationIndexer,
    calc: ParameterCalculation,
    direction: str,
    computed: Mapping[str, Any],
    scope: CalculationScope,
) -> dict[str, str | CalculationError]:
    """The computed outputs as values of their parameters, by local ref; the error for a value
    its parameter does not take."""
    result: dict[str, str | CalculationError] = {}
    for pr in _sides(calc, direction)[1]:
        alias = _alias(idx, pr)
        if alias not in computed or computed[alias] is None:
            continue
        try:
            result[pr.ref_id] = coerce_script_value(
                computed[alias],
                idx.type_of(pr.ref_id),
                locale=scope.locale,
                text_encoding=scope.text_encoding,
            )
        except ScriptValueError as exc:
            result[pr.ref_id] = CalculationError(exc.message, calculation_id=calc.id)
        except ValueError as exc:
            result[pr.ref_id] = CalculationError(str(exc), calculation_id=calc.id)
    return result


def _write_outputs(
    idx: ApplicationIndexer,
    calc: ParameterCalculation,
    direction: str,
    computed: Mapping[str, Any],
    scope: CalculationScope,
    journal: Journal,
    *,
    strict: bool = True,
    report: bool = True,
) -> None:
    """Coerce the computed outputs to their parameter types and write the changed ones, one
    after another in the order the calculation lists them.

    ``strict``: an output its parameter does not take fails the calculation; the outputs listed
    before it are written. Otherwise that output is left out (logged with ``report``), and the
    others are written."""
    values = _coerced_outputs(idx, calc, direction, computed, scope)
    for ref_id, value in values.items():
        own = scope.has_own is None or scope.has_own(ref_id)
        if not own and not scope.there:
            continue
        if isinstance(value, CalculationError):
            if strict:
                raise value
            if report:
                _log_failure(calc.id, value)
        elif value != scope.get(ref_id) or not own:
            # Without a value of its own, the instance would show the definition's.
            qualified = scope.qualify(ref_id)
            journal.set(qualified, value)
            if not own:
                journal.own.add(qualified)


# Most values tried for one L parameter in the search of _match_stored, and most results it
# keeps for the next search.
_MAX_CANDIDATES = 256
_MAX_RESULTS = 100_000
# Fewer other values than this make a parameter one the search of _match_stored also tries
# together with another such one (switches, choices).
_PAIR_CANDIDATES = 8
# Most pairs of values that search tries for one calculation at a time.
_PAIR_TRIALS = 64
# Most rounds of that search over every setting in turn (see search_singles).
_SINGLE_ROUNDS = 8
# The most pairs of values of two settings that change an R value not given back tried
# together, of one such pair of settings and for one calculation at a time (see search_joint).
_JOINT_PAIR = 1024
_JOINT_TRIALS = 2048


def _match_stored(
    idx: ApplicationIndexer,
    calc: ParameterCalculation,
    stored: Collection[str],
    scope: CalculationScope,
    journal: Journal,
    env: JScriptEnv | None,
    abort: AbortToken | None,
) -> list[str]:
    """Set the L parameters of ``calc`` to values its LR transformation gives the ``stored`` R
    values back from, where the current L values (what its RL transformation computed) do not.

    A product may have no RL transformation, or one that is not the inverse of the LR one a
    download writes the R values with. Each L parameter that changes one of the R values not
    given back (seen by trying two other values of it) is tried with every value of its domain,
    when that is small, else with the value the RL transformation computes brought into its
    range and the values found by halving the range (see :func:`_ends`); the value that gives
    the most R values back is taken when it gives more than before. Where that leaves R values not given back, two L parameters with few values
    each are tried together (two switches that both have to be on for a time to be downloaded),
    and the single ones again after them. An R value no L value gives back (one the product
    cannot download) is left as it is; those are returned. The R values not ``stored`` take
    what the LR transformation computes from the L values, as an edit of them would set them."""
    if not (calc.lrtransformation_func or calc.lrtransformation):
        return []
    targets: dict[str, str] = {}
    for pr in calc.rparameters.parameter_ref_ref:
        value = scope.get(pr.ref_id)
        if pr.ref_id in stored and value is not None:
            targets[pr.ref_id] = value
    if not targets:
        return []

    sides = [
        pr.ref_id
        for pr in (
            *calc.lparameters.parameter_ref_ref,
            *calc.rparameters.parameter_ref_ref,
        )
    ]

    def evaluate(trial: Mapping[str, str]) -> dict[str, str | CalculationError]:
        key = (
            calc.id,
            scope.locale,
            tuple(trial.get(ref, scope.get(ref)) for ref in sides),
        )
        cached = idx.calculation_results.get(key)
        if cached is None:
            computed = _compute(idx, calc, "LR", scope, env, abort, trial)
            cached = _coerced_outputs(idx, calc, "LR", computed or {}, scope)
            if len(idx.calculation_results) >= _MAX_RESULTS:
                idx.calculation_results.clear()
            idx.calculation_results[key] = cached
        return cast("dict[str, str | CalculationError]", cached)

    def given_back(got: Mapping[str, str | CalculationError]) -> set[str]:
        return {
            ref
            for ref, want in targets.items()
            if isinstance(value := got.get(ref), str) and _same_value(value, want)
        }

    def write_unstored(got: Mapping[str, str | CalculationError]) -> None:
        # The R values not read follow the L values, as an edit of them sets them (a switch
        # computed from them that shows or hides other settings).
        for ref, value in got.items():
            if (
                ref not in stored
                and isinstance(value, str)
                and not _same_value(value, scope.get(ref) or "")
            ):
                journal.set(scope.qualify(ref), value)

    current: dict[str, str] = {}
    for pr in calc.lparameters.parameter_ref_ref:
        value = scope.get(pr.ref_id)
        if value is not None:
            current[pr.ref_id] = value
    base = evaluate(current)
    matched = given_back(base)
    if matched == set(targets):
        write_unstored(base)
        return []
    chosen = dict(current)
    computed_back: dict[str, Any] | None = None

    def computed_back_of(ref: str) -> float | None:
        """What the RL transformation computes for ``ref``, a number its type may not take
        (a time rounded up past the longest one)."""
        nonlocal computed_back
        if computed_back is None:
            try:
                computed_back = _compute(idx, calc, "RL", scope, env, abort) or {}
            except CalculationError:
                computed_back = {}
        pr = next(p for p in calc.lparameters.parameter_ref_ref if p.ref_id == ref)
        return _number(computed_back.get(_alias(idx, pr)))

    def range_candidates(
        ref: str, steps: _Steps, missing: Collection[str]
    ) -> list[str]:
        """Values of ``ref`` from a range too large to try one by one: what the RL
        transformation computes, brought into the range, and for each R value not given back,
        the first and the last value giving it back (the one nearer that first), searched by
        halving where the R value rises or falls with ``ref``."""
        near = computed_back_of(ref)
        if near is None:
            near = _number(chosen[ref])
        start = steps.nearest(near) if near is not None else 0
        found = [steps.value(start)]
        for target in missing:
            want = _number(targets[target])
            if want is None:
                continue

            def at(index: int, target: str = target) -> float | None:
                got = evaluate({**chosen, ref: steps.value(index)}).get(target)
                return _number(got) if isinstance(got, str) else None

            ends = _ends(at, steps.count, want)
            if ends is not None:
                found.extend(
                    steps.value(index)
                    for index in sorted(
                        dict.fromkeys(ends), key=lambda i: abs(i - start)
                    )
                )
        return [v for v in dict.fromkeys(found) if not _same_value(v, chosen[ref])]

    # An R value at its default can be one no settings give (the product's defaults do not
    # agree): no setting is moved towards it.
    at_default = {
        ref
        for ref, value in targets.items()
        if _same_value(value, idx.default_value(ref) or "")
    }

    def distance(got: Mapping[str, str | CalculationError]) -> float:
        """How far the numbers ``got`` are from the R values not given back yet."""
        total = 0.0
        for ref in set(targets) - matched - at_default:
            value, want = got.get(ref), _number(targets[ref])
            number = _number(value) if isinstance(value, str) else None
            if number is not None and want is not None:
                total += abs(number - want)
        return total

    def passes(got: Mapping[str, str | CalculationError]) -> bool:
        """Whether ``got`` passes an R value not given back yet that ``base`` is on the other
        side of (more minutes than the stored time has, which no seconds take back)."""
        for ref in set(targets) - matched - at_default:
            want = _number(targets[ref])
            now, then = base.get(ref), got.get(ref)
            before = _number(now) if isinstance(now, str) else None
            after = _number(then) if isinstance(then, str) else None
            if want is None or before is None or after is None or after == want:
                continue
            if (before < want) != (after < want):
                return True
        return False

    def search_singles(passing: bool) -> bool:
        """Each setting in turn at the value that gives the most R values back; where none
        gives more back, at the value whose R values come nearest those not given back, keeping
        those given back (several settings that only together give a value back: bits of one
        byte, the minutes, seconds and milliseconds of a time), without ``passing`` one that
        does not pass them first. Whether a setting changed."""
        nonlocal matched, base
        changed = False
        for ref in current:
            kind = idx.type_of(ref)
            candidates = _candidates(kind, chosen[ref])
            steps = None if candidates else _range_of(kind)
            text = isinstance(kind, ParameterTypeTypeText)
            if not candidates and steps is None and not text:
                continue
            missing = set(targets) - matched
            affects = set[str]()
            if text:
                # The longest text the type takes fills every value it is stored in.
                longest = max(1, getattr(kind, "size_in_bit", 8) // 8)
                probes: tuple[str, ...] = ("A", "B" * longest)
            elif steps is None:
                probes = (candidates[0], candidates[-1])
            else:
                probes = (steps.value(0), steps.value(steps.count))
            for probe in dict.fromkeys(probes):
                got = evaluate({**chosen, ref: probe})
                affects |= {r for r in targets if str(got.get(r)) != str(base.get(r))}
            if not affects & missing:
                continue
            if steps is not None:
                candidates = range_candidates(ref, steps, sorted(affects & missing))
            elif text:
                candidates = [
                    t
                    for t in _texts_of(
                        idx,
                        [r for r in _sides(calc, "LR")[1] if r.ref_id in affects],
                        targets,
                    )
                    if t != chosen[ref]
                ]
            best, best_matched, nearest = chosen[ref], matched, distance(base)
            for candidate in candidates:
                got = evaluate({**chosen, ref: candidate})
                same = given_back(got)
                if len(same) > len(best_matched):
                    best, best_matched, nearest = candidate, same, distance(got)
                elif (
                    same == best_matched
                    and same >= matched
                    and (near := distance(got)) < nearest
                    and (passing or not passes(got))
                ):
                    best, nearest = candidate, near
            if best != chosen[ref]:
                chosen[ref] = best
                matched = best_matched
                base = evaluate(chosen)
                changed = True
                if matched == set(targets):
                    return True
        return changed

    def search_pairs() -> bool:
        """Two settings with few values each that change the R values only together (two
        switches that both have to be on), tried together: whether a pair gives more back."""
        nonlocal matched, base
        few = [
            (ref, candidates)
            for ref in current
            if (candidates := _candidates(idx.type_of(ref), chosen[ref]))
            and len(candidates) < _PAIR_CANDIDATES
        ]
        best: tuple[tuple[str, str], tuple[str, str]] | None = None
        best_matched = matched
        pairs = (
            ((first, a), (second, b))
            for n, (first, first_values) in enumerate(few)
            for second, second_values in few[n + 1 :]
            for a in first_values
            for b in second_values
        )
        # A calculation over many such settings (a channel's worth of switches) is not
        # searched pair by pair: each trial runs its script.
        for pair in islice(pairs, _PAIR_TRIALS):
            same = given_back(evaluate({**chosen, **dict(pair)}))
            if len(same) > len(best_matched):
                best, best_matched = pair, same
        if best is None:
            return False
        for ref, value in best:
            chosen[ref] = value
        matched = best_matched
        base = evaluate(chosen)
        return True

    def search_joint() -> bool:
        """Two settings that each change an R value not given back, with up to
        ``_JOINT_PAIR`` pairs of values, tried together (the low and the high bits of one byte,
        the minutes and the seconds of a time): whether a pair gives more back, keeping those
        given back."""
        nonlocal matched, base
        missing = set(targets) - matched
        movers: list[tuple[str, list[str]]] = []
        for ref in current:
            candidates = _candidates(idx.type_of(ref), chosen[ref])
            if not candidates:
                continue
            for probe in dict.fromkeys((candidates[0], candidates[-1])):
                got = evaluate({**chosen, ref: probe})
                if any(str(got.get(r)) != str(base.get(r)) for r in missing):
                    movers.append((ref, [chosen[ref], *candidates]))
                    break
        best: dict[str, str] | None = None
        best_matched = matched

        def halved(
            fixed: str, fixed_value: str, searched: str
        ) -> Iterator[dict[str, str]]:
            """With ``fixed`` at ``fixed_value``, the values of ``searched`` (in steps) that
            give an R value not given back, found by halving its range (see :func:`_ends`)."""
            steps = _steps_of(idx.type_of(searched))
            if steps is None:
                return
            for target in sorted(missing):
                want = _number(targets[target])
                if want is None:
                    continue

                def at(index: int, target: str = target) -> float | None:
                    got = evaluate(
                        {**chosen, fixed: fixed_value, searched: steps.value(index)}
                    ).get(target)
                    return _number(got) if isinstance(got, str) else None

                ends = _ends(at, steps.count, want)
                if ends is not None:
                    yield {fixed: fixed_value, searched: steps.value(ends[0])}

        def pairs() -> Iterator[dict[str, str]]:
            for n, (first, first_values) in enumerate(movers):
                for second, second_values in movers[n + 1 :]:
                    if len(first_values) * len(second_values) <= _JOINT_PAIR:
                        for a in first_values:
                            for b in second_values:
                                yield {first: a, second: b}
                        continue
                    # Too many pairs: each value of the setting with fewer, the other found
                    # by halving its range (the minutes of a time, then its seconds).
                    if len(first_values) > len(second_values):
                        first, first_values, second = second, second_values, first
                    for a in first_values:
                        yield from halved(first, a, second)

        for trial in islice(pairs(), _JOINT_TRIALS):
            same = given_back(evaluate({**chosen, **trial}))
            if len(same) > len(best_matched) and same >= matched:
                best, best_matched = trial, same
                if same == set(targets):
                    break
        if best is None:
            return False
        chosen.update(best)
        matched = best_matched
        base = evaluate(chosen)
        return True

    def singles() -> None:
        """:func:`search_singles` until nothing changes; then each setting changed is set back
        where the R values given back stay given back without it (one only brought nearer
        values no setting gives back). Values that pass an R value not given back are taken
        only once none comes nearer without."""
        nonlocal base
        before = dict(chosen)
        for passing in (False, True):
            for _ in range(_SINGLE_ROUNDS):
                if not search_singles(passing) or matched == set(targets):
                    break
            if matched == set(targets):
                break
        for ref, value in before.items():
            if chosen[ref] != value:
                got = evaluate({**chosen, ref: value})
                if given_back(got) >= matched:
                    chosen[ref] = value
                    base = got

    singles()
    while matched != set(targets) and (search_pairs() or search_joint()):
        singles()
    for ref, value in chosen.items():
        if value != current[ref]:
            journal.set(scope.qualify(ref), value)
    write_unstored(base)
    return [ref for ref in targets if ref not in matched]


def _same_value(a: str, b: str) -> bool:
    if a == b:
        return True
    try:
        return float(a) == float(b)
    except ValueError:
        return False


def _candidates(tc: object, current: str) -> list[str]:
    """Every value but ``current`` of a parameter type with a small domain (choices, an integer
    range, a range with an increment); empty for a larger domain (see :func:`_range_of`)."""
    values: list[str] = []
    if isinstance(tc, ParameterTypeTypeRestriction):
        values = [str(e.value) for e in tc.enumeration]
    else:
        steps = _steps_of(tc)
        if steps is None or steps.count >= _MAX_CANDIDATES:
            return []
        values = [steps.value(i) for i in range(steps.count + 1)]
    return [v for v in values if not _same_value(v, current)]


@dataclass(frozen=True)
class _Steps:
    """The values of a numeric parameter type: ``low`` and ``count`` steps of ``step`` up."""

    low: float
    step: float
    count: int

    def value(self, index: int) -> str:
        f = round(self.low + index * self.step, 10)
        return str(int(f)) if f.is_integer() else repr(f)

    def nearest(self, number: float) -> int:
        """The index of the value nearest ``number``, in the range."""
        return min(max(round((number - self.low) / self.step), 0), self.count)


def _steps_of(tc: object) -> _Steps | None:
    """The values of an integer or time type, or of a float type with an increment, in steps of
    its increment (an integer type's values are its minimum plus whole increments)."""
    if isinstance(tc, ParameterTypeTypeNumber | ParameterTypeTypeTime):
        low, high = int(tc.min_inclusive), int(tc.max_inclusive)
        step = getattr(tc, "increment", None) or 1
        if step <= 0 or high < low:
            return None
        return _Steps(low, step, (high - low) // step)
    if isinstance(tc, ParameterTypeTypeFloat):
        step = tc.increment
        if not step or step <= 0 or tc.max_inclusive < tc.min_inclusive:
            return None
        count = round((tc.max_inclusive - tc.min_inclusive) / step)
        if tc.min_inclusive + count * step > tc.max_inclusive + 1e-9:
            count -= 1
        return _Steps(tc.min_inclusive, step, count)
    return None


def _range_of(tc: object) -> _Steps | None:
    """The values of a numeric type with too many to try one by one (see :func:`_candidates`)."""
    steps = _steps_of(tc)
    return steps if steps is not None and steps.count >= _MAX_CANDIDATES else None


_TEXT_ENCODINGS = ("utf-16-le", "utf-16-be", "latin-1", "utf-8")


def _texts_of(
    idx: ApplicationIndexer, refs: Sequence[Any], values: Mapping[str, str]
) -> list[str]:
    """The texts the stored ``values`` of ``refs`` (numbers, in the order the calculation lists
    them) hold as bytes, each number in either byte order, read in each encoding a product puts
    a text into numbers with (a channel's label as UTF-16 in eight numbers of four bytes), up to
    the first null character. A text value among them is one too (a copy)."""
    found: list[str] = []
    numbers: list[tuple[int, int]] = []
    for pr in refs:
        value = values.get(pr.ref_id)
        if value is None:
            return found
        number = _number(value)
        size = getattr(idx.type_of(pr.ref_id), "size_in_bit", None)
        if number is None or not isinstance(size, int):
            found.append(value)
            continue
        if number < 0 or not number.is_integer() or size % 8:
            return found
        numbers.append((int(number), size // 8))
    if numbers:
        for order in ("big", "little"):
            try:
                data = b"".join(
                    n.to_bytes(width, cast("Any", order)) for n, width in numbers
                )
            except OverflowError:
                continue
            for encoding in _TEXT_ENCODINGS:
                try:
                    text = data.decode(encoding)
                except UnicodeDecodeError:
                    continue
                found.append(text.split("\0", 1)[0])
    return list(dict.fromkeys(found))


def _number(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(cast("Any", value))
    except (TypeError, ValueError):
        return None


def _ends(
    at: Callable[[int], float | None], count: int, want: float
) -> tuple[int, int] | None:
    """The first and the last index in ``0..count`` where ``at`` gives ``want``, where ``at``
    rises or falls with the index (a time or a value converted to the steps the device keeps,
    rounded): searched by halving; ``None`` where none gives it, or ``at`` gives no number at
    the start. Where it gives none at the end (a value past the range of the R value), only the
    indexes up to the last it gives one at are searched, found by halving too."""
    first_value, last_value = at(0), at(count)
    if first_value is None:
        return None
    if last_value is None:
        valid, invalid = 0, count
        while invalid - valid > 1:
            middle = (valid + invalid) // 2
            if at(middle) is None:
                invalid = middle
            else:
                valid = middle
        count = valid
        last_value = at(count)
        if last_value is None:
            return None
    rising = first_value <= last_value
    if not min(first_value, last_value) <= want <= max(first_value, last_value):
        return None

    def reached(value: float, beyond: bool) -> bool:
        if rising:
            return value > want if beyond else value >= want
        return value < want if beyond else value <= want

    def first(beyond: bool) -> int | None:
        low, high = 0, count
        while low < high:
            middle = (low + high) // 2
            value = at(middle)
            if value is None:
                return None
            if reached(value, beyond):
                high = middle
            else:
                low = middle + 1
        return low

    start = first(False)
    if start is None or at(start) != want:
        return None
    after = first(True)
    if after is None:
        return None
    end_value = at(after)
    end = after if end_value is not None and not reached(end_value, True) else after - 1
    return start, max(start, end)


_FUNCTION = re.compile(r"\bfunction\s+([A-Za-z_$][\w$]*)")


@functools.lru_cache(maxsize=256)
def _declared_functions(code: str) -> frozenset[str]:
    """The names of the functions ``code`` declares (or names, in a function expression)."""
    return frozenset(_FUNCTION.findall(code))


def _run_inline(
    code: str,
    inputs: dict[str, Any],
    output: dict[str, Any],
    host: dict[str, Any],
    jscript: Any,
    abort: AbortToken | None,
    values: dict[str, str],
) -> dict[str, Any]:
    names = {**output, **inputs}
    decls = "".join(
        f"var {name} = {json.dumps(value)};"
        for name, value in names.items()
        if _IDENT.match(name)
    )
    reader = ",".join(
        f"{json.dumps(name)}: {name}" for name in output if _IDENT.match(name)
    )
    body = "\n" + code + "\nfunction __xk_outputs() { return {" + reader + "}; }\n"
    # The code is the same on every run, its inputs are not: their declarations (literals only)
    # stay out of the text the JScript front end checks and rewrites, so its rewrite of the code is
    # reused instead of parsed anew on every run (most of a calculation's time otherwise). Not
    # where the code declares a function of an input's name: in one text, the declaration of
    # the function is hoisted above the input's.
    shared = not _declared_functions(code) & names.keys()
    ctx = ScriptContext(
        script=body if shared else decls + body,
        prefix=decls if shared else "",
        get_message=True,
        host=host,
        jscript=jscript,
        abort=abort,
        values=values,
        deadline=_SCRIPT_DEADLINE,
    )
    value = ctx.invoke("__xk_outputs", []).value
    return _as_dict(value)


VALIDATION_FAILED = "Parameter value cannot be set, because validation failed."


def run_validations(
    idx: ApplicationIndexer,
    local_ref: str,
    value: str,
    scope: CalculationScope,
    env: JScriptEnv | None,
    abort: AbortToken | None = None,
) -> None:
    """Run every ParameterValidation containing ``local_ref`` against the proposed ``value``."""
    for validation in idx.validations_for(local_ref):
        refs = validation.parameters.parameter_ref_ref
        changed = next((_alias(idx, pr) for pr in refs if pr.ref_id == local_ref), "")
        new_value = to_js(value, idx.type_of(local_ref))
        previous = to_js(scope.get(local_ref), idx.type_of(local_ref))
        inputs = {
            _alias(idx, pr): new_value
            if pr.ref_id == local_ref
            else to_js(scope.get(pr.ref_id), idx.type_of(pr.ref_id))
            for pr in refs
        }
        context = _context_object(validation.validation_parameters, validation.id)
        jscript: Any = env if env is not None else True
        try:
            ctx = ScriptContext(
                script=idx.script or "",
                get_message=True,
                host={"a.message": idx.message_text},
                jscript=jscript,
                abort=abort,
                values=idx.message_values(),
                deadline=_SCRIPT_DEADLINE,
            )
            result = ctx.invoke(
                validation.validation_func, [inputs, changed, previous, context]
            ).value
        except ScriptAborted:
            raise
        except ScriptError as exc:
            log.warning("parameter validation %s failed: %s", validation.id, exc)
            raise ParameterValidationError(VALIDATION_FAILED, ref_id=local_ref) from exc
        if isinstance(result, str):
            raise ParameterValidationError(
                result or VALIDATION_FAILED, ref_id=local_ref
            )
        if _accepts(result):
            continue
        raise ParameterValidationError(VALIDATION_FAILED, ref_id=local_ref)


def _accepts(result: object) -> bool:
    """No result, ``true`` or a non-zero number accepts; anything else rejects."""
    if result is None or isinstance(result, bool):
        return result is None or result
    if isinstance(result, (int, float)):
        return result != 0
    return False


__all__ = [
    "VALIDATION_FAILED",
    "CalculationScope",
    "ChangeSet",
    "Journal",
    "Unmatched",
    "edited_by_user",
    "report_unmatched",
    "run_calculations",
    "run_calculations_many",
    "run_validations",
]
