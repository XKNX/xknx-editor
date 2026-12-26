"""What the MDT layout window stores, and what its preview shows."""

from typing import Any

import pytest

from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.strings import S
from xknxeditor.vendor.mdt.layout import TILE_SIZES, Tile, parameter_map

from .mdt_window import Rect, Window
from .mdt_window import window as window
from .test_mdt_service import add_device
from .test_mdt_service import project as project


def add_display(project: ProjectService, *, pages: int = 1, address: int = 5) -> int:
    """A made-up device with the function "Light"."""
    fields = {}
    for (param, ref), (field, _, orientation) in parameter_map().items():
        if orientation != "H":
            value = "Home" if field == "PageName" else "0"
            fields[f"P-{param}_R-{max(1, ref)}"] = value
    return add_device(
        project,
        "M-0083_A-018C-10-0000",
        {2: {"P-1_R-1": "Light"}, 3: fields},
        pages=pages,
        address=address,
    )


@pytest.fixture
def node(project: ProjectService) -> int:
    return add_display(project)


def page(project: ProjectService, node: int, number: int = 1) -> dict[str, Any]:
    pages = project.mdt_layout(node)["pages"]
    return next(p for p in pages if p["number"] == number)


def previewed(window: Window) -> list[Rect]:
    """The tiles of the preview, in pixels of the display."""
    (x0, y0, x1, _), _ = window.rects[0]
    scale = (x1 - x0) / 720
    return [
        (
            round((a - x0) / scale),
            round((b - y0) / scale),
            round((c - x0) / scale),
            round((d - y0) / scale),
        )
        for (a, b, c, d), _color in window.rects[1:]
    ]


def expected(tiles: Any) -> list[Rect]:
    result: list[Rect] = []
    for tile in tiles:
        x, y = Tile(**tile).position("V")
        w, h = TILE_SIZES[tile["kind"]]
        result.append((x, y, x + w, y + h))
    return result


def test_a_layout_is_stored_as_chosen_and_previewed(
    project: ProjectService, node: int, window: Window
) -> None:
    before = page(project, node)
    cursor = project.cursor
    window.frame()
    assert previewed(window) == []
    window.click(S.BTN_ADD)
    window.enter = {
        S.PLUGIN_PARAMS_NAME: "Hall",
        S.PREFLIGHT_COL_SIZE: 1,
        S.MDT_LAYOUT_FIELDS["transparency"]: 2,
        S.MDT_LAYOUT_FIELDS.get("x", "X"): 10,
        S.MDT_LAYOUT_FIELDS.get("y", "Y"): 30,
        S.MDT_LAYOUT_FIELDS["color"]: 2,
        M.PANEL_FUNCTION: 1,
    }
    window.frame()
    assert window.enter == {}
    window.click(S.BTN_ADD)
    window.enter = {S.MDT_LAYOUT_FIELDS.get("y", "Y"): 700}
    window.frame()
    assert project.cursor == cursor
    window.click(S.BTN_SAVE)
    first = dict(x=10, y=30, kind=1, function=1, transparency=29, color=2)
    second = dict(x=19, y=700, kind=2, function=0, transparency=255, color=0)
    assert page(project, node)["name"] == "Hall"
    assert page(project, node)["tiles"] == (first, second)
    assert project.cursor == cursor + 1
    assert previewed(window) == expected([first, second])

    # A click in the preview chooses the tile below it, and Remove removes that one.
    assert window.values[S.MDT_LAYOUT_FIELDS["tile"]] == 2
    window.click("##layout", x=100 / 720, y=100 / 1440)
    assert window.values[S.MDT_LAYOUT_FIELDS["tile"]] == 1
    window.click(S.PLUGIN_PARAMS_REMOVE)
    window.click(S.BTN_SAVE)
    assert page(project, node)["tiles"] == (second,)
    assert previewed(window) == expected([second])

    for _ in range(2):
        assert project.undo()
    window.frame()
    assert page(project, node) == before
    assert previewed(window) == []


def test_a_layout_that_was_refused_stays_to_be_saved_later(
    project: ProjectService, node: int, window: Window
) -> None:
    refused: list[str] = []
    window.click(S.BTN_ADD)
    project.set_programming_guard(lambda _node: "Being programmed", refused.append)
    window.click(S.BTN_SAVE)
    assert refused == ["Being programmed"]
    assert page(project, node)["tiles"] == ()
    assert len(previewed(window)) == 1
    project.set_programming_guard(lambda _node: None, refused.append)
    window.click(S.BTN_SAVE)
    assert len(page(project, node)["tiles"]) == 1


def test_a_tile_outside_the_display_is_not_stored(
    project: ProjectService, node: int, window: Window
) -> None:
    cursor = project.cursor
    window.click(S.BTN_ADD)
    window.enter = {S.MDT_LAYOUT_FIELDS.get("y", "Y"): 1400}
    window.frame()
    assert "Tile coordinates are outside the display" in window.click(S.BTN_SAVE)
    assert project.cursor == cursor
    assert page(project, node)["tiles"] == ()


def test_a_page_takes_twelve_tiles(
    project: ProjectService, node: int, window: Window
) -> None:
    for _ in range(13):
        window.click(S.BTN_ADD)
    assert len(previewed(window)) == 12


def test_a_device_without_pages_says_so(
    project: ProjectService, window: Window
) -> None:
    add_device(project, "M-0083_A-018C-10-0000")
    assert window.frame() == [S.MDT_NO_PAGES]


@pytest.mark.parametrize(
    ("field", "typed", "shown"),
    [("tile", 99, 2), ("tile", -50, 1), ("page", 99, 2), ("page", -50, 1)],
)
def test_a_tile_or_page_that_does_not_exist_can_not_be_typed(
    project: ProjectService, window: Window, field: str, typed: int, shown: int
) -> None:
    add_display(project, pages=2)
    window.frame()
    for _ in range(2):
        window.click(S.BTN_ADD)
        window.frame()
    window.enter = {S.MDT_LAYOUT_FIELDS[field]: typed}
    window.frame()
    assert window.values[S.MDT_LAYOUT_FIELDS[field]] == shown
    window.frame()
    assert window.values[S.MDT_LAYOUT_FIELDS[field]] == shown
