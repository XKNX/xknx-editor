"""Downloads to devices on KNX RF lines: the interface gets the line's domain address first, and a
new device gets it with its individual address."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from xknx.exceptions import CommunicationError
from xknx.telegram import IndividualAddress

import xknxeditor.app.programming as programming
import xknxeditor.download.commissioning as commissioning
from xknxeditor.app.plugins.connection import service as service_module
from xknxeditor.app.plugins.connection import usb
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project.service import RouteCoupler
from xknxeditor.download.scope import DownloadScope
from xknxeditor.proj.core.service import DeviceKeys

DOMAIN_ADDRESS = bytes.fromhex("00fa12345678")
_DEVICE = SimpleNamespace(
    individual_address="1.2.20",
    name="Sensor",
    app=None,
    download_plugin_required=False,
    factory_image=None,
    second_application=None,
)


_TOOL_KEY, _LOADED, _FDSK = (bytes([n]) * 16 for n in (1, 2, 3))
_SERIAL = bytes.fromhex("00FA0A0B0C0D")


def _service(
    monkeypatch: pytest.MonkeyPatch, domain: bytes | None
) -> tuple[ConnectionService, list[Any], list[bytes]]:
    calls: list[Any] = []
    ensured: list[bytes] = []

    async def capture(*args: Any, **kwargs: Any) -> None:
        calls.append(kwargs)

    async def ensure(xknx: object, domain_address: bytes) -> bool:
        ensured.append(domain_address)
        return True

    def run_now(coro: Coroutine[Any, Any, Any]) -> Future[Any]:
        future: Future[Any] = Future()
        future.set_result(asyncio.run(coro))
        return future

    monkeypatch.setattr(programming, "download_device", capture)
    monkeypatch.setattr(commissioning, "download_individual_address", capture)
    monkeypatch.setattr(usb, "ensure_rf_domain_address", ensure)
    service = ConnectionService()
    service._xknx = MagicMock(current_address=IndividualAddress("1.2.250"))  # pyright: ignore[reportPrivateUsage]
    service.set_logger(MagicMock())
    service.project_rf_domain_address = lambda device: domain
    monkeypatch.setattr(service, "run_async", run_now)
    return service, calls, ensured


def test_a_download_gets_the_lines_domain_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, calls, _ = _service(monkeypatch, DOMAIN_ADDRESS)
    service.program_device(cast(Any, _DEVICE), DownloadScope.FULL)
    (kwargs,) = calls
    assert kwargs["rf_domain_address"] == DOMAIN_ADDRESS


@pytest.mark.parametrize("domain", [DOMAIN_ADDRESS, None])
def test_an_address_download_gets_the_lines_domain_address(
    monkeypatch: pytest.MonkeyPatch, domain: bytes | None
) -> None:
    service, calls, ensured = _service(monkeypatch, domain)
    service.program_device(cast(Any, _DEVICE), DownloadScope.INDIVIDUAL_ADDRESS)
    (kwargs,) = calls
    assert kwargs["domain_address"] == domain
    # the interface gets it before the address is written
    assert ensured == ([domain] if domain is not None else [])


@pytest.mark.parametrize(
    ("keys", "serial", "domain", "secured"),
    [
        (DeviceKeys(_TOOL_KEY, None, _FDSK), _SERIAL, None, [_FDSK, _TOOL_KEY]),
        # As before: the key it was downloaded with comes first.
        (DeviceKeys(_TOOL_KEY, _LOADED, _FDSK), _SERIAL, None, [_LOADED, _FDSK]),
        # Nothing tells the new devices apart: no number, no certificate, or not secured.
        (DeviceKeys(_TOOL_KEY, None, _FDSK), None, None, None),
        (DeviceKeys(_TOOL_KEY, None, None), _SERIAL, None, None),
        (DeviceKeys(None, None, _FDSK), _SERIAL, None, None),
        (None, _SERIAL, None, None),
        # A KNX RF device is reached as before.
        (DeviceKeys(_TOOL_KEY, None, _FDSK), _SERIAL, DOMAIN_ADDRESS, None),
    ],
)
def test_the_address_of_a_device_never_downloaded_securely_goes_with_its_factory_key(
    monkeypatch: pytest.MonkeyPatch,
    keys: DeviceKeys | None,
    serial: bytes | None,
    domain: bytes | None,
    secured: list[bytes] | None,
) -> None:
    """So that it goes to the project's device, not to any other new one that was pressed."""
    service, calls, _ = _service(monkeypatch, domain)
    service.project_keys = lambda _device: keys
    service.program_device(
        cast(Any, _DEVICE), DownloadScope.INDIVIDUAL_ADDRESS, serial_number=serial
    )
    security = calls[0]["security"]
    assert (None if security is None else list(security.keys)) == secured


