# The @tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""Gira X1 tools for what lies beside the logic in a .gpa: the KNX data points, the tiles of
the visualization, rooms, trades, devices and timers. Edits change the loaded project; they
reach a file only with gira_save_project.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal

from editor_mcp.context import McpContext, make_tool, require_project
from fastmcp.exceptions import ToolError

from xknxeditor.app.word_search import matches
from xknxeditor.gira_x1 import content as gpa
from xknxeditor.gira_x1 import edits
from xknxeditor.gira_x1.content import Archive, Content, DataPoint, Tile
from xknxeditor.gira_x1.edits import Edit
from xknxeditor.gira_x1.service import GiraLogicError, GiraX1Service
from xknxeditor.proj.core.addressing import GroupAddressStyle, parse_ga

if TYPE_CHECKING:
    from fastmcp import FastMCP

_NOT_LOADED = "no Gira logic is loaded; call gira_load_project first"
_RECORDS_MAX = 50


def _address(raw: int) -> str | None:
    return f"{raw >> 11}/{(raw >> 8) & 0x7}/{raw & 0xFF}" if raw else None


def group_address_raw(ctx: McpContext, text: str | None, ga_id: int | None) -> int:
    """The raw group address a tool names: ``text`` as the open project prints it or in three
    levels, else ``ga_id``, the id of a group address of the open project."""
    if ga_id is not None:

        def by_id() -> int | None:
            require_project(ctx)
            ga = ctx.api.project.get_group_address(ga_id)
            return None if ga is None else ga.raw

        raw = ctx.run_locked(by_id)
        if raw is None:
            raise ToolError(f"no group address with id {ga_id}")
        return raw
    assert text is not None
    style = ctx.run_locked(lambda: ctx.api.project.group_address_style)
    for written in dict.fromkeys((style, GroupAddressStyle.THREE_LEVEL)):
        try:
            return parse_ga(text, written)
        except ValueError:
            continue
    raise ToolError(f"{text!r} is not a group address")


def datapoint_row(content: Content, dp: DataPoint) -> dict[str, Any]:
    refs = content.references.get(dp.id, gpa.References())
    return {
        "id": dp.id,
        "name": dp.name,
        "logical_name": dp.logical_name,
        "write_group_address": _address(dp.write),
        "read_group_address": _address(dp.read),
        "listener_group_addresses": [_address(a) for a in dp.listeners],
        "dpt": dp.dpt,
        "type": dp.type,
        "device": dp.device,
        "tiles": len({u.tile_id for u in refs.tiles}),
        "logic": len(refs.logic),
        "timers": len(refs.timers),
    }


def tile_row(content: Content, tile: Tile, *, full: bool = False) -> dict[str, Any]:
    def names(ids: tuple[str, ...]) -> list[str]:
        return [content.place_name(i) for i in ids]

    row: dict[str, Any] = {
        "id": tile.id,
        "name": tile.name,
        "type": tile.channel_type or tile.type,
        "icon": tile.icon,
        "rooms": names(tile.locations),
        "trades": names(tile.trades),
        "slots": [
            {
                "id": s.id,
                "name": s.name,
                "type": s.type,
                "datapoints": [content.datapoint_name(i) for i in s.datapoints],
                "internal_datapoints": [content.datapoint_name(i) for i in s.others],
                **({"datapoint_ids": list(s.datapoints), "urn": s.urn} if full else {}),
            }
            for s in tile.slots
        ],
    }
    if full:
        row |= {
            "full_name": tile.full_name,
            "logical_name": tile.logical_name,
            "devices": list(tile.devices),
            "users": list(tile.users),
            "parameters": [
                {
                    "name": p.name,
                    "value": p.value,
                    "label": p.label,
                    "default": p.default,
                    "type": p.type,
                }
                for p in tile.parameters
            ],
        }
    return row


