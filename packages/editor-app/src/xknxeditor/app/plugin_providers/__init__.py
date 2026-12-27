"""Registered native configuration providers selected by shared plugin mappings."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, cast, runtime_checkable

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugin_params import PluginSectionView
    from xknxeditor.download import DeviceProgrammer
    from xknxeditor.download.image import GroupCommunication
    from xknxeditor.download.prepared import PreparedDownload
    from xknxeditor.download.project_data import GroupObjectLink
    from xknxeditor.download.scope import DownloadScope
    from xknxeditor.prod import MasterData
    from xknxeditor.recover.native import ParameterReadResult
    from xknxeditor.recover.parameters import ParameterDecoder


@dataclass(frozen=True)
class NativeObject:
    key: str
    reference: str
    size: str
    dpt: str
    flags: Mapping[str, bool]
    priority: str = "Low"
    default_priority: str = "Low"
    # Group links the configuration itself holds: (raw group address, sending). Applying the
    # configuration adds those the object lacks; the group addresses must be in the project.
    links: tuple[tuple[int, bool], ...] = ()
    # The object's text the configuration gives it, empty to keep the application's.
    text: str = ""


@dataclass(frozen=True)
class NativeConfiguration:
    data: bytes
    parameters: Mapping[str, str]
    objects: tuple[NativeObject, ...]
    source_objects: tuple[NativeObject, ...] | None = None
    binary_data: Mapping[str, bytes] = field(default_factory=dict[str, bytes])
    replace_links: bool = False
    preserve_project_flags: bool = False
    # Applied even when the data stays the same, e.g. a reset that clears the links.
    forced: bool = False


@dataclass(frozen=True)
class PluginCapabilities:
    configured: bool
    supported: bool
    preflight: bool
    programming_error: str | None
    reason: str = ""
    importable_blob: str | None = None
    stored_configuration: bool = False
    readable: bool = False
    download_scopes: tuple[DownloadScope, ...] = ()
    project_file_extension: str = ""
    product_data_import: bool = False
    product_data_url: str = ""
    product_data_folder_hint: str = ""
    # What to import as product data, when not the manufacturer's tool.
    product_data_hint: str = ""
    # The file dialog's filter for the product data: (name, patterns).
    product_data_filter: tuple[str, str] = ("ZIP / EXE / DLL", "*.zip *.exe *.dll")
    compiled_file_extension: str = ""
    # Import Project… also takes a compiled image and reconstructs the configuration from it.
    compiled_file_import: bool = False
    # Import Project… can leave out the links of the file (the data then holds none).
    import_without_links: bool = False
    action_editor: bool = False
    project_file_export: bool = True
    plugin_config_files: bool = True


class PluginConfirmation(ValueError):
    """The plug-in asks ``question`` before a change; ``edit`` is the native action (see
    ``NativeActionProvider``) that makes the change once confirmed, ``index`` its position
    in the edits that were sent (none of them is made)."""

    def __init__(self, question: str, edit: Mapping[str, Any], index: int = 0) -> None:
        super().__init__(question)
        self.question = question
        self.edit = dict(edit)
        self.index = index


class NativeActionProvider(Protocol):
    def edit_actions(
        self, device: Device, edits: Sequence[Mapping[str, Any]]
    ) -> NativeConfiguration: ...


class NativeGroupProvider(Protocol):
    def update_groups(
        self,
        device: Device,
        changes: Mapping[int, tuple[int, str] | None],
        *,
        other: bool = False,
    ) -> bytes | None:
        """The data with raw group addresses renumbered and renamed (``changes``: the new
        address and name by the old address) or removed (None); None when it has none of them.
        ``other``: the new ones are other group addresses, not the same ones with another
        number, so what the data tells of the old ones does not hold for them."""
        ...


class NativeExportValidator(Protocol):
    def validate_binary_export(self, data: bytes) -> None: ...


class NativeObjectEditValidator(Protocol):
    def validate_object_edit(self, device: Device, changes: Mapping[str, Any]) -> None:
        """Raise ``ValueError`` when the configuration cannot take ``changes`` (the new values
        by field of the group object in the project)."""
        ...


@runtime_checkable
class SendingAddressProvider(Protocol):
    def decides_sending(self, device: Device, com_object_ref: str) -> bool:
        """Whether the configuration, not the project, decides on which address the group
        object sends."""
        ...


@runtime_checkable
class StatusSectionProvider(Protocol):
    def status_section(
        self, device: Device, links: Sequence[GroupObjectLink]
    ) -> PluginSectionView | None:
        """A read-only section shown after the configuration, computed with the device's
        group links in the project."""
        ...


@runtime_checkable
class LinkedEditProvider(Protocol):
    """A provider whose edits need the device's group links in the project (its data does
    not hold them, or not up to date)."""

    def edit_linked(
        self,
        device: Device,
        ref_id: str,
        value: str,
        links: Sequence[GroupObjectLink],
    ) -> NativeConfiguration: ...

    def edit_linked_actions(
        self,
        device: Device,
        edits: Sequence[Mapping[str, Any]],
        links: Sequence[GroupObjectLink],
    ) -> NativeConfiguration: ...


@runtime_checkable
class CopyProvider(Protocol):
    def data_for(self, device: Device, data: bytes) -> tuple[bytes, Mapping[str, str]]:
        """The configuration ``data`` of another device of the same application for ``device``,
        with the parameters that go with it: without what is that other device's own (its id,
        what was downloaded into it). Raises ``ValueError`` when it cannot be copied."""
        ...


@runtime_checkable
class ObjectDefaultsProvider(Protocol):
    """A provider whose configuration also holds what the user changed on the group objects."""

    def object_defaults(self, device: Device) -> tuple[NativeObject, ...]:
        """The group objects as the plug-in itself gives them for the configuration, each with
        the reference it is stored under."""
        ...


@runtime_checkable
class CompiledImageProvider(Protocol):
    def export_image(
        self, device: Device, communication: GroupCommunication | None
    ) -> bytes: ...


@runtime_checkable
class ProjectFileProvider(Protocol):
    def import_project(self, device: Device, data: bytes) -> NativeConfiguration: ...
    def export_project(
        self,
        device: Device,
        *,
        require_readable: bool = False,
        links: Sequence[GroupObjectLink] = (),
    ) -> bytes: ...
    def product_data_status(self) -> list[dict[str, Any]]: ...
    def import_product_data(
        self,
        paths: tuple[str, ...],
        progress: Callable[[int, int], None] | None = None,
    ) -> list[dict[str, Any]]:
        """Import product data from ``paths``; ``progress`` gets (done, total) from the
        importing thread."""
        ...


class PluginProvider(Protocol):
    id: str
    blob_name: str
    parameter_prefix: str

    def capabilities(self, device: Device) -> PluginCapabilities: ...
    def setup(self, device: Device) -> NativeConfiguration: ...
    def read(self, device: Device) -> NativeConfiguration: ...
    def decode(self, device: Device, data: bytes) -> NativeConfiguration: ...
    def edit(self, device: Device, ref_id: str, value: str) -> NativeConfiguration: ...
    def export(self, device: Device) -> bytes: ...
    def serialize(
        self,
        device: Device,
        config: NativeConfiguration,
        objects: tuple[NativeObject, ...],
    ) -> NativeConfiguration: ...
    def sections(self, device: Device) -> list[PluginSectionView]: ...
    def install_view(self, device: Device) -> None: ...
    def prepare(
        self, device: Device, communication: GroupCommunication | None
    ) -> PreparedDownload: ...


def compatible_dpt(expected: str, actual: str | None) -> bool:
    from xknxeditor.proj.core.dpt import normalize_datapoint_type

    if not actual or not expected:
        return True
    left = normalize_datapoint_type(expected)
    right = normalize_datapoint_type(actual)
    if left == right:
        return True
    if left is None or right is None:
        return False
    return left.split("-")[1] == right.split("-")[1] and (
        left.startswith("DPT-") or right.startswith("DPT-")
    )


def providers() -> tuple[PluginProvider, ...]:
    from xknxeditor.app.plugin_providers.busch_jaeger_rcp import PROVIDER as RCP
    from xknxeditor.app.plugin_providers.gira_lkext import PROVIDER as LKEXT
    from xknxeditor.app.plugin_providers.powertool import PROVIDER
    from xknxeditor.app.plugin_providers.siemens_generic import PROVIDER as SIEMENS

    return (PROVIDER, SIEMENS, RCP, LKEXT)


def provider_named(name: str) -> PluginProvider:
    for provider in providers():
        if provider.id == name:
            return provider
    raise ValueError(f"Configuration provider {name!r} is unavailable")


def native_blob_names() -> frozenset[str]:
    return frozenset(
        p.blob_name
        for p in providers()
        # Other ELKA plug-ins keep their data under the SmartSensor's name too.
        if p.blob_name not in ("BLOB_STRING", "SystemBDownload", "244_Info")
    )


def provider_for(device: Device) -> PluginProvider | None:
    from xknxeditor.app.plugin_params import mapping_for_device

    mapping = mapping_for_device(device)
    if mapping is not None and mapping.provider:
        return provider_named(mapping.provider)
    if any(r.name in native_blob_names() for r in getattr(device, "binary_data", ())):
        raise ValueError("Native configuration has no matching product provider")
    return None


class DeviceReader(Protocol):
    """A provider that reads its configuration back from a device (see the recovery).

    ``read_device`` reads off the device what a device of ``device``'s product (its
    application and product data; nothing else of it is used) keeps of the configuration.
    ``keeps_object_flags``: whether the configuration holds the group object flags, else
    they are set from the device's tables like any device's."""

    keeps_object_flags: bool

    async def read_device(self, programmer: Any, device: Device) -> object: ...
    def recover(self, device: Device, image: object) -> NativeConfiguration: ...
    def slot_references(self, device: Device) -> dict[int, str]: ...


@dataclass(frozen=True)
class ParameterReader:
    """Supplement ordinary recovery with property tables and their parameter decoder."""

    read: Callable[[DeviceProgrammer], Awaitable[ParameterReadResult]]
    decoder: ParameterDecoder

    async def read_device(
        self, programmer: DeviceProgrammer, device: Device
    ) -> ParameterReadResult:
        return await self.read(programmer)


def device_reader(application: object) -> DeviceReader | ParameterReader | None:
    """The provider of a device of ``application`` that reads its configuration back from
    the device; None for an application without one."""
    from functools import partial
    from types import SimpleNamespace

    from xknxeditor.dali.profiles import gira_gateway_profile

    if (profile := gira_gateway_profile(getattr(application, "id", None))) is not None:
        from xknxeditor.app.plugin_providers.gira_gateway_recovery import decode, read

        return ParameterReader(partial(read, profile=profile), decode)

    try:
        provider = provider_for(
            cast("Device", SimpleNamespace(app=application, binary_data=()))
        )
    except ValueError:
        return None
    if provider is None or not hasattr(provider, "read_device"):
        return None
    return cast(DeviceReader, provider)


def fixed_priority(device: Device) -> str | None:
    """The priority every group object of ``device`` gets, whatever the project has: that of a
    provider whose configuration holds none (its ``fixed_priority``); else None."""
    try:
        return getattr(provider_for(device), "fixed_priority", None)
    except ValueError:
        return None


def require_provider(device: Device) -> PluginProvider:
    provider = provider_for(device)
    if provider is None:
        raise ValueError("Device has no native configuration provider")
    return provider


def handles_parameter(device: Device, ref_id: str) -> bool:
    provider = provider_for(device)
    return provider is not None and ref_id.startswith(provider.parameter_prefix)


def programming_error(device: Device) -> str | None:
    try:
        provider = provider_for(device)
        return provider.capabilities(device).programming_error if provider else None
    except ValueError as exc:
        return str(exc)


def install_view(device: Device) -> None:
    if not any(
        r.name in native_blob_names() or r.name == "BLOB_STRING"
        for r in device.binary_data
    ):
        return
    try:
        provider = provider_for(device)
        if provider is not None:
            provider.install_view(device)
    except ValueError as exc:
        device.native_objects = []
        device.native_modules = []
        device.com_objects = []
        device.native_error = str(exc)


def apply_stored_object_dpts(device: Device) -> None:
    if any(r.name == "PT2EtsPlugin" for r in device.binary_data):
        from xknxeditor.app.plugin_providers.powertool import (
            apply_stored_object_dpts as apply_powertool_dpts,
        )

        apply_powertool_dpts(device)


def prepared_for(
    device: Device,
    communication: GroupCommunication | None = None,
    *,
    programming_exception: type[Exception] | None = None,
) -> PreparedDownload | None:
    """Prepare from one capability check. A programming request also checks write eligibility."""
    try:
        provider = provider_for(device)
        if provider is None:
            return None
        # These providers validate their configuration and write profile while building the
        # image. Calling capabilities first would parse and compile the same input again.
        if getattr(provider, "preparation_validates_configuration", False):
            return provider.prepare(device, communication)
        capabilities = provider.capabilities(device)
    except ValueError as exc:
        if programming_exception is not None:
            raise programming_exception(str(exc)) from exc
        raise
    if programming_exception is not None and capabilities.programming_error:
        raise programming_exception(capabilities.programming_error)
    if not capabilities.preflight:
        raise ValueError(capabilities.reason or "Native preflight is unavailable")
    return provider.prepare(device, communication)


def preview(
    device: Device, prepared: PreparedDownload, master: MasterData | None = None
) -> dict[str, Any]:
    from dataclasses import fields, is_dataclass
    from enum import Enum

    from xknxeditor.download.download import prepared_controls

    assert device.app is not None
    secondary = device.second_application() if device.second_application else None
    controls = prepared_controls(device.app, prepared, master, secondary)

    def json_value(value: Any) -> Any:
        if isinstance(value, bytes):
            return value.hex()
        if isinstance(value, Enum):
            return value.value
        if isinstance(value, (list, tuple)):
            return [json_value(v) for v in cast(list[Any], value)]
        if is_dataclass(value) and not isinstance(value, type):
            # A routine run on the device shows as its type and name.
            return {
                "type": type(value).__name__,
                **{
                    f.name: json_value(getattr(value, f.name))
                    for f in fields(value)
                    if not callable(getattr(value, f.name))
                },
            }
        return value

    return {
        "memory": [
            {"address": s.address, "data": s.data.hex(), "mask": (s.mask or b"").hex()}
            for s in prepared.image.segments
        ],
        "resources": [
            {
                "object_index": s.object_index,
                "size": len(s.memory.data),
                "allocation_size": prepared.image.allocation_sizes.get(
                    s.object_index, len(s.memory.data)
                ),
                "data": s.memory.data.hex(),
                "mask": (s.memory.mask or b"").hex(),
            }
            for s in prepared.image.application_segments
        ]
        + [
            {
                "object_index": index,
                "address": address,
                "size": prepared.resource_sizes[index],
                "allocation_size": prepared.image.allocation_sizes.get(
                    index, prepared.resource_sizes[index]
                ),
                "data": segment.data.hex(),
                "mask": (segment.mask or b"").hex(),
            }
            for index, address in prepared.absolute_resources.items()
            for segment in prepared.image.segments
            if segment.address == address
        ],
        "properties": [
            {"object_index": p.object_index, "pid": p.property_id, "data": p.data.hex()}
            for p in prepared.image.properties
        ],
        "controls": [json_value(c) for c in controls],
        "allowed_scopes": [s.value for s in prepared.allowed_scopes],
        "programming_allowed": prepared.programming_allowed,
        "reason": prepared.programming_reason,
        "capacity_verified": False,
        "domain_address": prepared.domain_address,
    }
