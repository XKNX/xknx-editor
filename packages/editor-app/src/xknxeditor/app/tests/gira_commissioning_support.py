"""A project with a Gira DALI gateway, and the gateway on the bus."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.gira_dali_support import (
    _gateway_app,
    _PanelFakeProgrammer,
)
from xknxeditor.dali.gira_model import PID_COMMISSIONING, GiraCommissioningCommand


class Gateway:
    """The project, its gateway, and that one on the bus."""

    def __init__(self, project: ProjectService, device: Device) -> None:
        self.project = project
        self.node_id = device.node_id
        self.bus: Any = _PanelFakeProgrammer()

    @property
    def device(self) -> Device:
        """The device as it is now."""
        device = self.project.find_device_by_node_id(self.node_id)
        assert device is not None
        return device

    @property
    def commands(self) -> list[bytes]:
        """What was sent to the commissioning register, without locking the line."""
        return [
            data
            for _, pid, data in self.bus.writes
            if pid == PID_COMMISSIONING and data[0] != GiraCommissioningCommand.LOCK
        ]

    @property
    def tables(self) -> set[int]:
        """The tables that were written."""
        return {pid for _, pid, _ in self.bus.writes} - {PID_COMMISSIONING}

    def versions(self) -> tuple[int, int]:
        lamps = self.project.dali_lamps
        return lamps.version(self.node_id, 0), lamps.tables_version(self.node_id, 0)

    def move(self) -> None:
        """Give the device another individual address in the project."""
        assert self.project.set_device_individual_address(
            self.node_id, self.device.individual_address, "1.1.99"
        )


@contextmanager
def gateway_project(tmp_path: Path) -> Iterator[Gateway]:
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "gira.xknx")
    try:
        assert project.add_device("P", "HP", "Gateway", _gateway_app(), address=5)
        (device,) = project.devices
        yield Gateway(project, device)
    finally:
        project.close()
