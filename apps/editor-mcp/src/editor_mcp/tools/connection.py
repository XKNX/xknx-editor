# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""Connection and programming tools (BUS): connect/scan/disconnect, program/evaluate/assign.

Bus operations go through the connection service, which schedules onto the KNX event loop and returns
a ``concurrent.futures.Future``; these tools await that future. Any device object needed to build the
request is fetched on the imgui thread first (``ctx.run_on_ui``).
"""

from __future__ import annotations

import contextlib
import functools
import time
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Literal

from fastmcp import Context
from fastmcp.exceptions import ToolError
from xknx.io.connection import ConnectionType

from editor_mcp.context import (
    McpContext,
    ProjectBusyError,
    make_tool,
    no_connection,
    note_operation,
    require_project,
    send_progress,
)
from editor_mcp.tools.project import (
    require_device,
    require_group_address_id,
    require_group_address_ids,
)
from xknxeditor.app.canceled_operation import CanceledWithHint, gira_lock_hint
from xknxeditor.app.device import address_order
from xknxeditor.app.plugins.connection.service import ConnectionState
from xknxeditor.download.errors import RestartNotTaken, RestartUnconfirmed
from xknxeditor.download.preflight import PropertyDiff

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from collections.abc import Set as AbstractSet
    from concurrent.futures import Future

    from fastmcp import FastMCP

    from xknxeditor.app.device import Device
    from xknxeditor.app.plugin_providers import PluginCapabilities
    from xknxeditor.app.plugins.connection.controller import ConnectionController
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.project.preflight_names import (
        Differences,
        TestedProject,
    )
    from xknxeditor.app.plugins.project.program_queue import DownloadTarget, QueueItem
    from xknxeditor.download.ip_secure import IpSecureConfig
    from xknxeditor.download.master_reset import MasterResetResult
    from xknxeditor.download.preflight import ByteRange, PreflightReport, SegmentDiff
    from xknxeditor.download.scope import PartialDownload

# Download scopes (schema enum); maps to xknxeditor.download.scope.DownloadScope in _resolve_scope.
Scope = Literal[
    "FULL",
    "PARTIAL",
    "PARAMETERS",
    "GROUP_COMMUNICATION",
    "PARAMETERS_AND_GROUP_COMMUNICATION",
    "APPLICATION",
    "UNLOAD",
    "UNLOAD_ALL",
    "INDIVIDUAL_ADDRESS",
    "OVERWRITE_INDIVIDUAL_ADDRESS",
]


# The scopes connection_program_linked_devices takes, as the window offers them.
LinkedScope = Literal["PARTIAL", "FULL"]


# The resets of a Master Reset and their erase codes (KNX Application Layer, A_Restart).
MasterReset = Literal[
    "FACTORY_RESET",
    "FACTORY_RESET_KEEP_ADDRESS",
    "RESET_ADDRESS",
    "RESET_APPLICATION",
    "RESET_PARAMETERS",
    "RESET_LINKS",
    "CONFIRMED_RESTART",
]
_ERASE_CODES: dict[str, int] = {
    "FACTORY_RESET": 2,
    "FACTORY_RESET_KEEP_ADDRESS": 7,
    "RESET_ADDRESS": 3,
    "RESET_APPLICATION": 4,
    "RESET_PARAMETERS": 5,
    "RESET_LINKS": 6,
    "CONFIRMED_RESTART": 1,
}


# The connection service's operation kinds (``busy_operation``), as an error message names them.
_OPERATION_NAMES: dict[str, str] = {
    "program": "a download",
    "test": "a download preview",
    "scan_progmode": "a programming mode scan",
    "restart": "a restart",
    "reset": "a Master Reset",
    "programming_mode_on": "switching the programming mode",
    "programming_mode_off": "switching the programming mode",
    "device_info": "a device info read",
    "dali": "a DALI operation",
    "siemens_dali": "a DALI operation",
    "siemens_dca": "a DALI operation",
    "abb_ibus": "an ABB i-bus operation",
    "recover": "a project recovery",
    "mdt_firmware": "a firmware version read",
}
# How long a timed-out operation may take to unwind after it was canceled.
_UNWIND_TIMEOUT = 10.0
# The same for an overwrite of an individual address: a device that does not acknowledge any more
# is given up after 12 s (four times the 3 s of an acknowledgement).
_OVERWRITE_UNWIND_TIMEOUT = 15.0
# A Gira DALI command first releases the lock of its line, for up to 10 s.
GIRA_UNWIND_TIMEOUT = 15.0
_RECORD_TIMEOUT = 30.0
# How often a progress-reporting wait wakes to poll the running download and update the client.
_PROGRESS_POLL = 0.5


def _await_result(
    future: Future[Any], timeout: float, on_tick: Callable[[], None] | None
) -> Any:
    """``future.result(timeout)``, but when ``on_tick`` is given it is called every poll interval
    while waiting (to push a progress update) and a per-poll timeout does not end the wait — only
    the overall ``timeout`` does, which then raises ``TimeoutError`` for the caller to handle."""
    if on_tick is None:
        return future.result(timeout=timeout)
    deadline = time.monotonic() + timeout
    while True:
        if future.done():
            # Finished (with a result or an exception) — surface it rather than keep polling.
            # Guards against a future that completed with its own TimeoutError spinning the loop,
            # and against reporting a just-completed operation as a timeout.
            return future.result()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        try:
            return future.result(timeout=min(_PROGRESS_POLL, remaining))
        except TimeoutError:
            if future.done():
                return future.result()
            # Progress is best-effort: a reporting failure (e.g. the client went away) must never
            # abort an operation that is already running on the bus.
            with contextlib.suppress(Exception):
                on_tick()


def _download_progress(
    service: ConnectionService, mcp_ctx: Context | None, address: str | None
) -> Callable[[], None] | None:
    """A poll callback that reports the running download's ``(done, total)`` load-control progress
    to the client, or ``None`` when no client context was injected or no address is known (nothing
    to report to or for).

    The service checks the address and reads progress under one lock so a bus hand-off
    cannot send another device's progress to this client."""
    if mcp_ctx is None or address is None:
        return None

    def tick() -> None:
        progress = service.busy_progress_for(address)
        if progress is not None:
            done, total = progress
            send_progress(mcp_ctx, float(done), float(total), "Programming")

    return tick


def not_started(service: ConnectionService, what: str) -> ToolError:
    """Why the connection service did not start an operation: another one holds the bus, or
    there is no connection, or the connection refused it (e.g. a device it can't reach)."""
    refusal = service.take_refusal()
    if refusal is not None:
        return ToolError(f"{what} could not start: {refusal}")
    busy = service.busy_operation
    if busy is not None:
        kind, address = busy
        name = _OPERATION_NAMES.get(kind, kind)
        return ToolError(
            f"{what} could not start: {name} ({address}) is still running on the bus; "
            "wait until it has ended"
        )
    if service.xknx is None:
        return no_connection(
            service,
            f"{what} could not start (no KNX connection)",
            f"{what} could not start: ",
        )
    return ToolError(f"{what} could not start; see the editor log (project_log)")


def await_operation(
    service: ConnectionService,
    future: Future[Any],
    timeout: float,
    what: str,
    on_tick: Callable[[], None] | None = None,
    *,
    unwind: float = _UNWIND_TIMEOUT,
) -> Any:
    """The operation's result. One that does not end within ``timeout`` s is canceled and given
    ``unwind`` s to tidy up, so it does not keep the bus from later operations. ``on_tick`` (if
    given) runs every poll interval while waiting, to push a progress update to the client."""
    try:
        return _await_result(future, timeout, on_tick)
    except TimeoutError as exc:
        if future.done() and not future.cancelled():
            # The operation ended by itself, possibly with a timeout of its own.
            try:
                return future.result()
            except TimeoutError as own:
                raise ToolError(
                    f"{what} timed out" + (f": {own}" if str(own) else "")
                ) from own
        service.cancel_operation(future)
        # Canceled: it no longer holds the bus. One that ended all the same tells how.
        hint = ""
        try:
            return future.result(timeout=unwind)
        except CanceledWithHint as canceled:
            hint = f". {canceled}"
        except Exception as own:
            from xknxeditor.app.plugins.project.download_error_text import (
                download_error_text,
            )
            from xknxeditor.download.errors import ProgrammingModeLeftOn

            if isinstance(own, ProgrammingModeLeftOn):
                hint = f". {download_error_text(own) or own}"
            elif left := gira_lock_hint(own):
                hint = f". {left}"
        raise ToolError(
            f"{what} did not finish within {timeout} s and was canceled{hint}"
        ) from exc


def wait_for_operation(
    ctx: McpContext,
    item: QueueItem,
    timeout: float,
    on_tick: Callable[[], None] | None = None,
    *,
    unwind: float = 0.0,
) -> QueueItem:
    """The operation of the queue once it has ended. One that does not end within ``timeout`` s
    is canceled (ToolError), unless it finishes within ``unwind`` s after that all the same (a
    master reset that was sent already). ``on_tick`` (if given) runs every poll interval while
    waiting, to push a progress update to the client. The error names the question the
    operation was asking, if any."""
    note_operation(item)
    assert item.ended is not None
    try:
        return _await_result(item.ended, timeout, on_tick)
    except TimeoutError as exc:
        question: str | None = None

        def cancel_if_running() -> QueueItem | None:
            nonlocal question
            # The bus can finish while the caller waits for the UI thread, or
            # project I/O can delay recording a successful write.
            if item.ended is not None and item.ended.done():
                return item.ended.result()
            future = item.future
            if (
                item.finish_download is not None
                and future is not None
                and future.done()
                and not future.cancelled()
                and future.exception() is None
            ):
                from xknxeditor.app.plugins.project.messages import S

                raise ToolError(S.DOWNLOAD_RECORDING_PENDING)
            # Read first: canceling the operation takes its question back.
            question = _open_question(ctx, item)
            if ctx.api.cancel_operation is not None:
                ctx.api.cancel_operation(item)
            return None

        if (ended := ctx.run_on_ui(cancel_if_running)) is not None:
            return ended
        if unwind:
            from xknxeditor.app.plugins.project.messages import S
            from xknxeditor.app.plugins.project.program_queue import OperationState

            try:
                last = item.ended.result(timeout=unwind)
            except TimeoutError:
                # A lost tunnel holds the closing back: how it ends is not known yet.
                raise ToolError(
                    f"the operation did not finish within {timeout} s and is being canceled, "
                    "but it may have reached the device already; see connection_operations "
                    f"(operation_id {item.operation_id}) for how it ends"
                ) from exc
            # Failed: it ran to its end, but could not be recorded in the project.
            if last.state is not OperationState.CANCELED:
                return last
            hint = (last.message or "").removeprefix(S.OPERATION_CANCELED_BY_USER)
            if hint := hint.strip():
                raise ToolError(
                    f"the operation did not finish within {timeout} s and was canceled. {hint}"
                ) from exc
        raise ToolError(
            f"the operation did not finish within {timeout} s and was canceled"
            + (f"; it was waiting for an answer: {question}" if question else "")
        ) from exc


