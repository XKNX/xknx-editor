"""Product files a project archive brought damaged: found on import, named by the export.

An import copies the product files as they are stored (see :mod:`zip_copy`) and keeps a damaged one
too: without it the manufacturer's signature would not fit, and an export would lack a file without
anyone knowing."""

from __future__ import annotations

import io
import lzma
import zipfile
import zlib
from collections.abc import Iterable
from typing import TYPE_CHECKING

from xknxeditor.proj.core.packed_members import PackedMembers

if TYPE_CHECKING:
    from xknxeditor.proj.models import Project

# How much of a file is unpacked at a time.
_CHUNK = 1024 * 1024
# What reading a file raises that is not whole, by where the damage is and how it is packed (a
# RuntimeError when the file seems to be encrypted or packed in an unknown way).
_DAMAGED = (
    zipfile.BadZipFile,
    zlib.error,
    lzma.LZMAError,
    EOFError,
    OSError,
    RuntimeError,
)
# How many files an error names.
_NAMED = 5


class DamagedProductFiles(ValueError):
    """Product files of the project were damaged in the file it was imported from, so it cannot be
    exported; ``files`` are their names in that archive."""

    def __init__(self, files: list[str]) -> None:
        self.files = files
        more = len(files) - _NAMED
        super().__init__(
            "nothing was exported: product files were already damaged in the file this project "
            f"was imported from: {', '.join(files[:_NAMED])}"
            f"{f' and {more} more' if more > 0 else ''}. Import the project again from an "
            "undamaged copy of that file"
        )


def damaged_members(archive: zipfile.ZipFile, names: Iterable[str]) -> list[str]:
    """Those of the files ``names`` of ``archive`` that cannot be read or do not have their
    checksum. Each is unpacked piece by piece, never as a whole."""
    damaged: list[str] = []
    for name in names:
        try:
            with archive.open(name) as file:
                while file.read(_CHUNK):
                    pass
        except _DAMAGED:
            damaged.append(name)
    return damaged


def damaged_files(blob: bytes) -> list[str]:
    """The damaged files of the ZIP ``blob`` (see :func:`damaged_members`)."""
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        return damaged_members(archive, archive.namelist())


def imported_members(project: Project, *, folders: bool = False) -> PackedMembers:
    """The product files the project was imported with (empty for none), with ``folders`` also
    their folders; :class:`DamagedProductFiles` when one of them is damaged."""
    blob = project.imported_product_members
    try:
        return PackedMembers.of_blob(blob, folders=folders)
    except _DAMAGED as exc:
        files = damaged_files(blob) if blob else []
        if not files:
            raise
        raise DamagedProductFiles(files) from exc
