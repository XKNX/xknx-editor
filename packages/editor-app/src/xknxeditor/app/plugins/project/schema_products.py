"""The devices whose product data the ETS version an export is for cannot read."""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

from sqlalchemy.orm import Session

from xknxeditor.proj.core.damaged_files import imported_members
from xknxeditor.proj.core.product_data import zip_members
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Device, ProductData, Project


def _prefixes(folders: Collection[str]) -> tuple[str, ...]:
    return tuple(f"{folder}_" for folder in folders)


def _devices_of(session: Session, folders: Collection[str]) -> list[tuple[Device, str]]:
    """The devices, with their labels, whose product or program is in one of the ``folders``."""
    prefixes = _prefixes(folders)
    found: list[tuple[Device, str]] = []
    for device in session.query(Device).order_by(Device.id):
        refs = (
            device.product_ref_id or "",
            device.hardware2program_ref_id or "",
            # A program can be another manufacturer's than the product.
            device.application_program_ref_id or "",
        )
        if not any(ref.startswith(prefixes) for ref in refs):
            continue
        name = device.name or device.product_name or device.product_ref_id
        label = " - ".join(p for p in (device.manufacturer_name, name) if p)
        if device.product_name and device.product_name != name:
            label = f"{label} ({device.product_name})"
        found.append((device, label))
    return found


def devices_of_manufacturers(
    source: Path, folders: Collection[str]
) -> list[tuple[int, str]]:
    """(node_id, label) of the devices in the project file ``source`` whose product or program is
    in one of the manufacturer ``folders`` (``ExportResult.schema_incompatible_products``).

    Reads the file directly, as the device view of the editor does not have the exact ids."""
    engine = make_engine(url_for(source))
    try:
        with Session(engine) as session:
            return [
                (device.id, label) for device, label in _devices_of(session, folders)
            ]
    finally:
        engine.dispose()


def leave_out_manufacturers(
    source: Path, folders: Collection[str]
) -> list[tuple[int, str]]:
    """Delete the devices :func:`devices_of_manufacturers` names, and the product data of these
    manufacturers, from the project file ``source``. It is the copy an export is made from, never
    the open project: there is no step to undo. Gives (node_id, label) of the devices deleted.

    The product data goes too: an importer that cannot read it rejects the whole archive, whether
    a device uses it or not."""
    engine = make_engine(url_for(source))
    try:
        with Session(engine) as session:
            devices = _devices_of(session, folders)
            left_out = [(device.id, label) for device, label in devices]
            for device, _label in devices:
                session.delete(device)
            for row in session.query(ProductData):
                if row.hardware2program_ref_id.startswith(_prefixes(folders)):
                    session.delete(row)
            project = session.query(Project).first()
            if project is not None and project.imported_product_members:
                members = imported_members(project)
                kept = {
                    name: members[name]
                    for name in members
                    # M-0001/Hardware.xml, M-0001.signature
                    if name.split("/", 1)[0].removesuffix(".signature") not in folders
                }
                if len(kept) != len(members):
                    project.imported_product_members = (
                        zip_members(kept) if kept else None
                    )
            session.commit()
            return left_out
    finally:
        engine.dispose()
