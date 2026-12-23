"""The links a coupler's filter table is computed from: group objects and bus interfaces."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy import event

from editor_gui.plugins.project.service import GroupAddressInfo, ProjectService
from editor_gui.plugins.project.service_mixins import group_links
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.test_application_change import _setup
from xknxeditor.download.filter_table import (
    addresses_in_filter_table,
    compute_coupler_filter_table,
)
from xknxeditor.proj.core.service import AdditionalAddressInfo

_SHARED, _TUNNEL, _SPARE, _OWN = 0x0801, 0x0A03, 0x0A04, 0x0A05
_COUPLER = 0x1100  # 1.1.0


def _info(index: int, octet: int | None) -> AdditionalAddressInfo:
    address = None if octet is None else f"1.0.{octet}"
    return AdditionalAddressInfo(index, address, octet, "", "")


def _service(monkeypatch: pytest.MonkeyPatch) -> Any:
    actuator = SimpleNamespace(
        node_id=1,
        individual_address="1.1.5",
        com_objects=[SimpleNamespace(db_id=10)],
    )
    router = SimpleNamespace(node_id=2, individual_address="1.0.1", com_objects=[])
    sensor = SimpleNamespace(
        node_id=3, individual_address="1.0.7", com_objects=[SimpleNamespace(db_id=30)]
    )
    links = {10: [_SHARED, _TUNNEL, _SPARE, _OWN], 30: [_SHARED]}
    monkeypatch.setattr(
        group_links,
        "_bus_interfaces",
        lambda device: (
            [
                ("BI-0", "DeviceManagement", 0),
                ("BI-1", "Tunneling", 1),
                ("BI-2", "Tunneling", 2),
            ]
            if device is router
            else []
        ),
    )
    service = cast(Any, SimpleNamespace())
    service._pid = "P"
    service._io_lock = RLock()
    service.devices = [actuator, router, sensor]
    service.unloaded_devices = []
    service.device_links = lambda: [
        SimpleNamespace(device_id=co // 10, com_object_id=co, group_address_id=ga)
        for co, addresses in links.items()
        for ga in addresses
    ]
    service.group_addresses = [
        SimpleNamespace(id=ga, raw=ga) for ga in (_SHARED, _TUNNEL, _SPARE, _OWN)
    ]
    service._bus_interface_group_addresses = lambda device: (
        ProjectService._bus_interface_group_addresses(  # pyright: ignore[reportPrivateUsage]
            service, device
        )
    )
    service._svc = SimpleNamespace(
        # The tunnel on additional address 1 is set, the one on 2 is not.
        bus_interface_group_addresses=lambda pid, node: (
            {"BI-0": [_OWN], "BI-1": [_TUNNEL], "BI-2": [_SPARE]} if node == 2 else {}
        ),
        additional_addresses=lambda pid, node: [_info(1, 250), _info(2, None)],
    )
    return service


def test_bus_interface_links_count_for_their_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service(monkeypatch)
    links = ProjectService._all_device_group_addresses(  # pyright: ignore[reportPrivateUsage]
        service
    )
    assert links[0x1105] == {_SHARED, _TUNNEL, _SPARE, _OWN}
    # The device's own interface and the tunnel with an address; not the one without.
    assert links[0x1001] == {_TUNNEL, _OWN}
    assert links[0x1007] == {_SHARED}


def test_a_tunnel_partner_lets_an_address_through_the_coupler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service(monkeypatch)
    links = ProjectService._all_device_group_addresses(  # pyright: ignore[reportPrivateUsage]
        service
    )
    table = compute_coupler_filter_table(_COUPLER, links)
    # A visualisation on the router's tunnel is the only partner of 1/2/3 and 1/2/5.
    assert addresses_in_filter_table(table) == [_SHARED, _TUNNEL, _OWN]


def _links_and_queries(project: ProjectService) -> tuple[list[set[int]], int]:
    """The group addresses of each device, and how many queries reading them took."""
    assert project.devices  # built before, so only the links are counted
    assert project._pid is not None
    engine = project._svc._state(project._pid).engine
    queries: list[str] = []

    def record(*args: Any) -> None:
        queries.append(str(args[2]))

    event.listen(engine, "after_cursor_execute", record)
    try:
        links = project._all_device_group_addresses()
    finally:
        event.remove(engine, "after_cursor_execute", record)
    return list(links.values()), len(queries)


def test_more_links_take_no_more_queries(tmp_path: Path) -> None:
    catalog, project, _ = _setup(tmp_path)
    try:
        (device,) = project.devices
        first, second = [co.db_id for co in device.com_objects if co.db_id is not None][
            :2
        ]
        shared, tunnel, spare, _unlinked = [
            project.create_group_address(address, "GA")
            for address in ("1/0/1", "1/2/3", "1/2/4", "1/2/5")
        ]
        assert shared is not None and tunnel is not None and spare is not None
        assert project.link_com_object_to_ga(first, shared) is not None
        links, queries = _links_and_queries(project)
        assert links == [{_SHARED}]
        for com_object, ga in ((first, tunnel), (second, tunnel), (second, spare)):
            assert project.link_com_object_to_ga(com_object, ga) is not None
        assert _links_and_queries(project) == ([{_SHARED, _TUNNEL, _SPARE}], queries)
    finally:
        project.close()
        catalog._service.close()


def test_an_import_cannot_start_while_the_links_are_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An import that starts between two of the reads would leave devices without their links,
    and the table computed from them would block addresses."""
    catalog, project, _ = _setup(tmp_path)
    try:
        (device,) = project.devices
        com_object = next(co.db_id for co in device.com_objects if co.db_id is not None)
        shared = project.create_group_address("1/0/1", "GA")
        assert shared is not None
        assert project.link_com_object_to_ga(com_object, shared) is not None
        held: list[bool] = []

        def read(_project_id: str, _device_id: int) -> dict[str, list[int]]:
            # The lock is reentrant, so only another thread can tell that it is held.
            with ThreadPoolExecutor(max_workers=1) as other:
                held.append(other.submit(lambda: project.loading).result())
            return {}

        monkeypatch.setattr(project._svc, "bus_interface_group_addresses", read)
        assert list(project._all_device_group_addresses().values()) == [{_SHARED}]
        assert held == [True]
        assert not project.loading
    finally:
        project.close()
        catalog._service.close()


