"""Restoring a backup: the project keeps the way into its devices, the KNX Secure keys they hold
and their serial numbers (see ``xknxeditor.proj.core.carry_keys``)."""

from __future__ import annotations

import itertools
import shutil
import sqlite3
from collections.abc import Collection, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any, ClassVar

import pytest
from sqlalchemy.exc import OperationalError

from xknxeditor.proj import ProjectService, ProjectWriteError
from xknxeditor.proj.core.carry_loaded import Carried, LostKey
from xknxeditor.proj.core.events import LOADED_FIELDS
from xknxeditor.proj.core.fdsk import Fdsk
from xknxeditor.proj.core.knxproj_export import export_knxproj
from xknxeditor.proj.core.knxproj_import import import_knxproj
from xknxeditor.proj.core.loaded_keys import LOADED_KEYS
from xknxeditor.proj.models import Device, Event

_PASSWORD = "Projekt-Passwort-9"
_NEW_PASSWORD = "Anderes-Passwort-7"
# The serial numbers of four devices, as the project stores them, and Tool Keys.
_S1, _S2, _S3, _S4 = "APoSNFZ4", "APqHZUMh", "APoRIjNE", "APoRIjNF"
_K1, _K2, _K3, _K4 = (bytes([n]) * 16 for n in (0x11, 0x22, 0x33, 0x44))
_EARLY, _LATE, _LATER = (f"2026-0{month}-01T10:00:00Z" for month in (3, 4, 5))


class Site:
    """A project with a device, backed up and restored as the editor does it."""

    def __init__(self, folder: Path, password: str | None = _PASSWORD) -> None:
        self.folder = folder
        self.svc = ProjectService()
        self._numbers = itertools.count()
        self.password = password
        self.pid = self.svc.create(folder / "p.xknx", "P-0C02")
        if password:
            self.svc.set_project_password(self.pid, password)
        lines = self.svc.topology(self.pid, 0).areas[0].lines
        self.segment = lines[0].segments[0].id
        self.dev = self.add(5)
        self.carried = Carried({}, frozenset())

    def add(self, address: int, segment: int | None = None, **more: Any) -> int:
        return self.svc.add_device(
            self.pid,
            segment or self.segment,
            "P-1",
            address=address,
            name=f"Device {address}",
            hardware2program_ref_id="HP-1",
            application_program_ref_id="A-1",
            **more,
        )

    def load(
        self,
        key: bytes | None = None,
        serial: str | None = None,
        *,
        device: int | None = None,
        at: str | None = _LATE,
        same_device: bool = False,
        **more: Any,
    ) -> None:
        """What the editor records after a download, a secure one with ``key``."""
        device = device or self.dev
        self.svc.set_device_commissioning(
            self.pid,
            device,
            download=True,
            last_download=at,
            serial_number=serial,
            same_device=same_device,
            **dict.fromkeys(LOADED_FIELDS, True),  # type: ignore[arg-type]
            **more,
        )
        if key is not None:
            self.svc.set_tool_key_loaded(self.pid, device, key)

    def cut_off(self, key: bytes, device: int | None = None) -> None:
        """A secure download that sent the key and did not get an answer."""
        device = device or self.dev
        self.svc.set_tool_key_unconfirmed(self.pid, device, key)
        self.svc.set_device_commissioning(
            self.pid, device, download=True, application_program_loaded=False
        )

    def session(self) -> Any:
        return self.svc._state(self.pid).session  # type: ignore[attr-defined]

    def row(self, device: int | None = None) -> Device:
        return self.session().get_one(Device, device or self.dev)

    def held(self, device: int | None = None) -> tuple[bytes, ...]:
        """The keys a download tries, in this order."""
        keys = self.svc.device_keys(self.pid, device or self.dev)
        return keys.held if keys is not None else ()

    def serial(self, device: int | None = None) -> str:
        return self.row(device).serial_number

    def backup(self) -> Path:
        path = self.folder / f"backup-{next(self._numbers)}.xknx"
        self.svc.copy_to(self.pid, path)
        return path

    def lost(self, backup: Path, password: str | None = _PASSWORD) -> list[LostKey]:
        before = backup.read_bytes()
        lost = list(self.svc.keys_lost_by(self.pid, backup, password))
        assert backup.read_bytes() == before
        return lost

    def restore(self, backup: Path, password: str | None = _PASSWORD) -> Path:
        """Returns the state before, which the editor keeps as a backup."""
        kept = self.backup()
        lost = self.lost(backup, password)
        path = self.folder / f"p-{next(self._numbers)}.xknx"
        shutil.copy(backup, path)
        self.carried = self.svc.carry_loaded_state(self.pid, path, password)
        assert list(self.carried.lost_keys) == lost
        self.svc.close(self.pid)
        self.password = self.password if self.carried.protected else password
        self.pid = self.svc.open(path, self.password)
        assert not self.svc.needs_password(self.pid)
        return kept

    def raw(self) -> bytes:
        return self.backup().read_bytes()


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    site = Site(tmp_path)
    yield site
    for pid in site.svc.list():
        site.svc.close(pid)


def test_the_first_key_was_loaded_since(site: Site) -> None:
    site.load(at=_EARLY)
    backup = site.backup()
    site.load(_K1, _S1)
    kept = site.restore(backup)
    assert (site.held(), site.serial()) == ((_K1,), _S1)
    assert site.carried.lost_keys == ()
    # It is no edit, and the state before still has it.
    assert not site.svc.secure_commissioning(site.pid, site.dev)
    site.restore(kept)
    assert (site.held(), site.serial()) == ((_K1,), _S1)


def test_a_new_key_was_loaded_since(site: Site) -> None:
    site.load(_K1, _S1, at=_EARLY)
    backup = site.backup()
    site.load(_K2, _S1)
    kept = site.restore(backup)
    # First the one of the later download. The one before is not needed, but it is not lost either.
    assert site.held() == (_K2, _K1)
    site.restore(kept)
    assert site.held() == (_K2, _K1)
    site.load(_K3, _S1, at=_LATER)
    assert site.held() == (_K3,)
    site.restore(backup)
    assert site.held() == (_K3, _K1)


@pytest.mark.parametrize(
    ("before", "after", "later"),
    [
        ("2026-03-01T10:00:00Z", "2026-03-01T10:00:00.1Z", True),
        ("2026-03-01T10:00:00.12Z", "2026-03-01T10:00:00.1234567Z", True),
        ("2026-03-01T10:00:00.5Z", "2026-03-01T10:00:01+00:00", True),
        ("2026-03-01T10:00:00Z", "2026-03-01T10:00:00Z", False),
        ("2026-03-01T10:00:02Z", "2026-03-01T10:00:01Z", False),
        ("2026-03-01T10:00:00Z", "2026-03-01T11:30:00+02:00", False),
        ("2026-03-01T10:00:00Z", "a time", False),
    ],
)
def test_the_key_of_the_later_download_is_tried_first(
    site: Site, before: str, after: str, later: bool
) -> None:
    site.load(_K1, _S1, at=before)
    backup = site.backup()
    site.load(_K2, _S1, at=after)
    site.restore(backup)
    assert set(site.held()) == {_K1, _K2}
    assert site.held()[0] == _K2 or not later


