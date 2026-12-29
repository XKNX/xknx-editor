"""The Welcome card is shown while no project is open, until the user closes it."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S

# pyright: reportPrivateUsage=false


@pytest.fixture
def app() -> Iterator[Any]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    yield SimpleNamespace(
        _project_service=SimpleNamespace(is_open=False),
        _progress_running=False,
        _welcome_dismissed=False,
        _recent_files=list,
    )
    imgui.destroy_context(context)


def _shown(app: Any) -> bool:
    for _ in range(2):
        imgui.new_frame()
        KnxGuiApp._render_welcome(app)
        imgui.end_frame()
    window = imgui.internal.find_window_by_name(S.WELCOME_TITLE)
    return window is not None and window.active


def test_it_comes_back_with_the_project_closed_not_after_a_task(app: Any) -> None:
    assert _shown(app)
    # "Recover from Bus…" closes it, and a snapshot is imported without a project.
    app._welcome_dismissed = True
    app._progress_running = True
    assert not _shown(app)
    app._progress_running = False
    assert not _shown(app)
    app._project_service.is_open = True
    assert not _shown(app)
    app._project_service.is_open = False
    assert _shown(app)


def test_it_waits_for_a_task_and_is_back_when_no_project_was_opened(app: Any) -> None:
    app._progress_running = True
    assert not _shown(app)
    app._progress_running = False
    assert _shown(app)
