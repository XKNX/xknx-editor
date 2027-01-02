"""Browser UI: run the editor without a window and draw it in a browser (``--web``).

The app runs unchanged on hello_imgui's Null platform and renderer. After each frame its draw data
(vertices, indices, draw commands) and texture updates go to the browser, which draws them with
WebGL 2; the browser's mouse, keyboard, text and clipboard come back as ImGui input. Only frames
that changed are sent, so an idle UI costs next to nothing. This module stays light: the server
part is imported only when the web mode starts.

Options:

- ``--web[=[host:]port]``: serve the browser UI (default ``127.0.0.1:8080``, this computer only).
  Without a port, a free one is taken when 8080 is in use or not allowed (8081, 8082, ...); a port
  given that cannot be used is reported and the app does not start, nor does it with a port that
  is none (0 takes any free one) or an address this computer does not have.
- ``--web-cert=FILE``, ``--web-key=FILE``: HTTPS.
- ``--web-files=DIR``: the folder the browser's files go to (default: ``files`` in the app's data
  folder).
- ``--web-password-file=FILE`` or ``XKNX_WEB_PASSWORD``: browsers sign in with this password. A
  file without one in its first line ends the start. A server reachable in the network should have
  it, or ``--web-trust-proxy`` when a proxy in front signs users in itself (e.g. Home Assistant
  Ingress). Without either it starts with a warning.
- ``--web-proxy-ip=IP[,IP...]``: answer only connections whose peer is one of these addresses (the
  proxy in front). The Home Assistant add-on sets it to the Ingress address (``172.30.32.2``) so no
  other add-on on the host can reach the editor directly, bypassing the login. Wrong passwords
  then count for the browser's address the proxy adds last to ``X-Forwarded-For``, and in a larger
  number for all browsers behind the proxy together. The proxy has to set or extend that header
  itself, not just pass on the browser's. Without this option the header is not used, and all
  browsers behind a proxy count as one.
- ``--web-idle=MINUTES``: after that long without input from the controlling browser, a browser
  that connects gets control (default 10). Anything but a number ends the start.
- ``--web-no-browser``: served on this computer only, the default browser opens the page once the
  server listens; this option keeps it closed (an autostart, a service).
- ``--web-no-tray``: on a desktop, a tray icon shows that the editor runs (with Open in Browser and
  Stop XKNX Editor); this option leaves it out.

Ctrl+C in the terminal it was started from (and SIGTERM, e.g. from ``docker stop``) ends the app
like File > Exit."""

from __future__ import annotations

import atexit
import contextlib
import logging
import math
import os
import signal
import socket
import struct
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn, cast

from editor_gui.web.wake import wake_frame as wake_frame
from xknxeditor.app.ports import PortInUseError, PortNotAllowedError, bind_port

if TYPE_CHECKING:
    from imgui_bundle import hello_imgui, imgui

    from editor_gui.web.program_socket import SocketFactory
    from editor_gui.web.server import WebHub
    from editor_gui.web.tray import Tray

logger = logging.getLogger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
# Ports tried after the default one when it is in use, before one the system picks.
_MORE_PORTS = 19
_HIGHEST_PORT = 65535
# Seconds after the last browser input during which the app renders at full rate.
_ACTIVE_SECONDS = 1.5
# The full rate: the Null backend has no frame cap of its own (no vsync), so the web mode paces it.
_ACTIVE_FPS = 60.0
# Without a browser connected nobody sees the frames: one now and then for the work done per
# frame; input, a browser connecting and work handed to the main thread draw one at once.
_UNSEEN_SECONDS = 2.0
# Idle frames that come out the same for this long (nothing changes on its own: no animation,
# no progress, no caret) are drawn this often only; input, work handed to the main thread and
# the first telegram after a silence still draw one at once. A server like a Raspberry Pi
# otherwise draws the same picture several times a second.
SETTLE_SECONDS = 2.0
_SETTLED_SECONDS = 1.0
# Drawing one frame moves ImGui's clock on by this many seconds at most. ImGui takes one press or
# release of a button per frame, so the two presses of a double click are up to four frames apart
# on a slow server (a double tap with a finger). They have to stay below the 0.3 seconds ImGui
# allows between them.
_LONGEST_FRAME_SECONDS = 0.07
_TRACE = os.environ.get("XKNX_WEB_TRACE") == "1"

