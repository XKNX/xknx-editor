"""The selectors of an application that count module instances (see :func:`counting_selectors`)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, NamedTuple, cast

if TYPE_CHECKING:
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI


class CountingSelectors(NamedTuple):
    """Selectors (param-refs, local to the application or a module definition) a number of module
    instances depends on."""

    # The counts of the Repeats.
    repeated: frozenset[str]
    # Those with chooses that place one module more at each of several numbers.
    chosen: frozenset[str]


def counting_selectors(ui: DynamicUI) -> CountingSelectors:
    """The selectors of the application of ``ui`` that count module instances. Of the selectors of chooses
    only those where a higher number keeps every module a lower one places, and more are
    added at two numbers at least: one that picks a module, or switches one on, counts none."""
    from xknxeditor.namespaces.intermediate import Module, Repeat

    repeated: set[str] = set()
    # Of each selector the tests of its branches (None: the default one) in one choose, with
    # the modules in each.
    chooses: dict[str, list[list[tuple[str | None, set[str]]]]] = {}
    # Each element with the branches it is in.
    walking: list[tuple[object, tuple[set[str], ...]]] = [
        (root.dynamic, ()) for root in (ui.program, *ui.indexer.module_defs.values())
    ]
    while walking:
        element, inside = walking.pop()
        if isinstance(element, Module):
            for modules in inside:
                modules.add(element.id)
            continue
        if isinstance(element, Repeat) and element.parameter_ref_id:
            repeated.add(element.parameter_ref_id)
        whens = _children(element, "when")
        if whens:
            branches: list[tuple[str | None, set[str]]] = []
            for when in whens:
                modules = set[str]()
                test = None if getattr(when, "default", False) else _text(when, "test")
                branches.append((test, modules))
                walking += (
                    (child, (*inside, modules)) for child in _children(when, "choice")
                )
            chooses.setdefault(_text(element, "param_ref_id") or "", []).append(
                branches
            )
        walking += ((child, inside) for child in _children(element, "choice"))
    return CountingSelectors(
        frozenset(repeated),
        frozenset(
            selector
            for selector, found in chooses.items()
            if selector not in repeated and _counts(found)
        ),
    )


def _children(element: object, name: str) -> Sequence[object]:
    return cast("Sequence[object]", getattr(element, name, None) or ())


def _text(element: object, name: str) -> str | None:
    return cast("str | None", getattr(element, name, None))


def _counts(chooses: list[list[tuple[str | None, set[str]]]]) -> bool:
    """Whether the modules the ``chooses`` on one selector place grow with its number."""
    from xknxeditor.prod.parser_v2.nodes.choose import satisfies, tested_values

    if not any(modules for branches in chooses for _, modules in branches):
        return False
    numbers = {
        int(value)
        for branches in chooses
        for test, _ in branches
        for value in tested_values(test or "")
        if value.isdecimal()
    }
    if numbers:
        numbers.add(min(numbers) - 1)
    steps = 0
    before: set[str] | None = None
    for number in sorted(numbers):
        placed: set[str] = set()
        for branches in chooses:
            taken = [
                modules for test, modules in branches if satisfies(test, str(number))
            ] or [modules for test, modules in branches if test is None]
            placed.update(*taken)
        if before is not None:
            if not before <= placed:
                return False
            steps += placed != before
        before = placed
    return steps > 1
