"""Read and write connection.json without applying settings to a running connection."""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, cast

from xknx.io.connection import ConnectionType
from xknx.io.const import DEFAULT_MCAST_GRP

from xknxeditor.app.plugins.connection.configured import (
    ConfiguredConnection,
    parse_parameter,
)
from xknxeditor.app.plugins.connection.discovery import (
    DEFAULT_CONTROLLER_IP,
    OLD_PLACEHOLDER_IP,
)
from xknxeditor.app.plugins.connection.ip_server import IpServerSettings
from xknxeditor.app.plugins.connection.secured import (
    from_settings as secured_from_settings,
)
from xknxeditor.app.plugins.connection.usb import UsbTarget
from xknxeditor.app.settings import (
    SettingsProblem,
    has_settings,
    load_settings,
    number,
    report_problem,
    save_changed_settings,
    settings_file,
    settings_lost,
)
from xknxeditor.download.timeouts import BusTimeouts

_SETTINGS = "connection"
# The waits of the bus exchanges in Settings > Connection (``BusTimeouts`` fields), kept as
# "<name>_timeout", and the seconds they may take.
_TIMEOUTS = ("confirmation", "acknowledgement", "response")
TIMEOUT_BOUNDS = (1, 60)


def timeout_seconds(value: object, default: float) -> float:
    """``value`` as a wait in seconds within ``TIMEOUT_BOUNDS``; ``default`` when it is no
    number (a missing or broken setting)."""
    seconds = number(value, *TIMEOUT_BOUNDS)
    return default if seconds is None else seconds


@dataclass
class ConnectionSettings:
    controller_ip: str = DEFAULT_CONTROLLER_IP
    multicast_group: str = DEFAULT_MCAST_GRP
    connection_type: ConnectionType = ConnectionType.TUNNELING
    # The interface used last, however it was chosen: ``host`` or ``host:port``.
    last_interface: str | None = None
    # The address of the found interface clicked last, taken when the one used last is gone.
    preferred_gateway_ip: str | None = None
    usb_target: UsbTarget | None = None
    usb_addresses: dict[str, str] = field(default_factory=dict[str, str])
    usb_local_device: bool = False
    ip_settings: IpServerSettings = field(default_factory=IpServerSettings)
    use_serial_number: bool = True
    # None: the user was not asked yet (no settings saved, or others saved before the answer).
    connect_at_startup: bool | None = True
    use_project_bus: bool = False
    configured: tuple[ConfiguredConnection, ...] = ()
    # Whether an interface is only connected with KNX IP Secure (see secured.py).
    secured_interfaces: Mapping[str, bool] = field(default_factory=dict[str, bool])
    block_bus_writes: bool = False
    protected_group_addresses: str = ""
    timeouts: BusTimeouts = field(default_factory=BusTimeouts)


def _load_protection(settings: ConnectionSettings, data: dict[str, object]) -> None:
    """What keeps the editor from writing to the bus. When the file or one of the two values
    cannot be read, nobody knows what was protected: Block Bus Writes is on then, and the user is
    told."""
    block = data.get("block_bus_writes", False)
    protected = data.get("protected_group_addresses", "")
    known = isinstance(block, bool) and isinstance(protected, str)
    if settings_lost(_SETTINGS) or not known:
        report_problem(SettingsProblem("protection", settings_file(_SETTINGS)))
        settings.block_bus_writes = True
    else:
        settings.block_bus_writes = block is True
    if isinstance(protected, str):
        settings.protected_group_addresses = protected


def _load_connect_at_startup(data: dict[str, object]) -> bool | None:
    """None, so that the user is asked, when there are no settings or the answer is not known."""
    if settings_lost(_SETTINGS) or not has_settings(_SETTINGS):
        return None
    # Settings saved before this one existed connect; it is null while the question is open.
    connect = data.get("connect_at_startup", True)
    return connect if isinstance(connect, bool) else None


