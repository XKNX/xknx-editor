"""The group addresses assigned to a tunnel of an IP interface: Home Assistant or a visualisation
behind the tunnel uses them, so the couplers on the way let them through."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.service_mixins.history_labels import _history_label
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.test_device_resolution import _open
from editor_gui.plugins.project.tests.test_filter_table_unloaded_devices import (
    _as_coupler,
    _device,
    _downloaded,
    _lose_product,
    _shown,
    _two_lines,
    _TwoLines,
    _with_filter_table,
)
from editor_gui.plugins.project.ui import secure_commissioning
from editor_gui.plugins.project.ui.secure_commissioning import SecureCommissioningDialog
from xknxeditor.proj.core import application_digest
from xknxeditor.proj.core.application_digest import BusInterfaceDef

from ._clicks import Clicks

_USB, _FIRST, _SECOND = "BI-0", "BI-1", "BI-2"


def with_tunnels(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fixture's application as one with a USB interface and two tunnels."""
    digest = application_digest.application_digest
    interfaces = (
        BusInterfaceDef(_USB, "USB", 0),
        BusInterfaceDef(_FIRST, "Tunneling", 1),
        BusInterfaceDef(_SECOND, "Tunneling", 2),
    )

    def patched(*args: Any) -> application_digest.ApplicationDigest:
        return dataclasses.replace(digest(*args), bus_interfaces=interfaces)

    monkeypatch.setattr(application_digest, "application_digest", patched)
    monkeypatch.setattr(
        application_digest, "program_bus_interfaces", lambda _program: interfaces
    )


@dataclass
class _Site:
    project: ProjectService
    lines: _TwoLines

    def ga(self, address: str) -> int:
        return next(g.id for g in self.project.group_addresses if g.address == address)

    def change(self, ref: str = _FIRST, **change: list[int]) -> set[int] | None:
        return self.project.change_bus_interface_group_addresses(
            self.lines.inside, ref, **change
        )

    def load_coupler(self) -> None:
        """What the editor records after a download of the coupler."""
        coupler = self.lines.coupler
        communication = self.project.group_communication_for(
            _device(self.project, coupler)
        )
        assert communication is not None
        self.project.record_download(
            coupler, "full", filter_table=communication.filter_table
        )

    def table(self) -> list[str]:
        return _shown(self.project, self.lines.coupler)


@pytest.fixture
def site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Site]:
    """The lines of ``_two_lines``, all loaded. The device 1.1.5 behind the coupler 1.1.0 is the
    interface: its first tunnel has the address 1.1.251, the second one none."""
    with_tunnels(monkeypatch)
    _with_filter_table(monkeypatch)
    lines = _two_lines(tmp_path)
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    _as_coupler(catalog)
    project = _open(catalog, lines.path)
    project.set_additional_address(lines.inside, 1, "1.1.251")
    project.set_additional_address_name(lines.inside, 1, "Home Assistant")
    project.set_additional_address(lines.inside, 2, None)
    project.record_download(lines.inside, "full")
    assert project.pending_downloads() == {}
    yield _Site(project, lines)
    project.close()
    catalog._service.close()


def test_an_assigned_address_passes_the_coupler(site: _Site) -> None:
    project, coupler = site.project, site.lines.coupler
    assert site.table() == ["1/0/1"]
    cursor = project.cursor

    # 1/0/3 is only linked on the other line, so far nothing on this one uses it.
    assert site.change(add=[site.ga("1/0/3")]) == {coupler}
    assert site.table() == ["1/0/1", "1/0/3"]
    device = project.find_device_by_node_id(coupler)
    assert device is not None
    assert _downloaded(project, coupler) == [0x0801, 0x0803]
    # The coupler has to be loaded, the interface itself holds nothing of it.
    assert project.pending_downloads() == {coupler: ("group_communication",)}

    project.undo()
    assert project.cursor == cursor
    assert site.table() == ["1/0/1"]
    assert project.pending_downloads() == {}
    project.redo()
    assert site.table() == ["1/0/1", "1/0/3"]
    assert project.pending_downloads() == {coupler: ("group_communication",)}


def test_a_removed_address_no_longer_passes(site: _Site) -> None:
    site.change(add=[site.ga("1/0/3")])
    site.load_coupler()
    assert site.project.pending_downloads() == {}
    assert site.change(remove=[site.ga("1/0/3")]) == {site.lines.coupler}
    assert site.table() == ["1/0/1"]


