"""What the description of a project takes from an application program, read once per program.

A parsed program takes tens of megabytes and only a few stay in memory (see
``xknxeditor.prod.application``), so the description of a project keeps just this: the group
objects and their references, the channels, the parameter blocks, the module arguments, the
allocators and the bus interfaces, with the attribute values the program holds (texts in the
product language the program was read in).

Catalog digests live in `application_digests/` under the parse cache. The catalog names its archives by
their SHA3-256 content hash and assigns that identity and the product-language preference before
loading a program. Like the parse cache, the digest cache has no global byte budget. An entry
typically takes a few KiB and has an individual size limit. The subfolder is outside parse-cache
version sweeps and product deletion; stale digests are safe to remove along with the cache.
"""

from __future__ import annotations

import contextlib
import dataclasses
import gzip
import hashlib
import io
import json
import re
import threading
import time
import zlib
from collections import Counter
from dataclasses import dataclass
from enum import Enum
from functools import cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import UnionType
from typing import TYPE_CHECKING, Protocol, cast, get_args, get_origin, get_type_hints

from xknxproject.util import parse_semantics_dpas, parse_semantics_functional_blocks

from xknxeditor.namespaces.intermediate.application_program_channel_t import (
    ApplicationProgramChannel,
    ComObjectParameterBlock,
)
from xknxeditor.namespaces.intermediate.module_def_static_t_com_objects_com_object import (
    ModuleDefStaticComObjectsComObject,
)
from xknxeditor.namespaces.intermediate.module_t_numeric_arg import ModuleNumericArg

if TYPE_CHECKING:
    from collections.abc import Callable

    from xknxeditor.namespaces.intermediate.application_program_t import (
        ApplicationProgram,
    )
    from xknxeditor.namespaces.intermediate.com_object_ref_t import ComObjectRef
    from xknxeditor.namespaces.intermediate.com_object_t import ComObject
    from xknxeditor.namespaces.intermediate.module_def_t import ModuleDef


class DigestSource(Protocol):
    """Content and language identity for a program's derived cache files."""

    @property
    def archive_hash(self) -> str: ...
    @property
    def language(self) -> str | None: ...
    @property
    def cache_dir(self) -> Path: ...
    @property
    def parser_version(self) -> str: ...


class DigestApplication(Protocol):
    """An application digest can be read from its cache or from its lazily loaded program."""

    @property
    def id(self) -> str: ...
    @property
    def version(self) -> str: ...
    @property
    def source(self) -> DigestSource | None: ...
    @property
    def program(self) -> ApplicationProgram: ...


# The flags in the order of ObjectDef.flags.
FLAG_NAMES = (
    "read",
    "write",
    "communication",
    "transmit",
    "update",
    "read_on_init",
)
# How many digests stay in memory: far more programs than a project uses.
_CACHE_SIZE = 256
# Bump with changes to the digest schema or to digest_program's extraction (the parser's own
# changes are covered by the parser version in the key).
_DIGEST_VERSION = 3
# Cap both the compressed file and the decoded JSON of a single derived entry.
_MAX_ENTRY_BYTES = 16 * 1024 * 1024
# The names in a field's type, and those of plain values.
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PLAIN_TYPES = frozenset(
    {"None", "str", "int", "bool", "float", "bytes", "Decimal", "object"}
)
_ELEMENT_FIELDS: dict[type, tuple[str, ...]] = {}


@dataclass(frozen=True, slots=True)
class ObjectDef:
    """A ``ComObject`` or ``ComObjectRef``: what it sets, None where it sets nothing."""

    name: str | None
    text: str | None
    function_text: str | None
    object_size: str | None
    # read, write, communication, transmit, update, read on init (see FLAG_NAMES)
    flags: tuple[bool | None, ...]
    # its DatapointType, space-separated, "" for none
    datapoint_types: str
    # ComObjectRef only: the ComObject it refers to, its text parameter and its semantics
    ref_id: str | None = None
    text_parameter_ref_id: str | None = None
    dpas: tuple[str, ...] | None = None
    # ComObject only: its number, and the module argument its number is based on
    number: int | None = None
    base_number: str | None = None


@dataclass(frozen=True, slots=True)
class ChannelDef:
    """An ``ApplicationProgramChannel``."""

    name: str
    text: str | None
    text_parameter_ref_id: str | None
    functional_blocks: tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class BlockDef:
    """A ``ParameterBlock``: it names the folders of the group object trees."""

    name: str | None
    text: str | None
    text_parameter_ref_id: str | None


