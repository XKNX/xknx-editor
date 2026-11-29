from __future__ import annotations

from collections.abc import Iterable

from ..context import EvalContext
from ..ui import UiNode
from .base import DynamicNode, eval_all


class GenericCollectionNode(DynamicNode):
    """Pass-through container; concatenates child results without wrapping."""

    __slots__ = ("_children",)

    def __init__(self, children: Iterable[DynamicNode | None]):
        self._children = tuple(children)

    def eval(self, ctx: EvalContext) -> list[UiNode]:
        return eval_all(self._children, ctx)
