"""The mark "written by another program" of a group address and of a main or middle group: one
undo step each, inherited by everything below a group (also what is added later), kept in the
project and never exported."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService, export_knxproj, import_knxproj
from xknxeditor.proj.core.events import (
    SetGroupAddressWrittenByAnotherProgram,
    SetGroupRangeWrittenByAnotherProgram,
)
from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo


def _project(tmp_path: Path) -> tuple[ProjectService, str, Path]:
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-MARK")
    svc.create_group_address(pid, 0, 0x0801, "Light")
    svc.create_group_address(pid, 0, 0x0802, "Scene")
    return svc, pid, path


def _addresses(svc: ProjectService, pid: str) -> dict[int, GroupAddressInfo]:
    return {ga.address: ga for ga in svc.group_addresses(pid)}


def _main(svc: ProjectService, pid: str) -> GroupRangeInfo:
    return svc.group_ranges(pid, 0)[0]


def test_a_group_address_is_marked_in_one_undo_step(tmp_path: Path) -> None:
    svc, pid, path = _project(tmp_path)
    ga = _addresses(svc, pid)[0x0801]
    assert not ga.written_by_another_program
    assert not ga.has_another_program_sender
    steps = len(svc.history(pid))
    svc.set_group_address_written_by_another_program(pid, ga.id, True)
    assert len(svc.history(pid)) == steps + 1
    marked = _addresses(svc, pid)[0x0801]
    assert marked.written_by_another_program and marked.has_another_program_sender
    assert not _addresses(svc, pid)[0x0802].has_another_program_sender
    # Marking it again changes nothing.
    svc.set_group_address_written_by_another_program(pid, ga.id, True)
    assert len(svc.history(pid)) == steps + 1
    svc.undo(pid)
    assert not _addresses(svc, pid)[0x0801].written_by_another_program
    svc.redo(pid)
    assert _addresses(svc, pid)[0x0801].written_by_another_program
    with pytest.raises(KeyError):
        svc.set_group_address_written_by_another_program(pid, 999, True)
    # Kept in the project.
    svc.close(pid)
    svc2 = ProjectService()
    pid2 = svc2.open(path)
    assert _addresses(svc2, pid2)[0x0801].written_by_another_program
    svc2.close(pid2)


def test_a_group_marks_everything_below_it_also_what_is_added_later(
    tmp_path: Path,
) -> None:
    svc, pid, _ = _project(tmp_path)
    main = _main(svc, pid)
    middle = main.children[0]
    svc.set_group_range_written_by_another_program(pid, middle.id, True)
    gas = _addresses(svc, pid)
    assert all(ga.has_another_program_sender for ga in gas.values())
    # Their own marks stay unset: the group marks them.
    assert not gas[0x0801].written_by_another_program
    marked_by = gas[0x0801].written_by_another_program_from
    assert marked_by is not None and marked_by.group_range_id == middle.id
    assert _main(svc, pid).children[0].written_by_another_program
    assert _main(svc, pid).children[0].written_by_another_program_from is None
    # A group address added later below it is marked too.
    svc.create_group_address(pid, 0, 0x0803, "Later")
    assert _addresses(svc, pid)[0x0803].has_another_program_sender
    # The outermost marking group is named.
    svc.set_group_range_written_by_another_program(pid, main.id, True)
    marked_by = _addresses(svc, pid)[0x0801].written_by_another_program_from
    assert marked_by is not None and marked_by.group_range_id == main.id
    assert _main(svc, pid).children[0].written_by_another_program_from is not None
    svc.undo(pid)
    svc.undo(pid)
    svc.undo(pid)
    assert not any(
        ga.has_another_program_sender for ga in _addresses(svc, pid).values()
    )
    with pytest.raises(KeyError):
        svc.set_group_range_written_by_another_program(pid, 999, True)
    svc.close(pid)


def test_the_events_survive_the_stored_history() -> None:
    event = SetGroupAddressWrittenByAnotherProgram(
        group_address_id=3, written=True, old_written=False
    )
    assert SetGroupAddressWrittenByAnotherProgram.from_dict(event.to_dict()) == event
    group = SetGroupRangeWrittenByAnotherProgram(group_range_id=2, written=False)
    assert SetGroupRangeWrittenByAnotherProgram.from_dict(group.to_dict()) == group


def test_the_mark_is_not_exported(tmp_path: Path) -> None:
    svc, pid, path = _project(tmp_path)
    svc.set_group_address_written_by_another_program(
        pid, _addresses(svc, pid)[0x0801].id, True
    )
    svc.set_group_range_written_by_another_program(pid, _main(svc, pid).id, True)
    svc.close(pid)
    out = tmp_path / "out.knxproj"
    export_knxproj(path, out, schema="23")
    with zipfile.ZipFile(out) as archive:
        for name in archive.namelist():
            if name.endswith(".xml"):
                text = archive.read(name).decode("utf-8", "replace").lower()
                for word in ("another", "writtenby", "written_by"):
                    assert word not in text, name
    imported = tmp_path / "imported.xknx"
    import_knxproj(out, imported)
    svc2 = ProjectService()
    pid2 = svc2.open(imported)
    assert not any(
        ga.has_another_program_sender for ga in _addresses(svc2, pid2).values()
    )
    svc2.close(pid2)
