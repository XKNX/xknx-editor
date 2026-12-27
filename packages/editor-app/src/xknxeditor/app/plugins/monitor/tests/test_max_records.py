"""Each monitor keeps at most its own number of telegrams (the Max field in its toolbar), 10,000
by default; the numbers set are kept, also the one from when all monitors shared one."""

from __future__ import annotations

from typing import Any

import pytest

from xknxeditor.app.plugins.monitor.records import DEFAULT_MAX_RECORDS
from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService
from xknxeditor.app.runtime import RuntimeHooks, build_runtime, wiring
from xknxeditor.prod import MasterData


def test_each_monitor_has_its_own_cap() -> None:
    service = MonitorService(connection=object())  # type: ignore[arg-type]
    changed: list[tuple[MonitorKind, int]] = []
    service.on_max_records_changed = lambda kind, value: changed.append((kind, value))
    assert DEFAULT_MAX_RECORDS == 10_000
    assert all(service.max_records(kind) == 10_000 for kind in MonitorKind)
    service.set_max_records(MonitorKind.BUS, 500)
    assert service.max_records(MonitorKind.BUS) == 500
    assert service.max_records(MonitorKind.GROUP) == 10_000
    assert changed == [(MonitorKind.BUS, 500)]
    # The same value again is no change.
    service.set_max_records(MonitorKind.BUS, 500)
    assert len(changed) == 1


def _monitor(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, stored: dict[str, Any]
) -> MonitorService:
    monkeypatch.setattr(wiring, "load_settings", lambda _name: dict(stored))
    monkeypatch.setattr(
        wiring, "save_settings", lambda _name, data: stored.update(data)
    )
    runtime = build_runtime(
        tmp_path / "catalog.xknxcatalog", RuntimeHooks(), master=MasterData(None)
    )
    return runtime.monitor


def test_the_caps_are_kept(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    stored: dict[str, Any] = {"max_records": {"bus": 2000, "activity": 300}}
    service = _monitor(tmp_path, monkeypatch, stored)
    assert service.max_records(MonitorKind.BUS) == 2000
    assert service.max_records(MonitorKind.ACTIVITY) == 300
    assert service.max_records(MonitorKind.GROUP) == 10_000
    service.set_max_records(MonitorKind.GROUP, 4000)
    assert stored["max_records"] == {"bus": 2000, "activity": 300, "group": 4000}


def test_the_shared_cap_of_before_is_the_group_monitors(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _monitor(tmp_path, monkeypatch, {"max_records": 50_000})
    assert service.max_records(MonitorKind.GROUP) == 50_000
    assert service.max_records(MonitorKind.BUS) == 10_000
