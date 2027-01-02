# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""A batch tool: apply many project mutations in one call, with a preview and atomic apply.

Lets an LLM parametrise-and-link a device in one round-trip instead of a dozen calls (fewer lost ids,
one place to fail). Only fast, undoable *project* mutations are allowed — no bus/programming ops.
Atomic apply rolls back the project edits and restores history on the first failure.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Mapping
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Timer
from typing import TYPE_CHECKING, Any, cast, get_args

from fastmcp.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, ValidationError

from editor_mcp.context import (
    McpContext,
    ProjectBusyError,
    make_tool,
    require_project,
)
from editor_mcp.full_tables import outgrown_tables
from editor_mcp.loaded_keys import removed_loaded_keys
from editor_mcp.project_changes import changes
from editor_mcp.tools import beg_dali, carel, griesser, smarttouch
from editor_mcp.tools.details import (
    CommentKind,
    Status,
    StatusKind,
    comment_rich_text,
    set_comment,
    set_description,
    status_target,
)
from editor_mcp.tools.project import (
    MEDIA,
    PLUGIN_PARAMETERS_ERROR,
    Name,
    add_several_devices,
    apply_parameter,
    change_bus_interface,
    check_datapoint_type,
    check_new_devices,
    check_new_space,
    com_object_hidden,
    create_space,
    device_text_error,
    line_medium,
    link_id_between,
    locked_flag_error,
    lost_with_group_addresses,
    move_space,
    no_com_object,
    park_device,
    perform_link,
    perform_set_sending,
    perform_unlink,
    product_data_error,
    rename_area,
    rename_line,
    rename_space,
    resolve_in_scope,
    resolve_parameter_id,
    set_device_space,
    shared_planning_limit,
    unlink_device,
    without_product_data,
)
from editor_mcp.tools.structure import (
    FunctionType,
    add_function_group_address,
    check_new_functions,
    create_function,
    remove_group_range,
    set_function_group_address_role,
    set_function_type,
)
from editor_mcp.type_sizes import size_mismatches
from editor_mcp.unknown_names import unknown_names
from xknxeditor.app.device_plugins import parameters_in_plugin
from xknxeditor.app.file_names import full_path
from xknxeditor.app.gira_gateway import capture_session
from xknxeditor.app.plugins.project.service import DeviceProduct
from xknxeditor.app.plugins.project.service_mixins.carel import CarelConfirmation
from xknxeditor.prod.errors import ImportCancelled, check_cancelled
from xknxeditor.proj import GroupAddressInUseError
from xknxeditor.proj.core.addressing import (
    GroupAddressStyle,
    check_topology_number,
    parse_ga,
    parse_ia,
)
from xknxeditor.proj.core.event_store import NotAsOneEvent
from xknxeditor.proj.core.text_limits import MAX_NAME

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.device import Device, UnloadedDevice
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.project.project_model import ProjectModelSnapshot
    from xknxeditor.app.plugins.project.service import ProjectService

_SLOW = 300.0
# How often a preview copies the project when it is changed meanwhile.
_COPIES = 3
_FLAGS = ("communication", "read", "write", "transmit", "update", "read_on_init")
_COMMENT_KINDS: tuple[str, ...] = get_args(CommentKind)
_STATUS_KINDS: tuple[str, ...] = get_args(StatusKind)
_STATUSES: tuple[str, ...] = get_args(Status)
# What an op's result says beside the ids, which a preview has from its copy of the project.
_PREVIEWED = (
    "lost_links",
    "removed_groups",
    "removed_group_addresses",
    "removed_links",
    "used_elsewhere",
    "devices_with_loaded_key",
    "dpt_mismatch",
    "hidden",
    "already_linked",
    "replaced_sending_group_address_ids",
    "unsecured_group_address_ids",
    "security_tables_too_small",
    "size_mismatches",
    # Of an import into a Gira gateway.
    "rejected_associations",
    "message",
)
# The ops that give an element of the project a name.
_NAMING = frozenset(
    {
        "add_device",
        "rename_device",
        "create_area",
        "create_line",
        "create_group_address",
        "rename_group_address",
        "rename_group_range",
        "rename_function",
    }
)
# The params that are true or false, by op; the ones in the second set may be null.
_BOOLEANS = {
    "set_com_object_flag": "value",
    "set_group_address_central": "central",
    "set_group_address_written_by_another_program": "written",
    "link_com_object": "is_sending",
    "set_parameter": "confirm",
}
_NULL_BOOLEANS = frozenset({"is_sending", "confirm"})


class _BatchFailed(Exception):
    """Trigger the atomic rollback after collecting the operation results."""


class _ToolOp(BaseModel):
    """The params of an op that does what the tool of the same name does, as that tool declares
    them. One it does not know is refused."""

    model_config = ConfigDict(extra="forbid")

    def check(self) -> None:
        """Raise a ToolError for values no project can take."""

    def apply(self, project: ProjectService) -> dict[str, Any]:
        """Make the edit; raise a ToolError with the reason when it is refused."""
        raise NotImplementedError


class _CreateSpace(_ToolOp):
    space_type: str
    name: Name = ""
    parent_id: int | None = None
    usage: str = ""
    count: int = 1

    def check(self) -> None:
        check_new_space(self.space_type, self.usage, self.count)

    def apply(self, project: ProjectService) -> dict[str, Any]:
        return create_space(
            project, self.space_type, self.name, self.parent_id, self.usage, self.count
        )


class _RenameSpace(_ToolOp):
    space_id: int
    name: Name

    def apply(self, project: ProjectService) -> dict[str, Any]:
        return rename_space(project, self.space_id, self.name)


class _MoveSpace(_ToolOp):
    space_id: int
    new_parent_id: int | None = None

    def apply(self, project: ProjectService) -> dict[str, Any]:
        return move_space(project, self.space_id, self.new_parent_id)


class _SetDeviceSpace(_ToolOp):
    node_id: int | None = None
    device_address: str | None = None
    space_id: int | None = None

    def apply(self, project: ProjectService) -> dict[str, Any]:
        return set_device_space(
            project, self.node_id, self.device_address, self.space_id
        )


class _ParkDevice(_ToolOp):
    node_id: int | None = None
    device_address: str | None = None

    def apply(self, project: ProjectService) -> dict[str, Any]:
        return park_device(project, self.node_id, self.device_address)


class _UnlinkDevice(_ToolOp):
    node_id: int | None = None
    device_address: str | None = None

    def apply(self, project: ProjectService) -> dict[str, Any]:
        return unlink_device(project, self.node_id, self.device_address)


class _CreateFunction(_ToolOp):
    space_id: int
    name: Name = ""
    function_type: FunctionType = "FT-1"
    count: int = 1

    def check(self) -> None:
        check_new_functions(self.count)

    def apply(self, project: ProjectService) -> dict[str, Any]:
        return create_function(
            project, self.space_id, self.name, self.function_type, self.count
        )


class _SetFunctionType(_ToolOp):
    function_id: int
    function_type: FunctionType

    def apply(self, project: ProjectService) -> dict[str, Any]:
        return set_function_type(project, self.function_id, self.function_type)


class _AddFunctionGroupAddress(_ToolOp):
    function_id: int
    group_address_id: int | None = None
    group_address: str | None = None
    role: Name = ""

    def apply(self, project: ProjectService) -> dict[str, Any]:
        return add_function_group_address(
            project,
            self.function_id,
            self.group_address_id,
            self.group_address,
            self.role,
        )


class _SetFunctionGroupAddressRole(_ToolOp):
    link_id: int
    role: Name = ""

    def apply(self, project: ProjectService) -> dict[str, Any]:
        return set_function_group_address_role(project, self.link_id, self.role)


class _RenameArea(_ToolOp):
    area_id: int
    name: Name

    def apply(self, project: ProjectService) -> dict[str, Any]:
        return rename_area(project, self.area_id, self.name)


class _RenameLine(_ToolOp):
    line_id: int
    name: Name

    def apply(self, project: ProjectService) -> dict[str, Any]:
        return rename_line(project, self.line_id, self.name)


class _RemoveGroupRange(_ToolOp):
    group_range_id: int

    def apply(self, project: ProjectService) -> dict[str, Any]:
        return remove_group_range(project, self.group_range_id)


_TOOL_OPS: dict[str, type[_ToolOp]] = {
    "create_space": _CreateSpace,
    "rename_space": _RenameSpace,
    "move_space": _MoveSpace,
    "set_device_space": _SetDeviceSpace,
    "park_device": _ParkDevice,
    "unlink_device": _UnlinkDevice,
    "create_function": _CreateFunction,
    "set_function_type": _SetFunctionType,
    "add_function_group_address": _AddFunctionGroupAddress,
    "set_function_group_address_role": _SetFunctionGroupAddressRole,
    "rename_area": _RenameArea,
    "rename_line": _RenameLine,
    "remove_group_range": _RemoveGroupRange,
}


