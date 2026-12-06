"""The width of a function name on the display of an MDT push button.

The display cuts a text at its width (``xknxeditor.vendor.mdt.display_text``), so the parameter
page shows after each function name text how wide it probably is against its field, e.g.
"≈127/140 px", yellow when it is close to the edge and red when it is clearly too wide, with a
tooltip that says so and that the widths are estimates. Nothing is refused: the text stays as
the user typed it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from editor_gui.widgets.strings import S
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameter, UiParameterBlock, UiTab
from xknxeditor.vendor.mdt.display_text import (
    FunctionNameFit,
    Status,
    display_text_fits,
)


@dataclass(frozen=True)
class DisplayTextMark:
    """How the width after a function name text is shown: its status colours it, the tooltip
    explains it (put together when shown, in the language of the moment)."""

    result: FunctionNameFit

    @property
    def status(self) -> Status:
        return self.result.fit.status

    @property
    def tooltip(self) -> str:
        return _tooltip(self.result)


def _flatten(nodes: Sequence[UiNode]) -> list[UiParameter]:
    params: list[UiParameter] = []
    for node in nodes:
        if isinstance(node, UiParameter):
            params.append(node)
        elif isinstance(node, (UiTab, UiParameterBlock)):
            params.extend(_flatten(node.children))
    return params


def function_name_fits(
    application_id: str | None, order_number: str | None, nodes: Sequence[UiNode]
) -> dict[str, FunctionNameFit]:
    """The fit of each function name text among ``nodes`` (the visible parameters), by ref id;
    empty for devices without measured display widths."""
    if application_id is None:
        return {}
    return display_text_fits(
        application_id, order_number, ((p.ref_id, p.value) for p in _flatten(nodes))
    )


def _suffix(result: FunctionNameFit) -> str:
    text = f"≈{result.fit.width:g}/{result.fit.field:g}"
    if result.font.unit == "px":
        text += " px"
    if result.fit.max_chars is not None:
        text += " · " + S.DISPLAY_TEXT_CHARACTERS(
            result.fit.chars, result.fit.max_chars
        )
    return text


def _tooltip(result: FunctionNameFit) -> str:
    lines: list[str] = []
    if result.fit.too_many_chars:
        lines.append(S.DISPLAY_TEXT_TOO_MANY_CHARACTERS)
    elif result.fit.status == "too_wide":
        lines.append(S.DISPLAY_TEXT_TOO_WIDE)
    elif result.fit.status == "tight":
        lines.append(S.DISPLAY_TEXT_TIGHT)
    lines.append(S.DISPLAY_TEXT_ESTIMATE)
    if result.font.unit != "px":
        lines.append(S.DISPLAY_TEXT_DIGIT_UNIT)
    return "\n\n".join(lines)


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
    application_id: str | None, order_number: str | None, nodes: list[UiNode]
) -> tuple[list[UiNode], dict[str, DisplayTextMark]]:
    """``nodes`` with "≈width/field" after each function name text, and how to show each one
    by ref id, for a device with the application ``application_id`` and the order number
    ``order_number``. Other devices get ``nodes`` back as they are."""
    fits = function_name_fits(application_id, order_number, nodes)
    if not fits:
        return nodes, {}
    suffixes = {ref: _suffix(result) for ref, result in fits.items()}
    marks = {ref: DisplayTextMark(result) for ref, result in fits.items()}
    return list(_with_suffixes(nodes, suffixes)), marks
