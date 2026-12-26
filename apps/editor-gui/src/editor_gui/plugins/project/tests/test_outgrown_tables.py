"""An edit that takes something away can secure a group address, which then needs places in the
security tables of the devices left on it. It is made, and the user is told which device has too
little room now. Tested with a real project."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.catalog.tests.test_delete_product import _project_with_device
from editor_gui.plugins.project.messages import S
from editor_gui.plugins.project.paste import PasteTarget
from editor_gui.plugins.project.service import ProjectService

from .test_bulk_undo import _interface, _join_group, _plugin
from .test_security_tables_full import _set_address, _table
from .test_sending_address import _addresses, _full_receiver, _output, _TableLimits
from .test_tunnel_group_addresses import with_tunnels


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


@dataclass
class Site:
    """``receiver`` has room for one sender, which it has on the group address "Heard". It is on
    ``shared`` too, where ``sender`` sends and which the device ``plain`` keeps in the clear."""

    proj: ProjectService
    receiver: int
    sender: int
    plain: int
    shared: int

    @property
    def limits(self) -> _TableLimits:
        return _TableLimits(self.device(self.receiver).app)

    def device(self, node_id: int) -> Any:
        device = self.proj.find_device_by_node_id(node_id)
        assert device is not None
        return device

    def _linked(self, node_id: int) -> tuple[int, int]:
        """The device's object on the shared group address, and that link."""
        return next(
            (co.db_id, link.id)
            for co in self.device(node_id).com_objects
            for link in self.proj.get_links_for_com_object(co.db_id)
            if link.group_address_id == self.shared
        )

    def object(self, node_id: int) -> int:
        return self._linked(node_id)[0]

    def link(self, node_id: int) -> int:
        return self._linked(node_id)[1]

    def message(self, needed: int = 2, places: int = 1) -> list[tuple[str, str]]:
        return [("warning", "\n".join((S.SECURE_TABLES_TOO_SMALL, self.line(needed, places))))]  # fmt: skip

    def line(self, needed: int = 2, places: int = 1) -> str:
        device = self.device(self.receiver)
        return S.SECURE_TABLES_SENDERS_NEEDED.format(
            device=f"{device.individual_address} {device.display_name}",
            places=places,
            needed=needed,
        )


