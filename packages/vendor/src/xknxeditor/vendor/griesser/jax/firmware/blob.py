"""The configuration blob: a list of package containers, each a list of type containers,
each a list of nodes holding one firmware module.

A container is ``[u8 id][u16 big-endian length][content]``, a node ``[u8 length][payload]``.
Containers and nodes are written in the order of their ids; a node's id is its position.
"""

import dataclasses
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import IntEnum, IntFlag
from typing import cast

from . import blind, functionality, output, sensor, service
from .bitstream import BitWriter, Decodable, DecodeError, Encodable
from .bitstream import decode as decode_module
from .bitstream import encode as encode_module


class Package(IntEnum):
    BIOS = 0
    SERVICE = 1
    SENSOR = 2
    OUTPUT = 3
    BLIND = 4
    FUNCTIONALITY = 5


class BiosType(IntEnum):
    UART = 0
    IOOP_HMI = 1
    IOOP_GROUPOP = 2
    IOOP_LOCALOP = 3
    GPIO = 4
    RAPP = 5
    IOKNX = 6
    IOSPI = 7
    DAQ = 8
    I2C_EEPROM = 9
    I2C_MEM = 10
    IOSYSEV = 11
    IOOB_KNX_SAVE = 12
    RTC = 13
    KTD = 14


class ServiceType(IntEnum):
    KNXS = 1
    MRI = 2
    RELC = 3
    ETA_ADC = 4
    BIST = 5
    MCA = 6
    CHFA_CH = 7
    MDSS = 8
    CHFA = 9
    FO = 10
    CHFA_CH_CHANNEL = 11
    EEFS = 12
    STATS = 13
    BBSPS = 14
    SYSEV = 15
    SCST = 16
    PLCOM = 17
    RADIO = 18
    RADIO_PL2 = 19
    EXMD = 20
    TG = 21
    POMA = 22
    CLKM = 23
    FTL = 24
    FS = 25
    LOG = 26
    FLDR = 27
    RC = 28
    MODMAN = 29
    MODCOM = 30
    EMC = 31
    SEG = 32
    STK = 33
    FARE = 34
    US = 35
    INFD = 36
    PAMA = 37
    CFGFS = 38
    MINFS = 39
    DSC = 40
    TISY = 41


class SensorType(IntEnum):
    S_GROBJ = 4
    S_SWI = 5
    S_OP = 6
    S_HMI = 7
    S_GLT = 8
    S_AINT = 9
    S_SYSEV = 10
    S_SCENE = 11
    S_UNI = 12
    S_RM = 13
    S_STATS = 14


class OutputType(IntEnum):
    O_SGO_MVCMD = 1
    O_SGO_LOCK = 2
    O_CHST = 3
    O_SWI = 4
    O_UTPO = 5
    O_OP = 6
    O_SGO_CORRECTION = 7
    O_HMI = 9
    O_SGO_LIMIT = 10
    O_GLT = 11
    O_MODE = 12
    O_SYSEV = 13
    O_SCN = 14
    O_UNI = 15
    O_HMI_OP = 16
    O_BMUX = 17
    O_STATS = 18
    O_DIAG = 19
    O_RM = 20


class BlindType(IntEnum):
    BM = 1
    BCR = 2
    MC = 3
    BCR_SOURCE = 7


class FunctionalityType(IntEnum):
    F_HMI = 1
    F_OP = 2
    F_MODE = 3
    F_SWI = 4
    F_SYSEV = 5


TYPES: dict[Package, type[IntEnum]] = {
    Package.BIOS: BiosType,
    Package.SERVICE: ServiceType,
    Package.SENSOR: SensorType,
    Package.OUTPUT: OutputType,
    Package.BLIND: BlindType,
    Package.FUNCTIONALITY: FunctionalityType,
}

