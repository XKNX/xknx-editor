"""A coupler needs a download exactly while it holds another filter table than the project has for
it now, whatever is loaded into the other devices."""

from __future__ import annotations

import re
import sqlite3
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.project.tests.coupler_table_outdated_support import (
    _link_both,
    _load,
    _object,
)
from editor_gui.plugins.project.tests.filter_table_unloaded_devices_support import (
    lines,
    reopen,
)
from xknxeditor.app.export_snapshot import capture_export
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.health.service import HealthService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.project_model import build_project_model
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _TwoLines,
    _with_filter_table,
)
from xknxeditor.download import filter_table
from xknxeditor.download.scope import DownloadScope
from xknxeditor.proj import export_knxproj

__all__ = ["lines", "reopen"]


def _outdated(project: ProjectService, node_id: int) -> bool:
    return project.pending_download_text(node_id) == S.FILTER_TABLE_PENDING


@pytest.fixture
def project(reopen: Callable[..., ProjectService]) -> ProjectService:
    return reopen()


def test_loading_the_other_devices_leaves_the_coupler_outdated(
    lines: _TwoLines, project: ProjectService
) -> None:
    assert not _outdated(project, lines.coupler)
    _link_both(project, lines, "1/0/9")
    assert _outdated(project, lines.coupler)
    _load(project, lines.inside)
    _load(project, lines.outside)
    assert _outdated(project, lines.coupler)
    _load(project, lines.coupler)
    assert not _outdated(project, lines.coupler)


def test_loading_only_the_coupler_is_enough(
    lines: _TwoLines, project: ProjectService
) -> None:
    _link_both(project, lines, "1/0/9")
    _load(project, lines.coupler)
    assert not _outdated(project, lines.coupler)


def test_the_last_link_across_the_coupler_goes(
    lines: _TwoLines, project: ProjectService
) -> None:
    shared = next(g.id for g in project.group_addresses if g.address == "1/0/1")
    (link,) = [
        link
        for link in project.get_links_for_com_object(_object(project, lines.outside))
        if link.group_address_id == shared
    ]
    project.unlink_com_object_from_ga(link.id)
    assert _outdated(project, lines.coupler)


def test_a_device_moves_to_the_other_line(
    lines: _TwoLines, project: ProjectService
) -> None:
    assert project.set_device_individual_address(lines.outside, "1.2.7", "1.1.7")
    assert _outdated(project, lines.coupler)


def test_health_reports_the_coupler(lines: _TwoLines, project: ProjectService) -> None:
    _link_both(project, lines, "1/0/9")
    _load(project, lines.inside)
    _load(project, lines.outside)
    health: Any = HealthService(project)
    findings = [f for f in health.findings() if f.category == "download-pending"]
    assert [f.device_node_id for f in findings] == [lines.coupler]
    assert S.FILTER_TABLE_PENDING in findings[0].message


def test_a_partial_download_takes_the_table_along(
    lines: _TwoLines, project: ProjectService
) -> None:
    """The load procedure of the common couplers' mask only writes the table with the group
    communication, not with the parameters."""
    _link_both(project, lines, "1/0/9")
    parts = project.download_parts(lines.coupler, DownloadScope.PARTIAL)
    assert parts.scope is DownloadScope.GROUP_COMMUNICATION


def test_the_table_is_named_only_when_nothing_else_is_pending(
    lines: _TwoLines, project: ProjectService
) -> None:
    _link_both(project, lines, "1/0/9")
    assert project.pending_downloads()[lines.coupler] == ("group_communication",)
    project.set_device_commissioning(lines.coupler, parameters_loaded=False)
    assert project.pending_downloads()[lines.coupler] == (
        "parameters",
        "group_communication",
    )
    assert "Parameters, Group Addresses" in project.pending_download_text(lines.coupler)
    parts = project.download_parts(lines.coupler, DownloadScope.PARTIAL)
    assert parts.scope is DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION


@pytest.mark.parametrize("scope", ["par", "ia"])
def test_a_download_without_the_table_leaves_it_outdated(
    lines: _TwoLines, project: ProjectService, scope: str
) -> None:
    _link_both(project, lines, "1/0/9")
    _load(project, lines.coupler, scope)
    assert _outdated(project, lines.coupler)
    _load(project, lines.coupler, "grp")
    assert not _outdated(project, lines.coupler)


