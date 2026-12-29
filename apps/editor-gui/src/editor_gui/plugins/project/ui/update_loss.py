"""Dialogs that name what updates of application programs did not carry over, and the devices they
could not update: one after an update, which stays open until the user closes it, and one with all
updates since the project was opened. Both can be copied as plain text."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, NamedTuple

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
from editor_gui.widgets.strings import S as WIDGET_S
from editor_gui.widgets.tree import collapsing_header
from editor_gui.widgets.wrapping import dimmed_text
from xknxeditor.app.local_time import date_time_text, recent_text

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.application_update import ApplicationUpdateLoss
    from xknxeditor.app.plugins.project.service_mixins.app_change import (
        ApplicationUpdateResult,
        ApplicationUpdates,
        DeviceUpdate,
    )

# How high the list of the devices gets before it scrolls (unscaled pixels).
_LIST_HEIGHT = 360.0


class _Line(NamedTuple):
    """A line of the dialogs and of the copied text. ``space``: room above it; ``rule``: a line
    above it, where a device begins; ``dimmed``: a heading."""

    text: str
    space: bool = False
    rule: bool = False
    dimmed: bool = False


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


def _failed_lines(made: ApplicationUpdates) -> list[_Line]:
    """Which devices were not updated, and why."""
    if not made.failed:
        return []
    count = len(made.failed)
    return [
        _Line(S.UPDATE_APP_NOT_UPDATED(count).format(count=count), space=True),
        *(_Line(f"{device.name}: {device.reason}") for device in made.failed),
    ]


def _lost_lines(devices: Sequence[DeviceUpdate], intro: str) -> list[_Line]:
    """What the devices lost, device by device, below ``intro``."""
    lines: list[_Line] = []
    for device in devices:
        if device.result is None or not device.result.lost:
            continue
        lines.append(_Line(device.name, rule=True))
        for heading, elements in update_loss_sections(device.result.lost):
            lines.append(_Line(heading, space=True, dimmed=True))
            lines += (_Line(element) for element in elements)
    return [_Line(intro, space=True), *lines] if lines else []


def _result_lines(made: ApplicationUpdates) -> list[_Line]:
    """All an earlier update did, with every device. Without what holds only right after it: which
    devices need a download or have a still newer version."""
    kept = [d for d in made.updated if d.result and not d.result.lost]
    lines = _failed_lines(made)
    lines += _lost_lines(made.updated, S.UPDATE_APP_REMOVED)
    if kept:
        lines.append(_Line(S.UPDATE_APP_NOTHING_REMOVED, space=True))
        lines += (_Line(device.name) for device in kept)
    if made.without_update:
        count = len(made.without_update)
        text = S.UPDATE_APP_WITHOUT(count).format(count=count)
        lines.append(_Line(text, space=True))
        lines += (_Line(device.name) for device in made.without_update)
    return lines


def _render_lines(lines: Sequence[_Line]) -> None:
    for line in lines:
        if line.rule:
            imgui.separator()
        if line.space:
            imgui.spacing()
        if line.dimmed:
            dimmed_text(line.text)
        else:
            imgui.text_wrapped(line.text)


def _plain_text(lines: Sequence[_Line]) -> str:
    """The lines as they are copied: an empty line where the dialog leaves room."""
    parts: list[str] = []
    for line in lines:
        if parts and (line.rule or line.space):
            parts.append("")
        parts.append(line.text)
    return "\n".join(parts)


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
        summary: list[_Line] = []
        details: list[_Line] = []
        if self._waiting:
            made = self._waiting[0]
            summary = [_Line(line) for line in update_summary(made)]
            details = [
                *_failed_lines(made),
                *_lost_lines(made.updated, S.UPDATE_APP_LOST),
            ]
            _render_lines(summary)
            if _begin_list():
                _render_lines(details)
            imgui.end_child()
        clicked = dialog_buttons(WIDGET_S.COPY_ALL, S.BTN_OK)
        if clicked == 0:
            imgui.set_clipboard_text(_plain_text([*summary, *details]))
        elif clicked == 1 or not self._waiting:
            del self._waiting[:1]
            imgui.close_current_popup()
        end_dialog()


class UpdateResultsDialog:
    """What all updates since the project was opened did, newest first."""

    def __init__(
        self, get_results: Callable[[], Sequence[ApplicationUpdateResult]]
    ) -> None:
        self._get_results = get_results
        self._requested = self._close = False

    def open(self) -> None:
        self._requested, self._close = True, False

    def cancel(self) -> None:
        """Close it: another project is open."""
        self._requested, self._close = False, True

    def render(self) -> None:
        popup = f"{S.UPDATE_APP_RESULTS}###update_results"
        if self._requested:
            imgui.open_popup(popup)
            self._requested = False
        # The project can be undone and redone with it open: it shows which updates are undone.
        if not begin_dialog(popup, width=QUESTION_WIDTH, undoable=True):
            self._close = False
            return
        results = self._get_results()
        if _begin_list():
            for index, result in enumerate(results):
                heading = _heading(result, recent_text(result.time))
                # The same one stays open when a newer one comes on top.
                label = f"{heading}###update{len(results) - index}"
                flags = 0 if index else imgui.TreeNodeFlags_.default_open
                if collapsing_header(label, flags):
                    _render_lines(_result_lines(result.made))
        imgui.end_child()
        clicked = dialog_buttons(
            WIDGET_S.COPY_ALL, S.BTN_CLOSE, enabled=[bool(results), True]
        )
        if clicked == 0:
            imgui.set_clipboard_text(_results_text(results))
        elif clicked == 1 or self._close:
            imgui.close_current_popup()
        self._close = False
        end_dialog()


def _heading(result: ApplicationUpdateResult, time: str) -> str:
    """When an update was made, and whether it is undone."""
    return S.UPDATE_APP_UNDONE.format(time=time) if result.undone else time


def _results_text(results: Sequence[ApplicationUpdateResult]) -> str:
    """All of the updates as they are copied, also those that are folded up, and always with the
    date: the text is read elsewhere and later."""
    return "\n\n\n".join(
        _plain_text(
            [
                _Line(_heading(r, date_time_text(r.time, seconds=True))),
                *_result_lines(r.made),
            ]
        )
        for r in results
    )


def _begin_list() -> bool:
    """The part of a dialog that scrolls with many devices: the buttons stay in view."""
    imgui.set_next_window_size_constraints(
        imgui.ImVec2(0.0, 0.0), imgui.ImVec2(imgui.FLT_MAX, px(_LIST_HEIGHT))
    )
    return imgui.begin_child("##devices", child_flags=imgui.ChildFlags_.auto_resize_y)