def test_nothing_was_loaded_since(site: Site) -> None:
    site.load(_K1, _S1)
    backup = site.backup()
    site.svc.set_parameter(site.pid, site.dev, "P-1_R-1", "7")
    path = Path(shutil.copy(backup, site.folder / "copy.xknx"))
    site.svc.carry_loaded_state(site.pid, path, _PASSWORD)
    assert path.read_bytes() == backup.read_bytes()


def test_the_keys_a_device_may_have_taken(site: Site) -> None:
    site.load(_K1, _S1, at=_EARLY)
    backup = site.backup()
    site.cut_off(_K2)
    site.cut_off(_K3)
    held = site.held()
    assert held == (_K1, _K3, _K2)
    site.restore(backup)
    assert site.held() == held


def test_the_keys_of_a_restored_state_that_did_not_know_them(site: Site) -> None:
    """The way back to the state with the key, from one an earlier version restored: the backup is
    the only place that has it, and tries to load without it do not count."""
    site.load(_K1, _S1, at=_EARLY)
    older = site.backup()
    site.load(_K2, _S1)
    newer = site.backup()
    site.svc.close(site.pid)
    site.pid = site.svc.open(older, _PASSWORD)
    for _ in range(3):
        site.svc.set_device_commissioning(
            site.pid, site.dev, download=True, application_program_loaded=False
        )
    site.restore(newer)
    assert site.held() == (_K2, _K1)
    assert site.serial() == _S1


def test_only_the_address_was_loaded_since(site: Site) -> None:
    """Its record has the time of a download, but tells nothing about the key."""
    site.load(at=_EARLY)
    older = site.backup()
    site.load(_K1, _S1)
    newer = site.backup()
    site.svc.close(site.pid)
    site.pid = site.svc.open(older, _PASSWORD)
    site.svc.set_device_commissioning(
        site.pid,
        site.dev,
        download=True,
        last_download=_LATER,
        serial_number=_S1,
        individual_address_loaded=True,
    )
    site.restore(newer)
    assert (site.held(), site.serial()) == ((_K1,), _S1)


def test_the_same_backup_twice(site: Site) -> None:
    site.svc.set_device_commissioning(site.pid, site.dev, serial_number=_S3)
    backup = site.backup()
    site.load(_K1, _S1)
    site.svc.remove_device(site.pid, site.dev)
    for _ in range(3):
        site.restore(backup)
        assert (site.held(), site.serial()) == ((_K1,), _S1)


@pytest.mark.parametrize("typed", [True, False], ids=["typed", "taken over"])
def test_a_new_serial_number_after_an_older_state(site: Site, typed: bool) -> None:
    """Going back to a state brings its number back: nothing was loaded in between."""
    site.load(_K1, _S1)
    older = site.backup()
    site.svc.set_device_commissioning(
        site.pid, site.dev, serial_number=_S2, download=not typed
    )
    site.svc.add_device_certificate(site.pid, _certificate(_S2, _K2))
    kept = site.restore(older)
    assert (site.held(), site.serial()) == ((_K1,), _S1)
    site.restore(kept)
    assert (site.held(), site.serial()) == ((), _S2)
    keys = site.svc.device_keys(site.pid, site.dev)
    assert keys is not None and keys.fdsk == _K2
    site.svc.set_device_commissioning(site.pid, site.dev, serial_number=_S1)
    assert site.held() == (_K1,)


def test_two_older_states_after_the_device_was_removed(site: Site) -> None:
    first = site.backup()
    site.load(_K1, _S1, at=_EARLY)
    second = site.backup()
    site.load(_K2, _S2)
    site.svc.remove_device(site.pid, site.dev)
    for backup in (first, second, first, second):
        site.restore(backup)
        assert (site.held(), site.serial()) == ((_K2,), _S2)


def test_an_answer_settles_which_key_it_is(site: Site) -> None:
    site.load(_K1, _S1)
    backup = site.backup()
    site.cut_off(_K2)
    site.restore(backup)
    site.svc.set_tool_key_answered(site.pid, site.dev, _K2)
    assert site.held() == (_K2,)


def test_a_device_reset_since(site: Site) -> None:
    """The project keeps a key it is not sure about: its download also tries the FDSK."""
    site.load(_K1, _S1)
    backup = site.backup()
    site.svc.set_tool_key_unloaded(site.pid, site.dev)
    site.svc.set_device_commissioning(
        site.pid, site.dev, download=True, **dict.fromkeys(LOADED_FIELDS, False)
    )
    site.restore(backup)
    assert (site.held(), site.serial()) == ((_K1,), _S1)
    site.load(at=_LATER)
    site.svc.set_tool_key_unloaded(site.pid, site.dev)
    site.restore(backup)
    assert site.held() == (_K1,)


# --- serial numbers ----------------------------------------------------------


def test_a_device_replaced_since(site: Site) -> None:
    site.load(_K1, _S1, at=_EARLY)
    backup = site.backup()
    site.load(_K2, _S2)
    site.restore(backup)
    assert (site.held(), site.serial()) == ((_K2,), _S2)
    # The key of the one before returns with it.
    site.svc.set_device_commissioning(site.pid, site.dev, serial_number=_S1)
    assert site.held() == (_K1,)
    site.svc.set_device_commissioning(site.pid, site.dev, serial_number=_S2)
    assert site.held() == (_K2,)


def test_a_device_replaced_before_the_backup(site: Site) -> None:
    site.load(_K1, _S1, at=_EARLY)
    site.load(_K2, _S2)
    backup = site.backup()
    # The first one is back, with a new key.
    site.load(_K3, _S1, at=_LATER)
    site.restore(backup)
    assert (site.held(), site.serial()) == ((_K3, _K1), _S1)
    site.svc.set_device_commissioning(site.pid, site.dev, serial_number=_S2)
    assert site.held() == (_K2,)


def test_a_serial_number_read_without_a_download(site: Site) -> None:
    site.load(_K1)
    backup = site.backup()
    site.svc.set_device_commissioning(site.pid, site.dev, serial_number=_S1)
    site.restore(backup)
    assert (site.held(), site.serial()) == ((_K1,), _S1)


def test_a_serial_number_only_typed_for_another_device(site: Site) -> None:
    site.load(_K1, _S1)
    backup = site.backup()
    site.svc.set_device_commissioning(site.pid, site.dev, serial_number=_S2)
    assert site.held() == ()
    site.restore(backup)
    assert (site.held(), site.serial()) == ((_K1,), _S1)


