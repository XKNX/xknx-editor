"""From an entry in Operations to its device in the project."""

from __future__ import annotations

from typing import TYPE_CHECKING

from editor_gui.plugins.monitor.strings import S as MONITOR
from editor_gui.plugins.project.strings import S
from editor_gui.widgets.menu_action import MenuAction
from xknxeditor.app.plugins.project.messages import S as M

if TYPE_CHECKING:
    from xknxeditor.app.plugins.base import PluginAPI
    from xknxeditor.app.plugins.project.operations_service import OperationsService
    from xknxeditor.app.plugins.project.program_queue import QueueItem


def show_device_action(
    api: PluginAPI, operations: OperationsService, item: QueueItem | None
) -> MenuAction:
    """The menu item that shows the device of ``item`` (None: a bus operation without an entry of
    its own) as a click in the tree does. The device is looked up again at the click."""
    if item is None or item.bus_operation is not None:
        label, why_not = S.SHOW_DEVICE, M.OPERATION_NOT_ON_A_DEVICE
    else:
        device, why_not = operations.device_of(item)
        # Its address of now: the one in the entry can be another device's.
        shown = item if device is None else device
        named = (
            device.individual_address if device is not None else item.address
        ) or shown.name
        label = MONITOR.SHOW_DEVICE.format(address=named) if named else S.SHOW_DEVICE

    def show() -> None:
        if item is None:
            return
        found, reason = operations.device_of(item)
        if found is None:
            api.tell_refused(reason or MONITOR.SHOW_BUSY)
        else:
            api.open_device(found.node_id)

    return MenuAction(
        f"{label}##show_device", show, enabled=not why_not, why_not=why_not
    )
