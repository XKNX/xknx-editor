"""The Griesser tab of the device editor: draws the ``view`` of a ``GriesserSession`` and passes
what the user chooses to it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.ui.tab_blocks import BlockDrawer, draw_notices
from xknxeditor.app.plugins.project.griesser.session import (
    GriesserSession,
    GriesserSessions,
)

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.app.plugins.project.tab_blocks import InputValue

# The weights of the stretched columns; the others are as wide as what they show.
_WEIGHTS = {"description": 1.0, "product": 2.0, "motor": 1.5}


class GriesserPanel:
    def __init__(self, project: ProjectService) -> None:
        self._project = project
        self.sessions = GriesserSessions(project)

    def render(self, device: Device) -> None:
        session = self.sessions.of(device.node_id)
        view = session.view()
        imgui.push_id(f"griesser_{self._project.generation}_{device.node_id}")
        try:
            draw_notices(view.notices, dim_hints=False)
            drawer = _drawer(session)
            for table in view.blocks:
                drawer.table(table, _WEIGHTS)
        finally:
            imgui.pop_id()


def _drawer(session: GriesserSession) -> BlockDrawer:
    """Every button is in a row, and nothing but choices is entered."""

    def run(action: str, row: str | None) -> None:
        if row is not None:
            session.run(row, action)

    def edit(_table: str, row: str, column: str, value: InputValue | None) -> None:
        if value is not None:
            session.choose(row, column, value)

    return BlockDrawer(run=run, edit=edit, typed={}, page="channels")