def test_a_change_taken_back_by_another_needs_no_download(site: _Site) -> None:
    site.change(add=[site.ga("1/0/3")])
    # The coupler never got the table with it.
    assert site.change(remove=[site.ga("1/0/3")]) == set()
    assert site.project.pending_downloads() == {}


def test_a_tunnel_that_gets_its_address_later(site: _Site) -> None:
    project = site.project
    assert site.change(_SECOND, add=[site.ga("1/0/3")]) == set()
    project.set_additional_address(site.lines.inside, 2, "1.1.252")
    assert site.table() == ["1/0/1", "1/0/3"]
    assert project.couplers_needing_download() == {site.lines.coupler}


def test_a_coupler_whose_table_stays_needs_no_download(site: _Site) -> None:
    # 1/0/2 is only linked on the interface's own line, 1/0/1 passes already.
    assert site.change(add=[site.ga("1/0/2"), site.ga("1/0/1")]) == set()
    # A tunnel without an address is not in use.
    assert site.change(_SECOND, add=[site.ga("1/0/3")]) == set()
    assert site.table() == ["1/0/1"]
    assert site.project.pending_downloads() == {}
    assert site.change(add=[site.ga("1/0/1")]) is None


def _routing(
    site: _Site,
    ref: str = _FIRST,
    add: tuple[str, ...] = (),
    remove: tuple[str, ...] = (),
) -> list[tuple[int, str, int, int]]:
    routing = site.project.coupler_routing(
        site.lines.inside,
        ref,
        frozenset(map(site.ga, add)),
        frozenset(map(site.ga, remove)),
    )
    assert routing is not None
    return [(c.node_id, c.address, c.before, c.after) for c in routing]


def test_what_passes_the_coupler_after_a_change_is_told_before_it(site: _Site) -> None:
    project, coupler = site.project, site.lines.coupler
    revision, cursor = project.revision, project.cursor
    # 1/0/2 is only linked on the interface's own line, 1/0/1 passes already.
    every = ("1/0/1", "1/0/2", "1/0/3")
    assert _routing(site) == [(coupler, "1.1.0", 1, 1)]
    assert _routing(site, add=every) == [(coupler, "1.1.0", 1, 2)]
    assert (project.revision, project.cursor) == (revision, cursor)
    assert site.table() == ["1/0/1"]

    # As it is once it is made.
    site.change(add=[site.ga(a) for a in every])
    assert len(site.table()) == 2
    assert _routing(site) == [(coupler, "1.1.0", 2, 2)]
    # 1/0/1 is still linked to a group object of the interface.
    assert _routing(site, remove=("1/0/1",)) == [(coupler, "1.1.0", 2, 2)]
    assert _routing(site, remove=("1/0/3",)) == [(coupler, "1.1.0", 2, 1)]
    project.undo()
    assert _routing(site) == [(coupler, "1.1.0", 1, 1)]


def test_an_address_of_another_tunnel_still_passes(site: _Site) -> None:
    ga = site.ga("1/0/3")
    site.change(add=[ga])
    site.change(_USB, add=[ga])
    assert _routing(site, remove=("1/0/3",)) == [(site.lines.coupler, "1.1.0", 2, 2)]


def test_a_tunnel_not_in_use_changes_no_coupler(site: _Site) -> None:
    assert _routing(site, _SECOND, add=("1/0/3",)) == [
        (site.lines.coupler, "1.1.0", 1, 1)
    ]


def test_the_couplers_of_what_the_project_lacks(site: _Site) -> None:
    project = site.project
    assert project.coupler_routing(999, _FIRST) == []
    with pytest.raises(ValueError, match="BI-9"):
        project.coupler_routing(site.lines.inside, "BI-9")
    # Without a coupler there is no filter table.
    assert project.set_device_individual_address(site.lines.coupler, "1.1.0", "1.1.9")
    assert _routing(site, add=("1/0/3",)) == []


