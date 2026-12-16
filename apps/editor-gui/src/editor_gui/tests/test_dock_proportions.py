"""The sections beside the main one keep their share of the app when its size changes, so the
main section is not squeezed to nothing (and overlapped) when the app gets smaller."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.dock_proportions import SectionProportions


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.docking_enable
    yield
    imgui.destroy_context(ctx)


def _split(node: int, direction: imgui.Dir, ratio: float) -> tuple[int, int]:
    """The new section in ``direction`` and the rest."""
    split = imgui.internal.dock_builder_split_node(node, direction, ratio)
    return split.id_at_dir, split.id_at_opposite_dir


class _Layout:
    """A dock space like the usual layout: a right column, a left one with a bottom section in
    it, and the main section between them."""

    def __init__(self, proportions: SectionProportions | None) -> None:
        self.proportions = proportions
        self.ids: dict[str, int] = {}

    def run(self, width: float, height: float, count: int = 3) -> None:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(width, height)
        for _ in range(count):
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(width, height))
            flags = imgui.WindowFlags_.no_docking | imgui.WindowFlags_.no_decoration
            imgui.begin("Host", None, flags)
            space = imgui.get_id("Space")
            if imgui.internal.dock_builder_get_node(space) is None:  # pyright: ignore[reportUnnecessaryComparison]
                self._build(space, width, height)
            imgui.dock_space(space, imgui.ImVec2(0, 0))
            imgui.end()
            for name in ("Main", "Right", "Left", "Bottom"):
                imgui.begin(name)
                imgui.end()
            if self.proportions is not None:
                self.proportions.update(
                    self.node("main"),
                    (self.node(n) for n in ("right", "left", "bottom")),
                )
            imgui.end_frame()
            imgui.render()

    def _build(self, space: int, width: float, height: float) -> None:
        internal = imgui.internal
        internal.dock_builder_add_node(space, internal.DockNodeFlagsPrivate_.dock_space)
        internal.dock_builder_set_node_size(space, imgui.ImVec2(width, height))
        right, rest = _split(space, imgui.Dir.right, 0.2)
        left, main = _split(rest, imgui.Dir.left, 0.39)
        bottom, left = _split(left, imgui.Dir.down, 0.35)
        self.ids = {"right": right, "left": left, "bottom": bottom, "main": main}
        for name, node in (
            ("Main", main),
            ("Right", right),
            ("Left", left),
            ("Bottom", bottom),
        ):
            internal.dock_builder_dock_window(name, node)
        internal.dock_builder_finish(space)

    def node(self, name: str) -> imgui.internal.DockNode:
        return imgui.internal.dock_builder_get_node(self.ids[name])

    def width(self, name: str) -> float:
        return self.node(name).size.x

    def column(self) -> float:
        """The width of the left column (its section and the bottom one in it)."""
        return self.node("left").parent_node.size.x


@pytest.mark.usefixtures("context")
def test_the_main_section_is_squeezed_without_proportions() -> None:
    # What imgui does by itself: the side columns keep their width, the main section gets what is
    # left, down to its smallest size.
    layout = _Layout(None)
    layout.run(1920, 1000)
    right, column = layout.width("right"), layout.column()
    layout.run(1000, 700)
    assert layout.width("right") == pytest.approx(right, abs=1)
    assert layout.column() > 0.9 * column
    assert layout.width("main") < 50


@pytest.mark.usefixtures("context")
def test_the_columns_keep_their_shares_when_the_app_gets_smaller_and_larger() -> None:
    layout = _Layout(SectionProportions())
    layout.run(1920, 1000)
    shares = {n: layout.width(n) / 1920 for n in ("right", "main")}
    column_share = layout.column() / 1920
    for width in (1000.0, 640.0, 1600.0):
        layout.run(width, 700)
        assert layout.width("right") / width == pytest.approx(shares["right"], abs=0.01)
        assert layout.column() / width == pytest.approx(column_share, abs=0.01)
        # The separators keep their width, so the main section gives a little more at small sizes.
        assert layout.width("main") / width == pytest.approx(shares["main"], abs=0.02)


@pytest.mark.usefixtures("context")
def test_a_section_resized_by_hand_keeps_its_new_share() -> None:
    layout = _Layout(SectionProportions())
    layout.run(1600, 900)
    # As if its splitter was dragged: the right column gets wider at the same app size.
    node = layout.node("right")
    imgui.internal.dock_builder_set_node_size(node.id_, imgui.ImVec2(600, node.size.y))
    layout.run(1600, 900)
    share = layout.width("right") / 1600
    assert share > 0.3
    layout.run(1000, 900)
    assert layout.width("right") / 1000 == pytest.approx(share, abs=0.01)


@pytest.mark.usefixtures("context")
def test_the_height_follows_too() -> None:
    # The bottom section is split beside a section, not beside the main one: imgui already keeps
    # its share; only its column changes width.
    layout = _Layout(SectionProportions())
    layout.run(1600, 1000)
    bottom = layout.node("bottom").size.y / 1000
    layout.run(1600, 600)
    assert layout.node("bottom").size.y / 600 == pytest.approx(bottom, abs=0.02)


@pytest.mark.usefixtures("context")
def test_no_dock_space_or_unknown_sections_change_nothing() -> None:
    proportions = SectionProportions()
    proportions.update(None, ())
    layout = _Layout(proportions)
    layout.run(1600, 900)
    # Sections not named: nothing beside the main one is known, imgui's sizes stay.
    layout.proportions = None
    right = layout.width("right")
    proportions.update(layout.node("main"), ())
    layout.run(1000, 900)
    assert layout.width("right") == pytest.approx(right, abs=1)
