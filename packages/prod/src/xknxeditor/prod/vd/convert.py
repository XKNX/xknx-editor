"""Convert a product database in the newest schema to the XML files of a product package.

The order follows the converter: baggages, application programs, hardware (products and
Hardware2Program), catalog. Ids carry the unsigned fingerprint ``0000``; hashes and signatures
are added by :mod:`.signing`.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from xknxeditor.prod.errors import check_cancelled

from .application import AppConverter
from .baggage import convert_baggages
from .catalog import convert_catalog
from .context import Context, ConversionError
from .hardware import convert_hardware, registration_info
from .left_out import LeftOut, ProductWithoutProgram, reason_text
from .master import MasterData
from .optimized import add_ex_factory_images
from .text import from_db
from .xmlout import document, serialize

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable

    from .database import Database, Row
    from .dump import Value

__all__ = [
    "Conversion",
    "ConversionError",
    "convert",
    "convert_database",
    "convert_with_report",
]


@dataclass(slots=True)
class Conversion:
    """The unsigned package files of a database, and what the conversion has to say."""

    files: dict[str, bytes]
    warnings: list[str]
    errors: list[str]
    # each part left out, with the one of the errors that tells of it
    left_out: list[tuple[str, LeftOut]]


def _registration(ctx: Context, row: Row) -> tuple[int, int, int]:
    """Registration number, status code and version style of a program (for duplicates)."""
    number = status = 0
    for p2p in ctx.select("product_to_program", "PROGRAM_ID", row["PROGRAM_ID"]):
        n = (
            int(p2p["REGISTRATION_NUMBER"] or 0)
            if p2p["REGISTRATION_NUMBER"] is not None
            else 0
        )
        st = (
            int(p2p["PROD2PROG_STATUS_CODE"] or 0)
            if p2p["PROD2PROG_STATUS_CODE"] is not None
            else 0
        )
        if n > number or (n == number and st > status):
            number, status = n, st
    version = row.str("PROGRAM_VERSION") or ""
    style = 1 if not version or "." not in version else 0
    return number, status, style


def _program_name(ctx: Context, row: Row) -> str:
    """What a program is called in messages: its name and version, as far as it has them."""
    # (of any type: the row may be what the conversion failed at)
    name = from_db(ctx.default_language, str(row["PROGRAM_NAME"] or "")).strip()
    version = str(row["PROGRAM_VERSION"] or "").strip()
    return f"{name or f'Id {row["PROGRAM_ID"]}'}{f' v{version}' if version else ''}"


def _program_number(row: Row, column: str = "PROGRAM_ID") -> int | None:
    """The number of a program in the database, ``None`` for a value that is none."""
    value = row[column]
    try:
        return None if value is None else int(value)
    except ValueError:
        return None


def _manufacturer_name(ctx: Context, number: Value) -> str:
    known = ctx.master.manufacturer(int(number or 0))
    return known.name if known is not None else ctx.manufacturer_ref(number)


def _note_products_without_program(
    ctx: Context, programs: set[str], failed: dict[int | None, int]
) -> None:
    """Add the registered products to the programs left out that they need, and the programs they
    name but the database lacks. ``programs``: the ids in the package; ``failed``: the place in
    ``ctx.left_out`` by the program's number in the database."""
    products: dict[int, dict[ProductWithoutProgram, None]] = {}
    for p2p in ctx.rows("product_to_program"):
        missing: list[int] = []
        lost = False
        for column in ("PROGRAM_ID", "PEI_PROGRAM_ID"):
            number = _program_number(p2p, column)
            if number is None:
                continue
            ref = ctx.refid(number)
            if ref in programs:
                continue
            if number not in failed:
                message = ctx.missing_programs.get(number)
                if column != "PROGRAM_ID" or message is None:
                    continue
                failed[number] = len(ctx.left_out)
                part = LeftOut(
                    "program", f"Id {number}", "The database does not have it"
                )
                ctx.left_out.append((message, part))
            missing.append(failed[number])
            # Signing takes out what refers to a program that is not there.
            lost = lost or ref is not None
        entries = ctx.select("catalog_entry", "PRODUCT_ID", p2p["PRODUCT_ID"])
        if not missing or not entries or _is_unregistered(ctx, p2p):
            continue
        hardware_program = None if lost else ctx.refid(p2p["PROD2PROG_ID"])
        for entry in entries:
            product_id = ctx.refid(entry["CATALOG_ENTRY_ID"])
            if product_id is None:
                continue
            language = ctx.language_of(product_id[:6])
            product = ProductWithoutProgram(
                product_id,
                from_db(language, entry.str("ENTRY_NAME")),
                entry.str("ORDER_NUMBER") or "",
                _manufacturer_name(ctx, int(product_id[2:6], 16)),
                hardware_program,
            )
            for at in missing:
                products.setdefault(at, {})[product] = None
    for at, found in products.items():
        message, part = ctx.left_out[at]
        ctx.left_out[at] = (message, replace(part, products=tuple(found)))


