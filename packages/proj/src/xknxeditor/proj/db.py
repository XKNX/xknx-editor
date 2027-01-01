"""Engine and storage helpers for a project's SQLite document.

A project *is* a file on disk. No global engine, no in-memory mode: a caller builds one via
:func:`make_engine` and owns its lifetime (:class:`ProjectService` holds one per open project).
:func:`url_for` maps a project path to its SQLAlchemy URL.

Schema changes: ``create_all`` only creates missing *tables*, never adds columns to an existing one.
So when the model gains a column, an already-saved ``.xknx`` would break on the next full-entity
query ("no such column"). :func:`_migrate` closes that gap by additively adding any mapped column
that a pre-existing table is missing (``ALTER TABLE ... ADD COLUMN`` with the column's type and
default). This handles the common additive case automatically; a non-additive change (rename, drop,
type change, data backfill) needs an explicit numbered step keyed off ``PRAGMA user_version``.

A file of a newer version keeps its number, so that every older one can tell (:func:`is_newer`), and
the newer one does not take the file for one it has to convert. The older one still adds the columns
it misses, so a step that moves or drops a column has to look for the column, not only at the number
(as :func:`_rebuild_projects` does).
"""

import contextlib
import json
import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from enum import Enum, auto
from pathlib import Path
from typing import Any, cast

from sqlalchemy import JSON, create_engine, event, inspect, text
from sqlalchemy.engine import URL, Connection, Engine, ExceptionContext, make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.schema import Column

from xknxeditor.proj.models import Base

logger = logging.getLogger(__name__)


class ProjectStorageError(RuntimeError):
    """A project database cannot be created/opened at its location.

    Almost always a **network share** (SMB/CIFS/NFS): a ``.xknx`` project is a live SQLite database,
    and SQLite needs POSIX file locking + journal sidecars that network filesystems do not provide,
    so it fails with "unable to open database file". Also covers read-only or permission-less
    directories. The fix is to keep the project on a local disk.
    """


class WriteProblem(Enum):
    """Why a change cannot be written to the open project's file."""

    MOVED = auto()  # renamed, moved, deleted, or another file is in its place
    READ_ONLY = auto()  # the file or its folder is write-protected
    FULL = auto()  # no space left on the disk
    IN_USE = auto()  # another program holds the file
    FAILED = auto()  # the disk or the connection to it fails
    # The file cannot even be read, as its drive is gone (see ProjectUnreachableError).
    UNREACHABLE = auto()
    CHANGED = auto()  # another editor has changed the project since it was opened
    # The Tool Key a download gave a device has no place any more: another editor has removed the
    # device, or changed its key and the project password.
    KEY_NOT_STORED = auto()


class ProjectWriteError(ProjectStorageError):
    """A change was not written to the open project's file (``problem``: why). Nothing of it is
    kept; the project stays open and can still be read (:meth:`ProjectService.copy_to`)."""

    def __init__(self, problem: WriteProblem, message: str) -> None:
        super().__init__(message)
        self.problem = problem


class ProjectUnreachableError(ProjectWriteError):
    """The open project's file cannot be reached: the drive it is on is gone. Raised by whatever
    needs the file, also by what only reads it. Connecting the drive again is not enough, as the
    open file stays dead: the project has to be opened again."""

    def __init__(self, message: str) -> None:
        super().__init__(WriteProblem.UNREACHABLE, message)


def write_error_text(problem: WriteProblem, path: Path) -> str:
    """The English message of a :class:`ProjectWriteError`."""
    if problem is WriteProblem.UNREACHABLE:
        return (
            f"The project file {path} cannot be reached. Connect its drive again, then open the "
            "project again."
        )
    if problem is WriteProblem.KEY_NOT_STORED:
        return (
            f"The Tool Key the device has now could not be stored in the project file {path}: "
            "during the download, another editor has removed the device, or changed its key and "
            "the project password. Undo this there. Otherwise the device can only be reached "
            "after a factory reset."
        )
    reason = {
        WriteProblem.MOVED: "it was renamed, moved or deleted",
        WriteProblem.READ_ONLY: "the file or its folder is write-protected",
        WriteProblem.FULL: "the disk is full",
        WriteProblem.IN_USE: "another program is using it",
        WriteProblem.FAILED: "the disk reports an error",
        WriteProblem.CHANGED: "another editor has changed the project since it was opened here, "
        "so it has to be opened again",
    }[problem]
    return f"The change was not saved to the project file {path}: {reason}."


