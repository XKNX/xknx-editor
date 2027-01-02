"""The "Program Linked Devices" submenu of the Group Addresses tree."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service_mixins.linked_objects import LinkedDevice
from xknxeditor.download.scope import DownloadScope


@dataclass(frozen=True, slots=True)
class LinkedDownloads:
    """``devices`` gives the devices linked with group addresses (None: not known now),
    ``blocked`` why nothing can be downloaded at the moment, and ``program`` downloads devices,
    given by their node ids."""

    devices: Callable[[Sequence[int]], tuple[LinkedDevice, ...] | None]
    blocked: Callable[[], str | None]
    program: Callable[[Sequence[int], DownloadScope], None]


def render_program_linked_menu(
    downloads: LinkedDownloads, ga_ids: Sequence[int]
) -> None:
    """The submenu for the group addresses ``ga_ids``: a partial or full download of every linked
    device that can be programmed, and of only those that need one when others do not. A partial
    one leaves out the devices that take only a full one. Grayed out with the reason when nothing
    can be programmed."""
    linked = downloads.devices(ga_ids)
    ready = [d for d in linked or () if d.obstacle is None]
    reason = downloads.blocked()
    if reason is None and linked is not None and not ready:
        reason = S.GA_NO_LINKED_TO_PROGRAM
    if not imgui.begin_menu(S.GA_PROGRAM_LINKED, reason is None and bool(ready)):
        if reason is not None:
            imgui.set_item_tooltip(reason)
        return
    pending = [d for d in ready if d.pending]
    _render_scopes(downloads, ready, "all")
    if 0 < len(pending) < len(ready):
        imgui.separator_text(S.GA_ONLY_PENDING)
        _render_scopes(downloads, pending, "pending")
    left_out = len(linked or ()) - len(ready)
    full_only = any(d.full_only for d in ready)
    if left_out or full_only:
        imgui.separator()
    if full_only:
        imgui.text_disabled(M.ONLY_FULL_DOWNLOAD)
    if left_out:
        imgui.text_disabled(S.GA_LINKED_LEFT_OUT(left_out).format(count=left_out))
    imgui.end_menu()


def _render_scopes(
    downloads: LinkedDownloads, devices: Sequence[LinkedDevice], key: str
) -> None:
    partial = [d for d in devices if not d.full_only]
    for text, scope, taken in (
        (S.GA_PARTIAL_DOWNLOAD, DownloadScope.PARTIAL, partial),
        (S.GA_FULL_DOWNLOAD, DownloadScope.FULL, devices),
    ):
        count = M.DRAG_DEVICES(len(taken)).format(count=len(taken))
        label = f"{text}##{key}_{scope.value}"
        if imgui.menu_item(label, count, False, bool(taken))[0]:
            downloads.program([d.node_id for d in taken], scope)
