"""A device read back keeps the values read when it is added: its calculations fill in the
settings the device keeps no copy of, and never write over a value read (issue #511)."""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import Application
from xknxeditor.prod.application import parse_application_xml

APP = "M-00FA_A-0003-01-0000"
RESET, UNLOCK, DIMMING = f"{APP}_P-1_R-1", f"{APP}_P-2_R-2", f"{APP}_P-3_R-3"


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = (
            parent
            / "packages"
            / "prod"
            / "tests"
            / "fixtures"
            / "kept_stored_values_application.xml"
        )
        if candidate.exists():
            return candidate
    raise FileNotFoundError("kept_stored_values_application.xml not found")


@pytest.fixture
def app() -> Application:
    return parse_application_xml(_fixture().read_bytes(), "M-00FA")[0]


@pytest.fixture
def proj(tmp_path: Path) -> ProjectService:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    return service


def test_a_recovered_device_keeps_the_values_read(
    proj: ProjectService, app: Application
) -> None:
    # Time dependent dimming switched on, the behaviour after reset set back afterwards: the
    # device holds 4 there, which the dimming's RL transformation would set to 13.
    read = [(DIMMING, "1"), (RESET, "4"), (UNLOCK, "16")]
    node_id = proj.add_device("P-1", "HP-1", "Dimmer", app, parameters=read)
    assert node_id is not None
    # As Recover adds a device read back.
    proj.recalculate_params(node_id, [ref for ref, _ in read], stored=True)
    proj._refresh_device(node_id)  # pyright: ignore[reportPrivateUsage]
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    stored = {p.ref_id: p.value for p in device.parameter_instance_refs}
    assert {ref: stored.get(ref) for ref, _ in read} == dict(read)
    ui = device.dynamic_ui
    assert ui is not None
    assert ui.encode_to_memory()[f"{APP}_AS-0000"] == bytes([4, 16])


def test_settings_the_device_keeps_no_copy_of_are_computed(
    proj: ProjectService, app: Application
) -> None:
    read = [(RESET, "4"), (UNLOCK, "16")]
    node_id = proj.add_device("P-1", "HP-1", "Dimmer", app, parameters=read)
    assert node_id is not None
    proj.recalculate_params(node_id, [ref for ref, _ in read], stored=True)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    assert device.get_param_value(DIMMING) == "1"
    assert device.get_param_value(RESET) == "4"
