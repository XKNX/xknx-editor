from __future__ import annotations

import asyncio
import contextlib
import datetime
import functools
import inspect
import threading
import time
import traceback
from collections.abc import (
    Awaitable,
    Callable,
    Collection,
    Coroutine,
    Generator,
    Sequence,
)
from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.exceptions import (
    CommunicationError,
    ConfirmationError,
    CouldNotParseAddress,
    ManagementConnectionError,
)
from xknx.io.connection import ConnectionType
from xknx.management.procedures.device.dm_restart_r_co import dm_restart
from xknx.management.procedures.network.nm_individual_address_read import (
    nm_individual_address_read,
)
from xknx.management.procedures.network.nm_individual_address_serial_number_write import (
    nm_individual_address_serial_number_write,
)
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from xknxeditor.app.canceled_operation import CanceledWithHint
from xknxeditor.app.error_text import without_credentials
from xknxeditor.app.identifying import Gateway, Identifying, RunnerKind
from xknxeditor.app.plugins.connection.messages import S
from xknxeditor.app.plugins.connection.state import ConnectionState as ConnectionState
from xknxeditor.app.plugins.connection.state import ConnectionStateMonitor
from xknxeditor.app.programming_led import (
    CANCEL_TIMEOUT,
    STOP_TIMEOUT,
    Led,
    ProgrammingLed,
    scans_with,
    switches_with,
)
from xknxeditor.download.log_text import without_keys
from xknxeditor.download.route import KeptAnswers

if TYPE_CHECKING:
    from xknx import XKNX
    from xknx.secure.data_secure import DataSecure

    from xknxeditor.app.device import Device
    from xknxeditor.app.memory_read import MemoryReadRequest
    from xknxeditor.app.net import TelegramSource
    from xknxeditor.app.plugin_blob_readers.siemens_dali.download import Configuration
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.connection.group_security import ConnectionDataSecure
    from xknxeditor.app.plugins.keyring.service import KeyringService
    from xknxeditor.app.plugins.project.service import RouteCoupler
    from xknxeditor.app.programming_led import Scan, Switch
    from xknxeditor.app.programming_siemens_dali2 import IdentificationControl
    from xknxeditor.catalog.core.hardware import FactoryData
    from xknxeditor.download.communication_path import Installation, KnxMedium
    from xknxeditor.download.data_secure import DeviceSecurity
    from xknxeditor.download.errors import RestartDoubt, RestartUnconfirmed
    from xknxeditor.download.image import GroupCommunication
    from xknxeditor.download.ip_config import IpDeviceConfig
    from xknxeditor.download.ip_secure import IpSecureConfig
    from xknxeditor.download.master_reset import MasterResetResult
    from xknxeditor.download.scope import DownloadScope
    from xknxeditor.prod import Application, MasterData
    from xknxeditor.proj.core.service import DeviceKeys
    from xknxeditor.recover import AppId


def _exc_traceback(exc: BaseException) -> str:
    """The full formatted traceback of ``exc`` (including any chained cause). Logged on a failed
    bus operation so an intermittent, hard-to-reproduce error (e.g. a cross-thread DB race) keeps
    its stack instead of only a one-line message."""
    return "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))


@dataclass(frozen=True, slots=True)
class LinkInfo:
    """The connection the bus is reached through, as recordings describe it."""

    name: str
    # The IP address; for a USB interface its device path (empty when unknown).
    host: str
    port: int
    # "IpTunneling", "IpRouting" or "Usb".
    connector: str
    # "Udp" or "Tcp"; empty for routing and USB.
    protocol: str = ""
    medium: str = "Tp"
    # Local device access through a USB interface: the individual address of its own device,
    # the only one reached ("" while unknown); None for a connection to the bus.
    local_device: str | None = None

    @property
    def target(self) -> tuple[str, str, int, str]:
        """The interface and transport, independent of the recording's display name."""
        return self.connector, self.host, self.port, self.protocol

    @property
    def options(self) -> str:
        """The connection's option string, e.g. for a recording's start entry."""
        if self.connector == "Usb":
            path = f"DevicePath={self.host};" if self.host else ""
            return f'Type=Usb;{path}Name="{self.name}";AutoReconnect=True'
        if self.connector == "IpRouting":
            return (
                f"Type=IpRouting;MulticastAddress={self.host};"
                f'Name="{self.name}";AutoReconnect=True'
            )
        return (
            f"Type={self.connector};HostAddress={self.host};ProtocolType={self.protocol};"
            f'Name="{self.name}";AutoReconnect=True'
        )

    @property
    def endpoint_name(self) -> str:
        """The name with the endpoint, e.g. ``IP Tunneling (192.168.1.10:3671 Udp)``."""
        if self.connector == "Usb":
            if self.local_device is None:
                return f"{self.name} (USB)"
            device = f" {self.local_device}" if self.local_device else ""
            return f"{self.name} (USB, local device{device})"
        suffix = f" {self.protocol}" if self.protocol else ""
        return f"{self.name} ({self.host}:{self.port}{suffix})"


# Log records of an operation that ends in the operations history (a programming, its test, a
# device info readout, a parameter script, a restart, a master reset, a DALI run): the user sees
# its failure there, so it raises no toast (``widgets.toasts.log_toast``).
SHOWN_IN_OPERATIONS = "operations"
# Log records the user sees elsewhere, which raise no toast either: by the caller of the operation
# (``refusals_shown``), in the status bar, or in the window it belongs to. One with a message of
# its own is logged with that text as ``told`` (see ``LogService``).
SHOWN_BY_CALLER = "caller"
SHOWN_IN_STATUS_BAR = "status bar"
SHOWN_IN_WINDOW = "window"
# Only in the log: nothing the user asked for failed.
LOG_ONLY = "log only"
# Logged when no device can send a group telegram the connection sends secured.
NO_SECURE_SENDER_FOR_WRITE = (
    "No suitable device available for sending this secure group value write"
)
NO_SECURE_SENDER_FOR_READ = (
    "No suitable device available for sending this secure group value read"
)
# Logged while a secured operation keeps a device from sending one.
SECURED_OPERATION_RUNS = (
    "Not sent secured while a secured operation is running on the bus"
)


_refusals_shown: ContextVar[bool] = ContextVar("refusals_shown", default=False)


@contextmanager
def refusals_shown(shown: bool = True) -> Generator[None]:
    """Within, the caller shows itself why an operation was refused (``take_refusal``, or the
    error of its future), so no other message tells it. It also holds for an operation started
    within that first waits for its connection."""
    token = _refusals_shown.set(shown)
    try:
        yield
    finally:
        _refusals_shown.reset(token)


def send_failure_text(error: BaseException) -> str:
    """Why a telegram was not sent, for the user."""
    from xknxeditor.app.plugins.connection.write_guard import (
        BusWritesBlocked,
        ProtectedRefused,
    )

    if isinstance(error, ProtectedRefused):
        return S.SEND_PROTECTED
    if isinstance(error, BusWritesBlocked):
        return S.REFUSED_WRITES_BLOCKED
    if isinstance(error, ConfirmationError):
        return S.SEND_NOT_CONFIRMED
    return S.SEND_FAILED.format(error=str(error) or type(error).__name__)


@dataclass(frozen=True, slots=True)
class _Refusal:
    """Why an operation was refused, and when. ``common``: for what every caller can find out
    itself (no connection, a busy bus), and may say in more detail."""

    text: str
    at: float
    common: bool


class DeviceCertificateRequired(Exception):
    """A secure download needs the device's FDSK: it still uses its factory key, which the
    project does not know (no device certificate for its serial number)."""


@dataclass(frozen=True, slots=True)
class LocalDevice:
    """The connection reaches the own device of a KNX USB interface through its cEMI Transport
    Layer (local device access) instead of the bus: only this device, by its individual address
    (None while it is unknown: then the device first connected to)."""

    address: str | None


# The operations (``ConnectionService.begin_operation``) that only read a device: what a coupler
# passes stays as it is.
_READING_OPERATIONS = frozenset(
    {"test", "read_memory", "device_info", "recover", "scan_progmode"}
)

# What an operation reaches besides devices: group telegrams, broadcasts, or the bus monitor.
LocalReach = Literal["group", "broadcast", "bus_monitor"]


def _address_text(address: str) -> str:
    """An individual address as it is printed (``1.0.2``), ``address`` itself when it is none."""
    try:
        return str(IndividualAddress(address.strip()))
    except CouldNotParseAddress:
        return address


class OperationNotStarted(Exception):
    """An operation that a connection was opened for did not start (the reason is the one it
    gave itself, e.g. on its queue entry)."""


class BusmonitorState(Enum):
    OFF = "off"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"


class OperationConnector(Protocol):
    """Opens a connection for online operations while none is open (the connection plugin):
    through the backbone's Bus Connection, else the one the user selects."""

    def open(self) -> Future[None]:
        """A connection for one more operation: done once it is open, canceled when the user
        canceled the selection. Each call is balanced by ``release``."""
        ...

    def release(self) -> None:
        """An operation has ended; the connection closes after the last one."""
        ...

    def opened_for_operations(self) -> bool:
        """Whether the open connection was opened for operations: one started now uses it
        too, so it stays open until that one has ended. Also while it closes: one started now
        waits for another."""
        ...

    def submit(self, fn: Callable[[], None]) -> None:
        """Run ``fn`` on the main thread."""
        ...


def _siemens_dca_configuration(device: Device, blob: bytes) -> Configuration:
    from xknxeditor.app.plugin_blob_readers.siemens_dali.download import (
        compile_configuration,
    )

    if device.app is None:
        raise ValueError("Missing Siemens application")
    current = next((e.data for e in device.binary_data if e.name == "BLOB_PARA"), None)
    if current != blob:
        raise ValueError("Siemens DALI configuration changed while queued")
    return compile_configuration(blob, device.app.id)


def _connects[F: Callable[..., Any]](op: str) -> Callable[[F], F]:
    """An online operation: while no connection is open it first connects through the
    ``OperationConnector`` (when there is one), then runs; its future is the operation's."""

    def decorate(method: F) -> F:
        @functools.wraps(method)
        def run(self: ConnectionService, *args: Any, **kwargs: Any) -> Any:
            target = args[0] if args else kwargs.get("device")
            scope = args[1] if len(args) > 1 else kwargs.get("scope")
            if op in (
                "dali_commissioning",
                "siemens_dali_commissioning",
                "abb_ibus",
            ):
                if kwargs.get("writes", op == "dali_commissioning") and (
                    self.writes_refused(op)
                    or (op == "dali_commissioning" and self.read_only_refused(target))
                ):
                    return None
                operation = args[1] if len(args) > 1 else kwargs.get("op")
                validate = getattr(operation, "validate_device", None)
                if validate is not None:
                    validate(target)
            elif op == "siemens_dca_program":
                if self.writes_refused(op):
                    return None
                if target is None:
                    raise ValueError("Missing Siemens device")
                blob = args[1] if len(args) > 1 else kwargs["blob_xml"]
                _siemens_dca_configuration(target, blob)
            connector = self.operation_connector
            connects = (
                connector is not None
                and not self.busmonitor_active
                and (self.xknx is None or connector.opened_for_operations())
            )
            # Reject invalid setup before opening a connection. A queued operation validates
            # again when it starts, since setup may change while waiting.
            if (
                (connects or self.xknx is None)
                and op == "program_device"
                and target is not None
                and not (scope is not None and scope.individual_address_only)
            ):
                from xknxeditor.app.plugin_providers import prepared_for

                communication = (
                    args[2] if len(args) > 2 else kwargs.get("group_communication")
                )
                prepared = prepared_for(
                    target, communication, programming_exception=ValueError
                )
                if prepared is not None:
                    from xknxeditor.download.scope import DownloadScope

                    prepared.check_scope(scope or DownloadScope.FULL, writing=True)
                del prepared
            if connects:
                closings = self.identifying.closings
                run_op = args[1] if len(args) > 1 else kwargs.get("op")

                def start() -> Any:
                    if (
                        op == "switch_programming_led_on"
                        or getattr(run_op, "identifies", None) is not None
                    ) and closings != self.identifying.closings:
                        # Nobody would stop what it starts.
                        self.refuse(
                            op,
                            S.REFUSED_PROJECT_CLOSED,
                            event=f"{op} refused: the project was closed",
                        )
                        return None
                    return self.start_operation(method, args, kwargs)

                return self.connect_for_operation(op, start)
            return self.start_operation(method, args, kwargs)

        return cast(F, run)

    return decorate


@dataclass(frozen=True, slots=True)
class EndedBusOperation:
    """A bus operation that held the operation slot (see ``begin_operation``) and has ended: what
    it did and where, when, and how it ended ("finished", "canceled" or "failed", with why)."""

    kind: str
    address: str
    started_at: datetime.datetime
    ended_at: datetime.datetime
    outcome: str = "finished"
    message: str | None = None


@dataclass(frozen=True)
class SecureTunnel:
    """The credentials of a KNX IP Secure tunnel: its user id, tunnelling address, password and
    the interface's device authentication code."""

    user_id: int
    individual_address: str
    password: str
    authentication: str | None = None


type DownloadProgress = tuple[tuple[int, int], tuple[int, int] | None]


def _needs_master(device: Device, scope: DownloadScope) -> bool:
    """Whether the load controls come from the mask in the KNX master data: not when the
    application brings a load procedure of its own, but always for an unload."""
    from xknxeditor.download.scope import DownloadScope
    from xknxeditor.namespaces.intermediate.load_procedure_style_t import (
        LoadProcedureStyle,
    )

    style = getattr(getattr(device, "app", None), "load_procedure_style", None)
    return (
        scope in (DownloadScope.UNLOAD, DownloadScope.UNLOAD_ALL)
        or style != LoadProcedureStyle.PRODUCT_PROCEDURE
    )


def _public(text: str) -> str:
    """``text`` without keys and passwords, as the user is told it."""
    return without_credentials(without_keys(text))


