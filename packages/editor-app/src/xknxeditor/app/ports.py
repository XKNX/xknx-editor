"""Server ports: bind a listening socket only when no other program uses the port."""

from __future__ import annotations

import errno
import socket

# How long to wait for a program answering on the port. A program listening on this computer is
# answered by the system at once; for a free port Windows waits the whole time, at every start.
_PROBE_TIMEOUT = 0.05
# Windows' error for a port another program has taken for itself alone (WSAEACCES).
_WINDOWS_TAKEN_EXCLUSIVELY = 10013


class PortInUseError(OSError):
    """``port`` is already used by another program."""

    def __init__(self, port: int) -> None:
        super().__init__(f"port {port} is already in use")
        self.port = port


class PortNotAllowedError(OSError):
    """The system does not let the editor use ``port`` (one that needs special rights)."""

    def __init__(self, port: int) -> None:
        super().__init__(f"port {port} is not allowed")
        self.port = port


class AddressNotLocalError(OSError):
    """``host`` is not an address of this computer."""

    def __init__(self, host: str) -> None:
        super().__init__(f"{host} is not an address of this computer")
        self.host = host


class AddressNotFoundError(OSError):
    """``host`` is a name nobody knows, or not written like an address."""

    def __init__(self, host: str) -> None:
        super().__init__(f"address {host} not found")
        self.host = host


def bind_port(host: str, port: int) -> socket.socket:
    """A socket listening on ``host``:``port`` for a server. Raises one of the errors above when
    the port or the address cannot be used, any other ``OSError`` as the system gives it. Also a
    program already answering there counts as a port in use (Windows lets a socket bind to an
    address another program listens on for all its addresses).

    It listens already here: a server often starts on a thread of its own, and until it is up a
    client waits for it instead of being refused."""
    try:
        if port:
            # The address first: a program answering on another computer takes no port here.
            _bound(host, 0).close()
            if _answers(host, port):
                raise PortInUseError(port)
        sock = _bound(host, port)
        try:
            sock.listen()
        except OSError:
            sock.close()
            raise
    except (OSError, UnicodeError) as exc:
        reason = _reason(exc, host, port)
        if reason is exc:
            raise
        raise reason from exc
    return sock


def _answers(host: str, port: int) -> bool:
    """Whether a program on this computer answers on the port."""
    probe = {"0.0.0.0": "127.0.0.1", "::": "::1", "": "127.0.0.1"}.get(host, host)
    try:
        with socket.create_connection((probe, port), timeout=_PROBE_TIMEOUT):
            return True
    except OSError:
        return False


def _bound(host: str, port: int) -> socket.socket:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        # The port to this server alone (on Windows another program could share it otherwise).
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            sock.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
    except (OSError, UnicodeError):
        sock.close()
        raise
    return sock


def _reason(exc: OSError | UnicodeError, host: str, port: int) -> Exception:
    """The error above that ``exc`` means, or ``exc`` itself."""
    # A name with an empty or overlong part ("192.168..5") fails before anybody is asked for it.
    if isinstance(exc, (socket.gaierror, UnicodeError)):
        return AddressNotFoundError(host)
    if exc.errno == errno.EADDRNOTAVAIL:
        return AddressNotLocalError(host)
    if (
        exc.errno == errno.EADDRINUSE
        or getattr(exc, "winerror", None) == _WINDOWS_TAKEN_EXCLUSIVELY
    ):
        return PortInUseError(port)
    if isinstance(exc, PermissionError):
        return PortNotAllowedError(port)
    return exc
