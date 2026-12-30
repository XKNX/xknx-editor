"""Connection settings on disk, without a running editor."""

import json
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from xknx.io.connection import ConnectionType

from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.connection import settings_store
from xknxeditor.app.plugins.connection.configured import ConfiguredConnection
from xknxeditor.app.plugins.connection.discovery import OLD_PLACEHOLDER_IP
from xknxeditor.app.plugins.connection.ip_server import IpServerSettings
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.session import ConnectionSession
from xknxeditor.app.plugins.connection.settings_store import ConnectionSettings
from xknxeditor.app.plugins.connection.usb import UsbTarget
from xknxeditor.download.timeouts import BusTimeouts


def test_all_connection_settings_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    settings = ConnectionSettings(
        controller_ip="192.0.2.1",
        multicast_group="239.1.2.3",
        connection_type=ConnectionType.ROUTING,
        last_interface="192.0.2.2:3700",
        preferred_gateway_ip="192.0.2.2",
        usb_target=UsbTarget(1, 2, "1234", "Interface"),
        usb_addresses={"0681:0014:": "1.1.250"},
        usb_local_device=True,
        ip_settings=IpServerSettings(enabled=True, port=3672, listen="localhost"),
        use_serial_number=False,
        connect_at_startup=False,
        use_project_bus=True,
        configured=(
            ConfiguredConnection("Home; Office", "gateway", 3700, "Udp", True),
        ),
        secured_interfaces={"192.0.2.2:3700": True, "routing 224.0.23.12": False},
        block_bus_writes=True,
        protected_group_addresses="1/2/3 7/",
        timeouts=BusTimeouts(4, 5, 10),
    )
    settings_store.save(settings)
    assert settings_store.load() == settings


def test_only_readable_secured_interfaces_are_restored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    file = tmp_path / "connection.json"
    file.write_text(
        '{"secured_interfaces": {"192.0.2.1:3671": true, "192.0.2.2:3671": "no"}}',
        encoding="utf-8",
    )
    assert settings_store.load().secured_interfaces == {"192.0.2.1:3671": True}
    file.write_text('{"secured_interfaces": []}', encoding="utf-8")
    assert settings_store.load().secured_interfaces == {}


def test_unknown_settings_use_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    (tmp_path / "connection.json").write_text(
        '{"connection_type":"unknown","old_key":42}', encoding="utf-8"
    )
    assert settings_store.load() == ConnectionSettings()


_OLD = "192.0.2.1"
_OTHER = "192.0.2.2"


@pytest.mark.parametrize(
    ("controller_ip", "clicked", "connection_type", "last"),
    [
        (_OLD, _OLD, "TUNNELING_TCP", _OLD),
        (f"{_OLD}:3700", _OLD, "TUNNELING", f"{_OLD}:3700"),
        # Typed or configured after another one was clicked, or without any.
        (f"{_OTHER}:3700", _OLD, "TUNNELING", f"{_OTHER}:3700"),
        (_OTHER, None, "TUNNELING", _OTHER),
        # Routing leaves the address as it was.
        (_OTHER, _OLD, "ROUTING", _OLD),
        # Nobody entered the address earlier versions filled in.
        (OLD_PLACEHOLDER_IP, None, "TUNNELING", None),
        (OLD_PLACEHOLDER_IP, _OLD, "TUNNELING", _OLD),
        (OLD_PLACEHOLDER_IP, OLD_PLACEHOLDER_IP, "TUNNELING", OLD_PLACEHOLDER_IP),
        ("", None, "TUNNELING", None),
    ],
)
def test_the_interface_used_last_is_read_from_older_settings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    controller_ip: str,
    clicked: str | None,
    connection_type: str,
    last: str | None,
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    stored = {
        "controller_ip": controller_ip,
        "preferred_gateway_ip": clicked,
        "connection_type": ConnectionType[connection_type].value,
    }
    (tmp_path / "connection.json").write_text(json.dumps(stored), encoding="utf-8")
    settings = settings_store.load()
    assert settings.last_interface == last
    # The one clicked last is still known, for when the one used last does not answer.
    assert settings.preferred_gateway_ip == clicked


def test_the_interface_used_last_is_kept_with_its_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    # The address was only edited, not used.
    settings = ConnectionSettings(
        controller_ip="192.0.2",
        last_interface=f"{_OTHER}:3700",
        preferred_gateway_ip=_OLD,
    )
    settings_store.save(settings)
    assert settings_store.load() == settings
    # An older version finds the one clicked last, as it wrote it.
    assert app_settings.load_settings("connection")["preferred_gateway_ip"] == _OLD


