"""Reading the maximum APDU length a tunnelling server reports."""

from __future__ import annotations

import asyncio
import types
from typing import Any, ClassVar

import pytest
from xknx import XKNX
from xknx.exceptions import CommunicationError
from xknx.io import self_description
from xknx.io.transport import TCPTransport
from xknx.io.tunnel import TCPTunnel, UDPTunnel
from xknx.knxip import (
    DIB,
    HPAI,
    DescriptionRequest,
    DescriptionResponse,
    DIBDeviceInformation,
    DIBServiceFamily,
    DIBSuppSVCFamilies,
    DIBTunnelingInfo,
    KNXIPFrame,
    TunnellingFeatureGet,
    TunnellingFeatureResponse,
    TunnellingFeatureType,
)

from xknxeditor.app.plugins.connection import interface
from xknxeditor.app.plugins.connection.interface import (
    STANDARD_FRAME_APDU_LENGTH,
    interface_apdu_limit,
    read_device_management_max_apdu_length,
    read_interface_max_apdu_length,
    read_tunnel_max_apdu_length,
    read_tunnelling_info_max_apdu_length,
)


class _Transport(TCPTransport):
    """A tunnel's transport: it answers the feature query when ``reply`` is set, and a
    description request with ``dibs`` when they are given."""

    def __init__(self, reply: bool, dibs: list[DIB] | None = None) -> None:
        super().__init__(remote_addr=("127.0.0.1", 3671))
        self.reply = reply
        self.dibs = dibs
        self.sent: list[KNXIPFrame] = []

    def send(self, knxipframe: KNXIPFrame, addr: tuple[str, int] | None = None) -> None:
        self.sent.append(knxipframe)
        if isinstance(knxipframe.body, DescriptionRequest):
            if self.dibs is not None:
                description = DescriptionResponse()
                description.dibs = self.dibs
                asyncio.get_running_loop().call_soon(
                    self.handle_knxipframe,
                    KNXIPFrame.init_from_body(description),
                    HPAI(),
                )
            return
        if not self.reply:
            return
        response = TunnellingFeatureResponse(
            communication_channel_id=7,
            feature_type=TunnellingFeatureType.MAX_APDU_LENGTH,
            data=(248).to_bytes(2, "big"),
        )
        asyncio.get_running_loop().call_soon(
            self.handle_knxipframe, KNXIPFrame.init_from_body(response), HPAI()
        )


def _tunnel(transport: _Transport) -> TCPTunnel:
    tunnel = TCPTunnel(
        XKNX(),
        cemi_received_callback=lambda _raw: None,
        gateway_ip="127.0.0.1",
        gateway_port=3671,
    )
    tunnel.transport = transport
    tunnel.communication_channel = 7
    return tunnel


def test_reads_the_reported_length() -> None:
    async def run() -> tuple[int | None, list[KNXIPFrame]]:
        transport = _Transport(reply=True)
        return await read_tunnel_max_apdu_length(_tunnel(transport)), transport.sent

    length, sent = asyncio.run(run())
    assert length == 248
    assert isinstance(sent[0].body, TunnellingFeatureGet)
    assert sent[0].body.feature_type == TunnellingFeatureType.MAX_APDU_LENGTH


def test_no_answer_gives_none() -> None:
    async def run() -> int | None:
        return await read_tunnel_max_apdu_length(_tunnel(_Transport(reply=False)))

    assert asyncio.run(run()) is None
    assert asyncio.run(read_tunnel_max_apdu_length(None)) is None


def test_reported_length_is_the_limit() -> None:
    assert interface_apdu_limit(248, tunnelling=True) == 248
    assert interface_apdu_limit(15, tunnelling=False) == 15


def test_tunnel_without_report_uses_standard_frames() -> None:
    # Tunnelling v1 (knxd) cannot report its maximum; a long frame can take its TP link down.
    assert (
        interface_apdu_limit(None, tunnelling=True) == STANDARD_FRAME_APDU_LENGTH == 15
    )


def test_routing_without_report_stays_unlimited() -> None:
    assert interface_apdu_limit(None, tunnelling=False) is None


