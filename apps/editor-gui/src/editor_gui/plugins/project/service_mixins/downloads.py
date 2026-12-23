import base64
import binascii
from collections.abc import (
    Mapping,
    Sequence,
)
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from editor_gui.concurrency import (
    io_guarded,
    revision_cached,
)
from editor_gui.device import (
    Device,
)
from editor_gui.device_info import serial_to_project
from editor_gui.plugins.project.commissioning import LOADED_PARTS, pending_download_text
from editor_gui.plugins.project.service_mixins._declared import Declared
from editor_gui.plugins.project.strings import S
from xknxeditor.prod import Application
from xknxeditor.proj.core.modified import project_timestamp

if TYPE_CHECKING:
    from editor_gui.plugins.keyring.service import KeyringIpSecrets, KeyringService
    from xknxeditor.download.ip_config import IpDeviceConfig
    from xknxeditor.download.ip_secure import IpSecureConfig
    from xknxeditor.download.scope import DownloadScope, PartialDownload
    from xknxeditor.proj.core.service import (
        IpSecrets,
    )

__all__ = [
    "_ALL_LOADED",
    "DownloadsMixin",
    "IpSettings",
    "_app_bus_interfaces",
    "_bus_interfaces",
    "_int_or",
    "_parse_individual_address",
    "_secured_families",
    "_tunnelling_interfaces",
    "ip_secure_users",
    "tunnelling_users",
]

# Which commissioning "loaded" flags a successful download of each scope sets (keyed by
# DownloadScope.value). FULL/UNLOAD_ALL set all true/false, UNLOAD clears the application's part
# (not the address); partial scopes set only their part. Flags not listed are left unchanged.
_ALL_LOADED = tuple(LOADED_PARTS)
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


def tunnelling_users(
    management_password: str,
    passwords: Mapping[str, str | None],
    tunnelling_interfaces: Mapping[str, int],
    addresses: Sequence[int | None],
) -> tuple[list[str], dict[str, int], list[tuple[int, int]]]:
    """The users of a KNX IP Secure device's tunnels: ``(the password of each user from user 1
    on, user id by tunnelling bus interface @RefId, tunnelling users as (user id, AddressIndex))``.

    User 1 is the management user (``management_password``). The tunnelling bus interfaces
    (``tunnelling_interfaces``: ``@RefId`` -> ``@AddressIndex``, their ``passwords`` by @RefId)
    follow in the order of their AddressIndex, the device's additional address entry of that
    number (``addresses``: the last octet of each entry, ``None`` without an address). Each
    password is the user it first appears as, so tunnels with the same password share one user.
    A tunnel whose entry has no address takes the user of the first tunnel with one; a tunnel
    without a password has no user. Routing bus interfaces have no user."""
    users = [management_password]
    by_index = {index: ref for ref, index in tunnelling_interfaces.items()}

    def has_address(index: int) -> bool:
        return 0 < index <= len(addresses) and addresses[index - 1] is not None

    first = next((i for i in sorted(by_index) if has_address(i)), None)
    by_ref: dict[str, int] = {}
    tunnelling: list[tuple[int, int]] = []
    for index in sorted(i for i in by_index if i > 0):
        source = index if has_address(index) else first
        if source is None:
            continue
        password = passwords.get(by_index[source])
        if not password:
            continue
        if password not in users:
            users.append(password)
        user_id = users.index(password) + 1
        if source == index:
            by_ref[by_index[index]] = user_id
        tunnelling.append((user_id, index))
    return users, by_ref, tunnelling


def ip_secure_users(
    project: "IpSecrets",
    keyring: "KeyringIpSecrets | None",
    tunnelling_interfaces: dict[str, int],
    addresses: Sequence[int | None],
) -> tuple[str | None, dict[int, str], list[tuple[int, int]]]:
    """``(device authentication code, password by user id, tunnelling users)`` of an IP device,
    from the project's passwords, else the keyring's.

    The project's tunnels are numbered by :func:`tunnelling_users` (``tunnelling_interfaces``:
    ``@RefId`` -> ``@AddressIndex``; ``addresses``: the last octet of each additional address
    entry, ``None`` without an address). A keyring tunnel names its user and its address, the
    entry with that address; it fills in a user and an entry the project leaves free. Without a
    management password no password is returned: the hashes are written as one table, which
    would lock the management access out."""
    from xknx.exceptions import CouldNotParseAddress
    from xknx.telegram import IndividualAddress

    authentication = project.device_authentication_code or (
        keyring.device_authentication_code if keyring else None
    )
    management = project.management_password or (
        keyring.management_password if keyring else None
    )
    if not management:
        return authentication, {}, []
    users, _by_ref, tunnelling = tunnelling_users(
        management,
        {b.ref_id: b.password for b in project.bus_interfaces},
        tunnelling_interfaces,
        addresses,
    )
    passwords = dict(enumerate(users, start=1))
    for user_id, address, password in keyring.tunnels if keyring else []:
        try:
            octet = IndividualAddress(address).raw & 0xFF
        except CouldNotParseAddress:
            continue
        if user_id in passwords or octet not in addresses:
            continue
        index = addresses.index(octet) + 1
        if any(entry == index for _user, entry in tunnelling):
            continue
        passwords[user_id] = password
        tunnelling.append((user_id, index))
    return authentication, passwords, tunnelling


