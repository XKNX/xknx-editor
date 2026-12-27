"""Byte-built CLI assemblies: product databases without any manufacturer data."""

import struct
from dataclasses import dataclass, field

CONTRACT = "4.5.470.0"
_PRODUCT_DATA = "BJE.pp.ProductData"
_BASE = 0x2000
_RAW = 0x200

VOID, BOOL, I4, U4, I8, U8 = b"\x01", b"\x02", b"\x08", b"\x09", b"\x0a", b"\x0b"
STRING, OBJECT = b"\x0e", b"\x1c"

_ROWS = {
    0: "<HHHHH",  # Module
    1: "<HHH",  # TypeRef
    2: "<IHHHHH",  # TypeDef
    4: "<HHH",  # Field
    6: "<IHHHHH",  # MethodDef
    10: "<HHH",  # MemberRef
    12: "<HHH",  # CustomAttribute
    27: "<H",  # TypeSpec
    29: "<IH",  # FieldRVA
    32: "<IHHHHIHHH",  # Assembly
    35: "<HHHHIHHHH",  # AssemblyRef
    40: "<IIHH",  # ManifestResource
    41: "<HH",  # NestedClass
}


def signature(result: bytes, *parameters: bytes, instance: bool = True) -> bytes:
    flags = 0x20 if instance else 0
    return bytes([flags, len(parameters)]) + result + b"".join(parameters)


def class_type(token: int) -> bytes:
    """A class in a signature, by the token of its definition, reference or specification."""
    tag = {2: 0, 1: 1, 27: 2}[token >> 24]
    return bytes([0x12, (token & 0xFFFFFF) << 2 | tag])


def op(opcode: int, token: int) -> bytes:
    return bytes([opcode]) + struct.pack("<I", token)


def serialized(text: str | None) -> bytes:
    if text is None:
        return b"\xff"
    data = text.encode()
    assert len(data) < 128
    return bytes([len(data)]) + data


def resource_stream(entries: dict[str, str | None]) -> bytes:
    """A version 2 resource stream; None stores a value that is not a text."""
    names, positions, values = b"", b"", b""
    for name, text in entries.items():
        positions += struct.pack("<I", len(names))
        encoded = name.encode("utf-16-le")
        names += bytes([len(encoded)]) + encoded + struct.pack("<I", len(values))
        values += b"\x08\x07\0\0\0" if text is None else b"\x01" + serialized(text)
    head = struct.pack(
        "<IIIIII", 0xBEEFCACE, 1, 0, 2, len(entries), 0
    )  # magic, header version, header size, version, entries, types
    head += bytes(-len(head) % 8) + bytes(4 * len(entries)) + positions
    return head + struct.pack("<I", len(head) + 4 + len(names)) + names + values