class _DeviceManagement:
    """A device management connection to a server whose device object answers ``answer``
    (bytes), or fails with it (an exception)."""

    answer: bytes | Exception = b""
    opened: ClassVar[list[dict[str, Any]]] = []
    reads: ClassVar[list[tuple[int, int]]] = []

    def __init__(self, **kwargs: Any) -> None:
        self.opened.append(kwargs)

    async def __aenter__(self) -> _DeviceManagement:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def read_property(self, object_type: int, property_id: int) -> bytes:
        self.reads.append((int(object_type), int(property_id)))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def device_management(monkeypatch: pytest.MonkeyPatch) -> type[_DeviceManagement]:
    _DeviceManagement.answer = b""
    _DeviceManagement.opened = []
    _DeviceManagement.reads = []
    monkeypatch.setattr(interface, "UDPDeviceManagementConnection", _DeviceManagement)
    monkeypatch.setattr(interface, "TCPDeviceManagementConnection", _DeviceManagement)
    return _DeviceManagement


def _udp_tunnel() -> UDPTunnel:
    return UDPTunnel(
        XKNX(),
        cemi_received_callback=lambda _raw: None,
        gateway_ip="192.0.2.10",
        gateway_port=3671,
        local_ip="192.0.2.20",
        route_back=True,
    )


def test_a_v1_server_answers_over_device_management(
    device_management: type[_DeviceManagement],
) -> None:
    # Object 0 (device), PID_MAX_APDU_LENGTH (56), a 2-octet unsigned value.
    device_management.answer = (254).to_bytes(2, "big")
    assert asyncio.run(read_device_management_max_apdu_length(_udp_tunnel())) == 254
    assert device_management.reads == [(0, 56)]
    assert device_management.opened == [
        {
            "gateway_ip": "192.0.2.10",
            "gateway_port": 3671,
            "local_ip": "192.0.2.20",
            "route_back": True,
        }
    ]
    # Over TCP, a connection of its own to the same server.
    device_management.opened.clear()
    tcp = _tunnel(_Transport(reply=False))
    assert asyncio.run(read_device_management_max_apdu_length(tcp)) == 254
    assert device_management.opened == [
        {"gateway_ip": "127.0.0.1", "gateway_port": 3671}
    ]


@pytest.mark.parametrize(
    "answer",
    [CommunicationError("no device management"), TimeoutError(), b"\x0f", b"\x00\x00"],
)
def test_no_device_management_answer_gives_none(
    device_management: type[_DeviceManagement], answer: bytes | Exception
) -> None:
    device_management.answer = answer
    assert asyncio.run(read_device_management_max_apdu_length(_udp_tunnel())) is None


def test_only_tunnels_are_asked_over_device_management(
    device_management: type[_DeviceManagement],
) -> None:
    assert asyncio.run(read_device_management_max_apdu_length(None)) is None
    assert device_management.opened == []


def _tunnelling_info(max_apdu_length: int) -> DIBTunnelingInfo:
    dib = DIBTunnelingInfo()
    dib.max_apdu_length = max_apdu_length
    return dib


def test_reads_the_length_of_the_tunnelling_info_dib() -> None:
    async def run() -> tuple[int | None, list[KNXIPFrame]]:
        dibs: list[DIB] = [DIBDeviceInformation(), _tunnelling_info(55)]
        transport = _Transport(reply=True, dibs=dibs)
        return await read_tunnelling_info_max_apdu_length(
            _tunnel(transport)
        ), transport.sent

    length, sent = asyncio.run(run())
    assert length == 55
    assert [type(frame.body) for frame in sent] == [DescriptionRequest]


@pytest.mark.parametrize(
    "dibs",
    [[DIBDeviceInformation()], [_tunnelling_info(0)], None],
    ids=["no tunnelling info", "length 0", "no description"],
)
def test_no_tunnelling_info_length_gives_none(
    monkeypatch: pytest.MonkeyPatch, dibs: list[DIB] | None
) -> None:
    monkeypatch.setattr(self_description, "DESCRIPTION_TIMEOUT", 0.01)

    async def run() -> int | None:
        return await read_tunnelling_info_max_apdu_length(
            _tunnel(_Transport(reply=True, dibs=dibs))
        )

    assert asyncio.run(run()) is None
    assert asyncio.run(read_tunnelling_info_max_apdu_length(None)) is None


def _described(length: int | None = None, version: int | None = None) -> Any:
    async def describe(_interface: object) -> interface.TunnelDescription:
        return interface.TunnelDescription(length, version)

    return describe


def _feature(asked: list[str], length: int | None) -> Any:
    async def feature(_interface: object) -> int | None:
        asked.append("feature")
        return length

    return feature


