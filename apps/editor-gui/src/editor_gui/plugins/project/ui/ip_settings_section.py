"""The IP settings of an IP device (its hardware is IP-enabled) in the Device panel."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.refused_edit import refused
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import radio_button
from editor_gui.widgets.dpi import px
from editor_gui.widgets.finished_edit import finished_edit
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.proj.core.ip_settings import (
    ASSIGN_AUTO,
    ASSIGN_FIXED,
    NO_ADDRESS,
    NONE_ADDRESS,
    known_address,
)

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import IpSettings


class IpSettingsSection:
    """``get`` has the settings of a device by its node id, None for one without. ``change``
    stores the assignment or an address by its keyword and returns why it was refused."""

    def __init__(
        self,
        get: Callable[[int], IpSettings | None],
        change: Callable[..., str | None],
    ) -> None:
        self._get = get
        self._change = change
        # The device of the texts below.
        self._node_id: int | None = None
        # The text of each field.
        self._buffers: dict[str, str] = {}
        # The field, the message, and the text that was refused.
        self._error: tuple[str, str, str] | None = None

    def reset(self) -> None:
        """Nothing typed for a device goes on for the one with its id in another project."""
        self._node_id = None

    def render(self, device: Device, label_width: float) -> None:
        """The values start at ``label_width``. When the application leaves the settings to the
        tool: whether the device obtains its address automatically or uses a static one, and its
        MAC address. Then the address it was assigned (automatically, or when the
        application sets its IP configuration itself) or the static address, subnet mask and
        default gateway, and on an IP medium the routing multicast address. An address is stored
        when its field is left; one that cannot be read keeps its text and shows why."""
        settings = self._get(device.node_id)
        if settings is None:
            return
        if self._node_id != device.node_id:
            self._buffers = {}
            self._error = None
            self._node_id = device.node_id
        imgui.spacing()
        if not collapsing_header(M.CONFIGURE_IP_CONFIG):
            return
        fixed = settings.tool_managed and settings.assign == ASSIGN_FIXED
        if settings.tool_managed:
            if radio_button(S.CONFIGURE_IP_AUTOMATIC, not fixed) and fixed:
                self._edit(device, "assign", ASSIGN_AUTO)
            if radio_button(S.CONFIGURE_IP_STATIC, fixed) and not fixed:
                self._edit(device, "assign", ASSIGN_FIXED)
        if fixed:
            for label, field, value in (
                (M.CONFIGURE_IP_ADDRESS, "ip_address", settings.ip_address),
                (S.CONFIGURE_IP_SUBNET, "subnet_mask", settings.subnet_mask),
                (S.CONFIGURE_IP_GATEWAY, "default_gateway", settings.default_gateway),
            ):
                self._input(device, label, label_width, field, value or NONE_ADDRESS)
        else:
            self._input(
                device,
                S.CONFIGURE_IP_ASSIGNED,
                label_width,
                "assigned",
                known_address(settings.ip_address) or "",
            )
        if settings.tool_managed:
            self._read_only(
                S.CONFIGURE_IP_MAC,
                label_width,
                settings.mac_address or S.CONFIGURE_IP_UNKNOWN,
            )
        if settings.multicast_address:
            self._read_only(
                S.MULTICAST_ADDRESS, label_width, settings.multicast_address
            )

    def _input(
        self, device: Device, label: str, label_width: float, field: str, value: str
    ) -> None:
        """An address of the IP settings with its label; stored when the field is left. An
        empty assigned address stores none."""
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(label)
        imgui.same_line(label_width)
        before = self._buffers.get(field, value)
        imgui.set_next_item_width(min(px(220), imgui.get_content_region_avail().x))
        _, buffer = imgui.input_text_with_hint(
            f"##ip_{field}",
            S.CONFIGURE_IP_UNKNOWN if field == "assigned" else "",
            before,
        )
        self._buffers[field] = buffer
        left = finished_edit(before, buffer)
        if left and self._error is not None and self._error[0] == field:
            self._error = None
        if left and buffer != value:
            if field != "assigned":
                self._edit(device, field, buffer, buffer)
            elif buffer.strip() or value:
                self._edit(device, field, buffer.strip() or NO_ADDRESS, buffer)
        rejected = self._error is not None and self._error[0] == field
        if not imgui.is_item_active() and buffer != value and not rejected:
            self._buffers[field] = value
        if rejected and self._error is not None:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            _, message, text = self._error
            # Told on as long as the refused text is in the field, not once it is corrected.
            imgui.text_wrapped(refused(message) if buffer == text else message)
            imgui.pop_style_color()

    def _read_only(self, label: str, label_width: float, value: str) -> None:
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(label)
        imgui.same_line(label_width)
        imgui.begin_disabled()
        imgui.set_next_item_width(min(px(220), imgui.get_content_region_avail().x))
        imgui.input_text(f"##ip_{label}", value, imgui.InputTextFlags_.read_only)
        imgui.end_disabled()

    def _edit(self, device: Device, field: str, value: str, text: str = "") -> None:
        """Store one change of the IP settings; a rejected address keeps its field's ``text``."""
        keyword = "ip_address" if field == "assigned" else field
        error = self._change(device.node_id, **{keyword: value})
        self._error = (field, error, text) if error else None
