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
            on_select_devices=self._select_devices,
            get_selected=self._selected,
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
        # Alone, also when it is the one shown of several selected.
        self._select_devices(node_id, [node_id])
        self._api.open_device(node_id)

    def _select_devices(self, primary: int, node_ids: list[int]) -> None:
        """Select the devices, ``primary`` being the one the editor shows, without opening it.
        Those gone since the rows were made, and those without product data, are left out."""
        project = self._api.project
        known = {device.node_id for device in project.devices}
        if found := [node_id for node_id in node_ids if node_id in known]:
            project.set_multi_selection(primary, found)
        elif not node_ids:
            project.set_multi_selection(None, [])

    def _selected(self) -> tuple[int | None, frozenset[int]]:
        """The device shown and all selected ones: none while an area, a line or a segment is
        selected, as in the Topology tree."""
        project = self._api.project
        if project.selected_topology is not None:
            return None, frozenset()
        shown = project.selected_device
        return (
            shown.node_id if shown is not None else None,
            frozenset(project.selected_node_ids),
        )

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
