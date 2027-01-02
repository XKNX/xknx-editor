"""Manufacturer plugins named by a product: detection and the download refusal."""

from __future__ import annotations

import io
import threading
import zipfile
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from packages.vendor.tests.rcp_assembly_support import (
    STRING,
    VOID,
    AssemblyBuilder,
    serialized,
    signature,
)
from xknxeditor.app.device_plugins import (
    DevicePlugins,
    PluginConfirmation,
    configuration_apps,
    device_plugins,
    download_needs_plugin_confirmation,
    download_overwrites_plugin_config,
    parameters_in_plugin,
    plugin_confirmation,
)
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import LOG_ONLY, ConnectionService


def _device(
    extension: object | None,
    *,
    required: bool = False,
    converted: bool = False,
    stored: bool = True,
) -> Any:
    # ``stored``: the application has a parameter with a memory location (the usual case).
    memory = SimpleNamespace(choice=SimpleNamespace(code_segment="AS-1"))
    parameters = SimpleNamespace(choice=[memory] if stored else [])
    program = SimpleNamespace(
        static=SimpleNamespace(extension=extension, parameters=parameters),
        converted_from_pre_ets4_data=converted,
        module_defs=None,
    )
    return SimpleNamespace(
        app=SimpleNamespace(program=program),
        download_plugin_required=required,
        factory_image=None,
        second_application=None,
        configuration_app=None,
        individual_address="1.1.1",
        name="Dev",
    )


def test_no_extension_means_no_plugins() -> None:
    assert device_plugins(_device(None)) == DevicePlugins()
    assert not device_plugins(_device(None)).any


def test_plugins_from_the_extension_and_hardware() -> None:
    extension = SimpleNamespace(
        ets_ui_plugin="{A}",
        ets_download_plugin="{B}",
        ets_data_handler=None,
        requires_external_software=True,
    )
    plugins = device_plugins(_device(extension, required=True))
    assert plugins == DevicePlugins(
        user_interface=True,
        download=True,
        data_handler=False,
        external_software=True,
        download_required=True,
    )
    assert plugins.any


def test_program_device_refuses_a_device_that_needs_its_plugin() -> None:
    service = ConnectionService()
    service._xknx = MagicMock()  # pyright: ignore[reportPrivateUsage]
    service.set_logger(MagicMock())
    device = _device(None, required=True)
    assert service.program_device(device) is None
    assert service.busy_operation is None


def test_program_device_without_plugin_after_confirmation() -> None:
    service = ConnectionService()
    service._xknx = MagicMock()  # pyright: ignore[reportPrivateUsage]
    log = MagicMock()
    service.set_logger(log)
    device = _device(None, required=True)
    device.app.program.id = "M-0083_A-0154-40-0F69"
    # No event loop runs here, so the download itself is not started.
    service.program_device(device, without_plugin=True)
    log.warning.assert_any_call(
        "Programming without the manufacturer's plugin, as confirmed",
        device="Dev",
        shown=LOG_ONLY,
    )
    log.error.assert_not_called()


def test_catalog_reads_the_hardware_flag() -> None:
    catalog = cast(Any, object.__new__(CatalogService))
    catalog._io_lock = threading.RLock()
    catalog._facts = {}
    catalog._service = MagicMock()
    catalog._service.get_hardware.return_value = SimpleNamespace(
        no_download_without_plugin=True, is_ip_enabled=False
    )
    assert catalog.requires_download_plugin("M-0083_H-89-1_HP-0057-10-DCE9")
    catalog._service.get_hardware.assert_called_once_with("M-0083_H-89-1")
    catalog._service.get_hardware.return_value = None
    catalog._facts.clear()
    assert not catalog.requires_download_plugin("M-0083_H-89-1_HP-0057-10-DCE9")


_MANIFEST = """<?xml version="1.0" encoding="utf-8" ?>
<Knxapp AppId="M0083-A0158" AddInAssembly="Mdt-DaliDCAPlus.dll">
  <DisplayNames><DisplayName LanguageId="en-US" Name="SCN-DA641(2).04" /></DisplayNames>
  <DeviceConfiguration>
    <ApplicationProgram Id="M-0083_A-0154-40-0000" />
    <ApplicationProgram Id="M-0083_A-0155-40-0000" />
  </DeviceConfiguration>
</Knxapp>
"""


def _etsapp(manifest: str, assembly: bytes = b"MZ") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        package.writestr("AddInManifest.xml", manifest)
        package.writestr("Mdt-DaliDCAPlus.dll", assembly)
    return buffer.getvalue()


def _add_in_assembly(**named: str) -> bytes:
    """An assembly whose app class carries ``[AddIn("SCN-DA641(2).04", **named)]``."""
    builder = AssemblyBuilder(name="Mdt-DaliDCAPlus", version=(1, 0, 0, 0))
    app = builder.type_def("Dca.App", "System.Object")
    constructor = builder.member_ref(
        "System.AddIn.AddInAttribute", ".ctor", signature(VOID, STRING)
    )
    blob = b"\x01\x00" + serialized("SCN-DA641(2).04")
    blob += len(named).to_bytes(2, "little")
    for name, value in named.items():
        blob += b"\x54\x0e" + serialized(name) + serialized(value)
    builder.attribute(app, constructor, blob)
    return builder.build()


