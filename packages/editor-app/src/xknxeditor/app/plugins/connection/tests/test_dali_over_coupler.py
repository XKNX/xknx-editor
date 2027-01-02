"""The DALI and ABB i-bus operations stay within what the couplers on the way pass, as a download
does: a longer frame is lost, and the gateway seems not to answer."""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Generator
from concurrent.futures import Future
from typing import Any

import pytest

from xknxeditor.app.plugin_blob_readers.siemens_dali import download as siemens_download
from xknxeditor.app.plugins.connection import service as service_module
from xknxeditor.app.plugins.connection.tests._download_bus import DownloadBus
from xknxeditor.app.plugins.recover.tests._coupler_bus import LineCoupler
from xknxeditor.download.errors import DownloadError

GATEWAY = "1.2.5"
Operation = Callable[[Any], Coroutine[Any, Any, Any]]
Start = Callable[[DownloadBus, Operation], Future[Any] | None]


@pytest.fixture
def bus(monkeypatch: pytest.MonkeyPatch) -> Generator[DownloadBus]:
    bus = DownloadBus(monkeypatch, LineCoupler(55), GATEWAY)
    monkeypatch.setattr(
        service_module, "_siemens_dca_configuration", lambda *_args: None
    )
    yield bus
    bus.close()


def _dali(bus: DownloadBus, op: Operation) -> Future[Any] | None:
    return bus.connection.run_dali(
        bus.device(GATEWAY),
        lambda c: op(c.connection._prog),
        writes=False,
    )


def _siemens(bus: DownloadBus, op: Operation) -> Future[Any] | None:
    return bus.connection.run_siemens_dali(bus.device(GATEWAY), op)


def _siemens_configuration(bus: DownloadBus, op: Operation) -> Future[Any] | None:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            siemens_download, "program_configuration", lambda p, _config: op(p)
        )
        return bus.connection.run_siemens_dca_program(bus.device(GATEWAY), b"")


def _gira(bus: DownloadBus, op: Operation) -> Future[Any] | None:
    return bus.connection.run_gira_dali(bus.device(GATEWAY), op)


def _abb(bus: DownloadBus, op: Operation) -> Future[Any] | None:
    return bus.connection.run_abb_ibus(bus.device(GATEWAY), op)


_STARTS = pytest.mark.parametrize(
    "start", [_dali, _siemens, _siemens_configuration, _gira, _abb]
)


async def _length(programmer: Any) -> int:
    return programmer.max_apdu_length


@_STARTS
def test_the_frames_are_as_long_as_the_coupler_passes(
    bus: DownloadBus, start: Start
) -> None:
    assert bus.wait(start(bus, _length)) == 55
    # What it told is kept for the next operation.
    assert bus.wait(start(bus, _length)) == 55
    assert (bus.questions, bus.lost) == (1, 0)


@_STARTS
def test_the_coupler_is_asked_again_after_an_operation_that_failed(
    bus: DownloadBus, start: Start
) -> None:
    async def fail(_programmer: Any) -> None:
        raise DownloadError("no answer")

    with pytest.raises(DownloadError, match="no answer"):
        bus.wait(start(bus, fail))
    bus.coupler.passes = 40
    assert bus.wait(start(bus, _length)) == 40
    assert bus.questions == 2


@_STARTS
def test_without_a_coupler_in_the_project(bus: DownloadBus, start: Start) -> None:
    bus.connection.project_device = lambda _address: None
    assert bus.wait(start(bus, _length)) > 55
    assert bus.questions == 0
