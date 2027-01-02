# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""MCP tools for the Busch-Jaeger (and ABB) touch panels: SmartTouch 7 and 10, IP-Touch 7 and
10, RoomTouch and FTS-Display. Their pages, rooms, floors, controls and functions are kept in the
device's parameters. They call the same service methods as the GUI, so
each change is one undo step with the same checks."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast, get_args

from editor_mcp.context import (
    HostPath,
    McpContext,
    make_tool,
    require_project,
    write_file,
)
from editor_mcp.tools.project import parameter_dict, require_device
from xknxeditor.app.plugins.project.smarttouch import parameter_rows
from xknxeditor.namespaces.intermediate import Access
from xknxeditor.vendor.smarttouch import ROOT

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.project.service import ProjectService

ItemKind = Literal[
    "main_homepage",
    "page",
    "floor",
    "room",
    "control",
    "alarm",
    "logic_function",
    "scene_actuator",
    "time_program",
    "rtc_internal",
]

# The list of functions of each kind of function.
_FUNCTION_LISTS = {
    "alarm": "alarms",
    "logic_function": "logic_functions",
    "scene_actuator": "scene_actuators",
    "time_program": "time_programs",
    "rtc_internal": "rtc_internals",
}

# What each edit_smarttouch action of project_batch needs besides the device.
EDIT_PARAMS: dict[str, tuple[str, ...]] = {
    "add": ("kind",),
    "rename": ("item_id", "name"),
    "move": ("item_id", "index"),
    "move_control": ("control_id", "position"),
    "resize_control": ("control_id", "columns"),
    "delete": ("item_id",),
    "set_alarms_enabled": ("enabled",),
    "set_parameter": ("ref_id", "value"),
    "copy": ("item_id", "target_id"),
    "cut": ("item_id", "target_id"),
    "add_favourite": ("control_id",),
    "rename_favourite": ("index", "name"),
    "delete_favourite": ("index",),
    "place_favourite": ("index", "page_id", "position"),
    "repair": (),
    "set_mounting": ("vertical",),
}
_OPTIONAL_PARAMS: dict[str, tuple[str, ...]] = {
    "add": ("parent_id", "name", "function_code", "position"),
    "move": ("parent_id",),
    "resize_control": ("rows",),
    "copy": ("position",),
    "cut": ("position",),
    "add_favourite": ("name",),
}
# All each action takes besides the device.
ACTION_PARAMS = {
    action: (*required, *_OPTIONAL_PARAMS.get(action, ()))
    for action, required in EDIT_PARAMS.items()
}
# The param of an action that is true or false (project_batch refuses anything else).
BOOLEANS = {"set_alarms_enabled": "enabled", "set_mounting": "vertical"}


def add_item(
    project: ProjectService,
    node_id: int,
    kind: ItemKind,
    parent_id: int = ROOT,
    name: str | None = None,
    function_code: int | None = None,
    position: int | None = None,
) -> int:
    """Add an item of ``kind`` to the panel; returns its id."""
    match kind:
        case "main_homepage":
            return project.smarttouch_add_main_homepage(node_id)
        case "page":
            return project.smarttouch_add_page(node_id, parent_id, name)
        case "floor":
            return project.smarttouch_add_floor(node_id, name)
        case "room":
            return project.smarttouch_add_room(node_id, parent_id, name)
        case "control":
            if function_code is None or position is None:
                raise ValueError("a control needs function_code and position")
            return project.smarttouch_add_control(
                node_id, parent_id, function_code, position, name
            )
        case _:
            return project.smarttouch_add_function(node_id, _FUNCTION_LISTS[kind], name)


def _item_name(panel: object, item_id: int) -> str | None:
    """The name of the item ``item_id`` in what ``ProjectService.smarttouch`` returns."""
    if isinstance(panel, dict):
        entry = cast("dict[str, object]", panel)
        name = entry.get("name")
        if entry.get("id") == item_id and isinstance(name, str):
            return name
        children = list(entry.values())
    elif isinstance(panel, list):
        children = cast("list[object]", panel)
    else:
        return None
    return next(
        (n for c in children if (n := _item_name(c, item_id)) is not None), None
    )


def rename_item(project: ProjectService, node_id: int, item_id: int, name: str) -> None:
    """Rename an item of the panel; raises ValueError for an empty name an RTC does not take."""
    project.smarttouch_rename(node_id, item_id, name)
    if not name and _item_name(project.smarttouch(node_id), item_id):
        raise ValueError(f"item {item_id} needs a name")


