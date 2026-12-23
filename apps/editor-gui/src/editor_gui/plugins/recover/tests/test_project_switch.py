"""Another project opened while devices are recovered: a device added to the project before is
replaced by the result of a search again only there. Database ids start again in every project, so
its id means another device in the next one."""

from __future__ import annotations

import dataclasses
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.tests.test_device_config_copy_paste import (
    _APP_ID,
    _add,
    _fixture,
)
from editor_gui.plugins.recover.service import RecoverEntry, RecoverService
from xknxeditor.recover import RecoveredDevice, RecoveredParameters

_PARAMETER = "_MD-1_M-100_MI-1_P-149_R-142"


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The empty project A and project B with one device."""
    folder = tmp_path_factory.mktemp("projects")
    catalog = CatalogService(folder / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "project"))
    project.new(folder / "A.xknx")
    project.new(folder / "B.xknx")
    _add(project, catalog, "B device")
    project.close()
    return folder


class Recovery:
    """The recovery with project A open and the device 1.1.3, whose result does not fit what was
    read off it."""

    def __init__(self, files: Path, folder: Path) -> None:
        for name in ("A.xknx", "B.xknx", "c.xknxcatalog"):
            shutil.copy(files / name, folder / name)
        self.folder = folder
        catalog = CatalogService(folder / "c.xknxcatalog")
        self.project = ProjectService(catalog)
        self.project.set_logger(Logger(LogService(), "project"))
        api: Any = SimpleNamespace(
            project=self.project, connection=SimpleNamespace(master=None)
        )
        self.service = RecoverService(api)
        product = next(p for p in catalog.get_products() if p.application_id == _APP_ID)
        application = catalog.get_application(_APP_ID)
        assert application is not None
        self.parameter = f"{application.program.id}{_PARAMETER}"
        self.entry = RecoverEntry(
            address="1.1.3",
            mask_version=0x07B0,
            application=application,
            product_ref_id=product.product_ref_id,
            hardware2program_ref_id=product.hardware2program_ref_id,
            product_name="Recovered",
            recovered=RecoveredDevice(
                address="1.1.3",
                application_id=application.id,
                device_address=0x1103,
                group_addresses=[],
                links=[],
                group_objects={},
                parameters=RecoveredParameters(
                    values={}, unknown=[], differing_bytes=3, limited=True
                ),
            ),
        )
        self.service.entries = [self.entry]
        self.open("A")

    def open(self, letter: str) -> None:
        self.project.open(self.folder / f"{letter}.xknx")

    def devices(self) -> list[tuple[int, str, str | None]]:
        """The devices of the open project: id, name and the value of the parameter found."""
        return [
            (
                device.node_id,
                device.name,
                next(
                    (
                        ref.value
                        for ref in device.parameter_instance_refs
                        if ref.ref_id == self.parameter
                    ),
                    None,
                ),
            )
            for device in self.project.devices
        ]

    def finish_search(self) -> None:
        search = self.service._search  # pyright: ignore[reportPrivateUsage]
        assert search is not None
        search.result(timeout=10)
        self.service.poll()


@pytest.fixture
def recovery(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Recovery]:
    made = Recovery(files, tmp_path)

    def search(device: RecoveredDevice, *_args: Any, **_kwargs: Any) -> RecoveredDevice:
        return dataclasses.replace(
            device,
            parameters=RecoveredParameters(values={made.parameter: "5"}, unknown=[]),
        )

    monkeypatch.setattr("editor_gui.plugins.recover.service.search_again", search)
    yield made
    made.project.close()


def _other_project(recovery: Recovery) -> None:
    recovery.open("B")


def _reopened(recovery: Recovery) -> None:
    # The file may have been changed meanwhile, by a restored backup or another editor.
    recovery.open("A")


def _same_project(_recovery: Recovery) -> None:
    pass


def _saved_as(recovery: Recovery) -> None:
    recovery.project.save_as(recovery.folder / "copy.xknx")


@pytest.mark.parametrize("automatic", [False, True], ids=["by hand", "automatic"])
@pytest.mark.parametrize("running", [False, True], ids=["before", "while running"])
@pytest.mark.parametrize(
    "switch", [_other_project, _reopened], ids=["other project", "opened again"]
)
def test_search_again_leaves_the_devices_of_another_session_alone(
    recovery: Recovery,
    switch: Callable[[Recovery], None],
    running: bool,
    automatic: bool,
) -> None:
    service = recovery.service
    service.auto_apply = automatic
    if automatic:
        service.poll()
    else:
        assert service.apply_to_open_project() == 1
    # The id of the device added is one of a device in project B too.
    assert [device[0] for device in recovery.devices()] == [1]
    if running:
        service.start_search_again()
        switch(recovery)
    else:
        switch(recovery)
        service.start_search_again()
    before, cursor = recovery.devices(), recovery.project.cursor
    assert [device[0] for device in before] == [1]
    recovery.finish_search()
    # Nor is it added there by itself in the frames after that.
    service.poll()
    assert recovery.devices() == before
    assert recovery.project.cursor == cursor
    # The result itself is kept.
    assert recovery.entry.recovered is not None
    assert recovery.entry.recovered.parameters.complete


@pytest.mark.parametrize("between", [_same_project, _saved_as], ids=["now", "save as"])
def test_search_again_replaces_the_device_in_its_own_project(
    recovery: Recovery, between: Callable[[Recovery], None]
) -> None:
    assert recovery.service.apply_to_open_project() == 1
    ((_id, name, value),) = recovery.devices()
    assert value != "5"
    recovery.service.start_search_again()
    between(recovery)
    recovery.finish_search()
    assert [device[1:] for device in recovery.devices()] == [(name, "5")]
