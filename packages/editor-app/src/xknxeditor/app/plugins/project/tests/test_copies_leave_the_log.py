"""Work on a copy of the project (suggested functions, the project for Home Assistant) leaves the
editor's log as it is: whoever creates a log service takes over what everybody logs."""

from __future__ import annotations

import logging
from pathlib import Path
from threading import Event

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.tests.device_snapshots_support import (
    _project,
    _service,
)


def test_the_editor_still_logs_after_work_on_a_copy(tmp_path: Path) -> None:
    catalog, path, _nodes = _project(tmp_path)
    project = _service(catalog)
    log = LogService()
    project.set_logger(Logger(log, "project"))
    project.open(path)
    snapshot = project.capture_model_snapshot()
    assert snapshot is not None
    log.take_new()

    snapshot.function_candidates(Event())
    # What is done to the copy is not told as done to the project.
    assert log.take_new() == []

    Logger(log, "app").info("still here")
    logging.getLogger("xknxeditor.download").warning("a download")
    assert [record.event for record in log.take_new()] == ["still here", "a download"]
    project.close()
