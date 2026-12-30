"""Where the product file of a hardware program is now.

The catalog stores the absolute path of each product file. A data folder moved to another computer
or user keeps those paths, while the files are in the ``knxprod`` folder next to the catalog. The
paths are resolved when they are read and the database stays as it is, so an older editor can still
open the catalog. (On a catalog moved from Windows to another system it removes the product files
at its start, as it did before: see ``tidy_store``.)"""

from __future__ import annotations

import os
import re
import zipfile
from pathlib import Path, PureWindowsPath

from sqlalchemy import select
from sqlalchemy.orm import Session

from xknxeditor.catalog.db import knxprod_dir_path
from xknxeditor.catalog.models import HardwareProgram, ProductFile

# The store names a file by the SHA3-256 of its content, so the same name is the same content.
_CONTENT_NAME = re.compile(r"[0-9a-f]{64}\.knxprod")
# The ending of the empty file next to a stored file that is product data a project carried. Kept
# there and not in the database, so that it is still known when the database is made again.
PROJECT_MARK = ".project"


def stored_name(stored: str) -> str:
    """The file name of a stored path, which may have been written on another system."""
    return PureWindowsPath(stored).name  # splits at "/" and "\"


def resolve_stored(stored: str, store: Path) -> str:
    """The product file a stored path means: the one of the same content in ``store``, when there
    is one, else the path as it is stored (also for a file kept elsewhere under its own name).

    A file in ``store`` that is no complete archive (a copy cut short) does not count, unless the
    path already names it."""
    name = stored_name(stored)
    if _CONTENT_NAME.fullmatch(name) is None:
        return stored
    own = str(store / name)
    return own if own == stored or zipfile.is_zipfile(own) else stored


def is_available(stored: str, store: Path) -> bool:
    """Whether the product file a stored path means is there. A folder that must not be read
    (of another user) counts as missing."""
    return os.path.exists(resolve_stored(stored, store))


def mark_project_file(path: Path) -> None:
    """Note that the stored file ``path`` came with a project."""
    path.with_suffix(PROJECT_MARK).touch()


def unmark_project_file(path: Path) -> None:
    """Forget that the stored file ``path`` came with a project."""
    path.with_suffix(PROJECT_MARK).unlink(missing_ok=True)


def is_project_file(path: Path) -> bool:
    """Whether the stored file ``path`` came with a project."""
    return path.with_suffix(PROJECT_MARK).exists()


def project_files(store: Path) -> set[str]:
    """The names of the files in ``store`` that came with a project."""
    return {
        mark.with_suffix(".knxprod").name for mark in store.glob(f"*{PROJECT_MARK}")
    }


def stored_paths(db: Session) -> set[str]:
    """The path of every product file the catalog refers to, as it is stored: those of the
    hardware programs and those of the products."""
    return {
        *db.scalars(select(HardwareProgram.knxprod_path).distinct()),
        *db.scalars(select(ProductFile.knxprod_path).distinct()),
    }


def store_dir(db: Session) -> Path | None:
    """The store of the catalog ``db`` reads, next to its database (``None``: in memory)."""
    database = db.get_bind().engine.url.database
    return knxprod_dir_path(Path(database)) if database else None


def product_file(db: Session, stored: str) -> str:
    """:func:`resolve_stored` with the store of the catalog ``db`` reads."""
    store = store_dir(db)
    return stored if store is None else resolve_stored(stored, store)