@pytest.mark.parametrize("domain", [None, DOMAIN_ADDRESS])
def test_an_address_download_compares_the_pressed_device_with_the_project_s(
    monkeypatch: pytest.MonkeyPatch, domain: bytes | None
) -> None:
    """Also without a serial number to go by, with the factory key when it was never downloaded
    securely."""
    service, calls, _ = _service(monkeypatch, domain)
    service.project_keys = lambda _device: DeviceKeys(_TOOL_KEY, None, _FDSK)
    service.program_device(
        cast(Any, _DEVICE),
        DownloadScope.INDIVIDUAL_ADDRESS,
        project_serial_number=_SERIAL,
    )
    (kwargs,) = calls
    assert kwargs["serial_number"] is None
    assert kwargs["project_serial_number"] == _SERIAL
    # A KNX RF device never downloaded securely is reached as before.
    security = kwargs["security"]
    assert (None if security is None else list(security.keys)) == (
        [_FDSK, _TOOL_KEY] if domain is None else None
    )


def test_an_overwrite_goes_to_the_device_at_the_current_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, calls, _ = _service(monkeypatch, None)
    service.project_access_key = lambda: 0x01020304
    service.program_device(
        cast(Any, _DEVICE),
        DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS,
        current_address="1.2.21",
        project_serial_number=_SERIAL,
    )
    assert calls[0]["project_serial_number"] is None
    assert calls[0]["access_key"] == 0x01020304


@pytest.mark.parametrize(
    ("keys", "serial", "domain", "secured"),
    [
        (DeviceKeys(_TOOL_KEY, None, _FDSK), _SERIAL, None, [_FDSK, _TOOL_KEY]),
        (DeviceKeys(_TOOL_KEY, _LOADED, _FDSK), _SERIAL, None, [_LOADED, _FDSK]),
        (DeviceKeys(_TOOL_KEY, None, _FDSK), None, None, None),
        (DeviceKeys(_TOOL_KEY, None, _FDSK), _SERIAL, DOMAIN_ADDRESS, None),
        (None, _SERIAL, None, None),
    ],
)
def test_an_assignment_without_the_queue_compares_the_pressed_device(
    monkeypatch: pytest.MonkeyPatch,
    keys: DeviceKeys | None,
    serial: bytes | None,
    domain: bytes | None,
    secured: list[bytes] | None,
) -> None:
    service, calls, _ = _service(monkeypatch, domain)

    async def capture(*_args: Any, **kwargs: Any) -> None:
        calls.append(kwargs)

    monkeypatch.setattr(commissioning, "program_individual_address", capture)
    service.project_keys = lambda _device: keys
    service.assign_individual_address_for_device(cast(Any, _DEVICE), serial)
    (kwargs,) = calls
    assert kwargs["project_serial_number"] == serial
    security = kwargs["security"]
    assert (None if security is None else list(security.keys)) == secured


def test_without_a_project_there_is_no_domain_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, calls, _ = _service(monkeypatch, DOMAIN_ADDRESS)
    service.project_rf_domain_address = None
    service.program_device(cast(Any, _DEVICE), DownloadScope.FULL)
    assert calls[0]["rf_domain_address"] is None


async def test_the_operation_is_dropped_when_the_interface_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refuse(xknx: object, domain_address: bytes) -> bool:
        raise CommunicationError("refused")

    ran: list[bool] = []

    async def operation() -> None:
        ran.append(True)

    monkeypatch.setattr(usb, "ensure_rf_domain_address", refuse)
    pending = operation()
    with pytest.raises(CommunicationError, match="refused"):
        await service_module._in_rf_domain(  # pyright: ignore[reportPrivateUsage]
            cast(Any, None), DOMAIN_ADDRESS, pending
        )
    assert not ran
    # closed, not left unawaited
    assert pending.cr_frame is None
    await service_module._in_rf_domain(  # pyright: ignore[reportPrivateUsage]
        cast(Any, None), None, operation()
    )
    assert ran == [True]


