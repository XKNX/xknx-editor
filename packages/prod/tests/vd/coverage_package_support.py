from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import pytest

from .coverage_helpers import Tables, base, com_object, param, ptype

_FIXTURE = (
    Path(__file__).parent.parent / "fixtures" / "gira_2gang_button_interface.knxprod"
)


@pytest.fixture(scope="module")
def master() -> bytes:
    with zipfile.ZipFile(_FIXTURE) as zf:
        return zf.read("knx_master.xml")


def _kind(values: list[Any]) -> int:
    for v in values:
        if isinstance(v, bytes):
            return 8
        if isinstance(v, str):
            return 3
    return 1


def _lines(v: Any) -> list[str]:
    """One dump value: hex for bytes, wrapped into continuation lines after 40 characters."""
    if v is None:
        return [""]
    s = v.hex().upper() if isinstance(v, bytes) else str(v)
    out = [s[:40]]
    rest = s[40:]
    while rest:
        out.append("\\\\" + rest[:38])
        rest = rest[38:]
    return out


def ex_im(tables: Tables) -> bytes:
    """The EX-IM dump (schema 6.3) of ``tables``; every column nullable, the first one the key."""
    lines = ["EX-IM", "N C:/data/db.vd_", "V 6.3", "H virtual_device"]
    for number, (name, rows) in enumerate(tables.items(), start=3):
        columns: list[str] = []
        for r in rows:
            columns += [c.upper() for c in r if c.upper() not in columns]
        lines += ["-------------------------------------", f"T {number} {name}"]
        for k, c in enumerate(columns, start=1):
            values = [{key.upper(): v for key, v in r.items()}.get(c) for r in rows]
            size = 32767 if _kind(values) == 8 else 255
            lines.append(f"C{k} T{number} {_kind(values)} {size} Y {c}")
        for k, r in enumerate(rows, start=1):
            up = {key.upper(): v for key, v in r.items()}
            lines.append(f"R {k} T {number} {name}")
            for c in columns:
                lines += _lines(up.get(c))
    lines += ["XXX", ""]
    return "\r\n".join(lines).encode("cp1252")


def device_tables() -> Tables:
    t = base()
    t["parameter_type"] = [ptype(100, 1, "t_u8", 8)]
    t["parameter"] = [
        param(200, 0, "Page", None, space=0, order=1),
        param(201, 1, "Level", 100, space=2, address=0x4400, bit=0, order=2),
    ]
    t["communication_object"] = [com_object(300, 0, 1, "Switch", 0, dpt=(1, 1))]
    t["s19_block"] = [
        {
            "BLOCK_ID": 1001,
            "BLOCK_NUMBER": 1,
            "PROGRAM_ID": 40,
            "RECORD": bytes([0x0F]) + bytes(15),
            "MERGE_ID": None,
            "PROC_MASK": 0,
        }
    ]
    return t