active_hub: WebHub | None = None
# The browser UI's address, once it is served.
page_url = ""

# The areas drawn this frame whose view zooms itself (see pinch_area).
_pinch_areas: list[tuple[float, float, float, float]] = []


def pinch_area(low: imgui.ImVec2, high: imgui.ImVec2) -> None:
    """In the web mode: two fingers on this area of the current frame (a view with its own zoom,
    by Ctrl+wheel) zoom that view instead of the app."""
    if active_hub is not None:
        _pinch_areas.append((low.x, low.y, high.x - low.x, high.y - low.y))


# Whether the controlling browser was last used with a finger.
_touch = [False]


def touch_used() -> bool:
    """In the web mode: whether the app is used with a finger (handles to drag can be larger)."""
    return _touch[0]


@dataclass(frozen=True)
class WebOptions:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    certfile: str | None = None
    keyfile: str | None = None
    files: str | None = None
    password_file: str | None = None
    trust_proxy: bool = False
    idle_minutes: float = 10.0
    open_browser: bool = True
    proxy_ips: tuple[str, ...] = ()
    # Whether the port was given (``--web=[host:]port``); otherwise another free one may be taken.
    port_given: bool = False
    # A tray icon on a desktop (``--web-no-tray`` leaves it out).
    tray: bool = True

    @property
    def local(self) -> bool:
        """Served on this computer only."""
        return self.host in ("127.0.0.1", "localhost", "::1")

    def local_only(self, password: str | None) -> bool:
        """Whether only requests to this computer's own name are answered (against DNS
        rebinding): served on this computer, without a password or a proxy that signs users in.
        A network address given explicitly is answered under any name."""
        return self.local and password is None and not self.trust_proxy

    def password(self) -> str | None:
        """The sign-in password: the file's first line (a byte order mark, as Windows programs
        write, left out), else ``XKNX_WEB_PASSWORD``. Raises ``ValueError`` when the file has none
        or cannot be read."""
        if self.password_file is not None:
            if not self.password_file:
                raise ValueError(
                    "--web-password-file names no file, write --web-password-file=FILE"
                )
            try:
                text = Path(self.password_file).read_text(encoding="utf-8-sig")
            except OSError as exc:
                raise ValueError(
                    f"{self.password_file} cannot be read: {exc.strerror or exc}"
                ) from exc
            lines = text.splitlines()
            if not lines or not lines[0].strip():
                raise ValueError(
                    f"the first line of {self.password_file} holds no password"
                )
            return lines[0]
        return os.environ.get("XKNX_WEB_PASSWORD") or None


def _port(text: str) -> int:
    """The port in ``text``. Raises ``ValueError`` when it is none."""
    if not (text.isascii() and text.isdigit()) or int(text) > _HIGHEST_PORT:
        raise ValueError(
            f"--web needs a port from 1 to {_HIGHEST_PORT} (or 0 for any free one), write "
            "--web[=[host:]port]"
        )
    return int(text)


def _idle_minutes(text: str) -> float:
    """The minutes in ``text``. Raises ``ValueError`` when it is no number."""
    try:
        minutes = float(text)
    except ValueError:
        minutes = math.nan
    if math.isnan(minutes):
        raise ValueError(
            "--web-idle needs a number of minutes, write --web-idle=MINUTES"
        )
    return minutes