@dataclass(frozen=True, slots=True)
class BusInterfaceDef:
    """A ``BusInterface`` of the program: where a tunnel or another interface of the device is."""

    id: str
    access_type: str
    address_index: int


@dataclass(frozen=True, slots=True)
class ArgumentDef:
    """A module argument: its name, and whether the program computes its value (from an
    allocator or a base value), which then has no literal value unless it is allocated
    (``allocator``: a module draws its value from an allocator; ``base_value``: it is an offset
    to a base value, the argument of the enclosing module ``base_value_ref`` names)."""

    name: str
    allocates: int | None
    computed: bool
    allocator: bool = False
    base_value: bool = False
    base_value_ref: str | None = None


@dataclass(frozen=True, slots=True)
class ApplicationDigest:
    """The parts of one application program, by their full ids."""

    application_id: str
    objects: dict[str, ObjectDef]
    refs: dict[str, ObjectDef]
    channels: dict[str, ChannelDef]
    arguments: dict[str, ArgumentDef]
    blocks: dict[str, BlockDef] = dataclasses.field(default_factory=dict[str, BlockDef])
    # each allocator's start, and how many module arguments draw from it
    allocators: dict[str, int] = dataclasses.field(default_factory=dict[str, int])
    allocator_modules: dict[str, int] = dataclasses.field(
        default_factory=dict[str, int]
    )
    # the program's bus interfaces, in document order
    bus_interfaces: tuple[BusInterfaceDef, ...] = ()


type _DigestKey = tuple[int, str, str, str, str, str]

_cache: dict[tuple[Path | None, _DigestKey], ApplicationDigest] = {}
_cache_lock = threading.Lock()


def _cache_entry(
    app: DigestApplication, language: str
) -> tuple[Path | None, _DigestKey]:
    source = app.source
    key = (
        _DIGEST_VERSION,
        # The digest is extracted from the parsed program: a parser fix makes it stale too.
        source.parser_version if source is not None else "",
        source.archive_hash if source is not None else "",
        app.id,
        app.version,
        language,
    )
    if source is None or source.language != language:
        return None, key
    filename = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    return source.cache_dir / "application_digests" / f"{filename}.json.gz", key


@cache
def _digest_fields(cls: type) -> dict[str, object]:
    return get_type_hints(cls)


def _decode(value: object, annotation: object) -> object:
    """Validate the digest's JSON types and restore its dataclasses and tuples."""
    if (
        isinstance(annotation, type)
        and isinstance(value, (str, bool, int))
        and type(value) is annotation
    ):
        return value
    origin = get_origin(annotation)
    if origin is UnionType:
        item_type, null_type = get_args(annotation)
        assert null_type is type(None)
        return None if value is None else _decode(value, item_type)
    if origin is tuple and isinstance(value, list):
        item_type, _ = get_args(annotation)
        return tuple(_decode(item, item_type) for item in cast(list[object], value))
    if isinstance(value, dict):
        mapping = cast(dict[str, object], value)
        if origin is dict:
            _, item_type = get_args(annotation)
            return {key: _decode(item, item_type) for key, item in mapping.items()}
        if isinstance(annotation, type) and dataclasses.is_dataclass(annotation):
            fields = _digest_fields(annotation)
            if mapping.keys() == fields.keys():
                construct = cast("Callable[..., object]", annotation)
                return construct(
                    **{
                        key: _decode(mapping[key], field_type)
                        for key, field_type in fields.items()
                    }
                )
    raise ValueError("invalid digest field")


# Windows refuses for a moment to open or replace a file another thread has open (a sharing
# violation, PermissionError); a read or a replace meeting one is tried again, so a cached digest
# reads and writes alike on every system.
_SHARING_TRIES = 50
_SHARING_PAUSE = 0.005


def _shared[T](step: Callable[[], T]) -> T:
    """``step()``, tried again while another thread's open file refuses it."""
    for _ in range(_SHARING_TRIES - 1):
        try:
            return step()
        except PermissionError:
            time.sleep(_SHARING_PAUSE)
    return step()


