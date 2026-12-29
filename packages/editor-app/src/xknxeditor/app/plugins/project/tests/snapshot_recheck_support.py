from __future__ import annotations

from typing import Any

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.tests.waiting import wait_until


def _from_other_code(proj: ProjectService, change: Any = None) -> None:
    """Make every stored snapshot look made by another editor version (``change`` may alter the
    data too)."""
    pid = proj._pid
    assert pid is not None
    snapshots = proj._svc.device_snapshots(pid)
    proj._svc.store_device_snapshots(
        pid,
        {
            device_id: (
                f"{key.partition('.')[0]}.{'f' * 64}",
                change(data) if change is not None else data,
            )
            for device_id, (key, data) in snapshots.items()
        },
    )


def _rechecked(proj: ProjectService) -> None:
    """Wait for the background evaluation and take its results over, as the frame loop does."""

    def ended() -> bool:
        proj.take_rechecked_devices()
        with proj._recheck_lock:
            return (
                not proj._recheck_queue
                and not proj._rechecked
                and proj._recheck_generation == -1
            )

    wait_until(ended, "the end of the background evaluation")
