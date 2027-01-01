"""Content-addressed on-disk cache for the expensive application-XML parse (:func:`to_ir`).

``to_ir(xml_bytes, version)`` is a pure function of the raw application XML, so the cache key is the
SHA-256 of those bytes (plus the schema version). That makes the cache self-invalidating: a changed
or re-imported ``.knxprod`` has different bytes -> a different key -> a fresh parse; the same app
reused across projects hits the same entry. A ``CACHE_VERSION`` prefix and a defensive load guard
mean a Python/xsdata upgrade (or a corrupt file) simply misses and re-parses, never returns a wrong
result. Language translations are applied by the caller after parsing (cheap), so one cached IR
serves every language.

The cache is private to the user the editor runs as, whatever the umask is: what others can write
is not read but parsed again (see :func:`_is_private`). A folder others can write is replaced by an
empty one, and one that can not be made private is not used.

An entry also keeps the evaluation trees of its application programs (see
:class:`~xknxeditor.prod.parser_v2.dynamic.DynamicTreeBuilder`): building one takes about twice as
long as loading the program, and loading it with the program half as long again. A tree is the same
in every language (it reads the texts when it evaluates). It is kept with the identity of the code
that built it (see :func:`set_tree_code`), and built and stored again by other code.
"""

from __future__ import annotations

import contextlib
import copyreg
import hashlib
import logging
import multiprocessing
import os
import pickle
import shutil
import stat
import sys
import tempfile
import threading
import zlib
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from concurrent.futures import (
    FIRST_COMPLETED,
    BrokenExecutor,
    Future,
    ProcessPoolExecutor,
    wait,
)
from dataclasses import dataclass, field
from enum import Enum
from operator import attrgetter
from pathlib import Path
from types import MemberDescriptorType
from typing import IO, TYPE_CHECKING, Any, cast

import psutil

from xknxeditor.namespaces import (
    current_parse_progress,
    detect_version,
    parse_progress,
)

from .data import to_ir
from .errors import ImportCancelled, check_cancelled
from .gc_pause import gc_paused
from .resources import available_memory, usable_cpu_count

if TYPE_CHECKING:
    from multiprocessing.sharedctypes import Synchronized

    from xknxeditor.namespaces.intermediate.knx import Knx

    from .application import ApplicationHeader
    from .parser_v2.dynamic import DynamicTreeBuilder
    from .translate import KeptTranslations

logger = logging.getLogger(__name__)

# An application XML for :func:`fill_cache`: its size in bytes and a function that reads it.
type XmlSource = tuple[int, Callable[[], bytes]]

# How often a wait for a worker looks whether the import was cancelled, in seconds.
_CANCEL_POLL = 0.2
# How long to wait for a worker that is ended, in seconds.
_STOP_TIMEOUT = 5.0

# Bump when the IR shape, the conversion into it or pickle compatibility changes, to abandon old
# cache entries (2: a v10/v11 colour text is a TypeColor; 3: an object size "Variable" is
# "LegacyVarData"; 4: compact pickles and equal texts shared; 5: flat tree indexes;
# 6: slotted evaluation nodes and tuple branches; 7: the sub type of a master data procedure is an
# enum of the IR, so reading the master data no longer imports the model of its schema version;
# 8: a text with a colour pattern is a TypeColor in every schema version, not only in v10/v11;
# 9: an empty data type of a ComObjectRef is kept apart from a missing one).
CACHE_VERSION = "9"
# The cache folders whose entries of other cache versions this process removed.
_SWEPT: set[Path] = set()
# The cache folders this process has logged as not usable (see _private_folder).
_UNUSABLE: set[Path] = set()
# Held while a cache folder is made or replaced: several threads parse.
_FOLDER_LOCK = threading.Lock()
# Write access of the group and of everybody.
_WRITE_OF_OTHERS = 0o022
# The memory of a parsed program and its tree per octet of its cache entry, as a load leaves it.
# Measured in a new process with programs of 0.6 to 101 MB XML, with and without modules: 4.1 to
# 4.8 for the first one, 3.4 to 4.2 for each of several together. Encoding a device's memory
# adds up to 0.4.
_MEMORY_PER_ENTRY_OCTET = 5
# The same per octet of its XML, for a program without an entry, or one whose tree is not kept
# there: 1.6 to 4.2, by how much of the XML are translations, which are not kept, and how often
# its texts repeat.
_MEMORY_PER_XML_OCTET = 5
# The identity of the code that builds the evaluation trees (see set_tree_code); None: no trees
# are kept.
_tree_code: list[str | None] = [None]

# The evaluation trees of an entry's programs by program id.
type Trees = dict[str, DynamicTreeBuilder]
# The translations of an entry's programs, taken out of the IR.
type Translations = Sequence[KeptTranslations]


def set_tree_code(code: str | None) -> None:
    """Keep the evaluation trees of the programs in the cache, as built by the code ``code``
    identifies (it changes with every change of that code, e.g. the hash of its sources); a tree
    another code built is built again. None keeps no trees (the default)."""
    _tree_code[0] = code


def tree_code() -> str | None:
    """The identity of the code whose evaluation trees the cache keeps (see set_tree_code)."""
    return _tree_code[0]


