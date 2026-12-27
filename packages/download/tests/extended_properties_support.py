from __future__ import annotations

from xknx.telegram import Telegram
from xknx.telegram.apci import (
    APCI,
    PropertyExtDescriptionRead,
    PropertyExtDescriptionResponse,
    PropertyExtValueRead,
    PropertyExtValueResponse,
    PropertyExtValueWriteCon,
    PropertyExtValueWriteConRes,
    ReturnCode,
)

from .conftest import FakeDevice

_IP_OBJECT = 11


class ExtendedDevice(FakeDevice):
    """Answers the extended property services for the KNXnet/IP object only, like the
    device of the recording: its index based description of property 201 is empty."""

    def __init__(self, return_code: ReturnCode = ReturnCode.E_SUCCESS) -> None:
        # The object list of the recorded device.
        super().__init__(
            object_types={0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: _IP_OBJECT, 6: 8}
        )
        self.ext_values: dict[tuple[int, int, int], bytes] = {}
        self.return_code = return_code

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if isinstance(payload, PropertyExtDescriptionRead):
            self.sent.append(payload)
            return self._telegram(
                PropertyExtDescriptionResponse(
                    interface_object_type=payload.interface_object_type,
                    object_instance=payload.object_instance,
                    property_id=payload.property_id,
                    property_index=4,
                    writable=True,
                    pdt=2,
                    max_nr_of_elem=16,
                )
            )
        if isinstance(payload, PropertyExtValueWriteCon):
            self.sent.append(payload)
            key = (
                payload.interface_object_type,
                payload.object_instance,
                payload.property_id,
            )
            self.ext_values[key] = payload.data
            return self._telegram(
                PropertyExtValueWriteConRes(
                    interface_object_type=payload.interface_object_type,
                    object_instance=payload.object_instance,
                    property_id=payload.property_id,
                    return_code=self.return_code,
                    nr_of_elem=payload.nr_of_elem,
                    start_index=payload.start_index,
                )
            )
        if isinstance(payload, PropertyExtValueRead):
            self.sent.append(payload)
            key = (
                payload.interface_object_type,
                payload.object_instance,
                payload.property_id,
            )
            return self._telegram(
                PropertyExtValueResponse(
                    interface_object_type=payload.interface_object_type,
                    object_instance=payload.object_instance,
                    property_id=payload.property_id,
                    nr_of_elem=payload.nr_of_elem,
                    start_index=payload.start_index,
                    data=self.ext_values.get(key, bytes(16)),
                )
            )
        return await super().request(payload, expected)
