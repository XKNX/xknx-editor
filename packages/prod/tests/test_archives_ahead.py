"""Parsing the applications of several product archives at the same time, before each is loaded."""

from __future__ import annotations

import io
import multiprocessing
import threading
import zipfile
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from packages.prod.tests.loader_support import MASTER, application_xmls
from xknxeditor.prod import parse_cache
from xknxeditor.prod.archive import Archive
from xknxeditor.prod.errors import ImportCancelled
from xknxeditor.prod.loader import (
    ArchiveApplications,
    archive_applications,
    load,
    parse_archives_ahead,
)


@pytest.fixture(autouse=True)
def _two_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two helper processes, also for applications as small as these."""
    monkeypatch.setattr(parse_cache, "PARALLEL_MIN_BYTES", 1)
    monkeypatch.setattr(parse_cache, "BYTES_PER_WORKER", 1)
    monkeypatch.setattr(parse_cache, "usable_cpu_count", lambda: 3)
    monkeypatch.setattr(parse_cache, "available_memory", lambda: 8 << 30)


def _archive(app_id: str, xml: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("knx_master.xml", MASTER)
        archive.writestr(f"M-00FA/{app_id}.xml", xml)
    return buffer.getvalue()


def _none_known(_app_id: str) -> bool:
    return False


def _files() -> list[bytes]:
    return [_archive(app_id, xml) for app_id, xml in application_xmls().items()]


def _applications(
    contents: list[bytes], known: Callable[[str], bool] = _none_known
) -> list[ArchiveApplications]:
    return [archive_applications(partial(Archive, c), known) for c in contents]


def test_each_archive_gets_what_was_parsed_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    contents = _files()
    shares: list[float] = []
    parsed = parse_archives_ahead(
        _applications(contents), tmp_path, parsed_share=shares.append
    )
    assert [list(p) for p in parsed] == [
        [("M-00FA", app_id)] for app_id in application_xmls()
    ]
    assert shares == sorted(shares) and shares[-1] == 1.0

    def unexpected(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("read again")

    kept = [load(content) for content in contents]
    monkeypatch.setattr(Archive, "read_application_xml", unexpected)
    for content, of_file, expected in zip(contents, parsed, kept, strict=True):
        registry = load(content, cache_dir=tmp_path, parsed=of_file)
        assert {i: a.facts for i, a in registry.applications.items()} == {
            i: a.facts for i, a in expected.applications.items()
        }


@pytest.mark.parametrize("damage", ["no XML", "cannot be parsed", "checksum"])
def test_a_damaged_application_does_not_keep_the_others_from_being_parsed(
    tmp_path: Path, damage: str
) -> None:
    contents = _files()
    app_id, xml = list(application_xmls().items())[1]
    if damage == "no XML":
        contents[1] = _archive(app_id, b"nothing")
    elif damage == "cannot be parsed":
        contents[1] = _archive(app_id, xml[: len(xml) // 2])
    else:
        contents[1] = contents[1].replace(xml[-40:], xml[-40:].swapcase())
    parsed = parse_archives_ahead(_applications(contents), tmp_path)
    if damage != "cannot be parsed":  # a cut XML may still be healed
        assert parsed[1] == {}
    assert all(len(parsed[i]) == 1 for i in (0, 2, 3))


def test_a_file_that_goes_away_meanwhile_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    applications = _applications(_files())
    first = next(iter(applications[0].sizes))
    # Read once to look for it in the cache, and again for the helper process.
    monkeypatch.setattr(parse_cache, "LONE_WORKER_MIN_BYTES", 0)
    reads: list[object] = []
    read = ArchiveApplications.read

    def reading(self: ArchiveApplications, member: tuple[str, str]) -> bytes:
        reads.append(member)
        if member == first and reads.count(member) == 2:
            raise FileNotFoundError(member[1])
        return read(self, member)

    monkeypatch.setattr(ArchiveApplications, "read", reading)
    parsed = parse_archives_ahead(applications, tmp_path)
    assert reads.count(first) == 2
    assert [len(p) for p in parsed] == [0, 1, 1, 1]


def test_known_applications_are_not_read(tmp_path: Path) -> None:
    known = next(iter(application_xmls()))
    applications = _applications(_files(), lambda app_id: app_id == known)
    assert [len(a.sizes) for a in applications] == [0, 1, 1, 1]
    assert [len(p) for p in parse_archives_ahead(applications, tmp_path)] == [
        0,
        1,
        1,
        1,
    ]


@pytest.mark.parametrize("lacking", ["cores", "memory"])
def test_with_one_core_or_little_memory_nothing_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lacking: str
) -> None:
    if lacking == "cores":
        monkeypatch.setattr(parse_cache, "usable_cpu_count", lambda: 1)
    else:
        monkeypatch.setattr(parse_cache, "available_memory", lambda: 1 << 30)
    applications = _applications(_files())

    def unexpected(*_args: Any) -> Any:
        raise AssertionError("read")

    monkeypatch.setattr(Archive, "read_application_xml", unexpected)
    assert parse_archives_ahead(applications, tmp_path) == [{}] * 4
    assert list(tmp_path.iterdir()) == []


def test_cancel_ends_the_helper_processes_and_leaves_nothing_half_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cancel = threading.Event()
    before = set(multiprocessing.active_children())
    workers: set[Any] = set()

    def wait(*_args: Any, **_kwargs: Any) -> tuple[set[Any], set[Any]]:
        # Both are at work: one was in the middle of writing its entry.
        workers.update(set(multiprocessing.active_children()) - before)
        for worker in workers:
            (tmp_path / f"ir_1_x.pkl.{worker.pid}.tmp").write_bytes(b"half")
        cancel.set()
        return set(), set()

    monkeypatch.setattr(parse_cache, "wait", wait)
    with pytest.raises(ImportCancelled):
        parse_archives_ahead(_applications(_files()), tmp_path, cancel=cancel)
    assert len(workers) == 2
    assert not any(worker.is_alive() for worker in workers)
    assert list(tmp_path.glob("*.tmp")) == []