# Compact pickles. By default pickle writes an object of a class with slots as its class and a
# state dict of its slots, an object with a ``__dict__`` as its class and a copy of that dict; the
# unpickler keeps every such state container until the end of the load (the pickler memoizes
# them), and freeing them all at once leaves the heap fragmented: a loaded entry took about twice
# its live size. The same goes for the arguments of a call, one tuple per object.
#
# :class:`_CompactPickler` therefore writes the objects of this package's classes empty where they
# occur, and their attribute values afterwards, as the items of a :class:`_Rows` per class: the
# unpickler hands those over in batches and forgets them. An object that is hashed by its value,
# or has a ``__dict__``, is written whole instead, as a call of :func:`_restore` with a
# :class:`_Layout` (written once per entry) and the values. :func:`_read_entry` reads both.

# The packages whose classes _CompactPickler writes compactly (see _compact_class).
_PACKAGES = ("xknxeditor.",)
# The slot names of a class by class (see _slot_names).
_slots: dict[type[Any], tuple[str, ...]] = {}


def _slot_names(cls: type[Any]) -> tuple[str, ...]:
    """The names of the slots of ``cls`` and its bases, private ones as Python mangles them,
    those of the bases first."""
    names = _slots.get(cls)
    if names is None:
        found: list[str] = []
        for base in reversed(cls.__mro__):
            declared: str | Sequence[str] = base.__dict__.get("__slots__", ())
            for name in (declared,) if isinstance(declared, str) else declared:
                if name in ("__dict__", "__weakref__"):
                    continue
                if name.startswith("__") and not name.endswith("__"):
                    name = f"_{base.__name__.lstrip('_')}{name}"
                found.append(name)
        names = _slots[cls] = tuple(dict.fromkeys(found))
    return names


def _maker(
    cls: type[Any], slots: tuple[str, ...], names: tuple[str, ...]
) -> Callable[..., object]:
    """A function that makes an object of ``cls`` from the values of the attributes ``names``,
    without calling ``__init__``, as pickle does. A large application has hundreds of thousands
    of objects of a few classes: a function written for the class, that sets each slot through
    its descriptor, takes half as long as a loop over the names."""
    space: dict[str, Any] = {"cls": cls, "new": object.__new__}
    lines: list[str] = []
    for i, name in enumerate(names):
        slot = getattr(cls, name, None) if name in slots else None
        if isinstance(slot, MemberDescriptorType):
            space[f"set{i}"] = slot.__set__
            lines.append(f" set{i}(obj, v{i})")
        else:
            space["setattr_"] = object.__setattr__
            space[f"name{i}"] = name
            lines.append(f" setattr_(obj, name{i}, v{i})")
    # Only numbered names and no text from the pickle: the attribute names are values in it.
    values = ", ".join(f"v{i}" for i in range(len(names)))
    code = [f"def make({values}):", " obj = new(cls)", *lines, " return obj"]
    exec("\n".join(code), space)
    # Taken out of its own globals: a reference cycle otherwise, and an application's load is
    # left out of the collections (see gc_pause).
    return space.pop("make")


class _Layout:
    """The attributes a compact pickle writes for an object of ``cls``, in this order: its slots
    that have a value, then the keys of its ``__dict__``, if it has one; and all the slots
    ``cls`` had (see _slot_names), to know when it has changed."""

    __slots__ = ("cls", "make", "names", "slots")

    def __init__(
        self, cls: type[Any], slots: tuple[str, ...], names: tuple[str, ...]
    ) -> None:
        self.cls = cls
        self.slots = slots
        self.names = names
        # Set when an object is read (see _layout), writing needs none.
        self.make: Callable[..., object] | None = None

    def __reduce__(self) -> tuple[Callable[..., _Layout], tuple[Any, ...]]:
        return (_layout, (self.cls, self.slots, self.names))


def _changed(cls: type[Any]) -> pickle.UnpicklingError:
    return pickle.UnpicklingError(
        f"{cls.__qualname__} has changed since it was pickled"
    )


def _layout(cls: type[Any], slots: tuple[str, ...], names: tuple[str, ...]) -> _Layout:
    """The layout a compact pickle was written with, when ``cls`` still has the same slots
    (else the pickle is not read: a slot added since would be left without a value)."""
    if slots != _slot_names(cls):
        raise _changed(cls)
    layout = _Layout(cls, slots, names)
    layout.make = _maker(cls, slots, names)
    return layout


def _restore(layout: _Layout, *values: object) -> object:
    """An object written by :class:`_CompactPickler`: one of ``layout.cls`` with the attributes
    of ``layout`` set to ``values`` (see _maker)."""
    assert layout.make is not None
    return layout.make(*values)


def _filler(
    cls: type[Any], names: tuple[str, ...]
) -> Callable[[Iterable[Sequence[Any]]], None]:
    """A function that sets the slots ``names`` of objects of ``cls`` from rows of an object and
    its values. An assignment in a loop written for the class takes a fraction of a call per
    object (a large application has over a million objects). ``names`` are slots of the class."""
    fill = _fillers.get((cls, names))
    if fill is None:
        space: dict[str, Any] = {}
        values = "".join(f" v{i}," for i in range(len(names)))
        body = [f"  obj.{name} = v{i}" for i, name in enumerate(names)] or ["  pass"]
        exec(
            "\n".join(["def fill(rows):", f" for obj,{values} in rows:", *body]), space
        )
        # Taken out of its own globals: a reference cycle otherwise.
        fill = _fillers[cls, names] = space.pop("fill")
    return fill


