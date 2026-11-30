from __future__ import annotations

from typing import Protocol

from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.namespaces.intermediate.application_program_channel_t import (
    ComObjectParameterBlock,
)

from .._name import apply_text_args, fill_name
from ..context import EvalContext
from ..ui import UiNode
from ..ui.parameter_block import UiParameterBlock
from .base import DynamicNode, eval_all


class _Texted(Protocol):
    @property
    def text(self) -> str | None: ...


# A block with at least this many children may take them from the memo in parts (see
# EvalMemo.eval_children).
_IN_PARTS = 512


def _apart_children(children: tuple[DynamicNode | None, ...]) -> bool:
    """Whether the evaluations of ``children`` can be taken in parts (see
    EvalMemo.eval_children): they hold parameters, group objects, separators, blocks and
    Chooses alone, no Choose on a union member, and no node twice."""
    from .choose import ChooseWhenNode
    from .com_object_ref_ref import ComObjectRefRefNode
    from .parameter_ref_ref import ParameterRefRefNode
    from .parameter_separator import ParameterSeparatorNode

    seen: set[int] = set()
    stack = [child for child in children if child is not None]
    while stack:
        node = stack.pop()
        if id(node) in seen or not node.pure:
            return False
        seen.add(id(node))
        if isinstance(node, ChooseWhenNode):
            if node.union_sibling_refs:
                return False
            stack.extend(child for child in node.branch_nodes() if child is not None)
        elif isinstance(node, ComObjectParameterBlockNode):
            stack.extend(
                child
                for child in node._children  # pyright: ignore[reportPrivateUsage]
                if child is not None
            )
        elif not isinstance(
            node, ParameterRefRefNode | ComObjectRefRefNode | ParameterSeparatorNode
        ):
            return False
    return True


class ComObjectParameterBlockNode(DynamicNode):
    """A grouped box of parameters (dynamic-XML ParameterBlock)."""

    __slots__ = ("_apart", "_children", "_elem", "_heading", "pure")

    def __init__(
        self,
        elem: ComObjectParameterBlock,
        children: list[DynamicNode | None],
        heading: tuple[_Texted | None, _Texted | None] | None = None,
    ) -> None:
        self._elem = elem
        self._children = tuple(children)
        # The ParameterRef and Parameter of the block's heading parameter (its ``ParamRefId``):
        # the importer labels the block with their Text (e.g. a channel-prefixed "A: Drive") in
        # preference to the block's own Name (which may be a generic template like "Jalousie
        # X: …"). Read when the block is shown, in the language of the program then.
        self._heading = heading
        self.pure = all(child is None or child.pure for child in children)
        # Whether its children are taken from the memo in parts (see _apart_children);
        # None until told.
        self._apart: bool | None = None

    @property
    def _heading_text(self) -> str | None:
        if self._heading is None:
            return None
        ref, parameter = self._heading
        return (ref.text if ref is not None else None) or (
            parameter.text if parameter is not None else None
        )

    def eval(self, ctx: EvalContext) -> list[UiNode]:
        if self.pure and ctx.explore is None:
            # A block of parameters and Chooses alone gives the same again when what it reads
            # is the same (see EvalMemo): the whole block, not each Choose in it.
            memo = ctx.memo
            if memo is not None:
                return memo.evaluate(self, ctx, self._eval)
        return self._eval(ctx)

    def _eval(self, ctx: EvalContext) -> list[UiNode]:
        # The block's heading parameter is active while the block is shown.
        if self._elem.param_ref_id:
            ctx.mark_active_param(self._elem.param_ref_id)
        explorer = ctx.explore
        hidden = self._elem.access == Access.NONE
        if explorer is not None:
            heading = (
                ctx.get_text(self._elem.id)
                or self._heading_text
                or self._elem.text
                or self._elem.name
            )
            explorer.enter_section(
                fill_name(apply_text_args(heading or "", ctx.text_args()), ""),
                hidden=hidden,
            )
        tree = ctx.object_tree if self._elem.show_in_com_object_tree else None
        tree_node = tree.enter("Folder", ctx.qualify(self._elem.id)) if tree else None
        memo = ctx.memo if len(self._children) >= _IN_PARTS else None
        if memo is not None and self._apart is None:
            self._apart = _apart_children(self._children)
        try:
            if memo is not None and self._apart:
                items = memo.eval_children(self, ctx, self._children)
            else:
                items = eval_all(self._children, ctx)
        finally:
            if explorer is not None:
                explorer.leave_section(hidden=hidden)
            if tree is not None:
                tree.leave()
        arg_defaults = ctx.text_args()
        text_ref = self._elem.text_parameter_ref_id
        name_value = ctx.get(text_ref) if text_ref else None
        template = (
            ctx.get_text(self._elem.id)
            or self._heading_text
            or self._elem.text
            or self._elem.name
        )
        raw_text = apply_text_args(template or "", arg_defaults)
        text = fill_name(raw_text, name_value or "") or None
        if tree_node is not None:
            tree_node.text = text or self._elem.name or tree_node.ref_id
        text_indent = len(raw_text) - len(raw_text.lstrip(" ")) if text else 0
        rows = self._elem.rows.row if self._elem.rows else []
        cols = self._elem.columns.column if self._elem.columns else []

        def label(text: str | None, ref: str | None) -> str:
            value = ctx.get(ref) if ref else None
            text = text or ""
            # Most labels have no placeholder (a table of hundreds of rows in each pass).
            if "{{" in text:
                text = apply_text_args(text, arg_defaults)
            return fill_name(text, value or "", keep_whitespace=True)

        row_labels = tuple(label(r.text, r.text_parameter_ref_id) for r in rows)
        column_headers = tuple(label(c.text, c.text_parameter_ref_id) for c in cols)
        return [
            UiParameterBlock(
                id=self._elem.id,
                name=self._elem.name,
                text=text,
                inline=self._elem.inline,
                layout=self._elem.layout,
                children=tuple(items),
                row_labels=row_labels,
                column_headers=column_headers,
                hidden=self._elem.access == Access.NONE,
                help_context=self._elem.help_context,
                column_widths=tuple(c.width for c in cols),
                collapsed_rows=frozenset(
                    i for i, r in enumerate(rows, start=1) if r.collapse_if_empty
                ),
                cell=self._elem.cell,
                icon=self._elem.icon,
                param_ref_id=self._elem.param_ref_id,
                text_indent=text_indent,
            )
        ]
