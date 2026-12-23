"""The layout the user made (tabs moved to other sections, section sizes) is there again after a
restart; the default layout comes at the first start, with a new panel or a new default layout."""

from __future__ import annotations

import multiprocessing
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui import main, web
from editor_gui.main import KnxGuiApp, create_docking_splits
from editor_gui.settings import load_settings, save_settings

_PANELS = {
    "buildings": "LeftSpace",
    "editor": "MainDockSpace",
    "device": "DeviceSpace",
    "comment": "DeviceSpace",
    "operations": "RightSpace",
    "monitor": "BottomSpace",
}
_FRAMES = 12
_VERSION = main._LAYOUT_VERSION  # pyright: ignore[reportPrivateUsage]


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The app's settings in a folder of the test."""
    monkeypatch.setattr("editor_gui.settings.config_dir", lambda: tmp_path)
    return tmp_path


def _node(name: str) -> imgui.internal.DockNode:
    return imgui.internal.find_window_by_name(f"{name.title()}###{name}").dock_node


def _move_tab_and_sizes() -> None:
    """As the user does: Comment into the main section, the upper left section made smaller."""
    internal = imgui.internal
    internal.dock_builder_dock_window("Comment###comment", _node("editor").id_)
    for name, height in (("buildings", 200.0), ("monitor", 500.0)):
        node = _node(name)
        internal.dock_builder_set_node_size(node.id_, imgui.ImVec2(node.size.x, height))


def _keep_sections() -> None:
    main._keep_window_sections(  # pyright: ignore[reportPrivateUsage]
        hello_imgui.get_runner_params().docking_params
    )


def _start(
    ini: Path, panels: dict[str, str], change: Callable[[], None] | None = None
) -> tuple[dict[str, str], float, dict[str, str]]:
    """Start and end an app with ``panels`` and its layout in ``ini``, ``change`` made on the way.
    Returns the panel each one shares its section with (the first in it), the upper left
    section's share of its column, and the section names the panels have at the end."""
    params = hello_imgui.RunnerParams()
    web.windowless(params)
    params.fps_idling.enable_idling = False
    params.ini_folder_type = hello_imgui.IniFolderType.absolute_path
    params.ini_filename = str(ini)
    params.imgui_window_params.default_imgui_window_type = (
        hello_imgui.DefaultImGuiWindowType.provide_full_screen_dock_space
    )
    docking = params.docking_params
    docking.docking_splits = create_docking_splits()
    windows: list[hello_imgui.DockableWindow] = []
    for name, dock in panels.items():
        window = hello_imgui.DockableWindow()
        window.label = f"{name.title()}###{name}"
        window.dock_space_name = dock
        window.gui_function = lambda: None
        windows.append(window)
    docking.dockable_windows = windows
    main._use_stored_layout(docking, ini)  # pyright: ignore[reportPrivateUsage]
    frames = 0
    beside: dict[str, str] = {}
    share = 0.0

    def post_init() -> None:
        # Without a renderer nobody takes the font's texture.
        imgui.get_io().backend_flags |= imgui.BackendFlags_.renderer_has_textures

    def after_frame() -> None:
        nonlocal frames, share
        frames += 1
        if frames == _FRAMES // 2 and change is not None:
            change()
        if frames < _FRAMES:
            return
        first: dict[int, str] = {}
        for name in panels:
            beside[name] = first.setdefault(_node(name).id_, name)
        upper, lower = _node("buildings").size.y, _node("monitor").size.y
        share = upper / (upper + lower)
        hello_imgui.get_runner_params().app_shall_exit = True

    params.callbacks.load_additional_fonts = lambda: None
    params.callbacks.post_init = post_init
    params.callbacks.after_swap = after_frame
    hello_imgui.run(params)
    names = {
        w.label.split("###")[-1]: w.dock_space_name for w in docking.dockable_windows
    }
    return beside, share, names


@pytest.fixture(scope="module")
def process() -> Iterator[ProcessPoolExecutor]:
    """Hello_imgui runs in a process of its own: what it leaves behind would change the results
    of other tests."""
    with ProcessPoolExecutor(1, multiprocessing.get_context("spawn")) as executor:
        yield executor


def test_restarts_keep_moved_tabs_and_section_heights(
    process: ProcessPoolExecutor, tmp_path: Path
) -> None:
    ini = tmp_path / "layout.ini"
    beside, default_share, _ = process.submit(_start, ini, _PANELS).result()
    assert beside["comment"] == "device"
    assert default_share == pytest.approx(0.655, abs=0.01)

    process.submit(_start, ini, _PANELS, _move_tab_and_sizes).result()
    for _ in range(3):
        beside, share, _ = process.submit(_start, ini, _PANELS).result()
        assert beside["comment"] == "editor"
        assert beside["device"] == "device"
        assert share == pytest.approx(200 / 700, abs=0.01)


