"""The data of configuration plug-ins (``BinaryData``) in a copy of a device.

An entry is copied as it is stored, like ETS does, except for what belongs to one device only:

- its individual address (DALI, B.E.G. DALI, triton LCD displays) or its id (Gira SmartSensor),
  which are replaced by those of the copy;
- the DALI devices found on its DALI line and what was last downloaded into it, which are left out
  (a B.E.G. DALI gateway's keep their settings, as devices not found yet);
- its group addresses (RCP, Gira SmartSensor), which become those the copy links;
- a configuration read off a panel (RCP) and the Siemens DALI plug-ins' data, which is mostly the
  devices found, so it is not copied.

An entry its plug-in marked with ``DoNotCopy`` is not copied either. What is not copied is told.

The lamps and sensors assigned in a Siemens DALI-2 gateway are parameters, and left out of those a
copy gets (:meth:`PluginCopyMixin.parameters_to_copy`). Those of a Gira / Insta gateway are too: a
copy has them, but a pasted configuration leaves them on a DALI line that has its own."""

import contextlib
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.device import ComObject, Device
from xknxeditor.app.plugins.project.dali_data import is_dali_backup
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.paste import parameter_labels
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.beg_dali import (
    BLOB_NAME as BEG_DALI,
)
from xknxeditor.app.plugins.project.service_mixins.beg_dali import (
    beg_for_another_gateway,
    beg_record,
    is_beg_record,
)
from xknxeditor.app.plugins.project.service_mixins.carry_over import (
    ObjectSettings,
    matching_object,
    shortfall_text,
)
from xknxeditor.app.siemens_dali2_assignments import (
    has_assignments,
    mapping_parameter_ref_ids,
)
from xknxeditor.dali.backup_copy import for_another_gateway
from xknxeditor.dali.profiles import siemens_dali2_line_count
from xknxeditor.proj.core.dpt import normalize_datapoint_type
from xknxeditor.proj.core.events import COM_OBJECT_FLAGS
from xknxeditor.proj.core.service import BinaryDataEntry, ComObjectRef
from xknxeditor.proj.models import ComObject as ObjectRow
from xknxeditor.vendor.smarttouch.blob import BLOB_NAME as SMARTTOUCH

if TYPE_CHECKING:
    from xknxeditor.app.plugin_providers import (
        NativeGroupProvider,
        NativeObject,
        PluginProvider,
    )
    from xknxeditor.app.plugins.project.paste import Shortfall

__all__ = [
    "CopiedParameters",
    "OnLost",
    "OwnSettings",
    "PluginCopyMixin",
    "PluginData",
    "not_copied_text",
]

# Told what a copy does not get: the name of its source, and what it is.
OnLost = Callable[[str, str], None]

# The Siemens plug-ins' data: the sensors and control gears found, with their addresses.
_SIEMENS_DALI = ("BLOB_PARA", "Dali2DcaBinaryData")


# So many devices are named per thing not copied, the others only counted.
_MAX_NAMES = 5


def told_per_copy(what: str) -> bool:
    """Whether :data:`OnLost` is told ``what`` once per copy, so that it can be counted; the
    others can be told several times for one copy."""
    shortfalls: tuple[Shortfall, ...] = (
        "product_data",
        "medium",
        "current_line",
        "free_address",
    )
    return what in map(shortfall_text, shortfalls)


def not_copied_text(lost: Sequence[tuple[str, str]]) -> str:
    """What copies did not get (as :data:`OnLost` was told it), for the user; "" for nothing.
    Of many devices a few are named and the others counted."""
    copies: dict[str, Counter[str]] = {}
    for device, what in lost:
        devices = copies.setdefault(what, Counter())
        if device not in devices or told_per_copy(what):
            devices[device] += 1
    items = [f"{what} ({_names(devices)})" for what, devices in copies.items()]
    return S.COPY_NOT_COPIED.format(items=", ".join(items)) if items else ""


def _names(devices: Counter[str]) -> str:
    names = [
        name if count == 1 else f"{name} \N{MULTIPLICATION SIGN}{count}"
        for name, count in devices.items()
    ]
    shown = ", ".join(names[:_MAX_NAMES])
    more = sum(list(devices.values())[_MAX_NAMES:])
    if not more:
        return shown
    return S.COPY_AND_MORE_DEVICES(more).format(names=shown, count=more)