# What an edit does before it writes; the other statements but these write.
_READS = ("SELECT", "PRAGMA", "BEGIN")
# SQLite's codes for a file that cannot be read or opened. Which one a missing drive gives depends
# on the system.
_NO_FILE = (sqlite3.SQLITE_IOERR, sqlite3.SQLITE_CANTOPEN)


def _write_problem(
    error: BaseException, statement: str | None, path: Path, *, connecting: bool
) -> WriteProblem | None:
    """Why the database refused to write to its file ``path``, or could not even read it; None for
    any other error. ``connecting``: it failed while the file was opened, for no statement yet."""
    if not isinstance(error, sqlite3.OperationalError):
        return None
    # Missing on an error of Python's sqlite3 module itself.
    code: int = getattr(error, "sqlite_errorcode", sqlite3.SQLITE_ERROR)
    reads = connecting or (
        statement is not None and statement.lstrip().upper().startswith(_READS)
    )
    # A write can be the first to notice that the drive is gone.
    if code & 0xFF in _NO_FILE and (reads or not path.exists()):
        return WriteProblem.UNREACHABLE
    # Else only a locked file also stops reading, which an edit does first.
    if (
        code & 0xFF != sqlite3.SQLITE_BUSY
        and statement is not None
        and statement.lstrip()[:6].upper() == "SELECT"
    ):
        return None
    if code == sqlite3.SQLITE_READONLY_DBMOVED:
        return WriteProblem.MOVED
    # The lower byte is the kind of error, the rest its details.
    return {
        sqlite3.SQLITE_READONLY: WriteProblem.READ_ONLY,
        sqlite3.SQLITE_FULL: WriteProblem.FULL,
        sqlite3.SQLITE_BUSY: WriteProblem.IN_USE,
        sqlite3.SQLITE_IOERR: WriteProblem.FAILED,
        sqlite3.SQLITE_CANTOPEN: WriteProblem.FAILED,
    }.get(code & 0xFF)


def explain_write_errors(
    engine: Engine, path: Path, text: Callable[[WriteProblem, Path], str]
) -> None:
    """Raise a :class:`ProjectWriteError` with the message ``text`` gives, instead of
    SQLAlchemy's error, when a change cannot be written to the project file ``path``, and a
    :class:`ProjectUnreachableError` when the file cannot be reached at all."""

    @event.listens_for(engine, "handle_error")
    def explain(context: ExceptionContext) -> ProjectWriteError | None:  # pyright: ignore[reportUnusedFunction]
        problem = _write_problem(
            context.original_exception,
            context.statement,
            path,
            connecting=context.connection is None,
        )
        if problem is None:
            return None
        if problem is WriteProblem.UNREACHABLE:
            return ProjectUnreachableError(text(problem, path))
        return ProjectWriteError(problem, text(problem, path))


def _sqlite_file(url: str | URL) -> str:
    """The on-disk path of a SQLite URL (for error messages)."""
    return make_url(url).database or str(url)


def _begin_write(conn: Connection) -> None:
    """Begin the transaction of ``conn`` in SQLite as well, before a ``CREATE TABLE``. Python's
    sqlite3 module only begins one before an INSERT, UPDATE or DELETE, so every table would be a
    commit of its own. Each commit waits for the disk several times, which adds up to seconds on an
    SD card. ``IMMEDIATE`` waits for another program that writes to the file."""
    conn.exec_driver_sql("BEGIN IMMEDIATE")


def _create_missing_tables(engine: Engine) -> None:
    """Create the tables the file lacks, all or none. A file that has them all is only read (see
    :func:`_migrate`)."""
    tables = [
        table
        for table in Base.metadata.sorted_tables
        if not table.info.get("created_on_write")
    ]
    present = set(inspect(engine).get_table_names())
    if all(table.name in present for table in tables):
        return
    with engine.begin() as conn:
        _begin_write(conn)
        Base.metadata.create_all(conn, tables=tables)


