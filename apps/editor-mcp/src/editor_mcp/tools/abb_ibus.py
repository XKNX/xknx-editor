# pyright: reportUnusedFunction=false
"""Devices of ABB's i-bus Tool (DALI gateways, actuators, controllers, sensors): the pages
the ABB i-bus tab shows, read from the device, and their actions."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from editor_mcp.context import HostPath, McpContext, make_tool, no_connection
from editor_mcp.tools.connection import (
    await_operation,
    not_started,
    run_queued_action,
)
from editor_mcp.tools.project import require_device
from xknxeditor.vendor.ibus import missing_descriptions
from xknxeditor.vendor.ibus.model import (
    Action,
    Label,
    PageState,
    Param,
    Report,
    Table,
    Value,
    Values,
)

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.device import Device
    from xknxeditor.app.programming_abb_ibus import Operation, Target
    from xknxeditor.vendor.ibus.model import Device as IbusDevice


def _value(value: Value) -> bool | int | float | str | None:
    return value.text if isinstance(value, Label) else value


def _param(param: Param) -> dict[str, Any]:
    described: dict[str, Any] = {
        "key": param.key,
        "label": param.label,
        "kind": param.kind,
        "default": param.default,
    }
    if param.kind in ("int", "float"):
        described |= {"minimum": param.minimum, "maximum": param.maximum}
    if param.kind == "choice":
        described["choices"] = [
            {"value": c.value, "label": c.label} for c in param.choices
        ]
    if param.unit:
        described["unit"] = param.unit
    return described


def _action(action: Action) -> dict[str, Any]:
    described: dict[str, Any] = {
        "key": action.key,
        "label": action.label,
        "changes": action.changes,
        "params": [_param(p) for p in action.params],
    }
    if action.confirm:
        described["confirm"] = action.confirm
    return described


def describe(device: IbusDevice) -> dict[str, Any]:
    """The pages of a device: their blocks, columns, actions and inputs."""
    pages: list[dict[str, Any]] = []
    for page in device.pages():
        blocks: list[dict[str, Any]] = []
        for block in page.blocks:
            if isinstance(block, Values):
                blocks.append(
                    {
                        "key": block.key,
                        "title": block.title,
                        "kind": "values",
                        "fields": [
                            {"key": f.key, "label": f.label}
                            | ({"unit": f.unit} if f.unit else {})
                            for f in block.fields
                        ],
                    }
                )
                continue
            table: Table = block
            blocks.append(
                {
                    "key": table.key,
                    "title": table.title,
                    "kind": "table",
                    "columns": [
                        {"key": c.key, "label": c.label}
                        | ({"unit": c.unit} if c.unit else {})
                        | ({"edit": _param(c.edit)} if c.edit else {})
                        for c in table.columns
                    ],
                    "row_actions": [_action(a) for a in table.actions],
                    **({"apply": _action(table.apply)} if table.apply else {}),
                }
            )
        pages.append(
            {
                "key": page.key,
                "title": page.title,
                "blocks": blocks,
                "actions": [_action(a) for a in page.actions],
                **({"item": _param(page.item)} if page.item else {}),
            }
        )
    described: dict[str, Any] = {
        "product": device.product.name,
        "version": f"{device.version >> 4}.{device.version & 0xF}",
        "channels": list(device.channels),
        "pages": pages,
    }
    missing = missing_descriptions(device)
    if missing is not None:
        described["descriptions_needed"] = missing.text
    return described


def state_dict(state: PageState) -> dict[str, Any]:
    return {
        "values": {
            block: {key: _value(value) for key, value in values.items()}
            for block, values in state.values.items()
        },
        "rows": {
            table: [
                {
                    "key": row.key,
                    "label": _value(row.label),
                    "cells": {key: _value(value) for key, value in row.cells.items()},
                }
                for row in rows
            ]
            for table, rows in state.rows.items()
        },
        "notes": [note.text for note in state.notes],
    }


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    service = ctx.api.connection

    def ibus_device(node_id: int | None, device_address: str | None) -> IbusDevice:
        from xknxeditor.app.programming_abb_ibus import ibus_device

        device = require_device(ctx.api.project, node_id, device_address)
        found = ibus_device(device.app.id if device.app else None)
        if found is None:
            raise ToolError("The device is not one of ABB's i-bus Tool")
        return found

    def run(
        node_id: int | None,
        device_address: str | None,
        page: str,
        channel: int,
        timeout: float,
        *,
        action: str | None = None,
        args: dict[str, Any] | None = None,
        row: str | None = None,
        edits: dict[str, dict[str, Any]] | None = None,
        item: Any = None,
    ) -> dict[str, Any]:
        from xknxeditor.app.programming_abb_ibus import (
            GuardedOperation,
            prepare_operation,
            report_text,
            with_lamp_numbers,
        )

        def prepare() -> tuple[Device, Operation, Target, GuardedOperation]:
            device = require_device(ctx.api.project, node_id, device_address)
            if not device.individual_address:
                raise ValueError("Device has no individual address")
            app_id = device.app.id if device.app else None
            operation = prepare_operation(
                app_id,
                page,
                channel=channel,
                action=action,
                args=args,
                row=row,
                edits=edits,
                item=item,
            )
            target = (
                ctx.api.project.generation,
                device.node_id,
                app_id or "",
                device.individual_address,
            )
            lamps = ctx.api.project.dali_lamps
            execute = with_lamp_numbers(
                lamps, device.node_id, operation, lamps.version(device.node_id, channel)
            )
            guarded = GuardedOperation(ctx.api.project, target, execute)
            return device, operation, target, guarded

        device, operation, target, guarded = ctx.run_locked(prepare)
        if not service.can_reach_bus():
            raise no_connection(service, "No KNX connection")
        # The queue puts the tab's name in front.
        text = f"{action or 'read'} ({page})"
        wait = timeout + 15
        ended = run_queued_action(
            ctx,
            device.node_id,
            "abb_ibus",
            wait,
            op=guarded,
            text=text,
            writes=operation.writes,
        )
        if ended is not None:
            result = ended.result
        else:
            future = ctx.run_locked(
                lambda: service.run_abb_ibus(device, guarded, writes=operation.writes)
            )
            if future is None:
                raise not_started(service, text)
            result = await_operation(service, future, wait, text)
        answer: dict[str, Any] = {
            "node_id": device.node_id,
            # The address the device was reached at, also when the project changed since.
            "device_address": target[3],
            "page": page,
            "channel": channel,
        }
        if action is not None:
            answer["action"] = action
        if isinstance(result, Report):
            answer["report"] = {
                "name": result.name,
                "text": report_text(result, str, device.name, target[3]),
            }
        elif result is not None:
            answer |= state_dict(result)
        return answer

    @tool("read")
    def connection_abb_ibus_describe(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Describe what the ABB i-bus tab offers for a device that ABB's i-bus Tool knows
        (ABB and Busch-Jaeger DALI gateways DG/S, actuators, controllers and sensors). Select
        the device by node_id OR device_address. Does not reach the bus.
        Returns product (ABB name), version (application version), channels (names; the
        channel argument of the other tools is the index, 0 when there are none),
        descriptions_needed (only when the pages need device descriptions of ABB's i-bus
        Tool that are not loaded yet: load them with connection_abb_ibus_load_descriptions)
        and pages:
        each {key, title, blocks, actions, item?}. A block is "values" (fields {key, label,
        unit?}) or "table" (columns {key, label, unit?, edit?}, row_actions, apply?). An
        action is {key, label, changes (changes the installation), params, confirm?}; a param
        or an editable column's edit is {key, label, kind int/float/choice/bool, default,
        minimum/maximum or choices [{value, label}], unit?}. item is the input choosing the
        one item (an ECG, a group) a page is about. Pass the keys to
        connection_abb_ibus_read and connection_abb_ibus_run."""
        return ctx.run_locked(lambda: describe(ibus_device(node_id, device_address)))

    @tool("read", open_world=True, queued=True)
    def connection_abb_ibus_read(
        page: str,
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
        item: Any = None,
        timeout: float = 120,
    ) -> dict[str, Any]:
        """Read one page (a key from connection_abb_ibus_describe) of an i-bus Tool device
        from the device, for channel (index into channels) and item (pages with an item
        input; its default when omitted). Select the device by node_id OR device_address.
        Returns node_id, device_address (the address the device was reached at), page,
        channel, values ({block: {field: value}}), rows ({table:
        [{key, label, cells: {column: value}}]}; the row key is what row and edits take) and
        notes (warnings). Requests are written into the device's request property, so Block
        Bus Writes refuses reads too."""
        return run(node_id, device_address, page, channel, timeout, item=item)

    @tool("destructive", open_world=True, queued=True)
    def connection_abb_ibus_run(
        page: str,
        action: str,
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
        args: dict[str, Any] | None = None,
        row: str | None = None,
        edits: dict[str, dict[str, Any]] | None = None,
        item: Any = None,
        timeout: float = 120,
    ) -> dict[str, Any]:
        """CAN CHANGE THE DEVICE AND THE INSTALLATION: run an action of an i-bus Tool device
        page (keys from connection_abb_ibus_describe; actions with changes=true change the
        installation, those with a confirm text are the ones the tab asks about first: the
        text says what is overwritten, so get the user's consent). An action on a row, an
        item or edits is refused when the DALI devices may have got other addresses while
        it waited; read the page again then, as after swap and start_addressing.
        args holds the action's params by key (their default when omitted). A row action
        needs row (a row key from connection_abb_ibus_read), the others take none; only a
        table's apply action takes edits {row key: {column: value}} of its editable
        columns. item only on pages with an item input, as for connection_abb_ibus_read. Starting a DALI addressing can take minutes: raise timeout
        (seconds). Select the device by node_id OR device_address. Returns node_id,
        device_address, page, channel, action and, when the action reads the page again, values, rows and notes
        as connection_abb_ibus_read does. An action that writes a report (save_report on
        the general page of a DALI gateway, which reads every output) returns report
        {name (suggested file name without extension), text (the report as the tab saves
        it, in English)} instead; no file is saved. Does not change the project."""
        return run(
            node_id,
            device_address,
            page,
            channel,
            timeout,
            action=action,
            args=args,
            row=row,
            edits=edits,
            item=item,
        )

    @tool("destructive")
    def connection_abb_ibus_load_descriptions(path: HostPath) -> dict[str, Any]:
        """Load the device descriptions that the pages of ABB's newer actuators need (SA/S,
        SAH/S, JRA/S; connection_abb_ibus_describe reports descriptions_needed for them),
        as the ABB i-bus tab's Load Device Descriptions does: path is a file of ABB's free
        i-bus Tool on the computer the editor runs on (in the browser UI the server's file
        folder, see web_files_list), its installer package (.msi) or its Extension.Sahs.dll
        or Extension.NGFC.dll. Nothing of the file is run; the descriptions are kept for
        the next start and replace those of the same family loaded before. Does not reach
        the bus or change the project. Returns families (those the file has, e.g.
        Extension.Sahs)."""
        from xknxeditor.app.programming_abb_ibus import keep_descriptions
        from xknxeditor.app.settings import config_dir
        from xknxeditor.vendor.ibus import read_descriptions

        try:
            files = read_descriptions(path)
            families = ctx.run_locked(lambda: keep_descriptions(files, config_dir()))
        except (OSError, ValueError) as exc:
            raise ToolError(
                f"The device descriptions could not be loaded: {exc}"
            ) from exc
        return {"families": list(families)}
