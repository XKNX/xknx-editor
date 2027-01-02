"""What copying devices, its undo and its redo leave in the project with KNX Secure: the links, who
sends, the ids, and which devices are loaded."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, text

from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.bulk_undo_support import _secure_pair
from xknxeditor.app.plugins.project.tests.sending_address_support import _addresses
from xknxeditor.proj.core.paste import GroupAddressCopy, PasteOptions
from xknxeditor.proj.models import ComObject, Device, GroupAddress

# The history, the times and what is only kept to be read faster.
_NOT_COMPARED = {"events", "project_times", "device_snapshots"}


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


def _session(proj: ProjectService) -> Any:
    return proj._svc._state(proj._pid or "").session  # pyright: ignore[reportPrivateUsage]


def _stored(proj: ProjectService) -> dict[str, list[dict[str, Any]]]:
    """Every row of the project, without the times and the history."""
    found: dict[str, list[dict[str, Any]]] = {}
    session = _session(proj)
    tables = session.scalars(
        text("SELECT name FROM sqlite_master WHERE type = 'table'")
    )
    for table in set(tables) - _NOT_COMPARED:
        rows = session.execute(text(f"SELECT * FROM {table}")).mappings()
        found[table] = sorted(
            ({k: v for k, v in row.items() if k != "last_modified"} for row in rows),
            key=repr,
        )
    return found


def _links(proj: ProjectService) -> dict[int, list[tuple[int, str, bool]]]:
    """Per device its links: the number of the object in it, the group address, sending."""
    return {
        device.id: sorted(
            (at, link.group_address.name, link.is_sending)
            for at, co in enumerate(sorted(device.com_objects, key=lambda co: co.id))
            for link in co.links
        )
        for device in _session(proj).query(Device)
    }


def _loaded(proj: ProjectService) -> set[int]:
    """The devices whose group communication is loaded."""
    return {
        device.id
        for device in _session(proj).query(Device)
        if device.communication_part_loaded
    }


def _site(proj: ProjectService) -> tuple[int, int, int, int]:
    """Two securely commissioned devices and two in the clear, all loaded. "Auto" links only
    secure ones, "On" too, "Mixed" one of each, "Plain" both others, "Apart" the last one."""
    first, second = _secure_pair(proj)
    third, fourth = (proj.clone_device(first)[0] for _ in range(2))
    for node in (third, fourth):
        device = proj.find_device_by_node_id(node)
        assert device is not None
        proj.set_secure_commissioning(device, False)
    names = ("Auto", "On", "Mixed", "Plain", "Apart")
    gas = dict(zip(names, _addresses(proj, *names), strict=True))
    for node, at, name in (
        (first, 0, "Auto"),
        (first, 0, "On"),
        (first, 1, "Mixed"),
        (first, 2, "On"),
        (second, 0, "On"),
        (second, 0, "Auto"),
        (third, 0, "Mixed"),
        (third, 0, "Plain"),
        (third, 1, "Plain"),
        (fourth, 0, "Apart"),
    ):
        objects = _session(proj).query(ComObject).filter_by(device_id=node)
        co = objects.order_by(ComObject.id).all()[at]
        assert proj.link_com_object_to_ga(co.id, gas[name]) is not None
    proj._svc.set_group_address_security(proj._pid or "", gas["On"], "On")  # pyright: ignore[reportPrivateUsage]
    for node in (first, second, third, fourth):
        proj.record_download(node, "full")
    assert _loaded(proj) == {first, second, third, fourth}
    return first, second, third, fourth


def _paste(
    proj: ProjectService, nodes: tuple[int, ...], group_addresses: GroupAddressCopy
) -> list[int]:
    segment = proj.device_segments()[nodes[0]]
    options = PasteOptions(group_addresses=group_addresses, target_range="9/1")
    return proj.paste("device", list(nodes), PasteTarget("segment", segment), options)


@pytest.mark.parametrize("mode", [GroupAddressCopy.KEEP, GroupAddressCopy.CREATE_NEW])
def test_copies_with_secure_devices(
    proj: ProjectService, mode: GroupAddressCopy
) -> None:
    first, second, third, fourth = nodes = _site(proj)
    sources = _links(proj)
    before, steps = _stored(proj), len(proj.history())

    copies = _paste(proj, (first, second, third), mode)

    linked = _links(proj)
    assert [linked[copy] for copy in copies] == [
        sources[node] for node in (first, second, third)
    ]
    assert {node: linked[node] for node in nodes} == sources
    # The copies are new on the group addresses of the first three. "Mixed" counts too, as a
    # securely commissioned device is on it.
    kept = {fourth} if mode is GroupAddressCopy.KEEP else set(nodes)
    assert _loaded(proj) == kept
    after = _stored(proj)
    # With new group addresses their group is a step of its own.
    made = len(proj.history()) - steps
    name = proj.history()[0].display_text

    while len([entry for entry in proj.history() if not entry.reverted]) > steps:
        assert proj.undo()
    assert _stored(proj) == before
    for _ in range(made):
        assert proj.redo()
    assert _stored(proj) == after
    assert proj.history()[0].display_text == name


def test_an_undo_after_a_download_does_not_say_loaded(proj: ProjectService) -> None:
    """The devices hold the state with the copies then, which the undo takes away."""
    first, second, third, fourth = _site(proj)
    copies = _paste(proj, (first, second), GroupAddressCopy.KEEP)
    proj.record_download(first, "full")
    assert _loaded(proj) == {first, fourth}
    pid = proj._pid or ""  # pyright: ignore[reportPrivateUsage]
    while proj._svc.row(pid, Device, copies[0]) is not None:  # pyright: ignore[reportPrivateUsage]
        assert proj.undo()
    # The others were not loaded since: they hold what the undo brought back.
    assert _loaded(proj) == {second, third, fourth}


def test_a_refused_link_is_left_out_alone(proj: ProjectService) -> None:
    """A device in the clear cannot link a group address with Security On, as an imported project
    can have it. Its other links are copied, the first of an object sends then."""
    *_, third, _fourth = _site(proj)
    session = _session(proj)
    session.query(GroupAddress).filter_by(name="Mixed").one().security_mode = "On"
    session.commit()
    (copy,) = _paste(proj, (third,), GroupAddressCopy.KEEP)
    links = _links(proj)
    assert links[third] == [
        (0, "Mixed", True),
        (0, "Plain", False),
        (1, "Plain", True),
    ]
    assert links[copy] == [(0, "Plain", True), (1, "Plain", True)]


def test_more_links_do_not_take_more_statements(proj: ProjectService) -> None:
    node = proj.devices[0].node_id
    session = _session(proj)
    co = session.query(ComObject).filter_by(device_id=node).first().id
    counts: list[int] = []

    def note(*_args: Any) -> None:
        counts[-1] += 1

    for size in (2, 20):
        for ga in _addresses(proj, *(f"{size}.{at}" for at in range(size))):
            assert proj.link_com_object_to_ga(co, ga) is not None
        counts.append(0)
        event.listen(session.get_bind(), "before_cursor_execute", note)
        try:
            (copy,) = _paste(proj, (node,), GroupAddressCopy.KEEP)
        finally:
            event.remove(session.get_bind(), "before_cursor_execute", note)
        assert _links(proj)[copy] == _links(proj)[node]
    few, many = counts
    assert many - few <= 5, counts


@pytest.mark.parametrize("secured_target", [False, True])
def test_an_off_kept_for_later_does_not_unsecure_the_copies(
    proj: ProjectService, secured_target: bool
) -> None:
    """The group above secures the source, whose own "Off" does not count: its linked copy in a
    group that does not secure stays on "Auto", in one that does it keeps the "Off"."""
    first, _second, *_ = _site(proj)
    core, pid = proj._svc, proj._pid or ""  # pyright: ignore[reportPrivateUsage]
    session = _session(proj)
    source = session.query(GroupAddress).filter_by(name="On").one()
    core.set_group_address_security(pid, source.id, "Off")
    source.group_range.security_mode = "On"
    session.commit()
    if secured_target:
        other = proj.create_group_address("9/1/200", "Other")
        assert other is not None
        target = session.get_one(GroupAddress, other).group_range
        core.set_group_range_security(pid, target.id, "On")

    _paste(proj, (first,), GroupAddressCopy.CREATE_NEW)

    _source, copy = (
        session.query(GroupAddress).filter_by(name="On").order_by(GroupAddress.id)
    )
    assert copy.links
    assert copy.security_mode in (("Off",) if secured_target else (None, "Auto"))
    assert next(g for g in proj.group_addresses if g.id == copy.id).data_secure
