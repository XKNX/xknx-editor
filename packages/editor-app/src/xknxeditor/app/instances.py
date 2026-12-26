"""Running editors on this computer.

Each editor registers itself in the data folder (``instances/<pid>.json``: window or browser UI, the
browser UI's address, the open project) and listens on a local port for requests from another
editor; its answer tells whether it blocks bus writes. A second start can so offer switching to an editor that runs already (bringing it to the
front, or opening a project there), and opening a project another editor has open can warn first.

A request is one JSON line with the editor's token (only readable from its file, so only the same
user can send one) and gets one JSON line back. Without the token the answer tells nothing."""

from __future__ import annotations

import contextlib
import ctypes
import json
import logging
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, cast

import psutil

from xknxeditor.app.ports import bind_port

logger = logging.getLogger(__name__)

DESKTOP = "desktop"
BROWSER = "browser"
# How long a request to another editor may take (seconds).
_TIMEOUT = 2.0
# The longest request read (bytes): it holds the token and at most two paths.
_MAX_REQUEST = 64 * 1024


@dataclass(frozen=True)
class Instance:
    """A running editor: its process, window or browser UI (with its address), control port and
    token, the open project ("" without one), when it started and whether it blocks bus writes."""

    pid: int
    mode: str
    url: str
    port: int
    token: str
    project: str
    started: float
    # From its answer, not its entry: an editor that does not know it would skip that entry.
    bus_writes_blocked: bool = False


def _entry(instance: Instance) -> dict[str, Any]:
    """What an entry file holds of ``instance``."""
    entry = asdict(instance)
    del entry["bus_writes_blocked"]
    return entry


def same_file(a: str, b: str) -> bool:
    """Whether two paths name the same file (case and links as the file system sees them)."""
    if not a or not b:
        return False
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(
            os.path.abspath(b)
        )


def _folder() -> Path:
    from xknxeditor.app.settings import config_dir

    return config_dir() / "instances"


def allow_foreground(pid: int) -> None:
    """Let editor ``pid`` bring its window to the front: Windows only lets the app in front hand that
    on (elsewhere the window manager allows it anyway)."""
    if sys.platform == "win32":
        ctypes.windll.user32.AllowSetForegroundWindow(pid)


def _exchange(instance: Instance, command: dict[str, Any]) -> dict[str, Any] | None:
    """Send ``command`` to ``instance``; its answer, None when what answers there is no
    editor. Raises TimeoutError when nothing answers in time, another OSError without a
    connection."""
    message = json.dumps({**command, "token": instance.token}) + "\n"
    with socket.create_connection(
        ("127.0.0.1", instance.port), timeout=_TIMEOUT
    ) as sock:
        sock.sendall(message.encode("utf-8"))
        try:
            with sock.makefile("r", encoding="utf-8") as reply:
                received: object = json.loads(reply.readline())
        except ValueError:
            # No JSON, or no text at all: another program has the port now.
            return None
    return cast("dict[str, Any]", received) if isinstance(received, dict) else None


def request(instance: Instance, command: dict[str, Any]) -> dict[str, Any] | None:
    """Send ``command`` to ``instance``; its answer (``ok`` False from another editor than
    ``instance``, that has its port now), None when it does not answer."""
    try:
        return _exchange(instance, command)
    except OSError:
        return None


def still_runs(instance: Instance) -> bool:
    """Whether the process of ``instance`` runs, and not a later one that got its number."""
    try:
        return psutil.Process(instance.pid).create_time() <= instance.started
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:  # not allowed to look at it
        return True


