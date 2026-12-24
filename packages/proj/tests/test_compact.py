"""Compact Project removes what its preview names and nothing else, and a failure, a cancel or an
edit meanwhile leaves the project with all its data."""

from __future__ import annotations

import os
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session
from test_product_prune import (  # pyright: ignore[reportPrivateUsage]
    A1,
    A2,
    A3,
    H2,
    H3,
    HP1X,
    HP1Y,
    HP2,
    HP3,
    HP3B,
    M1,
    M2,
    P1A,
    P1B,
    P2,
    P3,
    _synthetic,
    _unzip,
    _zip,
)

from xknxeditor.proj import (
    CompactCancelled,
    CompactChanged,
    ProjectService,
    ProjectWriteError,
    WriteProblem,
)
from xknxeditor.proj.core.product_data import unzip_members
from xknxeditor.proj.core.product_prune import STEP_VACUUM, ProductPruneReport
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Project

# pyright: reportPrivateUsage=false


def _device(
    svc: ProjectService, pid: str, product: str, program: str, application: str
) -> int:
    return svc.add_device(
        pid,
        None,
        product,
        hardware2program_ref_id=program,
        application_program_ref_id=application,
    )


def _imported(path: Path, members: dict[str, bytes]) -> None:
    """Give the project ``path`` the product data ``members``, as a .knxproj brings it."""
    engine = make_engine(url_for(path))
    with Session(engine) as session:
        session.query(Project).one().imported_product_members = _zip(members)
        session.commit()
    engine.dispose()


@pytest.fixture
def path(tmp_path: Path) -> Path:
    folder = tmp_path / "folder"
    folder.mkdir()
    return folder / "house.xknx"


@pytest.fixture
def project(path: Path) -> Iterator[tuple[ProjectService, str]]:
    """A project with one device (product 1a, program 1x, application 1) and product data of two
    manufacturers."""
    svc = ProjectService()
    pid = svc.create(path, name="House")
    svc.create_group_address(pid, 0, 1, "first")
    _device(svc, pid, P1A, HP1X, A1)
    svc.close(pid)
    _imported(path, _synthetic())
    pid = svc.open(path)
    yield svc, pid
    svc.close(pid)


def _all_members(path: Path) -> list[dict[str, bytes]]:
    """The imported product data and that of each row, read from the file."""
    with sqlite3.connect(path) as db:
        blobs = [
            *db.execute("SELECT imported_product_members FROM projects"),
            *db.execute("SELECT data FROM product_data"),
        ]
    db.close()
    return [unzip_members(blob) for (blob,) in blobs]


def _held(path: Path) -> dict[str, set[str]]:
    """What the product data in the file holds, by the lists of a report. Read with an XML parser,
    not with the code under test."""
    held: dict[str, set[str]] = {
        "manufacturers": set(),
        "hardware": set(),
        "products": set(),
        "catalog_items": set(),
        "application_programs": set(),
        "baggages": set(),
    }
    tags = {
        "Hardware": "hardware",
        "Product": "products",
        "CatalogItem": "catalog_items",
    }
    for members in _all_members(path):
        for name, data in members.items():
            if "/" not in name:
                continue
            manufacturer, file = name.split("/", 1)
            held["manufacturers"].add(manufacturer)
            if file.startswith("Baggages/"):
                held["baggages"].add(name)
            elif file.startswith(f"{manufacturer}_A-"):
                held["application_programs"].add(file.removesuffix(".xml"))
            elif file in ("Hardware.xml", "Catalog.xml"):
                for element in ET.fromstring(data).iter():
                    kind = tags.get(element.tag.rsplit("}", 1)[-1])
                    if kind is not None and "Id" in element.attrib:
                        held[kind].add(element.attrib["Id"])
    return held