def test_the_tunnelling_info_dib_comes_first(
    monkeypatch: pytest.MonkeyPatch, device_management: type[_DeviceManagement]
) -> None:
    device_management.answer = (254).to_bytes(2, "big")
    asked: list[str] = []
    monkeypatch.setattr(interface, "read_tunnel_max_apdu_length", _feature(asked, 248))
    monkeypatch.setattr(interface, "describe_tunnel", _described(55, 2))
    assert asyncio.run(read_interface_max_apdu_length(_udp_tunnel())) == 55
    assert asked == []
    assert device_management.opened == []


def test_a_tunnelling_v2_server_is_asked_with_the_feature_query_only(
    monkeypatch: pytest.MonkeyPatch, device_management: type[_DeviceManagement]
) -> None:
    device_management.answer = (254).to_bytes(2, "big")
    asked: list[str] = []
    monkeypatch.setattr(interface, "describe_tunnel", _described(None, 2))
    monkeypatch.setattr(interface, "read_tunnel_max_apdu_length", _feature(asked, 248))
    assert asyncio.run(read_interface_max_apdu_length(_udp_tunnel())) == 248
    # Without an answer to the feature query, its device object is not read.
    monkeypatch.setattr(interface, "read_tunnel_max_apdu_length", _feature(asked, None))
    assert asyncio.run(read_interface_max_apdu_length(_udp_tunnel())) is None
    assert device_management.opened == []


def test_a_tunnelling_v1_server_is_asked_for_its_device_object_only(
    monkeypatch: pytest.MonkeyPatch, device_management: type[_DeviceManagement]
) -> None:
    device_management.answer = (254).to_bytes(2, "big")
    asked: list[str] = []
    monkeypatch.setattr(interface, "describe_tunnel", _described(None, 1))
    monkeypatch.setattr(interface, "read_tunnel_max_apdu_length", _feature(asked, 248))
    assert asyncio.run(read_interface_max_apdu_length(_udp_tunnel())) == 254
    assert asked == []


def test_without_a_description_both_are_tried(
    monkeypatch: pytest.MonkeyPatch, device_management: type[_DeviceManagement]
) -> None:
    device_management.answer = (254).to_bytes(2, "big")
    asked: list[str] = []
    monkeypatch.setattr(interface, "describe_tunnel", _described())
    monkeypatch.setattr(interface, "read_tunnel_max_apdu_length", _feature(asked, 248))
    assert asyncio.run(read_interface_max_apdu_length(_udp_tunnel())) == 248
    assert device_management.opened == []
    monkeypatch.setattr(interface, "read_tunnel_max_apdu_length", _feature(asked, None))
    assert asyncio.run(read_interface_max_apdu_length(_udp_tunnel())) == 254


def _families(**versions: int) -> DIBSuppSVCFamilies:
    dib = DIBSuppSVCFamilies()
    dib.families = [
        DIBSuppSVCFamilies.Family(DIBServiceFamily[name], version)
        for name, version in versions.items()
    ]
    return dib


@pytest.mark.parametrize(
    ("families", "tunnelling"),
    [({"TUNNELING": 2}, 2), ({"CORE": 2, "TUNNELING": 1}, 1)],
    ids=["tunnelling v2", "core v2"],
)
def test_a_v2_server_without_the_dib_is_asked_for_it_by_search(
    monkeypatch: pytest.MonkeyPatch, families: dict[str, int], tunnelling: int
) -> None:
    searched: list[object] = []

    class Search:
        def __init__(self, **kwargs: object) -> None:
            searched.append(kwargs)

        async def request(self) -> Any:
            return types.SimpleNamespace(dibs=[_tunnelling_info(55)])

    monkeypatch.setattr(interface, "SearchExtendedQuery", Search)

    async def run() -> interface.TunnelDescription:
        tunnel = _udp_tunnel()
        tunnel.transport = _Transport(
            reply=False, dibs=[DIBDeviceInformation(), _families(**families)]
        )
        return await interface.describe_tunnel(tunnel)

    described = asyncio.run(run())
    assert described == interface.TunnelDescription(55, tunnelling)
    assert len(searched) == 1


def test_a_v1_server_without_the_dib_is_not_searched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    searched: list[object] = []
    monkeypatch.setattr(
        interface, "SearchExtendedQuery", lambda **kwargs: searched.append(kwargs)
    )

    async def run() -> interface.TunnelDescription:
        tunnel = _udp_tunnel()
        tunnel.transport = _Transport(
            reply=False, dibs=[_families(CORE=1, TUNNELING=1)]
        )
        return await interface.describe_tunnel(tunnel)

    assert asyncio.run(run()) == interface.TunnelDescription(None, 1)
    assert searched == []
