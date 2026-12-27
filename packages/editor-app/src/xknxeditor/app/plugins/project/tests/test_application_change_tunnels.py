"""The tunnels of a KNX IP Secure interface keep their settings when the device gets another
application program: password, name, group addresses and whether they are secured."""

from __future__ import annotations

import pytest

from xknxeditor.app.plugins.project.tests.application_change_tunnels_support import (
    _NEW,
    _OLD,
    _SMALL,
    _Interface,
    _program,
)
from xknxeditor.app.plugins.project.tests.application_change_tunnels_support import (
    interface as interface,
)

# AccessType and AddressIndex by the number in the id. The new version numbers its bus interfaces
# another way and has one tunnel more; the third one has fewer.


def test_a_change_keeps_the_tunnels(interface: _Interface) -> None:
    before = interface.tunnels()
    passwords, _users = interface.downloaded()
    assert len(before) == 2
    assert all(address and password for address, password in before.values())
    steps = len(interface.project.history())

    interface.change(_NEW)

    after = interface.tunnels()
    assert {user: after[user] for user in before} == before
    # The tunnel only the new version has got a password too.
    assert len(after) == 3 and after[4][1]
    assert len(interface.project.history()) == steps + 1
    downloaded, users = interface.downloaded()
    assert {user: downloaded[user] for user in passwords} == passwords
    assert users == [(2, 1), (3, 2), (4, 3)]


def test_undo_and_redo_keep_the_tunnels(interface: _Interface) -> None:
    before = interface.tunnels()
    interface.change(_NEW)
    after = interface.tunnels()
    # A password changed after the step is no undo step: it stays on its tunnel.
    interface.project.set_ip_secure_settings(
        interface.device, interface_password=(f"{_NEW}_BI-1", "Another1")
    )

    assert interface.project.undo()
    assert interface.tunnels() == {2: before[2], 3: (before[3][0], "Another1")}
    assert interface.project.redo()
    assert interface.tunnels() == {**after, 3: (after[3][0], "Another1")}


def test_a_change_keeps_the_other_settings_of_a_tunnel(interface: _Interface) -> None:
    interface.set_up(3, Name="Tablet", Comment="In the hall")
    settings = dict(interface.entries()[f"{_OLD}_BI-3"].attrib)

    interface.change(_NEW)

    # The second tunnel is the first bus interface of the new version.
    tunnel = interface.entries()[f"{_NEW}_BI-1"]
    assert dict(tunnel.attrib) == {**settings, "RefId": f"{_NEW}_BI-1"}
    assert [c.get("GroupAddressRefId") for c in tunnel.iter("Connector")] == ["GA-1"]


def test_unsecured_tunnels_stay_unsecured(interface: _Interface) -> None:
    project = interface.project
    project.set_ip_secure_settings(interface.device, secure_tunnelling=False)
    interface.change(_NEW)
    settings = project.ip_secure_settings(interface.device)
    assert settings is not None and not settings.secure_tunnelling
    # Also the tunnel only the new version has.
    assert {e.get("IsSecureEnabled") for e in interface.entries().values()} == {"false"}


def test_an_update_keeps_the_tunnels(
    interface: _Interface, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = interface.tunnels()
    monkeypatch.setattr(
        interface.project, "local_update_target", lambda _: _program(_NEW)
    )
    assert interface.project.update_application(interface.device) is not None
    after = interface.tunnels()
    assert {user: after[user] for user in before} == before
    assert len(after) == 3


def test_a_tunnel_the_new_application_lacks_waits_for_the_change_back(
    interface: _Interface,
) -> None:
    before = interface.tunnels()
    interface.change(_SMALL)
    assert interface.tunnels() == {2: before[2]}
    # Stored, but neither shown nor downloaded.
    assert f"{_OLD}_BI-3" in interface.entries()
    passwords, users = interface.downloaded()
    assert users == [(2, 1)] and before[3][1] not in passwords.values()
    interface.reopen()
    assert interface.tunnels() == {2: before[2]}

    interface.change(_OLD)
    assert interface.tunnels() == before


def test_a_project_changed_before_is_repaired_when_it_opens(
    interface: _Interface, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = interface.tunnels()
    interface.change_as_before(monkeypatch, _NEW)
    steps = len(interface.project.history())

    interface.reopen()

    after = interface.tunnels()
    assert {user: after[user] for user in before} == before
    assert len(after) == 3 and after[4][1]
    assert len(interface.project.history()) == steps
    stored = interface.entries().keys()
    interface.reopen()
    assert interface.tunnels() == after and interface.entries().keys() == stored
    # The step of the earlier version knows nothing of the tunnels.
    project = interface.project
    assert project.undo()
    assert interface.tunnels() == before
    assert project.redo()
    assert interface.tunnels() == after
    first, *_, last = sorted(entry.id for entry in project.history())
    project.jump_to(first)
    assert interface.tunnels() == before
    project.jump_to(last)
    assert interface.tunnels() == after


def test_without_the_old_application_the_passwords_stay_stored(
    interface: _Interface, monkeypatch: pytest.MonkeyPatch
) -> None:
    interface.change_as_before(monkeypatch, _NEW)
    stored = interface.entries().keys()
    known = interface.project._catalog.get_application
    monkeypatch.setattr(
        interface.project._catalog,
        "get_application",
        lambda app: None if app == _OLD else known(app),
    )
    interface.reopen()
    assert interface.tunnels() == {}
    assert interface.entries().keys() == stored


def test_a_group_address_assigned_to_a_tunnel_goes_with_it(
    interface: _Interface,
) -> None:
    project = interface.project
    project.set_ip_secure_settings(interface.device, secure_tunnelling=False)
    ga = project.create_group_address_value(0x0801, "Hall")
    assert ga is not None
    node = interface.device.node_id

    def assigned() -> dict[str, list[int]]:
        assert project._pid is not None
        return project._svc.bus_interface_group_address_ids(project._pid, node)

    # One of the tunnels the old application has, and later the one only the new one has.
    project.change_bus_interface_group_addresses(node, f"{_OLD}_BI-3", add=[ga])
    assert assigned() == {f"{_OLD}_BI-3": [ga]}
    interface.change(_NEW)
    assert assigned() == {f"{_NEW}_BI-1": [ga]}
    project.change_bus_interface_group_addresses(node, f"{_NEW}_BI-5", add=[ga])
    both = {f"{_NEW}_BI-1": [ga], f"{_NEW}_BI-5": [ga]}
    assert assigned() == both

    assert project.undo() and assigned() == {f"{_NEW}_BI-1": [ga]}
    assert project.undo() and assigned() == {f"{_OLD}_BI-3": [ga]}
    assert project.undo() and assigned() == {}
    while project.redo():
        pass
    assert assigned() == both
