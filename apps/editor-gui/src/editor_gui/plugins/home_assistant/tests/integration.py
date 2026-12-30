"""Home Assistant's integration at the other end of the link: it signs in and talks to the editor's
web server on 127.0.0.1, over a real connection."""

from __future__ import annotations

import contextlib
import http.client
import json
import socket
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from editor_gui import web
from editor_gui.plugins.home_assistant.plugin import HostSocket, host_socket
from editor_gui.web.server import WebHub
from xknxeditor.home_assistant.host_link import HostLink

PASSWORD = "integration-password"
COOKIE = "xknx_web_session"
# Only a failing test waits that long.
_PATIENCE = 20.0


class HostHub(WebHub):
    def __init__(self, folder: Path, **options: Any) -> None:
        super().__init__(folder, program_sockets=(host_socket,), **options)

    @property
    def host_link(self) -> HostLink:
        program = self.program_sockets["/host"]
        assert isinstance(program, HostSocket)
        return program.link


class Server:
    """An editor's web server. (It ends with the process, as in the app.)"""

    def __init__(self, folder: Path, **options: Any) -> None:
        self.hub = HostHub(folder, **{"password": PASSWORD, **options})
        sock = web.server_socket(web.WebOptions(port=0, port_given=True))
        assert sock is not None
        self.port: int = sock.getsockname()[1]
        self.hub.start(sock)

    @property
    def link(self) -> Any:
        return self.hub.host_link

    def sign_in(self, password: str = PASSWORD) -> str | None:
        """The session cookie the integration gets for ``password``, None when refused."""
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=_PATIENCE)
        with contextlib.closing(client):
            client.request(
                "POST",
                "/login",
                urlencode({"password": password}),
                {"Content-Type": "application/x-www-form-urlencoded"},
            )
            cookie = client.getresponse().getheader("Set-Cookie")
        return cookie.split(";")[0].removeprefix(f"{COOKIE}=") if cookie else None


class Integration:
    """One connection of the integration, from its sign-in to its end."""

    def __init__(self, server: Server) -> None:
        self.server = server
        self._socket = connect(
            f"ws://127.0.0.1:{server.port}/host",
            additional_headers={"Cookie": f"{COOKIE}={server.sign_in()}"},
            max_size=None,
            open_timeout=_PATIENCE,
            compression=None,
            proxy=None,
        )
        self.hello = self.take()

    def send(self, *messages: dict[str, Any]) -> None:
        for message in messages:
            self._socket.send(json.dumps(message))

    def send_raw(self, data: str | bytes) -> None:
        self._socket.send(data)

    def take(self) -> dict[str, Any]:
        """The editor's next message."""
        return json.loads(self._socket.recv(timeout=_PATIENCE))

    def waiting(self) -> list[dict[str, Any]]:
        """Every message the editor has sent and that was not taken yet."""
        assert self.server.link.send({"type": "last"})
        messages: list[dict[str, Any]] = []
        while (message := self.take())["type"] != "last":
            messages.append(message)
        return messages

    def end_code(self) -> int | None:
        """The code the editor closed the connection with."""
        try:
            while True:
                self._socket.recv(timeout=_PATIENCE)
        except ConnectionClosed as closed:
            return closed.rcvd.code if closed.rcvd is not None else None

    def close(self) -> None:
        self._socket.close()

    def cut(self) -> None:
        """The connection is gone without a goodbye."""
        with contextlib.suppress(OSError):
            self._socket.socket.shutdown(socket.SHUT_RDWR)


def wait_until(done: Callable[[], object], what: str) -> None:
    deadline = time.monotonic() + _PATIENCE
    while not done():
        assert time.monotonic() < deadline, f"still waiting: {what}"
        time.sleep(0.005)
