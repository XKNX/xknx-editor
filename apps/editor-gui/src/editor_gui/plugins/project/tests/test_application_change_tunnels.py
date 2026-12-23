"""The tunnels of a KNX IP Secure interface keep their settings when the device gets another
application program: password, name, group addresses and whether they are secured."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from editor_gui.device import Device
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.catalog.core.hardware import ProgramSummary
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.proj.models import Device as DeviceRow

_HW = "M-00FA_H-1-1"
_OLD, _NEW, _SMALL = (f"M-00FA_A-0D06-0{n}-0000" for n in (1, 2, 3))
_PASSWORD = "Projekt-Passwort-9"

# AccessType and AddressIndex by the number in the id. The new version numbers its bus interfaces
# another way and has one tunnel more; the third one has fewer.
_INTERFACES = {
    _OLD: {1: ("Internal", 0), 2: ("Tunneling", 1), 3: ("Tunneling", 2)},
    _NEW: {
        1: ("Tunneling", 2),
        2: ("Tunneling", 1),
        4: ("Internal", 0),
        5: ("Tunneling", 3),
    },
    _SMALL: {7: ("Tunneling", 1)},
}


def _application(app: str) -> Any:
    interfaces = "".join(
        f'<BusInterface Id="{app}_BI-{n}" AddressIndex="{index}" AccessType="{access}"'
        f' Text="Interface {n}" />'
        for n, (access, index) in _INTERFACES[app].items()
    )
    tunnels = sum(access == "Tunneling" for access, _ in _INTERFACES[app].values())
    xml = f"""<KNX xmlns="http://knx.org/xml/project/23" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{app}" ApplicationNumber="15" ApplicationVersion="{app[-6]}"
    ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="IP interface"
    LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
    DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0"
    IsSecureEnabled="true" AdditionalAddressesCount="{tunnels}">
<Static><Code /><BusInterfaces>{interfaces}</BusInterfaces></Static>
<Dynamic><ChannelIndependentBlock /></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    return parse_application_xml(xml.encode(), "M-00FA")[0]


def _program(app: str) -> ProgramSummary:
    return ProgramSummary(
        id=f"{_HW}_HP-{app[-12:]}",
        hardware_id=_HW,
        application_id=app,
        application_name="IP interface",
        application_number=15,
        application_version=int(app[-6]),
        registration_status="Registered",
    )


@dataclass
class _Interface:
    project: ProjectService
    path: Path

    @property
    def device(self) -> Device:
        (device,) = self.project.devices
        return device

    def change(self, app: str) -> None:
        assert self.project.change_application(self.device, _program(app))

    def tunnels(self) -> dict[int, tuple[str | None, str]]:
        """Tunnelling address and password of each tunnel the device has, by its user."""
        settings = self.project.ip_secure_settings(self.device)
        assert settings is not None
        return {
            interface.user_id: (interface.address, interface.password)
            for interface in settings.interfaces
            if interface.user_id is not None
        }

    def row(self) -> tuple[Session, DeviceRow]:
        project = self.project
        assert project._pid is not None
        session = project._svc._state(project._pid).session
        (row,) = session.query(DeviceRow)
        return session, row

    def entries(self) -> dict[str, ET.Element]:
        """The stored ``<BusInterface>`` elements by their ``@RefId``."""
        _session, row = self.row()
        root = ET.fromstring((row.extra_subtrees or {})["BusInterfaces"])
        return {element.get("RefId", ""): element for element in root}

    def set_up(self, number: int, **attributes: str) -> None:
        """Set ``attributes`` of a tunnel of the old application and assign it a group address."""
        session, row = self.row()
        assert row.extra_subtrees is not None
        root = ET.fromstring(row.extra_subtrees["BusInterfaces"])
        (tunnel,) = (e for e in root if e.get("RefId") == f"{_OLD}_BI-{number}")
        tunnel.attrib.update(attributes)
        connectors = ET.SubElement(tunnel, "Connectors")
        ET.SubElement(connectors, "Connector", GroupAddressRefId="GA-1")
        row.extra_subtrees = {
            **row.extra_subtrees,
            "BusInterfaces": ET.tostring(root, encoding="unicode"),
        }
        session.commit()
        self.project._bump()

    def change_as_before(self, monkeypatch: pytest.MonkeyPatch, app: str) -> None:
        """Change the application as earlier versions did, which left the tunnels behind."""
        with monkeypatch.context() as patch:
            patch.setattr(self.project, "_changed_bus_interfaces", lambda *_: {})
            patch.setattr(self.project, "_complete_ip_secrets", lambda *_: None)
            self.change(app)
        assert self.tunnels() == {}

    def downloaded(self) -> tuple[dict[int, str], list[tuple[int, int]]]:
        config = self.project.ip_secure_config(self.device)
        assert config is not None
        return config.user_passwords, list(config.tunnelling_users)

    def reopen(self) -> None:
        self.project.close()
        self.project.open(self.path, _PASSWORD)


@pytest.fixture
def interface(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Interface]:
    """A project with a KNX IP Secure interface on the old application, commissioned securely."""
    applications = {app: _application(app) for app in _INTERFACES}
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    monkeypatch.setattr(catalog, "get_application", applications.get)
    monkeypatch.setattr(
        catalog,
        "get_program_application_id",
        {_program(app).id: app for app in _INTERFACES}.get,
    )
    monkeypatch.setattr(catalog, "hardware_is_ip_enabled", lambda _: True)
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "project"))
    path = tmp_path / "p.xknx"
    project.new(path)
    project.set_project_password(_PASSWORD)
    assert project.add_device(f"{_HW}_P-1", _program(_OLD).id, "IP", applications[_OLD])
    result = _Interface(project, path)
    assert project.set_secure_commissioning(result.device, True)
    yield result
    if project.is_open:
        project.close()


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
