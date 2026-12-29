"""The product files behind a file the user gives: the file itself, or the ones inside a ZIP, as
manufacturers hand them out (a ``.knxprod`` with a manual beside it)."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from xknxeditor.prod.errors import ArchiveError, NotAProductFile
from xknxeditor.prod.openknx import NO_PRODUCT_IN_ZIP, is_openknx_release
from xknxeditor.prod.vd import holds_vd_dump, is_vd_file, open_zip
from xknxeditor.prod.vd.archive import UNREADABLE_ENTRY, read_entry

# The limits for the product files of a ZIP are the ones for product archives of RCP devices.
from xknxeditor.vendor.rcp.importer import MAX_EXPANDED, MAX_FILES, MAX_INPUT

_ZIP = b"PK"


class ZipProblem(Enum):
    """Why a file inside a ZIP is not imported; the value is the text for logs and MCP."""

    PROJECT = (
        "this is an ETS project, not a product file: unpack it and open it as a project"
    )
    NESTED = "a ZIP inside a ZIP is not read: unpack the outer one first"
    TOO_LARGE = "the file is too large to be unpacked here"
    PASSWORD = "the ZIP is protected with a password: unpack it first"


class ZipContentError(ArchiveError):
    """A file inside a ZIP that is not imported because of ``problem``."""

    def __init__(self, problem: ZipProblem) -> None:
        super().__init__(problem.value)
        self.problem = problem


@dataclass(frozen=True)
class ProductFile:
    """A file to import: ``source`` (a file, or the content of one) itself, or its entry with the
    index ``entry`` when it is a ZIP with product files. Only :meth:`read_bytes` reads it."""

    name: str
    """For the user: the file, and after a colon its place inside the ZIP."""
    source: Path | bytes
    entry: int | None = None

    @property
    def in_zip(self) -> bool:
        return self.entry is not None

    def read_bytes(self) -> bytes:
        """The content. ``ZipContentError`` or ``ArchiveError`` when it cannot be taken out of its
        ZIP; no more than the limit is unpacked."""
        if self.entry is None:
            if isinstance(self.source, bytes):
                return self.source
            return self.source.read_bytes()
        with _opened(self.source) as archive:
            info = archive.infolist()[self.entry]
            problem = _problem(info)
            if problem is not None:
                raise ZipContentError(problem)
            try:
                return read_entry(archive, info)
            except UNREADABLE_ENTRY as e:
                raise ArchiveError(f"The file in the ZIP is damaged: {e}") from e


def product_files(source: Path | bytes, name: str) -> list[ProductFile]:
    """What to import of ``source``, which the user knows as ``name``: itself, or, when it is a
    ZIP with product files, each of them. Projects and other ZIPs with products inside are listed
    too: reading them says why they are not imported.

    Only the list of its entries is read of a ZIP (and what tells an OpenKNX release or a ZIP with
    products among them). One that is no product file and has none inside is a
    ``NotAProductFile``."""
    whole = [ProductFile(name, source)]
    if not _is_zip(source):
        return whole
    with _opened(source) as archive:
        names = archive.namelist()
        if (
            "knx_master.xml" in names
            or is_openknx_release(archive)
            or holds_vd_dump([n for n in names if _suffix(n) == ".vd_"])
        ):
            return whole
        entries = _entries(archive)
        products = [i for i, info in entries if _is_product_name(info.filename)]
        inside = [
            i
            for i, info in entries
            if _is_product_name(info.filename)
            or _suffix(info.filename) == ".knxproj"
            or (_suffix(info.filename) == ".zip" and _may_hold_products(archive, info))
        ]
        if not inside:
            # Other names of a table dump end with "_" too, and a content.xml that leads nowhere
            # is told as a release that is not complete. With product files beside them they are
            # documents (setup.ex_).
            if holds_vd_dump(names) or any(
                _path(n).rpartition("/")[2] == "content.xml" for n in names
            ):
                return whole
            raise NotAProductFile(NO_PRODUCT_IN_ZIP)
        infos = archive.infolist()
        if (
            len(inside) > MAX_FILES
            or sum(infos[i].file_size for i in products) > MAX_EXPANDED
        ):
            raise ZipContentError(ZipProblem.TOO_LARGE)
        return [
            ProductFile(f"{name}: {_path(infos[i].filename)}", source, i)
            for i in inside
        ]


def _is_zip(source: Path | bytes) -> bool:
    if isinstance(source, bytes):
        return source.startswith(_ZIP)
    with source.open("rb") as file:
        return file.read(len(_ZIP)) == _ZIP


@contextmanager
def _opened(source: Path | bytes) -> Generator[zipfile.ZipFile]:
    try:
        archive = zipfile.ZipFile(
            io.BytesIO(source) if isinstance(source, bytes) else source
        )
    except zipfile.BadZipFile:
        # Some product databases keep their central directory where zipfile does not look.
        try:
            archive = open_zip(
                source if isinstance(source, bytes) else source.read_bytes()
            )
        except zipfile.BadZipFile as e:
            raise ArchiveError(f"Invalid ZIP archive: {e}") from e
    with archive:
        yield archive


def _path(name: str) -> str:
    """The name of an entry with "/", also from a Windows tool that writes "\\"."""
    return name.replace("\\", "/")


def _suffix(name: str) -> str:
    return Path(_path(name)).suffix.lower()


def _is_product_name(name: str) -> bool:
    return _suffix(name) == ".knxprod" or is_vd_file(name)


def _entries(archive: zipfile.ZipFile) -> list[tuple[int, zipfile.ZipInfo]]:
    """The files of ``archive`` with their index, without the ones macOS adds for its attributes
    (``__MACOSX/._name``)."""
    return [
        (index, info)
        for index, info in enumerate(archive.infolist())
        if not info.is_dir()
        and not _path(info.filename).startswith("__MACOSX/")
        and not _path(info.filename).rpartition("/")[2].startswith("._")
    ]


def _may_hold_products(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bool:
    """Whether the ZIP ``info`` inside ``archive`` has a product, or cannot be looked into. It is
    read in passes, not kept in memory."""
    if _problem(info, nested=False) is not None:
        return True
    try:
        with archive.open(info) as file, zipfile.ZipFile(file) as inner:
            products = any(
                _is_product_name(entry.filename) for _, entry in _entries(inner)
            )
            return (
                products
                or "knx_master.xml" in inner.namelist()
                or is_openknx_release(inner)
            )
    except UNREADABLE_ENTRY:
        return False


def _problem(info: zipfile.ZipInfo, *, nested: bool = True) -> ZipProblem | None:
    """Why the entry ``info`` is not unpacked."""
    if _suffix(info.filename) == ".knxproj":
        return ZipProblem.PROJECT
    if nested and _suffix(info.filename) == ".zip":
        return ZipProblem.NESTED
    if info.flag_bits & 0x1:
        return ZipProblem.PASSWORD
    if info.file_size > MAX_INPUT:
        return ZipProblem.TOO_LARGE
    return None