def test_a_new_panel_gets_its_section(
    process: ProcessPoolExecutor, tmp_path: Path
) -> None:
    """A panel the stored layout does not know would be a window of its own, over the others."""
    ini = tmp_path / "layout.ini"
    process.submit(_start, ini, _PANELS).result()
    panels = {**_PANELS, "history": "RightSpace"}
    beside, _, _ = process.submit(_start, ini, panels).result()
    assert beside["history"] == "operations"


def test_a_tab_moved_to_the_main_section_belongs_to_it(
    process: ProcessPoolExecutor, tmp_path: Path
) -> None:
    """For a rebuild of the layout: the browser UI's smaller layouts, the wide bottom section."""
    ini = tmp_path / "layout.ini"
    process.submit(_start, ini, _PANELS, _move_tab_and_sizes).result()
    _, _, names = process.submit(_start, ini, _PANELS, _keep_sections).result()
    assert names == {**_PANELS, "comment": "MainDockSpace"}


def _use_stored(ini: Path, *names: str) -> hello_imgui.DockingLayoutCondition:
    params = hello_imgui.DockingParams()
    windows: list[hello_imgui.DockableWindow] = []
    for name in names:
        window = hello_imgui.DockableWindow()
        window.label = f"Title###{name}"
        windows.append(window)
    params.dockable_windows = windows
    main._use_stored_layout(params, ini)  # pyright: ignore[reportPrivateUsage]
    return params.layout_condition


def test_the_stored_layout_is_used_only_with_every_panel_in_it(tmp_path: Path) -> None:
    condition = hello_imgui.DockingLayoutCondition
    ini = tmp_path / "layout.ini"
    assert _use_stored(ini, "editor") == condition.application_start
    ini.write_text("[Window][editor]\nDockId=0x1\n\n[Window][device]\nDockId=0x2\n")
    assert _use_stored(ini, "editor", "device") == condition.never
    assert _use_stored(ini, "editor", "devi") == condition.application_start


def test_a_layout_to_be_built_anew_is_not_taken_from_the_file(tmp_path: Path) -> None:
    """After a change of the default layout, or when a smaller one of the browser UI is stored."""
    ini = tmp_path / "layout.ini"
    ini.write_text("[Window][editor]\nDockId=0x1\n")
    window = hello_imgui.DockableWindow()
    window.label = "Editor###editor"
    params = hello_imgui.DockingParams()
    params.dockable_windows = [window]
    params.layout_condition = hello_imgui.DockingLayoutCondition.application_start
    main._use_stored_layout(params, ini)  # pyright: ignore[reportPrivateUsage]
    assert (
        params.layout_condition == hello_imgui.DockingLayoutCondition.application_start
    )


def _app(form: str, wide_layout: dict[str, Any]) -> KnxGuiApp:
    return cast(
        KnxGuiApp,
        SimpleNamespace(_form=form, _wide_layout=wide_layout, bottom_expanded=True),
    )


def _save_layout_state(app: KnxGuiApp) -> dict[str, Any]:
    KnxGuiApp._save_layout_state(app)  # pyright: ignore[reportPrivateUsage]
    return load_settings("app")


def test_the_end_saves_what_the_stored_layout_is(settings: Path) -> None:
    """Hello_imgui stores the layout only at the end of the app, so the settings that say which
    one it is are saved then too: after a crash they still fit the layout stored before."""
    wide = {"docks": {"comment": "MainDockSpace"}}
    save_settings("app", {"locale": "de", "wide_layout": {"docks": {}}})
    assert _save_layout_state(_app("rows", wide)) == {
        "locale": "de",
        "layout_version": _VERSION,
        "bottom_expanded": True,
        "wide_layout": wide,
    }
    assert "wide_layout" not in _save_layout_state(_app("wide", wide))


def test_the_app_saves_it_at_its_end() -> None:
    app = MagicMock()
    KnxGuiApp.shutdown(app)
    app._save_layout_state.assert_called_once_with()


def test_a_start_after_a_crash_builds_the_new_default_layout_again(
    settings: Path,
) -> None:
    save_settings("app", {"layout_version": _VERSION - 1})
    for _ in range(2):
        params = hello_imgui.DockingParams()
        main._apply_new_layout_once(params)  # pyright: ignore[reportPrivateUsage]
        assert (
            params.layout_condition
            == hello_imgui.DockingLayoutCondition.application_start
        )
