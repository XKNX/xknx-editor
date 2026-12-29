"""The app window starts maximized and does not restore the last run's geometry: hello_imgui
scaled the maximized window by the monitor scale ratio between runs, spreading it over two
monitors."""

from __future__ import annotations

from imgui_bundle import hello_imgui

from editor_gui.classic import configure_app_window


def test_starts_maximized_without_restoring_the_last_geometry() -> None:
    params = hello_imgui.AppWindowParams()
    params.restore_previous_geometry = True

    configure_app_window(params)

    assert (
        params.window_geometry.window_size_state
        == hello_imgui.WindowSizeState.maximized
    )
    assert tuple(params.window_geometry.size) == (1280, 720)
    assert not params.restore_previous_geometry