def test_configuration_app_tells_the_version_and_publisher_of_its_add_in() -> None:
    assembly = _add_in_assembly(Publisher="MDT technologies GmbH", Version="4.0.0.0")
    (app,) = configuration_apps({"a.etsapp": _etsapp(_MANIFEST, assembly)})
    # The add-in's own version, not the assembly's 1.0.0.0.
    assert (app.version, app.manufacturer) == ("4.0.0.0", "MDT technologies GmbH")
    (app,) = configuration_apps({"a.etsapp": _etsapp(_MANIFEST, _add_in_assembly())})
    assert (app.version, app.manufacturer) == ("", "M0083")


@pytest.mark.parametrize(
    ("assembly", "logged"),
    [
        (b"MZ", "Could not read the AddIn attribute of Mdt-DaliDCAPlus.dll"),
        (AssemblyBuilder(name="Mdt-DaliDCAPlus").build(), "has no AddIn attribute"),
    ],
)
def test_configuration_app_without_a_readable_add_in_is_still_offered(
    assembly: bytes, logged: str, caplog: pytest.LogCaptureFixture
) -> None:
    (app,) = configuration_apps({"a.etsapp": _etsapp(_MANIFEST, assembly)})
    assert (app.app_id, app.version, app.manufacturer) == ("M0083-A0158", "", "M0083")
    assert logged in caplog.text


def test_configuration_apps_from_embedded_packages() -> None:
    files = {
        "UserFiles/M0083-A0158.etsapp": _etsapp(_MANIFEST),
        "UserFiles/plan.pdf": b"%PDF",
        "UserFiles/broken.etsapp": b"not a zip",
    }
    (app,) = configuration_apps(files)
    assert (app.app_id, app.name) == ("M0083-A0158", "SCN-DA641(2).04")
    assert app.applies_to("M-0083_A-0154-40-0F69-O00EF")
    assert app.applies_to("M-0083_A-0155-40-1234")
    assert not app.applies_to("M-0083_A-0154-41-0F69")
    assert not app.applies_to("M-0083_A-01540-40-0F69")


def test_parameters_in_the_manufacturer_plugin() -> None:
    # A UI-only plugin writes to the standard parameter DOM; its parameters are still editable
    # here and reach the device through a normal download.
    ui_only = SimpleNamespace(
        ets_ui_plugin="{9CB4A7CC-C8E0-4C8A-9312-2AFA954E19F5}",
        ets_download_plugin=None,
        ets_data_handler=None,
        requires_external_software=False,
    )
    assert not parameters_in_plugin(_device(ui_only))
    assert not parameters_in_plugin(_device(None))
    # A plugin with a dialog that also writes the device itself keeps the values to itself (the
    # Busch-Jaeger 6108); so does a data handler, and hardware that refuses a plain download.
    assert parameters_in_plugin(_device(_download_plugin(dialog=True)))
    assert parameters_in_plugin(
        _device(_download_plugin(download=False, data_handler=True))
    )
    assert parameters_in_plugin(_device(None, required=True))


def test_a_plugin_that_only_downloads_leaves_the_parameters_on_the_standard_pages() -> (
    None
):
    """A plugin that only programs the device (Merten ARGUS 6306xx) has no dialog: ETS edits the
    parameters on the standard pages, and they have memory locations a download writes."""
    assert not parameters_in_plugin(_device(_download_plugin()))
    # Also for data converted from before ETS4, as the ARGUS': the locations decide.
    converted = _device(_download_plugin(), converted=True)
    assert not parameters_in_plugin(converted)
    # Programming it still needs the confirmation: the plugin writes more than the parameters.
    assert download_needs_plugin_confirmation(converted)


def test_a_download_plugin_without_stored_parameters_keeps_them() -> None:
    """A plugin that builds the whole image itself (Ingenium): a download here would not carry
    an edited value to the device."""
    assert parameters_in_plugin(_device(_download_plugin(), stored=False))


def test_a_download_plugin_on_hardware_that_needs_it_keeps_the_parameters() -> None:
    assert parameters_in_plugin(_device(_download_plugin(), required=True))


def test_a_dialog_the_editor_has_pages_for_still_keeps_the_parameters() -> None:
    """Native pages (Gira DALI gateways) switch off the note on the dialog, not the plugin."""
    device = _device(_download_plugin(dialog=True))
    device.app.id = "M-0008_A-C020-13-ABCD"
    assert not device_plugins(device).user_interface
    assert parameters_in_plugin(device)


