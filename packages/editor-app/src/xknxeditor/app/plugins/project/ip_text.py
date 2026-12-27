"""Why a value of an IP device's settings is never right, as its details, the MCP tools and Health
say it."""

from __future__ import annotations

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.proj.core.ip_settings import IpFault


def ip_fault_text(fault: IpFault, value: str) -> str | None:
    """The reason for ``value``, the address or subnet mask; None for a fault that is not one of
    a single value."""
    match fault:
        case IpFault.MULTICAST:
            return S.IP_MULTICAST.format(address=value)
        case IpFault.LOOPBACK:
            return S.IP_LOOPBACK.format(address=value)
        case IpFault.BROADCAST:
            return S.IP_BROADCAST.format(address=value)
        case IpFault.UNSPECIFIED:
            return S.IP_UNSPECIFIED.format(address=value)
        case IpFault.INVALID_MASK:
            return S.IP_INVALID_MASK.format(mask=value)
        case _:
            return None