def test_the_address_was_unloaded(site: Site) -> None:
    """The project does not know the serial number any more, but whose the key is."""
    site.load(_K1, _S1)
    backup = site.backup()
    site.svc.set_device_commissioning(
        site.pid,
        site.dev,
        download=True,
        clear_network=True,
        **dict.fromkeys(LOADED_FIELDS, False),
    )
    assert (site.held(), site.serial()) == ((_K1,), "")
    site.restore(backup)
    assert (site.held(), site.serial()) == ((_K1,), _S1)


def test_a_serial_number_that_is_not_known_any_more(site: Site) -> None:
    site.load(_K1, _S1, at=_EARLY)
    backup = site.backup()
    site.svc.set_device_commissioning(site.pid, site.dev, serial_number="")
    site.load(_K2)
    site.restore(backup)
    assert (site.held(), site.serial()) == ((_K2, _K1), "")


def test_the_mac_address_goes_with_the_serial_number(site: Site) -> None:
    def config() -> dict[str, str]:
        return site.row().ip_config or {}

    site.load(serial=_S1, at=_EARLY)
    bare = site.backup()
    site.load(serial=_S1, mac_address="00:00:00:00:00:01")
    first = site.backup()
    site.restore(bare)
    assert config()["MACAddress"] == "00:00:00:00:00:01"
    site.load(serial=_S2, at=_LATER, mac_address="00:00:00:00:00:02")
    site.restore(first)
    assert (site.serial(), config()["MACAddress"]) == (_S2, "00:00:00:00:00:02")
    # Not the one of another device.
    site.row().ip_config = None
    site.session().commit()
    site.restore(first)
    assert (site.serial(), config().get("MACAddress")) == (_S2, None)


def test_the_last_sequence_number_read(site: Site) -> None:
    def sequence() -> int | None:
        return site.svc.device_sequence_number(site.pid, site.dev)

    site.load(_K1, _S1, at=_EARLY)
    site.svc.set_device_sequence_number(site.pid, site.dev, 100)
    backup = site.backup()
    site.load(_K1, _S1)
    site.svc.set_device_sequence_number(site.pid, site.dev, 200)
    kept = site.restore(backup)
    assert sequence() == 200
    site.restore(kept)
    assert sequence() == 200
    # Another device counts on its own.
    site.load(_K2, _S2, at=_LATER)
    site.svc.set_device_sequence_number(site.pid, site.dev, 3)
    site.restore(backup)
    assert sequence() == 3


def test_the_sequence_number_of_a_replaced_device_is_not_kept(site: Site) -> None:
    site.load(_K1, _S1, at=_EARLY)
    site.svc.set_device_sequence_number(site.pid, site.dev, 100)
    backup = site.backup()
    site.load(serial=_S2)
    subtrees = dict(site.row().extra_subtrees or {})
    subtrees.pop("Security")
    site.row().extra_subtrees = subtrees
    site.session().commit()
    site.restore(backup)
    assert site.serial() == _S2
    assert site.svc.device_sequence_number(site.pid, site.dev) is None


def test_the_sequence_number_of_another_device_with_the_same_serial_number(
    site: Site,
) -> None:
    other = site.add(6)
    site.load(_K1, _S1, at=_EARLY)
    site.svc.set_device_sequence_number(site.pid, site.dev, 100)
    backup = site.backup()
    site.load(_K2, _S2, device=other)
    site.svc.set_device_sequence_number(site.pid, other, 900)
    # Taken over from a device in programming mode, then the download failed.
    site.svc.set_device_commissioning(site.pid, other, serial_number=_S1)
    site.restore(backup)
    assert site.svc.device_sequence_number(site.pid, site.dev) == 100


def test_the_ip_secure_keys(site: Site) -> None:
    site.load(_K1, _S1, at=_EARLY)
    backup = site.backup()
    site.load(_K1, _S1)
    site.svc.set_ip_secure_loaded(
        site.pid, site.dev, backbone_key=_K2, authentication_code_hash=_K3
    )
    before = site.svc.ip_secrets(site.pid, site.dev)
    subtree = (site.row().extra_subtrees or {})["Security"]
    names = ("LoadedIPRoutingBackboneKey", "LoadedDeviceAuthenticationCodeHash")
    assert all(name in subtree for name in names)
    site.restore(backup)
    subtree = (site.row().extra_subtrees or {})["Security"]
    assert all(name in subtree for name in names)
    assert site.svc.ip_secrets(site.pid, site.dev) == before


# --- other devices -----------------------------------------------------------


def test_a_device_added_since_loses_its_key(site: Site) -> None:
    site.load(_K1, _S1, at=_EARLY)
    backup = site.backup()
    device = site.add(6)
    site.load(_K2, _S2, device=device)
    plain = site.add(7)
    site.load(device=plain)
    assert site.lost(backup) == [LostKey(device, "Device 6")]
    kept = site.restore(backup)
    assert site.held() == (_K1,)
    # On the way back nothing is lost.
    assert site.lost(kept) == []
    site.restore(kept)
    assert site.held(device) == (_K2,)


def test_the_key_of_a_replaced_device_that_was_added_since(site: Site) -> None:
    backup = site.backup()
    device = site.add(6)
    site.load(_K1, _S1, device=device, at=_EARLY)
    site.load(_K2, _S2, device=device)
    assert site.lost(backup) == [
        LostKey(device, "Device 6"),
        LostKey(device, "Device 6", _S1),
    ]


def test_an_id_given_to_another_device(site: Site) -> None:
    other = site.add(6)
    site.load(_K1, _S1, device=other, at=_EARLY)
    backup = site.backup()
    site.svc.remove_device(site.pid, other)
    again = site.add(6)
    assert again == other
    site.load(_K2, _S2, device=again)
    assert site.lost(backup) == [LostKey(again, "Device 6")]
    site.restore(backup)
    assert (site.held(other), site.serial(other)) == ((_K1,), _S1)


def test_the_same_device_added_again(site: Site) -> None:
    """The serial number tells that it is the one the backup has."""
    other = site.add(6)
    site.load(_K1, _S1, device=other, at=_EARLY)
    backup = site.backup()
    site.svc.remove_device(site.pid, other)
    site.add(7)
    again = site.add(6)
    assert again != other
    site.load(_K2, _S1, device=again)
    assert site.lost(backup) == []
    site.restore(backup)
    assert site.held(other) == (_K2, _K1)


def test_a_device_loaded_and_then_removed_since(site: Site) -> None:
    site.load(_K1, _S1, at=_EARLY)
    backup = site.backup()
    site.load(_K2, _S1)
    site.svc.remove_device(site.pid, site.dev)
    site.restore(backup)
    assert site.held() == (_K2, _K1)


