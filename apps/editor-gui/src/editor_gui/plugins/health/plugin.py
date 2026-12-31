"""Health plugin: a docked panel listing actionable commissioning checks for the open project."""

from editor_gui.plugins.health.ui import HealthPanel
from xknxeditor.app.plugins.base import PanelDefinition, PluginAPI
from xknxeditor.app.plugins.health.messages import S
from xknxeditor.app.plugins.health.service import CHECK_NO_VALUE_SOURCE, HealthService


class HealthPlugin:
    name = "health"

    def __init__(self, api: PluginAPI, service: HealthService | None = None) -> None:
        self._api = api
        self._service = service if service is not None else HealthService(api.project)
        self._service.may_follow = lambda: api.late_view("health")
        self._panel = HealthPanel(
            service=self._service,
            on_navigate=self._navigate,
            on_navigate_ga=self._navigate_ga,
            on_navigate_without_link=self._navigate_without_link,
            on_navigate_segment=api.project.show_segment,
            is_open=lambda: api.project.is_open,
            on_mark_written=self._mark_written,
            get_session=lambda: api.project.download_generation,
        )
        self._panels = [
            PanelDefinition(
                name="health",
                label=S.PANEL_HEALTH,
                dock="RightSpace",
                render=self._panel.render,
            ),
        ]

    def _navigate(self, node_id: int) -> None:
        self._api.open_device(node_id)

    def _navigate_without_link(self, node_id: int) -> None:
        """Show the device's group objects without a link."""
        if not self._api.project.request_objects_without_link(node_id):
            self._api.open_device(node_id)

    def _navigate_ga(self, ga_id: int) -> None:
        """Select the group address in the Group Addresses tab and bring that to the front: a tab
        behind another one is not drawn, so the selection alone would not show."""
        project = self._api.project
        if any(ga.id == ga_id for ga in project.group_addresses):
            project.request_group_address(ga_id)
            project.focus_group_addresses()

    def _mark_written(self, ga_ids: list[int]) -> None:
        """Mark the group addresses as written by another program, in one undo step."""
        project = self._api.project
        # The list can be a few frames behind an edit, and an id can be another address's by now.
        without_source = {
            f.ga_id
            for f in self._service.findings()
            if f.check == CHECK_NO_VALUE_SOURCE
        }
        with project.one_undo_step():
            for ga_id in filter(without_source.__contains__, ga_ids):
                project.set_group_address_written_by_another_program(ga_id, True)

    @property
    def service(self) -> HealthService:
        return self._service

    @property
    def panels(self) -> list[PanelDefinition]:
        return self._panels

    def on_load(self) -> None:
        pass

    def on_unload(self) -> None:
        pass
