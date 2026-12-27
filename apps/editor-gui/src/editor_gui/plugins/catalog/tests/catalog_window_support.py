from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.catalog.strings import S
from xknxeditor.app.plugins.catalog.tests._catalog_window import (
    BLACK,
    NEW,
    OLD,
    WHITE,
    Version,
)

from ._catalog_window import CatalogWindow

ALL: tuple[Version, ...] = ((WHITE, OLD), (WHITE, NEW), (BLACK, OLD))
LINE, ROOM = "##catalog_add_line_top", "##catalog_add_space"
GIRA = "GIRA Giersiepen"
ADD = S.CATALOG_DETAIL_ADD


@pytest.fixture
def empty(
    context: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[CatalogWindow]:
    """The window with an empty local catalog, and a project with the lines 1.1 and 1.2, a kitchen
    and a hall."""
    window = CatalogWindow(monkeypatch, tmp_path)
    project = window.project
    area = next(a for a in project.get_areas() if a.area_number == 1)
    project.create_line(area.id, 2, medium_type="MT-0")
    building = project.get_space_tree()[0].id
    for name in ("Kitchen", "Hall"):
        project.create_space(building, "Room", name)
    yield window
    project.close()


@pytest.fixture
def window(empty: CatalogWindow) -> CatalogWindow:
    """The window with every product in the local catalog, listed."""
    empty.provide(*ALL)
    empty.click(GIRA)
    return empty


def _line(window: CatalogWindow, address: str) -> str:
    """The text of a line, as the picker and "Add to" list it."""
    return next(
        text
        for _segment, text in window.project.segment_choices()
        if text.startswith(address)
    )


def _place(window: CatalogWindow, line: str, room: str) -> None:
    window.pick(LINE, _line(window, line))
    texts = window.plugin._space_options()  # pyright: ignore[reportPrivateUsage]
    window.pick(ROOM, next(text for _id, text in texts if text.endswith(room)))


@pytest.fixture
def online(empty: CatalogWindow) -> CatalogWindow:
    """The Online tab with the catalog fetched."""
    empty.click(S.TAB_ONLINE)
    empty.click(S.BTN_ONLINE_CATALOG)
    empty.work()
    return empty


W_ONLINE, B_ONLINE = "White  (5192 00)", "Black  (5192 01)"


def _browse(online: CatalogWindow) -> None:
    online.click("Gira  (M-0008)")
    online.work()
    for section in ("Dark", "Light"):
        online.click(section)
