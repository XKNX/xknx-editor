"""A coupler needs a download exactly while it holds another filter table than the project has for
it now, whatever is loaded into the other devices."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.health.service import HealthService
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.test_filter_table_unloaded_devices import (
    _device,
    _TwoLines,
    lines,
    reopen,
)
from xknxeditor.download.scope import DownloadScope
from xknxeditor.proj import export_knxproj

__all__ = ["lines", "reopen"]


def _load(project: ProjectService, node_id: int, scope: str = "full") -> None:
    """What the editor records after a successful download."""
    communication = project.group_communication_for(_device(project, node_id))
    assert communication is not None
    project.record_download(node_id, scope, filter_table=communication.filter_table)


def _outdated(project: ProjectService, node_id: int) -> bool:
    return project.pending_download_text(node_id) == S.FILTER_TABLE_PENDING


def _object(project: ProjectService, node_id: int) -> int:
    return next(
        co.db_id for co in _device(project, node_id).com_objects if co.db_id is not None
    )


def _link_both(project: ProjectService, lines: _TwoLines, address: str) -> None:
    ga = project.create_group_address(address, "New")
    assert ga is not None
    for node_id in (lines.inside, lines.outside):
        assert project.link_com_object_to_ga(_object(project, node_id), ga) is not None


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


def test_an_unknown_table_counts_as_outdated_while_a_device_waits(
    lines: _TwoLines, reopen: Callable[..., ProjectService]
) -> None:
    """As before: the coupler may or may not have the links of the waiting device."""
    _of_an_earlier_version(lines.path, lines.outside)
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
    assert reopen().pending_downloads() == {}


def test_no_warning_while_an_import_holds_the_project(
    lines: _TwoLines, project: ProjectService
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    _link_both(project, lines, "1/0/9")
    with ThreadPoolExecutor(max_workers=1) as other, project.io_lock:
        assert other.submit(project.couplers_needing_download).result() == frozenset()
    assert project.couplers_needing_download() == {lines.coupler}
