"""Which edits mark a device's parameters or group communication as not loaded (so a partial
download loads them again), and that undo marks them loaded again."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.proj import ProjectService
from xknxeditor.proj.models import ComObject, Device, GroupAddress


@pytest.fixture(autouse=True)
def _closed(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:  # pyright: ignore[reportUnusedFunction]
    """Close the projects a test leaves open: their connections would be reported in whatever
    test runs when they are collected."""
    made: list[ProjectService] = []
    init = ProjectService.__init__

    def tracked(self: ProjectService) -> None:
        init(self)
        made.append(self)

    monkeypatch.setattr(ProjectService, "__init__", tracked)
    yield
    for svc in made:
        for pid in list(svc._projects):  # pyright: ignore[reportPrivateUsage]
            svc.close(pid)


def _project(tmp_path: Path) -> tuple[ProjectService, str, int, int]:
    """A new project with a downloaded device with one group object."""
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    segment = next(ln for ln in area.lines if ln.address == 1).segments[0].id
    device = svc.add_device(
        pid, segment, "P-1", address=5, com_objects=[("O-1_R-1", None)]
    )
    svc.set_parameter(pid, device, "P-1_R-1", "1")
    svc.set_device_commissioning(
        pid,
        device,
        parameters_loaded=True,
        communication_part_loaded=True,
        download=True,
    )
    com_object = (
        svc._state(pid).session.query(ComObject).filter_by(device_id=device).one().id  # type: ignore[attr-defined]
    )
    return svc, pid, device, com_object


def _loaded(svc: ProjectService, pid: str, device: int) -> tuple[bool, bool]:
    row = svc._state(pid).session.get(Device, device)  # type: ignore[attr-defined]
    return row.parameters_loaded, row.communication_part_loaded


def test_a_changed_parameter_is_not_loaded(tmp_path: Path) -> None:
    svc, pid, device, _ = _project(tmp_path)
    svc.set_parameter(pid, device, "P-1_R-1", "7")
    assert _loaded(svc, pid, device) == (False, True)
    svc.undo(pid)
    assert _loaded(svc, pid, device) == (True, True)
    svc.redo(pid)
    assert _loaded(svc, pid, device) == (False, True)


def test_a_new_parameter_value_is_not_loaded(tmp_path: Path) -> None:
    svc, pid, device, _ = _project(tmp_path)
    svc.set_parameter(pid, device, "P-1_R-2", "3")
    assert _loaded(svc, pid, device) == (False, True)


def test_the_same_value_again_changes_nothing(tmp_path: Path) -> None:
    svc, pid, device, _ = _project(tmp_path)
    svc.set_parameter(pid, device, "P-1_R-1", "1")
    assert _loaded(svc, pid, device) == (True, True)
    svc.undo(pid)
    assert _loaded(svc, pid, device) == (True, True)


def test_a_changed_group_object_flag_is_not_loaded(tmp_path: Path) -> None:
    svc, pid, device, com_object = _project(tmp_path)
    svc.set_com_object_flag(pid, com_object, "transmit_flag", True)
    assert _loaded(svc, pid, device) == (True, False)
    svc.undo(pid)
    assert _loaded(svc, pid, device) == (True, True)


def test_a_changed_group_object_priority_is_not_loaded(tmp_path: Path) -> None:
    svc, pid, device, com_object = _project(tmp_path)
    svc.set_com_object_priority(pid, com_object, "High")
    assert _loaded(svc, pid, device) == (True, False)
    svc.undo(pid)
    assert _loaded(svc, pid, device) == (True, True)
    # The same priority again changes nothing.
    svc.set_com_object_priority(pid, com_object, None)
    assert _loaded(svc, pid, device) == (True, True)


def _values(svc: ProjectService, pid: str, device: int) -> dict[str, str]:
    from xknxeditor.proj.models import Parameter

    session = svc._state(pid).session  # type: ignore[attr-defined]
    return {
        p.ref_id: p.value
        for p in session.query(Parameter).filter_by(device_id=device).all()
    }


def test_values_a_calculation_stores_are_no_undo_step(tmp_path: Path) -> None:
    svc, pid, device, _ = _project(tmp_path)
    history = len(svc.history(pid))
    stamp = svc._state(pid).session.get(Device, device).last_modified  # type: ignore[attr-defined]
    stored = svc.store_calculated_parameters(
        pid, device, [("P-1_R-1", "1", "4"), ("P-1_R-2", None, "2")]
    )
    assert stored == ["P-1_R-1", "P-1_R-2"]
    assert _values(svc, pid, device) == {"P-1_R-1": "4", "P-1_R-2": "2"}
    assert len(svc.history(pid)) == history
    # The parameters are not loaded any more, which is a modification of the device.
    assert _loaded(svc, pid, device) == (False, True)
    assert svc._state(pid).session.get(Device, device).last_modified != stamp  # type: ignore[attr-defined]


def test_a_calculation_keeps_a_value_changed_since(tmp_path: Path) -> None:
    svc, pid, device, _ = _project(tmp_path)
    svc.set_parameter(pid, device, "P-1_R-1", "7")
    assert svc.store_calculated_parameters(pid, device, [("P-1_R-1", "1", "4")]) == []
    assert _values(svc, pid, device) == {"P-1_R-1": "7"}
    # Nothing changed: the device stays as it is.
    svc.set_device_commissioning(pid, device, parameters_loaded=True, download=True)
    assert svc.store_calculated_parameters(pid, device, [("P-1_R-1", "7", "7")]) == []
    assert _loaded(svc, pid, device) == (True, True)


# -- undo after something happened on the bus -------------------------------------------------

_ALL = (
    "individual_address_loaded",
    "application_program_loaded",
    "parameters_loaded",
    "communication_part_loaded",
    "medium_config_loaded",
)


def _record(
    svc: ProjectService, pid: str, device: int, loaded: bool = True, **more: Any
) -> None:
    """What a full download (or an unload of everything) records."""
    flags = dict.fromkeys(_ALL, loaded)
    svc.set_device_commissioning(pid, device, download=True, **flags, **more)


def _flags(svc: ProjectService, pid: str, device: int) -> set[str]:
    """The parts of the device that are not loaded."""
    row = svc._state(pid).session.get(Device, device)  # type: ignore[attr-defined]
    return {name for name in _ALL if not getattr(row, name)}


def _edits(
    svc: ProjectService, pid: str, device: int, com_object: int
) -> dict[str, tuple[str, Callable[[], object]]]:
    """An edit of every kind that marks a part of the device as not loaded, by name."""
    session = svc._state(pid).session  # type: ignore[attr-defined]
    linked = svc.create_group_address(pid, 0, 0x0801, "Linked")
    free = svc.create_group_address(pid, 0, 0x0902, "Free")
    svc.link_com_object(pid, com_object, linked)
    svc.link_com_object(pid, com_object, free)
    other = svc.create_group_address(pid, 0, 0x0A03, "Other")
    _first, second = svc.com_object_links(pid, com_object)
    middle = session.get(GroupAddress, linked).group_range_id
    communication = "communication_part_loaded"
    return {
        "parameter": (
            "parameters_loaded",
            lambda: svc.set_parameter(pid, device, "P-1_R-1", "9"),
        ),
        "new parameter": (
            "parameters_loaded",
            lambda: svc.set_parameter(pid, device, "P-1_R-9", "9"),
        ),
        "link": (communication, lambda: svc.link_com_object(pid, com_object, other)),
        "unlink": (communication, lambda: svc.unlink_com_object(pid, second.id)),
        "sending": (communication, lambda: svc.set_com_object_sending(pid, second.id)),
        "flag": (
            communication,
            lambda: svc.set_com_object_flag(pid, com_object, "transmit_flag", True),
        ),
        "priority": (
            communication,
            lambda: svc.set_com_object_priority(pid, com_object, "High"),
        ),
        "group address": (
            communication,
            lambda: svc.set_group_address_address(pid, linked, 0x0805),
        ),
        "security": (
            communication,
            lambda: svc.set_group_address_security(pid, linked, "Off"),
        ),
        "group security": (
            communication,
            lambda: svc.set_group_range_security(pid, middle, "Off"),
        ),
        "remove group address": (
            communication,
            lambda: svc.remove_group_address(pid, linked),
        ),
        # Not the group of the sending link: its object gets another one then, which marks the
        # device by itself.
        "remove group": (
            communication,
            lambda: svc.remove_group_range(
                pid, session.get(GroupAddress, free).group_range_id
            ),
        ),
        "object removed": (
            communication,
            lambda: svc.sync_device_com_objects(pid, device, []),
        ),
        "fields": (
            communication,
            lambda: svc.set_fields(pid, [["device", device, {communication: False}]]),
        ),
        "fixed address": (
            "medium_config_loaded",
            lambda: svc.set_device_ip_config(
                pid, device, assign="Fixed", ip_address="10.0.0.7"
            ),
        ),
        "tunnelling address": (
            "medium_config_loaded",
            lambda: svc.set_additional_address(pid, device, 1, 77),
        ),
        "multicast address": (
            "medium_config_loaded",
            lambda: svc.set_ip_routing(
                pid, multicast_address="239.0.0.7", multicast_devices=[device]
            ),
        ),
        "latency": (
            "medium_config_loaded",
            lambda: svc.set_ip_routing(pid, latency=400, latency_devices=[device]),
        ),
        "individual address": (
            "individual_address_loaded",
            lambda: svc.move_device(
                pid, device, session.get(Device, device).segment_id, 9
            ),
        ),
    }


_KINDS = (
    "parameter",
    "new parameter",
    "link",
    "unlink",
    "sending",
    "flag",
    "priority",
    "group address",
    "security",
    "group security",
    "remove group address",
    "remove group",
    "object removed",
    "fields",
    "fixed address",
    "tunnelling address",
    "multicast address",
    "latency",
    "individual address",
)


def _undo_all(svc: ProjectService, pid: str, start: int) -> None:
    while svc.cursor(pid) > start:
        assert svc.undo(pid)


@pytest.mark.parametrize("kind", _KINDS)
def test_undo_and_redo_without_a_download(tmp_path: Path, kind: str) -> None:
    svc, pid, device, com_object = _project(tmp_path)
    flag, edit = _edits(svc, pid, device, com_object)[kind]
    _record(svc, pid, device)
    edit()
    assert flag in _flags(svc, pid, device)
    assert svc.undo(pid)
    assert _flags(svc, pid, device) == set()
    assert svc.redo(pid)
    assert flag in _flags(svc, pid, device)
    assert svc.undo(pid)
    assert _flags(svc, pid, device) == set()


@pytest.mark.parametrize("kind", _KINDS)
@pytest.mark.parametrize("loaded_before", [True, False])
def test_undo_after_a_download_leaves_the_part_not_loaded(
    tmp_path: Path, kind: str, loaded_before: bool
) -> None:
    """The device holds the changed state: what the undo brings back is not in it, whether or
    not the part was loaded before the edit."""
    svc, pid, device, com_object = _project(tmp_path)
    flag, edit = _edits(svc, pid, device, com_object)[kind]
    _record(svc, pid, device, loaded_before)
    start = svc.cursor(pid)
    edit()
    edited = svc.cursor(pid)
    _record(svc, pid, device)
    # The record itself stays: the device was loaded.
    _undo_all(svc, pid, edited)
    assert _flags(svc, pid, device) == set()
    _undo_all(svc, pid, start)
    assert flag in _flags(svc, pid, device)
    # The edit and the download again: the project has what the device holds.
    while svc.redo(pid):
        pass
    assert _flags(svc, pid, device) == set()
    _undo_all(svc, pid, start)
    assert flag in _flags(svc, pid, device)


@pytest.mark.parametrize("kind", _KINDS)
def test_undo_after_an_unload_leaves_everything_unloaded(
    tmp_path: Path, kind: str
) -> None:
    svc, pid, device, com_object = _project(tmp_path)
    _flag, edit = _edits(svc, pid, device, com_object)[kind]
    _record(svc, pid, device)
    start = svc.cursor(pid)
    edit()
    _record(svc, pid, device, False, clear_load_data=True, clear_network=True)
    _undo_all(svc, pid, start)
    assert _flags(svc, pid, device) == set(_ALL)
    while svc.redo(pid):
        pass
    assert _flags(svc, pid, device) == set(_ALL)


def test_an_edit_after_the_undone_download_is_undone_to_loaded(tmp_path: Path) -> None:
    """The record that was undone is dropped from the history by the next edit; the device still
    has what it loaded."""
    svc, pid, device, _ = _project(tmp_path)
    _record(svc, pid, device)
    start = svc.cursor(pid)
    svc.set_parameter(pid, device, "P-1_R-1", "7")
    _record(svc, pid, device)
    assert svc.undo(pid)
    svc.set_parameter(pid, device, "P-1_R-1", "8")
    assert svc.undo(pid)
    assert _flags(svc, pid, device) == set()
    _undo_all(svc, pid, start)
    assert _flags(svc, pid, device) == {"parameters_loaded"}


def test_a_serial_number_typed_in_can_be_undone(tmp_path: Path) -> None:
    svc, pid, device, _ = _project(tmp_path)
    row = svc._state(pid).session.get(Device, device)  # type: ignore[attr-defined]
    svc.set_device_commissioning(pid, device, serial_number="AAAA")
    assert svc.undo(pid)
    assert row.serial_number == ""
    assert svc.redo(pid)
    # The one read from the device replaces it and stays.
    _record(svc, pid, device, serial_number="BBBB")
    _undo_all(svc, pid, svc.cursor(pid) - 1)
    assert row.serial_number == "BBBB"
    assert svc.undo(pid)
    assert row.serial_number == "BBBB"
    assert _flags(svc, pid, device) == set()


def test_what_a_download_stored_in_the_project_stays(tmp_path: Path) -> None:
    svc, pid, device, _ = _project(tmp_path)
    svc.upsert_device_binary_data(pid, device, "blob", b"before")
    _record(svc, pid, device, binary_updates={"blob": (b"before", b"written")})

    def blob() -> bytes:
        row = svc._state(pid).session.get(Device, device)  # type: ignore[attr-defined]
        return bytes(row.binary_data[0].data)

    assert svc.undo(pid)
    assert blob() == b"written"
    assert _flags(svc, pid, device) == set()
    assert svc.redo(pid)
    assert blob() == b"written"


def test_an_unlinked_object_that_goes_marks_the_group_objects(tmp_path: Path) -> None:
    """The group object table holds the flags of every object."""
    svc, pid, device, _ = _project(tmp_path)
    _record(svc, pid, device)
    svc.sync_device_com_objects(pid, device, [("O-1_R-1", None)])
    assert _flags(svc, pid, device) == set()
    svc.sync_device_com_objects(pid, device, [("O-1_R-1", None), ("O-2_R-2", None)])
    assert _flags(svc, pid, device) == {"communication_part_loaded"}
    assert svc.undo(pid)
    assert _flags(svc, pid, device) == set()


def test_edits_the_device_does_not_hold_mark_nothing(tmp_path: Path) -> None:
    svc, pid, device, com_object = _project(tmp_path)
    ga = svc.create_group_address(pid, 0, 0x0801, "Linked")
    svc.link_com_object(pid, com_object, ga)
    svc.set_additional_address(pid, device, 1, 77)
    _record(svc, pid, device)
    middle = svc._state(pid).session.get(GroupAddress, ga).group_range_id  # type: ignore[attr-defined]
    svc.rename_group_address(pid, ga, "Renamed")
    svc.set_group_address_datapoint_type(pid, ga, "DPST-1-1")
    svc.rename_group_range(pid, middle, "Renamed")
    svc.set_additional_address_name(pid, device, 1, "Tunnel")
    svc.set_additional_address_description(pid, device, 1, "Visualisation")
    svc.set_device_ip_config(pid, device, ip_address="10.0.0.9")
    assert _flags(svc, pid, device) == set()
    _undo_all(svc, pid, svc.cursor(pid) - 6)
    assert _flags(svc, pid, device) == set()


def test_a_line_s_new_domain_address_is_in_none_of_its_devices(tmp_path: Path) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    line = svc.create_line(pid, area.id, 5, "RF", medium_type="MT-2")
    segment = (
        next(ln for a in svc.topology(pid, 0).areas for ln in a.lines if ln.id == line)
        .segments[0]
        .id
    )
    device = svc.add_device(pid, segment, "P-1", address=5)
    elsewhere = svc.add_device(pid, area.lines[0].segments[0].id, "P-1", address=9)
    for one in (device, elsewhere):
        _record(svc, pid, one)
    start = svc.cursor(pid)
    svc.set_domain_address(pid, segment, 0x000200000001)
    assert _flags(svc, pid, device) == {"individual_address_loaded"}
    assert _flags(svc, pid, elsewhere) == set()
    assert svc.undo(pid)
    assert _flags(svc, pid, device) == set()
    assert svc.redo(pid)
    assert _flags(svc, pid, device) == {"individual_address_loaded"}
    _record(svc, pid, device)
    _undo_all(svc, pid, start)
    assert _flags(svc, pid, device) == {"individual_address_loaded"}


# -- the backbone ------------------------------------------------------------------------------


def _two_devices(tmp_path: Path) -> tuple[ProjectService, str, int, int]:
    svc, pid, device, _ = _project(tmp_path)
    segment = svc._state(pid).session.get(Device, device).segment_id  # type: ignore[attr-defined]
    other = svc.add_device(pid, segment, "P-1", address=6)
    for loaded in (device, other):
        _record(svc, pid, loaded)
    return svc, pid, device, other


def test_the_routing_marks_only_the_devices_that_get_it(tmp_path: Path) -> None:
    svc, pid, device, other = _two_devices(tmp_path)
    svc.set_ip_routing(
        pid,
        latency=400,
        multicast_address="239.0.0.7",
        latency_devices=[device],
        multicast_devices=[other],
    )
    medium = {"medium_config_loaded"}
    assert _flags(svc, pid, device) == _flags(svc, pid, other) == medium
    # Two steps: the multicast address, then the latency.
    assert svc.undo(pid)
    assert (_flags(svc, pid, device), _flags(svc, pid, other)) == (medium, set())
    assert svc.undo(pid)
    assert _flags(svc, pid, device) == set()


def test_the_same_routing_again_changes_nothing(tmp_path: Path) -> None:
    """Also the default one, whether or not it is stored."""
    svc, pid, device, _ = _two_devices(tmp_path)

    def set_routing(latency: int, address: str) -> None:
        svc.set_ip_routing(
            pid,
            latency=latency,
            multicast_address=address,
            latency_devices=[device],
            multicast_devices=[device],
        )

    start = svc.cursor(pid)
    set_routing(2000, "224.0.23.12")
    assert svc.cursor(pid) == start and _flags(svc, pid, device) == set()
    set_routing(400, "239.0.0.7")
    _record(svc, pid, device)
    changed = svc.cursor(pid)
    set_routing(400, " 239.0.0.7 ")
    assert svc.cursor(pid) == changed and _flags(svc, pid, device) == set()
    set_routing(2000, "224.0.23.12")
    assert _flags(svc, pid, device) == {"medium_config_loaded"}


def test_the_backbone_key_marks_the_devices_that_get_it(tmp_path: Path) -> None:
    svc, pid, device, other = _two_devices(tmp_path)
    svc.set_project_password(pid, "test")
    medium = {"medium_config_loaded"}

    def marked_by(mode: str | None) -> set[str]:
        _record(svc, pid, device)
        svc.set_backbone_security(pid, mode, [device])
        assert _flags(svc, pid, other) == set()
        return _flags(svc, pid, device)

    # No key yet: Auto writes nothing, Off that the routing is not secured, On makes a key.
    assert marked_by(None) == set()
    assert marked_by("Off") == medium
    assert marked_by(None) == set()
    assert marked_by("On") == medium
    # Secured either way.
    assert marked_by("On") == marked_by("Auto") == marked_by("On") == set()
    assert marked_by("Off") == medium
    assert marked_by("Off") == set()
    assert marked_by("Auto") == medium


def test_a_new_backbone_key_marks_the_devices_that_get_it(tmp_path: Path) -> None:
    svc, pid, device, other = _two_devices(tmp_path)
    svc.set_project_password(pid, "test")
    assert svc.ensure_backbone_key(pid, [device])
    assert _flags(svc, pid, device) == {"medium_config_loaded"}
    assert _flags(svc, pid, other) == set()
    _record(svc, pid, device)
    assert not svc.ensure_backbone_key(pid, [device])
    assert _flags(svc, pid, device) == set()


def test_an_undo_does_not_bring_back_a_device_without_the_key(tmp_path: Path) -> None:
    """The key is no undo step: the undo of the multicast address leaves it to load."""
    svc, pid, device, _ = _two_devices(tmp_path)
    svc.set_project_password(pid, "test")
    svc.set_ip_routing(pid, multicast_address="239.0.0.7", multicast_devices=[device])
    svc.set_backbone_security(pid, "On", [device])
    assert svc.undo(pid)
    assert _flags(svc, pid, device) == {"medium_config_loaded"}


# -- projects of earlier versions ---------------------------------------------------------------


def _as_stored_before(path: Path) -> None:
    """Make the project what an earlier version stored: no count of the bus records, and events
    that know only which devices were loaded."""

    def old(event_type: str, data: dict[str, Any]) -> None:
        if event_type == "Composite":
            for sub in data["events"]:
                old(sub["type"], sub["data"])
            return
        if "cleared" in data:
            data["cleared"] = {
                device: True for device, saved in data["cleared"].items() if saved[0]
            }
        for name in ("loaded_revision", "revision", "medium_loaded", "address_loaded"):
            data.pop(name, None)
        if event_type == "SetInstallationAttribute":
            data.pop("devices", None)
        if event_type == "UpsertDeviceBinaryData":
            data.pop("download", None)

    with closing(sqlite3.connect(path)) as db, db:
        for ident, kind, raw in db.execute("SELECT id, type, data FROM events"):
            data = json.loads(raw)
            old(kind, data)
            db.execute(
                "UPDATE events SET data = ? WHERE id = ?", (json.dumps(data), ident)
            )
        db.execute("ALTER TABLE devices DROP COLUMN loaded_revision")


@pytest.mark.parametrize("loaded_before", [True, False])
def test_a_project_of_an_earlier_version(tmp_path: Path, loaded_before: bool) -> None:
    """Its steps can be undone and redone; what cannot be told counts as not loaded."""
    svc, pid, device, com_object = _project(tmp_path)
    ga = svc.create_group_address(pid, 0, 0x0801, "Linked")
    _record(svc, pid, device, loaded_before)
    start = svc.cursor(pid)
    svc.set_parameter(pid, device, "P-1_R-1", "7")
    svc.link_com_object(pid, com_object, ga)
    svc.set_device_ip_config(pid, device, assign="Fixed", ip_address="10.0.0.7")
    svc.set_ip_routing(pid, multicast_address="239.0.0.7", multicast_devices=[device])
    _record(svc, pid, device)
    svc.close(pid)
    _as_stored_before(tmp_path / "p.xknx")

    pid = svc.open(tmp_path / "p.xknx")
    assert _flags(svc, pid, device) == set()
    _undo_all(svc, pid, start)
    assert "IPRoutingMulticastAddress" not in svc.installation_attributes(pid)
    assert _values(svc, pid, device) == {"P-1_R-1": "1"}
    assert svc.com_object_links(pid, com_object) == []
    changed = {
        "parameters_loaded",
        "communication_part_loaded",
        "medium_config_loaded",
    }
    assert _flags(svc, pid, device) == changed
    while svc.redo(pid):
        pass
    assert _values(svc, pid, device) == {"P-1_R-1": "7"}
    assert svc.installation_attributes(pid)["IPRoutingMulticastAddress"] == "239.0.0.7"
    assert _flags(svc, pid, device) == set()
    svc.close(pid)


def test_the_same_for_every_step_that_changes_addresses(tmp_path: Path) -> None:
    """Moving a line or a segment and renumbering a line change the address of each device."""
    svc, pid, device, _ = _project(tmp_path)
    topology = svc.topology(pid, 0)
    area = next(a for a in topology.areas if a.address == 1)
    line = next(ln for ln in area.lines if ln.address == 1)
    other = svc.create_line(pid, area.id, 6, "Other")
    segment = svc.add_segment(pid, line.id)
    far = svc.create_area(pid, 0, 7, "Far", medium_type="MT-0")
    svc.move_device(pid, device, segment, 5)
    for step in (
        lambda: svc.set_topology_address(pid, "line", line.id, 9),
        lambda: svc.set_topology_address(pid, "area", area.id, 9),
        lambda: svc.move_segment(pid, segment, other),
        lambda: svc.move_line(pid, line.id, far),
    ):
        for loaded in (True, False):
            _record(svc, pid, device, loaded)
            start = svc.cursor(pid)
            step()
            assert "individual_address_loaded" in _flags(svc, pid, device)
            if loaded:
                assert svc.undo(pid)
                assert _flags(svc, pid, device) == set()
                assert svc.redo(pid)
            _record(svc, pid, device)
            _undo_all(svc, pid, start)
            assert "individual_address_loaded" in _flags(svc, pid, device)


def test_the_tunnelling_addresses_go_with_the_new_line(tmp_path: Path) -> None:
    """Also when nothing was loaded before the change."""
    svc, pid, device, _ = _project(tmp_path)
    svc.set_additional_address(pid, device, 1, 77)
    coupler = svc.add_device(
        pid,
        svc._state(pid).session.get(Device, device).segment_id,  # type: ignore[attr-defined]
        "P-1",
        address=20,
    )
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    line = next(ln for ln in area.lines if ln.address == 1)
    start = svc.cursor(pid)
    svc.set_topology_address(pid, "line", line.id, 9, couplers={coupler})
    for one in (device, coupler):
        _record(svc, pid, one)
    _undo_all(svc, pid, start)
    address = "individual_address_loaded"
    assert _flags(svc, pid, device) == {address, "medium_config_loaded"}
    assert _flags(svc, pid, coupler) == {address, "communication_part_loaded"}


def test_an_older_record_redone_changes_nothing(tmp_path: Path) -> None:
    """The device holds what the last one left, whichever of them is in the undone steps."""
    svc, pid, device, _ = _project(tmp_path)
    svc.upsert_device_binary_data(pid, device, "blob", b"0")
    _record(svc, pid, device, False, clear_load_data=True, clear_network=True)
    _record(svc, pid, device, binary_updates={"blob": (b"0", b"1")})
    _record(
        svc,
        pid,
        device,
        serial_number="BBBB",
        mac_address="70:B3:D5:DC:8E:11",
        last_download="2026-12-22T10:00:00Z",
        binary_updates={"blob": (b"1", b"2")},
    )

    def state() -> tuple[Any, ...]:
        row = svc._state(pid).session.get(Device, device)  # type: ignore[attr-defined]
        return (
            row.serial_number,
            row.last_download,
            row.ip_config,
            bytes(row.binary_data[0].data),
            _flags(svc, pid, device),
        )

    held = state()
    for _ in range(3):
        assert svc.undo(pid)
        assert state() == held
    for _ in range(3):
        assert svc.redo(pid)
        assert state() == held


def test_a_serial_number_of_another_device_brought_back(tmp_path: Path) -> None:
    """The download went into the device with the corrected number, not into the other one."""
    svc, pid, device, _ = _project(tmp_path)
    svc.set_device_commissioning(pid, device, serial_number="AAAA")
    svc.set_device_commissioning(pid, device, serial_number="BBBB")
    _record(svc, pid, device, serial_number="BBBB")
    assert svc.undo(pid) and svc.undo(pid)
    row = svc._state(pid).session.get(Device, device)  # type: ignore[attr-defined]
    assert row.serial_number == "AAAA"
    assert _flags(svc, pid, device) == set(_ALL)
    assert svc.redo(pid) and svc.redo(pid)
    assert row.serial_number == "BBBB"
    assert _flags(svc, pid, device) == set()


def test_an_added_device_keeps_its_count(tmp_path: Path) -> None:
    """Undone and added again, an older download is not taken for the last one."""
    svc, pid, device, _ = _project(tmp_path)
    before = next(e.id for e in svc.history(pid) if e.event_type == "AddDevice") - 1
    _record(svc, pid, device)
    first = svc.cursor(pid)
    svc.set_parameter(pid, device, "P-1_R-1", "5")
    svc.jump_to(pid, before)
    svc.jump_to(pid, first + 1)
    _record(svc, pid, device, serial_number="AAAA")
    last = svc.cursor(pid)
    svc.jump_to(pid, before)
    svc.jump_to(pid, first)
    assert "parameters_loaded" in _flags(svc, pid, device)
    svc.jump_to(pid, last)
    assert _flags(svc, pid, device) == set()
    row = svc._state(pid).session.get(Device, device)  # type: ignore[attr-defined]
    assert row.serial_number == "AAAA"


def test_records_of_an_earlier_version(tmp_path: Path) -> None:
    """Only the last one tells what the device holds."""
    path = tmp_path / "p.xknx"
    svc, pid, device, _ = _project(tmp_path)
    svc.upsert_device_binary_data(pid, device, "blob", b"0")
    _record(svc, pid, device)
    svc.set_parameter(pid, device, "P-1_R-1", "5")
    _record(svc, pid, device, binary_updates={"blob": (b"0", b"1")})
    svc.close(pid)
    _as_stored_before(path)
    pid = svc.open(path)
    for _ in range(3):
        assert svc.undo(pid)
    row = svc._state(pid).session.get(Device, device)  # type: ignore[attr-defined]
    # What the download wrote stays in the project like its record.
    assert bytes(row.binary_data[0].data) == b"1"
    assert "parameters_loaded" in _flags(svc, pid, device)
    # The first download again, without the parameter that went into the device after it.
    assert svc.redo(pid)
    assert "parameters_loaded" in _flags(svc, pid, device)
    assert svc.redo(pid) and svc.redo(pid)
    assert _flags(svc, pid, device) == set()
    svc.close(pid)
    # One undone in the earlier version: whether it was the last is not known.
    _as_stored_before(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "UPDATE events SET reverted = 1 WHERE id = (SELECT max(id) FROM events)"
        )
        db.execute("UPDATE devices SET parameters_loaded = 0")
    pid = svc.open(path)
    assert svc.redo(pid)
    assert _flags(svc, pid, device) == {"parameters_loaded"}
    svc.close(pid)


def _table(svc: ProjectService, pid: str, device: int) -> str | None:
    return next(d for d in svc.devices(pid) if d.id == device).filter_table_digest


def test_the_loaded_filter_table_is_what_the_last_download_left(tmp_path: Path) -> None:
    svc, pid, device, _ = _project(tmp_path)
    assert _table(svc, pid, device) is None
    for digest in ("first", "second"):
        svc.set_device_commissioning(
            pid,
            device,
            communication_part_loaded=True,
            download=True,
            filter_table_digest=digest,
        )
    # Undone, the downloads have still happened, and redo brings back no older table.
    svc.undo(pid)
    svc.undo(pid)
    assert _table(svc, pid, device) == "second"
    svc.redo(pid)
    assert _table(svc, pid, device) == "second"
    # Another download of parameters says nothing about the table.
    svc.set_device_commissioning(pid, device, parameters_loaded=True, download=True)
    assert _table(svc, pid, device) == "second"
    svc.remove_device(pid, device)
    svc.undo(pid)
    assert _table(svc, pid, device) == "second"


def test_a_noted_filter_table_is_no_undo_step(tmp_path: Path) -> None:
    svc, pid, device, _ = _project(tmp_path)
    steps = len(svc.history(pid))
    svc.store_loaded_filter_tables(pid, {device: "noted", 9999: "gone"})
    assert _table(svc, pid, device) == "noted"
    assert len(svc.history(pid)) == steps


def test_a_noted_filter_table_outlives_the_undo_of_the_device(tmp_path: Path) -> None:
    svc, pid, device, _ = _project(tmp_path)
    svc.store_loaded_filter_tables(pid, {device: "noted"})
    steps = len(svc.history(pid))
    while any(d.id == device for d in svc.devices(pid)):
        assert svc.undo(pid)
    while svc.redo(pid):
        pass
    assert len(svc.history(pid)) == steps
    assert _table(svc, pid, device) == "noted"