def ensure_sqlite_writable(path: Path) -> None:
    """Fail fast (with a clear :class:`ProjectStorageError`) if a SQLite DB can't live at ``path``.

    Probes the *actual* capability that matters — creating a database and doing a transactional
    write (which forces a journal + file lock) in ``path``'s directory — with a throwaway file, so
    an unusable location (network share, read-only dir) is caught up front instead of as a raw
    ``OperationalError`` part-way through a long import.
    """
    directory = path.parent
    probe = directory / f".xknx-writeprobe-{os.getpid()}.tmp"
    engine: Engine | None = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        engine = create_engine(url_for(probe))
        with engine.begin() as conn:
            _begin_write(conn)
            conn.execute(text("CREATE TABLE _probe (x INTEGER)"))
            conn.execute(text("INSERT INTO _probe VALUES (1)"))
    except (OperationalError, OSError) as e:
        raise ProjectStorageError(
            f"Cannot create a project database in {directory}. This is usually a network drive "
            "(SMB/NFS) or a read-only folder; KNX project files use SQLite and must be on a local "
            "disk. Choose a local folder and copy the finished file to the share afterwards."
        ) from e
    finally:
        if engine is not None:
            engine.dispose()
        # Best-effort cleanup: the probe (and any journal sidecar) may not exist, and on an
        # unusable location even the unlink can raise (e.g. a non-directory parent) — never let
        # cleanup mask the real error.
        for suffix in ("", "-journal", "-wal", "-shm"):
            with contextlib.suppress(OSError):
                Path(f"{probe}{suffix}").unlink(missing_ok=True)


# Bump when adding a non-additive migration below. Additive column adds are handled generically and
# do not require a bump. Also bump it for a change that an earlier version would damage or lose when
# it edits the file: the user is asked then (see :class:`NewerProject`). Not for each new column or
# kind of step, so that versions next to each other can share a project. Stamped into the file's
# ``PRAGMA user_version`` so future migrations can branch on the highest version that wrote a file.
SCHEMA_VERSION = 6


class NewerProject(ValueError):
    """A newer version of the editor has written the project at ``path``, with something this one
    does not know: what is changed here may damage or lose that."""

    def __init__(self, path: Path) -> None:
        self.path = path
        super().__init__(f"{path} was written by a newer version of the editor")


def is_newer(path: Path) -> bool:
    """Whether the project file at ``path`` was written by a version with a higher
    ``SCHEMA_VERSION``. Only reads the file. False also for one that cannot be read: opening it tells
    why.

    Reads ``PRAGMA user_version`` from the header of the file (bytes 60 to 63), as SQLite cannot
    read a file that is locked, or, without writing to it, one left half written by a crash."""
    try:
        with path.open("rb") as file:
            header = file.read(64)
    except OSError:
        return False
    return (
        len(header) == 64
        and header.startswith(b"SQLite format 3\0")
        and int.from_bytes(header[60:], signed=True) > SCHEMA_VERSION
    )


