"""Approval, editing and review of one manufacturer app."""

from __future__ import annotations

import logging
from pathlib import Path
from queue import SimpleQueue
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui import file_dialogs, web
from editor_gui.integration_plugin import IntegrationPlugin
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.menu_action import MenuAction
from editor_gui.widgets.spinner import loading
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.app import running_tasks
from xknxeditor.app.integrations import find_integration
from xknxeditor.config_app_host.cache import Refused
from xknxeditor.config_app_host.service import ConfigAppService, Package

from .strings import S

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.runtime import Runtime

    from .view import StageView

logger = logging.getLogger(__name__)


class ConfigAppPlugin(IntegrationPlugin):
    name = ConfigAppService.name
    in_menu_bar = False

    def __init__(self, service: ConfigAppService) -> None:
        self.service = service
        self._view: StageView | None = None
        self._dialog: file_dialogs.OpenFileDialog | None = None
        self._asking: Package | None = None
        self._target: tuple[int, int, str] | None = None
        # None for an app added, else why it was not.
        self._added: SimpleQueue[str | None] = SimpleQueue()
        # Why the last action in the tab failed.
        self._error: str | None = None

    @classmethod
    def attach(cls, runtime: Runtime) -> ConfigAppPlugin:
        service = find_integration(runtime.integrations, ConfigAppService)
        if not service:
            raise RuntimeError("Integration unavailable")
        return cls(service)

    @property
    def menu_label(self) -> str:
        return S.TAB

    def menu_actions(self) -> list[MenuAction]:
        return [MenuAction(S.ADD, self._choose)]

    def _choose(self) -> None:
        self._dialog = file_dialogs.open_file(S.ADD, "", [S.TAB, "*.etsapp"])

    def render_window(self) -> None:
        session = self.service.current
        if self._view and (
            session is None or self._view.session is not session or not session.running
        ):
            self._view.close()
            self._view = None
        if session and session.running and session.control.stage and web.active_hub:
            if not self._view:
                from .view import StageView

                self._view = StageView(session, web.active_hub)
            self._view.poll()
        if self._dialog and self._dialog.ready(0):
            chosen = self._dialog.result()
            self._dialog = None
            if chosen:

                def add() -> None:
                    try:
                        self.service.cache.add(Path(chosen[0]))
                        self._added.put(None)
                    except Refused as error:
                        logger.warning("The selected file is no device app: %s", error)
                        self._added.put(S.refused(error))
                    except (OSError, ValueError) as error:
                        logger.exception("Could not cache the selected app")
                        self._added.put(S.refused(error))
                    self.service.api.project.wake_ui()

                running_tasks.start(S.ADD, add, name="add-app")
        while not self._added.empty():
            refused = self._added.get()
            tell = self.service.api.warn if refused else self.service.api.notify
            if tell:
                tell(refused or S.ADDED)

    def device_tab(self, device: Device) -> str | None:
        return S.TAB if self.service.eligible(device) else None

    def device_tab_notice(self, device: Device) -> str | None:
        from editor_gui.plugins.project.strings import S as project_strings

        if self.service.current or not self.service.assigned(device):
            return None
        return project_strings.APP_TAB.format(tab=S.TAB)

    def render_device_tab(self, device: Device) -> None:
        try:
            self._render(device)
        except (ValueError, OSError, RuntimeError) as error:
            detail = str(error) or repr(error)
            if detail != self._error:
                logger.exception("ETSApp tab failed")
            self._error = detail
        if self._error:
            imgui.text_wrapped(S.FAILED)
            imgui.text_wrapped(self._error)

    def _render(self, device: Device) -> None:
        if not device.app:
            return
        service = self.service
        project = service.api.project
        target = project.generation, device.node_id, device.app.id
        if target != self._target:
            self._asking = None
            self._error = None
            self._target = target
        session = service.current
        if (
            self._view
            and session is not None
            and session is self._view.session
            and session.node == device.node_id
            and session.status in ("starting", "open")
        ):
            self._view.draw()
            return
        if tab := project.manufacturer_tool(device).tab:
            from editor_gui.plugins.project.ui.configure import tool_tab_label

            imgui.text_wrapped(S.NATIVE.format(tab=tool_tab_label(tab)))
        imgui.text_wrapped(S.WARNING)
        if session is not None:
            report = service.status(session.run_id)
            imgui.text_unformatted(session.package.app.name)
            if session.node != device.node_id:
                other = project.find_device_by_node_id(session.node)
                if other:
                    imgui.text_unformatted(
                        other.individual_address or other.display_name
                    )
                if not session.control.stage or report["status"] != "open":
                    self._status(report["status"], report["running"])
                if (other is None or not service.eligible(other)) and imgui.button(
                    S.CANCEL if report["running"] else S.DISCARD
                ):
                    service.discard(session.run_id)
                return
            status = report["status"]
            if session.control.stage and status == "open":
                status = "starting"
            self._status(status, report["running"])
            if report["running"]:
                if imgui.button(S.CANCEL):
                    service.discard(session.run_id)
                return
            for kind, entries in report["changes"].items():
                if collapsing_header(f"{S.CATEGORIES[kind]} ({len(entries)})"):
                    for entry in entries:
                        imgui.text_unformatted(entry)
            if report["outside"]:
                imgui.text_wrapped(S.OUTSIDE)
                for path in report["outside"]:
                    if path.startswith("DeviceInstance/"):
                        imgui.text_unformatted(
                            f"{S.CATEGORIES['Device']}  {path.split('/', 1)[1]}"
                        )
                    else:
                        imgui.text_unformatted(path)
            if report["blocks"]:
                imgui.text_wrapped(S.STATUS["blocked"])
                for reason in report["blocks"]:
                    imgui.text_wrapped(S.reason(reason))
            if status == "error":
                imgui.text_wrapped(S.FAILED)
            if report["error"]:
                imgui.text_wrapped(report["error"])
            imgui.begin_disabled(not report["can_apply"])
            apply = imgui.button(S.APPLY)
            imgui.end_disabled()
            same_line_if_fits(button_width(S.DISCARD))
            if imgui.button(S.DISCARD):
                self._error = None
                service.discard(session.run_id)
            elif apply:
                service.apply(session.run_id)
            return
        if imgui.button(S.ADD):
            self._error = None
            self._choose()
        package = service.assigned(device)
        if not package:
            return
        self._details(package)
        popup = S.TAB + "###approve_app"
        if imgui.button(S.OPEN):
            self._error = None
            if package.approved:
                service.start(device, package.sha256)
            else:
                self._asking = package
                imgui.open_popup(popup)
        if self._asking and begin_dialog(popup, width=QUESTION_WIDTH * 1.5):
            asked = self._asking
            imgui.text_wrapped(S.WARNING)
            self._details(asked)
            clicked = dialog_buttons(S.TRUST, S.CANCEL)
            if clicked is not None:
                imgui.close_current_popup()
                self._asking = None
            end_dialog()
            if clicked == 0:
                service.approve(asked)
                service.start(device, asked.sha256)

    @staticmethod
    def _status(status: str, running: bool) -> None:
        if running and status != "open":
            loading("##config_app_loading", S.STATUS[status])
        else:
            imgui.text_wrapped(S.STATUS[status])

    @staticmethod
    def _details(package: Package) -> None:
        app = package.app
        imgui.text_unformatted(
            f"{app.name}    {app.manufacturer}    {app.version or S.NO_VERSION}    {app.app_id}"
        )
        imgui.text_unformatted(
            f"{S.CACHED if package.source else S.EMBEDDED}    {app.filename}"
        )
        imgui.text_unformatted("SHA-256")
        imgui.text_unformatted(package.sha256[:32])
        imgui.text_unformatted(package.sha256[32:])