def others(folder: Path | None = None) -> list[Instance]:
    """The other editors running for this user, newest first. Entries of editors that ended without
    removing theirs are removed. One that hangs stays: it still has its project open, and would not
    register again."""
    folder = folder or _folder()
    found: list[Instance] = []
    for path in folder.glob("*.json"):
        try:
            instance = Instance(**json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            continue
        if instance.pid == os.getpid():
            continue
        # The entry of an editor that no longer runs is dropped without asking it: a request to a
        # port nobody listens on waits for the whole timeout on Windows.
        answer: dict[str, Any] | None = None
        if psutil.pid_exists(instance.pid):
            try:
                answer = _exchange(instance, {"cmd": "ping"})
            except TimeoutError:
                if still_runs(instance):
                    found.append(instance)
                    continue
            except OSError:
                pass  # nobody listens there any more
        if answer is None or answer.get("ok") is not True:
            with contextlib.suppress(OSError):
                path.unlink()
            continue
        found.append(
            replace(
                instance, bus_writes_blocked=answer.get("bus_writes_blocked") is True
            )
        )
    return sorted(found, key=lambda i: i.started, reverse=True)


def with_project(project: str, running: list[Instance]) -> list[Instance]:
    """The editors of ``running`` that have ``project`` open."""
    return [i for i in running if same_file(i.project, project)]


def _read_request(conn: socket.socket) -> bytes:
    """The line ``conn`` sends. Raises TimeoutError when it is not complete within ``_TIMEOUT``, and
    ValueError when it is longer than ``_MAX_REQUEST``."""
    deadline = time.monotonic() + _TIMEOUT
    line = bytearray()
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("the request took too long")
        conn.settimeout(left)
        part = conn.recv(4096)
        end = part.find(b"\n")
        line += part if end < 0 else part[:end]
        if len(line) > _MAX_REQUEST:
            raise ValueError("the request is too long")
        if end >= 0 or not part:
            return bytes(line)


class Registry:
    """This editor's entry and the port it answers other editors on. ``on_request`` gets each
    request (``{"cmd": "activate", "file": ...}``) on the listening thread, where
    ``bus_writes_blocked`` is asked for each answer."""

    def __init__(
        self,
        mode: str,
        url: str,
        on_request: Callable[[dict[str, Any]], None],
        folder: Path | None = None,
        bus_writes_blocked: Callable[[], bool] = lambda: False,
    ) -> None:
        self._folder = folder or _folder()
        self._on_request = on_request
        self._bus_writes_blocked = bus_writes_blocked
        sock = bind_port("127.0.0.1", 0)
        if sock is None:
            raise OSError("no local port for the editor's requests")
        self._sock = sock
        self.entry = Instance(
            os.getpid(),
            mode,
            url,
            sock.getsockname()[1],
            secrets.token_hex(16),
            "",
            time.time(),
        )
        self._path = self._folder / f"{self.entry.pid}.json"
        self._lock = threading.Lock()
        self._write()
        threading.Thread(target=self._serve, name="instances", daemon=True).start()

    def set_project(self, project: str) -> None:
        """Record the project now open ("" for none)."""
        with self._lock:
            if project == self.entry.project:
                return
            self.entry = replace(self.entry, project=project)
        self._write()

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._path.unlink()
        # On Linux, closing alone leaves the listening thread's accept() waiting and the port
        # answering; shutting it down first ends the accept().
        with contextlib.suppress(OSError):
            self._sock.shutdown(socket.SHUT_RDWR)
        with contextlib.suppress(OSError):
            self._sock.close()

    def _write(self) -> None:
        try:
            self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            with contextlib.suppress(OSError):
                # An older editor made the folder readable for others.
                self._folder.chmod(0o700)
            # Only the user's from the start (mode 0600): it holds the token.
            fd, partial = tempfile.mkstemp(
                prefix=f".{self._path.name}.", dir=self._folder
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    file.write(json.dumps(_entry(self.entry)))
                os.replace(partial, self._path)
            finally:
                with contextlib.suppress(OSError):
                    os.unlink(partial)
        except OSError:
            logger.warning("editor registry not written", exc_info=True)

    def _serve(self) -> None:
        while True:
            try:
                conn, _address = self._sock.accept()
            except OSError:
                return
            with conn:
                try:
                    received: object = json.loads(_read_request(conn))
                    conn.settimeout(_TIMEOUT)
                except (OSError, ValueError, RecursionError):
                    # RecursionError: JSON nested deeper than Python reads.
                    continue
                command: dict[str, Any] = (
                    cast("dict[str, Any]", received)
                    if isinstance(received, dict)
                    else {}
                )
                # As bytes: it raises for a text with other than ASCII characters.
                ok = secrets.compare_digest(
                    str(command.get("token", "")).encode("utf-8", "replace"),
                    self.entry.token.encode("utf-8"),
                )
                if ok and command.get("cmd") != "ping":
                    try:
                        self._on_request(command)
                    except Exception:
                        logger.exception("editor request failed")
                answer: dict[str, object] = {"ok": ok}
                if ok:
                    answer["project"] = self.entry.project
                    answer["bus_writes_blocked"] = self._bus_writes_blocked()
                with contextlib.suppress(OSError):
                    conn.sendall((json.dumps(answer) + "\n").encode("utf-8"))
