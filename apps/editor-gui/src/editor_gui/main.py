import collections as collections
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
import threading as threading
import time as time
import unicodedata as unicodedata
from collections.abc import Callable as Callable
from collections.abc import Generator as Generator
from collections.abc import Sequence as Sequence
from dataclasses import dataclass as dataclass
from datetime import datetime as datetime
from functools import partial as partial
from pathlib import Path
from typing import Any as Any
from typing import cast

import imgui_bundle._patch_runners_add_save_screenshot_param as _screenshot_patch

_screenshot_patch._get_caller_filename = lambda depth: ""  # type: ignore[assignment]

from imgui_bundle import hello_imgui, imgui
from sqlalchemy.exc import SQLAlchemyError as SQLAlchemyError
from sqlalchemy.orm import Session as Session

from editor_gui import (
    file_dialogs as file_dialogs,
)
from editor_gui import (
    host,
    mac_open,
    start_options,
)
from editor_gui import (
    web as web,
)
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
from editor_gui.app.minimized import draw_while_minimized
from editor_gui.app.open_edits import OpenEditsMixin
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
from editor_gui.app.wiring import PROJECT_S as PROJECT_S
from editor_gui.app.wiring import WiringMixin
from editor_gui.app.wiring import configure_app_window as configure_app_window
from editor_gui.app.wiring import create_dockable_windows as create_dockable_windows
from editor_gui.app.wiring import (
    load_myknx_oauth_credentials as load_myknx_oauth_credentials,
)
from editor_gui.app.wiring import signing_key_store as signing_key_store
from editor_gui.app.wiring import trace_key_store as trace_key_store
from editor_gui.certs import ensure_ca_bundle
from editor_gui.dock_menus import render_section_menus as render_section_menus
from editor_gui.dock_proportions import SectionProportions as SectionProportions
from editor_gui.dock_proportions import stored_dock_size
from editor_gui.download_copies import remove_leftovers
from editor_gui.draw_guard import protect_drawing as protect_drawing
from editor_gui.keep_awake import KeepAwake as KeepAwake
from editor_gui.os_open import open_url as open_url
from editor_gui.plugins.backups import BackupsPlugin as BackupsPlugin
from editor_gui.plugins.bus_diagram import BusDiagramPlugin as BusDiagramPlugin
from editor_gui.plugins.catalog import CatalogPlugin as CatalogPlugin
from editor_gui.plugins.cockpit.plugin import CockpitPlugin as CockpitPlugin
from editor_gui.plugins.connection.configured_ui import (
    connection_label as connection_label,
)
from editor_gui.plugins.connection.plugin import ConnectionPlugin as ConnectionPlugin
from editor_gui.plugins.connection.plugin import (
    parse_connection_type as parse_connection_type,
)
from editor_gui.plugins.health import HealthPlugin as HealthPlugin
from editor_gui.plugins.home_assistant.plugin import (
    HomeAssistantPlugin as HomeAssistantPlugin,
)
from editor_gui.plugins.keyring import KeyringPlugin as KeyringPlugin
from editor_gui.plugins.logger import LoggerPlugin as LoggerPlugin
from editor_gui.plugins.monitor import MonitorPlugin as MonitorPlugin
from editor_gui.plugins.project import ProjectPlugin as ProjectPlugin
from editor_gui.plugins.project.ui.program_queue import (
    operation_status as operation_status,
)
from editor_gui.plugins.recover.plugin import RecoverPlugin as RecoverPlugin
from editor_gui.plugins.signing.plugin import SigningPlugin as SigningPlugin
from editor_gui.plugins.timeline import TimelinePlugin as TimelinePlugin
from editor_gui.portal_save import PortalSaveDialog as PortalSaveDialog
from editor_gui.settings_window import SettingsWindow as SettingsWindow
from editor_gui.strings import S as S
from editor_gui.strings import get_locale as get_locale
from editor_gui.strings import set_locale
from editor_gui.theme import (
    FontScaleSlider as FontScaleSlider,
)
from editor_gui.theme import (
    ThemeWindow as ThemeWindow,
)
from editor_gui.theme import (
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
from editor_gui.web import enable_web_mode, web_options
from editor_gui.web import wake_frame as wake_frame
from editor_gui.widgets import dialog
from editor_gui.widgets.bidi import install as install_bidi
from editor_gui.widgets.checkbox import checkbox as checkbox
from editor_gui.widgets.checkbox import radio_button as radio_button
from editor_gui.widgets.combo import begin_combo as begin_combo
from editor_gui.widgets.combo import end_combo as end_combo
from editor_gui.widgets.description import (
    set_pending_downloads as set_pending_downloads,
)
from editor_gui.widgets.description import set_secure_devices as set_secure_devices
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
from editor_gui.widgets.parameter_widgets import (
    set_highlight_changes as set_highlight_changes,
)
from editor_gui.widgets.password_form import NewPasswordForm as NewPasswordForm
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
from editor_gui.widgets.text_selection import TextSelection as TextSelection
from editor_gui.widgets.text_util import fit_text as fit_text
from editor_gui.widgets.text_util import human_size as human_size
from editor_gui.widgets.text_util import text_clipped_tooltip as text_clipped_tooltip
from editor_gui.widgets.toasts import Toasts as Toasts
from editor_gui.widgets.toasts import log_toast as log_toast
from editor_gui.widgets.tree import collapsing_header as collapsing_header
from editor_gui.window_title import bring_to_front as bring_to_front
from editor_gui.window_title import set_window_title as set_window_title
from editor_gui.window_title import wake as wake
from xknxeditor.app import (
    __version__ as __version__,
)
from xknxeditor.app import (
    build_info as build_info,
)
from xknxeditor.app import (
    feedback as feedback,
)
from xknxeditor.app import (
    self_update as self_update,
)
from xknxeditor.app.cache import (
    cache_dir as cache_dir,
)
from xknxeditor.app.cache import (
    cache_has_files as cache_has_files,
)
from xknxeditor.app.cache import (
    cache_size as cache_size,
)
from xknxeditor.app.cache import (
    clear_cache as clear_cache,
)
from xknxeditor.app.cache import (
    remove_old_product_cache,
)
from xknxeditor.app.device import device_label as device_label
from xknxeditor.app.export_snapshot import OtherProjectOpen as OtherProjectOpen
from xknxeditor.app.export_snapshot import capture_export as capture_export
from xknxeditor.app.import_note_texts import note_text as note_text
from xknxeditor.app.import_note_texts import notes_intro as notes_intro
from xknxeditor.app.import_note_texts import notes_title as notes_title
from xknxeditor.app.instances import (
    BROWSER as BROWSER,
)
from xknxeditor.app.instances import (
    DESKTOP as DESKTOP,
)
from xknxeditor.app.instances import (
    Instance as Instance,
)
from xknxeditor.app.instances import (
    Registry as Registry,
)
from xknxeditor.app.instances import (
    allow_foreground as allow_foreground,
)
from xknxeditor.app.instances import (
    others,
)
from xknxeditor.app.instances import (
    request as request,
)
from xknxeditor.app.instances import (
    same_file as same_file,
)
from xknxeditor.app.instances import (
    with_project as with_project,
)
from xknxeditor.app.languages import (
    LANGUAGES as LANGUAGES,
)
from xknxeditor.app.languages import (
    PRODUCT_LANGUAGES as PRODUCT_LANGUAGES,
)
from xknxeditor.app.languages import (
    chosen_product_language as chosen_product_language,
)
from xknxeditor.app.languages import (
    culture as culture,
)
from xknxeditor.app.languages import (
    default_locale,
    set_product_language,
    supported,
)
from xknxeditor.app.languages import (
    plugin_language as plugin_language,
)
from xknxeditor.app.languages import (
    product_language as product_language,
)
from xknxeditor.app.languages import (
    product_text_languages as product_text_languages,
)
from xknxeditor.app.local_time import MISSING as MISSING
from xknxeditor.app.local_time import date_text as date_text
from xknxeditor.app.local_time import date_time_text as date_time_text
from xknxeditor.app.local_time import iso_date_text as iso_date_text
from xknxeditor.app.log_file import log_dir as log_dir
from xknxeditor.app.master_data import (
    MasterDataInfo as MasterDataInfo,
)
from xknxeditor.app.master_data import (
    master_xml_bytes as master_xml_bytes,
)
from xknxeditor.app.plugins.base import Logger as Logger
from xknxeditor.app.plugins.base import PanelDefinition as PanelDefinition
from xknxeditor.app.plugins.monitor import persistence as persistence
from xknxeditor.app.plugins.project.knxproj_manufacturer import (
    catalog_export_sources as catalog_export_sources,
)
from xknxeditor.app.plugins.project.knxproj_manufacturer import (
    collect_manufacturer_bundle as collect_manufacturer_bundle,
)
from xknxeditor.app.plugins.project.local_copy import Choice as Choice
from xknxeditor.app.plugins.project.local_copy import (
    LocalCopyConflict as LocalCopyConflict,
)
from xknxeditor.app.plugins.project.plugin_export import (
    binary_data_for_export as binary_data_for_export,
)
from xknxeditor.app.plugins.project.program_queue import (
    operations_pending as operations_pending,
)
from xknxeditor.app.plugins.project.schema_products import (
    devices_of_manufacturers as devices_of_manufacturers,
)
from xknxeditor.app.plugins.project.space_text import space_type_name as space_type_name
from xknxeditor.app.ports import PortInUseError as PortInUseError
from xknxeditor.app.runtime import RuntimeHooks as RuntimeHooks
from xknxeditor.app.runtime import build_runtime as build_runtime
from xknxeditor.app.settings import config_dir, load_settings, save_settings
from xknxeditor.app.settings import export_schema as export_schema
from xknxeditor.app.settings_model import Setting as Setting
from xknxeditor.app.settings_model import SettingsPage as SettingsPage
from xknxeditor.app.settings_model import matches as matches
from xknxeditor.app.update_check import (
    ReleaseAsset as ReleaseAsset,
)
from xknxeditor.app.update_check import (
    UpdateCheckError as UpdateCheckError,
)
from xknxeditor.app.update_check import (
    UpdateInfo as UpdateInfo,
)
from xknxeditor.app.update_check import (
    fetch_update as fetch_update,
)
from xknxeditor.catalog import ProductSummary as ProductSummary
from xknxeditor.prod import MasterData as MasterData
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
from xknxeditor.prod.gc_pause import keep_long_lived as keep_long_lived
from xknxeditor.prod.parse_cache import set_tree_code as set_tree_code
from xknxeditor.proj import (
    MYKNX_DLL_NAME as MYKNX_DLL_NAME,
)
from xknxeditor.proj import (
    CompactCancelled as CompactCancelled,
)
from xknxeditor.proj import (
    CompactResult as CompactResult,
)
from xknxeditor.proj import (
    EtsDetection as EtsDetection,
)
from xknxeditor.proj import (
    EtsExportError as EtsExportError,
)
from xknxeditor.proj import (
    EtsInstall as EtsInstall,
)
from xknxeditor.proj import (
    ExportCancelled as ExportCancelled,
)
from xknxeditor.proj import (
    ExportResult as ExportResult,
)
from xknxeditor.proj import (
    InvalidProjectPassword as InvalidProjectPassword,
)
from xknxeditor.proj import (
    MyKnxError as MyKnxError,
)
from xknxeditor.proj import (
    MyKnxSession as MyKnxSession,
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
from xknxeditor.proj.core import project_store as project_store
from xknxeditor.proj.core.addressing import GroupAddressStyle as GroupAddressStyle
from xknxeditor.proj.core.ga_export import CSV_LAYOUTS as CSV_LAYOUTS
from xknxeditor.proj.core.ga_export import CSV_SEPARATORS as CSV_SEPARATORS
from xknxeditor.proj.core.ga_export import GaCsvExport as GaCsvExport
from xknxeditor.proj.core.import_notes import ImportLoss as ImportLoss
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
from xknxeditor.proj.core.repeat_index_cache import (
    repeat_index_cache as repeat_index_cache,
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


def frame_rate_limit() -> float:
    """The most frames per second drawn while the user works.

    60, and half of it on the software-OpenGL compat build (Mesa on the CPU, no GPU), where redrawing
    the full window is very expensive. desktop_entry sets XKNX_SOFTWARE_GL for that build.

    hello_imgui sleeps between the frames to keep the limit, and on Windows a sleep ends with a tick
    of the system timer, every 15.6 ms. The 16.7 ms of 60 fps just miss one tick and take two: 32 fps
    (30 fps take three: 21). A limit a little higher ends with the tick before, at 64 and 32 fps."""
    software = os.environ.get("XKNX_SOFTWARE_GL") == "1"
    if sys.platform == "win32":
        return 34.0 if software else 70.0
    return 30.0 if software else 60.0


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
    OpenEditsMixin,
    UpdatesMixin,
    MenusMixin,
    FrameMixin,
    LayoutMixin,
    SettingsPagesMixin,
    PaletteMixin,
    LanguageMixin,
    WiringMixin,
    Declared,
):
    pass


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


def set_anti_aliasing(options: hello_imgui.OpenGlOptions) -> None:
    """Switch the anti-aliasing of the whole window off on the software-OpenGL compat build (Mesa on
    the CPU, no GPU). hello_imgui asks for 8 samples per pixel, which take the CPU six times as long
    as one: 100 ms instead of 16 ms for a frame. ImGui smooths its text and lines itself."""
    if os.environ.get("XKNX_SOFTWARE_GL") == "1":
        options.anti_aliasing_samples = 0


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


# Read at the import: started with ``-m``, the module has no __file__ later (see the end).
_ASSETS = Path(__file__).parent / "assets"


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
    # What is not understood is left out here and told once the log is there.
    arguments = start_options.check(sys.argv)
    argv = arguments.argv
    # Where the editor runs (inside Home Assistant, an MCP server set up by its launcher).
    host.set_current(host.host_options(argv))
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
    hello_imgui.set_assets_folder(str(_ASSETS))

    # The catalog (and its .knxprod store next to it) lives in the local config/ folder with the
    # other runtime data, rather than cluttering the source tree.
    catalog_path = config_dir() / "catalog.xknxcatalog"
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    # Parsed product data was kept in the data folder before, now in the cache folder.
    remove_old_product_cache(config_dir() / "ir_cache")
    app = KnxGuiApp(catalog_path)
    app.tell_start_options(arguments.messages)
    app.startup_file = startup_file(argv)
    app.startup_password_file = startup_password_file(argv)
    app.no_connect = no_connect(argv)
    if no_bus_writes(argv):
        app.block_bus_writes_this_start()
    if log_frames(argv):
        app.log_frames()
    # Editors running already are offered first; --new-instance starts another without asking.
    if "--new-instance" not in argv:
        app.running_editors = others()
    # Beside the start: a copy of a large project takes a moment to delete.
    threading.Thread(target=remove_leftovers, name="left-copies", daemon=True).start()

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
    runner_params.fps_idling.fps_max = frame_rate_limit()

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
        app.begin_frame()
        if frame_db_profiler.enabled:
            app.watch_db_frame()
        app.hold_input_back()

    runner_params.callbacks.pre_new_frame = pre_new_frame
    runner_params.callbacks.post_new_frame = app.return_held_input

    # Renderer backend: default is OpenGL3. In a VM (UTM/QEMU) or on Windows-on-ARM there is no
    # working OpenGL, but Windows always has a Direct3D software rasterizer (WARP). XKNX_RENDERER
    # (or the compat build's marker, see desktop_entry) can select Direct3D 11/12 instead.
    _renderer = os.environ.get("XKNX_RENDERER", "").strip().lower()
    if _renderer in ("dx11", "directx11", "direct_x11"):
        runner_params.renderer_backend_type = hello_imgui.RendererBackendType.direct_x11
    elif _renderer in ("dx12", "directx12", "direct_x12"):
        runner_params.renderer_backend_type = hello_imgui.RendererBackendType.direct_x12

    set_anti_aliasing(runner_params.renderer_backend_options.open_gl_options)

    app.protect_drawing(runner_params)

    # Browser UI (--web[=host:port]): no window, the browser draws the app.
    options = web_options(argv)
    if options is not None:
        enable_web_mode(runner_params, options)
    else:
        draw_while_minimized(runner_params)
    feedback.context = feedback.ReportContext(
        browser=web.active_hub is not None, home_assistant=host.home_assistant()
    )
    if mac_open.supported(web=options is not None):
        mac_open.install(app.open_files, arguments.left_out)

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
    # Started with ``python -m editor_gui.main`` (Docker, Home Assistant). Every helper process that
    # parses product data would import the program's start module again, found by these two names:
    # the whole user interface, 3 s and 175 MB for each. They need nothing of it.
    __spec__ = None
    __file__ = None  # pyright: ignore[reportAssignmentType]
    main()
