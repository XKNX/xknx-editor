"""The preview of Extended Copy (Tools) shows for every kind of coupler and every medium what the
copy makes: also when the coupler rules look at lines and segments that the copy makes too, or at
the couplers copied before (#1178)."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from editor_gui.plugins.project.tests.extended_copy_preview_support import (
    _check,
    _installation,
    _Site,
)
from editor_gui.plugins.project.tests.extended_copy_support import _plugin, _row
from xknxeditor.app.plugins.project import extended_copy
from xknxeditor.app.plugins.project.extended_copy import (
    ExtendedCopyOptions,
    General,
    PageOptions,
    SourceKind,
)
from xknxeditor.app.plugins.project.medium_text import medium_error_text
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._couplers import add, open_project, segment_of
from xknxeditor.proj.core.medium import (
    MEDIUM_IOT,
    MEDIUM_IP,
    MEDIUM_NAMES,
    MEDIUM_RF,
    MEDIUM_TP,
    MediumError,
    sub_segment_media,
)
from xknxeditor.proj.models import Line

COUPLERS = (
    "line coupler",
    "segment coupler",
    "media coupler",
    "powerline coupler",
    "ip router",
)


@dataclass
class _Topology:
    site: _Site
    areas: list[int]
    lines: list[int]
    segments: list[int]


def _topology(proj: ProjectService, backbone: str, main: str) -> _Topology:
    """The areas 1 (main line of ``main``) and 2 (of ``backbone``), with a line of each medium
    they can have, and in each line a sub-segment of each medium it can have."""
    areas = sorted(proj.get_areas(), key=lambda a: a.area_number, reverse=True)
    for area in areas:
        for line in proj.get_lines(area.id):
            if line.line_number == 0:
                proj.set_line_medium(
                    line.id, backbone if area.area_number == 0 else main
                )
    second = proj.create_area(2, "", backbone)
    first = next(a.id for a in proj.get_areas() if a.area_number == 1)
    assert second is not None
    for number, area in ((1, first), (2, second)):
        for medium in proj.new_line_media(number, 5):
            taken = {ln.line_number for ln in proj.get_lines(area)}
            proj.create_line(area, max(taken) + 1, MEDIUM_NAMES[medium], medium)
    lines = [ln for area in _installation(proj).areas for ln in area.lines]
    for line in lines:
        for medium in sub_segment_media(line.segments[0].medium_type):
            proj.add_segment(line.id, medium_type=medium)
    return _Topology(
        _Site(proj, {}, {}),
        [a.id for a in _installation(proj).areas],
        [ln.id for ln in lines],
        [s.id for ln in lines for s in _row(proj, Line, ln.id).segments],
    )


@pytest.fixture(
    params=[(MEDIUM_IP, MEDIUM_IP), (MEDIUM_IP, MEDIUM_TP), (MEDIUM_TP, MEDIUM_TP)],
    ids=["ip-ip", "ip-tp", "tp-tp"],
)
def topology(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[_Topology]:
    proj = open_project(tmp_path)
    yield _topology(proj, *request.param)
    proj.close()


def _jobs(topology: _Topology) -> list[tuple[SourceKind, list[int], int | None]]:
    """Copies of the areas, lines, segments and devices with a coupler: to each area, to a line
    of each medium in each area, to a segment of each kind."""
    inst = _installation(topology.site.proj)
    lines = [ln for area in inst.areas for ln in area.lines]
    segments = [s for ln in lines for s in ln.segments]
    kinds: dict[object, int] = {}
    for s in segments:
        main = s is s.line.segments[0]
        upper = min(s.line.area.address, 1), s.line.address == 0
        kinds.setdefault((upper, main, s.medium_type), s.id)
    coupled = [s for s in segments if s.devices]
    return [
        *((SourceKind.AREAS, [a.id], None) for a in inst.areas),
        *(
            (SourceKind.LINES, [ln], area)
            for ln in {
                (s.line.address == 0, s.line.segments[0].medium_type): s.line_id
                for s in coupled
            }.values()
            for area in topology.areas
        ),
        *(
            (SourceKind.SEGMENTS, [s.id], ln.id)
            for s in {s.medium_type: s for s in coupled}.values()
            for ln in {
                (ln.area_id, ln.segments[0].medium_type): ln for ln in lines
            }.values()
        ),
        *(
            (SourceKind.DEVICES, [d.id for s in coupled for d in s.devices][:2], s)
            for s in kinds.values()
        ),
    ]


def _check_or_refused(
    site: _Site, ids: list[int], options: ExtendedCopyOptions
) -> None:
    """The copy is what the preview shows, or refused with the reason the preview tells."""
    plugin = _plugin(site.proj)
    preview, errors = plugin.tools_extended_copy_preview(ids, options)
    if preview is not None:
        _check(site, ids, options)
        return
    assert options.source is SourceKind.LINES
    cursor = site.proj.cursor
    with contextlib.suppress(MediumError):
        # As if it had not been asked before: the project service refuses it too.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(extended_copy, "_check_new_lines", lambda *_a: None)
            site.proj.extended_copy(ids, options, accept_losses=True)
        pytest.fail(f"the preview is wrong: {errors}")
    assert site.proj.cursor == cursor
    assert plugin.tools_extended_copy(ids, options) == (0, errors)


@pytest.mark.parametrize("product", COUPLERS)
def test_a_coupler_goes_where_the_preview_shows_it(
    topology: _Topology, product: str
) -> None:
    for segment in topology.segments:
        with contextlib.suppress(MediumError):
            add(topology.site.proj, product, segment)
    if not topology.site.proj.devices:
        # Below an IP backbone and an IP main line there is no Powerline.
        assert product == "powerline coupler"
        return
    for kind, ids, target in _jobs(topology):
        # Two copies: the second one meets the first.
        _check_or_refused(topology.site, ids, ExtendedCopyOptions(2, kind, target))


def test_couplers_of_all_kinds_are_copied_together(topology: _Topology) -> None:
    """What was copied before counts for the next one."""
    proj = topology.site.proj
    for product in COUPLERS:
        for segment in topology.segments:
            with contextlib.suppress(MediumError):
                add(proj, product, segment)
    for kind, ids, target in (
        (SourceKind.AREAS, topology.areas, None),
        (SourceKind.LINES, topology.lines, topology.areas[-1]),
        (SourceKind.DEVICES, [d.node_id for d in proj.devices], topology.segments[0]),
    ):
        _check_or_refused(topology.site, ids, ExtendedCopyOptions(1, kind, target))


def test_a_coupler_is_on_no_line_where_the_new_line_does_not_take_it(
    tmp_path: Path,
) -> None:
    """A TP/RF media coupler needs a main line with TP. Below one with IP the preview showed it
    with an address, but it was made on no line."""
    proj = open_project(tmp_path)
    ip_area = next(a.id for a in proj.get_areas() if a.area_number == 1)
    tp_area = proj.create_area(2, "", MEDIUM_TP)
    assert tp_area is not None
    line = proj.create_line(tp_area, 1, "", MEDIUM_RF)
    assert line is not None
    add(proj, "media coupler", segment_of(proj, 2, 1))
    site = _Site(proj, {}, {})
    for area, addresses in ((tp_area, ["2.2.0", "2.3.0"]), (ip_area, [None, None])):
        options = ExtendedCopyOptions(2, SourceKind.LINES, area)
        preview = _check(site, [line], options)
        assert [ln["created"] for ln in preview["lines"]] == [True, True]
        assert [d["individual_address"] for d in preview["devices"]] == addresses
        assert [d["no_address"] for d in preview["devices"]] == [
            address is None for address in addresses
        ]
    proj.close()


def test_a_line_is_refused_in_an_area_that_does_not_allow_its_medium(
    tmp_path: Path,
) -> None:
    """The preview tells the reason too."""
    proj = open_project(tmp_path)
    ip_area = next(a.id for a in proj.get_areas() if a.area_number == 1)
    tp_area = proj.create_area(2, "", MEDIUM_TP)
    line = proj.create_line(ip_area, 5, "", MEDIUM_IP)
    assert tp_area is not None and line is not None
    options = ExtendedCopyOptions(source=SourceKind.LINES, target_id=tp_area)
    reason = medium_error_text(MediumError("ip_needs_ip_main_line"))
    before = proj.cursor
    plugin = _plugin(proj)
    assert plugin.tools_extended_copy_preview([line], options) == (None, [reason])
    assert plugin.tools_extended_copy([line], options) == (0, [reason])
    assert proj.cursor == before
    proj.close()


def test_a_second_world_coupler_is_on_no_line(tmp_path: Path) -> None:
    """A TP backbone takes one KNXnet/IP router: the first copy counts for the second one."""
    proj = open_project(tmp_path)
    _topology(proj, MEDIUM_TP, MEDIUM_TP)
    # Added on the backbone, as it may go nowhere else, and taken off it.
    router = add(proj, "ip router", segment_of(proj, 0, 0))
    proj.unlink_device(router)
    # It is a router of the project on no line too, but none on a line.
    options = ExtendedCopyOptions(2, target_id=segment_of(proj, 0, 0))
    preview = _check(_Site(proj, {}, {}), [router], options)
    assert [d["no_address"] for d in preview["devices"]] == [False, True]
    proj.close()


def test_a_coupler_of_a_sub_segment_goes_to_a_new_line(tmp_path: Path) -> None:
    """The new line has a main segment too, though only its sub-segment has a device."""
    proj = open_project(tmp_path)
    topology = _topology(proj, MEDIUM_TP, MEDIUM_TP)
    sub_segment = next(
        s.id
        for ln in topology.lines
        for s in _row(proj, Line, ln).segments[1:]
        if s.medium_type == MEDIUM_RF
    )
    coupler = add(proj, "media coupler", sub_segment)
    options = ExtendedCopyOptions(2, lines=PageOptions(General.CREATE))
    preview = _check(topology.site, [coupler], options)
    assert len(preview["lines"]) == 2
    assert [d["no_address"] for d in preview["devices"]] == [False, False]
    proj.close()


def test_a_line_with_the_medium_of_its_main_line_is_always_allowed(
    tmp_path: Path,
) -> None:
    """Also IoT, which needs an IP or IoT main line."""
    proj = open_project(tmp_path)
    area = proj.create_area(2, "", MEDIUM_IOT)
    assert area is not None
    line = proj.create_line(area, 1)
    assert line is not None
    assert _row(proj, Line, line).segments[0].medium_type == MEDIUM_IOT
    options = ExtendedCopyOptions(2, SourceKind.LINES)
    preview = _check(_Site(proj, {}, {}), [line], options)
    assert [ln["address"] for ln in preview["lines"]] == ["2.2", "2.3"]
    proj.close()


def test_the_lines_copied_before_count_for_the_next_one(tmp_path: Path) -> None:
    """Each alone may go into the new area, but an IP line not below a TP main line."""
    proj = open_project(tmp_path)
    tp_area = proj.create_area(2, "", MEDIUM_TP)
    ip_area = proj.create_area(3, "", MEDIUM_IP)
    empty = proj.create_area(4)
    assert tp_area is not None and ip_area is not None and empty is not None
    (main_line,) = (ln.id for ln in proj.get_lines(tp_area))
    ip_line = proj.create_line(ip_area, 5, "", MEDIUM_IP)
    assert ip_line is not None
    options = ExtendedCopyOptions(source=SourceKind.LINES, target_id=empty)
    site = _Site(proj, {}, {})
    for line in (main_line, ip_line):
        _check(site, [line], options)
    both = [main_line, ip_line]
    reason = medium_error_text(MediumError("ip_needs_ip_main_line"))
    preview = _plugin(proj).tools_extended_copy_preview(both, options)
    assert preview == (None, [reason])
    _check_or_refused(site, both, options)
    proj.close()
