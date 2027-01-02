"""A tiny guard for service reads during a background import.

A long ``.knxproj`` import runs on a worker thread that mutates the catalog and project databases.
The GUI panels read those same services every frame on the UI thread. To keep the UI responsive
without racing the writer, the importer holds a shared *re-entrant* lock for the whole import, and
every per-frame service read is wrapped with :func:`io_guarded`: it acquires the lock without
blocking and, if the importer holds it, returns an empty placeholder instead of touching the
database. Because the lock is re-entrant, the importing thread itself (which already holds it) still
reads real data while building the project view.
"""

from __future__ import annotations

import logging
import queue
from collections.abc import Callable, Generator
from concurrent.futures import Future, wait
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from time import perf_counter
from typing import Any, cast

from xknxeditor.app.error_text import error_text
from xknxeditor.app.i18n import get_locale
from xknxeditor.proj import ProjectWriteError

# Goes to the app's log (see the logger plugin's service), whose errors show as toasts.
logger = logging.getLogger(__name__)

# Reserve most of a 60 Hz frame for drawing and input. A single request always
# finishes, even when it takes longer than this.
_REQUEST_BUDGET = 0.004

# How long a caller goes on waiting for a request that has started when its timeout runs out.
_RUNNING_SECONDS = 300.0


class MainThreadExecutor:
    """Run callables on the imgui main thread and hand their result back to any thread.

    The GUI's ``project``/``catalog`` services wrap non-thread-safe SQLAlchemy sessions and per-frame
    caches, so a background caller (the embedded MCP server on its own thread) must not touch them
    directly. Instead it hands a callable over here; the main thread services the queue each frame
    via :meth:`drain`. This serialises background access with the GUI's own per-frame reads and
    writes on a single thread.

    Who waits for the result (:meth:`run`, or the :class:`Future` of :meth:`request`) gets an error
    of the callable, and nobody else does. Nobody waits for what :meth:`submit` takes: its errors
    are logged with their traceback, which shows them. A change that could not be written to the
    project file goes to ``not_saved`` instead, which tells the user why.

    ``drain`` must be called from the main thread each frame; the others are safe from any thread.
    ``wake`` is called after each callable handed over: it starts the next frame at once where
    frames are drawn only now and then (an idle window, the browser view while no browser is
    connected).
    """

    def __init__(
        self,
        wake: Callable[[], None] | None = None,
        not_saved: Callable[[ProjectWriteError], None] | None = None,
    ) -> None:
        # Without a future: nobody waits for the result.
        self._queue: queue.Queue[tuple[Callable[[], Any], Future[Any] | None]] = (
            queue.Queue()
        )
        self._wake = wake
        self._not_saved = not_saved

    def submit(self, fn: Callable[[], object]) -> None:
        """Queue ``fn`` for execution on the main thread. Nobody waits for it: an error in it is
        logged and shown."""
        self._put(fn, None)

    def request[T](self, fn: Callable[[], T]) -> Future[T]:
        """Queue ``fn`` for execution on the main thread; return a future for its result. The
        caller has to look at it: an error in ``fn`` is told nowhere else."""
        future: Future[T] = Future()
        self._put(fn, future)
        return future

    def _put(self, fn: Callable[[], Any], future: Future[Any] | None) -> None:
        self._queue.put((fn, future))
        if self._wake is not None:
            self._wake()

    def run[T](
        self,
        fn: Callable[[], T],
        *,
        timeout: float = 30.0,
        running_timeout: float = _RUNNING_SECONDS,
    ) -> T:
        """Request ``fn`` and block until the main thread has produced its result (or it raises).

        When the main thread has not started the task within ``timeout``, it is cancelled so it
        cannot still run on a later frame after the caller has given up — otherwise a "failed"
        mutation could silently take effect afterwards. A task it has started runs to completion
        whatever the caller does, so its result is waited for up to ``running_timeout`` longer; the
        error after that says that it still runs."""
        future = self.request(fn)
        wait([future], timeout)
        if future.cancel():
            raise TimeoutError(
                f"The editor did not finish the request within {timeout:g} s; it was not run"
            )
        wait([future], running_timeout)
        if not future.done():
            raise TimeoutError(
                f"The editor did not finish the request within {timeout + running_timeout:g} s "
                "and is still running it; check what it did before you repeat it"
            )
        return future.result()

    @property
    def pending(self) -> bool:
        """Whether the next frame has queued work to run."""
        return not self._queue.empty()

    def drain(self) -> None:
        """Run requests in order, yielding between requests once the frame budget is spent."""
        deadline = perf_counter() + _REQUEST_BUDGET
        while True:
            try:
                fn, future = self._queue.get_nowait()
            except queue.Empty:
                return
            if future is None:
                self._run_alone(fn)
            elif future.set_running_or_notify_cancel():
                try:
                    future.set_result(fn())
                except BaseException as exc:
                    future.set_exception(exc)
            if perf_counter() >= deadline:
                # The browser may have consumed the wake-up for the entire burst.
                if self._wake is not None and self.pending:
                    self._wake()
                return

    def _run_alone(self, fn: Callable[[], Any]) -> None:
        """Run ``fn``, for whose result nobody waits."""
        try:
            fn()
        except Exception as exc:
            if isinstance(exc, ProjectWriteError) and self._not_saved is not None:
                self._not_saved(exc)
            else:
                logger.exception(
                    "background work failed", extra={"error": error_text(exc)}
                )


