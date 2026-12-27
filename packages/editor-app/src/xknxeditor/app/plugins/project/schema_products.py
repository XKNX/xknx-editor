"""The devices whose product data the ETS version an export is for cannot read."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Device


def devices_of_manufacturers(source: Path, folders: list[str]) -> list[tuple[int, str]]:
    """(node_id, label) of the devices in the project file ``source`` whose product or program is
    in one of the manufacturer ``folders`` (``ExportResult.schema_incompatible_products``).

    Reads the file directly, as the device view of the editor does not have the exact ids."""
    prefixes = tuple(f"{folder}_" for folder in folders)
    rows: list[tuple[int, str]] = []
    engine = make_engine(url_for(source))
    try:
        with Session(engine) as session:
            for device in session.query(Device).all():
                refs = (
                    device.product_ref_id or "",
                    device.hardware2program_ref_id or "",
                )
                if not any(ref.startswith(prefixes) for ref in refs):
                    continue
                name = device.name or device.product_name or device.product_ref_id
                label = " - ".join(p for p in (device.manufacturer_name, name) if p)
                if device.product_name and device.product_name != name:
                    label = f"{label} ({device.product_name})"
                rows.append((device.id, label))
    finally:
        engine.dispose()
    return rows
