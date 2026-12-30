from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from xknxeditor.app.device import ComObjectFlags
from xknxeditor.app.plugins.project.commissioning import pending_download_text
from xknxeditor.app.plugins.project.service_mixins.downloads import (
    RouterWithoutSecuredRouting,
)
from xknxeditor.app.plugins.project.service_mixins.group_links import (
    CouplerWithoutFilterTable,
    OutgrownGroupTables,
)
from xknxeditor.app.plugins.project.service_mixins.security import OutgrownTables
from xknxeditor.app.plugins.project.service_mixins.topology import UnderpoweredSegment
from xknxeditor.proj.core.addressing import GroupAddressStyle, parse_ga
from xknxeditor.proj.core.service import DeviceLinkInfo


@dataclass
class _Ga:
    id: int
    address: str
    name: str
    datapoint_type: str | None = None
    # Its raw value: that of ``address`` unless given.
    raw: int | None = None
    # Marked as written by another program (on itself or a group above it).
    has_another_program_sender: bool = False

    def __post_init__(self) -> None:
        if self.raw is None:
            self.raw = parse_ga(self.address, GroupAddressStyle.THREE_LEVEL)


@dataclass
class _ComObject:
    db_id: int | None
    flags: ComObjectFlags = field(default_factory=ComObjectFlags)
    number: int = 0
    name: str = ""
    object_size: str = ""


@dataclass
class _Device:
    node_id: int
    name: str
    com_objects: list[_ComObject]
    individual_address: str = ""
    inactive: set[int] = field(default_factory=set)
    program_ref: str | None = None
    has_application: bool = True

    @property
    def display_name(self) -> str:
        return self.name

    def get_visible_com_objects(self) -> list[_ComObject]:
        return [co for co in self.com_objects if co.db_id not in self.inactive]


@dataclass
class _Project:
    revision: int = 1
    loading: bool = False
    is_open: bool = True
    devices: list[Any] = field(default_factory=list)
    group_addresses: list[_Ga] = field(default_factory=list)
    links: list[DeviceLinkInfo] = field(default_factory=list)
    link_reads: int = 0
    unloaded_devices: list[Any] = field(default_factory=list)
    pending: dict[int, tuple[str, ...]] = field(default_factory=dict)
    guid: str = "guid-1"
    fixed_ips: dict[int, dict[str, str]] = field(default_factory=dict)
    couplers: list[CouplerWithoutFilterTable] = field(default_factory=list)
    routers: list[RouterWithoutSecuredRouting] = field(default_factory=list)
    outgrown: list[OutgrownTables] = field(default_factory=list)
    outgrown_groups: list[OutgrownGroupTables] = field(default_factory=list)
    additional: dict[int, dict[int, str]] = field(default_factory=dict)
    underpowered: list[UnderpoweredSegment] = field(default_factory=list)

    @property
    def io_lock(self) -> Any:
        """Taken by the background task while ``loading``."""
        return SimpleNamespace(
            acquire=lambda blocking=True: not self.loading, release=lambda: None
        )

    def additional_addresses_in_use(self) -> dict[int, dict[int, str]]:
        return self.additional

    def fixed_ip_configs(self) -> dict[int, dict[str, str]]:
        return self.fixed_ips

    def couplers_without_filter_table(self) -> list[CouplerWithoutFilterTable]:
        return self.couplers

    def routers_without_secured_routing(self) -> list[RouterWithoutSecuredRouting]:
        return self.routers

    def outgrown_security_tables(self) -> list[OutgrownTables]:
        return self.outgrown

    def outgrown_group_tables(self) -> list[OutgrownGroupTables]:
        return self.outgrown_groups

    def underpowered_segments(self) -> list[UnderpoweredSegment]:
        return self.underpowered

    def pending_downloads(self) -> dict[int, tuple[str, ...]]:
        return self.pending

    def pending_download_text(self, node_id: int) -> str:
        return pending_download_text(self.pending[node_id])

    def device_links(self) -> list[DeviceLinkInfo]:
        self.link_reads += 1
        return self.links

    def get_project_metadata(self) -> Any:
        return SimpleNamespace(guid=self.guid, id="P-1")


def _link(
    com_object_id: int, ga_id: int, *, sending: bool, transmit: bool = False
) -> DeviceLinkInfo:
    return DeviceLinkInfo(
        device_id=1,
        group_address_id=ga_id,
        is_sending=sending,
        communication=True,
        read=False,
        write=True,
        transmit=transmit,
        update=False,
        com_object_id=com_object_id,
    )


def _no_source_project() -> _Project:
    return _Project(
        devices=[_Device(1, "Device", [_ComObject(12), _ComObject(13)], "1.1.1")],
        group_addresses=[
            _Ga(2, "1/1/2", "Visualisation", "1.001", raw=0x0902),
            _Ga(3, "1/1/3", "Nobody", "1.001", raw=0x0903),
        ],
        links=[_link(12, 2, sending=False), _link(13, 3, sending=False)],
    )
