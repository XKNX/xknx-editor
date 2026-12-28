"""Which edits require another read of the project's group object links."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import event

from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.service import ProjectService


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    _, project, _ = _project_with_device(tmp_path)
    try:
        co = project.devices[0].com_objects[0].db_id
        ga = project.create_group_address("1/1/1", "Light")
        assert co is not None and ga is not None
        assert project.link_com_object_to_ga(co, ga) is not None
        yield project
    finally:
        project.close()


def test_renames_do_not_read_links_again(project: ProjectService) -> None:
    building = project.create_space(None, "Building", "House")
    room = project.create_space(building, "Room", "Kitchen")
    assert room is not None
    pid = project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    engine = project._svc._state(pid).engine  # pyright: ignore[reportPrivateUsage]
    reads: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def record(*args: object) -> None:
        reads.append(str(args[2]))

    (link,) = project.device_links()
    project.rename_space(room, "Office")
    assert project.device_links() == [link]
    project.rename_group_address(link.group_address_id, "Lamp")
    assert project.device_links() == [link]
    assert sum("JOIN com_object_links" in sql for sql in reads) == 1
    reads.clear()
    assert project.device_links() == [link]
    assert reads == []


def test_bulk_removal_and_history(project: ProjectService) -> None:
    (link,) = project.device_links()
    ga = project.create_group_address("1/1/2", "Second")
    assert ga is not None
    co = link.com_object_id
    assert project.link_com_object_to_ga(co, ga, is_sending=True) is not None
    both = project.device_links()
    assert [row.is_sending for row in both] == [False, True]
    assert (
        project.remove_links([a.id for a in project.get_links_for_com_object(co)])
        is None
    )
    assert not project.device_links()
    assert project.undo()
    assert project.device_links() == both
    assert project.redo()
    assert not project.device_links()


def test_restore_and_switch(project: ProjectService, tmp_path: Path) -> None:
    backup = tmp_path / "backup.xknx"
    project.copy_to(backup)
    (link,) = project.device_links()
    assert project.remove_group_addresses([link.group_address_id]) is None
    assert not project.device_links()
    project.replace_with(backup, None)
    assert project.device_links() == [link]
    project.new(tmp_path / "other.xknx")
    assert not project.device_links()


def test_inherited_flags_after_an_edit(project: ProjectService) -> None:
    (link,) = project.device_links()
    co = project.devices[0].com_objects[0]
    # The application can change its flags in place when evaluated again.
    co.flags.read = not link.read
    project.rename_group_address(link.group_address_id, "Lamp")
    assert project.device_links()[0].read == co.flags.read
