from collections.abc import (
    Mapping,
    Sequence,
)
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from xknxeditor.app.device import (
    ComObjectFlags,
    Device,
)
from xknxeditor.prod import Application
from xknxeditor.proj.core.ga_security import SecurityContext

if TYPE_CHECKING:
    from xknxeditor.app.plugins.keyring.service import KeyringIpSecrets
    from xknxeditor.app.plugins.project.service_mixins._declared import (
        Declared as ProjectService,
    )
    from xknxeditor.proj.core.application_digest import SecurityDigest
    from xknxeditor.proj.core.service import (
        IpSecrets,
    )
    from xknxeditor.proj.models import ComObject as ComObjectRow
    from xknxeditor.proj.models import Device as DeviceRow

__all__ = [
    "SENDING_FLAGS",
    "IpSecureInterface",
    "IpSecureSettings",
    "KeyringExport",
    "_ProductSecurity",
    "_app_bus_interfaces",
    "_bus_interfaces",
    "_float_or",
    "_int_or",
    "_secure_sender_score",
    "_secured_families",
    "_security_role_masks",
    "_tunnelling_interfaces",
    "flags_let_send",
    "ip_secure_users",
    "tunnelling_users",
]


# The flags (as stored) an object needs one or the other of to send, see
# ``_ProductSecurity.can_send``.
SENDING_FLAGS = frozenset(
    {"communication_flag", "transmit_flag", "read_flag", "read_on_init_flag"}
)


def flags_let_send(flags: ComObjectFlags) -> bool:
    """Whether a group object with these flags can send on its group addresses: it communicates
    and transmits, answers read requests or requests a read on init."""
    return flags.communication and (flags.transmit or flags.read or flags.read_on_init)


def _security_role_masks(device: Device) -> dict[str, int]:
    """The device application's security roles: ``SecurityRole @Id`` -> ``@Mask``."""
    if device.app is None:
        return {}
    roles = device.app.program.static.security_roles
    if roles is None:
        return {}
    return {role.id: role.mask for role in roles.security_role}


@dataclass(frozen=True)
class IpSecureInterface:
    """A bus interface of a KNX IP Secure device as the settings show it: its ``@RefId``, kind
    (``"Tunneling"``/``"Routing"``), user id (``None`` for routing and for a tunnel without a
    user, see :func:`tunnelling_users`), tunnelling address (``None`` for routing) and
    password."""

    ref_id: str
    access: str
    user_id: int | None
    address: str | None
    password: str


@dataclass(frozen=True)
class KeyringExport:
    """What an export of the project's keys as a keyring holds, and what it had to leave out."""

    # How many devices are in the keyring.
    devices: int
    # The devices with a Tool Key that are not in it, as they have no individual address.
    without_address: list[str]
    # The devices in it whose tunnels are not, as their product data is missing.
    without_tunnels: list[str]


@dataclass(frozen=True)
class IpSecureSettings:
    """The KNX IP Secure settings of a device: its authentication code, its commissioning
    password, whether its tunnels are secured and its bus interfaces."""

    authentication_code: str
    commissioning_password: str
    secure_tunnelling: bool
    interfaces: list[IpSecureInterface]


