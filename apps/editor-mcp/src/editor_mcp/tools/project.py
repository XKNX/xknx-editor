# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""Project editing tools: lifecycle, reads, mutations, undo/redo, export.

Every tool body runs on the imgui main thread via ``ctx.run_on_ui`` because the project/catalog
services are not thread-safe (see :mod:`editor_mcp.context`). The .knxproj exports only
copy the project there and work on the copy.

ID conventions: ``node_id`` (int, from project_list_devices) identifies a device; a com-object is
addressed by ``(node_id, com_object_ref_id)`` where ``com_object_ref_id`` is the ``ref_id`` from
project_list_com_objects. Group addresses use the integer ``group_address_id``; the ``address``
string (e.g. ``"1/2/3"``) follows the project's group_address_style (see project_info).

List tools return a ``{items, count}`` envelope; single-entity mutations return the affected entity.
"""

from __future__ import annotations

import functools
import re
import threading
import time
from collections.abc import Callable, Collection, Generator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, overload

from fastmcp.exceptions import ToolError
from pydantic import Field

from editor_mcp.context import (
    HostPath,
    McpContext,
    ProjectBusyError,
    change_project,
    make_tool,
    require_project,
    writing,
)
from editor_mcp.full_tables import outgrown_tables
from editor_mcp.loaded_keys import removed_loaded_keys
from editor_mcp.parts import check_part, list_part, part_of
from editor_mcp.type_sizes import listed_mismatches, size_mismatches
from xknxeditor.app import __version__, running_tasks
from xknxeditor.app.cache import helper_build_dir
from xknxeditor.app.controlling_parameters import controlling_parameters
from xknxeditor.app.device import (
    UnloadedDevice,
    com_object_display_name,
    com_object_search_texts,
    object_direction,
    object_size_text,
)
from xknxeditor.app.device import (
    collect_ui_parameters as _collect_ui_parameters,
)
from xknxeditor.app.device_info import device_app_version
from xknxeditor.app.device_plugins import device_plugins, parameters_in_plugin
from xknxeditor.app.dpt_formats import cached_master_names
from xknxeditor.app.export_outcome import (
    ExportOutcome,
    ExportTarget,
    export_target,
    result_outcome,
    stored_for_editor,
    through_ets,
)
from xknxeditor.app.export_snapshot import (
    ExportSnapshot,
    OtherProjectOpen,
    capture_export,
)
from xknxeditor.app.file_names import with_ending
from xknxeditor.app.import_note_texts import notes_data
from xknxeditor.app.instances import others, with_project
from xknxeditor.app.messages import S as APP_S
from xknxeditor.app.parameter_search import (
    choice_text,
    is_changed,
    matching_option,
    parameter_matches,
)
from xknxeditor.app.plugins.backups.store import BackupError
from xknxeditor.app.plugins.catalog.messages import S as CATALOG_S
from xknxeditor.app.plugins.project.bulk_edits import BulkEdits
from xknxeditor.app.plugins.project.code_page import code_page_text
from xknxeditor.app.plugins.project.device_names import (
    NumberedNameTooLongError,
    numbered_names,
)
from xknxeditor.app.plugins.project.element_status import usage_label, usage_options
from xknxeditor.app.plugins.project.local_copy import Choice, LocalCopyConflict, Newer
from xknxeditor.app.plugins.project.messages import S as PROJECT_S
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.plugin_export import binary_data_for_export
from xknxeditor.app.plugins.project.schema_products import devices_of_manufacturers
from xknxeditor.app.plugins.project.service import DeviceProduct
from xknxeditor.app.plugins.project.service_mixins.app_change import (
    DeviceUpdate,
    NotUpdated,
)
from xknxeditor.app.plugins.project.space_text import default_name, space_error_text
from xknxeditor.app.plugins.project.space_usages import SPACE_USAGES
from xknxeditor.app.runtime.projects import OpenFailed, ProjectFiles
from xknxeditor.app.settings import config_dir, export_schema
from xknxeditor.app.time_format import time_pattern, time_text, unit_text
from xknxeditor.app.word_search import (
    Words,
    has_words,
    missing_words,
    search_text,
    search_words,
)
from xknxeditor.proj import NewerProject
from xknxeditor.proj.core.addressing import format_ga, parse_ga
from xknxeditor.proj.core.control_characters import CleanedText
from xknxeditor.proj.core.dpt import normalize_datapoint_type
from xknxeditor.proj.core.ga_export import CSV_SEPARATORS, GaCsvExport
from xknxeditor.proj.core.medium import (
    MEDIUM_NAMES,
    MediumError,
    format_domain_address,
    has_domain_address,
    medium_name,
)
from xknxeditor.proj.core.missing_products import MissingProduct
from xknxeditor.proj.core.paste import AddressPool, Allocation
from xknxeditor.proj.core.service import ProductTexts
from xknxeditor.proj.core.space_rules import SPACE_TYPES, SpaceRuleError
from xknxeditor.proj.core.text_limits import MAX_NAME
from xknxeditor.proj.core.whole_file import whole_file
from xknxeditor.proj.core.xknxproject_formats import INSTALLED_VERSION, adapt
from xknxeditor.vendor.mdt.display_text import display_text_fits

# A device whose parameters only the manufacturer's plugin dialog sets.
PLUGIN_PARAMETERS_ERROR = (
    "device {node_id} sets its parameters in the manufacturer's plugin dialog, which is "
    "not available here; its parameters cannot be changed"
)

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.device import ComObject, Device
    from xknxeditor.app.plugins.backups.service import StepRestore
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.project.project_model import (
        BuiltProjectModel,
        ProjectModelSnapshot,
    )
    from xknxeditor.app.plugins.project.service import BusInterfaceInfo, ProjectService
    from xknxeditor.app.plugins.project.service_mixins.group_links import (
        GroupAddressUse,
    )
    from xknxeditor.catalog import ProductSummary
    from xknxeditor.prod import Application
    from xknxeditor.prod.parser_v2.activation import Goal, GoalsPlan, PlanStep
    from xknxeditor.prod.parser_v2.ui import UiParameter
    from xknxeditor.proj import CompactResult, ExportInputs
    from xknxeditor.proj.core.knxproj_export import ExportResult

PROJECT_URI = "xknx://editor/project"

# Slow, file/parse-heavy operations get a generous main-thread budget (they briefly hold the frame).
_SLOW = 300.0
# How long project_jump_to waits for the backup of the later steps.
_BACKUP_SECONDS = 600.0
# The most spaces or trades one add creates, as the Add dialog's Count allows.
_MAX_ADD_COUNT = 100

# The com-object flags a client may override (also the schema enum for project_set_com_object_flag).
Flag = Literal["communication", "read", "write", "transmit", "update", "read_on_init"]
_FLAGS = ("communication", "read", "write", "transmit", "update", "read_on_init")
# The links in a group address's security report, which project_get_group_address_security
# gives with the MCP names.
_SECURITY_LINKS = ("group_objects", "bus_interfaces")


def _items(rows: list[Any]) -> dict[str, Any]:
    """Uniform list envelope so every list tool returns a self-describing ``{items, count}``."""
    return {"items": rows, "count": len(rows)}


def _flags_dict(co: ComObject) -> dict[str, bool]:
    f = co.flags
    return {name: getattr(f, name) for name in _FLAGS}


def locked_flags(co: ComObject) -> list[str]:
    """The flags of ``co`` that the product locks: changing them is refused. Communication has
    no lock."""
    return [name for name in _FLAGS if getattr(co.flags, f"{name}_locked", False)]


def com_object_dict(co: ComObject) -> dict[str, Any]:
    return {
        "ref_id": co.id,
        "db_id": co.db_id,
        # Only com-objects with a project row (db_id set) can be linked to a group address. Objects
        # that are visible in the application but not instantiated in this project have db_id=None.
        "linkable": co.db_id is not None,
        "name": com_object_display_name(co) or co.name,
        "number": co.number,
        # None where the product data does not say it.
        "dpt": co.dpt.code if co.dpt.token else None,
        "dpt_name": co.dpt.name if co.dpt.token else None,
        # As the group object lists show it: the variable-length size as "Variable".
        "object_size": object_size_text(co.object_size),
        "flags": _flags_dict(co),
        "locked_flags": locked_flags(co),
        "direction": object_direction(co.flags).value,
        "description": co.description,
        "priority": co.priority,
    }


def lost_with_group_addresses(
    project: ProjectService, ga_ids: Collection[int]
) -> dict[str, Any]:
    """``lost_links``: the links that go with the group addresses ``ga_ids``, to be read before
    these are removed; nothing when there are none. In the order they were made, so that
    linking them again one after the other gives each object the same links."""
    links = sorted(
        (link for ga_id in ga_ids for link in project.get_assignments_for_ga(ga_id)),
        key=lambda link: link.id,
    )
    wanted = {link.com_object_id for link in links}
    if not wanted:
        return {}
    # Also the objects the parameters hide: the project keeps their links.
    owners = {
        co.db_id: (device, co)
        for device in project.devices
        for co in (*(device.native_objects or ()), *device.com_objects)
        if co.db_id in wanted
    }
    lost: list[dict[str, Any]] = []
    for link in links:
        device, co = owners.get(link.com_object_id, (None, None))
        group = project.linked_group_address(link.com_object_id, link.group_address_id)
        acknowledges = project.com_object_acknowledges(
            link.com_object_id, link.group_address_id
        )
        lost.append(
            {
                "node_id": device.node_id if device else None,
                "com_object_ref_id": co.id if co else None,
                "group_address_id": link.group_address_id,
                "address": group[0] if group else None,
                "is_sending": link.is_sending,
                **({} if acknowledges is None else {"acknowledges": acknowledges}),
            }
        )
    return {"lost_links": lost}


def com_object_links(project: ProjectService, co: ComObject) -> list[dict[str, Any]]:
    """The group-address links of the com-object ``co``; none when it has no project row."""
    if co.db_id is None:
        return []
    links: list[dict[str, Any]] = []
    for a in project.get_links_for_com_object(co.db_id):
        g = project.get_group_address(a.group_address_id)
        links.append(
            {
                "assignment_id": a.id,
                "group_address_id": a.group_address_id,
                "address": g.address if g else None,
                "name": g.name if g else None,
                "is_sending": a.is_sending,
                "acknowledges": project.com_object_acknowledges(
                    co.db_id, a.group_address_id
                ),
            }
        )
    return links


def _prune(d: dict[str, Any]) -> dict[str, Any]:
    """Drop keys whose value is None, an empty string, or an empty list/tuple, to keep list
    payloads compact. A falsy-but-meaningful value (0, False) is kept. Used for the spaces tree,
    which has many empty optional fields; the device/group-address list dicts keep a fixed shape."""
    return {k: v for k, v in d.items() if v not in (None, "", [], ())}


# The media of lines and segments by the name a client passes.
Medium = Literal["TP", "PL", "RF", "IP", "IoT"]
MEDIA: dict[str, str] = {name: medium for medium, name in MEDIUM_NAMES.items()}
# A name, a number that is a text or a role in a project: no longer than the KNX project schema
# allows.
Name = Annotated[str, Field(max_length=MAX_NAME)]
# How new areas and lines are numbered ("Generate Addresses" of the Add dialog).
NumberAllocation = Literal["fill_up", "append", "start_with"]


def check_datapoint_type(
    ctx: McpContext, dpt: str | None, supported: Collection[str | None] = ()
) -> None:
    """Raise ``ValueError`` for a datapoint type the KNX master data does not have, which the
    window does not offer either; ``supported`` are the tokens a group object takes besides.
    Without master data only the notation is checked."""
    token = normalize_datapoint_type(dpt)
    names = cached_master_names(ctx.api.connection.master)
    if token and names and token not in names and token not in supported:
        raise ValueError(f"no datapoint type {dpt!r} in the KNX master data")


def _segment_entry(segment: Any) -> dict[str, Any]:
    """A sub-segment as project_topology lists it."""
    entry: dict[str, Any] = {
        "id": segment.id,
        "number": segment.number,
        "name": segment.name,
        "medium": medium_name(segment.medium_type),
    }
    if segment.domain_address is not None:
        entry["domain_address"] = format_domain_address(
            segment.medium_type, segment.domain_address
        )
    return entry


def _line_entry(line: Any) -> dict[str, Any]:
    """A line as project_topology lists it: with its medium and its sub-segments."""
    entry: dict[str, Any] = {
        "id": line.id,
        "line_number": line.line_number,
        "name": line.name,
        "description": line.description,
        "medium": medium_name(line.medium_type),
        "main_segment_id": line.main_segment_id,
        "segments": [_segment_entry(s) for s in line.segments],
    }
    if line.domain_address is not None:
        entry["domain_address"] = format_domain_address(
            line.medium_type, line.domain_address
        )
    return entry


def device_text_error(
    name: str | None,
    description: str | None,
    expected_name: str | None,
    expected_description: str | None,
) -> str | None:
    if expected_name is not None and name is None:
        return "expected_name requires name"
    if expected_description is not None and description is None:
        return "expected_description requires description"
    if name is None and description is None:
        return "pass name, description or both"
    return None


def _device_dict(device: Device | UnloadedDevice) -> dict[str, Any]:
    return {
        "node_id": device.node_id,
        "name": device.name,
        "individual_address": device.individual_address or None,
        "description": device.description,
    }


def _additional_address_dict(entry: Any) -> dict[str, Any]:
    return {
        "index": entry.index,
        "address": entry.address,
        "name": entry.name,
        "description": entry.description,
    }


def bus_interface_dict(interface: BusInterfaceInfo) -> dict[str, Any]:
    return {
        "ref_id": interface.ref_id,
        "access": interface.access,
        "index": interface.index,
        "address": interface.address,
        "name": interface.name,
        "group_addresses": [
            {"id": g.id, "address": g.address, "name": g.name}
            for g in interface.group_addresses
        ],
    }


def _group_range_node(nodes: list[Any], wanted: int | str) -> Any:
    """The main or middle group with the id or the printed address ``wanted``, or None."""
    for node in nodes:
        if wanted in (node.id, node.address):
            return node
        if (found := _group_range_node(node.children, wanted)) is not None:
            return found
    return None


def require_bus_interface(
    project: ProjectService, device: Device, interface: str
) -> BusInterfaceInfo:
    """The bus interface of the device with the ref_id or the individual address ``interface``."""
    found = [
        i
        for i in project.bus_interfaces(device.node_id)
        if i.ref_id == interface
        # The device's own address is that of each interface without one of its own.
        or (i.index != 0 and i.address is not None and i.address == interface)
    ]
    if not found:
        raise ToolError(
            f"device {device.node_id} has no bus interface {interface!r}; call "
            "project_get_bus_interfaces for its ref_ids and addresses"
        )
    return found[0]


def coupler_routing_dicts(
    project: ProjectService,
    device: Device,
    interface: BusInterfaceInfo,
    *,
    add: Collection[int] = (),
    remove: Collection[int] = (),
) -> list[dict[str, Any]]:
    """How many group addresses each coupler lets through before and after the change of a bus
    interface, which is not made."""
    routing = project.coupler_routing(
        device.node_id, interface.ref_id, frozenset(add), frozenset(remove)
    )
    return [
        {
            "node_id": c.node_id,
            "address": c.address,
            "name": c.name,
            "before": c.before,
            "after": c.after,
        }
        for c in routing or ()
    ]


def _bus_interface_change(
    project: ProjectService,
    device: Device,
    interface: str,
    action: str,
    *,
    group_address_ids: list[int] | None = None,
    group_addresses: list[str] | None = None,
    group_range_ids: list[int] | None = None,
    group_ranges: list[str] | None = None,
) -> tuple[BusInterfaceInfo, list[int]]:
    """The bus interface and the ids of the group addresses that a change of it names."""
    if action not in ("add", "remove"):
        raise ToolError(f"action must be 'add' or 'remove', not {action!r}")
    found = require_bus_interface(project, device, interface)
    ids = [
        *(require_group_address_id(project, i, None) for i in group_address_ids or ()),
        *(require_group_address_id(project, None, a) for a in group_addresses or ()),
    ]
    groups = [
        *(group_range_ids or ()),
        *(g.strip().removesuffix("/*") for g in group_ranges or ()),
    ]
    tree = project.get_group_range_tree() if groups else []
    for group in groups:
        node = _group_range_node(tree, group)
        if node is None:
            raise ToolError(
                f"no main or middle group {group!r}; call project_list_group_ranges "
                "for the project's groups"
            )
        ids += project.group_range_address_ids(node.id)
    if not ids and not groups:
        raise ToolError(
            "pass group_address_ids, group_addresses, group_range_ids or group_ranges"
        )
    return found, ids


def unsecured_ids(unsecured: Collection[int]) -> dict[str, list[int]]:
    """The part of a result naming the group addresses an edit put in the clear (see
    ``ProjectService.noticing_unsecured``); empty without one."""
    return {"unsecured_group_address_ids": sorted(unsecured)} if unsecured else {}


def change_bus_interface(
    project: ProjectService,
    device: Device,
    interface: str,
    action: str,
    **named: Any,
) -> dict[str, Any]:
    """Add group addresses to a bus interface of the device or remove them; shared by
    project_change_bus_interface_group_addresses and the batch op. ``named``: the group
    addresses, as for :func:`_bus_interface_change`."""
    found, ids = _bus_interface_change(project, device, interface, action, **named)
    ref_id = found.ref_id
    with (
        project.noticing_unsecured() as unsecured,
        project.noticing_outgrown() as outgrown,
    ):
        marked = project.change_bus_interface_group_addresses(
            device.node_id, ref_id, **{action: ids}
        )
    updated = next(
        i for i in project.bus_interfaces(device.node_id) if i.ref_id == ref_id
    )
    return {
        "node_id": device.node_id,
        "changed": marked is not None,
        "needs_download": sorted(marked or ()),
        "bus_interface": bus_interface_dict(updated),
        **unsecured_ids(unsecured),
        **outgrown_tables(outgrown),
    }


def _forced_dict(forced: Any) -> dict[str, Any] | None:
    """The group that forces its Security on what is below it, or None."""
    if forced is None:
        return None
    return {
        "group_range_id": forced.group_range_id,
        "name": forced.name,
        "mode": forced.mode,
    }


def _ga_dict(g: Any) -> dict[str, Any]:
    return {
        "id": g.id,
        "address": g.address,
        "name": g.name,
        "datapoint_type": g.datapoint_type,
        "description": g.description,
        "data_secure": g.data_secure,
        "security": g.security_mode or "Auto",
        "security_forced_by": _forced_dict(g.forced_by),
        "central": g.central,
        "written_by_another_program": g.written_by_another_program,
        "written_by_another_program_from": _written_from_dict(
            g.written_by_another_program_from
        ),
    }


def _written_from_dict(marked: Any) -> dict[str, Any] | None:
    """The group that marks what is below it as written by another program, or None."""
    if marked is None:
        return None
    return {"group_range_id": marked.group_range_id, "name": marked.name}


def _space_device_dict(d: Any) -> dict[str, Any]:
    return _prune(
        {
            "node_id": d.id,
            "name": d.name,
            "individual_address": d.individual_address or None,
            "description": d.description,
            "product_name": d.product_name,
            "manufacturer_name": d.manufacturer_name,
        }
    )


def _device_space(
    spaces: list[Any], node_id: int, trail: tuple[str, ...] = ()
) -> dict[str, Any] | None:
    """The space the device ``node_id`` is placed in, with the names of the spaces above it."""
    for space in spaces:
        here = (*trail, space.name)
        if any(d.id == node_id for d in space.devices):
            return {"space_id": space.id, "name": space.name, "path": " > ".join(here)}
        if (found := _device_space(space.children, node_id, here)) is not None:
            return found
    return None


def _function_dict(f: Any) -> dict[str, Any]:
    return _prune(
        {
            "id": f.id,
            "name": f.name,
            "function_type": f.function_type,
            "usage_text": f.usage_text,
            "group_addresses": [
                {
                    "id": g.id,
                    "group_address_id": g.group_address_id,
                    "text": g.text,
                    "name": g.name,
                    "role": g.role,
                    "effective_role": g.effective_role,
                }
                for g in f.group_addresses
            ],
        }
    )


def _trade_dict(t: Any) -> dict[str, Any]:
    """A trade with its devices and sub-trades (recursive); empty optional fields are left
    out."""
    return {"id": t.id, "name": t.name} | _prune(
        {
            "number": t.number,
            "description": t.description,
            "devices": [_space_device_dict(d.device) for d in t.devices],
            "children": [_trade_dict(c) for c in t.children],
        }
    )


def _space_dict(s: Any) -> dict[str, Any]:
    """Recursively serialize a building/location tree node (space -> children/devices/functions).
    Empty optional fields (number, usage, usage_text, description, current_line_id) and empty
    device/function/children lists are omitted to keep the tree compact."""
    return _prune(
        {
            "id": s.id,
            "name": s.name,
            "space_type": s.space_type,
            "number": s.number,
            "usage": s.usage,
            "usage_text": usage_label(s.usage, s.usage_text)
            if s.usage
            else s.usage_text,
            "description": s.description,
            # The space's own Current Line (see project_get_current_line).
            "current_line_id": s.default_line_id,
            "devices": [_space_device_dict(d) for d in s.devices],
            "functions": [_function_dict(f) for f in s.functions],
            "children": [_space_dict(c) for c in s.children],
        }
    )


def _widget_dict(widget: Any, include_choices: bool = True) -> dict[str, Any]:
    """Serialize a UiParameter widget into the value constraints an LLM needs to set it correctly.

    ``include_choices=False`` (the bulk list/tree tools) drops an enum's full choice list to save
    tokens, keeping only ``choice_count``; the per-parameter project_get_parameter returns the
    complete ``choices``."""
    if widget is None:
        return {"type": "none"}
    name = type(widget).__name__
    if name == "EnumWidget":
        if not include_choices:
            return {"type": "enum", "choice_count": len(widget.choices)}
        # A choice shown as an icon carries its name; one without a text (a colour) is named
        # by it.
        return {
            "type": "enum",
            "choices": [
                {"value": c.value, "label": _choice_label(c)}
                | ({"icon": c.icon} if getattr(c, "icon", None) else {})
                for c in widget.choices
            ],
        }
    if name in ("NumberWidget", "NumberSliderWidget", "ProgressBarWidget"):
        return {"type": "number", "min": widget.min, "max": widget.max}
    if name in ("FloatWidget", "FloatSliderWidget"):
        return {"type": "float", "min": widget.min, "max": widget.max}
    if name == "CheckBoxWidget":
        return {"type": "checkbox", "values": [0, 1]}
    if name == "TextWidget":
        return {"type": "text", "max_length": widget.max_length}
    if name == "TimeWidget":
        data = {
            "type": "time",
            "min": widget.min,
            "max": widget.max,
            "unit": unit_text(widget.unit.value),
        }
        if shape := time_pattern(widget.hint.value if widget.hint else None):
            data["format"] = shape
        return data
    return {"type": name}


def _enum_value_label(widget: Any, value: Any) -> str | None:
    """Label of an enum widget's currently selected ``value``, or None for non-enums/no match."""
    if widget is None or type(widget).__name__ != "EnumWidget":
        return None
    for c in widget.choices:
        if str(c.value) == str(value):
            return _choice_label(c)
    return None


def _value_unit(p: Any) -> dict[str, str]:
    """What tells the unit of a parameter's value, where it has one: ``value_text`` of a time and
    the ``suffix`` the parameter view shows after the field."""
    data: dict[str, str] = {}
    widget = p.widget
    if type(widget).__name__ == "TimeWidget" and p.value:
        hint = widget.hint.value if widget.hint else None
        data["value_text"] = time_text(str(p.value), widget.unit.value, hint)
    if suffix := getattr(p, "suffix", None):
        data["suffix"] = suffix
    return data


def _choice_label(choice: Any) -> str:
    """An enum choice's text; one shown only as its icon (a colour) is named by the icon."""
    return choice.label or getattr(choice, "icon", None) or ""


def parameter_dict(p: Any, include_choices: bool = True) -> dict[str, Any]:
    data = {
        "ref_id": p.ref_id,
        "label": p.label,
        "value": p.value,
        "default_value": p.default_value,
        "access": getattr(p.access, "name", str(p.access)),
        "widget": _widget_dict(p.widget, include_choices),
    }
    # With the choice list omitted, keep the current value readable by naming its label.
    if (
        not include_choices
        and (label := _enum_value_label(p.widget, p.value)) is not None
    ):
        data["value_label"] = label
    return data | _value_unit(p)


def _resolve_enum_value(widget: Any, value_label: str, param_label: str) -> str:
    """The raw value of the enum choice whose label is ``value_label`` (exact, case-insensitive);
    raises ValueError when the parameter is not an enum or the label matches no/several choices."""
    if widget is None or type(widget).__name__ != "EnumWidget":
        raise ValueError(
            f"parameter {param_label!r} is not an enum; pass a raw value, not value_label"
        )
    want = value_label.strip().casefold()
    hits = [c for c in widget.choices if _choice_label(c).strip().casefold() == want]
    if not hits:
        avail = ", ".join(repr(_choice_label(c)) for c in widget.choices)
        raise ValueError(
            f"no choice labelled {value_label!r} for {param_label!r}; choices: {avail}"
        )
    if len(hits) > 1:
        raise ValueError(
            f"choice label {value_label!r} is ambiguous for {param_label!r}"
        )
    return str(hits[0].value)


def resolve_parameter_ref(
    nodes: list[Any], label: str, value_label: str | None = None
) -> dict[str, Any]:
    """Resolve a parameter by its exact (case-insensitive) label within ``nodes`` to ONE ref_id.

    Labels are not unique, so a label matching zero or several active parameters raises ValueError
    (listing the candidate ref_ids) rather than silently picking one — the caller narrows the scope.
    Matches only currently active parameters (the pruned UI). With ``value_label`` (an enum choice's
    text) the result also carries ``resolved_value``, the raw value for project_set_parameter.
    Returns {ref_id, label, value, access, value_text?, suffix?, resolved_value?}. Shared by
    project_resolve_parameter and
    (later) apply-time resolution in the batch tool."""
    want = label.strip().casefold()
    matches = [
        p
        for p in _collect_ui_parameters(nodes)
        if (p.label or "").strip().casefold() == want
    ]
    if not matches:
        raise ValueError(f"no active parameter labelled {label!r} in this scope")
    if len(matches) > 1:
        cands = ", ".join(sorted(p.ref_id for p in matches))
        raise ValueError(
            f"parameter label {label!r} is ambiguous ({len(matches)} matches: {cands}); "
            "narrow the scope with subtree_id"
        )
    p = matches[0]
    out: dict[str, Any] = {
        "ref_id": p.ref_id,
        "label": p.label,
        "value": p.value,
        "access": getattr(p.access, "name", str(p.access)),
        **_value_unit(p),
    }
    if value_label is not None:
        out["resolved_value"] = _resolve_enum_value(p.widget, value_label, p.label)
    return out


def _tree_fingerprint(node_id: int, roots: list[Any]) -> str:
    """A short, structural fingerprint of a device's UI tree: node_id + the (path, container-raw-id,
    child parameter ref_ids) of every container, in a deterministic order. Captures the mapping that
    a scoped operation depends on; stays stable across ordinary value edits (ref_ids and container
    identity do not change on a value change). Hash prefix is enough — collisions would mean two
    distinct structures with the same path layout AND the same ref_ids per container."""
    import hashlib

    from xknxeditor.prod.parser_v2.ui import (
        UiParameter,
        UiParameterBlock,
        UiTab,
    )

    parts: list[str] = [f"n={node_id}"]

    def walk(node: Any, path: str) -> None:
        if not isinstance(node, (UiTab, UiParameterBlock)):
            return
        refs: list[str] = []
        for i, ch in enumerate(node.children):
            if isinstance(ch, UiParameter):
                refs.append(ch.ref_id)
            walk(ch, f"{path}.{i}")
        raw = node.id or ""
        parts.append(f"{path}:{raw}:{','.join(refs)}")

    for i, root in enumerate(roots):
        walk(root, str(i))
    digest = hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]
    return digest


def resolve_in_scope(
    roots: list[Any],
    subtree_id: str | None,
    label: str,
    value_label: str | None = None,
    *,
    node_id: int | None = None,
    tree_token: str | None = None,
) -> dict[str, Any]:
    """:func:`resolve_parameter_ref` within an optional ``subtree_id`` scope of ``roots``. Raises
    ValueError for a stale scope token, an unknown scope, or an ambiguous/unknown label. Shared by
    project_resolve_parameter and the batch tool's apply-time resolution.

    When ``subtree_id`` is given, ``tree_token`` is checked against the CURRENT tree's fingerprint:
    a path can keep existing after a structural change but point to a different container — a bare
    path cannot detect that silently, so a scoped mutation requires the token obtained from the same
    tree read. The check runs HERE (not at batch entry) so earlier ops in the same batch that reshape
    the tree invalidate later scoped ops of the same batch rather than silently retargeting them."""
    if subtree_id is not None:
        if tree_token is None:
            raise ValueError(
                "a scoped (subtree_id) operation requires tree_token from the same "
                "project_parameter_tree response; re-read it to get a fresh token"
            )
        if node_id is None:
            raise ValueError("internal: tree_token validation needs node_id")
        current = _tree_fingerprint(node_id, roots)
        if current != tree_token:
            raise ValueError(
                f"stale tree_token: the device's tree has changed since it was obtained "
                f"(current {current!r} != {tree_token!r}); re-read project_parameter_tree and "
                "pass the fresh tree_token and subtree_id"
            )
        found = _find_subtree(roots, subtree_id)
        if found is None:
            raise ValueError(
                f"no tab/block at id {subtree_id!r}; call project_parameter_tree(outline=True) "
                "for the current ids"
            )
        return resolve_parameter_ref([found], label, value_label)
    return resolve_parameter_ref(roots, label, value_label)


def hidden_block(node: Any) -> bool:
    """Whether ``node`` is a block the parameter view never shows (Access None): the tree tools
    leave it out with its content, keeping the index paths of its siblings."""
    from xknxeditor.prod.parser_v2.ui import UiParameterBlock

    return isinstance(node, UiParameterBlock) and node.hidden


def _ui_node(
    node: Any, include_choices: bool = True, path: str = "0"
) -> dict[str, Any]:
    """One node of the device UI tree as a dict, preserving group nesting (tabs/blocks -> children).

    Parameters carry the full parameter_dict; groups carry their heading and children; separators are
    dropped. Lets a caller see which parameters belong to a channel / button pair / level.
    ``include_choices`` is threaded to the parameter serialization (the tree omits enum choice lists).
    ``path`` is the node's index path (root index, then child indices joined by '.'); it is emitted as
    each container's ``id`` because it is UNIQUE — the raw module/block id repeats across module
    instances, so it is kept only as ``ref``. ``subtree_id`` takes the ``id`` path."""
    from xknxeditor.prod.parser_v2.ui import (
        UiButton,
        UiComObject,
        UiParameter,
        UiParameterBlock,
        UiTab,
    )

    if isinstance(node, UiParameter):
        return {"kind": "parameter", **parameter_dict(node, include_choices)}
    if isinstance(node, UiButton):
        return {
            "kind": "button",
            "id": node.id,
            "text": node.text,
            "online": node.online,
            "read_only": node.read_only,
        }
    if isinstance(node, (UiTab, UiParameterBlock)):
        heading = getattr(node, "text", None) or getattr(node, "name", None)
        children = [
            d
            for i, ch in enumerate(node.children)
            if not hidden_block(ch)
            and (d := _ui_node(ch, include_choices, f"{path}.{i}")).get("kind")
            != "separator"
        ]
        out: dict[str, Any] = {
            "kind": "tab" if isinstance(node, UiTab) else "block",
            "id": path,
            "name": heading,
            "children": children,
        }
        if node.id:
            out["ref"] = node.id
        return out
    if isinstance(node, UiComObject):
        return {
            "kind": "comobject",
            "ref_id": node.ref_id,
            "number": node.number,
            "name": node.name,
        }
    return {"kind": type(node).__name__.removeprefix("Ui").lower()}


def _search_parameter(
    parameter: Any, words: Words, search_options: bool
) -> dict[str, Any] | None:
    """What a search for ``words`` adds to the entry of ``parameter``: nothing when they are in its
    label or shown value, with ``search_options`` else the ``matched_option`` they are in.
    ``None`` when it is not found."""
    if parameter_matches(parameter, words):
        return {}
    if search_options and (choice := matching_option(parameter, words)) is not None:
        return {
            "matched_option": {
                "value": str(choice.value),
                "label": choice_text(choice),
            }
        }
    return None


def _search_node(
    node: Any, words: Words, path: str = "0", *, search_options: bool = False
) -> dict[str, Any] | None:
    """``node`` as :func:`_ui_node` returns it, pruned to what the parameter view's search filter
    shows for ``words``: a parameter that has each of them in its label or shown value, a button
    that has them in its text, and the tabs/blocks leading to them. The words in the heading of
    a tab or block count for everything in it; one that has them all comes with all its content.
    ``search_options`` also finds parameters by an option, see :func:`_search_parameter`.
    ``None`` when nothing in ``node`` matches."""
    from xknxeditor.prod.parser_v2.ui import (
        UiButton,
        UiParameter,
        UiParameterBlock,
        UiTab,
    )

    if isinstance(node, UiParameter):
        extra = _search_parameter(node, words, search_options)
        return None if extra is None else {**_ui_node(node, False, path), **extra}
    if isinstance(node, UiButton):
        found = has_words(words, node.text.casefold())
        return _ui_node(node, False, path) if found else None
    if not isinstance(node, (UiTab, UiParameterBlock)) or hidden_block(node):
        return None
    heading = getattr(node, "text", None) or getattr(node, "name", None) or ""
    left = missing_words(words, heading.casefold())
    if not left:
        return _ui_node(node, False, path)
    children = [
        d
        for i, ch in enumerate(node.children)
        if (d := _search_node(ch, left, f"{path}.{i}", search_options=search_options))
        is not None
    ]
    if not children:
        return None
    out: dict[str, Any] = {
        "kind": "tab" if isinstance(node, UiTab) else "block",
        "id": path,
        "name": heading or None,
        "children": children,
    }
    if node.id:
        out["ref"] = node.id
    return out


# Above this many parameters, a default project_parameter_tree read returns the outline instead of
# the full tree, so a single call never floods the caller with a touch-panel-sized payload. Below it,
# the whole tree is cheap enough to send at once. Forced outline/subtree_id reads ignore this.
_TREE_AUTO_OUTLINE_PARAMS = 600


def _count_leaves(node: Any) -> tuple[int, int]:
    """``(parameters, com_objects)`` in ``node``'s whole subtree."""
    from xknxeditor.prod.parser_v2.ui import (
        UiComObject,
        UiParameter,
        UiParameterBlock,
        UiTab,
    )

    params = cos = 0
    stack: list[Any] = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, UiParameter):
            params += 1
        elif isinstance(current, UiComObject):
            cos += 1
        elif isinstance(current, (UiTab, UiParameterBlock)) and not hidden_block(
            current
        ):
            stack.extend(current.children)
    return params, cos


def _outline_node(node: Any, path: str = "0") -> dict[str, Any] | None:
    """A container (tab/block) as an outline entry: id (the unique index path, see :func:`_ui_node`),
    heading, subtree leaf counts and nested containers only — no parameter/com-object leaves. ``None``
    for a non-container node."""
    from xknxeditor.prod.parser_v2.ui import UiParameterBlock, UiTab

    if not isinstance(node, (UiTab, UiParameterBlock)) or hidden_block(node):
        return None
    params, cos = _count_leaves(node)
    children = [
        d
        for i, ch in enumerate(node.children)
        if (d := _outline_node(ch, f"{path}.{i}")) is not None
    ]
    out: dict[str, Any] = {
        "kind": "tab" if isinstance(node, UiTab) else "block",
        "id": path,
        "name": getattr(node, "text", None) or getattr(node, "name", None),
        "parameter_count": params,
        "com_object_count": cos,
        "children": children,
    }
    if node.id:
        out["ref"] = node.id
    return out