_fillers: dict[
    tuple[type[Any], tuple[str, ...]], Callable[[Iterable[Sequence[Any]]], None]
] = {}


class _Rows:
    """While an entry is read: sets the slots of objects of one class made empty before. The
    unpickler extends it by the objects, each followed by its values, in batches that end
    anywhere."""

    __slots__ = ("_fill", "_rest", "_width")

    def __init__(self, cls: type[Any], names: tuple[str, ...]) -> None:
        self._fill = _filler(cls, names)
        self._width = 1 + len(names)
        self._rest: list[Any] = []

    def extend(self, items: list[Any]) -> None:
        if self._rest:
            items = self._rest + items
        width = self._width
        end = len(items) - len(items) % width
        self._rest = items[end:]
        self._fill(zip(*(items[i:end:width] for i in range(width)), strict=True))


def _rows(cls: type[Any], slots: tuple[str, ...], names: tuple[str, ...]) -> _Rows:
    """The rows of ``cls`` in an entry, when it still has the slots it was written with (see
    _layout)."""
    if slots != _slot_names(cls) or not set(names) <= set(slots):
        raise _changed(cls)
    return _Rows(cls, names)


class _Waiting:
    """While an entry is written: objects of one class written empty, whose values follow."""

    __slots__ = ("get", "layout", "objects")

    def __init__(
        self, cls: type[Any], slots: tuple[str, ...], names: tuple[str, ...]
    ) -> None:
        self.layout = (cls, slots, names)
        self.get = _getter(names)
        self.objects: list[object] = []

    def items(self) -> Iterator[object]:
        for obj in self.objects:
            yield obj
            yield from self.get(obj)


type _Getter = Callable[[object], tuple[object, ...]]


def _getter(names: tuple[str, ...]) -> _Getter:
    """A function giving the values of the attributes ``names`` of an object, in this order (an
    AttributeError when one has none)."""
    if len(names) > 1:
        return attrgetter(*names)
    if names:
        get = attrgetter(names[0])
        return lambda obj: (get(obj),)
    return lambda _obj: ()


# Per class, its slots and their getter when its objects are written compactly, else None (see
# _compact_class).
_compact: dict[type[Any], tuple[tuple[str, ...], _Getter] | None] = {}


def _compact_class(cls: type[Any]) -> tuple[tuple[str, ...], _Getter] | None:
    """The slots of ``cls`` and their getter when :class:`_CompactPickler` writes its objects,
    else None: a class of this package that pickles as any object does (no reduction or state
    of its own, no arguments for ``__new__``, not an enum)."""
    try:
        return _compact[cls]
    except KeyError:
        pass
    default = (
        cls.__module__.startswith(_PACKAGES)
        and cls.__new__ is object.__new__
        and not issubclass(cls, Enum)
        and cls not in copyreg.dispatch_table
        and cls.__reduce_ex__ is object.__reduce_ex__  # pyright: ignore[reportUnknownMemberType]
        and cls.__reduce__ is object.__reduce__
        and cls.__getstate__ is object.__getstate__  # pyright: ignore[reportUnknownMemberType]
        and not any(
            hasattr(cls, name)
            for name in ("__setstate__", "__getnewargs__", "__getnewargs_ex__")
        )
    )
    slots = _slot_names(cls)
    found = _compact[cls] = (slots, _getter(slots)) if default else None
    return found


def _filled_later(cls: type[Any]) -> bool:
    """Whether objects of ``cls`` (see _compact_class) can be made empty and get their values
    later: they have slots only, set as any slot is, and nobody needs the values to hash one
    meanwhile (as the key of a dict or in a set)."""
    return (
        not cls.__dictoffset__
        and cls.__setattr__ is object.__setattr__
        and cls.__hash__ in (None, object.__hash__)
        and all(
            isinstance(getattr(cls, name, None), MemberDescriptorType)
            for name in _slot_names(cls)
        )
    )


# Makes an empty object of a class: pickle has an operation of its own for it.
_new_object = cast(
    "Callable[..., object]",
    copyreg.__newobj__,  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
)
# What an entry of :class:`_CompactPickler` starts with, before the checksum of what follows.
# Others are one pickle of the whole entry.
_MAGIC = b"XKNX rows\n"
_CHECKSUM_SIZE = 4


def _is_private(status: os.stat_result) -> bool:
    """Whether a cache folder or entry is of the user the editor runs as and only they can write
    it. Windows keeps this in access lists instead, and those the cache folder inherits from the
    user's AppData folder are for that user already."""
    if sys.platform == "win32":
        return True
    return status.st_uid == os.geteuid() and not status.st_mode & _WRITE_OF_OTHERS


def _private_folder(folder: Path) -> bool:
    """Make the cache folder if it is missing, and open it to the user only. False when it can not
    be used, which is logged once."""
    try:
        with _FOLDER_LOCK:
            usable = _make_private(folder)
        reason = "it has to belong to the user the editor runs as, and only they may write it"
    except OSError as exc:  # a cache failure must never break parsing
        usable = False
        reason = str(exc)
    if not usable and folder not in _UNUSABLE:
        _UNUSABLE.add(folder)
        logger.warning(
            "The product data cache %s is not used: %s. Products open more slowly without it.",
            folder,
            reason,
        )
    return usable


