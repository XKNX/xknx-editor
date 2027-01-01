"""What a download writes to a KNXnet/IP router for the security of its routing. Most routers only
have their tunnels in their product data: the hardware and the mask version tell that they route."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._couplers import add, open_project, segment_of
from xknxeditor.download.ip_secure import (
    PID_BACKBONE_KEY,
    PID_SECURED_SERVICE_FAMILIES,
    SERVICE_FAMILY_ROUTING,
    ip_secure_controls,
)
from xknxeditor.download.scope import DownloadScope
from xknxeditor.proj.models import Device as StoredDevice

_MEDIUM = ("medium_config",)
_LOADED_KEY = "LoadedIPRoutingBackboneKey"
_ROUTERS = ["secure ip router", "secure tunnel router"]


@pytest.fixture
def project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ProjectService]:
    monkeypatch.setattr(
        "xknxeditor.app.settings.config_dir", lambda: tmp_path / "settings"
    )
    proj = open_project(tmp_path)
    proj.set_project_password("secret")
    yield proj
    proj.close()


def _add(project: ProjectService, product: str, address: int = 0) -> Device:
    """The product in line 1.1, commissioned securely."""
    node = add(project, product, segment_of(project, 1, 1), address=address)
    device = project.find_device_by_node_id(node)
    assert device is not None
    if not project.secure_commissioning(device):
        assert project.set_secure_commissioning(device, True)
    return device


def _written(project: ProjectService, device: Device) -> tuple[bytes | None, list[int]]:
    """The backbone key a download writes, and whether it makes the routing require security
    (``[1]``/``[0]``, empty when it leaves that alone)."""
    config = project.ip_secure_config(device)
    assert config is not None
    controls = ip_secure_controls(config)
    keys = [
        getattr(c, "inline_data", None)
        for c in controls
        if getattr(c, "prop_id", None) == PID_BACKBONE_KEY
    ]
    families = [
        bytes(getattr(c, "inline_data", b""))
        for c in controls
        if getattr(c, "prop_id", None) == PID_SECURED_SERVICE_FAMILIES
    ]
    assert len(keys) <= 1
    return (
        keys[0] if keys else None,
        [data[3] for data in families if data[2] == SERVICE_FAMILY_ROUTING],
    )


def _download(project: ProjectService, device: Device) -> None:
    """Record a secured partial download of what is pending."""
    parts = project.download_parts(device.node_id, DownloadScope.PARTIAL)
    config = project.download_ip_secure(device, parts)
    project.record_download(
        device.node_id, parts.scope.value, medium_config=parts.medium_config
    )
    assert config is not None
    project.record_ip_secure_download(device, config)


def _holds_key(project: ProjectService, device: Device) -> bool:
    assert project._pid is not None
    row = project._svc._state(project._pid).session.get(StoredDevice, device.node_id)
    assert row is not None
    return _LOADED_KEY in (row.extra_subtrees or {}).get("Security", "")


@pytest.mark.parametrize("product", _ROUTERS)
def test_commissioning_a_router_makes_the_backbone_key(
    project: ProjectService, product: str
) -> None:
    assert project.secure_backbone() is None
    router = _add(project, product)
    backbone = project.secure_backbone()
    assert backbone is not None
    for mode in (None, "On"):
        project.set_backbone_security(mode)
        assert _written(project, router) == (backbone[0], [1])


@pytest.mark.parametrize("product", _ROUTERS)
def test_switched_off_the_router_is_told_and_its_key_forgotten(
    project: ProjectService, product: str
) -> None:
    router = _add(project, product)
    project.record_download(router.node_id, "full")
    config = project.ip_secure_config(router)
    assert config is not None
    project.record_ip_secure_download(router, config)
    assert _holds_key(project, router)
    # Auto and On are the same with a key.
    for mode in ("On", None):
        project.set_backbone_security(mode)
        assert project.pending_downloads() == {}
    project.set_backbone_security("Off")
    assert project.pending_downloads() == {router.node_id: _MEDIUM}
    assert _written(project, router) == (None, [0])
    # Until the download it still holds the key.
    assert _holds_key(project, router)
    _download(project, router)
    assert project.pending_downloads() == {} and not _holds_key(project, router)
    project.set_backbone_security("On")
    assert project.pending_downloads() == {router.node_id: _MEDIUM}
    _download(project, router)
    assert project.pending_downloads() == {} and _holds_key(project, router)


def test_switched_off_a_router_without_passwords_is_told_too(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.proj.core.service import IpSecrets

    router = _add(project, "secure tunnel router")
    monkeypatch.setattr(project._svc, "ip_secrets", lambda *_args: IpSecrets())
    project.set_backbone_security("Off")
    assert _written(project, router) == (None, [0])


@pytest.mark.parametrize("product", _ROUTERS)
def test_only_without_a_key_the_routing_is_left_alone(
    project: ProjectService, product: str
) -> None:
    project.set_backbone_security("Off")
    router = _add(project, product)
    project.set_backbone_security(None)
    assert project.secure_backbone() is None
    assert _written(project, router) == (None, [])


def test_an_interface_does_not_route(project: ProjectService) -> None:
    """It has the mask version of a router, but is no coupler."""
    interface = _add(project, "secure ip interface", 10)
    assert project.secure_backbone() is None
    project.record_download(interface.node_id, "full")
    for mode in ("On", "Off", None):
        project.set_backbone_security(mode)
        assert _written(project, interface) == (None, [])
        assert project.pending_downloads() == {}


def test_a_router_without_knx_secure_gets_nothing(project: ProjectService) -> None:
    node = add(project, "ip router", segment_of(project, 1, 1), address=0)
    project.record_download(node, "full")
    device = project.find_device_by_node_id(node)
    assert device is not None
    for mode in ("On", "Off"):
        project.set_backbone_security(mode)
        assert project.ip_secure_config(device) is None
        assert project.pending_downloads() == {}
