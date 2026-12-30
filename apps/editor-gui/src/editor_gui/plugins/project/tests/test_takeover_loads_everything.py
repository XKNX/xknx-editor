"""A download of a part of the application that finds another device at the address loads
everything into it after a Yes. Tested with a real project."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from editor_gui.plugins.project.tests.coupler_table_outdated_support import _link_both
from editor_gui.plugins.project.tests.filter_table_unloaded_devices_support import (
    _device,
    lines,
    reopen,
)
from editor_gui.plugins.project.tests.ip_settings_service_support import (
    _fixture,
    _ip_device,
)
from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.identifying import Identifying
from xknxeditor.app.plugins.base import Logger, PluginAPI
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _TwoLines,
)
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import (
    DownloadError,
    PartialDownloadError,
    SerialNumberDeclined,
    SerialNumberTakenOver,
)
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod.application import parse_application_xml

__all__ = ["lines", "reopen"]

_STORED = bytes.fromhex("00FA0A0B0C0D")
_FOUND = bytes.fromhex("00FA12345678")
_PARTS = ("application_program", "parameters", "group_communication", "medium_config")


class _Bus:
    """The operations of a real ``project``; each download ends as the test says."""

    def __init__(self, project: ProjectService) -> None:
        self.project = project
        self.downloads: list[Future[Any]] = []
        self.connection = Mock(identifying=Identifying())
        self.connection.busy_for_queue.return_value = False
        self.connection.take_refusal.return_value = None
        self.connection.take_ended_operations.return_value = []
        self.connection.connection_label.return_value = "USB"
        self.connection.has_key.return_value = True
        self.connection.program_device.side_effect = self._program
        self.operations = OperationsService(
            PluginAPI(1, project, Mock(), self.connection, Mock())
        )

    def _program(self, *_args: Any, **_kwargs: Any) -> Future[Any]:
        self.downloads.append(Future())
        return self.downloads[-1]

    def start(self, node_id: int, scope: DownloadScope) -> Any:
        item = self.operations.enqueue_program(node_id, scope, origin=ORIGIN_MCP)
        assert item is not None
        return item

    def end(self, result: object) -> None:
        """The running download ends with ``result``, or fails with it."""
        future = self.downloads[-1]
        if isinstance(result, BaseException):
            future.set_exception(result)
        else:
            future.set_result(result)
        self.operations.tick()
        self.operations.tick()

    @property
    def scopes(self) -> list[DownloadScope]:
        return [c.args[1] for c in self.connection.program_device.call_args_list]

    def options(self, index: int) -> dict[str, Any]:
        return self.connection.program_device.call_args_list[index].kwargs


def _serial_known(project: ProjectService, node_id: int) -> None:
    project.set_device_commissioning(node_id, serial_number=serial_to_project(_STORED))


def _pending(project: ProjectService, node_id: int) -> tuple[str, ...]:
    return tuple(project.pending_downloads().get(node_id, ()))


def test_a_coupler_with_an_outdated_table_gets_everything(
    lines: _TwoLines, reopen: Callable[..., ProjectService]
) -> None:
    project = reopen()
    _serial_known(project, lines.coupler)
    _link_both(project, lines, "1/0/9")
    bus = _Bus(project)
    bus.start(lines.coupler, DownloadScope.PARTIAL)
    bus.end(SerialNumberTakenOver(_FOUND, has_address=True))
    assert bus.scopes == [DownloadScope.GROUP_COMMUNICATION, DownloadScope.APPLICATION]
    # The second one compares with the number taken over, so it does not ask again.
    assert [bus.options(i)["project_serial_number"] for i in (0, 1)] == [
        _STORED,
        _FOUND,
    ]
    communication = project.group_communication_for(_device(project, lines.coupler))
    written = bus.connection.program_device.call_args.args[2]
    assert communication is not None and communication.filter_table is not None
    assert written.filter_table == communication.filter_table
    # Until it is loaded, nothing in the other device counts as the project's but the address.
    assert _pending(project, lines.coupler) == _PARTS
    bus.end(DownloadResult())
    assert _pending(project, lines.coupler) == ()
    assert len(bus.downloads) == 2


def test_an_ip_device_gets_its_ip_settings_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "p.xknx")
    app = parse_application_xml(_fixture().read_bytes(), "M-00FA")[0]
    node_id = _ip_device(project, app, monkeypatch)
    project.record_download(node_id, "full")
    _serial_known(project, node_id)
    bus = _Bus(project)
    bus.start(node_id, DownloadScope.PARAMETERS)
    bus.end(SerialNumberTakenOver(_FOUND, has_address=True))
    assert bus.scopes == [DownloadScope.PARAMETERS, DownloadScope.APPLICATION]
    assert bus.options(0)["ip_config"] is None
    assert bus.options(1)["ip_config"] is not None
    assert "medium_config" in _pending(project, node_id)
    bus.end(DownloadResult())
    assert _pending(project, node_id) == ()
    project.close()


@pytest.mark.parametrize("ended", ["failed", "failed while writing", "canceled"])
def test_what_is_not_in_the_other_device_shows_as_not_loaded(
    lines: _TwoLines, reopen: Callable[..., ProjectService], ended: str
) -> None:
    project = reopen()
    _serial_known(project, lines.inside)
    bus = _Bus(project)
    bus.start(lines.inside, DownloadScope.PARAMETERS)
    bus.end(SerialNumberTakenOver(_FOUND, has_address=True))
    if ended == "canceled":
        (again,) = bus.operations.program_queue.active
        bus.operations.cancel(again)
        bus.operations.tick()
    else:
        bus.end(
            DownloadError("lost") if ended == "failed" else PartialDownloadError("lost")
        )
    assert _pending(project, lines.inside) == _PARTS
    assert bus.scopes == [DownloadScope.PARAMETERS, DownloadScope.APPLICATION]
    # The next one loads it completely.
    parts = project.download_parts(lines.inside, DownloadScope.PARTIAL)
    assert parts.scope is DownloadScope.APPLICATION


def test_after_a_no_the_project_stays_as_it_is(
    lines: _TwoLines, reopen: Callable[..., ProjectService]
) -> None:
    project = reopen()
    _serial_known(project, lines.inside)
    bus = _Bus(project)
    item = bus.start(lines.inside, DownloadScope.PARAMETERS)
    bus.end(SerialNumberDeclined("not taken over"))
    assert bus.scopes == [DownloadScope.PARAMETERS]
    assert _pending(project, lines.inside) == ()
    assert bus.operations.project_serial(lines.inside) == _STORED
    assert S.SCOPE_APPLICATION not in (item.message or "")
