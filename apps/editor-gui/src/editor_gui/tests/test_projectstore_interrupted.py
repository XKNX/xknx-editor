"""What the user sees when an export into the ETS project store was interrupted or cannot go on."""

from __future__ import annotations

import errno
import os
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from editor_gui.app.knxproj_export import KnxprojExportMixin, _failure_reason
from editor_gui.strings import S
from xknxeditor.proj.core.project_store_exchange import (
    ProjectFolderInUse,
    ProjectInTwoPlaces,
    ProjectNotPutBack,
)

PID = "P-0001"


@pytest.fixture
def app() -> Any:
    return SimpleNamespace(
        _project_service=SimpleNamespace(pid=PID),
        _projectstore_confirm=None,
        _export_to_ets6_projectstore=Mock(),
        _show_export_failure=Mock(),
        _log=Mock(),
    )


def _interrupted(store: Path) -> Path:
    old = store / f".{PID}.xknxtmp" / "old"
    old.mkdir(parents=True)
    (old / "P").write_bytes(b"project")
    (old.parent / "new").mkdir()
    return old


def test_an_interrupted_project_is_back_before_the_question(
    app: Any, tmp_path: Path
) -> None:
    _interrupted(tmp_path)
    KnxprojExportMixin._choose_projectstore_folder(app, tmp_path, "guid", 1)
    # Without it the project would be replaced without a question.
    assert app._projectstore_confirm == (tmp_path, "guid", 1)
    app._export_to_ets6_projectstore.assert_not_called()
    assert (tmp_path / PID / "P").read_bytes() == b"project"


def test_a_store_without_the_project_is_exported_to_at_once(
    app: Any, tmp_path: Path
) -> None:
    KnxprojExportMixin._choose_projectstore_folder(app, tmp_path, "guid", 1)
    app._export_to_ets6_projectstore.assert_called_once_with(
        tmp_path, "guid", 1, create_copy=False
    )
    assert app._projectstore_confirm is None


def test_a_project_that_cannot_be_put_back_stops_the_export(
    app: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = _interrupted(tmp_path)

    def refuse(*_: object) -> None:
        raise OSError(errno.EIO, "made-up failure")

    monkeypatch.setattr(os, "rename", refuse)
    KnxprojExportMixin._choose_projectstore_folder(app, tmp_path, "guid", 1)
    app._show_export_failure.assert_called_once_with(
        str(tmp_path), S.PROJECTSTORE_NOT_PUT_BACK.format(folder=old)
    )
    app._export_to_ets6_projectstore.assert_not_called()
    assert app._projectstore_confirm is None


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (ProjectFolderInUse, lambda: S.PROJECTSTORE_IN_USE),
        (ProjectNotPutBack, lambda: S.PROJECTSTORE_NOT_PUT_BACK),
        (ProjectInTwoPlaces, lambda: S.PROJECTSTORE_IN_TWO_PLACES),
    ],
)
def test_the_window_names_the_folder(
    error: Callable[[Path], Exception], text: Callable[[], str]
) -> None:
    folder = Path("store") / PID
    reason = _failure_reason(error(folder))
    assert reason == text().format(folder=folder)
    assert str(folder) in reason
