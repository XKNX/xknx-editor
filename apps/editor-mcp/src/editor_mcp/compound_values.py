"""Values of compound data point types for MCP clients: an object of their fields by name, and the
words for one that is refused. The rules are those of the windows (:mod:`xknxeditor.app.dpt_fields`)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from fastmcp.exceptions import ToolError
from xknx.dpt.payload import DPTArray, DPTBinary

from xknxeditor.app.dpt_fields import (
    CompoundField,
    CompoundType,
    FieldError,
    FieldProblem,
    decode_fields,
    encode_fields,
)
from xknxeditor.app.float_format import general_float


def _allowed(item: CompoundField) -> str:
    """What ``item`` takes, e.g. ``whole number 0 to 255``."""
    if item.kind == "enum":
        return "one of " + ", ".join(f'"{option}"' for option in item.options)
    if item.kind in ("boolean", "switch"):
        return "true or false"
    text = "whole number" if item.kind == "integer" else "number"
    if item.minimum is not None and item.maximum is not None:
        text += f" {general_float(item.minimum)} to {general_float(item.maximum)}"
    if item.resolution is not None:
        text += f", smallest step {general_float(item.resolution)}"
    return text


def describe_fields(compound: CompoundType) -> str:
    """Every field of the type with what it takes, for a client that does not know them."""
    return "; ".join(
        f"{item.name}: {_allowed(item)}"
        + (" (may be left out: not valid)" if item.can_be_not_valid else "")
        for item in compound.fields
    )


def _reason(error: FieldError, compound: CompoundType) -> str:
    item = next((item for item in compound.fields if item.name == error.name), None)
    if item is None:
        if error.problem is FieldProblem.UNKNOWN_FIELD:
            return f"unknown field {error.name!r}"
        return error.detail or "the fields do not go together"
    if error.problem is FieldProblem.REQUIRED:
        return f"{item.name} is missing, and this type cannot send it as not valid"
    if error.problem is FieldProblem.NOT_EXACT:
        return (
            f"{item.name} would be sent as another value: it is between two steps of the type, "
            "or needs another field that is left out"
        )
    return f"{item.name} takes {_allowed(item)}"


def encode_value(
    compound: CompoundType, dpt: str | None, value: Any
) -> DPTBinary | DPTArray:
    """``value`` (an object of the fields) as a payload; a :class:`ToolError` says which field is
    refused and what the type takes."""
    if not isinstance(value, Mapping):
        reason = "this type takes an object with its fields"
    else:
        try:
            return encode_fields(
                compound.transcoder,
                compound.fields,
                cast("Mapping[str, Any]", value),
                defaults=False,
            )
        except FieldError as exc:
            reason = _reason(exc, compound)
    raise ToolError(
        f"could not encode value {value!r} for DPT {dpt!r}: {reason}. "
        f"Fields: {describe_fields(compound)}"
    )


def decode_value(compound: CompoundType | None, payload: Any) -> dict[str, Any] | None:
    """The fields of ``payload`` in the form :func:`encode_value` takes; None for a type without
    fields and for a payload that is none of the type."""
    if compound is None or payload is None:
        return None
    try:
        return decode_fields(compound.transcoder, payload)
    except Exception:  # xknx raises ConversionError/ValueError on another payload
        return None
