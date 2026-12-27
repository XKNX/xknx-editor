"""The global KNX ``MasterData`` (mask-version load/unload procedures, manufacturers, DPTs).

A download resolves an application's Load/Unload procedure against the mask version's
default in the master data (see :mod:`xknxeditor.download.merge`).

The master data is proprietary KNX content, so it is NOT bundled with the app. We fetch the
signed copy from the official KNX update server (the same file ETS downloads, and the same one
shipped inside every ``.knxprod``) on first use and cache it per-user under
:func:`xknxeditor.app.settings.config_dir`. Subsequent launches read the cache (offline-capable);
a first launch with no network and no cache leaves the master data unavailable, and the callers
degrade with a clear message rather than crashing. :class:`MasterDataLoader` then loads it while
the editor runs.
"""

from __future__ import annotations

import contextlib
import math
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import date as _date
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from xknxeditor.app.cache import product_cache_dir
from xknxeditor.app.settings import config_dir
from xknxeditor.prod import MasterData, parse_master_xml
from xknxeditor.proj import (
    MASTER_MAX_AGE_SECONDS,
    master_cache_is_stale,
    master_cache_path,
)
from xknxeditor.proj import (
    fetch_master_xml as fetch_master_xml,
)

if TYPE_CHECKING:
    from xknxeditor.app.plugins.base.logger import Logger

# The project/23 master, matching the XML namespace used across the app (see online_catalog).
_SCHEMA = "23"
# Re-fetch the cached master once it is older than this; a failed refresh keeps the old cache.
_MAX_CACHE_AGE_SECONDS = MASTER_MAX_AGE_SECONDS
# How often a running editor without master data looks for the cache file (one stat).
_CACHE_LOOK_SECONDS = 2.0
# The waits before its own attempts to fetch it, then it stops: offline for longer, the next
# download or the next filled cache loads it.
_FETCH_DELAYS = (60.0, 300.0, 900.0, 3600.0)
# How long after a failed attempt the operations that can do without it do not wait for another:
# without internet, each device of a long queue would wait for the network.
_OPTIONAL_PAUSE_SECONDS = 300.0


@dataclass(frozen=True, slots=True)
class MasterDataInfo:
    """Which master data is in use, for the status bar."""

    version: int
    date: str
    source: str  # "cached" | "fetched"


def _cache_path() -> Path:
    # Shared with the export, which refreshes it with every downloaded master.
    return master_cache_path(config_dir(), _SCHEMA)


def _is_stale(cache: Path) -> bool:
    """True when the cache is older than the max age (or its age cannot be read)."""
    return master_cache_is_stale(cache)


def _download_and_cache(cache: Path) -> bytes:
    """Fetch the signed master for this schema and refresh the cache (best effort)."""
    data = fetch_master_xml(
        schema=_SCHEMA
    )  # signed + namespace-verified; raises on failure
    # Replaced in one step: a reader or the next start never finds a part of it (a full disk).
    # A read-only cache dir just means we re-fetch next time.
    partial = cache.with_name(f"{cache.name}.{uuid4().hex}.tmp")
    try:
        partial.write_bytes(data)
        os.replace(partial, cache)
    except OSError:
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)
    return data


def _load_bytes() -> tuple[bytes, str]:
    """Return the master XML bytes and their source ("cached"/"fetched").

    Prefers a fresh per-user cache. A cache older than ``_MAX_CACHE_AGE_SECONDS`` is refreshed from
    the signed master; if that download fails the existing (stale) cache is used. With no cache at
    all, downloads and caches it. Raises the error of the download when no cache exists.
    """
    cache = _cache_path()
    if cache.exists():
        if not _is_stale(cache):
            return cache.read_bytes(), "cached"
        try:
            return _download_and_cache(cache), "fetched"
        except Exception:  # also a broken connection or an answer that is no XML
            return (
                cache.read_bytes(),
                "cached",
            )  # keep the stale copy until a refresh succeeds
    return _download_and_cache(cache), "fetched"


