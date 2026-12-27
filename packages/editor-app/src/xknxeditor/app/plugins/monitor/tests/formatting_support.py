from __future__ import annotations

from dataclasses import dataclass, field

from xknxeditor.app.plugins.monitor.formatting import ProjectIndex, build_index


@dataclass
class _Ga:
    id: int
    address: str
    name: str
    datapoint_type: str | None
    raw: int
    description: str = ""


@dataclass
class _Device:
    node_id: int
    individual_address: str
    display_name: str
    description: str = ""


@dataclass
class _Link:
    group_address_id: int


@dataclass
class _Function:
    name: str
    group_addresses: list[_Link]


@dataclass
class _SpaceDevice:
    id: int


@dataclass
class _Space:
    name: str
    functions: list[_Function] = field(default_factory=list[_Function])
    devices: list[_SpaceDevice] = field(default_factory=list[_SpaceDevice])
    children: list[_Space] = field(default_factory=list["_Space"])


def _index() -> ProjectIndex:
    room = _Space(
        "Living room",
        functions=[_Function("Ceiling light", [_Link(7)])],
        devices=[_SpaceDevice(3)],
    )
    return build_index(
        revision=1,
        group_addresses=[_Ga(7, "3/0/32", "PM 1, Output 1", "DPST-1-1", 0x1820)],
        devices=[_Device(3, "1.0.47", "RaumController")],
        spaces=[_Space("House", children=[room])],  # type: ignore[list-item]
    )