def _make_private(folder: Path) -> bool:
    """The work of :func:`_private_folder`: whether the folder can be used."""
    if sys.platform == "win32":
        # Without a mode: Python turns 0o700 into an access list of its own, and a folder made by
        # an editor started as administrator would be closed to the user afterwards.
        folder.mkdir(parents=True, exist_ok=True)
        return True
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    status = folder.stat()
    if status.st_uid != os.geteuid():
        return False
    if status.st_mode & _WRITE_OF_OTHERS:
        if (
            folder in _UNUSABLE
        ):  # a new one did not help, as on a drive without permissions
            return False
        _replace_folder(folder.resolve())
    elif stat.S_IMODE(status.st_mode) != 0o700:
        with contextlib.suppress(OSError):  # only the user writes it, so it can be used
            folder.chmod(0o700)
    return _is_private(folder.stat())


def _replace_folder(folder: Path) -> None:
    """Put an empty folder for the user only in the place of ``folder``, in one step for others
    that use it, and delete the former one."""
    aside = Path(tempfile.mkdtemp(prefix=f"{folder.name}-", dir=folder.parent))
    try:
        folder.rename(aside / folder.name)
        folder.mkdir(mode=0o700)
    finally:
        shutil.rmtree(aside, ignore_errors=True)


def _open_private(path: str, flags: int) -> int:
    """An opener for files only the user can read and write, whatever the umask is."""
    return os.open(path, flags, 0o600)


def _checksum(file: IO[bytes]) -> bytes:
    """The checksum of ``file`` from its position to its end."""
    value = 0
    while chunk := file.read(1 << 20):
        value = zlib.crc32(chunk, value)
    return value.to_bytes(_CHECKSUM_SIZE)


def _dump_entry(entry: object, file: IO[bytes]) -> None:
    """Write ``entry`` for :func:`_read_entry` into the empty ``file``."""
    file.write(_MAGIC + bytes(_CHECKSUM_SIZE))
    start = file.tell()
    _CompactPickler(file).write(entry)
    file.seek(start)
    checksum = _checksum(file)
    file.seek(len(_MAGIC))
    file.write(checksum)


def _read_entry(file: IO[bytes]) -> Any:
    """What :func:`_write_entry` wrote. A damaged file is refused before anything is made of it:
    it could give another application, or even change the classes of this process."""
    if file.read(len(_MAGIC)) != _MAGIC:
        file.seek(0)
        return pickle.load(file)
    checksum = file.read(_CHECKSUM_SIZE)
    start = file.tell()
    if _checksum(file) != checksum:
        raise pickle.UnpicklingError("damaged")
    file.seek(start)
    unpickler = pickle.Unpickler(file)
    entry = unpickler.load()
    while unpickler.load() is not None:  # the rows, None ends them
        pass
    return entry


class _CompactPickler(pickle.Pickler):
    """Writes the objects of this package's classes (see _compact_class) compactly (see _Rows
    and _restore), everything else as pickle does."""

    def __init__(self, file: IO[bytes]) -> None:
        super().__init__(file, protocol=pickle.HIGHEST_PROTOCOL)
        # How an empty object of a class is made, None for a class whose objects are written
        # whole; and the objects written empty whose values are not written yet.
        self._empty: dict[type[Any], tuple[Any, ...] | None] = {}
        self._waiting: dict[tuple[type[Any], tuple[str, ...]], _Waiting] = {}
        # The layouts written, by class and attribute names.
        self._layouts: dict[tuple[type[Any], tuple[str, ...]], _Layout] = {}
        # The ids of the objects asked for. The pickler keeps those it has written alive.
        self._begun: set[int] = set()

    def write(self, entry: object) -> None:
        """Write ``entry`` as several pickles with a common memo. The values of the objects
        written empty can hold further objects, which come after them."""
        self.dump(entry)
        while self._waiting:
            waiting, self._waiting = self._waiting, {}
            for rows in waiting.values():
                self.dump(rows)
        self.dump(None)

    def reducer_override(self, obj: object) -> Any:
        cls = type(obj)
        if cls is _Waiting:
            rows = cast("_Waiting", obj)
            return (_rows, rows.layout, None, rows.items())
        compact = _compact_class(cls)
        if compact is None:
            return NotImplemented
        # An object is asked for once, unless its own values lead back to it. Going on until the
        # interpreter stops it can use up the stack before, which ends the process.
        if id(obj) in self._begun:
            raise RecursionError("reference cycle")
        self._begun.add(id(obj))
        slots, get = compact
        names = slots
        try:
            values = get(obj)
        except AttributeError:  # a slot without a value: left out
            names = tuple(name for name in slots if hasattr(obj, name))
            values = tuple(getattr(obj, name) for name in names)
        try:
            empty = self._empty[cls]
        except KeyError:
            empty = (_new_object, (cls,)) if _filled_later(cls) else None
            self._empty[cls] = empty
        if empty is not None:
            waiting = self._waiting.get((cls, names))
            if waiting is None:
                waiting = self._waiting[cls, names] = _Waiting(cls, slots, names)
            waiting.objects.append(obj)
            return empty
        if cls.__dictoffset__:
            attributes: dict[str, object] = vars(obj)
            if attributes:
                names = (*names, *attributes)
                values = (*values, *attributes.values())
        layout = self._layouts.get((cls, names))
        if layout is None:
            layout = self._layouts[cls, names] = _Layout(cls, slots, names)
        return (_restore, (layout, *values))


