"""Resource image headers, masks, relocations and property values."""

from __future__ import annotations

import binascii
import struct
from dataclasses import dataclass

from .blob import MAX_PROJECT_SIZE, RcpError

_HEADER = struct.Struct("<6HIHI")
_RESOURCE = struct.Struct("<7I2H")
_RELOCATION = struct.Struct("<IHH")
_PROPERTY = struct.Struct("<3H")


def _unsigned(value: int, bits: int, name: str) -> None:
    if type(value) is not int or not 0 <= value < 1 << bits:
        raise RcpError(f"Invalid image {name}")


def crc(data: bytes) -> int:
    """The resource checksum, including its final sixteen zero bits."""
    return binascii.crc_hqx(data, 0x1D0F)


@dataclass(frozen=True)
class Relocation:
    offset: int
    kind: int
    target: int


@dataclass(frozen=True)
class Resource:
    index: int
    address: int
    data: bytes
    mask: bytes | None = None
    relocations: tuple[Relocation, ...] = ()
    flags: int = 0

    def validate(self) -> None:
        _unsigned(self.index, 32, "resource index")
        _unsigned(self.address, 32, "resource address")
        _unsigned(self.flags, 16, "resource flags")
        if (
            self.index < 4
            or len(self.data) > MAX_PROJECT_SIZE
            or self.address + len(self.data) > 1 << 32
        ):
            raise RcpError("Invalid image resource range")
        if self.mask is not None and (
            not self.data or len(self.mask) != len(self.data)
        ):
            raise RcpError("Image resource mask length does not match its data")
        for relocation in self.relocations:
            _unsigned(relocation.offset, 32, "relocation offset")
            _unsigned(relocation.kind, 16, "relocation kind")
            _unsigned(relocation.target, 16, "relocation target")
            if relocation.offset >= len(self.data):
                raise RcpError("Image relocation is outside its resource")


@dataclass(frozen=True)
class Property:
    object_index: int
    pid: int
    data: bytes

    def validate(self) -> None:
        _unsigned(self.object_index, 16, "property object")
        _unsigned(self.pid, 16, "property identifier")
        _unsigned(len(self.data), 16, "property size")


