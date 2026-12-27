"""SQLite engine factory and storage-path helpers for the catalog."""

import os
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import URL, Connection, Engine
from sqlalchemy.exc import OperationalError

from xknxeditor.catalog.models import Base, CatalogMarker

_PACKAGE_DIR = Path(__file__).parents[3]

# Marks a catalog that does not have the products of all stored files yet (see create_schema).
STORE_NOT_TAKEN_IN = "store-not-taken-in"


def url_for(path: Path) -> URL:
    """SQLAlchemy URL for a catalog file at ``path``. Not made as text, where ``%20`` means a
    space and ``?`` ends the path."""
    return URL.create("sqlite", database=str(path))


def default_db_url() -> str:
    """Return the DB URL from ``DATABASE_URL`` or fall back to ``data/catalog.db``."""
    fallback = _PACKAGE_DIR / "data" / "catalog.db"
    return os.getenv("DATABASE_URL", str(url_for(fallback)))


def knxprod_dir_path(db_path: Path) -> Path:
    """Sibling ``knxprod/`` directory for uploaded archives, whether it exists or not."""
    return db_path.parent / "knxprod"


def knxprod_dir_for(db_path: Path) -> Path:
    """Sibling ``knxprod/`` directory for uploaded archives, created on demand."""
    dest = knxprod_dir_path(db_path)
    dest.mkdir(parents=True, exist_ok=True)
    return dest


def open_engine(url: str | URL) -> Engine:
    """Build a SQLAlchemy engine with SQLite pragmas, without looking at the database yet."""
    engine = create_engine(url, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def set_pragmas(dbapi_conn: Any, _: Any) -> None:  # pyright: ignore[reportUnusedFunction]
        try:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=DELETE")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
        except BaseException:
            # The pool never gets it: open, it would keep a damaged file from being renamed.
            dbapi_conn.close()
            raise

    return engine


def make_engine(url: str | URL) -> Engine:
    """Build a SQLAlchemy engine with SQLite pragmas and auto-schema. Caller owns the engine."""
    engine = open_engine(url)
    create_schema(engine)
    return engine


def create_schema(engine: Engine) -> None:
    """Create the tables the database lacks.

    A new database beside product files that are stored already (its own was damaged or deleted)
    is marked with ``STORE_NOT_TAKEN_IN`` in the same transaction: nothing refers to the files
    yet, and without the mark they would be removed as unused."""
    # create_all(checkfirst=True) normally skips existing tables, but on a database left in an
    # inconsistent state by a previous hard crash (the table exists yet the has_table probe misses
    # it — observed on Windows via x64 emulation) it still emits CREATE TABLE and fails with
    # "table ... already exists". The schema is genuinely present, so treat that as a no-op: the
    # catalog is a rebuildable cache and reusing the existing tables is correct and idempotent.
    try:
        with engine.begin() as connection:
            existing = _tables(connection)
            if existing.issuperset(Base.metadata.tables):
                return
            # Python's sqlite3 begins no transaction for CREATE TABLE.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            # Another editor may have been quicker.
            new = not _tables(connection)
            Base.metadata.create_all(connection)
            if new:
                mark_stored_files(connection)
    except OperationalError as exc:
        if "already exists" not in str(exc.orig):
            raise


def _tables(connection: Connection) -> set[str]:
    found = connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    )
    return set(found.scalars())


def mark_stored_files(connection: Connection) -> None:
    """Keep stored products safe until the new catalog has taken them in."""
    database = connection.engine.url.database
    if not database or database == ":memory:":
        return
    if any(knxprod_dir_path(Path(database)).glob("*.knxprod")):
        connection.execute(
            insert(CatalogMarker)
            .values(name=STORE_NOT_TAKEN_IN)
            .on_conflict_do_nothing()
        )
