"""Parsing application XMLs into the parse cache, in this process or in worker processes."""

from __future__ import annotations

import contextlib
import io
import os
import pickle
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import IO, Any

import psutil
import pytest

from xknxeditor.namespaces import detect_version
from xknxeditor.prod import Archive, load, parse_cache
from xknxeditor.prod.application import ApplicationHeader
from xknxeditor.prod.data import to_ir

_FIXTURES = Path(__file__).parent / "fixtures"
_APPLICATIONS = [
    _FIXTURES / "calculations_application.xml",
    _FIXTURES / "download_invisible_application.xml",
    _FIXTURES / "inactive_choose_application.xml",
]
_MB = 1_000_000
# Parses three applications in as many workers: one parse does not finish (within the test), the
# workers of the other two wait for more. A worker runs this too, without its main block.
_IMPORT = """
import sys
import time
from pathlib import Path

from xknxeditor.prod import parse_cache

to_ir = parse_cache.to_ir
folder = Path(sys.argv[1])


def parse(xml, version):
    if xml.endswith(b"<!--endless-->"):
        (folder / "parsing").touch()
        # Longer than the test waits for the end of the worker.
        end = time.monotonic() + 600
        while time.monotonic() < end:
            pass
    return to_ir(xml, version)


def progress(done, total):
    if done == total - 1:
        (folder / "waiting").touch()


parse_cache.to_ir = parse

if __name__ == "__main__":
    parse_cache.worker_processes = len
    xmls = [Path(path).read_bytes() for path in sys.argv[2:]]
    xmls[0] += b"<!--endless-->"
    sources = [(len(xml), lambda xml=xml: xml) for xml in xmls]
    parse_cache.fill_cache(sources, folder / "cache", progress=progress)
"""


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A machine with 8 physical cores and 32 GiB of free memory."""
    monkeypatch.setattr(psutil, "cpu_count", lambda logical=True: 8)
    monkeypatch.setattr(
        psutil.Process, "cpu_affinity", lambda _self: list(range(8)), raising=False
    )
    monkeypatch.setattr("xknxeditor.prod.resources._PROC_SELF", tmp_path)

    class _Memory:
        available = 32 << 30

    monkeypatch.setattr(psutil, "virtual_memory", lambda: _Memory())


@pytest.mark.usefixtures("machine")
@pytest.mark.parametrize(
    ("sizes", "workers"),
    [
        ([1 * _MB] * 9, 1),  # a few MB: starting workers costs more than it saves
        ([_MB // 2] * 30, 1),
        ([80 * _MB], 1),  # one application cannot be split
        ([80 * _MB, 1 * _MB], 1),  # the largest one takes its time either way
        ([2 * _MB] * 10, 3),  # one worker per 8 MB
        ([5 * _MB] * 10, 7),  # at most one per physical core but one
        ([80 * _MB] + [1 * _MB] * 20, 2),  # no more than finish beside the largest one
        ([14 * _MB] * 59, 7),
    ],
)
def test_parse_workers(sizes: list[int], workers: int) -> None:
    assert parse_cache.parse_workers(sizes) == workers


def test_parse_workers_within_free_memory(
    machine: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Memory:
        available = 3 << 30

    monkeypatch.setattr(psutil, "virtual_memory", lambda: _Memory())
    assert parse_cache.parse_workers([14 * _MB] * 59) == 3


@pytest.mark.usefixtures("machine")
def test_parse_workers_within_container_memory(tmp_path: Path) -> None:
    cgroup = tmp_path / "cgroup fs"
    container = cgroup / "container"
    container.mkdir(parents=True)
    (tmp_path / "cgroup").write_text("0::/container\n")
    encoded_mount = cgroup.as_posix().replace(" ", r"\040")
    (tmp_path / "mountinfo").write_text(
        f"1 0 0:1 / {encoded_mount} rw - cgroup2 cgroup rw\n"
    )
    (container / "memory.max").write_text(str(2 << 30))
    sizes = [25 * _MB] * 10

    (container / "memory.current").write_text(str(512 << 20))
    assert parse_cache.parse_workers(sizes) == 1
    assert parse_cache.worker_processes(sizes) == 1

    (container / "memory.current").write_text(str(1536 << 20))
    assert parse_cache.worker_processes(sizes) == 0

    (container / "memory.stat").write_text(f"inactive_file {1024 << 20}\n")
    assert parse_cache.worker_processes(sizes) == 1


def _one_per_application(sizes: list[int]) -> int:
    return len(sizes)


def _xmls() -> list[bytes]:
    return [path.read_bytes() for path in _APPLICATIONS]


def _sources(
    xmls: list[bytes], reads: list[str] | None = None
) -> list[parse_cache.XmlSource]:
    """``xmls`` as sources for ``fill_cache``; ``reads`` hears "read <index>" of each one read."""

    def reader(index: int) -> Callable[[], bytes]:
        def read() -> bytes:
            if reads is not None:
                reads.append(f"read {index}")
            return xmls[index]

        return read

    return [(len(xml), reader(index)) for index, xml in enumerate(xmls)]


def _cached(xml: bytes, cache_dir: Path) -> bytes:
    return parse_cache._cache_path(xml, detect_version(xml), cache_dir).read_bytes()  # pyright: ignore[reportPrivateUsage]


def _parse_in(entry: bytes) -> object:
    return parse_cache._read_entry(io.BytesIO(entry))  # pyright: ignore[reportPrivateUsage]


def test_workers_parse_into_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parse_cache, "parse_workers", _one_per_application)
    parse_cache.fill_cache(_sources(_xmls()), tmp_path / "parallel")

    for xml in _xmls():
        parsed = parse_cache.cached_to_ir(xml, detect_version(xml), tmp_path / "own")
        # The worker processes wrote the same parse this process makes.
        assert _parse_in(_cached(xml, tmp_path / "parallel")) == parsed


def test_loader_uses_worker_cache_reference_without_reading_xml_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parse_cache, "worker_processes", lambda sizes: int(bool(sizes)))
    source = _FIXTURES / "gira_2gang_button_interface.knxprod"
    read_xml = Archive.read_application_xml
    reads: list[str] = []

    def read(archive: Archive, manufacturer_id: str, app_id: str) -> bytes:
        reads.append(app_id)
        return read_xml(archive, manufacturer_id, app_id)

    monkeypatch.setattr(Archive, "read_application_xml", read)
    members: dict[tuple[str, str], parse_cache.CacheReference] = {}
    registry = load(source, cache_dir=tmp_path, cached_members=members)
    assert list(registry.applications) == ["M-0008_A-7072-21-5CC3-O000A"]
    assert reads == list(registry.applications)

    reads.clear()
    warm = load(source, cache_dir=tmp_path)
    assert list(warm.applications) == list(registry.applications)
    assert reads == list(registry.applications)

    (application,) = members.values()
    application.path.write_bytes(b"invalid")
    reads.clear()
    recovered = load(source, cache_dir=tmp_path)
    assert list(recovered.applications) == list(registry.applications)
    assert reads == list(registry.applications) * 2


def test_small_applications_stay_in_this_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_pool(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("worker processes were started")

    monkeypatch.setattr(parse_cache, "ProcessPoolExecutor", no_pool)
    reads: list[str] = []
    parse_cache.fill_cache(_sources(_xmls(), reads), tmp_path)
    assert list(tmp_path.iterdir()) == []
    # Their sizes alone show that no workers pay off: none of them is read.
    assert reads == []


@pytest.mark.usefixtures("machine")
def test_a_large_cache_hit_does_not_send_a_small_miss_to_a_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xml = _xmls()[0]
    large = xml + b" " * (parse_cache.LONE_WORKER_MIN_BYTES - len(xml))
    parse_cache.cached_to_ir(large, detect_version(large), tmp_path)
    started: list[None] = []

    def no_pool(*_args: object, **_kwargs: object) -> None:
        started.append(None)
        raise AssertionError("worker processes were started")

    monkeypatch.setattr(parse_cache, "ProcessPoolExecutor", no_pool)
    parse_cache.fill_cache(_sources([large, xml]), tmp_path)
    assert started == []


def test_worker_preflight_propagates_a_read_error_without_logging_a_pool_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def bad_member() -> bytes:
        raise OSError("bad ZIP member")

    monkeypatch.setattr(parse_cache, "worker_processes", lambda sizes: int(bool(sizes)))
    with pytest.raises(OSError, match="bad ZIP member"):
        parse_cache.fill_cache([(42, bad_member)], tmp_path)
    assert "parallel application parsing failed" not in caplog.text


class _RecordingFuture(Future[tuple[ApplicationHeader, ...]]):
    """A finished parse that tells when it is waited for."""

    def __init__(self, events: list[str], index: int) -> None:
        super().__init__()
        self._events = events
        self._index = index

    def result(self, timeout: float | None = None) -> tuple[ApplicationHeader, ...]:
        self._events.append(f"wait {self._index}")
        assert self.done()
        return super().result(timeout)


class _RecordingPool:
    """A worker pool that records which XMLs it is handed and when they are waited for."""

    def __init__(self, events: list[str], xmls: list[bytes]) -> None:
        self._events = events
        self._xmls = xmls
        self._futures: list[_RecordingFuture] = []

    def __call__(self, **_kwargs: object) -> _RecordingPool:
        return self

    def __enter__(self) -> _RecordingPool:
        return self

    def __exit__(self, *_args: object) -> None:
        pass

    def submit(self, _fn: object, xml: bytes, _cache_dir: Path) -> _RecordingFuture:
        index = self._xmls.index(xml)
        self._events.append(f"submit {index}")
        future = _RecordingFuture(self._events, index)
        self._futures.append(future)
        # The second worker finishes first. The first one stays busy until the pool feeds the
        # second one another XML.
        if index != 0:
            future.set_result(())
        if index == 2:
            self._futures[0].set_result(())
        return future


def test_only_a_few_xmls_are_handed_over_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each application is read once and handed to a free worker only if it needs parsing."""
    base = _xmls()[0]
    # Ten different applications of falling size (the largest are handed over first).
    xmls = [base + b"<!--" + b"x" * (10 - index) + b"-->" for index in range(10)]
    parse_cache.cached_to_ir(xmls[3], detect_version(xmls[3]), tmp_path)
    events: list[str] = []
    monkeypatch.setattr(
        parse_cache, "ProcessPoolExecutor", _RecordingPool(events, xmls)
    )
    monkeypatch.setattr(parse_cache, "parse_workers", lambda _sizes: 2)
    progress: list[tuple[int, int]] = []

    parse_cache.fill_cache(
        _sources(xmls, events),
        tmp_path,
        progress=lambda done, total: progress.append((done, total)),
    )

    todo = [0, 1, 2, 4, 5, 6, 7, 8, 9]
    assert events[:10] == [f"read {index}" for index in range(10)]
    assert events[10:13] == ["submit 0", "submit 1", "wait 1"]
    assert [event for event in events if event.startswith("read")] == [
        f"read {index}" for index in range(10)
    ]
    assert [event for event in events if event.startswith("submit")] == [
        f"submit {index}" for index in todo
    ]
    pending = 0
    for event in events:
        if event.startswith("wait"):
            pending -= 1
        elif event.startswith("submit"):
            pending += 1
        else:
            assert pending < 2
    assert pending == 0
    assert progress == [(done, 10) for done in range(1, 10)]


