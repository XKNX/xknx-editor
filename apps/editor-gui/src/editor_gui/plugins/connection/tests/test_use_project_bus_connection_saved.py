"""Use the Project's Bus Connection (Settings > Connection) survives a restart: the plugin made at
start reads it back from the saved settings instead of resetting it afterwards."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from editor_gui.plugins.connection.plugin import ConnectionPlugin
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session


def _started(api: Any) -> Any:
    return ConnectionPlugin(editor_session(api))


@pytest.mark.parametrize("saved", [True, False])
def test_a_started_plugin_keeps_the_saved_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, saved: bool
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    app_settings.save_settings("connection", {"use_project_bus_connection": saved})
    plugin = _started(MagicMock())
    setting = {s.key: s for s in plugin.settings()}["use_project_bus_connection"]
    assert setting.get() is saved


def test_without_a_saved_value_it_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    plugin = _started(MagicMock())
    assert {s.key: s for s in plugin.settings()}[
        "use_project_bus_connection"
    ].get() is False


def test_a_started_plugin_keeps_the_configured_connections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    stored = "Type=IpTunneling;HostAddress=100.64.0.1;ProtocolType=Tcp;Name=Site"
    app_settings.save_settings("connection", {"configured_connections": [stored]})
    plugin = _started(MagicMock())
    assert [c.to_parameter() for c in plugin.session.configured_connections] == [stored]
    settings = {s.key: s for s in plugin.settings()}
    assert settings["configured_connections"].get() == [stored]
    # Saving any setting keeps them in the file.
    settings["use_project_bus_connection"].set(True)
    assert app_settings.load_settings("connection")["configured_connections"] == [
        stored
    ]
