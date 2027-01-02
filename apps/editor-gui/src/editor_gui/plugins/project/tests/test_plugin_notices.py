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
from xknxeditor.app.plugins.project.beg_dali.strings import S as BEG
from xknxeditor.app.plugins.project.griesser_jax.strings import S as JAX
from xknxeditor.app.plugins.project.manufacturer_tool import (
    Coverage,
    ManufacturerTool,
    ToolTab,
)
from xknxeditor.app.plugins.project.messages import S as M


def _notices(
    monkeypatch: pytest.MonkeyPatch,
    *,
    app_id: str | None = None,
    capabilities: Any = None,
    tool: ManufacturerTool | None = None,
    app_tab: str | None = None,
    assigned: bool = False,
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
    flags["any"] = any(flags.values())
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
    panel._integration_tabs = lambda _d: (
        [
            (
                app_tab,
                SimpleNamespace(
                    name="config_app_host",
                    device_tab_notice=lambda _: (
                        S.APP_TAB.format(tab=app_tab) if assigned else None
                    ),
                ),
            )
        ]
        if app_tab
        else []
    )
    panel._capabilities = lambda _d: capabilities
    panel._get_manufacturer_tool = None if tool is None else lambda _d: tool
    app = SimpleNamespace(id=app_id, program=None) if app_id is not None else None
    panel._render_plugin_notices(SimpleNamespace(app=app, dynamic_ui=None))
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
    [
        (None, [S.PLUGIN_NATIVE_FULL]),
        # The configuration is edited, but the device not programmed.
        ("Locked", [M.PLUGIN_DOWNLOAD_REQUIRED, S.PLUGIN_NATIVE_PARTIAL]),
    ],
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
    assert shown == [text.format(tab=S.EDITOR_TAB_PLUGIN_PARAMS) for text in expected]
    unsupported = PluginCapabilities(True, False, False, "Missing product data")
    assert _notices(monkeypatch, capabilities=unsupported, user_interface=True) == [
        S.PLUGIN_USER_INTERFACE
    ]


@pytest.mark.parametrize(
    ("app_id", "template", "tab"),
    [
        (
            "M-0008_A-C030-22-8D1A-O000A",
            S.PLUGIN_CONFIGURATION_APP_PARTIAL,
            "DALI (Gira)",
        ),
        # A sibling of the Gira gateway.
        (
            "M-0004_A-C030-22-EE1A-O000A",
            S.PLUGIN_CONFIGURATION_APP_PARTIAL,
            "DALI (Gira)",
        ),
        (
            "M-001E_A-C030-22-BDB1-O000A",
            S.PLUGIN_CONFIGURATION_APP_PARTIAL,
            "DALI (Gira)",
        ),
        (
            "M-00C9_A-10CB-11-3754-O000A",
            S.PLUGIN_CONFIGURATION_APP_PARTIAL,
            "DALI (Gira)",
        ),
        (
            "M-00C9_A-10CA-10-E73A-O000A",
            S.PLUGIN_CONFIGURATION_APP_PARTIAL,
            "DALI (Gira)",
        ),
        (
            "M-0083_A-0154-40-0F69-O00EF",
            S.PLUGIN_CONFIGURATION_APP_PARTIAL,
            "DALI (Bus)",
        ),
        (
            "M-0064_A-7313-40-94C6-O00EF",
            S.PLUGIN_CONFIGURATION_APP_PARTIAL,
            "DALI (Bus)",
        ),
        # Its older versions are only read.
        (
            "M-0064_A-7313-11-A4B6-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        # These are only read and recovered so far.
        (
            "M-0064_A-7312-40-C823-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        (
            "M-0064_A-7312-11-E511-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        (
            "M-0048_A-DA22-21-9D41-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        (
            "M-0048_A-DA23-21-174E-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        ("M-00EF_A-DA22-11-9CCD", S.PLUGIN_CONFIGURATION_APP_READ_ONLY, "DALI (Bus)"),
        ("M-00EF_A-DA23-11-6593", S.PLUGIN_CONFIGURATION_APP_READ_ONLY, "DALI (Bus)"),
        (
            "M-00B6_A-DA22-11-489B-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        (
            "M-00B6_A-DA23-11-18C6-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        (
            "M-019C_A-C030-11-DF04-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        (
            "M-019C_A-C02F-40-462D-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        (
            "M-019C_A-C030-40-B402-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        (
            "M-006C_A-C02F-40-06FB-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        (
            "M-0064_A-7311-21-35AD-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        (
            "M-006C_A-C031-21-DA28-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        (
            "M-019C_A-C031-21-9348-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        (
            "M-0077_A-DA11-21-A287-O00EF",
            S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
            "DALI (Bus)",
        ),
        ("M-0001_A-9A1B-03-0000", S.PLUGIN_CONFIGURATION_APP_PARTIAL, "DALI (Siemens)"),
        ("M-0083_A-0054-10-0000", S.PLUGIN_CONFIGURATION_APP_FULL, "Plugin Config"),
        ("M-0008_A-9999-10-0000", S.PLUGIN_CONFIGURATION_APP, ""),
    ],
)
def test_an_app_in_the_project_says_what_is_covered_and_where(
    monkeypatch: pytest.MonkeyPatch, app_id: str, template: str, tab: str
) -> None:
    assert _notices(monkeypatch, app_id=app_id, configuration_app="Some DCA") == [
        template.format(name="Some DCA", tab=tab)
    ]


@pytest.mark.parametrize("tab", ToolTab)
def test_every_tab_has_its_label(monkeypatch: pytest.MonkeyPatch, tab: ToolTab) -> None:
    # The MCP names are the English labels.
    shown = _notices(
        monkeypatch,
        tool=ManufacturerTool(Coverage.PARTIAL, tab),
        user_interface=True,
    )
    notes = {ToolTab.GRIESSER_JAX: JAX.NOTE, ToolTab.BEG_DALI: BEG.NOTE}
    note = notes.get(tab, S.PLUGIN_NATIVE_PARTIAL)
    assert shown == [note.format(tab=tab.value)]


@pytest.mark.parametrize("app", [None, "The App"])
@pytest.mark.parametrize(
    ("tab", "note", "label"),
    [
        (ToolTab.GRIESSER_JAX, JAX.NOTE, JAX.TAB),
        (ToolTab.BEG_DALI, BEG.NOTE, BEG.TAB),
    ],
)
def test_a_tool_that_is_no_plugin_has_its_own_note(
    monkeypatch: pytest.MonkeyPatch,
    app: str | None,
    tab: ToolTab,
    note: str,
    label: str,
) -> None:
    """Also without plug-ins in the product data, and instead of the note on an app."""
    shown = _notices(
        monkeypatch, tool=ManufacturerTool(Coverage.PARTIAL, tab), configuration_app=app
    )
    assert shown == [note.format(tab=label)]


@pytest.mark.parametrize(
    ("coverage", "note", "data_missing"),
    [
        (Coverage.FULL, S.PLUGIN_NATIVE_FULL, False),
        (Coverage.PARTIAL, S.PLUGIN_NATIVE_PARTIAL, True),
        (Coverage.READ_ONLY, S.PLUGIN_NATIVE_READ_ONLY, True),
    ],
)
def test_what_the_product_data_asks_for_and_a_tab_covers(
    monkeypatch: pytest.MonkeyPatch, coverage: Coverage, note: str, data_missing: bool
) -> None:
    """The dialog's settings are in the tab. How the device is programmed is still told, as the
    download asks because of it."""
    shown = _notices(
        monkeypatch,
        tool=ManufacturerTool(coverage, ToolTab.GRIESSER),
        download_required=True,
        user_interface=True,
        data_handler=True,
    )
    assert S.PLUGIN_ITEM_USER_INTERFACE not in shown
    assert (S.PLUGIN_ITEM_DATA_HANDLER in shown) == data_missing
    assert (S.PLUGIN_ITEM_DOWNLOAD_REQUIRED in shown) == data_missing
    assert (M.PLUGIN_DOWNLOAD_REQUIRED in shown) == (not data_missing)
    assert shown[-1] == note.format(tab="Griesser")


def test_an_app_and_a_plugin_give_one_note_on_the_tab(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _notices(
        monkeypatch,
        tool=ManufacturerTool(Coverage.FULL, ToolTab.CAREL),
        user_interface=True,
        configuration_app="Carel DCA",
    ) == [S.PLUGIN_CONFIGURATION_APP_FULL.format(name="Carel DCA", tab="Carel")]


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


def test_app_notices(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _notices(
        monkeypatch,
        app_id="test",
        configuration_app="Example",
        app_tab="Here",
        assigned=True,
    ) == [S.APP_TAB.format(tab="Here")]
    monkeypatch.setattr(configure.host, "home_assistant", lambda: True)
    assert _notices(monkeypatch, app_id="test", configuration_app="Example") == [
        S.APP_STANDALONE
    ]


@pytest.mark.parametrize(
    "coverage", [Coverage.FULL, Coverage.PARTIAL, Coverage.READ_ONLY]
)
@pytest.mark.parametrize("name", [None, "Example"])
def test_app_hint_keeps_native_notice(monkeypatch, coverage, name) -> None:
    tool = ManufacturerTool(coverage, ToolTab.GRIESSER)
    original = _notices(monkeypatch, tool=tool, user_interface=True)
    assert original
    assert (
        _notices(
            monkeypatch,
            tool=tool,
            user_interface=True,
            configuration_app=name,
            app_tab="App",
        )
        == original
    )
    assert _notices(
        monkeypatch,
        tool=tool,
        user_interface=True,
        configuration_app=name,
        app_tab="App",
        assigned=True,
    ) == [S.APP_TAB.format(tab="App"), *original]
