"""The applications of a project are loaded while the user pauses, as far as memory is free."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project import applications_ahead
from xknxeditor.app.plugins.project.applications_ahead import (
    ApplicationsAhead,
    applications_by_use,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.device_snapshots_support import (
    _project,
    _service,
)
from xknxeditor.prod import application as residency


class _App:
    def __init__(self, app_id: str, loaded: bool = False) -> None:
        self.id = app_id
        self.loaded = loaded

    def unload(self) -> None:
        self.loaded = False


class _Loads:
    """Stands in for load_ahead: what was loaded, and what does not fit or fails."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.apps: list[str] = []
        self.most: set[int] = set()
        self.refused: set[str] = set()
        self.broken: set[str] = set()
        self.hold = threading.Event()
        self.hold.set()
        monkeypatch.setattr(applications_ahead, "load_ahead", self)
        monkeypatch.setattr(applications_ahead, "resident_budget", lambda: 1000)
        self.free = 8_000_000_000
        monkeypatch.setattr(applications_ahead, "available_memory", lambda: self.free)

    def __call__(self, app: Any, *, most: int) -> bool:
        self.apps.append(app.id)
        self.most.add(most)
        assert self.hold.wait(20)
        if app.id in self.broken:
            raise LookupError("product data missing")
        app.loaded = app.id not in self.refused
        return app.loaded


def _wait(condition: Callable[[], object]) -> None:
    end = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.002)


def _running() -> bool:
    return any(t.name == "applications-ahead" for t in threading.enumerate())


def _apps(*ids: str) -> list[Any]:
    return [_App(i) for i in ids]


def test_the_applications_of_most_devices_come_first() -> None:
    a, b, c, d = _App("A"), _App("B"), _App("C", loaded=True), _App("D")
    apps = (a, b, c, b, None, c, c, d, b, d)
    devices: Any = [SimpleNamespace(app=app) for app in apps]
    assert applications_by_use(devices) == [b, d, a]


def test_all_that_fit_are_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    loads = _Loads(monkeypatch)
    loads.refused, loads.broken = {"B"}, {"C"}
    ApplicationsAhead(lambda: False).start(_apps("A", "B", "C", "D"))
    _wait(lambda: not _running())
    assert loads.apps == ["A", "B", "C", "D"]
    assert loads.most == {500}


def test_none_is_loaded_while_little_memory_is_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Also when Memory Use is High, which says nothing about what is free now."""
    loads = _Loads(monkeypatch)
    loads.free = 1_000_000_000
    ApplicationsAhead(lambda: False).start(_apps("A", "B"))
    _wait(lambda: not _running())
    assert loads.apps == []


def test_less_is_loaded_when_memory_became_short(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The budget is that of the start: a quarter of what is free now counts when it is less."""
    loads = _Loads(monkeypatch)
    monkeypatch.setattr(applications_ahead, "resident_budget", lambda: 4_000_000_000)
    loads.free = 4_000_000_000
    ApplicationsAhead(lambda: False).start(_apps("A"))
    _wait(lambda: not _running())
    assert loads.most == {500_000_000}


def test_the_user_goes_first(monkeypatch: pytest.MonkeyPatch) -> None:
    loads = _Loads(monkeypatch)
    busy = [True]
    asked: list[int] = []

    def is_busy() -> bool:
        asked.append(1)
        return busy[0]

    monkeypatch.setattr(applications_ahead, "_POLL", 0.001)
    ApplicationsAhead(is_busy).start(_apps("A"))
    _wait(lambda: len(asked) > 5)
    assert loads.apps == []
    busy[0] = False
    _wait(lambda: loads.apps == ["A"])


def test_a_closed_project_loads_no_more(monkeypatch: pytest.MonkeyPatch) -> None:
    loads = _Loads(monkeypatch)
    loads.hold.clear()
    apps = _apps("A", "B")
    ahead = ApplicationsAhead(lambda: False)
    ahead.start(apps)
    _wait(lambda: loads.apps)
    ahead.stop()
    loads.hold.set()
    _wait(lambda: not _running())
    assert loads.apps == ["A"]
    assert not apps[0].loaded


def test_a_project_starts_once_when_there_is_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    started: list[list[Any]] = []
    monkeypatch.setattr(project._applications_ahead, "start", started.append)
    project.load_applications_ahead()
    assert started == []  # no project

    project.new(tmp_path / "a.xknx")
    project.set_resident_devices(1)
    _ = project.devices
    project.load_applications_ahead()
    assert started == []  # little memory
    project.set_resident_devices(3)
    project.ui_busy = lambda: True
    project.load_applications_ahead()
    assert started == []
    project.ui_busy = lambda: False
    project.load_applications_ahead()
    project.load_applications_ahead()
    assert len(started) == 1

    project.new(tmp_path / "b.xknx")
    _ = project.devices
    project.load_applications_ahead()
    assert len(started) == 2


def _reopened(tmp_path: Path) -> tuple[ProjectService, list[Any]]:
    """A project with devices not evaluated, and what it began to load ahead."""
    catalog, path, _nodes = _project(tmp_path)
    project = _service(catalog)
    project.open(path)
    project.set_resident_devices(3)
    started: list[Any] = []
    project._applications_ahead.start = started.append  # type: ignore[method-assign]
    return project, started


@pytest.mark.parametrize("rebuild", [True, False])
def test_a_changed_catalog_begins_anew(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rebuild: bool
) -> None:
    """After an import the devices have other application objects: those are loaded, and the ones
    before are not kept in memory."""
    monkeypatch.setattr(residency, "_resident", OrderedDict())
    project, started = _reopened(tmp_path)
    project.load_applications_ahead()
    ((before,),) = started
    before.resolved()
    assert list(residency._resident.values()) == [before]
    stopped: list[bool] = []
    monkeypatch.setattr(
        project._applications_ahead, "stop", lambda: stopped.append(True)
    )

    project.refresh_catalog_resolution(rebuild=rebuild)
    assert stopped
    assert before not in residency._resident.values()
    if not rebuild:
        # Not with the devices from before.
        project.load_applications_ahead()
        assert len(started) == 1
    (now,) = {id(d.app): d.app for d in project.devices}.values()
    assert now is not None and now is not before
    project.load_applications_ahead()
    project.load_applications_ahead()
    assert started[1:] == [[now]]
    project.close()


def test_a_cancelled_refresh_keeps_the_applications(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(residency, "_resident", OrderedDict())
    project, _started = _reopened(tmp_path)
    app = project.devices[0].app
    assert app is not None
    app.resolved()
    assert not project.refresh_catalog_resolution(rebuild=True, cancelled=lambda: True)
    assert app in residency._resident.values()
    assert project.devices[0].app is app
    project.close()


def test_a_deleted_product_is_not_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(residency, "_resident", OrderedDict())
    project, started = _reopened(tmp_path)
    project.load_applications_ahead()
    ((app,),) = started
    app.resolved()
    deletion: Any = SimpleNamespace(
        removed_programs=[], program_applications={"HP": app.id}
    )
    project.forget_deleted_product(deletion)
    assert app not in residency._resident.values()
    _ = project.devices
    project.load_applications_ahead()
    assert len(started) == 2 and app not in started[1]
    project.close()