def _rebuild_projects(engine: Engine) -> None:
    """Version 6: the project's "Last Modified" moves from ``projects`` into a table of its own
    (see ``ProjectTimes``), and the large columns of ``projects`` move behind the others, as in a
    new file: SQLite reads a row from its start, so a column behind them costs reading them too.

    An older editor that opens such a file adds the column again, empty until it changes the
    project; its time is then the newer one.

    SQLite can neither move a column nor drop a table others refer to while it checks foreign
    keys. This is its documented way: the check is off (it can only change outside a transaction)
    while one transaction copies the table and puts the copy in its place."""
    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys = OFF")
        try:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            columns = [
                (name, kind, notnull, default, key)
                for _, name, kind, notnull, default, key in conn.exec_driver_sql(
                    'PRAGMA table_info("projects")'
                )
                if name != "last_modified"
            ]
            columns.sort(key=lambda column: column[1] == "BLOB")
            names = ", ".join(f'"{name}"' for name, *_ in columns)
            definitions = [
                f'"{name}" {kind}'
                + (" NOT NULL" if notnull else "")
                + (f" DEFAULT {default}" if default is not None else "")
                + (" PRIMARY KEY" if key else "")
                for name, kind, notnull, default, key in columns
            ]
            conn.exec_driver_sql(
                "INSERT INTO project_times (project_id, last_modified) "
                "SELECT id, last_modified FROM projects WHERE last_modified != '' "
                "ON CONFLICT (project_id) DO UPDATE SET last_modified = excluded.last_modified"
            )
            conn.exec_driver_sql(
                f"CREATE TABLE projects_new ({', '.join(definitions)})"
            )
            conn.exec_driver_sql(
                f"INSERT INTO projects_new ({names}) "
                f"SELECT {names} FROM projects ORDER BY rowid"
            )
            conn.exec_driver_sql("DROP TABLE projects")
            conn.exec_driver_sql("ALTER TABLE projects_new RENAME TO projects")
            conn.commit()
        finally:
            conn.rollback()
            conn.exec_driver_sql("PRAGMA foreign_keys = ON")
    logger.info("moved the project's last change time into its own table")


def _devices_off_lines(conn: Any) -> bool:
    """Version 5: a device may be on no line (unassigned), so ``devices.segment_id`` loses its
    NOT NULL. SQLite cannot drop a NOT NULL with ALTER TABLE; its documented way for removing
    one is editing the table's stored ``CREATE TABLE`` text (``writable_schema``), which leaves
    every row as it is. Returns whether it was changed."""
    sql = conn.execute(
        text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'devices'")
    ).scalar()
    if not isinstance(sql, str):
        return False
    lines = sql.split("\n")
    changed = False
    for index, line in enumerate(lines):
        if line.strip().startswith("segment_id ") and "NOT NULL" in line:
            lines[index] = line.replace(" NOT NULL", "")
            changed = True
    if not changed:
        return False
    version = conn.execute(text("PRAGMA schema_version")).scalar()
    conn.execute(text("PRAGMA writable_schema = ON"))
    conn.execute(
        text(
            "UPDATE sqlite_master SET sql = :sql WHERE type = 'table' AND name = 'devices'"
        ),
        {"sql": "\n".join(lines)},
    )
    conn.execute(text(f"PRAGMA schema_version = {int(version or 0) + 1}"))
    conn.execute(text("PRAGMA writable_schema = OFF"))
    return True


def _link_space_lines(conn: Any) -> int:
    """Version 4: a space's Current Line, kept as the line's raw ``@Id`` (``default_line``),
    becomes a reference to the line's row (``default_line_id``), and the raw column goes. An id of
    a line the project no longer has is dropped. Returns how many spaces got their line."""
    columns = {row[1] for row in conn.execute(text('PRAGMA table_info("spaces")'))}
    if "default_line" not in columns:
        return 0
    lines: dict[str, int] = {
        source_id: line_id
        for line_id, source_id in conn.execute(
            text("SELECT id, source_id FROM lines WHERE source_id != ''")
        )
    }
    linked = 0
    rows = conn.execute(
        text("SELECT id, default_line FROM spaces WHERE default_line != ''")
    ).all()
    for space_id, raw in rows:
        line_id = lines.get(raw)
        if line_id is None:
            continue
        conn.execute(
            text("UPDATE spaces SET default_line_id = :line WHERE id = :id"),
            {"line": line_id, "id": space_id},
        )
        linked += 1
    conn.execute(text('ALTER TABLE "spaces" DROP COLUMN "default_line"'))
    return linked


def _move_completion_status(conn: Any) -> int:
    """Version 3: the project's and the devices' ``CompletionStatus`` moves from
    ``extra_attributes`` (where the import used to keep it) into its own column. Returns how many
    rows changed."""
    moved = 0
    for table in ("projects", "devices"):
        rows = conn.execute(
            text(
                f'SELECT id, extra_attributes FROM "{table}" '
                "WHERE extra_attributes LIKE '%CompletionStatus%'"
            )
        ).all()
        for row_id, raw in rows:
            loaded: object = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(loaded, dict):
                continue
            attributes = cast(dict[str, object], loaded)
            status = attributes.pop("CompletionStatus", None)
            if not isinstance(status, str):
                continue
            conn.execute(
                text(
                    f'UPDATE "{table}" SET completion_status = :status, '
                    "extra_attributes = :attributes WHERE id = :id"
                ),
                {
                    "status": status,
                    "attributes": json.dumps(attributes) if attributes else None,
                    "id": row_id,
                },
            )
            moved += 1
    return moved


