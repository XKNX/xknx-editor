"""Health names a coupler that gets no filter table where it is, and what it needs."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.health.service import (
    CHECK_COUPLER_WITHOUT_FILTER_TABLE,
    CHECK_DOWNLOAD_PENDING,
    Finding,
    HealthService,
    Severity,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._couplers import (
    add,
    open_project,
    reopen_project,
    segment_of,
)
from xknxeditor.proj.core.medium import MEDIUM_TP


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = open_project(tmp_path)
    yield proj
    proj.close()


def _findings(project: ProjectService) -> list[Finding]:
    return [
        f
        for f in HealthService(project).findings()
        if f.check == CHECK_COUPLER_WITHOUT_FILTER_TABLE
    ]


def _tp_main_line(project: ProjectService) -> None:
    """The main line 1.0 on TP, as a TP coupler needs it above its line."""
    for area in project.get_areas():
        for line in project.get_lines(area.id):
            if (area.area_number, line.line_number) == (1, 0):
                project.set_line_medium(line.id, MEDIUM_TP)


def _device_on_another_line(project: ProjectService) -> None:
    area = next(a for a in project.get_areas() if a.area_number == 1)
    assert project.create_line(area.id, 2, "", "MT-0") is not None
    add(project, "sensor", segment_of(project, 1, 2))


def test_a_coupler_at_a_device_address(project: ProjectService) -> None:
    _tp_main_line(project)
    coupler = add(project, "line coupler", segment_of(project, 1, 1), address=5)
    (finding,) = _findings(project)
    assert finding.device_node_id == coupler
    assert finding.severity is Severity.WARNING
    assert finding.message == (
        "1.1.5  line coupler: a coupler gets a filter table only at 1.1.0, "
        "and a full download needs one; a line repeater keeps its address"
    )
    # Also in the issues of the device overview.
    assert finding in HealthService(project).device_findings()
    assert project.set_device_individual_address(coupler, "1.1.5", "1.1.0")
    assert _findings(project) == []


def test_a_device_that_has_the_coupler_address_is_named(
    project: ProjectService,
) -> None:
    _tp_main_line(project)
    segment = segment_of(project, 1, 1)
    add(project, "sensor", segment, address=0)
    coupler = add(project, "line coupler", segment)
    (finding,) = _findings(project)
    assert finding.device_node_id == coupler
    assert "only at 1.1.0 (now used by sensor)" in finding.message


def test_a_second_coupler_repeats_the_line(project: ProjectService) -> None:
    segment = segment_of(project, 1, 1)
    add(project, "line coupler", segment)
    add(project, "line coupler", segment)
    assert _findings(project) == []


def test_other_places_and_devices_need_no_coupler_address(
    project: ProjectService,
) -> None:
    _tp_main_line(project)
    segment = segment_of(project, 1, 1)
    for product in ("ip interface", "sensor", "repeater", "media coupler"):
        add(project, product, segment, address=len(project.devices) + 1)
    parked = add(project, "line coupler", segment, address=20)
    project.park_device(parked)
    unlinked = add(project, "line coupler", segment, address=21)
    project.unlink_device(unlinked)
    _device_on_another_line(project)
    assert _findings(project) == []


def test_a_router_is_an_interface_until_there_is_something_to_couple(
    project: ProjectService,
) -> None:
    router = add(project, "ip router", segment_of(project, 1, 1), address=250)
    add(project, "sensor", segment_of(project, 1, 1))
    assert _findings(project) == []
    _device_on_another_line(project)
    (finding,) = _findings(project)
    assert finding.device_node_id == router
    assert "repeater" not in finding.message
    # The line has its coupler: the router is an interface again.
    add(project, "line coupler", segment_of(project, 1, 1))
    assert _findings(project) == []


def test_a_tp_coupler_below_an_ip_line_is_a_repeater(project: ProjectService) -> None:
    """It has TP on both sides, so it cannot couple the line to an IP main line."""
    segment = segment_of(project, 1, 1)
    add(project, "line coupler", segment, address=64)
    _device_on_another_line(project)
    assert _findings(project) == []
    # The router that couples the line is still missing its address.
    router = add(project, "ip router", segment, address=250)
    (finding,) = _findings(project)
    assert finding.device_node_id == router


def test_a_repeater_at_the_coupler_address_is_no_coupler(
    project: ProjectService,
) -> None:
    _tp_main_line(project)
    segment = segment_of(project, 1, 1)
    add(project, "repeater", segment, address=0)
    coupler = add(project, "line coupler", segment)
    (finding,) = _findings(project)
    assert finding.device_node_id == coupler
    assert "now used by repeater" in finding.message


def test_every_device_at_a_duplicate_address_counts(project: ProjectService) -> None:
    _tp_main_line(project)
    segment = segment_of(project, 1, 1)
    first = add(project, "line coupler", segment, address=5)
    for product, number in (("sensor", 6), ("line coupler", 7), ("sensor", 8)):
        add(project, product, segment, address=number)
    coupler, third = project.devices[0].node_id, project.devices[2].node_id
    assert coupler == first

    def put(node_id: int, address: str) -> None:
        # The editor refuses duplicates, an imported project can have them.
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        device.individual_address = address
        project._bump(structural=False)  # pyright: ignore[reportPrivateUsage]

    put(project.devices[1].node_id, "1.1.5")
    assert {f.device_node_id for f in _findings(project)} == {first, third}
    # The line has its coupler, whichever device at its address comes last.
    put(first, "1.1.0")
    put(project.devices[3].node_id, "1.1.0")
    assert _findings(project) == []


def test_unreadable_product_data_leaves_the_other_checks(tmp_path: Path) -> None:
    project = open_project(tmp_path)
    _tp_main_line(project)
    segment = segment_of(project, 1, 1)
    add(project, "line coupler", segment, address=5)
    add(project, "sensor", segment, address=6)
    path = project.path
    assert path is not None and len(_findings(project)) == 1
    catalog = project._catalog  # pyright: ignore[reportPrivateUsage]
    product = next(p for p in catalog.get_products() if p.name == "line coupler")
    source = catalog.get_program_source(product.hardware2program_ref_id)
    project.close()
    assert source is not None
    Path(source[0]).write_bytes(b"incomplete archive")
    reopened = reopen_project(tmp_path, path)
    findings = HealthService(reopened).findings()
    assert CHECK_DOWNLOAD_PENDING in {f.check for f in findings}
    assert CHECK_COUPLER_WITHOUT_FILTER_TABLE not in {f.check for f in findings}
    reopened.close()
