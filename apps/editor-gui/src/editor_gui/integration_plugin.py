"""The GUI part of an integration."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from editor_gui.widgets.menu_action import MenuAction, render_menu_actions

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import (
        BusInterfaceInfo,
        SuggestedGroupAddresses,
    )
    from xknxeditor.app.settings_model import SettingsPage


class IntegrationPlugin:
    """Only the menu label and actions are required. The palette uses the same actions."""

    open_settings: Callable[[str], None] | None = None

    @property
    def menu_label(self) -> str:
        raise NotImplementedError

    def menu_actions(self) -> list[MenuAction]:
        raise NotImplementedError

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

    def addresses_for_tunnel(
        self, interface: BusInterfaceInfo
    ) -> SuggestedGroupAddresses | None:
        return None
