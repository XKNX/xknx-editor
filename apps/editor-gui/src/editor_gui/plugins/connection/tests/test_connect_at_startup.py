"""Connect at Startup (Settings > Connection) and ``--no-connect``: turned off, the start searches
for no interface and connects to none, so the editor can be opened safely next to a live
installation and connected only when the user chooses."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from editor_gui import classic as main
from editor_gui.plugins.connection.plugin import ConnectionPlugin, ConnectionState
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.connection import settings_store
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session


class _Logger:
    def __init__(self) -> None:
        self.infos: list[tuple[str, dict[str, object]]] = []

    def info(self, event: str, **kwargs: object) -> None:
        self.infos.append((event, kwargs))


@pytest.fixture
def plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    # Not the first start, which asks first (test_startup_question.py).
    settings_store.save(settings_store.ConnectionSettings())
    api = MagicMock()
    api.connection.busmonitor_active = False
    plugin = cast(Any, editor_session(api))
    plugin._log = _Logger()
    plugin._state = ConnectionState.DISCONNECTED
    plugin.scans = []
    plugin.scan = lambda auto_connect=False: plugin.scans.append(auto_connect)
    return plugin


def test_the_start_connects_by_default(plugin: Any) -> None:
    plugin.autostart()
    assert plugin.scans == [True]


def test_turned_off_the_start_searches_and_connects_nothing(plugin: Any) -> None:
    plugin._connect_at_startup = False
    plugin.autostart()
    assert plugin.scans == []
    assert plugin._log.infos == [("no connection at startup", {"reason": "setting"})]


def test_no_connect_on_the_command_line_wins_over_the_setting(plugin: Any) -> None:
    plugin.skip_startup_connect = True
    plugin.autostart()
    assert plugin.scans == []
    assert plugin._log.infos == [
        ("no connection at startup", {"reason": "command line"})
    ]


def test_the_setting_is_changed_kept_and_read_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    settings_store.save(settings_store.ConnectionSettings())
    plugin = editor_session(MagicMock())
    setting = {s.key: s for s in ConnectionPlugin(plugin).settings()}[
        "connect_at_startup"
    ]
    assert setting.kind == "bool"
    assert setting.get() is True
    setting.set(False)
    assert setting.get() is False
    assert app_settings.load_settings("connection")["connect_at_startup"] is False
    # A later start reads it back.
    assert settings_store.load().connect_at_startup is False


def test_settings_saved_before_the_setting_existed_connect_at_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    app_settings.save_settings("connection", {"controller_ip": "192.168.0.5"})
    assert settings_store.load().connect_at_startup is True


def test_no_connect_is_read_from_the_command_line() -> None:
    assert main.no_connect(["editor", "--no-connect", "Haus.xknx"])
    assert not main.no_connect(["editor", "Haus.xknx"])
    # The program's own name is not an option.
    assert not main.no_connect(["--no-connect"])


def test_the_start_hands_no_connect_to_the_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_app_global(monkeypatch, "load_settings", lambda _name: {})
    seen: list[bool] = []
    connection = SimpleNamespace(skip_startup_connect=False)
    connection.autostart = lambda: seen.append(connection.skip_startup_connect)
    stub = SimpleNamespace(
        _connection_session=connection,
        no_connect=True,
        startup_file=None,
        _last_project_to_reopen=lambda: None,
    )
    main.KnxGuiApp._start_session(stub)  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage]
    assert seen == [True]
