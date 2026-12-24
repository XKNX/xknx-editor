"""Per-program facade that resolves one IR application program on demand.

The raw `intermediate.ApplicationProgram` sits on `.program`; the methods surface the derived
views: code, load procedures, dynamic UI.

A parsed program and its evaluation tree take tens of megabytes. An application that can be
reloaded (see :meth:`Application.set_reloader`) therefore keeps them only while it is among the
most recently used ones, and reloads them when it is used again.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, overload
from weakref import WeakValueDictionary

from xknxeditor.namespaces import detect_version

from .gc_pause import gc_paused
from .registry import ApplicationFacts

if TYPE_CHECKING:
    from pathlib import Path

    from xknxeditor.namespaces.intermediate.application_program_static_t_code import (
        ApplicationProgramStaticCode,
    )
    from xknxeditor.namespaces.intermediate.application_program_t import (
        ApplicationProgram,
    )
    from xknxeditor.namespaces.intermediate.knx import Knx
    from xknxeditor.namespaces.intermediate.load_procedure_style_t import (
        LoadProcedureStyle,
    )
    from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures

    from .parse_cache import CacheHit, Trees
    from .parser_v2.dynamic import DynamicTreeBuilder, DynamicUI


logger = logging.getLogger(__name__)


# The memory the reloadable applications whose parsed program and evaluation tree stay in
# memory may take together, estimated (see set_resident_budget): the least recently used
# beyond it are parsed again when used. The one used last and those being evaluated stay.
_DEFAULT_BUDGET = 600_000_000
_UNKNOWN_MEMORY = 20_000_000

_resident_lock = threading.RLock()
_resident: OrderedDict[int, Application] = OrderedDict()
_loading: dict[int, str] = {}
_budget = [_DEFAULT_BUDGET]
# What gives the budget now from the most the applications have taken together so far, that
# most, and what it gave at the last load (see set_resident_budget).
_budget_now: list[Callable[[int], int] | None] = [None]
_most = [0]
_given: list[int | None] = [None]
# Application id -> its estimated memory (see parse_cache.CacheReference.memory).
_memory: dict[str, int] = {}


class EvaluationPin:
    """Shared by the evaluators of one parsed program."""


# Dropping the last pin makes the program eligible for eviction on the next cache use.
_evaluated: WeakValueDictionary[int, EvaluationPin] = WeakValueDictionary()


def pin_program(program: ApplicationProgram) -> EvaluationPin:
    """Keep a program resident for as long as a DynamicUI holds this pin and the program."""
    with _resident_lock:
        return _evaluated.setdefault(id(program), EvaluationPin())


def set_resident_budget(
    octets: int, *, now: Callable[[int], int] | None = None
) -> None:
    """Let the applications kept in memory take about ``octets`` together (a host with little
    memory keeps few, one with much keeps all of a project's); those beyond it are dropped
    now.

    ``now`` is asked before each load, with the most they have taken together so far, and can
    give less than ``octets`` while the host is short of memory. An application dropped among
    others returns little memory to the system, but makes room for the next: with at least that
    most, the applications stop growing and none is dropped only because memory became short."""
    with _resident_lock:
        _budget[0] = max(0, octets)
        _budget_now[0], _given[0] = now, None
        _evict()


def resident_budget() -> int:
    """The memory the applications kept in memory may take together (see set_resident_budget)."""
    return _budget[0]


def unload_idle_applications() -> None:
    """Drop every reloadable application that is not evaluated or loading now, whatever the
    budget, e.g. when the project that used them closes: reopened, it gets new ones."""
    with _resident_lock:
        for app in tuple(_resident.values()):
            app.unload()
        # Dropping all of them does return memory: the next project starts anew.
        _most[0] = 0


def _make_room() -> None:
    """Before a load that has its reservation (with the lock held): drop what the budget, as it
    is now, has no room for."""
    now = _budget_now[0]
    if now is not None:
        _given[0] = now(_most[0])
    _evict(keep_last=False)


def _evict(*, keep_last: bool = True) -> None:
    """Make room for loads in progress, dropping idle programs in LRU order (with the lock held).

    A new load can replace the last resident application. Once it is published it becomes
    the last one, which stays even when its estimate alone exceeds the budget.
    """
    if _loads_ahead():
        return
    total = sum(_memory.get(app.id, _UNKNOWN_MEMORY) for app in _resident.values())
    _most[0] = max(_most[0], total)
    total += sum(
        _memory.get(app_id, _UNKNOWN_MEMORY)
        for key, app_id in _loading.items()
        if key not in _resident and key not in _ahead_keys
    )
    given = _given[0]
    budget = _budget[0] if given is None else min(given, _budget[0])
    if total <= budget:
        return
    last = next(reversed(_resident), None) if keep_last else None
    for key, app in tuple(_resident.items()):
        if total <= budget or key == last:
            break
        app.unload()
        if key not in _resident:
            total -= _memory.get(app.id, _UNKNOWN_MEMORY)


@contextmanager
def reserve_application_memory(application_id: str, *, memory: int) -> Generator[None]:
    """Make room for an application loaded directly from the catalog."""
    load = object()
    key = id(load)
    try:
        with _resident_lock:
            _memory[application_id] = memory
            _loading[key] = application_id
            _make_room()
        yield
    finally:
        with _resident_lock:
            _loading.pop(key, None)


def note_application_memory(application_id: str, memory: int) -> None:
    """Update the estimate before decoding and resize any existing reservations."""
    with _resident_lock:
        if _memory.get(application_id) == memory:
            return
        _memory[application_id] = memory
        if application_id in _loading.values():
            _evict(keep_last=False)


@dataclass(frozen=True, slots=True)
class ApplicationSource:
    """Content and localization identity of a program in the catalog."""

    archive_hash: str
    language: str | None
    cache_dir: Path

    @property
    def parser_version(self) -> str:
        """The parse cache's version: a parser change makes what is derived from a program stale."""
        from . import parse_cache

        return parse_cache.CACHE_VERSION


@dataclass(frozen=True, slots=True)
class ApplicationHeader:
    """What the registry of a product needs of an application, without its parsed program."""

    id: str
    name: str
    facts: ApplicationFacts


class Application:
    """A lazily resolved application program: `.program` is raw IR, methods yield computed types."""

    __slots__ = (
        "_facts",
        "_id",
        "_load_lock",
        "_name",
        "_program",
        "_reloader",
        "_tree_builder",
        "manufacturer_id",
        "source",
        "version",
    )

    def __init__(
        self,
        program: ApplicationProgram,
        version: str,
        manufacturer_id: str,
        tree: DynamicTreeBuilder | None = None,
    ) -> None:
        self._program: ApplicationProgram | None = program
        self._facts: ApplicationFacts | Callable[[], ApplicationFacts | None] | None = (
            ApplicationFacts.from_program(program)
        )
        self._id = program.id
        self._name = program.name or program.id
        self.version = version
        self.manufacturer_id = manufacturer_id
        self.source: ApplicationSource | None = None
        # The evaluation tree, when the program came with it (see parse_cache).
        self._tree_builder: DynamicTreeBuilder | None = tree
        self._reloader: Callable[[], ApplicationProgram | Application] | None = None
        self._load_lock = threading.Lock()

    @classmethod
    def unloaded(
        cls,
        application_id: str,
        name: str,
        version: str,
        manufacturer_id: str,
        loader: Callable[[], ApplicationProgram | Application],
        *,
        facts: ApplicationFacts | Callable[[], ApplicationFacts | None] | None = None,
        source: ApplicationSource | None = None,
    ) -> Application:
        """An application with optional header facts whose program is loaded on first use."""
        app = cls.__new__(cls)
        app._program = None
        app._facts = facts
        app._id = application_id
        app._name = name
        app.version = version
        app.manufacturer_id = manufacturer_id
        app.source = source
        app._tree_builder = None
        app._reloader = loader
        app._load_lock = threading.Lock()
        return app

    @property
    def loaded(self) -> bool:
        """Whether the parsed program and its evaluation tree are in memory."""
        with _resident_lock:
            return self._program is not None and self._tree_builder is not None

    def __repr__(self) -> str:
        return f"Application(id={self._id!r}, version={self.version!r})"

    def set_reloader(
        self, reloader: Callable[[], ApplicationProgram | Application]
    ) -> None:
        """Allow dropping the parsed program while unused; ``reloader`` parses it again (or
        gives the application loaded again, with its tree)."""
        with _resident_lock:
            self._reloader = reloader
            if self._program is not None:
                self._mark_used()

    def unload(self) -> None:
        """Drop the idle program and its tree if they can be loaded again."""
        with _resident_lock:
            if self._can_unload():
                _resident.pop(id(self), None)
                self._program = None
                self._tree_builder = None

    def discard(self) -> None:
        """No longer keep the program in memory for later use: it is freed with the last user of
        this application, also when it is evaluated now (which :meth:`unload` skips)."""
        with _resident_lock:
            _resident.pop(id(self), None)

    def _can_unload(self) -> bool:
        return (
            self._reloader is not None
            and id(self) not in _loading
            and id(self._program) not in _evaluated
        )

    def _mark_used(self) -> None:
        if self._reloader is None:
            return
        _resident[id(self)] = self
        _resident.move_to_end(id(self))
        _evict()

    def _resolve(
        self, *, with_tree: bool, pin: bool = False
    ) -> tuple[ApplicationProgram, DynamicTreeBuilder | None, EvaluationPin | None]:
        with self._load_lock:
            reserved = False
            source = self.source
            try:
                with _resident_lock:
                    program, tree_builder = self._program, self._tree_builder
                    reloader = self._reloader
                    if program is not None and (
                        tree_builder is not None or not with_tree
                    ):
                        self._mark_used()
                        return (
                            program,
                            tree_builder,
                            pin_program(program) if pin else None,
                        )
                    if reloader is not None:
                        reserved = True
                        _loading[id(self)] = self.id
                        _make_room()
                # Decode and build outside the resident lock. Other callers can use their
                # applications, and eviction accounts for all concurrent loads.
                if program is None:
                    assert reloader is not None
                    with gc_paused(long_lived=True):
                        loaded = reloader()
                    if isinstance(loaded, Application):
                        program, tree_builder, _ = loaded._resolve(with_tree=False)
                        source = loaded.source
                    else:
                        program, tree_builder = loaded, None
                if with_tree and tree_builder is None:
                    from .parser_v2.dynamic import (
                        DynamicTreeBuilder as _DynamicTreeBuilder,
                    )

                    with gc_paused(long_lived=True):
                        tree_builder = _DynamicTreeBuilder(program)
                # Publish both fields and update the LRU in the same critical section.
                with _resident_lock:
                    if self._facts is None or callable(self._facts):
                        self._facts = ApplicationFacts.from_program(program)
                    self._program = program
                    self.source = source
                    self._tree_builder = tree_builder
                    self._mark_used()
                    return program, tree_builder, pin_program(program) if pin else None
            finally:
                if reserved:
                    with _resident_lock:
                        _loading.pop(id(self), None)

    @property
    def program(self) -> ApplicationProgram:
        return self._resolve(with_tree=False)[0]

    @property
    def facts(self) -> ApplicationFacts:
        """Header values without loading or retaining the program when they are known."""
        facts = self.available_facts()
        return (
            facts if facts is not None else ApplicationFacts.from_program(self.program)
        )

    def available_facts(self) -> ApplicationFacts | None:
        """Header values available without loading the application program."""
        # Not under the load lock: a load or tree build of this application holds it for
        # seconds. Two threads may both read the header; the first result is kept.
        # A resident program has its facts set (in __init__ and _resolve).
        with _resident_lock:
            facts = self._facts
        if not callable(facts):
            return facts
        read = facts
        try:
            facts = read()
        except Exception as exc:
            logger.debug("application header of %s not readable: %s", self.id, exc)
            facts = None
        with _resident_lock:
            if self._facts is read:
                self._facts = facts
            return self._facts if not callable(self._facts) else facts

    @property
    def id(self) -> str:
        return self._id

    @property
    def name(self) -> str:
        return self._name

    @property
    def code(self) -> ApplicationProgramStaticCode | None:
        program = self.program
        return program.static.code if program.static else None

    @property
    def load_procedures(self) -> LoadProcedures | None:
        program = self.program
        return program.static.load_procedures if program.static else None

    @property
    def load_procedure_style(self) -> LoadProcedureStyle | None:
        return self.program.load_procedure_style

    @overload
    def resolved(
        self, *, pin: Literal[False] = False
    ) -> tuple[ApplicationProgram, DynamicTreeBuilder]: ...

    @overload
    def resolved(
        self, *, pin: Literal[True]
    ) -> tuple[ApplicationProgram, DynamicTreeBuilder, EvaluationPin]: ...

    def resolved(
        self, *, pin: bool = False
    ) -> (
        tuple[ApplicationProgram, DynamicTreeBuilder]
        | tuple[ApplicationProgram, DynamicTreeBuilder, EvaluationPin]
    ):
        """Return the matching program and tree. With ``pin=True``, also return a residency
        pin acquired before releasing the cache lock. Pass it to the evaluator that uses them."""
        program, tree_builder, program_pin = self._resolve(with_tree=True, pin=pin)
        assert tree_builder is not None
        if pin:
            assert program_pin is not None
            return program, tree_builder, program_pin
        return program, tree_builder

    def tree_builder(self) -> DynamicTreeBuilder:
        """Cached eval-tree builder (indexer + node tree) for this program.

        It depends only on the program, not on any device's parameter/com-object instances, so it is
        built once and shared read-only across every device of this application. Building it per
        device dominates large-project import (~86% of per-device cost)."""
        return self.resolved()[1]

    def dynamic_ui(self) -> DynamicUI | None:
        """Build a new caller-owned DynamicUI (with its own GlobalState), or None if no dynamic section."""
        if self.program.dynamic is None:
            return None
        program, tree_builder, program_pin = self.resolved(pin=True)
        from .parser_v2.dynamic import DynamicUI as _DynamicUI

        return _DynamicUI(program, tree_builder=tree_builder, program_pin=program_pin)


def _programs(knx: Knx) -> Iterator[ApplicationProgram]:
    if knx.manufacturer_data is None:
        return
    for manufacturer in knx.manufacturer_data.manufacturer:
        if manufacturer.application_programs is not None:
            yield from manufacturer.application_programs.application_program


def build_trees(knx: Knx) -> Trees:
    """The evaluation trees of the application programs of ``knx`` by program id."""
    from .parser_v2.dynamic import DynamicTreeBuilder

    with gc_paused(long_lived=True):
        return {p.id: DynamicTreeBuilder(p) for p in _programs(knx)}


def application_headers(knx: Knx) -> tuple[ApplicationHeader, ...]:
    """The headers of the application programs of ``knx``."""
    return tuple(
        ApplicationHeader(p.id, p.name or p.id, ApplicationFacts.from_program(p))
        for p in _programs(knx)
    )


def parse_application_xml(
    xml_bytes: bytes,
    manufacturer_id: str,
    language: str | None = None,
    cache_dir: Path | None = None,
    source: str | None = None,
) -> list[Application]:
    """Parse one application XML on its own (no hardware/catalog context).

    With ``language`` (e.g. "de-DE" or "de") the .knxprod translations are overlaid for localized
    labels. ``cache_dir`` turns on a content-addressed disk cache for the parse (see :mod:`parse_cache`);
    with ``source`` (where the XML was read from, see :func:`cached_applications`) a later parse of
    it finds the cache entry without reading the XML."""
    hit = parse_application_ir(xml_bytes, cache_dir)
    if hit.path is not None and source is not None:
        from .parse_cache import CacheReference

        CacheReference(hit.path, hit.version, hit.size).remember(source)
    return applications_from_ir(hit, manufacturer_id, language)


def parse_application_ir(xml_bytes: bytes, cache_dir: Path | None) -> CacheHit:
    """Parse application XML into IR and retain its cache identity."""
    from .parse_cache import cached_parse

    return cached_parse(xml_bytes, detect_version(xml_bytes), cache_dir)


def cached_applications(
    source: str,
    manufacturer_id: str,
    language: str | None = None,
    cache_dir: Path | None = None,
    *,
    before_load: Callable[[int], None] | None = None,
) -> list[Application] | None:
    """What :func:`parse_application_xml` gave for the XML of ``source`` (a stored product file
    and an application in it, named so that another content has another name), from the parse
    cache, without reading the XML: opening a large product file and unpacking its XML take
    longer than the cached parse. None when the cache has no entry for it. If given,
    ``before_load`` receives the memory it will take, estimated, before decoding a cache entry."""
    from .parse_cache import cached_for_source

    if cache_dir is None:
        return None
    found = cached_for_source(source, cache_dir, before_load=before_load)
    if found is None:
        return None
    return applications_from_ir(found, manufacturer_id, language)


def applications_from_ir(
    hit: CacheHit, manufacturer_id: str, language: str | None = None
) -> list[Application]:
    """Create the application facades from parsed IR and its optional cached trees."""
    from .parse_cache import store_trees, tree_code

    knx = hit.knx
    programs = list(_programs(knx))
    trees = hit.trees
    if trees is None and hit.path is not None and tree_code() is not None:
        # Before the translations: the cache keeps the program as its XML has it, and a tree
        # is the same in every language.
        trees = build_trees(knx)
        store_trees(hit, trees)
    if language:
        from .translate import apply_translations

        for translations in hit.translations:
            translations.apply(language)
        if not hit.translations:
            apply_translations(knx, language)
    with _resident_lock:
        for program in programs:
            # The programs of one XML share it (rare): each counts all of it.
            _memory[program.id] = hit.memory
    return [
        Application(
            program=p,
            version=hit.version,
            manufacturer_id=manufacturer_id,
            tree=trees.get(p.id) if trees is not None else None,
        )
        for p in programs
    ]


class _NoRoomError(Exception):
    """An application loaded ahead does not fit (see load_ahead)."""


# ``most``: set while the thread loads an application ahead of its use.
_ahead = threading.local()
# The applications being loaded ahead: another load drops none that is used for them, they give
# way once they are loaded.
_ahead_keys: set[int] = set()


def load_ahead(app: Application, *, most: int) -> bool:
    """Load ``app`` before it is used, if the applications in memory then take ``most`` octets
    together at most (estimated): none is dropped for it, and it is the first one dropped when one
    that is used needs the room. Whether it is in memory now."""
    if app.loaded:
        return True
    _ahead.most = most
    with _resident_lock:
        _ahead_keys.add(id(app))
    try:
        app.resolved()
    except _NoRoomError:
        app.unload()
        return False
    finally:
        del _ahead.most
        with _resident_lock:
            _ahead_keys.discard(id(app))
    with _resident_lock:
        if id(app) in _resident:
            _resident.move_to_end(id(app), last=False)
    return True


def _loads_ahead() -> bool:
    """Whether this thread loads an application ahead, which drops none (with the lock held);
    raises when it does not fit."""
    most: int | None = getattr(_ahead, "most", None)
    if most is None:
        return False
    applications = {key: app.id for key, app in _resident.items()} | _loading
    if sum(_memory.get(i, _UNKNOWN_MEMORY) for i in applications.values()) > most:
        raise _NoRoomError
    return True
