"""The computer stays awake while bus operations run or wait, and only then."""

from __future__ import annotations

import asyncio
import ctypes
import importlib.util
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.keep_awake import KeepAwake


class _Process:
    """Stands in for ``NSProcessInfo``: the activities begun and not yet ended."""

    def __init__(self) -> None:
        self.held: list[tuple[int, str]] = []
        self.begun = 0

    def beginActivityWithOptions_reason_(self, options: int, reason: str) -> Any:
        self.begun += 1
        self.held.append((options, reason))
        return self.held[-1]

    def endActivity_(self, activity: Any) -> None:
        self.held.remove(activity)


def test_one_activity_is_held_while_wanted(monkeypatch: pytest.MonkeyPatch) -> None:
    process = _Process()
    foundation = SimpleNamespace(
        NSProcessInfo=SimpleNamespace(processInfo=lambda: process),
        NSActivityUserInitiated=0xFFFFFF,
    )
    monkeypatch.setitem(sys.modules, "Foundation", foundation)  # type: ignore[arg-type]
    monkeypatch.setattr(sys, "platform", "darwin")
    keep_awake = KeepAwake()
    keep_awake.hold(False)
    assert process.begun == 0
    for _frame in range(3):
        keep_awake.hold(True)
    assert process.begun == 1
    assert process.held == [(0xFFFFFF, "KNX bus operation")]
    for _frame in range(3):
        keep_awake.hold(False)
    assert process.held == []
    keep_awake.hold(True)
    assert process.begun == 2


def test_an_unknown_system_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "freebsd15")
    keep_awake = KeepAwake()
    keep_awake.hold(True)
    keep_awake.hold(False)


# --- Windows ----------------------------------------------------------------

_CONTINUOUS = 0x80000000
_SYSTEM_REQUIRED = 0x00000001


@pytest.mark.parametrize("result", [_CONTINUOUS, 0], ids=["accepted", "refused"])
def test_windows_is_told_once_per_change_on_the_calling_thread(
    monkeypatch: pytest.MonkeyPatch, result: int
) -> None:
    calls: list[tuple[int, int]] = []

    def set_state(flags: Any) -> int:
        # Windows keeps the state per thread: another one could not take it back.
        calls.append((flags.value, threading.get_ident()))
        return result

    kernel32 = SimpleNamespace(SetThreadExecutionState=set_state)
    monkeypatch.setattr(
        ctypes, "windll", SimpleNamespace(kernel32=kernel32), raising=False
    )
    monkeypatch.setattr(sys, "platform", "win32")
    keep_awake = KeepAwake()
    keep_awake.hold(False)
    assert calls == []
    for _frame in range(3):
        keep_awake.hold(True)
    here = threading.get_ident()
    assert calls == [(_CONTINUOUS | _SYSTEM_REQUIRED, here)]
    for _frame in range(3):
        keep_awake.hold(False)
    assert calls[1:] == [(_CONTINUOUS, here)]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows execution state")
def test_windows_keeps_the_state_while_held() -> None:
    def state() -> int:
        # Without ES_CONTINUOUS the state stays as it is; the call returns it.
        set_state: Any = ctypes.windll.kernel32.SetThreadExecutionState  # type: ignore[attr-defined,unused-ignore]
        return set_state(ctypes.c_uint(_SYSTEM_REQUIRED)) & 0xFFFFFFFF

    keep_awake = KeepAwake()
    keep_awake.hold(True)
    try:
        assert state() == _CONTINUOUS | _SYSTEM_REQUIRED
    finally:
        keep_awake.hold(False)
    assert state() == _CONTINUOUS


# --- Linux ------------------------------------------------------------------

_GNOME = "org.gnome.SessionManager"
_POWER = "org.freedesktop.PowerManagement"
_LOGIND = "org.freedesktop.login1"


def _until(condition: Callable[[], bool]) -> None:
    """Linux is asked on another thread: wait for what it does."""
    deadline = time.monotonic() + 5.0
    while not condition():
        assert time.monotonic() < deadline, "nothing happened"
        time.sleep(0.005)


def _threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "keep-awake"]


