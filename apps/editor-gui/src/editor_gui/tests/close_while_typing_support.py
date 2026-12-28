from __future__ import annotations

from collections.abc import Callable
from typing import Any

from editor_gui.tests._touch_app import Phone, Steps, ref
from editor_gui.tests.layout_app_support import _open_project

# pyright: reportPrivateUsage=false


def _close(phone: Phone) -> None:
    """The close button of the window and Cmd+Q, as hello_imgui handles them."""
    from imgui_bundle import hello_imgui

    if phone.app.confirm_exit():
        hello_imgui.get_runner_params().app_shall_exit = True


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


def _select_both_devices(phone: Phone) -> Steps:
    yield from _select_device(phone)
    nodes = sorted(d.node_id for d in phone.project.devices)
    assert len(nodes) == 2
    phone.project.set_multi_selection(nodes[0], nodes)
    yield 20


def _number_of_both(phone: Phone) -> str:
    """The number when both devices have the same one."""
    values = {d.get_param_value(ref("Number")) for d in phone.project.devices}
    return values.pop() if len(values) == 1 else f"different: {values}"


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
    "number parameter of two devices": (
        _select_both_devices,
        f"##1_{ref('Number')}",
        _number_of_both,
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
    return "42" if field.startswith("number parameter") else "Typed"


def _is_stored(field: str, phone: Phone) -> Steps:
    show, _, stored = _FIELDS[field]
    yield from show(phone)
    assert stored(phone) == _new_value(field)
    # Closing the project stores nothing else: the text is one step.
    phone.project.undo()
    yield 10
    assert stored(phone) != _new_value(field)
