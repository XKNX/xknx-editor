"""A change of the backbone (its multicast address, network latency, security and key) marks the
devices whose download writes something else now, and no other."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from editor_gui.plugins.project.ui.configure import ProgramRequest
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.keyring.service import KeyringIpSecrets
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.download.ip_config import applies, ip_config_controls
from xknxeditor.download.ip_secure import ip_secure_controls
from xknxeditor.download.scope import DownloadScope, PartialDownload
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.proj.models import Installation

_PASSWORD = "Projekt-Passwort-9"
_FULL = PartialDownload(DownloadScope.FULL)
_MEDIUM = ("medium_config",)


def _application(
    number: int, access: tuple[str, ...], *, secure: bool, custom: bool = False
) -> Any:
    app = f"M-00FA_A-0D0{number}-01-0000"
    interfaces = "".join(
        f'<BusInterface Id="{app}_BI-{n}" AddressIndex="{n}" AccessType="{kind}"'
        f' Text="Interface {n}" />'
        for n, kind in enumerate(access)
    )
    xml = f"""<KNX xmlns="http://knx.org/xml/project/23" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{app}" ApplicationNumber="{number}" ApplicationVersion="1"
    ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="IP device"
    LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
    DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0"
    IsSecureEnabled="{str(secure).lower()}" IPConfig="{"Custom" if custom else "Tool"}"
    AdditionalAddressesCount="1">
<Static><Code /><BusInterfaces>{interfaces}</BusInterfaces></Static>
<Dynamic><ChannelIndependentBlock /></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    return parse_application_xml(xml.encode(), "M-00FA")[0]


_ROUTER = ("Routing", "Tunneling")
_PRODUCTS: dict[str, Callable[[], Any]] = {
    "router": lambda: _application(1, _ROUTER, secure=False),
    "secure router": lambda: _application(2, _ROUTER, secure=True),
    # Supports KNX IP Secure, but is commissioned in the clear.
    "plain secure router": lambda: _application(2, _ROUTER, secure=True),
    # As most routers: its product data lists its tunnels only.
    "tunnel router": lambda: _application(6, ("Tunneling",), secure=True),
    "secure interface": lambda: _application(3, ("Internal", "Tunneling"), secure=True),
    # Its application sets its IP settings itself.
    "own settings": lambda: _application(4, _ROUTER, secure=True, custom=True),
    "dimmer": lambda: _application(5, (), secure=False),
}
_SECURE = {"secure router", "tunnel router", "secure interface", "own settings"}
_IP = {name for name in _PRODUCTS if name != "dimmer"}


@dataclass
class _Site:
    project: ProjectService
    nodes: dict[str, int]

    def device(self, name: str) -> Device:
        device = self.project.find_device_by_node_id(self.nodes[name])
        assert device is not None
        return device

    def load_all(self) -> None:
        for node in self.nodes.values():
            self.project.record_download(node, "full")
        assert self.pending() == set()

    def pending(self) -> set[str]:
        pending = self.project.pending_downloads()
        assert set(pending.values()) <= {_MEDIUM}
        return {name for name, node in self.nodes.items() if node in pending}

    def written(self, name: str) -> list[object]:
        """The IP settings and KNX IP Secure settings a complete download writes."""
        device, project = self.device(name), self.project
        controls: list[object] = []
        ip = project.download_ip_config(device, _FULL)
        assert device.app is not None
        if ip is not None and applies(device.app):
            controls += ip_config_controls(device.app, ip)
        secure = project.download_ip_secure(device, _FULL, project.keyring)
        # As the download does: only secured.
        if secure is not None and (
            project.download_tool_key(device) is not None or project.keyring is not None
        ):
            controls += ip_secure_controls(secure)
        return controls

    def change(self, step: Callable[[], object]) -> set[str]:
        """The devices ``step`` leaves to download, all of which were loaded before. They are
        those whose download writes something it did not write before."""
        self.load_all()
        before = {name: self.written(name) for name in self.nodes}
        step()
        pending = self.pending()
        assert pending == {
            name
            for name, controls in before.items()
            if any(control not in controls for control in self.written(name))
        }
        return pending


