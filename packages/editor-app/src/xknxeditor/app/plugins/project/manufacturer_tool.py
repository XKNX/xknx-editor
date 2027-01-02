"""How much of the manufacturer's tool for a device (its plug-in or configuration app) the editor
covers, and in which tab. Asked by the notes above the parameters and by the MCP tools."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from xknxeditor.app.native_pages import native_pages
from xknxeditor.app.plugin_blob_readers.siemens_dali.layout import (
    line_count as siemens_classic_line_count,
)
from xknxeditor.app.plugin_params import mapping_for_device
from xknxeditor.app.plugins.project.service_mixins.beg_dali import is_beg_dali
from xknxeditor.app.plugins.project.service_mixins.carel import is_carel
from xknxeditor.app.plugins.project.service_mixins.griesser import is_griesser
from xknxeditor.app.plugins.project.service_mixins.griesser_jax import (
    is_griesser_jax,
)
from xknxeditor.app.plugins.project.smarttouch import is_smarttouch
from xknxeditor.app.programming_abb_ibus import ibus_device
from xknxeditor.dali.gira_model import line_count as gira_dali_line_count
from xknxeditor.dali.profiles import (
    is_dali_dca_app,
    is_read_only,
    siemens_dali2_line_count,
)
from xknxeditor.vendor.mdt import profile_for_application

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugin_providers import PluginCapabilities


class Coverage(Enum):
    FULL = "full"
    PARTIAL = "partial"
    # The editor shows the tool's data, but neither changes nor programs them.
    READ_ONLY = "read_only"
    NONE = "none"


class ToolTab(Enum):
    """The device tab with the functions, by its English name."""

    PLUGIN_CONFIG = "Plugin Config"
    DALI = "DALI (Bus)"
    GIRA_DALI = "DALI (Gira)"
    SIEMENS_DALI = "DALI (Siemens)"
    ABB_IBUS = "ABB i-bus"
    CAREL = "Carel"
    GRIESSER = "Griesser"
    GRIESSER_JAX = "Griesser JAX"
    BEG_DALI = "B.E.G. DALI"


@dataclass(frozen=True, slots=True)
class ManufacturerTool:
    coverage: Coverage = Coverage.NONE
    tab: ToolTab | None = None


def tool_tabs(device: Device) -> list[ToolTab]:
    """The tabs the device has for manufacturers' tools, in the order shown. Plugin Config, which
    has more than these tools, is not among them."""
    if device.app is None:
        return []
    app_id = device.app.id
    found = (
        (ToolTab.DALI, is_dali_dca_app(app_id)),
        (
            ToolTab.SIEMENS_DALI,
            siemens_classic_line_count(app_id) or siemens_dali2_line_count(app_id),
        ),
        (ToolTab.ABB_IBUS, ibus_device(app_id) is not None),
        (ToolTab.CAREL, is_carel(device)),
        (ToolTab.GRIESSER, is_griesser(device)),
        (ToolTab.GRIESSER_JAX, is_griesser_jax(device)),
        (ToolTab.BEG_DALI, is_beg_dali(device)),
        (
            ToolTab.GIRA_DALI,
            gira_dali_line_count(app_id) or native_pages(app_id) is not None,
        ),
    )
    return [tab for tab, has_it in found if has_it]


def manufacturer_tool(
    device: Device, capabilities: PluginCapabilities | None
) -> ManufacturerTool:
    """What the editor covers of the manufacturer's tool for ``device``, whose plug-in provider
    has ``capabilities`` (None without one, or when it cannot be used).

    The devices of ABB's i-bus Tool are not among them: nothing in the product data tells whether
    an app or plug-in named there is that tool."""
    if capabilities is not None and capabilities.supported:
        return ManufacturerTool(
            _provider_coverage(device, capabilities), ToolTab.PLUGIN_CONFIG
        )
    if device.app is None:
        return ManufacturerTool()
    app_id = device.app.id
    if is_smarttouch(device):
        return ManufacturerTool(Coverage.FULL, ToolTab.PLUGIN_CONFIG)
    if (mdt := profile_for_application(app_id)) is not None:
        # The configuration of a VisuControl is imported and exported, its content not edited.
        coverage = Coverage.PARTIAL if mdt.kind == "visucontrol" else Coverage.FULL
        return ManufacturerTool(coverage, ToolTab.PLUGIN_CONFIG)
    tabs = tool_tabs(device)
    if ToolTab.CAREL in tabs:
        return ManufacturerTool(Coverage.FULL, ToolTab.CAREL)
    if ToolTab.GRIESSER_JAX in tabs:
        # Its configuration is shown and programmed, but changed only with the app.
        return ManufacturerTool(Coverage.PARTIAL, ToolTab.GRIESSER_JAX)
    if ToolTab.GRIESSER in tabs:
        # The manufacturer also programs the device with its plug-in.
        return ManufacturerTool(Coverage.PARTIAL, ToolTab.GRIESSER)
    if ToolTab.BEG_DALI in tabs:
        # Its configuration is changed here, but programmed only with the manufacturer's app.
        return ManufacturerTool(Coverage.PARTIAL, ToolTab.BEG_DALI)
    if ToolTab.DALI in tabs:
        coverage = Coverage.READ_ONLY if is_read_only(app_id) else Coverage.PARTIAL
        return ManufacturerTool(coverage, ToolTab.DALI)
    if ToolTab.GIRA_DALI in tabs:
        return ManufacturerTool(Coverage.PARTIAL, ToolTab.GIRA_DALI)
    if ToolTab.SIEMENS_DALI in tabs:
        return ManufacturerTool(Coverage.PARTIAL, ToolTab.SIEMENS_DALI)
    mapping = mapping_for_device(device)
    if mapping is not None and mapping.blob_reader:
        # A mapping without a reader only sorts the standard parameters.
        read_only = mapping.blob_read_only(app_id)
        coverage = Coverage.READ_ONLY if read_only else Coverage.PARTIAL
        return ManufacturerTool(coverage, ToolTab.PLUGIN_CONFIG)
    return ManufacturerTool()


def _provider_coverage(device: Device, capabilities: PluginCapabilities) -> Coverage:
    if capabilities.stored_configuration and not capabilities.project_file_export:
        # An RCP panel read from the bus: some of its settings are unknown.
        return Coverage.READ_ONLY
    if capabilities.programming_error is None:
        return Coverage.FULL
    mapping = mapping_for_device(device)
    # A configuration not set up yet cannot be programmed either, but then nothing is missing.
    # The Siemens Generic Plug-in needs no setup: there it is a fault of the product data.
    set_up = capabilities.configured or (
        mapping is not None and mapping.provider == "siemens-generic"
    )
    return Coverage.PARTIAL if set_up else Coverage.FULL