def _find_subtree(nodes: list[Any], subtree_id: str) -> Any | None:
    """The container at index path ``subtree_id`` (root index, then child indices joined by '.', as
    emitted in each container's ``id``), or None when the path does not resolve to a tab/block."""
    from xknxeditor.prod.parser_v2.ui import UiParameterBlock, UiTab

    try:
        parts = [int(p) for p in subtree_id.split(".")]
    except ValueError:
        return None
    if not parts:
        return None
    node: Any = nodes[parts[0]] if parts[0] < len(nodes) else None
    try:
        for p in parts[1:]:
            if hidden_block(node):
                return None
            node = node.children[p]
    except (IndexError, AttributeError, TypeError):
        return None
    if hidden_block(node):
        return None
    return node if isinstance(node, (UiTab, UiParameterBlock)) else None


def _dotted_dpt(value: str | None) -> str | None:
    """A DPT in the dotted form the rest of the API uses (e.g. ``1.001``), from an ETS token
    (``DPST-1-1``) or a value already dotted; the raw value if it cannot be parsed."""
    if not value:
        return value
    from xknxeditor.app.dpt import dpt_from_token

    try:
        return dpt_from_token(value).code or value
    except Exception:
        return value


def _dpt_filter(value: str | None) -> tuple[int, int | None] | None:
    """The datapoint type a ``dpt`` filter asks for, as (main, subtype); the subtype is None for
    a main type alone, which matches each of its subtypes. (0, None) for "none", the addresses
    without a type; None for no filter."""
    if value is None:
        return None
    text = value.strip()
    if text.casefold() == "none":
        return (0, None)
    from xknxeditor.app.dpt import dpt_from_token

    parsed = dpt_from_token(text)
    if not parsed.major:
        raise ToolError(
            f"unrecognized datapoint type {value!r}; use e.g. 1.001, DPST-1-1, 16, DPT-16 "
            "or none"
        )
    return (parsed.major, parsed.minor if parsed.has_subtype else None)


def _dpt_matches(datapoint_type: str | None, wanted: tuple[int, int | None]) -> bool:
    """Whether a group address's datapoint type (one token or several, space-separated)
    matches a ``_dpt_filter`` result."""
    from xknxeditor.app.dpt import dpt_from_token

    major, minor = wanted
    tokens = (datapoint_type or "").split()
    if not major:
        return not tokens
    for token in tokens:
        parsed = dpt_from_token(token)
        if parsed.major == major and (
            minor is None or (parsed.has_subtype and parsed.minor == minor)
        ):
            return True
    return False


def _link_annotations(
    co_dpt_token: str | None,
    co_dpt_code: str | None,
    ga_dpt_token: str | None,
    is_sending: bool = False,
    existing: Collection[Any] = (),
    group_address_id: int | None = None,
) -> dict[str, Any]:
    """Feedback a link should surface but the service only logs: a DPT mismatch (the GA keeps its
    own DPT, so a differing com-object DPT is a real wiring issue) and, for a sending link, the
    group addresses the object sent to before (a group object sends on one of its group
    addresses: the new link takes over). DPTs are compared as tokens (reliable) but reported
    dotted, as everywhere else."""
    out: dict[str, Any] = {}
    if co_dpt_token and ga_dpt_token and co_dpt_token != ga_dpt_token:
        out["dpt_mismatch"] = {
            "com_object": co_dpt_code or _dotted_dpt(co_dpt_token),
            "group_address": _dotted_dpt(ga_dpt_token),
        }
    if is_sending:
        others = sorted(
            {
                a.group_address_id
                for a in existing
                if a.is_sending and a.group_address_id != group_address_id
            }
        )
        if others:
            out["replaced_sending_group_address_ids"] = others
    return out


def perform_link(
    project: Any,
    node_id: int,
    com_object_ref_id: str,
    co: Any,
    group_address_id: int,
    is_sending: bool | None,
    *,
    hidden: bool = False,
) -> dict[str, Any] | None:
    """Create a com-object -> group-address link and build a feedback result: idempotent dedup
    (``already_linked``, no duplicate row), ``dpt_mismatch`` and ``replaced_sending_group_address_ids``
    (see :func:`_link_annotations`), ``unsecured_group_address_ids`` (the group addresses the link
    put in the clear), and ``hidden: true`` when the device's parameters hide the
    com-object (see :func:`com_object_hidden`). ``co`` is the resolved com-object (``db_id`` set).
    ``is_sending`` True makes the link the object's sending one; the object's first link always
    is. Raises ValueError with the reason when KNX Secure does not allow the link; returns None
    when there is no such group address, so the caller raises its own error. Shared by project_link_com_object and the batch
    link op so both give the same feedback."""
    existing = list(project.get_links_for_com_object(co.db_id))
    # Idempotent: re-linking the same pair returns the existing link, never a duplicate.
    dup = next((a for a in existing if a.group_address_id == group_address_id), None)
    # A linked group object always sends on one of its group addresses: its first link sends.
    is_sending = bool(is_sending) or not any(link.is_sending for link in existing)
    co_dpt = getattr(co, "dpt", None)
    ga_dpt_before = project.group_address_dpt(group_address_id)
    # An existing link keeps its sending marker; only a new link takes over sending.
    annotations = _link_annotations(
        getattr(co_dpt, "token", None),
        getattr(co_dpt, "code", None),
        ga_dpt_before,
        is_sending and dup is None,
        existing,
        group_address_id,
    )
    base: dict[str, Any] = {
        "node_id": node_id,
        "com_object_ref_id": com_object_ref_id,
        "com_object_db_id": co.db_id,
        "group_address_id": group_address_id,
    }
    if hidden:
        base["hidden"] = True
    if dup is not None:
        return {
            **base,
            "link_id": dup.id,
            "is_sending": dup.is_sending,
            "already_linked": True,
            **annotations,
        }
    reasons: list[str] = []
    with project.noticing_unsecured() as unsecured:
        link_id = project.link_com_object_to_ga(
            co.db_id, group_address_id, is_sending, on_refused=reasons.append
        )
    if link_id is None:
        if reasons:
            raise ValueError(reasons[0])
        return None
    annotations.update(unsecured_ids(unsecured))
    return {
        **base,
        "link_id": link_id,
        "is_sending": is_sending,
        "already_linked": False,
        **annotations,
    }


def perform_set_sending(
    project: ProjectService,
    device: Device,
    com_object_ref_id: str,
    group_address_id: int,
) -> dict[str, Any]:
    """Make a linked group address the one the com-object sends on, with the feedback of
    :func:`perform_link`. Raises ValueError when the two are not linked or the service refuses.
    Shared by project_set_com_object_sending and the batch op."""
    link_id = link_id_between(project, device, com_object_ref_id, group_address_id)
    co = device.find_com_object(com_object_ref_id)
    assert co is not None and co.db_id is not None
    ga = project.get_group_address(group_address_id)
    annotations = _link_annotations(
        co.dpt.token,
        co.dpt.code,
        ga.datapoint_type if ga else None,
        True,
        list(project.get_links_for_com_object(co.db_id)),
        group_address_id,
    )
    if not project.set_com_object_sending(co.db_id, group_address_id):
        raise ValueError(
            f"could not make com-object {com_object_ref_id!r} send on group address "
            f"{group_address_id}"
        )
    hidden = com_object_hidden(device, com_object_ref_id)
    return {
        "node_id": device.node_id,
        "com_object_ref_id": com_object_ref_id,
        "group_address_id": group_address_id,
        "link_id": link_id,
        "is_sending": True,
        **({"hidden": True} if hidden else {}),
        **annotations,
    }


def no_com_object(device: Device, com_object_ref_id: str) -> str:
    """The error for a com-object ``device`` does not have, or only with other parameters."""
    ui = device.dynamic_ui
    # Without its module instance, as the application declares it.
    declared = re.sub(r"_M-\d+_MI-\d+(-\d+)*", "", com_object_ref_id)
    if ui is not None and any(
        co["ref_id"] == declared for co in ui.declared_com_objects()
    ):
        return (
            f"com-object {com_object_ref_id!r} of device {device.node_id} is hidden by the "
            "device's parameters, e.g. by the function of its channel (or its module instance "
            "does not exist); project_list_com_objects lists the ones it has now"
        )
    return (
        f"no com-object {com_object_ref_id!r} on device {device.node_id}; "
        "call project_list_com_objects for valid ref_ids"
    )


def com_object_hidden(device: Device, com_object_ref_id: str) -> bool:
    """Whether the device's parameters currently hide its com-object ``com_object_ref_id``: the
    project keeps a link to it, but the device's application does not use the object until a
    parameter shows it again."""
    return all(co.id != com_object_ref_id for co in device.get_visible_com_objects())


def link_id_between(
    project: ProjectService,
    device: Device,
    com_object_ref_id: str,
    group_address_id: int,
) -> int:
    """The id of the link between ``device``'s com-object ``com_object_ref_id`` and the group
    address ``group_address_id``; raises ValueError when there is none."""
    co = device.find_com_object(com_object_ref_id)
    if co is None:
        raise ValueError(no_com_object(device, com_object_ref_id))
    links = project.get_links_for_com_object(co.db_id) if co.db_id is not None else []
    for link in links:
        if link.group_address_id == group_address_id:
            return link.id
    raise ValueError(
        f"com-object {com_object_ref_id!r} of device {device.node_id} is not linked to group "
        f"address {group_address_id}"
    )


def locked_flag_error(co: ComObject, flag: str, value: bool) -> str | None:
    """Error message when ``flag`` of ``co`` is locked by the product and ``value`` would change it."""
    if getattr(co.flags, flag) != value and flag in locked_flags(co):
        return f"flag {flag!r} of com-object {co.id!r} is locked by the product"
    return None


def check_com_objects(device: Device, ref_ids: list[str]) -> None:
    """Raise a ToolError unless ``ref_ids`` are group objects of the device that can be edited."""
    if not ref_ids:
        raise ToolError("pass com_object_ref_ids")
    found = {ref: device.find_com_object(ref) for ref in ref_ids}
    if unknown := [ref for ref, co in found.items() if co is None]:
        raise ToolError(f"no com-objects {unknown} on device {device.node_id}")
    if missing := [ref for ref, co in found.items() if co and co.db_id is None]:
        raise ToolError(
            f"com-objects {missing} are not instantiated in the project "
            "(not linkable/editable)"
        )


def perform_unlink(project: ProjectService, link_id: int) -> None:
    """Remove a link; raises ValueError when there is none with this id. Shared by
    project_unlink_com_object and the batch op."""
    if not project.has_link(link_id):
        raise ValueError(
            f"no link with id {link_id}; see project_get_com_object_links or "
            "project_get_ga_assignments"
        )
    project.unlink_com_object_from_ga(link_id)


def require_editable_param(device: Any, ref_id: str) -> Any:
    """The visible, user-editable UI parameter with ``ref_id`` on ``device``, else raises ToolError.

    MCP writes must target what the GUI shows as editable:
    - absent from the rendered UI (deactivated, Access.NONE, module instance not materialised) → reject;
    - present but Access.READ (plugin-wrapped or ParameterRef override) → reject.
    This is deliberately stricter than the core evaluator's active-set check (an Access.NONE
    parameter is still internally "active" because the mark fires before the Access gate), and it is
    checked AFTER semantic resolution so a batch op whose scope an earlier op changed sees the
    current access. Internal paths (write_parameter, calculations, raw restore) stay unaffected —
    they go through DynamicUI directly and do not use this helper."""
    for p in _collect_ui_parameters(device.get_ui()):
        if p.ref_id == ref_id:
            access_name = getattr(p.access, "name", str(p.access))
            if access_name != "READ_WRITE":
                raise ToolError(
                    f"parameter {ref_id!r} on device {device.node_id} is {access_name} "
                    "(not user-editable); its value is set internally"
                )
            return p
    # The parameter may be shown under another of its refs now (e.g. a time base switched).
    shown = _shown_refs(device, _parameter_of(ref_id))
    hint = (
        f"its parameter is shown as {', '.join(shown)} now (or pass parameter_id "
        f"{_parameter_of(ref_id)!r})"
        if shown
        else _activation_hint(device, ref_id)
    )
    raise ToolError(
        f"parameter {ref_id!r} is not visible on device {device.node_id} "
        "(not instantiated or deactivated by the current configuration); "
        + (f"{hint}; " if hint else "")
        + "call project_list_parameters for the currently editable parameters"
    )


def _parameter_of(ref_id: str) -> str:
    """The parameter a ParameterRef id refers to: the id without its trailing ``_R-…``."""
    return ref_id.rsplit("_R-", 1)[0]


def _shown_refs(device: Any, parameter_id: str) -> list[str]:
    return [
        p.ref_id
        for p in _collect_ui_parameters(device.get_ui())
        if _parameter_of(p.ref_id) == parameter_id
    ]


def resolve_parameter_id(device: Any, parameter_id: str) -> str:
    """The ref the device shows its parameter ``parameter_id`` with now (a ``parameter_ref_id``
    without its ``_R-…``), else raises ToolError: a switch of e.g. a time base can show the same
    parameter under another ParameterRef."""
    shown = _shown_refs(device, parameter_id)
    if len(shown) == 1:
        return shown[0]
    if shown:
        raise ToolError(
            f"parameter {parameter_id!r} is shown as {', '.join(shown)} on device "
            f"{device.node_id}; pass one of them as parameter_ref_id"
        )
    raise ToolError(
        f"parameter {parameter_id!r} is not visible on device {device.node_id} "
        "(not instantiated or deactivated by the current configuration); "
        "call project_list_parameters for the currently editable parameters"
    )


# How many seconds a plan may be searched for: the window waits meanwhile.
_PLANNING_LIMIT = 5.0

# When the time for the plans of all edits in one call is up (see shared_planning_limit).
_planning_ends: ContextVar[float | None] = ContextVar("_planning_ends", default=None)


@contextmanager
def shared_planning_limit() -> Generator[None]:
    """The edits made inside the block have the time for one plan together to look for what shows
    a hidden parameter."""
    token = _planning_ends.set(time.monotonic() + _PLANNING_LIMIT)
    try:
        yield
    finally:
        _planning_ends.reset(token)


def activation_plan(
    device: Any, goals: Sequence[Goal], *, limit: float | None = None
) -> GoalsPlan:
    """The edits that reach ``goals`` on ``device`` together, see plan_goals; raises ToolError
    with the reason when no plan does. ``limit``: how many seconds it may take, if not as long
    as any plan."""
    from xknxeditor.prod.parser_v2.activation import ActivationError, plan_goals

    ui = device.dynamic_ui
    if ui is None:
        raise ToolError(f"device {device.node_id} has no application parameters")
    try:
        return plan_goals(ui, goals, limit=_PLANNING_LIMIT if limit is None else limit)
    except ActivationError as exc:
        raise ToolError(str(exc)) from exc


def _step_text(step: PlanStep) -> str:
    where = " > ".join(step.sections)
    text = f"{step.label!r} = {step.value_label or step.value!r}"
    return f"{text} ({where})" if where else text


def _activation_hint(device: Any, ref_id: str) -> str:
    """What shows a hidden ``ref_id``, for the message that rejects setting it."""
    from xknxeditor.prod.parser_v2.activation import Goal, OutOfTime

    elsewhere = "project_plan_parameter tells how to show it"
    ends = _planning_ends.get()
    left = None if ends is None else ends - time.monotonic()
    if left is not None and left <= 0:
        return elsewhere  # Even to begin a search takes a while on a large device.
    try:
        plan = activation_plan(device, [Goal((ref_id,))], limit=left)
    except ToolError as exc:
        if ends is not None and isinstance(exc.__cause__, OutOfTime):
            return elsewhere
        return str(exc)
    if not plan.steps:
        return ""
    return (
        "to show it, set first: "
        + "; ".join(_step_text(step) for step in plan.steps)
        + " (project_plan_parameter returns these as project_batch operations)"
    )


def hidden_parameter_rows(
    device: Any,
    compact: bool,
    *,
    modified_only: bool = False,
    words: Words = (),
    search_options: bool = False,
) -> list[dict[str, Any]]:
    """The parameters the device's configuration hides now, once each, with ``visible: false``
    and the ``section`` (tabs and blocks, outermost first) of the first place they appear in.
    Their value is the saved one, also in a module that is switched off, else their default.
    Parameters no user ever sees (Access None, or in a block that is never shown) are left out;
    ``modified_only`` keeps those whose value differs from their default, ``words`` those that
    have each of them in their label or shown value, or with ``search_options`` in an option."""
    from xknxeditor.namespaces.intermediate.access_t import Access

    ui = device.dynamic_ui
    if ui is None:
        return []
    shown = {p.ref_id for p in _collect_ui_parameters(device.get_ui())}
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for placement in ui.explore_parameters():
        parameter = placement.parameter
        ref_id = parameter.ref_id
        if (
            ref_id in shown
            or ref_id in seen
            or placement.hidden_section
            or parameter.access is Access.NONE
        ):
            continue
        seen.add(ref_id)
        value = ui.kept_value(ref_id)
        parameter = replace(
            parameter, value=parameter.default_value if value is None else value
        )
        if modified_only and not is_changed(parameter):
            continue
        extra = _search_parameter(parameter, words, search_options)
        if extra is None:
            continue
        row = (
            _compact_parameter_dict(parameter)
            if compact
            else parameter_dict(parameter, include_choices=False)
        )
        row["visible"] = False
        row["section"] = " > ".join(placement.sections)
        row.update(extra)
        rows.append(row)
    return rows


@dataclass(frozen=True, slots=True)
class VisibleState:
    """The parameters and com-objects a device shows, by ref id."""

    parameters: frozenset[str]
    com_objects: frozenset[str]


def visible_state(device: Any) -> VisibleState:
    """What ``device`` shows now, to tell what an edit shows or hides (see param_change_result)."""
    return VisibleState(
        frozenset(p.ref_id for p in _collect_ui_parameters(device.get_ui())),
        frozenset(co.id for co in device.get_visible_com_objects()),
    )


def apply_parameter(
    project: ProjectService,
    device: Device,
    parameter_ref_id: str,
    value: str,
    *,
    confirm: bool = False,
) -> dict[str, Any]:
    """:func:`edit_parameter` with :func:`param_change_result`. Shared by project_set_parameter
    and the batch set_parameter op."""
    before = visible_state(device)
    edit = edit_parameter(project, device, parameter_ref_id, value, confirm=confirm)
    return edit_result(project, device.node_id, edit, before)


@dataclass(frozen=True, slots=True)
class ParameterEdit:
    """An edit that was made: the value asked for, what it changed and the links it dropped."""

    device: Device
    ref_id: str
    requested: str
    changes: dict[str, tuple[str | None, str | None]]
    lost_links: list[dict[str, Any]]


def edit_parameter(
    project: ProjectService,
    device: Device,
    parameter_ref_id: str,
    value: str,
    *,
    confirm: bool = False,
) -> ParameterEdit:
    """Set a user-editable parameter as one undo step.

    edit_params (not set_param) applies and reconciles as one undo step and raises on reject
    WITHOUT the GUI's stash-and-retry, so a rejected MCP set never silently takes effect on a later
    edit."""
    # Reject NON-editable targets (absent / Access.NONE / Access.READ); matches what the GUI lets a
    # user change. The core engine's active-set guard alone would still accept hidden-but-
    # internally-active and read-only parameters.
    require_editable_param(device, parameter_ref_id)
    from xknxeditor.app.native_pages import confirmed_native_changes

    with confirmed_native_changes(confirm):
        changes = project.edit_params(device, [(parameter_ref_id, value)], mode="edit")
    # The links the change dropped are on the edited device, also when it was built again.
    lost_links = list(getattr(device, "last_lost_links", []) or [])
    return ParameterEdit(device, parameter_ref_id, value, changes, lost_links)


def changes_now(
    device: Any, changes: Mapping[str, tuple[str | None, str | None]]
) -> dict[str, tuple[str | None, str | None]]:
    """``changes`` with the values ``device`` has now, after more edits."""
    ui = device.dynamic_ui
    return {
        ref: (old, new if (now := ui.kept_value(ref)) is None else now)
        for ref, (old, new) in changes.items()
    }


def edit_result(
    project: ProjectService, node_id: int, edit: ParameterEdit, before: VisibleState
) -> dict[str, Any]:
    """The :func:`param_change_result` of ``edit`` on the device as it is now."""
    # A change of the com-object set rebuilds the device; its new com-objects are on the new one.
    return param_change_result(
        project.find_device_by_node_id(node_id) or edit.device,
        edit.ref_id,
        edit.requested,
        edit.changes,
        before=before,
        lost_links=edit.lost_links,
    )


def display_text_dicts(device: Any, roots: list[Any]) -> dict[str, dict[str, Any]]:
    """How wide each function name text of an MDT Glass Push Button II Smart or Push Button
    Smart 55 probably is on its display, by ref id (``roots``: the device's whole visible
    parameter UI); empty for other devices."""
    app = getattr(device, "app", None)
    app_id = getattr(app, "id", None)
    if app_id is None:
        return {}
    fits = display_text_fits(
        app_id,
        getattr(device, "order_number", ""),
        ((p.ref_id, p.value) for p in _collect_ui_parameters(roots)),
    )
    return {
        ref: {
            "display": result.font.key,
            "field": result.field,
            "field_width": result.fit.field,
            "width": result.fit.width,
            "status": result.fit.status,
            "fits": result.fit.fits,
            "over": result.fit.over,
            "margin": result.fit.margin,
            "unit": result.font.unit,
            "unknown": result.fit.unknown,
            "chars": result.fit.chars,
            "max_chars": result.fit.max_chars,
        }
        for ref, result in fits.items()
    }


def _compact_parameter_dict(p: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"ref_id": p.ref_id, "label": p.label, "value": p.value}
    if (label := _enum_value_label(p.widget, p.value)) is not None:
        data["value_label"] = label
    return data | _value_unit(p)


