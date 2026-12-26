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


def _save_a_taken_address(phone: Phone) -> Steps:
    from editor_gui.plugins.project.messages import S as M
    from editor_gui.strings import S

    yield from _open_project(phone)
    (first,) = phone.project.group_addresses
    main, middle, sub = first.address.split("/")
    phone.project.create_group_address(f"{main}/{middle}/{int(sub) + 1}", "Second")
    second = next(ga for ga in phone.project.group_addresses if ga.id != first.id)
    phone.project.select_element("group_address", second.id)
    yield 20
    yield from _type(phone, "##element_address", first.address)
    yield from _ctrl_s(phone)
    # The reason, in a toast and below the field, which has the keyboard and its old address.
    (told,) = _toasts(phone)
    assert told == M.GA_RENUMBER_FAILED
    panel = phone.app._project_plugin._element_details
    assert panel._error == told
    assert next(
        ga.address for ga in phone.project.group_addresses if ga.id == second.id
    ) == (second.address)
    # Nothing is refused any more once another address is entered.
    free = f"{main}/{middle}/{int(sub) + 2}"
    yield from _select_all(phone)
    phone.send(t="text", s=free)
    yield 4
    yield from _ctrl_s(phone)
    assert free in [ga.address for ga in phone.project.group_addresses]
    assert S.SAVED_AUTOMATICALLY in _toasts(phone)
    assert not panel._error


def test_ctrl_s_tells_the_reason_shown_below_the_field(tmp_path: Path) -> None:
    _run(tmp_path, _save_a_taken_address)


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
        context = phone.app._mcp._context()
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


def _fail_to_open_another(what: str, phone: Phone) -> Steps:
    """The change of the project an MCP client asks for fails while the user types: it is refused,
    or the project is another one by then."""
    from concurrent.futures import ThreadPoolExecutor

    from editor_gui.plugins.mcp.context import change_project

    yield from _select_device(phone)
    file = phone.project.path
    yield from _type(phone, _NAME, "Po")

    def change() -> None:
        if what == "reopened":
            phone.project.open(file)
        raise ValueError("no such file")

    context = phone.app._mcp._context()
    with ThreadPoolExecutor(1) as client:
        done = client.submit(change_project, context, change, timeout=30.0)
        yield from phone.until(done.done, "the answer")
        assert str(done.exception()) == "no such file"
    yield 6
    phone.send(t="text", s="rch")
    yield 4
    yield from _ctrl_s(phone)
    names = [device.name for device in phone.project.devices]
    assert ("Porch" if what == "refused" else "Po") in names


@pytest.mark.parametrize("what", ["refused", "reopened"])
def test_typing_goes_on_when_another_project_could_not_be_opened(
    tmp_path: Path, what: str
) -> None:
    _run(tmp_path, partial(_fail_to_open_another, what))


def _send_text(phone: Phone, text: str) -> None:
    for letter in text:
        phone.send(t="text", s=letter)


def _send_click(phone: Phone, label: str) -> None:
    x, y = phone.middle(label)
    phone.send(t="move", x=x, y=y)
    for down in (True, False):
        phone.send(t="button", b=0, d=down)


def _fail_a_switch(phone: Phone, meanwhile: Callable[[], None]) -> Steps:
    """An MCP client opens a project that is not there; ``meanwhile`` the user goes on, between
    the field was left and gets the keyboard back."""
    from concurrent.futures import ThreadPoolExecutor

    from editor_gui.plugins.mcp.context import change_project

    def change() -> None:
        meanwhile()
        raise ValueError("no such file")

    context = phone.app._mcp._context()
    with ThreadPoolExecutor(1) as client:
        done = client.submit(change_project, context, change, timeout=30.0)
        yield from phone.until(done.done, "the answer")
        assert str(done.exception()) == "no such file"
    yield 20


def _save_and(phone: Phone, meanwhile: Callable[[], None], late: bool = False) -> Steps:
    """Ctrl+S; ``meanwhile`` as above, or ``late``: in the frame that gives the keyboard back."""
    for down in (True, False):
        phone.send(t="mods", c=down, s=False, a=False, m=False)
        phone.send(t="key", code="KeyS", d=down)
    app = phone.app
    yield from phone.until(
        lambda: bool(app._after_edits) and app._edits_left_at is not None,
        "the field to be left",
    )
    if late:
        yield from phone.until(lambda: not app._after_edits, "the answer")
    meanwhile()
    yield 20


_LEFT_BY: dict[str, Callable[[Phone, Callable[[], None]], Steps]] = {
    "failed switch": _fail_a_switch,
    "ctrl+s": _save_and,
    "ctrl+s, late": partial(_save_and, late=True),
}


def _click_elsewhere(how: str, phone: Phone) -> Steps:
    yield from _select_device(phone)
    before = _device(phone).description
    yield from _type(phone, _NAME, "Porch")
    yield from _LEFT_BY[how](phone, lambda: _send_click(phone, "##description"))
    yield from _select_all(phone)
    phone.send(t="text", s="new")
    yield 4
    yield from _ctrl_s(phone)
    assert before != "new"
    assert (_device(phone).name, _device(phone).description) == ("Porch", "new")


@pytest.mark.parametrize("how", _LEFT_BY)
def test_a_click_into_another_field_meanwhile_counts(tmp_path: Path, how: str) -> None:
    _run(tmp_path, partial(_click_elsewhere, how))


def _type_meanwhile(how: str, phone: Phone) -> Steps:
    yield from _select_device(phone)
    yield from _type(phone, _NAME, "Wohn")
    yield from _LEFT_BY[how](phone, lambda: _send_text(phone, "zimmer"))
    _send_text(phone, " unten")
    yield 10
    yield from _ctrl_s(phone)
    assert _device(phone).name == "Wohnzimmer unten"


@pytest.mark.parametrize("how", _LEFT_BY)
def test_letters_typed_meanwhile_are_not_lost(tmp_path: Path, how: str) -> None:
    _run(tmp_path, partial(_type_meanwhile, how))


def _input_goes_on(phone: Phone) -> Steps:
    """A switch that never tells how it ended, and one that worked: input waits no longer."""
    import time

    yield from _select_device(phone)
    yield from _type(phone, _NAME, "Porch")
    left: list[bool] = []
    phone.app._after_open_edit(lambda: left.append(True), resumable=True)
    yield from phone.until(lambda: bool(left), "the field to be left")
    assert phone.app._input_held_since is not None
    start = time.monotonic()
    yield from phone.until(
        lambda: phone.app._input_held_since is None, "the end of the wait"
    )
    assert time.monotonic() - start > 0.5
    # The user went on elsewhere: the field does not get the keyboard any more.
    yield from phone.click("##description")
    phone.app._resume_open_edit()
    yield 6
    yield from _select_all(phone)
    phone.send(t="text", s="new")
    yield 4
    left.clear()
    phone.app._after_open_edit(lambda: left.append(True), resumable=True)
    yield from phone.until(lambda: bool(left), "the field to be left")
    phone.app._drop_open_edit()
    yield from phone.click(_NAME)
    yield from _select_all(phone)
    phone.send(t="text", s="Hall 2")
    yield 4
    yield from _ctrl_s(phone)
    assert (_device(phone).name, _device(phone).description) == ("Hall 2", "new")


def test_input_does_not_wait_for_ever(tmp_path: Path) -> None:
    _run(tmp_path, _input_goes_on)
