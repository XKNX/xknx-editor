from __future__ import annotations

from editor_gui.plugins.project.ui.spaces import SpacesPanel
from xknxeditor.app.plugins.project.service import ProjectService


def _panel(project: ProjectService, notes: list[str]) -> SpacesPanel:
    return SpacesPanel(
        get_buildings_view=project.buildings_view,
        on_select_device_id=lambda _n: None,
        on_create_function=project.create_function,
        on_create_space=project.create_space,
        get_selected_space_id=lambda: project.selected_space_id,
        on_move_space=project.move_space,
        on_remove_space=project.remove_space,
        on_set_device_space=project.set_device_space,
        on_assign_devices=project.assign_devices_to_space,
        on_create_trade=project.create_trade,
        on_move_trade=project.move_trade,
        on_remove_trade=project.remove_trade,
        on_add_trade_device=project.add_trade_device,
        on_remove_trade_device=project.remove_trade_device,
        get_space_devices=project.get_space_devices,
        notify=notes.append,
    )
