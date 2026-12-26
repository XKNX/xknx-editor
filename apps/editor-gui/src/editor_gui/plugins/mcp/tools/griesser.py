"""The facade product and the motor of each channel of a Griesser actuator, as its Griesser
tab shows them, and their change."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, cast

from pydantic import StrictInt

from editor_gui.plugins.mcp.context import McpContext, make_tool, require_project
from editor_gui.plugins.mcp.tools.project import require_device
from xknxeditor.vendor import griesser

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from editor_gui.plugins.project.service import ProjectService
    from editor_gui.plugins.project.service_mixins.griesser import GriesserChannel


def _product(library: str, product: griesser.Product) -> dict[str, Any]:
    return {
        "library": library,
        "product": product.id,
        "name": product.name,
        "default_motor": product.default_motor,
        "motors": list(product.motors),
    }


def channel_dict(channel: GriesserChannel) -> dict[str, Any]:
    choice = channel.choice
    return {
        "channel": channel.number,
        "description": channel.description,
        "library": choice.library,
        "product": None if choice.product is None else choice.product.id,
        "product_name": None if choice.product is None else choice.product.name,
        "product_hidden": choice.product is not None and choice.product.hidden,
        "product_text": choice.text,
        "product_changed": choice.product_changed,
        "motor": choice.motor_id,
        "motor_name": None if choice.motor is None else choice.motor.name,
        "motor_changed": choice.motor_changed,
        "motors": [m.id for m in channel.motors()],
    }


def state_dict(channels: tuple[GriesserChannel, ...]) -> dict[str, Any]:
    return {
        "channels": [channel_dict(c) for c in channels],
        "products": [
            _product(library.key, p)
            for library in griesser.LIBRARIES
            for p in library.products
            if not p.hidden
        ],
        "motors": [{"motor": m.id, "name": m.name} for m in griesser.MOTORS],
    }


def _whole(value: object, name: str) -> int:
    """A whole number given as one (not a bool) or as its digits."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    raise ValueError(f"{name} is a whole number, not {value!r}")


def _optional(value: object, name: str) -> int | None:
    return None if value is None else _whole(value, name)


def change(project: ProjectService, node_id: int, p: Mapping[str, Any]) -> None:
    """The change of project_griesser_set (and the batch op set_griesser) with its
    arguments."""
    channels: object = p.get("channels")
    if not isinstance(channels, list):
        raise ValueError("channels is a list of channel numbers")
    numbers = [_whole(n, "a channel") for n in cast("list[object]", channels)]
    library, product, motor = p.get("library"), p.get("product"), p.get("motor")
    source = _optional(p.get("from_channel"), "from_channel")
    if source is not None:
        if library is not None or product is not None or motor is not None:
            raise ValueError(
                "from_channel copies a channel: give no library, product or motor"
            )
        project.griesser_copy(node_id, source, numbers)
        return
    project.griesser_set(
        node_id,
        numbers,
        library=None if library is None else str(library),
        product=_optional(product, "product"),
        motor=_optional(motor, "motor"),
    )


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    project = ctx.api.project

    @tool("read")
    def project_griesser(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """The facade product and the motor of each channel of a Griesser actuator
        (applications 6002, 6006, 6109), as its Griesser tab shows them; address the device
        by node_id OR device_address. The product sets the channel's positioning and product
        settings, the motor its motor settings. Returns {channels [{channel, description,
        library (GENERAL or GRIESSER), product (its id, null for a value no library has),
        product_name, product_hidden (a product kept for older configurations, not offered
        for a new choice), product_text (the parameter's value, "" for the default product
        GENERAL 2052), product_changed (a product setting shown for editing has another value than the
        product gives), motor (its id), motor_name, motor_changed, motors (the ids the
        channel's product can have)}], products [{library, product, name, default_motor,
        motors}] (those offered), motors [{motor, name}]}."""
        require_project(ctx)

        def read() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            return state_dict(project.griesser(device.node_id))

        return ctx.run_locked(read)

    @tool("write", edits_project=True)
    def project_griesser_set(
        channels: list[StrictInt],
        library: str | None = None,
        product: StrictInt | None = None,
        motor: StrictInt | None = None,
        from_channel: StrictInt | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Give the channels of a Griesser actuator (numbers from project_griesser) a facade
        product (library and product id, from its products) and/or a motor (id), as the
        Griesser tab does, in one undo step; address the device by node_id OR
        device_address. The product's settings (and the motor's) are written to the
        channel's parameters, also when it is the product it has already: that sets
        changed settings back. Without a motor a new product keeps the channel's motor when
        it can have it, else it gets the product's default motor. A motor the product
        cannot have is refused, and so is a hidden product for a channel that does not have
        it. Or, with from_channel (and no library, product or motor), give the channels the
        product and motor of that channel with their settings as it has them, as Copy to
        All Channels does. Edits the project only: connection_program_device programs it, and
        refuses to without without_plugin, which needs the user's consent, as the manufacturer
        programs these devices with its plug-in. Returns the state as
        project_griesser does."""
        require_project(ctx)

        def apply() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            change(
                project,
                device.node_id,
                {
                    "channels": channels,
                    "library": library,
                    "product": product,
                    "motor": motor,
                    "from_channel": from_channel,
                },
            )
            return state_dict(project.griesser(device.node_id))

        return ctx.run_locked(apply)
