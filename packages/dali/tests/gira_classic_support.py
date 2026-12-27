from collections import deque

from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import PropertyValueResponse, PropertyValueWrite

from packages.recover.tests._fakes import FakeConnection


class ClassicConnection(FakeConnection):
    def __init__(self, states=()):
        super().__init__(
            descriptor=0x0705,
            properties={(3, 6): b"\x01", (3, 13): bytes.fromhex("0008c00c13")},
        )
        self.states = deque(states)
        self.tables = {
            210: bytes.fromhex("123456") + bytes(189),
            211: bytes.fromhex("01000080") + bytes(252),
            212: b"123456",
        }
        self.writes = []

    async def request(self, payload, expected=None):
        if isinstance(payload, PropertyValueWrite):
            self.requests.append(payload)
            self.writes.append(payload)
            return self.response(payload, payload.data)
        return await super().request(payload, expected)

    async def send_data(self, payload, wait_for_ack=True):
        assert isinstance(payload, PropertyValueWrite)
        self.requests.append(payload)
        self.writes.append(payload)

    @staticmethod
    def response(payload, data):
        return Telegram(
            destination_address=IndividualAddress("1.1.8"),
            payload=PropertyValueResponse(
                object_index=payload.object_index,
                property_id=payload.property_id,
                start_index=payload.start_index,
                count=payload.count,
                data=data,
            ),
        )

    def _read_property(self, payload):
        if payload.property_id in (6, 13):
            assert payload.object_index == 3
            return super()._read_property(payload)
        assert payload.object_index == 5
        if payload.property_id == 209:
            data = self.states.popleft() if self.states else bytes(3)
        else:
            size = {210: 3, 211: 4, 212: 6}[payload.property_id]
            data = self.tables[payload.property_id][
                (payload.start_index - 1) * size : (
                    payload.start_index - 1 + payload.count
                )
                * size
            ]
        return self.response(payload, data).payload
