"""Which group objects do not fit the datapoint type an edit gave their group address."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from xknxeditor.app.plugins.health.type_sizes import SizeMismatch


def listed_mismatches(mismatches: Iterable[SizeMismatch]) -> list[dict[str, Any]]:
    """``mismatches`` as the tools return them."""
    return [
        {
            "group_address_id": found.group_address.id,
            "group_address": found.group_address.address,
            "datapoint_type": found.datapoint_type,
            "datapoint_type_size": found.type_size,
            "node_id": found.device.node_id,
            "individual_address": found.device.individual_address or "",
            "com_object_ref_id": found.com_object.id,
            "com_object_number": found.com_object.number,
            "com_object_name": found.com_object.name,
            "object_size": found.com_object.object_size,
        }
        for found in mismatches
    ]


def size_mismatches(mismatches: Iterable[SizeMismatch]) -> dict[str, list[Any]]:
    """The part of a result naming them (see ``ProjectService.noticing_size_mismatches``); empty
    without one."""
    listed = listed_mismatches(mismatches)
    return {"size_mismatches": listed} if listed else {}
