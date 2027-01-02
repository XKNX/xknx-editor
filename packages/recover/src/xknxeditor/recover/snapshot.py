"""Forensic snapshots of recovered devices.

Turns the raw and decoded data read off a device into a JSON-serialisable record:
the mask version, application id, descriptive dossier, decoded group communication,
recovered parameters, and the raw code-segment and property bytes (hex). This is a faithful,
loss-free capture for archiving, diffing or debugging, independent of whether the
data was mapped into a project, and :func:`devices_from_snapshot` reads it back, so a device
can be searched again or added to a project without the bus.
"""

from __future__ import annotations

import json
from dataclasses import asdict, fields
from typing import TYPE_CHECKING, Any

from xknxeditor.download.factory_image import (
    FactoryImage,
    FactoryLocation,
    FactorySegment,
    FactoryStamp,
    ObjectStamp,
    PropertyStamp,
)

from .differences import DifferingByte
from .dossier import DeviceDossier
from .identify import AppId
from .parameters import RecoveredParameters, RecoveryEffort
from .tables_decode import DecodedGroupObject, DecodedLink

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .recover import RecoveredDevice


def _difference(found: DifferingByte) -> dict[str, Any]:
    """One differing byte, without what does not apply to it (there can be very many)."""
    return {
        item.name: value
        for item in fields(found)
        if (value := getattr(found, item.name)) != item.default
    }


def _difference_of(record: dict[str, Any]) -> DifferingByte:
    """The differing byte :func:`_difference` wrote."""
    known: dict[str, Any] = dict(record)
    known["parameters"] = tuple(str(name) for name in record.get("parameters", []))
    return DifferingByte(**known)


def _hex(data: bytes | None) -> str | None:
    return None if data is None else data.hex()


def _bytes(text: str | None) -> bytes | None:
    return None if text is None else bytes.fromhex(text)


def _factory_record(image: FactoryImage) -> dict[str, Any]:
    """The factory image of a device's product, as :func:`_factory_image_of` reads it."""
    record: dict[str, Any] = {
        "segments": [
            {
                "location": segment.location.value,
                "object_ref": segment.object_ref,
                "property_id": segment.property_id,
                "address": segment.address,
                "size": segment.size,
                "data": _hex(segment.data),
                "mask": _hex(segment.mask),
            }
            for segment in image.segments
        ]
    }
    if image.stamp is not None:
        record["stamp"] = {
            "objects": [asdict(stamp) for stamp in image.stamp.objects],
            "properties": [
                {
                    "location": stamp.location.value,
                    "object_ref": stamp.object_ref,
                    "property_id": stamp.property_id,
                    "address": stamp.address,
                    "data": stamp.data.hex(),
                }
                for stamp in image.stamp.properties
            ],
        }
    return record


def _factory_image_of(record: dict[str, Any]) -> FactoryImage:
    """The factory image :func:`_factory_record` wrote."""
    segments: list[dict[str, Any]] = record["segments"]
    stamp: dict[str, Any] | None = record.get("stamp")
    return FactoryImage(
        segments=tuple(
            FactorySegment(
                location=FactoryLocation(segment["location"]),
                object_ref=int(segment["object_ref"]),
                property_id=int(segment["property_id"]),
                address=int(segment["address"]),
                size=int(segment["size"]),
                data=_bytes(segment["data"]),
                mask=_bytes(segment["mask"]),
            )
            for segment in segments
        ),
        stamp=None if stamp is None else _factory_stamp_of(stamp),
    )


def _factory_stamp_of(record: dict[str, Any]) -> FactoryStamp:
    objects: list[dict[str, Any]] = record["objects"]
    properties: list[dict[str, Any]] = record["properties"]
    return FactoryStamp(
        objects=tuple(
            ObjectStamp(
                int(entry["object_index"]),
                tuple((bool(counts), int(crc)) for counts, crc in entry["segments"]),
            )
            for entry in objects
        ),
        properties=tuple(
            PropertyStamp(
                location=FactoryLocation(entry["location"]),
                object_ref=int(entry["object_ref"]),
                property_id=int(entry["property_id"]),
                address=int(entry["address"]),
                data=bytes.fromhex(entry["data"]),
            )
            for entry in properties
        ),
    )