def _is_unregistered(ctx: Context, p2p: Row) -> bool:
    """Whether the products of ``p2p`` are left out anyway, as they are not registered."""
    hardware = ctx.refid(p2p["PRODUCT_ID"])
    if hardware is None or hardware.startswith("M-0069"):
        return True
    info = registration_info(p2p, "PROD2PROG_STATUS_CODE", for_h2p=True)
    return info["RegistrationStatus"] == "Unregistered"


def convert_with_report(
    db: Database,
    master_xml: bytes,
    *,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[dict[str, bytes], list[str], list[str]]:
    """Like :func:`convert`, also returning the warnings and errors of the conversion."""
    done = convert_database(db, master_xml, cancel=cancel, progress=progress)
    return done.files, done.warnings, done.errors


def convert_database(
    db: Database,
    master_xml: bytes,
    *,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> Conversion:
    """Like :func:`convert`, also returning the messages of the conversion and what it left out."""
    check_cancelled(cancel)
    ctx = Context(db, MasterData(master_xml))
    ctx.init_manufacturer_languages()
    files: dict[str, bytes] = {}
    # (programs may move baggages to their manufacturer)
    ctx.baggage_docs = convert_baggages(ctx)
    apps: dict[str, tuple[bytes, tuple[int, int, int]]] = {}
    # the programs left out: number in the database -> place in ctx.left_out
    failed: dict[int | None, int] = {}
    programs = ctx.rows("application_program")
    for done, row in enumerate(programs):
        check_cancelled(cancel)
        if progress is not None:
            progress(done, len(programs))
        manufacturer = ctx.manufacturer_ref(row["MANUFACTURER_ID"])
        if not ctx.known_manufacturer(manufacturer):
            failed[_program_number(row)] = len(ctx.left_out)
            name = _program_name(ctx, row)
            ctx.leave_out(
                "program",
                name,
                f"The manufacturer {manufacturer} is unknown",
                f"UnknownManufacturerId: {manufacturer} (application program {name})",
            )
            continue
        ctx.default_language = ctx.language_of(manufacturer)
        try:
            result = AppConverter(ctx, row).convert()
        except ConversionError:
            raise
        except (
            ArithmeticError,
            AssertionError,
            AttributeError,
            LookupError,
            RecursionError,
            TypeError,
            ValueError,
        ) as error:
            failed[_program_number(row)] = len(ctx.left_out)
            ctx.leave_out(
                "program",
                _program_name(ctx, row),
                reason_text(error),
                f"ApplicationProgramConversionFailed: Unable to convert ApplicationProgram with "
                f"Id = {row['PROGRAM_ID']}, name = {row['PROGRAM_NAME']}: {error!r}",
            )
            continue
        if result is None:
            continue
        app_id, data = result
        info = _registration(ctx, row)
        old = apps.get(app_id)
        if old is not None and _compare(old[1], info) >= 0:
            continue
        apps[app_id] = (data, info)
    check_cancelled(cancel)
    if progress is not None:
        progress(len(programs), len(programs))
    hardware_docs = convert_hardware(ctx)
    _note_products_without_program(ctx, set(apps), failed)
    baggage_docs = ctx.baggage_docs
    # replaced plugins: their data goes into the hardware, their baggages and the plugin flag
    # of their hardware go
    add_ex_factory_images(ctx, ctx.optimized_download, baggage_docs, hardware_docs)
    for replacer in (ctx.byte_swapper, ctx.comfort_plugin, ctx.optimized_download):
        baggage_docs = replacer.remove_unused_baggages(baggage_docs)
    for replacer in (ctx.byte_swapper, ctx.comfort_plugin):
        replacer.reset_no_download_without_plugin(hardware_docs)
    for doc in baggage_docs:
        # (also without baggages, when all of the manufacturer's failed)
        files[f"{doc.manufacturer}/Baggages.xml"] = serialize(
            document(doc.to_xml()), bom=False, tool_info=doc.tool_info
        )
        files.update(doc.files)
    for app_id, (data, _info) in apps.items():
        files[f"{app_id[:6]}/{app_id}.xml"] = data
    for doc in hardware_docs:
        files[f"{doc.manufacturer}/Hardware.xml"] = serialize(
            document(doc.to_xml()), bom=False
        )
    for doc in convert_catalog(ctx):
        files[f"{doc.manufacturer}/Catalog.xml"] = serialize(
            document(doc.to_xml()), bom=False
        )
    return Conversion(files, ctx.warnings, ctx.errors, ctx.left_out)


def _compare(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    for x, y in zip(a, b, strict=True):
        if x != y:
            return x - y
    return 0


def convert(
    db: Database,
    master_xml: bytes,
    *,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, bytes]:
    """The unsigned package files (``M-XXXX/Catalog.xml``, ``Hardware.xml``, one file per
    application program, ``Baggages.xml`` and the baggage files) of a database in the newest
    schema; ``master_xml`` is the KNX master data (any schema version). ``progress`` is called
    with the application programs converted so far and their number; setting ``cancel`` stops
    the conversion with :class:`ImportCancelled`."""
    return convert_database(db, master_xml, cancel=cancel, progress=progress).files