def _add(project: ProjectService, name: str) -> int:
    secure = name in _SECURE
    node = project.add_device(
        "P-1", f"HP-{name}", name, _PRODUCTS[name](), secure_commissioning=secure
    )
    assert node is not None
    return node


def _ip_products(catalog: CatalogService, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(catalog, "hardware_is_ip_enabled", lambda ref: ref[3:] in _IP)
    monkeypatch.setattr(
        catalog,
        "ip_config",
        lambda ref: "Custom" if ref == "HP-own settings" else "Tool",
    )
    monkeypatch.setattr(
        catalog,
        "program_roles",
        lambda refs: {ref: ("router" in ref, "MV-091A") for ref in refs},
    )


@pytest.fixture
def project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ProjectService]:
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    _ip_products(catalog, monkeypatch)
    service = ProjectService(catalog)
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    service.set_project_password(_PASSWORD)
    yield service
    service.close()


@pytest.fixture
def site(project: ProjectService) -> _Site:
    return _Site(project, {name: _add(project, name) for name in _PRODUCTS})


def test_the_multicast_address(site: _Site) -> None:
    project = site.project
    gets_it = _IP - {"own settings"}
    assert site.change(
        lambda: project.set_ip_routing(multicast_address="239.0.0.7")
    ) == (gets_it)
    # A partial download writes it, and the device is loaded then.
    node = site.nodes["router"]
    parts = project.download_parts(node, DownloadScope.PARTIAL)
    config = project.download_ip_config(site.device("router"), parts)
    assert config is not None and config.routing_multicast_address == "239.0.0.7"
    project.record_download(node, parts.scope.value, medium_config=parts.medium_config)
    assert site.pending() == gets_it - {"router"}
    # The same again changes nothing.
    site.load_all()
    steps = len(project.history())
    project.set_ip_routing(multicast_address="239.0.0.7")
    assert site.pending() == set()
    assert len(project.history()) == steps


def test_undo_and_redo(site: _Site) -> None:
    project = site.project
    site.load_all()
    project.set_device_commissioning(
        site.nodes["router"], medium_config_loaded=False, download=True
    )
    for change, marked in (
        ({"multicast_address": "239.0.0.7"}, _IP - {"own settings"}),
        ({"latency": 400}, _SECURE | {"router"}),
    ):
        project.set_ip_routing(**change)  # type: ignore[arg-type]
        assert site.pending() == marked
        assert project.undo()
        assert site.pending() == {"router"}
        assert project.redo()
        assert site.pending() == marked
        assert project.undo()


def test_the_latency_goes_with_the_ip_secure_settings(site: _Site) -> None:
    project = site.project
    assert site.change(lambda: project.set_ip_routing(latency=400)) == _SECURE
    assert not site.change(lambda: project.set_ip_routing(latency=400))
    parts = project.download_parts(site.nodes["secure router"], DownloadScope.PARTIAL)
    assert not parts.medium_config
    project.set_ip_routing(latency=1000)
    parts = project.download_parts(site.nodes["secure router"], DownloadScope.PARTIAL)
    config = project.download_ip_secure(site.device("secure router"), parts)
    assert config is not None and config.multicast_latency_tolerance_ms == 1000


def test_the_backbone_security(site: _Site) -> None:
    project = site.project
    routes = {"secure router", "tunnel router", "own settings"}
    # The routers gave the backbone its key: secured with Auto as with On.
    for mode in ("On", None, "On"):
        assert not site.change(lambda mode=mode: project.set_backbone_security(mode))
    # Off is written too, or the device would go on requiring secured routing.
    assert site.change(lambda: project.set_backbone_security("Off")) == routes
    assert not site.change(lambda: project.set_backbone_security("Off"))
    assert site.change(lambda: project.set_backbone_security(None)) == routes
    config = project.download_ip_secure(
        site.device("secure router"),
        project.download_parts(site.nodes["secure router"], DownloadScope.PARTIAL),
    )
    assert config is not None and config.backbone_key is not None


def _forget_key(project: ProjectService) -> None:
    """As in a project of an earlier version, which made no backbone key for most routers."""
    assert project._pid is not None
    session = project._svc._state(project._pid).session
    installation = session.query(Installation).one()
    attributes = dict(installation.extra_attributes or {})
    del attributes["IPRoutingBackboneKey"]
    installation.extra_attributes = attributes
    session.commit()
    project._bump(structural=False)


