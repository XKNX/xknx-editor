""" "Reset All Parameters…" of a device: the menu item of the trees and the question that tells
what will be lost."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from xknxeditor.app.device import device_label

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ParameterReset

_TOOLTIP_WIDTH = 28  # in text heights


def render_reset_item(
    node_id: int,
    get_reset: Callable[[int], ParameterReset],
    ask: Callable[[int], None],
) -> None:
    """The menu item, gray with the reason as its tooltip when there is nothing to reset."""
    reset = get_reset(node_id)
    refusal = reset.refusal
    if imgui.menu_item(S.CONTEXT_RESET_PARAMETERS, "", False, reset.parameters > 0)[0]:
        ask(node_id)
    if refusal is not None and imgui.is_item_hovered(
        imgui.HoveredFlags_.allow_when_disabled
    ):
        imgui.begin_tooltip()
        imgui.push_text_wrap_pos(_TOOLTIP_WIDTH * imgui.get_font_size())
        imgui.text_unformatted(refusal.text)
        imgui.pop_text_wrap_pos()
        imgui.end_tooltip()


class ParameterResetDialog:
    """Asks before the parameters of a device are reset. What it tells follows the project: it
    may change over MCP while the question is open."""

    def __init__(
        self,
        find_device: Callable[[int], Device | None],
        get_reset: Callable[[int], ParameterReset],
        reset: Callable[[int], None],
    ) -> None:
        self._find_device = find_device
        self._get_reset = get_reset
        self._reset = reset
        self._node_id: int | None = None
        # What the question told last, with the name of the device: shown on while another
        # thread holds the project.
        self._told: tuple[str, ParameterReset] | None = None
        self._open = False

    def ask(self, node_id: int) -> None:
        self._node_id = node_id
        self._told = None
        self._open = True

    def cancel(self) -> None:
        """Forget the question: another project is open."""
        self._node_id = None

    def render(self) -> None:
        popup = f"{S.RESET_PARAMETERS_TITLE}###reset_parameters"
        if closed_by_error(popup):
            self._node_id = None
        if self._open:
            self._open = False
            imgui.open_popup(popup)
        if not begin_dialog(popup, width=QUESTION_WIDTH):
            return
        node_id = self._node_id
        current = None if node_id is None else self._get_reset(node_id)
        if node_id is None or current is None or current.refusal is not None:
            self._node_id = None
            imgui.close_current_popup()
            end_dialog()
            return
        device = self._find_device(node_id)
        if device is not None and current.parameters:
            self._told = (device_label(device), current)
        if self._told is None:
            end_dialog()
            return
        name, reset = self._told
        imgui.text_wrapped(S.RESET_PARAMETERS_CONFIRM(reset.parameters, name))
        if reset.texts:
            imgui.text_wrapped(S.RESET_PARAMETERS_TEXTS(reset.texts))
        if reset.links:
            imgui.spacing()
            imgui.text_wrapped(S.SMARTTOUCH_REMOVES_LINKS)
            for link in reset.links:
                imgui.bullet()
                imgui.same_line()
                imgui.text_wrapped(f"{link.group_object}: {link.group_address}")
        clicked = dialog_buttons(S.RESET_PARAMETERS_BUTTON, S.BTN_CANCEL)
        if clicked is not None:
            self._node_id = None
            imgui.close_current_popup()
        end_dialog()
        if clicked == 0:
            self._reset(node_id)
