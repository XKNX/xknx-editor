"""KNX USB interfaces - KNX v01.03.04 - Basic and System Components - Couplers 09.03 - §3.

A copy of ``xknx.io.usb`` of the xknx fork, not yet in an xknx release: XKNX/xknx#2025
(branch ``usb-interface`` at eca1f6ee), #2029 (``usb-individual-address`` at 4ded2141),
#2043 (``usb-rf`` at 64192e11) and #2044 (``usb-transport-layer`` at d519115a). Adapted to
xknx 4.1.1: kept identical to them but for the imports, the connection type, the editor-only
parts and what xknx 4.1.1 lacks (in ``compat``), so it can be dropped for ``xknx.io.usb``
once the editor requires an xknx release with them.
"""

from .const import ProtocolID
from .frame import USBTransferFrame
from .hid_device import (
    USBDeviceInfo,
    find_usb_interfaces,
    is_knx_usb_interface,
)
from .tunnel import USBInterfaceInfo, USBTunnel

__all__ = [
    "ProtocolID",
    "USBDeviceInfo",
    "USBInterfaceInfo",
    "USBTransferFrame",
    "USBTunnel",
    "find_usb_interfaces",
    "is_knx_usb_interface",
]
