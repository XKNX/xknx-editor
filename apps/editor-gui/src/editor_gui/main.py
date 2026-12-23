import collections
import contextlib
import functools
import gc
import hashlib

# The imports below make some 350,000 objects that stay as long as the program does: without the
# collector, which would look at them again and again meanwhile, they take a tenth less time.
_collecting = gc.isenabled()
gc.disable()

import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, cast

import imgui_bundle._patch_runners_add_save_screenshot_param as _screenshot_patch

_screenshot_patch._get_caller_filename = lambda depth: ""  # type: ignore[assignment]

from imgui_bundle import hello_imgui, imgui
from imgui_bundle import portable_file_dialogs as pfd
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from editor_gui import (
    __version__,
    build_info,
    feedback,
    file_dialogs,
    host,
    mac_open,
    self_update,
    web,
)
from editor_gui import signing_key as signing_key_store
from editor_gui import trace_key as trace_key_store
from editor_gui.cache import (
    cache_dir,
    cache_has_files,
    cache_size,
    clear_cache,
    move_product_cache,
    product_cache_dir,
)
from editor_gui.certs import ensure_ca_bundle
from editor_gui.concurrency import MainThreadExecutor
from editor_gui.device import device_label
from editor_gui.dock_menus import render_section_menus
from editor_gui.dock_proportions import SectionProportions, stored_dock_size
from editor_gui.draw_guard import protect_drawing
from editor_gui.export_snapshot import OtherProjectOpen, capture_export
from editor_gui.instances import (
    BROWSER,
    DESKTOP,
    Instance,
    Registry,
    allow_foreground,
    others,
    request,
    same_file,
    with_project,
)
from editor_gui.keep_awake import KeepAwake
from editor_gui.languages import (
    LANGUAGES,
    PRODUCT_LANGUAGES,
    chosen_product_language,
    culture,
    default_locale,
    plugin_language,
    product_language,
    product_text_languages,
    set_product_language,
    supported,
)
from editor_gui.local_time import MISSING, date_text, date_time_text, iso_date_text
from editor_gui.log_file import log_dir
from editor_gui.master_data import (
    MasterDataInfo,
    MasterDataLoader,
    load_master,
    master_xml_bytes,
)
from editor_gui.myknx_oauth import (
    load_cached_credentials as load_myknx_oauth_credentials,
)
from editor_gui.myknx_oauth import (
    resolve_credentials as resolve_oauth_credentials,
)
from editor_gui.myknx_oauth import (
    save_credentials as save_myknx_oauth_credentials,
)
from editor_gui.os_open import open_url
from editor_gui.plugins.backups import BackupsPlugin
from editor_gui.plugins.backups.plugin import SETTINGS_PAGE as BACKUPS_SETTINGS_PAGE
from editor_gui.plugins.base import API_VERSION, Logger, PanelDefinition, PluginAPI
from editor_gui.plugins.bus_diagram import BusDiagramPlugin
from editor_gui.plugins.catalog import CatalogPlugin, CatalogService
from editor_gui.plugins.cockpit import CockpitPlugin
from editor_gui.plugins.connection.configured_ui import connection_label
from editor_gui.plugins.connection.plugin import (
    SETTINGS_PAGE as CONNECTION_SETTINGS_PAGE,
)
from editor_gui.plugins.connection.plugin import ConnectionPlugin, parse_connection_type
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.connection.strings import S as _connection_strings
from editor_gui.plugins.health import HealthPlugin
from editor_gui.plugins.home_assistant.plugin import (
    SETTINGS_PAGE as HOME_ASSISTANT_SETTINGS_PAGE,
)
from editor_gui.plugins.home_assistant.plugin import HomeAssistantPlugin
from editor_gui.plugins.home_assistant.strings import S as _home_assistant_strings
from editor_gui.plugins.keyring import KeyringPlugin
from editor_gui.plugins.logger import LoggerPlugin, LogService
from editor_gui.plugins.mcp import McpServerPlugin
from editor_gui.plugins.mcp.plugin import advertise_url as _mcp_advertise_url
from editor_gui.plugins.monitor import MonitorPlugin, persistence
from editor_gui.plugins.project import ProjectPlugin, ProjectService
from editor_gui.plugins.project.knxproj_manufacturer import (
    catalog_export_sources,
    collect_manufacturer_bundle,
)
from editor_gui.plugins.project.local_copy import Choice, LocalCopyConflict
from editor_gui.plugins.project.operations_service import OperationsService
from editor_gui.plugins.project.plugin_export import binary_data_for_export
from editor_gui.plugins.project.program_queue import operations_pending
from editor_gui.plugins.project.schema_products import devices_of_manufacturers
from editor_gui.plugins.project.space_text import space_type_name
from editor_gui.plugins.project.strings import S as PROJECT_S
from editor_gui.plugins.project.ui.program_queue import operation_status
from editor_gui.plugins.recover import RecoverPlugin
from editor_gui.plugins.signing import SigningPlugin
from editor_gui.plugins.timeline import TimelinePlugin
from editor_gui.portal_save import PortalSaveDialog
from editor_gui.ports import PortInUseError
from editor_gui.settings import config_dir, export_schema, load_settings, save_settings
from editor_gui.settings_model import Setting, SettingsPage, matches
from editor_gui.settings_window import SettingsWindow
from editor_gui.strings import S, get_locale, set_locale
from editor_gui.theme import (
    FontScaleSlider,
    ThemeWindow,
    apply_start_style,
    apply_theme,
    status_color,
    system_theme,
    theme_menu_groups,
)
from editor_gui.update_check import (
    ReleaseAsset,
    UpdateCheckError,
    UpdateInfo,
    fetch_update,
)
from editor_gui.web import enable_web_mode, wake_frame, web_options
from editor_gui.widgets import dialog
from editor_gui.widgets.bidi import install as install_bidi
from editor_gui.widgets.checkbox import checkbox, radio_button
from editor_gui.widgets.combo import begin_combo, end_combo
from editor_gui.widgets.description import set_pending_downloads, set_secure_devices
from editor_gui.widgets.dialog import (
    begin_dialog,
    closed_from_tab,
    dialog_buttons,
    dialog_room,
    end_dialog,
    floating_window_border,
    focus_when_appearing,
    follow_screen,
    outlined_tabs,
    screen_room,
    tab_page,
)
from editor_gui.widgets.dpi import px, px_vec2
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.fonts import (
    fitted_heading,
    follow_language,
    heading,
    load_fonts,
)
from editor_gui.widgets.icon_button import (
    ICON_COPY,
    copy_button,
    icon_button_width,
    text_with_copy_button,
)
from editor_gui.widgets.markdown import COMPACT as COMPACT_MARKDOWN
from editor_gui.widgets.markdown import render_markdown
from editor_gui.widgets.parameter_widgets import set_highlight_changes
from editor_gui.widgets.password_form import NewPasswordForm
from editor_gui.widgets.spinner import busy_bar
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    reset_all_tables,
    text_table_height,
)
from editor_gui.widgets.tabs import begin_tab_bar
from editor_gui.widgets.text_selection import TextSelection
from editor_gui.widgets.text_util import fit_text, human_size, text_clipped_tooltip
from editor_gui.widgets.toasts import Toasts, log_toast
from editor_gui.widgets.tree import collapsing_header
from editor_gui.window_title import bring_to_front, set_window_title, wake
from xknxeditor.catalog import ProductSummary
from xknxeditor.prod import MasterData
from xknxeditor.prod.app_id import parse_app_id
from xknxeditor.prod.errors import (
    ArchiveError,
    ImportCancelled,
    PasswordRequired,
    check_cancelled,
)
from xknxeditor.prod.gc_pause import keep_long_lived
from xknxeditor.prod.parse_cache import set_tree_code
from xknxeditor.proj import (
    MYKNX_DLL_NAME,
    CompactCancelled,
    CompactResult,
    EtsDetection,
    EtsExportError,
    EtsInstall,
    ExportCancelled,
    ExportResult,
    InvalidProjectPassword,
    MyKnxError,
    MyKnxSession,
    ProjectPasswordRequired,
    ProjectStorageError,
    ProjectWriteError,
    default_myknx_dll_path,
    detect_local_ets,
    ets5_local_sign,
    ets_local_sign,
    export_knxproj,
    extract_oauth_credentials,
    fetch_myknx_products,
    myknx_certificate_signer,
    session_certificate_signer,
    session_products,
    signing_key_is_placeholder,
)
from xknxeditor.proj.core import import_notes, project_store
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.ga_export import CSV_LAYOUTS, CSV_SEPARATORS, GaCsvExport
from xknxeditor.proj.core.import_notes import ImportLoss
from xknxeditor.proj.core.product_data import stored_members
from xknxeditor.proj.core.product_prune import (
    STEP_DEVICES,
    STEP_MANUFACTURER,
    STEP_STORE,
    STEP_VACUUM,
)
from xknxeditor.proj.core.project_secrets import ProjectCipher
from xknxeditor.proj.core.project_store_serialize import (
    next_free_pid,
    store_pid_exists,
    unzip_members,
    write_project_store,
)
from xknxeditor.proj.db import frame_db_profiler, make_engine, url_for
from xknxeditor.proj.models import Installation, Project

if _collecting:
    gc.enable()

_REPO_URL = "https://github.com/xknx/xknx-editor"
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
_LINUX_FILE_DIALOG_HELPERS = ("zenity", "kdialog", "matedialog", "qarma")


def _find_linux_file_dialog_helper(path: str | None = None) -> str | None:
    """Return the first portable-file-dialog helper available on ``path``."""
    return next(
        (
            helper
            for helper in _LINUX_FILE_DIALOG_HELPERS
            if shutil.which(helper, path=path)
        ),
        None,
    )


def _any_popup_open() -> bool:
    """Whether a popup or dialog is open now."""
    return imgui.is_popup_open("", imgui.PopupFlags_.any_popup_id)


# The part of the exit question's title that stays the same in every language.
_EXIT_QUESTION = "###exit-pending"


def _keep_popup_open(title: str) -> bool:
    """Open the dialog ``title``, and again when another one has closed it: for a question that
    has to be answered. ``False`` while another popup is open, which this one would close."""
    if imgui.is_popup_open(title):
        return True
    if imgui.is_popup_open("", imgui.PopupFlags_.any_popup):
        return False
    imgui.open_popup(title)
    return True


def _in_topmost_dialog(but: str) -> bool:
    """Whether a dialog opened now goes on top of all others: in the topmost open one, or outside
    any while none is open (not in one that closes in this frame). Never while the dialog whose
    title ends with ``but`` is open."""
    context = imgui.get_current_context()
    top = imgui.internal.get_top_most_popup_modal()
    # The bindings type it as non-optional, but it is None without a modal dialog.
    if top is None:  # pyright: ignore[reportUnnecessaryComparison]
        return len(context.begin_popup_stack) == 0
    return (
        not top.name.endswith(but)
        and imgui.internal.get_current_window().id_ == top.id_
    )


def window_title(name: str, path: Path | None) -> str:
    """The window title of a project named ``name`` in the file ``path``: its name, followed by
    the file name when that is not the name, so a file renamed or saved under another name shows
    which one is open; the file name alone for a project without a name."""
    file = path.name if path is not None else ""
    if not name:
        name, file = (path.stem if path is not None else ""), ""
    elif path is not None and path.stem == name:
        file = ""
    if not name:
        return S.APP_TITLE
    if file:
        return S.WINDOW_TITLE_FILE.format(project=name, file=file, app=S.APP_TITLE)
    return S.WINDOW_TITLE.format(project=name, app=S.APP_TITLE)


def _file_digest(path: Path) -> bytes:
    return hashlib.sha256(path.read_bytes()).digest()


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


def writes_note(running: list[Instance], blocked_here: bool) -> str | None:
    """What the dialog at a start while ``running`` editors run says about bus writes: that this
    one writes to the bus (``blocked_here`` False) while one of them blocks them, as a start from
    the Start menu has no --no-bus-writes; else nothing."""
    if blocked_here or not any(other.bus_writes_blocked for other in running):
        return None
    return S.EDITOR_WRITES_NOT_BLOCKED


def log_frames(argv: list[str]) -> bool:
    """Whether ``--log-frames`` logs every frame exchanged with the KNX interface, raw."""
    return "--log-frames" in argv[1:]


def no_connect(argv: list[str]) -> bool:
    """Whether ``--no-connect`` asks this start to connect to no KNX interface, whatever the
    setting Connect at Startup says."""
    return "--no-connect" in argv[1:]


# The password of the project given on the command line, without --password-file.
PROJECT_PASSWORD_ENV = "XKNX_PROJECT_PASSWORD"


def startup_password_file(argv: list[str]) -> str | None:
    """The file ``--password-file=FILE`` names, as an absolute path: its first line is the
    password of the project given on the command line."""
    for arg in argv[1:]:
        if arg.startswith("--password-file="):
            value = arg.partition("=")[2]
            return os.path.abspath(value) if value else None
    return None


def read_password_file(path: str) -> str | None:
    """The first line of the file at ``path`` (a byte order mark, as Windows editors write, left
    out); None when it is empty. Raises OSError when it cannot be read."""
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    return lines[0] if lines and lines[0] else None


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


def _linux_display_env() -> dict[str, str]:
    """Snapshot the display/sandbox variables that decide whether a file-dialog helper can show a
    window. A helper present on PATH but unable to reach a display server returns no selection, which
    looks like 'nothing happens'; logging this on an empty result pins the cause without a repro."""
    return {
        "helper": _find_linux_file_dialog_helper() or "none",
        "session_type": os.environ.get("XDG_SESSION_TYPE", ""),
        "display": os.environ.get("DISPLAY", ""),
        "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
        "flatpak": os.environ.get("FLATPAK_ID", ""),
        "snap": os.environ.get("SNAP", ""),
        "appimage": os.environ.get("APPIMAGE", ""),
    }


def _github_release_api_url(url: str) -> str | None:
    """Map a GitHub *release page* URL to the REST API endpoint for that release, or ``None`` if the
    URL is not a GitHub release page (a direct asset URL / non-GitHub URL is returned unchanged by
    the caller). Handles ``/releases/tag/<tag>``, ``/releases/latest``, ``/releases`` and a bare
    ``owner/repo`` URL (both resolve to the latest release)."""

    m = re.match(r"^https?://github\.com/([^/]+)/([^/]+)/releases/tag/([^/?#]+)", url)
    if m:
        owner, repo, tag = m.groups()
        return f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}"
    m = re.match(
        r"^https?://github\.com/([^/]+)/([^/]+)(?:/releases(?:/latest)?)?/?(?:[?#].*)?$",
        url,
    )
    if m and "/releases/download/" not in url:
        owner, repo = m.group(1), m.group(2)
        return f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
    return None


def _pick_release_asset(assets: list[dict[str, str]]) -> str:
    """Choose the importable asset's download URL from a GitHub release's assets. Prefers a
    ``.knxprod``, else a ``.zip``. Raises when there is none, or several to choose between (so the
    user pastes the specific asset link)."""
    candidates = [a for a in assets if a["name"].lower().endswith(".knxprod")] or [
        a for a in assets if a["name"].lower().endswith(".zip")
    ]
    if not candidates:
        raise ValueError("release has no .knxprod or .zip asset")
    if len(candidates) > 1:
        names = ", ".join(a["name"] for a in candidates)
        raise ValueError(
            f"release has several assets ({names}); paste the direct link to the one you want"
        )
    return candidates[0]["browser_download_url"]


def _import_summary(count: int, new: int, name: str) -> str:
    """The line above the imported product versions: how many there are and how many are new."""
    if new == count:
        return S.KNXPROD_IMPORT_ALL_NEW(count).format(count=count, name=name)
    if new == 0:
        return S.KNXPROD_IMPORT_NONE_NEW(count).format(count=count, name=name)
    return S.KNXPROD_IMPORT_SOME_NEW.format(
        versions=S.KNXPROD_IMPORT_VERSIONS(count).format(count=count),
        name=name,
        new=S.KNXPROD_IMPORT_NEW_OF_THEM(new).format(count=new),
    )


