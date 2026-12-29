"""The building tree, the trades and the devices in no room are read again after every edit, as the
Buildings view shows them: as plain values, in as many queries for a large project as for a small
one."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from sqlalchemy import event, text

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.service import (
    FunctionGroupAddressInfo,
    FunctionInfo,
    SpaceDeviceInfo,
    SpaceInfo,
    TradeDeviceInfo,
    TradeInfo,
)
from xknxeditor.proj.models import (
    Device,
    Function,
    FunctionGroupAddress,
    GroupAddress,
    Installation,
    Space,
    Trade,
    TradeDevice,
)

type _Project = tuple[ProjectService, str]


@pytest.fixture
def project(tmp_path: Path) -> Iterator[_Project]:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-READ")
    yield svc, pid
    svc.close(pid)


def _segments(svc: ProjectService, pid: str) -> dict[str, int]:
    return {
        f"{area.address}.{line.address}": line.segments[0].id
        for area in svc.topology(pid, 0).areas
        for line in area.lines
    }


def _device(svc: ProjectService, pid: str, address: str, name: str = "") -> int:
    line, octet = address.rsplit(".", 1)
    return svc.add_device(
        pid,
        _segments(svc, pid)[line],
        "M-1_H-1_P-1",
        address=int(octet),
        name=name,
        product_name="Product",
        hardware_name="Hardware",
        manufacturer_name="Maker",
        order_number="AKD-0201.02",
    )


def _info(device: int, address: str | None, name: str = "") -> SpaceDeviceInfo:
    return SpaceDeviceInfo(
        id=device,
        name=name,
        individual_address=address,
        description="",
        product_name="Product",
        hardware_name="Hardware",
        manufacturer_name="Maker",
        order_number="AKD-0201.02",
    )


def test_the_tree_holds_devices_and_functions_in_their_order(project: _Project) -> None:
    svc, pid = project
    area = svc.create_area(pid, 0, 2, "Second")
    svc.create_line(pid, area, 1, "Line")
    house = svc.space_tree(pid, 0)[0].id
    late = svc.create_space(pid, 0, "Room", "Room 10", parent_id=house)
    early = svc.create_space(pid, 0, "Room", "room 2", parent_id=house)
    svc.set_space_number(pid, early, "0.2")
    svc.set_space_description(pid, early, "South")
    places = [
        (_device(svc, pid, "2.1.1", "Far"), "2.1.1", "Far"),
        (_device(svc, pid, "1.1.10", "Ten"), "1.1.10", "Ten"),
        (_device(svc, pid, "1.1.9", "Nine"), "1.1.9", "Nine"),
        (_device(svc, pid, "1.1.20", "On no line"), None, "On no line"),
        (_device(svc, pid, "1.1.21", "Parked"), None, "Parked"),
    ]
    far, ten, nine, loose, parked = (device for device, _address, _name in places)
    for device in (far, ten, nine, loose, parked):
        svc.set_device_space(pid, device, early)
    svc.unlink_device(pid, loose)
    svc.park_device(pid, parked)
    first = svc.create_function(pid, early, "FT-1", "Light")
    second = svc.create_function(pid, early, "FT-6", "Dimmer")
    on, off = (
        svc.create_group_address(pid, 0, raw, name)
        for raw, name in ((0x0802, "On"), (0x0801, ""))
    )
    links = [
        svc.add_function_group_address(pid, second, ga, role)
        for ga, role in ((on, "SwitchOnOff"), (off, "InfoOnOff"))
    ]

    (building,) = svc.space_tree(pid, 0)
    assert building.id == house and [c.id for c in building.children] == [early, late]
    room = building.children[0]
    infos = {
        device: _info(*place)
        for device, place in zip((far, ten, nine, loose, parked), places, strict=True)
    }
    assert room == SpaceInfo(
        id=early,
        name="room 2",
        space_type="Room",
        number="0.2",
        usage_text="",
        description="South",
        children=[],
        # In the order of their addresses, those without one last.
        devices=[infos[d] for d in (nine, ten, far, loose, parked)],
        functions=[
            FunctionInfo(first, "Light", "FT-1", "", []),
            FunctionInfo(
                second,
                "Dimmer",
                "FT-6",
                "",
                [
                    FunctionGroupAddressInfo(
                        links[0], on, "1/0/2", "SwitchOnOff", "On", "SwitchOnOff"
                    ),
                    FunctionGroupAddressInfo(
                        links[1], off, "1/0/1", "InfoOnOff", "", "InfoOnOff"
                    ),
                ],
            ),
        ],
        puid=room.puid,
    )
    # Each has a lasting number of its own.
    numbers = {building.puid, *(space.puid for space in building.children)}
    assert len(numbers) == 3 and None not in numbers
    assert building.children[1].devices == [] == building.children[1].functions
    # The list of all devices has those without an address last too.
    assert svc.space_devices(pid, 0) == [
        infos[d] for d in (nine, ten, far, loose, parked)
    ]
    assert svc.unassigned_devices(pid, 0) == []
    for device in (ten, far, loose):
        svc.set_device_space(pid, device, None)
    assert svc.unassigned_devices(pid, 0) == [infos[d] for d in (ten, far, loose)]


def test_a_device_on_no_line_is_listed_in_one_installation(project: _Project) -> None:
    svc, pid = project
    on_line, in_room, nowhere = (
        _device(svc, pid, f"1.1.{octet}") for octet in (1, 2, 3)
    )
    session = svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    second = Installation(index=1, name="Second")
    session.add(second)
    session.flush()
    room = Space(installation_id=second.id, space_type="Room", name="R", order=0)
    session.add(room)
    session.commit()
    svc.set_device_space(pid, in_room, room.id)
    # Its line tells the installation of a device, not its room.
    assert [d.id for d in svc.space_devices(pid, 0)] == [on_line, in_room, nowhere]
    assert svc.space_devices(pid, 1) == []

    svc.unlink_device(pid, in_room)
    svc.unlink_device(pid, nowhere)
    assert [d.id for d in svc.space_devices(pid, 0)] == [on_line, nowhere]
    assert [d.id for d in svc.space_devices(pid, 1)] == [in_room]
    assert [d.id for d in svc.unassigned_devices(pid, 0)] == [on_line, nowhere]
    assert svc.unassigned_devices(pid, 1) == []


def test_trades_hold_their_devices_in_the_order_they_were_added(
    project: _Project,
) -> None:
    svc, pid = project
    second = _device(svc, pid, "1.1.2", "Two")
    first = _device(svc, pid, "1.1.1", "One")
    light = svc.create_trade(pid, 0, "Lighting")
    heating = svc.create_trade(pid, 0, "Heating")
    inside = svc.create_trade(pid, 0, "Inside", parent_id=light)
    outside = svc.create_trade(pid, 0, "Outside", parent_id=light)
    svc.set_trade_field(pid, inside, "number", "7")
    svc.add_trade_device(pid, inside, second)
    svc.add_trade_device(pid, inside, first)
    tree = svc.trade_tree(pid, 0)
    links = [link.link_id for link in tree[0].children[0].devices]
    assert links == sorted(links)
    assert tree == [
        TradeInfo(
            light,
            "Lighting",
            "",
            "",
            [
                TradeInfo(
                    inside,
                    "Inside",
                    "7",
                    "",
                    [],
                    [
                        TradeDeviceInfo(links[0], _info(second, "1.1.2", "Two")),
                        TradeDeviceInfo(links[1], _info(first, "1.1.1", "One")),
                    ],
                ),
                TradeInfo(outside, "Outside", "", "", [], []),
            ],
            [],
        ),
        TradeInfo(heating, "Heating", "", "", [], []),
    ]


_READS: dict[str, Callable[[ProjectService, str], object]] = {
    "spaces": lambda svc, pid: svc.space_tree(pid, 0),
    "trades": lambda svc, pid: svc.trade_tree(pid, 0),
    "unassigned": lambda svc, pid: svc.unassigned_devices(pid, 0),
}


def _fill(svc: ProjectService, pid: str, start: int, count: int) -> None:
    """``count`` rooms and trades, each with a device and a function with a group address, and as
    many devices in no room."""
    house = svc.space_tree(pid, 0)[0].id
    for n in range(start, start + count):
        room = svc.create_space(pid, 0, "Room", f"Room {n}", parent_id=house)
        device = _device(svc, pid, f"1.1.{n + 1}")
        svc.set_device_space(pid, device, room)
        _device(svc, pid, f"1.1.{n + 101}")
        trade = svc.create_trade(pid, 0, f"Trade {n}")
        svc.add_trade_device(pid, trade, device)
        function = svc.create_function(pid, room, "FT-1", "Light")
        ga = svc.create_group_address(pid, 0, 0x0801 + n, "GA")
        svc.add_function_group_address(pid, function, ga, "SwitchOnOff")


@pytest.mark.parametrize("read", _READS.values(), ids=_READS)
def test_reading_builds_no_database_objects_and_takes_the_same_queries_for_more(
    project: _Project, read: Callable[[ProjectService, str], object]
) -> None:
    svc, pid = project
    session = svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    engine = session.get_bind()
    built: list[object] = []
    statements: list[str] = []

    def loaded(target: object, _context: object) -> None:
        built.append(target)

    def executed(*args: object) -> None:
        statements.append(str(args[2]))

    def queries() -> int:
        """How many queries the ``read`` after an edit takes."""
        svc.rename_space(pid, svc.space_tree(pid, 0)[0].id, f"House {len(statements)}")
        session.expunge_all()
        built.clear()
        statements.clear()
        read(svc, pid)
        return len(statements)

    models = (
        Space,
        Device,
        Function,
        FunctionGroupAddress,
        GroupAddress,
        Trade,
        TradeDevice,
    )
    for model in models:
        event.listen(model, "load", loaded)
    event.listen(engine, "before_cursor_execute", executed)
    try:
        _fill(svc, pid, 0, 2)
        few = queries()
        assert built == []
        _fill(svc, pid, 2, 8)
        assert queries() == few
        assert built == []
    finally:
        for model in models:
            event.remove(model, "load", loaded)
        event.remove(engine, "before_cursor_execute", executed)


def test_a_device_on_a_missing_segment_has_no_address(project: _Project) -> None:
    """Only a damaged file has one; the others in its room still show."""
    svc, pid = project
    room = svc.create_space(pid, 0, "Room", "R", parent_id=svc.space_tree(pid, 0)[0].id)
    lost, other = (_device(svc, pid, f"1.1.{n}") for n in (5, 6))
    for device in (lost, other):
        svc.set_device_space(pid, device, room)
    session = svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    session.commit()
    session.execute(text("PRAGMA foreign_keys = OFF"))
    session.execute(
        text("UPDATE devices SET segment_id = 999 WHERE id = :id"), {"id": lost}
    )
    session.commit()
    devices = svc.space_tree(pid, 0)[0].children[0].devices
    assert devices == [_info(other, "1.1.6"), _info(lost, None)]
