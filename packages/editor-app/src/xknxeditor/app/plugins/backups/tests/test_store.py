"""Backup files: written whole or not at all, read back, found by project, checked, pinned,
deleted and expired."""

from __future__ import annotations

import shutil
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from xknxeditor.app.plugins.backups.store import (
    FORMAT,
    INFO_NAME,
    KIND_CLOSE,
    KIND_INTERVAL,
    KIND_MANUAL,
    Backup,
    BackupError,
    BackupInfo,
    backups_of_file,
    check_backup,
    check_project_file,
    check_writable,
    delete_backup,
    expired,
    extract_project,
    list_backups,
    move_aside,
    of_file,
    project_folder,
    put_back,
    read_backup,
    safe_name,
    same_path,
    set_pinned,
    short_names,
    snapshot,
    write_backup,
)
from xknxeditor.app.plugins.project.tests._damage import undecodable_schema
from xknxeditor.proj import ProjectService

_NOW = datetime(2026, 10, 27, 12, 0, tzinfo=UTC)


def _project(path: Path, name: str = "Home") -> str:
    """A new project file at ``path``; returns its GUID."""
    svc = ProjectService()
    pid = svc.create(path, name=name)
    guid = svc.project(pid).guid
    svc.close(pid)
    return guid


def _info(guid: str, created: datetime = _NOW, **kwargs: str) -> BackupInfo:
    values: dict[str, str] = {"kind": KIND_MANUAL, "project_name": "Home"}
    values.update(kwargs)
    return BackupInfo(project_guid=guid, created=created, **values)


def test_a_backup_holds_the_project_and_its_info(tmp_path: Path) -> None:
    source = tmp_path / "home.xknx"
    guid = _project(source)
    info = _info(guid, comment="Before the new floor", source=str(source))
    backup = write_backup(source, tmp_path / "backups", info)

    assert backup.path.parent == tmp_path / "backups"
    assert backup.path.suffix == ".zip"
    assert not list(backup.path.parent.glob("*.tmp"))
    with zipfile.ZipFile(backup.path) as z:
        assert z.namelist() == ["Home.xknx", INFO_NAME]
    read = read_backup(backup.path)
    assert read is not None
    assert read.info == info
    assert not read.pinned

    restored = tmp_path / "restored.xknx"
    extract_project(backup.path, restored)
    assert restored.read_bytes() == source.read_bytes()
    assert check_backup(backup.path) is None


def test_a_folder_is_checked_by_writing_to_it(tmp_path: Path) -> None:
    folder = tmp_path / "drive" / "backups"
    check_writable(folder)
    check_writable(folder)
    assert list(folder.iterdir()) == []

    in_the_way = tmp_path / "file"
    in_the_way.write_text("not a folder")
    for unreachable in (in_the_way, in_the_way / "backups"):
        with pytest.raises(BackupError):
            check_writable(unreachable)
    assert in_the_way.read_text() == "not a folder"


def test_two_backups_in_the_same_second_get_their_own_file(tmp_path: Path) -> None:
    source = tmp_path / "home.xknx"
    guid = _project(source)
    first = write_backup(source, tmp_path, _info(guid))
    second = write_backup(source, tmp_path, _info(guid))
    assert first.path != second.path
    assert second.path.stem.endswith("(2)")


def test_info_of_a_later_format_or_without_a_project_is_skipped() -> None:
    info = _info("g-1")
    assert BackupInfo.from_json(info.to_json()) == info
    later = info.to_json().replace(f'"format": {FORMAT}', f'"format": {FORMAT + 1}')
    assert BackupInfo.from_json(later) is None
    assert BackupInfo.from_json(_info("").to_json()) is None
    assert BackupInfo.from_json("not json") is None
    assert BackupInfo.from_json("[1, 2]") is None
    assert BackupInfo.from_json(info.to_json().replace("manual", "unknown")) is None


def test_info_without_a_time_zone_is_utc() -> None:
    text = _info("g-1").to_json().replace("+00:00", "")
    info = BackupInfo.from_json(text)
    assert info is not None
    assert info.created == _NOW