# A tool needs a failed result where a UI callback can show a refusal and return.
raise_on_refusal = ContextVar("raise_on_refusal", default=False)


@contextmanager
def refusals_raised() -> Generator[None]:
    """An edit the project refuses (the device is being programmed) raises ``ValueError`` with
    the reason inside, so that it is not taken for stored and the user is not told it there."""
    token = raise_on_refusal.set(True)
    try:
        yield
    finally:
        raise_on_refusal.reset(token)


def io_guarded[T](
    default_factory: Callable[[], object],
) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """Return the wrapped read's result, or ``default_factory()`` if a background import is running.

    The instance must expose a re-entrant ``self._io_lock`` (``threading.RLock``). ``default_factory``
    is typed loosely (``Callable[[], object]``) so the wrapped function's own return type is
    preserved rather than being erased to the factory's type (e.g. ``io_guarded(list)`` on a method
    returning ``list[Foo]`` keeps ``list[Foo]``). The empty placeholder must still be a valid stand-in
    at runtime."""

    def decorator(fn: Callable[..., T]) -> Callable[..., T]:
        @wraps(fn)
        def wrapper(self: Any, *args: Any, **kwargs: Any) -> T:
            if not self._io_lock.acquire(blocking=False):
                return cast(T, default_factory())
            try:
                return fn(self, *args, **kwargs)
            finally:
                self._io_lock.release()

        return wrapper

    return decorator


def revision_cached[T](fn: Callable[[Any], T]) -> Callable[[Any], T]:
    """Cache a zero-arg service read by ``self.revision`` so a per-frame caller (a panel's ``render``)
    does not re-hit the database while nothing changed.

    In the immediate-mode GUI a panel's ``render()`` runs ~60x/s; an uncached read there is a 60 Hz
    SQLite query + ORM rebuild that pins the CPU and keeps the app off idling. Making caching the
    default for such reads removes that footgun: annotate the reader and it is memoised until the next
    edit. The instance must expose an ``int`` ``revision`` (bumped on every mutation/undo/redo) and a
    ``self._revision_cache`` dict that is cleared when the project closes/opens (so a cache built at
    revision 0 for one project is not reused for the next, which also starts at revision 0). The value
    is returned by shared reference; callers must treat it as read-only, as they already do for the
    other cached reads. Stack ``@io_guarded`` above this so a cache-miss rebuild stays import-safe.

    The interface language is part of the key: a read that holds shown texts (the History's
    labels) is made again after a language switch, not only after the next edit."""
    key = fn.__name__

    @wraps(fn)
    def wrapper(self: Any) -> T:
        cache: dict[str, tuple[tuple[int, str], Any]] = self._revision_cache
        stamp = (self.revision, get_locale())
        hit = cache.get(key)
        if hit is not None and hit[0] == stamp:
            return cast(T, hit[1])
        value = fn(self)
        cache[key] = (stamp, value)
        return value

    return wrapper


def known_at_revision[T](service: Any, read: Callable[[], T]) -> T | None:
    """What the :func:`revision_cached` ``read`` of ``service`` has cached for the current
    revision; None when it would have to be read."""
    cache: dict[str, tuple[tuple[int, str], Any]] = service._revision_cache
    hit = cache.get(read.__name__)
    if hit is None or hit[0] != (service.revision, get_locale()):
        return None
    return cast(T, hit[1])


def keep_at_revision[T](service: Any, read: Callable[[], T], value: T) -> None:
    """Cache ``value``, read elsewhere, as what the :func:`revision_cached` ``read`` of
    ``service`` gives at the current revision."""
    service._revision_cache[read.__name__] = ((service.revision, get_locale()), value)


def revision_cached_by_args[T](fn: Callable[..., T]) -> Callable[..., T]:
    """Like :func:`revision_cached` but for a read that takes hashable positional args (e.g. an id).

    A panel's per-row ``render`` often calls such a read once per row per frame (the group-objects
    table resolving each com-object's links, each link's group address). Caching per ``args`` by
    ``self.revision`` turns that back into a dict lookup; the whole per-method bucket is dropped when
    the revision moves, so a later edit is picked up. Same instance contract as ``revision_cached``
    (an ``int`` ``revision`` and a ``self._revision_cache`` dict); stack ``@io_guarded`` above it."""
    key = fn.__name__

    @wraps(fn)
    def wrapper(self: Any, *args: Any) -> T:
        cache: dict[str, tuple[tuple[int, str], dict[tuple[Any, ...], Any]]] = (
            self._revision_cache
        )
        stamp = (self.revision, get_locale())
        hit = cache.get(key)
        if hit is None or hit[0] != stamp:
            bucket: dict[tuple[Any, ...], Any] = {}
            cache[key] = (stamp, bucket)
        else:
            bucket = hit[1]
        if args not in bucket:
            bucket[args] = fn(self, *args)
        return cast(T, bucket[args])

    return wrapper
