"""A project knows which state its history starts from: that of the imported file, else one of its
own."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from packages.proj.tests.project_model_fixture import knxproj_variant
from xknxeditor.proj import ProjectService, import_knxproj


def _origin(path: Path) -> str:
    svc = ProjectService()
    pid = svc.open(path)
    try:
        return svc.origin(pid)
    finally:
        svc.close(pid)


def test_an_import_has_the_origin_of_its_file(tmp_path: Path) -> None:
    one = knxproj_variant(tmp_path / "one.knxproj")
    other = knxproj_variant(tmp_path / "other.knxproj", schema=21)
    origins: list[str] = []
    for source in (one, one, other):
        import_knxproj(source, tmp_path / "p.xknx")
        origins.append(_origin(tmp_path / "p.xknx"))
    assert all(origins)
    assert origins[0] == origins[1]
    assert origins[2] != origins[0]


def test_an_import_keeps_its_origin(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    import_knxproj(knxproj_variant(tmp_path / "p.knxproj"), path)
    imported = _origin(path)
    svc = ProjectService()
    pid = svc.open(path)
    assert svc.ensure_origin(pid) == imported
    svc.close(pid)


def test_a_project_without_an_origin_is_given_one_and_keeps_it(tmp_path: Path) -> None:
    svc = ProjectService()
    given: list[str] = []
    for name in ("one", "two"):
        path = tmp_path / f"{name}.xknx"
        pid = svc.create(path)
        # Reading it changes nothing in the file.
        assert svc.origin(pid) == ""
        with closing(sqlite3.connect(path)) as db:
            assert not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'project_origins'"
            ).fetchall()
        given.append(svc.ensure_origin(pid))
        assert svc.ensure_origin(pid) == svc.origin(pid) == given[-1]
        svc.close(pid)
        assert _origin(path) == given[-1]
    assert given[0]
    assert given[0] != given[1]


def test_an_origin_that_cannot_be_stored_leaves_the_project_usable(
    tmp_path: Path,
) -> None:
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path)
    svc.close(pid)
    pid = svc.open(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute(
            "CREATE TABLE project_origins (project_id TEXT PRIMARY KEY, origin TEXT)"
        )
        db.execute(
            "CREATE TRIGGER refuse BEFORE INSERT ON project_origins "
            "BEGIN SELECT RAISE(ABORT, 'refused'); END"
        )
        db.commit()
    with pytest.raises(Exception, match="refused"):
        svc.ensure_origin(pid)
    assert svc.origin(pid) == ""
    svc.create_group_address(pid, 0, 0x0801, "Still works")
    svc.close(pid)
