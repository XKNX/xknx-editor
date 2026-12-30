"""A line or segment asked for elsewhere (Health) is selected in the Topology tree, with the
branches it is in open and a filter that hides it cleared."""

from __future__ import annotations

from pathlib import Path

import pytest

from ._tree_user import TreeUser, build_project, tree_user


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


def _segment(user: TreeUser, name: str) -> tuple[int, int]:
    """The line 1.2 and its segment ``name`` ("" for the line's main segment)."""
    line = next(
        ln
        for area in user.project.get_areas()
        for ln in user.project.get_lines(area.id)
        if ln.name == "Garage"
    )
    assert line.main_segment_id is not None
    ids = {"": line.main_segment_id, **{s.name: s.id for s in line.segments}}
    return line.id, ids[name]


def _drawn(user: TreeUser, row: str) -> bool:
    user.frames(3)
    return any(label.endswith(row) for label in user.drawn)


@pytest.mark.parametrize("name", ["", "Annex"])
def test_the_row_is_selected_in_closed_branches(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    with tree_user(monkeypatch, files, tmp_path, "topology") as user:
        line, segment = _segment(user, name)
        element = ("segment", segment) if name else ("line", line)
        row = f"##{element[0]}_{element[1]}"
        area = next(a.id for a in user.project.get_areas() if a.area_number == 1)
        user.arrow(f"##line_{line}")
        user.arrow(f"##area_{area}")
        assert not _drawn(user, row)
        user.project.show_segment(segment)
        assert _drawn(user, row)
        assert user.project.selected_topology == element
        # Asked for once: the user closes the area again.
        user.arrow(f"##area_{area}")
        assert not _drawn(user, row)


def test_the_filter_does_not_hide_it(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with tree_user(monkeypatch, files, tmp_path, "topology") as user:
        line, segment = _segment(user, "")
        panel = user.plugin._topology_panel  # pyright: ignore[reportPrivateUsage]
        panel._filter_text = "Alpha"  # pyright: ignore[reportPrivateUsage]
        assert not _drawn(user, f"##line_{line}")
        user.project.show_segment(segment)
        assert _drawn(user, f"##line_{line}")
