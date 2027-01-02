"""Manufacturer plugins requested by a product."""

from __future__ import annotations

import hashlib
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import TYPE_CHECKING

from xknxeditor.app.native_pages import native_pages

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugin_providers import PluginCapabilities


# An application program id without its hash: manufacturer, number and version.
_APPLICATION = re.compile(
    r"(M-[0-9A-F]{4}_A-[0-9A-F]{4}-[0-9A-F]{2})-[0-9A-F]{4}(-O[0-9A-F]{4})?"
)


@dataclass(frozen=True, slots=True)
class ConfigurationApp:
    """A device configuration app, from the manifest of an ``.etsapp`` package."""

    app_id: str
    name: str
    applications: tuple[str, ...]
    version: str = ""
    filename: str = ""
    data: bytes = field(default=b"", repr=False)
    manufacturer: str = ""
    sha256: str = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "sha256", hashlib.sha256(self.data).hexdigest())

    def applies_to(self, application_id: str) -> bool:
        found = _APPLICATION.fullmatch(application_id)
        return found is not None and any(
            (wanted := _APPLICATION.fullmatch(request))
            and wanted[1] == found[1]
            and wanted[2] in (None, found[2])
            for request in self.applications
        )


def configuration_apps(files: Mapping[str, bytes]) -> list[ConfigurationApp]:
    """The device configuration apps among a project's files (``*.etsapp`` packages)."""
    apps: list[ConfigurationApp] = []
    for name, data in files.items():
        if not name.lower().endswith(".etsapp"):
            continue
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as package:
                manifests = [
                    n for n in package.namelist() if n.casefold() == "addinmanifest.xml"
                ]
                if len(manifests) != 1:
                    continue
                root = ET.fromstring(package.read(manifests[0]))
        except (zipfile.BadZipFile, KeyError, RuntimeError, ET.ParseError):
            continue
        declaration = root.find("{*}DeviceConfiguration")
        if declaration is None:
            continue
        applications = tuple(
            match.group(0)
            for element in declaration.findall("{*}ApplicationProgram")
            if (match := _APPLICATION.fullmatch(element.get("Id", "")))
        )
        if not applications:
            continue
        display = root.find("{*}DisplayNames/{*}DisplayName")
        app_id = root.get("AppId", "")
        apps.append(
            ConfigurationApp(
                app_id=app_id,
                name=display.get("Name", app_id) if display is not None else app_id,
                applications=applications,
                filename=name,
                data=data,
                version=root.get("Version", ""),
                manufacturer=root.get("Manufacturer", app_id.partition("-")[0]),
            )
        )
    return apps


@dataclass(frozen=True, slots=True)
class DevicePlugins:
    """The plugins of a device: from its application's static ``Extension`` and its hardware."""

    user_interface: bool = False
    download: bool = False
    data_handler: bool = False
    external_software: bool = False
    # The hardware's NoDownloadWithoutPlugin: the device must not be programmed without the plugin.
    download_required: bool = False
    # Name of a device configuration app the project carries for the device's application.
    configuration_app: str | None = None

    @property
    def any(self) -> bool:
        return (
            self.user_interface
            or self.download
            or self.data_handler
            or self.external_software
            or self.download_required
            or self.configuration_app is not None
        )


def parameters_in_plugin(device: Device) -> bool:
    """Whether `device`'s parameters are set in the manufacturer's plugin and not on the standard
    pages, so that a value edited here would not reach the device.

    A plugin that only shows a dialog writes to the standard parameters, which can be edited here
    and reach the device with a normal download. A plugin that only programs the device (as for
    the Merten ARGUS 6306xx) has no dialog: the parameters are edited on the standard pages in ETS
    too, and a normal download writes those with a memory or property location. A plugin that does
    both, a data handler, or hardware that refuses a download without its plugin keeps the values
    out of the standard pages.

    One location is enough to tell a product whose plugin builds the whole image itself: there no
    parameter has any, while every product has some without one (e.g. selectors, captions)."""
    plugins = device_plugins(device)
    if plugins.data_handler or plugins.download_required:
        return True
    if not plugins.download:
        return False
    program = device.app.program if device.app is not None else None
    extension = getattr(getattr(program, "static", None), "extension", None)
    # Not plugins.user_interface: that is off for a dialog the editor shows pages of its own for.
    dialog = bool(getattr(extension, "ets_ui_plugin", None))
    return dialog or not _parameters_stored(program)


