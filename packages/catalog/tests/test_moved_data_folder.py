"""A data folder moved to another computer or user: the catalog keeps the product files' old
absolute paths, the files are in the ``knxprod`` folder next to it."""

from __future__ import annotations

import io
import os
import shutil
import sqlite3
import time
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from xknxeditor.catalog import CatalogService
from xknxeditor.catalog.core import upload
from xknxeditor.catalog.core.stored_files import (
    is_available,
    product_file,
    resolve_stored,
    stored_name,
)
from xknxeditor.catalog.core.upload import StoreTidying

_FIXTURE = (
    Path(__file__).parents[3]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)
_HW = "M-0008_H-8.20.2F.2F.205192.2000-0-O000A"
_PROGRAM = f"{_HW}_HP-7072-21-5CC3-O000A"
_APP = "M-0008_A-7072-21-5CC3-O000A"
_PRODUCT = f"{_HW}_P-5192.2000"

_OLD_FOLDERS = {
    "macos": "/Users/old/Library/Application Support/xknx-editor/knxprod/",
    "linux": "/home/old/.local/share/xknx-editor/knxprod/",
    "windows": "C:\\Users\\old\\AppData\\Local\\xknx-editor\\knxprod\\",
    "network": "\\\\server\\share\\xknx-editor\\knxprod\\",
}


def _project_archive(*, application: bool = True) -> bytes:
    """The fixture product as a project carries it: without its catalog."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(_FIXTURE) as source, zipfile.ZipFile(buffer, "w") as out:
        for name in source.namelist():
            if name.endswith("/Catalog.xml") or (not application and _APP in name):
                continue
            out.writestr(name, source.read(name))
    return buffer.getvalue()


def _set_path(db: Path, path: str) -> None:
    with sqlite3.connect(db) as con:
        con.execute("UPDATE hardware_programs SET knxprod_path = ?", (path,))
        con.execute("UPDATE product_files SET knxprod_path = ?", (path,))


def _stored_paths(db: Path) -> set[str]:
    with sqlite3.connect(db) as con:
        return {p for (p,) in con.execute("SELECT knxprod_path FROM hardware_programs")}


type _Moved = tuple[CatalogService, Path, Path, Path]


@pytest.fixture(scope="module")
def _original(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A data folder with the product imported and read once, copied for each test."""
    folder = tmp_path_factory.mktemp("original")
    svc = CatalogService(folder / "cat.xknxcatalog")
    svc.import_knxprod(_FIXTURE.read_bytes())
    assert svc.get_application_detail(_PROGRAM) is not None
    svc.close()
    return folder


@pytest.fixture
def moved(tmp_path: Path, _original: Path) -> _Moved:
    """A catalog in a copied data folder, its original still there: the service on the copy, its
    database, its product file and the original's."""
    before, after = tmp_path / "old" / "data", tmp_path / "new" / "data"
    shutil.copytree(_original, before)
    shutil.copytree(_original, after)
    (own,) = (after / "knxprod").iterdir()
    old = before / "knxprod" / own.name
    db = after / "cat.xknxcatalog"
    _set_path(db, str(old))
    return CatalogService(db), db, own, old


@pytest.mark.parametrize("folder", _OLD_FOLDERS.values(), ids=_OLD_FOLDERS.keys())
def test_the_files_in_the_moved_folder_are_used(moved: _Moved, folder: str) -> None:
    svc, db, own, old = moved
    old.unlink()
    _set_path(db, folder + own.name)

    assert svc.get_program_source(_PROGRAM) == (str(own), "M-0008")
    app = svc.get_application_detail(_PROGRAM)
    assert app is not None and app.id == _APP
    assert svc.load_application(_APP).id == _APP
    assert svc.get_application_xml(_PROGRAM) is not None
    assert svc.application_facts(_APP) is not None
    assert svc.get_ip_config(_PROGRAM) == "Tool"
    assert svc.product_archive(_PROGRAM) is not None
    # The same on every system: the devices' snapshots are found by it.
    assert svc.application_source(_APP) == f"{own.name}|{_APP}"
    # Only resolved: an editor on the computer the catalog came from finds its path unchanged.
    assert _stored_paths(db) == {folder + own.name}


