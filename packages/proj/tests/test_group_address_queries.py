"""All group addresses are read with their links and groups in a few queries, however many there
are: the Group Monitor and the views read them right after a project opened."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import event

from xknxeditor.proj import ProjectService
from xknxeditor.proj.models import Device, GroupAddress


def _project(tmp_path: Path, count: int) -> tuple[ProjectService, str, dict[int, int]]:
    """``count`` group addresses in main group 1, every other one linked to one group object
    (sending); the main group forces Security off. Returns the address ids by address."""
    svc = ProjectService()
    pid = svc.create(tmp_path / f"p{count}.xknx", f"P-{count}")
    area = svc.create_area(pid, 0, 2, "A")
    line = svc.create_line(pid, area, 1, "L")
    segment = next(
        ln.segments[0].id
        for a in svc.topology(pid, 0).areas
        for ln in a.lines
        if ln.id == line
    )
    device = svc.add_device(
        pid,
        segment,
        "M-1_H-1_P-1",
        address=1,
        hardware2program_ref_id="M-1_H-1_HP-1",
        com_objects=[("M-1_A-1_O-1_R-1", None)],
    )
    com_object = next(
        co.id for d in svc.devices(pid) if d.id == device for co in d.com_objects
    )
    ids = {
        0x0800 + i: svc.create_group_address(pid, 0, 0x0800 + i, f"GA {i}")
        for i in range(1, count + 1)
    }
    for i, ga_id in enumerate(ids.values()):
        if i % 2 == 0:
            svc.link_com_object(pid, com_object, ga_id, sending=True)
    main = next(r for r in svc.group_ranges(pid, 0) if r.range_start == 0x0800)
    svc.set_group_range_security(pid, main.id, "Off")
    return svc, pid, ids


def _read(svc: ProjectService, pid: str) -> tuple[int, list[object]]:
    """The group addresses read with nothing loaded yet, and the queries that took."""
    state = svc._state(pid)  # pyright: ignore[reportPrivateUsage]
    state.session.expire_all()
    queries: list[str] = []

    def record(*args: object) -> None:
        queries.append(str(args[2]))

    event.listen(state.engine, "after_cursor_execute", record)
    try:
        gas = svc.group_addresses(pid)
    finally:
        event.remove(state.engine, "after_cursor_execute", record)
    return len(queries), list(gas)


def test_group_addresses_take_the_same_queries_however_many(tmp_path: Path) -> None:
    few_svc, few_pid, _ = _project(tmp_path, 4)
    many_svc, many_pid, ids = _project(tmp_path, 40)
    few, _ = _read(few_svc, few_pid)
    many, gas = _read(many_svc, many_pid)
    assert many == few
    by_id = {ga.id: ga for ga in gas}  # type: ignore[attr-defined]
    linked = [by_id[ga_id] for i, ga_id in enumerate(ids.values()) if i % 2 == 0]
    unlinked = [by_id[ga_id] for i, ga_id in enumerate(ids.values()) if i % 2 == 1]
    assert all(len(ga.links) == 1 for ga in linked)
    assert all(ga.links == [] for ga in unlinked)
    assert all(ga.effective_security_mode == "Off" for ga in gas)  # type: ignore[attr-defined]
    few_svc.close(few_pid)
    many_svc.close(many_pid)


def test_address_for_link_reads_current_links_and_inherited_mode(
    tmp_path: Path,
) -> None:
    svc, pid, ids = _project(tmp_path, 2)
    try:
        first, second = ids.values()
        obj = next(co.id for d in svc.devices(pid) for co in d.com_objects)
        state = svc._state(pid)  # pyright: ignore[reportPrivateUsage]
        queries: list[str] = []

        def record(*args: object) -> None:
            queries.append(str(args[2]))

        event.listen(state.engine, "after_cursor_execute", record)
        try:
            with svc.address_for_link(pid, first, obj) as ga:
                assert ga is not None
                assert ga.effective_security_mode == "Off"
                assert ga.links == [obj]
        finally:
            event.remove(state.engine, "after_cursor_execute", record)
        # The display overview scans the entire device table for all security domains.
        assert not any("FROM devices" in sql for sql in queries)
        # One read each for the group object with device, the address with its
        # groups, and the links. A missing object cannot be linked.
        assert len(queries) <= 3
        with svc.address_for_link(pid, first, -1) as ga:
            assert ga is None

        with svc.address_for_link(pid, second, obj) as ga:
            assert ga is not None and not ga.links
            assert ga.datapoint_type is None
            svc.link_com_object(pid, obj, second, derive_datapoint_type="DPST-1-1")
        with svc.address_for_link(pid, second, obj) as ga:
            assert ga is not None and ga.links == [obj]
            assert ga.datapoint_type == "DPST-1-1"
        assert svc.undo(pid)
        with svc.address_for_link(pid, second, obj) as ga:
            assert ga is not None and not ga.links and ga.datapoint_type is None
        with svc.address_for_link(pid, -1, obj) as ga:
            assert ga is None
    finally:
        svc.close(pid)


def _read_bus_interfaces(
    svc: ProjectService, pid: str, bus_interfaces: str | None
) -> tuple[dict[str, list[int]], list[str], int]:
    """The group addresses of the device's bus interfaces with ``bus_interfaces`` stored and
    nothing loaded yet, the queries that took and the group address rows loaded as objects."""
    state = svc._state(pid)  # pyright: ignore[reportPrivateUsage]
    device = state.session.query(Device).one()
    device.extra_subtrees = (
        None if bus_interfaces is None else {"BusInterfaces": bus_interfaces}
    )
    state.session.commit()
    node = device.id
    state.session.expunge_all()
    queries: list[str] = []
    loaded: list[object] = []

    def record(*args: object) -> None:
        queries.append(str(args[2]))

    def load(target: object, _context: object) -> None:
        loaded.append(target)

    event.listen(state.engine, "after_cursor_execute", record)
    event.listen(GroupAddress, "load", load)
    try:
        assigned = svc.bus_interface_group_addresses(pid, node)
    finally:
        event.remove(state.engine, "after_cursor_execute", record)
        event.remove(GroupAddress, "load", load)
    return assigned, queries, len(loaded)


@pytest.mark.parametrize(
    "bus_interfaces",
    [
        None,
        "<BusInterfaces />",
        '<BusInterfaces><BusInterface RefId="BI-1" /></BusInterfaces>',
        '<BusInterfaces><BusInterface RefId="BI-1"><Connectors><Connector />'
        "</Connectors></BusInterface></BusInterfaces>",
    ],
)
def test_a_device_without_bus_interface_links_reads_no_group_addresses(
    tmp_path: Path, bus_interfaces: str | None
) -> None:
    # A coupler's filter table asks this of every device of the project.
    svc, pid, _ = _project(tmp_path, 3)
    try:
        assigned, queries, _ = _read_bus_interfaces(svc, pid, bus_interfaces)
        assert assigned == {}
        assert not any("FROM group_addresses" in sql for sql in queries)
    finally:
        svc.close(pid)


def test_bus_interface_links_are_read_without_loading_the_group_addresses(
    tmp_path: Path,
) -> None:
    svc, pid, _ = _project(tmp_path, 3)
    try:
        state = svc._state(pid)  # pyright: ignore[reportPrivateUsage]
        for ga in state.session.query(GroupAddress):
            ga.source_id = f"P-OLD-0_GA-{ga.address}"
        state.session.commit()
        assigned, queries, loaded = _read_bus_interfaces(
            svc,
            pid,
            "<BusInterfaces>"
            '<BusInterface RefId="BI-1"><Connectors>'
            '<Connector GroupAddressRefId="P-NEW-0_GA-2050" />'
            '<Connector GroupAddressRefId="P-NEW-0_GA-2049" />'
            '<Connector GroupAddressRefId="P-NEW-0_GA-7" /></Connectors></BusInterface>'
            '<BusInterface RefId="BI-2"><Connectors>'
            '<Connector GroupAddressRefId="P-NEW-0_GA-7" /></Connectors></BusInterface>'
            '<BusInterface RefId="BI-3"><Connectors>'
            '<Connector GroupAddressRefId="P-NEW-0_GA-2051" /></Connectors></BusInterface>'
            "</BusInterfaces>",
        )
        # In the order of the connectors; one to an unknown group address is left out.
        assert assigned == {"BI-1": [0x0802, 0x0801], "BI-3": [0x0803]}
        assert sum("FROM group_addresses" in sql for sql in queries) == 1
        assert loaded == 0
    finally:
        svc.close(pid)


def test_the_bus_interfaces_of_all_devices_are_read_together(tmp_path: Path) -> None:
    svc, pid, _ = _project(tmp_path, 3)
    try:
        state = svc._state(pid)  # pyright: ignore[reportPrivateUsage]
        first = state.session.query(Device).one()
        assert first.segment_id is not None
        first_id = first.id
        second, third, unplaced = (
            svc.add_device(
                pid, segment, "M-1_H-1_P-1", address=address, additional_addresses=count
            )
            for segment, address, count in (
                (first.segment_id, 2, 3),
                (first.segment_id, 3, 0),
                (None, None, 1),
            )
        )
        svc.set_additional_address(pid, second, 2, None)
        for ga in state.session.query(GroupAddress):
            ga.source_id = f"P-1-0_GA-{ga.address}"
        interfaces = (
            '<BusInterfaces><BusInterface RefId="BI-1"><Connectors>'
            '<Connector GroupAddressRefId="P-1-0_GA-{}" />'
            "</Connectors></BusInterface></BusInterfaces>"
        )
        for device_id, address in ((second, 0x0802), (third, 0x0801), (first_id, 7)):
            state.session.get_one(Device, device_id).extra_subtrees = {
                "BusInterfaces": interfaces.format(address)
            }
        state.session.commit()
        state.session.expunge_all()
        queries: list[str] = []

        def record(*args: object) -> None:
            queries.append(str(args[2]))

        event.listen(state.engine, "after_cursor_execute", record)
        try:
            assigned = svc.all_bus_interface_group_addresses(pid)
            in_use = svc.additional_addresses_in_use(pid)
        finally:
            event.remove(state.engine, "after_cursor_execute", record)
        # The first device's is to an unknown group address.
        assert assigned == {second: {"BI-1": [0x0802]}, third: {"BI-1": [0x0801]}}
        assert set(in_use) == {second}
        assert set(in_use[second]) == {1, 3}
        assert len(queries) == 3
        for device in (first_id, second, third, unplaced):
            assert svc.bus_interface_group_addresses(pid, device) == assigned.get(
                device, {}
            )
            assert {
                entry.index: entry.address
                for entry in svc.additional_addresses(pid, device)
                if entry.address is not None
            } == in_use.get(device, {})
    finally:
        svc.close(pid)