def test_a_new_backbone_key(project: ProjectService) -> None:
    """Made once the backbone security is Auto again, or for a router that is commissioned
    securely, it goes to those that are already."""
    project.set_backbone_security("Off")
    site = _Site(project, {"secure router": _add(project, "secure router")})
    site.nodes["secure interface"] = _add(project, "secure interface")
    assert site.change(lambda: project.set_backbone_security(None)) == {"secure router"}
    _forget_key(project)
    site.load_all()
    added = _add(project, "own settings")
    pending = project.pending_downloads()
    assert pending.pop(added)
    assert pending == {site.nodes["secure router"]: _MEDIUM}


@pytest.mark.parametrize("change", ["latency", "backbone"])
def test_keys_and_passwords_of_the_loaded_keyring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """A download takes them from the editor's keyring for a device the project has none for."""
    from editor_gui.classic import KnxGuiApp

    with patch("xknxeditor.app.runtime.load_master", side_effect=OSError):
        app: Any = KnxGuiApp(tmp_path / "c.xknxcatalog")
    _ip_products(app._catalog_service, monkeypatch)
    project: ProjectService = app._project_service
    project.new(tmp_path / "p.xknx")
    try:
        project.set_project_password(_PASSWORD)
        site = _Site(project, {name: _add(project, name) for name in _PRODUCTS})
        address = site.device("plain secure router").individual_address
        keyring = app._keyring_plugin.service
        monkeypatch.setattr(
            keyring,
            "device_security",
            lambda device: object() if device == address else None,
        )
        monkeypatch.setattr(
            keyring,
            "ip_secrets",
            lambda device: (
                KeyringIpSecrets("code", "management", [])
                if device == address
                else None
            ),
        )
        named = _SECURE | {"plain secure router"}
        if change == "latency":
            site.load_all()
            project.set_ip_routing(latency=400)
            assert site.pending() == named
        else:
            project.set_backbone_security("Off")
            site.load_all()
            project.set_backbone_security(None)
            assert site.pending() == named - {"secure interface"}
    finally:
        project.close()


def test_program_device_makes_the_missing_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from editor_gui.classic import KnxGuiApp

    with patch("xknxeditor.app.runtime.load_master", side_effect=OSError):
        app: Any = KnxGuiApp(tmp_path / "c.xknxcatalog")
    _ip_products(app._catalog_service, monkeypatch)
    project: ProjectService = app._project_service
    project.new(tmp_path / "p.xknx")
    try:
        project.set_project_password(_PASSWORD)
        site = _Site(project, {"tunnel router": _add(project, "tunnel router")})
        _forget_key(project)
        site.load_all()
        queued: list[Any] = []
        plugin = app._project_plugin
        monkeypatch.setattr(plugin.operations.program_queue, "enqueue", queued.append)
        plugin._program_device(
            site.device("tunnel router"), ProgramRequest(DownloadScope.PARTIAL)
        )
        assert project.secure_backbone() is not None
        assert [item.medium_config for item in queued] == [True]
    finally:
        project.close()


def test_a_device_on_no_line_is_not_marked(project: ProjectService) -> None:
    node = project.add_device(
        "P-1", "HP-secure router", "Old", _PRODUCTS["secure router"](), unassigned=True
    )
    assert node is not None
    site = _Site(project, {"router": _add(project, "router"), "old": node})
    site.load_all()
    project.set_ip_routing(multicast_address="239.0.0.7", latency=400)
    assert site.pending() == {"router"}


def test_without_a_project(tmp_path: Path) -> None:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    assert service.multicast_address_devices() == []
    assert service.latency_devices() == service.backbone_key_devices() == []


def test_a_device_switched_to_plain_communication_is_not_marked(site: _Site) -> None:
    """It still holds its Tool Key, but the download takes it away and writes no settings."""
    project = site.project
    device = site.device("secure router")
    project.set_tool_key_loaded(device, bytes(range(16)))
    assert project.set_secure_commissioning(device, False)
    keys = project.device_keys(device)
    assert keys is not None and keys.tool_key is None and keys.loaded_tool_key
    site.load_all()
    project.set_ip_routing(latency=400)
    assert site.pending() == _SECURE - {"secure router"}
