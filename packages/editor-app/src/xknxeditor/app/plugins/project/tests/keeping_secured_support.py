from __future__ import annotations

from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.plugins.project.service import ProjectService


def device_without_product_data(proj: ProjectService, serial: bytes) -> int:
    """A device the project cannot load, with the given serial number."""
    svc, pid = proj._svc, proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    segment = next(
        segment.id
        for area in svc.topology(pid, 0).areas
        for line in area.lines
        for segment in line.segments
    )
    node = svc.add_device(
        pid,
        segment,
        "M-1_H-1_P-1",
        address=99,
        name="Old sensor",
        hardware2program_ref_id="M-1_H-1_HP-1",
        com_objects=[],
    )
    proj._bump()  # pyright: ignore[reportPrivateUsage]
    proj.set_device_commissioning(node, serial_number=serial_to_project(serial))
    assert [d.node_id for d in proj.unloaded_devices] == [node]
    return node
