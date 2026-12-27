from __future__ import annotations

from xknxeditor.app.plugins.project.service import ProjectService


def _com_object(proj: ProjectService, node_id: int, suffix: str):
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return next(co for co in device.get_visible_com_objects() if co.id.endswith(suffix))
