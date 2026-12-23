"""The IP settings of an IP device: its ``IPConfig`` in the project.

``Assign`` says how the device gets its IP address: ``Auto`` (DHCP/AutoIP, the default) or
``Fixed``. ``IPAddress`` is the fixed address, and with ``Auto`` the address the device was last
assigned; ``SubnetMask`` and ``DefaultGateway`` belong to a fixed address. ``MACAddress`` is read
from the device by a download. Changing how the address is assigned keeps the addresses.

What can be wrong with a fixed address is an :class:`IpFault`. A value that is never right, whatever
the others are, is refused when it is set (:class:`IpSettingsError`); what the values only are
together, or while one is missing, :func:`fixed_address_faults` tells, so that they can be filled in
one after the other and a project that brings them along still opens.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Collection, Mapping
from enum import Enum, auto

ASSIGN_AUTO = "Auto"
ASSIGN_FIXED = "Fixed"
ASSIGNMENTS = (ASSIGN_AUTO, ASSIGN_FIXED)
# The address an empty "Assigned IP Address" stores.
NO_ADDRESS = "0.0.0.0"
# Addresses that stand for "not known": shown as unknown, never as an address.
UNKNOWN_ADDRESSES = frozenset({NO_ADDRESS, "255.255.255.255"})
# The value a missing address of a fixed assignment shows.
NONE_ADDRESS = "255.255.255.255"
# How far next_free_address looks.
_MAX_TRIES = 1 << 16

_DIGITS = "0123456789abcdef"


def parse_ipv4(text: str) -> str:
    """``text`` as a dotted IPv4 address ("192.168.1.10").

    Read like the usual address parsers: one to four parts separated by dots, each decimal,
    hexadecimal (``0x1f``) or octal (a leading ``0``); the last part fills the octets left, so
    "192.168.1" is 192.168.0.1 and "1" is 0.0.0.1. Raises ``ValueError`` for anything else.
    """
    parts = text.strip().split(".")
    if not 1 <= len(parts) <= 4:
        raise ValueError(f"invalid IP address: {text!r}")
    values = [_part(part, text) for part in parts]
    remaining = 5 - len(values)
    if any(value > 0xFF for value in values[:-1]) or values[-1] >= 1 << (8 * remaining):
        raise ValueError(f"invalid IP address: {text!r}")
    octets = [*values[:-1], *values[-1].to_bytes(remaining, "big")]
    return ".".join(str(octet) for octet in octets)


def _part(part: str, text: str) -> int:
    lowered = part.lower()
    if lowered.startswith("0x"):
        digits, base = lowered[2:], 16
    elif len(lowered) > 1 and lowered.startswith("0"):
        digits, base = lowered[1:], 8
    else:
        digits, base = lowered, 10
    if not digits or any(digit not in _DIGITS[:base] for digit in digits):
        raise ValueError(f"invalid IP address: {text!r}")
    return int(digits, base)


def known_address(address: str | None) -> str | None:
    """``address`` unless it is missing or stands for "not known" (0.0.0.0, 255.255.255.255)."""
    return None if address is None or address in UNKNOWN_ADDRESSES else address


class IpFault(Enum):
    """What is wrong with the IP settings of a device with a fixed address."""

    NO_ADDRESS = auto()
    NO_MASK = auto()
    # An address no device can have.
    UNREADABLE = auto()
    UNSPECIFIED = auto()  # 0.0.0.0/8
    LOOPBACK = auto()
    MULTICAST = auto()
    BROADCAST = auto()  # 255.255.255.255
    INVALID_MASK = auto()
    # The first and the last address of the network the subnet mask gives.
    NETWORK_ADDRESS = auto()
    NETWORK_BROADCAST = auto()
    GATEWAY_OUTSIDE = auto()


class IpSettingsError(ValueError):
    """A value of the IP settings that is never right: its ``fault`` and the ``value``, dotted."""

    def __init__(self, fault: IpFault, value: str) -> None:
        super().__init__(f"unusable IP setting {value}: {fault.name.lower()}")
        self.fault = fault
        self.value = value


def _read(text: str) -> ipaddress.IPv4Address | None:
    """A stored address, read as strictly as a download does: it does not write any other."""
    try:
        return ipaddress.IPv4Address(text.strip())
    except ValueError:
        return None


def address_fault(address: str) -> IpFault | None:
    """Why no device can have ``address``, in whatever network; None when one can."""
    ip = _read(address)
    if ip is None:
        return IpFault.UNREADABLE
    if ip.packed[0] == 0:
        return IpFault.UNSPECIFIED
    if ip.is_loopback:
        return IpFault.LOOPBACK
    if ip.is_multicast:
        return IpFault.MULTICAST
    if ip == ipaddress.IPv4Address("255.255.255.255"):
        return IpFault.BROADCAST
    return None


def is_subnet_mask(mask: str) -> bool:
    """Whether ``mask`` is a subnet mask a device can work with: ones followed by zeros, at least
    one of each (255.255.255.255 leaves no other device in the network)."""
    ip = _read(mask)
    if ip is None:
        return False
    zeros = int(ip) ^ 0xFFFFFFFF
    return zeros not in (0, 0xFFFFFFFF) and zeros & (zeros + 1) == 0


def fixed_address_faults(config: Mapping[str, str]) -> list[IpFault]:
    """What is wrong with the fixed address of ``config`` (an ``IPConfig`` with ``Assign``
    "Fixed"), by itself: another device with the same address is not known here."""
    address = config.get("IPAddress")
    mask = config.get("SubnetMask")
    faults: list[IpFault] = []
    if not address:
        faults.append(IpFault.NO_ADDRESS)
    elif fault := address_fault(address):
        faults.append(fault)
    if not mask:
        faults.append(IpFault.NO_MASK)
    elif not is_subnet_mask(mask):
        faults.append(IpFault.INVALID_MASK)
    if faults or not address or not mask:
        return faults
    interface = ipaddress.IPv4Interface(f"{address.strip()}/{mask.strip()}")
    network = interface.network
    # A network of two addresses uses both (RFC 3021).
    if network.prefixlen < 31:
        if interface.ip == network.network_address:
            faults.append(IpFault.NETWORK_ADDRESS)
        elif interface.ip == network.broadcast_address:
            faults.append(IpFault.NETWORK_BROADCAST)
    gateway = known_address(config.get("DefaultGateway"))
    if gateway and ((ip := _read(gateway)) is None or ip not in network):
        faults.append(IpFault.GATEWAY_OUTSIDE)
    return faults


def next_free_address(address: str, mask: str, used: Collection[str]) -> str | None:
    """The address after ``address`` in its network (the subnet ``mask`` gives it) that is not in
    ``used``, going on at the start of the network after its end. None when there is none, or when
    the two name no network."""
    if address_fault(address) or not is_subnet_mask(mask):
        return None
    interface = ipaddress.IPv4Interface(f"{address.strip()}/{mask.strip()}")
    network = interface.network
    first, last = int(network.network_address), int(network.broadcast_address)
    # A network of two addresses uses both (RFC 3021).
    if network.prefixlen < 31:
        first, last = first + 1, last - 1
    size = last - first + 1
    for step in range(1, min(size, _MAX_TRIES)):
        candidate = str(
            ipaddress.IPv4Address(first + (int(interface.ip) - first + step) % size)
        )
        if candidate not in used and address_fault(candidate) is None:
            return candidate
    return None


def check_values(
    *,
    ip_address: str | None,
    subnet_mask: str | None,
    default_gateway: str | None,
    fixed: bool,
) -> None:
    """Refuse a new value (dotted; None: not changed) that is never right, whatever the others
    are, with :class:`IpSettingsError`. "Not known" (0.0.0.0, 255.255.255.255) is one a default
    gateway can have, and an address that is not ``fixed``."""
    if not fixed:
        ip_address = known_address(ip_address)
    for address in (ip_address, known_address(default_gateway)):
        if address is not None and (fault := address_fault(address)):
            raise IpSettingsError(fault, address)
    if subnet_mask is not None and not is_subnet_mask(subnet_mask):
        raise IpSettingsError(IpFault.INVALID_MASK, subnet_mask)
