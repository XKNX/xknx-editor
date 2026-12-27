"""Edits made as one event (:meth:`ProjectService.as_one_event`): one transaction and one comparison
of the security tables for all of them, and none is left when one needs a step of its own."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from packages.proj.tests.loaded_secure_peers_support import _chain, _counted, _Site
from packages.proj.tests.loaded_secure_peers_support import site as site
from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.event_store import NotAsOneEvent
from xknxeditor.proj.models import ComObjectLink, Device

_LINKS = (("B", "G3"), ("A", "G3"), ("B", "G1"))


def _links(site: _Site) -> list[tuple[int, int, int, bool]]:
    session = site.svc._state(site.pid).session  # pyright: ignore[reportPrivateUsage]
    return [
        (link.id, link.com_object_id, link.group_address_id, link.is_sending)
        for link in session.query(ComObjectLink).order_by(ComObjectLink.id)
    ]


def _link_all(site: _Site) -> None:
    for device, address in _LINKS:
        site.link(device, address)


def test_the_result_is_that_of_the_single_steps(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    _chain(site)
    site.loaded()
    svc, pid = site.svc, site.pid
    start, before = svc.cursor(pid), _links(site)
    _link_all(site)
    after, marked = _links(site), site.marked()
    svc.jump_to(pid, start)
    assert (_links(site), site.marked()) == (before, set())

    steps = len(svc.history(pid))
    calls = _counted(monkeypatch)
    with svc.as_one_event(pid):
        _link_all(site)
        assert _links(site) == after
        assert svc.cursor(pid) == start
    assert len(calls) == 2
    assert (_links(site), site.marked()) == (after, marked)
    # In place of the three undone ones.
    assert len(svc.history(pid)) == steps - 2
    assert svc.undo(pid)
    assert (_links(site), site.marked(), svc.cursor(pid)) == (before, set(), start)
    assert svc.redo(pid)
    assert (_links(site), site.marked()) == (after, marked)


def test_nothing_is_in_the_file_before_the_end(site: _Site) -> None:
    """So nothing has changed when the editor ends in the middle."""
    _chain(site)
    site.loaded()
    svc, pid = site.svc, site.pid
    engine = svc._state(pid).engine  # pyright: ignore[reportPrivateUsage]

    def stored() -> list[tuple[object, ...]]:
        tables = "com_object_links", "devices", "events"
        with sqlite3.connect(str(engine.url.database)) as file:
            return [
                row
                for table in tables
                for row in file.execute(f"SELECT * FROM {table} ORDER BY id")
            ]

    before = stored()
    with svc.as_one_event(pid):
        _link_all(site)
        assert stored() == before
    assert stored() != before


def test_one_or_no_event_is_stored_as_it_is(site: _Site) -> None:
    _chain(site)
    svc, pid = site.svc, site.pid
    history = svc.history(pid)
    with svc.as_one_event(pid):
        pass
    assert svc.history(pid) == history
    with svc.as_one_event(pid):
        site.link("B", "G3")
    newest, *others = svc.history(pid)
    assert (newest.event_type, others) == ("LinkComObject", history)


def _undo(svc: ProjectService, pid: str) -> None:
    svc.undo(pid)


def _try_out(svc: ProjectService, pid: str) -> None:
    with svc.trial(pid):
        pass


def _check_each(svc: ProjectService, pid: str) -> None:
    with svc.check_steps(pid, lambda _devices: None):
        pass


def _another(svc: ProjectService, pid: str) -> None:
    with svc.as_one_event(pid):
        pass


def _past_the_history(svc: ProjectService, pid: str) -> None:
    state = svc._state(pid)  # pyright: ignore[reportPrivateUsage]
    state.session.query(Device).update({"name": "Other"})
    state.session.commit()


@pytest.mark.parametrize(
    "edit", [_undo, _try_out, _check_each, _another, _past_the_history]
)
@pytest.mark.parametrize("swallowed", [False, True])
def test_what_needs_a_step_of_its_own_takes_all_back(
    site: _Site, edit: Callable[[ProjectService, str], None], swallowed: bool
) -> None:
    _chain(site)
    site.loaded()
    svc, pid = site.svc, site.pid
    site.link("A", "G3")
    assert svc.undo(pid) and svc.can_redo(pid)
    before = _links(site), site.marked(), svc.history(pid), svc.cursor(pid)
    names = [device.name for device in svc.devices(pid)]
    with pytest.raises(NotAsOneEvent), svc.as_one_event(pid):
        _link_all(site)
        if swallowed:
            with pytest.raises(NotAsOneEvent):
                edit(svc, pid)
        else:
            edit(svc, pid)
    assert before == (_links(site), site.marked(), svc.history(pid), svc.cursor(pid))
    assert [device.name for device in svc.devices(pid)] == names
    # The undone step is still there, and the next edit is an ordinary one.
    assert svc.redo(pid)
    site.link("B", "G3")


def test_an_event_that_fails_takes_all_back(site: _Site) -> None:
    _chain(site)
    svc, pid = site.svc, site.pid
    before = _links(site), svc.history(pid)
    with pytest.raises(NotAsOneEvent), svc.as_one_event(pid):
        site.link("B", "G3")
        with pytest.raises(Exception, match="FOREIGN KEY"):
            svc.link_com_object(pid, site.objects["A"], 9999)
    assert before == (_links(site), svc.history(pid))


def test_a_name_that_cannot_be_stored_leaves_the_file_free(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step is made; only its name is missing."""
    _chain(site)
    svc, pid = site.svc, site.pid
    start = svc.cursor(pid)
    with svc.as_one_event(pid):
        _link_all(site)
    links = _links(site)
    session = svc._state(pid).session  # pyright: ignore[reportPrivateUsage]

    def fail() -> None:
        session.flush()
        raise RuntimeError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(session, "commit", fail)
        with pytest.raises(RuntimeError, match="disk full"):
            svc.group_since(pid, start, "Link")
    path = str(session.get_bind().url.database)  # type: ignore[union-attr]
    with sqlite3.connect(path, timeout=0) as other:
        other.execute("BEGIN IMMEDIATE")
        other.rollback()
    assert _links(site) == links
