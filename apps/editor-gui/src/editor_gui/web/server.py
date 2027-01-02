"""The web server of the browser UI: the page, its script, file transfers and a WebSocket per browser.

The GUI thread publishes frames, texture messages and page events through :class:`WebHub`; the
server thread (its own asyncio loop, run by uvicorn) forwards them to the browsers and queues the
input of the controlling browser for the GUI thread.

- **Browsers** are told apart by a random session cookie each gets on its first visit.
- **Access**: served only on this computer, every browser may use the app, but only requests made to
  ``localhost`` are answered (a web page cannot reach it under a name of its own, DNS rebinding).
  Reachable in the network, a browser signs in once with the password, or a proxy that signs users
  in itself is trusted. WebSockets and uploads from another site are refused (Origin check).
- **Control**: one browser controls the app, also across a reload. Another one watches and can
  take over; it gets control right away when the controlling one was inactive for a while.
  A page that only connects again does not take control from the tab the user worked in: each page
  tells its own identity and whether it had control (``page`` and ``control`` in the address of its
  WebSocket). That decides between the tabs of one browser, and after a restart of the server,
  which knows nothing then. It never takes control from another browser that is connected.
- **A silent network** closes no connection: the page asks every second, this thread answers with its
  time (``alive``), and the page sends the last one it got with its input (``seen``). Input held up
  on the way is dropped instead of carried out on whatever the app shows by then.
- **Frames**: every browser gets only the draw lists it does not have from its previous frame. A
  browser that falls behind skips frames and receives the latest pixels for each texture. The page confirms
  every frame it has taken (``got``). While too many are on the way, the next one is held back, and
  then only the newest is sent: otherwise they pile up in the buffers of the system and of every
  proxy in between, and the page shows what the app looked like seconds ago.
- **The page** itself only does what a browser has to: the file picker, dropped files, downloads,
  opening links. The dialogs around them are the app's own (:mod:`editor_gui.web.dialogs`); the few
  page elements (sign-in, view-only note) use the app's font and theme colours."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import html
import ipaddress
import json
import logging
import math
import secrets
import shutil
import socket
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import quote, urlsplit
from weakref import WeakValueDictionary

import uvicorn
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import ClientDisconnect, HTTPConnection, Request
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from starlette.routing import Route, WebSocketRoute
from starlette.types import Message
from starlette.websockets import WebSocket, WebSocketDisconnect
from uvicorn.protocols.websockets.websockets_sansio_impl import (
    WebSocketsSansIOProtocol,
)

from editor_gui.download_copies import DownloadCopies
from editor_gui.strings import S
from editor_gui.web.dialogs import DialogHost, DownloadNotice, FolderNotice, LinkNotice
from editor_gui.web.files import (
    DATABASE_SIDE_FILES,
    Downloads,
    FileFolder,
    zip_folder,
)
from editor_gui.web.frames import (
    KIND_CLIPBOARD,
    KIND_EVENT,
    KIND_FRAME,
    TEX_DESTROY,
    Frame,
    TextureMessage,
    TextureMirror,
    message,
)
from editor_gui.zoom import STEPS as ZOOM_STEPS
from xknxeditor.app.browser_files import BrowserFile

if TYPE_CHECKING:
    from editor_gui.web.dialogs import WebDialog
    from editor_gui.web.program_socket import ProgramSocket, SocketFactory

logger = logging.getLogger(__name__)

_STATIC = Path(__file__).parent / "static"
# The page's code as this app serves it: a page from an older start reloads itself.
_PAGE_BUILD = hashlib.blake2b(
    b"".join((_STATIC / name).read_bytes() for name in ("index.html", "client.js")),
    digest_size=8,
).hexdigest()
_FONT = Path(__file__).parent.parent / "assets" / "fonts" / "XKNXSans-Regular.ttf"
# The app icon, the page's icon in the browser tab.
_ICON = Path(__file__).parent.parent / "assets" / "app_settings" / "icon.png"
_COOKIE = "xknx_web_session"
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
# A browser that just left (a reload) gets control back when it returns within this time.
_RETURN_SECONDS = 5.0
# Input is dropped when the last answer its page had is older than this; the page takes the
# connection for lost after the same time (SILENT_MS in client.js).
_STALE_SECONDS = 4.0
# A page asks every second: after this silence it is not reached, and nothing stays pressed.
_SILENT_SECONDS = 5.0
# How often a connection is asked for a sign of life, and how long it has to answer.
_PING_SECONDS = 20.0
# How often the server's thread shows that it runs, and what counts at most between two such signs.
_BEAT_SECONDS = 0.5
_MAX_BEAT_SECONDS = 1.0
# So many frames may always be on the way to a browser, not confirmed yet. More of them, for a long
# way that is not slow, as long as the oldest is on the way for hardly longer than the fastest one
# was (tried out over throttled connections).
_FRAMES_ON_THE_WAY = 4
_MAX_FRAMES_ON_THE_WAY = 30
_FRAME_DELAY_SECONDS = 0.06
# What a page's numbers are at most: the app's size and a position in app units, the device pixels
# per app unit, and a time stamp of the page. The page fits at least 320 app units into its shorter
# side, so 25 pixels per unit take one of 8000 pixels. A tiny window has far less than one.
_MAX_SIZE = 32768.0
_MAX_POSITION = 1e6
_MAX_SCALE = 25.0
_MIN_SCALE = 0.01
_MAX_MILLISECONDS = 1e15
# The mouse buttons ImGui knows.
_MOUSE_BUTTONS = 5
# What a page tells about itself, not what the user did on the picture shown: always taken.
_NO_INPUT = frozenset({"caps", "size", "upload", "blocked"})
# What a page sends on its own as well: the user need not have done anything in it.
_UNASKED = _NO_INPUT | {"focus", "mods"}
_MAX_UPLOAD = 2 * 1024**3
# All browsers behind one proxy, or in one large IPv6 network (/48), together may enter as many wrong
# passwords as ten of them alone (see _LOGIN_ATTEMPTS), and so many attempts run at once that these
# are through in ten seconds.
_GROUP_ATTEMPTS = 100
_GROUP_PARALLEL = 10
# A wrong password costs this many seconds, one attempt after the other from one address (not in
# parallel). This many wrong ones from it within the lockout time refuse it until that passed. An
# IPv6 network counts as one address.
_LOGIN_DELAY = 1.0
_LOGIN_ATTEMPTS = 10
_LOGIN_LOCKOUT = 300.0
# The sign-in form holds one password. It is read before the sign-in is checked, so anyone can send it.
_MAX_LOGIN_FORM = 16 * 1024
# The pages may only be shown in a frame of their own origin (a proxy's panel, e.g. Home
# Assistant's), not by another site that could make a user click in them unknowingly.
_FRAMING = {
    "X-Frame-Options": "SAMEORIGIN",
    "Content-Security-Policy": "frame-ancestors 'self'",
}


_TEXTURE_BYTES = 4 * 1024 * 1024
_TEXTURE_FLIGHT = 4


@dataclass(eq=False)
class _Client:
    """One connected browser: its ordered messages and the latest frame not sent yet."""

    socket: WebSocket
    # The browser's session (its cookie): a reload is the same browser.
    session: str = ""
    # The page's own identity: every tab and every load of the page has another one.
    page: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    # Whether the page had control before it lost its connection (None: a newly loaded page).
    had_control: bool | None = None
    ordered: deque[bytes | int] = field(default_factory=lambda: deque[bytes | int]())
    # One slot per texture. None asks for the latest pixels when the browser catches up.
    textures: dict[int, TextureMessage | None] = field(
        default_factory=lambda: dict[int, TextureMessage | None]()
    )
    pending_bytes: int = 0
    sending: deque[int] = field(default_factory=lambda: deque[int]())
    # The first frame sent after each new texture must reach the page before a click.
    sent: dict[int, int] = field(default_factory=lambda: dict[int, int]())
    confirmed: int = 0
    frame: Frame | None = None
    # The draw lists of the last frame this browser got (it keeps exactly those).
    known: frozenset[bytes] = frozenset()
    # When each frame was sent that the page has not confirmed yet, oldest first, and the shortest
    # time a confirmation took.
    on_the_way: deque[float] = field(default_factory=lambda: deque[float]())
    fastest: float | None = None
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    # When the page last said something (the hub's clock), and whether it went silent since.
    heard: float = math.inf
    silent: bool = False

    def queue_texture(self, texture_id: int, msg: TextureMessage | None = None) -> None:
        pending = texture_id in self.textures
        previous = self.textures.get(texture_id)
        if previous is not None:
            self.pending_bytes -= len(previous)
        if msg is not None and msg.operation == TEX_DESTROY:
            if texture_id not in self.sent:
                if pending:
                    self.ordered.remove(texture_id)
                    del self.textures[texture_id]
                return
        elif pending or (msg and self.pending_bytes + len(msg) > _TEXTURE_BYTES):
            msg = None
        if not pending:
            self.ordered.append(texture_id)
        self.textures[texture_id] = msg
        if msg is not None:
            self.pending_bytes += len(msg)

    def texture_confirmed(self) -> None:
        if self.sending:
            self.sending.popleft()
            self.wake.set()

    def takes_frame(self) -> bool:
        """Whether to send another frame now. If not, a confirmation is still to come, which wakes
        the sending again."""
        if len(self.on_the_way) < _FRAMES_ON_THE_WAY:
            return True
        if len(self.on_the_way) >= _MAX_FRAMES_ON_THE_WAY or self.fastest is None:
            return False
        waited = time.monotonic() - self.on_the_way[0]
        return waited < self.fastest + _FRAME_DELAY_SECONDS

    def frame_confirmed(self) -> None:
        """The page has taken the oldest frame on the way (they arrive in order)."""
        if not self.on_the_way:
            return
        self.confirmed += 1
        took = time.monotonic() - self.on_the_way.popleft()
        self.fastest = took if self.fastest is None else min(self.fastest, took)
        self.wake.set()


class _WebSocketProtocol(WebSocketsSansIOProtocol):
    """The connection of a browser, which also ends when nobody answers while data is waiting."""

    def keepalive_timeout(self) -> None:
        # uvicorn closes the connection only once everything waiting is sent, which never happens
        # when the network is gone. There is nobody left to say goodbye to either.
        self.stop_keepalive()
        self.transport.abort()


class _Clock:
    """The seconds the server's thread was able to run.

    A long step in C (reading a large product from the cache, a garbage collection) stops every
    thread of the app. What a page sent meanwhile was not held up on the way, so that time does not
    count, neither for its input nor for its silence."""

    def __init__(self) -> None:
        self._seconds = 0.0
        self._last = time.monotonic()

    def now(self) -> float:
        now = time.monotonic()
        self._seconds += min(now - self._last, _MAX_BEAT_SECONDS)
        self._last = now
        return self._seconds


def _log_error(task: asyncio.Task[None]) -> None:
    """Log what ended a task of a connection, unless its browser is just gone."""
    error = None if task.cancelled() else task.exception()
    if error is not None and not isinstance(error, WebSocketDisconnect):
        logger.error("web connection ended by an error", exc_info=error)


def event_message(event: dict[str, Any]) -> bytes:
    return message(KIND_EVENT, json.dumps(event).encode("utf-8"))


def _number(value: object, limit: float, low: float | None = None) -> bool:
    """Whether ``value`` is a number from ``low`` (default: ``-limit``) to ``limit``."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and (-limit if low is None else low) <= value <= limit
    )