def test_the_reason_to_confirm_a_download_without_the_plugin() -> None:
    assert (
        plugin_confirmation(_device(None, required=True)) is PluginConfirmation.HARDWARE
    )
    # Only the plugin has the configuration: Busch-Jaeger 6108, Ingenium.
    in_plugin = (
        _device(
            _download_plugin(data_handler=True, dialog=True),
            converted=True,
            stored=False,
        ),
        _device(_download_plugin(), stored=False),
        _device(_download_plugin(), converted=True, required=True),
    )
    for device in in_plugin:
        assert plugin_confirmation(device) is PluginConfirmation.CONFIGURATION
    # The parameters are written, but the plugin may write more: Merten ARGUS 6306xx.
    argus = _device(_download_plugin(), converted=True)
    assert plugin_confirmation(argus) is PluginConfirmation.INCOMPLETE


def _download_plugin(
    download: bool = True, data_handler: bool = False, dialog: bool = False
) -> SimpleNamespace:
    return SimpleNamespace(
        ets_ui_plugin="{C}" if dialog else None,
        ets_download_plugin="{A}" if download else None,
        ets_data_handler="{B}" if data_handler else None,
        requires_external_software=False,
    )


def test_download_overwrites_plugin_config_only_for_converted_plugin_device() -> None:
    # The 6108 case: a download/data-handler plugin AND ConvertedFromPreEts4Data -> the standard
    # download would overwrite the plugin-owned config.
    assert download_overwrites_plugin_config(
        _device(_download_plugin(), converted=True)
    )
    assert download_overwrites_plugin_config(
        _device(_download_plugin(download=False, data_handler=True), converted=True)
    )
    # A converted app without a writing plugin, or a plugin app that is not converted, is fine.
    assert not download_overwrites_plugin_config(_device(None, converted=True))
    assert not download_overwrites_plugin_config(
        _device(_download_plugin(), converted=False)
    )
    # A UI-only plugin writes the standard DOM, so even when converted it is not overwritten.
    ui_only = SimpleNamespace(
        ets_ui_plugin="{X}",
        ets_download_plugin=None,
        ets_data_handler=None,
        requires_external_software=False,
    )
    assert not download_overwrites_plugin_config(_device(ui_only, converted=True))


def test_download_needs_plugin_confirmation_covers_both_cases() -> None:
    # Hardware flag OR the overwrite case both require confirmation.
    assert download_needs_plugin_confirmation(_device(None, required=True))
    assert download_needs_plugin_confirmation(
        _device(_download_plugin(), converted=True)
    )
    # Neither: a plain device, or a non-converted download-plugin device (e.g. BJ 6131/31).
    assert not download_needs_plugin_confirmation(_device(None))
    assert not download_needs_plugin_confirmation(
        _device(_download_plugin(), converted=False)
    )


def test_program_device_refuses_converted_plugin_device_without_confirmation() -> None:
    service = ConnectionService()
    service._xknx = MagicMock()  # pyright: ignore[reportPrivateUsage]
    log = MagicMock()
    service.set_logger(log)
    device = _device(_download_plugin(), converted=True)  # hardware flag NOT set
    assert service.program_device(device) is None
    assert service.busy_operation is None
    log.error.assert_any_call(
        "Device must be programmed with the manufacturer's plugin", device="Dev"
    )


def test_download_overwrites_plugin_config_without_stored_parameters() -> None:
    """A download plugin that builds the whole image itself (Ingenium): no parameter has a memory
    or property location, so the standard download carries no configuration and overwrites the
    plugin's, as for a converted application."""
    assert download_overwrites_plugin_config(_device(_download_plugin(), stored=False))
    assert download_needs_plugin_confirmation(_device(_download_plugin(), stored=False))
    # Without a writing plugin, nothing is overwritten.
    assert not download_overwrites_plugin_config(_device(None, stored=False))


def test_a_stored_parameter_of_a_module_counts() -> None:
    """A parameter with a location in a module (or a submodule of one) is written by the
    standard download too."""
    device = _device(_download_plugin(), stored=False)
    memory = SimpleNamespace(choice=SimpleNamespace(code_segment="AS-1"))
    submodule = SimpleNamespace(
        static=SimpleNamespace(parameters=SimpleNamespace(choice=[memory])),
        sub_module_defs=None,
    )
    module = SimpleNamespace(
        static=SimpleNamespace(parameters=SimpleNamespace(choice=[])),
        sub_module_defs=SimpleNamespace(module_def=[submodule]),
    )
    device.app.program.module_defs = SimpleNamespace(module_def=[module])
    assert not download_overwrites_plugin_config(device)


def test_configuration_package_keeps_oem_restriction_and_metadata() -> None:
    filename = "UserFiles/demo.etsapp"
    data = _etsapp(
        '<Knxapp AppId="M00FA-A0001">'
        '<DeviceConfiguration><ApplicationProgram Id="M-00FA_A-0001-01-0000-O00EF"/>'
        "</DeviceConfiguration></Knxapp>"
    )
    (app,) = configuration_apps({filename: data})
    assert (app.filename, app.data, app.manufacturer) == (filename, data, "M00FA")
    assert app.applies_to("M-00FA_A-0001-01-0123-O00EF")
    assert not app.applies_to("M-00FA_A-0001-01-0123-O00AB")
    assert not app.applies_to("M-00FA_A-0001-01-0123")
