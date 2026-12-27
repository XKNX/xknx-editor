"""The connection's settings in the Settings window: downloads by serial number, kept with the other
connection settings."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from xknx.io.connection import ConnectionType

from editor_gui.plugins.connection.plugin import ConnectionPlugin
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.connection import settings_store
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session
from xknxeditor.download.timeouts import BusTimeouts, bus_timeouts, set_bus_timeouts


def test_the_serial_number_setting_is_changed_and_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    api = MagicMock()
    plugin = ConnectionPlugin(editor_session(api))
    settings = {s.key: s for s in plugin.settings()}
    setting = settings["use_serial_number"]
    assert setting.kind == "bool"
    assert setting.get() is True
    setting.set(False)
    assert api.connection.use_serial_number is False
    stored = app_settings.load_settings("connection")
    assert stored["serial_number_downloads"] is False
    assert setting.get() is False


def test_connection_type_and_gateway_ip_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    api = MagicMock()
    plugin = ConnectionPlugin(editor_session(api))
    settings = {s.key: s for s in plugin.settings()}
    ctype = settings["connection_type"]
    assert ctype.kind == "choice"
    assert ctype.get() == "tunneling"
    assert {key for key, _ in ctype.choices()} == {
        "tunneling",
        "tunneling_tcp",
        "routing",
    }
    ctype.set("tunneling_tcp")
    assert ctype.get() == "tunneling_tcp"
    gateway_ip = settings["gateway_ip"]
    assert gateway_ip.kind == "text"
    gateway_ip.set("192.168.0.5")
    assert gateway_ip.get() == "192.168.0.5"
    assert app_settings.load_settings("connection")["connection_type"] == (
        ConnectionType.TUNNELING_TCP.value
    )


@pytest.fixture
def default_timeouts() -> Iterator[None]:
    yield
    set_bus_timeouts(BusTimeouts())


@pytest.mark.usefixtures("default_timeouts")
def test_the_timeouts_are_changed_kept_and_read_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    api = MagicMock()
    plugin = ConnectionPlugin(editor_session(api))
    settings = {s.key: s for s in plugin.settings()}
    timeouts = [
        settings[f"{name}_timeout"]
        for name in ("confirmation", "acknowledgement", "response")
    ]
    assert [(s.kind, s.bounds, s.get()) for s in timeouts] == [
        ("int", (1, 60), 3),
        ("int", (1, 60), 3),
        ("int", (1, 60), 6),
    ]
    timeouts[0].set(10)
    timeouts[1].set(5)
    # Beyond the bounds (an MCP client) it is the nearest bound.
    timeouts[2].set(600)
    assert bus_timeouts() == BusTimeouts(10, 5, 60)
    stored = app_settings.load_settings("connection")
    assert (
        stored["confirmation_timeout"],
        stored["acknowledgement_timeout"],
        stored["response_timeout"],
    ) == (10, 5, 60)
    # A later start uses them again.
    set_bus_timeouts(BusTimeouts())
    editor_session(MagicMock())
    assert bus_timeouts() == BusTimeouts(10, 5, 60)


def test_missing_or_broken_timeouts_are_the_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    app_settings.save_settings(
        "connection", {"confirmation_timeout": "slow", "acknowledgement_timeout": 0}
    )
    assert settings_store.load().timeouts == BusTimeouts(
        confirmation=3, acknowledgement=1, response=6
    )