class _ProductSecurity(SecurityContext):
    """What the catalog and the application programs tell the project's security domains: which
    devices are couplers used as Security Proxy, on which address a bus interface is, and whether
    an internal bus interface is secured."""

    def __init__(self, service: "ProjectService") -> None:
        self._service = service
        # What the applications say of their group objects, by application.
        self._digests: dict[Application, SecurityDigest] = {}

    def can_send(self, com_object: "ComObjectRow") -> bool:
        device = com_object.device
        app = self._service._resolve_app(  # pyright: ignore[reportPrivateUsage]
            device.hardware2program_ref_id, device.application_program_ref_id
        )
        default: dict[str, bool] = {}
        if app is not None:
            digest = self._digests.get(app)
            if digest is None:
                from xknxeditor.proj.core.application_digest import security_digest

                # Not from the program: those of a whole project may not fit in memory
                # together and would then be loaded again and again.
                digest = self._digests[app] = security_digest(app)
            default = digest.flags(com_object.ref_id)

        def on(flag: str) -> bool:
            stored = cast("bool | None", getattr(com_object, f"{flag}_flag"))
            # One the application does not tell counts as set, as for an unknown object.
            return default.get(flag, True) if stored is None else stored

        return flags_let_send(
            ComObjectFlags(
                communication=on("communication"),
                read=on("read"),
                transmit=on("transmit"),
                read_on_init=on("read_on_init"),
            )
        )

    def coupler(self, device: "DeviceRow") -> tuple[bool, bool]:
        program = device.hardware2program_ref_id
        found = self._service._coupler_device(program)  # pyright: ignore[reportPrivateUsage]
        if program is None or found is None or not found.is_coupler:
            return False, False
        catalog = self._service._catalog  # pyright: ignore[reportPrivateUsage]
        return True, "SecurityProxy" in catalog.coupler_capabilities(program)

    def product(self, device: "DeviceRow") -> tuple[str | None, str | None]:
        return device.hardware2program_ref_id, device.application_program_ref_id

    def interface_index(self, device: "DeviceRow", ref_id: str) -> int:
        app = self._service._resolve_app(  # pyright: ignore[reportPrivateUsage]
            device.hardware2program_ref_id, device.application_program_ref_id
        )
        if app is None:
            return 0
        return next(
            (
                index
                for ref, _access, index in _app_bus_interfaces(app)
                if ref == ref_id
            ),
            0,
        )

    def is_tunnel(self, device: "DeviceRow", ref_id: str) -> bool:
        app = self._service._resolve_app(  # pyright: ignore[reportPrivateUsage]
            device.hardware2program_ref_id, device.application_program_ref_id
        )
        # As the download: only a KNX IP Secure device has such tunnels (see _tunnel_senders).
        return (
            app is not None
            and any(
                ref == ref_id and access == "Tunneling"
                for ref, access, _index in _app_bus_interfaces(app)
            )
            and self._service._ip_secure_application(  # pyright: ignore[reportPrivateUsage]
                app, device.hardware2program_ref_id
            )
        )

    def interface_secure(self, device: "DeviceRow", ref_id: str, stored: bool) -> bool:
        app = self._service._resolve_app(  # pyright: ignore[reportPrivateUsage]
            device.hardware2program_ref_id, device.application_program_ref_id
        )
        if app is None:
            return stored
        access = next(
            (
                access
                for ref, access, _index in _app_bus_interfaces(app)
                if ref == ref_id
            ),
            None,
        )
        if access != "Internal":
            return stored
        return bool(app.facts.is_secure_enabled)


def _secure_sender_score(
    flags: ComObjectFlags, *, write: bool, transmit_only: bool, slow: bool
) -> int:
    """How well a group object of a device suits for sending a secured group telegram for a
    connection (the higher the better): a write best from one that communicates and transmits,
    a read best from one that communicates and reads on init, then from one that communicates
    and transmits; on RF, a device that only transmits, then one that receives slowly, comes
    after the others."""
    if write:
        scores = (10, 5, 4) if flags.communication and flags.transmit else (3, 2, 1)
    elif flags.communication and flags.read_on_init:
        scores = (10, 6, 4)
    elif flags.communication and flags.transmit:
        scores = (6, 5, 4)
    else:
        scores = (3, 2, 1)
    if transmit_only:
        return scores[2]
    return scores[1] if slow else scores[0]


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
    entry with that address; it fills in an entry the project leaves free, for a user that is
    free too or has the same password (tunnels with the same password share one). Without a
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
        if passwords.get(user_id, password) != password or octet not in addresses:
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
    routing: bool | None,
) -> dict[int, bool]:
    """Which KNXnet/IP service families a secure download makes require security: device
    management and tunnelling once their passwords are written (the tunnels as their bus
    interfaces say, ``@IsSecureEnabled``), routing as ``routing`` tells. Tunnelling without a bus
    interface for it is left alone, as is a family without its passwords and the routing with
    None."""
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
    if routing is not None:
        families[SERVICE_FAMILY_ROUTING] = routing
    return families


def _bus_interfaces(device: Device) -> list[tuple[str, str, int]]:
    """The application's bus interfaces as ``(@Id, @AccessType, @AddressIndex)``, in order."""
    from xknxeditor.proj.core.application_digest import program_bus_interfaces

    app = device.app
    if app is None:
        return []
    # Asked for every device shown, and most have none: a digest not kept yet takes half a second
    # for a large program. With interfaces it is made: the next opening of the project reads them
    # from it, without the program.
    if app.loaded and not program_bus_interfaces(app.program):
        return []
    return _app_bus_interfaces(app)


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
