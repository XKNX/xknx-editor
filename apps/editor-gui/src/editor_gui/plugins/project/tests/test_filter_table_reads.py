"""The filter tables of all couplers are computed from reads made for the whole project: as many
queries for many devices, bus interfaces and couplers as for a few, with the same tables as from
the reads of each device, and nothing kept from before a change."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import event

from editor_gui.plugins.project.tests.filter_table_unloaded_devices_support import (
    _device,
)
from editor_gui.plugins.project.tests.tunnel_group_addresses_support import _Site, site
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.downloads import (
    _parse_individual_address,
)
from xknxeditor.app.plugins.project.tests.tunnel_group_addresses_support import (
    _FIRST,
    _SECOND,
)
from xknxeditor.download.filter_table import (
    addresses_in_filter_table,
    routed_group_addresses,
)
from xknxeditor.proj.models import GroupAddress, GroupRange, Line

__all__ = ["site"]


def _object(project: ProjectService, node_id: int) -> int:
    return next(
        co.db_id for co in _device(project, node_id).com_objects if co.db_id is not None
    )


def _add_line(site: _Site, area_number: int, number: int, *linked: str) -> int:
    """A line with a coupler at x.y.0 and an interface at x.y.1, both loaded: a group object of
    the interface has the first of ``linked``, its first tunnel (in use) the others and its
    second one (without an address) 1/0/2. Returns the interface."""
    project = site.project
    area = next(a for a in project.get_areas() if a.area_number == area_number)
    line_id = next(
        (ln.id for ln in project.get_lines(area.id) if ln.line_number == number), None
    ) or project.create_line(area.id, number, f"Line {number}", "MT-0")
    assert line_id is not None
    line = project.find_line(line_id)
    model = _device(project, site.lines.inside)
    assert line is not None and model.app is not None
    product = next(
        p
        for p in project._catalog.get_products()
        if p.application_id == model.app.id and p.hardware2program_ref_id
    )
    nodes: list[int] = []
    for address in (0, 1):
        node = project.add_device(
            product.product_ref_id,
            product.hardware2program_ref_id,
            f"Device {address}",
            model.app,
            segment_id=line.main_segment_id,
            address=address,
        )
        assert node is not None
        nodes.append(node)
    coupler, interface = nodes
    first, *others = map(site.ga, linked)
    assert project.link_com_object_to_ga(_object(project, interface), first) is not None
    project.set_additional_address(
        interface, 1, f"{area_number}.{number}.{250 - number}"
    )
    project.set_additional_address(interface, 2, None)
    project.change_bus_interface_group_addresses(interface, _FIRST, add=others)
    project.change_bus_interface_group_addresses(
        interface, _SECOND, add=[site.ga("1/0/2")]
    )
    for node in (coupler, interface):
        communication = project.group_communication_for(_device(project, node))
        assert communication is not None
        project.record_download(node, "full", filter_table=communication.filter_table)
    return interface


def _add_area(project: ProjectService, number: int) -> None:
    area = project.create_area(number, f"Area {number}")
    assert area is not None
    if not any(ln.line_number == 0 for ln in project.get_lines(area)):
        assert project.create_line(area, 0, "Main", "MT-5") is not None


def _statements(project: ProjectService, read: Callable[[], object]) -> int:
    """How many SQL statements ``read`` takes after a change, with the lists that every view
    reads anyway (the devices, the group addresses, the links, the topology) already there."""
    project._bump()
    assert project.devices and project.group_addresses and project.device_links()
    assert project.device_segments() and project._coupler_node_ids()
    project.get_lines(project.get_areas()[0].id)
    assert project._pid is not None
    engine = project._svc._state(project._pid).engine
    count = 0

    def record(*_args: Any) -> None:
        nonlocal count
        count += 1

    event.listen(engine, "before_cursor_execute", record)
    try:
        assert read()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return count


def test_more_devices_interfaces_and_couplers_take_no_more_statements(
    site: _Site,
) -> None:
    project, coupler = site.project, site.lines.coupler
    site.change(add=[site.ga("1/0/3")])
    # Its loaded table is outdated, and a device linked to one it routes is not loaded.
    project.set_device_commissioning(
        site.lines.outside, communication_part_loaded=False
    )
    reads: dict[str, Callable[[], object]] = {
        "one table": lambda: project.group_communication_for(_device(project, coupler)),
        "shown table": lambda: project.coupler_filter_table(coupler),
        "all, for the hint": project.couplers_needing_download,
        "all, for what they route": project._routed_counts,
        "all, with what is loaded unknown": lambda: (
            project._couplers_of_unloaded_devices(project._coupler_node_ids())
        ),
    }
    before = {name: _statements(project, read) for name, read in reads.items()}
    couplers = len(project._coupler_node_ids())
    for number in (3, 4, 5):
        _add_line(site, 1, number, "1/0/1", "1/0/3")
    assert len(project._coupler_node_ids()) == couplers + 3
    after = {name: _statements(project, read) for name, read in reads.items()}
    assert after == before


def _one_by_one(project: ProjectService) -> dict[str, list[int]]:
    """By coupler address: what it routes, from the reads of each device on its own."""
    assert project._pid is not None
    svc, pid = project._svc, project._pid
    raw = {ga.id: ga.raw for ga in project.group_addresses}
    links: dict[int, set[int]] = {}
    for device in project.devices:
        address = _parse_individual_address(device.individual_address)
        assert address is not None
        found = {
            raw[link.group_address_id]
            for co in device.com_objects
            if co.db_id is not None
            for link in project.get_links_for_com_object(co.db_id)
        }
        in_use = {
            f"BI-{entry.index}"
            for entry in svc.additional_addresses(pid, device.node_id)
            if entry.address is not None
        } | {"BI-0"}
        assigned = svc.bus_interface_group_addresses(pid, device.node_id)
        for ref, addresses in assigned.items():
            if ref in in_use:
                found.update(addresses)
        links[address] = found
    result: dict[str, list[int]] = {}
    for node_id in project._coupler_node_ids():
        text = _device(project, node_id).individual_address
        coupler = _parse_individual_address(text)
        assert coupler is not None
        inside = {
            ga for ia, gas in links.items() if ia >> 8 == coupler >> 8 for ga in gas
        }
        outside = {
            ga for ia, gas in links.items() if ia >> 8 != coupler >> 8 for ga in gas
        }
        unfiltered, additional = svc.coupler_pass_through(pid, coupler)
        result[text] = routed_group_addresses(
            inside, outside, unfiltered=unfiltered, additional=additional
        )
    return result


def _tables(project: ProjectService) -> dict[str, list[int]]:
    """By coupler address: the group addresses in its table, the same however it is computed
    (for the download, for the view, and for all couplers together)."""
    links = project._all_device_group_addresses()
    pass_through = project._pass_through_of(project._coupler_node_ids())
    counts = project._routed_counts()
    result: dict[str, list[int]] = {}
    for node_id in project._coupler_node_ids():
        device = _device(project, node_id)
        address = _parse_individual_address(device.individual_address)
        communication = project.group_communication_for(device)
        shown = project.coupler_filter_table(node_id)
        assert address is not None and shown is not None
        assert communication is not None and communication.filter_table is not None
        together = project._filter_table_for(device, address, links, pass_through)
        assert together == communication.filter_table
        table = addresses_in_filter_table(together)
        assert [entry.raw for entry in shown.entries] == table
        assert counts[node_id] == len(table)
        result[device.individual_address] = table
    return result


def test_the_tables_are_those_from_the_reads_of_each_device(site: _Site) -> None:
    project = site.project
    ids = {
        address: project.create_group_address(address, "GA")
        for address in ("1/1/1", "2/0/1", "2/1/1")
    }
    _add_area(project, 2)
    _add_line(site, 1, 3, "1/0/2", "1/0/3")
    _add_line(site, 2, 1, "1/0/3", "1/1/1")
    _add_line(site, 2, 2, "1/1/1", "1/0/1")
    linked = {
        "1.1.0": [0x0801, 0x0802],
        "1.3.0": [0x0802, 0x0803],
        "2.1.0": [0x0803, 0x0901],
        "2.2.0": [0x0801, 0x0901],
    }
    assert _tables(project) == _one_by_one(project) == linked

    # Addresses that pass whatever is linked: one of its own, those of a whole main group, and
    # those listed for one line.
    assert project._pid is not None
    session = project._svc._state(project._pid).session
    session.get_one(GroupAddress, site.ga("1/0/2")).unfiltered = True
    in_group = session.get_one(GroupAddress, ids["2/1/1"]).group_range_id
    main = session.get_one(GroupRange, in_group)
    while main.parent_id is not None:
        main = session.get_one(GroupRange, main.parent_id)
    main.unfiltered = True
    line = next(
        ln.id
        for area in project.get_areas()
        for ln in project.get_lines(area.id)
        if (area.area_number, ln.line_number) == (2, 1)
    )
    row = session.get_one(Line, line)
    row.additional_group_addresses = "2305, 4660"
    session.commit()
    project._bump()
    always = {0x0802, 0x1001, 0x1101}
    passing = {
        coupler: sorted(
            {*table, *always, *((0x0901, 0x1234) if coupler == "2.1.0" else ())}
        )
        for coupler, table in linked.items()
    }
    assert _tables(project) == _one_by_one(project) == passing


def test_with_every_group_unfiltered_everything_passes(site: _Site) -> None:
    project, coupler = site.project, site.lines.coupler
    assert _tables(project) == {"1.1.0": [0x0801]}
    assert project._pid is not None
    session = project._svc._state(project._pid).session
    for group in session.query(GroupRange):
        group.unfiltered = True
    session.commit()
    project._bump()
    assert _tables(project) == {"1.1.0": [0x0801, 0x0802, 0x0803]}
    assert project.couplers_needing_download() == {coupler}


def test_a_parameter_of_the_coupler_does_not_change_its_table(site: _Site) -> None:
    """Whether a coupler uses its table or lets everything through is one of its parameters:
    the table stays the one for filtering."""
    project, coupler = site.project, site.lines.coupler
    site.change(add=[site.ga("1/0/3")])
    before = _tables(project)
    app, pid = _device(project, coupler).app, project._pid
    assert app is not None and pid is not None
    ref = next(iter(app.program.static.parameter_refs.parameter_ref)).id
    project._svc.set_parameter(pid, coupler, ref, "1")
    project._bump()
    assert _tables(project) == before == {"1.1.0": [0x0801, 0x0803]}


def test_each_change_is_in_the_next_table(site: _Site) -> None:
    project, coupler = site.project, site.lines.coupler
    outside = site.lines.outside

    def check(*routed: int) -> None:
        assert _tables(project) == _one_by_one(project) == {"1.1.0": [*routed]}
        # The hint compares with the table that was loaded, 1/0/1 only.
        outdated = {coupler} if routed != (0x0801,) else set[int]()
        assert project.couplers_needing_download() == outdated

    check(0x0801)
    link = project.link_com_object_to_ga(_object(project, outside), site.ga("1/0/2"))
    assert link is not None
    check(0x0801, 0x0802)
    project.unlink_com_object_from_ga(link)
    check(0x0801)
    site.change(add=[site.ga("1/0/3")])
    check(0x0801, 0x0803)
    project.set_additional_address(site.lines.inside, 1, None)
    check(0x0801)
    project.set_additional_address(site.lines.inside, 1, "1.1.251")
    check(0x0801, 0x0803)
    project.undo()
    check(0x0801)
    project.redo()
    site.change(remove=[site.ga("1/0/3")])
    check(0x0801)
    # The other line's device moves behind the coupler, and back.
    assert project.set_device_individual_address(outside, "1.2.7", "1.1.7")
    check()
    project.undo()
    check(0x0801)
