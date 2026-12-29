"""Which parameters of a device decide whether it has a group object: the menu of the Group Objects
tab and the MCP tools list the same ones."""

from __future__ import annotations

from typing import NamedTuple

from xknxeditor.app.device import Device
from xknxeditor.app.device_channels import placed_parameters
from xknxeditor.app.parameter_search import value_display
from xknxeditor.prod.parser_v2.ui import UiParameter


class ControllingParameter(NamedTuple):
    """A parameter with the labels of the channel and the pages it is on, as the page tree shows
    them (none: on the general page)."""

    parameter: UiParameter
    pages: tuple[str, ...]


def controlling_parameters(
    device: Device, com_object_ref_id: str
) -> list[ControllingParameter]:
    """The parameters shown now that the group object ``com_object_ref_id`` depends on, from the
    outer to the inner one; none for an object the parameters hide. For a module instance or a
    channel those of the same one. Evaluates the device once more: not for every frame."""
    dynamic_ui = device.dynamic_ui
    if dynamic_ui is None:
        return []
    wanted = dynamic_ui.parameters_controlling(com_object_ref_id)
    if not wanted:
        return []
    shown: dict[str, ControllingParameter] = {}
    for parameter, pages in placed_parameters(device.get_ui(), hidden=False):
        shown.setdefault(parameter.ref_id, ControllingParameter(parameter, pages))
    return [shown[ref_id] for ref_id in wanted if ref_id in shown]


def parameter_label(device: Device, ref_id: str, parameter: UiParameter | None) -> str:
    """The label of ``parameter``; without one (or when it is not shown) the name the application
    gives the parameter ``ref_id``."""
    name = parameter.label if parameter is not None else ""
    if not name.strip() and (dynamic_ui := device.dynamic_ui) is not None:
        local = dynamic_ui.local_ref_id(ref_id)
        name = dynamic_ui.indexer.parameter_name(local) or ref_id
    return name


def label_and_value(device: Device, parameter: UiParameter) -> str:
    """A parameter and its value as the parameter page shows them, on one line:
    "Function: Switching"."""
    label = parameter_label(device, parameter.ref_id, parameter).strip().rstrip(":")
    return " ".join(f"{label}: {value_display(parameter, parameter.value)}".split())
