"""A damaged catalog is put aside and filled again from the stored product files; one that is only
locked or not readable stays as it is."""

from __future__ import annotations

import os
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import QueuePool

from xknxeditor.catalog import CatalogService, CatalogUnusableError, take_damaged
from xknxeditor.catalog import damage as damage_module
from xknxeditor.catalog.core import service as service_module
from xknxeditor.catalog.core import upload
from xknxeditor.catalog.damage import put_aside
from xknxeditor.prod.errors import ImportCancelled

_FIXTURE = (
    Path(__file__).parents[3]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)
_CONTENT = _FIXTURE.read_bytes()


@pytest.fixture(autouse=True)
def _none_noticed_before() -> Iterator[None]:
    take_damaged()
    yield
    take_damaged()


@pytest.fixture
def db(tmp_path: Path) -> Path:
    """A catalog with one product, whose stored file is old enough to be removed when unused."""
    path = tmp_path / "cat.xknxcatalog"
    service = CatalogService(path)
    service.import_knxprod(_CONTENT)
    service.tidy_store()
    service.close()
    _age(path)
    return path


def _stored(db: Path) -> list[Path]:
    return sorted((db.parent / "knxprod").iterdir())


def _age(db: Path) -> None:
    for file in _stored(db):
        os.utime(file, (time.time() - 7200,) * 2)


def _names(db: Path) -> list[str]:
    return sorted(p.name for p in db.parent.iterdir() if p.is_file())