def test_undo_brings_back_a_device_with_its_key(site: Site) -> None:
    site.load(_K1, _S1, at=_EARLY)
    site.svc.remove_device(site.pid, site.dev)
    backup = site.backup()
    assert site.svc.undo(site.pid)
    site.load(_K2, _S2)
    # Only an undo gives the restored project a device with them.
    lost = [LostKey(site.dev, "Device 5"), LostKey(site.dev, "Device 5", _S1)]
    assert site.lost(backup) == lost
    site.restore(backup)
    assert site.svc.undo(site.pid)
    assert (site.held(), site.serial()) == ((_K2,), _S2)


@pytest.mark.parametrize("again", [False, True])
def test_undo_brings_back_all_devices_of_a_line(site: Site, again: bool) -> None:
    """They are in one step, with parameters, group objects and more."""
    area = site.svc.topology(site.pid, 0).areas[0].id
    line = site.svc.create_line(site.pid, area, 7, "New", medium_type="MT-0")
    lines = site.svc.topology(site.pid, 0).areas[0].lines
    segment = next(ln.segments[0].id for ln in lines if ln.address == 7)
    loads = dict(zip((_S1, _S2, _S3), (_K1, _K2, _K3), strict=True))
    devices = {
        serial: site.add(n, segment=segment, com_objects=[("O-1_R-1", None)])
        for n, serial in enumerate(loads, 5)
    }
    for device in devices.values():
        site.svc.set_parameter(site.pid, device, "P-1_R-1", "1")
    site.svc.remove_line(site.pid, line)
    backup = site.backup()
    assert site.svc.undo(site.pid)
    for serial, device in devices.items():
        mac_address = f"00:00:00:00:00:0{device}"
        site.load(loads[serial], serial, device=device, mac_address=mac_address)
        site.svc.add_device_certificate(site.pid, _certificate(serial, loads[serial]))
    if again:
        site.svc.remove_line(site.pid, line)
    site.restore(backup)
    assert site.svc.undo(site.pid)
    for serial, device in devices.items():
        assert (site.held(device), site.serial(device)) == ((loads[serial],), serial)
        config = site.row(device).ip_config or {}
        assert config["MACAddress"] == f"00:00:00:00:00:0{device}"
        keys = site.svc.device_keys(site.pid, device)
        assert keys is not None and keys.fdsk == loads[serial]


def test_redo_adds_a_device_with_its_key(site: Site) -> None:
    site.load(_K1, _S1, at=_EARLY)
    while site.session().get(Device, site.dev) is not None:
        assert site.svc.undo(site.pid)
    backup = site.backup()
    while site.svc.redo(site.pid):
        pass
    site.load(_K2, _S1)
    site.restore(backup)
    while site.svc.redo(site.pid):
        pass
    # The undone step does not tell when it was loaded, so the key before is tried too.
    assert site.held() == (_K2, _K1)
    site.svc.set_device_commissioning(site.pid, site.dev, serial_number=_S1)
    assert site.held() == (_K2, _K1)


def test_all_steps_of_the_backup_keep_the_key(site: Site) -> None:
    site.svc.set_device_commissioning(site.pid, site.dev, serial_number=_S3)
    site.svc.set_secure_commissioning(site.pid, site.dev, True)
    site.load(_K1, _S1, at=_EARLY)
    backup = site.backup()
    site.load(_K2, _S2)
    site.restore(backup)
    for _ in range(2):
        while site.svc.undo(site.pid):
            pass
        while site.svc.redo(site.pid):
            pass
    site.svc.set_device_commissioning(site.pid, site.dev, serial_number=_S2)
    assert site.held() == (_K2,)


# --- device certificates -----------------------------------------------------


def _certificate(serial: str, key: bytes) -> str:
    import base64

    return Fdsk(base64.b64decode(serial), key).label


def _serial_number(serial: str) -> bytes:
    import base64

    return base64.b64decode(serial)


def _codes(site: Site) -> dict[str, bytes]:
    found = site.svc.device_certificates(site.pid)
    return {serial: fdsk.key for serial, fdsk in found.items()}


def test_the_certificate_of_a_device(site: Site) -> None:
    site.svc.add_device_certificate(site.pid, _certificate(_S1, _K1))
    backup = site.backup()
    site.svc.add_device_certificate(site.pid, _certificate(_S2, _K2))
    site.svc.add_device_certificate(site.pid, _certificate(_S3, _K3))
    site.load(_K3, _S2)
    site.svc.set_tool_key_unloaded(site.pid, site.dev)
    site.restore(backup)
    keys = site.svc.device_keys(site.pid, site.dev)
    assert keys is not None and keys.fdsk == _K2
    # Also the one no device has yet.
    assert set(site.svc.device_certificates(site.pid)) == {_S1, _S2, _S3}


def test_a_certificate_the_backup_has_stays_as_it_is(site: Site) -> None:
    site.svc.add_device_certificate(site.pid, _certificate(_S1, _K1))
    backup = site.backup()
    site.svc.add_device_certificate(site.pid, _certificate(_S1, _K2))
    site.svc.add_device_certificate(site.pid, _certificate(_S2, _K3))
    site.restore(backup)
    assert _codes(site) == {_S1: _K1, _S2: _K3}
    assert site.carried.lost_keys == ()


def test_certificates_scanned_since_are_kept_on_the_way_back(site: Site) -> None:
    """The labels are scanned first, the devices get their serial numbers later."""
    backup = site.backup()
    scanned = {_S1: _K1, _S2: _K2, _S3: _K3}
    for serial, key in scanned.items():
        site.svc.add_device_certificate(site.pid, _certificate(serial, key))
    kept = site.restore(backup)
    assert _codes(site) == scanned
    assert site.carried.lost_keys == ()
    site.svc.add_device_certificate(site.pid, _certificate(_S4, _K4))
    site.restore(kept)
    assert _codes(site) == {**scanned, _S4: _K4}


@pytest.mark.parametrize("assigned", [True, False], ids=["at a device", "at none"])
def test_undo_and_redo_keep_the_certificate(site: Site, assigned: bool) -> None:
    site.svc.add_device_certificate(site.pid, _certificate(_S2, _K2))
    site.svc.add_device_certificate(site.pid, _certificate(_S3, _K3))
    backup = site.backup()
    site.svc.add_device_certificate(site.pid, _certificate(_S1, _K1))
    if assigned:
        site.load(_K3, _S1)
    site.restore(backup)
    assert set(site.svc.device_certificates(site.pid)) == {_S1, _S2, _S3}
    assert site.svc.undo(site.pid)
    assert set(site.svc.device_certificates(site.pid)) == {_S1, _S2}
    assert site.svc.undo(site.pid)
    assert set(site.svc.device_certificates(site.pid)) == {_S1}
    while site.svc.redo(site.pid):
        pass
    assert set(site.svc.device_certificates(site.pid)) == {_S1, _S2, _S3}


