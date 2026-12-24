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

What decides about KNX Data Secure is kept apart in a :class:`SecurityDigest`: an edit asks it of
all programs of a project at once, and reading a whole digest takes about as long as loading the
program.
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
    from collections.abc import Callable, Sequence

    from xknxeditor.namespaces.intermediate.application_program_static_t_com_object_refs import (
        ApplicationProgramStaticComObjectRefs,
    )
    from xknxeditor.namespaces.intermediate.application_program_t import (
        ApplicationProgram,
    )
    from xknxeditor.namespaces.intermediate.com_object_ref_t import ComObjectRef
    from xknxeditor.namespaces.intermediate.com_object_t import ComObject
    from xknxeditor.namespaces.intermediate.module_def_static_t_com_object_refs import (
        ModuleDefStaticComObjectRefs,
    )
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
# The same for the security digest and its extraction.
_SECURITY_VERSION = "security-1"
# In SecurityDigest.refs, above the bits of the flags.
_REQUIRES_SECURITY = 1 << len(FLAG_NAMES)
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


@dataclass(frozen=True, slots=True)
class SecurityDigest:
    """What the group objects of one application program are to KNX Data Secure: whether they
    can send and whether they have to be secured."""

    application_id: str
    # ComObjectRef id -> a bit for each flag it has set (in the order of FLAG_NAMES), and
    # _REQUIRES_SECURITY; what the ref does not set is that of its ComObject
    refs: dict[str, int]

    def flags(self, ref_id: str) -> dict[str, bool]:
        """The flags of a group object by their FLAG_NAMES; empty for one the application does
        not have."""
        found = self.refs.get(ref_id)
        if found is None:
            # An object of a module has the module instance in its id when it was made in the
            # editor.
            found = self.refs.get(re.sub(r"_M-[^_]+_MI-[^_]+", "", ref_id))
        if found is None:
            return {}
        return {name: bool(found >> bit & 1) for bit, name in enumerate(FLAG_NAMES)}

    def requires_security(self, ref_id: str) -> bool:
        """Whether a group object must be secured (its ``SecurityRequired``, 3/5/1). ``ref_id``
        is matched directly and, for a module instance, by its trailing ``O-…_R-…`` segment; an
        unknown object need not be."""
        found = self.refs.get(ref_id)
        if found is None:
            match = re.search(r"(O-[^_]+_R-[^_]+)$", ref_id)
            if match is not None:
                found = next(
                    (v for i, v in self.refs.items() if i.endswith(match.group(1))),
                    None,
                )
        return found is not None and bool(found & _REQUIRES_SECURITY)


type _DigestKey = tuple[int | str, str, str, str, str, str]
type _Entry = tuple[Path | None, _DigestKey]

_cache: dict[_Entry, ApplicationDigest] = {}
_security_cache: dict[_Entry, SecurityDigest] = {}
_cache_lock = threading.Lock()


def _cache_entry(
    app: DigestApplication, language: str, version: int | str | None = None
) -> _Entry:
    source = app.source
    key = (
        _DIGEST_VERSION if version is None else version,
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
    digest = _read_entry(path, key, ApplicationDigest)
    if digest is not None and all(
        len(definition.flags) == len(FLAG_NAMES)
        for definitions in (digest.objects, digest.refs)
        for definition in definitions.values()
    ):
        return digest
    return None


def _read_entry[D: (ApplicationDigest, SecurityDigest)](
    path: Path, key: _DigestKey, kind: type[D]
) -> D | None:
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
        digest = cast(D, _decode(entry["digest"], kind))
        if digest.application_id == key[3]:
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


def _write_digest(
    path: Path, key: _DigestKey, digest: ApplicationDigest | SecurityDigest
) -> None:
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
    return _cached(app, language, _DIGEST_VERSION, _cache, _read_digest, digest_program)


def security_digest(app: DigestApplication) -> SecurityDigest:
    """Read the security digest from memory, disk, or the program on a full cache miss."""

    def read(path: Path, key: _DigestKey) -> SecurityDigest | None:
        return _read_entry(path, key, SecurityDigest)

    # It has no texts, but the key names the language the program is read in, like that of the
    # application digest.
    language = (app.source.language or "") if app.source is not None else ""
    return _cached(
        app, language, _SECURITY_VERSION, _security_cache, read, digest_security
    )


def _cached[D: (ApplicationDigest, SecurityDigest)](
    app: DigestApplication,
    language: str,
    version: int | str,
    cache: dict[_Entry, D],
    read: Callable[[Path, _DigestKey], D | None],
    extract: Callable[[ApplicationProgram], D],
) -> D:
    if not _identified(app.source):
        # Without the archive's content hash, two programs with the same ID and version can
        # differ: their digests are not kept.
        return extract(app.program)
    entry = _cache_entry(app, language, version)
    with _cache_lock:
        cached = cache.get(entry)
    if cached is not None:
        return cached
    path, key = entry
    digest = read(path, key) if path is not None else None
    if digest is None:
        digest = extract(app.program)
        # A lazy loader can resolve to a newer catalog source than its snapshot.
        if not _identified(app.source):
            return digest
        entry = _cache_entry(app, language, version)
        path, key = entry
        if path is not None:
            _write_digest(path, key, digest)
    with _cache_lock:
        if len(cache) >= _CACHE_SIZE:
            cache.pop(next(iter(cache)))
        cache[entry] = digest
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
        bus_interfaces=program_bus_interfaces(program),
    )


def program_bus_interfaces(program: ApplicationProgram) -> tuple[BusInterfaceDef, ...]:
    """The bus interfaces of a parsed application program, in order."""
    declared = program.static.bus_interfaces
    return tuple(
        BusInterfaceDef(
            id=bus_interface.id,
            access_type=str(getattr(bus_interface.access_type, "value", "")),
            address_index=bus_interface.address_index,
        )
        for bus_interface in (declared.bus_interface if declared is not None else ())
    )


def digest_security(program: ApplicationProgram) -> SecurityDigest:
    """Read the security digest of a parsed application program."""
    objects: dict[str, ComObject] = {}
    refs: dict[str, ComObjectRef] = {}

    def add(
        com_objects: Sequence[ComObject],
        com_object_refs: ApplicationProgramStaticComObjectRefs
        | ModuleDefStaticComObjectRefs
        | None,
    ) -> None:
        objects.update((co.id, co) for co in com_objects)
        if com_object_refs is not None:
            refs.update((ref.id, ref) for ref in com_object_refs.com_object_ref)

    def add_modules(module_defs: Sequence[ModuleDef]) -> None:
        for md in module_defs:
            objects_of = md.static.com_objects
            add(objects_of.com_object if objects_of else (), md.static.com_object_refs)
            add_modules(md.sub_module_defs.module_def if md.sub_module_defs else ())

    static = program.static
    table = static.com_object_table
    add(table.com_object if table else (), static.com_object_refs)
    add_modules(program.module_defs.module_def if program.module_defs else ())

    def bits(ref: ComObjectRef) -> int:
        base = objects.get(ref.ref_id)
        of_base = _flags(base) if base is not None else (None,) * len(FLAG_NAMES)
        found = 0
        for bit, (own, inherited) in enumerate(zip(_flags(ref), of_base, strict=True)):
            if inherited if own is None else own:
                found |= 1 << bit
        required = ref.security_required
        if required is None and base is not None:
            required = base.security_required
        if required is not None and required.value != "None":
            found |= _REQUIRES_SECURITY
        return found

    return SecurityDigest(program.id, {i: bits(ref) for i, ref in refs.items()})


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