def _half(raw: bytes) -> bytes:
    return raw[: len(raw) // 2]


def _zeros(raw: bytes) -> bytes:
    return bytes(len(raw))


def _text(_raw: bytes) -> bytes:
    return b"This is no database.\n" * 100


def _first_page(raw: bytes) -> bytes:
    return raw[:100] + b"\xff" * 3996 + raw[4096:]


_DAMAGE = [_half, _zeros, _text, _first_page]


@pytest.mark.parametrize("damage", _DAMAGE)
def test_a_damaged_catalog_is_replaced_and_filled_again(
    db: Path, damage: Callable[[bytes], bytes]
) -> None:
    damaged = damage(db.read_bytes())
    db.write_bytes(damaged)
    service = CatalogService(db)
    service.tidy_store()
    kept = db.with_name(f"{db.name}.damaged")
    assert [(d.path, d.kept) for d in take_damaged()] == [(db, kept)]
    assert take_damaged() == []
    assert kept.read_bytes() == damaged
    assert service.list_products() == []
    assert not service.store_taken_in
    # Another start before the files are taken over removes none either.
    service.close()
    service = CatalogService(db)
    service.tidy_store()
    assert len(_stored(db)) == 1

    calls: list[int] = []
    done = service.take_in_store(taken_in=lambda: calls.append(1))
    assert (done.taken, done.failed, calls) == (1, 0, [1])
    assert len(service.list_products()) == 1
    assert service.store_taken_in
    assert service.take_in_store().taken == 0
    assert take_damaged() == []


def test_every_page_can_be_damaged(db: Path) -> None:
    """Whichever page it is: the catalog is listed and a product imported without an error."""
    raw = db.read_bytes()
    pages = len(raw) // 4096
    assert pages > 10
    replaced = 0
    for page in range(pages):
        start = page * 4096
        db.write_bytes(raw[:start] + b"\xa5" * 4096 + raw[start + 4096 :])
        service = CatalogService(db)
        service.tidy_store()
        service.list_products()
        service.list_applications()
        service.import_knxprod(_CONTENT)
        service.take_in_store()
        assert len(service.list_products()) == 1, page
        assert len(_stored(db)) == 1, page
        service.close()
        for found in take_damaged():
            replaced += 1
            assert found.kept.exists()
    assert replaced > 5


def test_damage_noticed_later_is_told_the_same_way(db: Path) -> None:
    service = CatalogService(db)
    assert len(service.list_products()) == 1
    service.close()
    raw = db.read_bytes()
    # All but the first page, which has the list of the tables.
    db.write_bytes(raw[:4096] + b"\xa5" * (len(raw) - 4096))
    assert service.list_products() == []
    assert len(take_damaged()) == 1
    assert service.take_in_store().taken == 1
    assert len(service.list_products()) == 1


def test_an_import_that_finds_the_damage_goes_on(db: Path) -> None:
    service = CatalogService(db)
    service.close()
    raw = db.read_bytes()
    db.write_bytes(raw[:4096] + b"\xa5" * (len(raw) - 4096))
    products, new = service.import_knxprod_contents(_CONTENT)
    assert (len(products), len(new)) == (1, 1)
    assert len(take_damaged()) == 1


def test_no_damaged_file_is_overwritten(db: Path) -> None:
    kept: list[bytes] = []
    for number in range(3):
        kept.append(b"no database %d" % number)
        db.write_bytes(kept[-1])
        CatalogService(db).close()
    names = [f"{db.name}.damaged{end}" for end in ("", "-2", "-3")]
    assert [db.with_name(name).read_bytes() for name in names] == kept
    assert _names(db) == sorted([db.name, *names])


def test_the_journal_of_the_damaged_file_goes_with_it(db: Path) -> None:
    journal = db.with_name(f"{db.name}-journal")
    journal.write_bytes(b"journal")
    kept = put_aside(db)
    assert not journal.exists()
    assert kept.with_name(f"{kept.name}-journal").read_bytes() == b"journal"


@pytest.mark.parametrize("empty", [False, True])
def test_a_deleted_catalog_is_filled_again_too(db: Path, empty: bool) -> None:
    db.unlink()
    if empty:
        db.touch()
    service = CatalogService(db)
    service.tidy_store()
    assert take_damaged() == []
    assert len(_stored(db)) == 1
    assert service.take_in_store().taken == 1
    assert len(service.list_products()) == 1


def test_a_first_start_has_nothing_to_take_over(tmp_path: Path) -> None:
    service = CatalogService(tmp_path / "cat.xknxcatalog")
    assert service.store_taken_in
    assert _names(tmp_path / "cat.xknxcatalog") == ["cat.xknxcatalog"]


def test_what_cannot_be_taken_over_is_counted_and_kept(db: Path) -> None:
    broken = db.parent / "knxprod" / f"{'0' * 64}.knxprod"
    broken.write_bytes(b"PK broken")
    unused = db.parent / "knxprod" / f"{'1' * 64}.knxprod"
    db.unlink()
    service = CatalogService(db)
    done = service.take_in_store()
    assert (done.taken, done.failed) == (1, 1)
    assert service.store_taken_in
    unused.write_bytes(b"left over later")
    _age(db)
    service.tidy_store()
    assert broken.exists()
    assert not unused.exists()


def test_a_file_that_cannot_be_read_now_is_tried_again(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.unlink()
    service = CatalogService(db)
    with monkeypatch.context() as patch:

        def refuse(_path: Path) -> bytes:
            raise PermissionError

        patch.setattr(Path, "read_bytes", refuse)
        done = service.take_in_store()
    assert (done.taken, done.failed) == (0, 1)
    assert not service.store_taken_in
    service.tidy_store()
    assert service.take_in_store().taken == 1
    assert service.store_taken_in


def test_product_data_of_a_project_is_taken_over(db: Path) -> None:
    """It has no ``Catalog.xml``, which an import of a product file asks for."""
    import io
    import zipfile

    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(_CONTENT)) as source,
        zipfile.ZipFile(out, "w") as target,
    ):
        for name in source.namelist():
            if not name.endswith("Catalog.xml"):
                target.writestr(name, source.read(name))
    for file in _stored(db):
        file.unlink()
    db.unlink()
    service = CatalogService(db)
    service.import_knxprod(out.getvalue(), require_catalog=False)
    products = [p.product_ref_id for p in service.list_products()]
    assert products
    service.close()
    db.unlink()
    service = CatalogService(db)
    done = service.take_in_store()
    assert (done.taken, done.failed) == (1, 0)
    assert [p.product_ref_id for p in service.list_products()] == products


