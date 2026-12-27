from __future__ import annotations

from xknx.telegram.apci import (
    AuthorizeRequest,
    DeviceDescriptorRead,
    MemoryRead,
    PropertyDescriptionRead,
    PropertyValueRead,
)

from .wire_audit_support import CaptureDevice

_READS = (
    AuthorizeRequest,
    DeviceDescriptorRead,
    MemoryRead,
    PropertyDescriptionRead,
    PropertyValueRead,
)


def _writes(device: CaptureDevice) -> list[object]:
    return [p for p in device.sent if not isinstance(p, _READS)]
