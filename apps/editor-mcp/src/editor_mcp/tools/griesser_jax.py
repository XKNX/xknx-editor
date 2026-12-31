"""The configuration Griesser's JAX app made for a JAX actuator, as its Griesser JAX tab shows
it (read only)."""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any

from editor_mcp.context import McpContext, make_tool, require_project
from editor_mcp.tools.project import require_device

if TYPE_CHECKING:
    from fastmcp import FastMCP


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    project = ctx.api.project

    @tool("read")
    def project_griesser_jax(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """The configuration of a Griesser JAX actuator (applications 7001, 7003, 7006,
        7009) made with Griesser's JAX app, as its Griesser JAX tab shows it; address the
        device by node_id OR device_address. Read only: the app keeps it in the device's
        binary data and writes it into the parameters, which the normal download programs;
        only the app changes it. Returns {app_mode (the parameters put the device into the
        app's mode; false: classic mode, the parameters are the configuration), stored (the
        device has the app's binary data), storage_version, app_version, config_app ("DCA"
        for the JAX app), error (why the stored configuration cannot be read), in_sync (the
        parameters hold the stored configuration; null when not checked: classic mode or
        nothing readable stored), parameters_error, device_settings [setting],
        local_inputs [io], leds [io], channels [{number, name, active, functions [function]
        highest priority first}], group_objects [{number, bit_size, name, function,
        channels}] (those the parameters make active), capabilities [{bit, name}] (firmware
        modules the configuration needs)}. A function: {ref_id, function_id, kind (stored
        name, e.g. "OperationFunction", "ChannelSettingsFunction"), description, priority,
        shared (used by more than one reference), channels (whose stacks hold it), settings
        [setting], inputs [io], outputs [io] (those of other channels left out), children
        [function] (of a container)}. An io: {id, kind ("KnxSensor", "WireSensor",
        "KnxOutput", "LedOutput", ...), description, number (of a local input or LED),
        group_object (its number, for one on the bus), object_type, name (the group
        object's text from the parameters), settings [setting]}. A setting: {key (e.g.
        "motor.up", its first part the group; with known false the stored field name),
        value (number, flag, text or stored choice such as "LimitSwitch2"), unit ("ms",
        "%" or ""), detail (what goes with a choice: a height, a limit), known}."""
        require_project(ctx)

        def read() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            return dataclasses.asdict(project.griesser_jax(device.node_id))

        return ctx.run_locked(read)
