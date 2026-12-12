"""Automatic recovery reads physical locations once and keeps layout guesses offline."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest
from _fakes import FakeConnection, FakeXknx
from xknx.telegram.apci import MemoryRead, PropertyValueRead

from xknxeditor.download import DeviceProgrammer
from xknxeditor.download.errors import VerificationError
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.recover import (
    AppId,
    RecoverError,
    devices_from_snapshot,
    snapshots_json,
)
from xknxeditor.recover.capture import (
    DiscoveryStopped,
    ImageReader,
    MissingRead,
    ReadImage,
    Region,
    merge_ranges,
)
from xknxeditor.recover.discovery import Layout, discover
from xknxeditor.recover.identify import PID_PROGRAM_VERSION
from xknxeditor.recover.read_config import ParameterRange

_ADDRESS = "1.1.12"
_ID = AppId("M-00FA", 2, 1)
_MASK = 0x07B0
_FIXTURE = (
    Path(__file__).parents[2] / "prod/tests/fixtures/download_invisible_application.xml"
)


def layout(start: int, variant: str) -> Layout:
    xml = _FIXTURE.read_text().replace('Address="0"', f'Address="{start}"')
    xml = xml.replace("01-0000", f"01-{variant}")
    return Layout(parse_application_xml(xml.encode(), "M-00FA")[0])


def connection() -> FakeConnection:
    return FakeConnection(
        descriptor=_MASK,
        object_types={0: 0, 1: 3, 2: 11},
        properties={
            (1, PID_PROGRAM_VERSION): bytes.fromhex("00fa000201"),
            (2, 204): b"\x07",
        },
        memory={4096: bytes(range(17, 29))},
    )


async def test_two_layouts_share_a_read_and_replay_with_different_segment_ids() -> None:
    bus = connection()
    xknx = FakeXknx({_ADDRESS: bus})
    layouts = [layout(4096, "0001"), layout(4100, "0002")]
    results = await discover(
        layouts, address=_ADDRESS, app_id=_ID, mask_version=_MASK, xknx=cast(Any, xknx)
    )
    assert xknx.management.connected == xknx.management.disconnected == [_ADDRESS]
    assert [r.error for r in results] == [None, None]
    assert [
        (r.address, r.count) for r in bus.requests if isinstance(r, MemoryRead)
    ] == [(4096, 12)]
    assert (
        len(
            [
                r
                for r in bus.requests
                if isinstance(r, PropertyValueRead) and r.property_id == 204
            ]
        )
        == 1
    )
    first, second = [result.device for result in results]
    assert first and second and first.parameter_segments and second.parameter_segments
    assert list(first.parameter_segments.values()) == [bytes(range(17, 25))]
    assert list(second.parameter_segments.values()) == [bytes(range(21, 29))]
    assert first.parameters.values[first.application_id + "_P-1_R-1"] == "17"
    assert second.parameters.values[second.application_id + "_P-1_R-1"] == "21"
    assert all(r.comparable for r in results)
    (saved,) = devices_from_snapshot(snapshots_json([first]))
    assert saved.read_image == first.read_image
    replayed = await discover(
        [*layouts, layout(4098, "0003"), layout(4104, "0004")],
        address=_ADDRESS,
        app_id=_ID,
        mask_version=_MASK,
        image=saved.read_image,
        dossier=saved.dossier,
    )
    assert replayed[:2] == results
    assert replayed[2].comparable
    assert not replayed[3].comparable and replayed[3].missing_bytes == 4


async def test_a_changed_identity_stops_before_reading_any_parameters() -> None:
    bus = connection()
    with pytest.raises(RecoverError, match="identity"):
        await discover(
            [layout(4096, "0001")],
            address=_ADDRESS,
            app_id=replace(_ID, application_version=2),
            mask_version=_MASK,
            xknx=cast(Any, FakeXknx({_ADDRESS: bus})),
        )
    assert not any(isinstance(r, MemoryRead) for r in bus.requests)


async def test_overlapping_reads_never_bridge_gaps_or_mix_address_spaces() -> None:
    assert merge_ranges(
        [
            Region(False, 4, 10),
            Region(False, 1, 6),
            Region(True, 1, 6),
            Region(False, 12, 17),
        ]
    ) == [Region(False, 1, 10), Region(False, 12, 17), Region(True, 1, 6)]
    image = ReadImage(memory={(True, 1): b"abc", (False, 1): b"def", (False, 4): b"gh"})
    reader = ImageReader(image)
    assert await reader.read_memory(2, 4) == b"efgh"
    assert await reader.read_memory(1, 3, user=True) == b"abc"
    with pytest.raises(MissingRead):
        await reader.read_memory(1, 4, user=True)
    with pytest.raises(DiscoveryStopped):
        await ImageReader(
            image, DeviceProgrammer(connection()), lambda: True
        ).read_memory(10, 8)


async def test_refused_range_does_not_hide_the_other_layout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read = DeviceProgrammer.read_memory

    async def limited(
        self: DeviceProgrammer, address: int, size: int, *, user: bool = False
    ) -> bytes:
        if address + size > 4104:
            raise VerificationError("end of segment")
        return await read(self, address, size, user=user)

    monkeypatch.setattr(DeviceProgrammer, "read_memory", limited)
    good, short = await discover(
        [layout(4096, "0001"), layout(4100, "0002")],
        address=_ADDRESS,
        app_id=_ID,
        mask_version=_MASK,
        xknx=cast(Any, FakeXknx({_ADDRESS: connection()})),
    )
    assert good.comparable
    assert not short.comparable and short.missing_bytes == 4


async def test_missing_property_does_not_discard_memory_or_count_as_a_match() -> None:
    image = ReadImage(memory={(False, 4096): bytes(range(17, 25))})
    (result,) = await discover(
        [layout(4096, "0001")],
        address=_ADDRESS,
        app_id=_ID,
        mask_version=_MASK,
        image=image,
    )
    assert result.device is not None and result.device.parameter_segments
    assert result.missing_properties == 1 and not result.comparable
    assert image.properties == {} and image.objects == {}


async def test_failed_decoder_does_not_stop_the_next_layout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xknxeditor.recover import discovery

    original = discovery.search_again

    def decode(device: Any, *args: Any) -> Any:
        if device.application_id.endswith("0001"):
            raise ValueError("invalid layout")
        return original(device, *args)

    monkeypatch.setattr(discovery, "search_again", decode)
    failed, good = await discover(
        [layout(4096, "0001"), layout(4096, "0002")],
        address=_ADDRESS,
        app_id=_ID,
        mask_version=_MASK,
        xknx=cast(Any, FakeXknx({_ADDRESS: connection()})),
    )
    assert failed.error == "invalid layout" and failed.device is None
    assert good.comparable and good.error is None


async def test_cancel_during_a_large_segment_keeps_only_completed_blocks() -> None:
    bus = connection()
    bus.memory = {4096: bytes(8192)}
    reader = ImageReader(
        ReadImage(), DeviceProgrammer(bus), cancel=lambda: bool(bus.requests)
    )
    with pytest.raises(DiscoveryStopped):
        await reader.read_memory(4096, 8192)
    saved = sum(map(len, reader.image.memory.values()))
    assert 0 < saved < 8192
    assert await ImageReader(reader.image).read_memory(4096, saved) == bytes(saved)


async def test_table_references_and_property_slices_replay_offline() -> None:
    image = ReadImage(
        bases={3: 4096},
        properties={(2, 204, i): bytes([i, i + 10]) for i in range(1, 6)},
        widths={(2, 204): 2},
        objects={(11, 0): 2, (11, 1): 3},
        wide=True,
    )
    reader = ImageReader(image)
    assert await ParameterRange(128, 16, object_index=3).resolve(reader) == 4224
    assert await reader.locate_object(11, 1) == 3
    assert await reader.read_association_table_wide() is True
    assert await reader.read_property_element_size(2, 204) == 2
    assert await reader.read_property(2, 204, count=2, start_index=3) == bytes(
        [3, 13, 4, 14]
    )
    with pytest.raises(MissingRead):
        await reader.read_property(2, 204, count=2, start_index=5)


async def test_cancel_during_capture_closes_the_connection_without_publishing_a_guess() -> (
    None
):
    bus = connection()
    xknx = FakeXknx({_ADDRESS: bus})
    with pytest.raises(DiscoveryStopped):
        await discover(
            [layout(4096, "0001")],
            address=_ADDRESS,
            app_id=_ID,
            mask_version=_MASK,
            xknx=cast(Any, xknx),
            cancel=lambda: any(isinstance(r, MemoryRead) for r in bus.requests),
        )
    assert xknx.management.connected == xknx.management.disconnected == [_ADDRESS]
    assert not any(
        isinstance(r, PropertyValueRead) and r.property_id == 204 for r in bus.requests
    )