def test_duplicate_xmls_share_one_cache_entry_and_both_count_towards_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parse_cache, "worker_processes", lambda sizes: int(bool(sizes)))
    xml = _xmls()[0]
    reads: list[str] = []
    progress: list[tuple[int, int]] = []
    parsed_bytes: list[int] = []

    prepared = parse_cache.fill_cache(
        _sources([xml, xml], reads),
        tmp_path,
        progress=lambda done, total: progress.append((done, total)),
        parsed_bytes=parsed_bytes.append,
    )

    assert reads == ["read 0", "read 1"]
    assert len(prepared.references) == 2
    [reference] = set(prepared.references.values())
    assert reference.load() is not None
    assert progress == [(2, 2)]
    assert parsed_bytes == sorted(parsed_bytes)
    assert parsed_bytes[-1] == 2 * len(xml)


def test_without_workers_the_caller_parses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def no_pool(*_args: object, **_kwargs: object) -> None:
        raise OSError("no processes")

    monkeypatch.setattr(parse_cache, "parse_workers", _one_per_application)
    monkeypatch.setattr(parse_cache, "ProcessPoolExecutor", no_pool)
    parse_cache.fill_cache(_sources(_xmls()), tmp_path)
    assert "parallel application parsing failed" in caplog.text

    for xml in _xmls():
        knx = parse_cache.cached_to_ir(xml, detect_version(xml), tmp_path)
        assert knx.manufacturer_data is not None


