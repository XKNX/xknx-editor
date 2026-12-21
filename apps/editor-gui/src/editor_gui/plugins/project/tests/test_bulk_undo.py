"""A bulk action is one undo step (#445): one Undo takes back all the links of "Link All",
every copy of Extended Copy with its group addresses, and all group addresses created for a
device's group objects."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from editor_gui.plugins.catalog.tests.test_delete_product import _project_with_device
from editor_gui.plugins.project.extended_copy import ExtendedCopyOptions, General
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.service import ProjectService


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


def _plugin(proj: ProjectService) -> ProjectPlugin:
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    log = SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None)
    plugin._api = SimpleNamespace(project=proj, log=log)  # type: ignore[attr-defined]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return plugin


def _device(proj: ProjectService) -> Any:
    return proj.devices[0]


def _linked(proj: ProjectService, objects: list[Any]) -> int:
    return sum(len(proj.get_links_for_com_object(co.db_id)) for co in objects)


def test_link_all_keeps_device_cache_and_is_undone_in_one_step(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = _device(proj)
    objects = [co for co in device.get_visible_com_objects() if co.db_id is not None][
        :2
    ]
    assert len(objects) == 2
    gas = [proj.create_group_address(None, name) for name in ("A", "B")]
    assert all(ga is not None for ga in gas)
    devices = proj.devices
    sync_product_data = Mock()
    monkeypatch.setattr(proj, "_sync_product_data", sync_product_data)

    count, errors = _plugin(proj)._ml_link_ga_co(  # pyright: ignore[reportPrivateUsage]
        [(co, ga) for co, ga in zip(objects, gas, strict=True)]
    )
    assert (count, errors) == (2, [])
    assert _linked(proj, objects) == 2
    assert proj.history()[0].display_text == "Linked 2 objects to group addresses"
    assert proj.devices is devices
    sync_product_data.assert_not_called()

    assert proj.undo()
    assert _linked(proj, objects) == 0
    # The group addresses were there before: only the links are taken back.
    assert {g.id for g in proj.group_addresses} >= set(gas)  # type: ignore[arg-type]
    assert proj.redo()
    assert _linked(proj, objects) == 2


def test_mass_linking_two_objects_keeps_device_cache(proj: ProjectService) -> None:
    devices = proj.devices
    src, dst = [
        co for co in devices[0].get_visible_com_objects() if co.db_id is not None
    ][:2]

    assert _plugin(proj).mass_link_objects([(src, dst, "", "Link")]) == (1, [])
    assert proj.devices is devices
    assert len(proj.group_addresses) == 1
    assert _linked(proj, [src, dst]) == 2


def test_empty_undo_step_keeps_device_cache_and_redo(proj: ProjectService) -> None:
    assert proj.create_group_address(None, "A") is not None
    assert proj.undo()
    devices = proj.devices
    revision = proj.revision

    with proj.one_undo_step():
        pass

    assert proj.devices is devices
    assert proj.revision == revision
    assert proj.redo()
    assert len(proj.group_addresses) == 1


def test_extended_copy_is_undone_in_one_step(proj: ProjectService) -> None:
    device = _device(proj)
    # A linked object, so each copy gets a new group address of its own.
    first = next(co for co in device.get_visible_com_objects() if co.db_id is not None)
    ga = proj.create_group_address("1/1/10", "Switch")
    assert ga is not None
    proj.link_com_object_to_ga(first.db_id, ga, is_sending=True)
    before_devices = len(proj.devices)
    before_gas = len(proj.group_addresses)

    created, errors = _plugin(proj).tools_extended_copy(
        [device.node_id],
        ExtendedCopyOptions(count=2, associations=General.CREATE),
    )
    assert (created, errors) == (2, [])
    assert len(proj.devices) == before_devices + 2
    assert len(proj.group_addresses) > before_gas
    assert proj.history()[0].display_text == "Created 2 copies"

    assert proj.undo()
    assert len(proj.devices) == before_devices
    assert len(proj.group_addresses) == before_gas
    assert proj.redo()
    assert len(proj.devices) == before_devices + 2


def test_created_group_addresses_are_undone_in_one_step(proj: ProjectService) -> None:
    devices = proj.devices
    device = devices[0]
    objects = [co for co in device.get_visible_com_objects() if co.db_id is not None][
        :3
    ]
    before = len(proj.group_addresses)

    _plugin(proj).auto_create_gas(device, objects)
    assert len(proj.group_addresses) == before + len(objects)
    assert proj.devices is devices

    assert proj.undo()
    assert len(proj.group_addresses) == before
    assert _linked(proj, objects) == 0


@contextmanager
def _hold_io_lock(proj: ProjectService) -> Iterator[None]:
    # The lock is reentrant, so a background thread must own it.
    with ThreadPoolExecutor(max_workers=1) as worker:
        assert worker.submit(proj.io_lock.acquire, timeout=5).result()
        try:
            yield
        finally:
            worker.submit(proj.io_lock.release).result()


@pytest.mark.parametrize("release_before_failure", [False, True])
def test_atomic_rollback_while_importing(
    proj: ProjectService, release_before_failure: bool
) -> None:
    assert proj.create_group_address("1/1/1", "Keep") is not None
    assert proj.create_group_address("1/1/2", "Redo") is not None
    assert proj.undo()
    history = proj.history()

    with ExitStack() as stack:
        stack.enter_context(_hold_io_lock(proj))
        with (
            pytest.raises(ValueError, match="rejected"),
            proj.one_undo_step(atomic=True),
        ):
            assert proj.create_group_address("2/2/2", "Failed") is not None
            if release_before_failure:
                stack.close()
            raise ValueError("rejected")

    assert [ga.address for ga in proj.group_addresses] == ["1/1/1"]
    assert proj.history() == history
    assert proj.redo()
    assert [ga.address for ga in proj.group_addresses] == ["1/1/1", "1/1/2"]
    assert not proj.redo()
