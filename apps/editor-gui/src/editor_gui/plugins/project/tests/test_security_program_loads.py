"""Edits that compare the security tables or ask whether a group object must be secured read the
security digests of the programs: a program dropped to save memory is not loaded for them."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.bulk_undo_support import (
    _join_group,
    _secure_pair,
)
from xknxeditor.namespaces.intermediate.com_object_security_requirements_t import (
    ComObjectSecurityRequirements,
)
from xknxeditor.prod import application as applications
from xknxeditor.prod.application import Application
from xknxeditor.proj.core import application_digest as digests


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    budget = applications.resident_budget()
    applications.set_resident_budget(0)
    yield service
    applications.set_resident_budget(budget)
    service.close()


@pytest.fixture
def loads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The programs loaded, in order."""
    loaded: list[str] = []
    resolve = Application._resolve  # pyright: ignore[reportPrivateUsage]

    def counted(self: Application, *, with_tree: bool, pin: bool = False) -> object:
        if self._program is None:  # pyright: ignore[reportPrivateUsage]
            loaded.append(self.id)
        return resolve(self, with_tree=with_tree, pin=pin)

    monkeypatch.setattr(Application, "_resolve", counted)
    return loaded


def _reopened(proj: ProjectService, path: Path) -> None:
    """The project open as in a new process: no program and no digest in memory."""
    _ = proj.devices
    proj.close()
    applications.unload_idle_applications()
    digests._security_cache.clear()  # pyright: ignore[reportPrivateUsage]
    proj.open(path, "test")


def _linked_pair(proj: ProjectService) -> tuple[int, list[int]]:
    """Links two secure devices to a secured group address. The device in the clear besides
    them, and the group addresses: the secured one, then free ones."""
    first, second = _secure_pair(proj)
    clear = proj.clone_device(first)[0]
    device = proj.find_device_by_node_id(clear)
    assert device is not None
    proj.set_secure_commissioning(device, False)
    created = [proj.create_group_address(None, f"GA {n}") for n in range(4)]
    addresses = [ga for ga in created if ga is not None]
    for node in (first, second):
        _join_group(proj, node, addresses[0])
    return clear, addresses


def test_links_and_structural_edits_load_no_program(
    proj: ProjectService, tmp_path: Path, loads: list[str]
) -> None:
    clear, (secured, *free) = _linked_pair(proj)
    _reopened(proj, tmp_path / "p.xknx")
    device = proj.find_device_by_node_id(clear)
    assert device is not None
    objects = [co.db_id for co in device.com_objects if co.db_id is not None]
    loads.clear()

    assert proj.link_com_object_to_ga(objects[0], free[0]) is not None
    # After a structural change the security context is a new one.
    assert proj.set_group_address_address(secured, "0/0/99")
    assert proj.create_group_address(None, "New") is not None
    assert proj.link_com_object_to_ga(objects[0], free[1]) is not None
    assert loads == []


def test_the_table_limits_load_no_program(
    proj: ProjectService, tmp_path: Path, loads: list[str]
) -> None:
    clear, (secured, *_free) = _linked_pair(proj)
    _reopened(proj, tmp_path / "p.xknx")
    device = proj.find_device_by_node_id(clear)
    assert device is not None
    (com_object, *_) = [co.db_id for co in device.com_objects if co.db_id is not None]
    loads.clear()

    # Each fills the tables of the devices on the group address, which are compared with what
    # their application allows.
    assert proj.set_secure_commissioning(device, True)
    assert proj.link_com_object_to_ga(com_object, secured) is not None
    proj.set_group_address_security(secured, "Off")
    proj.set_group_address_security(secured, "On")
    assert loads == []


def test_a_catalog_from_before_the_digests_loads_each_program_once(
    proj: ProjectService, tmp_path: Path, loads: list[str]
) -> None:
    clear, (_secured, *free) = _linked_pair(proj)
    for path in tmp_path.rglob("application_digests/*.json.gz"):
        path.unlink()
    _reopened(proj, tmp_path / "p.xknx")
    device = proj.find_device_by_node_id(clear)
    assert device is not None
    objects = [co.db_id for co in device.com_objects if co.db_id is not None]
    loads.clear()

    for ga in free:
        assert proj.link_com_object_to_ga(objects[0], ga) is not None
        applications.unload_idle_applications()
    assert len(loads) == 1


def test_an_object_that_requires_security_is_not_linked_in_the_clear(
    proj: ProjectService, tmp_path: Path
) -> None:
    (device,) = proj.devices
    assert device.app is not None
    com_object = next(co.db_id for co in device.com_objects if co.db_id is not None)
    ga = proj.create_group_address(None, "GA")
    assert ga is not None
    # No available product requires it: change the program and read its digest again.
    for ref in device.app.tree_builder().idx.com_object_refs.values():
        ref.security_required = ComObjectSecurityRequirements.AUTH
    for path in tmp_path.rglob("application_digests/*.json.gz"):
        path.unlink()
    digests._security_cache.clear()  # pyright: ignore[reportPrivateUsage]

    refused: list[str] = []
    link = proj.link_com_object_to_ga(com_object, ga, on_refused=refused.append)
    assert link is None
    assert refused == [S.GA_SECURE_REQUIRED]