def test_an_unloaded_coupler_needs_everything_again(
    lines: _TwoLines, project: ProjectService
) -> None:
    _link_both(project, lines, "1/0/9")
    _load(project, lines.coupler, "unload")
    assert "group_communication" in project.pending_downloads()[lines.coupler]
    assert not _outdated(project, lines.coupler)
    _load(project, lines.coupler)
    assert lines.coupler not in project.pending_downloads()


def test_a_download_that_ended_early_leaves_no_table_to_rely_on(
    lines: _TwoLines, project: ProjectService
) -> None:
    project.record_interrupted_download(lines.coupler, "grp")
    assert "group_communication" in project.pending_downloads()[lines.coupler]
    parts = project.download_parts(lines.coupler, DownloadScope.PARTIAL)
    assert parts.scope is DownloadScope.APPLICATION
    _load(project, lines.coupler, "ap1")
    assert lines.coupler not in project.pending_downloads()


def test_undo_and_redo_compare_with_what_the_coupler_holds(
    lines: _TwoLines, project: ProjectService
) -> None:
    shared = project.create_group_address("1/0/9", "New")
    assert shared is not None
    for node_id in (lines.inside, lines.outside):
        project.link_com_object_to_ga(_object(project, node_id), shared)
    assert _outdated(project, lines.coupler)
    project.undo()
    assert not _outdated(project, lines.coupler)
    project.redo()
    assert _outdated(project, lines.coupler)
    _load(project, lines.coupler)
    # The download stays: the coupler holds the table with 1/0/9.
    project.undo()
    assert not _outdated(project, lines.coupler)
    project.undo()
    assert _outdated(project, lines.coupler)
    project.redo()
    assert not _outdated(project, lines.coupler)


def test_what_the_coupler_holds_is_known_after_opening_again(
    lines: _TwoLines, reopen: Callable[..., ProjectService]
) -> None:
    project = reopen()
    _link_both(project, lines, "1/0/9")
    _load(project, lines.inside)
    _load(project, lines.outside)
    project.close()
    assert _outdated(reopen(), lines.coupler)


def _of_an_earlier_version(path: Path, *waiting: int) -> None:
    """The project as an earlier version left it; ``waiting``: devices not downloaded."""
    with sqlite3.connect(path) as db:
        db.execute("UPDATE devices SET filter_table_digest = NULL")
        for node_id in waiting:
            db.execute(
                "UPDATE devices SET communication_part_loaded = 0 WHERE id = ?",
                (node_id,),
            )
    db.close()


def test_a_project_of_an_earlier_version_opens_without_a_warning(
    lines: _TwoLines, reopen: Callable[..., ProjectService]
) -> None:
    _of_an_earlier_version(lines.path)
    project = reopen()
    assert project.pending_downloads() == {}
    _link_both(project, lines, "1/0/9")
    _load(project, lines.inside)
    _load(project, lines.outside)
    assert _outdated(project, lines.coupler)


def test_a_table_an_earlier_version_took_for_outdated_stays_so(
    lines: _TwoLines, reopen: Callable[..., ProjectService]
) -> None:
    """The coupler may lack the links of the waiting device, also once that one is loaded and
    the project is opened again."""
    _of_an_earlier_version(lines.path, lines.outside)
    project = reopen()
    assert _outdated(project, lines.coupler)
    _load(project, lines.outside)
    assert _outdated(project, lines.coupler)
    project.close()
    project = reopen()
    assert _outdated(project, lines.coupler)
    _load(project, lines.coupler)
    assert not _outdated(project, lines.coupler)


def test_a_device_that_shares_nothing_with_the_other_side_does_not_count(
    lines: _TwoLines, reopen: Callable[..., ProjectService]
) -> None:
    project = reopen()
    shared = next(g.id for g in project.group_addresses if g.address == "1/0/1")
    (link,) = [
        link
        for link in project.get_links_for_com_object(_object(project, lines.outside))
        if link.group_address_id == shared
    ]
    project.unlink_com_object_from_ga(link.id)
    project.close()
    _of_an_earlier_version(lines.path, lines.outside)
    assert not _outdated(reopen(), lines.coupler)


