"""A pasted line is like its source: it has its medium, whatever the main line of the area has, and
its devices are on it. A medium the topology does not allow there refuses the paste (#1525)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.project.tests.extended_copy_support import _plugin
from xknxeditor.app.plugins.project.medium_text import medium_error_text
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.paste import (
    PasteError,
    PasteTarget,
    paste_error_text,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._couplers import (
    add,
    address_of,
    open_project,
    segment_of,
)
from xknxeditor.proj.core.events import SetSegmentMedium
from xknxeditor.proj.core.medium import (
    MEDIUM_IOT,
    MEDIUM_IP,
    MEDIUM_PL,
    MEDIUM_RF,
    MEDIUM_TP,
)
from xknxeditor.proj.core.paste import PasteOptions


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    """Backbone and main line 1.0 on IP, line 1.1 on TP."""
    project = open_project(tmp_path)
    yield project
    project.close()


SetMedia = Callable[[set[str]], None]


@pytest.fixture
def media(proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> SetMedia:
    """Sets the media the hardware of the devices supports (no coupler among them)."""

    def set_media(names: set[str]) -> None:
        monkeypatch.setattr(proj._catalog, "program_media", lambda _p: (names, False))

    return set_media


def _area(proj: ProjectService, number: int) -> int:
    return next(a.id for a in proj.get_areas() if a.area_number == number)


def _area_on(proj: ProjectService, main: str) -> int:
    """A new area 2 whose main line has the medium ``main``."""
    area = proj.create_area(2, "", MEDIUM_TP if main == MEDIUM_RF else main)
    assert area is not None
    if main == MEDIUM_RF:
        # The editor makes no RF main line, an imported project can have one.
        assert proj._pid is not None
        proj._svc._state(proj._pid).store.append(
            SetSegmentMedium(
                segment_id=segment_of(proj, 2, 0),
                medium_type=MEDIUM_RF,
                domain_address=1 << 32,
            )
        )
        proj._bump()
    return area


def _line_with_devices(proj: ProjectService, medium: str, number: int = 5) -> int:
    """The line 1.``number`` of ``medium`` with devices at 3, 4 and 7."""
    line = proj.create_line(_area(proj, 1), number, "Source", medium)
    assert line is not None
    for address in (3, 4, 7):
        add(proj, "sensor", segment_of(proj, 1, number), address)
    return line


def _paste(
    proj: ProjectService, line: int, area: int, options: PasteOptions | None = None
) -> tuple[list[int], list[tuple[str, str]], set[int]]:
    """Paste the line: the new lines, what was told as not copied and the new devices."""
    before = {d.node_id for d in proj.devices}
    lost: list[tuple[str, str]] = []
    created = proj.paste(
        "line",
        [line],
        PasteTarget("area", area),
        options or PasteOptions(),
        on_lost=lambda device, what: lost.append((device, what)),
    )
    return created, lost, {d.node_id for d in proj.devices} - before


def _state(proj: ProjectService) -> tuple[object, object, list[int]]:
    return (
        [(a.id, proj.get_lines(a.id)) for a in proj.get_areas()],
        {d.node_id: d.individual_address for d in proj.devices},
        [entry.id for entry in proj.history() if not entry.reverted],
    )


@pytest.mark.parametrize(
    ("medium", "main"),
    [
        (MEDIUM_TP, MEDIUM_IP),
        (MEDIUM_TP, MEDIUM_TP),
        (MEDIUM_RF, MEDIUM_IP),
        (MEDIUM_RF, MEDIUM_TP),
        (MEDIUM_RF, MEDIUM_RF),
        (MEDIUM_PL, MEDIUM_IP),
        (MEDIUM_PL, MEDIUM_TP),
        (MEDIUM_IP, MEDIUM_IP),
    ],
)
def test_a_pasted_line_keeps_its_medium_and_its_devices(
    proj: ProjectService, media: SetMedia, medium: str, main: str
) -> None:
    media({medium})
    source = _line_with_devices(proj, medium)
    area = _area_on(proj, main)
    before = _state(proj)

    created, lost, copies = _paste(proj, source, area, PasteOptions(count=2))

    lines = [proj.find_line(line) for line in created]
    assert [(ln.line_number, ln.medium_type) for ln in lines if ln is not None] == [
        (5, medium),
        (1, medium),
    ]
    assert {address_of(proj, node) for node in copies} == {
        f"2.{line}.{number}" for line in (5, 1) for number in (3, 4, 7)
    }
    assert lost == []
    assert len(proj.history()) == len(before[2]) + 1
    proj.undo()
    assert _state(proj) == before


@pytest.mark.parametrize(
    ("medium", "main", "reason"),
    [
        (MEDIUM_IP, MEDIUM_TP, "ip_needs_ip_main_line"),
        (MEDIUM_TP, MEDIUM_RF, "rf_main_line"),
        (MEDIUM_TP, MEDIUM_PL, "pl_main_line"),
        (MEDIUM_IOT, MEDIUM_TP, "sub_line_iot"),
    ],
)
def test_a_line_the_area_does_not_allow_is_refused(
    proj: ProjectService, media: SetMedia, medium: str, main: str, reason: str
) -> None:
    media({medium})
    source = _line_with_devices(proj, medium)
    area = _area_on(proj, main)
    before = _state(proj)

    with pytest.raises(PasteError) as refused:
        _paste(proj, source, area)

    assert refused.value.medium is not None
    assert refused.value.medium.reason == reason
    assert paste_error_text(refused.value) == medium_error_text(refused.value.medium)
    assert _state(proj) == before


def test_one_refused_line_refuses_those_before_it(
    proj: ProjectService, media: SetMedia
) -> None:
    media({MEDIUM_TP, MEDIUM_IP})
    lines = [
        _line_with_devices(proj, MEDIUM_TP, 5),
        _line_with_devices(proj, MEDIUM_IP, 6),
    ]
    area = _area_on(proj, MEDIUM_TP)
    before = _state(proj)
    with pytest.raises(PasteError):
        proj.paste("line", lines, PasteTarget("area", area), PasteOptions())
    assert _state(proj) == before


def test_the_sub_segments_come_with_their_devices(proj: ProjectService) -> None:
    line = proj.find_line(_line_with_devices(proj, MEDIUM_TP))
    assert line is not None
    sub = proj.add_segment(line.id, "Upstairs", MEDIUM_TP)
    assert sub is not None
    add(proj, "sensor", sub, 80)
    created, lost, copies = _paste(proj, line.id, _area(proj, 1))
    copy = proj.find_line(created[0])
    assert copy is not None
    assert [(s.name, s.medium_type) for s in copy.segments] == [("Upstairs", MEDIUM_TP)]
    assert sorted(proj.device_segments()[node] for node in copies) == sorted(
        [copy.main_segment_id] * 3 + [copy.segments[0].id]
    )
    assert lost == []


def test_a_line_with_a_segment_it_may_not_have_is_refused(
    proj: ProjectService,
) -> None:
    # As a project of another program can have it: its devices would be missing otherwise.
    line = _line_with_devices(proj, MEDIUM_TP)
    sub = proj.add_segment(line, "Odd", MEDIUM_TP)
    assert sub is not None and proj._pid is not None
    add(proj, "sensor", sub, 80)
    proj._svc._state(proj._pid).store.append(
        SetSegmentMedium(segment_id=sub, medium_type=MEDIUM_PL, domain_address=1)
    )
    proj._bump()
    before = _state(proj)
    with pytest.raises(PasteError) as refused:
        _paste(proj, line, _area(proj, 1))
    assert refused.value.medium is not None
    assert refused.value.medium.reason == "pl_sub_segment"
    assert _state(proj) == before


def test_the_router_of_a_line_comes_with_it(proj: ProjectService) -> None:
    line = _line_with_devices(proj, MEDIUM_TP)
    add(proj, "ip router", segment_of(proj, 1, 5), 0)
    _created, lost, copies = _paste(proj, line, _area(proj, 1))
    assert {address_of(proj, node) for node in copies} == {
        "1.2.0",
        "1.2.3",
        "1.2.4",
        "1.2.7",
    }
    assert lost == []


def test_a_device_that_may_not_go_on_the_line_is_told_the_first_one_too(
    proj: ProjectService, media: SetMedia
) -> None:
    line = _line_with_devices(proj, MEDIUM_TP)
    # The source holds devices its medium does not suit, as an imported project can.
    media({MEDIUM_RF})
    created, lost, copies = _paste(proj, line, _area(proj, 1))
    copy = proj.find_line(created[0])
    assert copy is not None and copy.medium_type == MEDIUM_TP
    assert len(copies) == 3
    assert [proj.device_segments().get(node) for node in copies] == [None] * 3
    assert lost == [(f"1.5.{number} sensor", S.COPY_LOST_LINE) for number in (3, 4, 7)]


def test_the_window_tells_the_devices_on_no_line(
    proj: ProjectService, media: SetMedia
) -> None:
    line = _line_with_devices(proj, MEDIUM_TP)
    media({MEDIUM_RF})
    plugin = _plugin(proj)
    told: list[str | None] = []
    plugin._report = told.append  # type: ignore[method-assign]
    target = PasteTarget("area", _area(proj, 1))
    assert plugin._paste("line", [line], target, PasteOptions()) is None
    assert told == [
        "Not copied: Line and individual address (1.5.3 sensor, 1.5.4 sensor,"
        " 1.5.7 sensor)"
    ]


def test_the_medium_of_a_segment_made_since_is_known(proj: ProjectService) -> None:
    # As in a paste: the remembered topology does not have the new segment yet.
    assert proj._pid is not None
    proj.get_areas()
    line = proj._svc.create_line(
        proj._pid, _area(proj, 1), 5, "", medium_type=MEDIUM_RF
    )
    main = proj._svc.topology(proj._pid, 0)
    segment = next(
        s for a in main.areas for ln in a.lines if ln.id == line for s in ln.segments
    ).id
    assert proj.segment_medium(segment) == (MEDIUM_RF, True)
    sub = proj._svc.add_segment(
        proj._pid, proj._svc.create_line(proj._pid, _area(proj, 1), 6, ""), name=""
    )
    assert proj.segment_medium(sub) == (MEDIUM_TP, False)
    assert proj.segment_medium(-1) is None
