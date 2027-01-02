# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""The Operations panel: running, waiting and ended bus operations, read and acted on as the
panel does (cancel, Cancel All, Force stop, the overwrite question, Clear History)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from editor_mcp.context import McpContext, make_tool
from editor_mcp.tools.project import require_device
from xknxeditor.app.plugins.project.program_queue import answer_question

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.project.operations_service import OperationsService
    from xknxeditor.app.plugins.project.program_queue import QueueItem


OPERATIONS_URI = "xknx://editor/operations"


def _row(label: str, value: str) -> dict[str, Any]:
    """A row of a result section; a value the readout compares carries its ``tone``: "ok"
    (as the project has it) or "differs"."""
    row: dict[str, Any] = {"label": label, "value": str(value)}
    tone = getattr(value, "tone", None)
    if tone is not None:
        row["tone"] = tone
    return row


def item_dict(item: QueueItem, connection: ConnectionService) -> dict[str, Any]:
    """An Operations panel entry, with live connection state for active items."""
    from xknxeditor.app.plugins.project.operation_text import (
        operation_text,
        state_text,
    )
    from xknxeditor.app.plugins.project.program_queue import (
        OperationState,
        operation_progress,
    )

    progress = operation_progress(connection, item)
    run = item.script
    entry: dict[str, Any] = {
        "operation_id": item.operation_id,
        "node_id": item.node_id,
        "device_address": item.address,
        "name": item.name,
        "operation": operation_text(item),
        "state": item.state.value,
        "state_text": state_text(item, progress.connecting),
        "origin": item.origin,
        "message": item.message,
        "unconfirmed": item.unconfirmed,
        "canceled_while_writing": item.canceled_while_writing,
        "details": [
            {"section": title, "rows": [_row(k, v) for k, v in rows]}
            for title, rows in item.details
        ],
        "connection": item.connection,
        "started_at": item.started_at.isoformat() if item.started_at else None,
        "ended_at": item.ended_at.isoformat() if item.ended_at else None,
        "canceled_by_user": item.canceled_by_user,
        "awaiting_overwrite_answer": item.open_overwrite_question is not None,
    }
    if item.open_overwrite_question is not None and item.devices_to_forget != 0:
        entry["devices_to_forget"] = item.devices_to_forget
    if (
        item.open_overwrite_question is not None
        and item.shared_serial_number_owner is not None
    ):
        entry["shared_serial_number_owner"] = item.shared_serial_number_owner
    if (
        item.open_serial_number_question is not None
        and item.serial_number_asked is not None
    ):
        found, stored = item.serial_number_asked
        asked: dict[str, str | bool | None] = {
            "found": found.hex().upper(),
            "stored": stored.hex().upper(),
            "at_address": item.serial_number_at_address,
        }
        if (again := item.scope_after_takeover) is not None:
            asked["scope_after_yes"] = again.name
        if item.serial_number_owner_known:
            asked["other_device"] = item.serial_number_owner
        entry["awaiting_serial_number_answer"] = asked
    if progress.download is not None:
        steps, memory = progress.download
        entry["progress"] = list(steps)
        if memory is not None and memory[1] > 0:
            entry["progress_bytes"] = list(memory)
    if run is not None and item.state is OperationState.RUNNING:
        entry["progress_percent"] = progress.script_percent
        entry["script_text"] = run.text
        entry["force_stop_available"] = item.can_force_stop
    return entry


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)

    def _operations() -> OperationsService:
        if ctx.api.operations is None:
            raise ToolError("the Operations panel is not available here")
        return ctx.api.operations

    def _active_of(
        service: OperationsService, node_id: int | None, device_address: str | None
    ) -> list[QueueItem]:
        """The operations shown for the device: by the id and address their entries have, as
        the device may have been deleted or have another address since; else the device's."""
        active = service.program_queue.active
        if device_address is None:
            shown = [i for i in active if i.node_id == node_id]
        elif node_id is None:
            shown = [i for i in active if i.address == device_address]
        else:
            shown = []  # require_device refuses both
        if shown:
            return shown
        nid = require_device(ctx.api.project, node_id, device_address).node_id
        return [i for i in active if i.node_id == nid]

    def _by_id(service: OperationsService, operation_id: int) -> QueueItem:
        """The running or waiting operation with this id; ToolError when there is none."""
        item = service.program_queue.find(operation_id)
        if item is None:
            raise ToolError(
                f"no operation with operation_id {operation_id} (it never started, or it has "
                "ended and is no longer in the history)"
            )
        if item.ended_at is not None:
            raise ToolError(
                f"the operation with operation_id {operation_id} has ended already "
                f"({item.state.value})"
            )
        return item

    def _asked(
        service: OperationsService,
        operation_id: int | None,
        node_id: int | None,
        device_address: str | None,
    ) -> list[QueueItem]:
        """The operations an answer is meant for: exactly one, or those of the device."""
        if operation_id is None:
            return _active_of(service, node_id, device_address)
        if node_id is not None or device_address is not None:
            raise ToolError("pass either operation_id or the device, not both")
        return [_by_id(service, operation_id)]

    def _nothing_asked(operation_id: int | None) -> ToolError:
        if operation_id is None:
            return ToolError("no download of this device is waiting for an answer")
        return ToolError(
            f"the operation with operation_id {operation_id} is not waiting for this answer"
        )

    def _snapshot(history: bool) -> dict[str, Any]:
        service = _operations()

        def _read() -> dict[str, Any]:
            from xknxeditor.app.plugins.project.operation_text import bus_operation_text
            from xknxeditor.app.plugins.project.program_queue import operation_progress

            connection = ctx.api.connection
            operation = service.unqueued_bus_operation()
            bus: dict[str, Any] | None = None
            if operation is not None:
                kind, address = operation
                bus = {
                    "kind": kind,
                    "address": address,
                    "text": bus_operation_text(kind, address),
                }
                progress = operation_progress(connection, address)
                if progress.download is not None:
                    steps, memory = progress.download
                    bus["progress"] = list(steps)
                    if memory is not None and memory[1] > 0:
                        bus["progress_bytes"] = list(memory)
            queue = service.program_queue

            def entry(item: QueueItem) -> dict[str, Any]:
                _device, missing = service.device_of(item)
                shown = item_dict(item, connection)
                return {**shown, "device_missing": missing} if missing else shown

            result: dict[str, Any] = {
                "bus_operation": bus,
                "active": [entry(i) for i in queue.active],
            }
            if history:
                result["history"] = [entry(i) for i in queue.history]
            return result

        return ctx.run_on_ui(_read)

    if ctx.api.operations is not None:

        @mcp.resource(OPERATIONS_URI, mime_type="application/json")
        def operations() -> dict[str, Any]:
            """The current Operations panel, as returned by connection_operations.
            Subscribe to this URI, then read it now and after each update."""
            return _snapshot(True)

    @tool("read")
    def connection_operations(history: bool = True) -> dict[str, Any]:
        """What the Operations panel shows. Returns {bus_operation, active, history}:
        ``bus_operation`` is the running bus operation without a queue entry (a restart, reset, DALI or DCA commissioning, the programming mode scan, the project
        recovery) as {kind, address, text, progress?: [done, total], progress_bytes?: [done, total]}, or null; ``active`` the
        running operation followed by the waiting ones, ``history`` the ended ones, newest first
        (left out with history=false). Each entry: {operation_id (names this operation from waiting to
        the history; never given to another one while the editor runs, not kept over a restart of it), node_id, device_address, name, operation (e.g.
        "Download (Parameters)"), device_missing (only when node_id is no device of the open project:
        why, e.g. it was deleted, or the operation belongs to a project opened before, where the id
        may be another device's now), state (waiting, running, finished, canceled, failed),
        state_text (e.g. "Connecting" while a running one waits for the connection opened for
        it through the backbone's Bus Connection), origin ("MCP" when an MCP client started it), message (the error, or
        the note of an unconfirmed one), unconfirmed (true for a finished master reset, or unload by
        one, the device did not confirm: it may have been reset or not; also for a restart, or a
        complete download, whose device may not have restarted: ``message`` tells which),
        canceled_while_writing (true for a download or unload canceled after it had begun to write
        the application: the device may be partially loaded or unloaded, ``message`` tells what to
        do; false otherwise, also when only the individual address was written: a device whose
        address was being downloaded may have it already), details
        (the result sections of a device info: [{section, rows: [{label, value, tone?}]}], tone
        "ok" or "differs" where the value is compared with the project), connection, started_at, ended_at,
        canceled_by_user, awaiting_overwrite_answer (a download asks whether to overwrite the
        application in the device, or with devices_to_forget whether a DALI gateway may forget so
        many lamps and sensors, null when it did not tell all, or with shared_serial_number_owner whether
        the address may go to the device with a serial number that this other device of the project
        has too: answer with connection_answer_overwrite), when asked
        awaiting_serial_number_answer {found, stored, at_address, scope_after_yes, other_device} (the secured device
        in programming mode, or with at_address the device that answers at the address, has another
        serial number; scope_after_yes is the scope of the download a yes starts: that of this one,
        but APPLICATION (everything but the individual address) when only a part was started;
        other_device is the project device that has it, so the two addresses may be
        swapped, null when none has it, left out while the project can't be read: answer with
        connection_answer_serial_number), and while running
        progress [done, total] (load controls) with progress_bytes [done, total] (octets the
        current control wrote of its memory, while it writes memory) or, for a parameter script, progress_percent, script_text and
        force_stop_available}. Clients supporting subscriptions/listen can also read and
        subscribe to xknx://editor/operations for updates."""
        return _snapshot(history)

    @tool("read", open_world=True, queued=True)
    def connection_read_device_info(
        node_id: int | None = None,
        device_address: str | None = None,
        group_communication: bool = True,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Read what the device on the bus reports about itself, as "Read from Device" does.
        Identify the project device by ``node_id`` OR ``device_address`` (its individual address
        like "1.0.30"); pass exactly one. Needs an open connection. With ``group_communication``
        (default) it also reads the group address, association and group object tables and
        compares each linked object's group addresses with the project. It runs in the
        editor's operations queue, labelled MCP: it waits behind the operations already queued
        (the wait counts toward ``timeout`` seconds) and the user can cancel it. Writes nothing to the device.
        It fails when the device keeps ending the connection before everything is read, and when
        the device only answers with KNX Secure but the project has no key loaded into it and the
        loaded keyring has none for it.

        Returns the ended operation as connection_operations lists it; its ``details`` are the
        readout's sections ("General", "Application Program", "Group Communication"), each
        {section, rows: [{label, value, tone?}]}; ``tone`` is "ok" or "differs" where the value
        is compared with the project. "Application Program" and "Group Communication" have the load
        state of each part, of a coupler that tells it also "Filter Table Load State": until that is
        "Loaded", the coupler may pass on no group telegrams between the lines. A "differs" value
        also says what the project has: another application, another version of the same one, or another serial number (replaced by the
        one read when the device runs the project's application, unless status reports
        read_only). A group object row is
        labelled "Obj#<number> (<size>, <flags>)" with the device's group addresses as value; an
        object the project links but the device holds no group address for is labelled
        "Obj#<number>" with value "-"."""
        from editor_mcp.tools.connection import finished, wait_for_operation
        from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP

        service = _operations()

        def queue() -> QueueItem:
            device = require_device(ctx.api.project, node_id, device_address)
            item = service.queue_device_info(
                device.node_id,
                group_communication,
                origin=ORIGIN_MCP,
                stores_serial_number=not ctx.read_only(),
            )
            if item is None or item.ended is None:
                raise ToolError(f"no device with node_id {device.node_id}")
            return item

        item = ctx.run_locked(queue)
        ended = finished(wait_for_operation(ctx, item, timeout))
        return ctx.run_on_ui(lambda: item_dict(ended, ctx.api.connection))

    @tool("read")
    def project_memory_segments(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """List the memory preview's segments without accessing the bus.

        Identify a device by node_id OR device_address. Returns segments with id,
        address (absolute address or object-relative offset), object_index (null
        for absolute memory), user_memory, size and planned bytes as hex. Use a
        segment id with connection_read_memory to read the same range from the device.

        ``planned`` is the image of a full download into a device whose application is not
        loaded, for tables at fixed addresses with the group address, association and group
        object table built from the links. A download can send fewer bytes, for example when
        the application is already loaded, or for a segment that holds only code, which is
        left out also when it is not. ``undetermined`` lists the ranges {offset, size} of
        ``planned`` the image does not determine, such as the device's own address or the free
        rest of a table: ``planned`` is 00 there without meaning it, so leave them out of a
        comparison with the device. ``tables_error`` says why the group tables are not
        determined at all (no individual address, too many links), else null.
        """

        def read() -> dict[str, Any]:
            project = ctx.api.project
            device = require_device(project, node_id, device_address)
            memory = project.planned_memory(device)
            return {
                "tables_error": memory.tables_error,
                "segments": [
                    {
                        "id": key,
                        "address": segment.request.address,
                        "object_index": segment.request.object_index,
                        "user_memory": segment.request.user_memory,
                        "size": len(segment.data),
                        "planned": segment.data.hex(),
                        "undetermined": [
                            {"offset": offset, "size": size}
                            for offset, size in segment.undetermined_ranges()
                        ],
                    }
                    for key, segment in memory.segments.items()
                ],
            }

        return ctx.run_locked(read)

    @tool("read", open_world=True, queued=True)
    def connection_read_memory(
        segment: str,
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Read a segment of the memory preview from the device, without writing.

        Identify the device by node_id OR device_address; segment is an id from
        project_memory_segments. Reads the complete displayed range, including
        holes, resolving relative memory through the device's table reference.
        Uses the GUI's cancellable operations queue and secure connection. Changes
        to project parameters do not prevent reading. Returns segment, actual
        address, size, object_index, user_memory and the bytes read as hex in data.
        A refusal or incomplete read fails instead of returning fabricated bytes.
        Does not change parameters, stored blobs or download status.
        """
        from editor_mcp.tools.connection import finished, wait_for_operation
        from xknxeditor.app.memory_read import MemoryReadResult
        from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP

        service = _operations()

        def queue() -> QueueItem:
            device = require_device(ctx.api.project, node_id, device_address)
            return service.queue_memory_read(device.node_id, segment, origin=ORIGIN_MCP)

        item = ctx.run_locked(queue)
        ended = finished(wait_for_operation(ctx, item, timeout))
        result = ended.result
        if not isinstance(result, MemoryReadResult):
            raise ToolError("Memory read returned no data")
        return {
            "segment": result.request.segment,
            "address": result.address,
            "size": len(result.data),
            "object_index": result.request.object_index,
            "user_memory": result.request.user_memory,
            "data": result.data.hex(),
        }

    @tool("read", open_world=True, queued=True)
    def connection_read_plugin_memory(
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Read device parameter memory directly into Plugin Config's comparison.

        Identify the device by node_id OR device_address. For supported Siemens
        plugin layouts, automatically selects the full parameter memory range.
        Uses the same cancellable queue and connection as the GUI. Returns address,
        size and counts of matching, mismatching and unchecked parameters. The
        comparison stays in this session; no configuration blob, parameter, group
        link or download status is overwritten. Inspect parameter differences with
        project_generic_plugin_parameters after this read. No memory preview opens.
        """
        from editor_mcp.tools.connection import finished, wait_for_operation
        from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP
        from xknxeditor.vendor.siemens_generic import MemoryCheck

        service = _operations()

        comparison_view = service.comparison_view
        if comparison_view is None:
            raise ToolError("the plug-in comparison is not available here")

        def queue() -> QueueItem:
            device = require_device(ctx.api.project, node_id, device_address)
            return service.queue_plugin_memory_read(device.node_id, origin=ORIGIN_MCP)

        item = ctx.run_locked(queue)
        finished(wait_for_operation(ctx, item, timeout))

        def result() -> dict[str, Any]:
            device = require_device(ctx.api.project, node_id, device_address)
            memory = service.generic_plugin_memory_result(device)
            view = comparison_view(device)
            if (
                memory is None
                or view is None
                or service.generic_plugin_memory_operation(device) is not item
            ):
                raise ToolError("Device changed during memory comparison")
            return {
                "address": memory.address,
                "size": len(memory.data),
                "counts": {check.value: view.count(check) for check in MemoryCheck},
            }

        return ctx.run_locked(result)

    @tool("write", open_world=True)
    def connection_cancel_operations(
        node_ids: list[int] | None = None,
        device_addresses: list[str] | None = None,
        force: bool = False,
        operation_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Cancel operations in the Operations panel as its cancel buttons do: those of the
        devices given by ``node_ids`` and/or ``device_addresses`` (individual addresses like
        "1.0.30", as the device has it or as its operation shows it), exactly those given by
        ``operation_ids`` (operation_id in connection_operations), e.g. one of two of the same
        device, or all of them as Cancel All does when none of the three is given (an empty list
        cancels nothing). An unknown operation_id, or one of an operation that has ended, is refused
        by name, and then nothing at all is canceled. A waiting operation
        ends at once; a running download stops at its next bus exchange (the device then needs a
        new download); a parameter script is asked to stop. ``force`` is the panel's Force stop:
        it aborts a parameter script that has ignored its cancel for 10 s, and leaves the other
        operations as they are. Returns {canceled}:
        how many operations were canceled (or force-stopped), and ``already_ended`` with those of the
        ``operation_ids`` that ended by themselves in the moment of the cancel, when there are any."""
        service = _operations()

        def _cancel() -> dict[str, Any]:
            queue = service.program_queue
            # First: a refused id leaves everything as it is.
            named = [_by_id(service, wanted) for wanted in operation_ids or ()]
            if node_ids is None and device_addresses is None and operation_ids is None:
                items = queue.active
            else:
                items = (
                    named
                    + [
                        item
                        for nid in node_ids or ()
                        for item in _active_of(service, nid, None)
                    ]
                    + [
                        item
                        for address in device_addresses or ()
                        for item in _active_of(service, None, address)
                    ]
                )
            items = list(dict.fromkeys(items))
            if force:
                # Beside a script that can be stopped, the others are left as they are.
                items = [i for i in items if i.can_force_stop] or items
                for item in items:
                    try:
                        item.force_stop()
                    except ValueError as exc:
                        raise ToolError(str(exc)) from exc
                return {"canceled": len(items)}
            items = [i for i in items if not i.cancel_requested]
            # The waiting ones first, as Cancel All does: none starts when the running one ends.
            for item in sorted(items, key=lambda i: i is queue.current):
                queue.cancel_item(item)
            # One that had just ended was not canceled.
            result: dict[str, Any] = {
                "canceled": sum(not i.ended_before_cancel for i in items)
            }
            if ended := [
                i.operation_id for i in items if i.ended_before_cancel and i in named
            ]:
                result["already_ended"] = ended
            return result

        return ctx.run_locked(_cancel)

    @tool("destructive", open_world=True)
    def connection_answer_overwrite(
        overwrite: bool,
        node_id: int | None = None,
        device_address: str | None = None,
        operation_id: int | None = None,
    ) -> dict[str, Any]:
        """Answer the question a running download (``operation_id`` of connection_operations, or
        its device by ``node_id`` or ``device_address``) asks in the Operations panel when the device holds another
        application (awaiting_overwrite_answer in connection_operations): ``overwrite`` true
        is its Yes (a full download overwrites the application), false its No. With
        ``devices_to_forget`` there, it asks instead whether a DALI gateway may forget so many
        lamps and sensors the project does not know: true downloads all the same. With
        ``shared_serial_number_owner`` there, no device answers at the address, and the address
        would go to the device with a serial number that this other device of the project has
        too: true writes it, which may take the address from that device. Returns
        {answered: true}."""
        service = _operations()

        def _answer() -> dict[str, Any]:
            for item in _asked(service, operation_id, node_id, device_address):
                question = item.open_overwrite_question
                if question is not None and answer_question(question, overwrite):
                    return {"answered": True}
            raise _nothing_asked(operation_id)

        return ctx.run_locked(_answer)

    @tool("destructive", open_world=True)
    def connection_answer_serial_number(
        take_over: bool,
        node_id: int | None = None,
        device_address: str | None = None,
        operation_id: int | None = None,
    ) -> dict[str, Any]:
        """Answer the question a running download (``operation_id`` of connection_operations, or
        its device by ``node_id`` or ``device_address``) asks in the Operations panel when the secured device in programming
        mode, or the device that answers at the address, has another serial number than the one
        stored for it (awaiting_serial_number_answer in connection_operations: {found, stored,
        at_address, scope_after_yes, other_device}): ``take_over`` true is its Yes (the serial number found is
        stored for the device and the download starts again with it, as a new operation with an
        operation_id of its own, which overwrites that device: a download of the parameters or the
        group communication loads everything then, as scope APPLICATION: application program,
        parameters, group communication and the medium configuration (IP settings) of a device
        that has one, not the individual address; tell the user so before the answer),
        false its No (the download is canceled, nothing was written). After a yes the
        connection_program_device call that waits for the first download ends with an error that
        names the operation_id of the new one: do not download again, but look at that operation
        with connection_operations. When the project was closed or the device changed while the
        question was open, nothing is stored and nothing starts: the message of the first download
        says so. Only take over a serial
        number the user confirmed: it may be the wrong device. For a secured device the project
        needs its certificate: a download started over MCP then fails with that message in
        connection_operations, so add it with project_add_device_certificate and start the
        download again. When the device at the address (at_address) is another secured one of the
        project, which only takes its own Tool Key, nothing is stored and the message names it. Returns
        {answered: true}."""
        service = _operations()

        def _answer() -> dict[str, Any]:
            for item in _asked(service, operation_id, node_id, device_address):
                question = item.open_serial_number_question
                if question is not None and answer_question(question, take_over):
                    return {"answered": True}
            raise _nothing_asked(operation_id)

        return ctx.run_locked(_answer)

    @tool("write")
    def connection_clear_operations_history() -> dict[str, Any]:
        """Empty the History tab of the Operations panel, as its Clear History button does.
        Returns {cleared}: how many ended operations were removed."""
        service = _operations()

        def _clear() -> dict[str, Any]:
            count = len(service.program_queue.history)
            service.program_queue.clear_history()
            return {"cleared": count}

        return ctx.run_on_ui(_clear)
