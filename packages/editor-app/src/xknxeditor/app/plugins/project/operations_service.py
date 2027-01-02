"""Run project operations on the main thread, with or without the Operations panel."""

import asyncio
import functools
import logging
from collections import deque
from collections.abc import Callable, Coroutine, Iterable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from xknxeditor.app.canceled_operation import gira_lock_hint
from xknxeditor.app.device import device_label
from xknxeditor.app.device_info import (
    application_of_id,
    application_program_label,
    same_application,
    serial_from_project,
    serial_text,
    serial_to_project,
)
from xknxeditor.app.error_text import error_text
from xknxeditor.app.i18n import in_english
from xknxeditor.app.memory_read import MemoryReadRequest, MemoryReadResult
from xknxeditor.app.plugins.base import Logger, PluginAPI
from xknxeditor.app.plugins.connection.service import refusals_shown
from xknxeditor.app.plugins.project.abb_ibus.strings import S as IBUS
from xknxeditor.app.plugins.project.button_runner import ButtonOutcome, ButtonRunner
from xknxeditor.app.plugins.project.compare_match import (
    compare_mismatch,
    matching_devices,
)
from xknxeditor.app.plugins.project.device_info_view import device_info_sections
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.online_runner import OnlineButtonRunner
from xknxeditor.app.plugins.project.operation_text import (
    CONFIRMED_RESTART,
    reset_presets,
    scope_label,
)
from xknxeditor.app.plugins.project.problem_report import (
    ProblemReport,
    problem_report,
    report_fields,
)
from xknxeditor.app.plugins.project.program_queue import (
    BusAction,
    DownloadTarget,
    OperationState,
    ProgramQueue,
    QueueItem,
    ScriptRun,
    TestView,
)
from xknxeditor.app.plugins.project.space_text import device_place
from xknxeditor.proj import ProjectWriteError

if TYPE_CHECKING:
    from concurrent.futures import Future
    from pathlib import Path

    from xknx.telegram import IndividualAddress

    from xknxeditor.app.device import Device, UnloadedDevice
    from xknxeditor.app.device_info import DeviceInfo
    from xknxeditor.app.identifying import Gateway, OnMainThread
    from xknxeditor.app.plugins.project.download_error_text import DeviceText
    from xknxeditor.app.plugins.project.preflight_names import TestedProject
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.app.programming_led import Led
    from xknxeditor.download.errors import SerialNumberTakenOver
    from xknxeditor.download.image import GroupCommunication
    from xknxeditor.download.ip_secure import IpSecureConfig
    from xknxeditor.download.scope import DownloadScope
    from xknxeditor.prod import Application
    from xknxeditor.prod.parser_v2.ui import UiButton
    from xknxeditor.proj.core.service import SpaceInfo
    from xknxeditor.recover import AppId
    from xknxeditor.vendor.siemens_generic import GenericView


logger = logging.getLogger(__name__)


# Bus operations the programming queue starts and shows as its own entries.
_QUEUED_OPERATIONS = frozenset(
    {
        "script",
        "program",
        "device_info",
        "test",
        "restart",
        "reset",
        "programming_mode_on",
        "programming_mode_off",
        "dali",
        "gira_dali",
        "siemens_dali",
        "abb_ibus",
        "siemens_dca",
        "mdt_symbols",
        "mdt_firmware",
    }
)


def _no_response_hint(item: QueueItem, hint: str | None) -> str | None:
    """``hint``, and that a device addressed without a key may be secured."""
    if not item.without_key:
        return hint
    return f"{hint} {S.NO_RESPONSE_SECURE_HINT}" if hint else S.NO_RESPONSE_SECURE_HINT


def _unqueued(operation: tuple[str, str] | None) -> tuple[str, str] | None:
    """The running bus operation when the queue has no entry for it (a restart, a scan …)."""
    if operation is None or operation[0] in _QUEUED_OPERATIONS:
        return None
    return operation


def _path_names(path: "Path | None") -> list[str]:
    """A project file as an error message can name it."""
    return [] if path is None else [str(path), path.name, path.stem]


def _project_name(project: "ProjectService") -> list[str]:
    info = project.get_project_metadata()
    return [] if info is None else [info.name]


def _space_names(spaces: "Iterable[SpaceInfo]") -> list[str]:
    """The names and numbers given to the building parts, as an error message can name them."""
    return [
        text
        for space in spaces
        for text in (space.name, space.number, *_space_names(space.children))
        if text
    ]


def _action_text(
    kind: str, writes: bool, options: dict[str, Any], dali_channels: int
) -> str:
    """What the bus operation ``kind`` of :meth:`OperationsService.enqueue_action` does, in the
    current language; ``options["text"]`` stays as the caller gave it."""
    # The button that started it, without the "…" of one that asks first.
    button = options.get("text", "").removesuffix("…")
    match kind:
        case "restart":
            return S.BTN_RESTART_DEVICE
        case "programming_mode_on":
            return S.BTN_PROGRAMMING_LED_ON
        case "programming_mode_off":
            return S.BTN_PROGRAMMING_LED_OFF
        case "reset":
            erase_code: int = options["erase_code"]
            reset = next(
                (label for label, code in reset_presets() if code == erase_code),
                str(erase_code),
            )
            return f"{S.RESET_POPUP_TITLE} ({reset})"
        case "dali":
            text = f"{S.EDITOR_TAB_DALI}: {button}"
            if dali_channels > 1:
                n = options.get("channel", 0) + 1
                text += f" ({S.DALI_CHANNEL_N.format(n=n)})"
            return text
        case "gira_dali":
            return f"{S.EDITOR_TAB_GIRA_DALI}: {button}"
        case "siemens_dali":
            return f"{S.EDITOR_TAB_SIEMENS_DALI}: {button}"
        case "abb_ibus":
            return f"{IBUS.TAB}: {button}"
        case "siemens_dca":
            return S.PLUGIN_PARAMS_PROGRAM_DCA
        case "mdt_firmware":
            return S.MDT_FIRMWARE_READ
        case "read_mdt_symbols":
            return S.MDT_READ_SYMBOLS
        case "mdt_symbols":
            if options.get("synchronize"):
                return S.MDT_SYNCHRONIZE_SYMBOLS
            return S.MDT_PROGRAM_SYMBOLS if writes else S.MDT_COMPARE_SYMBOLS
        case _:
            return S.MEMORY_READ