def register(
    mcp: FastMCP, ctx: McpContext, service: Callable[[], GiraX1Service]
) -> None:
    tool = make_tool(mcp, ctx)

    def loaded() -> Content:
        project = service().project
        if project is None:
            raise ToolError(_NOT_LOADED)
        return project.content

    def found[T](lookup: Callable[[], T]) -> T:
        try:
            return lookup()
        except gpa.NotFound as exc:
            raise ToolError(str(exc)) from exc

    def address(text: str | None, ga_id: int | None, what: str) -> int | None:
        """The raw address a tool names: None keeps it, "0" removes it."""
        if text is not None and ga_id is not None:
            raise ToolError(f"give {what} or {what}_id, not both")
        if text is None and ga_id is None:
            return None
        if text is not None and text.strip() == "0":
            return 0
        return group_address_raw(ctx, text, ga_id)

    def project_names() -> dict[int, list[str]]:
        def read() -> dict[int, list[str]]:
            require_project(ctx)
            names: dict[int, list[str]] = {}
            for ga in ctx.api.project.group_addresses:
                names.setdefault(ga.raw, []).append(ga.name)
            return names

        return ctx.run_locked(read)

    def change(
        make: Callable[[Archive, Content], Edit], dry_run: bool
    ) -> dict[str, Any]:
        gira = service()
        try:
            edit = gira.change(make, dry_run=dry_run)
        except GiraLogicError as exc:
            raise ToolError(_NOT_LOADED if gira.project is None else str(exc)) from exc
        project = gira.project
        return {
            "dry_run": dry_run,
            "changes": edit.messages,
            "written": sum(v is not None for v in edit.entries.values()),
            "removed": sum(v is None for v in edit.entries.values()),
            **({"created": edit.created} if edit.created else {}),
            "unsaved_edits": project.unsaved_edits if project else 0,
        }

    @tool("read")
    def gira_list_datapoints(
        search: str | None = None,
        group_address: str | None = None,
        group_address_id: int | None = None,
        device: str | None = None,
        unused_only: bool = False,
        limit: int = 200,
    ) -> dict[str, Any]:
        """The KNX data points of the loaded Gira project (the Data Points tab in the Gira X1 tab of
        the device editor).

        Needs gira_load_project. Args:
            search: only data points with each of these words in their name (any case).
            group_address: only those that send on, read from or listen to this address, as the
                open project prints it or in three levels (``1/2/3``).
            group_address_id: or the id of a group address of the open project.
            device: only those of the device with this name.
            unused_only: only those no tile, logic page or timer uses.
            limit: at most this many items.

        Returns ``items`` in project order, each with ``id``, ``name``, ``logical_name`` (tiles
        refer to the data point by it; it never changes), ``write_group_address``,
        ``read_group_address``, ``listener_group_addresses`` (three levels, null for none),
        ``dpt``, ``type``, ``device`` and the numbers of ``tiles``, ``logic`` uses and
        ``timers``; ``count`` is the number of all that match.
        """
        content = loaded()
        wanted = address(group_address, group_address_id, "group_address")
        rows = [
            dp
            for dp in content.datapoints.values()
            if (search is None or matches(search, [dp.name]))
            and (wanted is None or wanted in dp.addresses)
            and (device is None or dp.device.casefold() == device.casefold())
            and not (
                unused_only and content.references.get(dp.id, gpa.References()).used
            )
        ]
        return {
            "items": [datapoint_row(content, dp) for dp in rows[: max(limit, 0)]],
            "count": len(rows),
        }

    @tool("read")
    def gira_datapoint_references(datapoint: str) -> dict[str, Any]:
        """What uses a KNX data point of the loaded Gira project: tiles, logic pages and timers.

        Args:
            datapoint: id, name or a unique part of the name.

        Returns the data point (as gira_list_datapoints lists it) with ``tile_uses`` (``tile``,
        ``tile_id``, ``slot``, ``rooms``, ``users``), ``logic_uses`` (``page``, ``page_state``,
        ``node``, ``node_type``, ``role``: sends, triggered or uses) and ``timer_uses`` (names).
        """
        content = loaded()
        dp = found(lambda: gpa.find_datapoint(content, datapoint))
        refs = content.references.get(dp.id, gpa.References())
        return datapoint_row(content, dp) | {
            "tile_uses": [
                {
                    "tile": u.tile,
                    "tile_id": u.tile_id,
                    "slot": u.slot,
                    "rooms": list(u.rooms),
                    "users": list(u.users),
                }
                for u in refs.tiles
            ],
            "logic_uses": [
                {
                    "page": u.page,
                    "page_state": u.page_state,
                    "node": u.node,
                    "node_type": u.node_type,
                    "role": u.role,
                }
                for u in refs.logic
            ],
            "timer_uses": list(refs.timers),
        }

    @tool("read")
    def gira_list_tiles(
        search: str | None = None, room: str | None = None, limit: int = 200
    ) -> dict[str, Any]:
        """The tiles of the X1's visualization in the loaded Gira project (the Tiles tab in the Gira
        X1 tab of the device editor).

        Args:
            search: only tiles with each of these words in their name (any case).
            room: only tiles in this room (id, name or a unique part of its path).
            limit: at most this many items.

        Returns ``items``, each with ``id``, ``name``, ``type``, ``icon``, ``rooms``, ``trades``
        and ``slots`` (``id``, ``name``, ``type``, ``datapoints``: the names of the KNX data
        points linked, ``internal_datapoints``: those of the X1 itself, without a group address);
        ``count`` is the number of all that match.
        """
        content = loaded()
        place = (
            None
            if room is None
            else found(lambda: gpa.find_place(content, room, "Location"))
        )
        rows = [
            t
            for t in content.tiles.values()
            if (search is None or matches(search, [t.name]))
            and (place is None or place.id in t.locations)
        ]
        return {
            "items": [tile_row(content, t) for t in rows[: max(limit, 0)]],
            "count": len(rows),
        }

    @tool("read")
    def gira_get_tile(tile: str) -> dict[str, Any]:
        """One tile of the loaded Gira project with everything gira_update_tile can change.

        Args:
            tile: id, name or a unique part of the name.

        Returns what gira_list_tiles lists, plus ``full_name``, ``logical_name``, ``devices``,
        ``users`` (who see it), ``parameters`` (``name``, ``value``, ``label``, ``default``,
        ``type``) and per slot the ``datapoint_ids`` and the ``urn`` that links them.
        """
        content = loaded()
        return tile_row(content, found(lambda: gpa.find_tile(content, tile)), full=True)

    @tool("read")
    def gira_list_places() -> dict[str, Any]:
        """The rooms and trades, devices, users and timers of the loaded Gira project.

        Returns ``places`` (``id``, ``name``, ``path`` from below the top of its tree, ``kind``:
        Location or Trade, ``subtype``), ``devices`` (``name``, ``part``, ``system``, ``type``,
        ``channel_types``: number of channels per type), ``users`` (names; passwords are never
        read) and ``timers`` (those with times or data points: ``name``, ``tile``, ``datapoints``
        by name, ``schedules`` with ``time``, ``kind``, ``weekdays``, ``recurrence``, ``enabled``;
        at dawn or dusk ``time`` is empty, and ``offset``, ``direction`` (before or after) and
        ``earliest`` tell when).
        """
        content = loaded()
        return {
            "places": [
                {
                    "id": p.id,
                    "name": p.name,
                    "path": " / ".join(p.names),
                    "kind": p.kind,
                    "subtype": p.subtype,
                }
                for p in content.places.values()
            ],
            "devices": [
                {
                    "name": d.name,
                    "part": d.part,
                    "system": d.system,
                    "type": d.type,
                    "channel_types": dict(d.channel_types),
                }
                for d in content.devices
            ],
            "users": list(content.users),
            "timers": [
                {
                    "name": t.name,
                    "tile": t.tile,
                    "datapoints": [content.datapoint_name(i) for i in t.datapoints],
                    "schedules": [
                        {
                            "time": s.time,
                            "kind": s.kind,
                            "weekdays": s.weekdays,
                            "recurrence": s.recurrence,
                            "enabled": s.enabled,
                            "offset": s.offset,
                            "direction": s.direction,
                            "earliest": s.earliest,
                        }
                        for s in t.schedules
                    ],
                }
                for t in content.timers
            ],
        }

    @tool("read")
    def gira_check_project() -> dict[str, Any]:
        """Checks of the data points and tiles of the loaded Gira project (the Checks tab in the
        Gira X1 tab of the device editor shows them beside the logic's).

        Returns ``type_clashes`` (``group_address`` and ``datapoints`` by name: data points of
        different main types on one address), ``shared_writes`` (several data points send on one
        address), ``without_address``, ``unused`` (data points no tile, logic page or timer uses)
        and ``empty_slots`` (``tile``, ``slot``: slots linked to no data point; not those of a tile
        that shows a channel of the device, such as an audio player).
        """
        content = loaded()
        check = content.check

        def name(dp_id: str) -> str:
            dp = content.datapoints.get(dp_id)
            return dp.name if dp else dp_id

        def clashes(items: tuple[gpa.TypeClash, ...]) -> list[dict[str, Any]]:
            return [
                {
                    "group_address": _address(c.address),
                    "datapoints": [name(i) for i in c.datapoints],
                }
                for c in items
            ]

        return {
            "type_clashes": clashes(check.type_clashes),
            "shared_writes": clashes(check.shared_writes),
            "without_address": [name(i) for i in check.without_address],
            "unused": [name(i) for i in check.unused],
            "empty_slots": [
                {"tile": content.tiles[t].name if t in content.tiles else t, "slot": s}
                for t, s in check.empty_slots
            ],
        }

    @tool("read")
    def gira_change_log(limit: int = 50) -> dict[str, Any]:
        """The change log the Gira Project Assistant keeps in the loaded project, newest first.

        Args:
            limit: at most this many items.

        Returns ``items`` (``when``, ``author``, ``key``: what kind of change) and ``count``.
        """
        changes = loaded().changes
        return {
            "items": [
                {"when": c.when, "author": c.author, "key": c.key}
                for c in changes[: max(limit, 0)]
            ],
            "count": len(changes),
        }

    @tool("read")
    def gira_compare_names(
        status: Literal[
            "same", "different", "spacing", "ambiguous", "shared", "not_in_project"
        ]
        | None = None,
    ) -> dict[str, Any]:
        """Each data point of the loaded Gira project with an address beside the name of that
        address in the open KNX project (the Data Points tab in the Gira X1 tab of the device
        editor).

        Needs gira_load_project and an open project. The address the data point sends on decides;
        else all its addresses have to lead to one name.

        Args:
            status: only rows of this status.

        Returns ``items``, each with ``datapoint_id``, ``name``, ``group_address`` (three
        levels), ``via`` (write, read or listener), ``project_name``, ``status`` (same,
        different, spacing: only spaces differ, ambiguous: its addresses have different names,
        shared: another data point sends on its address too, not_in_project) and ``new_name``
        (what gira_take_names_from_project would name it, unique among the data points), and
        ``counts`` per status.
        """
        rows = gpa.compare_names(loaded(), project_names())
        counts: dict[str, int] = {}
        for row in rows:
            counts[row.status] = counts.get(row.status, 0) + 1
        return {
            "items": [
                {
                    "datapoint_id": r.datapoint,
                    "name": r.name,
                    "group_address": _address(r.address),
                    "via": r.via,
                    "project_name": r.project_name,
                    "status": r.status,
                    "new_name": r.new_name,
                }
                for r in rows
                if status is None or r.status == status
            ],
            "counts": counts,
        }

    @tool("read")
    def gira_read_records(pattern: str, limit: int = 20) -> dict[str, Any]:
        """Records of the loaded Gira project as XML, for what the other tools do not show.
        Passwords, keys and tokens are masked.

        Args:
            pattern: regular expression over the record's path in the archive without
                ``.xml``, e.g. ``channels/\\$[^/]+$`` or the id of a record.
            limit: at most this many records, at most 50.

        Returns ``records`` (``path``, ``xml``) and ``count``, the number of all that match.
        """
        try:
            archive = service().archive()
        except GiraLogicError as exc:
            raise ToolError(_NOT_LOADED) from exc
        try:
            paths = list(archive.records(pattern))
        except re.error as exc:
            raise ToolError(f"{pattern!r} is not a regular expression: {exc}") from exc
        records: list[dict[str, str]] = []
        for path in paths[: max(min(limit, _RECORDS_MAX), 0)]:
            element = archive.record(path)
            if element is not None:
                records.append({"path": path, "xml": gpa.redacted(element)})
        return {"records": records, "count": len(paths)}

    @tool("destructive")
    def gira_update_datapoint(
        datapoint: str,
        name: str | None = None,
        write_group_address: str | None = None,
        write_group_address_id: int | None = None,
        read_group_address: str | None = None,
        read_group_address_id: int | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Rename a KNX data point of the loaded Gira project or change its addresses.

        Its logical name stays: tiles refer to the data point by it. The edit is written by
        gira_save_project.

        Args:
            datapoint: id, name or a unique part of the name.
            name: the new name; no other data point may have it.
            write_group_address: the address it sends on, as the open project prints it or in
                three levels; ``0`` removes it.
            write_group_address_id: or the id of a group address of the open project.
            read_group_address: the address it reads its value from; ``0`` removes it.
            read_group_address_id: or the id of a group address of the open project.
            dry_run: only tell what would change.

        Returns ``changes`` (one line each), the numbers of records ``written`` and ``removed``
        and ``unsaved_edits``.
        """
        write = address(
            write_group_address, write_group_address_id, "write_group_address"
        )
        read = address(read_group_address, read_group_address_id, "read_group_address")

        return change(
            lambda archive, content: edits.update_datapoint(
                archive,
                content,
                gpa.find_datapoint(content, datapoint),
                name=name,
                write=write,
                read=read,
            ),
            dry_run,
        )

    @tool("destructive")
    def gira_take_names_from_project(
        datapoint_ids: list[str] | None = None,
        include_spacing: bool = True,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Rename the data points of the loaded Gira project to the names of their group addresses
        in the open KNX project, as gira_compare_names lists them under ``new_name``.

        Only rows with status different (and spacing) are renamed; a name another data point keeps
        gets `` (2)``, `` (3)``, … The logical names stay.

        Args:
            datapoint_ids: only these data points; without it all.
            include_spacing: also those whose names differ only in spaces.
            dry_run: only tell what would change.

        Returns ``changes``, the numbers of records ``written`` and ``removed`` and
        ``unsaved_edits``.
        """
        names = project_names()
        return change(
            lambda archive, content: edits.take_project_names(
                archive, content, names, datapoint_ids, spacing=include_spacing
            ),
            dry_run,
        )

    @tool("destructive")
    def gira_update_tile(
        tile: str,
        name: str | None = None,
        icon: str | None = None,
        parameters: dict[str, str | bool | int | float] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Change the name, the icon or parameters of a tile of the loaded Gira project.

        Args:
            tile: id, name or a unique part of the name.
            name: the new name.
            icon: the id of the icon, as gira_get_tile shows it.
            parameters: new values by parameter name, as gira_get_tile lists them; a parameter
                the tile does not have is refused.
            dry_run: only tell what would change.

        Returns ``changes``, the numbers of records ``written`` and ``removed`` and
        ``unsaved_edits``.
        """
        return change(
            lambda archive, content: edits.update_tile(
                archive,
                gpa.find_tile(content, tile),
                name=name,
                icon=icon,
                parameters=parameters,
            ),
            dry_run,
        )

    @tool("destructive")
    def gira_link_tile_datapoint(
        tile: str,
        slot: str,
        datapoint: str,
        replace: bool = False,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Link a KNX data point to a slot of a tile of the loaded Gira project.

        The link is made like one the project already has, so at least one tile has to be linked
        to a data point.

        Args:
            tile: id, name or a unique part of the name.
            slot: the id or name of the slot, as gira_get_tile lists them; a name two slots
                have is refused.
            datapoint: id, name or a unique part of the name.
            replace: remove what the slot is linked to; without it a linked slot is refused.
            dry_run: only tell what would change.

        Returns ``changes``, the numbers of records ``written`` and ``removed`` and
        ``unsaved_edits``.
        """
        return change(
            lambda archive, content: edits.link_datapoint(
                archive,
                content,
                gpa.find_tile(content, tile),
                slot,
                gpa.find_datapoint(content, datapoint),
                replace=replace,
            ),
            dry_run,
        )

    @tool("destructive")
    def gira_create_tile(
        like: str,
        name: str,
        datapoints: dict[str, str] | None = None,
        room: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Add a tile to the loaded Gira project as a copy of one it has.

        The copy has the type, icon, parameters, trades and users of ``like``, the given name and
        its own ids; its slots are linked to the data points given, the others to nothing.

        Args:
            like: the tile to copy: id, name or a unique part of the name.
            name: the name of the new tile; no other tile may have it.
            datapoints: data point (id, name or a unique part of the name) by slot (id or
                name).
            room: the room of the new tile (id, name or a unique part of its path); without it
                the rooms of ``like``.
            dry_run: only tell what would change.

        Returns ``changes``, the numbers of records ``written`` and ``removed``, ``created``
        (``tile``: the id of the new tile) and ``unsaved_edits``.
        """

        def make(archive: Archive, content: Content) -> Edit:
            return edits.create_tile(
                archive,
                content,
                gpa.find_tile(content, like),
                name,
                datapoints={
                    s: gpa.find_datapoint(content, d)
                    for s, d in (datapoints or {}).items()
                },
                location=None
                if room is None
                else gpa.find_place(content, room, "Location"),
            )

        return change(make, dry_run)

    @tool("destructive")
    def gira_delete_tile(tile: str, dry_run: bool = False) -> dict[str, Any]:
        """Remove a tile, its slots and its links from the loaded Gira project; the data points
        stay. Refused while another record of the project names the tile.

        Args:
            tile: id, name or a unique part of the name.
            dry_run: only tell what would change.

        Returns ``changes``, the numbers of records ``written`` and ``removed`` and
        ``unsaved_edits``.
        """
        return change(
            lambda archive, content: edits.delete_tile(
                archive, gpa.find_tile(content, tile)
            ),
            dry_run,
        )
