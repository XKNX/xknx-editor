import asyncio
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from xknx.exceptions import ManagementConnectionError
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import PropertyValueRead, PropertyValueResponse


class PropertyTransport:
    def __init__(
        self, *, manufacturer=b"\x00\x83", missing=None, cancel=False, legacy=False
    ):
        self.calls = []
        self.values = {
            12: manufacturer,
            15: bytes(8) + (b"\x00\x12" if legacy else b"\xff\x00"),
            25: b"\x08\x83",
            78: bytes.fromhex("000102030405"),
        }
        self.missing = missing
        self.cancel = cancel

    async def request(self, payload, response_type):
        self.calls.append(payload)
        assert type(payload) is PropertyValueRead
        assert response_type is PropertyValueResponse
        assert payload.object_index == 0
        assert payload.count == payload.start_index == 1
        if payload.property_id == self.missing:
            if self.cancel:
                raise asyncio.CancelledError
            raise ManagementConnectionError("Not readable")
        data = self.values[payload.property_id]
        return Telegram(
            destination_address=IndividualAddress("1.1.1"),
            payload=PropertyValueResponse(
                object_index=0,
                property_id=payload.property_id,
                count=1,
                start_index=1,
                data=data,
            ),
        )


def archive(entries):
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as z:
        for name, data in entries:
            z.writestr(name, data)
    return buffer.getvalue()


def metadata_archive():
    return archive(
        [
            (
                "Databases/firmware_cache.xml",
                b"""<ArrayOfFirmwareCache><FirmwareCache><FilenameFW>test.hex</FilenameFW><Info>1.2.3</Info><DeviceInfo>Test.01</DeviceInfo><SpecificProduct>none</SpecificProduct><HWSWKey>AQIDBA==</HWSWKey><LastModified>2025-01-01T00:00:00Z</LastModified><Source>Public</Source><IsBlacklisted>false</IsBlacklisted></FirmwareCache></ArrayOfFirmwareCache>""",
            ),
            ("Databases/blacklist_cache.xml", b"<ArrayOfFirmwareCache/>"),
            ("test.hex", b"firmware binary, never copied"),
        ]
    )


def bsl_info(key="83000440"):
    return bytes.fromhex("0100000c" + key) + bytes(20)


def packets(data, chunk=7):
    chunks = [data[i : i + chunk] for i in range(0, len(data), chunk)]
    return [
        bytes((0x91, len(chunks), i, len(part))) + part for i, part in enumerate(chunks)
    ]
