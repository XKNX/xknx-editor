"""The System B association table follows the format the device reports."""

from __future__ import annotations

import importlib
from typing import Any

import pytest
from xknx.exceptions import ManagementConnectionError
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    PropertyDescriptionRead,
    PropertyDescriptionResponse,
    PropertyValueRead,
)

from xknxeditor.download.errors import (
    ImageError,
    ManagementAckTimeout,
    VerificationError,
)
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


@pytest.mark.parametrize(
    ("description", "wide"),
    [
        ("02 17 03 14 10 00 33", True),
        ("02 17 03 14 00 00 33", True),
        ("02 17 03 92 00 00 33", False),
        ("02 17 03 00 00 00 00", None),
        ("02 17 03 04 00 00 33", None),
        ("02 17 03 08 00 00 33", None),
        ("02 17 03 08 00 01 33", None),
        ("01 17 03 14 00 00 33", None),
        ("02 18 03 14 00 00 33", None),
    ],
)
async def test_association_format_uses_the_table_type(
    description: str, wide: bool | None
) -> None:
    reply = PropertyDescriptionResponse.from_knx(bytes.fromhex("03 d9 " + description))

    class Device(FakeDevice):
        async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
            if isinstance(payload, PropertyDescriptionRead):
                assert (payload.object_index, payload.property_id) == (2, PID_TABLE)
                return self._telegram(reply)
            return await super().request(payload, expected)

    programmer = DeviceProgrammer(Device(object_types={0: 0, 1: 1, 2: 2}))
    assert await programmer.read_association_table_wide() is wide
    if reply.max_count:
        assert await programmer.read_property_description(2, PID_TABLE) == (4, 1)
    else:
        with pytest.raises(VerificationError):
            await programmer.read_property_description(2, PID_TABLE)


@pytest.mark.parametrize(
    ("device", "reason"),
    [
        (
            _device(1),
            r"no usable description of PID_TABLE \(23\) of the association table "
            r"\(object 2\), format 0 needs type PDT_GENERIC_02 \(18\) and format 1 "
            r"PDT_GENERIC_04 \(20\): invalid property description .*type_=17",
        ),
        (
            FakeDevice(object_types={0: 0, 1: 1}, descriptor=0x07B0),
            r"could not locate the association table object \(interface object type 2\)",
        ),
    ],
)
async def test_programmer_names_why_the_format_is_unknown(
    device: FakeDevice, reason: str
) -> None:
    programmer = DeviceProgrammer(device)
    with pytest.raises(ImageError, match=reason):
        await programmer.read_association_table_format()
    assert await programmer.read_association_table_wide() is None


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
        (DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION, _WIDE),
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


async def test_download_stops_when_the_device_does_not_tell_the_format(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = _Manager(_device(1))

    def connection_manager(*_args: Any) -> _Manager:
        return manager

    monkeypatch.setattr(download_module, "_connection_manager", connection_manager)
    with pytest.raises(
        ImageError,
        match=r"Cannot tell which association table format 1\.1\.5 uses, so its group "
        r"links are not written: no usable description of PID_TABLE \(23\) .*type_=17",
    ):
        await download_module._device_association_format(  # pyright: ignore[reportPrivateUsage]
            None,  # type: ignore[arg-type]
            IndividualAddress("1.1.5"),
            None,
            _image(),
            DownloadScope.FULL,
        )
    assert manager.closed


async def test_an_empty_table_needs_no_format(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _Manager(FakeDevice(object_types={0: 0, 1: 1}, descriptor=0x07B0))
    monkeypatch.setattr(download_module, "_connection_manager", lambda *_a: manager)
    empty = build_association_table_b((), wide=False)
    image = DownloadImage(
        segments=(),
        properties=(),
        relative_segments=(RelativeSegment(2, empty, associations=()),),
    )
    assert (
        await download_module._device_association_format(  # pyright: ignore[reportPrivateUsage]
            None,  # type: ignore[arg-type]
            IndividualAddress("1.1.5"),
            None,
            image,
            DownloadScope.FULL,
        )
        is image
    )
    assert not manager.closed


async def test_preview_keeps_the_image_format_when_the_device_does_not_tell(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    manager = _Manager(_device(1))
    monkeypatch.setattr(download_module, "_connection_manager", lambda *_a: manager)
    image = _image()
    assert (
        await download_module._device_association_format(  # pyright: ignore[reportPrivateUsage]
            None,  # type: ignore[arg-type]
            IndividualAddress("1.1.5"),
            None,
            image,
            DownloadScope.GROUP_COMMUNICATION,
            strict=False,
        )
        is image
    )
    assert "cannot tell which association table format 1.1.5 uses" in caplog.text
    assert manager.closed


class _Silent(FakeDevice):
    """Does not answer any more from a request of the kind ``unanswered`` on."""

    def __init__(self, unanswered: type[APCI]) -> None:
        super().__init__(object_types={0: 0, 1: 1, 2: 2}, descriptor=0x07B0)
        self.unanswered = unanswered

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if isinstance(payload, self.unanswered):
            raise ManagementAckTimeout("no ACK received")
        return await super().request(payload, expected)


_unanswered = pytest.mark.parametrize(
    "unanswered", [PropertyValueRead, PropertyDescriptionRead]
)


@_unanswered
async def test_a_device_that_does_not_answer_is_no_unknown_format(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    unanswered: type[APCI],
) -> None:
    manager = _Manager(_Silent(unanswered))
    monkeypatch.setattr(download_module, "_connection_manager", lambda *_a: manager)
    with pytest.raises(ManagementAckTimeout, match="no ACK received"):
        await download_module._device_association_format(  # pyright: ignore[reportPrivateUsage]
            None,  # type: ignore[arg-type]
            IndividualAddress("1.1.5"),
            None,
            _image(),
            DownloadScope.APPLICATION,
        )
    assert manager.closed
    # What was being read is in the log.
    assert "association table format" in caplog.text


@_unanswered
async def test_reading_goes_on_when_the_device_does_not_answer_for_the_format(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    unanswered: type[APCI],
) -> None:
    # Reading a device back takes the format from the tables then.
    programmer = DeviceProgrammer(_Silent(unanswered))
    assert await programmer.read_association_table_wide() is None

    # A preview keeps the image's.
    manager = _Manager(_Silent(unanswered))
    monkeypatch.setattr(download_module, "_connection_manager", lambda *_a: manager)
    image = _image()
    assert (
        await download_module._device_association_format(  # pyright: ignore[reportPrivateUsage]
            None,  # type: ignore[arg-type]
            IndividualAddress("1.1.5"),
            None,
            image,
            DownloadScope.GROUP_COMMUNICATION,
            strict=False,
        )
        is image
    )
    assert "cannot tell which association table format 1.1.5 uses" in caplog.text
    assert manager.closed


async def test_a_preview_without_a_connection_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Unreachable(_Manager):
        async def open(self) -> FakeDevice:
            raise ManagementConnectionError("Error while sending Telegram")

    manager = Unreachable(_device(2))
    monkeypatch.setattr(download_module, "_connection_manager", lambda *_a: manager)
    with pytest.raises(ManagementConnectionError, match="Error while sending"):
        await download_module._device_association_format(  # pyright: ignore[reportPrivateUsage]
            None,  # type: ignore[arg-type]
            IndividualAddress("1.1.5"),
            None,
            _image(),
            DownloadScope.GROUP_COMMUNICATION,
            strict=False,
        )
    assert manager.closed
