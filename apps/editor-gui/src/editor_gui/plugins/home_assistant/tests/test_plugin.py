"""The Home Assistant page of the Settings window, and when the plugin shows at all."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from editor_gui import host
from editor_gui.classic import KnxGuiApp
from editor_gui.host import HostOptions, host_options
from editor_gui.plugins.home_assistant.plugin import HomeAssistantPlugin
from xknxeditor.app import settings
from xknxeditor.app.plugins.project.service import (
    BusInterfaceInfo,
    SuggestedGroupAddresses,
)
from xknxeditor.home_assistant import service as service_module


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    """The settings files, kept here instead of the config folder."""
    files: dict[str, dict[str, Any]] = {}
    monkeypatch.setattr(
        service_module, "load_settings", lambda name: files.get(name, {})
    )
    monkeypatch.setattr(
        service_module,
        "save_settings",
        lambda name, data: files.__setitem__(name, data),
    )
    return files


@pytest.fixture(autouse=True)
def standalone() -> Iterator[None]:
    host.set_current(HostOptions())
    yield
    host.set_current(HostOptions())


def _plugin() -> HomeAssistantPlugin:
    api: Any = SimpleNamespace(
        log=None,
        project=SimpleNamespace(subscribe=lambda *_args: None, wake_ui=lambda: None),
    )
    return HomeAssistantPlugin(
        api, service_module.HomeAssistantService(api.project, lambda: None)
    )


def test_automatic_updates_are_a_setting(stored: dict[str, dict[str, Any]]) -> None:
    plugin = _plugin()
    (setting,) = plugin.settings_page().settings
    assert setting.key == "home_assistant_auto_update"
    assert setting.kind == "bool"
    assert setting.get is not None and setting.set is not None
    assert setting.get() is True
    setting.set(False)
    assert plugin.service.auto_update is False
    assert stored["home_assistant"] == {"auto_update": False}
    # Kept for the next start.
    assert _plugin().service.auto_update is False


@pytest.mark.parametrize("inside", [False, True])
async def test_home_assistant_in_the_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, inside: bool
) -> None:
    from imgui_bundle import imgui

    from editor_gui.plugins.home_assistant.strings import S
    from xknxeditor.home_assistant.service import LinkState

    host.set_current(
        host_options(["editor", "--home-assistant"] if inside else ["editor"])
    )
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    with patch("xknxeditor.app.runtime.load_master", side_effect=OSError):
        app: Any = KnxGuiApp(tmp_path / "catalog.xknxcatalog")

    from editor_mcp.server import build_server

    ctx = app._mcp._context()
    assert ctx.integrations == app._runtime.integrations
    server = build_server(ctx)
    names = {tool.name for tool in await server.list_tools(run_middleware=False)}
    assert "home_assistant_project_model" in names
    assert ("home_assistant_status" in names) == inside
    # The Gira X1 is offered everywhere.
    ours = [p for p in app._integrations if isinstance(p, HomeAssistantPlugin)]
    assert len(ours) == int(inside)
    assert [label for label, _ in app._menus()].count(S.MENU) == int(inside)
    pages = app._settings_pages()
    assert [page.key for page in pages].count("home_assistant") == int(inside)
    suggested = SuggestedGroupAddresses({})
    if inside:
        (plugin,) = ours
        assert plugin.service in app._runtime.integrations
        monkeypatch.setattr(
            plugin.service, "addresses_for_tunnel", lambda _i: suggested
        )
        assert pages[-1].key == "home_assistant"
        assert [setting.key for setting in pages[-1].settings] == [
            "home_assistant_auto_update"
        ]

    tunnel = BusInterfaceInfo("BI-1", "Tunneling", 1, None, "", [])
    assert app._project_plugin.suggest_tunnel_group_addresses(tunnel) is (
        suggested if inside else None
    )

    monkeypatch.setattr(
        service_module.HomeAssistantService,
        "state",
        property(lambda _: LinkState.BUILDING),
    )
    app._connection_plugin.render_status_indicator = lambda: None
    parts: list[str] = []
    app._status_part = lambda text, *_args, **_kw: parts.append(text)
    context = imgui.create_context()
    try:
        app.gui_status_bar()
    finally:
        imgui.destroy_context(context)
    assert parts.count(S.STATUS_BUILDING) == int(inside)


def test_the_status_bar_shows_the_model_build(
    stored: dict[str, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from imgui_bundle import imgui

    from editor_gui.plugins.home_assistant.strings import S
    from xknxeditor.home_assistant.service import LinkState

    host.set_current(HostOptions(home_assistant=True))
    plugin = _plugin()
    monkeypatch.setattr(
        service_module.HomeAssistantService,
        "state",
        property(lambda _: LinkState.BUILDING),
    )
    parts: list[tuple[str, str]] = []
    context = imgui.create_context()
    try:
        plugin.render_status(
            lambda text, _color, *, tooltip: parts.append((text, tooltip))
        )
    finally:
        imgui.destroy_context(context)
    assert parts == [(S.STATUS_BUILDING, S.STATUS_BUILDING)]


def test_the_status_bar_tells_when_home_assistants_xknxproject_is_unsupported(
    stored: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from imgui_bundle import imgui

    from editor_gui.plugins.home_assistant.strings import S
    from xknxeditor.home_assistant.messages import S as M
    from xknxeditor.home_assistant.service import LinkState

    host.set_current(HostOptions(home_assistant=True))
    plugin = _plugin()
    plugin.service.xknxproject_version = "3.13.0"
    monkeypatch.setattr(
        service_module.HomeAssistantService,
        "state",
        property(lambda _self: LinkState.UNSUPPORTED),
    )
    parts: list[tuple[str, dict[str, Any]]] = []
    context = imgui.create_context()
    try:
        plugin.render_status(lambda text, _color, **kw: parts.append((text, kw)))
    finally:
        imgui.destroy_context(context)
    assert parts == [
        (
            S.STATUS_UNSUPPORTED,
            {"tooltip": M.DETAIL_UNSUPPORTED.format(version="3.13.0")},
        )
    ]


def test_the_held_project_date_is_the_local_regional_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import datetime

    from editor_gui.plugins.home_assistant import plugin as plugin_module
    from editor_gui.plugins.home_assistant.strings import S
    from xknxeditor.app import local_time
    from xknxeditor.app.regional import RegionalFormat

    regional = RegionalFormat(short_date="dd.MM.yyyy")
    monkeypatch.setattr(local_time, "regional_format", lambda: regional)
    date = plugin_module._date  # pyright: ignore[reportPrivateUsage]
    stamp = "2026-11-06T10:00:00+00:00"
    local = datetime.datetime.fromisoformat(stamp).astimezone()
    assert date(stamp) == f"{local:%d.%m.%Y}"
    assert date("2026-11-06") == "06.11.2026"
    assert date("") == S.UNKNOWN_DATE
    assert date(None) == S.UNKNOWN_DATE


def test_the_service_in_the_app_uses_the_link_of_the_browser_ui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from editor_gui import web

    host.set_current(HostOptions(home_assistant=True))
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(web, "active_hub", None)
    with patch("xknxeditor.app.runtime.load_master", side_effect=OSError):
        app: Any = KnxGuiApp(tmp_path / "catalog.xknxcatalog")
    (plugin,) = [p for p in app._integrations if isinstance(p, HomeAssistantPlugin)]
    before = plugin.service.link_generation

    # The browser UI starts after the services are built.
    from editor_gui.plugins.home_assistant.tests.integration import HostHub

    hub = HostHub(tmp_path / "files")
    hub.host_link.generation = before + 1
    monkeypatch.setattr(web, "active_hub", hub)
    plugin.service.poll()

    assert plugin.service.link_generation == before + 1
