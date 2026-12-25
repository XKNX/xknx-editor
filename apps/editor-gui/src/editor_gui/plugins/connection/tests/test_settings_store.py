"""Connection settings on disk, without a running editor."""

import json
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from xknx.io.connection import ConnectionType

from editor_gui import settings as app_settings
from editor_gui.plugins.connection import settings_store
from editor_gui.plugins.connection.configured import ConfiguredConnection
from editor_gui.plugins.connection.ip_server import IpServerSettings
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.connection.session import ConnectionSession
from editor_gui.plugins.connection.settings_store import ConnectionSettings
from editor_gui.plugins.connection.usb import UsbTarget
from xknxeditor.download.timeouts import BusTimeouts


def test_all_connection_settings_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    settings = ConnectionSettings(
        controller_ip="192.0.2.1",
        multicast_group="239.1.2.3",
        connection_type=ConnectionType.ROUTING,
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
        block_bus_writes=True,
        protected_group_addresses="1/2/3 7/",
        timeouts=BusTimeouts(4, 5, 10),
    )
    settings_store.save(settings)
    assert settings_store.load() == settings


def test_unknown_settings_use_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    (tmp_path / "connection.json").write_text(
        '{"connection_type":"unknown","old_key":42}', encoding="utf-8"
    )
    assert settings_store.load() == ConnectionSettings()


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
    assert settings_store.load() == replace(saved, controller_ip="192.0.2.2")


def test_offline_session_keeps_changes_in_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    saved = ConnectionSettings(controller_ip="192.0.2.1")
    settings_store.save(saved)
    api = MagicMock()
    api.connection = ConnectionService()
    session = ConnectionSession(api)
    assert session.target_ip != saved.controller_ip

    session.controller.configure("192.0.2.2", "", routing=False)
    assert session.target_ip == "192.0.2.2"
    assert settings_store.load() == saved
