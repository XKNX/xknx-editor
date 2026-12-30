"""Tests for the per-user KNX master-data cache and its 7-day refresh, and for loading the master
data into a running editor that started without any."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from http.client import IncompleteRead
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock
from xml.etree.ElementTree import ParseError

import pytest

from xknxeditor.app import master_data
from xknxeditor.app.master_data import (
    _CACHE_LOOK_SECONDS,
    _FETCH_DELAYS,
    _MAX_CACHE_AGE_SECONDS,
    _OPTIONAL_PAUSE_SECONDS,
    MasterDataLoader,
    _load_bytes,
)


@pytest.fixture
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "knx_master.xml"
    monkeypatch.setattr(master_data, "_cache_path", lambda: path)
    return path


def _age(path: Path, seconds: float) -> None:
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))


def _returns(value: bytes) -> Callable[..., bytes]:
    def _fetch(**_: object) -> bytes:
        return value

    return _fetch


def test_fresh_cache_is_used_without_fetching(
    cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache.write_bytes(b"OLD")

    def _fail(**_: object) -> bytes:
        raise AssertionError("fresh cache must not fetch")

    monkeypatch.setattr(master_data, "fetch_master_xml", _fail)
    assert _load_bytes() == (b"OLD", "cached")


def test_stale_cache_is_refetched_and_rewritten(
    cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache.write_bytes(b"OLD")
    _age(cache, _MAX_CACHE_AGE_SECONDS + 3600)
    monkeypatch.setattr(master_data, "fetch_master_xml", _returns(b"NEW"))

    assert _load_bytes() == (b"NEW", "fetched")
    assert cache.read_bytes() == b"NEW"


def test_stale_cache_kept_when_refresh_fails(
    cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache.write_bytes(b"OLD")
    _age(cache, _MAX_CACHE_AGE_SECONDS + 3600)

    # Offline, a connection that breaks off, a page of a hotel network instead of the file.
    for error in (OSError("offline"), IncompleteRead(b""), ParseError("no XML")):
        monkeypatch.setattr(
            master_data, "fetch_master_xml", MagicMock(side_effect=error)
        )
        assert _load_bytes() == (b"OLD", "cached")


def test_a_cache_that_cannot_be_written_completely_keeps_the_old_one(
    cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache.write_bytes(b"OLD")
    _age(cache, _MAX_CACHE_AGE_SECONDS + 3600)
    monkeypatch.setattr(master_data, "fetch_master_xml", _returns(b"NEW"))

    def full_disk(path: Path, data: bytes) -> int:
        with path.open("wb") as file:
            file.write(data[:1])
        raise OSError("No space left on device")

    monkeypatch.setattr(Path, "write_bytes", full_disk)
    assert _load_bytes() == (b"NEW", "fetched")
    assert [path.name for path in cache.parent.iterdir()] == [cache.name]
    assert cache.read_bytes() == b"OLD"


def test_missing_cache_fetches_and_caches(
    cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(master_data, "fetch_master_xml", _returns(b"FIRST"))

    assert _load_bytes() == (b"FIRST", "fetched")
    assert cache.read_bytes() == b"FIRST"


_MASTER = (
    b'<KNX xmlns="http://knx.org/xml/project/23">'
    b'<MasterData Id="MD-1" Version="308" Signature="">'
    b'<Manufacturers><Manufacturer Id="M-0008" KnxManufacturerId="8" Name="GIRA" DefaultLanguage="de-DE"/>'
    b"</Manufacturers></MasterData></KNX>"
)


class _Running:
    """A running editor that started without master data: its loader, a clock and the network."""

    def __init__(self, cache: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 1000.0
        self.online = False
        self.fetches = 0
        self.loaded: list[tuple[Any, Any]] = []
        self.log = MagicMock()

        def fetch(**_: object) -> bytes:
            self.fetches += 1
            if not self.online:
                raise OSError("offline")
            return _MASTER

        monkeypatch.setattr(master_data, "fetch_master_xml", fetch)
        monkeypatch.setattr(
            master_data, "product_cache_dir", lambda: cache.parent / "parsed"
        )
        monkeypatch.setattr(
            master_data, "time", SimpleNamespace(monotonic=lambda: self.now)
        )
        self.loader = MasterDataLoader(
            lambda master, info: self.loaded.append((master, info)), self.log
        )

    def frames(self, seconds: float) -> None:
        """The frames of ``seconds``, one each second; an attempt ends before the next."""
        for _ in range(int(seconds)):
            self.now += 1.0
            self.loader.poll()
            running = self.loader._running
            if running is not None:
                running.result(timeout=60)


@pytest.fixture
def running(cache: Path, monkeypatch: pytest.MonkeyPatch) -> _Running:
    return _Running(cache, monkeypatch)


def test_a_cache_filled_by_something_else_is_taken_over_without_a_fetch(
    running: _Running, cache: Path
) -> None:
    running.frames(10)
    assert not running.loaded
    cache.write_bytes(_MASTER)
    running.frames(3 * _CACHE_LOOK_SECONDS)
    ((master, info),) = running.loaded
    assert master.manufacturers == {"M-0008": "GIRA"}
    assert (info.version, info.source) == (308, "cached")
    assert running.fetches == 0
    # Loaded once: later frames and callers start nothing.
    running.frames(20)
    running.loader.load().result(timeout=60)
    assert len(running.loaded) == 1


def test_an_unusable_cache_is_tried_once_until_it_changes(
    running: _Running, cache: Path
) -> None:
    cache.write_bytes(b"not XML")
    running.frames(30)
    assert running.log.info.call_count == running.fetches == 1
    assert not running.loaded
    cache.write_bytes(_MASTER)
    running.frames(3 * _CACHE_LOOK_SECONDS)
    assert len(running.loaded) == 1


@pytest.mark.parametrize("broken", [b"", _MASTER[:80], b"<html/>"])
def test_an_unusable_fresh_cache_is_fetched_again(
    running: _Running, cache: Path, broken: bytes
) -> None:
    cache.write_bytes(broken)
    running.online = True
    running.loader.load().result(timeout=60)
    assert running.loaded[0][1].source == "fetched"
    assert cache.read_bytes() == _MASTER


def test_operations_that_can_do_without_do_not_wait_again_after_a_failure(
    running: _Running,
) -> None:
    # The start's attempt just failed.
    assert running.loader.load(False).done()
    assert running.fetches == 0
    running.now += _OPTIONAL_PAUSE_SECONDS + 1
    for _ in range(3):
        running.loader.load(False).result(timeout=60)
    assert running.fetches == 1
    # One that needs it always tries.
    running.online = True
    running.loader.load().result(timeout=60)
    assert len(running.loaded) == 1


def test_the_editor_fetches_it_again_by_itself(running: _Running, cache: Path) -> None:
    running.online = True
    running.frames(_FETCH_DELAYS[0] - 5)
    assert running.fetches == 0
    running.frames(10)
    assert running.fetches == 1
    assert running.loaded[0][1].source == "fetched"
    assert cache.read_bytes() == _MASTER


def test_without_network_the_attempts_end_but_a_download_still_tries(
    running: _Running,
) -> None:
    running.frames(sum(_FETCH_DELAYS) + 60)
    assert running.fetches == len(_FETCH_DELAYS)
    running.frames(3 * 3600)
    assert running.fetches == len(_FETCH_DELAYS)
    # Every failure is in the log, with its reason.
    assert [call.kwargs["error"] for call in running.log.info.call_args_list] == [
        "offline"
    ] * len(_FETCH_DELAYS)
    running.online = True
    running.loader.load().result(timeout=60)
    assert len(running.loaded) == 1


def test_callers_share_the_attempt_that_runs(
    running: _Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()

    def slow(**_: object) -> bytes:
        running.fetches += 1
        assert release.wait(60)
        return _MASTER

    monkeypatch.setattr(master_data, "fetch_master_xml", slow)
    first = running.loader.load()
    # Neither a second caller nor a frame waits for the network.
    second = running.loader.load()
    running.now += 100.0
    running.loader.poll()
    assert second is first and not first.done()
    release.set()
    first.result(timeout=60)
    assert running.fetches == 1 and len(running.loaded) == 1


_START = """
import json
import sys
import time
from http.client import IncompleteRead
from pathlib import Path

