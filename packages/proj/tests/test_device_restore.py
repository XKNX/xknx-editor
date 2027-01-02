"""One device read from a copy of the project and written back into it."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.service import BinaryDataEntry
from xknxeditor.proj.models import ComObject, Device, GroupAddress, ProjectOrigin

_APP, _NEW_APP = "M-0001_A-0001-01-0000", "M-0001_A-0001-02-0000"
_LOADED = (
    "application_program_loaded",
    "communication_part_loaded",
    "parameters_loaded",
)


class _Files:
    """A project with a device, and copies of its file."""

    def __init__(self, folder: Path) -> None:
        self.folder, self.svc = folder, ProjectService()
        self.pid = self.svc.create(folder / "p.xknx", "P-0ABC")
        self.area = self.svc.topology(self.pid, 0).areas[0]
        self.line = self.area.lines[0]
        self.segment = self.line.segments[0].id
        self.groups = [
            self.svc.create_group_address(self.pid, 0, 0x0901 + n, f"GA {n}")
            for n in range(3)
        ]
        self.device = self.add("Sensor", 5)

    def add(self, name: str, number: int | None, product: str = "M-1_H-1_P-1") -> int:
        return self.svc.add_device(
            self.pid,
            self.segment,
            product,
            address=number,
            name=name,
            hardware2program_ref_id="M-1_H-1_HP-1",
            application_program_ref_id=_APP,
            parameters=[(f"{_APP}_P-1_R-1", "1")],
            com_objects=[(f"{_APP}_O-1_R-1", None), (f"{_APP}_O-2_R-2", None)],
        )

    def copy(self) -> Path:
        path = self.folder / "copy.xknx"
        path.unlink(missing_ok=True)
        self.svc.copy_to(self.pid, path)
        return path

    def row(self, device_id: int) -> Device:
        row = self.svc.device_row(self.pid, device_id)
        assert row is not None
        return row

    def objects(self, device_id: int) -> list[ComObject]:
        return sorted(self.row(device_id).com_objects, key=lambda co: co.ref_id)

    def links(self, device_id: int) -> list[dict[int, bool]]:
        return [
            {link.group_address_id: link.is_sending for link in co.links}
            for co in self.objects(device_id)
        ]

    def restore(self, path: Path, device_id: int) -> tuple[int, list[tuple[str, int]]]:
        stored = self.svc.stored_device(self.pid, path, device_id)
        open_id = stored.info.open_id
        if open_id is None:
            number = stored.address
            open_id = self.svc.add_stored_device(self.pid, stored, number)
        self.svc.restore_device_settings(self.pid, open_id, stored)
        return open_id, self.svc.restore_device_links(self.pid, open_id, stored)

    def undo_to(self, cursor: int) -> None:
        while self.svc.cursor(self.pid) > cursor:
            assert self.svc.undo(self.pid)

    def load(self, device_id: int) -> None:
        self.svc.set_device_commissioning(
            self.pid, device_id, download=True, **dict.fromkeys(_LOADED, True)
        )


@pytest.fixture
def files(tmp_path: Path) -> Iterator[_Files]:
    files = _Files(tmp_path)
    yield files
    files.svc.close(files.pid)


def test_an_updated_device_gets_its_application_back(files: _Files) -> None:
    svc, pid, device = files.svc, files.pid, files.device
    first, second = files.objects(device)
    svc.link_com_object(pid, first.id, files.groups[0])
    svc.set_com_object_priority(pid, second.id, "High")
    svc.copy_device_binary_data(pid, device, [BinaryDataEntry("Tool", b"data")])
    path = files.copy()
    svc.change_device_application(
        pid,
        device,
        hardware2program_ref_id="M-1_H-1_HP-2",
        new_app_id=_NEW_APP,
        com_objects=[(f"{_NEW_APP}_O-1_R-1", None)],
        parameters=[(f"{_NEW_APP}_P-1_R-1", "2")],
    )
    svc.set_fields(pid, [["device", device, {"product_ref_id": "M-1_H-1_P-2"}]])
    before = svc.cursor(pid)
    assert files.restore(path, device) == (device, [])

    row = files.row(device)
    assert (row.product_ref_id, row.hardware2program_ref_id) == (
        "M-1_H-1_P-1",
        "M-1_H-1_HP-1",
    )
    assert row.application_program_ref_id == _APP
    assert [(p.ref_id, p.value) for p in row.parameters] == [(f"{_APP}_P-1_R-1", "1")]
    assert [(b.name, b.data) for b in row.binary_data] == [("Tool", b"data")]
    assert [co.priority for co in files.objects(device)] == [None, "High"]
    assert files.links(device) == [{files.groups[0]: True}, {}]
    files.undo_to(before)
    assert files.row(device).application_program_ref_id == _NEW_APP
    assert files.links(device) == [{}]


def test_links_senders_and_acknowledgements_come_back(files: _Files) -> None:
    svc, pid, device = files.svc, files.pid, files.device
    a, b, c = files.groups
    first, second = files.objects(device)
    svc.link_com_object(pid, first.id, a)
    svc.link_com_object(pid, first.id, b, sending=True)
    svc.link_com_object(pid, second.id, b)
    svc.set_com_object_acknowledgement(pid, first.id, b, True)
    path = files.copy()
    kept = {link.group_address_id: link.id for link in first.links}
    svc.set_com_object_acknowledgement(pid, second.id, b, True)
    svc.unlink_com_object(pid, kept[b])
    svc.link_com_object(pid, first.id, c, sending=True)
    changed = files.links(device)
    before = svc.cursor(pid)

    assert files.restore(path, device) == (device, [])

    assert files.links(device) == [{a: False, b: True}, {b: True}]
    assert svc.acknowledged_links(pid) == {(first.id, b)}
    # A link that is the same is not made anew.
    assert kept[a] in {link.id for link in files.objects(device)[0].links}
    files.undo_to(before)
    assert files.links(device) == changed
    assert svc.acknowledged_links(pid) == {(second.id, b)}


def test_an_object_sends_on_what_is_left(files: _Files) -> None:
    svc, pid, device = files.svc, files.pid, files.device
    a, b, _c = files.groups
    (first, _second) = files.objects(device)
    svc.link_com_object(pid, first.id, a, sending=True)
    svc.link_com_object(pid, first.id, b)
    path = files.copy()
    svc.remove_group_address(pid, a)
    assert files.restore(path, device) == (device, [(f"{_APP}_O-1_R-1", 0x0901)])
    assert files.links(device) == [{b: True}, {}]


def test_only_what_changed_counts_as_not_loaded(files: _Files) -> None:
    svc, pid, device = files.svc, files.pid, files.device
    path = files.copy()

    def lacking() -> list[str]:
        files.restore(path, device)
        found = [part for part in _LOADED if not getattr(files.row(device), part)]
        files.load(device)
        return found

    files.load(device)
    cursor = svc.cursor(pid)
    assert lacking() == [] and svc.cursor(pid) == cursor + 1  # The record alone.
    svc.set_parameter(pid, device, f"{_APP}_P-1_R-1", "7")
    files.load(device)
    assert lacking() == ["parameters_loaded"]
    svc.set_com_object_flag(pid, files.objects(device)[0].id, "read_flag", True)
    files.load(device)
    assert lacking() == ["communication_part_loaded"]
    svc.upsert_device_binary_data(pid, device, "Tool", b"new")
    assert lacking() == ["parameters_loaded"]
    svc.set_device_description(pid, device, "Changed")
    assert lacking() == []
    assert files.row(device).description == ""


def _open_ids(files: _Files, path: Path) -> dict[str, int | None]:
    return {d.name: d.open_id for d in files.svc.stored_devices(files.pid, path)}


def test_a_device_is_found_by_its_id_or_its_address(files: _Files) -> None:
    svc, pid = files.svc, files.pid
    other = files.add("Other", 6)
    gone = files.add("Gone", 7)
    path = files.copy()
    assert _open_ids(files, path) == {
        "Sensor": files.device,
        "Other": other,
        "Gone": gone,
    }
    svc.remove_device(pid, gone)
    assert _open_ids(files, path)["Gone"] is None
    # Another product at its address, with the id it had.
    new = files.add("New", 7, product="M-1_H-2_P-9")
    svc.set_fields(pid, [["device", new, {"application_program_ref_id": _NEW_APP}]])
    assert new == gone
    assert _open_ids(files, path)["Gone"] is None
    svc.remove_device(pid, new)
    replaced = files.add("Replacement", 7)
    assert _open_ids(files, path)["Gone"] == replaced
    svc.remove_device(pid, replaced)
    # A device of the backup that moved there is still itself.
    svc.set_individual_address(pid, other, "1.1.7" if files.area.address else "0.0.7")
    found = _open_ids(files, path)
    assert (found["Gone"], found["Other"]) == (None, other)


def test_ids_tell_nothing_after_another_import(files: _Files) -> None:
    svc, pid = files.svc, files.pid
    svc.ensure_origin(pid)
    path = files.copy()
    assert _open_ids(files, path) == {"Sensor": files.device}
    session = svc._state(pid).session
    origin = session.get(ProjectOrigin, pid)
    assert origin is not None
    origin.origin = "another file"
    session.commit()
    assert _open_ids(files, path) == {"Sensor": files.device}
    row = files.row(files.device)
    row.address = 9
    session.commit()
    assert _open_ids(files, path) == {"Sensor": None}


def test_a_device_added_again_has_its_place(files: _Files) -> None:
    svc, pid, device = files.svc, files.pid, files.device
    trade = svc.create_trade(pid, 0, "Light")
    svc.add_trade_device(pid, trade, device)
    svc.assign_additional_addresses(pid, device, 2)
    taken, free = (a.address for a in files.row(device).additional_addresses)
    assert taken is not None and free is not None
    ip: dict[str, Any] = {"Assign": "Fixed", "IPAddress": "192.0.2.7"}
    svc.set_fields(pid, [["device", device, {"ip_config": ip}]])
    path = files.copy()
    svc.remove_device(pid, device)
    files.add("Other", taken)

    new, _ = files.restore(path, device)

    row = files.row(new)
    assert [a.address for a in row.additional_addresses] == [None, free]
    assert row.ip_config == ip
    assert [link.trade_id for link in row.trade_links] == [trade]
    assert row.segment_id == files.segment


def test_a_group_address_is_found_by_its_number(files: _Files) -> None:
    """Deleted and made anew it has another id, which can be that of another one."""
    svc, pid, device = files.svc, files.pid, files.device
    (first, _second) = files.objects(device)
    svc.link_com_object(pid, first.id, files.groups[2])
    path = files.copy()
    svc.remove_group_address(pid, files.groups[2])
    svc.create_group_address(pid, 0, 0x0A00, "Another")
    again = svc.create_group_address(pid, 0, 0x0903, "Anew")
    assert files.restore(path, device) == (device, [])
    assert files.links(device) == [{again: True}, {}]
    assert svc.row(pid, GroupAddress, again) is not None


def test_an_unknown_device_is_a_key_error(files: _Files) -> None:
    with pytest.raises(KeyError):
        files.svc.stored_device(files.pid, files.copy(), 99)
