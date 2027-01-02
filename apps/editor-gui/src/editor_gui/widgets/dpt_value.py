"""Value input for a group address, shaped by its data point type.

Bit and enumeration types offer their values (texts from the KNX master data where present):
radio buttons for two values, a drop-down for more. Numbers get a text field checked against the
type's range, text types a field limited to their length, and compound types (time, date, colour,
dimming step, ...) one input per field.
"""

from __future__ import annotations

import copy
import enum
import math
import struct
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any, cast

from imgui_bundle import imgui
from xknx.dpt.dpt import DPTBase, DPTComplex, DPTEnum, DPTNumeric
from xknx.dpt.dpt_9 import DPT2ByteFloat
from xknx.dpt.dpt_16 import DPTString
from xknx.dpt.payload import DPTArray, DPTBinary
from xknx.exceptions import ConversionError

from editor_gui.widgets.checkbox import checkbox, radio_button
from editor_gui.widgets.combo import begin_combo, combo_entry, end_combo
from editor_gui.widgets.dialog import begin_dialog, dialog_buttons, end_dialog
from editor_gui.widgets.dpi import px
from editor_gui.widgets.strings import S
from xknxeditor.app.dpt import dpt_from_token, transcoder_for
from xknxeditor.app.dpt_fields import (
    CompoundField,
    FieldError,
    FieldProblem,
    compound_fields,
    decode_fields,
    encode_fields,
    written_as,
)
from xknxeditor.app.dpt_formats import (
    BitFormat,
    CompositeFormat,
    DptFormat,
    EnumFormat,
    FieldFormat,
    NumberFormat,
    translated_name,
)
from xknxeditor.app.dpt_formats import type_label as type_label
from xknxeditor.app.dpt_values import (
    ValueProblem,
    ValueRefused,
    encode_number,
    encode_text,
    number_limits,
)
from xknxeditor.app.float_format import general_float, plain_number
from xknxeditor.app.i18n import get_locale
from xknxeditor.app.regional import regional_format
from xknxeditor.app.title_case import field_title, option_text
from xknxeditor.app.title_case import title_case as title_case
from xknxeditor.app.title_case import value_text as value_text
from xknxeditor.app.value_texts import translated_forced_value, translated_value
from xknxeditor.app.value_texts.messages import S as VALUE_S

Payload = DPTBinary | DPTArray


@dataclass(frozen=True)
class GroupValueBus:
    """What a panel needs to read and write group values on the bus."""

    connected: Callable[[], bool]
    read: Callable[[str], Future[Any] | None]
    write: Callable[[str, Payload], object]
    formats: Callable[[], Mapping[str, DptFormat]]
    names: Callable[[], Mapping[str, str]] = dict
    # The type the project gives a group address (by its printed address) now.
    project_type: Callable[[str], str | None] = lambda _address: None
    # The session of the open project (see ``project_session``).
    session: Callable[[], int] = lambda: 0
    cancel_read: Callable[[Future[Any]], object] = lambda future: future.cancel()


def dpt_label(token: str | None, names: Mapping[str, str] | None = None) -> str:
    """Number and name of a DPT, e.g. ``1.001 Switch``; empty without one. ``names`` are the
    names of the KNX master data by ``DPST-x-y`` / ``DPT-x``, used when present; a translated
    one as the master data writes it."""
    dpt = dpt_from_token(token)
    if not dpt.major:
        return ""
    code = dpt.code if dpt.has_subtype else f"{dpt.major}.xxx"
    key = f"DPST-{dpt.major}-{dpt.minor}" if dpt.has_subtype else f"DPT-{dpt.major}"
    names = names or {}
    if (name := translated_name(key, names)) is None:
        name = title_case(english) if (english := names.get(key)) else dpt.name
    return f"{code} {name}".strip()


def _number_text(value: float) -> str:
    return general_float(value).replace(".", regional_format().decimal)


def _range_hint(minimum: float | None, maximum: float | None) -> str:
    """``min … max`` as an input hint; empty for a type without finite limits."""
    if minimum is None or maximum is None:
        return ""
    if not (math.isfinite(minimum) and math.isfinite(maximum)):
        return ""
    return f"{_number_text(minimum)} … {_number_text(maximum)}"