def test_an_imported_coupler_marked_as_loaded_holds_the_table_of_now(
    lines: _TwoLines, tmp_path: Path, project: ProjectService
) -> None:
    """ETS takes the mark off a coupler whose table changes, so a device that waits for its
    download says nothing about the coupler."""
    project.set_device_commissioning(lines.outside, communication_part_loaded=False)
    inputs = project.export_inputs()
    project.close()
    export_knxproj(
        lines.path,
        tmp_path / "p.knxproj",
        module_arguments=inputs.module_arguments,
        group_object_trees=inputs.group_object_trees,
    )
    project.import_knxproj(tmp_path / "p.knxproj", tmp_path / "imported.xknx")
    nodes = {d.individual_address: d.node_id for d in project.devices}
    imported = _TwoLines(
        tmp_path / "imported.xknx", nodes["1.1.0"], nodes["1.1.5"], nodes["1.2.7"]
    )
    assert set(project.pending_downloads()) == {imported.outside}
    _link_both(project, imported, "1/0/9")
    _load(project, imported.outside)
    _load(project, imported.inside)
    assert _outdated(project, imported.coupler)


def _loaded_flags(archive: Path) -> dict[str, str | None]:
    """By address in the line: whether the archive has the group communication as loaded."""
    with zipfile.ZipFile(archive) as file:
        (name,) = [n for n in file.namelist() if re.fullmatch(r"P-[^/]+/0\.xml", n)]
        root = ET.fromstring(file.read(name))
    return {
        element.get("Address", ""): element.get("CommunicationPartLoaded")
        for element in root.iter()
        if element.tag.endswith("}DeviceInstance")
    }


