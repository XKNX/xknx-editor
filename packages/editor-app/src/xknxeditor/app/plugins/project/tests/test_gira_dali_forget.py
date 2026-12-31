"""A download asks before a Gira DALI gateway forgets lamps the project does not know."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from xknx import XKNX
from xknx.telegram import IndividualAddress

from xknxeditor.app import programming, programming_dali
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import QueueItem
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.programming import DeviceProgrammingError, download_device
from xknxeditor.app.programming_dali import devices_to_forget
from xknxeditor.dali.gira_codecs import encode_long_addresses
from xknxeditor.dali.gira_model import (
    PID_CONTROL_DEVICE_ADDRESSES,
    PID_EVG_ADDRESSES,
    UNASSIGNED_LONG_ADDRESS,
)
from xknxeditor.download import route
from xknxeditor.download.partial import FullDownloadDeclined
from xknxeditor.download.route import CouplerAnswer, KeptAnswers
from xknxeditor.download.scope import DownloadScope

from .gira_dali_support import _gateway_app, _PanelFakeProgrammer

_XKNX: Any = None


@pytest.fixture(name="gateway")
def _gateway(tmp_path: Path) -> Iterator[Device]:
    """A project with one lamp on the first line, 0x0BB930."""
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "gira.xknx")
    try:
        assert project.add_device("P", "HP", "Gira GW", _gateway_app(), address=5)
        (device,) = project.devices
        yield device
    finally:
        project.close()


class _Bus:
    """The gateway on the bus; both lines tell the same."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.gateway = _PanelFakeProgrammer()
        for (odx, pid), table in [*self.gateway._tables.items()]:
            self.gateway._tables[odx + 1, pid] = table
        self.error: Exception | None = None
        self.downloads: list[DownloadScope] = []

        async def session(
            _xknx: Any, _address: str, _security: Any, op: Any, **options: Any
        ) -> Any:
            assert options["app_id"]
            if self.error is not None:
                raise self.error
            return await op(self.gateway)

        async def download(*_args: Any, scope: DownloadScope, **_: Any) -> Any:
            self.downloads.append(scope)
            return SimpleNamespace(property_reads={})

        monkeypatch.setattr(programming_dali, "run_gira_dali_operation", session)
        monkeypatch.setattr(programming, "download", download)

    def knows(self, line: int, pid: int, *long_addresses: int) -> None:
        free = [UNASSIGNED_LONG_ADDRESS] * (64 - len(long_addresses))
        self.gateway._tables[11 + line, pid] = (
            encode_long_addresses([*long_addresses, *free]),
            3,
        )


@pytest.fixture(name="bus")
def _bus(monkeypatch: pytest.MonkeyPatch) -> _Bus:
    bus = _Bus(monkeypatch)
    bus.knows(0, PID_EVG_ADDRESSES, 0x0BB930)
    return bus


async def test_only_what_the_project_does_not_know_is_counted(
    gateway: Device, bus: _Bus
) -> None:
    assert await devices_to_forget(_XKNX, gateway, None) == 0
    # Another short address is no loss.
    bus.knows(0, PID_EVG_ADDRESSES, UNASSIGNED_LONG_ADDRESS, 0x0BB930)
    assert await devices_to_forget(_XKNX, gateway, None) == 0
    bus.knows(0, PID_EVG_ADDRESSES, 0x0BB930, 0x111111, 0x222222)
    bus.knows(0, PID_CONTROL_DEVICE_ADDRESSES, 0x333333)
    assert await devices_to_forget(_XKNX, gateway, None) == 3
    assert not bus.gateway.writes


async def test_a_gateway_that_does_not_tell_is_left_to_the_download(
    gateway: Device, bus: _Bus
) -> None:
    """A new one has another application or does not answer yet."""
    bus.error = ValueError("other application")
    assert await devices_to_forget(_XKNX, gateway, None) == 0
    bus.error = TimeoutError()
    assert await devices_to_forget(_XKNX, gateway, None) == 0


