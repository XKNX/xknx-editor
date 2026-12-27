"""The entries of the command palette for the menus of the plugins and the tabs of the panels."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Protocol

from editor_gui.app.palette_project import PATH_SEPARATOR
from editor_gui.app.palette_search import PaletteItem
from editor_gui.widgets.menu_action import MenuAction
from editor_gui.widgets.tab_request import Tab


class TabbedPanel(Protocol):
    def tabs(self) -> list[Tab]: ...
    def open_tab(self, key: str) -> None: ...


def menu_items(menu: str, actions: Iterable[MenuAction]) -> list[PaletteItem]:
    """The items of ``menu`` that can run now."""
    return [
        PaletteItem(
            action.label,
            PATH_SEPARATOR.join(part for part in (menu, action.section) if part),
            action.run,
        )
        for action in actions
        if action.enabled
    ]


def tab_items(
    panel: str, tabbed: TabbedPanel, show: Callable[[], None]
) -> list[PaletteItem]:
    """The tabs of the panel labelled ``panel``, which ``show`` brings to the front."""

    def open_tab(key: str) -> None:
        tabbed.open_tab(key)
        show()

    return [
        PaletteItem(tab.label, panel, lambda key=tab.key: open_tab(key))
        for tab in tabbed.tabs()
    ]


def recent_items(
    where: str, paths: Sequence[str], open_project: Callable[[str], object]
) -> list[PaletteItem]:
    """The projects opened last, found by their whole path; those of the same name show
    their folder."""
    names = Counter(Path(path).name for path in paths)
    return [
        PaletteItem(
            Path(path).name if names[Path(path).name] == 1 else path,
            where,
            lambda path=path: open_project(path),
            description=path,
            is_path=names[Path(path).name] > 1,
        )
        for path in paths
    ]
