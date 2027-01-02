"""Keyring / KNX Secure plugin: import and browse a ``.knxkeys`` keyring.

KNX Secure is used only occasionally, so it is not a docked tab: it lives as a menu-bar entry
that opens a separate window on demand (the window carries the import + the interface/GA/device
tables)."""

from pathlib import Path

from imgui_bundle import imgui

from editor_gui.plugins.keyring.strings import S
from editor_gui.plugins.keyring.ui import KeyringPanel
from editor_gui.strings import S as APP_S
from editor_gui.widgets.dialog import begin_tool_window
from editor_gui.widgets.menu_action import MenuAction, render_menu_actions
from xknxeditor.app.plugins.base import Logger, PanelDefinition, PluginAPI
from xknxeditor.app.plugins.keyring.service import KeyringService


class KeyringPlugin:
    name = "keyring"

    def __init__(self, api: PluginAPI, service: KeyringService | None = None) -> None:
        self._api = api
        self._log = Logger(api.log, "keyring")
        if service is None:
            service = KeyringService()
            service.set_logger(self._log)
        self._service = service
        self._panel = KeyringPanel(
            service=self._service,
            get_group_addresses=lambda: api.project.group_addresses,
            get_style=lambda: api.project.group_address_style,
            export_project=self._export_project,
            get_session=lambda: api.project.download_generation,
            refuse_export=self._refuse_export,
        )
        self._window_open = False
        self._was_loaded = False

    @property
    def service(self) -> KeyringService:
        """The live keyring service (shared with the embedded MCP server)."""
        return self._service

    @property
    def panels(self) -> list[PanelDefinition]:
        return []  # not a docked tab — opened from the menu into its own window

    @property
    def menu_label(self) -> str:
        return S.MENU_KEYRING

    def _export_project(self, path: Path, password: str, session: int) -> bool:
        """Write the key material of the project of ``session`` to ``path``; False when it is not
        open any more."""
        project = self._api.project
        with project.io_lock:
            if project.download_generation != session:
                return False
            exported = project.export_keyring(path, password)
        if exported.without_address:
            self._api.tell_refused(
                S.KEYRING_WITHOUT_ADDRESS.format(
                    devices=", ".join(exported.without_address)
                )
            )
        if exported.without_tunnels:
            self._api.tell_refused(
                S.KEYRING_WITHOUT_TUNNELS.format(
                    devices=", ".join(exported.without_tunnels)
                )
            )
        return True

    def _refuse_export(self, path: str) -> None:
        text = APP_S.EXPORT_OTHER_PROJECT.format(path=path)
        self._log.warning(
            "export refused: another project is open", path=path, told=text
        )
        self._api.tell_refused(text)

    def render_menu(self) -> None:
        """The KNX Secure menu's content (the app draws the menu itself, see ``menu_label``)."""
        if (
            self._panel.has_keyring()
            and imgui.menu_item(S.MENU_SHOW_WINDOW, "", self._window_open)[0]
        ):
            self._window_open = not self._window_open
        render_menu_actions(self._keyring_actions())
        if self._project_has_keys():
            imgui.separator()
            render_menu_actions([self._export_project_action()])

    def menu_actions(self) -> list[MenuAction]:
        """The items of the menu, for the command palette."""
        actions = self._keyring_actions()
        if self._panel.has_keyring():
            actions.insert(0, MenuAction(S.MENU_SHOW_WINDOW, self._show_window))
        if self._project_has_keys():
            actions.append(self._export_project_action())
        return actions

    def _keyring_actions(self) -> list[MenuAction]:
        if not self._panel.has_keyring():
            # A file dialog; no window.
            return [MenuAction(S.KEYRING_IMPORT, self._panel.begin_import)]
        return [
            # A save dialog and the password.
            MenuAction(S.KEYRING_EXPORT, self._panel.begin_export),
            MenuAction(S.KEYRING_CLOSE, self._close_keyring),
        ]

    def _show_window(self) -> None:
        self._window_open = True

    def _close_keyring(self) -> None:
        self._service.clear()
        self._window_open = False

    def _project_has_keys(self) -> bool:
        """Whether the open project has key material of its own, for other tools (e.g. secure
        tunnels)."""
        return self._api.project.is_open and self._api.project.project_needs_password()

    def _export_project_action(self) -> MenuAction:
        def export() -> None:
            info = self._api.project.get_project_metadata()
            self._panel.begin_project_export(
                (info.name if info is not None else "") or "project"
            )

        return MenuAction(S.KEYRING_EXPORT_PROJECT, export)

    def render_window(self) -> None:
        """Import/export prompts (small modals) + the content window; called from the overlay pass."""
        self._panel.render_import_prompt()  # file-dialog poll + password modal (no window)
        self._panel.render_export_prompt()  # save-dialog poll + password modal (no window)
        loaded = self._panel.has_keyring()
        if loaded and not self._was_loaded:
            self._window_open = True  # a keyring was just loaded -> show its content
        self._was_loaded = loaded
        if not (loaded and self._window_open):
            return
        expanded, open_state = begin_tool_window(
            S.PANEL_KEYRING, True, width=34 * 16, height=26 * 16
        )
        self._window_open = bool(open_state)
        if expanded:
            self._panel.render_contents()
        imgui.end()

    def on_load(self) -> None:
        pass

    def on_unload(self) -> None:
        pass
