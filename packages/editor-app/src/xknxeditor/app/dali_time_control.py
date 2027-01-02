"""Programs the time control the project has saved for a DALI channel into the gateway."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection
from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING
from xml.etree import ElementTree as ET

from xknxeditor.dali.backup_store import encode_backup
from xknxeditor.dali.model import Template
from xknxeditor.dali.profiles import backup_blob_name, profile_for

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.dali import MdtDaliCommissioner


@dataclass(frozen=True, slots=True)
class PreparedTimeControl:
    """The time control as it was saved when it was asked for."""

    expected: bytes  # the saved DALI data it is from
    root: ET.Element
    templates: tuple[Template, ...]

    @property
    def used(self) -> int:
        """The number of templates with actions or members. With none, programming clears the
        gateway's time control."""
        return sum(bool(t.commands or t.groups or t.ecgs) for t in self.templates)

    def program(
        self, read: list[Template]
    ) -> Callable[[MdtDaliCommissioner], Awaitable[None]]:
        """Write all templates of the channel, and check what the gateway has then. ``read`` gets
        that, for the comparison with the project."""

        async def run(commissioner: MdtDaliCommissioner) -> None:
            from xknxeditor.dali.verification import verify_templates

            await commissioner.write_templates(self.templates)
            templates = await commissioner.read_templates()
            verify_templates(self.templates, templates)
            read[:] = templates

        return run


def prepare_time_control(device: Device, channel: int) -> PreparedTimeControl:
    """Check the saved time control of ``channel`` before anything is sent."""
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.app.programming_dali import saved_dali_backup
    from xknxeditor.dali.configuration import configuration_root, templates_from_xml

    data = saved_dali_backup(device, channel)
    if data is None:
        raise ValueError(S.DALI_NO_SAVED_TIME_CONTROL)
    root = configuration_root(bytes(data))
    return PreparedTimeControl(bytes(data), root, tuple(templates_from_xml(root)))


def complete_time_control(
    project: ProjectService,
    device: Device,
    plan: PreparedTimeControl,
    generation: int,
    channel: int,
) -> None:
    """Mark the saved templates as programmed, unless the DALI data was changed meanwhile."""
    mark_programmed(
        project, device, plan.expected, plan.root, "templates/*", generation, channel
    )


def mark_programmed(
    project: ProjectService,
    device: Device,
    expected: bytes,
    root: ET.Element,
    slots: str,
    generation: int,
    channel: int,
    only: Collection[int] | None = None,
) -> None:
    """Save that the ``slots`` of ``root`` (``only`` those with these indexes) are in the gateway
    now, as one undo step; nothing when they were not marked as changed. ``expected`` is the saved
    data they are from: data changed meanwhile stays as it is and raises."""
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.app.programming_dali import saved_dali_backup

    current = project.find_device_by_node_id(device.node_id)
    profile = profile_for(device.app.id if device.app else None)
    if (
        project.generation != generation
        or current is None
        or profile is None
        or saved_dali_backup(current, channel) != expected
    ):
        raise ValueError(S.E64_CONFIGURATION_CHANGED)
    root = deepcopy(root)
    changed = [
        slot
        for slot in root.findall(slots)
        if slot.get("isDirty", "False") != "False"
        and (only is None or slot.get("index") in {str(index) for index in only})
    ]
    if not changed:
        return
    for slot in changed:
        slot.set("isDirty", "False")
    project.persist_dali_backup(
        current,
        backup_blob_name(profile.backup_blob_base, channel),
        encode_backup(root),
        label=S.DALI_PERSIST_LABEL,
    )
