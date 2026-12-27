"""On Windows, a minimized window has the size 0. What is typed into a field, the layout and the work
in the background go on as in a window behind another one."""

from __future__ import annotations

from collections.abc import Iterator
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui.app.minimized import draw_while_minimized
from editor_gui.tests._touch_app import Phone, Steps
from editor_gui.tests.close_while_typing_support import (
    _FIELDS,
    _close,
    _is_stored,
    _new_value,
    _type,
)
from editor_gui.tests.layout_app_support import _places, _run

# pyright: reportPrivateUsage=false

_SIZE = (800.0, 600.0)
_MINIMIZED = (0.0, 0.0)


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.docking_enable
    yield
    imgui.destroy_context(ctx)


class _Window:
    """A window with a field in a docked panel, its frames in the order of hello_imgui."""

    def __init__(self) -> None:
        self.called: list[str] = []
        self.callbacks: Any = SimpleNamespace(
            post_new_frame=lambda: self.called.append("post_new_frame"),
            before_imgui_render=lambda: self.called.append("before_imgui_render"),
        )
        self.text = "Hall"
        self.stored: list[str] = []
        self.panel = (0.0, 0.0)
        self.drawn = (0.0, 0.0)

    def keep_drawing(self) -> None:
        params = SimpleNamespace(callbacks=self.callbacks)
        draw_while_minimized(cast(hello_imgui.RunnerParams, params))

    def frames(self, size: tuple[float, float], count: int = 4) -> None:
        for _ in range(count):
            imgui.get_io().display_size = imgui.ImVec2(*size)
            imgui.new_frame()
            self.callbacks.post_new_frame()
            if imgui.begin_main_menu_bar():
                imgui.end_main_menu_bar()
            space = imgui.dock_space_over_viewport()
            imgui.set_next_window_dock_id(space, imgui.Cond_.first_use_ever)
            imgui.begin("Panel")
            _, self.text = imgui.input_text("##name", self.text)
            if imgui.is_item_deactivated_after_edit():
                self.stored.append(self.text)
            size_now = imgui.get_window_size()
            self.panel = (size_now.x, size_now.y)
            imgui.end()
            self.callbacks.before_imgui_render()
            imgui.render()
            drawn = imgui.get_draw_data().display_size
            self.drawn = (drawn.x, drawn.y)

    def type(self, text: str) -> None:
        field = imgui.internal.find_window_by_name("Panel").get_id("##name")
        imgui.internal.activate_item_by_id(field)
        self.frames(_SIZE)
        imgui.get_io().add_input_characters_utf8(text)
        self.frames(_SIZE)

    def press(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frames(_SIZE, 2)


@pytest.mark.usefixtures("context")
def test_a_field_stays_in_use_while_the_window_is_minimized() -> None:
    window = _Window()
    window.keep_drawing()
    window.frames(_SIZE)
    before = window.panel
    window.type("Porch")
    window.frames(_MINIMIZED)
    assert window.panel == before
    # The graphics card is told that there is nothing to show.
    assert window.drawn == _MINIMIZED
    window.frames(_SIZE)
    assert (window.panel, window.drawn) == (before, _SIZE)
    # The cursor is where it was, and leaving the field stores all of it.
    imgui.get_io().add_input_characters_utf8("!")
    window.frames(_SIZE)
    assert window.stored == []
    window.press(imgui.Key.enter)
    assert window.stored == ["Porch!"]
    assert set(window.called) == {"post_new_frame", "before_imgui_render"}


@pytest.mark.usefixtures("context")
def test_escape_brings_the_old_value_back_after_the_window_was_minimized() -> None:
    window = _Window()
    window.keep_drawing()
    window.frames(_SIZE)
    window.type("Porch")
    window.frames(_MINIMIZED)
    window.frames(_SIZE)
    assert window.text != "Hall"
    window.press(imgui.Key.escape)
    assert window.text == "Hall"


@pytest.mark.usefixtures("context")
def test_a_window_that_starts_minimized_has_no_last_size() -> None:
    window = _Window()
    window.keep_drawing()
    window.frames(_MINIMIZED)
    window.frames(_SIZE)
    window.type("Porch")
    window.press(imgui.Key.enter)
    assert window.stored == ["Porch"]


def _minimize(phone: Phone) -> Steps:
    phone.hub.size = (0, 0)
    phone.hub.wake.set()
    yield 60


def _restore(phone: Phone, size: Any) -> Steps:
    phone.hub.size = size
    phone.hub.wake.set()
    yield 30


def _minimize_while_typing(field: str, phone: Phone) -> Steps:
    show, label, stored = _FIELDS[field]
    draw_while_minimized(hello_imgui.get_runner_params())
    yield from show(phone)
    size, places = phone.hub.size, _places()
    old, steps = stored(phone), len(phone.project.history())
    yield from _type(phone, label, _new_value(field))
    yield from _minimize(phone)
    yield from _restore(phone, size)
    assert _places() == places
    # Still in use: Escape brings the old value back, and typing goes on.
    assert stored(phone) == old and len(phone.project.history()) == steps
    phone.send(t="text", s="7")
    yield 4
    phone.send(t="key", code="Enter", d=True)
    yield 10
    assert stored(phone) == _new_value(field) + "7"
    assert len(phone.project.history()) == steps + 1


@pytest.mark.parametrize("field", ["device name", "text parameter", "group address"])
def test_what_is_typed_is_there_when_the_window_is_back(
    tmp_path: Path, field: str
) -> None:
    _run(tmp_path, partial(_minimize_while_typing, field))


def _close_minimized(phone: Phone) -> Steps:
    show, label, _ = _FIELDS["device name"]
    draw_while_minimized(hello_imgui.get_runner_params())
    yield from show(phone)
    yield from _type(phone, label, "Typed")
    yield from _minimize(phone)
    _close(phone)
    yield 60
    raise AssertionError("the editor did not end")


def test_closing_the_minimized_window_keeps_what_is_typed(tmp_path: Path) -> None:
    _run(tmp_path, _close_minimized, partial(_is_stored, "device name"))


def _work_while_minimized(phone: Phone) -> Steps:
    """A task in the background, and a request of an MCP client."""
    from concurrent.futures import ThreadPoolExecutor

    show, label, _ = _FIELDS["text parameter"]
    draw_while_minimized(hello_imgui.get_runner_params())
    yield from show(phone)
    yield from _type(phone, label, "Typed")
    yield from _minimize(phone)
    context = phone.app._mcp._context()

    def read() -> int:
        return len(phone.project.devices)

    with ThreadPoolExecutor(1) as client:
        answer = client.submit(context.run_locked, read, timeout=30.0)
        yield from phone.until(answer.done, "the answer")
        assert answer.result() == 2
    done: list[str] = []
    phone.app._run_bg("Working", lambda: done.append("task"))
    phone.app._after_bg(lambda: done.append("after"))
    yield from phone.until(lambda: done == ["task", "after"], "the end of the task")


def test_work_goes_on_while_the_window_is_minimized(tmp_path: Path) -> None:
    _run(tmp_path, _work_while_minimized)
