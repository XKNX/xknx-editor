"""The project file knows of a download while it runs, whatever else happens to the project
meanwhile. With the real project and operations services; only the bus is missing."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from xknxeditor.app.identifying import Identifying
from xknxeditor.app.plugins.base import Logger, PluginAPI
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP, OperationState
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.scope import DownloadScope


@dataclass
class _Editor:
    project: ProjectService
    operations: OperationsService
    connection: Mock
    node: int

    def start(self, scope: DownloadScope) -> Future[Any]:
        future: Future[Any] = Future()
        self.connection.program_device.return_value = future
        assert self.operations.enqueue_program(self.node, scope, origin=ORIGIN_MCP)
        self.connection.program_device.assert_called()
        return future

    def finish(self, future: Future[Any]) -> OperationState:
        future.set_result(DownloadResult())
        self.operations.tick()
        return self.operations.program_queue.history[0].state

    def reopen(self) -> set[str]:
        """What the project says is to be loaded after opening it again."""
        path = self.project.path
        assert path is not None
        self.project.open(path)
        return self.pending()

    def pending(self) -> set[str]:
        return set(self.project.pending_downloads().get(self.node, ()))


@pytest.fixture
def editor(tmp_path: Path) -> Iterator[_Editor]:
    """An editor with a project whose device is loaded completely."""
    from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
        _project_with_device,
    )

    _, project, _ = _project_with_device(tmp_path)
    project.set_logger(Logger(LogService(), "project"))
    node = project.devices[0].node_id
    project.record_download(node, "full", b"\x00\xfa\x01\x02\x03\x04")
    connection = Mock(identifying=Identifying())
    connection.busy_for_queue.return_value = False
    connection.take_refusal.return_value = None
    connection.take_ended_operations.return_value = []
    connection.connection_label.return_value = "USB"
    connection.find_device_ip.return_value = None
    connection.stop_programming_led.return_value = None
    api = PluginAPI(1, project, Mock(), connection, Mock())
    yield _Editor(project, OperationsService(api), connection, node)
    project.close()


@pytest.mark.parametrize(
    "scope",
    [
        DownloadScope.PARAMETERS,
        DownloadScope.GROUP_COMMUNICATION,
        DownloadScope.FULL,
    ],
)
def test_a_project_saved_as_another_file_keeps_its_running_download(
    editor: _Editor, tmp_path: Path, scope: DownloadScope
) -> None:
    future = editor.start(scope)
    editor.project.save_as(tmp_path / "other.xknx")
    assert editor.pending() == set()
    assert editor.finish(future) is OperationState.FINISHED
    assert editor.pending() == editor.reopen() == set()


def test_a_backup_made_during_a_download_does_not_take_it_for_cut_off(
    editor: _Editor, tmp_path: Path
) -> None:
    """The open project knows how it ended."""
    future = editor.start(DownloadScope.FULL)
    backup = tmp_path / "backup.xknx"
    editor.project.copy_to(backup)
    editor.finish(future)
    editor.project.replace_with(backup, None)
    assert editor.pending() == editor.reopen() == set()


def test_an_unload_that_could_not_be_recorded_is_not_forgotten(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    future = editor.start(DownloadScope.UNLOAD)
    with monkeypatch.context() as patch:
        failing = Mock(side_effect=OSError("disk full"))
        patch.setattr(editor.project, "record_download", failing)
        assert editor.finish(future) is OperationState.FAILED
    assert "application_program" in editor.reopen()


def test_a_download_leaves_the_list_of_group_addresses_alone(editor: _Editor) -> None:
    """Reading it again takes long in a large project."""
    core = editor.project._svc  # pyright: ignore[reportPrivateUsage]
    pid = editor.project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    # The first one creates the table it is noted in, which counts once.
    editor.finish(editor.start(DownloadScope.FULL))
    before = core.address_writes(pid)
    editor.finish(editor.start(DownloadScope.FULL))
    assert core.address_writes(pid) == before