def _parse_number(text: str) -> int | float | None:
    regional = regional_format()
    cleaned = plain_number(text, decimal=regional.decimal, group=regional.group)
    try:
        return int(cleaned)
    except ValueError:
        pass
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _raw_payload(transcoder: type[DPTBase] | None, main: int, raw: int) -> Payload:
    """``raw`` as the payload of the type: a few bits, or ``payload_length`` octets."""
    if transcoder is not None:
        if getattr(transcoder, "payload_type", None) is DPTBinary:
            return DPTBinary(raw)
        return DPTArray(raw.to_bytes(transcoder.payload_length, "big"))
    if main in (1, 2, 3, 23) and raw <= DPTBinary.APCI_BITMASK:
        return DPTBinary(raw)
    return DPTArray(raw.to_bytes(max(1, (raw.bit_length() + 7) // 8), "big"))


def _raw_value(payload: Payload) -> int:
    value = payload.value
    return value if isinstance(value, int) else int.from_bytes(bytes(value), "big")


def _index_of(value: object, options: Sequence[object]) -> int:
    """The place of ``value`` in ``options``, -1 when it is none of them."""
    return options.index(value) if value in options else -1


@dataclass
class ValueKeys:
    """Up and Down in the text fields of a value on one line, where they mean nothing else."""

    # The key pressed since it was asked last: -1 for Up, 1 for Down.
    _pressed: int = 0
    # Whether the next text field drawn takes the keyboard.
    focus: bool = False

    def take(self) -> int:
        """The key pressed since the last call, 0 without one."""
        pressed, self._pressed = self._pressed, 0
        return pressed

    def field(self, label: str, hint: str, text: str) -> tuple[bool, str]:
        """A text field; ``True`` when Enter was pressed in it."""

        def on_key(data: imgui.InputTextCallbackData) -> int:
            self._pressed = -1 if data.event_key == imgui.Key.up_arrow else 1
            return 0

        if self.focus:
            self.focus = False
            imgui.set_keyboard_focus_here()
        flags = (
            imgui.InputTextFlags_.enter_returns_true
            | imgui.InputTextFlags_.callback_history
        )
        return imgui.input_text_with_hint(label, hint, text, flags, on_key)


def _text_field(
    label: str, text: str, keys: ValueKeys | None, hint: str | None = None
) -> tuple[bool, str]:
    """A text field; ``True`` when Enter was pressed in it."""
    if keys is not None:
        return keys.field(label, hint or "", text)
    flags = imgui.InputTextFlags_.enter_returns_true
    if hint is None:
        return imgui.input_text(label, text, flags)
    return imgui.input_text_with_hint(label, hint, text, flags)


class _Editor:
    def render(
        self, widget_id: str, *, inline: bool, keys: ValueKeys | None = None
    ) -> bool:
        raise NotImplementedError

    def payload(self) -> Payload:
        raise NotImplementedError

    def set_payload(self, payload: Payload) -> None:
        return None

    def clear(self) -> None:
        """Leave every field empty, also those that start with a choice."""
        raise NotImplementedError


@dataclass
class _Choice(_Editor):
    options: list[tuple[str, Payload]]
    selected: int = 0  # -1: a value from the bus that is none of the options

    def render(
        self, widget_id: str, *, inline: bool, keys: ValueKeys | None = None
    ) -> bool:
        if len(self.options) == 2:
            for index, (label, _) in enumerate(self.options):
                if index:
                    imgui.same_line()
                if radio_button(
                    f"{label}##{widget_id}_{index}", self.selected == index
                ):
                    self.selected = index
            return False
        imgui.set_next_item_width(px(170.0 if inline else 260.0))
        current = self.options[self.selected][0] if self.selected >= 0 else ""
        if begin_combo(f"##{widget_id}", current):
            for index, (label, _) in enumerate(self.options):
                if combo_entry(f"{label}##{index}", self.selected == index):
                    self.selected = index
            end_combo()
        return False

    def payload(self) -> Payload:
        if self.selected < 0:
            raise ValueError(S.DPT_VALUE_REQUIRED)
        return self.options[self.selected][1]

    def set_payload(self, payload: Payload) -> None:
        self.selected = _index_of(
            payload.value, [option.value for _, option in self.options]
        )

    def clear(self) -> None:
        self.selected = -1


@dataclass
class _Number(_Editor):
    transcoder: type[DPTNumeric]
    unit: str
    text: str = ""

    def render(
        self, widget_id: str, *, inline: bool, keys: ValueKeys | None = None
    ) -> bool:
        hint = _range_hint(*number_limits(self.transcoder))
        imgui.set_next_item_width(px(140.0 if inline else 200.0))
        submitted, self.text = _text_field(f"##{widget_id}", self.text, keys, hint)
        if self.unit:
            imgui.same_line()
            imgui.text_disabled(self.unit)
        return submitted

    def payload(self) -> Payload:
        value = _parse_number(self.text)
        if value is None:
            raise ValueError(S.DPT_VALUE_NOT_A_NUMBER)
        try:
            return encode_number(self.transcoder, value)
        except ValueRefused as exc:
            if exc.problem is ValueProblem.OUT_OF_RANGE:
                minimum, maximum = number_limits(self.transcoder)
                text = S.DPT_VALUE_RANGE.format(
                    minimum=_number_text(minimum), maximum=_number_text(maximum)
                )
            elif exc.problem is ValueProblem.NOT_WHOLE:
                text = S.DPT_VALUE_WHOLE_NUMBER
            else:
                text = S.DPT_VALUE_INVALID
            raise ValueError(text) from exc

    def set_payload(self, payload: Payload) -> None:
        value = self.transcoder.from_knx(payload)
        self.text = (
            _number_text(float(value)) if isinstance(value, float) else str(value)
        )

    def clear(self) -> None:
        self.text = ""


@dataclass
class _Text(_Editor):
    transcoder: type[DPTBase]
    text: str = ""

    def render(
        self, widget_id: str, *, inline: bool, keys: ValueKeys | None = None
    ) -> bool:
        imgui.set_next_item_width(px(180.0 if inline else 260.0))
        submitted, self.text = _text_field(f"##{widget_id}", self.text, keys)
        return submitted

    def payload(self) -> Payload:
        try:
            return encode_text(self.transcoder, self.text)
        except ValueRefused as exc:
            if exc.problem is ValueProblem.TOO_LONG:
                length = self.transcoder.payload_length
                raise ValueError(
                    S.DPT_VALUE_TOO_LONG(length).format(count=length)
                ) from exc
            raise ValueError(S.DPT_VALUE_INVALID) from exc

    def set_payload(self, payload: Payload) -> None:
        self.text = str(self.transcoder.from_knx(payload))

    def clear(self) -> None:
        self.text = ""


@dataclass
class _Free(_Editor):
    """Any other type xknx encodes: the text is read as on/off, a number or text."""

    transcoder: type[DPTBase]
    text: str = ""

    def render(
        self, widget_id: str, *, inline: bool, keys: ValueKeys | None = None
    ) -> bool:
        imgui.set_next_item_width(px(160.0 if inline else 260.0))
        submitted, self.text = _text_field(f"##{widget_id}", self.text, keys)
        return submitted

    def payload(self) -> Payload:
        text = self.text.strip()
        value: Any = text
        if text.lower() in ("on", "true", "yes"):
            value = True
        elif text.lower() in ("off", "false", "no"):
            value = False
        else:
            number = _parse_number(text)
            if number is not None:
                value = number
        try:
            return self.transcoder.to_knx(value)
        except Exception as exc:  # xknx raises ConversionError/ValueError on bad input
            raise ValueError(S.DPT_VALUE_INVALID) from exc

    def set_payload(self, payload: Payload) -> None:
        value = self.transcoder.from_knx(payload)
        if isinstance(value, bool):
            self.text = "on" if value else "off"
        elif isinstance(value, float):
            self.text = _number_text(value)
        else:
            self.text = str(value)

    def clear(self) -> None:
        self.text = ""


# The states of a switch that can be not valid, in the order of its drop-down.
_SWITCH_STATES = (None, False, True)


@dataclass
class _Field(CompoundField):
    """One field with what is entered; ``selected`` of a ``switch`` is the index in
    :data:`_SWITCH_STATES`."""

    text: str = ""
    # -1: nothing chosen, or a value from the bus that is none of the options.
    selected: int = 0
    checked: bool | None = False  # None: neither on nor off is chosen
    # Instead of the texts made from the English names, where there are translated ones.
    label: str = ""
    option_labels: list[str] = field(default_factory=list[str])

    @property
    def title(self) -> str:
        return self.label or field_title(self.name)

    @property
    def choices(self) -> list[str | None]:
        """What the drop-down of an ``enum`` stands for; None leaves the value out."""
        return [*self.options] if self.required else [None, *self.options]

    def value(self) -> Any:
        """The entered value for :func:`encode_fields`, None when it is left out."""
        # "": not left out, but nothing of what there is to choose, which is refused.
        if self.kind == "enum":
            return "" if self.selected < 0 else self.choices[self.selected]
        if self.kind == "switch":
            return "" if self.selected < 0 else _SWITCH_STATES[self.selected]
        if self.kind == "boolean":
            return "" if self.checked is None else self.checked
        if not self.text.strip():
            return None
        number = _parse_number(self.text)
        # A text that is no number is refused as one.
        return self.text if number is None else number

    def clear(self) -> None:
        self.text, self.selected, self.checked = "", -1, None


def _field_error_text(error: FieldError, fields: Sequence[_Field]) -> str:
    """What the user reads when a value of ``fields`` is refused."""
    item = next((item for item in fields if item.name == error.name), None)
    if error.problem is FieldProblem.OUT_OF_RANGE and item is not None:
        text = S.DPT_VALUE_RANGE.format(
            minimum=_number_text(item.minimum or 0),
            maximum=_number_text(item.maximum or 0),
        )
    elif error.problem is FieldProblem.NOT_A_NUMBER:
        text = S.DPT_VALUE_NOT_A_NUMBER
    elif error.problem is FieldProblem.NOT_WHOLE:
        text = S.DPT_VALUE_WHOLE_NUMBER
    elif error.problem in (
        FieldProblem.REQUIRED,
        FieldProblem.NOT_AN_OPTION,
        FieldProblem.NOT_ON_OR_OFF,
    ):
        text = S.DPT_VALUE_REQUIRED
    else:
        return S.DPT_VALUE_INVALID
    return f"{item.title if item is not None else field_title(error.name)}: {text}"


def _option_texts(item: _Field) -> list[str]:
    """The texts of the drop-down of ``item``; "-" leaves the value out."""
    if item.kind == "switch":
        return ["-", S.PARAM_OFF, S.PARAM_ON]
    options = item.option_labels or [option_text(option) for option in item.options]
    return options if item.required else ["-", *options]


@dataclass
class _Fields(_Editor):
    transcoder: type[DPTComplex[Any]]
    fields: list[_Field]

    @property
    def labels(self) -> list[str]:
        return [f.title for f in self.fields]

    def render(
        self,
        widget_id: str,
        *,
        inline: bool,
        keys: ValueKeys | None = None,
        column: float | None = None,
    ) -> bool:
        if inline and len(self.fields) > 3:
            return _edit_in_dialog(
                widget_id, self.fields, lambda: self.render(widget_id, inline=False)
            )
        submitted = False
        label_w = (
            0.0
            if inline
            else max(imgui.calc_text_size(label).x for label in self.labels)
        )
        for index, item in enumerate(self.fields):
            if inline and index:
                imgui.same_line()
            imgui.align_text_to_frame_padding()
            imgui.text_disabled(item.title)
            imgui.same_line(
                0.0 if inline else column if column is not None else label_w + px(16.0)
            )
            item_id = f"##{widget_id}_{item.name}"
            if item.kind in ("enum", "switch"):
                options = _option_texts(item)
                imgui.set_next_item_width(px(110.0 if inline else 180.0))
                current = options[item.selected] if item.selected >= 0 else ""
                if begin_combo(item_id, current):
                    for option_index, option in enumerate(options):
                        if combo_entry(option, item.selected == option_index):
                            item.selected = option_index
                    end_combo()
            elif item.kind == "boolean":
                imgui.push_item_flag(imgui.ItemFlags_.mixed_value, item.checked is None)
                changed, checked = checkbox(item_id, bool(item.checked))
                imgui.pop_item_flag()
                if changed:
                    item.checked = checked
            else:
                hint = _range_hint(item.minimum, item.maximum)
                imgui.set_next_item_width(px(60.0 if inline else 180.0))
                done, item.text = _text_field(item_id, item.text, keys, hint)
                submitted = submitted or done
        return submitted

    def payload(self) -> Payload:
        values = {item.name: item.value() for item in self.fields}
        try:
            return encode_fields(self.transcoder, self.fields, values)
        except FieldError as exc:
            raise ValueError(_field_error_text(exc, self.fields)) from exc

    def set_payload(self, payload: Payload) -> None:
        data = decode_fields(self.transcoder, payload)
        for item in self.fields:
            value = data.get(item.name)
            if item.kind == "enum":
                item.selected = _index_of(value, item.choices)
            elif item.kind == "switch":
                item.selected = _index_of(value, _SWITCH_STATES)
            elif item.kind == "boolean":
                item.checked = bool(value)
            elif value is None:
                item.text = ""
            else:
                item.text = (
                    _number_text(value) if isinstance(value, float) else str(value)
                )

    def clear(self) -> None:
        for item in self.fields:
            item.clear()


# Field values when an "Edit Value" dialog opened, by widget id, restored on Cancel.
_saved_fields: dict[str, list[Any]] = {}


def _edit_in_dialog(
    widget_id: str, fields: list[Any], render: Callable[[], bool]
) -> bool:
    """A button that opens the fields of a compound value in a modal dialog, for a one-line
    bar. OK (or Enter) keeps the entered values, Cancel (or Escape) restores the previous."""
    title = f"{S.DPT_VALUE_EDIT_TITLE}###{widget_id}_edit"
    if imgui.button(f"{S.DPT_VALUE_EDIT}##{widget_id}"):
        _saved_fields[widget_id] = copy.deepcopy(fields)
        imgui.open_popup(title)
    if not begin_dialog(title):
        return False
    submitted = render()
    clicked = dialog_buttons(S.OK, S.CANCEL)
    if clicked == 1:
        fields[:] = _saved_fields.get(widget_id, fields)
    if clicked is not None or submitted:
        _saved_fields.pop(widget_id, None)
        imgui.close_current_popup()
    end_dialog()
    return False


def _float_bits(value: float, width: int) -> int:
    if width == 16:
        return int.from_bytes(bytes(DPT2ByteFloat.to_knx(value).value), "big")
    return int.from_bytes(struct.pack(">f" if width == 32 else ">d", value), "big")


def _bits_float(value: int, width: int) -> float:
    data = value.to_bytes(width // 8, "big")
    if width == 16:
        return float(DPT2ByteFloat.from_knx(DPTArray(data)))
    return float(struct.unpack(">f" if width == 32 else ">d", data)[0])


@dataclass
class _MasterField:
    fmt: FieldFormat
    label: str = ""
    text: str = ""
    # -1: nothing chosen, or a value from the bus that is none of the texts.
    selected: int = 0

    @property
    def whole(self) -> bool:
        return self.fmt.kind in ("unsigned", "signed") and self.fmt.coefficient in (
            None,
            1.0,
        )

    def raw_range(self) -> tuple[int, int]:
        width = self.fmt.width
        if self.fmt.kind == "signed":
            return -(1 << (width - 1)), (1 << (width - 1)) - 1
        return 0, (1 << width) - 1

    def shown(self, raw: float) -> float:
        return raw * (self.fmt.coefficient or 1.0) + (self.fmt.offset or 0.0)

    def limits(self) -> tuple[float | None, float | None]:
        if self.fmt.kind == "float":
            return self.fmt.minimum, self.fmt.maximum
        low, high = self.raw_range()
        minimum, maximum = self.fmt.minimum, self.fmt.maximum
        if (minimum, maximum) == (low, high):
            # Given for the bits, not in shown units (the time period of 287.600).
            minimum = maximum = None
        # Scaled limits are rounded: 255 * 0.3921566 is shown as 100, not 99.99993.
        if minimum is None:
            minimum = round(self.shown(low), 2)
        if maximum is None:
            maximum = round(self.shown(high), 2)
        return minimum, maximum

    def render(
        self, widget_id: str, *, inline: bool, keys: ValueKeys | None = None
    ) -> bool:
        kind = self.fmt.kind
        if kind == "bit":
            for index, label in enumerate(
                (value_text(self.fmt.cleared), value_text(self.fmt.set))
            ):
                if index:
                    imgui.same_line()
                text = label or str(index)
                if radio_button(f"{text}##{widget_id}_{index}", self.selected == index):
                    self.selected = index
            return False
        if kind == "enum":
            texts = self.fmt.texts
            known = texts and self.selected >= 0
            current = value_text(texts[self.selected][1]) if known else ""
            imgui.set_next_item_width(px(170.0 if inline else 260.0))
            if begin_combo(f"##{widget_id}", current):
                for index, (_, text) in enumerate(texts):
                    if combo_entry(
                        f"{value_text(text)}##{index}", self.selected == index
                    ):
                        self.selected = index
                end_combo()
            return False
        if kind == "string":
            imgui.set_next_item_width(px(180.0 if inline else 260.0))
            submitted, self.text = _text_field(f"##{widget_id}", self.text, keys)
            return submitted
        imgui.set_next_item_width(px(140.0 if inline else 200.0))
        submitted, self.text = _text_field(
            f"##{widget_id}", self.text, keys, _range_hint(*self.limits())
        )
        if self.fmt.unit:
            imgui.same_line()
            imgui.text_disabled(self.fmt.unit)
        return submitted

    def bits(self) -> int:
        """The field's value as ``width`` bits (strings are encoded by :meth:`octets`)."""
        kind = self.fmt.kind
        if kind == "reserved":
            return 0
        prefix = f"{self.label}: " if self.label else ""
        if kind in ("bit", "enum") and self.selected < 0:
            raise ValueError(prefix + S.DPT_VALUE_REQUIRED)
        if kind == "bit":
            return self.selected
        if kind == "enum":
            return self.fmt.texts[self.selected][0] if self.fmt.texts else 0
        value = _parse_number(self.text)
        if value is None:
            raise ValueError(prefix + S.DPT_VALUE_NOT_A_NUMBER)
        if self.whole and isinstance(value, float) and not value.is_integer():
            raise ValueError(prefix + S.DPT_VALUE_WHOLE_NUMBER)
        minimum, maximum = self.limits()
        if (minimum is not None and value < minimum) or (
            maximum is not None and value > maximum
        ):
            raise ValueError(
                prefix
                + S.DPT_VALUE_RANGE.format(
                    minimum=_number_text(minimum if minimum is not None else value),
                    maximum=_number_text(maximum if maximum is not None else value),
                )
            )
        plain = (value - (self.fmt.offset or 0.0)) / (self.fmt.coefficient or 1.0)
        if kind == "float":
            return _float_bits(plain, self.fmt.width)
        low, high = self.raw_range()
        raw = max(low, min(high, round(plain)))
        return raw & ((1 << self.fmt.width) - 1)

    def octets(self) -> bytes:
        size = self.fmt.width // 8
        try:
            data = self.text.encode(self.fmt.encoding or "us-ascii")
        except (UnicodeEncodeError, LookupError) as exc:
            raise ValueError(S.DPT_VALUE_INVALID) from exc
        if self.fmt.null_terminated:
            data += b"\x00"
        if len(data) > size:
            raise ValueError(S.DPT_VALUE_TOO_LONG_BYTES(size).format(count=size))
        return data if self.fmt.variable_length else data.ljust(size, b"\x00")

    def show_bits(self, value: int) -> None:
        kind = self.fmt.kind
        if kind == "bit":
            self.selected = value & 1
        elif kind == "enum":
            self.selected = _index_of(value, [raw for raw, _ in self.fmt.texts])
        elif kind == "float":
            self.text = _number_text(self.shown(_bits_float(value, self.fmt.width)))
        elif kind in ("unsigned", "signed"):
            if kind == "signed" and value >= 1 << (self.fmt.width - 1):
                value -= 1 << self.fmt.width
            shown = self.shown(value)
            self.text = str(round(shown)) if self.whole else _number_text(shown)

    def show_octets(self, data: bytes) -> None:
        if self.fmt.null_terminated and b"\x00" in data:
            data = data[: data.index(b"\x00")]
        self.text = data.rstrip(b"\x00").decode(
            self.fmt.encoding or "us-ascii", errors="replace"
        )

    def clear(self) -> None:
        self.text = ""
        # Without texts there is nothing to choose.
        self.selected = 0 if self.fmt.kind == "enum" and not self.fmt.texts else -1


def _master_fields(fmt: CompositeFormat) -> list[_MasterField]:
    """The fields with their labels; several unnamed values are numbered ``Value 1`` ..."""
    unnamed = [
        f
        for f in fmt.fields
        if not f.name and f.kind not in ("reserved", "bit", "enum")
    ]
    fields: list[_MasterField] = []
    number = 0
    for item in fmt.fields:
        label = title_case(item.name)
        if not label and len(unnamed) > 1 and item in unnamed:
            number += 1
            label = S.DPT_VALUE_NUMBERED.format(number=number)
        fields.append(_MasterField(item, label))
    return fields


@dataclass
class _Master(_Editor):
    """A subtype laid out by the KNX master data, one input per field."""

    fields: list[_MasterField]

    @property
    def shown_fields(self) -> list[_MasterField]:
        return [f for f in self.fields if f.fmt.kind != "reserved"]

    @property
    def labels(self) -> list[str]:
        shown = self.shown_fields
        return [f.label for f in shown if f.label] if len(shown) > 1 else []

    def _render_fields(self, widget_id: str, column: float | None = None) -> bool:
        shown = self.shown_fields
        labels = [f.label for f in shown if f.label]
        label_w = max((imgui.calc_text_size(text).x for text in labels), default=0.0)
        submitted = False
        for index, item in enumerate(shown):
            if labels:
                imgui.align_text_to_frame_padding()
                imgui.text_disabled(item.label)
                imgui.same_line(column if column is not None else label_w + px(16.0))
            submitted = item.render(f"{widget_id}_{index}", inline=False) or submitted
        return submitted

    def render(
        self,
        widget_id: str,
        *,
        inline: bool,
        keys: ValueKeys | None = None,
        column: float | None = None,
    ) -> bool:
        shown = self.shown_fields
        if len(shown) == 1:
            return shown[0].render(widget_id, inline=inline, keys=keys)
        if inline:
            return _edit_in_dialog(
                widget_id, self.fields, lambda: self._render_fields(widget_id)
            )
        return self._render_fields(widget_id, column)

    def payload(self) -> Payload:
        value = 0
        width = 0
        tail = b""
        for item in self.fields:
            if item.fmt.kind == "string":
                tail += item.octets()
                continue
            value = (value << item.fmt.width) | item.bits()
            width += item.fmt.width
        if not tail and width <= 6:
            return DPTBinary(value)
        if width % 8:
            raise ValueError(S.DPT_VALUE_INVALID)
        head = value.to_bytes(width // 8, "big") if width else b""
        return DPTArray(head + tail)

    def set_payload(self, payload: Payload) -> None:
        if isinstance(payload, DPTBinary):
            raw_bits, total = int(payload.value), sum(f.fmt.width for f in self.fields)
        else:
            data = bytes(payload.value)
            raw_bits, total = int.from_bytes(data, "big"), len(data) * 8
        if total < sum(f.fmt.width for f in self.fields if f.fmt.kind != "string"):
            return
        position = 0
        for item in self.fields:
            if item.fmt.kind == "string":
                item.show_octets(raw_bits.to_bytes(total // 8, "big")[position // 8 :])
                return
            end = position + item.fmt.width
            item.show_bits((raw_bits >> (total - end)) & ((1 << item.fmt.width) - 1))
            position = end

    def clear(self) -> None:
        for item in self.fields:
            item.clear()


def _complex_fields(transcoder: type[DPTComplex[Any]]) -> list[_Field] | None:
    """The fields of ``transcoder`` as they are before anything is entered."""
    fields = compound_fields(transcoder, _Field)
    for item in fields or []:
        if item.kind == "enum" and item.default in item.choices:
            item.selected = item.choices.index(item.default)
        elif item.kind == "boolean":
            item.checked = bool(item.default)
    return fields


def _translate_forced(fields: Sequence[_Field], sub: int) -> None:
    """The fields of a value with priority (2.x) with the words the monitor shows for it."""
    texts = [translated_forced_value(sub, on) for on in (False, True)]
    for item in fields:
        if item.name == "control":
            item.label = VALUE_S.FIELD_CONTROL
        elif item.name == "value":
            item.label = VALUE_S.FIELD_VALUE
            item.option_labels = [text for text in texts if text is not None]


def _enum_label(member: enum.Enum) -> str:
    return member.name.replace("_", " ").title()


def _editor_for(token: str | None, formats: Mapping[str, DptFormat]) -> _Editor | None:
    token = written_as(token, formats)
    dpt = dpt_from_token(token)
    if not dpt.major:
        return None
    transcoder = transcoder_for(token)
    if dpt.has_subtype:
        fmt = formats.get(f"DPST-{dpt.major}-{dpt.minor}")
    else:
        fmt = formats.get(f"DPT-{dpt.major}")
        if transcoder is None and isinstance(fmt, CompositeFormat):
            return _Master(_master_fields(fmt))
    sub = dpt.minor if dpt.has_subtype else None

    def label(raw: int, english: str) -> str:
        return value_text(translated_value(dpt.major, sub, raw) or english)

    if isinstance(fmt, BitFormat):
        return _Choice(
            [
                (label(0, fmt.cleared), _raw_payload(transcoder, dpt.major, 0)),
                (label(1, fmt.set), _raw_payload(transcoder, dpt.major, 1)),
            ]
        )
    if isinstance(fmt, EnumFormat) and fmt.texts:
        return _Choice(
            [
                (label(raw, text), _raw_payload(transcoder, dpt.major, raw))
                for raw, text in sorted(fmt.texts.items())
            ]
        )
    if transcoder is None:
        if isinstance(fmt, CompositeFormat):
            return _Master(_master_fields(fmt))
        return None
    if issubclass(transcoder, DPTEnum):
        enum_transcoder = cast("type[DPTEnum[Any]]", transcoder)
        members = cast("list[enum.Enum]", enum_transcoder.get_valid_values())
        payloads = [(m, enum_transcoder.to_knx(m)) for m in members]
        return _Choice([(label(_raw_value(p), _enum_label(m)), p) for m, p in payloads])
    if issubclass(transcoder, DPTNumeric):
        unit = (
            (fmt.unit if isinstance(fmt, NumberFormat) else "") or transcoder.unit or ""
        )
        return _Number(transcoder, unit)
    if issubclass(transcoder, DPTString) or transcoder.__name__.startswith(
        "DPTCharacter"
    ):
        return _Text(transcoder)
    if issubclass(transcoder, DPTComplex):
        complex_transcoder = cast("type[DPTComplex[Any]]", transcoder)
        fields = _complex_fields(complex_transcoder)
        if fields:
            if dpt.major == 2:
                _translate_forced(fields, sub or 1)
            return _Fields(complex_transcoder, fields)
    if isinstance(fmt, CompositeFormat):
        return _Master(_master_fields(fmt))
    return _Free(cast("type[DPTBase]", transcoder))


def _translate_again(editor: _Editor | None, new: _Editor | None) -> None:
    """Give ``editor`` the texts of ``new``, the same one in the language chosen now. What is
    entered stays."""
    if isinstance(editor, _Choice) and isinstance(new, _Choice):
        editor.options = new.options
    elif isinstance(editor, _Fields) and isinstance(new, _Fields):
        for item, other in zip(editor.fields, new.fields, strict=True):
            item.label, item.option_labels = other.label, other.option_labels


def _payload_of(editor: _Editor) -> Payload | None:
    """What is entered, None when it is no value of the type."""
    try:
        return editor.payload()
    except (ConversionError, OverflowError, ValueError):
        return None


def _takes(editor: _Editor, payload: Payload, same_main: bool) -> bool:
    """Whether ``payload`` has the size of the type of ``editor``. A few bits do not tell theirs:
    they are only taken from a type with the same main number (``same_main``)."""
    if isinstance(payload, DPTBinary):
        return same_main
    if isinstance(editor, _Choice):
        return True  # it only takes one of its options
    size = len(payload.value)
    if isinstance(editor, _Master):
        if any(item.fmt.kind == "string" for item in editor.fields):
            return same_main
        width = sum(item.fmt.width for item in editor.fields)
        return width > 6 and width == size * 8
    if isinstance(editor, (_Number, _Text, _Free, _Fields)):
        transcoder = editor.transcoder
        return transcoder.payload_type is DPTArray and transcoder.payload_length == size
    return False


@dataclass(frozen=True)
class KeptValue:
    """What was entered in a :class:`DptValueInput`, as it was entered."""

    token: str
    formats: int
    separators: tuple[str, str]
    locale: str
    editor: _Editor
    payload: Payload | None
    """The value encoded, None when it was not (yet) one of the type."""
    cleared: _Editor | None = None
    """The empty fields while nothing was entered in them (see :class:`DptValueInput`)."""

    def same(self, other: KeptValue) -> bool:
        """Whether both are the same value of the same type."""
        if self.token != other.token:
            return False
        if self.payload is not None and other.payload is not None:
            return self.payload == other.payload
        return self.editor == other.editor


def _separators() -> tuple[str, str]:
    regional = regional_format()
    return regional.decimal, regional.group


@dataclass
class DptValueInput:
    """Keeps the entered value of one input; the editor follows the DPT shown."""

    widget_id: str
    _key: tuple[str | None, int] | None = None
    _editor: _Editor | None = None
    # Counts the editors: imgui keeps the text being typed by the field's id, so the field of a
    # new editor has another id. Otherwise text typed for one type would be sent as the next.
    _made: int = 0
    error: str = ""
    _locale: str = ""
    # The editor as it was left empty for a value that does not fit its type: nothing is written
    # until something is entered, also where empty fields are a value (a text).
    _cleared: _Editor | None = None

    @property
    def _nothing_entered(self) -> bool:
        return self._cleared is not None and self._editor == self._cleared

    def _sync(self, token: str | None, formats: Mapping[str, DptFormat]) -> None:
        key = (token, id(formats))
        locale = get_locale()
        if key == self._key and locale != self._locale:
            self._locale = locale
            new = _editor_for(token, formats)
            _translate_again(self._editor, new)
            _translate_again(self._cleared, new)
        elif key != self._key:
            same_type = self._key is not None and self._key[0] == token
            before, empty = self._editor, self._nothing_entered
            self._key = key
            self._locale = locale
            self._editor = _editor_for(token, formats)
            if same_type and before is not None and self._editor is not None:
                self._carry_over(before, empty)
                return
            self._cleared = None
            self._made += 1
            self.error = ""

    def _carry_over(self, before: _Editor, empty: bool) -> None:
        """The master data was loaded again while ``before`` was shown: keep what is entered in
        it, or that nothing is (``empty``), rather than start with the defaults of the new editor.
        They would be written although nobody chose them."""
        new = self._editor
        assert new is not None
        blank, new_blank = copy.deepcopy(before), copy.deepcopy(new)
        blank.clear()
        new_blank.clear()
        if blank == new_blank:
            # The same fields: also what is only half entered stays.
            self._editor = before
            if self._cleared is not None:
                self._cleared = new_blank
            return
        self._made += 1
        self.error = ""
        payload = None if empty else _payload_of(before)
        new.clear()
        self._cleared = new_blank
        if payload is not None and _takes(new, payload, same_main=True):
            self._show(new, payload)

    def reset(self) -> None:
        """Start empty the next time it is shown."""
        self._key = None
        self._editor = None
        self._cleared = None
        self.error = ""

    def keep(self, token: str) -> KeptValue | None:
        """What is entered for the type ``token``, for :meth:`bring_back`; None while another type
        is shown, or one no value can be entered for."""
        if self._key is None or self._key[0] != token or self._editor is None:
            return None
        return KeptValue(
            token,
            self._key[1],
            _separators(),
            self._locale,
            copy.deepcopy(self._editor),
            None if self._nothing_entered else _payload_of(self._editor),
            copy.deepcopy(self._cleared),
        )

    def bring_back(
        self,
        token: str | None,
        formats: Mapping[str, DptFormat],
        kept: KeptValue | None,
    ) -> None:
        """Show what was ``kept`` as a value of the type ``token``: as it was entered while that
        is still the type, else the same octets. Empty when they do not fit ``token``: nothing can
        be written then until a value is entered."""
        # Always a new editor: imgui would keep the text of a field that has the keyboard.
        self.reset()
        if token is None:
            return
        self._sync(token, formats)
        if self._editor is None or kept is None:
            return
        if self._key == (kept.token, kept.formats) and kept.separators == _separators():
            self._editor = copy.deepcopy(kept.editor)
            self._cleared = copy.deepcopy(kept.cleared)
            self._locale = kept.locale
            self._sync(token, formats)
            return
        self._editor.clear()
        self._cleared = copy.deepcopy(self._editor)
        if kept.payload is None:
            return
        same_main = dpt_from_token(token).major == dpt_from_token(kept.token).major
        if _takes(self._editor, kept.payload, same_main):
            self.set_payload(token, formats, kept.payload)

    def can_write(self, token: str | None, formats: Mapping[str, DptFormat]) -> bool:
        """Whether there is a field for a value, and not one left empty for want of a value that
        fits (see :meth:`bring_back`)."""
        self._sync(token, formats)
        return self._editor is not None and not self._nothing_entered

    def field_labels(
        self, token: str | None, formats: Mapping[str, DptFormat]
    ) -> list[str]:
        """The labels of a value entered in several labelled fields; empty otherwise."""
        self._sync(token, formats)
        if isinstance(self._editor, (_Fields, _Master)):
            return self._editor.labels
        return []

    def render(
        self,
        token: str | None,
        formats: Mapping[str, DptFormat],
        *,
        inline: bool = False,
        column: float | None = None,
        keys: ValueKeys | None = None,
    ) -> bool:
        """Draw the input; ``True`` when Enter was pressed in one of its text fields. ``keys``
        gets Up and Down pressed in one, with ``inline`` only.

        With ``column``, the fields of a compound value are drawn below each other with their
        labels at the line start and the inputs at ``column`` (see :meth:`field_labels`)."""
        self._sync(token, formats)
        if self._editor is None:
            imgui.text_disabled(S.DPT_VALUE_UNSUPPORTED)
            return False
        imgui.push_id(self._made)
        if column is not None and isinstance(self._editor, (_Fields, _Master)):
            submitted = self._editor.render(self.widget_id, inline=False, column=column)
        else:
            submitted = self._editor.render(
                self.widget_id, inline=inline, keys=keys if inline else None
            )
        imgui.pop_id()
        return submitted

    def payload(self) -> Payload | None:
        """The entered value encoded, or ``None`` with :attr:`error` set."""
        if self._editor is None:
            self.error = S.DPT_VALUE_UNSUPPORTED
            return None
        if self._nothing_entered:
            self.error = S.DPT_VALUE_REQUIRED
            return None
        try:
            payload = self._editor.payload()
        except (ConversionError, OverflowError):
            self.error = S.DPT_VALUE_INVALID
            return None
        except ValueError as exc:
            self.error = str(exc)
            return None
        self.error = ""
        return payload

    def set_payload(
        self, token: str | None, formats: Mapping[str, DptFormat], payload: Payload
    ) -> None:
        """Show ``payload`` (e.g. a value seen on the bus) as the entered value."""
        self._sync(token, formats)
        if self._editor is not None:
            self._show(self._editor, payload)

    def _show(self, editor: _Editor, payload: Payload) -> None:
        try:
            editor.set_payload(payload)
        except Exception:
            return
        if _payload_of(editor) is not None:
            self._cleared = None
