"""Home Assistant's telegrams rebuilt as the frames the monitors keep."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import pytest
from xknx.cemi import CEMIFrame
from xknx.dpt import DPTArray, DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress
from xknx.telegram.apci import GroupValueRead, GroupValueResponse, GroupValueWrite

from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService
from xknxeditor.app.plugins.monitor.tests.service_support import FakeConnection
from xknxeditor.home_assistant.telegrams import (
    link_info,
    telegram_frame,
)


def _telegram(**changes: Any) -> dict[str, Any]:
    return {
        "destination": "1/2/3",
        "source": "1.1.7",
        "telegramtype": "GroupValueWrite",
        "payload": 1,
        "direction": "Incoming",
        "timestamp": "2026-11-06T10:00:00.250000+01:00",
        **changes,
    }


@pytest.mark.parametrize(
    ("kind", "payload", "apci"),
    [
        ("GroupValueWrite", 1, GroupValueWrite(DPTBinary(1))),
        ("GroupValueResponse", [12, 34], GroupValueResponse(DPTArray((12, 34)))),
        ("GroupValueRead", None, GroupValueRead()),
    ],
)
def test_the_frame_of_a_telegram(kind: str, payload: Any, apci: Any) -> None:
    rebuilt = telegram_frame(_telegram(telegramtype=kind, payload=payload))
    assert rebuilt is not None
    raw, when = rebuilt
    data = CEMIFrame.from_knx(raw).data
    telegram = data.telegram()  # type: ignore[union-attr]
    assert telegram.destination_address == GroupAddress("1/2/3")
    assert telegram.source_address == IndividualAddress("1.1.7")
    assert telegram.payload == apci
    # Local time, as the monitors keep it.
    assert when.tzinfo is None
    assert when == datetime.fromisoformat(
        _telegram()["timestamp"]
    ).astimezone().replace(tzinfo=None)


def test_an_address_in_another_style() -> None:
    rebuilt = telegram_frame(_telegram(destination="1/515"))
    assert rebuilt is not None
    data = CEMIFrame.from_knx(rebuilt[0]).data
    assert data.telegram().destination_address == GroupAddress("1/2/3")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "changes",
    [
        # An undecodable Data Secure telegram has no payload.
        {"payload": None},
        {"payload": "text"},
        {"telegramtype": "MemoryRead"},
        {"destination": "not an address"},
        {"timestamp": "yesterday"},
        {"source": None},
        # Values no group telegram has.
        {"payload": 64},
        {"payload": -1},
        {"payload": [256]},
        {"payload": [-1]},
        {"payload": [0] * 300},
        # At the edge of what a date can be, in another time zone.
        {"timestamp": "0001-01-01T00:00:00+14:00"},
        {"timestamp": "9999-12-31T23:59:59-12:00"},
    ],
)
def test_a_telegram_that_cannot_be_rebuilt(changes: dict[str, Any]) -> None:
    assert telegram_frame(_telegram(**changes)) is None


def test_the_connection_named_in_recordings() -> None:
    routing = link_info({"type": "routing", "host": "224.0.23.12", "port": 3671})
    assert routing.name == "Home Assistant"
    assert routing.connector == "IpRouting"
    assert routing.host == "224.0.23.12"
    tunnel = link_info({"type": "tunneling", "host": "192.168.1.10"})
    assert tunnel.connector == "IpTunneling"
    assert tunnel.port == 3671
    assert link_info(None).connector == "IpTunneling"


@pytest.mark.parametrize("port", ["text", [], -1, 65536, float("inf"), True, None])
def test_a_port_that_is_none_is_the_usual_one(port: object) -> None:
    assert link_info({"type": "tunneling", "port": port}).port == 3671


@pytest.fixture(params=["Europe/Berlin", "UTC"])
def _time_zone(  # pyright: ignore[reportUnusedFunction]
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    monkeypatch.setenv("TZ", request.param)
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


# The hour from 2 to 3 comes twice in Berlin on the first day; the second one is an ordinary day.
_ACROSS_THE_HOUR = [
    [
        "2026-10-25T02:10:00+02:00",
        "2026-10-25T02:50:00.250000+02:00",
        "2026-10-25T02:05:00+01:00",
        "2026-10-25T01:30:00+00:00",
        "2026-10-25T03:00:00+01:00",
    ],
    [
        "2026-10-26T02:10:00+01:00",
        "2026-10-26T02:50:00.250000+01:00",
        "2026-10-26T03:05:00+01:00",
    ],
]


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="no tzset on Windows")
@pytest.mark.usefixtures("_time_zone")
@pytest.mark.parametrize("stamps", _ACROSS_THE_HOUR)
def test_telegrams_in_the_hour_repeated_when_summer_time_ends(
    stamps: list[str],
) -> None:
    moments = [datetime.fromisoformat(stamp).timestamp() for stamp in stamps]
    frames = [
        frame
        for index, stamp in enumerate(stamps)
        if (frame := telegram_frame(_telegram(timestamp=stamp, payload=index)))
    ]
    assert [when.timestamp() for _, when in frames] == moments
    assert all(when.tzinfo is None for _, when in frames)

    def recorded(service: MonitorService) -> list[tuple[float, int]]:
        return [(t.timestamp.timestamp(), t.payload.value) for t in service.telegrams()]

    expected = [(moment, index) for index, moment in enumerate(moments)]
    link = link_info(None)
    live = MonitorService(FakeConnection())  # type: ignore[arg-type]
    for index, (raw, when) in enumerate(frames):
        assert live.on_foreign_cemi(raw, when, link)
        latest = live.latest("1/2/3")
        assert latest is not None and latest.payload == DPTBinary(index)
    assert recorded(live) == expected
    # An older one does not replace the last value.
    live.on_foreign_cemi(*frames[0], link, log=False)
    latest = live.latest("1/2/3")
    assert latest is not None and latest.payload == DPTBinary(len(frames) - 1)

    history = MonitorService(FakeConnection())  # type: ignore[arg-type]
    assert history.load_foreign(reversed(frames), link) == len(frames)
    assert recorded(history) == expected
    assert history.channel(MonitorKind.GROUP).log.snapshot()[0].ticks == round(
        moments[0] * 10_000_000
    )
