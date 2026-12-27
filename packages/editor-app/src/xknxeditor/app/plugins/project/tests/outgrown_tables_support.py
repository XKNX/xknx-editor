from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService

from .bulk_undo_support import _join_group
from .security_tables_full_support import _set_address, _table
from .sending_address_support import _full_receiver, _TableLimits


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
