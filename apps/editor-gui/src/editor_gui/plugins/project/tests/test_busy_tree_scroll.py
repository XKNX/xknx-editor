"""A tree is drawn without its rows while another thread holds the project, and comes back
scrolled to where it was."""

from __future__ import annotations

from pathlib import Path

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from ._tree_user import build_project, tree_user

# The trees and the areas they scroll in.
_TREES = {
    "buildings": "##spaces_tree",
    "topology": "##topology_tree",
    "group addresses": "##ga_tree",
}


@pytest.mark.parametrize("tree", _TREES)
def test_the_tree_stays_where_it_is_scrolled_to(
    tree: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    files, folder = tmp_path / "files", tmp_path / "open"
    files.mkdir()
    folder.mkdir()
    build_project(files)
    # Side by side with the others, so there is less room for it than it needs.
    trees = [tree, *(t for t in _TREES if t != tree)]
    with tree_user(monkeypatch, files, folder, *trees) as user:
        for number in range(12):
            user.project.create_space(None, "Building", f"House {number}")
            user.project.create_area(number + 3, f"Area {number}", "MT-0")
            user.project.create_group_range(None, f"Main {number}")
        user.frames(5)
        area = next(
            window
            for window in reversed(imgui.get_current_context().windows)
            if _TREES[tree] in window.name
        )
        internal.set_scroll_y(area, 40.0)
        user.frames(3)
        assert area.scroll.y == 40.0
        user.frames_while_busy()
        assert area.scroll.y == 40.0
