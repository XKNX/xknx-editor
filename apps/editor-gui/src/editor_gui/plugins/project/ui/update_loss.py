"""Dialog that names what an update of the application program did not carry over; it stays open
until the user closes it."""

from __future__ import annotations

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

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.application_update import ApplicationUpdateLoss


def update_loss_sections(loss: ApplicationUpdateLoss) -> list[tuple[str, list[str]]]:
    """What an update removed: a heading for each kind and a line for each element."""
    links = [f"{link.group_object}: {link.group_address}" for link in loss.links]
    parameters = [f"{lost.parameter}: {lost.value}" for lost in loss.parameters]
    return [
        (heading, lines)
        for heading, lines in (
            (f"{S.CONFIG_INCLUDE_LINKS} ({len(links)})", links),
            (S.EDITOR_TAB_PARAMETERS.format(count=len(parameters)), parameters),
            (
                S.CHANGE_APP_LOSS_OBJECTS.format(count=len(loss.group_objects)),
                list(loss.group_objects),
            ),
            (
                S.CHANGE_APP_LOSS_CHANNELS.format(count=len(loss.channels)),
                list(loss.channels),
            ),
            (S.EDITOR_TAB_PLUGIN_PARAMS, list(loss.plugin_data)),
        )
        if lines
    ]


class UpdateLossDialog:
    def __init__(self) -> None:
        # The updates not confirmed yet, each with the name of its device.
        self._waiting: list[tuple[str, ApplicationUpdateLoss]] = []

    def open(self, device: str, loss: ApplicationUpdateLoss) -> None:
        """Show what the update of ``device`` removed, after what is shown already."""
        self._waiting.append((device, loss))

    def cancel(self) -> None:
        """Forget what is shown: another project is open."""
        self._waiting.clear()

    def render(self) -> None:
        popup = f"{S.UPDATE_APPLICATION_VERSION}###update_loss"
        if closed_by_error(popup):
            self._waiting.clear()
        # The progress of the update, or another dialog, is still open: afterwards.
        if self._waiting and not imgui.is_popup_open("", imgui.PopupFlags_.any_popup):
            imgui.open_popup(popup)
        if not begin_dialog(popup, width=QUESTION_WIDTH):
            return
        if self._waiting:
            device, loss = self._waiting[0]
            imgui.text_wrapped(device)
            imgui.text_wrapped(S.UPDATE_APP_LOST)
            for heading, lines in update_loss_sections(loss):
                imgui.spacing()
                imgui.text_disabled(heading)
                for line in lines:
                    imgui.text_wrapped(line)
        if dialog_buttons(S.BTN_OK) == 0 or not self._waiting:
            del self._waiting[:1]
            imgui.close_current_popup()
        end_dialog()
