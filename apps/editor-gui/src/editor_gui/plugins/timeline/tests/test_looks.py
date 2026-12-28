"""Which color and kind of line each ticked group address of the Timeline gets, and keeps."""

from __future__ import annotations

import itertools
import math

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.timeline.looks import LOOKS, PALETTE, Looks

_ALL = range(1, 1000)


def test_a_look_is_kept_until_the_address_is_unticked() -> None:
    looks = Looks()
    for count in range(1, 6):
        looks.update(range(1, count + 1), _ALL)
    before = {raw: looks.get(raw) for raw in range(1, 6)}
    assert [*before.values()] == LOOKS[:5]
    looks.update({1, 3, 4, 5}, _ALL)
    assert looks.get(2) is None
    looks.update({1, 3, 4, 5, 9}, _ALL)
    assert looks.get(9) == before[2]
    assert all(looks.get(raw) == before[raw] for raw in (1, 3, 4, 5))


def test_a_deleted_address_has_its_look_again_but_takes_none_from_others() -> None:
    looks = Looks()
    looks.update({1, 2}, _ALL)
    first = looks.get(1)
    # Deleted, and there again (Undo).
    looks.update({1, 2}, {2})
    looks.update({1, 2}, _ALL)
    assert looks.get(1) == first
    # Of another project now: its color is free there.
    looks.update({1, 2, 70}, {70, 71})
    assert looks.get(70) == first
    looks.update({1, 2, 70}, {1, 2, 70})
    given = [looks.get(raw) for raw in (1, 2, 70)]
    assert len(set(given)) == 3 and given[2] == first


def test_more_addresses_than_colors_differ_in_the_line() -> None:
    looks = Looks()
    looks.update(range(1, 41), _ALL)
    assert len({looks.get(raw) for raw in range(1, 41)}) == 40
    assert len(PALETTE) == 10
    assert {look.dashes for look in LOOKS[:10]} == {()}
    assert all(look.dashes for look in LOOKS[10:])
    # Beyond all looks they begin again, without an error.
    looks.update(range(1, 60), _ALL)
    assert looks.get(41) == LOOKS[0]


def test_dashes_go_on_from_one_step_to_the_next() -> None:
    whole, dashed = LOOKS[0], LOOKS[10]
    assert [*whole.parts(3.0, 50.0, 1.0)] == [[3.0, 50.0]]
    assert [*dashed.parts(0.0, 30.0, 1.0)] == [[0.0, 9.0], [13.0, 22.0], [26.0, 30.0]]
    assert [*dashed.parts(0.0, 5.0, 1.0), *dashed.parts(5.0, 20.0, 1.0)] == [
        [0.0, 5.0],
        [5.0, 9.0],
        [13.0, 20.0],
    ]
    assert [*dashed.parts(10.0, 12.0, 1.0)] == []
    assert [*dashed.parts(0.0, 30.0, 2.0)] == [[0.0, 18.0], [26.0, 30.0]]


def _linear(color: imgui.ImVec4) -> list[float]:
    return [
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        for c in (color.x, color.y, color.z)
    ]


def _luminance(color: imgui.ImVec4) -> float:
    red, green, blue = _linear(color)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _oklab(color: imgui.ImVec4) -> tuple[float, float, float]:
    r, g, b = _linear(color)
    long = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    medium = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    short = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (
        0.2104542553 * long + 0.793617785 * medium - 0.0040720468 * short,
        1.9779984951 * long - 2.428592205 * medium + 0.4505937099 * short,
        0.0259040371 * long + 0.7827717662 * medium - 0.808675766 * short,
    )


@pytest.mark.parametrize(
    ("light", "background"), [(False, (35, 36, 38)), (True, (242, 242, 242))]
)
def test_the_colors_differ_from_each_other_and_from_the_background(
    light: bool, background: tuple[int, int, int]
) -> None:
    colors = [pair[light] for pair in PALETTE]
    behind = _luminance(imgui.ImVec4(*(c / 255 for c in background), 1.0))
    for color in colors:
        low, high = sorted((_luminance(color), behind))
        assert (high + 0.05) / (low + 0.05) >= 3
    closest = min(
        math.dist(_oklab(a), _oklab(b)) for a, b in itertools.combinations(colors, 2)
    )
    assert closest > 0.11
