"""Running editors find each other: an editor's entry, requests to it, and entries of editors that
ended without removing theirs."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from editor_gui.classic import KnxGuiApp, writes_note
from xknxeditor.app.instances import (
    BROWSER,
    DESKTOP,
    Instance,
    Registry,
    others,
    request,
    with_project,
)


def _registry(folder: Path, received: list[dict[str, Any]]) -> Registry:
    done = threading.Event()

    def on_request(command: dict[str, Any]) -> None:
        received.append(command)
        done.set()

    registry = Registry(BROWSER, "http://localhost:8081/", on_request, folder)
    registry.done = done  # type: ignore[attr-defined]
    return registry


def _as_other(folder: Path, registry: Registry, pid: int | None = None) -> Instance:
    """The registry's entry as another process's (an editor only lists the others): ``pid``, or
    the running one that started the tests."""
    other = replace(registry.entry, pid=os.getppid() if pid is None else pid)
    (folder / f"{other.pid}.json").write_text(
        json.dumps(asdict(other)), encoding="utf-8"
    )
    return other


def test_an_editor_is_found_and_answers_requests(tmp_path: Path) -> None:
    received: list[dict[str, Any]] = []
    registry = _registry(tmp_path, received)
    try:
        assert (tmp_path / f"{os.getpid()}.json").exists()
        assert others(tmp_path) == []  # this editor itself is not another one
        other = _as_other(tmp_path, registry)
        assert others(tmp_path) == [other]

        answer = request(other, {"cmd": "activate", "file": "C:/p.xknx"})
        assert answer is not None and answer["ok"]
        assert registry.done.wait(60)  # type: ignore[attr-defined]
        assert received[0]["cmd"] == "activate"
        assert received[0]["file"] == "C:/p.xknx"
    finally:
        registry.close()
    assert not (tmp_path / f"{os.getpid()}.json").exists()


def test_a_request_without_the_token_is_refused(tmp_path: Path) -> None:
    received: list[dict[str, Any]] = []
    registry = _registry(tmp_path, received)
    try:
        registry.set_project("/projects/House.xknx")
        answer = request(registry.entry, {"cmd": "ping"})
        assert answer is not None and answer["project"] == "/projects/House.xknx"
        forged = replace(registry.entry, token="0" * 32)
        assert request(forged, {"cmd": "activate"}) == {"ok": False}
        assert received == []
    finally:
        registry.close()


def test_a_request_that_never_ends_does_not_hold_up_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("xknxeditor.app.instances._TIMEOUT", 0.5)
    registry = _registry(tmp_path, [])
    stop = threading.Event()
    connected = threading.Event()

    def trickle() -> None:
        with socket.create_connection(("127.0.0.1", registry.entry.port)) as slow:
            connected.set()
            while not stop.wait(0.05):
                try:
                    slow.sendall(b" ")
                except OSError:
                    return

    sender = threading.Thread(target=trickle, daemon=True)
    try:
        sender.start()
        assert connected.wait(60)
        answer = None
        end = time.monotonic() + 60
        while answer is None:
            assert time.monotonic() < end, "no answer beside the slow connection"
            answer = request(registry.entry, {"cmd": "ping"})
        assert answer["ok"]
    finally:
        stop.set()
        sender.join(60)
        registry.close()


@pytest.mark.parametrize(
    "line",
    [
        pytest.param(b'{"cmd": "' + b"x" * 100_000 + b'"}\n', id="too long"),
        pytest.param(b"[" * 60_000 + b"\n", id="nested too deep"),
        pytest.param(b"\xff\xfe\n", id="no text"),
        pytest.param(b"", id="empty"),
    ],
)
def test_an_editor_answers_on_after_a_request_it_cannot_read(
    tmp_path: Path, line: bytes
) -> None:
    received: list[dict[str, Any]] = []
    registry = _registry(tmp_path, received)
    try:
        with socket.create_connection(
            ("127.0.0.1", registry.entry.port), timeout=60
        ) as other:
            try:
                other.sendall(line)
                other.shutdown(socket.SHUT_WR)
                assert other.recv(100) == b""
            except OSError:
                pass  # closed while the rest was still on its way
        answer = request(registry.entry, {"cmd": "ping"})
        assert answer is not None and answer["ok"]
        assert received == []
    finally:
        registry.close()


def test_an_editor_that_ended_is_dropped(tmp_path: Path) -> None:
    received: list[dict[str, Any]] = []
    registry = _registry(tmp_path, received)
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    other = _as_other(tmp_path, registry, ended.pid)
    registry.close()
    assert others(tmp_path) == []
    assert not (tmp_path / f"{other.pid}.json").exists()


def test_the_open_project_is_shared(tmp_path: Path) -> None:
    project = tmp_path / "Haus.xknx"
    project.write_bytes(b"")
    received: list[dict[str, Any]] = []
    registry = _registry(tmp_path, received)
    try:
        registry.set_project(str(project))
        running = [_as_other(tmp_path, registry)]
        assert running[0].project == str(project)
        # Another spelling of the same file (case, relative) is the same project.
        spelled = os.path.relpath(project).upper() if os.name == "nt" else str(project)
        assert with_project(spelled, running) == running
        assert with_project(str(tmp_path / "Other.xknx"), running) == []
    finally:
        registry.close()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such modes")
@pytest.mark.parametrize("existing", [False, True])
def test_only_the_user_can_read_the_entry(tmp_path: Path, existing: bool) -> None:
    folder = tmp_path / "instances"
    entry = folder / f"{os.getpid()}.json"
    umask = os.umask(0o022)
    try:
        if existing:
            folder.mkdir()
        registry = _registry(folder, [])
        try:
            assert folder.stat().st_mode & 0o777 == 0o700
            assert entry.stat().st_mode & 0o777 == 0o600
            registry.set_project("/projects/House.xknx")
            assert entry.stat().st_mode & 0o777 == 0o600
            assert json.loads(entry.read_text("utf-8"))["project"] == (
                "/projects/House.xknx"
            )
            assert list(folder.iterdir()) == [entry]
        finally:
            registry.close()
    finally:
        os.umask(umask)


def test_the_entry_of_an_editor_no_longer_running_is_dropped_without_asking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    received: list[dict[str, Any]] = []
    registry = _registry(tmp_path, received)
    try:
        other = _as_other(tmp_path, registry)
        monkeypatch.setattr(
            "xknxeditor.app.instances.psutil.pid_exists", lambda pid: False
        )

        def ask(*_: object) -> None:
            raise AssertionError("asked an editor that no longer runs")

        monkeypatch.setattr("xknxeditor.app.instances._exchange", ask)
        assert others(tmp_path) == []
        assert not (tmp_path / f"{other.pid}.json").exists()
    finally:
        registry.close()


def test_modes() -> None:
    assert {DESKTOP, BROWSER} == {"desktop", "browser"}


def test_whether_an_editor_blocks_bus_writes_comes_with_its_answer(
    tmp_path: Path,
) -> None:
    blocked = [True]
    registry = Registry(
        BROWSER,
        "http://localhost:8081/",
        lambda _command: None,
        tmp_path,
        bus_writes_blocked=lambda: blocked[0],
    )
    try:
        entry = json.loads((tmp_path / f"{os.getpid()}.json").read_text("utf-8"))
        # its entry stays as editors read it that do not know it
        assert "bus_writes_blocked" not in entry
        entry["pid"] = os.getppid()
        (tmp_path / f"{os.getppid()}.json").write_text(json.dumps(entry), "utf-8")
        assert [other.bus_writes_blocked for other in others(tmp_path)] == [True]
        blocked[0] = False
        assert [other.bus_writes_blocked for other in others(tmp_path)] == [False]
        # nothing for a request without the token
        forged = replace(registry.entry, token="0" * 32)
        answer = request(forged, {"cmd": "ping"})
        assert answer is not None
        assert "bus_writes_blocked" not in answer
    finally:
        registry.close()


def test_the_dialog_names_an_editor_blocking_bus_writes() -> None:
    other = Instance(1, DESKTOP, "", 1, "t", "C:/Haus.xknx", 0.0)
    label = KnxGuiApp._editor_label(Mock(), other)  # pyright: ignore[reportPrivateUsage]
    assert label == "Window: Haus.xknx"
    blocked = replace(other, bus_writes_blocked=True)
    label = KnxGuiApp._editor_label(Mock(), blocked)  # pyright: ignore[reportPrivateUsage]
    assert label == "Window: Haus.xknx, bus writes blocked"


def test_a_start_that_writes_to_the_bus_unlike_a_running_editor_says_so() -> None:
    writing = Instance(1, DESKTOP, "", 1, "t", "", 0.0)
    blocking = replace(writing, pid=2, bus_writes_blocked=True)
    assert writes_note([writing, blocking], blocked_here=False) is not None
    # this start blocks them too (--no-bus-writes, or Block Bus Writes on)
    assert writes_note([writing, blocking], blocked_here=True) is None
    # none of them blocks them
    assert writes_note([writing], blocked_here=False) is None
