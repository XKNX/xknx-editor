"""Dialog that names what an update of application programs did not carry over, and the devices it
could not update; it stays open until the user closes it."""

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
from editor_gui.widgets.dpi import px

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.application_update import ApplicationUpdateLoss
    from xknxeditor.app.plugins.project.service_mixins.app_change import (
        ApplicationUpdates,
    )

# How high the list of the devices gets before it scrolls (unscaled pixels).
_LIST_HEIGHT = 360.0


def update_loss_sections(loss: ApplicationUpdateLoss) -> list[tuple[str, list[str]]]:
    """What an update removed: a heading for each kind and a line for each element."""
    links = [f"{link.group_object}: {link.group_address}" for link in loss.links]
    parameters = [f"{lost.parameter}: {lost.value}" for lost in loss.parameters]
    return [
        (heading, lines)
        for heading, lines in (
            (f"{S.GROUP_ADDRESS_LINKS} ({len(links)})", links),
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


def update_summary(made: ApplicationUpdates) -> list[str]:
    """What an update did: a line for how many devices were updated, how many had no newer
    version and how many could be updated once more."""
    return [
        text(count).format(count=count)
        for text, count in (
            (S.UPDATE_APP_DONE, len(made.updated)),
            (S.UPDATE_APP_AGAIN, len(made.again)),
            (S.UPDATE_APP_WITHOUT, len(made.without_update)),
        )
        if count
    ]


class UpdateLossDialog:
    """What updates did, when there is more to tell than how many devices they updated."""

    def __init__(self) -> None:
        # The updates not confirmed yet.
        self._waiting: list[ApplicationUpdates] = []

    def open(self, made: ApplicationUpdates) -> None:
        """Show what an update removed and could not do, after what is shown already."""
        self._waiting.append(made)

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
            made = self._waiting[0]
            for line in update_summary(made):
                imgui.text_wrapped(line)
            # Many devices scroll in here: the button stays in view.
            imgui.set_next_window_size_constraints(
                imgui.ImVec2(0.0, 0.0),
                imgui.ImVec2(imgui.FLT_MAX, px(_LIST_HEIGHT)),
            )
            if imgui.begin_child(
                "##devices", child_flags=imgui.ChildFlags_.auto_resize_y
            ):
                _render_devices(made)
            imgui.end_child()
        if dialog_buttons(S.BTN_OK) == 0 or not self._waiting:
            del self._waiting[:1]
            imgui.close_current_popup()
        end_dialog()


def _render_devices(made: ApplicationUpdates) -> None:
    """Why devices were not updated, then what the others lost, device by device."""
    if made.failed:
        count = len(made.failed)
        imgui.spacing()
        imgui.text_wrapped(S.UPDATE_APP_NOT_UPDATED(count).format(count=count))
        for device in made.failed:
            imgui.text_wrapped(f"{device.name}: {device.reason}")
    lost = [(d.name, d.result.lost) for d in made.updated if d.result and d.result.lost]
    if not lost:
        return
    imgui.spacing()
    imgui.text_wrapped(S.UPDATE_APP_LOST)
    for name, loss in lost:
        imgui.separator()
        imgui.text_wrapped(name)
        for heading, lines in update_loss_sections(loss):
            imgui.spacing()
            imgui.text_disabled(heading)
            for line in lines:
                imgui.text_wrapped(line)