def web_options(argv: list[str]) -> WebOptions | None:
    """The web mode's options from the command line, None without ``--web``. A port or an idle time
    that cannot be read ends the start: with the default instead, the editor would be reachable
    somewhere else than told."""
    enabled = False
    host, port = DEFAULT_HOST, DEFAULT_PORT
    port_given = False
    idle_minutes = 10.0
    wrong = ""
    values: dict[str, str] = {}
    for arg in argv[1:]:
        if arg == "--web":
            enabled = True
        elif arg.startswith("--web="):
            enabled = True
            given_host, _, given_port = arg.split("=", 1)[1].rpartition(":")
            host = given_host or DEFAULT_HOST
            try:
                port = _port(given_port) if given_port else DEFAULT_PORT
            except ValueError as exc:
                wrong = wrong or str(exc)
            port_given = bool(given_port)
        elif arg in ("--web-trust-proxy", "--web-no-browser", "--web-no-tray"):
            values[arg] = "1"
        elif arg == "--web-password-file":
            # The file after a space instead of "=" is not taken, which must not go unnoticed.
            values[arg] = ""
        elif arg.startswith(
            (
                "--web-cert=",
                "--web-key=",
                "--web-files=",
                "--web-password-file=",
                "--web-idle=",
                "--web-proxy-ip=",
            )
        ):
            name, _, value = arg.partition("=")
            values[name] = value
    if not enabled:
        return None
    if idle := values.get("--web-idle"):
        try:
            idle_minutes = _idle_minutes(idle)
        except ValueError as exc:
            wrong = wrong or str(exc)
    proxy = values.get("--web-proxy-ip") or ""
    options = WebOptions(
        host,
        port,
        values.get("--web-cert") or None,
        values.get("--web-key") or None,
        values.get("--web-files") or None,
        values.get("--web-password-file"),
        "--web-trust-proxy" in values,
        idle_minutes,
        "--web-no-browser" not in values,
        tuple(ip.strip() for ip in proxy.split(",") if ip.strip()),
        port_given,
        "--web-no-tray" not in values,
    )
    if wrong:
        _refuse_start(options, wrong)
    return options


def _tell(level: int, text: str) -> None:
    """Tell something about the start in the terminal and in the log."""
    print(f"XKNX Editor web UI: {text}", file=sys.stderr, flush=True)
    logger.log(level, "web UI: %s", text)


def _show_box(options: WebOptions, text: str) -> None:
    """Show why the start ends in a message box, for those who started from the desktop (a
    shortcut) and see no terminal."""
    desktop = sys.platform in ("win32", "darwin") or bool(
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    )
    if options.open_browser and desktop:
        from imgui_bundle import portable_file_dialogs as pfd

        from editor_gui.strings import S

        pfd.message(S.APP_TITLE, text, pfd.choice.ok, pfd.icon.error).result()


def _refuse_start(options: WebOptions, reason: str) -> NoReturn:
    text = f"{reason}. The editor does not start."
    _tell(logging.ERROR, text)
    _show_box(options, text)
    raise SystemExit(2)


def sign_in_password(options: WebOptions) -> str | None:
    """The password browsers sign in with, None without one. A password that was meant to be set
    but is empty ends the start: nobody would notice that there is no sign-in."""
    try:
        password = options.password()
    except ValueError as exc:
        _refuse_start(options, str(exc))
    if options.local or password is not None or options.trust_proxy:
        return password
    if "XKNX_WEB_PASSWORD" in os.environ:
        _refuse_start(options, "XKNX_WEB_PASSWORD is set but empty")
    # Allowed (it may be protected otherwise, e.g. by the network), but not unnoticed.
    _tell(
        logging.WARNING,
        f"{options.host} is reachable from the network without a password: anyone reaching it can "
        "use the editor. A password: XKNX_WEB_PASSWORD or --web-password-file=FILE.",
    )
    return None


def server_socket(options: WebOptions) -> socket.socket:
    """The listening socket of the server: the port given, or without one the default port
    and when that cannot be used the next free one (then one the system picks). Raises as
    :func:`~xknxeditor.app.ports.bind_port` does; a wrong address is wrong with every port."""
    try:
        return bind_port(options.host, options.port)
    except (PortInUseError, PortNotAllowedError):
        if options.port_given:
            raise
        for port in (*range(options.port + 1, options.port + _MORE_PORTS + 1), 0):
            with contextlib.suppress(PortInUseError, PortNotAllowedError):
                return bind_port(options.host, port)
        raise


def _cannot_listen(options: WebOptions, exc: OSError) -> NoReturn:
    """Tell why the server cannot listen (the terminal, and a message box when started from the
    desktop), and end."""
    from editor_gui.server_errors import bind_error_text
    from editor_gui.strings import S

    if isinstance(exc, PortInUseError):
        example = f"{options.host}:{options.port + 1}"
        text = S.WEB_PORT_IN_USE.format(port=options.port, example=example)
    else:
        text = S.WEB_START_FAILED.format(error=bind_error_text(exc))
    print(f"XKNX Editor web UI: {text}", file=sys.stderr, flush=True)
    logger.error("web UI cannot listen on %s:%d: %s", options.host, options.port, exc)
    _show_box(options, text)
    raise SystemExit(2)