@pytest.mark.parametrize("old", ["0", "3"])
def test_entries_of_other_cache_versions_are_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, old: str
) -> None:
    """A parse written by another cache version (another conversion, or 3: pickled as pickle
    does) is never read again: the next parse into the folder removes it, and the parse is made
    anew."""
    monkeypatch.setattr(parse_cache, "_SWEPT", set())
    xml = _xmls()[0]
    version = detect_version(xml)
    stale = parse_cache._cache_path(xml, version, tmp_path).name.replace(  # pyright: ignore[reportPrivateUsage]
        f"ir_{parse_cache.CACHE_VERSION}_", f"ir_{old}_"
    )
    assert stale != parse_cache._cache_path(xml, version, tmp_path).name  # pyright: ignore[reportPrivateUsage]
    (tmp_path / stale).write_bytes(
        pickle.dumps(to_ir(xml, version)) if old == "3" else b"old conversion"
    )
    other = tmp_path / "unrelated.txt"
    other.write_text("kept")

    knx = parse_cache.cached_to_ir(xml, version, tmp_path)

    assert knx.manufacturer_data is not None
    assert not (tmp_path / stale).exists()
    assert other.exists()
    assert _parse_in(_cached(xml, tmp_path)) == knx


def test_partial_entries_of_ended_processes_are_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What a process that was ended while it wrote an entry left behind goes with the next
    parse, what a running one is writing stays."""
    monkeypatch.setattr(parse_cache, "_SWEPT", set())
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    left = tmp_path / f"ir_{parse_cache.CACHE_VERSION}_23_a.pkl.{ended.pid}.tmp"
    written = tmp_path / f"ir_{parse_cache.CACHE_VERSION}_23_b.pkl.{os.getpid()}.tmp"
    left.write_bytes(b"part of an entry")
    written.write_bytes(b"part of an entry")

    xml = _xmls()[0]
    parse_cache.cached_to_ir(xml, detect_version(xml), tmp_path)

    assert not left.exists()
    assert written.exists()


def test_source_lookup_removes_only_the_dangling_alias(tmp_path: Path) -> None:
    xml = _xmls()[0]
    hit = parse_cache.cached_parse(xml, detect_version(xml), tmp_path)
    assert hit.path is not None
    reference = parse_cache.CacheReference(hit.path, hit.version, hit.size)
    reference.remember("old source")
    reference.remember("other source")
    assert parse_cache.cached_for_source("old source", tmp_path) is not None
    assert len(list(tmp_path.glob("src_*.txt"))) == 2

    hit.path.unlink()
    assert parse_cache.cached_for_source("old source", tmp_path) is None
    assert len(list(tmp_path.glob("src_*.txt"))) == 1


def test_a_cache_entry_is_the_parse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The entry written holds the parse, and it is read back without parsing."""
    xml = _xmls()[0]
    version = detect_version(xml)
    knx = parse_cache.cached_to_ir(xml, version, tmp_path)
    assert _parse_in(_cached(xml, tmp_path)) == knx
    assert not list(tmp_path.glob("*.tmp"))

    def no_parse(*_args: object) -> None:
        raise AssertionError("parsed again")

    monkeypatch.setattr(parse_cache, "to_ir", no_parse)
    assert parse_cache.cached_to_ir(xml, version, tmp_path) == knx


