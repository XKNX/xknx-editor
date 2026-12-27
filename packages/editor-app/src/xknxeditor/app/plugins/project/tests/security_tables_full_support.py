from __future__ import annotations

from typing import Any

import pytest

from xknxeditor.app.plugins.project.service import ProjectService

from .bulk_undo_support import _secure_pair
from .sending_address_support import _addresses, _output, _security_table, _TableLimits


def _table(proj: ProjectService, node_id: int) -> tuple[int, int]:
    """How many group keys and senders a download writes into the device, which may be none."""
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    if proj._group_security(device) is None:  # pyright: ignore[reportPrivateUsage]
        return 0, 0
    return _security_table(proj, node_id)


def _program(proj: ProjectService, node_id: int) -> _TableLimits:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None and device.app is not None
    return _TableLimits(device.app)


def _device_of(proj: ProjectService, co_id: int) -> Any:
    return proj._objects_by_id()[co_id][0]  # pyright: ignore[reportPrivateUsage]


def _device_objects(proj: ProjectService, node_id: int) -> list[Any]:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device.get_visible_com_objects()


def _address(proj: ProjectService, node_id: int) -> str:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device.individual_address


def _set_address(proj: ProjectService, node_id: int, address: str) -> bool:
    return proj.set_device_individual_address(node_id, _address(proj, node_id), address)


def _separated(proj: ProjectService, full: tuple[int, int, int]) -> dict[str, int]:
    """The other device sends on the address the full device listens to, but on a line of another
    area, whose main line has a device in the clear on the address: what is secured below does
    not get past it."""
    receiver, shared, co_id = full
    proj.create_area(2, "Two", "MT-0")
    area = next(a for a in proj.get_areas() if a.area_number == 2)
    main = next(ln for ln in proj.get_lines(area.id) if ln.line_number == 0)
    line = proj.create_line(area.id, 1, "Below", "MT-0")
    assert line is not None and main.main_segment_id is not None
    sub = proj.add_segment(main.id, "Sub", "MT-0")
    assert sub is not None
    plain = proj.clone_device(receiver)[0]
    device = proj.find_device_by_node_id(plain)
    assert device is not None
    proj.set_secure_commissioning(device, False)
    proj.move_device_to_segment(plain, main.main_segment_id)
    listening = next(
        co.db_id
        for co in _device_objects(proj, plain)
        if co.db_id is not None
        and not (co.flags.transmit or co.flags.read or co.flags.read_on_init)
    )
    assert proj.link_com_object_to_ga(listening, shared) is not None
    node = _device_of(proj, co_id).node_id
    below = proj.find_line(line)
    assert below is not None and below.main_segment_id is not None
    proj.move_device_to_segment(node, below.main_segment_id)
    assert proj.link_com_object_to_ga(co_id, shared) is not None
    assert _table(proj, receiver) == (2, 1)
    home = next(a for a in proj.get_areas() if a.area_number == 1)
    return {
        "sender": node,
        "main": main.id,
        "line": line,
        "segment": sub,
        "home": home.id,
    }


def _replaceable(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, int, int]:
    """A secure device with room for one group key, listening to two group addresses with an
    object each; the device that keeps the second one in the clear; and a secure one to replace
    it with."""
    template, receiver = _secure_pair(proj)
    (plain,) = proj.clone_device(template)
    device = proj.find_device_by_node_id(plain)
    assert device is not None
    proj.set_secure_commissioning(device, False)
    one, two = _addresses(proj, "One", "Two")
    objects = [
        co.db_id
        for co in _device_objects(proj, receiver)
        if co.flags.communication and co.db_id is not None
    ]
    for co_id, ga_id in zip(objects, (one, two), strict=False):
        assert proj.link_com_object_to_ga(co_id, ga_id) is not None
    assert proj.link_com_object_to_ga(_output(proj, plain).db_id, two) is not None
    monkeypatch.setattr(
        _program(proj, receiver), "max_security_group_key_table_entries", 1
    )
    assert _table(proj, receiver) == (1, 0)
    return receiver, plain, template


def _couplers(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, program: str | None = None
) -> None:
    """The catalog lists the hardware ``program`` (None: every one) as a coupler that can be a
    Security Proxy. On a main segment only the device numbered 0 counts as its coupler."""
    catalog = proj._catalog  # pyright: ignore[reportPrivateUsage]
    media, roles = catalog.program_media, catalog.program_roles
    capabilities = catalog.coupler_capabilities

    def is_one(ref: str) -> bool:
        return program in (None, ref)

    monkeypatch.setattr(
        catalog,
        "program_media",
        lambda ref: ({"MT-0"}, True) if is_one(ref) else media(ref),
    )
    monkeypatch.setattr(
        catalog,
        "program_roles",
        lambda refs: (
            roles([ref for ref in refs if not is_one(ref)])
            | {ref: (True, "MV-0912") for ref in refs if is_one(ref)}
        ),
    )
    monkeypatch.setattr(
        catalog,
        "coupler_capabilities",
        lambda ref: {"SecurityProxy"} if is_one(ref) else capabilities(ref),
    )
    proj._bump()  # pyright: ignore[reportPrivateUsage]


def _main_segment(proj: ProjectService, line_id: int) -> int:
    line = proj.find_line(line_id)
    assert line is not None and line.main_segment_id is not None
    return line.main_segment_id
