"""What a device takes over from another one besides parameters and links: the settings of the
group objects (Replace Device; Paste Configuration: their flags) and what belongs to the place
where it is installed (Replace Device)."""

import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from editor_gui.device import ComObject, Device, com_object_display_name
from editor_gui.plugins.project.application_update import named_channels
from editor_gui.plugins.project.paste import (
    device_attributes,
    device_row,
    device_texts,
)
from editor_gui.plugins.project.service_mixins._declared import Declared
from editor_gui.plugins.project.strings import S
from xknxeditor.proj.core.addressing import format_ga
from xknxeditor.proj.core.events import COM_OBJECT_FLAGS, additional_address_entries
from xknxeditor.proj.core.ip_settings import ASSIGN_FIXED, known_address
from xknxeditor.proj.models import ComObject as ObjectRow
from xknxeditor.proj.models import Device as DeviceRow

__all__ = ["CarryOverMixin", "DevicePlace", "ObjectSettings"]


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
                )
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
        from editor_gui.plugin_providers import provider_for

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
        self._bump()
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

    def has_plugin_data(self, node_id: int) -> bool:
        """Whether the device has data of a configuration plug-in, which a copy does not get."""
        row = self._device_row(node_id)
        return row is not None and any(entry.data for entry in row.binary_data)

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
        if named_channels(subtrees.get("ChannelInstances")):
            lost.append(S.TOOLS_REPLACE_CHANNEL_NAMES)
        if _has_tunnel_settings(subtrees.get("BusInterfaces")):
            lost.append(S.TOOLS_REPLACE_TUNNELS)
        if subtrees.get("RfFastAckSlots"):
            lost.append("RF Fast Ack")
        if self._svc.p2p_security(self._pid, row.id):
            lost.append(S.TOOLS_REPLACE_P2P_LINKS)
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