class OperationsService:
    """Serialise operations on the bus. Only synchronous tests omit the main thread executor."""

    # The plug-in comparison uses the same cached view as the editor.
    comparison_view: Callable[["Device"], "GenericView | None"] | None = None
    ask_certificate: Callable[["Device", QueueItem], None] | None = None
    on_eval_done: (
        Callable[
            [
                str,
                str,
                set[int],
                Mapping[int, int],
                "Future[Any]",
                bool,
                Callable[[], bool],
                "TestedProject",
            ],
            None,
        ]
        | None
    ) = None

    def __init__(self, api: PluginAPI) -> None:
        self._api = api
        # What waits for the project (see _when_project_free).
        self._waiting: deque[Callable[[], None]] = deque()
        self.button_runner = ButtonRunner(api.project, Logger(api.log, "project"))
        self._generic_memory_items: dict[
            int, tuple[tuple[int, str, str | None], QueueItem]
        ] = {}
        self.generic_memory_revision = 0
        self._online_runner = OnlineButtonRunner(
            api.project,
            api.connection,
            self._when_project_free,
            Logger(api.log, "project"),
        )
        self.program_queue = ProgramQueue(
            is_busy=lambda: api.connection.busy_for_queue(self._resume_queue),
            start=self._start_program,
            io_lock=api.project.io_lock,
            report_fields=self._report_fields,
            private_names=self._private_names,
            cancel=api.connection.cancel_operation,
            generation=lambda: api.project.download_generation,
            refused=api.tell_refused,
            running_script=self.button_runner.running_on,
            submit=api.main_thread.submit if api.main_thread is not None else None,
            connection=self._connection_label,
            on_finished=self._on_operation_finished,
            describe_error=self._describe_error,
            error_text=self._error_text,
        )
        api.project.set_programming_guard(
            lambda node: self.program_queue.programming(node),
            api.tell_refused,
            certificate=lambda serial, unknown: self.program_queue.certificate_conflict(
                serial, unknown
            ),
        )
        api.project.subscribe("closing", self._on_project_closing)
        led = api.connection.programming_led
        led.on_expired = lambda: self._on_main_thread(self._programming_led_due)
        led.on_unconfirmed = self._programming_led_unconfirmed
        api.connection.add_connected_listener(
            lambda: self._on_main_thread(self._programming_led_connected)
        )
        api.connection.add_link_state_listener(
            lambda up: self._programming_led_reachable() if up else None
        )
        api.queue_program = self.enqueue_program
        api.queue_action = self.enqueue_action
        api.cancel_operation = self.cancel

    def _connection_label(self, item: QueueItem) -> str | None:
        """The connection ``item`` runs on; the item keeps whether the user typed its name."""
        connection = self._api.connection
        item.typed_address = connection.typed_address
        return connection.connection_label(with_address=item.script is None)

    def problem_report(self, item: QueueItem) -> ProblemReport:
        """The failed ``item`` as a bug report: the link to the filled in form and its log."""
        fields = item.report_fields
        if fields is None:
            fields = self._report_fields(item)
        return problem_report(item, fields, self._api.log)

    def _report_fields(self, item: QueueItem) -> dict[str, str]:
        """The bug report's fields for the failed ``item``. What cannot be read stays empty: the
        operation ends all the same."""
        return report_fields(
            item,
            devices=self._read_for_report(lambda: self._report_device(item), ""),
            # Also those of the project it started in: another one can be open by now.
            names=[*item.private_names, *self._private_names(item)],
        )

    def _read_for_report[T](self, read: Callable[[], T], unknown: T) -> T:
        try:
            return read()
        except Exception as exc:
            self._api.log.debug(
                "report of an operation: project not read",
                plugin="project",
                error=str(exc),
            )
            return unknown

    def device_of(
        self, item: QueueItem
    ) -> "tuple[Device | UnloadedDevice | None, str]":
        """The device ``item`` works on, with product data or without, else why the open project
        has none. By its id, as its address may be another device's by now. So may the id, once the
        device was deleted. Without a reason while another task holds the project, as nothing is
        known then."""
        project = self._api.project
        if item.bus_operation is not None or not item.node_id:
            return None, S.OPERATION_NOT_ON_A_DEVICE
        with project.reading() as real:
            if item.generation != project.download_generation:
                return None, S.OPERATION_OF_EARLIER_PROJECT
            if not real:
                return None, ""
            added = project.devices_added().get(item.node_id)
            if added is None or added <= item.requested_at:
                for device in self._all_devices():
                    if device.node_id == item.node_id:
                        return device, ""
        return None, S.OPERATION_DEVICE_DELETED

    def _report_device(self, item: QueueItem) -> str:
        """The product of ``item``'s device ("MDT Dimmer, AKD-0401.02, M-0083_A-…"), as far as it
        is known."""
        project = self._api.project
        # The node id of an operation of another project is another device in this one.
        if item.bus_operation is not None or (
            item.generation != project.download_generation
        ):
            return ""
        parts: list[str] = []
        product = project.get_device_info(item.node_id)
        if product is not None:
            name = f"{product.manufacturer_name} {product.product_name}".strip()
            parts += [name, product.order_number]
        device = project.find_device_by_node_id(item.node_id)
        if device is not None and device.app is not None:
            parts.append(device.app.id)
        return ", ".join(part for part in parts if part)

    def _private_names(self, item: QueueItem) -> list[str]:
        """The names a report on ``item`` leaves out: those of the open project, with its path,
        and of its devices, as an error message can name another one."""
        project = self._api.project
        return [
            *self._read_for_report(lambda: _path_names(project.path), []),
            *self._read_for_report(lambda: _path_names(project.working_path), []),
            *self._read_for_report(lambda: _project_name(project), []),
            *self._read_for_report(lambda: self._device_names(item), [item.name]),
            *self._read_for_report(lambda: _space_names(project.get_space_tree()), []),
        ]

    def _device_names(self, item: QueueItem) -> list[str]:
        """The names given to the project's devices and to ``item``'s. A device named as its
        product is left out: the report has the product."""
        devices = self._all_devices()
        names = [d.name for d in devices if d.name != d.product_name]
        products = {d.node_id: d.product_name for d in devices}
        if item.name != products.get(item.node_id):
            names.append(item.name)
        return names

    def cancel(self, item: QueueItem) -> None:
        self.program_queue.cancel_item(item)

    def press_button(
        self, device: "Device", button: "UiButton", *, origin: str | None = None
    ) -> "Future[ButtonOutcome] | QueueItem | None":
        """Press ``button`` of ``device`` as a click in the parameter view does (``origin``: who
        pressed it when not the editor's own UI, e.g. an MCP client). An offline handler runs
        right away: returns a future resolved with its outcome, or None when it could not start
        (another handler runs). An online handler is queued as a "Parameter Script" operation:
        returns its queue item, whose ``ended`` future resolves once it has ended."""
        from concurrent.futures import Future

        if button.online is not None:
            return self.enqueue_button(device, button, origin=origin)
        self._log_button(button, origin)
        if reason := self._api.project.programming_conflict(device.node_id):
            if origin is not None:
                raise ValueError(reason)
            self._api.tell_refused(reason)
            return None
        outcome: Future[ButtonOutcome] = Future()
        started = self.button_runner.start(device, button, ended=outcome)
        return outcome if started else None

    def _log_button(self, button: "UiButton", origin: str | None) -> None:
        self._api.log.info(
            "button clicked",
            plugin="project",
            button=button.id,
            handler=button.handler,
            origin=origin,
        )

    def enqueue_button(
        self, device: "Device", button: "UiButton", *, origin: str | None = None
    ) -> QueueItem:
        """Queue an online parameter script, with a completion future for external callers."""
        from concurrent.futures import Future

        self._log_button(button, origin)
        item = QueueItem(
            node_id=device.node_id,
            address=device.individual_address or "",
            name=device.name,
            scope=None,
            script=ScriptRun(button),
            download_target=DownloadTarget.capture(self._api.project, device),
            origin=origin,
            ended=Future() if origin is not None else None,
        )
        self.program_queue.enqueue(item)
        return item

    def button_state(
        self, device: "Device", button: "UiButton"
    ) -> tuple[bool, str | None]:
        """Whether ``button`` of ``device`` can be pressed, and the reason when not."""
        if device.script_running:
            return False, S.BUTTON_DEVICE_BUSY
        if button.online is not None:
            info = self._api.project.get_device_info(device.node_id)
            if info is None or not info.individual_address_loaded:
                return False, S.BUTTON_NEEDS_ADDRESS_LOADED
        return True, None

    def enqueue_action(
        self,
        node_id: int,
        kind: str,
        *,
        origin: str | None = None,
        writes: bool = False,
        ended: Callable[[], None] | None = None,
        **options: Any,
    ) -> QueueItem | None:
        """Queue a bus operation on the device other than a download, a test, a device info
        readout or a parameter script, as the Operations panel shows it:

        - ``"restart"``: a basic restart;
        - ``"reset"``: a master reset with ``erase_code``;
        - ``"programming_mode_on"``: its programming LED on, see :mod:`xknxeditor.app.programming_led`;
          raises ValueError when the device is not at ``address`` (when given);
        - ``"programming_mode_off"``: that LED off again, whichever device has it on;
        - ``"dali"``: the DALI run ``op`` (a coroutine of the commissioner) on ``channel``, named
          ``text`` (what the user started, e.g. "Scan");
        - ``"siemens_dali"``: the Siemens DALI run ``op``, named ``text``;
        - ``"abb_ibus"``: the ABB i-bus Tool device run ``op``, named ``text``;
        - ``"siemens_dca"``: programming the DALI device data ``data``;
        - ``"read_memory"``: reading the preview range ``request``;
        - ``"read_plugin_memory"``: reading parameter memory for comparison.

        ``origin`` names who started it when not the editor's own UI (an MCP client);
        ``ended`` is called on the UI thread once it has ended, also when it never ran. Returns
        the item, whose ``ended`` future resolves once it has ended (its ``result`` is the
        operation's), or None for a device not in the project."""
        from concurrent.futures import Future

        if kind == "programming_mode_off":
            return self.queue_programming_led_off(origin=origin)
        device = self._api.project.find_device_by_node_id(node_id)
        if device is None:
            return None
        if kind == "programming_mode_on" and device.individual_address != options.get(
            "address", device.individual_address
        ):
            raise ValueError(S.DEVICE_CHANGED)
        conn = self._api.connection
        start: Callable[[Device], Future[Any] | None]
        finish: Callable[[Any], Any] | None = None
        target = None
        match kind:
            case "restart":
                start = conn.restart_device
            case "reset":
                erase_code: int = options["erase_code"]
                start = functools.partial(
                    self._start_master_reset, erase_code=erase_code
                )
            case "programming_mode_on":
                start = conn.switch_programming_led_on
            case "dali":
                channel: int = options.get("channel", 0)
                op = options["op"]
                start = functools.partial(
                    conn.run_dali,
                    op=op,
                    channel=channel,
                    writes=writes,
                )
            case "gira_dali":
                start = functools.partial(
                    conn.run_gira_dali,
                    op=options["op"],
                    writes=writes,
                )
            case "siemens_dali":
                start = functools.partial(
                    conn.run_siemens_dali,
                    op=options["op"],
                    writes=writes,
                )
            case "abb_ibus":
                start = functools.partial(
                    conn.run_abb_ibus,
                    op=options["op"],
                    writes=writes,
                )
            case "siemens_dca":
                start = functools.partial(
                    conn.run_siemens_dca_program, blob_xml=options["data"]
                )
            case "mdt_firmware":
                target = self._api.project.prepare_mdt_firmware_read(node_id)
                start = conn.read_mdt_firmware
                finish = functools.partial(
                    self._api.project.apply_mdt_firmware_read, target
                )
            case "read_mdt_symbols":
                target = self._api.project.prepare_mdt_symbol_read(node_id)
                start = conn.read_mdt_symbols
                finish = functools.partial(
                    options.get(
                        "apply_symbols", self._api.project.apply_mdt_symbol_read
                    ),
                    target,
                )
            case "mdt_symbols":
                start = functools.partial(
                    conn.run_mdt_symbols,
                    symbols=options["symbols"],
                    writes=writes,
                    synchronize=options.get("synchronize", False),
                )
            case "read_memory" | "read_plugin_memory":
                start = functools.partial(conn.read_memory, request=options["request"])
            case _:
                raise ValueError(f"unknown bus operation {kind!r}")
        channels = self.dali_channel_count(device) if kind == "dali" else 1
        text = _action_text(kind, writes, options, channels)
        with in_english():
            english = _action_text(kind, writes, options, channels)
        item = QueueItem(
            node_id=device.node_id,
            address=device.individual_address or "",
            name=device.name,
            scope=None,
            origin=origin,
            ended=Future(),
            background=options.get("background", False),
        )
        generation = self._api.project.generation
        app_id = device.app.id if device.app else None

        def begin() -> Future[Any] | None:
            # The device as it is now (the project may have been reloaded meanwhile).
            current = self._api.project.find_device_by_node_id(node_id)
            if current is None:
                return None
            # A restart or reset acts on the device at the address, whatever its application is.
            # Save As (a new generation of the same project) matters to none of the three kinds
            # left out below, as they use nothing opened before it. The queue itself refuses
            # another project.
            if (
                current.individual_address != item.address
                or (
                    kind not in ("restart", "reset")
                    and (current.app.id if current.app else None) != app_id
                )
                or (
                    kind not in ("restart", "reset", "siemens_dca")
                    and self._api.project.generation != generation
                )
            ):
                raise ValueError(S.DEVICE_CHANGED)
            if kind == "read_memory":
                from xknxeditor.app.memory_read import preview_segments

                segments = preview_segments(
                    current, self._api.project.prepared_download(current)
                )
                request = options["request"]
                if (
                    request.segment not in segments
                    or segments[request.segment].request != request
                ):
                    raise ValueError("Memory layout changed while the read was queued")
            elif (
                kind == "read_plugin_memory"
                and self._generic_memory_request(current) != options["request"]
            ):
                raise ValueError("Memory layout changed while the read was queued")
            elif kind == "mdt_symbols":
                symbols = self._api.project.mdt_symbol_payload(
                    node_id, include_defaults=options.get("include_defaults", False)
                )
                if symbols != options["symbols"]:
                    raise ValueError("Symbols changed while the operation was queued")
            elif (
                kind == "read_mdt_symbols"
                and self._api.project.prepare_mdt_symbol_read(node_id) != target
            ):
                raise ValueError("Symbols changed while the operation was queued")
            future = start(current)
            if future is None and conn.xknx is None:
                item.message = conn.no_connection_reason() or S.SCRIPT_NOT_CONNECTED
            return future

        def start_action() -> Future[Any] | None:
            try:
                return begin()
            except Exception as exc:
                failed: Future[Any] = Future()
                failed.set_exception(exc)
                return failed

        item.action = BusAction(
            kind,
            text,
            start_action
            if kind
            in (
                "read_memory",
                "read_plugin_memory",
                "dali",
                "gira_dali",
                "siemens_dali",
                "abb_ibus",
                "mdt_symbols",
                "read_mdt_symbols",
                "mdt_firmware",
            )
            else begin,
            finish=finish,
            ended=ended,
            writes=kind in {"restart", "reset", "siemens_dca"}
            or writes
            or options.get("synchronize", False),
            english=english,
            erase_code=options["erase_code"] if kind == "reset" else None,
        )
        self.program_queue.enqueue(item)
        return item

    def queue_programming_led_off(
        self, *, origin: str | None = None
    ) -> QueueItem | None:
        """Queue switching the programming LED off that the editor switched on; None when none is
        on. The device is the noted one, whatever became of it in the project since."""
        from concurrent.futures import Future

        conn = self._api.connection
        led = conn.programming_led.led
        if led is None:
            return None
        for item in self.program_queue.active:
            if (
                item.origin == origin
                and item.action is not None
                and item.action.kind == "programming_mode_off"
            ):
                return item
        text = S.BTN_PROGRAMMING_LED_OFF
        with in_english():
            english = S.BTN_PROGRAMMING_LED_OFF

        def start() -> Future[Any] | None:
            if conn.programming_led.led is None:
                # A download that ran before has switched it off.
                off: Future[Any] = Future()
                off.set_result(None)
                return off
            return conn.switch_programming_led_off()

        item = QueueItem(
            node_id=led.node_id or 0,
            address=led.address,
            name=led.name,
            scope=None,
            origin=origin,
            ended=Future(),
        )
        # Not ``writes``: a download of the device may be queued behind it.
        item.action = BusAction(
            "programming_mode_off",
            text,
            start,
            english=english,
        )
        self.program_queue.enqueue(item)
        return item

    def _on_main_thread(self, fn: Callable[[], None]) -> None:
        main_thread = self._api.main_thread
        if main_thread is None:
            fn()
        else:
            main_thread.submit(fn)

    def _when_project_free(self, fn: Callable[[], None]) -> None:
        """Run ``fn``, which stores what came from the bus, on the main thread while no other
        thread holds the project: at once, or in a later frame (:meth:`tick`), in the order asked
        for. Its reads would get placeholders meanwhile and the value be lost, and the window
        cannot wait: an import may hold the project for minutes."""
        if self._api.main_thread is None:
            with self._api.project.io_lock:
                fn()
            return

        def run() -> None:
            self._waiting.append(fn)
            self._run_waiting()

        self._api.main_thread.submit(run)

    def _run_waiting(self) -> None:
        if not self._waiting:
            return
        lock = self._api.project.io_lock
        while self._waiting and lock.acquire(blocking=False):
            try:
                self._waiting.popleft()()
            except Exception as error:
                not_saved = self._api.not_saved
                if isinstance(error, ProjectWriteError) and not_saved is not None:
                    not_saved(error)
                else:
                    logger.exception(
                        "a value from the bus was not stored",
                        extra={"error": error_text(error)},
                    )
            finally:
                lock.release()

    def _programming_led_unconfirmed(self, led: "Led") -> None:
        """Tell the user, and the log at once: the editor may be about to end."""
        text = S.PROGRAMMING_LED_UNCONFIRMED.format(device=led.label)
        self._api.log.warning(
            "the programming LED could not be switched off, it may still be on",
            plugin="project",
            address=led.address,
            device=led.name,
            told=text,
        )
        self._on_main_thread(lambda: self._api.tell_refused(text))

    def _programming_led_due(self) -> None:
        """The programming LED was on for its time, or its device can be reached again: switch it
        off."""
        conn = self._api.connection
        led = conn.programming_led.led
        if led is None:
            return
        if conn.can_switch_programming_led():
            conn.expire_programming_led()
        elif not led.unconfirmed:
            conn.programming_led.give_up()

    def _programming_led_connected(self) -> None:
        # Not before the operation the connection was opened for: that would find the bus taken.
        # A download switches the LED off itself.
        if not self._api.connection.connected_for_operations():
            self._programming_led_reachable()

    def _programming_led_reachable(self) -> None:
        led = self._api.connection.programming_led.led
        if led is not None and led.unconfirmed:
            self._on_main_thread(self._programming_led_due)

    def queue_memory_read(
        self, node_id: int, segment: str, *, origin: str | None = None
    ) -> QueueItem:
        """Queue the same selected memory range for the GUI and MCP."""
        from xknxeditor.app.memory_read import preview_segments

        device = self._api.project.find_device_by_node_id(node_id)
        if device is None or not device.individual_address:
            raise ValueError("Device has no individual address")
        segments = preview_segments(device, self._api.project.prepared_download(device))
        if segment not in segments:
            raise ValueError(f"Unknown memory segment {segment}")
        item = self.enqueue_action(
            node_id, "read_memory", request=segments[segment].request, origin=origin
        )
        assert item is not None
        return item

    def _start_master_reset(
        self, device: "Device", erase_code: int
    ) -> "Future[Any] | None":
        """Send the master reset. The project records what it took from the device; a factory
        reset with its address (erase code 2) also gives a secure device its FDSK back."""
        self._api.project.require_unchanged()
        # Save As goes on with the same project.
        generation = self._api.project.download_generation
        future = self._api.connection.master_reset_device(
            device,
            erase_code,
            project_serial_number=self.project_serial(device.node_id),
        )
        if future is None:
            return None

        def done(f: "Future[Any]") -> None:
            if f.cancelled() or f.exception() is not None:
                return
            confirmed: bool = f.result().confirmed

            def apply() -> None:
                if self._api.project.download_generation == generation:
                    self._api.project.record_master_reset(
                        device, erase_code, confirmed=confirmed
                    )

            self._when_project_free(apply)

        future.add_done_callback(done)
        return future

    def dali_channel_count(self, device: "Device") -> int:
        """How many DALI bus channels this gateway has (1 for a 1x64, 2 for a 2x64)."""
        from xknxeditor.app.programming_dali import dali_channel_count

        info = self._api.project.get_device_info(device.node_id)
        order = getattr(info, "order_number", "") if info is not None else ""
        return dali_channel_count(
            order if isinstance(order, str) else "",
            app_id=device.app.id if device.app is not None else None,
        )

    def _generic_memory_request(self, device: "Device") -> MemoryReadRequest:
        from xknxeditor.app.plugin_providers.siemens_generic import blob, sources
        from xknxeditor.vendor.siemens_generic import parse_settings
        from xknxeditor.vendor.siemens_generic.image import compile_image
        from xknxeditor.vendor.siemens_generic.prepare import validate_profile
        from xknxeditor.vendor.siemens_generic.recover import memory_location

        source = sources(device)
        assert device.app is not None
        validate_profile(device.app, source.description)
        settings = parse_settings(blob(device))
        if settings is None:
            raise ValueError("Siemens configuration is unreadable")
        compile_image(
            source.description, settings, {"DeviceOrderNumber": device.order_number}
        )
        # Where a download writes the parameter memory: relative to the application's
        # segment (object 4) for a relative download.
        location = memory_location(source.description)
        return MemoryReadRequest(
            "plugin_parameters",
            location.address,
            location.length,
            4 if location.relative else None,
        )

    def _generic_memory_owner(self, device: "Device") -> tuple[int, str, str | None]:
        return (
            self._api.project.generation,
            device.individual_address,
            device.app.id if device.app else None,
        )

    def queue_plugin_memory_read(
        self, node_id: int, *, origin: str | None = None
    ) -> QueueItem:
        """Read parameter memory directly for the comparison, without storing a blob."""
        device = self._api.project.find_device_by_node_id(node_id)
        if device is None or not device.individual_address:
            raise ValueError("Device has no individual address")
        operation = self.generic_plugin_memory_operation(device)
        if operation is not None and operation.state in (
            OperationState.WAITING,
            OperationState.RUNNING,
        ):
            raise ValueError("Device memory is already being read")
        request = self._generic_memory_request(device)
        item = self.enqueue_action(
            node_id, "read_plugin_memory", request=request, origin=origin
        )
        assert item is not None
        self._generic_memory_items[node_id] = (self._generic_memory_owner(device), item)
        self.generic_memory_revision += 1
        assert item.ended is not None
        item.ended.add_done_callback(lambda _future: self._generic_memory_changed())
        return item

    def _generic_memory_changed(self) -> None:
        self.generic_memory_revision += 1

    def generic_plugin_memory_operation(self, device: "Device") -> QueueItem | None:
        held = self._generic_memory_items.get(device.node_id)
        if held is None or held[0] != self._generic_memory_owner(device):
            return None
        return held[1]

    def generic_plugin_memory_result(self, device: "Device") -> MemoryReadResult | None:
        item = self.generic_plugin_memory_operation(device)
        if (
            item is not None
            and item.state is OperationState.FINISHED
            and isinstance(item.result, MemoryReadResult)
        ):
            return item.result
        return None

    def enqueue_program(
        self,
        node_id: int,
        scope: "DownloadScope",
        *,
        origin: str,
        without_plugin: bool = False,
        current_address: str | None = None,
        serial_number: bytes | None = None,
        test: bool = False,
    ) -> QueueItem | None:
        """Queue a programming started outside the editor's UI (``origin``, e.g. an MCP client),
        shown in Operations like one started here; ``test`` only tests it (the item's ``result``
        is then the report). Returns the item, whose ``ended`` future resolves once it has ended,
        or None for a device not in the project."""
        from concurrent.futures import Future

        device = self._api.project.find_device_by_node_id(node_id)
        if device is None:
            return None
        if not test:
            self._api.project.prepare_backbone_key()
        parts = self._api.project.download_parts(device.node_id, scope)
        item = QueueItem(
            node_id=device.node_id,
            download_target=DownloadTarget.capture(self._api.project, device),
            address=device.individual_address or "",
            name=device.name,
            scope=parts.scope,
            medium_config=parts.medium_config,
            without_plugin=without_plugin,
            current_address=current_address,
            serial_number=serial_number,
            test=test,
            origin=origin,
            ended=Future(),
        )
        self.program_queue.enqueue(item)
        return item

    def project_serial(self, node_id: int) -> bytes | None:
        info = self._api.project.get_device_info(node_id)
        return serial_from_project(info.serial_number) if info is not None else None

    def _device_with_serial(
        self, node_id: int, serial: bytes
    ) -> "Device | UnloadedDevice | None":
        """Another project device than ``node_id`` that already has ``serial``, also one without
        product data."""
        project = self._api.project
        for other in (*project.devices, *project.unloaded_devices):
            if (
                other.node_id != node_id
                and self.project_serial(other.node_id) == serial
            ):
                return other
        return None

    def serial_owner(self, node_id: int, serial: bytes) -> str | None:
        """Another project device than ``node_id`` that already has ``serial``, as
        ``address name``."""
        other = self._device_with_serial(node_id, serial)
        if other is None:
            return None
        return f"{other.individual_address or '-'} {other.name}".strip()

    def address_serial_owner(self, node_id: int, serial: bytes) -> str | None:
        """``serial_owner`` for a download that can write the individual address by ``serial``:
        that other device could take the address. None for a serial number that cannot tell
        devices apart, which no download uses for it."""
        from xknxeditor.download.serial_numbers import suspicious_serial_number

        if suspicious_serial_number(serial):
            return None
        return self.serial_owner(node_id, serial)

    def set_serial_number(
        self,
        device: "Device",
        serial: bytes | None,
        *,
        taken_over: bool = False,
        has_address: bool = False,
        same_device: bool = False,
    ) -> None:
        """``taken_over``: the serial number of another device, which is to become this one of the
        project and, unless it ``has_address``, does not have its individual address yet. The
        ``same_device`` was reached with the key the project has for it, and keeps it."""
        self._api.project.set_device_commissioning(
            device.node_id,
            serial_number=serial_to_project(serial) if serial else "",
            individual_address_loaded=False if taken_over and not has_address else None,
            from_device=taken_over,
            same_device=same_device,
        )

    def queue_device_info(
        self,
        node_id: int,
        group_communication: bool,
        *,
        origin: str | None = None,
        stores_serial_number: bool = True,
    ) -> QueueItem | None:
        """Queue a device info readout, with ``group_communication`` also of its tables;
        ``stores_serial_number``: the one read may be stored in the project;
        ``origin`` names who started it when not the editor's own UI (an MCP client). Returns the
        item, whose ``ended`` future resolves once it has ended (its ``details`` hold the
        readout), or None for a device not in the project."""
        from concurrent.futures import Future

        device = self._api.project.find_device_by_node_id(node_id)
        if device is None:
            return None
        item = QueueItem(
            node_id=device.node_id,
            address=device.individual_address or "",
            name=device.name,
            scope=None,
            device_info=group_communication,
            stores_serial_number=stores_serial_number,
            download_target=DownloadTarget.capture(self._api.project, device),
            origin=origin,
            ended=Future(),
        )
        self.program_queue.enqueue(item)
        return item

    def _start_device_info(
        self, item: QueueItem, device: "Device"
    ) -> "Future[Any] | None":
        future = self._api.connection.device_info(
            device,
            group_communication=bool(item.device_info),
            resolve_application=functools.partial(self._resolve_application, device),
            coupler=self._api.project.is_coupler(device.node_id),
        )
        if future is not None:
            item.address = device.individual_address or ""
        elif self._api.connection.xknx is None:
            item.message = (
                self._api.connection.no_connection_reason() or S.SCRIPT_NOT_CONNECTED
            )
        return future

    def _wait_for_button(self, item: QueueItem) -> None:
        item.waiting_for_button = True
        self._resume_queue()

    async def _confirm_full_download(self, item: QueueItem, reason: str) -> bool:
        """Ask in the Operations panel whether to overwrite the device's application."""
        self._api.log.info(
            "full download needs confirmation", plugin="project", reason=reason
        )
        from concurrent.futures import Future

        answer: Future[bool] = Future()
        item.full_download_question = answer
        self._resume_queue()
        try:
            return await asyncio.wrap_future(answer)
        finally:
            item.full_download_question = None

    async def _confirm_forget(self, item: QueueItem, devices: int | None) -> bool:
        """Ask in the Operations panel whether a DALI gateway may forget so many lamps and
        sensors the project does not know, None when it did not tell all."""
        item.devices_to_forget = devices
        try:
            return await self._confirm_full_download(item, "lamps not in the project")
        finally:
            item.devices_to_forget = 0

    async def _confirm_shared_serial_number(self, item: QueueItem, owner: str) -> bool:
        """Ask in the Operations panel whether the address may go to the device with the serial
        number that ``owner``, another device of the project, has too. An MCP client gets it as
        the error instead."""
        if item.origin is not None:
            from xknxeditor.app.programming import DeviceProgrammingError

            raise DeviceProgrammingError(
                S.SERIAL_NUMBER_ALREADY_USED.format(device=owner)
            )
        item.shared_serial_number_owner = owner
        try:
            return await self._confirm_full_download(
                item, "serial number used by another device"
            )
        finally:
            item.shared_serial_number_owner = None

    async def _confirm_serial_number(
        self, item: QueueItem, found: bytes, stored: bytes, *, at_address: bool = False
    ) -> bool:
        """Ask in the Operations panel whether to take over the serial number ``found`` of the
        secured device in programming mode, or of the one ``at_address``, the project having
        ``stored`` for it."""
        self._api.log.info(
            "serial number of the device at the address needs confirmation"
            if at_address
            else "serial number of the device in programming mode needs confirmation",
            plugin="project",
            found=found.hex().upper(),
            stored=stored.hex().upper(),
        )
        from concurrent.futures import Future

        answer: Future[bool] = Future()
        item.serial_number_asked = (found, stored)
        item.serial_number_at_address = at_address
        item.serial_number_owner = None
        item.serial_number_owner_known = False
        item.serial_number_question = answer
        self._resume_queue()
        try:
            return await asyncio.wrap_future(answer)
        finally:
            item.serial_number_question = None

    def _note_owner(self) -> None:
        """Note which other device of the project has the serial number the running operation asks
        about: the addresses of the two are probably swapped. On the UI thread, once the project
        can be read."""
        item = self.program_queue.current
        if (
            item is None
            or item.serial_number_question is None
            or item.serial_number_asked is None
            or item.serial_number_owner_known
            or item.generation != self._api.project.download_generation
        ):
            return
        lock = self._api.project.io_lock
        if not lock.acquire(blocking=False):
            return
        try:
            found, _stored = item.serial_number_asked
            item.serial_number_owner = self.serial_owner(item.node_id, found)
            item.serial_number_owner_known = True
        finally:
            lock.release()

    def _held_by_other(self, item: QueueItem, error: "SerialNumberTakenOver") -> bool:
        """Whether the device at the address is another secured device of the project, which only
        takes that one's Tool Key: a download of ``item`` can't reach it, whatever its serial
        number."""
        if not error.has_address or error.key is not None:
            return False
        other = self._device_with_serial(item.node_id, error.serial_number)
        keys = self._api.project.device_keys(other) if other is not None else None
        return keys is not None and keys.loaded_tool_key is not None

    def _program_again_with(
        self,
        item: QueueItem,
        serial_number: bytes,
        *,
        has_address: bool = False,
        key: bytes | None = None,
    ) -> str:
        """The user wants the serial number of the secured device in programming mode, or of the one
        at the address (``has_address``): record it and queue the download again, one of
        a part as one of the whole application (``scope_after_takeover``). It
        then asks for that device's certificate unless the project has it or the device was
        reached with the Tool Key of the project's device (``key``). Returns what the history says
        about it; when the download cannot start again, nothing is recorded."""
        serial = serial_text(serial_number)
        refused = S.SERIAL_NUMBER_NOT_TAKEN_OVER.format(serial=serial)
        project = self._api.project
        device = (
            project.find_device_by_node_id(item.node_id)
            if item.generation == project.download_generation
            else None
        )
        if device is None or not self._matches_download_target(item, device):
            return f"{S.TAKEOVER_DEVICE_CHANGED} {refused}"
        scope = item.scope_after_takeover
        again = QueueItem(
            node_id=item.node_id,
            download_target=DownloadTarget.capture(project, device),
            address=item.address,
            name=item.name,
            scope=scope,
            medium_config=item.medium_config,
            without_plugin=item.without_plugin,
            current_address=item.current_address,
            serial_number=serial_number if item.serial_number is not None else None,
            # The question named the other device that has it.
            shared_serial_number=True,
            reservation=item.reservation,
            origin=item.origin,
        )
        again.generation = item.generation
        if conflict := self.program_queue.conflict(again):
            return f"{refused} {conflict}"
        keys = self._api.project.device_keys(device) if key is not None else None
        self.set_serial_number(
            device,
            serial_number,
            taken_over=True,
            has_address=has_address,
            # Reached with a key the project's device may hold it is that one. Else a loaded key
            # belongs to the device with the number before.
            same_device=keys is not None and key in keys.held,
        )
        if (
            key is not None
            and keys is not None
            and key in (keys.tool_key, *keys.unconfirmed)
        ):
            self._api.project.set_tool_key_loaded(device, key)
        self._api.log.info(
            "serial number taken over, the download starts again",
            plugin="project",
            device=item.address or item.name,
            scope=getattr(scope, "value", "full"),
            before=getattr(item.scope, "value", "full"),
        )
        self.program_queue.enqueue(again)
        item.followed_by = again.operation_id
        if scope is item.scope:
            return S.SERIAL_NUMBER_TAKEN_OVER.format(serial=serial)
        return S.SERIAL_NUMBER_TAKEN_OVER_LOADS_ALL.format(
            serial=serial, scope=scope_label(scope)
        )

    def _all_devices(self) -> "list[Device | UnloadedDevice]":
        project = self._api.project
        return [*project.devices, *project.unloaded_devices]

    def _error_text(self, error: BaseException) -> str | None:
        # A project that cannot be read must not keep the queue from ending the operation.
        return self.program_error_text(
            error,
            lambda address: self._read_for_report(
                lambda: self._device_text(address), None
            ),
        )

    def _device_text(self, address: "IndividualAddress") -> str | None:
        """The device the project has at ``address``, with its name and the way to its room, for
        somebody who has to find it; None when there is none, or when the running operation is
        of a project that was closed meanwhile."""
        running = self.program_queue.current
        if (
            running is not None
            and running.generation != self._api.project.download_generation
        ):
            return None
        device = next(
            (d for d in self._all_devices() if d.individual_address == str(address)),
            None,
        )
        if device is None:
            return None
        text = f"{address} {device.display_name}".strip()
        place = device_place(self._api.project.get_space_tree(), device.node_id)
        return f"{text} ({place})" if place else text

    @staticmethod
    def program_error_text(
        error: BaseException, device_text: "DeviceText | None" = None
    ) -> str | None:
        """Translated text of the errors the editor explains itself. ``device_text``: see
        :func:`.download_error_text.download_error_text`."""
        from xknxeditor.app.plugins.connection.service import DeviceCertificateRequired
        from xknxeditor.app.plugins.project.download_error_text import (
            download_error_text,
        )
        from xknxeditor.app.programming_led import ProgrammingLedStillOn
        from xknxeditor.download.errors import ProgrammingModeNotSwitchable
        from xknxeditor.vendor.mdt.firmware import NotMdtDevice

        if isinstance(error, NotMdtDevice):
            return S.MDT_FIRMWARE_OTHER_MANUFACTURER
        if isinstance(error, DeviceCertificateRequired):
            return S.DEVICE_CERTIFICATE_REQUIRED
        if isinstance(error, ProgrammingLedStillOn):
            text = (
                S.PROGRAMMING_LED_STILL_ON
                if error.answers
                else S.PROGRAMMING_LED_CHECK_FIRST
            )
            return text.format(device=error.label)
        if isinstance(error, ProgrammingModeNotSwitchable):
            return S.PROGRAMMING_LED_UNKNOWN_TYPE.format(
                address=error.address, mask=error.mask_id
            )
        return download_error_text(error, device_text)

    def _describe_error(self, item: QueueItem, error: BaseException) -> str | None:
        """What to add to the message of a failed operation: what to check, and what it may
        have left behind."""
        if item.action is not None:
            # Not each of them logs its error, and the message shown has no technical details.
            self._api.log.info(
                "operation failed",
                plugin="project",
                kind=item.action.kind,
                address=item.address,
                error=str(error) or type(error).__name__,
            )
        hints = [self._describe_program_error(item, error)]
        if item.action is not None and item.action.kind == "gira_dali":
            hints.append(gira_lock_hint(error))
        return " ".join(hint for hint in hints if hint) or None

    def _describe_program_error(
        self, item: QueueItem, error: BaseException
    ) -> str | None:
        """For a failed device check, the project devices the reported value belongs to; for a
        device that did not respond or is of another type, what to check. A download that found the device's
        certificate missing only once it had connected for it asks for the certificate, as one
        that found it before."""
        from xknx.exceptions import ManagementConnectionTimeout

        from xknxeditor.app.plugins.connection.lost_connection import connection_lost
        from xknxeditor.app.plugins.connection.service import DeviceCertificateRequired
        from xknxeditor.download.errors import AddressInUseError
        from xknxeditor.download.mask_check import IncompatibleMaskVersion
        from xknxeditor.download.scope import DownloadScope
        from xknxeditor.download.timeouts import confirmation_timed_out

        if isinstance(error, DeviceCertificateRequired):
            device = self._api.project.find_device_by_node_id(item.node_id)
            if (
                device is not None
                and item.origin is None
                and self.ask_certificate is not None
            ):
                self.ask_certificate(device, item)
            return None
        if isinstance(error, IncompatibleMaskVersion):
            return S.OTHER_DEVICE_TYPE_HINT
        if connection_lost(error):
            return None
        if confirmation_timed_out(error):
            return S.SLOW_CONNECTION_HINT
        if isinstance(error, ManagementConnectionTimeout):
            # A full download of a new device first writes its address to the one device in
            # programming mode when nothing answers at the address.
            new_device = (
                item.scope is DownloadScope.FULL
                and not item.test
                and item.device_info is None
            )
            return _no_response_hint(
                item,
                S.NO_RESPONSE_NEW_DEVICE_HINT if new_device else S.NO_RESPONSE_HINT,
            )
        if isinstance(error.__cause__, ManagementConnectionTimeout):
            # One that uses the address is there: nothing to check on the way to it.
            there = isinstance(error, AddressInUseError)
            return _no_response_hint(item, None if there else S.NO_RESPONSE_HINT)
        mismatch = compare_mismatch(error)
        if mismatch is None:
            return None
        devices = [d for d in self._api.project.devices if d.node_id != item.node_id]
        matches = matching_devices(mismatch, devices)
        if not matches:
            return None
        names = ", ".join(
            f"{d.display_name} ({d.individual_address or '-'})" for d in matches
        )
        return S.PROGRAM_COMPARE_MATCHES.format(devices=names)

    def _on_operation_finished(self, item: QueueItem, result: Any) -> None:
        from xknxeditor.app.device_info import DeviceInfo
        from xknxeditor.download.download import DownloadResult
        from xknxeditor.download.errors import RestartNotTaken, RestartUnconfirmed
        from xknxeditor.download.master_reset import MasterResetResult

        if (isinstance(result, MasterResetResult) and not result.confirmed) or (
            isinstance(result, DownloadResult) and result.reset_unconfirmed
        ):
            item.unconfirmed = True
            item.message = (
                S.RESTART_NOT_CONFIRMED.format(button=S.BTN_RESTART_DEVICE)
                if item.action is not None
                and item.action.erase_code == CONFIRMED_RESTART
                else S.RESET_NOT_CONFIRMED
            )
            return
        if isinstance(result, RestartUnconfirmed):
            item.unconfirmed = True
            item.message = S.RESTART_NOT_KNOWN
            return
        if isinstance(result, DownloadResult) and result.restart_doubt is not None:
            item.unconfirmed = True
            text = (
                S.DONE_RESTART_NOT_TAKEN
                if isinstance(result.restart_doubt, RestartNotTaken)
                else S.DONE_RESTART_NOT_KNOWN
            )
            item.message = text.format(button=S.BTN_RESTART_DEVICE)
            return
        if item.device_info is None or not isinstance(result, DeviceInfo):
            return
        if item.download_target is None or not item.download_target.matches(
            self._api.project
        ):
            raise ValueError(S.DEVICE_CHANGED)
        from xknxeditor.proj.core.addressing import format_ga

        self._api.log.info(
            "device info",
            plugin="project",
            address=result.individual_address,
            mask=f"{result.mask_version:#06x}"
            if result.mask_version is not None
            else None,
            application_version=result.application.application_version
            if result.application is not None
            else None,
            serial=result.serial_number.hex().upper() if result.serial_number else None,
            group_objects=len(result.group_objects),
        )
        device = self._api.project.find_device_by_node_id(item.node_id)
        serial_note = ""
        if device is not None:
            before = self.project_serial(device.node_id)
            if item.stores_serial_number:
                self._store_read_serial(device, result)
            serial_note = self._serial_note(device, before, result.serial_number)
        app = device.app if device is not None else None
        project_application = application_of_id(app.id) if app is not None else None
        style = self._api.project.group_address_style
        names = self._api.project.group_address_names()

        def group_address(value: int) -> str:
            text = format_ga(value, style)
            name = names.get(value)
            return f"{text}  {name}" if name else text

        item.details = device_info_sections(
            result,
            manufacturers=self._manufacturer_names(),
            application_name=self._application_name(device, result),
            group_address=group_address,
            project_application=project_application,
            project_application_label=application_program_label(
                app.name, project_application.application_version
            )
            if app is not None and project_application is not None
            else "",
            serial_note=serial_note,
            expected=self._api.project.expected_group_addresses(device)
            if device is not None
            else None,
        )

    def _serial_note(
        self, device: "Device", before: bytes | None, read: bytes | None
    ) -> str:
        """How the serial number read differs from the one the project had ``before``; empty when
        it does not, or when one of them cannot tell a device apart."""
        from xknxeditor.download.serial_numbers import suspicious_serial_number

        if before is None or read is None or before == read:
            return ""
        if suspicious_serial_number(before) or suspicious_serial_number(read):
            return ""
        replaced = self.project_serial(device.node_id) == read
        text = (
            S.READOUT_REPLACED_IN_PROJECT
            if replaced
            else S.READOUT_DIFFERS_FROM_PROJECT
        )
        return text.format(value=serial_text(before))

    def _store_read_serial(self, device: "Device", result: "DeviceInfo") -> None:
        """Save the serial number read from the device, when it runs the project device's
        application (so another product at that address is not taken for it) and the serial
        number tells the device apart."""
        from xknxeditor.download.serial_numbers import suspicious_serial_number

        serial = result.serial_number
        if (
            serial is None
            or len(serial) != 6
            or suspicious_serial_number(serial)
            or result.application is None
            or device.app is None
            or not same_application(device.app.id, result.application)
            or self.project_serial(device.node_id) == serial
        ):
            return
        # A device that holds a Tool Key is only read with it: the key is this device's.
        self._api.project.set_device_commissioning(
            device.node_id,
            serial_number=serial_to_project(serial),
            from_device=True,
            same_device=True,
        )

    def _resolve_application(
        self, device: "Device", app_id: "AppId"
    ) -> "Application | None":
        """The application a device reports: the project's when it is the same, else the catalog's."""
        if device.app is not None and same_application(device.app.id, app_id):
            return device.app
        for product in self._api.catalog.find_products_for_application(
            manufacturer_id=app_id.manufacturer_id,
            application_number=app_id.application_number,
            application_version=app_id.application_version,
        ):
            if product.application_id is not None:
                application = self._api.catalog.get_application(product.application_id)
                if application is not None:
                    return application
        return None

    def _manufacturer_names(self) -> dict[str, str]:
        master = self._api.connection.master
        return dict(master.manufacturers) if master is not None else {}

    def _application_name(self, device: "Device | None", info: Any) -> str | None:
        """The name of the application the device reports, from the project or the catalog."""
        from xknxeditor.recover import match_application

        app_id = info.application
        if app_id is None:
            return None
        if (
            device is not None
            and device.app is not None
            and same_application(device.app.id, app_id)
        ):
            return device.app.name
        products = match_application(self._api.catalog, app_id)
        return products[0].name if products else None

    def _matches_download_target(self, item: QueueItem, device: "Device") -> bool:
        return item.address == (
            device.individual_address or ""
        ) and item.download_target == DownloadTarget.capture(self._api.project, device)

    def _start_program(self, item: QueueItem) -> "Future[Any] | None":
        """Start one queued operation (see ``_start_queued``); one the connection refused
        before it started (e.g. a device it can't reach) gets the reason as its message."""
        connection = self._api.connection
        # An older refusal is not this operation's.
        connection.take_refusal(common=True)
        with refusals_shown():  # in the Operations panel
            future = self._start_queued(item)
        if (future is None and (reason := connection.take_refusal()) is not None) or (
            future is None
            and not item.message
            and (reason := connection.take_refusal(common=True)) is not None
        ):
            item.message = reason
        elif (
            future is None
            and not item.message
            and self._api.project.find_device_by_node_id(item.node_id) is None
        ):
            item.message = S.DEVICE_CHANGED
        return future

    def _addressed_without_key(self, device: "Device") -> bool:
        """Whether ``device`` supports KNX Secure, but no key is known that reaches it."""
        return (
            device.app is not None
            and device.app.facts.is_secure_enabled
            and not self._api.connection.has_key(device)
        )

    def _start_queued(self, item: QueueItem) -> "Future[Any] | None":
        """Start one queued programming via the normal single-device path (slot, progress, notice,
        commissioning all handled by ``program_device`` + the commissioning callback). Returns the
        Future, or None if it could not start (not connected / device gone)."""
        if item.script is not None:
            return self._online_runner.start(item)
        if item.action is not None:
            return item.action.start()
        device = self._api.project.find_device_by_node_id(item.node_id)
        if device is None:
            self._api.log.debug(
                "program: cannot start, device gone",
                plugin="project",
                node_id=item.node_id,
            )
            return None
        if not self._matches_download_target(item, device):
            item.message = S.DEVICE_CHANGED
            return None
        item.without_key = self._addressed_without_key(device)
        if item.device_info is not None:
            return self._start_device_info(item, device)
        if item.scope is None:
            return None
        from xknxeditor.download.scope import DownloadScope, PartialDownload

        if item.scope is DownloadScope.PARTIAL:
            parts = self._api.project.download_parts(item.node_id, item.scope)
            item.scope, item.medium_config = parts.scope, parts.medium_config
            if item.scope is not DownloadScope.FULL:
                item.read_serial = None
        if item.test:
            return self._start_test(item, device)
        self._api.project.require_unchanged()
        if item.read_serial:
            item.serial_number = self.project_serial(item.node_id)
            if item.read_serial == "required" and item.serial_number is None:
                item.message = S.DEVICE_CHANGED
                return None
        owner = (
            self.address_serial_owner(item.node_id, item.serial_number)
            if item.serial_number is not None and not item.shared_serial_number
            else None
        )
        # A full download only needs the serial number when no device answers at the address.
        if owner is not None and item.scope is DownloadScope.INDIVIDUAL_ADDRESS:
            item.message = S.SERIAL_NUMBER_ALREADY_USED.format(device=owner)
            return None
        from xknxeditor.app.plugins.connection.service import DeviceCertificateRequired
        from xknxeditor.proj import ProjectPasswordRequired

        try:
            tool_key = self._api.project.download_tool_key(device)
        except ProjectPasswordRequired:
            item.message = S.SECURE_DOWNLOAD_PASSWORD_REQUIRED
            return None
        item.without_key = item.without_key and tool_key is None
        parts = PartialDownload(item.scope, item.medium_config)
        ip_secure = self._api.project.download_ip_secure(
            device, parts, self._api.connection.keyring
        )
        communication = self._group_communication_for(device)
        try:
            future = self._api.connection.program_device(
                device,
                parts.scope,
                communication,
                without_plugin=item.without_plugin,
                current_address=item.current_address,
                waiting=functools.partial(self._wait_for_button, item),
                serial_number=item.serial_number,
                confirm_full_download=functools.partial(
                    self._confirm_full_download, item
                ),
                ip_config=self._api.project.download_ip_config(device, parts),
                tool_key=tool_key,
                ip_secure=ip_secure,
                disable_security=self._api.project.download_disables_security(device),
                routing_blocking=self._api.project.download_routing_blocking(device),
                # An unload of everything from the editor waits for the user's programming
                # mode; over MCP it writes the address by serial number or switches it on.
                in_programming_mode=item.origin is None,
                confirm_serial_number=functools.partial(
                    self._confirm_serial_number, item
                ),
                project_serial_number=self.project_serial(item.node_id),
                confirm_shared_serial_number=functools.partial(
                    self._confirm_shared_serial_number, item, owner
                )
                if owner is not None
                else None,
                confirm_other_device=functools.partial(
                    self._confirm_serial_number, item, at_address=True
                ),
                confirm_forget=functools.partial(self._confirm_forget, item),
            )
        except DeviceCertificateRequired:
            item.message = S.DEVICE_CERTIFICATE_REQUIRED
            # The caller of an operation started elsewhere gets the message instead of a dialog.
            if item.origin is None and self.ask_certificate is not None:
                self.ask_certificate(device, item)
            return None
        if future is None:
            from xknxeditor.app.device_plugins import (
                PluginConfirmation,
                download_needs_plugin_confirmation,
                plugin_confirmation,
            )

            if (
                download_needs_plugin_confirmation(device)
                and not item.without_plugin
                # Then that is the reason, and the connection tells it.
                and not self._api.connection.writes_blocked()
            ):
                self._api.connection.take_refusal()  # said in more detail
                item.message = {
                    PluginConfirmation.HARDWARE: S.PLUGIN_DOWNLOAD_REQUIRED,
                    PluginConfirmation.CONFIGURATION: S.PLUGIN_DOWNLOAD_OVERWRITES,
                    PluginConfirmation.INCOMPLETE: S.PLUGIN_DOWNLOAD_INCOMPLETE,
                }[plugin_confirmation(device)]
            elif self._api.connection.xknx is None:
                item.message = (
                    self._api.connection.no_connection_reason()
                    or S.SCRIPT_NOT_CONNECTED
                )
            self._api.log.debug(
                "program: cannot start, not connected",
                plugin="project",
                device=item.address or item.name,
            )
            return None
        # Record the address actually dispatched. It may have changed while waiting.
        item.address = device.individual_address or ""
        self._api.log.debug(
            "program: started",
            plugin="project",
            device=item.address or item.name,
            scope=getattr(item.scope, "value", "full"),
        )
        # On success, record what was loaded (per-device "loaded" ticks + last download) so the
        # cockpit and a re-export reflect the device's commissioning state. ProgramQueue
        # invokes this on the UI thread before releasing the slot or resolving the caller.
        node_id = item.node_id
        scope_value = getattr(item.scope, "value", "full")

        def _on_done(f: "Future[Any]") -> None:
            from xknxeditor.download.errors import (
                PartialDownloadError,
                SerialNumberTakenOver,
            )
            from xknxeditor.download.partial import (
                GroupTablesNotLoaded,
                ProgramNotLoaded,
            )

            error = None if f.cancelled() else f.exception()
            # Canceled right after the answer: nothing was written, and nothing starts again.
            if isinstance(error, SerialNumberTakenOver) and not item.canceled_by_user:
                if (
                    item.generation == self._api.project.download_generation
                    and self._held_by_other(item, error)
                ):
                    item.message = S.SERIAL_NUMBER_ALREADY_USED.format(
                        device=self.serial_owner(item.node_id, error.serial_number)
                    )
                else:
                    item.message = self._program_again_with(
                        item,
                        error.serial_number,
                        has_address=error.has_address,
                        key=error.key,
                    )
            if isinstance(error, PartialDownloadError):
                self._record_interrupted(
                    item,
                    scope_value,
                    tool_key=tool_key,
                    tool_key_loaded=error.tool_key_loaded,
                    tool_key_sent=error.tool_key_sent,
                )
            # Not for its base class DifferentProgramLoaded: the next partial download would
            # overwrite another application.
            if isinstance(error, GroupTablesNotLoaded | ProgramNotLoaded):
                target = item.download_target
                if target is not None and target.matches(self._api.project):
                    self._api.project.record_application_not_loaded(item.node_id)
            if f.cancelled() or error is not None:
                self._drop_running_download(item)
                self._api.log.debug(
                    "program: finished without commissioning record",
                    plugin="project",
                    device=item.address or item.name,
                    cancelled=f.cancelled(),
                    error=str(error) if error else None,
                )
                return
            self._api.log.debug(
                "program: succeeded", plugin="project", device=item.address or item.name
            )
            result = f.result()
            self._record_commissioning(
                node_id,
                scope_value,
                # the serial number read from the device the address went to (also over another
                # one stored for it)
                result
                if isinstance(result, bytes)
                else getattr(result, "serial_number", None),
                getattr(result, "mac_address", None),
                target=item.download_target,
                result=result,
                tool_key=tool_key,
                ip_secure=ip_secure,
                medium_config=parts.medium_config,
                # The one written: links may have changed during the download.
                filter_table=communication.filter_table if communication else None,
            )
            # Last: when the end could not be recorded, the project learns on its next opening
            # that what the device holds is not known.
            self._drop_running_download(item)

        item.finish_download = _on_done
        self._api.project.note_running_download(
            node_id, scope_value, medium_config=parts.medium_config
        )
        return future

    def _resume_queue(self) -> None:
        """Wake the main thread when the bus becomes free or a download needs input."""
        if self._api.main_thread is not None:
            self._api.main_thread.submit(self.tick)

    def tick(self) -> None:
        self._run_waiting()
        self.program_queue.tick()
        self._note_owner()
        # A bus operation the queue had no entry for (a recovery, a scan …) goes to its history
        # once it has ended.
        for ended in self._api.connection.take_ended_operations():
            if _unqueued((ended.kind, ended.address)) is not None:
                self.program_queue.record_bus_operation(ended)
        self.program_queue.notify_changes(self._api.connection)

    def unqueued_bus_operation(self) -> tuple[str, str] | None:
        """The running bus operation the queue has no entry for (a restart, a scan …), as
        kind and address; the Operations panel shows it above the queue."""
        return _unqueued(self._api.connection.busy_operation)

    def _record_commissioning(
        self,
        node_id: int,
        scope_value: str,
        serial: bytes | None = None,
        mac_address: bytes | None = None,
        *,
        target: DownloadTarget | None,
        result: object = None,
        tool_key: bytes | None = None,
        ip_secure: "IpSecureConfig | None" = None,
        medium_config: bool = False,
        filter_table: bytes | None = None,
    ) -> None:
        if target is None or not target.matches(self._api.project):
            raise ValueError(S.DOWNLOAD_NOT_RECORDED)
        device = self._api.project.find_device_by_node_id(node_id)
        try:
            self._api.project.record_download(
                node_id,
                scope_value,
                serial,
                mac_address,
                medium_config=medium_config,
                result=result,
                filter_table=filter_table,
            )
        finally:
            # After it, as the keys go with the serial number it records. Also when it is refused
            # because another editor has changed the project: without the Tool Key it uses, the
            # device could not be reached any more.
            if result is not None and device is not None:
                self._api.project.record_secure_download(device, result, tool_key)
        # IP Secure settings are only written over a secured connection.
        if (
            device is not None
            and ip_secure is not None
            and getattr(result, "secured", False)
        ):
            self._api.project.record_ip_secure_download(device, ip_secure)
        if scope_value not in ("unload", "unload_all"):
            self._find_ip_after_download(node_id)

    def _record_interrupted(
        self,
        item: QueueItem,
        scope_value: str,
        *,
        tool_key: bytes | None = None,
        tool_key_loaded: bool = False,
        tool_key_sent: bool = False,
    ) -> None:
        """Record that the download ``item`` ended after it had begun to write the device; not
        when the device is no longer the one it was started for."""
        target = item.download_target
        if target is None or not target.matches(self._api.project):
            return
        self._api.project.record_interrupted_download(
            item.node_id,
            scope_value,
            medium_config=item.medium_config,
            tool_key=tool_key,
            tool_key_loaded=tool_key_loaded,
            tool_key_sent=tool_key_sent,
        )

    def _drop_running_download(self, item: QueueItem) -> None:
        """The project no longer has to know that the download ``item`` runs; not when another
        project is open by now."""
        target = item.download_target
        if target is not None and target.generation == (
            self._api.project.download_generation
        ):
            self._api.project.drop_running_download(item.node_id)

    def _on_project_closing(self) -> None:
        """The project closes while a download to one of its devices or a master reset runs (the
        editor ends, or another project is opened): how it ends can't be recorded any more, and
        the device may be left partially loaded. What was started to find a device is stopped."""
        self._record_cut_download()
        self._record_cut_reset()
        self.stop_identifying()

    def stop_identifying(self) -> None:
        """Stop the lamps and sensors the editor made blink, and switch the programming LED off,
        before the project or the editor closes. It never keeps them from closing, and waits only
        for a short time (see :data:`xknxeditor.app.identifying.STOP_TIMEOUT`)."""
        self.stop_programming_led()
        self._api.connection.programming_led.project_closed()
        try:
            failed = self._api.connection.identifying.stop_all(
                self._api.connection, self._api.project.find_device_by_node_id
            )
        except Exception as exc:
            self._api.log.error(
                "could not stop the identification", plugin="project", error=str(exc)
            )
            return
        self._warn_still_identifying(failed)

    def stop_programming_led(self) -> str | None:
        """Switch the programming LED off that the editor switched on, within a few seconds.
        Returns the device whose LED may still be on."""
        try:
            led = self._api.connection.stop_programming_led()
        except Exception as exc:
            self._api.log.error(
                "could not switch the programming LED off",
                plugin="project",
                error=str(exc),
            )
            led = self._api.connection.programming_led.led
        return led.label if led is not None else None

    def stop_identifying_first(
        self, on_main_thread: "OnMainThread"
    ) -> Coroutine[Any, Any, None] | None:
        """What the bus loop awaits before it closes the open connection, so that nothing the
        editor made blink is left behind; None when there is nothing to stop on it. See
        :meth:`xknxeditor.app.identifying.Identifying.stop_before_disconnect`."""
        led = self._api.connection.stop_programming_led_first()
        stopping = self._api.connection.identifying.stop_before_disconnect(
            self._api.connection,
            self._api.project.find_device_by_node_id,
            on_main_thread,
        )
        if stopping is None:
            return led

        async def stop() -> None:
            try:
                if led is not None:
                    await led
                failed = await stopping
            except Exception as exc:
                self._api.log.error(
                    "could not stop the identification",
                    plugin="project",
                    error=str(exc),
                )
                return
            self._warn_still_identifying(failed)

        return stop()

    def _warn_still_identifying(self, gateways: "Iterable[Gateway]") -> None:
        for gateway in gateways:
            self._api.log.warning(
                "could not stop the identification, a lamp or sensor may go on blinking",
                plugin="project",
                address=gateway.address,
            )

    def _record_cut_download(self) -> None:
        """Record the running download as one that ended here. It goes on without the project, so
        whether the device takes a new Tool Key is open. One that has ended just now is recorded
        with its result."""
        from concurrent.futures import Future

        from xknxeditor.download.errors import PartialDownloadError

        item = self.program_queue.current
        if item is None or item.finish_download is None or item.test:
            return
        ended = item.future
        if ended is not None and ended.done():
            finish, item.finish_download = item.finish_download, None
        else:
            finish = item.finish_download
            ended = Future[Any]()
            ended.set_exception(
                PartialDownloadError("the project was closed", tool_key_sent=True)
            )
        try:
            finish(ended)
        except Exception as exc:
            # The project still has to close.
            self._api.log.warning(
                "download not recorded", plugin="project", error=str(exc)
            )

    def _record_cut_reset(self) -> None:
        """Record the running master reset as one the device did not confirm, as it may still
        reset the device. One that has ended just now is recorded with its result."""
        item = self.program_queue.current
        if (
            item is None
            or item.action is None
            or item.action.erase_code is None
            or item.generation != self._api.project.download_generation
        ):
            return
        device = self._api.project.find_device_by_node_id(item.node_id)
        ended = item.future
        if device is None or ended is None:
            return
        confirmed = False
        if ended.done():
            if ended.cancelled() or ended.exception() is not None:
                return
            confirmed = ended.result().confirmed
        try:
            self._api.project.record_master_reset(
                device, item.action.erase_code, confirmed=confirmed
            )
        except Exception as exc:
            # The project still has to close.
            self._api.log.warning(
                "master reset not recorded", plugin="project", error=str(exc)
            )

    def _find_ip_after_download(self, node_id: int) -> None:
        """Look for a downloaded IP device on the network when its address is assigned
        automatically and not known yet, and keep the address it answers from."""
        generation = self._api.project.download_generation
        serial = self._api.project.serial_to_find_ip(node_id)
        future = self._api.connection.find_device_ip(serial) if serial else None
        if future is None:
            return

        def found(done: "Future[str | None]") -> None:
            address = None if done.exception() is not None else done.result()
            if address is None:
                return

            def keep() -> None:
                if (
                    self._api.project.download_generation == generation
                    and self._api.project.serial_to_find_ip(node_id) == serial
                ):
                    self._api.project.record_found_ip(node_id, address)

            self._when_project_free(keep)

        future.add_done_callback(found)

    def _start_test(self, item: QueueItem, device: "Device") -> "Future[Any] | None":
        """Start a queued test; one started in the editor shows its report in the result
        window."""
        from xknxeditor.app.plugins.project.preflight_names import (
            TestedProject,
            project_tested_with,
        )
        from xknxeditor.download.scope import PartialDownload

        if item.scope is None:
            return None
        # An MCP client previews its edits with the test, before it downloads them.
        if item.origin is None and (
            refusal := self._api.project.test_programming_refusal(item.node_id)
        ):
            item.message = refusal
            return None
        label = device_label(device)
        view = TestView(
            self._runtime_managed_addresses(device),
            self._parameter_driven_bits(device),
            self._api.project.state_key(),
            project_tested_with(self._api.project, device),
        )
        future = self._api.connection.evaluate_device(
            device,
            item.scope,
            self._group_communication_for(device),
            self._api.project.download_ip_config(
                device, PartialDownload(item.scope, item.medium_config)
            ),
        )
        if future is None:
            if self._api.connection.xknx is None:
                item.message = (
                    self._api.connection.no_connection_reason()
                    or S.SCRIPT_NOT_CONNECTED
                )
            return None
        item.address = device.individual_address or ""
        item.test_view = view
        if item.origin is None:
            # The window gets it below: the list of operations does not hold on to it.
            item.test_view = replace(view, project=TestedProject())
            from xknxeditor.app.plugin_params import mapping_for_device

            mapping = mapping_for_device(device)
            powertool = mapping is not None and mapping.provider == "powertool"
            scope_name = scope_label(item.scope)
            changed = self._changed_since_test(item)

            def done(f: "Future[Any]") -> None:
                if not item.canceled_by_user and self.on_eval_done is not None:
                    self.on_eval_done(
                        label,
                        scope_name,
                        view.runtime,
                        view.driven,
                        f,
                        powertool,
                        changed,
                        view.project,
                    )

            future.add_done_callback(done)
        else:

            def failed(f: "Future[Any]") -> None:
                # Without a result nobody asks for the names.
                if f.cancelled() or f.exception() is not None:
                    item.test_view = replace(view, project=TestedProject())

            future.add_done_callback(failed)
        return future

    def _changed_since_test(self, item: QueueItem) -> Callable[[], bool]:
        """Whether the result of the test ``item`` may be outdated, asked in every frame its
        window is open: the project was edited since the test started or closed, or the device
        written to."""
        project = self._api.project
        generation = project.download_generation
        tested = project.edits()
        revision: int | None = None
        edited = written = False

        def changed() -> bool:
            nonlocal revision, edited, written
            if not project.is_open or project.download_generation != generation:
                return True
            # Compares the whole history: only after a change, and not while a save holds the
            # project (it has no state key then, and would tell no edits).
            if project.revision != revision and project.state_key():
                revision, edited = project.revision, project.edits() != tested
            queue = self.program_queue
            # Kept: the history can be cleared.
            written = written or any(
                other is not item
                and other.node_id == item.node_id
                and other.writes_device
                and other.started_at is not None
                and item.started_at is not None
                and other.started_at >= item.started_at
                for other in (
                    *queue.history,
                    *([queue.current] if queue.current is not None else []),
                )
            )
            return edited or written

        return changed

    @staticmethod
    def _runtime_managed_addresses(device: "Device") -> set[int]:
        """Best-effort set of device-managed (runtime) memory addresses; empty on error."""
        from xknxeditor.app.programming import runtime_managed_addresses

        try:
            return runtime_managed_addresses(device)
        except Exception:
            return set()

    @staticmethod
    def _parameter_driven_bits(device: "Device") -> Mapping[int, int]:
        """{address: parameter-driven bitmask}; on an error every bit, as a difference must not
        pass for a mere default then."""
        from xknxeditor.app.programming import EveryBit, parameter_driven_bits

        try:
            return parameter_driven_bits(device)
        except Exception:
            return EveryBit()

    def _group_communication_for(self, device: "Device") -> "GroupCommunication | None":
        """Collect the device's group address links into a GroupCommunication."""
        return self._api.project.group_communication_for(device)
