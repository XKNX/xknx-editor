"""Runs online Button handlers as "Parameter Script" operations of the program queue."""

from __future__ import annotations

import contextlib
from collections import deque
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from typing import TYPE_CHECKING, Any

from xknx.telegram import IndividualAddress

from xknxeditor.app.plugins.connection.service import SHOWN_IN_OPERATIONS
from xknxeditor.app.plugins.connection.write_guard import BusWritesBlocked
from xknxeditor.app.plugins.project.download_error_text import download_error_text
from xknxeditor.app.plugins.project.key_filter import KeyFilter
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.download.errors import CompareMismatch, DownloadError
from xknxeditor.download.procedure import memory_services
from xknxeditor.download.resources import mask_number
from xknxeditor.download.scope import mask_object_types
from xknxeditor.download.script_online import OnlineHost, OnlineSession
from xknxeditor.prod.script import ScriptAborted, ScriptError
from xknxeditor.prod.script.button import ParameterAccess, merge_changes, run_button
from xknxeditor.prod.script.worker import default_worker

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.project.program_queue import QueueItem, ScriptRun
    from xknxeditor.app.plugins.project.service import ProjectService, RemovedLink
    from xknxeditor.download.data_secure import DeviceSecurity
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI
    from xknxeditor.prod.script.sandbox import HostFunction

# Wait for the bus session to close after the handler returned or failed.
_DISPOSE_TIMEOUT = 10.0


def _mask_version(device: Device) -> int | None:
    return mask_number((device.app.facts.mask_version if device.app else None) or "")


def _object_types(conn: ConnectionService, device: Device) -> dict[int, int]:
    """Interface objects the device's mask declares, by index."""
    if conn.master is None or device.app is None:
        return {}
    try:
        return mask_object_types(conn.master.raw, device.app.facts.mask_version)
    except DownloadError:
        return {}


def _error_text(error: BaseException) -> str:
    if isinstance(error, ScriptAborted):
        return S.SCRIPT_ABORTED
    if isinstance(error, ScriptError):
        return error.message
    return download_error_text(error) or str(error) or type(error).__name__


