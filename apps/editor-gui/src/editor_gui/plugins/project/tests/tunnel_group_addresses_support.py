from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from editor_gui.plugins.project.tests.device_resolution_support import _open
from editor_gui.plugins.project.tests.filter_table_unloaded_devices_support import (
    _device,
    _shown,
)
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _as_coupler,
    _two_lines,
    _TwoLines,
    _with_filter_table,
)
from xknxeditor.app.plugins.project.tests.tunnel_group_addresses_support import (
    _FIRST,
    with_tunnels,
)


@dataclass
class _Site:
    project: ProjectService
    lines: _TwoLines

    def ga(self, address: str) -> int:
        return next(g.id for g in self.project.group_addresses if g.address == address)

    def change(self, ref: str = _FIRST, **change: list[int]) -> set[int] | None:
        return self.project.change_bus_interface_group_addresses(
            self.lines.inside, ref, **change
        )

    def load_coupler(self) -> None:
        """What the editor records after a download of the coupler."""
        coupler = self.lines.coupler
        communication = self.project.group_communication_for(
            _device(self.project, coupler)
        )
        assert communication is not None
        self.project.record_download(
            coupler, "full", filter_table=communication.filter_table
        )

    def table(self) -> list[str]:
        return _shown(self.project, self.lines.coupler)


@pytest.fixture
def site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Site]:
    """The lines of ``_two_lines``, all loaded. The device 1.1.5 behind the coupler 1.1.0 is the
    interface: its first tunnel has the address 1.1.251, the second one none."""
    with_tunnels(monkeypatch)
    _with_filter_table(monkeypatch)
    lines = _two_lines(tmp_path)
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    _as_coupler(catalog)
    project = _open(catalog, lines.path)
    project.set_additional_address(lines.inside, 1, "1.1.251")
    project.set_additional_address_name(lines.inside, 1, "Home Assistant")
    project.set_additional_address(lines.inside, 2, None)
    project.record_download(lines.inside, "full")
    assert project.pending_downloads() == {}
    yield _Site(project, lines)
    project.close()
    catalog._service.close()