def _of_installation(name: str) -> bool:
    """Whether the entry tells which DALI devices are on the line of its gateway."""
    return is_dali_backup(name) or name in _SIEMENS_DALI or is_beg_record(name)


@dataclass(frozen=True)
class PluginData:
    """What the configuration plug-ins of a device keep in the project. ``provider`` is the
    editor's own for it, whose configuration decides on the group objects ``objects``, given with
    the stored fields it sets. ``groups`` are the group addresses the device links: the raw
    address by id. ``label`` names the device, ``address`` is its individual address."""

    label: str = ""
    address: str = ""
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


@dataclass(frozen=True)
class CopiedParameters:
    """The parameter values a copy of the device ``label`` gets, by reference, and the
    :func:`.paste.parameter_labels` that go with them. ``dali_devices`` tells that the device
    has assigned DALI devices, which are not among them."""

    label: str = ""
    values: tuple[tuple[str, str], ...] = ()
    dali_devices: bool = False
    labels: Mapping[str, Mapping[str, str]] = field(
        default_factory=dict[str, Mapping[str, str]]
    )

    def tell_lost(self, on_lost: OnLost | None) -> None:
        """Tell ``on_lost`` what a copy does not get; to call once per copy."""
        if self.dali_devices and on_lost is not None:
            on_lost(self.label, S.COPY_LOST_DALI_DEVICES)


@dataclass(frozen=True)
class OwnSettings:
    """The settings of the group objects of a device configured through a plug-in, without those
    the plug-in gives them. ``roles`` tells by reference what each object is in the
    configuration: the application, the provider and the plug-in's own name of it. It is empty
    when the configuration cannot be read; ``settings`` then holds those of the plug-in too."""

    settings: tuple[ObjectSettings, ...]
    roles: Mapping[str, tuple[str, ...]]


def _datapoint_type(value: str | None) -> str | None:
    """To compare; an imported one can name several types."""
    try:
        return normalize_datapoint_type(value)
    except ValueError:
        return value


def _without_defaults(
    wanted: ObjectSettings, default: "NativeObject"
) -> ObjectSettings:
    """What the user changed of the settings the plug-in gives as ``default``."""
    datapoint_type = _datapoint_type(wanted.datapoint_type)
    return replace(
        wanted,
        flags={
            name: None
            if value == default.flags.get(name.removesuffix("_flag"))
            else value
            for name, value in wanted.flags.items()
        },
        priority=None
        if wanted.priority == default.default_priority
        else wanted.priority,
        datapoint_type=None
        if datapoint_type == _datapoint_type(default.dpt)
        else wanted.datapoint_type,
        texts={
            name: value
            for name, value in wanted.texts.items()
            if name != "text_override" or value != default.text
        },
    )


