"""A group address that is in use is not created a second time: the refusal names the group
address that has it and leaves the history alone. A project that has duplicates keeps them."""

from collections.abc import Callable
from pathlib import Path

import pytest

from xknxeditor.proj import GroupAddressInUseError, ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.models import GroupAddress

_ADDRESS = 0x0901  # 1/1/1, 1/257 or 2305
_Create = Callable[[ProjectService, str, int, str], int]


def _create(svc: ProjectService, pid: str, address: int, name: str) -> int:
    return svc.create_group_address(pid, 0, address, name)


def _create_in(svc: ProjectService, pid: str, address: int, name: str) -> int:
    (group,) = svc.root_group_ranges(pid, 0)
    while group.children:
        (group,) = group.children
    return svc.create_group_address_in(pid, group.id, address, name)


def _project(
    tmp_path: Path, style: GroupAddressStyle = GroupAddressStyle.THREE_LEVEL
) -> tuple[ProjectService, str]:
    svc = ProjectService()
    return svc, svc.create(tmp_path / "p.xknx", "P-0001", group_address_style=style)


@pytest.mark.parametrize("create", [_create, _create_in])
@pytest.mark.parametrize(
    ("style", "text"),
    [
        (GroupAddressStyle.THREE_LEVEL, "1/1/1"),
        (GroupAddressStyle.TWO_LEVEL, "1/257"),
        (GroupAddressStyle.FREE, "2305"),
    ],
)
def test_an_address_in_use_is_refused(
    tmp_path: Path, create: _Create, style: GroupAddressStyle, text: str
) -> None:
    svc, pid = _project(tmp_path, style)
    light = svc.create_group_address(pid, 0, _ADDRESS, "Light")
    undone = svc.create_group_address(pid, 0, _ADDRESS + 1, "Undone")
    svc.undo(pid)
    cursor = svc.cursor(pid)

    with pytest.raises(GroupAddressInUseError) as raised:
        create(svc, pid, _ADDRESS, "Blind")

    error = raised.value
    assert (error.address, error.name, error.group_address_id) == (text, "Light", light)
    assert str(error) == (
        f"group address {text} is already in use by 'Light' (id {light})"
    )
    # No step was made: what was undone can still be done again.
    assert svc.cursor(pid) == cursor
    svc.redo(pid)
    assert [ga.id for ga in svc.group_addresses(pid)] == [light, undone]


def test_a_free_address_and_one_that_became_free_are_created(tmp_path: Path) -> None:
    svc, pid = _project(tmp_path)
    light = svc.create_group_address(pid, 0, _ADDRESS, "Light")
    _create_in(svc, pid, _ADDRESS + 1, "Blind")
    svc.remove_group_address(pid, light)
    _create_in(svc, pid, _ADDRESS, "Light again")
    assert [(ga.address, ga.name) for ga in svc.group_addresses(pid)] == [
        (_ADDRESS + 1, "Blind"),
        (_ADDRESS, "Light again"),
    ]


def test_existing_duplicates_stay_and_can_be_undone_and_redone(tmp_path: Path) -> None:
    svc, pid = _project(tmp_path)
    svc.create_group_address(pid, 0, _ADDRESS, "Light")
    second = svc.create_group_address(pid, 0, _ADDRESS + 1, "Blind")
    # As an earlier version or another program made it.
    svc.set_fields(pid, [["group_address", second, {"address": _ADDRESS}]])
    duplicates = [_ADDRESS, _ADDRESS]
    assert [ga.address for ga in svc.group_addresses(pid)] == duplicates
    svc.undo(pid)
    svc.undo(pid)
    svc.redo(pid)
    svc.redo(pid)
    assert [ga.address for ga in svc.group_addresses(pid)] == duplicates
    svc.close(pid)

    reopened = ProjectService()
    pid = reopened.open(tmp_path / "p.xknx")
    assert [ga.address for ga in reopened.group_addresses(pid)] == duplicates
    with pytest.raises(GroupAddressInUseError, match="by 'Light'"):
        reopened.create_group_address(pid, 0, _ADDRESS, "Third")


def test_a_created_duplicate_in_the_history_can_be_redone(tmp_path: Path) -> None:
    """The history of an older project holds the creation of duplicates."""
    svc, pid = _project(tmp_path)
    svc.create_group_address(pid, 0, _ADDRESS + 1, "Light")
    svc.create_group_address(pid, 0, _ADDRESS, "Blind")
    svc.undo(pid)
    # The first group address moves to the address the undone step takes.
    (light,) = svc.group_addresses(pid)
    stored = svc.row(pid, GroupAddress, light.id)
    assert stored is not None
    stored.address = _ADDRESS
    svc.redo(pid)
    assert [ga.address for ga in svc.group_addresses(pid)] == [_ADDRESS, _ADDRESS]
