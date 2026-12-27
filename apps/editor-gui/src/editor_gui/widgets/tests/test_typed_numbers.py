"""Decimals typed into imgui's own number fields, whichever separator the system uses."""

from __future__ import annotations

import locale
from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.tests.slider_input import type_into_slider


@pytest.fixture(params=["C", "de_DE.UTF-8", "fr_FR.UTF-8"])
def number_format(request: pytest.FixtureRequest) -> Iterator[None]:
    before = locale.setlocale(locale.LC_NUMERIC)
    try:
        locale.setlocale(locale.LC_NUMERIC, request.param)
    except locale.Error:
        pytest.skip(f"{request.param} is not installed")
    context = imgui.create_context()
    yield
    imgui.destroy_context(context)
    locale.setlocale(locale.LC_NUMERIC, before)


@pytest.mark.usefixtures("number_format")
@pytest.mark.parametrize(
    ("typed", "expected"),
    [("0.5", 0.5), ("0,5", 0.5), ("-2,25", -2.25), ("3", 3.0)],
)
def test_decimals_are_taken_with_a_comma_or_a_point(
    typed: str, expected: float
) -> None:
    values = [1.0]

    def render() -> None:
        changed, value = imgui.slider_float("##value", values[-1], -9.0, 9.0)
        if changed:
            values.append(value)

    type_into_slider(render, "##value", typed)
    assert values[-1] == pytest.approx(expected)
