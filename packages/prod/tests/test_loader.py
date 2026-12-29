"""Loading a product with several application programs: one application at a time, and the same
registry with the parse cache as without it."""

from __future__ import annotations

import gc
import io
import re
import zipfile
from collections.abc import Callable
from concurrent.futures import Future, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.namespaces.intermediate.knx import Knx
from xknxeditor.prod import application as application_module
from xknxeditor.prod import parse_application_xml, parse_cache
from xknxeditor.prod.archive import Archive
from xknxeditor.prod.errors import ArchiveError
from xknxeditor.prod.loader import load, parse_ahead
from xknxeditor.prod.parser_v2.dynamic import DynamicTreeBuilder
from xknxeditor.prod.registry import ApplicationFacts

_FIXTURES = Path(__file__).parent / "fixtures"
# Hand-made application programs of manufacturer M-00FA, each with its own id.
_APPLICATIONS = ("allocator", "calculations", "activation", "download_invisible")
_MASTER = b"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/23">
  <MasterData Id="MD-1" Version="1" Signature="QUJD">
    <Manufacturers>
      <Manufacturer Id="M-00FA" KnxManufacturerId="250" Name="Test" DefaultLanguage="en-US" />
    </Manufacturers>
  </MasterData>
</KNX>"""


def _application_id(xml: bytes) -> str:
    match = re.search(rb'<ApplicationProgram Id="([^"]+)"', xml)
    assert match is not None
    return match.group(1).decode()


def _xmls() -> dict[str, bytes]:
    """The application XMLs of the product, by application id."""
    xmls = [
        (_FIXTURES / f"{name}_application.xml").read_bytes() for name in _APPLICATIONS
    ]
    return {_application_id(xml): xml for xml in xmls}


def _product() -> bytes:
    """A product of only application programs (a manufacturer without hardware)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("knx_master.xml", _MASTER)
        for app_id, xml in _xmls().items():
            archive.writestr(f"M-00FA/{app_id}.xml", xml)
    return buffer.getvalue()


def _held() -> int:
    """How many parsed application XMLs are in memory."""
    return sum(
        1
        for item in gc.get_objects()
        if isinstance(item, Knx) and item.manufacturer_data is not None
    )


def test_the_archive_lists_its_applications_without_reading_them() -> None:
    xmls = _xmls()
    with Archive(_product()) as archive:
        assert archive.application_ids("M-00FA") == sorted(xmls)
        for app_id, xml in xmls.items():
            assert archive.application_xml_size("M-00FA", app_id) == len(xml)
            assert archive.read_application_xml("M-00FA", app_id) == xml
        assert archive.get_application_xmls("M-00FA") == dict(sorted(xmls.items()))
        with pytest.raises(ArchiveError):
            archive.read_application_xml("M-00FA", "M-00FA_A-FFFF-FF-0000")


def test_applications_are_read_and_parsed_one_at_a_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each application XML is read right before it is parsed, and when the next one is parsed,
    neither the previous XML's parse is in memory any more nor is it kept in the registry."""
    events: list[str] = []
    read = Archive.read_application_xml
    to_ir = parse_cache.to_ir

    def reading(archive: Archive, manufacturer_id: str, app_id: str) -> bytes:
        events.append(f"read {app_id}")
        return read(archive, manufacturer_id, app_id)

    def parsing(xml: bytes, version: str) -> Knx:
        if b"<ApplicationProgram " in xml:  # not the master data
            events.append(f"parse {_application_id(xml)} beside {_held() - before}")
        return to_ir(xml, version)

    content = _product()
    gc.collect()
    before = _held()
    monkeypatch.setattr(Archive, "read_application_xml", reading)
    monkeypatch.setattr(parse_cache, "to_ir", parsing)
    registry = load(content, cache_dir=tmp_path)

    assert events == [
        step
        for app_id in sorted(_xmls())
        for step in (f"read {app_id}", f"parse {app_id} beside 0")
    ]
    assert list(registry.applications) == sorted(_xmls())
    assert not any(app.loaded for app in registry.applications.values())
    assert _held() == before


