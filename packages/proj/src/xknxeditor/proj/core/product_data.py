"""The product data a project stores per hardware program, beside what an imported archive brought.

A device added in the editor (or given another application program) needs product data the imported
members do not have. Each such hardware program gets a row of its own
(:class:`~xknxeditor.proj.models.ProductData`): only its part of the product file it came from, so
adding one never repacks the others and :func:`prune_rows` drops a program no device uses any more
without editing XML. :func:`product_rows` builds rows from product files without a project, so it
can run in the background; the rest reads or writes a project's session.
"""

from __future__ import annotations

import contextlib
import io
import zipfile
from collections.abc import Collection, Iterable, Mapping

from sqlalchemy.orm import Session

from xknxeditor.proj.core.manufacturer_xml import (
    DeviceProduct,
    add_product_members,
    defined_products,
    defined_programs,
    is_manufacturer_file,
    merge_manufacturer_xml,
    merge_members,
)
from xknxeditor.proj.core.packed_members import PackedMembers
from xknxeditor.proj.core.product_prune import (
    ProductPruneReport,
    combine_reports,
    describe_product_blob,
    product_blob_ids,
)
from xknxeditor.proj.core.zip_copy import join_members
from xknxeditor.proj.models import ProductData

# A row: the products of the program's hardware it has, and its members as a ZIP.
Row = tuple[list[str], bytes]

MASTER_XML = "knx_master.xml"