def _open_question(ctx: McpContext, item: QueueItem) -> str | None:
    """What the operation is waiting for and how the client can proceed."""
    if (
        item.future is not None
        and ctx.api.connection.waiting_for_connection(item.future)
        and ctx.connection.select_connection_open
    ):
        return (
            "which connection to use (Select Connection in the editor). Before retrying, "
            "connect with connection_connect or set the project's Bus Connection with "
            "connection_set_project_connection"
        )
    serial = item.serial_number_question
    if serial is not None and not serial.done() and item.serial_number_asked:
        found, stored = (number.hex().upper() for number in item.serial_number_asked)
        return (
            f"the device has the serial number {found}, the project {stored} "
            "(connection_answer_serial_number"
            + (
                f"; a yes loads everything into that device, as scope {again.name})"
                if (again := item.scope_after_takeover) is not item.scope
                and again is not None
                else ")"
            )
        )
    overwrite = item.full_download_question
    if overwrite is not None and not overwrite.done():
        if item.devices_to_forget != 0:
            number = (
                "an unknown number of"
                if item.devices_to_forget is None
                else item.devices_to_forget
            )
            return (
                f"whether the DALI gateway may forget {number} lamps and sensors the project "
                "does not know (connection_answer_overwrite; to keep them, answer false and "
                "use connection_gira_dali_sync for each DALI line first)"
            )
        return (
            "whether to overwrite the application in the device "
            "(connection_answer_overwrite)"
        )
    return None


def finished(ended: QueueItem) -> QueueItem:
    """``ended`` when it finished; ToolError with its message when it was canceled or failed."""
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.app.plugins.project.program_queue import OperationState

    if ended.state is OperationState.FINISHED:
        return ended
    if ended.state is OperationState.CANCELED:
        message = ended.message or S.OPERATION_CANCELED_BY_USER
        if ended.followed_by is not None:
            message += (
                f" Do not download again: the new operation has the operation_id "
                f"{ended.followed_by}; see connection_operations for how it ends."
            )
        raise ToolError(message)
    raise ToolError(ended.message or "the operation failed")


def run_queued_action(
    ctx: McpContext, node_id: int, kind: str, timeout: float, **options: Any
) -> QueueItem | None:
    """Run a bus operation other than a programming (``kind``: "restart", "reset", "dali",
    "siemens_dali", "siemens_dca"; ``options`` as ``PluginAPI.queue_action`` takes them) in the
    editor's operations queue, labelled as started by an MCP client, so the user sees it there
    and can cancel it. Returns the finished item (its ``result`` is the operation's), or None
    when the editor has no queue (a headless server), so the caller runs it directly. Raises
    ToolError when it fails, is canceled, or does not end within ``timeout``."""
    queue = ctx.api.queue_action
    if queue is None:
        return None
    from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP

    item = ctx.run_locked(lambda: queue(node_id, kind, origin=ORIGIN_MCP, **options))
    if item is None or item.ended is None:
        raise ToolError(f"no device with node_id {node_id}")
    unwind = _UNWIND_TIMEOUT if kind == "reset" else 0.0
    if kind == "gira_dali" and options.get("writes"):
        unwind = GIRA_UNWIND_TIMEOUT
    return finished(wait_for_operation(ctx, item, timeout, unwind=unwind))


def _restart_status(result: object) -> str | None:
    """The status of a complete download whose device may still need a restart."""
    doubt = getattr(result, "restart_doubt", None)
    if isinstance(doubt, RestartNotTaken):
        return "restart_not_taken"
    return "restart_not_confirmed" if isinstance(doubt, RestartUnconfirmed) else None


def _resolve_scope(scope: str | None) -> Any:
    from xknxeditor.download.scope import DownloadScope

    if scope is None:
        return DownloadScope.FULL
    try:
        return DownloadScope[scope.upper()]
    except KeyError as exc:
        valid = ", ".join(s.name for s in DownloadScope)
        raise ToolError(f"unknown scope {scope!r}; expected one of: {valid}") from exc


def _changes(
    current: bytes, planned: bytes, ranges: list[tuple[ByteRange, str | None]]
) -> list[dict[str, Any]]:
    return [
        {
            "offset": r.start,
            "current": current[r.start : r.start + r.length].hex(),
            "planned": planned[r.start : r.start + r.length].hex(),
            "category": category,
        }
        for r, category in ranges
    ]


def preflight_locations(
    report: PreflightReport,
    runtime_addresses: AbstractSet[int],
    driven_bits: Mapping[int, int],
) -> list[dict[str, Any]]:
    """The locations a pre-flight found changed, as the pre-flight window lists them: each with
    its class (the most significant one of its bytes) and, per changed range, its own class and
    the device's (current) and the download's (planned) bytes in hex. A changed range is split
    where the class of its bytes changes."""
    from xknxeditor.app.programming import (
        preflight_property_category,
        preflight_segment_category,
        preflight_segment_ranges,
    )

    runtime = set(runtime_addresses) | report.device_written
    locations: list[dict[str, Any]] = [
        {
            "memory": f"{segment.address:#06x}",
            "size": len(segment.planned),
            "changed_bytes": segment.changed_bytes,
            "category": preflight_segment_category(segment, runtime, driven_bits),
            "changes": _changes(
                segment.current,
                segment.planned,
                list(preflight_segment_ranges(segment, runtime, driven_bits)),
            ),
            **({"user_memory": True} if segment.user_memory else {}),
            **({"filter_table": True} if segment.filter_table else {}),
        }
        for segment in report.changed_segments
    ]
    for prop in report.changed_properties:
        category = preflight_property_category(prop)
        locations.append(
            {
                "object": prop.object_label,
                "property": prop.property_id,
                "size": len(prop.planned),
                "changed_bytes": prop.changed_bytes,
                "category": category,
                "changes": _changes(
                    prop.current,
                    prop.planned,
                    [(r, category) for r in prop.changed_ranges],
                ),
            }
        )
    return locations


def _octets_place(location: SegmentDiff | PropertyDiff) -> dict[str, Any]:
    """A location as ``preflight_locations`` names it."""
    if isinstance(location, PropertyDiff):
        return {"object": location.object_label, "property": location.property_id}
    return {
        "memory": f"{location.address:#06x}",
        **({"user_memory": True} if location.user_memory else {}),
        **({"filter_table": True} if location.filter_table else {}),
    }


def preflight_differences(
    differences: Differences, project: TestedProject
) -> dict[str, list[dict[str, Any]]]:
    """The configured differences by what they are, as the pre-flight window names them: the
    settings, the links, the group objects, and the bytes that belong to none of them."""
    from xknxeditor.app.plugins.project.preflight_text import flags_text, setting_values

    def link_state(sending: bool | None) -> str:
        return (
            "not_linked" if sending is None else "sending" if sending else "receiving"
        )

    settings: list[dict[str, Any]] = []
    for setting in differences.settings:
        device_text, project_text = setting_values(setting)
        settings.append(
            {
                "ref_id": setting.parameter.ref_id,
                "label": setting.parameter.label,
                "path": list(setting.path),
                "device_value": setting.device_value,
                "project_value": setting.project_value,
                "device_text": device_text,
                "project_text": project_text,
                **({} if setting.reason is None else {"reason": setting.reason}),
                **({} if setting.shown else {"hidden": True}),
                **({"shared_memory": True} if setting.shared else {}),
            }
        )
    links: list[dict[str, Any]] = []
    for link in differences.links:
        address: dict[str, Any] = {
            "group_address": project.address(link.group_address),
            "group_address_name": project.address_names.get(link.group_address, ""),
        }
        if link.number is None:
            only = "device" if link.in_project is None else "project"
            links.append({**address, "only_in": only})
            continue
        links.append(
            {
                "object_number": link.number,
                "object_name": link.name,
                **address,
                "device": link_state(link.in_device),
                "project": link_state(link.in_project),
                **({"only_in": "device"} if link.in_project is None else {}),
                **({"only_in": "project"} if link.in_device is None else {}),
            }
        )
    return {
        "settings": settings,
        "links": links,
        "group_objects": [
            {
                "object_number": item.number,
                "object_name": item.name,
                "device": flags_text(item.device, read_on_init=item.read_on_init),
                "project": flags_text(item.project, read_on_init=item.read_on_init),
            }
            for item in differences.objects
        ],
        "unassigned": [
            {
                **_octets_place(octets.location),
                "offset": octets.offset,
                "current": octets.current.hex(),
                "planned": octets.planned.hex(),
            }
            for octets in differences.unassigned
        ],
    }


def preflight_not_compared(report: PreflightReport) -> list[dict[str, Any]]:
    """What a download would write and the pre-flight could not compare: memory the device did
    not return all octets of, properties it returned no value for, and function properties,
    which only the download calls."""
    not_compared: list[dict[str, Any]] = [
        {
            "memory": f"{segment.address:#06x}",
            "size": len(segment.planned),
            "unread_bytes": segment.unread_bytes,
            **({"user_memory": True} if segment.user_memory else {}),
            **({"filter_table": True} if segment.filter_table else {}),
        }
        for segment in report.unread_segments
    ] + [
        {
            "object": prop.object_label,
            "property": prop.property_id,
            "size": len(prop.planned),
            "unread_bytes": prop.unread_bytes,
        }
        for prop in report.unread_properties
    ]
    not_compared += [
        {
            "object": call.object_label,
            "property": call.property_id,
            "function_property": True,
        }
        for call in report.function_calls
    ]
    return not_compared


def start_connect(
    ctx: McpContext,
    timeout: float,
    start: Callable[[], None],
    matches: Callable[[], bool],
) -> dict[str, Any]:
    """Start or join a connection on the UI thread and wait on the MCP worker."""

    def check_target() -> None:
        state = ctx.api.connection.state
        if state == ConnectionState.DISCONNECTING:
            raise ToolError(
                f"wait until disconnected (connection_status); state: {state.value}"
            )
        if state != ConnectionState.CONNECTED or not matches():
            raise ToolError(
                f"disconnect first (connection_disconnect); state: {state.value}"
            )

    def begin() -> ConnectionState:
        state = ctx.api.connection.state
        if state.can_connect:
            if ctx.api.connection.busmonitor_active:
                raise no_connection(ctx.api.connection, "")
            start()
        elif state != ConnectionState.CONNECTING:
            check_target()
        return state

    initial = ctx.run_on_ui(begin)
    result = _await_connect(ctx, timeout)
    if initial == ConnectionState.CONNECTING:
        # Startup only publishes the link once the connection has succeeded.
        ctx.run_on_ui(check_target)
    return result


