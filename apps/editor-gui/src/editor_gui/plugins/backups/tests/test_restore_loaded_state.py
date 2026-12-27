"""A restored project knows what the devices hold: what was loaded into or unloaded from them since
the backup was made shows as pending, and what is still the same stays loaded."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import shutil
import sys
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from editor_gui.plugins.logger import LogService
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.backups.service import BackupService
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.backups.store import (
    KIND_RESTORE,
    Backup,
    list_backups,
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.health.service import HealthService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests import (
    filter_table_unloaded_devices_support as two,
)
from xknxeditor.app.plugins.project.tests.device_resolution_support import _APP_ID
from xknxeditor.download.scope import DownloadScope

# The debounce time of the first channel: no group object depends on it.
_TIME = f"{_APP_ID}_MD-1_M-100_MI-1_UP-35_R-137"

_ADDRESS, _APPLICATION, _PARAMETERS, _GROUPS, _MEDIUM = _ALL = (
    "individual_address",
    "application_program",
    "parameters",
    "group_communication",
    "medium_config",
)
_ALL_BUT_ADDRESS = (_APPLICATION, _PARAMETERS, _GROUPS, _MEDIUM)

Pending = dict[int, tuple[str, ...]]


@dataclass
class House:
    """The coupler 1.1.0 with the device ``inside`` (1.1.5) behind it, and ``outside`` (1.2.7) on
    the other line. All are loaded. The coupler routes 1/0/1, which both devices have."""

    project: ProjectService
    catalog: CatalogService
    backups: BackupService
    root: Path
    path: Path
    coupler: int
    inside: int
    outside: int
    now: list[datetime]
    segments: dict[int, int] = field(default_factory=dict[int, int])

    def device(self, node_id: int) -> Device:
        device = self.project.find_device_by_node_id(node_id)
        assert device is not None
        return device

    def load(self, node_id: int, scope: str = "full") -> None:
        """What the editor records after a successful download."""
        communication = self.project.group_communication_for(self.device(node_id))
        assert communication is not None
        self.project.record_download(
            node_id, scope, filter_table=communication.filter_table
        )

    def set_time(self, node_id: int, value: str) -> None:
        self.project.set_param(self.device(node_id), _TIME, value)
        assert self.time(node_id) == value

    def time(self, node_id: int) -> str | None:
        return self.device(node_id).get_param_value(_TIME)

    def link(self, address: str, *node_ids: int) -> None:
        """Link the first group object of the devices to ``address``, made when it is new."""
        known = {ga.address: ga.id for ga in self.project.group_addresses}
        ga = known.get(address) or self.project.create_group_address(address, "New")
        assert ga is not None
        for node_id in node_ids:
            objects = self.device(node_id).com_objects
            object_id = next(co.db_id for co in objects if co.db_id is not None)
            assert self.project.link_com_object_to_ga(object_id, ga) is not None

    def add(self, beside: int, address: int) -> int:
        """Add a device of the same product on the segment ``beside`` was on."""
        products = self.catalog.get_products()
        product = next(p for p in products if p.application_id == _APP_ID)
        node_id = self.project.add_device(
            product.product_ref_id,
            product.hardware2program_ref_id,
            f"Added {address}",
            self.catalog.get_application(_APP_ID),
            segment_id=self.segments[beside],
            address=address,
        )
        assert node_id is not None
        return node_id

    def move(self, node_id: int, old: str, new: str) -> None:
        assert self.project.set_device_individual_address(node_id, old, new)

    def backup(self) -> Backup:
        self.now[0] += timedelta(minutes=5)
        backup = self.backups.create().future.result(timeout=30)
        assert backup is not None
        return backup

    def restore(self, backup: Backup, password: str | None = None) -> tuple[int, ...]:
        self.now[0] += timedelta(minutes=5)
        return self.backups.restore(backup, password)

    def before_restore(self) -> Backup:
        """The backup the last restore made of the project before it."""
        self.backups.wait_idle(30)
        made = list_backups(self.root, self.project.ensure_guid())
        return next(b for b in made if b.info.kind == KIND_RESTORE)

    def scope(self, node_id: int) -> DownloadScope:
        """What the command "Partial" loads into the device."""
        return self.project.download_parts(node_id, DownloadScope.PARTIAL).scope

    def shows(self, expected: Pending) -> None:
        """The tree and Health show exactly ``expected`` as pending."""
        assert self.project.pending_downloads() == expected
        findings = [
            f.device_node_id
            for f in HealthService(self.project).findings()
            if f.category == "download-pending"
        ]
        assert sorted(f for f in findings if f is not None) == sorted(expected)

    def still_shows(self, expected: Pending) -> None:
        """Every part of ``expected`` is pending for the devices the project has now."""
        pending = self.project.pending_downloads()
        there = {device.node_id for device in self.project.devices}
        for node_id in expected.keys() & there:
            assert set(expected[node_id]) <= set(pending.get(node_id, ()))


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> two._TwoLines:
    """The project and its catalog, made once: every test works on a copy."""
    return two._two_lines(tmp_path_factory.mktemp("template"))


@pytest.fixture
def house(
    template: two._TwoLines, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[House]:
    two._with_filter_table(monkeypatch)
    path, products = tmp_path / "house.xknx", tmp_path / "c.xknxcatalog"
    shutil.copyfile(template.path, path)
    shutil.copyfile(template.path.with_name(products.name), products)
    catalog = CatalogService(products)
    two._as_coupler(catalog)
    log = LogService()
    project = ProjectService(catalog)
    project.set_logger(Logger(log, "project"))
    now = [datetime(2026, 10, 27, 12, 0, tzinfo=UTC)]
    backups = BackupService(
        project, catalog.io_lock, Logger(log, "backups"), now=lambda: now[0]
    )
    root = tmp_path / "backups"
    backups.set_settings(BackupSettings(folder=str(root)))
    project.open(path)
    house = House(
        project,
        catalog,
        backups,
        root,
        path,
        template.coupler,
        template.inside,
        template.outside,
        now,
    )
    house.segments = dict(project.device_segments())
    house.shows({})
    yield house
    if project.is_open:
        project.close()
    backups.wait_idle(30)
    catalog._service.close()


def _same(returned: tuple[int, ...], expected: Collection[int]) -> None:
    """``restore`` returned these devices, each once."""
    assert isinstance(returned, tuple)
    assert sorted(returned) == sorted(expected)


# --- something else was loaded -------------------------------------------------------------


def test_a_new_group_address_that_was_loaded(house: House) -> None:
    backup = house.backup()
    house.link("1/0/9", house.inside, house.outside)
    nodes = (house.inside, house.outside, house.coupler)
    for node_id in nodes:
        house.load(node_id)
    house.shows({})

    returned = house.restore(backup)

    house.shows(dict.fromkeys(nodes, (_GROUPS,)))
    assert {house.scope(n) for n in nodes} == {DownloadScope.GROUP_COMMUNICATION}
    _same(returned, nodes)


def test_only_the_linked_device_and_the_coupler_are_pending(house: House) -> None:
    """1/0/2 was linked on line 1.1 already, so only the other side changed."""
    backup = house.backup()
    house.link("1/0/2", house.outside)
    house.load(house.outside, "grp")
    house.load(house.coupler, "grp")

    returned = house.restore(backup)

    house.shows({house.outside: (_GROUPS,), house.coupler: (_GROUPS,)})
    _same(returned, (house.outside, house.coupler))


def test_a_coupler_that_was_not_loaded_holds_the_table_of_the_backup(
    house: House,
) -> None:
    backup = house.backup()
    house.link("1/0/2", house.outside)
    house.load(house.outside)
    house.shows({house.coupler: (_GROUPS,)})

    returned = house.restore(backup)

    house.shows({house.outside: (_GROUPS,)})
    _same(returned, (house.outside,))


@pytest.mark.parametrize("scope", ["par", "ap1", "full"])
def test_another_parameter_was_loaded(house: House, scope: str) -> None:
    """The address and all other parts are the same, also after a complete download."""
    backup = house.backup()
    house.set_time(house.inside, "50")
    house.load(house.inside, scope)

    returned = house.restore(backup)

    assert house.time(house.inside) == "10"
    house.shows({house.inside: (_PARAMETERS,)})
    assert house.scope(house.inside) is DownloadScope.PARAMETERS
    info = house.project.get_device_info(house.inside)
    assert info is not None and info.individual_address_loaded
    _same(returned, (house.inside,))


@pytest.mark.parametrize(
    ("scope", "parts"),
    # A new address needs the group communication too, which "ia" does not load.
    [("ia", (_ADDRESS, _GROUPS)), ("full", (_ADDRESS,))],
)
def test_another_address_was_loaded(
    house: House, scope: str, parts: tuple[str, ...]
) -> None:
    backup = house.backup()
    house.move(house.inside, "1.1.5", "1.1.9")
    house.load(house.inside, scope)

    returned = house.restore(backup)

    assert house.device(house.inside).individual_address == "1.1.5"
    house.shows({house.inside: parts})
    assert house.scope(house.inside) is DownloadScope.FULL
    _same(returned, (house.inside,))


@pytest.mark.parametrize(
    ("scope", "parts", "partial"),
    [
        ("unload", (_APPLICATION, _PARAMETERS, _GROUPS), DownloadScope.APPLICATION),
        ("unload_all", _ALL, DownloadScope.FULL),
    ],
)
def test_unloaded_since(
    house: House, scope: str, parts: tuple[str, ...], partial: DownloadScope
) -> None:
    backup = house.backup()
    house.project.record_download(house.inside, scope)

    returned = house.restore(backup)

    house.shows({house.inside: parts})
    assert house.scope(house.inside) is partial
    _same(returned, (house.inside,))


@pytest.mark.parametrize(
    ("scope", "parts"),
    [
        ("full", _ALL_BUT_ADDRESS),
        ("par", (_APPLICATION, _PARAMETERS)),
        ("grp", (_APPLICATION, _GROUPS)),
    ],
)
def test_a_download_was_cut_off(
    house: House, scope: str, parts: tuple[str, ...]
) -> None:
    backup = house.backup()
    house.project.record_interrupted_download(house.inside, scope)

    returned = house.restore(backup)

    house.shows({house.inside: parts})
    assert house.scope(house.inside) is DownloadScope.APPLICATION
    _same(returned, (house.inside,))


# --- nothing else was loaded ---------------------------------------------------------------


def test_only_edited(house: House) -> None:
    backup = house.backup()
    house.link("1/0/9", house.inside, house.outside)
    house.set_time(house.inside, "50")
    house.move(house.outside, "1.2.7", "1.2.9")
    assert len(house.project.pending_downloads()) == 3

    returned = house.restore(backup)

    house.shows({})
    _same(returned, ())


def test_loaded_again_without_a_change(house: House) -> None:
    backup = house.backup()
    for node_id in (house.coupler, house.inside, house.outside):
        house.load(node_id)
    returned = house.restore(backup)
    house.shows({})
    _same(returned, ())


def test_loaded_with_something_else_and_then_as_before(house: House) -> None:
    house.set_time(house.inside, "20")
    house.load(house.inside)
    backup = house.backup()
    for value in ("50", "20"):
        house.set_time(house.inside, value)
        house.load(house.inside)
    returned = house.restore(backup)
    house.shows({})
    _same(returned, ())


def test_an_edit_that_waited_for_its_download_still_waits(house: House) -> None:
    """The backup has the parameters as not loaded: a download since does not change that."""
    house.set_time(house.inside, "50")
    backup = house.backup()
    house.load(house.inside)
    returned = house.restore(backup)
    house.shows({house.inside: (_PARAMETERS,)})
    # Nothing the user did not know when making the backup.
    _same(returned, ())


# --- restored more than once ---------------------------------------------------------------


def _load_much(house: House) -> Pending:
    """Load something else into each device. Returns what the state before then lacks."""
    house.link("1/0/9", house.inside, house.outside)
    house.set_time(house.inside, "50")
    for node_id in (house.inside, house.outside, house.coupler):
        house.load(node_id)
    house.shows({})
    return {
        house.inside: (_PARAMETERS, _GROUPS),
        house.outside: (_GROUPS,),
        house.coupler: (_GROUPS,),
    }


@pytest.mark.parametrize("added", [False, True], ids=["", "with a device added since"])
def test_back_to_the_state_before_the_restore(house: House, added: bool) -> None:
    backup = house.backup()
    pending = _load_much(house)
    new = house.add(house.inside, 6) if added else None
    if new is not None:
        house.link("1/0/2", new)
        house.load(new)
    house.shows({})

    returned = house.restore(backup)
    house.shows(pending)
    _same(returned, pending)
    returned = house.restore(house.before_restore())

    assert house.time(house.inside) == "50"
    house.shows({})
    _same(returned, ())
    if new is not None:
        assert house.device(new).individual_address == "1.1.6"
        info = house.project.get_device_info(new)
        assert info is not None and info.individual_address_loaded


def test_back_after_another_device_took_the_place(house: House) -> None:
    """The one added after the restore can have the id of the one added before, and it is loaded
    with something else at the same address."""
    backup = house.backup()
    first = house.add(house.inside, 6)
    house.load(first)
    house.restore(backup)
    before = house.before_restore()
    second = house.add(house.inside, 6)
    house.set_time(second, "50")
    house.load(second)

    returned = house.restore(before)

    assert house.time(first) == "10"
    parts = house.project.pending_downloads().get(first, ())
    assert _PARAMETERS in parts
    assert _ADDRESS not in parts
    house.shows({first: parts})
    _same(returned, (first,))


def test_the_same_backup_again_stays_pending(house: House) -> None:
    backup = house.backup()
    pending = _load_much(house)
    house.restore(backup)
    house.restore(backup)
    house.shows(pending)


def test_restored_and_loaded_again(house: House) -> None:
    backup = house.backup()
    pending = _load_much(house)
    house.restore(backup)
    before = house.before_restore()
    for node_id in pending:
        house.load(node_id, "par,grp")
    house.shows({})

    # The devices hold the state of the first backup now, not the later one.
    returned = house.restore(before)
    house.shows(pending)
    _same(returned, pending)
    # Back once more: the devices still hold the state of the first backup, but the project in
    # between had these parts as not loaded, which is all it knows. The coupler's table is known.
    del pending[house.coupler]
    returned = house.restore(backup)
    house.shows(pending)
    _same(returned, pending)


def test_the_backup_that_was_loaded_after_its_restore(house: House) -> None:
    backup = house.backup()
    pending = _load_much(house)
    house.restore(backup)
    for node_id in pending:
        house.load(node_id, "par,grp")
    returned = house.restore(backup)
    house.shows({})
    _same(returned, ())


# --- undo and redo after a restore ---------------------------------------------------------


def _undo_and_redo_all(house: House, pending: Pending) -> None:
    """Undo every step of the restored project and redo it: no step marks a part as loaded that
    ``pending`` has as not loaded."""
    steps = 0
    while house.project.can_undo():
        assert house.project.undo()
        steps += 1
        house.still_shows(pending)
    assert steps > 0
    while house.project.can_redo():
        assert house.project.redo()
        house.still_shows(pending)
    assert set(house.project.pending_downloads()) >= set(pending)


def test_undo_and_redo_clear_nothing_pending(house: House) -> None:
    house.set_time(house.inside, "20")
    house.load(house.inside)
    house.link("1/0/8", house.inside, house.outside)
    for node_id in (house.inside, house.outside, house.coupler):
        house.load(node_id)
    backup = house.backup()
    pending = _load_much(house)
    house.restore(backup)
    house.shows(pending)
    _undo_and_redo_all(house, pending)


def test_undo_and_redo_after_an_unload(house: House) -> None:
    house.set_time(house.inside, "20")
    house.load(house.inside)
    backup = house.backup()
    house.project.record_download(house.inside, "unload_all")
    house.restore(backup)
    house.shows({house.inside: _ALL})
    _undo_and_redo_all(house, {house.inside: _ALL})


def test_redo_of_a_step_undone_before_the_backup(house: House) -> None:
    house.set_time(house.inside, "20")
    house.load(house.inside)
    house.set_time(house.inside, "30")
    assert house.project.undo()
    backup = house.backup()
    assert house.project.redo()
    house.load(house.inside)
    house.restore(backup)
    pending: Pending = {house.inside: (_PARAMETERS,)}
    house.shows(pending)
    assert house.project.redo()
    assert house.time(house.inside) == "30"
    house.still_shows(pending)


@pytest.mark.parametrize("loaded", [False, True])
def test_undo_brings_back_a_device_removed_before_the_backup(
    house: House, loaded: bool
) -> None:
    house.project.remove_device(house.inside)
    backup = house.backup()
    assert house.project.undo()
    house.shows({})
    if loaded:
        house.set_time(house.inside, "50")
        house.load(house.inside)
    house.restore(backup)
    assert house.project.find_device_by_node_id(house.inside) is None

    assert house.project.undo()

    assert house.time(house.inside) == "10"
    # What was loaded since is not known for a device the backup does not have.
    house.shows({house.inside: _ALL} if loaded else {})


def test_redo_adds_a_device_that_was_loaded_with_something_else(house: House) -> None:
    new = house.add(house.inside, 6)
    house.load(new)
    while house.project.find_device_by_node_id(new) is not None:
        assert house.project.undo()
    backup = house.backup()
    while house.project.can_redo():
        assert house.project.redo()
    house.shows({})
    house.set_time(new, "50")
    house.load(new)
    house.restore(backup)
    while house.project.can_redo():
        assert house.project.redo()
    assert house.time(new) == "10"
    assert _PARAMETERS in house.project.pending_downloads().get(new, ())


# --- devices deleted since -----------------------------------------------------------------


def test_a_deleted_device_comes_back_loaded(house: House) -> None:
    backup = house.backup()
    house.project.remove_device(house.inside)
    returned = house.restore(backup)
    house.shows({})
    _same(returned, ())


def test_a_device_loaded_with_something_else_and_then_deleted(house: House) -> None:
    """What it was loaded with is no longer known in full, so it needs everything."""
    backup = house.backup()
    house.set_time(house.inside, "50")
    house.load(house.inside)
    house.project.remove_device(house.inside)
    returned = house.restore(backup)
    house.shows({house.inside: _ALL})
    _same(returned, (house.inside,))


@pytest.mark.parametrize("side", ["inside", "outside"])
@pytest.mark.parametrize("same_address", [True, False])
def test_another_device_was_loaded_after_the_deletion(
    house: House, side: str, same_address: bool
) -> None:
    """At the same address, the device that answers there now holds the other one's data. The
    device deleted last gives its id to the new one."""
    node_id: int = getattr(house, side)
    own = 5 if side == "inside" else 7
    backup = house.backup()
    house.project.remove_device(node_id)
    house.load(house.add(node_id, own if same_address else 9))

    returned = house.restore(backup)

    expected: Pending = {node_id: _ALL_BUT_ADDRESS} if same_address else {}
    house.shows(expected)
    _same(returned, expected)


# --- the project file ----------------------------------------------------------------------


def test_opened_again_after_the_restore(house: House) -> None:
    backup = house.backup()
    pending = _load_much(house)
    house.restore(backup)
    house.shows(pending)
    for _ in range(2):
        house.project.close()
        house.project.open(house.path)
        house.shows(pending)
    _undo_and_redo_all(house, pending)


@pytest.mark.parametrize("loaded", [False, True])
def test_the_password_was_changed_since(house: House, loaded: bool) -> None:
    house.project.set_project_password("old")
    backup = house.backup()
    if loaded:
        house.set_time(house.inside, "50")
        house.load(house.inside)
    house.project.set_project_password("new")

    returned = house.restore(backup, "old")

    assert house.project.project_password == "old"
    expected: Pending = {house.inside: (_PARAMETERS,)} if loaded else {}
    house.shows(expected)
    _same(returned, expected)


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows keeps an open file in its place"
)
@pytest.mark.parametrize("replaced", [False, True], ids=["moved", "replaced"])
def test_the_file_was_moved_away_while_open(house: House, replaced: bool) -> None:
    """What the open project knows counts, not the file that is at its path now."""
    older = house.path.with_name("older.xknx")
    shutil.copyfile(house.path, older)
    backup = house.backup()
    house.set_time(house.inside, "50")
    house.load(house.inside)
    house.path.rename(house.path.with_name("elsewhere.xknx"))
    if replaced:
        older.rename(house.path)
    assert not house.project.file_in_place

    returned = house.restore(backup)

    assert house.project.path == house.path
    house.shows({house.inside: (_PARAMETERS,)})
    _same(returned, (house.inside,))
