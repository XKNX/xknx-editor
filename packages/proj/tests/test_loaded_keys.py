"""The keys a device was loaded with belong to that one device: they are kept for its serial number
when another device takes its place in the project, and survive undoing and redoing its adding."""

import base64
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService, export_knxproj, import_knxproj
from xknxeditor.proj.core.service import IpSecrets
from xknxeditor.proj.models import Device, Event

_OLD, _NEW = (
    base64.b64encode(bytes.fromhex(serial)).decode("ascii")
    for serial in ("00FA12345678", "00FA87654321")
)
_PASSWORD = "Projekt-Passwort-9"
_TUNNELS = ["M-1_A-1_BI-1", "M-1_A-1_BI-2"]


class _Project:
    """A project with a KNX IP Secure device, loaded securely."""

    def __init__(self, tmp_path: Path, serial: str = _OLD) -> None:
        self.path = tmp_path / "p.xknx"
        self.svc = ProjectService()
        self.pid = self.svc.create(self.path, "P-0001")
        self.svc.set_project_password(self.pid, _PASSWORD)
        segment = self.svc.topology(self.pid, 0).areas[0].lines[0].segments[0].id
        self.start = self.svc.cursor(self.pid)
        self.device = self.svc.add_device(
            self.pid,
            segment,
            "M-1_H-1_P-1",
            address=5,
            name="IP",
            hardware2program_ref_id="M-1_H-1_HP-1",
            secure_commissioning=True,
        )
        self.svc.ensure_ip_secrets(self.pid, self.device, _TUNNELS)
        self.loaded(serial)

    def loaded(self, serial: str) -> None:
        """Record a secure download into the device with ``serial``."""
        self.serial(serial, download=True, individual_address_loaded=True)
        keys = self.svc.device_keys(self.pid, self.device)
        assert keys is not None and keys.tool_key is not None
        self.svc.set_tool_key_loaded(self.pid, self.device, keys.tool_key)
        self.svc.set_ip_secure_loaded(
            self.pid, self.device, authentication_code_hash=bytes(16)
        )

    def serial(self, serial: str, **fields: bool) -> None:
        self.svc.set_device_commissioning(
            self.pid,
            self.device,
            serial_number=serial,
            **fields,  # pyright: ignore[reportArgumentType]
        )

    def new_tool_key(self) -> None:
        self.svc.set_secure_commissioning(self.pid, self.device, False)
        self.svc.set_secure_commissioning(self.pid, self.device, True)

    @property
    def key(self) -> bytes | None:
        keys = self.svc.device_keys(self.pid, self.device)
        return keys.loaded_tool_key if keys is not None else None

    def lost_answer(self) -> bytes:
        """A download sends the device a new Tool Key, and its answer gets lost."""
        self.new_tool_key()
        keys = self.svc.device_keys(self.pid, self.device)
        assert keys is not None and keys.tool_key is not None
        self.svc.set_tool_key_unconfirmed(self.pid, self.device, keys.tool_key)
        return keys.tool_key

    @property
    def held(self) -> tuple[bytes, ...]:
        """The keys the device may have."""
        keys = self.svc.device_keys(self.pid, self.device)
        return keys.held if keys is not None else ()

    @property
    def secrets(self) -> IpSecrets:
        return self.svc.ip_secrets(self.pid, self.device)

    def security(self) -> str:
        row = self.svc._state(self.pid).session.get(Device, self.device)
        assert row is not None
        return (row.extra_subtrees or {}).get("Security", "")

    def reopen(self, password: str = _PASSWORD) -> None:
        self.svc.close(self.pid)
        self.pid = self.svc.open(self.path, password)

    def undo_all(self) -> None:
        self.svc.jump_to(self.pid, self.start)
        assert self.svc.devices(self.pid) == []

    def redo_all(self) -> None:
        while self.svc.redo(self.pid):
            pass


@pytest.fixture
def project(tmp_path: Path):
    result = _Project(tmp_path)
    yield result
    result.svc.close(result.pid)


@pytest.mark.parametrize("download", [True, False])
def test_another_device_does_not_hold_the_loaded_keys(
    project: _Project, download: bool
) -> None:
    old = project.key
    assert old is not None
    secrets = project.secrets
    project.serial(_NEW, download=download)
    assert project.key is None and "Loaded" not in project.security()
    # What the project gives the device stays: its Tool Key and passwords.
    assert project.secrets == secrets
    assert project.svc.secure_commissioning(project.pid, project.device)

    project.new_tool_key()
    project.loaded(_NEW)
    new = project.key
    assert new is not None and new != old
    # The wrong one: each key returns with its device, also after opening the project again.
    project.serial(_OLD)
    assert project.key == old
    assert "LoadedDeviceAuthenticationCodeHash" in project.security()
    project.reopen()
    project.serial(_NEW)
    assert project.key == new