def test_with_the_cache_the_registry_is_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A load through the parse cache knows the same applications and facts as one that keeps
    every parsed program; each program is read back from the cache when it is used."""
    content = _product()
    kept = load(content)
    progress: list[tuple[int, int]] = []
    cached = load(
        content,
        cache_dir=tmp_path,
        progress=lambda done, total: progress.append((done, total)),
    )
    assert progress == [(1, 4), (2, 4), (3, 4), (4, 4)]
    assert list(cached.applications) == list(kept.applications) == sorted(_xmls())
    assert cached.applications["M-00FA_A-0001-01-0000"].facts == ApplicationFacts(
        application_number=1,
        application_version=1,
        mask_version="MV-07B0",
        is_secure_enabled=False,
    )

    def no_parse(*_args: object) -> None:
        raise AssertionError("parsed again")

    monkeypatch.setattr(parse_cache, "to_ir", no_parse)
    for app_id, app in cached.applications.items():
        original = kept.applications[app_id]
        assert not app.loaded
        assert (app.name, app.version, app.manufacturer_id) == (
            original.name,
            original.version,
            original.manufacturer_id,
        )
        assert app.facts == ApplicationFacts.from_program(original.program)
        assert not app.loaded
        assert app.program == original.program


@pytest.mark.parametrize("tree_code", [None, "code A"])
def test_applications_parsed_by_workers_are_not_loaded_here(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tree_code: str | None
) -> None:
    """A worker process reports what the registry needs of an application: this process neither
    parses nor loads it until it is used, and its cache entry has the evaluation tree already."""
    content = _product()
    kept = load(content)
    monkeypatch.setattr(parse_cache, "worker_processes", lambda sizes: int(bool(sizes)))
    monkeypatch.setattr(parse_cache, "_tree_code", [tree_code])
    monkeypatch.setattr(application_module, "_memory", {})
    loaded: list[Path] = []
    built: list[str] = []
    original_load = parse_cache.CacheReference.load
    build = DynamicTreeBuilder.__init__

    def load_reference(
        ref: parse_cache.CacheReference,
        *,
        before_load: Callable[[int], None] | None = None,
    ) -> parse_cache.CacheHit | None:
        loaded.append(ref.path)
        return original_load(ref, before_load=before_load)

    to_ir = parse_cache.to_ir

    def master_only(xml: bytes, version: str) -> Knx:
        assert b"<ApplicationProgram " not in xml, "parsed in this process"
        return to_ir(xml, version)

    def counted(self: DynamicTreeBuilder, app: Any) -> None:
        built.append(app.id)
        build(self, app)

    monkeypatch.setattr(parse_cache.CacheReference, "load", load_reference)
    monkeypatch.setattr(parse_cache, "to_ir", master_only)
    monkeypatch.setattr(DynamicTreeBuilder, "__init__", counted)
    members: dict[tuple[str, str], parse_cache.CacheReference] = {}
    registry = load(content, cache_dir=tmp_path, cached_members=members)

    assert loaded == []
    assert list(registry.applications) == list(kept.applications)
    assert list(members) == [("M-00FA", app_id) for app_id in kept.applications]
    for app_id, app in registry.applications.items():
        original = kept.applications[app_id]
        assert (app.name, app.version, app.manufacturer_id, app.facts) == (
            original.name,
            original.version,
            original.manufacturer_id,
            original.facts,
        )
        size = len(_xmls()[app_id])
        assert members["M-00FA", app_id].size == size
        entry = members["M-00FA", app_id].path
        octets = size if tree_code is None else entry.stat().st_size
        assert application_module._memory[app_id] == octets * 5  # pyright: ignore[reportPrivateUsage]
        assert app.program == original.program
        hit = original_load(members["M-00FA", app_id])
        assert hit is not None
        assert (hit.trees is not None) == (tree_code is not None)
    assert len(loaded) == len(kept.applications)
    assert built == []


def test_applications_parsed_ahead_are_not_read_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = _product()
    kept = load(content)
    monkeypatch.setattr(parse_cache, "worker_processes", lambda sizes: int(bool(sizes)))
    ahead: list[tuple[int, int]] = []
    shares: list[float] = []
    parsed = parse_ahead(
        content,
        tmp_path,
        progress=lambda done, total: ahead.append((done, total)),
        parsed_share=shares.append,
    )
    assert set(parsed) == {("M-00FA", app_id) for app_id in kept.applications}
    assert ahead[-1] == (4, 4)
    assert shares[-1] == 1.0

    def unexpected(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("read again")

    monkeypatch.setattr(Archive, "read_application_xml", unexpected)
    monkeypatch.setattr(parse_cache.CacheReference, "load", unexpected)
    members: dict[tuple[str, str], parse_cache.CacheReference] = {}
    registry = load(content, cache_dir=tmp_path, cached_members=members, parsed=parsed)
    assert list(registry.applications) == list(kept.applications)
    assert set(members) == set(parsed)
    for app_id, app in registry.applications.items():
        assert app.facts == kept.applications[app_id].facts


def test_what_was_not_parsed_ahead_is_parsed_by_the_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = _product()
    kept = load(content)
    monkeypatch.setattr(parse_cache, "worker_processes", lambda sizes: int(bool(sizes)))
    parsed = parse_ahead(content, tmp_path / "ahead")
    left = sorted(parsed)[:2]
    parsed = {member: parsed[member] for member in left}
    progress: list[tuple[int, int]] = []
    shares: list[float] = []
    registry = load(
        content,
        cache_dir=tmp_path / "cache",
        progress=lambda done, total: progress.append((done, total)),
        parsed_share=shares.append,
        parsed=parsed,
    )
    # Those parsed ahead count as done.
    assert progress == [(3, 4), (4, 4)]
    assert shares == sorted(shares)
    assert shares[-1] == 1.0
    assert list(registry.applications) == list(kept.applications)


def test_what_was_parsed_of_another_file_is_not_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file was replaced meanwhile by one with other content under the same names."""
    monkeypatch.setattr(parse_cache, "worker_processes", lambda sizes: int(bool(sizes)))
    parsed = parse_ahead(_product(), tmp_path)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("knx_master.xml", _MASTER)
        for app_id, xml in _xmls().items():
            archive.writestr(
                f"M-00FA/{app_id}.xml", xml.replace(b'Name="Calc"', b'Name="Other"')
            )
    registry = load(buffer.getvalue(), cache_dir=tmp_path, parsed=parsed)
    assert registry.applications["M-00FA_A-0001-01-0000"].name == "Other"


