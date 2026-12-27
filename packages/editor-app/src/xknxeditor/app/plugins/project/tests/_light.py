from __future__ import annotations

from xknxeditor.app.plugins.project.service import ProjectService

from .device_config_copy_paste_support import _com_object

DIM_SWITCHING, DIM_STEPS = "M-100_MI-1_O-4-0_R-3", "M-100_MI-1_O-4-1_R-4"
STOP, UP_DOWN = "M-100_MI-1_O-6-0_R-6", "M-100_MI-1_O-6-1_R-7"
BRIGHTNESS = "M-200_MI-1_O-8-0_R-100002"


def make_dimming(
    project: ProjectService, node_id: int, *, actuator: bool = False
) -> tuple[int, int, int]:
    """Let the first channel of a button interface dim and the second send a brightness. Returns
    the ids of the objects for switching, dimming and the brightness. An ``actuator`` has the flags
    of a dimmer: the first two are its commands, the last one tells the brightness."""
    return _make(project, node_id, "1", (DIM_SWITCHING, DIM_STEPS), actuator)


def make_blind(
    project: ProjectService, node_id: int, *, actuator: bool = False
) -> tuple[int, int, int]:
    """:func:`make_dimming` for a blind: the ids of the objects for up/down, the stop and a
    position."""
    return _make(project, node_id, "2", (UP_DOWN, STOP), actuator)


def _make(
    project: ProjectService,
    node_id: int,
    function: str,
    commands: tuple[str, str],
    actuator: bool,
) -> tuple[int, int, int]:
    for suffix, value in (
        ("M-100_MI-1_P-2_R-2", function),
        ("M-200_MI-1_P-2_R-2", "3"),
        ("M-200_MI-1_UP-42_R-420", "2"),
    ):
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        prefix = device.com_objects[0].id.split("_M-")[0]
        project.set_param(device, f"{prefix}_{suffix}", value)
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    found = [_com_object(project, node_id, s) for s in (*commands, BRIGHTNESS)]
    if actuator:
        for flag, value in (("transmit", False), ("read", False), ("write", True)):
            project.set_com_object_flags(device, [c.id for c in found[:2]], flag, value)
    first, second, percentage = (c.db_id for c in found)
    assert first is not None and second is not None and percentage is not None
    return first, second, percentage
