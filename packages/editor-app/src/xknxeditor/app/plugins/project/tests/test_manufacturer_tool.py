"""What the editor covers of the manufacturer's tool, for each kind of device it has functions for."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from packages.vendor.tests import carel_fixtures, griesser_fixtures
from xknxeditor.app.plugin_providers import PluginCapabilities
from xknxeditor.app.plugins.project import manufacturer_tool as module
from xknxeditor.app.plugins.project.manufacturer_tool import (
    Coverage,
    ManufacturerTool,
    ToolTab,
    manufacturer_tool,
    tool_tabs,
)
from xknxeditor.app.plugins.project.tests.smarttouch_support import (
    project_with,
    synthetic_app,
)

NONE = ManufacturerTool()
SIEMENS_GENERIC = "{F31F098B-BCB7-469A-AF01-3B44AB8242CD}"


def _device(app_id: str | None, *, ui_plugin: str | None = None) -> Any:
    extension = SimpleNamespace(ets_ui_plugin=ui_plugin)
    program = SimpleNamespace(static=SimpleNamespace(extension=extension))
    app = SimpleNamespace(id=app_id, program=program) if app_id is not None else None
    return SimpleNamespace(app=app, dynamic_ui=None, binary_data=())


@pytest.mark.parametrize(
    ("app_id", "coverage", "tab"),
    [
        # MDT Smart push-buttons (symbols), Glass Touch Smart (layout), VisuControl Plus.
        ("M-0083_A-008A-11-0000", Coverage.FULL, ToolTab.PLUGIN_CONFIG),
        ("M-0083_A-0054-10-0000", Coverage.FULL, ToolTab.PLUGIN_CONFIG),
        ("M-0083_A-018C-10-0000-O00EF", Coverage.FULL, ToolTab.PLUGIN_CONFIG),
        ("M-0083_A-0180-10-0000", Coverage.PARTIAL, ToolTab.PLUGIN_CONFIG),
        ("M-0083_A-018C-30-0000", Coverage.FULL, ToolTab.PLUGIN_CONFIG),
        # DALI gateways of MDT, Theben, IPAS, Eelectron and Schneider.
        ("M-0083_A-0154-40-0F69-O00EF", Coverage.PARTIAL, ToolTab.DALI),
        ("M-0083_A-0153-21-8829-O00EF", Coverage.PARTIAL, ToolTab.DALI),
        ("M-0048_A-DA11-20-0000", Coverage.PARTIAL, ToolTab.DALI),
        ("M-00EF_A-DA11-20-0000", Coverage.PARTIAL, ToolTab.DALI),
        ("M-006C_A-C030-10-0000", Coverage.PARTIAL, ToolTab.DALI),
        ("M-0064_A-7313-40-94C6-O00EF", Coverage.PARTIAL, ToolTab.DALI),
        ("M-0064_A-7313-11-A4B6-O00EF", Coverage.READ_ONLY, ToolTab.DALI),
        # Only read so far: IPAS, Ekinex, Johnson Controls and Eelectron with one line.
        ("M-00EF_A-DA22-11-9CCD", Coverage.READ_ONLY, ToolTab.DALI),
        ("M-00EF_A-DA23-11-6593", Coverage.READ_ONLY, ToolTab.DALI),
        ("M-00B6_A-DA22-11-489B-O00EF", Coverage.READ_ONLY, ToolTab.DALI),
        ("M-00B6_A-DA23-11-18C6-O00EF", Coverage.READ_ONLY, ToolTab.DALI),
        ("M-019C_A-C030-11-DF04-O00EF", Coverage.READ_ONLY, ToolTab.DALI),
        ("M-019C_A-C02F-40-462D-O00EF", Coverage.READ_ONLY, ToolTab.DALI),
        ("M-019C_A-C030-40-B402-O00EF", Coverage.READ_ONLY, ToolTab.DALI),
        ("M-006C_A-C02F-40-06FB-O00EF", Coverage.READ_ONLY, ToolTab.DALI),
        ("M-0064_A-7311-21-35AD-O00EF", Coverage.READ_ONLY, ToolTab.DALI),
        ("M-006C_A-C031-21-DA28-O00EF", Coverage.READ_ONLY, ToolTab.DALI),
        ("M-019C_A-C031-21-9348-O00EF", Coverage.READ_ONLY, ToolTab.DALI),
        ("M-0077_A-DA11-21-A287-O00EF", Coverage.READ_ONLY, ToolTab.DALI),
        ("M-019C_A-C02F-11-0000-O00EF", Coverage.NONE, None),
        ("M-0064_A-7311-20-0000-O00EF", Coverage.NONE, None),
        ("M-00B6_A-DA11-21-0000-O00EF", Coverage.NONE, None),
        # Only their saved DALI data is shown: the Merten gateway, and version 1.0 of the Pro64,
        # Theben P64 and IPAS e64 Pro.
        ("M-0083_A-0153-10-297A-O00EF", Coverage.READ_ONLY, ToolTab.PLUGIN_CONFIG),
        ("M-000C_A-7309-10-0000", Coverage.READ_ONLY, ToolTab.PLUGIN_CONFIG),
        ("M-0048_A-DA11-10-B6C0-O00EF", Coverage.READ_ONLY, ToolTab.PLUGIN_CONFIG),
        ("M-00EF_A-DA11-10-9E77", Coverage.READ_ONLY, ToolTab.PLUGIN_CONFIG),
        # Gira DALI Gateway Colour; Gira and Hager gateways with parameter pages.
        ("M-0008_A-C030-22-8D1A-O000A", Coverage.PARTIAL, ToolTab.GIRA_DALI),
        ("M-0008_A-C031-21-1234", Coverage.PARTIAL, ToolTab.GIRA_DALI),
        ("M-0008_A-C020-12-0000", Coverage.PARTIAL, ToolTab.GIRA_DALI),
        ("M-0009_A-C020-12-0000", Coverage.PARTIAL, ToolTab.GIRA_DALI),
        ("M-0004_A-C00D-13-0000", Coverage.PARTIAL, ToolTab.GIRA_DALI),
        ("M-0006_A-C00C-13-0000", Coverage.PARTIAL, ToolTab.GIRA_DALI),
        # Siemens N 141/03, N 141/21, N 141/14 and N 141/32.
        ("M-0001_A-9837-10-0000", Coverage.PARTIAL, ToolTab.SIEMENS_DALI),
        ("M-0001_A-9834-10-0000", Coverage.PARTIAL, ToolTab.SIEMENS_DALI),
        ("M-0001_A-9A1B-03-0000", Coverage.PARTIAL, ToolTab.SIEMENS_DALI),
        ("M-0001_A-9A1C-03-0000", Coverage.PARTIAL, ToolTab.SIEMENS_DALI),
        # Busch-Jaeger triton with display.
        ("M-0007_A-6323-10-0000", Coverage.PARTIAL, ToolTab.PLUGIN_CONFIG),
        # The B.E.G. DALI gateways: the configuration is changed here, programmed by the app.
        # Another B.E.G. gateway is none of them.
        ("M-00C8_A-7405-10-DD7F", Coverage.PARTIAL, ToolTab.BEG_DALI),
        ("M-00C8_A-7401-10-DCDD", Coverage.PARTIAL, ToolTab.BEG_DALI),
        ("M-00C8_A-7415-10-0000", Coverage.NONE, None),
        # The Plugin Config tab only sorts the standard parameters of these.
        ("M-0071_A-3391-10-0000", Coverage.NONE, None),
        # An ABB i-bus Tool device: whether its app is that tool is not known.
        ("M-0002_A-A0AC-10-0000", Coverage.NONE, None),
        # Another application, one with only the number of a Carel gateway's or a panel's.
        ("M-0008_A-9999-10-0000", Coverage.NONE, None),
        ("M-018A_A-0002-11-0000", Coverage.NONE, None),
        ("M-00EE_A-6109-21-0000", Coverage.NONE, None),
        # The JAX app's configuration is shown and programmed, not changed.
        ("M-00EE_A-7009-21-6483", Coverage.PARTIAL, ToolTab.GRIESSER_JAX),
        ("M-00EE_A-7001-11-0000", Coverage.PARTIAL, ToolTab.GRIESSER_JAX),
        (None, Coverage.NONE, None),
    ],
)
def test_by_application(
    app_id: str | None, coverage: Coverage, tab: ToolTab | None, monkeypatch: Any
) -> None:
    if app_id is not None and app_id.startswith("M-018A"):
        monkeypatch.setattr(module, "is_carel", lambda _d: False)
    assert manufacturer_tool(_device(app_id), None) == ManufacturerTool(coverage, tab)


@pytest.mark.parametrize(
    ("make", "expected"),
    [
        (carel_fixtures.synthetic, ManufacturerTool(Coverage.FULL, ToolTab.CAREL)),
        # The manufacturer programs these with its plug-in.
        (
            griesser_fixtures.synthetic,
            ManufacturerTool(Coverage.PARTIAL, ToolTab.GRIESSER),
        ),
        (synthetic_app, ManufacturerTool(Coverage.FULL, ToolTab.PLUGIN_CONFIG)),
    ],
    ids=["carel", "griesser", "smarttouch"],
)
def test_devices_told_by_their_parameters(
    tmp_path, monkeypatch, make: Any, expected: ManufacturerTool
) -> None:
    project, node_id = project_with(tmp_path, monkeypatch, make())
    try:
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        assert project.manufacturer_tool(device) == expected
    finally:
        project.close()


@pytest.mark.parametrize(
    ("app_id", "tabs"),
    [
        ("M-0083_A-0154-40-0F69-O00EF", [ToolTab.DALI]),
        # The device has the tab although the tool is not told for it.
        ("M-0002_A-A0AC-10-0000", [ToolTab.ABB_IBUS]),
        # Its functions are in Plugin Config.
        ("M-0083_A-0054-10-0000", []),
        ("M-0008_A-9999-10-0000", []),
        (None, []),
    ],
)
def test_the_tabs_for_tools(app_id: str | None, tabs: list[ToolTab]) -> None:
    assert tool_tabs(_device(app_id)) == tabs


def test_the_tabs_for_tools_have_a_fixed_order(monkeypatch: Any) -> None:
    for name in (
        "is_dali_dca_app",
        "siemens_classic_line_count",
        "ibus_device",
        "is_carel",
        "is_griesser",
        "is_griesser_jax",
        "is_beg_dali",
        "gira_dali_line_count",
    ):
        monkeypatch.setattr(module, name, lambda _of: 1)
    assert tool_tabs(_device("M-0008_A-9999-10-0000")) == [
        ToolTab.DALI,
        ToolTab.SIEMENS_DALI,
        ToolTab.ABB_IBUS,
        ToolTab.CAREL,
        ToolTab.GRIESSER,
        ToolTab.GRIESSER_JAX,
        ToolTab.BEG_DALI,
        ToolTab.GIRA_DALI,
    ]


def _capabilities(
    *,
    configured: bool = True,
    supported: bool = True,
    error: str | None = None,
    stored: bool = False,
    export: bool = True,
) -> PluginCapabilities:
    return PluginCapabilities(
        configured,
        supported,
        error is None,
        error,
        stored_configuration=stored,
        project_file_export=export,
    )


@pytest.mark.parametrize(
    ("app_id", "ui_plugin", "capabilities", "coverage"),
    [
        ("M-0007_A-6108-10-0000", None, _capabilities(), Coverage.FULL),
        # Not set up yet, which the tab does.
        (
            "M-0007_A-6108-10-0000",
            None,
            _capabilities(configured=False, error="Set up first"),
            Coverage.FULL,
        ),
        # Edited here, but not programmed.
        (
            "M-0008_A-5012-01-0000",
            None,
            _capabilities(error="Character set missing"),
            Coverage.PARTIAL,
        ),
        # The Siemens Generic Plug-in starts with the defaults, without a setup.
        (
            "M-0001_A-1234-10-0000",
            SIEMENS_GENERIC,
            _capabilities(configured=False, error="Unknown profile"),
            Coverage.PARTIAL,
        ),
        # An RCP panel read from the bus.
        (
            "M-0007_A-6136-30-0000",
            None,
            _capabilities(error="Read only", stored=True, export=False),
            Coverage.READ_ONLY,
        ),
    ],
)
def test_a_plugin_the_editor_has_a_provider_for(
    app_id: str,
    ui_plugin: str | None,
    capabilities: PluginCapabilities,
    coverage: Coverage,
) -> None:
    device = _device(app_id, ui_plugin=ui_plugin)
    expected = ManufacturerTool(coverage, ToolTab.PLUGIN_CONFIG)
    assert manufacturer_tool(device, capabilities) == expected


def test_a_provider_that_does_not_support_the_device_covers_nothing() -> None:
    device = _device("M-0007_A-6108-10-0000")
    assert manufacturer_tool(device, _capabilities(supported=False)) == NONE


def test_the_service_asks_once_until_the_project_changes(tmp_path, monkeypatch) -> None:
    """The notes are drawn in every frame."""
    project, node_id = project_with(
        tmp_path, monkeypatch, griesser_fixtures.synthetic()
    )
    calls: list[int] = []
    original = module.manufacturer_tool
    monkeypatch.setattr(
        module,
        "manufacturer_tool",
        lambda device, capabilities: (
            calls.append(device.node_id) or original(device, capabilities)
        ),
    )
    try:
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        first = [project.manufacturer_tool(device) for _ in range(5)]
        assert calls == [node_id] and len(set(first)) == 1
        project.set_project_name("Changed")
        project.manufacturer_tool(device)
        assert calls == [node_id, node_id]
    finally:
        project.close()


def test_a_plugin_that_cannot_be_used_covers_nothing(tmp_path, monkeypatch) -> None:
    project, node_id = project_with(
        tmp_path, monkeypatch, synthetic_app("M-00FB_A-0001-10-0000")
    )

    def damaged(_device: object) -> None:
        raise ValueError("damaged")

    monkeypatch.setattr(project, "plugin_capabilities", damaged)
    try:
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        assert project.manufacturer_tool(device) == NONE
    finally:
        project.close()
