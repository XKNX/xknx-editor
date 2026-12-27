from __future__ import annotations

from editor_gui.plugins.project.tests.filter_table_unloaded_devices_support import (
    _device,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _TwoLines,
)


def _load(project: ProjectService, node_id: int, scope: str = "full") -> None:
    """What the editor records after a successful download."""
    communication = project.group_communication_for(_device(project, node_id))
    assert communication is not None
    project.record_download(node_id, scope, filter_table=communication.filter_table)


def _object(project: ProjectService, node_id: int) -> int:
    return next(
        co.db_id for co in _device(project, node_id).com_objects if co.db_id is not None
    )


def _link_both(project: ProjectService, lines: _TwoLines, address: str) -> None:
    ga = project.create_group_address(address, "New")
    assert ga is not None
    for node_id in (lines.inside, lines.outside):
        assert project.link_com_object_to_ga(_object(project, node_id), ga) is not None