def test_undone_steps_of_the_list_keep_the_certificate(site: Site) -> None:
    site.svc.add_device_certificate(site.pid, _certificate(_S2, _K2))
    site.svc.remove_device_certificate(site.pid, _serial_number(_S2))
    assert site.svc.undo(site.pid) and site.svc.undo(site.pid)
    backup = site.backup()
    site.svc.add_device_certificate(site.pid, _certificate(_S1, _K1))
    site.restore(backup)
    found = [set(site.svc.device_certificates(site.pid))]
    while site.svc.redo(site.pid):
        found.append(set(site.svc.device_certificates(site.pid)))
    assert found == [{_S1}, {_S1, _S2}, {_S1}]


# --- passwords ---------------------------------------------------------------


def _strings(path: Path) -> str:
    with closing(sqlite3.connect(path)) as db:
        return "\n".join(db.iterdump())


def test_a_backup_with_another_password(site: Site) -> None:
    import base64

    site.load(_K1, _S1, at=_EARLY)
    site.svc.add_device_certificate(site.pid, _certificate(_S1, _K1))
    backup = site.backup()
    site.svc.set_project_password(site.pid, _NEW_PASSWORD)
    site.password = _NEW_PASSWORD
    site.load(_K2, _S2)
    site.load(_K1, _S1, at=_LATER)
    site.cut_off(_K3)
    site.svc.add_device_certificate(site.pid, _certificate(_S2, _K2))
    site.restore(backup)
    assert site.svc.project_password(site.pid) == _PASSWORD
    assert (site.held(), site.serial()) == ((_K1, _K3), _S1)
    site.svc.set_device_commissioning(site.pid, site.dev, serial_number=_S2)
    assert site.held() == (_K2,)
    # Nothing is in the clear, nor left with a password that is not known any more.
    text = _strings(site.backup())
    for key in (_K1, _K2, _K3):
        assert base64.b64encode(key).decode() not in text
    site.svc.set_project_password(site.pid, "third")
    assert site.held() == (_K2,)


def test_a_backup_without_a_password(tmp_path: Path) -> None:
    site = Site(tmp_path, None)
    site.load(at=_EARLY)
    backup = site.backup()
    site.svc.set_project_password(site.pid, _PASSWORD)
    site.password = _PASSWORD
    assert site.lost(backup, None) == []
    # It needs none without a key.
    kept = site.restore(backup, None)
    assert not site.svc.is_password_protected(site.pid)
    site.restore(kept)
    site.load(_K1, _S1)
    site.restore(backup, None)
    assert site.carried.protected
    assert site.svc.project_password(site.pid) == _PASSWORD
    assert site.held() == (_K1,)


def test_a_backup_without_a_password_given_a_certificate(tmp_path: Path) -> None:
    site = Site(tmp_path, None)
    backup = site.backup()
    site.svc.set_project_password(site.pid, _PASSWORD)
    site.password = _PASSWORD
    site.svc.add_device_certificate(site.pid, _certificate(_S1, _K1))
    site.restore(backup, None)
    assert site.carried.protected
    assert site.svc.project_password(site.pid) == _PASSWORD
    assert _codes(site) == {_S1: _K1}
    assert _certificate(_S1, _K1) not in _strings(site.backup())


@pytest.mark.parametrize("number", ["read since", "forgotten since"])
def test_a_backup_with_the_same_key_in_the_clear(tmp_path: Path, number: str) -> None:
    """Only the serial number is new, but the key is stored again with it."""
    import base64

    site = Site(tmp_path, None)
    key = base64.b64encode(_K1).decode()
    site.load(serial=_S1, at=_EARLY)
    site.row().extra_subtrees = {"Security": f'<Security LoadedToolKey="{key}"/>'}
    site.session().commit()
    if number == "read since":
        site.svc.set_device_commissioning(site.pid, site.dev, serial_number="")
    backup = site.backup()
    site.svc.set_project_password(site.pid, _PASSWORD)
    site.password = _PASSWORD
    if number == "forgotten since":
        site.svc.set_device_commissioning(site.pid, site.dev, serial_number="")
    site.load(_K1, _S1 if number == "read since" else None)
    site.restore(backup, None)
    assert site.carried.protected
    assert site.held() == (_K1,)
    assert key not in _strings(site.backup())


def test_keys_in_the_clear(tmp_path: Path) -> None:
    """As in an imported project that was not given a password yet."""
    import base64

    site = Site(tmp_path, None)
    site.load(at=_EARLY)
    backup = site.backup()
    key = base64.b64encode(_K1).decode()
    site.load(serial=_S1)
    site.row().extra_subtrees = {"Security": f'<Security LoadedToolKey="{key}"/>'}
    site.session().commit()
    path = Path(shutil.copy(backup, tmp_path / "copy.xknx"))
    site.svc.carry_loaded_state(site.pid, path)
    svc = ProjectService()
    pid = svc.open(path)
    keys = svc.device_keys(pid, site.dev)
    svc.close(pid)
    assert keys is not None and keys.held == (_K1,)


def test_keys_another_editor_encrypted_again(site: Site) -> None:
    """They cannot be read with the password this one has: nothing is restored until the project
    is opened again."""
    backup = site.backup()
    site.load(_K1, _S1)
    other = ProjectService()
    pid = other.open(site.folder / "p.xknx", _PASSWORD)
    other.set_project_password(pid, _NEW_PASSWORD)
    other.close(pid)
    before = backup.read_bytes()
    with pytest.raises(ProjectWriteError):
        site.svc.keys_lost_by(site.pid, backup)
    with pytest.raises(ProjectWriteError):
        site.svc.carry_loaded_state(site.pid, backup)
    assert backup.read_bytes() == before
    site.svc.close(site.pid)
    site.pid = site.svc.open(site.folder / "p.xknx", _NEW_PASSWORD)
    site.password = _NEW_PASSWORD
    site.restore(backup)
    assert site.held() == (_K1,)


def test_the_keys_without_what_was_loaded(site: Site) -> None:
    """Of a damaged project: a part of it that only tells what was loaded cannot be read."""
    backup = site.backup()
    site.load(_K1, _S1)
    connection = site.session().connection()
    connection.exec_driver_sql("DROP TABLE IF EXISTS device_loads")
    connection.exec_driver_sql("CREATE TABLE device_loads (damaged)")
    connection.exec_driver_sql("INSERT INTO device_loads VALUES (1)")
    site.session().commit()
    with pytest.raises(OperationalError):
        site.svc.carry_loaded_state(site.pid, backup, _PASSWORD)
    assert site.lost(backup) == []
    path = Path(shutil.copy(backup, site.folder / "copy.xknx"))
    carried = site.svc.carry_keys_only(site.pid, path, _PASSWORD)
    assert carried == Carried({}, frozenset())
    site.svc.close(site.pid)
    site.pid = site.svc.open(path, _PASSWORD)
    assert (site.held(), site.serial()) == ((_K1,), _S1)