def test_a_coupler_exported_without_a_device_holds_a_table_that_changed(
    lines: _TwoLines, project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The coupler was loaded with the address of a device the file does not have."""
    # The catalog of the copy takes the fixture's button as a coupler too.
    monkeypatch.setattr(
        CatalogService,
        "program_roles",
        lambda _self, ids: dict.fromkeys(ids, (True, "MV-091A")),
    )
    assert project.couplers_needing_download() == frozenset()
    with sqlite3.connect(lines.path) as db:
        db.execute(
            "UPDATE devices SET product_ref_id = 'M-00F1_H-1_P-1' WHERE id = ?",
            (lines.outside,),
        )
    catalog: Any = SimpleNamespace(
        io_lock=project.io_lock,
        get_program_source=lambda _: None,
        get_product_source=lambda *_: None,
    )
    snapshot = capture_export(project, catalog, project.download_generation)
    try:
        ((left_out, _label),) = snapshot.leave_out(["M-00F1"])
        inputs = snapshot.evaluate(Event(), lambda _fraction, _text: None)
    finally:
        snapshot.cleanup()
    assert left_out == lines.outside
    assert inputs.outdated_couplers == {lines.coupler}
    assert project.couplers_needing_download() == frozenset()


@pytest.mark.parametrize("outdated", [True, False])
def test_an_exported_coupler_needs_a_download_exactly_as_in_the_project(
    lines: _TwoLines, tmp_path: Path, project: ProjectService, outdated: bool
) -> None:
    """The archive has no other mark for a table that changed, and an importer takes a coupler
    marked as loaded to hold the table of now."""
    _link_both(project, lines, "1/0/9")
    _load(project, lines.inside)
    _load(project, lines.outside)
    if not outdated:
        _load(project, lines.coupler)
    assert _outdated(project, lines.coupler) is outdated
    archive = tmp_path / "p.knxproj"
    catalog: Any = SimpleNamespace(
        io_lock=project.io_lock,
        get_program_source=lambda _: None,
        get_product_source=lambda *_: None,
    )
    snapshot = capture_export(project, catalog, project.download_generation)
    try:
        inputs = snapshot.evaluate(Event(), lambda _fraction, _text: None)
        export_knxproj(
            snapshot.source,
            archive,
            module_arguments=inputs.module_arguments,
            group_object_trees=inputs.group_object_trees,
            outdated_couplers=inputs.outdated_couplers,
        )
    finally:
        snapshot.cleanup()
    flags = _loaded_flags(archive)
    assert flags == {"0": None if outdated else "true", "5": "true", "7": "true"}
    # The project model tells what an archive of now would.
    model = build_project_model(project, tool_version="Test")
    assert model["devices"]["1.1.0"]["communication_part_loaded"] is not outdated
    # The export changes nothing in the project.
    assert _outdated(project, lines.coupler) is outdated
    project.close()
    project.import_knxproj(archive, tmp_path / "imported.xknx")
    coupler = next(d for d in project.devices if d.individual_address == "1.1.0")
    pending = project.pending_downloads()
    assert pending == ({coupler.node_id: ("group_communication",)} if outdated else {})
    parts = project.download_parts(coupler.node_id, DownloadScope.PARTIAL)
    assert parts.scope is (
        DownloadScope.GROUP_COMMUNICATION if outdated else DownloadScope.PARAMETERS
    )


def test_opening_a_project_that_cannot_be_written_says_nothing_wrong(
    lines: _TwoLines,
    reopen: Callable[..., ProjectService],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xknxeditor.proj import ProjectService as Core

    def refuse(*_args: object) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(Core, "store_loaded_filter_tables", refuse)
    _of_an_earlier_version(lines.path)
    project = reopen()
    assert project.pending_downloads() == {}
    # Unknown: outdated only while a device it routes waits for its download.
    _link_both(project, lines, "1/0/9")
    assert _outdated(project, lines.coupler)
    _load(project, lines.inside)
    _load(project, lines.outside)
    assert not _outdated(project, lines.coupler)


def test_a_repeater_needs_no_filter_table(
    lines: _TwoLines, project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its download writes none, so it would not help."""
    _with_filter_table(monkeypatch, needed=False)
    _link_both(project, lines, "1/0/9")
    assert lines.coupler not in project.pending_downloads()
    parts = project.download_parts(lines.coupler, DownloadScope.PARTIAL)
    assert parts.scope is DownloadScope.PARAMETERS


def test_product_data_that_cannot_be_read_keeps_the_warning(
    lines: _TwoLines, project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable(_app: object) -> bool:
        raise ValueError("damaged")

    monkeypatch.setattr(filter_table, "needs_filter_table", unreadable)
    _link_both(project, lines, "1/0/9")
    assert _outdated(project, lines.coupler)


def test_a_segment_coupler_is_compared_too(
    lines: _TwoLines, project: ProjectService
) -> None:
    catalog: Any = project._catalog
    catalog.coupler_capabilities = lambda _program: frozenset({"SegmentCoupler"})
    catalog.program_roles = lambda ids: dict.fromkeys(ids, (True, "MV-0912"))
    line = next(
        ln
        for area in project.get_areas()
        for ln in project.get_lines(area.id)
        if ln.main_segment_id == project.device_segments()[lines.inside]
    )
    segment = project.add_segment(line.id)
    assert segment is not None
    # The device alone in the sub-segment is its coupler.
    project.move_device_to_segment(lines.inside, segment)
    assert project.is_coupler(lines.inside)
    _load(project, lines.inside)
    _load(project, lines.coupler)
    assert project.pending_downloads() == {}
    _link_both(project, lines, "1/0/9")
    _load(project, lines.outside)
    assert project.couplers_needing_download() == {lines.coupler}
    _load(project, lines.inside)
    # The link of the device on line 1.2 goes: the line coupler never got it, the segment
    # coupler did.
    link = next(
        link
        for link in project.get_links_for_com_object(_object(project, lines.outside))
        if link.group_address_id
        == next(g.id for g in project.group_addresses if g.address == "1/0/9")
    )
    project.unlink_com_object_from_ga(link.id)
    assert project.couplers_needing_download() == {lines.inside}
    _load(project, lines.inside)
    assert not _outdated(project, lines.inside)


def test_no_warning_while_an_import_holds_the_project(
    lines: _TwoLines, project: ProjectService
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    _link_both(project, lines, "1/0/9")
    with ThreadPoolExecutor(max_workers=1) as other, project.io_lock:
        assert other.submit(project.couplers_needing_download).result() == frozenset()
    assert project.couplers_needing_download() == {lines.coupler}
