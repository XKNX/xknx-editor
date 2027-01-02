"""A plain question: its first button runs the action once, every other way out runs nothing, and
afterwards the window can be used and ask again."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui import draw_guard
from editor_gui.widgets.dialog import front_dialog
from editor_gui.widgets.question import PlainQuestion
from editor_gui.widgets.tests.screen import Screen

_TITLE, _TEXT = "Delete Room", "Delete this room?"
_DIALOG = f"{_TITLE}###delete_room"


class _Window(Screen):
    """A window with a button, and the question it asks."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.question = PlainQuestion("delete_room")
        self.done: list[str] = []
        self.valid = True
        self.shown = True
        super().__init__(monkeypatch, self._draw)

    def _draw(self) -> None:
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(200, 100))
        imgui.begin("Window")
        if imgui.button("Other"):
            self.done.append("other")
        if self.shown:
            self.question.render()
        imgui.end()

    def ask(self) -> None:
        self.question.ask(
            _TITLE,
            _TEXT,
            ("Delete", "Cancel"),
            lambda: self.done.append("deleted"),
            still_valid=lambda: self.valid,
        )
        self.frames(8)

    def key(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frames()
        self.frames(2)

    def is_free(self) -> bool:
        """No dialog takes the clicks."""
        before = len(self.done)
        self.click("Other")
        return front_dialog() is None and self.done[before:] == ["other"]


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield _Window(monkeypatch)
    imgui.destroy_context(ctx)


def test_the_first_button_runs_the_action_once(window: _Window) -> None:
    window.ask()
    assert front_dialog() == _DIALOG and _TEXT in window.texts
    assert window.done == []
    window.click("Delete")
    assert window.done == ["deleted"] and window.is_free()
    window.ask()
    window.key(imgui.Key.enter)
    assert window.done == ["deleted", "other", "deleted"]


@pytest.mark.parametrize("way", ["button", "escape", "gone", "cancel"])
def test_every_other_way_out_runs_nothing(window: _Window, way: str) -> None:
    window.ask()
    if way == "button":
        window.click("Cancel")
    elif way == "escape":
        window.key(imgui.Key.escape)
    elif way == "gone":
        window.valid = False
        window.frames()
        assert _TEXT not in window.texts
    else:
        window.question.cancel()
    window.frames(3)
    assert window.done == [] and window.is_free()
    window.valid = True
    window.ask()
    assert _TEXT in window.texts


def test_what_is_gone_before_the_question_shows_is_not_asked_about(
    window: _Window,
) -> None:
    window.valid = False
    window.ask()
    assert window.done == [] and window.is_free()


def test_the_action_may_ask_the_next_question(window: _Window) -> None:
    window.question.ask(
        _TITLE,
        "First?",
        ("Delete", "Cancel"),
        lambda: window.question.ask(
            "Another Title",
            "Second?",
            ("Yes", "No"),
            lambda: window.done.append("second"),
        ),
    )
    window.click("Delete")
    assert "Second?" in window.texts and window.done == []
    window.click("Yes")
    assert window.done == ["second"] and window.is_free()


def test_a_question_does_not_come_back_with_its_window(window: _Window) -> None:
    window.ask()
    # Another page is shown, and its dialog goes with it.
    window.shown = False
    window.frames(3)
    assert window.is_free()
    window.shown = True
    window.frames(3)
    assert front_dialog() is None and _TEXT not in window.texts


def test_a_question_that_cannot_be_drawn_closes(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_text: str) -> None:
        raise RuntimeError("broken")

    draw = draw_guard.guarded("overlays", window.question.render)
    window.shown = False
    monkeypatch.setattr(window, "_render", lambda: (window._draw(), draw()))  # pyright: ignore[reportPrivateUsage]
    with monkeypatch.context() as broken:
        broken.setattr(imgui, "text_wrapped", fail)
        window.ask()
    window.frames(3)
    assert window.done == [] and window.is_free()
