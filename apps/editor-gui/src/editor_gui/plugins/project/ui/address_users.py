"""Who uses a group address, told in the window for linking a group object before it is linked."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.linked_object_rows import (
    MOST_ROWS,
    linked_direction,
)

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import LinkedGroupObject


@dataclass(frozen=True)
class LinkedAddressUsers:
    """The texts about the group ``objects`` linked with a group address."""

    objects: Sequence[LinkedGroupObject]

    @property
    def short(self) -> str:
        """The devices that send on it, else how many group objects are linked with it, else that
        none is."""
        if not self.objects:
            return S.GA_NOT_LINKED_YET
        # Each device once, in the order of the list.
        senders = dict.fromkeys(o.device_text for o in self.objects if o.sends)
        if senders:
            devices = ", ".join([*senders][:MOST_ROWS])
            return _one_line(S.GA_SENDERS.format(devices=devices))
        count = len(self.objects)
        return S.GA_LINKED_OBJECTS(count).format(count=count)

    @property
    def whole(self) -> str:
        """The first group objects with their device and direction, those that send at the top, and
        how many more there are."""
        if not self.objects:
            return S.NO_LINKED_GROUP_OBJECT
        ordered = sorted(self.objects, key=lambda o: not o.sends)
        lines = [_line(linked) for linked in ordered[:MOST_ROWS]]
        if (more := len(ordered) - MOST_ROWS) > 0:
            lines.append(S.GA_IMPORT_MORE.format(count=more))
        return "\n".join(lines)


def _line(linked: LinkedGroupObject) -> str:
    if linked.number is None:
        name = S.LINKED_WITHOUT_PRODUCT_DATA
        # Without it, flags the project does not store are not known either.
        known = linked.sends or linked.receives
    else:
        name = f"{linked.number}  {linked.name}".strip()
        known = True
    direction = f" ({linked_direction(linked)})" if known else ""
    return _one_line(f"{linked.device_text}: {name}{direction}")


def _one_line(text: str) -> str:
    return text.replace("\n", " ")