from xknxeditor.app import master_data
from xknxeditor.app.dpt_formats import cached_master_names

fetches = []

def fetch(**_):
    fetches.append(1)
    if online:
        return Path(sys.argv[1]).read_bytes()
    raise IncompleteRead(b"") if start == "interrupted" else OSError("no network")

master_data.fetch_master_xml = fetch
master_data._CACHE_LOOK_SECONDS = 0.0
online = False
start = sys.argv[2]
cache = master_data._cache_path()
# Never the user's own.
assert cache.resolve().is_relative_to(Path.cwd().resolve()), cache
if start == "cached":
    cache.write_bytes(Path(sys.argv[1]).read_bytes())
elif start == "broken cache":
    cache.write_bytes(b"")

from xknxeditor.app.runtime import RuntimeHooks, build_runtime

runtime = build_runtime(Path("catalog.xknxcatalog"), RuntimeHooks())
connection = runtime.connection

def state():
    info = runtime.master_info
    return {
        "names": len(cached_master_names(connection.master)),
        "version": info.version if info else None,
        "loader": runtime.master_loader is not None,
        "fetches": len(fetches),
        "log": [
            [r.level, r.payload.get("error")]
            for r in runtime.log.get_records()
            if "master data" in r.event
        ],
    }

states = [state()]
if connection.load_master is not None:
    if start == "filled later":
        # As a catalog import does; the loader notices it.
        cache.write_bytes(Path(sys.argv[1]).read_bytes())
        end = time.monotonic() + 60
        while runtime.master_info is None:
            assert time.monotonic() < end, "the loader did not notice the file"
            runtime.tick()
            time.sleep(0.01)
        # The master data is there before its thread ends. Python aborts when it exits while
        # that thread still writes its log line to stdout.
        connection.load_master(True).result(timeout=20)
    else:
        online = True
        connection.load_master(True).result(timeout=20)
    states.append(state())