def param_change_result(
    device: Any,
    parameter_ref_id: str,
    requested: str,
    changes: dict[str, tuple[str | None, str | None]],
    *,
    before: VisibleState | None = None,
    lost_links: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A trustworthy set-parameter result: the EFFECTIVE value read back after the edit, whether the
    parameter is still active, and the calculated side-effect changes — so a caller never has to
    assume the requested value stuck (it may be normalized, or the parameter may have been
    deactivated by a structural change). ``changes`` is the edit's calculation change set.

    With ``before`` (the device's :func:`visible_state` before the edit) the result also names
    the parameters and com-objects the edit showed or hid. ``lost_links`` are the links the edit
    dropped (default: the device's ``last_lost_links``). ``tree_token`` is the device tree's
    fingerprint after the edit, to compare with the one a caller holds."""
    effective: str | None = None
    active = False
    value_text: str | None = None
    shown_parameters: list[dict[str, Any]] = []
    visible_parameters: set[str] = set()
    roots: list[Any] = list(device.get_ui())
    for p in _collect_ui_parameters(roots):
        visible_parameters.add(p.ref_id)
        if p.ref_id == parameter_ref_id:
            effective, active = p.value, True
            value_text = _value_unit(p).get("value_text")
        if before is not None and p.ref_id not in before.parameters:
            shown_parameters.append(_compact_parameter_dict(p))
    if not active and parameter_ref_id in changes:
        # The edit deactivated the parameter itself (a structural change); report its stored value.
        effective = changes[parameter_ref_id][1]
    result: dict[str, Any] = {
        "ref_id": parameter_ref_id,
        "requested": requested,
        "value": effective,
        "active": active,
        "tree_token": _tree_fingerprint(device.node_id, roots),
    }
    if value_text is not None:
        result["value_text"] = value_text
    side_effects = [
        {"ref_id": ref, "old": old, "new": new}
        for ref, (old, new) in sorted(changes.items())
        if ref != parameter_ref_id and old != new
    ]
    if side_effects:
        result["changed"] = side_effects
    # Links the edit's com-object reconcile dropped (a function/mode change deactivating linked
    # objects), captured by the service before deletion.
    lost = (
        lost_links
        if lost_links is not None
        else list(getattr(device, "last_lost_links", []) or [])
    )
    if lost:
        result["lost_links"] = lost
    if before is not None:
        hidden_parameters = sorted(before.parameters - visible_parameters)
        objects = device.get_visible_com_objects()
        shown_objects = [
            {
                "ref_id": co.id,
                "number": co.number,
                "name": com_object_display_name(co) or co.name,
                "linkable": co.db_id is not None,
            }
            for co in objects
            if co.id not in before.com_objects
        ]
        hidden_objects = sorted(before.com_objects - {co.id for co in objects})
        for key, items in (
            ("shown_parameters", shown_parameters),
            ("hidden_parameters", hidden_parameters),
            ("shown_com_objects", shown_objects),
            ("hidden_com_objects", hidden_objects),
        ):
            if items:
                result[key] = items
    return result


def _manufacturer_tool(
    project: ProjectService, device: Device
) -> dict[str, str | None] | None:
    tool = project.manufacturer_tool(device)
    if tool.tab is None and not device_plugins(device).any:
        return None
    return {
        "coverage": tool.coverage.value,
        "tab": tool.tab.value if tool.tab is not None else None,
    }


def without_product_data(
    project: ProjectService,
    node_id: int | None = None,
    device_address: str | None = None,
) -> UnloadedDevice | None:
    """The device with this node_id or individual address when its product data is missing."""
    return next(
        (
            d
            for d in project.unloaded_devices
            if d.node_id == node_id
            or (device_address and d.individual_address == device_address)
        ),
        None,
    )


def product_data_error(device: UnloadedDevice) -> str:
    """The error for an edit that needs the product data ``device`` lacks, as the window says it."""
    return f"device {device.node_id}: {PROJECT_S.DEVICE_PRODUCT_DATA_MISSING}"


@overload
def require_device(
    project: ProjectService,
    node_id: int | None = None,
    device_address: str | None = None,
    *,
    include_unloaded: Literal[False] = False,
) -> Device: ...


@overload
def require_device(
    project: ProjectService,
    node_id: int | None = None,
    device_address: str | None = None,
    *,
    include_unloaded: Literal[True],
) -> Device | UnloadedDevice: ...


def require_device(
    project: ProjectService,
    node_id: int | None = None,
    device_address: str | None = None,
    *,
    include_unloaded: bool = False,
) -> Device | UnloadedDevice:
    """Resolve a device by its internal node_id OR its individual address (e.g. "1.0.30"). Exactly
    one must be given; the int form stays the primary id, the string form saves the extra
    project_list_devices lookup when the agent already knows the address. A device whose product
    data is missing is refused with that reason; ``include_unloaded`` resolves it too, for reading
    its metadata and for what the window can do with it."""
    if (node_id is None) == (device_address is None):
        raise ToolError(
            "pass exactly one of node_id (int) or device_address (str, e.g. '1.0.30')"
        )
    if device_address is not None:
        devices: list[Device | UnloadedDevice] = list(project.devices)
        if include_unloaded:
            devices.extend(project.unloaded_devices)
        matches = [d for d in devices if d.individual_address == device_address]
        if not matches:
            if missing := without_product_data(project, device_address=device_address):
                raise ToolError(product_data_error(missing))
            raise ToolError(
                f"no device with individual_address {device_address!r}; "
                "call project_list_devices for the configured addresses"
            )
        if len(matches) > 1:
            nids = sorted(d.node_id for d in matches)
            raise ToolError(
                f"individual_address {device_address!r} is ambiguous "
                f"(node_ids: {nids}); pass node_id explicitly"
            )
        return matches[0]
    assert node_id is not None  # proven by the exactly-one check above
    device = project.find_device_by_node_id(node_id)
    if device is None and (missing := without_product_data(project, node_id)):
        if include_unloaded:
            return missing
        raise ToolError(product_data_error(missing))
    if device is None:
        raise ToolError(
            f"no device with node_id {node_id}; call project_list_devices for valid ids"
        )
    return device


def require_group_address_id(
    project: ProjectService,
    group_address_id: int | None = None,
    group_address: str | None = None,
) -> int:
    """Resolve a group address id by its internal id OR its printed address (e.g. "10/1/2" in
    the project's style). Exactly one must be given, and the group address must exist. Keeps
    callers off the extra project_list_group_addresses round-trip in the common case."""
    if (group_address_id is None) == (group_address is None):
        raise ToolError(
            "pass exactly one of group_address_id (int) or group_address (str, e.g. '10/1/2')"
        )
    if group_address is not None:
        ids = sorted(project.group_address_ids(group_address))
        if not ids:
            raise ToolError(
                f"no group address {group_address!r}; call project_list_group_addresses "
                "or create it with project_create_group_address first"
            )
        if len(ids) > 1:
            raise ToolError(
                f"group_address {group_address!r} is ambiguous "
                f"(ids: {ids}); pass group_address_id explicitly"
            )
        return ids[0]
    assert group_address_id is not None  # proven by the exactly-one check above
    if project.get_group_address(group_address_id) is None:
        raise ToolError(
            f"no group address with id {group_address_id}; call "
            "project_list_group_addresses for valid ids"
        )
    return group_address_id


def require_group_address_ids(
    project: ProjectService,
    group_address_ids: list[int] | None = None,
    group_addresses: list[str] | None = None,
) -> list[int]:
    """The ids of the group addresses given in both forms, each once."""
    ids = [
        *(require_group_address_id(project, i, None) for i in group_address_ids or ()),
        *(require_group_address_id(project, None, a) for a in group_addresses or ()),
    ]
    if not ids:
        raise ToolError("pass group_address_ids or group_addresses")
    return list(dict.fromkeys(ids))


def _ets_result(outcome: ExportOutcome) -> dict[str, Any]:
    return {
        "ets": outcome.target.ets_name,
        "opens": outcome.opens.value,
        "reasons": [reason.value for reason in outcome.reasons],
        "text": outcome.text,
    }


@dataclass(frozen=True)
class GroupAddressLink:
    com_object_ref_id: str
    node_id: int | None = None
    device_address: str | None = None
    group_address_id: int | None = None
    group_address: str | None = None


def require_space(project: ProjectService, space_id: int) -> None:
    if project.find_space(space_id) is None:
        raise ToolError(f"no space with id {space_id}")


def check_new_space(space_type: str, usage: str, count: int) -> None:
    """Raise a ToolError for a building part no project can get, wherever it goes."""
    if space_type not in SPACE_TYPES:
        raise ToolError(
            f"unknown space_type {space_type!r}; it is one of {', '.join(SPACE_TYPES)}"
        )
    if usage and (space_type != "Room" or usage not in SPACE_USAGES):
        raise ToolError(
            "usage is for a Room only and must be an id from project_list_space_usages"
        )
    if not 1 <= count <= _MAX_ADD_COUNT:
        raise ToolError(f"count must be 1 to {_MAX_ADD_COUNT}")


def create_space(
    project: ProjectService,
    space_type: str,
    name: str,
    parent_id: int | None,
    usage: str,
    count: int,
) -> dict[str, Any]:
    """project_create_space, also as an operation of project_batch."""
    check_new_space(space_type, usage, count)
    title = (
        name.strip()
        or (usage_label(usage) if usage else "")
        or default_name(space_type)
    )
    if parent_id is not None:
        require_space(project, parent_id)
    target = project.paste_target_name(PasteTarget("space", parent_id))
    label = (
        PROJECT_S.HISTORY_EV_ADDED_BUILDING_PARTS(count).format(
            count=count, target=target
        )
        if count > 1
        else None
    )
    ids: list[int] = []
    try:
        with project.one_undo_step(label):
            for _ in range(count):
                sid = project.create_space(parent_id, space_type, title, usage)
                if sid is None:
                    raise ToolError("could not create space (no project open)")
                ids.append(sid)
    except SpaceRuleError as error:
        raise ToolError(space_error_text(error)) from error
    return {
        "space_id": ids[0],
        "space_ids": ids,
        "parent_id": parent_id,
        "space_type": space_type,
        "name": title,
    }


def check_new_devices(count: int, name: str) -> None:
    """Raise a ToolError for a number or a name of new devices no project can get."""
    if not 1 <= count <= _MAX_ADD_COUNT:
        raise ToolError(f"count must be 1 to {_MAX_ADD_COUNT}")
    if count > 1:
        try:
            numbered_names(name, count)
        except NumberedNameTooLongError as error:
            raise ToolError(str(error)) from error


def add_several_devices(
    project: ProjectService,
    catalog: CatalogService,
    product: ProductSummary,
    app: Application | None,
    *,
    count: int,
    name: str,
    space_id: int | None,
    segment_id: int | None = None,
) -> list[int]:
    """Add ``count`` devices of ``product`` as the catalog does, but all of them or none. Gives
    their node ids; raises a ToolError with the reason when they cannot all be added."""
    shown = catalog.product_name(product)
    title = shown or (app.name if app is not None else "")
    # What one that is refused left behind is undone with the others.
    with project.one_undo_step(
        CATALOG_S.CATALOG_ADDED(count).format(count=count, name=title), atomic=True
    ):
        added = project.add_same_devices(
            count,
            lambda number: CATALOG_S.CATALOG_ADDED(number).format(
                count=number, name=title
            ),
            product_ref_id=product.product_ref_id,
            hardware2program_ref_id=product.hardware2program_ref_id,
            app=app,
            product=DeviceProduct.of(product, shown),
            name=name,
            space_id=space_id,
            segment_id=segment_id,
        )
        if len(added.node_ids) < count:
            reason = (
                "the line has no free individual address left"
                if added.line_full
                else added.refused or "add_same_devices stopped"
            )
            raise ToolError(
                f"nothing added: only {len(added.node_ids)} of {count} devices can be "
                f"added: {reason}"
            )
    return added.node_ids


def rename_space(project: ProjectService, space_id: int, name: str) -> dict[str, Any]:
    """project_rename_space, also as an operation of project_batch."""
    require_space(project, space_id)
    project.rename_space(space_id, name)
    return {"space_id": space_id, "name": name}


def move_space(
    project: ProjectService, space_id: int, new_parent_id: int | None
) -> dict[str, Any]:
    """project_move_space, also as an operation of project_batch."""
    for sid in (space_id, new_parent_id):
        if sid is not None:
            require_space(project, sid)
    reason = project.move_space(space_id, new_parent_id)
    if reason:
        raise ToolError(reason)
    return {"space_id": space_id, "new_parent_id": new_parent_id}


def set_device_space(
    project: ProjectService,
    node_id: int | None,
    device_address: str | None,
    space_id: int | None,
) -> dict[str, Any]:
    """project_set_device_space, also as an operation of project_batch."""
    device = require_device(project, node_id, device_address, include_unloaded=True)
    if space_id is not None:
        require_space(project, space_id)
    reason = project.set_device_space(device.node_id, space_id)
    if reason:
        raise ToolError(reason)
    return {"node_id": device.node_id, "space_id": space_id}


def unlink_device(
    project: ProjectService, node_id: int | None, device_address: str | None
) -> dict[str, Any]:
    """project_unlink_device, also as an operation of project_batch."""
    nid = require_device(
        project, node_id, device_address, include_unloaded=True
    ).node_id
    project.unlink_device(nid)
    return {
        **_device_dict(require_device(project, nid, include_unloaded=True)),
        "segment_id": project.device_segments().get(nid),
    }


def park_device(
    project: ProjectService, node_id: int | None, device_address: str | None
) -> dict[str, Any]:
    """project_park_device, also as an operation of project_batch."""
    nid = require_device(
        project, node_id, device_address, include_unloaded=True
    ).node_id
    project.park_device(nid)
    return {
        **_device_dict(require_device(project, nid, include_unloaded=True)),
        "segment_id": project.device_segments().get(nid),
        "line": project.device_lines().get(nid),
    }


def _topology_name(
    project: ProjectService, kind: Literal["area", "line"], element_id: int
) -> str:
    """The name of the area or line; an error when there is none with this id."""
    element = project.find_topology(kind, element_id)
    if element is None:
        raise ToolError(f"no {kind} with id {element_id}; see project_topology")
    return element.name


def rename_area(project: ProjectService, area_id: int, name: str) -> dict[str, Any]:
    """project_rename_area, also as an operation of project_batch."""
    project.rename_area(area_id, _topology_name(project, "area", area_id), name)
    return {"area_id": area_id, "name": name}


def rename_line(project: ProjectService, line_id: int, name: str) -> dict[str, Any]:
    """project_rename_line, also as an operation of project_batch."""
    project.rename_line(line_id, _topology_name(project, "line", line_id), name)
    return {"line_id": line_id, "name": name}


def line_medium(project: ProjectService, line_id: int) -> str:
    """The short name of the medium a line has ("TP")."""
    line = project.find_line(line_id)
    assert line is not None
    return medium_name(line.medium_type)


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    project = ctx.api.project

    def _require_device(
        node_id: int | None = None, device_address: str | None = None
    ) -> Device:
        return require_device(project, node_id, device_address)

    def _require_group_address_id(
        group_address_id: int | None = None, group_address: str | None = None
    ) -> int:
        return require_group_address_id(project, group_address_id, group_address)

    def _device_from(node_id: int | None, device_address: str | None) -> Device:
        """Device resolver call site shared by the tools that accept either addressing form."""
        return _require_device(node_id, device_address)

    def _scoped_subtree(
        device: Device, roots: list[Any], subtree_id: str, tree_token: str | None
    ) -> Any:
        """The tab/block ``subtree_id`` of ``roots``, after checking that ``tree_token`` is the
        device's current one (a path can stay valid after a structural change but point to
        another container)."""
        if tree_token is None:
            raise ToolError(
                "a scoped (subtree_id) read requires tree_token from the same "
                "project_parameter_tree response; re-read without subtree_id first"
            )
        current_token = _tree_fingerprint(device.node_id, roots)
        if tree_token != current_token:
            raise ToolError(
                f"stale tree_token for device {device.node_id} (current "
                f"{current_token!r} != {tree_token!r}); re-read project_parameter_tree "
                "to refresh"
            )
        found = _find_subtree(roots, subtree_id)
        if found is None:
            raise ToolError(
                f"no tab/block at id {subtree_id!r} on device {device.node_id}; call "
                "project_parameter_tree(outline=True) for the current ids"
            )
        return found

    # --- application update ("Update Application Program") ------------

    def _update_result(device: DeviceUpdate) -> dict[str, Any]:
        assert device.result is not None
        return {
            "node_id": device.node_id,
            "new_version": device.result.new_version,
            "kept": device.result.kept,
            "dropped": device.result.dropped,
            "removed": asdict(device.result.lost),
        }

    @tool("read")
    def project_devices_with_update() -> dict[str, Any]:
        """List devices that project_update_application can update: the local catalog has a
        version of the same application program whose ReplacesVersions names the current one.

        Returns {items, count}; each item has {node_id, individual_address, name, application_id,
        current_version, available_version}. Pass an item's node_id to project_update_application
        to update the project; this lookup does not change the project or bus."""
        require_project(ctx)

        def _read() -> list[dict[str, Any]]:
            rows: list[dict[str, Any]] = []
            for d in project.devices:
                newer = project.newer_application_version(d)
                if newer is None or d.app is None:
                    continue
                rows.append(
                    {
                        "node_id": d.node_id,
                        "individual_address": d.individual_address or None,
                        "name": d.name,
                        "application_id": d.app.id,
                        "current_version": device_app_version(d),
                        "available_version": newer,
                    }
                )
            return rows

        return _items(ctx.run_locked(_read, timeout=_SLOW))

    @tool("destructive", edits_project=True)
    def project_update_application(
        node_id: int | None = None,
        device_address: str | None = None,
        node_ids: list[int] | None = None,
        device_addresses: list[str] | None = None,
    ) -> dict[str, Any]:
        """Update a device to the local catalog version of the SAME application program that
        replaces the current one ("Update Application Program Version"). Identify the device by
        ``node_id`` OR ``device_address`` (an individual address like "1.0.30"); pass exactly one.
        Or update several devices as one undo step, by ``node_ids`` and/or ``device_addresses``
        (see below).
        Parameter values carry over by ParameterRef number in the old application's order, each
        checked by the new parameter type and its validations and running its own calculations;
        a value the new version refuses is dropped (and logged); a value whose calculation fails
        is kept with what the calculation wrote before the failure (logged). A parameter without
        a value keeps the old version's default where the new version has another one (also one
        with no access); a module parameter that takes the value of a module argument carries the
        old argument's value. The values are set again (at most three times) while the last
        change after setting one (the value, or an output of its calculations) stopped an Assign
        applying. Group objects of the same size carry over by ComObjectRef number with their
        flags, priority, datapoint type, description and group-address links.

        This is an undoable project edit (project_undo). To apply it on the bus, program the device
        afterwards with connection_program_device and scope="FULL". Returns {node_id, new_version,
        kept, dropped, removed, note}; kept and dropped are counts of carried-over vs discarded
        parameters and group objects. removed names what the device lost, each list empty when
        nothing was: {parameters: [{parameter, value}] (changed values the new version did not
        take; texts parameters had of their own), links: [{group_object, group_address}],
        group_objects (those that are gone or have another size and had flags, priority, datapoint
        type or a description of their own), channels (names of channels), plugin_data (what a
        configuration plug-in saved, by its technical name; for a DALI gateway in words, with the
        channel)}. The saved DALI scenes, time control and names of a gateway stay when they fit
        the new version.

        With ``node_ids`` / ``device_addresses`` each device gets the version that replaces its
        own, and one that cannot be updated does not keep the others from it. Returns {updated,
        without_update, not_updated, update_again, note}: updated has {node_id, new_version, kept,
        dropped, removed} per device, without_update the node_ids that have no newer version,
        not_updated {node_id, reason} for those that could not be updated (being programmed,
        product data missing), update_again the node_ids of updated devices that a still newer
        version replaces: call again for these.

        project_application_update_results returns what was removed again later."""
        require_project(ctx)
        several = node_ids is not None or device_addresses is not None
        if several and not (node_id is None and device_address is None):
            raise ToolError(
                "pass one device (node_id or device_address) or several (node_ids and/or "
                "device_addresses), not both"
            )

        def _do_several() -> dict[str, Any]:
            devices = [
                *(
                    require_device(project, n, include_unloaded=True)
                    for n in node_ids or ()
                ),
                *(
                    require_device(project, None, a, include_unloaded=True)
                    for a in device_addresses or ()
                ),
            ]
            if not devices:
                raise ToolError("pass at least one device")
            made = project.update_applications(d.node_id for d in devices)
            return {
                "updated": [_update_result(d) for d in made.updated],
                "without_update": [d.node_id for d in made.without_update],
                "not_updated": [
                    {"node_id": d.node_id, "reason": d.reason} for d in made.failed
                ],
                "update_again": list(made.again),
                "note": "project updated; program each updated device "
                "(connection_program_device, scope FULL) to apply the change on the bus"
                if made.updated
                else "nothing was changed",
            }

        def _do() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            (update,) = project.update_applications([device.node_id]).devices
            if update.why is NotUpdated.NO_NEWER_VERSION:
                raise ToolError(
                    f"no newer application version available for device {device.node_id}"
                )
            if update.result is None:
                raise ToolError(update.reason)
            return {
                **_update_result(update),
                "note": "project updated; program the device (connection_program_device, "
                "scope FULL) to apply the change on the bus",
            }

        if several:
            return ctx.run_locked(_do_several, timeout=_SLOW)

        return ctx.run_locked(_do, timeout=_SLOW)

    @tool("read")
    def project_application_update_results() -> dict[str, Any]:
        """What the updates of application programs did since the project was opened, newest first
        ("Update Results"): those of project_update_application and those made in the window. They
        are kept only while the project is open (also after Save As), not in its file.

        Returns {items, count}; each item is one update: {time, undone, updated, without_update,
        not_updated}. time is when it was made (ISO 8601, UTC); undone is true when the update is
        not in effect because it was undone (false again after a redo). updated has {node_id, name,
        new_version, kept, dropped, removed} per device, as project_update_application returns
        them (removed: what the device lost), without_update {node_id, name} for the devices that
        had no newer version, not_updated {node_id, name, reason} for those that could not be
        updated. name is the individual address and name the device had then; a device may have
        been deleted since."""
        require_project(ctx)

        def _read() -> list[dict[str, Any]]:
            return [
                {
                    "time": result.time.isoformat(),
                    "undone": result.undone,
                    "updated": [
                        {**_update_result(d), "name": d.name}
                        for d in result.made.updated
                    ],
                    "without_update": [
                        {"node_id": d.node_id, "name": d.name}
                        for d in result.made.without_update
                    ],
                    "not_updated": [
                        {"node_id": d.node_id, "name": d.name, "reason": d.reason}
                        for d in result.made.failed
                    ],
                }
                for result in project.application_update_results()
            ]

        return _items(ctx.run_locked(_read))

    @tool("read")
    def project_list_application_programs(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """The application programs a device can be changed to with project_change_application:
        the other programs of its hardware in the local catalog, older and newer.

        Identify the device by ``node_id`` OR ``device_address`` (an individual address like
        "1.0.30"); pass exactly one. Returns {items, count}; each item has
        {hardware2program_ref_id, application_id, name, version}. Pass hardware2program_ref_id to
        project_change_application for the same device. ``would_remove`` is what the device loses
        by the change, whichever program is chosen, as project_change_application returns it in
        ``removed``. This lookup is read-only."""
        require_project(ctx)

        def _read() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            programs = [
                {
                    "hardware2program_ref_id": program.id,
                    "application_id": program.application_id,
                    "name": program.application_name,
                    "version": program.application_version,
                }
                for program in project.application_change_targets(device)
            ]
            loss = asdict(project.application_change_loss(device))
            return {**_items(programs), "would_remove": loss}

        return ctx.run_locked(_read, timeout=_SLOW)

    @tool("destructive", edits_project=True)
    def project_change_application(
        hardware2program_ref_id: str,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Change a device's project application to another program of its hardware. Identify the
        device by ``node_id`` OR ``device_address`` (an individual address like "1.0.30"); pass
        exactly one. Use hardware2program_ref_id from project_list_application_programs for that
        device. Parameters, group-object links and flags reset to the new application's
        defaults; address, name, serial number and the settings of an IP interface's tunnels
        stay. The change is made at once, without a question: read what it would remove with project_list_application_programs before.

        Undoable with project_undo. Apply it on the bus with connection_program_device(scope="FULL").
        Returns {node_id, application_id, version, removed, note}; removed is what the device
        lost: {parameters (with another value than the default or a text of their own), links (to
        group addresses), group_objects (those with flags, priority, datapoint type or texts of
        their own), channels (those with a name or description), plugin_config (whether it had a
        manufacturer plugin's configuration)}."""
        require_project(ctx)

        def _do() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            program = next(
                (
                    p
                    for p in project.application_change_targets(device)
                    if p.id == hardware2program_ref_id
                ),
                None,
            )
            if program is None:
                raise ToolError(
                    f"{hardware2program_ref_id!r} is not an application program device "
                    f"{device.node_id} can be changed to; see project_list_application_programs"
                )
            loss = project.application_change_loss(device)
            if not project.change_application(device, program):
                raise ToolError(
                    f"application {program.application_id!r} not resolvable"
                )
            return {
                "node_id": device.node_id,
                "application_id": program.application_id,
                "version": program.application_version,
                "removed": asdict(loss),
                "note": "project changed; program the device to apply it on the bus",
            }

        return ctx.run_locked(_do, timeout=_SLOW)

    # --- lifecycle --------------------------------------------------------

    @mcp.resource(PROJECT_URI, mime_type="application/json")
    def current_project() -> dict[str, Any]:
        """The open project as {open, name (null when closed), project_revision}.
        Subscribe to this URI, then read it now and after each update."""
        return ctx.run_locked(
            lambda: {
                "open": project.is_open,
                "name": project.project_name,
                "project_revision": project.project_revision,
            }
        )

    @tool("read")
    def project_status() -> dict[str, Any]:
        """Return {open, path, untitled, read_only, local_copy, project_revision}, with the editor-host
        path or null when no project is open.
        ``project_revision`` is an opaque string that changes with every edit, undo, redo or project
        switch made by the editor or any client. Subscribe to xknx://editor/project for updates.
        ``untitled``: the project has no name or place chosen by the user yet; its
        file is in the editor's data folder until the user picks one with File > Save As….
        ``read_only`` tells why every change would fail when the project file was write-protected
        as it was opened, else null. ``local_copy``: the project's file is on a network drive (or
        in a folder that cannot be written), so the editor works on a copy on its own computer and
        writes it back when the project is closed. While the folder cannot be written, the changes
        stay in that copy. Most project_* tools need an open project."""
        return ctx.run_locked(
            lambda: {
                "open": project.is_open,
                "path": str(project.path) if project.path else None,
                "untitled": project.is_untitled,
                "read_only": project.read_only_notice,
                "local_copy": project.mirroring_active,
                "project_revision": project.project_revision,
            }
        )

    files = ProjectFiles(project)

    def _switch(change: Callable[[], None]) -> list[str]:
        return change_project(ctx, change, timeout=_SLOW)

    @tool("destructive")
    def project_new(
        path: HostPath,
        group_address_style: Literal["ThreeLevel", "TwoLevel", "Free"] = "ThreeLevel",
    ) -> dict[str, Any]:
        """Create a new empty KNX project (.xknx) at ``path`` (on the editor host; the extension is
        added when it is missing) and open it, with its group addresses in ``group_address_style``
        (as the New Project dialog asks).
        It has a building named after the file, and the areas 0 and 1 with the line 1.1, already
        (project_spaces, project_topology): rename and use those.
        The current project is closed; this is NOT undoable with project_undo.

        An existing file at ``path`` is replaced, also that of the open project. The project in it
        is saved as a backup before (kind "import", see backup_list), also when automatic backups
        are off, with the steps undone in it. ``replaced_backups`` has the paths of the backups made
        ([] when nothing was replaced): tell the user. backup_restore brings that project back. When
        the backup cannot be written, the call fails and nothing is replaced. A file there without
        an intact project gets no backup and is kept beside it under another name, which ``notices``
        tells.

        Returns {open, path, notices, replaced_backups} (``notices`` as in project_close, and what
        became of the file replaced)."""
        from xknxeditor.proj.core.addressing import GroupAddressStyle

        style = GroupAddressStyle(group_address_style)
        file = with_ending(path, ".xknx")
        replaced: list[str] = []

        def _new() -> None:
            with writing(file):
                files.new(file, style)
            replaced.extend(map(str, project.replaced_backups))

        notices = _switch(_new)
        return {
            "open": True,
            "path": str(project.path) if project.path else None,
            "notices": notices,
            "replaced_backups": replaced,
        }

    @tool("write")
    def project_open(
        path: HostPath,
        password: str | None = None,
        on_conflict: Choice | None = None,
        newer: Newer | None = None,
    ) -> dict[str, Any]:
        """Open an existing .xknx project at path on the editor host, closing the current project
        (it stays open when there is neither a file at path nor a local copy of it).
        Returns {open, path, read_only, notices}: ``read_only`` tells why every change will fail
        when the project file is write-protected, else null; ``notices`` as in project_close.
        Switching projects is outside project_undo history. The call fails for a file too damaged
        to open. The current project may be closed by then, see project_status. Damage in parts
        that opening does not read is not noticed.

        ``password`` is required for a password-protected project.

        A project on a network drive, or in a folder that cannot be written, is opened as a local
        copy (``local_copy`` in project_status). When only one of the two changed since they were
        last the same, that one is opened. When both changed, the call fails with
        "LocalCopyConflict", changes nothing and keeps the current project open. Ask the user which
        version to go on with, then call again
        with ``on_conflict``: "local" (the copy on the editor host) or "network" (the file on the
        drive). The other version is kept as a separate file, named in ``notices``. When only the
        local copy changed but is damaged, and the file on the drive is intact, that file is
        opened. ``notices`` then names the file the damaged copy is kept as. Tell the user: the
        project may lack their last changes. "network" also opens the file on the drive when only
        the local copy changed, for a copy that cannot be opened though no damage was found.

        A project that a newer version of the editor has written may hold what this one does not
        know, and changes made here can lose it. The call then fails with "NewerProject", changes
        nothing and keeps the current project open. Ask the user, then call again with ``newer``:
        "copy" (make a copy beside the project and open that, ``path`` in the result tells which)
        or "anyway" (open the project itself). Updating the editor first is best.

        ``notices`` also tells when another editor on this computer has the project open. Tell
        the user, and close it in one of the two before changing it: once one editor has changed
        the project, every change in the other fails until the project is opened there again."""

        def _open() -> None:
            try:
                files.open(Path(path), password, on_conflict, newer)
            except LocalCopyConflict as exc:
                raise ToolError(
                    f"LocalCopyConflict: {exc}. Nothing was changed. Call project_open again "
                    'with on_conflict="local" or "network" to choose the version to open; the '
                    "other one is kept as a separate file."
                ) from exc
            except NewerProject as exc:
                raise ToolError(
                    f"NewerProject: {exc}. Nothing was changed. Call project_open again with "
                    'newer="copy" to open a copy made beside it, or newer="anyway" to open the '
                    "project itself."
                ) from exc
            except OpenFailed as exc:
                ctx.log.error(
                    "could not open project", path=path, error=str(exc), shown=True
                )
                # As the project service completes it.
                file = project.opened_file(Path(path))
                if isinstance(exc.error, OSError):
                    reason = f"{exc}."
                else:
                    reason = {
                        "missing": "The file does not exist.",
                        "inaccessible": "The file cannot be accessed.",
                        "damaged": "The file is damaged or is not a project file.",
                        "damaged copy": "The editor's local copy of it is damaged.",
                        "other": "The reason is in the editor's log.",
                    }[project.why_not_opened(file)]
                closed = " No project is open now." if exc.switched else ""
                raise ToolError(
                    f"{file} could not be opened. {reason}{closed}"
                ) from exc

        # Not on the UI thread: it asks the other editors.
        running = others()
        notices = _switch(_open)
        if project.path is not None and with_project(str(project.path), running):
            notices.append(APP_S.PROJECT_ELSEWHERE_TEXT.format(name=project.path.name))
        return {
            "open": True,
            "path": str(project.path) if project.path else None,
            "read_only": project.read_only_notice,
            "notices": notices,
        }

    @tool("destructive")
    def project_import_knxproj(
        source: HostPath,
        dest: HostPath,
        password: str | None = None,
        project_password: str | None = None,
    ) -> dict[str, Any]:
        """Import a .knxproj (``source``) into a new .xknx project at ``dest`` (the extension is
        added when it is missing) and open it.

        Both paths are on the editor host. ``password`` is required for encrypted projects; it
        then protects the new project too. An archive with KNX Secure data but without a password
        needs ``project_password`` to protect the new project. Bundled product data is imported
        into the local catalog; neither the file replacement nor the catalog import is undoable
        with project_undo.

        An existing file at ``dest`` is replaced; the project in it is saved as a backup before
        (kind "import", see backup_list), also when automatic backups are off, with the steps undone
        in it. ``replaced_backups`` has the paths of the backups made ([] when nothing was
        replaced): tell the user. backup_restore brings that project back. When the backup cannot
        be written, the import is refused and nothing is replaced. A file at ``dest`` without an
        intact project gets no backup and is kept beside it under another name, which ``notices``
        tells.

        Returns {open, path, notices, replaced_backups, import_notes} (``notices`` as in
        project_close, and what became of the file replaced). ``import_notes``
        lists {code, count, detail, message} of what the editor could not take over from the
        archive as it is; tell the user the ``message``. Whole parts are missing with the codes
        "newer_project_schema" and "newer_product_schema" (the archive has a newer format than
        the editor reads, given in ``detail``; devices whose products are not in the catalog
        cannot be edited), "skipped_installations" (``detail`` lists their files),
        "skipped_devices" (devices that are not in the project) and "incomplete_devices" (devices
        without some of their data); for both ``detail`` lists all of them. With
        "unreadable_products" the devices are there, but have no parameters and group objects, as
        the data of their products could not be read (``detail`` lists each product with its
        devices): import the product into the catalog, and they are complete. With
        "missing_function_addresses" functions of the buildings refer to group addresses the archive
        does not contain and were imported without them (``detail`` lists each function with its
        building part and these references). With "unknown_space_types" building parts of a type
        that does not exist became general ones (``detail`` lists them with that type).
        With "missing_link_addresses" group objects are linked to group addresses that are not in the
        project, and these links were left out (``count`` is the number of group objects, ``detail``
        names the first ten with their device and these references). With "damaged_product_files"
        product files are damaged in the archive (``count`` is how many, ``detail`` names the first
        ten): the project can be edited, but every export of it fails, so ask for an undamaged copy
        of the archive. With "different_counts" the
        project has another number of something than the archive for an unknown reason (``detail``:
        "devices", "group_addresses", "links", "building_parts" or "functions", then the number in
        the archive and the one in the project): check these parts against the original project.
        project_info returns the same list later, also once a product was imported. When the import
        fails, the open project and the file at ``dest`` stay as they were; ``dest`` cannot be the ``source`` file
        itself. While an import runs, also one started in the window, other calls fail with
        "project busy" and change nothing."""
        import_notes: list[dict[str, Any]] = []
        replaced: list[str] = []

        def _import() -> None:
            notes = files.import_knxproj(
                Path(source),
                Path(dest),
                password=password,
                project_password=project_password,
            )
            import_notes.extend(notes_data(notes))
            replaced.extend(map(str, project.replaced_backups))

        notices = _switch(_import)
        return {
            "open": True,
            "path": str(project.path) if project.path else None,
            "notices": notices,
            "replaced_backups": replaced,
            "import_notes": import_notes,
        }

    @tool("write", edits_project=True)
    def project_add_device_certificate(
        code: str, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Add a KNX Data Secure device certificate: ``code`` is the FDSK from the device label
        (36 characters, groups separated by "-"). A device with the certificate's serial number is
        then commissioned securely with it. With ``node_id`` OR ``device_address`` (an individual
        address like "1.0.30") the certificate is for that device: one without a serial number
        takes the certificate's (refused when another device has that one), one with another is
        refused. One undo step. Needs a password-protected project."""
        from xknxeditor.app.device_info import serial_from_project, serial_to_project
        from xknxeditor.proj import ProjectPasswordRequired
        from xknxeditor.proj.core.fdsk import InvalidFdskError, parse_fdsk

        require_project(ctx)
        try:
            serial = parse_fdsk(code).serial_number
        except InvalidFdskError as exc:
            raise ToolError(f"not a valid FDSK: {exc}") from exc

        def _add() -> dict[str, Any]:
            device = (
                _require_device(node_id, device_address)
                if node_id is not None or device_address is not None
                else None
            )
            if device is not None:
                if reason := project.programming_conflict(device.node_id):
                    raise ToolError(reason)
                info = project.get_device_info(device.node_id)
                current = serial_from_project(info.serial_number) if info else None
                if current is not None and current != serial:
                    raise ToolError(
                        f"the certificate is for serial number {serial.hex().upper()}, "
                        f"device {device.node_id} has {current.hex().upper()}"
                    )
                # A serial number is that of one device: the code is from another label.
                for other in (*project.devices, *project.unloaded_devices):
                    if current is not None or other.node_id == device.node_id:
                        continue
                    info = project.get_device_info(other.node_id)
                    if info and serial_from_project(info.serial_number) == serial:
                        raise ToolError(
                            f"serial number {serial.hex().upper()} is already that of device "
                            f"{other.node_id} ({other.individual_address or '-'})"
                        )
            try:
                with project.one_undo_step(
                    PROJECT_S.HISTORY_EV_SET_CERTIFICATES, structural=False
                ):
                    project.add_device_certificate(code)
                    if device is not None:
                        project.set_device_commissioning(
                            device.node_id, serial_number=serial_to_project(serial)
                        )
            except ProjectPasswordRequired as exc:
                raise ToolError("set a project password first") from exc
            return {"serial_number": serial.hex().upper()}

        return ctx.run_locked(_add)

    @tool("write", edits_project=True)
    def project_set_secure_commissioning(
        activated: bool, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Activate or deactivate a KNX Data Secure device's secure commissioning (one undo step).
        Identify the device by ``node_id`` OR ``device_address`` (an individual address like
        "1.0.30"); pass exactly one. Activated, the device gets a Tool Key (needs a password-protected project) and is
        commissioned with its device certificate; refused when a KNX Secure table of it or of a
        device it communicates with would outgrow what the application allows (the error names
        the full device). Deactivated, it is programmed in the clear: its
        "Auto" group addresses communicate in the clear, and its links to group addresses with
        Security "On" are removed, as are such addresses from its tunnels (the result lists all
        three; removed_assignments: {interface, group_address_id}, interface being the ref_id
        from project_get_bus_interfaces)."""
        from xknxeditor.proj import ProjectPasswordRequired

        require_project(ctx)

        def _set() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            if project.secure_commissioning(device) is None:
                raise ToolError(
                    f"device {device.node_id} does not support KNX Data Secure"
                )
            impact = None if activated else project.secure_commissioning_impact(device)
            try:
                project.set_secure_commissioning(device, activated)
            except ProjectPasswordRequired as exc:
                raise ToolError("set a project password first") from exc
            return {
                "node_id": device.node_id,
                "secure_commissioning": activated,
                "unsecured_group_address_ids": impact.unsecured if impact else [],
                "removed_link_ids": impact.removed_links if impact else [],
                "removed_assignments": _assignments(impact.removed_assignments)
                if impact
                else [],
            }

        return ctx.run_locked(_set)

    @tool("read")
    def project_get_ip_secure(
        node_id: int | None = None,
        device_address: str | None = None,
        include_passwords: bool = False,
    ) -> dict[str, Any]:
        """The KNX IP Secure settings of a secure IP device commissioned securely: whether its
        tunnels are secured and its bus interfaces (kind, user id, tunnelling address; the user
        id is null for routing and for a tunnel without a user, and tunnels with the same
        password share one user id). Identify
        the device by ``node_id`` OR ``device_address`` (an individual address like "1.0.30");
        pass exactly one. With ``include_passwords`` also its commissioning password, its
        authentication code and the bus interfaces' passwords - only when the user asks for
        them."""
        require_project(ctx)

        def _get() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            settings = project.ip_secure_settings(device)
            if settings is None:
                raise ToolError(
                    f"device {device.node_id} is no KNX IP Secure device commissioned securely"
                )
            result: dict[str, Any] = {
                "node_id": device.node_id,
                "secure_tunnelling": settings.secure_tunnelling,
                "interfaces": [
                    {
                        "ref_id": i.ref_id,
                        "kind": i.access,
                        "user_id": i.user_id,
                        "address": i.address,
                        **({"password": i.password} if include_passwords else {}),
                    }
                    for i in settings.interfaces
                ],
            }
            if include_passwords:
                result["commissioning_password"] = settings.commissioning_password
                result["authentication_code"] = settings.authentication_code
            return result

        return ctx.run_locked(_get)

    @tool("write", edits_project=True)
    def project_set_ip_secure(
        node_id: int | None = None,
        device_address: str | None = None,
        commissioning_password: str | None = None,
        authentication_code: str | None = None,
        interface_ref_id: str | None = None,
        interface_password: str | None = None,
        secure_tunnelling: bool | None = None,
    ) -> dict[str, Any]:
        """Change a secure IP device's KNX IP Secure settings (the next download writes them).
        Identify the device by ``node_id`` OR ``device_address`` (an individual address like
        "1.0.30"); pass exactly one. Settable: its commissioning password, its authentication code, the password of one bus interface
        (``interface_ref_id`` from project_get_ip_secure) or whether its tunnels are secured.
        Passwords have 1 to 20 Latin-1 characters. Tunnels that are no longer secured
        (``secure_tunnelling`` false) lose the group addresses assigned to them that have to be
        secured, those with Security "On" or with a group object that requires security; only then
        this is an undo step (project_undo). Returns {status, node_id, removed_assignments}, the
        last one a list of {interface, group_address_id}."""
        from xknxeditor.proj import ProjectPasswordRequired

        require_project(ctx)
        if (interface_ref_id is None) != (interface_password is None):
            raise ToolError("give interface_ref_id and interface_password together")
        if (
            commissioning_password is None
            and authentication_code is None
            and interface_ref_id is None
            and secure_tunnelling is None
        ):
            raise ToolError("pass at least one setting to change")

        def _set() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            settings = project.ip_secure_settings(device)
            if settings is None:
                raise ToolError(
                    f"device {device.node_id} is no KNX IP Secure device commissioned securely"
                )
            if interface_ref_id is not None and all(
                i.ref_id != interface_ref_id for i in settings.interfaces
            ):
                raise ToolError(
                    f"device {device.node_id} has no interface {interface_ref_id!r} with a "
                    "password; see project_get_ip_secure"
                )
            before = _assigned(device)
            try:
                project.set_ip_secure_settings(
                    device,
                    commissioning_password=commissioning_password,
                    authentication_code=authentication_code,
                    interface_password=(interface_ref_id, interface_password)
                    if interface_ref_id is not None and interface_password is not None
                    else None,
                    secure_tunnelling=secure_tunnelling,
                )
            except ProjectPasswordRequired as exc:
                raise ToolError("set a project password first") from exc
            except ValueError as exc:
                raise ToolError(f"not accepted: {exc}") from exc
            after = _assigned(device)
            return {
                "status": "changed",
                "node_id": str(device.node_id),
                "removed_assignments": _assignments(
                    [pair for pair in before if pair not in after]
                ),
            }

        return ctx.run_locked(_set)

    def _assigned(device: Device) -> list[tuple[str, int]]:
        return [
            (interface.ref_id, ga.id)
            for interface in project.bus_interfaces(device.node_id)
            for ga in interface.group_addresses
        ]

    def _assignments(removed: list[tuple[str, int]]) -> list[dict[str, Any]]:
        return [
            {"interface": ref_id, "group_address_id": ga_id}
            for ref_id, ga_id in removed
        ]

    @tool("read")
    def project_get_ip_settings(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """The IP settings of an IP device (its hardware is IP-enabled). Identify the device by
        ``node_id`` OR ``device_address`` (an individual address like "1.0.30"); pass exactly
        one. Returns {node_id, tool_managed, assign, ip_address, subnet_mask, default_gateway,
        mac_address, multicast_address}:
        - tool_managed: whether its application leaves the IP configuration to the tool; only
          then ``assign`` and the MAC address apply (otherwise the application's parameters set
          it and only ``ip_address``, the assigned one, is kept).
        - assign: "Auto" (obtained automatically) or "Fixed" (static).
        - ip_address: the static address, or with "Auto" the address it was assigned (null or
          "0.0.0.0" when unknown); subnet_mask and default_gateway belong to a static address.
        - mac_address: read from the device by a download, null before.
        - multicast_address: the installation's routing multicast address for a device on an
          IP medium, else null."""
        require_project(ctx)
        return ctx.run_locked(
            lambda: _ip_settings(_require_device(node_id, device_address).node_id)
        )

    def _ip_settings(node: int) -> dict[str, Any]:
        settings = project.ip_settings(node)
        if settings is None:
            raise ToolError(f"device {node} is no IP device")
        return {
            "node_id": node,
            "tool_managed": settings.tool_managed,
            "assign": settings.assign,
            "ip_address": settings.ip_address,
            "subnet_mask": settings.subnet_mask,
            "default_gateway": settings.default_gateway,
            "mac_address": settings.mac_address,
            "multicast_address": settings.multicast_address,
        }

    @tool("write", edits_project=True)
    def project_set_ip_settings(
        node_id: int | None = None,
        device_address: str | None = None,
        assign: Literal["Auto", "Fixed"] | None = None,
        ip_address: str | None = None,
        subnet_mask: str | None = None,
        default_gateway: str | None = None,
    ) -> dict[str, Any]:
        """Change the IP settings of an IP device in one undo step, as its details do (the next
        full download writes them). Identify the device by ``node_id`` OR ``device_address``
        (an individual address like "1.0.30"); pass exactly one. Omitted values stay. A value
        that is never right is refused with the reason (a multicast, loopback or broadcast
        address, a subnet mask like 1.2.3.4); one that is missing or does not fit the others is
        taken and reported by project_health.
        ``assign`` "Auto" (obtain automatically) or "Fixed" (static); changing it keeps the
        addresses. Addresses are IPv4 ("192.168.1.10"; also short forms like "192.168.1" =
        192.168.0.1); "0.0.0.0" clears the assigned address. A static address,
        and the change back to an automatic one, marks the device's IP configuration as not
        downloaded. Returns the settings as project_get_ip_settings does."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            node = _require_device(node_id, device_address).node_id
            _ip_settings(node)
            error = project.set_ip_settings(
                node,
                assign=assign,
                ip_address=ip_address,
                subnet_mask=subnet_mask,
                default_gateway=default_gateway,
            )
            if error:
                raise ToolError(error)
            return _ip_settings(node)

        return ctx.run_locked(_set)

    @tool("destructive")
    def project_export_keyring(dest: HostPath, password: str) -> dict[str, Any]:
        """Export the open project's key material as a keyring (``.knxkeys``) to ``dest``,
        encrypted with ``password``: the backbone key, the devices commissioned securely, the
        tunnels of the KNX IP Secure devices and the keys of the secured group addresses (e.g. for
        a secure tunnel of another tool)."""
        require_project(ctx)
        if not password:
            raise ToolError("a keyring password is needed")
        target = Path(dest)
        if target.suffix.lower() != ".knxkeys":
            target = target.with_suffix(".knxkeys")

        def _export() -> int:
            with writing(target):
                return project.export_keyring(target, password)

        devices = ctx.run_locked(_export)
        return {"path": str(target), "devices": devices}

    @tool("write")
    def project_close() -> dict[str, Any]:
        """Close the open project. Returns {status: "closed", network_file, notices}. Reopen it
        with project_open; closing is outside project_undo history.

        ``network_file`` tells what became of the file of a project with a ``local_copy`` (see
        project_status), null for any other: "written", "unchanged" (there was nothing to write),
        "conflict" (the file was changed elsewhere meanwhile and was not overwritten) or "failed"
        (the drive cannot be reached or written, or the local copy is damaged and did not replace
        the file). After the last two the changes are only in the local copy; project_open finds
        them there, or keeps a damaged copy as a separate file. ``notices`` are the messages about local copies
        the user sees, e.g. where the other version of a project is kept, or that the folder
        cannot be written and changes stay in the local copy."""
        network_file: str | None = None

        def _close() -> None:
            nonlocal network_file
            network_file = files.close()

        notices = _switch(_close)
        return {"status": "closed", "network_file": network_file, "notices": notices}

    @tool("destructive")
    def project_export_group_addresses(
        dest: HostPath,
        file_format: Literal["xml", "csv"] = "xml",
        csv_layout: Literal["3/1", "1/3", "1/1", "3/3"] = "3/1",
        csv_separator: Literal["tab", "comma", "semicolon"] = "tab",
        csv_header: bool = False,
    ) -> dict[str, Any]:
        """Export the group addresses of the open project with their main and middle groups to
        ``dest``, as the XML or CSV file ETS imports (the extension is added when it is missing).
        An existing file is overwritten.

        ``csv_layout`` is the number of columns for the names / for the address; ``csv_header``
        adds a line with the column names. A CSV file is Windows-1252: other characters (e.g.
        Polish, Greek or Cyrillic) become question marks. XML keeps every character.
        Returns {status, dest, count}, count being the group addresses written. Only when a CSV
        lost characters also lossy_group_addresses and lossy_groups (how many group addresses,
        and main and middle groups, are affected) and a ``warning``. Only when texts were written
        to an XML without the control characters in them also cleaned_texts, as in
        project_export_knxproj."""
        require_project(ctx)
        target = with_ending(dest, f".{file_format}")
        cleaned: list[CleanedText] = []

        def _export() -> GaCsvExport:
            if not project.group_addresses:
                raise ToolError("the project has no group addresses to export")
            with writing(target):
                if file_format == "xml":
                    return GaCsvExport(project.export_ga_export(target, cleaned))
                return project.export_ga_csv(
                    target,
                    layout=csv_layout,
                    separator=CSV_SEPARATORS[csv_separator],
                    header=csv_header,
                )

        written = ctx.run_locked(_export, timeout=_SLOW)
        out: dict[str, Any] = {
            "status": "exported",
            "dest": str(target),
            "count": written.addresses,
        }
        if written.lossy_addresses or written.lossy_groups:
            out["lossy_group_addresses"] = written.lossy_addresses
            out["lossy_groups"] = written.lossy_groups
            out["warning"] = (
                "characters the CSV file (Windows-1252) cannot hold became question marks; "
                "export with file_format xml to keep them"
            )
        if cleaned:
            out["cleaned_texts"] = cleaned_data(cleaned)
        return out

    @tool("write", edits_project=True)
    def project_import_group_addresses(
        source: HostPath, encoding: str | None = None
    ) -> dict[str, Any]:
        """Import the group addresses of the file ``source`` (on the editor host) into the open
        project, as one undo step (project_undo): an XML or CSV export of ETS or of
        project_export_group_addresses, or a CSV table made in a spreadsheet. An address the
        project has already is updated with what the file has for it, the others are added.
        One outside every group gets a new group, in the Free style over the free space between the
        top-level groups around it.

        A CSV in one of the column layouts of project_export_group_addresses is read by the
        position of its columns. When its first line clearly names a column with the addresses
        and one with the names, and they are elsewhere, the headings count, in any order and in
        any language of the editor: name, address, description and data type.

        ``encoding`` is the code page of a CSV that is not Unicode: cp1250 (Central European),
        cp1251 (Cyrillic), cp1252 (Western European), cp1253 (Greek), cp1254 (Turkish), cp1255
        (Hebrew), cp1256 (Arabic), cp1257 (Baltic), cp1258 (Vietnamese), cp874 (Thai), cp932
        (Japanese), cp936 or cp950 (Chinese) or cp949 (Korean); any other is refused. Leave it out
        at first: a Unicode file is recognized, and for another the code page of the system's
        language is assumed, or of the editor's when that is only cp1252.

        Returns {added, updated, skipped, invalid, repeated, left_out_columns, unknown_types,
        swallowed, groups_described, size_mismatches, encoding, sample, groups_renamed, addresses_renamed}: ``skipped`` addresses that could not be placed in a group;
        ``invalid`` the entries left out, as their address is not valid (the name of one without an
        address); ``repeated`` the addresses that are in the file more than once (later entries
        overwrite earlier ones);
        ``left_out_columns`` the headings of the columns with content that were not taken over
        ("#5" for the fifth column when it has none); ``unknown_types`` the texts that are no
        data type, so nothing was taken over for them; ``swallowed`` the addresses of the entries
        left out because a quotation mark in the CSV is missing or in the wrong place, which made
        them part of another cell; ``groups_described`` how many groups (main, middle) that were
        in the project got another description from the file (an empty one there keeps it);
        ``size_mismatches`` the linked group objects that do not fit a data type the file changed,
        as for project_set_group_address_dpt (always there);
        ``encoding`` the one the CSV was read with (null for an XML): "utf-8" (also for plain
        ASCII), "utf-16", or a code page, which was only assumed when you gave none.
        ``sample`` is then a name of the file with a character beyond ASCII (null without one), as
        it was read: when it looks wrong, use project_undo and import the file again with another ``encoding``.
        ``groups_renamed`` (main, middle) and ``addresses_renamed`` are all that were in the
        project and got another name from the file (an empty one there keeps it), each {id,
        address, old_name, new_name}; ``address`` is the number, e.g. "1/0" for a middle group.
        Tell the user about each that is not empty or 0. The call fails
        and changes nothing when the file has other columns (the message names the expected ones)
        or uses another group address style than the project."""
        require_project(ctx)

        def _import() -> dict[str, Any]:
            result = project.import_group_addresses(Path(source), encoding)
            return {
                **result._asdict(),
                "size_mismatches": listed_mismatches(result.size_mismatches),
                "groups_renamed": [r._asdict() for r in result.groups_renamed],
                "addresses_renamed": [r._asdict() for r in result.addresses_renamed],
            }

        return ctx.run_locked(_import, timeout=_SLOW)

    @tool("destructive")
    def project_new_from_group_addresses(
        source: HostPath, dest: HostPath, encoding: str | None = None
    ) -> dict[str, Any]:
        """Create a new project (.xknx) at ``dest`` from the group addresses of the file ``source``
        and open it, as opening such a file in the window does. Both paths are on the editor host;
        ``source`` and ``encoding`` are as in project_import_group_addresses; to read the file with
        another encoding, call this again with the same ``dest``. The project has the address style
        of the file and no devices.

        An existing file at ``dest`` is replaced; the project in it is saved as a backup before
        (kind "import", see backup_list), also when automatic backups are off, with the steps undone
        in it. ``replaced_backups`` has the paths of the backups made ([] when nothing was
        replaced): tell the user. backup_restore brings that project back. When the backup cannot
        be written, the import is refused and nothing is replaced. A file at ``dest`` without an
        intact project gets no backup and is kept beside it under another name, which ``notices``
        tells.

        The current project is closed; this is NOT undoable with project_undo. When the import
        fails, the open project and the file at ``dest`` stay as they were. Returns {open, path,
        notices, replaced_backups, added, invalid, repeated,
        left_out_columns, unknown_types, swallowed, encoding, sample}: ``notices`` as in project_close, the others as in
        project_import_group_addresses."""
        result: dict[str, Any] = {}

        def _import() -> None:
            made = project.import_ga_export(Path(source), Path(dest), encoding=encoding)
            files.remember(str(project.path))
            result.update(
                replaced_backups=[str(p) for p in project.replaced_backups],
                added=made.added,
                invalid=list(made.invalid),
                repeated=list(made.repeated),
                left_out_columns=list(made.left_out),
                unknown_types=list(made.unknown_types),
                swallowed=list(made.swallowed),
                encoding=made.encoding,
                sample=made.sample,
            )

        notices = _switch(_import)
        return {
            "open": True,
            "path": str(project.path) if project.path else None,
            "notices": notices,
            **result,
        }

    exporting = threading.Lock()

    def missing_products_data(
        missing: Sequence[MissingProduct],
    ) -> list[dict[str, Any]]:
        return [
            {
                "node_id": m.device_id,
                "device": m.device,
                "product_ref_id": m.product_ref_id,
                "product_name": m.product_name,
                "order_number": m.order_number,
            }
            for m in missing
        ]

    def cleaned_data(cleaned: Sequence[CleanedText]) -> list[dict[str, str]]:
        return [
            {"element": t.element, "attribute": t.attribute, "text": t.text}
            for t in cleaned
        ]

    @contextmanager
    def _exported_copy() -> Generator[ExportSnapshot]:
        """The open project as it is now, for an export on this thread: only copying it holds the
        window. One export at a time: of two to the same file, the one called later has to win."""
        session = ctx.run_locked(lambda: project.download_generation, timeout=_SLOW)
        if not exporting.acquire(timeout=_SLOW):
            raise ProjectBusyError(
                "project busy: another export is running; retry shortly"
            )
        try:
            prepared = ctx.run_locked(
                lambda: capture_export(project, ctx.api.catalog, session),
                timeout=_SLOW,
            )
            try:
                yield prepared
            finally:
                if ctx.api.main_thread is None:
                    prepared.cleanup()
                else:
                    prepared.finish(ctx.api.main_thread)
        except OtherProjectOpen as exc:
            raise ToolError(
                "nothing was exported: the project was closed or another one opened meanwhile"
            ) from exc
        except BackupError as exc:
            raise ToolError(f"the project could not be copied: {exc}") from exc
        finally:
            exporting.release()

    def _evaluated(prepared: ExportSnapshot) -> ExportInputs:
        return prepared.evaluate(threading.Event(), lambda _done, _text: None)

    @tool("destructive")
    def project_export_knxproj(
        dest: HostPath, leave_out_incompatible: bool = False
    ) -> dict[str, Any]:
        """Export the open project to a .knxproj archive at ``dest`` (the extension is added when it
        is missing; with manufacturer bundle), in the format of the ``export_format`` setting
        (project/23 by default, or project/20; "editor" writes project/23 for the editor or to pass
        it on, not for ETS). The current PowerTool plugin blob is included after consistency validation.
        The file of an imported project that was edited since has one more entry in its project
        history, "Edited with XKNX Editor <version>"; the open project does not get it.
        Returns {status, dest, signed, ets_result} plus an optional
        ``warning``. ``ets_result`` {ets, opens, reasons, text} tells whether ETS will open the file,
        as the window after an export in the editor does: ``opens`` is "yes", "no", "unknown" or
        "not_for_ets", ``reasons`` lists no_signing_key, missing_product_data, newer_product_data
        (ETS rejects the file), missing_product, file_names, long_names, no_certificate, project_size (ETS may reject
        it), and ``text`` says it in the editor's language: tell the user. An export here has no
        certificate, which ETS 6 asks for; project_export_via_ets gets one. ``signed`` is false when ETS will reject the file because no signing key is
        set (see keys_status; set one with signing_key_extract and export again) or may reject it
        because of the unsigned_files; the editor can still open it.
        ``status="incomplete"`` means
        manufacturer references are missing — ETS may reject the archive, so inspect the warning —
        or the products of some devices.
        ``missing_products`` (only when not empty) lists {node_id, device, product_ref_id,
        product_name, order_number} of the devices whose product is not in the file, as the catalog
        has no product file with it (e.g. another color of a device it has); ``product_name`` and
        ``order_number`` are what the project knows, "" for nothing. Tell the user: import the
        product again, then export again.
        ``damaged_product_files`` (only when not empty) lists the paths of product files of the
        catalog that are damaged: nothing was taken from them. Tell the user: import them into the
        catalog again from undamaged copies, then export again.
        ``unsigned_files`` (only when not empty) lists files of the archive whose names have
        characters (e.g. Cyrillic or Japanese) the file order, and so the folder signature, could
        not be determined for: the archive is complete, but ETS may reject its signature.
        ``incompatible_devices`` (only when not empty) lists {node_id, name} of the devices whose
        product data only exists for a newer ETS than the export format is for: that ETS rejects
        the whole project. Export for the newer ETS, or again with ``leave_out_incompatible``.
        ``leave_out_incompatible=True`` leaves these devices out of the file, with their links, their
        places in rooms and trades, and the product data of their manufacturers; group addresses and
        rooms stay. The open project keeps the devices. ``left_out_devices`` (only when not empty)
        lists {node_id, name} of the devices missing in the file for this reason: tell the user.
        ``import_notes`` (only when not empty) lists what the import of the project could not take
        over, as in project_import_knxproj: the export can lack it too.
        ``long_names`` (only when not empty) lists {kind, element_id, name, length, limit} of the
        names (also numbers, roles and texts) longer than a KNX project allows, e.g. kind "device
        name" (element_id is null for the project's own); they are exported unchanged, and ETS may
        not accept them. Shorten them.
        ``cleaned_texts`` (only when not empty) lists {element, attribute, text} of the names and
        descriptions written without the invisible control characters in them, which the file
        cannot hold (e.g. element "GroupAddress", attribute "Name"; text as written). The project
        still has them: enter these texts again to remove them there. Tell the user. A parameter
        value with such a character is never changed: the export then fails, writes nothing and
        names the devices and values to enter again. It also fails, writes nothing and names the
        files when product files were damaged in the archive the project was imported from (import
        note "damaged_product_files"): import it again from an undamaged copy."""
        require_project(ctx)
        warnings: list[str] = []
        missing_refs: list[str] = []
        unsigned_files: list[str] = []
        incompatible_devices: list[dict[str, Any]] = []
        left_out_devices: list[dict[str, Any]] = []
        import_notes: list[dict[str, Any]] = []
        long_names: list[dict[str, Any]] = []
        cleaned_texts: list[dict[str, str]] = []
        dest = str(with_ending(dest, ".knxproj"))

        from xknxeditor.proj import export_knxproj

        with (
            running_tasks.running(
                APP_S.EXPORT_PROGRESS_TEXT.format(name=Path(dest).name)
            ),
            _exported_copy() as prepared,
        ):
            schema = export_schema()
            target = export_target(schema, stored_for_editor())

            def _write(target: Path) -> ExportResult:
                inputs = _evaluated(prepared)
                return export_knxproj(
                    prepared.source,
                    target,
                    schema=schema,
                    password=prepared.password,
                    catalog_sources=prepared.catalog_sources,
                    # The current signed master, cached with the app's master data.
                    fetch_master=True,
                    master_cache_dir=config_dir(),
                    module_arguments=inputs.module_arguments,
                    group_object_trees=inputs.group_object_trees,
                    outdated_couplers=inputs.outdated_couplers,
                    binary_data_transform=binary_data_for_export,
                    editor_version=__version__,
                )

            with writing(dest):
                if leave_out_incompatible:
                    # Only an export tells the devices. The file asked for is replaced at the end.
                    with whole_file(dest) as partial:
                        result = _write(partial)
                        if folders := result.schema_incompatible_products:
                            left_out_devices.extend(
                                {"node_id": node_id, "name": name}
                                for node_id, name in prepared.leave_out(folders)
                            )
                            result = _write(partial)
                else:
                    result = _write(Path(dest))
            import_notes.extend(notes_data(result.import_notes))
            long_names.extend(
                {
                    "kind": text.kind,
                    "element_id": text.element_id,
                    "name": text.text,
                    "length": len(text.text),
                    "limit": text.limit,
                }
                for text in result.long_texts
            )
            cleaned_texts.extend(cleaned_data(result.cleaned_texts))
            if long_names:
                warnings.append("the long_names are longer than a KNX project allows")
            if result.unverifiable_folders:
                warnings.append(
                    "folders without a verifiable signature: "
                    + ", ".join(result.unverifiable_folders)
                    + " (special characters in the names of unsigned_files; rename them in the "
                    "original project and import it again)"
                )
                unsigned_files.extend(result.unverifiable_files)
            if result.missing_references:
                missing_refs.extend(result.missing_references)
                warnings.append(
                    "references missing from the manufacturer bundle: "
                    + ", ".join(result.missing_references)
                )
            if result.schema_incompatible_products:
                incompatible_devices.extend(
                    {"node_id": node_id, "name": name}
                    for node_id, name in devices_of_manufacturers(
                        prepared.source, result.schema_incompatible_products
                    )
                )
                warnings.append(
                    "the product data of these manufacturers only exists for a newer ETS than "
                    f"the chosen format (project/{result.schema}), so that ETS rejects the whole "
                    "project: "
                    + ", ".join(result.schema_incompatible_products)
                    + " (export for the newer ETS, or with leave_out_incompatible)"
                )
        without_product = missing_products_data(result.missing_products)
        # Missing references mean ETS aborts the import ("key not present"), so the archive is not a
        # usable export: report it as incomplete rather than a success. So is one that lacks the
        # product of a device.
        out: dict[str, Any] = {
            "status": "incomplete" if missing_refs or without_product else "exported",
            "dest": dest,
            "signed": result.signed and not result.placeholder_key,
            "ets_result": _ets_result(result_outcome(target, result)),
        }
        if without_product:
            out["missing_products"] = without_product
        if prepared.damaged_products:
            out["damaged_product_files"] = prepared.damaged_products
        if unsigned_files:
            out["unsigned_files"] = unsigned_files
        if incompatible_devices:
            out["incompatible_devices"] = incompatible_devices
        if left_out_devices:
            out["left_out_devices"] = left_out_devices
        if import_notes:
            out["import_notes"] = import_notes
        if long_names:
            out["long_names"] = long_names
        if cleaned_texts:
            out["cleaned_texts"] = cleaned_texts
        if warnings:
            out["warning"] = "ETS may reject the import — " + "; ".join(warnings)
        return out

    @tool("destructive", open_world=True)
    def project_export_via_ets(
        dest: HostPath | None = None,
        accept_untested: bool = False,
        add_to_ets: bool = False,
        replace_in_ets: bool = False,
    ) -> dict[str, Any]:
        """Export the open project through a locally installed, licensed ETS so it is signed and
        certified with your own licence, lifting the import device cap, or, with ``add_to_ets``,
        put it into the project store of ETS 6. ETS 6.4 supports a licensed
        dongle or your saved MyKNX cloud licence; other ETS 6 versions (with ``accept_untested``) and
        ETS 5 require a physical dongle. Keep ETS closed until
        the export finishes. For a cloud licence, first start ETS, sign in to MyKNX and close ETS.
        Restoration needs network access. If sign-in or 2FA is needed, the export stops and asks
        you to sign in in ETS. A locked cloud licence can be recovered at my.knx.org under
        Account > Products > Cloud License: deactivate the active session, then press Refresh
        in ETS's licence screen. A file export fails if no validated certificate can be
        produced. Every export also fails,
        before ETS is started and without writing ``dest``, if the project refers to product data
        that is not in the catalog; the error lists the missing references. Add these products to
        the catalog and export again.

        Only works on this same machine when it runs on Windows with an ETS installation; otherwise
        it returns an error. Set ``accept_untested=True`` to allow an ETS version that is not the
        known-good one. The project goes in the format of the ``export_format`` setting, or as
        project/20 for version 5, with the same project history entry as project_export_knxproj.
        Returns {status, dest, certificate, validation, license,
        devices, ets_result as in project_export_knxproj} and, only when not empty,
        cleaned_texts, missing_products and damaged_product_files as in project_export_knxproj.

        ``add_to_ets=True`` (ETS 6 only, ``dest`` is ignored) puts the project into the project
        store of the installed ETS 6 instead of writing a file, after the same licence check; ETS
        shows it at its next start. It fails without changing anything when ETS has a project with
        the same ID or GUID, or restore points of that ID; export a file then, whose import in ETS
        offers to replace it or add a copy. With ``replace_in_ets=True`` as well, an earlier state
        of the same project (the same ID and GUID) is replaced as a whole: ETS then has only this
        state, and what was changed in ETS since is lost, also the keys of KNX Secure devices
        programmed there; another project with the ID still stops it. Returns {status:
        "added_to_ets", project_id, project_path, license, devices, replaced} plus notes,
        cleaned_texts, missing_products and damaged_product_files as above."""
        require_project(ctx)
        import shutil
        import tempfile

        from xknxeditor.proj import (
            EtsAddResult,
            EtsExportError,
            EtsSignResult,
            ets5_local_available,
            ets5_local_sign,
            ets_local_add,
            ets_local_available,
            ets_local_sign,
            export_knxproj,
        )

        if add_to_ets and not ets_local_available():
            raise ToolError(
                "adding to ETS needs Windows with an installed ETS 6 on this same machine"
            )
        if not add_to_ets and dest is None:
            raise ToolError("dest is needed unless add_to_ets is true")
        if replace_in_ets and not add_to_ets:
            raise ToolError("replace_in_ets needs add_to_ets")
        if ets_local_available():
            sign_local, target = ets_local_sign, ExportTarget.ETS6
            schema = export_schema()
        elif ets5_local_available():
            sign_local, target = ets5_local_sign, ExportTarget.ETS5
            schema = "20"
        else:
            raise ToolError(
                "no local ETS export available here (needs Windows with an ETS installation)"
            )
        dest = (
            None if add_to_ets or dest is None else str(with_ending(dest, ".knxproj"))
        )
        work = Path(tempfile.mkdtemp(prefix="xknx_etsexport_"))
        staged = work / (Path(dest).name if dest is not None else "project.knxproj")

        unsigned_files: list[str] = []
        cleaned_texts: list[dict[str, str]] = []
        without_product: list[dict[str, Any]] = []

        try:
            with running_tasks.running(
                APP_S.EXPORT_PROGRESS_TEXT.format(name=staged.name)
            ):
                # The slow ETS run happens after this, when the next export can start.
                with _exported_copy() as prepared:
                    inputs = _evaluated(prepared)
                    staged_export = export_knxproj(
                        prepared.source,
                        staged,
                        schema=schema,
                        password=prepared.password,
                        catalog_sources=prepared.catalog_sources,
                        fetch_master=True,
                        master_cache_dir=config_dir(),
                        module_arguments=inputs.module_arguments,
                        group_object_trees=inputs.group_object_trees,
                        outdated_couplers=inputs.outdated_couplers,
                        binary_data_transform=binary_data_for_export,
                        editor_version=__version__,
                    )
                if staged_export.missing_references:
                    raise ToolError(
                        "nothing was exported: the project refers to product data that is not in "
                        "the catalog, so ETS would reject it: "
                        + ", ".join(staged_export.missing_references)
                        + ". Add these products to the catalog and export again."
                        + (
                            " These product files of the catalog are damaged, import them again "
                            "from undamaged copies: "
                            + ", ".join(prepared.damaged_products)
                            if prepared.damaged_products
                            else ""
                        )
                    )
                unsigned_files.extend(staged_export.unverifiable_files)
                cleaned_texts.extend(cleaned_data(staged_export.cleaned_texts))
                without_product.extend(
                    missing_products_data(staged_export.missing_products)
                )
                outcome: EtsAddResult | EtsSignResult = (
                    ets_local_add(
                        staged,
                        build_dir=helper_build_dir(),
                        password=prepared.password or None,
                        accept_untested=accept_untested,
                        replace=replace_in_ets,
                    )
                    if dest is None
                    else sign_local(
                        staged,
                        dest,
                        build_dir=helper_build_dir(),
                        password=prepared.password or None,
                        accept_untested=accept_untested,
                    )
                )
        except EtsExportError as exc:
            if not unsigned_files:
                raise
            raise ToolError(
                f"{exc} The file handed to ETS had no reliable signature because of special "
                "characters in these file names; rename them in the original project and import "
                "it again: " + ", ".join(unsigned_files)
            ) from exc
        finally:
            shutil.rmtree(work, ignore_errors=True)

        if isinstance(outcome, EtsAddResult):
            result: dict[str, Any] = {
                "status": "added_to_ets",
                "project_id": outcome.project_id,
                "project_path": outcome.project_path,
                "license": outcome.license_name,
                "devices": outcome.licensed_devices,
                "replaced": outcome.replaced,
            }
            if outcome.notes:
                result["notes"] = list(outcome.notes)
            if without_product:
                result["missing_products"] = without_product
            if prepared.damaged_products:
                result["damaged_product_files"] = prepared.damaged_products
            if cleaned_texts:
                result["cleaned_texts"] = cleaned_texts
            return result
        sign = outcome
        result = {
            "status": "exported",
            "dest": dest,
            "certificate": sign.certificate_written,
            "validation": sign.validation_ok,
            "license": sign.license_name,
            "devices": sign.licensed_devices,
        }
        if sign.certificate_written and sign.validation_ok:
            result["ets_result"] = _ets_result(through_ets(target))
        if sign.notes:
            result["notes"] = list(sign.notes)
        if without_product:
            result["missing_products"] = without_product
        if prepared.damaged_products:
            result["damaged_product_files"] = prepared.damaged_products
        if cleaned_texts:
            result["cleaned_texts"] = cleaned_texts
        if not (sign.certificate_written and sign.validation_ok):
            result["warning"] = "no validated licence certificate was written"
        return result

    @tool("destructive", edits_project=True)
    def project_compact(dry_run: bool = True) -> dict[str, Any]:
        """Remove product data no device uses from the open project and compact its file.

        dry_run=true (default) previews removal and estimates file_size_after. Applying compaction
        is irreversible with project_undo; removed product data must be imported again if needed.
        Returns {status, nothing_unused, file_size_before, file_size_after, removed,
        product_data_size_before, product_data_size_after}; sizes are bytes. status is "analysed" or
        "compacted". removed contains lists named application_programs, products, hardware,
        catalog_items, baggages and manufacturers: IDs, except baggages contains archive paths."""
        require_project(ctx)

        def _compact() -> CompactResult | None:
            if dry_run:
                return project.analyse_compaction()
            return project.compact()

        result = ctx.run_locked(_compact, timeout=_SLOW)
        if result is None:
            raise ToolError("no project is open")
        report = result.report
        return {
            "status": "analysed" if dry_run else "compacted",
            "nothing_unused": report.nothing_removed,
            "file_size_before": result.file_size_before,
            "file_size_after": result.file_size_after,
            "removed": {
                "application_programs": report.application_programs,
                "products": report.products,
                "hardware": report.hardware,
                "catalog_items": report.catalog_items,
                "baggages": report.baggages,
                "manufacturers": report.manufacturers,
            },
            "product_data_size_before": report.size_before,
            "product_data_size_after": report.size_after,
        }

    @tool("read")
    def project_info() -> dict[str, Any]:
        """Project metadata. Returns {id, name, project_number, contract_number, path, untitled,
        group_address_style, guid, created_by, last_modified, schema_version, tool_version,
        code_page, code_page_name, device_certificates, import_notes}. ``project_number`` and
        ``contract_number`` are those of a project imported from ETS ("" without one) and cannot
        be changed; the comment of the project is read with project_get_comment (kind="project").
        ``path`` is the
        project's .xknx file on the editor host, ``untitled`` as in project_status.
        ``group_address_style`` (ThreeLevel/TwoLevel/Free)
        governs how group-address strings parse. ``code_page`` is the codepage the project texts
        are entered in (e.g. iso-8859-1; null: the system language), which some applications
        encode their text parameters with; change it with project_set_code_page.
        ``device_certificates`` lists the KNX Secure certificates (FDSK) of the project that can be
        used, without their keys: [{serial_number, device}], ``device`` the address and name of the
        device with that serial number or null; add one with project_add_device_certificate.
        ``import_notes``
        lists what the import of the project could not take over, as in project_import_knxproj."""
        from xknxeditor.app.device_info import serial_text

        require_project(ctx)
        info, path, untitled, certificates = ctx.run_locked(
            lambda: (
                project.get_project_metadata(),
                project.path,
                project.is_untitled,
                project.device_certificate_list(),
            )
        )
        if info is None:
            raise ToolError("no project metadata available")
        return {
            "id": info.id,
            "name": info.name,
            "project_number": info.project_number,
            "contract_number": info.contract_number,
            "path": str(path) if path is not None else None,
            "untitled": untitled,
            "group_address_style": info.group_address_style,
            "guid": info.guid,
            "created_by": info.created_by,
            "last_modified": info.last_modified,
            "schema_version": info.schema_version,
            "tool_version": info.tool_version,
            "code_page": info.code_page,
            "code_page_name": code_page_text(info.code_page),
            "device_certificates": [
                {"serial_number": serial_text(serial), "device": device or None}
                for serial, device in certificates
            ],
            "import_notes": notes_data(info.import_notes),
        }

    # --- reads ------------------------------------------------------------

    @tool("read")
    def project_list_devices(
        name_contains: str | None = None,
        download_pending_only: bool = False,
        search: str | None = None,
    ) -> dict[str, Any]:
        """List project devices, including those whose product data is missing. ``search`` finds
        them as the filter of the Topology window does: every word of it, in any order and ignoring
        case, has to be in the name, description, individual address, product name, order number or
        manufacturer ("mdt akd-0201"). ``name_contains`` looks for one text in the names only.
        Returns {items, count}; each item has {node_id, name, individual_address, description,
        product_name, order_number, manufacturer_name, product_data_missing,
        pending_download_parts}. The three product texts are what the project holds, also while the
        product data is missing, and "" when it does not know them. product_data_missing is true
        when the application of the device could not be loaded, as its product is not in the
        catalog or damaged. The parts are individual_address, application_program,
        parameters, group_communication and medium_config; an empty list means nothing pending.
        A coupler has group_communication pending too while it holds an outdated filter table
        (see coupler_filter_table).
        ``download_pending_only`` lists only devices with pending parts. Devices with missing
        product data can be read with project_get_device, removed (project_remove_device), moved,
        parked and unlinked (project_move_device_to_segment, project_park_device,
        project_unlink_device) and put into a space or trade (project_set_device_space,
        project_set_trade_device), and their links removed by assignment_id; everything else
        needs their product data. Pass node_id to device tools; individual_address is null
        when unset. This reads the project."""

        def _read() -> list[dict[str, Any]]:
            needle = (name_contains or "").lower()
            words = search_words(search or "")
            pending = project.pending_downloads()
            products = project.product_texts()
            devices = [*project.devices, *project.unloaded_devices]
            unknown = ProductTexts()

            def found(d: Device | UnloadedDevice) -> bool:
                texts = (d.name, d.description, d.individual_address)
                product = products.get(d.node_id, unknown)
                return has_words(
                    words, search_text([t or "" for t in (*texts, *product)])
                )

            return [
                {
                    **_device_dict(d),
                    **products.get(d.node_id, unknown)._asdict(),
                    "product_data_missing": isinstance(d, UnloadedDevice),
                    "pending_download_parts": list(pending.get(d.node_id, ())),
                }
                for d in devices
                if (not needle or needle in d.name.lower())
                and (not download_pending_only or d.node_id in pending)
                and (not words or found(d))
            ]

        return _items(ctx.run_locked(_read))

    @tool("read")
    def project_get_device(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Read a project device. Identify it by ``node_id`` OR ``device_address`` (an individual
        address like "1.0.30"); pass exactly one. Returns {node_id, name, individual_address,
        description, product_data_missing, pending_download_parts, manufacturer_tool}, plus {product_ref_id, hardware2program_ref_id, order_number, hardware_name,
        product_name, manufacturer_name, additional_addresses, serial_number, last_modified,
        last_downloaded} when catalog metadata is available. individual_address is null when unset.
        serial_number is the one the project holds ("0083:7AA2039C"), null for none. last_modified
        (its configuration last changed) and last_downloaded are UTC times as the project stores them
        ("2026-01-24T11:38:26.8111136Z"), null for never. bus_current is its hardware's bus
        current as shown ("12 mA"; "10 mA (estimated)", or "320 mA (estimated)" for a power
        supply, when the product gives none; "-" when it needs no estimate on its line). additional_addresses lists the device's additional
        individual addresses (the tunnelling addresses of an IP interface) as {index, address, name,
        description}; index is 1-based (the AddressIndex of a tunnelling interface), address an
        "a.l.d" string or null for an entry without one. segment_id is the segment the device is
        on (see project_topology), null for a device on no line (project_unlink_device); line is
        that line's address ("1.5", null on no line), also for a device without a device number
        (project_park_device). space is the room (or other space) it is placed in, {space_id,
        name, path} with path its spaces from the building down ("House > Ground Floor >
        Kitchen"), null when it is in no space; pass space_id to project_set_device_space.
        pending_download_parts lists the unloaded parts as in project_list_devices.
        manufacturer_tool tells what the editor covers of the manufacturer's plug-in or
        configuration app, like the notes above the device's parameters: {coverage, tab}, with
        coverage "full", "partial", "read_only" (its data is shown, not changed or programmed) or
        "none" and tab the device tab with the functions by its English name ("Plugin Config",
        "DALI (Bus)", null with "none"). It is null when neither the product data nor the project
        names a plug-in or app and the editor has no such functions for the device, and while the
        product data is missing. How a download treats the plug-in is told by the download."""

        from xknxeditor.app.device_info import serial_from_project, serial_text

        def _read() -> dict[str, Any]:
            device = require_device(
                project, node_id, device_address, include_unloaded=True
            )
            info = project.get_device_info(device.node_id)
            data = _device_dict(device)
            data["product_data_missing"] = isinstance(device, UnloadedDevice)
            data["pending_download_parts"] = list(
                project.pending_downloads().get(device.node_id, ())
            )
            data["manufacturer_tool"] = (
                None
                if isinstance(device, UnloadedDevice)
                else _manufacturer_tool(project, device)
            )
            data["segment_id"] = project.device_segments().get(device.node_id)
            data["line"] = project.device_lines().get(device.node_id)
            data["space"] = _device_space(project.get_space_tree(), device.node_id)
            if info is not None:
                data |= {
                    "product_ref_id": info.product_ref_id,
                    "hardware2program_ref_id": info.hardware2program_ref_id,
                    "order_number": info.order_number,
                    "hardware_name": info.hardware_name,
                    "product_name": info.product_name,
                    "manufacturer_name": info.manufacturer_name,
                    "additional_addresses": [
                        _additional_address_dict(entry)
                        for entry in info.additional_addresses
                    ],
                    "serial_number": serial_text(
                        serial_from_project(info.serial_number)
                    ),
                    "last_modified": info.last_modified,
                    "last_downloaded": info.last_download,
                    "bus_current": project.device_bus_current_text(device.node_id),
                }
            return data

        return ctx.run_locked(_read)

    @tool("read")
    def project_list_com_object_modules(
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """List the module filter choices of a device's Group Objects tab.

        Identify the device by node_id OR device_address; pass exactly one. Returns
        {items, count}, with {module_id, name, parent_id} per item in tree order.
        parent_id is null for root groups. Groups follow the product's ETS channels and
        group-object folders and contain only visible objects. The empty module_id and
        name mean ungrouped objects (Without module).
        Pass module_ids to project_list_com_objects to select one or several groups.
        A parent includes all descendants. IDs distinguish equally named groups.
        """

        def _read() -> list[dict[str, str | None]]:
            device = _require_device(node_id, device_address)
            parents = device.get_com_object_module_parents()
            return [
                {"module_id": key, "name": label, "parent_id": parents[key]}
                for key, label in device.get_com_object_modules().items()
            ]

        return _items(ctx.run_locked(_read))

    @tool("read")
    def project_list_com_objects(
        node_id: int | None = None,
        device_address: str | None = None,
        search: str | None = None,
        linked_only: bool = False,
        unlinked_only: bool = False,
        compact: bool = False,
        module_ids: list[str] | None = None,
        offset: int = 0,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """List a project device's visible com-objects with their group-address links, as the
        Group Objects tab shows them. Identify the device by ``node_id`` OR ``device_address`` (an
        individual address like "1.0.30"); pass exactly one.
        Read a long list in parts with ``offset`` and ``limit``: ``total`` counts all objects that
        match, ``count`` those returned. An edit between two parts can move entries.
        Returns {items, count, total}; each item has {ref_id, db_id, linkable, name, number, dpt, dpt_name,
        object_size, flags, locked_flags, direction, description, priority, links}. object_size is the text the tab shows
        ("1 Bit", "2 Bytes", "Variable" for a variable-length object). dpt and dpt_name are null
        when the product data gives no datapoint type: choose one for its group address by the
        object's name and size. flags contains
        communication, read, write, transmit, update, read_on_init; locked_flags names those the
        product locks, whose change is refused (often none). direction is what the flags let the
        object do on the bus: "input" (receives: write or update), "output" (sends: transmit or
        read), "input_output" (both) or "none" (neither, or without communication). links are the object's
        group-address links as project_get_com_object_links returns them ({assignment_id,
        group_address_id, address, name, is_sending}); empty when it has none: one call shows which group address is on which
        object, and gives the assignment_id project_unlink_com_object takes.
        ``search`` keeps the objects with it in a text the tab shows, like the tab's search field
        (case-insensitive): number, name (with its function), description, data type (code or
        name), length, priority, or a linked group address (its address or name). ``linked_only`` keeps
        the objects with at least one link: all of a device's links in one call; ``unlinked_only`` those
        without one. ``compact`` gives
        each item only ref_id, number, name, dpt and links.
        ``module_ids`` selects the union of groups from project_list_com_object_modules,
        including their descendants.
        Omit it (or pass null) for all modules; [] selects none; [""] selects objects without
        a module. Unknown IDs match no objects. The filter combines with search and linked_only
        and never includes objects hidden by the device's parameters.
        Pass ref_id as com_object_ref_id with the same device. Linking and flag edits require
        linkable=true (db_id set)."""

        check_part(offset, limit)
        needle = (search or "").casefold().strip()

        def _matches(co: ComObject, links: list[dict[str, Any]]) -> bool:
            # The priority also as the items carry it (the tab's text is translated).
            texts = [*com_object_search_texts(co), co.priority]
            texts += [t or "" for ln in links for t in (ln["address"], ln["name"])]
            return any(needle in t.casefold() for t in texts)

        def _entry(found: tuple[ComObject, list[dict[str, Any]]]) -> dict[str, Any]:
            co, links = found
            row = {**com_object_dict(co), "links": links}
            if compact:
                keys = ("ref_id", "number", "name", "dpt", "links")
                return {k: row[k] for k in keys}
            return row

        def _read() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            rows: list[tuple[ComObject, list[dict[str, Any]]]] = []
            for co in device.get_filtered_com_objects(module_ids):
                links = com_object_links(project, co)
                if (links and unlinked_only) or (linked_only and not links):
                    continue
                if not needle or _matches(co, links):
                    rows.append((co, links))
            return list_part(rows, offset, limit, _entry)

        return ctx.run_locked(_read)

    @tool("read")
    def find_potential_com_objects(
        node_id: int | None = None,
        device_address: str | None = None,
        offset: int = 0,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """List EVERY com-object the device's application DECLARES — a superset of the ones currently
        active (project_list_com_objects) — so you can see which objects a function could add before
        switching its parameters (for group-address planning). Identify the device by ``node_id`` OR
        ``device_address`` (an individual address like "1.0.30"); pass exactly one.

        Read a long list in parts with ``offset`` and ``limit``.
        ``total`` counts all objects declared, ``count`` those returned. An edit between two parts
        can move entries.

        Returns {items, count, total}; each item has {ref_id, number, name, function_text, dpt, object_size}
        (object_size as the Group Objects tab shows it, "Variable" for a variable-length object)
        from the STATIC declaration: names/function texts are templates (no parameter or module
        substitution) and ``number`` is the base (a module instance offsets it). This is NOT a
        reachability proof — a declared object may never be activatable in a given configuration, and
        the parameter values that activate each one are NOT included. For the active, linkable objects
        (with db_id/flags) and their links, use project_list_com_objects."""

        check_part(offset, limit)

        def _read() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            dyn = device.dynamic_ui
            if dyn is None:
                raise ToolError(f"device {device.node_id} has no application loaded")
            return list_part(
                dyn.declared_com_objects(),
                offset,
                limit,
                lambda item: {
                    **item,
                    "object_size": object_size_text(str(item["object_size"])),
                },
            )

        return ctx.run_locked(_read)

    @tool("read")
    def project_get_com_object(
        com_object_ref_id: str,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Read a project com-object. Identify the device by ``node_id`` OR ``device_address`` (an
        individual address like "1.0.30"); pass exactly one. Pass the object's ref_id from
        project_list_com_objects as com_object_ref_id. Returns {ref_id, db_id, linkable, name, number,
        dpt, dpt_name, object_size, flags, locked_flags, direction, description, priority, controlled_by}; flags
        contains communication, read, write, transmit, update, read_on_init; locked_flags names those
        the product locks, whose change is refused; direction is "input" (receives), "output"
        (sends), "input_output" or "none", by the flags. linkable=true is required for linking and flag edits.
        ``controlled_by`` lists the visible parameters that decide whether the device has this
        object, from the outer to the inner one: change one of them (project_set_parameter) to
        get another object, e.g. dimming instead of switching. Each has ref_id, label, value
        (value_label for an enum, value_text for a time, suffix) and ``pages``, the labels of the
        channel and pages it is on (empty: the general page). Of an object in a module or channel
        they are the parameters of the same instance. Empty when no visible parameter controls
        the object, or when the parameters hide it now."""

        def _read() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            co = device.find_com_object(com_object_ref_id)
            if co is None:
                raise ToolError(no_com_object(device, com_object_ref_id))
            return com_object_dict(co) | {
                "controlled_by": [
                    _compact_parameter_dict(found.parameter)
                    | {"pages": list(found.pages)}
                    for found in controlling_parameters(device, co.id)
                ]
            }

        return ctx.run_locked(_read)

    @tool("read")
    def project_get_com_object_links(
        com_object_ref_id: str,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Read a com-object's group-address links in the project. Identify the device by ``node_id``
        OR ``device_address`` (an individual address like "1.0.30"); pass exactly one. Pass ref_id
        from project_list_com_objects as com_object_ref_id.
        Returns {items, count}; each item has {assignment_id, group_address_id, address, name,
        is_sending, acknowledges}. acknowledges is a Powerline boolean, otherwise null.
        Pass assignment_id to project_unlink_com_object. items is empty when the object
        is not instantiated or has no links; address and name are null if the group address is absent.
        These project links do not verify what is currently programmed on the bus."""

        def _read() -> list[dict[str, Any]]:
            device = _require_device(node_id, device_address)
            co = device.find_com_object(com_object_ref_id)
            if co is None:
                raise ToolError(no_com_object(device, com_object_ref_id))
            return com_object_links(project, co)

        return _items(ctx.run_locked(_read))

    @tool("read")
    def project_list_parameters(
        node_id: int | None = None,
        device_address: str | None = None,
        search: str | None = None,
        modified_only: bool = False,
        compact: bool = False,
        include_hidden: bool = False,
        subtree_id: str | None = None,
        tree_token: str | None = None,
        offset: int = 0,
        limit: int | None = None,
        node_ids: list[int] | None = None,
        device_addresses: list[str] | None = None,
        parameter_ref_ids: list[str] | None = None,
        search_options: bool = False,
    ) -> dict[str, Any]:
        """A device's visible application parameters with current value and default. Identify the
        device by ``node_id`` OR ``device_address`` (an individual address like "1.0.30"); pass
        exactly one. Or read several devices in one call, by ``node_ids`` and/or
        ``device_addresses`` (see below). ``subtree_id`` (a tab/block ``id`` from project_parameter_tree, with the
        ``tree_token`` of the same read) lists only that section's parameters, nested blocks
        included, as a flat list: one channel's or tile's settings in one call, e.g. with
        ``compact``.
        Read a long list in parts with ``offset`` and ``limit``: ``total`` counts all parameters
        that match, ``count`` those returned. An edit between two parts can move entries.
        Returns {items, count, total}; each item has ref_id, label, value, default_value, access, widget.
        To keep the list compact, an enum ``widget`` carries only ``choice_count`` (plus
        ``value_label`` on the item for the current value), NOT the full choice list — call
        project_get_parameter for a single parameter's complete ``choices``. ``value`` is the
        stored number; a time also has ``value_text``, the number with its unit and as it is shown,
        e.g. "240 seconds (00:04 hh:mm)", and its ``widget`` the ``unit`` that ``value``, min and
        max count and the ``format`` it is shown in, if any. ``suffix`` is the text the parameter view
        shows after the field, mostly the unit (e.g. "%"). Optional ``search``
        keeps only items that have each of its words, in any order, in their label or value, as
        the parameter view shows it (an enum's value_label; case-insensitive) — use it on a large
        device instead of pulling every parameter; project_parameter_tree(search=...) gives each match
        with its tab/block, which tells repeated labels (one per channel) apart. With
        ``search_options`` the search also finds a setting by an option it offers but that is not
        chosen (e.g. "blinds" finds "Function" while it is set to "Switching"): after a device's
        other matches come the parameters whose label and one such option have every word, each
        with ``matched_option``, the first such option as {value, label}; pass its ``value`` to
        project_set_parameter to choose it. Read-only parameters are not found this way.
        ``modified_only`` keeps only the parameters whose value
        differs from their default (those the parameter view marks as changed). ``compact`` gives
        each item only ref_id, label and value (plus value_label for an enum, value_text for a
        time, and suffix).
        ``include_hidden`` also lists the parameters the current configuration hides (a switch
        further up selects another branch), each once with ``visible: false``, its saved
        value (which it has again once shown) and its ``section`` ("Tab > Block > …", where it
        appears once shown); visible items then carry ``visible: true``. Use it with ``search`` to find a setting that is not shown yet, then
        project_plan_parameter for the edits that show it. Parameters no user ever sees are not
        listed. A hidden parameter has no place in the tree yet, so ``include_hidden`` does not
        combine with ``subtree_id``; its ``section`` tells where it appears.
        ``parameter_ref_ids`` keeps only the parameters with these ref_ids.

        With ``node_ids`` / ``device_addresses`` the same filters apply to every device, e.g.
        ``search`` to compare one setting everywhere; devices with the same application have the
        same ref_ids. ``subtree_id`` is for a single device only. Each item then also has its
        ``node_id``, and the result ``devices``, complete in every part: each device once, as
        {node_id, individual_address, name, count}, ``count`` being its matching parameters (0:
        the device shows none). A device that cannot be read has ``error`` instead of
        ``count``, and the others are read all the same.

        On an MDT Glass Push Button II Smart or Push Button Smart 55, each function name text
        also has ``display``: {display, field ("half": a single button's tile; "full" on the
        Glass Push Button, "line" on the Smart 55: a button pair's whole width), field_width,
        width, status, fits, over, margin, unit, unknown, chars, max_chars (null: no character
        limit)}. The display cuts a text at its width, not its length, and the Smart 55 also
        after max_chars characters. The widths were measured on one device, so they are
        estimates: ``status`` is "fits", "tight" (within ``margin`` of the field's width, either
        way: it may be cut off) or "too_wide" (clearly wider, or more characters than the field
        shows); ``fits`` is true only for "fits". Nothing is refused: a too wide text can be set
        and programmed. ``over`` is how much wider than the field the text is (cut off half on
        each side); ``unknown`` names the characters without a measured width (counted as the
        widest). The texts are found by parameter id, for the application versions and the
        devices (by order number) the widths were measured for; a Push Button Smart 60/63 or
        Smart 86, whose displays were not measured, has no ``display``. mdt_display_text_width measures any other text.

        Pass an item's ``ref_id`` to project_set_parameter as its ``parameter_ref_id`` argument."""

        if include_hidden and subtree_id is not None:
            raise ToolError(
                "include_hidden lists the whole device; pass it without subtree_id and use "
                "search, each hidden parameter carries its section"
            )
        several = node_ids is not None or device_addresses is not None
        if several and not (node_id is None and device_address is None):
            raise ToolError(
                "pass one device (node_id or device_address) or several (node_ids and/or "
                "device_addresses), not both"
            )
        if several and subtree_id is not None:
            raise ToolError(
                "subtree_id belongs to one device; pass it without node_ids"
            )
        check_part(offset, limit)
        words = search_words(search or "")
        wanted = None if parameter_ref_ids is None else set(parameter_ref_ids)

        def _rows(device: Device) -> list[dict[str, Any]]:
            roots: list[Any] = list(device.get_ui())
            if subtree_id is not None:
                roots = [_scoped_subtree(device, roots, subtree_id, tree_token)]
            rows = [
                {
                    **(
                        _compact_parameter_dict(p)
                        if compact
                        else parameter_dict(p, include_choices=False)
                    ),
                    **extra,
                }
                for p in _collect_ui_parameters(roots)
                if (not modified_only or is_changed(p))
                and (extra := _search_parameter(p, words, search_options)) is not None
            ]
            displays = display_text_dicts(device, list(device.get_ui()))
            for row in rows:
                if (display := displays.get(row["ref_id"])) is not None:
                    row["display"] = display
            if include_hidden:
                for row in rows:
                    row["visible"] = True
                rows += hidden_parameter_rows(
                    device,
                    compact,
                    modified_only=modified_only,
                    words=words,
                    search_options=search_options,
                )
            if search_options:
                rows.sort(key=lambda row: "matched_option" in row)
            if wanted is not None:
                rows = [row for row in rows if row["ref_id"] in wanted]
            return rows

        if not several:
            rows = ctx.run_locked(
                lambda: _rows(_require_device(node_id, device_address))
            )
            return list_part(rows, offset, limit, lambda row: row)

        require_project(ctx)
        session = ctx.run_locked(lambda: project.download_generation)
        rows: list[dict[str, Any]] = []
        devices: dict[Any, dict[str, Any]] = {}

        def _add(given: dict[str, Any]) -> None:
            if project.download_generation != session:
                raise ToolError(
                    "the project was closed or another one opened meanwhile"
                )
            try:
                device = require_device(project, **given, include_unloaded=True)
            except ToolError as exc:
                devices[tuple(given.items())] = {**given, "error": str(exc)}
                return
            if device.node_id in devices:
                return
            entry = devices[device.node_id] = {
                "node_id": device.node_id,
                "individual_address": device.individual_address or None,
                "name": device.name,
            }
            if isinstance(device, UnloadedDevice):
                entry["error"] = "the product data of the device is missing or damaged"
                return
            try:
                found = _rows(device)
            except Exception as exc:
                # Its application is only loaded now, which fails with damaged product data.
                ctx.log.warning(
                    "parameters not read", device=device.node_id, error=repr(exc)
                )
                entry["error"] = f"its parameters cannot be read: {exc}"
                return
            entry["count"] = len(found)
            rows.extend({"node_id": device.node_id, **row} for row in found)

        # Each on its own, so that the window stays usable while many are read.
        for given in (
            *({"node_id": n} for n in node_ids or ()),
            *({"device_address": a} for a in device_addresses or ()),
        ):
            ctx.run_locked(functools.partial(_add, given))
        return {
            **list_part(rows, offset, limit, lambda row: row),
            "devices": list(devices.values()),
        }

    @tool("read")
    def project_parameter_tree(
        node_id: int | None = None,
        device_address: str | None = None,
        outline: bool = False,
        subtree_id: str | None = None,
        tree_token: str | None = None,
        search: str | None = None,
        search_options: bool = False,
    ) -> dict[str, Any]:
        """Read a device's nested parameter UI. Identify the device by ``node_id`` OR
        ``device_address`` (an individual address like "1.0.30"); pass exactly one. Group
        headings distinguish repeated labels for different channels, buttons or display levels.

        ``search`` filters the tree like the search field of the parameter view (case-insensitive,
        each word anywhere, in any order): it keeps the parameters that have every word in their
        label or shown value (an enum's value_label) or in the headings above them, the buttons
        likewise by their text, with the tabs/blocks leading to them, and a tab or block whose
        headings have every word with all its content. Every match so comes with its section (e.g.
        which channel's "Function" it is) and the section ids for a scoped read. Combine it with ``subtree_id`` to search one
        section; not with ``outline``. A search that matches nothing returns no items.
        ``search_options`` also finds parameters by an option they offer but that is not chosen,
        in their place in the tree, each with ``matched_option`` {value, label} (see
        project_list_parameters).
        Returns {items, count, outline, tree_token}; count is the number of top-level nodes. Node
        fields depend on kind:
        - "tab"/"block": {kind, id, name, children, ref?}, with children using the same node shapes.
          ``id`` is a UNIQUE index path (pass it verbatim as ``subtree_id``); ``ref`` is the raw
          module/block id, which REPEATS across module instances and must not be used to address one.
        - "parameter": {kind, ref_id, label, value, default_value, access, widget, value_text?,
          suffix?} (see project_list_parameters).
        - "button": {kind, id, text, online, read_only}; press one with project_press_button
          (``online`` null: its handler only edits parameters, else it also talks to the device
          on the bus).
        - "comobject": {kind, ref_id, number, name}, a group object at its place in the tree.
        Other nodes contain only kind.
        To stay compact, an enum ``widget`` here carries only ``choice_count`` (plus ``value_label``
        for the current value), NOT the full choice list — call project_get_parameter for one
        parameter's complete ``choices``.

        The response also carries ``outline`` (bool). On a LARGE device a plain call
        (no ``outline``/``subtree_id``) returns the outline automatically instead of a huge tree —
        then ``outline`` is true and ``parameter_count`` gives the full size. To avoid pulling a big
        tree whole:
        - ``outline=True`` returns ONLY the container skeleton — each tab/block as
          {kind, id, name, parameter_count, com_object_count, children} with no parameter/com-object
          leaves. Read this to see the structure and pick a section.
        - ``subtree_id="<id>"`` returns only that one tab/block's subtree (optionally also with
          ``outline=True``). Scoped reads REQUIRE ``tree_token`` from the SAME read the id came
          from — a path can keep existing after a structural change but point to a different
          container, and the token detects that. A stale token raises; re-read without the subtree
          to get a fresh one. ``search`` (above) finds parameters with their sections.
        - ``tree_token`` is a short fingerprint of the device's current structure. Pass it back to
          any scoped read/mutation (``subtree_id``, project_resolve_parameter, batch set_parameter)
          to prove the structure has not changed since the id was obtained. A value edit keeps it
          unless the edit shows or hides parameters or blocks; project_set_parameter returns the
          current one, so compare instead of re-reading.

        Pass a parameter's ref_id as parameter_ref_id to project_get_parameter/project_set_parameter.
        This reads project configuration."""

        words = search_words(search or "")
        if words and outline:
            raise ToolError(
                "search returns the matching nodes; pass it without outline"
            )

        def _read() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            roots: list[Any] = list(device.get_ui())
            current_token = _tree_fingerprint(device.node_id, roots)
            if subtree_id is not None:
                found = _scoped_subtree(device, roots, subtree_id, tree_token)
                scoped: list[tuple[str, Any]] = [(subtree_id, found)]
            else:
                scoped = [
                    (str(i), n) for i, n in enumerate(roots) if not hidden_block(n)
                ]
            if words:
                rows = [
                    d
                    for p, n in scoped
                    if (d := _search_node(n, words, p, search_options=search_options))
                    is not None
                ]
                return {
                    "items": rows,
                    "count": len(rows),
                    "outline": False,
                    "tree_token": current_token,
                }
            use_outline = outline
            total: int | None = None
            # A plain call on a large device falls back to the outline so one read is never huge.
            if not outline and subtree_id is None:
                total = sum(_count_leaves(n)[0] for _, n in scoped)
                if total > _TREE_AUTO_OUTLINE_PARAMS:
                    use_outline = True
            if use_outline:
                rows = [d for p, n in scoped if (d := _outline_node(n, p)) is not None]
            else:
                rows = [_ui_node(n, False, p) for p, n in scoped]
            env: dict[str, Any] = {
                "items": rows,
                "count": len(rows),
                "outline": use_outline,
                "tree_token": current_token,
            }
            if use_outline and not outline and total is not None:
                env["parameter_count"] = total
            return env

        return ctx.run_locked(_read)

    @tool("read")
    def project_get_parameter(
        parameter_ref_id: str,
        node_id: int | None = None,
        device_address: str | None = None,
        choice_search: str | None = None,
    ) -> dict[str, Any]:
        """Read a project application parameter. Identify the device by ``node_id`` OR
        ``device_address`` (an individual address like "1.0.30"); pass exactly one. Pass ref_id from
        project_list_parameters or project_parameter_tree as parameter_ref_id.
        Returns {ref_id, label, value, default_value, access, widget}; for an enum, widget includes
        the full ``choices`` (value/label/id) — the allowed values for project_set_parameter.
        A time has ``value_text`` and its widget ``unit`` and ``format``, a field with a unit
        behind it ``suffix``, as in project_list_parameters.
        ``choice_search`` keeps only the choices whose label contains it (case-insensitive), e.g.
        "garage" in a list of several hundred icons; widget then also carries ``choice_count``,
        the number of all choices. A parameter the current configuration hides comes as
        project_list_parameters(include_hidden=True) lists it, with ``visible`` false, its
        ``section`` and no choices; project_plan_parameter tells how to show it. A function name text of an MDT Glass Push Button II Smart or
        Push Button Smart 55 has ``display`` too, as in project_list_parameters."""

        def _read() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            roots: list[Any] = list(device.get_ui())
            for p in _collect_ui_parameters(roots):
                if p.ref_id == parameter_ref_id:
                    data = parameter_dict(p)
                    if (
                        display := display_text_dicts(device, roots).get(p.ref_id)
                    ) is not None:
                        data["display"] = display
                    widget = data["widget"]
                    if choice_search and "choices" in widget:
                        needle = choice_search.casefold()
                        widget["choice_count"] = len(widget["choices"])
                        widget["choices"] = [
                            c
                            for c in widget["choices"]
                            if needle in str(c["label"]).casefold()
                        ]
                    return data
            for row in hidden_parameter_rows(device, compact=False):
                if row["ref_id"] == parameter_ref_id:
                    return row
            raise ToolError(
                f"no parameter {parameter_ref_id!r} on device {device.node_id}; "
                "call project_list_parameters for valid ref_ids"
            )

        return ctx.run_locked(_read)

    @tool("read")
    def project_plan_parameter(
        parameter_ref_id: str | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
        value: str | None = None,
        value_label: str | None = None,
        targets: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """The edits that show a parameter the current configuration hides, so it can be set, or
        that set several parameters of a device together (``targets``).
        Identify the device by ``node_id`` OR ``device_address`` (an individual address like
        "1.0.30"); pass exactly one. ``parameter_ref_id`` is a ref_id from
        project_list_parameters(include_hidden=True), or one a set was rejected for as not visible.

        A parameter is shown when every switch above it (a choose further up in the tree, often
        several levels: e.g. a slot, then its visualisation, then its function) selects the part
        it sits in. The plan works back from the parameter to those switches, also through
        switches that are hidden themselves and through values the application calculates from
        other parameters, and gives each switch the value that selects the part. Every plan is
        tried on a copy of the device before it is returned, through the same checks a user's
        edit takes, so applying it shows the parameter; the device itself is not changed.
        With ``value`` (or ``value_label``, an enum choice's text) the plan ends with setting the
        parameter, and the value is checked too.

        To configure several parameters, e.g. a whole push-button, pass ``targets`` instead of
        parameter_ref_id, value and value_label: a list of {parameter_ref_id | parameter_id,
        value | value_label}, shown or hidden ones, in any order. One without a value is only
        shown. parameter_id (the ref_id without its trailing "_R-…") is for a parameter another
        target may show under another ref, e.g. a time whose base changes. One plan reaches them
        all: a switch that is a target itself gets the value asked for, any other one a value
        that shows them all. When there is none, the error names the targets that cannot be
        reached, or why they exclude each other.

        Returns {node_id, parameter_ref_id, label, steps, operations, also_shown, also_hidden},
        with ``targets`` a list ``targets`` of {parameter_ref_id, label} instead of those two:
        ``steps`` in order, each {parameter_ref_id, label, section, value, value_label?,
        current_value}; ``operations`` the same edits as project_batch operations
        ({op: "set_parameter", params: {node_id, parameter_ref_id, value}}) — pass them to
        project_batch unchanged, with one_undo_step=true, to apply the plan as one undo step;
        its results tell the links it dropped (lost_links). ``also_shown`` / ``also_hidden``
        how many other parameters the plan shows or hides. Only edits that are needed are
        in the plan: a parameter that is shown and has the value asked for gets none, unless
        another edit of the plan changes it. No steps (and no operations) means nothing has to be
        done. A parameter no plan shows raises with the reason: it is never shown to users,
        a switch on its way is set by the application, or no value selects its part. The search
        is stopped after 5 seconds: with an error that says so, plan fewer targets at a time."""
        if (parameter_ref_id is None) == (targets is None):
            raise ToolError("pass exactly one of parameter_ref_id or targets")
        if targets is not None and not (value is None and value_label is None):
            raise ToolError("pass the value of each target in targets")
        if targets is not None and not targets:
            raise ToolError("targets is empty")
        wanted = targets or [
            {
                "parameter_ref_id": parameter_ref_id,
                "value": value,
                "value_label": value_label,
            }
        ]

        def _plan() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            if parameters_in_plugin(device):
                raise ToolError(PLUGIN_PARAMETERS_ERROR.format(node_id=device.node_id))
            known = _plannable_parameters(device)
            goals = [_goal(device, target, known) for target in wanted]
            plan = activation_plan(device, goals)
            ui = device.dynamic_ui
            nid = device.node_id
            steps: list[dict[str, Any]] = []
            for step in plan.steps:
                row: dict[str, Any] = {
                    "parameter_ref_id": step.ref_id,
                    "label": step.label,
                    "section": " > ".join(step.sections),
                    "value": step.value,
                }
                if step.value_label is not None:
                    row["value_label"] = step.value_label
                current = ui.kept_value(step.ref_id) if ui else None
                row["current_value"] = (
                    step.parameter.default_value if current is None else current
                )
                steps.append(row)
            planned = [
                {
                    "parameter_ref_id": ref_id,
                    # Another target may only make it, e.g. the number of channels.
                    "label": known[ref_id].label if ref_id in known else label,
                }
                for ref_id, label in zip(plan.targets, plan.labels, strict=True)
            ]
            return {
                "node_id": nid,
                **(planned[0] if targets is None else {"targets": planned}),
                "steps": steps,
                "operations": [
                    {
                        "op": "set_parameter",
                        "params": {
                            "node_id": nid,
                            "parameter_ref_id": step.ref_id,
                            "value": step.value,
                        },
                    }
                    for step in plan.steps
                ],
                "also_shown": len(plan.shown),
                "also_hidden": len(plan.hidden),
            }

        return ctx.run_locked(_plan)

    def _plannable_parameters(device: Device) -> dict[str, UiParameter]:
        """The parameters of ``device`` by ref id: as shown, else as they appear once shown."""
        known = {p.ref_id: p for p in _collect_ui_parameters(device.get_ui())}
        ui = device.dynamic_ui
        for placement in ui.explore_parameters() if ui is not None else []:
            known.setdefault(placement.parameter.ref_id, placement.parameter)
        return known

    def _goal(
        device: Device, target: dict[str, Any], known: Mapping[str, UiParameter]
    ) -> Goal:
        """What an entry of project_plan_parameter's ``targets`` asks for."""
        from xknxeditor.prod.parser_v2.activation import Goal

        given = {key: item for key, item in target.items() if item is not None}
        names = ("parameter_ref_id", "parameter_id")
        if unknown := given.keys() - {*names, "value", "value_label"}:
            raise ToolError(
                f"unknown keys in a target: {', '.join(sorted(unknown))}; it takes "
                "parameter_ref_id or parameter_id, and value or value_label"
            )
        if sum(name in given for name in names) != 1:
            raise ToolError(
                "a target needs exactly one of parameter_ref_id or parameter_id"
            )
        if "value" in given and "value_label" in given:
            raise ToolError("pass a target's value or its value_label, not both")
        if "parameter_id" in given:
            name = str(given["parameter_id"])
            refs = tuple(ref for ref in known if _parameter_of(ref) == name)
        else:
            name = str(given["parameter_ref_id"])
            refs = (name,)
        if not refs:
            raise ToolError(f"no parameter {name!r} on device {device.node_id}")
        wanted = given.get("value")
        if isinstance(wanted, bool):
            wanted = int(wanted)  # a checkbox has 1 and 0
        if "value_label" in given:
            parameter = known.get(refs[0])
            if parameter is None:
                raise ToolError(f"no parameter {name!r} on device {device.node_id}")
            try:
                wanted = _resolve_enum_value(
                    parameter.widget, str(given["value_label"]), parameter.label
                )
            except ValueError as exc:
                raise ToolError(f"{name}: {exc}") from exc
        return Goal(refs, None if wanted is None else str(wanted))

    @tool("read")
    def project_resolve_parameter(
        label: str,
        node_id: int | None = None,
        device_address: str | None = None,
        subtree_id: str | None = None,
        value_label: str | None = None,
        tree_token: str | None = None,
    ) -> dict[str, Any]:
        """Resolve a parameter by its human ``label`` to the ``ref_id`` that project_set_parameter
        needs, so a caller can avoid the long XML ref ids. Identify the device by ``node_id`` OR
        ``device_address`` (an individual address like "1.0.30"); pass exactly one.

        ``label`` is matched EXACTLY (case-insensitive) among the device's currently ACTIVE
        parameters, within a scope. Labels are NOT unique (a device repeats a label per channel), so:
        - pass ``subtree_id`` (a container ``id`` from project_parameter_tree(outline=True)) to scope
          the match to one channel/block — strongly recommended on a large device;
        - a label that matches several parameters raises with the candidate ref_ids (narrow the
          scope); a label that matches none raises too. It never guesses.
        With ``value_label`` (an enum choice's text) the result also carries ``resolved_value``, the
        raw value to pass to project_set_parameter.

        A scoped call (with ``subtree_id``) REQUIRES ``tree_token`` from the SAME
        project_parameter_tree response the id came from. A path can keep existing after a
        structural change but point to a different container, which would silently retarget the
        write; the token guards against that. A stale token raises; re-read the tree to refresh.

        Returns {ref_id, label, value, access, value_text?, suffix?, resolved_value?} (value_text
        and suffix as in project_list_parameters). This resolves only — pass ``ref_id`` (and ``resolved_value``) to project_set_parameter to change it."""

        def _read() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            return resolve_in_scope(
                list(device.get_ui()),
                subtree_id,
                label,
                value_label,
                node_id=device.node_id,
                tree_token=tree_token,
            )

        return ctx.run_locked(_read)

    @tool("read")
    def project_list_group_addresses(
        name_contains: str | None = None,
        group_address_ids: list[int] | None = None,
        group_addresses: list[str] | None = None,
        group_range_id: int | None = None,
        group_range: str | None = None,
        dpt: str | None = None,
        compact: bool = False,
        without_link: bool = False,
        offset: int = 0,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """List project group addresses, optionally filtering names by a case-insensitive substring.
        Read a long list in parts with ``offset`` and ``limit`` (e.g. 100 at a time): ``total``
        counts all addresses that match the filters, ``count`` those returned. An edit between two
        parts can move entries.
        Returns {items, count, total}; each item has {id, address, name, datapoint_type, description,
        data_secure, security, security_forced_by, central}: data_secure whether it is secured
        now, security its own mode (Auto, On or Off), security_forced_by the main or middle group
        that overrides it ({group_range_id, name, mode}, null for none), central whether it is
        marked central. written_by_another_program is its own mark and
        written_by_another_program_from the main or middle group that marks it so
        ({group_range_id, name}, null for none); either gives it a value source in
        project_health. Pass ``id`` as group_address_id to project tools. ``address`` is formatted in the
        project's style; monitor tools accept a group-address string and normalize it (to ThreeLevel)
        internally.
        ``group_address_ids`` and/or ``group_addresses`` (printed addresses like "0/7/4") list
        only those; the result then also carries ``not_found``, the requested ids and addresses
        the project does not have (empty when all exist), complete in every part. ``group_range_id`` (an id from
        project_list_group_ranges) OR ``group_range`` (its printed address, e.g. "0" for a main
        group or "0/7" for a middle group; "0/7/*" works as well) keeps the addresses in that main
        or middle group, its middle groups included. ``dpt`` keeps the addresses of that datapoint
        type, as a dotted code ("16.001") or a token ("DPST-16-1"); a main type alone ("16" or
        "DPT-16") also matches its subtypes, and "none" keeps the addresses without a type.
        ``without_link`` keeps only the addresses no group object is linked with, and gives each
        item ``used_by``: what else uses it, [{kind, name}] (empty for nothing known). kind is
        an integration's name (e.g. "home_assistant", with an empty ``name``), "tunnel" (a tunnel
        or USB port of the device ``name``), "function" (a building function, ``name`` with its room) or
        "another_program" (marked as written by another program, ``name`` the group marked, "" for
        the address itself). Ask the user before you remove one that has any.
        Filters combine. ``compact`` gives each item only id, address, name and datapoint_type
        (and used_by with without_link)."""

        check_part(offset, limit)
        if group_range_id is not None and group_range is not None:
            raise ToolError("pass group_range_id or group_range, not both")
        printed_range = (group_range or "").strip().removesuffix("/*")
        wanted_dpt = _dpt_filter(dpt)

        def _find_ranges(nodes: list[Any]) -> list[Any]:
            found: list[Any] = []
            for r in nodes:
                if (
                    r.id == group_range_id
                    if group_range is None
                    else r.address == printed_range
                ):
                    found.append(r)
                else:
                    found += _find_ranges(r.children)
            return found

        def _range_ids(r: Any) -> set[int]:
            """The group addresses of the range ``r`` and of the ranges below it."""
            ids = {g.id for g in r.group_addresses}
            for child in r.children:
                ids |= _range_ids(child)
            return ids

        listed = group_address_ids is not None or group_addresses is not None

        def _read() -> dict[str, Any]:
            needle = (name_contains or "").lower()
            every = project.group_addresses
            rows = [g for g in every if not needle or needle in g.name.lower()]
            if group_range_id is not None or group_range is not None:
                found = _find_ranges(project.get_group_range_tree())
                if not found:
                    raise ToolError(
                        f"no group range with id {group_range_id}; call "
                        "project_list_group_ranges for valid ids"
                        if group_range is None
                        else f"no main or middle group {group_range!r}; call "
                        "project_list_group_ranges for the project's groups"
                    )
                in_range = set[int]().union(*(_range_ids(r) for r in found))
                rows = [g for g in rows if g.id in in_range]
            if wanted_dpt is not None:
                rows = [g for g in rows if _dpt_matches(g.datapoint_type, wanted_dpt)]
            if without_link:
                unlinked = project.group_addresses_without_link()
                rows = [g for g in rows if g.id in unlinked]
            not_found: list[int | str] = []
            if listed:
                ids = set(group_address_ids or ())
                printed = set(group_addresses or ())
                known_ids = {g.id for g in every}
                known_addresses = {g.address for g in every}
                not_found = [i for i in group_address_ids or () if i not in known_ids]
                not_found += [
                    a for a in group_addresses or () if a not in known_addresses
                ]
                rows = [g for g in rows if g.id in ids or g.address in printed]
            uses: Mapping[int, tuple[GroupAddressUse, ...]] = (
                project.group_address_uses() if without_link else {}
            )

            def _entry(g: Any) -> dict[str, Any]:
                item = _ga_dict(g)
                if compact:
                    keys = ("id", "address", "name", "datapoint_type")
                    item = {k: item[k] for k in keys}
                if without_link:
                    item["used_by"] = [use._asdict() for use in uses.get(g.id, ())]
                return item

            result = list_part(rows, offset, limit, _entry)
            if listed:
                result["not_found"] = not_found
            return result

        return ctx.run_locked(_read)

    @tool("read")
    def project_get_group_address(
        group_address_id: int | None = None, group_address: str | None = None
    ) -> dict[str, Any]:
        """Read a project group address. Identify it by ``group_address_id`` (id from
        project_list_group_addresses) OR ``group_address`` (a printed address like "10/1/2" in the
        project's style); pass exactly one. Returns the fields project_list_group_addresses
        lists."""

        def _read() -> dict[str, Any]:
            ga_id = _require_group_address_id(group_address_id, group_address)
            g = project.get_group_address(ga_id)
            if g is None:
                raise ToolError(f"no group address with id {ga_id}")
            return _ga_dict(g)

        return ctx.run_locked(_read)

    @tool("read")
    def project_next_free_group_address(
        start_address: str | None = None, count: int | None = None
    ) -> dict[str, Any]:
        """Return {address} for the next unused project group address, formatted per project_info's
        group_address_style. This does not reserve it or check the bus. Pass address to
        project_create_group_address to create it.

        ``start_address`` (a printed address in the project's style, like "1/1/0") looks from there
        on instead of from the first address. ``count`` finds that many free addresses in a row, as
        Find Free Range in the Mass Linker does: address is the first of them and last_address, only
        returned with count, the last one. They are all in one middle group (three levels) or one
        main group (two levels); in the free style they only follow each other. When the group of
        start_address has no such gap, the next group with one is taken, so compare address with
        start_address if the group matters; it may be a group the project does not have yet. Fails
        when there is none up to the last address, and for a count larger than a group (256
        addresses with three levels, 2048 with two)."""
        require_project(ctx)

        def _read() -> dict[str, Any]:
            try:
                address = project.next_free_group_address(
                    start_address, 1 if count is None else count
                )
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            if address is None:
                raise ToolError("no free group address available")
            result = {"address": address}
            if count is not None:
                style = project.group_address_style
                last = parse_ga(address, style) + count - 1
                result["last_address"] = format_ga(last, style)
            return result

        return ctx.run_locked(_read)

    @tool("read")
    def project_get_ga_assignments(
        group_address_id: int | None = None, group_address: str | None = None
    ) -> dict[str, Any]:
        """Read a group address's project com-object links. Identify it by ``group_address_id`` (id
        from project_list_group_addresses) OR ``group_address`` (a printed address like "10/1/2" in
        the project's style); pass exactly one. Returns {items, count}; each item has
        {id, com_object_db_id, group_address_id, is_sending, node_id, individual_address,
        com_object_ref_id, com_object_number, com_object_name, flags, locked_flags, direction}. Device/object
        details are null when unresolved. locked_flags names the flags the product locks, whose
        change is refused. direction is "input" (receives), "output" (sends), "input_output" or
        "none", by the object's flags alone. is_sending marks the group address an object would send on: it only
        sends with the communication and transmit flags, and only takes a value with
        communication and write or update.
        Pass id as assignment_id to project_unlink_com_object, or use node_id with com_object_ref_id
        for object tools. This reads project links without checking the bus."""

        def _read() -> list[dict[str, Any]]:
            ga_id = _require_group_address_id(group_address_id, group_address)
            # map com-object db_id -> (device, com-object) so each assignment can name its owner
            owner: dict[int, tuple[Device, ComObject]] = {}
            for dev in project.devices:
                for co in dev.get_visible_com_objects():
                    if co.db_id is not None:
                        owner[co.db_id] = (dev, co)
            result: list[dict[str, Any]] = []
            for a in project.get_assignments_for_ga(ga_id):
                dev_co = owner.get(a.com_object_id)
                dev, co = dev_co if dev_co else (None, None)
                result.append(
                    {
                        "id": a.id,
                        "com_object_db_id": a.com_object_id,
                        "group_address_id": a.group_address_id,
                        "is_sending": a.is_sending,
                        "node_id": dev.node_id if dev else None,
                        "individual_address": dev.individual_address if dev else None,
                        "com_object_ref_id": co.id if co else None,
                        "com_object_number": co.number if co else None,
                        "com_object_name": com_object_display_name(co) if co else None,
                        "flags": _flags_dict(co) if co else None,
                        "locked_flags": locked_flags(co) if co else None,
                        "direction": object_direction(co.flags).value if co else None,
                    }
                )
            return result

        return _items(ctx.run_locked(_read))

    @tool("read")
    def project_get_group_address_security(
        group_address_id: int | None = None, group_address: str | None = None
    ) -> dict[str, Any]:
        """Explain why a group address is secured (KNX Data Secure) or in the clear. Identify it
        by ``group_address_id`` (id from project_list_group_addresses) OR ``group_address`` (a
        printed address like "10/1/2" in the project's style); pass exactly one.

        In "Auto" mode the security is decided per security domain: a coupler used as Security
        Proxy, or a line whose coupler is not in the project, starts a domain of its own. In a
        domain the address is in the clear when a device commissioned in the clear or a bus
        interface without security is linked to it there, else secured.

        Returns {id, address, security (its own mode: "Auto", "On", "Off"), effective_security
        (the mode that counts, maybe forced by a group), forced_by (that group's id or null),
        secured (secured in at least one domain), state ("secure": secured in every domain it
        takes part in, "plain": in none, "mixed": in some, "none": in no domain at all; the
        editor's connection sends secured on "secure" ones and on "mixed" ones secured in the
        domain of its own line), contradiction (its links contradict each other: decided as if
        the project had one domain), domains, group_objects, bus_interfaces}. Each domain is {index, above (the
        domain above it or null), segments [{line like "1.1", segment (0: the line's main
        segment)}], security_proxy (the individual address of the coupler feeding it or null),
        state ("secured" or "plain")}; only the domains the address takes part in are listed.
        Each group object is {com_object_db_id, com_object_name, node_id, individual_address,
        sending, device_secure (the device is commissioned securely), domain}; each bus
        interface it is assigned to is {node_id, individual_address (of its device), secure,
        domain}. This reads the project without checking the bus."""

        def _read() -> dict[str, Any]:
            ga_id = _require_group_address_id(group_address_id, group_address)
            g = project.get_group_address(ga_id)
            if g is None:
                raise ToolError(f"no group address with id {ga_id}")
            report = project.group_address_security(ga_id)
            names: dict[int, str] = {}
            for dev in project.devices:
                for co in dev.get_visible_com_objects():
                    if co.db_id is not None:
                        names[co.db_id] = com_object_display_name(co)
            return {
                "id": g.id,
                "address": g.address,
                **{k: v for k, v in report.items() if k not in _SECURITY_LINKS},
                "group_objects": [
                    {
                        "com_object_db_id": link["com_object_id"],
                        "com_object_name": names.get(link["com_object_id"]),
                        "node_id": link["device_id"],
                        "individual_address": link["device_address"],
                        "sending": link["sending"],
                        "device_secure": link["device_secure"],
                        "domain": link["domain"],
                    }
                    for link in report["group_objects"]
                ],
                "bus_interfaces": [
                    {
                        "node_id": link["device_id"],
                        "individual_address": link["device_address"],
                        "secure": link["secure"],
                        "domain": link["domain"],
                    }
                    for link in report["bus_interfaces"]
                ],
            }

        return ctx.run_locked(_read)

    @tool("read")
    def project_topology() -> dict[str, Any]:
        """Read the project topology. Returns {items, count}; each area item has
        {id, area_number, name, description, lines}, and each line has {id, line_number, name,
        description, medium, domain_address?, main_segment_id, segments}: medium is TP, PL, RF,
        IP or IoT (its main segment's), segments its sub-segments [{id, number, name, medium,
        domain_address?}]. count counts areas.
        Pass an area's id as area_id and a line's id as line_id to topology tools; these IDs differ
        from the area/line numbers used in individual addresses."""

        def _read() -> list[dict[str, Any]]:
            return [
                {
                    "id": area.id,
                    "area_number": area.area_number,
                    "name": area.name,
                    "description": area.description,
                    "lines": [_line_entry(ln) for ln in project.get_lines(area.id)],
                }
                for area in project.get_areas()
            ]

        return _items(ctx.run_locked(_read))

    @tool("read")
    def project_spaces() -> dict[str, Any]:
        """Read the building/location tree (building -> floor -> room), each with its placed devices
        and functions. Use this to find a room's devices when device names are empty — the space names
        carry the location. Sibling spaces use natural name order, ignoring case and folding
        common Latin accents (e.g. ä/é/ñ/ø/ł to a/e/n/o/l, æ/œ to ae/oe).
        Devices use individual-address order, unaddressed devices last.
        Returns {items, count, unassigned_devices}; count counts top-level nodes.
        Each space has {id, name, space_type, number, usage_text, description, devices, functions,
        children}; a device has {node_id, name, individual_address, description, product_name,
        manufacturer_name} (pass node_id to device tools). unassigned_devices lists devices placed in
        no space, also those on no line. Pass a space's id as project_set_device_space's space_id.
        Each of a function's group_addresses has the chosen or imported ``role`` ("" for none) and
        ``effective_role``, the one an export writes: the same, or one derived from the function's
        type (project_set_function_group_address_role changes it)."""

        def _read() -> dict[str, Any]:
            spaces = [_space_dict(s) for s in project.get_space_tree()]
            unassigned = [
                _space_device_dict(d) for d in project.get_unassigned_devices()
            ]
            return {
                "items": spaces,
                "count": len(spaces),
                "unassigned_devices": unassigned,
            }

        return ctx.run_locked(_read)

    @tool("write", edits_project=True)
    def project_set_device_space(
        node_id: int | None = None,
        device_address: str | None = None,
        space_id: int | None = None,
    ) -> dict[str, Any]:
        """Place a device in a room/space, or remove it from any space with space_id=null. Use a
        space ``id`` from project_spaces: a Stairway, Room, Corridor or DistributionBoard (the
        other types hold no devices). Identify the device by ``node_id`` OR ``device_address``
        (an individual address like "1.0.30"), pass exactly one. Undoable project edit. Also
        takes a device whose product data is missing. Returns {node_id, space_id}."""
        require_project(ctx)

        return ctx.run_locked(
            lambda: set_device_space(project, node_id, device_address, space_id)
        )

    @tool("read")
    def project_compare_devices(
        node_id_a: int | None = None,
        node_id_b: int | None = None,
        device_address_a: str | None = None,
        device_address_b: str | None = None,
        only_differences: bool = True,
    ) -> dict[str, Any]:
        """Compare two devices across header, parameters and com-objects. Identify device a by
        ``node_id_a`` OR ``device_address_a`` (an individual address like "1.0.30"), device b by
        ``node_id_b`` OR ``device_address_b``; one of each pair. Items are keyed so two instances of the SAME application line up (parameters by
        application-relative ref, com-objects by object number). Returns {node_id_a, node_id_b,
        difference_count, header, parameters, com_objects}; each section is a list of rows
        {key, label, kind, a, b} where kind is added|removed|changed|same and a/b are the values on
        each device (\"\" when the item is absent there). Parameter rows have the stored values in
        a/b, which alone tell whether they differ (decimal numbers as numbers), and in
        a_text/b_text what the window shows for them: the text of an option, a time or date in its
        format, On or Off for a checkbox, each with the unit after the field; different values with
        the same text have the stored value in parentheses after it. Com-object rows additionally carry
        a_links/b_links: the group addresses each device links as [{address, sending}] (sending
        first). This lets a caller tell a structural difference (object linked on one side only, or
        different flags/DPT) from a mere room-mapped GA difference (same structure, both linked
        sending, only the address differs). In their a/b text a group address the object sends on
        is followed by the letter of the Transmit flag. With only_differences=true (default) the 'same' rows are
        omitted to keep the result small."""
        from xknxeditor.app.plugins.project.device_diff import (
            diff_devices,
            snapshot_device,
        )

        require_project(ctx)
        for side, nid, address in (
            ("a", node_id_a, device_address_a),
            ("b", node_id_b, device_address_b),
        ):
            if (nid is None) == (address is None):
                raise ToolError(
                    f"pass exactly one of node_id_{side} or device_address_{side}"
                )

        def _rows(rows: list[Any]) -> list[dict[str, Any]]:
            return [
                {"key": r.key, "label": r.label, "kind": r.kind, "a": r.a, "b": r.b}
                for r in rows
                if not only_differences or r.kind != "same"
            ]

        def _parameter_rows(rows: list[Any]) -> list[dict[str, Any]]:
            return [
                {
                    "key": r.key,
                    "label": r.label,
                    "kind": r.kind,
                    "a": r.stored[0],
                    "b": r.stored[1],
                    "a_text": r.a,
                    "b_text": r.b,
                }
                for r in rows
                if not only_differences or r.kind != "same"
            ]

        def _links(cell: Any) -> list[dict[str, Any]]:
            links = cell.links if cell is not None else ()
            return [{"address": addr, "sending": sending} for addr, sending in links]

        def _co_rows(rows: list[Any], snap_a: Any, snap_b: Any) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for r in rows:
                if only_differences and r.kind == "same":
                    continue
                out.append(
                    {
                        "key": r.key,
                        "label": r.label,
                        "kind": r.kind,
                        "a": r.a,
                        "b": r.b,
                        "a_links": _links(snap_a.com_objects.get(r.key)),
                        "b_links": _links(snap_b.com_objects.get(r.key)),
                    }
                )
            return out

        def _compare() -> dict[str, Any]:
            dev_a = _require_device(node_id_a, device_address_a)
            dev_b = _require_device(node_id_b, device_address_b)

            def get_links(db_id: int) -> list[tuple[int, bool]]:
                return [
                    (a.group_address_id, a.is_sending)
                    for a in project.get_links_for_com_object(db_id)
                ]

            def get_address(ga_id: int) -> str:
                ga = project.get_group_address(ga_id)
                return ga.address if ga is not None else ""

            snap_a = snapshot_device(dev_a, get_links, get_address)
            snap_b = snapshot_device(dev_b, get_links, get_address)
            result = diff_devices(snap_a, snap_b)
            return {
                "node_id_a": dev_a.node_id,
                "node_id_b": dev_b.node_id,
                "difference_count": result.difference_count,
                "header": _rows(result.header),
                "parameters": _parameter_rows(result.parameters),
                "com_objects": _co_rows(result.com_objects, snap_a, snap_b),
            }

        return ctx.run_locked(_compare, timeout=_SLOW)

    @tool("write", edits_project=True)
    def project_create_space(
        space_type: str,
        name: Name = "",
        parent_id: int | None = None,
        usage: str = "",
        count: int = 1,
    ) -> dict[str, Any]:
        """Create a building/location space, or ``count`` of them (1 to 100) as the Add dialog
        does. ``space_type`` is one of Building, BuildingPart, Floor, Room, Corridor, Stairway,
        DistributionBoard (shown as "Cabinet"). Without a ``name`` a space gets the editor's
        default name of its type ("New room" in English). ``parent_id`` is a parent space ``id``
        from project_spaces (null = top level). Where a type may go: the top level holds
        Buildings only; a Building or BuildingPart holds BuildingPart, Floor, Stairway, Room and
        Corridor; a Floor holds BuildingPart, Room and Corridor; a Stairway, Room or Corridor
        holds DistributionBoard; a DistributionBoard nothing. Only a Stairway, Room, Corridor or
        DistributionBoard holds devices. A type never changes. A Room can get its ``usage`` (its
        "Use", an id from project_list_space_usages; "" for none); without a ``name`` it is
        named after its use. All of them are one undo step (project_undo). Returns {space_id,
        space_ids, parent_id, space_type, name}: space_id is the first new space, space_ids all
        of them."""
        require_project(ctx)
        return ctx.run_locked(
            lambda: create_space(project, space_type, name, parent_id, usage, count)
        )

    @tool("read")
    def project_list_space_usages() -> dict[str, Any]:
        """The uses a Room can have (its "Use" drop-down): the space usages of the KNX master data.
        Returns {items, count}; each item has {usage, text}: the id for project_set_space_usage
        and project_create_space, and its text in the editor's language, sorted by text."""
        return _items(
            [{"usage": usage, "text": text} for usage, text in usage_options() if usage]
        )

    @tool("write", edits_project=True)
    def project_set_space_usage(space_id: int, usage: str) -> dict[str, Any]:
        """Set the "Use" of a Room (``id`` from project_spaces): an id from
        project_list_space_usages, or "" for none. Undoable project edit. Returns {space_id,
        usage, usage_text}."""
        require_project(ctx)
        if usage and usage not in SPACE_USAGES:
            raise ToolError(f"unknown usage {usage!r}; see project_list_space_usages")

        def _set() -> dict[str, Any]:
            space = project.find_space(space_id)
            if space is None:
                raise ToolError(f"no space with id {space_id}")
            if space.space_type != "Room":
                raise ToolError("only a Room has a use")
            project.set_space_usage(space_id, usage)
            return {
                "space_id": space_id,
                "usage": usage,
                "usage_text": usage_label(usage) if usage else "",
            }

        return ctx.run_locked(_set)

    def _current_line(space_id: int) -> dict[str, Any]:
        if project.find_space(space_id) is None:
            raise ToolError(f"no space with id {space_id}")
        current = project.current_line(space_id)
        if current is None:
            return {
                "space_id": space_id,
                "line_id": None,
                "line": None,
                "set_by_space_id": None,
            }
        line_id, setter = current
        return {
            "space_id": space_id,
            "line_id": line_id,
            "line": dict(project.line_choices()).get(line_id),
            "set_by_space_id": setter.id,
        }

    @tool("read")
    def project_get_current_line(space_id: int) -> dict[str, Any]:
        """The "Current Line" of a space (``id`` from project_spaces): the line a device added to
        the space (project_add_device with space_id) is placed on. It is the space's own, else that
        of the nearest space above it that has one. Returns {space_id, line_id, line,
        set_by_space_id}: ``line`` is the line's address and name ("1.1 Name"),
        ``set_by_space_id`` the space that sets it (``space_id`` itself for its own); all null
        when no space sets one."""
        require_project(ctx)
        return ctx.run_locked(lambda: _current_line(space_id))

    @tool("write", edits_project=True)
    def project_set_current_line(
        space_id: int, line_id: int | None = None
    ) -> dict[str, Any]:
        """Set the "Current Line" of a space (``id`` from project_spaces) to the line ``line_id``
        (a line's id from project_topology), or clear the space's own with null, so it takes the
        one of the spaces above it again. Undoable project edit. Returns the same as
        project_get_current_line."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            if project.find_space(space_id) is None:
                raise ToolError(f"no space with id {space_id}")
            if line_id is not None and line_id not in dict(project.line_choices()):
                raise ToolError(f"no line with id {line_id}; see project_topology")
            project.set_space_default_line(space_id, line_id)
            return _current_line(space_id)

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_rename_space(space_id: int, name: Name) -> dict[str, Any]:
        """Rename a space (``id`` from project_spaces). Undoable project edit. Returns
        {space_id, name}."""
        require_project(ctx)

        return ctx.run_locked(lambda: rename_space(project, space_id, name))

    @tool("write", edits_project=True)
    def project_move_space(
        space_id: int, new_parent_id: int | None = None
    ) -> dict[str, Any]:
        """Move a space (with what is below it) under a different parent space, or to the top
        level with new_parent_id=null. Both ``id`` values come from project_spaces. The rules of
        project_create_space apply (only a Building at the top level, a DistributionBoard only
        in a Stairway, Room or Corridor, …); a space cannot go below itself, and its type never
        changes. Undoable project edit. Returns {space_id, new_parent_id}."""
        require_project(ctx)

        return ctx.run_locked(lambda: move_space(project, space_id, new_parent_id))

    @tool("destructive", edits_project=True)
    def project_remove_space(space_id: int) -> dict[str, Any]:
        """Remove a space and its sub-spaces (``id`` from project_spaces); devices placed in them
        become unassigned. Undoable project edit. Returns {status, space_id}."""
        require_project(ctx)

        def _remove() -> dict[str, Any]:
            require_space(project, space_id)
            project.remove_space(space_id)
            return {"status": "removed", "space_id": space_id}

        return ctx.run_locked(_remove)

    # --- trades -------------------------------------------------------------

    def _require_trade(trade_id: int) -> None:
        if project.find_trade(trade_id) is None:
            raise ToolError(f"no trade with id {trade_id}")

    def _trade_result(trade_id: int) -> dict[str, Any]:
        trade = project.find_trade(trade_id)
        if trade is None:
            raise ToolError(f"no trade with id {trade_id}")
        return _trade_dict(trade)

    @tool("read")
    def project_trades() -> dict[str, Any]:
        """Read the trades of the Buildings view: devices grouped by discipline (lighting,
        heating …) in a tree of trades. Returns {items, count}; count counts top-level trades.
        Each trade has {id, name, number?, description?, devices?, children?}; a device has
        {node_id, name, individual_address, description, product_name, manufacturer_name}. A
        device is in one trade at most. Status and comment: project_get_status /
        project_get_comment with kind trade."""
        require_project(ctx)

        def _read() -> dict[str, Any]:
            trades = [_trade_dict(t) for t in project.get_trade_tree()]
            return {"items": trades, "count": len(trades)}

        return ctx.run_locked(_read)

    @tool("write", edits_project=True)
    def project_create_trade(
        name: Name = "", parent_id: int | None = None, count: int = 1
    ) -> dict[str, Any]:
        """Create a trade below the trade ``parent_id`` (id from project_trades), or at the top
        level without one, or ``count`` of them (1 to 100) as the Add dialog does; they come
        after their siblings. Without a ``name`` a trade gets the editor's default name ("New
        trade" in English). All of them are one undo step (project_undo). Returns the first new
        trade as project_trades lists it, with ``trade_ids``: all of them."""
        require_project(ctx)
        if not 1 <= count <= _MAX_ADD_COUNT:
            raise ToolError(f"count must be 1 to {_MAX_ADD_COUNT}")
        title = name.strip() or PROJECT_S.TRADES_DEFAULT

        def _create() -> dict[str, Any]:
            if parent_id is not None:
                _require_trade(parent_id)
            target = project.paste_target_name(PasteTarget("trade", parent_id))
            label = (
                PROJECT_S.HISTORY_EV_ADDED_TRADES(count).format(
                    count=count, target=target
                )
                if count > 1
                else None
            )
            ids: list[int] = []
            with project.one_undo_step(label):
                for _ in range(count):
                    trade_id = project.create_trade(parent_id, title)
                    assert trade_id is not None
                    ids.append(trade_id)
            return {**_trade_result(ids[0]), "trade_ids": ids}

        return ctx.run_locked(_create)

    @tool("write", edits_project=True)
    def project_set_trade(
        trade_id: int,
        name: Name | None = None,
        number: Name | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        """Change a trade's name, number (a free text) or description; pass only what changes.
        Each change is an undo step (project_undo). Returns the trade as project_trades lists
        it."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            _require_trade(trade_id)
            for field, value in (
                ("name", name),
                ("number", number),
                ("description", description),
            ):
                if value is not None:
                    project.set_trade_field(trade_id, field, value)
            return _trade_result(trade_id)

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_move_trade(
        trade_id: int, parent_id: int | None = None
    ) -> dict[str, Any]:
        """Put a trade (with its sub-trades and devices) below the trade ``parent_id``, or at
        the top level without one; it comes after its new siblings. A trade cannot go below
        itself. Undoable with project_undo. Returns the trade as project_trades lists it."""
        require_project(ctx)

        def _move() -> dict[str, Any]:
            _require_trade(trade_id)
            if parent_id is not None:
                _require_trade(parent_id)
            try:
                project.move_trade(trade_id, parent_id)
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            return _trade_result(trade_id)

        return ctx.run_locked(_move)

    @tool("destructive", edits_project=True)
    def project_remove_trade(trade_id: int) -> dict[str, Any]:
        """Remove a trade and its sub-trades (``id`` from project_trades); their devices stay
        in the project. Undoable with project_undo. Returns {status, trade_id}."""
        require_project(ctx)

        def _remove() -> dict[str, Any]:
            _require_trade(trade_id)
            project.remove_trade(trade_id)
            return {"status": "removed", "trade_id": trade_id}

        return ctx.run_locked(_remove)

    @tool("write", edits_project=True)
    def project_set_trade_device(
        trade_id: int,
        node_id: int | None = None,
        device_address: str | None = None,
        member: bool = True,
    ) -> dict[str, Any]:
        """Put a device into a trade (``member`` true), or take it out of it (false). Identify
        the device by ``node_id`` OR ``device_address`` (an individual address like "1.0.30");
        pass exactly one. A device is in one trade at most: put into another trade, it leaves
        the one it was in. Undoable with project_undo. Returns the trade as project_trades
        lists it. Also takes a device whose product data is missing."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            _require_trade(trade_id)
            device = require_device(
                project, node_id, device_address, include_unloaded=True
            )
            if member:
                project.add_trade_device(trade_id, device.node_id)
            else:
                project.remove_trade_device(trade_id, device.node_id)
            return _trade_result(trade_id)

        return ctx.run_locked(_set)

    # --- device mutations -------------------------------------------------

    @tool("write", edits_project=True)
    def project_add_device(
        product_ref_id: str,
        name: Name | None = None,
        hardware2program_ref_id: str | None = None,
        space_id: int | None = None,
        segment_id: int | None = None,
        count: int = 1,
    ) -> dict[str, Any]:
        """Add a device, or ``count`` equal ones (1 to 100), to the project using
        product_ref_id from catalog_list_products.
        Optional hardware2program_ref_id from the same catalog listing selects its application;
        omitting it selects the newest catalog version. With ``segment_id`` (a line's main
        segment or a sub-segment, from project_topology) the device goes on that segment with
        the next free address of its line, as "Add → Devices…" of a line or segment does; a
        device whose hardware is a coupler gets x.y.0 on a main segment when that is free. With
        ``space_id`` (an ``id`` from project_spaces) the device is added to that space and,
        without ``segment_id``, placed on its Current Line (see project_get_current_line);
        otherwise, and when the space has no Current Line, it goes on the first TP line
        below a main line (e.g. 1.1, not 1.0 or 0.0), and only if there is none on a main line
        or the backbone. In a project without lines it goes on none and has no individual
        address.
        A new device starts with the initial texts its product brings (e.g. the captions on a
        display), stored as its values.
        A product without an application program (e.g. a power supply) is added as a device with
        a name and an address only. A coupler is refused when a KNX Secure table of another
        device would outgrow what its application allows, because it sends as Security Proxy (the
        error names the full device).
        Several devices get ``name`` with a running number: "Push Button" gives "Push Button 1",
        "Push Button 2"; a name that ends with a number counts on from it and keeps its leading
        zeros ("Lamp 08", "Lamp 09", "Lamp 10"). Without a ``name`` devices show the name of the
        product. Several are one undo step, all on the same line, and refused with nothing added
        when one of them is, a name would get longer than 255 characters with its number, or the
        line has too few free addresses.
        Undoable with project_undo; commissioning hardware requires separate connection tools.

        With ``count`` above 1 returns {node_ids, items, count}, items as for one device. Else
        returns {node_id, name, individual_address, description}, or only {node_id} if the created
        device cannot be loaded. Pass node_id to device tools."""
        require_project(ctx)
        check_new_devices(count, name or "")

        def _described(node_id: int) -> dict[str, Any]:
            device = project.find_device_by_node_id(node_id)
            return _device_dict(device) if device is not None else {"node_id": node_id}

        def _add() -> dict[str, Any]:
            if space_id is not None and project.find_space(space_id) is None:
                raise ToolError(f"no space with id {space_id}")
            if segment_id is not None and all(
                segment_id != s for s, _text in project.segment_choices()
            ):
                raise ToolError(f"no segment with id {segment_id}")
            product = max(
                (
                    p
                    for p in ctx.api.catalog.get_products()
                    if p.product_ref_id == product_ref_id
                    and hardware2program_ref_id in (None, p.hardware2program_ref_id)
                ),
                key=lambda p: p.application_version or 0,
                default=None,
            )
            if product is None:
                raise ToolError(
                    f"no catalog product {product_ref_id!r}; call catalog_list_products"
                )
            app = (
                ctx.api.catalog.get_application(product.application_id)
                if product.application_id is not None
                else None
            )
            if product.application_id is not None and app is None:
                raise ToolError(
                    f"application {product.application_id!r} for product {product_ref_id!r} "
                    "is not in the catalog"
                )
            try:
                if count > 1:
                    ids = add_several_devices(
                        project,
                        ctx.api.catalog,
                        product,
                        app,
                        count=count,
                        name=name or "",
                        space_id=space_id,
                        segment_id=segment_id,
                    )
                    return {"node_ids": ids, **_items([_described(i) for i in ids])}
                device_id = project.add_device(
                    product_ref_id=product.product_ref_id,
                    hardware2program_ref_id=product.hardware2program_ref_id,
                    name=name or "",
                    app=app,
                    product=DeviceProduct.of(
                        product, ctx.api.catalog.product_name(product)
                    ),
                    space_id=space_id,
                    segment_id=segment_id,
                )
            except MediumError as error:
                raise ToolError(str(error)) from error
            if device_id is None:
                raise ToolError("add_device did not return a device id")
            return _described(device_id)

        return ctx.run_locked(_add, timeout=_SLOW)

    @tool("write", edits_project=True)
    def project_rename_device(
        node_id: int | None = None,
        device_address: str | None = None,
        name: Name | None = None,
        description: str | None = None,
        expected_name: str | None = None,
        expected_description: str | None = None,
    ) -> dict[str, Any]:
        """Rename a project device and/or set its description. Identify the device by ``node_id``
        OR ``device_address`` (an individual address like "1.0.30"); pass exactly one. Pass
        ``name``, ``description`` or both; an omitted field is left unchanged. To guard a field
        being written, pass its value from project_get_device as ``expected_name`` or
        ``expected_description`` (including ""). A field already at the requested value is left alone.
        Otherwise, a mismatch rejects both changes. Omit an
        expectation or pass null to skip that check. One undo step for both, undoable with
        project_undo. Returns {node_id, name, individual_address, description}."""
        error = device_text_error(
            name, description, expected_name, expected_description
        )
        if error:
            raise ToolError(error)

        def _rename() -> dict[str, Any]:
            nid = _require_device(node_id, device_address).node_id
            project.set_device_text(
                nid,
                name=name,
                description=description,
                expected_name=expected_name,
                expected_description=expected_description,
            )
            return _device_dict(_require_device(nid))

        return ctx.run_locked(_rename)

    @tool("write", edits_project=True)
    def project_set_individual_address(
        address: str, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Set a project device's individual address to ``address``, e.g. "1.1.5". Identify the
        device by ``node_id`` OR ``device_address`` (its CURRENT individual address); pass exactly
        one. The target area/line must exist in project_topology and the address must be unused in
        the project; moved into another line, the device goes on its main segment, whose medium
        its hardware must support. Refused when a KNX Secure table of a device would outgrow what
        its application allows, e.g. because a device without an address so far becomes a sender
        (the error names the full device).
        Returns {node_id, name, individual_address, description}.
        Undoable with project_undo. This does not check or write the bus; use
        connection_assign_individual_address to assign it to hardware."""

        def _set() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            try:
                project.set_device_individual_address(
                    device.node_id, device.individual_address, address
                )
            except MediumError as error:
                raise ToolError(str(error)) from error
            return _device_dict(_require_device(device.node_id))

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_set_additional_address(
        index: int,
        address: str | None,
        node_id: int | None = None,
        device_address: str | None = None,
        name: Name | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        """Set an additional individual address of a project device (a tunnelling address of an
        IP interface). Identify the device by ``node_id`` OR ``device_address`` (its individual
        address like "1.0.30"); pass exactly one. index is 1-based (see
        additional_addresses in project_get_device; entries up to it are created). address is an
        "a.l.d" string in the device's own line, or a device number 1-255; null or "" clears it.
        It must not be used by a device or another additional address of the line. name and
        description, when given, are set too. Each change is one undo step (project_undo).
        Returns {node_id, additional_addresses}. This does not write the bus; another address
        marks the device's medium configuration as not loaded, and the next partial or full
        download writes it."""
        from xknxeditor.proj import AdditionalAddressError

        require_project(ctx)

        def _set() -> dict[str, Any]:
            nid = _require_device(node_id, device_address).node_id
            try:
                project.set_additional_address(nid, index, address)
                if name is not None:
                    project.set_additional_address_name(nid, index, name)
                if description is not None:
                    project.set_additional_address_description(nid, index, description)
            except IndexError as exc:
                raise ToolError(f"invalid index {index}; use 1 to 255") from exc
            except AdditionalAddressError as exc:
                raise ToolError(str(exc)) from exc
            return {
                "node_id": nid,
                "additional_addresses": [
                    _additional_address_dict(entry)
                    for entry in project.additional_addresses(nid)
                ],
            }

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_assign_additional_addresses(
        node_id: int | None = None,
        device_address: str | None = None,
        count: int | None = None,
    ) -> dict[str, Any]:
        """Assign the missing additional individual addresses of a project device (the
        tunnelling addresses of an IP interface). Identify the device by ``node_id`` OR
        ``device_address`` (its individual address like "1.0.30"); pass exactly one. Entries
        are created up to count (default: as many as the device's application has) and every
        entry without an address gets one, the highest free device numbers of the device's line
        counting down from 255. One undo step (project_undo). Fails when the line has too few free
        addresses. The next partial or full download writes them. Returns {node_id,
        additional_addresses}, each {index, address, name, description}."""
        from xknxeditor.proj import AdditionalAddressError

        require_project(ctx)

        def _assign() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            try:
                entries = project.assign_additional_addresses(device, count)
            except AdditionalAddressError as exc:
                raise ToolError(str(exc)) from exc
            return {
                "node_id": device.node_id,
                "additional_addresses": [
                    _additional_address_dict(entry) for entry in entries
                ],
            }

        return ctx.run_locked(_assign)

    @tool("read")
    def project_get_bus_interfaces(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """The bus interfaces of an IP or USB interface in the project (its tunnels, its USB port)
        and the group addresses assigned to each: those that a program connected through it uses,
        for example Home Assistant or a visualisation, which has no group objects in the project.
        The couplers' filter tables let them through to the interface, and with KNX Data Secure
        the devices accept a secured tunnel as a sender on them. Identify the device by
        ``node_id`` OR ``device_address`` (its individual address like "1.0.30"); pass exactly
        one. Returns {node_id, bus_interfaces}, each {ref_id, access, index, address, name,
        group_addresses: [{id, address, name}]}: access is Tunneling, USB, Routing or Internal;
        address the individual address it uses, the device's own (index 0) or its additional
        address of that index with that one's name. While address is null, the interface is not in
        use and its group addresses do not count. Empty when the device's application has none."""
        require_project(ctx)

        def _read() -> dict[str, Any]:
            nid = _require_device(node_id, device_address).node_id
            return {
                "node_id": nid,
                "bus_interfaces": [
                    bus_interface_dict(i) for i in project.bus_interfaces(nid)
                ],
            }

        return ctx.run_locked(_read)

    @tool("write", edits_project=True)
    def project_change_bus_interface_group_addresses(
        interface: str,
        action: Literal["add", "remove"],
        node_id: int | None = None,
        device_address: str | None = None,
        group_address_ids: list[int] | None = None,
        group_addresses: list[str] | None = None,
        group_range_ids: list[int] | None = None,
        group_ranges: list[str] | None = None,
    ) -> dict[str, Any]:
        """Assign group addresses to a tunnel (a bus interface) of an IP interface, or take them
        from it, for a program that is connected through it (see project_get_bus_interfaces).
        Identify the device by ``node_id`` OR ``device_address`` (its own individual address like
        "1.0.30"); pass exactly one. ``interface`` is the ref_id from project_get_bus_interfaces or
        the tunnel's individual address like "1.0.251". The group addresses by
        ``group_address_ids`` and/or ``group_addresses`` (printed addresses like "10/1/2"), and all
        those of main or middle groups by ``group_range_ids`` (from project_list_group_ranges)
        and/or ``group_ranges`` (printed, like "1" or "1/2"): the addresses a group has now, one
        created in it later is not included. An address that is assigned already (add) or not
        assigned (remove) is left alone; an unknown one fails the call without a change. All in
        one undo step (project_undo). Returns {node_id, changed, needs_download, bus_interface}:
        needs_download has the node_ids of the devices that have to be downloaded again because of
        this: the couplers that do not hold their filter table any more (one that did not before
        is not listed again) and, with KNX Data Secure, the devices that get another sender; bus_interface is as in project_get_bus_interfaces. A group address
        with security "On" is refused unless the interface is secured and its device commissioned
        securely. One with "Auto" is in the clear while it is assigned to an interface that is not
        secured by its own setting (unsecured_group_address_ids lists those that were secured
        until now); that is refused when a group object on it requires security.
        Refused too when a linked device has no room for the tunnel in its KNX Secure tables; the
        error names it. A refused address fails the call without a change. Removing is not refused
        for that: security_tables_too_small is as for project_remove_device. This does not write
        the bus."""
        require_project(ctx)
        return ctx.run_locked(
            lambda: change_bus_interface(
                project,
                _require_device(node_id, device_address),
                interface,
                action,
                group_address_ids=group_address_ids,
                group_addresses=group_addresses,
                group_range_ids=group_range_ids,
                group_ranges=group_ranges,
            )
        )

    @tool("read")
    def project_preview_bus_interface_group_addresses(
        interface: str,
        action: Literal["add", "remove"],
        node_id: int | None = None,
        device_address: str | None = None,
        group_address_ids: list[int] | None = None,
        group_addresses: list[str] | None = None,
        group_range_ids: list[int] | None = None,
        group_ranges: list[str] | None = None,
    ) -> dict[str, Any]:
        """How many group addresses each coupler would let through after
        project_change_bus_interface_group_addresses with the same parameters. Identify the
        device by ``node_id`` OR ``device_address`` (its own individual address like "1.0.30");
        pass exactly one. Changes nothing, and does not check whether the change would be
        refused. Returns {node_id, group_address_ids, couplers}: group_address_ids are those the
        change would really add or remove; couplers has every coupler with a filter table (one
        whose product data is missing is left out), each
        {node_id, address, name, before, after}, the numbers of entries of its filter table (see
        coupler_filter_table) now and after the change."""
        require_project(ctx)

        def _read() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            found, ids = _bus_interface_change(
                project,
                device,
                interface,
                action,
                group_address_ids=group_address_ids,
                group_addresses=group_addresses,
                group_range_ids=group_range_ids,
                group_ranges=group_ranges,
            )
            assigned = {g.id for g in found.group_addresses}
            changed = [
                i for i in dict.fromkeys(ids) if (i in assigned) == (action == "remove")
            ]
            return {
                "node_id": device.node_id,
                "group_address_ids": changed,
                "couplers": coupler_routing_dicts(
                    project, device, found, **{action: changed}
                ),
            }

        return ctx.run_locked(_read)

    @tool("write", edits_project=True)
    def project_set_serial_number(
        serial_number: str,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Store a device's KNX serial number in the project. Identify the device by ``node_id``
        OR ``device_address`` (an individual address like "1.0.30"); pass exactly one.
        serial_number takes 12 hex digits (e.g. "0083:7AA2039C"); an empty string clears it.
        Another number is that of another device: a KNX Secure one then needs its own device
        certificate (project_add_device_certificate), and the key of the old device is kept for
        when its number is set again.
        Returns {node_id, serial_number}. Undoable with project_undo; this records metadata without
        writing hardware. connection_program_device can use it with use_serial_number=true."""
        from xknxeditor.app.device_info import (
            parse_serial_text,
            serial_text,
            serial_to_project,
        )

        serial = parse_serial_text(serial_number) if serial_number.strip() else None
        if serial_number.strip() and serial is None:
            raise ToolError(
                f"invalid serial number {serial_number!r}; expected 12 hex digits"
            )

        def _set() -> dict[str, Any]:
            nid = _require_device(node_id, device_address).node_id
            project.set_device_commissioning(
                nid, serial_number=serial_to_project(serial) if serial else ""
            )
            return {"node_id": nid, "serial_number": serial_text(serial)}

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_set_com_object_flag(
        com_object_ref_id: str,
        flag: Flag,
        value: bool,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Override a project com-object flag: communication (connects the object to the bus; without it
        the others have no effect), read (answers read requests with the object's value), write (takes over
        the value when another device sends one), transmit (sends the value when the device changes it),
        update (takes over the value from another device's answer to a read request) or read_on_init (asks
        for the value on the bus when the device starts).
        Identify the device by ``node_id`` OR ``device_address`` (an individual address like
        "1.0.30"); pass exactly one. Pass ref_id from project_list_com_objects for that device as
        com_object_ref_id; the object must have linkable=true. Undoable with project_undo; program the device to apply
        the change on the bus. Changing a flag that the product locks (named in locked_flags) is refused. A flag that lets
        the object send is refused when a KNX Secure table of a listening device would outgrow
        what its application allows (the error names that device).

        Returns {ref_id, db_id, linkable, name, number, dpt, dpt_name, object_size, flags,
        locked_flags, direction, description, priority}, or only {ref_id} if the updated object cannot be
        found. flags contains the six named flags, locked_flags the names of the locked ones;
        direction is "input", "output", "input_output" or "none", by the flags after the change."""

        def _set() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            co = device.find_com_object(com_object_ref_id)
            if co is None:
                raise ToolError(
                    f"no com-object {com_object_ref_id!r} on device {device.node_id}"
                )
            if co.db_id is None:
                raise ToolError(
                    f"com-object {com_object_ref_id!r} is not instantiated in the project "
                    "(not linkable/editable)"
                )
            if reason := locked_flag_error(co, flag, value):
                raise ToolError(reason)
            project.set_flag(device, com_object_ref_id, flag, value)
            updated = _require_device(device.node_id).find_com_object(com_object_ref_id)
            return (
                com_object_dict(updated)
                if updated is not None
                else {"ref_id": com_object_ref_id}
            )

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_set_com_objects_flag(
        com_object_ref_ids: list[str],
        flag: Flag,
        value: bool,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, int]:
        """Set one flag (as in project_set_com_object_flag) of several group objects of a device to
        the same value in one undo step, as a click in one of the checked rows of the Group Objects
        tab does. Identify the device by ``node_id`` OR ``device_address`` (an individual address
        like "1.0.30"); pass exactly one. Pass ref_ids from project_list_com_objects for that
        device; each must have linkable=true. Objects that have the value already are left out, and
        so are those whose flag is locked (named in their locked_flags). Either all others are changed or none: when one is
        refused (the device is being programmed, its plug-in decides on the flags, a KNX Secure
        table would be too small), the error tells why. Undoable with project_undo; program the
        device to apply the change on the bus.
        Returns {node_id, changed, locked}: how many were changed, and how many were left out as
        their flag is locked."""
        require_project(ctx)

        def _set() -> dict[str, int]:
            device = _require_device(node_id, device_address)
            check_com_objects(device, com_object_ref_ids)
            result = project.set_com_object_flags(
                device, com_object_ref_ids, flag, value
            )
            if result.refused:
                raise ToolError(result.refused)
            return {
                "node_id": device.node_id,
                "changed": result.changed,
                "locked": result.locked,
            }

        return ctx.run_locked(_set, timeout=_SLOW)

    @tool("write", edits_project=True)
    def project_set_parameter(
        value: str,
        parameter_ref_id: str | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
        parameter_id: str | None = None,
        all_channels: bool = False,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Set an application parameter. Identify the device by ``node_id`` OR ``device_address`` (an
        individual address like "1.0.30"); pass exactly one. Pass the parameter's `ref_id` (from
        project_list_parameters, or project_parameter_tree) as the `parameter_ref_id` argument; use a
        `value` permitted by that parameter's `widget`. For a time, `value` is a count of the
        widget's ``unit``, not the shown text: five minutes are "300" with the unit "seconds". If a
        native page reports that
        associations would be removed, review its message and repeat with confirm=true.

        Or pass ``parameter_id`` instead: the ref_id without its trailing ``_R-…`` (e.g.
        "M-0008_A-…_MD-1_M-100_MI-1_UP-4" for "…_UP-4_R-7"). It names the parameter, and resolves
        to the ref the device shows it with now: a switch of e.g. a time base can show the same
        parameter under another ref, which a ref_id read before the switch no longer reaches.

        When you configure a device's push-button / display function (e.g. a glass push button, room
        controller), ALWAYS also set its display symbols and key labels/name — do not leave them at
        their defaults. Mirror an equivalent function on another button or device (read it with
        project_parameter_tree and copy the symbol/label parameter values), or choose fitting symbols
        yourself. Setting a function type usually reveals extra symbol/label parameters; re-read the
        block with project_parameter_tree and set them too, so the button shows correctly on the device.

        Returns {ref_id, requested, value, value_text? (of a time), active,
        tree_token, changed?, lost_links?,
        shown_parameters?, hidden_parameters?, shown_com_objects?, hidden_com_objects?}:
        ``tree_token`` is the device tree's fingerprint after the edit: when it equals the one
        from your last project_parameter_tree read, its subtree ids still hold and you can go on
        with them; when it differs, the edit reshaped the tree and subtree ids may point elsewhere,
        so read the outline again before a scoped call (never pair old ids with the new token).
        ``value`` is read back
        AFTER the edit (may be a normalized form of ``requested``, or null with ``active=false`` if
        the edit deactivated the parameter), ``changed`` lists other parameters a calculation changed
        as a side effect, and ``lost_links`` lists group-address links this change dropped by
        deactivating their com-objects ({com_object_ref_id, group_address_id, address}).
        ``shown_parameters`` ({ref_id, label, value, value_label?, value_text?, suffix?}) and ``shown_com_objects``
        ({ref_id, number, name, linkable}) are what the edit made visible, ``hidden_parameters`` and
        ``hidden_com_objects`` the ref_ids it hid — after a function/mode change, set and link those
        instead of re-reading the whole device. A rejected value raises with the reason and does
        NOT take effect on a later edit.

        ``all_channels`` does what "Apply changes to all channels" does in the parameter view: the
        same value is also set in the same parameter of every other channel of the device that
        shows it for editing, also of channels set to another function, all as one undo step. A
        parameter that only has the same label is not touched. The result then also has
        ``channels`` (the ref_ids of the other channels that took the value), ``skipped_channels``
        (the names of the channels that keep their value because they do not have this parameter
        now, with their current function) and, when some refused it, ``rejected_channels``
        ({ref_id, channel, error}). ``tree_token``, ``value`` and what was shown or hidden
        describe the device after the last channel, and ``lost_links`` lists the links dropped
        in all of them; ``changed`` names what the edit of the parameter itself
        calculated, with the values after the last channel."""

        def _set() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            if parameters_in_plugin(device):
                raise ToolError(PLUGIN_PARAMETERS_ERROR.format(node_id=device.node_id))
            if (parameter_ref_id is None) == (parameter_id is None):
                raise ToolError("pass exactly one of parameter_ref_id or parameter_id")
            ref = parameter_ref_id or resolve_parameter_id(device, parameter_id or "")
            if not all_channels:
                return apply_parameter(project, device, ref, value, confirm=confirm)
            from xknxeditor.app.native_pages import confirmed_native_changes

            def edit_primary(
                current: Device, target: str, requested: str
            ) -> ParameterEdit:
                return edit_parameter(
                    project, current, target, requested, confirm=confirm
                )

            def edit_peer(current: Device, target: str, requested: str) -> None:
                try:
                    require_editable_param(current, target)
                except ToolError as exc:
                    raise ValueError(str(exc)) from exc
                project.edit_params(current, [(target, requested)], mode="edit")

            before = visible_state(device)
            with confirmed_native_changes(confirm):
                edit = project.edit_param_in_channels(
                    device, ref, value, edit_primary, edit_peer
                )
            # Only now: each channel can show, hide or calculate more on the device.
            after = project.find_device_by_node_id(device.node_id) or device
            first = replace(
                edit.result, changes=changes_now(after, edit.result.changes)
            )
            result = edit_result(project, device.node_id, first, before)
            result["channels"] = edit.applied
            result["skipped_channels"] = edit.skipped
            if edit.lost_links:
                result["lost_links"] = [
                    *result.get("lost_links", []),
                    *edit.lost_links,
                ]
            if edit.rejected:
                result["rejected_channels"] = [
                    {"ref_id": ref_id, "channel": channel, "error": error}
                    for ref_id, channel, error in edit.rejected
                ]
            return result

        return ctx.run_locked(_set)

    # --- topology mutations -----------------------------------------------

    def _numbers(
        used: set[int],
        number: int | None,
        count: int,
        allocation: NumberAllocation,
        start_with: int,
    ) -> list[int]:
        """The numbers (1 to 15) ``count`` new areas or lines get, as the Add dialog's
        "Generate Addresses" gives them; ``number`` alone when given."""
        if not 1 <= count <= _MAX_ADD_COUNT:
            raise ToolError(f"count must be 1 to {_MAX_ADD_COUNT}")
        if number is not None:
            if count != 1:
                raise ToolError("pass a number only with count 1")
            return [number]
        if not 1 <= start_with <= 15:
            raise ToolError("start_with must be 1 to 15")
        pool = AddressPool(0, 15, used, Allocation(allocation), start_with=start_with)
        numbers = [pool.take() for _ in range(count)]
        if None in numbers:
            raise ToolError(PROJECT_S.ADD_LIMIT_REACHED)
        return [n for n in numbers if n is not None]

    @tool("read")
    def project_line_media(area_number: int, line_number: int) -> dict[str, Any]:
        """The media a new, empty line ``line_number`` of the area ``area_number`` can have,
        as the Add dialog's Medium column offers them (line 0 of an area that is not there yet:
        the main line of a new area). Returns {media}: names like "TP", in the offered order;
        empty when no line can be added there."""
        require_project(ctx)
        media = ctx.run_locked(lambda: project.new_line_media(area_number, line_number))
        return {"media": [MEDIUM_NAMES[m] for m in media]}

    @tool("write", edits_project=True)
    def project_create_area(
        area_number: int | None = None,
        name: Name = "",
        medium: Medium = "TP",
        count: int = 1,
        allocation: NumberAllocation = "fill_up",
        start_with: int = 1,
    ) -> dict[str, Any]:
        """Create a project topology area with its main line (``x.0``) of ``medium`` (see
        project_line_media), or ``count`` of them (1 to 100, one undo step) as the Add dialog
        does. ``area_number`` is 0 to 15; without it the numbers 1-15 are given as "Generate Addresses" does:
        ``allocation`` "fill_up" takes the lowest free one, "append" the one after the highest
        (then the lowest free), "start_with" the first free from ``start_with`` on; each next
        one the free one after the last. A project has at most 16 areas. Undoable with
        project_undo. Returns {area_id, area_ids, area_number, area_numbers, name, medium},
        medium being the main line's; use area_id for project_create_line and area edits."""
        require_project(ctx)

        def _create() -> dict[str, Any]:
            used = {area.area_number for area in project.get_areas()}
            numbers = _numbers(used, area_number, count, allocation, start_with)
            label = (
                PROJECT_S.HISTORY_EV_ADDED_AREAS(count).format(
                    count=count, target=PROJECT_S.PANEL_TOPOLOGY
                )
                if count > 1
                else None
            )
            ids: list[int] = []
            with project.one_undo_step(label):
                for number in numbers:
                    try:
                        area_id = project.create_area(number, name, MEDIA[medium])
                    except (MediumError, ValueError) as error:
                        raise ToolError(str(error)) from error
                    assert area_id is not None
                    ids.append(area_id)
            return {
                "area_id": ids[0],
                "area_ids": ids,
                "area_number": numbers[0],
                "area_numbers": numbers,
                "name": name,
                "medium": medium,
            }

        return ctx.run_locked(_create)

    @tool("write", edits_project=True)
    def project_rename_area(area_id: int, name: Name) -> dict[str, Any]:
        """Rename a project topology area, using an area's id from project_topology as area_id;
        "" for no name. Undoable with project_undo. Returns {area_id, name}."""
        require_project(ctx)

        return ctx.run_locked(lambda: rename_area(project, area_id, name))

    @tool("destructive", edits_project=True)
    def project_remove_area(area_id: int) -> dict[str, Any]:
        """Remove a project topology area and its lines/devices. Use an area's id from
        project_topology as area_id. Undoable with project_undo; hardware is unchanged.
        Returns {status: "removed", area_id, devices_with_loaded_key}, with area_id as a string.
        devices_with_loaded_key is
        [{node_id, name, individual_address}] of the deleted devices that were downloaded with KNX
        Secure: their keys were deleted with them, and without its key a device can only be used
        again after a reset by hand (see project_remove_device); security_tables_too_small as for project_remove_device."""
        require_project(ctx)

        def _remove() -> dict[str, Any]:
            _topology_name(project, "area", area_id)
            with project.noticing_outgrown() as outgrown:
                keys = removed_loaded_keys(
                    project, lambda: project.remove_area(area_id)
                )
            return {"devices_with_loaded_key": keys, **outgrown_tables(outgrown)}

        lost = ctx.run_locked(_remove)
        return {
            "status": "removed",
            "area_id": str(area_id),
            **lost,
        }

    @tool("write", edits_project=True)
    def project_create_line(
        area_id: int,
        line_number: int | None = None,
        name: Name = "",
        medium: Medium | None = None,
        count: int = 1,
        allocation: NumberAllocation = "fill_up",
        start_with: int = 1,
    ) -> dict[str, Any]:
        """Create a project topology line in an area (an area's id from project_topology), or
        ``count`` of them (1 to 100, one undo step) as the Add dialog does. Without
        ``line_number`` (0 to 15) the numbers are given as in project_create_area. ``medium`` (see
        project_line_media) defaults to the one a new line there gets (its area main line's,
        which is IP in a new project: pass "TP" for a line of push-buttons and actuators). An area has at most 16 lines, its main line included. Undoable with project_undo.
        Returns {line_id, line_ids, area_id, line_number, line_numbers, medium}, medium being
        the one the lines got; pass line_id to line edits."""
        require_project(ctx)

        def _create() -> dict[str, Any]:
            area = next((a for a in project.get_areas() if a.id == area_id), None)
            if area is None:
                raise ToolError(f"no area with id {area_id}; see project_topology")
            used = {line.line_number for line in project.get_lines(area_id)}
            numbers = _numbers(used, line_number, count, allocation, start_with)
            target = project.paste_target_name(PasteTarget("area", area_id))
            label = (
                PROJECT_S.HISTORY_EV_ADDED_LINES(count).format(
                    count=count, target=target
                )
                if count > 1
                else None
            )
            ids: list[int] = []
            with project.one_undo_step(label):
                for number in numbers:
                    try:
                        line_id = project.create_line(
                            area_id,
                            number,
                            name,
                            MEDIA[medium] if medium is not None else None,
                        )
                    except (MediumError, ValueError) as error:
                        raise ToolError(str(error)) from error
                    assert line_id is not None
                    ids.append(line_id)
            return {
                "line_id": ids[0],
                "line_ids": ids,
                "area_id": area_id,
                "line_number": numbers[0],
                "line_numbers": numbers,
                "medium": line_medium(project, ids[0]),
            }

        return ctx.run_locked(_create)

    @tool("write", edits_project=True)
    def project_rename_line(line_id: int, name: Name) -> dict[str, Any]:
        """Rename a project topology line, using a line's id from project_topology as line_id;
        "" for no name. Undoable with project_undo. Returns {line_id, name}."""
        require_project(ctx)

        return ctx.run_locked(lambda: rename_line(project, line_id, name))

    @tool("destructive", edits_project=True)
    def project_remove_line(line_id: int) -> dict[str, Any]:
        """Remove a project topology line and its devices. Use a line's id from project_topology as
        line_id. Undoable with project_undo; hardware is unchanged. Returns {status: "removed", line_id,
        devices_with_loaded_key}, with line_id as a string. devices_with_loaded_key is
        [{node_id, name, individual_address}] of the deleted devices that were downloaded with KNX
        Secure: their keys were deleted with them, and without its key a device can only be used
        again after a reset by hand (see project_remove_device); security_tables_too_small as for project_remove_device."""
        require_project(ctx)

        def _remove() -> dict[str, Any]:
            _topology_name(project, "line", line_id)
            with project.noticing_outgrown() as outgrown:
                keys = removed_loaded_keys(
                    project, lambda: project.remove_line(line_id)
                )
            return {"devices_with_loaded_key": keys, **outgrown_tables(outgrown)}

        lost = ctx.run_locked(_remove)
        return {
            "status": "removed",
            "line_id": str(line_id),
            **lost,
        }

    def _segment_dict(segment_id: int) -> dict[str, Any]:
        segment = project.find_segment(segment_id)
        if segment is None:
            raise ToolError(f"no segment with id {segment_id}")
        return _segment_entry(segment)

    @tool("write", edits_project=True)
    def project_add_segment(
        line_id: int,
        name: Name | None = None,
        medium: Medium | None = None,
        count: int = 1,
    ) -> dict[str, Any]:
        """Add a sub-segment to a line (``id`` from project_topology), or ``count`` of them (1 to
        100, one undo step) as the Add dialog does. A line's devices are on its main segment
        (the line itself) unless they are on a sub-segment; a new sub-segment of a TP line is TP
        or RF, of an IP line TP, RF or IoT, an RF, PL or IoT line takes none, and a line has at
        most 128 segments.
        ``medium`` defaults to the line's own when a sub-segment can have it, else TP; without
        a ``name`` it has none (the editor shows it after its medium, e.g. "TP segment"), as
        areas and lines. Undoable with project_undo. Returns the (first) segment as
        project_topology lists it: {id, number, name, medium, domain_address?}, with
        ``segment_ids``: all of them."""
        require_project(ctx)
        if not 1 <= count <= _MAX_ADD_COUNT:
            raise ToolError(f"count must be 1 to {_MAX_ADD_COUNT}")

        def _add() -> dict[str, Any]:
            if project.find_line(line_id) is None:
                raise ToolError(f"no line with id {line_id}")
            target = project.paste_target_name(PasteTarget("line", line_id))
            label = (
                PROJECT_S.HISTORY_EV_ADDED_SEGMENTS(count).format(
                    count=count, target=target
                )
                if count > 1
                else None
            )
            ids: list[int] = []
            with project.one_undo_step(label, atomic=True):
                for _ in range(count):
                    try:
                        segment_id = project.add_segment(
                            line_id,
                            name,
                            MEDIA[medium] if medium is not None else None,
                        )
                    except MediumError as error:
                        raise ToolError(str(error)) from error
                    if segment_id is None:
                        raise ToolError("could not add a segment (no project open)")
                    ids.append(segment_id)
            return {**_segment_dict(ids[0]), "segment_ids": ids}

        return ctx.run_locked(_add)

    @tool("write", edits_project=True)
    def project_rename_segment(segment_id: int, name: Name) -> dict[str, Any]:
        """Rename a sub-segment (``id`` from project_topology). Undoable with project_undo.
        Returns the segment as project_topology lists it."""
        require_project(ctx)

        def _rename() -> dict[str, Any]:
            _segment_dict(segment_id)
            project.rename_segment(segment_id, name)
            return _segment_dict(segment_id)

        return ctx.run_locked(_rename)

    @tool("destructive", edits_project=True)
    def project_remove_segment(segment_id: int) -> dict[str, Any]:
        """Remove a sub-segment and its devices (``id`` from project_topology); a line's main
        segment cannot be removed. Undoable with project_undo; hardware is unchanged. Returns
        {status: "removed", segment_id, devices_with_loaded_key}. devices_with_loaded_key is
        [{node_id, name, individual_address}] of the deleted devices that were downloaded with KNX
        Secure: their keys were deleted with them, and without its key a device can only be used
        again after a reset by hand (see project_remove_device); security_tables_too_small as for project_remove_device."""
        require_project(ctx)

        def _remove() -> dict[str, Any]:
            if project.segment_medium(segment_id) is None:
                raise ToolError(f"no segment with id {segment_id}")
            try:
                with project.noticing_outgrown() as outgrown:
                    keys = removed_loaded_keys(
                        project, lambda: project.remove_segment(segment_id)
                    )
            except MediumError as error:
                raise ToolError(str(error)) from error
            return {
                "status": "removed",
                "segment_id": segment_id,
                "devices_with_loaded_key": keys,
                **outgrown_tables(outgrown),
            }

        return ctx.run_locked(_remove)

    @tool("write", edits_project=True)
    def project_set_medium(
        medium: Medium,
        line_id: int | None = None,
        segment_id: int | None = None,
    ) -> dict[str, Any]:
        """Set the medium of a line (its main segment's) or of a sub-segment; pass exactly one of
        ``line_id`` and ``segment_id`` (ids from project_topology). The medium can only change
        while the segment holds no device, and only to one its line allows (see
        project_add_segment); an RF or PL segment gets a domain address of its own. Undoable with
        project_undo. Returns {kind, element_id, medium, domain_address?}."""
        require_project(ctx)
        if (line_id is None) == (segment_id is None):
            raise ToolError("pass exactly one of line_id and segment_id")

        def _set() -> dict[str, Any]:
            kind = "line" if line_id is not None else "segment"
            element_id = line_id if line_id is not None else segment_id
            assert element_id is not None
            if project.element_details(kind, element_id) is None:
                raise ToolError(f"no {kind} with id {element_id}")
            try:
                if kind == "line":
                    project.set_line_medium(element_id, MEDIA[medium])
                else:
                    project.set_segment_medium(element_id, MEDIA[medium])
            except MediumError as error:
                raise ToolError(str(error)) from error
            details = project.element_details(kind, element_id)
            assert details is not None and details.medium is not None
            result: dict[str, Any] = {
                "kind": kind,
                "element_id": element_id,
                "medium": medium_name(details.medium),
            }
            if details.domain_address:
                result["domain_address"] = details.domain_address
            return result

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_set_domain_address(
        line_id: int | None = None,
        segment_id: int | None = None,
        domain_address: str | None = None,
    ) -> dict[str, Any]:
        """Set the domain address of an RF, PL or IoT line (its main segment's) or sub-segment;
        pass exactly one of ``line_id`` and ``segment_id`` (ids from project_topology). An RF
        address is written "0001:23456789" (48 bits in hex, at least 0001:00000000, unique in
        the project), a PL one 1 to 255, an IoT one in decimal; omit ``domain_address`` to
        generate a new one ("Generate New"). A main line's address goes to every line and
        segment of its area with the same medium; an RF or IoT sub line below a main line of
        its medium keeps the main line's. Undoable with project_undo. Returns {kind,
        element_id, medium, domain_address}."""
        require_project(ctx)
        if (line_id is None) == (segment_id is None):
            raise ToolError("pass exactly one of line_id and segment_id")

        def _set() -> dict[str, Any]:
            kind = "line" if line_id is not None else "segment"
            element_id = line_id if line_id is not None else segment_id
            assert element_id is not None
            details = project.element_details(kind, element_id)
            if details is None:
                raise ToolError(f"no {kind} with id {element_id}")
            if details.medium is None or not has_domain_address(details.medium):
                raise ToolError(f"a {kind} of medium TP or IP has no domain address")
            error = project.set_element_domain_address(kind, element_id, domain_address)
            if error:
                raise ToolError(error)
            details = project.element_details(kind, element_id)
            assert details is not None and details.medium is not None
            return {
                "kind": kind,
                "element_id": element_id,
                "medium": medium_name(details.medium),
                "domain_address": details.domain_address,
            }

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_move_device_to_segment(
        segment_id: int,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Move a device to a segment (``id`` from project_topology; a line's main segment is its
        ``main_segment_id``). Identify the device by ``node_id`` OR ``device_address`` (an
        individual address like "1.0.30"). Within its line it keeps its address, into another
        line it gets that line's lowest free one. A coupler moved to a main segment, also within
        its line, gets x.y.0 when that is free. Its hardware must support the segment's medium.
        Refused when a KNX Secure table of a device would outgrow what its application allows,
        e.g. because a device on no line so far becomes a sender (the error names the full
        device). Undoable with project_undo. Also takes a device whose product data is missing.
        Returns {node_id, name, individual_address, description}."""
        require_project(ctx)

        def _move() -> dict[str, Any]:
            device = require_device(
                project, node_id, device_address, include_unloaded=True
            )
            try:
                project.move_device_to_segment(device.node_id, segment_id)
            except MediumError as error:
                raise ToolError(str(error)) from error
            except ValueError as error:
                raise ToolError(str(error)) from error
            return _device_dict(
                require_device(project, device.node_id, include_unloaded=True)
            )

        return ctx.run_locked(_move)

    @tool("write", edits_project=True)
    def project_unlink_device(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Take a device off its line, as "Unlink" in the topology does: it is on no line and has
        no individual address then (its additional addresses lose theirs too); the topology lists
        it under "Unassigned". Identify it by ``node_id`` OR ``device_address`` (an individual
        address like "1.0.30"). A device already on no line stays as it is. To put it on a line
        again, use project_move_device_to_segment or project_set_individual_address. Undoable
        with project_undo (one step). Also takes a device whose product data is missing. Returns
        {node_id, name, individual_address, description, segment_id}; security_tables_too_small
        as for project_remove_device."""
        require_project(ctx)

        def _unlink() -> dict[str, Any]:
            with project.noticing_outgrown() as outgrown:
                data = unlink_device(project, node_id, device_address)
            return {**data, **outgrown_tables(outgrown)}

        return ctx.run_locked(_unlink)

    @tool("write", edits_project=True)
    def project_park_device(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Clear a device's device number, as "Park" in the topology does: it keeps its line and
        segment but has no individual address then, shown as its line's address with "-"
        ("1.5.87" becomes "1.5.-"); its additional addresses keep theirs. Identify it by
        ``node_id`` OR ``device_address`` (an individual address like "1.0.30"). A device
        without a device number, or on no line, stays as it is. To give it a number again, use
        project_set_individual_address. Undoable with project_undo (one step). Also takes a
        device whose product data is missing. Returns {node_id, name, individual_address,
        description, segment_id, line}: ``line`` is its line's address ("1.5"); security_tables_too_small as for project_remove_device."""
        require_project(ctx)

        def _park() -> dict[str, Any]:
            with project.noticing_outgrown() as outgrown:
                data = park_device(project, node_id, device_address)
            return {**data, **outgrown_tables(outgrown)}

        return ctx.run_locked(_park)

    @tool("write", edits_project=True)
    def project_move_line(line_id: int, area_id: int) -> dict[str, Any]:
        """Move a sub line (``id`` from project_topology; not a main line x.0) into another area
        (an area's ``id``), as its "Move to" does. It keeps its line number when that is free
        there, else gets the lowest free one; its devices keep their device numbers, so their
        individual addresses change with it (program them afterwards). An RF, PL or IoT main
        line takes only lines of its medium, an IP or IoT line needs an IP main line (or IP
        backbone in area 0); an area has at most 16 lines. Its main segment takes the domain
        address of the area's main line when it has the same medium, else gets a new one (none
        on TP or IP). Couplers on it are checked where they end up. Refused when a KNX Secure
        table of a device would outgrow what its application allows (the error names the
        device). Undoable with project_undo (one step). Returns the line as project_topology lists it, with ``area_id`` and its
        ``address`` ("area.line")."""
        require_project(ctx)

        def _move() -> dict[str, Any]:
            reason = project.move_line(line_id, area_id)
            if reason:
                raise ToolError(reason)
            return _moved_line(line_id)

        return ctx.run_locked(_move)

    @tool("write", edits_project=True)
    def project_move_segment(segment_id: int, line_id: int) -> dict[str, Any]:
        """Move a sub-segment (``id`` from project_topology's ``segments``; not a main segment)
        onto another line (a line's ``id``, a main line x.0 or the backbone included), as its
        "Move to" does. It gets the line's lowest free segment number. Its devices keep their
        device numbers unless one of them is taken in that line: then each whose number is
        taken gets the line's lowest free one (none when the line is full); devices with
        additional addresses get them again there. The line must allow the segment's medium (TP
        or RF below TP, TP, RF or IoT below IP, nothing below RF, PL or IoT) and hold at most
        128 segments; segment couplers on it are checked where they end up. Refused when a KNX
        Secure table of a device would outgrow what its application allows (the error names the
        device). Nothing changes on its own line. Undoable with project_undo (one step). Returns the target line as
        project_topology lists it, with ``area_id`` and its ``address``."""
        require_project(ctx)

        def _move() -> dict[str, Any]:
            reason = project.move_segment(segment_id, line_id)
            if reason:
                raise ToolError(reason)
            return _moved_line(line_id)

        return ctx.run_locked(_move)

    def _moved_line(line_id: int) -> dict[str, Any]:
        line = project.find_line(line_id)
        if line is None:
            raise ToolError(f"no line with id {line_id}")
        area = next((a for a in project.get_areas() if a.id == line.area_id), None)
        number = area.area_number if area is not None else "?"
        return {
            **_line_entry(line),
            "area_id": line.area_id,
            "address": f"{number}.{line.line_number}",
        }

    # --- group address mutations ------------------------------------------

    @tool("write", edits_project=True)
    def project_create_group_address(
        address: str | None = None, name: Name = "", dpt: str | None = None
    ) -> dict[str, Any]:
        """Create a project group address. address follows project_info's group_address_style
        (e.g. "1/2/3"); omit it for the next free address. An address in use is refused, and the
        message names the group address that has it, with its id. ``dpt`` sets its datapoint type right
        away, as project_set_group_address_dpt takes it ("1.001" or "DPST-1-1"); the address and
        its type are then one undo step, and a type that cannot be parsed or that the KNX master data
        does not have creates nothing.
        Returns {group_address_id, address, name, datapoint_type}, or only {group_address_id} if
        the created row cannot be read. Pass group_address_id to group address and linking tools.
        Undoable with project_undo; hardware changes require linking com-objects and programming
        their devices."""
        require_project(ctx)

        def _create() -> dict[str, Any]:
            try:
                check_datapoint_type(ctx, dpt)
                ga_id = project.create_group_address(address, name, dpt)
            except ValueError as e:
                raise ToolError(str(e)) from e
            if ga_id is None:
                raise ToolError(
                    f"could not create group address {address!r} (invalid for the project's style)"
                )
            g = project.get_group_address(ga_id)
            if g is None:
                return {"group_address_id": ga_id}
            return {
                "group_address_id": g.id,
                "address": g.address,
                "name": g.name,
                "datapoint_type": g.datapoint_type,
            }

        return ctx.run_locked(_create)

    @tool("write", edits_project=True)
    def project_rename_group_address(
        name: Name,
        group_address_id: int | None = None,
        group_address: str | None = None,
    ) -> dict[str, Any]:
        """Rename a project group address. Identify it by ``group_address_id`` (id from
        project_list_group_addresses) OR ``group_address`` (a printed address like "10/1/2" in the
        project's style); pass exactly one. Undoable with project_undo. Returns {id, address,
        name}."""

        def _rename() -> dict[str, Any]:
            ga_id = _require_group_address_id(group_address_id, group_address)
            project.rename_group_address(ga_id, name)
            g = project.get_group_address(ga_id)
            if g is None:
                raise ToolError(f"no group address with id {ga_id}")
            return {"id": g.id, "address": g.address, "name": g.name}

        return ctx.run_locked(_rename)

    def _group_ranges() -> list[dict[str, Any]]:
        """Flatten the group-range tree (main/middle groups) with parent ids."""
        out: list[dict[str, Any]] = []

        def _walk(nodes: list[Any], parent_id: int | None, depth: int) -> None:
            for r in nodes:
                out.append(
                    {
                        "id": r.id,
                        "address": r.address or "",
                        "name": r.name or "",
                        "description": r.description or "",
                        "parent_id": parent_id,
                        "depth": depth,
                        "security": r.security_mode or "Auto",
                        "security_forced_by": _forced_dict(r.forced_by),
                        "written_by_another_program": r.written_by_another_program,
                        "written_by_another_program_from": _written_from_dict(
                            r.written_by_another_program_from
                        ),
                    }
                )
                _walk(r.children, r.id, depth + 1)

        _walk(project.get_group_range_tree(), None, 0)
        return out

    @tool("read")
    def project_list_group_ranges(name_contains: str | None = None) -> dict[str, Any]:
        """List the group-address folders (main and middle groups), optionally filtering names by
        a case-insensitive substring. Returns {items, count}; each item has {id, address, name,
        description, parent_id, depth, security, security_forced_by, written_by_another_program,
        written_by_another_program_from} (depth 0 = main group; name and description are ""
        when unset, parent_id is null for main groups; security is its own mode, Auto, On or
        Off, and security_forced_by the group above it that overrides it, see
        project_set_group_range_security; written_by_another_program its own mark, see
        project_set_group_range_written_by_another_program, and
        written_by_another_program_from the group above it that marks it so,
        {group_range_id, name} or null). Pass ``id`` as group_range_id to
        project_rename_group_range."""

        def _read() -> list[dict[str, Any]]:
            needle = (name_contains or "").lower()
            return [
                r for r in _group_ranges() if not needle or needle in r["name"].lower()
            ]

        return _items(ctx.run_locked(_read))

    @tool("write", edits_project=True)
    def project_rename_group_range(group_range_id: int, name: Name) -> dict[str, Any]:
        """Rename a group-address folder (main or middle group). Pass id from
        project_list_group_ranges as group_range_id. Undoable with project_undo. Returns
        {id, address, name}."""
        require_project(ctx)

        def _rename() -> dict[str, Any]:
            if not any(r["id"] == group_range_id for r in _group_ranges()):
                raise ToolError(f"no group range with id {group_range_id}")
            project.rename_group_range(group_range_id, name.strip())
            found = next(r for r in _group_ranges() if r["id"] == group_range_id)
            return {
                "id": found["id"],
                "address": found["address"],
                "name": found["name"],
            }

        return ctx.run_locked(_rename)

    def _function_ids() -> set[int]:
        ids: set[int] = set()

        def _walk(nodes: list[Any]) -> None:
            for s in nodes:
                ids.update(f.id for f in s.functions)
                _walk(s.children)

        _walk(project.get_space_tree())
        return ids

    @tool("write", edits_project=True)
    def project_rename_function(function_id: int, name: Name) -> dict[str, Any]:
        """Rename a building function (a function placed in a room). Pass a function ``id`` from
        project_spaces as function_id. Undoable with project_undo. Returns {function_id, name}."""
        require_project(ctx)

        def _rename() -> dict[str, Any]:
            if function_id not in _function_ids():
                raise ToolError(f"no function with id {function_id}")
            project.rename_function(function_id, name.strip())
            return {"function_id": function_id, "name": name.strip()}

        return ctx.run_locked(_rename)

    @tool("write", edits_project=True)
    def project_set_group_address_dpt(
        dpt: str | None,
        group_address_id: int | None = None,
        group_address: str | None = None,
    ) -> dict[str, Any]:
        """Set a project group address's datapoint type, or clear it with dpt=null. Identify it by
        ``group_address_id`` (id from project_list_group_addresses) OR ``group_address`` (a printed
        address like "10/1/2" in the project's style); pass exactly one. dpt accepts dotted codes
        such as "1.001" or DPST tokens such as "DPST-1-1" and is stored as a DPST token; one
        the KNX master data does not have is refused.
        Returns {id, address, datapoint_type}, and only when there are any size_mismatches: the
        linked group objects of another size than the new type, as project_health finds them. The
        type is set all the same; tell the user. Each is {group_address_id, group_address,
        datapoint_type, datapoint_type_size, node_id, individual_address, com_object_ref_id,
        com_object_number, com_object_name, object_size}.
        Undoable with project_undo; this updates project
        metadata used for value encoding/decoding without programming hardware."""

        def _set() -> dict[str, Any]:
            ga_id = _require_group_address_id(group_address_id, group_address)
            try:
                check_datapoint_type(ctx, dpt)
                with project.noticing_size_mismatches() as mismatches:
                    project.set_group_address_dpt(ga_id, dpt)
            except ValueError as e:
                raise ToolError(str(e)) from e
            g = project.get_group_address(ga_id)
            if g is None:
                raise ToolError(f"no group address with id {ga_id}")
            return {
                "id": g.id,
                "address": g.address,
                "datapoint_type": g.datapoint_type,
                **size_mismatches(mismatches),
            }

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_set_group_address_security(
        mode: str,
        group_address_id: int | None = None,
        group_address: str | None = None,
    ) -> dict[str, Any]:
        """Set a group address' KNX Data Secure mode (its "Security"): "On" (Forced on: secured,
        generates a key; every linked device must be commissioned securely, and every tunnel it
        is assigned to secured and of such a device), "Off" (Forced off: not secured), or "Auto" (Automatic: secured while every linked device is commissioned
        securely). A main or middle group forcing On or Off overrides it (see
        project_set_group_range_security); the mode set here then counts once no group does. A
        password-protected project is needed to store a generated key. Identify the group address
        by ``group_address_id`` (id from project_list_group_addresses) OR ``group_address`` (a
        printed address like "10/1/2" in the project's style); pass exactly one. Refused when a
        KNX Secure table of a linked device would outgrow what its application allows (the
        error names the device). Returns {id, address, secured}."""
        from xknxeditor.proj import GroupAddressSecurityError, ProjectPasswordRequired

        if mode not in ("Auto", "On", "Off"):
            raise ToolError('mode must be "Auto", "On" or "Off"')

        def _set() -> dict[str, Any]:
            ga_id = _require_group_address_id(group_address_id, group_address)
            try:
                project.set_group_address_security(ga_id, mode)
            except ProjectPasswordRequired as e:
                raise ToolError("set a project password first") from e
            except GroupAddressSecurityError as e:
                raise ToolError(str(e)) from e
            g = project.get_group_address(ga_id)
            if g is None:
                raise ToolError(f"no group address with id {ga_id}")
            return {"id": g.id, "address": g.address, "secured": g.data_secure}

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_set_group_range_security(
        group_range_id: int, mode: Literal["Auto", "On", "Off"]
    ) -> dict[str, Any]:
        """Set the "Security" of a main or middle group (id from project_list_group_ranges):
        "On" (Forced on) secures and "Off" (Forced off) unsecures every group address and group
        below it, whatever their own mode; the nearest forcing group above an address decides.
        "Auto" (Automatic) gives them back their own modes, which stay stored meanwhile. "On"
        needs every device linked below it commissioned securely, every tunnel an address below it
        is assigned to secured and of such a device, and a password-protected project for the
        keys it generates. Refused when a KNX Secure table of a linked device
        would outgrow what its application allows (the error names the device). Undoable with
        project_undo. Returns the group as
        project_list_group_ranges lists it, with ``secured``: the addresses below it secured
        now."""
        from xknxeditor.proj import GroupAddressSecurityError, ProjectPasswordRequired

        require_project(ctx)

        def _set() -> dict[str, Any]:
            if not any(r["id"] == group_range_id for r in _group_ranges()):
                raise ToolError(f"no group range with id {group_range_id}")
            try:
                project.set_group_range_security(group_range_id, mode)
            except ProjectPasswordRequired as e:
                raise ToolError("set a project password first") from e
            except GroupAddressSecurityError as e:
                raise ToolError(str(e)) from e
            found = next(r for r in _group_ranges() if r["id"] == group_range_id)
            node = _range_node(group_range_id)
            secured = sorted(ga.text for ga in _addresses_below(node) if ga.data_secure)
            return {**found, "secured": secured}

        return ctx.run_locked(_set)

    def _range_node(group_range_id: int) -> Any:
        def _find(nodes: list[Any]) -> Any:
            for r in nodes:
                if r.id == group_range_id:
                    return r
                found = _find(r.children)
                if found is not None:
                    return found
            return None

        return _find(project.get_group_range_tree())

    def _addresses_below(node: Any) -> list[Any]:
        if node is None:
            return []
        found = list(node.group_addresses)
        for child in node.children:
            found.extend(_addresses_below(child))
        return found

    @tool("write", edits_project=True)
    def project_set_group_address_central(
        central: bool,
        group_address_id: int | None = None,
        group_address: str | None = None,
    ) -> dict[str, Any]:
        """Mark a group address as central or not (its "Central" checkbox): a central group
        address is reused, not copied, when devices or groups are copied within the project. It
        changes nothing on the bus. Identify the group address by ``group_address_id`` OR
        ``group_address`` (a printed address like "10/1/2"); pass exactly one. Undoable with
        project_undo. Returns the fields project_list_group_addresses lists."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            ga_id = _require_group_address_id(group_address_id, group_address)
            project.set_group_address_central(ga_id, central)
            g = project.get_group_address(ga_id)
            if g is None:
                raise ToolError(f"no group address with id {ga_id}")
            return _ga_dict(g)

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_move_group_address(
        group_range_id: int,
        group_address_id: int | None = None,
        group_address: str | None = None,
    ) -> dict[str, Any]:
        """Move a group address into another group, as its "Move to" does: ``group_range_id`` is
        a middle group (a main group in the two-level style, any range in the Free style; ids
        from project_list_group_ranges). It keeps its number within the group when that is free
        there (in the Free style its address, when the range spans it), else it gets the lowest
        free one; its links move with it and, when its address changes, the linked devices
        need a download of their group communication. Refused, naming the device, when the
        Security forced there (see project_set_group_range_security) does not allow its links.
        Identify the group address by ``group_address_id`` OR ``group_address`` (a printed
        address like "10/1/2"). Undoable with project_undo. Returns the fields
        project_list_group_addresses lists, with the new address."""
        require_project(ctx)

        def _move() -> dict[str, Any]:
            ga_id = _require_group_address_id(group_address_id, group_address)
            reason = project.move_group_address(ga_id, group_range_id)
            if reason:
                raise ToolError(reason)
            g = project.get_group_address(ga_id)
            if g is None:
                raise ToolError(f"no group address with id {ga_id}")
            return _ga_dict(g)

        return ctx.run_locked(_move)

    @tool("write", edits_project=True)
    def project_move_group_range(
        group_range_id: int, parent_id: int | None = None
    ) -> dict[str, Any]:
        """Move a group with its group addresses, as its "Move to" does (ids from
        project_list_group_ranges). Three-level style: a middle group below the main group
        ``parent_id``; it keeps its number when that is free there, else it gets the lowest
        free one. Free style: a range into the range ``parent_id``, or to the top without it;
        it keeps its addresses when they fit there (within the new parent, beside its ranges),
        else it goes to the next place it fits. Its group addresses change with it and the
        linked devices need a download of their group communication. Refused, naming the
        device, when the Security forced there (see project_set_group_range_security) does not
        allow a link below it. Undoable with project_undo. Returns the moved group as
        project_list_group_ranges lists it."""
        require_project(ctx)

        def _move() -> dict[str, Any]:
            reason = project.move_group_range(group_range_id, parent_id)
            if reason:
                raise ToolError(reason)
            found = next(
                (r for r in _group_ranges() if r["id"] == group_range_id), None
            )
            if found is None:
                raise ToolError(f"no group range with id {group_range_id}")
            return found

        return ctx.run_locked(_move)

    @tool("destructive", edits_project=True)
    def project_remove_group_address(
        group_address_id: int | None = None, group_address: str | None = None
    ) -> dict[str, Any]:
        """Remove a project group address and its links. Identify it by ``group_address_id`` (id
        from project_list_group_addresses) OR ``group_address`` (a printed address like "10/1/2" in
        the project's style); pass exactly one. Undoable with project_undo; program affected devices
        to remove links on the bus. Returns {status: "removed", group_address_id, lost_links?},
        with group_address_id as a string; security_tables_too_small as for project_remove_device.
        lost_links, only when it had links: [{node_id, com_object_ref_id, group_address_id,
        address, is_sending, acknowledges?}], also of objects the device's parameters hide.
        To link them again, call project_link_com_object with these for each, in this order, with
        the new or another group address; acknowledges, on Powerline only, goes to
        project_set_com_object_acknowledgement."""

        def _remove() -> dict[str, Any]:
            ga_id = _require_group_address_id(group_address_id, group_address)
            lost = lost_with_group_addresses(project, [ga_id])
            with project.noticing_outgrown() as outgrown:
                project.remove_group_address(ga_id)
            return {
                "status": "removed",
                "group_address_id": str(ga_id),
                **lost,
                **outgrown_tables(outgrown),
            }

        return ctx.run_locked(_remove)

    def _group_address_ids_of(
        group_address_ids: list[int] | None, group_addresses: list[str] | None
    ) -> list[int]:
        require_project(ctx)
        return require_group_address_ids(project, group_address_ids, group_addresses)

    @tool("write", edits_project=True)
    def project_move_group_addresses(
        group_range_id: int,
        group_address_ids: list[int] | None = None,
        group_addresses: list[str] | None = None,
    ) -> dict[str, Any]:
        """Move several group addresses into another group in one undo step, as dragging the
        selected ones in the Group Addresses tree does; each as project_move_group_address does,
        in the order given (those given by id first). Either all are moved or none: when some
        cannot be (no free address left, KNX Data Secure, a linked device being programmed), the
        error names them and why. Those already in the group stay as they are. Pass
        ``group_address_ids`` (ids from project_list_group_addresses) and/or ``group_addresses``
        (printed addresses like "10/1/2"). Undoable with project_undo. Returns
        {group_addresses: [{id, address}]} with the new addresses."""

        def _move() -> dict[str, Any]:
            ids = _group_address_ids_of(group_address_ids, group_addresses)
            _find_group_range(group_range_id)
            reason = project.move_group_addresses(ids, group_range_id)
            if reason:
                raise ToolError(reason)
            addresses = {g.id: g.address for g in project.group_addresses}
            return {
                "group_addresses": [{"id": i, "address": addresses[i]} for i in ids]
            }

        return ctx.run_locked(_move, timeout=_SLOW)

    def _find_group_range(group_range_id: int) -> None:
        if all(r["id"] != group_range_id for r in _group_ranges()):
            raise ToolError(f"no group range with id {group_range_id}")

    @tool("destructive", edits_project=True)
    def project_remove_group_addresses(
        group_address_ids: list[int] | None = None,
        group_addresses: list[str] | None = None,
    ) -> dict[str, Any]:
        """Remove several project group addresses with their links in one undo step, as "Delete"
        on the selected ones in the Group Addresses tree does. Either all are removed or none
        (when a linked device is being programmed). Pass ``group_address_ids`` (ids from
        project_list_group_addresses) and/or ``group_addresses`` (printed addresses like
        "10/1/2"). project_list_group_addresses with without_link tells what else uses an address.
        Undoable with project_undo; program affected devices to remove links on the
        bus. Returns {removed_group_address_ids, removed_links, lost_links?}: removed_links is the
        number of group object links removed with them, lost_links names them as
        project_remove_group_address does."""

        def _remove() -> dict[str, Any]:
            ids = _group_address_ids_of(group_address_ids, group_addresses)
            links = project.group_address_link_count(ids)
            lost = lost_with_group_addresses(project, ids)
            reason = project.remove_group_addresses(ids)
            if reason:
                raise ToolError(reason)
            return {"removed_group_address_ids": ids, "removed_links": links, **lost}

        return ctx.run_locked(_remove, timeout=_SLOW)

    @tool("write", edits_project=True)
    def project_set_group_addresses_dpt(
        dpt: str | None,
        group_address_ids: list[int] | None = None,
        group_addresses: list[str] | None = None,
    ) -> dict[str, Any]:
        """Set the datapoint type of several project group addresses in one undo step, or clear it
        with dpt=null, as "Set Data Type" on the selected ones in the Group Addresses tree does.
        Either all get it or none. dpt as for project_set_group_address_dpt. Pass
        ``group_address_ids`` (ids from project_list_group_addresses) and/or ``group_addresses``
        (printed addresses like "10/1/2"). Undoable with project_undo. Returns
        {updated_group_address_ids, datapoint_type} with the stored token, and size_mismatches as
        project_set_group_address_dpt, of those whose type changed."""

        def _set() -> dict[str, Any]:
            ids = _group_address_ids_of(group_address_ids, group_addresses)
            try:
                check_datapoint_type(ctx, dpt)
            except ValueError as e:
                raise ToolError(str(e)) from e
            with project.noticing_size_mismatches() as mismatches:
                reason = project.set_group_addresses_dpt(ids, dpt)
            if reason:
                raise ToolError(reason)
            return {
                "updated_group_address_ids": ids,
                "datapoint_type": normalize_datapoint_type(dpt),
                **size_mismatches(mismatches),
            }

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_link_group_addresses(pairs: list[GroupAddressLink]) -> dict[str, Any]:
        """Link group objects to existing group addresses in one project_undo step.
        Each pair needs com_object_ref_id from project_list_com_objects, node_id OR
        device_address (like "1.1.30"), and group_address_id OR group_address (like
        "1/2/3"). All are resolved before editing. The first link sends and subsequent
        links keep that sender. To create a new address per pair of objects use
        project_link_com_objects.

        Returns linked (new links), errors (including skipped duplicates and refused
        links), and already_linked [{index, group_address_id}] for links present before
        the call. Optional warnings give the zero-based pair index and hidden: true
        for objects hidden by parameters and/or dpt_mismatch {com_object, group_address}
        for differing data point types. Both still link. unsecured_group_address_ids
        lists automatically secured addresses put in the clear, when any."""
        require_project(ctx)

        def _link() -> dict[str, Any]:
            specs: list[tuple[ComObject, int]] = []
            already_linked: list[dict[str, int]] = []
            hidden: set[int] = set()
            for index, pair in enumerate(pairs):
                device = _require_device(pair.node_id, pair.device_address)
                ga_id = _require_group_address_id(
                    pair.group_address_id, pair.group_address
                )
                co = device.find_com_object(pair.com_object_ref_id)
                if co is None:
                    raise ToolError(no_com_object(device, pair.com_object_ref_id))
                if com_object_hidden(device, co.id):
                    hidden.add(index)
                if co.db_id is not None and any(
                    link.group_address_id == ga_id
                    for link in project.get_links_for_com_object(co.db_id)
                ):
                    already_linked.append({"index": index, "group_address_id": ga_id})
                specs.append((co, ga_id))

            with project.noticing_unsecured() as unsecured:
                linked, errors = BulkEdits(ctx.api).mass_link_group_addresses(specs)
            # The first link can supply the DPT of an untyped address in this call.
            warnings: list[dict[str, Any]] = []
            for index, (co, ga_id) in enumerate(specs):
                annotations = _link_annotations(
                    co.dpt.token,
                    co.dpt.code,
                    project.group_address_dpt(ga_id),
                    False,
                    [],
                    ga_id,
                )
                if index in hidden:
                    annotations["hidden"] = True
                if annotations:
                    warnings.append({"index": index, **annotations})
            return {
                "linked": linked,
                "errors": errors,
                "already_linked": already_linked,
                **({"warnings": warnings} if warnings else {}),
                **unsecured_ids(unsecured),
            }

        return ctx.run_locked(_link, timeout=300.0)

    @tool("write", edits_project=True)
    def project_link_com_object(
        com_object_ref_id: str,
        node_id: int | None = None,
        device_address: str | None = None,
        group_address_id: int | None = None,
        group_address: str | None = None,
        is_sending: bool | None = None,
    ) -> dict[str, Any]:
        """Create an undoable project link between a device com-object and a group address. The
        device is identified by ``node_id`` (from project_list_devices) OR ``device_address`` (an
        individual address like "1.0.30"); the group address by ``group_address_id`` (from
        project_list_group_addresses) OR ``group_address`` (a printed address like "10/1/2" in the
        project's style). Pass exactly one of each pair. ``com_object_ref_id`` is the object's
        ``ref_id`` from project_list_com_objects (linkable=true).

        ``is_sending`` marks the group address an object sends on. A linked group object always
        sends on exactly one of its group addresses: its first link is the sending one whatever
        ``is_sending`` says, and true makes the new link the sending one in place of the object's
        current one. Leave it out or pass false to add a further, not sending link. This does not
        change the object's flags. Refused when a KNX Secure table of a device on the group address
        would outgrow what its application allows (the error names the device).
        Returns {link_id, node_id,
        com_object_ref_id, com_object_db_id, group_address_id, is_sending, already_linked} plus, when
        relevant, ``dpt_mismatch`` ({com_object, group_address} — the GA keeps its own DPT, so the
        DPT metadata differs; verify compatibility) and ``replaced_sending_group_address_ids``
        (the group addresses the object sent to before the new sending link took over),
        ``unsecured_group_address_ids`` (the group addresses KNX Data Secure secured automatically
        that communicate in the clear because of the link, as it brings a device that is not
        commissioned securely to them: tell the user, project_undo secures them again), and
        ``hidden: true`` when the device's parameters currently hide the object (the link is kept,
        but the application does not use the object until a parameter shows it; check the
        activating parameter).
        Linking the same pair again is idempotent (``already_linked: true``, no duplicate,
        existing sending marker returned unchanged even if ``is_sending`` differs: to send on a
        group address that is linked already, use project_set_com_object_sending). Pass
        link_id as project_unlink_com_object's assignment_id. Program the device to apply the link on
        the bus."""
        require_project(ctx)

        def _link() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            ga_id = _require_group_address_id(group_address_id, group_address)
            co = device.find_com_object(com_object_ref_id)
            if co is None:
                raise ToolError(no_com_object(device, com_object_ref_id))
            if co.db_id is None:
                raise ToolError(
                    f"com-object {com_object_ref_id!r} is not instantiated in the project and "
                    "cannot be linked (only com-objects with linkable=true can be linked)"
                )
            result = perform_link(
                project,
                device.node_id,
                com_object_ref_id,
                co,
                ga_id,
                is_sending,
                hidden=com_object_hidden(device, com_object_ref_id),
            )
            if result is None:
                raise ToolError(
                    f"could not link com-object to group address {ga_id} "
                    "(check the group address id exists; a group address with Security On "
                    "only takes devices commissioned securely)"
                )
            return result

        return ctx.run_locked(_link)

    @tool("write", edits_project=True)
    def project_set_com_object_sending(
        com_object_ref_id: str,
        node_id: int | None = None,
        device_address: str | None = None,
        group_address_id: int | None = None,
        group_address: str | None = None,
    ) -> dict[str, Any]:
        """Choose which of its linked group addresses a device com-object sends on ("Sending
        Group Address" in the menu of a linked group address in the GUI). The device is
        identified by ``node_id`` (from project_list_devices) OR ``device_address`` (an individual
        address like "1.0.30"); the group address by ``group_address_id`` (from
        project_list_group_addresses) OR ``group_address`` (a printed address like "10/1/2" in the
        project's style). Pass exactly one of each pair. ``com_object_ref_id`` is the object's
        ``ref_id`` from project_list_com_objects; its links there show which one sends now.

        The object then sends on this group address only; it keeps its other links and receives
        on them. One undo step; the device's group communication counts as not loaded until it is
        programmed. An object that sends on the group address already is left as it is, without
        an undo step. A pair that is not linked is an error (project_link_com_object links it),
        and so is a device that is being programmed, a KNX Secure device whose security tables
        cannot hold the sender, and an object whose sending address the device's plug-in
        configuration decides on (Busch-Jaeger RCP: use project_rcp_edit; Gira SmartSensor: an
        internal group sends, see internal_unlink of project_gira_smartsensor_edit).
        Returns {node_id, com_object_ref_id, group_address_id, link_id, is_sending} plus, when
        relevant, ``replaced_sending_group_address_ids`` (the group address the object sent on
        before), ``dpt_mismatch`` and ``hidden`` as project_link_com_object does. Program the
        device to apply it on the bus."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            device = _require_device(node_id, device_address)
            ga_id = _require_group_address_id(group_address_id, group_address)
            return perform_set_sending(project, device, com_object_ref_id, ga_id)

        return ctx.run_locked(_set)

    @tool("destructive", edits_project=True)
    def project_unlink_com_object(
        assignment_id: int | None = None,
        com_object_ref_id: str | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
        group_address_id: int | None = None,
        group_address: str | None = None,
    ) -> dict[str, Any]:
        """Remove an undoable project link, either by ``assignment_id`` — an ``id`` from
        project_get_ga_assignments, an ``assignment_id`` from project_get_com_object_links, or a
        ``link_id`` from project_link_com_object — OR by the linked pair: ``com_object_ref_id``
        (ref_id from project_list_com_objects) of the device ``node_id`` OR ``device_address``, and
        the group address ``group_address_id`` OR ``group_address`` (a printed address like
        "10/1/2"), one of each pair. Program the device to apply the removal on the bus.
        Returns {status, assignment_id}; security_tables_too_small as for project_remove_device."""
        require_project(ctx)
        by_pair = (
            com_object_ref_id,
            node_id,
            device_address,
            group_address_id,
            group_address,
        )
        if (assignment_id is None) == all(v is None for v in by_pair):
            raise ToolError(
                "pass assignment_id, or com_object_ref_id with its device and group address"
            )

        def _unlink() -> dict[str, Any]:
            link_id = assignment_id
            if link_id is None:
                if com_object_ref_id is None:
                    raise ToolError(
                        "com_object_ref_id is needed to unlink by the linked pair"
                    )
                device = _require_device(node_id, device_address)
                ga_id = _require_group_address_id(group_address_id, group_address)
                link_id = link_id_between(project, device, com_object_ref_id, ga_id)
            with project.noticing_outgrown() as outgrown:
                perform_unlink(project, link_id)
            return {
                "status": "unlinked",
                "assignment_id": str(link_id),
                **outgrown_tables(outgrown),
            }

        return ctx.run_locked(_unlink)

    @tool("destructive", edits_project=True)
    def project_unlink_com_objects(
        assignment_ids: list[int] | None = None,
        com_object_ref_ids: list[str] | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Remove several links between group objects and group addresses in one undo step. Pass
        either ``assignment_ids`` as project_unlink_com_object takes them (ids from
        project_get_ga_assignments or project_get_com_object_links), as "Remove Links" on the
        selected objects of a group address does in the GUI, or ``com_object_ref_ids`` (ref_ids
        from project_list_com_objects) of the device ``node_id`` OR ``device_address`` to remove
        all links of these objects, as "Remove Links" in the Group Objects tab does. Either all are
        removed or none: when some cannot be (a device being programmed), the error names them and
        why. Undoable with project_undo; program the affected devices to apply it on the bus.
        Returns {removed_assignment_ids}, empty when the objects have no links;
        security_tables_too_small as for project_remove_device."""
        require_project(ctx)
        by_object = (com_object_ref_ids, node_id, device_address)
        if (assignment_ids is None) == all(v is None for v in by_object):
            raise ToolError(
                "pass assignment_ids, or com_object_ref_ids with their device"
            )

        def _unlink() -> dict[str, Any]:
            if assignment_ids is None:
                device = _require_device(node_id, device_address)
                refs = com_object_ref_ids or []
                check_com_objects(device, refs)
                link_ids = [
                    link.id
                    for ref in dict.fromkeys(refs)
                    if (co := device.find_com_object(ref)) and co.db_id is not None
                    for link in project.get_links_for_com_object(co.db_id)
                ]
            else:
                link_ids = list(dict.fromkeys(assignment_ids))
                if not link_ids:
                    raise ToolError("pass assignment_ids")
            unknown = [i for i in link_ids if not project.has_link(i)]
            if unknown:
                raise ToolError(
                    f"no link with id {unknown}; see project_get_com_object_links or "
                    "project_get_ga_assignments"
                )
            with project.noticing_outgrown() as outgrown:
                reason = project.remove_links(link_ids)
            if reason:
                raise ToolError(reason)
            return {"removed_assignment_ids": link_ids, **outgrown_tables(outgrown)}

        return ctx.run_locked(_unlink, timeout=_SLOW)

    # --- undo / redo / history --------------------------------------------

    @tool("write", edits_project=True)
    def project_undo() -> dict[str, Any]:
        """Undo the last undoable project edit. Returns {undone: bool, project_revision}
        with the revision after the call. Steps go back in
        order, the newest first (project_jump_to goes back several at once): to take back an older
        one and keep what came after it, set its old values again. Bus programming, address
        assignment, and file replacements are outside project history and are not reverted. Fails
        for a step that a newer version of the editor made: only that one can undo it."""
        return ctx.run_project_edit(lambda: {"undone": project.undo()})

    @tool("write", edits_project=True)
    def project_redo() -> dict[str, Any]:
        """Redo the last undone project edit. Returns {redone: bool, project_revision}
        with the revision after the call."""
        return ctx.run_project_edit(lambda: {"redone": project.redo()})

    @tool("read")
    def project_history(
        since: str | None = None, offset: int = 0, limit: int | None = None
    ) -> dict[str, Any]:
        """Project edit history, newest first. Read a long one in parts with ``offset`` and
        ``limit``: ``total`` counts all steps (from ``since`` on), ``count`` those returned. An edit
        between two parts moves the entries. Returns {items, count, total}; each item has {id, label,
        reverted, origin, timestamp}. ``origin`` is "mcp" for edits started by an MCP tool,
        including queued operations and automatic recovery edits, or
        "user" for other edits, including older steps without a recorded origin.
        ``timestamp`` is when the step was made (ISO 8601 UTC, e.g. "2026-10-27T09:12:03Z").
        ``since`` (ISO 8601; without a time zone it is UTC) keeps only
        the steps made at or after it. Pass an item's ``id`` as project_jump_to's ``event_id``."""
        from datetime import UTC, datetime

        check_part(offset, limit)
        start: datetime | None = None
        if since is not None:
            try:
                start = datetime.fromisoformat(since.strip())
            except ValueError as exc:
                raise ToolError(
                    f"since {since!r} is no ISO 8601 date and time"
                ) from exc
            if start.tzinfo is None:
                start = start.replace(tzinfo=UTC)

        def _stamp(moment: datetime | None) -> str | None:
            if moment is None:
                return None
            return (
                moment.astimezone(UTC)
                .isoformat(timespec="seconds")
                .replace("+00:00", "Z")
            )

        def _read() -> dict[str, Any]:
            steps = [
                e
                for e in project.history()
                if start is None or (e.timestamp is not None and e.timestamp >= start)
            ]
            return list_part(
                steps,
                offset,
                limit,
                lambda e: {
                    "id": e.id,
                    "label": e.display_text,
                    "origin": e.origin,
                    "reverted": e.reverted,
                    "timestamp": _stamp(e.timestamp),
                },
            )

        return ctx.run_locked(_read)

    @tool("read")
    def project_log(
        contains: str | None = None, offset: int = 0, limit: int = 200
    ) -> dict[str, Any]:
        """The Project Log of a project imported from a .knxproj: who changed or downloaded what
        and when (the editor writes no entries; a project created here has none). Optionally only
        the entries whose date, user or comment contains ``contains`` (case-insensitive), from the
        ``offset``-th one on, at most ``limit``. Returns {items, count, total}; each item has
        {date, user_name, comment, decrypted, encrypted}: comment is the text when it could be
        decrypted (decrypted=true); null when it is stored encrypted and no decryption key is set
        (encrypted=true, as the Project Log shows "Encrypted"), else as stored. total counts the
        matching entries."""
        require_project(ctx)
        check_part(offset, limit)

        def _read() -> dict[str, Any]:
            needle = (contains or "").lower()
            rows: list[dict[str, Any]] = [
                {
                    "date": t.date,
                    "user_name": t.user_name,
                    "comment": None
                    if t.encrypted
                    else (
                        t.comment_plain if t.comment_plain is not None else t.comment
                    ),
                    "decrypted": t.comment_plain is not None,
                    "encrypted": t.encrypted,
                }
                for t in project.get_project_traces()
            ]
            if needle:
                rows = [
                    r
                    for r in rows
                    if any(
                        needle in str(r[key] or "").lower()
                        for key in ("date", "user_name", "comment")
                    )
                ]
            page = part_of(rows, offset, limit)
            return {"items": page, "count": len(page), "total": len(rows)}

        return ctx.run_locked(_read)

    @tool("write", edits_project=True)
    def project_jump_to(event_id: int, without_backup: bool = False) -> dict[str, Any]:
        """Move the project undo/redo cursor to a history entry, passing id from project_history as
        event_id, or 0 to undo every step. This reverts or reapplies project edits; bus changes and
        file replacements are outside this history.

        The steps after that entry stay in the history as reverted ones, but the next change
        deletes them from the project: an edit, and also the record of a download or of a serial
        number read from a device. So the project is saved as a backup first (kind "history", see
        backup_list), also when automatic backups are off, unless a backup of this project file has
        all its steps already; backup_restore brings them back. When the backup cannot be written, the jump is
        refused and nothing is changed: pass ``without_backup=true`` only after the user confirmed
        that the later steps are lost with the next change.

        Returns {status: "jumped", event_id, later_steps_backup, project_revision} with event_id
        as a string, the path of the backup with the later steps (null when none are left behind
        or without_backup was needed) and the revision after the jump."""
        from xknxeditor.app.plugins.backups.service import StepsChanged

        require_project(ctx)
        backups = ctx.backups
        if backups is None:
            raise ToolError("backups are not available")

        def _begin() -> StepRestore:
            if event_id != 0 and all(e.id != event_id for e in project.history()):
                raise ToolError(
                    f"no history entry with id {event_id}; see project_history"
                )
            return backups.begin_step(event_id)

        try:
            step = ctx.run_locked(_begin)
        except BackupError as exc:
            raise ToolError(str(exc)) from exc
        if step.job is not None:
            try:
                error = step.job.future.exception(timeout=_BACKUP_SECONDS)
            except TimeoutError as exc:
                raise ToolError(
                    f"the backup of the later steps was not written within {_BACKUP_SECONDS:g} s; "
                    "nothing was changed"
                ) from exc
            if error is not None and not without_backup:
                raise ToolError(
                    f"the later steps cannot be saved as a backup: {error}. Nothing was changed. "
                    "Pass without_backup=true only if the user explicitly confirmed that the next "
                    "change deletes them for good"
                ) from error

        def _jump() -> dict[str, Any]:
            backups.finish_step(step, without_backup=without_backup)
            return {
                "status": "jumped",
                "event_id": str(event_id),
                "later_steps_backup": str(step.kept.path) if step.kept else None,
            }

        try:
            return ctx.run_project_edit(_jump)
        except StepsChanged as exc:
            raise ToolError(f"{exc}; see project_history and try again") from exc


def register_project_model(mcp: FastMCP, ctx: McpContext) -> None:
    """Keep the project model after the integration tools in the tool list."""
    tool = make_tool(mcp, ctx)

    @tool("read")
    def home_assistant_project_model(section: str | None = None) -> dict[str, Any]:
        """The open project in xknxproject format. Inside Home Assistant the editor uses the
        version shown by home_assistant_status (xknxproject_format) if supported. Otherwise
        it uses its own version. Without ``section``: {info, counts} with the number of
        entries of each section. With ``section`` (one of communication_objects, devices,
        topology, locations, trades (not before xknxproject 3.11), group_addresses,
        group_ranges, functions, info): {section: its content}."""
        require_project(ctx)

        project = ctx.api.project

        def revision() -> tuple[int, int, tuple[int, str]]:
            return project.generation, project.revision, project.model_catalog_stamp

        def capture() -> tuple[ProjectModelSnapshot, tuple[int, int, tuple[int, str]]]:
            snapshot = project.capture_model_snapshot()
            if snapshot is None:
                raise ToolError("the project is still loading or has closed")
            return snapshot, revision()

        def accept(
            built: BuiltProjectModel, key: tuple[int, int, tuple[int, str]]
        ) -> tuple[str | None, str] | None:
            if project.loading or revision() != key:
                return None
            project.store_model_export_cache(built.export_cache)
            # An integration can reconnect with another version during the build.
            for integration in ctx.integrations:
                if destination := integration.project_format():
                    return destination
            return None, INSTALLED_VERSION

        # An edit during the build makes its result stale: build once more from the project as
        # it is then, so an ordinary edit does not fail the call.
        for _attempt in range(2):
            snapshot, key = ctx.run_locked(capture)
            built = snapshot.build(threading.Event())
            destination = ctx.run_locked(lambda: accept(built, key))  # noqa: B023
            if destination is not None:
                break
        else:
            raise ToolError("the project changed while its data was being built")
        target, version = destination
        model = adapt(built.data, target, version) if target is not None else built.data
        if section is None:
            return {
                "info": model["info"],
                "counts": {
                    key: len(value) for key, value in model.items() if key != "info"
                },
            }
        if section not in model:
            raise ToolError(f"unknown section {section!r}; one of {', '.join(model)}")
        return {section: model[section]}
