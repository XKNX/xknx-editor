"""The System B association table follows the format the device reports."""

from __future__ import annotations

import importlib
from typing import Any

import pytest
from xknx.telegram import Telegram
from xknx.telegram.apci import (
    APCI,
    PropertyDescriptionRead,
    PropertyDescriptionResponse,
)

from xknxeditor.download.errors import VerificationError
from xknxeditor.download.image import DownloadImage, RelativeSegment
from xknxeditor.download.programmer import PID_TABLE, DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.download.tables import Association
from xknxeditor.download.tables_systemb import build_association_table_b

from .conftest import FakeDevice

download_module = importlib.import_module("xknxeditor.download.download")

_ASSOCIATIONS = (
    Association(group_address_index=0, group_object_number=1),
    Association(group_address_index=1, group_object_number=2),
)
_NARROW = bytes.fromhex("0002 0101 0202".replace(" ", ""))
_WIDE = bytes.fromhex("0002 0001 0001 0002 0002".replace(" ", ""))


def _image() -> DownloadImage:
    return DownloadImage(
        segments=(),
        properties=(),
        relative_segments=(
            RelativeSegment(1, b"\x00\x00"),
            RelativeSegment(2, _NARROW, b"\xff" * 6, associations=_ASSOCIATIONS),
        ),
    )


def _device(width: int) -> FakeDevice:
    device = FakeDevice(object_types={0: 0, 1: 1, 2: 2}, descriptor=0x07B0)
    device.property_element_sizes[(2, PID_TABLE)] = width
    return device


def test_image_is_reencoded_in_the_requested_format() -> None:
    image = _image()
    assert image.has_association_table
    assert image.with_association_table_format(False) is image
    wide = image.with_association_table_format(True)
    segment = wide.relative_segment(2)
    assert segment is not None
    assert segment.data == _WIDE
    assert segment.mask == b"\xff" * len(_WIDE)
    assert wide.relative_segment(1) is image.relative_segment(1)


def test_wide_entry_carries_object_number_above_255() -> None:
    data = build_association_table_b(
        [Association(group_address_index=0, group_object_number=406)], wide=True
    )
    assert data == bytes.fromhex("0001 0001 0196".replace(" ", ""))


def test_narrow_request_keeps_wide_when_object_number_exceeds_255() -> None:
    # A device whose wide table has not been loaded yet reports format 0 (narrow). The
    # download rewrites the table, so it must keep the width the data needs rather than
    # overflow a one-octet object number (OpenKNX devices use object numbers up to ~1500).
    associations = (Association(group_address_index=0, group_object_number=928),)
    wide = build_association_table_b(associations, wide=True)
    image = DownloadImage(
        segments=(),
        properties=(),
        relative_segments=(
            RelativeSegment(2, wide, b"\xff" * len(wide), associations=associations),
        ),
    )
    kept = image.with_association_table_format(False)
    segment = kept.relative_segment(2)
    assert segment is not None
    assert segment.data == wide


@pytest.mark.parametrize(("width", "wide"), [(2, False), (4, True), (1, None)])
async def test_programmer_reads_the_association_table_format(
    width: int, wide: bool | None
) -> None:
    programmer = DeviceProgrammer(_device(width))
    assert await programmer.read_association_table_wide() is wide


async def test_zero_count_without_raw_metadata_keeps_the_fallback() -> None:
    device = _device(4)
    device.property_max_counts[2, PID_TABLE] = 0
    assert await DeviceProgrammer(device).read_association_table_wide() is None


@pytest.mark.parametrize(
    ("description", "wide"),
    [
        ("02 17 03 14 10 00 33", True),
        ("02 17 03 92 10 00 33", False),
        ("02 17 03 14 00 00 33", None),
        ("02 17 03 00 00 00 00", None),
        ("02 17 03 14 20 00 33", True),
        ("02 17 03 12 f0 00 33", False),
        ("02 17 03 04 10 00 33", None),
        ("02 17 03 05 10 00 33", None),
        ("01 17 03 14 10 00 33", None),
        ("02 18 03 14 10 00 33", None),
    ],
)
async def test_association_format_without_usable_capacity(
    description: str, wide: bool | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = bytes.fromhex("03 d9 " + description)
    reply = PropertyDescriptionResponse.from_knx(raw)
    # Older xknx versions lack the receive metadata. Supply it for this test.
    if not hasattr(reply, "raw_max_count"):
        monkeypatch.setattr(
            PropertyDescriptionResponse,
            "raw_max_count",
            int.from_bytes(raw[6:8]),
            raising=False,
        )

    class Device(FakeDevice):
        async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
            if isinstance(payload, PropertyDescriptionRead):
                assert (payload.object_index, payload.property_id) == (2, PID_TABLE)
                return self._telegram(reply)
            return await super().request(payload, expected)

    programmer = DeviceProgrammer(Device(object_types={0: 0, 1: 1, 2: 2}))
    assert await programmer.read_association_table_wide() is wide
    with pytest.raises(VerificationError):
        await programmer.read_property_description(2, PID_TABLE)


class _Manager:
    def __init__(self, device: FakeDevice) -> None:
        self.device = device
        self.closed = False

    async def open(self) -> FakeDevice:
        return self.device

    async def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize(
    ("scope", "expected"),
    [
        (DownloadScope.FULL, _WIDE),
        (DownloadScope.APPLICATION, _WIDE),
        (DownloadScope.GROUP_COMMUNICATION, _WIDE),
        (DownloadScope.PARAMETERS, _NARROW),
    ],
)
async def test_download_uses_the_device_format(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope, expected: bytes
) -> None:
    manager = _Manager(_device(4))

    def connection_manager(*_args: Any) -> _Manager:
        return manager

    monkeypatch.setattr(download_module, "_connection_manager", connection_manager)
    image = await download_module._device_association_format(  # pyright: ignore[reportPrivateUsage]
        None,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        None,
        _image(),
        scope,
    )
    segment = image.relative_segment(2)
    assert segment is not None
    assert segment.data == expected
    assert manager.closed is (scope is not DownloadScope.PARAMETERS)