def _tool_op_issue(model: type[_ToolOp], params: dict[str, Any]) -> str | None:
    """Why ``params`` are none the op can take in any project, or None."""
    try:
        model.model_validate(params).check()
    except ValidationError as exc:
        issues: list[str] = []
        for error in exc.errors():
            name = error["loc"][0]
            if error["type"] == "string_type":
                issues.append(f"{name} must be a text")
            elif error["type"] == "string_too_long":
                issues.append(f"{name} must have at most {MAX_NAME} characters")
            else:
                issues.append(f"{name}: {error['msg']}")
        return "; ".join(issues)
    except ToolError as exc:
        return str(exc)
    return None


def _unknown_params_issue(operation: _Operation, params: dict[str, Any]) -> str | None:
    """Which of ``params`` the op does not take, or None."""
    optional = operation.optional
    if isinstance(optional, Mapping):
        action = params["action"]
        if not isinstance(action, str) or action not in optional:
            return None  # the op itself refuses the action
        optional = (*_DEVICE, *optional[action])
    issue = unknown_names("params", params, (*operation.required, *optional))
    if issue is None:
        return None
    return issue + "".join(
        f"; {name!r} in the op list stands for that pair, it is not a param of its own"
        for name in ("device", "ga")
        if name in params
    )


def _address_issue(op: str, address: object, style: GroupAddressStyle) -> str | None:
    """Why ``address`` is none the op ``op`` can give, or None (also for an op without one)."""
    if op not in ("set_individual_address", "create_group_address"):
        return None
    if op == "create_group_address" and not address:
        return None  # the next free one
    if not isinstance(address, str):
        return "address must be a text"
    if op == "set_individual_address":
        try:
            parse_ia(address)
        except ValueError as exc:
            return f"could not set individual address: {exc}"
    else:
        try:
            parse_ga(address, style)
        except ValueError as exc:
            return f"could not create group address: {exc}"
    return None


def _value_issue(op: str, params: dict[str, Any]) -> str | None:
    """Why a number, a name or a true/false param is none the op ``op`` can store, or None. The
    schema of a tool of its own checks these before the tool runs."""
    if op in ("create_area", "create_line"):
        kind = op.removeprefix("create_")
        try:
            check_topology_number(kind, params.get(f"{kind}_number"))
        except ValueError as exc:
            return str(exc)
        medium = params.get("medium")
        if medium is not None and not (isinstance(medium, str) and medium in MEDIA):
            return f"medium must be one of: {', '.join(MEDIA)}"
    if op in _NAMING:
        name = params.get("name")
        # Null is no name, except where it is the op's only param to set.
        if name is not None and not isinstance(name, str):
            return "name must be a text"
        if name is None and op.startswith("rename_") and op != "rename_device":
            return "name must be a text"
        if name is not None and len(name) > MAX_NAME:
            return f"name must have at most {MAX_NAME} characters"
    if op == "add_device":
        count = params.get("count", 1)
        if not isinstance(count, int) or isinstance(count, bool):
            return "count must be a whole number"
        try:
            check_new_devices(count, params.get("name") or "")
        except ToolError as exc:
            return str(exc)
    if op in ("rename_device", "set_description"):
        description = params.get("description")
        if not isinstance(description, str) and (
            description is not None or op == "set_description"
        ):
            return "description must be a text"
    if op in ("create_group_address", "set_group_address_dpt") and not isinstance(
        params.get("dpt"), str | None
    ):
        return "dpt must be a text"
    if op == "set_parameter":
        value = params.get("value")
        if isinstance(value, bool) or not isinstance(value, str | int | float | None):
            return f"value must be a text or a number, not {value!r}"
    if op == "edit_smarttouch":
        flag = smarttouch.BOOLEANS.get(str(params.get("action")))
    else:
        flag = _BOOLEANS.get(op)
    if flag is not None:
        value = params.get(flag)
        if not isinstance(value, bool) and (
            value is not None or flag not in _NULL_BOOLEANS
        ):
            return f"{flag} must be true or false (without quotes), not {value!r}"
    return None


def _try_operations(
    ctx: McpContext,
    operations: list[dict[str, Any]],
    checks: list[dict[str, Any]],
    copy: ProjectService,
    give_session: Callable[[ProjectService], None],
    cancel: Event,
) -> list[dict[str, Any]]:
    """Make the operations that passed the ``checks`` on ``copy``, a copy of the project, each
    also after one that failed: the check of each, now with what only making it tells."""
    give_session(copy)
    # What they use counts in the copy too ("used_elsewhere").
    copy.integrations = ctx.api.project.integrations
    handlers = _operations(ctx, copy, copy.catalog)
    # Which operation created a group address: its id only means something in the copy.
    created: dict[int, int] = {}
    results: list[dict[str, Any]] = []
    for index, (operation, check) in enumerate(zip(operations, checks, strict=True)):
        check_cancelled(cancel)
        if check["valid"]:
            try:
                with (
                    copy.noticing_outgrown() as outgrown,
                    copy.noticing_size_mismatches() as mismatches,
                ):
                    made = handlers[operation["op"]].run(operation.get("params") or {})
            except Exception as exc:
                check_cancelled(cancel)
                issue = str(exc)
                if (
                    isinstance(exc, GroupAddressInUseError)
                    and (by := created.get(exc.group_address_id)) is not None
                ):
                    issue = f"group address {exc.address} is already created by operation {by}"
                check = {**check, "valid": False, "issue": issue}
            else:
                if operation["op"] == "create_group_address":
                    created[made["group_address_id"]] = index
                made = {
                    **made,
                    **outgrown_tables(outgrown),
                    **size_mismatches(mismatches),
                }
                check |= {key: made[key] for key in _PREVIEWED if made.get(key)}
        results.append(check)
    return results


# The pairs that name a device and a group address.
_DEVICE = ("node_id", "device_address")
_GA = ("group_address_id", "group_address")


@dataclass(frozen=True)
class _Operation:
    """An op of project_batch. It takes the ``required`` and the ``optional`` params and no
    others."""

    required: tuple[str, ...]
    # By action for an op whose params depend on it: what each takes besides the device.
    optional: tuple[str, ...] | Mapping[str, tuple[str, ...]]
    run: Callable[[dict[str, Any]], dict[str, Any]]


type _Handlers = dict[str, _Operation]


