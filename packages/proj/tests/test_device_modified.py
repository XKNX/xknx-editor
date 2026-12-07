"""The "Last Modified" times of a device and of the project: which edits stamp them, and that
undo does not set them back."""

from __future__ import annotations

import datetime
from pathlib import Path

from sqlalchemy import text

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.modified import project_timestamp
from xknxeditor.proj.models import ComObject, Device, Project


def _project(tmp_path: Path) -> tuple[ProjectService, str, int, int]:
    """A new project with a device with one group object, and a group address."""
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    segment = next(ln for ln in area.lines if ln.address == 1).segments[0].id
    device = svc.add_device(
        pid, segment, "P-1", address=5, com_objects=[("O-1_R-1", None)]
    )
    com_object = (
        svc._state(pid).session.query(ComObject).filter_by(device_id=device).one().id  # type: ignore[attr-defined]
    )
    return svc, pid, device, com_object


def _stamp(svc: ProjectService, pid: str, device: int) -> str | None:
    session = svc._state(pid).session  # type: ignore[attr-defined]
    return session.get(Device, device).last_modified


def _clear(svc: ProjectService, pid: str, device: int) -> None:
    session = svc._state(pid).session  # type: ignore[attr-defined]
    session.get(Device, device).last_modified = None
    session.commit()


def test_the_stored_time() -> None:
    moment = datetime.datetime(2026, 1, 24, 11, 38, 26, 811113, tzinfo=datetime.UTC)
    assert project_timestamp(moment) == "2026-01-24T11:38:26.811113Z"
    assert project_timestamp(moment.replace(microsecond=500000)) == (
        "2026-01-24T11:38:26.5Z"
    )
    assert project_timestamp(moment.replace(microsecond=0)) == "2026-01-24T11:38:26Z"
    assert project_timestamp().endswith("Z")


def test_edits_that_stamp_it(tmp_path: Path) -> None:
    svc, pid, device, com_object = _project(tmp_path)
    # Adding the device stamped it.
    assert _stamp(svc, pid, device)
    for edit in (
        lambda: svc.set_parameter(pid, device, "P-1_R-1", "7"),
        lambda: svc.set_com_object_flag(pid, com_object, "read_flag", True),
        lambda: svc.set_device_commissioning(pid, device, serial_number="ABC"),
    ):
        _clear(svc, pid, device)
        edit()
        assert _stamp(svc, pid, device), edit
    # A name and a description do not.
    _clear(svc, pid, device)
    svc.set_device_name(pid, device, "Dimmer")
    svc.set_device_description(pid, device, "Hall")
    assert _stamp(svc, pid, device) is None


def test_undo_and_downloads(tmp_path: Path) -> None:
    svc, pid, device, com_object = _project(tmp_path)
    svc.set_parameter(pid, device, "P-1_R-1", "7")
    _clear(svc, pid, device)
    # Undoing a parameter change leaves it; undoing a flag change stamps it again.
    svc.undo(pid)
    assert _stamp(svc, pid, device) is None
    svc.set_com_object_flag(pid, com_object, "read_flag", True)
    _clear(svc, pid, device)
    svc.undo(pid)
    assert _stamp(svc, pid, device)
    # A download changes the loaded ticks, but not "Last Modified".
    _clear(svc, pid, device)
    svc.set_device_commissioning(
        pid,
        device,
        communication_part_loaded=True,
        last_download=project_timestamp(),
        download=True,
    )
    assert _stamp(svc, pid, device) is None
    # Linking a group address marks the group communication not loaded: that stamps it.
    ga = svc.create_group_address(pid, 0, 0x0901, "Light")
    svc.link_com_object(pid, com_object, ga)
    assert _stamp(svc, pid, device)
    # Once it is not loaded, a further link changes nothing that was downloaded.
    _clear(svc, pid, device)
    other = svc.create_group_address(pid, 0, 0x0902, "Light 2")
    svc.link_com_object(pid, com_object, other)
    assert _stamp(svc, pid, device) is None


def _project_stamp(svc: ProjectService, pid: str) -> str:
    session = svc._state(pid).session  # type: ignore[attr-defined]
    return session.query(Project).one().last_modified


def _moment(stamp: str) -> datetime.datetime:
    """A stored time (up to seven fractional digits) as a datetime, to the microsecond."""
    whole, _, fraction = stamp.removesuffix("Z").partition(".")
    moment = datetime.datetime.fromisoformat(whole).replace(tzinfo=datetime.UTC)
    return moment.replace(microsecond=int(f"{fraction:0<6}"[:6]))


def _set_project_stamp(svc: ProjectService, pid: str, stamp: str) -> None:
    session = svc._state(pid).session  # type: ignore[attr-defined]
    session.query(Project).one().last_modified = stamp
    session.commit()


def test_every_change_stamps_the_project(tmp_path: Path) -> None:
    svc, pid, device, _com_object = _project(tmp_path)
    old = "2020-01-02T03:04:05Z"
    for edit in (
        # Also a change that leaves the device's time as it is.
        lambda: svc.set_device_name(pid, device, "Dimmer"),
        lambda: svc.set_project_name(pid, "Renamed"),
        lambda: svc.undo(pid),
        lambda: svc.redo(pid),
        lambda: svc.set_device_commissioning(
            pid, device, communication_part_loaded=True, download=True
        ),
        lambda: svc.set_backbone_security(pid, "Off"),
        lambda: svc.set_project_password(pid, "secret"),
    ):
        _set_project_stamp(svc, pid, old)
        before = datetime.datetime.now(datetime.UTC).replace(microsecond=0)
        edit()
        assert _moment(_project_stamp(svc, pid)) >= before, edit
    # Undo does not set it back.
    _set_project_stamp(svc, pid, old)
    svc.set_device_description(pid, device, "Hall")
    stamp = _moment(_project_stamp(svc, pid))
    svc.undo(pid)
    assert _moment(_project_stamp(svc, pid)) >= stamp


def test_reading_and_opening_leave_the_project_time(tmp_path: Path) -> None:
    svc, pid, _device, _com_object = _project(tmp_path)
    old = "2020-01-02T03:04:05Z"
    _set_project_stamp(svc, pid, old)
    svc.devices(pid)
    svc.history(pid)
    svc.close(pid)
    pid = svc.open(tmp_path / "p.xknx")
    assert _project_stamp(svc, pid) == old


def test_protecting_a_clear_password_on_open_leaves_the_project_time(
    tmp_path: Path,
) -> None:
    svc, pid, _device, _com_object = _project(tmp_path)
    old = "2020-01-02T03:04:05Z"
    _set_project_stamp(svc, pid, old)
    session = svc._state(pid).session  # type: ignore[attr-defined]
    # An earlier build kept the password in the clear.
    session.execute(text("ALTER TABLE projects ADD COLUMN password TEXT"))
    session.execute(text("UPDATE projects SET password = 'secret'"))
    session.commit()
    svc.close(pid)
    pid = svc.open(tmp_path / "p.xknx", "secret")
    assert svc.is_password_protected(pid)
    assert _project_stamp(svc, pid) == old
