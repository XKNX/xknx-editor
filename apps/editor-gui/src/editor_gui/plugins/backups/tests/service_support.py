from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from editor_gui.plugins.logger import LogService
from xknxeditor.app.plugins.backups import service as service_mod
from xknxeditor.app.plugins.backups.service import BackupService
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.backups.store import Backup, list_backups
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.project.service import ProjectService

_START = datetime(2026, 10, 27, 12, 0, tzinfo=UTC)


@dataclass
class Env:
    project: ProjectService
    backups: BackupService
    path: Path
    root: Path
    now: list[datetime]
    clock: list[float]
    guid: str
    log: LogService

    def later(self, **delta: float) -> None:
        self.now[0] += timedelta(**delta)

    def made(self) -> list[Backup]:
        """The project's backups once the ones asked for are written."""
        self.backups.wait_idle(30)
        return list_backups(self.root, self.guid)


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    log = LogService()
    catalog = CatalogService(tmp_path / "catalog.xknxcatalog")
    project = ProjectService(catalog)
    project.set_logger(Logger(log, "project"))
    now, clock = [_START], [0.0]
    backups = BackupService(
        project,
        catalog.io_lock,
        Logger(log, "backups"),
        now=lambda: now[0],
        clock=lambda: clock[0],
    )
    root = tmp_path / "backups"
    backups.set_settings(BackupSettings(folder=str(root)))
    path = tmp_path / "home.xknx"
    project.new(path, name="Home")
    yield Env(project, backups, path, root, now, clock, project.ensure_guid(), log)
    if project.is_open:
        project.close()
    backups.wait_idle(30)


def _wait(job: service_mod.BackupJob) -> Backup:
    backup = job.future.result(timeout=30)
    assert backup is not None
    return backup


def _errors(env: Env) -> list[str]:
    return [r.event for r in env.log.get_records() if r.level == "error"]
