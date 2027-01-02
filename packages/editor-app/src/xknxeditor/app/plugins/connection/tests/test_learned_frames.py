"""A download starts with the frame length earlier downloads over the same path found."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Coroutine
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from xknx.telegram import IndividualAddress

from xknxeditor.app import programming, settings
from xknxeditor.app.plugins.connection.service import ConnectionService, LinkInfo
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.preflight import PreflightReport
from xknxeditor.download.scope import DownloadScope


def _device(address: str) -> Any:
    return SimpleNamespace(
        individual_address=address,
        name="Heating actuator",
        app=SimpleNamespace(id="M-0083_A-0012-34-ABCD", program=None),
        download_plugin_required=False,
        factory_image=None,
        second_application=None,
    )


class _Editor:
    """Its downloads need 15 octets per memory service on line 1.1."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, link: LinkInfo | None) -> None:
        self.started: int | None = None
        self.tested: int | None = None
        self.fails = False
        # Whether the path to line 1.1 loses long frames.
        self.disturbed = True

        async def download(
            _xknx: object, device: Any, *_args: object, **options: Any
        ) -> DownloadResult:
            self.started = options["memory_service_count"]
            if self.fails:
                raise RuntimeError("failed")
            if self.disturbed and device.individual_address.startswith("1.1."):
                return DownloadResult(memory_service_count=15, longest_frame=18)
            return DownloadResult(longest_frame=239)

        async def test(*_args: object, **options: Any) -> PreflightReport:
            self.tested = options["memory_service_count"]
            return PreflightReport(segments=(), properties=())

        def run_now(coro: Coroutine[Any, Any, Any]) -> Future[Any]:
            future: Future[Any] = Future()
            try:
                future.set_result(asyncio.run(coro))
            except RuntimeError as error:
                future.set_exception(error)
            return future

        monkeypatch.setattr(programming, "download_device", download)
        monkeypatch.setattr(programming, "eval_device", test)
        self.service = ConnectionService()
        self.service._xknx = MagicMock(current_address=IndividualAddress("1.0.100"))  # pyright: ignore[reportPrivateUsage]
        self.service.link_info = link
        self.service.set_logger(MagicMock())
        monkeypatch.setattr(self.service, "run_async", run_now)

    def starts_with(self, address: str) -> int | None:
        self.service.program_device(cast(Any, _device(address)), DownloadScope.FULL)
        return self.started

    def tests_with(self, address: str) -> int | None:
        self.service.evaluate_device(cast(Any, _device(address)), DownloadScope.FULL)
        return self.tested


@pytest.fixture(autouse=True)
def _settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)


def _tunnel(host: str) -> LinkInfo:
    return LinkInfo("IP interface", host, 3671, "IpTunneling", "Udp")


def test_what_a_path_passes_is_learned_for_that_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = _Editor(monkeypatch, _tunnel("192.0.2.1"))
    assert [editor.starts_with("1.1.5") for _ in range(3)] == [None, None, 15]
    # Another device of the product on the same line is reached the same way.
    assert editor.starts_with("1.1.6") == 15
    assert editor.starts_with("1.2.5") is None
    editor.service.link_info = _tunnel("192.0.2.2")
    assert editor.starts_with("1.1.5") is None


def test_a_test_starts_as_the_download_does_and_learns_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = _Editor(monkeypatch, _tunnel("192.0.2.1"))
    for learned in (None, None, 15):
        assert editor.tests_with("1.1.5") == learned
        assert editor.starts_with("1.1.5") == learned
    assert editor.tests_with("1.2.5") is None


def test_couplers_and_the_line_of_the_interface_belong_to_the_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = _Editor(monkeypatch, _tunnel("192.0.2.1"))
    for _ in range(2):
        editor.starts_with("1.1.5")
    assert editor.starts_with("1.1.5") == 15
    # The project gets a coupler on the way.
    editor.service.project_device = lambda _address: cast(Any, object())
    assert editor.starts_with("1.1.5") is None
    editor.service.project_device = None
    assert editor.starts_with("1.1.5") == 15
    editor.service._xknx = MagicMock(current_address=IndividualAddress("1.2.100"))  # pyright: ignore[reportPrivateUsage]
    assert editor.starts_with("1.1.5") is None


def test_a_long_frame_that_gets_through_ends_the_suspicion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = _Editor(monkeypatch, _tunnel("192.0.2.1"))
    editor.starts_with("1.1.5")
    editor.disturbed = False
    editor.starts_with("1.1.5")
    editor.disturbed = True
    assert [editor.starts_with("1.1.5") for _ in range(2)] == [None, None]


def test_using_a_learned_limit_does_not_prolong_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = _Editor(monkeypatch, _tunnel("192.0.2.1"))
    for _ in range(2):
        editor.starts_with("1.1.5")
    learned = time.time()
    for days, expected in ((20, 15), (31, None)):
        now = learned + days * 24 * 3600
        monkeypatch.setattr(
            "xknxeditor.app.memory_cap_cache.time.time", lambda n=now: n
        )
        assert editor.starts_with("1.1.5") == expected


def test_a_usb_interface_is_known_by_its_name(monkeypatch: pytest.MonkeyPatch) -> None:
    editor = _Editor(monkeypatch, LinkInfo("USB interface", "/dev/1", 0, "Usb"))
    for _ in range(2):
        editor.starts_with("1.1.5")
    editor.service.link_info = LinkInfo("USB interface", "/dev/2", 0, "Usb")
    assert editor.starts_with("1.1.5") == 15


def test_a_failed_download_and_an_unknown_interface_teach_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor = _Editor(monkeypatch, _tunnel("192.0.2.1"))
    editor.fails = True
    for _ in range(3):
        assert editor.starts_with("1.1.5") is None
    editor.fails = False
    editor.service.link_info = None
    for _ in range(3):
        assert editor.starts_with("1.1.5") is None