@pytest.mark.usefixtures("machine")
@pytest.mark.parametrize(
    ("sizes", "processes"),
    [
        ([1 * _MB] * 9, 0),  # parsed in this process
        ([19 * _MB], 0),
        ([20 * _MB], 1),  # a large application alone: one worker
        ([80 * _MB, 1 * _MB], 1),
        ([2 * _MB] * 10, 3),  # as many as parse_workers
        ([], 0),
    ],
)
def test_worker_processes(sizes: list[int], processes: int) -> None:
    assert parse_cache.worker_processes(sizes) == processes


def test_no_lone_worker_without_the_memory_for_it(
    machine: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Memory:
        available = 512 << 20

    monkeypatch.setattr(psutil, "virtual_memory", lambda: _Memory())
    assert parse_cache.worker_processes([80 * _MB]) == 0


def _running(processes: list[psutil.Process]) -> list[psutil.Process]:
    """Those of ``processes`` that have not ended (a zombie has)."""
    running: list[psutil.Process] = []
    for process in processes:
        with contextlib.suppress(psutil.NoSuchProcess):
            if process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                running.append(process)
    return running


def _wait_until(done: Callable[[], bool], seconds: float) -> bool:
    end = time.monotonic() + seconds
    while not done() and time.monotonic() < end:
        time.sleep(0.05)
    return done()


def test_workers_end_with_a_killed_editor(tmp_path: Path) -> None:
    """Neither a worker that waits for work nor one that parses outlives the process that
    started it, and so the resource tracker of multiprocessing does not either."""
    script = tmp_path / "start.py"
    script.write_text(_IMPORT, encoding="utf-8")
    editor = subprocess.Popen(
        [sys.executable, str(script), str(tmp_path), *map(str, _APPLICATIONS)]
    )
    helpers: list[psutil.Process] = []
    try:
        states = [tmp_path / "parsing", tmp_path / "waiting"]
        started = _wait_until(lambda: all(state.exists() for state in states), 60)
        helpers = psutil.Process(editor.pid).children(recursive=True)
        assert started
        assert len(helpers) >= len(_APPLICATIONS)

        editor.kill()
        editor.wait()

        _wait_until(lambda: not _running(helpers), 60)
        assert _running(helpers) == []
    finally:
        for process in _running(helpers):
            process.kill()
        editor.kill()
        editor.wait()


def test_workers_count_the_bytes_they_parse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parse_cache, "parse_workers", _one_per_application)
    xmls = _xmls()
    heard: list[int] = []
    parse_cache.fill_cache(_sources(xmls), tmp_path, parsed_bytes=heard.append)
    assert heard[-1] == sum(len(xml) for xml in xmls)
    assert heard == sorted(heard)


