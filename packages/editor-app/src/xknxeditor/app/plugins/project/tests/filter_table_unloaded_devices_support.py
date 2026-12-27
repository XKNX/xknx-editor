from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.device_resolution_support import (
    _APP_ID,
    _fixture,
)
from xknxeditor.download import filter_table

_SHARED, _INSIDE, _OUTSIDE = 0x0801, 0x0802, 0x0803
_MISSING = "M-0008_H-missing_HP-0000-00-0000"


@dataclass
class _TwoLines:
    """Line 1.1 with the coupler 1.1.0 and the button 1.1.5, line 1.2 with the button 1.2.7. Both
    buttons are linked to 1/0/1, the one on 1.1 also to 1/0/2, the one on 1.2 also to 1/0/3."""

    path: Path
    coupler: int
    inside: int
    outside: int


def _as_coupler(catalog: CatalogService) -> None:
    """The fixture's button as the coupler's product: only the device at x.y.0 is one then."""
    catalog.program_roles = lambda ids: dict.fromkeys(ids, (True, "MV-091A"))  # type: ignore[method-assign]


def _with_filter_table(monkeypatch: pytest.MonkeyPatch, needed: bool = True) -> None:
    """Whether a download of the button, taken as a coupler, writes a filter table."""
    monkeypatch.setattr(filter_table, "needs_filter_table", lambda _app: needed)


def _two_lines(tmp_path: Path) -> _TwoLines:
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    product = next(p for p in catalog.get_products() if p.application_id == _APP_ID)
    app = catalog.get_application(_APP_ID)
    assert app is not None
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "project"))
    path = tmp_path / "lines.xknx"
    project.new(path)
    area = next(a for a in project.get_areas() if a.area_number == 1)
    line_1 = next(ln.id for ln in project.get_lines(area.id) if ln.line_number == 1)
    line_2 = project.create_line(area.id, 2, "Second", "MT-0")
    assert line_2 is not None

    def add(line_id: int, address: int) -> int:
        line = project.find_line(line_id)
        assert line is not None
        node_id = project.add_device(
            product.product_ref_id,
            product.hardware2program_ref_id,
            f"Device {address}",
            app,
            segment_id=line.main_segment_id,
            address=address,
        )
        assert node_id is not None
        return node_id

    coupler, inside, outside = add(line_1, 0), add(line_1, 5), add(line_2, 7)
    shared = project.create_group_address("1/0/1", "Shared")
    only_inside = project.create_group_address("1/0/2", "Inside")
    only_outside = project.create_group_address("1/0/3", "Outside")
    assert shared is not None and only_inside is not None and only_outside is not None
    for node_id, own in ((inside, only_inside), (outside, only_outside)):
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        object_id = next(co.db_id for co in device.com_objects if co.db_id is not None)
        for address in (shared, own):
            assert project.link_com_object_to_ga(object_id, address) is not None
    for node_id in (coupler, inside, outside):
        project.record_download(node_id, "full")
    project.close()
    catalog._service.close()
    return _TwoLines(path, coupler, inside, outside)


def _lose_product(path: Path, *node_ids: int) -> None:
    """The devices are of a product neither the project nor the catalog has the data of."""
    with sqlite3.connect(path) as db:
        for node_id in node_ids:
            db.execute(
                "UPDATE devices SET hardware2program_ref_id = ?,"
                " application_program_ref_id = NULL WHERE id = ?",
                (_MISSING, node_id),
            )


def _link_across(project: ProjectService, lines: _TwoLines) -> None:
    """Links the device on line 1.2 to 1/0/2 too, so that the coupler has to route it."""
    ga = next(g.id for g in project.group_addresses if g.raw == _INSIDE)
    object_id = next(
        link.com_object_id
        for link in project.device_links()
        if link.device_id == lines.outside
    )
    assert project.link_com_object_to_ga(object_id, ga) is not None
