"""One linking step asks each device and each group object once what KNX Secure needs to know of
them, and links, refuses and tells the same as when each link asks again."""

from __future__ import annotations

import contextlib
import itertools
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from xknxeditor.app.device import ComObject
from xknxeditor.app.plugins.base import Logger, PluginAPI
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.bulk_edits import BulkEdits
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.bulk_undo_support import _secure_pair
from xknxeditor.app.plugins.project.tests.parameter_reset_support import (
    FUNCTION,
    add_device,
    open_project,
    reset_application,
    set_value,
)
from xknxeditor.app.plugins.project.tests.sending_address_support import (
    _addresses,
    _full_receiver,
)

type _Pairs = list[tuple[Any, int]]


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


def _device(proj: ProjectService, node_id: int) -> Any:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device


def _objects(proj: ProjectService, node_id: int) -> list[ComObject]:
    return [co for co in _device(proj, node_id).com_objects if co.db_id is not None]


def _link(proj: ProjectService, pairs: _Pairs) -> tuple[int, list[str], list[Any]]:
    """Link the pairs in one step: how many were linked, the errors and what was refused."""
    log = SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None)
    api = SimpleNamespace(project=proj, log=log, tell_refused=pytest.fail)
    refused: list[Any] = []
    count, errors = BulkEdits(cast(PluginAPI, api)).mass_link_group_addresses(
        pairs, lambda index, reason: refused.append((index, reason))
    )
    return count, errors, refused


def _links(proj: ProjectService) -> set[tuple[int, int, bool]]:
    return {
        (link.com_object_id, link.group_address_id, link.is_sending)
        for ga in proj.group_addresses
        for link in proj.get_assignments_for_ga(ga.id)
    }