def _other_data(path: Path) -> dict[str, list[tuple[Any, ...]]]:
    """Every row of every table, without the product data."""
    with sqlite3.connect(path) as db:
        tables = [
            name
            for (name,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
            if name != "product_data"
        ]
        result: dict[str, list[tuple[Any, ...]]] = {}
        for table in tables:
            columns = ", ".join(
                f'"{row[1]}"'
                for row in db.execute(f'PRAGMA table_info("{table}")')
                if row[1] != "imported_product_members"
            )
            result[table] = db.execute(f'SELECT {columns} FROM "{table}"').fetchall()
    db.close()
    return result


def _whole(path: Path) -> tuple[Any, ...]:
    return _other_data(path), _all_members(path)


def _lists(report: ProductPruneReport) -> dict[str, list[str]]:
    return {
        "manufacturers": report.manufacturers,
        "hardware": report.hardware,
        "products": report.products,
        "catalog_items": report.catalog_items,
        "application_programs": report.application_programs,
        "baggages": report.baggages,
    }


def _assert_exact(svc: ProjectService, pid: str, path: Path) -> ProductPruneReport:
    """Compact the project: what the preview names is gone, each thing named once, and everything
    else is as before."""
    other, before = _other_data(path), _held(path)
    preview = svc.analyse_compaction(pid)
    assert (_other_data(path), _held(path)) == (other, before)
    result = svc.compact(pid, expected=preview.report)
    after = _held(path)
    named = _lists(preview.report)
    assert {k: set(v) for k, v in named.items()} == {
        k: before[k] - after[k] for k in before
    }
    for kind, ids in named.items():
        assert not [i for i, n in Counter(ids).items() if n > 1], kind
    assert _lists(result.report) == named
    assert _other_data(path) == other
    return preview.report


def test_what_the_preview_names_is_removed_and_nothing_else(
    project: tuple[ProjectService, str], path: Path
) -> None:
    svc, pid = project
    report = _assert_exact(svc, pid, path)
    assert report.manufacturers == [M2]
    assert set(report.hardware) == {H2, H3, f"{M2}_H-9"}
    assert {A2, A3} < set(report.application_programs)
    # The device's own product data is all there.
    (members,) = _all_members(path)
    assert members[f"{M1}/{A1}.xml"] == _synthetic()[f"{M1}/{A1}.xml"]


@pytest.fixture
def stored(path: Path) -> Iterator[tuple[ProjectService, str, dict[str, int]]]:
    """A project without imported product data: that of its devices, by hardware program."""
    svc = ProjectService()
    pid = svc.create(path, name="House")
    devices = {
        program: _device(svc, pid, product, program, application)
        for product, program, application in (
            (P1A, HP1X, A1),
            (P1B, HP1Y, A2),
            (P2, HP2, A1),
            (P3, HP3B, A3),
        )
    }
    assert svc.add_product_data(pid, _synthetic())
    yield svc, pid, devices
    if pid in svc._projects:
        svc.close(pid)


@pytest.mark.parametrize(
    "removed",
    [
        # Hardware 1 stays for its other program.
        [HP1X],
        # Application 1 stays for hardware 2.
        [HP1X, HP1Y],
        # Application 1 goes with both its programs, and is named once.
        [HP1X, HP2],
        [HP1X, HP1Y, HP2, HP3B],
    ],
    ids=["same hardware", "same application", "both", "all"],
)
def test_what_another_device_still_uses_is_not_named(
    stored: tuple[ProjectService, str, dict[str, int]], path: Path, removed: list[str]
) -> None:
    svc, pid, devices = stored
    for program in removed:
        svc.remove_device(pid, devices[program])
    report = _assert_exact(svc, pid, path)
    # The names of the products are shown beside their ids.
    assert set(report.products) <= set(report.names)
    assert svc.stored_products(pid).keys() == devices.keys() - set(removed)


def test_what_the_imported_data_still_has_is_not_named(path: Path) -> None:
    """A device added in the editor uses a program the import lacks, of hardware it has."""
    source = _synthetic()
    svc = ProjectService()
    pid = svc.create(path, name="House")
    _device(svc, pid, P1A, HP1X, A1)
    svc.close(pid)
    imported = dict(source)
    for name in (f"{M1}/Hardware.xml", f"{M1}/Catalog.xml"):
        imported[name] = imported[name].replace(HP3B.encode(), f"{HP3B}x".encode())
    _imported(path, imported)
    pid = svc.open(path)
    _device(svc, pid, P3, HP3, A1)
    added = _device(svc, pid, P3, HP3B, A3)
    assert svc.add_product_data(pid, source)
    svc.remove_device(pid, added)
    report = _assert_exact(svc, pid, path)
    assert H3 not in report.hardware
    assert P3 not in report.products
    svc.close(pid)


def _reopened(svc: ProjectService, pid: str, path: Path) -> tuple[Any, ...]:
    """All the data after the next edit was made and undone, in another process's view."""
    svc.create_group_address(pid, 0, 77, "next edit")
    svc.undo(pid)
    other = ProjectService()
    opened = other.open(path)
    assert len(other.devices(opened)) == len(svc.devices(pid))
    other.close(opened)
    return _all_members(path), _held(path)


def test_a_cancel_at_any_step_keeps_all_data(
    stored: tuple[ProjectService, str, dict[str, int]], path: Path
) -> None:
    svc, pid, devices = stored
    svc.remove_device(pid, devices[HP1Y])
    svc.close(pid)
    _imported(path, _synthetic())
    pid = svc.open(path)
    before, members = _whole(path), (_all_members(path), _held(path))
    cancelled = 0
    while True:
        polls = iter(range(cancelled))
        try:
            svc.compact(pid, cancelled=lambda polls=polls: next(polls, None) is None)
        except CompactCancelled:
            assert _whole(path) == before
            cancelled += 1
        else:
            break
    # Analysing the devices (2), each manufacturer and their end (3), storing (1).
    assert cancelled == 6
    assert _all_members(path) != members[0]
    svc.close(pid)


def test_the_edit_after_a_cancel_removes_nothing(
    stored: tuple[ProjectService, str, dict[str, int]], path: Path
) -> None:
    svc, pid, devices = stored
    svc.remove_device(pid, devices[HP1Y])
    members = _all_members(path), _held(path)
    with pytest.raises(CompactCancelled):
        svc.compact(pid, cancelled=lambda: True)
    assert _reopened(svc, pid, path) == members


def _full_disk(svc: ProjectService, pid: str, _path: Path) -> Callable[[], None]:
    """Let the project file grow no further, whichever connection writes."""
    engine = svc._state(pid).engine

    def limit(connection: sqlite3.Connection, *_: Any) -> None:
        # SQLite takes the present size.
        connection.execute("PRAGMA max_page_count = 1")

    def unlimit(connection: sqlite3.Connection, *_: Any) -> None:
        connection.execute("PRAGMA max_page_count = 1000000")

    event.listen(engine, "checkout", limit)

    def repair() -> None:
        event.remove(engine, "checkout", limit)
        event.listen(engine, "checkout", unlimit)

    return repair


def _protected_folder(
    _svc: ProjectService, _pid: str, path: Path
) -> Callable[[], None]:
    path.parent.chmod(0o555)
    return lambda: path.parent.chmod(0o755)


@pytest.mark.parametrize(
    ("fault", "problem"),
    [
        (_full_disk, WriteProblem.FULL),
        pytest.param(
            _protected_folder,
            WriteProblem.READ_ONLY,
            marks=pytest.mark.skipif(
                os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                reason="permissions do not stop this user from writing",
            ),
        ),
    ],
)
def test_a_file_that_cannot_be_written_keeps_all_data(
    project: tuple[ProjectService, str],
    path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fault: Callable[[ProjectService, str, Path], Callable[[], None]],
    problem: WriteProblem,
) -> None:
    svc, pid = project
    # What replaces the data needs more room than the file has.
    from xknxeditor.proj.core import compact

    prune = compact.prune_product_blob

    def grown(*args: Any, **options: Any) -> tuple[bytes, ProductPruneReport]:
        blob, report = prune(*args, **options)
        members = _unzip(blob)
        members["M-0001/padding.bin"] = os.urandom(200_000)
        return _zip(members), report

    monkeypatch.setattr(compact, "prune_product_blob", grown)
    before, members = _whole(path), (_all_members(path), _held(path))
    repair = fault(svc, pid, path)
    try:
        with pytest.raises(ProjectWriteError) as caught:
            svc.compact(pid)
        assert _whole(path) == before
    finally:
        repair()
    assert caught.value.problem is problem
    assert _reopened(svc, pid, path) == members


def test_product_data_that_cannot_be_read_stops_it_without_a_change(
    stored: tuple[ProjectService, str, dict[str, int]], path: Path
) -> None:
    """The unused rows, already marked as deleted then, do not go with the next edit either."""
    svc, pid, devices = stored
    svc.remove_device(pid, devices[HP1Y])
    svc.close(pid)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE projects SET imported_product_members = ?", (b"no ZIP",))
    db.close()
    pid = svc.open(path)
    with pytest.raises(Exception, match="zip"):
        svc.compact(pid)
    svc.create_group_address(pid, 0, 77, "next edit")
    assert HP1Y in svc.stored_products(pid)
    svc.close(pid)


def _fail_vacuum(svc: ProjectService, pid: str) -> Callable[[str, int, int], None]:
    """Hold the file with another connection while it is to be shrunk."""
    path = svc._path(svc._state(pid))
    held: list[sqlite3.Connection] = []

    def progress(step: str, done: int, _total: int) -> None:
        if step == STEP_VACUUM and not done:
            other = sqlite3.connect(path)
            other.execute("BEGIN EXCLUSIVE")
            held.append(other)

    return progress


def test_a_file_that_cannot_be_shrunk_is_told_when_nothing_else_was_done(
    path: Path,
) -> None:
    svc = ProjectService()
    pid = svc.create(path)
    svc._state(pid).session.connection().exec_driver_sql("PRAGMA busy_timeout = 1")
    with pytest.raises(ProjectWriteError) as caught:
        svc.compact(pid, _fail_vacuum(svc, pid))
    assert caught.value.problem is WriteProblem.IN_USE
    svc.close(pid)


# --- a change between the preview and the click ------------------------------------------------


def test_a_device_added_since_the_preview_keeps_its_product_data(
    project: tuple[ProjectService, str], path: Path
) -> None:
    svc, pid = project
    preview = svc.analyse_compaction(pid).report
    assert H2 in preview.hardware
    _device(svc, pid, P2, HP2, A1)
    result = svc.compact(pid, expected=preview)
    assert H2 not in result.report.hardware
    held = _held(path)
    assert H2 in held["hardware"]
    assert P2 in held["products"]
    assert len(svc.devices(pid)) == 2


def test_a_device_removed_since_the_preview_is_asked_about_first(
    stored: tuple[ProjectService, str, dict[str, int]], path: Path
) -> None:
    svc, pid, devices = stored
    svc.remove_device(pid, devices[HP1Y])
    preview = svc.analyse_compaction(pid).report
    svc.remove_device(pid, devices[HP3B])
    before = _whole(path)
    with pytest.raises(CompactChanged) as caught:
        svc.compact(pid, expected=preview)
    assert _whole(path) == before
    asked = caught.value.analysis
    assert not asked.applied
    assert asked == svc.analyse_compaction(pid)
    assert A3 in asked.report.application_programs
    assert A3 not in preview.application_programs
    assert svc.compact(pid, expected=asked.report).applied


def test_a_device_another_editor_added_keeps_its_product_data(
    project: tuple[ProjectService, str], path: Path
) -> None:
    svc, pid = project
    preview = svc.analyse_compaction(pid).report
    other = ProjectService()
    opened = other.open(path)
    _device(other, opened, P2, HP2, A1)
    other.close(opened)
    svc.compact(pid, expected=preview)
    assert H2 in _held(path)["hardware"]


# --- undo and the history ----------------------------------------------------------------------


def test_the_history_stays_and_the_removed_data_does_not_come_back(
    stored: tuple[ProjectService, str, dict[str, int]], path: Path
) -> None:
    svc, pid, devices = stored
    svc.remove_device(pid, devices[HP3B])
    svc.create_group_address(pid, 0, 1, "undone")
    svc.undo(pid)
    history, cursor = svc.history(pid), svc.cursor(pid)
    svc.compact(pid)
    # Compacting is no step of its own, and what was undone can still be made again.
    assert (svc.history(pid), svc.cursor(pid)) == (history, cursor)
    svc.redo(pid)
    assert [ga.name for ga in svc.group_addresses(pid)] == ["undone"]
    svc.undo(pid)
    # Undo brings the device back, but not its product data ...
    svc.undo(pid)
    assert HP3B in svc.device_programs(pid).values()
    assert HP3B not in svc.stored_products(pid)
    # ... which it gets from the product file again.
    assert svc.add_product_data(pid, _synthetic())
    assert A3 in _held(path)["application_programs"]


def test_nothing_unused_changes_no_data(path: Path) -> None:
    svc = ProjectService()
    pid = svc.create(path)
    _device(svc, pid, P2, HP2, A1)
    assert svc.add_product_data(pid, _synthetic())
    before = _whole(path)
    preview = svc.analyse_compaction(pid)
    assert preview.report.nothing_removed
    assert svc.compact(pid, expected=preview.report).report.nothing_removed
    assert _whole(path) == before
    svc.close(pid)
