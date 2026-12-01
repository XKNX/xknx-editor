"""The application shares the master data across its GUI and bus threads."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from editor_gui.master_data import MasterDataInfo
from editor_gui.plugins.connection.service import ConnectionService
from xknxeditor.prod import MasterData


def test_master_loads_once_on_concurrent_first_use() -> None:
    master = MasterData(raw=None)
    info = MasterDataInfo(42, "2026-01-01", "cached")
    ready = threading.Barrier(2)
    calls = 0

    def load() -> tuple[MasterData, MasterDataInfo]:
        nonlocal calls
        calls += 1
        time.sleep(0.02)
        return master, info

    connection = ConnectionService(load)
    assert connection.master_info is None
    assert calls == 0

    def use_master() -> MasterData | None:
        ready.wait(timeout=5)
        return connection.master

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(use_master)
        second = pool.submit(use_master)
        assert first.result(timeout=5) is second.result(timeout=5) is master

    assert calls == 1
    assert connection.master_info is info


def test_unavailable_master_is_cached_for_the_session() -> None:
    calls = 0

    def load() -> tuple[MasterData, MasterDataInfo]:
        nonlocal calls
        calls += 1
        raise OSError("No cache and no network")

    connection = ConnectionService(load)
    assert connection.master is None
    assert connection.master is None
    assert connection.master_info is None
    assert calls == 1
