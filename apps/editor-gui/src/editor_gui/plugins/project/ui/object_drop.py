"""Group addresses dragged from the Group Addresses tree onto a row of the Group Objects table:
let go there, they are linked with the group object, as with the "+" of its row."""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from typing import TYPE_CHECKING

from editor_gui.plugins.project.ui.tree_drag import Dragged, dragging, drop_target

if TYPE_CHECKING:
    from imgui_bundle.imgui import internal

    from xknxeditor.app.device import ComObject


class GroupObjectDrop:
    def __init__(
        self,
        linked: Callable[[int], Collection[int]],
        exists: Callable[[int], bool],
        link: Callable[[Sequence[ComObject], Sequence[int]], None],
    ) -> None:
        """``linked`` gives the ids of the group addresses the group object with this database id
        is linked to, ``exists`` tells whether the project has the group address with this id, and
        ``link`` links each of the group objects with each of the group addresses."""
        self._linked = linked
        self._exists = exists
        self._link = link

    @property
    def dragging(self) -> bool:
        """Whether an element of a tree is being dragged."""
        return dragging() is not None

    def row(
        self, area: internal.ImRect, item_id: int, com_objects: Sequence[ComObject]
    ) -> None:
        """The table row at ``area`` on the screen as a place to drop on; what is let go there is
        linked with ``com_objects``. With Ctrl or Shift held too: there is nothing to copy."""

        def accepts(dragged: Dragged) -> bool:
            return self._accepts(dragged, com_objects)

        drop = drop_target(accepts, accepts, area=(area, item_id))
        if drop is not None:
            self._link(com_objects, self._addresses(drop.dragged))

    def _addresses(self, dragged: Dragged) -> list[int]:
        """The dragged group addresses the project still has, in the order of the tree."""
        if dragged.kind != "group_address":
            return []
        return [ga_id for ga_id in dragged.ids if self._exists(ga_id)]

    def _accepts(self, dragged: Dragged, com_objects: Sequence[ComObject]) -> bool:
        """Whether a drop makes a link that does not exist yet. Several group addresses go only
        to one group object: with several, that would make many links nobody asked for."""
        ga_ids = self._addresses(dragged)
        if len(ga_ids) > 1 and len(com_objects) > 1:
            return False
        return any(
            co.db_id is not None and not set(ga_ids) <= set(self._linked(co.db_id))
            for co in com_objects
        )