def _complete(event: dict[str, Any]) -> bool:
    """Whether a page's event has what its kind needs, in the range a page sends. The page leaves a
    number out (``null``) when it comes to infinity, e.g. on a canvas without a width."""
    kind = event.get("t")
    x, y = event.get("x"), event.get("y")
    if kind == "size":
        return (
            _number(event.get("w"), _MAX_SIZE, 1.0)
            and _number(event.get("h"), _MAX_SIZE, 1.0)
            and _number(event.get("r", 1.0), _MAX_SCALE, _MIN_SCALE)
            and _number(event.get("z", 1.0), ZOOM_STEPS[-1], ZOOM_STEPS[0])
        )
    if kind in ("move", "wheel"):
        return _number(x, _MAX_POSITION) and _number(y, _MAX_POSITION)
    if kind == "button":
        return event.get("b") in range(_MOUSE_BUTTONS) and "d" in event
    if kind == "key":
        return "d" in event
    if kind == "touch":
        # Its end and a long press come without a position.
        return (
            _number(event.get("x", 0), _MAX_POSITION)
            and _number(event.get("y", 0), _MAX_POSITION)
            and _number(event.get("ms", 0), _MAX_MILLISECONDS)
        )
    if kind == "pinch-wheel":
        return bool(event.get("end")) or (
            _number(x, _MAX_POSITION)
            and _number(y, _MAX_POSITION)
            and _number(event.get("steps", 0), _MAX_POSITION)
        )
    return isinstance(kind, str)


_PAGE_TEXTS = (
    "WEB_RECONNECTING",
    "WEB_DENIED",
    "WEB_VIEW_ONLY",
    "WEB_TAKE_CONTROL",
    "WEB_CHOOSE_FILE",
    "BTN_CLOSE",
    "WEB_CUT",
    "WEB_COPY",
    "WEB_PASTE",
    "WEB_SELECT_ALL",
    "WEB_PASTE_HINT",
    "WEB_DRAWING_LOST",
    "WEB_RELOAD",
)