class _Questions:
    """Counts what is asked of each device and each group object, which require security when
    ``required`` holds their id."""

    def __init__(self, proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> None:
        self.devices: Counter[int] = Counter()
        self.objects: Counter[int] = Counter()
        self.required: set[int] = set()
        core = proj._svc  # pyright: ignore[reportPrivateUsage]
        commissioned = core.secure_commissioning

        def secure(project_id: str, device_id: int) -> bool:
            self.devices[device_id] += 1
            return commissioned(project_id, device_id)

        def requires(com_object_id: int) -> bool:
            self.objects[com_object_id] += 1
            return com_object_id in self.required

        monkeypatch.setattr(core, "secure_commissioning", secure)
        monkeypatch.setattr(proj, "com_object_requires_security", requires)

    def clear(self) -> None:
        self.devices.clear()
        self.objects.clear()


def test_the_questions_grow_with_the_links(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = proj.devices[0].node_id
    nodes = [node, *(proj.clone_device(node)[0] for _ in range(7))]
    first, second = _addresses(proj, "Few", "Many")
    questions = _Questions(proj, monkeypatch)

    def asked(devices: list[int], ga: int) -> int:
        questions.clear()
        objects = [co for node_id in devices for co in _objects(proj, node_id)[:3]]
        assert _link(proj, [(co, ga) for co in objects]) == (len(objects), [], [])
        assert set(questions.objects) == {co.db_id for co in objects}
        assert max(questions.objects.values()) == 1
        assert set(questions.devices) == set(devices)
        assert max(questions.devices.values()) == 1
        return questions.objects.total() + questions.devices.total()

    assert asked(nodes, second) == 4 * asked(nodes[:2], first)


def test_a_single_link_asks_anew(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    (ga,) = _addresses(proj, "One")
    first, second, third = _objects(proj, proj.devices[0].node_id)[:3]
    questions = _Questions(proj, monkeypatch)
    for co in (first, second, third):
        assert co.db_id is not None
        assert proj.link_com_object_to_ga(co.db_id, ga) is not None
    assert questions.objects[first.db_id or 0] == 3


@pytest.mark.parametrize("refusal", [False, True])
def test_no_other_thread_edits_the_project_during_a_step(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, refusal: bool
) -> None:
    """Also when one is refused, and the links are made one after the other."""
    (ga,) = _addresses(proj, "One")
    objects = _objects(proj, proj.devices[0].node_id)[:3]
    questions = _Questions(proj, monkeypatch)
    if refusal:
        questions.required = {objects[1].db_id or 0}
    link = proj.link_com_object_to_ga
    free: list[bool] = []

    def take() -> bool:
        taken = proj.io_lock.acquire(blocking=False)
        if taken:
            proj.io_lock.release()
        return taken

    def linked(*args: Any, **kwargs: Any) -> int | None:
        with ThreadPoolExecutor(1) as other:
            free.append(other.submit(take).result())
        return link(*args, **kwargs)

    monkeypatch.setattr(proj, "link_com_object_to_ga", linked)
    _link(proj, [(co, ga) for co in objects])
    assert free and not any(free)
    assert take()


def test_another_edit_within_the_step_is_seen(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = _secure_pair(proj)
    ga, other = _addresses(proj, "One", "Other")
    one, two = _objects(proj, first)[0], _objects(proj, second)[0]
    assert one.db_id is not None and two.db_id is not None
    questions = _Questions(proj, monkeypatch)
    questions.required = {one.db_id}
    with proj.one_undo_step(structural=False), proj.asking_security_once():
        assert proj.link_com_object_to_ga(one.db_id, ga) is not None
        assert proj.link_com_object_to_ga(two.db_id, other) is not None
        proj.set_secure_commissioning(_device(proj, second), False)
        assert proj.link_com_object_to_ga(two.db_id, ga) is None


def test_the_next_step_uses_the_new_security(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = _secure_pair(proj)
    ga, forced = _addresses(proj, "Auto", "Forced")
    one, two = _objects(proj, first)[0], _objects(proj, second)[0]
    questions = _Questions(proj, monkeypatch)
    questions.required = {one.db_id or 0}

    def refused(address: int) -> list[int]:
        """The links the step refuses; it is taken back."""
        before = _links(proj)
        count, _, told = _link(proj, [(one, address), (two, address)])
        assert {reason for _, reason in told} <= {S.GA_SECURE_REQUIRED}
        assert count + len(told) == 2
        assert not count or proj.undo()
        assert _links(proj) == before
        return [index for index, _ in told]

    assert refused(ga) == []
    proj.set_secure_commissioning(_device(proj, second), False)
    assert refused(ga) == [1]
    assert proj.undo() and refused(ga) == []
    proj.set_secure_commissioning(_device(proj, first), False)
    assert refused(ga) == [0]
    assert proj.undo() and refused(ga) == []
    assert refused(forced) == []
    proj.set_group_address_security(forced, "Off")
    assert refused(forced) == [0]
    proj.set_group_address_security(forced, "On")
    assert refused(forced) == []


def test_undo_and_redo_are_seen(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = _secure_pair(proj)
    (ga,) = _addresses(proj, "One")
    one, two = _objects(proj, first)[0], _objects(proj, second)[0]
    questions = _Questions(proj, monkeypatch)
    # Both need it: as long as the second device is in the clear, one link is refused.
    questions.required = {co.db_id or 0 for co in (one, two)}
    proj.set_secure_commissioning(_device(proj, first), False)
    proj.set_secure_commissioning(_device(proj, second), False)
    both = [(0, S.GA_SECURE_REQUIRED), (1, S.GA_SECURE_REQUIRED)]
    # Everything refused is no step, so undo and redo stay as they are.
    assert _link(proj, [(one, ga), (two, ga)])[2] == both
    assert proj.undo() and proj.undo()
    assert proj.redo()
    assert _link(proj, [(one, ga)])[2] == both[:1]
    assert proj.redo()
    assert _link(proj, [(one, ga), (two, ga)])[2] == both
    assert proj.undo() and proj.undo()
    assert _link(proj, [(one, ga), (two, ga)]) == (2, [], [])


def test_a_changed_parameter_is_seen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = open_project(tmp_path)
    try:
        node = add_device(proj, reset_application())
        (ga,) = _addresses(proj, "One")

        def requires(_com_object_id: int) -> bool:
            return _device(proj, node).get_param_value(FUNCTION) == "1"

        monkeypatch.setattr(proj, "com_object_requires_security", requires)

        def refused() -> int:
            pairs: _Pairs = [(co, ga) for co in _objects(proj, node)[:2]]
            assert len(pairs) == 2
            return len(_link(proj, pairs)[2])

        assert refused() == 0
        assert proj.undo()
        set_value(proj, node, FUNCTION, "1")
        assert refused() == 2
        assert proj.undo() and proj.redo()
        assert refused() == 2
        assert proj.undo()
        assert refused() == 0
    finally:
        proj.close()


def _state(proj: ProjectService) -> Any:
    core, pid = proj._svc, proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    return (
        _links(proj),
        core.security_table_sizes(pid),
        sorted(core.secured_group_addresses(pid)),
        {device.id: device.communication_part_loaded for device in core.devices(pid)},
        [(ga.id, ga.datapoint_type, ga.data_secure) for ga in proj.group_addresses],
        [(entry.display_text, entry.reverted) for entry in proj.history()],
    )


@pytest.mark.parametrize("required", range(4))
@pytest.mark.parametrize("room", [1, 2])
def test_all_is_as_when_each_link_asks_again(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, required: int, room: int
) -> None:
    """Devices with and without a tool key, group addresses with each Security, group objects that
    require it, and a device whose tables are full or get full in the step."""
    log = LogService()
    proj.set_logger(Logger(log, "project"))
    receiver, shared, sender = _full_receiver(proj, monkeypatch)
    if room == 2:
        app = _device(proj, receiver).app
        app._facts = app.facts.__replace__(max_security_individual_address_entries=2)
    # One more that sends: the tables with two places get full in the step.
    more = proj.clone_device(proj.devices[0].node_id)[0]
    proj.set_secure_commissioning(_device(proj, more), True)
    plain = proj.clone_device(receiver)[0]
    proj.set_secure_commissioning(_device(proj, plain), False)
    auto, on, off = _addresses(proj, "Auto", "On", "Off")
    proj.set_group_address_security(on, "On")
    proj.set_group_address_security(off, "Off")
    nodes = [device.node_id for device in proj.devices]
    for node_id in nodes:
        proj.record_download(node_id, "full")
    questions = _Questions(proj, monkeypatch)
    by_node = [_objects(proj, node_id)[:3] for node_id in nodes]
    questions.required = {
        own[at].db_id or 0
        for own, at in zip(by_node, (0, 1, 2, 0, 1), strict=False)
        if required & 1
    } | ({_objects(proj, plain)[1].db_id or 0} if required & 2 else set())
    assert sender in {co.db_id for own in by_node for co in own}
    # The devices with a tool key first: with the plain one on a group address with Security
    # Auto it is in the clear, and needs no room in the tables.
    secure = [own for own in by_node if own is not by_node[nodes.index(plain)]]
    pairs: _Pairs = [
        (own[at], ga)
        for devices, addresses in ((secure, (shared, on)), (by_node, (auto, on, off)))
        for ga, at in itertools.product(addresses, range(3))
        for own in devices
    ]

    def run() -> Any:
        log.clear()
        questions.clear()
        result = _link(proj, pairs)
        logged = [(r.level, r.event, r.payload) for r in log.get_records()]
        return result, logged, _state(proj)

    before = _state(proj)
    kept, asked = run(), questions.objects.total()
    assert proj.undo()
    assert _state(proj)[:-1] == before[:-1]
    monkeypatch.setattr(proj, "asking_security_once", contextlib.nullcontext)
    again = run()
    assert kept == again
    assert asked < questions.objects.total()
    count, _, refused = kept[0]
    assert count and refused
    reasons = {reason for _, reason in refused}
    assert S.GA_SECURE_LINK_REFUSED in reasons
    device = _device(proj, receiver)
    full = S.GA_SECURE_TABLES_FULL.format(
        device=f"{device.individual_address} {device.display_name}"
    )
    assert full in reasons
    assert (S.GA_SECURE_REQUIRED in reasons) is bool(required)
    assert proj.undo()