def _write_entry(path: Path, entry: object) -> None:
    """Write ``entry`` compactly into the cache entry ``path``: aside and renamed, so a reader
    never sees a partly written entry, and to the file as it goes, so the pickled bytes are
    never in memory beside the parse."""
    partial = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with open(partial, "w+b", opener=_open_private) as file:
            try:
                _dump_entry(entry, file)
            except RecursionError:
                # A reference cycle through objects written whole: each is made from its values,
                # so one in a cycle would need itself first (the IR and the trees have none).
                # Written as pickle does, which makes an object before its values.
                file.seek(0)
                file.truncate()
                pickle.dump(entry, file, protocol=pickle.HIGHEST_PROTOCOL)
        partial.replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            partial.unlink()
        raise


@dataclass(frozen=True, slots=True)
class CacheReference:
    """The cache entry found by hashing an application XML, without holding the XML or IR."""

    path: Path
    version: str
    size: int

    @property
    def memory(self) -> int:
        """The memory its programs take once loaded, estimated (see _memory)."""
        return _memory(self.path, self.size)

    def remember(self, source: str) -> None:
        """Register this entry for a known source without reopening the source XML."""
        digest = self.path.stem.rsplit("_", 1)[1]
        cache_dir = self.path.parent
        if not _private_folder(cache_dir):
            return
        try:
            path = _source_path(source, cache_dir)
            partial = path.with_name(f"{path.name}.{os.getpid()}.tmp")
            partial.write_text(f"{self.version} {digest} {self.size}", encoding="ascii")
            partial.replace(path)
        except OSError as exc:  # a cache write failure must never break parsing
            logger.debug("could not note parse cache source %s: %s", source, exc)

    def load(
        self, *, before_load: Callable[[int], None] | None = None
    ) -> CacheHit | None:
        """Read the entry, falling back to the original XML when it is missing or unreadable."""
        try:
            file = self.path.open("rb")
        except OSError:
            return None
        with file:
            try:
                private = _is_private(os.fstat(file.fileno())) and _is_private(
                    self.path.parent.stat()
                )
            except OSError:
                return None
            if not private:
                logger.debug("parse cache miss (%s is not private)", self.path.name)
                return None
            if before_load is not None:
                before_load(self.memory)
            try:
                entry = _entry(_read_entry(file))
            except Exception as exc:
                logger.debug(
                    "parse cache miss (unreadable %s): %s", self.path.name, exc
                )
                return None
        return (
            CacheHit(entry[0], self.version, self.size, entry[1], self.path, entry[2])
            if entry is not None
            else None
        )


class CacheHit:
    """A parse from the cache: the IR, its schema version, the size of its XML, the evaluation
    trees kept with it by the current code (None: none), the entry (to store trees in, see
    store_trees), and the translations kept with the trees, which the IR does not hold then."""

    __slots__ = ("knx", "path", "size", "translations", "trees", "version")

    def __init__(
        self,
        knx: Knx,
        version: str,
        size: int,
        trees: Trees | None,
        path: Path | None,
        translations: Translations = (),
    ) -> None:
        self.knx = knx
        self.translations = translations
        self.version = version
        self.size = size
        self.trees = trees
        self.path = path

    @property
    def memory(self) -> int:
        """The memory its programs take, estimated (see _memory)."""
        return _memory(self.path, self.size)


def estimated_memory(xml_size: int) -> int:
    """The memory an application takes, estimated from the size of its XML, when it has no cache
    entry yet."""
    return xml_size * _MEMORY_PER_XML_OCTET


def _memory(entry: Path | None, xml_size: int) -> int:
    """The memory the programs of a cache entry take, estimated from its size, which goes with
    the number of their objects and the length of their texts; from the size of the XML when
    there is no entry, or entries are kept without the trees."""
    if entry is not None and _tree_code[0] is not None:
        with contextlib.suppress(OSError):
            return entry.stat().st_size * _MEMORY_PER_ENTRY_OCTET
    return estimated_memory(xml_size)


def _entry(loaded: Any) -> tuple[Knx, Trees | None, Translations] | None:
    """The IR, the trees of the current code and the translations in a loaded entry: an IR alone
    (as stored by a process that keeps no trees, or without application programs), ``(IR, code,
    trees)`` or ``(IR, code, trees, translations)``."""
    from xknxeditor.namespaces.intermediate.knx import Knx

    if isinstance(loaded, Knx):
        return loaded, None, ()
    if (
        isinstance(loaded, tuple)
        and len(loaded) in (3, 4)  # pyright: ignore[reportUnknownArgumentType]
        and isinstance(loaded[0], Knx)
    ):
        knx, code, trees, *kept = cast("tuple[Knx, object, Any, Any]", loaded)
        current = _tree_code[0]
        same = current is not None and code == current
        return knx, trees if same else None, kept[0] if kept else ()
    return None


def _entry_with_trees(
    knx: Knx, code: str, trees: Trees, translations: Translations
) -> object:
    return (knx, code, trees, translations) if translations else (knx, code, trees)


def store_trees(hit: CacheHit, trees: Trees) -> None:
    """Keep ``trees`` (built by the current code from the programs of ``hit``, not translated)
    in its cache entry, and take the translations out of the IR if it still holds them."""
    from .translate import take_translations

    code = _tree_code[0]
    if code is None or hit.path is None:
        return
    hit.translations = hit.translations or take_translations(hit.knx)
    try:
        _write_entry(
            hit.path, _entry_with_trees(hit.knx, code, trees, hit.translations)
        )
    except OSError as exc:  # a cache write failure must never break loading
        logger.debug("could not store the trees in %s: %s", hit.path.name, exc)