def page_texts() -> dict[str, str]:
    """The page's own texts in the app's language."""
    return {name: str(getattr(S, name)) for name in _PAGE_TEXTS}


class WebHub:
    """Between the GUI thread and the browsers."""

    def __init__(
        self,
        files: Path,
        *,
        password: str | None = None,
        local_only: bool = True,
        proxy_ips: frozenset[str] | None = None,
        idle_seconds: float = 600.0,
        program_sockets: tuple[SocketFactory, ...] = (),
    ) -> None:
        """``password``: browsers sign in with it (None: no sign-in). ``local_only``: answer only
        requests made to ``localhost``. ``proxy_ips``: when set, answer only connections whose peer
        is one of these addresses (the reverse proxy in front, e.g. Home Assistant Ingress at
        172.30.32.2), rejecting everything else. ``idle_seconds``: after that long without input from
        the controlling browser, a browser that connects gets control."""
        self._password = password
        self._local_only = local_only
        self._proxy_ips = proxy_ips
        self._idle_seconds = idle_seconds
        self._signed_in: set[str] = set()
        # Wrong passwords: when, by the browser's address (see _login_network) and by the group it
        # belongs to (see _login_group). Attempts from one address wait for each other, those of one
        # group for a free place (a queue is gone once nobody waits in it).
        self._login_queues: WeakValueDictionary[str, asyncio.Lock] = (
            WeakValueDictionary()
        )
        self._group_places: WeakValueDictionary[str, asyncio.Semaphore] = (
            WeakValueDictionary()
        )
        self._failed_logins: dict[str, list[float]] = {}
        self._failed_by_group: dict[str, list[float]] = {}
        self._failed_cleared = 0.0
        self._controller_session: str | None = None
        # The page the user worked in last. It stays the same when control only passes on to another
        # tab of that browser, so that it gets control back.
        self._controller_page: str | None = None
        self._passing_on: asyncio.TimerHandle | None = None
        self._controller_active = 0.0
        self._controller_left = 0.0
        self.textures = TextureMirror()
        self.files = FileFolder(files.absolute())
        self.input_generation = 0
        self.stage_keyboard = False
        self.downloads = Downloads()
        self.clipboard = ""
        self.last_input = 0.0
        # Set when input arrives, to wake an idle GUI thread.
        self.wake = threading.Event()
        self.size: tuple[float, float] | None = None
        # The controlling browser's device pixel ratio: ImGui renders its fonts at that density.
        self.scale = 1.0
        # The controlling browser's zoom of the app (1.0: 100 %).
        self.zoom = 1.0
        # Whether a text field of the app takes typing (a touch screen shows its keyboard).
        self.text_input = False
        # Where two fingers zoom a view instead of the app: [x, y, width, height] in app units.
        self.pinch_areas: list[list[float]] = []
        self._input: deque[dict[str, Any]] = deque()
        self._clients: list[_Client] = []
        self._clock = _Clock()
        self._controller: _Client | None = None
        self._frame: Frame | None = None
        self._dialogs: dict[int, WebDialog] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        # The web dialogs and notices, drawn by the app (GUI thread).
        self.host = DialogHost(self.clear_actions)
        # Notices to show, queued from other threads (the GUI thread adds them to the host).
        self._later: deque[Callable[[], Any]] = deque()
        # Where the app's buttons are whose action the page performs itself on a click (file
        # picker, download, link): browsers do these only from the click's own handler.
        self._actions: dict[str, str] = {}
        self._actions_lock = threading.Lock()
        # Whether the controlling browser starts a download without a click (not Safari).
        self.auto_download = True
        # Whether the controlling browser runs on a Mac (its shortcuts use Cmd).
        self.client_mac = False
        # Shows a short note in the app (its toast), set by the app.
        self.notify: Callable[[str], None] | None = None
        # Shows why something failed (its warning toast), set by the app.
        self.warn: Callable[[str], None] | None = None
        # The paths chosen in a save dialog with "Download to this computer" ticked, until the
        # app has saved them.
        self._ticked: set[Path] = set()
        self._ticked_lock = threading.Lock()
        # What is made for a download only, deleted when the editor ends.
        self._copies = DownloadCopies()
        # Whether the app holds a file of the file folder open (the open project), set by the
        # app: such a file is not deleted.
        self.file_in_use: Callable[[Path], bool] | None = None
        # The open project's file, and what writes the project as it is now to the file it is
        # given (its own file is in use), set by the app.
        self.project_file: Callable[[], Path | None] = lambda: None
        self.copy_project: Callable[[Path], object] | None = None
        # Asked to exit from outside the app's window: "ask" (the tray icon) or "now" (a signal).
        # Taken by the app in its next frame.
        self.exit_request = ""
        # Shows the page in a browser on this computer, for a question asked there.
        self.show_page: Callable[[], object] | None = None
        self.program_sockets: dict[str, ProgramSocket] = {}
        for factory in program_sockets:
            program = factory(self.wake.set)
            if program.path in self.program_sockets:
                raise ValueError(f"Duplicate program websocket path: {program.path}")
            self.program_sockets[program.path] = program
        # The app's theme colours for the page's own elements.
        self.theme: dict[str, Any] = {}

    # GUI thread (and workers)

    def texture_displayed(self, texture_id: int) -> bool:
        controller = self._controller
        if self._loop is None:
            return True
        if controller is None:
            return False
        first = controller.sent.get(texture_id)
        return first is not None and first <= controller.confirmed

    def publish(
        self,
        ordered: list[bytes],
        frame: Frame | None,
        *,
        accepted: Callable[[], None] | None = None,
    ) -> None:
        """Acknowledge a producer once every browser has a bounded queue entry."""
        if frame is not None:
            self._frame = frame
        if (ordered or frame is not None) and self._loop is not None:
            self._loop.call_soon_threadsafe(self._dispatch, ordered, frame, accepted)
        elif accepted:
            accepted()

    def publish_clipboard(self, text: str) -> None:
        self.clipboard = text
        self._post(message(KIND_CLIPBOARD, text.encode("utf-8")))

    def take_input(self) -> list[dict[str, Any]]:
        """The controlling browser's input since the last call, oldest first."""
        events: list[dict[str, Any]] = []
        while self._input:
            events.append(self._input.popleft())
        return events

    def put_back(self, events: list[dict[str, Any]]) -> None:
        """Return events taken with :meth:`take_input` for the next frame, ahead of newer ones."""
        self._input.extendleft(reversed(events))

    def set_zoom(self, zoom: float) -> None:
        """Zoom the app in the controlling browser (it answers with its new size)."""
        self._post(event_message({"t": "zoom", "z": zoom}))

    def set_selection(self, text: str) -> None:
        """The text selected in the app's text field taking typing ("" for none)."""
        self._post(event_message({"t": "selection", "text": text}))

    def set_pinch_areas(self, areas: list[list[float]]) -> None:
        self.pinch_areas = areas
        self._post(event_message({"t": "pinch-areas", "areas": areas}))

    def set_text_input(
        self,
        wanted: bool,
        caret: tuple[int, int, int] | None = None,
        *,
        numeric: bool = False,
    ) -> None:
        """Whether a text field takes typing, where its line typed in is (x, y, height in app
        units), and whether it takes a number."""
        self.text_input = wanted
        self._post(
            event_message(
                {
                    "t": "text-input",
                    "on": wanted,
                    "caret": list(caret) if caret else None,
                    "numeric": numeric,
                }
            )
        )

    @property
    def connected(self) -> bool:
        return bool(self._clients)

    def open_dialog(self, dialog: WebDialog) -> None:
        """Show ``dialog`` in the app; tell the page whether files can be dropped on it."""
        self._dialogs[dialog.id] = dialog
        self.host.add(dialog)
        self._post(event_message(dialog.event()))

    def close_dialog(self, dialog_id: int) -> None:
        if self._dialogs.pop(dialog_id, None) is not None:
            self._post(event_message({"t": "dialog-close", "id": dialog_id}), all_=True)

    def request_pick(self, dialog: WebDialog) -> None:
        """Ask the page to open the browser's file picker for ``dialog``."""
        self._post(event_message({**dialog.event(), "t": "pick"}))

    def page_action(
        self,
        key: str,
        rect: tuple[float, float, float, float] | None,
        action: dict[str, Any],
    ) -> None:
        """The button ``key`` is at ``rect`` (None: not visible); a click there makes the page do
        ``action`` itself. Sent to the page only when it changed."""
        if rect is None:
            with self._actions_lock:
                gone = self._actions.pop(key, None)
            if gone is not None:
                self._post(event_message({"t": "area-clear", "key": key}))
            return
        x, y, w, h = rect
        message_json = json.dumps(
            {"t": "area", "key": key, "x": x, "y": y, "w": w, "h": h, "action": action}
        )
        with self._actions_lock:
            if self._actions.get(key) == message_json:
                return
            self._actions[key] = message_json
        self._post(message(KIND_EVENT, message_json.encode("utf-8")))

    def clear_actions(self, prefix: str) -> None:
        """Forget the page actions of a closed dialog."""
        with self._actions_lock:
            for key in [k for k in self._actions if k.startswith(prefix)]:
                del self._actions[key]
        self._post(event_message({"t": "area-clear", "prefix": prefix}))

    def later(self, make: Callable[[], Any]) -> None:
        """Show the notice ``make()`` returns, on the GUI thread (callable from any thread)."""
        self._later.append(make)

    def show_later(self) -> None:
        """Add the queued notices to the host (GUI thread)."""
        while self._later:
            self.host.add(self._later.popleft()())

    def upload_event(self, event: dict[str, Any]) -> None:
        """An upload's progress, from the page (GUI thread)."""
        dialog = self._upload_dialog(event.get("id"))
        if dialog is not None:
            dialog.upload_event(event)

    def _upload_dialog(self, dialog_id: object) -> WebDialog | None:
        """The open dialog of that id if it takes uploads. The id comes from the browser: it may
        be of a dialog closed meanwhile, or anything else."""
        dialog = self._dialogs.get(dialog_id) if isinstance(dialog_id, int) else None
        return dialog if dialog is not None and dialog.kind == "open" else None

    def blocked(self, event: dict[str, Any]) -> None:
        """The browser did not open a link or report: offer it in a notice (GUI thread)."""
        self.host.add(
            LinkNotice(
                self,
                str(event.get("url", "")),
                show=bool(event.get("show")),
                name=str(event.get("name", "")),
            )
        )

    def list_files(self, folder: str = "") -> tuple[Path, list[BrowserFile]]:
        """The file folder, or ``folder`` in it, and its files, marking those the app holds open."""
        shown = self._folder(folder)
        in_use = self.file_in_use
        return shown, [
            BrowserFile(
                entry.name,
                entry.size,
                entry.modified,
                bool(in_use and in_use(shown / entry.name)),
            )
            for entry in self.files.files(shown)
        ]

    def list_folders(self, folder: str = "") -> list[str]:
        """The names of the folders in the file folder, or in ``folder`` in it."""
        return [entry.name for entry in self.files.folders(self._folder(folder))]

    def _folder(self, relative: str) -> Path:
        folder = self.files.folder(relative)
        if folder is None:
            raise FileNotFoundError(relative)
        return folder

    def is_open_project(self, path: Path) -> bool:
        """Whether ``path`` is the file of the open project."""
        return (
            self.file_in_use is not None
            and self.file_in_use(path)
            and not path.name.endswith(DATABASE_SIDE_FILES)
        )

    def delete_file(self, name: str) -> None:
        """Delete a file of the file folder, or of a folder in it ("Customers/House.xknx"; see
        :meth:`FileFolder.delete`): never one the app holds open."""
        self.files.delete(name, self.file_in_use)

    def chosen(self, path: Path, *, download: bool) -> None:
        """A save dialog was answered with ``path``: whether to download what is saved there."""
        with self._ticked_lock:
            if download:
                self._ticked.add(path)
            else:
                self._ticked.discard(path)

    def renamed(self, chosen: Path, path: Path) -> None:
        """What a dialog ``chosen`` is saved as ``path`` instead (an extension was added)."""
        if path == chosen:
            return
        with self._ticked_lock:
            download = chosen in self._ticked
            self._ticked.discard(chosen)
        self.chosen(path, download=download)

    def saved(self, path: Path, copy: Callable[[Path], object] | None = None) -> None:
        """The app has saved ``path`` completely (a file or a folder; callable from any thread):
        download it, once, if that was ticked in its dialog. ``copy`` writes the content to a
        file it is given, for a project, whose own file is in use. Tells when it fails."""
        with self._ticked_lock:
            if path not in self._ticked:
                return
            self._ticked.discard(path)
        try:
            offered = path if copy is None else self._copy(path.name, copy)
            if not offered.exists():
                raise FileNotFoundError(f"{path} is missing")
            if self.connected:
                self.offer_file(offered, download=True)
            else:
                # The connection was lost meanwhile: offered when a browser is back.
                if offered.is_dir():
                    offered = zip_folder(offered, self._copies.new_folder())
                url, name = self.file_url(offered), offered.name
                self.later(lambda: DownloadNotice(self, url, name))
        except Exception as exc:
            # The file is saved: whatever keeps it from being downloaded is only told.
            logger.warning("download of %s not offered", path, exc_info=True)
            if self.warn is not None:
                self.warn(S.WEB_DOWNLOAD_FAILED.format(name=path.name, error=exc))

    def _copy(self, name: str, copy: Callable[[Path], object]) -> Path:
        target = self._copies.new_folder() / name
        copy(target)
        return target

    def file_url(self, path: Path) -> str:
        """An address the browser can download ``path`` from (only files offered this way)."""
        name = quote(path.name, errors="replace")  # it may be no valid Unicode
        return f"files/{self.downloads.register(path)}/{name}"

    def download(self, url: str, name: str) -> None:
        self._post(event_message({"t": "download", "url": url, "name": name}))

    def offer_file(
        self, path: Path, *, show: bool = False, download: bool = False
    ) -> None:
        """Download a file the app wrote, or show it in a new tab (e.g. an HTML report)."""
        if path.is_dir():
            path = zip_folder(path, self._copies.new_folder())
        url = self.file_url(path)
        if show:
            self.open_url(f"{url}?show=1", name=path.name, show=True)
        if download:
            self.download(url, path.name)
            if self.notify is not None:
                self.notify(S.WEB_DOWNLOAD_STARTED.format(name=path.name))
            if not self.auto_download:
                name = path.name
                self.later(lambda: DownloadNotice(self, url, name))

    def show_folder(self, folder: Path) -> None:
        """List a folder's files in the app, each one downloadable (GUI thread)."""
        self.host.add(FolderNotice(self, folder))

    def go_to(self, url: str) -> None:
        """Take the controlling browser's page to ``url`` (another editor's browser UI)."""
        self._post(event_message({"t": "go", "url": url}))

    def open_url(self, url: str, *, name: str = "", show: bool = False) -> None:
        """Open a link (or a file shown in the browser) in a new tab of the controlling browser."""
        self._post(event_message({"t": "open", "url": url, "name": name, "show": show}))

    def set_theme(self, theme: dict[str, Any]) -> None:
        """The app's theme colours changed: pass them to every page."""
        self.theme = theme
        self._post(event_message({"t": "theme", **theme}), all_=True)

    def _post(self, msg: bytes, *, all_: bool = False) -> None:
        """Queue a page message for the controlling browser (or every browser)."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._dispatch_one, msg, all_)

    # server thread

    def _dispatch(
        self,
        ordered: list[bytes],
        frame: Frame | None,
        accepted: Callable[[], None] | None = None,
    ) -> None:
        for client in self._clients:
            for msg in ordered:
                if isinstance(msg, TextureMessage):
                    client.queue_texture(msg.texture_id, msg)
                else:
                    client.ordered.append(msg)
            if frame is not None:
                client.frame = frame
            client.wake.set()
        if accepted:
            accepted()

    def _dispatch_one(self, msg: bytes, all_: bool) -> None:
        for client in self._clients:
            if all_ or client is self._controller:
                client.ordered.append(msg)
                client.wake.set()

    def _announce_control(self) -> None:
        """Tell every browser whether it controls the app; hand open dialogs to the controller."""
        for client in self._clients:
            controls = client is self._controller
            client.ordered.append(
                event_message(
                    {
                        "t": "control",
                        "control": controls,
                        "browsers": len(self._clients),
                        "text_input": self.text_input,
                        "pinch_areas": self.pinch_areas,
                    }
                )
            )
            if controls:
                client.ordered.extend(
                    event_message(d.event()) for d in list(self._dialogs.values())
                )
                with self._actions_lock:
                    actions = list(self._actions.values())
                client.ordered.extend(
                    message(KIND_EVENT, a.encode("utf-8")) for a in actions
                )
            client.wake.set()

    def _set_controller(self, client: _Client, *, passed_on: bool = False) -> None:
        """Give ``client`` control. ``passed_on``: only because no other browser has it."""
        if client is self._controller:
            return
        self._controller = client
        if not passed_on or self._controller_session not in (None, client.session):
            self._controller_page = client.page
        self._controller_session = client.session
        self._controller_active = time.monotonic()
        # Nothing stays pressed from the previous browser.
        self._release()
        self._announce_control()

    def _controller_idle(self) -> bool:
        return time.monotonic() - self._controller_active > self._idle_seconds

    def _on_connect(self, client: _Client) -> None:
        """Control for a browser that connects: its own again (a reload), or free, or the
        controlling browser was inactive for too long; else it watches."""
        if client.had_control is not None:
            self._on_reconnect(client)
            return
        returning = client.session == self._controller_session
        if self._controller is None:
            just_left = time.monotonic() - self._controller_left < _RETURN_SECONDS
            if returning or not just_left or self._controller_idle():
                self._set_controller(client)
                return
        elif returning or self._controller_idle():
            self._set_controller(client)
            return
        self._announce_control()

    def _on_reconnect(self, client: _Client) -> None:
        """Control for a page that was connected before: only if it had it, and no other browser
        controls the app now. Nobody did anything in it, so nothing else gives it control at once."""
        if self._controller_page is None:  # the server was started again
            had_control = bool(client.had_control)
        else:
            had_control = client.page == self._controller_page
        if had_control and (
            self._controller is None or self._controller.session == client.session
        ):
            self._set_controller(client)
            return
        self._announce_control()
        if self._controller is None and self._passing_on is None:
            # The page that had control may still come.
            self._pass_on_later()

    def _on_disconnect(self, client: _Client) -> None:
        if client is not self._controller:
            self._announce_control()
            return
        self._controller = None
        self._controller_left = time.monotonic()
        self._release()
        self._announce_control()
        # Not back in a moment (a reload): the next browser gets control.
        self._pass_on_later()

    def _pass_on_later(self) -> None:
        if self._passing_on is not None:
            self._passing_on.cancel()
        if self._loop is not None:
            self._passing_on = self._loop.call_later(_RETURN_SECONDS, self._hand_over)

    def _hand_over(self) -> None:
        self._passing_on = None
        if self._controller is None and self._clients:
            self._set_controller(self._clients[0], passed_on=True)

    def _host_allowed(self, connection: HTTPConnection) -> bool:
        """Which connections to answer. With ``proxy_ips`` set, only those from the proxy in front
        (its real transport peer); otherwise, when ``local_only``, only requests made to ``localhost``."""
        if self._proxy_ips is not None:
            peer = connection.client.host if connection.client else None
            if peer not in self._proxy_ips:
                return False
        if not self._local_only:
            return True
        host = connection.headers.get("host", "")
        return (urlsplit(f"//{host}").hostname or "") in _LOCAL_HOSTS

    def _authorized(self, connection: HTTPConnection) -> bool:
        if not self._host_allowed(connection):
            return False
        if self._password is None:
            return True
        session = connection.cookies.get(_COOKIE)
        return session is not None and session in self._signed_in

    @property
    def sign_in(self) -> bool:
        """Whether browsers sign in with a password."""
        return self._password is not None

    @staticmethod
    def _same_origin(connection: HTTPConnection) -> bool:
        """A browser request from this server's own page (not from another site)."""
        origin = connection.headers.get("origin")
        if origin is None:
            return True
        host = connection.headers.get("x-forwarded-host") or connection.headers.get(
            "host", ""
        )
        return urlsplit(origin).netloc == host.split(",")[0].strip()

    def _with_session(
        self, request: Request, response: Response, session: str
    ) -> Response:
        secure = (
            request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto") == "https"
        )
        response.set_cookie(
            _COOKIE,
            session,
            httponly=True,
            samesite="strict",
            secure=secure,
            max_age=30 * 24 * 3600,
        )
        return response

    async def _index(self, request: Request) -> Response:
        if not self._host_allowed(request):
            return PlainTextResponse("Forbidden", status_code=403)
        if not self._authorized(request):
            return _login_page(self.theme, error=False)
        page = FileResponse(
            _STATIC / "index.html",
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-store", **_FRAMING},
        )
        if request.cookies.get(_COOKIE):
            return page
        # A new browser: its own session from now on.
        return self._with_session(request, page, secrets.token_urlsafe(32))

    def _login_address(self, request: Request, peer: str) -> str:
        """The address wrong passwords count for: the peer's. With ``proxy_ips`` the peer is the
        proxy in front, and it is the browser's, which the proxy has to add itself as the last
        address of ``X-Forwarded-For`` (the ones before it come from the browser)."""
        if self._proxy_ips is None:
            return peer
        forwarded = ",".join(request.headers.getlist("x-forwarded-for"))
        try:
            return str(ipaddress.ip_address(forwarded.rpartition(",")[2].strip()))
        except ValueError:
            return peer

    def _login_group(self, address: str, peer: str) -> str:
        """Who shares the larger limit with the browser at ``address``: everyone behind the proxy
        ``peer``, or without a proxy the IPv6 network (/48) the address is in, as one line can come
        with many of the networks that count alone."""
        if self._proxy_ips is not None:
            return peer
        return _login_network(address, 48)

    def _locked_out(self, network: str, group: str) -> bool:
        """Whether too many wrong passwords came from ``network``, or from its ``group``, within the
        lockout time."""
        since = time.monotonic() - _LOGIN_LOCKOUT

        def recent(failures: dict[str, list[float]], sender: str) -> int:
            return sum(t > since for t in failures.get(sender, []))

        return (
            recent(self._failed_logins, network) >= _LOGIN_ATTEMPTS
            or recent(self._failed_by_group, group) >= _GROUP_ATTEMPTS
        )

    def _forget_old_failures(self) -> None:
        """Remove the wrong passwords from before the lockout time, once per lockout time."""
        now = time.monotonic()
        if now - self._failed_cleared < _LOGIN_LOCKOUT:
            return
        self._failed_cleared = now
        for failures in (self._failed_logins, self._failed_by_group):
            for sender, failed in list(failures.items()):
                recent = [t for t in failed if t > now - _LOGIN_LOCKOUT]
                if recent:
                    failures[sender] = recent
                else:
                    del failures[sender]

    async def _login(self, request: Request) -> Response:
        # Another site's request, or one without a password to check, is no wrong password.
        if (
            not self._host_allowed(request)
            or self._password is None
            or not self._same_origin(request)
        ):
            return PlainTextResponse("Forbidden", status_code=403)
        body = b""
        try:
            async for chunk in request.stream():
                body += chunk
                if len(body) > _MAX_LOGIN_FORM:
                    return PlainTextResponse("Form too large", status_code=413)
        except ClientDisconnect:
            return PlainTextResponse("Sign-in broken off", status_code=400)

        async def read() -> Message:
            return {"type": "http.request", "body": body, "more_body": False}

        form = await Request(request.scope, read).form()
        given = str(form.get("password", "")).encode("utf-8")
        expected = self._password.encode("utf-8")
        peer = request.client.host if request.client else ""
        address = self._login_address(request, peer)
        network, group = _login_network(address), self._login_group(address, peer)
        self._forget_old_failures()
        if self._locked_out(network, group):
            return _login_page(self.theme, error=True, locked=True)
        queue = self._login_queues.setdefault(network, asyncio.Lock())
        places = self._group_places.setdefault(
            group, asyncio.Semaphore(_GROUP_PARALLEL)
        )
        # First the address's own queue: one browser never takes more than one place.
        async with queue, places:
            # The attempts before this one may have locked the address or its group meanwhile.
            if self._locked_out(network, group):
                return _login_page(self.theme, error=True, locked=True)
            if not secrets.compare_digest(given, expected):
                now = time.monotonic()
                self._failed_logins.setdefault(network, []).append(now)
                self._failed_by_group.setdefault(group, []).append(now)
                await asyncio.sleep(_LOGIN_DELAY)
                return _login_page(self.theme, error=True)
            # The group's count stays: it is not this browser's alone.
            self._failed_logins.pop(network, None)
        session = secrets.token_urlsafe(32)
        self._signed_in.add(session)
        return self._with_session(
            request, RedirectResponse("./", status_code=303), session
        )

    async def _font(self, request: Request) -> Response:
        return FileResponse(_FONT, media_type="font/ttf")

    async def _icon(self, request: Request) -> Response:
        return FileResponse(_ICON, media_type="image/png")

    async def _script(self, request: Request) -> Response:
        return FileResponse(
            _STATIC / "client.js",
            media_type="text/javascript",
            headers={"Cache-Control": "no-store"},
        )

    async def _file(self, request: Request) -> Response:
        if not self._authorized(request):
            return PlainTextResponse("Forbidden", status_code=403)
        path = self.downloads.get(request.path_params["key"])
        if path is None or not path.is_file():
            return PlainTextResponse("Not found", status_code=404)
        inline = request.query_params.get("show") == "1"
        done: BackgroundTask | None = None
        if self.copy_project is not None and self.is_open_project(path):
            # Its own file is in use and may lack what is only in the ones SQLite keeps beside it.
            name = path.name
            try:
                path = await asyncio.to_thread(self._copy, name, self.copy_project)
            except Exception as exc:
                logger.warning("copy of %s for a download failed", name, exc_info=True)
                error = S.WEB_NOT_DOWNLOADED.format(name=name, error=exc)
                if self.warn is not None:
                    self.warn(error)
                return PlainTextResponse(error, status_code=500)
            done = BackgroundTask(shutil.rmtree, path.parent, ignore_errors=True)
        return FileResponse(
            path,
            filename=path.name.encode("utf-8", "replace").decode("utf-8"),
            content_disposition_type="inline" if inline else "attachment",
            headers={"Cache-Control": "no-store"},
            background=done,
        )

    async def _upload(self, request: Request) -> Response:
        if not self._authorized(request) or not self._same_origin(request):
            return PlainTextResponse("Forbidden", status_code=403)
        given = request.query_params.get("dialog", "")
        dialog_id = int(given) if given.isdecimal() and len(given) < 20 else 0
        closed = PlainTextResponse("No open file dialog", status_code=409)
        dialog = self._upload_dialog(dialog_id)
        if dialog is None:
            return closed
        # The folder shown now, also when the user goes on to another one meanwhile.
        folder = dialog.folder
        # A name of its own: two uploads of the same name may run at once. In the same folder: it
        # can be a drive of its own, where no file is moved to from elsewhere.
        partial = folder / f".{secrets.token_hex(8)}.part"
        size = 0
        try:
            with partial.open("wb") as handle:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > _MAX_UPLOAD:
                        raise ValueError("upload too large")
                    handle.write(chunk)
            if self._upload_dialog(dialog_id) is None:  # canceled meanwhile
                return closed
            # Only now: a file of that name may have come while this one was sent.
            name = self.files.unique_name(
                request.query_params.get("name", "upload"), folder
            )
            target = folder / name
            partial.replace(target)
        except ClientDisconnect:
            return PlainTextResponse("Upload broken off", status_code=400)
        except (OSError, ValueError) as exc:
            return PlainTextResponse(str(exc), status_code=413)
        finally:
            with contextlib.suppress(OSError):
                partial.unlink(missing_ok=True)
        logger.info("web upload stored: %s (%d bytes)", target, size)
        return JSONResponse({"name": self.files.relative(target), "size": size})

    async def _socket(self, socket: WebSocket) -> None:
        if not self._host_allowed(socket) or not self._same_origin(socket):
            await socket.close(code=4403)
            return
        await socket.accept()
        if not self._authorized(socket):
            # Only the sign-in is missing, e.g. after a restart: the page loads the sign-in page. A
            # browser sees the code only of a connection that was accepted, otherwise just a
            # failure (HTTP 403), as above, where loading the page again would not help.
            await socket.close(code=4403)
            return
        if self._loop is None:  # served without start(), e.g. by a test client
            self._loop = asyncio.get_running_loop()
        # Without a cookie (blocked by the browser) the connection is a browser of its own.
        session = socket.cookies.get(_COOKIE) or secrets.token_urlsafe(32)
        client = _Client(socket, session)
        if page := socket.query_params.get("page"):
            client.page = page
            had_control = socket.query_params.get("control")
            client.had_control = None if had_control is None else had_control == "1"
        client.ordered.append(
            event_message({"t": "texts", "texts": page_texts(), "build": _PAGE_BUILD})
        )
        if self.theme:
            client.ordered.append(event_message({"t": "theme", **self.theme}))
        for texture_id in self.textures.ids():
            client.queue_texture(texture_id)
        client.frame = self._frame
        self._clients.append(client)
        self._on_connect(client)
        self.wake.set()  # a new browser needs a frame now
        tasks = [
            asyncio.create_task(self._listen(client)),
            asyncio.create_task(self._send(client)),
            asyncio.create_task(self._watch_silence(client)),
        ]
        for task in tasks:
            task.add_done_callback(_log_error)
        try:
            # A browser that cannot be sent to any more is gone as well.
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            # First of all, so that nothing that goes wrong below keeps control with it.
            self._clients.remove(client)
            self._on_disconnect(client)
            for task in tasks:
                task.cancel()
            await asyncio.wait(tasks)

    def _program_route(self, program: ProgramSocket) -> WebSocketRoute:
        async def connect(socket: WebSocket) -> None:
            # Programs must sign in themselves. Refuse browsers even from our own origin.
            if (
                not program.enabled()
                or not self.sign_in
                or not self._authorized(socket)
                or socket.headers.get("origin") is not None
            ):
                await socket.close(code=4403)
                return
            await socket.accept()
            try:
                await program.serve(socket)
            except WebSocketDisconnect:
                return
            except Exception:
                logger.exception("Error serving websocket %s", program.path)
                with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                    await socket.close(code=1011)

        return WebSocketRoute(program.path, connect)

    async def _listen(self, client: _Client) -> None:
        """Take what the page sends until it is gone."""
        while True:
            # Not "receive_text": it refuses what came before the end once sending has failed.
            received = await client.socket.receive()
            if received["type"] == "websocket.disconnect":
                return
            client.heard = self._clock.now()
            client.silent = False
            self._receive(client, received.get("text") or "")

    async def _send(self, client: _Client) -> None:
        while True:
            await client.wake.wait()
            client.wake.clear()
            while client.ordered:
                item = client.ordered[0]
                if isinstance(item, bytes):
                    client.ordered.popleft()
                    await client.socket.send_bytes(item)
                    continue
                pending = client.textures[item]
                if client.sending and (
                    len(client.sending) >= _TEXTURE_FLIGHT
                    or pending is None
                    or sum(client.sending) + len(pending) > _TEXTURE_BYTES
                ):
                    # Control and heartbeat messages must not wait for texture acknowledgements.
                    if len(client.ordered) > len(client.textures):
                        messages = [m for m in client.ordered if isinstance(m, bytes)]
                        client.ordered = deque(client.textures)
                        for msg in messages:
                            await client.socket.send_bytes(msg)
                    break
                client.ordered.popleft()
                del client.textures[item]
                if pending is not None and pending.operation == TEX_DESTROY:
                    client.sent.pop(item, None)
                else:
                    client.sent.setdefault(
                        item, client.confirmed + len(client.on_the_way) + 1
                    )
                if pending is None:
                    data = await asyncio.to_thread(self.textures.replacement, item)
                    if data is None:
                        continue
                else:
                    client.pending_bytes -= len(pending)
                    data = pending
                client.sending.append(len(data))
                await client.socket.send_bytes(data)
            if (
                client.frame is not None
                and client.takes_frame()
                and all(
                    isinstance(item, int) and item in client.sent
                    for item in client.ordered
                )
            ):
                frame, client.frame = client.frame, None
                body = frame.body(client.known)
                client.known = frame.hashes
                client.on_the_way.append(time.monotonic())
                await client.socket.send_bytes(message(KIND_FRAME, body))

    def _receive(self, client: _Client, text: str) -> None:
        try:
            events: object = json.loads(text)
            if "\\ud" in text.lower():
                # Half a character (browsers count an emoji as two) has no UTF-8 form for ImGui.
                whole = json.dumps(events, ensure_ascii=False).encode(
                    "utf-8", "replace"
                )
                events = json.loads(whole)
        except (ValueError, RecursionError):
            return
        if not isinstance(events, list):
            return
        now = self._clock.now()
        taken = stale = False
        for item in cast("list[object]", events):
            if not isinstance(item, dict):
                continue
            event = cast("dict[str, Any]", item)
            if not _complete(event):
                continue
            if event.get("t") == "ping":
                client.ordered.append(event_message({"t": "alive", "at": now}))
                client.wake.set()
                continue
            if event.get("t") == "texture":
                client.texture_confirmed()
                continue
            if event.get("t") == "got":
                client.frame_confirmed()
                continue
            if event.get("t") == "seen":
                try:
                    stale = now - float(event["at"]) > _STALE_SECONDS
                except (KeyError, TypeError, ValueError, OverflowError):
                    continue
                if stale and client is self._controller:
                    self._release()
                continue
            if stale and event.get("t") not in _NO_INPUT:
                continue
            taken = True
            if client is not self._controller:
                # A watching browser can only take over.
                if event.get("t") == "take":
                    self._set_controller(client)
                continue
            self._controller_active = time.monotonic()
            if event.get("t") not in _UNASKED:
                self._controller_page = client.page
            if event.get("t") == "caps":
                self.auto_download = bool(event.get("download", True))
                self.client_mac = bool(event.get("mac", False))
                continue
            if event.get("t") == "size":
                self.size = (float(event["w"]), float(event["h"]))
                self.scale = float(event.get("r", 1.0)) or 1.0
                self.zoom = float(event.get("z", 1.0)) or 1.0
            elif event.get("t") == "clip":
                self.clipboard = str(event.get("text", ""))
            if event.get("t") == "focus" and not event.get("f"):
                self.input_generation += 1
            self._input.append(event)
        if taken:
            self.last_input = time.monotonic()
            self.wake.set()

    async def _watch_silence(self, client: _Client) -> None:
        while True:
            await asyncio.sleep(_BEAT_SECONDS)
            silence = self._clock.now() - client.heard
            if silence > _SILENT_SECONDS and not client.silent:
                client.silent = True
                if client is self._controller:
                    self._release()

    def _release(self) -> None:
        """Nothing stays pressed: the browser cannot tell that a key, button or finger lifted."""
        self.input_generation += 1
        self._input.append({"t": "focus", "f": False})
        self.wake.set()

    def app(self) -> Starlette:
        return Starlette(
            routes=[
                Route("/", self._index),
                Route("/login", self._login, methods=["POST"]),
                Route("/client.js", self._script),
                Route("/font.ttf", self._font),
                Route("/favicon.png", self._icon),
                # Browsers ask for it on their own, e.g. for a downloaded file shown in a tab.
                Route("/favicon.ico", self._icon),
                Route("/files/{key}/{name}", self._file),
                Route("/upload", self._upload, methods=["POST"]),
                WebSocketRoute("/ws", self._socket),
                *(self._program_route(p) for p in self.program_sockets.values()),
            ]
        )

    def start(
        self,
        sock: socket.socket,
        *,
        certfile: str | None = None,
        keyfile: str | None = None,
    ) -> threading.Thread:
        """Serve on the listening socket ``sock`` (HTTPS with a certificate) from a daemon thread."""
        config = uvicorn.Config(
            self.app(),
            log_level="warning",
            ws=_WebSocketProtocol,
            ws_ping_interval=_PING_SECONDS,
            ws_ping_timeout=_PING_SECONDS,
            # The client stays the transport peer: the proxy check needs it, and an
            # X-Forwarded-For a proxy passes on names the browser instead.
            proxy_headers=False,
            ssl_certfile=certfile,
            ssl_keyfile=keyfile,
        )
        server = uvicorn.Server(config)
        self._loop = loop = asyncio.new_event_loop()

        def run() -> None:
            asyncio.set_event_loop(loop)
            # Closed also when the start fails: a browser would wait for an answer otherwise.
            with sock:
                loop.run_until_complete(server.serve(sockets=[sock]))

        thread = threading.Thread(target=run, name="web-ui", daemon=True)
        thread.start()
        return thread