def _merge_duplicate_com_objects(conn: Any) -> int:
    """Version 2: a com object its product references at two places of the parameter tree was
    saved twice. Merge each such pair into the oldest row: it keeps its values and takes the
    other's where it has none, and every group-address link moves onto it (a link both carry stays
    once, sending if either sent). Returns how many rows were removed."""
    groups = conn.execute(
        text(
            "SELECT device_id, ref_id, instance_ref_id, GROUP_CONCAT(id) FROM com_objects "
            "GROUP BY device_id, ref_id, instance_ref_id HAVING COUNT(*) > 1"
        )
    ).all()
    if not groups:
        return 0
    columns = [
        row[1]
        for row in conn.execute(text('PRAGMA table_info("com_objects")'))
        if row[1] not in ("id", "device_id", "ref_id", "instance_ref_id")
    ]
    removed = 0
    for _device, _ref, _instance, ids in groups:
        keep, *others = sorted(int(i) for i in str(ids).split(","))
        for other in others:
            for column in columns:
                conn.execute(
                    text(
                        f'UPDATE com_objects SET "{column}" = (SELECT "{column}" FROM com_objects '
                        f'WHERE id = :other) WHERE id = :keep AND "{column}" IS NULL'
                    ),
                    {"keep": keep, "other": other},
                )
            for link_id, ga_id, sending in conn.execute(
                text(
                    "SELECT id, group_address_id, is_sending FROM com_object_links "
                    "WHERE com_object_id = :other"
                ),
                {"other": other},
            ).all():
                kept = conn.execute(
                    text(
                        "SELECT id FROM com_object_links "
                        "WHERE com_object_id = :keep AND group_address_id = :ga"
                    ),
                    {"keep": keep, "ga": ga_id},
                ).first()
                if kept is None:
                    conn.execute(
                        text(
                            "UPDATE com_object_links SET com_object_id = :keep WHERE id = :id"
                        ),
                        {"keep": keep, "id": link_id},
                    )
                else:
                    if sending:
                        conn.execute(
                            text(
                                "UPDATE com_object_links SET is_sending = 1 WHERE id = :id"
                            ),
                            {"id": kept[0]},
                        )
                    conn.execute(
                        text("DELETE FROM com_object_links WHERE id = :id"),
                        {"id": link_id},
                    )
            conn.execute(text("DELETE FROM com_objects WHERE id = :id"), {"id": other})
            removed += 1
    return removed


def url_for(path: Path) -> URL:
    """SQLAlchemy URL for a project file at ``path``. Not made as text, where ``%20`` means a
    space and ``?`` ends the path."""
    return URL.create("sqlite", database=str(path))


def _json_default(default: Any) -> str:
    """Serialize a JSON column's model default to a literal (``[]`` for ``default=list`` etc.).

    Handles a scalar default arg and a zero-arg factory (``list``/``dict``); anything unexpected
    falls back to JSON ``null``.
    """
    value: Any = None
    if default is not None:
        arg = getattr(default, "arg", None)
        if getattr(default, "is_callable", False) and callable(arg):
            # SQLAlchemy wraps a plain factory (``list``/``dict``) to take an ExecutionContext, so
            # try the zero-arg form first, then pass a dummy context.
            for call in (lambda: arg(), lambda: arg(None)):
                try:
                    value = call()
                    break
                except TypeError:
                    continue
        elif getattr(default, "is_scalar", False):
            value = arg
    try:
        return json.dumps(value)
    except (TypeError, ValueError):
        return "null"


