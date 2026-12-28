"""Cockpit plugin: a site-wide commissioning overview docked in the main area."""

from editor_gui.plugins.cockpit.messages import S
from editor_gui.plugins.cockpit.service import CockpitService
from editor_gui.plugins.cockpit.ui import CockpitPanel
from xknxeditor.app.plugins.base import PanelDefinition, PluginAPI


class CockpitPlugin:
    name = "cockpit"

    def __init__(self, api: PluginAPI) -> None:
        self._api = api
        self._service = CockpitService(api.project)
        self._service.may_follow = lambda: api.late_view("cockpit")
        self._panel = CockpitPanel(
            service=self._service,
            on_select=self._select,
            is_open=lambda: api.project.is_open,
            on_show_space=self._show_space,
        )
        self._panels = [
            PanelDefinition(
                name="cockpit",
                label=S.PANEL_COCKPIT,
                dock="MainDockSpace",
                render=self._panel.render,
            ),
        ]

    def _select(self, node_id: int) -> None:
        self._api.open_device(node_id)

    def _show_space(self, space_id: int) -> None:
        project = self._api.project
        # It may be gone since the rows were made.
        if project.find_space(space_id) is not None:
            project.request_building_element("space", space_id)
            project.focus_buildings()

    @property
    def panels(self) -> list[PanelDefinition]:
        return self._panels

    def on_load(self) -> None:
        pass

    def on_unload(self) -> None:
        pass
