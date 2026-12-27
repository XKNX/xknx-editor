from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from editor_gui.plugins.project.tests.device_resolution_support import _open
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _as_coupler,
    _lose_product,
    _two_lines,
    _TwoLines,
    _with_filter_table,
)
from xknxeditor.download.filter_table import addresses_in_filter_table


@pytest.fixture
def lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _TwoLines:
    _with_filter_table(monkeypatch)
    return _two_lines(tmp_path)


@pytest.fixture
def reopen(
    lines: _TwoLines, tmp_path: Path, request: pytest.FixtureRequest
) -> Callable[..., ProjectService]:
    """Open the project with the product data of the given devices missing."""

    def _reopen(*missing: int) -> ProjectService:
        _lose_product(lines.path, *missing)
        catalog = CatalogService(tmp_path / "c.xknxcatalog")
        _as_coupler(catalog)
        project = _open(catalog, lines.path)
        request.addfinalizer(catalog._service.close)
        request.addfinalizer(project.close)
        assert {d.node_id for d in project.unloaded_devices} == set(missing)
        return project

    return _reopen


def _device(project: ProjectService, node_id: int) -> Device:
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    return device


def _shown(project: ProjectService, node_id: int) -> list[str]:
    table = project.coupler_filter_table(node_id)
    assert table is not None
    return [entry.address for entry in table.entries]


def _downloaded(project: ProjectService, node_id: int) -> list[int]:
    communication = project.group_communication_for(_device(project, node_id))
    assert communication is not None and communication.filter_table is not None
    return addresses_in_filter_table(communication.filter_table)
