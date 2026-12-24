"""Comparing two projects reads each of them once, however many devices differ, evaluates each
differing device once, and finds what reading every device on its own finds."""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.mcp.tests.test_server import (
    _build_ctx,  # pyright: ignore[reportPrivateUsage]
    _build_project_plugin,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.plugins.project import service as service_module
from editor_gui.plugins.project.device_diff import diff_devices, snapshot_device
from editor_gui.plugins.project.project_diff import (
    HIDDEN_SETTINGS,
    DetailRow,
    DeviceSnap,
    DiffCanceled,
    DiffResult,
    diff_projects,
)
from editor_gui.plugins.project.project_snapshot import read_project_snapshot
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.tests import test_application_update_loads as products
from xknxeditor.prod import application as applications
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.proj import ProjectService as CoreProjectService

_PASSWORD = "correct horse"


def _application_xml(number: int, version: int, _replaces: str) -> str:
    """An application whose Mode shows one of two group objects and a parameter; its texts and
    the objects' flags depend on the version, and later versions have a parameter more."""
    app = products._application_id(number, version)  # pyright: ignore[reportPrivateUsage]
    count = 2 if version == 1 else 3
    parameters = "".join(
        f'<Parameter Id="{app}_P-{i}" Name="P{i}" ParameterType="{app}_PT-1"'
        f' Text="Setting {i} of version {version}" Value="1" />'
        for i in range(1, count + 1)
    )
    refs = "".join(
        f'<ParameterRef Id="{app}_P-{i}_R-{i}" RefId="{app}_P-{i}" />'
        for i in range(1, count + 1)
    )
    objects = "".join(
        f'<ComObject Id="{app}_O-{i}" Name="Object {i}" Text="Object {i}" Number="{i}"'
        f' FunctionText="Switch" ObjectSize="1 Bit" DatapointType="DPST-1-1"'
        f' Priority="Low" ReadFlag="{"Disabled" if version == 1 else "Enabled"}"'
        ' WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled"'
        ' UpdateFlag="Disabled" ReadOnInitFlag="Disabled" />'
        for i in (1, 2)
    )
    object_refs = "".join(
        f'<ComObjectRef Id="{app}_O-{i}_R-{i}" RefId="{app}_O-{i}" />' for i in (1, 2)
    )
    more = f'<ParameterRefRef RefId="{app}_P-3_R-3" />' if count == 3 else ""
    return products._manufacturer(  # pyright: ignore[reportPrivateUsage]
        f"""<ApplicationPrograms><ApplicationProgram Id="{app}" ApplicationNumber="{number}"
    ApplicationVersion="{version}" ProgramType="ApplicationProgram"
    MaskVersion="MV-07B0" Name="Application {number}" LoadProcedureStyle="MergedProcedure"
    PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false"
    MinEtsVersion="5.0">
<Static><Code />
<ParameterTypes><ParameterType Id="{app}_PT-1" Name="Number">
<TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="9" />
</ParameterType></ParameterTypes>
<Parameters>{parameters}</Parameters><ParameterRefs>{refs}</ParameterRefs>
<ComObjectTable>{objects}</ComObjectTable><ComObjectRefs>{object_refs}</ComObjectRefs>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app}_PB-1" Text="General">
<ParameterRefRef RefId="{app}_P-1_R-1" />{more}
<ComObjectRefRef RefId="{app}_O-1_R-1" />
<choose ParamRefId="{app}_P-1_R-1"><when test="2">
<ParameterRefRef RefId="{app}_P-2_R-2" /><ComObjectRefRef RefId="{app}_O-2_R-2" />
</when></choose>
</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms>"""
    )


@pytest.fixture
def project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ProjectService]:
    """An open project without devices, its catalog with the versions 1 to 4 of a product."""
    monkeypatch.setattr(products, "_application_xml", _application_xml)
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.import_knxprod(
        products._write_product(tmp_path / "product.knxprod")  # pyright: ignore[reportPrivateUsage]
    )
    service = ProjectService(catalog)
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "old.xknx")
    yield service
    service.close()


def _core(project: ProjectService) -> tuple[CoreProjectService, str]:
    pid = project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    return project._svc, pid  # pyright: ignore[reportPrivateUsage]


def _add(project: ProjectService, name: str, version: int = 1) -> int:
    catalog = project._catalog  # pyright: ignore[reportPrivateUsage]
    app = catalog.get_application(products._application_id(1, version))  # pyright: ignore[reportPrivateUsage]
    program = products._program_id(1, 1, version)  # pyright: ignore[reportPrivateUsage]
    assert app is not None
    node_id = project.add_device("M-00FA_H-1-1_P-1", program, name, app)
    assert node_id is not None
    return node_id