def edit(
    project: ProjectService, node_id: int, action: str, p: Mapping[str, Any]
) -> int | None:
    """Run one ``edit_smarttouch`` action of project_batch; the id of the item it added or
    changed."""
    if action not in EDIT_PARAMS:
        raise ValueError(
            f"unknown action {action!r}; allowed: {', '.join(sorted(EDIT_PARAMS))}"
        )
    missing = [k for k in EDIT_PARAMS[action] if k not in p]
    if missing:
        raise ValueError(f"missing params: {', '.join(missing)}")
    match action:
        case "add":
            kinds: tuple[str, ...] = get_args(ItemKind)
            if p["kind"] not in kinds:
                raise ValueError(f"kind must be one of: {', '.join(kinds)}")
            return add_item(
                project,
                node_id,
                cast(ItemKind, p["kind"]),
                int(p.get("parent_id", ROOT)),
                p.get("name"),
                p.get("function_code"),
                p.get("position"),
            )
        case "rename":
            rename_item(project, node_id, int(p["item_id"]), str(p["name"]))
            return int(p["item_id"])
        case "move":
            parent = p.get("parent_id")
            project.smarttouch_move(
                node_id,
                int(p["item_id"]),
                int(p["index"]),
                None if parent is None else int(parent),
            )
            return int(p["item_id"])
        case "move_control":
            project.smarttouch_move_control(
                node_id, int(p["control_id"]), int(p["position"])
            )
            return int(p["control_id"])
        case "resize_control":
            rows = p.get("rows")
            project.smarttouch_resize_control(
                node_id,
                int(p["control_id"]),
                int(p["columns"]),
                None if rows is None else int(rows),
            )
            return int(p["control_id"])
        case "delete":
            project.smarttouch_delete(node_id, int(p["item_id"]))
            return int(p["item_id"])
        case "set_parameter":
            project.smarttouch_set_parameter(node_id, str(p["ref_id"]), str(p["value"]))
            return None
        case "copy" | "cut":
            position = p.get("position")
            return project.smarttouch_paste(
                node_id,
                int(p["item_id"]),
                int(p["target_id"]),
                None if position is None else int(position),
                cut=action == "cut",
            )
        case "add_favourite":
            return project.smarttouch_add_favourite(
                node_id, int(p["control_id"]), p.get("name")
            )
        case "rename_favourite":
            project.smarttouch_rename_favourite(
                node_id, int(p["index"]), str(p["name"])
            )
            return int(p["index"])
        case "delete_favourite":
            project.smarttouch_delete_favourite(node_id, int(p["index"]))
            return int(p["index"])
        case "place_favourite":
            return project.smarttouch_place_favourite(
                node_id, int(p["index"]), int(p["page_id"]), int(p["position"])
            )
        case "repair":
            project.smarttouch_repair(node_id)
            return None
        case "set_mounting":
            project.smarttouch_set_mounting(node_id, p["vertical"])
            return None
        case _:
            project.smarttouch_set_alarms_enabled(node_id, p["enabled"])
            return None


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    project = ctx.api.project

    def _write(
        node_id: int | None,
        device_address: str | None,
        change: Callable[[int], int | None],
        item_id: int | None = None,
    ) -> dict[str, Any]:
        """Run ``change`` on the addressed device; ``id``: what it returns, else ``item_id``;
        ``removed_links``: the group address links that went with their group objects."""
        require_project(ctx)

        def apply() -> dict[str, Any]:
            node = require_device(project, node_id, device_address).node_id
            with project.collect_removed_links() as removed:
                added = change(node)
            return {
                "id": item_id if added is None else added,
                "removed_links": [asdict(link) for link in removed],
                "panel": project.smarttouch(node),
            }

        return ctx.run_locked(apply)

    @tool("read")
    def project_smarttouch(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Read a Busch-Jaeger (or ABB) touch panel as the configuration tool shows it, from
        the device's parameters: a SmartTouch 7 (application 6136-32) or 10 (6136-50..76),
        IP-Touch 7 (8236) or 10 (8237), RoomTouch (4110) or FTS-Display (4352). Address by
        node_id OR device_address. No bus access.

        Returns {family, vertical, can_rotate, has_rooms, main_homepage,
        main_homepage_rule, has_main_homepage, control_count, homepages, rooms, floors,
        alarms_enabled, door_communication, functions, alarms, logic_functions,
        scene_actuators, time_programs, rtc_internals, settings, orphans, control_types,
        limits, page_link_targets, favourites}:
        - family: smarttouch_7, smarttouch_10, ip_touch_7, ip_touch_10, roomtouch,
          roomtouch_vertical (a RoomTouch mounted upright) or fts_display. can_rotate: the
          panel has a mounting position (project_smarttouch_set_mounting), vertical: it is
          mounted upright. has_rooms: it has rooms and floors (SmartTouch only).
        - homepages: pages {id, parent, name, position, columns, rows, controls}, in their
          order; columns x rows is the page's grid (it differs per page on a RoomTouch on its
          side and on an FTS-Display, by the page's PanelControlNumber parameter).
          main_homepage: the main homepage's id (null: none); main_homepage_rule "fixed" (it
          stays first and cannot be deleted), "deletable" (it stays first but can be deleted;
          a new page makes it again) or "first" (the first page is the main homepage).
          has_main_homepage false: the panel is not set up yet, add kind "main_homepage"
          first (a RoomTouch: project_smarttouch_set_mounting).
        - rooms: the rooms on the top level {id, parent, name, position, instance, pages};
          floors {id, name, position, instance, rooms}. Top-level rooms and floors have parent
          1000, a floor's rooms the floor's id. position is the order among siblings.
        - controls {id, page, slot, function_code, name, position, columns, rows,
          color_scheme, instance, resize_columns, sizes}: position is row * columns + column
          on the page's grid; columns x rows the cells it covers; resize_columns the widths
          project_smarttouch_resize_control accepts now at its height, sizes every
          [columns, rows] it takes now (empty: fixed size). control_count: the controls of
          all pages (limits.controls: how many a panel has at most, 0: no such limit).
        - functions: the panel's lists of functions [{key, channel}]; alarms (fault and alarm
          messages, only while alarms_enabled), logic_functions, scene_actuators,
          time_programs and rtc_internals (room temperature controllers, named only in the
          navigation data): {id, name, function_code, instance, copyable}; function_code 0:
          switched off, still listed so that it can be changed or deleted; copyable false for
          the one the others need (the first RTC).
        - settings: the plain setting channels {number, text, refs} (refs: their active
          parameter ref ids).
        - orphans: pages and rooms whose parent does not exist, each with kind "page"/"room".
        - control_types {function_code, name, min_columns, min_rows, color_scheme, resizable,
          column_choices, sizes, extra_row, max_page_columns}: what project_smarttouch_add
          with kind "control" takes as function_code; column_choices the widths the type can
          have, sizes its [columns, rows] where its size names both; max_page_columns: the
          most columns a page may have for it (0: any).
        - limits: grid size and how many homepages, pages per room, rooms per floor, pages,
          controls per page, controls, floors, rooms and functions of each list fit.
        - page_link_targets {id, name}: where a page link control may lead.
        - favourites {index, name, function_code, type, columns, rows}: the favourite controls
          kept in the navigation data (see project_smarttouch_add_favourite).

        Where a tool returns removed_links [{group_object, group_address}], these are the
        group address links removed because the change took their group objects away. The
        editor's window asks before it removes them; undo brings them back."""
        require_project(ctx)
        return ctx.run_locked(
            lambda: project.smarttouch(
                require_device(project, node_id, device_address).node_id
            )
        )

    @tool("write", edits_project=True)
    def project_smarttouch_add(
        kind: ItemKind,
        node_id: int | None = None,
        device_address: str | None = None,
        parent_id: int = ROOT,
        name: str | None = None,
        function_code: int | None = None,
        position: int | None = None,
    ) -> dict[str, Any]:
        """Add an item to a touch panel in one undo step. Address the device by node_id OR
        device_address. No bus access.

        kind: "main_homepage" (sets the panel up; add it first, the navigation data the
        Busch-Jaeger configuration tool reads is kept only once it exists), "page"
        (parent_id 1000: a further homepage, else the id of a room: a page of that room),
        "floor", "room" (panels with has_rooms; parent_id 1000: on the top level, else the id
        of a floor; a new room gets its first page while a page is free), "control"
        (parent_id: the page id, function_code from control_types, position = row * columns
        + column of its top left cell on the page's grid), "alarm" (needs alarms_enabled, see
        project_smarttouch_set_alarms_enabled), "logic_function", "scene_actuator",
        "time_program" or "rtc_internal" (each where the panel has that list, see its
        functions). name is optional: pages, rooms, floors and functions get a numbered
        default name, controls their type's default name; an RTC always gets its default name
        (rename it then). Refused with the reason when a limit is reached or a control does
        not fit.

        Returns {id, panel, removed_links}: the new item's id and the panel as
        project_smarttouch reads it."""
        return _write(
            node_id,
            device_address,
            lambda node: add_item(
                project, node, kind, parent_id, name, function_code, position
            ),
        )

    @tool("write", edits_project=True)
    def project_smarttouch_rename(
        item_id: int,
        name: str,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Rename a page, room, floor, control or function (item_id from project_smarttouch) of
        a touch panel in one undo step (an RTC's name is kept in the navigation data). Address
        the device by node_id OR device_address. Refused when the name is too long for the
        panel. Returns {id, panel, removed_links}."""
        return _write(
            node_id,
            device_address,
            lambda node: rename_item(project, node, item_id, name),
            item_id,
        )

    @tool("write", edits_project=True)
    def project_smarttouch_move(
        item_id: int,
        index: int,
        parent_id: int | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Move a page, room or floor of a SmartTouch panel to ``index`` among its siblings of
        the same kind, in one undo step; the siblings are numbered anew. ``parent_id`` moves it
        to another parent (a page: 1000 for the homepages or a room id; a room: 1000 or a floor
        id; floors stay on the top level); default its own parent. Among the homepages the main
        homepage keeps index 0, except where main_homepage_rule is "first": there the page
        moved to index 0 becomes the main homepage. Address the device by node_id OR
        device_address. Returns {id, panel, removed_links}."""
        return _write(
            node_id,
            device_address,
            lambda node: project.smarttouch_move(node, item_id, index, parent_id),
            item_id,
        )

    @tool("write", edits_project=True)
    def project_smarttouch_move_control(
        control_id: int,
        position: int,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Move a control of a touch panel's page to ``position`` (row * columns + column of
        its top left cell on the page's grid) in one undo step. Refused when it would leave the
        grid or overlap another control. Address the device by node_id OR device_address.
        Returns {id, panel, removed_links}."""
        return _write(
            node_id,
            device_address,
            lambda node: project.smarttouch_move_control(node, control_id, position),
            control_id,
        )

    @tool("write", edits_project=True)
    def project_smarttouch_resize_control(
        control_id: int,
        columns: int,
        rows: int | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Make a control of a touch panel's page ``columns`` cells wide (and ``rows`` high,
        default its height) in one undo step: one of its sizes from project_smarttouch.
        Refused when its type does not offer the size or it would not fit. Address the device
        by node_id OR device_address. Returns {id, panel, removed_links}."""
        return _write(
            node_id,
            device_address,
            lambda node: project.smarttouch_resize_control(
                node, control_id, columns, rows
            ),
            control_id,
        )

    @tool("destructive", edits_project=True)
    def project_smarttouch_set_mounting(
        vertical: bool,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Mount a RoomTouch upright (``vertical`` true: 6 pages of 1 x 10 cells) or on its
        side (false: 10 pages of up to 3 x 1 cells) in one undo step, as its configuration
        tool's mounting position does: every page is deleted with its controls and their group
        address links, the mounting set and the main homepage made again. A panel not set up
        yet is set up so. Only for panels with can_rotate. Address the device by node_id OR
        device_address. No bus access. Returns {id: null, panel, removed_links}."""
        return _write(
            node_id,
            device_address,
            lambda node: project.smarttouch_set_mounting(node, vertical),
        )

    @tool("destructive", edits_project=True)
    def project_smarttouch_delete(
        item_id: int,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Delete a page, room, floor, control or function of a SmartTouch panel with
        everything in it (a room its pages and their controls), in one undo step: all their
        parameters go back to their defaults (also those hidden now, so that a slot used again
        starts with the defaults) and their group objects are removed with their group address
        links. The main homepage cannot be deleted where main_homepage_rule is "fixed" or
        "first"; the first RTC only while it is the only one. Address the device by node_id OR
        device_address. Returns {id, panel, removed_links} (id: the deleted item's)."""
        return _write(
            node_id,
            device_address,
            lambda node: project.smarttouch_delete(node, item_id),
            item_id,
        )

    @tool("write", edits_project=True)
    def project_smarttouch_set_alarms_enabled(
        enabled: bool,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Switch the fault and alarm messages of a SmartTouch panel on or off in one undo
        step. Switched off, existing messages keep their parameters and are back when switched
        on again. Address the device by node_id OR device_address. Returns {id: null, panel,
        removed_links}."""
        return _write(
            node_id,
            device_address,
            lambda node: project.smarttouch_set_alarms_enabled(node, enabled),
        )

    @tool("read")
    def project_smarttouch_parameters(
        item_id: int | None = None,
        channel: int | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Read the parameters of one item of a touch panel, as its Plugin Config tab shows them
        (the application hides them from the general parameter tree). Pass item_id (a page,
        room, floor, control or function id from project_smarttouch) OR channel: a settings
        channel from project_smarttouch's settings (e.g. 4400 system settings, 4200 door
        communication), or the channel of one of its functions lists (e.g. 5200, 5100, 5300,
        4300, 5020) for what their functions share. A page's parameters are its own, not those
        of its controls. Address the device by node_id OR device_address. No bus access.

        Returns {item_id, channel, parameters: [{page, ref_id, label, value, default_value,
        access, widget, writable}]}: page is the path of the blocks the parameter is in (e.g.
        "Control frame 1 / Common parameter"), widget its value constraints (enum choices
        {value, label}, number min/max, text max_length, ...), writable false where the panel
        keeps the value itself. Only the parameters active now are listed; setting one can show
        or hide others. Set them with project_smarttouch_set_parameter."""
        if (item_id is None) == (channel is None):
            raise ValueError("pass item_id or channel")
        require_project(ctx)

        def read() -> dict[str, Any]:
            node = require_device(project, node_id, device_address).node_id
            nodes = (
                project.smarttouch_item_parameters(node, item_id)
                if item_id is not None
                else project.smarttouch_channel_parameters(node, cast(int, channel))
            )
            return {
                "item_id": item_id,
                "channel": channel,
                "parameters": [
                    {
                        "page": page,
                        **parameter_dict(p),
                        "writable": p.access != Access.READ,
                    }
                    for page, p in parameter_rows(nodes)
                ],
            }

        return ctx.run_locked(read)

    @tool("write", edits_project=True)
    def project_smarttouch_set_parameter(
        ref_id: str,
        value: str,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Set one parameter of a SmartTouch panel item (ref_id from
        project_smarttouch_parameters) to value (raw, as its widget takes it: an enum choice's
        value, a number, a text) in one undo step, with the checks of the Plugin Config tab:
        refused with the reason when the panel keeps the parameter itself, a name is too long, a
        page link leads to no page, a minimum is above its maximum, or a control no longer fits
        its page (its width, or the extra row an RGBW or display control can take). Address the
        device by node_id OR device_address. No bus access. Returns {ref_id, value (as stored
        now), panel (as project_smarttouch reads it), removed_links}."""
        require_project(ctx)

        def apply() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            with project.collect_removed_links() as removed:
                project.smarttouch_set_parameter(device.node_id, ref_id, value)
            stored = project.find_device_by_node_id(device.node_id)
            return {
                "ref_id": ref_id,
                "value": stored.get_param_value(ref_id) if stored else None,
                "removed_links": [asdict(link) for link in removed],
                "panel": project.smarttouch(device.node_id),
            }

        return ctx.run_locked(apply)

    @tool("destructive")
    def project_smarttouch_export_project(
        path: HostPath, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Write the SmartTouch panel as a project file of the Busch-Jaeger configuration tool
        (.stpl) to ``path`` (on the editor's computer): its navigation data with the favourite
        controls, its parameters and module instances, and its group objects with their links,
        flags and datapoint subtypes where the project sets them. Address the device by node_id
        OR device_address. No project or bus change. Returns {path, bytes}."""
        require_project(ctx)
        data = ctx.run_locked(
            lambda: project.smarttouch_export_project(
                require_device(project, node_id, device_address).node_id
            )
        )
        write_file(path, data)
        return {"path": path, "bytes": len(data)}

    @tool("destructive", edits_project=True)
    def project_smarttouch_import_project(
        path: HostPath,
        assignments: bool = False,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Replace the configuration of a SmartTouch panel with a project file (.stpl at
        ``path`` on the editor's computer) of the same application, of its version or an older
        one (whose parameters and group objects are found by their names and tags), in one
        undo step: every group address link of the device is removed and every parameter set
        back to its default first, then the file's parameters, module parameters and
        navigation data (favourite controls included) are taken. ``assignments`` true: its
        group objects also take the file's flags, datapoint subtypes and links (a group
        address the project lacks is created with the file's name; a link to a group address
        whose datapoint type has another size is left out). Refused, with nothing changed, for
        a file of another application or of a newer version and for one whose panel is not
        set up; a failure on the way stores nothing of it. Address the device by node_id OR
        device_address. No bus access. Returns {linked, created_group_addresses, not_linked,
        panel}."""
        require_project(ctx)
        data = Path(path).read_bytes()

        def apply() -> dict[str, Any]:
            node = require_device(project, node_id, device_address).node_id
            counts = project.smarttouch_import_project(node, data, assignments)
            return {**counts, "panel": project.smarttouch(node)}

        return ctx.run_locked(apply)

    @tool("destructive")
    def project_smarttouch_export_pid(
        path: HostPath, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Write the image file (.pid) of a SmartTouch panel for its SD card to ``path`` on the
        editor's computer (a folder: the file gets the name the configuration tool proposes,
        e.g. 010110.pid for 1.1.10): the memory a download writes and the properties its load
        procedure sets. Refused for a device without an individual address. Address the device
        by node_id OR device_address. No project or bus change. Returns {path, bytes,
        file_name}."""
        require_project(ctx)
        name, data = ctx.run_locked(
            lambda: project.smarttouch_pid(
                require_device(project, node_id, device_address).node_id
            )
        )
        target = Path(path)
        if target.is_dir():
            target = target / name
        write_file(target, data)
        return {"path": str(target), "bytes": len(data), "file_name": name}

    @tool("destructive", edits_project=True)
    def project_smarttouch_clear_all(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Set a SmartTouch panel back to its start in one undo step: every group address link
        of the device is removed, every parameter goes back to its default, the main homepage
        is made again and the navigation data anew; the favourite controls and the mounting
        position are kept. Address the device by node_id OR device_address. No bus access.
        Returns {id: null, panel}."""
        result = _write(
            node_id,
            device_address,
            lambda node: project.smarttouch_clear_all(node),
        )
        # Every link of the device is removed, also of group objects that stay.
        del result["removed_links"]
        return result

    @tool("write", edits_project=True)
    def project_smarttouch_repair(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Repair a SmartTouch panel in one undo step: a switched on room or floor whose
        function code is not 1 gets 1, every page, room, floor, control and function its own
        ControlId, and the navigation data the Busch-Jaeger configuration tool reads is made
        anew from the parameters (its favourite controls and expanded items kept). Address the
        device by node_id OR device_address. No bus access. Returns {changed, panel}."""
        require_project(ctx)

        def apply() -> dict[str, Any]:
            node = require_device(project, node_id, device_address).node_id
            changed = project.smarttouch_repair(node)
            return {"changed": changed, "panel": project.smarttouch(node)}

        return ctx.run_locked(apply)

    @tool("write", edits_project=True)
    def project_smarttouch_copy(
        item_id: int,
        target_id: int,
        position: int | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Paste a copy of an item of a SmartTouch panel (item_id from project_smarttouch) in
        one undo step, with its parameters and everything in it, but not its group address
        links: a control onto the page ``target_id`` at ``position`` (row * columns + column
        of its top left cell, default its own; it has to fit there), a page into the room
        ``target_id`` (1000: a further homepage), a room into the floor ``target_id`` (1000:
        on the top level), a floor (target_id 1000), a function into its own list (target_id
        its channel from the panel's functions, e.g. 5200, 5100 or 5300). It keeps its name
        and comes after its new siblings. The main homepage and a function that is not
        copyable are not copied. Refused with the
        reason when a limit is reached or a control does not fit. Address the device by
        node_id OR device_address. Returns {id, panel, removed_links} (id: the copy's)."""
        return _write(
            node_id,
            device_address,
            lambda node: project.smarttouch_paste(node, item_id, target_id, position),
        )

    @tool("destructive", edits_project=True)
    def project_smarttouch_cut(
        item_id: int,
        target_id: int,
        position: int | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Cut an item of a SmartTouch panel and paste it into ``target_id`` in one undo step
        (targets as project_smarttouch_copy): a control on its own page moves to ``position``;
        onto another page it is copied there and deleted (its group address links go with
        it); a page or room moves to the end of the pages or rooms of the target, with its
        links. Floors, the main homepage and functions cannot be cut. Address the device by
        node_id OR device_address. Returns {id, panel, removed_links} (id: the item's now)."""
        return _write(
            node_id,
            device_address,
            lambda node: project.smarttouch_paste(
                node, item_id, target_id, position, cut=True
            ),
        )

    @tool("write", edits_project=True)
    def project_smarttouch_add_favourite(
        control_id: int,
        name: str | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Keep a control of a SmartTouch panel as a favourite control in one undo step: its
        type, size and every parameter, kept in the navigation data as the Busch-Jaeger
        configuration tool keeps them. name defaults to "<control name> Template <n>" (n its
        index, the first one free from 1); at most 36 bytes. Address the device by node_id
        OR device_address. Returns {id, panel, removed_links} (id: the favourite's index)."""
        return _write(
            node_id,
            device_address,
            lambda node: project.smarttouch_add_favourite(node, control_id, name),
        )

    @tool("write", edits_project=True)
    def project_smarttouch_rename_favourite(
        index: int,
        name: str,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Rename the favourite control ``index`` (from project_smarttouch's favourites) of a
        SmartTouch panel in one undo step; at most 36 bytes. Address the device by node_id OR
        device_address. Returns {id, panel, removed_links}."""
        return _write(
            node_id,
            device_address,
            lambda node: project.smarttouch_rename_favourite(node, index, name),
            index,
        )

    @tool("destructive", edits_project=True)
    def project_smarttouch_delete_favourite(
        index: int, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Delete the favourite control ``index`` of a SmartTouch panel in one undo step; the
        controls placed from it stay. Address the device by node_id OR device_address.
        Returns {id, panel, removed_links}."""
        return _write(
            node_id,
            device_address,
            lambda node: project.smarttouch_delete_favourite(node, index),
            index,
        )

    @tool("write", edits_project=True)
    def project_smarttouch_place_favourite(
        index: int,
        page_id: int,
        position: int,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Add a control from the favourite control ``index`` at ``position`` (row * columns
        + column of its top left cell) of the page ``page_id`` of a SmartTouch panel, in one
        undo step: of its type and size, with its parameters and its name. Refused when it does
        not fit there or the page has no free control. Address the device by node_id OR
        device_address. Returns {id, panel, removed_links} (id: the new control's)."""
        return _write(
            node_id,
            device_address,
            lambda node: project.smarttouch_place_favourite(
                node, index, page_id, position
            ),
        )

    @tool("read")
    def project_smarttouch_building_structure() -> dict[str, Any]:
        """Read the floors and rooms of the project's buildings a SmartTouch panel takes with
        project_smarttouch_import_building: first the rooms right in a building (floor null:
        on the panel's top level), then each floor (the first one on each branch of the
        building tree; a floor in it is part of it) with the rooms in it at any depth. Other
        building parts are left out. Returns {structure: [{floor: {id, name} | null, rooms:
        [{id, name}]}]} (ids: space ids)."""
        require_project(ctx)
        return ctx.run_locked(
            lambda: {"structure": project.smarttouch_building_structure()}
        )

    @tool("write", edits_project=True)
    def project_smarttouch_import_building(
        space_ids: list[int] | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Add the floors and rooms of project_smarttouch_building_structure to a SmartTouch
        panel (one with has_rooms) in one undo step: ``space_ids`` the chosen ones (default all; a floor is added
        when it or one of its chosen rooms is chosen). A floor or room the panel has by that
        name is taken as it is; new rooms get no page; names are cut to 36 bytes. What a limit
        refuses is left out. Address the device by node_id OR device_address. No bus access.
        Returns {floors, rooms (the ids added), skipped (names left out), panel}."""
        require_project(ctx)

        def apply() -> dict[str, Any]:
            node = require_device(project, node_id, device_address).node_id
            added = project.smarttouch_import_building(
                node, None if space_ids is None else set(space_ids)
            )
            return {**added, "panel": project.smarttouch(node)}

        return ctx.run_locked(apply)
