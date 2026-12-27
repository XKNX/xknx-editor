from __future__ import annotations

from xknxeditor.app.plugins.project.service import ProjectService


def _device(project: ProjectService, address: int) -> int:
    svc, pid = project._svc, project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    segment = next(
        s.id
        for a in svc.topology(pid, 0).areas
        if a.address == 1
        for ln in a.lines
        if ln.address == 1
        for s in ln.segments
    )
    device = svc.add_device(
        pid, segment, "M-1_H-1_P-1", address=address, name=f"D{address}"
    )
    project._bump()  # pyright: ignore[reportPrivateUsage]
    return device