class OnlineButtonRunner:
    """Starts one online handler on the script worker. What it wrote is stored on the GUI thread
    as one undo step, and the session closed, when the handler returns or fails."""

    def __init__(
        self,
        project: ProjectService,
        connection: ConnectionService,
        submit: Callable[[Callable[[], None]], Any],
        log: Logger,
        tell_removed_links: Callable[[list[RemovedLink]], None] | None = None,
    ) -> None:
        self._project = project
        self._connection = connection
        self._submit = submit
        self._log = log
        self._tell_removed_links = tell_removed_links
        # Stores the values of the running handler (see store_open_changes).
        self._store_open: Callable[[], None] | None = None

    def store_open_changes(self) -> None:
        """Store what the running handler has written so far, before its project closes: how it
        ends cannot be stored there any more."""
        if self._store_open is not None:
            self._store_open()

    def start(self, item: QueueItem) -> Future[Any] | None:
        conn = self._connection
        connector = conn.operation_connector
        if connector is not None and (
            (conn.xknx is None and conn.can_reach_bus())
            or (conn.xknx is not None and connector.opened_for_operations())
        ):
            # Run through a connection opened for it (and the operations around it).
            return conn.connect_for_operation(
                S.SCRIPT_OPERATION, lambda: self._start(item)
            )
        return self._start(item)

    def _start(self, item: QueueItem) -> Future[Any] | None:
        run = item.script
        device = self._project.find_device_by_node_id(item.node_id)
        if run is None:
            return None
        if run.canceled:
            # While a connection was opened for it.
            canceled: Future[Any] = Future()
            canceled.set_exception(ScriptAborted())
            return canceled
        target = item.download_target
        if device is None or (target is not None and not target.matches(self._project)):
            # Another project may have been opened, or the device changed, meanwhile.
            item.message = S.DEVICE_CHANGED
            return None
        conn = self._connection
        if conn.not_connected(S.SCRIPT_OPERATION) or conn.xknx is None:
            item.message = conn.no_connection_reason() or S.SCRIPT_NOT_CONNECTED
            return None
        if not device.individual_address:
            item.message = S.BUTTON_NO_VALID_ADDRESS
            self._fail(device, run, S.BUTTON_NO_VALID_ADDRESS)
            return None
        if device.script_running or not conn.begin_operation(
            "script", device.individual_address
        ):
            return None
        item.address = device.individual_address
        try:
            old_active = self._project.parameter_driven_com_objects(device)
            ui = device.begin_script()
            if ui is not None:
                return self._run(
                    device, run, ui, old_active, told=item.origin is not None
                )
        except Exception:
            # Told by the queue. The bus and the device are free for the next operation.
            device.end_script()
            conn.end_operation()
            raise
        device.end_script()
        conn.end_operation()
        return None

    def _run(
        self,
        device: Device,
        run: ScriptRun,
        ui: DynamicUI,
        old_active: set[str],
        *,
        told: bool = False,
    ) -> Future[Any]:
        """Start the handler; the future ends once its changes are stored and the bus is free.
        ``told``: who pressed the button reads in its result which links that removed."""
        conn = self._connection
        assert conn.xknx is not None
        mask = _mask_version(device)
        security = conn.security_for(device)
        hide_keys = KeyFilter(self._keys(device, security))
        session = OnlineSession(
            conn.xknx,
            IndividualAddress(device.individual_address),
            security=security,
            connectionless=run.button.online == "ConnectionLess",
            mask_version=mask,
            interface_max_apdu_length=conn.interface_max_apdu_length,
            locale=ui.script_env.locale if ui.script_env is not None else None,
            object_types=_object_types(conn, device),
            memory_services=memory_services(device.app)
            if device.app is not None
            else None,
        )
        # The writes Block Bus Writes refused: a script may catch the error and go on.
        blocked: list[str] = []
        # The other errors the editor has a text for, by their own text: all a script gets of them.
        # Not a mismatch: its text tells to download the device, which does not repeat the write.
        failures: dict[str, Exception] = {}

        def run_coroutine(coro: Coroutine[Any, Any, Any]) -> Future[Any]:
            async def noting_errors() -> Any:
                try:
                    return await coro
                except BusWritesBlocked as exc:
                    blocked.append(str(exc))
                    raise
                except CompareMismatch:
                    raise
                except Exception as exc:
                    if download_error_text(exc) is not None:
                        failures[str(exc) or type(exc).__name__] = exc
                    raise

            try:
                return self._run_coroutine(noting_errors())
            except BaseException:
                coro.close()
                raise

        online = OnlineHost(session, run_coroutine, run.abort)
        node_id = device.node_id
        app_id = device.app.id if device.app is not None else None
        # The project this operation belongs to. Its persistence runs later on the GUI thread, by
        # which point the user may have opened a different project; the token lets those writes be
        # dropped instead of landing in the wrong project. Save As goes on with the same project.
        generation = self._project.download_generation
        # What the script wrote and is not stored yet, with the description of its ``withUndo``.
        written: deque[tuple[ChangeSet, str | None]] = deque()

        def commit(changes: ChangeSet, description: str | None) -> None:
            written.append((changes, description))

        def take_written() -> tuple[ChangeSet, str]:
            """What was written since the last call, and what the undo step is called: as the
            script calls its only change, else after the button."""
            changes: ChangeSet = {}
            names: list[str | None] = []
            while written:
                change, name = written.popleft()
                merge_changes(changes, change)
                names.append(name)
            changes = {ref: c for ref, c in changes.items() if c[0] != c[1]}
            only = names[0] if len(names) == 1 else None
            return changes, only or S.BUTTON_EXECUTED.format(run.button.text)

        def store_open() -> None:
            changes, label = take_written()
            try:
                if changes and self._project.persist_script_changes(
                    node_id, changes, label, generation=generation, app_id=app_id
                ):
                    run.record(changes)
            except Exception as exc:
                # The project closes all the same.
                self._log.error("script changes not stored", error=str(exc))

        def store() -> None:
            changes, label = take_written()
            with self._project.collect_removed_links() as removed:
                stored = self._project.finish_script_changes(
                    node_id,
                    old_active,
                    changes,
                    label,
                    generation=generation,
                    app_id=app_id,
                )
            if stored is None:
                if changes:
                    raise ScriptError(S.DEVICE_CHANGED)
                return
            run.record(changes)
            run.lost_links = list(stored.last_lost_links)
            if removed and not told and self._tell_removed_links is not None:
                self._tell_removed_links(removed)

        def script_log(level: str, message: str) -> None:
            message = hide_keys(message)
            run.log.append((level, message))
            self._script_log(level, message)

        access = ParameterAccess(ui, on_commit=commit)
        button = run.button

        def job() -> None:
            failure: Exception | None = None
            try:
                run_button(
                    ui,
                    button,
                    access,
                    online=online.functions(),
                    progress=self._progress(run, hide_keys),
                    abort=run.abort,
                    on_log=script_log,
                )
            except ScriptAborted:
                raise
            except ScriptError as exc:
                failure = None if blocked else failures.get(exc.message)
                if failure is None:
                    message = hide_keys(exc.message)
                    if blocked and blocked[0] not in message:
                        message = f"{message} ({blocked[0]})"
                    raise ScriptError(
                        message, name=exc.name, number=exc.number
                    ) from None
            finally:
                access.rollback()
                with contextlib.suppress(Exception):
                    run_coroutine(session.disconnect()).result(_DISPOSE_TIMEOUT)
            if failure is not None:
                # The script did not catch it, or raised it again as it was.
                raise failure
            if blocked:
                raise ScriptError(blocked[0])

        device.param_errors.pop(button.id, None)
        ended: Future[Any] = Future()

        def finish(done: Future[None]) -> None:
            error = done.exception()
            self._store_open = None
            try:
                self._connection.end_operation()
                device.end_script()
                store()
            except Exception as exc:
                error = error or exc
            if error is None:
                ended.set_result(None)
                return
            shown = device
            if self._project.download_generation == generation:
                shown = self._project.find_device_by_node_id(node_id) or device
            details = hide_keys(str(error) or type(error).__name__)
            self._fail(shown, run, _error_text(error), details)
            ended.set_exception(error)

        self._store_open = store_open
        default_worker().submit(job).add_done_callback(
            lambda done: self._submit(lambda: finish(done))
        )
        return ended

    def _keys(self, device: Device, security: DeviceSecurity | None) -> set[bytes]:
        """The keys of the project the device may hold, so that a script could read them."""
        keys = set(self._connection.secure_group_keys().values())
        if security is not None:
            keys.update(security.keys)
        stored = self._project.device_keys(device)
        if stored is not None:
            keys.update(
                key
                for key in (stored.tool_key, stored.fdsk, *stored.held)
                if key is not None
            )
        if (backbone := self._project.secure_backbone()) is not None:
            keys.add(backbone[0])
        return keys

    def _run_coroutine(self, coro: Any) -> Future[Any]:
        future = self._connection.run_async(coro)
        if future is None:
            raise ScriptError(S.SCRIPT_NOT_CONNECTED)
        return future

    def _progress(
        self, run: ScriptRun, hide_keys: KeyFilter
    ) -> dict[str, HostFunction]:
        def set_progress(value: float) -> None:
            run.progress = value
            self._connection.wake_for_progress()

        def set_text(text: str) -> None:
            run.text = hide_keys(text)
            self._connection.wake_for_progress()

        def canceled() -> bool:
            return run.canceled

        return {"g.progress": set_progress, "g.text": set_text, "g.canceled": canceled}

    def _script_log(self, level: str, message: str) -> None:
        self._log.info("script log", level=level, message=message)

    def _fail(
        self, device: Device, run: ScriptRun, message: str, details: str | None = None
    ) -> None:
        # Shown on the button and in the operations history; the technical details are logged.
        device.param_errors[run.button.id] = message
        self._log.warning(
            "parameter script failed",
            button=run.button.id,
            error=details or message,
            shown=SHOWN_IN_OPERATIONS,
        )
