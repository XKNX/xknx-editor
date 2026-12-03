"""The width of a function name on the display of an MDT Glass Push Button II Smart.

The display cuts a text at its width in pixels (``xknxeditor.vendor.mdt.display_text``), so the
parameter page shows after each function name text how wide it is against its field, e.g.
"127/140 px", and marks the texts that are too wide.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from xknxeditor.prod.parser_v2.ui import UiNode, UiParameter, UiParameterBlock, UiTab
from xknxeditor.prod.parser_v2.ui.parameter import TextWidget
from xknxeditor.vendor.mdt.display_text import (
    GLASS_PUSH_BUTTON_II_SMART,
    TextFit,
    button_text_fields,
    display_for_application,
    fit,
)


def _flatten(nodes: Sequence[UiNode]) -> list[UiParameter]:
    params: list[UiParameter] = []
    for node in nodes:
        if isinstance(node, UiParameter):
            params.append(node)
        elif isinstance(node, (UiTab, UiParameterBlock)):
            params.extend(_flatten(node.children))
    return params


def display_text_fits(
    application_id: str | None, nodes: Sequence[UiNode]
) -> dict[str, TextFit]:
    """The fit of each function name text among ``nodes`` (the visible parameters) of a device
    with the application ``application_id``, by ref id; empty for other devices."""
    if application_id is None:
        return {}
    if display_for_application(application_id) is not GLASS_PUSH_BUTTON_II_SMART:
        return {}
    params = _flatten(nodes)
    fields = button_text_fields(
        (p.ref_id, p.label, isinstance(p.widget, TextWidget)) for p in params
    )
    return {
        p.ref_id: fit(p.value, GLASS_PUSH_BUTTON_II_SMART, fields[p.ref_id])
        for p in params
        if p.ref_id in fields
    }


def _suffix(result: TextFit) -> str:
    return f"{result.width:g}/{result.field:g} px"


def _with_suffixes(
    nodes: Sequence[UiNode], suffixes: dict[str, str]
) -> tuple[UiNode, ...]:
    out: list[UiNode] = []
    for node in nodes:
        if isinstance(node, UiParameter) and node.ref_id in suffixes:
            out.append(replace(node, suffix=suffixes[node.ref_id]))
        elif isinstance(node, (UiTab, UiParameterBlock)):
            out.append(replace(node, children=_with_suffixes(node.children, suffixes)))
        else:
            out.append(node)
    return tuple(out)


def annotate_display_widths(
    application_id: str | None, nodes: list[UiNode]
) -> tuple[list[UiNode], frozenset[str]]:
    """``nodes`` with "width/field px" after each function name text, and the ref ids of the
    texts too wide for their field. Other devices get ``nodes`` back as they are."""
    fits = display_text_fits(application_id, nodes)
    if not fits:
        return nodes, frozenset()
    suffixes = {ref: _suffix(result) for ref, result in fits.items()}
    too_wide = frozenset(ref for ref, result in fits.items() if not result.fits)
    return list(_with_suffixes(nodes, suffixes)), too_wide
