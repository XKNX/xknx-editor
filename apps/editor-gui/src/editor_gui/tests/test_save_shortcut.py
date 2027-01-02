"""Ctrl+S: the project is saved with every change, so the shortcut says so (also in the browser UI,
whose page passes the key on instead of saving the page), or offers Save As while the project has no
name yet."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from editor_gui.widgets.toasts import Toasts

# pyright: reportPrivateUsage=false


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _press(app: Any, *keys: imgui.Key) -> None:
    """One frame with ``keys`` going down, then one with them up."""
    io = imgui.get_io()
    for down in (True, False):
        for key in keys:
            io.add_key_event(key, down)
        imgui.new_frame()
        KnxGuiApp._handle_shortcuts(app)
        imgui.end_frame()


class _App:
    """The parts of the app Ctrl+S uses. ``leaving`` is what happens when the field typed into is
    left, before the app goes on."""

    def __init__(self, *, is_open: bool = True, is_untitled: bool = False) -> None:
        self.refused: list[str] = []
        self.asked: list[bool] = []
        self.leaving: Callable[[], object] = lambda: None
        self._project_service = SimpleNamespace(
            is_open=is_open,
            is_untitled=is_untitled,
            refused_inputs=lambda: self.refused,
        )
        self._toasts = Toasts()
        self._files = file_dialogs.Asked()

    def _open_palette(self) -> None: ...

    def _progress_in_front(self) -> bool:
        return False

    def _save_as(self) -> None:
        self.asked.append(True)

    def _flash_toast(self, text: str) -> None:
        self._toasts.add(text, "success", 2.0)

    def _warn_toast(self, text: str) -> None:
        self._toasts.add(text, "warning", 8.0)

    def _after_open_edit(self, then: Callable[[], None], *, keep_field: bool) -> None:
        assert keep_field
        self.leaving()
        then()

    def _answer_save(self, told: set[int], asked: int) -> None:
        KnxGuiApp._answer_save(self, told, asked)  # type: ignore[arg-type]  # pyright: ignore

    @property
    def toasts(self) -> list[str]:
        return [toast.text for toast in self._toasts.items]

    def save(self) -> None:
        _press(self, imgui.Key.mod_ctrl, imgui.Key.s)


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("is_open", [True, False])
def test_ctrl_s_tells_that_the_project_saves_itself(is_open: bool) -> None:
    app = _App(is_open=is_open)
    app.save()
    assert app.toasts == ([S.SAVED_AUTOMATICALLY] if is_open else [])
    # S alone is no shortcut.
    before = app.toasts
    _press(app, imgui.Key.s)
    assert app.toasts == before


@pytest.mark.usefixtures("context")
def test_ctrl_s_does_not_say_saved_when_the_field_was_refused() -> None:
    app = _App()
    # Of another time: it says nothing about this field.
    app._warn_toast("The address is taken")
    app.leaving = lambda: app._warn_toast("The name is too long")
    app.save()
    assert app.toasts == ["The address is taken", "The name is too long"]
    app.leaving = lambda: None
    app.save()
    assert app.toasts[2:] == [S.SAVED_AUTOMATICALLY]


@pytest.mark.usefixtures("context")
def test_ctrl_s_names_a_few_refused_values_once() -> None:
    app = _App()
    app.refused = [f"Not saved: {n}" for n in range(5)]
    app.save()
    app.save()
    assert app.toasts == app.refused[:3]


@pytest.mark.usefixtures("context")
def test_ctrl_s_offers_save_as_for_an_untitled_project() -> None:
    app = _App(is_untitled=True)
    app.save()
    assert app.asked == [True]
    # Not a second file dialog while the first one is open.
    app._files.ask(
        SimpleNamespace(ready=lambda: False, result=str),
        print,
        about="save as",
    )
    app.save()
    assert app.asked == [True]
    assert app.toasts == []
    # What is not in the project is told here too.
    app.refused = ["Not saved: 1"]
    app.save()
    assert app.toasts == app.refused
