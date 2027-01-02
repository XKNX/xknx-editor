"""One device of a backup, brought back into the open project."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import contextlib
import sqlite3
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.backups import service
from xknxeditor.app.plugins.backups.service import BackupService
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.backups.store import Backup, BackupError
from xknxeditor.app.plugins.backups.tests.secure_device import (
    PASSWORD,
    add_device,
    give_key,
    held,
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.device_restore import RestoredDevice
from xknxeditor.app.plugins.project.service_mixins.views import DeviceProduct
from xknxeditor.app.plugins.project.tests.parameter_reset_support import (
    CHANNEL_MODE,
    SECOND,
    SECOND_ON,
    SOURCE,
    modules_of,
    objects_of,
    open_project,
    reset_application,
    set_value,
    values_of,
)
from xknxeditor.app.plugins.project.tests.parameter_reset_support import (
    add_device as add_module_device,
)
from xknxeditor.app.runtime import RuntimeHooks, build_runtime
from xknxeditor.prod import MasterData
from xknxeditor.proj import InvalidProjectPassword
from xknxeditor.proj.core.events import LOADED_FIELDS
from xknxeditor.proj.db import SCHEMA_VERSION

_PRODUCT = (
    Path(__file__).parents[8]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)


@dataclass
class Env:
    project: ProjectService
    backups: BackupService
    path: Path

    def backup(self) -> Backup:
        backup = self.backups.create().future.result(timeout=60)
        assert backup is not None
        return backup

    def restore(
        self, backup: Backup, device_id: int, password: str | None = None
    ) -> RestoredDevice:
        with self.backups.unpacked(backup, password) as unpacked:
            return self.backups.restore_device(unpacked, device_id)

    @property
    def pid(self) -> str:
        assert self.project.pid is not None
        return self.project.pid

    def device(self, node_id: int) -> Device:
        device = self.project.find_device_by_node_id(node_id)
        assert device is not None
        return device

    def row(self, node_id: int) -> Any:
        row = self.project._svc.device_row(self.pid, node_id)
        assert row is not None
        return row

    def state(self, node_id: int) -> dict[str, Any]:
        """All that is set on the device, without ids of the project."""
        row = self.row(node_id)
        flags = ("read_flag", "transmit_flag", "communication_flag")
        return {
            "texts": (row.name, row.description),
            "program": (row.product_ref_id, row.hardware2program_ref_id),
            "parameters": sorted((p.ref_id, p.value) for p in row.parameters),
            "modules": sorted(mi.instance_id for mi in row.module_instances),
            "objects": {
                co.ref_id: (
                    tuple(getattr(co, f"{flag}_override") for flag in flags),
                    co.priority,
                    co.description_override,
                    co.text_override,
                    co.datapoint_type_override,
                    sorted(
                        (link.group_address.address, link.is_sending)
                        for link in co.links
                    ),
                )
                for co in row.com_objects
            },
            "data": sorted((b.name, bytes(b.data)) for b in row.binary_data),
            "addin": sorted(
                (a.app_id, a.suffix, bytes(a.data)) for a in row.addin_data
            ),
        }

    def loaded(self, node_id: int) -> dict[str, bool]:
        row = self.row(node_id)
        return {name: getattr(row, name) for name in LOADED_FIELDS}


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    rt = build_runtime(
        tmp_path / "catalog.xknxcatalog", RuntimeHooks(), master=MasterData(raw=None)
    )
    project = rt.api.project
    rt.backups.set_settings(BackupSettings(folder=str(tmp_path / "backups")))
    path = tmp_path / "home.xknx"
    project.new(path, name="Home")
    yield Env(project, rt.backups, path)
    if project.is_open:
        project.close()
    rt.backups.wait_idle(30)


def _actuator(env: Env) -> int:
    """A device of a real product with a setting of every kind, completely downloaded."""
    project = env.project
    project.catalog.import_knxprod(_PRODUCT)
    product = project.catalog.get_products()[0]
    app = project.catalog.get_application(product.application_id or "")
    assert app is not None
    building = project.create_space(None, "Building", "House")
    room = project.create_space(building, "Room", "Kitchen")
    node_id = project.add_device(
        product.product_ref_id,
        product.hardware2program_ref_id,
        "Buttons",
        app,
        address=10,
        space_id=room,
        product=DeviceProduct.of(product),
    )
    assert node_id is not None
    project.set_device_description(node_id, "", "Beside the door")
    for address in ("1/1/1", "1/1/2", "1/1/3"):
        assert project.create_group_address(address, f"GA {address}") is not None
    first = _objects(env, node_id)[0]
    _link(env, node_id, 0, "1/1/1", sending=True)
    _link(env, node_id, 0, "1/1/2")
    _link(env, node_id, 1, "1/1/3", sending=True)
    project.set_flag(env.device(node_id), first, "read", True)
    project.set_com_object_priority(env.device(node_id), first, "High")
    project._svc.upsert_device_binary_data(env.pid, node_id, "Tool", b"as backed up")
    project._svc.set_device_addin_data(
        env.pid, node_id, "M0083-A0001", {"data": b"\x01\x02"}
    )
    project._svc.set_device_commissioning(
        env.pid,
        node_id,
        serial_number="00FA:00000001",
        download=True,
        **dict.fromkeys(LOADED_FIELDS, True),
    )
    project._bump()
    return node_id


def _objects(env: Env, node_id: int) -> list[str]:
    return [co.id for co in env.device(node_id).get_visible_com_objects()]


def _link(
    env: Env, node_id: int, place: int, address: str, *, sending: bool = False
) -> None:
    com_object = env.device(node_id).get_visible_com_objects()[place]
    (group,) = (g for g in env.project.group_addresses if g.address == address)
    assert com_object.db_id is not None
    env.project.link_com_object_to_ga(com_object.db_id, group.id, is_sending=sending)


def _change(env: Env, node_id: int) -> None:
    """Change what a restore brings back, and on the first channel another function, which ends
    some group objects with their links."""
    project = env.project
    device = env.device(node_id)
    ui = device.dynamic_ui
    assert ui is not None
    before = set(_objects(env, node_id))
    for ref in ui.parameter_ref_ids():
        kind = ui.indexer.type_of(ui.local_ref_id(ref))
        choices = [str(c.value) for c in getattr(kind, "enumeration", ())]
        others = [c for c in choices if c != ui.get_value(ref)]
        if others:
            # Not a hidden one.
            with contextlib.suppress(ValueError):
                project.edit_params(device, [(ref, others[-1])])
            device = env.device(node_id)
            if set(_objects(env, node_id)) != before:
                break
    assert set(_objects(env, node_id)) != before
    project.set_device_name(node_id, "Buttons", "Changed")
    project.set_device_description(node_id, "Beside the door", "Changed")
    project._svc.upsert_device_binary_data(env.pid, node_id, "Tool", b"changed")
    project._svc.upsert_device_binary_data(env.pid, node_id, "New", b"new")
    project._svc.set_device_addin_data(
        env.pid, node_id, "M0083-A0001", {"data": b"\x03", "more": b"\x04"}
    )
    project._bump()


def test_the_devices_of_a_backup_are_listed(env: Env) -> None:
    node_id = _actuator(env)
    backup = env.backup()
    before = env.project.project_revision
    with env.backups.unpacked(backup) as unpacked:
        (found,) = env.backups.devices_in(unpacked)
        folder = unpacked.path.parent
        assert folder.is_dir()
    assert (found.device_id, found.open_id) == (node_id, node_id)
    assert (found.individual_address, found.name) == ("1.1.10", "Buttons")
    assert found.room == ("House", "Kitchen")
    assert found.product["product_name"]
    assert (
        found.application_program_ref_id == env.row(node_id).application_program_ref_id
    )
    # Nothing changed, and nothing is left.
    assert env.project.project_revision == before
    assert not folder.exists()

    env.project.remove_device(node_id)
    with env.backups.unpacked(backup) as unpacked:
        assert [d.open_id for d in env.backups.devices_in(unpacked)] == [None]


def test_a_changed_device_gets_its_settings_back_in_one_step(env: Env) -> None:
    node_id = _actuator(env)
    wanted, loaded = env.state(node_id), env.loaded(node_id)
    assert all(loaded.values())
    backup = env.backup()
    _change(env, node_id)
    other = env.project.create_group_address("1/1/9", "Added since")
    # What is the device's own now stays.
    env.project.set_device_individual_address(node_id, "1.1.10", "1.1.20")
    env.project._svc.set_device_commissioning(
        env.pid, node_id, serial_number="00FA:00000002"
    )
    changed = env.state(node_id)
    assert changed != wanted
    steps = len(env.project.history())

    restored = env.restore(backup, node_id)

    assert (restored.node_id, restored.created, restored.changed) == (
        node_id,
        False,
        True,
    )
    assert (restored.left_out_links, restored.not_restored) == ((), ())
    assert env.state(node_id) == wanted
    assert env.row(node_id).serial_number == "00FA:00000002"
    assert env.device(node_id).individual_address == "1.1.20"
    assert env.project.get_group_address(other) is not None
    assert "parameters" in env.project.pending_downloads()[node_id]
    # The device shown is the restored one.
    ui = env.device(node_id).dynamic_ui
    assert ui is not None
    assert all(ui.get_value(ref) == value for ref, value in wanted["parameters"])

    history = env.project.history()
    assert len(history) == steps + 1
    assert history[0].display_text == "Restored '1.1.10 Buttons' from a backup."
    assert env.project.undo()
    assert env.state(node_id) == changed
    assert env.project.redo()
    assert env.state(node_id) == wanted


def test_only_the_part_that_changed_counts_as_not_loaded(env: Env) -> None:
    node_id = _actuator(env)
    backup = env.backup()
    env.project.set_device_name(node_id, "Buttons", "Changed")
    assert env.restore(backup, node_id).changed
    assert env.row(node_id).name == "Buttons"
    assert all(env.loaded(node_id).values())

    first = _objects(env, node_id)[0]
    env.project.set_flag(env.device(node_id), first, "read", False)
    env.project._svc.set_device_commissioning(
        env.pid, node_id, download=True, communication_part_loaded=True
    )
    assert env.restore(backup, node_id).changed
    lacking = [name for name, loaded in env.loaded(node_id).items() if not loaded]
    assert lacking == ["communication_part_loaded"]


def test_a_device_in_that_state_already_makes_no_step(env: Env) -> None:
    node_id = _actuator(env)
    backup = env.backup()
    before = env.project.cursor
    restored = env.restore(backup, node_id)
    assert not restored.changed
    assert env.project.cursor == before
    assert all(env.loaded(node_id).values())


def test_a_deleted_device_comes_back_in_its_line_and_room(env: Env) -> None:
    node_id = _actuator(env)
    wanted = env.state(node_id)
    room = env.row(node_id).space_id
    env.project._svc.set_fields(
        env.pid, [["device", node_id, {"comment": "Spare part"}]]
    )
    backup = env.backup()
    env.project.remove_device(node_id)

    restored = env.restore(backup, node_id)

    new = restored.node_id
    assert (restored.created, restored.not_restored) == (True, ())
    assert env.state(new) == wanted
    row = env.row(new)
    assert (env.device(new).individual_address, row.space_id) == ("1.1.10", room)
    assert (row.serial_number, row.comment) == ("00FA:00000001", "Spare part")
    assert not any(env.loaded(new).values())

    assert env.project.undo()
    assert env.project.devices == []
    assert env.project.redo()
    assert env.state(new) == wanted
    assert env.row(new).serial_number == "00FA:00000001"
    # Restored once more, it is the device that is there now.
    env.project.set_device_name(new, "Buttons", "Changed")
    again = env.restore(backup, node_id)
    assert (again.node_id, again.created) == (new, False)
    assert env.row(new).name == "Buttons"


def test_what_is_taken_or_gone_is_told(env: Env) -> None:
    node_id = _actuator(env)
    room = env.row(node_id).space_id
    backup = env.backup()
    env.project.remove_device(node_id)
    env.project.remove_space(room)
    add_device(env.project, env.path, "Other")
    (other,) = env.project.unloaded_devices
    env.project.set_device_individual_address(
        other.node_id, other.individual_address or "", "1.1.10"
    )
    env.project._svc.set_device_commissioning(
        env.pid, other.node_id, serial_number="00FA:00000001"
    )

    restored = env.restore(backup, node_id)

    assert restored.created
    assert restored.not_restored == ("individual_address", "room", "serial_number")
    row = env.row(restored.node_id)
    assert (row.address, row.space_id, row.serial_number) == (None, None, "")
    assert row.segment_id is not None
    assert env.row(other.node_id).name == "Other"


def test_a_device_without_its_line_is_refused(env: Env) -> None:
    project = env.project
    area = project.get_areas()[0]
    line_id = project.create_line(area.id, 7, "Garden")
    assert line_id is not None
    line = project.find_line(line_id)
    assert line is not None and line.main_segment_id is not None
    add_device(project, env.path)
    (device,) = project.unloaded_devices
    project.move_device_to_segment(device.node_id, line.main_segment_id)
    backup = env.backup()
    project.remove_line(line_id)
    before = project.cursor
    with pytest.raises(BackupError, match=r"no longer has the line 0\.7 of the"):
        env.restore(backup, device.node_id)
    assert project.cursor == before
    assert project.unloaded_devices == []


def test_links_to_deleted_group_addresses_are_left_out(env: Env) -> None:
    node_id = _actuator(env)
    wanted = env.state(node_id)
    backup = env.backup()
    for address in ("1/1/1", "1/1/2"):
        (group,) = (g for g in env.project.group_addresses if g.address == address)
        env.project.remove_group_address(group.id)
    # Made anew it is another one with the same address.
    assert env.project.create_group_address("1/1/2", "Anew") is not None

    restored = env.restore(backup, node_id)

    (link,) = restored.left_out_links
    first = env.device(node_id).get_visible_com_objects()[0]
    assert (link.number, link.group_address, link.reason) == (
        first.number,
        "1/1/1",
        "deleted",
    )
    links = {ref: values[-1] for ref, values in env.state(node_id)["objects"].items()}
    expected = {ref: values[-1] for ref, values in wanted["objects"].items()}
    # The object sends on the one that is left.
    expected[env.row(node_id).com_objects[0].ref_id] = [
        ((1 << 11) + (1 << 8) + 2, True)
    ]
    assert links == expected


def test_a_link_to_a_group_address_secured_since_is_left_out(env: Env) -> None:
    node_id = _actuator(env)
    backup = env.backup()
    env.project.set_project_password(PASSWORD)
    second = env.device(node_id).get_visible_com_objects()[1]
    (group,) = (g for g in env.project.group_addresses if g.address == "1/1/3")
    assert second.db_id is not None
    (link,) = env.project.get_links_for_com_object(second.db_id)
    env.project._svc.unlink_com_object(env.pid, link.id)
    env.project._svc.set_group_address_security(env.pid, group.id, "On")
    env.project._bump()

    restored = env.restore(backup, node_id)

    assert [(x.group_address, x.reason) for x in restored.left_out_links] == [
        ("1/1/3", "secured")
    ]


def test_the_product_data_comes_from_the_backup(env: Env) -> None:
    node_id = _actuator(env)
    wanted = env.state(node_id)
    env.project._finish_product_data()
    backup = env.backup()
    env.project.remove_device(node_id)
    env.project.close()
    catalog = env.project.catalog
    for product in catalog.get_products():
        catalog.delete_product(product.product_ref_id)
    env.project.open(env.path)
    env.project.refresh_catalog_resolution()
    assert catalog.get_products() == []

    restored = env.restore(backup, node_id)

    assert restored.not_restored == ()
    assert env.device(restored.node_id).app is not None
    assert env.state(restored.node_id) == wanted


def test_a_device_without_product_data_anywhere_comes_back_as_it_was(env: Env) -> None:
    add_device(env.project, env.path)
    (device,) = env.project.unloaded_devices
    backup = env.backup()
    env.project.remove_device(device.node_id)
    restored = env.restore(backup, device.node_id)
    assert restored.not_restored == ("product_data",)
    (again,) = env.project.unloaded_devices
    assert (again.name, again.individual_address) == (
        "Sensor",
        device.individual_address,
    )


def test_a_device_keeps_the_newer_key(env: Env) -> None:
    old = give_key(env.project, env.path)
    (device,) = env.project.unloaded_devices
    backup = env.backup()
    new = give_key(env.project, env.path)
    before = held(env.project)
    assert before[0] == new != old
    env.project.set_device_name(device.node_id, "Sensor", "Renamed")
    assert env.restore(backup, device.node_id).changed
    assert held(env.project) == before


def test_a_deleted_device_gets_the_last_key_it_was_given(env: Env) -> None:
    """Also one loaded after the backup: the backup alone would lock the device out."""
    give_key(env.project, env.path)
    (device,) = env.project.unloaded_devices
    backup = env.backup()
    new = give_key(env.project, env.path)
    env.project.remove_device(device.node_id)
    restored = env.restore(backup, device.node_id)
    assert "knx_secure" not in restored.not_restored
    assert held(env.project)[0] == new
    assert env.project.undo() and env.project.redo()
    assert held(env.project)[0] == new


def test_keys_need_a_project_password(env: Env) -> None:
    give_key(env.project, env.path)
    (device,) = env.project.unloaded_devices
    backup = env.backup()
    env.project.remove_device(device.node_id)
    env.project.close()
    env.path.unlink()
    env.project.new(env.path, name="Home")
    guid = backup.info.project_guid
    assert env.project.ensure_guid() != guid
    restored = env.restore(backup, device.node_id, PASSWORD)
    assert "knx_secure" in restored.not_restored
    assert "enc1:" not in str(env.row(restored.node_id).extra_subtrees)


def test_another_password_is_refused_without_a_change(env: Env) -> None:
    give_key(env.project, env.path)
    (device,) = env.project.unloaded_devices
    backup = env.backup()
    env.project.set_project_password("another")
    before = env.project.cursor
    with pytest.raises(InvalidProjectPassword):
        env.restore(backup, device.node_id)
    env.project.set_device_name(device.node_id, "Sensor", "Renamed")
    assert env.restore(backup, device.node_id, PASSWORD).changed
    assert env.project.cursor == before + 2


def test_keys_are_sealed_for_the_password_of_the_project(env: Env) -> None:
    key = give_key(env.project, env.path)
    (device,) = env.project.unloaded_devices
    backup = env.backup()
    env.project.set_project_password("another")
    env.project.remove_device(device.node_id)
    env.restore(backup, device.node_id, PASSWORD)
    assert held(env.project) == [key]


def test_a_damaged_backup_changes_nothing(
    env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = _actuator(env)
    backup = env.backup()
    data = bytearray(backup.path.read_bytes())
    middle = len(data) // 2
    data[middle : middle + 200] = bytes(200)
    backup.path.write_bytes(data)
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    before = env.project.project_revision
    with pytest.raises(BackupError):
        env.restore(backup, node_id)
    assert env.project.project_revision == before
    assert list(temporary.iterdir()) == []


@pytest.mark.parametrize("newer", [False, True])
def test_a_backup_of_a_newer_version_is_refused(
    env: Env, monkeypatch: pytest.MonkeyPatch, newer: bool
) -> None:
    node_id = _actuator(env)
    backup = env.backup()
    _change(env, node_id)
    before, cursor = env.state(node_id), env.project.cursor
    extract = service.extract_project

    def extract_with_version(source: Path, dest: Path, *args: Any) -> None:
        extract(source, dest, *args)
        with contextlib.closing(sqlite3.connect(dest)) as db, db:
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + newer}")

    monkeypatch.setattr(service, "extract_project", extract_with_version)
    if newer:
        with (
            pytest.raises(BackupError, match="newer version of the editor"),
            env.backups.unpacked(backup),
        ):
            pass
        with pytest.raises(BackupError, match="newer version of the editor"):
            env.restore(backup, node_id)
        assert (env.state(node_id), env.project.cursor) == (before, cursor)
    else:
        assert env.restore(backup, node_id).changed


def test_an_unknown_device_is_an_error(env: Env) -> None:
    with pytest.raises(BackupError, match="no device with this id"):
        env.restore(env.backup(), 99)


def test_a_failure_in_the_middle_changes_nothing(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = _actuator(env)
    backup = env.backup()
    _change(env, node_id)
    changed, before = env.state(node_id), env.project.cursor

    def fail(*_args: Any) -> None:
        raise RuntimeError("no links")

    with monkeypatch.context() as patch:
        patch.setattr(env.project._svc, "restore_device_links", fail)
        with pytest.raises(BackupError, match="no links"):
            env.restore(backup, node_id)
    assert env.state(node_id) == changed
    assert env.project.cursor == before


def test_a_device_being_programmed_is_refused(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = _actuator(env)
    backup = env.backup()
    env.project.set_device_name(node_id, "Buttons", "Changed")
    monkeypatch.setattr(env.project, "_programming", lambda _node: "being programmed")
    with pytest.raises(BackupError, match="being programmed"):
        env.restore(backup, node_id)
    assert env.row(node_id).name == "Changed"


def test_module_instances_and_calculated_values_come_back(tmp_path: Path) -> None:
    project = open_project(tmp_path)
    app = reset_application()
    backups = BackupService(
        project, project.catalog.io_lock, Logger(LogService(), "backups")
    )
    backups.set_settings(BackupSettings(folder=str(tmp_path / "backups")))
    node_id = add_module_device(project, app)
    set_value(project, node_id, SOURCE, "5")
    set_value(project, node_id, SECOND_ON, "1")
    set_value(project, node_id, f"{SECOND}_{CHANNEL_MODE}", "4")
    wanted = (
        values_of(project, node_id),
        modules_of(project, node_id),
        objects_of(project, node_id),
    )
    backup = backups.create().future.result(timeout=60)
    assert backup is not None
    project.reset_parameters(node_id)
    assert modules_of(project, node_id) != wanted[1]
    with backups.unpacked(backup) as unpacked:
        assert backups.restore_device(unpacked, node_id).changed
        now = (
            values_of(project, node_id),
            modules_of(project, node_id),
            objects_of(project, node_id),
        )
        assert now == wanted
        project.remove_device(node_id)
        new = backups.restore_device(unpacked, node_id).node_id
    assert modules_of(project, new) == wanted[1]
    assert objects_of(project, new) == wanted[2]
    assert values_of(project, new) == wanted[0]
    project.close()
    backups.wait_idle(30)
