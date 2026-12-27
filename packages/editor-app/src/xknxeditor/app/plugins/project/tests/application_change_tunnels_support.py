from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.catalog.core.hardware import ProgramSummary
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.proj.models import Device as DeviceRow

_HW = "M-00FA_H-1-1"
_OLD, _NEW, _SMALL = (f"M-00FA_A-0D06-0{n}-0000" for n in (1, 2, 3))
_PASSWORD = "Projekt-Passwort-9"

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
