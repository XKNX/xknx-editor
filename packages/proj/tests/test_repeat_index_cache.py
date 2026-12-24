"""An export keeps the repeat indexes of a program for the next one, by the program's content."""

import threading
import zipfile
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService, export_knxproj
from xknxeditor.proj.core import knxproj_export
from xknxeditor.proj.core.knxproj_export import ExportCancelled, module_repeat_indexes
from xknxeditor.proj.core.repeat_index_cache import RepeatIndexCache

APPS = ("M-0083_A-0001-10-AAAA", "M-0083_A-0002-10-BBBB", "M-00FA_A-0003-10-CCCC")


def _program(app: str, schema: str = "20", *, blocks: int = 1) -> bytes:
    """A program with a module in a repeat and a submodule, after ``blocks`` other elements."""
    before = "".join(f'<ParameterBlock Id="{app}_PB-{n}"/>' for n in range(blocks))
    return (
        f'<KNX xmlns="http://knx.org/xml/project/{schema}"><ManufacturerData>'
        f'<Manufacturer RefId="{app[:6]}"><ApplicationPrograms>'
        f'<ApplicationProgram Id="{app}"><ModuleDefs><ModuleDef Id="{app}_MD-1"><Dynamic>'
        f'<Module Id="{app}_MD-1_SM-1_M-1" RefId="{app}_MD-2"/></Dynamic></ModuleDef>'
        f"</ModuleDefs><Dynamic>{before}"
        f'<Repeat Id="{app}_X-1" Count="2"><Module Id="{app}_MD-1_M-1" RefId="{app}_MD-1"/>'
        "</Repeat></Dynamic></ApplicationProgram></ApplicationPrograms></Manufacturer>"
        "</ManufacturerData></KNX>"
    ).encode()


