"""One attempt to open a connection, kept so that Retry can try the same again."""

from __future__ import annotations

from dataclasses import dataclass

from xknx.io.connection import ConnectionType
from xknx.io.gateway_scanner import GatewayDescriptor

from xknxeditor.app.plugins.connection.configured import ConfiguredConnection
from xknxeditor.app.plugins.connection.discovery import split_endpoint
from xknxeditor.app.plugins.connection.usb import UsbTarget


@dataclass(frozen=True, slots=True)
class ConnectAttempt:
    """What was connected to, as the connection settings said when the attempt began.
    ``configured`` is the connection it was chosen from: a configured one or, with
    ``of_project``, the project's own; None for any other."""

    controller_ip: str
    connection_type: ConnectionType
    gateway: GatewayDescriptor | None
    multicast_group: str
    usb_target: UsbTarget | None
    configured: ConfiguredConnection | None = None
    of_project: bool = False

    def same_target(self, other: ConnectAttempt) -> bool:
        """Whether ``other`` leads to the same interface or multicast group."""
        return self._target == other._target

    @property
    def _target(self) -> object:
        if self.usb_target is not None:
            return self.usb_target
        if self.connection_type == ConnectionType.ROUTING:
            return self.multicast_group
        return split_endpoint(self.controller_ip)