def test_backups_are_listed_by_project_the_newest_first(tmp_path: Path) -> None:
    source = tmp_path / "home.xknx"
    guid = _project(source)
    other = _project(tmp_path / "other.xknx", "Other")
    root = tmp_path / "root"
    older = write_backup(
        source,
        project_folder(root, guid, "Home"),
        _info(guid, _NOW - timedelta(days=1)),
    )
    newer = write_backup(source, project_folder(root, guid, "Home"), _info(guid))
    write_backup(source, project_folder(root, other, "Other"), _info(other))
    (project_folder(root, guid, "Home") / "notes.zip").write_bytes(b"not a zip")

    assert [b.path for b in list_backups(root, guid)] == [newer.path, older.path]
    assert list_backups(tmp_path / "missing", guid) == []


def test_a_renamed_project_keeps_its_folder(tmp_path: Path) -> None:
    folder = project_folder(tmp_path, "1A2B3C4D-0000", "Home")
    assert folder.name == "Home (1a2b3c4d)"
    folder.mkdir()
    assert project_folder(tmp_path, "1a2b3c4d-0000", "Renamed") == folder


def test_names_are_valid_on_every_system() -> None:
    assert safe_name('Haus: "Süd"/Nord?') == "Haus_ _Süd__Nord_"
    assert safe_name("  Home.  ") == "Home"
    assert safe_name("...") == "Project"
    assert len(safe_name("x" * 200)) == 80


def test_a_damaged_backup_is_found(tmp_path: Path) -> None:
    source = tmp_path / "home.xknx"
    guid = _project(source)
    backup = write_backup(source, tmp_path, _info(guid))
    data = bytearray(backup.path.read_bytes())
    # The project file's compressed data starts after its local header (30 bytes + name).
    middle = 30 + len("Home.xknx") + 200
    data[middle : middle + 16] = bytes(16)
    backup.path.write_bytes(bytes(data))

    assert check_backup(backup.path) is not None
    with pytest.raises(BackupError):
        extract_project(backup.path, tmp_path / "out.xknx")
    assert not (tmp_path / "out.xknx").exists()


def test_a_backup_whose_data_cannot_be_inflated_is_found(tmp_path: Path) -> None:
    source = tmp_path / "home.xknx"
    guid = _project(source)
    backup = write_backup(source, tmp_path, _info(guid))
    data = bytearray(backup.path.read_bytes())
    with zipfile.ZipFile(backup.path) as z:
        member = next(i for i in z.infolist() if i.filename.endswith(".xknx"))
    # The compressed data starts after the local header: 30 bytes, the name and the extra field.
    header = member.header_offset
    name_length = int.from_bytes(data[header + 26 : header + 28], "little")
    extra_length = int.from_bytes(data[header + 28 : header + 30], "little")
    # A last deflate block of the reserved type: inflating it fails (zlib.error), before any
    # CRC is compared.
    data[header + 30 + name_length + extra_length] = 0xFF
    backup.path.write_bytes(bytes(data))

    assert check_backup(backup.path) is not None
    with pytest.raises(BackupError):
        extract_project(backup.path, tmp_path / "out.xknx")
    assert not (tmp_path / "out.xknx").exists()
    # Its information, compressed on its own, is still read: it is listed, and found damaged.
    assert read_backup(backup.path) is not None


def test_a_damaged_project_file_is_found(tmp_path: Path) -> None:
    source = tmp_path / "home.xknx"
    _project(source)
    assert check_project_file(source) is None
    broken = tmp_path / "broken.xknx"
    broken.write_bytes(b"SQLite format 3\x00" + bytes(200))
    assert check_project_file(broken) is not None
    empty = tmp_path / "empty.xknx"
    empty.write_bytes(b"")
    assert check_project_file(empty) == "no such table: projects"
    undecodable_schema(source)
    assert "can't decode byte 0x96" in (check_project_file(source) or "")


def test_a_backup_is_pinned_and_deleted(tmp_path: Path) -> None:
    source = tmp_path / "home.xknx"
    guid = _project(source)
    backup = write_backup(source, tmp_path, _info(guid))

    pinned = set_pinned(backup, True)
    assert pinned.pinned
    read = read_backup(backup.path)
    assert read is not None
    assert read.pinned
    assert not set_pinned(pinned, False).pinned
    set_pinned(backup, True)

    delete_backup(backup)
    assert not backup.path.exists()
    assert list(tmp_path.glob("*.pinned")) == []
    assert read_backup(backup.path) is None