def _members(schema: str = "20", *, blocks: int = 1) -> dict[str, bytes]:
    return {
        f"{app[:6]}/{app}.xml": _program(app, schema, blocks=blocks) for app in APPS
    }


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project with two devices of each program."""
    path = tmp_path / "project.xknx"
    service = ProjectService()
    pid = service.create(path, "P-0A0B")
    service.create_line(pid, service.create_area(pid, 0, 2, "A"), 1, "L")
    segment = next(
        line.segments[0].id
        for area in service.topology(pid, 0).areas
        for line in area.lines
        if area.address == 2 and line.address == 1
    )
    for number in range(2 * len(APPS)):
        app = APPS[number % len(APPS)]
        service.add_device(
            pid,
            segment,
            f"{app[:6]}_H-1_P-1",
            address=number + 1,
            hardware2program_ref_id=f"{app[:6]}_H-1_HP-1",
            application_program_ref_id=app,
            module_instances=[
                (f"{app}_{instance}", f"{app}_{definition}")
                for instance, definition in (
                    ("MD-1_M-1_MI-1", "MD-1"),
                    ("MD-1_M-1_MI-2", "MD-1"),
                    ("MD-1_M-1_MI-2_SM-1_M-1_MI-2-1", "MD-2"),
                )
            ],
        )
    service.close(pid)
    return path


@pytest.fixture(autouse=True)
def kept() -> Iterator[RepeatIndexCache]:
    cache = knxproj_export.repeat_index_cache
    cache.clear()
    yield cache
    cache.clear()


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """The programs whose XML was read for their repeat indexes."""
    read: list[bytes] = []

    def counted(app_xml: bytes) -> dict[str, str]:
        read.append(app_xml)
        return module_repeat_indexes(app_xml)

    monkeypatch.setattr(knxproj_export, "module_repeat_indexes", counted)
    return read


def _export(
    source: Path,
    members: Mapping[str, bytes],
    monkeypatch: pytest.MonkeyPatch,
    *,
    schema: str = "20",
    password: str | None = None,
) -> dict[str, bytes]:
    """The files of the archive, those of its project folder before they are encrypted."""
    files: dict[str, bytes] = {}
    protect = knxproj_export.protect_project_folder

    def recorded(members: dict[str, bytes], pid: str, password: str) -> None:
        files.update(members)
        protect(members, pid, password)

    dest = source.with_name("out.knxproj")
    with monkeypatch.context() as patch:
        patch.setattr(knxproj_export, "protect_project_folder", recorded)
        export_knxproj(
            source, dest, schema=schema, extra_files=members, password=password
        )
    if password is None:
        with zipfile.ZipFile(dest) as archive:
            files = {name: archive.read(name) for name in archive.namelist()}
    return files


def test_a_second_export_reads_no_program_again(
    project: Path, reads: list[bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _export(project, _members(), monkeypatch)
    assert sorted(reads) == sorted(_members().values())
    reads.clear()

    assert _export(project, _members(), monkeypatch) == first
    assert reads == []
    installation = first["P-0A0B/0.xml"].decode()
    # Place 0 is the Dynamic itself, 1 the block, 2 the repeat and 3 its module.
    assert installation.count('RepeatIndex="2x1 3x1"') == 2 * len(APPS)
    assert installation.count('RepeatIndex="2x2 3x1"') == 2 * len(APPS)
    assert installation.count('RepeatIndex="2x2 3x1 1x1"') == 2 * len(APPS)


@pytest.mark.parametrize("password", [None, "geheim"])
@pytest.mark.parametrize("schema", ["14", "20", "22", "23"])
def test_every_file_is_the_same_as_without_kept_indexes(
    project: Path,
    kept: RepeatIndexCache,
    reads: list[bytes],
    monkeypatch: pytest.MonkeyPatch,
    schema: str,
    password: str | None,
) -> None:
    if password is not None:
        service = ProjectService()
        service.set_project_password(service.open(project), password)
        service.close("P-0A0B")
    members = _members("14" if schema == "14" else "20")

    def export() -> dict[str, bytes]:
        return _export(project, members, monkeypatch, schema=schema, password=password)

    export()
    reads.clear()
    with_kept = export()
    assert reads == []
    kept.clear()
    without = export()
    assert len(reads) == len(APPS)
    assert {"P-0A0B/0.xml", "P-0A0B/project.xml", *members} <= with_kept.keys()
    assert with_kept == without


def test_another_version_of_a_program_is_read_again(
    project: Path, reads: list[bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    _export(project, _members(), monkeypatch)
    reads.clear()
    changed = f"{APPS[0][:6]}/{APPS[0]}.xml"
    members = _members()
    members[changed] = _program(APPS[0], blocks=5)

    installation = _export(project, members, monkeypatch)["P-0A0B/0.xml"].decode()

    assert reads == [members[changed]]
    assert installation.count('RepeatIndex="6x1 7x1"') == 2
    assert installation.count('RepeatIndex="2x1 3x1"') == 2 * (len(APPS) - 1)


def test_a_damaged_program_is_not_kept(
    project: Path,
    kept: RepeatIndexCache,
    reads: list[bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    damaged = f"{APPS[0][:6]}/{APPS[0]}.xml"
    members = _members()
    members[damaged] = members[damaged].replace(b"</KNX>", b"")
    installation = _export(project, members, monkeypatch)["P-0A0B/0.xml"].decode()
    assert installation.count('RepeatIndex="2x1 3x1"') == 2 * (len(APPS) - 1)
    assert len(kept) == len(APPS) - 1
    reads.clear()

    # Repaired, it is read like any other program.
    installation = _export(project, _members(), monkeypatch)["P-0A0B/0.xml"].decode()
    assert reads == [_members()[damaged]]
    assert installation.count('RepeatIndex="2x1 3x1"') == 2 * len(APPS)


def test_a_canceled_export_leaves_only_complete_entries(
    project: Path,
    kept: RepeatIndexCache,
    reads: list[bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dest = project.with_name("out.knxproj")
    dest.write_bytes(b"earlier export")
    with pytest.raises(ExportCancelled):
        export_knxproj(
            project,
            dest,
            extra_files=_members(),
            # Canceled as soon as the first program was read.
            cancelled=lambda: bool(reads),
        )
    assert dest.read_bytes() == b"earlier export"
    assert {path.name for path in project.parent.iterdir()} == {
        "project.xknx",
        "out.knxproj",
    }
    for xml in list(reads):
        assert kept.get(xml, _not_read) == module_repeat_indexes(xml)

    after = _export(project, _members(), monkeypatch)
    kept.clear()
    assert _export(project, _members(), monkeypatch) == after


def _not_read(app_xml: bytes) -> dict[str, str]:
    raise AssertionError("the program was read again")


def test_what_is_kept_cannot_be_changed_by_an_export() -> None:
    cache = RepeatIndexCache()
    xml = _program(APPS[0])
    expected = module_repeat_indexes(xml)
    cache.get(xml, module_repeat_indexes).clear()
    cache.get(xml, _not_read).clear()
    assert cache.get(xml, _not_read) == expected


def test_a_program_that_fails_is_read_again() -> None:
    cache = RepeatIndexCache()

    def fails(app_xml: bytes) -> dict[str, str]:
        raise MemoryError

    with pytest.raises(MemoryError):
        cache.get(b"program", fails)
    assert (len(cache), cache.size) == (0, 0)
    assert cache.get(b"program", lambda _: {"MD-1_M-1_MI-1": "1x1"}) == {
        "MD-1_M-1_MI-1": "1x1"
    }


def test_the_least_recently_used_program_is_removed_first() -> None:
    def compute(app_xml: bytes) -> dict[str, str]:
        return {app_xml.decode(): "1x1"}

    cache = RepeatIndexCache()
    cache.get(b"a", compute)
    one = cache.size
    cache = RepeatIndexCache(max_bytes=2 * one)
    for name in (b"a", b"b", b"a", b"c"):
        cache.get(name, compute)
    assert (len(cache), cache.size) == (2, 2 * one)
    assert cache.get(b"a", _not_read) == {"a": "1x1"}
    assert cache.get(b"c", _not_read) == {"c": "1x1"}
    with pytest.raises(AssertionError):
        cache.get(b"b", _not_read)


def test_a_program_above_the_limit_removes_no_other() -> None:
    cache = RepeatIndexCache(max_bytes=100)
    cache.get(b"small", lambda _: {"a": "1x1"})
    many = {f"MD-1_M-{n}_MI-1": f"{n}x1" for n in range(1000)}
    assert cache.get(b"large", lambda _: many) == many
    assert len(cache) == 1
    assert cache.get(b"small", _not_read) == {"a": "1x1"}


def test_two_exports_at_the_same_time_keep_a_program_once() -> None:
    cache = RepeatIndexCache()
    both = threading.Barrier(2, timeout=30)
    results: list[dict[str, str]] = []

    def compute(app_xml: bytes) -> dict[str, str]:
        both.wait()
        return {"MD-1_M-1_MI-1": "1x1"}

    threads = [
        threading.Thread(target=lambda: results.append(cache.get(b"program", compute)))
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [{"MD-1_M-1_MI-1": "1x1"}] * 2
    alone = RepeatIndexCache()
    alone.get(b"program", lambda _: {"MD-1_M-1_MI-1": "1x1"})
    assert (len(cache), cache.size) == (1, alone.size)
