"""The list of the group addresses and their tree come from one read, which is kept until an edit
that can change them, and show every change."""

from __future__ import annotations

import random
from collections.abc import Callable, Iterator
from copy import deepcopy
from pathlib import Path

import pytest
from editor_mcp.tests.server_support import _build, _data
from fastmcp import Client
from sqlalchemy import event

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo
from xknxeditor.proj.models import GroupAddress


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    for address in ("1/1/2", "1/1/1", "2/0/1"):
        proj.create_group_address(address, f"GA {address}")
    yield proj
    proj.close()


def _in_tree(nodes: list[GroupRangeInfo]) -> Iterator[GroupAddressInfo]:
    for node in nodes:
        yield from node.group_addresses
        yield from _in_tree(node.children)


def _check_current(proj: ProjectService) -> dict[str, str]:
    """That the list and the tree show what the project holds now; the names by address."""
    pid = proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    listed = proj.group_addresses
    tree = proj.get_group_range_tree()
    # Each of them read on its own, past the list that is kept.
    state = proj._svc._state(pid)  # pyright: ignore[reportPrivateUsage]
    ids = state.session.query(GroupAddress.id).order_by(GroupAddress.id).all()
    stored = [proj._svc.group_address(pid, ga_id) for (ga_id,) in ids]  # pyright: ignore[reportPrivateUsage]
    assert tree == proj._svc.group_ranges(pid, 0)  # pyright: ignore[reportPrivateUsage]
    assert sorted(_in_tree(tree), key=lambda ga: ga.id) == stored
    assert [
        (g.id, g.raw, g.address, g.name, g.data_secure, g.security_mode, g.forced_by)
        for g in listed
    ] == [
        (g.id, g.address, g.text, g.name, g.data_secure, g.security_mode, g.forced_by)
        for g in stored
    ]
    return {g.address: g.name for g in listed}


@pytest.mark.parametrize("tree_first", [False, True])
def test_the_list_and_the_tree_share_one_read(
    project: ProjectService, tree_first: bool
) -> None:
    project.create_group_address("2/0/2", "One more")
    reads: list[str] = []

    def record(*args: object) -> None:
        if "group_addresses.central" in str(args[2]):
            reads.append(str(args[2]))

    pid = project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    engine = project._svc._state(pid).engine  # pyright: ignore[reportPrivateUsage]
    event.listen(engine, "before_cursor_execute", record)
    try:
        for _ in range(2):
            if tree_first:
                assert project.get_group_range_tree()
            assert project.group_addresses
            assert project.get_group_range_tree()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert len(reads) == 1


def test_edits_that_leave_the_addresses_alone_keep_both(tmp_path: Path) -> None:
    _catalog, project, _product = _project_with_device(tmp_path)
    try:
        ga = project.create_group_address("1/1/1", "Light")
        assert ga is not None
        device = project.devices[0]
        com_object = next(co for co in device.com_objects if co.db_id is not None)
        listed, tree = project.group_addresses, project.get_group_range_tree()
        revision = project.revision
        assert project.create_space(None, "Building", "House") is not None
        project.set_device_name(device.node_id, device.name, "Renamed")
        assert project.undo() and project.redo()
        assert project.revision > revision
        assert project.get_group_range_tree() is tree
        assert project.group_addresses is listed
        _check_current(project)

        assert project.link_com_object_to_ga(com_object.db_id, ga)
        assert project.get_group_range_tree() is not tree
        _check_current(project)
    finally:
        project.close()


def test_a_new_or_deleted_address_keeps_the_other_entries(
    project: ProjectService,
) -> None:
    created: list[int | None] = []
    steps: dict[str, tuple[Callable[[], object], int]] = {
        "create": (
            lambda: created.append(project.create_group_address("1/1/3", "New")),
            1,
        ),
        "delete": (
            lambda: project.remove_group_address(project.group_address_ids("1/1/1")[0]),
            0,
        ),
        "undo": (project.undo, 1),
        "redo": (project.redo, 0),
        "delete a group": (
            lambda: project.remove_group_range(project.get_group_range_tree()[1].id),
            0,
        ),
    }
    for name, (step, made) in steps.items():
        kept = project.group_addresses
        before = {id(ga) for ga in kept}
        step()
        after = project.group_addresses
        assert after is not kept and len(after) != len(kept), name
        assert sum(id(ga) not in before for ga in after) == made, name
        _check_current(project)


