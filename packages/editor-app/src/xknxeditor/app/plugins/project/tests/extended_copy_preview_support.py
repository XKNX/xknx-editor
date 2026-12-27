from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.models import Device


def add_supply(proj: ProjectService, first: Device, catalog: Path) -> int:
    """A device without an application, as a power supply: it has no parameters and no group
    objects. Its product is that of ``first``, in the ``catalog`` file."""
    program = first.hardware2program_ref_id
    supply_program = f"{program}-supply"
    with contextlib.closing(sqlite3.connect(catalog)) as db, db:
        db.execute(
            "INSERT INTO hardware_programs"
            " (id, hardware_id, application_id, knxprod_path, registration_status)"
            " SELECT ?, hardware_id, NULL, knxprod_path, 'Registered'"
            " FROM hardware_programs WHERE id = ?",
            (supply_program, program),
        )
    proj._catalog.refresh()  # pyright: ignore[reportPrivateUsage]
    supply = proj.add_device(first.product_ref_id, supply_program, "Supply", None)
    assert supply is not None
    return supply
