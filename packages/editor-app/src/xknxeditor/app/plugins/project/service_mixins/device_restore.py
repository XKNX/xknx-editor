"""One device of a project backup, brought back into the open project."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Literal, cast

from xknxeditor.app.concurrency import raise_on_refusal
from xknxeditor.app.plugins.project.application_update import channel_names
from xknxeditor.app.plugins.project.medium_text import medium_error_text
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.proj import ProjectService as CoreProjectService
from xknxeditor.proj.core.addressing import format_ga
from xknxeditor.proj.core.medium import MediumError

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.proj.core.device_restore import StoredDevice, StoredDeviceInfo

__all__ = [
    "DeviceNotRestored",
    "DeviceRestoreMixin",
    "LeftOutLink",
    "NotRestored",
    "RestoredDevice",
]

# Why a link was left out: the project has the group address no more, or it is secured and the
# device is not commissioned securely.
LeftOutReason = Literal["deleted", "secured"]
# What of a device a restore could not bring back:
# - "individual_address": a device added again has none, as another one uses it
# - "additional_addresses": those of them another device uses
# - "room": it is in none, as the room it was in is not in the project any more
# - "serial_number": another device has it by now; the KNX Secure data is left out with it
# - "knx_secure": the project has no password to store the keys with
# - "product_data": neither the catalog nor the backup has it, so the device cannot be edited
# - "plugin_data": the group addresses in it could not be changed, so it was removed
# - "parameter_labels", "channel_names", "rf_fast_ack": as an import brought them
NotRestored = Literal[
    "individual_address",
    "additional_addresses",
    "room",
    "serial_number",
    "knx_secure",
    "product_data",
    "plugin_data",
    "parameter_labels",
    "channel_names",
    "rf_fast_ack",
]


class DeviceNotRestored(ValueError):
    """Why a device of a backup cannot be restored; nothing was changed."""


@dataclass(frozen=True)
class LeftOutLink:
    """A link of the device in the backup that it did not get: the number of the group object
    (None when the product data is missing), its name and the group address as printed."""

    number: int | None
    name: str
    group_address: str
    reason: LeftOutReason


@dataclass(frozen=True)
class RestoredDevice:
    """What a restore of one device did. ``created``: the project did not have it any more.
    ``changed`` is False when it was in that state already; there is no undo step then."""

    node_id: int
    created: bool
    changed: bool
    left_out_links: tuple[LeftOutLink, ...] = ()
    not_restored: tuple[NotRestored, ...] = ()


class DeviceRestoreMixin(Declared):
    def devices_in_backup(
        self, stored: Path, password: str | None = None
    ) -> list[StoredDeviceInfo]:
        """The devices in the project file ``stored``, a copy of a backup that is not open, each
        with the same one in the open project. ``password`` is that of ``stored``. Changes
        nothing."""
        with self._io_lock:
            if self._pid is None:
                raise DeviceNotRestored("no project is open")
            return self._svc.stored_devices(self._pid, stored, password)

    def restore_device(
        self, stored: Path, device_id: int, password: str | None = None
    ) -> RestoredDevice:
        """Bring the device ``device_id`` of ``stored`` (see :meth:`devices_in_backup`) back into
        the open project, as one undo step: its application, parameters, group objects, plug-in
        data, name and description, and its links to the group addresses the project still has.

        A device the project has keeps its place, individual address, KNX Secure keys, serial
        number and IP settings, and counts as to be downloaded where something changed. One it has
        no more is added again on its line, and in its room when that is still there, with all it
        had; it counts as never downloaded. The product data the catalog lacks is taken from
        ``stored``.

        Raises ``KeyError`` for an unknown device and :class:`DeviceNotRestored` when it cannot be
        restored; nothing is changed then."""
        token = raise_on_refusal.set(True)
        try:
            with self._io_lock:
                return self._restore_from_backup(stored, device_id, password)
        except MediumError as error:
            raise DeviceNotRestored(medium_error_text(error)) from error
        except DeviceNotRestored:
            raise
        except ValueError as error:
            # A device is being programmed, or security tables have no room.
            raise DeviceNotRestored(str(error)) from error
        finally:
            raise_on_refusal.reset(token)

    def _restore_from_backup(
        self, stored: Path, device_id: int, password: str | None
    ) -> RestoredDevice:
        if self._pid is None:
            raise DeviceNotRestored("no project is open")
        pid = self._pid
        found = self._svc.stored_device(pid, stored, device_id, password)
        info, open_id = found.info, found.info.open_id
        label = " ".join(
            filter(None, [info.individual_address, info.name])
        ) or info.product.get("product_name", "")
        lost: set[NotRestored] = set()
        address: int | None = None
        if open_id is not None:
            self._edit_blocked(open_id)
        else:
            self._check_place(found, label)
            found, address = self._free_identity(found, lost)
        if not self._product_data_there(found):
            self._import_products_of(stored, password, found)
            if not self._product_data_there(found):
                lost.add("product_data")
        # What a calculation anew wrote is stored before the step, not after it.
        self._store_calculated()
        start = self._svc.cursor(pid)

        def restore() -> tuple[int, list[tuple[str, int]]]:
            with (
                self.whole_copy(),
                self.one_undo_step(
                    S.HISTORY_RESTORED_DEVICE.format(device=label),
                    structural=open_id is None,
                ),
            ):
                node_id = (
                    self._svc.add_stored_device(pid, found, address)
                    if open_id is None
                    else open_id
                )
                left_out = self._restore_settings(node_id, found, lost)
            return node_id, left_out

        made = self._checked_steps(restore, None)
        assert made is not None  # A refusal is raised here.
        node_id, left_out = made
        changed = self._svc.cursor(pid) != start
        if changed:
            self._forget_rejected_inputs({node_id})
            if open_id is None or not self._refresh_device(node_id):
                self._bump()
            else:
                self._bump(structural=False)
            # Calculated anew from the restored values, as after an undo.
            self._calculate_anew({node_id}, now=True)
        lost |= self._labels_lost(node_id, found)
        result = RestoredDevice(
            node_id,
            open_id is None,
            changed,
            self._left_out_links(node_id, left_out),
            tuple(sorted(lost)),
        )
        self._log.info(
            "device restored from a backup",
            device=node_id,
            created=result.created,
            changed=changed,
            links_left_out=len(left_out),
            not_restored=", ".join(result.not_restored),
        )
        return result

    def _check_place(self, found: StoredDevice, label: str) -> None:
        """Refuse a device whose line is gone, or takes it no more."""
        if found.line is None:
            return
        if found.segment_id is None:
            raise DeviceNotRestored(
                f"the project no longer has the line {found.line.area}.{found.line.line} of the "
                "device; create it first"
            )
        self.check_device_medium(
            found.info.hardware2program_ref_id, found.segment_id, label
        )

    def _free_identity(
        self, found: StoredDevice, lost: set[NotRestored]
    ) -> tuple[StoredDevice, int | None]:
        """The device to add again without what another one has by now, and the device number it
        gets."""
        assert self._pid is not None
        pid, segment_id, address = self._pid, found.segment_id, found.address
        if segment_id is None:
            address = None
        elif address is not None and not self._svc.device_number_free(
            pid, segment_id, address
        ):
            lost.add("individual_address")
            address = None
        if segment_id is not None and any(
            entry["address"] is not None
            and not self._svc.device_number_free(pid, segment_id, entry["address"])
            for entry in found.additional_addresses
        ):
            lost.add("additional_addresses")
        if found.has_room and found.space_id is None:
            lost.add("room")
        if found.secured_without_password:
            lost.add("knx_secure")
        if found.serial_number and any(
            row.serial_number == found.serial_number for row in self._svc.devices(pid)
        ):
            # The keys are those of the device with that number.
            lost.add("serial_number")
            found = found.without_identity()
        return found, address

    def _product_data_there(self, found: StoredDevice) -> bool:
        program = found.info.hardware2program_ref_id
        return (
            program is None
            or self._resolve_app(program, found.info.application_program_ref_id)
            is not None
            or self._without_application(program)
        )

    def _import_products_of(
        self, stored: Path, password: str | None, found: StoredDevice
    ) -> None:
        """Import the product data the backup carries into the catalog, until that has what the
        device needs. Best effort: without it the device is only not editable."""
        from xknxeditor.app.master_data import master_xml_bytes

        core = CoreProjectService()
        try:
            pid = core.open(stored, password)
            try:
                own_master = core.project(pid).knx_master_xml is not None
                archives = core.product_archives(
                    pid, None if own_master else master_xml_bytes()
                )
            finally:
                core.close(pid)
            # That of the devices added in the editor is the smaller one.
            for archive in reversed(archives):
                self._catalog.import_project_archive(archive)
                self.refresh_catalog_resolution()
                if self._product_data_there(found):
                    return
        except Exception as error:
            self._log.warning(
                "could not import the product data of a backup",
                error=f"{type(error).__name__}: {error}",
            )

    def _compiled_from_plugin_data(self, device: Device | None) -> bool:
        """Whether a download compiles the data of the device's configuration plug-in."""
        from xknxeditor.app.plugin_providers import provider_for

        if device is None:
            return False
        try:
            return provider_for(device) is not None
        except ValueError:
            return True

    def _restore_settings(
        self, node_id: int, found: StoredDevice, lost: set[NotRestored]
    ) -> list[tuple[str, int]]:
        """Give the device the settings and the links of ``found``; the links left out."""
        assert self._pid is not None
        info = found.info
        app = self._resolve_app(
            info.hardware2program_ref_id, info.application_program_ref_id
        )
        device = self.find_device_by_node_id(node_id)
        old_app = device.app if device is not None else None
        changes_app = old_app is not None and app is not None and old_app.id != app.id
        as_stored = cast(
            "Device",
            SimpleNamespace(
                app=app,
                binary_data=[
                    SimpleNamespace(name=name, data=data)
                    for name, data, _ref, _own in found.binary_data
                ],
            ),
        )
        self._svc.restore_device_settings(
            self._pid,
            node_id,
            found,
            plugin=self._compiled_from_plugin_data(device)
            or self._compiled_from_plugin_data(as_stored),
            bus_interfaces=self._changed_bus_interfaces(device, app)
            if changes_app and device is not None and app is not None
            else None,
        )
        if changes_app and app is not None:
            self._complete_ip_secrets(node_id, app, info.hardware2program_ref_id)
        left_out = self._svc.restore_device_links(self._pid, node_id, found)
        if left_out:
            self._bump_device(node_id)
            self._leave_out_of_plugin_data(
                node_id, {address for _key, address in left_out}, lost
            )
        return left_out

    def _leave_out_of_plugin_data(
        self, node_id: int, addresses: Collection[int], lost: set[NotRestored]
    ) -> None:
        """Let plug-in data that holds group addresses no longer hold ``addresses``, which the
        device does not link."""
        data = self.plugin_data(node_id)
        kept = {ga_id: ga_id for ga_id in data.groups}
        gone = {-1 - address: address for address in addresses}

        def not_copied(_label: str, _what: str) -> None:
            lost.add("plugin_data")

        self.copy_plugin_groups(
            node_id, kept, replace(data, groups={**data.groups, **gone}), not_copied
        )

    def _labels_lost(self, node_id: int, found: StoredDevice) -> set[NotRestored]:
        """What an import kept with the device in the backup and no edit can set."""
        row = self._device_row(node_id)
        if row is None:
            return set()
        lost: set[NotRestored] = set()
        labels = {p.ref_id: p.customized_text for p in row.parameters}
        if any(labels.get(ref) != text for ref, text in found.parameter_labels.items()):
            lost.add("parameter_labels")
        subtrees = row.extra_subtrees or {}
        names = channel_names(found.subtrees.get("ChannelInstances"))
        if names and names != channel_names(subtrees.get("ChannelInstances")):
            lost.add("channel_names")
        if "RfFastAckSlots" in found.subtrees and "RfFastAckSlots" not in subtrees:
            lost.add("rf_fast_ack")
        return lost

    def _left_out_links(
        self, node_id: int, left_out: list[tuple[str, int]]
    ) -> tuple[LeftOutLink, ...]:
        if not left_out or self._pid is None:
            return ()
        device = self.find_device_by_node_id(node_id)
        objects = {co.id: co for co in device.com_objects} if device is not None else {}
        there = {ga.address for ga in self._svc.group_addresses(self._pid)}
        links: list[LeftOutLink] = []
        for key, address in left_out:
            co = objects.get(key)
            links.append(
                LeftOutLink(
                    co.number if co is not None else None,
                    co.name if co is not None else key,
                    format_ga(address, self.group_address_style),
                    "secured" if address in there else "deleted",
                )
            )
        return tuple(links)
