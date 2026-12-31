"""A programming test of a Gira DALI gateway tells when the download would forget lamps."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.preflight_names import explain, project_under_test
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.programming import (
    classify_preflight,
    parameter_driven_bits,
    runtime_managed_addresses,
)
from xknxeditor.download.preflight import PreflightReport, SegmentDiff

from .gira_dali_support import _gateway_app

# Where the table of long addresses starts in the memory, behind its length.
_TABLE = 4 + 4


@pytest.fixture(name="gateway")
def _gateway(tmp_path: Path) -> Iterator[Device]:
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "gira.xknx")
    try:
        assert project.add_device("P", "HP", "Gira GW", _gateway_app())
        (device,) = project.devices
        yield device
    finally:
        project.close()


def test_a_lamp_the_project_does_not_know_is_a_real_difference(gateway: Device) -> None:
    """It was found on the DALI line after the project had been synced."""
    (planned,) = gateway.encode_to_memory().values()
    lamp = _TABLE + 3 * 5
    assert planned[lamp : lamp + 3] == b"\xff\xff\xff"
    current = bytearray(planned)
    current[lamp : lamp + 3] = b"\x12\x34\x56"
    report = PreflightReport(
        segments=(SegmentDiff(address=0, current=bytes(current), planned=planned),),
        properties=(),
    )
    runtime, driven = runtime_managed_addresses(gateway), parameter_driven_bits(gateway)
    classes = classify_preflight(report, runtime, driven)
    assert (classes.config_bytes, classes.runtime_bytes) == (3, 0)
    assert classes.actionable
    # The result window names the table.
    told = explain(report, runtime, driven, project_under_test(gateway))
    assert [setting.parameter.label for setting in told.settings] == ["LA"]
    assert not told.unassigned