@pytest.mark.parametrize("folder", _OLD_FOLDERS.values(), ids=_OLD_FOLDERS.keys())
def test_tidying_keeps_the_moved_files(moved: _Moved, folder: str) -> None:
    svc, db, own, _old = moved
    _set_path(db, folder + own.name)
    assert svc.tidy_store(now=time.time() + 2 * 3600) == StoreTidying()
    assert own.exists()


def test_a_moved_archive_with_a_project_is_rewritten(moved: _Moved) -> None:
    svc, db, _own, old = moved
    buffer = io.BytesIO(_FIXTURE.read_bytes())
    with zipfile.ZipFile(buffer, "a") as archive:
        archive.writestr("P-0001/project.xml", "<KNX/>")
    whole = upload._stored_path(db.parent / "knxprod", buffer.getvalue())  # pyright: ignore[reportPrivateUsage]
    whole.write_bytes(buffer.getvalue())
    _set_path(db, str(old.with_name(whole.name)))

    assert svc.tidy_store().rewritten == 1
    source = svc.get_program_source(_PROGRAM)
    assert source is not None
    assert "P-0001/project.xml" not in zipfile.ZipFile(source[0]).namelist()


def test_a_file_kept_elsewhere_is_used_there(tmp_path: Path, moved: _Moved) -> None:
    svc, db, own, _old = moved
    elsewhere = tmp_path / "products" / "button.knxprod"
    elsewhere.parent.mkdir()
    shutil.copy(_FIXTURE, elsewhere)
    # A file of the same name in the store is not known to be the same product.
    with zipfile.ZipFile(own.with_name(elsewhere.name), "w") as archive:
        archive.writestr("knx_master.xml", "<KNX/>")
    _set_path(db, str(elsewhere))

    assert svc.get_program_source(_PROGRAM) == (str(elsewhere), "M-0008")
    elsewhere.unlink()
    assert svc.get_program_source(_PROGRAM) == (str(elsewhere), "M-0008")
    # Not there is the same as not in the catalog, so what offers missing products offers it.
    assert svc.get_application_detail(_PROGRAM) is None
    assert svc.get_application(_APP) is None


def test_a_copy_cut_short_does_not_replace_the_stored_path(moved: _Moved) -> None:
    svc, _db, own, old = moved
    own.write_bytes(own.read_bytes()[:1000])
    assert svc.get_program_source(_PROGRAM) == (str(old), "M-0008")
    old.unlink()
    # An import writes it again.
    assert svc.import_knxprod(_FIXTURE.read_bytes()) == own
    assert own.read_bytes() == _FIXTURE.read_bytes()
    assert svc.get_application_detail(_PROGRAM) is not None


def test_importing_the_product_again_brings_a_missing_file_back(moved: _Moved) -> None:
    svc, db, own, old = moved
    old.unlink()
    own.unlink()
    assert svc.import_knxprod(_FIXTURE.read_bytes()) == own
    assert own.exists()
    assert _stored_paths(db) == {str(own)}


def test_a_project_brings_a_missing_file_back(moved: _Moved) -> None:
    svc, db, own, old = moved
    old.unlink()
    own.unlink()
    stored = svc.import_knxprod(_project_archive(), require_catalog=False)
    assert stored.exists()
    assert _stored_paths(db) == {str(stored)}
    assert svc.get_application_detail(_PROGRAM) is not None
    # Its catalog entry is still there.
    assert [p.product_ref_id for p in svc.list_products()] == [_PRODUCT]


def test_a_project_does_not_replace_a_moved_file(moved: _Moved) -> None:
    svc, db, own, old = moved
    svc.import_knxprod(_project_archive(), require_catalog=False)
    assert list(own.parent.iterdir()) == [own]
    assert _stored_paths(db) == {str(old)}


