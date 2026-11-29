from __future__ import annotations

from xknxeditor.namespaces.intermediate import ParameterRefRef, ParameterType
from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.namespaces.intermediate.parameter_base_t import ParameterBase
from xknxeditor.namespaces.intermediate.parameter_ref_t import ParameterRef

from .._name import apply_text_args
from ..context import EvalContext
from ..ui import UiNode
from ..ui.parameter import UiParameter, Widget, resolve_widget
from .base import DynamicNode

# UiParameters a node keeps at most in each of its two generations (a node of a module
# definition places one per instance, each pass).
_MADE = 512
type _Memo = dict[tuple[str, str, str, str | None], UiParameter]


class ParameterRefRefNode(DynamicNode):
    """Leaf: a parameter widget placed straight into the UI."""

    __slots__ = (
        "_elem",
        "_made",
        "_made_before",
        "_param",
        "_param_ref",
        "_param_type",
        "_widgets",
    )

    pure = True

    def __init__(
        self,
        elem: ParameterRefRef,
        param_ref: ParameterRef,
        param: ParameterBase,
        param_type: ParameterType,
        *,
        widgets: dict[str, Widget] | None = None,
    ) -> None:
        self._elem = elem
        self._param_ref = param_ref
        self._param = param
        self._param_type = param_type
        self._widgets = widgets
        # The UiParameters made so far, by what differs between them (the rest, the access
        # too, is this node's): each pass of each evaluation places the same parameters again.
        self._made: _Memo | None = None
        # The generation before: what is used again moves back into ``_made``.
        self._made_before: _Memo | None = None

    def _get_widget(self) -> Widget:
        if self._widgets is None:
            self._widgets = {}
        type_id = self._param_type.id
        try:
            return self._widgets[type_id]
        except KeyError:
            return self._widgets.setdefault(type_id, resolve_widget(self._param_type))

    def eval(self, ctx: EvalContext) -> list[UiNode]:
        ctx.mark_active_param(self._elem.ref_id)
        access = (
            self._param_ref.access
            if self._param_ref.access is not None
            else self._param.access
        )
        if self._param_type.plugin and access is not Access.NONE:
            access = Access.READ
        explorer = ctx.explore
        if access is Access.NONE and explorer is None:
            return []
        parameter = self._ui_parameter(ctx, access)
        if explorer is not None:
            explorer.record(parameter)
            if access is Access.NONE:
                return []
        return [parameter]

    def _ui_parameter(self, ctx: EvalContext, access: Access) -> UiParameter:
        local_ref_id = self._elem.ref_id
        static_label = self._param_ref.text or self._param.text or ""
        raw_suffix = self._param_ref.suffix_text or self._param.suffix_text
        suffix = raw_suffix
        # The arguments are looked up only for a text with a placeholder (few of them; every
        # evaluation of a large application places tens of thousands of parameters).
        if "{{" in static_label or (raw_suffix and "{{" in raw_suffix):
            arg_defaults = ctx.text_args()
            static_label = apply_text_args(static_label, arg_defaults)
            if raw_suffix:
                suffix = apply_text_args(raw_suffix, arg_defaults)
        text_ref = self._param_ref.text_parameter_ref_id
        label = (ctx.get(text_ref) if text_ref else None) or static_label
        # An empty value is a value (a text cleared): only a parameter without one shows the
        # default, the ParameterRef's when it has one.
        default_value = (
            self._param_ref.value
            if self._param_ref.value is not None
            else self._param.value or ""
        )
        value = ctx.get(local_ref_id)
        if value is None:
            value = default_value
        ref_id = ctx.qualify(local_ref_id)
        handed = ctx.handed
        if handed is None:
            return self._make(ref_id, label, value, suffix, access, default_value)
        key = (ref_id, label, value, suffix)
        memo = self._made
        if memo is None:
            memo = self._made = {}
        current = made = memo.get(key)
        previous = self._made_before
        if made is None and previous is not None:
            made = previous.get(key)
        if made is None or id(made) in handed:
            made = self._make(ref_id, label, value, suffix, access, default_value)
        if current is not made:
            if current is None and len(memo) >= _MADE:
                self._made_before = memo
                memo = self._made = {}
            memo[key] = made
        ctx.hand(made)
        return made

    def _make(
        self,
        ref_id: str,
        label: str,
        value: str,
        suffix: str | None,
        access: Access,
        default_value: str,
    ) -> UiParameter:
        return UiParameter(
            ref_id=ref_id,
            label=label,
            value=value,
            widget=self._get_widget(),
            default_value=default_value,
            indent_level=self._elem.indent_level,
            suffix=suffix,
            access=access,
            icon=self._elem.icon,
            cell=self._elem.cell,
            text_alignment=self._param_type.text_alignment,
            help_context=self._elem.help_context,
        )
