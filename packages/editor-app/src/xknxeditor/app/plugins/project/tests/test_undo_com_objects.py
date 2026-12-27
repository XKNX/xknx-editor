"""Undo and redo of a step that changes the group objects of a device more than once, as a
parameter applied to several channels does."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

_PRODUCT = (
    Path(__file__).resolve().parents[8]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)
_APP_ID = "M-0008_A-7072-21-5CC3-O000A"
# The function of the first button; "2" takes a group object away from its channel.
_FUNCTION = f"{_APP_ID}_MD-1_M-100_MI-1_UP-3_R-6"


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.import_knxprod(_PRODUCT)
    product = next(p for p in catalog.get_products() if p.application_id == _APP_ID)
    app = catalog.get_application(_APP_ID)
    assert app is not None
    service = ProjectService(catalog)
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    service.add_device(
        product.product_ref_id, product.hardware2program_ref_id, "Buttons", app
    )
    yield service
    service.close()


def _state(proj: ProjectService) -> list[tuple[list[tuple[int, str]], dict[str, str]]]:
    """The group objects and stored parameters of each device."""
    pid = proj._pid
    assert pid is not None
    return [
        (
            sorted((co.id, co.ref_id) for co in device.com_objects),
            {p.ref_id: p.value for p in device.parameters},
        )
        for device in proj._svc.devices(pid)
    ]


def _set_function(proj: ProjectService, value: str) -> None:
    proj.set_param_in_channels(proj.devices[0], _FUNCTION, value)


def _in_two_channels(proj: ProjectService) -> None:
    _set_function(proj, "2")


def _there_and_back(proj: ProjectService) -> None:
    with proj.one_undo_step("Both"):
        _set_function(proj, "2")
        _set_function(proj, "3")


def _then_removed(proj: ProjectService) -> None:
    with proj.one_undo_step("Both"):
        _set_function(proj, "2")
        proj.remove_device(proj.devices[0].node_id)


@pytest.mark.parametrize(
    ("step", "objects"),
    [(_in_two_channels, [2]), (_there_and_back, [4]), (_then_removed, [])],
    ids=["two_channels", "there_and_back", "then_removed"],
)
def test_group_objects_after_undo_and_redo(
    proj: ProjectService, step: Callable[[ProjectService], None], objects: list[int]
) -> None:
    before = _state(proj)
    assert [len(found) for found, _parameters in before] == [4]
    step(proj)
    after = _state(proj)
    assert [len(found) for found, _parameters in after] == objects
    for _ in range(3):
        assert proj.undo()
        assert _state(proj) == before
        assert proj.redo()
        assert _state(proj) == after
