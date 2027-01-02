"""The GUI part of an integration."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from editor_gui.widgets.menu_action import MenuAction, render_menu_actions

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import (
        BusInterfaceInfo,
        SuggestedGroupAddresses,
    )
    from xknxeditor.app.settings_model import SettingsPage


class IntegrationPlugin:
    """Every part is optional. A menu (a label) has the actions the palette offers too."""

    # Unique among the integrations (keys the tabs it adds).
    name: str
    # False: the menu's actions are offered in the palette only, not in the menu bar.
    in_menu_bar = True
    open_settings: Callable[[str], None] | None = None

    @property
    def menu_label(self) -> str | None:
        return None

    def menu_actions(self) -> list[MenuAction]:
        return []

    def render_menu(self) -> None:
        render_menu_actions(self.menu_actions())

    def render_window(self) -> None:
        pass

    def render_status(self, part: Callable[..., Any]) -> None:
        pass

    def settings_page(self) -> SettingsPage | None:
        return None

    def render_group_address(self, raw: int) -> None:
        pass

    def device_tab(self, device: Device) -> str | None:
        """The label of the integration's tab in the device editor, None for no tab."""
        return None

    def device_tab_notice(self, device: Device) -> str | None:
        return None

    def render_device_tab(self, device: Device) -> None:
        pass

    def addresses_for_tunnel(
        self, interface: BusInterfaceInfo
    ) -> SuggestedGroupAddresses | None:
        return None
