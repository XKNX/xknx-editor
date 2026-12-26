"""A device whose product data is missing counts for the filter tables of the couplers: its links
are in the project, and a table without them blocks telegrams the coupler has to route."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event

from editor_gui.device import Device
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.messages import S
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.tests.test_device_resolution import (
    _APP_ID,
    _fixture,
    _open,
)
from packages.download.tests.conftest import FakeDevice
from packages.download.tests.test_verify_mode_and_filter_clear import (
    _app,
    _coupler,
    _filter_write,
)
from xknxeditor.download import filter_table
from xknxeditor.download.filter_table import (
    FILTER_TABLE_SIZE,
    addresses_in_filter_table,
)
from xknxeditor.download.image import build_image
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.proj.models import Device as DeviceRow
from xknxeditor.proj.models import GroupAddress

_SHARED, _INSIDE, _OUTSIDE = 0x0801, 0x0802, 0x0803
_TUNNEL, _SPARE = 0x0A03, 0x0A04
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


@pytest.fixture
def lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _TwoLines:
    _with_filter_table(monkeypatch)
    return _two_lines(tmp_path)


@pytest.fixture
def reopen(
    lines: _TwoLines, tmp_path: Path, request: pytest.FixtureRequest
) -> Callable[..., ProjectService]:
    """Open the project with the product data of the given devices missing."""

    def _reopen(*missing: int) -> ProjectService:
        _lose_product(lines.path, *missing)
        catalog = CatalogService(tmp_path / "c.xknxcatalog")
        _as_coupler(catalog)
        project = _open(catalog, lines.path)
        request.addfinalizer(catalog._service.close)
        request.addfinalizer(project.close)
        assert {d.node_id for d in project.unloaded_devices} == set(missing)
        return project

    return _reopen


def _device(project: ProjectService, node_id: int) -> Device:
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    return device


def _shown(project: ProjectService, node_id: int) -> list[str]:
    table = project.coupler_filter_table(node_id)
    assert table is not None
    return [entry.address for entry in table.entries]


def _downloaded(project: ProjectService, node_id: int) -> list[int]:
    communication = project.group_communication_for(_device(project, node_id))
    assert communication is not None and communication.filter_table is not None
    return addresses_in_filter_table(communication.filter_table)


@pytest.mark.parametrize(
    "missing", [(), ("inside",), ("outside",), ("inside", "outside")]
)
def test_the_table_is_the_same_without_product_data(
    lines: _TwoLines,
    reopen: Callable[..., ProjectService],
    missing: tuple[str, ...],
) -> None:
    project = reopen(*(getattr(lines, side) for side in missing))
    assert _shown(project, lines.coupler) == ["1/0/1"]
    assert _downloaded(project, lines.coupler) == [_SHARED]


async def test_the_coupler_gets_the_links_of_a_device_without_product_data(
    lines: _TwoLines, reopen: Callable[..., ProjectService]
) -> None:
    """From the project to the memory of the (simulated) coupler."""
    project = reopen(lines.outside)
    device = _device(project, lines.coupler)
    assert device.app is not None
    image = build_image(
        device.app,
        ui=device.dynamic_ui,
        group_communication=project.group_communication_for(device),
    )
    coupler: FakeDevice = _coupler()
    await LoadProcedureRunner(
        _app("MV-0912", _filter_write(FILTER_TABLE_SIZE)),
        image,
        DeviceProgrammer(coupler),
    ).run()
    memory = bytes(coupler.filter_table[0x200 + i] for i in range(FILTER_TABLE_SIZE))
    assert addresses_in_filter_table(memory) == [_SHARED]


def test_a_device_without_product_data_makes_the_table_outdated(
    lines: _TwoLines, reopen: Callable[..., ProjectService]
) -> None:
    project = reopen(lines.outside)
    assert project.couplers_needing_download() == frozenset()
    _link_across(project, lines)
    assert project.couplers_needing_download() == {lines.coupler}
    assert project.pending_download_text(lines.coupler) == S.FILTER_TABLE_PENDING


def test_a_shared_individual_address_keeps_the_links_of_both_devices(
    lines: _TwoLines, reopen: Callable[..., ProjectService]
) -> None:
    """An imported project can give an address twice: neither device's links replace the
    other's."""
    with sqlite3.connect(lines.path) as db:
        db.execute(
            "UPDATE devices SET address = 5, segment_id ="
            " (SELECT segment_id FROM devices WHERE id = ?) WHERE id = ?",
            (lines.inside, lines.outside),
        )
    project = reopen(lines.outside)
    links = project._all_device_group_addresses()
    assert links[0x1105] == {_SHARED, _INSIDE, _OUTSIDE}


