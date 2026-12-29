"""Layout changes across frames and restarts, with real windows and settings."""

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui import main, web
from editor_gui.app import frame, layout
from editor_gui.app.settings_values import SettingsValuesMixin
from editor_gui.app.wiring import WiringMixin
from editor_gui.plugins.project.strings import S as ProjectStrings
from editor_gui.strings import S
from editor_gui.widgets import tables
from xknxeditor.app.settings import load_settings, save_settings

_PANELS = {
    "buildings": "LeftSpace",
    "device": "DeviceSpace",
    "manufacturer": "DeviceSpace",
    "editor": "MainDockSpace",
    "tools": "RightSpace",
    "monitor": "BottomSpace",
    "project_log": "BottomSpace",
}


class _App(layout.LayoutMixin, frame.FrameMixin, SettingsValuesMixin):
    """Run the frame and layout callbacks with stand-ins for the other plugins and dialogs."""

    def __getattr__(self, name: str) -> MagicMock:
        stub = MagicMock()
        setattr(self, name, stub)
        return stub


def _start() -> Any:
    app: Any = _App()
    app._form = "wide"
    app._title_key = None
    app._form_since = app._kept_tab = None
    app._wide_measured = 0.0
    app._wide_ratios = {}
    app._focus_after_dialog = []
    app._tab_order = []
    app._manufacturer_hidden = False
    app.bottom_expanded = load_settings("app").get("bottom_expanded", False)
    app.get_all_panels.return_value = [
        SimpleNamespace(name=k, dock=v) for k, v in _PANELS.items()
    ]
    app._project_plugin.selected_space.return_value = None
    app._project_plugin.selected_element.return_value = None
    app._project_service.has_project_log.return_value = None
    app._project_service.is_open = False
    app._welcome_dismissed = True
    app._gl_logged = False
    app._show_status_bar = False
    app._mirror_notice = app._read_only_notice = None
    app._catalog_service.take_filled.return_value = None
    for plugin, names in (
        (
            app._project_service,
            ("editor", "group_addresses", "bus_diagram", "buildings"),
        ),
        (app._project_plugin, ("device", "tools", "catalog")),
    ):
        for name in names:
            getattr(plugin, f"take_focus_{name}").return_value = False
    app._project_plugin.take_focus_tree.return_value = ""
    app._project_plugin.take_operations_focus.return_value = False
    app._recover_plugin.take_focus_request.return_value = False
    app._signing_plugin.take_open_request.return_value = False
    app.start_with_stored_sections(None)
    return app


def _windows() -> list[hello_imgui.DockableWindow]:
    windows: list[hello_imgui.DockableWindow] = []
    for name, section in _PANELS.items():
        w = hello_imgui.DockableWindow()
        w.label = f"{name.title()}###{name}"
        w.dock_space_name = section
        windows.append(w)
    return windows