def _set(project: ProjectService, node_id: int, parameter: int, value: str) -> None:
    device = project.find_device_by_node_id(node_id)
    assert device is not None and device.app is not None
    project.set_param(device, f"{device.app.id}_P-{parameter}_R-{parameter}", value)


def _object(project: ProjectService, node_id: int, number: int = 1) -> tuple[str, int]:
    """The ref and the database id of a group object."""
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    co = next(co for co in device.com_objects if co.number == number)
    assert co.db_id is not None
    return co.id, co.db_id


def _go_on_in_a_copy(project: ProjectService, tmp_path: Path) -> Path:
    """Go on in a copy of the project; returns the file that stays as it was."""
    before = project.working_path
    assert before is not None and project.save_as(tmp_path / "new.xknx") is not None
    return before


class _Compared:
    """The open project and the file ``other``, each on a connection of its own."""

    def __init__(self, project: ProjectService, other: Path) -> None:
        self.project = project
        path, password = project.working_path, project.project_password
        assert path is not None
        self.mine, self.other = CoreProjectService(), CoreProjectService()
        self.mine_pid = self.mine.open(path, password)
        self.other_pid = self.other.open(other, password)

    def __enter__(self) -> _Compared:
        return self

    def __exit__(self, *_args: object) -> None:
        self.mine.close(self.mine_pid)
        self.other.close(self.other_pid)

    def __call__(self, **options: Any) -> DiffResult:
        return self.project.compare_projects(
            self.mine, self.mine_pid, self.other, self.other_pid, "old", **options
        )

    def one_by_one(self) -> DiffResult:
        """The comparison as it was before: each device, link and group address that is needed
        is read on its own, and the device is evaluated anew for its parameters."""
        project = self.project

        def snapshot(svc: CoreProjectService, pid: str, device_id: int) -> Any:
            row: Any = svc.device_row(pid, device_id)
            app = project.resolve_application(
                row.hardware2program_ref_id, row.application_program_ref_id
            )
            if app is None:
                return None
            device = service_module._compute_device(  # pyright: ignore[reportPrivateUsage]
                project._device_inputs(  # pyright: ignore[reportPrivateUsage]
                    row,
                    app.id,
                    individual_address=svc.individual_address(pid, row.id) or "",
                ),
                app,
            )
            return snapshot_device(
                device,
                lambda co: [
                    (link.group_address_id, link.is_sending)
                    for link in svc.com_object_links(pid, co)
                ],
                lambda ga: svc.group_address(pid, ga).text,
            )

        def details(a: DeviceSnap, b: DeviceSnap) -> list[DetailRow]:
            mine = snapshot(self.mine, self.mine_pid, a.id)
            theirs = snapshot(self.other, self.other_pid, b.id)
            if mine is None or theirs is None:
                return []
            result = diff_devices(mine, theirs)
            return [
                DetailRow(section, r.label, r.kind, r.a, r.b)
                for section, rows in (
                    ("parameter", result.parameters),
                    ("group_object", result.com_objects),
                )
                for r in rows
                if r.kind != "same"
            ]

        return diff_projects(
            read_project_snapshot(self.mine, self.mine_pid, "current"),
            read_project_snapshot(self.other, self.other_pid, "old"),
            details,
        )


def _counted(
    monkeypatch: pytest.MonkeyPatch, compare: Callable[[], DiffResult]
) -> tuple[DiffResult, Counter[str]]:
    """What a comparison finds, with its database statements and evaluations of a device."""
    counts: Counter[str] = Counter()
    build = DynamicUI._build_ui  # pyright: ignore[reportPrivateUsage]

    def counted(self: DynamicUI, *, capture_active: bool) -> None:
        counts["evaluations"] += 1
        build(self, capture_active=capture_active)

    def statement(*_args: object) -> None:
        counts["statements"] += 1

    event.listen(Engine, "before_cursor_execute", statement)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(DynamicUI, "_build_ui", counted)
            return compare(), counts
    finally:
        event.remove(Engine, "before_cursor_execute", statement)


