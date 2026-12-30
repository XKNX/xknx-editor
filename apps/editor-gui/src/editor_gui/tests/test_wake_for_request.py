"""Work queued for the main thread starts an idle window's next frame, e.g. the end of a download,
which the next one waits for; the bus sees nothing of it."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.cemi import CEMIFrame, CEMIMessageCode
from xknx.telegram.address import IndividualAddress
from xknx.telegram.apci import IndividualAddressRead, IndividualAddressWrite

from editor_gui import web, window_title
from editor_gui.app.wiring import wake_for_request
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.project.program_queue import (
    OperationState,
    ProgramQueue,
    QueueItem,
)
from xknxeditor.app.runtime import RuntimeHooks, build_runtime
from xknxeditor.app.tests.waiting import wait_until
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod import MasterData


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    """Set when the window is woken."""
    woken = threading.Event()
    monkeypatch.setattr(web, "active_hub", None)
    patch_app_global(monkeypatch, "wake", woken.set)
    return woken


def test_a_request_wakes_the_idle_window(window: threading.Event) -> None:
    MainThreadExecutor(wake=wake_for_request).submit(lambda: None)
    assert window.is_set()


def test_a_request_wakes_the_browser_ui(
    window: threading.Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = threading.Event()
    monkeypatch.setattr(web, "active_hub", SimpleNamespace(wake=hub))
    MainThreadExecutor(wake=wake_for_request).submit(lambda: None)
    assert hub.is_set() and not window.is_set()


def test_without_a_window_there_is_nothing_to_wake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_window() -> int:
        raise RuntimeError("hello_imgui does not run")

    monkeypatch.setattr(window_title, "_window", no_window)
    window_title.wake()


def test_the_progress_of_a_download_does_not_wake_the_window(tmp_path: Any) -> None:
    # Up to ten times a second while memory is written; the window shows it as it did before.
    woken: list[str] = []
    runtime = build_runtime(
        tmp_path / "catalog.xknxcatalog",
        RuntimeHooks(
            wake=lambda: woken.append("progress"),
            wake_for_request=lambda: woken.append("request"),
        ),
        master=cast(MasterData, object()),
    )
    runtime.connection.wake_for_progress()
    assert woken == ["progress"]
    runtime.executor.submit(lambda: None)
    assert woken == ["progress", "request"]


def _program_two_devices(
    wake: Callable[[], None] | None, events: list[str]
) -> list[bytes]:
    """The frames two queued downloads send, started and finished through the main thread."""
    frames: list[bytes] = []
    xknx = XKNX()

    async def send_cemi(cemi: CEMIFrame) -> None:
        frames.append(cemi.to_knx())
        events.append("frame")
        cemi.code = CEMIMessageCode.L_DATA_CON
        xknx.cemi_handler.handle_cemi_frame(cemi)

    xknx.knxip_interface = cast(Any, SimpleNamespace(send_cemi=send_cemi))
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever)
    thread.start()

    async def download(node_id: int) -> None:
        send = xknx.management.broadcast.send
        await send(IndividualAddressRead())
        await send(IndividualAddressWrite(IndividualAddress(f"1.1.{node_id}")))

    def start(item: QueueItem) -> Future[Any]:
        return asyncio.run_coroutine_threadsafe(download(item.node_id), loop)

    executor = MainThreadExecutor(wake=wake)
    queue = ProgramQueue(is_busy=lambda: False, start=start, submit=executor.submit)
    items = [QueueItem(n, f"1.1.{n}", str(n), DownloadScope.FULL) for n in (1, 2)]
    try:
        for item in items:
            queue.enqueue(item)
        wait_until(
            lambda: all(item.state is OperationState.FINISHED for item in items),
            "the end of both downloads",
            step=executor.drain,
            pause=0.001,
        )
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join()
        loop.close()
    return frames


def test_waking_the_window_changes_nothing_on_the_bus() -> None:
    plain: list[str] = []
    events: list[str] = []
    frames = _program_two_devices(lambda: events.append("wake"), events)
    assert frames == _program_two_devices(None, plain)
    assert len(frames) == 4
    # Only once a download has sent everything. (The next one may start before the wake-up: a
    # frame that comes just then takes the work already.)
    wakes = [events[:n].count("frame") for n, e in enumerate(events) if e == "wake"]
    assert len(wakes) == 2 and wakes[0] >= 2 and wakes[1] == 4
