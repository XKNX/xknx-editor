"""A cancelled device rebuild (a language switch) keeps the devices built before."""

from __future__ import annotations

from pathlib import Path

from xknxeditor.app.plugins.project.tests.rebuild_cancel_support import (
    _project_with_device,
)


def test_cancelled_rebuild_keeps_the_devices(tmp_path: Path) -> None:
    proj = _project_with_device(tmp_path)
    (before,) = proj.devices

    assert not proj.refresh_catalog_resolution(rebuild=True, cancelled=lambda: True)
    assert proj.devices == [before]
    assert proj.devices[0] is before

    assert proj.refresh_catalog_resolution(rebuild=True, cancelled=lambda: False)
    (after,) = proj.devices
    assert after is not before
    assert after.node_id == before.node_id
    proj.close()