def _resolve_download_url(url: str, *, timeout: float = 30.0) -> str:
    """Resolve a GitHub release *page* URL to its asset download URL; pass any other URL through."""
    api_url = _github_release_api_url(url)
    if api_url is None:
        return url
    import json
    import urllib.request

    req = urllib.request.Request(
        api_url,
        headers={"User-Agent": "xknx-editor", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        release = json.loads(resp.read())
    return _pick_release_asset(release.get("assets", []))


# Bytes a product download reads at a time, between looks whether it was cancelled.
_DOWNLOAD_CHUNK = 256 * 1024


def _download_bytes(
    url: str,
    *,
    timeout: float = 60.0,
    max_bytes: int = 200 * 1024 * 1024,
    cancel: threading.Event | None = None,
) -> bytes:
    """Download ``url`` to bytes. Only http(s) is allowed; the response is capped at ``max_bytes``
    (OpenKNX release ZIPs are a few MB). Follows redirects (GitHub release assets redirect to a CDN).
    Setting ``cancel`` stops the download with ``ImportCancelled``."""
    import urllib.request
    from urllib.parse import urlparse

    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError("only http(s) URLs are supported")
    req = urllib.request.Request(url, headers={"User-Agent": "xknx-editor"})
    data = bytearray()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        while len(data) <= max_bytes:
            check_cancelled(cancel)
            chunk = resp.read(min(_DOWNLOAD_CHUNK, max_bytes + 1 - len(data)))
            if not chunk:
                break
            data += chunk
    if len(data) > max_bytes:
        raise ValueError("download exceeds the size limit")
    return bytes(data)


def _file_name(name: str) -> str:
    """``name`` usable as a file name on every operating system."""
    cleaned = "".join("_" if ch in '<>:"/\\|?*' or ord(ch) < 32 else ch for ch in name)
    return cleaned.strip().rstrip(". ")


def _link(url: str) -> None:
    """``url`` as a link that opens it, with a menu to copy it (the built-in one is untranslated).
    A URL longer than the room left on the line is shown shortened with "…"; opening, the tooltip
    and copying keep the whole URL."""
    shown = fit_text(url, imgui.get_content_region_avail().x)
    if imgui.text_link(f"{shown}###{url}"):
        open_url(url)
    if imgui.is_item_hovered():
        imgui.set_tooltip(S.LINK_OPEN.format(url=url))
    if imgui.begin_popup_context_item(f"##link_{url}"):
        if imgui.menu_item(S.LINK_COPY, "", False)[0]:
            imgui.set_clipboard_text(url)
        imgui.end_popup()


# A public reference documenting the fixed .vd archive password, shown in the password dialog.
_VD_PASSWORD_HINT_URL = "https://github.com/christoph2/knx/blob/72b6732322cc2f46df0379719148fb45210e23da/knxReTk/catalogue/vd_exporter.py#L439"


# Room at 100 % scaling above and below the status bar's text.
_STATUS_PADDING = 7.0

# Refresh rate (Hz) once input stops, and while a progress dialog shows work going on (on the
# desktop, in the browser view: as often as its animations move there, see widgets.animation).
_FPS_IDLE = 6.0
_FPS_PROGRESS = 30.0
_FPS_PROGRESS_WEB = 2.0


def progress_fps() -> float:
    """The refresh rate while a progress dialog shows work going on."""
    return _FPS_PROGRESS if web.active_hub is None else _FPS_PROGRESS_WEB


# The user counts as working in the app this long after the last input (seconds): work in the
# background that would slow the frames down waits for a pause (see ProjectService.ui_busy).
_BUSY_AFTER_INPUT = 1.0


@functools.cache
def _named_keys() -> tuple[imgui.Key, ...]:
    """Every key ImGui knows by name (keyboard, gamepad and mouse buttons)."""
    begin, end = int(imgui.Key.named_key_begin), int(imgui.Key.named_key_end)
    return tuple(imgui.Key(value) for value in range(begin, end))


def _myknx_product_name(product: dict[str, object], pid: str) -> str:
    """Best-effort human-readable name for a MyKnx product/license, else the id.

    The exact field name depends on the account's products, so try the known keys first and then
    any string-valued field whose key looks like a name/description (case-insensitive) and differs
    from the id. Returns ``pid`` when nothing usable is found (the caller renders the id alone)."""
    for key in ("name", "productName", "productType", "product_type", "description"):
        value = product.get(key)
        if isinstance(value, str) and value.strip() and value != pid:
            return value
    for key, value in product.items():
        if (
            ("name" in key.lower() or "description" in key.lower())
            and isinstance(value, str)
            and value.strip()
            and value != pid
        ):
            return value
    return pid


def _log_gl_renderer(log: Logger) -> None:
    """Query glGetString once and log the active OpenGL vendor/renderer/version.

    glGetString is a core GL 1.x entry point exported directly by the platform GL library, so no
    GL loader or extension lookup is needed. Called from post_init, where the context is current.
    Diagnostics only: any failure is swallowed so a missing/odd GL stack never blocks startup."""
    import ctypes

    gl_vendor, gl_renderer, gl_version = 0x1F00, 0x1F01, 0x1F02
    try:
        if sys.platform == "win32":
            lib = ctypes.WinDLL("opengl32")
        elif sys.platform == "darwin":
            lib = ctypes.CDLL("/System/Library/Frameworks/OpenGL.framework/OpenGL")
        else:
            lib = ctypes.CDLL("libGL.so.1")
        lib.glGetString.restype = ctypes.c_char_p
        lib.glGetString.argtypes = [ctypes.c_uint]
        vendor = lib.glGetString(gl_vendor)
        renderer = lib.glGetString(gl_renderer)
        version = lib.glGetString(gl_version)
    except Exception as exc:  # diagnostics only; never fatal
        log.debug("opengl query failed", error=str(exc))
        return

    def decode(value: bytes | None) -> str:
        return value.decode("ascii", "replace") if value else "?"

    log.info(
        "opengl",
        vendor=decode(vendor),
        renderer=decode(renderer),
        version=decode(version),
        gallium_driver=os.environ.get("GALLIUM_DRIVER", ""),
    )


@dataclass
class _ProductRow:
    """One row of the product-import result table: pre-formatted cells for one product version."""

    manufacturer: str
    product: str
    order: str
    application: str
    version: str
    mask: str
    hardware: str
    registered: str
    # Whether the import added it (else it was in the catalog already).
    new: bool = False


def _product_status(row: _ProductRow) -> str:
    """Whether the import added ``row`` or it was in the catalog already."""
    return S.KNXPROD_STATUS_NEW if row.new else S.KNXPROD_STATUS_EXISTING


def _product_columns() -> tuple[
    tuple[str, Callable[[_ProductRow], str], bool, float], ...
]:
    """The columns of the product-import table: (label, cell text, stretch, the widest a
    fixed column gets in unscaled pixels)."""
    return (
        (S.KNXPROD_COL_STATUS, _product_status, False, 0.0),
        (S.KNXPROD_COL_MANUFACTURER, lambda r: r.manufacturer, False, 170.0),
        (S.KNXPROD_COL_PRODUCT, lambda r: r.product, True, 0.0),
        (S.KNXPROD_COL_ORDER, lambda r: r.order, False, 150.0),
        (S.KNXPROD_COL_APPLICATION, lambda r: r.application, True, 0.0),
        (S.KNXPROD_COL_VERSION, lambda r: r.version, False, 70.0),
        (S.KNXPROD_COL_MASK, lambda r: r.mask, False, 90.0),
        (S.KNXPROD_COL_HARDWARE, lambda r: r.hardware, True, 0.0),
        (S.KNXPROD_COL_REGISTERED, lambda r: r.registered, False, 190.0),
    )


@dataclass(frozen=True, slots=True)
class PaletteItem:
    """A row of the command palette: what it does, where it is (a menu, the settings, a device),
    what it runs, and its shortcut."""

    label: str
    where: str
    action: Callable[[], None]
    shortcut: str = ""


def _bullet_list(list_id: str, labels: Sequence[str]) -> None:
    """A list in a dialog. Only the list scrolls when it is long: the dialog with its buttons stays
    on screen."""
    line_h = imgui.get_text_line_height_with_spacing()
    height = min(len(labels) * line_h, dialog_room(3 * line_h / px(1.0)))
    imgui.push_style_color(imgui.Col_.child_bg, imgui.ImVec4(0.0, 0.0, 0.0, 0.0))
    if imgui.begin_child(
        list_id, imgui.ImVec2(0.0, height), imgui.ChildFlags_.auto_resize_x
    ):
        for label in labels:
            imgui.bullet_text(label)
    imgui.end_child()
    imgui.pop_style_color()


class KnxGuiApp:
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
        self._finder_file_waits = 0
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
        # Data Secure: programming/testing take a device's tool key from the project, else from the
        # loaded keyring.
        self._connection_service.keyring = self._keyring_plugin.service
        self._connection_service.project_keys = self._project_service.device_keys
        self._connection_service.project_access_key = self._project_service.access_key
        self._connection_service.project_rf_domain_address = (
            self._project_service.device_rf_domain_address
        )
        self._connection_service.project_route_couplers = (
            self._project_service.route_couplers
        )
        self._connection_service.project_rf_device_modes = (
            self._project_service.rf_device_modes
        )
        self._connection_service.project_ip_domain_address = (
            self._project_service.device_ip_domain_address
        )
        self._connection_service.project_serial_number_known = (
            self._project_service.serial_number_known
        )
        self._connection_service.project_device = (
            self._project_service.find_device_by_address
        )
        # KNX IP Secure tunnels and routing, and KNX Data Secure group communication, of the
        # editor's own connection: from the project, else from the loaded keyring.
        self._connection_service.project_tunnels = self._project_service.secure_tunnels
        self._connection_service.project_backbone = (
            self._project_service.secure_backbone
        )
        self._connection_service.project_data_secure = (
            self._project_service.data_secure_tables
        )
        self._connection_service.project_secure_sender = lambda address, write: (
            self._project_service.secure_group_sender(address, write=write)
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

    def _start_session(self) -> None:
        """What a start does besides showing the app: connect, restart the MCP server, and open the
        project given on the command line."""
        # Discover KNX gateways at startup and auto-connect to the last-used (or first) one,
        # unless Connect at Startup is off or --no-connect was given.
        self._connection_plugin.skip_startup_connect = self.no_connect
        self._connection_plugin.autostart()
        # The MCP server set up by the program that started the editor, else the one that was
        # running at the last exit.
        if host.current().mcp_managed or load_settings("mcp").get("running"):
            self._start_mcp(save=False)
        self._session_started = True
        startup = self.startup_file or self._last_project_to_reopen()
        if startup is not None:
            self._do_open_project(
                startup,
                password_file=self.startup_password_file,
                password=os.environ.get(PROJECT_PASSWORD_ENV) or None,
            )

    def open_files(self, files: list[str]) -> None:
        """The Finder opens ``files`` with this app (see mac_open.py): the first one, as one project
        is open at a time. Until the session starts it is the project given at the start, later it
        is opened like another editor's request, once nothing else is in progress."""
        if not files:
            return
        if self._session_started:
            self._finder_file, self._finder_file_waits = files[0], 2
        else:
            self.startup_file = files[0]

    def _finder_file_can_open(self) -> bool:
        """Whether no task runs, no dialog waits for the user and no other editor's request is left:
        another project would take the dialog's place, or be the one saved or exported by its
        answer. Nor in the two frames before: a closed file dialog is taken in the next frame, and
        what is asked then (a password, to overwrite a file) is a popup only at its end."""
        if (
            self._bg_thread is not None
            or self._import_thread is not None
            or self._editor_requests
            or _any_popup_open()
            or file_dialogs.any_open()
        ):
            self._finder_file_waits = 2
            return False
        self._finder_file_waits -= 1
        return self._finder_file_waits < 0

    def _last_project_to_reopen(self) -> str | None:
        """The project to open at a start without one given: the most recent one, while Open
        Last Project on Startup is on, it can still be opened (``ProjectService.can_open``, like
        the normal open) and no other editor has it open. Otherwise nothing is reported at the
        start: a missing file stays in Open Recent until it is picked, and a project open in
        another editor stays there."""
        if not self._open_last_project_enabled():
            return None
        recent = self._recent_files()
        if not recent:
            return None
        if not self._project_service.can_open(Path(recent[0])):
            self._log.info("last project not found, not reopened", path=recent[0])
            return None
        if with_project(recent[0], others()):
            self._log.info(
                "last project open in another editor, not reopened", path=recent[0]
            )
            return None
        self._log.info("reopening the last project", path=recent[0])
        return recent[0]

    # --- other running editors (instances.py) -----------------------------

    def _register_editor(self) -> None:
        """Make this editor known to others started later, and answer their requests."""
        hub = web.active_hub

        def received(command: dict[str, Any]) -> None:
            # On the registry's thread: queue it and wake the idle render loop.
            self._editor_requests.append(command)
            if hub is not None:
                hub.wake.set()
            else:
                wake()

        mode = BROWSER if hub is not None else DESKTOP
        try:
            self._registry = Registry(
                mode,
                web.page_url,
                received,
                bus_writes_blocked=self._connection_service.writes_blocked,
            )
        except OSError as e:
            self._log.warning("not registered for other editors", error=str(e))

    def _handle_editor_requests(self) -> None:
        """Another editor asked this one to come to the front, and maybe to open a project."""
        if self._registry is not None:
            path = self._project_service.path
            self._registry.set_project(str(path) if path is not None else "")
        if self._finder_file is not None and self._finder_file_can_open():
            self._editor_requests.append({"cmd": "activate", "file": self._finder_file})
            self._finder_file = None
        while self._editor_requests:
            command = self._editor_requests[0]
            file = command.get("file")
            if isinstance(file, str) and file:
                current = self._project_service.path
                if current is None or not same_file(str(current), file):
                    if self._bg_thread is not None or self._import_thread is not None:
                        return  # opened once the running task is done
                    # The file with the password, not the password, comes with the request.
                    password_file = command.get("password_file")
                    self._do_open_project(
                        file,
                        password_file=password_file
                        if isinstance(password_file, str) and password_file
                        else None,
                    )
            self._editor_requests.popleft()
            if web.active_hub is None:
                bring_to_front()

    def _switch_to(
        self, other: Instance, file: str | None, password_file: str | None = None
    ) -> bool:
        """Bring ``other`` to the front (or its browser UI), opening ``file`` there (with the
        password in ``password_file``); whether it answered."""
        allow_foreground(other.pid)
        command: dict[str, Any] = {"cmd": "activate"}
        if file:
            command["file"] = file
            if password_file:
                command["password_file"] = password_file
        if request(other, command) is None:
            self._flash_toast(S.EDITOR_GONE)
            return False
        if other.mode == BROWSER:
            if web.active_hub is not None:
                web.active_hub.go_to(other.url)
            else:
                open_url(other.url)
        return True

    def _editor_label(self, other: Instance) -> str:
        kind = (
            S.EDITOR_BROWSER.format(url=other.url)
            if other.mode == BROWSER
            else S.EDITOR_WINDOW
        )
        project = Path(other.project).name if other.project else S.EDITOR_NO_PROJECT
        entry = (
            S.EDITOR_ENTRY_WRITES_BLOCKED
            if other.bus_writes_blocked
            else S.EDITOR_ENTRY
        )
        return entry.format(kind=kind, project=project)

    def _render_running_editors_modal(self) -> None:
        """At a start while other editors run: switch to one of them, or start this one too."""
        title = f"{S.EDITOR_RUNNING_TITLE}###editor-running"
        # Opened (again) while no other dialog is open: one opened meanwhile would replace it.
        if self.running_editors and not _any_popup_open():
            imgui.open_popup(title)
        if not begin_dialog(title, width=560.0):
            return
        imgui.text_wrapped(S.EDITOR_RUNNING_TEXT)
        imgui.spacing()
        switched = self._render_editor_rows(
            self.running_editors, self.startup_file, self.startup_password_file
        )
        note = writes_note(
            self.running_editors, self._connection_service.writes_blocked()
        )
        if note is not None:
            imgui.spacing()
            imgui.text_wrapped(note)
        imgui.spacing()
        clicked = dialog_buttons(S.EDITOR_START_ANOTHER, S.BTN_CANCEL)
        if switched or clicked == 1:
            imgui.close_current_popup()
            self.running_editors = []
            hello_imgui.get_runner_params().app_shall_exit = True
        elif clicked == 0:
            imgui.close_current_popup()
            self.running_editors = []
            self._start_session()
        end_dialog()

    def _render_editor_rows(
        self,
        editors: list[Instance],
        file: str | None,
        password_file: str | None = None,
    ) -> bool:
        """One row per editor with its "Switch to It" button; whether one was switched to. On a
        narrow screen (a phone) the label wraps and the button goes below it."""
        switched = False
        style = imgui.get_style()
        button = imgui.calc_text_size(S.EDITOR_SWITCH).x + 2 * style.frame_padding.x
        indent = imgui.get_tree_node_to_label_spacing()
        for index, other in enumerate(editors):
            imgui.push_id(f"editor-{index}")
            label = self._editor_label(other)
            one_line = (
                indent + imgui.calc_text_size(label).x + style.item_spacing.x + button
                <= imgui.get_content_region_avail().x
            )
            imgui.align_text_to_frame_padding()
            if one_line:
                imgui.bullet_text(label)
                imgui.same_line()
            else:
                imgui.bullet()
                imgui.text_wrapped(label)
                imgui.indent(indent)
            clicked = imgui.button(S.EDITOR_SWITCH)
            if not one_line:
                imgui.unindent(indent)
            if clicked and self._switch_to(other, file, password_file):
                switched = True
            imgui.pop_id()
        return switched

    def _render_project_elsewhere_modal(self) -> None:
        """Before opening a project another editor has open: switch there, or open it anyway."""
        title = f"{S.PROJECT_ELSEWHERE_TITLE}###project-elsewhere"
        if self._elsewhere is not None and not _any_popup_open():
            imgui.open_popup(title)
        if not begin_dialog(title, width=560.0):
            return
        if self._elsewhere is None:
            imgui.close_current_popup()
            end_dialog()
            return
        path, editors, password_file, password = self._elsewhere
        imgui.text_wrapped(S.PROJECT_ELSEWHERE_TEXT.format(name=Path(path).name))
        imgui.spacing()
        switched = self._render_editor_rows(editors, None)
        imgui.spacing()
        clicked = dialog_buttons(S.PROJECT_OPEN_ANYWAY, S.BTN_CANCEL)
        if switched or clicked == 1:
            imgui.close_current_popup()
            self._elsewhere = None
        elif clicked == 0:
            imgui.close_current_popup()
            self._elsewhere = None
            self._do_open_project(
                path,
                open_anyway=True,
                password_file=password_file,
                password=password,
            )
        end_dialog()

    def _set_master(self, master: MasterData, info: MasterDataInfo) -> None:
        """Use ``master`` everywhere: the readers take it from the connection service each time."""
        self._connection_service.master = master
        self._master_info = info
        wake_frame()

    # --- update check (GitHub releases) -----------------------------------

    def _update_check_enabled(self) -> bool:
        return bool(load_settings("app").get("update_check_enabled", True))

    def _set_update_check_enabled(self, enabled: bool) -> None:
        data = load_settings("app")
        data["update_check_enabled"] = enabled
        save_settings("app", data)

    def _memory_use(self) -> str:
        from editor_gui.memory_use import normalized

        return normalized(load_settings("app").get("memory_use"))

    def _set_memory_use(self, mode: str) -> None:
        from editor_gui.memory_use import normalized

        data = load_settings("app")
        data["memory_use"] = normalized(mode)
        save_settings("app", data)
        self._apply_memory_use()

    def _apply_memory_use(self) -> None:
        """Size what stays in memory to switch between devices (see :mod:`memory_use`):
        at the start and when the setting changes."""
        from editor_gui.memory_use import available_memory, memory_use
        from xknxeditor.prod.application import set_resident_budget

        mode = self._memory_use()
        use = memory_use(mode, available_memory() if mode == "automatic" else None)
        set_resident_budget(use.applications)
        self._project_service.set_resident_devices(use.devices)
        self._log.info(
            "memory use",
            mode=mode,
            applications_mb=use.applications // 1_000_000,
            devices=use.devices,
        )

    def _open_last_project_enabled(self) -> bool:
        return bool(load_settings("app").get("open_last_project", False))

    def _set_open_last_project_enabled(self, enabled: bool) -> None:
        data = load_settings("app")
        data["open_last_project"] = enabled
        save_settings("app", data)

    def _skipped_update_version(self) -> str:
        return str(load_settings("app").get("skipped_update_version", ""))

    def _skip_update_version(self, version: str) -> None:
        data = load_settings("app")
        data["skipped_update_version"] = version
        save_settings("app", data)

    def _start_update_check(self, *, manual: bool) -> None:
        if manual:
            # A dialog shows the check running and then its result (or the update found).
            self._update_check_state = "checking"
            self._update_check_open_requested = True
        if self._update_thread is not None and self._update_thread.is_alive():
            self._update_manual = self._update_manual or manual
            return
        self._update_manual = manual

        def worker() -> None:
            error = ""
            try:
                info = fetch_update(__version__)
            except UpdateCheckError as e:
                info, error = None, str(e)
            # Marshal the result back onto the UI thread (touches settings + popups).
            self._ui_executor.submit(lambda: self._on_update_result(info, error))

        self._update_thread = threading.Thread(
            target=worker, daemon=True, name="update-check"
        )
        self._update_thread.start()

    def _on_update_result(self, info: UpdateInfo | None, error: str = "") -> None:
        self._update_thread = None
        manual, self._update_manual = self._update_manual, False
        # A user-triggered check ignores a previously skipped version and tells when up to date or
        # when the check failed; the startup check stays silent then.
        if info is not None and (
            manual or info.version != self._skipped_update_version()
        ):
            self._update_check_state = None
            self._update_info = info
            self._update_prompt_requested = True
        elif manual and error:
            self._log.warning("update check failed", error=error)
            self._update_check_state = "failed"
            self._update_check_error = error
        elif manual:
            self._update_check_state = "current"

    def _save_layout_state(self) -> None:
        """Save which layout hello_imgui has just stored. It does so only at the end of the app:
        saved any earlier, this would not fit the stored layout after a crash."""
        data = load_settings("app")
        data["layout_version"] = _LAYOUT_VERSION
        data["bottom_expanded"] = self.bottom_expanded
        if self._form == "wide":
            data.pop("wide_layout", None)
        else:
            data["wide_layout"] = self._wide_layout
        save_settings("app", data)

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

    # --- recent files (persisted in the app settings) ---------------------

    def _recent_files(self) -> list[str]:
        raw = load_settings("app").get("recent_files")
        return (
            [p for p in cast(list[object], raw) if isinstance(p, str)]
            if isinstance(raw, list)
            else []
        )

    def _add_recent(self, path: str) -> None:
        recent = [p for p in self._recent_files() if p != path]
        recent.insert(0, path)
        data = load_settings("app")
        data["recent_files"] = recent[:10]  # keep the 10 most recent
        save_settings("app", data)

    def _remove_recent(self, path: str) -> None:
        """Drop a path from the recent list (e.g. a file that no longer exists)."""
        recent = [p for p in self._recent_files() if p != path]
        data = load_settings("app")
        data["recent_files"] = recent
        save_settings("app", data)

    def _new_project(self) -> None:
        # Open the wizard first; it collects name + GA style, then opens the save dialog on confirm.
        self._new_project_name = PROJECT_S.PROJECT_DEFAULT_NAME
        self._new_project_style = GroupAddressStyle.THREE_LEVEL
        self._new_project_requested = True

    def _open_new_project_save_dialog(self) -> None:
        if not self._can_launch_file_dialog():
            return
        self._save_project_dialog = file_dialogs.save_file(
            S.FILE_DIALOG_PROJECT_SAVE_TITLE,
            f"{self._new_project_name.strip() or 'New project'}.xknx",
            [S.FILE_DIALOG_PROJECT_FILTER, "*.xknx", S.FILE_DIALOG_ALL_FILES, "*"],
            pfd.opt.force_overwrite,
        )

    def _save_as(self) -> None:
        if not self._project_service.is_open or not self._can_launch_file_dialog():
            return
        self._save_as_session = self._project_service.download_generation
        self._save_as_dialog = file_dialogs.save_file(
            S.FILE_DIALOG_SAVE_AS_TITLE,
            "",
            [S.FILE_DIALOG_PROJECT_FILTER, "*.xknx", S.FILE_DIALOG_ALL_FILES, "*"],
            pfd.opt.force_overwrite,
        )

    def _open_project(self) -> None:
        if not self._can_launch_file_dialog():
            return
        # Accept .knxproj and .xml here too: _do_open_project routes .knxproj archives and ETS
        # group-address exports (ga-export/01 .xml) through their importers.
        self._log.debug("opening project file dialog")
        self._open_project_dialog = file_dialogs.open_file(
            S.FILE_DIALOG_PROJECT_TITLE,
            "",
            [
                S.FILE_DIALOG_OPEN_FILTER,
                "*.xknx *.knxproj *.xml *.csv",
                S.FILE_DIALOG_PROJECT_FILTER,
                "*.xknx",
                S.FILE_DIALOG_KNXPROJ_FILTER,
                "*.knxproj",
                S.FILE_DIALOG_GA_IMPORT_FILTER,
                "*.xml *.csv",
                S.FILE_DIALOG_ALL_FILES,
                "*",
            ],
        )
        self._log.debug("project file dialog opened")

    def _can_launch_file_dialog(self, *, show_error: bool = True) -> bool:
        # The browser view draws its own file dialogs; only a desktop on Linux needs a helper.
        if sys.platform != "linux" or web.active_hub is not None:
            return True
        if self._file_dialogs_available is None:
            helper = _find_linux_file_dialog_helper()
            self._file_dialog_missing = []
            packages: list[str] = []
            if helper is None:
                self._file_dialog_missing.append(
                    "zenity / kdialog / matedialog / qarma"
                )
                packages.append("zenity")
            if shutil.which("which") is None:
                self._file_dialog_missing.append("which")
                packages.append("gnu-which")
            self._file_dialogs_available = not self._file_dialog_missing
            self._file_dialog_install_command = "sudo apt install " + " ".join(packages)
            if not self._file_dialogs_available:
                self._log.error(
                    "file dialog unavailable",
                    missing=", ".join(self._file_dialog_missing),
                    error="Install the missing programs, then restart the app.",
                )
            else:
                self._log.debug("file dialog helper found", helper=helper)
        if not self._file_dialogs_available and show_error:
            self._file_dialog_error_requested = True
        return self._file_dialogs_available

    def _render_file_dialog_error_modal(self) -> None:
        title = f"{S.FILE_DIALOG_UNAVAILABLE_TITLE}###file-dialog-unavailable"
        if self._file_dialog_error_requested and not _any_popup_open():
            imgui.open_popup(title)
            self._file_dialog_error_requested = False
        if not begin_dialog(title, width=560.0):
            return
        # The command ends the text: on its own line, with the copy button right of it.
        imgui.text_wrapped(
            S.FILE_DIALOG_UNAVAILABLE_TEXT.format(
                programs=", ".join(self._file_dialog_missing), command=""
            ).rstrip()
        )
        if text_with_copy_button(
            "file_dialog_command", self._file_dialog_install_command, disabled=False
        ):
            self._flash_toast(S.COPIED)
        if dialog_buttons(S.BTN_CLOSE) == 0:
            imgui.close_current_popup()
        end_dialog()

    def _import_group_addresses(self) -> None:
        if self._can_launch_file_dialog():
            self._project_plugin.import_group_addresses()

    def _export_knxproj(self) -> None:
        if not self._project_service.is_open or not self._can_launch_file_dialog():
            return
        # The project's name, as a file name.
        info = self._project_service.get_project_metadata()
        name = _file_name(info.name) if info is not None else ""
        default = f"{name or 'project'}.knxproj"
        self._export_knxproj_default = default
        self._export_knxproj_session = self._project_service.download_generation
        # On Linux the file-type list is the ETS version. The portal returns which
        # entry was confirmed; ETS 6 is the initial selection.
        if sys.platform == "linux" and web.active_hub is None:
            ets6 = S.FILE_DIALOG_ETS6_FILTER
            ets5 = S.FILE_DIALOG_ETS5_FILTER
            self._export_knxproj_dialog = PortalSaveDialog(
                S.FILE_DIALOG_KNXPROJ_SAVE_TITLE,
                default,
                [(ets6, "*.knxproj"), (ets5, "*.knxproj")],
                current=ets5 if self._export_schema == "20" else ets6,
            )
            return
        self._export_knxproj_dialog = file_dialogs.save_file(
            S.FILE_DIALOG_KNXPROJ_SAVE_TITLE,
            default,
            [S.FILE_DIALOG_KNXPROJ_FILTER, "*.knxproj", S.FILE_DIALOG_ALL_FILES, "*"],
            pfd.opt.force_overwrite,
        )

    def _can_export_ga(self) -> bool:
        """Whether the open project has group addresses to export (while it loads, its reads come
        back empty: then it may)."""
        service = self._project_service
        return service.is_open and (service.loading or bool(service.group_addresses))

    def _export_ga_export(self) -> None:
        if not self._project_service.is_open or not self._can_launch_file_dialog():
            return
        self._ga_export_options_session = self._project_service.download_generation
        # While a project loads its reads come back empty; then the export goes on as usual.
        if (
            not self._project_service.loading
            and not self._project_service.group_addresses
        ):
            self._ga_export_empty_requested = True
            return
        saved = load_settings("app").get("ga_export", {})
        options = {
            "format": "xml",
            "csv_layout": CSV_LAYOUTS[0],
            "csv_header": False,
            "csv_separator": "tab",
        }
        if isinstance(saved, dict):
            options.update(
                (key, value)
                for key, value in saved.items()  # type: ignore[reportUnknownVariableType]
                if key in options
            )
        if options["format"] not in ("xml", "csv"):
            options["format"] = "xml"
        if options["csv_layout"] not in CSV_LAYOUTS:
            options["csv_layout"] = CSV_LAYOUTS[0]
        if options["csv_separator"] not in CSV_SEPARATORS:
            options["csv_separator"] = "tab"
        options["csv_header"] = bool(options["csv_header"])
        self._ga_export_options = options
        self._ga_export_options_requested = True

    def _render_ga_export_options_modal(self) -> None:
        # Another project is open than the one whose group addresses were to be exported.
        session = self._ga_export_options_session
        other = session != self._project_service.download_generation
        if self._ga_export_options_requested:
            if not other:
                imgui.open_popup(S.GA_EXPORT_OPTIONS_TITLE)
            self._ga_export_options_requested = False
        if not begin_dialog(S.GA_EXPORT_OPTIONS_TITLE, width=520.0):
            return
        if other:
            imgui.close_current_popup()
            end_dialog()
            return
        options = self._ga_export_options
        imgui.text_disabled(S.GA_EXPORT_OUTPUT_FORMAT)
        for index, (value, label) in enumerate((("xml", "XML"), ("csv", "CSV"))):
            if index:
                imgui.same_line()
            if radio_button(label, options["format"] == value):
                options["format"] = value
        imgui.spacing()
        imgui.begin_disabled(options["format"] != "csv")
        imgui.text_disabled(S.GA_EXPORT_CSV_FORMAT)
        layouts = dict(
            zip(
                CSV_LAYOUTS,
                (
                    S.GA_EXPORT_CSV_3_1,
                    S.GA_EXPORT_CSV_1_3,
                    S.GA_EXPORT_CSV_1_1,
                    S.GA_EXPORT_CSV_3_3,
                ),
                strict=True,
            )
        )
        for layout, label in layouts.items():
            if radio_button(label, options["csv_layout"] == layout):
                options["csv_layout"] = layout
        imgui.spacing()
        _, options["csv_header"] = checkbox(
            S.GA_EXPORT_CSV_HEADER, options["csv_header"]
        )
        imgui.spacing()
        imgui.text_disabled(S.GA_EXPORT_CSV_SEPARATOR)
        separators = (
            ("tab", S.GA_EXPORT_SEPARATOR_TAB),
            ("comma", S.GA_EXPORT_SEPARATOR_COMMA),
            ("semicolon", S.GA_EXPORT_SEPARATOR_SEMICOLON),
        )
        for index, (key, label) in enumerate(separators):
            if index:
                imgui.same_line()
            if radio_button(f"{label}##ga_sep", options["csv_separator"] == key):
                options["csv_separator"] = key
        imgui.end_disabled()
        clicked = dialog_buttons(S.BTN_EXPORT, S.BTN_CANCEL)
        if clicked == 0:
            imgui.close_current_popup()
            data = load_settings("app")
            data["ga_export"] = dict(options)
            save_settings("app", data)
            self._open_ga_export_save_dialog(session)
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _cache_holds_files(self) -> bool:
        """Whether the cache folder holds files, looked up at most once a second."""
        now = time.monotonic()
        if now - self._cache_checked >= 1.0:
            self._cache_has_files = cache_has_files()
            self._cache_checked = now
        return self._cache_has_files

    def _render_clear_cache_modal(self) -> None:
        if self._clear_cache_requested:
            imgui.open_popup(S.CLEAR_CACHE_TITLE)
            self._clear_cache_requested = False
        if not begin_dialog(S.CLEAR_CACHE_TITLE, width=460.0):
            return
        imgui.text_wrapped(
            S.CLEAR_CACHE_TEXT.format(size=human_size(self._clear_cache_size))
        )
        clicked = dialog_buttons(
            S.CLEAR_CACHE_CONFIRM,
            S.BTN_CANCEL,
            enabled=[self._clear_cache_size > 0, True],
        )
        if clicked == 0:
            freed = clear_cache()
            # Looked up again on the next frame.
            self._cache_checked = float("-inf")
            self._log.info("cache cleared", freed=freed)
            self._flash_toast(S.CLEAR_CACHE_DONE.format(size=human_size(freed)))
            imgui.close_current_popup()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _exit(self) -> None:
        """File > Exit (on the desktop only): the window closes."""
        if self.confirm_exit():
            hello_imgui.get_runner_params().app_shall_exit = True

    def _operations_pending(self) -> bool:
        return operations_pending(
            self._operations.program_queue, self._connection_service
        )

    def confirm_exit(self) -> bool:
        """Whether the app may exit now; while bus operations run or wait, the user is asked
        first. Also hello_imgui's callback for a closed window and Cmd+Q, called outside a frame:
        no imgui here, the question opens in the next frame."""
        if not self._operations_pending():
            return True
        self._exit_requested = True
        # Asked from the Dock or the taskbar, the window may be minimized.
        bring_to_front()
        return False

    def render_exit_modal(self) -> None:
        """The question before an exit that would cut bus operations off, until it is answered or
        the last operation has ended. Called after the app's windows and at the end of every
        dialog (``dialog.nested_content``): it opens inside the topmost one, which stays open
        below it."""
        title = f"{S.EXIT_PENDING_TITLE}{_EXIT_QUESTION}"
        pending = self._operations_pending()
        self._exit_requested = self._exit_requested and pending
        if self._exit_requested and _in_topmost_dialog(_EXIT_QUESTION):
            imgui.open_popup(title)
        if not begin_dialog(title, width=480.0):
            return
        imgui.text_wrapped(S.EXIT_PENDING_TEXT)
        imgui.spacing()
        imgui.text_wrapped(
            operation_status(self._operations.program_queue, self._connection_service)
        )
        clicked = dialog_buttons(S.EXIT_ANYWAY, S.EXIT_KEEP_WORKING)
        if imgui.is_window_appearing():
            # The Enter that chose File > Exit in this frame does not answer the question.
            clicked = None
        if clicked == 0:
            hello_imgui.get_runner_params().app_shall_exit = True
        if clicked is not None or not pending:
            self._exit_requested = False
            imgui.close_current_popup()
        end_dialog()

    def _render_ga_export_empty_modal(self) -> None:
        title = f"{S.FILE_DIALOG_GA_EXPORT_SAVE_TITLE}###ga_export_empty"
        if self._ga_export_empty_requested:
            imgui.open_popup(title)
            self._ga_export_empty_requested = False
        if not begin_dialog(title, width=420.0):
            return
        imgui.text_wrapped(S.GA_EXPORT_EMPTY)
        if dialog_buttons(S.BTN_OK) == 0:
            imgui.close_current_popup()
        end_dialog()

    def _open_ga_export_save_dialog(self, session: int) -> None:
        if not self._project_service.is_open or not self._can_launch_file_dialog():
            return
        suffix = ".csv" if self._ga_export_options.get("format") == "csv" else ".xml"
        default = f"group-addresses{suffix}"
        if self._project_service.path is not None:
            default = f"{self._project_service.path.stem}-ga{suffix}"
        name = (
            S.FILE_DIALOG_GA_EXPORT_CSV_FILTER
            if suffix == ".csv"
            else S.FILE_DIALOG_GA_EXPORT_FILTER
        )
        self._export_ga_export_session = session
        self._export_ga_export_dialog = file_dialogs.save_file(
            S.FILE_DIALOG_GA_EXPORT_SAVE_TITLE,
            default,
            [name, f"*{suffix}", S.FILE_DIALOG_ALL_FILES, "*"],
            pfd.opt.force_overwrite,
        )

    def _do_export_ga_export(self, dest: str, session: int) -> None:
        """Write the group-address tree of the project of ``session`` to ``dest`` (.xml or .csv),
        not that of one opened since the file was asked for."""
        options = self._ga_export_options
        try:
            with self._catalog_service.io_lock:
                if self._project_service.download_generation != session:
                    self._refuse_export(dest)
                    return
                if options.get("format") == "csv":
                    written = self._project_service.export_ga_csv(
                        Path(dest),
                        layout=str(options["csv_layout"]),
                        separator=CSV_SEPARATORS[str(options["csv_separator"])],
                        header=bool(options["csv_header"]),
                    )
                else:
                    written = GaCsvExport(
                        self._project_service.export_ga_export(Path(dest))
                    )
        except Exception as e:  # surfaced as an error toast via the log
            self._log.error("ga export failed", dest=dest, error=str(e))
            return
        self._last_export_path = dest
        count = written.addresses
        self._flash_toast(S.GA_EXPORT_OK(count).format(count=count))
        lossy = [
            text(number).format(count=number)
            for text, number in (
                (S.GA_EXPORT_LOSSY_ADDRESSES, written.lossy_addresses),
                (S.GA_EXPORT_LOSSY_GROUPS, written.lossy_groups),
            )
            if number
        ]
        if lossy:
            self._warn_toast(S.GA_EXPORT_LOSSY.format(items=", ".join(lossy)))

    def _refuse_export(self, dest: str) -> None:
        """Say that nothing was exported to ``dest``: the project it was chosen for is not open
        any more."""
        self._log.warning(
            "export refused: another project is open", path=dest, shown=True
        )
        self._warn_toast(S.EXPORT_OTHER_PROJECT.format(path=dest))

    def _begin_export_sign_prompt(self, dest: str, session: int) -> None:
        """Ask about MyKnx certificate signing before running the export of the project of
        ``session`` to ``dest``."""
        self._export_pending = (dest, session)
        self._myknx_prompt_requested = True
        # Re-probe for a local ETS each time the dialog opens, so installing ETS (or the .NET SDK)
        # between opens is picked up without restarting the app.
        self._ets_install_checked = False

    def _do_export_knxproj(
        self,
        dest: str,
        session: int,
        signer: Callable[[str, bytes, str], bytes | None] | None = None,
    ) -> None:
        """Export the project of ``session`` to ``dest`` on a worker thread, not one opened since
        the file was asked for.

        When ``signer`` is given (the MyKnx certificate signer), the export also requests a project
        certificate and embeds it. Runs off the UI thread because signing does blocking network I/O.
        """
        if self._myknx_thread and self._myknx_thread.is_alive():
            return
        # Warn once per session before signing with a placeholder key: the folder signature would
        # be invalid and ETS rejects the import. Defer this export until the warning is confirmed.
        if signing_key_is_placeholder() and not self._signing_warning_acknowledged:
            self._signing_warning_pending = (dest, session, signer)
            return
        try:
            prepared = capture_export(
                self._project_service, self._catalog_service.io_lock, session
            )
        except OtherProjectOpen:
            self._refuse_export(dest)
            return
        except Exception as e:
            self._log.error("export preparation failed", path=dest, error=str(e))
            self._show_export_failure(dest, str(e) or type(e).__name__)
            return
        remove_unused = self._export_remove_unused
        schema = self._export_schema
        # Set by the progress window's Cancel; the export stops at its next step.
        cancel_requested = threading.Event()

        def stage(text: str) -> None:
            if not cancel_requested.is_set():
                self.set_progress(None, text)

        # The signer shows its step in the progress window.
        certificate_signer: Callable[[str, bytes, str], bytes | None] | None = None
        if signer is not None:
            sign = signer

            def sign_with_stage(pid: str, signature: bytes, name: str) -> bytes | None:
                stage(S.EXPORT_STAGE_CERTIFICATE)
                return sign(pid, signature, name)

            certificate_signer = sign_with_stage

        def cancel_export() -> None:
            cancel_requested.set()
            self.set_progress(None, S.EXPORT_STAGE_CANCELLING)

        def _run() -> None:
            try:
                _export()
            finally:
                self._progress_running = False
                prepared.cleanup()

        def _export() -> None:
            stage(S.EXPORT_STAGE_BUNDLE)
            self._log.debug(
                "export knxproj",
                dest=dest,
                schema=schema,
                signed=signer is not None,
                remove_unused_products=remove_unused,
            )
            try:
                result = export_knxproj(
                    prepared.source,
                    Path(dest),
                    password=prepared.password,
                    schema=schema,
                    catalog_sources=partial(
                        catalog_export_sources,
                        catalog=self._catalog_service,
                        log=self._log,
                        on_collected=lambda: stage(S.EXPORT_STAGE_WRITE),
                    ),
                    # The current signed master, cached with the app's master data for exports
                    # without a download.
                    fetch_master=True,
                    master_cache_dir=config_dir(),
                    certificate_signer=certificate_signer,
                    remove_unused_products=remove_unused,
                    cancelled=cancel_requested.is_set,
                    module_arguments=prepared.module_arguments,
                    group_object_trees=prepared.group_object_trees,
                    binary_data_transform=binary_data_for_export,
                )
                used_schema = result.schema
                self._last_export_path = dest
                # Read from what was exported, another project may be open by now.
                incompatible = result.schema_incompatible_products
                self._export_summary_incompat_rows = (
                    devices_of_manufacturers(prepared.source, incompatible)
                    if incompatible
                    else []
                )
                self._export_summary_session = session
                # Report the schema actually written (it follows the device product data, so it may
                # differ from the selection -- e.g. project/20 when the catalog is schema-20-era).
                labels = {
                    "14": "ETS4",
                    "20": "ETS5/6 (project/20)",
                    "22": "ETS6",
                    "23": "ETS6 (project/23)",
                }
                # An export that references manufacturer data missing from the bundle is not a
                # usable archive (ETS aborts the import); do not report it as a success. The error
                # below surfaces the reason. Otherwise show the success summary window (set state
                # here on the worker thread; the modal opens on the next UI frame via the flag).
                if not result.missing_references:
                    self._export_summary = result
                    self._export_summary_path = dest
                    self._export_summary_schema = labels.get(
                        used_schema, f"project/{used_schema}"
                    )
                    self._export_summary_at = date_time_text(datetime.now())
                    self._export_summary_signer = signer
                    self._export_summary_requested = True
                if result.import_notes:
                    # Remind the user what the source .knxproj carried that this export omits. Set
                    # state here (worker thread); the modal opens on the next UI frame via the flag.
                    self._import_notes = result.import_notes
                    self._import_notes_intro = S.IMPORT_NOTES_INTRO_EXPORT
                    self._import_notes_requested = True
                self._log.info(
                    "project exported", path=dest, certificate=result.certificate
                )
                if result.product_prune is not None:
                    self._log.info(
                        "export: unused product data left out",
                        applications=len(result.product_prune.application_programs),
                        manufacturers=len(result.product_prune.manufacturers),
                        size_before=result.product_prune.size_before,
                        size_after=result.product_prune.size_after,
                    )
                if result.unverifiable_folders:
                    # The export succeeded, but the file order of one or more folders depends on
                    # characters we have no Windows-NLS sort key for, so their signature is a
                    # best-effort one. Surface as an error log record -> the toast system alerts the
                    # user; the export-complete window names the files.
                    self._log.error(
                        "export: folders without a verifiable signature; ETS may reject the import",
                        folders=", ".join(result.unverifiable_folders),
                        files=", ".join(result.unverifiable_files),
                        path=dest,
                    )
                if result.missing_references:
                    # The installation references manufacturer data absent from the bundle; the
                    # import converter aborts with "The given key was not present in the dictionary".
                    # Surface as an error log record -> the toast system alerts the user.
                    self._log.error(
                        "export: references missing from the manufacturer bundle; ETS will reject "
                        "the import (add the missing product to the catalog)",
                        references=", ".join(result.missing_references),
                        path=dest,
                        shown="dialog",
                    )
                    self._show_export_failure(
                        dest,
                        S.EXPORT_FAILED_MISSING.format(
                            references=", ".join(result.missing_references)
                        ),
                        heading=S.EXPORT_FAILED_NOT_IMPORTABLE,
                    )
                if result.schema_incompatible_products:
                    # A product is only available at a newer schema than the chosen ETS version
                    # (e.g. an ETS6 product in an ETS5 export). The target ETS rejects the whole
                    # archive as "created with a newer version". Logged here; the export-complete
                    # window shows the warning and offers to remove the device(s) and re-export.
                    self._log.error(
                        "export: products have no data for the chosen ETS version; that ETS will "
                        "reject the import (remove the device, or export for the newer ETS)",
                        products=", ".join(result.schema_incompatible_products),
                        path=dest,
                    )
                    # Ensure the export-complete window opens even if it was gated out above.
                    self._export_summary = result
                    self._export_summary_path = dest
                    self._export_summary_schema = labels.get(
                        used_schema, f"project/{used_schema}"
                    )
                    self._export_summary_at = date_time_text(datetime.now())
                    self._export_summary_signer = signer
                    self._export_summary_requested = True
            except ExportCancelled:
                self._log.info("export cancelled", path=dest)
                self._flash_toast(S.EXPORT_CANCELLED)
            except MyKnxError as e:
                # Clean, actionable text goes to the toast (error=); full server detail + HTTP
                # status stay in the Log record for debugging.
                self._log.error(
                    "export signing failed",
                    path=dest,
                    error=e.user_message,
                    status=e.status,
                    detail=e.detail,
                    exception=f"{type(e).__name__}: {e}",
                    shown="dialog",
                )
                self._show_export_failure(dest, e.user_message, signing=True)
            except (
                Exception
            ) as e:  # OSError/ValueError from export, or other HTTP errors
                self._log.error(
                    "export failed",
                    path=dest,
                    error=f"{type(e).__name__}: {e}",
                    shown="dialog",
                )
                self._show_export_failure(dest, str(e) or type(e).__name__)

        try:
            self._begin_progress(S.EXPORT_PROGRESS_TEXT.format(name=Path(dest).name))
            self._progress_cancel = cancel_export
            self._myknx_thread = threading.Thread(target=_run, daemon=True)
            self._myknx_thread.start()
        except Exception as e:
            self._progress_running = False
            prepared.cleanup()
            self._log.error("export start failed", path=dest, error=str(e))
            self._show_export_failure(dest, str(e) or type(e).__name__)

    def _show_export_failure(
        self,
        dest: str,
        reason: str,
        signing: bool = False,
        heading: str | None = None,
    ) -> None:
        """Open the Export Failed window for ``dest`` with ``reason`` on the next frame (called on
        the export worker thread). ``heading`` (with ``{name}``) defaults to "could not be
        exported"."""
        name = Path(dest).name
        text = (heading or S.EXPORT_FAILED_TEXT).format(name=name)
        self._export_failure = (text, reason, signing)
        self._export_failure_requested = True

    def _show_ets_result(self, message: str) -> None:
        """Open the Export Complete window for an ETS export with ``message`` on the next frame
        (called on the export worker thread), instead of a toast."""
        self._ets_result = message
        self._ets_result_requested = True

    def _set_export_schema(self, code: str) -> None:
        """Set and persist the .knxproj export schema (ETS version format), so it sticks."""
        self._export_schema = code
        data = load_settings("app")
        data["export_schema"] = code
        save_settings("app", data)

    def _set_export_method(self, method: str) -> None:
        """Set and persist the preferred export way (sign-dialog tab); empty = by availability."""
        method = method if method in ("ets", "myknx", "dongle") else ""
        if method == self._export_method:
            return
        self._export_method = method
        data = load_settings("app")
        data["export_method"] = method
        save_settings("app", data)

    def _ets_projectstore_dir(self, store_format: project_store.StoreFormat) -> Path:
        """Default project store for ``store_format``: %ProgramData%\\KNX\\ETS{5,6}\\ProjectStore."""
        base = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
        return Path(base) / "KNX" / store_format.app_dir / "ProjectStore"

    def _begin_projectstore_export(
        self, store_format: project_store.StoreFormat, session: int
    ) -> None:
        """Resolve the ProjectStore folder for ``store_format`` (default, else ask), then export
        the project of ``session``."""
        self._projectstore_format = store_format
        store = self._ets_projectstore_dir(store_format)
        if store.parent.exists():
            self._resolve_installer_guid_then_export(store, session)
        else:
            # ETS not at the default location (or non-Windows): ask the user for the store folder.
            ets = "ETS 5" if store_format is project_store.StoreFormat.ETS5 else "ETS 6"
            self._projectstore_session = session
            self._projectstore_dialog = file_dialogs.select_folder(
                S.MYKNX_DONGLE_PICK_STORE.format(ets=ets), ""
            )

    def _resolve_installer_guid_then_export(self, store: Path, session: int) -> None:
        """Resolve the target ETS installation GUID (read it locally, else let the user pick it)."""
        if self._project_service.download_generation != session:
            # Not asked for the GUID first.
            self._refuse_export(str(store))
            return
        guid = project_store.read_installer_guid(self._projectstore_format, store=store)
        if guid:
            self._prepare_projectstore_export(store, guid, session)
        else:
            # The .store descriptor binds the project to the target ETS installation; on a machine
            # without ETS (e.g. a Mac exporting for a Windows ETS), ask for the installer.guid file
            # copied from that ETS version's %ProgramData%/KNX/ETS{5,6}/Installer. ETS 5 and ETS 6
            # do not share a GUID.
            self._pending_store = (store, session)
            self._installer_guid_dialog = file_dialogs.open_file(
                S.MYKNX_DONGLE_PICK_INSTALLER,
                "",
                [
                    S.MYKNX_DONGLE_INSTALLER_FILTER,
                    "installer.guid *.guid",
                    S.FILE_DIALOG_ALL_FILES,
                    "*",
                ],
            )

    def _prepare_projectstore_export(
        self, store: Path, installer_guid: str, session: int
    ) -> None:
        """Export now, or ask the user when a folder for this project id already exists."""
        pid = self._project_service.pid
        if pid is not None and store_pid_exists(store, pid):
            # Let the user decide: replace that folder or write a separate, renamed copy.
            self._projectstore_confirm = (store, installer_guid, session)
        else:
            self._export_to_ets6_projectstore(
                store, installer_guid, session, create_copy=False
            )

    def _export_to_ets6_projectstore(
        self, store: Path, installer_guid: str, session: int, *, create_copy: bool
    ) -> None:
        """Write the ``P-XXXX`` store folder of the project of ``session`` into ``store``,
        not that of one opened since the export was chosen.

        The shape follows ``self._projectstore_format``: ETS 5 and ETS 6 do not read each other's
        topology. ``store`` is that version's ProjectStore.

        ETS loads a project from its store without an import signature/certificate check; the user
        then copies/clones it in ETS, which re-signs and re-licenses it with their dongle. The
        folder uses ETS' internal stream format (not a ``.knxproj``), bound to ``installer_guid``.

        ``create_copy`` writes to a fresh id with a tagged name instead of replacing the existing
        folder, so an export can sit next to the original in the store.
        """
        if self._myknx_thread and self._myknx_thread.is_alive():
            return
        try:
            prepared = capture_export(
                self._project_service, self._catalog_service.io_lock, session
            )
        except OtherProjectOpen:
            self._refuse_export(str(store))
            return
        except Exception as e:
            self._log.error("ProjectStore export preparation failed", error=str(e))
            return
        store_format = self._projectstore_format

        def _run() -> None:
            try:
                catalog_members: dict[str, bytes] = {}
                try:
                    bundle = collect_manufacturer_bundle(
                        prepared.program_refs, self._catalog_service
                    )
                    catalog_members = {
                        name: data
                        for name, data in bundle.extra_files.items()
                        if "/" in name and name.split("/", 1)[0].startswith("M-")
                    }
                except Exception as e:
                    self._log.warning(
                        "manufacturer bundle failed",
                        error=f"{type(e).__name__}: {e}",
                    )
                engine = make_engine(url_for(prepared.source))
                try:
                    with Session(engine, autoflush=False) as session:
                        project = session.query(Project).first()
                        if project is None:
                            self._log.error("ProjectStore export: no project row")
                            return
                        reveal = None
                        if project.password_salt:
                            if not prepared.password:
                                raise ProjectPasswordRequired(
                                    "the project is password-protected"
                                )
                            cipher = ProjectCipher.derive(
                                prepared.password, project.password_salt
                            )
                            if not cipher.verify(project.password_check or ""):
                                raise InvalidProjectPassword("wrong project password")
                            reveal = cipher.reveal
                        installation = (
                            session.query(Installation)
                            .order_by(Installation.index)
                            .first()
                        )
                        # Imported manufacturer data (ETS-reissued ids) wins; catalog members fill gaps
                        # for devices added from the catalog rather than imported.
                        members = unzip_members(project.imported_product_members)
                        # The product data the project stores for added devices before the catalog's.
                        added = stored_members(session)
                        for name, data in [
                            *added.items(),
                            *catalog_members.items(),
                        ]:
                            members.setdefault(name, data)
                        if create_copy:
                            # A separate copy: free id, name tagged so it is distinguishable in ETS.
                            pid = next_free_pid(store)
                            project_name = (
                                f"{project.name} ({S.MYKNX_DONGLE_COPY_SUFFIX})"
                            )
                        else:
                            pid, project_name = project.id, None
                        built = write_project_store(
                            store / pid,
                            project,
                            installation,
                            installer_guid,
                            pid=pid,
                            project_name=project_name,
                            product_members=members,
                            overwrite=not create_copy,
                            reveal=reveal,
                            store_format=store_format,
                            group_object_trees=prepared.group_object_trees,
                            binary_data_transform=binary_data_for_export,
                        )
                finally:
                    engine.dispose()
                ets = (
                    "ETS 5"
                    if store_format is project_store.StoreFormat.ETS5
                    else "ETS 6"
                )
                self._log.info(
                    "exported to ETS ProjectStore",
                    ets=ets,
                    path=str(store / built.pid),
                    pid=built.pid,
                )
            except Exception as e:
                self._log.error(
                    "ProjectStore export failed", error=f"{type(e).__name__}: {e}"
                )
            finally:
                prepared.cleanup()

        try:
            self._myknx_thread = threading.Thread(target=_run, daemon=True)
            self._myknx_thread.start()
        except Exception as e:
            prepared.cleanup()
            self._log.error("ProjectStore export start failed", error=str(e))

    def _start_myknx_login(self) -> None:
        """Log into MyKnx and fetch the account's licenses on a worker thread."""
        if self._myknx_login_thread and self._myknx_login_thread.is_alive():
            return
        self._myknx_login_error = ""
        self._myknx_products = None
        self._myknx_oauth_session = None
        self._myknx_2fa_prompt = False
        self._myknx_login_thread = threading.Thread(
            target=self._run_myknx_login, daemon=True
        )
        self._myknx_login_thread.start()

    def _start_myknx_oauth_login(self) -> None:
        """Run the OAuth device-code (2FA) sign-in on a worker thread (opens the browser)."""
        if self._myknx_login_thread and self._myknx_login_thread.is_alive():
            return
        self._myknx_login_error = ""
        self._myknx_products = None
        self._myknx_oauth_session = None
        self._myknx_oauth_user_code = ""
        self._myknx_oauth_url = ""
        self._myknx_login_thread = threading.Thread(
            target=self._run_myknx_oauth_fallback, daemon=True
        )
        self._myknx_login_thread.start()

    def _run_myknx_login(self) -> None:
        # Worker thread: network only, never imgui. Result is read on the UI thread next frame.
        try:
            products = fetch_myknx_products(self._myknx_username, self._myknx_password)
        except MyKnxError as e:
            # HTTP 401 is ambiguous: the server returns the same generic message for a wrong
            # password and for a 2FA account (which cannot use the username/password login). Ask the
            # user which it is instead of guessing.
            if e.status == 401:
                self._myknx_2fa_prompt = True
                self._myknx_products = []
                return
            self._myknx_login_error = str(e)
            self._myknx_products = []
        except Exception as e:  # network/other errors
            self._myknx_login_error = str(e)
            self._myknx_products = []
        else:
            self._set_myknx_products(products)

    def _run_myknx_oauth_fallback(self) -> None:
        # Worker thread: run the device-code flow (opens the browser via on_verification), then fetch
        # the licenses from the session.
        self._myknx_oauth_user_code = ""
        try:
            client_id, client_secret = resolve_oauth_credentials()
        except Exception as e:
            # No credentials configured and none extractable: point the user at the config modal.
            self._myknx_login_error = str(e)
            self._myknx_products = []
            return
        try:
            session = MyKnxSession(access_token="")
            session.oauth_login(client_id, client_secret, self._on_oauth_verification)
            products = session_products(session)
        except Exception as e:
            self._myknx_login_error = str(e)
            self._myknx_products = []
            return
        self._myknx_oauth_session = session
        self._set_myknx_products(products)

    def _on_oauth_verification(self, url: str, user_code: str) -> None:
        # Called from the login worker: open the sign-in page and surface the code for the modal.
        self._myknx_oauth_user_code = user_code
        self._myknx_oauth_url = url
        try:
            opened = open_url(url)
        except Exception as e:
            opened = False
            self._log.warning("myknx 2fa browser open failed", url=url, error=str(e))
        self._log.info(
            "myknx 2fa verification url", url=url, user_code=user_code, opened=opened
        )

    def _set_myknx_products(self, products: list[dict[str, object]]) -> None:
        # Login succeeded: remember the username (not the password) for next time.
        if self._myknx_username:
            data = load_settings("app")
            if data.get("myknx_username") != self._myknx_username:
                data["myknx_username"] = self._myknx_username
                save_settings("app", data)
        items: list[tuple[str, str, bool]] = []
        if products:
            # The label falls back to the raw id when no name field is recognized; log the actual
            # keys once so an unrecognized schema can be mapped without a live capture.
            self._log.info(
                "myknx products", count=len(products), keys=sorted(products[0])
            )
        for p in products:
            pid = str(p.get("id") or p.get("productId") or "")
            if not pid:
                continue
            name = _myknx_product_name(p, pid)
            lic = str(p.get("licenseNumber") or "")
            # A product has no unique name (several share a product-type name), so pair the name
            # with the license number; fall back to the raw id when neither is available.
            label = (
                "  -  ".join(x for x in (name if name != pid else "", lic) if x) or pid
            )
            # Only cloud-capable, non-expired licenses can produce an online certificate (the cloud
            # filter). The others stay visible but disabled, with the reason appended to the label.
            expired = bool(p.get("isExpired"))
            cloud = bool(p.get("cloud_capable"))
            enabled = cloud and not expired
            if not enabled:
                reason = S.MYKNX_SIGN_EXPIRED if expired else S.MYKNX_SIGN_NO_CLOUD
                label = f"{label}  ({reason})"
            items.append((pid, label, enabled))
        self._myknx_products = items
        enabled_pids = {pid for pid, _, enabled in items if enabled}
        if self._myknx_selected_pid not in enabled_pids:
            # Prefer the first signable license; leave empty (Sign disabled) when none qualifies.
            self._myknx_selected_pid = (
                next(iter(enabled_pids), "") if enabled_pids else ""
            )

    def _render_myknx_sign_modal(self) -> None:
        """After the save dialog, ask whether to also sign the export with a MyKnx certificate.

        The user logs in first; we fetch the account's licenses and let them pick one (they need
        not know the product id). 'Export without certificate' always saves a normally-signed file.
        """
        pending = self._export_pending
        if (
            pending is not None
            and self._project_service.download_generation != pending[1]
        ):
            # Another project is open than the one to export.
            self._refuse_export(pending[0])
            self._export_pending = pending = None
        if pending is not None and not _keep_popup_open(S.MYKNX_SIGN_TITLE):
            return
        if self._myknx_prompt_requested:
            self._myknx_prompt_requested = False
            self._myknx_products = None  # fresh login each export
            self._myknx_login_error = ""
            self._export_preselect = True  # select the preferred way once, this opening
        # Fixed width so the wrapped text actually wraps and labels aren't pushed off-screen
        # (auto-resize + full-width inputs made this window span the whole screen before).
        if not begin_dialog(S.MYKNX_SIGN_TITLE, width=700.0):
            return
        if pending is None:
            imgui.close_current_popup()
            end_dialog()
            return
        dest, session = pending
        fitted_heading(S.MYKNX_SIGN_PROMPT)
        imgui.spacing()
        # The fields' titles in front of them, every field from the same column, also the ones on
        # the login tab's page (inside its padding).
        style = imgui.get_style()
        self._sign_title_w = (
            max(
                imgui.calc_text_size(label).x
                for label in (
                    S.EXPORT_FORMAT,
                    S.MYKNX_SIGN_USERNAME,
                    S.MYKNX_SIGN_PASSWORD,
                    S.MYKNX_SIGN_LICENSE,
                )
            )
            + style.item_spacing.x
        )
        # Target format: schema 23 (the default) or schema 20.
        _title_in_front(
            S.EXPORT_FORMAT,
            imgui.get_cursor_start_pos().x
            + style.window_padding.x
            + style.child_border_size
            + self._sign_title_w,
        )
        formats = [("23", S.EXPORT_FORMAT_ETS6), ("20", S.EXPORT_FORMAT_ETS5)]
        current = next(lbl for code, lbl in formats if code == self._export_schema)
        imgui.set_next_item_width(-1)
        if begin_combo("##export_schema", current):
            for code, lbl in formats:
                if imgui.selectable(lbl, code == self._export_schema)[0]:
                    self._set_export_schema(code)
            end_combo()
        changed, self._export_remove_unused = checkbox(
            S.EXPORT_REMOVE_UNUSED, self._export_remove_unused
        )
        if changed:
            data = load_settings("app")
            data["export_remove_unused_products"] = self._export_remove_unused
            save_settings("app", data)
        # The note next to the checkbox; it wraps below its start where the line is too short.
        imgui.same_line()
        imgui.push_style_color(
            imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
        )
        imgui.text_wrapped(S.EXPORT_REMOVE_UNUSED_HELP)
        imgui.pop_style_color()
        imgui.spacing()
        # Lock the credential fields while a login is in flight so an in-flight response for old
        # credentials can't populate licenses after the fields changed (which would sign with new
        # credentials against the old account's product id).
        logging_in = bool(
            self._myknx_login_thread and self._myknx_login_thread.is_alive()
        )
        # The two ways to license the export: signing online with a MyKnx login, or through the
        # user's own ETS with a dongle.
        selected_pid = ""
        dongle = False
        # Both tabs share one height so the dialog does not jump on switch, sized to the dongle steps
        # (the taller tab) so they show without an inner scrollbar. The dongle box's text width is the
        # tab page's content width (page padding + the box's own frame padding/border), without the
        # copy button right of the box.
        style = imgui.get_style()
        steps_w = (
            imgui.get_content_region_avail().x
            - 2 * style.window_padding.x
            - 2 * style.frame_padding.x
            - 2 * style.frame_border_size
            - icon_button_width(ICON_COPY)
            - style.item_spacing.x
        )
        steps_key = (S.MYKNX_DONGLE_STEPS, steps_w)
        if self._dongle_steps_wrapped[0] != steps_key:
            self._dongle_steps_wrapped = (steps_key, _wrap_text(steps_key[0], steps_w))
        steps_lines = self._dongle_steps_wrapped[1].count("\n") + 1
        tab_page_h = (
            steps_lines * imgui.get_text_line_height()
            + 2 * style.frame_padding.y  # the steps box's own padding
            + 2 * style.window_padding.y  # the tab page's own padding
        )
        # Local-ETS re-export drives the installed tool, so it makes no sense on a server (web mode):
        # hidden there. On a desktop the tab always shows -- first and default when an installation
        # was found, otherwise last with a hint why. Detection is independent of the build backend so
        # the message can tell "no ETS" apart from "ETS found but no .NET SDK" and "not Windows".
        if not self._ets_install_checked:
            self._ets_install_checked = True
            self._probe_ets()
        ets_found = self._ets_install is not None
        ets_available = ets_found and web.active_hub is None
        ets_unavailable = web.active_hub is None and not ets_found
        ets_local = False
        active_tab = ""

        def _tab_flags(key: str) -> int:
            # Select the preferred way once, the frame the dialog opens.
            if self._export_preselect and self._export_method == key:
                return int(imgui.TabItemFlags_.set_selected)
            return 0

        with outlined_tabs():
            if begin_tab_bar("##export_license"):
                if (
                    ets_available
                    and imgui.begin_tab_item(S.MYKNX_ETS_TAB, None, _tab_flags("ets"))[
                        0
                    ]
                ):
                    ets_local = True
                    active_tab = "ets"
                    with tab_page("##ets_page", tab_page_h):
                        self._render_ets_local_tab()
                    imgui.end_tab_item()
                if imgui.begin_tab_item(S.MYKNX_SIGN_TAB, None, _tab_flags("myknx"))[0]:
                    active_tab = "myknx"
                    with tab_page("##myknx_page", tab_page_h):
                        selected_pid = self._render_myknx_login_tab(logging_in)
                    imgui.end_tab_item()
                if imgui.begin_tab_item(S.MYKNX_DONGLE_TAB, None, _tab_flags("dongle"))[
                    0
                ]:
                    dongle = True
                    active_tab = "dongle"
                    with tab_page("##dongle_page", tab_page_h):
                        self._render_dongle_tab()
                    imgui.end_tab_item()
                if (
                    ets_unavailable
                    and imgui.begin_tab_item(S.MYKNX_ETS_TAB, None, _tab_flags("ets"))[
                        0
                    ]
                ):
                    ets_local = True
                    active_tab = "ets"
                    with tab_page("##ets_page", tab_page_h):
                        self._render_ets_local_tab()
                    imgui.end_tab_item()
                imgui.end_tab_bar()
        self._export_preselect = False
        # Remember the way the user settled on, so the next export preselects it.
        if active_tab:
            self._set_export_method(active_tab)
        imgui.spacing()
        # The folder-signing key signs plain .knxproj exports. The button is shown on every tab;
        # on the ETS tab a note says the primary Export Through ETS needs no key (ETS re-signs the
        # project itself), so the key only matters for Export Without Certificate there. Child
        # modal: closing it returns to the export dialog.
        if ets_local:
            imgui.text_wrapped(
                S.MYKNX_ETS_KEY_NOTE.format(
                    action=S.MYKNX_ETS_CONFIRM, skip=S.MYKNX_SIGN_SKIP
                )
            )
        if signing_key_is_placeholder():
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(S.SIGNING_KEY_PLACEHOLDER_HINT)
            imgui.pop_style_color()
        if imgui.button(S.SIGNING_KEY_BUTTON, imgui.ImVec2(-1, 0)):
            imgui.open_popup(S.SIGNING_KEY_TITLE)
        self._render_signing_key_modal()
        # OAuth-credentials config modal: opened automatically from "Start 2FA sign-in" when no
        # credentials are available yet (no manual button).
        if self._myknx_open_oauth_config:
            imgui.open_popup(S.MYKNX_OAUTH_TITLE)
            self._myknx_open_oauth_config = False
        self._render_myknx_oauth_modal()

        if ets_local:
            # The installed tool imports and re-exports the project, so it writes the certificate.
            # Confirm is disabled unless an install was found AND its build backend is present.
            # Read after the tab render so a changed ETS 6/5 choice applies on the same frame.
            ets_ready = self._ets_install is not None and self._ets_backend_ok
            # "Export Without Certificate" is the plain .knxproj route (folder-signed, no
            # certificate), the same as on the other tabs and the fast way out of the slow ETS run.
            clicked = dialog_buttons(
                S.MYKNX_ETS_CONFIRM,
                S.MYKNX_SIGN_SKIP,
                S.BTN_CANCEL,
                enabled=[ets_ready, True, True],
            )
            if clicked == 0 and ets_ready:
                self._do_export_via_ets(
                    dest, session, accept_untested=self._ets_accept_untested
                )
                self._export_pending = None
                imgui.close_current_popup()
            elif clicked == 1:
                self._do_export_knxproj(dest, session)
                self._export_pending = None
                imgui.close_current_popup()
            elif clicked == 2:
                self._export_pending = None
                imgui.close_current_popup()
            end_dialog()
            return
        if dongle:
            # The dongle way writes the project into the ETS 6 ProjectStore instead of a file.
            clicked = dialog_buttons(
                S.MYKNX_DONGLE_EXPORT_STORE, S.MYKNX_SIGN_SKIP, S.BTN_CANCEL
            )
            if clicked == 0:
                # ETS 5 ProjectStore export is disabled for now: a fresh ETS 5 store still needs
                # the split manufacturer cache (H/C/A + binary COC/PC/CPC) this writer does not
                # produce yet, without which ETS 5 can crash opening an area with devices. For
                # ETS 5 use the "Export without Certificate" .knxproj route instead (see the
                # steps). Re-enable when the cache is produced:
                # self._begin_projectstore_export(project_store.StoreFormat.ETS5, session)
                self._begin_projectstore_export(project_store.StoreFormat.ETS6, session)
                self._export_pending = None
                imgui.close_current_popup()
                end_dialog()
                return
        else:
            clicked = dialog_buttons(
                S.MYKNX_SIGN_CONFIRM,
                S.MYKNX_SIGN_SKIP,
                S.BTN_CANCEL,
                enabled=[bool(selected_pid) and not logging_in, True, True],
            )
        sign, skip, cancel = clicked == 0, clicked == 1, clicked == 2
        if sign and selected_pid:
            # An OAuth (2FA) session is already authenticated; otherwise sign with username/password.
            if self._myknx_oauth_session is not None:
                signer = session_certificate_signer(
                    self._myknx_oauth_session, selected_pid
                )
            else:
                signer = myknx_certificate_signer(
                    self._myknx_username, self._myknx_password, selected_pid
                )
            self._do_export_knxproj(dest, session, signer)
            self._export_pending = None
            imgui.close_current_popup()
        elif skip:
            self._do_export_knxproj(dest, session)
            self._export_pending = None
            imgui.close_current_popup()
        elif cancel:
            self._export_pending = None
            imgui.close_current_popup()
        end_dialog()

    def _render_myknx_login_tab(self, logging_in: bool) -> str:
        """Credentials, login and license choice. Returns the selected product id ("" if none)."""
        # An ETS running with the same account claims the license for its own session.
        imgui.push_style_color(imgui.Col_.text, status_color("error"))
        imgui.text_wrapped(S.MYKNX_SIGN_ETS_RUNNING)
        imgui.pop_style_color()
        imgui.spacing()
        # Titles in front of the fields. Editing credentials invalidates a previous login.
        if logging_in:
            imgui.begin_disabled()
        _title_in_front(S.MYKNX_SIGN_USERNAME, self._sign_value_x())
        imgui.set_next_item_width(-1)
        user_changed, self._myknx_username = imgui.input_text(
            "##myknx_user", self._myknx_username
        )
        _title_in_front(S.MYKNX_SIGN_PASSWORD, self._sign_value_x())
        imgui.set_next_item_width(-1)
        pw_changed, self._myknx_password = imgui.input_text(
            "##myknx_pw", self._myknx_password, imgui.InputTextFlags_.password
        )
        if logging_in:
            imgui.end_disabled()
        if (user_changed or pw_changed) and self._myknx_products is not None:
            self._myknx_products = None  # credentials changed -> require re-login
            self._myknx_login_error = ""
            self._myknx_oauth_session = None
            self._myknx_2fa_prompt = False
        return self._render_myknx_license_section(logging_in)

    def _sign_value_x(self) -> float:
        """Where the Sign Export fields start in the current window (page)."""
        return imgui.get_cursor_start_pos().x + self._sign_title_w

    def _render_myknx_license_section(self, logging_in: bool) -> str:
        """Login button / license dropdown. Returns the selected product id ("" if none)."""
        if logging_in:
            imgui.text_disabled(S.MYKNX_SIGN_LOGGING_IN)
            if self._myknx_oauth_user_code:
                # Device-code flow: the browser is open; show the code the user must confirm.
                imgui.text_wrapped(
                    S.MYKNX_SIGN_2FA_WAITING.format(code=self._myknx_oauth_user_code)
                )
                if self._myknx_oauth_url:
                    # Show the URL too (selectable), in case the browser did not open.
                    imgui.set_next_item_width(-1)
                    imgui.input_text(
                        "##oauth_url",
                        self._myknx_oauth_url,
                        imgui.InputTextFlags_.read_only,
                    )
            return ""
        if self._myknx_2fa_prompt:
            # 401 is ambiguous (wrong password vs. 2FA account); let the user decide.
            imgui.text_colored(status_color("warning"), S.MYKNX_2FA_PROMPT)
            if imgui.button(S.MYKNX_2FA_REENTER, px_vec2(240, 0)):
                self._myknx_2fa_prompt = False
                self._myknx_products = None  # back to the credential fields
            imgui.same_line()
            if imgui.button(S.MYKNX_2FA_START, px_vec2(200, 0)):
                self._myknx_2fa_prompt = False
                # Need the OAuth client credentials first; if none are cached and ETS is not in a
                # standard path, open the config modal so the user can enter/extract them.
                if (
                    load_myknx_oauth_credentials() is None
                    and not default_myknx_dll_path()
                ):
                    self._myknx_open_oauth_config = True
                else:
                    self._start_myknx_oauth_login()
            return ""
        if self._myknx_products is None:
            can_login = bool(self._myknx_username and self._myknx_password)
            if not can_login:
                imgui.begin_disabled()
            imgui.set_cursor_pos_x(self._sign_value_x())
            if imgui.button(S.MYKNX_SIGN_LOGIN, px_vec2(150, 0)):
                self._start_myknx_login()
            if not can_login:
                imgui.end_disabled()
            return ""
        if self._myknx_login_error:
            imgui.text_colored(
                status_color("error"),
                S.MYKNX_SIGN_LOGIN_FAILED.format(error=self._myknx_login_error),
            )
            return ""
        if not self._myknx_products:
            imgui.text_disabled(S.MYKNX_SIGN_NO_LICENSES)
            return ""
        _title_in_front(S.MYKNX_SIGN_LICENSE, self._sign_value_x())
        current = next(
            (
                lbl
                for pid, lbl, _enabled in self._myknx_products
                if pid == self._myknx_selected_pid
            ),
            self._myknx_products[0][1],
        )
        imgui.set_next_item_width(-1)
        if begin_combo("##myknx_license", current):
            for pid, lbl, enabled in self._myknx_products:
                # Non-cloud/expired licenses stay visible but greyed out and unselectable, so the
                # user sees the whole account and why a license cannot sign online.
                if not enabled:
                    imgui.begin_disabled()
                    imgui.selectable(lbl, False)
                    imgui.end_disabled()
                elif imgui.selectable(lbl, pid == self._myknx_selected_pid)[0]:
                    self._myknx_selected_pid = pid
            end_combo()
        if not any(enabled for _pid, _lbl, enabled in self._myknx_products):
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(S.MYKNX_SIGN_NO_CLOUD_HINT)
            imgui.pop_style_color()
        return self._myknx_selected_pid

    def _do_import_knxproj(self, source: str, dest: str) -> None:
        self._log.info("knxproj import requested", source=source, dest=dest)
        self._import_knxproj_source = source
        self._import_knxproj_dest = dest
        # A network destination asks for consent (work on a local copy) before the import runs.
        self._maybe_consent_then(dest, lambda: self._start_import(None))

    def _start_import(
        self, password: str | None, project_password: str | None = None
    ) -> None:
        """Run the import on a worker thread so the UI stays responsive (the facade holds the shared
        lock, so per-frame reads bail to empty placeholders while it runs)."""
        source, dest = self._import_knxproj_source, self._import_knxproj_dest
        if source is None or dest is None:
            self._log.warning(
                "knxproj import not started",
                source=source or "",
                dest=dest or "",
                reason="missing source or destination",
            )
            return
        if self._import_thread is not None:
            self._log.warning(
                "knxproj import not started; worker busy",
                source=source,
                dest=dest,
                thread=self._import_thread.name,
                alive=self._import_thread.is_alive(),
            )
            return
        self._log.info("importing knxproj", source=source, dest=dest)
        self._import_pw = password
        self._import_project_password = project_password
        self._import_needs_password = False
        self._import_needs_project_password = False
        self._begin_progress(S.IMPORT_PROGRESS_TEXT)
        cancel = threading.Event()
        self._offer_cancel(cancel)
        self._import_thread = threading.Thread(
            target=self._run_import,
            args=(source, dest, password, project_password, cancel),
            daemon=True,
            name="knxproj-import",
        )
        self._import_thread.start()
        self._log.debug("knxproj import dispatched", thread=self._import_thread.name)

    def _run_import(
        self,
        source: str,
        dest: str,
        password: str | None,
        project_password: str | None,
        cancel: threading.Event | None = None,
    ) -> None:
        # Worker thread: only touches services + logging (never imgui). Outcome is read in
        # _poll_import on the UI thread once the thread has finished.
        self._import_needs_password = self._try_import_knxproj(
            source, dest, password, project_password, cancel
        )

    def _poll_import(self) -> None:
        thread = self._import_thread
        if thread is None or thread.is_alive():
            return
        self._log.debug("knxproj import worker finished", thread=thread.name)
        self._import_thread = None
        self._progress_running = False
        if self._import_needs_project_password:
            # An archive with KNX Secure data but no password: the new project needs one.
            password = self._import_pw
            self._request_new_password(
                lambda chosen: self._start_import(password, chosen),
                self._clear_import_prompt,
            )
        elif self._import_needs_password:
            # Wrong password on retry (a password was supplied); otherwise the first prompt.
            self._import_password_error = (
                S.IMPORT_PASSWORD_WRONG if self._import_pw is not None else None
            )
            self._import_password = ""
            self._password_prompt_requested = True
        else:
            self._clear_import_prompt()
            if self._import_notes:
                self._import_notes_intro = S.IMPORT_NOTES_INTRO_IMPORT
                self._import_notes_requested = True

    def _begin_progress(self, text: str) -> None:
        self._progress_text = text
        self._progress_running = True
        self._progress_requested = True
        self._progress_started_at = time.time()
        self._progress_fraction = None
        self._progress_stage = ""
        self._progress_note = ""
        self._progress_cancel = None

    def _prepare_views(self) -> None:
        """After a project opened, on its worker: what the views show is read behind the progress
        dialog, which says so (the devices are all loaded by then)."""
        self.set_progress(None, S.PROGRESS_PREPARING_VIEWS)
        self._project_service.prepare_views()

    def set_progress(
        self, fraction: float | None, stage: str = "", *, note: str = ""
    ) -> None:
        """Update the progress modal from a worker: ``fraction`` in [0,1] for a determinate bar,
        or None for the indeterminate animation. ``stage`` is an optional sub-step label (one
        line), ``note`` an optional explanation of the step (wrapped, under the title)."""
        self._progress_fraction = fraction
        self._progress_stage = stage
        self._progress_note = note

    def _offer_cancel(self, cancel: threading.Event) -> None:
        """Show Cancel in the progress modal: it sets ``cancel`` (the worker stops at its next
        check) and says so until the worker ends."""

        def request() -> None:
            cancel.set()
            self.set_progress(None, S.PROGRESS_CANCELLING)

        self._progress_cancel = request

    def _cancel_no_longer_possible(self) -> None:
        """Hide Cancel from the progress modal (called by a worker that started storing)."""
        self._progress_cancel = None

    def _run_bg(
        self,
        text: str,
        fn: "Callable[[], None]",
        *,
        cancel: threading.Event | None = None,
    ) -> None:
        """Run ``fn`` on a worker thread behind the progress modal. ``fn`` must hold the shared IO
        lock while it writes so per-frame UI reads bail (see ProjectService/CatalogService). With
        ``cancel``, the modal offers Cancel, which sets it."""
        if self._bg_thread is not None or self._import_thread is not None:
            busy_threads: dict[str, Any] = {}
            if self._bg_thread is not None:
                busy_threads["background_thread"] = self._bg_thread.name
                busy_threads["background_alive"] = self._bg_thread.is_alive()
            if self._import_thread is not None:
                busy_threads["import_thread"] = self._import_thread.name
                busy_threads["import_alive"] = self._import_thread.is_alive()
            self._log.warning(
                "background task not started; worker busy",
                task=text,
                **busy_threads,
            )
            return
        self._begin_progress(text)
        if cancel is not None:
            self._offer_cancel(cancel)

        def worker() -> None:
            try:
                fn()
            except Exception as e:
                self._log.error(
                    "background task failed", error=f"{type(e).__name__}: {e}"
                )

        self._bg_thread = threading.Thread(
            target=worker, daemon=True, name="background-task"
        )
        self._bg_thread.start()
        self._log.debug(
            "background task dispatched", task=text, thread=self._bg_thread.name
        )

    def _can_run_bg(self) -> bool:
        """Whether _run_bg would run a task now, and no question of the task before is left. Such a
        question comes over the UI thread's queue and is a popup only at the end of the next frame,
        so two frames without a task or a popup are needed."""
        return (
            self._bg_thread is None
            and self._import_thread is None
            and self._idle_frames >= 2
        )

    def _count_idle_frames(self) -> None:
        busy = (
            self._bg_thread is not None
            or self._import_thread is not None
            # Requests are left for the next frame, a question of the task may be among them.
            or self._ui_executor.pending
            or _any_popup_open()
            # The file chosen there starts a task.
            or file_dialogs.any_open()
        )
        self._idle_frames = 0 if busy else self._idle_frames + 1

    def _poll_bg(self) -> None:
        if self._bg_thread is not None and not self._bg_thread.is_alive():
            self._log.debug(
                "background task worker finished", thread=self._bg_thread.name
            )
            self._bg_thread = None
            self._progress_running = False
            self._progress_cancel = None
        # A followup can start the next task; the others then wait for that one.
        while (
            self._bg_followups
            and self._bg_thread is None
            and self._import_thread is None
        ):
            self._bg_followups.popleft()()

    def _after_bg(self, fn: "Callable[[], None]") -> None:
        """Run ``fn`` on the UI thread once the running background task is over, so it can start
        the next one. Any thread, also the task itself: handed to ``_ui_executor`` from there,
        ``fn`` would run while the task still counts as running, and ``_run_bg`` would refuse
        the next one."""
        self._bg_followups.append(fn)

    def _render_progress_modal(self) -> None:
        # Without input the window drops to the idle refresh rate, at which a progress bar looks
        # frozen; it keeps redrawing at the active rate while work is in progress (in the browser
        # view twice a second: its animations move in steps that often, every frame is sent).
        idling = hello_imgui.get_runner_params().fps_idling
        # Do not let a burst of queued requests wait for the desktop's 6 Hz idle frames.
        if self._ui_executor.pending and web.active_hub is None:
            idling.fps_idle = idling.fps_max
        else:
            idling.fps_idle = progress_fps() if self._progress_running else _FPS_IDLE
        if self._progress_requested:
            imgui.open_popup(S.PROGRESS_TITLE)
            self._progress_requested = False
        # Keep auto-resize (height fits content) but enforce a comfortable minimum width so long
        # device names in the status line don't wrap into a cramped, tall popup; on a phone no
        # wider than its screen.
        room = screen_room()
        if not begin_dialog(S.PROGRESS_TITLE, min_width=560.0):
            return
        imgui.text_wrapped(self._progress_text)
        if self._progress_note:
            imgui.push_style_color(
                imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
            )
            imgui.text_wrapped(self._progress_note)
            imgui.pop_style_color()
        elapsed = time.time() - self._progress_started_at
        fraction = self._progress_fraction
        # The window's content width, at least 520 px (or what the screen leaves): a stretch (-1)
        # bar inside an auto-resizing modal feeds back and shrinks it, a fixed width leaves a
        # wider margin on the right.
        least = min(px(520.0), room - 2 * imgui.get_style().window_padding.x)
        bar_size = imgui.ImVec2(max(least, imgui.get_content_region_avail().x), 0.0)
        if fraction is not None:
            fraction = max(0.0, min(1.0, fraction))
            imgui.progress_bar(fraction, bar_size, f"{fraction * 100:0.0f}%")
        else:
            busy_bar("##progress_busy", bar_size)
        # The current step, shortened with "…" where it would reach them, and the seconds so far
        # right-aligned with the bar on the same line.
        seconds = f"{elapsed:0.0f}s"
        seconds_width = imgui.calc_text_size(seconds).x
        right = imgui.get_cursor_pos_x() + bar_size.x - seconds_width
        stage = self._progress_stage
        if stage:
            room = bar_size.x - seconds_width - imgui.get_style().item_spacing.x
            shown = fit_text(stage, room)
            imgui.text_disabled(shown)
            if shown != stage and imgui.is_item_hovered():
                imgui.set_tooltip(stage)
            imgui.same_line()
        imgui.set_cursor_pos_x(max(right, imgui.get_cursor_pos_x()))
        imgui.text_disabled(seconds)
        cancel = self._progress_cancel
        if cancel is not None and dialog_buttons(S.BTN_CANCEL) == 0:
            self._progress_cancel = None
            cancel()
        if not self._progress_running:
            imgui.close_current_popup()
        end_dialog()

    def _try_import_knxproj(
        self,
        source: str,
        dest: str,
        password: str | None,
        project_password: str | None = None,
        cancel: threading.Event | None = None,
    ) -> bool:
        """Attempt the import. Returns ``True`` if a password is required (or wrong) and the caller
        should prompt; ``False`` on success, cancel (``cancel`` set before the new project was
        installed) or any other failure (which is logged)."""
        from xknxproject.exceptions import (
            InvalidPasswordException,
            XknxProjectException,
        )

        def report(done: int, total: int, label: str = "") -> None:
            text = S.PROGRESS_DEVICES.format(done=done, total=total)
            self.set_progress(
                done / total if total else None,
                f"{text} — {label}" if label else text,
            )

        self._project_service.build_progress = report
        self._import_notes = []
        try:
            self._project_service.import_knxproj(
                Path(source),
                Path(dest),
                password=password,
                project_password=project_password,
                cancel=cancel,
                committing=self._cancel_no_longer_possible,
            )
            self._prepare_views()
            # Import opens the freshly built .xknx; record it in Open Recent like a normal open.
            self._add_recent(dest)
            # Lossy-import notes detected during the build; _poll_import raises the readable modal on
            # the UI thread when this is non-empty (setting state here is thread-safe; imgui is not).
            self._import_notes = self._project_service.get_import_notes()
            if self._project_service.mirroring_active:
                self._mirror_notice = str(self._project_service.mirror_home)
        except ImportCancelled:
            self._log.info("knxproj import cancelled", source=source)
            self._knxprod_result = S.IMPORT_CANCELLED
        except InvalidPasswordException:
            return True
        except ProjectPasswordRequired:
            self._import_needs_project_password = True
        except ProjectStorageError as e:
            # A location that can't host the SQLite project (network share, read-only). The toast
            # system surfaces this error record; keep the text short and actionable.
            self._log.error("Cannot save the project here", source=source, error=str(e))
        except XknxProjectException as e:
            self._log.error("knxproj import failed", source=source, error=str(e))
        except Exception as e:
            # Runs on a worker thread: never let an unexpected error kill the thread silently, or
            # the UI would wait on a spinner that never clears. Log and report as a plain failure.
            self._log.error(
                "knxproj import error", source=source, error=f"{type(e).__name__}: {e}"
            )
        finally:
            self._project_service.build_progress = None
        return False

    def _render_import_password_modal(self) -> None:
        if self._password_prompt_requested:
            imgui.open_popup(S.IMPORT_PASSWORD_TITLE)
            self._password_prompt_requested = False
        if not begin_dialog(S.IMPORT_PASSWORD_TITLE, width=420.0):
            return
        imgui.text_wrapped(S.IMPORT_PASSWORD_PROMPT)
        imgui.set_next_item_width(-1)
        focus_when_appearing()
        submitted, self._import_password = imgui.input_text(
            "##import-password",
            self._import_password,
            imgui.InputTextFlags_.password | imgui.InputTextFlags_.enter_returns_true,
        )
        if self._import_password_error:
            imgui.text_colored(status_color("error"), self._import_password_error)
        clicked = dialog_buttons(S.BTN_OK, S.BTN_CANCEL)
        confirm = clicked == 0 or submitted
        cancel = clicked == 1
        source, dest = self._import_knxproj_source, self._import_knxproj_dest
        if confirm and source is not None and dest is not None:
            # Retry on a worker thread; _poll_import re-opens this modal if the password was wrong.
            imgui.close_current_popup()
            self._start_import(self._import_password)
        elif cancel:
            self._clear_import_prompt()
            imgui.close_current_popup()
        end_dialog()

    def _maybe_consent_then(self, home: str, action: Callable[[], None]) -> None:
        """Run ``action`` now, or — if ``home`` is a location SQLite can't use (network share) —
        ask the user first and run it only on consent. The mirroring itself happens in the facade."""
        if self._project_service.location_needs_local_copy(Path(home)):
            self._network_consent_home = home
            self._network_consent_action = action
            self._network_consent_requested = True
        else:
            action()

    def _maybe_overwrite_then(
        self,
        path: str,
        action: Callable[[], None],
        *,
        save_in_place_ok: bool = False,
        default_suffix: str | None = None,
        confirmed: bool = False,
    ) -> None:
        """Run ``action`` now, or — if ``path`` already exists — ask for overwrite confirmation
        first. This is the one confirmation on every OS: the native save dialogs are opened with
        ``force_overwrite`` (no prompt of their own, which they do not show the same way on every
        OS). ``confirmed`` skips it for a path the save dialog already confirmed (the XDG portal
        always asks), unless a suffix is appended to it here. ``save_in_place_ok`` skips
        the prompt when the target is the currently-open project itself (a plain save is no loss);
        it is NOT set for New/Import/Export, which would replace that file with different content.
        ``default_suffix`` mirrors the suffix the action appends to a suffixless path (``.xknx`` for
        New/Save-as/Import): without it the existence check would test the raw, suffixless path and
        silently overwrite the real target. Requests queue so a second dialog resolving
        mid-confirmation never drops the first action."""
        if default_suffix is not None and not Path(path).suffix:
            path = str(Path(path).with_suffix(default_suffix))
            confirmed = False
        target = Path(path)
        current = self._project_service.path
        same_as_open = (
            save_in_place_ok
            and current is not None
            and target.resolve() == current.resolve()
            # Another file at its place would be lost.
            and self._project_service.file_in_place
        )
        if target.exists() and not same_as_open and not confirmed:
            self._overwrite_queue.append((path, action))
        else:
            action()

    def _render_overwrite_modal(self) -> None:
        if not self._overwrite_queue:
            return
        # Don't steal the stage from another modal — the action of a prior confirmation may have
        # opened one (e.g. Export opens the MyKnx sign prompt).
        if not _keep_popup_open(S.OVERWRITE_TITLE):
            return
        if not begin_dialog(S.OVERWRITE_TITLE, width=460.0):
            return
        path, action = self._overwrite_queue[0]
        target = Path(path)
        with heading():
            imgui.text_wrapped(S.OVERWRITE_HEADING.format(name=target.name))
        imgui.text_wrapped(S.OVERWRITE_PROMPT.format(dir=str(target.parent)))
        clicked = dialog_buttons(S.BTN_OVERWRITE, S.BTN_CANCEL)
        replace, cancel = clicked == 0, clicked == 1
        if replace or cancel:
            # Pop and close before running the action: the action may open its own modal (e.g. the
            # export sign prompt), and a queued request re-opens this popup on the next frame.
            self._overwrite_queue.pop(0)
            imgui.close_current_popup()
            if replace:
                action()
        end_dialog()

    def _render_network_consent_modal(self) -> None:
        if self._network_consent_requested:
            imgui.open_popup(S.NETWORK_CONSENT_TITLE)
            self._network_consent_requested = False
        if not begin_dialog(S.NETWORK_CONSENT_TITLE, width=460.0):
            return
        imgui.text_wrapped(
            S.NETWORK_CONSENT_PROMPT.format(home=self._network_consent_home or "")
        )
        clicked = dialog_buttons(S.NETWORK_CONSENT_USE_LOCAL, S.BTN_CANCEL)
        use_local, cancel = clicked == 0, clicked == 1
        if use_local:
            action = self._network_consent_action
            self._network_consent_action = None
            imgui.close_current_popup()
            if action is not None:
                action()
        elif cancel:
            self._network_consent_action = None
            self._clear_import_prompt()  # harmless when opening (import fields are None)
            imgui.close_current_popup()
        end_dialog()

    def _render_url_prompt_modal(self) -> None:
        # In the browser UI a folder would be one on the server, so product files are uploaded.
        files = web.active_hub is not None
        title = S.URL_PROMPT_TITLE_FILES if files else S.URL_PROMPT_TITLE
        if self._url_prompt_requested:
            imgui.open_popup(title)
            self._url_prompt_requested = False
        if not begin_dialog(title, width=560.0):
            return
        imgui.text_wrapped(S.URL_PROMPT_HINT)
        imgui.spacing()
        imgui.set_next_item_width(-1)
        submitted, self._url_input = imgui.input_text(
            "##load-url", self._url_input, imgui.InputTextFlags_.enter_returns_true
        )
        url = self._url_input.strip()
        imgui.spacing()
        if files:
            imgui.text_wrapped(S.URL_PROMPT_FILES_HINT)
            if imgui.button(S.URL_PROMPT_CHOOSE_FILES):
                imgui.close_current_popup()
                self._url_files_dialog = file_dialogs.open_file(
                    S.FILES_IMPORT_TITLE,
                    "",
                    [
                        S.FILES_IMPORT_FILTER,
                        "*.knxprod *.vd1 *.vd2 *.vd3 *.vd4 *.vd5 *.zip *.xml",
                        S.FILE_DIALOG_ALL_FILES,
                        "*",
                    ],
                    pfd.opt.multiselect,
                )
        else:
            imgui.text_wrapped(S.URL_PROMPT_FOLDER_HINT)
            if imgui.button(S.URL_PROMPT_BROWSE_FOLDER):
                imgui.close_current_popup()
                self._url_folder_dialog = file_dialogs.select_folder(
                    S.FOLDER_IMPORT_TITLE
                )
        imgui.spacing()
        clicked = dialog_buttons(S.URL_PROMPT_LOAD, S.URL_PROMPT_CANCEL)
        load = clicked == 0 or submitted
        cancel = clicked == 1
        if load and url:
            imgui.close_current_popup()
            self._start_url_import(url)
        elif cancel:
            imgui.close_current_popup()
        end_dialog()

    def _render_new_project_modal(self) -> None:
        if self._new_project_requested:
            imgui.open_popup(S.NEW_PROJECT_TITLE)
            self._new_project_requested = False
        if not begin_dialog(S.NEW_PROJECT_TITLE, width=420.0):
            return
        styles = (
            (GroupAddressStyle.FREE, S.NEW_PROJECT_STYLE_FREE),
            (GroupAddressStyle.TWO_LEVEL, S.NEW_PROJECT_STYLE_TWO_LEVEL),
            (GroupAddressStyle.THREE_LEVEL, S.NEW_PROJECT_STYLE_THREE_LEVEL),
        )
        imgui.text_disabled(S.NEW_PROJECT_NAME_LABEL)
        imgui.set_next_item_width(-1)
        _, self._new_project_name = imgui.input_text(
            "##new_project_name", self._new_project_name
        )
        imgui.spacing()
        imgui.text_disabled(S.NEW_PROJECT_STYLE_LABEL)
        imgui.set_next_item_width(-1)
        current = next(
            label for style, label in styles if style is self._new_project_style
        )
        if begin_combo("##new_project_style", current):
            for style, label in styles:
                if imgui.selectable(label, style is self._new_project_style)[0]:
                    self._new_project_style = style
            end_combo()
        clicked = dialog_buttons(S.NEW_PROJECT_CREATE, S.BTN_CANCEL)
        if clicked == 0:
            imgui.close_current_popup()
            self._open_new_project_save_dialog()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _start_url_import(self, url: str) -> None:
        """Download ``url`` on a worker thread and import it as a product source (behind the progress
        modal). Handles a .knxprod, an OpenKNX release ZIP, or a raw KNX product XML."""

        cancel = threading.Event()

        def worker() -> None:
            try:
                # OpenKNX/monolithic product XML carries no <MasterData>; we wrap it with the global
                # master (fetched+cached, not bundled). Unavailable offline on a first run.
                master = master_xml_bytes()
                if master is None:
                    raise RuntimeError(
                        "KNX master data unavailable (offline and not cached) — connect to the "
                        "internet once so it can be downloaded, then retry"
                    )
                data = _download_bytes(_resolve_download_url(url), cancel=cancel)
                # The import holds the shared IO lock while it writes (per-frame catalog reads
                # bail meanwhile), not while it converts; then device resolution is rebuilt.
                imported = self._catalog_service.import_product_source_contents(
                    data,
                    master,
                    cancel=cancel,
                    progress=self._conversion_progress,
                    parsed_share=self._parsed_share,
                )
                self._project_service.refresh_catalog_resolution(rebuild=True)
            except ImportCancelled:
                self._log.info("load from url cancelled", url=url)
                self._knxprod_result = S.IMPORT_CANCELLED
                return
            except Exception as e:
                self._log.error(
                    "load from url failed", url=url, error=f"{type(e).__name__}: {e}"
                )
                self._knxprod_result = S.URL_IMPORT_FAILED.format(error=str(e))
                return
            added = imported.products
            new = sum(imported.is_new(product) for product in added)
            self._log.info("loaded from url", url=url, versions=len(added), new=new)
            if added:
                self._import_rows_result = (
                    _import_summary(len(added), new, url),
                    self._product_import_rows(added, imported.new),
                )
            else:
                self._knxprod_result = S.URL_IMPORT_EMPTY

        self._run_bg(S.URL_DOWNLOADING, worker, cancel=cancel)

    def _start_folder_import(self, folder: str) -> None:
        """Import every supported product source found under ``folder`` on a worker thread: a
        .knxprod, a .vd1-.vd5 product database, an OpenKNX release ZIP, or a raw KNX product XML.
        Files that are not a product source are skipped."""

        def candidates() -> list[Path]:
            from xknxeditor.prod.vd import is_vd_file

            return sorted(
                p
                for p in Path(folder).rglob("*")
                if p.is_file()
                and (
                    p.suffix.lower() in (".knxprod", ".zip", ".xml")
                    or is_vd_file(p.name)
                )
            )

        self._start_product_files_import(
            folder,
            candidates,
            (S.FOLDER_IMPORTING, S.FOLDER_IMPORT_EMPTY, S.FOLDER_IMPORT_FAILED),
        )

    def _start_files_import(self, paths: list[str]) -> None:
        """Import the product files chosen in the browser UI (uploaded, or in its file folder) on a
        worker thread, as :meth:`_start_folder_import` does for a folder's files."""
        self._start_product_files_import(
            ", ".join(Path(p).name for p in paths),
            lambda: [Path(p) for p in paths],
            (S.FILES_IMPORTING, S.FILES_IMPORT_EMPTY, S.FILES_IMPORT_FAILED),
        )

    def _start_product_files_import(
        self,
        source: str,
        candidates: Callable[[], list[Path]],
        texts: tuple[str, str, str],
    ) -> None:
        """Import each product source ``candidates()`` lists on a worker thread; files that are not
        a product source are skipped. The imported versions are listed afterwards under ``source``.
        ``texts``: progress, nothing new, failed. Cancel stops before the next file (and within a
        file's import, which then stores nothing); the files imported before are kept and listed."""
        importing, empty, failed = texts
        cancel = threading.Event()

        def worker() -> None:
            try:
                master = master_xml_bytes()
                if master is None:
                    raise RuntimeError(
                        "KNX master data unavailable (offline and not cached) — connect to the "
                        "internet once so it can be downloaded, then retry"
                    )
                added_all: list[ProductSummary] = []
                new_keys: set[tuple[str, str]] = set()
                for path in candidates():
                    if cancel.is_set():
                        break
                    try:
                        data = path.read_bytes()
                        # Takes the IO lock to write, after converting (see _start_url_import).
                        imported = self._catalog_service.import_product_source_contents(
                            data,
                            master,
                            cancel=cancel,
                            progress=self._conversion_progress,
                            parsed_share=self._parsed_share,
                        )
                    except ImportCancelled:
                        break
                    except Exception as e:
                        self._log.debug(
                            "skipped file in product import",
                            path=str(path),
                            error=f"{type(e).__name__}: {e}",
                        )
                        continue
                    added_all.extend(imported.products)
                    new_keys |= imported.new
                # Two identical files map to the same stored archive, so drop repeats while keeping
                # first-seen order.
                seen: set[tuple[str, str]] = set()
                deduped: list[ProductSummary] = []
                for product in added_all:
                    key = (product.product_ref_id, product.hardware2program_ref_id)
                    if key not in seen:
                        seen.add(key)
                        deduped.append(product)
                added_all = deduped
                new = len(seen & new_keys)
                self._project_service.refresh_catalog_resolution(rebuild=True)
            except Exception as e:
                self._log.error(
                    "product import failed",
                    source=source,
                    error=f"{type(e).__name__}: {e}",
                )
                self._knxprod_result = failed.format(error=str(e))
                return
            self._log.info(
                "imported products", source=source, versions=len(added_all), new=new
            )
            if added_all:
                self._import_rows_result = (
                    _import_summary(len(added_all), new, source),
                    self._product_import_rows(added_all, new_keys),
                )
            else:
                self._knxprod_result = S.IMPORT_CANCELLED if cancel.is_set() else empty

        self._run_bg(importing, worker, cancel=cancel)

    def _clear_import_prompt(self) -> None:
        self._import_knxproj_source = None
        self._import_knxproj_dest = None
        self._import_password = ""
        self._import_password_error = None
        self._import_project_password = None

    def _do_new_project(self, path: str) -> None:
        name = self._new_project_name.strip() or None
        self._project_service.new(
            Path(path),
            name=name,
            group_address_style=self._new_project_style,
            building_name=name,
        )
        self._add_recent(path)
        self._log.info("project created", path=path)

    def _do_save_as(self, path: str, session: int) -> None:
        """Save the project of ``session`` to ``path``, not one opened since the file was asked
        for."""
        service = self._project_service
        # An import or open in the background may switch the project while this waits for the
        # lock: only the project that is saved here is removed from its old place.
        with self._catalog_service.io_lock:
            if service.download_generation != session:
                self._refuse_save_as(path)
                return
            untitled = service.path if service.is_untitled else None
            try:
                saved = service.save_as(Path(path))
            except (OSError, sqlite3.Error) as e:
                # The project is still open.
                self._log.error("save as failed", path=path, error=str(e), shown=True)
                self._toasts.add(
                    S.SAVE_AS_FAILED.format(path=path, error=str(e)), "error", 15.0
                )
                return
            if (
                saved is not None
                and untitled is not None
                and not same_file(str(untitled), str(saved))
            ):
                self._remove_untitled(untitled)
        if saved is not None:
            self._add_recent(str(saved))
            self._flash_toast(S.SAVE_AS_OK.format(name=saved.name))

    def _refuse_save_as(self, path: str) -> None:
        self._log.warning(
            "save as refused: another project is open", path=path, shown=True
        )
        self._warn_toast(S.SAVE_AS_OTHER_PROJECT.format(path=path))

    def _new_untitled_project(self) -> None:
        """Create a project the user has not named yet, so closing the Welcome screen never leaves
        the app project-less. It stays in the app's data folder and in Open Recent, however the
        app ends; Save As… moves it to a real, user-chosen location."""
        service = self._project_service
        path = service.new_untitled()
        self._add_recent(str(path))
        guid = service.ensure_guid()
        # With a local copy at work, the file itself does not tell what was changed: it stays.
        self._fresh_untitled = (
            None if service.mirroring_active else (path, _file_digest(path), guid)
        )
        self._toasts.add(
            S.UNTITLED_NOTICE.format(recent=S.MENU_OPEN_RECENT, save_as=S.MENU_SAVE_AS),
            "success",
            10.0,
        )
        self._log.info("untitled project created", path=str(path))

    def _drop_unchanged_untitled(self) -> None:
        """Once the untitled project made last is closed: remove it if nothing was ever written to
        it, so starts without any work leave no empty projects behind. Called every frame and at
        the exit. Not while an open or import runs: that closes a project before it opens one,
        maybe the same one again."""
        if self._fresh_untitled is None:
            return
        if self._bg_thread is not None or self._import_thread is not None:
            return
        lock = self._catalog_service.io_lock
        # Not waited for on the UI thread: the next frame tries again.
        if not lock.acquire(blocking=False):
            return
        try:
            path, content, guid = self._fresh_untitled
            current = self._project_service.path
            if current is not None and same_file(str(current), str(path)):
                return
            self._fresh_untitled = None
            with contextlib.suppress(OSError):
                # A recording of the Group Monitor belongs to the project, but is a file apart.
                recorded = persistence.load(persistence.group_file(guid, ""))
                if not recorded and _file_digest(path) == content:
                    self._remove_untitled(path)
        finally:
            lock.release()

    def _remove_untitled(self, path: Path) -> None:
        """Delete the file of an untitled project (empty, or saved elsewhere), unless another
        editor has it open."""
        if with_project(str(path), others()):
            return
        try:
            path.unlink(missing_ok=True)
        except OSError as e:
            self._log.warning(
                "untitled project not removed", path=str(path), error=str(e)
            )
            return
        self._remove_recent(str(path))
        self._log.info("untitled project removed", path=str(path))

    def _do_open_project(
        self,
        path: str,
        *,
        open_anyway: bool = False,
        password_file: str | None = None,
        password: str | None = None,
    ) -> None:
        """Open the project at ``path`` (or import it); an ``.xknx`` with the password in the
        first line of ``password_file`` (--password-file), else ``password``, instead of asking
        for it."""
        suffix = Path(path).suffix.lower()
        self._log.info(
            "routing open project",
            path=path,
            is_knxproj=suffix == ".knxproj",
            is_xml=suffix == ".xml",
            is_xknx=suffix == ".xknx",
        )
        # A .knxproj is a project archive, not an .xknx SQLite document. If one is picked here (a common
        # mix-up), route it through the importer instead of trying to open it as a database.
        if suffix == ".knxproj":
            self._log.info(
                "open project route selected", path=path, route="knxproj import"
            )
            self._prompt_import_dest(path)
            return

        # An ETS group-address export is a plain .xml holding only the GA tree. Detect it and route
        # it through its own importer (builds a new project whose GA tree mirrors the export).
        if suffix == ".csv":
            self._log.info(
                "open project route selected", path=path, route="ga csv import"
            )
            self._prompt_ga_export_dest(path)
            return
        if suffix == ".xml":
            is_ga_export = self._project_service.is_ga_export(Path(path))
            self._log.debug(
                "xml project classification", path=path, ga_export=is_ga_export
            )
            if is_ga_export:
                self._log.info(
                    "open project route selected", path=path, route="ga export import"
                )
                self._prompt_ga_export_dest(path)
                return

        self._log.info(
            "open project route selected",
            path=path,
            route="xknx open" if suffix == ".xknx" else "project open",
        )

        # A recent entry (or a startup default) may point at a file that was moved or deleted. Report
        # it clearly (a red toast via the error log) and drop it from the recent list, instead of
        # failing later on the opaque SQLite "unable to open database file" error. can_open() also
        # accepts a network home whose file is missing but has a local mirror (crash recovery).
        if not self._project_service.can_open(Path(path)):
            self._log.error("project file no longer exists", path=path)
            self._remove_recent(path)
            self._backups_plugin.offer_restore(path, "")
            return
        # Another editor has it open: ask first, as two editors would overwrite each other's changes.
        if not open_anyway:
            elsewhere = with_project(path, others())
            if elsewhere:
                self._elsewhere = (path, elsewhere, password_file, password)
                return

        def report(done: int, total: int, label: str = "") -> None:
            text = S.PROGRESS_DEVICES.format(done=done, total=total)
            self.set_progress(
                done / total if total else None,
                f"{text} — {label}" if label else text,
            )

        if password_file is not None:
            try:
                password = read_password_file(password_file)
            except OSError as e:
                # Opened as without the file: a protected project asks for its password.
                self._log.error(
                    "cannot read the project password file",
                    path=password_file,
                    error=str(e),
                )
        self._open_xknx(path, report, password, consented=False)

    def _open_xknx(
        self,
        path: str,
        report: Callable[[int, int, str], None],
        password: str | None = None,
        *,
        consented: bool | None = None,
        on_conflict: Choice | None = None,
    ) -> None:
        """Open the ``.xknx`` at ``path`` behind the progress modal. A protected project asks for
        its password (also when ``password`` is wrong); one with KNX Secure data but no password
        asks to set one. A project on a network location asks for consent to work on a local
        copy first, unless ``consented`` (by default: when a password is given, as the password
        prompt is answered after that question), and, when both the file there and the local copy
        changed, which one to open, unless ``on_conflict`` says so."""

        # The application programs parsed, out of how many, and the share of their XML.
        counted = [0, 0]
        parsed: list[float | None] = [None]

        def show_products() -> None:
            done, total = counted
            share = parsed[0]
            if share is None and total:
                share = done / total
            self.set_progress(
                share,
                S.PROGRESS_PROJECT_PRODUCTS_COUNT.format(done=done, total=total)
                if total
                else S.PROGRESS_PROJECT_PRODUCTS,
                note=S.PROGRESS_PROJECT_PRODUCTS_NOTE,
            )

        def products(done: int, total: int) -> None:
            counted[:] = [done, total]
            if not total:
                parsed[0] = None
            show_products()

        def products_parsed(share: float) -> None:
            parsed[0] = share
            show_products()

        def worker() -> None:
            self._project_service.build_progress = report
            self._project_service.product_import_progress = products
            self._project_service.product_import_share = products_parsed
            try:
                self._project_service.open(
                    Path(path), password, on_conflict=on_conflict
                )
                self._prepare_views()
                self._add_recent(path)
                if self._project_service.mirroring_active:
                    self._mirror_notice = str(self._project_service.mirror_home)
                self._read_only_notice = self._project_service.read_only_notice
                self._require_password_if_secure()
            except ProjectPasswordRequired:
                self._request_open_password(path, None, on_conflict)
            except InvalidProjectPassword:
                self._request_open_password(path, S.IMPORT_PASSWORD_WRONG, on_conflict)
            except LocalCopyConflict as e:
                self._copy_conflict = (e, open_version)
            except ProjectStorageError as e:
                # The file lives somewhere SQLite can't operate (network share, read-only dir).
                self._log.error("Cannot open the project here", path=path, error=str(e))
            except (ValueError, SQLAlchemyError, FileNotFoundError) as e:
                # A missing/stale/corrupt file must not take down the app (e.g. the demo project
                # opened at startup, or a bad file picked via "Open Project"). Its newest backup
                # is offered.
                self._log.error("could not open project", path=path, error=str(e))
                self._backups_plugin.offer_restore(path, str(e))
            finally:
                self._project_service.build_progress = None
                self._project_service.product_import_progress = None
                self._project_service.product_import_share = None

        def open_version(choice: Choice) -> None:
            self._open_xknx(path, report, password, consented=True, on_conflict=choice)

        # Open on a worker thread behind the spinner: building a large project's device view is slow.
        # A network location asks for consent first (work on a local copy), then runs the worker.
        if consented if consented is not None else password is not None:
            self._run_bg(S.PROGRESS_OPEN_PROJECT, worker)
            return
        self._maybe_consent_then(
            path, lambda: self._run_bg(S.PROGRESS_OPEN_PROJECT, worker)
        )

    def _render_copy_conflict_modal(self) -> None:
        """Ask which version of a project to open when the file on the network drive and the
        local copy both changed."""
        title = f"{S.COPY_CONFLICT_TITLE}###copy-conflict"
        # Opened once the open's worker (and its progress modal) is gone.
        if (
            self._copy_conflict is not None
            and self._bg_thread is None
            and not _any_popup_open()
        ):
            imgui.open_popup(title)
        if not begin_dialog(title, width=560.0):
            return
        if self._copy_conflict is None:
            imgui.close_current_popup()
            end_dialog()
            return
        conflict, open_version = self._copy_conflict
        network, local = (
            MISSING if moment is None else date_time_text(moment)
            for moment in (conflict.network_changed, conflict.local_changed)
        )
        imgui.text_wrapped(
            S.COPY_CONFLICT_TEXT.format(
                name=conflict.home.name, network=network, local=local
            )
        )
        clicked = dialog_buttons(
            S.COPY_CONFLICT_USE_LOCAL, S.COPY_CONFLICT_USE_NETWORK, S.BTN_CANCEL
        )
        if clicked is not None:
            self._copy_conflict = None
            imgui.close_current_popup()
        if clicked in (0, 1):
            open_version("local" if clicked == 0 else "network")
        end_dialog()

    def _request_open_password(
        self, path: str, error: str | None, on_conflict: Choice | None = None
    ) -> None:
        # Worker thread: only flags; the modal opens on the UI thread.
        self._open_password_conflict = on_conflict
        self._open_password_path = path
        self._open_password = ""
        self._open_password_error = error
        self._open_password_requested = True

    def _render_open_password_modal(self) -> None:
        title = f"{S.IMPORT_PASSWORD_TITLE}###open-password"
        # Opened once the open's worker (and its progress modal) is gone.
        if self._open_password_requested and self._bg_thread is None:
            imgui.open_popup(title)
            self._open_password_requested = False
        if not begin_dialog(title, width=420.0):
            return
        imgui.text_wrapped(S.OPEN_PASSWORD_PROMPT)
        imgui.set_next_item_width(-1)
        focus_when_appearing()
        submitted, self._open_password = imgui.input_text(
            "##open-password",
            self._open_password,
            imgui.InputTextFlags_.password | imgui.InputTextFlags_.enter_returns_true,
        )
        if self._open_password_error:
            imgui.text_colored(status_color("error"), self._open_password_error)
        clicked = dialog_buttons(S.BTN_OK, S.BTN_CANCEL)
        path = self._open_password_path
        if (clicked == 0 or submitted) and path is not None and self._open_password:
            imgui.close_current_popup()
            password, self._open_password = self._open_password, ""

            def report(done: int, total: int, label: str = "") -> None:
                text = S.PROGRESS_DEVICES.format(done=done, total=total)
                self.set_progress(
                    done / total if total else None,
                    f"{text} — {label}" if label else text,
                )

            self._open_xknx(
                path, report, password, on_conflict=self._open_password_conflict
            )
        elif clicked == 1:
            self._open_password_path = None
            self._open_password = ""
            imgui.close_current_popup()
        end_dialog()

    def _ask_vd_password(self, retry: Callable[[], None]) -> None:
        """Ask for a product database's password; ``retry`` runs once it is stored."""
        self._vd_password_retry = retry
        self._vd_password_requested = True

    def _render_vd_password_modal(self) -> None:
        title = f"{S.VD_PASSWORD_TITLE}###vd-password"
        # Opened once the import's worker (and its progress modal) is gone.
        if self._vd_password_requested and self._bg_thread is None:
            imgui.open_popup(title)
            self._vd_password_requested = False
        if not begin_dialog(title, width=440.0):
            return
        imgui.text_wrapped(S.VD_PASSWORD_PROMPT)
        imgui.set_next_item_width(-1)
        focus_when_appearing()
        submitted, self._vd_password = imgui.input_text(
            "##vd-password",
            self._vd_password,
            imgui.InputTextFlags_.password | imgui.InputTextFlags_.enter_returns_true,
        )
        imgui.spacing()
        imgui.push_text_wrap_pos(0.0)
        imgui.text_disabled(S.VD_PASSWORD_HINT)
        imgui.pop_text_wrap_pos()
        _link(_VD_PASSWORD_HINT_URL)
        clicked = dialog_buttons(S.BTN_OK, S.BTN_CANCEL)
        retry = self._vd_password_retry
        if (clicked == 0 or submitted) and self._vd_password:
            from editor_gui.plugins.catalog.service import store_vd_password

            store_vd_password(self._vd_password)
            self._vd_password = ""
            self._vd_password_retry = None
            imgui.close_current_popup()
            if retry is not None:
                retry()
        elif clicked == 1:
            self._vd_password = ""
            self._vd_password_retry = None
            imgui.close_current_popup()
        end_dialog()

    def _require_password_if_secure(self) -> None:
        """Ask for a password when the open project holds KNX Secure data without one (from an
        earlier version); without it the project is closed again."""
        # Worker thread: the lock keeps the project that is asked about open.
        with self._catalog_service.io_lock:
            if not self._project_service.needs_password_setup():
                return
            session = self._project_service.download_generation

        def protect(password: str) -> None:
            def work() -> None:
                self._protect_project(password, session)

            self._run_bg(S.PROGRESS_PROTECT_PROJECT, work)

        def give_up() -> None:
            self._log.warning(
                "project closed: a project with KNX Secure data needs a password"
            )
            self._project_service.close()

        self._request_new_password(protect, give_up, session=session)

    def _protect_project(self, password: str, session: int) -> bool:
        """Set the password of the project of ``session``. ``False`` when it is not open any
        more."""
        with self._catalog_service.io_lock:
            if self._project_service.download_generation != session:
                self._log.warning("password not set: another project is open")
                return False
            self._project_service.set_project_password(password)
            return True

    def _request_new_password(
        self,
        action: Callable[[str], None],
        cancel: Callable[[], None],
        prompt: str | None = None,
        *,
        session: int | None = None,
    ) -> None:
        """Ask for a new password: ``action`` gets it, ``cancel`` runs when the user declines.
        With ``session``, it is for that project session: once another one is open, the dialog
        closes and neither runs."""
        # First: this can run on a worker, while a frame looks at the session.
        self._new_password_session = session
        self._new_password_action = action
        self._new_password_cancel = cancel
        self._new_password_prompt = prompt
        self._new_password_form.reset()
        self._new_password_requested = True

    def _ask_project_password(
        self, prompt: str, then: Callable[[], None], cancel: Callable[[], None]
    ) -> None:
        """Ask for a new password of the open project (see ``PluginAPI``): it is set behind the
        progress modal, then ``then`` runs on the UI thread."""
        session = self._project_service.download_generation

        def protect(password: str) -> None:
            def work() -> None:
                if self._protect_project(password, session):
                    self._after_bg(then)

            self._run_bg(S.PROGRESS_PROTECT_PROJECT, work)

        self._request_new_password(protect, cancel, prompt, session=session)

    def _render_new_password_modal(self) -> None:
        title = f"{S.IMPORT_PASSWORD_TITLE}###new-password"
        session = self._new_password_session
        if session not in (None, self._project_service.download_generation):
            # Another project is open: the password was for the one before.
            self._new_password_action = self._new_password_cancel = None
            self._new_password_session = None
            self._new_password_requested = False
            self._new_password_form.reset()
        # Opened once the worker that asked for it (and its progress modal) is gone.
        if (
            self._new_password_requested
            and self._bg_thread is None
            and self._import_thread is None
        ):
            imgui.open_popup(title)
            self._new_password_requested = False
        if not begin_dialog(title, width=460.0):
            return
        if self._new_password_action is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(self._new_password_prompt or S.NEW_PASSWORD_PROMPT)
        imgui.spacing()
        form = self._new_password_form
        submitted = form.render(
            S.PASSWORD_LABEL, S.PASSWORD_REPEAT_LABEL, S.PASSWORD_MISMATCH
        )
        clicked = dialog_buttons(S.BTN_OK, S.BTN_CANCEL, enabled=[form.valid, True])
        if clicked == 0 or (submitted and form.valid):
            action, password = self._new_password_action, form.password
            self._new_password_action = self._new_password_cancel = None
            self._new_password_session = None
            form.reset()
            imgui.close_current_popup()
            if action is not None:
                action(password)
        elif clicked == 1:
            cancel = self._new_password_cancel
            self._new_password_action = self._new_password_cancel = None
            self._new_password_session = None
            form.reset()
            imgui.close_current_popup()
            if cancel is not None:
                cancel()
        end_dialog()

    def _prompt_import_dest(self, source: str) -> None:
        """Remember the .knxproj source and ask where to save the imported .xknx project."""
        if not self._can_launch_file_dialog():
            return
        self._import_knxproj_source = source
        # Pass only the default file name, not a full path: on macOS a path with "/" in the save
        # dialog's name field gets mangled into ":"-separated segments.
        self._log.debug("opening knxproj import destination dialog", source=source)
        self._import_knxproj_save_dialog = file_dialogs.save_file(
            S.FILE_DIALOG_PROJECT_SAVE_TITLE,
            Path(source).with_suffix(".xknx").name,
            [S.FILE_DIALOG_PROJECT_FILTER, "*.xknx", S.FILE_DIALOG_ALL_FILES, "*"],
            pfd.opt.force_overwrite,
        )
        self._log.debug("knxproj import destination dialog opened", source=source)

    def _prompt_ga_export_dest(self, source: str) -> None:
        """Remember the GA-export source and ask where to save the imported .xknx project."""
        if not self._can_launch_file_dialog():
            return
        self._import_ga_export_source = source
        self._import_ga_export_save_dialog = file_dialogs.save_file(
            S.FILE_DIALOG_PROJECT_SAVE_TITLE,
            Path(source).with_suffix(".xknx").name,
            [S.FILE_DIALOG_PROJECT_FILTER, "*.xknx", S.FILE_DIALOG_ALL_FILES, "*"],
            pfd.opt.force_overwrite,
        )

    def _do_import_ga_export(self, source: str, dest: str) -> None:
        # A network destination asks for consent (work on a local copy) before the import runs.
        cancel = threading.Event()

        def worker() -> None:
            self._log.info("importing ga export", source=source, dest=dest)
            try:
                self._project_service.import_ga_export(
                    Path(source),
                    Path(dest),
                    cancel=cancel,
                    committing=self._cancel_no_longer_possible,
                )
                # Import opens the freshly built .xknx; record it in Open Recent like a normal open.
                self._add_recent(dest)
                if self._project_service.mirroring_active:
                    self._mirror_notice = str(self._project_service.mirror_home)
            except ImportCancelled:
                self._log.info("ga export import cancelled", source=source)
                self._knxprod_result = S.IMPORT_CANCELLED
            except ProjectStorageError as e:
                self._log.error(
                    "Cannot save the project here", source=source, error=str(e)
                )
            except (OSError, ValueError, SQLAlchemyError) as e:
                self._log.error("ga export import failed", source=source, error=str(e))

        self._maybe_consent_then(
            dest,
            lambda: self._run_bg(S.PROGRESS_IMPORT_GA_EXPORT, worker, cancel=cancel),
        )

    def _undo(self) -> None:
        self._project_service.undo()

    def _redo(self) -> None:
        self._project_service.redo()

    def _can_undo(self) -> bool:
        return self._project_service.is_open and self._project_service.can_undo()

    def _can_redo(self) -> bool:
        return self._project_service.is_open and self._project_service.can_redo()

    def _poll_dialogs(self) -> None:
        self._poll_import()
        self._poll_bg()

        if self._open_file_dialog is not None and self._open_file_dialog.ready():
            result = self._open_file_dialog.result()
            self._open_file_dialog = None
            if result:
                self._load_product(result[0])

        if self._url_folder_dialog is not None and self._url_folder_dialog.ready():
            folder = self._url_folder_dialog.result()
            self._url_folder_dialog = None
            if folder:
                self._start_folder_import(folder)

        if self._url_files_dialog is not None and self._url_files_dialog.ready():
            paths = self._url_files_dialog.result()
            self._url_files_dialog = None
            if paths:
                self._start_files_import(paths)

        if self._save_project_dialog is not None and self._save_project_dialog.ready():
            result = self._save_project_dialog.result()
            self._save_project_dialog = None
            if result:
                self._maybe_overwrite_then(
                    result,
                    lambda r=result: self._do_new_project(r),
                    default_suffix=".xknx",
                )

        if self._save_as_dialog is not None and self._save_as_dialog.ready():
            result = self._save_as_dialog.result()
            self._save_as_dialog = None
            session = self._save_as_session
            if result and self._project_service.download_generation != session:
                # Not asked first whether to replace a file.
                self._refuse_save_as(result)
            elif result:
                self._maybe_overwrite_then(
                    result,
                    lambda r=result, s=session: self._do_save_as(r, s),
                    save_in_place_ok=True,
                    default_suffix=".xknx",
                )

        if self._open_project_dialog is not None and self._open_project_dialog.ready():
            self._log.debug("project file dialog ready")
            result = self._open_project_dialog.result()
            self._log.info(
                "project file dialog result", result=result[0] if result else ""
            )
            self._open_project_dialog = None
            if result:
                self._do_open_project(result[0])
            elif sys.platform == "linux":
                # Empty result on Linux usually means the helper could not display a window (no
                # display server reachable), not a user cancel. Record the environment so the cause
                # is visible in the log.
                self._log.warning(
                    "file dialog returned no selection", **_linux_display_env()
                )

        if (
            self._export_knxproj_dialog is not None
            and self._export_knxproj_dialog.ready()
        ):
            dialog = self._export_knxproj_dialog
            result = dialog.result()
            self._export_knxproj_dialog = None
            session = self._export_knxproj_session
            other = self._project_service.download_generation != session
            if isinstance(dialog, PortalSaveDialog) and dialog.error:
                # The portal dialog never opened. Fall back to the helper dialog; the
                # format combo in the next window still chooses ETS 5 or ETS 6.
                self._log.warning("portal save dialog failed", error=dialog.error)
                if other:
                    self._refuse_export(self._export_knxproj_default)
                    return
                self._export_knxproj_dialog = file_dialogs.save_file(
                    S.FILE_DIALOG_KNXPROJ_SAVE_TITLE,
                    self._export_knxproj_default,
                    [
                        S.FILE_DIALOG_KNXPROJ_FILTER,
                        "*.knxproj",
                        S.FILE_DIALOG_ALL_FILES,
                        "*",
                    ],
                    pfd.opt.force_overwrite,
                )
                return
            if isinstance(dialog, PortalSaveDialog):
                schemas = {
                    S.FILE_DIALOG_ETS6_FILTER: "23",
                    S.FILE_DIALOG_ETS5_FILTER: "20",
                }
                chosen = schemas.get(dialog.selected_filter)
                if chosen is not None:
                    self._set_export_schema(chosen)
            if result and other:
                # Not asked first whether to replace a file.
                self._refuse_export(result)
            elif result:
                # Ask about MyKnx certificate signing before running the export.
                self._maybe_overwrite_then(
                    result,
                    lambda r=result, s=session: self._begin_export_sign_prompt(r, s),
                    confirmed=isinstance(dialog, PortalSaveDialog),
                )

        if (
            self._export_ga_export_dialog is not None
            and self._export_ga_export_dialog.ready()
        ):
            result = self._export_ga_export_dialog.result()
            self._export_ga_export_dialog = None
            session = self._export_ga_export_session
            if result and self._project_service.download_generation != session:
                self._refuse_export(result)
            elif result:
                self._maybe_overwrite_then(
                    result,
                    lambda r=result, s=session: self._do_export_ga_export(r, s),
                    default_suffix=".csv"
                    if self._ga_export_options.get("format") == "csv"
                    else ".xml",
                )

        if self._projectstore_dialog is not None and self._projectstore_dialog.ready():
            folder = self._projectstore_dialog.result()
            self._projectstore_dialog = None
            if folder:
                self._resolve_installer_guid_then_export(
                    Path(folder), self._projectstore_session
                )

        if (
            self._installer_guid_dialog is not None
            and self._installer_guid_dialog.ready()
        ):
            picked = self._installer_guid_dialog.result()
            self._installer_guid_dialog = None
            pending_store = self._pending_store
            self._pending_store = None
            if picked and pending_store is not None:
                try:
                    guid = Path(picked[0]).read_text(encoding="utf-8-sig").strip()
                except OSError as e:
                    self._log.error("could not read installer.guid", error=str(e))
                    guid = ""
                if guid:
                    store, session = pending_store
                    self._prepare_projectstore_export(store, guid, session)

        if (
            self._import_knxproj_save_dialog is not None
            and self._import_knxproj_save_dialog.ready()
        ):
            self._log.debug("knxproj import destination dialog ready")
            result = self._import_knxproj_save_dialog.result()
            self._log.info(
                "knxproj import destination dialog result", result=result or ""
            )
            self._import_knxproj_save_dialog = None
            source = self._import_knxproj_source
            self._import_knxproj_source = None
            if result and source is not None:
                self._maybe_overwrite_then(
                    result,
                    lambda r=result, s=source: self._do_import_knxproj(s, r),
                    default_suffix=".xknx",
                )

        if (
            self._import_ga_export_save_dialog is not None
            and self._import_ga_export_save_dialog.ready()
        ):
            result = self._import_ga_export_save_dialog.result()
            self._import_ga_export_save_dialog = None
            source = self._import_ga_export_source
            self._import_ga_export_source = None
            if result and source is not None:
                self._maybe_overwrite_then(
                    result,
                    lambda r=result, s=source: self._do_import_ga_export(s, r),
                    default_suffix=".xknx",
                )

    def _open_palette(self) -> None:
        """The command palette (Edit menu, Ctrl+P), with an empty query."""
        self._palette_open = True
        self._palette_focus = True
        self._palette_query = ""
        self._palette_index = 0

    def _handle_shortcuts(self) -> None:
        io = imgui.get_io()
        ctrl = io.key_ctrl or io.key_super
        # Command palette opens even from a focused text field (Ctrl+P is not a printable char).
        if ctrl and imgui.is_key_pressed(imgui.Key.p):
            self._open_palette()
        # The project is saved with every change: Ctrl+S (also from a text field) says so, or asks
        # where to keep a project that has no name yet.
        if (
            ctrl
            and not io.key_shift
            and imgui.is_key_pressed(imgui.Key.s, False)
            and self._project_service.is_open
        ):
            if not self._project_service.is_untitled:
                self._flash_toast(S.SAVED_AUTOMATICALLY)
            elif self._save_as_dialog is None and not _any_popup_open():
                self._save_as()
        if imgui.get_io().want_text_input:
            return  # don't steal typing in text fields
        if ctrl and imgui.is_key_pressed(imgui.Key.comma):
            self._settings_window.open()
        if ctrl and imgui.is_key_pressed(imgui.Key.z):
            self._redo() if io.key_shift else self._undo()
        elif ctrl and imgui.is_key_pressed(imgui.Key.y):
            self._redo()
        elif ctrl and imgui.is_key_pressed(imgui.Key.n):
            self._new_project()
        elif ctrl and imgui.is_key_pressed(imgui.Key.o):
            self._open_project()
        elif (
            ctrl and imgui.is_key_pressed(imgui.Key.e) and self._project_service.is_open
        ):
            self._export_knxproj()

    def _product_import_rows(
        self,
        added: list[ProductSummary],
        new: frozenset[tuple[str, str]] | set[tuple[str, str]],
    ) -> list[_ProductRow]:
        """One pre-formatted table row per imported product version, with its technical facts
        (order number, application + real version, mask, KNX Secure, size, bus current, media,
        registration) and whether it is new (its product and hardware program in ``new``);
        the new ones first, each part sorted for reading."""

        def is_new(p: ProductSummary) -> bool:
            return (p.product_ref_id, p.hardware2program_ref_id) in new

        rows: list[_ProductRow] = []
        for product in sorted(
            added,
            key=lambda p: (
                not is_new(p),
                (p.manufacturer_name or "").lower(),
                (p.name or "").lower(),
                p.order_number or "",
            ),
        ):
            facts = self._catalog_service.product_facts(product.hardware2program_ref_id)
            application = product.application_name or ""
            if facts and facts.is_secure:
                application = (
                    f"{application}  ·  {S.KNXPROD_DETAIL_SECURE}"
                    if application
                    else S.KNXPROD_DETAIL_SECURE
                )
            parsed = parse_app_id(product.application_id or "")
            if parsed is not None:
                version = f"v{parsed.version}"
            elif product.application_version is not None:
                version = f"v{product.application_version}"
            else:
                version = ""
            hardware = [
                part
                for part in (
                    (
                        S.KNXPROD_DETAIL_RAIL
                        if product.is_rail_mounted
                        else S.KNXPROD_DETAIL_FLUSH
                    )
                    if product.is_rail_mounted is not None
                    else "",
                    f"{product.width_mm:g} mm" if product.width_mm else "",
                    f"{product.bus_current:g} mA" if product.bus_current else "",
                    "/".join(facts.mediums) if facts and facts.mediums else "",
                )
                if part
            ]
            registered = [
                part
                for part in (
                    facts.registration_number if facts else None,
                    date_text(facts.registration_date)
                    if facts and facts.registration_date
                    else None,
                )
                if part
            ]
            rows.append(
                _ProductRow(
                    manufacturer=product.manufacturer_name or product.manufacturer_id,
                    product=product.name
                    or product.application_name
                    or product.product_ref_id,
                    order=product.order_number or "",
                    application=application,
                    version=version,
                    mask=facts.mask_version if facts and facts.mask_version else "",
                    hardware="  ·  ".join(hardware),
                    registered="  ·  ".join(registered),
                    new=is_new(product),
                )
            )
        return rows

    def _load_product(self, path: str) -> None:
        # A .knxproj is a full project archive, not a product catalog. The file filter is only
        # advisory on macOS, so a .knxproj can be picked in the "Load .knxprod" dialog; route it
        # to the project importer (as "Open Project" already does) so its devices get built.
        # Importing it as a catalog would only extract the embedded product XMLs and then show an
        # empty device tree, which looks like the project loaded but has "no devices".
        if path.lower().endswith(".knxproj"):
            self._prompt_import_dest(path)
            return

        cancel = threading.Event()

        def worker() -> None:
            # The import holds the catalog lock while it writes, so per-frame catalog reads bail
            # (see io_guarded); a product database is converted before, without the lock.
            self._log.info("loading knxprod", path=path)
            try:
                imported = self._catalog_service.import_knxprod_contents(
                    Path(path),
                    cancel=cancel,
                    progress=self._conversion_progress,
                    parsed_share=self._parsed_share,
                )
                # Devices of the open project that lacked this product load now.
                self._project_service.refresh_catalog_resolution(rebuild=True)
                name = Path(path).name
                if added := imported.products:
                    new = sum(imported.is_new(product) for product in added)
                    self._log.info(
                        "added applications to catalog", count=len(added), new=new
                    )
                    self._import_rows_result = (
                        _import_summary(len(added), new, name),
                        self._product_import_rows(added, imported.new),
                    )
                else:
                    self._log.info("knxprod held no products", path=path)
                    self._knxprod_result = S.KNXPROD_IMPORT_NOTHING_NEW.format(
                        name=name
                    )
            except ImportCancelled:
                self._log.info("knxprod import cancelled", path=path)
                self._knxprod_result = S.IMPORT_CANCELLED
            except PasswordRequired:
                # A locally built app with no bundled or stored password: ask, store, retry.
                self._log.info("product database needs a password", path=path)
                self._ask_vd_password(lambda: self._load_product(path))
            except ArchiveError as e:
                self._log.error("archive error", path=path, error=str(e))
            except (OSError, ValueError) as e:
                self._log.error(
                    "import error", path=path, error=f"{type(e).__name__}: {e}"
                )
            except Exception as e:
                # A product-parser bug on an odd .knxprod (e.g. AssertionError/KeyError, not an
                # OSError/ValueError) must be reported in the log, not crash the editor.
                self._log.error(
                    "knxprod load failed (unsupported product data?)",
                    path=path,
                    error=f"{type(e).__name__}: {e}",
                )

        # A .vd1-.vd5 product database is converted first, which takes a while for a big one.
        from xknxeditor.prod.vd import is_vd_file

        progress = (
            S.PROGRESS_CONVERT_VD if is_vd_file(path) else S.PROGRESS_LOAD_KNXPROD
        )
        self._run_bg(progress, worker, cancel=cancel)

    def _conversion_progress(self, done: int, total: int) -> None:
        """Progress of a product database conversion (application programs converted, all); once
        it is done, the import of the result follows."""
        if done >= total:
            self.set_progress(None, S.PROGRESS_LOAD_KNXPROD)
            return
        self.set_progress(
            done / total, S.PROGRESS_APPLICATION_PROGRAMS.format(done=done, total=total)
        )

    def _parsed_share(self, share: float) -> None:
        """Progress of a product import: the share of its application programs parsed; the
        rest of the import (storing them in the catalog) follows."""
        self.set_progress(share if share < 1 else None, S.PROGRESS_LOAD_KNXPROD)

    def _sync_device_section(self) -> None:
        """While a space is selected in the Buildings tree, an area or a line in the Topology tree,
        or a group range or group address, the Device tab shows it, titled with its type
        (Building, Floor, …, Area, Line, Main Group, …), and the Manufacturer tab is hidden and
        left out of the menus; selecting a device again restores both."""
        space = self._project_plugin.selected_space()
        element = self._project_plugin.selected_element() if space is None else None
        if space is not None:
            title = space_type_name(space.space_type) or _DOCK_LABELS["device"]()
        elif element is not None:
            title = _ELEMENT_TITLES[element.title_kind]()
        else:
            title = _DOCK_LABELS["device"]()
        other = space is not None or element is not None
        for window in hello_imgui.get_runner_params().docking_params.dockable_windows:
            name = _dock_window_name(window)
            if name == "device":
                label = f"{title}###device"
                if window.label != label:
                    window.label = label
            elif name == "manufacturer":
                window.include_in_view_menu = not other
                if other and window.is_visible:
                    # Shown again, a tab comes last: the section's order is put back then.
                    self._manufacturer_tabs = _section_tab_names(window.label)
                    window.is_visible = False
                    self._manufacturer_hidden = True
                elif not other and self._manufacturer_hidden:
                    selected = _selected_tab_window(self._manufacturer_tabs)
                    if selected is not None:
                        self._kept_tab = (selected, imgui.get_frame_count() + 10)
                    # Not focused when it appears: imgui selects the focused window's tab.
                    window.imgui_window_flags |= (
                        imgui.WindowFlags_.no_focus_on_appearing
                    )
                    window.is_visible = True
                    self._manufacturer_hidden = False
                    if self._manufacturer_tabs:
                        self._tab_order = self._manufacturer_tabs
                        self._tab_order_from = imgui.get_frame_count() + 2
                        self._tab_order_until = imgui.get_frame_count() + 300

    def _sync_project_log(self) -> None:
        """The Project Log tab only while the open project has entries in its log: they come only
        from an imported project, the editor writes none. Otherwise it is hidden and left out of
        the menus, and it comes back once a project with a log is open (unless the user had
        closed it). Its section keeps showing the tab it showed: also at a start, where the tab
        is hidden until the project is open."""
        has_log = self._project_service.has_project_log()
        if has_log is None:
            return
        windows = hello_imgui.get_runner_params().docking_params.dockable_windows
        for window in windows:
            if _dock_window_name(window) != "project_log":
                continue
            window.include_in_view_menu = has_log
            if not has_log and window.is_visible:
                window.is_visible = False
                self._set_project_log_hidden(True)
            elif has_log and self._project_log_hidden:
                # A tab that comes back is selected: keep the one its section shows.
                selected = _selected_tab_window(
                    [
                        _dock_window_name(w)
                        for w in windows
                        if w is not window
                        and w.dock_space_name == window.dock_space_name
                    ]
                )
                if selected is not None:
                    self._kept_tab = (selected, imgui.get_frame_count() + 10)
                # Not focused when it appears: imgui selects the focused window's tab.
                window.imgui_window_flags |= imgui.WindowFlags_.no_focus_on_appearing
                window.is_visible = True
                self._set_project_log_hidden(False)

    def _set_project_log_hidden(self, hidden: bool) -> None:
        self._project_log_hidden = hidden
        data = load_settings("app")
        data["project_log_hidden"] = hidden
        save_settings("app", data)

    def _keep_selected_tab(self) -> None:
        """Keep the tab that was selected in the Manufacturer tab's section selected while that
        tab comes back."""
        if self._kept_tab is None:
            return
        label, until = self._kept_tab
        if imgui.get_frame_count() > until:
            self._kept_tab = None
            return
        window = imgui.internal.find_window_by_name(label)
        # The bindings type these as non-optional, but they can be None.
        node = window.dock_node if window is not None else None  # pyright: ignore[reportUnnecessaryComparison]
        bar = node.tab_bar if node is not None else None  # pyright: ignore[reportUnnecessaryComparison]
        if bar is None:  # pyright: ignore[reportUnnecessaryComparison]
            return
        for tab in bar.tabs:
            if tab.window is not None and tab.window.name == label:  # pyright: ignore[reportUnnecessaryComparison]
                if bar.selected_tab_id != tab.id_:
                    imgui.internal.tab_bar_queue_focus(bar, tab)
                return

    def _render_status_bar(self) -> None:
        """The status bar along the bottom of the window, below the docked panels: a thin line on
        top, and as much room above its text as below it. The docked panels end above it."""
        window_params = hello_imgui.get_runner_params().imgui_window_params
        if not self._show_status_bar:
            window_params.full_screen_window_margin_bottom_right = imgui.ImVec2(
                0.0, 0.0
            )
            return
        pad = px(_STATUS_PADDING)
        # One line of text; the idling checkbox of the FPS display fits that line too.
        height = 1.0 + 2 * pad + imgui.get_text_line_height()
        # The margin is in units of the font size.
        window_params.full_screen_window_margin_bottom_right = imgui.ImVec2(
            0.0, height / imgui.get_font_size()
        )
        viewport = imgui.get_main_viewport()
        imgui.set_next_window_pos(
            imgui.ImVec2(viewport.pos.x, viewport.pos.y + viewport.size.y - height)
        )
        imgui.set_next_window_size(imgui.ImVec2(viewport.size.x, height))
        style = imgui.get_style()
        imgui.push_style_var(
            imgui.StyleVar_.window_padding,
            imgui.ImVec2(style.window_padding.x, pad + 1.0),
        )
        imgui.push_style_var(imgui.StyleVar_.window_border_size, 0.0)
        imgui.push_style_var(imgui.StyleVar_.window_rounding, 0.0)
        flags = (
            imgui.WindowFlags_.no_decoration
            | imgui.WindowFlags_.no_move
            | imgui.WindowFlags_.no_saved_settings
            | imgui.WindowFlags_.no_docking
            | imgui.WindowFlags_.no_focus_on_appearing
            | imgui.WindowFlags_.no_bring_to_front_on_focus
            | imgui.WindowFlags_.no_nav
            | imgui.WindowFlags_.no_nav_focus
        )
        if imgui.begin("##status_bar", None, flags)[0]:
            top_left = imgui.get_window_pos()
            top_right = imgui.ImVec2(
                top_left.x + imgui.get_window_width(), top_left.y + 1.0
            )
            draw_list = imgui.get_window_draw_list()
            draw_list.push_clip_rect(top_left, top_right, False)
            draw_list.add_rect_filled(
                top_left, top_right, imgui.get_color_u32(imgui.Col_.border)
            )
            draw_list.pop_clip_rect()
            self.gui_status_bar()
        imgui.end()
        imgui.pop_style_var(3)

    def gui_status_bar(self) -> None:
        self._connection_plugin.render_status_indicator()
        self._status_full = False
        self._status_reserved = (
            self._status_fps_width() if self._show_status_fps else 0.0
        )

        text = operation_status(
            self._operations.program_queue, self._connection_service
        )
        if text:
            self._status_part(text, status_color("warning"))
        elif self._connection_service.not_connected_notice():
            # A connection-requiring feature (program/test/send) was just refused:
            # flash the reason so the user sees *why* nothing happened.
            self._status_part(
                _connection_strings.STATUS_BUSMONITOR_BLOCKED
                if self._connection_service.busmonitor_active
                else S.STATUS_NO_CONNECTION,
                status_color("error"),
            )
        else:
            # Briefly show the last programming outcome after the busy indicator clears.
            notice = self._connection_service.program_notice()
            if notice is not None:
                ok = notice
                color = status_color("success" if ok else "error")
                self._status_part(
                    S.STATUS_PROGRAM_DONE if ok else S.STATUS_PROGRAM_FAILED, color
                )

        # Current project summary.
        if self._project_service.is_open:
            meta = self._project_service.get_project_metadata()
            name = meta.name if meta and meta.name else None
            path = self._project_service.path
            if not name and path is not None:
                name = path.name
            devices = len(self._project_service.devices)
            gas = len(self._project_service.group_addresses)
            self._status_part(
                S.STATUS_PROJECT.format(
                    name=name or "?",
                    devices=S.STATUS_DEVICES(devices).format(count=devices),
                    gas=S.STATUS_GROUP_ADDRESSES(gas).format(count=gas),
                ),
                tooltip=str(path) if path is not None else None,
            )
        else:
            self._status_part(S.STATUS_NO_PROJECT)

        if self._mcp_plugin.is_running:
            self._status_part(S.STATUS_MCP_RUNNING, status_color("success"))
        self._home_assistant_plugin.render_status(self._status_part)

        # KNX master data (mask-version procedures) version and date.
        if self._master_info is not None:
            self._status_part(
                S.STATUS_MASTER_DATA.format(
                    version=self._master_info.version,
                    date=iso_date_text(self._master_info.date),
                )
            )

        if self._show_status_fps:
            self._render_status_fps()

    def _status_part(
        self,
        text: str,
        color: imgui.ImVec4 | None = None,
        tooltip: str | None = None,
    ) -> None:
        """The next part of the status bar after a separator, greyed without ``color``, with
        ``tooltip`` on hover. In a narrow window the part that no longer fits is shortened (all
        of it in its tooltip) and the parts after it are left out."""
        if self._status_full:
            return
        imgui.same_line()
        style = imgui.get_style()
        separator = " | "
        room = (
            imgui.get_window_width()
            - style.window_padding.x
            - imgui.get_cursor_pos_x()
            - self._status_reserved
            - imgui.calc_text_size(separator).x
            - style.item_spacing.x
        )
        if room < imgui.calc_text_size("MMM…").x:
            self._status_full = True
            return
        imgui.text_disabled(separator)
        imgui.same_line()
        shown = fit_text(text, room)
        if shown != text:
            self._status_full = True
        if color is None:
            imgui.text_disabled(shown)
        else:
            imgui.text_colored(color, shown)
        hint = "\n".join(
            part for part in (text if shown != text else None, tooltip) if part
        )
        if hint and imgui.is_item_hovered():
            imgui.set_tooltip(hint)

    def _status_fps_width(self) -> float:
        """Width of the FPS display at the right of the status bar, its idling toggle included."""
        style = imgui.get_style()
        width = imgui.calc_text_size(
            S.STATUS_FPS.format(fps=999.9, idling=S.STATUS_IDLING)
        ).x
        if web.active_hub is None:
            width += (
                imgui.get_text_line_height()
                + style.frame_padding.y / 2
                + style.item_inner_spacing.x
                + imgui.calc_text_size(S.SETTING_IDLING).x
                + style.item_spacing.x
            )
        return width

    def _render_status_fps(self) -> None:
        """FPS and the idling toggle, right-aligned in the status bar. The web mode paces its frames
        itself, so it has no idling to toggle: only the FPS then."""
        toggle = web.active_hub is None
        idling = hello_imgui.get_runner_params().fps_idling
        fps = S.STATUS_FPS.format(
            fps=hello_imgui.frame_rate(),
            idling=S.STATUS_IDLING if idling.is_idling else "",
        )
        style = imgui.get_style()
        width = self._status_fps_width()
        imgui.same_line(
            max(imgui.get_window_width() - width - style.window_padding.x, 0.0)
        )
        if toggle:
            # The checkbox, a little higher than the text, centred on the text line so the status
            # bar keeps its height.
            imgui.set_cursor_pos_y(imgui.get_cursor_pos_y() - style.frame_padding.y / 4)
            _, idling.enable_idling = checkbox(S.SETTING_IDLING, idling.enable_idling)
            imgui.same_line()
        imgui.text_disabled(fps)

    def _render_menu_separator(self) -> None:
        """The line between the menu bar and the docked panels, drawn from the menu bar like the
        line above the status bar: 1 px in the border color over the window background. A menu
        bar in a theme with window borders ends in its own 1 px border, which the line covers; the
        panels start below the rest of it."""
        style = imgui.get_style()
        gap = 1.0
        own = 1.0 if style.window_border_size > 0 else 0.0
        window_params = hello_imgui.get_runner_params().imgui_window_params
        # The margin is in units of the font size.
        window_params.full_screen_window_margin_top_left = imgui.ImVec2(
            0.0, (gap - own) / imgui.get_font_size()
        )
        pos, size = imgui.get_window_pos(), imgui.get_window_size()
        top = pos.y + size.y - own
        top_left = imgui.ImVec2(pos.x, top)
        bottom_right = imgui.ImVec2(pos.x + size.x, top + gap)
        draw_list = imgui.get_window_draw_list()
        draw_list.push_clip_rect(top_left, bottom_right, False)
        draw_list.add_rect_filled(
            top_left, bottom_right, imgui.get_color_u32(imgui.Col_.window_bg)
        )
        draw_list.add_rect_filled(
            top_left, bottom_right, imgui.get_color_u32(imgui.Col_.border)
        )
        draw_list.pop_clip_rect()

    def gui_menu(self) -> None:
        # The menu bar is not a window to switch to with Ctrl+Tab (it would be listed there with
        # an untranslated name).
        imgui.internal.get_current_window().flags |= imgui.WindowFlags_.no_nav_focus
        self._render_menu_separator()
        self._render_menus()
        self._poll_background()
        self._poll_dialogs()
        self._count_idle_frames()
        self._catalog_plugin.poll()
        self._handle_shortcuts()

    def _poll_background(self) -> None:
        """What other threads handed over, and the background work that is due, every frame."""
        self._ui_executor.drain()
        if self._master_loader is not None:
            self._master_loader.poll()
        self._home_assistant_plugin.poll()

    def _menus(self) -> list[tuple[str, Callable[[], None]]]:
        """The menus of the menu bar, in their order: their labels and contents (Home Assistant
        only inside Home Assistant)."""
        home_assistant = self._home_assistant_plugin
        return [
            (S.MENU_FILE, self._render_file_menu),
            (S.MENU_EDIT, self._render_edit_menu),
            (S.MENU_VIEW, self._render_view_menu),
            (self._connection_plugin.menu_label, self._connection_plugin.render_menu),
            (S.MENU_MCP, self._render_mcp_menu),
            *(
                [(home_assistant.menu_label, home_assistant.render_menu)]
                if home_assistant.active
                else []
            ),
            (self._keyring_plugin.menu_label, self._keyring_plugin.render_menu),
            (S.MENU_HELP, self._render_help_menu),
        ]

    def _render_menus(self) -> None:
        """The menus side by side, and the Settings button at the right end. The menus that do
        not fit (a narrow window, a phone) are in one menu after the others, from the right."""
        menus = self._menus()
        style = imgui.get_style()
        settings_width = _menu_width(_ICON_SETTINGS)
        room = imgui.get_window_width() - 2 * style.window_padding.x - settings_width
        widths = [
            self._menu_widths.get(label) or _menu_width(label) for label, _ in menus
        ]
        shown = menus_shown(widths, room, _menu_width(_ICON_MENU))
        left = imgui.get_cursor_screen_pos().x
        for label, render in menus[:shown]:
            if _bar_menu(label):
                render()
                imgui.end_menu()
            right = imgui.get_item_rect_max().x + style.item_spacing.x
            self._menu_widths[label] = right - left
            left = right
        if shown < len(menus) and _bar_menu(f"{_ICON_MENU}##all_menus"):
            for label, render in menus[shown:]:
                if imgui.begin_menu(label):
                    render()
                    imgui.end_menu()
            imgui.end_menu()
        settings_x = imgui.get_window_width() - style.window_padding.x - settings_width
        imgui.set_cursor_pos_x(max(settings_x, imgui.get_cursor_pos_x()))
        with _bar_item_spacing():
            settings = imgui.menu_item(f"{_ICON_SETTINGS}##settings", "", False)[0]
        if settings:
            self._settings_window.open()
        if imgui.is_item_hovered():
            imgui.set_tooltip(f"{S.SETTINGS_TITLE} ({S.SHORTCUT_SETTINGS})")

    def _render_file_menu(self) -> None:
        if imgui.menu_item(S.MENU_NEW_PROJECT, S.SHORTCUT_NEW, False)[0]:
            self._new_project()
        if imgui.menu_item(S.MENU_OPEN_PROJECT, S.SHORTCUT_OPEN, False)[0]:
            self._open_project()
        recent = self._recent_files()
        if imgui.begin_menu(S.MENU_OPEN_RECENT, bool(recent)):
            for path in recent:
                # Append the full path as a hidden id part: two recents can share a filename
                # (e.g. the same project on a share and locally), and a bare label would give
                # them the same imgui ID ("conflicting ID" warning, see _render_welcome).
                if imgui.menu_item(f"{Path(path).name}##{path}", "", False)[0]:
                    self._do_open_project(path)
                if imgui.is_item_hovered():
                    imgui.set_tooltip(path)
            imgui.end_menu()
        if imgui.menu_item(S.MENU_SAVE_AS, "", False, self._project_service.is_open)[0]:
            self._save_as()
        if imgui.menu_item(
            S.MENU_EXPORT_KNXPROJ,
            S.SHORTCUT_EXPORT,
            False,
            self._project_service.is_open,
        )[0]:
            self._export_knxproj()
        if imgui.menu_item(S.MENU_COMPACT_PROJECT, "", False, self._can_compact())[0]:
            self._start_compact_analysis()
        self._backups_plugin.render_file_menu()
        imgui.separator()
        if imgui.menu_item(
            S.MENU_EXPORT_GA_EXPORT,
            "",
            False,
            self._can_export_ga(),
        )[0]:
            self._export_ga_export()
        if imgui.menu_item(
            S.MENU_IMPORT_GA,
            "",
            False,
            self._project_service.is_open,
        )[0]:
            self._import_group_addresses()
        imgui.separator()
        if imgui.menu_item(S.MENU_LOAD_PRODUCT, "", False)[0]:
            self._choose_product_file()
        load_from_url = (
            S.MENU_LOAD_FROM_URL_FILES
            if web.active_hub is not None
            else S.MENU_LOAD_FROM_URL
        )
        if imgui.menu_item(load_from_url, "", False)[0]:
            self._url_input = ""
            self._url_prompt_requested = True
        imgui.separator()
        if imgui.menu_item(S.MENU_SETTINGS, S.SHORTCUT_SETTINGS, False)[0]:
            self._settings_window.open()
        # On the desktop only: the browser UI is stopped from the tray icon or by the program
        # that started it (Home Assistant, a service, Ctrl+C), not from a browser.
        if web.active_hub is None:
            imgui.separator()
            if imgui.menu_item(S.MENU_EXIT, "", False)[0]:
                self._exit()

    def _choose_product_file(self) -> None:
        """Choose a product database to import into the catalog."""
        if not self._can_launch_file_dialog():
            return
        self._open_file_dialog = file_dialogs.open_file(
            S.FILE_DIALOG_PRODUCT_TITLE,
            "",
            [
                S.FILE_DIALOG_PRODUCT_FILTER,
                "*.knxprod *.vd1 *.vd2 *.vd3 *.vd4 *.vd5",
                S.FILE_DIALOG_ALL_FILES,
                "*",
            ],
        )

    def _render_edit_menu(self) -> None:
        if imgui.menu_item(S.MENU_UNDO, S.SHORTCUT_UNDO, False, self._can_undo())[0]:
            self._undo()
        if imgui.menu_item(S.MENU_REDO, S.SHORTCUT_REDO, False, self._can_redo())[0]:
            self._redo()
        imgui.separator()
        if imgui.menu_item(S.MENU_COMMAND_PALETTE, S.SHORTCUT_PALETTE, False)[0]:
            self._open_palette()

    def _render_help_menu(self) -> None:
        if imgui.menu_item(S.MENU_CHECK_UPDATES, "", False)[0]:
            self._start_update_check(manual=True)
        imgui.separator()
        if imgui.menu_item(S.MENU_REPORT_BUG, "", False)[0]:
            self._open_feedback(feedback.bug_report_url())
        if imgui.menu_item(S.MENU_SUGGEST_FEATURE, "", False)[0]:
            self._open_feedback(feedback.feature_request_url())
        if imgui.menu_item(S.MENU_SHOW_ISSUES, "", False)[0]:
            self._open_feedback(feedback.ISSUES_URL)
        imgui.separator()
        if imgui.menu_item(S.SETTING_CONFIG_FOLDER, "", False)[0]:
            self._open_folder(config_dir())
        if imgui.menu_item(S.SETTING_CACHE_FOLDER, "", False)[0]:
            self._open_folder(cache_dir())
        imgui.separator()
        if imgui.menu_item(S.MENU_ABOUT, "", False)[0]:
            self._about_requested = True

    def _open_feedback(self, url: str) -> None:
        """Open a page of the project's GitHub issues in the default browser: a new report with
        what the editor knows about itself filled in (see :mod:`editor_gui.feedback`), or the list."""
        try:
            open_url(url)
        except Exception as e:
            self._log.error("could not open feedback page", url=url, error=str(e))

    def _open_folder(self, path: Path) -> None:
        """Reveal a directory in the OS file manager (created if missing); in the browser UI, list
        its files for download."""
        if web.active_hub is not None:
            path.mkdir(parents=True, exist_ok=True)
            web.active_hub.show_folder(path)
            return
        try:
            path.mkdir(parents=True, exist_ok=True)
            if sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            elif sys.platform == "win32":
                getattr(os, "startfile")(str(path))  # noqa: B009 - Windows-only API
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as e:
            self._log.error("could not open folder", path=str(path), error=str(e))

    def _render_knxprod_result_modal(self) -> None:
        # A finished catalog import shows a modal: a detailed product table on success, else a short
        # message ("nothing new" / error). The worker hands the result over via _knxprod_result /
        # _import_rows_result; latch into _knxprod_msg / _import_rows, which stay set until OK.
        if self._knxprod_result is not None:
            self._knxprod_msg = self._knxprod_result
            self._knxprod_result = None
        if self._import_rows_result is not None:
            self._import_rows = self._import_rows_result
            self._import_rows_result = None
        if self._knxprod_msg is None and self._import_rows is None:
            return
        if not imgui.is_popup_open(S.KNXPROD_IMPORT_TITLE):
            # Don't steal the stage from another modal (e.g. an auto-update prompt at the same popup
            # depth) — opening ours there would dismiss it. Wait until no popup is open, then raise
            # ours. If ours was itself displaced, this re-opens it once the other closes, so the
            # result is never silently lost.
            if imgui.is_popup_open("", imgui.PopupFlags_.any_popup):
                return
            imgui.open_popup(S.KNXPROD_IMPORT_TITLE)
        # As wide as the product table's content (within limits; a narrow screen gets the width
        # there is, the table scrolls sideways there).
        width = (
            min(
                max(1000.0, self._product_table_width(self._import_rows[1]) + 40.0),
                1400.0,
            )
            if self._import_rows is not None
            else 560.0
        )
        if not begin_dialog(S.KNXPROD_IMPORT_TITLE, width=width):
            return
        if self._import_rows is not None:
            header, product_rows = self._import_rows
            imgui.text_wrapped(header)
            imgui.spacing()
            self._render_product_table(product_rows)
        else:
            assert self._knxprod_msg is not None
            line_h = imgui.get_text_line_height_with_spacing()
            lines = self._knxprod_msg.count("\n") + 1
            height = min(px(380.0), lines * line_h + px(8.0))
            if imgui.begin_child("##knxprod_result_body", imgui.ImVec2(0.0, height)):
                imgui.push_text_wrap_pos(0.0)
                imgui.text_unformatted(self._knxprod_msg)
                imgui.pop_text_wrap_pos()
            imgui.end_child()
        if dialog_buttons(S.BTN_OK) == 0:
            self._knxprod_msg = None
            self._import_rows = None
            imgui.close_current_popup()
        end_dialog()

    def _render_product_table(self, rows: list[_ProductRow]) -> None:
        """The imported product versions as a one-row-per-product table, each first with whether
        it is new or was in the catalog already. The columns are as wide as their content: a short
        one exactly (up to a limit), the free-text ones share the rest of the dialog by their
        content; where the dialog is narrower than that (a phone), the table scrolls sideways.
        Overflow in any cell is clipped with a hover tooltip."""
        columns = _product_columns()
        widths = self._product_column_widths(rows)
        flags = (
            imgui.TableFlags_.borders_inner
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.reorderable
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.no_saved_settings
        )
        table_width = self._product_table_width(rows)
        height = min(px(380.0), text_table_height(len(rows), table_width))
        # Its own table per import result: the widths follow each one's content.
        if not begin_data_table(
            f"##product_import_{id(rows)}",
            len(columns),
            flags,
            imgui.ImVec2(0.0, height),
            min_width=table_width,
        ):
            return
        for (label, _get, stretch, cap), width in zip(columns, widths, strict=True):
            if stretch:
                imgui.table_setup_column(
                    label, imgui.TableColumnFlags_.width_stretch, width
                )
            else:
                imgui.table_setup_column(
                    label,
                    imgui.TableColumnFlags_.width_fixed,
                    min(width, px(cap)) if cap else width,
                )
        data_table_headers()
        new_color = status_color("success")
        for row in rows:
            imgui.table_next_row()
            imgui.table_set_column_index(0)
            if row.new:
                imgui.text_colored(new_color, _product_status(row))
            else:
                imgui.text_disabled(_product_status(row))
            for index, (_label, get, _stretch, _cap) in enumerate(columns[1:], 1):
                imgui.table_set_column_index(index)
                text_clipped_tooltip(get(row))
        imgui.end_table()

    def _product_column_widths(self, rows: list[_ProductRow]) -> list[float]:
        """The width of the widest text of each column (its header or a cell), made once per
        import result and font size."""
        key = (id(rows), imgui.get_font_size())
        if self._product_widths[0] != key:
            self._product_widths = (
                key,
                [
                    max(
                        imgui.calc_text_size(text).x
                        for text in (label, *(get(row) for row in rows))
                    )
                    for label, get, _stretch, _cap in _product_columns()
                ],
            )
        return self._product_widths[1]

    def _product_table_width(self, rows: list[_ProductRow]) -> float:
        """The width (unscaled pixels) the product table needs to show its texts unclipped: the
        short columns up to their limit, the free-text ones whole."""
        pad = 2 * imgui.get_style().cell_padding.x
        total = sum(
            (min(width, px(cap)) if cap else width) + pad
            for (_label, _get, _stretch, cap), width in zip(
                _product_columns(), self._product_column_widths(rows), strict=True
            )
        )
        return total / px(1.0)

    def _render_about_modal(self) -> None:
        if self._about_requested:
            imgui.open_popup(S.ABOUT_TITLE)
            self._about_requested = False
        if not begin_dialog(S.ABOUT_TITLE, width=420.0):
            return
        imgui.text(S.APP_TITLE)
        imgui.text_disabled(S.ABOUT_VERSION.format(version=build_info.version_text()))
        imgui.spacing()
        imgui.text_wrapped(S.ABOUT_TEXT)
        imgui.spacing()
        imgui.text_disabled(S.ABOUT_LICENSE)
        imgui.text(S.ABOUT_WEBSITE)
        imgui.same_line()
        _link(_REPO_URL)
        clicked = dialog_buttons(S.MENU_CHECK_UPDATES, S.BTN_OK)
        if clicked == 0:
            self._start_update_check(manual=True)
        elif clicked == 1:
            imgui.close_current_popup()
        # The check's dialogs open on top of this one, which stays open behind them.
        self._render_update_check_modal()
        self._render_update_modal()
        end_dialog()

    def _render_update_check_modal(self) -> None:
        """A user-triggered update check: running, then up to date or why it failed. A found update
        replaces it with the update dialog."""
        if self._update_check_open_requested:
            imgui.open_popup(S.MENU_CHECK_UPDATES)
            self._update_check_open_requested = False
        if not begin_dialog(S.MENU_CHECK_UPDATES, width=420.0):
            return
        state = self._update_check_state
        if state is None:
            imgui.close_current_popup()
            end_dialog()
            return
        if state == "checking":
            imgui.text(S.UPDATE_CHECKING)
        elif state == "current":
            imgui.text_wrapped(S.UPDATE_UP_TO_DATE.format(version=__version__))
        else:
            imgui.text_wrapped(
                S.UPDATE_CHECK_FAILED.format(error=self._update_check_error)
            )
        label = S.BTN_CANCEL if state == "checking" else S.BTN_OK
        if dialog_buttons(label) == 0:
            self._update_check_state = None
            imgui.close_current_popup()
        end_dialog()

    def _render_update_modal(self) -> None:
        if self._update_prompt_requested:
            imgui.open_popup(S.UPDATE_TITLE)
            self._update_prompt_requested = False
        if not begin_dialog(S.UPDATE_TITLE, width=460.0):
            return
        info = self._update_info
        if info is None:
            end_dialog()
            return
        imgui.text_wrapped(
            S.UPDATE_AVAILABLE.format(latest=info.version, current=__version__)
        )
        if info.notes:
            imgui.spacing()
            imgui.separator()
            imgui.text_disabled(S.UPDATE_NOTES_HEADER)
            if imgui.begin_child("##update-notes", px_vec2(0.0, 220.0), True):
                # The release notes are Markdown: short sections of short items, laid out closer
                # than help pages.
                render_markdown(
                    info.notes, COMPACT_MARKDOWN, self._update_notes_selection
                )
            imgui.end_child()
        if host.home_assistant():
            # Home Assistant updates the editor with its integration.
            imgui.spacing()
            imgui.text_wrapped(S.UPDATE_HOME_ASSISTANT_INTEGRATION)
            # Nothing to choose: the dialog only informs. Seen once, the check at start does not
            # show this version again (Help > Check for Updates still does).
            if dialog_buttons(S.BTN_CLOSE) == 0:
                self._skip_update_version(info.version)
                imgui.close_current_popup()
            end_dialog()
            return
        installer = self._update_installer(info)
        if installer is not None:
            imgui.spacing()
            imgui.text_wrapped(S.UPDATE_INSTALL_HINT)
        clicked = dialog_buttons(
            S.UPDATE_INSTALL if installer is not None else S.UPDATE_DOWNLOAD,
            S.UPDATE_SKIP,
            S.UPDATE_LATER,
        )
        if clicked == 0 and installer is not None:
            self._install_update(installer)
            imgui.close_current_popup()
        elif clicked == 0:
            try:
                open_url(info.url)
            except Exception as e:
                self._log.error(
                    "could not open release page", url=info.url, error=str(e)
                )
            imgui.close_current_popup()
        elif clicked == 1:
            self._skip_update_version(info.version)
            imgui.close_current_popup()
        elif clicked == 2:
            imgui.close_current_popup()
        end_dialog()

    def _update_installer(self, info: UpdateInfo) -> ReleaseAsset | None:
        """The release's installer for this machine, when this installation updates in place."""
        if self._update_scope is None:
            return None
        return self_update.pick_installer(info.assets, platform.machine())

    def _install_update(self, installer: ReleaseAsset) -> None:
        """Download ``installer`` behind the progress modal, then run it and exit; it restarts the
        app with the project that is open now."""
        scope = self._update_scope
        if scope is None:
            return
        target = Path(tempfile.mkdtemp(prefix="xknx-update-")) / installer.name
        project = self._project_service.path if self._project_service.is_open else None
        open_project = str(project) if project is not None else None
        megabyte = 1024 * 1024

        def report(done: int, total: int) -> None:
            self.set_progress(
                done / total if total else None,
                S.UPDATE_DOWNLOAD_PROGRESS.format(
                    done=done // megabyte, total=total // megabyte
                )
                if total
                else "",
            )

        def worker() -> None:
            try:
                self_update.download(installer, target, report)
            except Exception as e:
                self._log.error(
                    "update could not be downloaded", url=installer.url, error=str(e)
                )
                return
            self._ui_executor.submit(
                lambda: self._start_update(target, scope, open_project)
            )

        self._run_bg(S.PROGRESS_DOWNLOAD_UPDATE, worker)

    def _start_update(
        self, installer: Path, scope: str, open_project: str | None
    ) -> None:
        try:
            self_update.start_installer(
                installer, self_update.installer_arguments(scope, open_project)
            )
        except OSError as e:
            self._log.error(
                "could not start the installer", path=str(installer), error=str(e)
            )
            return
        self._log.info("update installer started", path=str(installer))
        # The updated app opens it again.
        self._fresh_untitled = None
        hello_imgui.get_runner_params().app_shall_exit = True

    def _import_note_text(self, note: ImportLoss) -> str:
        """Localized, human-readable line for one import-loss note (code -> message)."""
        template = {
            import_notes.MULTIPLE_INSTALLATIONS: S.IMPORT_NOTE_MULTIPLE_INSTALLATIONS,
            import_notes.UNASSIGNED_DEVICES: S.IMPORT_NOTE_UNASSIGNED_DEVICES,
            import_notes.COM_OBJECT_TEXT_OVERRIDES: S.IMPORT_NOTE_COM_OBJECT_TEXT_OVERRIDES,
            import_notes.IP_CONFIG: S.IMPORT_NOTE_IP_CONFIG,
            import_notes.MULTI_SEGMENT: S.IMPORT_NOTE_MULTI_SEGMENT,
            import_notes.DROPPED_DUPLICATE_LINES: S.IMPORT_NOTE_DROPPED_DUPLICATE_LINES,
        }.get(note.code)
        if template is None:
            # Unknown code (forward-compat): fall back to the raw code + count so nothing is hidden.
            return f"{note.code} ({note.count})"
        text = template(note.count).format(count=note.count)
        if note.detail:
            return f"{text} {S.IMPORT_NOTE_EXAMPLES.format(examples=note.detail)}"
        return text

    def _render_import_notes_modal(self) -> None:
        if self._import_notes_requested:
            imgui.open_popup(S.IMPORT_NOTES_TITLE)
            self._import_notes_requested = False
        if not begin_dialog(S.IMPORT_NOTES_TITLE, min_width=520.0):
            return
        if self._import_notes_intro:
            imgui.text_wrapped(self._import_notes_intro)
            imgui.spacing()
        for note in self._import_notes:
            imgui.bullet()
            imgui.text_wrapped(self._import_note_text(note))
        if dialog_buttons(S.IMPORT_NOTES_CLOSE) == 0:
            imgui.close_current_popup()
        end_dialog()

    def _render_export_summary_modal(self) -> None:
        """A success window shown after a completed .knxproj export, listing the archive's details:
        file size, device/building/group-address counts, bundled manufacturer folders, and whether
        it carries a folder signature and a MyKnx certificate."""
        if self._export_summary_requested:
            imgui.open_popup(S.EXPORT_SUMMARY_TITLE)
            self._export_summary_requested = False
        if not begin_dialog(S.EXPORT_SUMMARY_TITLE, min_width=420.0):
            return
        summary = self._export_summary
        if summary is None:
            end_dialog()
            return
        imgui.text_wrapped(
            S.EXPORT_SUMMARY_INTRO.format(name=Path(self._export_summary_path).name)
        )
        imgui.spacing()
        yes, no = S.EXPORT_SUMMARY_YES, S.EXPORT_SUMMARY_NO
        rows = [
            (S.EXPORT_SUMMARY_PROJECT, summary.project_name),
            (S.EXPORT_SUMMARY_FILE_SIZE, human_size(summary.file_size)),
            (S.EXPORT_SUMMARY_FORMAT, self._export_summary_schema),
            (S.EXPORT_SUMMARY_MASTER_VERSION, str(summary.master_version)),
            (S.EXPORT_SUMMARY_EXPORTED_AT, self._export_summary_at),
            (S.EXPORT_SUMMARY_DEVICES, str(summary.device_count)),
            (
                S.EXPORT_SUMMARY_TOPOLOGY,
                f"{summary.area_count} / {summary.line_count}",
            ),
            (S.EXPORT_SUMMARY_BUILDINGS, str(summary.building_count)),
            (
                S.EXPORT_SUMMARY_FLOORS_ROOMS,
                f"{summary.floor_count} / {summary.room_count}",
            ),
            (S.EXPORT_SUMMARY_GROUP_ADDRESSES, str(summary.group_address_count)),
            (S.EXPORT_SUMMARY_GROUP_OBJECT_LINKS, str(summary.com_object_link_count)),
            (S.EXPORT_SUMMARY_FUNCTIONS, str(summary.function_count)),
            (S.EXPORT_SUMMARY_MANUFACTURERS, str(summary.manufacturer_count)),
            (S.EXPORT_SUMMARY_SIGNED, yes if summary.signed else no),
            (S.EXPORT_SUMMARY_CERTIFICATE, yes if summary.certificate else no),
        ]
        if imgui.begin_table("##export_summary", 2, imgui.TableFlags_.sizing_fixed_fit):
            for label, value in rows:
                imgui.table_next_row()
                imgui.table_next_column()
                imgui.text_disabled(label)
                imgui.table_next_column()
                imgui.text(value)
            imgui.end_table()
        if summary.unverifiable_folders:
            # The signature is a best-effort one the importer may reject: say why and name the files.
            imgui.spacing()
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            text = S.EXPORT_SUMMARY_UNSIGNED
            if self._export_summary_signer is not None and not summary.certificate:
                text += f" {S.EXPORT_SUMMARY_NOT_CERTIFIED}"
            imgui.text_wrapped(text)
            imgui.pop_style_color()
            _bullet_list("##export_unsigned_files", summary.unverifiable_files)
        incompatible = bool(summary.schema_incompatible_products)
        # Only offered while the exported project is open.
        removable = incompatible and (
            self._export_summary_session == self._project_service.download_generation
        )
        if incompatible:
            # The chosen ETS version cannot read some device's product data; this file will not
            # import. Flag it in red and list the affected devices, with a remove-and-re-export
            # action below.
            imgui.spacing()
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            text = S.EXPORT_SUMMARY_INCOMPAT
            if removable:
                count = len(self._export_summary_incompat_rows)
                text += f" {S.EXPORT_SUMMARY_INCOMPAT_REMOVE(count)}"
            imgui.text_wrapped(text)
            imgui.pop_style_color()
            _bullet_list(
                "##export_incompat_devices",
                [label for _nid, label in self._export_summary_incompat_rows],
            )
        if removable:
            labels = [
                S.EXPORT_INCOMPAT_REMOVE(len(self._export_summary_incompat_rows)),
                S.BTN_OPEN_FOLDER,
                S.EXPORT_SUMMARY_CLOSE,
            ]
            clicked = dialog_buttons(*labels)
            if clicked == 0:
                imgui.close_current_popup()
                self._remove_incompat_devices_and_export()
            elif clicked == 1:
                self._open_folder(Path(self._export_summary_path).parent)
            elif clicked == 2:
                imgui.close_current_popup()
        else:
            clicked = dialog_buttons(S.BTN_OPEN_FOLDER, S.EXPORT_SUMMARY_CLOSE)
            if clicked == 0:
                self._open_folder(Path(self._export_summary_path).parent)
            elif clicked == 1:
                imgui.close_current_popup()
        end_dialog()

    def _remove_incompat_devices_and_export(self) -> None:
        """Remove the devices the export summary names from the project exported, not from one
        opened since then, and export it again."""
        removed = self._export_summary_incompat_rows
        dest, session = self._export_summary_path, self._export_summary_session
        if not removed:
            return
        with self._catalog_service.io_lock:
            if self._project_service.download_generation != session:
                self._refuse_export(dest)
                return
            for nid, _label in removed:
                self._project_service.remove_device(nid)
        self._flash_toast(
            S.EXPORT_INCOMPAT_REMOVED(len(removed)).format(count=len(removed))
        )
        self._do_export_knxproj(dest, session, self._export_summary_signer)

    def _render_export_failure_modal(self) -> None:
        """The Export Failed window: which file, why, and for a certificate that could not be
        obtained the ways to export without one."""
        if self._export_failure_requested:
            imgui.open_popup(S.EXPORT_FAILED_TITLE)
            self._export_failure_requested = False
        if not begin_dialog(S.EXPORT_FAILED_TITLE, width=520.0):
            return
        failure = self._export_failure
        if failure is None:
            imgui.close_current_popup()
            end_dialog()
            return
        text, reason, signing = failure
        with heading():
            imgui.text_wrapped(text)
        imgui.spacing()
        if signing:
            imgui.text_wrapped(S.EXPORT_FAILED_CERTIFICATE)
        imgui.text_wrapped(reason)
        if signing:
            imgui.spacing()
            imgui.text_wrapped(S.EXPORT_FAILED_CERTIFICATE_HINT)
        if dialog_buttons(S.EXPORT_SUMMARY_CLOSE) == 0:
            self._export_failure = None
            imgui.close_current_popup()
        end_dialog()

    def _render_ets_result_modal(self) -> None:
        """The Export Complete window for an export through the installed ETS: whether it was
        certified, or exported without a certificate."""
        # The same title as the export summary, but a window of its own: closing this one
        # (nothing to show) must not close the summary.
        title = f"{S.EXPORT_SUMMARY_TITLE}###installed_tool_export_result"
        if self._ets_result_requested:
            imgui.open_popup(title)
            self._ets_result_requested = False
        if not begin_dialog(title, width=520.0):
            return
        message = self._ets_result
        if message is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(message)
        if dialog_buttons(S.EXPORT_SUMMARY_CLOSE) == 0:
            self._ets_result = None
            imgui.close_current_popup()
        end_dialog()

    def _render_signing_warning_modal(self) -> None:
        """One-time warning before an export whose folder signature would use a placeholder key:
        ETS rejects such a file on import. Shown once per session; confirming re-runs the export."""
        pending = self._signing_warning_pending
        if (
            pending is not None
            and self._project_service.download_generation != pending[1]
        ):
            # Another project is open than the one to export.
            self._refuse_export(pending[0])
            self._signing_warning_pending = pending = None
        if pending is not None and not _keep_popup_open(S.SIGNING_WARNING_TITLE):
            return
        if not begin_dialog(S.SIGNING_WARNING_TITLE, width=520.0):
            return
        if pending is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.push_style_color(imgui.Col_.text, imgui.ImVec4(0.85, 0.7, 0.3, 1.0))
        imgui.text_wrapped(S.SIGNING_WARNING_TEXT)
        imgui.pop_style_color()
        clicked = dialog_buttons(S.SIGNING_WARNING_EXPORT_ANYWAY, S.BTN_CANCEL)
        if clicked == 0:
            self._signing_warning_acknowledged = True
            self._signing_warning_pending = None
            imgui.close_current_popup()
            end_dialog()
            self._do_export_knxproj(*pending)
            return
        if clicked == 1:
            self._signing_warning_pending = None
            imgui.close_current_popup()
        end_dialog()

    # --- compact project ---------------------------------------------------

    def _can_compact(self) -> bool:
        """Compact needs an open project and no other background task (it rewrites the file)."""
        return (
            self._project_service.is_open
            and self._bg_thread is None
            and self._import_thread is None
            and not (self._myknx_thread is not None and self._myknx_thread.is_alive())
        )

    def _compact_progress(
        self, step: str, done: int, total: int, *, applying: bool
    ) -> None:
        """Map a compaction step to the progress modal: the product data analysis fills the bar (up
        to 80 percent when applying), storing follows, compacting the file runs indeterminate."""
        if step == STEP_DEVICES:
            self.set_progress(0.0, S.COMPACT_STEP_DEVICES)
        elif step.startswith(f"{STEP_MANUFACTURER}:"):
            mid = step.split(":", 1)[1]
            text = S.COMPACT_STEP_REMOVE if applying else S.COMPACT_STEP_ANALYSE
            share = 0.8 if applying else 1.0
            self.set_progress(
                share * done / total if total else None,
                text.format(manufacturer=mid),
            )
        elif step == STEP_STORE:
            self._progress_cancel = None
            self.set_progress(0.85, S.COMPACT_STEP_STORE)
        elif step == STEP_VACUUM:
            self.set_progress(1.0 if done else None, S.COMPACT_STEP_VACUUM)

    def _start_compact_analysis(self) -> None:
        """Analyse in the background what Compact Project would remove, then ask to confirm."""
        if not self._can_compact():
            return
        self._compact_session = self._project_service.download_generation

        def worker() -> None:
            result = self._project_service.analyse_compaction(
                lambda step, done, total: self._compact_progress(
                    step, done, total, applying=False
                )
            )
            if result is not None:
                self._compact_analysis = result
                self._compact_confirm_requested = True

        self._run_bg(S.PROGRESS_COMPACT_ANALYSE, worker)

    def _start_compact(self) -> None:
        """Compact the project that was analysed in the background; cancellable until it starts
        writing."""
        if not self._can_compact():
            return
        self._compact_cancel = False
        session = self._compact_session

        def worker() -> None:
            try:
                with self._catalog_service.io_lock:
                    if self._project_service.download_generation != session:
                        self._log.warning("not compacted: another project is open")
                        return
                    result = self._project_service.compact(
                        lambda step, done, total: self._compact_progress(
                            step, done, total, applying=True
                        ),
                        cancelled=lambda: self._compact_cancel,
                    )
            except CompactCancelled:
                self._log.info("compact project cancelled")
                self._flash_toast(S.COMPACT_CANCELLED)
                return
            if result is not None:
                self._compact_result = result
                self._compact_result_requested = True

        self._run_bg(S.PROGRESS_COMPACT, worker)
        self._progress_cancel = self._request_compact_cancel

    def _request_compact_cancel(self) -> None:
        self._compact_cancel = True

    def _render_compact_modal(self) -> None:
        """Confirm Compact Project: what will be removed, the file sizes and the warning."""
        if self._compact_session != self._project_service.download_generation:
            # Another project is open than the one analysed.
            self._compact_analysis = None
            self._compact_confirm_requested = False
        if self._compact_confirm_requested:
            imgui.open_popup(S.COMPACT_TITLE)
            self._compact_confirm_requested = False
        if not begin_dialog(S.COMPACT_TITLE, width=600.0):
            return
        analysis = self._compact_analysis
        if analysis is None:
            imgui.close_current_popup()
            end_dialog()
            return
        report = analysis.report
        if report.nothing_removed:
            imgui.text_wrapped(S.COMPACT_NOTHING_UNUSED)
        else:
            imgui.text_wrapped(S.COMPACT_INTRO)
            imgui.spacing()
            counts = [
                (S.COMPACT_APPLICATIONS, report.application_programs),
                (S.COMPACT_PRODUCTS, report.products),
                (S.COMPACT_MANUFACTURERS, report.manufacturers),
            ]
            if imgui.begin_table(
                "##compact_counts", 2, imgui.TableFlags_.sizing_fixed_fit
            ):
                for label, items in counts:
                    imgui.table_next_row()
                    imgui.table_next_column()
                    imgui.text_disabled(label)
                    imgui.table_next_column()
                    imgui.text(str(len(items)))
                imgui.end_table()
            if collapsing_header(S.COMPACT_DETAILS):
                details = [
                    *counts,
                    (S.COMPACT_HARDWARE, report.hardware),
                    (S.COMPACT_CATALOG_ITEMS, report.catalog_items),
                    (S.COMPACT_BAGGAGES, report.baggages),
                ]
                master = self._connection_service.master
                names = {
                    **(dict(master.manufacturers) if master is not None else {}),
                    **report.names,
                }
                imgui.begin_child("##compact_details", px_vec2(0.0, 220.0))
                for label, items in details:
                    if not items:
                        continue
                    imgui.text_disabled(f"{label} ({len(items)})")
                    for item in items:
                        name = names.get(item)
                        if name:
                            imgui.bullet_text(name)
                            imgui.same_line()
                            imgui.text_disabled(item)
                        else:
                            imgui.bullet_text(item)
                imgui.end_child()
        imgui.spacing()
        if imgui.begin_table("##compact_sizes", 2, imgui.TableFlags_.sizing_fixed_fit):
            for label, size in (
                (S.COMPACT_SIZE_NOW, analysis.file_size_before),
                (S.COMPACT_SIZE_ESTIMATE, analysis.file_size_after),
            ):
                imgui.table_next_row()
                imgui.table_next_column()
                imgui.text_disabled(label)
                imgui.table_next_column()
                imgui.text(human_size(size))
            imgui.end_table()
        if not report.nothing_removed:
            imgui.spacing()
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(S.COMPACT_WARNING)
            imgui.pop_style_color()
        clicked = dialog_buttons(S.COMPACT_CONFIRM, S.BTN_CANCEL)
        if clicked == 0:
            self._compact_analysis = None
            imgui.close_current_popup()
            self._start_compact()
        elif clicked == 1:
            self._compact_analysis = None
            imgui.close_current_popup()
        end_dialog()

    def _render_compact_result_modal(self) -> None:
        """Show the file size before and after Compact Project."""
        if self._compact_result_requested:
            imgui.open_popup(S.COMPACT_RESULT_TITLE)
            self._compact_result_requested = False
        if not begin_dialog(S.COMPACT_RESULT_TITLE, min_width=420.0):
            return
        result = self._compact_result
        if result is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(S.COMPACT_RESULT_TEXT)
        imgui.spacing()
        report = result.report
        rows = [
            (S.COMPACT_SIZE_BEFORE, human_size(result.file_size_before)),
            (S.COMPACT_SIZE_AFTER, human_size(result.file_size_after)),
            (S.COMPACT_APPLICATIONS, str(len(report.application_programs))),
            (S.COMPACT_PRODUCTS, str(len(report.products))),
            (S.COMPACT_MANUFACTURERS, str(len(report.manufacturers))),
        ]
        if imgui.begin_table("##compact_result", 2, imgui.TableFlags_.sizing_fixed_fit):
            for label, value in rows:
                imgui.table_next_row()
                imgui.table_next_column()
                imgui.text_disabled(label)
                imgui.table_next_column()
                imgui.text(value)
            imgui.end_table()
        if dialog_buttons(S.COMPACT_CLOSE) == 0:
            self._compact_result = None
            imgui.close_current_popup()
        end_dialog()

    def release_unused_parameters(self) -> None:
        """Release the evaluated parameters no panel or tool used in the last frame, outside the
        selection (once per frame, before it starts; see Settings > General > Memory Use)."""
        self._project_service.release_unused_dynamic_ui()

    def note_input(self) -> None:
        """Note the time when the last frame had input: the mouse moved, scrolled or held, a key
        held, or a field in use (once per frame, before it starts)."""
        io = imgui.get_io()
        if (
            io.mouse_delta.x
            or io.mouse_delta.y
            or io.mouse_wheel
            or io.mouse_wheel_h
            or imgui.is_any_mouse_down()
            or imgui.is_any_item_active()
            or any(imgui.is_key_down(key) for key in _named_keys())
        ):
            self._last_input = time.monotonic()

    def _ui_busy(self) -> bool:
        """Whether the user works in the app just now (any thread)."""
        return time.monotonic() - self._last_input < _BUSY_AFTER_INPUT

    def watch_db_frame(self) -> None:
        """Dev watchdog (XKNX_DEBUG_DB_FRAMES=1): log when the render thread keeps issuing DB queries
        across frames in which the project did not change — an uncached per-frame read in a panel."""
        msg = frame_db_profiler.end_frame(self._project_service.revision)
        if msg:
            self._log.warning(msg)

    def _toggle_bottom_expanded(self) -> None:
        if self._form != "wide":
            # The smaller layouts have no section across the full width: only the columns
            # change, and the usual layout has it when it is shown again.
            expanded = not self.bottom_expanded
            self._monitor_plugin.set_monitor_extended(expanded)
            self.bottom_expanded = expanded
            self._wide_layout["expanded"] = expanded
            data = load_settings("app")
            data["bottom_expanded"] = expanded
            data["wide_layout"] = self._wide_layout
            save_settings("app", data)
            return
        params = hello_imgui.get_runner_params().docking_params
        _keep_window_sections(params)
        expanded = not self.bottom_expanded
        self._rebuild_layout(expanded, _current_ratios(params, expanded))

    def _rebuild_layout(self, expanded: bool, ratios: dict[str, float]) -> None:
        """Rebuild the layout; the expanded bottom section shows every Group Monitor column."""
        params = hello_imgui.get_runner_params().docking_params
        params.docking_splits = create_docking_splits(expanded, ratios)
        params.layout_reset = True
        self._monitor_plugin.set_monitor_extended(expanded)
        if expanded != self.bottom_expanded:
            self.bottom_expanded = expanded
            data = load_settings("app")
            data["bottom_expanded"] = expanded
            save_settings("app", data)

    def _update_web_layout(self) -> None:
        """In the browser UI: switch to the layout for the size the app is shown in, once that
        size has settled; not while typing (a touch screen's keyboard makes the app shorter for
        a while) or with a button held."""
        io = imgui.get_io()
        wanted = form_factor(io.display_size.x, io.display_size.y, self._form)
        if wanted == self._form:
            self._form_since = None
            now = time.monotonic()
            if wanted == "wide" and now - self._wide_measured >= 1.0:
                params = hello_imgui.get_runner_params().docking_params
                self._wide_ratios = _current_ratios(params, self.bottom_expanded)
                if self._wide_ratios:
                    self._wide_measured = now
            return
        if io.want_text_input or any(imgui.is_mouse_down(b) for b in range(3)):
            return
        now = time.monotonic()
        if self._form_since is None:
            self._form_since = now
        if now - self._form_since < _LAYOUT_SETTLE:
            return
        self._form_since = None
        self._show_form(wanted)

    def _show_form(self, form: str) -> None:
        params = hello_imgui.get_runner_params().docking_params
        _keep_window_sections(params)
        if self._form == "wide":
            # Shown again when there is room, also after a restart (see _restore_wide_layout).
            self._wide_layout = {
                "docks": {
                    _dock_window_name(w): w.dock_space_name
                    for w in params.dockable_windows
                },
                "ratios": self._wide_ratios
                or _current_ratios(params, self.bottom_expanded),
                "expanded": self.bottom_expanded,
                "selected": [
                    _dock_window_name(w)
                    for w in params.dockable_windows
                    if w.focus_window_at_next_frame
                ],
            }
        from_wide = self._form == "wide"
        self._form = form
        key, default = self._context_help_setting()
        self._project_plugin.show_context_help = bool(
            load_settings("app").get(key, default)
        )
        if form == "wide":
            _restore_wide_layout(params, self._wide_layout)
            self._order_tabs(params)
            return
        data = load_settings("app")
        data["wide_layout"] = self._wide_layout
        save_settings("app", data)
        self._show_compact_layout(form, from_wide=from_wide)

    def start_with_stored_sections(self, size: tuple[float, float] | None) -> None:
        """Before the first frame: the stored section sizes belong to a dock space of ``size``, or
        the layout is built anew (None)."""
        self._section_proportions = SectionProportions(size)
        self._stored_layout_replaced = size is None

    def _keep_section_shares(self) -> None:
        if self._stored_layout_replaced:
            # The first frame still has the stored sections, the next one those of the new layout.
            self._stored_layout_replaced = False
            return
        params = hello_imgui.get_runner_params().docking_params

        def node(name: str) -> imgui.internal.DockNode | None:
            node_id = params.dock_space_id_from_name(name)
            return imgui.internal.dock_builder_get_node(node_id) if node_id else None

        self._section_proportions.update(
            node("MainDockSpace"), (node(name) for name in _SECTIONS)
        )

    def _context_help_setting(self) -> tuple[str, bool]:
        """The setting whether the editor shows its context help, and its default: on a phone
        (navigation and one section) apart and off at first, as there is little room."""
        if self._form in ("rows", "columns"):
            return "show_context_help_phone", False
        return "show_context_help", True

    def _show_compact_layout(self, form: str, *, from_wide: bool) -> None:
        """Build the smaller layout ``form``; its sections take the panels of the usual layout's
        sections (see compact_section). Coming ``from_wide``, each shows the tab its usual
        section of the same name showed; otherwise the tabs shown stay."""
        params = hello_imgui.get_runner_params().docking_params
        docks: dict[str, str] = self._wide_layout.get("docks", {})
        selected: set[str] = set(self._wide_layout.get("selected") or [])
        for w in params.dockable_windows:
            name = _dock_window_name(w)
            wide = docks.get(name, w.dock_space_name)
            w.dock_space_name = compact_section(wide, form)
            if from_wide:
                w.focus_window_at_next_frame = (
                    name in selected and w.dock_space_name == wide
                )
        # A section's tabs come in the order its windows are docked: a shared section lists the
        # main section's tabs first, then those of the top right, the bottom right and the
        # bottom left one (the usual sections keep their own order).
        rank = {section: i for i, section in enumerate(_SECTION_ORDER)}
        params.dockable_windows = sorted(
            params.dockable_windows,
            key=lambda w: rank.get(
                docks.get(_dock_window_name(w), w.dock_space_name), len(rank)
            ),
        )
        # A shared section shows the first of the tabs its sections showed (the main one's).
        shown: set[str] = set()
        for w in params.dockable_windows:
            if w.focus_window_at_next_frame:
                if w.dock_space_name in shown:
                    w.focus_window_at_next_frame = False
                shown.add(w.dock_space_name)
        _forget_tab_order(params)
        self._order_tabs(params)
        params.docking_splits = compact_docking_splits(form)
        params.layout_reset = True

    def _order_tabs(self, params: hello_imgui.DockingParams) -> None:
        """Have the tabs of the layout being built come in the order of the dockable windows."""
        self._tab_order = [_dock_window_name(w) for w in params.dockable_windows]
        # hello_imgui builds it in the next frame.
        self._tab_order_from = imgui.get_frame_count() + 2
        self._tab_order_until = imgui.get_frame_count() + 300

    def _settle_tab_order(self) -> None:
        """After a layout switch: move the tabs of each section into the order of the dockable
        windows, one tab per section and frame. Imgui keeps the place a window's tab had in a
        section whose id the new layout uses again, so the order of docking is not enough."""
        if not self._tab_order or imgui.get_frame_count() < self._tab_order_from:
            return
        if imgui.get_frame_count() > self._tab_order_until:
            self._tab_order = []
            return
        rank = {name: i for i, name in enumerate(self._tab_order)}
        internal = imgui.internal
        seen: set[int] = set()
        settled = True
        for w in hello_imgui.get_runner_params().docking_params.dockable_windows:
            window = internal.find_window_by_name(w.label)
            # The bindings type these as non-optional, but they can be None.
            node = window.dock_node if window is not None else None  # pyright: ignore[reportUnnecessaryComparison]
            bar = node.tab_bar if node is not None else None  # pyright: ignore[reportUnnecessaryComparison]
            if bar is None or bar.id_ in seen:  # pyright: ignore[reportUnnecessaryComparison]
                continue
            seen.add(bar.id_)
            tabs = list(bar.tabs)
            places = [
                i
                for i, tab in enumerate(tabs)
                if tab.window is not None  # pyright: ignore[reportUnnecessaryComparison]
                and tab.window.name.split("###")[-1] in rank
            ]
            wanted = sorted(
                places, key=lambda i: rank[tabs[i].window.name.split("###")[-1]]
            )
            for place, tab_index in zip(places, wanted, strict=True):
                if place != tab_index:
                    internal.tab_bar_queue_reorder(
                        bar, tabs[tab_index], place - tab_index
                    )
                    settled = False
                    break
        if settled and seen:
            self._tab_order = []

    def render_overlays(self) -> None:
        if web.active_hub is not None:
            self._update_web_layout()
        self._keep_section_shares()
        self._handle_editor_requests()
        self._drop_unchanged_untitled()
        self._settle_tab_order()
        self._project_service.take_rechecked_devices()
        self._project_service.take_calculated_values()
        self._project_service.take_product_data()
        self._sync_device_section()
        self._sync_project_log()
        self._keep_selected_tab()
        self._connection_plugin.tick()
        self._render_status_bar()
        render_section_menus()
        set_window_title(self._window_title())
        # Log the active OpenGL renderer once, from the frame path (context guaranteed current).
        # Skip it in the windowless web mode: its null backend has no GL context, so a context-less
        # glGetString would segfault at the C level (uncatchable) and crash startup.
        if not self._gl_logged:
            self._gl_logged = True
            if web.active_hub is None:
                _log_gl_renderer(self._log)
        self._theme_window.render()
        # Bring the Editor tab to the front when another view (Device Overview, Bus Diagram, Health)
        # selected a device. Consumed here (a per-frame global callback) rather than in the Editor
        # panel itself, because a background dock tab is not rendered and would never see the flag.
        # Use hello_imgui's docking API (focus_window_at_next_frame) — calling imgui.set_window_focus
        # by name from this post-render phase re-enters the docking layout and crashes.
        # An Editor already shown keeps the focus where it is: the arrow keys go on moving through
        # the tree a device was chosen in.
        editor_label = f"{_DOCK_LABELS['editor']()}###editor"
        if self._project_service.take_focus_editor() and not _window_shown(
            editor_label
        ):
            # Dockable windows are labelled "Title###name"; focus by the exact current label so the
            # ###editor identity matches after the language-aware title change.
            hello_imgui.get_runner_params().docking_params.focus_dockable_window(
                editor_label
            )
        if self._project_service.take_focus_group_addresses():
            hello_imgui.get_runner_params().docking_params.focus_dockable_window(
                f"{_DOCK_LABELS['group_addresses']()}###group_addresses"
            )
        # "Compare with…" from a device's context menu: the Tools panel; F2 on an element in a
        # tree: the Device tab (its name takes the keyboard); "Add → Devices…" in the Topology
        # tree: the catalog; "Show in Bus Diagram": the Bus Diagram. Each shown again when it was
        # closed, in front of the other tabs of its dock.
        asked = {
            "tools": self._project_plugin.take_focus_tools(),
            "device": self._project_plugin.take_focus_device(),
            "catalog": self._project_plugin.take_focus_catalog(),
            "bus_diagram": self._project_service.take_focus_bus_diagram(),
        }
        if any(asked.values()):
            for (
                window
            ) in hello_imgui.get_runner_params().docking_params.dockable_windows:
                if asked.get(_dock_window_name(window)):
                    window.is_visible = True
                    window.focus_window_at_next_frame = True
        if self._recover_plugin.take_focus_request():
            # Shown again when it was closed, and in front of the other tabs of its dock.
            for (
                window
            ) in hello_imgui.get_runner_params().docking_params.dockable_windows:
                if _dock_window_name(window) == "recover":
                    window.is_visible = True
                    window.focus_window_at_next_frame = True
        self._project_plugin.render_overlays()
        # Reload the group monitor on a project switch, flush it periodically.
        self._monitor_plugin.autosave_tick()
        self._render_progress_modal()
        self._render_import_password_modal()
        self._render_open_password_modal()
        self._render_copy_conflict_modal()
        self._render_vd_password_modal()
        self._render_running_editors_modal()
        self._render_project_elsewhere_modal()
        self._render_new_password_modal()
        self._render_network_consent_modal()
        self._render_overwrite_modal()
        self._render_ga_export_options_modal()
        self._render_ga_export_empty_modal()
        self._settings_window.render()
        # Asked from the Settings window inside it, else (the command palette) here.
        if not self._settings_window.is_open():
            self._render_language_question()
        self._render_projectstore_confirm_modal()
        self._render_url_prompt_modal()
        self._render_new_project_modal()
        self._render_myknx_sign_modal()
        self._render_about_modal()
        self._render_update_check_modal()
        self._render_update_modal()
        self._render_import_notes_modal()
        self._render_export_summary_modal()
        self._render_export_failure_modal()
        self._render_ets_result_modal()
        self._render_signing_warning_modal()
        self._render_compact_modal()
        self._render_compact_result_modal()
        self._render_knxprod_result_modal()
        self._keyring_plugin.render_window()
        self._backups_plugin.render_window()
        self._home_assistant_plugin.render_window()
        # The Signing Key dialog asked for from the Signing menu.
        if self._signing_plugin.take_open_request():
            imgui.open_popup(S.SIGNING_KEY_TITLE)
        self._render_signing_key_modal()
        self._connection_plugin.render_window()
        self._render_welcome()
        # Programming queue: advance it every frame (robust wakeup even if the bus was freed by a
        # non-queue op) and bring the Operations panel to the front when something was queued.
        # A recovery that ended behind another tab releases the bus too (its panel is not drawn).
        self._recover_plugin.service.advance()
        self._operations.tick()
        self._keep_awake.hold(self._operations_pending())
        if self._project_plugin.take_operations_focus():
            hello_imgui.get_runner_params().docking_params.focus_dockable_window(
                f"{_DOCK_LABELS['operations']()}###operations"
            )
        self._render_command_palette()
        self._render_file_dialog_error_modal()
        self.render_exit_modal()
        self._render_toasts()
        self._keep_dialog_open()

    def _keep_dialog_open(self) -> None:
        """Bringing a panel to the front closes an open modal dialog (imgui focuses the panel): while
        one is open, the panels asked to come to the front wait until it is closed, e.g. the tabs a
        switch to another layout shows (see _update_web_layout)."""
        windows = hello_imgui.get_runner_params().docking_params.dockable_windows
        # The bindings type it as non-optional, but it is None without a modal dialog.
        if imgui.internal.get_top_most_popup_modal() is not None:  # pyright: ignore[reportUnnecessaryComparison]
            for window in windows:
                if window.focus_window_at_next_frame:
                    window.focus_window_at_next_frame = False
                    self._focus_after_dialog.append(_dock_window_name(window))
            return
        if self._focus_after_dialog:
            for window in windows:
                if _dock_window_name(window) in self._focus_after_dialog:
                    window.focus_window_at_next_frame = True
            self._focus_after_dialog = []

    def _render_projectstore_confirm_modal(self) -> None:
        """Ask whether to overwrite an existing store folder or add a separate, renamed copy."""
        pending = self._projectstore_confirm
        if (
            pending is not None
            and self._project_service.download_generation != pending[2]
        ):
            # Another project is open than the one to export.
            self._refuse_export(str(pending[0]))
            self._projectstore_confirm = pending = None
        if pending is not None and not _keep_popup_open(S.MYKNX_DONGLE_EXISTS_TITLE):
            return
        if not begin_dialog(S.MYKNX_DONGLE_EXISTS_TITLE, width=480.0):
            return
        if pending is None:
            imgui.close_current_popup()
            end_dialog()
            return
        store, installer_guid, session = pending
        imgui.text_wrapped(
            S.MYKNX_DONGLE_EXISTS_PROMPT.format(pid=self._project_service.pid or "")
        )
        clicked = dialog_buttons(
            S.MYKNX_DONGLE_OVERWRITE, S.MYKNX_DONGLE_NEW_COPY, S.BTN_CANCEL
        )
        if clicked is not None:
            self._projectstore_confirm = None
            imgui.close_current_popup()
            if clicked == 0:
                self._export_to_ets6_projectstore(
                    store, installer_guid, session, create_copy=False
                )
            elif clicked == 1:
                self._export_to_ets6_projectstore(
                    store, installer_guid, session, create_copy=True
                )
        end_dialog()

    def _render_dongle_tab(self) -> None:
        """Step-by-step 'license with a dongle' in its tab of the export dialog; the dialog's first
        button writes the project into the ETS 6 ProjectStore."""
        # Read-only multiline input so the text stays selectable/copyable inline (mouse-drag +
        # Ctrl/Cmd+C). It does NOT word-wrap, so hard-wrap to the box width first (long paths and
        # P-XXXX_M-dummy stay intact) — otherwise long lines are clipped on the right.
        style = imgui.get_style()
        # The box's text width: inside its padding and the border (sized to its full content below,
        # so there is no scrollbar to leave room for), with the copy button right of the box.
        button_slot = icon_button_width(ICON_COPY) + style.item_spacing.x
        width = (
            imgui.get_content_region_avail().x
            - 2 * style.frame_padding.x
            - 2 * style.frame_border_size
            - button_slot
        )
        key = (S.MYKNX_DONGLE_STEPS, width)
        if self._dongle_steps_wrapped[0] != key:
            self._dongle_steps_wrapped = (key, _wrap_text(key[0], width))
        wrapped = self._dongle_steps_wrapped[1]
        # Size the box to its wrapped line count so every step shows without an inner scrollbar. The
        # read-only multiline advances one font line (no item spacing) per line, so use the plain line
        # height; the surrounding tab page was sized to fit exactly this box.
        lines = wrapped.count("\n") + 1
        height = lines * imgui.get_text_line_height() + 2 * style.frame_padding.y
        imgui.input_text_multiline(
            "##dongle_steps",
            wrapped,
            imgui.ImVec2(-button_slot, height),
            imgui.InputTextFlags_.read_only,
        )
        imgui.same_line()
        if copy_button("dongle_steps", S.MYKNX_DONGLE_STEPS):
            self._flash_toast(S.COPIED)

    def _probe_ets(self) -> None:
        """Detect a local ETS install (backend-independent) and record the outcome + a log line.

        Skipped in the browser UI (the server has no local ETS). The probe details go to the log so
        the reason for an unavailable export (not Windows / no ETS / missing .NET SDK) is visible.
        """
        if web.active_hub is not None:
            self._ets_install, self._ets_is5, self._ets_detection = None, False, None
            self._ets_backend_ok = False
            return
        det = detect_local_ets()
        self._ets_detection = det
        self._apply_ets_choice(det.ets6 is None)
        self._log.info(
            "local ETS detection",
            windows=det.is_windows,
            found=self._ets_install.directory if self._ets_install else None,
            backend=self._ets_backend_ok,
            detail=" | ".join(det.probed),
        )

    def _apply_ets_choice(self, use5: bool) -> None:
        """Select ETS 6 or ETS 5 from the probe, clamping to what was actually found."""
        det = self._ets_detection
        if det is None:
            self._ets_install, self._ets_is5, self._ets_backend_ok = None, False, False
            return
        if use5 and det.ets5 is None:
            use5 = False
        if not use5 and det.ets6 is None:
            use5 = det.ets5 is not None
        self._ets_is5 = use5
        self._ets_install = det.ets5 if use5 else det.ets6
        self._ets_backend_ok = det.ets5_backend if use5 else det.ets6_backend

    def _render_ets_local_tab(self) -> None:
        """'License through the installed ETS' tab: show the detected install and run the re-export."""
        amber = status_color("warning")
        green = status_color("success")
        det = self._ets_detection
        install = self._ets_install
        if install is None:
            imgui.push_style_color(imgui.Col_.text, amber)
            if det is not None and not det.is_windows:
                imgui.text_wrapped(S.MYKNX_ETS_NOT_WINDOWS)
            else:
                imgui.text_wrapped(S.MYKNX_ETS_NONE_FOUND)
            imgui.pop_style_color()
            # Debug detail: the probed locations and why each failed (raw paths, not translated).
            if det is not None:
                for line in det.probed:
                    imgui.text_disabled(line)
            return
        # When both ETS 6 and ETS 5 are installed, let the user pick which one signs.
        if det is not None and det.ets6 is not None and det.ets5 is not None:
            imgui.text_wrapped(S.MYKNX_ETS_PICK)
            if radio_button(
                S.MYKNX_ETS_PICK_ETS6.format(version=det.ets6.version or "?"),
                not self._ets_is5,
            ):
                self._apply_ets_choice(False)
            imgui.same_line()
            if radio_button(
                S.MYKNX_ETS_PICK_ETS5.format(version=det.ets5.version or "?"),
                self._ets_is5,
            ):
                self._apply_ets_choice(True)
        else:
            version = install.version or S.MYKNX_ETS_VERSION_UNKNOWN
            imgui.text_colored(green, S.MYKNX_ETS_FOUND.format(version=version))
        imgui.text_wrapped(S.MYKNX_ETS_HINT)
        if self._ets_is5:
            imgui.text_wrapped(S.MYKNX_ETS5_SLOW_HINT.format(tab=S.MYKNX_DONGLE_TAB))
        if not self._ets_backend_ok:
            imgui.push_style_color(imgui.Col_.text, amber)
            imgui.text_wrapped(S.MYKNX_ETS_NO_BACKEND)
            imgui.pop_style_color()
        if not install.tested:
            _, self._ets_accept_untested = checkbox(
                S.MYKNX_ETS_ACCEPT_UNTESTED, self._ets_accept_untested
            )

    def _do_export_via_ets(
        self, dest: str, session: int, *, accept_untested: bool
    ) -> None:
        """Export the project of ``session`` to a temp file, then re-export it through the installed
        ETS to ``dest``.

        The installed tool uses the user's licence and must produce a validated certificate.
        Runs off the UI thread because a run can take minutes.
        """
        if self._myknx_thread and self._myknx_thread.is_alive():
            return
        try:
            prepared = capture_export(
                self._project_service, self._catalog_service.io_lock, session
            )
        except OtherProjectOpen:
            self._refuse_export(dest)
            return
        except Exception as e:
            self._log.error("export preparation failed", path=dest, error=str(e))
            self._show_export_failure(dest, str(e) or type(e).__name__)
            return
        remove_unused = self._export_remove_unused
        # ETS 5 reads only project/20; stage at 20 for it regardless of the chosen export format.
        schema = "20" if self._ets_is5 else self._export_schema
        # Pick the matching helper for the detected version (captured on the UI thread).
        sign_local = ets5_local_sign if self._ets_is5 else ets_local_sign
        cancel_requested = threading.Event()

        def stage(text: str) -> None:
            if not cancel_requested.is_set():
                self.set_progress(None, text)

        def cancel_export() -> None:
            cancel_requested.set()
            self.set_progress(None, S.EXPORT_STAGE_CANCELLING)

        def _run() -> None:
            try:
                _export()
            finally:
                self._progress_running = False
                prepared.cleanup()

        def _export() -> None:
            stage(S.EXPORT_STAGE_BUNDLE)
            work: Path | None = None
            unsigned_files: list[str] = []
            try:
                work = Path(tempfile.mkdtemp(prefix="xknx_etsexport_"))
                staged = work / Path(dest).name
                result = export_knxproj(
                    prepared.source,
                    staged,
                    password=prepared.password,
                    schema=schema,
                    catalog_sources=partial(
                        catalog_export_sources,
                        catalog=self._catalog_service,
                        log=self._log,
                        on_collected=lambda: stage(S.EXPORT_STAGE_WRITE),
                    ),
                    fetch_master=True,
                    master_cache_dir=config_dir(),
                    remove_unused_products=remove_unused,
                    cancelled=cancel_requested.is_set,
                    module_arguments=prepared.module_arguments,
                    group_object_trees=prepared.group_object_trees,
                    binary_data_transform=binary_data_for_export,
                )
                if result.missing_references:
                    self._log.error(
                        "export: references missing from the manufacturer bundle; ETS will reject "
                        "the import (add the missing product to the catalog)",
                        references=", ".join(result.missing_references),
                        path=dest,
                        shown="dialog",
                    )
                    self._show_export_failure(
                        dest,
                        S.EXPORT_FAILED_MISSING.format(
                            references=", ".join(result.missing_references)
                        ),
                        heading=S.EXPORT_FAILED_NOT_IMPORTABLE,
                    )
                    return
                unsigned_files = result.unverifiable_files
                # The ETS run itself cannot be interrupted; honour a cancel issued during the
                # staging export before it starts.
                if cancel_requested.is_set():
                    raise ExportCancelled
                sign = sign_local(
                    staged,
                    dest,
                    password=prepared.password or None,
                    accept_untested=accept_untested,
                    progress=stage,
                )
                self._last_export_path = dest
                self._log.info(
                    "project exported through the installed ETS",
                    path=dest,
                    certificate=sign.certificate_written,
                    validation=sign.validation_ok,
                    license=sign.license_name,
                    devices=sign.licensed_devices,
                    notes="; ".join(sign.notes),
                )
                self._show_ets_result(
                    S.MYKNX_ETS_DONE_CERT.format(name=sign.license_name)
                )
            except ExportCancelled:
                self._log.info("export cancelled", path=dest)
                self._flash_toast(S.EXPORT_CANCELLED)
            except EtsExportError as e:
                self._log.error(
                    "ETS export failed",
                    path=dest,
                    error=str(e),
                    unsigned_files=", ".join(unsigned_files),
                    shown="dialog",
                )
                reason = str(e)
                if unsigned_files:
                    # The likely cause: the file handed to ETS had no reliable signature.
                    reason += (
                        f"\n\n{S.EXPORT_SUMMARY_UNSIGNED}\n{', '.join(unsigned_files)}"
                    )
                self._show_export_failure(dest, reason)
            except Exception as e:
                self._log.error(
                    "export failed",
                    path=dest,
                    error=f"{type(e).__name__}: {e}",
                    shown="dialog",
                )
                self._show_export_failure(dest, str(e) or type(e).__name__)
            finally:
                if work is not None:
                    shutil.rmtree(work, ignore_errors=True)

        try:
            self._begin_progress(S.EXPORT_PROGRESS_TEXT.format(name=Path(dest).name))
            self._progress_cancel = cancel_export
            self._myknx_thread = threading.Thread(target=_run, daemon=True)
            self._myknx_thread.start()
        except Exception as e:
            self._progress_running = False
            prepared.cleanup()
            self._log.error("export start failed", path=dest, error=str(e))
            self._show_export_failure(dest, str(e) or type(e).__name__)

    def _render_signing_key_modal(self) -> None:
        """Signing-key manager (view/edit/save/extract) as a dialog, opened from the Signing menu
        or from the export dialog.

        From the export dialog it is rendered inside that modal's scope so it stacks on top;
        closing it returns to the export dialog without cancelling the export."""
        if not begin_dialog(S.SIGNING_KEY_TITLE, width=40.0 * 16.0):
            return
        self._signing_plugin.render_contents()
        if dialog_buttons(S.SIGNING_KEY_CLOSE) == 0:
            imgui.close_current_popup()
        end_dialog()

    def _render_myknx_oauth_modal(self) -> None:
        """Configure the OAuth client credentials for the 2FA sign-in.

        Child modal of the export dialog: enter the client id/secret by hand, or extract them from
        the user's own ``Knx.Ets.MyKnx.dll``. Cached per-user so this is a one-time setup."""
        if not begin_dialog(S.MYKNX_OAUTH_TITLE, width=40.0 * 16.0):
            return
        imgui.text_wrapped(S.MYKNX_OAUTH_HELP)
        imgui.spacing()
        extracting = bool(
            self._myknx_oauth_extract_thread
            and self._myknx_oauth_extract_thread.is_alive()
        )
        if extracting:
            imgui.begin_disabled()
        imgui.text_disabled(S.MYKNX_OAUTH_CLIENT_ID)
        imgui.set_next_item_width(-1)
        _, self._myknx_client_id = imgui.input_text(
            "##oauth_cid", self._myknx_client_id
        )
        imgui.text_disabled(S.MYKNX_OAUTH_CLIENT_SECRET)
        imgui.set_next_item_width(-1)
        _, self._myknx_client_secret = imgui.input_text(
            "##oauth_secret", self._myknx_client_secret, imgui.InputTextFlags_.password
        )
        if extracting:
            imgui.end_disabled()
            imgui.text_disabled(S.MYKNX_OAUTH_EXTRACTING)
        elif imgui.button(S.MYKNX_OAUTH_EXTRACT, imgui.ImVec2(-1, 0)):
            self._myknx_oauth_dll_dialog = file_dialogs.open_file(
                S.MYKNX_OAUTH_EXTRACT,
                default_myknx_dll_path(),
                [MYKNX_DLL_NAME, "*.dll", S.MYKNX_OAUTH_ALL_FILES, "*"],
            )
        self._poll_myknx_oauth_dialog()
        if self._myknx_oauth_extract_error:
            imgui.text_colored(status_color("error"), self._myknx_oauth_extract_error)
        clicked = dialog_buttons(S.MYKNX_OAUTH_SAVE, S.SIGNING_KEY_CLOSE)
        if clicked == 0:
            client_id = self._myknx_client_id.strip()
            client_secret = self._myknx_client_secret.strip()
            save_myknx_oauth_credentials(client_id, client_secret)
            imgui.close_current_popup()
            # Continue straight into the browser sign-in once credentials are set.
            if client_id and client_secret:
                self._start_myknx_oauth_login()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _poll_myknx_oauth_dialog(self) -> None:
        if (
            self._myknx_oauth_dll_dialog is not None
            and self._myknx_oauth_dll_dialog.ready()
        ):
            result = self._myknx_oauth_dll_dialog.result()
            self._myknx_oauth_dll_dialog = None
            if result:
                self._start_myknx_oauth_extract(result[0])

    def _start_myknx_oauth_extract(self, dll_path: str) -> None:
        self._myknx_oauth_extract_error = ""

        def _work() -> None:
            try:
                client_id, client_secret = extract_oauth_credentials(dll_path)
                self._myknx_client_id = client_id
                self._myknx_client_secret = client_secret
                save_myknx_oauth_credentials(client_id, client_secret)
            except Exception as e:
                self._myknx_oauth_extract_error = f"{type(e).__name__}: {e}"

        self._myknx_oauth_extract_thread = threading.Thread(target=_work, daemon=True)
        self._myknx_oauth_extract_thread.start()

    def _palette_items(self) -> list[PaletteItem]:
        """What the command palette offers: the commands of the menus that can run now, the
        settings, the panels, and the open project's devices and group addresses."""
        return [
            *self._palette_commands(),
            *self._palette_settings(),
            *self._palette_languages(),
            *self._palette_panels(),
            *self._palette_project(),
        ]

    def _palette_commands(self) -> list[PaletteItem]:
        is_open = self._project_service.is_open
        connected = self._connection_plugin.connected
        running = self._mcp_plugin.is_running
        managed = host.current().mcp_managed
        theme = hello_imgui.get_runner_params().imgui_window_params.tweaked_theme.theme
        file, edit, view = S.MENU_FILE, S.MENU_EDIT, S.MENU_VIEW
        mcp, helps = S.MENU_MCP, S.MENU_HELP
        gateway = self._connection_plugin.menu_label
        commands: list[tuple[bool, str, str, str, Callable[[], None]]] = [
            (True, file, S.MENU_NEW_PROJECT, S.SHORTCUT_NEW, self._new_project),
            (True, file, S.MENU_OPEN_PROJECT, S.SHORTCUT_OPEN, self._open_project),
            (is_open, file, S.MENU_SAVE_AS, "", self._save_as),
            (
                is_open,
                file,
                S.MENU_EXPORT_KNXPROJ,
                S.SHORTCUT_EXPORT,
                self._export_knxproj,
            ),
            (
                self._can_compact(),
                file,
                S.MENU_COMPACT_PROJECT,
                "",
                self._start_compact_analysis,
            ),
            (
                is_open,
                file,
                self._backups_plugin.create_label,
                "",
                self._backups_plugin.ask_create,
            ),
            (
                True,
                file,
                self._backups_plugin.show_label,
                "",
                self._backups_plugin.show_window,
            ),
            (
                self._can_export_ga(),
                file,
                S.MENU_EXPORT_GA_EXPORT,
                "",
                self._export_ga_export,
            ),
            (
                is_open,
                file,
                S.MENU_IMPORT_GA,
                "",
                self._import_group_addresses,
            ),
            (
                True,
                file,
                S.MENU_LOAD_PRODUCT,
                "",
                self._choose_product_file,
            ),
            (
                True,
                file,
                S.MENU_SETTINGS,
                S.SHORTCUT_SETTINGS,
                self._settings_window.open,
            ),
            (self._can_undo(), edit, S.MENU_UNDO, S.SHORTCUT_UNDO, self._undo),
            (self._can_redo(), edit, S.MENU_REDO, S.SHORTCUT_REDO, self._redo),
            (True, view, S.MENU_RESTORE_LAYOUT, "", self._restore_default_layout),
            (
                True,
                view,
                S.MENU_HIGHLIGHT_CHANGES,
                "",
                lambda: self._set_highlight_changes(not self._highlight_changes),
            ),
            (
                True,
                view,
                S.MENU_CONTEXT_HELP,
                "",
                lambda: self._set_context_help(
                    not self._project_plugin.show_context_help
                ),
            ),
            *(
                (t != theme, view, label, "", lambda n=t.name: self._set_theme(n))
                for label, t in theme_menu_groups()[0]
            ),
            (
                connected,
                gateway,
                self._connection_plugin.disconnect_label,
                "",
                self._connection_plugin.disconnect,
            ),
            (
                not managed and not running,
                mcp,
                S.SETTINGS_MCP_START,
                "",
                self._start_mcp,
            ),
            (not managed and running, mcp, S.SETTINGS_MCP_STOP, "", self._stop_mcp),
            (
                True,
                S.MENU_SETTINGS,
                self._signing_plugin.menu_label,
                "",
                self._signing_plugin.open_window,
            ),
            (
                True,
                helps,
                S.MENU_CHECK_UPDATES,
                "",
                lambda: self._start_update_check(manual=True),
            ),
            (
                True,
                helps,
                S.MENU_REPORT_BUG,
                "",
                lambda: self._open_feedback(feedback.bug_report_url()),
            ),
            (
                True,
                helps,
                S.MENU_SUGGEST_FEATURE,
                "",
                lambda: self._open_feedback(feedback.feature_request_url()),
            ),
            (
                True,
                helps,
                S.MENU_SHOW_ISSUES,
                "",
                lambda: self._open_feedback(feedback.ISSUES_URL),
            ),
            (
                True,
                helps,
                S.MENU_ABOUT,
                "",
                lambda: setattr(self, "_about_requested", True),
            ),
        ]
        return [
            PaletteItem(label, where, action, shortcut)
            for shown, where, label, shortcut, action in commands
            if shown
        ]

    def _palette_settings(self) -> list[PaletteItem]:
        """Each setting, opening the Settings window where it is."""
        return [
            PaletteItem(
                setting.label(),
                f"{S.SETTINGS_TITLE} > {page.title()}",
                lambda p=page.key: self._settings_window.open(p),
            )
            for page in self._settings_window.pages()
            for setting in page.settings
        ]

    def _palette_languages(self) -> list[PaletteItem]:
        """The other interface and product languages, switched to as in the settings."""
        current, product = get_locale(), product_language()
        return [
            *(
                PaletteItem(
                    label, S.SETTING_LANGUAGE, lambda c=code: self._choose_language(c)
                )
                for code, label in _language_items()
                if code != current
            ),
            *(
                PaletteItem(
                    label,
                    S.SETTING_PRODUCT_LANGUAGE,
                    lambda c=code: self._switch_product_language(c),
                )
                for code, label in _product_language_items()
                if code != product
            ),
        ]

    def _palette_panels(self) -> list[PaletteItem]:
        """Each panel, shown and brought to the front."""

        def show(window: hello_imgui.DockableWindow) -> None:
            window.is_visible = True
            window.focus_window_at_next_frame = True

        return [
            PaletteItem(w.label.split("###")[0], S.MENU_PANELS, lambda w=w: show(w))
            for w in _view_menu_windows()
        ]

    def _palette_project(self) -> list[PaletteItem]:
        """The open project's devices and group addresses, as their lists name them; built
        again when the project changes."""
        service = self._project_service
        if not service.is_open or service.loading:
            return []
        key = (service.generation, service.revision)
        if self._palette_project_items[0] == key:
            return self._palette_project_items[1]
        items: list[PaletteItem] = []
        for device in service.devices:

            def select(dev: object = device) -> None:
                service.selected_device = dev  # type: ignore[assignment]
                service.focus_editor()

            items.append(
                PaletteItem(device_label(device), PROJECT_S.PANEL_DEVICE, select)
            )
        for ga in service.group_addresses:

            def reveal(ga_id: int = ga.id) -> None:
                service.request_group_address(ga_id)
                service.focus_group_addresses()

            label = f"{ga.address}  {ga.name}" if ga.name else ga.address
            items.append(PaletteItem(label, PROJECT_S.PANEL_GROUP_ADDRESS, reveal))
        self._palette_project_items = (key, items)
        return items

    def _render_command_palette(self) -> None:
        if self._palette_open:
            imgui.open_popup("##cmd_palette")
            self._palette_open = False
        center = imgui.get_main_viewport().get_center()
        imgui.set_next_window_pos(
            imgui.ImVec2(center.x, center.y - px(180.0)),
            imgui.Cond_.appearing,
            imgui.ImVec2(0.5, 0.0),
        )
        width = min(px(620.0), imgui.get_main_viewport().size.x - px(16.0))
        imgui.set_next_window_size(imgui.ImVec2(width, 0.0), imgui.Cond_.appearing)
        # Its own arrow keys and Enter move through and pick from the list below its field, so
        # imgui's keyboard navigation stays out of it (it would move away from the field).
        if not imgui.begin_popup("##cmd_palette", imgui.WindowFlags_.no_nav_inputs):
            return
        if self._palette_focus:
            imgui.set_keyboard_focus_here()
            self._palette_focus = False
        # The search field with its clear button, as everywhere; as wide as the list below.
        self._palette_query = filter_box(
            "##cmd_query", S.PALETTE_HINT, self._palette_query
        )
        found = [
            item
            for item in self._palette_items()
            if matches(self._palette_query, (item.label, item.where))
        ][:_PALETTE_ROWS]
        if found:
            self._palette_index = max(0, min(self._palette_index, len(found) - 1))
            keyed = True
            if imgui.is_key_pressed(imgui.Key.down_arrow):
                self._palette_index = (self._palette_index + 1) % len(found)
            elif imgui.is_key_pressed(imgui.Key.up_arrow):
                self._palette_index = (self._palette_index - 1) % len(found)
            else:
                keyed = False
            chosen = -1
            if imgui.is_key_pressed(imgui.Key.enter) or imgui.is_key_pressed(
                imgui.Key.keypad_enter
            ):
                chosen = self._palette_index
            # A framed list as wide as the field above it, as high as its rows (up to 16).
            rows = min(len(found), 16) * imgui.get_text_line_height_with_spacing()
            padding = imgui.get_style().window_padding.y
            if imgui.begin_child(
                "##cmd_list",
                imgui.ImVec2(0.0, rows + 2 * padding),
                imgui.ChildFlags_.borders,
            ):
                for i, item in enumerate(found):
                    current = i == self._palette_index
                    if self._render_palette_row(item, i, current):
                        chosen = i
                    # The row moved to with the arrow keys stays in sight.
                    if current and keyed and not imgui.is_item_visible():
                        imgui.set_scroll_here_y()
                imgui.end_child()
            if chosen >= 0:
                imgui.close_current_popup()
                found[chosen].action()
        else:
            imgui.text_disabled(S.PALETTE_NO_MATCH)
        if imgui.is_key_pressed(imgui.Key.escape):
            imgui.close_current_popup()
        imgui.end_popup()

    @staticmethod
    def _render_palette_row(item: PaletteItem, index: int, current: bool) -> bool:
        """One row: what it does, with its shortcut, and where it is (a menu, the settings, a
        device) at the right, greyed. Whether it was clicked."""
        start = imgui.get_cursor_pos_x()
        # The visible width, without the scrollbar (the row's highlight reaches under it).
        right = start + imgui.get_content_region_avail().x
        clicked = imgui.selectable(f"##cmd{index}", current)[0]
        imgui.same_line(start)
        imgui.text(item.label)
        if item.shortcut:
            imgui.same_line()
            imgui.text_disabled(item.shortcut)
        # Where it is, at the right; left out where the row has no room for it (a phone).
        imgui.same_line()
        where = imgui.calc_text_size(item.where).x
        if imgui.get_cursor_pos_x() + where <= right:
            imgui.same_line(right - where)
            imgui.text_disabled(item.where)
        else:
            imgui.new_line()
        return clicked

    def _window_title(self) -> str:
        """The app name, preceded by the open project's name and file (see ``window_title``)."""
        service = self._project_service
        if not service.is_open:
            return S.APP_TITLE
        key = (service.generation, service.revision)
        if key != self._title_key and not service.loading:
            info = service.get_project_metadata()
            self._title_key = key
            self._title_name = info.name.strip() if info is not None else ""
        name = (
            self._title_name if self._title_key and self._title_key[0] == key[0] else ""
        )
        return window_title(name, service.path)

    def _flash_toast(self, text: str) -> None:
        """Show a short green feedback toast (e.g. 'Copied'). Called from panels via PluginAPI."""
        self._toasts.add(text, "success", 2.0)

    def _warn_toast(self, text: str) -> None:
        """Show why something was refused or failed, in an orange toast that stays a while (a
        click closes it). Called from panels via PluginAPI."""
        self._toasts.add(text, "warning", 8.0)

    def _render_toasts(self) -> None:
        """Surface new warning/error log records as transient bottom-right toasts."""
        if self._mirror_notice is not None:
            self._toasts.add(
                S.MIRROR_NOTICE.format(home=self._mirror_notice), "success", 10.0
            )
            self._mirror_notice = None
        if self._read_only_notice is not None:
            self._toasts.add(self._read_only_notice, "warning", 15.0)
            self._read_only_notice = None
        for level, text in self._project_service.take_notices():
            self._toasts.add(text, level, 15.0)
        for rec in self._log_service.get_records():
            if rec.timestamp <= self._toast_seen_ts:
                continue
            self._toast_seen_ts = rec.timestamp
            text = log_toast(rec.level, rec.plugin, rec.event, rec.payload)
            if text is not None:
                self._toasts.add(text, rec.level, 6.0)
        self._toasts.render()

    def protect_drawing(self, runner_params: hello_imgui.RunnerParams) -> None:
        """Go on after an error in a panel, a menu or an overlay, and show it as a toast."""
        protect_drawing(runner_params, self._render_toasts, self._show_not_saved)

    def _show_not_saved(self, error: ProjectWriteError) -> None:
        """Say why a change was not written to the project file, in a toast that stays long enough
        to read what helps. Not again while it shows: the same edit may be tried in every
        frame."""
        text = str(error)
        if any(toast.text == text for toast in self._toasts.items):
            return
        self._log.error(
            "change not saved", error=text, cause=str(error.__cause__), shown=True
        )
        self._toasts.add(text, "error", 15.0)

    def _choose_language(self, code: str, *, ask: bool = True) -> None:
        """A new interface language chosen (in the settings, the command palette): ask whether
        the product texts are shown in its language too, where that would change them; else, and
        without ``ask``, switch at once and keep the product language."""
        if code == get_locale():
            return
        known = {language.culture for language in PRODUCT_LANGUAGES}
        new = culture(code)
        if new == product_language() or new not in known or not ask:
            self._switch_language(code, product_language())
        else:
            self._language_question = code

    def _render_settings_dialogs(self) -> None:
        """The dialogs a setting opens, on top of the Settings window."""
        self._render_clear_cache_modal()
        self._render_language_question()

    def _render_language_question(self) -> None:
        title = f"{S.SETTING_PRODUCT_LANGUAGE}###language_question"
        code = self._language_question
        if code is not None and not imgui.is_popup_open(title):
            imgui.open_popup(title)
        if not begin_dialog(title, width=460.0):
            return
        name = next(
            (
                label
                for c, label in _product_language_items()
                if c == culture(code or "")
            ),
            "",
        )
        imgui.text_wrapped(S.LANGUAGE_PRODUCT_TOO.format(language=name))
        clicked = dialog_buttons(S.BTN_YES, S.BTN_NO, S.BTN_CANCEL)
        if clicked is not None:
            imgui.close_current_popup()
            self._language_question = None
            if code is not None and clicked == 0:
                # The product texts follow the interface language.
                self._switch_language(code, None)
            elif code is not None and clicked == 1:
                self._switch_language(code, product_language())
        end_dialog()

    def _switch_language(self, code: str, product: str | None) -> None:
        """Show the UI in ``code`` from now on and remember it, with the product texts in
        ``product`` (None: in the UI's language). The devices are built again only when that
        changes their texts; cancelling that returns to the languages before."""
        previous, previous_product = get_locale(), chosen_product_language()
        texts = (product_text_languages(), plugin_language())
        self._apply_language(code, product)
        if (product_text_languages(), plugin_language()) == texts:
            return

        def undo() -> None:
            set_locale(previous)
            set_product_language(previous_product)
            self._ui_executor.submit(
                lambda: self._apply_language(previous, previous_product)
            )

        self._rebuild_in_language(undo)

    def _switch_product_language(self, code: str) -> None:
        """Prefer product texts in ``code`` from now on and remember it; the UI language stays.
        Cancelling the device rebuild returns to the product language before."""
        previous = chosen_product_language()
        self._apply_product_language(code)

        def undo() -> None:
            set_product_language(previous)
            self._ui_executor.submit(lambda: self._apply_product_language(previous))

        self._rebuild_in_language(undo)

    def _rebuild_in_language(self, undo: Callable[[], None]) -> None:
        """Rebuild the devices in the languages just set, behind the progress bar; ``undo`` brings
        back the languages before when the rebuild is cancelled."""
        cancel = threading.Event()

        # Device labels are parsed per language; re-resolve + rebuild the device views in
        # the new language on a worker thread behind the progress bar, so the (slow)
        # re-parse of every application doesn't freeze the UI on the next frame.
        def _reresolve() -> None:
            def report(done: int, total: int, sub: str = "") -> None:
                if cancel.is_set():
                    return
                text = S.PROGRESS_DEVICES.format(done=done, total=total)
                self.set_progress(
                    done / total if total else None,
                    f"{text} — {sub}" if sub else text,
                )

            self._project_service.build_progress = report
            try:
                done = self._project_service.refresh_catalog_resolution(
                    rebuild=True, cancelled=cancel.is_set
                )
            finally:
                self._project_service.build_progress = None
            if not done:
                # Back to the languages before; their devices are all reused, not built again.
                undo()
                _ = self._project_service.devices

        def _cancel() -> None:
            cancel.set()
            self.set_progress(None, S.PROGRESS_CANCELLING)

        self._run_bg(S.PROGRESS_LANGUAGE, _reresolve)
        if self._progress_running:
            self._progress_cancel = _cancel

    def _apply_language(self, code: str, product: str | None) -> None:
        set_locale(code)
        set_product_language(product)
        data = load_settings("app")
        data["locale"] = code
        data["product_language"] = product
        save_settings("app", data)
        # Re-translate the docked panel/tab titles in place (kept identity via ###name).
        self._refresh_dock_titles()

    def _apply_product_language(self, code: str | None) -> None:
        set_product_language(code)
        data = load_settings("app")
        data["product_language"] = code
        save_settings("app", data)

    def _render_view_menu(self) -> None:
        """View menu: the default layout, which panels are shown, the status bar, and the light
        and the dark theme."""
        params = hello_imgui.get_runner_params()
        if imgui.menu_item(S.MENU_RESTORE_LAYOUT, "", False)[0]:
            self._restore_default_layout()
        zoom = web.zoom()
        if zoom is not None:
            imgui.separator()
            if imgui.menu_item(
                S.MENU_ZOOM_IN, S.SHORTCUT_ZOOM_IN, False, zoom < web.ZOOMS[-1]
            )[0]:
                web.zoom_step(1)
            if imgui.menu_item(
                S.MENU_ZOOM_OUT, S.SHORTCUT_ZOOM_OUT, False, zoom > web.ZOOMS[0]
            )[0]:
                web.zoom_step(-1)
            reset = f"{S.MENU_ZOOM_RESET} ({round(zoom * 100)} %)"
            if imgui.menu_item(
                reset, S.SHORTCUT_ZOOM_RESET, False, abs(zoom - 1.0) > 0.001
            )[0]:
                web.zoom_step(0)
        imgui.separator()
        windows = _view_menu_windows()
        # The panels in a submenu of their own: they are many.
        if imgui.begin_menu(S.MENU_PANELS):
            if imgui.menu_item(S.MENU_SHOW_ALL, "", False)[0]:
                for w in windows:
                    w.is_visible = True
            if imgui.menu_item(S.MENU_HIDE_ALL, "", False)[0]:
                for w in windows:
                    if w.can_be_closed:
                        w.is_visible = False
            imgui.separator()
            for w in windows:
                changed, visible = imgui.menu_item(
                    w.label, "", w.is_visible, w.can_be_closed
                )
                if changed:
                    w.is_visible = visible
            imgui.end_menu()
        imgui.separator()
        if imgui.menu_item(S.MENU_HIGHLIGHT_CHANGES, "", self._highlight_changes)[0]:
            self._set_highlight_changes(not self._highlight_changes)
        context_help = self._project_plugin.show_context_help
        if imgui.menu_item(S.MENU_CONTEXT_HELP, "", context_help)[0]:
            self._set_context_help(not context_help)
        changed, shown = imgui.menu_item(S.MENU_STATUS_BAR, "", self._show_status_bar)
        if changed:
            self._show_status_bar = shown
        # The light and the dark theme at hand; the others in the settings.
        imgui.separator()
        current = params.imgui_window_params.tweaked_theme.theme
        for label, theme in theme_menu_groups()[0]:
            if imgui.menu_item(label, "", theme == current)[0] and theme != current:
                self._set_theme(theme.name)
        if imgui.menu_item(S.MENU_MORE_THEMES, "", False)[0]:
            self._settings_window.open("general")

    def _restore_default_layout(self) -> None:
        params = hello_imgui.get_runner_params()
        docks = {panel.name: panel.dock for panel in self.get_all_panels()}
        if self._form != "wide":
            # The smaller layout from the start, and the usual one when there is room.
            self._wide_layout = {"docks": docks, "ratios": {}, "expanded": False}
            if self.bottom_expanded:
                self._toggle_bottom_expanded()
            self._show_compact_layout(self._form, from_wide=True)
        else:
            for w in params.docking_params.dockable_windows:
                w.dock_space_name = docks.get(_dock_window_name(w), w.dock_space_name)
            self._rebuild_layout(expanded=False, ratios={})
        reset_all_tables()
        self._project_plugin.reset_layout()

    def _set_highlight_changes(self, shown: bool) -> None:
        self._highlight_changes = shown
        set_highlight_changes(shown)
        data = load_settings("app")
        data["highlight_changes"] = shown
        save_settings("app", data)

    def _set_context_help(self, shown: bool) -> None:
        self._project_plugin.show_context_help = shown
        data = load_settings("app")
        data[self._context_help_setting()[0]] = shown
        save_settings("app", data)

    def _refresh_dock_titles(self) -> None:
        """Update docked panel/tab titles to the current language without recreating windows.

        The visible title is rebuilt from the translated string while the ``###name`` id stays fixed,
        so imgui keeps each window's identity and dock position across the language switch."""
        params = hello_imgui.get_runner_params()
        for w in params.docking_params.dockable_windows:
            name = _dock_window_name(w)
            getter = _DOCK_LABELS.get(name)
            if getter is not None:
                w.label = f"{getter()}###{name}"

    def _save_mcp_settings(self, running: bool) -> None:
        """Host, port, token and whether the server runs, restored on the next start; nothing
        when the program that started the editor set up the server (--mcp)."""
        if host.current().mcp_managed:
            return
        save_settings(
            "mcp",
            {
                "host": self._mcp_host,
                "port": self._mcp_port,
                "token": self._mcp_token,
                "running": running,
            },
        )

    def _persist_mcp_fields(self) -> None:
        """Store the current host/port/token without changing the stored running flag.

        The main save path only fires on start/stop; typing a new host without restarting would
        otherwise be lost on the next app launch. Call after every edit of these fields."""
        self._save_mcp_settings(running=self._mcp_plugin.is_running)

    def _start_mcp(self, *, save: bool = True) -> None:
        """Start the MCP server; when it cannot start, say why (a toast, and beside the status)."""
        self._mcp_error = None
        try:
            self._mcp_plugin.start(
                self._mcp_host, int(self._mcp_port or "8765"), self._mcp_token
            )
        except PortInUseError as e:
            self._mcp_error = S.MCP_PORT_IN_USE.format(port=e.port)
        except Exception as e:
            self._log.error("MCP server start failed", error=f"{type(e).__name__}: {e}")
            self._mcp_error = S.MCP_START_FAILED.format(error=str(e))
        if self._mcp_error is not None:
            self._flash_toast(self._mcp_error)
        elif save:
            self._save_mcp_settings(running=True)

    def _render_mcp_error(self) -> None:
        """Why the last start failed, while the server is stopped."""
        if self._mcp_error is None or self._mcp_plugin.is_running:
            return
        imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + px(360.0))
        imgui.text_colored(status_color("error"), self._mcp_error)
        imgui.pop_text_wrap_pos()

    def _stop_mcp(self) -> None:
        self._mcp_plugin.stop()
        self._save_mcp_settings(running=False)
        self._log.info("MCP server stopped")

    def _render_mcp_menu(self) -> None:
        """The MCP menu's content (the app draws the menu itself): whether the embedded server
        runs, Start/Stop, its address, and its settings (the AI/MCP page of the Settings window)."""
        running = self._mcp_plugin.is_running
        managed = host.current().mcp_managed
        self._render_mcp_status_row(running)
        self._render_mcp_error()
        if managed:
            imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + px(360.0))
            imgui.text_disabled(self._mcp_managed_text())
            imgui.pop_text_wrap_pos()
        if running or managed:
            imgui.text_disabled(self._mcp_url())
        imgui.separator()
        if imgui.menu_item(S.MENU_SETTINGS, "", False)[0]:
            self._settings_window.open(_MCP_SETTINGS_PAGE)

    def _render_mcp_status_row(self, running: bool) -> None:
        """Whether the server runs, and the button that starts or stops it right-aligned beside
        it (not where the program that started the editor runs it)."""
        if host.current().mcp_managed:
            self._render_mcp_status(running)
            return
        imgui.align_text_to_frame_padding()
        self._render_mcp_status(running)
        label = S.SETTINGS_MCP_STOP if running else S.SETTINGS_MCP_START
        button_w = imgui.calc_text_size(label).x + 2 * imgui.get_style().frame_padding.x
        imgui.same_line()
        right = imgui.get_cursor_pos_x() + imgui.get_content_region_avail().x - button_w
        imgui.set_cursor_pos_x(max(right, imgui.get_cursor_pos_x()))
        if imgui.button(label):
            if running:
                self._stop_mcp()
            else:
                self._start_mcp()

    def _render_mcp_status(self, running: bool) -> None:
        if running:
            imgui.text_colored(status_color("success"), S.SETTINGS_MCP_RUNNING)
        else:
            imgui.text_disabled(S.SETTINGS_MCP_STOPPED)

    def _mcp_url(self) -> str:
        """The address MCP clients use: the one the program that started the editor gave
        (--mcp-url, a proxy in front), else the server's own."""
        return host.current().mcp_url or _mcp_advertise_url(
            self._mcp_host, self._mcp_port
        )

    @staticmethod
    def _mcp_managed_text() -> str:
        """Who set up the MCP server and how clients sign in, when the editor did not."""
        if host.home_assistant():
            return S.MCP_HOME_ASSISTANT
        return S.MCP_MANAGED

    # --- the Settings window ---------------------------------------------------------------

    def _connect_like_home_assistant(self, transport: str, address: str) -> None:
        """Connect the editor over the interface or router Home Assistant's KNX integration
        uses (``address``: the gateway, or the multicast group for routing)."""
        routing = transport == "routing"
        self._connection_plugin.configure(
            "" if routing else address,
            address if routing else "",
            routing,
            connection_type=parse_connection_type(transport),
        )
        self._connection_plugin.connect()

    def _settings_pages(self) -> list[SettingsPage]:
        """The pages of the Settings window (built once; their settings read the live state)."""
        if self._settings_page_list is None:
            self._settings_page_list = [
                SettingsPage(
                    "general", lambda: S.SETTINGS_PAGE_GENERAL, self._general_settings()
                ),
                SettingsPage(
                    CONNECTION_SETTINGS_PAGE,
                    lambda: S.SETTINGS_PAGE_CONNECTION,
                    self._connection_plugin.settings(),
                ),
                SettingsPage(
                    BACKUPS_SETTINGS_PAGE,
                    lambda: S.SETTINGS_PAGE_BACKUPS,
                    self._backups_plugin.settings(),
                ),
                SettingsPage(
                    _MCP_SETTINGS_PAGE,
                    lambda: S.SETTINGS_PAGE_MCP,
                    self._mcp_settings(),
                    intro=lambda: (
                        S.MCP_INFO_MANAGED if host.current().mcp_managed else S.MCP_INFO
                    ),
                ),
                SettingsPage(
                    "folders", lambda: S.SETTINGS_PAGE_FOLDERS, self._folder_settings()
                ),
                SettingsPage(
                    "catalog",
                    lambda: S.SETTINGS_PAGE_CATALOG,
                    self._catalog_plugin.settings(),
                ),
                SettingsPage(
                    "monitor",
                    lambda: S.SETTINGS_PAGE_MONITOR,
                    self._monitor_plugin.settings(self._open_folder),
                ),
            ]
            if host.home_assistant():
                self._settings_page_list.append(
                    SettingsPage(
                        HOME_ASSISTANT_SETTINGS_PAGE,
                        lambda: _home_assistant_strings.MENU,
                        self._home_assistant_plugin.settings(),
                    )
                )
        return self._settings_page_list

    def _general_settings(self) -> list[Setting]:
        params = hello_imgui.get_runner_params()
        font_scale = FontScaleSlider()

        def set_language(code: object) -> None:
            # Asked only in the Settings window; through MCP the product language stays.
            self._choose_language(str(code), ask=self._settings_window.is_open())

        def set_product_language(code: object) -> None:
            if str(code) != product_language():
                self._switch_product_language(str(code))

        def set_fps(shown: object) -> None:
            self._show_status_fps = bool(shown)

        def set_idling(enabled: object) -> None:
            params.fps_idling.enable_idling = bool(enabled)

        return [
            Setting(
                "language",
                lambda: S.SETTING_LANGUAGE,
                "choice",
                get=get_locale,
                set=set_language,
                choices=_language_items,
            ),
            Setting(
                "product_language",
                lambda: S.SETTING_PRODUCT_LANGUAGE,
                "choice",
                get=product_language,
                set=set_product_language,
                choices=_product_language_items,
                hint=lambda: S.SETTING_PRODUCT_LANGUAGE_HINT,
            ),
            Setting(
                "theme",
                lambda: S.SETTING_THEME,
                "custom",
                get=lambda: params.imgui_window_params.tweaked_theme.theme.name,
                set=self._set_theme,
                choices=_theme_choices,
                render=self._render_theme_setting,
            ),
            Setting(
                "font_scale",
                lambda: S.THEME_FONT_SCALE,
                "int",
                get=font_scale.get,
                set=lambda percent: font_scale.set(int(percent)),
                bounds=(font_scale.MIN, font_scale.MAX),
                render=font_scale.render,
            ),
            Setting(
                "status_fps",
                lambda: S.SETTING_STATUS_FPS,
                "bool",
                get=lambda: self._show_status_fps,
                set=set_fps,
            ),
            # The web mode paces its frames itself: no idling to toggle there.
            Setting(
                "idling",
                lambda: S.SETTING_IDLING,
                "bool",
                get=lambda: params.fps_idling.enable_idling,
                set=set_idling,
                hint=lambda: S.SETTING_IDLING_HINT,
                shown=lambda: web.active_hub is None,
            ),
            Setting(
                "update_check",
                lambda: S.SETTING_UPDATE_CHECK,
                "bool",
                get=self._update_check_enabled,
                set=lambda enabled: self._set_update_check_enabled(bool(enabled)),
            ),
            Setting(
                "memory_use",
                lambda: S.SETTING_MEMORY_USE,
                "choice",
                get=self._memory_use,
                set=lambda mode: self._set_memory_use(str(mode)),
                choices=lambda: [
                    ("automatic", S.MEMORY_USE_AUTOMATIC),
                    ("low", S.MEMORY_USE_LOW),
                    ("high", S.MEMORY_USE_HIGH),
                ],
                hint=lambda: S.SETTING_MEMORY_USE_HINT,
            ),
            Setting(
                "open_last_project",
                lambda: S.SETTING_OPEN_LAST_PROJECT,
                "bool",
                get=self._open_last_project_enabled,
                set=lambda enabled: self._set_open_last_project_enabled(bool(enabled)),
                hint=lambda: S.SETTING_OPEN_LAST_PROJECT_HINT,
            ),
            Setting(
                "export_format",
                lambda: S.SETTING_EXPORT_FORMAT,
                "choice",
                get=lambda: self._export_schema,
                set=lambda value: self._set_export_schema(str(value)),
                choices=lambda: [
                    ("23", S.EXPORT_FORMAT_ETS6),
                    ("20", S.EXPORT_FORMAT_ETS5),
                ],
            ),
            Setting(
                "export_method",
                lambda: S.SETTING_EXPORT_METHOD,
                "choice",
                get=lambda: self._export_method or "auto",
                set=lambda value: self._set_export_method(
                    "" if str(value) == "auto" else str(value)
                ),
                choices=lambda: [
                    ("auto", S.SETTING_EXPORT_METHOD_AUTO),
                    ("ets", S.MYKNX_ETS_TAB),
                    ("myknx", S.MYKNX_SIGN_TAB),
                    ("dongle", S.MYKNX_DONGLE_TAB),
                ],
            ),
            Setting(
                "signing_key",
                lambda: S.SIGNING_KEY_TITLE,
                "custom",
                render=self._render_signing_setting,
            ),
        ]

    def _render_signing_setting(self) -> None:
        """Open the Signing Key dialog (the key that signs .knxproj exports); like the theme
        button, close the Settings window first so the dialog is not covered by it."""
        if imgui.button(S.SIGNING_KEY_BUTTON):
            imgui.close_current_popup()
            self._signing_plugin.open_window()

    def _set_theme(self, name: object) -> None:
        theme = next((t for _, t in _theme_items() if t.name == str(name)), None)
        if theme is None:
            raise ValueError(f"unknown theme {name!r}")
        tweaked = hello_imgui.get_runner_params().imgui_window_params.tweaked_theme
        tweaked.theme = theme
        apply_theme(tweaked)

    def _render_theme_setting(self) -> None:
        """The theme: a drop-down with the light and the dark theme first, and the button that
        opens the theme's colours (closing the Settings window, which would cover them)."""
        tweaked = hello_imgui.get_runner_params().imgui_window_params.tweaked_theme
        current = next(
            (label for label, theme in _theme_items() if theme == tweaked.theme), ""
        )
        customize = S.SETTING_THEME_CUSTOMIZE
        button = (
            imgui.calc_text_size(customize).x + 2 * imgui.get_style().frame_padding.x
        )
        room = (
            imgui.get_content_region_avail().x
            - button
            - imgui.get_style().item_spacing.x
        )
        beside = room >= px(160.0)
        imgui.set_next_item_width(room if beside else -1)
        if begin_combo("##theme", current):
            for index, group in enumerate(theme_menu_groups()):
                if index:
                    imgui.separator()
                for label, theme in group:
                    if imgui.selectable(label, theme == tweaked.theme)[0]:
                        self._set_theme(theme.name)
            end_combo()
        if beside:
            imgui.same_line()
        if imgui.button(customize):
            imgui.close_current_popup()
            self._theme_window.open = True

    def _folder_settings(self) -> list[Setting]:
        def folder(
            key: str, label: Callable[[], str], path: Callable[[], Path]
        ) -> Setting:
            def render() -> None:
                imgui.align_text_to_frame_padding()
                imgui.push_text_wrap_pos(0.0)
                imgui.text_disabled(str(path()))
                imgui.pop_text_wrap_pos()
                if imgui.button(f"{S.BTN_OPEN_FOLDER}##{key}"):
                    self._open_folder(path())
                if key == "cache_folder":
                    imgui.same_line()
                    imgui.begin_disabled(not self._cache_holds_files())
                    if imgui.button(S.BTN_CLEAR_CACHE):
                        self._clear_cache_size = cache_size()
                        self._clear_cache_requested = True
                    imgui.end_disabled()

            return Setting(key, label, "custom", get=lambda: str(path()), render=render)

        return [
            folder("cache_folder", lambda: S.SETTING_CACHE_FOLDER, cache_dir),
            folder("config_folder", lambda: S.SETTING_CONFIG_FOLDER, config_dir),
            folder("log_folder", lambda: S.SETTING_LOG_FOLDER, log_dir),
        ]

    def _mcp_settings(self) -> list[Setting]:
        """The AI/MCP page: the embedded MCP server, its address, and how to register it in
        an AI tool. Where the program that started the editor runs the server (Home Assistant),
        only its status, address and how to sign in."""

        def managed() -> bool:
            return host.current().mcp_managed

        def configurable() -> bool:
            return not managed()

        def set_host(value: object) -> None:
            self._mcp_host = str(value).strip()
            self._persist_mcp_fields()

        def set_port(value: object) -> None:
            port = str(value).strip()
            if port and not (port.isdigit() and 0 < int(port) < 65536):
                raise ValueError(f"not a port: {value!r}")
            self._mcp_port = port
            self._persist_mcp_fields()

        def set_token(value: object) -> None:
            self._mcp_token = str(value)
            self._persist_mcp_fields()

        def set_discovery(value: object) -> None:
            if value not in _MCP_DISCOVERY:
                raise ValueError(f"not a tool discovery: {value!r}")
            self._mcp_discovery = str(value)
            save_settings(_MCP_TOOLS_SETTINGS, {"discovery": self._mcp_discovery})

        return [
            Setting(
                "mcp_status",
                lambda: S.PANEL_MCP,
                "custom",
                get=lambda: "running" if self._mcp_plugin.is_running else "stopped",
                render=self._render_mcp_status_setting,
            ),
            Setting(
                "mcp_host",
                lambda: S.SETTINGS_MCP_HOST,
                "custom",
                get=lambda: self._mcp_host,
                set=set_host,
                hint=lambda: S.MCP_HOST_HINT,
                render=self._render_mcp_host_setting,
                shown=configurable,
            ),
            Setting(
                "mcp_port",
                lambda: S.SETTINGS_MCP_PORT,
                "text",
                get=lambda: self._mcp_port,
                set=set_port,
                shown=configurable,
            ),
            Setting(
                "mcp_token",
                lambda: S.SETTINGS_MCP_TOKEN,
                "password",
                get=lambda: self._mcp_token,
                set=set_token,
                shown=configurable,
                secret=True,
            ),
            Setting(
                "mcp_tool_discovery",
                lambda: S.SETTING_MCP_TOOL_DISCOVERY,
                "choice",
                get=lambda: self._mcp_discovery,
                set=set_discovery,
                # Approximate initial-context sizes for each discovery mode.
                choices=lambda: [
                    ("all", f"{S.MCP_DISCOVERY_ALL} (~63k tokens)"),
                    ("search", f"{S.MCP_DISCOVERY_SEARCH} (~3k tokens)"),
                    ("catalog", f"{S.MCP_DISCOVERY_CATALOG} (~12k tokens)"),
                ],
                hint=lambda: S.SETTING_MCP_TOOL_DISCOVERY_HINT,
            ),
            Setting(
                "mcp_endpoint",
                lambda: S.MCP_ENDPOINT,
                "custom",
                get=self._mcp_url,
                hint=lambda: self._mcp_managed_text() if managed() else "",
                render=lambda: self._copy_row(self._mcp_url(), "endpoint"),
            ),
            Setting(
                "mcp_clients",
                lambda: S.SETTING_MCP_CLIENTS,
                "custom",
                get=lambda: dict(self._mcp_client_commands(placeholder=True)),
                # Found by the names of the tools too.
                keywords=lambda: " ".join(n for n, _ in self._mcp_client_commands()),
                render=self._render_mcp_clients,
                wide=True,
            ),
        ]

    def _render_mcp_status_setting(self) -> None:
        self._render_mcp_status_row(self._mcp_plugin.is_running)
        self._render_mcp_error()

    def _render_mcp_host_setting(self) -> None:
        """Host preset first (this computer only / all networks), then the free host input below
        it: a specific interface's address shows as neither preset."""
        presets = ("127.0.0.1", "0.0.0.0")
        try:
            selected = presets.index(self._mcp_host.strip())
        except ValueError:
            selected = -1
        labels = [S.MCP_HOST_PRESET_LOCAL, S.MCP_HOST_PRESET_NETWORK]
        chosen: str | None = None
        imgui.set_next_item_width(-1)
        if begin_combo("##mcp_host_preset", labels[selected] if selected >= 0 else ""):
            for preset, label in zip(presets, labels, strict=True):
                if imgui.selectable(label, preset == self._mcp_host.strip())[0]:
                    chosen = preset
            end_combo()
        imgui.set_next_item_width(-1)
        changed, self._mcp_host = imgui.input_text("##mcp_host", self._mcp_host)
        if chosen is not None:
            self._mcp_host = chosen
            changed = True
        if changed:
            self._persist_mcp_fields()

    def _render_mcp_clients(self) -> None:
        imgui.push_text_wrap_pos(0.0)
        managed = host.current().mcp_managed
        if host.home_assistant() and managed:
            imgui.text_disabled(S.MCP_COMMANDS_HINT_HOME_ASSISTANT)
        else:
            imgui.text_disabled(
                S.MCP_COMMANDS_HINT_MANAGED if managed else S.MCP_COMMANDS_HINT
            )
        imgui.pop_text_wrap_pos()
        for label, command in self._mcp_client_commands():
            # Each tool as the section itself: its name, then the text, as close as the
            # section's title is to its text; the copy button right of the text it copies.
            imgui.spacing()
            imgui.text(label)
            if text_with_copy_button(f"mcp_cmd_{label}", command):
                self._flash_toast(S.COPIED)

    def _mcp_client_commands(
        self, *, placeholder: bool = False
    ) -> list[tuple[str, str]]:
        """The commands that register the MCP server in the AI tools, with the tools' names. A
        bearer token, when set, is woven in (an inline header for the first, an env var for the
        second, which only takes the token by env-var name); ``placeholder`` puts ``<token>`` in
        its place."""
        url = self._mcp_url()
        token = self._mcp_command_token()
        if token and placeholder:
            token = "<token>"
        claude_cmd = (
            S.MCP_CLAUDE_CMD_AUTH.format(url=url, token=token)
            if token
            else S.MCP_CLAUDE_CMD.format(url=url)
        )
        codex_cmd = (
            S.MCP_CODEX_CMD_AUTH.format(url=url, token=token)
            if token
            else S.MCP_CODEX_CMD.format(url=url)
        )
        return [("Claude Code", claude_cmd), ("Codex", codex_cmd)]

    def _mcp_command_token(self) -> str:
        """The bearer token in the example commands: the one set here; inside Home Assistant a
        placeholder for the user's Home Assistant token (MCP_HOME_ASSISTANT says so); else the
        one the program that started the editor set."""
        if not host.current().mcp_managed:
            return self._mcp_token.strip()
        if host.home_assistant():
            return host.HOME_ASSISTANT_TOKEN_PLACEHOLDER
        return os.environ.get("XKNX_MCP_AUTH_TOKEN", "").strip()

    def _copy_row(self, text: str, ident: str) -> None:
        """``text`` with a button that copies it, on the line of the setting's name."""
        if text_with_copy_button(ident, text, aligned=True):
            self._flash_toast(S.COPIED)

    def _render_welcome(self) -> None:
        """A centered welcome card shown while no project is open: New / Open / Recent."""
        if self._project_service.is_open or self._progress_running:
            self._welcome_dismissed = False  # show again next time there's no project
            return
        if self._welcome_dismissed:
            return
        viewport = imgui.get_main_viewport()
        imgui.set_next_window_pos(
            viewport.get_center(), imgui.Cond_.appearing, imgui.ImVec2(0.5, 0.5)
        )
        imgui.set_next_window_size(px_vec2(580.0, 0.0), imgui.Cond_.appearing)
        flags = imgui.WindowFlags_.no_collapse | imgui.WindowFlags_.no_saved_settings
        flags |= follow_screen(S.WELCOME_TITLE, 580.0)
        # p_open=True gives the window a close (X) button; when clicked it returns open=False.
        with floating_window_border():
            expanded, still_open = imgui.begin(S.WELCOME_TITLE, True, flags)
        # Docked, its tab's close button closes it.
        still_open = still_open and not closed_from_tab(S.WELCOME_TITLE)
        if expanded:
            imgui.text_wrapped(S.WELCOME_HINT)
            imgui.spacing()
            # New / Open / Recover side by side, split evenly across the card width.
            spacing = imgui.get_style().item_spacing.x
            btn_w = (imgui.get_content_region_avail().x - spacing * 2) / 3.0
            if imgui.button(S.MENU_NEW_PROJECT, imgui.ImVec2(btn_w, 0)):
                self._new_project()
            imgui.same_line()
            if imgui.button(S.MENU_OPEN_PROJECT, imgui.ImVec2(btn_w, 0)):
                self._open_project()
            imgui.same_line()
            # Recover reconstructs a project by reading devices off the bus (no file needed).
            # Recover is a docked tab now, so dismiss the welcome card and focus that tab.
            if imgui.button(S.WELCOME_RECOVER, imgui.ImVec2(btn_w, 0)):
                self._recover_plugin.open_window()
                self._welcome_dismissed = True
            recent = self._recent_files()
            if recent:
                imgui.spacing()
                imgui.separator()
                imgui.text_disabled(S.WELCOME_RECENT)
                for path in recent:
                    # Append the full path as a hidden id part: two recents can share a filename
                    # (e.g. the same project on a share and locally), and a bare label would give
                    # them the same imgui ID ("conflicting ID" warning). Show the full path on hover
                    # so identically-named entries are distinguishable.
                    if imgui.selectable(f"{Path(path).name}##{path}", False)[0]:
                        self._do_open_project(path)
                    if imgui.is_item_hovered():
                        imgui.set_tooltip(path)
            imgui.spacing()
            if imgui.button(S.WELCOME_CLOSE, imgui.ImVec2(-1, 0)):
                still_open = False
        imgui.end()
        if not still_open:
            self._welcome_dismissed = True
            # Closing the Welcome (X or the Close button) without picking New/Open/Recover would
            # otherwise strand the user with no project (every action is then a no-op). Give them a
            # fresh untitled project instead; "Save As…" lets them name it later.
            if not self._project_service.is_open:
                self._new_untitled_project()

    def get_all_panels(self) -> list[PanelDefinition]:
        panels: list[PanelDefinition] = []
        for plugin in self._plugins:
            panels.extend(plugin.panels)
        return panels


# Bumped whenever the default docking layout changes, so a stored layout is replaced once.
_LAYOUT_VERSION = 19


_SECTIONS = ("RightSpace", "DeviceSpace", "LeftSpace", "BottomSpace")
# The one menu that holds the menus that do not fit side by side (Font Awesome "bars").
_ICON_MENU = ""
# The button at the right end of the menu bar that opens the Settings window (Font Awesome "gear").
_ICON_SETTINGS = ""
# The page of the Settings window with the MCP server.
_MCP_SETTINGS_PAGE = "mcp"
# The settings file of the MCP server's Tool Discovery, and its choices.
_MCP_TOOLS_SETTINGS = "mcp_tools"
_MCP_DISCOVERY = ("all", "search", "catalog")


# Rows the command palette shows at most.
_PALETTE_ROWS = 60


def _view_menu_windows() -> list[hello_imgui.DockableWindow]:
    """The panels the View menu shows and hides."""
    docking = hello_imgui.get_runner_params().docking_params
    return [w for w in docking.dockable_windows if w.include_in_view_menu]


def menus_shown(widths: Sequence[float], room: float, overflow: float) -> int:
    """How many menus ``widths`` wide fit side by side in ``room``: all, or as many as fit
    beside the one menu ``overflow`` wide that holds the others."""
    if sum(widths) <= room:
        return len(widths)
    used, shown = overflow, 0
    for width in widths:
        if used + width > room:
            break
        used += width
        shown += 1
    return shown


def _menu_width(label: str) -> float:
    """About as wide as a menu ``label`` is in the menu bar, with the spacing after it."""
    return (
        imgui.calc_text_size(label, hide_text_after_double_hash=True).x
        + 2 * imgui.get_style().item_spacing.x
    )


@contextlib.contextmanager
def _bar_item_spacing() -> Generator[None]:
    """The spacing for an entry of the menu bar: its highlight reaches half the item spacing
    past the text, and so down to the bar's lower edge (one pixel stays free at the top, as
    imgui rounds the upper half down)."""
    style = imgui.get_style()
    reach = style.frame_padding.y * 2 - 1.0
    imgui.push_style_var(
        imgui.StyleVar_.item_spacing, imgui.ImVec2(style.item_spacing.x, reach)
    )
    try:
        yield
    finally:
        imgui.pop_style_var()


def _bar_menu(label: str) -> bool:
    """``imgui.begin_menu`` for a menu of the menu bar, highlighted down to the bar's edge; its
    contents keep the usual spacing."""
    with _bar_item_spacing():
        return imgui.begin_menu(label)


def _theme_items() -> list[tuple[str, hello_imgui.ImGuiTheme_]]:
    """The themes with their labels, the light and the dark theme first."""
    return [item for group in theme_menu_groups() for item in group]


def _theme_choices() -> list[tuple[str, str]]:
    """The themes as choices of the theme setting: their names and labels."""
    return [(theme.name, label) for label, theme in _theme_items()]


# The usual sections in the order their tabs are listed where they share one section.
_SECTION_ORDER = (
    "LeftSpace",
    "MainDockSpace",
    "DeviceSpace",
    "RightSpace",
    "BottomSpace",
)
_DEFAULT_RATIOS = {
    # Wide enough for the Device panel's action buttons in one row.
    "right": 0.2,
    "device": 0.5,
    # Wide enough that the stacked navigation tabs (Buildings, Devices, Group Addresses, Catalog)
    # all fit without the tab-bar overflow (">>") arrow.
    "left": 0.39,
    "bottom": 0.345,
}


def _split(
    initial: str, new: str, direction: imgui.Dir, ratio: float
) -> hello_imgui.DockingSplit:
    split = hello_imgui.DockingSplit()
    split.initial_dock = initial
    split.new_dock = new
    split.direction = direction
    split.ratio = ratio
    return split


def create_docking_splits(
    bottom_expanded: bool = False, ratios: dict[str, float] | None = None
) -> list[hello_imgui.DockingSplit]:
    """The sections of the layout. The bottom section sits under the left column, or with
    ``bottom_expanded`` across the full width."""
    r = {**_DEFAULT_RATIOS, **(ratios or {})}
    right = _split("MainDockSpace", "RightSpace", imgui.Dir.right, r["right"])
    device = _split("RightSpace", "DeviceSpace", imgui.Dir.up, r["device"])
    left = _split("MainDockSpace", "LeftSpace", imgui.Dir.left, r["left"])
    if bottom_expanded:
        bottom = _split("MainDockSpace", "BottomSpace", imgui.Dir.down, r["bottom"])
        return [bottom, right, device, left]
    bottom = _split("LeftSpace", "BottomSpace", imgui.Dir.down, r["bottom"])
    return [right, device, left, bottom]


# The browser UI's layouts by the size the app is shown in (app units, the browser's size divided
# by its zoom): the usual one from this width on, and smaller ones below it. Switching back and
# forth needs a little more or less than the limit, so a size right at it does not flip.
_WIDE_MIN = 1000.0
_WIDE_MARGIN = 40.0
# How long a new size has to stay before the layout changes (resizing, turning the device).
_LAYOUT_SETTLE = 0.4


def form_factor(width: float, height: float, current: str | None = None) -> str:
    """The layout for an app of this size: ``"wide"`` (the usual one), ``"rows"`` (navigation
    above the rest: a portrait screen), ``"rows3"`` (also the bottom section: a large portrait
    screen) or ``"columns"`` (navigation beside the rest: a small landscape screen)."""
    limit = _WIDE_MIN
    if current == "wide":
        limit -= _WIDE_MARGIN
    elif current is not None:
        limit += _WIDE_MARGIN
    if width >= limit:
        return "wide"
    if height < width:
        return "columns"
    return "rows3" if width >= 600.0 and height >= 800.0 else "rows"


def compact_section(section: str, form: str) -> str:
    """The section of a smaller layout that takes the panels of a section of the usual one: the
    navigation keeps its own, the bottom one too with ``rows3``, all others share the main one."""
    if section == "LeftSpace" or (form == "rows3" and section == "BottomSpace"):
        return section
    return "MainDockSpace"


def compact_docking_splits(form: str) -> list[hello_imgui.DockingSplit]:
    """The sections of a smaller layout (see form_factor)."""
    if form == "columns":
        return [_split("MainDockSpace", "LeftSpace", imgui.Dir.left, 0.42)]
    if form == "rows3":
        return [
            _split("MainDockSpace", "BottomSpace", imgui.Dir.down, 0.28),
            _split("MainDockSpace", "LeftSpace", imgui.Dir.up, 0.45),
        ]
    return [_split("MainDockSpace", "LeftSpace", imgui.Dir.up, 0.42)]


def _restore_wide_layout(
    params: hello_imgui.DockingParams, layout: dict[str, Any]
) -> None:
    """Rebuild the usual layout as remembered when a smaller one replaced it."""
    docks: dict[str, str] = layout.get("docks", {})
    selected: set[str] = set(layout.get("selected") or [])
    for w in params.dockable_windows:
        name = _dock_window_name(w)
        w.dock_space_name = docks.get(name, w.dock_space_name)
        if name in selected:
            w.focus_window_at_next_frame = True
    _forget_tab_order(params)
    params.docking_splits = create_docking_splits(
        bool(layout.get("expanded", False)), layout.get("ratios") or {}
    )
    params.layout_reset = True


def _section_tab_names(label: str) -> list[str]:
    """The stable names of the tabs in the section of the window ``label``, in their order."""
    window = imgui.internal.find_window_by_name(label)
    # The bindings type these as non-optional, but they can be None.
    node = window.dock_node if window is not None else None  # pyright: ignore[reportUnnecessaryComparison]
    bar = node.tab_bar if node is not None else None  # pyright: ignore[reportUnnecessaryComparison]
    if bar is None:  # pyright: ignore[reportUnnecessaryComparison]
        return []
    return [
        tab.window.name.split("###")[-1]
        for tab in bar.tabs
        if tab.window is not None  # pyright: ignore[reportUnnecessaryComparison]
    ]


def _selected_tab_window(names: list[str]) -> str | None:
    """The window name of the selected tab in the section of the tabs ``names`` (stable names)."""
    for w in hello_imgui.get_runner_params().docking_params.dockable_windows:
        if _dock_window_name(w) not in names:
            continue
        window = imgui.internal.find_window_by_name(w.label)
        # The bindings type these as non-optional, but they can be None.
        node = window.dock_node if window is not None else None  # pyright: ignore[reportUnnecessaryComparison]
        bar = node.tab_bar if node is not None else None  # pyright: ignore[reportUnnecessaryComparison]
        if bar is None:  # pyright: ignore[reportUnnecessaryComparison]
            continue
        for tab in bar.tabs:
            if tab.id_ == bar.selected_tab_id and tab.window is not None:  # pyright: ignore[reportUnnecessaryComparison]
                return tab.window.name
    return None


def _forget_tab_order(params: hello_imgui.DockingParams) -> None:
    """Let the tabs of a rebuilt layout come in the order of the dockable windows: imgui keeps
    the place a window's tab had in a section whose id the rebuilt layout uses again. Before
    imgui runs (the start) there are no windows yet."""
    if cast("object | None", imgui.get_current_context()) is None:
        return
    for w in params.dockable_windows:
        window = imgui.internal.find_window_by_name(w.label)
        if window is not None:  # pyright: ignore[reportUnnecessaryComparison]
            window.dock_order = -1


def _current_ratios(
    params: hello_imgui.DockingParams, bottom_expanded: bool
) -> dict[str, float]:
    """Split ratios that give the layout for ``bottom_expanded`` the current section sizes, or
    none if a section is missing or not laid out yet (the first frame with a stored layout)."""
    nodes: dict[str, imgui.internal.DockNode] = {}
    for name in _SECTIONS:
        node_id = params.dock_space_id_from_name(name)
        node = imgui.internal.dock_builder_get_node(node_id) if node_id else None
        if node is None:
            return {}
        # One without panels has no size either, but stays that way.
        if not node.is_empty() and not (node.size.x and node.size.y):
            return {}
        nodes[name] = node
    root = nodes["RightSpace"]
    # The bindings type the dock nodes and windows as non-optional, but they can be None.
    while root.parent_node is not None:  # pyright: ignore[reportUnnecessaryComparison]
        root = root.parent_node
    # A split shares its parent's size minus the separator between the two parts.
    gap = imgui.get_style().docking_separator_size
    width, height = root.size.x - gap, root.size.y - gap
    right = nodes["RightSpace"].size.x
    bottom = nodes["BottomSpace"].size.y
    # The right column is above the expanded bottom section.
    column = height - bottom - gap if bottom_expanded else height
    if width - right - gap <= 0 or column <= 0 or height <= 0:
        return {}
    ratios = {
        "right": right / width,
        "device": nodes["DeviceSpace"].size.y / column,
        "left": nodes["LeftSpace"].size.x / (width - right - gap),
        "bottom": bottom / height,
    }
    return {key: min(max(value, 0.05), 0.95) for key, value in ratios.items()}


def _keep_window_sections(params: hello_imgui.DockingParams) -> None:
    """Make a layout rebuild keep each window in the section it is in now, and the selected tabs."""
    sections = {params.dock_space_id_from_name(name): name for name in _SECTIONS}
    # The main section's id is that of the whole dock space.
    root_id = params.dock_space_id_from_name("MainDockSpace")
    root = imgui.internal.dock_builder_get_node(root_id) if root_id else None
    if root is not None:
        sections[root.central_node.id_] = "MainDockSpace"
    for window in params.dockable_windows:
        imgui_window = imgui.internal.find_window_by_name(window.label)
        if imgui_window is None:  # pyright: ignore[reportUnnecessaryComparison]
            continue
        name = sections.get(imgui_window.dock_id)
        if name is not None:
            window.dock_space_name = name
        node = imgui_window.dock_node
        if (
            window.is_visible
            and node is not None  # pyright: ignore[reportUnnecessaryComparison]
            and node.selected_tab_id == imgui_window.tab_id
        ):
            window.focus_window_at_next_frame = True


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


# Stable dock id (the panel's ``name``) -> a getter for its translated title. Dockable windows are
# labelled ``"Title###name"`` so the imgui window identity (the part after ``###``) stays fixed while
# the visible title follows the UI language. This lets _refresh_dock_titles() re-translate tab titles
# live on a language change without recreating windows (see _render_language_menu).
def _dock_label_getters() -> "dict[str, Callable[[], str]]":
    from editor_gui.plugins.bus_diagram.strings import S as _bus_diagram
    from editor_gui.plugins.catalog.strings import S as _cat
    from editor_gui.plugins.cockpit.strings import S as _cockpit
    from editor_gui.plugins.health.strings import S as _health
    from editor_gui.plugins.logger.strings import S as _logger
    from editor_gui.plugins.monitor.strings import S as _monitor
    from editor_gui.plugins.project.strings import S as _proj
    from editor_gui.plugins.recover.strings import S as _recover
    from editor_gui.plugins.timeline.strings import S as _timeline

    return {
        "topology": lambda: _proj.PANEL_TOPOLOGY,
        "buildings": lambda: _proj.PANEL_BUILDINGS,
        "group_addresses": lambda: _proj.PANEL_GROUP_ADDRESSES,
        "editor": lambda: _proj.PANEL_EDITOR,
        "device": lambda: _proj.PANEL_DEVICE,
        "manufacturer": lambda: _proj.PANEL_MANUFACTURER,
        "comment": lambda: _proj.PANEL_COMMENT,
        "mass_linker": lambda: _proj.PANEL_MASS_LINKER,
        "tools": lambda: _proj.PANEL_TOOLS,
        "history": lambda: _proj.PANEL_HISTORY,
        "project_info": lambda: _proj.PANEL_PROJECT_INFO,
        "project_log": lambda: _proj.PANEL_PROJECT_LOG,
        "operations": lambda: _proj.PANEL_OPERATIONS,
        "catalog": lambda: _cat.PANEL_CATALOG,
        "bus_diagram": lambda: _bus_diagram.PANEL_BUS_DIAGRAM,
        "monitor": lambda: _monitor.PANEL_MONITOR,
        "logger": lambda: _logger.PANEL_LOGGER,
        "health": lambda: _health.PANEL_HEALTH,
        "cockpit": lambda: _cockpit.PANEL_COCKPIT,
        "timeline": lambda: _timeline.PANEL_TIMELINE,
        "recover": lambda: _recover.WINDOW_TITLE,
    }


_DOCK_LABELS: "dict[str, Callable[[], str]]" = _dock_label_getters()

# The Device tab's title while it shows an area, line, group range or group address.
_ELEMENT_TITLES: "dict[str, Callable[[], str]]" = {
    "area": lambda: PROJECT_S.PANEL_AREA,
    "line": lambda: PROJECT_S.PANEL_LINE,
    "segment": lambda: PROJECT_S.PANEL_SEGMENT,
    "backbone": lambda: PROJECT_S.PANEL_BACKBONE,
    "main_group": lambda: PROJECT_S.PANEL_MAIN_GROUP,
    "middle_group": lambda: PROJECT_S.PANEL_MIDDLE_GROUP,
    "group_range": lambda: PROJECT_S.PANEL_GROUP_RANGE,
    "group_address": lambda: PROJECT_S.PANEL_GROUP_ADDRESS,
    "function": lambda: PROJECT_S.PANEL_FUNCTION,
    "trade": lambda: PROJECT_S.PANEL_TRADE,
}

# Initial tab order per dock space, by stable panel name (order only matters within each space).
_DOCK_TAB_ORDER = [
    "buildings",
    "topology",
    "group_addresses",
    "catalog",
    "editor",
    "cockpit",
    "device",
    "manufacturer",
    "comment",
    "operations",
    "history",
    "health",
    "mass_linker",
    "tools",
    "bus_diagram",
    "recover",
    # Bottom bus/log group, then the project info and log.
    "monitor",
    "timeline",
    "logger",
    "project_info",
    "project_log",
]


def _dock_window_name(window: hello_imgui.DockableWindow) -> str:
    """The stable id embedded after ``###`` in a dockable window's label."""
    return window.label.split("###")[-1]


def _window_shown(label: str) -> bool:
    """Whether the window ``label`` was drawn in this frame and is not a tab behind another."""
    window = imgui.internal.find_window_by_name(label)
    # The bindings type it as non-optional, but it is None for a window never drawn.
    return window is not None and window.active and not window.hidden  # pyright: ignore[reportUnnecessaryComparison]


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


def _language_items() -> list[tuple[str, str]]:
    """The interface languages' ``(code, label)`` choices, alphabetical as they read: by the name in the
    current language, ignoring case and accents."""
    items: list[tuple[str, str]] = []
    for language in LANGUAGES:
        label = language.name()
        if label != language.native:
            label = S.LANGUAGE_ITEM.format(name=label, native=language.native)
        items.append((language.code, label))
    return sorted(items, key=lambda item: _alphabetical(item[1]))


def _alphabetical(text: str) -> str:
    """``text`` for sorting as it reads: without case and accents."""
    letters = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in letters if not unicodedata.combining(c))


