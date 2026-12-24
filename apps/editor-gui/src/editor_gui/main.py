import collections
import contextlib as contextlib
import functools as functools
import gc
import hashlib as hashlib

# The imports below make some 350,000 objects that stay as long as the program does: without the
# collector, which would look at them again and again meanwhile, they take a tenth less time.
_collecting = gc.isenabled()
gc.disable()

import os
import platform
import re
import shutil as shutil
import sqlite3 as sqlite3
import subprocess as subprocess
import sys
import tempfile as tempfile
import threading
import time
import unicodedata as unicodedata
from collections.abc import Callable
from collections.abc import Generator as Generator
from collections.abc import Sequence as Sequence
from dataclasses import dataclass as dataclass
from datetime import datetime as datetime
from functools import partial as partial
from pathlib import Path
from typing import Any, cast

import imgui_bundle._patch_runners_add_save_screenshot_param as _screenshot_patch

_screenshot_patch._get_caller_filename = lambda depth: ""  # type: ignore[assignment]

from imgui_bundle import hello_imgui, imgui
from sqlalchemy.exc import SQLAlchemyError as SQLAlchemyError
from sqlalchemy.orm import Session as Session

from editor_gui import (
    __version__ as __version__,
)
from editor_gui import (
    build_info as build_info,
)
from editor_gui import (
    feedback as feedback,
)
from editor_gui import (
    file_dialogs,
    host,
    mac_open,
    self_update,
    web,
)
from editor_gui import signing_key as signing_key_store
from editor_gui import trace_key as trace_key_store
from editor_gui.app._declared import Declared
from editor_gui.app.background import _FPS_IDLE as _FPS_IDLE  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.background import BackgroundMixin
from editor_gui.app.background import progress_fps as progress_fps
from editor_gui.app.compact import CompactMixin
from editor_gui.app.export_signing import ExportSigningMixin
from editor_gui.app.export_signing import (
    resolve_oauth_credentials as resolve_oauth_credentials,
)
from editor_gui.app.export_signing import (
    save_myknx_oauth_credentials as save_myknx_oauth_credentials,
)
from editor_gui.app.frame import _BUSY_AFTER_INPUT as _BUSY_AFTER_INPUT  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.frame import FrameMixin
from editor_gui.app.frame import window_title as window_title
from editor_gui.app.ga_export import GaExportMixin
from editor_gui.app.instances import InstancesMixin
from editor_gui.app.instances import writes_note as writes_note
from editor_gui.app.knxproj_export import KnxprojExportMixin
from editor_gui.app.language import LanguageMixin
from editor_gui.app.language import _product_language_items as _product_language_items  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.layout import _DOCK_LABELS as _DOCK_LABELS  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.layout import _DOCK_TAB_ORDER as _DOCK_TAB_ORDER  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.layout import _LAYOUT_VERSION as _LAYOUT_VERSION  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.layout import LayoutMixin
from editor_gui.app.layout import _dock_window_name as _dock_window_name  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.layout import _keep_window_sections as _keep_window_sections  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.layout import _restore_wide_layout as _restore_wide_layout  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.layout import _selected_tab_window as _selected_tab_window  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.layout import compact_docking_splits as compact_docking_splits
from editor_gui.app.layout import compact_section as compact_section
from editor_gui.app.layout import create_docking_splits as create_docking_splits
from editor_gui.app.layout import form_factor as form_factor
from editor_gui.app.lifecycle import PROJECT_PASSWORD_ENV as PROJECT_PASSWORD_ENV
from editor_gui.app.lifecycle import LifecycleMixin
from editor_gui.app.lifecycle import _any_popup_open as _any_popup_open  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.lifecycle import (
    _find_linux_file_dialog_helper as _find_linux_file_dialog_helper,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.app.menus import MenusMixin
from editor_gui.app.menus import _bar_menu as _bar_menu  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.menus import menus_shown as menus_shown
from editor_gui.app.palette import PaletteItem as PaletteItem
from editor_gui.app.palette import PaletteMixin
from editor_gui.app.product_import import _DOWNLOAD_CHUNK as _DOWNLOAD_CHUNK  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.product_import import ProductImportMixin
from editor_gui.app.product_import import _download_bytes as _download_bytes  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.product_import import (
    _github_release_api_url as _github_release_api_url,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.app.product_import import _import_summary as _import_summary  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.product_import import _pick_release_asset as _pick_release_asset  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.product_import import _ProductRow as _ProductRow  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.product_import import pfd as pfd
from editor_gui.app.project_files import ProjectFilesMixin
from editor_gui.app.project_files import read_password_file as read_password_file
from editor_gui.app.project_import import ProjectImportMixin
from editor_gui.app.settings_pages import _MCP_DISCOVERY as _MCP_DISCOVERY  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.settings_pages import _MCP_TOOLS_SETTINGS as _MCP_TOOLS_SETTINGS  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.settings_pages import BACKUPS_SETTINGS_PAGE as BACKUPS_SETTINGS_PAGE
from editor_gui.app.settings_pages import (
    CONNECTION_SETTINGS_PAGE as CONNECTION_SETTINGS_PAGE,
)
from editor_gui.app.settings_pages import (
    HOME_ASSISTANT_SETTINGS_PAGE as HOME_ASSISTANT_SETTINGS_PAGE,
)
from editor_gui.app.settings_pages import SettingsPagesMixin
from editor_gui.app.settings_pages import _language_items as _language_items  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.updates import _REPO_URL as _REPO_URL  # pyright: ignore[reportPrivateUsage]
from editor_gui.app.updates import COMPACT_MARKDOWN as COMPACT_MARKDOWN
from editor_gui.app.updates import UpdatesMixin
from editor_gui.app.updates import _link as _link  # pyright: ignore[reportPrivateUsage]
from editor_gui.cache import (
    cache_dir as cache_dir,
)
from editor_gui.cache import (
    cache_has_files as cache_has_files,
)
from editor_gui.cache import (
    cache_size as cache_size,
)
from editor_gui.cache import (
    clear_cache as clear_cache,
)
from editor_gui.cache import (
    move_product_cache,
    product_cache_dir,
)
from editor_gui.certs import ensure_ca_bundle
from editor_gui.concurrency import MainThreadExecutor
from editor_gui.device import device_label as device_label
from editor_gui.dock_menus import render_section_menus as render_section_menus
from editor_gui.dock_proportions import SectionProportions, stored_dock_size
from editor_gui.draw_guard import protect_drawing as protect_drawing
from editor_gui.export_snapshot import OtherProjectOpen as OtherProjectOpen
from editor_gui.export_snapshot import capture_export as capture_export
from editor_gui.import_note_texts import note_text as note_text
from editor_gui.import_note_texts import notes_intro as notes_intro
from editor_gui.import_note_texts import notes_title as notes_title
from editor_gui.instances import (
    BROWSER as BROWSER,
)
from editor_gui.instances import (
    DESKTOP as DESKTOP,
)
from editor_gui.instances import (
    Instance,
    Registry,
    others,
)
from editor_gui.instances import (
    allow_foreground as allow_foreground,
)
from editor_gui.instances import (
    request as request,
)
from editor_gui.instances import (
    same_file as same_file,
)
from editor_gui.instances import (
    with_project as with_project,
)
from editor_gui.keep_awake import KeepAwake
from editor_gui.languages import (
    LANGUAGES as LANGUAGES,
)
from editor_gui.languages import (
    PRODUCT_LANGUAGES as PRODUCT_LANGUAGES,
)
from editor_gui.languages import (
    chosen_product_language as chosen_product_language,
)
from editor_gui.languages import (
    culture as culture,
)
from editor_gui.languages import (
    default_locale,
    set_product_language,
    supported,
)
from editor_gui.languages import (
    plugin_language as plugin_language,
)
from editor_gui.languages import (
    product_language as product_language,
)
from editor_gui.languages import (
    product_text_languages as product_text_languages,
)
from editor_gui.local_time import MISSING as MISSING
from editor_gui.local_time import date_text as date_text
from editor_gui.local_time import date_time_text as date_time_text
from editor_gui.local_time import iso_date_text as iso_date_text
from editor_gui.log_file import log_dir as log_dir
from editor_gui.master_data import (
    MasterDataInfo,
    MasterDataLoader,
    load_master,
)
from editor_gui.master_data import (
    master_xml_bytes as master_xml_bytes,
)
from editor_gui.myknx_oauth import (
    load_cached_credentials as load_myknx_oauth_credentials,
)
from editor_gui.os_open import open_url as open_url
from editor_gui.plugins.backups import BackupsPlugin
from editor_gui.plugins.base import API_VERSION, Logger, PanelDefinition, PluginAPI
from editor_gui.plugins.bus_diagram import BusDiagramPlugin
from editor_gui.plugins.catalog import CatalogPlugin, CatalogService
from editor_gui.plugins.cockpit.plugin import CockpitPlugin
from editor_gui.plugins.connection.configured_ui import connection_label
from editor_gui.plugins.connection.plugin import ConnectionPlugin
from editor_gui.plugins.connection.plugin import (
    parse_connection_type as parse_connection_type,
)
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.health import HealthPlugin
from editor_gui.plugins.home_assistant.plugin import HomeAssistantPlugin
from editor_gui.plugins.keyring import KeyringPlugin
from editor_gui.plugins.logger import LoggerPlugin, LogService
from editor_gui.plugins.mcp import McpServerPlugin
from editor_gui.plugins.monitor import MonitorPlugin
from editor_gui.plugins.monitor import persistence as persistence
from editor_gui.plugins.project import ProjectPlugin, ProjectService
from editor_gui.plugins.project.knxproj_manufacturer import (
    catalog_export_sources as catalog_export_sources,
)
from editor_gui.plugins.project.knxproj_manufacturer import (
    collect_manufacturer_bundle as collect_manufacturer_bundle,
)
from editor_gui.plugins.project.local_copy import Choice, LocalCopyConflict
from editor_gui.plugins.project.operations_service import OperationsService
from editor_gui.plugins.project.plugin_export import (
    binary_data_for_export as binary_data_for_export,
)
from editor_gui.plugins.project.program_queue import (
    operations_pending as operations_pending,
)
from editor_gui.plugins.project.schema_products import (
    devices_of_manufacturers as devices_of_manufacturers,
)
from editor_gui.plugins.project.space_text import space_type_name as space_type_name
from editor_gui.plugins.project.strings import S as PROJECT_S
from editor_gui.plugins.project.ui.program_queue import (
    operation_status as operation_status,
)
from editor_gui.plugins.recover.plugin import RecoverPlugin
from editor_gui.plugins.signing.plugin import SigningPlugin
from editor_gui.plugins.timeline import TimelinePlugin
from editor_gui.portal_save import PortalSaveDialog
from editor_gui.ports import PortInUseError as PortInUseError
from editor_gui.settings import config_dir, export_schema, load_settings, save_settings
from editor_gui.settings_model import Setting as Setting
from editor_gui.settings_model import SettingsPage
from editor_gui.settings_model import matches as matches
from editor_gui.settings_window import SettingsWindow
from editor_gui.strings import S, set_locale
from editor_gui.strings import get_locale as get_locale
from editor_gui.theme import (
    FontScaleSlider as FontScaleSlider,
)
from editor_gui.theme import (
    ThemeWindow,
    apply_start_style,
    system_theme,
)
from editor_gui.theme import (
    apply_theme as apply_theme,
)
from editor_gui.theme import (
    status_color as status_color,
)
from editor_gui.theme import (
    theme_menu_groups as theme_menu_groups,
)
from editor_gui.update_check import (
    ReleaseAsset as ReleaseAsset,
)
from editor_gui.update_check import (
    UpdateCheckError as UpdateCheckError,
)
from editor_gui.update_check import (
    UpdateInfo,
)
from editor_gui.update_check import (
    fetch_update as fetch_update,
)
from editor_gui.web import enable_web_mode, wake_frame, web_options
from editor_gui.widgets import dialog
from editor_gui.widgets.bidi import install as install_bidi
from editor_gui.widgets.checkbox import checkbox as checkbox
from editor_gui.widgets.checkbox import radio_button as radio_button
from editor_gui.widgets.combo import begin_combo as begin_combo
from editor_gui.widgets.combo import end_combo as end_combo
from editor_gui.widgets.description import set_pending_downloads, set_secure_devices
from editor_gui.widgets.dialog import (
    begin_dialog as begin_dialog,
)
from editor_gui.widgets.dialog import (
    closed_from_tab as closed_from_tab,
)
from editor_gui.widgets.dialog import (
    dialog_buttons as dialog_buttons,
)
from editor_gui.widgets.dialog import (
    dialog_room as dialog_room,
)
from editor_gui.widgets.dialog import (
    end_dialog as end_dialog,
)
from editor_gui.widgets.dialog import (
    floating_window_border as floating_window_border,
)
from editor_gui.widgets.dialog import (
    focus_when_appearing as focus_when_appearing,
)
from editor_gui.widgets.dialog import (
    follow_screen as follow_screen,
)
from editor_gui.widgets.dialog import (
    outlined_tabs as outlined_tabs,
)
from editor_gui.widgets.dialog import (
    screen_room as screen_room,
)
from editor_gui.widgets.dialog import (
    tab_page as tab_page,
)
from editor_gui.widgets.dpi import px as px
from editor_gui.widgets.dpi import px_vec2 as px_vec2
from editor_gui.widgets.filter_box import filter_box as filter_box
from editor_gui.widgets.fonts import (
    fitted_heading as fitted_heading,
)
from editor_gui.widgets.fonts import (
    follow_language,
    load_fonts,
)
from editor_gui.widgets.fonts import (
    heading as heading,
)
from editor_gui.widgets.icon_button import (
    ICON_COPY as ICON_COPY,
)
from editor_gui.widgets.icon_button import (
    copy_button as copy_button,
)
from editor_gui.widgets.icon_button import (
    icon_button_width as icon_button_width,
)
from editor_gui.widgets.icon_button import (
    text_with_copy_button as text_with_copy_button,
)
from editor_gui.widgets.markdown import render_markdown as render_markdown
from editor_gui.widgets.parameter_widgets import set_highlight_changes
from editor_gui.widgets.password_form import NewPasswordForm
from editor_gui.widgets.spinner import busy_bar as busy_bar
from editor_gui.widgets.tables import (
    begin_data_table as begin_data_table,
)
from editor_gui.widgets.tables import (
    data_table_headers as data_table_headers,
)
from editor_gui.widgets.tables import (
    reset_all_tables as reset_all_tables,
)
from editor_gui.widgets.tables import (
    text_table_height as text_table_height,
)
from editor_gui.widgets.tabs import begin_tab_bar as begin_tab_bar
from editor_gui.widgets.text_selection import TextSelection
from editor_gui.widgets.text_util import fit_text as fit_text
from editor_gui.widgets.text_util import human_size as human_size
from editor_gui.widgets.text_util import text_clipped_tooltip as text_clipped_tooltip
from editor_gui.widgets.toasts import Toasts
from editor_gui.widgets.toasts import log_toast as log_toast
from editor_gui.widgets.tree import collapsing_header as collapsing_header
from editor_gui.window_title import bring_to_front as bring_to_front
from editor_gui.window_title import set_window_title as set_window_title
from editor_gui.window_title import wake as wake
from xknxeditor.catalog import ProductSummary as ProductSummary
from xknxeditor.prod import MasterData
from xknxeditor.prod.app_id import parse_app_id as parse_app_id
from xknxeditor.prod.errors import (
    ArchiveError as ArchiveError,
)
from xknxeditor.prod.errors import (
    ImportCancelled as ImportCancelled,
)
from xknxeditor.prod.errors import (
    PasswordRequired as PasswordRequired,
)
from xknxeditor.prod.errors import (
    check_cancelled as check_cancelled,
)
from xknxeditor.prod.gc_pause import keep_long_lived
from xknxeditor.prod.parse_cache import set_tree_code
from xknxeditor.proj import (
    MYKNX_DLL_NAME as MYKNX_DLL_NAME,
)
from xknxeditor.proj import (
    CompactCancelled as CompactCancelled,
)
from xknxeditor.proj import (
    CompactResult,
    EtsDetection,
    EtsInstall,
    ExportResult,
    MyKnxSession,
)
from xknxeditor.proj import (
    EtsExportError as EtsExportError,
)
from xknxeditor.proj import (
    ExportCancelled as ExportCancelled,
)
from xknxeditor.proj import (
    InvalidProjectPassword as InvalidProjectPassword,
)
from xknxeditor.proj import (
    MyKnxError as MyKnxError,
)
from xknxeditor.proj import (
    ProjectPasswordRequired as ProjectPasswordRequired,
)
from xknxeditor.proj import (
    ProjectStorageError as ProjectStorageError,
)
from xknxeditor.proj import (
    ProjectWriteError as ProjectWriteError,
)
from xknxeditor.proj import (
    default_myknx_dll_path as default_myknx_dll_path,
)
from xknxeditor.proj import (
    detect_local_ets as detect_local_ets,
)
from xknxeditor.proj import (
    ets5_local_sign as ets5_local_sign,
)
from xknxeditor.proj import (
    ets_local_sign as ets_local_sign,
)
from xknxeditor.proj import (
    export_knxproj as export_knxproj,
)
from xknxeditor.proj import (
    extract_oauth_credentials as extract_oauth_credentials,
)
from xknxeditor.proj import (
    fetch_myknx_products as fetch_myknx_products,
)
from xknxeditor.proj import (
    myknx_certificate_signer as myknx_certificate_signer,
)
from xknxeditor.proj import (
    session_certificate_signer as session_certificate_signer,
)
from xknxeditor.proj import (
    session_products as session_products,
)
from xknxeditor.proj import (
    signing_key_is_placeholder as signing_key_is_placeholder,
)
from xknxeditor.proj.core import project_store
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.ga_export import CSV_LAYOUTS as CSV_LAYOUTS
from xknxeditor.proj.core.ga_export import CSV_SEPARATORS as CSV_SEPARATORS
from xknxeditor.proj.core.ga_export import GaCsvExport as GaCsvExport
from xknxeditor.proj.core.import_notes import ImportLoss
from xknxeditor.proj.core.product_data import stored_members as stored_members
from xknxeditor.proj.core.product_prune import (
    STEP_DEVICES as STEP_DEVICES,
)
from xknxeditor.proj.core.product_prune import (
    STEP_MANUFACTURER as STEP_MANUFACTURER,
)
from xknxeditor.proj.core.product_prune import (
    STEP_STORE as STEP_STORE,
)
from xknxeditor.proj.core.product_prune import (
    STEP_VACUUM as STEP_VACUUM,
)
from xknxeditor.proj.core.project_secrets import ProjectCipher as ProjectCipher
from xknxeditor.proj.core.project_store_serialize import (
    next_free_pid as next_free_pid,
)
from xknxeditor.proj.core.project_store_serialize import (
    store_pid_exists as store_pid_exists,
)
from xknxeditor.proj.core.project_store_serialize import (
    unzip_members as unzip_members,
)
from xknxeditor.proj.core.project_store_serialize import (
    write_project_store as write_project_store,
)
from xknxeditor.proj.db import frame_db_profiler
from xknxeditor.proj.db import make_engine as make_engine
from xknxeditor.proj.db import url_for as url_for
from xknxeditor.proj.models import Installation as Installation
from xknxeditor.proj.models import Project as Project

if _collecting:
    gc.enable()

# Direct downloads for hosts without a working OpenGL driver (VMs such as UTM/QEMU): the installer,
# whose "Software rendering" option adds Mesa's software OpenGL (pure CPU), and the portable build
# that already contains it. Pick the architecture-matching assets (native ARM64 vs x64).
# /releases/latest/download always points at the newest release's asset.
_WINDOWS_ARCH = "arm64" if platform.machine() == "ARM64" else "x64"
_INSTALLER_URL = f"{_REPO_URL}/releases/latest/download/XKNX-Editor-windows-installer-{_WINDOWS_ARCH}.exe"
_COMPAT_ASSET = (
    "XKNX-Editor-windows-portable-arm64.zip"  # the arm64 build already bundles software OpenGL
    if _WINDOWS_ARCH == "arm64"
    else "XKNX-Editor-windows-portable-x64-softwaregl.zip"
)
_COMPAT_BUILD_URL = f"{_REPO_URL}/releases/latest/download/{_COMPAT_ASSET}"


def startup_file(argv: list[str]) -> str | None:
    """The file to open at start: the first argument that is not an option, as an absolute path.
    Opening a project from the file manager (the .xknx file association) passes it this way."""
    for arg in argv[1:]:
        if arg and not arg.startswith("-"):
            return os.path.abspath(arg)
    return None


def no_bus_writes(argv: list[str]) -> bool:
    """Whether ``--no-bus-writes`` keeps Block Bus Writes on for this start, whatever the
    setting says."""
    return "--no-bus-writes" in argv[1:]


def log_frames(argv: list[str]) -> bool:
    """Whether ``--log-frames`` logs every frame exchanged with the KNX interface, raw."""
    return "--log-frames" in argv[1:]


def no_connect(argv: list[str]) -> bool:
    """Whether ``--no-connect`` asks this start to connect to no KNX interface, whatever the
    setting Connect at Startup says."""
    return "--no-connect" in argv[1:]


def startup_password_file(argv: list[str]) -> str | None:
    """The file ``--password-file=FILE`` names, as an absolute path: its first line is the
    password of the project given on the command line."""
    for arg in argv[1:]:
        if arg.startswith("--password-file="):
            value = arg.partition("=")[2]
            return os.path.abspath(value) if value else None
    return None


def _restore_subprocess_library_path() -> None:
    """PyInstaller's Linux bootloader prepends the bundle directory to ``LD_LIBRARY_PATH`` and saves
    the caller's original value as ``LD_LIBRARY_PATH_ORIG``. External binaries the app spawns (the
    zenity/kdialog file-dialog helpers, the MCP subprocess) otherwise inherit the bundle's libraries
    and fail to start, which looks like a file dialog that never opens. Restore the original path so
    child processes see the system libraries; the GUI's own native libraries are already loaded."""
    if not getattr(sys, "frozen", False) or sys.platform != "linux":
        return
    original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if original:
        os.environ["LD_LIBRARY_PATH"] = original
    else:
        os.environ.pop("LD_LIBRARY_PATH", None)


class KnxGuiApp(
    KnxprojExportMixin,
    ExportSigningMixin,
    GaExportMixin,
    ProjectFilesMixin,
    ProjectImportMixin,
    LifecycleMixin,
    BackgroundMixin,
    ProductImportMixin,
    CompactMixin,
    InstancesMixin,
    UpdatesMixin,
    MenusMixin,
    FrameMixin,
    LayoutMixin,
    SettingsPagesMixin,
    PaletteMixin,
    LanguageMixin,
    Declared,
):
    def __init__(self, catalog_path: Path) -> None:
        self._catalog_service_path = catalog_path
        self._catalog_service = CatalogService(
            catalog_path, parse_cache_dir=product_cache_dir()
        )

        self._open_file_dialog: file_dialogs.OpenFileDialog | None = None
        self._save_file_dialog: file_dialogs.SaveFileDialog | None = None
        self._open_project_dialog: file_dialogs.OpenFileDialog | None = None
        self._save_project_dialog: file_dialogs.SaveFileDialog | None = None
        # New-project wizard: collected before the save dialog opens, then applied to the fresh file.
        self._new_project_requested = False
        self._new_project_name = PROJECT_S.PROJECT_DEFAULT_NAME
        self._new_project_style = GroupAddressStyle.THREE_LEVEL
        self._save_as_dialog: file_dialogs.SaveFileDialog | None = None
        # The project session (see ProjectService.download_generation) Save As was chosen in.
        self._save_as_session = 0
        # The untitled project made last: its file, the file's content then and the project's GUID.
        # While the content is the same, the file goes away with the project (see
        # _drop_unchanged_untitled).
        self._fresh_untitled: tuple[Path, bytes, str] | None = None
        self._import_knxproj_save_dialog: file_dialogs.SaveFileDialog | None = None
        self._import_ga_export_save_dialog: file_dialogs.SaveFileDialog | None = None
        self._import_ga_export_source: str | None = None
        self._export_knxproj_dialog: (
            file_dialogs.SaveFileDialog | PortalSaveDialog | None
        ) = None
        self._export_knxproj_default = ""
        # The project session each of these dialogs was opened in. One of its own for each: the
        # next export can be chosen while a file dialog of the one before is still open.
        self._export_knxproj_session = 0
        self._ga_export_options_session = 0
        self._export_ga_export_session = 0
        self._export_ga_export_dialog: file_dialogs.SaveFileDialog | None = None
        self._ga_export_options_requested = False
        self._ga_export_options: dict[str, Any] = {}
        # The project has no group addresses: say so instead of exporting an empty file.
        self._ga_export_empty_requested = False
        # Clear Cache…: the confirmation, with the size the cache had when it was asked for.
        self._clear_cache_requested = False
        self._clear_cache_size = 0
        # Whether the cache holds files, and when that was looked up (at most once a second, for
        # the Clear Cache button, which is off while it is empty).
        self._cache_has_files = True
        self._cache_checked = float("-inf")
        # Folder picker for the ProjectStore export when the default path is not found, and which
        # ETS generation that export is aimed at (set when the export starts, read by the dialogs).
        self._projectstore_dialog: file_dialogs.SelectFolderDialog | None = None
        self._projectstore_format = project_store.StoreFormat.ETS6
        # File picker for the ETS installer.guid when it is not found locally (e.g. exporting on a
        # Mac for a Windows ETS), plus the store folder resolved in the step before it and the project
        # session.
        self._installer_guid_dialog: file_dialogs.OpenFileDialog | None = None
        self._pending_store: tuple[Path, int] | None = None
        # The project session the folder dialog was opened in.
        self._projectstore_session = 0
        # Set when a P-XXXX folder already exists in the store: (store_root, installer_guid, project
        # session) held until the user picks overwrite vs. new copy in the confirmation modal.
        self._projectstore_confirm: tuple[Path, str, int] | None = None
        self._last_export_path: str | None = None
        self._file_dialogs_available: bool | None = None
        self._file_dialog_missing: list[str] = []
        self._file_dialog_install_command = ""
        self._file_dialog_error_requested = False
        # One-shot guard for the startup OpenGL renderer log (see _log_gl_renderer). Done from the
        # frame path, not post_init, so the GL context is guaranteed current (a context-less
        # glGetString segfaults at the C level and would be uncatchable).
        self._gl_logged = False
        self._title_key: tuple[int, int] | None = None
        self._title_name = ""
        self._theme_window = ThemeWindow()
        # FPS and the idling toggle at the end of the status bar.
        self._show_status_fps = False
        self._show_status_bar = True
        # The Manufacturer tab was hidden for a selected space (see _sync_device_section), and the
        # tabs of its section in their order then.
        self._manufacturer_hidden = False
        self._manufacturer_tabs: list[str] = []
        # The Project Log tab hidden because the open project has no log (see _sync_project_log);
        # kept in the settings, as the window's visibility is.
        self._project_log_hidden = bool(load_settings("app").get("project_log_hidden"))
        # The window whose tab stays selected in its section while the Manufacturer tab comes
        # back (imgui selects a tab added to a section), until the frame given.
        self._kept_tab: tuple[str, int] | None = None
        # Overwrite guard: the portable file dialog does not confirm replacing an existing file on
        # macOS (it wraps AppleScript's "choose file name"), so we ask here. Requests queue as
        # (target, action) pairs so a second dialog resolving mid-confirmation cannot drop the first.
        self._overwrite_queue: list[tuple[str, Callable[[], None]]] = []
        self._myknx_thread: threading.Thread | None = None
        # MyKnx sign-on-export prompt: after the save dialog, ask whether to also request a
        # project certificate. Credentials are prefilled from the environment for convenience.
        # The file chosen, and the project session it was chosen in.
        self._export_pending: tuple[str, int] | None = None
        self._myknx_prompt_requested = False
        self._myknx_username = os.environ.get("MYKNX_USERNAME", "") or str(
            load_settings("app").get("myknx_username", "")
        )
        self._myknx_password = os.environ.get("MYKNX_PASSWORD", "")
        # After login we fetch the account's licenses so the user picks one instead of typing an
        # opaque product id. None = not logged in yet; [] = logged in but no licenses.
        self._myknx_products: list[tuple[str, str, bool]] | None = None
        self._myknx_selected_pid = os.environ.get("MYKNX_PRODUCT_ID", "")
        self._myknx_login_thread: threading.Thread | None = None
        self._myknx_login_error = ""
        # OAuth device-code login for 2FA accounts: an established session (used instead of
        # username/password for the signer) and the user code to display while the browser is open.
        self._myknx_oauth_session: MyKnxSession | None = None
        self._myknx_oauth_user_code = ""
        self._myknx_oauth_url = ""
        # Shown after a 401: ask whether the password was wrong or the account uses 2FA.
        self._myknx_2fa_prompt = False
        # Request to open the OAuth-credentials config modal next frame (set from a button handler).
        self._myknx_open_oauth_config = False
        # The dongle steps wrapped to the width of their box: ((text, width), wrapped text).
        self._dongle_steps_wrapped: tuple[tuple[str, float], str] = (("", 0.0), "")
        # Local-ETS re-export: the detected installation (probed per dialog open), whether it is an
        # ETS 5 (dongle-only cert), whether the build backend is present, the full probe report (for
        # the message + log), and whether the user accepted an untested version.
        self._ets_install_checked = False
        self._ets_install: EtsInstall | None = None
        self._ets_is5 = False
        self._ets_backend_ok = False
        self._ets_detection: EtsDetection | None = None
        self._ets_accept_untested = False
        # Width of the Sign Export fields' titles column (set each frame the dialog shows).
        self._sign_title_w = 0.0
        # OAuth client credentials (client id/secret) for the device-code flow: entered by hand or
        # extracted from the user's Knx.Ets.MyKnx.dll, cached per-user.
        _oauth_creds = load_myknx_oauth_credentials()
        self._myknx_client_id = _oauth_creds[0] if _oauth_creds else ""
        self._myknx_client_secret = _oauth_creds[1] if _oauth_creds else ""
        self._myknx_oauth_dll_dialog: file_dialogs.OpenFileDialog | None = None
        self._myknx_oauth_extract_thread: threading.Thread | None = None
        self._myknx_oauth_extract_error = ""
        self._import_knxproj_source: str | None = None
        self._import_knxproj_dest: str | None = None
        self._password_prompt_requested = False
        self._import_password = ""
        self._import_password_error: str | None = None
        # The password for an import of an archive with KNX Secure data but without a password.
        self._import_project_password: str | None = None
        # Opening a password-protected project: the file, the entered password and the last error.
        self._open_password_path: str | None = None
        self._open_password_requested = False
        self._open_password = ""
        self._open_password_error: str | None = None
        # The version chosen before the password was asked for (see _copy_conflict).
        self._open_password_conflict: Choice | None = None
        # The file on a network drive and its local copy both changed: which one to open is asked,
        # and the function then opens it.
        self._copy_conflict: (
            tuple[LocalCopyConflict, Callable[[Choice], None]] | None
        ) = None
        # Importing a password-protected product database (.vd): entered password and the retry.
        self._vd_password_requested = False
        self._vd_password = ""
        self._vd_password_retry: Callable[[], None] | None = None
        # The password a project with KNX Secure data needs: set it (``_action``) or give up.
        self._new_password_requested = False
        self._new_password_action: Callable[[str], None] | None = None
        self._new_password_cancel: Callable[[], None] | None = None
        self._new_password_prompt: str | None = None
        # The project session the password is for; None for one of an import.
        self._new_password_session: int | None = None
        self._new_password_form = NewPasswordForm()
        # Network-drive consent: when opening/importing to a location SQLite can't use (SMB/NFS), we
        # ask before working on a local copy. `_action` runs on "Use local copy"; `_home` is shown.
        self._network_consent_requested = False
        self._network_consent_home: str | None = None
        self._network_consent_action: Callable[[], None] | None = None
        # "Load product from URL" prompt (imports a .knxprod / OpenKNX release / product XML).
        self._url_prompt_requested = False
        self._url_input = ""
        # Folder picker launched from that prompt, to import every product source in a folder.
        self._url_folder_dialog: file_dialogs.SelectFolderDialog | None = None
        # In the browser UI, a pick of product files (uploaded or in the file folder) instead.
        self._url_files_dialog: file_dialogs.OpenFileDialog | None = None
        # Background import (keeps the UI responsive during the slow parse/catalog/device build).
        self._import_thread: threading.Thread | None = None
        self._import_pw: str | None = None
        self._import_needs_password = False
        self._import_needs_project_password = False
        # Generic background worker (catalog load, project open) sharing the progress modal.
        self._bg_thread: threading.Thread | None = None
        # What runs on the UI thread once no worker is left (see _after_bg).
        self._bg_followups: collections.deque[Callable[[], None]] = collections.deque()
        # Shared progress-modal state, driven by both the importer and generic background ops.
        self._progress_running = False
        self._progress_requested = False
        self._progress_started_at = 0.0
        self._progress_text = ""
        # Optional determinate progress: fraction in [0,1] (None = indeterminate animated bar) and a
        # sub-step label. Assigned from worker threads (float/str assignment is atomic under the GIL).
        self._progress_fraction: float | None = None
        self._progress_stage = ""
        # Optional explanation of the current step, wrapped under the title.
        self._progress_note = ""
        # Optional cancel action for the running background task (a Cancel button in the modal).
        self._progress_cancel: Callable[[], None] | None = None
        # Compact Project: the analysis shown for confirmation, the result shown at the end, and the
        # cancel request the worker polls before writing (worker->render handoff via the flags).
        self._compact_analysis: CompactResult | None = None
        # The project session that was analysed.
        self._compact_session = 0
        self._compact_confirm_requested = False
        self._compact_result: CompactResult | None = None
        self._compact_result_requested = False
        self._compact_cancel = False
        # Export option: leave out product data no device uses (persisted).
        self._export_remove_unused = bool(
            load_settings("app").get("export_remove_unused_products", False)
        )
        # MCP tab state (host/port for the embedded MCP server), loaded from the local config.
        _mcp_cfg = load_settings("mcp")
        self._mcp_host = str(_mcp_cfg.get("host") or "127.0.0.1")
        self._mcp_port = str(_mcp_cfg.get("port") or "8765")
        # Optional bearer token; when set, the server requires it on every request. Empty = no auth.
        self._mcp_token = str(_mcp_cfg.get("token") or "")
        # Tool discovery is stored separately from the launcher-managed server settings.
        discovery = load_settings(_MCP_TOOLS_SETTINGS).get("discovery")
        self._mcp_discovery = discovery if discovery in _MCP_DISCOVERY else "all"
        options = host.current()
        if options.mcp_managed:
            # Set up by the program that started the editor (--mcp); the token comes from
            # XKNX_MCP_AUTH_TOKEN, and nothing of it is stored.
            self._mcp_host = options.mcp_host or "127.0.0.1"
            self._mcp_port = str(options.mcp_port)
            self._mcp_token = ""
        # Why the last start failed (port in use, ...), shown with the server status until the next
        # start.
        self._mcp_error: str | None = None
        # Runs MCP tool bodies on this (imgui) thread; drained each frame in gui_menu.
        self._ui_executor = MainThreadExecutor(wake=wake_frame)
        # Transient toasts, auto-raised from warning/error log records (visible failure feedback).
        self._toasts = Toasts()
        self._toast_seen_ts = time.time()
        # Set by the export worker on success; the render loop opens a summary window with the
        # archive's details (size, counts, signing). Worker->render handoff via the request flag.
        self._export_summary: ExportResult | None = None
        self._export_summary_path = ""
        self._export_summary_schema = ""
        self._export_summary_at = ""
        self._export_summary_requested = False
        # A failed .knxproj export: (heading, reason, whether getting the certificate
        # failed). Set by the export worker; the Export Failed window shows it.
        self._export_failure: tuple[str, str, bool] | None = None
        self._export_failure_requested = False
        # The result of an export through the installed ETS, shown in its own window (not a toast).
        self._ets_result: str | None = None
        self._ets_result_requested = False
        # A one-time warning before an export signs with a placeholder key (ETS would reject the
        # signature on import). Acknowledged once per session; the deferred export is re-run then.
        self._signing_warning_acknowledged = False
        self._signing_warning_pending: (
            tuple[str, int, Callable[[str, bytes, str], bytes | None] | None] | None
        ) = None
        # The certificate signer used for the export, kept so the export-complete window can
        # re-export after removing a device whose product data is too new for the chosen ETS.
        self._export_summary_signer: (
            Callable[[str, bytes, str], bytes | None] | None
        ) = None
        # Devices (node_id, label) the summary flags as incompatible with the chosen ETS version,
        # and the project session they were exported in: their ids are only valid there.
        self._export_summary_incompat_rows: list[tuple[int, str]] = []
        self._export_summary_session = 0
        # Set by the .knxprod load worker; the render loop opens a modal message box with it so a
        # catalog import gives explicit, click-to-dismiss feedback (not just a log line). _msg holds
        # the text while the modal is open (worker->render handoff via _result, latched into _msg).
        self._knxprod_result: str | None = None
        self._knxprod_msg: str | None = None
        # A detailed product-import result rendered as a table: (header, rows). The worker sets
        # ``_import_rows_result``; the render loop latches it into ``_import_rows`` until OK.
        self._import_rows_result: tuple[str, list[_ProductRow]] | None = None
        self._import_rows: tuple[str, list[_ProductRow]] | None = None
        # The content width of the table's columns: ((rows id, font size), widths).
        self._product_widths: tuple[tuple[int, float], list[float]] = ((0, 0.0), [])
        # Lossy-import notes to show in a readable modal (set after a lossy import or before an
        # export that echoes them); rendered by _render_import_notes_modal.
        self._import_notes: list[ImportLoss] = []
        self._import_notes_intro: str = ""
        self._import_notes_requested = False
        # Set by the open/import worker when a network project is mirrored locally; the toast
        # renderer turns it into an info toast on the UI thread.
        self._mirror_notice: str | None = None
        # The opened project's file is write-protected: the note shown about it.
        self._read_only_notice: str | None = None
        self._welcome_dismissed = False  # user closed the welcome card this session
        self._about_requested = False
        # GitHub update check (best-effort, off the UI thread; see update_check.py).
        self._update_info: UpdateInfo | None = None
        # The text selected in the release notes of the update dialog (it can be copied).
        self._update_notes_selection = TextSelection("update_notes")
        self._update_prompt_requested = False
        self._update_thread: threading.Thread | None = None
        # "user"/"machine" when running from an installation of the Windows installer, which
        # updates in place (self_update.py); None opens the release page instead.
        self._update_scope = self_update.installed_scope()
        # A project passed on the command line, opened once the window is up, and the file with
        # its password (--password-file).
        self.startup_file: str | None = None
        self.startup_password_file: str | None = None
        # Whether that project was taken (_start_session), so a later one is a request of its own.
        self._session_started = False
        # A file opened from the Finder while the app runs, and the frames it still waits.
        self._finder_file: str | None = None
        # The sent file a toast said of that it waits for bus operations.
        self._file_told_waiting: str | None = None
        # Frames in a row without a task or a dialog (see _can_run_bg).
        self._idle_frames = 0
        # --no-connect: this start connects to no KNX interface, whatever the setting says.
        self.no_connect = False
        # Keeps the computer awake while bus operations run or wait (set every frame).
        self._keep_awake = KeepAwake()
        # The user wants to exit while bus operations run or wait: asked about first.
        self._exit_requested = False
        # Other editors running when this one started: asked about first (see instances.py).
        self.running_editors: list[Instance] = []
        # This editor's entry for the others, and their requests (handled on the UI thread).
        self._registry: Registry | None = None
        self._editor_requests: collections.deque[dict[str, Any]] = collections.deque()
        # A project another editor has open, and those editors: asked about before opening it.
        self._elsewhere: tuple[str, list[Instance], str | None, str | None] | None = (
            None
        )
        self._update_manual = False  # a user-triggered check also reports "up to date"
        # The dialog of a user-triggered check: "checking", "current", "failed", or None (closed).
        self._update_check_state: str | None = None
        self._update_check_error = ""
        self._update_check_open_requested = False
        # Target schema for .knxproj export. ETS 6 (project/23) is the default; ETS 5 is project/20.
        # Persisted so a chosen ETS version sticks across sessions.
        self._export_schema = export_schema()
        # The export way (sign-dialog tab) to preselect: the last one used, or an explicit General
        # choice; empty = pick by availability. Applied once when the sign dialog opens.
        _method = str(load_settings("app").get("export_method") or "")
        self._export_method = _method if _method in ("ets", "myknx", "dongle") else ""
        self._export_preselect = False
        # Command palette (Ctrl+P): fuzzy jump to devices / run actions.
        self._palette_open = False
        self._palette_query = ""
        self._palette_index = 0
        self._palette_focus = False
        # The open project's devices and group addresses in the palette, by project state.
        self._palette_project_items: tuple[tuple[int, int], list[PaletteItem]] = (
            (-1, -1),
            [],
        )

        self._project_service = ProjectService(self._catalog_service)
        # When the user last moved the mouse, clicked or typed (see note_input).
        self._last_input = 0.0
        self._project_service.ui_busy = self._ui_busy
        self._connection_service = ConnectionService(wake=wake_frame)
        self._log_service = LogService()
        self._log = Logger(self._log_service, "app")

        # Global KNX master data (mask-version default procedures): needed to resolve
        # an UNLOAD scope and default/merged load procedures during a download.
        # Failure leaves master unset: the footer omits the version, and the loader gets it
        # while the editor runs (see gui_menu), at the latest for a download that needs it.
        self._master_info: MasterDataInfo | None = None
        self._master_loader: MasterDataLoader | None = None
        try:
            self._set_master(*load_master())
        except Exception as exc:  # whatever it is, the editor starts without it
            self._log.warning(
                "KNX master data could not be loaded; until it is, some devices cannot be "
                "programmed and data point types have no names",
                error=str(exc) or type(exc).__name__,
            )
            self._master_loader = MasterDataLoader(self._set_master, self._log)
            self._connection_service.load_master = self._master_loader.load
        from editor_gui.programming_abb_ibus import restore_descriptions

        restore_descriptions(config_dir())

        self._plugin_api = PluginAPI(
            api_version=API_VERSION,
            project=self._project_service,
            catalog=self._catalog_service,
            connection=self._connection_service,
            log=self._log_service,
            notify=self._flash_toast,
            warn=self._warn_toast,
            main_thread=self._ui_executor,
            run_background=self._run_bg,
            after_background=self._after_bg,
            can_run_background=self._can_run_bg,
            request_project_password=self._ask_project_password,
            request_vd_password=self._ask_vd_password,
        )

        self._catalog_plugin = CatalogPlugin(self._plugin_api)
        self._connection_plugin = ConnectionPlugin(self._plugin_api)
        self._monitor_plugin = MonitorPlugin(self._plugin_api)
        self._keyring_plugin = KeyringPlugin(self._plugin_api)

        from editor_gui.runtime.wiring import use_project_lookups

        use_project_lookups(
            self._connection_service,
            self._project_service,
            self._keyring_plugin.service,
        )
        self._signing_plugin = SigningPlugin(self._plugin_api)
        self._recover_plugin = RecoverPlugin(self._plugin_api)
        self._home_assistant_plugin = HomeAssistantPlugin(
            self._plugin_api, self._project_service, self._monitor_plugin.service
        )
        self._health_plugin = HealthPlugin(self._plugin_api)
        # A group address Home Assistant sends to has a sender.
        self._health_plugin.service.external_senders = (
            self._home_assistant_plugin.service.senders
        )
        # So does one the Group Monitor saw written from outside the project.
        self._health_plugin.service.bus_writers = (
            self._monitor_plugin.service.group_writers
        )
        self._cockpit_plugin = CockpitPlugin(self._plugin_api)
        self._bus_diagram_plugin = BusDiagramPlugin(self._plugin_api)
        self._timeline_plugin = TimelinePlugin(
            self._plugin_api,
            get_telegrams=lambda: self._monitor_plugin.service.telegrams(limit=4000),
            get_log_state=self._monitor_plugin.service.group_log_state,
        )
        self._operations = self._plugin_api.operations = OperationsService(
            self._plugin_api
        )
        self._project_plugin = ProjectPlugin(
            self._plugin_api,
            get_selected_node_ids=lambda: [],
            export_group_addresses=self._export_ga_export,
            get_latest_value=self._monitor_plugin.service.latest_text,
            get_interfaces=lambda: [
                (
                    g.name,
                    g.ip_addr,
                    g.port,
                    str(g.individual_address) if g.individual_address else "",
                )
                for g in self._connection_plugin.gateways
                if g.supports_tunnelling
            ],
            get_configured_interfaces=lambda: [
                (c.to_parameter(), connection_label(c))
                for c in self._connection_plugin.configured_connections
            ],
        )
        self._project_plugin.show_context_help = bool(
            load_settings("app").get("show_context_help", True)
        )
        self._highlight_changes = bool(
            load_settings("app").get("highlight_changes", True)
        )
        set_highlight_changes(self._highlight_changes)
        # Device rows mark the devices commissioned with KNX Data Secure with a shield.
        set_secure_devices(
            self._project_service.secure_device_ids, lambda: S.DATA_SECURE_DEVICE
        )
        set_pending_downloads(self._project_service.pending_download_text)
        self.bottom_expanded = bool(load_settings("app").get("bottom_expanded", False))
        # The browser UI's layout for the size it is shown in (see form_factor), the usual one
        # meanwhile remembered, and since when another one would fit.
        self._form = "wide"
        self._wide_layout: dict[str, Any] = {}
        self._form_since: float | None = None
        # Panels to bring to the front once the open modal dialog is closed (see
        # _keep_dialog_open).
        self._focus_after_dialog: list[str] = []
        # The status bar's parts: whether one no longer fitted, and the room kept at the right.
        self._status_full = False
        self._status_reserved = 0.0
        # Width each menu takes in the menu bar, by its label (see gui_menu).
        self._menu_widths: dict[str, float] = {}
        # After a layout switch: the order the tabs are moved into (window ids), from the frame
        # the new layout is built until a later one.
        self._tab_order: list[str] = []
        self._tab_order_from = 0
        self._tab_order_until = 0
        # The usual layout's section sizes, measured while it had its room (a smaller browser
        # squeezes it before the layout changes).
        self._wide_ratios: dict[str, float] = {}
        self._wide_measured = 0.0
        # The sections beside the main one keep their share when the app's size changes.
        self._section_proportions = SectionProportions()
        self._stored_layout_replaced = False
        self._monitor_plugin.set_monitor_extended(self.bottom_expanded)
        self._monitor_plugin.set_layout_toggler(self._toggle_bottom_expanded)

        self._logger_plugin = LoggerPlugin(self._log_service)

        self._backups_plugin = BackupsPlugin(
            self._plugin_api,
            open_folder=self._open_folder,
            open_project=self._do_open_project,
            compare=self._project_plugin.open_project_diff,
        )
        self._project_plugin.set_show_backups(self._backups_plugin.show_window)
        self._project_plugin.group_address_extras = (
            self._home_assistant_plugin.render_group_address
        )
        self._project_plugin.suggest_tunnel_group_addresses = (
            self._home_assistant_plugin.addresses_for_tunnel
        )
        self._home_assistant_plugin.connect_like = self._connect_like_home_assistant
        # The Settings window, its pages built once (their settings read the live state).
        self._settings_page_list: list[SettingsPage] | None = None
        self._settings_window = SettingsWindow(
            self._settings_pages, nested=self._render_settings_dialogs
        )
        # A new interface language chosen in the settings, while asked whether the product
        # texts change with it.
        self._language_question: str | None = None
        self._backups_plugin.open_settings = self._settings_window.open
        self._connection_plugin.open_settings = self._settings_window.open
        self._home_assistant_plugin.open_settings = self._settings_window.open

        # Embedded MCP server: drives these same live services (no panels, so not in _plugins).
        self._mcp_plugin = McpServerPlugin(
            self._plugin_api,
            self._ui_executor.run,
            self._connection_plugin,
            self._monitor_plugin.service,
            self._keyring_plugin.service,
            self._project_plugin,
            self._backups_plugin.service,
            self._settings_window,
            self._recover_plugin.service,
            home_assistant=self._home_assistant_plugin.service,
            tool_discovery=lambda: self._mcp_discovery,
        )

        self._plugins: list[Any] = [
            self._catalog_plugin,
            self._connection_plugin,
            self._monitor_plugin,
            self._keyring_plugin,
            self._backups_plugin,
            self._signing_plugin,
            self._recover_plugin,
            self._project_plugin,
            self._cockpit_plugin,
            self._bus_diagram_plugin,
            self._timeline_plugin,
            self._health_plugin,
            self._logger_plugin,
        ]

    def setup(self) -> None:
        self._log.info("editor started", installation=self._update_scope or "none")
        if web.active_hub is None:
            # Imgui raises what it finds wrong (see draw_guard), so it neither prints it as well,
            # in every frame, nor shows its tooltip for developers. The web mode sets its own.
            io = imgui.get_io()
            io.config_error_recovery_enable_debug_log = False
            io.config_error_recovery_enable_tooltip = False
        self._apply_memory_use()
        # Programs and devices are left out of the garbage collections (see gc_pause), which
        # would otherwise stop the user interface for seconds now and then.
        keep_long_lived(True)
        # The parse cache keeps the evaluation trees too, as this code builds them.
        from editor_gui.device_snapshot import code_fingerprint

        set_tree_code(code_fingerprint())
        self._can_launch_file_dialog(show_error=False)
        # In the browser UI, notes about downloads show as this app's toasts.
        if web.active_hub is not None:
            web.active_hub.notify = self._flash_toast
            # The open project's files are not deleted from the browser.
            from editor_gui.web.files import held_open

            web.active_hub.file_in_use = lambda path: held_open(
                path,
                [self._project_service.path, self._project_service.working_path],
            )
        # Apply a previously extracted/saved signing key so exports are signed with it.
        if signing_key_store.apply_cached_key():
            self._log.info("signing key loaded")
        # Apply a previously extracted project-log (trace) key so comments decrypt on open.
        if trace_key_store.apply_cached_key():
            self._log.info("trace key loaded")
        self._register_editor()
        # Best-effort check for a newer release on GitHub (unless the user disabled it).
        if self._update_check_enabled():
            self._start_update_check(manual=False)
        # With other editors running, the user is asked first (_render_running_editors_modal).
        if not self.running_editors:
            self._start_session()

    def block_bus_writes_this_start(self) -> None:
        """``--no-bus-writes``: nothing is written to the bus until the editor ends."""
        self._connection_plugin.block_bus_writes_this_start()

    def log_frames(self) -> None:
        """``--log-frames``: every frame exchanged with the KNX interface goes into the log."""
        self._log_service.log_frames()

    def _set_master(self, master: MasterData, info: MasterDataInfo) -> None:
        """Use ``master`` everywhere: the readers take it from the connection service each time."""
        self._connection_service.master = master
        self._master_info = info
        wake_frame()

    def shutdown(self) -> None:
        self._save_layout_state()
        if self._registry is not None:
            self._registry.close()
        self._keep_awake.hold(False)
        # Stop the MCP server first so in-flight tool calls stop before the bus loop and project they
        # depend on are torn down.
        self._mcp_plugin.stop()
        self._catalog_plugin.stop_alternative()
        self._connection_plugin.shutdown()
        # Persist the group monitor while the project is still open (closing it flushes too).
        self._monitor_plugin.flush_current()
        if self._project_service.is_open:
            self._project_service.close()
        self._drop_unchanged_untitled()
        # The backup made when the project closed is written before the app ends.
        self._backups_plugin.shutdown()

    def get_all_panels(self) -> list[PanelDefinition]:
        panels: list[PanelDefinition] = []
        for plugin in self._plugins:
            panels.extend(plugin.panels)
        return panels


def _use_stored_layout(
    docking_params: hello_imgui.DockingParams, ini_path: Path
) -> None:
    """Start with the layout stored in ``ini_path`` if it has every panel, unless the layout is to
    be built anew. Left to hello_imgui, each start would build the default one: it looks for the
    panels by their whole label ("Title###name"), and imgui stores only the name."""
    condition = hello_imgui.DockingLayoutCondition
    if docking_params.layout_condition != condition.first_use_ever:
        return
    try:
        text = ini_path.read_text("utf-8", "replace")
    except OSError:
        text = ""
    stored = set(re.findall(r"^\[Window\]\[(?:.*###)?(.+)\]$", text, re.MULTILINE))
    docking_params.layout_condition = (
        condition.never
        if stored.issuperset(
            _dock_window_name(w) for w in docking_params.dockable_windows
        )
        else condition.application_start
    )


def _apply_new_layout_once(docking_params: hello_imgui.DockingParams) -> None:
    """Replace a stored layout from an older version with the current default layout. The usual
    layout a smaller one of the browser UI remembered (by panel names that may have changed) goes
    with it. The version is saved with the new layout (see KnxGuiApp._save_layout_state)."""
    data = load_settings("app")
    if data.get("layout_version") == _LAYOUT_VERSION:
        return
    docking_params.layout_condition = (
        hello_imgui.DockingLayoutCondition.application_start
    )
    data.pop("wide_layout", None)
    save_settings("app", data)


def _stored_layout_size(
    docking_params: hello_imgui.DockingParams, ini_path: Path
) -> tuple[float, float] | None:
    """The size the stored layout's sections belong to, or None if the layout is built anew."""
    if (
        docking_params.layout_condition
        == hello_imgui.DockingLayoutCondition.application_start
    ):
        return None
    return stored_dock_size(ini_path)


def create_dockable_windows(app: KnxGuiApp) -> list[hello_imgui.DockableWindow]:
    windows: list[hello_imgui.DockableWindow] = []
    for panel in app.get_all_panels():
        window = hello_imgui.DockableWindow()
        getter = _DOCK_LABELS.get(panel.name)
        title = getter() if getter is not None else panel.label
        window.label = f"{title}###{panel.name}"
        window.dock_space_name = panel.dock
        window.gui_function = panel.render
        windows.append(window)
    rank = {name: i for i, name in enumerate(_DOCK_TAB_ORDER)}
    windows.sort(key=lambda w: rank.get(_dock_window_name(w), len(_DOCK_TAB_ORDER)))
    # Each section starts on its first tab. Every window appearing takes the focus, and imgui shows
    # the focused window's tab: the last one created (the Project Log) would win its section.
    sections: set[str] = set()
    for w in windows:
        if w.dock_space_name not in sections:
            sections.add(w.dock_space_name)
            w.focus_window_at_next_frame = True
    return windows


def _detect_locale() -> str:
    import locale

    try:
        locale.setlocale(locale.LC_ALL, "")
        lang, _ = locale.getlocale()
        if lang:
            return supported(lang)
    except (ValueError, locale.Error):
        pass

    return "en"


def configure_app_window(params: hello_imgui.AppWindowParams) -> None:
    """Start maximized (fills the screen, keeps the title bar); 1280x720 when un-maximized.

    The last run's geometry is not restored: a maximized start ignores its size and position,
    and hello_imgui still scales the maximized window by the ratio of the current monitor's
    scale to the one saved at exit. Closed on a 100 % monitor and started on a 175 % one, the
    window grew 1.75 times and spread over both monitors.
    """
    params.window_title = S.APP_TITLE
    params.window_geometry.size = (1280, 720)
    params.window_geometry.window_size_state = hello_imgui.WindowSizeState.maximized
    params.restore_previous_geometry = False


def main() -> None:
    import sys

    from editor_gui import cli

    # --help only tells the arguments; nothing starts.
    if cli.wants_help(sys.argv):
        cli.show_help()
        return

    # Before anything can reach the network: the packaged app's OpenSSL points at a trust store
    # that only exists on the build machine, so fall back to the bundled certifi (see certs.py).
    ensure_ca_bundle()

    # Before spawning any external binary (file-dialog helpers, MCP subprocess): drop the frozen
    # bundle's library path so children load system libraries, not PyInstaller's bundled ones.
    _restore_subprocess_library_path()

    if "--profile" in sys.argv:
        import cProfile
        import io
        import pstats

        pr = cProfile.Profile()
        pr.enable()
        try:
            _main()
        finally:
            pr.disable()
            s = io.StringIO()
            ps = pstats.Stats(pr, stream=s).sort_stats("cumulative")
            ps.print_stats(80)
            print(s.getvalue())
        return
    _main()


def _main() -> None:
    # Where the editor runs (inside Home Assistant, an MCP server set up by its launcher).
    host.set_current(host.host_options(sys.argv))
    # Applies the OS locale, whose regional formats are used in every UI language. A persisted
    # choice (Settings > General) wins over the language of the program that started the editor
    # (Home Assistant's), and that one over the auto-detected OS language.
    os_language = _detect_locale()
    settings = load_settings("app")
    saved = settings.get("locale")
    set_locale(
        saved
        if isinstance(saved, str) and saved
        else default_locale(host.current().language, os_language)
    )
    product = settings.get("product_language")
    set_product_language(product if isinstance(product, str) else None)

    # App icon: hello_imgui loads assets/app_settings/icon.png as the window/app icon.
    hello_imgui.set_assets_folder(str(Path(__file__).parent / "assets"))

    # The catalog (and its .knxprod store next to it) lives in the local config/ folder with the
    # other runtime data, rather than cluttering the source tree.
    catalog_path = config_dir() / "catalog.xknxcatalog"
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    # Parsed product data lived in the data folder before; it belongs to the cache folder.
    move_product_cache(config_dir() / "ir_cache")
    app = KnxGuiApp(catalog_path)
    app.startup_file = startup_file(sys.argv)
    app.startup_password_file = startup_password_file(sys.argv)
    app.no_connect = no_connect(sys.argv)
    if no_bus_writes(sys.argv):
        app.block_bus_writes_this_start()
    if log_frames(sys.argv):
        app.log_frames()
    # Editors running already are offered first; --new-instance starts another without asking.
    if "--new-instance" not in sys.argv:
        app.running_editors = others()

    # Start on the Welcome screen (New / Open / Recent) unless a project is given or Open Last
    # Project on Startup is on (off by default); the recent list gives one-click access.

    runner_params = hello_imgui.RunnerParams()
    configure_app_window(runner_params.app_window_params)
    # CPU usage: this is an immediate-mode GUI, so without idling it redraws continuously and pins a
    # core. hello_imgui *does* drop to `fps_idle` after `time_active_after_last_event` seconds of no
    # input and then sleeps the thread (releasing the CPU) — but only when idling actually engages.
    # Multi-viewport (enable_viewports) keeps secondary platform windows refreshing and defeats that,
    # so we leave it off (docking still works inside the main window; panels just can't be torn out
    # into separate OS windows). fps_max still caps the active/interactive rate.
    runner_params.fps_idling.enable_idling = True
    runner_params.fps_idling.fps_idle = _FPS_IDLE  # idle refresh (Hz) once input stops
    runner_params.fps_idling.time_active_after_last_event = (
        1.0  # idle sooner after activity
    )
    runner_params.fps_idling.fps_max = 60.0
    # On the software-OpenGL compat build (Mesa on the CPU, no GPU) 60 fps of full-window redraw is
    # very expensive, so halve the interactive cap. desktop_entry sets XKNX_SOFTWARE_GL for that build.
    if os.environ.get("XKNX_SOFTWARE_GL") == "1":
        runner_params.fps_idling.fps_max = 30.0

    runner_params.imgui_window_params.default_imgui_window_type = (
        hello_imgui.DefaultImGuiWindowType.provide_full_screen_dock_space
    )
    runner_params.imgui_window_params.enable_viewports = False

    # The chosen theme is stored in the layout .ini (see below); a first start, with no .ini
    # yet, follows the system's light or dark preference.
    ini_path = config_dir() / "XKNX_Editor.ini"
    runner_params.imgui_window_params.tweaked_theme.theme = (
        hello_imgui.ImGuiTheme_.darcula_darker if ini_path.exists() else system_theme()
    )
    install_bidi()
    runner_params.callbacks.setup_imgui_style = apply_start_style
    runner_params.callbacks.load_additional_fonts = load_fonts

    runner_params.imgui_window_params.show_menu_bar = True
    runner_params.imgui_window_params.show_menu_app = False
    runner_params.imgui_window_params.show_menu_view = False
    runner_params.callbacks.show_menus = app.gui_menu

    # The app draws its own status bar (KnxGuiApp._render_status_bar), as high as its content.
    runner_params.imgui_window_params.show_status_bar = False
    runner_params.imgui_window_params.show_status_fps = False
    runner_params.imgui_window_params.remember_status_bar_settings = False

    # Keep the imgui layout .ini in the central data dir (with the JSON settings and catalog).
    runner_params.ini_folder_type = hello_imgui.IniFolderType.absolute_path
    runner_params.ini_filename = str(ini_path)
    runner_params.docking_params.docking_splits = create_docking_splits(
        app.bottom_expanded
    )
    runner_params.docking_params.dockable_windows = create_dockable_windows(app)
    _apply_new_layout_once(runner_params.docking_params)
    # Ended with a smaller layout of the browser UI: start with the usual one again.
    wide_layout = load_settings("app").get("wide_layout")
    if isinstance(wide_layout, dict):
        _restore_wide_layout(
            runner_params.docking_params, cast("dict[str, Any]", wide_layout)
        )
        runner_params.docking_params.layout_reset = False
        runner_params.docking_params.layout_condition = (
            hello_imgui.DockingLayoutCondition.application_start
        )
    _use_stored_layout(runner_params.docking_params, ini_path)

    app.start_with_stored_sections(
        _stored_layout_size(runner_params.docking_params, ini_path)
    )

    runner_params.callbacks.post_init = app.setup
    runner_params.callbacks.confirm_exit = app.confirm_exit
    dialog.nested_content = app.render_exit_modal
    runner_params.callbacks.before_exit = app.shutdown
    runner_params.callbacks.post_render_dockable_windows = app.render_overlays

    # Before each frame: the fonts follow the UI language (the Chinese or Japanese font first), and
    # the dev watchdog for uncached per-frame DB reads (set XKNX_DEBUG_DB_FRAMES=1) compares the
    # render-thread query count against the project revision and logs a warning if queries keep
    # firing while nothing changed — the signature of a panel render() that reads the DB without
    # revision caching (see the revision-cached reads in ProjectService). No cost when off.
    def pre_new_frame() -> None:
        follow_language()
        # The keyboard moves through the app as on Windows: Tab and Shift+Tab through every
        # field, Space and Enter use the one in focus, the arrow keys move through drop-down
        # lists and trees, Escape leaves them.
        imgui.get_io().config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
        app.note_input()
        app.release_unused_parameters()
        if frame_db_profiler.enabled:
            app.watch_db_frame()

    runner_params.callbacks.pre_new_frame = pre_new_frame

    # Renderer backend: default is OpenGL3. In a VM (UTM/QEMU) or on Windows-on-ARM there is no
    # working OpenGL, but Windows always has a Direct3D software rasterizer (WARP). XKNX_RENDERER
    # (or the compat build's marker, see desktop_entry) can select Direct3D 11/12 instead.
    _renderer = os.environ.get("XKNX_RENDERER", "").strip().lower()
    if _renderer in ("dx11", "directx11", "direct_x11"):
        runner_params.renderer_backend_type = hello_imgui.RendererBackendType.direct_x11
    elif _renderer in ("dx12", "directx12", "direct_x12"):
        runner_params.renderer_backend_type = hello_imgui.RendererBackendType.direct_x12

    app.protect_drawing(runner_params)

    # Browser UI (--web[=host:port]): no window, the browser draws the app.
    options = web_options(sys.argv)
    if options is not None:
        enable_web_mode(runner_params, options)
    if mac_open.supported(web=options is not None):
        mac_open.install(app.open_files)

    try:
        hello_imgui.run(runner_params)
    except (RuntimeError, SystemError) as exc:
        # hello_imgui/GLFW raise this when no OpenGL context can be created (e.g. Windows-on-ARM
        # under x64 emulation, some VMs, or a machine without an OpenGL driver): the C++ side aborts
        # with "Failed to create temporary window". Turn that into a readable message instead of a
        # raw assert traceback.
        if not _is_graphics_init_error(exc):
            raise
        _show_graphics_error(str(exc))
        raise SystemExit(1) from exc


_GRAPHICS_ERROR_MARKERS = (
    "failed to create",
    "opengl",
    "glfw",
    "wgl",
    "temporary window",
    "directx",
    "direct3d",
    "d3d",
    "renderer backend",
    "not available",
)


def _is_graphics_init_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(m in msg for m in _GRAPHICS_ERROR_MARKERS)


def _show_graphics_error(detail: str) -> None:
    """Show a readable 'graphics/OpenGL could not start' message (a Windows message box when there is
    no console; stderr + the log otherwise)."""
    title = "XKNX-Editor — graphics error"
    body = (
        "XKNX-Editor could not start because the system could not create an OpenGL window.\n\n"
        "This means there is no working OpenGL driver — common in virtual machines "
        "(UTM/QEMU/Parallels), on Windows on ARM, and over remote sessions.\n\n"
        "What helps:\n"
        "- In a VM (UTM/QEMU): the Microsoft OpenGL Compatibility Pack does NOT help, because the "
        "VM exposes no GPU to Windows. Run the XKNX-Editor installer again and select "
        "'Software rendering', which renders on the CPU without a GPU:\n"
        f"    {_INSTALLER_URL}\n"
        "  or use the portable build with software rendering:\n"
        f"    {_COMPAT_BUILD_URL}\n"
        "- On a physical Windows on ARM PC: install the 'OpenCL and OpenGL Compatibility Pack' "
        "from the Microsoft Store, then restart.\n"
        "- Otherwise update your graphics driver, or run on a machine with a GPU.\n\n"
        f"Technical detail: {detail}"
    )
    import contextlib

    with contextlib.suppress(Exception):
        print(f"{title}\n{body}", file=sys.stderr)
    if sys.platform == "win32":
        with contextlib.suppress(Exception):
            import ctypes

            # MB_OK | MB_ICONERROR, works without a console window.
            ctypes.windll.user32.MessageBoxW(None, body, title, 0x10)  # type: ignore[attr-defined]


if __name__ == "__main__":
    main()