def test_a_group_without_addresses_shows_in_the_tree_and_goes_again(
    project: ProjectService,
) -> None:
    def groups() -> list[str]:
        _check_current(project)
        return sorted(group.name for group in project.get_group_range_tree())

    before = groups()
    empty = project.create_group_range(None, "Empty")
    assert empty is not None and groups() == sorted([*before, "Empty"])
    assert project.undo() and groups() == before
    assert project.redo() and groups() == sorted([*before, "Empty"])
    project.remove_group_range(empty)
    assert groups() == before


def test_only_the_entry_of_a_changed_address_is_made_again(tmp_path: Path) -> None:
    _catalog, project, _product = _project_with_device(tmp_path)
    try:
        gas = [project.create_group_address(f"1/1/{n}", f"GA {n}") for n in range(1, 6)]
        com_object = next(
            co for co in project.devices[0].com_objects if co.db_id is not None
        )
        ga = gas[2]
        assert ga is not None and com_object.db_id is not None
        com_object_id = com_object.db_id
        link: list[int | None] = []
        steps: dict[str, Callable[[], object]] = {
            "rename": lambda: project.rename_group_address(ga, "Lamp"),
            "renumber": lambda: project.set_group_address_address(ga, "1/1/99"),
            "link": lambda: link.append(
                project.link_com_object_to_ga(com_object_id, ga)
            ),
            "undo": project.undo,
            "redo": project.redo,
        }
        for name, step in steps.items():
            before = project.group_addresses
            step()
            after = project.group_addresses
            made = [
                new.id for old, new in zip(before, after, strict=True) if old is not new
            ]
            assert made == [ga], name
            _check_current(project)
        # What goes or comes has all of them made again.
        project.remove_group_address(ga)
        assert len(_check_current(project)) == 4
        assert project.undo()
        assert len(_check_current(project)) == 5
    finally:
        project.close()


@pytest.mark.parametrize("seed", range(6))
def test_random_edits_show_in_both(tmp_path: Path, seed: int) -> None:
    """With undo and redo, edits taken back, and a change to another project and back."""
    rng = random.Random(seed)
    _catalog, project, _product = _project_with_device(tmp_path)
    path = project.path
    assert path is not None
    other = tmp_path / "other.xknx"
    try:
        for n in range(1, 6):
            project.create_group_address(f"1/1/{n}", f"GA {n}")

        def edit() -> None:
            ids = [g.id for g in project.group_addresses]
            if not ids or rng.random() < 0.15:
                address = (
                    f"{rng.randrange(1, 4)}/{rng.randrange(3)}/{rng.randrange(1, 200)}"
                )
                project.create_group_address(address, "New")
                return
            ga = rng.choice(ids)
            objects = [
                co.db_id
                for d in project.devices
                for co in d.com_objects
                if co.db_id is not None
            ]
            links = [
                link.id
                for co in objects
                for link in project.get_links_for_com_object(co)
            ]
            groups = [g.id for g in project.get_group_range_tree()]
            steps: list[Callable[[], object]] = [
                lambda: project.rename_group_address(ga, f"Name {rng.random()}"),
                lambda: project.set_group_address_address(
                    ga, f"{rng.randrange(1, 4)}/1/{rng.randrange(1, 200)}"
                ),
                lambda: project.set_group_address_dpt(
                    ga, rng.choice(["1.001", "5.001"])
                ),
                lambda: project.set_group_address_central(ga, rng.random() < 0.5),
                lambda: project.set_element_security(
                    "group_range", rng.choice(groups), rng.choice(["Off", "Auto"])
                ),
                lambda: project.remove_group_address(ga),
            ]
            if objects:
                steps += 3 * [
                    lambda: project.link_com_object_to_ga(rng.choice(objects), ga)
                ]
            if links:
                steps.append(
                    lambda: project.unlink_com_object_from_ga(rng.choice(links))
                )
            rng.choice(steps)()

        for _ in range(40):
            kind = rng.random()
            if kind < 0.6:
                edit()
            elif kind < 0.75:
                project.undo()
            elif kind < 0.85:
                project.redo()
            elif kind < 0.95:
                with (
                    pytest.raises(RuntimeError, match="stop"),
                    project.one_undo_step(atomic=True),
                ):
                    edit()
                    _check_current(project)
                    edit()
                    raise RuntimeError("stop")
            else:
                if other.exists():
                    project.open(other)
                else:
                    project.new(other)
                    project.create_group_address("1/1/1", "Other")
                _check_current(project)
                edit()
                _check_current(project)
                project.open(path)
            _check_current(project)
    finally:
        project.close()