def _backup(days: int, kind: str = KIND_CLOSE, *, pinned: bool = False) -> Backup:
    info = _info("g", _NOW - timedelta(days=days), kind=kind)
    return Backup(Path(f"{days}-{kind}.zip"), info, 1, pinned)


def test_old_automatic_backups_expire_but_the_newest_stay() -> None:
    backups = [
        _backup(1),
        _backup(100),
        _backup(120, KIND_INTERVAL),
        _backup(130, pinned=True),
        _backup(140, KIND_MANUAL),
        _backup(150),
    ]
    due = expired(backups, days=90, keep_newest=2, now=_NOW)
    assert [b.path.name for b in due] == ["120-interval.zip", "150-close.zip"]
    # A project left alone keeps its newest automatic backups, however old they are.
    assert expired(backups[1:3], days=90, keep_newest=3, now=_NOW) == []
    assert [
        b.path.name for b in expired(backups, days=200, keep_newest=0, now=_NOW)
    ] == []


def test_the_newest_backups_of_each_file_stay() -> None:
    def backup(days: int, source: str) -> Backup:
        info = _info("g", _NOW - timedelta(days=days), kind=KIND_CLOSE, source=source)
        return Backup(Path(f"{days}.zip"), info, 1)

    backups = [
        backup(100, r"C:\knx\House.xknx"),
        backup(101, "/srv/House.xknx"),
        # The first file, spelled in another way.
        backup(102, "c:/KNX/house.xknx"),
        backup(103, "/srv/House.xknx"),
        # Those that do not say from which file they are count as one.
        backup(104, ""),
        backup(105, ""),
    ]
    due = expired(backups, days=90, keep_newest=1, now=_NOW)
    assert [b.path.name for b in due] == ["102.zip", "103.zip", "105.zip"]
    assert expired(backups, days=90, keep_newest=2, now=_NOW) == []


def test_a_backup_without_a_known_file_is_of_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    known = Backup(Path("a.zip"), _info("g", source=str(tmp_path)), 1)
    unknown = Backup(Path("b.zip"), _info("g"), 1)
    assert of_file([known, unknown], tmp_path) == [known]
    assert same_path("", "")
    assert not same_path("", str(tmp_path))


def test_the_backups_of_a_file_are_found(tmp_path: Path) -> None:
    source = tmp_path / "home.xknx"
    guid = _project(source)
    root = tmp_path / "root"
    write_backup(
        source, project_folder(root, guid, "Home"), _info(guid, source=str(source))
    )
    write_backup(
        source,
        project_folder(root, guid, "Home"),
        _info(guid, _NOW + timedelta(hours=1), source=str(tmp_path / "copy.xknx")),
    )
    found = backups_of_file(root, source)
    assert len(found) == 1
    assert found[0].info.source == str(source)
    assert backups_of_file(tmp_path / "missing", source) == []


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        (r"C:\Projects\House.xknx", r"c:\projects\HOUSE.xknx", True),
        (r"C:\Projects\House.xknx", "C:/Projects/House.xknx", True),
        (r"C:\Projects\House.xknx", r"C:\Projects\old\..\House.xknx", True),
        (r"C:\Projects\House.xknx", r"D:\Projects\House.xknx", False),
        (r"\\nas\knx\House.xknx", r"\\NAS\knx\House.xknx", True),
        (r"\\nas\knx\House.xknx", r"\\nas\old\House.xknx", False),
        ("/srv/knx/House.xknx", "/srv/knx/old/../House.xknx", True),
        ("/srv/knx/House.xknx", "/srv/knx/house.xknx", False),
        ("/srv/knx/House.xknx", r"C:\srv\knx\House.xknx", False),
        # The same letters, as one character and as a letter with its accent.
        ("/srv/B\u00fcro.xknx", "/srv/Bu\u0308ro.xknx", True),
    ],
)
def test_paths_are_compared_by_the_rules_of_the_system_they_are_from(
    one: str, other: str, same: bool
) -> None:
    assert same_path(one, other) is same
    assert same_path(other, one) is same


def test_a_project_file_is_called_by_its_name() -> None:
    windows, mac = r"C:\Users\anna\House.xknx", "/Users/anna/House new wing.xknx"
    assert short_names([windows, mac]) == {
        windows: "House.xknx",
        mac: "House new wing.xknx",
    }