def test_the_open_project_is_only_read(site: Site) -> None:
    backup = site.backup()
    site.load(_K1, _S1)
    before = _strings(site.backup())
    site.lost(backup)
    path = Path(shutil.copy(backup, site.folder / "copy.xknx"))
    site.svc.carry_loaded_state(site.pid, path, _PASSWORD)
    assert _strings(site.backup()) == before


def test_what_is_told_has_no_key(site: Site) -> None:
    backup = site.backup()
    device = site.add(6)
    site.load(_K1, _S1, device=device)
    stored = site.row(device).extra_subtrees or {}
    assert "enc1:" in stored["Security"] and LOADED_KEYS not in stored
    told = repr(site.lost(backup))
    assert "enc1:" not in told and _K1.hex() not in told


def test_a_later_restore_sees_no_difference_in_the_keys(site: Site) -> None:
    """The note of the key is no content of the device that would need a download."""
    site.load(at=_EARLY)
    backup = site.backup()
    site.load(_K1, _S1)
    site.restore(backup)
    site.load(at=_LATER)
    site.restore(backup)
    assert site.carried.parts == {}


# --- another project, imported over the one of the backup --------------------


@pytest.fixture
def imported(tmp_path: Path) -> Iterator[Site]:
    """The project that was imported over the one of the backup. Its device has the same id."""
    folder = tmp_path / "imported"
    folder.mkdir()
    site = Site(folder, _NEW_PASSWORD)
    yield site
    for pid in site.svc.list():
        site.svc.close(pid)


def _as_imported(site: Site, source_id: str) -> None:
    """No step added the device, as after the import of a .knxproj."""
    site.row().source_id = source_id
    site.session().query(Event).delete()
    site.session().commit()
    path = site.backup()
    site.svc.close(site.pid)
    site.pid = site.svc.open(path, site.password)


# Another project, and another export of the same one, where the id has gone to another device.
@pytest.mark.parametrize("source_id", ["P-0C09-0_DI-1", "P-0C02-0_DI-2"])
@pytest.mark.parametrize("password", [_PASSWORD, None], ids=["password", "no password"])
@pytest.mark.parametrize("removed", [False, True])
def test_a_device_of_another_import_gives_nothing(
    tmp_path: Path, imported: Site, source_id: str, password: str | None, removed: bool
) -> None:
    site = Site(tmp_path, password)
    if password:
        site.load(_K1, _S1, at=_EARLY)
    else:
        site.load(serial=_S1, at=_EARLY)
    _as_imported(site, "P-0C02-0_DI-1")
    backup = site.backup()
    held = site.held()
    site.svc.close(site.pid)

    imported.load(_K2, _S2, mac_address="00:00:00:00:00:02")
    imported.svc.set_device_sequence_number(imported.pid, imported.dev, 200)
    imported.svc.add_device_certificate(imported.pid, _certificate(_S2, _K3))
    _as_imported(imported, source_id)
    assert imported.dev == site.dev
    if removed:
        imported.svc.remove_device(imported.pid, imported.dev)
    imported.restore(backup, password)

    assert (imported.held(), imported.serial()) == (held, _S1)
    assert imported.svc.device_sequence_number(imported.pid, imported.dev) is None
    assert "MACAddress" not in (imported.row().ip_config or {})
    # The restored project keeps its own password, or none, and the other key is told as lost.
    assert not imported.carried.protected
    assert imported.svc.is_password_protected(imported.pid) is bool(password)
    lost = imported.carried.lost_keys
    assert [key.device_id for key in lost] == [site.dev, None]
    assert lost[-1] == LostKey(None, "", _S2)
    assert _codes(imported) == {}


@pytest.mark.parametrize("password", [_PASSWORD, None], ids=["password", "no password"])
@pytest.mark.parametrize("known", [True, False], ids=["one known", "none known"])
def test_certificates_of_another_import(
    tmp_path: Path, imported: Site, password: str | None, known: bool
) -> None:
    """Only those of the devices of the backup are its own. The other house has no key at all."""
    site = Site(tmp_path, password)
    site.load(serial=_S1 if known else _S4, at=_EARLY)
    _as_imported(site, "P-0C02-0_DI-1")
    backup = site.backup()
    site.svc.close(site.pid)
    for serial, key in ((_S1, _K1), (_S2, _K2), (_S3, _K3)):
        imported.svc.add_device_certificate(imported.pid, _certificate(serial, key))
    _as_imported(imported, "P-0C09-0_DI-1")
    kept = imported.restore(backup, password)
    left_out = (_S2, _S3) if known else (_S1, _S2, _S3)
    assert imported.carried.lost_keys == tuple(
        LostKey(None, "", serial) for serial in left_out
    )
    assert _codes(imported) == ({_S1: _K1} if known else {})
    # The password of the other house comes only with a certificate that needs it.
    assert imported.carried.protected is (known and password is None)
    assert imported.svc.is_password_protected(imported.pid) is (
        known or password is not None
    )
    imported.restore(kept, _NEW_PASSWORD)
    assert _codes(imported) == {_S1: _K1, _S2: _K2, _S3: _K3}


def test_the_same_device_of_another_import(tmp_path: Path, imported: Site) -> None:
    """It has another id in the other project, but the same serial number."""
    site = Site(tmp_path)
    other = site.add(6)
    site.load(_K1, _S1, at=_EARLY)
    site.load(_K3, _S3, at=_EARLY, device=other)
    _as_imported(site, "P-0C02-0_DI-1")
    backup = site.backup()
    site.svc.close(site.pid)
    imported.load(_K2, _S3)
    _as_imported(imported, "P-0C09-0_DI-1")
    imported.restore(backup)
    assert (imported.held(), imported.serial()) == ((_K1,), _S1)
    assert (imported.held(other), imported.serial(other)) == ((_K2, _K3), _S3)
    assert imported.carried.lost_keys == ()


def test_a_newer_export_of_the_same_project(tmp_path: Path, imported: Site) -> None:
    """The id in the file tells that it is the same device, also without a serial number."""
    site = Site(tmp_path)
    site.load(at=_EARLY)
    _as_imported(site, "P-0C02-0_DI-1")
    backup = site.backup()
    site.svc.close(site.pid)
    imported.load(_K2, _S2)
    _as_imported(imported, "P-0C02-0_DI-1")
    imported.restore(backup)
    assert (imported.held(), imported.serial()) == ((_K2,), _S2)


# --- another export of the same project, imported over the one of the backup --


