"""Tests of the browser UI's server with a browser whose network stalls or is cut: control passes on,
however the connection ends."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import socket
import struct
import sys
import threading
import time
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from websockets.sync.client import connect

from editor_gui import web
from editor_gui.web import frames, server
from editor_gui.web.server import WebHub

_MASK = b"\0\0\0\0"  # leaves what it masks as it is


@pytest.fixture
def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> WebHub:
    monkeypatch.setattr(server, "_RETURN_SECONDS", 0.3)
    return WebHub(tmp_path / "files")


def _serve(hub: WebHub) -> int:
    sock = web.server_socket(web.WebOptions(port=0, port_given=True))
    assert sock is not None
    hub.start(sock)
    return sock.getsockname()[1]


@pytest.fixture
def errors(caplog: pytest.LogCaptureFixture) -> Iterator[Callable[[], list[str]]]:
    """What the log shows as an error, from the server's libraries too."""
    # The server's logger keeps its records to itself.
    uvicorn = logging.getLogger("uvicorn.error")
    uvicorn.addHandler(caplog.handler)
    yield lambda: [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    uvicorn.removeHandler(caplog.handler)


def _wait_until(done: Callable[[], object], seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < deadline, "not reached in time"
        time.sleep(0.01)


def _stalled(hub: WebHub, port: int) -> tuple[socket.socket, server._Client]:
    """A browser that connects and never reads what the server sends."""
    known = list(hub._clients)
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    sock.connect(("127.0.0.1", port))
    sock.sendall(
        b"GET /ws HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
        b"Connection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
        b"Sec-WebSocket-Key: AAAAAAAAAAAAAAAAAAAAAA==\r\n\r\n"
    )
    _wait_until(lambda: len(hub._clients) > len(known))
    [client] = [c for c in hub._clients if c not in known]
    return sock, client


def _cut(sock: socket.socket) -> None:
    """End the connection at once, without the goodbye of a page that is closed."""
    linger = struct.pack("hh" if sys.platform == "win32" else "ii", 1, 0)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
    sock.close()


@contextlib.contextmanager
def _watching(port: int) -> Iterator[list[bool]]:
    """A second browser that reads everything: what it was told about its control."""
    told: list[bool] = []
    # Not "localhost": Windows tries IPv6 first, and the stalled browser is gone by then.
    with connect(f"ws://127.0.0.1:{port}/ws", max_size=None) as browser:

        def read() -> None:
            for received in browser:
                if isinstance(received, bytes) and received[0] == frames.KIND_EVENT:
                    event: dict[str, Any] = json.loads(zlib.decompress(received[1:]))
                    if event["t"] == "control":
                        told.append(event["control"])

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        yield told
        browser.close()
        reader.join(5)


def _fill(hub: WebHub, client: server._Client) -> None:
    """Send until data for ``client`` is waiting, as with a picture that keeps changing."""

    def waiting() -> bool:
        # Does not compress, so it takes the place it has here.
        hub.publish([frames.message(frames.KIND_TEXTURE, os.urandom(200_000))], None)
        time.sleep(0.02)
        return len(client.ordered) > 5

    _wait_until(waiting)


def test_a_stalled_browser_that_is_cut_passes_control_on(
    hub: WebHub, errors: Callable[[], list[str]]
) -> None:
    port = _serve(hub)
    sock, stalled = _stalled(hub, port)
    assert hub._controller is stalled
    with _watching(port) as told:
        _wait_until(lambda: told == [False])
        _fill(hub, stalled)
        _cut(sock)
        _wait_until(lambda: told[-1])
        assert stalled not in hub._clients
        assert hub._controller is hub._clients[0]
    assert errors() == []


def test_a_browser_that_no_longer_answers_is_dropped_with_data_waiting(
    hub: WebHub, errors: Callable[[], list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_PING_SECONDS", 0.5)
    port = _serve(hub)
    sock, stalled = _stalled(hub, port)
    with _watching(port) as told:
        _fill(hub, stalled)
        # Nothing closes the connection here.
        _wait_until(lambda: told[-1])
        assert stalled not in hub._clients
        # The one that answers stays.
        time.sleep(1.5)
        assert len(hub._clients) == 1
    sock.close()
    assert errors() == []


def test_a_browser_that_cannot_be_sent_to_is_dropped(
    hub: WebHub, errors: Callable[[], list[str]]
) -> None:
    class Broken(frames.Frame):
        def body(self, known: frozenset[bytes]) -> bytes:
            raise ValueError("no picture")

    port = _serve(hub)
    sock, broken = _stalled(hub, port)
    assert hub._loop is not None
    hub._loop.call_soon_threadsafe(hub._dispatch, [], Broken.__new__(Broken))
    _wait_until(lambda: broken not in hub._clients)
    assert hub._controller is None
    # A mistake of the editor itself is told.
    _wait_until(errors)
    assert len(errors()) == 1
    sock.close()


def test_the_last_input_of_a_closed_page_is_taken(
    hub: WebHub, errors: Callable[[], list[str]]
) -> None:
    def frame(opcode: int, content: bytes) -> bytes:
        return bytes([0x80 | opcode, 0x80 | len(content)]) + _MASK + content

    port = _serve(hub)
    sock, page = _stalled(hub, port)
    hub.take_input()
    assert hub._loop is not None
    # The picture comes first, so that sending it fails before the input is read.
    hub._loop.call_soon_threadsafe(time.sleep, 0.5)
    hub.publish([frames.message(frames.KIND_TEXTURE, b"picture")], None)
    sock.sendall(
        frame(1, b'[{"t":"text","s":"a"}]')
        + frame(1, b'[{"t":"text","s":"b"}]')
        + frame(8, struct.pack("!H", 1001))
    )
    _wait_until(lambda: page not in hub._clients)
    typed = [event["s"] for event in hub.take_input() if event["t"] == "text"]
    assert typed == ["a", "b"]
    assert errors() == []
    sock.close()
