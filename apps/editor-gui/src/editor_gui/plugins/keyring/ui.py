"""Keyring / KNX Secure panel: import a ``.knxkeys`` keyring (with password), browse its
decrypted contents — backbone, tunnel interfaces, data-secure group-address keys, device keys —
and export (convert) it under a new password."""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.connection.strings import S as CONNECTION_S
from editor_gui.plugins.keyring.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.dialog import (
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
    focus_when_appearing,
    keep_dialog_open,
)
from editor_gui.widgets.project_session import GetSession, one_session
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.app.device import address_order
from xknxeditor.datasecure import KeyringSignatureError
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga

if TYPE_CHECKING:
    from xknxeditor.app.plugins.keyring.service import KeyringService
    from xknxeditor.datasecure import DecryptedKeyring


class _GroupAddressLike(Protocol):
    """The subset of the project's group-address DTO this panel reads."""

    raw: int
    data_secure: bool


def _key_preview(value: bytes | None) -> str:
    if not value:
        return "-"
    raw = value.hex()
    return f"{raw[:8]}…" if len(raw) > 8 else raw


def _error_text(text: str) -> None:
    """``text`` in the error color, wrapped in the dialog's width."""
    imgui.push_style_color(imgui.Col_.text, status_color("error"))
    imgui.text_wrapped(text)
    imgui.pop_style_color()


def _import_failure(error: Exception) -> str:
    """Why a keyring was not loaded, for the user."""
    if isinstance(error, KeyringSignatureError):
        return S.KEYRING_WRONG_PASSWORD
    if isinstance(error, OSError):
        return CONNECTION_S.CONFIGURED_IMPORT_FAILED.format(
            error=error.strerror or error
        )
    return S.KEYRING_NOT_A_KEYRING


def _export_failure(error: Exception) -> str:
    """Why a keyring was not exported, for the user."""
    if isinstance(error, KeyringSignatureError):
        # Closed since the file was asked for, e.g. by an MCP client.
        return S.KEYRING_EMPTY
    if isinstance(error, OSError):
        return CONNECTION_S.CONFIGURED_EXPORT_FAILED.format(
            error=error.strerror or error
        )
    return str(error) or type(error).__name__