def test_worker_progress_excludes_existing_cache_hits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parse_cache, "parse_workers", _one_per_application)
    xmls = _xmls()
    parse_cache.cached_to_ir(xmls[0], detect_version(xmls[0]), tmp_path)
    heard: list[int] = []
    parse_cache.fill_cache(_sources(xmls), tmp_path, parsed_bytes=heard.append)
    assert heard == sorted(heard)
    assert heard[-1] == sum(len(xml) for xml in xmls[1:])


def test_a_parse_tells_how_far_it_has_got(tmp_path: Path) -> None:
    """Reading the XML counts for READ_SHARE of its bytes, converting it up to CONVERTED_SHARE,
    storing it the rest; a parse read back from the cache is done at once."""
    from xknxeditor.namespaces import parse_progress

    xml = _xmls()[0]
    size = len(xml)
    heard: list[int] = []
    with parse_progress(heard.append):
        parse_cache.cached_parse(xml, detect_version(xml), tmp_path)
    assert heard[-2:] == [int(size * parse_cache.CONVERTED_SHARE), size]
    assert all(0 < position <= size * parse_cache.READ_SHARE for position in heard[:-2])
    assert heard == sorted(heard)

    heard.clear()
    with parse_progress(heard.append):
        parse_cache.cached_parse(xml, detect_version(xml), tmp_path)
    assert heard == [size]


