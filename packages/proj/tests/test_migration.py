"""Additive schema migration: reopening a project written by an older schema must add the columns
the model has since gained, so full-entity queries keep working (no "no such column")."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import inspect
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DatabaseError

from xknxeditor.proj.core.events import CreateArea, is_readable
from xknxeditor.proj.core.service import ProjectService
from xknxeditor.proj.db import (
    SCHEMA_VERSION,
    ProjectStorageError,
    is_newer,
    make_engine,
    url_for,
)
from xknxeditor.proj.models import ProjectTrace


def test_reopen_adds_missing_columns(tmp_path: Path) -> None:
    path = tmp_path / "proj.xknx"
    svc = ProjectService()
    pid = svc.create(path)
    svc.create_group_address(pid, 0, 0x0801, "Light")
    svc.close(pid)

    # Simulate a file written before these columns existed.
    con = sqlite3.connect(path)
    con.execute("ALTER TABLE events DROP COLUMN origin")
    con.execute("ALTER TABLE devices DROP COLUMN serial_number")
    con.execute("ALTER TABLE devices DROP COLUMN parameters_loaded")
    con.execute("ALTER TABLE group_addresses DROP COLUMN unfiltered")
    con.execute("ALTER TABLE lines DROP COLUMN additional_group_addresses")
    con.execute("ALTER TABLE com_objects DROP COLUMN instance_ref_id")
    con.commit()
    con.close()

    # Reopening must migrate (add) them back and leave the project queryable.
    svc2 = ProjectService()
    pid2 = svc2.open(path)
    assert svc2.history(pid2)[0].origin == "user"
    assert (
        svc2.devices(pid2) == []
    )  # full-entity query works again (no OperationalError)

    cols = inspect(make_engine(url_for(path)))
    device_cols = {c["name"] for c in cols.get_columns("devices")}
    assert {"serial_number", "parameters_loaded"} <= device_cols
    assert "unfiltered" in {c["name"] for c in cols.get_columns("group_addresses")}
    assert "additional_group_addresses" in {
        c["name"] for c in cols.get_columns("lines")
    }
    # Projects imported before instance_ref_id existed keep their (module-stripped) ref_id; the
    # column is added empty so export falls back to it rather than failing to open the project.
    assert "instance_ref_id" in {c["name"] for c in cols.get_columns("com_objects")}


def test_reopen_migrates_json_column_to_valid_default(tmp_path: Path) -> None:
    """A JSON column added to an existing table must default to valid JSON (``[]`` for
    ``default=list``), not ``''`` — otherwise reading a migrated row crashes in ``json.loads``."""
    from sqlalchemy.orm import Session

    from xknxeditor.proj.models import Device, ModuleInstance

    path = tmp_path / "proj.xknx"
    svc = ProjectService()
    pid = svc.create(path)
    seg = svc.create_line(pid, svc.create_area(pid, 0, 2, "A"), 1, "L")
    segment_id = next(
        line.segments[0].id
        for area in svc.topology(pid, 0).areas
        for line in area.lines
        if line.id == seg
    )
    device_id = svc.add_device(pid, segment_id, "M-1_H-1_P-1", address=5, name="D")
    with Session(make_engine(url_for(path))) as session:
        device = session.get(Device, device_id)
        assert device is not None
        device.module_instances.append(
            ModuleInstance(instance_id="MI-1", ref_id="MD-1")
        )
        session.commit()
    svc.close(pid)

    # Simulate a file written before the module-instance JSON/text columns existed.
    con = sqlite3.connect(path)
    con.execute("ALTER TABLE module_instances DROP COLUMN arguments")
    con.execute("ALTER TABLE module_instances DROP COLUMN repeat_index")
    con.commit()
    con.close()

    ProjectService().open(path)  # triggers the additive migration
    with Session(make_engine(url_for(path))) as session:
        mi = session.query(ModuleInstance).one()
        assert (
            mi.arguments == []
        )  # valid JSON default, not None/'' -> no json.loads crash
        assert mi.repeat_index == ""


def test_reopen_stamps_user_version(tmp_path: Path) -> None:
    path = tmp_path / "proj.xknx"
    svc = ProjectService()
    svc.close(svc.create(path))
    con = sqlite3.connect(path)
    try:
        (version,) = con.execute("PRAGMA user_version").fetchone()
    finally:
        con.close()
    assert version == SCHEMA_VERSION


def test_reopen_up_to_date_db_takes_no_write_lock(tmp_path: Path) -> None:
    """An already-current open must stay read-only: no ALTER and no ``user_version`` stamp.

    The export path opens a second engine on the live working-copy file while the UI reads it per
    frame; a bare ``PRAGMA user_version`` write there escalated to an EXCLUSIVE lock and raised
    ``database is locked`` out of the render loop. The first open stamps the version, the second must
    not write at all."""
    from sqlalchemy import event

    path = tmp_path / "proj.xknx"
    svc = ProjectService()
    svc.close(svc.create(path))

    engine = make_engine(url_for(path))
    writes: list[str] = []

    @event.listens_for(engine, "after_cursor_execute")
    def _record(  # pyright: ignore[reportUnusedFunction]
        _c: object, _cur: object, statement: str, _p: object, _ctx: object, _many: bool
    ) -> None:
        normalized = " ".join(statement.strip().upper().split())
        if normalized.startswith("ALTER") or "USER_VERSION =" in normalized:
            writes.append(statement.strip())

    from xknxeditor.proj.db import _migrate

    _migrate(engine)
    engine.dispose()
    assert writes == []


def test_reopen_merges_duplicate_com_objects(tmp_path: Path) -> None:
    # Version 2: a com object saved twice (referenced at two places of the parameter tree) becomes
    # one row with both rows' links and the overrides the kept row lacks.
    path = tmp_path / "proj.xknx"
    svc = ProjectService()
    pid = svc.create(path)
    segment = svc.topology(pid, 0).areas[0].lines[0].segments[0].id
    dev = svc.add_device(
        pid,
        segment,
        "M-0001_H-x-1_P-1",
        address=1,
        com_objects=[("O-1_R-1", None), ("O-1_R-1", None), ("O-2_R-1", None)],
    )
    first, second = sorted(
        co.id
        for co in svc.devices(pid, with_contents=True)[0].com_objects
        if co.ref_id == "O-1_R-1"
    )
    ga1 = svc.create_group_address(pid, 0, 0x0801, "a")
    ga2 = svc.create_group_address(pid, 0, 0x0802, "b")
    svc.link_com_object(pid, first, ga1)
    svc.link_com_object(pid, second, ga1, sending=True)
    svc.link_com_object(pid, second, ga2)
    svc.close(pid)
    con = sqlite3.connect(path)
    con.execute("UPDATE com_objects SET text_override = 'Kept' WHERE id = ?", (second,))
    con.execute("PRAGMA user_version = 1")
    con.commit()
    con.close()

    svc2 = ProjectService()
    pid2 = svc2.open(path)
    (device,) = svc2.devices(pid2, with_contents=True)
    assert device.id == dev
    merged = [co for co in device.com_objects if co.ref_id == "O-1_R-1"]
    assert [co.id for co in merged] == [first]
    assert merged[0].text_override == "Kept"
    assert sorted(
        (link.group_address_id, link.is_sending) for link in merged[0].links
    ) == [
        (ga1, True),
        (ga2, False),
    ]
    assert len(device.com_objects) == 2


def test_reopen_lets_devices_be_on_no_line(tmp_path: Path) -> None:
    path = tmp_path / "proj.xknx"
    svc = ProjectService()
    pid = svc.create(path)
    svc.close(pid)
    # A file written while every device had to be on a line.
    con = sqlite3.connect(path)
    (sql,) = con.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'devices'"
    ).fetchone()
    old = sql.replace("segment_id INTEGER,", "segment_id INTEGER NOT NULL,")
    assert old != sql
    (version,) = con.execute("PRAGMA schema_version").fetchone()
    con.execute("PRAGMA writable_schema = ON")
    con.execute(
        "UPDATE sqlite_master SET sql = ? WHERE type = 'table' AND name = 'devices'",
        (old,),
    )
    con.execute(f"PRAGMA schema_version = {version + 1}")
    con.execute("PRAGMA writable_schema = OFF")
    con.execute("PRAGMA user_version = 4")
    con.commit()
    con.close()

    svc2 = ProjectService()
    pid2 = svc2.open(path)
    device = svc2.add_device(pid2, None, "M-1_H-1_P-1", name="Loose")
    placement = svc2.device_placement(pid2, device)
    assert (placement.segment_id, placement.address) == (None, None)
    svc2.close(pid2)
    con = sqlite3.connect(path)
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert con.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
    con.close()


_BLOBS = ["knx_master_xml", "imported_product_members", "imported_project_files"]


def _file_of_version_5(path: Path, last_modified: str) -> None:
    """A project as version 5 stored it: its time in ``projects``, columns behind the large ones,
    and one the editor does not know."""
    svc = ProjectService()
    pid = svc.create(path, "P-OLD", name="Home")
    session = svc._state(pid).session
    svc.project(pid).imported_product_members = b"members" * 1000
    session.add(
        ProjectTrace(project_id=pid, date="2026-01-01", user_name="u", comment="c")
    )
    session.commit()
    svc.close(pid)
    con = sqlite3.connect(path)
    con.execute("DELETE FROM project_times")
    _add_old_time(con, last_modified)
    con.execute("ALTER TABLE projects ADD COLUMN later TEXT DEFAULT 'x'")
    con.execute("UPDATE projects SET later = 'kept'")
    # Also older: a column it did not have yet.
    con.execute("ALTER TABLE projects DROP COLUMN password_salt")
    con.commit()
    con.close()


def _add_old_time(con: sqlite3.Connection, last_modified: str) -> None:
    """What an older editor does with a newer file: it adds the column and sets its version."""
    con.execute(
        "ALTER TABLE projects ADD COLUMN last_modified VARCHAR NOT NULL DEFAULT ''"
    )
    con.execute("UPDATE projects SET last_modified = ?", (last_modified,))
    con.execute("PRAGMA user_version = 5")


def _last_modified(path: Path) -> str:
    svc = ProjectService()
    pid = svc.open(path)
    stamp = svc.project(pid).last_modified
    svc.close(pid)
    return stamp


def test_reopen_moves_the_last_change_time_out_of_the_project_row(
    tmp_path: Path,
) -> None:
    path = tmp_path / "proj.xknx"
    _file_of_version_5(path, "2026-01-24T11:38:26Z")

    svc = ProjectService()
    pid = svc.open(path)
    project = svc.project(pid)
    assert (project.id, project.name) == ("P-OLD", "Home")
    assert project.last_modified == "2026-01-24T11:38:26Z"
    assert project.imported_product_members == b"members" * 1000
    assert svc.project_traces(pid) == [("2026-01-01", "u", "c")]
    # Foreign keys are checked again on the connection that converted the file.
    session = svc._state(pid).session
    assert session.connection().exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    svc.close(pid)

    con = sqlite3.connect(path)
    columns = [row[1] for row in con.execute("PRAGMA table_info(projects)")]
    assert "last_modified" not in columns
    assert columns[-3:] == _BLOBS
    assert con.execute("SELECT later FROM projects").fetchall() == [("kept",)]
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    assert con.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
    con.close()


def test_a_new_file_has_the_large_columns_last(tmp_path: Path) -> None:
    engine = make_engine(url_for(tmp_path / "proj.xknx"))
    columns = [column["name"] for column in inspect(engine).get_columns("projects")]
    engine.dispose()
    assert columns[-3:] == _BLOBS


@pytest.mark.parametrize(
    ("stored", "expected"),
    [("", "2026-01-01T00:00:00Z"), ("2026-02-02T00:00:00Z",) * 2],
)
def test_a_file_an_older_editor_opened_since(
    tmp_path: Path, stored: str, expected: str
) -> None:
    # The older editor's column is empty until it changes the project.
    path = tmp_path / "proj.xknx"
    _file_of_version_5(path, "2026-01-01T00:00:00Z")
    assert _last_modified(path) == "2026-01-01T00:00:00Z"
    con = sqlite3.connect(path)
    _add_old_time(con, stored)
    con.commit()
    con.close()
    assert _last_modified(path) == expected


def test_a_failed_conversion_leaves_the_file_as_it_was(tmp_path: Path) -> None:
    path = tmp_path / "proj.xknx"
    _file_of_version_5(path, "2026-01-24T11:38:26Z")
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE projects_new (id INTEGER)")
    con.commit()
    with pytest.raises(ProjectStorageError):
        make_engine(url_for(path))
    assert con.execute("SELECT name, last_modified FROM projects").fetchall() == [
        ("Home", "2026-01-24T11:38:26Z")
    ]
    assert con.execute("SELECT * FROM project_times").fetchall() == []
    con.execute("DROP TABLE projects_new")
    con.commit()
    con.close()
    assert _last_modified(path) == "2026-01-24T11:38:26Z"


def test_a_file_that_is_no_database_is_not_kept_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "p.xknx"
    path.write_bytes(b"no database" * 1000)
    disposed: list[Engine] = []
    dispose = Engine.dispose

    def note(engine: Engine, close: bool = True) -> None:
        disposed.append(engine)
        dispose(engine, close)

    monkeypatch.setattr(Engine, "dispose", note)
    with pytest.raises(DatabaseError, match="not a database"):
        make_engine(url_for(path))
    assert len(disposed) == 1


def test_an_older_editor_can_add_a_device_to_a_new_file(tmp_path: Path) -> None:
    """Version 0.18.0 opens the file, does not know ``loaded_revision`` and leaves it out."""
    path = tmp_path / "proj.xknx"
    svc = ProjectService()
    pid = svc.create(path)
    svc.add_device(pid, None, "M-1_H-1_P-1", name="Newer")
    svc.close(pid)

    con = sqlite3.connect(path)
    known = ", ".join(
        name
        for _, name, *_ in con.execute("PRAGMA table_info(devices)")
        if name not in ("id", "loaded_revision", "filter_table_digest")
    )
    con.execute(f"INSERT INTO devices ({known}) SELECT {known} FROM devices")
    con.execute("UPDATE devices SET name = 'Older' WHERE id = 2")
    con.commit()
    con.close()

    svc = ProjectService()
    pid = svc.open(path)
    devices = {device.name: device for device in svc.devices(pid)}
    assert devices.keys() == {"Newer", "Older"}
    assert devices["Older"].loaded_revision == 0
    svc.close(pid)


def test_a_file_of_a_newer_version_keeps_its_number(tmp_path: Path) -> None:
    """Also when a column has to be added: else the newer version takes it for an older file, and
    the next older one does not ask."""
    path = tmp_path / "proj.xknx"
    svc = ProjectService()
    svc.close(svc.create(path))
    assert not is_newer(path)
    con = sqlite3.connect(path)
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    con.execute("ALTER TABLE devices DROP COLUMN serial_number")
    con.commit()
    con.close()
    before = path.read_bytes()
    assert is_newer(path)
    assert path.read_bytes() == before

    svc = ProjectService()
    pid = svc.open(path)
    svc.create_area(pid, 0, 2, "A")
    svc.close(pid)
    assert is_newer(path)


def test_a_newer_file_is_told_while_another_program_writes_it(tmp_path: Path) -> None:
    path = tmp_path / "proj.xknx"
    svc = ProjectService()
    svc.close(svc.create(path))
    con = sqlite3.connect(path, isolation_level=None)
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    con.execute("BEGIN EXCLUSIVE")
    assert is_newer(path)
    con.execute("ROLLBACK")
    con.close()


def test_a_defect_is_not_told_as_a_step_of_a_newer_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(_data: dict[str, object]) -> None:
        raise TypeError("'NoneType' object is not iterable")

    monkeypatch.setattr(CreateArea, "from_dict", broken)
    with pytest.raises(TypeError, match="NoneType"):
        is_readable("CreateArea", {})


def test_what_is_no_project_is_not_newer(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    assert not is_newer(path)
    assert not path.exists()
    path.write_bytes(b"no database" * 1000)
    assert not is_newer(path)


@pytest.mark.parametrize(
    ("kind", "data", "readable"),
    [
        ("CreateArea", {}, True),
        ("CreateArea", {"later": 1}, False),
        ("CreateArea", {"later": 1, "cleared": {"1": [True, 1]}}, False),
        ("LaterStep", {}, False),
    ],
)
def test_a_step_of_a_newer_version(
    tmp_path: Path, kind: str, data: dict[str, object], readable: bool
) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "proj.xknx")
    svc.create_area(pid, 0, 2, "A")
    (step,) = [s for s in svc.history(pid) if s.event_type == "CreateArea"]
    stored = {**step.data, **data}
    assert is_readable(kind, stored) is readable
    inner = {"events": [{"type": kind, "data": stored}]}
    assert is_readable("Composite", inner) is readable
    assert not is_readable("Composite", {**inner, "later": 1})
    svc.close(pid)
