"""What a device takes over from another one besides parameters and links: the settings of the
group objects (Replace Device; Paste Configuration: their flags), what belongs to the place
where it is installed (Replace Device), and the IP settings, channel names and texts of the
additional addresses (every copy)."""

import xml.etree.ElementTree as ET
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from xknxeditor.app.device import ComObject, Device, com_object_display_name
from xknxeditor.app.dpt import dpt_from_token, lookup_or_make_dpt
from xknxeditor.app.plugins.project.application_update import channel_names
from xknxeditor.app.plugins.project.dali_data import (
    is_saved_dali_data,
    plugin_data_name,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.object_meaning import ObjectMeaning
from xknxeditor.app.plugins.project.paste import (
    device_attributes,
    device_row,
    device_texts,
)
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.proj.core.addressing import format_ga
from xknxeditor.proj.core.events import COM_OBJECT_FLAGS, additional_address_entries
from xknxeditor.proj.core.ip_settings import (
    ASSIGN_FIXED,
    known_address,
    next_free_address,
)
from xknxeditor.proj.models import ComObject as ObjectRow
from xknxeditor.proj.models import Device as DeviceRow
from xknxeditor.vendor.mdt import SYMBOL_APPS

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.paste import Shortfall
    from xknxeditor.app.plugins.project.service_mixins.plugin_copy import OnLost
    from xknxeditor.proj.core.service import DeviceSettings

__all__ = [
    "CarryOverMixin",
    "CopiedData",
    "DevicePlace",
    "ObjectSettings",
    "shortfall_text",
]

_ADDITIONAL_TEXTS = ("name", "description", "comment")


def shortfall_text(shortfall: "Shortfall") -> str:
    """What the copy of a device lacks, and why, as :data:`OnLost` is told it."""
    if shortfall == "product_data":
        return S.COPY_LOST_DEVICE
    if shortfall == "current_line":
        return S.COPY_LOST_CURRENT_LINE.format(
            setting=S.CURRENT_LINE, tab=S.PANEL_DEVICE
        )
    if shortfall == "free_address":
        return S.COPY_LOST_ADDRESS
    return S.COPY_LOST_LINE


@dataclass(frozen=True)
class ObjectSettings:
    """What was set on a group object, besides its links; None is the application's default.
    ``number`` and ``size`` find the object on another device, ``label`` names it."""

    number: int
    size: str
    label: str
    flags: dict[str, bool | None]
    priority: str | None
    datapoint_type: str | None
    description: str | None
    # The stored fields of a renamed object.
    texts: dict[str, str]
    acknowledges: str | None
    # The group object of the application.
    reference: str = ""

    @property
    def any_set(self) -> bool:
        return bool(
            any(value is not None for value in self.flags.values())
            or self.priority
            or self.datapoint_type
            or self.description
            or self.texts
        )

    def flags_only(self) -> "ObjectSettings":
        """Only the flags of these settings."""
        return replace(
            self,
            priority=None,
            datapoint_type=None,
            description=None,
            texts={},
            acknowledges=None,
        )


@dataclass(frozen=True)
class DevicePlace:
    """What a device has because of the place where it is installed. ``lost`` names what a
    replacement cannot take over."""

    space_id: int | None
    segment_id: int | None
    # (trade id, place in the trade)
    trades: tuple[tuple[int, int], ...]
    texts: dict[str, Any]
    attributes: dict[str, str]
    additional_addresses: tuple[dict[str, Any], ...]
    ip_config: dict[str, str]
    secure: bool
    lost: tuple[str, ...]


@dataclass(frozen=True)
class CopiedData:
    """What a new device has from the one it is a copy of, besides its parameters. ``lost`` names
    what it does not get."""

    ip_config: dict[str, str] | None = None
    # The ``<ChannelInstances>`` as stored.
    channel_instances: str = ""
    # Of each additional address, in order.
    additional_texts: tuple[dict[str, str], ...] = ()
    lost: tuple[str, ...] = ()


def copied_channels(raw: str | None, *, include_active: bool) -> str:
    """The stored ``<ChannelInstances>`` for a copy, "" for none. Without ``include_active`` it
    does not say which channels are active, which the parameters decide."""
    if not raw:
        return ""
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return ""
    if not len(root):
        return ""
    if include_active:
        return raw
    for channel in root:
        channel.attrib.pop("IsActive", None)
    return ET.tostring(root, encoding="unicode")


def matching_object(
    objects: Iterable[ComObject], number: int, size: str
) -> ComObject | None:
    """The stored one of ``objects`` with this number, unless its size is another one."""
    for co in objects:
        if co.number == number and co.db_id is not None:
            differs = bool(size and co.object_size and size != co.object_size)
            return None if differs else co
    return None


def _has_tunnel_settings(bus_interfaces: str | None) -> bool:
    """Whether a tunnel in the ``<BusInterfaces>`` has a name, a password or group addresses."""
    if not bus_interfaces:
        return False
    try:
        root = ET.fromstring(bus_interfaces)
    except ET.ParseError:
        return False
    return any(
        set(element.attrib) - {"RefId"} or len(element)
        for element in root.iter("BusInterface")
    )


def _has_own_tunnels(bus_interfaces: str | None) -> bool:
    """Whether a tunnel in the ``<BusInterfaces>`` has something a copy lacks: a text or group
    addresses. A copy has passwords of its own."""
    if not bus_interfaces:
        return False
    try:
        root = ET.fromstring(bus_interfaces)
    except ET.ParseError:
        return False
    return any(
        element.get("Name") or element.get("Description") or len(element)
        for element in root.iter("BusInterface")
    )


class CarryOverMixin(Declared):
    def _device_row(self, node_id: int) -> DeviceRow | None:
        if self._pid is None:
            return None
        return self._svc.row(self._pid, DeviceRow, node_id)

    def object_settings(self, device: Device) -> list[ObjectSettings]:
        """The settings of the device's visible group objects."""
        row = self._device_row(device.node_id)
        if self._pid is None or row is None:
            return []
        rows = {co.id: co for co in row.com_objects}
        # Set by an early version, which did not store that it was set.
        early = self._svc.com_object_flags_set(self._pid)

        def flag(co: ObjectRow, name: str) -> bool | None:
            value: bool | None = getattr(co, f"{name}_override")
            if value is None and name in early.get(co.id, ()):
                value = getattr(co, name)
            return value

        found: list[ObjectSettings] = []
        for co in device.get_visible_com_objects():
            stored = rows.get(co.db_id) if co.db_id is not None else None
            if stored is None:
                continue
            found.append(
                ObjectSettings(
                    number=co.number,
                    size=co.object_size,
                    label=f"#{co.number} {com_object_display_name(co)}",
                    flags={
                        name: flag(stored, name) for name in sorted(COM_OBJECT_FLAGS)
                    },
                    priority=stored.priority,
                    datapoint_type=stored.datapoint_type_override,
                    description=stored.description_override,
                    texts={
                        name: value
                        for name in ("text_override", "function_text_override")
                        if (value := getattr(stored, name))
                    },
                    acknowledges=stored.acknowledges,
                    reference=co.id,
                )
            )
        return found

    def object_meanings(self, device: Device) -> dict[str, ObjectMeaning]:
        """What the device's visible group objects are in its product, or in the configuration
        of its plug-in, by reference (see :func:`.object_meaning.differences`). Evaluates the
        parameters, so keep the result."""
        product = device.product_com_objects()
        roles = self._object_roles(device) or {}
        found: dict[str, ObjectMeaning] = {}
        for co in device.get_visible_com_objects():
            given = product.get(co.id)
            name = co.name if given is None else given.name
            function = co.function_text if given is None else given.function_text
            types = (
                co.supported_dpts
                if given is None
                else [lookup_or_make_dpt(code) for code in given.dpt_codes]
            )
            flags = co.flags if given is None else given
            transmits, writable = flags.transmit, flags.write
            if device.native_objects is not None and not co.text_override:
                # The plug-in names it.
                name = co.name
            if co.id in roles:
                role = roles[co.id][0]
                name = role.text or name
                types = [dpt_from_token(role.dpt)] if role.dpt else types
                transmits = role.flags.get("transmit", transmits)
                writable = role.flags.get("write", writable)
            found[co.id] = ObjectMeaning(
                (name, function), tuple(types), transmits, writable
            )
        return found

    def apply_object_settings(
        self, node_id: int, settings: Sequence[ObjectSettings], *, reset: bool
    ) -> list[ObjectSettings]:
        """Give the device's group objects with the same number and size ``settings``. With
        ``reset`` a flag they leave to the application is no longer set on the device either
        (unless a plug-in configures it); all else they do not have stays. Returns the settings
        an object of the device does not take (a device configured through a plug-in). Not one
        undo step on its own."""
        device = self.find_device_by_node_id(node_id)
        row = self._device_row(node_id)
        if self._pid is None or device is None or row is None:
            return []
        from xknxeditor.app.plugin_providers import provider_for

        try:
            plugin = provider_for(device) is not None
        except ValueError:
            plugin = True
        rows = {co.id: co for co in row.com_objects}
        objects = device.get_visible_com_objects()
        early = self._svc.com_object_flags_set(self._pid) if reset else {}
        refused: list[ObjectSettings] = []
        # Of all objects, stored together.
        flags: list[tuple[int, str, bool | None, str]] = []
        for wanted in settings:
            if not (wanted.any_set or reset):
                continue
            co = matching_object(objects, wanted.number, wanted.size)
            stored = rows.get(co.db_id) if co is not None and co.db_id else None
            if co is None or stored is None:
                continue
            if plugin:
                errors = self._set_plugin_object(node_id, co.id, wanted)
            else:
                target = self._object_history_target_of(stored.id)
                flags += [
                    (stored.id, name, value, target)
                    for name, value in wanted.flags.items()
                    if value is not None
                    or (
                        reset
                        and (
                            getattr(stored, f"{name}_override") is not None
                            or name in early.get(stored.id, ())
                        )
                    )
                ]
                errors = self._set_object(stored, wanted, target)
            if errors:
                self._log.warning(
                    "group object settings not taken over",
                    device=node_id,
                    object=wanted.number,
                    error="; ".join(errors),
                )
                refused.append(wanted)
            self._set_object_texts(stored, wanted)
        self._svc.set_com_object_flags(self._pid, flags)
        self._bump_device(node_id)
        return refused

    def _set_object(
        self, stored: ObjectRow, wanted: ObjectSettings, target: str
    ) -> list[str]:
        """The priority and the datapoint type; returns why one cannot be set."""
        assert self._pid is not None
        errors: list[str] = []
        if wanted.priority:
            try:
                self._svc.set_com_object_priority(
                    self._pid, stored.id, wanted.priority, target=target
                )
            except ValueError as error:
                errors.append(str(error))
        if wanted.datapoint_type:
            try:
                self._svc.set_com_object_datapoint_type(
                    self._pid, stored.id, wanted.datapoint_type, target=target
                )
            except ValueError:
                # As imported, e.g. several types: kept as it is, like in a duplicate.
                self._set_object_fields(
                    stored, {"datapoint_type_override": wanted.datapoint_type}
                )
        return errors

    def _set_plugin_object(
        self, node_id: int, reference: str, wanted: ObjectSettings
    ) -> list[str]:
        """Through the edits of the user interface, which keep the configuration of the plug-in
        in step; returns why it refuses one. Each builds the device again."""
        errors: list[str] = []

        def edit(setter: Callable[..., None], *values: Any) -> None:
            device = self.find_device_by_node_id(node_id)
            assert device is not None
            try:
                setter(device, reference, *values)
            except ValueError as error:
                errors.append(str(error))

        for name, value in wanted.flags.items():
            if value is not None:
                edit(self.set_flag, name.removesuffix("_flag"), value)
        if wanted.priority:
            edit(self.set_com_object_priority, wanted.priority)
        if wanted.datapoint_type:
            edit(self.set_com_object_datapoint_type, wanted.datapoint_type)
        return errors

    def _set_object_texts(self, stored: ObjectRow, wanted: ObjectSettings) -> None:
        assert self._pid is not None
        if wanted.description:
            self._svc.set_com_object_description(
                self._pid,
                stored.id,
                wanted.description,
                target=self._object_history_target_of(stored.id),
            )
        self._set_object_fields(stored, wanted.texts)

    def _set_object_fields(self, stored: ObjectRow, values: Mapping[str, Any]) -> None:
        """Store the ``values`` the group object does not have yet."""
        assert self._pid is not None
        new = {k: v for k, v in values.items() if getattr(stored, k) != v}
        if new:
            self._svc.set_fields(self._pid, [["com_object", stored.id, new]])

    def set_acknowledged(self, com_object_id: int, acknowledges: str) -> None:
        """Let a group object acknowledge the group addresses another one does (as stored)."""
        if self._pid is not None:
            self._svc.set_fields(
                self._pid,
                [["com_object", com_object_id, {"acknowledges": acknowledges}]],
            )

    def copied_data(self, source: DeviceRow, *, include_active: bool) -> CopiedData:
        """What a copy of ``source`` made now gets (see :class:`CopiedData`); ``include_active``:
        see :func:`copied_channels`."""
        subtrees = source.extra_subtrees or {}
        ip_config, lost = self._copied_ip_config(source)
        if _has_own_tunnels(subtrees.get("BusInterfaces")):
            lost.append(S.TOOLS_REPLACE_TUNNELS)
        return CopiedData(
            ip_config=ip_config,
            channel_instances=copied_channels(
                subtrees.get("ChannelInstances"), include_active=include_active
            ),
            additional_texts=tuple(
                {key: entry[key] for key in _ADDITIONAL_TEXTS}
                for entry in additional_address_entries(source)
            ),
            lost=tuple(lost),
        )

    def _copied_ip_config(
        self, source: DeviceRow
    ) -> tuple[dict[str, str] | None, list[str]]:
        """The IP settings of a copy of ``source`` and what it does not get. The MAC address and
        an address the network assigned stay with the source; a fixed one becomes the next one of
        its network no device of the project has."""
        config = source.ip_config or {}
        known = {
            key: value
            for key in ("IPAddress", "SubnetMask", "DefaultGateway")
            if (value := known_address(config.get(key)))
        }
        fixed = config.get("Assign") == ASSIGN_FIXED
        settings = self.ip_settings(source.id)
        if settings is None:
            return None, [S.CONFIGURE_IP_CONFIG] if fixed or known else []
        copied = {"Assign": config["Assign"]} if config.get("Assign") else {}
        address = known.pop("IPAddress", None)
        lost: list[str] = []
        if address and fixed and settings.tool_managed:
            free = next_free_address(
                address, known.get("SubnetMask", ""), self._used_ip_addresses()
            )
            if free is None:
                lost.append(S.CONFIGURE_IP_ADDRESS)
            else:
                copied["IPAddress"] = free
        return {**copied, **known} or None, lost

    def _used_ip_addresses(self) -> set[str]:
        """The IP addresses of the project's devices, fixed or last assigned, and of their default
        gateways."""
        if self._pid is None:
            return set()
        return {
            address.strip()
            for row in self._svc.devices(self._pid)
            for key in ("IPAddress", "DefaultGateway")
            if (address := (row.ip_config or {}).get(key))
        }

    def new_ip_addresses(self, known: Collection[int]) -> dict[int, str]:
        """The fixed IP addresses of the devices that are not ``known`` (node ids), as copies
        made since got them, by node id."""
        if self._pid is None:
            return {}
        return {
            row.id: address
            for row in self._svc.devices(self._pid)
            if row.id not in known
            and (row.ip_config or {}).get("Assign") == ASSIGN_FIXED
            and (address := known_address((row.ip_config or {}).get("IPAddress")))
        }

    def tell_not_copied(
        self, source: DeviceRow, copy: DeviceRow, data: CopiedData, on_lost: "OnLost"
    ) -> None:
        """Tell ``on_lost`` what ``copy`` did not get of ``source``."""
        if self._pid is None:
            return
        label = self._source_label(source)
        for what in data.lost:
            on_lost(label, what)
        missing = data.additional_texts[len(copy.additional_addresses) :]
        if any(any(texts.values()) for texts in missing):
            on_lost(label, S.CONFIGURE_ADDITIONAL_ADDRESSES)

    def tell_shortfall(
        self, source: DeviceRow, shortfall: "Shortfall", *, on_lost: "OnLost | None"
    ) -> None:
        """Tell ``on_lost`` that ``source`` has no copy, or its copy no line or address."""
        if on_lost is not None:
            on_lost(self._source_label(source), shortfall_text(shortfall))

    def _source_label(self, source: DeviceRow) -> str:
        """The device a copy is made of, as :data:`OnLost` is told it."""
        address = (
            self._svc.individual_address(self._pid, source.id)
            if self._pid is not None
            else None
        )
        return " ".join(filter(None, [address, source.name or source.product_name]))

    def device_place(self, node_id: int) -> DevicePlace | None:
        """What a replacement of the device takes over with :meth:`take_over_place`."""
        row = self._device_row(node_id)
        if row is None:
            return None
        return DevicePlace(
            space_id=row.space_id,
            segment_id=row.segment_id,
            trades=tuple((link.trade_id, link.order) for link in row.trade_links),
            texts=device_texts(row),
            attributes=device_attributes(row),
            additional_addresses=tuple(additional_address_entries(row)),
            ip_config=dict(row.ip_config or {}),
            secure=self.secure_commissioning_of(node_id),
            lost=tuple(self._not_taken_over(row)),
        )

    def _not_taken_over(self, row: DeviceRow) -> list[str]:
        """Names what the device has that a replacement does not get."""
        assert self._pid is not None
        subtrees = row.extra_subtrees or {}
        lost = self._hidden_links(row)
        if channel_names(subtrees.get("ChannelInstances")):
            lost.append(S.TOOLS_REPLACE_CHANNEL_NAMES)
        if _has_tunnel_settings(subtrees.get("BusInterfaces")):
            lost.append(S.TOOLS_REPLACE_TUNNELS)
        if subtrees.get("RfFastAckSlots"):
            lost.append("RF Fast Ack")
        if self._svc.p2p_security(self._pid, row.id):
            lost.append(S.TOOLS_REPLACE_P2P_LINKS)
        # The replacement has that of its template, if any.
        lost += dict.fromkeys(
            plugin_data_name(entry.name)
            for entry in row.binary_data
            if entry.data and is_saved_dali_data(entry.name)
        )
        lost += dict.fromkeys(
            plugin_data_name(entry.app_id)
            for entry in row.addin_data
            if entry.app_id in SYMBOL_APPS
        )
        return lost

    def _hidden_links(self, row: DeviceRow) -> list[str]:
        """The group objects with links the device does not show, e.g. from an import."""
        device = self.find_device_by_node_id(row.id)
        if device is None:
            return []
        shown = {co.db_id for co in device.get_visible_com_objects()}
        names: list[str] = []
        for co in row.com_objects:
            if co.id in shown or not co.links:
                continue
            addresses = [
                format_ga(link.group_address.address, self.group_address_style)
                for link in co.links
            ]
            reference = co.instance_ref_id or "_".join(co.ref_id.split("_")[2:])
            label = ", ".join([co.text_override or reference, *addresses])
            names.append(S.TOOLS_REPLACE_NO_OBJECT.format(object=label))
        return names

    def device_settings(self, node_id: int) -> "DeviceSettings | None":
        """What is set on the device now, to tell later whether it was changed since."""
        if self._device_row(node_id) is None or self._pid is None:
            return None
        return self._svc.device_settings(self._pid, node_id)

    def take_over_place(self, node_id: int, place: DevicePlace) -> list[str]:
        """Put the device where the one ``place`` is from was, which is no longer in the
        project, with its texts, additional addresses and IP settings. Returns what it could
        not take over. Not one undo step on its own."""
        row = self._device_row(node_id)
        if self._pid is None or row is None:
            return []
        lost = list(place.lost)
        fields = {**place.texts, "space_id": place.space_id}
        attributes = dict(place.attributes)
        if row.segment_id != place.segment_id:
            # A wired device for one of an RF segment goes to the main segment of the line.
            attributes.pop("IsRFRetransmitter", None)
        self._svc.set_fields(self._pid, [device_row(row, fields, attributes)])
        for trade_id, order in place.trades:
            self._svc.add_trade_device(self._pid, trade_id, node_id, order=order)
        device = self.find_device_by_node_id(node_id)
        if place.additional_addresses and device is not None:
            self._svc.take_over_additional_addresses(
                self._pid,
                node_id,
                place.additional_addresses,
                self.additional_address_count(device),
            )
            taken = len(self._svc.additional_addresses(self._pid, node_id))
            if any(any(entry.values()) for entry in place.additional_addresses[taken:]):
                lost.append(S.CONFIGURE_ADDITIONAL_ADDRESSES)
        self._bump()
        if place.secure and not self.secure_commissioning_of(node_id):
            lost.append(S.CONFIGURE_SECURE_COMMISSIONING)
        if not self._take_over_ip(node_id, place.ip_config):
            lost.append(S.CONFIGURE_IP_CONFIG)
        return lost

    def _take_over_ip(self, node_id: int, config: dict[str, str]) -> bool:
        """The IP settings of the replaced device, not its MAC address. False when the device
        cannot have them, or takes a fixed address from its parameters."""
        addresses = [
            known_address(config.get(key))
            for key in ("IPAddress", "SubnetMask", "DefaultGateway")
        ]
        fixed = config.get("Assign") == ASSIGN_FIXED
        if not fixed and not any(addresses):
            return True
        settings = self.ip_settings(node_id)
        if settings is None or (fixed and not settings.tool_managed):
            return False
        address, mask, gateway = addresses
        error = self.set_ip_settings(
            node_id,
            assign=config.get("Assign"),
            ip_address=address,
            subnet_mask=mask,
            default_gateway=gateway,
        )
        return error is None
