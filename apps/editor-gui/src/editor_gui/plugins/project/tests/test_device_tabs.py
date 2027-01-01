"""The tabs the device editor shows for a device beside its parameters: those of the manufacturers'
tools, then Plugin Config, then those of the integrations."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.plugin import ProjectPlugin
from packages.vendor.tests import carel_fixtures, griesser_fixtures
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.manufacturer_tool import ToolTab

from ._parameter_window import ParameterWindow, application, open_window

# Each tool's tab: its key and its text.
DALI = ("dali", "DALI (Bus)")
SIEMENS_DALI = ("siemens_dali", "DALI (Siemens)")
ABB_IBUS = ("abb_ibus", "ABB i-bus")
CAREL = ("carel", "Carel")
GRIESSER = ("griesser", "Griesser")
GRIESSER_JAX = ("griesser_jax", "Griesser JAX")
BEG_DALI = ("beg_dali", "B.E.G. DALI")
GIRA_DALI = ("gira_dali", "DALI (Gira)")
TOOLS = (
    DALI,
    SIEMENS_DALI,
    ABB_IBUS,
    CAREL,
    GRIESSER,
    GRIESSER_JAX,
    BEG_DALI,
    GIRA_DALI,
)
INTEGRATION = ("integration_x1", "X1")
PLUGIN_CONFIG = ("plugin_params", "Plugin Config")

OTHER_DEVICE = "M-00FA_A-0002-01-0000"


class Tabs:
    """The parameter window with an integration that has a tab for every device. A tool's tab
    only notes that it was drawn."""

    def __init__(self, window: ParameterWindow) -> None:
        self.window = window
        self.drawn: list[tuple[str, int]] = []
        # (key, text) of each tab in the order drawn in the last frame.
        self.shown: list[tuple[str, str]] = []

    def draws(self, key: str) -> Callable[..., None]:
        return lambda *args: self.drawn.append((key, args[-1].node_id))

    def add(self, app: str | Callable[[], Any]) -> int:
        program = application(app, lamps=0) if isinstance(app, str) else app()
        return self.window.add("Device", program)

    def select(self, node_id: int) -> None:
        self.window.select(node_id)
        self.drawn.clear()
        self.shown.clear()
        self.window.frames(1)


@pytest.fixture
def tabs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Tabs]:
    noted: list[Tabs] = []

    def draws(key: str) -> Callable[..., None]:
        return lambda _plugin, device: noted[0].drawn.append((key, device.node_id))

    for key, _text in TOOLS:
        monkeypatch.setattr(ProjectPlugin, f"_render_{key}_tab", draws(key))
    with open_window(tmp_path, monkeypatch) as window:
        tabs = Tabs(window)
        noted.append(tabs)
        begin_tab_item = imgui.begin_tab_item

        def noting(label: str, *args: Any) -> Any:
            text, _, name = label.partition("###editor_tab_")
            tabs.shown.append((name, text))
            return begin_tab_item(label, *args)

        monkeypatch.setattr(imgui, "begin_tab_item", noting)
        integration = SimpleNamespace(
            name="x1",
            render_device_tab=tabs.draws("integration_x1"),
            device_tab_notice=lambda _device: None,
        )
        window.plugin.integration_tabs = lambda _device: [
            ("X1", cast(Any, integration))
        ]
        yield tabs


@pytest.mark.parametrize(
    ("app", "expected"),
    [
        ("M-0083_A-0154-40-0F69-O00EF", [DALI, PLUGIN_CONFIG, INTEGRATION]),
        ("M-0048_A-DA11-20-0000", [DALI, PLUGIN_CONFIG, INTEGRATION]),
        ("M-0001_A-9837-10-0000", [SIEMENS_DALI, PLUGIN_CONFIG, INTEGRATION]),
        ("M-0001_A-9A1B-03-0000", [SIEMENS_DALI, PLUGIN_CONFIG, INTEGRATION]),
        ("M-0002_A-A0AC-10-0000", [ABB_IBUS, PLUGIN_CONFIG, INTEGRATION]),
        (carel_fixtures.synthetic, [CAREL, INTEGRATION]),
        (griesser_fixtures.synthetic, [GRIESSER, INTEGRATION]),
        ("M-00EE_A-7009-21-6483", [GRIESSER_JAX, INTEGRATION]),
        ("M-00C8_A-7405-10-DD7F", [BEG_DALI, PLUGIN_CONFIG, INTEGRATION]),
        ("M-0008_A-C031-21-1234", [GIRA_DALI, PLUGIN_CONFIG, INTEGRATION]),
        ("M-0008_A-C020-12-0000", [GIRA_DALI, INTEGRATION]),
        (OTHER_DEVICE, [INTEGRATION]),
    ],
)
def test_the_tabs_of_a_device(
    tabs: Tabs, app: str | Callable[[], Any], expected: list[tuple[str, str]]
) -> None:
    node_id = tabs.add(app)
    tabs.select(node_id)
    shown = [tab for tab in tabs.shown if tab[0] not in ("params", "gos", "modules")]
    assert shown == expected
    # A tab is drawn with the device once it is open, and only then.
    assert tabs.drawn == []
    for key, _text in expected:
        if key != PLUGIN_CONFIG[0]:
            tabs.window.click(f"editor_tab_{key}")
            tabs.drawn.clear()
            tabs.window.frames(1)
            assert tabs.drawn == [(key, node_id)]


def test_every_tool_has_a_tab_that_can_be_drawn(
    tabs: Tabs, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = [tab for tab in ToolTab if tab is not ToolTab.PLUGIN_CONFIG]
    monkeypatch.setattr(
        "editor_gui.plugins.project.plugin.tool_tabs", lambda _device: tools
    )
    tabs.select(tabs.add(OTHER_DEVICE))
    shown = [tab for tab in tabs.shown if tab in TOOLS]
    assert len(shown) == len(tools) == len(TOOLS)


def test_a_tools_tab_stays_open_for_the_next_device_while_it_loads(
    tabs: Tabs, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = (tabs.add("M-0008_A-C031-21-1234") for _ in range(2))
    tabs.select(first)
    tabs.window.click("editor_tab_gira_dali")
    loaded = {first}

    def ready(device: Device) -> bool:
        return device.node_id in loaded

    monkeypatch.setattr(tabs.window.panel, "_application_ready", ready)
    tabs.select(second)
    assert tabs.shown == [] and tabs.drawn == []
    loaded.add(second)
    tabs.window.frames(2)
    assert set(tabs.drawn) == {("gira_dali", second)}


def test_a_tools_panel_is_made_when_its_tab_is_first_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with open_window(tmp_path, monkeypatch) as window:
        window.select(window.add("Gateway", carel_fixtures.synthetic()))
        assert "_carel_panel" not in vars(window.plugin)
        window.click("editor_tab_carel")
        assert "_carel_panel" in vars(window.plugin)
