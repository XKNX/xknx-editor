"""The state of each device in the Device Overview after everything that can change it, and that the
project tree, Health and MCP say the same about the device."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client

from editor_gui.plugins.cockpit.messages import S
from editor_gui.plugins.cockpit.plugin import CockpitPlugin
from editor_gui.plugins.cockpit.service import CockpitRow, CockpitService
from editor_gui.plugins.health.plugin import HealthPlugin
from editor_gui.plugins.project.tests.application_change_support import _APP, _HW
from editor_gui.plugins.project.tests.apply_all_channels_support import _DEBOUNCE
from editor_gui.plugins.project.tests.coupler_table_outdated_support import (
    _link_both,
    _load,
)
from editor_gui.plugins.project.tests.filter_table_unloaded_devices_support import (
    lines,
    reopen,
)
from xknxeditor.app.device import Device
from xknxeditor.app.device_info import serial_text, serial_to_project
from xknxeditor.app.plugins.base import PluginAPI
from xknxeditor.app.plugins.catalog.tests.delete_product_support import _fixture
from xknxeditor.app.plugins.health.service import (
    CHECK_MISSING_APPLICATION,
    HealthService,
)
from xknxeditor.app.plugins.project.commissioning import LOADED_PARTS
from xknxeditor.app.plugins.project.messages import S as PROJECT
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP
from xknxeditor.app.plugins.project.service import DeviceProduct, ProjectService
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _TwoLines,
)
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import DownloadError, PartialDownloadError
from xknxeditor.download.scope import DownloadScope
from xknxeditor.proj import export_knxproj

__all__ = ["lines", "reopen"]

_SERIAL = b"\x00\xfa\x01\x02\x03\x04"
_OTHER_SERIAL = b"\x00\xfa\x01\x02\x03\x05"

_ADDRESS = "individual_address"
_PROGRAM = "application_program"
_PARAMETERS = "parameters"
_GROUPS = "group_communication"
_MEDIUM = "medium_config"
_ALL = {_ADDRESS, _PROGRAM, _PARAMETERS, _GROUPS, _MEDIUM}


@dataclass
class _Site:
    """An editor with an open project that has one device, "Button"."""

    ctx: Any
    project: ProjectService
    overview: CockpitService
    node: int

    @property
    def device(self) -> Device:
        device = self.project.find_device_by_node_id(self.node)
        assert device is not None
        return device

    def row(self, node: int | None = None) -> CockpitRow:
        wanted = self.node if node is None else node
        (row,) = [r for r in self.overview.rows() if r.node_id == wanted]
        return row

    def add(self, name: str, **options: Any) -> int:
        (product,) = self.ctx.api.catalog.get_products()
        node = self.project.add_device(
            product.product_ref_id,
            product.hardware2program_ref_id,
            name,
            self.ctx.api.catalog.get_application(product.application_id),
            **options,
        )
        assert node is not None
        return node

    def object_id(self) -> int:
        return next(
            co.db_id
            for co in self.device.get_visible_com_objects()
            if co.db_id is not None
        )


@pytest.fixture
def site(tmp_path: Path) -> Iterator[_Site]:
    ctx = _build_ctx(tmp_path)
    ctx.api.catalog.import_knxprod(_fixture())
    project = ctx.api.project
    project.new(tmp_path / "p.xknx")
    site = _Site(ctx, project, CockpitService(project), 0)
    site.node = site.add("Button")
    yield site
    project.close()


def _missing(row: CockpitRow) -> set[str]:
    """The parts the row says are not in the device: those without a tick in its tooltip."""
    labels = {
        S.COCKPIT_LOADED_TOOLTIP_IA: _ADDRESS,
        S.COCKPIT_LOADED_TOOLTIP_APP: _PROGRAM,
        S.COCKPIT_LOADED_TOOLTIP_COMM: _GROUPS,
        S.COCKPIT_LOADED_TOOLTIP_MEDIUM: _MEDIUM,
        S.COCKPIT_LOADED_TOOLTIP_PARAMS: _PARAMETERS,
    }
    marks = {
        labels[line[2:]]: line[0]
        for line in row.commissioning_tooltip.splitlines()
        if line[2:] in labels
    }
    assert set(marks) == _ALL
    return {part for part, mark in marks.items() if mark == "·"}


def _check(site: _Site, missing: set[str], node: int | None = None) -> None:
    """The row, the tree and Health all name exactly the ``missing`` parts of the device."""
    node = site.node if node is None else node
    row, project = site.row(node), site.project
    assert _missing(row) == missing
    assert row.loaded_count == len(_ALL) - len(missing)
    if not missing:
        assert row.commissioning == S.COCKPIT_LOADED_FULL
    elif missing == _ALL:
        assert row.commissioning == S.COCKPIT_LOADED_NONE
    else:
        assert row.commissioning == S.COCKPIT_LOADED_PARTIAL.format(
            done=row.loaded_count, total=len(_ALL)
        )
    # The mark in the project trees, with its tooltip.
    marked = project.pending_download_text(node)
    labels = PROJECT.DOWNLOAD_PART_LABELS
    expected = ", ".join(labels[p] for p in LOADED_PARTS.values() if p in missing)
    assert marked == (
        PROJECT.DOWNLOAD_PENDING.format(parts=expected) if missing else ""
    )
    found = [
        f.message
        for f in HealthService(project).findings()
        if f.category == "download-pending" and f.device_node_id == node
    ]
    assert len(found) == bool(missing)
    assert [m for _, m in row.issues if marked and m.endswith(marked)] == found
    if missing:
        assert row.needs_attention


async def _check_mcp(site: _Site, node: int | None = None) -> None:
    """The MCP tools name the parts the row names, and the same last download as the details."""
    node = site.node if node is None else node
    missing = _missing(site.row(node))
    async with Client(build_server(site.ctx)) as client:
        device = await _data(client, "project_get_device", node_id=node)
        listed = await _data(client, "project_list_devices")
        waiting = await _data(
            client, "project_list_devices", download_pending_only=True
        )
    assert set(device["pending_download_parts"]) == missing
    (item,) = [i for i in listed["items"] if i["node_id"] == node]
    assert set(item["pending_download_parts"]) == missing
    assert (node in [i["node_id"] for i in waiting["items"]]) == bool(missing)
    info = site.project.get_device_info(node)
    assert info is not None and device["last_downloaded"] == info.last_download


# --- downloads ------------------------------------------------------------


@pytest.mark.parametrize(
    ("scope", "missing"),
    [
        ("full", set[str]()),
        ("ap1", {_ADDRESS}),
        ("par", _ALL - {_PARAMETERS}),
        ("grp", _ALL - {_GROUPS}),
        ("par,grp", _ALL - {_PARAMETERS, _GROUPS}),
        ("ia", _ALL - {_ADDRESS}),
        ("ia_overwrite", _ALL - {_ADDRESS}),
    ],
)
async def test_a_download_loads_its_parts(
    site: _Site, scope: str, missing: set[str]
) -> None:
    _check(site, _ALL)
    site.project.record_download(site.node, scope, _SERIAL)
    _check(site, missing)
    await _check_mcp(site)


@pytest.mark.parametrize(
    ("scope", "missing"),
    [("unload", {_PROGRAM, _PARAMETERS, _GROUPS}), ("unload_all", _ALL)],
)
async def test_an_unload_takes_its_parts(
    site: _Site, scope: str, missing: set[str]
) -> None:
    site.project.record_download(site.node, "full", _SERIAL)
    site.project.record_download(site.node, scope)
    _check(site, missing)
    await _check_mcp(site)


@pytest.mark.parametrize(
    ("code", "missing"),
    [
        (1, set[str]()),
        (2, _ALL),
        (3, {_ADDRESS}),
        (4, {_PROGRAM, _PARAMETERS, _GROUPS}),
        (5, {_PARAMETERS}),
        (6, {_GROUPS}),
        (7, _ALL - {_ADDRESS}),
    ],
)
def test_a_reset_takes_its_parts(site: _Site, code: int, missing: set[str]) -> None:
    site.project.record_download(site.node, "full", _SERIAL)
    site.project.record_master_reset(site.device, code)
    _check(site, missing)


def test_another_device_at_the_address_holds_nothing_but_it(site: _Site) -> None:
    site.project.record_download(site.node, "full", _SERIAL)
    site.project.record_download(site.node, "ia", _OTHER_SERIAL)
    _check(site, _ALL - {_ADDRESS})


@dataclass
class _Bus:
    """The operations of the editor over a connection that is not there."""

    operations: OperationsService
    running: Future[Any]

    def end(self, outcome: str) -> None:
        if outcome == "canceled":
            self.running.cancel()
        elif outcome == "refused":
            self.running.set_exception(DownloadError("no answer"))
        elif outcome == "interrupted":
            self.running.set_exception(PartialDownloadError("connection lost"))
        else:
            self.running.set_result(DownloadResult(serial_number=_SERIAL))
        self.operations.tick()


def _start(site: _Site, scope: DownloadScope) -> _Bus:
    connection = Mock()
    connection.busy_for_queue.return_value = False
    connection.take_refusal.return_value = None
    connection.take_ended_operations.return_value = []
    connection.identifying.stop_all.return_value = []
    connection.connection_label.return_value = "USB"
    connection.keyring = None
    running: Future[Any] = Future()
    connection.program_device.return_value = running
    operations = OperationsService(
        PluginAPI(1, site.project, site.ctx.api.catalog, connection, Mock())
    )
    assert operations.enqueue_program(site.node, scope, origin=ORIGIN_MCP) is not None
    connection.program_device.assert_called_once()
    return _Bus(operations, running)


@pytest.mark.parametrize("loaded", [False, True])
@pytest.mark.parametrize(
    ("scope", "outcome", "lost"),
    [
        (DownloadScope.FULL, "done", set[str]()),
        (DownloadScope.FULL, "refused", set[str]()),
        (DownloadScope.FULL, "canceled", set[str]()),
        (DownloadScope.FULL, "interrupted", _ALL - {_ADDRESS}),
        (DownloadScope.PARAMETERS, "refused", set[str]()),
        (DownloadScope.PARAMETERS, "canceled", set[str]()),
        (DownloadScope.PARAMETERS, "interrupted", {_PROGRAM, _PARAMETERS}),
        (DownloadScope.UNLOAD, "canceled", set[str]()),
        (DownloadScope.UNLOAD, "interrupted", {_PROGRAM, _PARAMETERS, _GROUPS}),
    ],
)
def test_a_download_counts_only_when_it_has_ended_well(
    site: _Site, scope: DownloadScope, outcome: str, lost: set[str], loaded: bool
) -> None:
    if loaded:
        site.project.record_download(site.node, "full", _SERIAL)
    before = _missing(site.row())
    bus = _start(site, scope)
    # While it runs the device is what it was.
    _check(site, before)
    bus.end(outcome)
    _check(site, set() if outcome == "done" else before | lost)


# --- edits ----------------------------------------------------------------


def _change_parameter(site: _Site) -> None:
    site.project.set_param(site.device, _DEBOUNCE, "77")


def _link(site: _Site) -> None:
    ga = site.project.create_group_address("1/1/2", "New")
    assert ga is not None
    assert site.project.link_com_object_to_ga(site.object_id(), ga) is not None


def _unlink(site: _Site) -> None:
    (link,) = site.project.get_links_for_com_object(site.object_id())
    site.project.unlink_com_object_from_ga(link.id)


def _move(site: _Site) -> None:
    address = site.device.individual_address
    assert address is not None
    assert site.project.set_device_individual_address(site.node, address, "1.1.77")


def _park(site: _Site) -> None:
    site.project.park_device(site.node)


def _off_the_line(site: _Site) -> None:
    site.project.unlink_device(site.node)


def _change_application(site: _Site) -> None:
    (program,) = site.project.application_change_targets(site.device)
    assert site.project.change_application(site.device, program)


def _secure(site: _Site) -> None:
    assert site.project.set_secure_commissioning(site.device, True)


def _rename(site: _Site) -> None:
    site.project.set_device_name(site.node, site.device.name, "Hall")


@pytest.mark.parametrize(
    ("edit", "missing"),
    [
        (_change_parameter, {_PARAMETERS}),
        (_link, {_GROUPS}),
        (_unlink, {_GROUPS}),
        (_move, {_ADDRESS}),
        (_park, {_ADDRESS}),
        (_off_the_line, {_ADDRESS}),
        (_change_application, {_PROGRAM, _PARAMETERS, _GROUPS}),
        (_secure, {_GROUPS}),
        (_rename, set[str]()),
    ],
)
async def test_an_edit_leaves_its_parts_to_load(
    site: _Site, tmp_path: Path, edit: Callable[[_Site], None], missing: set[str]
) -> None:
    project = site.project
    project.set_project_password("test")
    ga = project.create_group_address("1/1/1", "Light")
    assert ga is not None
    assert project.link_com_object_to_ga(site.object_id(), ga) is not None
    with sqlite3.connect(tmp_path / "catalog.xknxcatalog") as db:
        db.execute(
            "INSERT INTO hardware_programs"
            " (id, hardware_id, application_id, knxprod_path, registration_status)"
            " VALUES (?, ?, ?, '', 'Registered')",
            (f"{_HW}_HP-copy", _HW, _APP),
        )
    site.ctx.api.catalog.refresh()
    project.record_download(site.node, "full", _SERIAL)
    _check(site, set())

    steps = project.cursor
    edit(site)
    _check(site, missing)
    await _check_mcp(site)
    while project.cursor != steps:
        assert project.undo()
    _check(site, set())
    while project.redo():
        pass
    _check(site, missing)

    # The download the editor offers loads what is missing.
    parts = project.download_parts(site.node, DownloadScope.PARTIAL)
    project.record_download(
        site.node, parts.scope.value, medium_config=parts.medium_config
    )
    _check(site, {_ADDRESS} & missing if parts.scope.value != "full" else set())


def test_undo_after_a_download_leaves_the_part_to_load(site: _Site) -> None:
    """The device holds the edited value then, not the one that is back."""
    project = site.project
    project.record_download(site.node, "full", _SERIAL)
    before = project.cursor
    _change_parameter(site)
    edited = project.cursor
    project.record_download(site.node, "par")
    # The download has a step of its own, which happened on the bus: undone, it still counts.
    while project.cursor != edited:
        assert project.undo()
        _check(site, set())
    while project.cursor != before:
        assert project.undo()
    _check(site, {_PARAMETERS})


# --- devices that are special ---------------------------------------------


@pytest.mark.parametrize("option", ["no_address", "unassigned"])
async def test_a_device_without_an_address(site: _Site, option: str) -> None:
    node = site.add("New", **{option: True})
    row = site.row(node)
    assert row.individual_address == "" and row.name == "New"
    assert row.needs_attention
    _check(site, _ALL, node)
    await _check_mcp(site, node)


async def test_a_device_without_an_application_is_not_called_not_loaded(
    site: _Site, tmp_path: Path
) -> None:
    """A power supply is never downloaded: neither loaded nor waiting for it."""
    (product,) = site.ctx.api.catalog.get_products()
    with sqlite3.connect(tmp_path / "catalog.xknxcatalog") as db:
        # A program of its own, which loads no application.
        db.execute(
            "INSERT INTO hardware_programs"
            " (id, hardware_id, application_id, knxprod_path, registration_status)"
            " VALUES (?, ?, NULL, '', 'Registered')",
            (f"{_HW}_HP-none", _HW),
        )
    site.ctx.api.catalog.refresh()
    node = site.project.add_device(
        product.product_ref_id,
        f"{_HW}_HP-none",
        "",
        None,
        product=DeviceProduct(product_name="Power Supply"),
    )
    assert node is not None
    row = site.row(node)
    assert (row.commissioning, row.commissioning_tooltip, row.loaded_count) == (
        "",
        "",
        -1,
    )
    assert not row.needs_attention
    assert site.project.pending_download_text(node) == ""
    async with Client(build_server(site.ctx)) as client:
        device = await _data(client, "project_get_device", node_id=node)
    assert device["pending_download_parts"] == []
    # The other device keeps its own state.
    _check(site, _ALL)


def _lose_product_data(site: _Site) -> None:
    """Delete the only product from the catalog, as the Catalog window does."""
    catalog = site.ctx.api.catalog
    (product,) = catalog.get_products()
    deletion = catalog.delete_product(product.product_ref_id)
    assert deletion is not None
    site.project.forget_deleted_product(deletion, rebuild=True)
    assert site.project.devices == []


async def _check_without_product_data(site: _Site, node: int) -> None:
    """The overview, the tree, Health and MCP all say that the device has no product data."""
    row, project = site.row(node), site.project
    assert row.product_data_missing and row.needs_attention
    assert row.issue_summary.startswith("product data missing")
    # The trees mark these devices.
    assert node in {d.node_id for d in project.unloaded_devices}
    found = [
        f
        for f in HealthService(project).findings()
        if f.check == CHECK_MISSING_APPLICATION and f.device_node_id == node
    ]
    assert len(found) == 1 and found[0].message == row.issues[0][1]
    async with Client(build_server(site.ctx)) as client:
        device = await _data(client, "project_get_device", node_id=node)
        listed = await _data(client, "project_list_devices")
        health = await _data(client, "project_health", checks=["missing_application"])
    assert device["product_data_missing"] is True
    (item,) = [i for i in listed["items"] if i["node_id"] == node]
    assert item["product_data_missing"] is True
    assert node in [i["device_node_id"] for i in health["items"]]


@pytest.mark.parametrize("reopened", [False, True])
async def test_a_device_without_product_data_has_a_row(
    site: _Site, tmp_path: Path, reopened: bool
) -> None:
    """Also several of one product, next to one that is there."""
    lost = [site.add("Lost 1"), site.add("Lost 2")]
    project = site.project
    project.record_download(lost[0], "par", _SERIAL)
    project.record_download(lost[1], "full", _SERIAL)
    addresses = {d.node_id: d.individual_address for d in project.devices}
    if reopened:
        project.close()
        with sqlite3.connect(tmp_path / "p.xknx") as db:
            db.executemany(
                "UPDATE devices SET hardware2program_ref_id = 'M-0008_H-missing_HP-0000',"
                " application_program_ref_id = NULL WHERE id = ?",
                [(node,) for node in lost],
            )
        project.open(tmp_path / "p.xknx")
        assert site.overview.skipped_count() == 2
        assert not site.row().product_data_missing
    else:
        _lose_product_data(site)
        assert site.overview.skipped_count() == 3
    assert {r.node_id for r in site.overview.rows()} == {site.node, *lost}
    for node, name, missing in (
        (lost[0], "Lost 1", _ALL - {_PARAMETERS}),
        (lost[1], "Lost 2", set[str]()),
    ):
        row = site.row(node)
        assert (row.name, row.individual_address) == (name, addresses[node])
        _check(site, missing, node)
        await _check_mcp(site, node)
        # Loaded completely, it is not "OK" either.
        await _check_without_product_data(site, node)


async def test_a_parked_device_without_product_data_shows_its_line(site: _Site) -> None:
    loaded = site.add("Loaded")
    unassigned = site.add("Unassigned", unassigned=True)
    for node in (site.node, loaded):
        site.project.park_device(node)
    assert site.row().individual_address == ""
    # As in the trees, with and without product data.
    place = site.project.parked_address(site.node)
    assert place.endswith(".-")
    assert site.row(loaded).address_text == site.row().address_text == place
    _lose_product_data(site)
    assert site.row(loaded).address_text == site.row().address_text == place
    assert site.row(unassigned).address_text == ""
    for node in (site.node, unassigned):
        await _check_without_product_data(site, node)


async def test_importing_the_product_makes_the_row_a_normal_one(site: _Site) -> None:
    site.project.record_download(site.node, "full", _SERIAL)
    before = site.row()
    assert not before.product_data_missing
    _lose_product_data(site)
    await _check_without_product_data(site, site.node)
    site.ctx.api.catalog.import_knxprod(_fixture())
    site.project.refresh_catalog_resolution()
    assert site.row() == before
    assert site.overview.skipped_count() == 0
    async with Client(build_server(site.ctx)) as client:
        device = await _data(client, "project_get_device", node_id=site.node)
        health = await _data(client, "project_health", checks=["missing_application"])
    assert device["product_data_missing"] is False and health["count"] == 0


def test_a_coupler_with_an_outdated_filter_table_is_not_shown_as_loaded(
    lines: _TwoLines, reopen: Callable[..., ProjectService]
) -> None:
    project = reopen()
    overview = CockpitService(project)

    def coupler() -> CockpitRow:
        (row,) = [r for r in overview.rows() if r.node_id == lines.coupler]
        return row

    assert _missing(coupler()) == set() and coupler().loaded_count == 5
    _link_both(project, lines, "1/0/9")
    # As in MCP: the group communication brings the table.
    assert project.pending_downloads()[lines.coupler] == (_GROUPS,)
    assert _missing(coupler()) == {_GROUPS} and coupler().loaded_count == 4
    assert PROJECT.FILTER_TABLE_PENDING in coupler().issue_summary
    assert project.pending_download_text(lines.coupler) == PROJECT.FILTER_TABLE_PENDING
    _load(project, lines.coupler)
    assert _missing(coupler()) == set() and coupler().loaded_count == 5


@pytest.mark.parametrize("loaded", [set[str](), {_ADDRESS}, _ALL - {_PARAMETERS}, _ALL])
async def test_an_imported_project_keeps_the_state_of_its_devices(
    site: _Site, tmp_path: Path, loaded: set[str]
) -> None:
    """The flags as a .knxproj of another program has them."""
    project = site.project
    serials = {site.node: _SERIAL, site.add("New", no_address=True): _OTHER_SERIAL}
    for node, serial in serials.items():
        project.set_device_commissioning(
            node,
            serial_number=serial_to_project(serial),
            last_download="2026-01-24T11:38:26.8111136Z",
            **{flag: part in loaded for flag, part in LOADED_PARTS.items()},
        )
    inputs = project.export_inputs()
    project.close()
    export_knxproj(
        tmp_path / "p.xknx",
        tmp_path / "p.knxproj",
        module_arguments=inputs.module_arguments,
        group_object_trees=inputs.group_object_trees,
    )
    project.import_knxproj(tmp_path / "p.knxproj", tmp_path / "imported.xknx")
    imported = {d.name: d for d in project.devices}
    assert imported["Button"].individual_address
    assert not imported["New"].individual_address
    for name, serial in (("Button", _SERIAL), ("New", _OTHER_SERIAL)):
        node = imported[name].node_id
        _check(site, _ALL - loaded, node)
        await _check_mcp(site, node)
        assert serial_text(serial) in site.row(node).commissioning_tooltip


# --- the rows -------------------------------------------------------------


def test_no_task_starts_while_the_rows_are_built(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A task that took the project between two reads left every device as "OK"."""
    project, started = site.project, list[bool]()
    held, done = threading.Event(), threading.Event()
    device_links = project.device_links

    def task() -> None:
        started.append(project.io_lock.acquire(blocking=False))
        held.set()
        if started[-1]:
            done.wait(60)
            project.io_lock.release()

    worker = threading.Thread(target=task)

    def read() -> Any:
        if not held.is_set():
            worker.start()
            assert held.wait(60)
        return device_links()

    monkeypatch.setattr(project, "device_links", read)
    try:
        row = site.row()
    finally:
        done.set()
        worker.join(60)
    assert started == [False]
    assert row.needs_attention and row.loaded_count == 0
    # The lock is free again.
    assert not project.loading