def _column_ddl(column: Column[Any], dialect: Any) -> str:
    """``ALTER TABLE ADD COLUMN`` body for ``column`` (type + NOT NULL + DEFAULT).

    SQLite requires a literal DEFAULT when adding a NOT NULL column, so a scalar model default is
    rendered; NOT NULL columns without one fall back to a type-appropriate empty value.
    """
    type_sql = column.type.compile(dialect)
    default = column.default
    literal: str | None = None
    is_json = isinstance(column.type, JSON)
    if is_json:
        # A JSON column must default to valid JSON: '' would crash json.loads on read. Render the
        # model default (scalar value or the result of a zero-arg factory like ``list``/``dict``),
        # falling back to JSON null.
        literal = "'" + _json_default(default).replace("'", "''") + "'"
    elif default is not None and getattr(default, "is_scalar", False):
        arg: object = getattr(default, "arg", None)
        if isinstance(arg, bool):
            literal = "1" if arg else "0"
        elif isinstance(arg, (int, float)):
            literal = str(arg)
        else:
            literal = "'" + str(arg).replace("'", "''") + "'"
    parts = [f'"{column.name}"', type_sql]
    if not column.nullable:
        if literal is None:
            # NOT NULL with no scalar default: pick a safe empty value by type family.
            literal = (
                "0" if "INT" in type_sql.upper() or "BOOL" in type_sql.upper() else "''"
            )
        parts.append("NOT NULL")
    if literal is not None:
        parts.append(f"DEFAULT {literal}")
    return " ".join(parts)


def _migrate(engine: Engine) -> None:
    """Additively add any mapped column missing from a pre-existing table, then stamp the version.

    Opening a project must not take a write lock when nothing has to change. A bare
    ``PRAGMA user_version`` write escalates to an EXCLUSIVE lock on the database header, and the
    export path opens a second engine on the *live* working-copy file while the UI reads it every
    frame -- an unconditional stamp there raised ``database is locked`` straight out of the render
    loop (no ``busy_timeout``, so a contending read fails instead of waiting). So the version is
    stamped only when the stored one is lower; an already-current database stays read-only and never
    contends with concurrent readers.
    """
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    added: list[str] = []
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in tables:
                continue  # create_all just made it fresh with every column
            have = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in have:
                    continue
                conn.execute(
                    text(
                        f'ALTER TABLE "{table.name}" '
                        f"ADD COLUMN {_column_ddl(column, engine.dialect)}"
                    )
                )
                added.append(f"{table.name}.{column.name}")
        current = conn.execute(text("PRAGMA user_version")).scalar()
        if (current or 0) < 2 and "com_objects" in tables:
            merged = _merge_duplicate_com_objects(conn)
            if merged:
                logger.info("merged %d duplicate com-object rows", merged)
        if (current or 0) < 3 and {"projects", "devices"} <= tables:
            moved = _move_completion_status(conn)
            if moved:
                logger.info("moved the completion status of %d rows", moved)
        if (current or 0) < 4 and {"spaces", "lines"} <= tables:
            linked = _link_space_lines(conn)
            if linked:
                logger.info("linked the current line of %d spaces", linked)
        if (current or 0) < 5 and "devices" in tables and _devices_off_lines(conn):
            logger.info("devices may be on no line now")
        if (current or 0) < SCHEMA_VERSION:
            conn.execute(text(f"PRAGMA user_version = {SCHEMA_VERSION}"))
        if added or (current or 0) < SCHEMA_VERSION:
            logger.debug(
                "migrated project db (write lock taken): added=%s user_version=%s->%s",
                added or "none",
                current,
                max(current or 0, SCHEMA_VERSION),
            )
    # After the missing columns were added, so they are placed before the large ones too.
    if "projects" in tables and any(
        column["name"] == "last_modified"
        for column in inspector.get_columns("projects")
    ):
        _rebuild_projects(engine)


