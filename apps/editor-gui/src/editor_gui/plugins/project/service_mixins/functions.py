"""Building functions suggested from the group address links of the project."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from editor_gui.concurrency import (
    io_guarded,
    keep_at_revision,
    known_at_revision,
    revision_cached,
)
from editor_gui.device_channels import com_object_channels
from editor_gui.plugins.project.function_search import FunctionSearch, SearchStamp
from editor_gui.plugins.project.service_mixins._declared import Declared
from editor_gui.plugins.project.service_mixins.product_data import BuildCancelled
from editor_gui.plugins.project.service_mixins.project_info import _INSTALLATION
from editor_gui.plugins.project.strings import S
from xknxeditor.proj.core.knxproj_export import relidref
from xknxeditor.proj.core.service import GroupObjectFacts

if TYPE_CHECKING:
    from editor_gui.device import Device
    from xknxeditor.proj.core.function_preview import ChosenObject, FunctionPreview
    from xknxeditor.proj.core.service import FunctionCandidate

__all__ = ["FunctionsMixin"]


def _facts(device: Device) -> dict[int, GroupObjectFacts]:
    """What the application says about the group objects of a device, by their id."""
    return {
        co.db_id: GroupObjectFacts(
            datapoint_type=co.dpt.token,
            communication=co.flags.communication,
            read=co.flags.read,
            write=co.flags.write,
            transmit=co.flags.transmit,
            object_size=co.object_size,
        )
        for co in device.com_objects
        if co.db_id is not None
    }


class FunctionsMixin(Declared):
    @io_guarded(list)
    @revision_cached
    def function_candidates(self) -> list[FunctionCandidate]:
        """The lights and blinds the actuators of the project control that are no building
        function yet. What the project does not store about a group object comes from the
        device's application, which takes long when many devices were added in the editor:
        :meth:`capture_function_search` does it on another thread."""
        if self._pid is None:
            return []
        facts: dict[int, GroupObjectFacts] = {}
        not_rail_mounted: set[int] = set()
        for device in self.devices:
            row = self._device_row(device.node_id)
            product = (
                self._catalog.find_product(row.product_ref_id)
                if row is not None and row.product_ref_id
                else None
            )
            if product is not None and product.is_rail_mounted is False:
                not_rail_mounted.add(device.node_id)
            facts.update(_facts(device))
        return self._svc.function_candidates(
            self._pid, _INSTALLATION, facts, not_rail_mounted, self._read_channels
        )

    @io_guarded(lambda: None)
    def function_search_stamp(self) -> SearchStamp | None:
        """What the suggestions depend on: other ones are due once it changed. None without a
        project or while another thread holds it."""
        if self._pid is None:
            return None
        return self.generation, self.revision, self.model_catalog_stamp

    @io_guarded(lambda: None)
    def capture_function_search(self) -> FunctionSearch | None:
        """The search for :meth:`function_candidates` in the project as it is now, to run on
        any thread; :meth:`take_function_candidates` takes its result. None without a project or
        while another thread holds it."""
        stamp = self.function_search_stamp()
        snapshot = self.capture_model_snapshot()
        if stamp is None or snapshot is None:
            return None
        known = known_at_revision(self, self.function_candidates)
        return FunctionSearch(stamp, snapshot, known)

    @io_guarded(lambda: False)
    def take_function_candidates(
        self, search: FunctionSearch, found: list[FunctionCandidate]
    ) -> bool:
        """Keep what ``search`` found as the :meth:`function_candidates`; False when the project
        or the catalog changed meanwhile, or another thread holds them."""
        if self.function_search_stamp() != search.stamp:
            return False
        keep_at_revision(self, self.function_candidates, found)
        return True

    def report_function_search_failed(self, error: str) -> None:
        self._log.error("functions to suggest not searched", error=error)

    def _read_channels(self, node_id: int) -> dict[int, str]:
        """The channels of a device's group objects from its application, which this may load and
        evaluate; a device not evaluated before is released again. None of them when the
        application cannot be loaded."""
        if self.build_cancelled is not None and self.build_cancelled():
            raise BuildCancelled
        device = self.find_device_by_node_id(node_id)
        if device is None:
            return {}
        evaluated = device.evaluated
        try:
            found = com_object_channels(device.get_ui())
        except Exception as error:
            self._log.error(
                "channels not read",
                device=node_id,
                error=f"{type(error).__name__}: {error}",
            )
            return {}
        if not evaluated:
            device.release_dynamic_ui()
        return {
            co.db_id: relidref(found[co.id][0])
            for co in device.com_objects
            if co.db_id is not None and co.id in found
        }

    @io_guarded(lambda: None)
    def preview_function(
        self,
        function_type: str,
        chosen: Sequence[ChosenObject],
        *,
        space_id: int,
        group_range_id: int,
        name: str,
        state_name: str = "",
    ) -> FunctionPreview | None:
        """What a building function made from the ``chosen`` group objects would be, with its new
        group addresses in the group ``group_range_id``. Changes nothing. None without a project
        or while another thread holds it. Raises ``KeyError`` and ``ValueError`` as the core's
        ``ProjectService.preview_function`` does."""
        if self._pid is None:
            return None

        def read_facts(node_id: int) -> dict[int, GroupObjectFacts]:
            device = self.find_device_by_node_id(node_id)
            return {} if device is None else _facts(device)

        return self._svc.preview_function(
            self._pid,
            _INSTALLATION,
            function_type,
            chosen,
            space_id=space_id,
            group_range_id=group_range_id,
            name=name,
            state_name=state_name,
            read_facts=read_facts,
            read_channels=self._read_channels,
        )

    def accept_function_candidates(
        self, candidates: Sequence[FunctionCandidate]
    ) -> list[int]:
        """Create the building functions as one undo step, all or none; returns their ids. Their
        name, type and room are those of the candidates, which the caller may have changed. Raises
        ``ValueError`` when one has no room, ``KeyError`` for a room that is not there."""
        if self._pid is None or not candidates:
            return []
        pid = self._pid

        def label() -> str:
            rooms = {c.space_id for c in candidates}
            space = (
                self.find_space(min(filter(None, rooms))) if len(rooms) == 1 else None
            )
            return S.HISTORY_EV_ADDED_FUNCTIONS(len(candidates)).format(
                count=len(candidates),
                target=space.name if space is not None else S.PANEL_BUILDINGS,
            )

        with self.one_undo_step(
            label if len(candidates) > 1 else None, atomic=True, structural=False
        ):
            return [self._svc.accept_function_candidate(pid, c) for c in candidates]