def download_overwrites_plugin_config(device: Device) -> bool:
    """Whether a standard download could overwrite configuration that lives only in the
    manufacturer's plugin, destroying the device's settings.

    True for an application with a download or data-handler plugin that was converted from the
    pre-ETS4 format (``ConvertedFromPreEts4Data``), where the parameters usually have no memory or
    property location, or without a parameter that has one. The standard download
    then carries no real configuration, yet its load procedures still rewrite the memory the
    plugin owns (e.g. the Busch-Jaeger 6108 writes the application segment with zeros, an
    Ingenium device the application id and its tables). Unlike the hardware's
    ``NoDownloadWithoutPlugin`` flag, the product data does not mark this, so the download would
    otherwise run unannounced."""
    app = getattr(device, "app", None)
    program = app.program if app is not None else None
    if program is None:
        return False
    plugins = device_plugins(device)
    if not (plugins.download or plugins.data_handler):
        return False
    # An application whose parameters all have no memory or property location is the same case
    # without the flag (e.g. Ingenium's, whose download plugin builds the whole image itself).
    return bool(
        getattr(program, "converted_from_pre_ets4_data", False)
    ) or not _parameters_stored(program)


class PluginConfirmation(Enum):
    """Why a standard download must be confirmed (see ``download_needs_plugin_confirmation``)."""

    # The hardware must only be programmed with the plugin (NoDownloadWithoutPlugin).
    HARDWARE = auto()
    # The configuration is only in the plugin: the download would overwrite it.
    CONFIGURATION = auto()
    # The download writes the parameters, but the plugin may write more, e.g. the program itself
    # (Merten ARGUS 6306xx).
    INCOMPLETE = auto()


def plugin_confirmation(device: Device) -> PluginConfirmation:
    """Why a standard download of `device`, which needs one, must be confirmed."""
    if not download_overwrites_plugin_config(device):
        return PluginConfirmation.HARDWARE
    if parameters_in_plugin(device):
        return PluginConfirmation.CONFIGURATION
    return PluginConfirmation.INCOMPLETE


def _parameters_stored(program: object) -> bool:
    """Whether a parameter or union of ``program`` (also of its modules) has a memory or
    property location, so that the standard download writes it."""
    statics: list[object] = [getattr(program, "static", None)]
    modules = list(
        getattr(getattr(program, "module_defs", None), "module_def", None) or ()
    )
    while modules:
        module = modules.pop()
        statics.append(getattr(module, "static", None))
        sub = getattr(getattr(module, "sub_module_defs", None), "module_def", None)
        modules.extend(sub or ())
    for static in statics:
        parameters = getattr(static, "parameters", None)
        for item in getattr(parameters, "choice", None) or ():
            # A parameter's (or a union's) choice is its location.
            if getattr(item, "choice", None) is not None:
                return True
    return False


def download_needs_plugin_confirmation(
    device: Device,
    *,
    read_capabilities: Callable[[Device], PluginCapabilities | None] | None = None,
) -> bool:
    """Whether a standard download must be confirmed; ``plugin_confirmation`` says why."""
    if read_capabilities is None:
        from xknxeditor.app.plugin_providers import provider_for

        provider = provider_for(device)
        capabilities = provider.capabilities(device) if provider is not None else None
    else:
        capabilities = read_capabilities(device)
    if (
        capabilities is not None
        and capabilities.preflight
        and capabilities.programming_error is None
    ):
        return False
    return device.download_plugin_required or download_overwrites_plugin_config(device)


def device_plugins(device: Device) -> DevicePlugins:
    """The manufacturer plugins `device`'s product data names."""
    program = device.app.program if device.app is not None else None
    static = getattr(program, "static", None)
    extension = getattr(static, "extension", None)
    return DevicePlugins(
        user_interface=bool(getattr(extension, "ets_ui_plugin", None))
        and native_pages(getattr(device.app, "id", None)) is None,
        download=bool(getattr(extension, "ets_download_plugin", None)),
        data_handler=bool(getattr(extension, "ets_data_handler", None)),
        external_software=bool(getattr(extension, "requires_external_software", False)),
        download_required=device.download_plugin_required,
        configuration_app=device.configuration_app,
    )
