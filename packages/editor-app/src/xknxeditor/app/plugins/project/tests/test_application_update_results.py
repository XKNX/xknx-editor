"""What the updates of application programs did can be read again while the project is open: newest
first, with the time and the devices, and whether each is undone."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import datetime
import os
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.application_update_defaults_support import (
    OLD,
    OLD_PROGRAM,
    application,
    project_with_device,
    target,
)
from xknxeditor.proj import ProjectService as CoreService


@pytest.fixture
def project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ProjectService]:
    """Two devices of the old application."""
    service = project_with_device(tmp_path, monkeypatch)
    old = application(OLD, 1)
    assert service.add_device("M-00FA_H-1-1_P-1", OLD_PROGRAM, "B", old)
    monkeypatch.setattr(
        service,
        "local_update_target",
        lambda d: target() if d.app is not None and d.app.id == OLD else None,
    )
    yield service
    service.close()


def _ids(project: ProjectService) -> tuple[int, int]:
    first, second = sorted(d.node_id for d in project.devices)
    return first, second


def _undone(project: ProjectService) -> list[bool]:
    return [r.undone for r in project.application_update_results()]


def test_the_newest_comes_first_with_its_time_and_devices(
    project: ProjectService,
) -> None:
    assert not project.has_application_update_results
    assert project.application_update_results() == ()
    first, second = _ids(project)
    before = datetime.datetime.now(datetime.UTC)
    one = project.update_applications([first])
    both = project.update_applications([first, second])
    assert project.has_application_update_results
    results = project.application_update_results()
    assert [r.made for r in results] == [both, one]
    assert [d.node_id for d in results[0].made.updated] == [second]
    assert [d.node_id for d in results[0].made.without_update] == [first]
    now = datetime.datetime.now(datetime.UTC)
    assert before <= results[1].time <= results[0].time <= now


def test_an_update_that_did_nothing_is_not_listed(project: ProjectService) -> None:
    first, second = _ids(project)
    assert project.update_applications([first, second], canceled=lambda: True).canceled
    assert project.application_update_results() == ()
    project.update_applications([first])
    # No newer version any more.
    project.update_applications([first])
    assert len(project.application_update_results()) == 1


def test_one_that_was_refused_is_listed_with_the_reason(
    project: ProjectService,
) -> None:
    first, _second = _ids(project)
    project.set_programming_guard(lambda _node: "it is being programmed")
    project.update_applications([first])
    project.set_programming_guard(lambda _node: None)
    (result,) = project.application_update_results()
    assert [d.reason for d in result.made.failed] == ["it is being programmed"]
    # There is nothing to undo.
    assert not result.undone
    assert project.undo()
    assert _undone(project) == [False]


def test_undo_marks_an_update_and_redo_brings_it_back(project: ProjectService) -> None:
    first, second = _ids(project)
    project.update_applications([first])
    start = project.cursor
    project.update_applications([second])
    end = project.cursor
    assert _undone(project) == [False, False]
    assert project.undo()
    assert _undone(project) == [True, False]
    assert project.undo()
    assert _undone(project) == [True, True]
    assert project.redo()
    assert _undone(project) == [True, False]
    project.jump_to(end)
    assert _undone(project) == [False, False]
    project.jump_to(start)
    assert _undone(project) == [True, False]


def test_an_update_whose_step_is_gone_stays_undone(project: ProjectService) -> None:
    first, _second = _ids(project)
    project.update_applications([first])
    step = project.cursor
    assert project.undo()
    # The next step gets the same id.
    project.update_applications([first])
    assert project.cursor == step
    assert _undone(project) == [False, True]


def test_save_as_keeps_them(project: ProjectService, tmp_path: Path) -> None:
    first, second = _ids(project)
    project.update_applications([first])
    project.update_applications([second])
    assert project.undo()
    before = project.application_update_results()
    assert project.save_as(tmp_path / "other.xknx") is not None
    assert project.application_update_results() == before
    assert _undone(project) == [True, False]
    assert project.undo()
    assert _undone(project) == [True, True]


def test_they_are_gone_once_a_project_is_opened(
    project: ProjectService, tmp_path: Path
) -> None:
    path = project.path
    assert path is not None
    project.update_applications(_ids(project))
    project.new(tmp_path / "other.xknx")
    assert not project.has_application_update_results
    # Nothing of them is in the project's file.
    project.open(path)
    assert project.application_update_results() == ()


def test_a_project_that_could_not_be_replaced_keeps_them(
    project: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.update_applications(_ids(project))
    before = project.application_update_results()
    backup = tmp_path / "backup.xknx"
    project.copy_to(backup)

    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("no")

    with monkeypatch.context() as patched:
        patched.setattr(CoreService, "carry_loaded_state", fail)
        with pytest.raises(RuntimeError):
            project.replace_with(backup, None)
    assert project.application_update_results() == before

    # The new project cannot be put in the place of the open one.
    assert project.path is not None
    replace = os.replace

    def refuse(src: Any, dst: Any) -> None:
        if ".new-" in str(src) and str(src).endswith(".tmp"):
            raise OSError("no")
        replace(src, dst)

    with monkeypatch.context() as patched:
        patched.setattr(os, "replace", refuse)
        with pytest.raises(OSError):
            project.new(project.path)
    assert project.application_update_results() == before


def test_they_stay_listed_while_another_thread_holds_the_project(
    project: ProjectService,
) -> None:
    project.update_applications(_ids(project))
    held, go_on = threading.Event(), threading.Event()

    def hold() -> None:
        with project._io_lock:
            held.set()
            go_on.wait(30)

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(30)
    try:
        assert _undone(project) == [False]
        assert project.has_application_update_results
    finally:
        go_on.set()
        thread.join(30)
