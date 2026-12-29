"""The window title names the open project and, when its file is named otherwise, the file."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from editor_gui import window_title as window_module
from editor_gui.classic import window_title
from editor_gui.strings import S


def test_a_file_named_like_the_project_shows_the_name_only() -> None:
    title = window_title("House", Path("projects/House.xknx"))
    assert title == S.WINDOW_TITLE.format(project="House", app=S.APP_TITLE)


def test_a_file_named_otherwise_is_shown_after_the_name() -> None:
    title = window_title(
        "Familie Friedel (2)", Path("projects/Familie Friedel (aktuell).xknx")
    )
    assert title == S.WINDOW_TITLE_FILE.format(
        project="Familie Friedel (2)",
        file="Familie Friedel (aktuell).xknx",
        app=S.APP_TITLE,
    )


def test_a_project_without_a_name_shows_its_file_name() -> None:
    title = window_title("", Path("projects/House.xknx"))
    assert title == S.WINDOW_TITLE.format(project="House", app=S.APP_TITLE)


def test_without_a_name_and_a_file_only_the_app_is_named() -> None:
    assert window_title("", None) == S.APP_TITLE
    assert window_title("House", None) == S.WINDOW_TITLE.format(
        project="House", app=S.APP_TITLE
    )


def test_the_keyboard_layout_is_unknown_without_a_window() -> None:
    assert window_module.key_name(ord("]")) == ""


def test_glfw_tells_the_keyboard_layout(monkeypatch: pytest.MonkeyPatch) -> None:
    names = {ord("]"): "+", ord(";"): "ö"}
    library = SimpleNamespace(
        glfwGetKeyName=lambda key, _scancode: (
            names[key].encode() if key in names else None
        ),
        glfwGetKey=lambda _window, key: int(key == ord("]")),
    )
    monkeypatch.setattr(window_module, "_window", lambda: 1)
    monkeypatch.setattr(window_module, "_library", lambda: library)
    assert [window_module.key_name(ord(c)) for c in "];'"] == ["+", "ö", ""]
    assert [window_module.key_held(ord(c)) for c in "];"] == [True, False]
    monkeypatch.setattr(window_module, "_library", lambda: None)
    assert not window_module.key_held(ord("]"))
