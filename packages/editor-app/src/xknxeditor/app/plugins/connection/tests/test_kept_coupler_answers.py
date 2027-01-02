"""What a coupler told it passes is kept for the next downloads and tests (issue #2004)."""

from __future__ import annotations

from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import pytest
from xknx import XKNX
from xknx.telegram import IndividualAddress

import xknxeditor.app.programming as programming
from xknxeditor.app.plugins.connection.tests._download_bus import COUPLER, DownloadBus
from xknxeditor.app.plugins.project.program_queue import OperationState, ProgramQueue
from xknxeditor.app.plugins.recover.tests._coupler_bus import LineCoupler
from xknxeditor.app.runtime import RuntimeHooks, build_runtime
from xknxeditor.download import route
from xknxeditor.download.communication_path import (
    Coupler,
    Installation,
    release_installation,
    set_installation,
)
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.route import CouplerAnswer, KeptAnswers
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod import MasterData

FIRST, SECOND, THIRD = "1.2.5", "1.2.6", "1.2.7"


@pytest.fixture
def bus(monkeypatch: pytest.MonkeyPatch) -> Generator[DownloadBus]:
    bus = DownloadBus(monkeypatch, LineCoupler(55), FIRST, SECOND, THIRD)
    yield bus
    bus.close()


def test_two_downloads_in_a_row_ask_the_coupler_once(
    bus: DownloadBus, monkeypatch: pytest.MonkeyPatch
) -> None:
    bus.run(FIRST)
    bus.run(SECOND)
    assert (bus.questions, bus.lost) == (1, 0)
    # The second one is the same as when the coupler is asked for it.
    asked = DownloadBus(monkeypatch, LineCoupler(55), SECOND)
    try:
        asked.run(SECOND)
    finally:
        asked.close()
    assert asked.questions == 1
    assert bus.sent_to(SECOND) == asked.sent_to(SECOND)
    assert bus.memories[SECOND].state() == asked.memories[SECOND].state()


def test_a_test_uses_what_a_download_was_told_and_the_other_way_round(
    bus: DownloadBus,
) -> None:
    bus.run(FIRST)
    bus.run(FIRST, SECOND, test=True)
    bus.run(THIRD)
    assert (bus.questions, bus.lost) == (1, 0)


def _reconnect(bus: DownloadBus) -> None:
    bus.connection.set_connection(None, None)
    bus.connection.set_connection(bus.xknx, bus.clock)
    bus.connection.interface_max_apdu_length = 254


def _interrupt(bus: DownloadBus) -> None:
    bus.connection.dispatch_link_state(False)
    bus.connection.dispatch_link_state(True)


def _operation(
    start: Callable[[DownloadBus], Any],
) -> Callable[[DownloadBus], None]:
    """``start`` it and wait for its end. Whether it succeeds does not matter: what it did to the
    coupler until it failed is not known."""

    def run(bus: DownloadBus) -> None:
        future = start(bus)
        assert future is not None
        try:
            bus.wait(future)
        except Exception:
            assert future.exception() is not None

    return run


@pytest.mark.parametrize(
    "happens",
    [
        pytest.param(_reconnect, id="connection ended"),
        pytest.param(_interrupt, id="connection interrupted"),
        pytest.param(
            _operation(
                lambda bus: bus.connection.program_device(
                    bus.device(COUPLER), DownloadScope.FULL
                )
            ),
            id="coupler downloaded",
        ),
        pytest.param(
            _operation(lambda bus: bus.connection.restart_device(bus.device(COUPLER))),
            id="coupler restarted",
        ),
        pytest.param(
            _operation(
                lambda bus: bus.connection.master_reset_device(bus.device(COUPLER), 2)
            ),
            id="coupler reset",
        ),
        pytest.param(
            _operation(
                lambda bus: bus.connection.program_device(
                    bus.device("1.3.0"),
                    DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS,
                    current_address=COUPLER,
                )
            ),
            id="coupler got another address",
        ),
        pytest.param(
            _operation(
                lambda bus: bus.connection.program_device(
                    bus.device(COUPLER), DownloadScope.INDIVIDUAL_ADDRESS
                )
            ),
            id="another device got its address",
        ),
    ],
)
def test_the_coupler_is_asked_again_after(
    bus: DownloadBus, happens: Callable[[DownloadBus], None]
) -> None:
    bus.run(FIRST)
    happens(bus)
    before = bus.questions
    bus.run(SECOND, THIRD)
    assert bus.questions == before + 1


@pytest.mark.parametrize(
    "happens",
    [
        pytest.param(
            _operation(lambda bus: bus.connection.restart_device(bus.device(THIRD))),
            id="another device restarted",
        ),
        pytest.param(
            _operation(
                lambda bus: bus.connection.evaluate_device(
                    bus.device(COUPLER), DownloadScope.FULL
                )
            ),
            id="coupler tested",
        ),
    ],
)
def test_the_coupler_is_not_asked_again_after(
    bus: DownloadBus, happens: Callable[[DownloadBus], None]
) -> None:
    bus.run(FIRST)
    happens(bus)
    before = bus.questions
    bus.run(SECOND)
    assert bus.questions == before


@pytest.mark.parametrize("test", [False, True])
def test_the_coupler_is_asked_again_once_a_long_frame_was_lost(
    bus: DownloadBus, test: bool
) -> None:
    bus.run(FIRST)
    # Replaced by one that passes less, which nothing tells the editor.
    bus.coupler = LineCoupler(40)
    bus.run(SECOND, test=test)
    assert bus.questions == 1
    lost = bus.lost
    assert lost > 0
    bus.run(THIRD, FIRST)
    assert (bus.questions, bus.lost) == (2, lost)