_posix = pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such modes")


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


@_posix
@pytest.mark.parametrize("shared", ["entry", "folder"])
def test_an_entry_others_may_write_is_parsed_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shared: str
) -> None:
    cache = tmp_path / "cache"
    xml, other_xml = (path.read_bytes() for path in _APPLICATIONS[:2])
    version = detect_version(xml)
    hit = parse_cache.cached_parse(xml, version, cache)
    other = parse_cache.cached_parse(
        other_xml, detect_version(other_xml), tmp_path / "other"
    )
    assert hit.path is not None
    assert other.path is not None
    assert other.knx != hit.knx
    reference = parse_cache.CacheReference(hit.path, version, len(xml))
    reference.remember("source")
    # A complete entry, but of another application.
    hit.path.write_bytes(other.path.read_bytes())
    (hit.path if shared == "entry" else cache).chmod(0o777)
    read: list[IO[bytes]] = []
    read_entry = parse_cache._read_entry  # pyright: ignore[reportPrivateUsage]

    def note(file: IO[bytes]) -> Any:
        read.append(file)
        return read_entry(file)

    monkeypatch.setattr(parse_cache, "_read_entry", note)

    assert reference.load() is None
    assert parse_cache.cached_for_source("source", cache) is None
    assert parse_cache.cached_parse(xml, version, cache).knx == hit.knx
    assert not read

    # The new entry is private, so it is read.
    assert (_mode(cache), _mode(hit.path)) == (0o700, 0o600)
    again = reference.load()
    assert again is not None
    assert again.knx == hit.knx
    assert len(read) == 1


@_posix
@pytest.mark.parametrize("linked", [False, True])
def test_a_folder_others_may_write_is_replaced_by_an_empty_one(
    tmp_path: Path, linked: bool
) -> None:
    kept = tmp_path / "kept"
    kept.write_text("kept")
    parent = tmp_path / "caches"
    folder = parent / "cache"
    (folder / "sub").mkdir(parents=True)
    (folder / "sub" / "file").touch()
    (folder / "link").symlink_to(kept)
    folder.chmod(0o770)
    cache = folder
    if linked:
        cache = tmp_path / "linked"
        cache.symlink_to(folder)
    xml = _APPLICATIONS[0].read_bytes()

    hit = parse_cache.cached_parse(xml, detect_version(xml), cache)

    assert hit.path is not None
    assert [path.name for path in folder.iterdir()] == [hit.path.name]
    assert _mode(folder) == 0o700
    assert cache.is_symlink() == linked
    assert list(parent.iterdir()) == [folder]  # nothing left beside it
    assert kept.read_text() == "kept"


@_posix
def test_a_folder_others_may_only_read_is_closed_and_kept(tmp_path: Path) -> None:
    xml = _APPLICATIONS[0].read_bytes()
    version = detect_version(xml)
    hit = parse_cache.cached_parse(xml, version, tmp_path)
    assert hit.path is not None
    written = hit.path.stat().st_mtime_ns
    tmp_path.chmod(0o755)

    assert parse_cache.cached_parse(xml, version, tmp_path).knx == hit.knx
    assert _mode(tmp_path) == 0o700
    assert hit.path.stat().st_mtime_ns == written


@_posix
def test_a_folder_that_can_not_be_closed_to_readers_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    xml = _APPLICATIONS[0].read_bytes()
    tmp_path.chmod(0o755)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("no permissions here")

    monkeypatch.setattr(Path, "chmod", refuse)
    hit = parse_cache.cached_parse(xml, detect_version(xml), tmp_path)
    assert hit.path is not None
    assert hit.path.exists()
    assert not [r for r in caplog.records if r.levelname == "WARNING"]