async def test_download_device_sets_the_domain_address_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []

    async def ensure(xknx: object, domain_address: bytes) -> bool:
        order.append(f"ensure {domain_address.hex()}")
        return True

    async def download(*args: Any, **kwargs: Any) -> object:
        order.append(f"download {kwargs['commission_domain_address']!r}")
        return SimpleNamespace()

    async def no_route(
        xknx: object, couplers: object, limit: int | None, kept: object
    ) -> int | None:
        return limit

    monkeypatch.setattr(usb, "ensure_rf_domain_address", ensure)
    monkeypatch.setattr(programming, "download", download)
    monkeypatch.setattr(programming, "_route_limited", no_route)
    monkeypatch.setattr(programming, "_image_for", lambda *args: None)
    monkeypatch.setattr(programming, "_application", lambda device: None)
    monkeypatch.setattr(programming, "_address", lambda device: "1.2.20")
    from xknxeditor.app import plugin_providers

    monkeypatch.setattr(plugin_providers, "prepared_for", lambda *args, **kwargs: None)
    await programming.download_device(
        cast(Any, None), cast(Any, _DEVICE), rf_domain_address=DOMAIN_ADDRESS
    )
    await programming.download_device(cast(Any, None), cast(Any, _DEVICE))
    assert order == [
        "ensure 00fa12345678",
        f"download {DOMAIN_ADDRESS!r}",
        "download None",
    ]


class _Coupler:
    """A coupler device of the project."""

    individual_address = "1.6.0"


@pytest.mark.parametrize("rf_connection", [False, True])
def test_the_projects_couplers_reach_the_connection(
    monkeypatch: pytest.MonkeyPatch, rf_connection: bool
) -> None:
    from xknxeditor.app import device as device_module
    from xknxeditor.download.communication_path import (
        KnxMedium,
        communication_paths,
    )

    service, _calls, _ = _service(monkeypatch, DOMAIN_ADDRESS)
    monkeypatch.setattr(usb, "is_rf_usb_connection", lambda xknx: rf_connection)
    monkeypatch.setattr(device_module, "Device", _Coupler)
    service.project_route_couplers = lambda: [
        RouteCoupler("1.2.0", "MT-0", "MT-2", False, rf_multi=True),
        RouteCoupler(
            "1.6.0",
            "MT-5",
            "MT-0",
            True,
            ip_system_broadcast=True,
            secure_system_broadcast=True,
        ),
    ]
    coupler = _Coupler()
    service.project_device = lambda address: coupler if address == "1.6.0" else None
    monkeypatch.setattr(service, "_security_for", lambda device: f"keys of {device}")
    service.project_access_key = lambda: 0x01020304
    installation = service._installation()  # pyright: ignore[reportPrivateUsage]
    media = installation.couplers[IndividualAddress("1.2.0")]
    assert (media.primary, media.secondary) == (KnxMedium.TP, KnxMedium.RF)
    assert media.security is None
    assert not media.block_unicast
    secure = installation.couplers[IndividualAddress("1.6.0")]
    assert secure.primary is KnxMedium.IP
    assert secure.block_unicast and secure.block_broadcast
    # reached with the coupler's own keys, and the project's access key
    assert secure.security == f"keys of {coupler}"
    assert secure.access_key == 0x01020304
    assert installation.rf_connection is rf_connection
    # given to the connection before an operation
    service._update_installation()  # pyright: ignore[reportPrivateUsage]
    paths = communication_paths(cast(Any, service._xknx))  # pyright: ignore[reportPrivateUsage]
    assert paths is not None
    assert paths.installation == installation