def test_project_files_of_the_same_name_are_called_by_their_folders_too() -> None:
    names = short_names(
        [
            "/srv/new/knx/House.xknx",
            "/srv/old/knx/House.xknx",
            r"D:\copy\house.xknx",
            r"E:\copy\house.xknx",
            "/House.xknx",
            "/srv/Garage.xknx",
        ]
    )
    assert names == {
        "/srv/new/knx/House.xknx": "new/knx/House.xknx",
        "/srv/old/knx/House.xknx": "old/knx/House.xknx",
        r"D:\copy\house.xknx": r"D:\copy\house.xknx",
        r"E:\copy\house.xknx": r"E:\copy\house.xknx",
        "/House.xknx": "/House.xknx",
        "/srv/Garage.xknx": "Garage.xknx",
    }


def test_names_that_differ_in_capitals_only_are_told_apart_by_their_folders() -> None:
    names = short_names(["/srv/new/House.xknx", "/srv/old/house.xknx"])
    assert list(names.values()) == ["new/House.xknx", "old/house.xknx"]


def test_the_same_file_written_in_two_ways_keeps_its_short_name() -> None:
    names = short_names([r"C:\knx\House.xknx", r"c:\KNX\House.xknx"])
    assert set(names.values()) == {"House.xknx"}


def test_a_damaged_file_is_kept_under_another_name(tmp_path: Path) -> None:
    path = tmp_path / "home.xknx"
    path.write_bytes(b"damaged")
    kept = move_aside(path, _NOW)
    assert not path.exists()
    assert kept.read_bytes() == b"damaged"
    assert kept.name.startswith("home (damaged ")
    path.write_bytes(b"again")
    assert move_aside(path, _NOW) != kept


def test_a_damaged_file_takes_its_journal_along_and_back(tmp_path: Path) -> None:
    path, journal = tmp_path / "home.xknx", tmp_path / "home.xknx-journal"
    path.write_bytes(b"first")
    journal.write_bytes(b"journal 1")
    first = move_aside(path, _NOW)
    assert list(tmp_path.glob("home.xknx*")) == []

    # A journal alone takes no name that belongs to another kept file or journal.
    journal.write_bytes(b"journal 2")
    second = move_aside(path, _NOW)
    journal.write_bytes(b"journal 3")
    third = move_aside(path, _NOW)
    kept = [Path(f"{p}-journal").read_bytes() for p in (first, second, third)]
    assert kept == [b"journal 1", b"journal 2", b"journal 3"]

    put_back(first, path)
    assert (path.read_bytes(), journal.read_bytes()) == (b"first", b"journal 1")
    assert not first.exists() and not Path(f"{first}-journal").exists()


def test_a_damaged_file_stays_when_its_journal_cannot_be_moved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, journal = tmp_path / "home.xknx", tmp_path / "home.xknx-journal"
    path.write_bytes(b"damaged")
    journal.write_bytes(b"journal")
    move = shutil.move

    def locked(source: Path, target: Path) -> object:
        if str(source).endswith("-journal"):
            raise PermissionError("in use")
        return move(source, target)

    monkeypatch.setattr(shutil, "move", locked)
    with pytest.raises(PermissionError):
        move_aside(path, _NOW)
    assert sorted(tmp_path.glob("home*")) == [path, journal]


def test_a_snapshot_of_an_open_project_is_complete(tmp_path: Path) -> None:
    source = tmp_path / "home.xknx"
    svc = ProjectService()
    pid = svc.create(source, name="Home")
    svc.add_installation(pid, "Second")
    reports: list[tuple[int, int]] = []
    copy = tmp_path / "copy.xknx"
    snapshot(source, copy, lambda done, total: reports.append((done, total)))
    svc.close(pid)

    assert check_project_file(copy) is None
    assert reports
    assert reports[-1][0] == reports[-1][1]
    reopened = ProjectService()
    copy_pid = reopened.open(copy)
    assert len(reopened.installations(copy_pid)) == 2
    reopened.close(copy_pid)


def test_a_snapshot_of_no_project_fails(tmp_path: Path) -> None:
    with pytest.raises(BackupError, match=r"missing\.xknx no longer exists"):
        snapshot(tmp_path / "missing.xknx", tmp_path / "copy.xknx")
    damaged = tmp_path / "damaged.xknx"
    damaged.write_bytes(b"no database" * 100)
    with pytest.raises(BackupError):
        snapshot(damaged, tmp_path / "copy.xknx")