def _has(co: ComObject, stored: ObjectRow, wanted: ObjectSettings) -> bool:
    """Whether the group object is already set as ``wanted``, apart from the description."""
    texts = {"text_override": co.name, "function_text_override": co.function_text}
    return (
        all(
            value is None or getattr(co.flags, name.removesuffix("_flag")) == value
            for name, value in wanted.flags.items()
        )
        and wanted.priority in (None, co.priority)
        and (
            not wanted.datapoint_type
            or _datapoint_type(wanted.datapoint_type)
            in (
                _datapoint_type(stored.datapoint_type_override),
                _datapoint_type(co.dpt.code),
            )
        )
        and all(
            value in (getattr(stored, name), texts.get(name))
            for name, value in wanted.texts.items()
        )
    )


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

    def parameters_to_copy(self, node_id: int) -> CopiedParameters | None:
        """The parameter values of the device for a copy of it, without the lamps and sensors
        assigned in a Siemens DALI-2 gateway: a copy is on another DALI line. None when the
        device does not exist, or is such a gateway whose assignments cannot be told apart."""
        row = self._device_row(node_id)
        if row is None:
            return None
        values = tuple((p.ref_id, p.value) for p in row.parameters)
        labels = parameter_labels(row)
        label = self._source_label(row)
        app = self._resolve_app(
            row.hardware2program_ref_id, row.application_program_ref_id
        )
        # Asked first: the device of any other application need not be built.
        if app is None or not siemens_dali2_line_count(app.id):
            return CopiedParameters(label, values, labels=labels)
        device = self.find_device_by_node_id(node_id)
        if device is None or device.dynamic_ui is None:
            return None
        excluded = mapping_parameter_ref_ids(device)
        return CopiedParameters(
            label,
            tuple((ref, value) for ref, value in values if ref not in excluded),
            has_assignments(device),
            {ref: own for ref, own in labels.items() if ref not in excluded},
        )

    def plugin_data(self, node_id: int) -> PluginData:
        """The plug-in data of the device, for :meth:`copy_plugin_data`."""
        from xknxeditor.app.plugin_providers import provider_for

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
            address=address or "",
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

    def _object_roles(
        self, device: Device
    ) -> "dict[str, tuple[NativeObject, tuple[str, ...]]] | None":
        """The group objects as the device's plug-in gives them, with their role (see
        :class:`OwnSettings`), by reference; None when its configuration cannot be read."""
        from xknxeditor.app.plugin_providers import ObjectDefaultsProvider, provider_for

        if self.is_carel(device):
            return self.carel_object_roles(device)
        try:
            provider = provider_for(device)
            if provider is None or device.app is None:
                return None
            defaults = (
                provider.object_defaults(device)
                if isinstance(provider, ObjectDefaultsProvider)
                else provider.read(device).objects
            )
        except ValueError as error:
            self._log.warning(
                "plug-in configuration cannot be read",
                device=device.node_id,
                error=str(error),
            )
            return None
        app, kind = device.app.id, provider.id
        return {
            obj.reference: (obj, (app, kind, obj.key, obj.size, obj.dpt, obj.text))
            for obj in defaults
        }

    def own_object_settings(self, device: Device) -> OwnSettings | None:
        """What the user changed on the group objects of a device configured through a plug-in
        or of a Carel gateway; None for another device."""
        data = self.plugin_data(device.node_id)
        if data.provider is None and not self.is_carel(device):
            return None
        settings = [
            self._changeable(device, s, data) for s in self.object_settings(device)
        ]
        roles = self._object_roles(device)
        if roles is None:
            return OwnSettings(tuple(settings), {})
        return OwnSettings(
            tuple(
                _without_defaults(wanted, roles[wanted.reference][0])
                if wanted.reference in roles
                else wanted
                for wanted in settings
            ),
            {reference: role for reference, (_obj, role) in roles.items()},
        )

    def _changeable(
        self, device: Device, wanted: ObjectSettings, data: PluginData
    ) -> ObjectSettings:
        """The settings without those the device's plug-in (``data``) lets nobody change, and with
        the flags that count although the project does not store them."""
        if data.holds_links:
            # The controls of the panel decide on them.
            return replace(wanted, flags={}, priority=None)
        if getattr(data.provider, "fixed_priority", None) is not None:
            wanted = replace(wanted, priority=None)
        co = device.find_com_object(wanted.reference)
        shows_flags = getattr(data.provider, "shows_object_flags", False)
        if co is None or not (shows_flags or self.is_carel(device)):
            return wanted
        shown = {
            name: getattr(co.flags, name.removesuffix("_flag"))
            if value is None
            else value
            for name, value in wanted.flags.items()
        }
        return replace(wanted, flags=shown)

    def own_settings_for(
        self, node_id: int, own: OwnSettings
    ) -> tuple[list[ObjectSettings], list[ObjectSettings]]:
        """The settings another device takes from ``own``, for :meth:`apply_object_settings`, and
        those it does not take. An object that is the same one in the configuration of both takes
        all of them, another one of the same number and size only the description: what was set on
        it has another meaning there. Not named are values the object has anyway."""
        device = self.find_device_by_node_id(node_id)
        row = self._device_row(node_id)
        if device is None or row is None:
            return [], list(own.settings)
        roles = (self._object_roles(device) or {}) if own.roles else {}
        rows = {co.id: co for co in row.com_objects}
        objects = device.get_visible_com_objects()
        taken: list[ObjectSettings] = []
        left: list[ObjectSettings] = []
        for wanted in own.settings:
            co = matching_object(objects, wanted.number, wanted.size)
            role = own.roles.get(wanted.reference)
            if co is None or (
                role is not None and co.id in roles and roles[co.id][1] == role
            ):
                taken.append(wanted)
                continue
            taken.append(
                replace(wanted, flags={}, priority=None, datapoint_type=None, texts={})
            )
            if co.db_id is None or not _has(co, rows[co.db_id], wanted):
                left.append(wanted)
        return taken, left

    def keep_own_object_settings(self, node_id: int, own: OwnSettings) -> None:
        """Leave the priority, the datapoint type and the texts of the group objects as they were
        on the device (``own``, taken before) although plug-in data was copied to it: a
        configuration brings those the user set on the source. An object that is another one in
        the new configuration has those of the plug-in. Not one undo step on its own."""
        device = self.find_device_by_node_id(node_id)
        row = self._device_row(node_id)
        roles = self._object_roles(device) if device is not None else None
        copied = self.own_object_settings(device) if device is not None else None
        if device is None or row is None or roles is None or copied is None:
            return
        rows = {co.id: co for co in row.com_objects}
        kept = {
            (wanted.number, wanted.size): wanted
            for wanted in self.own_settings_for(node_id, own)[0]
        }
        for new in copied.settings:
            co = device.find_com_object(new.reference)
            if co is None or co.db_id is None or new.reference not in roles:
                continue
            default = roles[new.reference][0]
            old = kept.get((new.number, new.size))
            priority = old.priority if old is not None else None
            datapoint_type = old.datapoint_type if old is not None else None
            text = old.texts.get("text_override") if old is not None else None
            errors = self._set_plugin_object(
                node_id,
                new.reference,
                replace(
                    new,
                    flags={},
                    priority=None
                    if priority == new.priority
                    else priority or default.default_priority,
                    datapoint_type=None
                    if datapoint_type == new.datapoint_type
                    else datapoint_type or default.dpt,
                ),
            )
            if errors:
                self._log.warning(
                    "group object settings not kept",
                    device=node_id,
                    object=new.number,
                    error="; ".join(errors),
                )
            if text != new.texts.get("text_override"):
                self._set_object_fields(
                    rows[co.db_id], {"text_override": text or default.text or None}
                )
        self._bump_device(node_id)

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
        # The entries B.E.G.'s DALI app reads; another one is out of date.
        beg_source = beg_record(data.entries, data.address)
        address = self._svc.individual_address(self._pid, node_id) or ""
        beg_own = beg_record(own.values(), address)
        for entry in data.entries:
            name = S.COPY_LOST_PLUGIN_DATA.format(name=entry.name)
            has_own = entry.name in own and bool(own[entry.name].data)
            if is_beg_record(entry.name):
                if entry is not beg_source:
                    continue
                has_own = beg_own is not None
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
            except ValueError as error:
                self._log.warning(
                    "plug-in data cannot be copied", name=entry.name, error=str(error)
                )
                lost(name)
                continue
            # Under the name the app gives it now.
            stored = BEG_DALI if is_beg_record(entry.name) else entry.name
            copied[stored] = replace(entry, name=stored, data=payload)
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
        self._bump_device(node_id)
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
        from xknxeditor.app.plugin_blob_readers.triton_lcd import (
            BLOB_NAME as TRITON_LCD,
        )
        from xknxeditor.app.plugin_providers import CopyProvider

        assert self._pid is not None
        if not entry.data:
            return entry.data, {}
        address = self._svc.individual_address(self._pid, node_id) or ""
        if is_dali_backup(entry.name):
            payload, found = for_another_gateway(
                entry.data,
                individual_address=address,
                project=self._project_name_for_keyring(),
            )
            if found:
                lost(S.COPY_LOST_DALI_DEVICES)
            return payload, {}
        if is_beg_record(entry.name):
            device = self.find_device_by_node_id(node_id)
            if device is None or device.app is None:
                raise ValueError("Device no longer exists")
            payload, found = beg_for_another_gateway(entry.data, address, device.app.id)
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
        self._bump_device(node_id)