def zip_members(members: Mapping[str, bytes]) -> bytes:
    """Pack a member map into a ZIP. The same members always give the same bytes (sorted, with a
    fixed date), so a store that tells files apart by their content keeps one copy."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(members):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, members[name])
    return buffer.getvalue()


def unzip_members(blob: bytes | None) -> PackedMembers:
    """The members of a ZIP (empty for none), held packed."""
    return PackedMembers.of_blob(blob)


def stored_products(session: Session) -> dict[str, frozenset[str]]:
    """Each stored hardware program with the products its row has (without reading the data)."""
    return {
        program: frozenset(products)
        for program, products in session.query(
            ProductData.hardware2program_ref_id, ProductData.product_ref_ids
        )
    }


def stored_members(session: Session) -> PackedMembers:
    """The members of all rows as one product data map (manufacturer files merged)."""
    members = PackedMembers()
    for (data,) in session.query(ProductData.data).order_by(
        ProductData.hardware2program_ref_id
    ):
        members = merge_members(members, unzip_members(data))
    return members


def stored_archive(session: Session, master_xml: bytes) -> bytes | None:
    """The members of all rows (see :func:`stored_members`) with ``master_xml`` as their
    ``knx_master.xml``, as :func:`zip_members` packs them; None without rows.

    The rows are packed already, so what only one of them has, or all have alike (the application
    programs, which are nearly all of the data), is copied as it is stored. Only the manufacturer
    files that are merged from several rows, and the master, are packed here."""
    blobs = [
        data
        for (data,) in session.query(ProductData.data).order_by(
            ProductData.hardware2program_ref_id
        )
    ]
    with contextlib.ExitStack() as stack:
        rows = [
            stack.enter_context(zipfile.ZipFile(io.BytesIO(data)))
            for data in blobs
            if data
        ]
        holders: dict[str, list[zipfile.ZipFile]] = {}
        for row in rows:
            for info in row.infolist():
                if not info.is_dir():
                    holders.setdefault(info.filename, []).append(row)
        if not holders:
            return None
        packed: dict[str, bytes] = {}
        if MASTER_XML not in holders:
            packed[MASTER_XML] = master_xml
        for name, having in holders.items():
            if len(having) == 1 or not is_manufacturer_file(name):
                continue
            first = having[0].read(name)
            merged = first
            for row in having[1:]:
                merged = merge_manufacturer_xml(merged, row.read(name))
            if merged != first:
                packed[name] = merged
        new = stack.enter_context(zipfile.ZipFile(io.BytesIO(zip_members(packed))))
        archive = join_members(
            (new if name in packed else holders[name][0], name)
            for name in sorted(holders.keys() | packed.keys())
        )
    if archive is not None:
        return archive
    members = stored_members(session)
    if MASTER_XML not in members:
        members[MASTER_XML] = master_xml
    return zip_members(members)


def undeclared_products(
    session: Session, programs: Collection[str]
) -> set[tuple[str, str]]:
    """Of the rows of ``programs``, which are read, the (hardware program, product) pairs whose row names the product but does not have it: an
    older version named each product the devices use, also one its source lacked."""
    return {
        (row.hardware2program_ref_id, product)
        for program in sorted(programs)
        if (row := session.get(ProductData, program)) is not None
        for product in set(row.product_ref_ids)
        - defined_products(_hardware_files(row.data))
    }


def _hardware_files(blob: bytes) -> dict[str, bytes]:
    """The ``Hardware.xml`` files of a row; the application programs stay packed."""
    if not blob:
        return {}
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        names = [n for n in zf.namelist() if n.endswith("/Hardware.xml")]
        return {name: zf.read(name) for name in names}


def missing_programs(
    devices: Iterable[DeviceProduct],
    imported_programs: Collection[str],
    imported_products: Collection[str],
    stored: Mapping[str, Collection[str]],
) -> dict[str, list[DeviceProduct]]:
    """The hardware programs that need data, each with the devices that need it: all that use one
    the imported data does not declare and no row has, or those whose product neither has."""
    by_program: dict[str, list[DeviceProduct]] = {}
    for device in devices:
        if device.hardware2program:
            by_program.setdefault(device.hardware2program, []).append(device)
    missing: dict[str, list[DeviceProduct]] = {}
    for program, users in by_program.items():
        if program in imported_programs or program in stored:
            known = {*stored.get(program, ())}
            if program in imported_programs:
                known.update(imported_products)
            users = [d for d in users if d.product and d.product not in known]
        if users:
            missing[program] = users
    return missing


def product_rows(
    sources: Mapping[str, bytes],
    missing: Mapping[str, list[DeviceProduct]],
    known_programs: Collection[str],
) -> dict[str, Row]:
    """The row of each program of ``missing`` (see :func:`missing_programs`) from ``sources``, the
    members of the product files the devices were added from; a program they do not declare gets
    none, nor does one of ``known_programs`` (which the project has data of) whose products they
    lack. A row names only products it has. Reads no project."""
    rows: dict[str, Row] = {}
    for program, users in missing.items():
        members = add_product_members({}, sources, users)
        if program not in defined_programs(members):
            continue
        products = sorted({d.product for d in users} & defined_products(members))
        if program in known_programs and not products:
            continue
        rows[program] = (products, zip_members(members))
    return rows


def store_rows(session: Session, rows: Mapping[str, Row]) -> None:
    """Store the rows; the caller commits. A row the project has already keeps its data and gets
    what the new one adds."""
    for program, (products, data) in rows.items():
        row = session.get(ProductData, program)
        if row is not None and row.data and data:
            members = merge_members(unzip_members(row.data), unzip_members(data))
            named = {*row.product_ref_ids, *products}
            products = sorted(named & defined_products(members))
            data = zip_members(members)
        session.merge(
            ProductData(
                hardware2program_ref_id=program, product_ref_ids=products, data=data
            )
        )


def prune_rows(
    session: Session, used_programs: Collection[str], *, apply: bool
) -> tuple[ProductPruneReport, set[str]]:
    """Report what the rows of programs no device uses hold, and delete those rows with ``apply``
    (the caller commits). Also returns what the other rows hold (see :func:`product_blob_ids`):
    two rows can have the same product or application program."""
    report = ProductPruneReport()
    kept: set[str] = set()
    for row in session.query(ProductData):
        size = len(row.data)
        if row.hardware2program_ref_id in used_programs:
            report.size_before += size
            report.size_after += size
            kept |= product_blob_ids(row.data)
            continue
        removed = describe_product_blob(row.data)
        removed.size_before = size
        report = combine_reports(report, removed)
        if apply:
            session.delete(row)
    return report, kept