class KeyringPanel:
    def __init__(
        self,
        service: "KeyringService",
        get_group_addresses: "Callable[[], Sequence[_GroupAddressLike]]",
        export_project: "Callable[[Path, str, int], bool] | None" = None,
        get_session: GetSession = one_session,
        refuse_export: Callable[[str], None] = lambda _path: None,
        get_style: Callable[[], GroupAddressStyle] = lambda: (
            GroupAddressStyle.THREE_LEVEL
        ),
    ) -> None:
        self._service = service
        self._get_group_addresses = get_group_addresses
        # Writes the key material of the project of a session as a keyring (the "from project"
        # export); False when another project is open.
        self._export_project = export_project
        self._get_session = get_session
        # Tells that nothing was exported to a path, as another project is open.
        self._refuse_export = refuse_export
        self._get_style = get_style
        # import: file dialog -> password modal
        self._dialog: file_dialogs.OpenFileDialog | None = None
        self._pending_path: str | None = None
        self._password = ""
        self._error: str | None = None
        # export: save dialog -> new-password modal
        self._save_dialog: file_dialogs.SaveFileDialog | None = None
        self._pending_export_path: str | None = None
        # The session of the project to export; None: the loaded keyring.
        self._export_session: int | None = None
        self._export_password = ""
        self._export_error: str | None = None

    def has_keyring(self) -> bool:
        return self._service.keyring is not None

    # --- import (menu-triggered: file dialog + small password modal, no window) --------

    def begin_import(self) -> None:
        """Open the file dialog to pick a ``.knxkeys`` keyring (triggered from the menu)."""
        self._dialog = file_dialogs.open_file(
            S.KEYRING_IMPORT, "", [S.KEYRING_FILTER, "*.knxkeys", S.ALL_FILES, "*"]
        )

    def _poll_dialog(self) -> None:
        if self._dialog is not None and self._dialog.ready():
            result = self._dialog.result()
            self._dialog = None
            if result:
                self._pending_path = result[0]
                self._password = ""
                self._error = None

    def render_import_prompt(self) -> None:
        """Poll the file dialog; once a file is picked, show a small password modal to load it.

        Call every frame (from the app's overlay pass)."""
        self._poll_dialog()
        if closed_by_error(S.KEYRING_IMPORT):
            self._end_import()
        if self._pending_path is None or not keep_dialog_open(S.KEYRING_IMPORT):
            return
        if not begin_dialog(S.KEYRING_IMPORT, width=360.0):
            return
        imgui.text_disabled(Path(self._pending_path).name)
        imgui.set_next_item_width(-1)
        focus_when_appearing()
        submitted, self._password = imgui.input_text(
            "##keyring_pw",
            self._password,
            imgui.InputTextFlags_.password | imgui.InputTextFlags_.enter_returns_true,
        )
        if self._error:
            _error_text(self._error)
        clicked = dialog_buttons(S.KEYRING_LOAD, S.BTN_CANCEL)
        if clicked == 0 or submitted:
            try:
                self._service.load(Path(self._pending_path), self._password)
                self._end_import()
                imgui.close_current_popup()
            except Exception as e:
                self._error = _import_failure(e)
        if clicked == 1:
            self._end_import()
            imgui.close_current_popup()
        end_dialog()

    def _end_import(self) -> None:
        self._pending_path = None
        self._password = ""
        self._error = None

    # --- export (button in the window: save dialog + new-password modal) ---------------

    def begin_project_export(self, default_name: str) -> None:
        """Open the save dialog to export the open project's key material as a keyring."""
        self._export_session = self._get_session()
        self._save_dialog = file_dialogs.save_file(
            S.KEYRING_EXPORT_PROJECT,
            f"{default_name}.knxkeys",
            [S.KEYRING_FILTER, "*.knxkeys", S.ALL_FILES, "*"],
        )

    def begin_export(self) -> None:
        """Open the save dialog to pick the target ``.knxkeys`` path."""
        self._export_session = None
        default = "keyring.knxkeys"
        self._save_dialog = file_dialogs.save_file(
            S.KEYRING_EXPORT, default, [S.KEYRING_FILTER, "*.knxkeys", S.ALL_FILES, "*"]
        )

    def _poll_save_dialog(self) -> None:
        if self._save_dialog is not None and self._save_dialog.ready():
            result = self._save_dialog.result()
            self._save_dialog = None
            if result:
                self._pending_export_path = file_dialogs.with_extension(
                    result, ".knxkeys"
                )
                self._export_password = ""
                self._export_error = None

    def render_export_prompt(self) -> None:
        """Poll the save dialog; once a path is picked, prompt for the target password.

        Call every frame (from the app's overlay pass)."""
        self._poll_save_dialog()
        if closed_by_error(S.KEYRING_EXPORT):
            self._end_export()
        path, session = self._pending_export_path, self._export_session
        if path is not None and session not in (None, self._get_session()):
            # Another project is open than the one to export.
            self._end_export()
            self._refuse_export(path)
            path = None
        if path is not None and not keep_dialog_open(S.KEYRING_EXPORT):
            return
        if not begin_dialog(S.KEYRING_EXPORT, width=360.0):
            return
        if path is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_disabled(Path(path).name)
        imgui.text_disabled(S.KEYRING_EXPORT_HINT)
        imgui.set_next_item_width(-1)
        focus_when_appearing()
        submitted, self._export_password = imgui.input_text(
            "##keyring_export_pw",
            self._export_password,
            imgui.InputTextFlags_.password | imgui.InputTextFlags_.enter_returns_true,
        )
        if self._export_error:
            _error_text(self._export_error)
        can_export = bool(self._export_password)
        clicked = dialog_buttons(S.KEYRING_EXPORT_SAVE, S.BTN_CANCEL)
        if (clicked == 0 or submitted) and can_export:
            try:
                if session is None or self._export_project is None:
                    self._service.export(Path(path), self._export_password)
                    file_dialogs.saved(path)
                elif self._export_project(Path(path), self._export_password, session):
                    file_dialogs.saved(path)
                else:
                    self._refuse_export(path)
                self._end_export()
                imgui.close_current_popup()
            except Exception as e:
                self._export_error = _export_failure(e)
        if clicked == 1:
            self._end_export()
            imgui.close_current_popup()
        end_dialog()

    def _end_export(self) -> None:
        self._pending_export_path = None
        self._export_password = ""
        self._export_error = None

    # --- contents (shown in the window after a keyring is loaded) ----------

    def render_contents(self) -> None:
        model = self._service.keyring
        decrypted = self._service.decrypted
        if model is None or decrypted is None:
            return
        if imgui.button(S.KEYRING_CLOSE):
            self._service.clear()
            return
        imgui.same_line()
        if imgui.button(S.KEYRING_EXPORT):
            self.begin_export()
        imgui.same_line()
        imgui.text_disabled(
            S.KEYRING_HEADER.format(
                project=self._service.project_name or "?",
                by=self._service.created_by or "?",
            )
        )

        if model.backbone is not None and collapsing_header(
            S.KEYRING_BACKBONE, imgui.TreeNodeFlags_.default_open
        ):
            imgui.text_disabled(
                S.BACKBONE_KEY.format(
                    address=model.backbone.multicast_address,
                    key=_key_preview(decrypted.backbone_key),
                )
            )

        self._render_interfaces(decrypted)
        self._render_group_addresses(decrypted)
        self._render_devices(decrypted)

    def _render_interfaces(self, decrypted: "DecryptedKeyring") -> None:
        interfaces = decrypted.interfaces
        if not interfaces or not collapsing_header(
            S.KEYRING_INTERFACES.format(count=len(interfaces))
        ):
            return
        flags = (
            imgui.TableFlags_.borders_inner
            | imgui.TableFlags_.sizing_stretch_prop
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.reorderable
        )
        if begin_data_table("##kr_ifaces", 4, flags):
            for header in (S.COL_TYPE, S.COL_ADDRESS, S.COL_HOST, S.COL_USER):
                imgui.table_setup_column(header)
            data_table_headers()
            for iface in interfaces:
                imgui.table_next_row()
                imgui.table_set_column_index(0)
                imgui.text(getattr(iface.type, "value", "") or "")
                imgui.table_set_column_index(1)
                imgui.text(str(iface.individual_address or ""))
                imgui.table_set_column_index(2)
                imgui.text_disabled(str(iface.host or ""))
                imgui.table_set_column_index(3)
                imgui.text_disabled(str(iface.user_id or ""))
            imgui.end_table()

    def _render_group_addresses(self, decrypted: "DecryptedKeyring") -> None:
        group_keys = decrypted.group_keys
        if not group_keys or not collapsing_header(
            S.KEYRING_GROUP_ADDRESSES.format(count=len(group_keys))
        ):
            return
        secure = {g.raw for g in self._get_group_addresses() if g.data_secure}
        style = self._get_style()
        flags = (
            imgui.TableFlags_.borders_inner
            | imgui.TableFlags_.sizing_stretch_prop
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.reorderable
        )
        if begin_data_table("##kr_gas", 3, flags):
            for header in (S.COL_ADDRESS, S.COL_KEY, S.COL_IN_PROJECT):
                imgui.table_setup_column(header)
            data_table_headers()
            for raw_address, key in sorted(group_keys.items()):
                imgui.table_next_row()
                imgui.table_set_column_index(0)
                imgui.text(format_ga(raw_address, style))
                imgui.table_set_column_index(1)
                imgui.text_disabled(_key_preview(key))
                imgui.table_set_column_index(2)
                if raw_address in secure:
                    imgui.text("✓")
            imgui.end_table()

    def _render_devices(self, decrypted: "DecryptedKeyring") -> None:
        devices = sorted(
            decrypted.devices, key=lambda d: address_order(d.individual_address)
        )
        if not devices or not collapsing_header(
            S.KEYRING_DEVICES.format(count=len(devices))
        ):
            return
        flags = (
            imgui.TableFlags_.borders_inner
            | imgui.TableFlags_.sizing_stretch_prop
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.reorderable
        )
        if begin_data_table("##kr_devices", 2, flags):
            for header in (S.COL_ADDRESS, S.COL_TOOL_KEY):
                imgui.table_setup_column(header)
            data_table_headers()
            for dev in devices:
                imgui.table_next_row()
                imgui.table_set_column_index(0)
                imgui.text(str(dev.individual_address or ""))
                imgui.table_set_column_index(1)
                imgui.text_disabled(_key_preview(dev.tool_key))
            imgui.end_table()