@pytest.fixture
def runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[hello_imgui.RunnerParams]:
    monkeypatch.setattr("xknxeditor.app.settings.config_dir", lambda: tmp_path)
    monkeypatch.setattr(layout, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(frame, "render_section_menus", lambda: None)
    monkeypatch.setattr(frame, "set_window_title", MagicMock())
    monkeypatch.setattr(frame, "take_problems", list)
    monkeypatch.setattr(web, "active_hub", SimpleNamespace(connected=True))
    monkeypatch.setattr(tables, "_generation", [])
    params = hello_imgui.RunnerParams()
    monkeypatch.setattr(hello_imgui, "get_runner_params", lambda: params)
    params.docking_params.dockable_windows = _windows()
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.display_size = imgui.ImVec2(1400, 900)
    yield params
    imgui.destroy_context(ctx)


def _draw(app: Any) -> None:
    imgui.new_frame()
    try:
        app.render_overlays()
    finally:
        imgui.end_frame()


def _panel(name: str) -> hello_imgui.DockableWindow:
    return next(
        w
        for w in hello_imgui.get_runner_params().docking_params.dockable_windows
        if w.label.endswith("###" + name)
    )


def test_damaged_sections_rebuilt_once_without_losing_theme_or_expansion(
    runner: hello_imgui.RunnerParams, tmp_path: Path
) -> None:
    ini = tmp_path / "XKNX_Editor.ini"
    ini.write_text(
        "Name=MicrosoftStyle\n[Docking][Data]\nDockSpace ID=0x", encoding="utf-8"
    )
    save_settings("app", {"bottom_expanded": True})
    app = _start()
    _draw(app)
    assert ini.read_text(encoding="utf-8") == "Name=MicrosoftStyle\n"
    docking = runner.docking_params
    assert docking.layout_reset
    assert docking.docking_splits[0].new_dock == "BottomSpace"
    docking.layout_reset = False
    _draw(app)
    assert not docking.layout_reset


def test_restart_remembers_closed_tabs_but_not_temporary_hiding(
    runner: hello_imgui.RunnerParams,
) -> None:
    app = _start()
    app._project_plugin.selected_element.return_value = SimpleNamespace(
        title_kind="line"
    )
    _draw(app)
    assert _panel("device").label == f"{ProjectStrings.PANEL_LINE}###device"
    assert not _panel("manufacturer").is_visible
    assert not _panel("manufacturer").include_in_view_menu
    _panel("device").is_visible = False
    WiringMixin.shutdown(app)

    device = _panel("device")
    device.label = "Gerät###device"
    device.is_visible = device.focus_window_at_next_frame = True
    _panel("project_log").is_visible = False
    app = _start()
    _draw(app)
    assert not device.is_visible and not device.focus_window_at_next_frame
    assert (
        _panel("manufacturer").is_visible
        and _panel("manufacturer").include_in_view_menu
    )
    assert not _panel("project_log").is_visible
    app._project_plugin.take_focus_device.return_value = True
    _draw(app)
    assert device.is_visible and device.focus_window_at_next_frame
    app._project_plugin.take_focus_device.return_value = False
    _draw(app)
    assert device.is_visible


@pytest.mark.parametrize("closed", [True, False])
def test_selecting_a_room_then_a_device_respects_closed_manufacturer(
    runner: hello_imgui.RunnerParams, closed: bool
) -> None:
    app = _start()
    tab = _panel("manufacturer")
    tab.is_visible = not closed
    app._project_plugin.selected_space.return_value = SimpleNamespace(space_type="Room")
    _draw(app)
    assert not tab.is_visible and not tab.include_in_view_menu
    app._project_plugin.selected_space.return_value = None
    _draw(app)
    assert tab.include_in_view_menu
    assert tab.is_visible is not closed


def test_a_link_to_a_group_address_brings_a_closed_tab_back(
    runner: hello_imgui.RunnerParams,
) -> None:
    app = _start()
    window = hello_imgui.DockableWindow()
    window.label = "Group Addresses###group_addresses"
    window.dock_space_name = "LeftSpace"
    window.is_visible = False
    runner.docking_params.dockable_windows = [*_windows(), window]
    _draw(app)
    assert not _panel("group_addresses").is_visible
    app._project_service.take_focus_group_addresses.return_value = True
    _draw(app)
    tab = _panel("group_addresses")
    assert tab.is_visible and tab.focus_window_at_next_frame


def _resize(app: Any, clock: MagicMock, width: int, height: int) -> None:
    imgui.get_io().display_size = imgui.ImVec2(width, height)
    _draw(app)
    clock.monotonic.return_value += 0.5
    _draw(app)


@pytest.mark.parametrize("reset", [False, True])
def test_phone_layout_restores_moved_panels_unless_reset(
    runner: hello_imgui.RunnerParams, monkeypatch: pytest.MonkeyPatch, reset: bool
) -> None:
    clock = MagicMock()
    clock.monotonic.return_value = 10.0
    monkeypatch.setattr(layout, "time", clock)
    app = _start()
    docking = runner.docking_params
    _panel("tools").dock_space_name = "LeftSpace"
    _draw(app)
    app._toggle_bottom_expanded()
    assert docking.docking_splits[0].new_dock == "BottomSpace"

    imgui.get_io().add_mouse_button_event(0, True)
    _resize(app, clock, 400, 800)
    assert _panel("monitor").dock_space_name == "BottomSpace"
    imgui.get_io().add_mouse_button_event(0, False)
    _draw(app)
    assert _panel("monitor").dock_space_name == "BottomSpace"
    clock.monotonic.return_value += 1
    _draw(app)
    assert _panel("monitor").dock_space_name == "MainDockSpace"
    assert _panel("tools").dock_space_name == "LeftSpace"
    assert not app._project_plugin.show_context_help
    if reset:
        table = tables.data_table_id("Devices")
        app._restore_default_layout()
        assert tables.data_table_id("Devices") != table
        assert _panel("tools").dock_space_name == "MainDockSpace"
        app._monitor_plugin.set_monitor_extended.assert_called_with(False)
    _resize(app, clock, 700, 950)
    assert _panel("monitor").dock_space_name == "BottomSpace"
    assert _panel("device").dock_space_name == "MainDockSpace"
    assert app._project_plugin.show_context_help
    _resize(app, clock, 1400, 900)
    assert _panel("tools").dock_space_name == ("RightSpace" if reset else "LeftSpace")
    assert _panel("device").dock_space_name == "DeviceSpace"
    bottom = next(s for s in docking.docking_splits if s.new_dock == "BottomSpace")
    assert bottom.initial_dock == ("LeftSpace" if reset else "MainDockSpace")
    WiringMixin.shutdown(app)
    assert "wide_layout" not in load_settings("app")


def test_reset_wide_layout_moves_panels_home_and_collapses_monitor(
    runner: hello_imgui.RunnerParams,
) -> None:
    save_settings("app", {"bottom_expanded": True})
    app = _start()
    _panel("tools").dock_space_name = "DeviceSpace"
    _draw(app)
    app._restore_default_layout()
    assert _panel("tools").dock_space_name == "RightSpace"
    assert not load_settings("app")["bottom_expanded"]
    assert runner.docking_params.docking_splits[-1].initial_dock == "LeftSpace"
    app._project_plugin.reset_layout.assert_called_once_with()


def test_status_prioritizes_running_work_and_keeps_fps_visible(
    runner: hello_imgui.RunnerParams, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _start()
    app._show_status_bar = app._show_status_fps = True
    app._master_info = None
    app._mcp.is_running = True
    queue = app._operations.program_queue
    queue.current = queue.next_waiting = None
    connection = app._connection_service
    connection.busy_operation = ("device_info", "1.1.12")
    connection.not_connected_notice.return_value = True
    connection.busmonitor_active = False
    connection.program_notice.return_value = False
    monkeypatch.setattr(hello_imgui, "frame_rate", lambda: 36.0)
    shown: list[str] = []
    for name in ("text_colored", "text_disabled"):
        original = getattr(imgui, name)

        def record(*args: Any, draw: Any = original) -> None:
            shown.append(args[-1])
            draw(*args)

        monkeypatch.setattr(imgui, name, record)

    _draw(app)
    assert S.STATUS_READING.format(address="1.1.12") in shown
    assert S.STATUS_NO_CONNECTION not in shown
    assert S.STATUS_NO_PROJECT in shown and S.STATUS_MCP_RUNNING in shown
    assert runner.imgui_window_params.full_screen_window_margin_bottom_right.y > 0
    shown.clear()
    connection.busy_operation = None
    _draw(app)
    assert S.STATUS_NO_CONNECTION in shown
    assert S.STATUS_PROGRAM_FAILED not in shown
    shown.clear()
    connection.not_connected_notice.return_value = False
    _draw(app)
    assert S.STATUS_PROGRAM_FAILED in shown
    shown.clear()
    imgui.get_io().display_size = imgui.ImVec2(260, 600)
    _draw(app)
    assert any(
        text.endswith("…") and S.STATUS_PROGRAM_FAILED.startswith(text[:-1])
        for text in shown
    )
    assert S.STATUS_MCP_RUNNING not in shown
    assert S.STATUS_FPS.format(fps=36, idling="") in shown
    app._show_status_bar = False
    _draw(app)
    assert runner.imgui_window_params.full_screen_window_margin_bottom_right.y == 0


def test_project_switch_does_not_show_previous_name_while_loading(
    runner: hello_imgui.RunnerParams, monkeypatch: pytest.MonkeyPatch
) -> None:
    titles: list[str] = []
    monkeypatch.setattr(frame, "set_window_title", titles.append)
    app = _start()
    project = app._project_service
    project.is_open = True
    project.generation = project.revision = 1
    project.path = Path("house.xknx")
    project.loading = False
    project.get_project_metadata.return_value = SimpleNamespace(name="Home")
    _draw(app)
    assert "Home" in titles[-1] and "house.xknx" in titles[-1]
    project.generation += 1
    project.path = Path("work.xknx")
    project.loading = True
    _draw(app)
    assert "work" in titles[-1] and "Home" not in titles[-1]
    project.loading = False
    project.get_project_metadata.return_value = SimpleNamespace(name="Office")
    _draw(app)
    assert "Office" in titles[-1] and "work.xknx" in titles[-1]


def test_manufacturer_returns_to_its_place_without_taking_selection(
    runner: hello_imgui.RunnerParams,
) -> None:
    app = _start()
    imgui.get_io().config_flags |= imgui.ConfigFlags_.docking_enable
    labels = [_panel(name).label for name in ("device", "manufacturer", "tools")]

    def draw_tabs() -> None:
        imgui.new_frame()
        space = imgui.dock_space_over_viewport()
        for label in labels:
            if label == labels[1] and not _panel("manufacturer").is_visible:
                continue
            imgui.set_next_window_dock_id(space, imgui.Cond_.first_use_ever)
            imgui.begin(label, None, _panel(label.split("###")[-1]).imgui_window_flags)
            imgui.end()
        app.render_overlays()
        imgui.end_frame()

    # Allow docking and selection to settle before selecting Tools.
    for _ in range(3):
        draw_tabs()
    tools = imgui.internal.find_window_by_name(labels[2])
    bar = tools.dock_node.tab_bar
    imgui.internal.tab_bar_queue_focus(bar, bar.tabs[2])
    draw_tabs()
    assert bar.selected_tab_id == tools.tab_id
    app._project_plugin.selected_space.return_value = SimpleNamespace(space_type="Room")
    for _ in range(4):
        draw_tabs()
    assert len(bar.tabs) == 2
    app._project_plugin.selected_space.return_value = None
    # Wait beyond the ten frames in which the app keeps the selection.
    for _ in range(14):
        draw_tabs()
    tools = imgui.internal.find_window_by_name(labels[2])
    bar = tools.dock_node.tab_bar
    assert [tab.window.name for tab in bar.tabs] == labels
    assert bar.selected_tab_id == tools.tab_id


@pytest.mark.parametrize("outdated", [False, True])
def test_restart_after_phone_session_uses_only_current_layout(
    runner: hello_imgui.RunnerParams,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    outdated: bool,
) -> None:
    clock = MagicMock()
    clock.monotonic.return_value = 10.0
    monkeypatch.setattr(layout, "time", clock)
    app = _start()
    _panel("tools").dock_space_name = "LeftSpace"
    _panel("device").is_visible = False
    _resize(app, clock, 400, 800)
    WiringMixin.shutdown(app)
    if outdated:
        data = load_settings("app")
        data["layout_version"] = 0
        save_settings("app", data)

    # Start with fresh windows in their default sections. Stop before the event loop.
    restarted = _start()
    monkeypatch.setattr(
        main, "system_theme", lambda: hello_imgui.ImGuiTheme_.darcula_darker
    )
    monkeypatch.setattr("sys.argv", ["xknx-editor", "--new-instance"])
    monkeypatch.setattr(main, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(main, "KnxGuiApp", lambda path: restarted)
    monkeypatch.setattr(
        main,
        "create_dockable_windows",
        lambda app: _windows(),
    )
    for name in (
        "set_locale",
        "set_product_language",
        "install_bidi",
        "configure_app_window",
        "remove_leftovers",
        "draw_while_minimized",
        "ensure_ca_bundle",
        "_detect_locale",
    ):
        monkeypatch.setattr(main, name, MagicMock())
    monkeypatch.setattr(main.host, "set_current", MagicMock())
    monkeypatch.setattr(main.mac_open, "supported", lambda **kwargs: False)
    monkeypatch.setattr(main.dialog, "nested_content", None)
    monkeypatch.setattr(main.feedback, "context", None)
    monkeypatch.setattr(hello_imgui, "RunnerParams", lambda: runner)
    monkeypatch.setattr(hello_imgui, "set_assets_folder", MagicMock())
    monkeypatch.setattr(hello_imgui, "run", MagicMock())
    main.main()
    _draw(restarted)
    assert _panel("tools").dock_space_name == (
        "RightSpace" if outdated else "LeftSpace"
    )
    assert not _panel("device").is_visible