runtime.close()
print(json.dumps(states))
"""

_DPT_MASTER = (
    b'<KNX xmlns="http://knx.org/xml/project/23">'
    b'<MasterData Id="MD-1" Version="308" Signature="">'
    b'<DatapointTypes><DatapointType Id="DPT-1" Number="1" Name="1.xxx" Text="1-bit" '
    b'SizeInBit="1"><DatapointSubtypes><DatapointSubtype Id="DPST-1-1" Number="1" '
    b'Name="DPT_Switch" Text="switch"/></DatapointSubtypes></DatapointType>'
    b"</DatapointTypes></MasterData></KNX>"
)


def _start(tmp_path: Path, cache: str) -> list[dict[str, Any]]:
    """The states of the services, started without network, in a data folder of its own."""
    master = tmp_path / "master.xml"
    master.write_bytes(_DPT_MASTER)
    env = os.environ | {
        name: str(tmp_path / name)
        for name in (
            "HOME",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "XDG_DATA_HOME",
            "XDG_CONFIG_HOME",
            "XDG_CACHE_HOME",
            "XDG_STATE_HOME",
            # platformdirs asks Windows for the folders, whatever APPDATA says.
            "WIN_PD_OVERRIDE_APPDATA",
            "WIN_PD_OVERRIDE_LOCAL_APPDATA",
        )
    }
    result = subprocess.run(
        [sys.executable, "-c", _START, str(master), cache],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, f"exit code {result.returncode}\n{result.stderr}"
    return cast(
        "list[dict[str, Any]]", json.loads(result.stdout.strip().splitlines()[-1])
    )


@pytest.mark.parametrize(
    ("start", "fetches"),
    [("offline", 2), ("filled later", 1), ("interrupted", 2), ("broken cache", 2)],
)
def test_an_editor_started_without_gets_the_master_data_without_a_restart(
    tmp_path: Path, start: str, fetches: int
) -> None:
    before, later = _start(tmp_path, start)
    assert (before["names"], before["version"]) == (0, None)
    ((level, error),) = before["log"]
    assert level == "warning" and error
    # The status bar's version and the names of the data point types.
    assert (later["names"], later["version"]) == (2, 308)
    assert later["fetches"] == fetches


def test_a_start_with_a_cache_needs_no_loader(tmp_path: Path) -> None:
    (state,) = _start(tmp_path, "cached")
    assert (state["names"], state["version"]) == (2, 308)
    assert not state["loader"] and state["fetches"] == 0 and state["log"] == []