async def test_the_couplers_are_not_read_on_the_bus_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xknxeditor.download.communication_path import communication_paths

    service, _calls, _ = _service(monkeypatch, DOMAIN_ADDRESS)
    service._xknx = MagicMock(current_address=IndividualAddress("1.2.250"))  # pyright: ignore[reportPrivateUsage]
    read: list[bool] = []

    def couplers() -> list[RouteCoupler]:
        read.append(True)
        return []

    service.project_route_couplers = couplers
    service._loop = asyncio.get_running_loop()  # pyright: ignore[reportPrivateUsage]
    service._update_installation()  # pyright: ignore[reportPrivateUsage]
    assert read == []
    assert communication_paths(cast(Any, service._xknx)) is None  # pyright: ignore[reportPrivateUsage]
    # without a connection or a project nothing is read
    service._loop = None  # pyright: ignore[reportPrivateUsage]
    service._xknx = None  # pyright: ignore[reportPrivateUsage]
    service._update_installation()  # pyright: ignore[reportPrivateUsage]
    assert read == []


def test_an_rf_interface_on_a_domain_of_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, calls, ensured = _service(monkeypatch, DOMAIN_ADDRESS)
    monkeypatch.setattr(usb, "is_rf_usb_connection", lambda xknx: True)
    service._xknx = MagicMock(current_address=IndividualAddress("1.6.250"))  # pyright: ignore[reportPrivateUsage]
    service.project_device = lambda address: None
    service.project_route_couplers = lambda: [
        RouteCoupler("1.2.0", "MT-0", "MT-2", False),
        RouteCoupler("1.6.0", "MT-0", "MT-2", False),
    ]
    service.program_device(cast(Any, _DEVICE), DownloadScope.FULL)
    service.program_device(cast(Any, _DEVICE), DownloadScope.INDIVIDUAL_ADDRESS)
    # it keeps its own domain address: its coupler routes to the device
    assert calls[0]["rf_interface_domain"] is False
    assert ensured == []
    # on the device's own line it takes the device's
    service._xknx = MagicMock(current_address=IndividualAddress("1.2.250"))  # pyright: ignore[reportPrivateUsage]
    service.program_device(cast(Any, _DEVICE), DownloadScope.FULL)
    assert calls[2]["rf_interface_domain"] is True
    # not an RF device: nothing to take
    service.project_rf_domain_address = lambda device: None
    service.program_device(cast(Any, _DEVICE), DownloadScope.FULL)
    assert calls[3]["rf_interface_domain"] is False
    device = SimpleNamespace(**{**vars(_DEVICE), "individual_address": ""})
    service.project_rf_domain_address = lambda device: DOMAIN_ADDRESS
    assert (
        service._interface_domain_address(cast(Any, device))  # pyright: ignore[reportPrivateUsage]
        is None
    )


async def test_download_device_keeps_a_local_interfaces_domain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ensured: list[bytes] = []

    async def ensure(xknx: object, domain_address: bytes) -> bool:
        ensured.append(domain_address)
        return True

    async def download(*args: Any, **kwargs: Any) -> object:
        return SimpleNamespace()

    async def no_route(
        xknx: object, couplers: object, limit: int | None, kept: object
    ) -> int | None:
        return limit

    monkeypatch.setattr(usb, "ensure_rf_domain_address", ensure)
    monkeypatch.setattr(programming, "download", download)
    monkeypatch.setattr(programming, "_route_limited", no_route)
    monkeypatch.setattr(programming, "_image_for", lambda *args: None)
    monkeypatch.setattr(programming, "_application", lambda device: None)
    monkeypatch.setattr(programming, "_address", lambda device: "1.2.20")
    from xknxeditor.app import plugin_providers

    monkeypatch.setattr(plugin_providers, "prepared_for", lambda *args, **kwargs: None)
    await programming.download_device(
        cast(Any, None),
        cast(Any, _DEVICE),
        rf_domain_address=DOMAIN_ADDRESS,
        rf_interface_domain=False,
    )
    assert ensured == []


def test_the_medium_of_the_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    from xknx.io import ConnectionConfig, ConnectionType

    from xknxeditor.download.communication_path import KnxMedium

    medium = service_module._connection_medium  # pyright: ignore[reportPrivateUsage]
    assert medium(None) is KnxMedium.TP
    monkeypatch.setattr(usb, "is_rf_usb_connection", lambda xknx: False)
    routing = MagicMock()
    routing.knxip_interface.connection_config = ConnectionConfig(
        connection_type=ConnectionType.ROUTING
    )
    assert medium(routing) is KnxMedium.IP
    tunnel = MagicMock()
    tunnel.knxip_interface.connection_config = ConnectionConfig(
        connection_type=ConnectionType.TUNNELING
    )
    assert medium(tunnel) is KnxMedium.TP
    monkeypatch.setattr(usb, "is_rf_usb_connection", lambda xknx: True)
    assert medium(tunnel) is KnxMedium.RF