@dataclass(frozen=True)
class Image:
    """The managed resource layout; memory addresses do not imply a bus transport."""

    version: int
    individual_address: int
    domain_address: int
    min_mask: int
    min_revision: int
    resources: tuple[Resource, ...]
    properties: tuple[Property, ...] = ()

    def validate(self) -> None:
        if self.version not in (2, 3):
            raise RcpError("Unsupported resource image version")
        for name in (
            "individual_address",
            "domain_address",
            "min_mask",
            "min_revision",
        ):
            _unsigned(getattr(self, name), 16, name)
        if len(self.resources) > 4096 or len(self.properties) > 65535:
            raise RcpError("Image entry count limit exceeded")
        indices = [resource.index for resource in self.resources]
        if indices != sorted(set(indices)):
            raise RcpError("Image resources must have unique ascending indices")
        for resource in self.resources:
            resource.validate()
        keys: set[tuple[int, int]] = set()
        for prop in self.properties:
            prop.validate()
            key = prop.object_index, prop.pid
            if key in keys:
                raise RcpError("Duplicate image property")
            keys.add(key)

    def write(self) -> bytes:
        """Pack in resource order and preserve the caller's explicit property order."""
        self.validate()
        payload_size = sum(
            len(r.data) + (len(r.mask) if r.mask is not None else 0)
            for r in self.resources
        )
        relocation_size = sum(
            len(r.relocations) * _RELOCATION.size for r in self.resources
        )
        data_start = _HEADER.size + _RESOURCE.size * len(self.resources)
        relocation_start = data_start + payload_size
        property_start = relocation_start + relocation_size
        total = property_start + sum(
            _PROPERTY.size + len(p.data) for p in self.properties
        )
        if total > MAX_PROJECT_SIZE:
            raise RcpError("Resource image is too large")
        result = bytearray(total)
        _HEADER.pack_into(
            result,
            0,
            self.version,
            self.individual_address,
            self.domain_address,
            self.min_mask,
            self.min_revision,
            len(self.resources),
            _HEADER.size if self.resources else 0,
            len(self.properties),
            property_start if self.properties else 0,
        )
        data_cursor, relocation_cursor = data_start, relocation_start
        for index, resource in enumerate(self.resources):
            start = data_cursor if resource.data else 0
            result[data_cursor : data_cursor + len(resource.data)] = resource.data
            data_cursor += len(resource.data)
            mask_start = data_cursor if resource.mask is not None else 0
            if resource.mask is not None:
                result[data_cursor : data_cursor + len(resource.mask)] = resource.mask
                data_cursor += len(resource.mask)
            reloc_start = relocation_cursor if resource.relocations else 0
            for relocation in resource.relocations:
                _RELOCATION.pack_into(
                    result,
                    relocation_cursor,
                    relocation.offset,
                    relocation.kind,
                    relocation.target,
                )
                relocation_cursor += _RELOCATION.size
            _RESOURCE.pack_into(
                result,
                _HEADER.size + _RESOURCE.size * index,
                resource.index,
                resource.address,
                len(resource.data),
                start,
                mask_start,
                len(resource.relocations),
                reloc_start,
                resource.flags,
                crc(resource.data),
            )
        cursor = property_start
        for prop in self.properties:
            _PROPERTY.pack_into(
                result, cursor, prop.object_index, prop.pid, len(prop.data)
            )
            cursor += _PROPERTY.size
            result[cursor : cursor + len(prop.data)] = prop.data
            cursor += len(prop.data)
        return bytes(result)

    @classmethod
    def read(cls, data: bytes) -> Image:
        """Read bounded, non-overlapping image regions and verify every resource checksum."""
        if not _HEADER.size <= len(data) <= MAX_PROJECT_SIZE:
            raise RcpError("Invalid resource image size")
        (
            version,
            address,
            domain,
            mask,
            revision,
            count,
            directory,
            prop_count,
            prop_start,
        ) = _HEADER.unpack_from(data)
        if count > 4096 or (not count and directory) or (not prop_count and prop_start):
            raise RcpError("Invalid image directory or property offset")
        spans: list[tuple[int, int]] = [(0, _HEADER.size)]
        allocated = _HEADER.size

        def take(start: int, length: int) -> bytes:
            nonlocal allocated
            if not length:
                if start:
                    raise RcpError("Empty image region has an offset")
                return b""
            if start < _HEADER.size or length > len(data) - start:
                raise RcpError("Image region is outside the input")
            if length > len(data) - allocated:
                raise RcpError("Image regions exceed the input size")
            allocated += length
            spans.append((start, start + length))
            return data[start : start + length]

        entries = take(directory, _RESOURCE.size * count)
        resources: list[Resource] = []
        for index in range(count):
            (
                number,
                base,
                length,
                start,
                mask_start,
                reloc_count,
                reloc_start,
                flags,
                checksum,
            ) = _RESOURCE.unpack_from(entries, index * _RESOURCE.size)
            payload = take(start, length)
            resource_mask = take(mask_start, length) if mask_start else None
            reloc_bytes = take(reloc_start, reloc_count * _RELOCATION.size)
            if crc(payload) != checksum:
                raise RcpError(f"Resource {number} checksum mismatch")
            relocations = tuple(
                Relocation(*row) for row in _RELOCATION.iter_unpack(reloc_bytes)
            )
            resources.append(
                Resource(number, base, payload, resource_mask, relocations, flags)
            )
        properties: list[Property] = []
        cursor = prop_start
        for _ in range(prop_count):
            if cursor < _HEADER.size or len(data) - cursor < _PROPERTY.size:
                raise RcpError("Truncated image property")
            obj, pid, size = _PROPERTY.unpack_from(data, cursor)
            payload = take(cursor, _PROPERTY.size + size)
            properties.append(Property(obj, pid, payload[_PROPERTY.size :]))
            cursor += len(payload)
        end = 0
        for start, stop in sorted(spans):
            if start != end:
                raise RcpError("Overlapping image regions or unaccounted bytes")
            end = stop
        if end != len(data):
            raise RcpError("Unaccounted trailing image bytes")
        image = cls(
            version,
            address,
            domain,
            mask,
            revision,
            tuple(resources),
            tuple(properties),
        )
        image.validate()
        return image
