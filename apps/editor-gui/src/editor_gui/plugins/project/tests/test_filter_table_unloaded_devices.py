"""A device whose product data is missing counts for the filter tables of the couplers: its links
are in the project, and a table without them blocks telegrams the coupler has to route."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import event

from editor_gui.plugins.project.tests.filter_table_unloaded_devices_support import (
    _device,
    _downloaded,
    _shown,
)
from editor_gui.plugins.project.tests.filter_table_unloaded_devices_support import (
    lines as lines,
)
from editor_gui.plugins.project.tests.filter_table_unloaded_devices_support import (
    reopen as reopen,
)
from packages.download.tests.conftest import FakeDevice
from packages.download.tests.verify_mode_and_filter_clear_support import (
    _app,
    _coupler,
    _filter_write,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _INSIDE,
    _OUTSIDE,
    _SHARED,
    _link_across,
    _TwoLines,
)
from xknxeditor.download.filter_table import (
    FILTER_TABLE_SIZE,
    addresses_in_filter_table,
)
from xknxeditor.download.image import build_image
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.proj.models import Device as DeviceRow
from xknxeditor.proj.models import GroupAddress

_TUNNEL, _SPARE = 0x0A03, 0x0A04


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


@pytest.mark.parametrize(
    "missing", [(), ("inside",), ("outside",), ("inside", "outside")]
)
def test_a_shared_individual_address_keeps_the_links_of_both_devices(
    lines: _TwoLines,
    reopen: Callable[..., ProjectService],
    missing: tuple[str, ...],
) -> None:
    """An imported project can give an address twice: neither device's links replace the
    other's."""
    with sqlite3.connect(lines.path) as db:
        db.execute(
            "UPDATE devices SET address = 5, segment_id ="
            " (SELECT segment_id FROM devices WHERE id = ?) WHERE id = ?",
            (lines.inside, lines.outside),
        )
    project = reopen(*(getattr(lines, side) for side in missing))
    links = project._all_device_group_addresses()
    assert links[0x1105] == {_SHARED, _INSIDE, _OUTSIDE}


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