def test_every_key_the_device_may_have_is_kept(project: _Project) -> None:
    first = project.key
    second, third = project.lost_answer(), project.lost_answer()
    assert project.held == (first, third, second)
    # Sent again, and lost again.
    project.svc.set_tool_key_unconfirmed(project.pid, project.device, second)
    assert project.held == (first, second, third)
    project.svc.set_tool_key_unconfirmed(project.pid, project.device, third)
    project.svc.set_secure_commissioning(project.pid, project.device, False)
    project.reopen()
    assert project.held == (first, third, second)
    # No answer to a key it cannot have tells anything.
    project.svc.set_tool_key_answered(project.pid, project.device, bytes(16))
    assert project.held == (first, third, second)
    project.svc.set_tool_key_answered(project.pid, project.device, second)
    assert project.held == (second,)
    assert _entries(project) == ""


def test_the_first_key_of_a_device_counts_as_loaded(project: _Project) -> None:
    """Without its answer too: besides it the device can only have its FDSK."""
    project.svc.set_tool_key_unloaded(project.pid, project.device)
    assert project.held == ()
    first = project.lost_answer()
    assert (project.key, project.held) == (first, (first,))
    project.svc.set_tool_key_unconfirmed(project.pid, project.device, first)
    assert project.held == (first,)


def test_a_factory_reset_ends_them(project: _Project) -> None:
    project.lost_answer()
    project.svc.set_tool_key_unloaded(project.pid, project.device)
    assert project.held == () and _entries(project) == ""


def test_they_stay_with_their_device(project: _Project) -> None:
    old = (project.key, project.lost_answer())
    project.serial(_NEW)
    assert project.held == ()
    project.new_tool_key()
    project.loaded(_NEW)
    new = (project.key, project.lost_answer())
    assert project.held == new
    # What is known of the one says nothing about the other.
    project.serial(_OLD)
    assert project.held == old
    project.svc.set_tool_key_answered(project.pid, project.device, old[1])
    project.serial(_NEW)
    assert project.held == new
    # A number that is cleared is not another one, and neither is one read with the key.
    project.serial("")
    assert project.held == new
    project.reopen()
    project.serial(_NEW)
    assert project.held == new
    project.serial("ABEiM0RV", download=True, same_device=True)
    assert project.held == new
    project.serial(_OLD)
    assert project.held == (old[1],)


def test_a_device_whose_number_was_not_known_keeps_them(tmp_path: Path) -> None:
    project = _Project(tmp_path, serial="")
    held = (project.key, project.lost_answer())
    assert project.held == held
    project.serial(_OLD)
    assert project.held == held
    project.serial(_NEW)
    assert project.held == ()
    assert project.svc.undo(project.pid) and project.held == held
    assert project.svc.undo(project.pid) and project.held == held
    project.svc.close(project.pid)


def test_undo_and_redo_leave_them(project: _Project) -> None:
    held = (project.key, project.lost_answer())
    project.svc.set_secure_commissioning(project.pid, project.device, False)
    project.undo_all()
    project.reopen()
    project.redo_all()
    assert project.held == held


def test_undo_and_redo_leave_them_after_a_number_read_with_the_key(
    project: _Project,
) -> None:
    project.serial(_NEW, download=True, same_device=True)
    held = (project.key, project.lost_answer())
    project.undo_all()
    project.redo_all()
    assert project.held == held


@pytest.mark.parametrize("undone", [False, True])
def test_they_are_encrypted_with_the_project_password(
    project: _Project, undone: bool
) -> None:
    held = (project.key, project.lost_answer(), project.lost_answer())
    held = (held[0], held[2], held[1])
    project.svc.set_secure_commissioning(project.pid, project.device, False)
    if undone:
        project.undo_all()
    project.svc.set_project_password(project.pid, "Another-1")
    project.reopen("Another-1")
    if undone:
        project.redo_all()
    assert project.held == held
    with closing(sqlite3.connect(project.path)) as db:
        stored = "\n".join(db.iterdump())
    for key in held:
        assert key is not None
        assert base64.b64encode(key).decode("ascii") not in stored


def test_a_backup_is_made_when_they_change(project: _Project) -> None:
    project.new_tool_key()
    before = project.svc.security_digest(project.pid)
    project.svc.set_tool_key_unconfirmed(project.pid, project.device, bytes(range(16)))
    assert project.svc.security_digest(project.pid) != before


def test_the_undo_of_a_serial_number_brings_the_key_back(project: _Project) -> None:
    old = project.key
    project.serial(_NEW)
    assert project.key is None
    assert project.svc.undo(project.pid)
    assert project.key == old
    assert project.svc.redo(project.pid)
    assert project.key is None


def test_the_first_serial_number_is_that_of_the_loaded_device(tmp_path: Path) -> None:
    project = _Project(tmp_path, serial="")
    key = project.key
    project.serial(_OLD)
    assert key is not None and project.key == key
    project.svc.close(project.pid)


