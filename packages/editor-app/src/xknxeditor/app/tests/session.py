"""Keep editor tests independent of the session log and previous operations."""

import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
import structlog

from xknxeditor.app import settings
from xknxeditor.app.log_file import set_session_log
from xknxeditor.catalog import take_damaged

set_session_log(open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115 - kept for the run


@pytest.fixture(autouse=True)
def own_log_output() -> Iterator[None]:
    """A ``LogService`` sends the log of the whole process to the ``sys.stdout`` it finds. With
    ``capsys`` that one is closed after the test, and the next test that logs would fail."""
    config = structlog.get_config()
    yield
    structlog.configure(**config)


@pytest.fixture(autouse=True)
def no_settings_problem_before(monkeypatch: pytest.MonkeyPatch) -> None:
    """A settings file an earlier test damaged would be told in the next one that shows toasts."""
    monkeypatch.setattr(settings, "_problems", [])
    monkeypatch.setattr(settings, "_told", set[tuple[str, Path]]())
    take_damaged()


@pytest.fixture(autouse=True)
def no_exit_failed_before() -> None:
    """What failed at the exit of an earlier test would be told at the next start of the app."""
    shutil.rmtree(settings.settings_file("exit_notes/any").parent, ignore_errors=True)


@pytest.fixture(autouse=True)
def no_tasks_of_other_tests() -> Iterator[None]:
    """A task a test never ends is not asked about at the exit in the next one."""
    from xknxeditor.app import running_tasks

    yield
    running_tasks._running.clear()  # pyright: ignore[reportPrivateUsage]
