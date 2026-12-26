"""What is typed into a field is in the project when the editor ends, when Ctrl+S says so, and when
another project is opened meanwhile, as if the field had been left before."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from editor_gui.tests._touch_app import Phone, Steps, ref
from editor_gui.tests.test_layout_app import (
    _open_project,
    _run,
)

# pyright: reportPrivateUsage=false


def _close(phone: Phone) -> None:
    """The close button of the window and Cmd+Q, as hello_imgui handles them."""
    from imgui_bundle import hello_imgui

    if phone.app.confirm_exit():
        hello_imgui.get_runner_params().app_shall_exit = True


def _exit_entry(phone: Phone) -> None:
    """File > Exit, or Exit in another place, in the next frame."""
    phone.app._ui_executor.submit(phone.app._exit)


def _stop(how: str, phone: Phone) -> None:
    """The tray icon ("ask") and a signal ("now")."""
    phone.hub.exit_request = how
    phone.hub.wake.set()


_WAYS: dict[str, Callable[[Phone], None]] = {
    "window": _close,
    "menu": _exit_entry,
    "tray": partial(_stop, "ask"),
    "signal": partial(_stop, "now"),
}


def _select_all(phone: Phone) -> Steps:
    from imgui_bundle import imgui

    yield 2
    context = imgui.get_current_context()
    assert context.active_id == context.input_text_state.id_ != 0, "no field in use"
    context.input_text_state.select_all()
    yield 1


def _type(phone: Phone, label: str, text: str) -> Steps:
    """Replace the text of the field, and stay in it."""
    yield from phone.click(label)
    yield from _select_all(phone)
    phone.send(t="text", s=text)
    yield 4


def _device(phone: Phone) -> Any:
    return next(
        d for d in phone.project.devices if d.node_id == phone.project.selected_node_id
    )


def _select_device(phone: Phone) -> Steps:
    yield from _open_project(phone)
    phone.project.selected_node_id = min(d.node_id for d in phone.project.devices)
    yield 20


def _select_group_address(phone: Phone) -> Steps:
    yield from _open_project(phone)
    (address,) = phone.project.group_addresses
    phone.project.select_element("group_address", address.id)
    yield 20


def _select_room(phone: Phone) -> Steps:
    yield from _open_project(phone)
    phone.project.selected_space_id = _room(phone).id
    yield 20


def _room(phone: Phone) -> Any:
    (building,) = phone.project.get_space_tree()
    return building.children[0]


def _show_project(phone: Phone) -> Steps:
    yield from _open_project(phone)
    yield from phone.click("tab:project_info")


_FIELDS: dict[str, tuple[Callable[[Phone], Steps], str, Callable[[Phone], str]]] = {
    "device name": (_select_device, "##name", lambda phone: _device(phone).name),
    "device description": (
        _select_device,
        "##description",
        lambda phone: _device(phone).description,
    ),
    "text parameter": (
        _select_device,
        f"##1_{ref('Text')}",
        lambda phone: _device(phone).get_param_value(ref("Text")),
    ),
    "number parameter": (
        _select_device,
        f"##1_{ref('Number')}",
        lambda phone: _device(phone).get_param_value(ref("Number")),
    ),
    "group address": (
        _select_group_address,
        "##element_name",
        lambda phone: phone.project.group_addresses[0].name,
    ),
    "room": (_select_room, "##space_name", lambda phone: _room(phone).name),
    "project": (
        _show_project,
        "##project_name",
        lambda phone: phone.project.get_project_metadata().name,
    ),
}


def _new_value(field: str) -> str:
    return "42" if field == "number parameter" else "Typed"


def _type_and_end(field: str, way: str, phone: Phone) -> Steps:
    show, label, stored = _FIELDS[field]
    yield from show(phone)
    steps = len(phone.project.history())
    yield from _type(phone, label, _new_value(field))
    assert stored(phone) != _new_value(field)
    assert len(phone.project.history()) == steps
    _WAYS[way](phone)
    yield 60
    raise AssertionError("the editor did not end")


def _is_stored(field: str, phone: Phone) -> Steps:
    show, _, stored = _FIELDS[field]
    yield from show(phone)
    assert stored(phone) == _new_value(field)
    # Closing the project stores nothing else: the text is one step.
    phone.project.undo()
    yield 10
    assert stored(phone) != _new_value(field)


def _end_while_typing(folder: Path, field: str, way: str) -> None:
    _run(folder, partial(_type_and_end, field, way), partial(_is_stored, field))


@pytest.mark.parametrize("field", _FIELDS)
def test_what_is_typed_is_there_after_the_window_was_closed(
    tmp_path: Path, field: str
) -> None:
    _end_while_typing(tmp_path, field, "window")


@pytest.mark.parametrize("way", ["menu", "tray", "signal"])
def test_every_way_to_end_the_editor_stores_what_is_typed(
    tmp_path: Path, way: str
) -> None:
    _end_while_typing(tmp_path, "number parameter", way)


_NAME = "##name"
_TEXT = f"##1_{ref('Text')}"
_TOO_LONG = "x" * 24


def _ctrl_s(phone: Phone) -> Steps:
    """As the page sends it."""
    for down in (True, False):
        phone.send(t="mods", c=down, s=False, a=False, m=False)
        phone.send(t="key", code="KeyS", d=down)
        yield 4
    yield 6


def _toasts(phone: Phone) -> list[str]:
    return [toast.text for toast in phone.app._toasts.items]


def _save_while_typing(phone: Phone) -> Steps:
    from editor_gui.strings import S

    yield from _select_device(phone)
    yield from _type(phone, _NAME, "Porch")
    steps = len(phone.project.history())
    yield from _ctrl_s(phone)
    assert _device(phone).name == "Porch"
    assert len(phone.project.history()) == steps + 1
    assert S.SAVED_AUTOMATICALLY in _toasts(phone)
    # Typed on where the cursor was, in the same field.
    phone.send(t="text", s=" 2")
    yield 4
    yield from _ctrl_s(phone)
    assert _device(phone).name == "Porch 2"
    assert len(phone.project.history()) == steps + 2
    # Nothing new: no step.
    yield from _ctrl_s(phone)
    assert len(phone.project.history()) == steps + 2


def test_ctrl_s_stores_the_field_and_typing_goes_on_in_it(tmp_path: Path) -> None:
    _run(tmp_path, _save_while_typing)


def _save_a_refused_value(phone: Phone) -> Steps:
    from editor_gui.strings import S

    yield from _select_device(phone)
    yield from _type(phone, _TEXT, _TOO_LONG)
    yield from _ctrl_s(phone)
    device = _device(phone)
    assert device.get_param_value(ref("Text")) == "Hall"
    # In the red field, and in a toast with the reason.
    reason = device.param_errors[ref("Text")]
    (told,) = _toasts(phone)
    assert told.startswith("Not saved: ") and "Text" in told and reason in told
    # Still so the next time, and told once.
    yield from _ctrl_s(phone)
    assert _toasts(phone) == [told]
    yield from _type(phone, _TEXT, "Porch")
    yield from _ctrl_s(phone)
    assert _device(phone).get_param_value(ref("Text")) == "Porch"
    assert S.SAVED_AUTOMATICALLY in _toasts(phone)


def test_ctrl_s_tells_why_a_value_is_not_saved(tmp_path: Path) -> None:
    _run(tmp_path, _save_a_refused_value)


def _escape_and_close(phone: Phone) -> Steps:
    yield from _select_device(phone)
    yield from _type(phone, _NAME, "Typed")
    phone.send(t="key", code="Escape", d=True)
    # At once: the key is not taken yet.
    _close(phone)
    yield 60
    raise AssertionError("the editor did not end")


def _close_with_a_refused_value(phone: Phone) -> Steps:
    yield from _select_device(phone)
    assert _device(phone).name == "Hall"
    yield from _type(phone, _TEXT, _TOO_LONG)
    _close(phone)
    yield 60
    raise AssertionError("the editor did not end")


def _nothing_is_stored(phone: Phone) -> Steps:
    yield from _select_device(phone)
    assert _device(phone).get_param_value(ref("Text")) == "Hall"


def test_escape_and_a_refused_value_store_nothing(tmp_path: Path) -> None:
    _run(tmp_path, _escape_and_close, _close_with_a_refused_value, _nothing_is_stored)


def _ask_while_typing(phone: Phone) -> Steps:
    from imgui_bundle import hello_imgui

    from editor_gui.strings import S

    yield from _select_device(phone)
    assert phone.app._connection_service.begin_operation("recover", "1.1.1")
    yield from _type(phone, _NAME, "Typed")
    _close(phone)
    yield from phone.wait(S.EXIT_KEEP_WORKING)
    assert _device(phone).name == "Typed"
    yield from phone.click(S.EXIT_KEEP_WORKING)
    assert not hello_imgui.get_runner_params().app_shall_exit
    assert not phone.app._exit_requested


def test_the_question_before_an_exit_still_comes(tmp_path: Path) -> None:
    _run(tmp_path, _ask_while_typing)


def _open_another(how: str, phone: Phone) -> Steps:
    """Another project comes from outside while the user types: a file sent by another editor
    or the Finder, or an MCP client."""
    import shutil
    from concurrent.futures import ThreadPoolExecutor

    from editor_gui.plugins.mcp.context import change_project

    yield from _select_device(phone)
    file = phone.project.path
    other = file.with_name("other.xknx")
    shutil.copy(file, other)
    yield from _type(phone, _NAME, "Typed")
    if how == "file":
        phone.app._editor_requests.append({"cmd": "activate", "file": str(other)})
    else:
        context = phone.app._runtime.mcp._context()
        with ThreadPoolExecutor(1) as client:
            done = client.submit(
                change_project,
                context,
                lambda: phone.project.open(other),
                timeout=30.0,
            )
            yield from phone.until(done.done, "the answer")
            done.result()
    yield from phone.until(
        lambda: (
            phone.project.path == other
            and not phone.project.loading
            and not phone.app._progress_running
        ),
        "the other project",
    )
    yield 20
    assert "Typed" not in [d.name for d in phone.project.devices]


@pytest.mark.parametrize("how", ["file", "mcp"])
def test_another_project_opened_meanwhile_keeps_what_is_typed(
    tmp_path: Path, how: str
) -> None:
    _run(tmp_path, partial(_open_another, how), partial(_is_stored, "device name"))