@pytest.mark.parametrize("text", ["{", "[]", ""])
def test_a_damaged_file_blocks_bus_writes_until_the_user_decides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    (tmp_path / "connection.json").write_text(text, encoding="utf-8")
    careful = ConnectionSettings(connect_at_startup=None, block_bus_writes=True)
    # Also at the next start, when nothing was saved meanwhile.
    for _ in range(2):
        assert settings_store.load() == careful
    settings_store.save(replace(careful, connect_at_startup=True))
    assert settings_store.load().block_bus_writes is True
    settings_store.save(ConnectionSettings())
    assert settings_store.load() == ConnectionSettings()


@pytest.mark.parametrize(
    ("stored", "blocked", "protected"),
    [
        ({}, False, ""),
        ({"block_bus_writes": False, "protected_group_addresses": "7/"}, False, "7/"),
        ({"block_bus_writes": None, "protected_group_addresses": "7/"}, True, "7/"),
        ({"block_bus_writes": 0}, True, ""),
        ({"block_bus_writes": False, "protected_group_addresses": ["7/"]}, True, ""),
    ],
)
def test_a_protection_that_cannot_be_read_is_never_off(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stored: dict[str, Any],
    blocked: bool,
    protected: str,
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(app_settings, "_problems", [])
    (tmp_path / "connection.json").write_text(json.dumps(stored), encoding="utf-8")
    settings = settings_store.load()
    assert settings.block_bus_writes is blocked
    assert settings.protected_group_addresses == protected
    assert [p.kind for p in app_settings.take_problems()] == (
        ["protection"] if blocked else []
    )


@pytest.mark.parametrize("first_start", [False, True])
def test_a_change_keeps_what_another_editor_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first_start: bool
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    if not first_start:
        settings_store.save(ConnectionSettings())
    mine = settings_store.load()
    path = tmp_path / "connection.json"
    other: dict[str, Any] = {} if first_start else json.loads(path.read_bytes())
    other |= {"block_bus_writes": True, "protected_group_addresses": "1/2/3", "new": 1}
    path.write_text(json.dumps(other), encoding="utf-8")
    settings_store.save(replace(mine, timeouts=BusTimeouts(9, 9, 9)))
    stored = settings_store.load()
    assert stored.block_bus_writes is True
    assert stored.protected_group_addresses == "1/2/3"
    assert stored.timeouts == BusTimeouts(9, 9, 9)
    assert json.loads(path.read_bytes())["new"] == 1


def test_session_loads_and_saves_without_a_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    saved = ConnectionSettings(controller_ip="192.0.2.1", block_bus_writes=True)
    settings_store.save(saved)
    api = MagicMock()
    api.connection = ConnectionService()
    session = ConnectionSession(api, persist_settings=True)
    assert session.target_ip == saved.controller_ip
    assert api.connection.block_bus_writes

    session.controller.configure("192.0.2.2", "", routing=False)
    assert settings_store.load() == replace(
        saved, controller_ip="192.0.2.2", last_interface="192.0.2.2"
    )


def test_offline_session_keeps_changes_in_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    saved = ConnectionSettings(controller_ip="192.0.2.1", last_interface="192.0.2.1")
    settings_store.save(saved)
    api = MagicMock()
    api.connection = ConnectionService()
    session = ConnectionSession(api)
    assert session.target_ip != saved.controller_ip

    session.controller.configure("192.0.2.2", "", routing=False)
    assert session.target_ip == "192.0.2.2"
    assert settings_store.load() == saved


def test_configured_connections_survive_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    api = MagicMock()
    api.connection = ConnectionService()
    session = ConnectionSession(api, persist_settings=True)
    connections = [
        ConfiguredConnection("Office", "192.0.2.10", 3700, "Udp", True),
        ConfiguredConnection("Home", "gateway", protocol="Tcp"),
    ]
    session.controller.set_configured_connections(connections)

    restarted = ConnectionSession(api, persist_settings=True)
    assert restarted.controller.configured_connections == connections


def test_two_editors_keep_each_others_secured_interfaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    settings_store.save(ConnectionSettings(secured_interfaces={"a": True, "b": True}))
    known: dict[str, Any] = {}

    def editor(name: str) -> None:
        """What the editor ``name`` knows of the file is its own."""
        monkeypatch.setattr(app_settings, "_known", known.setdefault(name, {}))

    editor("one")
    one = settings_store.load()
    editor("two")
    two = settings_store.load()
    settings_store.save(replace(two, secured_interfaces={"a": False, "b": True}))
    editor("one")
    # Without "b", which its own download changed, and with a new one.
    settings_store.save(replace(one, secured_interfaces={"a": True, "c": True}))
    assert settings_store.load().secured_interfaces == {"a": False, "c": True}
    editor("two")
    settings_store.save(
        replace(two, secured_interfaces={"a": False, "b": True, "d": True})
    )
    assert settings_store.load().secured_interfaces == {
        "a": False,
        "c": True,
        "d": True,
    }
