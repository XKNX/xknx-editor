from __future__ import annotations

from xknxeditor.download.factory_image import (
    FactoryLocation,
    FactorySegment,
    FactoryStamp,
    PropertyStamp,
)

_STAMP = PropertyStamp(FactoryLocation.APP_PROPERTY, 0, 53, 0, b"\xfe\xa5\xfa\x4e")
_PRODUCT_STAMP = FactoryStamp(properties=(_STAMP,))
_FACTORY = (
    FactorySegment(
        FactoryLocation.APP_PROPERTY, 2, 60, 0, 4, b"\x11\x22\x33\x44", None
    ),
    FactorySegment(FactoryLocation.MEMORY, 0, 0, 0x4000, 40, bytes(range(40)), None),
)