@_posix
@pytest.mark.parametrize("failing", ["mkdtemp", "rename", "permissions"])
def test_a_folder_that_can_not_be_made_private_is_logged_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failing: str,
) -> None:
    xml = _APPLICATIONS[0].read_bytes()
    version = detect_version(xml)
    cache = tmp_path / "cache"
    kept = parse_cache.cached_parse(xml, version, cache)
    assert kept.path is not None
    cache.chmod(0o777)
    replaced: list[Path] = []

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("refused")

    def replace(folder: Path) -> None:  # on a drive where every folder has these modes
        replaced.append(folder)

    if failing == "mkdtemp":
        monkeypatch.setattr(parse_cache.tempfile, "mkdtemp", refuse)
    elif failing == "rename":
        monkeypatch.setattr(Path, "rename", refuse)
    else:
        monkeypatch.setattr(parse_cache, "_replace_folder", replace)

    for _ in range(2):
        hit = parse_cache.cached_parse(xml, version, cache)
        assert hit.path is None
        assert hit.knx == kept.knx
    parse_cache.CacheReference(kept.path, version, len(xml)).remember("source")
    assert list(cache.iterdir()) == [kept.path]
    assert list(tmp_path.iterdir()) == [cache]
    (warning,) = [r for r in caplog.records if r.levelname == "WARNING"]
    assert str(cache) in warning.getMessage()
    assert ("refused" in warning.getMessage()) == (failing != "permissions")
    assert len(replaced) == (failing == "permissions")


def test_windows_keeps_the_access_rights_a_folder_inherits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "parent" / "cache"
    modes: list[int] = []
    mkdir = Path.mkdir

    def note(
        self: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False
    ) -> None:
        modes.append(mode)
        mkdir(self, mode, parents, exist_ok)

    monkeypatch.setattr(Path, "mkdir", note)
    monkeypatch.setattr(sys, "platform", "win32")
    assert parse_cache._private_folder(cache)  # pyright: ignore[reportPrivateUsage]
    assert cache.is_dir()
    assert set(modes) == {0o777}


@_posix
def test_noting_a_source_makes_the_folder_private(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    entry = cache / f"ir_{parse_cache.CACHE_VERSION}_20_abc.pkl"
    before = os.umask(0)
    try:
        parse_cache.CacheReference(entry, "20", 1).remember("source")
    finally:
        os.umask(before)
    assert _mode(cache) == 0o700
    assert len(list(cache.iterdir())) == 1


@_posix
def test_the_cache_is_private_whatever_the_umask(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    old_cache = tmp_path / "old cache"
    old_cache.mkdir()
    old_cache.chmod(0o777)
    xml = _APPLICATIONS[0].read_bytes()
    version = detect_version(xml)
    before = os.umask(0)
    try:
        hits = [
            parse_cache.cached_parse(xml, version, folder)
            for folder in (cache, old_cache)
        ]
    finally:
        os.umask(before)
    assert (_mode(cache), _mode(old_cache)) == (0o700, 0o700)
    for hit in hits:
        assert hit.path is not None
        assert _mode(hit.path) == 0o600
        reference = parse_cache.CacheReference(hit.path, version, len(xml))
        assert reference.load() is not None


@_posix
def test_a_cache_folder_of_another_user_is_not_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    xml = _APPLICATIONS[0].read_bytes()
    version = detect_version(xml)
    kept = parse_cache.cached_parse(xml, version, tmp_path)
    assert kept.path is not None
    user = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: user + 1)

    assert parse_cache.CacheReference(kept.path, version, len(xml)).load() is None
    for _ in range(2):
        hit = parse_cache.cached_parse(xml, version, tmp_path)
        assert hit.path is None
        assert hit.knx == kept.knx
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert str(tmp_path) in warnings[0].getMessage()