def _read_digest(path: Path, key: _DigestKey) -> ApplicationDigest | None:
    try:
        if path.stat().st_size > _MAX_ENTRY_BYTES:
            return None
        compressed = _shared(path.read_bytes)
        if len(compressed) > _MAX_ENTRY_BYTES:
            return None
        with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as file:
            raw = file.read(_MAX_ENTRY_BYTES + 1)
        if len(raw) > _MAX_ENTRY_BYTES:
            return None
        entry = json.loads(raw)
        if entry["key"] != list(key):
            return None
        digest = cast(ApplicationDigest, _decode(entry["digest"], ApplicationDigest))
        if digest.application_id == key[3] and all(
            len(definition.flags) == len(FLAG_NAMES)
            for definitions in (digest.objects, digest.refs)
            for definition in definitions.values()
        ):
            return digest
    except (
        OSError,
        EOFError,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
        zlib.error,
    ):
        pass
    return None


def _write_digest(path: Path, key: _DigestKey, digest: ApplicationDigest) -> None:
    temporary: Path | None = None
    try:
        raw = json.dumps(
            {"key": key, "digest": dataclasses.asdict(digest)}, separators=(",", ":")
        ).encode()
        if len(raw) > _MAX_ENTRY_BYTES:
            return
        compressed = gzip.compress(raw, compresslevel=1)
        if len(compressed) > _MAX_ENTRY_BYTES:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            file.write(compressed)
        _shared(lambda: temporary.replace(path))
    except (OSError, ValueError):
        pass
    finally:
        if temporary is not None:
            with contextlib.suppress(OSError):
                temporary.unlink(missing_ok=True)


def _identified(source: DigestSource | None) -> bool:
    return (
        source is not None
        and re.fullmatch(r"[a-f0-9]{64}", source.archive_hash) is not None
    )


def application_digest(app: DigestApplication, language: str) -> ApplicationDigest:
    """Read the digest from memory, disk, or the program on a full cache miss."""
    if not _identified(app.source):
        # Without the archive's content hash, two programs with the same ID and version can
        # differ: their digests are not kept.
        return digest_program(app.program)
    entry = _cache_entry(app, language)
    with _cache_lock:
        cached = _cache.get(entry)
    if cached is not None:
        return cached
    path, key = entry
    digest = _read_digest(path, key) if path is not None else None
    if digest is None:
        digest = digest_program(app.program)
        # A lazy loader can resolve to a newer catalog source than its snapshot.
        if not _identified(app.source):
            return digest
        entry = _cache_entry(app, language)
        path, key = entry
        if path is not None:
            _write_digest(path, key, digest)
    with _cache_lock:
        if len(_cache) >= _CACHE_SIZE:
            _cache.pop(next(iter(_cache)))
        _cache[entry] = digest
    return digest


def digest_program(program: ApplicationProgram) -> ApplicationDigest:
    """Read the digest of a parsed application program."""
    objects: dict[str, ObjectDef] = {}
    refs: dict[str, ObjectDef] = {}
    arguments: dict[str, tuple[str, int | None]] = {}
    allocators: dict[str, int] = {}
    found = _Dynamic()

    static = program.static
    if static.com_object_table is not None:
        for co in static.com_object_table.com_object:
            objects[co.id] = _object(co)
    if static.com_object_refs is not None:
        for ref in static.com_object_refs.com_object_ref:
            refs[ref.id] = _ref(ref)
    if static.allocators is not None:
        for allocator in static.allocators.allocator:
            allocators[allocator.id] = allocator.start
    _walk(program.dynamic, found)

    def module_def(md: ModuleDef) -> None:
        if md.arguments is not None:
            for arg in md.arguments.argument:
                arguments[arg.id] = (arg.name, arg.allocates)
        if md.static.com_objects is not None:
            for co in md.static.com_objects.com_object:
                objects[co.id] = _object(co)
        if md.static.com_object_refs is not None:
            for ref in md.static.com_object_refs.com_object_ref:
                refs[ref.id] = _ref(ref)
        if md.static.allocators is not None:
            for allocator in md.static.allocators.allocator:
                allocators[allocator.id] = allocator.start
        _walk(md.dynamic, found)
        if md.sub_module_defs is not None:
            for sub in md.sub_module_defs.module_def:
                module_def(sub)

    if program.module_defs is not None:
        for md in program.module_defs.module_def:
            module_def(md)
    return ApplicationDigest(
        application_id=program.id,
        objects=objects,
        refs=refs,
        channels=found.channels,
        arguments={
            arg_id: ArgumentDef(
                name=name,
                allocates=allocates,
                computed=arg_id in found.allocated or arg_id in found.based,
                allocator=arg_id in found.allocated,
                base_value=arg_id in found.based,
                base_value_ref=found.based.get(arg_id),
            )
            for arg_id, (name, allocates) in arguments.items()
        },
        blocks=found.blocks,
        allocators=allocators,
        allocator_modules=dict(found.allocator_modules),
        bus_interfaces=tuple(
            BusInterfaceDef(
                id=bus_interface.id,
                access_type=str(getattr(bus_interface.access_type, "value", "")),
                address_index=bus_interface.address_index,
            )
            for bus_interface in (
                static.bus_interfaces.bus_interface
                if static.bus_interfaces is not None
                else ()
            )
        ),
    )