def tell_open_proxy(options: WebOptions, password: str | None) -> None:
    """Tell that the sign-in of the proxy in front does not cover those who reach the editor
    without it: in the network, trusting a proxy but not saying which one."""
    if (
        options.local
        or not options.trust_proxy
        or options.proxy_ips
        or password is not None
    ):
        return
    text = (
        f"{options.host} is reachable from the network without the proxy in front: anyone "
        "reaching it directly can use the editor. Answer only the proxy: --web-proxy-ip=IP."
    )
    print(f"XKNX Editor web UI: {text}", file=sys.stderr, flush=True)
    logger.warning("web UI: %s", text)


def windowless(runner_params: hello_imgui.RunnerParams) -> None:
    """Run without a window or a renderer (the browser draws), and with the input as the browser
    sends it."""
    from imgui_bundle import hello_imgui, imgui_touch

    runner_params.platform_backend_type = hello_imgui.PlatformBackendType.null
    runner_params.renderer_backend_type = hello_imgui.RendererBackendType.null
    # A finger reaches the app already turned into mouse input by TouchGestures (web.touch):
    # Hello ImGui's own touch gestures would take that for the finger and act on it again.
    touch = runner_params.touch_config
    touch.scroll_mode = imgui_touch.ScrollMode_.disabled
    touch.long_press_is_right_click = False
    touch.thin_scrollbars = False
    touch.pinch_scales_font = False


def frame_period(
    *,
    active: bool,
    connected: bool,
    fps: float,
    idle_fps: float,
    unchanged: float = 0.0,
) -> float:
    """Seconds from one frame to the next in the browser view at most: at the full rate while
    the user acts, at ``fps`` (the app's idle rate, or its rate while a task shows its progress)
    while a browser is connected or a task runs faster than ``idle_fps``, and
    ``_UNSEEN_SECONDS`` while nobody sees them. At the idle rate, once the frames came out the same for ``unchanged``
    seconds of at least ``SETTLE_SECONDS``, ``_SETTLED_SECONDS``. Input, work for the main
    thread and, with a browser connected, the first telegram after a silence start a frame
    earlier."""
    if active:
        return 1.0 / _ACTIVE_FPS
    if not connected and fps <= idle_fps:
        return _UNSEEN_SECONDS
    if fps <= idle_fps and unchanged >= SETTLE_SECONDS:
        return max(_SETTLED_SECONDS, 1.0 / fps)
    return 1.0 / fps


