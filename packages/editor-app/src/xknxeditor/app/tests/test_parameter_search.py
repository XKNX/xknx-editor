"""The search of the parameter views: a parameter is found by its label and its shown value."""

import pytest

from xknxeditor.app import parameter_search
from xknxeditor.app.parameter_search import parameter_matches
from xknxeditor.app.regional import RegionalFormat
from xknxeditor.app.word_search import search_words
from xknxeditor.namespaces.intermediate import (
    ParameterTypeTypeDateEncoding,
    ParameterTypeTypeFloatEncoding,
    ParameterTypeTypeRestrictionBase,
    ParameterTypeTypeTimeUihint,
    ParameterTypeTypeTimeUnit,
)
from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.prod.parser_v2.ui.parameter import (
    CheckBoxWidget,
    DateWidget,
    EnumChoice,
    EnumWidget,
    FloatWidget,
    NumberWidget,
    PictureWidget,
    RawDataWidget,
    TextWidget,
    TimeWidget,
    UiParameter,
    Widget,
)

_ENUM = EnumWidget(
    choices=(
        EnumChoice(value=10, label="Switching", id="a"),
        EnumChoice(value=20, label="Straße", id="b"),
        EnumChoice(value=30, label="", id="c", icon="color_red"),
    ),
    base=next(iter(ParameterTypeTypeRestrictionBase)),
)
_FLOAT = FloatWidget(min=0, max=10, encoding=next(iter(ParameterTypeTypeFloatEncoding)))
_TIME = TimeWidget(
    unit=ParameterTypeTypeTimeUnit.SECONDS,
    min=0,
    max=9999,
    hint=ParameterTypeTypeTimeUihint("Duration_hhmmss"),
)
_DATE = DateWidget(encoding=next(iter(ParameterTypeTypeDateEncoding)))


@pytest.fixture(autouse=True)
def german(monkeypatch: pytest.MonkeyPatch) -> None:
    from xknxeditor.app.regional import _language_format

    regional: RegionalFormat = _language_format("de")
    monkeypatch.setattr(parameter_search, "regional_format", lambda: regional)


@pytest.mark.parametrize(
    ("widget", "value", "needle", "found"),
    [
        (TextWidget(), "Kitchen", "kitch", True),
        (NumberWidget(min=0, max=99), "42", "42", True),
        # An enumeration by the text of the chosen entry: not by its number, nor another entry.
        (_ENUM, "10", "switching", True),
        (_ENUM, "10", "10", False),
        (_ENUM, "10", "straße", False),
        (_ENUM, "20", "straße", True),
        (_ENUM, "20", "STRASSE", True),
        (_ENUM, "30", "color_red", True),
        # A float with the regional decimal separator or a point.
        (_FLOAT, "0.5", "0,5", True),
        (_FLOAT, "0.5", "0.5", True),
        (_TIME, "90", "01:30", True),
        (_DATE, "2026-12-24", "24.12.2026", True),
        # What shows no text has none to find.
        (CheckBoxWidget(), "1", "1", False),
        (RawDataWidget(max_size=4), "abc", "abc", False),
        (PictureWidget(ref_id="x"), "abc", "abc", False),
        (None, "abc", "abc", False),
    ],
)
def test_the_shown_value_is_found(
    widget: Widget, value: str, needle: str, found: bool
) -> None:
    parameter = UiParameter(ref_id="P-1", label="Label", value=value, widget=widget)
    assert parameter_matches(parameter, search_words(needle)) is found
    assert parameter_matches(parameter, search_words("LABEL"))


def test_every_word_is_in_the_label_or_the_value_in_any_order() -> None:
    parameter = UiParameter(
        ref_id="P-1", label="Room Name", value="Large Kitchen", widget=TextWidget()
    )
    for text in ("kitchen name", "NAME kitchen", "kitchen large", ""):
        assert parameter_matches(parameter, search_words(text)), text
    assert not parameter_matches(parameter, search_words("name cellar"))


@pytest.mark.parametrize("widget", [RawDataWidget(max_size=4), None])
def test_a_read_only_value_shown_as_text_is_found(widget: Widget) -> None:
    parameter = UiParameter(
        ref_id="P-1", label="Label", value="0A1B", widget=widget, access=Access.READ
    )
    assert parameter_matches(parameter, search_words("0a1b"))
