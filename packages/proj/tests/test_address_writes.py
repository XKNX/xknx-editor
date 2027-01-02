"""The count of the writes that can change the group addresses as they are listed: while it stays
the same, a new read gives the same list and tree."""

from __future__ import annotations

import base64
import json
import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, text

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core import events as ev
from xknxeditor.proj.core.address_writes import (
    UNRELATED_COLUMNS,
    UNRELATED_TABLES,
    changes_addresses,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.fdsk import Fdsk
from xknxeditor.proj.core.ga_export import GaAddress, GaExport, GaRange
from xknxeditor.proj.core.ga_security import SecurityContext
from xknxeditor.proj.core.medium import MEDIUM_IP, MEDIUM_RF, MEDIUM_TP
from xknxeditor.proj.models import Base, Device

_TOOL_KEY = base64.b64encode(bytes(range(32, 48))).decode("ascii")
_PASSWORD = "Projekt-Passwort-9"
_INTERFACES = (
    '<BusInterfaces><BusInterface RefId="BI-1"><Connectors>'
    '<Connector GroupAddressRefId="P-0ABC-0_GA-9" />'
    "</Connectors></BusInterface></BusInterfaces>"
)


class _Couplers(SecurityContext):
    """Every device numbered 0 is a coupler that can be used as a Security Proxy, and every bus
    interface is on the first additional address."""

    def coupler(self, device: Device) -> tuple[bool, bool]:
        return device.address == 0, device.address == 0

    def interface_index(self, device: Device, ref_id: str) -> int:
        return 1


class _Project:
    """A project with secured and plain group addresses, read as a view that keeps what it read
    while the count of the writes stays the same. What is secured depends on the links, the Tool
    Keys, the additional address of a bus interface and the lines: the coupler of 1.1 is a
    Security Proxy between the securely commissioned device below it and the plain one in 1.2."""

    def __init__(self, path: Path) -> None:
        self.svc = ProjectService()
        self.pid = self.svc.create(path, "P-0ABC", building_name="House")
        svc, pid = self.svc, self.pid
        area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
        self.area = area.id
        lines = {ln.address: ln for ln in area.lines}
        self.line = lines[1].id
        self.segment = lines[1].segments[0].id
        other = svc.create_line(pid, self.area, 2, "Two")
        self.other_segment = next(
            ln.segments[0].id
            for a in svc.topology(pid, 0).areas
            for ln in a.lines
            if ln.id == other
        )
        self.coupler, self.secure, self.plain = (
            svc.add_device(
                pid,
                segment,
                "M-1_H-1_P-1",
                address=address,
                hardware2program_ref_id="M-1_H-1_HP-1",
                application_program_ref_id="M-1_A-1",
                parameters=[("M-1_A-1_P-1_R-1", "1")],
                com_objects=[("M-1_A-1_O-1_R-1", None), ("M-1_A-1_O-2_R-2", None)],
                additional_addresses=1,
            )
            for segment, address in (
                (self.segment, 0),
                (self.segment, 5),
                (self.other_segment, 6),
            )
        )
        self.gas = [
            svc.create_group_address(pid, 0, raw, f"GA {raw:04x}")
            for raw in (0x0801, 0x0802, 0x0901, 0x1001)
        ]
        self.objects = {d.id: [o.id for o in d.com_objects] for d in svc.devices(pid)}
        for device, number, ga in (
            (self.secure, 0, 0),
            (self.plain, 0, 1),
            (self.secure, 1, 2),
            (self.plain, 1, 2),
        ):
            svc.link_com_object(
                pid, self.objects[device][number], self.gas[ga], sending=True
            )
        svc.set_additional_address(pid, self.secure, 1, 98)
        svc.close(pid)
        with closing(sqlite3.connect(path)) as db, db:
            key = {"Security": f'<Security ToolKey="{_TOOL_KEY}" />'}
            db.executemany(
                "UPDATE devices SET extra_subtrees = ? WHERE id = ?",
                [
                    (json.dumps(key), self.coupler),
                    (json.dumps(key | {"BusInterfaces": _INTERFACES}), self.secure),
                ],
            )
            db.execute(
                "UPDATE group_addresses SET source_id = 'P-0ABC-0_GA-9' WHERE id = ?",
                (self.gas[3],),
            )
        self.pid = svc.open(path)
        svc.set_project_password(pid, _PASSWORD)
        svc.set_security_context(pid, _Couplers())
        self.link_writes = svc.device_link_writes(pid)
        self.links = svc.device_links(pid)
        self.at = -1
        self.shown: Any = None
        self.keeps: dict[str, bool] = {}
        self.check("start")
        assert {ga.id for _range, ga in self.shown[0] if ga.data_secure} == {
            self.gas[0],
            self.gas[2],
            self.gas[3],
        }

    def fresh(self) -> Any:
        """The list and the trees, with nothing used that was read before."""
        svc, pid = self.svc, self.pid
        state = svc._state(pid)  # pyright: ignore[reportPrivateUsage]
        state.session.expire_all()
        state.listed = None
        svc.set_security_context(pid, _Couplers())
        return svc.grouped_addresses(pid), [
            svc.group_ranges(pid, inst.index) for inst in svc.installations(pid)
        ]

    def check(self, step: str) -> None:
        """Compare what the view shows with a new read, and note whether it was kept. The
        changed addresses alone read again give the same as well."""
        version = self.svc.device_link_writes(self.pid)
        links = self.svc.device_links(self.pid)
        if version == self.link_writes:
            assert links == self.links, step
        self.link_writes, self.links = version, links
        count = self.svc.address_writes(self.pid)
        kept = count == self.at
        listed = self.svc.grouped_addresses(self.pid)
        fresh = self.fresh()
        assert listed == fresh[0], step
        if kept:
            assert self.shown == fresh, step
        self.keeps[step] = kept
        self.shown, self.at = fresh, self.svc.address_writes(self.pid)

    def append(self, event: ev.Event) -> None:
        self.svc._state(self.pid).store.append(event)  # pyright: ignore[reportPrivateUsage]


@pytest.fixture
def project(tmp_path: Path) -> Iterator[_Project]:
    made = _Project(tmp_path / "p.xknx")
    yield made
    made.svc.close(made.pid)


def _event_types(event_type: str, data: dict[str, Any]) -> set[str]:
    found = {event_type}
    for inner in data.get("events", []) if event_type == "Composite" else []:
        found |= _event_types(str(inner["type"]), inner["data"])
    return found


def _steps(p: _Project) -> list[Callable[[], object]]:
    """Edits that together make every kind of event, each on the state the ones before left."""
    svc, pid, new = p.svc, p.pid, dict[str, Any]()
    first, second = p.objects[p.secure]

    def keep(name: str, make: Callable[[], object]) -> Callable[[], None]:
        def run() -> None:
            new[name] = make()

        return run

    def link_of(com_object: int) -> int:
        return svc.com_object_links(pid, com_object)[0].id

    def objects_of(device_id: int) -> Any:
        return next(d for d in svc.devices(pid) if d.id == device_id).com_objects

    def main_group(number: int) -> Any:
        return next(
            r for r in svc.group_ranges(pid, 0) if r.range_start >> 11 == number
        )

    imported = GaExport(
        GroupAddressStyle.THREE_LEVEL,
        (GaRange("Imported", 0x2800, 0x2FFF),),
        (GaAddress(0x2801, "Imported", "DPST-1-1", ""),),
    )
    return [
        # Topology
        lambda: svc.set_additional_address(pid, p.secure, 1, None),
        lambda: svc.set_additional_address(pid, p.secure, 1, 98),
        lambda: svc.change_bus_interface_group_addresses(
            pid, p.secure, "BI-1", add=[p.gas[1]], remove=[p.gas[0]]
        ),
        lambda: p.append(ev.SetSecureTunnelling(p.secure, False)),
        lambda: p.append(ev.SetSecureTunnelling(p.secure, True)),
        lambda: svc.move_device(pid, p.plain, p.segment, 6),
        lambda: svc.move_device(pid, p.plain, p.other_segment, 6),
        lambda: svc.move_device(pid, p.coupler, p.segment, 7),
        lambda: svc.move_device(pid, p.coupler, p.segment, 0),
        lambda: svc.add_installation(pid, "Second"),
        keep("area", lambda: svc.create_area(pid, 0, 7, "Area")),
        keep("line", lambda: svc.create_line(pid, new["area"], 3, "Line")),
        keep("segment", lambda: svc.add_segment(pid, p.line, medium_type=MEDIUM_RF)),
        lambda: svc.set_domain_address(pid, new["segment"], 0x1_0000_0077),
        lambda: svc.set_segment_bus_access(pid, p.segment, None),
        lambda: p.append(ev.SetSegmentBusAccess(p.segment, "USB")),
        lambda: svc.set_ip_routing(pid, latency=400),
        lambda: svc.rename_segment(pid, new["segment"], "Garden"),
        lambda: p.append(ev.SetSegmentMedium(p.segment, MEDIUM_IP)),
        lambda: p.append(ev.SetSegmentMedium(p.segment, MEDIUM_TP)),
        lambda: svc.rename_area(pid, p.area, "Renamed"),
        lambda: svc.rename_line(pid, p.line, "Renamed"),
        lambda: svc.set_topology_description(pid, "line", p.line, "Text"),
        lambda: svc.set_topology_address(pid, "line", new["line"], 4),
        lambda: svc.move_line(pid, new["line"], p.area),
        lambda: svc.move_device(pid, p.plain, new["segment"], 9),
        lambda: svc.move_segment(pid, new["segment"], new["line"]),
        # Group addresses
        lambda: svc.create_group_address(pid, 0, 0x1101, "New"),
        lambda: svc.rename_group_address(pid, p.gas[0], "Renamed"),
        lambda: svc.set_group_address_datapoint_type(pid, p.gas[0], "DPST-1-1"),
        lambda: svc.set_group_address_security(pid, p.gas[3], "On"),
        lambda: svc.set_group_address_security(pid, p.gas[0], "Off"),
        lambda: svc.set_group_address_security(pid, p.gas[0], "Auto"),
        lambda: svc.set_group_range_security(pid, main_group(1).id, "Off"),
        lambda: svc.set_group_range_security(pid, main_group(1).id, "Auto"),
        lambda: svc.set_group_address_central(pid, p.gas[1], True),
        lambda: svc.set_group_address_written_by_another_program(pid, p.gas[1], True),
        lambda: svc.set_group_range_written_by_another_program(
            pid, main_group(2).id, True
        ),
        lambda: svc.set_group_address_address(pid, p.gas[1], 0x0803),
        lambda: svc.set_group_description(pid, "group_address", p.gas[0], "Text"),
        lambda: svc.set_comment(pid, "group_address", p.gas[0], "Comment"),
        keep("group", lambda: svc.create_group_range(pid, 0, None, "New", 9)),
        lambda: svc.rename_group_range(pid, new["group"], "Renamed"),
        lambda: svc.set_group_range_number(pid, new["group"], 10),
        lambda: svc.move_group_range(pid, main_group(2).children[0].id, new["group"]),
        lambda: svc.import_group_addresses(pid, 0, imported),
        # Links
        lambda: svc.link_com_object(pid, first, p.gas[2], sending=False),
        lambda: svc.set_com_object_sending(
            pid, svc.com_object_links(pid, first)[-1].id
        ),
        lambda: svc.unlink_com_object(pid, link_of(second)),
        # Group objects and parameters
        lambda: svc.set_com_object_flag(pid, first, "transmit_flag", True),
        lambda: svc.set_com_object_datapoint_type(pid, first, "DPST-1-1"),
        lambda: svc.set_com_object_priority(pid, first, "High"),
        lambda: svc.set_com_object_description(pid, first, "Text"),
        lambda: svc.set_parameter(pid, p.secure, "M-1_A-1_P-1_R-1", "2"),
        lambda: svc.set_parameter(pid, p.secure, "M-1_A-1_P-2_R-2", "3"),
        lambda: svc.set_parameters(
            pid, p.secure, [("M-1_A-1_P-1_R-1", "3"), ("M-1_A-1_P-2_R-2", "4")]
        ),
        lambda: svc.reset_device_parameters(
            pid, p.secure, [("M-1_A-1_P-1_R-1", "1")], target="Secure"
        ),
        lambda: p.append(
            ev.SyncDeviceComObjects(p.plain, [["M-1_A-1_O-2_R-2", None]], "M-1_A-1")
        ),
        lambda: p.append(ev.SyncDeviceModuleInstances(p.plain, [["MD-1_M-1", "MD-1"]])),
        lambda: svc.edit_device_instances(pid, p.plain, [], ["MD-1_M-1"], []),
        lambda: svc.upsert_device_binary_data(pid, p.plain, "BLOB", b"data"),
        lambda: svc.copy_device_binary_data(pid, p.plain, (), remove=["BLOB"]),
        lambda: svc.set_device_addin_data(pid, p.plain, "M0001-A0001", {"data": b"x"}),
        lambda: p.append(
            ev.RebindDeviceComObjects(
                p.plain,
                [
                    {
                        "source_id": objects_of(p.plain)[0].id,
                        "fields": {},
                        "links": [{"group_address_id": p.gas[3], "is_sending": True}],
                    }
                ],
            )
        ),
        lambda: svc.set_fields(
            pid, [["device", p.plain, {"name": "Copy", "comment": "Copied"}]]
        ),
        # Devices
        lambda: svc.add_device(pid, p.segment, "M-1_H-1_P-1", address=20),
        lambda: svc.set_device_name(pid, p.secure, "Renamed"),
        lambda: svc.set_device_description(pid, p.secure, "Text"),
        lambda: svc.set_comment(pid, "device", p.secure, "Comment"),
        lambda: svc.set_completion_status(pid, "device", p.secure, "Accepted"),
        lambda: svc.set_device_ip_config(
            pid, p.secure, assign="Fixed", ip_address="192.0.2.5"
        ),
        lambda: svc.set_additional_address(pid, p.secure, 1, 99),
        lambda: svc.set_device_commissioning(
            pid, p.secure, parameters_loaded=True, communication_part_loaded=True
        ),
        lambda: svc.set_device_commissioning(
            pid, p.secure, serial_number="AAECAwQF", last_download="2026-01-01T00:00:00"
        ),
        lambda: svc.set_secure_commissioning(pid, p.plain, True),
        lambda: svc.set_secure_commissioning(pid, p.secure, False),
        lambda: svc.add_device_certificate(
            pid, Fdsk(bytes(range(6)), bytes(range(16))).label
        ),
        lambda: svc.update_device_application(
            pid,
            p.secure,
            product_ref_id="M-1_H-2_P-1",
            hardware2program_ref_id="M-1_H-2_HP-2",
            old_app_id="M-1_A-1",
            new_app_id="M-1_A-2",
            valid_ref_ids=["M-1_A-2_O-1_R-1", "M-1_A-2_P-1_R-1"],
        ),
        lambda: svc.change_device_application(
            pid,
            p.secure,
            hardware2program_ref_id="M-1_H-2_HP-3",
            new_app_id="M-1_A-3",
            com_objects=[("M-1_A-3_O-1_R-1", None)],
        ),
        # The project
        lambda: svc.set_project_name(pid, "Renamed"),
        lambda: svc.set_project_user_file(pid, "note.txt", b"note", label="File"),
        lambda: svc.set_project_code_page(pid, "iso-8859-1"),
        # Buildings and trades
        keep("floor", lambda: svc.create_space(pid, 0, "Building", "Building")),
        keep("room", lambda: svc.create_space(pid, 0, "Room", "Room", new["floor"])),
        lambda: svc.rename_space(pid, new["room"], "Kitchen"),
        lambda: svc.set_space_number(pid, new["room"], "1"),
        lambda: svc.set_space_usage(pid, new["room"], "", "Cooking"),
        lambda: svc.set_space_default_line(pid, new["room"], p.line),
        lambda: svc.set_space_description(pid, new["room"], "Text"),
        lambda: p.append(ev.SetSpaceType(new["room"], "Corridor")),
        keep("annex", lambda: svc.create_space(pid, 0, "Building", "Annex")),
        lambda: svc.move_space(pid, new["room"], new["annex"]),
        lambda: svc.move_space(pid, new["room"], new["floor"]),
        lambda: svc.set_device_space(pid, p.secure, new["room"]),
        keep("function", lambda: svc.create_function(pid, new["room"], "FT-1", "F")),
        lambda: svc.rename_function(pid, new["function"], "Light"),
        lambda: svc.set_function_type(pid, new["function"], "FT-6"),
        lambda: svc.set_function_description(pid, new["function"], "Text"),
        keep(
            "role",
            lambda: svc.add_function_group_address(pid, new["function"], p.gas[0], ""),
        ),
        lambda: svc.set_function_group_address_role(pid, new["role"], "InfoOnOff"),
        lambda: svc.move_function(pid, new["function"], new["floor"]),
        lambda: svc.remove_function_group_address(pid, new["role"]),
        lambda: p.append(
            ev.CreateFunctionWithGroupAddresses(new["room"], "FT-1", "Made", [p.gas[0]])
        ),
        lambda: svc.remove_function(pid, new["function"]),
        keep("trade", lambda: svc.create_trade(pid, 0, "Trade")),
        keep("below", lambda: svc.create_trade(pid, 0, "Below")),
        lambda: svc.set_trade_field(pid, new["trade"], "number", "1"),
        lambda: svc.move_trade(pid, new["below"], new["trade"]),
        lambda: svc.add_trade_device(pid, new["trade"], p.secure),
        lambda: svc.remove_trade_device(pid, new["trade"], p.secure),
        lambda: svc.remove_trade(pid, new["trade"]),
        lambda: svc.remove_space(pid, new["floor"]),
        # Removals, each of something the list shows or the security depends on
        lambda: svc.remove_group_address(pid, p.gas[0]),
        lambda: svc.remove_group_range(pid, new["group"]),
        lambda: svc.remove_device(pid, p.plain),
        lambda: p.append(ev.CreateSegment(p.line, 5, MEDIUM_TP, "Fifth")),
        keep("last", lambda: svc.add_segment(pid, p.line, medium_type=MEDIUM_RF)),
        lambda: svc.remove_segment(pid, new["last"]),
        lambda: svc.remove_line(pid, new["line"]),
        lambda: svc.remove_area(pid, p.area),
    ]


def test_every_kind_of_event_keeps_the_list_only_when_it_stays_the_same(
    project: _Project,
) -> None:
    svc, pid = project.svc, project.pid
    before = project.shown
    start = svc.cursor(pid)
    for step, edit in enumerate(_steps(project)):
        edit()
        project.check(f"edit {step}")
    after = project.shown

    history = [entry for entry in svc.history(pid) if entry.id > start]
    made = {
        kind for entry in history for kind in _event_types(entry.event_type, entry.data)
    }
    assert made | {"Composite"} == set(ev.EVENT_TYPES), "an event no step here makes"

    # Undone and redone one by one, each compared again.
    for entry in history:
        assert svc.undo(pid)
        project.check(f"undo {entry.id} {entry.event_type}")
    assert project.shown == before
    for entry in reversed(history):
        assert svc.redo(pid)
        project.check(f"redo {entry.id} {entry.event_type}")
    assert project.shown == after


def test_common_edits_keep_the_list(project: _Project) -> None:
    svc, pid = project.svc, project.pid
    house = svc.create_space(pid, 0, "Building", "Building")
    room = svc.create_space(pid, 0, "Room", "Room", house)
    com_object = project.objects[project.secure][0]
    project.check("room")
    for step, edit in {
        "name": lambda: svc.set_device_name(pid, project.secure, "Renamed"),
        "parameter": lambda: svc.set_parameter(
            pid, project.secure, "M-1_A-1_P-1_R-1", "2"
        ),
        "flag": lambda: svc.set_com_object_flag(pid, com_object, "read_flag", True),
        "room": lambda: svc.rename_space(pid, room, "Kitchen"),
        "place": lambda: svc.set_device_space(pid, project.secure, room),
        "download": lambda: svc.set_device_commissioning(
            pid, project.secure, parameters_loaded=True, download=True
        ),
    }.items():
        edit()
        project.check(step)
        assert project.keeps[step], step
        assert svc.undo(pid)
        project.check(step)
        assert project.keeps[step], f"undo {step}"
        assert svc.redo(pid)


def test_the_export_cache_of_a_model_build_keeps_the_list(project: _Project) -> None:
    svc, pid = project.svc, project.pid
    svc.store_device_export_input_snapshots(pid, {project.secure: ("key", "data")})
    count = svc.address_writes(pid)
    svc.store_device_export_input_snapshots(pid, {project.secure: ("new", "data")})
    assert svc.device_export_input_snapshots(pid) == {project.secure: ("new", "data")}
    assert svc.address_writes(pid) == count


def test_the_list_reads_no_table_that_counts_as_unrelated(project: _Project) -> None:
    engine = project.svc._state(project.pid).engine  # pyright: ignore[reportPrivateUsage]
    read: set[str] = set()

    def record(*args: Any) -> None:
        read.update(re.findall(r"(?:FROM|JOIN) \"?(\w+)", str(args[2])))

    event.listen(engine, "before_cursor_execute", record)
    try:
        project.fresh()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert {"group_addresses", "com_object_links", "devices", "segments"} <= read
    assert not read & UNRELATED_TABLES
    assert set(Base.metadata.tables) >= UNRELATED_TABLES


@pytest.mark.parametrize(
    ("table", "column"),
    [(t, c) for t, columns in UNRELATED_COLUMNS.items() for c in sorted(columns)],
)
def test_the_list_does_not_depend_on_what_counts_as_unrelated(
    project: _Project, table: str, column: str
) -> None:
    """Overwrites the column in every row, past the events."""
    session = project.svc._state(project.pid).session  # pyright: ignore[reportPrivateUsage]
    kind = Base.metadata.tables[table].c[column].type.python_type
    value: object = {bool: True, int: 1}.get(kind, "Changed")
    if column == "space_id":
        value = session.execute(text("SELECT MIN(id) FROM spaces")).scalar_one()
    session.execute(text(f'UPDATE "{table}" SET "{column}" = :value'), {"value": value})
    stored = session.execute(text(f'SELECT DISTINCT "{column}" FROM "{table}"'))
    assert stored.scalars().all() == [value]
    assert project.fresh() == project.shown
    assert not changes_addresses(f'UPDATE "{table}" SET "{column}"=? WHERE id = ?')


@pytest.mark.parametrize(
    ("statement", "changes"),
    [
        ("SELECT devices.id FROM devices", False),
        ('PRAGMA main.table_info("device_export_inputs")', False),
        ("INSERT INTO parameters (device_id, ref_id) VALUES (?, ?)", False),
        ("DELETE FROM events WHERE events.id > ?", False),
        ("UPDATE devices SET name=?, last_modified=? WHERE devices.id = ?", False),
        ('UPDATE spaces SET "usage"=? WHERE spaces.id = ?', False),
        (
            "UPDATE project_times SET last_modified=? WHERE project_times.project_id = "
            "(SELECT projects.id FROM projects ORDER BY projects.rowid LIMIT ?) "
            "RETURNING project_id",
            False,
        ),
        # One column of several is enough, and what is not clear counts.
        ("UPDATE devices SET name=?, extra_subtrees=? WHERE devices.id = ?", True),
        ("UPDATE devices SET name=(SELECT address FROM lines) WHERE id = ?", True),
        ("UPDATE group_addresses SET comment=? WHERE id = ?", True),
        ("UPDATE group_ranges SET name=? WHERE id = ?", True),
        ("UPDATE projects SET group_address_style=? WHERE id = ?", True),
        ("INSERT INTO com_object_links (com_object_id) VALUES (?)", True),
        ("DELETE FROM com_objects WHERE com_objects.id = ?", True),
        ("INSERT INTO something_new (id) VALUES (?)", True),
        ("INSERT OR REPLACE INTO parameters (id) VALUES (?)", True),
        ("WITH old AS (SELECT 1) DELETE FROM parameters", True),
        ("PRAGMA writable_schema = ON", True),
        ("VACUUM", True),
    ],
)
def test_only_known_writes_leave_the_addresses_alone(
    statement: str, changes: bool
) -> None:
    assert changes_addresses(statement) is changes


def test_a_write_taken_back_counts(project: _Project) -> None:
    session = project.svc._state(project.pid).session  # pyright: ignore[reportPrivateUsage]
    session.execute(text("UPDATE group_addresses SET name = 'Lost'"))
    during = project.svc.address_writes(project.pid)
    assert {ga.name for ga in project.svc.group_addresses(project.pid)} == {"Lost"}
    session.rollback()
    assert project.svc.address_writes(project.pid) > during


def test_rolled_back_links(project: _Project) -> None:
    svc, pid = project.svc, project.pid
    before = svc.device_links(pid)
    assert before
    conn = svc.connection(pid)
    savepoint = conn.begin_nested()
    conn.exec_driver_sql("DELETE FROM com_object_links")
    assert not svc.device_links(pid)
    during = svc.device_link_writes(pid)
    savepoint.rollback()
    assert svc.device_link_writes(pid) > during
    assert svc.device_links(pid) == before


def test_the_flags_of_a_group_object_count_for_a_connection(project: _Project) -> None:
    """They say whether a device sends at all, which the list does not tell."""
    svc, pid = project.svc, project.pid
    com_object = project.objects[project.secure][0]

    def counts() -> tuple[int, int]:
        return svc.address_writes(pid), svc.data_secure_writes(pid)

    listed, known = counts()
    svc.set_com_object_flag(pid, com_object, "transmit_flag", False)
    assert counts()[0] == listed and counts()[1] > known
    for step in (svc.undo, svc.redo):
        known = counts()[1]
        assert step(pid)
        assert counts()[0] == listed and counts()[1] > known
    # A name counts for neither, a new group address for both.
    before = counts()
    svc.set_device_name(pid, project.secure, "Other")
    assert counts() == before
    svc.create_group_address(pid, 0, 0x4001, "New")
    assert all(now > then for now, then in zip(counts(), before, strict=True))
