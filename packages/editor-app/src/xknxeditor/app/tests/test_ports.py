"""A server port is taken only when no other program uses it, and checking that is quick."""

from __future__ import annotations

import errno
import socket
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from xknxeditor.app import ports
from xknxeditor.app.ports import (
    AddressNotFoundError,
    AddressNotLocalError,
    PortInUseError,
    PortNotAllowedError,
    bind_port,
)


@pytest.fixture
def listener() -> Iterator[int]:
    """A program listening on a port for all addresses; its port."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("0.0.0.0", 0))
    sock.listen()
    yield sock.getsockname()[1]
    sock.close()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_a_port_another_program_listens_on_is_not_taken(listener: int) -> None:
    for host in ("127.0.0.1", "0.0.0.0"):
        with pytest.raises(PortInUseError) as raised:
            bind_port(host, listener)
        assert raised.value.port == listener


def _fail_to_bind(
    monkeypatch: pytest.MonkeyPatch, error: Callable[[], Exception], *, any_port: bool
) -> None:
    """Binding fails as the system would let it: with any port (a wrong address), or only with a
    given one."""

    def bind(sock: socket.socket, address: tuple[Any, ...]) -> None:
        if any_port or address[1]:
            raise error()

    monkeypatch.setattr(socket.socket, "bind", bind, raising=False)


def _no_probe(*_args: Any, **_kwargs: Any) -> socket.socket:
    raise ConnectionRefusedError


def test_an_address_of_another_computer_is_told(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fail_to_bind(
        monkeypatch, lambda: OSError(errno.EADDRNOTAVAIL, "made up"), any_port=True
    )
    asked: list[Any] = []
    # Even when a program answers on that port over there.
    monkeypatch.setattr(
        ports.socket, "create_connection", lambda *a, **_: asked.append(a)
    )
    with pytest.raises(AddressNotLocalError) as raised:
        bind_port("192.0.2.7", 8765)
    assert raised.value.host == "192.0.2.7"
    assert asked == []


@pytest.mark.parametrize(
    "error",
    [
        lambda: socket.gaierror(socket.EAI_NONAME, "made up"),
        lambda: UnicodeError("label empty or too long"),
    ],
)
def test_a_name_that_is_not_found_is_told(
    monkeypatch: pytest.MonkeyPatch, error: Callable[[], Exception]
) -> None:
    _fail_to_bind(monkeypatch, error, any_port=True)
    with pytest.raises(AddressNotFoundError) as raised:
        bind_port("no-such-host.invalid", 8765)
    assert raised.value.host == "no-such-host.invalid"


def test_an_address_with_a_dot_too_many_is_not_found() -> None:
    # Python refuses it before the system is asked.
    with pytest.raises(AddressNotFoundError):
        bind_port("192.168..5", 8765)


def test_a_port_that_needs_special_rights_is_told(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fail_to_bind(monkeypatch, lambda: OSError(errno.EACCES, "made up"), any_port=False)
    monkeypatch.setattr(ports.socket, "create_connection", _no_probe)
    with pytest.raises(PortNotAllowedError) as raised:
        bind_port("127.0.0.1", 80)
    assert raised.value.port == 80


def _taken_exclusively() -> OSError:
    error = OSError(errno.EACCES, "made up")
    # Windows sets it; only there an OSError has it already.
    error.winerror = 10013  # type: ignore[attr-defined]
    return error


@pytest.mark.parametrize(
    "error", [lambda: OSError(errno.EADDRINUSE, "made up"), _taken_exclusively]
)
def test_a_port_taken_without_an_answer_is_in_use(
    monkeypatch: pytest.MonkeyPatch, error: Callable[[], Exception]
) -> None:
    _fail_to_bind(monkeypatch, error, any_port=False)
    monkeypatch.setattr(ports.socket, "create_connection", _no_probe)
    with pytest.raises(PortInUseError) as raised:
        bind_port("127.0.0.1", 8765)
    assert raised.value.port == 8765


def test_any_other_error_stays_as_the_system_gives_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = OSError(errno.ENOBUFS, "made up")
    _fail_to_bind(monkeypatch, lambda: error, any_port=True)
    with pytest.raises(OSError, match="made up") as raised:
        bind_port("127.0.0.1", 8765)
    assert raised.value is error


def test_a_port_another_server_starts_to_use_meanwhile_is_in_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def listen(_sock: socket.socket, *_args: int) -> None:
        raise OSError(errno.EADDRINUSE, "made up")

    monkeypatch.setattr(socket.socket, "listen", listen, raising=False)
    with pytest.raises(PortInUseError):
        bind_port("127.0.0.1", _free_port())


def test_a_free_port_is_taken_quickly() -> None:
    port = _free_port()
    start = time.perf_counter()
    sock = bind_port("127.0.0.1", port)
    elapsed = time.perf_counter() - start
    assert sock.getsockname()[1] == port
    sock.close()
    assert elapsed < 0.25


def test_a_connection_before_the_server_runs_waits_for_it() -> None:
    sock = bind_port("127.0.0.1", 0)
    try:
        # Nobody accepts yet: the connection waits instead of being refused.
        with socket.create_connection(sock.getsockname(), timeout=60):
            pass
    finally:
        sock.close()


def test_port_0_takes_one_the_system_picks() -> None:
    sock = bind_port("127.0.0.1", 0)
    assert sock.getsockname()[1] != 0
    sock.close()


def test_a_taken_port_accepts_connections_at_once() -> None:
    sock = bind_port("127.0.0.1", 0)
    with sock, socket.create_connection(sock.getsockname(), timeout=60):
        pass
