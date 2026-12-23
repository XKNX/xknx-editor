"""Several edits made one undo step after the fact, as one drop of several elements is: undone and
redone together, one history entry, kept across a reopen."""

from __future__ import annotations

from pathlib import Path

from xknxeditor.proj import ProjectService


def _area_names(svc: ProjectService, pid: str) -> list[str]:
    return [a.name for a in svc.topology(pid, 0).areas]


def test_edits_since_a_cursor_become_one_undo_step(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-0C01")
    before = _area_names(svc, pid)
    start = svc.cursor(pid)
    svc.create_area(pid, 0, 2, "Two")
    svc.create_area(pid, 0, 3, "Three")
    entries = len(svc.history(pid))
    svc.group_since(pid, start, "Two areas")
    assert len(svc.history(pid)) == entries - 1
    newest = svc.history(pid)[0]
    assert (newest.event_type, newest.data["label"]) == ("Composite", "Two areas")
    assert svc.undo(pid)
    assert _area_names(svc, pid) == before
    assert svc.redo(pid)
    assert _area_names(svc, pid)[-2:] == ["Two", "Three"]
    # Kept across a reopen: one undo still takes both.
    svc.close(pid)
    pid = svc.open(path)
    assert svc.undo(pid)
    assert _area_names(svc, pid) == before


def test_one_edit_or_an_undone_one_is_left_as_it_is(tmp_path: Path) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    start = svc.cursor(pid)
    svc.create_area(pid, 0, 2, "Two")
    entries = len(svc.history(pid))
    svc.group_since(pid, start)
    assert len(svc.history(pid)) == entries
    svc.create_area(pid, 0, 3, "Three")
    svc.undo(pid)
    svc.group_since(pid, start)
    assert len(svc.history(pid)) == entries + 1


def test_a_single_step_gets_the_name_only_when_it_has_none(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-0C01")
    before = _area_names(svc, pid)
    start = svc.cursor(pid)
    svc.create_area(pid, 0, 2, "Two")
    # One edit says itself what it did.
    svc.group_since(pid, start, "Areas")
    assert svc.history(pid)[0].event_type != "Composite"
    svc.create_area(pid, 0, 3, "Three")
    svc.group_since(pid, start)
    for label in ("Areas", "Other"):
        svc.group_since(pid, start, label)
        assert svc.history(pid)[0].data["label"] == "Areas"
    # Kept across a reopen, and undone as before.
    svc.close(pid)
    pid = svc.open(path)
    assert svc.history(pid)[0].data["label"] == "Areas"
    assert svc.undo(pid)
    assert _area_names(svc, pid) == before


def test_undone_steps_are_put_back_after_a_new_edit_is_undone(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-0C01")
    svc.create_area(pid, 0, 2, "Two")
    kept = _area_names(svc, pid)
    svc.create_area(pid, 0, 3, "Three")
    assert svc.undo(pid)
    history = svc.history(pid)
    branch = svc.redo_branch(pid)
    assert [entry.id for entry in branch] == [history[0].id]
    svc.create_area(pid, 0, 4, "Four")
    assert not svc.can_redo(pid)
    assert svc.undo(pid)
    svc.restore_redo(pid, branch)
    assert svc.history(pid) == history
    assert _area_names(svc, pid) == kept
    # Kept across a reopen, redone as before.
    svc.close(pid)
    pid = svc.open(path)
    assert svc.history(pid) == history
    assert svc.redo(pid)
    assert _area_names(svc, pid)[-1] == "Three"
    # No branch: the undone steps are dropped.
    assert svc.undo(pid)
    svc.restore_redo(pid, [])
    assert not svc.can_redo(pid)
    assert len(svc.history(pid)) == len(history) - 1
    assert _area_names(svc, pid) == kept
