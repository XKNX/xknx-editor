from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from functools import lru_cache

from ..context import EvalContext, Explorer, Gate
from ..ui import UiNode
from .base import DynamicNode, eval_all

_OPERATORS = ("!=", ">=", "<=", ">", "<", "=")


def _token_matches(value: str, token: str) -> bool:
    """Match one Test token: a comparison (``>0``, ``<=5``, ``!=2``, ``=3``) or a bare literal.

    Operator operands are compared as integers, so ``=`` / ``!=`` are numeric equality. A token with
    no operator prefix matches numerically when both are numbers (``01`` matches ``1``), else as a
    plain literal.
    """
    for op in _OPERATORS:
        if token.startswith(op):
            try:
                left, right = int(value), int(token[len(op) :])
            except ValueError:
                return False
            if op == ">=":
                return left >= right
            if op == "<=":
                return left <= right
            if op == ">":
                return left > right
            if op == "<":
                return left < right
            if op == "!=":
                return left != right
            return left == right
    try:
        return float(value) == float(token)
    except ValueError:
        return value == token


def tested_values(condition: str) -> list[str]:
    """Values that satisfy a ``when`` test, one per token (see :func:`_token_matches`): a bare
    literal or ``=n`` itself, a bound its comparison takes in (``>=n`` and ``<=n`` n, ``>n``
    n + 1, ``<n`` n - 1). ``!=n`` names no value of its own (all others satisfy it)."""
    found: list[str] = []
    for token in (t.strip() for t in condition.split()):
        if not token:
            continue
        op = next((op for op in _OPERATORS if token.startswith(op)), None)
        if op is None:
            found.append(token)
            continue
        if op == "!=":
            continue
        try:
            bound = int(token[len(op) :])
        except ValueError:
            continue
        found.append(str(bound + 1 if op == ">" else bound - 1 if op == "<" else bound))
    return found


def _value_matches(value: str, test_values: list[str]) -> bool:
    return any(_token_matches(value, t) for t in test_values)


# Every settle of a large application tests the same few conditions against the same few
# values tens of thousands of times (a DALI gateway: 8500 tests per evaluation).
@lru_cache(maxsize=65536)
def satisfies(condition: str | None, value: str) -> bool:
    if condition is None:
        return False
    test_values = [v.strip() for v in str(condition).split() if v.strip()]
    return _value_matches(value, test_values)


