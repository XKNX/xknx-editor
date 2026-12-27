"""A device downloaded with KNX Secure, for the tests of restoring an older backup."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from pathlib import Path

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj import ProjectService as CoreProjectService

PASSWORD = "secret"


def add_device(project: ProjectService, path: Path, *names: str) -> None:
    """Add devices to the open project that were never downloaded, one named "Sensor" without
    ``names``."""
    password = project.project_password
    project.close()
    core = CoreProjectService()
    pid = core.open(path, password)
    for name in names or ("Sensor",):
        _add(core, pid, name)
    core.close(pid)
    project.open(path, password)


def _add(core: CoreProjectService, pid: str, name: str) -> int:
    segment = core.topology(pid, 0).areas[0].lines[0].segments[0]
    return core.add_device(
        pid,
        segment.id,
        "M-1_H-1_P-1",
        address=5 + len(segment.devices),
        name=name,
        hardware2program_ref_id="M-1_H-1_HP-1",
    )


def give_key(project: ProjectService, path: Path, name: str = "Sensor") -> str:
    """Download a device ``name`` of the open project securely, as a new one or with a new Tool
    Key: the project notes the key it holds now, which is returned as the project stores it in the
    clear."""
    project.close()
    core = CoreProjectService()
    pid = core.open(path, PASSWORD)
    if core.project_password(pid) is None:
        core.set_project_password(pid, PASSWORD)
    segment = core.topology(pid, 0).areas[0].lines[0].segments[0]
    found = [d.id for d in segment.devices if d.name == name]
    if found:
        (device,) = found
        core.set_secure_commissioning(pid, device, False)
    else:
        device = _add(core, pid, name)
    core.set_secure_commissioning(pid, device, True)
    core.set_device_commissioning(
        pid, device, download=True, last_download=datetime.now(UTC).isoformat()
    )
    keys = core.device_keys(pid, device)
    assert keys is not None and keys.tool_key is not None
    core.set_tool_key_loaded(pid, device, keys.tool_key)
    core.close(pid)
    project.open(path, PASSWORD)
    return base64.b64encode(keys.tool_key).decode()


def held(project: ProjectService, name: str = "Sensor") -> list[str]:
    """The keys the open project tries for the device ``name``, in the clear."""
    (device,) = (d for d in project.unloaded_devices if d.name == name)
    keys = project.device_keys(device)
    return [base64.b64encode(key).decode() for key in keys.held] if keys else []
