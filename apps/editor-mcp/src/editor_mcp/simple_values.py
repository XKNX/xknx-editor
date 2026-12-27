"""Values of the data point types without fields for MCP clients: a text for a number, an option or
a text, and the words for one that is refused. The rules are those of the windows
(:mod:`xknxeditor.app.dpt_values`)."""

from __future__ import annotations

import math
from typing import Any, cast

from fastmcp.exceptions import ToolError
from xknx.dpt.dpt import DPTBase, DPTEnum, DPTNumeric
from xknx.dpt.payload import DPTArray, DPTBinary

from xknxeditor.app.dpt import transcoder_for
from xknxeditor.app.dpt_values import (
    SWITCH_WORDS,
    ValueProblem,
    ValueRefused,
    encode_value_text,
    is_whole,
    number_limits,
    number_step,
)
from xknxeditor.app.float_format import general_float


def _allowed(transcoder: type[DPTBase]) -> str:
    """What the type takes, e.g. ``a whole number 0 to 255``."""
    if issubclass(transcoder, DPTEnum):
        members = cast("type[DPTEnum[Any]]", transcoder).get_valid_values()
        options = ", ".join(
            f"{int(member.value)} ({member.name.lower()})" for member in members
        )
        if transcoder.dpt_main_number == 1:
            return f'one of "on", "off", {options}, by number or by name'
        text = f"one of {options}, by number or by name"
        for member in members:
            if (name := member.name.lower()) in SWITCH_WORDS:
                text += f" ({name} only by its number, {int(member.value)})"
        return text
    if issubclass(transcoder, DPTNumeric):
        step = number_step(transcoder)
        text = (
            "a whole number"
            if is_whole(transcoder) and step >= 1
            else "a finite number"
        )
        low, high = number_limits(transcoder)
        if math.isfinite(low) and math.isfinite(high):
            text += f" {general_float(low)} to {general_float(high)}"
        if step != 1:
            text += f" in steps of {general_float(step)}"
        return (
            f"{text}, with a point or a comma as the decimal separator and nothing "
            "between the thousands"
        )
    return f"a text of at most {transcoder.payload_length} characters"


def _reason(error: ValueRefused) -> str:
    match error.problem:
        case ValueProblem.NOT_A_NUMBER:
            return "it is not a number"
        case ValueProblem.NOT_WHOLE:
            return "it is not a whole number"
        case ValueProblem.OUT_OF_RANGE:
            return "it is out of range"
        case ValueProblem.BETWEEN_STEPS:
            return "it is between two steps of the type"
        case ValueProblem.TOO_LONG:
            return "it is too long"
        case ValueProblem.OTHER_TEXT:
            return f"it has characters the type does not have, {error.sent!r} would be sent"
        case ValueProblem.NOT_AN_OPTION:
            return "it is none of the values of the type"
        case ValueProblem.ON_OR_OFF:
            return "on and off are values of 1.x only"
        case ValueProblem.INVALID:
            return "the type cannot hold it"


def encode_simple_value(dpt: str | None, value: Any) -> DPTBinary | DPTArray:
    """``value`` (a text) as a payload of ``dpt``; a :class:`ToolError` says why it is refused and
    what the type takes."""
    refused = f"could not encode value {value!r} for DPT {dpt!r}"
    if not isinstance(value, str):
        raise ToolError(f"{refused}: this type takes a text, not an object of fields")
    transcoder = transcoder_for(dpt)
    if transcoder is None:
        raise ToolError(f"{refused}: the DPT is missing or not supported")
    try:
        payload = encode_value_text(transcoder, value)
    except ValueRefused as exc:
        raise ToolError(
            f"{refused}: {_reason(exc)}. This type takes {_allowed(transcoder)}"
        ) from exc
    if payload is None:
        raise ToolError(f"{refused}: the DPT is not supported")
    return payload