@dataclass
class AssemblyBuilder:
    """Collects metadata rows in declaration order. ``rows`` may be changed before ``build``."""

    name: str = "ExampleDatabase"
    version: tuple[int, int, int, int] = (1, 2, 3, 4)
    culture: str = ""
    contracts: tuple[str, ...] = ("ProductData", "PDBEnums")
    rows: dict[int, list[list[int]]] = field(
        default_factory=lambda: {number: [] for number in _ROWS}
    )
    strings: bytearray = field(default_factory=lambda: bytearray(1))
    blobs: bytearray = field(default_factory=lambda: bytearray(1))
    user_strings: bytearray = field(default_factory=lambda: bytearray(1))
    data: bytearray = field(default_factory=lambda: bytearray(72))
    resources: bytearray = field(default_factory=bytearray)

    def __post_init__(self) -> None:
        self._tokens: dict[tuple[object, ...], int] = {}
        self.rows[0].append([0, self.string(self.name), 0, 0, 0])
        self.rows[32].append(
            [0x8004, *self.version, 0, 0]
            + [self.string(text) for text in (self.name, self.culture)]
        )
        for contract in self.contracts:
            self.assembly_ref(contract, CONTRACT)
        self.type_def("<Module>", None)

    def _row(self, table: int, *values: int) -> int:
        self.rows[table].append(list(values))
        return table << 24 | len(self.rows[table])

    def string(self, text: str) -> int:
        if not text:
            return 0
        self.strings += text.encode() + b"\0"
        return len(self.strings) - len(text.encode()) - 1

    def blob(self, data: bytes) -> int:
        assert len(data) < 128
        self.blobs += bytes([len(data)]) + data
        return len(self.blobs) - len(data) - 1

    def user_string(self, text: str) -> int:
        data = text.encode("utf-16-le", "surrogatepass") + b"\0"
        assert len(data) < 128
        self.user_strings += bytes([len(data)]) + data
        return 0x70 << 24 | (len(self.user_strings) - len(data) - 1)

    def ldstr(self, text: str) -> bytes:
        return op(0x72, self.user_string(text))

    def assembly_ref(self, name: str, version: str) -> int:
        parts = [int(n) for n in version.split(".")]
        return self._row(35, *parts, 0, 0, self.string(name), 0, 0)

    def type_ref(self, name: str) -> int:
        """A referenced type by its full name, ``Outer+Inner`` for a nested one."""
        if ("type", name) not in self._tokens:
            outer, plus, inner = name.rpartition("+")
            if plus:
                scope = (self.type_ref(outer) & 0xFFFFFF) << 2 | 3
                namespace = ""
            else:
                scope = 1 << 2 | 2
                namespace, _, inner = name.rpartition(".")
            self._tokens["type", name] = self._row(
                1, scope, self.string(inner), self.string(namespace)
            )
        return self._tokens["type", name]

    def type_spec(self, blob: bytes) -> int:
        return self._row(27, self.blob(blob))

    def member_ref(self, owner: int | str, name: str, blob: bytes) -> int:
        token = self.type_ref(owner) if isinstance(owner, str) else owner
        key = ("member", token, name, blob)
        if key not in self._tokens:
            tag = {2: 0, 1: 1, 27: 4}[token >> 24]
            self._tokens[key] = self._row(
                10,
                (token & 0xFFFFFF) << 3 | tag,
                self.string(name),
                self.blob(blob),
            )
        return self._tokens[key]

    def type_def(self, name: str, base: str | None, *, outer: int | None = None) -> int:
        """Start a type; the methods and fields added next belong to it."""
        extends = 0 if base is None else (self.type_ref(base) & 0xFFFFFF) << 2 | 1
        namespace, _, short = name.rpartition(".")
        token = self._row(
            2,
            0,
            self.string(short),
            self.string(namespace),
            extends,
            len(self.rows[4]) + 1,
            len(self.rows[6]) + 1,
        )
        if outer is not None:
            self._row(41, token & 0xFFFFFF, outer & 0xFFFFFF)
        return token

    def place(self, data: bytes) -> int:
        """Store data in the section and return its address."""
        self.data += bytes(-len(self.data) % 4)
        self.data += data
        return _BASE + len(self.data) - len(data)

    def method(
        self, name: str, blob: bytes, code: bytes, *, body: bytes | None = None
    ) -> int:
        """Add a method with ``code``, or with a complete ``body`` including its header."""
        if body is None:
            body = struct.pack("<HHII", 0x3003, 8, len(code), 0) + code
        return self._row(
            6, self.place(body), 0, 0, self.string(name), self.blob(blob), 1
        )

    def field(self, name: str, kind: bytes, *, data: bytes | None = None) -> int:
        token = self._row(4, 0, self.string(name), self.blob(b"\x06" + kind))
        if data is not None:
            self._row(29, self.place(data), token & 0xFFFFFF)
        return token

    def attribute(self, owner: int, constructor: int, data: bytes) -> None:
        tag = {2: 3, 1: 2}[owner >> 24]
        kind = {6: 2, 10: 3}[constructor >> 24]
        self._row(
            12,
            (owner & 0xFFFFFF) << 5 | tag,
            (constructor & 0xFFFFFF) << 3 | kind,
            self.blob(data),
        )

    def resource(self, name: str, data: bytes) -> None:
        self._row(40, len(self.resources), 1, self.string(name), 0)
        self.resources += struct.pack("<I", len(data)) + data

    # Shapes of the generated product classes.

    def product_type(
        self, name: str, base: str, *, outer: int | None = None, code: bytes = b""
    ) -> int:
        """A definition type whose constructor calls its base, then runs ``code``."""
        base = f"{_PRODUCT_DATA}.{base}"
        token = self.type_def(name, base, outer=outer)
        call = op(0x28, self.member_ref(base, ".ctor", signature(VOID)))
        self.method(".ctor", signature(VOID), b"\x02" + call + code + b"\x2a")
        return token

    def constructor(self) -> int:
        """The token of the constructor added last."""
        return 6 << 24 | len(self.rows[6])

    def guid(self, number: int) -> bytes:
        call = self.member_ref("System.Guid", ".ctor", signature(VOID, STRING))
        return self.ldstr(f"00000000-0000-0000-0000-{number:012}") + op(0x73, call)

    def channel_factory(self, constructor: int, number: int) -> int:
        """``Create`` of a channel type: new, Initialize with seven arguments, return."""
        initialize = self.member_ref(
            f"{_PRODUCT_DATA}.Channel",
            "Initialize",
            signature(VOID, STRING, I4, STRING, I4, BOOL, I4, OBJECT),
        )
        code = op(0x73, constructor) + b"\x0a\x06"
        code += self.ldstr("Example channel") + bytes([0x1F, number])
        code += b"\x14\x16\x17\x18" + self.guid(number) + op(0x6F, initialize)
        return self.method(
            "Create", signature(OBJECT, instance=False), code + b"\x06\x2a"
        )

    def build(self) -> bytes:
        resources = self.place(bytes(self.resources)) if self.resources else 0
        used = {number: rows for number, rows in self.rows.items() if rows}
        tables = struct.pack("<IBBBB", 0, 2, 0, 0, 1)
        tables += struct.pack("<QQ", sum(1 << number for number in used), 0)
        tables += b"".join(struct.pack("<I", len(rows)) for rows in used.values())
        for number, rows in used.items():
            tables += b"".join(struct.pack(_ROWS[number], *row) for row in rows)
        streams = [
            (b"#~", tables),
            (b"#Strings", bytes(self.strings)),
            (b"#US", bytes(self.user_strings)),
            (b"#Blob", bytes(self.blobs)),
        ]
        header = struct.pack("<IHHII", 0x424A5342, 1, 1, 0, 12) + b"v4.0.30319\0\0"
        header += struct.pack("<HH", 0, len(streams))
        names = [name + bytes(4 - len(name) % 4) for name, _ in streams]
        offset = len(header) + sum(8 + len(name) for name in names)
        content = b""
        for name, (_, data) in zip(names, streams, strict=True):
            data += bytes(-len(data) % 4)
            header += struct.pack("<II", offset + len(content), len(data)) + name
            content += data
        metadata = self.place(header + content)
        cli = struct.pack("<IHHII", 72, 2, 5, metadata, len(header + content))
        cli += struct.pack("<IIII", 1, 0, resources, len(self.resources))
        self.data[: len(cli)] = cli
        size = -(-len(self.data) // 0x200) * 0x200
        image = bytearray(_RAW)
        image[:2] = b"MZ"
        struct.pack_into("<I", image, 60, 0x80)
        # PE32 with one section and the CLI header as data directory 14.
        struct.pack_into("<4sHH12xHH", image, 0x80, b"PE\0\0", 0x14C, 1, 0xE0, 0x2102)
        struct.pack_into("<H", image, 0x98, 0x10B)
        struct.pack_into("<III", image, 0x98 + 28, 0x10000000, 0x2000, 0x200)
        struct.pack_into("<II", image, 0x98 + 56, _BASE + size, _RAW)
        struct.pack_into("<I", image, 0x98 + 92, 16)
        struct.pack_into("<II", image, 0x98 + 96 + 14 * 8, _BASE, 72)
        struct.pack_into("<8sIIII", image, 0x178, b".text", size, _BASE, size, _RAW)
        return bytes(image + self.data.ljust(size, b"\0"))
