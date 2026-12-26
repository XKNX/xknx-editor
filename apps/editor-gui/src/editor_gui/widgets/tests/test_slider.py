"""A value typed into a slider for whole numbers stays within its range."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.tests.slider_input import type_into_slider
from editor_gui.widgets.slider import slider_int


@pytest.fixture(autouse=True)
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    yield
    imgui.destroy_context(ctx)


@pytest.mark.parametrize(
    ("typed", "expected"), [("7", 7), ("99", 16), ("0", 1), ("-50", 1)]
)
def test_a_typed_value_stays_within_the_range(typed: str, expected: int) -> None:
    values = [3]

    def render() -> None:
        changed, value = slider_int("##channel", values[-1], 1, 16)
        if changed:
            values.append(value)

    type_into_slider(render, "##channel", typed)
    assert values[-1] == expected
    assert all(1 <= value <= 16 for value in values)