def _product_language_items() -> list[tuple[str, str]]:
    """The preferred product languages' ``(culture, label)`` choices, alphabetical as they
    read, like the languages above them."""
    items: list[tuple[str, str]] = []
    for language in PRODUCT_LANGUAGES:
        label = language.name()
        if label != language.native:
            label = S.LANGUAGE_ITEM.format(name=label, native=language.native)
        items.append((language.culture, label))
    return sorted(items, key=lambda item: _alphabetical(item[1]))


def _title_in_front(label: str, value_x: float, *, dim: bool = True) -> None:
    """``label`` as the title of the field that follows, which starts at ``value_x``. ``dim`` greys
    the label (the default for secondary fields); pass ``dim=False`` to keep it at full contrast."""
    imgui.align_text_to_frame_padding()
    if dim:
        imgui.text_disabled(label)
    else:
        imgui.text(label)
    imgui.same_line(value_x)


def _wrap_text(text: str, width: float) -> str:
    """Hard-wrap each line to ``width`` pixels of the current font, preserving blank lines and
    indentation. The continuation lines of a numbered step ("1. …") start under its text.

    imgui's read-only multiline input keeps the text selectable/copyable but does NOT word-wrap,
    so long lines get clipped on the right. Pre-wrapping here gives readable, non-clipped text while
    staying copyable. Long tokens (Windows paths, ``P-XXXX_M-dummy``) are never split.
    """
    space = imgui.calc_text_size(" ").x or 1.0
    out: list[str] = []
    for line in text.split("\n"):
        if not line.strip():
            out.append("")
            continue
        indent = line[: len(line) - len(line.lstrip())]
        hanging = indent
        marker = re.match(r"\s*\d+\.\s+", line)
        if marker is not None:
            # Spaces as wide as the indentation and the number in front of the text.
            hanging = " " * round(imgui.calc_text_size(marker.group(0)).x / space)
        current = indent
        for word in line.split():
            candidate = f"{current} {word}" if current.strip() else current + word
            if current.strip() and imgui.calc_text_size(candidate).x > width:
                out.append(current)
                current = hanging + word
            else:
                current = candidate
        out.append(current)
    return "\n".join(out)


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
