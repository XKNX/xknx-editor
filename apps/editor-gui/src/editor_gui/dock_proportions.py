"""The sections beside the main one keep their share of the app when its size changes.

imgui gives a section next to the main (central) section a fixed size: when the app gets smaller,
only the main section shrinks, down to almost nothing, and the sections beside it end up over it.
The browser UI shows this at once, as the layout is made at the app's start size before a
browser shows it at its own. ``SectionProportions`` remembers each such section's share of the
split it is in and gives it the same share of the new size.

A stored layout has these sizes too, and they belong to the size the app had when it ended
(``stored_dock_size``), not to the one it starts with.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from imgui_bundle import imgui

# Sizes closer than this count as unchanged.
_TOLERANCE = 0.5
# The dock space's line in imgui's settings file.
_STORED_SIZE = re.compile(r"^DockSpace\s.*\sSize=(\d+),(\d+)", re.MULTILINE)


def stored_dock_size(ini_path: Path) -> tuple[float, float] | None:
    """The size the dock space had when the layout in imgui's settings file was stored."""
    try:
        found = _STORED_SIZE.search(ini_path.read_text("utf-8", "replace"))
    except OSError:
        return None
    return (float(found[1]), float(found[2])) if found else None


class SectionProportions:
    """Call ``update`` once per frame, after the dock space has been laid out."""

    def __init__(self, stored_size: tuple[float, float] | None = None) -> None:
        """``stored_size``: the dock space's size the stored section sizes belong to, if the app
        starts with a stored layout."""
        self._stored_size = stored_size
        self._root_id = 0
        self._root_size: tuple[float, float] | None = None
        # Section node id -> its share of the split it is in (without the separator), along the
        # split's axis.
        self._shares: dict[int, float] = {}

    def update(
        self,
        node: imgui.internal.DockNode | None,
        sections: Iterable[imgui.internal.DockNode | None],
    ) -> None:
        """``node``: any node of the dock space; ``sections``: nodes of sections (or windows) that
        may sit beside the main one or in a split beside it; splits beside the main one that
        none of them is in are left as they are."""
        ancestors = _main_ancestors(node)
        if not ancestors:
            self._root_size = None
            return
        root = ancestors[-1]
        ids = {a.id_ for a in ancestors}
        beside: dict[int, imgui.internal.DockNode] = {}
        for section in sections:
            found = _beside(section, ids)
            if found is not None:
                beside[found.parent_node.id_] = found
        gap = imgui.get_style().docking_separator_size
        size = (root.size.x, root.size.y)
        if self._stored_size is not None:
            self._root_id = root.id_
            self._root_size = self._stored_size
            self._shares = _shares(ancestors, beside, self._stored_size, gap, {}, True)
            self._stored_size = None
        old = self._root_size
        if (
            root.id_ == self._root_id
            and old is not None
            and (
                abs(size[0] - old[0]) > _TOLERANCE or abs(size[1] - old[1]) > _TOLERANCE
            )
        ):
            self._root_size = size
            _apply_shares(ancestors, beside, self._shares, size, gap)
            return
        self._root_id = root.id_
        self._root_size = size
        self._shares = _shares(ancestors, beside, size, gap, self._shares)


def _shares(
    ancestors: list[imgui.internal.DockNode],
    beside: dict[int, imgui.internal.DockNode],
    size: tuple[float, float],
    gap: float,
    known: dict[int, float],
    stored: bool = False,
) -> dict[int, float]:
    """Each section's share of its split in an app of ``size``. One that still has the size its
    ``known`` share gives keeps that share, so rounding does not add up. ``stored``: by the
    sizes a stored layout was loaded with, whatever room there is now."""
    shares: dict[int, float] = {}
    # From the root down, each split's size as what its parent leaves: a split's own size can
    # still be the one it was made with (the first frame of a new layout).
    expected = [size[0], size[1]]
    for parent in reversed(ancestors):
        section = beside.get(parent.id_)
        if section is None:
            break
        axis = _axis(parent)
        avail = expected[axis] - gap
        own = _along(section.size_ref if stored else section.size, axis)
        if avail <= 0 or own >= avail:
            break
        share = known.get(section.id_)
        if share is None or abs(share * avail - own) > _TOLERANCE:
            share = own / avail
        shares[section.id_] = share
        expected[axis] = avail - own
    return shares


def _main_ancestors(
    node: imgui.internal.DockNode | None,
) -> list[imgui.internal.DockNode]:
    """The splits above the dock space's main section, from its parent up to the root."""
    if node is None:
        return []
    root = node
    # The bindings type the nodes as non-optional, but they can be None.
    while root.parent_node is not None:  # pyright: ignore[reportUnnecessaryComparison]
        root = root.parent_node
    central = root.central_node
    if central is None:  # pyright: ignore[reportUnnecessaryComparison]
        return []
    ancestors: list[imgui.internal.DockNode] = []
    parent = central.parent_node
    while parent is not None:  # pyright: ignore[reportUnnecessaryComparison]
        ancestors.append(parent)
        parent = parent.parent_node
    return ancestors


def _beside(
    node: imgui.internal.DockNode | None, ancestors: set[int]
) -> imgui.internal.DockNode | None:
    """The node beside the main section's path that holds ``node`` (a split such as a column
    with two sections in it), or None if ``node`` is on that path or outside the dock space."""
    # The bindings type the nodes as non-optional, but they can be None.
    while node is not None and node.id_ not in ancestors:  # pyright: ignore[reportUnnecessaryComparison]
        parent = node.parent_node
        if parent is None:  # pyright: ignore[reportUnnecessaryComparison]
            return None
        if parent.id_ in ancestors:
            return node
        node = parent
    return None


def _apply_shares(
    ancestors: list[imgui.internal.DockNode],
    beside: dict[int, imgui.internal.DockNode],
    shares: dict[int, float],
    size: tuple[float, float],
    gap: float,
) -> None:
    """Size the sections beside the main one by their shares, from the root down: each split
    gets what its parent leaves after its own section (next frame)."""
    expected = [size[0], size[1]]
    for parent in reversed(ancestors):
        section = beside.get(parent.id_)
        share = shares.get(section.id_) if section is not None else None
        if section is None or share is None:
            return
        axis = _axis(parent)
        avail = expected[axis] - gap
        if avail <= 1:
            return
        # Whole numbers: the stored layout cuts the rest off, a little less with each start.
        new = max(1.0, float(round(share * avail)))
        other = _along(section.size, 1 - axis)
        width, height = (new, other) if axis == 0 else (other, new)
        imgui.internal.dock_builder_set_node_size(
            section.id_, imgui.ImVec2(max(1.0, width), max(1.0, height))
        )
        expected[axis] = avail - new


def _axis(node: imgui.internal.DockNode) -> int:
    return 0 if node.split_axis == imgui.internal.Axis.x else 1


def _along(vec: imgui.ImVec2, axis: int) -> float:
    return vec.x if axis == 0 else vec.y