def device_snapshot(device: RecoveredDevice) -> dict[str, Any]:
    """A JSON-serialisable snapshot of one recovered device."""
    return {
        "address": device.address,
        "mask_version": f"{device.mask_version:#06x}",
        "application_id": device.application_id,
        "observed_app_id": asdict(device.observed_app_id)
        if device.observed_app_id is not None
        else None,
        "device_address": device.device_address,
        "dossier": asdict(device.dossier),
        "group_addresses": device.group_addresses,
        "links": [
            {
                "group_address": link.group_address,
                "group_object_number": link.group_object_number,
                "sending": link.sending,
            }
            for link in device.links
        ],
        "group_objects": {
            str(number): asdict(group_object)
            for number, group_object in device.group_objects.items()
        },
        "parameters": {
            "values": device.parameters.values,
            "unknown": device.parameters.unknown,
            "lossy": device.parameters.lossy,
            "differing_bytes": device.parameters.differing_bytes,
            "differing_objects": device.parameters.differing_objects,
            "limited": device.parameters.limited,
            "differences": [
                _difference(found) for found in device.parameters.differences
            ],
        },
        "search_effort": device.effort.value,
        "addin_data": {
            app_id: {name: data.hex() for name, data in entries.items()}
            for app_id, entries in device.addin_data.items()
        },
        "native_data": device.native_data.hex()
        if device.native_data is not None
        else None,
        "factory_image": _factory_record(device.factory_image)
        if device.factory_image is not None
        else None,
        "raw_segments": {
            segment_id: data.hex()
            for segment_id, data in (device.parameter_segments or {}).items()
        },
        "raw_properties": [
            {
                "object_index": object_index,
                "object_type": object_type,
                "property_id": property_id,
                "occurrence": occurrence,
                "data": data.hex(),
            }
            for (object_index, object_type, property_id, occurrence), data in (
                device.property_values or {}
            ).items()
        ],
        "object_indices": [
            {"object_type": object_type, "occurrence": occurrence, "index": index}
            for (object_type, occurrence), index in device.object_indices.items()
        ],
        "unread": list(device.unread),
    }


def devices_from_snapshot(text: str) -> list[RecoveredDevice]:
    """The devices of a snapshot document (see :func:`snapshots_json`), as they were read.

    Raises ``ValueError`` when the text is no snapshot. The group object references are left
    to the caller, which resolves them against the application in its catalog (see
    :func:`~xknxeditor.recover.recover.com_object_ref_by_number`). Snapshots written before
    the property values were kept have none; those written before their object types were
    kept hold only properties of objects addressed by index (no type), and those written
    before the indices of the objects addressed by type were kept have none. Those written
    before the parts that could not be read were kept name none, and those written before the
    places of the differing bytes were kept tell only their number. Those written before the
    factory image was kept, and those of a device read without one, have none.
    """
    from .recover import RecoveredDevice

    try:
        document: dict[str, Any] = json.loads(text)
        devices: list[RecoveredDevice] = []
        records: list[dict[str, Any]] = document["devices"]
        for record in records:
            parameters: dict[str, Any] = record.get("parameters") or {}
            links: list[dict[str, Any]] = record.get("links", [])
            group_objects: dict[str, dict[str, Any]] = record.get("group_objects", {})
            dossier: dict[str, Any] = record.get("dossier") or {}
            segments: dict[str, str] = record.get("raw_segments", {})
            properties: list[dict[str, Any]] = record.get("raw_properties", [])
            indices: list[dict[str, Any]] = record.get("object_indices", [])
            devices.append(
                RecoveredDevice(
                    address=str(record["address"]),
                    application_id=str(record["application_id"]),
                    observed_app_id=AppId(**record["observed_app_id"])
                    if record.get("observed_app_id") is not None
                    else None,
                    device_address=record.get("device_address"),
                    group_addresses=[
                        int(ga) for ga in record.get("group_addresses", [])
                    ],
                    links=[DecodedLink(**link) for link in links],
                    group_objects={
                        int(number): DecodedGroupObject(**group_object)
                        for number, group_object in group_objects.items()
                    },
                    parameters=RecoveredParameters(
                        values=dict(parameters.get("values", {})),
                        unknown=list(parameters.get("unknown", [])),
                        lossy=list(parameters.get("lossy", [])),
                        differing_bytes=int(parameters.get("differing_bytes", 0)),
                        differing_objects=int(parameters.get("differing_objects", 0)),
                        limited=bool(parameters.get("limited", False)),
                        differences=tuple(
                            _difference_of(found)
                            for found in parameters.get("differences", [])
                        ),
                    ),
                    mask_version=int(str(record.get("mask_version", "0")), 0),
                    dossier=DeviceDossier(**dossier),
                    parameter_segments={
                        segment_id: bytes.fromhex(data)
                        for segment_id, data in segments.items()
                    },
                    property_values={
                        (
                            entry["object_index"],
                            entry.get("object_type"),
                            int(entry["property_id"]),
                            int(entry["occurrence"]),
                        ): bytes.fromhex(entry["data"])
                        for entry in properties
                    },
                    effort=RecoveryEffort(record.get("search_effort", "fast")),
                    native_data=bytes.fromhex(record["native_data"])
                    if record.get("native_data") is not None
                    else None,
                    factory_image=_factory_image_of(record["factory_image"])
                    if record.get("factory_image") is not None
                    else None,
                    addin_data={
                        app_id: {
                            name: bytes.fromhex(data) for name, data in entries.items()
                        }
                        for app_id, entries in record.get("addin_data", {}).items()
                    },
                    object_indices={
                        (int(entry["object_type"]), int(entry["occurrence"])): int(
                            entry["index"]
                        )
                        for entry in indices
                    },
                    unread=tuple(str(part) for part in record.get("unread", [])),
                )
            )
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError(f"not a recovery snapshot: {exc}") from exc
    return devices


def snapshots_json(devices: Sequence[RecoveredDevice]) -> str:
    """Serialise recovered devices to a pretty-printed JSON snapshot document."""
    return json.dumps(
        {"devices": [device_snapshot(device) for device in devices]},
        indent=2,
        ensure_ascii=False,
    )
