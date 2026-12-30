"""The browser UI's server takes connections from the moment it is started, however long its thread
needs until it answers them, and none when its start failed."""

from __future__ import annotations

import asyncio
import datetime
import socket
import ssl
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from editor_gui import web
from editor_gui.web.server import WebHub

_REQUEST = b"GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"


@pytest.fixture
def hub(tmp_path: Path) -> WebHub:
    return WebHub(tmp_path / "files")


@pytest.fixture
def sock() -> Iterator[socket.socket]:
    sock = web.server_socket(web.WebOptions(port=0, port_given=True))
    assert sock is not None
    with sock:
        yield sock


@pytest.fixture
def go_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[threading.Event]:
    """Holds up the start of the server until it is set."""
    go_on = threading.Event()
    startup = uvicorn.Server.startup

    async def held_up(
        self: uvicorn.Server, sockets: list[socket.socket] | None = None
    ) -> None:
        await asyncio.to_thread(go_on.wait, 30)
        await startup(self, sockets)

    monkeypatch.setattr(uvicorn.Server, "startup", held_up)
    yield go_on
    go_on.set()


def _certificate(folder: Path) -> tuple[str, str]:
    """The files of a certificate for ``localhost`` and of its key."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
        .sign(key, hashes.SHA256())
    )
    certfile, keyfile = folder / "cert.pem", folder / "key.pem"
    certfile.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return str(certfile), str(keyfile)


def test_a_browser_connects_before_the_server_is_up(
    hub: WebHub, sock: socket.socket, go_on: threading.Event
) -> None:
    hub.start(sock)
    with socket.create_connection(sock.getsockname(), timeout=60) as browser:
        go_on.set()
        browser.sendall(_REQUEST)
        assert browser.recv(12) == b"HTTP/1.1 200"


def test_a_browser_connects_with_https_before_the_server_is_up(
    hub: WebHub, sock: socket.socket, go_on: threading.Event, tmp_path: Path
) -> None:
    certfile, keyfile = _certificate(tmp_path)
    trusted = ssl.create_default_context(cafile=certfile)
    hub.start(sock, certfile=certfile, keyfile=keyfile)
    with socket.create_connection(sock.getsockname(), timeout=60) as plain:
        go_on.set()
        with trusted.wrap_socket(plain, server_hostname="localhost") as browser:
            browser.sendall(_REQUEST)
            assert browser.recv(12) == b"HTTP/1.1 200"


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_failed_start_leaves_no_browser_waiting(
    hub: WebHub, sock: socket.socket, tmp_path: Path
) -> None:
    broken = tmp_path / "cert.pem"
    broken.write_text("no certificate")
    address = sock.getsockname()
    thread = hub.start(sock, certfile=str(broken))
    thread.join(60)
    assert not thread.is_alive()
    with pytest.raises(OSError):
        socket.create_connection(address, timeout=2)