def test_a_differing_device_needs_no_reads_and_one_evaluation_in_each_project(
    project: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nodes = [_add(project, f"Device {i}") for i in range(6)]
    for i, node_id in enumerate(nodes):
        for number in range(3):
            ga = project.create_group_address(f"1/{i}/{number + 1}", "Light")
            assert ga is not None
            assert project.link_com_object_to_ga(_object(project, node_id)[1], ga)
    before = _go_on_in_a_copy(project, tmp_path)

    _set(project, nodes[0], 1, "2")
    with _Compared(project, before) as compare:
        one, few = _counted(monkeypatch, compare)
    for node_id in nodes[1:]:
        _set(project, node_id, 1, "2")
    with _Compared(project, before) as compare:
        all_of_them, many = _counted(monkeypatch, compare)

    assert (len(one.devices), len(all_of_them.devices)) == (1, 6)
    assert few["statements"] > 0
    assert many["statements"] == few["statements"]
    assert (few["evaluations"], many["evaluations"]) == (2, 12)


def test_each_program_is_loaded_once(
    project: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With room for one program in memory, also when the devices of several take turns."""
    nodes = [_add(project, f"Device {i}", version=1 + i % 3) for i in range(9)]
    before = _go_on_in_a_copy(project, tmp_path)
    for node_id in nodes:
        _set(project, node_id, 1, "2")
    # Opened anew, so that no device of the open project is evaluated and keeps its program.
    path = project.working_path
    assert path is not None
    project.close()
    applications.unload_idle_applications()
    project.open(path, "test")
    budget = applications.resident_budget()
    try:
        with _Compared(project, before) as compare:
            applications.set_resident_budget(0)
            applications.unload_idle_applications()
            loaded = products.count_loads(monkeypatch)
            result = compare()
    finally:
        applications.set_resident_budget(budget)
    assert all(entry.rows for entry in result.devices) and len(result.devices) == 9
    assert loaded == [
        products._application_id(1, version)  # pyright: ignore[reportPrivateUsage]
        for version in (1, 2, 3)
    ]


def test_no_evaluated_device_is_kept(
    project: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The evaluators are what takes the memory: only the one in use is there."""
    nodes = [_add(project, f"Device {i}") for i in range(3)]
    before = _go_on_in_a_copy(project, tmp_path)
    for node_id in nodes:
        _set(project, node_id, 1, "2")
    compute = service_module._compute_device  # pyright: ignore[reportPrivateUsage]
    computed: list[Any] = []

    def counted(*args: Any, **options: Any) -> Any:
        assert not any(device.evaluated for device in computed)
        computed.append(compute(*args, **options))
        return computed[-1]

    monkeypatch.setattr(service_module, "_compute_device", counted)
    with _Compared(project, before) as compare:
        assert len(compare().devices) == 3
    assert len(computed) == 6
    assert not any(device.evaluated for device in computed)


def test_the_result_is_that_of_reading_each_device_on_its_own(
    project: ProjectService, tmp_path: Path
) -> None:
    project.set_project_password(_PASSWORD)
    svc, pid = _core(project)
    names = (
        "Same",
        "Parameter",
        "Object",
        "Links",
        "Sender",
        "Flag",
        "Renamed",
        "No product data",
        "Removed",
    )
    nodes = {name: _add(project, name) for name in names}
    # The same devices with another version of the program, in turns with the others.
    updated = {name: _add(project, f"{name} 2", version=2) for name in names[:6]}
    gas = {
        address: project.create_group_address(address, f"GA {address}")
        for address in ("1/1/1", "1/1/2", "1/1/3", "1/1/4", "1/1/5", "1/1/6")
    }
    ids = {address: ga for address, ga in gas.items() if ga is not None}
    assert len(ids) == len(gas)
    for node_id in (*nodes.values(), *updated.values()):
        for address in ("1/1/1", "1/1/2"):
            assert project.link_com_object_to_ga(
                _object(project, node_id)[1], ids[address]
            )
    changed_version = _add(project, "Other version", version=3)
    _set(project, changed_version, 1, "2")
    before = _go_on_in_a_copy(project, tmp_path)
    svc, pid = _core(project)

    for group in (nodes, updated):
        _set(project, group["Parameter"], 1, "2")
        _set(project, group["Parameter"], 2, "7")
        device = project.find_device_by_node_id(group["Object"])
        assert device is not None
        ref, _ = _object(project, group["Object"])
        project.set_com_object_priority(device, ref, "High")
        project.set_com_object_description(device, ref, "Door")
        linked = _object(project, group["Links"])[1]
        assert project.link_com_object_to_ga(linked, ids["1/1/3"])
        first = svc.com_object_links(pid, linked)[0]
        assert first.group_address_id == ids["1/1/1"]
        svc.unlink_com_object(pid, first.id)
        project.set_com_object_sending(
            _object(project, group["Sender"])[1], ids["1/1/2"]
        )
        svc.set_com_object_flag(
            pid, _object(project, group["Flag"])[1], "read_flag", True
        )
    project.set_device_name(nodes["Renamed"], "Renamed", "Another name")
    _set(project, nodes["No product data"], 1, "2")
    # Added first, else it would get the address of the removed one.
    _add(project, "Added")
    project.remove_device(nodes["Removed"])
    project.create_group_address("1/1/7", "Added")
    project.set_group_address_dpt(ids["1/1/3"], "DPST-5-1")
    project.set_comment("group_address", ids["1/1/4"], "Checked")
    project.set_group_address_security(ids["1/1/5"], "On")
    project.set_group_address_central(ids["1/1/6"], True)
    # A device with another version of its program in each project, and one whose program is in
    # no catalog.
    path = project.working_path
    assert path is not None
    svc.set_fields(
        pid,
        [
            [
                "device",
                changed_version,
                {
                    "hardware2program_ref_id": products._program_id(1, 1, 4),  # pyright: ignore[reportPrivateUsage]
                    "application_program_ref_id": products._application_id(1, 4),  # pyright: ignore[reportPrivateUsage]
                },
            ]
        ],
    )
    for file in (path, before):
        with closing(sqlite3.connect(file)) as db, db:
            db.execute(
                "UPDATE devices SET hardware2program_ref_id = 'M-00FA_H-9-1_HP-1',"
                " application_program_ref_id = 'M-00FA_A-0009-01-0000' WHERE id = ?",
                (nodes["No product data"],),
            )

    with _Compared(project, before) as compare:
        result = compare()
        assert result == compare.one_by_one()

    kinds = Counter(entry.kind for entry in result.devices)
    assert kinds["added"] == kinds["removed"] == 1
    # All but the two that are the same.
    assert kinds["changed"] == len(names) + len(updated) + 1 - 3
    rows = [row for entry in result.devices for row in entry.rows]
    # What only the open project has is removed in the other one.
    assert {(row.section, row.kind) for row in rows} >= {
        ("parameter", "removed"),
        ("parameter", "changed"),
        ("group_object", "removed"),
        ("group_object", "changed"),
    }
    assert any("1/1/3" in row.current and "1/1/1" in row.other for row in rows)
    assert [e.detail for e in result.devices].count(HIDDEN_SETTINGS) >= 1
    assert {entry.key: entry.kind for entry in result.group_addresses} == {
        **{f"1/1/{number}": "changed" for number in (3, 4, 5, 6)},
        "1/1/7": "removed",
    }


def test_it_can_be_canceled_between_two_devices(
    project: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nodes = [_add(project, f"Device {i}", version=1 + i % 2) for i in range(5)]
    before = _go_on_in_a_copy(project, tmp_path)
    for node_id in nodes:
        _set(project, node_id, 1, "2")
    steps: list[tuple[int, int]] = []

    def progress(done: int, total: int) -> None:
        steps.append((done, total))

    with _Compared(project, before) as compare:
        compare(progress=progress)
        assert steps == [(done, 5) for done in range(6)]
        steps.clear()

        def canceled() -> bool:
            return len(steps) > 2

        def stopped() -> DiffResult:
            with pytest.raises(DiffCanceled):
                compare(progress=progress, canceled=canceled)
            return DiffResult([], [])

        _result, counts = _counted(monkeypatch, stopped)
    assert steps == [(0, 5), (1, 5), (2, 5)]
    assert counts["evaluations"] == 4


@pytest.mark.parametrize("cancel", [False, True])
def test_both_projects_stay_as_they_are_and_are_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancel: bool
) -> None:
    from editor_gui.plugins.project.project_diff import DiffJob

    monkeypatch.setattr(products, "_application_xml", _application_xml)
    ctx = _build_ctx(tmp_path)
    plugin = _build_project_plugin(ctx.api)
    project = ctx.api.project
    ctx.api.catalog.import_knxprod(
        products._write_product(tmp_path / "product.knxprod")  # pyright: ignore[reportPrivateUsage]
    )
    project.new(tmp_path / "old.xknx")
    try:
        node_id = _add(project, "Device")
        before = _go_on_in_a_copy(project, tmp_path)
        _set(project, node_id, 1, "2")
        path = project.working_path
        assert path is not None
        files = {file: file.read_bytes() for file in (path, before)}
        opened: list[str] = []
        closed: list[str] = []
        open_project, close_project = CoreProjectService.open, CoreProjectService.close

        def counted_open(self: CoreProjectService, *args: Any, **options: Any) -> str:
            opened.append(open_project(self, *args, **options))
            return opened[-1]

        def counted_close(self: CoreProjectService, project_id: str) -> None:
            closed.append(project_id)
            close_project(self, project_id)

        monkeypatch.setattr(CoreProjectService, "open", counted_open)
        monkeypatch.setattr(CoreProjectService, "close", counted_close)
        job = DiffJob()
        if cancel:
            monkeypatch.setattr(job, "progress", lambda *_args: job.cancel())
        outcome = plugin.tools_diff_projects(str(before), None, job)
        assert outcome.canceled is cancel
        assert outcome.error == ""
        assert (outcome.result is None) is cancel
        assert len(opened) == 2 and sorted(closed) == sorted(opened)
        assert {file: file.read_bytes() for file in files} == files
    finally:
        project.close()
