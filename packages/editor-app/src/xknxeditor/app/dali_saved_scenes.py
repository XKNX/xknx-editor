"""Programs the scenes the project has saved for a DALI channel into the gateway.

Only the scenes with values in the project are sent. The others may be in use in the gateway
without the project knowing them, so they stay as they are, unless the user says that one is to be
deleted there: that a scene is empty and marked as changed does not tell that it was emptied, a new
name marks it as well.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING
from xml.etree import ElementTree as ET

from xknxeditor.dali.model import Scene

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.dali import MdtDaliCommissioner


@dataclass(frozen=True, slots=True)
class PreparedScenes:
    """The scenes of a DALI channel, as they were saved when it was asked for."""

    expected: bytes  # the saved DALI data they are from
    root: ET.Element
    scenes: tuple[Scene, ...]  # all 16

    @property
    def replaced(self) -> list[int]:
        """The scenes (from 0) that get the values of the project."""
        return [scene.index for scene in self.scenes if scene.values]

    @property
    def emptied(self) -> list[int]:
        """The scenes (from 0) that are empty in the project and were changed there since they were
        last programmed: the gateway may still have values for them."""
        marked = {
            slot.get("index")
            for slot in self.root.findall("scenes/Scene")
            if slot.get("isDirty", "False") != "False"
        }
        return [s.index for s in self.scenes if not s.values and str(s.index) in marked]

    def name(self, index: int) -> str:
        """The name the project has for a scene."""
        slot = self.root.find(f"scenes/Scene[@index='{index}']")
        return "" if slot is None else slot.get("description", "")

    def sent(self, delete: Collection[int] = ()) -> list[Scene]:
        """What to send: the scenes with values, and the empty ones to ``delete``."""
        return [s for s in self.scenes if s.values or s.index in delete]

    async def program(
        self, commissioner: MdtDaliCommissioner, delete: Collection[int] = ()
    ) -> None:
        """Write the scenes of :meth:`sent`, and check what the gateway has then."""
        from xknxeditor.dali.verification import verify_scenes

        scenes = self.sent(delete)
        await commissioner.write_scenes(scenes)
        verify_scenes(scenes, await commissioner.read_scenes())


def prepare_saved_scenes(device: Device, channel: int) -> PreparedScenes:
    """Check the saved scenes of ``channel`` before anything is sent."""
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.app.programming_dali import saved_dali_backup
    from xknxeditor.dali.configuration import configuration_root, scenes_from_xml

    data = saved_dali_backup(device, channel)
    if data is None:
        raise ValueError(S.DALI_NO_SAVED_SCENES)
    root = configuration_root(bytes(data))
    return PreparedScenes(bytes(data), root, tuple(scenes_from_xml(root)))


def complete_saved_scenes(
    project: ProjectService,
    device: Device,
    plan: PreparedScenes,
    generation: int,
    channel: int,
    delete: Collection[int] = (),
) -> None:
    """Mark the scenes sent as programmed, unless the DALI data was changed meanwhile."""
    from xknxeditor.app.dali_time_control import mark_programmed

    mark_programmed(
        project,
        device,
        plan.expected,
        plan.root,
        "scenes/Scene",
        generation,
        channel,
        [scene.index for scene in plan.sent(delete)],
    )
