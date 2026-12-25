"""What the user is told when a change, or Save As, could not be written."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from editor_gui.main import KnxGuiApp
from editor_gui.plugins.base import Logger
from editor_gui.plugins.logger.service import LogService
from editor_gui.widgets.toasts import Toasts, log_toast
from xknxeditor.proj import ProjectWriteError, WriteProblem


def _app(**attributes: Any) -> Any:
    log = LogService()
    return SimpleNamespace(
        _log_service=log, _log=Logger(log, "app"), _toasts=Toasts(), **attributes
    )


def test_a_change_that_is_not_saved_is_told_once_while_it_shows() -> None:
    app = _app()
    error = ProjectWriteError(WriteProblem.FULL, "The disk is full.")
    error.__cause__ = sqlite3.OperationalError("database or disk is full")
    for _ in range(3):
        KnxGuiApp._show_not_saved(app, error)
    KnxGuiApp._show_not_saved(app, ProjectWriteError(WriteProblem.MOVED, "Moved."))

    assert [(t.text, t.level) for t in app._toasts.items] == [
        ("The disk is full.", "error"),
        ("Moved.", "error"),
    ]
    first, second = app._log_service.get_records()
    assert "database or disk is full" in first.payload["cause"]
    # In the log only: the toast is there already.
    for record in (first, second):
        assert (
            log_toast(record.level, record.plugin, record.event, record.payload) is None
        )


@pytest.mark.parametrize(
    "error", [OSError("no space"), sqlite3.OperationalError("disk is full")]
)
def test_a_failed_save_as_is_told(error: Exception) -> None:
    project = MagicMock(download_generation=1)
    project.save_as.side_effect = error
    app = _app(
        _project_service=project, _catalog_service=MagicMock(), _add_recent=MagicMock()
    )
    KnxGuiApp._do_save_as(app, "/somewhere/house.xknx", 1)

    (toast,) = app._toasts.items
    assert "/somewhere/house.xknx" in toast.text and str(error) in toast.text
    app._add_recent.assert_not_called()


def test_a_save_as_that_worked_is_told() -> None:
    project = MagicMock(is_untitled=False, download_generation=1)
    project.save_as.return_value = Path("/somewhere/house.xknx")
    app = _app(
        _project_service=project,
        _catalog_service=MagicMock(),
        _add_recent=MagicMock(),
        _flash_toast=MagicMock(),
    )
    KnxGuiApp._do_save_as(app, "/somewhere/house", 1)

    app._add_recent.assert_called_once_with(str(Path("/somewhere/house.xknx")))
    app._flash_toast.assert_called_once()


def test_a_write_protected_project_is_told_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _app(
        _mirror_notice=None,
        _read_only_notice="Write-protected.",
        _project_service=MagicMock(take_notices=list),
        _catalog_service=MagicMock(take_filled=lambda: None),
    )
    monkeypatch.setattr(app._toasts, "render", lambda: None)
    for _ in range(2):
        KnxGuiApp._render_toasts(app)
    assert [(t.text, t.level) for t in app._toasts.items] == [
        ("Write-protected.", "warning")
    ]
