"""How a parameter's value is shown as text, and what a search finds: a parameter by its label
or its shown value, and where asked for by another option it offers. Without ImGui: the MCP tools
search the same way."""

from __future__ import annotations

from xknxeditor.app.float_format import format_float, same_number
from xknxeditor.app.local_time import format_date
from xknxeditor.app.messages import S
from xknxeditor.app.regional import regional_format
from xknxeditor.app.time_format import format_time
from xknxeditor.app.word_search import Words, has_words, missing_words, search_text
from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.prod.parser_v2.ui import UiParameter
from xknxeditor.prod.parser_v2.ui.parameter import (
    CheckBoxWidget,
    DateWidget,
    EnumChoice,
    EnumWidget,
    FloatSliderWidget,
    FloatWidget,
    PictureWidget,
    RawDataWidget,
    TimeWidget,
)


def choice_text(choice: EnumChoice) -> str:
    """The text of an enumeration entry; one shown only as its icon (a colour) has the icon's
    name where no icon can be drawn."""
    return choice.label or choice.icon or str(choice.value)


def value_display(param: UiParameter, value: str) -> str:
    """``value`` as shown for ``param``: an enum value as its label, a float, date or time in
    its format, a checkbox as "On" or "Off"."""
    widget = param.widget
    if isinstance(widget, CheckBoxWidget):
        return S.PARAM_ON if value == "1" else S.PARAM_OFF
    if isinstance(widget, EnumWidget):
        for choice in widget.choices:
            if str(choice.value) == value:
                return choice_text(choice)
    if isinstance(widget, FloatWidget | FloatSliderWidget) and value:
        return format_float(value, decimal=regional_format().decimal)
    if isinstance(widget, DateWidget):
        return format_date(value, widget.display_the_year, regional_format())
    if isinstance(widget, TimeWidget):
        hint = widget.hint.value if widget.hint is not None else None
        return format_time(value, widget.unit.value, hint)
    return value


def is_decimal(param: UiParameter) -> bool:
    """Whether the values of ``param`` are decimal numbers, which can be written in several ways."""
    return isinstance(param.widget, FloatWidget | FloatSliderWidget)


def same_value(param: UiParameter, a: str, b: str) -> bool:
    """Whether two stored values of ``param`` are the same: decimal numbers as numbers, everything
    else as it is stored."""
    return a == b or (is_decimal(param) and same_number(a, b))


def is_changed(param: UiParameter) -> bool:
    """Whether ``param`` has another value than its default."""
    return not same_value(param, param.value, param.default_value)


def shows_as_text(param: UiParameter) -> bool:
    """A read-only parameter is shown as its value; a checkbox keeps its (disabled) box."""
    return param.access == Access.READ and not isinstance(
        param.widget, CheckBoxWidget | PictureWidget
    )


def _value_texts(param: UiParameter) -> tuple[str, ...]:
    """The texts the value is found by: as it is shown, a float also with a point. Empty for a
    value that shows no text."""
    match param.widget:
        case CheckBoxWidget() | PictureWidget():
            return ()
        case RawDataWidget() | None if not shows_as_text(param):
            return ()
        case FloatWidget() | FloatSliderWidget():
            return value_display(param, param.value), param.value
        case _:
            return (value_display(param, param.value),)


def parameter_search_text(param: UiParameter) -> str:
    """What the words of a search are looked for in: the parameter's label and shown value."""
    return search_text((param.label, *_value_texts(param)))


def parameter_matches(param: UiParameter, words: Words) -> bool:
    """Whether every one of ``words`` is in the parameter's label or shown value."""
    return has_words(words, parameter_search_text(param))


def matching_option(param: UiParameter, words: Words) -> EnumChoice | None:
    """The first option of ``param``, other than the chosen one, with which it would be found:
    every one of ``words`` is in the label or the option's text, and not all are in the label.
    ``None`` for a parameter the user cannot change. Ask only for one that does not match as it
    is (:func:`parameter_matches`)."""
    widget = param.widget
    if not isinstance(widget, EnumWidget) or param.access != Access.READ_WRITE:
        return None
    left = missing_words(words, param.label.casefold())
    if not left:
        return None
    for choice in widget.choices:
        if (
            has_words(left, choice_text(choice).casefold())
            and str(choice.value) != param.value
        ):
            return choice
    return None
