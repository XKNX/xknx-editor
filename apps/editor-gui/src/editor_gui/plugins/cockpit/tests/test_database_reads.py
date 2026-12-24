"""The Device Overview reads the devices together, and shows for each what a read of its own does."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastmcp import Client
from sqlalchemy import event

from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.catalog.tests.test_delete_product import (
    _fixture,
    _project_with_device,
)
from editor_gui.plugins.cockpit.service import (
    CockpitRow,
    CockpitService,
    _commissioning,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.mcp.tests.test_server import _build_ctx, _data
from editor_gui.plugins.project.service import ProjectService


@pytest.fixture
def opened(tmp_path: Path) -> Iterator[tuple[CatalogService, ProjectService]]:
    catalog, project, _product = _project_with_device(tmp_path)
    yield catalog, project
    project.close()


def _add(
    catalog: CatalogService, project: ProjectService, name: str, **options: bool
) -> int:
    (product,) = catalog.get_products()
    app = catalog.get_application(product.application_id)
    node_id = project.add_device(
        product.product_ref_id,
        product.hardware2program_ref_id,
        name,
        app,
        **options,  # pyright: ignore[reportArgumentType]
    )
    assert node_id is not None
    return node_id


def _statements(project: ProjectService) -> list[str]:
    """The SQL statements of the rows' first build after an edit."""
    device = project.devices[0]
    project.set_device_name(device.node_id, device.name, f"{device.name}+")
    # What the other views read too is not counted.
    _ = project.devices, project.device_links(), project.pending_downloads()
    _ = project.group_addresses
    service = CockpitService(project)
    statements: list[str] = []

    def record(*args: object) -> None:
        statements.append(str(args[2]))

    pid = project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    engine = project._svc._state(pid).engine  # pyright: ignore[reportPrivateUsage]
    event.listen(engine, "before_cursor_execute", record)
    try:
        assert len(service.rows()) == len(project.devices)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return statements


def test_more_devices_need_no_more_statements(
    opened: tuple[CatalogService, ProjectService],
) -> None:
    catalog, project = opened
    _add(catalog, project, "Second")
    few = _statements(project)
    for i in range(10):
        _add(catalog, project, f"Device {i}")
    assert len(project.devices) == 12
    assert _statements(project) == few


def _read_one_by_one(project: ProjectService) -> list[tuple[object, ...]]:
    """What the rows showed when each device was read on its own."""
    rows: list[tuple[object, ...]] = []
    for device in (*project.devices, *project.unloaded_devices):
        info = project.get_device_info(device.node_id)
        assert info is not None
        rows.append(
            (
                device.node_id,
                device.individual_address or "",
                device.display_name,
                info.product_name,
                info.order_number,
                *_commissioning(info),
                device.description,
            )
        )
    return rows


def _shown(row: CockpitRow) -> tuple[object, ...]:
    return (
        row.node_id,
        row.individual_address,
        row.name,
        row.product_name,
        row.order_number,
        row.commissioning,
        row.commissioning_tooltip,
        row.loaded_count,
        row.description,
    )


def test_the_rows_are_those_of_single_reads(
    opened: tuple[CatalogService, ProjectService], tmp_path: Path
) -> None:
    catalog, project = opened
    first = project.devices[0].node_id
    no_address = _add(catalog, project, "No address", no_address=True)
    no_line = _add(catalog, project, "No line", unassigned=True)
    loaded = _add(catalog, project, "Loaded")
    project.record_download(loaded, "full")
    project.set_device_commissioning(first, parameters_loaded=True)
    pid = project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    # A device whose product is not in the catalog has a row too.
    svc = project._svc  # pyright: ignore[reportPrivateUsage]
    segment = svc.device_segments(pid)[first]
    unknown = svc.add_device(
        pid,
        segment,
        "M-0001_H-1-1_P-1",
        address=77,
        name="Unknown product",
        hardware2program_ref_id="M-0001_H-1-1_HP-1",
        additional_addresses=2,
    )
    project.close()
    project.open(tmp_path / "p.xknx")

    service = CockpitService(project)
    rows = service.rows()
    assert [_shown(row) for row in rows] == _read_one_by_one(project)
    by_id = {row.node_id: row for row in rows}
    assert set(by_id) == {first, no_address, no_line, loaded, unknown}
    assert service.skipped_count() == 1
    assert [n for n, row in by_id.items() if row.product_data_missing] == [unknown]
    assert by_id[no_address].individual_address == ""
    assert by_id[no_line].individual_address == ""
    assert by_id[no_address].needs_attention
    assert by_id[loaded].loaded_count == 5
    assert by_id[first].loaded_count == 1


def test_an_edit_and_its_undo_show_right_away(
    opened: tuple[CatalogService, ProjectService],
) -> None:
    _catalog, project = opened
    node_id = project.devices[0].node_id
    service = CockpitService(project)
    before = [_shown(row) for row in service.rows()]
    project.set_device_commissioning(node_id, individual_address_loaded=True)
    assert service.rows()[0].loaded_count == 1
    assert project.undo()
    assert [_shown(row) for row in service.rows()] == before
    assert project.redo()
    assert service.rows()[0].loaded_count == 1


async def test_an_edit_by_an_mcp_client_shows_right_away(tmp_path: Path) -> None:
    _catalog, stored, _product = _project_with_device(tmp_path)
    stored.close()
    ctx = _build_ctx(tmp_path)
    ctx.api.catalog.import_knxprod(_fixture())
    project = ctx.api.project
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_open", path=str(tmp_path / "p.xknx"))
        (device,) = project.devices
        service = CockpitService(project)
        assert service.rows()[0].name == "Button"
        await _data(
            client, "project_rename_device", node_id=device.node_id, name="Hall"
        )
        assert [row.name for row in service.rows()] == ["Hall"]
    project.close()
