"""Shared options dialog for transferring a device configuration (parameters, settings of the
group objects or, for a paste, their flags, group-address links), used by both the Topology tree
and the Buildings tree."""

from __future__ import annotations

from collections.abc import Callable

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.dialog import begin_dialog, dialog_buttons, end_dialog


class DeviceConfigDialog:
    """Deferred-open modal offering checkboxes for the parameters, the settings of the group
    objects (a paste: their flags only) and the GA links of a paste or a duplicate.

    ``on_paste`` / ``on_duplicate`` receive (node_id, include_params, include_links,
    include_objects);
    ``why_no_links`` tells why a paste cannot take the links along ("": it can). The dialog is
    embedded per panel (imgui popup state is panel-local) but shared so every device tree renders an
    identical dialog. ``popup_key`` keeps the two panels' modals from colliding on the same title."""

    def __init__(
        self,
        popup_key: str,
        on_paste: Callable[[int, bool, bool, bool], None],
        on_duplicate: Callable[[int, bool, bool, bool], None],
        count_paste_targets: Callable[[int], int] = lambda _n: 1,
        why_no_links: Callable[[], str] = lambda: "",
    ) -> None:
        self._popup_id = f"{S.CONFIG_DIALOG_TITLE}##{popup_key}"
        self._on_paste = on_paste
        self._on_duplicate = on_duplicate
        self._count_paste_targets = count_paste_targets
        self._why_no_links = why_no_links
        self._mode: str | None = None  # "paste" | "duplicate"
        self._node_id: int | None = None
        self._label = ""
        self._include_params = True
        self._include_objects = True
        self._include_links = True
        self._open = False

    def open(self, node_id: int, label: str, mode: str) -> None:
        self._node_id = node_id
        self._label = label
        self._mode = mode
        self._include_params = True
        self._include_objects = True
        self._include_links = True
        self._open = True

    def cancel(self) -> None:
        """Ask nothing (more): the device it is about is gone."""
        self._close()
        self._open = False

    def render(self) -> None:
        # Open deferred at the panel's top-level scope: open_popup issued inside a context menu
        # never matches begin_popup_modal here (different id seed).
        if self._open:
            imgui.open_popup(self._popup_id)
            self._open = False
        if not begin_dialog(self._popup_id, width=420.0):
            return
        is_paste = self._mode == "paste"
        count = (
            self._count_paste_targets(self._node_id)
            if is_paste and self._node_id is not None
            else 1
        )
        if is_paste and count > 1:
            imgui.text_wrapped(S.CONFIG_PASTE_INTO_MULTI(count).format(count=count))
        else:
            header = S.CONFIG_PASTE_INTO if is_paste else S.CONFIG_DUPLICATE_OF
            imgui.text_wrapped(header.format(name=self._label))
        imgui.separator()
        _, self._include_params = checkbox(
            S.CONFIG_INCLUDE_PARAMS, self._include_params
        )
        _, self._include_objects = checkbox(
            S.CONFIG_INCLUDE_FLAGS if is_paste else S.CONFIG_INCLUDE_OBJECTS,
            self._include_objects,
        )
        no_links = self._why_no_links() if is_paste else ""
        if no_links:
            self._include_links = False
        imgui.begin_disabled(bool(no_links))
        _, self._include_links = checkbox(S.CONFIG_INCLUDE_LINKS, self._include_links)
        imgui.end_disabled()
        if no_links:
            imgui.text_wrapped(no_links)
        clicked = dialog_buttons(
            S.CONFIG_PASTE_BTN if is_paste else S.CONFIG_DUPLICATE_BTN,
            S.BTN_CANCEL,
            enabled=[
                self._include_params or self._include_objects or self._include_links,
                True,
            ],
        )
        if clicked == 0:
            if self._node_id is not None:
                handler = self._on_paste if is_paste else self._on_duplicate
                handler(
                    self._node_id,
                    self._include_params,
                    self._include_links,
                    self._include_objects,
                )
            self._close()
            imgui.close_current_popup()
        elif clicked == 1:
            self._close()
            imgui.close_current_popup()
        end_dialog()

    def _close(self) -> None:
        self._node_id = None
        self._mode = None
