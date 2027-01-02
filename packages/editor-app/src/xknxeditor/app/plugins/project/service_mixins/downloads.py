import base64
import binascii
import hashlib
import zipfile
from collections.abc import (
    Collection,
    Mapping,
)
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple, cast

from xknxeditor.app.concurrency import (
    io_guarded,
    revision_cached,
)
from xknxeditor.app.device import (
    Device,
    UnloadedDevice,
)
from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.instances import others, with_project
from xknxeditor.app.plugins.project.commissioning import (
    LOADED_PARTS,
    pending_download_text,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    _bus_interfaces,
    _float_or,
    _int_or,
    _secured_families,
    _tunnelling_interfaces,
    ip_secure_users,
)
from xknxeditor.proj.core.modified import project_timestamp

if TYPE_CHECKING:
    from xknxeditor.app.plugins.keyring.service import KeyringService
    from xknxeditor.download.download import DownloadResult
    from xknxeditor.download.ip_config import IpDeviceConfig
    from xknxeditor.download.ip_secure import IpSecureConfig
    from xknxeditor.download.scope import DownloadScope, PartialDownload
    from xknxeditor.proj.models import Device as DeviceRow

__all__ = [
    "_ALL_LOADED",
    "DownloadsMixin",
    "IpSettings",
    "RouterWithoutSecuredRouting",
    "_parse_individual_address",
]

# Which commissioning "loaded" flags a successful download of each scope sets (keyed by
# DownloadScope.value). FULL/UNLOAD_ALL set all true/false, UNLOAD clears the application's part
# (not the address); partial scopes set only their part. Flags not listed are left unchanged.
_ALL_LOADED = tuple(LOADED_PARTS)
_GROUP_COMMUNICATION = LOADED_PARTS["communication_part_loaded"]
# In place of a digest: what the coupler holds is not known, but not the table of now.
_OUTDATED_TABLE = ""
_COMMISSIONING_BY_SCOPE: dict[str, dict[str, bool]] = {
    "full": dict.fromkeys(_ALL_LOADED, True),
    "unload": {
        "application_program_loaded": False,
        "communication_part_loaded": False,
        "parameters_loaded": False,
    },
    "unload_all": dict.fromkeys(_ALL_LOADED, False),
    "ap1": {  # APPLICATION: parameters + application + group communication (not the address)
        "application_program_loaded": True,
        "communication_part_loaded": True,
        "medium_config_loaded": True,
        "parameters_loaded": True,
    },
    "par": {"parameters_loaded": True},  # PARAMETERS
    "grp": {"communication_part_loaded": True},  # GROUP_COMMUNICATION
    "par,grp": {"parameters_loaded": True, "communication_part_loaded": True},
    "ia": {"individual_address_loaded": True},  # INDIVIDUAL_ADDRESS
    "ia_overwrite": {"individual_address_loaded": True},  # OVERWRITE_INDIVIDUAL_ADDRESS
}


def _filter_table_digest(table: bytes) -> str:
    return hashlib.sha256(table).hexdigest()


class RouterWithoutSecuredRouting(NamedTuple):
    """A KNXnet/IP router that is cut off once the routing on the IP backbone is secured, and
    whether its application supports secured routing."""

    node_id: int
    supports_it: bool


def _parse_individual_address(text: str) -> int | None:
    """Parse ``area.line.device`` into a raw 16-bit individual address."""
    parts = text.split(".")
    if len(parts) != 3:
        return None
    try:
        area, line, device = (int(p) for p in parts)
    except ValueError:
        return None
    if not (0 <= area <= 0xF and 0 <= line <= 0xF and 0 <= device <= 0xFF):
        return None
    return (area << 12) | (line << 8) | device


@dataclass(frozen=True)
class IpSettings:
    """The IP settings of an IP device as its details show them."""

    # Whether the application leaves its IP configuration to the tool ("Tool"): only then the
    # assignment and the MAC address are shown and set.
    tool_managed: bool
    # "Auto" or "Fixed".
    assign: str
    ip_address: str | None
    subnet_mask: str | None
    default_gateway: str | None
    mac_address: str | None
    # The installation's routing multicast address, shown for a device on an IP medium (or a
    # line coupler with mask 091A); None otherwise.
    multicast_address: str | None = None


