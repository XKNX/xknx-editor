"""Looking for a newer application version reads the number and the version of a device's
application from the catalog: a program dropped to save memory is not loaded for it."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.application_update_loads_support import (
    DEVICES,
    _program_id,
    count_loads,
    fill_project,
)
from xknxeditor.prod import application as applications
from xknxeditor.prod.registry import ApplicationFacts

# Hardware number -> its programs: (application number, version, ReplacesVersions).
# Device name -> its hardware, application number and version, and the version it updates to.


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    service = ProjectService(catalog)
    service.set_logger(Logger(LogService(), "project"))
    budget = applications.resident_budget()
    applications.set_resident_budget(0)
    fill_project(tmp_path, catalog, service)
    yield service
    applications.set_resident_budget(budget)
    service.close()


def _update_targets(
    project: ProjectService,
) -> dict[str, tuple[str | None, int | None]]:
    """Of each device, the program it updates to and the version the device settings show."""
    found: dict[str, tuple[str | None, int | None]] = {}
    for device in project.devices:
        target = project.local_update_target(device)
        found[device.name] = (
            target.id if target is not None else None,
            project.newer_application_version(device),
        )
    return found


_EXPECTED = {
    name: (
        _program_id(hardware, number, newer) if newer is not None else None,
        newer,
    )
    for name, (hardware, number, _, newer) in DEVICES.items()
}


def test_looking_for_newer_versions_loads_no_program(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    loads = count_loads(monkeypatch)
    assert _update_targets(project) == _EXPECTED
    assert loads == []


def test_the_result_is_the_same_with_the_programs_loaded(
    project: ProjectService,
) -> None:
    for device in project.devices:
        assert device.app is not None
        # What the comparison reads is what the program itself says.
        assert device.app.facts == ApplicationFacts.from_program(device.app.program)
    assert _update_targets(project) == _EXPECTED


def test_an_unreadable_header_falls_back_to_the_program(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As while an import holds the catalog.
    monkeypatch.setattr(
        project._catalog,  # pyright: ignore[reportPrivateUsage]
        "_application_facts",
        lambda _application_id: None,
    )
    for device in project.devices:
        assert device.app is not None
        device.app._facts = None  # pyright: ignore[reportPrivateUsage]
    loads = count_loads(monkeypatch)
    assert _update_targets(project) == _EXPECTED
    assert len(loads) == len(DEVICES)


def test_an_updated_device_and_its_undo_are_looked_up_again(
    project: ProjectService,
) -> None:
    device = next(d for d in project.devices if d.name == "Several newer versions")
    result = project.update_application(device)
    assert result is not None and result.new_version == 3

    def newer() -> int | None:
        (found,) = [d for d in project.devices if d.node_id == device.node_id]
        return project.newer_application_version(found)

    assert newer() == 4
    project.undo()
    assert newer() == 3