def load_master() -> tuple[MasterData, MasterDataInfo]:
    """Load the global master data (cached or freshly fetched) and report its version and date.
    A cache that cannot be read as master data is fetched again."""
    data, source = _load_bytes()
    # Through the product data cache, the catalog's: every start reads the same master XML.
    try:
        master = parse_master_xml(data, product_cache_dir())
    except Exception:
        if source != "cached":
            raise
        data, source = _download_and_cache(_cache_path()), "fetched"
        master = parse_master_xml(data, product_cache_dir())
    version = master.raw.version if master.raw is not None else 0
    cache = _cache_path()
    try:
        stamp = (
            _date.fromtimestamp(cache.stat().st_mtime).isoformat()
            if cache.exists()
            else ""
        )
    except OSError:
        stamp = ""
    return master, MasterDataInfo(version=version, date=stamp, source=source)


def master_xml_bytes() -> bytes | None:
    """Raw master XML bytes (cached or fetched) for wrapping OpenKNX/monolithic product XML
    (which carries no ``<MasterData>``) into an importable ``.knxprod``.

    Returns ``None`` when the master data is unavailable (offline and never cached) so the caller
    can surface a clear error instead of failing deep in the import.
    """
    try:
        data, _ = _load_bytes()
        return data
    except Exception:
        return None


class MasterDataLoader:
    """Loads the master data into the running editor when the start had none (offline and never
    cached): from the cache once something else filled it (a catalog import, an export), else by
    fetching it again, a few times (:data:`_FETCH_DELAYS`) and whenever a download needs it.

    ``loaded`` gets it, on the loading thread."""

    def __init__(
        self, loaded: Callable[[MasterData, MasterDataInfo], None], log: Logger
    ) -> None:
        self._loaded = loaded
        self._log = log
        self._lock = threading.Lock()
        self._running: Future[None] | None = None
        self._finished = False
        self._delays = list(_FETCH_DELAYS)
        self._next_fetch = time.monotonic() + self._delays.pop(0)
        self._next_look = 0.0
        # The start's attempt counts as the first that failed.
        self._failed_at = time.monotonic()
        # The cache file (modification time, size) tried last.
        self._tried: tuple[int, int] | None = None

    def load(self, needed: bool = True) -> Future[None]:
        """Load it on a thread of its own, or join the attempt that runs. The future ends with
        the attempt, whether it succeeded or not (a failure is logged). A caller that can do
        without it (not ``needed``) starts none soon after one failed."""
        with self._lock:
            if self._running is not None:
                return self._running
            future: Future[None] = Future()
            paused = time.monotonic() - self._failed_at < _OPTIONAL_PAUSE_SECONDS
            if self._finished or (paused and not needed):
                future.set_result(None)
                return future
            self._running = future
        threading.Thread(
            target=self._run, args=(future,), daemon=True, name="master-data"
        ).start()
        return future

    def _run(self, future: Future[None]) -> None:
        try:
            master, info = load_master()
            self._loaded(master, info)
            self._finished = True
            self._log.info(
                "KNX master data loaded", version=info.version, source=info.source
            )
        except Exception as exc:
            self._failed_at = time.monotonic()
            # No toast: the start warned, and a download that needs it says so.
            self._log.info(
                "KNX master data still unavailable",
                error=str(exc) or type(exc).__name__,
            )
        finally:
            with self._lock:
                self._running = None
            future.set_result(None)

    def poll(self) -> None:
        """Start an attempt when one is due; called every frame."""
        if self._finished or self._running is not None:
            return
        now = time.monotonic()
        if now < self._next_look:
            return
        self._next_look = now + _CACHE_LOOK_SECONDS
        try:
            stat = _cache_path().stat()
            found = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            found = None
        if found is not None and found != self._tried:
            self._tried = found
            self.load()
        elif now >= self._next_fetch:
            self._next_fetch = now + self._delays.pop(0) if self._delays else math.inf
            self.load()
