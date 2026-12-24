"""Building functions suggested from the group address links of the project."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from editor_gui.concurrency import io_guarded, revision_cached
from editor_gui.device_channels import com_object_channels
from editor_gui.plugins.project.service_mixins._declared import Declared
from editor_gui.plugins.project.service_mixins.project_info import _INSTALLATION
from editor_gui.plugins.project.strings import S
from xknxeditor.proj.core.service import GroupObjectFacts

if TYPE_CHECKING:
    from editor_gui.device import Device
    from xknxeditor.proj.core.service import FunctionCandidate

__all__ = ["FunctionsMixin"]


def _channels(device: Device) -> dict[str, str]:
    """The channel id of each group object of ``device`` in one, by the object's id. A device
    not evaluated before is released again afterwards."""
    evaluated = device.evaluated
    found = com_object_channels(device.get_ui())
    if not evaluated:
        device.release_dynamic_ui()
    return {ref: channel for ref, (channel, _label, _order) in found.items()}


class FunctionsMixin(Declared):
    @io_guarded(list)
    @revision_cached
    def function_candidates(self) -> list[FunctionCandidate]:
        """The lights and blinds the actuators of the project control that are no building
        function yet. The channels come from the applications, as do the flags and datapoint types
        the project does not store."""
        if self._pid is None:
            return []
        linked = {link.device_id for link in self._svc.device_links(self._pid)}
        facts: dict[int, GroupObjectFacts] = {}
        not_rail_mounted: set[int] = set()
        # By application, so that each is loaded once.
        for device in sorted(self.devices, key=lambda d: d.app.id if d.app else ""):
            if device.node_id not in linked:
                continue
            row = self._device_row(device.node_id)
            product = (
                self._catalog.find_product(row.product_ref_id)
                if row is not None and row.product_ref_id
                else None
            )
            if product is not None and product.is_rail_mounted is False:
                not_rail_mounted.add(device.node_id)
            channels: dict[str, str] = {}
            try:
                channels = _channels(device)
            except Exception as error:
                # Its application cannot be loaded; the others are still suggested.
                self._log.error(
                    "channels not read",
                    device=device.node_id,
                    error=f"{type(error).__name__}: {error}",
                )
            for co in device.com_objects:
                if co.db_id is not None:
                    facts[co.db_id] = GroupObjectFacts(
                        channel_id=channels.get(co.id),
                        datapoint_type=co.dpt.token,
                        communication=co.flags.communication,
                        read=co.flags.read,
                        write=co.flags.write,
                        transmit=co.flags.transmit,
                    )
        return self._svc.function_candidates(
            self._pid, _INSTALLATION, facts, not_rail_mounted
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
