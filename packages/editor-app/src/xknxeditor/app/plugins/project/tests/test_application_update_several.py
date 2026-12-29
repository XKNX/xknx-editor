"""Updating the application program of several devices in one step: every device ends as with an
update of its own, one undo brings all back, and one that cannot be updated keeps no other from
it."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.app_change import (
    ApplicationUpdates,
    NotUpdated,
)
from xknxeditor.app.plugins.project.tests.application_update_defaults_support import (
    NEW,
    OLD,
    OLD_PROGRAM,
    application,
    project_with_device,
    ref,
    target,
)
from xknxeditor.app.plugins.project.tests.application_update_loads_support import (
    fill_project,
)
from xknxeditor.proj import ProjectWriteError

# What each device of the project has stored, by parameter number.
_STORED: tuple[dict[int, str], ...] = (
    {4: "2", 5: "1"},
    {},
    {1: "2", 8: "3.5"},
    {5: "2", 6: "1"},
)


@pytest.fixture
def project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ProjectService]:
    """Devices of the old application, each set, named and described differently."""
    service = project_with_device(tmp_path, monkeypatch)
    old = application(OLD, 1)
    for n in range(1, len(_STORED)):
        assert service.add_device("M-00FA_H-1-1_P-1", OLD_PROGRAM, f"Device {n}", old)
    for device, stored in zip(_devices(service)[1:], _STORED[1:], strict=True):
        if stored:
            service.edit_params(
                device, [(ref(OLD, n), v) for n, v in stored.items()], mode="raw"
            )
        service.set_device_description(device.node_id, "", f"Room {device.node_id}")
    monkeypatch.setattr(
        service,
        "local_update_target",
        lambda d: target() if d.app is not None and d.app.id == OLD else None,
    )
    yield service
    service.close()


def _devices(project: ProjectService) -> list[Any]:
    return sorted(project.devices, key=lambda d: d.node_id)


def _ids(project: ProjectService) -> list[int]:
    return [d.node_id for d in _devices(project)]


def _state(project: ProjectService) -> dict[int, Any]:
    """What the project stores of every device."""
    assert project._pid is not None
    return {
        row.id: (
            row.name,
            row.description,
            row.hardware2program_ref_id,
            sorted((p.ref_id, p.value) for p in row.parameters),
        )
        for row in project._svc.devices(project._pid)
    }


def _names(project: ProjectService) -> list[str]:
    return [entry.display_text for entry in project.history()]


def _failing_for(
    project: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
    node_id: int,
    error: Exception,
) -> None:
    """The update of ``node_id`` fails with ``error`` once its application has changed."""
    calculate = project._calculate_anew

    def fail(node_ids: Any, *, now: bool = False) -> None:
        if node_id in node_ids and now:
            raise error
        calculate(node_ids, now=now)

    monkeypatch.setattr(project, "_calculate_anew", fail)


def test_the_devices_end_as_with_an_update_of_each(project: ProjectService) -> None:
    before = _state(project)
    ids = _ids(project)
    single = [
        project.update_application(d)
        for d in [project.find_device_by_node_id(n) for n in ids]
        if d is not None
    ]
    expected = _state(project)
    assert expected != before
    for _ in ids:
        assert project.undo()
    assert _state(project) == before

    made = project.update_applications(ids)
    assert _state(project) == expected
    assert [d.result for d in made.updated] == single
    assert [d.node_id for d in made.updated] == ids
    assert (made.failed, made.without_update, made.again) == ((), (), ())
    values = {
        d.node_id: [d.dynamic_ui.get_value(ref(NEW, n)) for n in (1, 4, 5, 8)]
        for d in _devices(project)
    }
    # They were set differently, and stay so.
    assert len({tuple(v) for v in values.values()}) == 3


def test_it_is_one_step_that_names_the_number(project: ProjectService) -> None:
    before = _state(project)
    start = project.cursor
    ids = _ids(project)
    project.update_applications(ids)
    after = _state(project)
    assert S.HISTORY_UPDATE_APPS(4).format(count=4) in _names(project)
    assert project.undo()
    assert _state(project) == before
    assert project.cursor == start
    assert project.redo()
    assert _state(project) == after


def test_a_single_device_is_named_as_before(project: ProjectService) -> None:
    made = project.update_applications(_ids(project)[:1])
    assert len(made.updated) == 1
    assert _names(project)[0] == S.HISTORY_EV_CHANGE_APP
    assert project.undo()
    assert all(d.app is not None and d.app.id == OLD for d in project.devices)


def test_devices_without_an_update_are_left_alone(project: ProjectService) -> None:
    first, *others = _ids(project)
    device = project.find_device_by_node_id(first)
    assert device is not None and project.update_application(device)
    state = _state(project)[first]
    made = project.update_applications([first, *others, 9999])
    assert [d.node_id for d in made.updated] == others
    assert [d.node_id for d in made.without_update] == [first]
    assert made.failed == ()
    assert _state(project)[first] == state


@pytest.mark.parametrize("which", [0, 2, 3])
def test_a_device_that_fails_loses_only_its_own_edits(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch, which: int
) -> None:
    ids = _ids(project)
    before = _state(project)
    failing = ids[which]
    with monkeypatch.context() as patch:
        _failing_for(project, patch, failing, RuntimeError("broken"))
        made = project.update_applications(ids)
    (failed,) = made.failed
    assert (failed.node_id, failed.why) == (failing, NotUpdated.FAILED)
    assert "broken" in failed.reason
    assert [d.node_id for d in made.updated] == [n for n in ids if n != failing]
    after = _state(project)
    assert [n for n in ids if after[n] == before[n]] == [failing]
    # The device can still be used, and one undo brings back the others.
    device = project.find_device_by_node_id(failing)
    assert device is not None and device.app is not None and device.app.id == OLD
    assert project.undo()
    assert _state(project) == before


def test_a_change_that_cannot_be_written_ends_and_takes_back_all(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _ids(project)
    before, start = _state(project), project.cursor
    _failing_for(
        project, monkeypatch, ids[1], ProjectWriteError(cast(Any, None), "disk full")
    )
    with pytest.raises(ProjectWriteError):
        project.update_applications(ids)
    assert _state(project) == before
    assert project.cursor == start


def test_a_device_being_programmed_is_named_and_the_others_updated(
    project: ProjectService,
) -> None:
    ids = _ids(project)
    told: list[str] = []
    project.set_programming_guard(
        lambda node: "it is being programmed" if node in (None, ids[1]) else None,
        told.append,
    )
    made = project.update_applications(ids)
    (failed,) = made.failed
    assert (failed.node_id, failed.why, failed.reason) == (
        ids[1],
        NotUpdated.PROGRAMMING,
        "it is being programmed",
    )
    assert len(made.updated) == 3
    # The caller tells it, with the others.
    assert told == []
    # An update of the device alone tells it itself.
    device = project.find_device_by_node_id(ids[1])
    assert device is not None and project.update_application(device) is None
    assert told == ["it is being programmed"]


def test_a_version_that_cannot_be_read_is_told_apart(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(project._catalog, "get_application", lambda _app_id: None)
    made = project.update_applications(_ids(project))
    assert {d.why for d in made.failed} == {NotUpdated.NOT_READABLE}
    assert {d.reason for d in made.failed} == {S.UPDATE_APP_NOT_READABLE}
    assert not made.updated


def test_a_device_without_product_data_is_named(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.device import UnloadedDevice

    missing = UnloadedDevice(
        node_id=77,
        name="Lost",
        product_name="",
        individual_address="1.1.77",
        program_ref=None,
        description="",
    )
    monkeypatch.setattr(ProjectService, "unloaded_devices", [missing])
    made = project.update_applications([77, _ids(project)[0]])
    (failed,) = made.failed
    assert (failed.node_id, failed.why) == (77, NotUpdated.NOT_READABLE)
    assert "Lost" in failed.name
    assert len(made.updated) == 1


@pytest.mark.parametrize("asked", [1, 3, 5])
def test_cancel_takes_back_everything(project: ProjectService, asked: int) -> None:
    """Asked before each device and after the last one."""
    ids = _ids(project)
    # A step undone before stays there to redo.
    project.set_device_description(_ids(project)[0], "", "Undone")
    undone = _state(project)
    assert project.undo()
    before, start = _state(project), project.cursor
    calls: list[None] = []

    def canceled() -> bool:
        calls.append(None)
        return len(calls) >= asked

    made = project.update_applications(ids, canceled=canceled)
    assert made == ApplicationUpdates(canceled=True)
    assert _state(project) == before
    assert project.cursor == start
    assert all(d.app is not None and d.app.id == OLD for d in project.devices)
    assert project.redo()
    assert _state(project) == undone


def test_the_progress_counts_the_devices_with_an_update(
    project: ProjectService,
) -> None:
    ids = _ids(project)
    device = project.find_device_by_node_id(ids[0])
    assert device is not None and project.update_application(device)
    told: list[tuple[int, int]] = []
    project.update_applications(ids, lambda done, total, _: told.append((done, total)))
    assert told == [(0, 3), (1, 3), (2, 3)]


@pytest.fixture
def versions(tmp_path: Path) -> Iterator[ProjectService]:
    """Devices of several products and versions, from a real catalog."""
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    service = ProjectService(catalog)
    service.set_logger(Logger(LogService(), "project"))
    fill_project(tmp_path, catalog, service)
    yield service
    service.close()


def _by_name(project: ProjectService) -> Callable[..., list[int]]:
    ids = {d.name: d.node_id for d in project.devices}
    return lambda *names: [ids[name] for name in names]


def test_each_device_gets_the_version_that_replaces_its_own(
    versions: ProjectService,
) -> None:
    ids = _by_name(versions)
    made = versions.update_applications(d.node_id for d in versions.devices)
    assert sorted(d.result.new_version for d in made.updated if d.result) == [
        3,
        3,
        4,
        64,
    ]
    assert sorted(d.node_id for d in made.without_update) == sorted(
        ids("Newest version", "Only version", "Newer version that does not replace it")
    )
    # Version 4 replaces 3 only: one step at a time, and it is told that there is more.
    assert sorted(made.again) == sorted(
        ids("Several newer versions", "Not the first version")
    )
    assert sorted(versions.devices_with_update(made.again)) == sorted(made.again)


def test_the_devices_of_the_same_version(versions: ProjectService) -> None:
    ids = _by_name(versions)
    device = next(d for d in versions.devices if d.name == "Not the first version")
    assert versions.devices_of_same_version(device) == ids("Not the first version")
    assert device.app is not None
    assert versions.add_device(
        "M-00FA_H-1-1_P-1", "M-00FA_H-1-1_HP-0001-02-0000", "Second", device.app
    )
    device = next(d for d in versions.devices if d.name == "Second")
    assert sorted(versions.devices_of_same_version(device)) == sorted(
        _by_name(versions)("Not the first version", "Second")
    )


def test_each_program_is_looked_up_once(
    versions: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The device settings ask for all selected devices, again after every edit."""
    first = next(d for d in versions.devices if d.name == "Not the first version")
    assert first.app is not None
    for n in range(5):
        assert versions.add_device(
            "M-00FA_H-1-1_P-1", "M-00FA_H-1-1_HP-0001-02-0000", f"Like {n}", first.app
        )
    like = versions.devices_of_same_version(first)
    asked: list[int] = []
    find = versions.local_update_target

    def counted(device: Any) -> Any:
        asked.append(device.node_id)
        return find(device)

    monkeypatch.setattr(versions, "local_update_target", counted)
    assert versions.devices_with_update(like) == like
    assert len(like) == 6 and len(asked) == 1


def test_while_another_thread_holds_the_project_nothing_is_read(
    project: ProjectService,
) -> None:
    ids = _ids(project)
    found: list[list[int]] = []
    with project.io_lock:
        reader = threading.Thread(
            target=lambda: found.append(project.devices_with_update(ids))
        )
        reader.start()
        reader.join(30)
    assert found == [[]]
    assert project.devices_with_update(ids) == ids