class ChooseWhenNode(DynamicNode):
    __slots__ = (
        "_branches",
        "_conditions",
        "_default_nodes",
        "_param_ref_id",
        "_union_sibling_refs",
        "_widget_param_refs",
        "pure",
    )

    def __init__(
        self,
        param_ref_id: str,
        condition_to_nodes: Mapping[str, Sequence[DynamicNode | None]]
        | Sequence[tuple[str, Sequence[DynamicNode | None]]],
        default_nodes: list[DynamicNode | None] | None,
        widget_param_refs: set[str] | None = None,
        union_sibling_refs: set[str] | None = None,
        *,
        share: Callable[[tuple[str, ...]], tuple[str, ...]] = tuple,
    ):
        self._param_ref_id = param_ref_id
        # One branch per when, in document order: sibling whens with the same test stay apart, so
        # a when between them (with another test the value satisfies too) keeps its place.
        branches: list[tuple[str, Sequence[DynamicNode | None]]] = (
            list(condition_to_nodes.items())
            if isinstance(condition_to_nodes, Mapping)
            else list(condition_to_nodes)
        )
        self._conditions = share(tuple(condition for condition, _ in branches))
        self._branches = tuple(tuple(nodes) for _, nodes in branches)
        self._default_nodes = None if default_nodes is None else tuple(default_nodes)
        # Params ever rendered as a widget somewhere in the app (shared, build-populated set). Only such
        # a gate can become "active"; a purely structural selector (dummy ParameterType, never a widget)
        # can never be active, so it must not be pushed onto the capture chain — otherwise it would
        # disqualify every object under it (chain-AND) even though the branch is genuinely selected.
        self._widget_param_refs = widget_param_refs
        # If this Choose's parameter is a Union member overlaying shared memory, the parameter-refs
        # that COMPETE with it (other members at the same offset — aliases of the same member are
        # excluded). Only the active overlay's Choose should render; a Choose on an inactive member
        # renders nothing (see eval), else overlapping members both render (duplicate content).
        self._union_sibling_refs = union_sibling_refs
        self.pure = all(
            node is None or node.pure
            for nodes in (*self._branches, self._default_nodes or ())
            for node in nodes
        )

    @property
    def union_sibling_refs(self) -> set[str] | None:
        """The parameter-refs competing with its parameter's (a union member), if any."""
        return self._union_sibling_refs

    def branch_nodes(self) -> list[DynamicNode | None]:
        """The nodes of all its branches, the default one's too."""
        return [node for branch in self._branches for node in branch] + list(
            self._default_nodes or ()
        )

    def _gates_capture(self) -> bool:
        return self._widget_param_refs is None or (
            self._param_ref_id in self._widget_param_refs
        )

    def _explore(self, ctx: EvalContext, explorer: Explorer) -> list[UiNode]:
        """Evaluate every branch, each under the gate that selects it and from the allocator
        positions in front of the choose, as only one of them is ever taken. What follows the
        choose allocates behind the branch that allocated most."""
        param = ctx.qualify_local(self._param_ref_id)
        branches = [
            (Gate(param, condition), nodes)
            for condition, nodes in zip(self._conditions, self._branches, strict=True)
        ]
        if self._default_nodes is not None:
            unless = tuple(dict.fromkeys(self._conditions))
            branches.append((Gate(param, None, unless), self._default_nodes))
        result: list[UiNode] = []
        start = ctx.alloc_positions()
        furthest = dict(start)
        # Whens with the same test are taken together: a later one allocates behind the earlier.
        ends: dict[str | None, dict[str, int]] = {}
        for gate, nodes in branches:
            ctx.set_alloc_positions(ends.get(gate.when, start))
            explorer.push_gate(gate)
            try:
                result.extend(u for n in nodes if n for u in n.eval(ctx))
            finally:
                explorer.pop_gate()
            ends[gate.when] = ctx.alloc_positions()
            for alloc_id, position in ctx.alloc_positions().items():
                furthest[alloc_id] = max(position, furthest.get(alloc_id, position))
        ctx.set_alloc_positions(furthest)
        return result

    def eval(self, ctx: EvalContext) -> list[UiNode]:
        explorer = ctx.explore
        if explorer is not None:
            return self._explore(ctx, explorer)
        if self.pure:
            memo = ctx.memo
            if memo is not None:
                return memo.evaluate(self, ctx, self._select)
        return self._select(ctx)

    def _select(self, ctx: EvalContext) -> list[UiNode]:
        """The UiNodes of the branches the value selects (see :meth:`eval`)."""
        # Union-member gate: this Choose's parameter shares memory with its siblings, so only the
        # ACTIVE overlay's content should render (else overlapping members duplicate content). The
        # active overlay is the member REACHED under the current values, determined order-independently
        # by a discovery pass (union suppression off) that runs before this render pass. Suppress this
        # member iff it was not reached but a sibling was. During discovery (union_suppress False) this
        # is skipped so both members render and the reached one is recorded.
        if self._union_sibling_refs:
            if not ctx.union_suppress:
                ctx.note_union_choose(self._param_ref_id, self._union_sibling_refs)
            elif not ctx.is_discovered_active(self._param_ref_id) and any(
                ctx.is_discovered_active(sib) for sib in self._union_sibling_refs
            ):
                return []
        # A Choose on a parameter that is neither shown nor assigned selects no branch at all,
        # not even its default.
        if not ctx.is_gate_active(self._param_ref_id):
            return []
        value = ctx.get(self._param_ref_id) or ""
        result: list[UiNode] = []
        matched = False
        capture = ctx.capture
        # While evaluating the selected branch, this Choose's gating parameter is on the capture's gate
        # chain, so every com-object emitted below records it — the basis for the chain-AND activeness
        # test (an object is active only if every gate on its path is driven by an active parameter).
        gating = capture is not None and self._gates_capture()
        if gating:
            # Push the gate id qualified in the scope that OWNS it: a module-local gate becomes
            # instance-qualified (matching the qualified ids that com-object leaves record and that
            # ``active_param_refs()`` returns for module scopes), while a gate on an ancestor/app
            # parameter stays unqualified (it is marked active in the ancestor scope). ``qualify_local``
            # (not blind ``qualify``) so an inherited gate param is not mis-qualified — otherwise its
            # com-objects drop from the chain-AND active set. Identity at global scope.
            capture.push(ctx.qualify_local(self._param_ref_id))  # type: ignore[union-attr]
        try:
            for condition, nodes in zip(self._conditions, self._branches, strict=True):
                if satisfies(condition, value):
                    matched = True
                    result.extend(eval_all(nodes, ctx))
            if not matched and self._default_nodes is not None:
                result.extend(eval_all(self._default_nodes, ctx))
        finally:
            if gating:
                capture.pop()  # type: ignore[union-attr]
        return result
