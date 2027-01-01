import functools
import os
import sys
import time
from pathlib import Path

from imgui_bundle import hello_imgui, imgui

from editor_gui import web
from editor_gui.app._declared import Declared
from editor_gui.app.layout import (
    _DOCK_LABELS,  # pyright: ignore[reportPrivateUsage]
    _dock_window_name,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.dock_menus import render_section_menus
from editor_gui.draw_guard import protect_drawing
from editor_gui.plugins.project.ui.program_queue import operation_status
from editor_gui.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets import limited_text
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.dialog import (
    closed_from_tab,
    floating_window_border,
    follow_screen,
)
from editor_gui.widgets.dpi import px, px_vec2
from editor_gui.widgets.text_util import fit_text
from editor_gui.window_title import set_window_title
from xknxeditor.app.local_time import iso_date_text
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.connection.messages import S as _connection_strings
from xknxeditor.app.settings import SettingsProblem, take_problems
from xknxeditor.proj.db import frame_db_profiler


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


# Room at 100 % scaling above and below the status bar's text.
_STATUS_PADDING = 7.0


# The user counts as working in the app this long after the last input (seconds): work in the
# background that would slow the frames down waits for a pause (see ProjectService.ui_busy).
_BUSY_AFTER_INPUT = 1.0


@functools.cache
def _named_keys() -> tuple[imgui.Key, ...]:
    """Every key ImGui knows by name (keyboard, gamepad and mouse buttons)."""
    begin, end = int(imgui.Key.named_key_begin), int(imgui.Key.named_key_end)
    return tuple(imgui.Key(value) for value in range(begin, end))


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


def _window_shown(label: str) -> bool:
    """Whether the window ``label`` was drawn in this frame and is not a tab behind another."""
    window = imgui.internal.find_window_by_name(label)
    # The bindings type it as non-optional, but it is None for a window never drawn.
    return window is not None and window.active and not window.hidden  # pyright: ignore[reportUnnecessaryComparison]


# What the log calls the files of the problems that are not about settings.
_PROBLEM_FILES = {
    "catalog_damaged": "product catalog",
    "catalog_unusable": "product catalog",
    "no_log": "log file",
}


def _settings_problem_text(problem: SettingsProblem) -> str:
    """What the user is told about a settings file, the product catalog or the log file."""
    file = problem.path.name
    if problem.kind == "no_log":
        return S.LOG_FILE_NOT_WRITTEN.format(folder=problem.path, error=problem.detail)
    if problem.kind == "catalog_unusable":
        return S.CATALOG_UNUSABLE.format(file=file, error=problem.detail)
    if problem.kind == "catalog_damaged":
        kept = problem.kept.name if problem.kept is not None else ""
        return S.CATALOG_DAMAGED.format(file=file, kept=kept)
    if problem.kind == "not_saved":
        return S.SETTINGS_NOT_SAVED.format(folder=problem.path.parent)
    if problem.kind == "protection":
        return S.SETTINGS_PROTECTION_LOST
    if problem.kind == "unreadable":
        return S.SETTINGS_FILE_UNREADABLE.format(file=file)
    text = S.SETTINGS_FILE_DAMAGED.format(file=file)
    if problem.kept is not None:
        text += " " + S.SETTINGS_FILE_KEPT.format(file=problem.kept.name)
    return text


class FrameMixin(Declared):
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
            devices, gas = self._project_counts()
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

        if self._mcp.is_running:
            self._status_part(S.STATUS_MCP_RUNNING, status_color("success"))
        for integration in self._integrations:
            integration.render_status(self._status_part)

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

    def _project_counts(self) -> tuple[int, int]:
        """How many devices and group addresses the project has; after an edit once it is the
        status bar's turn (see ``LateViews``)."""
        project = self._project_service
        at, counts = self._counts
        now = (project.generation, project.revision)
        if at != now and (
            at is None or at[0] != now[0] or self._late_views.turn("status bar")
        ):
            # Both reads in one hold of the project: no task starts between them.
            with project.reading() as real:
                counts = len(project.devices), len(project.group_addresses)
                if real:
                    self._counts = now, counts
        return counts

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
                + imgui.calc_text_size(S.STATUS_ENABLE_IDLING).x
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
            _, idling.enable_idling = checkbox(
                S.STATUS_ENABLE_IDLING, idling.enable_idling
            )
            imgui.same_line()
        imgui.text_disabled(fps)

    def begin_frame(self) -> None:
        """Start the services before drawing, releasing parameters unused in the last frame."""
        self._frame_work.begin()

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

    def render_overlays(self) -> None:
        if web.active_hub is not None:
            self._update_web_layout()
        self._keep_section_shares()
        self._handle_editor_requests()
        self._drop_unchanged_untitled()
        self._settle_tab_order()
        self._frame_work.project()
        self._restore_hidden_tabs()
        self._sync_device_section()
        self._sync_project_log()
        self._keep_selected_tab()
        self._frame_work.connection()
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
        # "Compare with…" from a device's context menu: the Tools panel; F2 on an element in a
        # tree: the Device tab (its name takes the keyboard); "Add → Devices…" in the Topology
        # tree: the catalog; "Show in Bus Diagram": the Bus Diagram; a room or function of the
        # command palette: the Buildings; "Show in Group Addresses" and other links to a group
        # address: the Group Addresses; an entry of Project Diff: the tree its element is in. Each
        # shown again when it was closed, in front of the other tabs of its dock.
        asked = {
            "tools": self._project_plugin.take_focus_tools(),
            "device": self._project_plugin.take_focus_device(),
            "catalog": self._project_plugin.take_focus_catalog(),
            "bus_diagram": self._project_service.take_focus_bus_diagram(),
            "topology": self._project_service.take_focus_topology(),
            "buildings": self._project_service.take_focus_buildings(),
            "logger": self._logger_plugin.take_focus_request(),
            "group_addresses": self._project_service.take_focus_group_addresses(),
        }
        if any(asked.values()):
            for (
                window
            ) in hello_imgui.get_runner_params().docking_params.dockable_windows:
                if asked.get(_dock_window_name(window)):
                    window.is_visible = True
                    window.focus_window_at_next_frame = True
        # The tree F2 was pressed in, once the name is edited: behind the Device tab when both are
        # in the same place.
        tree = self._project_plugin.take_focus_tree()
        if tree and not _window_shown(tree):
            hello_imgui.get_runner_params().docking_params.focus_dockable_window(tree)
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
        self._frame_work.monitor()
        self._render_progress_modal()
        self._render_import_password_modal()
        self._render_open_password_modal()
        self._render_copy_conflict_modal()
        self._render_newer_project_modal()
        self._render_vd_password_modal()
        self._render_running_editors_modal()
        self._render_exit_notes_modal()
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
        self._render_projectstore_left_out_modal()
        self._render_projectstore_keys_modal()
        self._render_projectstore_confirm_modal()
        self._render_url_prompt_modal()
        self._render_new_project_modal()
        self._render_myknx_sign_modal()
        self._render_about_modal()
        self._render_update_check_modal()
        self._render_update_modal()
        self._render_import_failure_modal()
        self._render_import_notes_modal()
        self._render_export_summary_modal()
        self._render_export_failure_modal()
        self._render_ets_result_modal()
        self._render_signing_warning_modal()
        self._render_compact_modal()
        self._render_compact_result_modal()
        self._render_knxprod_result_modal()
        self._keyring_plugin.render_window()
        self._frame_work.backups()
        self._backups_plugin.render_window()
        for integration in self._integrations:
            integration.render_window()
        # The Signing Key dialog asked for from Settings or the command palette.
        if self._signing_plugin.take_open_request():
            imgui.open_popup(S.SIGNING_KEY_TITLE)
        self._render_signing_key_modal()
        self._connection_plugin.render_window()
        self._render_welcome()
        self._frame_work.operations()
        self._keep_awake.hold(self._operations_pending())
        if self._project_plugin.take_operations_focus():
            hello_imgui.get_runner_params().docking_params.focus_dockable_window(
                f"{_DOCK_LABELS['operations']()}###operations"
            )
        self._render_command_palette()
        self._render_file_dialog_error_modal()
        self.render_exit_modal()
        self._render_toasts()
        self._finish_open_edits()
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
        click closes it) and in the log. Called from panels via PluginAPI."""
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
        # In the browser UI they wait until somebody sees them.
        seen = web.active_hub is None or web.active_hub.connected
        # The protection of the bus first: of many toasts, the oldest warnings show first.
        problems = take_problems() if seen else []
        problems.sort(key=lambda problem: problem.kind != "protection")
        for problem in problems:
            text = _settings_problem_text(problem)
            if problem.kind == "catalog_damaged" and self._catalog_service.filling:
                text += " " + S.CATALOG_BEING_FILLED
            self._log.warning(
                _PROBLEM_FILES.get(problem.kind, "settings file"),
                problem=problem.kind,
                path=str(problem.path),
                told=text,
                **({"kept": str(problem.kept)} if problem.kept else {}),
                **({"error": problem.detail} if problem.detail else {}),
            )
            self._toasts.add(text, "warning", 30.0)
        if seen and (filled := self._catalog_service.take_filled()) is not None:
            self._log.info(
                "product catalog filled from the stored product files",
                taken=filled.taken,
                failed=filled.failed,
                told=S.CATALOG_NOT_FILLED(filled.failed) if filled.failed else None,
            )
            if filled.taken:
                self._toasts.add(S.CATALOG_FILLED(filled.taken), "success", 15.0)
            if filled.failed:
                self._toasts.add(S.CATALOG_NOT_FILLED(filled.failed), "warning", 30.0)
        for level, text in self._project_service.take_notices():
            self._toasts.add(text, level, 15.0)
        for text in limited_text.take_notices():
            self._toasts.add(text, "warning", 8.0)
        self._toasts.add_records(self._log_service.take_new())
        self._toasts.render()

    def protect_drawing(self, runner_params: hello_imgui.RunnerParams) -> None:
        """Go on after an error in a panel, a menu or an overlay, and show it as a toast."""
        protect_drawing(runner_params, self._render_toasts, self._show_not_saved)

    def _render_welcome(self) -> None:
        """A centered welcome card shown while no project is open: New / Open / Recent."""
        if self._project_service.is_open:
            self._welcome_dismissed = False  # show again next time there's no project
            return
        if self._welcome_dismissed or self._progress_running:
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
