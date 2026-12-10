"""With "Apply Changes to All Channels" (#469), a parameter edit is made in every other channel
with the same parameters too, as one undo step, so one undo takes it back in all of them."""

from __future__ import annotations

from pathlib import Path

import pytest

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import ProjectService

_PROG = "M-0008_A-7072-21-5CC3-O000A_MD-1"
# "Use disabling function" (a checkbox) of the two channels, M-100 and M-200.
_FIRST = f"{_PROG}_M-100_MI-1_P-135_R-136"
_SECOND = f"{_PROG}_M-200_MI-1_P-135_R-136"
# "Debounce time" (a number) of the two channels.
_DEBOUNCE = f"{_PROG}_M-100_MI-1_UP-35_R-137"
_DEBOUNCE_SECOND = f"{_PROG}_M-200_MI-1_UP-35_R-137"


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = (
            parent / "packages" / "prod" / "tests" / "fixtures"
        ) / "gira_2gang_button_interface.knxprod"
        if candidate.exists():
            return candidate
    raise FileNotFoundError("gira_2gang_button_interface.knxprod not found")


@pytest.fixture
def project(tmp_path: Path) -> tuple[ProjectService, int]:
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    service = ProjectService(catalog)
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    product = catalog.get_products()[0]
    device_id = service.add_device(
        product.product_ref_id,
        product.hardware2program_ref_id,
        "Gira",
        catalog.get_application(product.application_id),
    )
    assert device_id is not None
    return service, device_id


def _value(service: ProjectService, device_id: int, ref_id: str) -> str | None:
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    return device.get_param_value(ref_id)


def test_the_edit_is_made_in_every_channel_as_one_undo_step(
    project: tuple[ProjectService, int],
) -> None:
    service, device_id = project
    device = service.find_device_by_node_id(device_id)
    assert device is not None

    assert service.set_param_in_channels(device, _FIRST, "1") == [_SECOND]
    assert _value(service, device_id, _FIRST) == "1"
    assert _value(service, device_id, _SECOND) == "1"

    assert service.undo()
    assert _value(service, device_id, _FIRST) == "0"
    assert _value(service, device_id, _SECOND) == "0"


def test_a_rejected_value_changes_no_channel(
    project: tuple[ProjectService, int],
) -> None:
    service, device_id = project
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    before = _value(service, device_id, _DEBOUNCE_SECOND)

    with pytest.raises(ValueError):
        service.set_param_in_channels(device, _DEBOUNCE, "not a number")
    assert _value(service, device_id, _DEBOUNCE_SECOND) == before