# The module versions a node of a package and type can hold, newest first. Nodes of other
# types stay raw bytes.
MODULES: dict[tuple[int, int], tuple[type[Decodable], ...]] = {
    (Package.SERVICE, ServiceType.CHFA_CH_CHANNEL): (service.ChannelV0,),
    (Package.SERVICE, ServiceType.BBSPS): (service.BbspsV0,),
    (Package.SERVICE, ServiceType.SCST): (service.SceneStorageV0,),
    (Package.SERVICE, ServiceType.LOG): (service.LogV0,),
    (Package.SENSOR, SensorType.S_GROBJ): (sensor.GriesserObjectV0,),
    (Package.SENSOR, SensorType.S_SWI): (sensor.SwitchV0,),
    (Package.SENSOR, SensorType.S_OP): (sensor.OperationV0,),
    (Package.SENSOR, SensorType.S_GLT): (sensor.GltV0,),
    (Package.SENSOR, SensorType.S_AINT): (sensor.AnalogIntegerV0,),
    (Package.SENSOR, SensorType.S_SYSEV): (sensor.SystemEventV0,),
    (Package.SENSOR, SensorType.S_SCENE): (sensor.SceneV0,),
    (Package.SENSOR, SensorType.S_UNI): (sensor.UniversalV0,),
    (Package.SENSOR, SensorType.S_STATS): (sensor.StatisticsV0,),
    (Package.OUTPUT, OutputType.O_SGO_MVCMD): (output.GriesserObjectMoveCommandV0,),
    (Package.OUTPUT, OutputType.O_SGO_LOCK): (output.GriesserObjectLockV1,),
    (Package.OUTPUT, OutputType.O_CHST): (
        output.ChannelStatusV3,
        output.ChannelStatusV2,
        output.ChannelStatusV1,
    ),
    (Package.OUTPUT, OutputType.O_SWI): (
        output.SwitchV2,
        output.SwitchV1,
        output.SwitchV0,
    ),
    (Package.OUTPUT, OutputType.O_OP): (output.OperationV1, output.OperationV0),
    (Package.OUTPUT, OutputType.O_SGO_CORRECTION): (output.GriesserObjectCorrectionV0,),
    (Package.OUTPUT, OutputType.O_SGO_LIMIT): (output.GriesserObjectLimitV0,),
    (Package.OUTPUT, OutputType.O_GLT): (output.GltV0,),
    (Package.OUTPUT, OutputType.O_MODE): (output.OperatingModeV0,),
    (Package.OUTPUT, OutputType.O_SYSEV): (output.SystemEventV1, output.SystemEventV0),
    (Package.OUTPUT, OutputType.O_SCN): (output.SceneV0,),
    (Package.OUTPUT, OutputType.O_UNI): (output.UniversalV0,),
    (Package.OUTPUT, OutputType.O_BMUX): (output.BinaryMultiplexerV0,),
    (Package.OUTPUT, OutputType.O_STATS): (output.StatisticsV0,),
    (Package.BLIND, BlindType.BM): (blind.BlindModelV0,),
    (Package.BLIND, BlindType.BCR): (
        blind.BlindConflictResolverV1,
        blind.BlindConflictResolverV0,
    ),
    (Package.BLIND, BlindType.MC): (blind.MotorControlV0,),
    (Package.FUNCTIONALITY, FunctionalityType.F_OP): (
        functionality.OperationV1,
        functionality.OperationV0,
    ),
    (Package.FUNCTIONALITY, FunctionalityType.F_MODE): (functionality.ModeV0,),
    (Package.FUNCTIONALITY, FunctionalityType.F_SWI): (functionality.SwitchV0,),
    (Package.FUNCTIONALITY, FunctionalityType.F_SYSEV): (functionality.SystemEventV0,),
}


@dataclass(kw_only=True)
class RawNode:
    """A node whose payload matches no known module."""

    payload: bytes

    def encode(self, w: BitWriter) -> None:
        for byte in self.payload:
            w.write(byte, 8)


@dataclass(kw_only=True)
class TypeContainer:
    type: int
    nodes: list[Encodable] = field(default_factory=list[Encodable])


@dataclass(kw_only=True)
class PackageContainer:
    package: int
    types: list[TypeContainer] = field(default_factory=list[TypeContainer])


def decode_node(package: int, type_: int, payload: bytes) -> Encodable:
    """The module in ``payload``: the first version that reads it and writes the same bytes
    back, else a :class:`RawNode`."""
    for kind in MODULES.get((package, type_), ()):
        try:
            item = decode_module(kind, payload)
        except DecodeError:
            continue
        if encode_module(item) == payload:
            return item
    return RawNode(payload=payload)


def parse_blob(blob: bytes) -> list[PackageContainer]:
    packages: list[PackageContainer] = []
    for package_id, package_data in _containers(blob):
        package = PackageContainer(package=package_id)
        for type_id, type_data in _containers(package_data):
            nodes = [
                decode_node(package_id, type_id, payload)
                for payload in _nodes(type_data)
            ]
            package.types.append(TypeContainer(type=type_id, nodes=nodes))
        packages.append(package)
    return packages