def make_site(proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> Site:
    receiver, shared, co_id = _full_receiver(proj, monkeypatch)
    # On an object of its own: one in the clear puts all group addresses of its object there.
    device = proj.find_device_by_node_id(receiver)
    assert device is not None
    first, second = [co.db_id for co in device.get_visible_com_objects()][:2]
    assert first is not None and second is not None
    for link in proj.get_links_for_com_object(first):
        if link.group_address_id == shared:
            proj.unlink_com_object_from_ga(link.id)
    assert proj.link_com_object_to_ga(second, shared) is not None
    plain = add_plain(proj, receiver, shared)
    # In the clear, a sender takes no place.
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    assert _table(proj, receiver) == (1, 1)
    proj.take_notices()
    objects = proj._objects_by_id()  # pyright: ignore[reportPrivateUsage]
    return Site(proj, receiver, objects[co_id][0].node_id, plain, shared)


def add_plain(proj: ProjectService, template: int, *group_addresses: int) -> int:
    """A device commissioned in the clear on the group addresses."""
    (plain,) = proj.clone_device(template)
    device = proj.find_device_by_node_id(plain)
    assert device is not None
    proj.set_secure_commissioning(device, False)
    for ga in group_addresses:
        _join_group(proj, plain, ga)
    return plain


@pytest.fixture
def site(proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> Site:
    return make_site(proj, monkeypatch)


def _delete_several(site: Site) -> None:
    other = add_plain(site.proj, site.receiver, site.shared)
    site.proj.take_notices()
    with site.proj.one_undo_step("Delete"):
        for node in (site.plain, other):
            site.proj.remove_device(node)


def _unlink_several(site: Site) -> None:
    other = add_plain(site.proj, site.receiver, site.shared)
    site.proj.take_notices()
    # One after the other, with nothing to tell before the last one.
    site.proj.unlink_com_object_from_ga(site.link(site.plain))
    assert site.proj.take_notices() == []
    site.proj.unlink_com_object_from_ga(site.link(other))


def _paste_no_links(site: Site) -> None:
    """The links of a group object without any take the place of the plain object's."""
    assert site.proj.replace_com_object_links(site.object(site.plain), [])


_REMOVALS: dict[str, Callable[[Site], object]] = {
    "delete": lambda site: site.proj.remove_device(site.plain),
    "delete in the topology": lambda site: _delete(site),
    "take off its line": lambda site: site.proj.unlink_device(site.plain),
    "park": lambda site: site.proj.park_device(site.plain),
    "unlink": lambda site: site.proj.unlink_com_object_from_ga(site.link(site.plain)),
    "replace links": _paste_no_links,
    "delete several": _delete_several,
    "unlink several": _unlink_several,
}


def _delete(site: Site) -> None:
    plugin: Any = _plugin(site.proj)
    plugin._on_delete_device(site.device(site.plain))


@pytest.mark.parametrize("how", _REMOVALS)
def test_what_goes_can_overfill_a_table_which_is_told(site: Site, how: str) -> None:
    proj = site.proj
    _REMOVALS[how](site)
    # It is made, and the table is too large now.
    assert _table(proj, site.receiver) == (2, 2)
    assert proj.take_notices() == site.message()
    # Told once.
    assert proj.take_notices() == []
    # Undo takes the cause back, without a message; so does redo.
    assert proj.undo()
    assert _table(proj, site.receiver) == (1, 1)
    assert proj.take_notices() == []
    assert proj.redo()
    assert _table(proj, site.receiver) == (2, 2)
    assert proj.take_notices() == []


@pytest.mark.parametrize("how", _REMOVALS)
def test_nothing_is_told_while_there_is_room(site: Site, how: str) -> None:
    site.limits.max_security_individual_address_entries = 2
    _REMOVALS[how](site)
    assert _table(site.proj, site.receiver) == (2, 2)
    assert site.proj.take_notices() == []


@pytest.mark.parametrize("how", _REMOVALS)
def test_nothing_is_told_without_a_limit(site: Site, how: str) -> None:
    site.limits.max_security_individual_address_entries = 0
    _REMOVALS[how](site)
    assert site.proj.take_notices() == []


def test_an_undo_before_the_message_is_shown_leaves_nothing_to_tell(site: Site) -> None:
    site.proj.remove_device(site.plain)
    assert site.proj.undo()
    assert site.proj.take_notices() == []


def test_the_history_and_the_redo_steps_stay_as_the_edit_left_them(site: Site) -> None:
    """Finding out how large the table was before tries the undo out."""
    proj, before = site.proj, len(site.proj.history())
    proj.remove_device(site.plain)
    assert len(proj.history()) == before + 1
    assert not proj.can_redo()
    assert proj.find_device_by_node_id(site.plain) is None
    assert site.plain not in proj.secure_device_ids()


def test_group_keys_are_counted_too(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    limits = site.limits
    limits.max_security_individual_address_entries = 0
    monkeypatch.setattr(limits, "max_security_group_key_table_entries", 1)
    site.proj.remove_device(site.plain)
    told = site.proj.take_notices()
    device = site.device(site.receiver)
    line = S.SECURE_TABLES_KEYS_NEEDED.format(
        device=f"{device.individual_address} {device.display_name}", places=1, needed=2
    )
    assert told == [("warning", f"{S.SECURE_TABLES_TOO_SMALL}\n{line}")]


def test_a_table_too_full_before_is_told_only_when_it_gets_worse(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = site.proj
    # A second group address that a device in the clear keeps from the table.
    (more,) = _addresses(proj, "More")
    second = add_plain(proj, site.receiver, more)
    third = site.device(site.receiver).get_visible_com_objects()[2].db_id
    assert proj.link_com_object_to_ga(third, more) is not None
    proj.remove_device(site.plain)
    assert proj.take_notices() == site.message()

    # Another key but no other sender: that table was too full before, the other has room.
    proj.remove_device(second)
    assert _table(proj, site.receiver) == (3, 2)
    assert proj.take_notices() == []
    assert proj.undo()

    # One more sender: worse. Added while the group address is in the clear.
    (extra,) = proj.clone_device(site.sender)
    proj.set_secure_commissioning(site.device(extra), True)
    assert proj.link_com_object_to_ga(_output(proj, extra).db_id, more) is not None
    proj.take_notices()
    proj.remove_device(second)
    assert _table(proj, site.receiver) == (3, 3)
    assert proj.take_notices() == site.message(needed=3)
    # Taken back before it is told: too full as before, which is no news.
    assert proj.undo()
    proj.remove_device(second)
    assert proj.undo()
    assert _table(proj, site.receiver) == (2, 2)
    assert proj.take_notices() == []


def test_a_smaller_table_is_not_told(site: Site) -> None:
    """Too full still, but the edit took something out of it."""
    proj = site.proj
    proj.remove_device(site.plain)
    proj.take_notices()
    site.limits.max_security_individual_address_entries = 1
    proj.unlink_com_object_from_ga(site.link(site.receiver))
    assert _table(proj, site.receiver) == (1, 1)
    assert proj.take_notices() == []


def test_only_what_is_left_at_the_end_of_a_step_counts(site: Site) -> None:
    proj = site.proj
    with proj.one_undo_step("Both"):
        proj.remove_device(site.plain)
        proj.unlink_com_object_from_ga(site.link(site.sender))
    assert _table(proj, site.receiver) == (2, 1)
    assert proj.take_notices() == []


def test_a_step_that_ends_as_it_began_is_not_told(site: Site) -> None:
    """The table was too full before it, had room in between and is as full as before."""
    proj = site.proj
    proj.remove_device(site.plain)
    assert proj.take_notices() == site.message()
    with proj.one_undo_step("Both"):
        other = add_plain(proj, site.receiver, site.shared)
        assert _table(proj, site.receiver) == (1, 1)
        proj.remove_device(other)
    assert _table(proj, site.receiver) == (2, 2)
    assert S.SECURE_TABLES_TOO_SMALL not in str(proj.take_notices())


def test_a_step_taken_back_is_not_told(site: Site) -> None:
    proj = site.proj
    with (
        pytest.raises(RuntimeError, match="stop"),
        proj.one_undo_step("Delete", atomic=True),
    ):
        proj.remove_device(site.plain)
        raise RuntimeError("stop")
    assert _table(proj, site.receiver) == (1, 1)
    assert proj.take_notices() == []


def kept_in_the_clear(site: Site) -> tuple[int, int]:
    """Let the plain device be on another group address instead, in a main group of its own (the
    ids of the group and of it). The receiver's object is on both, and one in the clear on one
    group address keeps its others there too."""
    proj = site.proj
    main = proj.create_group_range(None, "Other", 9)
    assert main is not None
    middle = proj.create_group_range(main, "Other", 1)
    assert middle is not None
    alone = proj.create_group_address_in(middle, (9 << 11) | (1 << 8) | 1, "Alone")
    assert alone is not None
    # The plain device goes over to the new group address, which keeps the shared one where it is.
    _join_group(proj, site.plain, alone)
    # The object of the receiver that listens to the shared one.
    ears = site.object(site.receiver)
    assert proj.link_com_object_to_ga(ears, alone) is not None
    proj.unlink_com_object_from_ga(site.link(site.plain))
    assert _table(proj, site.receiver) == (1, 1)
    assert proj.take_notices() == []
    return main, alone


@pytest.mark.parametrize("group", [False, True])
def test_deleting_a_group_address_secures_the_others_of_its_objects(
    site: Site, group: bool
) -> None:
    proj = site.proj
    main, alone = kept_in_the_clear(site)
    if group:
        proj.remove_group_range(main)
    else:
        proj.remove_group_address(alone)
    assert _table(proj, site.receiver) == (2, 2)
    assert proj.take_notices() == site.message()


def test_deleting_the_group_address_itself_is_not_told(site: Site) -> None:
    site.proj.remove_group_address(site.shared)
    assert site.proj.take_notices() == []


def test_a_parameter_that_removes_linked_objects(site: Site) -> None:
    proj = site.proj
    ref = "M-0008_A-7072-21-5CC3-O000A_P-106_R-153"
    proj.set_param(site.device(site.plain), ref, "1")
    assert _table(proj, site.receiver) == (2, 2)
    assert proj.take_notices() == site.message()


def on_another_line(site: Site, area_number: int = 1) -> int:
    """Put the plain device on a new line (in a new area, when ``area_number`` is not 1), which it
    is alone on but for its coupler; its id. Couplers commissioned in the clear keep the lines in
    one security domain."""
    proj = site.proj
    device = site.device(site.receiver)
    couplers = ["1.1.0", f"{area_number}.9.0"]
    if area_number != 1:
        proj.create_area(area_number, "Plain", "MT-0")
        couplers.append(f"{area_number}.0.0")
    area = next(a for a in proj.get_areas() if a.area_number == area_number)
    line = proj.create_line(area.id, 9, "Plain", "MT-0")
    assert line is not None
    limits = site.limits
    # What moves needs room at its new place while the lines are not connected yet.
    limits.max_security_individual_address_entries = 2
    assert device.individual_address.startswith("1.1.")
    for address in couplers:
        coupler = add_plain(proj, site.receiver)
        assert _set_address(proj, coupler, address)
    assert _set_address(proj, site.plain, f"{area_number}.9.4")
    limits.max_security_individual_address_entries = 1
    assert _table(proj, site.receiver) == (1, 1)
    proj.take_notices()
    return line


def test_deleting_a_line_tells_it(site: Site) -> None:
    proj = site.proj
    proj.remove_line(on_another_line(site))
    assert proj.find_device_by_node_id(site.plain) is None
    assert _table(proj, site.receiver) == (2, 2)
    assert proj.take_notices() == site.message()


def test_deleting_an_area_tells_it(site: Site) -> None:
    proj = site.proj
    on_another_line(site, area_number=5)
    area = next(a for a in proj.get_areas() if a.area_number == 5)
    proj.remove_area(area.id)
    assert proj.find_device_by_node_id(site.plain) is None
    assert _table(proj, site.receiver) == (2, 2)
    assert proj.take_notices() == site.message()


def test_deleting_the_area_with_all_devices_tells_nothing(site: Site) -> None:
    proj = site.proj
    area = next(a for a in proj.get_areas() if a.area_number == 1)
    proj.remove_area(area.id)
    assert proj.devices == [] and proj.take_notices() == []


def test_deleting_a_segment_tells_it(site: Site) -> None:
    proj, pid = site.proj, site.proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    place = proj.device_segments()[site.receiver]
    line = next(
        line
        for area in proj.get_areas()
        for line in proj.get_lines(area.id)
        if line.main_segment_id == place
    )
    segment = proj.add_segment(line.id, "Plain", "MT-0")
    assert segment is not None
    # A coupler in the clear on the segment, so that it is in the security domain of its line.
    coupler = add_plain(proj, site.receiver)
    session = proj._svc._state(pid).session  # pyright: ignore[reportPrivateUsage]
    session.info["security_context"].coupler = lambda row: (row.id == coupler, False)
    session.info["security_context"].product = lambda row: row.id
    limits = site.limits
    limits.max_security_individual_address_entries = 2
    for node in (coupler, site.plain):
        proj.move_device_to_segment(node, segment)
    limits.max_security_individual_address_entries = 1
    assert _table(proj, site.receiver) == (1, 1)
    proj.take_notices()
    proj.remove_segment(segment)
    assert proj.find_device_by_node_id(site.plain) is None
    assert _table(proj, site.receiver) == (2, 2)
    assert proj.take_notices() == site.message()


def test_a_cut_device_is_pasted_only_where_the_tables_have_room(site: Site) -> None:
    """Cutting alone changes nothing. On a line of its own, the device keeps the group address in
    the clear there only: pasting it there is refused like every other move."""
    proj = site.proj
    area = next(a for a in proj.get_areas() if a.area_number == 1)
    line = proj.create_line(area.id, 9, "Plain", "MT-0")
    (segment,) = [x.main_segment_id for x in proj.get_lines(area.id) if x.id == line]
    target = PasteTarget("segment", segment)
    history, device = proj.history(), site.device(site.receiver)
    assert proj.move_pasted(
        "device", [site.plain], target
    ) == S.SECURE_TABLES_NO_ROOM.format(
        device=f"{device.individual_address} {device.display_name}"
    )
    assert proj.history() == history and proj.take_notices() == []
    site.limits.max_security_individual_address_entries = 2
    assert proj.move_pasted("device", [site.plain], target) is None
    assert site.device(site.plain).individual_address.startswith("1.9.")
    assert _table(proj, site.receiver) == (2, 2)
    assert proj.take_notices() == []


def test_a_group_address_taken_from_an_unsecured_tunnel(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tunnels(monkeypatch)
    interface, peer = _interface(proj)
    pid = proj._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    proj._svc.set_ip_secrets(pid, interface, secure_tunnelling=False)  # pyright: ignore[reportPrivateUsage]
    (shared,) = [ga.id for ga in proj.group_addresses if ga.name == "Shared"]
    for _ in range(2):
        (sender,) = proj.clone_device(peer)
        device = proj.find_device_by_node_id(sender)
        assert device is not None
        proj.set_secure_commissioning(device, True)
        assert proj.link_com_object_to_ga(_output(proj, sender).db_id, shared)
    device = proj.find_device_by_node_id(peer)
    assert device is not None and _table(proj, peer) == (0, 0)
    monkeypatch.setattr(
        _TableLimits(device.app), "max_security_individual_address_entries", 1
    )
    proj.take_notices()
    assert proj.change_bus_interface_group_addresses(interface, "BI-1", remove=[shared])
    assert _table(proj, peer) == (1, 2)
    ((level, text),) = proj.take_notices()
    line = S.SECURE_TABLES_SENDERS_NEEDED.format(
        device=f"{device.individual_address} {device.display_name}", places=1, needed=2
    )
    assert level == "warning"
    assert text.splitlines()[0] == S.SECURE_TABLES_TOO_SMALL
    assert line in text.splitlines()
    assert proj.undo()
    assert proj.take_notices() == []


def test_a_long_list_ends_with_a_number(site: Site) -> None:
    proj = site.proj
    site.limits.max_security_individual_address_entries = 0
    nodes = [site.receiver]
    for _ in range(6):
        (copy,) = proj.clone_device(site.receiver, include_links=True)
        proj.set_secure_commissioning(site.device(copy), True)
        nodes.append(copy)
    site.limits.max_security_individual_address_entries = 1
    proj.take_notices()
    with proj.noticing_outgrown() as outgrown:
        proj.remove_device(site.plain)
    # The copies' objects may send on the group address as well.
    assert set(nodes) <= {tables.device.node_id for tables in outgrown}
    ((_, text),) = proj.take_notices()
    head, *shown, more = text.splitlines()
    assert head == S.SECURE_TABLES_TOO_SMALL and len(shown) == 5
    assert more == S.PARAMETER_REMOVED_LINKS_MORE.format(count=len(outgrown) - 5)


def test_without_secured_devices_nothing_is_counted(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = proj.devices[0].node_id
    (other,) = proj.clone_device(node)
    (ga,) = _addresses(proj, "Plain")
    _join_group(proj, node, ga)
    _join_group(proj, other, ga)
    monkeypatch.setattr(
        proj._svc,  # pyright: ignore[reportPrivateUsage]
        "security_table_sizes",
        lambda *_a, **_k: pytest.fail("counted"),
    )
    proj.remove_device(other)
    assert proj.take_notices() == []


def test_a_removal_that_secures_nothing_is_not_counted(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting is not slower: the tables are counted only when one of them has grown."""
    proj = site.proj
    add_plain(proj, site.receiver, site.shared)
    monkeypatch.setattr(
        proj._svc,  # pyright: ignore[reportPrivateUsage]
        "security_table_sizes",
        lambda *_a, **_k: pytest.fail("counted"),
    )
    proj.remove_device(site.plain)
    proj.unlink_com_object_from_ga(site.link(site.sender))
    assert proj.take_notices() == []


def test_what_is_not_told_yet_goes_with_the_project(site: Site) -> None:
    proj = site.proj
    proj.remove_device(site.plain)
    path = proj.path
    assert path is not None
    proj.close()
    proj.open(path, "test")
    # As full as it was: the limit is set again for the program read anew.
    site.limits.max_security_individual_address_entries = 1
    assert _table(proj, site.receiver) == (2, 2)
    assert proj.take_notices() == []