def test_no_project_no_interface_links(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(monkeypatch)
    service._pid = None
    router = service.devices[1]
    assert (
        ProjectService._bus_interface_group_addresses(  # pyright: ignore[reportPrivateUsage]
            service, router
        )
        == set()
    )


def _segment_service(segment_coupler: bool) -> Any:
    """Line 1.1: main segment 1 with the line coupler 1.1.0 and a sensor 1.1.7, sub segment 2
    with the segment coupler 1.1.100 and an actuator 1.1.105; a sensor 1.2.3 on line 1.2."""
    devices = {
        1: ("1.1.0", 1, set[int]()),
        2: ("1.1.7", 1, {_SHARED}),
        3: ("1.1.100", 2, set[int]()),
        4: ("1.1.105", 2, {_SHARED, _TUNNEL, _SPARE}),
        5: ("1.2.3", 3, {_TUNNEL}),
    }
    service = cast(Any, SimpleNamespace())
    service._pid = "P"
    service.devices = [
        SimpleNamespace(node_id=node, individual_address=address, name=f"Device {node}")
        for node, (address, _segment, _links) in devices.items()
    ]
    service.unloaded_devices = []
    service.device_segments = lambda: {
        node: segment for node, (_a, segment, _l) in devices.items()
    }
    service.segment_medium = lambda segment: ("MT-0", segment != 2)
    service._svc = SimpleNamespace(
        device_programs=lambda pid: {node: f"H2P-{node}" for node in devices},
    )
    service._coupler_device = lambda program: (
        SimpleNamespace(segment_coupler=segment_coupler)
        if program in ("H2P-1", "H2P-3")
        else None
    )
    service._coupled_segment = lambda device: ProjectService._coupled_segment(  # pyright: ignore[reportPrivateUsage]
        service, device
    )
    service._coupler_sides = lambda device, address, links=None: (
        ProjectService._coupler_sides(  # pyright: ignore[reportPrivateUsage]
            service, device, address, links
        )
    )
    service._all_device_group_addresses = lambda: {
        int(address.split(".")[0]) << 12
        | int(address.split(".")[1]) << 8
        | int(address.split(".")[2]): links
        for address, _segment, links in devices.values()
    }
    service.passed: list[tuple[int, int | None]] = []

    def _pass_through(address: int, segment: int | None) -> tuple[list[int], list[int]]:
        service.passed.append((address, segment))
        return [], [_OWN] if segment == 2 else []

    service._coupler_pass_through = _pass_through
    service.find_device_by_node_id = lambda node: next(
        (d for d in service.devices if d.node_id == node), None
    )
    service.group_addresses = [
        GroupAddressInfo(id=1, address="1/0/1", name="Shared", raw=_SHARED),
        GroupAddressInfo(
            id=2, address="1/2/3", name="Tunnel", datapoint_type="DPST-1-1", raw=_TUNNEL
        ),
        GroupAddressInfo(id=3, address="1/2/5", name="Own", raw=_OWN),
    ]
    service.is_coupler = lambda node: ProjectService.is_coupler(service, node)
    service.revision = 0
    service._revision_cache = {}
    service._coupler_node_ids = (
        lambda: ProjectService._coupler_node_ids(service)  # pyright: ignore[reportPrivateUsage]
    )
    service._routed_group_addresses_for = lambda device, address, links=None: (
        ProjectService._routed_group_addresses_for(  # pyright: ignore[reportPrivateUsage]
            service, device, address, links
        )
    )
    service.coupler_filter_table = lambda node: ProjectService.coupler_filter_table(
        service, node
    )
    service._pending_downloads = {}
    service.pending_downloads = lambda: service._pending_downloads
    service.couplers_needing_download = lambda: (
        ProjectService.couplers_needing_download(service)
    )
    service.pending_download_text = lambda node: ProjectService.pending_download_text(
        service, node
    )
    return service


def _routed(service: Any, node: int) -> list[int] | None:
    device = service.devices[node - 1]
    address = int(device.individual_address.split(".")[2]) | 0x1100
    table = ProjectService._filter_table_for(  # pyright: ignore[reportPrivateUsage]
        service, device, address
    )
    return None if table is None else addresses_in_filter_table(table)


def test_a_segment_coupler_filters_between_its_segment_and_the_rest() -> None:
    service = _segment_service(segment_coupler=True)
    # 1/0/1 and 1/2/3 have partners outside the sub segment, 1/2/4 has none; 1/2/5 is the
    # sub segment's additional address.
    assert _routed(service, 3) == [_SHARED, _TUNNEL, _OWN]
    assert service.passed == [(0x1164, 2)]


@pytest.mark.parametrize("node", [2, 4, 5])
def test_a_device_without_product_data_is_on_its_side_of_every_coupler(
    node: int,
) -> None:
    service = _segment_service(segment_coupler=True)
    unloaded = service.devices.pop(node - 1)
    service.unloaded_devices = [unloaded]
    by_node = {device.node_id: device for device in service.devices}
    for coupler, address, routed in (
        (3, 0x1164, [_SHARED, _TUNNEL, _OWN]),
        (1, 0x1100, [_TUNNEL]),
    ):
        assert (
            ProjectService._routed_group_addresses_for(  # pyright: ignore[reportPrivateUsage]
                service, by_node[coupler], address
            )
            == routed
        )


def test_a_security_proxy_translates_the_same_without_product_data() -> None:
    service = _segment_service(segment_coupler=True)
    coupler = service.devices[2]  # 1.1.100
    coupler.app = SimpleNamespace(
        program=SimpleNamespace(max_security_proxy_group_key_table_entries=64)
    )
    service.security_proxy_coupler = lambda device: device is coupler
    service._com_object_can_send = None
    service._tunnel_senders = dict
    service._svc.security_proxy_table = lambda pid, node, crossing, *_: crossing
    proxy = lambda: ProjectService._security_proxy(service, coupler)  # noqa: E731  # pyright: ignore[reportPrivateUsage]
    assert proxy() == {_SHARED, _TUNNEL}
    service.unloaded_devices = [service.devices.pop()]  # 1.2.3, the partner on 1/2/3
    assert proxy() == {_SHARED, _TUNNEL}


def test_the_line_coupler_filters_the_whole_line() -> None:
    service = _segment_service(segment_coupler=True)
    # Both segments are behind the line coupler: only 1/2/3 crosses it (to line 1.2).
    assert _routed(service, 1) == [_TUNNEL]
    assert service.passed == [(0x1100, None)]


def test_no_table_for_other_devices() -> None:
    # A device in a sub segment that is no segment coupler, and one on a main segment.
    assert _routed(_segment_service(segment_coupler=False), 3) is None
    assert _routed(_segment_service(segment_coupler=True), 2) is None


def test_coupler_filter_table_lists_named_entries() -> None:
    service = _segment_service(segment_coupler=True)
    table = service.coupler_filter_table(3)  # the segment coupler 1.1.100
    assert table is not None
    assert (table.device_address, table.device_name) == ("1.1.100", "Device 3")
    assert [(e.address, e.name, e.datapoint_type) for e in table.entries] == [
        ("1/0/1", "Shared", None),
        ("1/2/3", "Tunnel", "DPST-1-1"),
        ("1/2/5", "Own", None),
    ]


def test_coupler_filter_table_is_none_for_a_non_coupler() -> None:
    service = _segment_service(segment_coupler=True)
    assert service.coupler_filter_table(2) is None  # the sensor 1.1.7


def test_is_coupler_distinguishes_couplers_from_devices() -> None:
    service = _segment_service(segment_coupler=True)
    assert service.is_coupler(1) is True  # line coupler 1.1.0
    assert service.is_coupler(3) is True  # segment coupler 1.1.100
    assert service.is_coupler(2) is False  # sensor 1.1.7
    assert service.is_coupler(5) is False  # sensor 1.2.3


def test_a_routed_address_without_a_project_group_address_falls_back() -> None:
    service = _segment_service(segment_coupler=True)
    # Drop the project group address for 1/2/3: the routed entry keeps a three-level address.
    service.group_addresses = [g for g in service.group_addresses if g.raw != _TUNNEL]
    table = service.coupler_filter_table(3)
    assert table is not None
    tunnel = next(e for e in table.entries if e.raw == _TUNNEL)
    assert (tunnel.address, tunnel.name, tunnel.datapoint_type) == ("1/2/3", "", None)


def test_couplers_need_download_when_a_routed_device_is_unsynced() -> None:
    service = _segment_service(segment_coupler=True)
    assert service.couplers_needing_download() == frozenset()
    # The sensor 1.2.3 (links 1/2/3, which crosses both couplers) has unsynced group
    # communication: both couplers that route it are flagged.
    service._pending_downloads = {5: ("group_communication",)}
    service.revision = 1  # a fresh revision, past the cached empty result
    assert service.couplers_needing_download() == frozenset({1, 3})


def test_pending_text_shows_the_filter_table_hint_for_a_stale_coupler() -> None:
    service = _segment_service(segment_coupler=True)
    service._pending_downloads = {5: ("group_communication",)}
    # The line coupler 1.1.0 has nothing of its own pending, only its filter table is stale.
    assert service.pending_download_text(1) == S.FILTER_TABLE_PENDING
    # A non-coupler with nothing pending has no marker.
    assert service.pending_download_text(2) == ""
