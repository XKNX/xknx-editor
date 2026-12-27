from __future__ import annotations

import base64
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.ga_security import SecurityContext
from xknxeditor.proj.models import Device as DeviceRow

_TOOL_KEY = base64.b64encode(bytes(range(32, 48))).decode("ascii")
_PASSWORD = "Projekt-Passwort-9"
_PROXY = "M-1_H-PROXY_HP-1"


class _Products(SecurityContext):
    """Couplers by their hardware program; the one with ``_PROXY`` has the security
    extensions."""

    def coupler(self, device: DeviceRow) -> tuple[bool, bool]:
        program = device.hardware2program_ref_id or ""
        return "PROXY" in program or "COUPLER" in program, program == _PROXY


def _project(tmp_path: Path) -> tuple[ProjectService, str, dict[str, int]]:
    """Lines 2.1 and 2.2 with a coupler each (2.1.0 commissioned securely, with the security
    extensions; 2.2.0 a plain one), an actuator 2.1.5 commissioned securely and a sensor 2.2.5
    commissioned in the clear, both on group address 1/0/1."""
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-DOM")
    area_id = svc.create_area(pid, 0, 2, "Area 2")
    segments = {}
    for number in (1, 2):
        line_id = svc.create_line(pid, area_id, number, f"Line {number}")
        segments[number] = next(
            line.segments[0].id
            for area in svc.topology(pid, 0).areas
            for line in area.lines
            if line.id == line_id
        )
    devices: dict[str, int] = {}
    for name, line, address, program in (
        ("proxy", 1, 0, _PROXY),
        ("actuator", 1, 5, "M-1_H-1_HP-1"),
        ("coupler", 2, 0, "M-1_H-COUPLER_HP-1"),
        ("sensor", 2, 5, "M-1_H-1_HP-1"),
    ):
        devices[name] = svc.add_device(
            pid,
            segments[line],
            "M-1_H-1_P-1",
            address=address,
            name=name,
            hardware2program_ref_id=program,
            com_objects=[("M-1_A-1_O-1_R-1", None)],
        )
    group_address = svc.create_group_address(pid, 0, 0x0801, "Shared")
    for name in ("actuator", "sensor"):
        com_object = next(
            co.id
            for d in svc.devices(pid)
            if d.id == devices[name]
            for co in d.com_objects
        )
        svc.link_com_object(pid, com_object, group_address, sending=True)
    svc.close(pid)
    with closing(sqlite3.connect(path)) as db, db:
        for name in ("proxy", "actuator"):
            db.execute(
                "UPDATE devices SET extra_subtrees = ? WHERE id = ?",
                (
                    json.dumps({"Security": f'<Security ToolKey="{_TOOL_KEY}" />'}),
                    devices[name],
                ),
            )
    pid = svc.open(path)
    svc.set_project_password(pid, _PASSWORD)
    return svc, pid, devices