@pytest.mark.parametrize(
    ("missing", "expected"), [("outside", [("1.1.0", 1, 2)]), ("coupler", [])]
)
def test_the_couplers_without_all_product_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    missing: str,
    expected: list[tuple[str, int, int]],
) -> None:
    """The links of a device without product data count, but nobody can tell that it is a
    coupler."""
    with_tunnels(monkeypatch)
    lines = _two_lines(tmp_path)
    _lose_product(lines.path, getattr(lines, missing))
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    _as_coupler(catalog)
    project = _open(catalog, lines.path)
    outside = frozenset(project.group_address_ids("1/0/3"))
    routing = project.coupler_routing(lines.inside, _USB, outside)
    assert routing is not None
    assert [(c.address, c.before, c.after) for c in routing] == expected
    project.close()
    catalog._service.close()


def test_the_interfaces_of_a_device(site: _Site) -> None:
    site.change(add=[site.ga("1/0/3"), site.ga("1/0/1")])
    assert [
        (i.ref_id, i.access, i.index, i.address, i.name)
        for i in site.project.bus_interfaces(site.lines.inside)
    ] == [
        (_USB, "USB", 0, "1.1.5", ""),
        (_FIRST, "Tunneling", 1, "1.1.251", "Home Assistant"),
        (_SECOND, "Tunneling", 2, None, ""),
    ]
    assert [
        [g.address for g in i.group_addresses]
        for i in site.project.bus_interfaces(site.lines.inside)
    ] == [[], ["1/0/3", "1/0/1"], []]
    assert site.project.bus_interfaces(999) == []


def test_an_interface_the_application_lacks(site: _Site) -> None:
    with pytest.raises(ValueError, match="BI-9"):
        site.change("BI-9", add=[site.ga("1/0/3")])


def _secure_tunnel(site: _Site, secured: bool) -> None:
    """Store whether the first tunnel is secured (``@IsSecureEnabled``)."""
    project, node = site.project, site.lines.inside
    assert project._pid is not None
    if not project.project_password:
        project.set_project_password("test-only")
    project._svc.set_ip_secrets(
        project._pid, node, bus_interface_passwords={_FIRST: "one"}
    )
    project._svc.set_ip_secrets(project._pid, node, secure_tunnelling=secured)


