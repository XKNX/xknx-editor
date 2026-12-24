"""The digest of the KNX Secure data that is stored directly, not as an undo step."""

from __future__ import annotations

from pathlib import Path

from xknxeditor.proj import ProjectService

_BUS_INTERFACE = "M-1_A-1_BI-1"


def _project(svc: ProjectService, path: Path) -> tuple[str, int]:
    pid = svc.create(path, "P-SD")
    area = svc.create_area(pid, 0, 2, "Area")
    line = svc.create_line(pid, area, 1, "Line")
    segment = next(
        entry.segments[0].id
        for found in svc.topology(pid, 0).areas
        for entry in found.lines
        if entry.id == line
    )
    device = svc.add_device(
        pid,
        segment,
        "M-1_H-1_P-1",
        address=5,
        name="Device",
        hardware2program_ref_id="M-1_H-1_HP-1",
        com_objects=[],
    )
    return pid, device


def test_a_project_without_secure_data_has_no_digest(tmp_path: Path) -> None:
    svc = ProjectService()
    pid, _device = _project(svc, tmp_path / "p.xknx")
    svc.create_group_address(pid, 0, 0x0801, "Plain")
    assert svc.security_digest(pid) == ""
    svc.close(pid)


def test_every_directly_stored_value_changes_the_digest(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid, device = _project(svc, path)
    svc.set_project_password(pid, "secret")
    svc.set_secure_commissioning(pid, device, True)
    seen = [svc.security_digest(pid)]

    def changed() -> bool:
        seen.append(svc.security_digest(pid))
        return seen[-1] not in seen[:-1]

    svc.ensure_ip_secrets(pid, device, [_BUS_INTERFACE])
    assert changed()
    # What a download leaves in the device: without it the project is locked out of the device.
    svc.set_tool_key_loaded(pid, device, bytes(range(16)))
    assert changed()
    svc.set_device_sequence_number(pid, device, 42)
    assert changed()
    svc.set_ip_secure_loaded(pid, device, authentication_code_hash=bytes(16))
    assert changed()
    svc.set_tool_key_unloaded(pid, device)
    assert changed()
    svc.ensure_backbone_key(pid)
    assert changed()
    svc.close(pid)

    pid = svc.open(path, "secret")
    assert svc.security_digest(pid) == seen[-1]
    svc.close(pid)
