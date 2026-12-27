"""The fields of a compound data point type (a time, a colour, a date with time, ...): which ones
it has, what they take, and a value of them encoded.

Shared by the value input of the windows (:mod:`editor_gui.widgets.dpt_value`) and the MCP tools,
so both take and refuse the same values. It knows neither texts nor widgets: a refused value is
a :class:`FieldError`, put into words by whoever shows it.
"""

from __future__ import annotations

import enum
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from xknx.dpt.dpt import DPTComplex
from xknx.dpt.payload import DPTArray, DPTBinary

from xknxeditor.app.dpt import dpt_from_token, transcoder_for
from xknxeditor.app.dpt_formats import DptFormat, SubtypeFormat


@dataclass
class CompoundField:
    """One value of a compound type. Its kind is that of xknx (``integer``, ``float``, ``enum``,
    ``boolean``), or ``switch``: a boolean that can also be not valid (left out)."""

    name: str
    kind: str
    required: bool
    minimum: float | None = None
    maximum: float | None = None
    options: list[str] = field(default_factory=list[str])
    # What xknx sends when the field is left out; None: it is sent as not valid.
    default: Any = None
    # The smallest step of a number, None where it is 1 or not fixed.
    resolution: float | None = None

    @property
    def can_be_not_valid(self) -> bool:
        """Whether the type can say that this field has no value. The day of 10.001 can too:
        ``no_day``. Any other default is a value like the others, e.g. off."""
        if self.required:
            return False
        return self.default is None or (
            self.kind == "enum" and str(self.default).startswith("no_")
        )


class FieldProblem(enum.Enum):
    """Why a value is refused."""

    UNKNOWN_FIELD = enum.auto()
    REQUIRED = enum.auto()
    NOT_A_NUMBER = enum.auto()
    NOT_WHOLE = enum.auto()
    OUT_OF_RANGE = enum.auto()
    NOT_AN_OPTION = enum.auto()
    NOT_ON_OR_OFF = enum.auto()
    # The type would send another value than the one given.
    NOT_EXACT = enum.auto()
    # The fields do not go together; ``detail`` is what xknx says about it.
    INVALID = enum.auto()


class FieldError(ValueError):
    """A value a compound type does not take. ``name`` is the field, "" for the whole value."""

    def __init__(self, problem: FieldProblem, name: str = "", detail: str = "") -> None:
        super().__init__(f"{name}: {problem.name}" if name else problem.name)
        self.problem = problem
        self.name = name
        self.detail = detail


@dataclass
class CompoundType:
    transcoder: type[DPTComplex[Any]]
    fields: list[CompoundField]


def written_as(token: str | None, formats: Mapping[str, DptFormat]) -> str | None:
    """The type a value of ``token`` is written in: a main type (``DPT-10``) may be written like
    one of its subtypes, by the KNX master data."""
    dpt = dpt_from_token(token)
    if dpt.major and not dpt.has_subtype:
        fmt = formats.get(f"DPT-{dpt.major}")
        if isinstance(fmt, SubtypeFormat):
            return fmt.subtype
    return token


def compound_fields[FieldT: CompoundField](
    transcoder: type[DPTComplex[Any]], make: type[FieldT]
) -> list[FieldT] | None:
    """The fields of ``transcoder``, each a new ``make``; None when it has one of a kind nothing
    can be entered for."""
    fields: list[FieldT] = []
    for spec in cast("list[dict[str, Any]]", transcoder.get_dict_schema()):
        kind = str(spec.get("type"))
        if kind not in ("integer", "float", "enum", "boolean"):
            return None
        required, default = bool(spec.get("required")), spec.get("default")
        if kind == "boolean" and not required and default is None:
            # xknx has None for it: neither on nor off, but not valid.
            kind = "switch"
        fields.append(
            make(
                name=str(spec["name"]),
                kind=kind,
                required=required,
                minimum=spec.get("value_min"),
                maximum=spec.get("value_max"),
                options=[str(option) for option in spec.get("options", [])],
                default=default,
                resolution=spec.get("resolution"),
            )
        )
    return fields


def compound_type(
    token: str | None, formats: Mapping[str, DptFormat]
) -> CompoundType | None:
    """The compound type ``token`` is written in, None for any other type."""
    transcoder = transcoder_for(written_as(token, formats))
    if transcoder is None or not issubclass(transcoder, DPTComplex):
        return None
    complex_transcoder = cast("type[DPTComplex[Any]]", transcoder)
    fields = compound_fields(complex_transcoder, CompoundField)
    return CompoundType(complex_transcoder, fields) if fields else None


def _checked(item: CompoundField, value: Any) -> Any:
    """``value`` as ``item`` takes it; raises :class:`FieldError` when it does not."""
    if item.kind == "enum":
        if value not in item.options:
            raise FieldError(FieldProblem.NOT_AN_OPTION, item.name)
        return value
    if item.kind in ("boolean", "switch"):
        if not isinstance(value, bool):
            raise FieldError(FieldProblem.NOT_ON_OR_OFF, item.name)
        return value
    # True and False are numbers in Python.
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise FieldError(FieldProblem.NOT_A_NUMBER, item.name)
    if isinstance(value, float) and not math.isfinite(value):
        raise FieldError(FieldProblem.NOT_A_NUMBER, item.name)
    if item.kind == "integer":
        if isinstance(value, float) and not value.is_integer():
            raise FieldError(FieldProblem.NOT_WHOLE, item.name)
        value = int(value)
    if (item.minimum is not None and value < item.minimum) or (
        item.maximum is not None and value > item.maximum
    ):
        raise FieldError(FieldProblem.OUT_OF_RANGE, item.name)
    return value


def encode_fields(
    transcoder: type[DPTComplex[Any]],
    fields: Sequence[CompoundField],
    values: Mapping[str, Any],
    *,
    defaults: bool = True,
) -> DPTBinary | DPTArray:
    """``values`` by field name as a payload; None is a field left out.

    A field left out is sent as not valid. Where the type has no such state, xknx sends its
    default; with ``defaults`` False such a field has to be given, so that nothing is sent the
    caller did not say. Raises :class:`FieldError`."""
    names = {item.name for item in fields}
    for name in values:
        if name not in names:
            raise FieldError(FieldProblem.UNKNOWN_FIELD, name)
    entered: dict[str, Any] = {}
    for item in fields:
        value = values.get(item.name)
        if value is not None:
            entered[item.name] = _checked(item, value)
        elif item.required or not (defaults or item.can_be_not_valid):
            raise FieldError(FieldProblem.REQUIRED, item.name)
    try:
        payload = transcoder.to_knx(entered)
        sent = decode_fields(transcoder, payload)
    except Exception as exc:  # xknx raises ConversionError for inconsistent fields
        detail = str(getattr(exc, "description", "") or exc)
        raise FieldError(FieldProblem.INVALID, detail=detail) from exc
    # xknx leaves out a number that needs another one (a month without a day), and cuts off to
    # the type's steps (100 ms in 225.001).
    for item in fields:
        if (
            item.kind == "integer"
            and item.name in entered
            and sent.get(item.name) != entered[item.name]
        ):
            raise FieldError(FieldProblem.NOT_EXACT, item.name)
    return payload


def decode_fields(
    transcoder: type[DPTComplex[Any]], payload: DPTBinary | DPTArray
) -> dict[str, Any]:
    """The value of ``payload`` by field name, as :func:`encode_fields` takes it; None for a
    field that is not valid. Raises when ``payload`` is none of the type."""
    return cast("dict[str, Any]", transcoder.from_knx(payload).as_dict())