class _Linux:
    """Stands in for ``dbus_fast`` (installed on Linux only) and the services behind it: the ones
    in ``services`` grant a lock, which lasts as long as the client's connection."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *services: str) -> None:
        self.services = services
        self.asked: list[SimpleNamespace] = []
        self.held: list[SimpleNamespace] = []
        self.open_sockets = 0
        self.lock_fds: list[int] = []
        # Cleared: the services take their time to answer.
        self.answering = threading.Event()
        self.answering.set()
        linux = self

        class MessageBus:
            def __init__(self, *, bus_type: str, negotiate_unix_fd: bool) -> None:
                self.bus_type = bus_type
                assert negotiate_unix_fd or not linux.lock_fds
                self.locks: list[SimpleNamespace] = []
                self.connected = False

            async def connect(self) -> None:
                self.connected = True
                linux.open_sockets += 1

            async def call(self, message: SimpleNamespace) -> SimpleNamespace:
                message.bus_type = self.bus_type
                linux.asked.append(message)
                while not linux.answering.is_set():
                    await asyncio.sleep(0.005)
                if message.destination not in linux.services:
                    return SimpleNamespace(
                        message_type="error", error_name="ServiceUnknown", unix_fds=[]
                    )
                self.locks.append(message)
                linux.held.append(message)
                fds = linux.lock_fds if message.destination == _LOGIND else []
                return SimpleNamespace(message_type="return", unix_fds=fds)

            def disconnect(self) -> None:
                for lock in self.locks:
                    linux.held.remove(lock)

            async def wait_for_disconnect(self) -> None:
                linux.open_sockets -= 1

        dbus = SimpleNamespace(
            BusType=SimpleNamespace(SESSION="session", SYSTEM="system"),
            Message=lambda **fields: SimpleNamespace(**fields),  # pyright: ignore[reportUnknownLambdaType]
            MessageFlag=SimpleNamespace(NO_AUTOSTART="no autostart"),
            MessageType=SimpleNamespace(METHOD_RETURN="return", ERROR="error"),
        )
        monkeypatch.setitem(sys.modules, "dbus_fast", dbus)  # type: ignore[arg-type]
        monkeypatch.setitem(
            sys.modules,
            "dbus_fast.aio",
            SimpleNamespace(MessageBus=MessageBus),  # type: ignore[arg-type]
        )
        monkeypatch.setattr(sys, "platform", "linux")


@pytest.mark.parametrize(
    ("service", "bus", "path", "interface", "signature", "body"),
    [
        # 4: suspend. The display may still turn off.
        (
            _GNOME,
            "session",
            "/org/gnome/SessionManager",
            _GNOME,
            "susu",
            ["XKNX Editor", 0, "KNX bus operation", 4],
        ),
        (
            _POWER,
            "session",
            "/org/freedesktop/PowerManagement/Inhibit",
            f"{_POWER}.Inhibit",
            "ss",
            ["XKNX Editor", "KNX bus operation"],
        ),
        (
            _LOGIND,
            "system",
            "/org/freedesktop/login1",
            f"{_LOGIND}.Manager",
            "ssss",
            ["idle", "XKNX Editor", "KNX bus operation", "block"],
        ),
    ],
)
def test_linux_holds_one_lock_of_the_desktop_it_runs_on(
    monkeypatch: pytest.MonkeyPatch,
    service: str,
    bus: str,
    path: str,
    interface: str,
    signature: str,
    body: list[object],
) -> None:
    linux = _Linux(monkeypatch, service)
    keep_awake = KeepAwake()
    keep_awake.hold(False)
    assert not _threads()
    for _frame in range(3):
        keep_awake.hold(True)
    _until(lambda: bool(linux.held))
    (lock,) = linux.held
    assert (lock.destination, lock.member) == (service, "Inhibit")
    assert (lock.path, lock.interface) == (path, interface)
    assert (lock.bus_type, lock.signature, lock.body) == (bus, signature, body)
    # A service that does not run is not started for it.
    assert {message.flags for message in linux.asked} == {"no autostart"}
    for _frame in range(3):
        keep_awake.hold(False)
    _until(lambda: not _threads())
    assert not linux.held and linux.open_sockets == 0
    keep_awake.hold(True)
    _until(lambda: len(linux.held) == 1)
    keep_awake.hold(False)
    _until(lambda: not _threads())
    assert not linux.held


def test_the_desktop_is_asked_before_logind(monkeypatch: pytest.MonkeyPatch) -> None:
    # KDE Plasma would keep the display on for a lock of logind.
    linux = _Linux(monkeypatch, _POWER, _LOGIND)
    keep_awake = KeepAwake()
    keep_awake.hold(True)
    _until(lambda: bool(linux.held))
    assert [message.destination for message in linux.held] == [_POWER]
    keep_awake.hold(False)
    _until(lambda: not _threads())


def test_the_lock_of_logind_is_given_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    linux = _Linux(monkeypatch, _LOGIND)
    fd = os.open(tmp_path / "lock", os.O_CREAT | os.O_RDWR)
    linux.lock_fds.append(fd)
    keep_awake = KeepAwake()
    keep_awake.hold(True)
    _until(lambda: bool(linux.held))
    os.fstat(fd)
    keep_awake.hold(False)
    _until(lambda: not _threads())
    # logind watches the file, not the connection.
    with pytest.raises(OSError):
        os.fstat(fd)


def test_a_slow_service_does_not_stop_the_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    linux = _Linux(monkeypatch, _GNOME)
    linux.answering.clear()
    keep_awake = KeepAwake()
    keep_awake.hold(True)
    _until(lambda: bool(linux.asked))
    keep_awake.hold(False)
    assert not linux.held
    # The answer to an operation that is over by now leaves no lock.
    linux.answering.set()
    _until(lambda: not _threads())
    assert not linux.held and linux.open_sockets == 0


def test_a_service_that_never_answers_is_passed_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("editor_gui.keep_awake._DBUS_TIMEOUT", 0.01)
    linux = _Linux(monkeypatch, _GNOME)
    linux.answering.clear()
    keep_awake = KeepAwake()
    keep_awake.hold(True)
    _until(lambda: not _threads())
    assert [message.destination for message in linux.asked] == [_GNOME, _POWER, _LOGIND]
    assert not linux.held and linux.open_sockets == 0
    keep_awake.hold(False)


@pytest.mark.parametrize("missing", ["services", "bus", "library"])
def test_linux_without_dbus_goes_on(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    # As in a container, or with the browser UI on a server.
    failures: list[object] = []
    monkeypatch.setattr(threading, "excepthook", failures.append)
    _Linux(monkeypatch)
    if missing == "bus":

        def no_bus(**_options: object) -> None:
            raise FileNotFoundError("/var/run/dbus/system_bus_socket")

        monkeypatch.setattr(sys.modules["dbus_fast.aio"], "MessageBus", no_bus)
    if missing == "library":
        # None makes an import of the module fail.
        monkeypatch.setitem(sys.modules, "dbus_fast", None)
    keep_awake = KeepAwake()
    keep_awake.hold(True)
    _until(lambda: not _threads())
    keep_awake.hold(False)
    assert failures == []


@pytest.mark.skipif(
    importlib.util.find_spec("dbus_fast") is None
    or shutil.which("dbus-daemon") is None,
    reason="a private D-Bus bus",
)
@pytest.mark.parametrize("service", [_GNOME, _POWER, _LOGIND])
def test_linux_locks_over_a_real_bus(
    monkeypatch: pytest.MonkeyPatch, service: str
) -> None:
    dbus: Any = importlib.import_module("dbus_fast")
    aio: Any = importlib.import_module("dbus_fast.aio")
    daemon = subprocess.Popen(
        ["dbus-daemon", "--session", "--nofork", "--print-address=1"],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert daemon.stdout is not None
        address = daemon.stdout.readline().strip()
        monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
        monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", address)
        monkeypatch.setattr(sys, "platform", "linux")

        async def scenario() -> None:
            clients: list[str] = []
            gone: list[str] = []
            read_end, write_end = os.pipe()
            bus: Any = await aio.MessageBus(
                bus_address=address, negotiate_unix_fd=True
            ).connect()

            def handle(message: Any) -> Any:
                if message.member == "NameOwnerChanged" and not message.body[2]:
                    gone.append(message.body[0])
                if message.member != "Inhibit":
                    return None
                clients.append(message.sender)
                if service == _LOGIND:
                    return dbus.Message.new_method_return(
                        message, "h", [0], unix_fds=[write_end]
                    )
                return dbus.Message.new_method_return(message, "u", [7])

            async def until(condition: Callable[[], bool]) -> None:
                async with asyncio.timeout(5.0):
                    while not condition():
                        await asyncio.sleep(0.005)

            bus.add_message_handler(handle)
            await bus.call(
                dbus.Message(
                    destination="org.freedesktop.DBus",
                    path="/org/freedesktop/DBus",
                    interface="org.freedesktop.DBus",
                    member="AddMatch",
                    signature="s",
                    body=["type='signal',member='NameOwnerChanged'"],
                )
            )
            await bus.request_name(service)
            keep_awake = KeepAwake()
            keep_awake.hold(True)
            await until(lambda: bool(clients))
            await asyncio.sleep(0.1)
            assert clients[0] not in gone
            os.close(write_end)
            os.set_blocking(read_end, False)
            if service == _LOGIND:
                with pytest.raises(BlockingIOError):
                    os.read(read_end, 1)
            keep_awake.hold(False)
            await until(lambda: clients[0] in gone)
            await until(lambda: not _threads())
            assert os.read(read_end, 1) == b""
            os.close(read_end)
            bus.disconnect()

        asyncio.run(scenario())
    finally:
        daemon.terminate()
        daemon.wait(5)


# --- macOS ------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS power assertions")
def test_macos_lists_the_assertion_while_held() -> None:
    def assertions() -> list[str]:
        listed = subprocess.run(
            ["/usr/bin/pmset", "-g", "assertions"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        return [line for line in listed.splitlines() if f"pid {os.getpid()}(" in line]

    keep_awake = KeepAwake()
    keep_awake.hold(True)
    try:
        (line,) = assertions()
        assert "PreventUserIdleSystemSleep" in line and "KNX bus operation" in line
    finally:
        keep_awake.hold(False)
    assert assertions() == []
