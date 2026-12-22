"""Keep the computer awake while the editor works on the bus.

An idle computer goes to sleep in the middle of a download. Each system has its own way to prevent
that. On all of them the display may still turn off, and the user can still put the computer to
sleep, e.g. by closing the lid.

- macOS: an ``NSProcessInfo`` activity, which also keeps macOS from slowing the app down while its
  window is not visible (App Nap).
- Windows: the execution state of the thread.
- Linux: a lock of the desktop, or of logind where no desktop has one, over D-Bus. Without D-Bus
  (a container, a server) nothing happens.

PyObjC and ``dbus-fast`` are installed on their system only, so they are imported only there."""

from __future__ import annotations

import asyncio
import ctypes
import importlib
import os
import sys
import threading
from collections.abc import Callable
from typing import Any

import structlog

_log = structlog.get_logger("keep_awake")

# Shown by ``pmset -g assertions`` on macOS and ``systemd-inhibit --list`` on Linux.
_REASON = "KNX bus operation"
_APP = "XKNX Editor"

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001

# Seconds a D-Bus service has to answer.
_DBUS_TIMEOUT = 5.0
# The services that can keep Linux awake: bus, name, path, interface, and the signature and
# arguments of their ``Inhibit``. The first one that grants a lock is enough. GNOME, Cinnamon and
# MATE heed only their session manager (4: suspend), KDE Plasma and Xfce have the second one.
# logind is for systems without any of them: for its "idle", KDE Plasma keeps the display on too.
_LINUX_SERVICES: tuple[tuple[str, str, str, str, str, list[object]], ...] = (
    (
        "SESSION",
        "org.gnome.SessionManager",
        "/org/gnome/SessionManager",
        "org.gnome.SessionManager",
        "susu",
        [_APP, 0, _REASON, 4],
    ),
    (
        "SESSION",
        "org.freedesktop.PowerManagement",
        "/org/freedesktop/PowerManagement/Inhibit",
        "org.freedesktop.PowerManagement.Inhibit",
        "ss",
        [_APP, _REASON],
    ),
    (
        "SYSTEM",
        "org.freedesktop.login1",
        "/org/freedesktop/login1",
        "org.freedesktop.login1.Manager",
        "ssss",
        ["idle", _APP, _REASON, "block"],
    ),
)


class KeepAwake:
    """Holds at most one lock. ``hold`` is told the wanted state every frame, so whatever way an
    operation ends, the next frame lets the computer sleep again. Always called on the main
    thread: Windows keeps the state per thread."""

    def __init__(self) -> None:
        self._release: Callable[[], None] | None = None

    def hold(self, wanted: bool) -> None:
        if wanted == (self._release is not None):
            return
        if wanted:
            self._release = _keep_awake()
        elif self._release is not None:
            release, self._release = self._release, None
            release()


def _keep_awake() -> Callable[[], None]:
    """Keep this computer awake until the returned function is called."""
    if sys.platform == "darwin":
        return _macos()
    if sys.platform == "win32":
        return _windows()
    if sys.platform == "linux":
        return _linux()
    return lambda: None


def _macos() -> Callable[[], None]:
    foundation: Any = importlib.import_module("Foundation")
    process = foundation.NSProcessInfo.processInfo()
    activity = process.beginActivityWithOptions_reason_(
        foundation.NSActivityUserInitiated, _REASON
    )
    return lambda: process.endActivity_(activity)


def _windows() -> Callable[[], None]:
    windll: Any = getattr(ctypes, "windll")  # noqa: B009 - Windows only

    def set_state(flags: int) -> None:
        # The previous state, 0 when it failed.
        if not windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags)):
            _log.debug("Windows refused the execution state", flags=hex(flags))

    set_state(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)
    return lambda: set_state(_ES_CONTINUOUS)


def _linux() -> Callable[[], None]:
    """D-Bus may take its time: asked on a thread of its own, which holds the lock."""
    released = threading.Event()
    threading.Thread(
        target=_hold_linux_lock, args=(released,), name="keep-awake", daemon=True
    ).start()
    return released.set


def _hold_linux_lock(released: threading.Event) -> None:
    try:
        dbus: Any = importlib.import_module("dbus_fast")
        aio: Any = importlib.import_module("dbus_fast.aio")
    except ImportError as error:
        _log.debug("no D-Bus library", error=str(error))
        return
    for service in _LINUX_SERVICES:
        if released.is_set():
            return
        try:
            if asyncio.run(_hold_service_lock(dbus, aio, released, *service)):
                return
        except Exception as error:
            # No bus, no answer in time …
            _log.debug("no lock over D-Bus", service=service[1], error=repr(error))
    _log.debug("nothing keeps this computer awake")


async def _hold_service_lock(
    dbus: Any,
    aio: Any,
    released: threading.Event,
    bus_type: str,
    name: str,
    path: str,
    interface: str,
    signature: str,
    body: list[object],
) -> bool:
    """Hold the lock of one service until ``released``; False when it grants none. The desktops
    drop the locks of a client that disconnects, logind when the file it handed out is closed: a
    crash leaves none behind."""
    bus: Any = aio.MessageBus(
        bus_type=getattr(dbus.BusType, bus_type), negotiate_unix_fd=True
    )
    try:
        async with asyncio.timeout(_DBUS_TIMEOUT):
            await bus.connect()
            reply: Any = await bus.call(
                dbus.Message(
                    destination=name,
                    path=path,
                    interface=interface,
                    member="Inhibit",
                    signature=signature,
                    body=body,
                    flags=dbus.MessageFlag.NO_AUTOSTART,
                )
            )
        if reply.message_type is not dbus.MessageType.METHOD_RETURN:
            _log.debug("no lock over D-Bus", service=name, error=reply.error_name)
            return False
        # Nothing else runs on this thread's loop, so it may block.
        released.wait()
        for fd in reply.unix_fds:
            os.close(fd)
        return True
    finally:
        connected = bus.connected
        bus.disconnect()
        if connected:
            # Closes the socket.
            async with asyncio.timeout(_DBUS_TIMEOUT):
                await bus.wait_for_disconnect()
