from typing import Any

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.mdt_service_support import add_device
from xknxeditor.vendor.mdt.layout import TILE_SIZES, Tile, parameter_map

from .mdt_window import Rect, Window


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
