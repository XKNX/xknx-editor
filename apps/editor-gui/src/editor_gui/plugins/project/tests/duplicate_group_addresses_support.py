from __future__ import annotations

from typing import Any

from editor_gui.plugins.project.plugin import ProjectPlugin
from xknxeditor.app.device import ComObject
from xknxeditor.app.plugins.project.service import ProjectService

from .bulk_undo_support import _plugin


def _objects(proj: ProjectService) -> list[ComObject]:
    found = proj.devices[0].get_visible_com_objects()
    return [co for co in found if co.db_id is not None]


def _telling(proj: ProjectService) -> tuple[ProjectPlugin, list[str]]:
    """The plugin, and what it tells the user."""
    plugin = _plugin(proj)
    told: list[str] = []
    api: Any = plugin._api  # pyright: ignore[reportPrivateUsage]
    api.tell_refused = told.append
    return plugin, told
