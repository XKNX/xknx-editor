"""Native push-button object view and complete-image preparation."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from xknx.exceptions import CouldNotParseAddress
from xknx.telegram import IndividualAddress

from xknxeditor.app.device import ComObject, ComObjectFlags
from xknxeditor.app.device_channels import ComObjectModule
from xknxeditor.app.dpt import lookup_or_make_dpt
from xknxeditor.download.scope import DownloadScope
from xknxeditor.download.tables import com_object_flag_byte, priority_from_bits
from xknxeditor.namespaces.intermediate import Enable
from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer
from xknxeditor.vendor.powertool import (
    BLOB_NAME,
    Association,
    HostProfile,
)
from xknxeditor.vendor.powertool.binding import SIZE_TEXT, bind_catalog
from xknxeditor.vendor.powertool.native import (
    Configuration,
    channel_labels,
    default,
    edit_native,
    for_product,
    profile,
    rebase,
)
from xknxeditor.vendor.powertool.native import (
    compile_native as compile_image,
)
from xknxeditor.vendor.powertool.native import (
    dump as to_json_bytes,
)
from xknxeditor.vendor.powertool.native import (
    from_original as config_from_project_blob,
)
from xknxeditor.vendor.powertool.native import (
    load as from_json_bytes,
)
from xknxeditor.vendor.powertool.native import (
    product_profile as profile_for,
)
from xknxeditor.vendor.powertool.prepare import prepare_image, product_parameters
from xknxeditor.vendor.powertool.project_blob import (
    PLUGIN_BLOB_NAME,
    read_project_blob,
)
from xknxeditor.vendor.powertool.project_writer import write_project_blob
from xknxeditor.vendor.powertool.recover import (
    DeviceImage,
    MemoryReader,
    read_device_image,
)
from xknxeditor.vendor.powertool.recover import decode as decode_device

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugin_params import PluginSectionView
    from xknxeditor.download.image import GroupCommunication
    from xknxeditor.download.prepared import PreparedDownload
    from xknxeditor.vendor.powertool.codec import CompiledPowerToolImage

from xknxeditor.app.plugin_providers import (
    NativeConfiguration,
    NativeObject,
    PluginCapabilities,
    compatible_dpt,
)

_LOGGER = logging.getLogger("xknxeditor.vendor.powertool")

FLAGS = {
    "communication": 4,
    "read": 8,
    "write": 16,
    "transmit": 64,
    "update": 128,
    "read_on_init": 32,
}


def configuration(device: Device) -> Configuration:
    entries = [r for r in device.binary_data if r.name == BLOB_NAME]
    if not entries:
        originals = [r for r in device.binary_data if r.name == PLUGIN_BLOB_NAME]
        if len(originals) == 1:
            return config_from_project_blob(bytes(originals[0].data))
    if len(entries) != 1:
        raise ValueError("Set up a native PowerTool configuration first")
    return from_json_bytes(bytes(entries[0].data))


def install_view(device: Device) -> None:
    if not any(r.name == BLOB_NAME for r in device.binary_data):
        return
    from xknxeditor.app.languages import plugin_language
    from xknxeditor.vendor.powertool.family import FamilyConfig, schema_for
    from xknxeditor.vendor.powertool.presentation import Presentation

    device.native_objects = []
    device.native_modules = []
    device.native_error = None
    try:
        config = configuration(device)
        assert device.app is not None
        secondary = device.second_application() if device.second_application else None
        config = for_product(config, device.app, secondary)
        compiled = compile_image(config)
        bindings = bind_catalog(device.app, compiled).references
        if dict(config.bindings) != bindings:
            raise ValueError("native object bindings disagree with the product")
        catalog = ApplicationIndexer(device.app.program)
        overrides = {r.ref_id: r for r in device.com_object_instance_refs}
        language = plugin_language()
        presentation = Presentation(
            schema_for(config.profile, config.database_code)["code"]
            if isinstance(config, FamilyConfig)
            else 3,
            language,
        )
        for role in compiled.objects:
            if not role.visible:
                continue
            ref = bindings[role.key]
            override = overrides.get(ref)
            flags = ComObjectFlags(
                **{name: bool(role.flags & bit) for name, bit in FLAGS.items()}
            )
            for name in FLAGS:
                value = getattr(override, name + "_flag", None)
                if value is not None:
                    setattr(flags, name, value.value == "Enabled")
            device.native_objects.append(
                ComObject(
                    id=ref,
                    name=presentation.text(
                        role.key.rsplit("/", 1)[-1]
                        if isinstance(config, FamilyConfig)
                        else presentation.native_node(
                            config.channels[role.channel].function,
                            object_key=role.key.rsplit("/", 1)[-1],
                        ),
                        role.name,
                    ),
                    dpt=lookup_or_make_dpt(role.dpt),
                    flags=flags,
                    number=catalog.com_objects[
                        catalog.com_object_refs[ref].ref_id
                    ].number,
                    object_size=SIZE_TEXT[role.size_code],
                    supported_dpts=[lookup_or_make_dpt(role.dpt)],
                    priority=override.priority.value
                    if override is not None and override.priority is not None
                    else priority_from_bits(role.flags),
                )
            )
        for channel, label in enumerate(channel_labels(config, language)):
            refs = frozenset(
                bindings[o.key]
                for o in compiled.objects
                if o.visible and o.channel == channel
            )
            if refs:
                device.native_modules.append(
                    ComObjectModule(f"channel_{channel}", label, None, refs)
                )
        device.com_objects = device.native_objects
    except ValueError as exc:
        device.native_error = str(exc)
        device.com_objects = []


def apply_stored_object_dpts(device: Device) -> None:
    """Derive default types only for uniquely matched stored object roles."""
    try:
        state = PROVIDER.read(device)
    except ValueError:
        return
    explicit = {
        ref.ref_id for ref in device.com_object_instance_refs if ref.datapoint_type
    }
    objects = {obj.id: obj for obj in device.get_visible_com_objects()}
    for role in state.source_objects or ():
        obj = objects.get(role.reference)
        if (
            obj is None
            or obj.id in explicit
            or obj.object_size != role.size
            or not role.dpt
        ):
            continue
        obj.dpt = lookup_or_make_dpt(role.dpt)
        if obj.dpt not in obj.supported_dpts:
            obj.supported_dpts.append(obj.dpt)


def _stored_objects(
    device: Device, objects: tuple[NativeObject, ...]
) -> tuple[NativeObject, ...]:
    assert device.app is not None
    catalog = ApplicationIndexer(device.app.program)

    def identity(reference: str) -> tuple[int, str] | None:
        ref = catalog.com_object_refs.get(reference)
        if ref is None:
            return None
        obj = catalog.com_objects[ref.ref_id]
        return obj.number, (ref.object_size or obj.object_size).value

    sources: dict[tuple[int, str], list[str]] = {}
    for ref in device.com_object_instance_refs:
        key = identity(ref.ref_id)
        if key is not None:
            sources.setdefault(key, []).append(ref.ref_id)
    matched: list[NativeObject] = []
    for obj in objects:
        key = identity(obj.reference)
        candidates = sources.get(key, []) if key is not None else []
        if len(candidates) != 1:
            continue
        source = next(
            r for r in device.com_object_instance_refs if r.ref_id == candidates[0]
        )
        if source.datapoint_type and any(
            not compatible_dpt(obj.dpt, token) for token in source.datapoint_type
        ):
            continue
        reference = catalog.com_object_refs[source.ref_id]
        base = catalog.com_objects[reference.ref_id]
        flags = {}
        for name in FLAGS:
            value = getattr(source, name + "_flag")
            if value is None:
                value = getattr(reference, name + "_flag")
            if value is None:
                value = getattr(base, name + "_flag")
            flags[name] = value is Enable.ENABLED
        priority = source.priority or reference.priority or base.priority
        matched.append(
            replace(
                obj,
                reference=source.ref_id,
                flags=flags,
                priority=priority.value,
            )
        )
    return tuple(matched)


def _prepare(
    device: Device,
    communication: GroupCommunication | None,
    state: NativeConfiguration,
    config: Configuration,
    compiled: CompiledPowerToolImage,
) -> PreparedDownload:
    assert device.app is not None
    secondary = device.second_application() if device.second_application else None
    sources = state.objects if state.source_objects is None else state.source_objects
    reverse = {obj.reference: obj.key for obj in sources}
    associations: list[Association] = []
    for link in communication.links if communication else ():
        if link.com_object_ref_id not in reverse:
            raise ValueError(
                "Stored group link has no unique compatible native object role"
            )
        associations.append(
            Association(
                reverse[link.com_object_ref_id],
                link.group_address,
                link.sending,
                link.group_speaker,
            )
        )
    native = any(r.name == BLOB_NAME for r in device.binary_data)
    objects = {co.id: co for co in device.get_visible_com_objects()}
    if native:
        flags = {
            role: com_object_flag_byte(
                priority=objects[ref].priority,
                **{name: getattr(objects[ref].flags, name) for name in FLAGS},
            )
            for role, ref in config.bindings.items()
        }
    else:
        flags = {
            obj.key: com_object_flag_byte(priority=obj.priority, **obj.flags)
            for obj in sources
        }
    try:
        individual_address = IndividualAddress(device.individual_address).raw
    except CouldNotParseAddress as exc:
        raise ValueError(
            "Set a valid individual address before preview or preflight"
        ) from exc
    if profile(config) != profile_for(device.app, secondary):
        raise ValueError("Configuration does not match the product")
    parameters = product_parameters(device.app)
    mask = int(str(device.app.facts.mask_version).upper().removeprefix("MV-"), 16)
    if mask == 0x17B0 and (
        communication is None or communication.domain_address is None
    ):
        raise ValueError("Powerline domain address is missing")
    host = HostProfile(
        individual_address=individual_address,
        routing_count=int(parameters["RoutingCount"]),
        retry_count=int(parameters["MaxRetryCount"]),
        rate_time=int(parameters["TelegramRateLimitationTimeBase"]),
        rate_count=int(parameters["TelegramRateLimitationNumber"]),
        mask_version=mask,
        property_order="windows" if mask == 0x07B0 else "mono",
        domain_address=communication.domain_address or 0 if communication else 0,
        repeater_present=communication.repeater_present if communication else False,
    )
    prepared = prepare_image(
        compile_image(config, host, associations, flags),
        secondary_application=secondary,
        application=device.app,
    )
    if _LOGGER.isEnabledFor(logging.DEBUG):
        for obj in compiled.objects:
            effective = flags.get(obj.key, obj.flags)
            if effective != obj.flags:
                _LOGGER.debug(
                    "PowerTool %s: project flags for %s override saved flags %02x -> %02x",
                    device.individual_address,
                    obj.key,
                    obj.flags,
                    effective,
                )
        _LOGGER.debug(
            "PowerTool %s (%s): prepared payload lengths %s, allocation reservations %s",
            device.individual_address,
            device.app.id,
            dict(prepared.resource_sizes),
            dict(prepared.image.allocation_sizes),
        )
    return prepared


class PowerToolProvider:
    id = "powertool"
    blob_name = BLOB_NAME
    parameter_prefix = "powertool:"
    preparation_validates_configuration = True
    # A device read decodes the object flags into the configuration (see ``recover``).
    keeps_object_flags = True
    # The project can leave out a flag that is the application's, not that of the plug-in.
    shows_object_flags = True

    def _variant(self, device: Device) -> str:
        if device.app is None:
            raise ValueError("Device has no application")
        secondary = device.second_application() if device.second_application else None
        return profile_for(device.app, secondary)

    def capabilities(self, device: Device) -> PluginCapabilities:
        native = any(r.name == self.blob_name for r in device.binary_data)
        originals = [r for r in device.binary_data if r.name == PLUGIN_BLOB_NAME]
        stored = bool(originals) and not native
        readable = False
        if stored:
            try:
                if len(originals) != 1:
                    raise ValueError("Duplicate PowerTool project blobs")
                read_project_blob(bytes(originals[0].data))
                readable = True
            except ValueError as exc:
                return PluginCapabilities(
                    True,
                    False,
                    False,
                    str(exc),
                    str(exc),
                    stored_configuration=True,
                )
        configured = native or stored
        try:
            self._variant(device)
        except ValueError as exc:
            return PluginCapabilities(
                configured,
                False,
                False,
                str(exc),
                str(exc),
                stored_configuration=stored,
                readable=readable,
            )
        try:
            self.read(device)
        except ValueError as exc:
            importable = None
            if len(originals) == 1:
                try:
                    self.decode(device, bytes(originals[0].data))
                    importable = PLUGIN_BLOB_NAME
                except ValueError:
                    pass
            return PluginCapabilities(
                configured,
                True,
                False,
                str(exc),
                str(exc),
                importable,
                stored,
                readable,
            )
        return PluginCapabilities(
            configured,
            True,
            True,
            None,
            importable_blob=PLUGIN_BLOB_NAME if stored else None,
            stored_configuration=stored,
            readable=True,
            download_scopes=(DownloadScope.FULL,),
        )

    def _state(
        self, device: Device, config: Configuration, *, verify: bool = False
    ) -> NativeConfiguration:
        return self._compiled_state(device, config, verify=verify)[0]

    def _compiled_state(
        self,
        device: Device,
        config: Configuration,
        *,
        verify: bool = False,
        include_default_priorities: bool = True,
    ) -> tuple[NativeConfiguration, Configuration, CompiledPowerToolImage]:
        if profile(config) != self._variant(device):
            raise ValueError("Configuration does not match the device")
        assert device.app is not None
        secondary = device.second_application() if device.second_application else None
        config = for_product(config, device.app, secondary)
        compiled = compile_image(config)
        binding = bind_catalog(device.app, compiled)
        default_image = (
            compile_image(replace(config, object_flags={}))
            if include_default_priorities and config.object_flags
            else compiled
        )
        defaults = {
            obj.key: priority_from_bits(obj.flags) for obj in default_image.objects
        }
        if verify and dict(config.bindings) != binding.references:
            raise ValueError("Native object bindings disagree with the product")
        config = replace(config, bindings=binding.references)
        state = NativeConfiguration(
            to_json_bytes(config),
            binding.parameters,
            tuple(
                NativeObject(
                    role.key,
                    binding.references[role.key],
                    SIZE_TEXT[role.size_code],
                    role.dpt,
                    {name: bool(role.flags & bit) for name, bit in FLAGS.items()},
                    priority_from_bits(role.flags),
                    defaults[role.key],
                )
                for role in compiled.objects
                if role.visible
            ),
        )
        return state, config, compiled

    def setup(self, device: Device) -> NativeConfiguration:
        if any(r.name == PLUGIN_BLOB_NAME for r in device.binary_data):
            return self.read(device)
        return self._state(device, default(self._variant(device)))

    def _read_compiled(
        self, device: Device, *, include_default_priorities: bool = True
    ) -> tuple[NativeConfiguration, Configuration, CompiledPowerToolImage]:
        native = any(r.name == self.blob_name for r in device.binary_data)
        state, config, compiled = self._compiled_state(
            device,
            configuration(device),
            verify=native,
            include_default_priorities=include_default_priorities,
        )
        if not native:
            state = replace(
                state, source_objects=_stored_objects(device, state.objects)
            )
        return state, config, compiled

    def read(self, device: Device) -> NativeConfiguration:
        return self._read_compiled(device)[0]

    def object_defaults(self, device: Device) -> tuple[NativeObject, ...]:
        state = self.read(device)
        plain = replace(configuration(device), object_flags={})
        defaults = {o.key: o for o in self._compiled_state(device, plain)[0].objects}
        stored = state.objects if state.source_objects is None else state.source_objects
        return tuple(replace(defaults[o.key], reference=o.reference) for o in stored)

    def serialize(
        self,
        device: Device,
        config: NativeConfiguration,
        objects: tuple[NativeObject, ...],
    ) -> NativeConfiguration:
        native = from_json_bytes(config.data)
        flags = dict(native.object_flags)
        flags.update(
            (obj.key, com_object_flag_byte(priority=obj.priority, **obj.flags))
            for obj in objects
        )
        native = replace(native, object_flags=flags)
        source = next(
            (
                bytes(row.data)
                for row in device.binary_data
                if row.name == PLUGIN_BLOB_NAME
            ),
            None,
        )
        payload = write_project_blob(source, native)
        return replace(
            self._state(device, rebase(native)),
            binary_data={PLUGIN_BLOB_NAME: payload},
        )

    def decode(self, device: Device, data: bytes) -> NativeConfiguration:
        if data.startswith(b"\x00"):
            return self._state(device, config_from_project_blob(data))
        return self._state(device, from_json_bytes(data))

    def edit(self, device: Device, ref_id: str, value: str) -> NativeConfiguration:
        _, config, _ = self._read_compiled(device)
        return self._state(device, edit_native(config, ref_id, value))

    def export(self, device: Device) -> bytes:
        return self.read(device).data

    def sections(self, device: Device) -> list[PluginSectionView]:
        from xknxeditor.app.plugin_blob_readers.powertool import (
            read_configuration,
            read_original,
        )

        if not any(r.name == self.blob_name for r in device.binary_data):
            originals = [r for r in device.binary_data if r.name == PLUGIN_BLOB_NAME]
            if len(originals) > 1:
                raise ValueError("Duplicate PowerTool project blobs")
            if not originals:
                return []
            try:
                return read_configuration(
                    self._read_compiled(device, include_default_priorities=False)[1]
                )
            except ValueError:
                return read_original(bytes(originals[0].data))
        try:
            return read_configuration(
                self._read_compiled(device, include_default_priorities=False)[1]
            )
        except ValueError:
            return []

    def install_view(self, device: Device) -> None:
        install_view(device)

    async def read_device(
        self, programmer: MemoryReader, device: Device
    ) -> DeviceImage:
        """What a PowerTool device holds of its configuration (see
        :func:`xknxeditor.vendor.powertool.recover.read_device_image`); the same for every
        product (``device`` is not used)."""
        return await read_device_image(programmer)

    def recover(self, device: Device, image: object) -> NativeConfiguration:
        """The configuration a device read off the bus (``image``, see
        :meth:`read_device`) was downloaded with, for ``device`` (of the same product)."""
        if not isinstance(image, DeviceImage):
            raise ValueError("No PowerTool configuration was read off the device")
        assert device.app is not None
        secondary = device.second_application() if device.second_application else None
        base = for_product(
            default(profile_for(device.app, secondary)), device.app, secondary
        )
        return self._state(device, decode_device(base, image))

    def slot_references(self, device: Device) -> dict[int, str]:
        """The group object reference of each slot of the device's object table, as the
        device's configuration places its objects (an association names the slot)."""
        _, config, compiled = self._read_compiled(
            device, include_default_priorities=False
        )
        return {
            role.index: config.bindings[role.key]
            for role in compiled.objects
            if role.visible and role.key in config.bindings
        }

    def prepare(
        self, device: Device, communication: GroupCommunication | None
    ) -> PreparedDownload:
        if device.native_error:
            raise ValueError(device.native_error)
        if communication is not None and (
            communication.security is not None or communication.filter_table is not None
        ):
            raise ValueError("unsupported native communication profile")
        state, config, compiled = self._read_compiled(
            device, include_default_priorities=False
        )
        return _prepare(device, communication, state, config, compiled)


PROVIDER = PowerToolProvider()
