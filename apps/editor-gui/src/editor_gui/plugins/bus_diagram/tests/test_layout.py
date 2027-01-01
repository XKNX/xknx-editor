"""The device boxes of the Bus Diagram show each device's description in their tooltip."""

from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

from editor_gui.plugins.bus_diagram.ui import BusDiagramPanel
from xknxeditor.app.device import Device


def _device(node_id: int, address: str, description: str = "") -> Device:
    return Device(node_id, f"Device {node_id}", None, address, description=description)


def _panel(devices: list[Device]) -> BusDiagramPanel:
    return BusDiagramPanel(lambda: devices, lambda: [], lambda _id: None, lambda: True)


def test_physical_tooltips_end_with_the_description() -> None:
    devices = [_device(1, "1.1.1", "  Under the stairs  "), _device(2, "1.1.2")]
    layout = _panel(devices)._build_physical_layout(devices)  # pyright: ignore[reportPrivateUsage]
    first, second = layout.devices
    assert first.tooltip.endswith("\n\nUnder the stairs")
    assert "\n\n" not in second.tooltip


def test_building_tooltips_end_with_the_description() -> None:
    devices = [_device(1, "1.1.1", "In the cabinet")]
    space = SimpleNamespace(
        id=1,
        name="Building",
        space_type="Building",
        devices=[
            SimpleNamespace(id=1, name="", individual_address="1.1.1", description=""),
            SimpleNamespace(
                id=9, name="Other", individual_address="", description="Not resolved"
            ),
        ],
        children=[],
    )
    layout = _panel(devices)._build_building_layout([space])  # pyright: ignore[reportPrivateUsage]
    assert [d.tooltip.split("\n\n")[-1] for d in layout.devices] == [
        "In the cabinet",
        "Not resolved",
    ]


def _building(space_id: int, name: str, *children: Any) -> Any:
    return SimpleNamespace(
        id=space_id,
        name=name,
        space_type="Building",
        devices=[],
        children=list(children),
    )


def _room(space_id: int, name: str, device_id: int) -> Any:
    return SimpleNamespace(
        id=space_id,
        name=name,
        space_type="Room",
        devices=[
            SimpleNamespace(
                id=device_id, name="", individual_address="", description=""
            )
        ],
        children=[],
    )


def test_two_buildings_with_the_same_name_get_their_own_groups() -> None:
    devices = [_device(1, "1.1.1"), _device(2, "1.1.2")]
    spaces = [
        _building(1, "House", _room(2, "Kitchen", 1)),
        _building(3, "House", _room(4, "Cellar", 2)),
    ]
    layout = _panel(devices)._build_building_layout(spaces)  # pyright: ignore[reportPrivateUsage]
    assert layout.groups == [("House", 0.0), ("House", 30.0)]
    assert layout.subs == [("Kitchen", 0.0), ("Cellar", 30.0)]
    assert [d.node_id for d in layout.devices] == [1, 2]


def test_what_is_read_while_the_project_is_busy_is_not_kept() -> None:
    """Another thread holds the project: it gives no devices, in the same revision."""
    devices = [_device(1, "1.1.1")]
    busy = True
    panel = BusDiagramPanel(
        lambda: [] if busy else devices,
        lambda: [],
        lambda _id: None,
        lambda: True,
        reading=lambda: nullcontext(not busy),
    )
    assert panel._tree_layout().devices == []  # pyright: ignore[reportPrivateUsage]
    busy = False
    assert [box.node_id for box in panel._tree_layout().devices] == [1]  # pyright: ignore[reportPrivateUsage]