def _value(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def _flag(value: object) -> bool | None:
    """An ``Enable_t`` value as xknxproject reads it: Enabled is True, anything else False."""
    if value is None:
        return None
    return _value(value) == "Enabled"


def _flags(item: ComObject | ComObjectRef) -> tuple[bool | None, ...]:
    return tuple(_flag(getattr(item, f"{name}_flag")) for name in FLAG_NAMES)


def _object(co: ComObject) -> ObjectDef:
    return ObjectDef(
        name=co.name,
        text=co.text,
        function_text=co.function_text,
        object_size=_value(co.object_size),
        flags=_flags(co),
        datapoint_types=" ".join(co.datapoint_type),
        number=co.number,
        base_number=(
            co.base_number
            if isinstance(co, ModuleDefStaticComObjectsComObject)
            else None
        ),
    )


def _ref(ref: ComObjectRef) -> ObjectDef:
    dpas = parse_semantics_dpas(ref.semantics)
    return ObjectDef(
        name=ref.name,
        text=ref.text,
        function_text=ref.function_text,
        object_size=_value(ref.object_size),
        flags=_flags(ref),
        datapoint_types=" ".join(ref.datapoint_type),
        ref_id=ref.ref_id,
        text_parameter_ref_id=ref.text_parameter_ref_id,
        dpas=tuple(dpas) if dpas is not None else None,
    )


def _element_fields(cls: type) -> tuple[str, ...]:
    """The fields of a schema class that can hold elements: not those of plain values (ids,
    names, numbers), which make up most of them."""
    names = _ELEMENT_FIELDS.get(cls)
    if names is None:
        names = tuple(
            f.name
            for f in dataclasses.fields(cls)
            if set(_TOKEN.findall(str(f.type))) - _PLAIN_TYPES - {"list"}
        )
        _ELEMENT_FIELDS[cls] = names
    return names


@dataclass(slots=True)
class _Dynamic:
    """What the dynamic sections of a program hold for the digest."""

    channels: dict[str, ChannelDef] = dataclasses.field(
        default_factory=dict[str, ChannelDef]
    )
    blocks: dict[str, BlockDef] = dataclasses.field(default_factory=dict[str, BlockDef])
    # the module arguments a module draws from an allocator, and those of a base value (with
    # the argument it names)
    allocated: set[str] = dataclasses.field(default_factory=set[str])
    based: dict[str, str] = dataclasses.field(default_factory=dict[str, str])
    # how many module arguments draw from each allocator
    allocator_modules: Counter[str] = dataclasses.field(default_factory=Counter[str])


def _walk(node: object, found: _Dynamic) -> None:
    """Collect the channels, parameter blocks and computed module arguments of a dynamic
    section."""
    if node is None:
        return
    stack: list[object] = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)  # pyright: ignore[reportUnknownArgumentType]
            continue
        cls = type(item)
        if not hasattr(cls, "__dataclass_fields__"):
            continue
        if isinstance(item, ApplicationProgramChannel):
            blocks = parse_semantics_functional_blocks(item.semantics)
            found.channels[item.id] = ChannelDef(
                name=item.name,
                text=item.text,
                text_parameter_ref_id=item.text_parameter_ref_id,
                functional_blocks=tuple(blocks) if blocks is not None else None,
            )
        elif isinstance(item, ComObjectParameterBlock):
            found.blocks[item.id] = BlockDef(
                name=item.name,
                text=item.text,
                text_parameter_ref_id=item.text_parameter_ref_id,
            )
        elif isinstance(item, ModuleNumericArg):
            if item.allocator_ref_id is not None:
                found.allocated.add(item.ref_id)
                found.allocator_modules[item.allocator_ref_id] += 1
            if item.base_value is not None:
                found.based[item.ref_id] = item.base_value
        for name in _element_fields(cls):
            value = getattr(item, name)
            if value is not None:
                stack.append(value)