class _FrameDbProfiler:
    """Dev-only watchdog for uncached per-frame DB reads.

    In the immediate-mode GUI a panel's ``render()`` runs ~60x/s; a DB read there that is not cached
    by revision becomes a 60 Hz SQLite query + ORM rebuild that pins the CPU and keeps the app off
    idling. This profiler counts queries issued on the *render thread* and, when the project has not
    changed across several consecutive frames yet queries keep firing, returns a one-off warning that
    names the offending statements. Off unless ``XKNX_DEBUG_DB_FRAMES=1``; adds no cost otherwise.
    """

    # Consecutive no-change frames with queries before we warn: a legitimate lazy cache miss touches
    # the DB for a single frame, an uncached per-frame read touches it every frame (streak grows).
    _THRESHOLD = 3

    def __init__(self) -> None:
        self.enabled = os.environ.get("XKNX_DEBUG_DB_FRAMES") == "1"
        self._render_thread: int | None = None
        self._count = 0
        self._stmts: set[str] = set()
        self._last_revision: int | None = None
        self._streak = 0

    def note(self, statement: str) -> None:
        """Record a query. Ignores queries off the render thread (background import/IO), so only
        per-frame reads that actually stall the UI are counted."""
        if self._render_thread is None or threading.get_ident() != self._render_thread:
            return
        self._count += 1
        if len(self._stmts) < 8:
            self._stmts.add(statement.split("\n", 1)[0][:80])

    def end_frame(self, revision: int) -> str | None:
        """Close the current frame (call once per rendered frame from the render thread). Returns a
        warning string the first time a query-without-change streak crosses the threshold, else None."""
        self._render_thread = threading.get_ident()
        msg: str | None = None
        if self._count > 0 and revision == self._last_revision:
            self._streak += 1
            if self._streak == self._THRESHOLD:
                stmts = "; ".join(sorted(self._stmts))
                msg = (
                    f"{self._count} DB query/queries per frame with no project change over "
                    f"{self._THRESHOLD} frames (uncached read in a panel render?): {stmts}"
                )
        else:
            self._streak = 0
        self._last_revision = revision
        self._count = 0
        self._stmts.clear()
        return msg


frame_db_profiler = _FrameDbProfiler()


def make_engine(url: str | URL) -> Engine:
    """Build a configured SQLAlchemy engine (SQLite pragmas + schema auto-create/migrate).

    The caller owns it. Existing files are migrated additively to the current model (see module doc).
    """
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False},
        # The values of a statement are in the text of its error otherwise, which goes to the log:
        # keys and passwords among them.
        hide_parameters=True,
    )

    @event.listens_for(engine, "connect")
    def set_pragmas(dbapi_conn: Any, _: Any) -> None:  # pyright: ignore[reportUnusedFunction]
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=DELETE")
        cursor.execute("PRAGMA foreign_keys=ON")
        # Overwrite deleted content with zeros, so a secret replaced by its encrypted form (see
        # core.project_secrets) leaves no readable copy in the file's free pages.
        cursor.execute("PRAGMA secure_delete=ON")
        cursor.close()

    if frame_db_profiler.enabled:

        @event.listens_for(engine, "after_cursor_execute")
        def _count_query(  # pyright: ignore[reportUnusedFunction]
            _conn: Any,
            _cursor: Any,
            statement: str,
            _params: Any,
            _context: Any,
            _executemany: bool,
        ) -> None:
            frame_db_profiler.note(statement)

    # These are the first DB writes; on a network share (SMB/NFS) or a read-only dir
    # SQLite fails here with "unable to open database file". Translate that into a clear, typed
    # error for every caller (create/open/import) instead of a raw OperationalError stacktrace.
    try:
        _create_missing_tables(engine)
        _migrate(engine)
    except OperationalError as e:
        engine.dispose()
        file = Path(_sqlite_file(url))
        if file.is_file() and not os.access(file, os.W_OK):
            raise ProjectStorageError(
                f"The project file {file} is write-protected and has to be updated for this "
                "version of the editor. Remove the write protection or open a copy of the file."
            ) from e
        raise ProjectStorageError(
            f"Cannot open the project database {_sqlite_file(url)}. This is usually a network drive "
            "(SMB/NFS) or a read-only folder; KNX project files use SQLite and must be on a local "
            "disk."
        ) from e
    except Exception:
        # E.g. not a database: a connection left open keeps the file from being deleted on Windows.
        engine.dispose()
        raise
    return engine
