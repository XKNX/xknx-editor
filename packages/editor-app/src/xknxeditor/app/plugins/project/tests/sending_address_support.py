from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import Application

from .bulk_undo_support import _join_group, _secure_pair


def _limit(name: str) -> property:
    def write(limits: _TableLimits, value: int) -> None:
        app = limits.app
        app._facts = replace(app.facts, **{name: value})  # pyright: ignore[reportPrivateUsage]

    return property(lambda limits: getattr(limits.app.facts, name), write)


class _TableLimits:
    """How large an application lets the security tables be, to be read and set."""

    max_security_group_key_table_entries = _limit(
        "max_security_group_key_table_entries"
    )
    max_security_individual_address_entries = _limit(
        "max_security_individual_address_entries"
    )

    def __init__(self, app: Application) -> None:
        self.app = app


def _output(proj: ProjectService, node_id: int) -> Any:
    """The object of the push-button that transmits."""
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return next(co for co in device.get_visible_com_objects() if co.flags.transmit)


def _addresses(proj: ProjectService, *names: str) -> list[int]:
    created = [proj.create_group_address(None, name) for name in names]
    return [ga for ga in created if ga is not None]


def _security_table(proj: ProjectService, node_id: int) -> tuple[int, int]:
    """How many group keys and senders a download writes into the device."""
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    security = proj._group_security(device)  # pyright: ignore[reportPrivateUsage]
    assert security is not None
    return len(security.keys), len(security.senders)


def _full_receiver(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> tuple[int, int, int]:
    """A device whose table has room for one sender and holds one already, the group address
    it listens to besides, and an object without links of another device that can send."""
    first, receiver = _secure_pair(proj)
    other = proj.clone_device(receiver)[0]
    device = proj.find_device_by_node_id(other)
    assert device is not None and device.app is not None
    proj.set_secure_commissioning(device, True)
    heard, shared = _addresses(proj, "Heard", "Shared")
    assert proj.link_com_object_to_ga(_output(proj, other).db_id, heard) is not None
    _join_group(proj, receiver, heard)
    _join_group(proj, receiver, shared)
    assert _security_table(proj, receiver) == (2, 1)
    monkeypatch.setattr(
        _TableLimits(device.app), "max_security_individual_address_entries", 1
    )
    return receiver, shared, _output(proj, first).db_id