def serialize_blob(packages: Sequence[PackageContainer]) -> bytes:
    out = bytearray()
    for package in sorted(packages, key=lambda p: p.package):
        content = bytearray()
        for container in sorted(package.types, key=lambda t: t.type):
            nodes = bytearray()
            for node in container.nodes:
                payload = encode_module(node)
                if len(payload) > 0xFF:
                    raise ValueError(
                        f"A node of {len(payload)} bytes exceeds 255 bytes"
                    )
                nodes += bytes([len(payload)]) + payload
            content += _container(container.type, nodes)
        out += _container(package.package, content)
    return bytes(out)


def _container(ident: int, content: bytes | bytearray) -> bytes:
    if len(content) > 0xFFFF:
        raise ValueError(f"A container of {len(content)} bytes exceeds 65535 bytes")
    return bytes([ident]) + len(content).to_bytes(2, "big") + content


def _containers(data: bytes) -> list[tuple[int, bytes]]:
    items: list[tuple[int, bytes]] = []
    pos = 0
    while pos < len(data):
        if pos + 3 > len(data):
            raise DecodeError("The data ends inside a container header")
        size = int.from_bytes(data[pos + 1 : pos + 3], "big")
        if pos + 3 + size > len(data):
            raise DecodeError("A container reaches past the end of its parent")
        items.append((data[pos], data[pos + 3 : pos + 3 + size]))
        pos += 3 + size
    return items


def _nodes(data: bytes) -> list[bytes]:
    items: list[bytes] = []
    pos = 0
    while pos < len(data):
        size = data[pos]
        if pos + 1 + size > len(data):
            raise DecodeError("A node reaches past the end of its container")
        items.append(data[pos + 1 : pos + 1 + size])
        pos += 1 + size
    return items


@dataclass
class Entry:
    """One line of :func:`describe`: a name, its value (if any) and what it holds."""

    name: str
    value: str | None = None
    children: list["Entry"] = field(default_factory=lambda: list[Entry]())

    def text(self, indent: int = 0) -> str:
        line = "  " * indent + self.name
        if self.value is not None:
            line += f": {self.value}"
        return "\n".join([line, *(child.text(indent + 1) for child in self.children)])


def describe(blob: bytes) -> list[Entry]:
    """A readable tree of ``blob``: packages, node types, nodes with their module (and
    version) and decoded fields."""
    entries: list[Entry] = []
    for package in parse_blob(blob):
        package_name = _enum_name(Package, package.package)
        types = (
            TYPES.get(Package(package.package)) if package.package in Package else None
        )
        package_entry = Entry(package_name)
        for container in package.types:
            type_name = (
                _enum_name(types, container.type) if types else str(container.type)
            )
            type_entry = Entry(type_name, f"{len(container.nodes)} nodes")
            for index, node in enumerate(container.nodes):
                type_entry.children.append(_describe_module(f"[{index}]", node))
            package_entry.children.append(type_entry)
        entries.append(package_entry)
    return entries


def _describe_module(name: str, item: object) -> Entry:
    if isinstance(item, RawNode):
        return Entry(name, f"raw {item.payload.hex(' ')}")
    entry = Entry(name, getattr(item, "MODULE", type(item).__name__))
    if dataclasses.is_dataclass(item):
        for f in dataclasses.fields(item):
            entry.children.append(
                _describe_value(f.name, getattr(item, f.name), f.metadata.get("enum"))
            )
    return entry


def _describe_value(name: str, value: object, enum: object = None) -> Entry:
    if isinstance(value, list):
        items = cast(list[object], value)
        entry = Entry(name, f"{len(items)} items")
        entry.children = [_describe_value(f"[{i}]", v) for i, v in enumerate(items)]
        return entry
    if dataclasses.is_dataclass(value):
        return _describe_module(name, value)
    if isinstance(value, bool):
        return Entry(name, str(value))
    if isinstance(value, int) and isinstance(enum, type) and issubclass(enum, IntFlag):
        return Entry(name, _flag_names(enum, value))
    if isinstance(value, int) and isinstance(enum, type) and issubclass(enum, IntEnum):
        return Entry(name, f"{_enum_name(enum, value)} ({value})")
    return Entry(name, str(value))


def _enum_name(enum: type[IntEnum], value: int) -> str:
    try:
        return enum(value).name
    except ValueError:
        return str(value)


def _flag_names(enum: type[IntFlag], value: int) -> str:
    names = [m.name for m in enum if m.value and value & m.value == m.value and m.name]
    rest = value & ~sum(m.value for m in enum)
    if rest:
        names.append(hex(rest))
    return f"{' | '.join(names) or '0'} (0x{value:x})"
