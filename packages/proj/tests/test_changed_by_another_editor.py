"""Two editors with the same project open: once one has changed it, the other makes no step any
more, which would drop the first one's steps from the history or take them back. It says that the
project has to be opened again."""

from __future__ import annotations

import base64
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.proj import ProjectService, ProjectWriteError, WriteProblem
from xknxeditor.proj.core.event_store import EventStore
from xknxeditor.proj.models import Device

_Step = Callable[[ProjectService, str], object]
_DEVICE = 1


@pytest.fixture(autouse=True)
def _quick_passwords(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("xknxeditor.proj.core.project_secrets._ITERATIONS", 1)


@pytest.fixture
def editors(tmp_path: Path) -> Iterator[tuple[ProjectService, ProjectService, str]]:
    """Two editors that opened the same project, with a step to undo and one to redo."""
    path = tmp_path / "house.xknx"
    ours, theirs = ProjectService(), ProjectService()
    pid = ours.create(path, name="House")
    ours.set_project_password(pid, "secret")
    segment = ours.topology(pid, 0).areas[0].lines[0].segments[0].id
    device = ours.add_device(
        pid, segment, "M-0001_H-1_P-1", parameters=[("P-1_R-1", "1")]
    )
    assert device == _DEVICE
    ours.set_secure_commissioning(pid, device, True)
    ours.create_group_address(pid, 0, 1, "first")
    ours.create_group_address(pid, 0, 2, "undone")
    assert ours.undo(pid)
    assert theirs.open(path, "secret") == pid
    yield ours, theirs, pid
    ours.close(pid)
    theirs.close(pid)


def _create(name: str) -> _Step:
    def create(svc: ProjectService, pid: str) -> object:
        used = svc.used_group_addresses(pid, 0)
        return svc.create_group_address(pid, 0, max(used, default=0) + 1, name)

    return create


def _undo(svc: ProjectService, pid: str) -> object:
    return svc.undo(pid)


def _redo(svc: ProjectService, pid: str) -> object:
    return svc.redo(pid)


def _other_steps(svc: ProjectService, pid: str) -> object:
    """Leaves the history with the same numbers, for other steps."""
    before = [(entry.id, entry.reverted) for entry in svc.history(pid)]
    assert svc.undo(pid)
    _create("instead")(svc, pid)
    _create("undone instead")(svc, pid)
    assert svc.undo(pid)
    assert [(entry.id, entry.reverted) for entry in svc.history(pid)] == before
    return None


def _other_undone_step(svc: ProjectService, pid: str) -> object:
    """Leaves only the step to redo replaced, by one with its number."""
    last = svc.history(pid)[0].id
    _create("undone instead")(svc, pid)
    assert svc.undo(pid)
    assert svc.history(pid)[0].id == last
    return None


def _password(svc: ProjectService, pid: str) -> object:
    return svc.set_project_password(pid, "theirs")


def _path(svc: ProjectService, pid: str) -> Path:
    return svc._path(svc._state(pid))  # pyright: ignore[reportPrivateUsage]


def _file(svc: ProjectService, pid: str) -> list[str]:
    with closing(sqlite3.connect(_path(svc, pid))) as db:
        return list(db.iterdump())


_CHANGES: list[_Step] = [
    _create("theirs"),
    _undo,
    _redo,
    _other_steps,
    _other_undone_step,
    _password,
]
_STEPS: list[_Step] = [
    _create("ours"),
    _undo,
    _redo,
    lambda svc, pid: svc.jump_to(pid, 0),
    lambda svc, pid: svc.set_project_password(pid, "ours"),
    lambda svc, pid: svc.set_backbone_security(pid, "Off"),
    lambda svc, pid: svc.set_unicast_broadcast_blocking(pid, _DEVICE, "On"),
    lambda svc, pid: svc.set_ip_secrets(pid, _DEVICE, management_password="Password1"),
    lambda svc, pid: svc.store_calculated_parameters(
        pid, _DEVICE, [("P-1_R-1", "1", "2")]
    ),
    lambda svc, pid: svc.restore_redo(pid, []),
    lambda svc, pid: svc.require_unchanged(pid),
]


@pytest.mark.parametrize(
    ("change", "step"),
    [
        *((change, _create("ours")) for change in _CHANGES),
        *((_create("theirs"), step) for step in _STEPS),
    ],
)
def test_no_step_after_another_editor_has_changed_the_project(
    editors: tuple[ProjectService, ProjectService, str], change: _Step, step: _Step
) -> None:
    ours, theirs, pid = editors
    change(theirs, pid)
    left = _file(theirs, pid)
    for _ in range(2):
        with pytest.raises(ProjectWriteError, match="opened again") as caught:
            step(ours, pid)
        assert caught.value.problem is WriteProblem.CHANGED
        assert _file(ours, pid) == left
    # The other editor goes on, and ours can still read.
    assert _create("more")(theirs, pid)
    assert ours.history(pid)[0].event_type == "CreateGroupAddress"


def test_the_project_opened_again_takes_steps(
    editors: tuple[ProjectService, ProjectService, str],
) -> None:
    ours, theirs, pid = editors
    _create("theirs")(theirs, pid)
    path = _path(ours, pid)
    ours.close(pid)
    ours.open(path, "secret")
    _create("ours")(ours, pid)
    assert [ga.name for ga in ours.group_addresses(pid)] == ["first", "theirs", "ours"]
    # Now it is the other one that has to open it again.
    with pytest.raises(ProjectWriteError):
        theirs.undo(pid)


def test_steps_of_a_group_are_not_mixed_with_those_of_another_editor(
    editors: tuple[ProjectService, ProjectService, str],
) -> None:
    ours, theirs, pid = editors
    start = ours.cursor(pid)
    _create("ours 1")(ours, pid)
    _create("ours 2")(ours, pid)
    theirs.close(pid)
    path = _path(ours, pid)
    theirs.open(path, "secret")
    _create("theirs")(theirs, pid)
    left = _file(theirs, pid)
    with pytest.raises(ProjectWriteError):
        ours.group_since(pid, start)
    assert _file(theirs, pid) == left


def test_opening_and_what_is_no_step_does_not_stop_the_other_editor(
    editors: tuple[ProjectService, ProjectService, str],
) -> None:
    """An editor stores what it derives from a project it only shows."""
    ours, theirs, pid = editors
    left = _file(ours, pid)
    theirs.store_device_snapshots(pid, {_DEVICE: ("key", "data")})
    theirs.store_loaded_filter_tables(pid, {_DEVICE: "digest"})
    assert _file(ours, pid) != left
    _create("ours")(ours, pid)
    assert ours.undo(pid) and ours.redo(pid)


def test_the_own_steps_are_no_foreign_ones(tmp_path: Path) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", name="House")
    start = svc.cursor(pid)
    for name in ("a", "b", "c"):
        _create(name)(svc, pid)
    svc.group_since(pid, start, "three")
    assert svc.undo(pid)
    branch = svc.redo_branch(pid)
    _create("d")(svc, pid)
    assert svc.undo(pid)
    svc.restore_redo(pid, branch)
    svc.set_project_password(pid, "secret")
    with svc.trial(pid):
        _create("tried")(svc, pid)
    assert svc.redo(pid)
    svc.set_project_password(pid, None)
    _create("e")(svc, pid)
    assert [ga.name for ga in svc.group_addresses(pid)] == ["a", "b", "c", "e"]
    svc.close(pid)


def _tool_key(svc: ProjectService, pid: str) -> bytes | None:
    keys = svc.device_keys(pid, _DEVICE)
    return keys.tool_key if keys is not None else None


def _loaded_key(svc: ProjectService, pid: str) -> bytes | None:
    keys = svc.device_keys(pid, _DEVICE)
    return keys.loaded_tool_key if keys is not None else None


def test_what_a_device_holds_is_noted_all_the_same(
    editors: tuple[ProjectService, ProjectService, str],
) -> None:
    """After a download: without its Tool Key the device could not be reached any more."""
    ours, theirs, pid = editors
    _create("theirs")(theirs, pid)
    written = _tool_key(ours, pid)
    assert written is not None
    ours.set_tool_key_loaded(pid, _DEVICE, written)
    ours.set_device_sequence_number(pid, _DEVICE, 7)
    keys = theirs.device_keys(pid, _DEVICE)
    assert keys is not None and _loaded_key(theirs, pid) == keys.tool_key is not None
    assert theirs.device_sequence_number(pid, _DEVICE) == 7
    ours.set_tool_key_unloaded(pid, _DEVICE)
    assert _loaded_key(theirs, pid) is None


@pytest.mark.parametrize(
    "write",
    [
        lambda svc, pid: svc.ensure_backbone_key(pid),
        lambda svc, pid: svc.ensure_ip_secrets(pid, _DEVICE, []),
        lambda svc, pid: svc.set_ip_secure_loaded(pid, _DEVICE, backbone_key=bytes(16)),
        lambda svc, pid: svc.secured_group_keys(pid),
    ],
)
def test_nothing_is_encrypted_with_a_password_another_editor_has_changed(
    editors: tuple[ProjectService, ProjectService, str], write: _Step
) -> None:
    """These are made when needed, and are no steps."""
    ours, theirs, pid = editors
    first = theirs.group_addresses(pid)[0].id
    theirs.set_group_address_security(pid, first, "On")
    with closing(sqlite3.connect(_path(ours, pid))) as db, db:
        # As an earlier editor has left one: secured, without a key.
        db.execute("UPDATE group_addresses SET security_key = NULL")
    _password(theirs, pid)
    left = _file(theirs, pid)
    with pytest.raises(ProjectWriteError) as caught:
        write(ours, pid)
    assert caught.value.problem is WriteProblem.CHANGED
    assert _file(theirs, pid) == left
    write(theirs, pid)
    assert _file(theirs, pid) != left


def test_another_editor_cannot_write_during_a_step(
    editors: tuple[ProjectService, ProjectService, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Else its step would come between the comparison and ours."""
    ours, _theirs, pid = editors
    path = _path(ours, pid)
    tried: list[str] = []
    run = EventStore._run  # pyright: ignore[reportPrivateUsage]

    def write_meanwhile(*args: Any, **kwargs: Any) -> None:
        with closing(sqlite3.connect(path, timeout=0)) as db:
            try:
                db.execute("UPDATE projects SET name = 'theirs'")
            except sqlite3.OperationalError as error:
                tried.append(str(error))
        run(*args, **kwargs)

    monkeypatch.setattr(EventStore, "_run", write_meanwhile)
    _create("ours")(ours, pid)
    assert ours.undo(pid) and ours.redo(pid)
    assert tried == ["database is locked"] * 3


def test_the_file_is_free_after_every_kind_of_step(
    editors: tuple[ProjectService, ProjectService, str],
) -> None:
    ours, theirs, pid = editors
    path = _path(ours, pid)

    def free() -> bool:
        with closing(sqlite3.connect(path, timeout=0)) as db:
            db.execute("BEGIN IMMEDIATE")
        return True

    assert ours.redo(pid) and free()
    assert not ours.redo(pid) and free()
    while ours.undo(pid):
        assert free()
    assert free()
    with ours.trial(pid):
        ours.redo(pid)
    assert free()
    # The other editor opens the project again, as ours has changed it.
    theirs.close(pid)
    theirs.open(path, "secret")
    _create("theirs")(theirs, pid)
    for step in (_undo, _redo, _create("ours")):
        with pytest.raises(ProjectWriteError):
            step(ours, pid)
        assert free()


@pytest.mark.parametrize(
    "step",
    [
        _undo,
        _redo,
        lambda svc, pid: svc.set_device_commissioning(
            pid, _DEVICE, parameters_loaded=True, download=True
        ),
        lambda svc, pid: svc.set_project_password(pid, "ours"),
        lambda svc, pid: svc.set_backbone_security(pid, "Off"),
        lambda svc, pid: svc.require_unchanged(pid),
    ],
)
def test_a_locked_file_is_told_as_one(
    editors: tuple[ProjectService, ProjectService, str], step: _Step
) -> None:
    ours, _theirs, pid = editors
    session = ours._state(pid).session  # pyright: ignore[reportPrivateUsage]
    driver = session.connection().connection.driver_connection
    assert isinstance(driver, sqlite3.Connection)
    driver.execute("PRAGMA busy_timeout = 0").fetchall()
    with closing(sqlite3.connect(_path(ours, pid), isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(ProjectWriteError) as caught:
            step(ours, pid)
        assert caught.value.problem is WriteProblem.IN_USE
        other.execute("ROLLBACK")
    step(ours, pid)


def _keys_now(svc: ProjectService, pid: str) -> tuple[bytes | None, bytes | None]:
    """The Tool Key and the loaded one, as the file has them."""
    svc._state(pid).session.expire_all()  # pyright: ignore[reportPrivateUsage]
    return _tool_key(svc, pid), _loaded_key(svc, pid)


def _deactivate(svc: ProjectService, pid: str) -> object:
    return svc.set_secure_commissioning(pid, _DEVICE, False)


def _new_key(svc: ProjectService, pid: str) -> object:
    _deactivate(svc, pid)
    return svc.set_secure_commissioning(pid, _DEVICE, True)


def _new_key_undone(svc: ProjectService, pid: str) -> object:
    _new_key(svc, pid)
    return svc.undo(pid) and svc.undo(pid)


def _remove(svc: ProjectService, pid: str) -> object:
    return svc.remove_device(pid, _DEVICE)


def _add(svc: ProjectService, pid: str) -> object:
    """The same product at the same place, secured too."""
    segment = svc.topology(pid, 0).areas[0].lines[0].segments[0].id
    added = svc.add_device(
        pid,
        segment,
        "M-0001_H-1_P-1",
        parameters=[("P-1_R-1", "1")],
        secure_commissioning=True,
    )
    # SQLite gives it the number of the removed one.
    assert added == _DEVICE
    return added


@pytest.mark.parametrize("held", [False, True])
@pytest.mark.parametrize("change", [_new_key, _deactivate, _new_key_undone, _create])
def test_the_key_a_download_wrote_is_noted_not_the_one_of_the_project(
    editors: tuple[ProjectService, ProjectService, str], change: Any, held: bool
) -> None:
    ours, theirs, pid = editors
    if held:
        ours.set_tool_key_loaded(pid, _DEVICE, bytes(range(16)))
    # Read before the other editor changes it, and still in use.
    session = ours._state(pid).session  # pyright: ignore[reportPrivateUsage]
    shown = session.get(Device, _DEVICE)
    assert shown is not None and shown.extra_subtrees
    written = _tool_key(ours, pid)
    assert written is not None
    (change("theirs") if change is _create else change)(theirs, pid)
    new = _keys_now(theirs, pid)[0]
    ours.set_tool_key_loaded(pid, _DEVICE, written)
    ours.set_device_sequence_number(pid, _DEVICE, 7)
    # The key the other editor gave the device, or that it has none, is not taken back.
    assert _keys_now(theirs, pid) == (new, written)
    assert (new == written) == (change in (_new_key_undone, _create))
    # A step undone later leaves it too.
    assert theirs.undo(pid)
    assert _loaded_key(theirs, pid) == written
    # Encrypted like the others.
    text = "".join(_file(theirs, pid))
    assert base64.b64encode(written).decode() not in text


@pytest.mark.parametrize(
    ("changes", "stored"),
    [
        ([_password], True),
        ([_password, _create("theirs")], True),
        ([_new_key, _password], False),
        ([_password, _new_key], False),
        ([_deactivate, _password], False),
        ([_remove], False),
        ([_remove, _add], False),
        # The new device is a step with the number of one known here.
        ([_undo, _remove, _add], False),
        ([_remove, _add, _password], False),
        # The device is back, with the key.
        ([_remove, _undo], True),
    ],
)
def test_a_key_that_cannot_be_noted_is_told(
    editors: tuple[ProjectService, ProjectService, str],
    changes: list[_Step],
    stored: bool,
) -> None:
    ours, theirs, pid = editors
    written = _tool_key(ours, pid)
    assert written is not None
    for change in changes:
        change(theirs, pid)
    left = _file(theirs, pid)
    if stored:
        ours.set_tool_key_loaded(pid, _DEVICE, written)
        assert _keys_now(theirs, pid) == (written, written)
        return
    with pytest.raises(ProjectWriteError, match="could not be stored") as caught:
        ours.set_tool_key_loaded(pid, _DEVICE, written)
    assert caught.value.problem is WriteProblem.KEY_NOT_STORED
    for text in (written.hex(), base64.b64encode(written).decode(), repr(written)):
        assert text not in str(caught.value)
    # Least of all is it noted for another device.
    assert _file(theirs, pid) == left


def test_undoing_what_prevented_it_gives_the_key_back(
    editors: tuple[ProjectService, ProjectService, str],
) -> None:
    """As the message says: the removed device still has the key the download wrote."""
    ours, theirs, pid = editors
    written = _tool_key(ours, pid)
    assert written is not None
    _remove(theirs, pid)
    with pytest.raises(ProjectWriteError):
        ours.set_tool_key_loaded(pid, _DEVICE, written)
    assert theirs.undo(pid)
    assert _keys_now(theirs, pid)[0] == written
