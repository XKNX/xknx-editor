"""Read strings from managed resource streams without deserializing objects."""

from __future__ import annotations

from dataclasses import dataclass

from .model import PdbError

MAX_RESOURCE_BYTES = 32 << 20
MAX_RESOURCE_ENTRIES = 100_000
MAX_STRING_BYTES = 1 << 20


class Reader:
    def __init__(self, data: bytes, position: int = 0) -> None:
        self.data = data
        self.position = position

    def take(self, size: int) -> bytes:
        end = self.position + size
        if size < 0 or self.position < 0 or end > len(self.data):
            raise PdbError(
                f"Truncated data at offset 0x{self.position:x} (length {size})"
            )
        value = self.data[self.position : end]
        self.position = end
        return value

    def u8(self) -> int:
        return self.take(1)[0]

    def u16(self) -> int:
        return int.from_bytes(self.take(2), "little")

    def u32(self) -> int:
        return int.from_bytes(self.take(4), "little")

    def seven_bit(self) -> int:
        result = 0
        for shift in range(0, 35, 7):
            byte = self.u8()
            if shift == 28 and byte > 15:
                raise PdbError("Invalid seven-bit integer")
            result |= (byte & 0x7F) << shift
            if byte < 128:
                return result
        raise PdbError("Invalid seven-bit integer")

    def string(self, encoding: str = "utf-8") -> str:
        size = self.seven_bit()
        if size > MAX_STRING_BYTES:
            raise PdbError("Resource string size limit exceeded")
        try:
            return self.take(size).decode(encoding)
        except UnicodeError as exc:
            raise PdbError("Invalid resource string encoding") from exc


@dataclass(frozen=True, slots=True)
class ResourceSet:
    strings: dict[str, str]
    other_types: dict[str, str]


def read_resources(data: bytes) -> ResourceSet:
    """Parse format versions 1 and 2; report non-text entries by name and type.

    Serialized user objects remain opaque, including images and custom readers.
    Resource reader class names in the header are never imported or invoked.
    """
    if len(data) > MAX_RESOURCE_BYTES:
        raise PdbError("Resource stream size limit exceeded")
    reader = Reader(data)
    if reader.u32() != 0xBEEFCACE:
        raise PdbError("Invalid managed resource magic")
    if reader.u32() != 1:
        raise PdbError("Unsupported resource manager header version")
    reader.take(reader.u32())
    version, count, types_count = reader.u32(), reader.u32(), reader.u32()
    if version not in (1, 2):
        raise PdbError(f"Unsupported resource format version {version}")
    if count > MAX_RESOURCE_ENTRIES or types_count > MAX_RESOURCE_ENTRIES:
        raise PdbError("Resource entry count limit exceeded")
    types = [reader.string() for _ in range(types_count)]
    reader.take((-reader.position) % 8)
    reader.take(count * 4)
    positions = [reader.u32() for _ in range(count)]
    data_offset = reader.u32()
    names_offset = reader.position
    if not names_offset <= data_offset <= len(data):
        raise PdbError("Invalid resource data section offset")
    names: dict[str, int] = {}
    name_data = data[names_offset:data_offset]
    for offset in positions:
        pos = names_offset + offset
        if not names_offset <= pos < data_offset:
            raise PdbError("Invalid resource name offset")
        name_reader = Reader(name_data, offset)
        name = name_reader.string("utf-16-le")
        value_offset = data_offset + name_reader.u32()
        if name in names or not data_offset <= value_offset < len(data):
            raise PdbError("Duplicate resource name or invalid value offset")
        names[name] = value_offset
    starts = sorted(set(names.values()))
    ends = dict(zip(starts, [*starts[1:], len(data)], strict=True))
    strings: dict[str, str] = {}
    other: dict[str, str] = {}
    for name, offset in names.items():
        value_reader = Reader(data[offset : ends[offset]])
        type_code = value_reader.seven_bit()
        if version == 1:
            if type_code == 0xFFFFFFFF:
                other[name] = "null"
                continue
            if type_code >= len(types):
                raise PdbError("Invalid resource type index")
            type_name = types[type_code]
            is_string = type_name.split(",", 1)[0] == "System.String"
        else:
            if type_code >= 64 and type_code - 64 >= len(types):
                raise PdbError("Invalid resource user type index")
            type_name = (
                types[type_code - 64]
                if type_code >= 64
                else f"ResourceTypeCode({type_code})"
            )
            is_string = type_code == 1
        if is_string:
            strings[name] = value_reader.string()
            if value_reader.position != len(value_reader.data):
                raise PdbError("Trailing bytes in string resource")
        else:
            other[name] = type_name
    return ResourceSet(strings, other)


def compressed_uint(reader: Reader) -> int:
    """Read the distinct compressed integer encoding used by CLI metadata."""
    first = reader.u8()
    if first < 0x80:
        return first
    if first < 0xC0:
        return ((first & 0x3F) << 8) | reader.u8()
    if first < 0xE0:
        return ((first & 0x1F) << 24) | int.from_bytes(reader.take(3), "big")
    raise PdbError("Invalid compressed metadata integer")


def serialized_string(reader: Reader) -> str | None:
    if reader.position < len(reader.data) and reader.data[reader.position] == 0xFF:
        reader.position += 1
        return None
    size = compressed_uint(reader)
    if size > MAX_STRING_BYTES:
        raise PdbError("Metadata string size limit exceeded")
    try:
        return reader.take(size).decode("utf-8")
    except UnicodeError as exc:
        raise PdbError("Invalid metadata string encoding") from exc
