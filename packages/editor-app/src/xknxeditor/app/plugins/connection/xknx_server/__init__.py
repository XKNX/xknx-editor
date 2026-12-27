"""
KNXnet/IP tunnelling server - KNX v01.07.01 - Tunnelling 03.08.04 - §2.

`KNXIPTunnellingServer` lets KNXnet/IP tunnelling clients use the bus connection
of an XKNX instance, e.g. a KNX USB interface as a KNXnet/IP interface.

A copy of ``xknx.io.server`` (branch ``knxnet-ip-server`` of the xknx fork at 64e1da64:
XKNX/xknx#2042, on #2025, #2029 and #2043, not yet in an xknx release), adapted to xknx
4.1.1: kept identical to it but for the imports and what xknx 4.1.1 lacks (in ``compat``:
the raw send and receive of ``CEMIHandler`` and the frame fixes of ``xknx.knxip`` and
``xknx.cemi``), so it can be dropped for ``xknx.io.server`` once the editor requires an xknx
release with it.
"""

from xknxeditor.app.plugins.connection.xknx_server.connection import TunnelInfo
from xknxeditor.app.plugins.connection.xknx_server.tunnelling_server import (
    KNXIPTunnellingServer,
    ServerDeviceInformation,
)

__all__ = [
    "KNXIPTunnellingServer",
    "ServerDeviceInformation",
    "TunnelInfo",
]