async def test_a_table_that_cannot_be_read_does_not_count_as_empty(
    gateway: Device, bus: _Bus
) -> None:
    del bus.gateway._tables[11, PID_CONTROL_DEVICE_ADDRESSES]
    assert await devices_to_forget(_XKNX, gateway, None) is None
    with pytest.raises(DeviceProgrammingError, match="did not tell all"):
        await download_device(_XKNX, gateway, DownloadScope.PARAMETERS)
    assert not bus.downloads
    # A number from the other tables would be too low.
    bus.knows(0, PID_EVG_ADDRESSES, 0x111111, 0x222222)
    assert await devices_to_forget(_XKNX, gateway, None) is None


@pytest.mark.parametrize(
    "scope",
    [
        DownloadScope.FULL,
        DownloadScope.APPLICATION,
        DownloadScope.PARAMETERS,
        DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION,
    ],
)
async def test_the_download_asks_first(
    gateway: Device, bus: _Bus, scope: DownloadScope
) -> None:
    bus.knows(0, PID_EVG_ADDRESSES, 0x0BB930, 0x111111)
    asked: list[int | None] = []

    def answer(yes: bool) -> Callable[[int | None], Awaitable[bool]]:
        async def confirm(count: int | None) -> bool:
            assert not bus.downloads
            asked.append(count)
            return yes

        return confirm

    with pytest.raises(FullDownloadDeclined):
        await download_device(_XKNX, gateway, scope, confirm_forget=answer(False))
    # Nobody to ask: as an MCP client without the editor's operations queue.
    with pytest.raises(DeviceProgrammingError, match="does not know: 1"):
        await download_device(_XKNX, gateway, scope)
    assert not bus.downloads
    await download_device(_XKNX, gateway, scope, confirm_forget=answer(True))
    assert (bus.downloads, asked) == ([scope], [1, 1])


async def test_the_couplers_are_asked_again_when_the_tables_were_not_read(
    gateway: Device, bus: _Bus, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One may pass shorter frames than it told before."""
    asked = 0

    async def ask(*_: Any) -> CouplerAnswer:
        nonlocal asked
        asked += 1
        return CouplerAnswer(254, reached=True)

    monkeypatch.setattr(route, "ask_coupler", ask)
    del bus.gateway._tables[11, PID_EVG_ADDRESSES]
    kept = KeptAnswers()

    async def no(_count: int | None) -> bool:
        return False

    for _ in range(2):
        with pytest.raises(FullDownloadDeclined):
            await download_device(
                XKNX(),
                gateway,
                DownloadScope.PARAMETERS,
                route_couplers=[IndividualAddress("1.1.0")],
                coupler_answers=kept,
                confirm_forget=no,
            )
    assert asked == 2 and not bus.downloads


async def test_a_download_that_forgets_nothing_does_not_ask(
    gateway: Device, bus: _Bus
) -> None:
    await download_device(_XKNX, gateway, DownloadScope.PARAMETERS)
    # The group communication leaves the tables of the lines alone, an unload is meant to
    # clear them.
    bus.knows(0, PID_EVG_ADDRESSES, 0x111111)
    for scope in (DownloadScope.GROUP_COMMUNICATION, DownloadScope.UNLOAD):
        await download_device(_XKNX, gateway, scope)
    assert len(bus.downloads) == 3


async def test_the_question_tells_what_is_forgotten() -> None:
    plugin: Any = SimpleNamespace(
        _api=SimpleNamespace(log=SimpleNamespace(info=lambda *_, **__: None)),
        _resume_queue=lambda: None,
    )
    plugin._confirm_full_download = lambda item, reason: (
        OperationsService._confirm_full_download(plugin, item, reason)
    )
    item = QueueItem(1, "1.1.5", "Gira GW", DownloadScope.PARAMETERS)
    ask = asyncio.ensure_future(OperationsService._confirm_forget(plugin, item, 2))
    for _ in range(10):
        await asyncio.sleep(0)
    question = item.open_overwrite_question
    assert question is not None and item.devices_to_forget == 2
    question.set_result(True)
    assert await ask is True
    assert (item.devices_to_forget, item.open_overwrite_question) == (0, None)