def enable_web_mode(
    runner_params: hello_imgui.RunnerParams,
    options: WebOptions,
    program_sockets: tuple[SocketFactory, ...] = (),
) -> WebHub:
    """Switch ``runner_params`` to the windowless web mode and start the server."""
    global active_hub, page_url
    from imgui_bundle import hello_imgui, imgui

    from editor_gui.imgui_context import current_context
    from editor_gui.web.frames import Frame, encode_frame
    from editor_gui.web.server import WebHub
    from editor_gui.web.touch import ImGuiTouchUi, TouchGestures, TouchLook
    from editor_gui.widgets import dialog
    from xknxeditor.app.settings import config_dir

    password = sign_in_password(options)
    files = Path(options.files) if options.files else config_dir() / "files"
    tell_open_proxy(options, password)
    hub = WebHub(
        files,
        password=password,
        local_only=options.local_only(password),
        # When given, answer only the proxy in front (e.g. Home Assistant Ingress), nobody else.
        proxy_ips=frozenset(options.proxy_ips) or None,
        idle_seconds=options.idle_minutes * 60.0,
        program_sockets=program_sockets,
    )
    active_hub = hub
    # The web file dialogs are the app's own: nested in the topmost open dialog, else after the
    # app's windows.
    exit_question = dialog.nested_content

    def nested_content() -> None:
        hub.host.draw()
        if exit_question is not None:
            exit_question()

    dialog.nested_content = nested_content
    windowless(runner_params)

    callbacks = runner_params.callbacks
    post_init = callbacks.post_init or _nothing
    pre_new_frame = callbacks.pre_new_frame or _nothing
    after_swap = callbacks.after_swap or _nothing
    after_windows = callbacks.post_render_dockable_windows or _nothing
    before_render = callbacks.before_imgui_render or _nothing
    last_frame: list[Frame | None] = [None]
    # When the frames sent last changed (see frame_period's ``unchanged``).
    changed_at = [time.monotonic()]
    clients_seen = [False]
    frame_start = [0.0]
    # Set up in web_post_init, once ImGui runs.
    gestures: list[TouchGestures] = []
    # The tray icon, once the server listens (none without a desktop or a tray).
    trays: list[Tray] = []
    touch_look = TouchLook()
    touch = _touch
    text_input = [False]
    caret_shown: list[tuple[int, int, int] | None] = [None]
    numeric_shown = [False]
    selection_shown = [""]

    def web_post_init() -> None:
        io = imgui.get_io()
        # This backend uploads ImGui's textures itself (the browser holds them).
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        # Shortcuts follow the browser's platform (the client sends Cmd as Ctrl on a Mac), not
        # the server's.
        io.config_mac_osx_behaviors = False
        # A steady text cursor: each blink would send the whole window around a text field again.
        io.config_input_text_cursor_blink = False
        # Imgui's checks of how it is used log and recover instead of ending the app.
        io.config_error_recovery = True
        io.config_error_recovery_enable_assert = False
        io.config_error_recovery_enable_debug_log = True
        io.config_error_recovery_enable_tooltip = False
        platform_io = imgui.get_platform_io()
        platform_io.platform_set_clipboard_text_fn = lambda _ctx, text: (
            hub.publish_clipboard(text)
        )
        platform_io.platform_get_clipboard_text_fn = lambda _ctx: hub.clipboard
        gestures.append(TouchGestures(ImGuiTouchUi(io)))
        post_init()

    # The web mode paces the frames itself: hello_imgui's idling sleeps a fixed time, while browser
    # input has to wake the app at once. Active: up to _ACTIVE_FPS; idle: the app's idle rate, or
    # earlier when input arrives (see frame_period).
    idle_fps = runner_params.fps_idling.fps_idle or 6.0
    runner_params.fps_idling.enable_idling = False

    def web_pre_new_frame() -> None:
        now = time.monotonic()
        # A swipe's content moving on is drawn at the full rate too.
        active = now - hub.last_input <= _ACTIVE_SECONDS or (
            bool(gestures) and gestures[0].active
        )
        # Read each frame: the app raises its idle rate while a task shows its progress.
        fps = hello_imgui.get_runner_params().fps_idling.fps_idle or idle_fps
        period = frame_period(
            active=active,
            connected=hub.connected,
            fps=fps,
            idle_fps=idle_fps,
            unchanged=now - changed_at[0],
        )
        wait = period - (now - frame_start[0])
        tray = trays[0] if trays else None
        if tray is not None:
            tray.pump()
        if wait > 0:
            if active:
                time.sleep(wait)
            elif tray.wait(hub.wake, wait) if tray is not None else hub.wake.wait(wait):
                time.sleep(0.002)  # let the rest of a burst of input arrive
        hub.wake.clear()
        # hello_imgui's own idling would add its fixed sleep on top (its menu toggle included).
        hello_imgui.get_runner_params().fps_idling.enable_idling = False
        drawing = min(now - frame_start[0], _LONGEST_FRAME_SECONDS)
        frame_start[0] = time.monotonic()
        io = imgui.get_io()
        waited = frame_start[0] - now
        if hub.last_input > now:
            # Not the pause before this input: ImGui would scroll by a key that much further.
            waited = min(waited, 1.0 / _ACTIVE_FPS)
        # The Null backend leaves this at 1/60 s: ImGui's clock would count frames, not time.
        # ImGui needs it above 0.
        io.delta_time = max(drawing + waited, 0.001)
        if hub.size is not None:
            io.display_size = imgui.ImVec2(*hub.size)
        io.display_framebuffer_scale = imgui.ImVec2(hub.scale, hub.scale)
        hub.show_later()
        events = hub.take_input()
        for i, event in enumerate(events):
            if _TRACE:
                print(f"{time.monotonic():.3f} apply {event}", flush=True)
            kind = event.get("t")
            if kind == "upload":
                hub.upload_event(event)
            elif kind == "blocked":
                hub.blocked(event)
            elif kind == "pinch-wheel":
                # Two fingers on a view with its own zoom: Ctrl+wheel there.
                touch[0] = True
                io.add_mouse_source_event(imgui.MouseSource.touch_screen)
                if event.get("end"):
                    io.add_mouse_pos_event(-3.4e38, -3.4e38)
                else:
                    io.add_mouse_pos_event(float(event["x"]), float(event["y"]))
                    io.add_key_event(imgui.Key.reserved_for_mod_ctrl, True)
                    io.add_mouse_wheel_event(0.0, float(event.get("steps", 0)))
                    io.add_key_event(imgui.Key.reserved_for_mod_ctrl, False)
            elif kind == "touch" and gestures:
                if gestures[0].needs_frame(event):
                    hub.put_back(events[i:])
                    break
                touch[0] = True
                gestures[0].handle(event, float(event.get("ms", 0.0)) / 1000.0)
            else:
                if kind in ("move", "button", "wheel") and touch[0]:
                    touch[0] = False
                    io.add_mouse_source_event(imgui.MouseSource.mouse)
                if kind == "focus" and not event.get("f") and gestures:
                    # The page went out of use or its connection broke: a finger that was down
                    # is not told to have lifted.
                    gestures[0].cancel()
                _apply(io, event)
        if gestures:
            gestures[0].step(time.monotonic())
        touch_look.apply(touch[0])
        # With a finger, a swipe on a tab bar would easily tear a panel out of its section:
        # tabs only change their order then.
        docking = hello_imgui.get_runner_params().docking_params
        no_undocking = int(imgui.DockNodeFlags_.no_undocking)
        flags = docking.main_dock_space_node_flags
        flags = flags | no_undocking if touch[0] else flags & ~no_undocking
        if flags != docking.main_dock_space_node_flags:
            docking.main_dock_space_node_flags = flags
        pre_new_frame()

    def web_after_windows() -> None:
        after_windows()
        hub.host.draw()

    def web_before_render() -> None:
        before_render()
        # The grey behind a dialog at once: imgui fades it in over a few frames, which the
        # browser only gets as often as frames change, so the fade looked slow there.
        # None without one (the stub leaves that out).
        modal = cast(
            "imgui.internal.Window | None",
            imgui.internal.get_top_most_and_visible_popup_modal(),
        )
        current_context().dim_bg_ratio = 0.0 if modal is None else 1.0
        areas = [list(a) for a in _pinch_areas]
        _pinch_areas.clear()
        if areas != hub.pinch_areas:
            hub.set_pinch_areas(areas)
        # The page shows a touch screen's keyboard only while a text field takes typing, and
        # keeps the line typed in visible above that keyboard.
        wanted = imgui.get_io().want_text_input
        ime = current_context().platform_ime_data
        caret = (
            (
                round(ime.input_pos.x),
                round(ime.input_pos.y),
                round(ime.input_line_height),
            )
            if wanted and ime.want_visible
            else None
        )
        # A field for numbers gets a touch screen's number keyboard.
        state = current_context().input_text_state
        # The selected text (not of a password) is with the page before Ctrl+C or Ctrl+X: some
        # browsers (Safari) let a page copy only in the key press itself.
        selected = ""
        if (
            wanted
            and state.has_selection()
            and not state.flags & imgui.InputTextFlags_.password
        ):
            start, end = sorted(
                (state.get_selection_start(), state.get_selection_end())
            )
            selected = (
                state.get_text().encode("utf-8")[start:end].decode("utf-8", "replace")
            )
        if wanted and not selected:
            from editor_gui.widgets.rich_text_edit import active_selection

            selected = active_selection()
        if not selected:
            # Text selected where none is typed (the help of the parameters).
            from editor_gui.widgets import text_selection

            selected = text_selection.active_selection()
        if selected != selection_shown[0]:
            selection_shown[0] = selected
            hub.set_selection(selected)
        numeric = wanted and bool(
            state.flags
            & (
                imgui.InputTextFlags_.chars_decimal
                | imgui.InputTextFlags_.chars_scientific
            )
        )
        if (
            wanted != text_input[0]
            or caret != caret_shown[0]
            or numeric != numeric_shown[0]
        ):
            text_input[0] = wanted
            caret_shown[0] = caret
            numeric_shown[0] = numeric
            hub.set_text_input(wanted, caret, numeric=numeric)

    def web_after_swap() -> None:
        after_swap()
        theme = _theme()
        if theme != hub.theme:
            hub.set_theme(theme)
        ordered = hub.textures.process(imgui.get_platform_io().textures)
        connected = hub.connected
        frame: Frame | None = None
        # None before the first frame was rendered.
        draw_data = cast("imgui.ImDrawData | None", imgui.get_draw_data())
        if connected and draw_data is not None and draw_data.valid:
            encoded = encode_frame(draw_data, int(imgui.get_mouse_cursor()), hub.scale)
            # A browser that just connected needs the current frame even when nothing changed.
            if not encoded.same_as(last_frame[0]) or not clients_seen[0]:
                last_frame[0] = frame = encoded
                changed_at[0] = time.monotonic()
                if _TRACE:
                    print(f"{time.monotonic():.3f} frame", flush=True)
        clients_seen[0] = connected
        hub.publish(ordered, frame)

    callbacks.post_init = web_post_init
    callbacks.pre_new_frame = web_pre_new_frame
    callbacks.after_swap = web_after_swap
    callbacks.post_render_dockable_windows = web_after_windows
    callbacks.before_imgui_render = web_before_render

    try:
        sock = server_socket(options)
    except OSError as exc:
        _cannot_listen(options, exc)
    port = sock.getsockname()[1]
    hub.start(sock, certfile=options.certfile, keyfile=options.keyfile)
    scheme = "https" if options.certfile else "http"
    if options.local:
        shown = "localhost"
    elif options.host in ("0.0.0.0", "::", ""):
        shown = socket.gethostname()  # every address of this computer: name it
    else:
        shown = options.host
    url = page_url = f"{scheme}://{shown}:{port}/"
    print(f"XKNX Editor web UI: {url}", flush=True)
    logger.info("web UI listening on %s:%d, files in %s", options.host, port, files)

    hub.show_page = lambda: webbrowser.open(url)

    def request_exit(how: str) -> None:
        # The next frame (an idle one is woken) asks like File > Exit, or ends what runs and then
        # the app. A signal the app has not taken by the next one ends it without.
        if how == hub.exit_request == "now":
            hello_imgui.get_runner_params().app_shall_exit = True
        hub.exit_request = how
        hub.wake.set()

    def stop(_signum: int, _frame: object) -> None:
        # From a terminal, a container or the program that started the editor: maybe nobody sees
        # a question.
        request_exit("now")

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):  # SIGBREAK: Ctrl+Break on Windows
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        # The packaged app attached itself to the terminal: no signal reaches it any more.
        from editor_gui.web.windows_console import on_console_stop

        on_console_stop(lambda: request_exit("now"))
    if options.tray:
        trays.extend(_start_tray(url, lambda: request_exit("ask")))
    if options.local and options.open_browser:
        threading.Thread(
            target=_open_when_listening,
            args=(port, url),
            name="web-ui-browser",
            daemon=True,
        ).start()
    return hub


