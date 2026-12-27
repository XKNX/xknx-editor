"""The sections beside the main one keep their share of the app when its size changes, so the
main section is not squeezed to nothing (and overlapped) when the app gets smaller."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui import main
from editor_gui.dock_proportions import SectionProportions, stored_dock_size
from editor_gui.main import KnxGuiApp
from editor_gui.tests.app_patch import patch_app_global

# pyright: reportPrivateUsage=false


def _new_context() -> imgui.internal.Context:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.docking_enable
    return ctx


@pytest.fixture
def context() -> Iterator[None]:
    ctx = _new_context()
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


def _restart(
    ini: Path, ids: dict[str, int], start: tuple[float, float], width: float
) -> dict[str, float]:
    """The column widths after a start with the layout in ``ini``: its first frames have the size
    ``start``, then the app gets ``width`` (a browser shows up). Ends with the layout stored."""
    ctx = _new_context()
    try:
        imgui.load_ini_settings_from_memory(ini.read_text())
        layout = _Layout(SectionProportions(stored_dock_size(ini)))
        layout.ids = ids
        # The status bar takes its height from the second frame on.
        layout.run(start[0], start[1] + 29, 1)
        layout.run(*start)
        layout.run(width, 900)
        ini.write_text(imgui.save_ini_settings_to_memory())
        return {"left": layout.column(), "right": layout.width("right")}
    finally:
        imgui.destroy_context(ctx)


def _first_run(ini: Path, width: float) -> tuple[dict[str, int], dict[str, float]]:
    ctx = _new_context()
    try:
        layout = _Layout(SectionProportions())
        layout.run(1920, 1028)
        layout.run(width, 900)
        ini.write_text(imgui.save_ini_settings_to_memory())
        return layout.ids, {"left": layout.column(), "right": layout.width("right")}
    finally:
        imgui.destroy_context(ctx)


@pytest.mark.parametrize("start", [(1920, 1028), (640, 480)])
@pytest.mark.parametrize("width", [1100.0, 1500.0, 1920.0, 2400.0])
def test_restarts_keep_the_widths(
    tmp_path: Path, width: float, start: tuple[float, float]
) -> None:
    """The browser UI starts at a size of its own before a browser shows it at the size the
    stored widths belong to: they came out smaller (or larger) with each start."""
    ini = tmp_path / "layout.ini"
    ids, first = _first_run(ini, width)
    for _ in range(5):
        assert _restart(ini, ids, start, width) == pytest.approx(first, abs=0.01)


def test_a_restart_at_another_size_keeps_the_shares(tmp_path: Path) -> None:
    ini = tmp_path / "layout.ini"
    ids, first = _first_run(ini, 1500)
    for width in (2400.0, 1100.0, 1500.0) * 3:
        widths = _restart(ini, ids, (1920, 1028), width)
        for name, value in widths.items():
            assert value / width == pytest.approx(first[name] / 1500, abs=0.003)


def test_stored_dock_size(tmp_path: Path) -> None:
    ini = tmp_path / "layout.ini"
    assert stored_dock_size(ini) is None
    ini.write_text("[Window][editor]\nSize=898,848\n")
    assert stored_dock_size(ini) is None
    ini.write_text(
        "[Window][editor]\nSize=898,848\n\n[Docking][Data]\n"
        "DockSpace       ID=0xAFC85805 Window=0x079D3A04 Pos=0,23 Size=1500,848 Split=X\n"
        "  DockNode      ID=0x00000001 Parent=0xAFC85805 SizeRef=1198,848 Split=X\n"
    )
    assert stored_dock_size(ini) == (1500, 848)


def test_a_layout_built_anew_at_start_has_no_stored_size(tmp_path: Path) -> None:
    ini = tmp_path / "layout.ini"
    ini.write_text("DockSpace ID=0x1 Pos=0,23 Size=1500,848 Split=X\n")
    params = hello_imgui.DockingParams()
    assert main._stored_layout_size(params, ini) == (1500, 848)
    params.layout_condition = hello_imgui.DockingLayoutCondition.application_start
    assert main._stored_layout_size(params, ini) is None


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({"layout_version": main._LAYOUT_VERSION}, (1500.0, 848.0)),
        # Built anew: a new default layout, or the usual one after a smaller one.
        ({"layout_version": main._LAYOUT_VERSION - 1}, None),
        ({"layout_version": main._LAYOUT_VERSION, "wide_layout": {"docks": {}}}, None),
    ],
)
def test_the_app_starts_with_the_stored_size(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    settings: dict[str, Any],
    expected: tuple[float, float] | None,
) -> None:
    (tmp_path / "XKNX_Editor.ini").write_text(
        "DockSpace ID=0x1 Pos=0,23 Size=1500,848 Split=X\n"
    )
    app, params = MagicMock(), MagicMock()
    app.bottom_expanded = False
    params.docking_params = hello_imgui.DockingParams()
    monkeypatch.setattr("sys.argv", ["xknx-editor", "--new-instance"])
    patch_app_global(monkeypatch, "config_dir", lambda: tmp_path)
    patch_app_global(monkeypatch, "load_settings", lambda _name: dict(settings))
    monkeypatch.setattr(main, "KnxGuiApp", lambda _catalog: app)
    monkeypatch.setattr(main, "create_dockable_windows", lambda _app: [])
    for name in (
        "save_settings",
        "set_locale",
        "set_product_language",
        "remove_old_product_cache",
        "install_bidi",
        "configure_app_window",
    ):
        patch_app_global(monkeypatch, name, MagicMock())
    monkeypatch.setattr(main.dialog, "nested_content", None)
    monkeypatch.setattr(main.hello_imgui, "RunnerParams", lambda: params)
    monkeypatch.setattr(main.hello_imgui, "set_assets_folder", MagicMock())
    monkeypatch.setattr(main.hello_imgui, "run", MagicMock())
    main._main()
    app.start_with_stored_sections.assert_called_once_with(expected)


def _app_with(monkeypatch: pytest.MonkeyPatch, layout: _Layout) -> KnxGuiApp:
    """An app whose sections are the ones of ``layout``."""
    names = {
        "RightSpace": "right",
        "LeftSpace": "left",
        "BottomSpace": "bottom",
        "MainDockSpace": "main",
    }
    params = MagicMock()
    params.docking_params.dock_space_id_from_name = lambda name: layout.ids.get(
        names.get(name, "right"), 0
    )
    monkeypatch.setattr(main.hello_imgui, "get_runner_params", lambda: params)
    app = KnxGuiApp.__new__(KnxGuiApp)
    app._form = "wide"
    app._form_since = None
    app._wide_measured = 0.0
    app._wide_ratios = {}
    app.bottom_expanded = False
    return app


@pytest.mark.usefixtures("context")
def test_a_layout_built_anew_does_not_get_the_stored_widths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first frame still has the sections of the stored layout, the next one those of the new
    one: with other sizes, under the same ids, and a little less high (the status bar)."""
    layout = _Layout(None)
    layout.run(1920, 1057)
    app = _app_with(monkeypatch, layout)
    app.start_with_stored_sections(None)
    right = layout.node("right")
    imgui.internal.dock_builder_set_node_size(right.id_, imgui.ImVec2(220, 1057))
    layout.run(1920, 1057, 1)
    app._keep_section_shares()
    imgui.internal.dock_builder_set_node_size(right.id_, imgui.ImVec2(384, 1028))
    for _ in range(3):
        layout.run(1920, 1028, 1)
        app._keep_section_shares()
    assert layout.width("right") == pytest.approx(384, abs=1)


def test_sections_not_laid_out_yet_are_not_measured(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """In the first frame with a stored layout its sections have no size: a phone that shows up
    right then made the app remember side sections of 5 % for the usual layout."""
    ini = tmp_path / "layout.ini"
    ids, first = _first_run(ini, 1500)
    ctx = _new_context()
    try:
        imgui.load_ini_settings_from_memory(ini.read_text())
        layout = _Layout(None)
        layout.ids = ids
        app = _app_with(monkeypatch, layout)
        layout.run(1500, 900, 1)
        assert layout.width("right") == 0 or layout.node("left").size.x == 0
        app._update_web_layout()
        assert app._wide_ratios == {}
        layout.run(1500, 900, 1)
        app._update_web_layout()
        assert app._wide_ratios["right"] == pytest.approx(
            first["right"] / 1500, abs=0.01
        )
    finally:
        imgui.destroy_context(ctx)