def _await_connect(ctx: McpContext, timeout: float) -> dict[str, Any]:
    state = ctx.api.connection.wait_for_connect(timeout)
    if state != ConnectionState.CONNECTED:
        reason = ctx.run_on_ui(lambda: ctx.connection.connect_error)
        raise ToolError(
            f"connect failed (state: {state.value})" + (f": {reason}" if reason else "")
        )
    return {
        "state": state.value,
        "connected": True,
        # An open connection is reused, also one that is lost at the moment.
        "interrupted": ctx.api.connection.interrupted,
    }


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    conn = ctx.connection
    service = ctx.api.connection

    def _ensure_connected() -> None:
        # Without an open connection the editor connects through the backbone's Bus
        # Connection (project_set_backbone), else the user selects one in the editor.
        if not ctx.api.connection.can_reach_bus():
            raise no_connection(
                service,
                "no KNX connection; connect first with connection_connect (configured gateway) "
                "or connection_scan + connection_connect_gateway / connection_connect_usb",
            )

    def _device(node_id: int | None, device_address: str | None) -> Device:
        return ctx.run_locked(
            lambda: require_device(ctx.api.project, node_id, device_address)
        )

    def _not_started(what: str) -> ToolError:
        return not_started(service, what)

    def _await(
        future: Future[Any],
        timeout: float,
        what: str,
        on_tick: Callable[[], None] | None = None,
    ) -> Any:
        return await_operation(service, future, timeout, what, on_tick)

    def _program_target(
        node_id: int | None, device_address: str | None, *, by_serial: bool = False
    ) -> tuple[Device, DownloadTarget, bytes | None]:
        from xknxeditor.app.device_info import serial_from_project
        from xknxeditor.app.plugins.project.program_queue import DownloadTarget

        def capture() -> tuple[Device, DownloadTarget, bytes | None]:
            project = ctx.api.project
            device = require_device(project, node_id, device_address)
            info = project.get_device_info(device.node_id) if by_serial else None
            serial = serial_from_project(info.serial_number) if info else None
            return device, DownloadTarget.capture(project, device), serial

        return ctx.run_locked(capture)

    def _programmable_device(device: Device) -> Any:
        """Precondition-check a device for a bus operation and build its GroupCommunication.

        The download must include the project's group-address/association data (the GUI supplies it);
        building it reads project links, so it happens on the imgui thread with the device. Raises a
        specific error for each distinct fix (no connection / unknown device / no address)."""
        _ensure_connected()
        if not device.individual_address:
            raise ToolError(
                f"device {device.node_id} has no individual address; set one with "
                "project_set_individual_address before programming"
            )
        group_communication = ctx.run_locked(
            lambda: ctx.api.project.group_communication_for(device)
        )
        return group_communication

    def _certificate_error(node_id: int) -> ToolError:
        return ToolError(
            f"device {node_id} is commissioned securely for the first time: add its "
            "device certificate (the FDSK from its label) with "
            f"project_add_device_certificate(code, node_id={node_id}) first, or deactivate "
            "its secure commissioning "
            "with project_set_secure_commissioning to program it in the clear"
        )

    def _for_target[T](
        target: DownloadTarget, action: Callable[[], T], *, completed: bool = False
    ) -> T:
        """Check the target and start or record the operation in the same project lock."""
        from xknxeditor.app.plugins.project.messages import S

        def guarded() -> T:
            if not target.matches(ctx.api.project):
                if completed:
                    raise ToolError(S.DOWNLOAD_NOT_RECORDED)
                raise ToolError(S.DEVICE_CHANGED)
            return action()

        if not completed:
            return ctx.run_locked(guarded)

        # The bus has already been written. Wait for project I/O on this MCP worker
        # only, then recheck the target under the lock on the main thread.
        deadline = time.monotonic() + _RECORD_TIMEOUT
        lock = ctx.api.catalog.io_lock
        while True:
            try:
                return ctx.run_locked(guarded)
            except ProjectBusyError as exc:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not lock.acquire(timeout=remaining):
                    raise ToolError(S.DOWNLOAD_RECORDING_PENDING) from exc
                lock.release()

    def _run_queued(
        target: DownloadTarget,
        scope: Any,
        timeout: float,
        address: str | None = None,
        mcp_ctx: Context | None = None,
        **options: Any,
    ) -> QueueItem | None:
        """Run a programming (or with ``test=True`` its test) in the editor's operations queue,
        labelled as started by an MCP client, so the user sees it there (also in the history) and
        can cancel it; it waits behind operations already queued. Returns the finished item, or
        None when the editor has no queue (no project plugin, e.g. a headless server), so the
        caller programs directly. Raises ToolError when the operation fails, is canceled, or does
        not end within ``timeout`` (it is canceled then)."""
        queue = ctx.api.queue_program
        if queue is None:
            return None
        from xknxeditor.app.plugins.project.messages import S
        from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP

        node_id = target.node_id

        item = _for_target(
            target, lambda: queue(node_id, scope, origin=ORIGIN_MCP, **options)
        )
        if item is None or item.ended is None:
            raise ToolError(f"no device with node_id {node_id}")
        on_tick = _download_progress(service, mcp_ctx, address)
        unwind = 0.0
        if scope.name in ("UNLOAD", "UNLOAD_ALL"):
            # It can be a master reset, which goes on when it was sent already.
            unwind = _UNWIND_TIMEOUT
        elif scope.name == "OVERWRITE_INDIVIDUAL_ADDRESS":
            # It ends the device's programming mode, and tells when it cannot.
            unwind = _OVERWRITE_UNWIND_TIMEOUT
        ended = wait_for_operation(ctx, item, timeout, on_tick, unwind=unwind)
        if ended.message == S.DEVICE_CERTIFICATE_REQUIRED:
            raise _certificate_error(node_id)
        return finished(ended)

    @tool("read")
    def connection_status() -> dict[str, Any]:
        """Current connection state and target, and, while connected over KNXnet/IP, the gateway
        as the Gateway menu shows it: ``gateway`` {name, individual_address, core_version,
        services, transports} (``transports``: the connection types it offers, see
        connection_switch_type). ``connection_type`` is "usb" for a KNX USB interface; then
        ``usb_interface`` {name, serial_number, vendor_id, product_id, keeps_address} names it
        (``keeps_address`` false for an interface that forgets its individual address when
        unplugged: the editor sets it again on connect), and while connected also has
        {individual_address, max_apdu_length, bus_connected, emi_type, supported_emi_types,
        mask_version, medium} and for a KNX RF interface ``rf_domain_address`` ("0001:23456789"
        as lines show it, null when it could not be read; see
        connection_set_usb_interface_domain_address) (``individual_address`` null when the
        interface's could not be read, see
        connection_set_usb_interface_address to set it; while ``bus_connected`` is false nothing
        can be sent; ``emi_type`` the message format used with it: "cEMI", "EMI2" or "EMI1";
        ``supported_emi_types`` those it supports, preferred first; ``mask_version`` four
        hexadecimal digits like "07B0", null when unknown; ``medium`` "TP", "PL", "RF" or "IP",
        as lines name their medium, null when unknown: the interface is then used like a TP
        one). ``usb_interface.local_device`` is the choice of local device access
        (see connection_set_usb_local_device); while connected ``local_device_access`` tells
        whether the connection reaches only the interface's own device (the KNX device the
        interface is part of, at ``individual_address``) through its cEMI Transport Layer:
        operations on any other device, group telegrams, broadcasts and the bus monitor are
        refused then. ``local_device`` (top level) is that device's individual address while
        so connected ("" when it is unknown), else null.

        ``connected`` tells whether a connection is open; ``interrupted`` whether the open
        connection (or the bus monitor's) is lost at the moment, e.g. because the KNX USB
        interface was unplugged or has no bus, or the gateway does not answer. Nothing can be
        sent then, whatever ``usb_interface.bus_connected`` last was. The editor reconnects by
        itself, and ``interrupted`` is false again. Routing has no link that could be lost: it is
        always false there.

        ``error`` is why the last connect failed, while ``state`` is "error", else null.
        ``retry`` {target, refused, unsecured_refused} is then what connection_retry connects to,
        as the Gateway menu names it (``refused``: why it cannot, e.g. a configured connection
        deleted since, else null; ``unsecured_refused`` true: the interface is only connected with
        KNX IP Secure, and the connection would not be secured. Only the user can allow that, with
        Connect Without KNX IP Secure in the Gateway menu); null while nothing failed.

        ``secured`` tells whether the open connection uses KNX IP Secure; null while not connected
        and for a KNX USB interface.

        ``startup_question`` tells whether the first start's question whether to connect to the
        KNX bus at startup still waits for an answer; the editor searches and connects nothing by
        itself until then. Ask the user, then answer it with settings_set: ``block_bus_writes``
        true first if only reads may be sent, then ``connect_at_startup`` true or false. That
        applies from the next start on; to connect now, use connection_scan and
        connection_connect_gateway or connection_connect_usb.

        ``programming_mode`` {node_id, address, name, seconds_left, unconfirmed} is the device whose
        programming LED the editor has switched on (connection_switch_programming_mode), else null.
        ``unconfirmed`` true: the device did not confirm that its LED went off, so it may still be
        in programming mode; tell the user which device it is. ``node_id`` is null when that was in
        a project closed since."""
        return ctx.run_on_ui(_status)

    def _programming_led() -> dict[str, Any] | None:
        led = service.programming_led.led
        if led is None:
            return None
        return {
            "node_id": led.node_id,
            "address": led.address,
            "name": led.name,
            "seconds_left": led.seconds_left,
            "unconfirmed": led.unconfirmed,
        }

    def _status() -> dict[str, Any]:
        from xknx.knxip.knxip_enum import KNXMedium

        from xknxeditor.app.plugins.connection.controller import (
            connection_type_name,
            gateway_services,
        )
        from xknxeditor.app.plugins.connection.usb import (
            emi_type_name,
            mask_version_text,
            medium_name,
            rf_domain_address_text,
            supported_emi_type_names,
        )

        state = ctx.api.connection.state
        connected = state == ConnectionState.CONNECTED
        status: dict[str, Any] = {
            "state": state.value,
            "connected": connected,
            "interrupted": ctx.api.connection.interrupted,
            "controller_ip": conn.controller_ip,
            "multicast_group": conn.multicast_group,
            "routing": conn.is_routing,
            "connection_type": conn.connection_type,
            "secured": conn.secured,
            "busmonitor": ctx.api.connection.busmonitor_state.value,
            "local_device": None,
            "startup_question": conn.startup_question_open,
            "programming_mode": _programming_led(),
            "error": conn.connect_error,
            "retry": {
                "target": conn.retry_target,
                "refused": conn.retry_refusal,
                "unsecured_refused": conn.unsecured_refused,
            }
            if conn.retry_target is not None
            else None,
        }
        gateway = conn.gateway_info if connected else None
        if gateway is not None:
            status["gateway"] = {
                "name": gateway.name,
                "individual_address": str(gateway.individual_address or ""),
                "core_version": gateway.core_version,
                "services": gateway_services(gateway),
                "transports": [
                    connection_type_name(ctype)
                    for ctype, _ in conn.offered_transports()
                ],
            }
        target = conn.usb_target
        if target is not None:
            usb: dict[str, Any] = {
                "name": target.name,
                "serial_number": target.serial_number,
                "vendor_id": target.vendor_id,
                "product_id": target.product_id,
                "keeps_address": target.keeps_address,
                "local_device": conn.usb_local_device,
            }
            info = conn.usb_info if connected else None
            if info is not None:
                usb["individual_address"] = (
                    str(info.individual_address)
                    if info.individual_address is not None
                    else None
                )
                usb["max_apdu_length"] = info.max_apdu_length
                usb["bus_connected"] = info.bus_connected
                usb["emi_type"] = emi_type_name(info.emi_type)
                usb["supported_emi_types"] = supported_emi_type_names(
                    info.supported_emi_types
                )
                usb["mask_version"] = mask_version_text(info.mask_version) or None
                usb["medium"] = medium_name(info.medium) or None
                usb["local_device_access"] = info.transport_layer
                if info.transport_layer:
                    status["local_device"] = usb["individual_address"] or ""
                if info.medium is KNXMedium.RF:
                    usb["rf_domain_address"] = (
                        rf_domain_address_text(info.rf_domain_address) or None
                    )
            status["usb_interface"] = usb
        return status

    @tool("write")
    def connection_configure(
        controller_ip: str,
        multicast_group: str = "",
        routing: bool = False,
        connection_type: str = "",
    ) -> dict[str, str]:
        """Persist the gateway/connection settings. Empty or whitespace-only ``controller_ip`` /
        ``multicast_group`` strings keep their previous value; non-empty strings replace them.
        ``connection_type`` sets the transport: "tunneling" (UDP), "tunneling_tcp" (TCP, for a
        KNXnet/IP Tunnelling v2 interface) or "routing"; empty falls back to ``routing`` (True =
        routing, False = UDP tunnelling). While the project's Bus Connection is in use, a
        tunnelling type without ``controller_ip`` is for that connection only. Disconnect before
        changing an active connection's target."""
        from xknxeditor.app.plugins.connection.controller import parse_connection_type

        parsed = parse_connection_type(connection_type) if connection_type else None
        if connection_type and parsed is None:
            raise ToolError(
                f"unknown connection_type {connection_type!r}; use tunneling, "
                "tunneling_tcp or routing"
            )
        configured = ctx.run_on_ui(
            lambda: conn.configure(
                controller_ip, multicast_group, routing, connection_type=parsed
            )
        )
        return {"status": "configured", "connection_type": configured}

    @tool("read", open_world=True)
    def connection_scan(timeout: float = 6.0) -> dict[str, Any]:
        """Discover KNX gateways on the network and the KNX USB interfaces plugged into this
        computer (``timeout`` in seconds).

        Returns ``{complete, count, gateways, usb_interfaces}``; ``complete`` is false if the
        timeout elapsed while a scan was still running (the gateway list may then be
        incomplete). ``usb_interfaces``: [{name, serial_number, vendor_id, product_id,
        manufacturer}]. ``hint`` is only there when a complete scan found no gateway: what may
        keep the answers away (the network of a container, a firewall, a permission on macOS) and
        what the user can do. Connect with connection_connect_gateway(ip), which also takes an
        address the scan did not find, or connection_connect_usb(serial_number)."""
        ctx.run_on_ui(conn.scan)
        deadline = time.monotonic() + timeout
        while conn.scanning and time.monotonic() < deadline:
            time.sleep(0.1)
        return ctx.run_on_ui(_scan_results)

    def _scan_results() -> dict[str, Any]:
        # Before the gateways: a scan that ends in between would count as complete without them.
        complete = not conn.scanning
        gateways = [
            {
                "name": g.name,
                "ip": g.ip_addr,
                "port": g.port,
                "individual_address": str(g.individual_address)
                if g.individual_address
                else None,
                "supports_tunnelling": g.supports_tunnelling,
                "supports_tunnelling_tcp": g.supports_tunnelling_tcp,
                "supports_routing": g.supports_routing,
                "supports_secure": g.supports_secure,
            }
            for g in conn.gateways
        ]
        from xknxeditor.app.plugins.connection.local_network import local_network_hint
        from xknxeditor.app.plugins.connection.usb import usb_device_name

        usb_interfaces = [
            {
                "name": usb_device_name(device),
                "serial_number": device.serial_number,
                "vendor_id": device.vendor_id,
                "product_id": device.product_id,
                "manufacturer": device.manufacturer,
            }
            for device in conn.usb_devices
        ]
        result: dict[str, Any] = {
            "complete": complete,
            "count": len(gateways),
            "gateways": gateways,
            "usb_interfaces": usb_interfaces,
        }
        hint = local_network_hint() if complete and not gateways else None
        return result if hint is None else {**result, "hint": hint}

    @tool("write", open_world=True)
    def connection_connect(timeout: float = 15.0) -> dict[str, Any]:
        """Open the configured IP connection (a tunnel, or routing when connection_configure set
        it) or reuse an active one matching the saved settings. Disconnect first to change
        interface or transport. Waits for the result. A tunnel needs a gateway address:
        ``controller_ip`` of connection_status is empty before the first one is set.
        ``interrupted`` in the result is explained at connection_status."""

        def start() -> None:
            if conn.connection_type != "routing" and not conn.controller_ip.strip():
                raise ToolError(
                    "no gateway address is set; set one with connection_configure, or run "
                    "connection_scan and use connection_connect_gateway"
                )
            ctx.require_live_connection().connect()

        return start_connect(ctx, timeout, start, conn.matches_settings)

    @tool("write", open_world=True)
    def connection_retry(timeout: float = 15.0) -> dict[str, Any]:
        """Try the connection that failed again, as Retry in the Gateway menu does: the same
        interface over the same connection type, with its settings and passwords as they are now
        (``retry`` of connection_status names it). Only while ``state`` is "error". Fails without
        connecting to anything else when the interface is not plugged in any more, or when the
        configured connection or the project's connection it came from is gone or leads to another
        address. Waits for the result."""

        def start() -> None:
            state = ctx.api.connection.state
            if conn.retry_target is None:
                raise ToolError(f"no connect has failed; state: {state.value}")
            refusal = conn.retry_refusal
            if refusal is not None:
                raise ToolError(refusal)
            ctx.require_live_connection().retry()

        ctx.run_on_ui(start)
        return _await_connect(ctx, timeout)

    @tool("write", open_world=True)
    def connection_connect_gateway(
        ip: str, connection_type: str = "", timeout: float = 15.0
    ) -> dict[str, Any]:
        """Connect to a discovered gateway by IP (run connection_scan first). ``connection_type``
        picks the transport: "tunneling" (UDP), "tunneling_tcp" (TCP) or "routing"; empty uses the
        gateway's best (TCP tunnelling when it offers it, else UDP, else routing). Waits for the
        result. An open connection to the same IP and port is reused if the requested transport
        matches or is omitted. Disconnect first to change interfaces or transport."""
        from xknxeditor.app.plugins.connection.controller import parse_connection_type

        parsed = parse_connection_type(connection_type) if connection_type else None
        if connection_type and parsed is None:
            raise ToolError(
                f"unknown connection_type {connection_type!r}; use tunneling, "
                "tunneling_tcp or routing"
            )

        @ctx.with_live_connection
        def start(controller: ConnectionController) -> None:
            if not controller.connect_to_gateway_by_ip(ip, parsed):
                raise ToolError(
                    f"no scanned gateway with ip {ip!r}; run connection_scan first"
                )

        def matches() -> bool:
            gateway = next((g for g in conn.gateways if g.ip_addr == ip), None)
            if gateway is None:
                return False
            if service.connected_to_tunnel(ip, gateway.port, parsed):
                return True
            active = conn.gateway_info
            link = service.link_info
            return (
                parsed in (None, ConnectionType.ROUTING)
                and link is not None
                and link.connector == "IpRouting"
                and active is not None
                and (active.ip_addr, active.port) == (ip, gateway.port)
            )

        return start_connect(ctx, timeout, start, matches)

    @tool("write", open_world=True)
    def connection_connect_usb(
        serial_number: str = "",
        timeout: float = 15.0,
        local_device: bool | None = None,
    ) -> dict[str, Any]:
        """Connect through a KNX USB interface plugged into this computer (run connection_scan
        first): the one with ``serial_number``, the first one found when empty. Waits for the
        result; the interface is then also the one connected at the next start. The active
        interface is reused. Disconnect first to change interfaces or local device access.

        ``local_device`` true connects to the interface's own device (the KNX device the
        interface is part of, e.g. an actuator with a USB port of its own) through its cEMI
        Transport Layer instead of to the bus (local device access, needs a cEMI interface):
        only that device can then be downloaded and read, at the ``individual_address`` that
        connection_status reports. false connects to the bus; null (default) as chosen in
        Settings > Connection. A value given is kept as that choice, as the Gateway menu's
        checkbox does."""
        serial = serial_number.strip()

        @ctx.with_live_connection
        def start(controller: ConnectionController) -> None:
            if not controller.connect_to_usb_by_serial(
                serial, local_device=local_device
            ):
                raise ToolError(
                    "no scanned KNX USB interface"
                    + (
                        f" with serial number {serial_number!r}"
                        if serial_number
                        else ""
                    )
                    + "; run connection_scan first"
                )

        def matches() -> bool:
            target = conn.usb_target
            if target is None or (
                local_device is not None and local_device != conn.local_device_connected
            ):
                return False
            if serial:
                return target.serial_number == serial
            devices = conn.usb_devices
            return bool(devices) and target.matches(devices[0])

        return start_connect(ctx, timeout, start, matches)

    def _start_usb_operation[T](
        start: Callable[[ConnectionController], Future[T]],
    ) -> Future[T]:
        try:
            return ctx.run_on_ui(ctx.with_live_connection(start))
        except ValueError as err:
            raise ToolError(str(err)) from err

    @tool("write", open_world=True)
    def connection_set_usb_interface_address(
        individual_address: str, timeout: float = 30.0
    ) -> dict[str, Any]:
        """Set the individual address (e.g. "1.1.250") of the connected KNX USB interface, as
        Gateway menu > USB Interface… does: the connection is opened again and sets it
        on the interface, which keeps it (an interface that forgets it when unplugged gets it
        again on every connect). Nothing is written when the interface has that address already.
        Waits for the result and returns ``{individual_address, usb_interface}``, the latter as
        in connection_status. Fails with the reason when it is no individual address, is a
        coupler's (device address 0) or the default 15.15.255, no USB interface is connected,
        or the interface did not take it (then it is connected again with its address as it
        was, or with the one the error names when only part of it was written)."""
        future = _start_usb_operation(
            lambda controller: controller.set_usb_interface_address(individual_address)
        )
        try:
            future.result(timeout)
        except TimeoutError as err:
            raise ToolError(
                f"the individual address was not set within {timeout:g} s"
            ) from err
        except ConnectionError as err:
            raise ToolError(str(err)) from err
        return {
            "individual_address": individual_address.strip(),
            "usb_interface": connection_status().get("usb_interface"),
        }

    @tool("write", open_world=True)
    def connection_set_usb_interface_domain_address(
        domain_address: str, timeout: float = 30.0
    ) -> dict[str, Any]:
        """Set the domain address of the connected KNX RF USB interface, as the Domain Address
        row of Gateway menu > USB Interface… does. ``domain_address`` is written as lines show
        it, 4 and 8 hexadecimal digits like "0001:23456789" (project_topology lists the RF
        lines' ones). It is written to the interface on the open connection, which stays open,
        and the interface keeps it: from then on the interface sends with it and receives only
        the telegrams of devices with it. Nothing is written when the interface has that address
        already. Waits for the result and returns ``{rf_domain_address, usb_interface}``, the
        latter as in connection_status. Fails with the reason when it is no domain address, no
        USB interface or one that is not a KNX RF interface is connected, or the interface did
        not take it."""
        future = _start_usb_operation(
            lambda controller: controller.set_usb_interface_domain_address(
                domain_address
            )
        )
        try:
            future.result(timeout)
        except TimeoutError as err:
            raise ToolError(
                f"the domain address was not set within {timeout:g} s"
            ) from err
        except ConnectionError as err:
            raise ToolError(str(err)) from err
        usb: dict[str, Any] = connection_status().get("usb_interface") or {}
        return {
            "rf_domain_address": usb.get("rf_domain_address"),
            "usb_interface": usb or None,
        }

    @tool("read", open_world=True)
    def connection_check_individual_address(
        individual_address: str, timeout: float = 15.0
    ) -> dict[str, Any]:
        """Check over the open connection whether a device on the bus uses the individual
        address ``individual_address`` (e.g. "1.1.250"), as the "Address Free?" button of
        Gateway menu > USB Interface… does: a connection and a device descriptor read
        to it (NM_IndividualAddress_Check). Returns ``{individual_address, free}``; ``free`` is
        true when no device acknowledged: one that acknowledges, but does not answer, is there."""
        future = _start_usb_operation(
            lambda controller: controller.check_usb_interface_address(
                individual_address
            )
        )
        try:
            occupied = bool(future.result(timeout))
        except TimeoutError as err:
            raise ToolError(f"no result within {timeout:g} s") from err
        except Exception as err:
            raise ToolError(f"the check failed: {err}") from err
        return {"individual_address": individual_address.strip(), "free": not occupied}

    @tool("write", open_world=True)
    def connection_set_usb_local_device(
        local_device: bool, timeout: float = 30.0
    ) -> dict[str, Any]:
        """Choose local device access for USB connections, as the checkbox of Gateway menu >
        USB Interface… (and the Local Device Access setting) does: true connects to the
        interface's own device (the KNX device the interface is part of) through its cEMI
        Transport Layer instead of to the bus, false to the bus. While a USB interface is
        connected the connection is opened again that way; when that fails it is opened again
        as it was and the choice stays. Waits for the result and returns ``{local_device,
        usb_interface}``, the latter as in connection_status. Fails with the reason (e.g. the
        interface does not support the cEMI transport layer)."""
        future = _start_usb_operation(
            lambda controller: controller.set_usb_local_device(local_device)
        )
        try:
            future.result(timeout)
        except TimeoutError as err:
            raise ToolError(
                f"the connection was not switched within {timeout:g} s"
            ) from err
        except ConnectionError as err:
            raise ToolError(str(err)) from err
        return ctx.run_on_ui(
            lambda: {
                "local_device": conn.usb_local_device,
                "usb_interface": _status().get("usb_interface"),
            }
        )

    @ctx.with_live_connection
    def _ip_server_state(controller: ConnectionController) -> dict[str, Any]:
        settings = controller.ip_server_settings
        return {
            "settings": {
                "enabled": settings.enabled,
                "port": settings.port,
                "listen": settings.listen,
                "discovery": settings.discovery,
                "tcp": settings.tcp,
                "tunnel_addresses": list(settings.tunnel_addresses),
                "name": settings.name,
            },
            "running": controller.ip_server_running,
            "port": controller.ip_server_port,
            "error": controller.ip_server_error,
            "refusal": controller.ip_server_refusal(),
            "tunnels": [
                {
                    "channel": tunnel.channel,
                    "client": tunnel.client,
                    "protocol": tunnel.protocol,
                    "individual_address": tunnel.address,
                }
                for tunnel in controller.ip_server_tunnels()
            ],
            "suggested_tunnel_addresses": controller.suggest_ip_server_addresses(),
        }

    @tool("read")
    def connection_ip_server() -> dict[str, Any]:
        """The KNXnet/IP server ("USB to IP bridge") as the "KNXnet/IP Server" section of
        Gateway menu > USB Interface… shows it: other tools use the KNX USB interface the
        editor is connected through as a KNXnet/IP interface. Returns {settings {enabled, port,
        listen ("all": every network interface, "localhost": this computer only), discovery
        (answers searches), tcp (offers TCP besides UDP), tunnel_addresses, name}, running,
        port (while it runs), error (why it, turned on, does not run, else null), refusal (why it
        can't run with the connection chosen: not a USB interface, or local device access;
        else null), tunnels [{channel, client ("ip:port"), protocol ("UDP"/"TCP"),
        individual_address}], suggested_tunnel_addresses (free addresses of the interface's
        line)}."""
        return ctx.run_locked(_ip_server_state)

    @tool("write", open_world=True)
    def connection_set_ip_server(
        enabled: bool | None = None,
        port: int | None = None,
        listen: Literal["all", "localhost"] | None = None,
        discovery: bool | None = None,
        tcp: bool | None = None,
        tunnel_addresses: list[str] | None = None,
        name: str | None = None,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        """Change the KNXnet/IP server's settings, as Apply in the "KNXnet/IP Server" section of
        Gateway menu > USB Interface… does; parameters left out keep their value. ``enabled``
        turns it on or off: on, it opens a network listener on ``port`` (3671 by default) of
        every network interface (``listen`` "all") or of this computer only ("localhost"), and
        runs while the editor is connected to the bus through a KNX USB interface (not with
        local device access); it starts at once when connected, and again on every connect.
        ``tunnel_addresses`` are the individual addresses of its tunnels, one per tunnel: free
        addresses of the interface's line, no device of the project (see
        suggested_tunnel_addresses of connection_ip_server). The settings are kept. Waits until
        it runs or stopped and returns the state as connection_ip_server. Fails with the reason
        for settings that can't be used, or when it does not start (e.g. the port is in use)."""
        from dataclasses import replace

        @ctx.with_live_connection
        def configure(controller: ConnectionController) -> Future[None]:
            current = controller.ip_server_settings
            settings = replace(
                current,
                enabled=current.enabled if enabled is None else enabled,
                port=current.port if port is None else port,
                listen=current.listen if listen is None else listen,
                discovery=current.discovery if discovery is None else discovery,
                tcp=current.tcp if tcp is None else tcp,
                tunnel_addresses=current.tunnel_addresses
                if tunnel_addresses is None
                else tuple(address.strip() for address in tunnel_addresses),
                name=current.name if name is None or not name.strip() else name.strip(),
            )
            return controller.configure_ip_server(settings)

        try:
            future = ctx.run_locked(configure)
        except ValueError as err:
            raise ToolError(str(err)) from err
        try:
            future.result(timeout)
        except TimeoutError as err:
            raise ToolError(
                f"the KNXnet/IP server did not start or stop within {timeout:g} s"
            ) from err
        except ConnectionError as err:
            raise ToolError(str(err)) from err
        return ctx.run_locked(_ip_server_state)

    def _refuse_during_operation(interrupt_operation: bool) -> None:
        """Refuse to close the connection a bus operation runs on, unless the client asked
        for that."""
        operation = ctx.require_live_connection().operation_on_connection
        if operation is not None and not interrupt_operation:
            raise ToolError(
                f"a bus operation uses the connection ({operation}): closing it now would cut "
                "the operation off, and a download would leave its device partially loaded. "
                "Wait until it has ended (connection_operations) or cancel it "
                "(connection_cancel_operations); interrupt_operation=true closes the "
                "connection all the same"
            )

    @tool("write", open_world=True)
    def connection_switch_type(
        connection_type: str,
        timeout: float = 15.0,
        interrupt_operation: bool = False,
    ) -> dict[str, Any]:
        """Reconnect the open connection to the same gateway over another connection type, as
        the Gateway menu's radio buttons do: "tunneling" (UDP), "tunneling_tcp" (TCP) or
        "routing", one of the gateway's ``transports`` in connection_status. Waits for the
        result; switching to the type in use changes nothing. Refused while bus operations run
        or wait (see connection_operations), as in the menu; ``interrupt_operation`` true
        switches all the same, which cuts a running download off partway and can leave its
        device partially loaded."""
        from xknxeditor.app.plugins.connection.controller import (
            connection_type_name,
            parse_connection_type,
        )

        parsed = parse_connection_type(connection_type)
        if parsed is None:
            raise ToolError(
                f"unknown connection_type {connection_type!r}; use tunneling, "
                "tunneling_tcp or routing"
            )

        def switch() -> None:
            if not conn.connected:
                raise ToolError("not connected; connect first")
            offered = [ctype for ctype, _ in conn.offered_transports()]
            if parsed not in offered:
                names = ", ".join(connection_type_name(c) for c in offered) or "none"
                raise ToolError(f"the gateway offers only: {names}")
            if connection_type_name(parsed) == conn.connection_type:
                return
            _refuse_during_operation(interrupt_operation)
            ctx.require_live_connection().switch_connection_type(parsed, interrupt=True)

        ctx.run_on_ui(switch)
        return _await_connect(ctx, timeout)

    @tool("write", open_world=True)
    def connection_disconnect(interrupt_operation: bool = False) -> dict[str, Any]:
        """Disconnect from the bus. Returns the resulting connection state. Refused while bus
        operations run or wait (see connection_operations), where the editor asks the user;
        ``interrupt_operation`` true disconnects all the same, e.g. when an operation hangs. That
        cuts a running download off partway and can leave its device partially loaded.

        A lamp or sensor that a DALI identify tool or the editor made blink is stopped first, on
        the connection still open; ``state`` stays "disconnecting" meanwhile, a few seconds at
        most when its gateway does not answer (the log then names it)."""

        def disconnect() -> ConnectionState:
            _refuse_during_operation(interrupt_operation)
            ctx.require_live_connection().disconnect(interrupt=True)
            return service.state

        return {"status": "disconnecting", "state": ctx.run_on_ui(disconnect).value}

    @tool("destructive", open_world=True)
    def connection_program_linked_devices(
        group_address_id: int | None = None,
        group_address: str | None = None,
        group_address_ids: list[int] | None = None,
        group_addresses: list[str] | None = None,
        scope: LinkedScope = "PARTIAL",
        pending_only: bool = False,
    ) -> dict[str, Any]:
        """Queue a download of every device with a group object linked with a group address, as
        "Program Linked Devices" in the Group Addresses tree does. Pass one group address as
        ``group_address_id`` OR ``group_address`` (its printed address like "10/1/2"), or several
        as ``group_address_ids`` and/or ``group_addresses``. Each device is programmed once, in the
        order of the individual addresses. ``scope``: PARTIAL (default: what each device still
        needs since its last download) or FULL, as for connection_program_device.
        ``pending_only`` leaves out the devices that need no download.

        It WRITES to the real devices, which project_undo does not take back; run it only when the
        user asked for it. Needs an open connection, and Block Bus Writes off.

        It does not wait for the downloads: they run one after the other in the editor's
        operations queue, labelled MCP, where the user sees and can cancel them. Follow them with
        connection_operations by their ``operation_id``, also for a question one of them waits
        with, and cancel them with connection_cancel_operations. Do not call it again while they
        run. A device that needs a decision first (e.g. the manufacturer's plugin or its
        device certificate) fails there with the reason: program it with
        connection_program_device.

        Returns {scope, operations, left_out}. ``operations``: [{operation_id, node_id,
        device_address, name, scope, state, message}], ``scope`` the one PARTIAL resolved to,
        ``state`` "failed" with the reason in ``message`` when it was refused at once (e.g.
        another download of the device waits or runs already). ``left_out``: the linked devices
        that cannot be programmed, [{node_id, device_address, name, reason}], reason
        "no_product_data", "no_application" (nothing to program) or "no_address"
        (project_set_individual_address)."""
        from xknxeditor.app.plugins.connection.messages import S as CONNECTION_S
        from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP
        from xknxeditor.download.scope import DownloadScope

        def queue_all() -> dict[str, Any]:
            require_project(ctx)
            project = ctx.api.project
            single = group_address_id is not None or group_address is not None
            several = bool(group_address_ids or group_addresses)
            if single and several:
                raise ToolError(
                    "pass one group address (group_address_id or group_address) or several "
                    "(group_address_ids and/or group_addresses), not both"
                )
            ids = (
                [require_group_address_id(project, group_address_id, group_address)]
                if single
                else require_group_address_ids(
                    project, group_address_ids, group_addresses
                )
            )
            if service.writes_blocked():
                raise ToolError(CONNECTION_S.REFUSED_WRITES_BLOCKED)
            _ensure_connected()
            queue = ctx.api.queue_program
            if queue is None:
                raise ToolError("the Operations panel is not available here")
            linked = project.linked_devices(ids, pending_only=pending_only)
            if linked is None:
                raise ToolError("the project is busy; try again")
            items = [
                queue(device.node_id, DownloadScope[scope], origin=ORIGIN_MCP)
                for device in linked
                if device.obstacle is None
            ]
            return {
                "scope": scope,
                "operations": [
                    {
                        "operation_id": item.operation_id,
                        "node_id": item.node_id,
                        "device_address": item.address,
                        "name": item.name,
                        "scope": item.scope.name if item.scope else None,
                        "state": item.state.value,
                        "message": item.message,
                    }
                    for item in items
                    if item is not None
                ],
                "left_out": [
                    {
                        "node_id": device.node_id,
                        "device_address": device.individual_address or None,
                        "name": device.name,
                        "reason": device.obstacle,
                    }
                    for device in linked
                    if device.obstacle is not None
                ],
            }

        return ctx.run_locked(queue_all)

    @tool("destructive", open_world=True, queued=True)
    def connection_program_device(
        node_id: int | None = None,
        device_address: str | None = None,
        scope: Scope | None = None,
        timeout: float = 300.0,
        without_plugin: bool = False,
        current_address: str | None = None,
        use_serial_number: bool = False,
        mcp_ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Download the device onto the bus (``timeout`` seconds). Identify it by ``node_id`` OR
        ``device_address`` (its individual address in the PROJECT, like "1.0.30"); pass exactly
        one. Needs an open connection, a project individual address, and the device physically on
        the bus; secure devices need a matching loaded keyring. Bus changes are NOT undoable with
        project_undo, and a failure or timeout may leave partial changes.

        A project switch or a change to the device's address or application before the operation
        starts cancels the download. If the target changes after the write, the status is not saved.
        If waiting for a busy project times out after the write, only recording the result is
        pending. In both cases the device WAS programmed. Check the project or Operations.
        Do not retry the download. Another call writes to the bus again.

        ALREADY-programmed device: run connection_evaluate_device once to preview the diff, then
        program with the scope matching your change. NEW device: assign its address first
        (project_set_individual_address, then connection_assign_individual_address with the device in
        programming mode), then program with scope FULL.

        ``scope`` (default FULL) selects which loadable parts run; the procedure may reload/restart
        the device, so do not assume only changed bytes are written:
        - PARTIAL: what the device still needs since its last download, as the editor's Partial
          download: FULL for a device whose individual address is not loaded, APPLICATION for one
          whose application program is not, else the parameters and/or the group communication
          that changed (the parameters when nothing changed), plus the IP settings of an IP device
          when they changed. The usual scope after editing an already-programmed device.
        - PARAMETERS: parameter values only.
        - GROUP_COMMUNICATION: the group-address link tables (address/association/group-object).
        - PARAMETERS_AND_GROUP_COMMUNICATION: both of the above — the scope for a change that touches
          parameters AND links (e.g. changing a push-button function type AND relinking its objects).
        - APPLICATION: the complete application load — parameters, com-object table, AND the
          group-address link tables (like FULL, without the standalone address-assignment step).
        - FULL: the full application load; for a device not yet answering it can also assign the
          project address first (optionally via ``use_serial_number``).
        - UNLOAD: remove the application. After unloading a coupler, group telegrams may no longer
          pass between the lines until it is programmed again. UNLOAD_ALL also resets the device's individual
          address to the unloaded address of its mask (15.15.255, for a TP, RF or IP coupler
          15.15.0): by the serial number it reads from the device, else it switches the device's programming mode on and writes the address to it
          (no button press needed). A device with KNX Data Secure is reset to its factory state
          instead (UNLOAD_ALL: with its address; it uses its FDSK again, so its next secure
          download needs its device certificate). When it does not confirm that reset, the
          project keeps its Tool Key and serial number, as it may not have been reset; the parts
          count as not loaded either way.
        - INDIVIDUAL_ADDRESS: write ONLY the project address to the single device in programming mode
          (waits until its programming button is pressed, up to ``timeout``); refused when another
          device already uses the address, and when several devices are in programming mode (as in
          every scope that writes an address: the error names the ones that answered). For a device
          commissioned with KNX Data Secure the serial number of the pressed device is compared
          with the project's first; when it is another one, the download asks as described below
          for a download of the application. OVERWRITE_INDIVIDUAL_ADDRESS writes it to the device
          currently answering at ``current_address`` (required), switching it to programming mode
          remotely.

        A device of another type than the project's (its mask version does not fit the application)
        is not loaded or unloaded: the call fails with the mask version that answered and the
        expected one. Check which device uses the address before retrying.

        A device of another manufacturer than the application's gets nothing of the application
        either: the call fails and names both manufacturers (not compared for mask 0701, a BCU 1,
        an unload, an address download and a device that does not tell its manufacturer). A new
        device has its individual address by then.

        A download of a part also fails before it writes anything when the application program in
        the device, or the product's PEI program, is not completely loaded, e.g. after an
        interrupted download: the error names the load state, and the project marks the application
        as not loaded: program with scope APPLICATION then (PARTIAL does so by itself).
        When another application is loaded in the device, the call fails too, but marks nothing.

        A download of a part fails before it writes anything when the device tells that its address
        table or association table is not loaded and that part does not load it. The error names the
        table, and the project marks the application as not loaded: program with scope APPLICATION
        then (PARTIAL does so by itself).

        A FULL download of a device that answers at its address reads its serial number, and the
        project records it when it has none for the device. When the project has another one, every
        download of the application or a part of it asks before it writes anything
        (awaiting_serial_number_answer in connection_operations, answered with
        connection_answer_serial_number; after a yes the download starts again: one of the parameters
        or the group communication, also from PARTIAL, as APPLICATION, which loads everything but
        the individual address into that device, any other with the same scope). It starts again as
        a new operation: this call then ends with an error that names its ``operation_id``. That is
        no failure: do not download again, but look at that operation with connection_operations.
        When the project was closed or the device changed while the question was open, nothing is
        taken over and nothing starts, and the error says so. Without the
        editor's operations queue it fails and names both numbers. A question nobody answers ends
        the call after ``timeout``; the error then names it. An UNLOAD or UNLOAD_ALL does not ask:
        it fails before it writes anything and names both numbers. Check then that it is the right
        device, or correct the number with project_set_serial_number. A device that does not tell
        its serial number is loaded and unloaded without the comparison.

        A download of the parameters of a Gira / Insta DALI gateway asks before the gateway would
        forget lamps or sensors the project does not know (awaiting_overwrite_answer with
        devices_to_forget in connection_operations, answered with connection_answer_overwrite);
        connection_gira_dali_sync takes those of one DALI line over into the project first. Without the editor's
        operations queue the download fails then.

        A FULL download gives the address to a new device only when no device answers there. It
        fails when the device at the address refuses the connection (busy with another one: retry
        later) or accepts none of the project's keys (check which device uses the address).

        ``use_serial_number`` addresses the device by its project serial (project_set_serial_number)
        instead of programming mode — for INDIVIDUAL_ADDRESS, or a FULL commissioning download of a
        device that does not answer at its address yet. Refused when another device of the project
        has the same serial number, as that one could get the address (a FULL download of a device
        that answers at its address runs): correct the wrong number with project_set_serial_number, or
        program without use_serial_number, with the device in programming mode. A device on a KNX RF line gets the line's
        domain address with its individual address (also when its own is unknown; by serial number
        and with Data Secure keys secured), and a KNX RF USB interface gets that domain address
        before the download; a new KNX IP device addressed by serial number gets the routing
        multicast address (with the backbone key when it is secured). The project's couplers on
        the way are opened for that time: a TP/RF media coupler passes the commissioning on (in
        KNX RF Multi towards RF Multi devices), a KNXnet/IP router routes its system broadcasts,
        and a coupler that blocks traffic as Security Proxy lets it through (a coupler that can't
        be reached fails it). A device that needs the manufacturer's plugin for its download (its
        hardware is NoDownloadWithoutPlugin, or the plugin keeps the configuration or may write
        more than the standard download) is refused unless ``without_plugin=true``, set only after the user
        explicitly confirmed programming it without the manufacturer's plugin.

        The programming runs in the editor's operations queue, labelled MCP: the user sees it there
        and in its history, it waits behind operations already queued, and the user can cancel it
        (the call then fails with the cancel message, unless the reset of an unload was sent
        already). A waiting or running download reserves its
        device against competing downloads and configuration edits until it ends, including while
        cancellation is pending. Check connection_operations before retrying.
        While it runs it reports the load control's
        progress, so a progress-capable client can show a bar. Returns {status, node_id, scope}: the
        scope that ran (for PARTIAL the one it resolved to). ``status`` is "programmed", or
        "not_confirmed" for an UNLOAD or UNLOAD_ALL whose reset the device did not confirm (some
        devices ignore it, others restart without confirming), also because ``timeout`` or the user
        ended the wait for its answer: check the device, e.g. with connection_read_device_info.
        "restart_not_confirmed" and "restart_not_taken": everything was written, but the
        connection was disturbed when the device was restarted, so it may not have restarted, or
        it did not take the restart and is still running as before. Check the device, and use
        connection_restart_device if it did not restart; do not program it again."""

        def read_capabilities(device: Device) -> PluginCapabilities | None:
            return ctx.run_locked(lambda: ctx.api.project.plugin_capabilities(device))

        requested = _resolve_scope(scope)
        device, target, serial = _program_target(
            node_id, device_address, by_serial=use_serial_number
        )
        if not requested.individual_address_only:
            try:
                capabilities = read_capabilities(device)
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            if capabilities is not None and capabilities.programming_error:
                raise ToolError(capabilities.programming_error)
        group_communication = _programmable_device(device)
        nid = device.node_id

        def prepare() -> PartialDownload:
            # A router may need a backbone key first, which a partial download writes then.
            ctx.api.project.prepare_backbone_key()
            return ctx.api.project.download_parts(nid, requested)

        parts = ctx.run_locked(prepare)
        resolved = parts.scope
        if resolved.name == "OVERWRITE_INDIVIDUAL_ADDRESS" and not current_address:
            raise ToolError("OVERWRITE_INDIVIDUAL_ADDRESS needs current_address")
        if use_serial_number:
            if resolved.name not in ("INDIVIDUAL_ADDRESS", "FULL"):
                raise ToolError(
                    "use_serial_number applies to INDIVIDUAL_ADDRESS and FULL only"
                )
            if serial is None:
                raise ToolError(
                    f"device {nid} has no serial number; set one with "
                    "project_set_serial_number"
                )
            operations = ctx.api.operations
            # A full download needs the serial number only when no device answers at the address:
            # the operation is refused then.
            if (
                requested.individual_address_only
                and operations is not None
                and (
                    owner := ctx.run_locked(
                        functools.partial(operations.address_serial_owner, nid, serial)
                    )
                )
            ):
                raise ToolError(
                    f"device {owner} has the same serial number in the project, so it could get "
                    f"the address of device {nid}; correct the wrong number with "
                    "project_set_serial_number, or program without use_serial_number, with the "
                    "device in programming mode"
                )
        from xknxeditor.app.device_plugins import (
            PluginConfirmation,
            download_needs_plugin_confirmation,
            plugin_confirmation,
        )

        if (
            not resolved.individual_address_only
            and not without_plugin
            and download_needs_plugin_confirmation(
                device, read_capabilities=read_capabilities
            )
        ):
            reason = {
                PluginConfirmation.HARDWARE: "its hardware is marked NoDownloadWithoutPlugin",
                PluginConfirmation.CONFIGURATION: (
                    "the standard download would overwrite the configuration this device keeps "
                    "only in the manufacturer's plugin, so the device would lose its settings"
                ),
                PluginConfirmation.INCOMPLETE: (
                    "the plugin may write more to the device than the standard download, which is "
                    "enough only for a device already programmed with the plugin and not unloaded "
                    "since"
                ),
            }[plugin_confirmation(device)]
            raise ToolError(
                f"device {nid} must be programmed with the manufacturer's plugin ({reason}); "
                "pass without_plugin=true only if the user explicitly confirmed programming it anyway"
            )
        from xknxeditor.app.device_info import serial_from_project
        from xknxeditor.app.plugins.connection.service import DeviceCertificateRequired
        from xknxeditor.download.errors import PartialDownloadError
        from xknxeditor.download.partial import GroupTablesNotLoaded, ProgramNotLoaded
        from xknxeditor.proj import ProjectPasswordRequired

        try:
            tool_key = ctx.run_locked(lambda: ctx.api.project.download_tool_key(device))
        except ProjectPasswordRequired as exc:
            raise ToolError(
                "the device is commissioned securely: set a project password first"
            ) from exc

        def programmed(result: object) -> dict[str, Any]:
            unconfirmed = getattr(result, "reset_unconfirmed", False)
            return {
                "status": "not_confirmed"
                if unconfirmed
                else _restart_status(result) or "programmed",
                "node_id": nid,
                "scope": resolved.name,
            }

        address = device.individual_address
        item = _run_queued(
            target,
            requested,
            timeout,
            address,
            mcp_ctx,
            without_plugin=without_plugin,
            current_address=current_address,
            serial_number=serial,
        )
        if item is not None:
            return programmed(item.result)

        # Prepare and start under one lock. Wait for the bus only after releasing it.
        def start() -> tuple[Future[Any] | None, IpSecureConfig | None]:
            project = ctx.api.project
            project.require_unchanged()
            info = project.get_device_info(nid)
            stored = serial_from_project(info.serial_number) if info else None
            ip_secure = project.download_ip_secure(device, parts, service.keyring)
            future = service.program_device(
                device,
                resolved,
                group_communication,
                without_plugin=without_plugin,
                current_address=current_address,
                serial_number=serial,
                project_serial_number=stored,
                ip_config=project.download_ip_config(device, parts),
                tool_key=tool_key,
                ip_secure=ip_secure,
                disable_security=project.download_disables_security(device),
                routing_blocking=project.download_routing_blocking(device),
            )
            return future, ip_secure

        try:
            future, ip_secure = _for_target(target, start)
        except DeviceCertificateRequired as exc:
            raise _certificate_error(nid) from exc
        if future is None:
            raise _not_started("programming")
        # Headless (no queue): report this device's download progress, scoped to its address so a
        # request that starts right after this one hands over the bus cannot be reported here.
        try:
            result = _await(
                future,
                timeout,
                "programming",
                _download_progress(service, mcp_ctx, address),
            )
        except Exception:
            error = (
                future.exception() if future.done() and not future.cancelled() else None
            )
            if isinstance(error, PartialDownloadError):
                key_loaded, key_sent = error.tool_key_loaded, error.tool_key_sent
                # Why the download failed is what the client has to know.
                with contextlib.suppress(ToolError):
                    _for_target(
                        target,
                        lambda: ctx.api.project.record_interrupted_download(
                            nid,
                            resolved.value,
                            medium_config=parts.medium_config,
                            tool_key=tool_key,
                            tool_key_loaded=key_loaded,
                            tool_key_sent=key_sent,
                        ),
                        completed=True,
                    )
            # Not for its base class DifferentProgramLoaded; see OperationsService.
            if isinstance(error, GroupTablesNotLoaded | ProgramNotLoaded):
                with contextlib.suppress(ToolError):
                    _for_target(
                        target,
                        lambda: ctx.api.project.record_application_not_loaded(nid),
                        completed=True,
                    )
            raise
        # Of an address download; see OperationsService.
        serial = (
            result
            if isinstance(result, bytes)
            else getattr(result, "serial_number", None)
        )
        mac = getattr(result, "mac_address", None)

        def record() -> None:
            project = ctx.api.project
            try:
                project.record_download(
                    nid,
                    resolved.value,
                    serial,
                    mac,
                    medium_config=parts.medium_config,
                    result=result,
                    filter_table=group_communication.filter_table
                    if group_communication
                    else None,
                )
            finally:
                # As in OperationsService: also when the rest is refused.
                project.record_secure_download(device, result, tool_key)
            if ip_secure is not None and getattr(result, "secured", False):
                project.record_ip_secure_download(device, ip_secure)

        _for_target(target, record, completed=True)
        return programmed(result)

    @tool("read", open_world=True, queued=True)
    def connection_evaluate_device(
        node_id: int | None = None,
        device_address: str | None = None,
        scope: Scope | None = None,
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        """Preview what a download would change on an ALREADY-programmed device, without changing it.
        Identify the device by ``node_id`` OR ``device_address`` (its individual address like
        "1.0.30"); pass exactly one.

        Compares only planned writes: unused reserved memory and, for PowerTool, PID 27
        length/CRC are not compared. A match applies to the compared bytes and properties.
        Reads the live device point-to-point and diffs it against the generated image. Needs an open
        connection and the device answering at its project individual address — a device that does not
        respond (e.g. a virgin/unprogrammed one) fails, so skip this and program a NEW device directly
        with scope FULL. ``scope`` defaults to FULL; the individual-address scopes are rejected.
        ``timeout`` in seconds: it reads about as much as the download writes, so a large application
        through an interface with short frames takes minutes, like its download. A preview that does
        not end in time is canceled and frees the bus; nothing was written. It runs in the
        editor's operations queue, labelled MCP, like "Test Programming" in the editor: it waits
        behind the operations already queued (the wait counts toward ``timeout``), and the user can
        cancel it. A project switch or a change to the device's address or application before
        the operation starts prevents the preview. It never writes to the device.

        Returns {node_id, result, project_changed, not_downloaded, changed_bytes, config_bytes, default_bytes, runtime_bytes, config_locations,
        changed_segments, changed_properties, load_states, not_loaded, not_compared, summary,
        locations}. ``result`` says what the test found as a whole: "match", "only_benign" (only
        differences without a meaning: the device carries the configuration), "different" (a
        configured value differs), "not_loaded" (the bytes match, but the device does not run
        them), "incomplete" (no configured difference, but ``not_compared`` lists what could not
        be compared) or "nothing_compared" (e.g. an unload scope). Only the first two say that
        the device carries the configuration. ``project_changed`` is true when the project was
        changed while the test ran: the result may be outdated, run it again. ``not_downloaded`` is
        null, or says why "Test Programming" in the editor refuses this device at the moment: the
        project was edited since it was opened and the device may not hold those edits yet, so
        differences can be your own edits, not a fault of the device. ``not_compared``
        lists the memory {memory, size, unread_bytes} the device did not return all bytes of and
        the properties {object, property, size, unread_bytes} it returned no value for, and the
        function properties {object, property, function_property: true} the download calls (object
        as in ``locations``, "type 11 #2" is the second object of type 11). The test never calls
        them, as a call can change the device, so for such a device "incomplete" is the best
        possible result, also right after a download.
        ``changed_bytes`` is the raw total; it is split
        into three classes, and ONLY ``config_bytes`` is a real configuration change you would push:
        - config_bytes: bytes carrying a configured parameter value / a property write (flags, tables).
        - default_bytes: bytes merely reset to the application default (the device holds an older value),
          the flag byte of a group object whose communication flag is off in the device and in the
          download (unused either way; another tool may have written its other flags differently),
          or a property the load procedure writes with its own fixed value that no parameter sets,
          marked "(fixed value)" in the summary (the device's application may keep its own value
          there, e.g. a coupler's routing settings among its parameters in memory) — benign.
        - runtime_bytes: bytes the device firmware manages itself (e.g. a download counter, or a
          handshake property the procedure writes with different values, marked "(procedure step)"
          in the summary) — benign, and they typically never converge to zero even right after a
          successful download.
        So a non-zero ``changed_bytes`` with ``result`` "only_benign" means the device already carries
        the configuration; do not treat that as a pending change. When ``not_loaded`` names a part: a device that was unloaded, or whose download ended before its
        end, can hold every byte and still not run them. It needs connection_program_device with
        scope FULL. ``load_states`` has the load state of each part the full download loads
        (application_program, address_table, association_table, group_object_table, and
        filter_table of a coupler: until that is loaded, the coupler may pass on no group
        telegrams between the lines): "loaded",
        "unloaded", "loading", "error", "unloading", "load_completing", or "unknown" when the device
        does not tell it (no answer, or mask 0700; no sign of a problem). ``not_loaded`` lists
        the parts with a known state other than "loaded". Both are empty for an unload scope and a
        device without load states, such as an older coupler. changed_segments/
        changed_properties are counts and do not describe unload/restart or address-reset effects.
        ``differences`` tells what the config_bytes mean, as the pre-flight window does; look here
        first, before a download overwrites a value changed at the device:
        - settings: {ref_id, label, path (its channel and pages), device_value, project_value,
          device_text, project_text (as shown, with the unit)} per parameter with another value.
          device_value is null where the device tells none, with the reason: "invalid" (its bits
          are no value of the parameter), "partly" (they are only a part of the value; for both
          device_text has them in hex) or "not_read" (it returned nothing there).
          hidden: true for one the parameter view does not show, shared_memory:
          true when other settings use the same memory: a device set up differently holds one of
          theirs there. ref_id is that of project_get_parameter.
        - links: {object_number, object_name ("" when not known), group_address,
          group_address_name, device, project} with device and project "sending", "receiving" or
          "not_linked", and only_in: "device" or "project" for a link of only one of them. An entry
          without object_number is an address of the group address table without a link.
        - group_objects: {object_number, object_name, device, project} per group object with other
          flags, priority or length, in the letters of the Group Objects tab.
        - unassigned: {memory or object and property, offset, current, planned} (hex) per run of
          bytes that belongs to none of these as far as the editor knows.
        ``locations`` lists every changed location, as the pre-flight window does: a memory segment
        as {memory: "0x4400", ...} (with user_memory: true in the user memory and
        filter_table: true in a coupler's filter table, each an address space of its own) or a property write as {object: "5" (index) or "type 40960"
        (addressed by type), property: PID, ...}, each with size, changed_bytes, category ("config",
        "default" or "runtime", as above; the most significant class of its bytes) and changes:
        [{offset, current, planned, category}] per changed range, offset from the location's start,
        the device's (current) and the download's (planned) bytes in hex and the class of these
        bytes (a range is split where the class changes). Memory written by more than one
        segment of the image is one location: each byte is listed and counted once.

        A compare of the procedure that checks the device's reaction to one of its own writes (e.g.
        the load state after an unload) is not checked: the preview writes nothing."""
        device, target, _ = _program_target(node_id, device_address)
        group_communication = _programmable_device(device)
        requested = _resolve_scope(scope)
        parts = ctx.run_locked(
            lambda: ctx.api.project.download_parts(device.node_id, requested)
        )
        resolved = parts.scope
        if resolved.individual_address_only:
            raise ToolError("an individual address download cannot be evaluated")
        from xknxeditor.app.plugins.project.preflight_names import (
            TestedProject,
            explain,
            project_tested_with,
        )
        from xknxeditor.app.programming import (
            classify_preflight,
            parameter_driven_bits,
            preflight_verdict,
            runtime_managed_addresses,
        )

        # What classes the differences, of the project the test starts with: an edit meanwhile
        # must not turn a configured difference into a default. They read the device UI, so
        # they run on the UI thread.
        runtime_addresses, driven_bits, state_key, tested, not_downloaded = (
            ctx.run_locked(
                lambda: (
                    runtime_managed_addresses(device),
                    parameter_driven_bits(device),
                    ctx.api.project.state_key(),
                    project_tested_with(ctx.api.project, device),
                    ctx.api.project.test_programming_refusal(device.node_id),
                )
            )
        )
        queued = _run_queued(target, requested, timeout, test=True)
        if queued is not None:
            report = queued.result
            if queued.test_view is not None:
                # It waited in the queue: the project as it was when the test started.
                runtime_addresses = queued.test_view.runtime
                driven_bits = queued.test_view.driven
                state_key = queued.test_view.state_key
                tested = queued.test_view.project
                # The list of operations does not hold on to it.
                queued.test_view = replace(queued.test_view, project=TestedProject())
        else:
            # Run evaluate_device under the lock on the UI thread: its synchronous security
            # lookup reads the non-thread-safe project session and must not run on this MCP
            # worker thread. The bus Future is awaited outside the lock below.
            ip_config = ctx.run_locked(
                lambda: ctx.api.project.download_ip_config(device, parts)
            )
            future = _for_target(
                target,
                lambda: service.evaluate_device(
                    device, resolved, group_communication, ip_config
                ),
            )
            if future is None:
                raise _not_started("the evaluation")
            report = _await(future, timeout, "the evaluation")
        # Classify the raw changed bytes (config vs. benign default/runtime) with the same logic
        # the GUI pre-flight uses.
        classes = classify_preflight(report, runtime_addresses, driven_bits)
        return {
            "node_id": device.node_id,
            "result": preflight_verdict(report, classes),
            "project_changed": ctx.run_locked(ctx.api.project.state_key) != state_key,
            "not_downloaded": not_downloaded,
            "changed_bytes": report.total_changed_bytes,
            "config_bytes": classes.config_bytes,
            "default_bytes": classes.default_bytes,
            "runtime_bytes": classes.runtime_bytes,
            "config_locations": classes.config_locations,
            "changed_segments": len(report.changed_segments),
            "changed_properties": len(report.changed_properties),
            "load_states": {
                p.part.value: "unknown" if p.state is None else p.state.name.lower()
                for p in report.load_states
            },
            "not_loaded": [p.part.value for p in report.not_loaded],
            "not_compared": preflight_not_compared(report),
            "summary": report.summary(),
            "differences": preflight_differences(
                explain(report, runtime_addresses, driven_bits, tested), tested
            ),
            "locations": preflight_locations(report, runtime_addresses, driven_bits),
        }

    @tool("destructive", open_world=True, queued=True)
    def connection_assign_individual_address(
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Write the device's project individual address to the single device currently in
        programming mode. Identify the project device by ``node_id`` OR ``device_address`` (the
        address it has in the project, which is the one written); pass exactly one. Needs an open connection and an unused project address set beforehand with
        project_set_individual_address (this does not check address occupancy); exactly one device
        must be in programming mode. When several are, nothing is written and the error names those
        that answered: their addresses, with name and room where the project has a device there, and
        whether new devices (15.15.255) are among them. This bus change is NOT undoable. ``timeout`` in seconds. When
        that device has another serial number than the project's, its other parts count as not
        loaded (pending_download_parts), which project_undo does not take back.

        For a device commissioned with KNX Data Secure whose serial number the project has, the
        device in programming mode is compared first. Another one is asked about before anything
        is written (awaiting_serial_number_answer in connection_operations, answered with
        connection_answer_serial_number); a question nobody answers ends the call after
        ``timeout``. Without the editor's operations queue it fails and names both numbers.
        One that does not tell its serial number is refused, unless it and the project's device
        are both new: then the project's device gets the address, by its serial number.

        It runs in the editor's operations queue, labelled MCP, like connection_program_device with
        scope INDIVIDUAL_ADDRESS: it waits until a device is in programming mode (its programming
        button pressed), up to ``timeout``, and the user can cancel it. A project switch or a change
        to the device's address or application before the operation starts prevents the write.
        If the target changes after the write, the status is not saved. If waiting for a busy
        project times out after the write, only recording the result is pending. In both cases
        the address WAS programmed. Check the project or Operations. Do not retry the assignment.
        Another call writes to the bus again. Returns {status, node_id, address}: ``status`` is
        "assigned", or "restart_not_confirmed" when the device has the address, but may not have
        restarted, so it may still be in programming mode: check it before another device gets an
        address."""
        _ensure_connected()
        device, target, _ = _program_target(node_id, device_address)
        nid = device.node_id
        if not device.individual_address:
            raise ToolError(
                f"device {nid} has no individual address; set one with "
                "project_set_individual_address first"
            )
        from xknxeditor.app.device_info import serial_from_project
        from xknxeditor.download.scope import DownloadScope

        item = _run_queued(target, DownloadScope.INDIVIDUAL_ADDRESS, timeout)
        if item is not None:
            return {
                "status": _restart_status(item.result) or "assigned",
                "node_id": nid,
                "address": device.individual_address,
            }

        def start() -> Future[Any] | None:
            project = ctx.api.project
            project.require_unchanged()
            info = project.get_device_info(nid)
            return service.assign_individual_address_for_device(
                device, serial_from_project(info.serial_number) if info else None
            )

        future = _for_target(target, start)
        if future is None:
            raise _not_started("the assignment")
        result = _await(future, timeout, "the assignment")
        serial = result if isinstance(result, bytes) else None
        _for_target(
            target,
            lambda: ctx.api.project.record_download(nid, "ia", serial),
            completed=True,
        )
        return {
            "status": "assigned",
            "node_id": nid,
            "address": device.individual_address,
        }

    @tool("read", open_world=True)
    def connection_read_programming_mode_devices(
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        """Read the individual addresses of devices currently in programming mode (needs a connection)."""
        future = service.read_programming_mode_devices()
        if future is None:
            raise _not_started("the read")
        addresses = {str(a) for a in _await(future, timeout, "the read")}
        return {"addresses": sorted(addresses, key=address_order)}

    @tool("destructive", open_world=True, queued=True)
    def connection_restart_device(
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Restart the device over the bus: a basic restart, which changes nothing in the device.
        Identify it by ``node_id`` OR ``device_address`` (its individual address like "1.0.30");
        pass exactly one. Needs an open connection and the device's individual address; a
        securely commissioned device is restarted with its Tool Key. It runs in the editor's
        Operations queue (after the operations already waiting there) and shows in its history.
        Returns {status, node_id}. ``status`` is "restarted", or "restart_not_confirmed" when the
        restart was sent, but the connection was disturbed, so the device may not have restarted
        (also when it is the interface of the connection): check it before another restart. A
        device that does not take the restart is an error."""
        _ensure_connected()
        device = _device(node_id, device_address)
        if not device.individual_address:
            raise ToolError(f"device {device.node_id} has no individual address")
        item = run_queued_action(ctx, device.node_id, "restart", timeout)
        if item is not None:
            unconfirmed = item.result
        else:
            future = ctx.run_locked(lambda: service.restart_device(device))
            if future is None:
                raise _not_started("the restart")
            unconfirmed = _await(future, timeout, "the restart")
        return {
            "status": "restart_not_confirmed"
            if isinstance(unconfirmed, RestartUnconfirmed)
            else "restarted",
            "node_id": device.node_id,
        }

    @tool("destructive", open_world=True, queued=True)
    def connection_switch_programming_mode(
        on: bool,
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Switch the programming mode of a device on or off over the bus. Its programming LED lights
        meanwhile, so the user can see which of several devices it is. Identify it by ``node_id`` OR
        ``device_address`` (its individual address like "1.0.30"); pass exactly one. Needs an open
        connection and the device's individual address.

        While the LED is on, the device is in programming mode. So only one is on at a time
        (switching one on switches the one before off first), and the editor switches it off by
        itself: after 10 minutes, before every download and address assignment, and when the user
        disconnects, closes the project or exits. This is therefore NOT a way to put a device into
        programming mode for connection_assign_individual_address; to change the address of a
        device that has one, use connection_program_device with scope OVERWRITE_INDIVIDUAL_ADDRESS.
        Switch it off yourself once the user has found the device.

        ``on`` true is refused with Block Bus Writes. A securely commissioned device is switched with
        its Tool Key. ``on`` false switches off what this tool or the user in the editor switched on,
        not a device whose programming button was pressed. When the device does not confirm it, this
        is an error and the LED may still be on: connection_status tells it as ``programming_mode``.

        It runs in the editor's Operations queue (after the operations already waiting there) and
        shows in its history. Returns {status: "on" or "off", node_id, programming_mode} with
        ``programming_mode`` as in connection_status."""
        _ensure_connected()
        device = _device(node_id, device_address)

        def noted() -> bool:
            led = service.programming_led.led
            return led is not None and led.is_at(device)

        if on or noted():
            kind = "programming_mode_on" if on else "programming_mode_off"
            address = device.individual_address
            if (
                run_queued_action(ctx, device.node_id, kind, timeout, address=address)
                is None
            ):
                future = ctx.run_locked(
                    lambda: (
                        service.switch_programming_led_on(device)
                        if on
                        else service.switch_programming_led_off()
                    )
                )
                if future is None:
                    raise _not_started("switching the programming mode")
                _await(future, timeout, "switching the programming mode")
        return {
            "status": "on" if on else "off",
            "node_id": device.node_id,
            "programming_mode": _programming_led(),
        }

    @tool("destructive", open_world=True, queued=True)
    def connection_master_reset_device(
        reset: MasterReset,
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """DESTRUCTIVE, not undoable: reset the device over the bus with a Master Reset. Identify
        it by ``node_id`` OR ``device_address`` (its individual address like "1.0.30"); pass
        exactly one. ``reset``: FACTORY_RESET (everything, also the
        individual address; a secure device gets its FDSK back), FACTORY_RESET_KEEP_ADDRESS,
        RESET_ADDRESS, RESET_APPLICATION, RESET_PARAMETERS, RESET_LINKS or CONFIRMED_RESTART. The
        device has to be programmed again afterwards: what the reset took counts as not loaded
        (pending_download_parts), which project_undo does not take back. Run it only when the user asked for this
        reset of this device. It runs in the editor's Operations queue (after the operations
        already waiting there) and shows in its history.

        Returns {status, node_id, reset, process_time}. ``status`` is "reset" when the device
        confirmed the reset; ``process_time`` is then how many seconds it needs until it can be
        reached again (0: it named none). "not_confirmed": the reset was sent, but the device did
        not confirm it, also because ``timeout`` ended the wait for its answer, so it may have
        been reset or not (some devices ignore it, others restart without confirming;
        ``process_time`` is null). The next operation on the device waits for its process time (5 s
        when it named none, 60 s at most), which counts toward that operation's ``timeout``. After
        "not_confirmed" check the device, e.g. with connection_read_device_info; what it may have
        lost counts as not loaded then too. If a CONFIRMED_RESTART was not confirmed and the device
        did not restart, use connection_restart_device. A device that refuses the reset gives an error with the
        reason; it was not reset, and nothing counts as lost. Neither is a device with another serial
        number than the project has for it: the error names both. Check then that it is the right
        device, or correct the number with project_set_serial_number."""
        from xknxeditor.app.device_info import serial_from_project

        _ensure_connected()
        device = _device(node_id, device_address)
        if not device.individual_address:
            raise ToolError(f"device {device.node_id} has no individual address")
        erase_code = _ERASE_CODES[reset]
        generation = ctx.api.project.generation
        # Queued, the editor records the reset itself.
        item = run_queued_action(
            ctx, device.node_id, "reset", timeout, erase_code=erase_code
        )
        if item is not None:
            result: MasterResetResult = item.result
        else:

            def start() -> Future[MasterResetResult] | None:
                ctx.api.project.require_unchanged()
                info = ctx.api.project.get_device_info(device.node_id)
                return service.master_reset_device(
                    device,
                    erase_code,
                    project_serial_number=serial_from_project(info.serial_number)
                    if info
                    else None,
                )

            future = ctx.run_locked(start)
            if future is None:
                raise _not_started("the reset")
            result = _await(future, timeout, "the reset")

            def record() -> None:
                if ctx.api.project.generation == generation:
                    ctx.api.project.record_master_reset(
                        device, erase_code, confirmed=result.confirmed
                    )

            ctx.run_locked(record)
        return {
            "status": "reset" if result.confirmed else "not_confirmed",
            "node_id": device.node_id,
            "reset": reset,
            "process_time": result.process_time,
        }