class DownloadsMixin(Declared):
    @io_guarded(lambda: None)
    def ip_settings(self, node_id: int) -> IpSettings | None:
        """The IP settings of an IP device (its hardware ``IsIPEnabled``), None for any other
        device. Cached by revision, as the device details read it every frame."""
        if self._pid is None:
            return None
        cache_key = f"ip_settings:{node_id}"
        hit = self._revision_cache.get(cache_key)
        if hit is not None and hit[0] == self.revision:
            return cast("IpSettings | None", hit[1])
        settings = self._read_ip_settings(node_id)
        self._revision_cache[cache_key] = (self.revision, settings)
        return settings

    def _read_ip_settings(self, node_id: int) -> IpSettings | None:
        from xknxeditor.proj.core.ip_settings import ASSIGN_AUTO
        from xknxeditor.proj.core.medium import MEDIUM_IP

        info = self.get_device_info(node_id)
        program = info.hardware2program_ref_id if info is not None else None
        if (
            self._pid is None
            or info is None
            or not program
            or not self._catalog.hardware_is_ip_enabled(program)
        ):
            return None
        config = info.ip_config or {}
        tool_managed = self._catalog.ip_config(program) != "Custom"
        multicast: str | None = None
        if tool_managed:
            device = self.find_device_by_node_id(node_id)
            segment = self.device_segments().get(node_id)
            medium = self.segment_medium(segment) if segment is not None else None
            coupler = (
                device is not None
                and device.app is not None
                and device.app.facts.mask_version == "MV-091A"
            )
            if coupler or (medium is not None and medium[0] == MEDIUM_IP):
                multicast = (
                    self._svc.installation_attributes(self._pid).get(
                        "IPRoutingMulticastAddress"
                    )
                    or "224.0.23.12"
                )
        return IpSettings(
            tool_managed=tool_managed,
            assign=config.get("Assign") or ASSIGN_AUTO,
            ip_address=config.get("IPAddress"),
            subnet_mask=config.get("SubnetMask"),
            default_gateway=config.get("DefaultGateway"),
            mac_address=config.get("MACAddress"),
            multicast_address=multicast,
        )

    def set_ip_settings(
        self,
        node_id: int,
        *,
        assign: str | None = None,
        ip_address: str | None = None,
        subnet_mask: str | None = None,
        default_gateway: str | None = None,
    ) -> str | None:
        """Change the IP settings of an IP device in one undo step; ``None`` leaves a value. The
        addresses are read like :func:`~xknxeditor.proj.core.ip_settings.parse_ipv4`. Returns
        the message for an address that cannot be read, or for a value that is never right
        (nothing changes then), else None. What is missing or does not fit together is taken,
        so that the fields can be filled in one after the other: Health reports it."""
        from xknxeditor.app.plugins.project.ip_text import ip_fault_text
        from xknxeditor.proj.core.ip_settings import IpSettingsError, parse_ipv4

        if self._edit_blocked(node_id):
            return None
        settings = self.ip_settings(node_id)
        if self._pid is None or settings is None:
            return None
        name = self._device_history_name(node_id)
        try:
            label = (
                S.HISTORY_IP_ADDRESS_CHANGED.format(name, parse_ipv4(ip_address))
                if ip_address is not None
                else S.HISTORY_IP_CONFIG_CHANGED.format(name)
            )
            changed = self._svc.set_device_ip_config(
                self._pid,
                node_id,
                assign=assign,
                ip_address=ip_address,
                subnet_mask=subnet_mask,
                default_gateway=default_gateway,
                tool_managed=settings.tool_managed,
                label=label,
            )
        except IpSettingsError as error:
            return ip_fault_text(error.fault, error.value) or S.CONFIGURE_IP_INVALID
        except ValueError:
            return S.CONFIGURE_IP_INVALID
        if changed:
            self._bump(structural=False)
        return None

    @io_guarded(dict)
    @revision_cached
    def fixed_ip_configs(self) -> dict[int, dict[str, str]]:
        """The stored IP settings (``IPConfig``) of the devices, by node id, that a download gives
        a fixed address (see :meth:`_tool_sets_ip`)."""
        from xknxeditor.proj.core.ip_settings import ASSIGN_FIXED

        if self._pid is None:
            return {}
        written: dict[str, bool] = {}
        return {
            row.id: row.ip_config
            for row in self._svc.devices(self._pid)
            if row.ip_config
            and row.ip_config.get("Assign") == ASSIGN_FIXED
            and self._tool_sets_ip(row, written)
        }

    def _tool_sets_ip(self, row: "DeviceRow", known: dict[str, bool]) -> bool:
        """Whether a download writes the device's IP settings: that of an IP device on a line
        whose application leaves its IP configuration to the tool. Not for a program whose
        product file cannot be read: who sets it is not known then. ``known``: the answers of
        the programs asked for before."""
        from xknxeditor.prod.errors import ArchiveError

        program = row.hardware2program_ref_id
        if not program or row.segment_id is None:
            return False
        if program not in known:
            try:
                known[program] = (
                    self._catalog.hardware_is_ip_enabled(program)
                    and self._catalog.ip_config(program) == "Tool"
                )
            except (OSError, ArchiveError, zipfile.BadZipFile):
                known[program] = False
        return known[program]

    def multicast_address_devices(self) -> list[int]:
        """The devices whose download writes the routing multicast address of the backbone: it is
        one of the IP settings (:meth:`ip_download_config`)."""
        if self._pid is None:
            return []
        known: dict[str, bool] = {}
        return [
            row.id
            for row in self._svc.devices(self._pid)
            if self._tool_sets_ip(row, known)
        ]

    def latency_devices(self) -> list[int]:
        """The devices whose download writes the network latency of the backbone: it goes with the
        KNX IP Secure settings (:meth:`ip_secure_config`)."""
        return [
            device.node_id
            for device, _row in self._secured_ip_devices()
            if self.ip_secure_config(device, self.keyring) is not None
        ]

    def backbone_key_devices(self) -> list[int]:
        """The devices whose download writes the backbone key once the backbone is secured, and
        once it is switched off, that their routing requires no security: those with KNX IP
        Secure settings that route (see :meth:`_secures_routing`)."""
        return [
            device.node_id
            for device, row in self._secured_ip_devices()
            if self._secures_routing(device.app, row.hardware2program_ref_id)
        ]

    def _secured_ip_devices(self) -> "list[tuple[Device, DeviceRow]]":
        """The IP devices on a line that support KNX IP Secure and are downloaded secured: with
        their Tool Key of the project or, without keys in it, of the loaded keyring. Each with
        its stored row."""
        if self._pid is None:
            return []
        devices: list[tuple[Device, DeviceRow]] = []
        for row in self._svc.devices(self._pid):
            # The hardware first: the catalog tells it without loading the application program.
            if not self._is_ip_device_on_line(row):
                continue
            device = self.find_device_by_node_id(row.id)
            if device is None or not self._takes_ip_secure_settings(device, row):
                continue
            keys = self.device_keys(device)
            if keys is not None:
                secured = keys.tool_key is not None
            else:
                secured = (
                    self.keyring is not None
                    and self.keyring.device_security(device.individual_address)
                    is not None
                )
            if secured:
                devices.append((device, row))
        return devices

    @io_guarded(lambda: None)
    def ip_download_config(self, device: Device) -> "IpDeviceConfig | None":
        """The project's IP settings a full download writes to ``device``, or ``None`` when its
        hardware is not an IP device."""
        from xknx.telegram import IndividualAddress

        from xknxeditor.download.ip_config import (
            DEFAULT_ROUTING_MULTICAST_ADDRESS,
            IpDeviceConfig,
        )

        if self._pid is None or not device.individual_address:
            return None
        row = next(
            (r for r in self._svc.devices(self._pid) if r.id == device.node_id), None
        )
        if (
            row is None
            or row.segment is None
            or not row.hardware2program_ref_id
            or not self._catalog.hardware_is_ip_enabled(row.hardware2program_ref_id)
        ):
            return None
        ip = row.ip_config or {}
        installation = row.segment.line.area.installation.extra_attributes or {}
        # A device without a name of its own gives its product's text (Product/@Text, e.g.
        # "ABA/S1.2.1 Logic Controller" where the catalog entry says "ABA/S 1.2.1"), else
        # the product name the device has.
        name = row.name or (
            row.product_ref_id
            and self._catalog.product_text(
                row.hardware2program_ref_id, row.product_ref_id
            )
        )
        return IpDeviceConfig(
            individual_address=IndividualAddress(device.individual_address).raw,
            friendly_name=name or row.product_name or "",
            routing_multicast_address=installation.get("IPRoutingMulticastAddress")
            or DEFAULT_ROUTING_MULTICAST_ADDRESS,
            fixed_address=ip.get("Assign") == "Fixed",
            ip_address=ip.get("IPAddress"),
            subnet_mask=ip.get("SubnetMask"),
            default_gateway=ip.get("DefaultGateway"),
            additional_addresses=tuple(a.address for a in row.additional_addresses),
        )

    @io_guarded(dict)
    @revision_cached
    def pending_downloads(self) -> dict[int, tuple[str, ...]]:
        """Devices with unloaded commissioning parts, including missing product data. A coupler
        that holds an outdated filter table (:meth:`couplers_needing_download`) needs its group
        communication: that download writes the table."""
        unloaded = self._unloaded_parts()
        outdated = self.couplers_needing_download()
        if not outdated:
            return unloaded
        pending = dict(unloaded)
        for node_id in outdated:
            needed = {*pending.get(node_id, ()), _GROUP_COMMUNICATION}
            pending[node_id] = tuple(p for p in LOADED_PARTS.values() if p in needed)
        return pending

    @revision_cached
    def _unloaded_parts(self) -> dict[int, tuple[str, ...]]:
        """The devices with parts not marked as loaded.

        Read the stored flags once per revision, without evaluating applications. Products
        known to have no application program do not need programming.
        """
        if self._pid is None:
            return {}
        pending: dict[int, tuple[str, ...]] = {}
        without_application: dict[str | None, bool] = {}
        for row in self._svc.devices(self._pid):
            program = row.hardware2program_ref_id
            if program not in without_application:
                without_application[program] = self._without_application(program)
            if without_application[program]:
                continue
            parts = tuple(
                part for flag, part in LOADED_PARTS.items() if not getattr(row, flag)
            )
            if parts:
                pending[row.id] = parts
        return pending

    def pending_download_text(self, node_id: int) -> str:
        """The pending parts of a device as shown in the trees and in Health, in the current
        language; the filter-table hint for a coupler that needs nothing but its table."""
        parts = self.pending_downloads().get(node_id, ())
        if (
            parts == (_GROUP_COMMUNICATION,)
            and node_id in self.couplers_needing_download()
        ):
            return S.FILTER_TABLE_PENDING
        return pending_download_text(parts)

    # Guarded as a whole: with an import between its reads, every table would look changed.
    @io_guarded(frozenset)
    @revision_cached
    def couplers_needing_download(self) -> frozenset[int]:
        """Couplers that hold an outdated filter table: the one they were last loaded with is not
        the one the project has for them now. One without its group communication is not listed,
        it needs that download anyway.

        Nor is one whose download writes no filter table, like a repeater. Where it is not known
        what the coupler was loaded with (its product data was missing on opening, see
        :meth:`_note_loaded_filter_tables`), its table counts as outdated while a device linked to
        an address it routes has group communication that is not loaded."""
        return self._outdated_couplers(self._filter_table_digests())

    def _filter_table_digests(self) -> dict[int, tuple[str | None, str]]:
        """By coupler with its group communication loaded: the digest of the filter table it was
        loaded with (``None``: not known) and that of its table now."""
        coupler_ids = self._coupler_node_ids()
        if self._pid is None or not coupler_ids:
            return {}
        loaded = {
            row.id: row.filter_table_digest
            for row in self._svc.devices(self._pid)
            if row.communication_part_loaded
        }
        coupler_ids &= loaded.keys()
        if not coupler_ids:
            return {}
        # Read once for all couplers.
        links = self._all_device_group_addresses()
        pass_through = self._pass_through_of(coupler_ids)
        digests: dict[int, tuple[str | None, str]] = {}
        for node_id in coupler_ids:
            device = self.find_device_by_node_id(node_id)
            address = device and _parse_individual_address(device.individual_address)
            if device is None or address is None:
                continue
            table = self._filter_table_for(device, address, links, pass_through)
            if table is not None:
                digests[node_id] = (loaded[node_id], _filter_table_digest(table))
        return digests

    def _outdated_couplers(
        self, digests: dict[int, tuple[str | None, str]]
    ) -> frozenset[int]:
        unknown = {n for n, (loaded, _now) in digests.items() if loaded is None}
        outdated = {
            n for n, (loaded, now) in digests.items() if loaded not in (None, now)
        }
        if unknown:
            outdated |= self._couplers_of_unloaded_devices(unknown)
        # Asked last: it may have to load the application.
        return frozenset(n for n in outdated if self._writes_filter_table(n))

    def _writes_filter_table(self, node_id: int) -> bool:
        """Whether a download of the coupler writes a filter table; also when its product data
        cannot be read."""
        from xknxeditor.download import filter_table

        device = self.find_device_by_node_id(node_id)
        if device is None or device.app is None:
            return True
        app = device.app
        if app.id not in self._filter_table_writers:
            try:
                writes = filter_table.needs_filter_table(app)
            except Exception as error:
                self._log.debug(
                    "application not readable", app=app.id, error=str(error)
                )
                writes = True
            self._filter_table_writers[app.id] = writes
        return self._filter_table_writers[app.id]

    def _couplers_of_unloaded_devices(self, coupler_ids: Collection[int]) -> set[int]:
        """Those of the couplers that route an address of a device whose group communication is
        not loaded."""
        addresses = {
            device.node_id: _parse_individual_address(device.individual_address)
            for device in (*self.devices, *self.unloaded_devices)
        }
        links = self._all_device_group_addresses()
        waiting: set[int] = set()
        for node_id, parts in self._unloaded_parts().items():
            address = addresses.get(node_id)
            if _GROUP_COMMUNICATION in parts and address is not None:
                waiting |= links.get(address, set())
        if not waiting:
            return set()
        pass_through = self._pass_through_of(coupler_ids)
        result: set[int] = set()
        for node_id in coupler_ids:
            device, address = self.find_device_by_node_id(node_id), addresses[node_id]
            if device is None or address is None:
                continue
            routed = self._routed_group_addresses_for(
                device, address, links, pass_through
            )
            if waiting.intersection(routed or ()):
                result.add(node_id)
        return result

    def _note_loaded_filter_tables(self, *, imported: bool = False) -> None:
        """Note the filter tables of the couplers whose loaded one is not known, on opening a
        project: one an earlier version loaded, or an ``imported`` one. ETS marks a coupler as
        not loaded when its table changes, so a loaded one of an import holds the table of now.
        The one of an earlier version does unless a device it routes still waits for its
        download, which that version took for an outdated table too: it is noted as outdated
        until the coupler is loaded."""
        if self._pid is None or self._read_only or self._model_snapshot:
            return
        digests = self._filter_table_digests()
        outdated = frozenset[int]() if imported else self._outdated_couplers(digests)
        noted = {
            node_id: _OUTDATED_TABLE if node_id in outdated else now
            for node_id, (loaded, now) in digests.items()
            # Opening an imported project has noted some before it is told to be one.
            if loaded is None or (imported and loaded == _OUTDATED_TABLE)
        }
        if not noted:
            return
        try:
            self._svc.store_loaded_filter_tables(self._pid, noted)
        except Exception as e:
            # The project opens without them: what is loaded stays unknown.
            self._log.warning(
                "loaded filter tables not noted", error=f"{type(e).__name__}: {e}"
            )
            return
        for read in ("couplers_needing_download", "pending_downloads"):
            self._revision_cache.pop(read, None)

    def download_parts(self, node_id: int, scope: "DownloadScope") -> "PartialDownload":
        """What a download of ``scope`` loads into the device: a partial one
        (``DownloadScope.PARTIAL``) what the device still needs, from its loaded flags (see
        ``partial_scope``) and whether a coupler's filter table is outdated; any other scope as it
        is. During project I/O the queue keeps PARTIAL unresolved until it can read the loaded
        flags under the lock."""
        from xknxeditor.download.scope import (
            DownloadScope,
            PartialDownload,
            partial_scope,
        )

        if scope is not DownloadScope.PARTIAL:
            return PartialDownload(scope)
        if not self._io_lock.acquire(blocking=False):
            return PartialDownload(scope)
        try:
            info = self.get_device_info(node_id)
            table_outdated = node_id in self.couplers_needing_download()
        finally:
            self._io_lock.release()
        return partial_scope(
            individual_address_loaded=info is not None
            and info.individual_address_loaded,
            application_program_loaded=info is not None
            and info.application_program_loaded,
            parameters_loaded=info is not None and info.parameters_loaded,
            communication_part_loaded=info is not None
            and info.communication_part_loaded
            and not table_outdated,
            medium_config_loaded=info is not None and info.medium_config_loaded,
        )

    def allows_scope(self, device: Device, scope: "DownloadScope") -> bool:
        """Whether the device takes a download of ``scope``: one programmed from the
        configuration of a manufacturer's plugin allows only some (``download_scopes`` of
        ``plugin_capabilities``). An address download loads nothing of the application, and
        PARTIAL is judged once it is resolved (see ``download_parts``)."""
        from xknxeditor.download.scope import DownloadScope

        if scope.individual_address_only or scope is DownloadScope.PARTIAL:
            return True
        try:
            capabilities = self.plugin_capabilities(device)
        except ValueError:
            # Its configuration cannot be used: the download tells why.
            return True
        allowed = capabilities.download_scopes if capabilities is not None else ()
        return not allowed or scope in allowed

    def download_ip_config(
        self, device: Device, parts: "PartialDownload"
    ) -> "IpDeviceConfig | None":
        """The IP settings a download of ``parts`` writes to ``device``: those of a full or
        application download, of a partial one only when its medium configuration is loaded
        too (see ``ip_download_config``)."""
        from xknxeditor.download.scope import DownloadScope

        if parts.medium_config or parts.scope in (
            DownloadScope.FULL,
            DownloadScope.APPLICATION,
        ):
            return self.ip_download_config(device)
        return None

    def download_ip_secure(
        self,
        device: Device,
        parts: "PartialDownload",
        keyring: "KeyringService | None" = None,
    ) -> "IpSecureConfig | None":
        """The KNX IP Secure settings a download of ``parts`` writes to ``device`` (see
        :meth:`ip_secure_config`): like its IP settings (:meth:`download_ip_config`), a partial
        download only writes them when they are not loaded."""
        from xknxeditor.download.scope import DownloadScope

        if parts.medium_config or parts.scope in (
            DownloadScope.FULL,
            DownloadScope.APPLICATION,
        ):
            return self.ip_secure_config(device, keyring)
        return None

    def ip_secure_config(
        self, device: Device, keyring: "KeyringService | None" = None
    ) -> "IpSecureConfig | None":
        """The KNX IP Secure settings a secured download writes to ``device``, a secure-enabled IP
        device: the installation's routing backbone key (or, with its backbone security switched
        off, that the routing requires no security), and the device authentication code, the
        management password and the tunnelling users' passwords from the project (else from the
        loaded ``keyring``). The password hashes are only written with the management password
        known, so the device's management access is never replaced by an unknown one. ``None``
        when the device is not such a device or nothing is known for it."""
        from xknxeditor.download.ip_secure import IpSecureConfig

        if self._pid is None:
            return None
        row = next(
            (r for r in self._svc.devices(self._pid) if r.id == device.node_id), None
        )
        if (
            row is None
            or row.segment is None
            or not self._takes_ip_secure_settings(device, row)
        ):
            return None
        installation = row.segment.line.area.installation.extra_attributes or {}
        kinds = {access for _ref, access, _index in _bus_interfaces(device)}
        backbone = self._routing_key(device, row)
        # A backbone that only has no key yet says nothing about the routing.
        routing = (
            True
            if backbone is not None
            else False
            if installation.get("IPRoutingBackboneSecurity") == "Off"
            and self._secures_routing(device.app, row.hardware2program_ref_id)
            else None
        )
        project = self._svc.ip_secrets(self._pid, device.node_id)
        ring = (
            keyring.ip_secrets(device.individual_address)
            if keyring is not None
            else None
        )
        authentication, passwords, tunnelling = ip_secure_users(
            project,
            ring,
            _tunnelling_interfaces(device),
            [a.address for a in row.additional_addresses],
        )
        if routing is None and authentication is None and not passwords:
            return None
        tolerance = _int_or(installation.get("IPRoutingLatencyTolerance"), 2000)
        fraction = _float_or(installation.get("IPSyncLatencyFraction"), 0.1)
        return IpSecureConfig(
            backbone_key=backbone,
            device_authentication_passphrase=authentication,
            user_passwords=passwords,
            tunnelling_users=tunnelling,
            secured_families=_secured_families(kinds, project, passwords, routing),
            multicast_latency_tolerance_ms=tolerance,
            # PID_SYNC_LATENCY_FRACTION is a DPT 5.001 scaling: 0..255 for 0..100 %.
            sync_latency_fraction=max(0, min(255, round(fraction * 255))),
        )

    def _takes_ip_secure_settings(self, device: Device, row: "DeviceRow") -> bool:
        """Whether a secured download writes KNX IP Secure settings to ``device`` (``row``: as
        stored): an IP device on a line whose application supports KNX Secure."""
        return (
            self._is_ip_device_on_line(row)
            and device.app is not None
            and device.app.facts.is_secure_enabled
        )

    def _is_ip_device_on_line(self, row: "DeviceRow") -> bool:
        """Whether the device's hardware is an IP device, and it is on a line."""
        return (
            row.segment_id is not None
            and bool(row.hardware2program_ref_id)
            and self._catalog.hardware_is_ip_enabled(row.hardware2program_ref_id)
        )

    def _routing_key(self, device: Device, row: "DeviceRow") -> bytes | None:
        """The backbone key a secured download writes to ``device``, which secures its routing;
        ``None`` when it writes none. Only a device that routes takes it, and not while the
        installation's backbone security is switched off."""
        if (
            self._pid is None
            or row.segment is None
            or not self._takes_ip_secure_settings(device, row)
            or not self._secures_routing(device.app, row.hardware2program_ref_id)
        ):
            return None
        installation = row.segment.line.area.installation.extra_attributes or {}
        if installation.get("IPRoutingBackboneSecurity") == "Off":
            return None
        return self._svc.ip_backbone_key(self._pid)

    @io_guarded(list)
    @revision_cached
    def routers_without_secured_routing(self) -> list[RouterWithoutSecuredRouting]:
        """The KNXnet/IP routers that can no longer take part in the routing on the IP backbone
        once every device is downloaded, because the download secures it for others (see
        :meth:`_routing_key`) but not for them; none when it secures it for no device.

        A router that is not at x.y.0 is only an interface (see
        :meth:`couplers_without_filter_table`), so it counts on neither side. Nor does a device
        commissioned securely whose application is not known."""
        from xknxeditor.download.filter_table import is_coupler_address

        if self._pid is None:
            return []
        secure = self.secure_device_ids()
        if not secure:
            return []
        couplers, ip_masks = self._device_roles()
        routers: list[Device | UnloadedDevice] = []
        others: list[Device] = []
        for device in (*self.devices, *self.unloaded_devices):
            if device.node_id in couplers and device.node_id in ip_masks:
                address = _parse_individual_address(device.individual_address)
                if address is not None and is_coupler_address(address):
                    routers.append(device)
            elif isinstance(device, Device):
                others.append(device)
        if not routers:
            return []
        rows = {row.id: row for row in self._svc.devices(self._pid)}
        # Only a device commissioned securely is downloaded secured. The application, which may
        # have to be loaded, is asked for no other.
        secured = {
            device.node_id
            for device in (*routers, *others)
            if device.node_id in secure
            and isinstance(device, Device)
            and device.node_id in rows
            and self._routing_key(device, rows[device.node_id]) is not None
        }
        if not secured:
            return []
        return [
            RouterWithoutSecuredRouting(
                device.node_id,
                supports_it=isinstance(device, Device)
                and device.app is not None
                # Every router that supports KNX IP Secure can secure its routing.
                and device.app.facts.is_secure_enabled,
            )
            for device in routers
            if device.node_id not in secured
            and not (
                device.node_id in secure
                and (not isinstance(device, Device) or device.app is None)
            )
        ]

    def record_ip_secure_download(
        self, device: Device, config: "IpSecureConfig"
    ) -> None:
        """Record the KNX IP Secure settings a secure download wrote (``config``). A device whose
        routing requires no security any more does not use a backbone key."""
        from xknxeditor.download.ip_secure import (
            MANAGEMENT_USER_ID,
            SERVICE_FAMILY_ROUTING,
            device_authentication_code,
            password_hash,
        )

        if self._pid is None:
            return
        management = config.user_passwords.get(MANAGEMENT_USER_ID)
        authentication = config.device_authentication_passphrase
        with self._io_lock:
            self._svc.set_ip_secure_loaded(
                self._pid,
                device.node_id,
                backbone_key=config.backbone_key,
                routing_unsecured=config.secured_families.get(SERVICE_FAMILY_ROUTING)
                is False,
                authentication_code_hash=device_authentication_code(authentication)
                if authentication is not None
                else None,
                management_password_hash=password_hash(management)
                if management is not None
                else None,
            )
        self._bump(structural=False)

    def record_download(
        self,
        node_id: int,
        scope_value: str,
        serial: bytes | None = None,
        mac_address: bytes | None = None,
        *,
        medium_config: bool = False,
        result: "DownloadResult | None" = None,
        filter_table: bytes | None = None,
    ) -> None:
        """Record a successful download of ``scope_value`` (a DownloadScope value): its loaded
        flags, the serial number and MAC address read and, except for an unload, the time. An
        unload clears the image of the last download, an unload of everything also the serial
        number, MAC and IP address (not when the device did not confirm the reset: it may still
        have them, and its FDSK is found by the serial number). ``medium_config``: a partial
        download loaded the medium configuration too. A serial number that cannot tell the
        device apart is not recorded. That of the device a full download found at the address
        (the result's ``answering_serial_number``) only completes the project: it is recorded
        when the project has none for the device and no other device has it. Only the individual
        address went into the device: with another serial number than the project has for it, it
        is another one, which holds nothing else of it. ``filter_table``: the one the download
        was given for a coupler; it is written with the group communication."""
        from xknxeditor.download.download import DownloadResult
        from xknxeditor.download.serial_numbers import suspicious_serial_number

        result = result or DownloadResult()
        flags = _COMMISSIONING_BY_SCOPE.get(scope_value)
        if flags is None:
            return
        if medium_config:
            flags = {**flags, "medium_config_loaded": True}
        unload = scope_value in ("unload", "unload_all")
        other = (
            scope_value in ("ia", "ia_overwrite")
            and serial is not None
            and self._is_another_device(node_id, serial_to_project(serial))
        )
        if other:
            flags = {**dict.fromkeys(_ALL_LOADED, False), **flags}
        answering = result.answering_serial_number
        if serial is None and answering:
            serial = self._serial_to_complete(node_id, answering)
        recorded = serial is not None and not suspicious_serial_number(serial)
        self.set_device_commissioning(
            node_id,
            serial_number=serial_to_project(serial)
            if serial and recorded and not unload
            else None,
            last_download=None if unload else project_timestamp(),
            mac_address=":".join(f"{b:02X}" for b in mac_address)
            if mac_address and not unload
            else None,
            download=True,
            ip_address=None,
            clear_load_data=unload or other,
            clear_network=scope_value == "unload_all" and not result.reset_unconfirmed,
            binary_updates=result.binary_updates,
            filter_table_digest=_filter_table_digest(filter_table)
            if filter_table is not None and flags.get("communication_part_loaded")
            else None,
            **flags,
        )

    def record_interrupted_download(
        self,
        node_id: int,
        scope_value: str,
        *,
        medium_config: bool = False,
        tool_key: bytes | None = None,
        tool_key_loaded: bool = False,
        tool_key_sent: bool = False,
    ) -> None:
        """Record a download or unload of ``scope_value`` that ended after it had begun to write
        the device: the parts it was loading or unloading count as not loaded, and so does the application program, which
        the device runs again only after a complete download. The next partial download then loads
        it completely. The individual address stays as it was. ``tool_key``: the Tool Key the
        download was given. ``tool_key_loaded``: the device took it first, so it is reached with
        that one. ``tool_key_sent``: it may have taken it, and is reached with that one or one it
        could have before (see :meth:`set_tool_key_unconfirmed`)."""
        device = self.find_device_by_node_id(node_id)
        if device is not None and tool_key is not None:
            if tool_key_loaded:
                self.set_tool_key_loaded(device, tool_key)
            elif tool_key_sent:
                self.set_tool_key_unconfirmed(device, tool_key)
        parts = {
            part
            for part in _COMMISSIONING_BY_SCOPE.get(scope_value, {})
            if part != "individual_address_loaded"
        }
        if not parts:
            return
        if medium_config:
            parts.add("medium_config_loaded")
        self.set_device_commissioning(
            node_id,
            download=True,
            clear_load_data=True,
            application_program_loaded=False,
            communication_part_loaded=False
            if "communication_part_loaded" in parts
            else None,
            medium_config_loaded=False if "medium_config_loaded" in parts else None,
            parameters_loaded=False if "parameters_loaded" in parts else None,
        )

    def record_application_not_loaded(self, node_id: int) -> None:
        """Record that a partial download wrote nothing, as the device told that its application
        program, its PEI program or a group table is not loaded: the next partial download then
        loads the application completely."""
        self.set_device_commissioning(
            node_id,
            download=True,
            clear_load_data=True,
            application_program_loaded=False,
            communication_part_loaded=False,
        )

    def note_running_download(
        self, node_id: int, scope_value: str, *, medium_config: bool = False
    ) -> None:
        """Note in the project file that a download or unload of ``scope_value`` writes the device
        from now on. Should the editor end without recording how it went (a crash, a power
        failure), the project knows on its next opening that the device may be partially loaded
        (see :meth:`_record_downloads_cut_off`)."""
        if self._pid is None:
            return
        try:
            with self._io_lock:
                self._svc.note_running_download(
                    self._pid, node_id, scope_value, medium_config=medium_config
                )
        except Exception as e:
            # The download goes on, and its end is recorded as always.
            self._log.warning(
                "running download not noted", error=f"{type(e).__name__}: {e}"
            )

    def drop_running_download(self, node_id: int) -> None:
        """The download noted with :meth:`note_running_download` has ended and is recorded."""
        if self._pid is None:
            return
        try:
            with self._io_lock:
                self._svc.drop_running_download(self._pid, node_id)
        except Exception as e:
            # The device counts as not loaded on the next opening, which costs a download.
            self._log.warning(
                "end of the download not noted", error=f"{type(e).__name__}: {e}"
            )

    def _record_downloads_cut_off(self) -> None:
        """Record the downloads an editor was running when it ended without recording them, on
        opening the project; not those of another editor that has the project open and may still
        run them. Whether a device took the Tool Key it was given is open."""
        from xknxeditor.proj import ProjectPasswordRequired

        if self._pid is None or self._read_only or self._model_snapshot:
            return
        if self._saved_session is not None:
            return  # saved as another file: its downloads go on in this one
        try:
            cut_off = self._svc.running_downloads(self._pid)
            if not cut_off or with_project(str(self._path), others()):
                return
            for node_id, (scope_value, medium_config) in cut_off.items():
                device = self.find_device_by_node_id(node_id)
                if not isinstance(device, Device):
                    continue  # until its product data is there: it tells about its Tool Key
                try:
                    tool_key = self.download_tool_key(device)
                except ProjectPasswordRequired:
                    tool_key = None
                self.record_interrupted_download(
                    node_id,
                    scope_value,
                    medium_config=medium_config,
                    tool_key=tool_key,
                    tool_key_sent=tool_key is not None,
                )
                self._svc.drop_running_download(self._pid, node_id)
                self._log.warning(
                    "the editor ended during a download: the device may be partially loaded",
                    node_id=node_id,
                    scope=scope_value,
                )
        except Exception as e:
            # The project opens all the same, and this is tried again the next time.
            self._log.warning(
                "interrupted downloads not recorded", error=f"{type(e).__name__}: {e}"
            )

    def _serial_to_complete(self, node_id: int, serial: bytes) -> bytes | None:
        """``serial`` when the project has no serial number for the device yet and no other
        device of the project has this one, else None."""
        if self._pid is None:
            return None
        text = serial_to_project(serial)
        for row in self._svc.devices(self._pid):
            if row.serial_number and (row.id == node_id or row.serial_number == text):
                return None
        return serial

    def _is_another_device(self, node_id: int, serial_number: str) -> bool:
        """Whether the project has another serial number for the device than ``serial_number``
        (as the project stores it); not when it has none."""
        if self._pid is None:
            return False
        try:
            stored = self._svc.device(self._pid, node_id).serial_number
        except KeyError:
            return False
        return bool(stored) and stored != serial_number

    def set_device_commissioning(
        self,
        node_id: int,
        *,
        serial_number: str | None = None,
        last_download: str | None = None,
        individual_address_loaded: bool | None = None,
        application_program_loaded: bool | None = None,
        communication_part_loaded: bool | None = None,
        medium_config_loaded: bool | None = None,
        parameters_loaded: bool | None = None,
        mac_address: str | None = None,
        download: bool = False,
        from_device: bool = False,
        ip_address: str | None = None,
        clear_load_data: bool = False,
        clear_network: bool = False,
        binary_updates: Mapping[str, tuple[bytes, bytes]] | None = None,
        filter_table_digest: str | None = None,
        same_device: bool = False,
    ) -> None:
        """Record a device's commissioning state (loaded ticks / serial / last download / MAC
        address / the IP address it was found at); ``download`` for what a download recorded
        (the device's "Last Modified" stays); ``clear_load_data`` / ``clear_network`` for what an
        unload removed.

        A download can report its own result, as can a device read or a confirmed serial
        takeover (``from_device``). Manual edits must wait until programming ends. A serial number
        read from the device that is not the one the project has is that of another device: what
        the project counts as loaded is not in it, and like a download it is not undone. That
        device does not hold the loaded keys either, unless it was read with them
        (``same_device``); see the core method.
        Non-structural: the device's parameter/com-object UI is
        unchanged, so the expensive device cache is preserved (only the revision bumps)."""
        if self._pid is None:
            return
        if not (download or from_device) and self._edit_blocked(node_id):
            return
        if (
            from_device
            and serial_number
            and self._is_another_device(node_id, serial_number)
        ):
            download = clear_load_data = True
            application_program_loaded = communication_part_loaded = False
            medium_config_loaded = parameters_loaded = False
        self._svc.set_device_commissioning(
            self._pid,
            node_id,
            serial_number=serial_number,
            last_download=last_download,
            individual_address_loaded=individual_address_loaded,
            application_program_loaded=application_program_loaded,
            communication_part_loaded=communication_part_loaded,
            medium_config_loaded=medium_config_loaded,
            parameters_loaded=parameters_loaded,
            mac_address=mac_address,
            download=download,
            ip_address=ip_address,
            clear_load_data=clear_load_data,
            clear_network=clear_network,
            binary_updates=binary_updates,
            filter_table_digest=filter_table_digest,
            same_device=same_device,
        )
        if binary_updates:
            self._refresh_device(node_id)
        self._bump(structural=False)

    def serial_to_find_ip(self, node_id: int) -> bytes | None:
        """The serial number to find an IP device by on the network after a download: one that
        obtains its address automatically (or whose application sets it) and whose address is
        not known. None for any other device, or one without a serial number."""
        from xknxeditor.proj.core.ip_settings import ASSIGN_AUTO, known_address

        settings = self.ip_settings(node_id)
        info = self.get_device_info(node_id)
        if (
            settings is None
            or info is None
            or not info.serial_number
            or known_address(settings.ip_address) is not None
            or (settings.tool_managed and settings.assign != ASSIGN_AUTO)
        ):
            return None
        try:
            return base64.b64decode(info.serial_number)
        except (ValueError, binascii.Error):
            return None

    def record_found_ip(self, node_id: int, address: str) -> None:
        """Keep the address a download found the IP device at, when the device still needs one
        (see :meth:`serial_to_find_ip`); a known address is never replaced."""
        from xknxeditor.proj.core.ip_settings import NONE_ADDRESS

        if address != NONE_ADDRESS and self.serial_to_find_ip(node_id) is not None:
            self.set_device_commissioning(node_id, ip_address=address, download=True)

    @io_guarded(set)
    def product_refs(self) -> set[tuple[str, str]]:
        """Each product of the project's devices with its hardware program, where both are known."""
        if self._pid is None:
            return set()
        return {
            (d.product, d.hardware2program)
            for d in self._svc.device_products(self._pid)
            if d.product and d.hardware2program
        }

    @io_guarded(set)
    def program_refs(self) -> set[str]:
        """Distinct hardware-program refs (fallback product refs) across all project devices.

        Used to collect the manufacturer archives a ``.knxproj`` export needs to bundle.
        """
        if self._pid is None:
            return set()
        refs: set[str] = set()
        for row in self._svc.devices(self._pid):
            ref = row.hardware2program_ref_id or row.product_ref_id
            if ref:
                refs.add(ref)
        return refs
