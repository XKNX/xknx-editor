"""A device programmed from the configuration of a manufacturer's plugin allows only a full
download: which scopes of a download it takes, and which linked devices that concerns."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.powertool_support import (
    current,
    native_project,
)
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod.application import Application

_ADDRESS_SCOPES = {
    DownloadScope.INDIVIDUAL_ADDRESS,
    DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS,
}


@pytest.fixture
def powertool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[ProjectService, int, int]:
    """A project with a PowerTool device, its node id and a group address linked with it."""
    project, node_id = native_project(tmp_path, monkeypatch)
    project.setup_plugin(current(project, node_id))
    created = project.create_group_address("1/0/1", "Light")
    assert isinstance(created, int)
    object_id = next(
        co.db_id for co in current(project, node_id).com_objects if co.db_id is not None
    )
    assert project.link_com_object_to_ga(object_id, created) is not None
    return project, node_id, created


def test_only_a_full_download_and_those_of_the_address_are_allowed(
    powertool: tuple[ProjectService, int, int],
) -> None:
    project, node_id, _ga = powertool
    device = current(project, node_id)
    allowed = {scope for scope in DownloadScope if project.allows_scope(device, scope)}
    # PARTIAL while it is not resolved, as the project is busy.
    assert allowed == {DownloadScope.FULL, DownloadScope.PARTIAL, *_ADDRESS_SCOPES}


def test_every_scope_is_allowed_without_a_plugin_that_can_be_used(
    powertool: tuple[ProjectService, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, node_id, _ga = powertool
    device = current(project, node_id)

    def unusable(_device: Device) -> None:
        raise ValueError("unreadable")

    for answer in (lambda _device: None, unusable):  # pyright: ignore[reportUnknownVariableType, reportUnknownLambdaType]
        monkeypatch.setattr(project, "plugin_capabilities", answer)
        assert all(project.allows_scope(device, scope) for scope in DownloadScope)


def test_a_linked_device_takes_a_partial_download_only_while_it_is_a_full_one(
    powertool: tuple[ProjectService, int, int],
) -> None:
    project, node_id, ga = powertool

    def full_only() -> bool:
        (device,) = project.linked_devices([ga]) or ()
        assert device.obstacle is None
        return device.full_only

    # Never loaded: a partial download loads everything.
    assert project.download_parts(node_id, DownloadScope.PARTIAL).scope is (
        DownloadScope.FULL
    )
    assert not full_only()
    project.record_download(node_id, "full")
    assert full_only()
    # Only its application and not its address is to be loaded: that is no full download either.
    project.record_download(node_id, "unload")
    assert project.download_parts(node_id, DownloadScope.PARTIAL).scope is (
        DownloadScope.APPLICATION
    )
    assert full_only()
    # Unloaded with its address, a partial download is a full one again.
    project.record_download(node_id, "unload_all")
    assert not full_only()


@pytest.mark.parametrize("data", [(), ("FunctionTexts",)])
def test_an_application_is_not_loaded_to_list_the_linked_devices(
    powertool: tuple[ProjectService, int, int],
    monkeypatch: pytest.MonkeyPatch,
    data: tuple[str, ...],
) -> None:
    """The menu asks for them in the window's frames, for a project with many devices. Data of
    another kind, such as the texts of an MDT display, is no reason either."""
    project, node_id, ga = powertool
    project.record_download(node_id, "full")
    device = current(project, node_id)
    monkeypatch.setattr(Application, "loaded", False)
    monkeypatch.setattr(
        project,
        "plugin_capabilities",
        lambda _device: pytest.fail("loads the application"),  # pyright: ignore[reportUnknownLambdaType]
    )
    rows = [SimpleNamespace(name=name) for name in data]
    monkeypatch.setattr(device, "binary_data", rows)
    (linked,) = project.linked_devices([ga]) or ()
    assert not linked.full_only
