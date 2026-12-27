"""Creating many group addresses at once reads the addresses in use only once (#1104)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.tests.server_support import _FIXTURE, _data
from fastmcp import Client
from sqlalchemy import event

from editor_gui.plugins.project.tests.bulk_undo_support import _plugin
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.service import ProjectService

_USED = 5


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    """0/0/1, 0/0/2, 0/0/4, 0/0/6 and 1/1/1 are in use."""
    _, service, _ = _project_with_device(tmp_path)
    _use_some(service)
    yield service
    service.close()


def _use_some(proj: ProjectService) -> None:
    for address in ("0/0/1", "0/0/2", "0/0/4", "0/0/6", "1/1/1"):
        assert proj.create_group_address(address, "Used") is not None


@contextmanager
def _rows_in_use(proj: ProjectService) -> Iterator[list[int]]:
    """How many rows each read of the addresses in use gave."""
    reads: list[int] = []

    def fetched(_cursor: object, row: tuple[Any, ...]) -> tuple[Any, ...]:
        reads[-1] += 1
        return row

    def execute(_conn: object, cursor: Any, statement: str, *_: object) -> None:
        if statement.startswith("SELECT group_addresses.address AS") and (
            "group_addresses.address =" not in statement
        ):
            reads.append(0)
            cursor.row_factory = fetched

    assert proj.pid is not None
    engine = proj._svc._state(proj.pid).engine
    event.listen(engine, "before_cursor_execute", execute)
    try:
        yield reads
    finally:
        event.remove(engine, "before_cursor_execute", execute)


def _objects(proj: ProjectService) -> list[Any]:
    objects = proj.devices[0].get_visible_com_objects()
    return [co for co in objects if co.db_id is not None]


def _for_group_objects(proj: ProjectService, count: int) -> None:
    objects = (_objects(proj) * count)[:count]
    _plugin(proj).auto_create_gas(proj.devices[0], objects)


def _mass_linker(proj: ProjectService, count: int) -> None:
    first, second = _objects(proj)[:2]
    specs = [(first, second, "", f"Pair {n}") for n in range(count)]
    assert _plugin(proj).mass_link_objects(specs) == (count, [])


def _with_datapoint_type(proj: ProjectService, count: int) -> None:
    with proj.one_undo_step():
        for n in range(count):
            proj.create_group_address(None, f"New {n}", "1.001")


@pytest.mark.parametrize("count", [10, 100])
@pytest.mark.parametrize(
    "create", [_for_group_objects, _mass_linker, _with_datapoint_type]
)
def test_the_addresses_in_use_are_read_once(
    proj: ProjectService, create: Callable[[ProjectService, int], None], count: int
) -> None:
    before = {ga.address for ga in proj.group_addresses}
    cursor = proj.cursor
    with _rows_in_use(proj) as reads:
        create(proj, count)
    assert reads == [_USED]
    # The first free ones, in their order.
    new = [ga.address for ga in proj.group_addresses if ga.address not in before]
    assert new == [f"0/0/{n}" for n in range(1, count + 5) if f"0/0/{n}" not in before]
    assert proj.undo()
    assert {ga.address for ga in proj.group_addresses} == before
    assert proj.cursor == cursor


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
@pytest.mark.parametrize("atomic", [False, True])
async def test_a_batch_reads_them_once(tmp_path: Path, atomic: bool) -> None:
    from editor_mcp.tests.project_tools_support import _server

    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        _use_some(project)
        for count in (10, 100):
            used = len(project.group_addresses)
            operations = [
                {"op": "create_group_address", "params": {"name": f"New {n}"}}
                for n in range(count)
            ]
            with _rows_in_use(project) as reads:
                done = await _data(
                    client, "project_batch", operations=operations, atomic=atomic
                )
            assert done["ok"] == count
            assert reads == [used]


def test_the_place_of_the_device_is_read_once(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """For the names, however many group objects get a group address."""
    device = proj.devices[0]
    house = proj.create_space(None, "Building", "House")
    floor = proj.create_space(house, "Floor", "Ground")
    room = proj.create_space(floor, "Room", "Hall")
    assert room is not None and proj.set_device_space(device.node_id, room) is None
    objects = _objects(proj)[:3]
    before = {ga.id for ga in proj.group_addresses}
    read_tree = proj._svc.space_tree
    reads: list[object] = []

    def space_tree(*args: Any, **kwargs: Any) -> Any:
        reads.append(args)
        return read_tree(*args, **kwargs)

    monkeypatch.setattr(proj._svc, "space_tree", space_tree)
    template = "{building}/{floor}/{room} {address} {number} {n}"
    done = _plugin(proj).auto_create_gas(proj.devices[0], objects, "", template)
    assert (done.linked, done.refused) == (3, [])
    assert len(reads) <= 1
    assert [ga.name for ga in proj.group_addresses if ga.id not in before] == [
        f"House/Ground/Hall 1.1.1 {co.number} {n}" for n, co in enumerate(objects, 1)
    ]


def test_a_rejected_pair_gives_its_address_to_the_next(proj: ProjectService) -> None:
    """The Mass Linker takes a pair back that cannot be linked, and goes on."""
    first, second = _objects(proj)[:2]
    link = proj.link_com_object_to_ga

    def refuse_the_second(object_id: int, ga_id: int, *args: Any, **kwargs: Any) -> Any:
        ga = proj.get_group_address(ga_id)
        assert ga is not None
        if (object_id, ga.name) == (second.db_id, "Rejected"):
            return None
        return link(object_id, ga_id, *args, **kwargs)

    proj.link_com_object_to_ga = refuse_the_second  # type: ignore[method-assign]
    specs = [(first, second, "", name) for name in ("Rejected", "Kept")]
    count, errors = _plugin(proj).mass_link_objects(specs)
    assert (count, len(errors)) == (1, 1)
    assert {ga.name: ga.address for ga in proj.group_addresses}["Kept"] == "0/0/3"
