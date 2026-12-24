"""Turn a ``.vd*`` product database into ``.knxprod`` bytes for the loader."""

from __future__ import annotations

import io
import logging
import re
import zipfile
from dataclasses import replace
from typing import TYPE_CHECKING
from xml.parsers.expat import ExpatError

from xknxeditor.prod.errors import ArchiveError, check_cancelled

from .archive import read_dump
from .convert import Conversion, ConversionError, convert_database
from .database import Database
from .signing import sign
from .upgrade import upgrade

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from .left_out import LeftOut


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
_FINGERPRINT = re.compile(r"(_A-[0-9A-F]{4}-[0-9A-F]{2}-)[0-9A-F]{4}")
_MAX_LOGGED = 200
_PROGRAM_FAILED = "ApplicationProgramConversionFailed"


def _log(done: Conversion) -> None:
    """Log every part the conversion left out, then what else it noticed, the first ones of very
    many."""
    left_out = [message for message, _part in done.left_out]
    for message in left_out:
        _LOGGER.warning("Converting a product database: %s", message)
    told = set(left_out)
    messages = [m for m in done.errors + done.warnings if m not in told]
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


def _with_signed_ids(part: LeftOut, files: dict[str, bytes]) -> LeftOut:
    """``part`` with the hardware program ids of its products as in the signed ``files``: they
    hold the fingerprints of the programs."""
    if not any(p.hardware2program_ref_id for p in part.products):
        return part
    signed = {
        _FINGERPRINT.sub(r"\g<1>0000", program): program
        for name in files
        if _PROGRAM_FILE.fullmatch(name)
        for program in [name.rpartition("/")[2].removesuffix(".xml")]
    }

    def with_signed_id(ref: str | None) -> str | None:
        if ref is None:
            return None
        hardware, mark, programs = ref.rpartition("_HP")
        for unsigned, program in signed.items():
            if program[:6] == hardware[:6]:
                programs = programs.replace(unsigned[8:], program[8:])
        return hardware + mark + programs

    return replace(
        part,
        products=tuple(
            replace(
                p, hardware2program_ref_id=with_signed_id(p.hardware2program_ref_id)
            )
            for p in part.products
        ),
    )


def vd_to_knxprod(
    source: str | Path | bytes,
    master_xml: bytes,
    *,
    passwords: Sequence[bytes] | None = None,
    opened: Callable[[bytes], None] | None = None,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
    left_out: Callable[[LeftOut], None] | None = None,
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
    baggage files that cannot be converted are left out and logged with the reason; ``left_out`` is
    called with each of them once the conversion is done.
    """
    db = Database.from_dump(
        read_dump(source, passwords=passwords, opened=opened, cancel=cancel)
    )
    check_cancelled(cancel)
    try:
        upgrade(db)
        done = convert_database(db, master_xml, cancel=cancel, progress=progress)
        _log(done)
        _refuse_without_programs(done.files, done.errors)
        files = sign(done.files, cancel=cancel)
    except _CANNOT_CONVERT as e:
        reason = str(e) if isinstance(e, ConversionError | ValueError) else repr(e)
        raise ArchiveError(f"The product database cannot be converted: {reason}") from e
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("knx_master.xml", master_xml)
        for name, content in files.items():
            zf.writestr(name, content)
    if left_out is not None:
        for _message, part in done.left_out:
            left_out(_with_signed_ids(part, files))
    return buffer.getvalue()
