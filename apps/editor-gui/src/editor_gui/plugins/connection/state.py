"""Connection state shared by the UI, KNX loop and MCP workers."""

from enum import Enum
from threading import Condition


class ConnectionState(Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DISCONNECTING = "disconnecting"
    ERROR = "error"

    @property
    def can_connect(self) -> bool:
        return self in (ConnectionState.DISCONNECTED, ConnectionState.ERROR)


class ConnectionStateMonitor:
    """Publish transitions and wake all clients waiting for a connection attempt."""

    def __init__(self) -> None:
        self._changed = Condition()
        self._state = ConnectionState.DISCONNECTED

    @property
    def state(self) -> ConnectionState:
        with self._changed:
            return self._state

    @state.setter
    def state(self, value: ConnectionState) -> None:
        with self._changed:
            self._state = value
            self._changed.notify_all()

    def wait_for_connect(self, timeout: float) -> ConnectionState:
        """Return the resulting state, or CONNECTING if the timeout expired."""
        with self._changed:
            self._changed.wait_for(
                lambda: self._state != ConnectionState.CONNECTING, timeout
            )
            return self._state
