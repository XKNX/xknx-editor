from __future__ import annotations

from typing import Any

from xknxeditor.app.plugins.project.service import ProjectService


def _state(proj: ProjectService) -> Any:
    """The group addresses with their groups, the links and the history, undone steps included."""
    return (
        [(ga.address, ga.name, ga.datapoint_type) for ga in proj.group_addresses],
        [(main.name, len(main.children)) for main in proj.get_group_range_tree()],
        [(link.com_object_id, link.is_sending) for link in proj.device_links()],
        proj.cursor,
        proj.history(),
    )


def _with_undone_step(proj: ProjectService) -> None:
    assert proj.create_group_address("5/5/5", "Redo me") is not None
    assert proj.undo()


def _assert_undone_step_kept(proj: ProjectService) -> None:
    assert proj.redo()
    assert [ga.name for ga in proj.group_addresses][-1] == "Redo me"
