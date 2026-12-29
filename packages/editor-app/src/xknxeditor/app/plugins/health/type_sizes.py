"""Group objects that do not fit the datapoint type of a group address they are linked to: what Health
lists and an edit of the type tells."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xknxeditor.app.device import device_label
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.plugins.health.messages import S
from xknxeditor.app.plugins.project.messages import S as PROJECT_S

if TYPE_CHECKING:
    from xknxeditor.app.device import ComObject, Device
    from xknxeditor.app.plugins.project.service_mixins.views import GroupAddressInfo
    from xknxeditor.proj.core.service import DeviceLinkInfo, LinkInfo

# The size of each main datapoint type, spelled as a group object's size. Types of variable length
# (24, 28) are left out.
_MAIN_TYPES_BY_SIZE = {
    "1 Bit": (1,),
    "2 Bit": (2, 23),
    "4 Bit": (3,),
    "1 Byte": (4, 5, 6, 17, 18, 20, 21, 25, 26, 236, 238),
    "2 Bytes": (7, 8, 9, 22, 207, 217, 234, 237, 244, 246),
    "3 Bytes": (10, 11, 30, 206, 225, 232, 240, 250, 254),
    "4 Bytes": (12, 13, 14, 15, 27, 241, 253),
    "5 Bytes": (248, 252),
    "6 Bytes": (219, 222, 229, 235, 242, 245, 249, 251),
    "7 Bytes": (272,),
    "8 Bytes": (19, 29, 230, 243, 255, 273, 275),
    "12 Bytes": (247,),
    "14 Bytes": (16,),
}
_SIZE_OF_MAIN_TYPE = {
    main: size for size, mains in _MAIN_TYPES_BY_SIZE.items() for main in mains
}

# How many of them a message names; the others are counted.
_SHOWN = 5


def datapoint_type_size(main: int) -> str | None:
    """The size of the main datapoint type ``main`` as a group object's size is spelled
    ("1 Bit", "2 Bytes"), or None when it is unknown or variable."""
    return _SIZE_OF_MAIN_TYPE.get(main)


@dataclass(frozen=True)
class SizeMismatch:
    """A group object linked to a group address whose datapoint type has another size."""

    device: Device
    com_object: ComObject
    group_address: GroupAddressInfo
    # The type as it is shown ("9.001", "9.xxx" without a subtype), and its size.
    datapoint_type: str
    type_size: str

    @property
    def text(self) -> str:
        return S.HEALTH_SIZE_MISMATCH.format(
            device=device_label(self.device),
            object=f"{self.com_object.number} {self.com_object.name}",
            size=self.com_object.object_size,
            address=self.group_address.address,
            name=self.group_address.name,
            type=self.datapoint_type,
            type_size=self.type_size,
        )


def find_size_mismatches(
    links: Iterable[LinkInfo | DeviceLinkInfo],
    addresses: Mapping[int, GroupAddressInfo],
    objects: Mapping[int, tuple[Device, ComObject]],
    is_active: Callable[[Device, int], bool],
) -> Iterator[SizeMismatch]:
    """Those among ``links``, with the group ``addresses`` and ``objects`` by their ids. Not where
    one of the two sizes is unknown or variable, nor for an object that is not active:
    ``is_active`` is asked, with its device and id, only about one that does not fit."""
    for link in links:
        found = objects.get(link.com_object_id)
        ga = addresses.get(link.group_address_id)
        if found is None or ga is None:
            continue
        device, co = found
        dpt = dpt_from_token(ga.datapoint_type)
        size = datapoint_type_size(dpt.major)
        if (
            size is None
            or not co.object_size.endswith(("Bit", "Byte", "Bytes"))
            or co.object_size == size
            or not is_active(device, link.com_object_id)
        ):
            continue
        shown = dpt.code if dpt.has_subtype else f"{dpt.major}.xxx"
        yield SizeMismatch(device, co, ga, shown, size)


def size_mismatch_text(mismatches: Sequence[SizeMismatch]) -> str:
    """The message about ``mismatches``: a line for each of the first ones, as Health words it,
    and how many more there are."""
    lines = [mismatch.text for mismatch in mismatches[:_SHOWN]]
    if (more := len(mismatches) - _SHOWN) > 0:
        lines.append(PROJECT_S.PARAMETER_REMOVED_LINKS_MORE.format(count=more))
    return "\n".join(lines)