@pytest.mark.parametrize("test", [False, True])
@pytest.mark.parametrize(
    ("before", "after", "by_type", "size"),
    [
        # The write to the object by its type is too long for the new coupler and is lost. With one
        # element it does not count as a lost long frame. By the index it would fit.
        pytest.param(254, 15, True, 8, id="254 to 15"),
        # Refused before anything is sent: it does not fit what the coupler told.
        pytest.param(15, 254, False, 20, id="15 to 254"),
    ],
)
def test_only_one_device_fails_after_the_coupler_was_replaced(
    bus: DownloadBus, before: int, after: int, by_type: bool, size: int, test: bool
) -> None:
    bus.add_writing_a_property(bytes(range(size)), SECOND, THIRD, by_type=by_type)
    bus.coupler = LineCoupler(before)
    bus.run(FIRST)
    bus.coupler = LineCoupler(after)
    failed, passed = bus.run_to_end(SECOND, THIRD, test=test)
    assert failed.state is OperationState.FAILED
    assert passed.state is OperationState.FINISHED, passed.message
    assert bus.questions == 2


@pytest.mark.parametrize("test", [False, True])
def test_only_one_device_fails_after_a_disturbed_question(
    bus: DownloadBus, test: bool
) -> None:
    bus.add_writing_a_property(bytes(range(8)), SECOND, THIRD, by_type=True)
    # The first question gets no answer, the next one does.
    couplers = iter([LineCoupler(15, there=False), LineCoupler(15)])

    def next_coupler() -> None:
        bus.coupler = next(couplers)

    bus.on_question = next_coupler
    failed, passed = bus.run_to_end(SECOND, THIRD, test=test)
    assert failed.state is OperationState.FAILED
    assert passed.state is OperationState.FINISHED, passed.message
    assert bus.questions == 2


def test_the_coupler_is_not_asked_again_after_a_device_nobody_took_the_connection_of(
    bus: DownloadBus,
) -> None:
    bus.run(FIRST)
    bus.not_taken.add("1.2.9")
    absent, passed = bus.run_to_end("1.2.9", SECOND, test=True)
    assert absent.state is OperationState.FAILED
    assert passed.state is OperationState.FINISHED, passed.message
    assert bus.questions == 1


@pytest.mark.parametrize(
    "silent",
    [LineCoupler(254, there=False), LineCoupler(254, tells=False)],
    ids=["nobody there", "does not tell"],
)
def test_a_failed_question_is_kept_for_the_waiting_devices_only(
    bus: DownloadBus, silent: LineCoupler
) -> None:
    bus.coupler = silent
    bus.run(FIRST, SECOND, THIRD)
    assert bus.questions == 1
    # The next queue asks again, and now the coupler tells it.
    bus.coupler = LineCoupler(55)
    bus.run(FIRST, SECOND)
    bus.run(THIRD)
    assert (bus.questions, bus.lost) == (2, 0)


def test_a_failed_question_is_not_kept_without_a_queue(bus: DownloadBus) -> None:
    # As over MCP without a window.
    bus.coupler = LineCoupler(254, tells=False)
    for address in (FIRST, SECOND):
        bus.wait(bus.connection.program_device(bus.device(address), DownloadScope.FULL))
    assert bus.questions == 2


def test_an_answer_from_before_an_interruption_is_not_kept(bus: DownloadBus) -> None:
    bus.on_question = lambda: _interrupt(bus)
    bus.run(FIRST)
    bus.on_question = lambda: None
    bus.run(SECOND)
    bus.run(THIRD)
    assert bus.questions == 2


def test_the_editors_queue_keeps_a_failed_question(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    runtime = build_runtime(
        tmp_path / "catalog.xknxcatalog", RuntimeHooks(), master=MasterData(None)
    )
    answers, queue = (
        runtime.connection.coupler_answers,
        runtime.operations.program_queue,
    )
    assert not answers.keep_failed()
    monkeypatch.setattr(ProgramQueue, "waiting_count", 1)
    assert answers.keep_failed()
    assert queue.on_empty == answers.forget_failed


async def test_a_coupler_is_asked_again_once_its_keys_have_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coupler, xknx = IndividualAddress(COUPLER), XKNX()
    told = iter([55, 128, 254])

    async def ask(*_: Any) -> CouplerAnswer:
        return CouplerAnswer(next(told), reached=True)

    async def limit() -> int | None:
        return await programming._route_limited(xknx, [coupler], 254, kept)  # pyright: ignore[reportPrivateUsage]

    def key(value: int | None) -> None:
        security = (
            DeviceSecurity(coupler, bytes([value] * 16)) if value is not None else None
        )
        set_installation(
            xknx, Installation({coupler: Coupler(coupler, security=security)})
        )

    monkeypatch.setattr(route, "ask_coupler", ask)
    kept = KeptAnswers()
    try:
        key(None)
        assert [await limit(), await limit()] == [55, 55]
        key(1)
        assert [await limit(), await limit()] == [128, 128]
        # Built anew before each operation, with the same key.
        key(1)
        assert await limit() == 128
        key(2)
        assert [await limit(), await limit()] == [254, 254]
    finally:
        release_installation(xknx)
