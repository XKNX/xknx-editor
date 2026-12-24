"""The keys a device was loaded with belong to that one device: they are kept for its serial number
when another device takes its place in the project, and survive undoing and redoing its adding."""

import base64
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
