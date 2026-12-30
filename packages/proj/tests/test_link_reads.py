"""A new link asks whether a device on its group address is commissioned securely. That takes as
many queries on a group address with many devices as on one with few."""

from __future__ import annotations

import itertools

import pytest
from sqlalchemy import event

from packages.proj.tests.loaded_secure_peers_support import _closed as _closed
from packages.proj.tests.loaded_secure_peers_support import _Site
from packages.proj.tests.loaded_secure_peers_support import site as site
from xknxeditor.proj.core.events import devices_affected_by_link
from xknxeditor.proj.core.ga_security import secure_commissioned
from xknxeditor.proj.models import Device


def _queries_of_a_link(site: _Site, name: str, ga: str) -> int:
    state = site.svc._state(site.pid)  # type: ignore[attr-defined]
    state.session.expire_all()
    queries: list[str] = []

    def record(*args: object) -> None:
        queries.append(str(args[2]))

    event.listen(state.engine, "after_cursor_execute", record)
    try:
        site.link(name, ga)
    finally:
        event.remove(state.engine, "after_cursor_execute", record)
    return len(queries)


def test_a_link_reads_the_devices_on_its_address_together(site: _Site) -> None:
    for number in range(1, 15):
        site.add(f"D{number}", number, secure=False)
    for number in range(1, 3):
        site.link(f"D{number}", "G1")
    for number in range(3, 13):
        site.link(f"D{number}", "G2")
    assert _queries_of_a_link(site, "D13", "G1") == _queries_of_a_link(
        site, "D14", "G2"
    )


@pytest.mark.parametrize(
    ("joining", "on_it"), list(itertools.product((False, True), repeat=2))
)
def test_a_securely_commissioned_device_affects_all_on_the_address(
    site: _Site, joining: bool, on_it: bool
) -> None:
    """The one that joins as well as one on it already, whichever of them it is."""
    site.add("A", 1, secure=False)
    site.add("B", 2, secure=on_it)
    site.add("C", 3, secure=joining)
    for name in ("A", "B"):
        site.link(name, "G1")
    session = site.svc._state(site.pid).session  # type: ignore[attr-defined]
    joined = session.get_one(Device, site.devices["C"])
    assert secure_commissioned(joined) is joining
    affected = devices_affected_by_link(session, site.objects["C"], site.gas["G1"])
    names = "ABC" if joining or on_it else "C"
    assert affected == {site.devices[name] for name in names}