def test_other_products_have_the_security_decided_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What is secured depends on which devices are couplers and which bus interfaces they have,
    as the catalog tells: without any write to the project."""
    catalog, project, _product = _project_with_device(tmp_path)
    try:
        project.create_group_address("1/1/1", "Light")
        _check_current(project)
        asked: list[str | None] = []
        monkeypatch.setattr(project, "_coupler_device", lambda ref: asked.append(ref))
        device = project.devices[0]
        assert project.set_device_individual_address(
            device.node_id, device.individual_address, "1.1.0"
        )
        _ = project.group_addresses
        asked.clear()
        _ = project.group_addresses
        assert not asked
        catalog.generation += 1
        _ = project.group_addresses
        assert asked
        asked.clear()
        project.refresh_catalog_resolution()
        _ = project.group_addresses
        assert asked
    finally:
        project.close()


def test_reading_one_leaves_the_other_as_it_was(project: ProjectService) -> None:
    listed = project.group_addresses
    before = deepcopy(listed)
    tree = project.get_group_range_tree()
    assert listed == before
    # The list keeps the order of the ids, the tree has the order of the addresses.
    assert [g.address for g in listed] == ["1/1/2", "1/1/1", "2/0/1"]
    assert [g.text for g in _in_tree(tree)] == ["1/1/1", "1/1/2", "2/0/1"]


def test_edits_undo_and_redo_show_in_both(project: ProjectService) -> None:
    before = _check_current(project)
    first = project.group_addresses[0].id
    project.rename_group_address(first, "Light")
    assert _check_current(project)["1/1/2"] == "Light"
    main = project.get_group_range_tree()[0]
    assert project.set_element_security("group_range", main.id, "Off") is None
    _check_current(project)
    assert project.undo() and project.undo()
    assert _check_current(project) == before
    assert project.redo()
    assert _check_current(project)["1/1/2"] == "Light"
    # Read between the edits of one undo step, and after a failure took them back.
    names = _check_current(project)
    with pytest.raises(ValueError, match="stop"), project.one_undo_step(atomic=True):
        project.create_group_address("3/0/1", "New")
        assert "3/0/1" in _check_current(project)
        raise ValueError("stop")
    assert _check_current(project) == names


def test_another_project_shows_its_own_addresses(
    project: ProjectService, tmp_path: Path
) -> None:
    _check_current(project)
    first = tmp_path / "p.xknx"
    project.new(tmp_path / "other.xknx")
    assert _check_current(project) == {}
    project.create_group_address("5/0/1", "Other")
    assert _check_current(project) == {"5/0/1": "Other"}
    project.open(first)
    assert set(_check_current(project)) == {"1/1/1", "1/1/2", "2/0/1"}


def test_imported_addresses_show_in_both(
    project: ProjectService, tmp_path: Path
) -> None:
    _check_current(project)
    path = tmp_path / "gas.csv"
    path.write_text(
        '"Main";"";"";"4/-/-"\n"";"Middle";"";"4/0/-"\n"";"";"Lamp";"4/0/1"\n'
    )
    assert project.import_group_addresses(path)[0] == 1
    assert _check_current(project)["4/0/1"] == "Lamp"


async def test_a_batch_shows_in_both(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        _check_current(project)
        create = {
            "op": "create_group_address",
            "params": {"address": "1/1/1", "name": "Light"},
        }
        rename = {
            "op": "rename_group_address",
            "params": {"group_address": "1/1/1", "name": "Lamp"},
        }
        await _data(client, "project_batch", operations=[create, rename])
        assert _check_current(project) == {"1/1/1": "Lamp"}
        failing = {
            "op": "rename_group_address",
            "params": {"group_address": "7/7/7", "name": "Missing"},
        }
        rename["params"]["name"] = "Other"
        result = await _data(client, "project_batch", operations=[rename, failing])
        assert result["rolled_back"]
        assert _check_current(project) == {"1/1/1": "Lamp"}
