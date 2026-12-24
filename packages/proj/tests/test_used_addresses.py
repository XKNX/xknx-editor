"""The group addresses in use are read once for many edits in a row (#1104), and what is given is
always the number a new read of the project gives."""

from __future__ import annotations

import random
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from pathlib import Path

import pytest
from sqlalchemy import event

from xknxeditor.proj import GroupAddressInUseError, ProjectService
from xknxeditor.proj.core.used_addresses import changes_used_addresses

_LAST = 0xFFFF


@pytest.fixture
def project(tmp_path: Path) -> Iterator[tuple[ProjectService, str]]:
    """1, 2, 4 and 2049 are in use, so 3 is the first free one."""
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-USED")
    for address in (1, 2, 4, 2049):
        svc.create_group_address(pid, 0, address, f"GA {address}")
    yield svc, pid
    for open_id in list(svc._projects):
        svc.close(open_id)


class _Rows:
    """Counts the rows fetched from the group addresses."""

    def __init__(self, svc: ProjectService, pid: str) -> None:
        self.count = 0
        self._engine = svc._state(pid).engine

    def _row(self, _cursor: object, row: tuple[object, ...]) -> tuple[object, ...]:
        self.count += 1
        return row

    def _execute(
        self, _conn: object, cursor: object, statement: str, *_: object
    ) -> None:
        if statement.startswith("SELECT") and "FROM group_addresses" in statement:
            cursor.row_factory = self._row  # type: ignore[attr-defined]  # pyright: ignore[reportAttributeAccessIssue]

    def __enter__(self) -> _Rows:
        event.listen(self._engine, "before_cursor_execute", self._execute)
        return self

    def __exit__(self, *_: object) -> None:
        event.remove(self._engine, "before_cursor_execute", self._execute)


def _next(svc: ProjectService, pid: str, installation: int = 0, start: int = 1) -> int:
    """The next free number, which is the one the database gives."""
    given = svc.next_free_group_address(pid, installation, start=start)
    used = svc.used_group_addresses(pid, installation)
    assert given == next(n for n in range(start, _LAST + 1) if n not in used)
    return given


def _create(svc: ProjectService, pid: str, installation: int = 0) -> int:
    address = _next(svc, pid, installation)
    return svc.create_group_address(pid, installation, address, f"New {address}")


def _id(svc: ProjectService, pid: str, address: int) -> int:
    (ga_id,) = svc.group_address_ids(pid, address)
    return ga_id


def _range_of(svc: ProjectService, pid: str, address: int) -> int:
    return next(
        range_id
        for range_id, ga in svc.grouped_addresses(pid)
        if ga.id == _id(svc, pid, address)
    )


def _created_rows(svc: ProjectService, pid: str, count: int) -> int:
    with svc.keep_used_addresses(pid), _Rows(svc, pid) as rows:
        for _ in range(count):
            address = svc.next_free_group_address(pid, 0)
            svc.create_group_address(pid, 0, address, "")
    return rows.count


def test_the_rows_read_do_not_grow_with_the_number_of_new_ones(
    project: tuple[ProjectService, str],
) -> None:
    svc, pid = project
    assert _created_rows(svc, pid, 10) == 4
    # Those the first ten added are in use too.
    assert _created_rows(svc, pid, 100) == 14
    assert len(svc.used_group_addresses(pid, 0)) == 114


def test_nothing_is_kept_outside(project: tuple[ProjectService, str]) -> None:
    svc, pid = project
    with svc.keep_used_addresses(pid):
        with svc.keep_used_addresses(pid):
            svc.next_free_group_address(pid, 0)
        with _Rows(svc, pid) as rows:
            svc.next_free_group_address(pid, 0)
        assert rows.count == 0  # still kept after the inner one
    for _ in range(2):
        with _Rows(svc, pid) as rows:
            svc.next_free_group_address(pid, 0)
        assert rows.count == 4


@pytest.mark.parametrize("keep", [False, True])
def test_gaps_and_a_start_address(
    project: tuple[ProjectService, str], keep: bool
) -> None:
    svc, pid = project
    given: list[int] = []
    with svc.keep_used_addresses(pid) if keep else nullcontext():
        for start in (1, 1, 1, 2049, 2049, 1, 0):
            address = svc.next_free_group_address(pid, 0, start=start)
            svc.create_group_address(pid, 0, address, "")
            given.append(address)
    assert given == [3, 5, 6, 2050, 2051, 7, 8]


@pytest.mark.parametrize("keep", [False, True])
def test_up_to_the_last_free_address(
    project: tuple[ProjectService, str], keep: bool
) -> None:
    svc, pid = project
    svc.create_group_address(pid, 0, _LAST - 1, "")
    with svc.keep_used_addresses(pid) if keep else nullcontext():
        for free in (_LAST - 2, _LAST):
            address = svc.next_free_group_address(pid, 0, start=_LAST - 2)
            assert address == free
            svc.create_group_address(pid, 0, address, "")
        with pytest.raises(ValueError, match="no free group address available"):
            svc.next_free_group_address(pid, 0, start=_LAST - 2)
        svc.remove_group_address(pid, _id(svc, pid, _LAST - 1))
        assert svc.next_free_group_address(pid, 0, start=_LAST - 2) == _LAST - 1


