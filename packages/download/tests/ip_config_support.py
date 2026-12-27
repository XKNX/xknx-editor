from __future__ import annotations

from types import SimpleNamespace
from typing import cast

from xknxeditor.download.ip_config import IpDeviceConfig
from xknxeditor.namespaces.intermediate.application_program_ipconfig_t import (
    ApplicationProgramIpconfig,
)
from xknxeditor.prod import Application

_RECORDED = IpDeviceConfig(
    individual_address=0x1101,
    friendly_name="OpenKNX: IP-Interface (Dev)",
    additional_addresses=tuple(range(239, 223, -1)),
)


def _application(
    *,
    additional: int = 16,
    mask: str = "MV-07B0",
    ipconfig: ApplicationProgramIpconfig = ApplicationProgramIpconfig.TOOL,
    tunnels: tuple[int, ...] = (),
) -> Application:
    """An IP application with ``additional`` additional addresses and tunnelling bus interfaces
    on the AddressIndex ``tunnels``, plus a routing one on the device's own address."""
    bus_interfaces = (
        SimpleNamespace(
            bus_interface=[
                SimpleNamespace(
                    access_type=SimpleNamespace(value="Routing"), address_index=0
                ),
                *(
                    SimpleNamespace(
                        access_type=SimpleNamespace(value="Tunneling"),
                        address_index=index,
                    )
                    for index in tunnels
                ),
            ]
        )
        if tunnels
        else None
    )
    return cast(
        "Application",
        SimpleNamespace(
            manufacturer_id="M-00FA",
            program=SimpleNamespace(
                additional_addresses_count=additional,
                mask_version=mask,
                ipconfig=ipconfig,
                pei_type=0,
                application_number=0xA502,
                application_version=0x13,
                is_secure_enabled=False,
                static=SimpleNamespace(
                    options=SimpleNamespace(supports_extended_property_services=True),
                    bus_interfaces=bus_interfaces,
                ),
            ),
        ),
    )
