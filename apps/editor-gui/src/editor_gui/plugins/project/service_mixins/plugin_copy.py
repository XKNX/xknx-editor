"""The data of configuration plug-ins (``BinaryData``) in a copy of a device.

An entry is copied as it is stored, like ETS does, except for what belongs to one device only:

- its individual address (DALI, triton LCD displays) or its id (Gira SmartSensor), which are
  replaced by those of the copy;
- the DALI devices found on its DALI line and what was last downloaded into it, which are left out;
- its group addresses (RCP, Gira SmartSensor), which become those the copy links;
- a configuration read off a panel (RCP) and the Siemens DALI plug-ins' data, which is mostly the
  devices found, so it is not copied.

An entry its plug-in marked with ``DoNotCopy`` is not copied either. What is not copied is told."""

import contextlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from editor_gui.plugins.project.service_mixins._declared import Declared
from editor_gui.plugins.project.strings import S
from xknxeditor.dali.backup_copy import for_another_gateway
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.profiles import PROFILES
from xknxeditor.proj.core.events import COM_OBJECT_FLAGS
from xknxeditor.proj.core.service import BinaryDataEntry, ComObjectRef
from xknxeditor.proj.models import ComObject as ObjectRow
from xknxeditor.vendor.smarttouch.blob import BLOB_NAME as SMARTTOUCH

if TYPE_CHECKING:
    from editor_gui.device import Device
    from editor_gui.plugin_providers import NativeGroupProvider, PluginProvider

__all__ = ["OnLost", "PluginCopyMixin", "PluginData", "not_copied_text"]

# Told what a copy does not get: the name of its source, and what it is.
OnLost = Callable[[str, str], None]

_DALI_BACKUPS = tuple({profile.backup_blob_base for profile in PROFILES})
# The Siemens plug-ins' data: the sensors and control gears found, with their addresses.
_SIEMENS_DALI = ("BLOB_PARA", "Dali2DcaBinaryData")


def not_copied_text(lost: Sequence[tuple[str, str]]) -> str:
    """What copies did not get (as :data:`OnLost` was told it), for the user; "" for nothing."""
    devices: dict[str, dict[str, None]] = {}
    for device, what in lost:
        devices.setdefault(what, {})[device] = None
    items = [f"{what} ({', '.join(names)})" for what, names in devices.items()]
    return S.COPY_NOT_COPIED.format(items=", ".join(items)) if items else ""


def _is_dali_backup(name: str) -> bool:
    return name.startswith(_DALI_BACKUPS)


def _of_installation(name: str) -> bool:
    """Whether the entry tells which DALI devices are on the line of its gateway."""
    return _is_dali_backup(name) or name in _SIEMENS_DALI


@dataclass(frozen=True)
class PluginData:
    """What the configuration plug-ins of a device keep in the project. ``provider`` is the
    editor's own for it, whose configuration decides on the group objects ``objects``, given with
    the stored fields it sets. ``groups`` are the group addresses the device links: the raw
    address by id. ``label`` names the device."""

    label: str = ""
    entries: tuple[BinaryDataEntry, ...] = ()
    provider: "PluginProvider | None" = None
    objects: Mapping[ComObjectRef, Mapping[str, Any]] = field(
        default_factory=dict[ComObjectRef, Mapping[str, Any]]
    )
    groups: Mapping[int, int] = field(default_factory=dict[int, int])
    order_number: str = ""

    @property
    def holds_links(self) -> bool:
        """Whether a download wants the links in the data to be those in the project."""
        return getattr(self.provider, "holds_links", False)


def _configured_fields(co: ObjectRow) -> dict[str, Any]:
    """What a configuration that holds the flags of its group objects gives one of them."""
    fields = {
        name: getattr(co, name)
        for flag in COM_OBJECT_FLAGS
        for name in (flag, f"{flag}_override")
    }
    fields["priority"] = co.priority
    fields["datapoint_type_override"] = co.datapoint_type_override
    if co.text_override:
        fields["text_override"] = co.text_override
    return fields