def test_an_object_that_requires_security_stays_secured(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tunnel that is not secured would put its group address in the clear, as a link of a
    device commissioned in the clear does."""
    monkeypatch.setattr(site.project, "com_object_requires_security", lambda _co: True)
    _secure_tunnel(site, False)
    with pytest.raises(ValueError) as error:
        site.change(add=[site.ga("1/0/3")])
    # It names the interface and the address, which may be one of a whole group.
    assert str(error.value).startswith("1.1.5 ")
    assert str(error.value).endswith(f", 1/0/3: {M.GA_SECURE_REQUIRED}")
    assert site.table() == ["1/0/1"]
    # One that nothing is linked to is free.
    free = site.project.create_group_address("1/0/9", "Free")
    assert free is not None
    assert site.change(add=[free]) == set()
    # Only the tunnel's own setting counts, not that its device is commissioned in the clear.
    _secure_tunnel(site, True)
    assert not site.project.secure_commissioning_of(site.lines.inside)
    assert site.change(add=[site.ga("1/0/3")]) == {site.lines.coupler}


def test_a_plain_interface_takes_an_address_that_stays_secured(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(site.project, "com_object_requires_security", lambda _co: True)
    assert site.change(add=[site.ga("1/0/3")]) == {site.lines.coupler}


def test_a_secured_address_needs_a_secured_tunnel(site: _Site) -> None:
    project = site.project
    project.set_project_password("test-only")
    ga = project.create_group_address("1/0/9", "Secured")
    assert ga is not None
    project.set_group_address_security(ga, "On")
    cursor = project.cursor
    with pytest.raises(ValueError) as error:
        site.change(add=[site.ga("1/0/3"), ga])
    assert str(error.value).endswith(f", 1/0/9: {M.GA_SECURE_TUNNEL_REFUSED}")
    assert project.cursor == cursor
    assert site.table() == ["1/0/1"]


def test_an_address_on_an_unsecured_tunnel_is_not_secured(
    site: _Site, tmp_path: Path
) -> None:
    """The reason names the interface, which no link of the group address tells of."""
    project = site.project
    project.set_project_password("test-only")
    ga = project.create_group_address("1/0/9", "Free")
    assert ga is not None
    site.change(add=[ga])
    device = project.find_device_by_node_id(site.lines.inside)
    assert device is not None
    reason = f"1.1.5 {device.display_name}, 1/0/9: {M.GA_SECURE_TUNNEL_REFUSED}"
    middle = project.create_group_address("2/0/1", "Other")
    assert middle is not None
    ranges = {r.address: r for r in project.get_group_range_tree()}
    secured = ranges["2"]
    assert project.set_element_security("group_range", secured.id, "On") is None
    history = project.history()

    assert project.set_element_security("group_address", ga, "On") == reason
    # The other addresses of the group have linked devices, which are told first.
    path = tmp_path / "groups.xml"
    path.write_text(
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        '<GroupRange Name="Main" RangeStart="2048" RangeEnd="4095">'
        '<GroupRange Name="Middle" RangeStart="2048" RangeEnd="2303">'
        '<GroupAddress Name="Free" Address="1/0/9" Security="On" />'
        "</GroupRange></GroupRange></GroupAddress-Export>"
    )
    with pytest.raises(ValueError) as error:
        project.import_group_addresses(path)
    assert str(error.value) == reason
    assert project.move_group_address(ga, secured.children[0].id) == reason
    assert project.set_element_address("group_address", ga, "2/0/9") == reason
    assert project.history() == history


def test_a_group_with_an_unsecured_tunnel_is_not_secured(site: _Site) -> None:
    project = site.project
    project.set_project_password("test-only")
    ga = project.create_group_address("2/0/1", "Free")
    assert ga is not None
    site.change(add=[ga])
    (group,) = [r for r in project.get_group_range_tree() if r.address == "2"]
    reason = project.set_element_security("group_range", group.id, "On")
    assert reason is not None
    assert reason.endswith(f", 2/0/1: {M.GA_SECURE_TUNNEL_REFUSED}")


@pytest.fixture
def frames() -> Iterator[None]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(context)


@pytest.mark.usefixtures("frames")
def test_unsecured_tunnels_ask_before_they_lose_an_address(
    site: _Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dialog names the tunnel and the group address; the switch and the assignment are one
    undo step."""
    project = site.project
    _secure_tunnel(site, True)
    site.change(add=[site.ga("1/0/3")])
    device = _device(project, site.lines.inside)
    plugin: Any = ProjectPlugin.__new__(ProjectPlugin)
    plugin._api = SimpleNamespace(project=project, log=None)
    dialog = plugin._secure_commissioning_dialog = SecureCommissioningDialog()
    clicks = Clicks(monkeypatch, secure_commissioning)
    shown: list[str] = []
    real_bullet = imgui.bullet_text

    def bullet_text(text: str) -> None:
        shown.append(text)
        real_bullet(text)

    monkeypatch.setattr(imgui, "bullet_text", bullet_text)

    def switch(button: str | None) -> None:
        assert plugin._change_ip_secure(device, "secure_tunnelling", False) is None
        clicks.button = button
        for _frame in range(3):
            imgui.new_frame()
            dialog.render()
            imgui.end_frame()

    def secured() -> bool:
        assert project._pid is not None
        return project._svc.bus_interface_secured(
            project._pid, site.lines.inside, _FIRST
        )

    # Without a group address that has to be secured there is nothing to ask.
    steps = len(project.history())
    switch(None)
    assert not secured() and not shown and len(project.history()) == steps
    project.set_ip_secure_settings(device, secure_tunnelling=True)

    monkeypatch.setattr(project, "com_object_requires_security", lambda _co: True)
    name = next(g.name for g in project.group_addresses if g.address == "1/0/3")
    switch(S.BTN_CANCEL)
    assert set(shown) == {f"1.1.251: 1/0/3 {name}".strip()}
    assert secured() and site.table() == ["1/0/1", "1/0/3"]
    switch(S.SECURE_COMMISSIONING_OFF_CONFIRM)
    assert not secured() and site.table() == ["1/0/1"]
    assert len(project.history()) == steps + 1
    step = max(project.history(), key=lambda entry: entry.id)
    assert step.display_text.startswith("Deactivate secure tunneling of 1.1.5")
    project.undo()
    assert secured() and site.table() == ["1/0/1", "1/0/3"]


def test_the_history_names_the_device() -> None:
    assert (
        _history_label("SetBusInterfaceGroupAddresses", {"target": "1.1.5 Gateway"})
        == "Change group addresses of the tunnels of 1.1.5 Gateway"
    )
