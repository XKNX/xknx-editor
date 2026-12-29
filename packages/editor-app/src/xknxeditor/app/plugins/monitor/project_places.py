"""What the open project has at an address of a telegram: its group address, and its devices."""

from __future__ import annotations

from typing import TYPE_CHECKING

from xknxeditor.app.plugins.monitor.formatting import parse_individual_address

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import ProjectService


def group_address_at(project: ProjectService, raw: int) -> int | None:
    """The id of the group address with the 16 bits ``raw``; None when the project has none."""
    return next((ga.id for ga in project.group_addresses if ga.raw == raw), None)


def devices_at(project: ProjectService, raw: int) -> list[int]:
    """The node ids of all devices with the individual address ``raw``, also as an additional one
    (a telegram sent through a tunnel has that of the tunnel), with product data or without."""
    additional = project.additional_addresses_in_use()
    return [
        device.node_id
        for device in (*project.devices, *project.unloaded_devices)
        if raw
        in map(
            parse_individual_address,
            (
                device.individual_address,
                *additional.get(device.node_id, {}).values(),
            ),
        )
    ]
