"""Which devices took a KNX Secure key of the project with them when a tool deleted them."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import ProjectService


def removed_loaded_keys(
    project: ProjectService, remove: Callable[[], object]
) -> list[dict[str, Any]]:
    """Run ``remove`` and return the devices it deleted that hold a KNX Secure key of the project
    (loaded by a secure download), each as {node_id, name, individual_address}. The keys
    themselves are never returned."""
    loaded = project.loaded_key_ids()
    before = [
        {
            "node_id": device.node_id,
            "name": device.name or "",
            "individual_address": device.individual_address or "",
        }
        for device in ([*project.devices, *project.unloaded_devices] if loaded else [])
        if device.node_id in loaded
    ]
    remove()
    left = project.loaded_key_ids()
    return [device for device in before if device["node_id"] not in left]