def _login_network(address: str, prefix: int = 64) -> str:
    """Whose sign-in attempts count together and wait for each other: an IPv4 address, or an IPv6
    network (/64), as one computer can use any address of it. ``prefix``: another network size."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if ip.version == 4 or ip.ipv4_mapped is not None:
        return address
    return ip.packed[: prefix // 8].hex()


def _login_page(
    theme: dict[str, Any], *, error: bool, locked: bool = False
) -> HTMLResponse:
    """The sign-in form (the password for the web access), in the app's look."""
    colours = {
        "bg": "#f0f0f0",
        "panel": "#ffffff",
        "text": "#1e1e1e",
        "muted": "#6e6e6e",
        "frame": "#ffffff",
        "border": "#c8c8c8",
        "button": "#e1e1e1",
        "button_hovered": "#d0e4f7",
        **{k: v for k, v in theme.items() if isinstance(v, str)},
    }
    size = theme.get("font_px", 15)
    title = html.escape(S.APP_TITLE)
    wrong = S.WEB_LOGIN_LOCKED if locked else S.WEB_LOGIN_WRONG
    notice = f'<p class="error">{html.escape(wrong)}</p>' if error else ""
    page = f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="icon" type="image/png" href="favicon.png">
<style>
  @font-face {{ font-family: "XKNX"; src: url("font.ttf") format("truetype"); }}
  body {{ font: {size}px "XKNX", system-ui, sans-serif; display: grid; place-items: center;
         min-height: 100vh; margin: 0; background: {colours["bg"]}; color: {colours["text"]}; }}
  form {{ display: grid; gap: 8px; width: min(380px, 90vw); background: {colours["panel"]};
          border: 1px solid {colours["border"]}; padding: 16px 18px; }}
  h1 {{ font-size: 1.35em; margin: 0 0 4px; }}
  p {{ margin: 0; }}
  .hint, label {{ color: {colours["muted"]}; }}
  .error {{ color: #c0392b; }}
  input {{ font: inherit; color: inherit; background: {colours["frame"]};
           border: 1px solid {colours["border"]}; padding: 4px 6px; }}
  button {{ font: inherit; color: inherit; background: {colours["button"]};
            border: 1px solid {colours["border"]}; padding: 4px 16px; justify-self: start;
            min-width: 90px; }}
  button:hover {{ background: {colours["button_hovered"]}; }}
</style></head>
<body><form method="post" action="login">
  <h1>{title}</h1>
  <p class="hint">{html.escape(S.WEB_LOGIN_HINT)}</p>
  {notice}
  <label for="password">{html.escape(S.WEB_LOGIN_PASSWORD)}</label>
  <input id="password" name="password" type="password" autocomplete="current-password" autofocus>
  <button type="submit">{html.escape(S.WEB_LOGIN_BUTTON)}</button>
</form></body></html>"""
    return HTMLResponse(
        page, status_code=(429 if locked else 401) if error else 200, headers=_FRAMING
    )
