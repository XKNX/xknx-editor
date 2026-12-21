"""Shared editor widgets."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from editor_gui.widgets.group_objects_widgets import GroupObjectsTable
    from editor_gui.widgets.hex_view import HexView
    from editor_gui.widgets.parameter_widgets import (
        ButtonActions,
        EnumPopup,
        EnumPopupRequest,
        count_parameters,
        differing_param_refs,
        render_param_widget,
        render_ui_tree,
        stacked_layout,
        take_selected_help,
    )

__all__ = [
    "ButtonActions",
    "EnumPopup",
    "EnumPopupRequest",
    "GroupObjectsTable",
    "HexView",
    "count_parameters",
    "differing_param_refs",
    "render_param_widget",
    "render_ui_tree",
    "stacked_layout",
    "take_selected_help",
]


def __getattr__(name: str) -> Any:
    if name not in __all__:
        raise AttributeError(name)
    module = {
        "GroupObjectsTable": "group_objects_widgets",
        "HexView": "hex_view",
    }.get(name, "parameter_widgets")
    return getattr(import_module(f"{__name__}.{module}"), name)
