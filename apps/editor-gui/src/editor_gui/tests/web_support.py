from __future__ import annotations

import contextlib
import json
import os
import socket
import struct
import threading
import time
import zlib
from collections.abc import Callable, Iterator
from importlib import import_module
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from starlette.testclient import TestClient

from editor_gui import web
from editor_gui.web import frames
from editor_gui.web.server import WebHub


def _body(message: bytes) -> tuple[int, bytes]:
    return message[0], zlib.decompress(message[1:])


def _numbers_of(body: bytes, off: int, count: int) -> list[int]:
    """A block of 32-bit numbers of a draw list, put together again byte by byte."""
    planes = [body[off + place * count :][:count] for place in range(4)]
    numbers: list[int] = []
    value = 0
    for number in zip(*planes, strict=True):
        value = (value + int.from_bytes(number, "little")) % 2**32
        numbers.append(value)
    return numbers


def _parse_frame(body: bytes) -> dict[str, Any]:
    """The frame layout the browser reads (see frames.py)."""
    cursor, index_size, _, x, y, w, h, count = struct.unpack_from("<BBHffffI", body)
    off = 24
    lists: list[dict[str, Any]] = []
    for _ in range(count):
        kind, digest = struct.unpack_from("<B8s", body, off)
        off += 9
        if kind == frames.LIST_KEPT:
            lists.append({"kept": True, "hash": digest})
            continue
        vertices, indices, commands = struct.unpack_from("<III", body, off)
        off += 12
        parts: list[list[int]] = []
        for _ in range(5):
            parts.append(_numbers_of(body, off, vertices))
            off += 4 * vertices
        index_values = _numbers_of(body, off, indices)
        off += 4 * indices
        cmds = [
            struct.unpack_from("<ffffIIII", body, off + 32 * i) for i in range(commands)
        ]
        off += 32 * commands
        lists.append(
            {
                "kept": False,
                "hash": digest,
                "vertices": vertices,
                "indices": indices,
                "commands": cmds,
                "vertex_bytes": np.array(parts, "<u4").T.tobytes(),
                "index_bytes": np.array(index_values, f"<u{index_size}").tobytes(),
            }
        )
    assert off == len(body)
    return {
        "cursor": cursor - 1,
        "index_size": index_size,
        "display": (x, y, w, h),
        "lists": lists,
    }


def _event(message: bytes) -> dict[str, Any]:
    kind, body = _body(message)
    assert kind == frames.KIND_EVENT
    return json.loads(body)


def _require_playwright() -> bool:
    """Whether Playwright browser tests must run instead of skipping (set in CI)."""
    return os.environ.get("XKNX_REQUIRE_PLAYWRIGHT") == "1"


def _playwright() -> Any:
    """Playwright's sync API; optional locally, required when ``XKNX_REQUIRE_PLAYWRIGHT=1``."""
    if _require_playwright():
        return import_module("playwright.sync_api")
    return pytest.importorskip("playwright.sync_api")


@contextlib.contextmanager
def _chromium(*args: str) -> Iterator[Any]:
    """A Chromium without a window, or an installed Chrome. These tests are optional:
    uv run --with playwright==1.64.0 playwright install chromium"""
    playwright = _playwright()
    with playwright.sync_playwright() as pw:
        installed = Path(pw.chromium.executable_path).is_file()
        try:
            browser = pw.chromium.launch(
                channel="chromium" if installed else "chrome",
                args=["--enable-unsafe-swiftshader", *args],
            )
        except playwright.Error:
            if installed or _require_playwright():
                raise
            pytest.skip("Neither Playwright's Chromium nor Chrome is installed")
        with browser:
            yield browser


def _serve(hub: WebHub) -> str:
    """The address of the page, served by ``hub``."""
    sock = web.server_socket(web.WebOptions(port=0, port_given=True))
    assert sock is not None
    hub.start(sock)
    return f"http://127.0.0.1:{sock.getsockname()[1]}"


def _wait_until(done: Callable[[], object], seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < deadline, "not reached in time"
        time.sleep(0.01)


class _Network:
    """A proxy with a sub-path in front of the server, as in Home Assistant, whose network can go
    silent: nothing arrives, no connection closes. What was sent meanwhile arrives afterwards, but
    a connection opened meanwhile never gets an answer, nor do any before a ``back(lost=True)``."""

    path = "/api/hassio_ingress/token/"

    def __init__(self, url: str) -> None:
        self._target = ("127.0.0.1", int(url.rpartition(":")[2]))
        self._open = threading.Event()
        self._open.set()
        self._lost: set[socket.socket] = set()
        self._ends: list[socket.socket] = []
        self._unanswered: list[socket.socket] = []
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._listener.getsockname()[1]}"
        threading.Thread(target=self._accept, daemon=True).start()

    def silent(self) -> None:
        self._open.clear()

    def back(self, *, lost: bool = False) -> None:
        if lost:
            self._lost.update(self._ends)
        self._open.set()

    def _accept(self) -> None:
        while True:
            browser, _ = self._listener.accept()
            if not self._open.is_set():
                self._unanswered.append(browser)
                continue
            server = socket.create_connection(self._target)
            self._ends += [browser, server]
            for source, sink in ((browser, server), (server, browser)):
                threading.Thread(
                    target=self._pass_on, args=(source, sink), daemon=True
                ).start()

    def _pass_on(self, source: socket.socket, sink: socket.socket) -> None:
        with contextlib.suppress(OSError):
            while data := source.recv(65536):
                self._open.wait()
                if source in self._lost:
                    return
                if data.startswith((b"GET ", b"HEAD ", b"POST ")):
                    data = data.replace(self.path.encode(), b"/", 1)
                sink.sendall(data)
        for end in (source, sink):
            with contextlib.suppress(OSError):
                end.shutdown(socket.SHUT_RDWR)


class _Outage(_Network):
    """A network whose connections can be cut, with another server behind it afterwards."""

    def restart(self, url: str) -> None:
        self._open.clear()
        self._target = ("127.0.0.1", int(url.rpartition(":")[2]))
        ends, self._ends = self._ends, []
        for end in ends:
            with contextlib.suppress(OSError):
                end.shutdown(socket.SHUT_RDWR)
        self._open.set()


def _told(page: Any, controls: bool) -> bool:
    """Whether the page is connected and shows whether it has control."""
    return (
        page.locator("#status").inner_text() == ""
        and page.evaluate("() => window.xknxWebStats?.events > 0")
        and page.locator("#banner").is_hidden() == controls
    )


def _receive_until(
    socket: Any, test: Callable[[bytes], bool], limit: int = 50
) -> list[bytes]:
    """Messages up to and including the first that passes ``test``."""
    seen: list[bytes] = []
    for _ in range(limit):
        message = socket.receive_bytes()
        seen.append(message)
        if test(message):
            return seen
    raise AssertionError("message not received")


def _ws(client: TestClient, headers: dict[str, str] | None = None) -> Any:
    """A WebSocket made to ``localhost`` (the test client otherwise names its own host)."""
    return client.websocket_connect(
        "/ws", headers={"host": "localhost", **(headers or {})}
    )


def _is_event(kind: str) -> Callable[[bytes], bool]:
    return lambda m: m[0] == frames.KIND_EVENT and _event(m).get("t") == kind
