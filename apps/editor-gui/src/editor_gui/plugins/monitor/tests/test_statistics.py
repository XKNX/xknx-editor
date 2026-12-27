"""The Monitor Statistics aggregation: counts per source/destination, ranking, rate, and a
headless render of the Statistics tab."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import DeviceDescriptorRead, GroupValueWrite

from editor_gui.plugins.monitor.statistics_view import StatisticsView
from xknxeditor.app.plugins.monitor.formatting import (
    DeviceEntry,
    GroupAddressEntry,
    ProjectIndex,
)
from xknxeditor.app.plugins.monitor.records import (
    TICKS_PER_SECOND,
    Missing,
    MonitorRecord,
    RawSample,
    RecordKind,
)
from xknxeditor.app.plugins.monitor.statistics import compute, compute_snapshot


def _raw(
    code: CEMIMessageCode, destination: object, payload: object, src: str
) -> bytes:
    telegram = Telegram(destination_address=destination, payload=payload)
    data = CEMILData.init_from_telegram(telegram, src_addr=IndividualAddress(src))
    return CEMIFrame(code=code, data=data).to_knx()


def _group(src: str, dst: str, *, ticks: int) -> MonitorRecord:
    raw = _raw(
        CEMIMessageCode.L_DATA_IND,
        GroupAddress(dst),
        GroupValueWrite(DPTBinary(1)),
        src,
    )
    return MonitorRecord(kind=RecordKind.TELEGRAM, ticks=ticks, raw=raw)


def _index() -> ProjectIndex:
    index = ProjectIndex()
    index.devices[IndividualAddress("1.1.1").raw] = DeviceEntry(
        name="Switch", description="Hallway"
    )
    index.group_addresses[GroupAddress("1/2/3").raw] = GroupAddressEntry(
        address="1/2/3", name="Light On", description="Ceiling"
    )
    return index


@pytest.mark.parametrize("print_during_snapshot", [False, True])
def test_panel_after_mcp_sample(
    monkeypatch: pytest.MonkeyPatch, print_during_snapshot: bool
) -> None:
    record = _group("1.1.1", "1/2/3", ticks=1)
    if print_during_snapshot:
        # Force the print worker's frame read between the cache check and the
        # assignment of the new raw sample, without depending on thread timing.
        init = RawSample.__init__

        def init_while_printing(sample: RawSample, ticks: int, raw: bytes) -> None:
            assert record.frame is not None
            init(sample, ticks, raw)

        monkeypatch.setattr(RawSample, "__init__", init_while_printing)

    sample = record.statistics_sample()
    assert sample is not None
    snapshot = compute_snapshot([sample], _index())
    assert snapshot.total == 1
    assert compute([record], _index()) == snapshot
    assert record.frame is not None
    assert compute([record], _index()) == snapshot


def test_compute_counts_and_ranks() -> None:
    records = [
        _group("1.1.1", "1/2/3", ticks=0),
        _group("1.1.1", "1/2/3", ticks=1 * TICKS_PER_SECOND),
        _group("1.1.1", "1/2/4", ticks=2 * TICKS_PER_SECOND),
        _group("1.1.2", "1/2/3", ticks=3 * TICKS_PER_SECOND),
    ]
    stats = compute(records, _index())

    assert stats.total == 4
    # Sources ranked by count: 1.1.1 (3) before 1.1.2 (1); names/descriptions resolved.
    assert [(s.address, s.count) for s in stats.sources] == [("1.1.1", 3), ("1.1.2", 1)]
    top = stats.sources[0]
    assert (top.name, top.description) == ("Switch", "Hallway")
    assert stats.sources[1].name == ""  # unknown device: empty name and description
    # Destinations ranked: 1/2/3 (3) before 1/2/4 (1).
    assert [(d.address, d.count) for d in stats.destinations] == [
        ("1/2/3", 3),
        ("1/2/4", 1),
    ]
    assert (stats.destinations[0].name, stats.destinations[0].description) == (
        "Light On",
        "Ceiling",
    )


def test_compute_rate_over_span() -> None:
    # 4 telegrams spanning 3 seconds -> 4 / 3 * 60 = 80 per minute.
    records = [_group("1.1.1", "1/2/3", ticks=i * TICKS_PER_SECOND) for i in range(4)]
    stats = compute(records, ProjectIndex())
    assert stats.span_seconds == pytest.approx(3.0)
    assert stats.per_minute == pytest.approx(80.0)


def test_compute_peak_minute() -> None:
    minute = TICKS_PER_SECOND * 60
    # Minute 0: 2 telegrams; minute 1: 3 telegrams (the busiest).
    records = [
        _group("1.1.1", "1/2/3", ticks=0),
        _group("1.1.1", "1/2/3", ticks=5 * TICKS_PER_SECOND),
        _group("1.1.1", "1/2/3", ticks=minute),
        _group("1.1.1", "1/2/3", ticks=minute + 10 * TICKS_PER_SECOND),
        _group("1.1.1", "1/2/3", ticks=minute + 20 * TICKS_PER_SECOND),
    ]
    stats = compute(records, ProjectIndex())
    assert stats.peak_per_minute == 3
    assert stats.peak_ticks == minute  # start of the busiest clock-minute


def test_compute_skips_events_and_non_data() -> None:
    non_data = _raw(
        CEMIMessageCode.L_DATA_IND,
        IndividualAddress("1.1.5"),
        DeviceDescriptorRead(),
        "1.1.9",
    )
    records = [
        MonitorRecord(kind=RecordKind.START, ticks=0),
        MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0, raw=b""),  # no frame
        MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0, raw=non_data),  # not is_data
        _group("1.1.1", "1/2/3", ticks=0),
    ]
    stats = compute(records, ProjectIndex())
    assert stats.total == 1
    assert [s.address for s in stats.sources] == ["1.1.1"]


def test_empty_log_is_zeroed() -> None:
    stats = compute([], ProjectIndex())
    assert stats.total == 0
    assert stats.per_minute == 0.0
    assert stats.sources == [] and stats.destinations == []


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1024, 768)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


class _Channel:
    def __init__(self, log: object) -> None:
        self.log = log


class _Service:
    """A MonitorService stand-in exposing just what StatisticsView reads."""

    def __init__(self, records: list[MonitorRecord]) -> None:
        from xknxeditor.app.plugins.monitor.records import TelegramLog
        from xknxeditor.app.plugins.monitor.service import MonitorKind

        self.log = TelegramLog(0)
        self.log.replace(records)
        self.channels = {MonitorKind.GROUP: _Channel(self.log)}

    def bus_load(self, window: float = 3.0) -> float:
        return 1.5

    def missing(self, _kind: object) -> Missing:
        return self.log.missing


def test_statistics_cache_tracks_log_changes() -> None:
    service = _Service([_group("1.1.1", "1/2/3", ticks=1)])
    view = StatisticsView(service)  # type: ignore[arg-type]
    index = _index()
    first = view._current(index)
    assert view._current(index) is first
    service.log.append(_group("1.1.1", "1/2/3", ticks=2))
    assert view._current(index).total == 2
    service.log.replace([_group("1.1.2", "1/2/3", ticks=i) for i in (3, 4)])
    assert view._current(index).sources[0].address == "1.1.2"


@pytest.mark.usefixtures("context")
def test_statistics_tab_renders_headless() -> None:
    records = [_group("1.1.1", "1/2/3", ticks=i * TICKS_PER_SECOND) for i in range(5)]
    view = StatisticsView(_Service(records))  # type: ignore[arg-type]
    index = _index()
    for _ in range(3):  # a few frames: the first computes, the rest hit the cache
        imgui.new_frame()
        if imgui.begin("Monitor"):
            view.render(index)
        imgui.end()
        imgui.end_frame()
    # The cache holds the computed statistics after rendering.
    assert view._stats.total == 5  # type: ignore[attr-defined]


@pytest.mark.usefixtures("context")
def test_statistics_tab_empty_renders_headless() -> None:
    view = StatisticsView(_Service([]))  # type: ignore[arg-type]
    imgui.new_frame()
    if imgui.begin("Monitor"):
        view.render(ProjectIndex())
    imgui.end()
    imgui.end_frame()
    assert view._stats.total == 0  # type: ignore[attr-defined]