# Parsing in worker processes pays off from about this much application XML besides the largest
# application, which takes its own time either way. A worker needs about 0.5 s to start and 0.7 s
# for its first parse, a parse about 0.15 s per MB; below this, the applications (e.g. of a project
# with applications of up to a few MB each) are parsed faster in one process.
PARALLEL_MIN_BYTES = 15_000_000
# Application XML per worker: more workers than that only add their start-up time.
BYTES_PER_WORKER = 8_000_000
# How far an application's parse has got after reading its XML, and after converting it (the
# rest is building its trees and storing it in the cache): measured on large applications without
# trees, where healing the XML takes 10 %, reading it 32 %, converting it 24 % and storing the
# result 35 % of the time.
READ_SHARE = 0.4
CONVERTED_SHARE = 0.65
# An application this large is parsed in a worker process even alone: there it has a core and
# the interpreter to itself, while in this process the user interface takes turns with it.
LONE_WORKER_MIN_BYTES = 20_000_000
# Memory one worker may need for a large application: the XML, its parse and the pickled copy.
_WORKER_MEMORY = 1 << 30


def _cache_path(xml_bytes: bytes, version: str, cache_dir: Path) -> Path:
    digest = hashlib.sha256(xml_bytes).hexdigest()
    return cache_dir / f"ir_{CACHE_VERSION}_{version}_{digest}.pkl"


def _source_path(source: str, cache_dir: Path) -> Path:
    digest = hashlib.sha256(source.encode()).hexdigest()
    return cache_dir / f"src_{CACHE_VERSION}_{digest}.txt"


def cached_for_source(
    source: str,
    cache_dir: Path,
    *,
    before_load: Callable[[int], None] | None = None,
) -> CacheHit | None:
    """The parse of the XML of ``source`` (see CacheReference.remember) without reading the XML; None
    when the cache has no entry for it (the XML is read and parsed then). If given,
    ``before_load`` gets the estimated memory (see CacheReference.memory) before unpickling."""
    alias = _source_path(source, cache_dir)
    try:
        version, digest, size_text = alias.read_text(encoding="ascii").split()
        size = int(size_text)
        path = cache_dir / f"ir_{CACHE_VERSION}_{version}_{digest}.pkl"
    except (OSError, ValueError):
        return None
    hit = CacheReference(path, version, size).load(before_load=before_load)
    if hit is None:
        try:
            path.stat()
        except FileNotFoundError:
            # Keep valid legacy aliases and discard a dangling alias when it is used.
            try:
                alias.unlink(missing_ok=True)
            except OSError as exc:
                logger.debug(
                    "could not remove parse cache alias %s: %s", alias.name, exc
                )
        except OSError:
            pass
    return hit


def _remove_other_versions(cache_dir: Path) -> None:
    """Remove the entries of other cache versions from ``cache_dir`` (once per process), and
    what processes that were ended while they wrote an entry left there: they are never read
    again."""
    if cache_dir in _SWEPT:
        return
    _SWEPT.add(cache_dir)
    current = (f"ir_{CACHE_VERSION}_", f"src_{CACHE_VERSION}_")
    unused = [
        entry
        for entry in (*cache_dir.glob("ir_*.pkl"), *cache_dir.glob("src_*.txt"))
        if not entry.name.startswith(current)
    ]
    for partial in (*cache_dir.glob("ir_*.tmp"), *cache_dir.glob("src_*.tmp")):
        writer = partial.stem.rpartition(".")[2]
        if writer.isdecimal() and not psutil.pid_exists(int(writer)):
            unused.append(partial)
    for entry in unused:
        try:
            entry.unlink()
        except OSError as exc:  # another process may hold or remove it
            logger.debug("could not remove parse cache %s: %s", entry.name, exc)


def cached_to_ir(xml_bytes: bytes, version: str, cache_dir: Path | None) -> Knx:
    """``to_ir`` with an optional on-disk cache keyed by the XML content hash. The IR of an
    application kept with its trees is without the translations (see CacheHit).

    With ``cache_dir=None`` this is a plain ``to_ir`` (no caching)."""
    return cached_parse(xml_bytes, version, cache_dir).knx


def _staged_to_ir(xml_bytes: bytes, version: str) -> Knx:
    """:func:`to_ir`, telling a :func:`~xknxeditor.namespaces.parse_progress` block around it how
    far the parse has got in bytes of the XML: reading it counts for :data:`READ_SHARE` of them,
    converting it up to :data:`CONVERTED_SHARE` (building its trees and
    storing it does the rest)."""
    report = current_parse_progress()
    if report is None:
        return to_ir(xml_bytes, version)
    size = len(xml_bytes)
    with parse_progress(lambda position: report(int(min(position, size) * READ_SHARE))):
        knx = to_ir(xml_bytes, version)
    report(int(size * CONVERTED_SHARE))
    return knx


def cached_parse(xml_bytes: bytes, version: str, cache_dir: Path | None) -> CacheHit:
    """:func:`cached_to_ir` with the trees kept in the entry (see CacheHit). A
    :func:`~xknxeditor.namespaces.parse_progress` block around it hears how far the parse has
    got, in bytes of the XML (all of them once it is done)."""
    report = current_parse_progress()
    hit = _cached_parse(xml_bytes, version, cache_dir)
    if report is not None:
        report(len(xml_bytes))
    return hit