class _House:
    """The project that is exported. Its devices were made in the editor, so each export counts them
    anew. The device at an address holds the same in every project it is imported into."""

    # By the address of the device.
    HOLDS: ClassVar = {4: (_S4, _K4), 5: (_S1, _K1), 6: (_S2, _K2), 7: (_S3, _K3)}

    def __init__(self, folder: Path, lines: int = 1) -> None:
        folder.mkdir()
        self.site = Site(folder, None)
        self.first = self.site.segment
        if lines > 1:
            self.site.svc.remove_device(self.site.pid, self.site.dev)
            area = self.site.svc.topology(self.site.pid, 0).areas[0].id
            self.site.svc.create_line(
                self.site.pid, area, 9, "Last", medium_type="MT-0"
            )
            last = self.site.svc.topology(self.site.pid, 0).areas[0].lines[-1]
            self.site.segment = last.segments[0].id
            self.site.dev = self.site.add(5)
        self.devices = {5: self.site.dev, 6: self.site.add(6), 7: self.site.add(7)}

    def imported(self, name: str) -> Site:
        """The project as it is now, exported and imported."""
        folder = self.site.folder / name
        folder.mkdir()
        file = folder / "out.knxproj"
        export_knxproj(self.site.backup(), file, schema="23")
        path = folder / "p.xknx"
        import_knxproj(file, path, project_password=_PASSWORD)
        site = Site.__new__(Site)
        site.folder, site.password, site.svc = folder, _PASSWORD, ProjectService()
        site._numbers = itertools.count()  # type: ignore[attr-defined]
        site.pid = site.svc.open(path, _PASSWORD)
        site.carried = Carried({}, frozenset())
        return site

    @classmethod
    def load(cls, site: Site, at: str = _LATE) -> None:
        for address, device in _by_address(site).items():
            serial, key = cls.HOLDS[address]
            mac_address = f"00:00:00:00:00:0{address}"
            site.load(key, serial, device=device, at=at, mac_address=mac_address)
            site.svc.set_device_sequence_number(site.pid, device, address * 100)


def _by_address(site: Site) -> dict[int, int]:
    rows = site.session().query(Device)
    return {row.address: row.id for row in rows}


def _assert_own(site: Site, addresses: Collection[int]) -> None:
    """Every device has what is its own, and nothing of another one."""
    devices = _by_address(site)
    assert devices.keys() == set(addresses)
    for address, device in devices.items():
        serial, key = _House.HOLDS[address]
        assert (site.held(device), site.serial(device)) == ((key,), serial)
        config = site.row(device).ip_config or {}
        assert config["MACAddress"] == f"00:00:00:00:00:0{address}"
        number = site.svc.device_sequence_number(site.pid, device)
        assert number == address * 100


@pytest.fixture
def house(tmp_path: Path) -> _House:
    return _House(tmp_path / "house")


@pytest.mark.parametrize("gone", [5, 6, 7])
@pytest.mark.parametrize("removed", [False, True], ids=["there", "removed since"])
def test_an_export_after_a_device_was_deleted(
    house: _House, gone: int, removed: bool
) -> None:
    """The ones behind it have the ids of their neighbors then."""
    old = house.imported("old")
    house.load(old, _EARLY)
    backup = old.backup()
    house.site.svc.remove_device(house.site.pid, house.devices[gone])
    new = house.imported("new")
    house.load(new)
    if removed:
        for device in _by_address(new).values():
            new.svc.remove_device(new.pid, device)
    new.restore(backup)
    _assert_own(new, (5, 6, 7))
    assert new.carried.lost_keys == ()


def test_an_export_after_a_device_was_added(tmp_path: Path) -> None:
    house = _House(tmp_path / "house", lines=2)
    old = house.imported("old")
    house.load(old, _EARLY)
    backup = old.backup()
    house.site.add(4, house.first)
    new = house.imported("new")
    house.load(new)
    added = _by_address(new)[4]
    assert added == _by_address(old)[5]
    new.restore(backup)
    _assert_own(new, (5, 6, 7))
    # The backup does not have it.
    assert new.carried.lost_keys == (LostKey(added, "Device 4"),)


def test_a_loaded_part_of_another_device_does_not_count(house: _House) -> None:
    """At its place in the file is its neighbor, loaded with the same."""
    old = house.imported("old")
    house.load(old, _EARLY)
    backup = old.backup()
    house.site.svc.remove_device(house.site.pid, house.devices[5])
    new = house.imported("new")
    house.load(new)
    new.restore(backup)
    # As the open project knows no load of them under their ids.
    assert all(row.last_download is None for row in new.session().query(Device))
    _assert_own(new, (5, 6, 7))


@pytest.mark.parametrize("changed", [False, True], ids=["same file", "newer export"])
def test_a_replaced_device_of_an_export(house: _House, changed: bool) -> None:
    """Its serial number is no other device's, so it is the same place in the project."""
    old = house.imported("old")
    house.load(old, _EARLY)
    backup = old.backup()
    if changed:
        house.site.svc.set_device_name(house.site.pid, house.devices[7], "Other")
    new = house.imported("new")
    house.load(new)
    device = _by_address(new)[6]
    new.load(_K4, _S4, device=device, at=_LATER)
    new.restore(backup)
    assert (new.held(device), new.serial(device)) == ((_K4,), _S4)
    assert new.carried.lost_keys == ()
    # The key of the one before is still there.
    new.svc.set_device_commissioning(new.pid, device, serial_number=_S2)
    assert new.held(device) == (_K2,)


def test_two_devices_exchanged_in_the_project_of_the_backup(house: _House) -> None:
    """Without an import an id is always the same device, also with the number of another one."""
    site = house.imported("old")
    house.load(site, _EARLY)
    backup = site.backup()
    devices = _by_address(site)
    one, two = devices[5], devices[6]
    site.load(_K2, _S2, device=one)
    site.load(_K1, _S1, device=two)
    site.restore(backup)
    assert (site.held(one)[0], site.serial(one)) == (_K2, _S2)
    assert (site.held(two)[0], site.serial(two)) == (_K1, _S1)
    assert site.carried.lost_keys == ()


def test_the_key_of_a_device_removed_in_the_imported_project(house: _House) -> None:
    """The backup is of the project the export was made from, whose device has no serial number."""
    backup = house.site.backup()
    new = house.imported("new")
    device = _by_address(new)[6]
    new.load(_K2, _S2, device=device)
    new.svc.remove_device(new.pid, device)
    lost = [LostKey(device, "Device 6")]
    assert new.lost(backup, None) == lost
    kept = new.restore(backup, None)
    assert list(new.carried.lost_keys) == lost
    # The state before still has it, and going back to it loses nothing.
    assert new.lost(kept) == []


def test_a_removed_device_is_found_by_its_serial_number(house: _House) -> None:
    house.site.load(serial=_S2, device=house.devices[6], at=_EARLY)
    backup = house.site.backup()
    new = house.imported("new")
    device = _by_address(new)[6]
    new.load(_K2, _S2, device=device)
    new.svc.remove_device(new.pid, device)
    assert new.lost(backup, None) == []
    new.restore(backup, None)
    assert new.carried.protected
    assert new.held(house.devices[6]) == (_K2,)


