"""Dialogs "Deactivate Secure Commissioning" and "Deactivate Secure Tunneling": what a device
commissioned in the clear, or one whose tunnels are not secured, loses."""

from __future__ import annotations

from collections.abc import Callable

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.widgets.dialog import begin_dialog, dialog_buttons, end_dialog


class SecureCommissioningDialog:
    """Confirms deactivating a device's secure commissioning. It lists the group addresses that
    then communicate in the clear, those the device's group objects are removed from (they are
    secured and only take devices commissioned securely) and those removed from its tunnels. With
    ``open(tunnelling=True)`` it confirms that the tunnels are no longer secured."""

    def __init__(self) -> None:
        self._device_label = ""
        self._unsecured: list[str] = []
        self._removed: list[str] = []
        self._assignments: list[str] = []
        self._tunnelling = False
        self._confirm: Callable[[], None] | None = None
        self._open_requested = False

    def open(
        self,
        device_label: str,
        unsecured: list[str],
        removed: list[str],
        confirm: Callable[[], None],
        assignments: list[str] | None = None,
        *,
        tunnelling: bool = False,
    ) -> None:
        self._device_label = device_label
        self._unsecured = unsecured
        self._removed = removed
        self._assignments = assignments or []
        self._tunnelling = tunnelling
        self._confirm = confirm
        self._open_requested = True

    def cancel(self) -> None:
        """Forget the question: another project is open."""
        self._confirm = None
        self._open_requested = False

    def render(self) -> None:
        title = (
            S.SECURE_TUNNELLING_OFF_TITLE
            if self._tunnelling
            else S.SECURE_COMMISSIONING_OFF_TITLE
        )
        popup = f"{title}###secure_commissioning_off"
        if self._open_requested:
            self._open_requested = False
            imgui.open_popup(popup)
        if not begin_dialog(popup, width=520.0):
            return
        if self._confirm is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text(self._device_label)
        imgui.spacing()
        for heading, names in (
            (S.SECURE_COMMISSIONING_OFF_UNSECURED, self._unsecured),
            (S.SECURE_COMMISSIONING_OFF_REMOVED, self._removed),
            (S.SECURE_COMMISSIONING_OFF_ASSIGNMENTS, self._assignments),
        ):
            if not names:
                continue
            imgui.text_wrapped(heading)
            for name in names:
                imgui.bullet_text(name)
            imgui.spacing()
        clicked = dialog_buttons(S.SECURE_COMMISSIONING_OFF_CONFIRM, S.BTN_CANCEL)
        if clicked == 0:
            confirm, self._confirm = self._confirm, None
            imgui.close_current_popup()
            if confirm is not None:
                confirm()
        elif clicked == 1:
            self._confirm = None
            imgui.close_current_popup()
        end_dialog()
