"""Linking, creating and unlinking many at once is one change of the project, which compares the
security tables once; when one of them is refused, the others are made as before."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy.orm import Session

from xknxeditor.app.plugins.base import Logger, PluginAPI
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.bulk_edits import BulkEdits
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.bulk_undo_support import _secure_pair
from xknxeditor.app.plugins.project.tests.sending_address_support import (
    _addresses,
    _full_receiver,
)
from xknxeditor.proj import ProjectService as ProjectStore
from xknxeditor.proj import ProjectWriteError
from xknxeditor.proj.core import event_store
from xknxeditor.proj.core.events import LinkComObject, UnlinkComObject
from xknxeditor.proj.db import ProjectUnreachableError


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


@pytest.fixture
def compared(monkeypatch: pytest.MonkeyPatch) -> list[None]:
    """One entry for each time the security tables are worked out."""
    found: list[None] = []
    tables = event_store.device_security_tables
    monkeypatch.setattr(
        event_store,
        "device_security_tables",
        lambda session: (found.append(None), tables(session))[1],
    )
    return found


def _bulk(proj: ProjectService) -> BulkEdits:
    log = SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None)
    api = SimpleNamespace(project=proj, log=log, tell_refused=pytest.fail)
    return BulkEdits(cast(PluginAPI, api))


def _objects(proj: ProjectService, node_id: int) -> list[Any]:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return [co for co in device.com_objects if co.db_id is not None]


def _links(proj: ProjectService) -> set[tuple[int, int, bool]]:
    return {
        (link.com_object_id, link.group_address_id, link.is_sending)
        for ga in proj.group_addresses
        for link in proj.get_assignments_for_ga(ga.id)
    }


def test_many_edits_compare_the_tables_once(
    proj: ProjectService, compared: list[None]
) -> None:
    first, second = _secure_pair(proj)
    gas = _addresses(proj, "One", "Two")
    objects = [_objects(proj, first), _objects(proj, second)]
    pairs = [(own[at], ga) for own in objects for at, ga in enumerate(gas)]
    steps, before = len(proj.history()), _links(proj)
    compared.clear()
    done = _bulk(proj)._ml_link_ga_co(pairs)  # pyright: ignore[reportPrivateUsage]
    assert done == (4, [])
    assert len(compared) == 2
    linked = _links(proj)
    assert {(co, ga) for co, ga, _ in linked} == {(co.db_id, ga) for co, ga in pairs}

    compared.clear()
    ids = [a.id for ga in gas for a in proj.get_assignments_for_ga(ga)]
    assert proj.remove_links(ids) is None
    assert len(compared) == 2
    assert _links(proj) == before
    assert len(proj.history()) == steps + 2
    assert proj.undo() and _links(proj) == linked
    assert proj.undo() and _links(proj) == before

    device = proj.find_device_by_node_id(first)
    assert device is not None
    compared.clear()
    result = _bulk(proj).auto_create_gas(device, objects[0][:3])
    assert (result.linked, result.refused) == (3, [])
    # New group addresses with a link each are in no table of another device.
    assert len(compared) <= 2
    assert len(proj.history()) == steps + 1


def test_a_refused_link_leaves_the_others(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver, shared, co_id = _full_receiver(proj, monkeypatch)
    other, third = _addresses(proj, "Other", "Third")
    sender = next(
        co for device in proj.devices for co in device.com_objects if co.db_id == co_id
    )
    free = _objects(proj, receiver)[-1]
    before, steps = _links(proj), len(proj.history())
    refused: list[tuple[int, str]] = []
    pairs = [(free, other), (sender, shared), (sender, third)]
    count, errors = _bulk(proj)._ml_link_ga_co(  # pyright: ignore[reportPrivateUsage]
        pairs, lambda index, reason: refused.append((index, reason))
    )
    assert (count, len(errors)) == (2, 1)
    ((index, reason),) = refused
    device = proj.find_device_by_node_id(receiver)
    assert device is not None
    owner = f"{device.individual_address} {device.display_name}"
    assert (index, reason) == (1, S.GA_SECURE_TABLES_FULL.format(device=owner))
    made = {(co, ga) for co, ga, _ in _links(proj) - before}
    assert made == {(free.db_id, other), (co_id, third)}
    assert len(proj.history()) == steps + 1
    assert proj.undo() and _links(proj) == before


def test_each_is_checked_while_a_device_is_programmed(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = _secure_pair(proj)
    (ga,) = _addresses(proj, "One")
    monkeypatch.setattr(
        proj._svc,  # pyright: ignore[reportPrivateUsage]
        "as_one_event",
        lambda _pid: pytest.fail("not checked"),
    )
    proj.set_programming_guard(
        lambda node: "busy" if node in (None, second) else None, pytest.fail
    )
    pairs = [(_objects(proj, first)[at], ga) for at in (0, 1)]
    done = _bulk(proj)._ml_link_ga_co(pairs)  # pyright: ignore[reportPrivateUsage]
    assert done == (2, [])


def test_pairs_and_new_addresses_are_one_change_too(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored: list[None] = []
    store = event_store.EventStore.commit_history
    monkeypatch.setattr(
        event_store.EventStore,
        "commit_history",
        lambda self, **kwargs: (stored.append(None), store(self, **kwargs))[1],
    )
    device = proj.devices[0]
    one, two, three = _objects(proj, device.node_id)[:3]
    specs = [(one, two, "", "First"), (two, three, "", "Second")]
    assert _bulk(proj).mass_link_objects(specs) == (2, [])
    result = _bulk(proj).auto_create_gas(device, [one, two, three])
    assert (result.linked, result.refused) == (3, [])
    assert len(stored) == 2


def test_a_refusal_is_told_and_logged_once(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = LogService()
    proj.set_logger(Logger(log, "project"))
    receiver, shared, co_id = _full_receiver(proj, monkeypatch)
    typed, other = _addresses(proj, "Typed", "Other")
    proj.set_group_address_dpt(typed, "14.019")
    sender = next(c for d in proj.devices for c in d.com_objects if c.db_id == co_id)
    free = _objects(proj, receiver)[-1]
    log.clear()
    refused: list[int] = []
    pairs = [(free, typed), (sender, shared), (free, other)]
    count, _ = _bulk(proj)._ml_link_ga_co(  # pyright: ignore[reportPrivateUsage]
        pairs, lambda index, _reason: refused.append(index)
    )
    assert (count, refused) == (2, [1])
    levels = [r.level for r in log.get_records() if r.level in ("warning", "error")]
    # The data point type of the first link differs, the second link is refused.
    assert levels == ["warning", "error"]


@pytest.mark.parametrize("name", ["pairs", "create"])
def test_a_link_that_needs_security_is_logged_once(
    proj: ProjectService, name: str
) -> None:
    log = LogService()
    proj.set_logger(Logger(log, "project"))
    device = proj.devices[0]
    one, two, three = _objects(proj, device.node_id)[:3]
    # KNX Secure is needed, and the device is commissioned in the clear.
    proj.com_object_requires_security = lambda db_id: db_id == two.db_id  # type: ignore[method-assign]
    log.clear()
    if name == "create":
        result = _bulk(proj).auto_create_gas(device, [one, two, three])
        assert (result.linked, [co for co, _ in result.refused]) == (2, [two])
    else:
        specs = [(one, three, "", "First"), (one, two, "", "Second")]
        assert _bulk(proj).mass_link_objects(specs)[0] == 1
    assert [r.event for r in log.get_records() if r.level == "error"] == [
        S.GA_SECURE_REQUIRED
    ]


def test_a_warning_is_logged_once(proj: ProjectService) -> None:
    log = LogService()
    proj.set_logger(Logger(log, "project"))
    objects = _objects(proj, proj.devices[0].node_id)
    typed, other = _addresses(proj, "Typed", "Other")
    proj.set_group_address_dpt(typed, "14.019")

    def warnings() -> list[str]:
        found = [r.event for r in log.get_records() if r.level == "warning"]
        log.clear()
        return found

    log.clear()
    pairs = [(objects[0], typed), (objects[1], other)]
    assert _bulk(proj)._ml_link_ga_co(pairs) == (2, [])  # pyright: ignore[reportPrivateUsage]
    assert len(warnings()) == 1
    specs = [(objects[0], objects[1], "", "First"), (*objects[:2], "zz", "Second")]
    assert _bulk(proj).mass_link_objects(specs)[0] == 1
    assert warnings() == ["invalid group address"]


@pytest.mark.parametrize("name", ["links", "pairs", "create", "unlink"])
def test_a_drive_that_is_gone_for_a_moment_is_not_tried_again(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    device = proj.devices[0]
    objects = _objects(proj, device.node_id)[:3]
    gas = _addresses(proj, "One", "Two", "Three")
    links = [
        proj.link_com_object_to_ga(co.db_id, ga)
        for co, ga in zip(objects, gas, strict=True)
    ]
    before, history = _links(proj), proj.history()
    event = UnlinkComObject if name == "unlink" else LinkComObject
    apply = event.apply
    left = iter((True, False))

    def gone_once(self: Any, session: Session) -> None:
        if not next(left, True):
            raise ProjectUnreachableError("gone")
        apply(self, session)

    monkeypatch.setattr(event, "apply", gone_once)
    bulk = _bulk(proj)
    one, two, three = objects
    edits: dict[str, Callable[[], object]] = {
        "links": lambda: bulk._ml_link_ga_co([(one, gas[1]), (two, gas[2])]),  # pyright: ignore[reportPrivateUsage]
        "pairs": lambda: bulk.mass_link_objects(
            [(one, two, "", "First"), (two, three, "", "Second")]
        ),
        "create": lambda: bulk.auto_create_gas(device, objects),
        "unlink": lambda: proj.remove_links([link for link in links if link]),
    }
    with pytest.raises(ProjectUnreachableError):
        edits[name]()
    assert (_links(proj), proj.history()) == (before, history)


def test_without_the_lock_each_edit_waits_for_it(proj: ProjectService) -> None:
    """As a single one does: while another thread has the project nothing is tried."""
    taken, done = threading.Event(), threading.Event()

    def hold() -> None:
        with proj.io_lock:
            taken.set()
            done.wait(20)

    with ThreadPoolExecutor(1) as other:
        held = other.submit(hold)
        assert taken.wait(20)
        try:
            assert proj.as_one_event(lambda: pytest.fail("tried")) is None
        finally:
            done.set()
        held.result()


def test_what_was_read_during_a_failed_edit_is_not_kept(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    objects = _objects(proj, proj.devices[0].node_id)[:3]
    gas = _addresses(proj, "One", "Two")
    apply = LinkComObject.apply
    left = iter((True, False))

    def drive_gone(self: LinkComObject, session: Session) -> None:
        # Read now, as the check of the next link does.
        assert proj.get_links_for_com_object(objects[0].db_id) is not None
        if not next(left):
            raise ProjectUnreachableError("gone")
        apply(self, session)

    monkeypatch.setattr(LinkComObject, "apply", drive_gone)
    pairs = [(objects[0], gas[0]), (objects[0], gas[0]), (objects[1], gas[1])]
    with pytest.raises(ProjectWriteError):
        _bulk(proj)._ml_link_ga_co(pairs)  # pyright: ignore[reportPrivateUsage]
    assert next(left, None) is None
    assert proj.get_links_for_com_object(objects[0].db_id) == []


def test_a_change_by_another_program_is_noticed(proj: ProjectService) -> None:
    objects = _objects(proj, proj.devices[0].node_id)[:2]
    (ga,) = _addresses(proj, "One")
    state = proj._svc._state(proj._pid or "")  # pyright: ignore[reportPrivateUsage]
    path = state.session.get_bind().url.database  # type: ignore[union-attr]
    core = ProjectStore()
    other = core.open(Path(str(path)))
    core.rename_group_address(other, ga, "Elsewhere")
    core.close(other)
    with pytest.raises(ProjectWriteError):
        _bulk(proj)._ml_link_ga_co([(co, ga) for co in objects])  # pyright: ignore[reportPrivateUsage]
    assert not proj.get_assignments_for_ga(ga)


def test_no_other_thread_uses_the_project_meanwhile(proj: ProjectService) -> None:
    def free() -> bool:
        def take() -> bool:
            taken = proj.io_lock.acquire(blocking=False)
            if taken:
                proj.io_lock.release()
            return taken

        with ThreadPoolExecutor(1) as other:
            return other.submit(take).result()

    assert proj.as_one_event(lambda: (free(),)) == (False,)
