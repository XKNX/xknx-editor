"""The line a new or duplicated device goes on when none is chosen: a normal TP line, not a main
line or the backbone, also when those are TP."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.medium import MEDIUM_IP, MEDIUM_RF, MEDIUM_TP

# pyright: reportPrivateUsage=false


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    """A project without areas and lines."""
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "a.xknx")
    for area in service.get_areas():
        service.remove_area(area.id)
    assert service.segment_choices() == []
    yield service
    service.close()


def _add_lines(project: ProjectService, lines: list[tuple[str, str]]) -> None:
    """Lines by their address and medium, stored in this order; an area with its main line."""
    for address, medium in lines:
        area_number, number = map(int, address.split("."))
        if number == 0:
            project.create_area(area_number, medium_type=medium)
            continue
        area = next(a for a in project.get_areas() if a.area_number == area_number)
        project.create_line(area.id, number, medium_type=medium)


def _default_line(project: ProjectService) -> str | None:
    """The address of the line a new device goes on."""
    segment = project._default_device_segment_id()
    texts = dict(project.segment_choices())
    return texts[segment].split()[0] if segment is not None else None


TP, RF, IP = MEDIUM_TP, MEDIUM_RF, MEDIUM_IP


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        # A normal line goes before a main line and the backbone, whatever their medium.
        ([("0.0", IP), ("1.0", IP), ("1.1", TP)], "1.1"),
        ([("0.0", IP), ("1.0", TP), ("1.1", TP)], "1.1"),
        ([("0.0", TP), ("1.0", TP), ("1.1", TP)], "1.1"),
        # Also one of a later area.
        ([("0.0", TP), ("1.0", TP), ("2.0", TP), ("2.3", TP)], "2.3"),
        # The first by address, not the one added first.
        ([("2.0", TP), ("2.1", TP), ("1.0", TP), ("1.2", TP), ("1.1", TP)], "1.1"),
        # A line on the backbone is no line of an area 1 to 15.
        ([("0.0", TP), ("0.1", TP), ("1.0", TP)], "1.0"),
        # Without a normal TP line: a main line, then the backbone.
        ([("0.0", TP), ("1.0", TP), ("1.1", RF)], "1.0"),
        ([("0.0", TP), ("1.0", TP)], "1.0"),
        ([("0.0", TP)], "0.0"),
        # Without any TP line: the first one.
        ([("0.0", IP), ("1.0", IP), ("1.1", RF)], "0.0"),
        ([], None),
    ],
)
def test_the_line_of_a_new_device(
    project: ProjectService, lines: list[tuple[str, str]], expected: str | None
) -> None:
    _add_lines(project, lines)
    shown = {text.split()[0] for _segment, text in project.segment_choices()}
    assert shown == {address for address, _medium in lines}
    assert _default_line(project) == expected
