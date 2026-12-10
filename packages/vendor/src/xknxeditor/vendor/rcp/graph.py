"""Typed graph construction and collection edits for project serialization."""

from __future__ import annotations

import struct
from collections.abc import Iterable, Mapping
from uuid import UUID, uuid4

from xknxeditor.vendor.powertool.nrbf import (
    ArrayInfo,
    ClassInfo,
    Document,
    Record,
    Reference,
    TypeInfo,
    Value,
)

from .blob import RcpError


class Graph:
    def __init__(self, document: Document | None = None) -> None:
        self.document = document or Document(Reference(1), {}, 0)
        self._next = max((abs(i) for i in self.document.objects), default=0) + 1
        self._ids = {id(v): i for i, v in self.document.objects.items()}

    def add(self, value: Value, *, struct_: bool = False) -> Reference:
        identity = -self._next if struct_ else self._next
        self._next += 1
        self.document.objects[identity] = value
        self._ids[id(value)] = identity
        return Reference(identity)

    def reference(self, record: Record) -> Reference:
        return Reference(self._ids[id(record)])

    def resolve(self, value: Value) -> Value:
        return self.document.resolve(value)

    def record(self, value: Value) -> Record:
        value = self.resolve(value)
        if not isinstance(value, Record):
            raise RcpError("Expected a project record")
        return value

    def library(self, identity: str) -> int:
        for index, value in self.document.libraries.items():
            if identity == value:
                return index
        index = max(self.document.libraries, default=0) + 1
        self.document.libraries[index] = identity
        return index

    def type_of(self, value: Value) -> TypeInfo:
        if isinstance(value, Reference):
            if value.id in self.document.classes:
                info = self.document.classes[value.id]
                return TypeInfo(
                    3 if info.library is None else 4, info.name, info.library
                )
            if value.id in self.document.arrays:
                info = self.document.arrays[value.id]
                if info.tag == 15:
                    return TypeInfo(7, info.element.detail)
                return TypeInfo(5)
            value = self.resolve(value)
        if isinstance(value, str):
            return TypeInfo(1)
        if isinstance(value, bool):
            return TypeInfo(0, 1)
        if isinstance(value, int):
            return TypeInfo(0, 8)
        if isinstance(value, float):
            return TypeInfo(0, 6)
        if value is None:
            return TypeInfo(2)
        raise RcpError("A project object needs a typed reference")

    def object(
        self,
        name: str,
        fields: Mapping[str, Value],
        *,
        library: str | None = None,
        types: Mapping[str, int | TypeInfo] | None = None,
        struct_: bool = False,
    ) -> Reference:
        record = Record(name, {})
        reference = self.add(record, struct_=struct_)
        infos: list[TypeInfo] = []
        for key, value in fields.items():
            declared = (types or {}).get(key)
            info = TypeInfo(0, declared) if isinstance(declared, int) else declared
            infos.append(info or self.type_of(value))
            record.members[key] = self.add(value) if isinstance(value, str) else value
        self.document.classes[reference.id] = ClassInfo(
            name,
            tuple(fields),
            tuple(infos),
            self.library(library) if library else None,
        )
        return reference

    def set(self, record: Record, name: str, value: Value) -> None:
        if name not in record.members:
            raise RcpError(f"Missing project member {record.type_name}.{name}")
        identity = self.reference(record).id
        info = self.document.classes[identity]
        slot = info.members.index(name)
        previous = info.types[slot]
        replacement = previous if previous.kind == 0 else self.type_of(value)
        self.document.classes[identity] = ClassInfo(
            info.name,
            info.members,
            (*info.types[:slot], replacement, *info.types[slot + 1 :]),
            info.library,
        )
        record.members[name] = self.add(value) if isinstance(value, str) else value

    def array(
        self, values: Iterable[Value], *, primitive: int | None = None
    ) -> Reference:
        items = list(values)
        reference = self.add(items)
        self.document.arrays[reference.id] = ArrayInfo(
            15 if primitive else 16,
            TypeInfo(0, primitive) if primitive else TypeInfo(2),
        )
        if primitive is None:
            for index, item in enumerate(items):
                if isinstance(item, str):
                    items[index] = self.add(item)
                elif isinstance(item, bool | int | float):
                    info = self.type_of(item)
                    assert isinstance(info.detail, int)
                    self.document.primitives[reference.id, index] = info.detail
                elif item is not None and not isinstance(item, Reference):
                    raise RcpError("Invalid project array element")
        return reference

    def list(self, values: Iterable[Value] = ()) -> Reference:
        items = list(values)
        return self.object(
            "System.Collections.ArrayList",
            {"_items": self.array(items), "_size": len(items), "_version": len(items)},
        )

    def table(self, pairs: Iterable[tuple[Value, Value]] = ()) -> Reference:
        entries = list(pairs)
        return self.object(
            "System.Collections.Hashtable",
            {
                "LoadFactor": 0.72,
                "Version": len(entries),
                "Comparer": None,
                "HashCodeProvider": None,
                "HashSize": max(3, len(entries) * 2 + 1),
                "Keys": self.array(k for k, _ in entries),
                "Values": self.array(v for _, v in entries),
            },
            types={"LoadFactor": 11},
        )

    def guid(self, value: UUID | None = None) -> Reference:
        values = struct.unpack("<ihh8B", (value or uuid4()).bytes_le)
        names = tuple("_" + char for char in "abcdefghijk")
        return self.object(
            "System.Guid",
            dict(zip(names, values, strict=True)),
            types=dict(zip(names, (8, 7, 7, *([2] * 8)), strict=True)),
            struct_=True,
        )

    def items(self, value: Value) -> list[Value]:
        seen: set[int] = set()
        size: int | None = None
        while isinstance(value := self.resolve(value), Record):
            if id(value) in seen or len(seen) >= 16:
                raise RcpError("Invalid project collection chain")
            seen.add(id(value))
            if "ar" in value.members:
                value = value.members["ar"]
                continue
            key = next(
                (k for k in value.members if k.rsplit("+", 1)[-1] == "_items"), None
            )
            if key is None:
                raise RcpError("Invalid project collection")
            count = value.members[key.removesuffix("_items") + "_size"]
            if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                raise RcpError("Invalid project collection size")
            size = count if size is None else min(size, count)
            value = value.members[key]
        if value is None:
            return []
        if not isinstance(value, list) or (size is not None and size > len(value)):
            raise RcpError("Invalid project collection storage")
        return value[:size]

    def replace_items(self, collection: Record, values: Iterable[Value]) -> None:
        if "ar" in collection.members:
            self.set(collection, "ar", self.list(values))
            return
        key = next(
            (k for k in collection.members if k.rsplit("+", 1)[-1] == "_items"), None
        )
        if key is None:
            raise RcpError("Invalid project collection")
        prefix = key.removesuffix("_items")
        items = list(values)
        self.set(collection, key, self.array(items))
        self.set(collection, prefix + "_size", len(items))
        version = collection.members[prefix + "_version"]
        if not isinstance(version, int):
            raise RcpError("Invalid project collection version")
        self.set(collection, prefix + "_version", version + 1)
