"""A restored project still reaches the devices downloaded with KNX Secure: it keeps the keys they
hold, and tells before when it cannot."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from sqlalchemy.exc import OperationalError

import xknxeditor.app.plugins.backups.service as service_mod
from editor_gui.plugins.backups.tests import service_support as test_service
from editor_gui.plugins.backups.tests.service_support import Env, _errors, _wait
from xknxeditor.app.device_info import serial_text
from xknxeditor.app.identifying import Identifying
from xknxeditor.app.plugins.backups.store import (
    KIND_CLOSE,
    KIND_RESTORE,
    Backup,
    BackupError,
)
from xknxeditor.app.plugins.backups.tests.secure_device import (
    PASSWORD,
    SERIAL_NUMBERS,
    add_device,
    give_key,
    held,
    scan_certificates,
    scan_in_another_project,
)
from xknxeditor.app.plugins.base import PluginAPI
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP
from xknxeditor.app.plugins.project.service_mixins.project_file import (
    DeviceWithKey,
    KeysLost,
)
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _two_lines,
)
from xknxeditor.download.scope import DownloadScope
from xknxeditor.proj import ProjectPasswordRequired
from xknxeditor.proj import ProjectService as CoreProjectService

env = test_service.env


def _lost(env: Env, backup: Backup) -> list[DeviceWithKey]:
    """The devices the question names."""
    with pytest.raises(KeysLost) as lost:
        env.backups.restore(backup)
    return lost.value.devices


def _scanned(env: Env) -> tuple[str | None, ...]:
    return tuple(serial_text(s) for s, _ in env.project.device_certificate_list())


def test_a_key_loaded_since_is_kept(env: Env) -> None:
    before = give_key(env.project, env.path)
    backup = _wait(env.backups.create())
    key = give_key(env.project, env.path)
    assert key != before
    env.later(minutes=5)
    env.backups.restore(backup)
    assert held(env.project)[0] == key
    (saved,) = (b for b in env.made() if b.info.kind == KIND_RESTORE)
    assert not saved.pinned
    assert all(key not in str(entry) for entry in env.log.get_records())
    # Also after it was closed and opened again, and on the way back.
    env.project.open(env.path, PASSWORD)
    assert held(env.project)[0] == key
    env.later(minutes=5)
    env.backups.restore(saved)
    assert held(env.project)[0] == key


def test_with_another_password_since(env: Env) -> None:
    give_key(env.project, env.path)
    backup = _wait(env.backups.create())
    key = give_key(env.project, env.path)
    env.project.set_project_password("new")
    env.later(minutes=5)
    env.backups.restore(backup, PASSWORD)
    assert env.project.project_password == PASSWORD
    assert held(env.project)[0] == key


def test_a_backup_without_a_password_gets_that_of_the_project(env: Env) -> None:
    add_device(env.project, env.path)
    backup = _wait(env.backups.create())
    key = give_key(env.project, env.path)
    env.later(minutes=5)
    env.backups.restore(backup)
    assert env.project.project_password == PASSWORD
    assert held(env.project) == [key]
    # It is only opened with it from now on.
    env.project.close()
    with pytest.raises(ProjectPasswordRequired):
        env.project.open(env.path)


def test_the_key_of_a_device_the_backup_does_not_have(env: Env) -> None:
    backup = _wait(env.backups.create())
    key = give_key(env.project, env.path)
    state = env.project.state_key()
    env.later(minutes=5)
    with pytest.raises(KeysLost) as lost:
        env.backups.restore(backup)
    (device,) = env.project.unloaded_devices
    assert [d.node_id for d in lost.value.devices] == [device.node_id]
    assert lost.value.devices[0].label == f"{device.individual_address} Sensor"
    assert key not in str(lost.value)
    assert env.project.state_key() == state
    assert [b.path for b in env.made()] == [backup.path]

    env.backups.restore(backup, without_keys=_lost(env, backup))
    assert env.project.unloaded_devices == []
    assert env.project.project_password is None
    saved = env.made()[0]
    # The only place that has the key now stays.
    assert (saved.info.kind, saved.pinned) == (KIND_RESTORE, True)
    env.later(minutes=5)
    env.backups.restore(saved, PASSWORD)
    assert held(env.project) == [key]
    assert env.project.state_key() == state


def test_scanned_certificates_at_no_device_are_kept(env: Env) -> None:
    backup = _wait(env.backups.create())
    scan_certificates(env.project)
    env.later(minutes=5)
    env.backups.restore(backup)
    assert _scanned(env) == SERIAL_NUMBERS
    # They need the password.
    assert env.project.project_password == PASSWORD
    saved = env.made()[0]
    assert (saved.info.kind, saved.pinned) == (KIND_RESTORE, False)


def test_scanned_certificates_of_another_project_are_asked_about(env: Env) -> None:
    backup = _wait(env.backups.create())
    scan_in_another_project(env.project, env.path)
    env.later(minutes=5)
    lost = _lost(env, backup)
    assert [(d.node_id, d.label) for d in lost] == [(None, s) for s in SERIAL_NUMBERS]
    assert _scanned(env) == SERIAL_NUMBERS
    assert [b.path for b in env.made()] == [backup.path]

    env.backups.restore(backup, without_keys=lost)
    assert _scanned(env) == ()
    assert env.project.project_password is None
    # Among the backups of this file, as the other project has a folder of its own.
    env.backups.wait_idle(30)
    saved = env.backups.list_now()[0]
    assert (saved.info.kind, saved.pinned) == (KIND_RESTORE, True)
    env.later(minutes=5)
    env.backups.restore(saved, PASSWORD)
    assert _scanned(env) == SERIAL_NUMBERS


def test_the_state_with_the_keys_is_written_anew(env: Env) -> None:
    """The newest backup has the same state, but nobody knows whether it can still be read."""
    older = _wait(env.backups.create())
    give_key(env.project, env.path)
    env.later(minutes=5)
    _wait(env.backups.create(kind=KIND_CLOSE))
    env.later(minutes=5)
    env.backups.restore(older, without_keys=_lost(env, older))
    assert [b.pinned for b in env.made()] == [True, False, False]
    assert env.backups.check(env.made()[0]) is None


def test_the_devices_are_named_in_address_order(env: Env) -> None:
    older = _wait(env.backups.create())
    for number in range(7):
        give_key(env.project, env.path, f"D{number}")
    with pytest.raises(KeysLost) as lost:
        env.backups.restore(older)
    assert [d.name for d in lost.value.devices] == [f"D{n}" for n in range(7)]
    assert lost.value.devices[-1].individual_address.endswith(".11")


def test_a_kept_state_that_cannot_be_pinned_restores_nothing(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    backup = _wait(env.backups.create())
    key = give_key(env.project, env.path)

    def fail(*_: object) -> Backup:
        raise BackupError("no pin")

    monkeypatch.setattr(service_mod, "set_pinned", fail)
    with pytest.raises(BackupError, match="no pin"):
        env.backups.restore(backup, without_keys=_lost(env, backup))
    assert held(env.project) == [key]


def test_a_device_the_question_did_not_name(env: Env) -> None:
    """Its key was loaded while the question was open."""
    backup = _wait(env.backups.create())
    give_key(env.project, env.path)
    named = _lost(env, backup)
    key = give_key(env.project, env.path, "Blinds")
    with pytest.raises(KeysLost) as lost:
        env.backups.restore(backup, without_keys=named)
    assert {d.name for d in lost.value.devices} == {"Sensor", "Blinds"}
    assert held(env.project, "Blinds") == [key]
    env.backups.restore(backup, without_keys=lost.value.devices)
    assert env.project.unloaded_devices == []


def test_a_download_running_into_a_device_the_backup_does_not_have(
    env: Env, tmp_path: Path
) -> None:
    """The project only knows that the device may have its key once the restore cut it off."""
    (tmp_path / "two").mkdir()
    lines = _two_lines(tmp_path / "two")
    project = env.project
    project.close()
    project.open(lines.path)
    project.set_project_password(PASSWORD)
    backup = _wait(env.backups.create())
    project.close()
    core = CoreProjectService()
    pid = core.open(lines.path, PASSWORD)
    segment, like = next(
        (s, d)
        for a in core.topology(pid, 0).areas
        for line in a.lines
        for s in line.segments
        for d in s.devices
        if d.id == lines.inside
    )
    device = core.add_device(
        pid,
        segment.id,
        like.product_ref_id,
        address=9,
        name="New",
        hardware2program_ref_id=like.hardware2program_ref_id,
    )
    core.set_secure_commissioning(pid, device, True)
    core.close(pid)
    project.open(lines.path, PASSWORD)
    connection = Mock(identifying=Identifying())
    connection.busy_for_queue.return_value = False
    connection.connection_label.return_value = "USB"
    connection.program_device.return_value = Future[Any]()
    operations = OperationsService(PluginAPI(1, project, Mock(), connection, Mock()))
    operations.enqueue_program(device, DownloadScope.FULL, origin=ORIGIN_MCP)
    connection.program_device.assert_called_once()
    env.later(minutes=5)

    lost = _lost(env, backup)

    assert [(d.node_id, d.name) for d in lost] == [(device, "New")]
    shown = project.find_device_by_node_id(device)
    assert shown is not None
    keys = project.device_keys(shown)
    assert keys is not None and len(keys.held) == 1
    env.later(minutes=5)
    env.backups.restore(backup, without_keys=lost)
    assert project.find_device_by_node_id(device) is None
    env.backups.wait_idle(30)
    assert next(b for b in env.backups.list_now() if b.info.kind == KIND_RESTORE).pinned


@pytest.mark.parametrize(
    ("error", "told"),
    [
        (OperationalError("SELECT x", {}, Exception("disk I/O error")), "disk I/O"),
        (KeyError("segment"), "segment"),
    ],
)
def test_the_keys_cannot_be_compared(
    env: Env, monkeypatch: pytest.MonkeyPatch, error: Exception, told: str
) -> None:
    backup = _wait(env.backups.create())
    key = give_key(env.project, env.path)

    def fail(*_args: object) -> None:
        raise error

    monkeypatch.setattr(CoreProjectService, "keys_lost_by", fail)
    with pytest.raises(BackupError, match=told):
        env.backups.restore(backup)
    assert held(env.project) == [key]
    assert _errors(env) == ["project not restored"]


def test_another_editor_changed_the_password(env: Env) -> None:
    """The keys here could not be read with it: the project has to be opened again first."""
    backup = _wait(env.backups.create())
    key = give_key(env.project, env.path)
    other = CoreProjectService()
    pid = other.open(env.path, PASSWORD)
    other.set_project_password(pid, "new")
    other.close(pid)
    with pytest.raises(BackupError):
        env.backups.restore(backup)
    env.project.open(env.path, "new")
    assert held(env.project) == [key]
