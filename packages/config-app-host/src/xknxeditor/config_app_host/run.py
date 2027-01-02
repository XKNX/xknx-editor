"""One host process and its single-use completion record."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import IO, Any

import psutil

from .archive import Archive, read_archive
from .stream import Stage

_DESKTOP_ENV = {
    "PATH",
    "DOTNET_ROOT",
    "HOME",
    "USER",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TEMP",
    "TMP",
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "XAUTHORITY",
    "DBUS_SESSION_BUS_ADDRESS",
    "XDG_RUNTIME_DIR",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "XDG_DATA_DIRS",
    "XDG_SESSION_TYPE",
    "LD_LIBRARY_PATH",
    "FONTCONFIG_PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "USERPROFILE",
    "USERNAME",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "HOMEDRIVE",
    "HOMEPATH",
    "PATHEXT",
    "SYSTEMDRIVE",
    "COMMONPROGRAMFILES",
    "COMMONPROGRAMFILES(X86)",
    "PROGRAMW6432",
    "ALLUSERSPROFILE",
    "PUBLIC",
    "OS",
    "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS",
    "XDG_CURRENT_DESKTOP",
    "XDG_CONFIG_DIRS",
    "GDK_SCALE",
    "QT_SCALE_FACTOR",
    "LC_MESSAGES",
    "LANGUAGE",
    "FONTCONFIG_FILE",
    "XCURSOR_THEME",
    "XCURSOR_SIZE",
}


logger = logging.getLogger(__name__)

_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "GAP": logging.INFO,
    "WARN": logging.WARNING,
    "ERROR": logging.ERROR,
    "FATAL": logging.CRITICAL,
}


class HostError(Exception):
    """The host or the app in it failed; the text says why."""


def _forward(stream: IO[bytes], app_id: str) -> None:
    """Every line the host logs into the editor's log, also what the runtime writes when it
    crashes."""
    with open(stream.fileno(), "rb", closefd=False) as lines:
        for raw in lines:
            text = raw[:65536].decode("utf-8", "replace").rstrip()
            if not text:
                continue
            try:
                line = json.loads(text)
                level = _LEVELS.get(str(line["level"]), logging.INFO)
                source, message = str(line["source"]), str(line["text"])
            except (ValueError, KeyError, TypeError):
                level, source, message = logging.WARNING, "runtime", text
            logger.log(level, "%s", message, extra=dict(app=app_id, source=source))


def cleanup(root: Path) -> None:
    for folder in root.glob("run-*"):
        match = re.fullmatch(r"run-(\d+)-[\w-]+", folder.name)
        if match and not folder.is_symlink() and not psutil.pid_exists(int(match[1])):
            shutil.rmtree(folder, ignore_errors=True)


def run_dir(root: Path) -> tempfile.TemporaryDirectory[str]:
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=root, prefix=f"run-{os.getpid()}-")


_PANEL_TIMEOUT = 60


class Control:
    """A single request at a time. Only the process worker touches the pipes."""

    def __init__(self, controlled: bool = False, stage: Stage | None = None) -> None:
        self.controlled = controlled
        self.stage = stage
        self._lock = threading.Lock()
        self.expired = threading.Event()
        self.reaped = threading.Event()
        self._id = 0
        self._pending: Future[dict[str, Any]] | None = None
        self._closed = False
        self._send = b""

    def use(self, actions: list[str], read: str) -> dict[str, Any]:
        if len(actions) > 32 or len(read) > 64:
            raise ValueError("Request too large")
        with self._lock:
            if self._closed:
                raise ValueError("Panel closed")
            if self._pending:
                raise ValueError("Panel busy")
            self._id += 1
            data = (
                json.dumps(
                    dict(
                        id=self._id,
                        actions=actions,
                        read=read,
                        expires=int((time.time() + 45) * 1000),
                    )
                ).encode()
                + b"\n"
            )
            if len(data) > 32768:
                raise ValueError("Request too large")
            self._send += data
            waiting = self._pending = Future()
        try:
            return waiting.result(timeout=_PANEL_TIMEOUT)
        except TimeoutError as exc:
            with self._lock:
                if self._pending is not waiting:
                    return waiting.result()
                self._pending = None
                self._send = b""
                self._closed = True
                self.expired.set()
            self.reaped.wait()
            raise TimeoutError("The app did not respond and was stopped.") from exc

    def send(self, kind: str, **fields: object) -> None:
        data = (
            json.dumps(dict(kind=kind, **fields), ensure_ascii=False).encode() + b"\n"
        )
        with self._lock:
            if not self._closed:
                if len(self._send) + len(data) > 2 * 1024 * 1024:
                    self.expired.set()
                    raise ValueError("Stage input overflow")
                self._send += data

    def write(self, fd: int) -> None:
        with self._lock:
            if self._send:
                with contextlib.suppress(BlockingIOError):
                    count = os.write(fd, self._send)
                    self._send = self._send[count:]

    def receive(self, line: bytes) -> None:
        try:
            response: dict[str, Any] | None = json.loads(line)
        except (ValueError, RecursionError):
            logger.warning("Invalid reply from the app panel", exc_info=True)
            return
        with self._lock:
            if (
                self._pending
                and isinstance(response, dict)
                and response.get("id") == self._id
                and "state" in response
            ):
                self._pending.set_result(response)
                self._pending = None

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._send = b""
            if self._pending:
                self._pending.set_exception(ValueError("Panel closed"))
                self._pending = None


def execute(
    binary: Path,
    folder: Path,
    run_id: str,
    device: str,
    app_id: str,
    package: bytes,
    language: str,
    labels: dict[str, str],
    cancel: threading.Event,
    opened: Callable[[], None],
    control: Control | None = None,
    timeout: float = 90,
) -> tuple[str, Archive | None]:
    app = folder / "package.etsapp"
    app.write_bytes(package)
    result = folder / "result.json"
    out = folder / "out.knxproj"
    job = folder / "job.json"
    if cancel.is_set():
        return "canceled", None
    env = {k: v for k, v in os.environ.items() if k.upper() in _DESKTOP_ENV}
    control = control or Control()
    stage = control.stage
    started = time.monotonic()
    logger.info(
        "Starting the app host",
        extra=dict(
            app=app_id,
            device=device,
            view="browser" if stage else "window",
            controlled=control.controlled,
            host=str(binary),
        ),
    )
    log_reader: threading.Thread | None = None
    with contextlib.ExitStack() as lifetime:
        with contextlib.ExitStack() as launch:
            options: dict[str, Any] = {}
            extra: dict[str, str] = {}
            if stage:
                handle, options = stage.pipe(lifetime, launch)
                extra["pipe"] = handle
            job.write_text(
                json.dumps(
                    dict(
                        run_id=run_id,
                        project=str(folder / "in.knxproj"),
                        app=str(app),
                        device=device,
                        result=str(result),
                        out=str(out),
                        data=str(folder.parent / "data"),
                        language=language,
                        labels=labels,
                        controlled=control.controlled,
                        **extra,
                    )
                ),
                encoding="utf-8",
            )
            process = lifetime.enter_context(
                subprocess.Popen(
                    [str(binary), "--job", str(job)],
                    cwd=folder,
                    env=env,
                    bufsize=0,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    **options,
                )
            )
        assert process.stdout and process.stdin and process.stderr
        log_reader = threading.Thread(
            target=_forward,
            args=(process.stderr, app_id),
            name="app-host-log",
            daemon=True,
        )
        log_reader.start()
        stdout, stdin = process.stdout, process.stdin
        pending = bytearray()
        last = time.monotonic()
        deadline = last + timeout
        waiting = False
        try:
            os.set_blocking(stdout.fileno(), False)
            os.set_blocking(stdin.fileno(), False)
            shown = False
            remaining = 4 * 1024 * 1024
            while True:
                if control.expired.is_set():
                    raise HostError("The app stopped responding and was closed.")
                if cancel.is_set():
                    return "canceled", None
                ended = process.poll() is not None
                received = stage is not None and stage.poll()
                if (shown or stage) and not ended:
                    try:
                        control.write(stdin.fileno())
                    except BrokenPipeError:
                        logger.warning(
                            "App input pipe closed",
                            extra=dict(app=app_id),
                            exc_info=True,
                        )
                        control.close()
                if chunk := stdout.read(65536):
                    if ended:
                        remaining -= len(chunk)
                        if remaining < 0:
                            break
                    pending.extend(chunk)
                    while (pos := pending.find(b"\n")) >= 0:
                        line = bytes(pending[:pos]).strip()
                        del pending[: pos + 1]
                        if not shown and line == b'{"ready":true}':
                            logger.info(
                                "The app is open",
                                extra=dict(
                                    app=app_id,
                                    seconds=round(time.monotonic() - started, 1),
                                ),
                            )
                            opened()
                            shown = True
                        elif shown:
                            control.receive(line)
                    if len(pending) > 4 * 1024 * 1024:
                        raise ValueError("Panel reply too large")
                elif ended:
                    break
                elif not received:
                    cancel.wait(0.015 if shown else 0.04)
                now = time.monotonic()
                if stage and not shown:
                    pending_dialog = stage.modal or stage.picking
                    if waiting or pending_dialog:
                        deadline += now - last
                    if pending_dialog != waiting:
                        waiting = pending_dialog
                        logger.info(
                            "Waiting for a startup dialog"
                            if waiting
                            else "Resuming app startup",
                            extra=dict(app=app_id, seconds=round(now - started, 1)),
                        )
                last = now
                if not shown and now >= deadline:
                    raise TimeoutError(f"The app did not open within {timeout:g} s.")
        finally:
            control.close()
            if process.poll() is None:
                with contextlib.suppress(psutil.Error):
                    for child in psutil.Process(process.pid).children(recursive=True):
                        with contextlib.suppress(psutil.Error):
                            child.kill()
                if control.expired.is_set():
                    process.kill()
                else:
                    process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    logger.warning(
                        "Host did not terminate in three seconds",
                        extra=dict(app=app_id),
                        exc_info=True,
                    )
                    process.kill()
            process.wait()
            control.reaped.set()
            if log_reader:
                # The last lines, the error among them, before the result is logged.
                log_reader.join(2)
            logger.info(
                "The app host ended",
                extra=dict(
                    app=app_id,
                    exit_code=process.returncode,
                    seconds=round(time.monotonic() - started, 1),
                ),
            )
    if control.expired.is_set():
        raise HostError("The app stopped responding and was closed.")
    if cancel.is_set():
        return "canceled", None
    if not result.is_file():
        raise HostError(
            f"The app host ended without a result (exit code {process.returncode})."
        )
    record: dict[str, Any] = json.loads(result.read_bytes())
    if (record.get("run_id"), record.get("app_id"), record.get("device")) != (
        run_id,
        app_id,
        device,
    ):
        raise ValueError("Wrong completion record")
    status = record["status"]
    logger.info(
        "Result of the app",
        extra=dict(
            app=app_id,
            status=status,
            changes=record.get("changes"),
            error=record.get("error"),
        ),
    )
    if status == "error" or process.returncode:
        raise HostError(
            str(record.get("error") or "")
            or f"The app host ended with exit code {process.returncode}."
        )
    if status in ("canceled", "unchanged"):
        return status, None
    if (
        status != "saved"
        or record.get("error") is not None
        or not out.is_file()
        or out.is_symlink()
    ):
        raise ValueError("Incomplete result")
    return "saved", read_archive(out)