def _start_tray(url: str, stop: Callable[[], None]) -> list[Tray]:
    """The tray icon for the editor serving ``url`` (none without a desktop or a tray); removed
    when the app ends."""
    from editor_gui.strings import S
    from editor_gui.web.tray import TrayMenu, start_tray

    tray = start_tray(
        TrayMenu(
            f"{S.APP_TITLE} - {url}",
            S.TRAY_OPEN_IN_BROWSER,
            S.TRAY_STOP,
            lambda: webbrowser.open(url),
            stop,
        )
    )
    if tray is None:
        return []
    atexit.register(tray.close)
    return [tray]


def _open_when_listening(port: int, url: str, timeout: float = 15.0) -> None:
    """Open ``url`` in the default browser once the server accepts connections."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.2)
    else:
        return
    try:
        webbrowser.open(url)
    except Exception:  # no browser here: the address is printed and logged
        logger.info("no browser opened for %s", url)


def _nothing() -> None:
    pass


def _css(colour: imgui.ImVec4) -> str:
    return "#{:02x}{:02x}{:02x}".format(
        *(round(max(0.0, min(1.0, c)) * 255) for c in (colour.x, colour.y, colour.z))
    )


def _theme() -> dict[str, Any]:
    """The app's colours and font size, for the page's own elements."""
    from imgui_bundle import imgui

    style = imgui.get_style()
    col = imgui.Col_
    return {
        "bg": _css(style.color_(col.window_bg)),
        "panel": _css(style.color_(col.popup_bg)),
        "text": _css(style.color_(col.text)),
        "muted": _css(style.color_(col.text_disabled)),
        "frame": _css(style.color_(col.frame_bg)),
        "border": _css(style.color_(col.border)),
        "button": _css(style.color_(col.button)),
        "button_hovered": _css(style.color_(col.button_hovered)),
        "font_px": round(style.font_size_base),
    }


def _apply(io: imgui.IO, event: dict[str, Any]) -> None:
    """Feed one browser input event to ImGui."""
    from imgui_bundle import imgui

    from editor_gui.web.keys import imgui_key

    kind = event.get("t")
    if kind == "mods":
        # imgui-bundle 1.93 only updates io.key_ctrl/shift/alt/super from the
        # ``reserved_for_mod_*`` key slots; feeding the plain ``mod_*`` aliases via
        # add_key_event no longer sets the modifier state (browser Ctrl/Cmd combos).
        io.add_key_event(imgui.Key.reserved_for_mod_ctrl, bool(event.get("c")))
        io.add_key_event(imgui.Key.reserved_for_mod_shift, bool(event.get("s")))
        io.add_key_event(imgui.Key.reserved_for_mod_alt, bool(event.get("a")))
        io.add_key_event(imgui.Key.reserved_for_mod_super, bool(event.get("m")))
    elif kind == "move":
        io.add_mouse_pos_event(float(event["x"]), float(event["y"]))
    elif kind == "button":
        io.add_mouse_button_event(int(event["b"]), bool(event["d"]))
    elif kind == "wheel":
        io.add_mouse_wheel_event(float(event["x"]), float(event["y"]))
    elif kind == "leave":
        io.add_mouse_pos_event(-3.4e38, -3.4e38)
    elif kind == "key":
        key = imgui_key(str(event.get("code", "")))
        if key is not None:
            io.add_key_event(key, bool(event["d"]))
    elif kind == "press":
        # A key pressed with Cmd on a Mac, whose release the browser does not report. ImGui takes
        # two frames for it: a repeat ("r") that comes before the last press is through is left
        # out, or a slow app would go on after the key is released.
        key = imgui_key(str(event.get("code", "")))
        if key is not None and not (event.get("r") and _keys_waiting()):
            io.add_key_event(key, True)
            io.add_key_event(key, False)
    elif kind == "text":
        io.add_input_characters_utf8(str(event.get("s", "")))
    elif kind == "focus":
        io.add_focus_event(bool(event.get("f")))


def _keys_waiting() -> bool:
    """Whether ImGui has key events it has not handled yet (it spreads them over frames)."""
    from imgui_bundle import imgui

    from editor_gui.imgui_context import current_context

    queue = current_context().input_events_queue
    return any(event.type == imgui.internal.InputEventType.key for event in queue)


def encoded_texture(data: bytes) -> tuple[imgui.ImTextureRef, float, float] | None:
    """In web mode: a texture for an encoded image (PNG or JPEG), decoded by the browser."""
    hub = active_hub
    if hub is None:
        return None
    from imgui_bundle import imgui

    size = _image_size(data)
    if size is None:
        return None
    texture_id, msg = hub.textures.add_encoded(data, *size)
    hub.publish([msg], None)
    return imgui.ImTextureRef(texture_id), float(size[0]), float(size[1])


def _image_size(data: bytes) -> tuple[int, int] | None:
    """Width and height of a PNG or baseline/progressive JPEG."""
    from editor_gui.web.frames import png_size

    size = png_size(data)
    if size is not None or data[:2] != b"\xff\xd8":
        return size
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        length = struct.unpack(">H", data[i + 2 : i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2):
            height, width = struct.unpack(">HH", data[i + 5 : i + 9])
            return width, height
        i += 2 + length
    return None