def _secured_families(
    kinds: set[str],
    project: "IpSecrets",
    passwords: dict[int, str],
    backbone: bytes | None,
) -> dict[int, bool]:
    """Which KNXnet/IP service families a secure download makes require security: device
    management and tunnelling once their passwords are written (the tunnels as their bus
    interfaces say, ``@IsSecureEnabled``), routing with the backbone key. A family the
    application has no bus interface for is left alone, as is one without its passwords."""
    from xknxeditor.download.ip_secure import (
        SERVICE_FAMILY_DEVICE_MANAGEMENT,
        SERVICE_FAMILY_ROUTING,
        SERVICE_FAMILY_TUNNELLING,
    )

    families: dict[int, bool] = {}
    if passwords:
        families[SERVICE_FAMILY_DEVICE_MANAGEMENT] = True
        if "Tunneling" in kinds:
            families[SERVICE_FAMILY_TUNNELLING] = all(
                bus_interface.secure for bus_interface in project.bus_interfaces
            )
    if "Routing" in kinds and backbone is not None:
        families[SERVICE_FAMILY_ROUTING] = True
    return families


def _bus_interfaces(device: Device) -> list[tuple[str, str, int]]:
    """The application's bus interfaces as ``(@Id, @AccessType, @AddressIndex)``, in order."""
    return _app_bus_interfaces(device.app) if device.app is not None else []


def _app_bus_interfaces(app: Application) -> list[tuple[str, str, int]]:
    # From the program's digest: once it is cached, without loading the program. Keyed by the
    # language the program is read in, as the project model reads it.
    from xknxeditor.proj.core.application_digest import application_digest

    source = app.source
    digest = application_digest(app, (source.language or "") if source else "")
    return [
        (bus_interface.id, bus_interface.access_type, bus_interface.address_index)
        for bus_interface in digest.bus_interfaces
    ]


def _tunnelling_interfaces(device: Device) -> dict[str, int]:
    """The application's tunnelling bus interfaces: ``@Id`` -> ``@AddressIndex``."""
    return {
        ref: index
        for ref, access, index in _bus_interfaces(device)
        if access == "Tunneling"
    }


def _int_or(value: str | None, default: int) -> int:
    try:
        return int(value) if value is not None else default
    except ValueError:
        return default