def _last_interface(
    data: dict[str, object], settings: ConnectionSettings
) -> str | None:
    """The interface used last. Up to 0.18 the settings only named the address of the one
    clicked last; one typed or configured later is found in the address connected to."""
    last = data.get("last_interface")
    if isinstance(last, str) and last:
        return last
    address = settings.controller_ip.strip()
    if (
        address
        and address != OLD_PLACEHOLDER_IP
        and settings.connection_type is not ConnectionType.ROUTING
    ):
        return address
    return settings.preferred_gateway_ip


def load() -> ConnectionSettings:
    settings = ConnectionSettings()
    data = load_settings(_SETTINGS)
    ip = data.get("controller_ip")
    if isinstance(ip, str) and ip:
        settings.controller_ip = ip
    mcast = data.get("multicast_group")
    if isinstance(mcast, str) and mcast:
        settings.multicast_group = mcast
    ctype = data.get("connection_type")
    if ctype is not None:
        with contextlib.suppress(ValueError):
            settings.connection_type = ConnectionType(ctype)
    clicked = data.get("preferred_gateway_ip")
    if isinstance(clicked, str) and clicked:
        settings.preferred_gateway_ip = clicked
    settings.last_interface = _last_interface(data, settings)
    settings.usb_target = UsbTarget.from_settings(data.get("usb_interface"))
    settings.usb_local_device = data.get("usb_local_device") is True
    settings.ip_settings = IpServerSettings.from_settings(data.get("ip_server"))
    addresses = data.get("usb_interface_addresses")
    if isinstance(addresses, dict):
        settings.usb_addresses = {
            str(key): str(value)
            for key, value in cast(dict[object, object], addresses).items()
        }
    settings.use_serial_number = bool(data.get("serial_number_downloads", True))
    settings.connect_at_startup = _load_connect_at_startup(data)
    settings.use_project_bus = bool(data.get("use_project_bus_connection", False))
    stored = data.get("configured_connections")
    if isinstance(stored, list):
        settings.configured = tuple(
            connection
            for text in cast(list[object], stored)
            if isinstance(text, str)
            and (connection := parse_parameter(text)) is not None
        )
    settings.secured_interfaces = secured_from_settings(data.get("secured_interfaces"))
    _load_protection(settings, data)
    defaults = settings.timeouts
    settings.timeouts = BusTimeouts(
        **{
            name: timeout_seconds(data.get(f"{name}_timeout"), getattr(defaults, name))
            for name in _TIMEOUTS
        }
    )
    return settings


def _to_dict(settings: ConnectionSettings) -> dict[str, Any]:
    return {
        "controller_ip": settings.controller_ip,
        "multicast_group": settings.multicast_group,
        "connection_type": settings.connection_type.value,
        "last_interface": settings.last_interface,
        "preferred_gateway_ip": settings.preferred_gateway_ip,
        "usb_interface": (
            settings.usb_target.to_settings()
            if settings.usb_target is not None
            else None
        ),
        "usb_interface_addresses": dict(settings.usb_addresses),
        "usb_local_device": settings.usb_local_device,
        "ip_server": settings.ip_settings.to_settings(),
        "serial_number_downloads": settings.use_serial_number,
        "connect_at_startup": settings.connect_at_startup,
        "use_project_bus_connection": settings.use_project_bus,
        "configured_connections": [c.to_parameter() for c in settings.configured],
        "secured_interfaces": dict(settings.secured_interfaces),
        "block_bus_writes": settings.block_bus_writes,
        "protected_group_addresses": settings.protected_group_addresses,
        **{f"{name}_timeout": getattr(settings.timeouts, name) for name in _TIMEOUTS},
    }


def save(settings: ConnectionSettings) -> None:
    """Save what changed in ``settings`` since they were loaded or saved last; what another editor
    changed meanwhile stays."""
    # Without settings, the user has not answered yet whether to connect at startup.
    defaults = ConnectionSettings(connect_at_startup=None)
    save_changed_settings(
        _SETTINGS,
        _to_dict(settings),
        _to_dict(defaults),
        by_entry=("secured_interfaces",),
    )