def test_a_removed_device_whose_id_another_one_has(house: _House) -> None:
    backup = house.site.backup()
    new = house.imported("new")
    device = _by_address(new)[7]
    new.load(_K3, _S3, device=device)
    new.svc.remove_device(new.pid, device)
    segment = new.svc.topology(new.pid, 0).areas[0].lines[0].segments[0].id
    new.segment = segment
    assert new.add(8) == device
    # Its serial number tells that it is not the one that has the id now.
    assert new.lost(backup, None) == [LostKey(device, "Device 7", _S3, True)]


def test_a_device_added_and_removed_since_is_not_asked_about(site: Site) -> None:
    """Without an import, as before: the state with it is one of the project itself."""
    backup = site.backup()
    device = site.add(6)
    site.load(_K2, _S2, device=device)
    site.svc.remove_device(site.pid, device)
    assert site.lost(backup) == []


@pytest.mark.parametrize("puid", [7, 8])
def test_the_puid_tells_that_an_id_means_another_device(
    tmp_path: Path, imported: Site, puid: int
) -> None:
    """Neither serial number is that of any other device."""
    site = Site(tmp_path)
    site.load(_K1, _S1, at=_EARLY)
    site.row().puid = 7
    _as_imported(site, "P-0C02-0_DI-1")
    backup = site.backup()
    site.svc.close(site.pid)
    imported.load(_K2, _S2)
    imported.row().puid = puid
    _as_imported(imported, "P-0C02-0_DI-1")
    imported.restore(backup)
    if puid == 7:
        # Replaced, as far as the two tell.
        assert (imported.held(), imported.serial()) == ((_K2,), _S2)
        assert imported.carried.lost_keys == ()
    else:
        assert (imported.held(), imported.serial()) == ((_K1,), _S1)
        assert imported.carried.lost_keys == (LostKey(imported.dev, "Device 5"),)


@pytest.mark.parametrize("serial", [_S1, _S2])
def test_a_project_of_a_version_that_did_not_keep_the_id_in_the_file(
    tmp_path: Path, imported: Site, serial: str
) -> None:
    """The serial number tells that it is the same device, so its parts stay loaded."""
    site = Site(tmp_path)
    site.load(_K1, _S1, at=_EARLY)
    _as_imported(site, "")
    backup = site.backup()
    site.svc.close(site.pid)
    imported.load(_K1, serial)
    _as_imported(imported, "P-0C02-0_DI-1")
    imported.restore(backup)
    assert imported.row().application_program_loaded is (serial == _S1)


@pytest.mark.parametrize("named", [True, False], ids=["names", "no names"])
def test_a_new_device_with_the_id_of_a_deleted_one(house: _House, named: bool) -> None:
    """Its serial number is no other device's, so only the name and the address tell."""
    source = house.site
    if not named:
        for device in house.devices.values():
            source.svc.set_device_name(source.pid, device, "")
    old = house.imported("old")
    house.load(old, _EARLY)
    backup = old.backup()
    source.svc.remove_device(source.pid, house.devices[7])
    added = source.add(4)
    if not named:
        source.svc.set_device_name(source.pid, added, "")
    new = house.imported("new")
    house.load(new)
    device = _by_address(new)[4]
    assert device == _by_address(old)[7]
    assert new.row(device).source_id == old.row(device).source_id
    new.restore(backup)
    _assert_own(new, (5, 6, 7))
    assert new.carried.lost_keys == (LostKey(device, "Device 4" if named else ""),)


def test_a_name_given_twice_does_not_tell_a_device(house: _House) -> None:
    source = house.site
    for device in house.devices.values():
        source.svc.set_device_name(source.pid, device, "Actuator")
    old = house.imported("old")
    house.load(old, _EARLY)
    backup = old.backup()
    source.svc.remove_device(source.pid, house.devices[7])
    source.svc.set_device_name(source.pid, source.add(4), "Actuator")
    new = house.imported("new")
    house.load(new)
    device = _by_address(new)[4]
    assert device == _by_address(old)[7]
    new.restore(backup)
    _assert_own(new, (5, 6, 7))
    assert new.carried.lost_keys == (LostKey(device, "Actuator"),)


@pytest.mark.parametrize("change", ["address", "name"])
def test_a_replaced_device_with_another_name_or_address(
    house: _House, change: str
) -> None:
    """One of the two is enough while its serial number is no other device's."""
    old = house.imported("old")
    house.load(old, _EARLY)
    backup = old.backup()
    source = house.site
    if change == "name":
        source.svc.set_device_name(source.pid, house.devices[7], "Other")
    else:
        source.svc.move_device(source.pid, house.devices[7], source.segment, 4)
    new = house.imported("new")
    device = _by_address(new)[7 if change == "name" else 4]
    assert device == _by_address(old)[7]
    new.load(_K4, _S4, device=device)
    new.restore(backup)
    assert (new.held(device), new.serial(device)) == ((_K4,), _S4)
    assert new.carried.lost_keys == ()


def test_the_address_a_device_was_moved_away_from_does_not_tell(house: _House) -> None:
    """A new device has the address the one with its id was loaded with, and moved away from."""
    source = house.site
    old = house.imported("old")
    house.load(old, _EARLY)
    moved = _by_address(old)[7]
    segment = old.svc.topology(old.pid, 0).areas[0].lines[0].segments[0].id
    old.svc.move_device(old.pid, moved, segment, 9)
    backup = old.backup()
    source.svc.remove_device(source.pid, house.devices[7])
    added = source.add(7)
    source.svc.set_device_name(source.pid, added, "New")
    new = house.imported("new")
    device = _by_address(new)[7]
    assert device == moved
    assert new.row(device).source_id == old.row(moved).source_id
    new.load(_K4, _S4, device=device)
    new.restore(backup)
    assert (new.held(moved), new.serial(moved)) == ((_K3,), _S3)
    assert new.carried.lost_keys == (LostKey(device, "New"),)


def test_two_devices_exchanged_after_a_newer_export(house: _House) -> None:
    """On the wall: name and address tell the place in the project, whatever hangs there."""
    old = house.imported("old")
    house.load(old, _EARLY)
    backup = old.backup()
    house.site.svc.set_device_name(house.site.pid, house.devices[7], "Other")
    new = house.imported("new")
    devices = _by_address(new)
    one, two = devices[5], devices[6]
    new.load(_K2, _S2, device=one)
    new.load(_K1, _S1, device=two)
    new.restore(backup)
    assert (new.held(one)[0], new.serial(one)) == (_K2, _S2)
    assert (new.held(two)[0], new.serial(two)) == (_K1, _S1)
    assert new.carried.lost_keys == ()
