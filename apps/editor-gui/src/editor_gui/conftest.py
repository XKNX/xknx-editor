"""The editor's tests never write to (or prune) the user's log folder: their log goes nowhere.
Their imgui contexts read and write no imgui.ini. No test depends on what an earlier one logged to
or drew: CI deals the tests out to several runners, so any test can follow any other. Every menu a test shows is checked: a separator
never follows another one."""

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
import structlog
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui import settings, web
from editor_gui.log_file import set_session_log
from editor_gui.plugins.project.ui import refused_edit
from editor_gui.widgets import dialog, limited_text, parameter_widgets
from xknxeditor.catalog import take_damaged

set_session_log(open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115 - kept for the run


def _last_item() -> tuple[float, float, float, float]:
    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
    return (low.x, low.y, high.x, high.y)


@pytest.fixture(autouse=True)
def _no_ini_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """A context of a test starts without saved window settings and saves none. Otherwise every
    test (and every parallel worker) shares the imgui.ini of the working directory: a window
    another test left collapsed or small comes up so, and skips the items a test looks for."""
    real_create_context = imgui.create_context

    def create_context(*args: Any, **kwargs: Any) -> imgui.internal.Context:
        # A new context only becomes the current one when there was none.
        previous = cast("imgui.internal.Context | None", imgui.get_current_context())
        ctx = real_create_context(*args, **kwargs)
        imgui.set_current_context(ctx)
        imgui.get_io().set_ini_filename(None)
        if previous is not None:
            imgui.set_current_context(previous)
        return ctx

    monkeypatch.setattr(imgui, "create_context", create_context)


@pytest.fixture(autouse=True)
def _own_log_output() -> Iterator[None]:
    """A ``LogService`` sends the log of the whole process to the ``sys.stdout`` it finds. With
    ``capsys`` that one is closed after the test, and the next test that logs would fail."""
    config = structlog.get_config()
    yield
    structlog.configure(**config)


@pytest.fixture(autouse=True)
def _nothing_drawn_before(monkeypatch: pytest.MonkeyPatch) -> None:
    """What a page drew last, and how high its labels were, moves what is drawn next."""
    monkeypatch.setattr(parameter_widgets, "_drawn_last", [""])
    monkeypatch.setattr(parameter_widgets, "_label_heights", {})


@pytest.fixture(autouse=True)
def _no_field_edited_before(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test can end while a field is still being edited. The next test has an imgui context of its
    own, but its field can have the same id."""
    monkeypatch.setattr(limited_text, "_edits", [])
    monkeypatch.setattr(limited_text, "_notices", [])
    monkeypatch.setattr(refused_edit, "_told", {})
    monkeypatch.setattr(refused_edit, "_typed_on", (0, 0))


@pytest.fixture(autouse=True)
def _no_settings_problem_before(monkeypatch: pytest.MonkeyPatch) -> None:
    """A settings file an earlier test damaged would be told in the next one that shows toasts."""
    monkeypatch.setattr(settings, "_problems", [])
    monkeypatch.setattr(settings, "_told", set[tuple[str, Path]]())
    take_damaged()


@pytest.fixture(autouse=True)
def _no_exit_failed_before() -> None:
    """What failed at the exit of an earlier test would be told at the next start of the app."""
    shutil.rmtree(settings.settings_file("exit_notes/any").parent, ignore_errors=True)


@pytest.fixture(autouse=True)
def _no_finger_used_before(monkeypatch: pytest.MonkeyPatch) -> None:
    """Used with a finger, a tap adds to a selection without Ctrl, and handles are larger."""
    monkeypatch.setattr(web, "_touch", [False])


@pytest.fixture(autouse=True)
def _no_key_used_before(monkeypatch: pytest.MonkeyPatch) -> None:
    """The frame in which a dialog last took a key: every context counts its frames from 0, so
    the same number would come again in the next test."""
    monkeypatch.setattr(dialog, "_enter_frame", [-1])
    monkeypatch.setattr(dialog, "_escape_frame", [-1])


@pytest.fixture(autouse=True)
def _no_separator_twice_in_menus(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """In a menu (a popup), two separators with nothing between them are a test failure."""
    real_separator = imgui.separator
    # The last separator of each popup in this frame: (window id, frame) -> its rect.
    drawn: dict[tuple[int, int], tuple[float, float, float, float]] = {}

    def separator() -> None:
        window = internal.get_current_window()
        in_menu = bool(window.flags & imgui.WindowFlags_.popup)
        key = (window.id_, imgui.get_frame_count())
        if in_menu and drawn.get(key) == _last_item():
            raise AssertionError(f"two separators in a row in the menu {window.name!r}")
        real_separator()
        if in_menu:
            drawn[key] = _last_item()

    monkeypatch.setattr(imgui, "separator", separator)
    yield


@pytest.fixture(autouse=True)
def _devices_are_ready_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """A panel shows a device in the first frame, however slow the computer is: its parameters
    are loaded in the background, which the window waits for only shortly."""
    from editor_gui.plugins.project import device_loading

    monkeypatch.setattr(device_loading, "_FIRST_WAIT", 20.0)
