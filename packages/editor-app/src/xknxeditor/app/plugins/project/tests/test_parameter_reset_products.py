"""Resetting the parameters of real devices gives them what a device added new has: a push-button
interface made of modules, whose application sets values itself, and the devices of an imported
project."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.parameter_reset_support import (
    device_of,
    modules_of,
    objects_of,
    rows_of,
    values_of,
)
from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.prod.parser_v2.ui import UiParameter
from xknxeditor.prod.parser_v2.ui.channel_parameters import flatten_parameters
from xknxeditor.prod.parser_v2.ui.parameter import EnumWidget

_PACKAGES = Path(__file__).resolve().parents[8] / "packages"
_GIRA = _PACKAGES / "prod/tests/fixtures/gira_2gang_button_interface.knxprod"
_IMPORTED = _PACKAGES / "proj/tests/fixtures/xknx_test_project_no_password.knxproj"
_GIRA_APP = "M-0008_A-7072-21-5CC3-O000A"


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    yield service
    service.close()


def _other_value(parameter: UiParameter) -> str | None:
    if not isinstance(parameter.widget, EnumWidget):
        return None
    options = [str(choice.value) for choice in parameter.widget.choices]
    others = [value for value in options if value != parameter.value]
    return others[-1] if others else None


def _change_much(project: ProjectService, node_id: int) -> int:
    """Set each choice the device shows to its last other option, and those this shows; how many
    took it."""
    seen: set[str] = set()
    changed = 0
    while True:
        shown = flatten_parameters(device_of(project, node_id).get_ui())
        parameter = next(
            (
                p
                for p in shown
                if p.ref_id not in seen
                and p.access is Access.READ_WRITE
                and _other_value(p) is not None
            ),
            None,
        )
        if parameter is None or len(seen) >= 60:
            return changed
        seen.add(parameter.ref_id)
        value = _other_value(parameter)
        assert value is not None
        try:
            project.set_param(device_of(project, node_id), parameter.ref_id, value)
        except ValueError:
            continue
        changed += 1


def _link_all(project: ProjectService, node_id: int) -> None:
    for number, co in enumerate(device_of(project, node_id).get_visible_com_objects()):
        assert co.db_id is not None
        address = project.create_group_address_value(0x7000 + number, co.name)
        assert address is not None
        project.link_com_object_to_ga(co.db_id, address)


def _links(project: ProjectService, node_id: int) -> set[tuple[int, int]]:
    return {
        (row["com_object_id"], row["group_address_id"])
        for row in rows_of(project, node_id)
        if "is_sending" in row
    }


def _add_new(project: ProjectService, node_id: int) -> int:
    """Another device of the same product and application, as the catalog adds it."""
    info = project.get_device_info(node_id)
    assert info is not None and project.pid is not None
    new = project.add_device(
        info.product_ref_id,
        info.hardware2program_ref_id,
        "New",
        device_of(project, node_id).app,
    )
    assert new is not None
    return new


def _check_reset(project: ProjectService, node_id: int) -> None:
    assert _change_much(project, node_id) > 3
    _link_all(project, node_id)
    before, links = rows_of(project, node_id), _links(project, node_id)
    values = values_of(project, node_id)

    reset = project.reset_parameters(node_id)

    assert reset is not None and reset.parameters
    left = _links(project, node_id)
    assert left < links or (left == links and not reset.links)
    assert len(links - left) == len(reset.links)
    new = _add_new(project, node_id)
    assert values_of(project, node_id) == values_of(project, new)
    assert objects_of(project, node_id) == objects_of(project, new)
    assert modules_of(project, node_id) == modules_of(project, new)
    assert project.undo()  # the new device
    assert project.undo()
    assert rows_of(project, node_id) == before
    assert values_of(project, node_id) == values


def test_a_push_button_interface_made_of_modules(
    project: ProjectService, tmp_path: Path
) -> None:
    catalog = project.catalog
    catalog.import_knxprod(_GIRA)
    product = next(p for p in catalog.get_products() if p.application_id == _GIRA_APP)
    project.new(tmp_path / "p.xknx")
    node_id = project.add_device(
        product.product_ref_id,
        product.hardware2program_ref_id,
        "Buttons",
        catalog.get_application(_GIRA_APP),
    )
    assert node_id is not None
    _check_reset(project, node_id)


def test_reset_and_undo_after_opening_the_project_again(
    project: ProjectService, tmp_path: Path
) -> None:
    path = tmp_path / "p.xknx"
    project.import_knxproj(_IMPORTED, path)
    node_id = project.devices[0].node_id
    _change_much(project, node_id)
    _link_all(project, node_id)
    before = rows_of(project, node_id)
    assert project.reset_parameters(node_id) is not None
    after, values = rows_of(project, node_id), values_of(project, node_id)

    project.close()
    project.open(path)
    assert values_of(project, node_id) == values
    assert rows_of(project, node_id) == after
    assert project.undo()
    assert rows_of(project, node_id) == before
    assert project.redo()
    assert rows_of(project, node_id) == after


def test_the_devices_of_an_imported_project(
    project: ProjectService, tmp_path: Path
) -> None:
    project.import_knxproj(_IMPORTED, tmp_path / "p.xknx")
    node_ids = [device.node_id for device in project.devices]
    assert node_ids
    for node_id in node_ids:
        _check_reset(project, node_id)
