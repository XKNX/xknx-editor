"""The notes on an unavailable manufacturer plugin: one sentence for one point, one note listing the
points when there are several."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import configure
from editor_gui.plugins.project.ui.configure import ConfigurePanel
from xknxeditor.app.device_plugins import PluginConfirmation
from xknxeditor.app.plugins.project.messages import S as M


def _notices(
    monkeypatch: pytest.MonkeyPatch,
    *,
    app_id: str | None = None,
    capabilities: Any = None,
    **plugins: Any,
) -> list[str]:
    shown: list[str] = []
    flags = {
        "download_required": False,
        "user_interface": False,
        "download": False,
        "data_handler": False,
        "external_software": False,
        "configuration_app": None,
    } | plugins
    monkeypatch.setattr(
        configure, "device_plugins", lambda _d: SimpleNamespace(**flags)
    )
    monkeypatch.setattr(configure.imgui, "text_wrapped", shown.append)
    monkeypatch.setattr(configure.imgui, "bullet", lambda: shown.append("•"))
    monkeypatch.setattr(configure.imgui, "same_line", lambda *_a: None)
    monkeypatch.setattr(configure.imgui, "push_style_color", lambda *_a: None)
    monkeypatch.setattr(configure.imgui, "pop_style_color", lambda *_a: None)
    # The notes are a warning; its color comes from the theme, which needs no context here.
    kinds: list[str] = []
    monkeypatch.setattr(configure, "status_color", kinds.append)
    panel = cast(Any, ConfigurePanel.__new__(ConfigurePanel))
    panel._capabilities = lambda _d: capabilities
    app = SimpleNamespace(id=app_id, program=None) if app_id is not None else None
    panel._render_plugin_notices(SimpleNamespace(app=app))
    assert kinds == (["warning"] if shown else [])
    return shown


def test_one_point_is_one_sentence(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _notices(monkeypatch, user_interface=True) == [S.PLUGIN_USER_INTERFACE]


def test_several_points_are_one_note(monkeypatch: pytest.MonkeyPatch) -> None:
    shown = _notices(
        monkeypatch,
        user_interface=True,
        download=True,
        data_handler=True,
        external_software=True,
    )
    assert shown == [
        S.PLUGIN_NOTICES_HEADING,
        "•",
        S.PLUGIN_ITEM_USER_INTERFACE,
        "•",
        S.PLUGIN_ITEM_DOWNLOAD,
        "•",
        S.PLUGIN_ITEM_DATA_HANDLER,
        S.PLUGIN_EXTERNAL_SOFTWARE,
    ]


@pytest.mark.parametrize(
    ("reason", "text"),
    [
        (PluginConfirmation.CONFIGURATION, M.PLUGIN_DOWNLOAD_OVERWRITES),
        # The parameters are on the pages below and reach the device (Merten ARGUS 6306xx).
        (PluginConfirmation.INCOMPLETE, S.PLUGIN_DOWNLOAD),
        (PluginConfirmation.HARDWARE, S.PLUGIN_DOWNLOAD),
    ],
)
def test_a_download_plugin_says_the_settings_get_lost_only_when_they_do(
    monkeypatch: pytest.MonkeyPatch, reason: PluginConfirmation, text: str
) -> None:
    monkeypatch.setattr(configure, "plugin_confirmation", lambda _d: reason)
    assert _notices(monkeypatch, download=True) == [text]


def test_without_plugins_nothing_is_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _notices(monkeypatch) == []


@pytest.mark.parametrize(
    ("programming_error", "expected"),
    [(None, []), ("Locked", [M.PLUGIN_DOWNLOAD_REQUIRED])],
)
def test_a_supporting_provider_replaces_the_plugin_points(
    monkeypatch: pytest.MonkeyPatch, programming_error, expected
) -> None:
    from xknxeditor.app.plugin_providers import PluginCapabilities

    shown = _notices(
        monkeypatch,
        capabilities=PluginCapabilities(True, True, True, programming_error),
        download_required=True,
        user_interface=True,
        data_handler=True,
    )
    native = S.PLUGIN_NATIVE_PLUGIN_CONFIG.format(tab=S.EDITOR_TAB_PLUGIN_PARAMS)
    assert shown == [*expected, native]
    unsupported = PluginCapabilities(True, False, False, "Missing product data")
    assert _notices(monkeypatch, capabilities=unsupported, user_interface=True) == [
        S.PLUGIN_USER_INTERFACE
    ]


@pytest.mark.parametrize(
    ("app_id", "name", "ported"),
    [
        ("M-0008_A-C030-22-8D1A-O000A", "DALI Gateway Colour DCA", True),
        ("M-0008_A-C031-21-1234", "DALI Gateway Colour DCA", True),
        ("M-0004_A-C030-22-EE1A-O000A", "JUNG KNX DALI-2 Gateway App", True),
        ("M-001E_A-C030-22-BDB1-O000A", "Feller DALI Gateway DCA", True),
        ("M-00C9_A-10CB-11-3754-O000A", "Elsner DALI DCA", True),
        ("M-00C9_A-10CA-10-E73A-O000A", "Elsner DALI DCA", True),
        ("M-0083_A-0154-40-0F69-O00EF", "MDT DALI DCA", True),
        ("M-0083_A-0153-21-8829-O00EF", "MDT DALI DCA", True),
        # The layout of its version 1 is unknown.
        ("M-0083_A-0153-10-297A-O00EF", "MDT DALI DCA", False),
        ("M-0064_A-7313-40-94C6-O00EF", "SpaceLogic DALI DCA", True),
        # Its older versions are only read.
        ("M-0064_A-7313-11-A4B6-O00EF", "SpaceLogic DALI DCA", False),
        # Single-channel Schneider and Theben S64/S128 V2 are only read and recovered so far.
        ("M-0064_A-7312-40-C823-O00EF", "SpaceLogic DALI DCA", False),
        ("M-0064_A-7312-11-E511-O00EF", "SpaceLogic DALI DCA", False),
        ("M-0048_A-DA22-21-9D41-O00EF", "Theben DALI DCA", False),
        ("M-0048_A-DA23-21-174E-O00EF", "Theben DALI DCA", False),
        ("M-0001_A-9A1B-03-0000", "Siemens DALI DCA", True),
        ("M-0008_A-9999-10-0000", "Unknown DCA", False),
    ],
)
def test_configuration_app_ported_notice(
    monkeypatch: pytest.MonkeyPatch,
    app_id: str,
    name: str,
    ported: bool,
) -> None:
    expected = (
        S.PLUGIN_CONFIGURATION_APP_PORTED if ported else S.PLUGIN_CONFIGURATION_APP
    ).format(name=name)
    assert _notices(monkeypatch, app_id=app_id, configuration_app=name) == [expected]


def test_smarttouch_points_to_plugin_config(monkeypatch: pytest.MonkeyPatch) -> None:
    # The stub has no application program to tell a panel by; the detection is tested apart.
    monkeypatch.setattr(configure, "is_smarttouch", lambda _d: True)
    expected = S.PLUGIN_CONFIGURATION_APP_PLUGIN_CONFIG.format(
        name="BJE Touch DCA", tab=S.EDITOR_TAB_PLUGIN_PARAMS
    )
    assert _notices(
        monkeypatch,
        app_id="M-0007_A-6136-32-8B05",
        configuration_app="BJE Touch DCA",
    ) == [expected]


def test_smarttouch_parameters_tab_opens_plugin_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown: list[str] = []
    pressed: list[str] = []
    monkeypatch.setattr(configure, "is_smarttouch", lambda _d: True)
    monkeypatch.setattr(configure.imgui, "text_wrapped", shown.append)
    monkeypatch.setattr(configure.imgui, "separator", lambda: None)
    monkeypatch.setattr(
        configure.imgui, "button", lambda label: pressed.append(label) or True
    )
    panel = cast(Any, ConfigurePanel.__new__(ConfigurePanel))
    panel._select_plugin_tab = None
    panel._render_plugin_params = lambda _d: None
    panel._has_plugin_params = lambda _d: True
    device = SimpleNamespace(node_id=7, app=SimpleNamespace(id="M-0007_A-6136-32-8B05"))

    panel._render_smarttouch_hint(device)

    tab = S.EDITOR_TAB_PLUGIN_PARAMS
    assert shown == [S.SMARTTOUCH_PARAMETERS_HINT.format(tab=tab)]
    assert pressed == [S.SMARTTOUCH_OPEN_PLUGIN_CONFIG.format(tab=tab)]
    # The tab is selected once, on the next frame.
    assert panel._plugin_tab_flags(device) == int(
        configure.imgui.TabItemFlags_.set_selected
    )
    assert panel._plugin_tab_flags(device) == int(configure.imgui.TabItemFlags_.none)


def test_other_devices_get_no_parameters_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    shown: list[str] = []
    monkeypatch.setattr(configure.imgui, "text_wrapped", shown.append)
    panel = cast(Any, ConfigurePanel.__new__(ConfigurePanel))
    panel._render_plugin_params = lambda _d: None
    panel._has_plugin_params = lambda _d: True
    panel._render_smarttouch_hint(
        SimpleNamespace(node_id=7, app=SimpleNamespace(id="M-0083_A-0001-10-0000"))
    )
    assert shown == []