def test_a_cleared_serial_number_is_not_forgotten(project: _Project) -> None:
    old = project.key
    project.serial("")
    assert project.key == old
    project.serial(_NEW)
    assert project.key is None
    project.serial("")
    project.serial(_OLD)
    assert project.key == old


def test_a_number_read_with_the_key_keeps_it(project: _Project) -> None:
    old = project.key
    project.serial(_NEW, download=True, same_device=True)
    assert project.key == old


@pytest.mark.parametrize("password", [_PASSWORD, "Another-1"])
def test_adding_the_device_again_keeps_its_keys(
    project: _Project, password: str
) -> None:
    key, secrets = project.key, project.secrets
    assert key is not None and secrets.management_password
    project.undo_all()
    if password != _PASSWORD:
        # Encrypted again with the new password, also in the undone step.
        project.svc.set_project_password(project.pid, password)
    project.reopen(password)
    project.redo_all()
    assert (project.key, project.secrets) == (key, secrets)


def test_adding_the_device_again_keeps_the_keys_of_both(project: _Project) -> None:
    old = project.key
    project.serial(_NEW)
    project.new_tool_key()
    project.loaded(_NEW)
    new = project.key
    project.undo_all()
    project.redo_all()
    assert project.key == new
    project.serial(_OLD)
    assert project.key == old


def test_the_kept_keys_are_encrypted(project: _Project) -> None:
    old = project.key
    assert old is not None
    project.serial(_NEW)
    project.undo_all()
    session = project.svc._state(project.pid).session
    stored = repr([event.data for event in session.query(Event)])
    assert "LoadedToolKey" in stored
    for secret in (
        base64.b64encode(old).decode("ascii"),
        project_password_of(project),
    ):
        assert secret not in stored
    project.redo_all()
    # Kept keys alone need the password too.
    with pytest.raises(ValueError):
        project.svc.set_project_password(project.pid, None)


def _entries(project: _Project) -> str:
    """The other keys of the device, as stored."""
    row = project.svc._state(project.pid).session.get(Device, project.device)
    assert row is not None
    return (row.extra_subtrees or {}).get("LoadedKeys", "")


def project_password_of(project: _Project) -> str:
    project.redo_all()
    password = project.secrets.management_password
    project.undo_all()
    assert password
    return password


def test_a_knxproj_only_has_the_keys_of_its_device(
    project: _Project, tmp_path: Path
) -> None:
    secrets = project.secrets
    lost = project.lost_answer()
    project.serial(_NEW)
    project.svc.close(project.pid)
    out = tmp_path / "out.knxproj"
    export_knxproj(project.path, out, password=_PASSWORD)
    again = tmp_path / "again.xknx"
    import_knxproj(out, again, password=_PASSWORD)
    project.path = again
    project.pid = project.svc.open(again, _PASSWORD)
    (row,) = project.svc.devices(project.pid)
    project.device = row.id
    assert (row.serial_number, project.key) == (_NEW, None)
    assert project.secrets == secrets
    assert "LoadedKeys" not in (row.extra_subtrees or {})
    # The project exported still has all of them.
    project.svc.close(project.pid)
    project.path = tmp_path / "p.xknx"
    project.pid = project.svc.open(project.path, _PASSWORD)
    project.serial(_OLD)
    assert project.held[1:] == (lost,)


def test_a_knxproj_has_no_key_the_device_only_may_have(
    project: _Project, tmp_path: Path
) -> None:
    lost = project.lost_answer()
    project.svc.set_secure_commissioning(project.pid, project.device, False)
    out = tmp_path / "out.knxproj"
    project.svc.close(project.pid)
    export_knxproj(project.path, out, password=_PASSWORD)
    again = tmp_path / "again.xknx"
    import_knxproj(out, again, password=_PASSWORD)
    first = project.svc.open(again, _PASSWORD)
    (row,) = project.svc.devices(first)
    keys = project.svc.device_keys(first, row.id)
    assert keys is not None and lost not in (*keys.held, keys.tool_key)
    project.svc.close(first)
    project.pid = project.svc.open(project.path, _PASSWORD)
    assert project.held == (keys.loaded_tool_key, lost)


def test_the_devices_that_hold_a_key(tmp_path: Path) -> None:
    project = _Project(tmp_path)
    svc, pid = project.svc, project.pid
    assert svc.loaded_key_devices(pid) == {project.device}
    # Another device in its place does not hold it, though it is commissioned securely.
    project.serial(_NEW)
    assert svc.secure_commissioned_devices(pid) == {project.device}
    assert svc.loaded_key_devices(pid) == set()
    project.serial(_OLD)
    assert svc.loaded_key_devices(pid) == {project.device}
    svc.set_tool_key_unloaded(pid, project.device)
    assert svc.loaded_key_devices(pid) == set()
