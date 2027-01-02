"""A snapshot holds everything read off a device, and reads back into the same device."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from xknxeditor.download.factory_image import (
    FactoryImage,
    FactoryLocation,
    FactorySegment,
    FactoryStamp,
    ObjectStamp,
    PropertyStamp,
)
from xknxeditor.recover import (
    AppId,
    DeviceDossier,
    DifferingByte,
    RecoveredDevice,
    RecoveredParameters,
    RecoveryEffort,
    devices_from_snapshot,
    snapshots_json,
)
from xknxeditor.recover.tables_decode import DecodedGroupObject, DecodedLink


def _device() -> RecoveredDevice:
    return RecoveredDevice(
        address="1.1.7",
        application_id="M-0083_A-008A-28-7B00",
        device_address=0x1107,
        group_addresses=[0x0A03, 0x0A04],
        links=[DecodedLink(group_address=0x0A03, group_object_number=3, sending=True)],
        group_objects={
            3: DecodedGroupObject(
                number=3,
                priority="low",
                communication=True,
                read=False,
                write=True,
                transmit=True,
                update=False,
                read_on_init=None,
                size_code=7,
                object_size="1 Byte",
            )
        },
        parameters=RecoveredParameters(
            values={"R-1": "8"},
            unknown=["P-2", "P-3"],
            lossy=["P-3"],
            differing_bytes=2,
            differing_objects=1,
            limited=True,
            differences=(
                DifferingByte(
                    offset=2,
                    device=0,
                    planned=255,
                    segment_id="M-0083_A-008A-28-7B00_RS-04-00000",
                    parameters=("Delay", "Mode"),
                    more_parameters=3,
                    setting=False,
                ),
                DifferingByte(
                    offset=0,
                    device=7,
                    planned=7,
                    object_type=50001,
                    occurrence=1,
                    property_id=51,
                    implausible=True,
                ),
            ),
        ),
        mask_version=0x07B0,
        dossier=DeviceDossier(serial_number="0083:12345678", order_info="BE-GT2Tx.01"),
        parameter_segments={"M-0083_A-008A-28-7B00_RS-04-00000": bytes([1, 2, 255])},
        property_values={
            (4, None, 54, 0): bytes([0x10, 0x20]),
            (None, 50001, 51, 1): b"\x01",
        },
        effort=RecoveryEffort.MAXIMUM,
        object_indices={(9, 0): 9, (50001, 1): 41},
        unread=("group object table",),
    )


def test_a_snapshot_reads_back_into_the_same_device() -> None:
    device = _device()
    assert devices_from_snapshot(snapshots_json([device])) == [device]


def test_addin_attachments_survive_a_snapshot_and_legacy_snapshots_still_read() -> None:
    device = replace(_device(), addin_data={"test": {"pixels": b"\x00\xff\x80"}})
    assert devices_from_snapshot(snapshots_json([device])) == [device]
    document = json.loads(snapshots_json([device]))
    del document["devices"][0]["addin_data"]
    assert devices_from_snapshot(json.dumps(document))[0].addin_data == {}
    document["devices"][0]["addin_data"] = {"test": {"pixels": "invalid hex"}}
    with pytest.raises(ValueError, match="snapshot"):
        devices_from_snapshot(json.dumps(document))


def _factory_image() -> FactoryImage:
    return FactoryImage(
        segments=(
            FactorySegment(
                FactoryLocation.PROPERTY_BY_TYPE,
                50001,
                51,
                1 << 24,
                2,
                b"\x00\xff",
                None,
            ),
            FactorySegment(FactoryLocation.MEMORY, 0, 0, 0x4000, 1, b"\x07", b"\xf0"),
            FactorySegment(FactoryLocation.RELATIVE_MEMORY, 4, 0, 0, 16, None, None),
        )
    )


@pytest.mark.parametrize(
    "stamp",
    [
        None,
        FactoryStamp(objects=(ObjectStamp(3, ((True, 0xABCD), (False, 0))),)),
        FactoryStamp(
            properties=(PropertyStamp(FactoryLocation.PROPERTY, 4, 27, 0, b"\x01\x02"),)
        ),
    ],
)
def test_the_factory_image_survives_a_snapshot(stamp: FactoryStamp | None) -> None:
    device = replace(_device(), factory_image=replace(_factory_image(), stamp=stamp))
    (again,) = devices_from_snapshot(snapshots_json([device]))
    assert again == device


def test_a_snapshot_without_the_factory_image_still_reads() -> None:
    # Written before the factory image was kept.
    document = json.loads(snapshots_json([_device()]))
    for record in document["devices"]:
        del record["factory_image"]
    (device,) = devices_from_snapshot(json.dumps(document))
    assert device == _device()


@pytest.mark.parametrize(
    "broken",
    [
        {},
        {"segments": [{"location": "nowhere"}]},
        {"segments": [], "stamp": {"objects": [{"object_index": 1}], "properties": []}},
    ],
)
def test_a_broken_factory_image_is_refused(broken: dict[str, object]) -> None:
    document = json.loads(snapshots_json([_device()]))
    document["devices"][0]["factory_image"] = broken
    with pytest.raises(ValueError, match="not a recovery snapshot"):
        devices_from_snapshot(json.dumps(document))


def test_observed_identity_survives_a_snapshot_with_another_layout_version() -> None:
    observed = AppId("M-0083", 0x008A, 0x10)
    device = replace(_device(), observed_app_id=observed)
    assert devices_from_snapshot(snapshots_json([device])) == [device]
    record = json.loads(snapshots_json([device]))["devices"][0]
    assert record["application_id"] == device.application_id
    assert record["observed_app_id"]["application_version"] == 0x10


def test_legacy_snapshot_does_not_invent_an_observed_identity() -> None:
    document = json.loads(snapshots_json([_device()]))
    del document["devices"][0]["observed_app_id"]
    assert devices_from_snapshot(json.dumps(document))[0].observed_app_id is None


def test_a_snapshot_without_property_values_still_reads() -> None:
    # Written before the property values and the search effort were kept.
    document = json.loads(snapshots_json([_device()]))
    for record in document["devices"]:
        del record["raw_properties"], record["search_effort"]
    (device,) = devices_from_snapshot(json.dumps(document))
    assert device.property_values == {}
    assert device.effort is RecoveryEffort.FAST
    assert device.parameters.values == {"R-1": "8"}


def test_a_snapshot_without_object_types_still_reads() -> None:
    # Written before the object types were kept: only objects addressed by index were read.
    document = json.loads(snapshots_json([_device()]))
    for record in document["devices"]:
        record["raw_properties"] = [
            entry
            for entry in record["raw_properties"]
            if entry["object_index"] is not None
        ]
        for entry in record["raw_properties"]:
            del entry["object_type"]
    (device,) = devices_from_snapshot(json.dumps(document))
    assert device.property_values == {(4, None, 54, 0): bytes([0x10, 0x20])}


def test_a_snapshot_without_object_indices_still_reads() -> None:
    # Written before the indices of the objects addressed by type were kept.
    document = json.loads(snapshots_json([_device()]))
    for record in document["devices"]:
        del record["object_indices"]
    (device,) = devices_from_snapshot(json.dumps(document))
    assert device.object_indices == {}
    assert device.property_values == _device().property_values


def test_a_snapshot_without_the_unread_parts_still_reads() -> None:
    # Written before the parts that could not be read were kept.
    document = json.loads(snapshots_json([_device()]))
    for record in document["devices"]:
        del record["unread"]
    (device,) = devices_from_snapshot(json.dumps(document))
    assert device == replace(_device(), unread=())


def test_a_snapshot_without_the_places_of_differing_bytes_still_reads() -> None:
    # Written before the places were kept: only their number is known.
    document = json.loads(snapshots_json([_device()]))
    for record in document["devices"]:
        del record["parameters"]["differences"]
    (device,) = devices_from_snapshot(json.dumps(document))
    assert device.parameters.differences == ()
    assert device.parameters.differing_bytes == 2
    assert device.parameters.unlocated_bytes == 2


@pytest.mark.parametrize(
    "text", ["", "{}", '{"devices": [{"address": "1.1.1"}]}', "[1]"]
)
def test_text_that_is_no_snapshot_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="not a recovery snapshot"):
        devices_from_snapshot(text)