def _cached_parse(xml_bytes: bytes, version: str, cache_dir: Path | None) -> CacheHit:
    if cache_dir is None or not _private_folder(cache_dir):
        return CacheHit(
            _staged_to_ir(xml_bytes, version), version, len(xml_bytes), None, None
        )
    path = _cache_path(xml_bytes, version, cache_dir)
    # Stream the pickle so the pickled bytes are never in memory beside the parse.
    if (
        path.exists()
        and (hit := CacheReference(path, version, len(xml_bytes)).load()) is not None
    ):
        return hit
    knx = _staged_to_ir(xml_bytes, version)
    code = _tree_code[0]
    trees: Trees | None = None
    translations: Translations = ()
    if code is not None:
        from .application import build_trees
        from .translate import take_translations

        trees = build_trees(knx) or None  # none for the master data
        if trees is not None:
            translations = take_translations(knx)
    try:
        _remove_other_versions(cache_dir)
        _write_entry(
            path,
            knx
            if trees is None or code is None
            else _entry_with_trees(knx, code, trees, translations),
        )
    except OSError as exc:  # a cache write failure must never break parsing
        logger.debug("could not write parse cache %s: %s", path.name, exc)
    return CacheHit(knx, version, len(xml_bytes), trees, path, translations)


def parse_workers(sizes: Sequence[int]) -> int:
    """How many worker processes parse application XMLs of ``sizes`` bytes; 1 parses them in this
    process. One worker per :data:`BYTES_PER_WORKER` of XML, or per the largest application's size
    when it is larger (more workers would wait for it), at most one per usable core but one (left
    to the user interface) and no more than the available memory holds."""
    total = sum(sizes)
    if len(sizes) < 2 or total - max(sizes) < PARALLEL_MIN_BYTES:
        return 1
    cores = usable_cpu_count()
    memory = available_memory() // _WORKER_MEMORY
    per_worker = max(BYTES_PER_WORKER, max(sizes))
    return max(1, min(len(sizes), -(-total // per_worker), cores - 1, memory))


def worker_processes(sizes: Sequence[int]) -> int:
    """How many worker processes parse application XMLs of ``sizes`` bytes; 0 parses them in this
    process. Those of :func:`parse_workers`, or one for an application of at least
    :data:`LONE_WORKER_MIN_BYTES` that no more workers would help, when the free memory holds it."""
    workers = parse_workers(sizes)
    if workers >= 2:
        return workers
    if (
        sizes
        and max(sizes) >= LONE_WORKER_MIN_BYTES
        and available_memory() >= _WORKER_MEMORY
    ):
        return 1
    return 0


# In a worker process: the bytes of application XML all workers have parsed (see fill_cache).
_parsed_bytes: list[Synchronized[int] | None] = [None]


def _end_with_parent() -> None:
    """Worker process: end it as soon as the process that started it is gone, also when that was
    killed. A worker waiting for work does not notice by itself: it holds both ends of the pipe
    the work comes through."""
    parent = multiprocessing.parent_process()
    if parent is not None:
        parent.join()
        os._exit(1)


def _start_worker(parsed: Synchronized[int] | None, code: str | None) -> None:
    """Worker process: count what it parses in ``parsed``, and keep the evaluation trees of the
    code ``code`` (see set_tree_code), as the process that started it does. The worker ends with
    that process, whether it waits for work or parses."""
    threading.Thread(target=_end_with_parent, daemon=True).start()
    _parsed_bytes[0] = parsed
    set_tree_code(code)


def _parse_into_cache(
    xml_bytes: bytes, cache_dir: Path
) -> tuple[ApplicationHeader, ...]:
    """Worker process: parse one application XML into the cache and return the headers of its
    programs, so that nobody has to load the entry for them. Its bytes are counted as they are
    parsed (at the end all of them, also when the parse was cached). The collector is paused, as
    for a parse in the editor's process: the parse holds no reference cycles, and collecting
    while its objects are created took about as long as the parse."""
    from .application import application_headers

    with gc_paused():
        return application_headers(_counted_parse(xml_bytes, cache_dir))


def _counted_parse(xml_bytes: bytes, cache_dir: Path) -> Knx:
    parsed = _parsed_bytes[0]
    if parsed is None:
        return cached_to_ir(xml_bytes, detect_version(xml_bytes), cache_dir)
    counted = 0

    def count(position: int) -> None:
        nonlocal counted
        with parsed.get_lock():
            parsed.value += position - counted
        counted = position

    with parse_progress(count):
        knx = cached_to_ir(xml_bytes, detect_version(xml_bytes), cache_dir)
    count(len(xml_bytes))
    return knx


def _wait(
    running: Collection[Future[tuple[ApplicationHeader, ...]]],
    cancel: threading.Event | None,
    tick: Callable[[], None] | None = None,
) -> Future[tuple[ApplicationHeader, ...]]:
    """Wait for any parse to finish, calling ``tick`` meanwhile. Raises
    :class:`~.errors.ImportCancelled` when cancelled."""
    while True:
        check_cancelled(cancel)
        finished, _ = wait(running, timeout=_CANCEL_POLL, return_when=FIRST_COMPLETED)
        if finished:
            return next(iter(finished))
        if tick is not None:
            tick()


def _stop_workers(pool: ProcessPoolExecutor, cache_dir: Path) -> None:
    """End the worker processes of ``pool`` in the middle of what they parse, and remove the
    entries they were writing. A parse can take many seconds, and nobody waits for it any more."""
    # Python 3.14 has ProcessPoolExecutor.terminate_workers for this.
    processes = list((pool._processes or {}).values())  # pyright: ignore[reportPrivateUsage]
    pool.shutdown(wait=False, cancel_futures=True)
    for process in processes:
        process.terminate()
    for process in processes:
        process.join(_STOP_TIMEOUT)
        for partial in cache_dir.glob(f"*.{process.pid}.tmp"):
            with contextlib.suppress(OSError):
                partial.unlink()


@dataclass
class PreparedApplications:
    """The cache entries discovered during preflight, the XML still available in memory, and the
    program headers of the entries that workers parsed."""

    references: dict[Callable[[], bytes], CacheReference] = field(
        default_factory=dict[Callable[[], bytes], CacheReference]
    )
    buffered: dict[Path, bytes] = field(default_factory=dict[Path, bytes])
    worker_parsed: dict[Path, tuple[ApplicationHeader, ...]] = field(
        default_factory=lambda: {}
    )

    def read(self, source: Callable[[], bytes]) -> bytes:
        reference = self.references.get(source)
        xml = self.buffered.pop(reference.path, None) if reference is not None else None
        return source() if xml is None else xml


def fill_cache(
    xmls: Sequence[XmlSource],
    cache_dir: Path,
    *,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
    parsed_bytes: Callable[[int], None] | None = None,
    failure_level: int = logging.WARNING,
    skip_failed: bool = False,
) -> PreparedApplications:
    """Find cache entries and parse sufficiently many uncached XMLs in workers.

    Keep the largest misses up to a fixed byte budget so hashing and parsing can reuse their
    XML. An archive read error is reported to the caller. Progress reports worker results;
    existing cache hits count when the caller loads them in-process. A worker that fails is logged
    with ``failure_level``; what it left is not in the result. With ``skip_failed`` (XMLs of
    several files, which have nothing to do with each other) one that cannot be read or parsed is
    only left out of the result, and the others are parsed.
    """
    prepared = PreparedApplications()
    # The workers hand their parses over in the cache.
    if not worker_processes([size for size, _read in xmls]) or not _private_folder(
        cache_dir
    ):
        return prepared

    missing: dict[Path, XmlSource] = {}
    buffer_left = LONE_WORKER_MIN_BYTES + PARALLEL_MIN_BYTES
    for size, read in sorted(xmls, key=lambda source: source[0], reverse=True):
        check_cancelled(cancel)
        try:
            xml = read()
            version = detect_version(xml)
        except Exception as exc:
            if not skip_failed:
                raise
            logger.log(failure_level, "application XML left out: %s", exc)
            continue
        path = _cache_path(xml, version, cache_dir)
        prepared.references[read] = CacheReference(path, version, len(xml))
        if path not in missing and not path.exists():
            missing[path] = size, read
            if len(xml) <= buffer_left:
                prepared.buffered[path] = xml
                buffer_left -= len(xml)
        del xml
    workers = (
        worker_processes([size for size, _read in missing.values()]) if missing else 0
    )
    if not workers:
        return prepared

    # "spawn" starts every worker the same way on every operating system.
    context = multiprocessing.get_context("spawn")
    running: dict[Future[tuple[ApplicationHeader, ...]], Path] = {}
    members = Counter(ref.path for ref in prepared.references.values())
    extra_bytes = 0
    done = 0

    try:
        counter = context.Value("q", 0) if parsed_bytes is not None else None
        pool = ProcessPoolExecutor(
            max_workers=workers,
            mp_context=context,
            initializer=_start_worker,
            initargs=(counter, _tree_code[0]),
        )
    except (OSError, RuntimeError, ValueError) as exc:
        logger.log(failure_level, "parallel application parsing failed: %s", exc)
        return prepared

    def tick() -> None:
        if parsed_bytes is not None and counter is not None:
            parsed_bytes(counter.value + extra_bytes)

    def finish_one() -> bool:
        nonlocal done, extra_bytes
        finished = _wait(running, cancel, tick)
        try:
            headers = finished.result()
        except Exception as exc:
            logger.log(failure_level, "parallel application parsing failed: %s", exc)
            if skip_failed and not isinstance(exc, BrokenExecutor):
                del running[finished]
                return True
            return False
        path = running.pop(finished)
        prepared.worker_parsed[path] = headers
        count = members[path]
        done += count
        extra_bytes += (count - 1) * missing[path][0]
        if progress is not None:
            progress(done, len(xmls))
        tick()
        return True

    with pool:
        try:
            for path, (_size, read) in missing.items():
                if len(running) == workers and not finish_one():
                    return prepared
                check_cancelled(cancel)
                try:
                    xml = prepared.read(read)
                except Exception as exc:
                    if not skip_failed:
                        raise
                    logger.log(failure_level, "application XML left out: %s", exc)
                    continue
                try:
                    running[pool.submit(_parse_into_cache, xml, cache_dir)] = path
                except (OSError, RuntimeError, ValueError) as exc:
                    logger.log(
                        failure_level, "parallel application parsing failed: %s", exc
                    )
                    return prepared
                del xml
            while running and finish_one():
                pass
        except ImportCancelled:
            _stop_workers(pool, cache_dir)
            raise
    return prepared