class PluginCopyMixin(Declared):
    def _binary_entries(self, node_id: int) -> dict[str, BinaryDataEntry]:
        row = self._device_row(node_id)
        rows = row.binary_data if row is not None else ()
        return {entry.name: BinaryDataEntry.of(entry) for entry in rows}

    def plugin_data(self, node_id: int) -> PluginData:
        """The plug-in data of the device, for :meth:`copy_plugin_data`."""
        from editor_gui.plugin_providers import provider_for

        entries = self._binary_entries(node_id)
        row = self._device_row(node_id)
        if self._pid is None or row is None or not entries:
            return PluginData()
        app = self._resolve_app(
            row.hardware2program_ref_id, row.application_program_ref_id
        )
        provider = None
        # Without the product data the copy is as unusable as its source.
        with contextlib.suppress(ValueError):
            # It is found by the application and the names of the data.
            provider = provider_for(
                cast("Device", SimpleNamespace(app=app, binary_data=row.binary_data))
            )
        keeps_flags = getattr(provider, "keeps_object_flags", False)
        address = self._svc.individual_address(self._pid, node_id)
        return PluginData(
            label=" ".join(filter(None, [address, row.name or row.product_name])),
            entries=tuple(entries.values()),
            provider=provider,
            objects={
                ComObjectRef.of(co): _configured_fields(co) if keeps_flags else {}
                for co in row.com_objects
            },
            groups={
                link.group_address_id: link.group_address.address
                for co in row.com_objects
                for link in co.links
            },
            order_number=row.order_number,
        )

    def copy_plugin_data(
        self,
        node_id: int,
        data: PluginData,
        on_lost: OnLost | None,
        *,
        links: bool = True,
    ) -> bool:
        """Give the device, one of the same application and with the parameters of the source,
        the plug-in data of another one in place of its own (which it keeps when the other one
        has none). ``on_lost`` is told what it does not get. A gateway that has DALI data keeps
        its own: it names the devices on its line. So does a panel whose data holds its group
        addresses (RCP) when their ``links`` are not copied with it. Not one undo step on its
        own. Returns whether the configuration of the source's provider was copied:
        :meth:`copy_plugin_groups` belongs behind it then, after the links."""
        row = self._device_row(node_id)
        if self._pid is None or row is None or not data.entries:
            return False
        own = self._binary_entries(node_id)

        def lost(what: str) -> None:
            self._log.info("plug-in data not copied", device=node_id, what=what)
            if on_lost is not None:
                on_lost(data.label, what)

        native = data.provider.blob_name if data.provider is not None else None
        other_model = (
            getattr(data.provider, "same_order_number", False)
            and row.order_number != data.order_number
        )
        copied: dict[str, BinaryDataEntry] = {}
        parameters: dict[str, str] = {}
        for entry in data.entries:
            name = S.COPY_LOST_PLUGIN_DATA.format(name=entry.name)
            has_own = entry.name in own and bool(own[entry.name].data)
            if (
                entry.do_not_copy
                or entry.name in _SIEMENS_DALI
                or (has_own and _of_installation(entry.name))
                or (
                    entry.name == native
                    and (other_model or (data.holds_links and has_own and not links))
                )
            ):
                if entry.data or entry.ref_id:
                    lost(name)
                continue
            try:
                payload, more = self._data_for(node_id, entry, data, lost, has_own)
            except (ValueError, DaliCommissioningError) as error:
                self._log.warning(
                    "plug-in data cannot be copied", name=entry.name, error=str(error)
                )
                lost(name)
                continue
            copied[entry.name] = replace(entry, data=payload)
            parameters.update(more)
        names = {entry.name for entry in data.entries}
        configured = (
            data.provider is not None
            and bool(copied)
            and (native in copied or native not in names)
        )
        self._svc.copy_device_binary_data(
            self._pid,
            node_id,
            list(copied.values()),
            remove=[
                name
                for name, entry in own.items()
                if name not in names
                and not entry.do_not_copy
                and not _of_installation(name)
                and name != SMARTTOUCH
            ],
            parameters=parameters,
            objects=data.objects if configured else None,
            keep_links=not data.holds_links,
        )
        self._bump()
        return configured

    def _data_for(
        self,
        node_id: int,
        entry: BinaryDataEntry,
        data: PluginData,
        lost: Callable[[str], None],
        has_own: bool,
    ) -> tuple[bytes, Mapping[str, str]]:
        """The data of ``entry`` for the device, with the parameters that go with it."""
        from editor_gui.plugin_blob_readers.triton_lcd import BLOB_NAME as TRITON_LCD
        from editor_gui.plugin_providers import CopyProvider

        assert self._pid is not None
        if not entry.data:
            return entry.data, {}
        address = self._svc.individual_address(self._pid, node_id) or ""
        if _is_dali_backup(entry.name):
            payload, found = for_another_gateway(
                entry.data,
                individual_address=address,
                project=self._project_name_for_keyring(),
            )
            if found:
                lost(S.COPY_LOST_DALI_DEVICES)
            return payload, {}
        if entry.name == TRITON_LCD:
            from xknxeditor.vendor.triton import from_json_bytes, to_json_bytes

            display = from_json_bytes(entry.data)
            display.physical_address = address
            return to_json_bytes(display), {}
        provider = data.provider
        if entry.name == SMARTTOUCH and has_own:
            # A pasted configuration leaves the panel parameters the source does not have.
            device = self.find_device_by_node_id(node_id)
            payload = (
                self._smarttouch_blob(device, entry.data)
                if device is not None
                else None
            )
            return payload or entry.data, {}
        if (
            provider is not None
            and entry.name == provider.blob_name
            and isinstance(provider, CopyProvider)
        ):
            device = self.find_device_by_node_id(node_id)
            if device is None:
                raise ValueError("Device no longer exists")
            return provider.data_for(device, entry.data)
        return entry.data, {}

    def copy_plugin_groups(
        self,
        node_id: int,
        targets: Mapping[int, int],
        data: PluginData,
        on_lost: OnLost | None,
    ) -> None:
        """Let copied plug-in data that holds group addresses hold those the device now links:
        ``targets`` gives for the id of a group address the source links that of the copy. The
        others are removed from it. Not one undo step on its own."""
        provider = data.provider
        if self._pid is None or not hasattr(provider, "update_groups"):
            return
        assert provider is not None
        entry = self._binary_entries(node_id).get(provider.blob_name)
        row = self._device_row(node_id)
        if entry is None or row is None:
            return
        linked = {link.group_address_id for co in row.com_objects for link in co.links}
        if data.holds_links and linked - set(targets.values()) and on_lost is not None:
            # Of a replaced device: no control of the panel has them.
            on_lost(data.label, S.RCP_NATIVE_LINKS_DIFFER)
        if all(ga == targets.get(ga) and ga in linked for ga in data.groups):
            return  # The copy links what its source does.
        device = self.find_device_by_node_id(node_id)
        if device is None:
            return
        groups = {ga.id: ga for ga in self._svc.group_addresses(self._pid)}
        changes: dict[int, tuple[int, str] | None] = dict.fromkeys(
            [*(ga.address for ga in groups.values()), *data.groups.values()]
        )
        for source, target in targets.items():
            if source not in groups or target not in linked:
                continue
            old, new = groups[source], groups[target]
            if source == target:
                changes.pop(old.address, None)
            else:
                changes[old.address] = (new.address, new.name)
        try:
            payload = cast("NativeGroupProvider", provider).update_groups(
                device, changes, other=True
            )
        except ValueError as error:
            self._log.warning(
                "group addresses of plug-in data cannot be changed",
                name=entry.name,
                error=str(error),
            )
            self._svc.copy_device_binary_data(
                self._pid, node_id, (), remove=[entry.name]
            )
            if on_lost is not None:
                on_lost(data.label, S.COPY_LOST_PLUGIN_DATA.format(name=entry.name))
        else:
            if payload is None or payload == entry.data:
                return
            self._svc.copy_device_binary_data(
                self._pid, node_id, [replace(entry, data=payload)]
            )
        self._bump()