def test_taking_over_goes_on_after_it_was_stopped(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.unlink()
    service = CatalogService(db)
    cancel = threading.Event()
    cancel.set()
    with monkeypatch.context() as patch:
        patch.setattr(service, "_take_in", lambda *_: pytest.fail("not stopped"))
        with pytest.raises(ImportCancelled):
            service.take_in_store(cancel=cancel)
    assert not service.store_taken_in
    service.close()
    service = CatalogService(db)
    service.tidy_store()
    assert service.take_in_store().taken == 1


def test_a_file_taken_over_already_is_not_read_again(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.unlink()
    service = CatalogService(db)
    service.import_knxprod(_CONTENT)
    monkeypatch.setattr(service, "_take_in", lambda *_: pytest.fail("read again"))
    assert service.take_in_store().taken == 0
    assert service.store_taken_in


def test_the_oldest_file_is_taken_over_first(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = db.parent / "knxprod"
    for age, name in ((1, "a"), (3, "b"), (2, "c")):
        file = store / f"{name}.knxprod"
        file.write_text(name, encoding="utf-8")
        os.utime(file, (time.time() - age * 100000,) * 2)
    db.unlink()
    service = CatalogService(db)
    order: list[bytes] = []
    monkeypatch.setattr(
        service, "_take_in", lambda file, _cancel: order.append(file.read_bytes())
    )
    service.take_in_store()
    assert order == [b"b", b"c", b"a", _CONTENT]


def test_damaged_again_while_it_is_filled(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What was taken over before the second damage is taken over once more."""
    db.unlink()
    service = CatalogService(db)

    def damage_afterwards() -> None:
        service.close()
        db.write_bytes(b"no database")

    service.take_in_store(taken_in=damage_afterwards)
    assert len(take_damaged()) == 1
    assert not service.store_taken_in
    assert service.take_in_store().taken == 1
    assert len(service.list_products()) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="Windows renames no open file")
def test_replaced_by_another_editor_while_it_is_filled(db: Path) -> None:
    db.unlink()
    service = CatalogService(db)

    def replace_afterwards() -> None:
        put_aside(db)
        CatalogService(db).close()
        service.close()

    service.take_in_store(taken_in=replace_afterwards)
    assert not service.store_taken_in


def _untouched(db: Path, raw: bytes) -> None:
    assert db.read_bytes() == raw
    assert _names(db) == [db.name]
    assert take_damaged() == []


def test_a_locked_catalog_is_not_taken_for_damaged(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = db.read_bytes()
    service = CatalogService(db)
    service.unusable_text = lambda error: f"told: {error.detail}"
    with closing(sqlite3.connect(db, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(CatalogUnusableError, match="locked"):
            CatalogService(db)
        with pytest.raises(CatalogUnusableError, match=r"^told: database is locked$"):
            service.import_knxprod(_CONTENT, require_catalog=False)
        with pytest.raises(CatalogUnusableError):
            service.list_products()
        with pytest.raises(CatalogUnusableError):
            service.mend()
        other.execute("ROLLBACK")
    assert len(service.list_products()) == 1
    service.close()
    _untouched(db, raw)


@pytest.mark.skipif(
    sys.platform == "win32" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs a file that must not be read",
)
def test_an_unreadable_catalog_is_not_taken_for_damaged(db: Path) -> None:
    raw = db.read_bytes()
    db.chmod(0)
    try:
        with pytest.raises(CatalogUnusableError):
            CatalogService(db)
    finally:
        db.chmod(0o600)
    _untouched(db, raw)


def test_a_folder_in_its_place_is_not_taken_for_damaged(tmp_path: Path) -> None:
    db = tmp_path / "cat.xknxcatalog"
    db.mkdir()
    with pytest.raises(CatalogUnusableError):
        CatalogService(db)
    assert db.is_dir()


def test_a_damaged_catalog_that_cannot_be_renamed_stays(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.write_bytes(b"no database")

    def refuse(_source: Path, _target: Path) -> None:
        raise PermissionError(13, "in use")

    monkeypatch.setattr(damage_module, "_move", refuse)
    with pytest.raises(CatalogUnusableError, match="in use"):
        CatalogService(db)
    _untouched(db, b"no database")


def test_another_service_goes_on_with_the_new_catalog(db: Path) -> None:
    """As the editor and its copy of the project, or two editors."""
    first, second = CatalogService(db), CatalogService(db)
    assert len(second.list_products()) == 1
    first.close()
    second.close()
    raw = db.read_bytes()
    db.write_bytes(raw[:4096] + b"\xa5" * (len(raw) - 4096))
    assert first.list_products() == []
    second.import_knxprod(_CONTENT)
    assert len(first.list_products()) == 1
    # Put aside once, not by both.
    assert len(take_damaged()) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="Windows renames no open file")
def test_another_editor_replaced_the_catalog(db: Path) -> None:
    service = CatalogService(db)
    (product,) = service.list_products()
    # What another process does: this one still has the old file open.
    put_aside(db)
    assert service.delete_product(product.product_ref_id) is None
    assert service.list_products() == []
    service.import_knxprod(_CONTENT)
    with closing(sqlite3.connect(db)) as new:
        assert new.execute("SELECT count(*) FROM hardware_programs").fetchone() != (0,)
    assert take_damaged() == []


def test_nothing_has_the_file_open_when_it_is_renamed(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows would refuse it."""
    services = [CatalogService(db), CatalogService(db)]
    for service in services:
        service.list_products()
    db.write_bytes(b"no database")
    open_connections: list[int] = []

    def renamed(path: Path) -> Path:
        for service in services:
            pool = service._engine.pool  # pyright: ignore[reportPrivateUsage]
            assert isinstance(pool, QueuePool)
            open_connections.append(pool.checkedin() + pool.checkedout())
        return put_aside(path)

    monkeypatch.setattr(service_module, "put_aside", renamed)
    services[0].mend()
    assert open_connections == [0, 0]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows renames no open file")
def test_old_reader_cannot_roll_back_the_replacement_schema(db: Path) -> None:
    service = CatalogService(db)
    service.close()
    raw = db.read_bytes()
    db.write_bytes(raw[:4096] + b"\xa5" * (len(raw) - 4096))
    # A connection in another editor, opened before the rename but not read yet.
    resumed = False
    with closing(sqlite3.connect(db)) as old:

        def read_during_commit(
            connection: Connection, _cursor: object, statement: str, *_: object
        ) -> None:
            nonlocal resumed
            if statement == "BEGIN IMMEDIATE":
                # Spill pages before commit so SQLite has written the journal header.
                connection.exec_driver_sql("PRAGMA cache_size=1")
            # The last insert into the new schema, just before commit.
            if statement.startswith("INSERT INTO catalog_markers"):
                resumed = True
                with suppress(sqlite3.DatabaseError):
                    old.execute("PRAGMA journal_mode=DELETE")

        event.listen(Engine, "after_cursor_execute", read_during_commit)
        try:
            assert service.list_products() == []
        finally:
            event.remove(Engine, "after_cursor_execute", read_during_commit)
    assert resumed
    assert len(take_damaged()) == 1


def test_recovery_does_not_wait_for_parsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "cat.xknxcatalog"
    service = CatalogService(path)
    parsing = threading.Event()
    resume = threading.Event()
    load = upload.load

    def pause(*args: Any, **kwargs: Any) -> Any:
        parsing.set()
        assert resume.wait(60)
        return load(*args, **kwargs)

    monkeypatch.setattr(upload, "load", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(service.import_knxprod_contents, _CONTENT)
        try:
            assert parsing.wait(60)
            connections = service._engine.pool  # pyright: ignore[reportPrivateUsage]
            assert isinstance(connections, QueuePool)
            assert connections.checkedout() == 0
            raw = path.read_bytes()
            path.write_bytes(raw[:4096] + b"\xa5" * (len(raw) - 4096))
            assert service.list_products() == []
            assert len(take_damaged()) == 1
        finally:
            resume.set()
        result.result()
    assert len(service.list_products()) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="Windows uses rename")
def test_recovery_without_hard_links(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unsupported(*_: object) -> None:
        raise PermissionError("hard links unavailable")

    monkeypatch.setattr(os, "link", unsupported)
    db.write_bytes(b"damaged")
    service = CatalogService(db)
    assert service.list_products() == []
    assert not service.store_taken_in
    assert _names(db) == [db.name, db.name + ".damaged"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_replacement_keeps_catalog_permissions(db: Path) -> None:
    db.write_bytes(b"damaged")
    db.chmod(0o640)
    CatalogService(db).close()
    assert db.stat().st_mode & 0o777 == 0o640


def test_another_editor_moved_the_file_first(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def moved(path: Path) -> Path:
        put_aside(path)
        return put_aside(path)

    monkeypatch.setattr(service_module, "put_aside", moved)
    db.write_bytes(b"damaged")
    assert not CatalogService(db).store_taken_in
    assert take_damaged() == []


def test_first_import_while_the_replacement_is_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "cat.xknxcatalog"
    service = CatalogService(path)

    def import_before_rename(db: Path) -> Path:
        service.import_knxprod(_CONTENT)
        service.close()
        return put_aside(db)

    monkeypatch.setattr(service_module, "put_aside", import_before_rename)
    service.mend(unless_replaced_since=0)
    _age(path)
    service.tidy_store()
    assert service.take_in_store().taken == 1
    assert len(service.list_products()) == 1


def test_tidy_removes_only_old_replacement_files(tmp_path: Path) -> None:
    service = CatalogService(tmp_path / "cat.xknxcatalog")
    old = tmp_path / ".xknxcatalog-replacement-old.tmp"
    journal = tmp_path / (old.name + "-journal")
    recent = tmp_path / ".xknxcatalog-replacement-new.tmp"
    unrelated = tmp_path / "other.tmp"
    for file in (old, journal, recent, unrelated):
        file.touch()
        if file != recent:
            os.utime(file, (0, 0))
    service.tidy_store()
    assert not old.exists() and not journal.exists()
    assert recent.exists() and unrelated.exists()


def test_threads_that_find_it_together_replace_it_once(db: Path) -> None:
    service = CatalogService(db)
    service.close()
    raw = db.read_bytes()
    db.write_bytes(raw[:4096] + b"\xa5" * (len(raw) - 4096))
    start = threading.Barrier(8)
    errors: list[Exception] = []

    def read() -> None:
        start.wait()
        try:
            service.list_products()
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=read) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert len(take_damaged()) == 1


def test_damage_the_check_of_the_file_does_not_find(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A text that is no text any more, which SQLite does not look at."""
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("UPDATE hardware SET name = CAST(x'ff41' AS TEXT)")
        con.execute("UPDATE catalog_section_products SET name = CAST(x'ff41' AS TEXT)")
    service = CatalogService(db)
    assert service.list_products() == []
    assert len(take_damaged()) == 1


def test_the_store_is_not_tidied_from_a_damaged_list(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = CatalogService(db)
    service.close()
    raw = db.read_bytes()
    db.write_bytes(raw[:4096] + b"\xa5" * (len(raw) - 4096))
    service.tidy_store()
    assert len(_stored(db)) == 1
    assert len(take_damaged()) == 1


def test_the_whole_file_is_read_only_after_an_error(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        service_module, "is_damaged", lambda _path: pytest.fail("read as a whole")
    )
    service = CatalogService(db)
    service.tidy_store()
    assert len(service.list_products()) == 1


def test_a_table_an_older_version_did_not_have_is_added(db: Path) -> None:
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("DROP TABLE hardware_products")
    service = CatalogService(db)
    service.close()
    with closing(sqlite3.connect(db)) as con:
        assert con.execute("SELECT count(*) FROM hardware_products").fetchone() == (0,)
    assert service.store_taken_in