def test_a_project_without_the_application_keeps_the_program(moved: _Moved) -> None:
    svc, db, own, old = moved
    old.unlink()
    own.unlink()
    svc.import_knxprod(_project_archive(application=False), require_catalog=False)
    # The program still names its application, and its file may come back.
    assert svc.get_program_application_id(_PROGRAM) == _APP
    assert _stored_paths(db) == {str(old)}


def test_deleting_removes_the_own_file_only(moved: _Moved) -> None:
    svc, _db, own, old = moved
    plan = svc.plan_product_deletion(_PRODUCT)
    deletion = svc.delete_product(_PRODUCT)
    assert deletion is not None and deletion == plan
    assert deletion.removed_files == [str(own)]
    assert not own.exists()
    assert old.exists()  # the original data folder's


def test_deleting_keeps_a_file_outside_the_store(tmp_path: Path, moved: _Moved) -> None:
    svc, db, own, _old = moved
    elsewhere = tmp_path / "button.knxprod"
    shutil.copy(_FIXTURE, elsewhere)
    _set_path(db, str(elsewhere))
    deletion = svc.delete_product(_PRODUCT)
    assert deletion is not None and deletion.removed_files == []
    assert elsewhere.exists() and own.exists()


def test_deleting_keeps_a_file_used_under_another_path(moved: _Moved) -> None:
    svc, db, own, _old = moved
    # One program was imported again after the move, the other still has the path from before.
    with sqlite3.connect(db) as con:
        con.execute(
            "INSERT INTO hardware_programs (id, hardware_id, knxprod_path)"
            " VALUES ('other', ?, ?)",
            (_HW, _OLD_FOLDERS["windows"] + own.name),
        )
    deletion = svc.delete_product(_PRODUCT)
    assert deletion is not None and deletion.removed_programs == [_PROGRAM]
    assert deletion.removed_files == []
    assert own.exists()


def test_the_own_file_is_found_without_looking_at_the_old_path(
    moved: _Moved, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The old path may be on a server that is gone, where each look waits for a timeout."""
    svc, db, own, _old = moved
    stored = _OLD_FOLDERS["network"] + own.name
    _set_path(db, stored)
    looked: list[str] = []
    real_stat = os.stat

    def stat(path: os.PathLike[str] | str, *args: object, **kwargs: object) -> object:
        looked.append(str(path))
        return real_stat(path, *args, **kwargs)  # pyright: ignore[reportArgumentType, reportCallIssue]

    real_is_zipfile = zipfile.is_zipfile

    def is_zipfile(path: str) -> bool:
        looked.append(path)
        return real_is_zipfile(path)

    monkeypatch.setattr(os, "stat", stat)
    monkeypatch.setattr(zipfile, "is_zipfile", is_zipfile)
    assert svc.get_application_detail(_PROGRAM) is not None
    assert str(own) in looked
    assert stored not in looked


def test_a_folder_of_another_user_counts_as_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(*_args: object, **_kwargs: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "stat", denied)
    assert not is_available(f"/Users/old/{'0' * 64}.knxprod", tmp_path)


def test_resolving_a_path(tmp_path: Path) -> None:
    name = f"{'0a' * 32}.knxprod"
    assert stored_name(f"C:\\Users\\old\\{name}") == name
    assert stored_name(f"/Users/old/{name}") == name
    assert stored_name(name) == name
    own = str(tmp_path / name)
    # The own path stays, whether its file is there or not.
    assert resolve_stored(own, tmp_path) == own
    assert resolve_stored(f"/old/{name}", tmp_path) == f"/old/{name}"
    shutil.copy(_FIXTURE, own)
    assert resolve_stored(f"/old/{name}", tmp_path) == own


def test_a_catalog_in_memory_has_no_store() -> None:
    path = f"/old/{'0' * 64}.knxprod"
    with Session(create_engine("sqlite://")) as db:
        assert product_file(db, path) == path