class ConnectionService(ConnectionStateMonitor):
    def __init__(self, *, wake: Callable[[], None] | None = None) -> None:
        super().__init__()
        self._wake = wake
        self._next_progress_wake = 0.0
        self._log: Logger
        self._raw_cemi_listeners: list[Callable[[bytes, TelegramSource], None]] = []
        self._connected_listeners: list[Callable[[], None]] = []
        self._disconnected_listeners: list[Callable[[], None]] = []
        self._disconnect_requested_listeners: list[Callable[[], None]] = []
        self._sent_cemi_listeners: list[Callable[[bytes], None]] = []
        self._link_state_listeners: list[Callable[[bool], None]] = []
        # When the link of the open connection (or the bus monitor's) was lost, None while it is up.
        self._link_lost_at: float | None = None
        self._busmonitor_listeners: list[Callable[[bytes], None]] = []
        self._busmonitor_state_listeners: list[Callable[[BusmonitorState], None]] = []
        # The connection the bus is reached through, set by the connection plugin.
        self.link_info: LinkInfo | None = None
        # Bus monitor mode, driven by the connection plugin through these callbacks.
        self._busmonitor_start: Callable[[], None] | None = None
        self._busmonitor_stop: Callable[[], None] | None = None
        self._busmonitor_supported: Callable[[], bool] | None = None
        self._busmonitor_local_device: Callable[[], bool] | None = None
        self._busmonitor_operation: Callable[[], str | None] | None = None
        self._busmonitor_state = BusmonitorState.OFF
        self.busmonitor_error: str | None = None
        # Details of the last failed start, for the log and tooltips.
        self.busmonitor_error_detail: str | None = None
        # Link info of the running bus monitor connection.
        self.busmonitor_link: LinkInfo | None = None
        self._xknx: XKNX | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        # One device at a time sends a secured group telegram for the editor.
        self._device_sends = asyncio.Lock()
        # Block Bus Writes (Settings > Connection, or --no-bus-writes): reads only, every frame
        # that would change something on the bus is refused (write_guard.py).
        self.block_bus_writes = False
        # The task behind each future of run_async while it runs (cancel_operation).
        self._operation_tasks: dict[Future[Any], list[asyncio.Task[Any]]] = {}
        # How many operations run_async scheduled (see start_operation).
        self._scheduled_operations = 0
        # Global KNX master data (mask-version default procedures), injected at
        # startup. Required to resolve an UNLOAD scope and default/merged procedures.
        self.master: MasterData | None = None
        # Loads it when the start had none; whether the caller needs it (MasterDataLoader.load).
        self.load_master: Callable[[bool], Future[None]] | None = None
        # Maximum APDU length the connected interface reports, if it does.
        self.interface_max_apdu_length: int | None = None
        # What the couplers told they pass, kept while the connection lasts (issue #2004).
        self.coupler_answers = KeptAnswers()
        # Display name of the connected interface.
        self.interface_name: str | None = None
        # The address the user typed, when it stands in for the name of an interface that does
        # not report one. It can be a private host name.
        self.typed_address: str | None = None
        # The individual address of the interface the connection runs through.
        self.interface_address: str | None = None
        self._reopen: Callable[[], None] | None = None
        # Finds a KNXnet/IP device on the network by its serial number (see find_device_ip).
        self._find_device_ip: Callable[[bytes], Future[str | None]] | None = None
        # Keyring service (KNX Data Secure), injected at startup. Used to look up a device's tool
        # key so a point-to-point download/test is secured when the device was commissioned secure.
        self.keyring: KeyringService | None = None
        # The device's tool keys from the open project; they take precedence over the keyring.
        self.project_keys: Callable[[Device], DeviceKeys | None] | None = None
        # The open project's access key (BCU key) for devices with access protection.
        self.project_access_key: Callable[[], int] | None = None
        # The domain address of a device's KNX RF line (or None): a KNX RF USB interface gets it
        # before the device's download, and a new device gets it with its individual address.
        self.project_rf_domain_address: Callable[[Device], bytes | None] | None = None
        # The project's couplers on the routes to devices: address, media of the primary and
        # the secondary side, and whether they block point-to-point and broadcast messages (see
        # ProjectService.route_couplers). Every bus operation prepares those on its way.
        self.project_route_couplers: Callable[[], Sequence[RouteCoupler]] | None = None
        # The RF mode of the project's KNX RF Multi devices, by individual address (see
        # ProjectService.rf_device_modes), and the domain address a KNX IP device gets with its
        # individual address (see ProjectService.device_ip_domain_address).
        self.project_rf_device_modes: Callable[[], dict[str, str]] | None = None
        self.project_ip_domain_address: (
            Callable[[Device], tuple[bytes | None, bool]] | None
        ) = None
        # Whether the serial number stored for a device is known to be its own (see
        # ProjectService.serial_number_known): its address then goes to it by serial number
        # without looking for a device in programming mode first.
        self.project_serial_number_known: Callable[[Device], bool] | None = None
        # The open project's device at an individual address (or None): a download reads the
        # maximum APDU length only of couplers on the route that the project has.
        self.project_device: Callable[[str], object | None] | None = None
        # The open project's KNX IP Secure tunnels of an interface (by its individual address),
        # its routing backbone ``(key, latency ms)`` and its Data Secure tables for a connection
        # with an individual address (raw, None when unknown), through an RF interface with a
        # domain address (else None): ``(group keys, senders with their last valid Sequence
        # Number, group addresses sent secured)``; they take precedence over the keyring.
        self.project_tunnels: Callable[[str], list[SecureTunnel]] | None = None
        self.project_backbone: Callable[[], tuple[bytes, int] | None] | None = None
        # Whether the project secures the tunnels of the interface at an address, and whether it
        # has KNX IP Secure routing switched on (not only Auto).
        self.project_secures_tunnels: Callable[[str], bool] | None = None
        self.project_secures_routing: Callable[[], bool] | None = None
        self._group_keys: dict[int, bytes] = {}
        # Gets each new version of them, a copy of its own, before the connection uses it.
        self.on_group_keys: Callable[[dict[int, bytes]], None] | None = None
        # The domain address of the RF interface the connection's Data Secure was last built for.
        self._data_secure_rf_domain: int | None = None
        self.project_data_secure: (
            Callable[
                [int | None, int | None],
                tuple[dict[int, bytes], dict[int, int], set[int]] | None,
            ]
            | None
        ) = None
        # The device that sends a group read or write (True) on a secured group address (raw)
        # for the connection (see ProjectService.secure_group_sender).
        self.project_secure_sender: Callable[[int, bool], Device | None] | None = None
        # Download individual addresses by serial number when the device's is known.
        self.use_serial_number = True
        # Current point-to-point bus operation, so the UI can show a
        # "programming/testing in progress" indicator. Set/cleared from worker threads.
        self._busy_lock = threading.Lock()
        self._busy: tuple[str, str] | None = None
        self._resume_queue: Callable[[], None] | None = None
        self._queue_holds = 0
        self._busy_progress: tuple[int, int] | None = None
        # (done, total) octets the running load control wrote of its memory.
        self._busy_memory_progress: tuple[int, int] | None = None
        # When the operation in the slot started, and the ones ended with ``end_operation`` since
        # the last ``take_ended_operations``.
        self._busy_since = datetime.datetime.now()
        self._ended_operations: list[EndedBusOperation] = []
        self._program_notice: tuple[bool, float] | None = None
        # Timestamp of the last connection-requiring call made while disconnected,
        # so the status bar can show a brief "no connection" notice.
        self._not_connected_notice: float | None = None
        # Opens a connection for an operation while none is open (set by the connection plugin),
        # and the operation behind each future connect_for_operation returned, for its cancel.
        self.operation_connector: OperationConnector | None = None
        self._connected_operations: dict[Future[Any], Future[Any] | None] = {}
        # Local device access (set by the connection plugin while it is connected so): only the
        # own device of the KNX USB interface is reached, and the writer of that device's
        # individual address (the interface's own address, written on a new connect).
        self.local_device: LocalDevice | None = None
        # What keeps the connection opened for operations open while a programming LED is on.
        self._led_connection: OperationConnector | None = None
        self._local_address_writer: Callable[[str], Future[None]] | None = None
        # Why the last operation was refused before it started, and when (take_refusal).
        self._refusal: _Refusal | None = None
        # Shows the user a message (callable from any thread); None without a UI.
        self.tell: Callable[[str], None] | None = None

    @property
    def busy_operation(self) -> tuple[str, str] | None:
        """``(kind, address)`` of the running bus op (``kind`` is ``program``/``test``), or ``None``."""
        with self._busy_lock:
            return self._busy

    def busy_for_queue(self, resume: Callable[[], None]) -> bool:
        """If the slot is taken, wake the programming queue once on release.

        Check and register under the same lock so a worker cannot release the
        slot in between. Repeated checks while waiting share one wake-up.
        """
        with self._busy_lock:
            if self._busy is None and not self._queue_holds:
                return False
            self._resume_queue = resume
            return True

    @contextmanager
    def queue_held(self) -> Generator[None]:
        """Keep the programming queue from starting its next operation on a connection that is
        about to close. It goes on afterwards."""
        with self._busy_lock:
            self._queue_holds += 1
        try:
            yield
        finally:
            resume: Callable[[], None] | None = None
            with self._busy_lock:
                self._queue_holds -= 1
                if not self._queue_holds and self._busy is None:
                    resume, self._resume_queue = self._resume_queue, None
            if resume is not None:
                resume()

    def busy_progress_detail_for(self, address: str) -> DownloadProgress | None:
        """Load controls and optional octets of the current control, each (done, total).
        Check the target and read both counters under one lock across bus hand-offs.
        An address cannot distinguish successive operations on the same device."""
        with self._busy_lock:
            if (
                self._busy is None
                or self._busy[1] != address
                or self._busy_progress is None
            ):
                return None
            return self._busy_progress, self._busy_memory_progress

    def busy_progress_for(self, address: str) -> tuple[int, int] | None:
        """Load controls (done, total) for a client reporting just steps."""
        detail = self.busy_progress_detail_for(address)
        return detail[0] if detail is not None else None

    @functools.cached_property
    def siemens_dali2_identification(self) -> IdentificationControl:
        """Share the controller between the device editor and MCP on the UI thread."""
        from xknxeditor.app.programming_siemens_dali2 import IdentificationControl

        return IdentificationControl()

    @functools.cached_property
    def identifying(self) -> Identifying:
        """What the editor's DALI operations left blinking, to stop it when the project or the
        connection closes."""
        return Identifying()

    @functools.cached_property
    def programming_led(self) -> ProgrammingLed:
        """The programming LED the editor switched on, to switch it off again."""
        led = ProgrammingLed()
        led.on_change = self._release_led_connection
        return led

    def run_dali_while_closing(
        self,
        kind: RunnerKind,
        device: Device,
        op: Callable[[Any], Coroutine[Any, Any, Any]],
        *,
        channel: int = 0,
    ) -> Future[Any] | None:
        """Run ``op`` at a DALI gateway on the open connection before that or the project closes;
        the caller may wait for it on the main thread. So it never opens a connection for the operation, nor waits for one
        opened for others, which both need that thread."""
        options: dict[str, Any] = {"op": op, "writes": True}
        match kind:
            case "dali":
                method: Callable[..., Any] = ConnectionService.run_dali
                options["channel"] = channel
            case "gira_dali":
                method = ConnectionService.run_gira_dali
            case "siemens_dali":
                method = ConnectionService.run_siemens_dali
        return self.start_operation(inspect.unwrap(method), (device,), options)

    def _set_busy(self, kind: str, address: str) -> None:
        with self._busy_lock:
            self._busy = (kind, address)
            self._busy_progress = None
            self._busy_memory_progress = None

    def begin_operation(self, kind: str, address: str) -> bool:
        """Acquire the exclusive point-to-point operation slot.

        Only one bus operation (program / test / recover) may use the single
        KNXnet/IP tunnel connection at a time. Returns ``False`` if one is already
        running (the caller must not start), otherwise marks the bus busy and
        returns ``True``. Release with :meth:`end_operation`."""
        with self._busy_lock:
            if self._busy is not None:
                return False
            self._busy = (kind, address)
            self._busy_progress = None
            self._busy_memory_progress = None
            self._busy_since = datetime.datetime.now()
        if kind not in _READING_OPERATIONS:
            self._forget_coupler(address)
        return True

    def _forget_coupler(self, address: str) -> None:
        """The device at ``address`` gets downloaded, restarted or replaced: when it is a coupler,
        it may pass other frames afterwards."""
        with contextlib.suppress(CouldNotParseAddress):
            self.coupler_answers.forget(IndividualAddress(address))

    def end_operation(
        self, outcome: str = "finished", message: str | None = None
    ) -> None:
        """Release the operation slot acquired by :meth:`begin_operation`; the operation is kept
        with its ``outcome`` ("finished", "canceled" or "failed") and ``message`` for
        :meth:`take_ended_operations`."""
        with self._busy_lock:
            if self._busy is not None:
                self._ended_operations.append(
                    EndedBusOperation(
                        *self._busy,
                        started_at=self._busy_since,
                        ended_at=datetime.datetime.now(),
                        outcome=outcome,
                        message=message,
                    )
                )
        self._clear_busy()

    def take_ended_operations(self) -> list[EndedBusOperation]:
        """The operations ended with :meth:`end_operation` since the last call, oldest first."""
        with self._busy_lock:
            ended, self._ended_operations = self._ended_operations, []
        return ended

    def start_operation(
        self,
        method: Callable[..., Any],
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
    ) -> Any:
        """Call the online operation ``method``. When it raises before it scheduled anything,
        the operation slot it took is released as failed, so no operation is left running
        and the following ones are not kept waiting."""
        with self._busy_lock:
            was_free = self._busy is None
        scheduled = self._scheduled_operations
        try:
            return method(self, *args, **kwargs)
        except Exception as exc:
            if was_free and self._scheduled_operations == scheduled:
                self.end_operation("failed", str(exc) or type(exc).__name__)
            raise

    def _clear_busy(self) -> None:
        with self._busy_lock:
            self._busy = None
            self._busy_progress = None
            self._busy_memory_progress = None
            resume, self._resume_queue = self._resume_queue, None
        if resume is not None:
            resume()

    def wake_for_progress(self) -> None:
        """Wake a sleeping web view even without a browser, so MCP sees progress.
        At most ten extra frames a second during bursts of memory writes."""
        if (
            self._wake is not None
            and (now := time.monotonic()) >= self._next_progress_wake
        ):
            self._next_progress_wake = now + 0.1
            self._wake()

    def _on_program_progress(self, done: int, total: int) -> None:
        with self._busy_lock:
            self._busy_progress = (done, total)
            self._busy_memory_progress = None
        self.wake_for_progress()

    def _on_memory_progress(self, done: int, total: int) -> None:
        with self._busy_lock:
            self._busy_memory_progress = (done, total)
        self.wake_for_progress()

    def set_logger(self, log: Logger) -> None:
        self._log = log

    def writes_blocked(self) -> bool:
        """Whether Block Bus Writes is on: the interfaces refuse every write while it is."""
        return self.block_bus_writes

    def writes_refused(self, op: str) -> bool:
        """Guard for an operation that writes to the bus: logs and returns ``True`` (the caller
        must abort) while Block Bus Writes is on, before anything is sent."""
        if not self.block_bus_writes:
            return False
        self.refuse(
            op,
            S.REFUSED_WRITES_BLOCKED,
            event=f"{op} refused: Block Bus Writes is on (Settings > Connection), nothing is "
            "written to the bus",
        )
        return True

    def read_only_refused(self, device: Device | None) -> bool:
        """Guard for a DALI operation that writes: refuses it (logged, see ``take_refusal``) on a
        gateway the editor only reads so far, before a connection is opened for it."""
        from xknxeditor.dali.profiles import is_read_only

        app = getattr(device, "app", None)
        if not is_read_only(app.id if app is not None else None):
            return False
        self.refuse(
            "dali_commissioning",
            S.REFUSED_READ_ONLY,
            event="The editor only reads this DALI gateway so far, nothing is written to it",
        )
        return True

    def no_connection_reason(self) -> str | None:
        """Why nothing reaches the bus while no connection is open, when that is not just a
        missing connection: the bus monitor holds the interface."""
        return S.STATUS_BUSMONITOR_BLOCKED if self.busmonitor_active else None

    def not_connected(self, op: str) -> bool:
        """Guard for every connection-requiring call: log + a status-bar notice if no KNX link.
        The notice is the message the user gets, in their language.

        Returns ``True`` when there is no connection (the caller must abort)."""
        if self._xknx is not None:
            return False
        if self.busmonitor_active:
            self._log.error(
                f"{op} failed: the bus monitor is running, nothing can be sent until it is "
                "stopped",
                shown=SHOWN_IN_STATUS_BAR,
            )
        else:
            self._log.error(
                f"{op} failed: no KNX connection", shown=SHOWN_IN_STATUS_BAR
            )
        self._keep_refusal(
            self.no_connection_reason() or S.REFUSED_NOT_CONNECTED, common=True
        )
        with self._busy_lock:
            self._not_connected_notice = time.monotonic()
        return True

    def set_local_address_writer(self, write: Callable[[str], Future[None]]) -> None:
        """How the individual address of the USB interface's own device is written while the
        connection reaches only it (local device access): the future ends once it is written."""
        self._local_address_writer = write

    def local_device_refusal(
        self, *addresses: str, reaches: LocalReach | None = None
    ) -> str | None:
        """While the connection reaches only the own device of the KNX USB interface (local
        device access): why an operation on the devices at ``addresses``, or one that sends
        what ``reaches`` names, can't run. None when it can, and always for a connection to the
        bus."""
        local = self.local_device
        if local is None or self._xknx is None:
            return None
        own = local.address or S.LOCAL_DEVICE_ADDRESS_UNKNOWN
        if reaches == "group":
            return S.LOCAL_DEVICE_NO_GROUP_TELEGRAMS.format(local=own)
        if reaches == "broadcast":
            return S.LOCAL_DEVICE_NO_BROADCASTS.format(local=own)
        if reaches == "bus_monitor":
            return S.LOCAL_DEVICE_NO_BUS_MONITOR.format(local=own)
        if local.address is None:
            return None
        for address in addresses:
            if _address_text(address) != local.address:
                return S.LOCAL_DEVICE_OTHER_DEVICE.format(
                    local=own, address=_address_text(address)
                )
        return None

    def local_device_range_refusal(self, start: str, end: str) -> str | None:
        """While the connection reaches only the USB interface's own device: why the devices
        from ``start`` to ``end`` can't be scanned (any range but that device's address)."""
        local = self.local_device
        if local is None or self._xknx is None:
            return None
        first, last = _address_text(start), _address_text(end)
        if first == last and local.address in (None, first):
            return None
        own = local.address or S.LOCAL_DEVICE_ADDRESS_UNKNOWN
        return S.LOCAL_DEVICE_SCAN_RANGE.format(local=own)

    def local_device_refused(
        self, op: str, *addresses: str, reaches: LocalReach | None = None
    ) -> bool:
        """Guard for an operation while the connection reaches only the USB interface's own
        device: refuses it (logged, see ``take_refusal``) before anything is sent when it would
        reach another device, a group or every device; returns whether it did."""
        reason = self.local_device_refusal(*addresses, reaches=reaches)
        if reason is None:
            return False
        self.refuse(op, reason)
        return True

    def tell_user(self, text: str) -> bool:
        """Show the user ``text``, from any thread; False without a UI to show it in."""
        if self.tell is None:
            return False
        self.tell(_public(text))
        return True

    def log_and_tell(
        self, log: Callable[..., None], event: str, text: str, **fields: Any
    ) -> None:
        """Log ``event`` and tell the user ``text`` instead of the technical entry, which has a
        toast of its own without a UI to show the text in."""
        if self.tell is not None:
            fields["told"] = _public(text)
        log(event, **fields)
        self.tell_user(text)

    def refuse(self, op: str, reason: str, *, event: str | None = None) -> None:
        """Tell the user why ``op`` does not start, unless its caller does (``refusals_shown``),
        and keep it for ``take_refusal``. The log gets ``event`` (default: ``reason``)."""
        self._refused(self._log.error, event or reason, reason, operation=op)

    def _refused(
        self,
        log: Callable[..., None],
        event: str,
        reason: str,
        *,
        common: bool = False,
        **fields: Any,
    ) -> None:
        if _refusals_shown.get():
            log(event, **fields, shown=SHOWN_BY_CALLER)
        else:
            self.log_and_tell(log, event, reason, **fields)
        self._keep_refusal(reason, common=common)

    def _keep_refusal(self, reason: str, *, common: bool) -> None:
        with self._busy_lock:
            self._refusal = _Refusal(reason, time.monotonic(), common)

    def _refuse_busy(self, **fields: Any) -> None:
        self._refused(
            self._log.warning,
            "A bus operation is already running",
            S.REFUSED_BUSY,
            common=True,
            **fields,
        )

    def _refuse_no_address(
        self, device: Device, event: str = "Device has no individual address"
    ) -> None:
        self._refused(
            self._log.warning,
            event,
            S.REFUSED_NO_ADDRESS.format(device=device.name),
            device=device.name,
        )

    def take_refusal(
        self, max_age: float = 10.0, *, common: bool = False
    ) -> str | None:
        """Why the last operation was refused before it started (``refuse``), once, when that
        was within ``max_age`` seconds; None otherwise. A missing connection and a busy bus are
        only given with ``common``: else they are left for the caller to find out."""
        with self._busy_lock:
            refusal = self._refusal
            if refusal is None or (refusal.common and not common):
                return None
            self._refusal = None
        if time.monotonic() - refusal.at > max_age:
            return None
        return refusal.text

    def can_reach_bus(self) -> bool:
        """Whether an online operation can run: a connection is open, or one can be opened for
        it (see ``OperationConnector``) while the bus monitor does not hold the interface."""
        if self.xknx is not None:
            return True
        return self.operation_connector is not None and not self.busmonitor_active

    def waiting_for_connection(self, future: Future[Any] | None) -> bool:
        """Whether the operation behind ``future`` (from ``connect_for_operation``) still waits
        for its connection to open."""
        return (
            future is not None
            and future in self._connected_operations
            and self._connected_operations[future] is None
        )

    def connect_for_operation(
        self, op: str, start: Callable[[], Future[Any] | None]
    ) -> Future[Any] | None:
        """Run ``start`` (an online operation) once a connection for it is open, see
        ``OperationConnector``; the connection closes after the last operation using it. The
        future returned ends as the operation's; it is canceled when the user canceled the
        selection of a connection. Without a connector the operation is refused (None)."""
        connector = self.operation_connector
        if connector is None:
            self.not_connected(op)
            return None
        result: Future[Any] = Future()
        shown = _refusals_shown.get()
        self._connected_operations[result] = None
        # Whether it holds the connection (``open`` without its ``release``); main thread only.
        holds = False

        def release() -> None:
            nonlocal holds
            if holds:
                holds = False
                connector.release()

        def forget(done: Future[Any]) -> None:
            operation = self._connected_operations.pop(done, None)
            if operation is None and done.cancelled():
                # Canceled while it waited: nobody is asked for its connection any more.
                connector.submit(release)

        result.add_done_callback(forget)

        def begin() -> None:
            # On the main thread, where the connection is opened.
            nonlocal holds
            if result.done():  # canceled before its turn
                return
            holds = True
            opening = connector.open()
            opening.add_done_callback(lambda _f: connector.submit(lambda: run(opening)))

        def run(opening: Future[None]) -> None:
            if result.done():  # canceled while it connected
                release()
                return
            if opening.cancelled():
                release()
                result.cancel()
                return
            error = opening.exception()
            if error is not None:
                release()
                self.not_connected(op)
                result.set_exception(error)
                return
            try:
                with refusals_shown(shown):
                    operation = start()
            except BaseException as exc:
                release()
                result.set_exception(exc)
                return
            if operation is None:
                release()
                reason = self.take_refusal(common=True)
                result.set_exception(
                    OperationNotStarted(reason or f"{op} could not start")
                )
                return
            self._connected_operations[result] = operation

            def ended(done: Future[Any]) -> None:
                # The operation's outcome first: a queue that starts the next operation then
                # finds the connection still open.
                if result.done():
                    pass
                elif done.cancelled():
                    result.cancel()
                elif (failure := done.exception()) is not None:
                    result.set_exception(failure)
                else:
                    result.set_result(done.result())
                connector.submit(release)

            operation.add_done_callback(ended)

        connector.submit(begin)
        return result

    def not_connected_notice(self, max_age: float = 6.0) -> bool:
        """Whether a recent call was refused for lack of a connection (for the status bar)."""
        with self._busy_lock:
            stamp = self._not_connected_notice
        return (
            stamp is not None
            and self._xknx is None
            and time.monotonic() - stamp <= max_age
        )

    def add_raw_cemi_listener(
        self, callback: Callable[[bytes, TelegramSource], None]
    ) -> None:
        self._raw_cemi_listeners.append(callback)

    def add_connected_listener(self, callback: Callable[[], None]) -> None:
        self._connected_listeners.append(callback)

    def add_disconnect_requested_listener(self, callback: Callable[[], None]) -> None:
        """Called before a confirmed disconnect, excluding automatic closes after operations."""
        self._disconnect_requested_listeners.append(callback)

    def dispatch_disconnect_requested(self) -> None:
        for callback in self._disconnect_requested_listeners:
            callback()

    def add_disconnected_listener(self, callback: Callable[[], None]) -> None:
        """Called when the connection is closed on purpose (not when it is lost)."""
        self._disconnected_listeners.append(callback)

    def add_sent_cemi_listener(self, callback: Callable[[bytes], None]) -> None:
        """Called with every cEMI frame sent through the connection (L_Data.req)."""
        self._sent_cemi_listeners.append(callback)

    def add_link_state_listener(self, callback: Callable[[bool], None]) -> None:
        """Called when an open connection is lost (``False``) or re-established (``True``)."""
        self._link_state_listeners.append(callback)

    def add_busmonitor_listener(self, callback: Callable[[bytes], None]) -> None:
        """Called with every cEMI frame (L_Busmon.ind) of the bus monitor connection."""
        self._busmonitor_listeners.append(callback)

    def add_busmonitor_state_listener(
        self, callback: Callable[[BusmonitorState], None]
    ) -> None:
        self._busmonitor_state_listeners.append(callback)

    def dispatch_disconnected(self) -> None:
        for cb in self._disconnected_listeners:
            cb()

    def dispatch_sent_cemi(self, raw_cemi: bytes) -> None:
        for cb in self._sent_cemi_listeners:
            cb(raw_cemi)

    def dispatch_link_state(self, established: bool) -> None:
        if established:
            self._link_lost_at = None
        else:
            # Whatever interrupted it, a coupler may be another one afterwards.
            self.coupler_answers.forget_all()
        if not established and self._link_lost_at is None:
            # Reported again with every failed attempt to reconnect: the first one counts.
            self._link_lost_at = time.monotonic()
        for cb in self._link_state_listeners:
            cb(established)

    @property
    def interrupted_for(self) -> float | None:
        """For how many seconds the open connection (or the bus monitor's) has been lost, None
        while it is not. ``state`` stays CONNECTED meanwhile: the connection is still open and
        comes back by itself, but nothing reaches the bus. Routing has no link that could be
        lost."""
        lost_at = self._link_lost_at
        if lost_at is None or not (
            self.state is ConnectionState.CONNECTED
            or self._busmonitor_state is BusmonitorState.RUNNING
        ):
            return None
        return time.monotonic() - lost_at

    @property
    def interrupted(self) -> bool:
        """Whether the open connection (or the bus monitor's) is lost at the moment."""
        return self.interrupted_for is not None

    def dispatch_busmonitor_cemi(self, raw_cemi: bytes) -> None:
        for cb in self._busmonitor_listeners:
            cb(raw_cemi)

    def set_reopen_controller(self, reopen: Callable[[], None]) -> None:
        """How the connection is opened anew when its interface requires another one."""
        self._reopen = reopen

    def set_device_ip_finder(self, find: Callable[[bytes], Future[str | None]]) -> None:
        """How a KNXnet/IP device is found on the network by its serial number."""
        self._find_device_ip = find

    def find_device_ip(self, serial: bytes) -> Future[str | None] | None:
        """Search the network for the KNXnet/IP device with ``serial`` (also without a bus
        connection): a future of its IP address, None when it does not answer. None when
        there is no way to search."""
        if self._find_device_ip is None:
            return None
        return self._find_device_ip(serial)

    # --- bus monitor mode -----------------------------------------------------

    def set_busmonitor_controller(
        self,
        start: Callable[[], None],
        stop: Callable[[], None],
        supported: Callable[[], bool],
        local_device: Callable[[], bool] | None = None,
        operation: Callable[[], str | None] | None = None,
    ) -> None:
        """``local_device``: whether the configured connection is a USB interface's local
        device access, which the bus monitor can't use either; ``operation``: the bus operation
        its start would cut off."""
        self._busmonitor_start = start
        self._busmonitor_stop = stop
        self._busmonitor_supported = supported
        self._busmonitor_local_device = local_device
        self._busmonitor_operation = operation

    def busmonitor_unsupported_error(self) -> str:
        """Why the configured connection can't run a bus monitor, as ``busmonitor_error`` names
        it: "local_device" (a USB interface's local device access) or "routing"."""
        local = self._busmonitor_local_device
        return "local_device" if local is not None and local() else "routing"

    @property
    def busmonitor_state(self) -> BusmonitorState:
        return self._busmonitor_state

    @property
    def busmonitor_active(self) -> bool:
        """Whether the bus monitor connection is running, being set up or being closed."""
        return self._busmonitor_state is not BusmonitorState.OFF

    def busmonitor_supported(self) -> bool:
        """Whether the configured connection type can run a bus monitor (tunnelling)."""
        return self._busmonitor_supported is not None and self._busmonitor_supported()

    def busmonitor_operation(self) -> str | None:
        """The bus operation the bus monitor has to wait for: starting it closes the connection
        the operation runs on. None when it can start."""
        operation = self._busmonitor_operation
        return operation() if operation is not None else None

    def set_busmonitor_state(
        self, state: BusmonitorState, error: str | None = None
    ) -> None:
        """Set by the connection plugin; ``error`` is the reason a start failed."""
        if state is BusmonitorState.STARTING:
            self._link_lost_at = None
        self._busmonitor_state = state
        if error is not None or state is BusmonitorState.STARTING:
            self.busmonitor_error = error
        for cb in self._busmonitor_state_listeners:
            cb(state)

    def start_busmonitor(self) -> None:
        """Close the normal connection and connect in bus monitor mode."""
        if self._busmonitor_start is not None and not self.busmonitor_active:
            self._busmonitor_start()

    def stop_busmonitor(self) -> None:
        """Close the bus monitor connection and restore the normal connection."""
        if self._busmonitor_stop is not None and self.busmonitor_active:
            self._busmonitor_stop()

    def dispatch_raw_cemi(self, raw_cemi: bytes) -> None:
        from xknxeditor.app.net import TelegramSource

        self._dispatch_cemi(raw_cemi, TelegramSource.CONNECTION)

    def _dispatch_cemi(self, raw_cemi: bytes, source: TelegramSource) -> None:
        for cb in self._raw_cemi_listeners:
            cb(raw_cemi, source)

    def dispatch_connected(self) -> None:
        for cb in self._connected_listeners:
            cb()

    def set_connection(
        self,
        xknx: XKNX | None,
        loop: asyncio.AbstractEventLoop | None,
    ) -> None:
        previous = self._xknx
        if previous is not None and previous is not xknx:
            from xknxeditor.download.communication_path import release_installation

            release_installation(previous)
        self._xknx = xknx
        self._loop = loop
        self._device_sends = asyncio.Lock()
        self._link_lost_at = None
        self.coupler_answers.forget_all()
        if xknx is None:
            self.local_device = None
            self.interface_max_apdu_length = None
            self.interface_name = None
            self.typed_address = None
            self.interface_address = None
            self.link_info = None

    @property
    def xknx(self) -> XKNX | None:
        return self._xknx

    @property
    def _connected_xknx(self) -> XKNX:
        """The connection, for the calls made after ``not_connected`` returned ``False``."""
        return cast("XKNX", self._xknx)

    def connected_to_tunnel(
        self, host: str, port: int, transport: ConnectionType | None
    ) -> bool:
        """Compare with the open tunnel, even if the settings for the next one changed."""
        link = self.link_info
        return (
            link is not None
            and link.connector == "IpTunneling"
            and (link.host, link.port) == (host, port)
            and (
                transport is None
                or (transport == ConnectionType.TUNNELING and link.protocol == "Udp")
                or (
                    transport == ConnectionType.TUNNELING_TCP and link.protocol == "Tcp"
                )
            )
        )

    def connection_label(self, *, with_address: bool) -> str | None:
        """The connected interface's name, optionally prefixed with our individual address."""
        xknx = self._xknx
        if xknx is None:
            return None
        name = self.interface_name or ""
        if not with_address:
            return name or None
        return f"{xknx.current_address} {name}".strip()

    def send_cemi(self, raw_cemi: bytes) -> Future[Any] | None:
        if self.not_connected("send_cemi"):
            return None
        self._log.debug("send_cemi", hex=raw_cemi.hex(" "))
        try:
            cemi = CEMIFrame.from_knx(raw_cemi)
        except Exception as e:
            # Unparseable frame cannot be re-serialized by xknx; drop rather than crash.
            self.log_and_tell(
                self._log.error,
                "send_cemi: could not parse CEMI, not delivered",
                S.SEND_DAMAGED,
                error=str(e),
                hex=raw_cemi.hex(" "),
            )
            return None
        if isinstance(cemi.data, CEMILData) and (
            self.local_device_refused("send_cemi", reaches="group")
            if isinstance(cemi.data.dst_addr, GroupAddress)
            else self.local_device_refused("send_cemi", str(cemi.data.dst_addr))
        ):
            return None
        reencoded = cemi.to_knx()
        if reencoded != raw_cemi:
            self._log.error(
                "send_cemi: cemi round-trip mismatch, delivering reencoded form",
                original=raw_cemi.hex(" "),
                reencoded=reencoded.hex(" "),
                shown=LOG_ONLY,  # it is sent all the same
            )
        future = self.run_async(self._connected_xknx.knxip_interface.send_cemi(cemi))
        if future is not None:
            future.add_done_callback(self._log_send_cemi_result)
        return future

    def send_group_telegram(
        self, address: str, payload: GroupValueRead | GroupValueWrite
    ) -> Future[Any] | None:
        """Send a group read or write to ``address`` (e.g. ``1/2/3``). One on a secured group
        address goes through a device commissioned securely that sends on it (see
        :meth:`_send_through_device`); with only a keyring's keys the connection secures it."""
        if self._sent_secured(address):
            return self._send_through_device(address, payload)
        telegram = Telegram(destination_address=GroupAddress(address), payload=payload)
        if self.is_secured(GroupAddress(address)):
            return self._secure_and_send(telegram)
        frame = CEMIFrame(
            code=CEMIMessageCode.L_DATA_REQ,
            data=CEMILData.init_from_telegram(telegram),
        )
        return self.send_cemi(frame.to_knx())

    def _secure_and_send(self, telegram: Telegram) -> Future[Any] | None:
        """Send a group telegram the connection secures itself: through its CEMI handler, which
        secures it with the connection's individual address as the source (the message
        authentication code covers it) and applies Block Bus Writes to what is in it."""
        if self.local_device_refused("send secured", reaches="group"):
            return None
        future = self.run_async(
            self._connected_xknx.cemi_handler.send_telegram(telegram)
        )
        if future is not None:
            future.add_done_callback(self._log_send_cemi_result)
        return future

    def _group_security(self) -> ConnectionDataSecure | None:
        """The open connection's Data Secure for group telegrams (see :meth:`data_secure`), also
        while secured sessions with devices have installed theirs over it."""
        from xknxeditor.app.plugins.connection.group_security import (
            ConnectionDataSecure,
        )
        from xknxeditor.download.data_secure import connection_securer

        if self._xknx is None:
            return None
        security = connection_securer(self._xknx.cemi_handler)
        return security if isinstance(security, ConnectionDataSecure) else None

    def is_secured(self, address: GroupAddress) -> bool:
        """Whether group telegrams to ``address`` are sent secured, by a device or by the open
        connection: nothing may go there in the clear."""
        security = self._group_security()
        return security is not None and address in security.sent_secured

    def _sent_secured(self, address: str) -> bool:
        """Whether a device sends the open connection's group telegrams to the group address
        secured (see :meth:`data_secure`)."""
        security = self._group_security()
        return (
            security is not None
            and security.via_device
            and GroupAddress(address) in security.sent_secured
        )

    def _secured_operation_runs(self) -> bool:
        """Whether a bus operation has a secured session with a device open. A second one with
        the same device, to have it send a group telegram, would break it."""
        return (
            self.busy_operation is not None
            and self._xknx is not None
            and self._xknx.cemi_handler.data_secure is not self._group_security()
        )

    def _device_send_refused(self) -> bool:
        """Whether a device is not asked to send now (see :meth:`_secured_operation_runs`). While
        one sends already the session may be its own: the next telegram waits and checks then."""
        return not self._device_sends.locked() and self._secured_operation_runs()

    def secure_sender_refusal(self, address: str, *, write: bool) -> str:
        """Why a group write (``write``) or read to ``address`` is not sent, "" when it is: the
        connection sends it secured, but no device can send it, or not now (see
        :meth:`_send_through_device`)."""
        if not self._sent_secured(address):
            return ""
        if self._device_send_refused():
            return SECURED_OPERATION_RUNS
        device = self._secure_sender(address, write)
        if device is not None and device.individual_address:
            return ""
        return NO_SECURE_SENDER_FOR_WRITE if write else NO_SECURE_SENDER_FOR_READ

    def _secure_sender(self, address: str, write: bool) -> Device | None:
        if self.project_secure_sender is None:
            return None
        return self.project_secure_sender(GroupAddress(address).raw, write)

    def _send_through_device(
        self, address: str, payload: GroupValueRead | GroupValueWrite
    ) -> Future[Any] | None:
        """Have the device that suits best (``project_secure_sender``) send a group read or
        write secured, with Group Object Diagnostics: it holds the key and a Sequence Number
        its receivers know. Nothing is sent when no device suits, while a secured operation runs,
        or to a protected group address. That is checked here, as the frame that asks the device
        names only the device. One telegram is sent after the other, each in a session of its
        own."""
        from xknx.telegram import IndividualAddress

        from xknxeditor.app.plugins.connection.write_guard import protected_reason
        from xknxeditor.download.group_object_diagnostics import (
            read_command,
            send_command,
            write_command,
        )

        if reason := protected_reason(address):
            self._refused(
                self._log.error,
                "Secured group telegram not sent",
                S.SEND_PROTECTED,
                address=address,
                error=reason,
            )
            return None
        if self._device_send_refused():
            self._refused(
                self._log.error, SECURED_OPERATION_RUNS, S.REFUSED_BUSY, address=address
            )
            return None
        write = isinstance(payload, GroupValueWrite)
        raw = GroupAddress(address).raw
        device = self._secure_sender(address, write)
        if device is None or not device.individual_address:
            text = S.NO_SECURE_SENDER_WRITE if write else S.NO_SECURE_SENDER_READ
            self._refused(
                self._log.error,
                NO_SECURE_SENDER_FOR_WRITE if write else NO_SECURE_SENDER_FOR_READ,
                text.format(address=address),
                address=address,
            )
            return None
        command = (
            write_command(raw, payload.value)
            if isinstance(payload, GroupValueWrite)
            else read_command(raw)
        )
        xknx, sender = (
            self._connected_xknx,
            IndividualAddress(device.individual_address),
        )
        security = self._security_for(device)

        async def send() -> None:
            async with self._device_sends:
                # One may have started while this telegram waited for the one before.
                if self._secured_operation_runs():
                    raise CommunicationError(S.REFUSED_BUSY)
                await send_command(xknx, sender, security, command)

        future = self.run_async(send())
        if future is not None:
            future.add_done_callback(
                functools.partial(
                    self._log_device_send_result,
                    address=address,
                    sender=device.individual_address,
                )
            )
        return future

    def _log_device_send_result(
        self, future: Future[Any], *, address: str, sender: str
    ) -> None:
        if future.cancelled():
            return
        exc = future.exception()
        if exc is not None:
            self.log_and_tell(
                self._log.error,
                "Secured group telegram not sent",
                S.SECURE_SEND_FAILED.format(
                    sender=sender,
                    address=address,
                    error=str(exc) or type(exc).__name__,
                ),
                address=address,
                sender=sender,
                error=str(exc),
            )
        else:
            self._log.debug(
                "Secured group telegram sent", address=address, sender=sender
            )

    def _log_send_cemi_result(self, future: Future[Any]) -> None:
        if future.cancelled():
            return
        exc = future.exception()
        if exc is not None:
            self.log_and_tell(
                self._log.error,
                "send_cemi failed",
                send_failure_text(exc),
                error=str(exc),
            )
        else:
            self._log.debug("send_cemi ok")

    def send_group_value(
        self, address: str, payload: GroupValueRead | GroupValueWrite
    ) -> Future[Any] | None:
        """Read or write the value of the group address ``address`` (its Read and Write commands):
        a group telegram, through a connection opened for it while none is open."""
        return self._send_group_value(address, payload)

    @_connects("send_group_value")
    def _send_group_value(
        self, address: str, payload: GroupValueRead | GroupValueWrite
    ) -> Future[Any] | None:
        return self.send_group_telegram(address, payload)

    @_connects("read_programming_mode_devices")
    def read_programming_mode_devices(self, timeout: float = 3.0) -> Future[Any] | None:
        if self.not_connected(
            "read_programming_mode_devices"
        ) or self.local_device_refused(
            "read_programming_mode_devices", reaches="broadcast"
        ):
            return None
        return self.run_async(
            nm_individual_address_read(self._connected_xknx, timeout=timeout)
        )

    @_connects("scan_programming_mode")
    def scan_programming_mode(self, timeout: float = 3.0) -> Future[Any] | None:
        """Find devices in programming mode and read each one's dossier off the bus.

        Holds the exclusive bus slot for the whole scan (broadcast + per-device point-to-point
        reads) and releases it in the done-callback. The result is a list of
        :class:`~xknxeditor.app.programming.ScannedDevice`; the caller attaches its own callback to
        consume it."""
        if self.not_connected("scan_programming_mode") or self.local_device_refused(
            "scan_programming_mode", reaches="broadcast"
        ):
            return None
        from xknxeditor.app.programming import scan_programming_mode_devices

        if not self.begin_operation("scan_progmode", "broadcast"):
            self._refuse_busy()
            return None
        self._log.info("Scanning for devices in programming mode")
        future = self.run_async(
            scan_programming_mode_devices(self._connected_xknx, timeout=timeout)
        )
        if future is not None:
            future.add_done_callback(self._log_progmode_scan_result)
        else:
            self._clear_busy()
        return future

    def _log_progmode_scan_result(self, future: Future[Any]) -> None:
        if future.cancelled():
            self.end_operation("canceled")
            return
        exc = future.exception()
        if exc is not None:
            self.end_operation("failed", str(exc))
            self._log.error(
                "Programming-mode scan failed", error=str(exc), shown=SHOWN_IN_WINDOW
            )
            return
        self.end_operation()
        results = future.result()
        self._log.info(
            "Devices in programming mode",
            count=len(results),
            addresses=[r.address for r in results],
        )

    @_connects("assign_individual_address_by_serial")
    def assign_individual_address_by_serial(
        self, serial: bytes, address: str
    ) -> Future[Any] | None:
        if self.writes_refused(
            "assign_individual_address_by_serial"
        ) or self.not_connected("assign_individual_address_by_serial"):
            return None
        if self.local_device_refused(
            "assign_individual_address_by_serial", reaches="broadcast"
        ):
            return None
        self._log.debug(
            "Assigning individual address by serial",
            address=address,
            serial=serial.hex(),
        )
        return self._run_with_led_off(
            nm_individual_address_serial_number_write(
                self._connected_xknx, serial, address
            )
        )

    @_connects("assign_individual_address")
    def assign_individual_address(
        self,
        address: str,
        *,
        security: DeviceSecurity | None = None,
        project_serial_number: bytes | None = None,
    ) -> Future[Any] | None:
        """Write ``address`` to the device in programming mode. With ``security`` it has to be the
        one with ``project_serial_number``: another one is refused."""
        if self.writes_refused("assign_individual_address") or self.not_connected(
            "assign_individual_address"
        ):
            return None
        if self.local_device is not None:
            # No broadcast reaches it: the interface's own device gets it as its address.
            return self._write_local_device_address(address, address)
        self._log.debug("Assigning individual address", address=address)
        self._forget_coupler(address)
        # Write the address to the device in programming mode without restarting it. xknx's
        # nm_individual_address_write restarts the device here, which leaves it briefly unreachable
        # and races a following download; program_individual_address writes directly and leaves the
        # device running and in programming mode.
        from xknxeditor.download.commissioning import program_individual_address

        return self._run_with_led_off(
            program_individual_address(
                self._connected_xknx,
                address,
                security=security,
                project_serial_number=project_serial_number,
            )
        )

    def individual_address_occupied(self, address: str) -> Future[Any] | None:
        """Whether a device on the bus is at ``address`` (NM_IndividualAddress_Check: a
        connection and a device descriptor read), also one that only acknowledges, over the open
        connection; the future's result is a bool. ``None`` when no connection is open."""
        if self.not_connected(
            "individual_address_occupied"
        ) or self.local_device_refused("individual_address_occupied", address):
            return None
        from xknxeditor.download.commissioning import address_in_use

        xknx = self._connected_xknx

        async def occupied() -> bool:
            return await address_in_use(xknx, IndividualAddress(address)) is not None

        self._log.debug("Checking individual address", address=address)
        return self.run_async(occupied())

    def assign_individual_address_for_device(
        self, device: Device, project_serial_number: bytes | None = None
    ) -> Future[Any] | None:
        if not device.individual_address:
            self._refuse_no_address(device, "Device has no individual address assigned")
            return None
        security = None
        if project_serial_number is not None:
            security = self._security_for(device)
            if (
                security is None
                and self._rf_domain_address(device) is None
                and self._ip_domain_address(device)[0] is None
            ):
                security = self._factory_security(device)
        return self.assign_individual_address(
            device.individual_address,
            security=security,
            project_serial_number=project_serial_number,
        )

    @_connects("restart_device")
    def restart_device(self, device: Device) -> Future[Any] | None:
        """Restart (reboot) a device over the bus via A_Restart (non-destructive). The future's
        result is None, or the :class:`~xknxeditor.download.errors.RestartUnconfirmed` that tells
        that it is not known whether the device restarted."""
        if self.writes_refused("restart_device") or self.not_connected(
            "restart_device"
        ):
            return None
        if not device.individual_address:
            self._refuse_no_address(device)
            return None
        if self.local_device_refused("restart", device.individual_address):
            return None
        if not self.begin_operation("restart", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        self._log.info("Restarting device", device=device.name)
        future = self.run_async(
            self._restart(device.individual_address, self._security_for(device))
        )
        if future is not None:
            future.add_done_callback(
                functools.partial(
                    self._log_restart_result, address=device.individual_address
                )
            )
        else:
            self._clear_busy()
        return future

    async def _restart(
        self, address: str, security: DeviceSecurity | None
    ) -> RestartUnconfirmed | None:
        from xknx.telegram.apci import Restart

        from xknxeditor.download.errors import RestartUnconfirmed

        try:
            if security is not None:
                # A device commissioned securely only takes a restart secured with its Tool Key.
                await self._send_secured(address, Restart(), security)
            else:
                await dm_restart(self._connected_xknx, address)
        except RestartUnconfirmed as exc:
            return exc
        return None

    def _log_restart_result(
        self, future: Future[Any], address: str | None = None
    ) -> None:
        self._clear_busy()
        if future.cancelled():
            return
        exc = future.exception()
        if exc is not None:
            self._log.error(
                "Restart failed",
                address=address,
                error=str(exc),
                shown=SHOWN_IN_OPERATIONS,
            )
            return
        if (unconfirmed := future.result()) is not None:
            self._log.warning(
                "Restart sent, but it is not known whether the device restarted",
                address=address,
                reason=str(unconfirmed),
                shown=SHOWN_IN_OPERATIONS,
            )
            return
        self._log.info("Device restarted", address=address)

    @_connects("switch_programming_led_on")
    def switch_programming_led_on(self, device: Device) -> Future[Any] | None:
        """Switch the programming LED of ``device`` on, to find it among others of its kind;
        another one that is on goes off before. The future's result is the noted
        :class:`~xknxeditor.app.programming_led.Led`. See there for when it goes off again."""
        op = "switch_programming_led_on"
        if self.writes_refused(op) or self.not_connected(op):
            return None
        address = device.individual_address
        if not address:
            self._refuse_no_address(device)
            return None
        # The own device of a USB interface is where the interface is.
        if self.local_device_refused(op, address, reaches="broadcast"):
            return None
        led = Led(
            device.node_id,
            device.display_name,
            address,
            self._security_for(device),
            link=self._link,
        )
        if not self.begin_operation("programming_mode_on", address):
            self._refuse_busy(device=device.name)
            return None
        self._log.info("Switching the programming LED on", device=led.label)
        self._keep_connection_for_led()
        return self._run_led(
            self.programming_led.switch_on(
                led,
                self._led_switch(),
                scans_with(self._connected_xknx),
                stops=self.programming_led.stops,
            ),
            led,
            on=True,
        )

    @_connects("switch_programming_led_off")
    def switch_programming_led_off(self) -> Future[Any] | None:
        """Switch the programming LED off that the editor switched on. When this fails it stays
        noted as one that may be on."""
        op = "switch_programming_led_off"
        led = self.programming_led.led
        if led is None or self.writes_refused(op) or self.not_connected(op):
            return None
        if not self.begin_operation("programming_mode_off", led.address):
            self._refuse_busy(device=led.label)
            return None
        self._log.info("Switching the programming LED off", device=led.label)
        return self._run_led(
            self.programming_led.switch_off(self._led_switch()), led, on=False
        )

    def _run_led(
        self, operation: Coroutine[Any, Any, Any], led: Led, *, on: bool
    ) -> Future[Any] | None:
        future = self.run_async(operation)
        if future is None:
            self._clear_busy()
            self._release_led_connection()
            return None

        def ended(future: Future[Any]) -> None:
            self._clear_busy()
            self._release_led_connection()
            if future.cancelled():
                return
            exc = future.exception()
            if exc is None:
                self._log.info("Programming LED switched", device=led.label, on=on)
                return
            self._log.error(
                "Switching the programming LED failed",
                device=led.label,
                on=on,
                error=str(exc),
                shown=SHOWN_IN_OPERATIONS,
            )

        future.add_done_callback(ended)
        return future

    def _led_switch(self) -> Switch:
        """How the LED is switched over the open connection, read here (not on the bus thread)."""

        async def master() -> MasterData | None:
            # Right after the start it may still load, as for a download.
            if self.master is None and self.load_master is not None:
                await asyncio.shield(asyncio.wrap_future(self.load_master(False)))
            return self.master

        return switches_with(self._connected_xknx, master, self._access_key())

    @property
    def _link(self) -> object:
        """The interface connected to, to tell whether it is still the same one."""
        return self.link_info.target if self.link_info is not None else None

    async def _with_led_off[T](
        self,
        operation: Coroutine[Any, Any, T],
        switch: Switch,
        scan: Scan,
        link: object,
    ) -> T:
        try:
            async with self.programming_led.off_during(switch, scan, link):
                return await operation
        finally:
            # Not started when the LED stayed on; else it has ended.
            operation.close()

    def _run_with_led_off(
        self, operation: Coroutine[Any, Any, Any]
    ) -> Future[Any] | None:
        """:meth:`run_async` for an operation that may assign an individual address: a device
        whose programming LED the editor left on would take it."""
        future = self.run_async(
            self._with_led_off(
                operation,
                self._led_switch(),
                scans_with(self._connected_xknx),
                self._link,
            )
        )
        if future is None:
            operation.close()
        return future

    def _keep_connection_for_led(self) -> None:
        """A connection opened for operations stays open until the LED is off again."""
        connector = self.operation_connector
        if (
            self._led_connection is None
            and connector is not None
            and connector.opened_for_operations()
        ):
            connector.open()
            self._led_connection = connector

    def _release_led_connection(self) -> None:
        led = self.programming_led
        if led.switching_on or (led.led is not None and not led.led.unconfirmed):
            return
        connector, self._led_connection = self._led_connection, None
        if connector is not None:
            connector.submit(connector.release)

    def connected_for_operations(self) -> bool:
        """Whether the connection is opened for operations, also while they still wait for it."""
        connector = self.operation_connector
        return bool(self._connected_operations) or (
            connector is not None and connector.opened_for_operations()
        )

    def expire_programming_led(self) -> None:
        """Switch the LED off that was on for its time, also while another operation runs or
        waits."""
        led = self.programming_led
        if (
            led.led is not None
            and self.run_async(led.stop(self, self._led_switch())) is None
        ):
            led.give_up()

    def can_switch_programming_led(self) -> bool:
        """Whether the device whose LED is on can be reached by itself: over the open connection,
        when that is the one it was switched on through. On another one the address may be
        another device's."""
        led = self.programming_led.led
        return (
            self._xknx is not None
            and not self.interrupted
            and not self.writes_blocked()
            and (led is None or led.link == self._link)
        )

    def stop_programming_led_first(self) -> Coroutine[Any, Any, None] | None:
        """What the bus loop awaits before it closes the open connection, so that no programming
        LED stays on; None when none is. Called on the main thread."""
        led = self.programming_led
        if not led.begin_stop():
            return None
        if not self.can_switch_programming_led():
            if led.led is not None and not led.led.unconfirmed:
                led.give_up()
            return None
        return led.stop(self, self._led_switch())

    def stop_programming_led(self) -> Led | None:
        """:meth:`stop_programming_led_first` for the main thread, before the project or the editor
        closes: waits a few seconds at most. Returns the device whose LED may still be on."""
        stopping = self.stop_programming_led_first()
        if stopping is not None:
            future = self.run_async(stopping)
            if future is not None:
                try:
                    future.result(STOP_TIMEOUT + 2 * CANCEL_TIMEOUT)
                except TimeoutError:
                    future.cancel()
            led = self.programming_led.led
            if led is not None and not led.unconfirmed:
                self.programming_led.give_up()
        return self.programming_led.led

    @_connects("master_reset_device")
    def master_reset_device(
        self,
        device: Device,
        erase_code: int,
        *,
        project_serial_number: bytes | None = None,
    ) -> Future[Any] | None:
        """DESTRUCTIVE: master-reset a device over the bus via A_Restart_Master_Reset. ``erase_code``
        follows the KNX spec (2=FactoryReset, 3=ResetIA, 4=ResetAP, 5=ResetParam, 6=ResetLinks,
        7=FactoryResetWithoutIA, 1=ConfirmedRestart). The device must be re-commissioned afterwards.

        The future's result is a :class:`~xknxeditor.download.master_reset.MasterResetResult`:
        confirmed by the device, or sent without a confirmation. It fails with
        :class:`~xknxeditor.download.errors.MasterResetRefused` when the device refuses, and with
        :class:`~xknxeditor.download.errors.SerialNumberDiffers`, before anything is sent to reset
        it, when the device has another serial number than ``project_serial_number``."""
        if self.writes_refused("master_reset_device") or self.not_connected(
            "master_reset_device"
        ):
            return None
        if not device.individual_address:
            self._refuse_no_address(device)
            return None
        if self.local_device_refused("reset", device.individual_address):
            return None
        if not self.begin_operation("reset", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        self._log.warning(
            "Master reset (destructive)",
            device=device.name,
            erase_code=erase_code,
            shown=SHOWN_IN_OPERATIONS,
        )
        future = self.run_async(
            self._do_master_reset(
                device, erase_code, self._security_for(device), project_serial_number
            )
        )
        if future is not None:
            future.add_done_callback(
                functools.partial(
                    self._log_reset_result, address=device.individual_address
                )
            )
        else:
            self._clear_busy()
        return future

    async def _send_secured(
        self, address: str, payload: Any, security: DeviceSecurity
    ) -> None:
        """Send a restart ``payload`` over a connection secured with the device's Tool Key; the
        device drops the connection while restarting, so the closing is not checked."""
        from xknx.telegram.address import IndividualAddress

        from xknxeditor.download.session import management_session

        assert self._xknx is not None
        manager = management_session(self._xknx, IndividualAddress(address), security)
        connection = await manager.open()
        try:
            await connection.send_data(payload, wait_for_ack=False)
        finally:
            with contextlib.suppress(Exception):
                await manager.close()

    async def _do_master_reset(
        self,
        device: Device,
        erase_code: int,
        security: DeviceSecurity | None,
        project_serial_number: bytes | None,
    ) -> MasterResetResult:
        from xknx.telegram.address import IndividualAddress

        from xknxeditor.download.master_reset import master_reset
        from xknxeditor.download.merge import mask_has_property_services
        from xknxeditor.download.serial_check import SerialNumberCheck

        address = IndividualAddress(device.individual_address)
        return await master_reset(
            self._connected_xknx,
            address,
            erase_code,
            security,
            SerialNumberCheck(
                address,
                project_serial_number,
                # As a download: a secured device has properties whatever its mask says.
                property_services=security is not None
                or device.app is None
                or mask_has_property_services(
                    self.master.raw if self.master is not None else None,
                    device.app.program.mask_version,
                ),
            ),
        )

    def _log_reset_result(
        self, future: Future[Any], address: str | None = None
    ) -> None:
        self._clear_busy()
        if future.cancelled():
            return
        exc = future.exception()
        if exc is not None:
            self._log.error(
                "Master reset failed",
                address=address,
                error=str(exc),
                shown=SHOWN_IN_OPERATIONS,
            )
            return
        result: MasterResetResult = future.result()
        if result.confirmed:
            if address is not None:
                self.programming_led.forget(address)
            self._log.info(
                "Master reset confirmed by the device",
                address=address,
                process_time=result.process_time,
            )
        else:
            self._log.warning(
                "Master reset sent, but not confirmed by the device",
                address=address,
                shown=SHOWN_IN_OPERATIONS,
            )

    def security_for(self, device: Device) -> DeviceSecurity | None:
        return self._security_for(device)

    def has_key(self, device: Device) -> bool:
        """Whether ``device`` is reached secured, with a key of the project or of the keyring."""
        return self._known_security(device) is not None

    def _known_security(self, device: Device) -> DeviceSecurity | None:
        keys = self.project_keys(device) if self.project_keys is not None else None
        if keys is not None:
            return self._project_security(device, device.individual_address, keys)
        if self.keyring is None:
            return None
        return self.keyring.device_security(device.individual_address)

    def _security_for(self, device: Device) -> DeviceSecurity | None:
        """KNX Data Secure tool key for ``device``, or ``None`` (program in the clear). A non-``None``
        result secures every management APDU of the download.

        The project's keys come first: the tool key the device holds (``LoadedToolKey``). A device
        whose tool key was never loaded into it still has its factory key; loading the tool key
        (secure commissioning) is not supported, so it is programmed in the clear. Without project
        keys for the device, the tool key comes from the loaded keyring."""
        security = self._known_security(device)
        # Fail loud, not open: if a keyring is loaded but has no tool key for this device, we are
        # about to program it in the CLEAR. That is correct for a non-secure device, but if the
        # device was commissioned secure it is a misconfiguration (wrong/incomplete keyring), so
        # warn rather than silently downgrade. (No keyring loaded at all = plaintext is expected.)
        if (
            security is None
            and self.keyring is not None
            and self.keyring.is_loaded()
            and (self.project_keys is None or self.project_keys(device) is None)
        ):
            self.log_and_tell(
                self._log.warning,
                "programming in the clear: loaded keyring has no tool key for this device; "
                "if it was commissioned secure, load the matching keyring first",
                S.NO_KEY_IN_KEYRING.format(device=device.name),
                device=device.name,
                address=device.individual_address,
            )
        return security

    def secure_tunnels(self, gateway_address: str) -> list[SecureTunnel]:
        """All KNX IP Secure tunnels of the interface at ``gateway_address``: from the project,
        else from the loaded keyring, which also has the authentication code when the project does
        not."""
        tunnels = (
            self.project_tunnels(gateway_address)
            if self.project_tunnels is not None
            else []
        )
        if self.keyring is not None and all(t.authentication is None for t in tunnels):
            secrets = self.keyring.ip_secrets(gateway_address)
            if secrets is not None:
                code = secrets.device_authentication_code
                tunnels = [replace(t, authentication=code) for t in tunnels] or [
                    SecureTunnel(user_id, address, password, code)
                    for user_id, address, password in secrets.tunnels
                ]
        return list(tunnels)

    def secure_tunnel(
        self, gateway_address: str, free: Collection[str] = ()
    ) -> SecureTunnel | None:
        """The credentials of a KNX IP Secure tunnel of the interface at ``gateway_address``: from
        the project, else from the loaded keyring; one on a ``free`` tunnelling address first."""
        tunnels = self.secure_tunnels(gateway_address)
        if not tunnels:
            return None
        return next((t for t in tunnels if t.individual_address in free), tunnels[0])

    def secure_backbone(self) -> tuple[bytes, int] | None:
        """The KNX IP Secure routing backbone ``(key, latency ms)``: the project's, else the
        loaded keyring's."""
        backbone = (
            self.project_backbone() if self.project_backbone is not None else None
        )
        if backbone is None and self.keyring is not None:
            key = self.keyring.backbone_key()
            if key is not None:
                backbone = (key, 2000)
        return backbone

    def backbone_must_be_secured(self) -> bool:
        """Whether the project has KNX IP Secure routing switched on."""
        return (
            self.project_secures_routing is not None and self.project_secures_routing()
        )

    def tunnels_secured(self, interface_address: str) -> bool:
        """Whether the project secures the tunnels of its interface at ``interface_address``, or
        the loaded keyring has credentials for them; also without a project that has it."""
        if self.project_secures_tunnels is None or self.project_secures_tunnels(
            interface_address
        ):
            return True
        secrets = (
            self.keyring.ip_secrets(interface_address)
            if self.keyring is not None
            else None
        )
        return secrets is not None and bool(
            secrets.tunnels or secrets.device_authentication_code
        )

    def data_secure(
        self, local_address: int | None = None, rf_domain_address: int | None = None
    ) -> DataSecure | None:
        """KNX Data Secure for the group communication of the open connection, whose individual
        address is ``local_address`` (raw; None when unknown), through an RF interface with
        ``rf_domain_address`` (else None): the group keys and the senders,
        from the project, else from the loaded keyring; ``None`` without any keys. Plain
        telegrams are always taken, secured ones decrypted with any key there is. On the group
        addresses the project secures where the connection is, a device sending on them sends
        its group telegrams secured (see :meth:`send_group_telegram`); with only a keyring, the
        connection secures them itself on all it has keys for (see
        :class:`~.group_security.ConnectionDataSecure`)."""
        from xknx.telegram import GroupAddress, IndividualAddress

        from xknxeditor.app.plugins.connection.group_security import (
            ConnectionDataSecure,
        )

        self._data_secure_rf_domain = rf_domain_address
        tables = (
            self.project_data_secure(local_address, rf_domain_address)
            if self.project_data_secure is not None
            else None
        )
        via_device = bool(tables)
        if tables:
            group_keys, senders, secured = tables
        else:
            ring = (
                self.keyring.data_secure_tables() if self.keyring is not None else None
            )
            if not ring:
                self._use_group_keys({})
                return None
            group_keys, senders = ring
            secured = set(group_keys)
        self._use_group_keys(group_keys)
        if not group_keys:
            return None
        return ConnectionDataSecure(
            group_key_table={GroupAddress(raw): key for raw, key in group_keys.items()},
            individual_address_table={
                IndividualAddress(raw): sequence for raw, sequence in senders.items()
            },
            sent_secured={GroupAddress(raw) for raw in secured},
            via_device=via_device,
        )

    def _use_group_keys(self, keys: dict[int, bytes]) -> None:
        self._group_keys = dict(keys)
        if self.on_group_keys is not None:
            self.on_group_keys(dict(keys))

    def secure_group_keys(self) -> dict[int, bytes]:
        """The group keys the connection's Data Secure tables were last built with (raw group
        address -> key)."""
        return self._group_keys

    def refresh_data_secure(self) -> None:
        """Give the open connection the current Data Secure tables (not while a bus operation
        runs: a secured download hooks into the same place)."""
        if self._xknx is None or self.busy_operation is not None:
            return
        self._xknx.cemi_handler.data_secure = self.data_secure(
            self._xknx.current_address.raw, self._data_secure_rf_domain
        )

    @_connects("program_device")
    def program_device(
        self,
        device: Device,
        scope: DownloadScope | None = None,
        group_communication: GroupCommunication | None = None,
        *,
        without_plugin: bool = False,
        current_address: str | None = None,
        waiting: Callable[[], None] | None = None,
        serial_number: bytes | None = None,
        confirm_full_download: Callable[[str], Awaitable[bool]] | None = None,
        ip_config: IpDeviceConfig | None = None,
        tool_key: bytes | None = None,
        ip_secure: IpSecureConfig | None = None,
        disable_security: bool = False,
        routing_blocking: bool | None = None,
        in_programming_mode: bool = False,
        confirm_serial_number: Callable[[bytes, bytes], Awaitable[bool]] | None = None,
        project_serial_number: bytes | None = None,
        confirm_other_device: Callable[[bytes, bytes], Awaitable[bool]] | None = None,
        confirm_forget: Callable[[int | None], Awaitable[bool]] | None = None,
    ) -> Future[Any] | None:
        """Download the device's configured application/parameters onto the bus.

        ``scope`` selects a full or partial download (defaults to full).
        ``group_communication`` supplies the address/association tables.
        A device whose hardware needs the manufacturer's plugin is only programmed with
        ``without_plugin`` (the user confirmed it).
        An individual address scope downloads only the address: to the device in programming mode
        (``waiting`` is called while none is), to the device with ``serial_number``, or for an
        overwrite to the device at ``current_address``. A full download of a device that does not
        answer yet gets its address by ``serial_number`` when given. ``tool_key`` commissions the
        device securely; ``disable_security`` switches it to plain communication with the key it
        holds. For an unload of everything, ``in_programming_mode`` has the user put the device
        into programming mode first (``waiting`` is called while none is). A device in programming
        mode gets the address before the one with ``serial_number``, unless it is a new one that
        is not the project's secured device; ``confirm_serial_number``
        (found, stored) is asked when the secured device in programming mode has another serial
        number (an address download without ``serial_number`` compares it with
        ``project_serial_number``), ``confirm_other_device`` when the device at the address has
        another one than ``project_serial_number``; an unload then fails without a question.
        ``confirm_forget`` is asked when a DALI gateway would forget so many lamps and sensors,
        which the project does not know; without it the download fails then.
        """
        if self.writes_refused("program_device") or self.not_connected(
            "program_device"
        ):
            return None
        if not device.individual_address:
            self._refuse_no_address(device)
            return None
        if scope is not None and scope.individual_address_only:
            from xknxeditor.download.scope import DownloadScope

            overwrite = scope is DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS
            if self.local_device is not None:
                # No broadcast reaches it: the interface's own device gets the address.
                return self._write_local_device_address(
                    device.individual_address, device.name
                )
            return self._download_individual_address(
                device,
                current_address if overwrite else None,
                overwrite,
                waiting,
                None if overwrite else serial_number,
                confirm_serial_number,
                None if overwrite else project_serial_number,
            )
        from xknxeditor.app.device_plugins import download_needs_plugin_confirmation
        from xknxeditor.app.plugin_providers import provider_for
        from xknxeditor.download.scope import DownloadScope

        scope = scope or DownloadScope.FULL
        # The async download validates the native image immediately before accessing the bus.
        native_required = provider_for(device) is not None
        if not native_required and download_needs_plugin_confirmation(device):
            if not without_plugin:
                self._refused(
                    self._log.error,
                    "Device must be programmed with the manufacturer's plugin",
                    S.REFUSED_NEEDS_PLUGIN.format(device=device.name),
                    device=device.name,
                )
                return None
            self._log.warning(
                "Programming without the manufacturer's plugin, as confirmed",
                device=device.name,
                shown=LOG_ONLY,  # the user has just confirmed it
            )
        from xknxeditor.app.memory_cap_cache import learned_memory_cap
        from xknxeditor.app.programming import download_device

        # Before the bus slot is taken: a missing device certificate is reported to the caller.
        security = self._download_security(device, tool_key)
        if self.local_device_refused("program", device.individual_address):
            return None
        if not self.begin_operation("program", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        app_id = getattr(getattr(device, "app", None), "id", None)
        couplers = self._route_couplers(device)
        frame_path = self._frame_path(device, couplers)
        seed_cap = learned_memory_cap(app_id, frame_path)
        if seed_cap is not None:
            self._log.info(
                "Using learned memory-service cap",
                device=device.name,
                cap=seed_cap,
            )
        self._log.info(
            "Programming device",
            device=device.name,
            address=device.individual_address,
            scope=scope.name,
            secure=security is not None,
        )
        ip_domain = self._ip_domain_address(device)
        future = self._run_with_led_off(
            self._with_master(download_device, _needs_master(device, scope))(
                self._connected_xknx,
                device,
                scope,
                group_communication,
                native_required=native_required,
                progress=self._on_program_progress,
                memory_progress=self._on_memory_progress,
                security=security,
                serial_number=serial_number,
                confirm_full_download=confirm_full_download,
                ip_config=ip_config,
                tool_key=tool_key if security is not None else None,
                ip_secure=ip_secure if security is not None else None,
                disable_security=disable_security and security is not None,
                factory_key=self._factory_key(device)
                if disable_security and security is not None
                else None,
                routing_blocking=routing_blocking if security is not None else None,
                memory_service_count=seed_cap,
                interface_max_apdu_length=self.interface_max_apdu_length,
                factory_image=_factory_image(device),
                second_application=_second_application(device),
                access_key=self._access_key(),
                in_programming_mode=in_programming_mode,
                waiting=waiting,
                route_couplers=couplers,
                coupler_answers=self.coupler_answers,
                rf_domain_address=self._rf_domain_address(device),
                rf_interface_domain=self._interface_domain_address(device) is not None,
                ip_domain_address=ip_domain[0],
                ip_system_broadcast=ip_domain[1],
                serial_number_known=self._serial_number_known(device),
                confirm_serial_number=confirm_serial_number,
                project_serial_number=project_serial_number,
                confirm_other_device=confirm_other_device,
                confirm_forget=confirm_forget,
            )
        )
        if future is not None:
            future.add_done_callback(self._log_program_result)
            future.add_done_callback(
                functools.partial(
                    self._remember_memory_cap,
                    application_id=app_id,
                    path=frame_path,
                    started=seed_cap,
                )
            )
            if device.individual_address == self.interface_address:
                future.add_done_callback(self._reopen_after_interface_download)
        else:
            self._clear_busy()
        return future

    def _with_master[**P, T](
        self, operation: Callable[P, Awaitable[T]], needed: bool
    ) -> Callable[P, Coroutine[Any, Any, T]]:
        """``operation`` with the master data as its ``master``, loaded first when the start had
        none. The wait is on the bus loop, so the UI goes on. When it stays unavailable the
        operation runs without; one that does not need it (:func:`_needs_master`) does not wait
        soon after a failed attempt."""

        async def run(*args: P.args, **kwargs: P.kwargs) -> T:
            if self.master is None and self.load_master is not None:
                await asyncio.shield(asyncio.wrap_future(self.load_master(needed)))
            kwargs["master"] = self.master
            return await operation(*args, **kwargs)

        return run

    def _frame_path(
        self, device: Device, couplers: Sequence[IndividualAddress]
    ) -> str | None:
        """The path of a download's frames to ``device``: the interface, the project's
        ``couplers`` between them, and the lines at both ends. ``None`` when the interface is
        not known."""
        link = self.link_info
        if link is None or not device.individual_address:
            return None
        # A USB interface's device path may change with each start.
        interface = link.name if link.connector == "Usb" else f"{link.host}:{link.port}"
        own = self._connected_xknx.current_address
        target = IndividualAddress(device.individual_address)
        return " > ".join(
            [
                f"{link.connector} {interface}",
                f"{own.area}.{own.main}",
                *map(str, couplers),
                f"{target.area}.{target.main}",
            ]
        )

    def _remember_memory_cap(
        self,
        future: Future[Any],
        *,
        application_id: str | None,
        path: str | None,
        started: int | None,
    ) -> None:
        """Note the memory-service cap a successful download settled on: once the next one over
        the same path finds one too, later ones start with it and skip the discovery retry."""
        if future.cancelled() or future.exception() is not None:
            return
        from xknxeditor.app.memory_cap_cache import note_download

        result = future.result()
        cap = note_download(
            application_id,
            path,
            started=started,
            used=getattr(result, "memory_service_count", None),
            longest_frame=getattr(result, "longest_frame", 0),
        )
        if cap is None:
            return
        self._log.info(
            "Learned memory-service cap; later downloads of this application over the same "
            "path skip the discovery retry",
            application=application_id,
            path=path,
            cap=cap,
        )

    def _reopen_after_interface_download(self, future: Future[Any]) -> None:
        """The interface the connection runs through was downloaded: the services it secures and
        its tunnels may have changed, so the connection follows what it requires now."""
        if future.cancelled() or future.exception() is not None:
            return
        if self._reopen is not None:
            self._reopen()

    def _download_individual_address(
        self,
        device: Device,
        current_address: str | None,
        overwrite: bool,
        waiting: Callable[[], None] | None,
        serial_number: bytes | None,
        confirm_serial_number: Callable[[bytes, bytes], Awaitable[bool]] | None = None,
        project_serial_number: bytes | None = None,
    ) -> Future[Any] | None:
        from xknxeditor.download.commissioning import download_individual_address
        from xknxeditor.download.download import DownloadResult
        from xknxeditor.download.mask_check import DeviceMaskCheck

        if overwrite and not current_address:
            self._refused(
                self._log.error,
                "The current individual address is missing",
                S.REFUSED_NO_CURRENT_ADDRESS.format(device=device.name),
                device=device.name,
            )
            return None
        if not self.begin_operation("program", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        if current_address:
            self._forget_coupler(current_address)
        security = self._security_for(device)
        current_security = (
            self._current_address_security(device, current_address, security)
            if current_address
            else None
        )
        domain_address = self._rf_domain_address(device)
        ip_domain_address, ip_system_broadcast = self._ip_domain_address(device)
        if (
            security is None
            and (serial_number is not None or project_serial_number is not None)
            and current_address is None
            and domain_address is None
            and ip_domain_address is None
        ):
            security = self._factory_security(device)
        self._log.info(
            "Downloading individual address",
            device=device.name,
            address=device.individual_address,
            current=current_address,
            serial=serial_number.hex().upper() if serial_number else None,
            secure=(current_security or security) is not None,
        )
        app = getattr(device, "app", None)
        doubts: list[RestartDoubt] = []

        async def with_doubts(
            download: Awaitable[bytes | None],
        ) -> bytes | DownloadResult | None:
            serial = await download
            if not doubts:
                return serial
            return DownloadResult(serial_number=serial, restart_doubt=doubts[-1])

        future = self._run_with_led_off(
            _in_rf_domain(
                self._connected_xknx,
                self._interface_domain_address(device),
                with_doubts(
                    download_individual_address(
                        self._connected_xknx,
                        device.individual_address,
                        current_address=current_address,
                        security=security,
                        current_security=current_security,
                        master=self.master,
                        waiting=waiting,
                        serial_number=serial_number,
                        domain_address=domain_address or ip_domain_address,
                        ip_system_broadcast=ip_system_broadcast,
                        serial_number_known=self._serial_number_known(device),
                        confirm_serial_number=confirm_serial_number,
                        project_serial_number=project_serial_number,
                        mask_check=DeviceMaskCheck(app, self.master)
                        if app is not None
                        else None,
                        restart_doubt=doubts.append,
                    )
                ),
            )
        )
        if future is not None:
            future.add_done_callback(self._log_program_result)
        else:
            self._clear_busy()
        return future

    def _factory_security(self, device: Device) -> DeviceSecurity | None:
        """The security of a device the project secures that was never downloaded securely: its
        factory key, else ``None``. New devices are told apart by it (see
        :func:`xknxeditor.download.commissioning.download_individual_address`)."""
        keys = self.project_keys(device) if self.project_keys is not None else None
        if keys is None or keys.tool_key is None or keys.fdsk is None:
            return None
        return self._download_security(device, keys.tool_key)

    def _write_local_device_address(
        self, address: str, name: str
    ) -> Future[Any] | None:
        """Download the individual address ``address`` (of the project's device ``name``) to the
        USB interface's own device while the connection reaches only it: it is written as the
        interface's own address, the connection being opened again with it (no broadcast can
        reach the device). None when it can't start."""
        writer = self._local_address_writer
        if writer is None:
            return None
        if not self.begin_operation("program", address):
            self._refuse_busy(device=name)
            return None
        self._log.info(
            "Downloading individual address to the USB interface's own device",
            device=name,
            address=address,
        )
        try:
            written = writer(address)
        except ValueError as err:
            self._clear_busy()
            self.refuse("program_device", str(err))
            return None
        written.add_done_callback(self._log_program_result)
        return written

    def _route_couplers(self, device: Device) -> list[IndividualAddress]:
        """The project's couplers between this connection and ``device`` (read here, not on
        the bus thread). A coupler the project lacks is not asked: it may not exist."""
        from xknx.telegram import IndividualAddress

        from xknxeditor.download.route import route_couplers

        lookup = self.project_device
        if lookup is None or not device.individual_address:
            return []
        couplers = route_couplers(
            self._connected_xknx.current_address,
            IndividualAddress(device.individual_address),
        )
        return [coupler for coupler in couplers if lookup(str(coupler)) is not None]

    def _over_route[T](
        self, device: Device, operation: Callable[[int | None], Awaitable[T]]
    ) -> Coroutine[Any, Any, T]:
        """``operation`` on ``device`` with the longest frames that the interface and the
        couplers on the way pass (the project is read here, not on the bus thread)."""
        from xknxeditor.app.programming import over_route

        return over_route(
            self._connected_xknx,
            self._route_couplers(device),
            self.interface_max_apdu_length,
            self.coupler_answers,
            operation,
        )

    def _rf_domain_address(self, device: Device) -> bytes | None:
        """The domain address of the device's KNX RF line, read here (not on the bus thread)."""
        getter = self.project_rf_domain_address
        return getter(device) if getter is not None else None

    def _update_installation(self) -> None:
        """Give the connection the project's couplers before an operation is scheduled (read
        here, not on the bus thread), so its paths go through them (see
        :mod:`xknxeditor.download.communication_path`)."""
        from xknxeditor.download.communication_path import set_installation

        xknx = self._xknx
        if xknx is None or self.project_route_couplers is None:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is not None and running is self._loop:
            return
        set_installation(xknx, self._installation())

    def _installation(self) -> Installation:
        """The project's couplers with the Data Secure material and the access key they are
        reached with."""
        from xknx.telegram import IndividualAddress

        from xknxeditor.app.device import Device as ProjectDevice
        from xknxeditor.app.plugins.connection.usb import (
            is_rf_multi_usb_connection,
            rf_multi_switch,
        )
        from xknxeditor.download.communication_path import (
            Coupler,
            Installation,
            RFMode,
        )

        couplers: dict[IndividualAddress, Coupler] = {}
        access_key = self._access_key()
        lookup = self.project_route_couplers
        routes: Sequence[RouteCoupler] = lookup() if lookup is not None else ()
        for route_coupler in routes:
            address = route_coupler.address
            device = (
                self.project_device(address)
                if self.project_device is not None
                else None
            )
            security = (
                self._security_for(device)
                if isinstance(device, ProjectDevice)
                else None
            )
            key = IndividualAddress(address)
            couplers[key] = Coupler(
                key,
                _knx_medium(route_coupler.primary),
                _knx_medium(route_coupler.secondary),
                security=security,
                block_unicast=route_coupler.blocking,
                block_broadcast=route_coupler.blocking,
                access_key=access_key,
                ip_system_broadcast=route_coupler.ip_system_broadcast,
                secure_system_broadcast=route_coupler.secure_system_broadcast,
                rf_multi=route_coupler.rf_multi,
            )
        modes = self.project_rf_device_modes() if self.project_rf_device_modes else {}
        xknx = self._xknx
        return Installation(
            couplers,
            connection_medium=_connection_medium(xknx),
            rf_multi_connection=xknx is not None and is_rf_multi_usb_connection(xknx),
            rf_multi_switch=rf_multi_switch(xknx) if xknx is not None else None,
            rf_modes={
                IndividualAddress(address): RFMode.MULTI_FAST
                if mode == "MultiFast"
                else RFMode.READY
                for address, mode in modes.items()
            },
        )

    def _ip_domain_address(self, device: Device) -> tuple[bytes | None, bool]:
        """The domain address a KNX IP device gets with its individual address, and whether it
        takes the commissioning as system broadcasts (read here, not on the bus thread); none
        for the interface the connection runs through itself."""
        getter = self.project_ip_domain_address
        if getter is None or (
            self._xknx is not None
            and device.individual_address == str(self._xknx.current_address)
        ):
            return None, False
        return getter(device)

    def _serial_number_known(self, device: Device) -> bool:
        """Whether the serial number stored for ``device`` is known to be its own (read here,
        not on the bus thread)."""
        getter = self.project_serial_number_known
        return getter is not None and getter(device)

    def _interface_domain_address(self, device: Device) -> bytes | None:
        """The domain address a KNX RF USB interface needs to reach ``device``: the one of its
        RF line, unless the interface is on an RF line of another domain behind a coupler of its
        own, which routes to the device (read here, not on the bus thread)."""
        from xknx.telegram import IndividualAddress

        from xknxeditor.download.communication_path import KnxMedium

        domain_address = self._rf_domain_address(device)
        if domain_address is None or not device.individual_address:
            return None
        installation = self._installation()
        if installation.rf_connection and any(
            coupler.secondary is KnxMedium.RF and not downwards
            for coupler, downwards in installation.path(
                self._connected_xknx.current_address,
                IndividualAddress(device.individual_address),
            )
        ):
            return None
        return domain_address

    def _access_key(self) -> int:
        """The project's access key, read here (not on the bus thread)."""
        getter = self.project_access_key
        return getter() if getter is not None else 0xFFFFFFFF

    def _download_security(
        self, device: Device, tool_key: bytes | None
    ) -> DeviceSecurity | None:
        """The security of a download that gives the device its Tool Key ``tool_key``: the
        session starts with the key the device uses (its loaded Tool Key, else its FDSK, else a
        loaded keyring's key for it) and falls back to the others, first to those it may have
        taken. Raises
        :class:`DeviceCertificateRequired` when none is known."""
        if tool_key is None:
            return self._security_for(device)
        if not device.individual_address:
            return None
        keys = self.project_keys(device) if self.project_keys is not None else None
        held = keys.held if keys is not None else ()
        fdsk = keys.fdsk if keys is not None else None
        ring = (
            self.keyring.device_security(device.individual_address)
            if self.keyring is not None
            else None
        )
        keyring_key = ring.tool_key if ring is not None else None
        current = held[0] if held else fdsk or keyring_key
        if current is None:
            raise DeviceCertificateRequired(device.individual_address)
        from xknx.telegram import IndividualAddress

        from xknxeditor.download.data_secure import DeviceSecurity

        alternatives = [
            key for key in (*held, tool_key, fdsk, keyring_key) if key is not None
        ]
        return DeviceSecurity(
            IndividualAddress(device.individual_address), current, alternatives
        )

    def _factory_key(self, device: Device) -> bytes | None:
        """The FDSK of ``device`` from its certificate in the project; None when it has none."""
        keys = self.project_keys(device) if self.project_keys is not None else None
        return keys.fdsk if keys is not None else None

    def _project_security(
        self, device: Device, address: str, keys: DeviceKeys
    ) -> DeviceSecurity | None:
        """The project's tool key of ``device`` for a connection to ``address``: the key the
        device holds (``LoadedToolKey``), with those it may have taken instead, its FDSK (after a
        master reset) and a loaded keyring's key for it as the alternatives.
        A device that never got a Tool Key is reached in the clear."""
        if not keys.held or not address:
            return None
        from xknx.exceptions import CouldNotParseAddress
        from xknx.telegram import IndividualAddress

        from xknxeditor.download.data_secure import DeviceSecurity

        key, *alternatives = keys.held
        if keys.fdsk is not None:
            alternatives.append(keys.fdsk)
        ring = (
            self.keyring.device_security(device.individual_address)
            if self.keyring is not None
            else None
        )
        if ring is not None:
            alternatives.append(ring.tool_key)
        try:
            return DeviceSecurity(IndividualAddress(address), key, alternatives)
        except CouldNotParseAddress:
            return None

    def _current_address_security(
        self, device: Device, current_address: str, security: DeviceSecurity | None
    ) -> DeviceSecurity | None:
        """Tool key for the device at its current address: the project's, else from the keyring,
        else the one for its configured address."""
        keys = self.project_keys(device) if self.project_keys is not None else None
        if keys is not None:
            return (
                self._project_security(device, current_address, keys)
                if security is not None
                else None
            )
        if self.keyring is not None:
            found = self.keyring.device_security(current_address)
            if found is not None:
                return found
        if security is None:
            return None
        from xknx.telegram import IndividualAddress

        from xknxeditor.download.data_secure import DeviceSecurity

        return DeviceSecurity(IndividualAddress(current_address), security.tool_key)

    def _log_program_result(self, future: Future[Any]) -> None:
        self._clear_busy()
        if future.cancelled():
            return
        exc = future.exception()
        if exc is not None:
            from xknxeditor.download.errors import (
                PartialDownloadError,
                ProgrammingModeLeftOn,
            )
            from xknxeditor.download.timeouts import confirmation_timed_out

            # The operations history shows the failure (with what to do), so these records
            # raise no toast.
            if isinstance(exc, PartialDownloadError) and isinstance(
                exc.__cause__, asyncio.CancelledError
            ):
                # Canceled, not failed: no failure notice either.
                self._log.warning(
                    "Programming canceled after it had begun to write the device, which may "
                    "now be partially loaded. Program it again to restore a working state.",
                    shown=SHOWN_IN_OPERATIONS,
                )
                return
            if isinstance(exc, ProgrammingModeLeftOn) and isinstance(
                exc.__cause__, asyncio.CancelledError
            ):
                self._log.warning(
                    "Programming canceled",
                    error=str(exc),
                    shown=SHOWN_IN_OPERATIONS,
                )
                return
            if isinstance(exc, PartialDownloadError):
                # Report the actual failure (the chained cause), then make the
                # recovery step explicit. The wrapper alone would hide the root
                # cause, which is what the user needs to see.
                cause = exc.__cause__ or exc
                self._log.error(
                    "Programming failed",
                    error=str(cause),
                    traceback=_exc_traceback(exc),
                    shown=SHOWN_IN_OPERATIONS,
                )
                self._log.error(
                    "The device may now be in an inconsistent, partially loaded "
                    "state. Re-run programming (full download) once the cause above "
                    "is resolved to restore a working state.",
                    shown=SHOWN_IN_OPERATIONS,
                )
            else:
                self._log.error(
                    "Programming failed",
                    error=str(exc),
                    traceback=_exc_traceback(exc),
                    shown=SHOWN_IN_OPERATIONS,
                )
                if self._log_connection_lost(exc):
                    pass
                elif confirmation_timed_out(exc):
                    self._log.error(
                        "The interface did not confirm the frames in time; a slow "
                        "connection (a remote tunnel, a VPN) needs a longer Confirmation "
                        "Timeout in Settings > Connection",
                        shown=SHOWN_IN_OPERATIONS,
                    )
                elif isinstance(exc, ManagementConnectionError):
                    # A full download of a virgin device first writes its address to the single
                    # device in programming mode; nothing answering here usually means the device
                    # is not in (or more than one device is in) programming mode.
                    self._log.error(
                        "No device responded at the address — for a new device put exactly "
                        "one device into programming mode; otherwise check it is powered and "
                        "reachable from this interface (line/coupler)",
                        shown=SHOWN_IN_OPERATIONS,
                    )
            self._set_program_notice(False)
        elif getattr(future.result(), "reset_unconfirmed", False):
            # An unload by a Master Reset, neither failed nor known to be complete.
            self._log.warning(
                "Master reset sent, but not confirmed by the device",
                shown=SHOWN_IN_OPERATIONS,
            )
            self._set_program_notice(None)
        elif (doubt := getattr(future.result(), "restart_doubt", None)) is not None:
            self._log.warning(
                "Programming complete, but the device may still need a restart",
                reason=str(doubt),
                shown=SHOWN_IN_OPERATIONS,
            )
            self._set_program_notice(None)
        else:
            self._log.info("Programming complete")
            self._set_program_notice(True)

    def _log_connection_lost(self, error: BaseException, **payload: Any) -> bool:
        """Log that ``error`` comes from the lost connection to the interface; False when it
        does not."""
        from xknxeditor.app.plugins.connection.lost_connection import connection_lost

        if not connection_lost(error):
            return False
        self._log.error(
            "The connection to the KNX interface was lost or closed during the operation",
            shown=SHOWN_IN_OPERATIONS,
            **payload,
        )
        return True

    def _set_program_notice(self, ok: bool | None) -> None:
        """``None`` takes back the notice of the operation before."""
        with self._busy_lock:
            self._program_notice = (ok, time.monotonic()) if ok is not None else None

    def program_notice(self, max_age: float = 6.0) -> bool | None:
        """Recent programming outcome (``True`` ok, ``False`` failed) within ``max_age`` s, else ``None``."""
        with self._busy_lock:
            notice = self._program_notice
        if notice is None or time.monotonic() - notice[1] > max_age:
            return None
        return notice[0]

    @_connects("evaluate_device")
    def evaluate_device(
        self,
        device: Device,
        scope: DownloadScope | None = None,
        group_communication: GroupCommunication | None = None,
        ip_config: IpDeviceConfig | None = None,
    ) -> Future[Any] | None:
        """Dry run: read the device and log what programming it would change."""
        if self.not_connected("evaluate_device"):
            return None
        if not device.individual_address:
            self._refuse_no_address(device)
            return None
        from xknxeditor.app.programming import eval_device
        from xknxeditor.download.scope import DownloadScope

        scope = scope or DownloadScope.FULL
        if scope.individual_address_only:
            self._refused(
                self._log.warning,
                "An address download cannot be tested",
                S.REFUSED_ADDRESS_TEST,
                device=device.name,
            )
            return None
        if self.local_device_refused("test", device.individual_address):
            return None
        if not self.begin_operation("test", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        security = self._security_for(device)
        self._log.info(
            "Testing device before programming",
            device=device.name,
            scope=scope.name,
            secure=security is not None,
        )
        future = self.run_async(
            self._with_master(eval_device, _needs_master(device, scope))(
                self._connected_xknx,
                device,
                scope,
                group_communication,
                security=security,
                ip_config=ip_config,
                interface_max_apdu_length=self.interface_max_apdu_length,
                factory_image=_factory_image(device),
                second_application=_second_application(device),
                access_key=self._access_key(),
                route_couplers=self._route_couplers(device),
                coupler_answers=self.coupler_answers,
            )
        )
        if future is not None:
            future.add_done_callback(
                functools.partial(
                    self._log_evaluate_result, address=device.individual_address
                )
            )
        else:
            self._clear_busy()
        return future

    def _log_evaluate_result(
        self, future: Future[Any], address: str | None = None
    ) -> None:
        self._clear_busy()
        if future.cancelled():
            return
        exc = future.exception()
        if exc is not None:
            self._log.error(
                "Evaluation failed",
                address=address,
                error=str(exc),
                traceback=_exc_traceback(exc),
                shown=SHOWN_IN_OPERATIONS,
            )
            if not self._log_connection_lost(exc, address=address) and isinstance(
                exc, ManagementConnectionError
            ):
                # A dry run still reads the live device over a point-to-point connection.
                # No ACK means nothing answered at that individual address on the bus.
                self._log.error(
                    "Device did not respond on the bus — check it is powered and "
                    "reachable from this interface (line/coupler) at the address",
                    address=address,
                    shown=SHOWN_IN_OPERATIONS,
                )
            return
        report = future.result()
        self._log.info(
            "Pre-flight result",
            changed_bytes=report.total_changed_bytes,
            segments=len(report.changed_segments),
            properties=len(report.changed_properties),
        )
        for line in report.summary().splitlines():
            self._log.info(line.strip())

    @_connects("read_memory")
    def read_memory(
        self, device: Device, request: MemoryReadRequest
    ) -> Future[Any] | None:
        """Read one preview range without changing the device or project."""
        if self.not_connected("read_memory") or not device.individual_address:
            return None
        from xknxeditor.app.memory_read import read_memory
        from xknxeditor.download.procedure import MemoryServices, memory_services

        security = self._security_for(device)
        services = (
            memory_services(device.app, self.master) if device.app else MemoryServices()
        )
        if self.local_device_refused("read_memory", device.individual_address):
            return None
        if not self.begin_operation("read_memory", device.individual_address):
            return None
        xknx = self._connected_xknx
        future = self.run_async(
            self._over_route(
                device,
                lambda limit: read_memory(
                    xknx,
                    device.individual_address,
                    request,
                    security=security,
                    services=services,
                    interface_max_apdu=limit,
                    progress=self._on_program_progress,
                ),
            )
        )
        if future is None:
            self._clear_busy()
        else:
            future.add_done_callback(lambda _future: self._clear_busy())
        return future

    @_connects("device_info")
    def device_info(
        self,
        device: Device,
        *,
        group_communication: bool,
        resolve_application: Callable[[AppId], Application | None],
        coupler: bool = False,
    ) -> Future[Any] | None:
        """Read a device's identity, load states (of a ``coupler`` also its filter table's) and,
        if asked, its group communication tables, secured with the device's tool key when the
        project or the loaded keyring has one. The keyring's is also used for a device the project
        has no loaded key for, when it only takes secured management. The future's result is an
        :class:`~xknxeditor.app.device_info.DeviceInfo`."""
        if self.not_connected("device_info"):
            return None
        if not device.individual_address:
            self._refuse_no_address(device)
            return None
        from xknxeditor.app.device_info import read_device_info

        if self.local_device_refused("device_info", device.individual_address):
            return None
        if not self.begin_operation("device_info", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        security = self._security_for(device)
        # The project may plan a Tool Key the device was given by another program since.
        key_if_secured = (
            self.keyring.device_security(device.individual_address)
            if security is None and self.keyring is not None
            else None
        )
        self._log.info("Reading device info", device=device.name)
        xknx = self._connected_xknx
        future = self.run_async(
            self._over_route(
                device,
                lambda limit: read_device_info(
                    xknx,
                    device.individual_address,
                    resolve_application,
                    group_communication=group_communication,
                    security=security,
                    key_if_secured=key_if_secured,
                    interface_max_apdu=limit,
                    coupler=coupler,
                ),
            )
        )
        if future is None:
            self._clear_busy()
            return None
        future.add_done_callback(
            functools.partial(self._end_device_info, address=device.individual_address)
        )
        return future

    def _end_device_info(self, future: Future[Any], address: str) -> None:
        self._clear_busy()
        if future.cancelled():
            return
        exc = future.exception()
        if exc is None:
            return
        self._log.error(
            "Reading device info failed",
            address=address,
            error=str(exc),
            shown=SHOWN_IN_OPERATIONS,
        )
        if not self._log_connection_lost(exc, address=address) and isinstance(
            exc, ManagementConnectionError
        ):
            self._log.error(
                "Device did not respond on the bus — check it is powered and "
                "reachable from this interface (line/coupler) at the address",
                address=address,
                shown=SHOWN_IN_OPERATIONS,
            )

    def read_mdt_firmware(self, device: Device) -> Future[Any] | None:
        """Read the installed version, validating the manufacturer before connecting."""
        if (
            device.app is None
            or device.app.manufacturer_id != "M-0083"
            or not device.individual_address
        ):
            raise ValueError("Device has no MDT application or address")
        return self._read_mdt_firmware(device)

    @_connects("mdt_firmware")
    def _read_mdt_firmware(self, device: Device) -> Future[Any] | None:
        from xknxeditor.app.programming_mdt import read_firmware_version

        if self.not_connected("mdt_firmware"):
            return None
        if self.local_device_refused("mdt_firmware", device.individual_address):
            return None
        if not self.begin_operation("mdt_firmware", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        try:
            future = self.run_async(
                read_firmware_version(
                    self._connected_xknx,
                    device.individual_address,
                    self._security_for(device),
                )
            )
        except BaseException:
            self._clear_busy()
            raise
        if future is None:
            self._clear_busy()
        else:
            future.add_done_callback(self._mdt_firmware_done)
        return future

    def _mdt_firmware_done(self, future: Future[Any]) -> None:
        self._clear_busy()
        if future.cancelled():
            return
        if (error := future.exception()) is not None:
            self._log.error(
                "Firmware version read failed",
                error=str(error) or type(error).__name__,
                shown=SHOWN_IN_OPERATIONS,
            )
        elif detail := future.result().identity_error:
            self._log.info("Firmware identity not read", error=detail)

    def read_mdt_symbols(self, device: Device) -> Future[Any] | None:
        """Read symbol pixels without requiring existing project pixels."""
        from xknxeditor.vendor.mdt import profile_for_application

        profile = profile_for_application(device.app.id) if device.app else None
        if (
            profile is None
            or profile.kind != "symbols"
            or not device.individual_address
        ):
            raise ValueError("Device has no MDT symbol configuration or address")
        return self._read_mdt_symbols(device)

    @_connects("mdt_symbols")
    def _read_mdt_symbols(self, device: Device) -> Future[Any] | None:
        from xknxeditor.app.programming_mdt import read_symbols

        if self.not_connected("mdt_symbols"):
            return None
        if not device.individual_address or device.app is None:
            raise ValueError("Device has no individual address or application")
        if self.local_device_refused("mdt_symbols", device.individual_address):
            return None
        if not self.begin_operation("mdt_symbols", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        application_id = device.app.id
        try:
            xknx = self._connected_xknx
            security = self._security_for(device)
            future = self.run_async(
                self._over_route(
                    device,
                    lambda limit: read_symbols(
                        xknx,
                        device.individual_address,
                        security,
                        application_id,
                        interface_max_apdu_length=limit,
                    ),
                )
            )
        except BaseException:
            self._clear_busy()
            raise
        if future is None:
            self._clear_busy()
        else:
            future.add_done_callback(self._mdt_symbols_done)
        return future

    def run_mdt_symbols(
        self,
        device: Device,
        symbols: dict[int, bytes],
        *,
        writes: bool = False,
        synchronize: bool = False,
    ) -> Future[Any] | None:
        """Compare or transfer custom symbols, checking the profile before connecting."""
        from xknxeditor.vendor.mdt import profile_for_application
        from xknxeditor.vendor.mdt.transfer import validate_symbols

        profile = profile_for_application(device.app.id) if device.app else None
        if profile is None:
            raise ValueError("Device has no MDT symbol configuration")
        if writes and synchronize:
            raise ValueError("Cannot program and synchronize in the same operation")
        validate_symbols(profile, symbols, writes=writes)
        if synchronize and set(symbols) != set(range(profile.slots)):
            raise ValueError("Synchronization requires the complete symbol library")
        if (writes or synchronize) and self.writes_refused("mdt_symbols"):
            return None
        return self._run_mdt_symbols(
            device, dict(symbols), writes=writes, synchronize=synchronize
        )

    @_connects("mdt_symbols")
    def _run_mdt_symbols(
        self,
        device: Device,
        symbols: dict[int, bytes],
        *,
        writes: bool,
        synchronize: bool = False,
    ) -> Future[Any] | None:
        from xknxeditor.app.programming_mdt import run_symbols

        if (
            (writes or synchronize) and self.writes_refused("mdt_symbols")
        ) or self.not_connected("mdt_symbols"):
            return None
        if not device.individual_address or device.app is None:
            raise ValueError("Device has no individual address or application")
        if self.local_device_refused("mdt_symbols", device.individual_address):
            return None
        if not self.begin_operation("mdt_symbols", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        application_id = device.app.id
        try:
            xknx = self._connected_xknx
            security = self._security_for(device)
            future = self.run_async(
                self._over_route(
                    device,
                    lambda limit: run_symbols(
                        xknx,
                        device.individual_address,
                        security,
                        application_id,
                        symbols,
                        writes=writes,
                        synchronize=synchronize,
                        interface_max_apdu_length=limit,
                    ),
                )
            )
        except BaseException:
            self._clear_busy()
            raise
        if future is None:
            self._clear_busy()
        else:
            future.add_done_callback(self._mdt_symbols_done)
        return future

    def _mdt_symbols_done(self, future: Future[Any]) -> None:
        self._clear_busy()
        if not future.cancelled() and (error := future.exception()) is not None:
            self._log.error(
                "Symbol operation failed",
                error=str(error),
                shown=SHOWN_IN_OPERATIONS,
            )

    @_connects("dali_commissioning")
    def run_dali(
        self,
        device: Device,
        op: Callable[[Any], Coroutine[Any, Any, Any]],
        *,
        channel: int = 0,
        writes: bool = True,
    ) -> Future[Any] | None:
        """Run one MDT-DALI commissioning coroutine against ``device`` over the bus.
        ``writes``: whether the operation changes something (all but a scan); such an operation
        is refused before it starts while Block Bus Writes is on.

        ``op`` receives an :class:`~xknxeditor.dali.MdtDaliCommissioner` and returns a coroutine
        (e.g. ``lambda c: c.scan()``). Acquires the exclusive bus slot, uses the device's Tool-Key
        security if a keyring is loaded, and releases the slot in the done-callback. The caller
        attaches its own callback to consume the result.
        """
        if (writes and self.writes_refused("dali_commissioning")) or self.not_connected(
            "dali_commissioning"
        ):
            return None
        if not device.individual_address:
            self._refuse_no_address(device)
            return None
        from xknxeditor.app.programming_dali import (
            dali_object_index_base,
            run_dali_operation,
        )

        if self.local_device_refused("dali", device.individual_address):
            return None
        validate = getattr(op, "validate_device", None)
        if validate is not None:
            validate(device)
        if not self.begin_operation("dali", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        security = self._security_for(device)
        app_id = device.app.id if device.app is not None else None
        object_index_base = dali_object_index_base(app_id)
        xknx = self._connected_xknx
        tracked = self.identifying.tracked(op, Gateway.of("dali", device, channel))
        future = self.run_async(
            self._over_route(
                device,
                lambda limit: run_dali_operation(
                    xknx,
                    device.individual_address,
                    security,
                    channel,
                    tracked,
                    object_index_base=object_index_base,
                    app_id=app_id,
                    interface_max_apdu_length=limit,
                ),
            )
        )
        if future is not None:
            future.add_done_callback(
                functools.partial(
                    self._log_dali_result, address=device.individual_address
                )
            )
        else:
            self._clear_busy()
        return future

    def _log_dali_result(
        self,
        future: Future[Any],
        address: str | None = None,
        what: str = "DALI commissioning",
    ) -> None:
        self._clear_busy()
        if future.cancelled():
            return
        exc = future.exception()
        if isinstance(exc, CanceledWithHint):
            self._log.warning(
                f"{what} canceled",
                address=address,
                error=str(exc),
                shown=SHOWN_IN_OPERATIONS,
            )
            return
        if exc is not None:
            self._log.error(
                f"{what} failed",
                address=address,
                error=str(exc),
                shown=SHOWN_IN_OPERATIONS,
            )
            return
        # Defensive against future helpers that keep returning False instead of raising:
        # treat a boolean result as a verification signal so the user is not told the run
        # succeeded when it did not. (``commission()`` now raises
        # ``DaliCommissioningError``; this guard catches any other callable that still
        # returns a bool.)
        try:
            result = future.result()
        except Exception as e:
            self._log.error(f"{what} failed", address=address, error=str(e))
            return
        if result is False:
            self.log_and_tell(
                self._log.error,
                f"{what} failed",
                S.DALI_NOT_VERIFIED.format(address=address),
                address=address,
                error="verify mismatch",
            )
            return
        self._log.info(f"{what} done", address=address)

    @_connects("siemens_dali_commissioning")
    def run_siemens_dali(
        self,
        device: Device,
        op: Callable[[Any], Coroutine[Any, Any, Any]],
        *,
        writes: bool = False,
    ) -> Future[Any] | None:
        """Run one Siemens DALI operation in the exclusive bus slot.

        ``op`` receives a raw :class:`~xknxeditor.dali.connection.Programmer` and returns a
        coroutine (e.g. ``lambda p: scan_n141_03(p, line=0)``). Shares the exclusive bus slot with
        the other point-to-point operations.
        """
        if writes and self.writes_refused("siemens_dali_commissioning"):
            return None
        if self.not_connected("siemens_dali_commissioning"):
            return None
        if not device.individual_address:
            self._refuse_no_address(device)
            return None
        from xknxeditor.app.programming_dali import run_siemens_dali_operation

        if self.local_device_refused("siemens_dali", device.individual_address):
            return None
        validate = getattr(op, "validate_device", None)
        if validate is not None:
            validate(device)
        if not self.begin_operation("siemens_dali", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        security = self._security_for(device)
        xknx = self._connected_xknx
        tracked = self.identifying.tracked(op, Gateway.of("siemens_dali", device))
        future = self.run_async(
            self._over_route(
                device,
                lambda limit: run_siemens_dali_operation(
                    xknx,
                    device.individual_address,
                    security,
                    tracked,
                    interface_max_apdu_length=limit,
                ),
            )
        )
        if future is None:
            # ``run_async`` returning None means no event loop is running; release the slot
            # we just acquired so the next attempt can start.
            self._clear_busy()
            return None
        future.add_done_callback(
            functools.partial(self._log_dali_result, address=device.individual_address)
        )
        return future

    @_connects("siemens_dca_program")
    def run_siemens_dca_program(
        self,
        device: Device,
        blob_xml: bytes,
    ) -> Future[int] | None:
        """Program the saved classic Siemens DALI configuration and apply it to devices."""
        if self.writes_refused("siemens_dca_program") or self.not_connected(
            "siemens_dca_program"
        ):
            return None
        if not device.individual_address:
            self._refuse_no_address(device)
            return None
        if self.local_device_refused("siemens_dca", device.individual_address):
            return None
        from xknxeditor.app.plugin_blob_readers.siemens_dali.download import (
            program_configuration,
        )

        config = _siemens_dca_configuration(device, blob_xml)
        if not self.begin_operation("siemens_dca", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        security = self._security_for(device)
        from xknxeditor.app.programming_dali import run_siemens_dali_operation

        async def _runner(programmer: Any) -> int:
            return await program_configuration(programmer, config)

        xknx = self._connected_xknx
        future = self.run_async(
            self._over_route(
                device,
                lambda limit: run_siemens_dali_operation(
                    xknx,
                    device.individual_address,
                    security,
                    _runner,
                    interface_max_apdu_length=limit,
                ),
            )
        )
        if future is None:
            self._clear_busy()
            return None
        future.add_done_callback(
            functools.partial(self._log_dali_result, address=device.individual_address)
        )
        return future

    @_connects("gira_dali_commissioning")
    def run_gira_dali(
        self,
        device: Device,
        op: Callable[[Any], Coroutine[Any, Any, Any]],
        *,
        writes: bool = False,
    ) -> Future[Any] | None:
        """Run one Gira/Insta DALI operation in the exclusive bus slot."""
        if writes and self.writes_refused("gira_dali_commissioning"):
            return None
        if self.not_connected("gira_dali_commissioning"):
            return None
        if not device.individual_address:
            self._refuse_no_address(device)
            return None
        from xknxeditor.app.programming_dali import run_gira_dali_operation

        if self.local_device_refused("gira_dali", device.individual_address):
            return None
        if not self.begin_operation("gira_dali", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        security = self._security_for(device)
        xknx = self._connected_xknx
        tracked = self.identifying.tracked(op, Gateway.of("gira_dali", device))
        future = self.run_async(
            self._over_route(
                device,
                lambda limit: run_gira_dali_operation(
                    xknx,
                    device.individual_address,
                    security,
                    tracked,
                    app_id=device.app.id if device.app is not None else None,
                    interface_max_apdu_length=limit,
                ),
            )
        )
        if future is None:
            self._clear_busy()
            return None
        future.add_done_callback(
            functools.partial(self._log_dali_result, address=device.individual_address)
        )
        return future

    @_connects("abb_ibus")
    def run_abb_ibus(
        self,
        device: Device,
        op: Callable[[Any], Coroutine[Any, Any, Any]],
        *,
        writes: bool = False,
    ) -> Future[Any] | None:
        """Run one operation of a device of the ABB i-bus Tool in the exclusive bus slot."""
        if writes and self.writes_refused("abb_ibus"):
            return None
        if self.not_connected("abb_ibus"):
            return None
        if not device.individual_address:
            self._refuse_no_address(device)
            return None
        from xknxeditor.app.programming_dali import run_gira_dali_operation

        if self.local_device_refused("abb_ibus", device.individual_address):
            return None
        validate = getattr(op, "validate_device", None)
        if validate is not None:
            validate(device)
        if not self.begin_operation("abb_ibus", device.individual_address):
            self._refuse_busy(device=device.name)
            return None
        xknx = self._connected_xknx
        security = self._security_for(device)
        future = self.run_async(
            self._over_route(
                device,
                lambda limit: run_gira_dali_operation(
                    xknx,
                    device.individual_address,
                    security,
                    op,
                    interface_max_apdu_length=limit,
                ),
            )
        )
        if future is None:
            self._clear_busy()
            return None
        future.add_done_callback(
            functools.partial(
                self._log_dali_result,
                address=device.individual_address,
                what="ABB i-bus operation",
            )
        )
        return future

    def run_async(self, coro: Coroutine[Any, Any, Any]) -> Future[Any] | None:
        if self._loop is None:
            coro.close()
            return None
        try:
            self._update_installation()
        except Exception as exc:
            # Not started: the caller frees the bus as for a missing connection, and no
            # operation is left behind as running.
            self._refused(
                self._log.error,
                "Could not prepare the communication paths",
                S.REFUSED_NO_PATH.format(error=str(exc) or type(exc).__name__),
                error=str(exc) or type(exc).__name__,
            )
            coro.close()
            return None
        # The task the coroutine runs in, for cancel_operation.
        started: list[asyncio.Task[Any]] = []

        async def tracked() -> Any:
            task = asyncio.current_task()
            if task is not None:
                started.append(task)
            return await coro

        future = asyncio.run_coroutine_threadsafe(tracked(), self._loop)
        self._scheduled_operations += 1
        self._operation_tasks[future] = started
        future.add_done_callback(self._forget_operation_task)
        return future

    def _forget_operation_task(self, future: Future[Any]) -> None:
        self._operation_tasks.pop(future, None)

    def cancel_operation(self, future: Future[Any]) -> None:
        """Stop the operation behind ``future`` (from ``run_async``) at its next await. Its task
        is canceled on the loop rather than the future itself: the future ends only once the
        operation has unwound and closed its connection, and its done callbacks free the bus
        only then."""
        if future in self._connected_operations:
            # Connected for it: cancel the operation, or the wait for its connection.
            operation = self._connected_operations[future]
            if operation is None:
                future.cancel()
            else:
                self.cancel_operation(operation)
            return
        started = self._operation_tasks.get(future)
        if started and self._loop is not None:
            self._loop.call_soon_threadsafe(started[0].cancel)
        else:
            future.cancel()


async def _in_rf_domain(
    xknx: XKNX, domain_address: bytes | None, operation: Coroutine[Any, Any, Any]
) -> Any:
    """Run ``operation`` after a KNX RF USB interface got ``domain_address`` (the domain of a
    device on a KNX RF line), so it reaches the device; without one, as it is."""
    from xknxeditor.app.plugins.connection.usb import ensure_rf_domain_address

    try:
        if domain_address is not None:
            await ensure_rf_domain_address(xknx, domain_address)
    except BaseException:
        operation.close()
        raise
    return await operation


# The project's media (``MT-…``) as the couplers' sides.
_KNX_MEDIA: dict[str, KnxMedium] = {}


def _connection_medium(xknx: XKNX | None) -> KnxMedium:
    """The medium of the connection: KNX RF through a KNX RF USB interface, KNX IP for
    routing, else TP1 (a tunnel, a TP USB interface)."""
    from xknx.io import ConnectionType

    from xknxeditor.app.plugins.connection.usb import is_rf_usb_connection
    from xknxeditor.download.communication_path import KnxMedium

    if xknx is None:
        return KnxMedium.TP
    if is_rf_usb_connection(xknx):
        return KnxMedium.RF
    config = getattr(xknx.knxip_interface, "connection_config", None)
    if getattr(config, "connection_type", None) in (
        ConnectionType.ROUTING,
        ConnectionType.ROUTING_SECURE,
    ):
        return KnxMedium.IP
    return KnxMedium.TP


def _knx_medium(medium: str) -> KnxMedium:
    from xknxeditor.download.communication_path import KnxMedium

    if not _KNX_MEDIA:
        _KNX_MEDIA.update(
            {"MT-1": KnxMedium.PL, "MT-2": KnxMedium.RF, "MT-5": KnxMedium.IP}
        )
    return _KNX_MEDIA.get(medium, KnxMedium.TP)


def _factory_image(device: Device) -> FactoryData | None:
    """The factory image of ``device``'s product, read here (not on the bus thread)."""
    return device.factory_image() if device.factory_image is not None else None


def _second_application(device: Device) -> Application | None:
    """The second application program of ``device``'s product, read here (not on the bus
    thread)."""
    getter = device.second_application
    return getter() if getter is not None else None