def _float_or(value: str | None, default: float) -> float:
    try:
        return float(value) if value is not None else default
    except ValueError:
        return default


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
        the message for an address that cannot be read (nothing changes then), else None."""
        from xknxeditor.proj.core.ip_settings import parse_ipv4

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
        except ValueError:
            return S.CONFIGURE_IP_INVALID
        if changed:
            self._bump(structural=False)
        return None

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
        """Devices with unloaded commissioning parts, including missing product data.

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
        """The pending parts of a device as shown in the trees, in the current language; for a
        coupler whose filter table is out of date (a device it routes has unsynced group
        communication) the filter-table hint, when the coupler itself has nothing else pending."""
        text = pending_download_text(self.pending_downloads().get(node_id, ()))
        if text:
            return text
        if node_id in self.couplers_needing_download():
            return S.FILTER_TABLE_PENDING
        return ""

    @revision_cached
    def couplers_needing_download(self) -> frozenset[int]:
        """Couplers whose filter table may be out of date: a device whose links cross the coupler
        has group communication that is not loaded yet, so the routed set differs from what the
        coupler holds. A display hint only (it clears once that device is programmed, even if the
        coupler itself has not been re-programmed); the table is recomputed fresh at the next
        coupler download regardless."""
        coupler_ids = self._coupler_node_ids()
        if not coupler_ids:
            return frozenset()
        pending = self.pending_downloads()
        ia_by_node: dict[int, int] = {}
        for device in self.devices:
            ia = _parse_individual_address(device.individual_address)
            if ia is not None:
                ia_by_node[device.node_id] = ia
        pending_comm = {
            ia_by_node[node_id]
            for node_id, parts in pending.items()
            if "group_communication" in parts and node_id in ia_by_node
        }
        if not pending_comm:
            return frozenset()
        links = self._all_device_group_addresses()
        result: set[int] = set()
        for node_id in coupler_ids:
            device = self.find_device_by_node_id(node_id)
            address = ia_by_node.get(node_id)
            if device is None or address is None:
                continue
            routed = set(self._routed_group_addresses_for(device, address, links) or ())
            if routed and any(links.get(ia, set()) & routed for ia in pending_comm):
                result.add(node_id)
        return frozenset(result)

    def download_parts(self, node_id: int, scope: "DownloadScope") -> "PartialDownload":
        """What a download of ``scope`` loads into the device: a partial one
        (``DownloadScope.PARTIAL``) what the device still needs, from its loaded flags (see
        ``partial_scope``); any other scope as it is. During project I/O the queue keeps
        PARTIAL unresolved until it can read the loaded flags under the lock."""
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
        finally:
            self._io_lock.release()
        return partial_scope(
            individual_address_loaded=info is not None
            and info.individual_address_loaded,
            application_program_loaded=info is not None
            and info.application_program_loaded,
            parameters_loaded=info is not None and info.parameters_loaded,
            communication_part_loaded=info is not None
            and info.communication_part_loaded,
            medium_config_loaded=info is not None and info.medium_config_loaded,
        )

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
        device: the installation's routing backbone key, and the device authentication code, the
        management password and the tunnelling users' passwords from the project (else from the
        loaded ``keyring``). The password hashes are only written with the management password
        known, so the device's management access is never replaced by an unknown one. ``None``
        when the device is not such a device or nothing is known for it."""
        from xknxeditor.download.ip_secure import IpSecureConfig

        if (
            self._pid is None
            or device.app is None
            or not device.app.facts.is_secure_enabled
        ):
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
        installation = row.segment.line.area.installation.extra_attributes or {}
        kinds = {access for _ref, access, _index in _bus_interfaces(device)}
        # The backbone key is the routing one: only a device that routes takes it, and not while
        # the installation's backbone security is switched off.
        backbone = (
            self._svc.ip_backbone_key(self._pid)
            if "Routing" in kinds
            and installation.get("IPRoutingBackboneSecurity") != "Off"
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
        if backbone is None and authentication is None and not passwords:
            return None
        tolerance = _int_or(installation.get("IPRoutingLatencyTolerance"), 2000)
        fraction = _float_or(installation.get("IPSyncLatencyFraction"), 0.1)
        return IpSecureConfig(
            backbone_key=backbone,
            device_authentication_passphrase=authentication,
            user_passwords=passwords,
            tunnelling_users=tunnelling,
            secured_families=_secured_families(kinds, project, passwords, backbone),
            multicast_latency_tolerance_ms=tolerance,
            # PID_SYNC_LATENCY_FRACTION is a DPT 5.001 scaling: 0..255 for 0..100 %.
            sync_latency_fraction=max(0, min(255, round(fraction * 255))),
        )

    def record_ip_secure_download(
        self, device: Device, config: "IpSecureConfig"
    ) -> None:
        """Record the KNX IP Secure settings a secure download wrote (``config``)."""
        from xknxeditor.download.ip_secure import (
            MANAGEMENT_USER_ID,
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
        result: object = None,
    ) -> None:
        """Record a successful download of ``scope_value`` (a DownloadScope value): its loaded
        flags, the serial number and MAC address read and, except for an unload, the time. An
        unload clears the image of the last download, an unload of everything also the serial
        number, MAC and IP address. ``medium_config``: a partial download loaded the medium
        configuration too. A serial number that cannot tell the device apart is not
        recorded. Only the individual address went into the device: with another serial number
        than the project has for it, it is another one, which holds nothing else of it."""
        from xknxeditor.download.serial_numbers import suspicious_serial_number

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
            clear_network=scope_value == "unload_all",
            binary_updates=getattr(result, "binary_updates", None),
            **flags,
        )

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
    ) -> None:
        """Record a device's commissioning state (loaded ticks / serial / last download / MAC
        address / the IP address it was found at); ``download`` for what a download recorded
        (the device's "Last Modified" stays); ``clear_load_data`` / ``clear_network`` for what an
        unload removed.

        A download can report its own result, as can a device read or a confirmed serial
        takeover (``from_device``). Manual edits must wait until programming ends. A serial number
        read from the device that is not the one the project has is that of another device: what
        the project counts as loaded is not in it, and like a download it is not undone.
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
