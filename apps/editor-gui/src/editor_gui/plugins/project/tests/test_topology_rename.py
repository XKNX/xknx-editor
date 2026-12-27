"""A renamed area, line or segment shows everywhere right away, also after undo and redo, while the
devices and the group addresses, which do not depend on it, are not read again."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.tests.server_support import _build, _data
from fastmcp import Client
from sqlalchemy import event

from editor_gui.plugins.cockpit.service import CockpitService
from editor_gui.plugins.project.tests.device_reuse_support import _project
from xknxeditor.app.plugins.health.service import HealthService
from xknxeditor.app.plugins.project.project_model import build_project_model
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj import export_knxproj

_KINDS = ["area", "line", "segment"]


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    """Two devices on line 1.1, which has a sub-segment, and two group addresses."""
    service, _ids = _project(tmp_path)
    line = next(ln for ln in _lines(service) if ln.line_number == 1)
    assert service.add_segment(line.id, "Before") is not None
    for address in ("1/1/1", "1/1/2"):
        assert service.create_group_address(address, address) is not None
    service._finish_product_data()
    yield service
    service.close()


def _lines(proj: ProjectService) -> list[Any]:
    area = next(a for a in proj.get_areas() if a.area_number == 1)
    return proj.get_lines(area.id)


def _element(proj: ProjectService, kind: str) -> int:
    line = next(ln for ln in _lines(proj) if ln.line_number == 1)
    return {"area": line.area_id, "line": line.id, "segment": line.segments[0].id}[kind]


def _views(proj: ProjectService) -> dict[str, Any]:
    """What the views show that the project service gives them."""
    areas = proj.get_areas()
    return {
        "areas": areas,
        "lines": {area.id: proj.get_lines(area.id) for area in areas},
        "device lines": proj.device_lines(),
        "devices": [
            (d.node_id, d.individual_address, d.name, d.description, d.product_name)
            for d in proj.devices
        ],
        "line choices": proj.line_choices(),
        "segment choices": proj.segment_choices(),
        "details": {
            kind: proj.element_details(kind, _element(proj, kind)) for kind in _KINDS
        },
        "bus loads": proj.bus_loads(),
        "group addresses": [(g.id, g.address, g.name) for g in proj.group_addresses],
        "group tree": proj.get_group_range_tree(),
        "health": HealthService(proj).findings(),
        "overview": CockpitService(proj).rows(),
    }


def _read(proj: ProjectService, step: Callable[[], object]) -> list[str]:
    """The statements that read devices or group addresses while ``step`` runs and the lists
    that hold them are shown again."""
    statements: list[str] = []

    def record(*args: object) -> None:
        statement = str(args[2])
        if statement.lstrip().upper().startswith("SELECT") and (
            "FROM devices" in statement or "FROM group_addresses" in statement
        ):
            statements.append(statement)

    assert proj._pid is not None
    engine = proj._svc._state(proj._pid).engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        step()
        assert len(proj.devices) == len(proj.group_addresses) == 2
        assert proj.get_group_range_tree()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return statements


@pytest.mark.parametrize("kind", _KINDS)
def test_a_rename_reads_no_device_and_no_group_address(
    proj: ProjectService, kind: str
) -> None:
    _views(proj)
    devices, element = proj.devices, _element(proj, kind)
    revision = proj.revision
    assert _read(proj, lambda: proj.rename_element(kind, element, "New")) == []
    assert _read(proj, proj.undo) == []
    assert _read(proj, proj.redo) == []
    assert proj.revision > revision
    assert proj.devices is devices


def test_undo_of_several_renames_keeps_the_devices(proj: ProjectService) -> None:
    ids = {kind: _element(proj, kind) for kind in _KINDS}
    with proj.one_undo_step("Rename", structural=False):
        for kind, element in ids.items():
            proj.rename_element(kind, element, f"New {kind}")
    devices = proj.devices
    for step, names in (
        (proj.undo, {"segment": "Before"}),
        (proj.redo, {kind: f"New {kind}" for kind in _KINDS}),
    ):
        assert step()
        assert proj.devices is devices
        for kind, name in names.items():
            details = proj.element_details(kind, ids[kind])
            assert details is not None and details.name == name


@pytest.mark.parametrize("kind", _KINDS)
def test_the_views_show_what_a_new_read_of_everything_shows(
    proj: ProjectService, kind: str
) -> None:
    before = _views(proj)
    element = _element(proj, kind)

    def check(name: str) -> dict[str, Any]:
        shown = _views(proj)
        assert shown["details"][kind].name == name
        # A structural change has all of it built again.
        proj._bump()
        assert _views(proj) == shown
        return shown

    proj.rename_element(kind, element, "New name")
    renamed = check("New name")
    if kind != "area":
        # The choices list lines and segments, each with its name.
        assert "New name" in str(renamed["segment choices"])
    assert "New name" in str(proj.history())
    assert proj.undo()
    assert check(before["details"][kind].name) == before
    assert proj.redo()
    assert check("New name") == renamed


@pytest.mark.parametrize("kind", _KINDS)
def test_exports_have_the_new_name(
    proj: ProjectService, tmp_path: Path, kind: str
) -> None:
    def exported(number: int) -> tuple[bool, bool]:
        dest = tmp_path / f"{number}.knxproj"
        assert proj.working_path is not None
        # Older versions have no segments.
        export_knxproj(proj.working_path, dest, schema="23")
        with zipfile.ZipFile(dest) as archive:
            xml = archive.read(
                next(n for n in archive.namelist() if n.endswith("/0.xml"))
            ).decode()
        model = str(build_project_model(proj, tool_version="Test"))
        return 'Name="New name"' in xml, "New name" in model

    # The project data of the Home Assistant integration has no segments.
    in_model = kind != "segment"
    assert exported(0) == (False, False)
    proj.rename_element(kind, _element(proj, kind), "New name")
    assert exported(1) == (True, in_model)
    assert proj.undo()
    assert exported(2) == (False, False)
    assert proj.redo()
    assert exported(3) == (True, in_model)


@pytest.mark.parametrize("kind", _KINDS)
async def test_a_rename_by_an_mcp_client_shows_everywhere(
    tmp_path: Path, kind: str
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        line = next(ln for ln in _lines(project) if ln.line_number == 1)
        assert project.add_segment(line.id, "Before") is not None
        element = _element(project, kind)

        async def names() -> tuple[str, str, bool]:
            """The name in the element's details, in those of the GUI, and whether the
            topology has the new one."""
            read = await _data(
                client, "project_get_element", kind=kind, element_id=element
            )
            details = project.element_details(kind, element)
            assert details is not None
            topology = await _data(client, "project_topology")
            return read["name"], details.name, "New name" in str(topology)

        old, *_ = before = await names()
        assert before == (old, old, False)
        await _data(
            client,
            f"project_rename_{kind}",
            **{f"{kind}_id": element, "name": "New name"},
        )
        assert await names() == ("New name", "New name", True)
        await _data(client, "project_undo")
        assert await names() == before
        await _data(client, "project_redo")
        assert await names() == ("New name", "New name", True)
    project.close()
