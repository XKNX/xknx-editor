"""The IP settings of an IP device in the GUI service: only for IP devices, changed with their
history texts, rejected addresses, and the routing multicast address on an IP medium."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.messages import S
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.prod import Application
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.registry import ApplicationFacts


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        cand = parent / "packages/prod/tests/fixtures/calculations_application.xml"
        if cand.exists():
            return cand
    raise FileNotFoundError("calculations_application.xml not found")


@pytest.fixture
def app() -> Application:
    return parse_application_xml(_fixture().read_bytes(), "M-00FA")[0]


@pytest.fixture
def proj(tmp_path: Path) -> ProjectService:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    return service


def _ip_device(
    proj: ProjectService,
    app: Application,
    monkeypatch: pytest.MonkeyPatch,
    ip_config: str = "Tool",
) -> int:
    monkeypatch.setattr(proj._catalog, "hardware_is_ip_enabled", lambda _ref: True)
    monkeypatch.setattr(proj._catalog, "ip_config", lambda _ref: ip_config)
    node_id = proj.add_device("P-1", "HP-1", "Router", app)
    assert node_id is not None
    return node_id


def test_only_ip_devices_have_ip_settings(
    proj: ProjectService, app: Application
) -> None:
    node_id = proj.add_device("P-1", "HP-1", "Dimmer", app)
    assert node_id is not None
    assert proj.ip_settings(node_id) is None
    entries = len(proj.history())
    assert proj.set_ip_settings(node_id, assign="Fixed") is None
    assert len(proj.history()) == entries


def test_changes_with_their_history_texts(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = _ip_device(proj, app, monkeypatch)
    settings = proj.ip_settings(node_id)
    assert settings is not None
    assert (settings.tool_managed, settings.assign, settings.ip_address) == (
        True,
        "Auto",
        None,
    )
    assert settings.multicast_address is None
    assert proj.set_ip_settings(node_id, assign="Fixed") is None
    # The newest entry comes first.
    assert proj.history()[0].display_text == S.HISTORY_IP_CONFIG_CHANGED.format(
        "Router"
    )
    assert proj.set_ip_settings(node_id, ip_address="10.1") is None
    assert proj.history()[0].display_text == S.HISTORY_IP_ADDRESS_CHANGED.format(
        "Router", "10.0.0.1"
    )
    settings = proj.ip_settings(node_id)
    assert settings is not None
    assert (settings.assign, settings.ip_address) == ("Fixed", "10.0.0.1")


def test_an_unreadable_address_is_rejected(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = _ip_device(proj, app, monkeypatch, "Custom")
    entries = len(proj.history())
    assert proj.set_ip_settings(node_id, ip_address="300.1.1.1") == (
        S.CONFIGURE_IP_INVALID
    )
    assert len(proj.history()) == entries
    settings = proj.ip_settings(node_id)
    assert settings is not None
    assert settings.tool_managed is False


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            {"ip_address": "224.0.23.12"},
            S.IP_MULTICAST.format(address="224.0.23.12"),
        ),
        ({"ip_address": "127.0.0.1"}, S.IP_LOOPBACK.format(address="127.0.0.1")),
        (
            {"ip_address": "255.255.255.255"},
            S.IP_BROADCAST.format(address="255.255.255.255"),
        ),
        ({"ip_address": "1"}, S.IP_UNSPECIFIED.format(address="0.0.0.1")),
        ({"subnet_mask": "1.2.3.4"}, S.IP_INVALID_MASK.format(mask="1.2.3.4")),
        (
            {"default_gateway": "224.0.0.1"},
            S.IP_MULTICAST.format(address="224.0.0.1"),
        ),
    ],
)
def test_a_value_that_is_never_right_is_refused_with_its_reason(
    proj: ProjectService,
    app: Application,
    monkeypatch: pytest.MonkeyPatch,
    change: dict[str, str],
    message: str,
) -> None:
    node_id = _ip_device(proj, app, monkeypatch)
    assert proj.set_ip_settings(node_id, assign="Fixed") is None
    entries, settings = len(proj.history()), proj.ip_settings(node_id)
    assert proj.set_ip_settings(node_id, **change) == message
    assert len(proj.history()) == entries
    assert proj.ip_settings(node_id) == settings


def test_fixed_addresses_the_editor_writes(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = _ip_device(proj, app, monkeypatch)
    proj.set_ip_settings(node_id, ip_address="10.0.0.7")
    assert proj.fixed_ip_configs() == {}
    proj.set_ip_settings(node_id, assign="Fixed", subnet_mask="255.0.0.0")
    assert proj.fixed_ip_configs() == {
        node_id: {
            "Assign": "Fixed",
            "IPAddress": "10.0.0.7",
            "SubnetMask": "255.0.0.0",
        }
    }
    # The application sets its address itself, the catalog does not know who does, or the
    # hardware is no IP device (any more): nothing of this is written.
    for ip_config, enabled in (("Custom", True), (None, True), ("Tool", False)):
        monkeypatch.setattr(proj._catalog, "ip_config", lambda _ref, v=ip_config: v)
        monkeypatch.setattr(
            proj._catalog, "hardware_is_ip_enabled", lambda _ref, v=enabled: v
        )
        proj._bump(structural=False)
        assert proj.fixed_ip_configs() == {}


def test_a_device_on_no_line_is_not_written(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = _ip_device(proj, app, monkeypatch)
    parked = proj.add_device("P-1", "HP-1", "Old router", app, unassigned=True)
    assert parked is not None
    for node in (node_id, parked):
        proj.set_ip_settings(node, assign="Fixed", ip_address="10.0.0.7")
    assert list(proj.fixed_ip_configs()) == [node_id]


def test_the_multicast_address_on_an_ip_medium_or_a_coupler(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = _ip_device(proj, app, monkeypatch)
    monkeypatch.setattr(proj, "segment_medium", lambda _segment: ("MT-5", True))
    proj._bump(structural=False)
    settings = proj.ip_settings(node_id)
    assert settings is not None
    assert settings.multicast_address == "224.0.23.12"
    monkeypatch.setattr(proj, "segment_medium", lambda _segment: ("MT-0", True))
    app.program.mask_version = "MV-091A"
    # Header facts are taken when the application is built; take them again.
    app._facts = ApplicationFacts.from_program(app.program)
    proj._bump(structural=False)
    settings = proj.ip_settings(node_id)
    assert settings is not None
    assert settings.multicast_address == "224.0.23.12"


def test_a_download_finds_an_automatic_address_once(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = _ip_device(proj, app, monkeypatch)
    # Without a serial number there is nothing to search for.
    assert proj.serial_to_find_ip(node_id) is None
    # Nor with one that cannot tell the device apart: it is not recorded.
    proj.record_download(node_id, "full", bytes.fromhex("00fa00000000"))
    assert proj.serial_to_find_ip(node_id) is None
    serial = bytes.fromhex("00fa12345678")
    proj.record_download(node_id, "full", serial)
    assert proj.serial_to_find_ip(node_id) == serial
    proj.record_found_ip(node_id, "192.168.16.103")
    settings = proj.ip_settings(node_id)
    assert settings is not None
    assert (settings.assign, settings.ip_address) == ("Auto", "192.168.16.103")
    # Kept with the download's record, not as an edit.
    assert proj.history()[0].display_text == S.HISTORY_EV_SET_COMMISSIONING
    # A known address is kept.
    assert proj.serial_to_find_ip(node_id) is None
    proj.record_found_ip(node_id, "192.168.16.104")
    settings = proj.ip_settings(node_id)
    assert settings is not None
    assert settings.ip_address == "192.168.16.103"


def test_a_static_address_is_not_searched_for(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = _ip_device(proj, app, monkeypatch)
    proj.record_download(node_id, "full", bytes.fromhex("00fa12345678"))
    proj.set_ip_settings(node_id, assign="Fixed")
    assert proj.serial_to_find_ip(node_id) is None
    proj.record_found_ip(node_id, "192.168.16.103")
    settings = proj.ip_settings(node_id)
    assert settings is not None
    assert settings.ip_address is None


def _replace(proj: ProjectService, target: int, template: int) -> list[str]:
    log = SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None)
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    plugin._api = SimpleNamespace(project=proj, log=log)  # type: ignore[assignment]
    _, errors = plugin.tools_replace_device(target, template)
    return errors


def test_a_replacement_takes_over_the_fixed_address(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _ip_device(proj, app, monkeypatch)
    template = _ip_device(proj, app, monkeypatch)
    wanted = ("Fixed", "10.0.0.1", "255.255.255.0", "10.0.0.254")
    proj.set_ip_settings(
        target,
        assign=wanted[0],
        ip_address=wanted[1],
        subnet_mask=wanted[2],
        default_gateway=wanted[3],
    )

    assert _replace(proj, target, template) == []

    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    settings = proj.ip_settings(new)
    assert settings is not None
    assert (
        settings.assign,
        settings.ip_address,
        settings.subnet_mask,
        settings.default_gateway,
    ) == wanted


def test_a_replacement_that_is_no_ip_device_names_the_ip_settings(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _ip_device(proj, app, monkeypatch)
    template = proj.add_device("P-2", "HP-2", "Dimmer", app)
    assert template is not None
    monkeypatch.setattr(
        proj._catalog, "hardware_is_ip_enabled", lambda ref: ref == "HP-1"
    )
    proj.set_ip_settings(target, assign="Fixed", ip_address="10.0.0.1")
    assert _replace(proj, target, template) == [S.CONFIGURE_IP_CONFIG]


def test_a_fixed_address_the_new_application_sets_itself_is_named(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _ip_device(proj, app, monkeypatch)
    template = proj.add_device("P-2", "HP-2", "Router", app)
    assert template is not None
    monkeypatch.setattr(
        proj._catalog, "ip_config", lambda ref: "Custom" if ref == "HP-2" else "Tool"
    )
    proj.set_ip_settings(target, assign="Fixed", ip_address="10.0.0.1")
    assert _replace(proj, target, template) == [S.CONFIGURE_IP_CONFIG]
    (new,) = (d.node_id for d in proj.devices if d.node_id != template)
    settings = proj.ip_settings(new)
    assert settings is not None and settings.ip_address is None


def test_unknown_ip_addresses_are_nothing_to_take_over(
    proj: ProjectService, app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _ip_device(proj, app, monkeypatch)
    template = _ip_device(proj, app, monkeypatch)
    assert proj._pid is not None
    row = next(r for r in proj._svc.devices(proj._pid) if r.id == target)
    row.ip_config = {
        "Assign": "Auto",
        "IPAddress": "0.0.0.0",
        "SubnetMask": "255.255.255.255",
        "DefaultGateway": "0.0.0.0",
    }
    proj._svc._state(proj._pid).session.commit()
    assert _replace(proj, target, template) == []