def test_a_row_opens_its_device(site: _Site) -> None:
    second = site.add("Second")
    shown = Mock()
    site.project.focus_editor = shown  # type: ignore[method-assign]
    plugin = CockpitPlugin(site.ctx.api)
    plugin._select(second)
    selected = site.project.selected_device
    assert selected is not None and selected.node_id == second
    shown.assert_called_once_with()
    # A device that is gone meanwhile leaves the selection.
    site.project.remove_device(site.node)
    plugin._select(site.node)
    selected = site.project.selected_device
    assert selected is not None and selected.node_id == second
    shown.assert_called_once_with()


@pytest.mark.parametrize("panel", ["overview", "health"])
def test_a_click_on_a_device_without_product_data_says_what_to_do(
    site: _Site, panel: str
) -> None:
    _lose_product_data(site)
    api, told = site.ctx.api, list[str]()
    api.warn = told.append
    shown = Mock()
    site.project.focus_editor = shown  # type: ignore[method-assign]
    if panel == "overview":
        click = CockpitPlugin(api)._select
    else:
        click = HealthPlugin(api)._navigate
    click(site.node)
    (text,) = told
    row = site.row()
    assert text == (
        f"{row.individual_address}  Button: {PROJECT.DEVICE_PRODUCT_DATA_MISSING}"
    )
    shown.assert_not_called()
    # Nothing to tell of a device that is gone meanwhile.
    site.project.remove_device(site.node)
    click(site.node)
    assert len(told) == 1