def _link_across(project: ProjectService, lines: _TwoLines) -> None:
    """Links the device on line 1.2 to 1/0/2 too, so that the coupler has to route it."""
    ga = next(g.id for g in project.group_addresses if g.raw == _INSIDE)
    object_id = next(
        link.com_object_id
        for link in project.device_links()
        if link.device_id == lines.outside
    )
    assert project.link_com_object_to_ga(object_id, ga) is not None


def _assign_to_interfaces(project: ProjectService, node_id: int) -> None:
    """A tunnel with an address of its own that is assigned 1/2/3, one without for 1/2/4."""
    assert project._pid is not None
    ids = [project.create_group_address(a, "GA") for a in ("1/2/3", "1/2/4")]
    session = project._svc._state(project._pid).session
    for token, ga_id in zip(("GA-90", "GA-91"), ids, strict=True):
        session.get_one(GroupAddress, ga_id).source_id = f"P-1_{token}"
    row = session.get_one(DeviceRow, node_id)
    interfaces = "".join(
        f'<BusInterface RefId="BI-{n}"><Connectors>'
        f'<Connector GroupAddressRefId="{token}" /></Connectors></BusInterface>'
        for n, token in ((1, "GA-90"), (2, "GA-91"))
    )
    row.extra_subtrees = {
        **(row.extra_subtrees or {}),
        "BusInterfaces": f"<BusInterfaces>{interfaces}</BusInterfaces>",
    }
    session.commit()
    project._bump()


def test_every_bus_interface_of_a_device_without_product_data_counts(
    lines: _TwoLines, reopen: Callable[..., ProjectService]
) -> None:
    """Which address an interface is on is only in the product data. Without it, an interface
    counts even if its address may not be set: an address too many costs some bus load, one too
    few blocks telegrams."""
    project = reopen(lines.outside)
    _assign_to_interfaces(project, lines.outside)
    assert project._all_device_group_addresses()[0x1207] == {
        _SHARED,
        _OUTSIDE,
        _TUNNEL,
        _SPARE,
    }


def test_devices_without_product_data_take_no_query_per_link(
    lines: _TwoLines, reopen: Callable[..., ProjectService]
) -> None:
    project = reopen(lines.inside)
    assert project.devices and project._pid is not None
    engine = project._svc._state(project._pid).engine

    object_id = next(
        link.com_object_id
        for link in project.device_links()
        if link.device_id == lines.inside
    )

    def link(*addresses: str) -> None:
        for address in addresses:
            ga = project.create_group_address(address, "GA")
            assert ga is not None
            assert project.link_com_object_to_ga(object_id, ga) is not None

    def queries() -> int:
        seen: list[str] = []

        def record(*args: Any) -> None:
            seen.append(str(args[2]))

        event.listen(engine, "after_cursor_execute", record)
        try:
            project._all_device_group_addresses()
        finally:
            event.remove(engine, "after_cursor_execute", record)
        return len(seen)

    link("1/4/1")
    before = queries()
    link("1/4/2", "1/4/3", "1/4/4")
    assert queries() == before
    assert len(project._all_device_group_addresses()[0x1105]) == 6