def _operations(
    ctx: McpContext, project: ProjectService, catalog: CatalogService
) -> _Handlers:
    """The ops on ``project``, each with its params."""

    def _device(p: dict[str, Any], *, include_unloaded: bool = False) -> Any:
        """Resolve the batch op's device by node_id OR device_address (e.g. '1.0.30'). Exactly one
        must be present in ``p``, so a caller can address a device by its individual address and
        skip the project_list_devices round-trip. ``include_unloaded`` as for
        :func:`require_device`."""
        node_id = p.get("node_id")
        device_address = p.get("device_address")
        if (node_id is None) == (device_address is None):
            raise ValueError(
                "pass exactly one of node_id (int) or device_address (str, e.g. '1.0.30')"
            )
        if device_address is not None:
            devices: list[Device | UnloadedDevice] = list(project.devices)
            if include_unloaded:
                devices.extend(project.unloaded_devices)
            matches = [d for d in devices if d.individual_address == device_address]
            if not matches:
                if missing := without_product_data(
                    project, device_address=device_address
                ):
                    raise ValueError(product_data_error(missing))
                raise ValueError(
                    f"no device with individual_address {device_address!r}"
                )
            if len(matches) > 1:
                nids = sorted(d.node_id for d in matches)
                raise ValueError(
                    f"individual_address {device_address!r} is ambiguous (node_ids: {nids})"
                )
            return matches[0]
        assert node_id is not None  # proven by the exactly-one check above
        device = project.find_device_by_node_id(node_id)
        if device is None and (missing := without_product_data(project, node_id)):
            if include_unloaded:
                return missing
            raise ValueError(product_data_error(missing))
        if device is None:
            raise ValueError(f"no device with node_id {node_id}")
        return device

    def _group_address_id(p: dict[str, Any]) -> int:
        """Resolve a GA id by group_address_id OR group_address (printed form). Exactly one."""
        gid = p.get("group_address_id")
        g = p.get("group_address")
        if (gid is None) == (g is None):
            raise ValueError(
                "pass exactly one of group_address_id (int) or group_address (str, e.g. '10/1/2')"
            )
        if g is not None:
            ids = project.group_address_ids(g) if isinstance(g, str) else []
            if not ids:
                raise ValueError(f"no group address {g!r}")
            if len(ids) > 1:
                raise ValueError(f"group_address {g!r} is ambiguous (ids: {ids})")
            return ids[0]
        assert gid is not None  # proven by the exactly-one check above
        if not project.has_group_address(int(gid)):
            raise ValueError(f"no group address with id {gid}")
        return int(gid)

    def _on_group_address(
        apply: Callable[[int, dict[str, Any]], object],
    ) -> Callable[[dict[str, Any]], dict[str, Any]]:
        """An op on one group address: resolved once, before ``apply`` changes it."""

        def run(p: dict[str, Any]) -> dict[str, Any]:
            ga_id = _group_address_id(p)
            apply(ga_id, p)
            return {"group_address_id": ga_id}

        return run

    def _op_remove_group_address(p: dict[str, Any]) -> dict[str, Any]:
        ga_id = _group_address_id(p)
        lost = lost_with_group_addresses(project, [ga_id])
        project.remove_group_address(ga_id)
        return {"group_address_id": ga_id, **lost}

    def _parameters_device(p: dict[str, Any]) -> Any:
        device = _device(p)
        if parameters_in_plugin(device):
            raise ValueError(PLUGIN_PARAMETERS_ERROR.format(node_id=device.node_id))
        return device

    def _op_add_device(p: dict[str, Any]) -> dict[str, Any]:
        product = next(
            (
                x
                for x in catalog.get_products()
                if x.product_ref_id == p["product_ref_id"]
            ),
            None,
        )
        if product is None:
            raise ValueError(f"unknown product {p['product_ref_id']!r}")
        # A product without an application program (e.g. a power supply) has none to load.
        app = (
            catalog.get_application(product.application_id)
            if product.application_id is not None
            else None
        )
        if product.application_id is not None and app is None:
            raise ValueError(f"application for {p['product_ref_id']!r} not in catalog")
        space_id = p.get("space_id")
        if space_id is not None and project.find_space(space_id) is None:
            raise ValueError(f"no space with id {space_id}")
        count = p.get("count", 1)
        if count > 1:
            ids = add_several_devices(
                project,
                catalog,
                product,
                app,
                count=count,
                name=p.get("name") or "",
                space_id=space_id,
            )
            return {"node_id": ids[0], "node_ids": ids}
        node_id = project.add_device(
            product_ref_id=product.product_ref_id,
            hardware2program_ref_id=product.hardware2program_ref_id,
            name=p.get("name") or "",
            app=app,
            product=DeviceProduct.of(product, catalog.product_name(product)),
            space_id=space_id,
        )
        return {"node_id": node_id}

    def _op_set_individual_address(p: dict[str, Any]) -> dict[str, Any]:
        # A refused address raises its reason. One like "1.1.05" is stored as "1.1.5".
        device = _device(p)
        node_id = device.node_id
        project.set_device_individual_address(
            node_id, device.individual_address, p["address"]
        )
        stored = _device({"node_id": node_id}).individual_address
        return {"node_id": node_id, "address": stored}

    def _op_set_parameter(p: dict[str, Any]) -> dict[str, Any]:
        # As project_set_parameter (apply_parameter): one undo step, no silent retry of a rejected
        # set, the effective read-back value + side effects + what the edit showed or hid.
        device = _parameters_device(p)
        ref = p.get("parameter_ref_id")
        if not ref and p.get("parameter_id"):
            # The parameter's ref NOW: an earlier op of the batch may show it under another.
            ref = resolve_parameter_id(device, p["parameter_id"])
        value = p.get("value")
        # Apply-time semantic addressing: resolve {label, subtree_id, value_label} NOW, against the
        # device state AFTER any earlier ops in this batch, so a child a prior op just activated
        # resolves (closes the parent->child dependency the plain ref form cannot express up front).
        if not ref:
            label = p.get("label")
            if not label:
                raise ValueError(
                    "set_parameter needs parameter_ref_id, parameter_id, or a label to resolve"
                )
            resolved = resolve_in_scope(
                list(device.get_ui()),
                p.get("subtree_id"),
                label,
                p.get("value_label"),
                node_id=device.node_id,
                tree_token=p.get("tree_token"),
            )
            ref = resolved["ref_id"]
            if value is None:
                value = resolved.get("resolved_value")
        if value is None:
            raise ValueError("set_parameter needs value (or value_label with a label)")
        # Values are stored as text. A JSON number is taken as its text (_value_issue refuses
        # everything else).
        value = str(value)
        # The editable check runs AFTER resolution: a label op whose scope an earlier batch op just
        # reshaped is checked against the current access, same as the standalone setter.
        return {
            "node_id": device.node_id,
            **apply_parameter(
                project, device, ref, value, confirm=p.get("confirm", False)
            ),
        }

    def _op_link_com_object(p: dict[str, Any]) -> dict[str, Any]:
        # Same feedback as the standalone project_link_com_object (idempotent dedup, dpt_mismatch,
        # sending). None means the service refused the link; surface it as an error.
        device = _device(p)
        ref = p["com_object_ref_id"]
        co = device.find_com_object(ref)
        if co is None:
            raise ValueError(no_com_object(device, ref))
        if co.db_id is None:
            raise ValueError(f"com-object {ref!r} is not linkable (not instantiated)")
        ga_id = _group_address_id(p)
        result = perform_link(
            project,
            device.node_id,
            ref,
            co,
            ga_id,
            p.get("is_sending"),
            hidden=com_object_hidden(device, ref),
        )
        if result is None:
            raise ValueError(
                f"could not link com-object to group address {ga_id} "
                "(check the group address id exists; a Security-On group address only takes "
                "securely commissioned devices)"
            )
        return result

    def _op_set_com_object_sending(p: dict[str, Any]) -> dict[str, Any]:
        return perform_set_sending(
            project, _device(p), p["com_object_ref_id"], _group_address_id(p)
        )

    def _op_unlink_com_object(p: dict[str, Any]) -> dict[str, Any]:
        # By the link's id, or by the linked pair (device, com_object_ref_id, ga).
        if "assignment_id" in p:
            link_id = int(p["assignment_id"])
        else:
            link_id = link_id_between(
                project, _device(p), p["com_object_ref_id"], _group_address_id(p)
            )
        perform_unlink(project, link_id)
        return {"assignment_id": link_id}

    def _op_change_bus_interface(p: dict[str, Any]) -> dict[str, Any]:
        return change_bus_interface(
            project,
            _device(p),
            p["interface"],
            p["action"],
            group_address_ids=p.get("group_address_ids"),
            group_addresses=p.get("group_addresses"),
            group_range_ids=p.get("group_range_ids"),
            group_ranges=p.get("group_ranges"),
        )

    def _op_rename_device(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        project.set_device_text(
            device.node_id,
            name=p.get("name"),
            description=p.get("description"),
            expected_name=p.get("expected_name"),
            expected_description=p.get("expected_description"),
        )
        return {"node_id": device.node_id}

    def _op_move_device_to_segment(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p, include_unloaded=True)
        project.move_device_to_segment(device.node_id, int(p["segment_id"]))
        return {"node_id": device.node_id}

    def _op_remove_device(p: dict[str, Any]) -> dict[str, Any]:
        node_id = _device(p, include_unloaded=True).node_id
        keys = removed_loaded_keys(project, lambda: project.remove_device(node_id))
        return {"node_id": node_id, "devices_with_loaded_key": keys}

    def _op_set_comment(p: dict[str, Any]) -> dict[str, Any]:
        kind = p["kind"]
        if kind not in _COMMENT_KINDS:
            raise ValueError(f"kind must be one of: {', '.join(_COMMENT_KINDS)}")
        element_id = int(p.get("element_id", 0))
        field = p.get("field", "comment")
        if field not in ("comment", "installation_hints"):
            raise ValueError("field must be comment or installation_hints")
        text = comment_rich_text(p.get("text"), p.get("paragraphs"))
        set_comment(project, kind, element_id, field, text)
        return {"kind": kind, "element_id": element_id, "field": field}

    def _op_set_status(p: dict[str, Any]) -> dict[str, Any]:
        kind = p["kind"]
        if kind not in _STATUS_KINDS:
            raise ValueError(f"kind must be one of: {', '.join(_STATUS_KINDS)}")
        if p["status"] not in _STATUSES:
            raise ValueError(f"status must be one of: {', '.join(_STATUSES)}")
        element_id = p.get("element_id", p.get("node_id"))
        target = status_target(
            project,
            kind,
            None if element_id is None else int(element_id),
            p.get("device_address"),
        )
        project.set_completion_status(kind, target, p["status"])
        return {"kind": kind, "element_id": target, "status": p["status"]}

    def _op_set_com_object_flag(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        ref = p["com_object_ref_id"]
        co = device.find_com_object(ref)
        if co is None:
            raise ValueError(no_com_object(device, ref))
        if co.db_id is None:
            raise ValueError(f"com-object {ref!r} is not editable (not instantiated)")
        if reason := locked_flag_error(co, p["flag"], p["value"]):
            raise ValueError(reason)
        project.set_flag(device, ref, p["flag"], p["value"])
        return {"node_id": device.node_id, "com_object_ref_id": ref}

    def _op_rename_group_range(p: dict[str, Any]) -> dict[str, Any]:
        range_id = int(p["group_range_id"])
        if project.element_details("group_range", range_id) is None:
            raise ValueError(f"no group range with id {range_id}")
        project.rename_group_range(range_id, p["name"].strip())
        return {"group_range_id": range_id}

    def _op_rename_function(p: dict[str, Any]) -> dict[str, Any]:
        function_id = int(p["function_id"])
        if project.find_function(function_id) is None:
            raise ValueError(f"no function with id {function_id}")
        project.rename_function(function_id, p["name"].strip())
        return {"function_id": function_id}

    def _op_set_com_object_acknowledgement(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        co = device.find_com_object(p["com_object_ref_id"])
        if co is None or co.db_id is None:
            raise ValueError("Group object is not instantiated")
        ga_id = _group_address_id(p)
        project.set_com_object_acknowledgement(co.db_id, ga_id, p["enabled"])
        return {
            "node_id": device.node_id,
            "group_address_id": ga_id,
            "acknowledges": p["enabled"],
        }

    def _op_create_group_address(p: dict[str, Any]) -> dict[str, Any]:
        address = p.get("address")
        check_datapoint_type(ctx, p.get("dpt"))
        ga_id = project.create_group_address(address, p.get("name") or "", p.get("dpt"))
        if ga_id is None:
            raise ValueError(
                f"could not create group address {address!r} (invalid for the project's style)"
            )
        return {"group_address_id": ga_id}

    def _op_create_area(p: dict[str, Any]) -> dict[str, Any]:
        medium = p.get("medium")
        area_id = project.create_area(
            p["area_number"],
            p.get("name") or "",
            MEDIA[medium] if medium is not None else None,
        )
        return {"area_id": area_id, "medium": medium}

    def _op_create_line(p: dict[str, Any]) -> dict[str, Any]:
        area_id = int(p["area_id"])
        if all(area.id != area_id for area in project.get_areas()):
            raise ValueError(f"no area with id {area_id}")
        medium = p.get("medium")
        line_id = project.create_line(
            area_id,
            p["line_number"],
            p.get("name") or "",
            MEDIA[medium] if medium is not None else None,
        )
        assert line_id is not None
        return {"line_id": line_id, "medium": line_medium(project, line_id)}

    def _set_group_address_dpt(ga_id: int, p: dict[str, Any]) -> None:
        check_datapoint_type(ctx, p.get("dpt"))
        project.set_group_address_dpt(ga_id, p.get("dpt"))

    def _move_group_address(ga_id: int, p: dict[str, Any]) -> None:
        reason = project.move_group_address(ga_id, int(p["group_range_id"]))
        if reason:
            raise ValueError(reason)

    # Handlers raise ValueError on bad input. The device identifier (node_id | device_address) is
    # NOT in `required` because the op itself picks the right form and errors clearly; same for
    # group_address_id | group_address on link.
    def _op_plugin(p: dict[str, Any], op: str) -> dict[str, Any]:
        device = _device(p)
        if op == "setup_plugin":
            lost = project.setup_plugin(device)
        elif op == "import_stored_plugin_config":
            lost = project.import_stored_plugin_config(device)
        elif op == "import_plugin_config":
            lost = project.import_plugin_config(device, str(p["config_json"]).encode())
        else:
            lost = project.edit_plugin_parameter(
                device, str(p["ref_id"]), str(p["value"])
            )
        return {"node_id": device.node_id, "lost_links": lost}

    def _op_mdt_symbol(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        project.set_mdt_symbol(device.node_id, p["slot"], p.get("grayscale_hex"))
        return {"node_id": device.node_id}

    def _op_mdt_library(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        project.set_mdt_symbol_library(device.node_id, p["new_library"])
        return {"node_id": device.node_id}

    def _op_mdt_defaults(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        project.load_mdt_default_symbols(
            device.node_id, new_library=p.get("new_library", False)
        )
        return {"node_id": device.node_id}

    def _op_mdt_import_library(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        project.import_mdt_symbol_library(
            device.node_id,
            Path(full_path(p["path"])).read_bytes(),
            invert=p.get("invert", False),
        )
        return {"node_id": device.node_id}

    def _op_mdt_import_defaults(p: dict[str, Any]) -> dict[str, Any]:
        from xknxeditor.vendor.mdt.symbol_resources import MAX_APP_SIZE

        device = _device(p)
        with Path(full_path(p["path"])).open("rb") as stream:
            archive = stream.read(MAX_APP_SIZE + 1)
        project.import_mdt_default_library(device.node_id, archive)
        return {"node_id": device.node_id}

    def _op_mdt_restore(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        project.restore_mdt_symbol(device.node_id, p["slot"])
        return {"node_id": device.node_id}

    def _op_mdt_layout(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        project.set_mdt_layout(
            device.node_id, p["page_number"], p["name"], p["orientation"], p["tiles"]
        )
        return {"node_id": device.node_id}

    def _op_edit_rcp(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        return {
            "node_id": device.node_id,
            "lost_links": project.edit_rcp(device, p["edits"]),
        }

    def _op_edit_gira_smartsensor(p: dict[str, Any]) -> dict[str, Any]:
        from editor_mcp.tools.gira_smartsensor import confirmation_message
        from xknxeditor.app.plugin_providers import PluginConfirmation, provider_for
        from xknxeditor.app.plugin_providers.gira_lkext import PROVIDER as SMARTSENSOR
        from xknxeditor.app.plugins.project.messages import S

        device = _device(p)
        if provider_for(device) is not SMARTSENSOR:
            raise ValueError(S.GIRA_LKEXT_NOT_A_SENSOR)
        try:
            lost = project.edit_plugin_actions(device, p["edits"])
        except PluginConfirmation as question:
            raise ValueError(confirmation_message(question)) from question
        return {"node_id": device.node_id, "lost_links": lost}

    def _op_edit_carel(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        try:
            result = carel.edit(project, device.node_id, str(p["action"]), p)
        except CarelConfirmation as question:
            raise ValueError(carel.confirmation_message(question)) from question
        return {"node_id": device.node_id, **result}

    def _op_set_griesser(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        griesser.change(project, device.node_id, p)
        return {"node_id": device.node_id}

    def _op_edit_beg_dali(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        beg_dali.edit(project, device.node_id, p)
        return {"node_id": device.node_id}

    def _op_edit_smarttouch(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        item = smarttouch.edit(project, device.node_id, str(p["action"]), p)
        return {"node_id": device.node_id, "id": item}

    def _op_mdt_visucontrol(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        return {
            "node_id": device.node_id,
            "lost_links": project.import_mdt_visucontrol(
                device.node_id, Path(full_path(p["path"])).read_bytes()
            ),
        }

    def _op_edit_e64pro(p: dict[str, Any]) -> dict[str, Any]:
        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro

        device = _device(p)
        channel = p.get("channel", 0)
        if type(channel) is not int:
            raise ValueError("channel must be a number")
        entry = project.dali_channel_data(device, channel)
        if entry is None or e64pro.revision(entry[1]) != p["revision"]:
            raise ValueError("DALI revision changed")
        edits: list[e64pro.Edit] = []
        if not isinstance(p["edits"], list):
            raise ValueError("edits must be a list")
        for item in cast("list[object]", p["edits"]):
            if not isinstance(item, dict):
                raise ValueError("Each DCA edit must be an object")
            edit = cast("dict[str, Any]", item)
            if any(
                type(value) is not int if key == "row" else not isinstance(value, str)
                for key, value in edit.items()
            ):
                raise ValueError("DCA edits require text fields and an integer row")
            try:
                edits.append(e64pro.Edit(**edit))
            except TypeError as exc:
                raise ValueError("Invalid DCA edit fields") from exc
        data = project.edit_e64pro(device, entry[1], edits, channel)
        return {"node_id": device.node_id, "revision": e64pro.revision(data)}

    def _op_import_insta_dgwd(p: dict[str, Any]) -> dict[str, Any]:
        device = _device(p)
        if not isinstance(p["xml"], str) or not isinstance(p["revision"], str):
            raise ValueError("DALI exchange XML and revision must be text")
        return {
            "node_id": device.node_id,
            "revision": project.import_insta_dgwd(
                device, p["revision"], p["xml"].encode("utf-8")
            ),
        }

    def _op_edit_gira_gateway(p: dict[str, Any]) -> dict[str, Any]:
        from editor_mcp.tools.gira_dali import apply_gira_gateway_edit

        return apply_gira_gateway_edit(
            project, _device(p), p["action"], p.get("options", {})
        )

    def _op_edit_gira_dali(p: dict[str, Any]) -> dict[str, Any]:
        from editor_mcp.tools.gira_dali import apply_gira_dali_edit

        device = _device(p)
        action = p["action"]
        if not isinstance(action, str):
            raise ValueError("action must be a string")
        line = p.get("line", 0)
        if type(line) is not int:
            raise ValueError("line must be an integer")
        for key in ("short_address", "target_short_address", "group", "device_no"):
            value = p.get(key)
            if value is not None and type(value) is not int:
                raise ValueError(f"{key} must be an integer")
        for key in ("groups", "members"):
            value = p.get(key)
            if value is not None and (
                not isinstance(value, list)
                or any(type(item) is not int for item in cast("list[object]", value))
            ):
                raise ValueError(f"{key} must be a list of integers")
        name = p.get("name")
        if name is not None and not isinstance(name, str):
            raise ValueError("name must be a string")
        allow_multiple_groups = p.get("allow_multiple_groups")
        if allow_multiple_groups is not None and not isinstance(
            allow_multiple_groups, bool
        ):
            raise ValueError("allow_multiple_groups must be a boolean")
        update_project_id = p.get("update_project_id", False)
        if not isinstance(update_project_id, bool):
            raise ValueError("update_project_id must be a boolean")
        return apply_gira_dali_edit(
            project,
            device,
            action=action,
            line=line,
            short_address=p.get("short_address"),
            target_short_address=p.get("target_short_address"),
            group=p.get("group"),
            groups=p.get("groups"),
            members=p.get("members"),
            device_no=p.get("device_no"),
            name=name,
            allow_multiple_groups=allow_multiple_groups,
            update_project_id=update_project_id,
        )

    def _op_edit_siemens_dali2(p: dict[str, Any]) -> dict[str, Any]:
        from editor_mcp.tools.siemens_dali2 import apply_siemens_dali2_edit

        node_id = p.get("node_id")
        if node_id is not None and type(node_id) is not int:
            raise ValueError("node_id must be an integer")
        device_address = p.get("device_address")
        if device_address is not None and not isinstance(device_address, str):
            raise ValueError("device_address must be a string")
        device = _device(p)
        action = p["action"]
        if not isinstance(action, str):
            raise ValueError("action must be a string")
        line = p.get("line", 0)
        if type(line) is not int:
            raise ValueError("line must be an integer")
        short_address = p["short_address"]
        if type(short_address) is not int:
            raise ValueError("short_address must be an integer")
        for key in ("channel", "random_address", "instance_number", "resolution"):
            value = p.get(key)
            if value is not None and type(value) is not int:
                raise ValueError(f"{key} must be an integer")
        kind = p.get("kind")
        if kind is not None and not isinstance(kind, str):
            raise ValueError("kind must be a string")
        return apply_siemens_dali2_edit(
            project,
            device,
            action=cast(Any, action),
            line=line,
            short_address=short_address,
            channel=p.get("channel"),
            random_address=p.get("random_address"),
            kind=cast(Any, kind),
            instance_number=p.get("instance_number"),
            resolution=p.get("resolution"),
        )

    return {
        "add_device": _Operation(
            ("product_ref_id",), ("name", "space_id", "count"), _op_add_device
        ),
        "rename_device": _Operation(
            (),
            (*_DEVICE, "name", "description", "expected_name", "expected_description"),
            _op_rename_device,
        ),
        "move_device_to_segment": _Operation(
            ("segment_id",), _DEVICE, _op_move_device_to_segment
        ),
        "remove_device": _Operation((), _DEVICE, _op_remove_device),
        "set_individual_address": _Operation(
            ("address",), _DEVICE, _op_set_individual_address
        ),
        "set_parameter": _Operation(
            (),
            (
                *_DEVICE,
                "parameter_ref_id",
                "parameter_id",
                "label",
                "subtree_id",
                "tree_token",
                "value_label",
                "value",
                "confirm",
            ),
            _op_set_parameter,
        ),
        "import_mdt_visucontrol": _Operation(("path",), _DEVICE, _op_mdt_visucontrol),
        "set_mdt_symbol": _Operation(
            ("slot",), (*_DEVICE, "grayscale_hex"), _op_mdt_symbol
        ),
        "load_mdt_default_symbols": _Operation(
            (), (*_DEVICE, "new_library"), _op_mdt_defaults
        ),
        "import_mdt_symbol_library": _Operation(
            ("path",), (*_DEVICE, "invert"), _op_mdt_import_library
        ),
        "import_mdt_default_library": _Operation(
            ("path",), _DEVICE, _op_mdt_import_defaults
        ),
        "restore_mdt_symbol": _Operation(("slot",), _DEVICE, _op_mdt_restore),
        "set_mdt_layout": _Operation(
            ("page_number", "name", "orientation", "tiles"), _DEVICE, _op_mdt_layout
        ),
        "set_mdt_symbol_library": _Operation(
            ("new_library",), _DEVICE, _op_mdt_library
        ),
        "edit_smarttouch": _Operation(
            ("action",), smarttouch.ACTION_PARAMS, _op_edit_smarttouch
        ),
        "edit_carel": _Operation(("action",), carel.ACTION_PARAMS, _op_edit_carel),
        "set_griesser": _Operation(
            ("channels",),
            (*_DEVICE, "library", "product", "motor", "from_channel"),
            _op_set_griesser,
        ),
        "edit_beg_dali": _Operation(
            ("action",), beg_dali.ACTION_PARAMS, _op_edit_beg_dali
        ),
        "edit_rcp": _Operation(("edits",), _DEVICE, _op_edit_rcp),
        "edit_gira_smartsensor": _Operation(
            ("edits",), _DEVICE, _op_edit_gira_smartsensor
        ),
        "setup_plugin": _Operation(
            (), _DEVICE, lambda p: _op_plugin(p, "setup_plugin")
        ),
        "import_stored_plugin_config": _Operation(
            (), _DEVICE, lambda p: _op_plugin(p, "import_stored_plugin_config")
        ),
        "import_plugin_config": _Operation(
            ("config_json",), _DEVICE, lambda p: _op_plugin(p, "import_plugin_config")
        ),
        "set_plugin_parameter": _Operation(
            ("ref_id", "value"),
            _DEVICE,
            lambda p: _op_plugin(p, "set_plugin_parameter"),
        ),
        "edit_e64pro": _Operation(
            ("revision", "edits"), (*_DEVICE, "channel"), _op_edit_e64pro
        ),
        "import_insta_dgwd": _Operation(
            ("revision", "xml"), _DEVICE, _op_import_insta_dgwd
        ),
        "edit_gira_dali": _Operation(
            ("action",),
            (
                *_DEVICE,
                "line",
                "short_address",
                "target_short_address",
                "group",
                "groups",
                "members",
                "device_no",
                "name",
                "allow_multiple_groups",
                "update_project_id",
            ),
            _op_edit_gira_dali,
        ),
        "edit_gira_gateway": _Operation(
            ("action",), (*_DEVICE, "options"), _op_edit_gira_gateway
        ),
        "edit_siemens_dali2": _Operation(
            ("action", "short_address"),
            (
                *_DEVICE,
                "line",
                "channel",
                "random_address",
                "kind",
                "instance_number",
                "resolution",
            ),
            _op_edit_siemens_dali2,
        ),
        "set_com_object_flag": _Operation(
            ("com_object_ref_id", "flag", "value"), _DEVICE, _op_set_com_object_flag
        ),
        "set_com_object_acknowledgement": _Operation(
            ("com_object_ref_id", "enabled"),
            (*_DEVICE, *_GA),
            _op_set_com_object_acknowledgement,
        ),
        "create_group_address": _Operation(
            (), ("address", "name", "dpt"), _op_create_group_address
        ),
        "rename_group_address": _Operation(
            ("name",),
            _GA,
            _on_group_address(
                lambda ga_id, p: project.rename_group_address(ga_id, p["name"])
            ),
        ),
        "set_group_address_central": _Operation(
            ("central",),
            _GA,
            _on_group_address(
                lambda ga_id, p: project.set_group_address_central(
                    ga_id, bool(p["central"])
                )
            ),
        ),
        "set_group_address_written_by_another_program": _Operation(
            ("written",),
            _GA,
            _on_group_address(
                lambda ga_id, p: project.set_group_address_written_by_another_program(
                    ga_id, bool(p["written"])
                )
            ),
        ),
        "rename_group_range": _Operation(
            ("group_range_id", "name"), (), _op_rename_group_range
        ),
        "rename_function": _Operation(("function_id", "name"), (), _op_rename_function),
        "set_group_address_dpt": _Operation(
            (), (*_GA, "dpt"), _on_group_address(_set_group_address_dpt)
        ),
        "move_group_address": _Operation(
            ("group_range_id",), _GA, _on_group_address(_move_group_address)
        ),
        "remove_group_address": _Operation((), _GA, _op_remove_group_address),
        "link_com_object": _Operation(
            ("com_object_ref_id",), (*_DEVICE, *_GA, "is_sending"), _op_link_com_object
        ),
        "set_com_object_sending": _Operation(
            ("com_object_ref_id",), (*_DEVICE, *_GA), _op_set_com_object_sending
        ),
        "unlink_com_object": _Operation(
            (),
            ("assignment_id", *_DEVICE, "com_object_ref_id", *_GA),
            _op_unlink_com_object,
        ),
        "change_bus_interface_group_addresses": _Operation(
            ("interface", "action"),
            (
                *_DEVICE,
                "group_address_ids",
                "group_addresses",
                "group_range_ids",
                "group_ranges",
            ),
            _op_change_bus_interface,
        ),
        "create_area": _Operation(
            ("area_number",), ("name", "medium"), _op_create_area
        ),
        "create_line": _Operation(
            ("area_id", "line_number"), ("name", "medium"), _op_create_line
        ),
        "set_comment": _Operation(
            ("kind",), ("element_id", "field", "text", "paragraphs"), _op_set_comment
        ),
        "set_status": _Operation(
            ("kind", "status"), ("element_id", *_DEVICE), _op_set_status
        ),
        "set_description": _Operation(
            ("kind", "element_id", "description"),
            (),
            lambda p: (
                set_description(
                    project, p["kind"], int(p["element_id"]), p["description"]
                ),
                {"kind": p["kind"], "element_id": int(p["element_id"])},
            )[1],
        ),
        **_tool_operations(project),
    }


def _tool_operations(project: ProjectService) -> _Handlers:
    """The ops of :data:`_TOOL_OPS` on ``project``."""

    def as_tool(model: type[_ToolOp]) -> _Operation:
        fields = model.model_fields
        return _Operation(
            tuple(name for name, field in fields.items() if field.is_required()),
            tuple(name for name, field in fields.items() if not field.is_required()),
            lambda p: model.model_validate(p).apply(project),
        )

    return {op: as_tool(model) for op, model in _TOOL_OPS.items()}


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    project = ctx.api.project
    handlers = _operations(ctx, project, ctx.api.catalog)

    def _validate(
        op: dict[str, Any], index: int, style: GroupAddressStyle
    ) -> dict[str, Any]:
        name = op.get("op")
        if issue := unknown_names("keys of the operation", op, ("op", "params")):
            return {"index": index, "op": name, "valid": False, "issue": issue}
        given: Any = op.get("params") or {}
        if not isinstance(given, dict):
            return {
                "index": index,
                "op": name,
                "valid": False,
                "issue": "params must be an object of names and values",
            }
        params = cast("dict[str, Any]", given)
        if not isinstance(name, str) or name not in handlers:
            return {
                "index": index,
                "op": name,
                "valid": False,
                "issue": f"unknown op {name!r}; allowed: {', '.join(sorted(handlers))}",
            }
        missing = [k for k in handlers[name].required if k not in params]
        if missing:
            return {
                "index": index,
                "op": name,
                "valid": False,
                "issue": f"missing params: {', '.join(missing)}",
            }
        if (
            name == "unlink_com_object"
            and "assignment_id" not in params
            and "com_object_ref_id" not in params
        ):
            return {
                "index": index,
                "op": name,
                "valid": False,
                "issue": "missing params: assignment_id, or com_object_ref_id with device and ga",
            }
        if issue := _unknown_params_issue(handlers[name], params):
            return {"index": index, "op": name, "valid": False, "issue": issue}
        if name == "rename_device":
            error = device_text_error(
                params.get("name"),
                params.get("description"),
                params.get("expected_name"),
                params.get("expected_description"),
            )
            if error:
                return {"index": index, "op": name, "valid": False, "issue": error}
        if name == "set_com_object_flag" and params.get("flag") not in _FLAGS:
            return {
                "index": index,
                "op": name,
                "valid": False,
                "issue": f"flag must be one of: {', '.join(_FLAGS)}",
            }
        if name in _TOOL_OPS:
            issue = _tool_op_issue(_TOOL_OPS[name], params)
        else:
            issue = _address_issue(name, params.get("address"), style) or _value_issue(
                name, params
            )
        if issue is not None:
            return {"index": index, "op": name, "valid": False, "issue": issue}
        return {"index": index, "op": name, "valid": True}

    @tool("destructive", edits_project=True)
    def project_batch(
        operations: list[dict[str, Any]],
        atomic: bool = True,
        dry_run: bool = False,
        one_undo_step: bool = False,
    ) -> dict[str, Any]:
        """Apply project edits in order. Each operations entry is {"op": name, "params": {...}}.
        An unknown key or param is refused with the allowed ones, also in a dry run.
        These are undoable project steps; applying changes to hardware requires connection tools.
        A batch may require multiple project_undo calls; with one_undo_step=true a single one
        takes back all its edits. Before a batch that changes many devices or group addresses, show
        the user its dry_run and offer a backup (backup_create). IDs must be known before the call;
        later operations cannot reference earlier results — but a printed ``group_address`` is resolved
        when its op runs, so it can name a group address an earlier op of the batch created.

        If the project has changed since ``expected_project_revision``, the whole batch is
        refused and nothing is applied, even when atomic is false.
        Both dry runs and applied batches return ``project_revision``, the revision after
        the call, including after a rollback.

        Device-scoped ops accept either ``node_id`` (int) OR ``device_address`` (str, e.g. "1.0.30");
        GA-scoped ops accept either ``group_address_id`` (int) OR ``group_address`` (str, e.g.
        "10/1/2"). Pass exactly one of each pair. In the list below, "device" and "ga" are
        placeholders for these pairs, not param names: write e.g. {"device_address": "1.0.30"},
        never {"device": "1.0.30"}.
        A device whose product data is missing (product_data_missing in project_list_devices) is
        only taken by remove_device, move_device_to_segment, park_device, unlink_device and
        set_device_space.

        Supported ops with required params (optional params in brackets) and success result fields:
        - add_device: product_ref_id [name, space_id, count] -> {node_id}; uses the first matching
          catalog product; with space_id it is added to that space, on its Current Line. Its
          address is the one project_add_device gives it. With count (1 to 100) above 1 it adds
          several, or none, and names them as project_add_device does -> {node_id, node_ids}.
        - rename_device: device, [name] [description] (at least one) -> {node_id}.
          For each field being written, pass [expected_name] or [expected_description] from
          project_get_device to reject both changes on a mismatch. Null skips that check.
          A field already at the requested value is left alone.
        - move_device_to_segment: device, segment_id -> {node_id}; as
          project_move_device_to_segment (several devices, also from different lines, as one
          "Move to" of a multi-selection does).
        - remove_device: device -> {node_id, devices_with_loaded_key}; as project_remove_device
          (several devices in one batch, as "Delete" of a multi-selection does).
          devices_with_loaded_key names the device when its KNX Secure key was deleted with it.
        - set_individual_address: device, address -> {node_id, address (as stored)}.
        - setup_plugin: device. Initialize the mapped native provider; returns lost_links.
        - import_stored_plugin_config: device. Convert a verified stored plugin blob; returns lost_links.
        - import_plugin_config: device, config_json. Atomic mapped-provider configuration import.
        - set_plugin_parameter: device, ref_id, value. Native field edit in the displayed unit/format
          (or a choice's value), not raw_value; returns lost_links.
        - edit_e64pro: device, revision, edits [channel=0] -> {node_id, revision}. Pass the
          revision from project_e64pro_read, for the same channel. Each edit takes the section, slot, action and optional row, field,
          value, target and index from project_e64pro_edit. All edits for the device form one
          undo step. Later edits use the row positions after earlier ones.
        - import_mdt_visucontrol: device, path (local .etsvcp). Returns lost_links.
        - set_mdt_symbol: device, slot (zero-based), grayscale_hex (4096 pixels; null removes the override).
        - restore_mdt_symbol: device, slot (zero-based). Store the default from the attached symbol library.
        - import_mdt_default_library: device, path (.etsapp/resource ZIP). Add shared standard pixels; retain custom symbols and selections.
        - set_mdt_symbol_library: device, new_library (bool). Select the default symbol library.
        - set_mdt_layout: device, page_number, name, orientation (V/H), tiles. Replace a GTS page.
        - edit_rcp: device, edits -> {node_id, lost_links}. Native panel actions and validation
          as project_rcp_edit, applied in one undo step.
        - edit_gira_smartsensor: device, edits -> {node_id, lost_links}. Changes of a Gira
          SmartSensor's configuration as project_gira_smartsensor_edit (set/add/delete/reset; a
          question of the plug-in fails the op, send the edit again with confirm: true).
        - edit_carel: device, action -> {node_id, number?}. One change of a Carel Modbus-KNX
          gateway, as the project_carel_* tool of the same name with its arguments: "add"
          (variable) -> number, "delete" (number [confirm]), "set_knx_type" (number,
          datapoint_type [confirm]), "set" (number, field, value), "set_general" (setting,
          value), "set_table" (table [name] [count]), "set_entry" (table, entry [value]
          [text]). A question fails the op: send it again with confirm: true.
        - set_griesser: device, channels [library, product, motor] [from_channel] -> {node_id}.
          The facade product and/or motor of a Griesser actuator's channels, or a copy of
          one channel's, as project_griesser_set.
        - edit_beg_dali: device, action -> {node_id}. One change of a B.E.G. DALI KNX
          gateway's configuration, as project_beg_dali_edit with its arguments: "set_parameter"
          (dali_device, key, value), "set_group" (dali_device, group, member [channel]),
          "set_scene" (dali_device, scene, level or remove=true), "set_device_number"
          (dali_device, device_number or remove=true), "set_location" (dali_device, location) or "set_gateway" ([name]
          [description]).
        - edit_smarttouch: device, action -> {node_id, id}. One change of a Busch-Jaeger
          (or ABB) touch panel, as the project_smarttouch_* tool of the same name: action
          "add" (kind [parent_id=1000, name, function_code, position]), "rename" (item_id,
          name), "move" (item_id, index [parent_id]), "move_control" (control_id, position),
          "resize_control" (control_id, columns [rows]), "delete" (item_id),
          "set_alarms_enabled" (enabled: true or false), "set_parameter" (ref_id, value; as
          project_smarttouch_set_parameter), "copy" / "cut" (item_id, target_id [position]),
          "add_favourite" (control_id [name]), "rename_favourite" (index, name),
          "delete_favourite" (index), "place_favourite" (index, page_id, position),
          "set_mounting" (vertical: true or false) or "repair". id is the added or changed item's (a
          favourite's index; null for set_alarms_enabled, set_parameter, set_mounting and
          repair).
        - set_parameter: device, optional confirm=true to approve a reported native association loss,
          (parameter_ref_id | parameter_id | label [subtree_id tree_token]
          [value_label]), value? -> {node_id, ref_id, requested, value, value_text?, active, tree_token,
          changed?, lost_links?} (tree_token as for project_set_parameter: the tree after this op).
          value is a text; a number is taken as its text (1 as "1").
          Address the parameter by parameter_ref_id; by parameter_id (the ref_id without its
          trailing "_R-…", resolved AT THIS OP'S TURN to the ref the device shows the parameter
          with, so a value after an op that switched e.g. its time base reaches the parameter's
          new ref); or by label (resolved AT THIS OP'S TURN within subtree_id,
          so a child a prior op in the batch just activated resolves; a SCOPED label requires
          tree_token from the project_parameter_tree response its subtree_id came from, so an op
          whose scope an earlier batch op invalidated fails explicitly instead of silently retargeting;
          value_label gives an enum's value). value is read back after the edit; changed lists
          calculated side effects; lost_links lists links a function/mode change dropped;
          shown_parameters, hidden_parameters, shown_com_objects and hidden_com_objects (when not
          empty) are what the edit showed or hid, as for project_set_parameter.
        - import_insta_dgwd: device, revision, xml -> {node_id, revision}. Import complete
          DALI gateway .dgwd parameters offline, using the revision from project_insta_dgwd_read.
          Same validation, supported applications and undo as project_insta_dgwd_import.
        - edit_gira_gateway: device, action, options (same options as project_gira_gateway_edit)
        - edit_gira_dali: device, action [line=0, short_address, target_short_address, group,
          groups, members, device_no, name, allow_multiple_groups, update_project_id=false] ->
          updated line data as project_gira_dali_edit. Offline edit of saved ``IBN.*`` and
          single-device Gira/Insta DALI parameters (actions: ``set_ecg_groups``,
          ``set_group_members``, ``move_or_swap_ecg``, ``remove_ecg``, ``assign_single_device``,
          ``rename_ecg``, ``rename_sensor``).
        - edit_siemens_dali2: device, action, short_address [line=0, channel, random_address,
          kind, instance_number, resolution] -> updated line data as project_siemens_dali2_edit.
          Offline edit of Siemens DALI-2 line 1 channel assignments (actions: ``assign_ecg``,
          ``unassign_ecg``, ``assign_sensor``, ``unassign_sensor``).
        - set_com_object_flag: device, com_object_ref_id, flag, value -> {node_id, com_object_ref_id}.
          Changing a flag that the product locks (locked_flags of the object) is refused.
        - set_com_object_acknowledgement: device, com_object_ref_id, ga, enabled ->
          {node_id, group_address_id, acknowledges}. Powerline links only, one undo step.
        - create_group_address: [address, name, dpt] -> {group_address_id}; dpt as for
          set_group_address_dpt, set in the same step. An address in use is an error that names
          the group address that has it, with its id.
        - rename_group_address: ga, name -> {group_address_id}.
        - set_group_address_central: ga, central (bool) -> {group_address_id}.
        - set_group_address_written_by_another_program: ga, written (bool) ->
          {group_address_id}. As project_set_group_address_written_by_another_program: Health
          then counts the group address as having a value source.
        - rename_group_range: group_range_id, name -> {group_range_id}.
        - rename_function: function_id, name -> {function_id}.
        - set_group_address_dpt: ga [dpt; omitted/null clears] -> {group_address_id}, and
          size_mismatches as project_set_group_address_dpt.
        - move_group_address: ga, group_range_id -> {group_address_id}; as
          project_move_group_address. For the same change of several group addresses use
          project_move_group_addresses, project_remove_group_addresses and
          project_set_group_addresses_dpt.
        - remove_group_address: ga -> {group_address_id, lost_links?}; lost_links as for
          project_remove_group_address.
        - link_com_object: device, com_object_ref_id, ga [is_sending] ->
          {link_id, node_id, com_object_ref_id, com_object_db_id, group_address_id, is_sending,
          already_linked, dpt_mismatch?, replaced_sending_group_address_ids?, hidden?} (same feedback
          as the standalone tool; idempotent).
        - set_com_object_sending: device, com_object_ref_id, ga -> {node_id, com_object_ref_id,
          group_address_id, link_id, is_sending, replaced_sending_group_address_ids?,
          dpt_mismatch?, hidden?}; the object sends on this linked group address from then on, as
          project_set_com_object_sending.
        - unlink_com_object: assignment_id, or device, com_object_ref_id, ga (the linked pair) ->
          {assignment_id}. For several links use project_unlink_com_objects.
        - change_bus_interface_group_addresses: device, interface, action ("add" or "remove"),
          group_address_ids | group_addresses | group_range_ids | group_ranges (one or more) ->
          {node_id, changed, needs_download, bus_interface}; the group addresses of a tunnel, as
          project_change_bus_interface_group_addresses.
        - create_area: area_number (0-15) [name, medium] -> {area_id, medium}; the main line is
          made only with a medium (TP, PL, RF, IP or IoT), else medium is null.
        - create_line: area_id, line_number (0-15) [name, medium] -> {line_id, medium}; medium as
          for project_create_line, the result names the one the line got.
        The next thirteen are the tools of the same name (project_create_space, ...), with their
        params, results and refusals:
        - create_space: space_type [name, parent_id, usage, count] -> {space_id, space_ids, ...}
        - rename_space: space_id, name
        - move_space: space_id [new_parent_id; omitted/null: top level]
        - set_device_space: device [space_id; omitted/null: in no space]
        - park_device: device
        - unlink_device: device; takes it off its line, not its links
        - create_function: space_id [name, function_type, count] -> {function_id, function_ids, ...}
        - set_function_type: function_id, function_type
        - add_function_group_address: function_id, ga [role] -> {link_id, ...}
        - set_function_group_address_role: link_id [role; omitted: derived] -> {link_id, ...}
        - rename_area: area_id, name
        - rename_line: line_id, name
        - remove_group_range: group_range_id -> {group_range_id, removed_groups,
          removed_group_addresses, removed_links, used_elsewhere, lost_links?}
        - set_comment: kind [element_id] [field="comment"], text | paragraphs -> {kind, element_id,
          field}; kind, field, text and paragraphs as for project_set_comment.
        - set_description: kind, element_id, description -> {kind, element_id}; kind is area, line,
          group_range, group_address, space or function.
        - set_status: kind, status, element_id (a device: node_id or device_address; the project:
          none) -> {kind, element_id, status}; kind and status as for project_set_status.

        Use node_id from project_list_devices, product_ref_id from catalog_list_products, parameter
        ref_id from project_list_parameters as parameter_ref_id, and object ref_id from
        project_list_com_objects as com_object_ref_id. Use id from project_list_group_addresses as
        group_address_id; use id from project_list_group_ranges as group_range_id and a function
        id from project_spaces as function_id; use area and line ids from project_topology and a space
        id from project_spaces as space_id. For assignment_id, use id
        from project_get_ga_assignments, assignment_id from project_get_com_object_links or a returned
        link_id. Linkable objects are required for linking; is_sending as for project_link_com_object
        (left out: the object's first link sends). flag is communication/read/write/transmit/update/read_on_init.

        A name has at most 255 characters.

        dry_run=true makes the operations on a copy of the project and leaves the project as it
        is: use it before a large change, and to show the user what would change. It tells every
        problem at once, as each operation is also made after one that failed (one that needs what
        the failed one was to create fails too). Returns {dry_run, valid, results, changes}: each
        result has {index, op, valid}, plus issue when invalid, else what the operation would also
        do, when it does: lost_links, removed_groups, removed_group_addresses, removed_links and
        used_elsewhere (of remove_group_range, those above 0), devices_with_loaded_key (as for
        project_remove_device: tell the user), dpt_mismatch, hidden, already_linked,
        replaced_sending_group_address_ids, unsecured_group_address_ids,
        security_tables_too_small, size_mismatches, and rejected_associations with message for an import into a
        Gira gateway. index is zero-based. ``changes`` is what all valid operations
        change together, by devices, group_addresses, project, group_ranges, spaces, functions,
        topology and trades (only those with changes): lists of {key, kind, detail} as
        project_compare_projects describes them, kind being added, removed or changed and a
        "->" in detail standing between the old and the new value. A changed device also has
        parameters and group_objects as {label, kind, before, after}, a parameter also before_text
        and after_text, the values as the window shows them. What project_compare_projects does
        not compare (e.g. plug-in data) is not in changes either. An id the project does not have
        belongs to something the operations would create.

        With dry_run=false, returns {applied, atomic, rolled_back, ok, failed, results}. Each result
        has {index, op, status}, plus result on "ok" or error on "error"; "skipped" has neither.
        atomic=true (default) stops on the first reported error, rolls back the applied project edits,
        and restores undo and redo history. Later operations are skipped.
        atomic=false continues, so applied=true can coexist with failures.
        A result has security_tables_too_small, as for project_remove_device, when the operation
        left a device too little room in its KNX Secure tables.
        ok counts successful handler returns even after rollback; inspect rolled_back and
        each result. An operation whose value is set already is "ok" too."""
        require_project(ctx)

        def _capture() -> dict[str, Any]:
            style = project.group_address_style
            checks = [_validate(op, i, style) for i, op in enumerate(operations)]
            if (notice := project.read_only_notice) is not None:
                checks = [
                    {**check, "valid": False, "issue": notice}
                    if check["valid"]
                    else check
                    for check in checks
                ]
            elif (captured := project.capture_edit_preview()) is not None:
                session = capture_session(project)
                return {"checks": checks, "captured": (*captured, session)}
            else:
                raise ProjectBusyError(
                    "project busy: it is being loaded; retry shortly"
                )
            return {"checks": checks, "captured": None}

        def _preview() -> dict[str, Any]:
            """Make the operations on a copy of the project, beside the window."""
            cancel = Event()
            stop = Timer(_SLOW, cancel.set)
            stop.daemon = True
            stop.start()
            try:
                return _previewed(cancel)
            except ImportCancelled as exc:
                raise ToolError(
                    f"the preview did not finish within {_SLOW:g} s and was stopped"
                ) from exc
            finally:
                stop.cancel()

        def _previewed(cancel: Event) -> dict[str, Any]:
            for _ in range(_COPIES):
                state = ctx.run_project_edit(_capture, timeout=_SLOW)
                results, told = state["checks"], dict[str, Any]()
                if state["captured"] is not None:
                    snapshot: ProjectModelSnapshot
                    give_session: Callable[[ProjectService], None]
                    snapshot, busy, give_session = state["captured"]
                    snapshot = snapshot.settled(cancel)
                    # Copied beside the window, where the user can go on editing.
                    now = ctx.run_locked(lambda: project.project_revision)
                    if now != state["project_revision"]:
                        continue
                    results, diff = snapshot.preview_edits(
                        cancel,
                        functools.partial(
                            _try_operations,
                            ctx,
                            operations,
                            results,
                            give_session=give_session,
                            cancel=cancel,
                        ),
                        busy,
                    )
                    told = changes(diff)
                return {
                    "dry_run": True,
                    "valid": all(result["valid"] for result in results),
                    "results": results,
                    "changes": told,
                    "project_revision": state["project_revision"],
                }
            raise ProjectBusyError("project busy: it is being changed; retry shortly")

        def _apply_operations(results: list[dict[str, Any]]) -> bool:
            failed = False
            style = project.group_address_style
            for i, op in enumerate(operations):
                if failed and atomic:
                    results.append(
                        {"index": i, "op": op.get("op"), "status": "skipped"}
                    )
                    continue
                check = _validate(op, i, style)
                if not check["valid"]:
                    results.append(
                        {
                            "index": i,
                            "op": op.get("op"),
                            "status": "error",
                            "error": check["issue"],
                        }
                    )
                    failed = True
                    continue
                handler = handlers[op["op"]].run
                try:
                    with (
                        project.noticing_outgrown() as outgrown,
                        project.noticing_size_mismatches() as mismatches,
                    ):
                        result = handler(op.get("params", {}) or {})
                    result = {
                        **result,
                        **outgrown_tables(outgrown),
                        **size_mismatches(mismatches),
                    }
                    results.append(
                        {"index": i, "op": op["op"], "status": "ok", "result": result}
                    )
                except Exception as exc:
                    results.append(
                        {
                            "index": i,
                            "op": op["op"],
                            "status": "error",
                            "error": str(exc),
                        }
                    )
                    failed = True

            return failed

        def _create_addresses() -> list[dict[str, Any]]:
            attempted: list[dict[str, Any]] = []
            with project.keep_used_addresses():
                if _apply_operations(attempted):
                    raise NotAsOneEvent
            return attempted

        def _apply() -> dict[str, Any]:
            results: list[dict[str, Any]] = []
            rolled_back = False
            # New addresses have no links, so comparing security tables once loses
            # no per-operation feedback. On refusal run the usual error handling.
            if (
                one_undo_step
                and len(operations) > 1
                and all(op.get("op") == "create_group_address" for op in operations)
                and (created := project.as_one_event(_create_addresses)) is not None
            ):
                results = created
            else:
                with (
                    suppress(_BatchFailed),
                    project.grouped_steps() if one_undo_step else nullcontext(),
                    project.keep_used_addresses(),
                    project.rollback_on_error(enabled=atomic),
                    shared_planning_limit(),
                ):
                    rolled_back = _apply_operations(results) and atomic
                    if rolled_back:
                        raise _BatchFailed

            return {
                "applied": not rolled_back,
                "atomic": atomic,
                "rolled_back": rolled_back,
                "ok": sum(1 for r in results if r["status"] == "ok"),
                "failed": sum(1 for r in results if r["status"] == "error"),
                "results": results,
            }

        if dry_run:
            return _preview()
        return ctx.run_project_edit(_apply, timeout=_SLOW)
