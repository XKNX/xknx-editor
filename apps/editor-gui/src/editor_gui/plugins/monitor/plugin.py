"""Monitor plugin: Group Monitor, Bus Monitor, Bus Activity and the group objects' values."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from imgui_bundle import imgui

from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.ui import MonitorPanel
from editor_gui.widgets.menu_action import MenuAction
from xknxeditor.app.dpt_formats import shown_master_names
from xknxeditor.app.i18n import get_locale
from xknxeditor.app.plugins.base import PanelDefinition, PluginAPI
from xknxeditor.app.plugins.monitor import persistence
from xknxeditor.app.plugins.monitor.formatting import (
    DptFormat,
    ProjectIndex,
    build_index,
    master_formats,
)
from xknxeditor.app.plugins.monitor.frames import individual_address_text
from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService
from xknxeditor.app.regional import regional_format
from xknxeditor.app.settings_model import Setting


class MonitorPlugin:
    name = "monitor"

    def __init__(
        self,
        api: PluginAPI,
        service: MonitorService,
        project_log: persistence.ProjectLog,
    ) -> None:
        self._api = api
        self._service = service
        self._project_log = project_log
        self._index = ProjectIndex()
        # The project and the formats the index is of.
        self._index_of: tuple[object, ...] | None = None
        self._formats: tuple[int, dict[str, DptFormat]] = (0, {})
        self._panel = MonitorPanel(
            service=self._service,
            connection=api.connection,
            get_group_addresses=lambda: api.project.group_addresses,
            get_index=lambda: self._project_index(late=True),
            get_current_index=self._project_index,
            notify=api.tell_refused,
            on_select_device=self._select_device,
            saved_with_project=self._project_log.saved_with_project,
            get_session=lambda: api.project.download_generation,
        )

    @property
    def panel(self) -> MonitorPanel:
        """The Monitor panel, whose tabs the command palette opens."""
        return self._panel

    def menu_actions(self) -> list[MenuAction]:
        """Recording of the monitors that record the connection, for the command palette. The
        Bus Monitor is started in its tab, which asks before it takes the connection."""
        service = self._service
        actions: list[MenuAction] = []
        for kind, name in (
            (MonitorKind.GROUP, S.MONITOR_TAB_GROUP),
            (MonitorKind.ACTIVITY, S.MONITOR_TAB_ACTIVITY),
        ):
            recording = service.channels[kind].recording
            actions.append(
                MenuAction(
                    S.TOOL_STOP if recording else S.TOOL_START,
                    lambda k=kind, on=recording: (
                        service.stop(k) if on else service.start(k)
                    ),
                    section=name,
                )
            )
        return actions

    @property
    def service(self) -> MonitorService:
        """The live monitor service (shared with the embedded MCP server)."""
        return self._service

    @property
    def monitor_extended(self) -> bool:
        return self._panel.monitor_extended

    def set_monitor_extended(self, value: bool) -> None:
        self._panel.set_monitor_extended(value)

    def set_layout_toggler(self, toggle: Callable[[], None]) -> None:
        self._panel.set_layout_toggler(toggle)

    def toggle_monitor_extended(self) -> None:
        self._panel.toggle_monitor_extended()

    def _select_device(self, address: int) -> None:
        """Select the project device with individual address ``address``, if there is one."""
        device = self._api.project.find_device_by_address(
            individual_address_text(address)
        )
        if device is not None:
            self._api.project.selected_device = device

    def flush_current(self) -> None:
        self._project_log.flush_current()

    def settings(self, open_folder: Callable[[Any], None]) -> list[Setting]:
        """The Monitor page of the Settings window (also reached by MCP settings_get/set).
        ``open_folder`` opens a folder the web-aware way (the app's folder opener)."""

        def open_monitor_folder() -> None:
            folder = persistence.monitor_dir()
            folder.mkdir(parents=True, exist_ok=True)
            open_folder(folder)

        def max_telegrams(
            key: str,
            kind: MonitorKind,
            label: Callable[[], str],
            hint: Callable[[], str],
        ) -> Setting:
            """How many telegrams the monitor of ``kind`` keeps: 0 = unlimited, else at
            least 10."""

            def set_max(value: object) -> None:
                count = int(str(value))
                self._service.set_max_records(kind, 0 if count <= 0 else max(count, 10))

            return Setting(
                key,
                label,
                "int",
                get=lambda: self._service.max_records(kind),
                set=set_max,
                bounds=(0, 1_000_000),
                hint=hint,
            )

        return [
            max_telegrams(
                "max_telegrams",
                MonitorKind.GROUP,
                lambda: S.SETTING_MAX_TELEGRAMS,
                lambda: S.SETTING_MAX_TELEGRAMS_HINT,
            ),
            max_telegrams(
                "max_bus_telegrams",
                MonitorKind.BUS,
                lambda: S.SETTING_MAX_BUS_TELEGRAMS,
                lambda: S.SETTING_MAX_BUS_TELEGRAMS_HINT,
            ),
            max_telegrams(
                "max_activity_telegrams",
                MonitorKind.ACTIVITY,
                lambda: S.SETTING_MAX_ACTIVITY_TELEGRAMS,
                lambda: S.SETTING_MAX_ACTIVITY_TELEGRAMS_HINT,
            ),
            Setting(
                "persist_telegrams",
                lambda: S.SETTING_PERSIST,
                "bool",
                get=lambda: self._project_log.persist,
                set=lambda value: self._project_log.set_persist(bool(value)),
                hint=lambda: S.SETTING_PERSIST_HINT,
            ),
            Setting(
                "max_telegram_file_mb",
                lambda: S.SETTING_MAX_FILE_MB,
                "int",
                get=lambda: self._project_log.max_file_mb,
                set=lambda value: self._project_log.set_max_file_mb(int(value)),
                bounds=(0, 10_000),
                hint=lambda: S.SETTING_MAX_FILE_MB_HINT,
            ),
            Setting(
                "monitor_folder",
                lambda: S.SETTING_OPEN_FOLDER,
                "custom",
                render=lambda: self._render_open_folder(open_monitor_folder),
            ),
        ]

    @staticmethod
    def _render_open_folder(action: Callable[[], None]) -> None:
        if imgui.button(S.SETTING_OPEN_FOLDER):
            action()

    def _project_index(self, *, late: bool = False) -> ProjectIndex:
        """Names, DPTs and building structure of the open project, rebuilt when it changes;
        with ``late`` after an edit only once it is its turn (see ``LateViews``)."""
        project = self._api.project
        master = self._api.connection.master
        decimal = regional_format().decimal
        of = (
            getattr(project, "generation", None),
            str(project.path),
            project.is_open,
            id(master),
            decimal,
            get_locale(),
        )
        key = (project.revision, of)
        if self._index.revision == key or project.loading:
            return self._index
        if late and self._index_of == of and not self._api.late_view("monitor"):
            return self._index
        self._index_of = of
        if self._formats[0] != id(master):
            self._formats = (id(master), master_formats(master))
        style: Any = None
        devices: list[Any] = []
        spaces: list[Any] = []
        if project.is_open:
            try:
                style = project.group_address_style
            except Exception:
                style = None
            devices = [*project.devices, *project.unloaded_devices]
            spaces = list(project.get_space_tree())
        self._index = build_index(
            revision=key,
            group_addresses=project.group_addresses,
            devices=devices,
            spaces=spaces,
            ga_style=style,
            formats=self._formats[1],
            decimal=decimal,
            type_names=shown_master_names(master),
        )
        return self._index

    @property
    def panels(self) -> list[PanelDefinition]:
        return [
            PanelDefinition(
                name="monitor",
                label=S.PANEL_MONITOR,
                dock="BottomSpace",
                render=self._panel.render,
            )
        ]

    def on_load(self) -> None:
        pass

    def on_unload(self) -> None:
        self._project_log.close()
        self._service.stop_replay()
