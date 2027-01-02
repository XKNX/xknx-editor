"""The KNX IP Secure settings of a secure IP device in the Device panel."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.dpi import px
from editor_gui.widgets.finished_edit import finished_edit
from editor_gui.widgets.icon_button import ICON_COPY, copy_button, icon_button_width
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.app.device import Device

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import IpSecureSettings


class IpSecureSection:
    """``get`` has the settings of a device, None for one without. ``change`` stores a field of
    them and returns why it was refused, which ``warn`` shows. ``notify`` tells of a copy."""

    def __init__(
        self,
        get: Callable[[Device], IpSecureSettings | None],
        change: Callable[[Device, str, object], str | None],
        notify: Callable[[str], None] | None,
        warn: Callable[[str], None],
    ) -> None:
        self._get = get
        self._change = change
        self._notify = notify
        self._warn = warn
        # The device of the texts below.
        self._node_id: int | None = None
        # The text of each field.
        self._buffers: dict[str, str] = {}
        # Whether the passwords are shown.
        self._show = False

    def reset(self) -> None:
        """Nothing typed for a device goes on for the one with its id in another project."""
        self._node_id = None

    def render(self, device: Device, label_width: float) -> None:
        """The KNX IP Secure settings of a secure IP device: its commissioning password, its
        authentication code, whether its tunnels are secured and the password of each bus
        interface (with its user id), all editable. The passwords are hidden unless shown. The
        values start at ``label_width``."""
        settings = self._get(device)
        if settings is None:
            return
        if self._node_id != device.node_id:
            self._buffers = {}
            self._node_id = device.node_id
            self._show = False
        imgui.spacing()
        if not collapsing_header(S.CONFIGURE_IP_SECURE):
            return
        _, self._show = checkbox(S.CONFIGURE_IP_SECURE_SHOW, self._show)
        changed, secure = checkbox(
            S.CONFIGURE_IP_SECURE_TUNNELLING, settings.secure_tunnelling
        )
        if changed:
            self._edit(device, "secure_tunnelling", secure)
        for key, label, value in (
            (
                "commissioning_password",
                S.CONFIGURE_IP_SECURE_PASSWORD,
                settings.commissioning_password,
            ),
            (
                "authentication_code",
                S.CONFIGURE_IP_SECURE_AUTHENTICATION,
                settings.authentication_code,
            ),
        ):
            imgui.align_text_to_frame_padding()
            imgui.text_disabled(label)
            imgui.same_line(label_width)
            self._input(device, key, value, key)
        if not settings.interfaces:
            return
        imgui.spacing()
        flags = (
            imgui.TableFlags_.row_bg
            | imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.reorderable
        )
        if not begin_data_table("##ip_secure_interfaces", 3, flags):
            return
        imgui.table_setup_column(S.CONFIGURE_IP_SECURE_INTERFACE)
        imgui.table_setup_column(
            S.CONFIGURE_IP_SECURE_USER, imgui.TableColumnFlags_.width_fixed
        )
        imgui.table_setup_column(S.CONFIGURE_IP_SECURE_INTERFACE_PASSWORD)
        data_table_headers()
        for interface in settings.interfaces:
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            if interface.access == "Routing":
                imgui.text(S.CONFIGURE_IP_SECURE_ROUTING)
            else:
                imgui.text(
                    S.CONFIGURE_IP_SECURE_TUNNEL.format(
                        address=interface.address or "-"
                    )
                )
            imgui.table_next_column()
            imgui.text("-" if interface.user_id is None else str(interface.user_id))
            imgui.table_next_column()
            self._input(
                device,
                f"interface:{interface.ref_id}",
                interface.password,
                "interface_password",
                interface.ref_id,
            )
        imgui.end_table()

    def _input(
        self, device: Device, key: str, value: str, field: str, ref: str = ""
    ) -> None:
        """A KNX IP Secure password field (hidden unless shown) with a copy button; an edit is
        stored when the field is left."""
        button_w = icon_button_width(ICON_COPY) + imgui.get_style().item_spacing.x
        before = self._buffers.get(key, value)
        imgui.set_next_item_width(
            max(px(80), imgui.get_content_region_avail().x - button_w)
        )
        flags = (
            imgui.InputTextFlags_.none if self._show else imgui.InputTextFlags_.password
        )
        _, buffer = imgui.input_text(f"##ip_secure_{key}", before, flags)
        self._buffers[key] = buffer
        if finished_edit(before, buffer) and buffer != value:
            self._edit(device, field, (ref, buffer) if ref else buffer)
        if not imgui.is_item_active() and buffer != value:
            self._buffers[key] = value
        imgui.same_line()
        if (
            copy_button(f"ip_secure_{key}", value, S.CONFIGURE_IP_SECURE_COPY)
            and self._notify is not None
        ):
            self._notify(S.CONFIGURE_COPIED)

    def _edit(self, device: Device, field: str, value: object) -> None:
        error = self._change(device, field, value)
        if error:
            self._warn(error)