def test_the_rf_modes_and_the_rf_multi_interface(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xknxeditor.download.communication_path import RFMode

    service, _calls, _ = _service(monkeypatch, DOMAIN_ADDRESS)
    monkeypatch.setattr(usb, "is_rf_usb_connection", lambda xknx: True)
    monkeypatch.setattr(usb, "is_rf_multi_usb_connection", lambda xknx: True)
    service.project_rf_device_modes = lambda: {"1.2.20": "MultiFast", "1.2.21": "Ready"}
    installation = service._installation()  # pyright: ignore[reportPrivateUsage]
    assert installation.rf_multi_connection
    assert installation.rf_modes == {
        IndividualAddress("1.2.20"): RFMode.MULTI_FAST,
        IndividualAddress("1.2.21"): RFMode.READY,
    }


def test_the_domain_address_of_an_ip_device_reaches_the_downloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, calls, _ = _service(monkeypatch, None)
    domain = bytes((224, 0, 23, 12))
    service.project_ip_domain_address = lambda device: (domain, True)
    service.program_device(cast(Any, _DEVICE), DownloadScope.FULL)
    service.program_device(cast(Any, _DEVICE), DownloadScope.INDIVIDUAL_ADDRESS)
    assert (calls[0]["ip_domain_address"], calls[0]["ip_system_broadcast"]) == (
        domain,
        True,
    )
    assert (calls[1]["domain_address"], calls[1]["ip_system_broadcast"]) == (
        domain,
        True,
    )
    # not for the interface the connection runs through
    service._xknx = MagicMock(current_address=IndividualAddress("1.2.20"))  # pyright: ignore[reportPrivateUsage]
    assert service._ip_domain_address(cast(Any, _DEVICE)) == (None, False)  # pyright: ignore[reportPrivateUsage]
    service.project_ip_domain_address = None
    service._xknx = None  # pyright: ignore[reportPrivateUsage]
    assert service._ip_domain_address(cast(Any, _DEVICE)) == (None, False)  # pyright: ignore[reportPrivateUsage]


async def test_download_device_commissions_an_ip_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def download(*args: Any, **kwargs: Any) -> object:
        seen.append(kwargs)
        return SimpleNamespace()

    async def no_route(
        xknx: object, couplers: object, limit: int | None, kept: object
    ) -> int | None:
        return limit

    monkeypatch.setattr(programming, "download", download)
    monkeypatch.setattr(programming, "_route_limited", no_route)
    monkeypatch.setattr(programming, "_image_for", lambda *args: None)
    monkeypatch.setattr(programming, "_application", lambda device: None)
    monkeypatch.setattr(programming, "_address", lambda device: "1.2.20")
    from xknxeditor.app import plugin_providers

    monkeypatch.setattr(plugin_providers, "prepared_for", lambda *args, **kwargs: None)
    domain = bytes((224, 0, 23, 12))
    await programming.download_device(
        cast(Any, None),
        cast(Any, _DEVICE),
        ip_domain_address=domain,
        ip_system_broadcast=True,
    )
    assert seen[0]["commission_domain_address"] == domain
    assert seen[0]["commission_ip_system_broadcast"] is True


@pytest.mark.parametrize(
    ("keys", "disable", "expected"),
    [
        (DeviceKeys(None, _LOADED, _FDSK), True, _FDSK),
        # Its certificate is not in the project.
        (DeviceKeys(None, _LOADED, None), True, None),
        (DeviceKeys(_LOADED, _LOADED, _FDSK), False, None),
    ],
)
def test_only_a_device_switched_to_plain_gets_its_factory_key_back(
    monkeypatch: pytest.MonkeyPatch,
    keys: DeviceKeys,
    disable: bool,
    expected: bytes | None,
) -> None:
    service, calls, _ = _service(monkeypatch, None)
    service.project_keys = lambda _device: keys
    service.program_device(
        cast(Any, _DEVICE),
        DownloadScope.APPLICATION,
        tool_key=keys.tool_key,
        disable_security=disable,
    )
    (kwargs,) = calls
    assert (kwargs["disable_security"], kwargs["factory_key"]) == (disable, expected)
