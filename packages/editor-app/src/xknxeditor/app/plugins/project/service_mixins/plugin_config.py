import functools
from collections.abc import (
    Callable,
    Mapping,
    Sequence,
)
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.device import (
    Device,
    device_label,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.security_rules import SENDING_FLAGS
from xknxeditor.proj.core.dpt import normalize_datapoint_type
from xknxeditor.proj.core.identity import qualified_com_object_ref

if TYPE_CHECKING:
    from xknxeditor.app.plugin_params import PluginMapping, PluginSectionView
    from xknxeditor.app.plugin_providers import (
        NativeConfiguration,
        NativeObject,
        PluginCapabilities,
        PluginProvider,
    )
    from xknxeditor.app.plugins.project.manufacturer_tool import ManufacturerTool
    from xknxeditor.download.prepared import PreparedDownload
    from xknxeditor.prod import MasterData
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.vendor.rcp import Panel
    from xknxeditor.vendor.triton import DeviceType as TritonDeviceType

__all__ = ["MissingGroupAddresses", "PluginConfigMixin", "_qualified_com_object_ref"]


class MissingGroupAddresses(ValueError):
    """A plug-in configuration links group addresses the project lacks (raw ``addresses``)."""

    def __init__(self, message: str, addresses: Sequence[int]) -> None:
        super().__init__(message)
        self.addresses = tuple(addresses)


def _qualified_com_object_ref(co_row: Any, app_program_id: str) -> str:
    """The app-prefixed, per-instance-qualified com-object ref that the dynamic UI emits.

    Thin adapter over :func:`xknxeditor.proj.core.identity.qualified_com_object_ref` for callers that
    hold a persisted-row object (ORM ``ComObject`` or a stored-row namespace) rather than the raw
    strings. The single source of truth for the mapping lives in the proj layer so display,
    reconciliation, undo, and application upgrades all resolve instance identity identically.
    """
    return qualified_com_object_ref(
        co_row.ref_id, getattr(co_row, "instance_ref_id", "") or "", app_program_id
    )


class PluginConfigMixin(Declared):
    def device_binary_data(self, device: Device, name: str) -> bytes | None:
        """The raw bytes of the device's ``BinaryData`` entry named ``name``, or ``None``."""
        for row in device.binary_data:
            if getattr(row, "name", None) == name:
                return bytes(getattr(row, "data", b"") or b"")
        return None

    def _plugin_read[T](self, name: str, device: Device, read: Callable[[], T]) -> T:
        from xknxeditor.app.i18n import get_locale
        from xknxeditor.app.languages import plugin_language, product_language

        stamp = (
            self.generation,
            self.revision,
            self._catalog.generation,
            product_language(),
            plugin_language(),
            get_locale(),
        )
        if stamp != self._plugin_read_stamp:
            self._plugin_reads.clear()
            self._plugin_read_stamp = stamp
        key = (name, device.node_id)
        cached = self._plugin_reads.get(key)
        if cached is not None and cached[0] is device:
            result = cached[1]
        else:
            try:
                result = read()
            except ValueError as exc:
                result = ValueError(str(exc))
            except Exception as exc:
                # A plug-in that fails says so in its window, once in the log, not every frame.
                self._log.error(f"plug-in failed: {type(exc).__name__}: {exc}")
                result = ValueError(f"{type(exc).__name__}: {exc}")
            self._plugin_reads[key] = (device, result)
        if isinstance(result, ValueError):
            raise ValueError(str(result))
        return cast("T", result)

    def plugin_mapping(self, device: Device) -> "PluginMapping | None":
        """The display mapping, cached until project or product data changes."""
        from xknxeditor.app.plugin_params import mapping_for_device

        return self._plugin_read("mapping", device, lambda: mapping_for_device(device))

    def plugin_sections(
        self, device: Device, mapping: "PluginMapping"
    ) -> "list[PluginSectionView]":
        """Current parameter rows shared by the GUI and MCP, with the provider's status
        section (computed with the device's group links) last."""
        from xknxeditor.app.plugin_params import collect_from_device
        from xknxeditor.app.plugin_providers import StatusSectionProvider, providers

        def read() -> "list[PluginSectionView]":
            sections = collect_from_device(device, mapping)
            provider = next((p for p in providers() if p.id == mapping.provider), None)
            if isinstance(provider, StatusSectionProvider):
                status = provider.status_section(device, self.group_links_for(device))
                if status is not None:
                    sections.append(status)
            return sections

        return self._plugin_read("sections", device, read)

    def plugin_capabilities(self, device: Device) -> "PluginCapabilities | None":
        """Cached display eligibility; execution still validates the current image."""
        from xknxeditor.app.plugin_providers import provider_for

        def read() -> "PluginCapabilities | None":
            provider = provider_for(device)
            return provider.capabilities(device) if provider is not None else None

        return self._plugin_read("capabilities", device, read)

    def manufacturer_tool(self, device: Device) -> "ManufacturerTool":
        """What the editor covers of the manufacturer's tool for the device, cached until the
        project or product data changes."""
        from xknxeditor.app.plugins.project.manufacturer_tool import manufacturer_tool

        def read() -> "ManufacturerTool":
            try:
                capabilities = self.plugin_capabilities(device)
            except ValueError:
                capabilities = None
            return manufacturer_tool(device, capabilities)

        return self._plugin_read("manufacturer_tool", device, read)

    def setup_plugin(self, device: Device) -> list[dict[str, Any]]:
        """Explicitly initialize the mapped native provider in one undo step."""
        from xknxeditor.app.plugin_providers import require_provider

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            return self._configure_plugin(current, provider, provider.setup(current))

    def edit_plugin_parameter(
        self, device: Device, ref_id: str, value: str
    ) -> list[dict[str, Any]]:
        """Edit one native parameter through its mapped provider."""
        from xknxeditor.app.plugin_providers import LinkedEditProvider, require_provider

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            if isinstance(provider, LinkedEditProvider):
                config = provider.edit_linked(
                    current, ref_id, value, self.group_links_for(current)
                )
            else:
                config = provider.edit(current, ref_id, value)
            if provider.read(current).data == config.data:
                return []
            parameter = next(
                (
                    p
                    for section in provider.sections(current)
                    for p in section.parameters
                    if p.ref_id == ref_id
                ),
                None,
            )
            label = S.HISTORY_EV_SET_PARAMETER.format(
                ref=parameter.label if parameter is not None else ref_id,
                value=f'"{dict(parameter.choices).get(value, value) if parameter else value}"',
            )
            return self._configure_plugin(current, provider, config, label=label)

    def export_insta_dgwd(self, device: Device) -> bytes:
        """Export the current typed DALI parameters without changing the project."""
        from xknxeditor.app import insta_dgwd

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            if (
                current is None
                or current.app is None
                or device.app is None
                or current.app.id != device.app.id
            ):
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            return insta_dgwd.export_configuration(current)

    def import_insta_dgwd(self, device: Device, revision: str, data: bytes) -> str:
        """Validate all DALI exchange values before persisting them as one undo step."""
        if reason := self.programming_conflict(device.node_id):
            raise ValueError(reason)
        from xknxeditor.app import insta_dgwd

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            if (
                current is None
                or current.app is None
                or device.app is None
                or current.app.id != device.app.id
                or insta_dgwd.revision(current) != revision
            ):
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            edits = insta_dgwd.import_configuration(current, data)
            if edits:
                old_active = self.parameter_driven_com_objects(current)
                changes: ChangeSet = {
                    ref: (current.get_param_value(ref), value) for ref, value in edits
                }
                try:
                    current.apply_param_values(
                        {ref: value for ref, value in edits if "_MI-" not in ref}
                    )
                    current.get_module_instances()
                    current.apply_param_values(dict(edits))
                    self.commit_param_changes(
                        current, changes, old_active, label=S.E64_IMPORT_XML
                    )
                except Exception:
                    self._refresh_device(current.node_id)
                    raise
            current = self.find_device_by_node_id(device.node_id)
            if current is None:
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            return insta_dgwd.revision(current)

    def import_plugin_config(self, device: Device, data: bytes) -> list[dict[str, Any]]:
        """Validate and persist a provider's configuration in one undo step."""
        from xknxeditor.app.plugin_providers import require_provider

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            return self._configure_plugin(
                current, provider, provider.decode(current, data)
            )

    def export_plugin_config(self, device: Device) -> bytes:
        """Return the mapped provider's current validated configuration."""
        from xknxeditor.app.plugin_providers import require_provider

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            return require_provider(current).export(current)

    def import_plugin_project(
        self, device: Device, data: bytes, *, group_addresses: str = "link"
    ) -> list[dict[str, Any]]:
        """Import a provider's project file with complete link replacement in one undo step.
        ``group_addresses``: "link" links the objects as the file does and raises
        ``MissingGroupAddresses`` when the project lacks some of its group addresses, "create"
        creates those first, "none" imports the objects without links (only where the
        provider's capabilities have ``import_without_links``)."""
        from xknxeditor.app.plugin_providers import (
            ProjectFileProvider,
            require_provider,
        )

        if group_addresses not in ("link", "create", "none"):
            raise ValueError(f"Unknown group address handling {group_addresses!r}")
        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            if not isinstance(provider, ProjectFileProvider):
                raise ValueError("This provider does not support project files")
            if (
                group_addresses == "none"
                and not provider.capabilities(current).import_without_links
            ):
                raise ValueError(
                    "This provider imports a project file only with its links"
                )
            config = provider.import_project(current, data)
            invalid = sorted(
                {
                    address
                    for o in config.objects
                    for address, _ in o.links
                    if not 0 < address <= 0xFFFF
                }
            )
            if invalid:
                raise ValueError(f"The file links invalid group addresses {invalid}")
            if group_addresses == "none":
                config = replace(
                    config,
                    objects=tuple(replace(o, links=()) for o in config.objects),
                    replace_links=True,
                )
            if group_addresses != "create":
                return self._configure_plugin(current, provider, config)
            with self.one_undo_step(atomic=True):
                for address in sorted(
                    {address for o in config.objects for address, _ in o.links}
                ):
                    self.create_group_address_value(address)
                return self._configure_plugin(current, provider, config)

    def export_plugin_project(
        self, device: Device, *, require_readable: bool = False
    ) -> bytes:
        """Export the provider's project file without changing the project."""
        from xknxeditor.app.plugin_providers import (
            ProjectFileProvider,
            require_provider,
        )

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            if not isinstance(provider, ProjectFileProvider):
                raise ValueError("This provider does not support project files")
            return provider.export_project(
                current,
                require_readable=require_readable,
                links=self.group_links_for(current),
            )

    def edit_plugin_actions(
        self, device: Device, edits: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        """Apply native actions atomically, including changed objects and links."""
        from xknxeditor.app.plugin_providers import (
            LinkedEditProvider,
            NativeActionProvider,
            require_provider,
        )

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            if not provider.capabilities(current).action_editor:
                raise ValueError("This provider does not support native action editing")
            if isinstance(provider, LinkedEditProvider):
                config = provider.edit_linked_actions(
                    current, edits, self.group_links_for(current)
                )
            else:
                config = cast(NativeActionProvider, provider).edit_actions(
                    current, edits
                )
            if not config.forced and config.data == provider.read(current).data:
                return []
            return self._configure_plugin(current, provider, config)

    def edit_rcp(
        self, device: Device, edits: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        """Validate the panel family and apply one list of native edits."""
        self.rcp_panel(device)
        return self.edit_plugin_actions(device, edits)

    def rcp_panel(self, device: Device) -> "Panel":
        """The configuration of a Busch-Jaeger/ABB SMARTtouch (RCP), read-only from its
        stored SystemBDownload data. Raises ValueError for another
        device or unreadable data."""
        from xknxeditor.app.plugin_providers import busch_jaeger_rcp as rcp
        from xknxeditor.app.plugin_providers import provider_for

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            if provider_for(current) is not rcp.PROVIDER:
                raise ValueError(S.RCP_NOT_A_PANEL)
            return rcp.panel(current)

    def export_plugin_image(self, device: Device) -> bytes:
        """Compile a provider's image from current project state without changing it."""
        from xknxeditor.app.plugin_providers import (
            CompiledImageProvider,
            require_provider,
        )

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            if not isinstance(provider, CompiledImageProvider):
                raise ValueError("This provider does not support compiled image export")
            return provider.export_image(current, self.group_communication_for(current))

    def refresh_plugin_product_data(self) -> None:
        """Refresh views after imported provider data changes setup or compilation eligibility."""
        with self._io_lock:
            self._plugin_reads.clear()

    def rcp_link_check(self, device: Device) -> list[dict[str, Any]]:
        """Per object size, the group addresses of the SMARTtouch's objects against those its
        group objects of that size are linked to (see ``busch_jaeger_rcp.compare_links``)."""
        from xknxeditor.app.plugin_providers import busch_jaeger_rcp as rcp

        value = self.rcp_panel(device)
        current = self.find_device_by_node_id(device.node_id) or device
        linked: dict[str, set[int]] = {}
        for co in current.com_objects:
            if co.db_id is None or not co.object_size:
                continue
            addresses = linked.setdefault(co.object_size, set())
            for link in self.get_links_for_com_object(co.db_id):
                ga = self.get_group_address(link.group_address_id)
                if ga is not None:
                    addresses.add(ga.raw)
        return rcp.compare_links(value, linked)

    def import_stored_plugin_config(self, device: Device) -> list[dict[str, Any]]:
        """Explicitly convert the provider's supported stored blob as one undo step."""
        from xknxeditor.app.plugin_providers import require_provider

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            name = provider.capabilities(current).importable_blob
            if name is None:
                provider.read(current)
                raise ValueError(
                    "No verified conversion for this stored plugin configuration"
                )
            data = self.device_binary_data(current, name)
            if data is None:
                raise ValueError("Stored plugin configuration is missing")
            return self._configure_plugin(
                current, provider, provider.decode(current, data)
            )

    def _configure_plugin(
        self,
        device: Device,
        provider: "PluginProvider",
        config: "NativeConfiguration",
        *,
        label: str | None = None,
        object_changes: Mapping[str, Mapping[str, Any]] | None = None,
        label_as: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        from xknx.telegram import GroupAddress

        from xknxeditor.app.plugin_providers import compatible_dpt

        if self._pid is None:
            raise ValueError("No project open")
        if self._edit_blocked(device.node_id):
            return []
        current = self.find_device_by_node_id(device.node_id) or device
        previous = self.device_binary_data(current, provider.blob_name)
        try:
            old_state = provider.read(current)
            old_roles = {
                r.key: r
                for r in (
                    old_state.objects
                    if old_state.source_objects is None
                    else old_state.source_objects
                )
            }
        except ValueError:
            old_roles = {}
        row = next(
            (r for r in self._svc.devices(self._pid) if r.id == current.node_id), None
        )
        if row is None:
            # Deleted while its file was chosen.
            raise ValueError(f"No device {current.node_id} in the project")
        rows = {
            _qualified_com_object_ref(co, current.app.id if current.app else ""): co
            for co in row.com_objects
        }
        targets: list[dict[str, Any]] = []
        effective_objects: list[NativeObject] = []
        preserved: set[int] = set()
        address_ids = self._link_address_ids(config.objects)
        for role in config.objects:
            old = old_roles.get(role.key)
            source = rows.get(old.reference) if old is not None else None
            compatible = (
                old is not None
                and old.size == role.size
                and old.dpt == role.dpt
                and source is not None
                # A changed object leaves the others with what the user set on them.
                and (
                    object_changes is not None
                    or compatible_dpt(role.dpt, source.datapoint_type_override)
                )
            )
            fields_: dict[str, Any] = {
                "ref_id": role.reference,
                "instance_ref_id": "",
                "channel_id": None,
            }
            if compatible:
                assert source is not None
                preserved.add(source.id)
                if previous is None or config.preserve_project_flags:
                    assert old is not None
                    fields_["priority"] = source.priority or old.priority
                    for name, value in role.flags.items():
                        effective = getattr(source, name + "_flag")
                        fields_[name + "_flag"] = fields_[name + "_flag_override"] = (
                            old.flags.get(name, value)
                            if effective is None
                            else effective
                        )
            else:
                fields_["priority"] = role.priority
                fields_["datapoint_type_override"] = normalize_datapoint_type(role.dpt)
                for name, value in role.flags.items():
                    fields_[name + "_flag"] = value
                    fields_[name + "_flag_override"] = value
            if config.replace_links:
                fields_["priority"] = role.priority
                for name, value in role.flags.items():
                    fields_[name + "_flag"] = fields_[name + "_flag_override"] = value
            if role.text and not (compatible and object_changes is not None):
                fields_["text_override"] = role.text
            fields_.update((object_changes or {}).get(role.reference, {}))
            effective_objects.append(
                replace(
                    role,
                    priority=role.default_priority
                    if "priority" in fields_ and fields_["priority"] is None
                    else fields_.get("priority")
                    or (
                        source.priority
                        if compatible and source and "priority" not in fields_
                        else None
                    )
                    or role.priority,
                    flags={
                        name: fields_.get(
                            name + "_flag",
                            getattr(source, name + "_flag")
                            if compatible
                            and source
                            and previous is not None
                            and getattr(source, name + "_flag") is not None
                            else value,
                        )
                        for name, value in role.flags.items()
                    },
                )
            )
            target: dict[str, Any] = {
                "source_id": source.id if compatible and source else None,
                "fields": fields_,
            }
            if role.links or config.replace_links:
                target["links"] = [
                    {"group_address_id": address_ids[address], "is_sending": sending}
                    for address, sending in role.links
                ]
                target["replace_links"] = config.replace_links
            targets.append(target)
        replacement_addresses = {
            target["source_id"]: {
                link["group_address_id"] for link in target.get("links", ())
            }
            for target in targets
        }
        lost = [
            {
                "com_object_ref_id": co.ref_id,
                "group_address_id": link.group_address_id,
                "address": str(GroupAddress(link.group_address.address)),
            }
            for co in row.com_objects
            for link in co.links
            if co.id not in preserved
            or (
                config.replace_links
                and link.group_address_id not in replacement_addresses.get(co.id, set())
            )
        ]
        persisted = provider.serialize(current, config, tuple(effective_objects))
        linked = {
            (co.id, link.group_address_id)
            for co in row.com_objects
            for link in co.links
        }
        if (
            previous == persisted.data
            and not object_changes
            and not config.replace_links
            and all(
                (target["source_id"], link["group_address_id"]) in linked
                for target in targets
                for link in target.get("links", ())
            )
            and all(
                self.device_binary_data(current, name) == payload
                for name, payload in persisted.binary_data.items()
            )
        ):
            return []
        if self._refuse_removed_links and lost:
            self._refuse_lost_links(
                current, lost, {co.ref_id: co.id for co in row.com_objects}
            )
        step = functools.partial(
            self._svc.configure_native_device,
            self._pid,
            current.node_id,
            provider.blob_name,
            persisted.data,
            persisted.parameters,
            targets,
            binary_data=persisted.binary_data,
            label=f"{device_label(current)}: "
            + (label or S.HISTORY_EV_STORE_PLUGIN_DATA.format(name=provider.id)),
            label_as=label_as,
        )
        # Its group objects may send with other flags, which takes a place in the security tables
        # of the devices that hear them.
        sends = any(
            fields.get(flag)
            for fields in (object_changes or {}).values()
            for flag in SENDING_FLAGS
        )
        if self._step_blocked(step) or (sends and self._tables_full(step)):
            return []
        with self.noticing_outgrown():
            step()
        self._refresh_device(current.node_id)
        self._bump(structural=False)
        updated = self.find_device_by_node_id(current.node_id)
        if updated is not None:
            updated.last_lost_links = lost
        device.last_lost_links = lost
        return lost

    def _set_native_objects_fields(
        self,
        device: Device,
        references: Sequence[str],
        fields: Mapping[str, object],
        label: str,
    ) -> bool:
        """Change the same ``fields`` of several group objects of a device configured through a
        plug-in, all at once and checked as those of a single one; False for any other device."""
        from xknxeditor.app.plugin_providers import (
            NativeObjectEditValidator,
            provider_for,
        )

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = provider_for(current)
            if provider is None:
                return False
            if hasattr(provider, "validate_object_edit"):
                cast(NativeObjectEditValidator, provider).validate_object_edit(
                    current, fields
                )
            state = provider.read(current)
            sources = (
                state.objects if state.source_objects is None else state.source_objects
            )
            keys = {source.reference: source.key for source in sources}
            targets = {target.key: target.reference for target in state.objects}
            if not keys.keys() >= set(references):
                raise ValueError("Group object has no unique compatible native role")
            changes = {targets[keys[reference]]: fields for reference in references}
            self._configure_plugin(
                current, provider, state, label=label, object_changes=changes
            )
            return True

    def _refuse_lost_links(
        self, device: Device, lost: list[dict[str, Any]], object_ids: Mapping[str, int]
    ) -> None:
        """Raise ``RemovesLinks`` with the links ``lost`` as the user reads them;
        ``object_ids``: the stored group objects by their reference."""
        from xknxeditor.app.plugins.project.service import RemovedLink, RemovesLinks

        objects = {co.db_id: co for co in device.com_objects}
        links: list[RemovedLink] = []
        for link in lost:
            co = objects.get(object_ids[link["com_object_ref_id"]])
            group = self.get_group_address(link["group_address_id"])
            links.append(
                RemovedLink(
                    f"#{co.number} {co.name}".strip()
                    if co is not None
                    else link["com_object_ref_id"],
                    f"{group.address} {group.name}".strip()
                    if group
                    else link["address"],
                )
            )
        raise RemovesLinks(links)

    def _link_address_ids(self, objects: Sequence["NativeObject"]) -> dict[int, int]:
        """The project's group address id for each group address the objects' configuration
        links them to; raises ValueError naming those the project lacks."""
        from xknx.telegram import GroupAddress

        wanted = {address for role in objects for address, _sending in role.links}
        if not wanted or self._pid is None:
            return {}
        found: dict[int, int] = {}
        for ga in self._svc.group_addresses(self._pid):
            if ga.address in wanted:
                found.setdefault(ga.address, ga.id)
        missing = sorted(wanted - found.keys())
        if missing:
            raise MissingGroupAddresses(
                S.PLUGIN_MISSING_GROUP_ADDRESSES.format(
                    addresses=", ".join(
                        str(GroupAddress(address)) for address in missing
                    )
                ),
                missing,
            )
        return found

    def prepared_download(self, device: Device) -> "PreparedDownload | None":
        """Build the mapped provider's complete image for preview and preflight; None for a
        device without a provider."""
        from xknxeditor.app.plugin_providers import prepared_for, provider_for

        current = self.find_device_by_node_id(device.node_id) or device
        # Asked first: the Memory Preview asks in every frame, and the links, filter table and
        # security tables of a coupler in a large project take a few hundred milliseconds.
        if provider_for(current) is None:
            return None
        return prepared_for(current, self.group_communication_for(current))

    def preview_plugin(
        self, device: Device, master: "MasterData | None" = None
    ) -> dict[str, Any]:
        """Return the same complete plan used for read-only preflight."""
        from xknxeditor.app.plugin_providers import preview

        current = self.find_device_by_node_id(device.node_id) or device
        prepared = self.prepared_download(current)
        if prepared is None:
            raise ValueError("Device has no native image provider")
        return preview(current, prepared, master)

    def triton_device_type(self, device: Device) -> "TritonDeviceType | None":
        """Guess the triton LCD display type from the device's app id, else its naming."""
        from xknxeditor.vendor.triton import (
            device_type_from_app_id,
            device_type_from_text,
        )

        app = getattr(device, "app", None)
        from_app = device_type_from_app_id(str(getattr(app, "id", "") or ""))
        if from_app is not None:
            return from_app
        for text in (
            getattr(device, "name", "") or "",
            getattr(device, "order_number", "") or "",
            getattr(device, "hardware_name", "") or "",
            getattr(app, "name", "") or "",
        ):
            found = device_type_from_text(text)
            if found is not None:
                return found
        return None

    def triton_default_blob(
        self, device: Device, device_type: "TritonDeviceType | None" = None
    ) -> bytes | None:
        """Build (but do not persist) a default triton LCD config blob for ``device``.

        Returns ``None`` when the device is not a recognised triton LCD display.
        """
        from xknxeditor.vendor.triton import (
            default_device,
            to_json_bytes,
            validate_device,
        )

        resolved = device_type or self.triton_device_type(device)
        if resolved is None:
            return None
        config = default_device(
            resolved, device.name or "", device.individual_address or ""
        )
        issues = validate_device(config)
        if issues:
            raise ValueError(f"edit would make the config invalid: {issues[0]}")
        return to_json_bytes(config)

    def setup_triton_display(
        self,
        device: Device,
        name: str,
        *,
        force: bool = False,
        device_type: "TritonDeviceType | None" = None,
    ) -> bytes | None:
        """Seed a default triton LCD display config into ``device`` (undoable); return its bytes.

        Does nothing and returns the existing blob when one is already stored, unless ``force``.
        The type is taken from ``device_type`` when given, else guessed from the device naming;
        returns ``None`` when neither yields a recognised triton LCD display.
        """
        from xknxeditor.vendor.triton import from_json_bytes, validate_device

        device = self.find_device_by_node_id(device.node_id) or device
        existing = self.device_binary_data(device, name)
        if existing is not None and not force:
            issues = validate_device(from_json_bytes(existing))
            if issues:
                raise ValueError(f"edit would make the config invalid: {issues[0]}")
            return existing
        blob = self.triton_default_blob(device, device_type)
        if blob is None:
            return None
        self.persist_device_blob(device, name, blob, label="Set up LCD display")
        return blob

    def export_triton_prj(self, device: Device) -> bytes | None:
        """Build a Busch-Jaeger LVS 2 ".prj" from this device's stored LCD config, with the
        device's individual address (the stored one only for a device without).

        Returns the ".prj" bytes, or ``None`` when the device carries no triton LCD config. The
        file re-reads to the same configuration; every byte the layout analysis left unresolved is
        zero (see :func:`blank_prj`), so it is not a byte-copy of a file LVS itself saved.
        """
        from xknxeditor.app.plugin_blob_readers.triton_lcd import BLOB_NAME
        from xknxeditor.vendor.triton import blank_prj, from_json_bytes

        device = self.find_device_by_node_id(device.node_id) or device
        blob = self.device_binary_data(device, BLOB_NAME)
        if blob is None:
            return None
        display = from_json_bytes(blob)
        # The stored address is the one the device had when the display was set up.
        display.physical_address = device.individual_address or display.physical_address
        return blank_prj([display])

    def apply_triton_prj_to_device(self, device: Device, data: bytes) -> str | None:
        """Import one display from a Busch-Jaeger LVS 2 ".prj" onto ``device`` (undoable).

        Used by the device's own setup area: picks the display whose physical address equals the
        device's individual address, failing that the sole display in the file, and stores it as
        this device's LCD config blob (one undo step, like the GUI). Returns the source address, or
        ``None`` when the resulting config is byte-identical to the stored one (no undo step).
        Raises :class:`PrjError` on a structurally invalid file, an invalid configuration, or when
        the file holds several displays and none matches this device's address.
        """
        from xknxeditor.app.plugin_blob_readers.triton_lcd import BLOB_NAME
        from xknxeditor.vendor.triton import (
            LineDataType,
            PrjError,
            read_prj,
            to_json_bytes,
            validate_device,
        )

        displays = read_prj(data)
        if not displays:
            raise PrjError("no display in this file")
        address = device.individual_address or ""
        chosen = next((d for d in displays if d.physical_address == address), None)
        if chosen is None:
            if len(displays) != 1:
                raise PrjError(
                    "several displays in this file; none matches this device's address"
                )
            chosen = displays[0]
        detected = self.triton_device_type(device)
        if detected is not None and detected != chosen.device_type:
            raise PrjError(
                f"this file is for a {chosen.device_type.value} display, "
                f"but the device is a {detected.value}"
            )
        extra = chosen.lines[chosen.device_type.max_lines :]
        if any(line.data_type is not LineDataType.FREE for line in extra):
            raise PrjError("no such line: active line beyond the display capacity")
        chosen.lines = chosen.lines[: chosen.device_type.max_lines]
        chosen.physical_address = address
        issues = validate_device(chosen)
        if issues:
            raise PrjError(f"edit would make the config invalid: {issues[0]}")
        blob = to_json_bytes(chosen)
        if self.device_binary_data(device, BLOB_NAME) == blob:
            return None
        self.persist_device_blob(device, BLOB_NAME, blob, label="Import LCD display")
        return chosen.physical_address

    def import_triton_prj(self, data: bytes) -> dict[str, Any]:
        """Import a Busch-Jaeger LVS 2 ".prj" file onto the matching project devices.

        Parses ``data`` and, for each decoded display, finds the project device whose individual
        address equals the display's physical address. A match stores the display's configuration
        as the device's LCD config blob (one undo step per device, like the GUI). A display with no
        device at its address is skipped. Returns ``{"imported": [address, ...], "skipped":
        [{"address": ..., "reason": ...}, ...]}``. Raises :class:`PrjError` on a structurally
        invalid file or configuration; never on a missing device. Only the device's editable line
        slots enter the JSON blob. Repeated source addresses use the last record; ambiguous project
        addresses are skipped. Byte-identical configurations create no undo step and are not reported
        as imported. All configurations are checked before the first write.
        """
        from xknxeditor.app.plugin_blob_readers.triton_lcd import BLOB_NAME
        from xknxeditor.vendor.triton import (
            LineDataType,
            PrjError,
            read_prj,
            to_json_bytes,
            validate_device,
        )

        displays = read_prj(data)
        blobs: dict[str, bytes] = {}
        kinds: dict[str, Any] = {}
        for display in displays:
            extra = display.lines[display.device_type.max_lines :]
            if any(line.data_type is not LineDataType.FREE for line in extra):
                raise PrjError("no such line: active line beyond the display capacity")
            display.lines = display.lines[: display.device_type.max_lines]
            issues = validate_device(display)
            if issues:
                raise PrjError(f"edit would make the config invalid: {issues[0]}")
            blobs[display.physical_address] = to_json_bytes(display)
            kinds[display.physical_address] = display.device_type
        imported: list[str] = []
        skipped: list[dict[str, str]] = []
        for address, blob in blobs.items():
            matches = [d for d in self.devices if d.individual_address == address]
            if len(matches) != 1:
                skipped.append(
                    {
                        "address": address,
                        "reason": "no device at this address"
                        if not matches
                        else "ambiguous device address",
                    }
                )
                continue
            device = matches[0]
            detected = self.triton_device_type(device)
            if detected is not None and detected != kinds[address]:
                skipped.append(
                    {
                        "address": address,
                        "reason": "display type does not match the device",
                    }
                )
                continue
            if self.device_binary_data(device, BLOB_NAME) == blob:
                continue
            self.persist_device_blob(
                device, BLOB_NAME, blob, label="Import LCD display"
            )
            imported.append(address)
        return {"imported": imported, "skipped": skipped}
