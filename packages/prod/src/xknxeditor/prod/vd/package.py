"""Turn a ``.vd*`` product database into ``.knxprod`` bytes for the loader."""

from __future__ import annotations

import io
import logging
import re
import zipfile
from typing import TYPE_CHECKING
from xml.parsers.expat import ExpatError

from xknxeditor.prod.errors import ArchiveError, check_cancelled

from .archive import read_dump
from .convert import ConversionError, convert_with_report
from .database import Database
from .signing import sign
from .upgrade import upgrade

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable, Sequence
    from pathlib import Path


_LOGGER = logging.getLogger(__name__)

# What rows and values that do not fit together raise in the conversion and the signing.
_CANNOT_CONVERT = (
    ConversionError,
    ArithmeticError,
    AssertionError,
    AttributeError,
    ExpatError,
    LookupError,
    RecursionError,
    TypeError,
    ValueError,
)
_PROGRAM_FILE = re.compile(r"M-[0-9A-F]{4}/M-[0-9A-F]{4}_A-[^/]*\.xml")
_MAX_LOGGED = 200
_PROGRAM_FAILED = "ApplicationProgramConversionFailed"


def _log(messages: list[str]) -> None:
    """Log what the conversion left out or changed, the first ones of very many."""
    for message in messages[:_MAX_LOGGED]:
        _LOGGER.warning("Converting a product database: %s", message)
    if len(messages) > _MAX_LOGGED:
        _LOGGER.warning(
            "Converting a product database: %d more messages",
            len(messages) - _MAX_LOGGED,
        )


def _refuse_without_programs(files: dict[str, bytes], errors: list[str]) -> None:
    """Raise :class:`ArchiveError` with the first reason when every application program of the
    database failed: its products would be imported without any."""
    failed = [e for e in errors if e.startswith(_PROGRAM_FAILED)]
    if failed and not any(_PROGRAM_FILE.fullmatch(name) for name in files):
        raise ArchiveError(
            f"No application program of the product database can be converted: {failed[0]}"
        )


def vd_to_knxprod(
    source: str | Path | bytes,
    master_xml: bytes,
    *,
    passwords: Sequence[bytes] | None = None,
    opened: Callable[[bytes], None] | None = None,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> bytes:
    """Convert a ``.vd1`` … ``.vd5`` file (path or bytes) into an in-memory ``.knxprod``.

    The database is brought to the newest schema, converted to the XML product data (catalog,
    hardware, application programs, translations, baggages) and signed with the content hashes the
    ids carry. ``master_xml`` is the ``knx_master.xml`` the conversion reads (manufacturers,
    languages, mask versions, datapoint types) and the package ships. ``opened`` is
    called with the one of the ``passwords`` that opened the file. ``progress`` is called with
    the application programs converted so far and their number; setting ``cancel`` stops the
    conversion with :class:`~xknxeditor.prod.errors.ImportCancelled`.

    A database that is damaged or that the conversion cannot read is an
    :class:`~xknxeditor.prod.errors.ArchiveError` with the reason. Single application programs and
    baggage files that cannot be converted are left out and logged with the reason.
    """
    db = Database.from_dump(
        read_dump(source, passwords=passwords, opened=opened, cancel=cancel)
    )
    check_cancelled(cancel)
    try:
        upgrade(db)
        unsigned, warnings, errors = convert_with_report(
            db, master_xml, cancel=cancel, progress=progress
        )
        _log(errors + warnings)
        _refuse_without_programs(unsigned, errors)
        files = sign(unsigned, cancel=cancel)
    except _CANNOT_CONVERT as e:
        reason = str(e) if isinstance(e, ConversionError | ValueError) else repr(e)
        raise ArchiveError(f"The product database cannot be converted: {reason}") from e
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("knx_master.xml", master_xml)
        for name, content in files.items():
            zf.writestr(name, content)
    return buffer.getvalue()
