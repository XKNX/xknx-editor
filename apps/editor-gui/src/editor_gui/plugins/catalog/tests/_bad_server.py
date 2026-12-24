"""A server on 127.0.0.1 that answers as badly as the test asks it to."""

from __future__ import annotations

import contextlib
import io
import threading
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WEB_PAGE = b"<!DOCTYPE html><html><head><meta charset=utf-8></head><body>Log in<br></body></html>"

# Every way to answer badly; "gone" is no server at all.
FAILURES = (
    "gone",
    "silent",
    "stalled",
    "cut off",
    "cut off chunk",
    "no http",
    "hung up",
    "404",
    "403",
    "500",
    "too large",
    "endless",
    "web page",
)


def zipped(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class BadServer:
    """``answers`` gives the good answer of each path; ``failure`` spoils those of the paths that
    contain ``where``."""

    def __init__(self) -> None:
        self.answers: dict[str, bytes] = {}
        self.failure = ""
        self.where = ""
        self.asked: list[str] = []
        self.headers: list[dict[str, str]] = []
        self.redirect = ""
        self.over = threading.Event()  # what a stalled answer waits for
        self.url = ""

    def answer(self, handler: BaseHTTPRequestHandler) -> None:
        handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
        self.asked.append(handler.path)
        self.headers.append({k.lower(): v for k, v in handler.headers.items()})
        good = self.answers.get(handler.path, b"")
        failure = self.failure if self.where in handler.path else ""
        out = handler.wfile
        if self.redirect:
            handler.send_response(302)
            handler.send_header("Location", self.redirect + handler.path)
            handler.end_headers()
        elif failure == "silent":
            self.over.wait()
        elif failure == "stalled":
            self._head(handler, len(good) + 1)
            out.write(good)
            out.flush()
            self.over.wait()
        elif failure == "cut off":
            self._head(handler, len(good))
            out.write(good[: len(good) // 2])
        elif failure == "cut off chunk":
            handler.protocol_version = "HTTP/1.1"
            handler.send_response(200)
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            out.write(f"{len(good):x}\r\n".encode() + good[: len(good) // 2])
        elif failure == "no http":
            out.write(b"SSH-2.0-OpenSSH_9.9\r\n")
        elif failure == "hung up":
            pass
        elif failure.isdigit():
            handler.send_response(int(failure))
            handler.end_headers()
            out.write(b"told by the server")
        elif failure == "too large":
            self._head(handler, len(good) + 4096)
            out.write(good + b" " * 4096)
        elif failure == "endless":
            handler.send_response(200)
            handler.end_headers()
            while not self.over.is_set():
                out.write(b" " * 4096)
        elif failure == "web page":
            self._head(handler, len(WEB_PAGE))
            out.write(WEB_PAGE)
        else:
            self._head(handler, len(good))
            out.write(good)

    @staticmethod
    def _head(handler: BaseHTTPRequestHandler, length: int) -> None:
        handler.send_response(200)
        handler.send_header("Content-Length", str(length))
        handler.end_headers()


@contextmanager
def bad_server() -> Iterator[BadServer]:
    server = BadServer()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            with contextlib.suppress(OSError):  # the client hung up
                server.answer(self)
            self.close_connection = True

        do_POST = do_GET

        def log_message(self, format: str, *args: object) -> None:
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.url = f"http://127.0.0.1:{http.server_port}"
    thread = threading.Thread(target=http.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.over.set()
        http.shutdown()
        http.server_close()
        thread.join()
