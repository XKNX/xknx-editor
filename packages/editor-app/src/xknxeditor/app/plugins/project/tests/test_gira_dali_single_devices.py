"""The short address of a single device of a Gira DALI gateway is the one the device loads."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.gira_dali import (
    assign_single_device_sa,
    edit_ecg_groups,
    move_or_swap_project_ecg,
    read_line_config,
    read_project_line,
    remove_project_ecg,
    save_project_line,
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.dali.gira import GiraDaliProjectLine, move_or_swap_ecg
from xknxeditor.prod import Application

from .gira_dali_support import _gateway_app


class _Catalog(CatalogService):
    """A catalog that knows the gateway, for a project opened again."""

    def __init__(self, path: Path, app: Application) -> None:
        super().__init__(path)
        self._app = app

    def get_program_application_id(self, hardware_program_id: str) -> str | None:
        return self._app.id

    def get_application(self, application_id: str) -> Application | None:
        return self._app


@pytest.fixture(name="project")
def _project(tmp_path: Path) -> Iterator[ProjectService]:
    """A gateway with an ECG at the short address 0 and the single devices 1 and 2 at 0 and 1."""
    app = _gateway_app()
    project = ProjectService(_Catalog(tmp_path / "catalog.xknxcatalog", app))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "gira.xknx")
    try:
        assert project.add_device(
            "M-0008_H-C030-1_P-1", "M-0008_H-C030-1_HP-C030-22-0000", "Gira GW", app
        )
        yield project
    finally:
        project.close()


def _device(project: ProjectService) -> Device:
    (device,) = project.devices
    return device


def _line(project: ProjectService) -> GiraDaliProjectLine:
    line = read_project_line(_device(project), 0)
    assert line is not None
    return line


def _ecgs(project: ProjectService) -> list[int]:
    return [ecg.short_address for ecg in _line(project).ecgs]


def _shown(project: ProjectService) -> list[int | None]:
    singles = read_line_config(_device(project), 0).single_devices
    assert [single.device_no for single in singles] == [1, 2]
    return [single.short_address for single in singles]


def _loaded(project: ProjectService) -> list[int]:
    """The short addresses in the memory the download writes, which counts from 1."""
    (memory,) = _device(project).encode_to_memory().values()
    return [(byte & 0x7F) - 1 for byte in memory[:2]]


def _on_the_module(project: ProjectService) -> list[str | None]:
    """What the parameter pages of the single devices show."""
    device = _device(project)
    app_id = device.app.id if device.app else ""
    return [
        device.get_param_value(f"{app_id}_MD-1_M-{n}_MI-1_P-13_R-15") for n in (1, 2)
    ]


def _assign(project: ProjectService, device_no: int, short_address: int | None) -> int:
    return assign_single_device_sa(
        project, _device(project), 0, device_no, short_address, label="Assign"
    )


def _move(project: ProjectService, source: int, target: int) -> None:
    move_or_swap_project_ecg(project, _device(project), 0, source, target, label="Move")


@pytest.mark.parametrize(
    ("edit", "ecgs", "singles"),
    [
        (lambda project: _assign(project, 1, 40), [0], [40, 1]),
        (lambda project: _assign(project, 2, 63), [0], [0, 63]),
        # Both keep a short address: they change places.
        (lambda project: _assign(project, 1, 1), [0], [1, 0]),
        (lambda project: _move(project, 0, 5), [5], [5, 1]),
        (lambda project: _move(project, 0, 1), [1], [1, 0]),
    ],
    ids=["assign", "assign the last one", "assign one in use", "move", "swap"],
)
def test_an_edit_changes_what_is_loaded_in_one_undo_step(
    project: ProjectService,
    tmp_path: Path,
    edit: Callable[[ProjectService], object],
    ecgs: list[int],
    singles: list[int],
) -> None:
    assert (_ecgs(project), _shown(project), _loaded(project)) == ([0], [0, 1], [0, 1])
    edit(project)
    assert (_ecgs(project), _shown(project), _loaded(project)) == (
        ecgs,
        singles,
        singles,
    )
    assert _on_the_module(project) == [str(sa + 1) for sa in singles]
    assert project.undo()
    assert (_ecgs(project), _shown(project), _loaded(project)) == ([0], [0, 1], [0, 1])
    assert project.redo()
    project.close()
    project.open(tmp_path / "gira.xknx")
    assert (_ecgs(project), _shown(project), _loaded(project)) == (
        ecgs,
        singles,
        singles,
    )


def test_an_edit_on_the_parameter_page_is_shown_at_once(
    project: ProjectService,
) -> None:
    device = _device(project)
    assert device.app is not None
    project.edit_params(device, [(f"{device.app.id}_UP-21_R-21", "41")])
    assert _shown(project) == _loaded(project) == [40, 1]


def test_a_single_device_is_not_left_without_a_short_address(
    project: ProjectService,
) -> None:
    with pytest.raises(ValueError) as refused:
        _assign(project, 1, None)
    assert str(refused.value) == S.GIRA_DALI_SINGLE_DEVICE_KEEPS_ADDRESS
    assert _shown(project) == _loaded(project) == [0, 1]


def test_a_removed_ecg_leaves_the_short_address_of_its_single_device(
    project: ProjectService,
) -> None:
    remove_project_ecg(project, _device(project), 0, 0, label="Remove")
    assert _ecgs(project) == []
    assert _shown(project) == _loaded(project) == [0, 1]
    assert _on_the_module(project) == ["1", "2"]
    assert project.undo()
    assert _ecgs(project) == [0]


def test_the_short_address_it_has_already_is_no_edit(project: ProjectService) -> None:
    assert _assign(project, 1, 0) == 0
    assert _shown(project) == [0, 1]


def test_change_places_only_where_the_other_device_may_take_the_ecg(
    project: ProjectService,
) -> None:
    """Single device 2 would get the ECG of single device 1, which is in a group."""
    _assign(project, 1, 5)
    edit_ecg_groups(project, _device(project), 0, 0, (3,), label="Groups")
    # As a scan of the bus stores it: the ECG in the group is the one of single device 1.
    save_project_line(
        project, _device(project), move_or_swap_ecg(_line(project), 0, 5), label="Scan"
    )
    with pytest.raises(ValueError) as refused:
        _assign(project, 1, 1)
    assert str(refused.value) == S.GIRA_DALI_ERR_ECG_IN_GROUPS.format(sa=5, groups=3)
    assert _shown(project) == _loaded(project) == [5, 1]
