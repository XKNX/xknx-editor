"""Which interfaces are only connected with KNX IP Secure until the user chooses otherwise."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import cast

from xknx.io.connection import ConnectionConfig, ConnectionType

from xknxeditor.app.plugins.connection.discovery import split_endpoint
from xknxeditor.app.plugins.connection.messages import S

SECURED_TYPES = (ConnectionType.TUNNELING_TCP_SECURE, ConnectionType.ROUTING_SECURE)

# By ``tunnel_key`` or ``routing_key``: True once it was connected with KNX IP Secure, False when
# the user chose to connect without it.
SecuredInterfaces = Mapping[str, bool]


class UnsecuredConnectionError(ConnectionError):
    """The connection would no longer be secured, which only the user can allow (for
    ``interface``, its key)."""

    def __init__(self, interface: str) -> None:
        super().__init__(S.CONNECT_SECURED_BEFORE)
        self.interface = interface


def tunnel_key(address: str) -> str:
    """The interface at ``address`` (``host`` or ``host:port``)."""
    host, port = split_endpoint(address)
    return f"{host.lower()}:{port}"


def routing_key(multicast_group: str, backbone_key: bytes | None = None) -> str:
    """The installation with ``backbone_key`` in ``multicast_group``, which most installations
    share; without the key any of them. The key itself is not in it, only a digest."""
    if backbone_key is None:
        return f"routing {multicast_group}"
    digest = hashlib.sha256(b"KNX IP Secure backbone" + backbone_key).hexdigest()
    return f"routing {multicast_group} {digest[:16]}"


def secured_keys(config: ConnectionConfig) -> tuple[str, ...]:
    """What to keep about ``config``; empty for a connection without KNX IP Secure."""
    if config.connection_type is ConnectionType.TUNNELING_TCP_SECURE:
        return (tunnel_key(f"{config.gateway_ip}:{config.gateway_port}"),)
    secure = config.secure_config
    if (
        config.connection_type is ConnectionType.ROUTING_SECURE
        and secure is not None
        and secure.backbone_key is not None
    ):
        group = str(config.multicast_group)
        return (routing_key(group), routing_key(group, secure.backbone_key))
    return ()


def check_unsecured(
    interface: str, secured: SecuredInterfaces, *, expected: bool = False
) -> None:
    """Raise :class:`UnsecuredConnectionError` when ``interface`` (its key) was secured before, or
    is ``expected`` to be, and the user did not allow a connection without KNX IP Secure."""
    if secured.get(interface, expected):
        raise UnsecuredConnectionError(interface)


def from_settings(value: object) -> dict[str, bool]:
    if not isinstance(value, dict):
        return {}
    return {
        key: secured
        for key, secured in cast(dict[object, object], value).items()
        if isinstance(key, str) and isinstance(secured, bool)
    }