def _undo_and_redo(svc: ProjectService, pid: str) -> None:
    _create(svc, pid)
    assert svc.undo(pid)
    assert _next(svc, pid) == 3
    assert svc.redo(pid)
    assert _next(svc, pid) == 5


def _taken_back(svc: ProjectService, pid: str) -> None:
    with svc.trial(pid):
        _create(svc, pid)
        assert _next(svc, pid) == 5
    assert _next(svc, pid) == 3


def _failed(svc: ProjectService, pid: str) -> None:
    def refuse(_devices: object) -> str:
        return "no"

    with svc.check_steps(pid, refuse), pytest.raises(Exception, match="no"):
        svc.create_group_address(pid, 0, 3, "")
    assert _next(svc, pid) == 3


def _by_hand(svc: ProjectService, pid: str) -> None:
    svc.create_group_address(pid, 0, 3, "By hand")
    assert _next(svc, pid) == 5
    svc.create_group_address_in(pid, _range_of(svc, pid, 1), 5, "In a group")
    assert _next(svc, pid) == 6


def _removed(svc: ProjectService, pid: str) -> None:
    svc.remove_group_address(pid, _id(svc, pid, 1))
    assert _next(svc, pid) == 1


def _group_removed(svc: ProjectService, pid: str) -> None:
    svc.remove_group_range(pid, _range_of(svc, pid, 1))
    assert _next(svc, pid) == 1


def _renumbered(svc: ProjectService, pid: str) -> None:
    svc.set_group_address_address(pid, _id(svc, pid, 1), 3)
    assert _next(svc, pid) == 1
    _create(svc, pid)
    assert _next(svc, pid) == 5


def _other_installation(svc: ProjectService, pid: str) -> None:
    svc.add_installation(pid, "Second")
    assert [_next(svc, pid, 1), _next(svc, pid, 0)] == [1, 3]
    _create(svc, pid, 1)
    assert [_next(svc, pid, 1), _next(svc, pid, 0)] == [2, 3]


def _in_use(svc: ProjectService, pid: str) -> None:
    with pytest.raises(GroupAddressInUseError, match=r"0/0/4 is already in use by 'GA"):
        svc.create_group_address(pid, 0, 4, "Twice")
    assert _next(svc, pid) == 3


@pytest.mark.parametrize(
    "edit",
    [
        _undo_and_redo,
        _taken_back,
        _failed,
        _by_hand,
        _removed,
        _group_removed,
        _renumbered,
        _other_installation,
        _in_use,
    ],
)
def test_what_changes_the_addresses_in_use(
    project: tuple[ProjectService, str], edit: Callable[[ProjectService, str], None]
) -> None:
    svc, pid = project
    with svc.keep_used_addresses(pid):
        assert _next(svc, pid) == 3
        edit(svc, pid)


def test_each_open_project_has_its_own(
    project: tuple[ProjectService, str], tmp_path: Path
) -> None:
    svc, pid = project
    with svc.keep_used_addresses(pid):
        assert _next(svc, pid) == 3
        other = svc.create(tmp_path / "other.xknx", "P-OTHER")
        assert _next(svc, other) == 1
        _create(svc, other)
        assert [_next(svc, other), _next(svc, pid)] == [2, 3]


def test_any_order_of_edits_gives_what_the_database_gives(
    project: tuple[ProjectService, str],
) -> None:
    svc, pid = project
    rng = random.Random(1104)
    with svc.keep_used_addresses(pid):
        for _ in range(150):
            used = sorted(svc.used_group_addresses(pid, 0))
            action = rng.choice(["create"] * 4 + ["remove", "number", "undo", "redo"])
            if action == "create":
                _create(svc, pid)
            elif action == "undo":
                svc.undo(pid)
            elif action == "redo":
                svc.redo(pid)
            elif used:
                ga_id = _id(svc, pid, rng.choice(used))
                if action == "remove":
                    svc.remove_group_address(pid, ga_id)
                elif (number := rng.randrange(1, 40)) not in used:
                    svc.set_group_address_address(pid, ga_id, number)
            _next(svc, pid)
    addresses = [ga.address for ga in svc.group_addresses(pid)]
    assert len(addresses) == len(set(addresses))


@pytest.mark.parametrize(
    ("statement", "changes"),
    [
        ("SELECT group_addresses.address FROM group_addresses", False),
        ("INSERT INTO com_object_links (group_address_id) VALUES (?)", False),
        ("DELETE FROM function_group_addresses WHERE id = ?", False),
        ("UPDATE group_addresses SET name=? WHERE group_addresses.id = ?", False),
        (
            "UPDATE group_addresses SET address=? WHERE group_addresses.id = ?",
            True,
        ),
        (
            "UPDATE group_addresses SET name=?, group_range_id=? WHERE id = ?",
            True,
        ),
        ("UPDATE group_addresses SET name = 'x'", True),
        ("INSERT INTO group_addresses (address) VALUES (?)", True),
        ('DELETE FROM "group_ranges" WHERE id = ?', True),
        ("DROP TABLE group_addresses", True),
    ],
)
def test_which_statements_change_them(statement: str, changes: bool) -> None:
    assert changes_used_addresses(statement) is changes
