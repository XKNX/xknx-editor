"""Health and the details of a line tell when its power supplies certainly give too little, and
only then."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.health.service import (
    CHECK_BUS_CURRENT,
    Finding,
    HealthService,
    Severity,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._couplers import (
    add,
    open_project,
    segment_of,
)
from xknxeditor.proj.core.bus_load import BusCurrents
from xknxeditor.proj.core.medium import MEDIUM_TP


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = open_project(tmp_path)
    yield proj
    proj.close()


def _findings(project: ProjectService) -> list[Finding]:
    return [
        f for f in HealthService(project).findings() if f.check == CHECK_BUS_CURRENT
    ]


def _fill(project: ProjectService, segment: int, *products: str) -> None:
    used = len(project.devices)
    for number, product in enumerate(products, used + 1):
        add(project, product, segment, address=number)


def _shown(project: ProjectService, segment: int) -> str:
    texts = project.bus_load_texts("segment", segment)
    assert texts is not None
    return texts[1]


_OVER = ("actuator", "actuator")


@pytest.mark.parametrize(
    ("products", "shown", "warns"),
    [
        (("actuator", "power supply"), "350 mA of 640 mA", False),
        ((*_OVER, "power supply"), "700 mA of 640 mA", True),
        ((*_OVER, "power supply", "power supply"), "700 mA of 1280 mA", False),
        # Without a power supply in the segment.
        (_OVER, "700 mA", False),
        # The current of a power supply is unknown, also beside a known one.
        (
            (*_OVER, "no value supply"),
            "700 mA (current of the power supply unknown)",
            False,
        ),
        (
            (*_OVER, "own need supply"),
            "700 mA (current of the power supply unknown)",
            False,
        ),
        (
            (*_OVER, "power supply", "own need supply"),
            "700 mA (current of the power supply unknown)",
            False,
        ),
        # Over only because of the devices without data.
        (
            ("actuator", *["sensor"] * 30, "power supply"),
            "650 mA (estimated) of 640 mA",
            False,
        ),
        (
            (*_OVER, "sensor", "power supply"),
            "710 mA (estimated) of 640 mA",
            True,
        ),
        (("power supply",), "0 mA of 640 mA", False),
        (("no value supply",), "- (current of the power supply unknown)", False),
    ],
)
def test_the_line_tells_both_and_health_warns_when_certain(
    project: ProjectService, products: tuple[str, ...], shown: str, warns: bool
) -> None:
    segment = segment_of(project, 1, 1)
    _fill(project, segment, *products)
    assert _shown(project, segment) == shown
    assert bool(_findings(project)) == warns


def test_the_warning_names_the_numbers_of_the_product_data(
    project: ProjectService,
) -> None:
    segment = segment_of(project, 1, 1)
    _fill(project, segment, *_OVER, "sensor", "power supply")
    (finding,) = _findings(project)
    line = next(
        ln
        for area in project.get_areas()
        for ln in project.get_lines(area.id)
        if ln.main_segment_id == segment
    )
    assert finding == Finding(
        Severity.WARNING,
        "bus-current",
        "1.1 TP line: by their product data the devices need 700 mA, "
        "the power supplies give 640 mA",
        check=CHECK_BUS_CURRENT,
        line_id=line.id,
        segment_id=segment,
        bus_currents=BusCurrents(710.0, 700.0, 640.0, 1),
    )


def test_a_power_supply_does_not_feed_the_segment_beside_it(
    project: ProjectService,
) -> None:
    main = segment_of(project, 1, 1)
    line = next(
        ln
        for area in project.get_areas()
        for ln in project.get_lines(area.id)
        if ln.main_segment_id == main
    )
    annex = project.add_segment(line.id, "Annex", MEDIUM_TP)
    assert annex is not None
    _fill(project, main, "actuator", "power supply", "power supply")
    _fill(project, annex, *_OVER, "power supply")
    assert _shown(project, main) == "350 mA of 1280 mA"
    assert _shown(project, annex) == "700 mA of 640 mA"
    texts = project.bus_load_texts("line", line.id)
    assert texts == (6, "350 mA of 1280 mA")
    (finding,) = _findings(project)
    assert (finding.line_id, finding.segment_id) == (line.id, annex)
    assert finding.message.startswith("1.1 Annex: ")


def test_a_main_line_is_named_as_the_topology_shows_it(
    project: ProjectService,
) -> None:
    area = next(a for a in project.get_areas() if a.area_number == 1)
    main = segment_of(project, 1, 0)
    line = next(ln for ln in project.get_lines(area.id) if ln.main_segment_id == main)
    project.set_line_medium(line.id, MEDIUM_TP)
    _fill(project, main, *_OVER, "power supply")
    assert _findings(project)[0].message.startswith("1.0 TP main line: ")
    project.rename_area(area.id, "", "House")
    assert _findings(project)[0].message.startswith("1.0 House: ")


def test_show_segment_asks_for_the_row_the_topology_has(
    project: ProjectService,
) -> None:
    areas = {a.area_number: a.id for a in project.get_areas()}
    main = segment_of(project, 1, 1)
    line = next(ln for ln in project.get_lines(areas[1]) if ln.main_segment_id == main)
    annex = project.add_segment(line.id, "Annex", MEDIUM_TP)
    assert annex is not None
    for segment, element in (
        (main, ("line", line.id)),
        (annex, ("segment", annex)),
        (segment_of(project, 1, 0), ("area", areas[1])),
        (segment_of(project, 0, 0), ("backbone", areas[0])),
    ):
        project.show_segment(segment)
        assert project.take_requested_topology_element() == element
        assert project.take_focus_topology()
    # Asked for once; one that is gone is left alone.
    project.show_segment(99999)
    assert project.take_requested_topology_element() is None
    assert not project.take_focus_topology()