def test_without_helper_processes_nothing_is_parsed_ahead(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In this process it would only take turns with what it is to overlap with."""
    monkeypatch.setattr(parse_cache, "worker_processes", lambda _sizes: 0)
    assert parse_ahead(_product(), tmp_path) == {}
    assert list(tmp_path.iterdir()) == []


def test_applications_of_a_failed_worker_are_parsed_here(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When a worker process fails midway, the applications the others parsed and those left for
    this process give the same registry as a load without workers."""
    content = _product()
    kept = load(content)

    class FailingPool(ProcessPoolExecutor):
        submitted = 0

        def submit(self, *args: Any, **kwargs: Any) -> Future[Any]:
            self.submitted += 1
            if self.submitted != 2:
                return super().submit(*args, **kwargs)
            failed: Future[Any] = Future()
            failed.set_exception(BrokenProcessPool("killed"))
            return failed

    monkeypatch.setattr(parse_cache, "worker_processes", lambda sizes: int(bool(sizes)))
    monkeypatch.setattr(parse_cache, "ProcessPoolExecutor", FailingPool)
    parsed: list[str] = []
    to_ir = parse_cache.to_ir

    def parsing(xml: bytes, version: str) -> Knx:
        if b"<ApplicationProgram " in xml:  # not the master data
            parsed.append(_application_id(xml))
        return to_ir(xml, version)

    monkeypatch.setattr(parse_cache, "to_ir", parsing)
    progress: list[tuple[int, int]] = []
    members: dict[tuple[str, str], parse_cache.CacheReference] = {}
    registry = load(
        content,
        cache_dir=tmp_path,
        progress=lambda done, total: progress.append((done, total)),
        cached_members=members,
    )

    assert len(parsed) == 3  # all but the one a worker parsed before
    assert progress == [(1, 4), (2, 4), (3, 4), (4, 4)]
    assert list(registry.applications) == list(kept.applications)
    assert list(members) == [("M-00FA", app_id) for app_id in kept.applications]
    for app_id, app in registry.applications.items():
        assert app.facts == kept.applications[app_id].facts
        assert app.program == kept.applications[app_id].program


def test_a_second_load_reuses_the_master_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = _product()
    first = load(content, cache_dir=tmp_path)

    def no_parse(*_args: object) -> None:
        raise AssertionError("parsed again")

    monkeypatch.setattr(parse_cache, "to_ir", no_parse)
    again = load(content, cache_dir=tmp_path)
    assert (
        again.master.manufacturers == first.master.manufacturers == {"M-00FA": "Test"}
    )


def test_warm_progress_follows_loading_cached_applications(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parse_cache, "worker_processes", lambda sizes: int(bool(sizes)))
    content = _product()
    load(content, cache_dir=tmp_path)
    progress: list[tuple[int, int]] = []
    shares: list[float] = []
    loaded = 0
    original_load = parse_cache.CacheReference.load

    def load_reference(
        ref: parse_cache.CacheReference,
        *,
        before_load: Callable[[int], None] | None = None,
    ) -> parse_cache.CacheHit | None:
        nonlocal loaded
        if ref.size == len(_MASTER):
            return original_load(ref, before_load=before_load)
        assert progress == [(i, 4) for i in range(1, loaded + 1)]
        assert len(shares) == loaded
        assert not shares or shares[-1] < 1
        hit = original_load(ref, before_load=before_load)
        loaded += 1
        return hit

    monkeypatch.setattr(parse_cache.CacheReference, "load", load_reference)
    registry = load(
        content,
        cache_dir=tmp_path,
        progress=lambda n, total: progress.append((n, total)),
        parsed_share=shares.append,
    )
    assert progress == [(1, 4), (2, 4), (3, 4), (4, 4)]
    assert loaded == len(shares) == 4
    assert shares == sorted(set(shares))
    assert shares[-1] == 1
    assert list(registry.applications) == sorted(_xmls())


def test_a_missing_cache_entry_is_parsed_again(tmp_path: Path) -> None:
    content = _product()
    registry = load(content, cache_dir=tmp_path)
    for entry in tmp_path.glob("ir_*.pkl"):
        entry.unlink()
    app = registry.applications["M-00FA_A-0002-01-0000"]
    assert app.program.id == "M-00FA_A-0002-01-0000"
    assert len(list(tmp_path.glob("ir_*.pkl"))) == 1


def _sizes() -> list[int]:
    return [len(xml) for _app_id, xml in sorted(_xmls().items())]


def test_the_parsed_share_follows_the_xml_parsed() -> None:
    """In this process: the share rises while each application XML is parsed, ends at 1, and
    the applications are counted by their size."""
    shares: list[float] = []
    load(_product(), parsed_share=shares.append)
    assert shares == sorted(set(shares))
    assert shares[-1] == 1.0
    total = sum(_sizes())
    ends = [sum(_sizes()[: count + 1]) / total for count in range(len(_sizes()))]
    assert all(end in shares for end in ends)


def test_the_parsed_share_of_a_lone_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An application parsed in a worker process is counted there and heard here."""
    monkeypatch.setattr(parse_cache, "LONE_WORKER_MIN_BYTES", 1)
    # The worker starts only when the free memory holds it: the test's own amount, not the
    # machine's (a loaded machine has less than one worker's share free at times).
    monkeypatch.setattr(parse_cache, "available_memory", lambda: 32 << 30)
    started: list[int] = []
    real_pool = parse_cache.ProcessPoolExecutor

    def pool(**kwargs: object) -> object:
        started.append(int(kwargs["max_workers"]))  # type: ignore[call-overload]
        return real_pool(**kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(parse_cache, "ProcessPoolExecutor", pool)
    shares: list[float] = []
    registry = load(_product(), cache_dir=tmp_path, parsed_share=shares.append)
    assert started == [1]
    assert shares[-1] == 1.0
    assert shares == sorted(set(shares))
    assert list(registry.applications) == sorted(_xmls())
    # One per application and one for the shared master data.
    assert len(list(tmp_path.glob("ir_*.pkl"))) == len(_xmls()) + 1


@pytest.mark.parametrize(
    "fixture", sorted(_FIXTURES.iterdir()), ids=lambda path: path.name
)
def test_facts_survive_eviction(fixture: Path) -> None:
    if fixture.suffix == ".knxprod":
        apps = list(load(fixture).applications.values())
    else:
        xml = fixture.read_bytes()
        apps = parse_application_xml(xml, _application_id(xml).split("_", 1)[0])
    assert apps
    for app in apps:
        program = app.program
        expected = ApplicationFacts(
            program.application_number,
            program.application_version,
            program.mask_version,
            program.is_secure_enabled,
            program.additional_addresses_count,
            tuple(program.replaces_versions),
            program.context_help_file,
            program.icon_file,
            program.max_security_group_key_table_entries,
            program.max_security_individual_address_entries,
        )

        def unexpected_reload() -> None:
            pytest.fail("facts must survive unloading the program")

        app.set_reloader(unexpected_reload)
        app.unload()
        assert app.facts == expected
        assert not app.loaded
