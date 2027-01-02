"""Firmware readout shared by desktop and browser clients."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.app.local_time import stamp_text
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState
from xknxeditor.vendor.mdt.firmware import MAX_ARCHIVE_SIZE

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.program_queue import QueueItem
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.app.programming_mdt import FirmwareReadTarget


@dataclass
class _Read:
    """A read started here, for the device as it was then, and once it has ended the message
    to show with the device and the readout that message is about."""

    item: QueueItem
    target: FirmwareReadTarget
    message: str | None = None
    about: tuple[FirmwareReadTarget, str | None] | None = None

    @property
    def pending(self) -> bool:
        return self.item.ended is not None and not self.item.ended.done()


def _shown_state(
    project: ProjectService, node_id: int
) -> tuple[FirmwareReadTarget, str | None] | None:
    """The device as it is now and when it was read last; None once it is deleted."""
    try:
        target = project.prepare_mdt_firmware_read(node_id)
        return target, project.mdt_firmware(node_id)["read_at"]
    except ValueError:
        return None


class MdtFirmwarePanel:
    def __init__(self, queue: Callable[..., Any]) -> None:
        self._queue = queue
        self._generation = -1
        self._operations: dict[int, _Read] = {}
        self._files = file_dialogs.Asked()
        self._error = ""

    def _poll(self, project: ProjectService) -> None:
        if self._generation != project.generation:
            self._operations.clear()
            self._error = ""
            self._generation = project.generation
        self._files.poll()

    def _import_catalog(
        self, project: ProjectService, asked_for: tuple[int, int], path: Path
    ) -> None:
        """Import the firmware catalog chosen, unless the project changed since it was
        ``asked_for``."""
        try:
            if asked_for != (project.generation, project.revision):
                raise ValueError(S.MDT_IMPORT_STALE)
            with path.open("rb") as stream:
                data = stream.read(MAX_ARCHIVE_SIZE + 1)
            project.import_mdt_firmware_catalog(data, path.name)
            self._error = ""
        except (OSError, ValueError) as exc:
            self._error = str(exc)

    def render(
        self, device: Device, project: ProjectService, *, default_open: bool
    ) -> None:
        self._poll(project)
        if not project.has_mdt_firmware(device):
            return
        imgui.push_id(f"mdt_firmware_{project.generation}_{device.node_id}")
        try:
            if collapsing_header(
                S.CONFIGURE_FIRMWARE + "###mdt_firmware",
                imgui.TreeNodeFlags_.default_open if default_open else 0,
            ):
                self._render(device, project)
        finally:
            imgui.pop_id()

    def _start(self, device: Device, project: ProjectService) -> None:
        state = _shown_state(project, device.node_id)
        item = self._queue(device.node_id, "mdt_firmware")
        if state is None or item is None:
            return
        target = state[0]
        read = self._operations[device.node_id] = _Read(item, target)

        def ended(_: object) -> None:
            # On the main thread, as the queue ends its operations.
            read.about = _shown_state(project, target.node_id)
            changed = read.about is None or read.about[0] != target
            read.message = (
                M.DEVICE_CHANGED
                if changed and item.state is OperationState.FAILED
                else item.message
            )

        if item.ended is not None:
            item.ended.add_done_callback(ended)

    def _message(self, node_id: int, project: ProjectService) -> str | None:
        """How the last read started here ended, as long as it is about the device as shown:
        not after its address changed, and not beside a version read since."""
        read = self._operations.get(node_id)
        if read is None or read.pending:
            return None
        if read.about is None or read.about != _shown_state(project, node_id):
            del self._operations[node_id]
            return None
        return read.message

    def _render(self, device: Device, project: ProjectService) -> None:
        read = self._operations.get(device.node_id)
        pending = read is not None and read.pending
        imgui.begin_disabled(pending or not device.individual_address)
        if imgui.button(M.MDT_FIRMWARE_READ):
            self._start(device, project)
        imgui.end_disabled()
        same_line_if_fits(button_width(M.MDT_FIRMWARE_IMPORT))
        imgui.begin_disabled(self._files.waiting())
        if imgui.button(M.MDT_FIRMWARE_IMPORT):
            state = (project.generation, project.revision)
            self._files.ask(
                file_dialogs.open_file(
                    title=M.MDT_FIRMWARE_IMPORT,
                    filters=[S.CONFIGURE_FIRMWARE, "*.etsapp *.zip"],
                ),
                lambda files: self._import_catalog(project, state, Path(files[0])),
            )
        imgui.end_disabled()
        if message := self._message(device.node_id, project):
            imgui.text_wrapped(message)
        try:
            view = project.mdt_firmware(device.node_id)
            if view["other_product"]:
                imgui.push_style_color(imgui.Col_.text, status_color("warning"))
                imgui.text_wrapped(
                    S.MDT_FIRMWARE_OTHER_PRODUCT.format(
                        reported=view["reported_product"], product=view["product"]
                    )
                )
                imgui.pop_style_color()
            for label, value in (
                (S.CONFIGURE_ORDER_NUMBER, view["product"]),
                (S.MDT_FIRMWARE_INSTALLED, view["installed_version"]),
                (
                    S.MDT_FIRMWARE_COMPATIBLE,
                    view["latest_compatible_version"] or S.MDT_FIRMWARE_UNDETERMINED,
                ),
                (S.MDT_FIRMWARE_READ_AT, stamp_text(view["read_at"])),
            ):
                imgui.text_wrapped(f"{label}: {value or '-'}")
            imgui.text_wrapped(
                S.MDT_FIRMWARE_STATUS[view["compatibility_status"]].format(
                    installed=view["installed_version"],
                    catalog=view["latest_compatible_version"],
                )
            )
            self._render_info(view)
            imgui.text_wrapped(
                S.MDT_FIRMWARE_CATALOG.format(
                    source=view["catalog_source"],
                    date=stamp_text(view["catalog_latest_modified"]),
                )
            )
            if view["catalog_error"]:
                imgui.text_wrapped(view["catalog_error"])
            if view["identity_error"]:
                imgui.text_wrapped(view["identity_error"])
        except ValueError as exc:
            imgui.text_wrapped(str(exc))
        imgui.text_wrapped(S.MDT_FIRMWARE_HELP)
        if self._error:
            imgui.text_wrapped(self._error)

    @staticmethod
    def _render_info(view: dict[str, Any]) -> None:
        labels = S.MDT_FIRMWARE_FIELDS
        for label, value in (
            (labels["hardware_key"], view["hardware_key"]),
            (M.DEVICE_INFO_HARDWARE, view["hardware_type_hex"]),
        ):
            imgui.text_wrapped(f"{label}: {value or S.MDT_FIRMWARE_UNDETERMINED}")
        bootloader = view["bootloader"]
        if bootloader is not None:
            imgui.text_wrapped(
                f"{labels['version_code']}: 0x{bootloader['version_code']:04X}"
            )
            imgui.text_wrapped(
                f"{labels['max_telegram_length']}: {bootloader['max_telegram_length']}"
            )
        for release in view["compatible_releases"]:
            if release["version"] == view["latest_compatible_version"]:
                imgui.text_wrapped(f"{labels['filename']}: {release['filename']}")
                imgui.text_wrapped(
                    f"{labels['modified']}: {stamp_text(release['modified'])}"
                )
        if not view["read_at"] or not collapsing_header(
            S.PLUGIN_PARAMS_COL_DETAILS + "###firmware_details"
        ):
            return
        if bootloader is not None:
            for field in ("crc_type_code", "encryption_type_code"):
                imgui.text_wrapped(f"{labels[field]}: 0x{bootloader[field]:02X}")
            imgui.text_wrapped(S.MDT_FIRMWARE_CODES_HELP)
        for label, value in (
            (S.READOUT_ORDER, view["order_info_hex"]),
            (labels["version_property_hex"], view["version_property_hex"]),
            (labels["bsl_info_hex"], view["bsl_info_hex"]),
        ):
            if value is not None:
                imgui.text_wrapped(f"{label}: {value}")
