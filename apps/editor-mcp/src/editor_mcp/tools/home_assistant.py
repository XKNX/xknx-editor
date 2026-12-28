# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""Home Assistant tools: the open project as the KNX project of Home Assistant's KNX integration
(the Home Assistant menu, inside Home Assistant only)."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Generator, Iterable
from threading import Event
from typing import TYPE_CHECKING, Any, Literal

from fastmcp.exceptions import ToolError

from editor_mcp.context import (
    McpContext,
    ProjectBusyError,
    make_tool,
    require_project,
)
from xknxeditor.app.integrations.home_assistant.areas import AreaRow, AreaState
from xknxeditor.app.integrations.home_assistant.entities import AddressUse
from xknxeditor.app.integrations.home_assistant.imports import (
    HomeAssistantAddress,
    HomeAssistantSpace,
)
from xknxeditor.app.integrations.home_assistant.service import EntityRow, OrphanEntity
from xknxeditor.proj.core.addressing import format_ga
from xknxeditor.proj.core.xknxproject_formats import (
    INSTALLED_VERSION,
    SUPPORTED_VERSIONS,
    adapt,
)

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.integrations.home_assistant.service import HomeAssistantService
    from xknxeditor.app.plugins.project.project_model import (
        BuiltProjectModel,
        ProjectModelSnapshot,
    )

# Home Assistant stores a large project for a while.
_SEND_TIMEOUT = 120.0
_POLL_SECONDS = 0.25


def _items(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The list envelope of the list tools."""
    return {"items": rows, "count": len(rows)}


def _wanted(row: EntityRow, function_ids: list[int] | None) -> bool:
    """Whether ``row`` is one of ``function_ids``; without them each where nothing is unclear."""
    if function_ids is None:
        return not row.is_unclear
    return row.candidate.function_id in function_ids


def _unclear_left(rows: list[EntityRow], function_ids: list[int] | None) -> str:
    """For an error: that unclear ones of ``rows``, which could be taken, were left out."""
    if function_ids is not None or not any(row.is_unclear for row in rows):
        return ""
    return (
        "; pass the function_ids of the unclear ones of home_assistant_entities that are "
        "right"
    )


def _refuse_unknown[K: (int, str)](
    wanted: Iterable[K] | None, known: Iterable[K], what: str
) -> None:
    """Raise a ToolError naming the ``wanted`` ones that are not ``known``."""
    unknown = sorted(set(wanted or ()) - set(known))
    if unknown:
        raise ToolError(f"{what}: {', '.join(map(str, unknown))}")


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)

    def service() -> HomeAssistantService:
        if ctx.home_assistant is None:
            raise ToolError("the editor does not run inside Home Assistant")
        return ctx.home_assistant

    def wait[A](
        generation: int, answer: Callable[[HomeAssistantService], A | None]
    ) -> A:
        """What ``answer`` returns once it is not None, asked again and again; ``generation``
        is the connection (``link_generation``) the request was sent over."""

        def ask() -> A | None:
            ha = service()
            # A request of a lost connection is forgotten, which must not look like an answer.
            if ha.link_generation != generation:
                raise ToolError(
                    "the connection to Home Assistant was lost before it answered; it may "
                    "have done it nevertheless"
                )
            return answer(ha)

        deadline = time.monotonic() + _SEND_TIMEOUT
        while time.monotonic() < deadline:
            # The request is sent already: a busy project only delays the answer.
            with contextlib.suppress(ProjectBusyError):
                if (found := ctx.run_locked(ask)) is not None:
                    return found
            time.sleep(_POLL_SECONDS)
        raise ToolError("Home Assistant did not answer in time")

    @contextlib.contextmanager
    def listening(
        name: Literal["on_history", "on_areas_applied", "on_entities_created"],
        take: Callable[[Any], None],
    ) -> Generator[None]:
        """Call ``take`` with what the service tells ``name``, besides the window that listens
        there, until the tool ends, also with an error."""
        ha = service()
        previous: Callable[[Any], None] | None = getattr(ha, name)

        def both(value: Any) -> None:
            if previous is not None:
                previous(value)
            take(value)

        def stop() -> None:
            if getattr(ha, name) is both:
                setattr(ha, name, previous)

        ctx.run_on_ui(lambda: setattr(ha, name, both))
        try:
            yield
        finally:
            ctx.run_on_ui(stop)

    def status() -> dict[str, Any]:
        ha = service()
        return {
            "state": ha.state.value,
            "connected": ha.connected,
            "knx_loaded": ha.knx_loaded,
            "linked": ha.linked,
            "auto_update": ha.auto_update,
            "decision_waiting": ha.wants_question(),
            "opened_last_modified": ha.opened_last_modified,
            "project_in_home_assistant": ha.knx_project,
            "error": ha.error,
            "home_assistant_version": ha.home_assistant_version or None,
            "xknxproject": ha.xknxproject_version,
            "xknxproject_supported": ha.xknxproject_supported,
            "xknxproject_format": ha.xknxproject_format,
            "xknxproject_versions": list(SUPPORTED_VERSIONS),
            "unsupported": ha.unsupported_text(),
            # How the KNX integration reaches the bus: {type, transport, host, port}.
            "knx_connection": ha.connection,
        }

    @tool("read")
    def home_assistant_status() -> dict[str, Any]:
        """Whether Home Assistant's KNX integration uses the open project (the Home Assistant
        menu). Returns {state, connected, knx_loaded, linked, auto_update, decision_waiting,
        opened_last_modified, project_in_home_assistant, error, home_assistant_version, xknxproject,
        xknxproject_supported, xknxproject_format, xknxproject_versions, unsupported,
        knx_connection}.
        state: "unavailable" (the integration is not connected), "knx_missing" (the KNX
        integration is not set up), "unsupported" (Home Assistant's xknxproject is one this
        editor version cannot write project data for: nothing is sent, unsupported says so),
        "no_project" (none open here), "not_linked" (the KNX
        integration holds no project or another one: project_in_home_assistant names it),
        "older_copy" (it holds a newer version of the open project, or may hold one: the copy
        open here is not sent until the user decides), "up_to_date", "pending" (changes not
        sent yet: they are sent a moment after the last change when auto_update is on),
        "building" (preparing project data), "sending" or "failed" (error says why). auto_update
        is the setting home_assistant_auto_update (settings_get/settings_set, on by default).
        decision_waiting: true while the user is asked whether to use the open project
        ("not_linked") or to replace the newer version with it ("older_copy"):
        home_assistant_use_project says yes, home_assistant_decline_project not now.
        opened_last_modified: when the open project was last changed before it was opened ("":
        never; null: none open).
        project_in_home_assistant: {name, guid, tool_version, created_by, last_modified} of the
        project the KNX integration holds, or null. Its last_modified is the time of the last
        change, which makes a copy opened with an earlier one an older copy; ending with
        "+00:00" instead of "Z" it is the time an earlier version of the editor sent it, and a
        copy not changed since may be older. linked: it holds the open project.
        xknxproject: the xknxproject version Home Assistant has installed (null: not reported,
        by an older integration; the editor's own format is sent then); xknxproject_format: the
        major.minor the project is sent in (null when unsupported); xknxproject_versions: the
        major.minor versions this editor writes project data for; xknxproject_supported: false
        when Home Assistant's is none of them; unsupported: the text the editor shows then
        (else null). knx_connection: how the KNX integration reaches the bus, {type ("tunneling" or
        "routing"), transport ("tunneling", "tunneling_tcp", their "_secure" variants,
        "routing", "routing_secure" or "automatic"), host (the gateway, or the multicast group),
        port}, or null; connection_configure + connection_connect with them connect the editor
        the same way (not a secure or automatic one). While the editor has no connection of its
        own, monitor_send_read / monitor_send_write go over the KNX integration's."""
        return ctx.run_locked(status)

    @tool("destructive", open_world=True)
    def home_assistant_use_project() -> dict[str, Any]:
        """Send the open project to Home Assistant's KNX integration now (Use Project in Home
        Assistant, or Update Home Assistant Now): it replaces the project the KNX integration
        holds (one uploaded there, another editor project, or in the state "older_copy" a newer
        version of this one). Its group monitor, project view,
        address pickers and entity suggestions then use this project; entities, automations and
        the KNX integration's settings stay as they are. Waits until Home Assistant took it and
        returns the state as home_assistant_status does."""
        require_project(ctx)

        def _send() -> int | None:
            ha = service()
            return ha.link_generation if ha.send_now() else None

        generation = ctx.run_locked(_send)
        if generation is None:
            current = ctx.run_locked(status)
            if current["unsupported"] is not None:
                raise ToolError(current["unsupported"])
            raise ToolError(
                f"the project cannot be sent now (state: {current['state']})"
            )

        def _sent(_ha: HomeAssistantService) -> dict[str, Any] | None:
            current = status()
            return None if current["state"] in ("building", "sending") else current

        current = wait(generation, _sent)
        if current["state"] == "failed":
            raise ToolError(
                f"Home Assistant did not take the project: {current['error']}"
            )
        return current

    @tool("write")
    def home_assistant_decline_project() -> dict[str, Any]:
        """Answer the question home_assistant_status reports as decision_waiting with Not Now:
        Home Assistant keeps the project it holds, and the open one is not sent while it stays
        open, also after edits, until home_assistant_use_project. The question is not asked again
        until the editor is restarted, unless Home Assistant holds another version then. (An older
        copy that was edited has a newer time once it is opened again, and is sent then.) Returns
        the state as home_assistant_status does."""
        require_project(ctx)

        def _decline() -> dict[str, Any]:
            ha = service()
            if not ha.wants_question():
                raise ToolError(
                    f"there is nothing to decide now (state: {ha.state.value})"
                )
            ha.decline()
            return status()

        return ctx.run_locked(_decline)

    @tool("read")
    def home_assistant_group_address_usage(
        group_address_id: int | None = None, group_address: str | None = None
    ) -> dict[str, Any]:
        """What Home Assistant does with a group address (its details' Home Assistant section):
        identify it by ``group_address_id`` OR ``group_address`` (printed, e.g. "1/2/3"). Returns
        {group_address_id, address, known, sends, users}: known is false while the integration is
        not connected; sends is true when Home Assistant sends to it (an entity's command, an
        expose, the time server: then it has a sender without a device of the project); users
        are {kind ("entity", "expose", "time"), name, entity_id, platform, state, ui (false for an
        entity from YAML), disabled}."""
        require_project(ctx)
        from editor_mcp.tools.project import require_group_address_id

        def _read() -> dict[str, Any]:
            ha = service()
            ga_id = require_group_address_id(
                ctx.api.project, group_address_id, group_address
            )
            ga = ctx.api.project.get_group_address(ga_id)
            assert ga is not None  # proven by require_group_address_id
            usage = ha.usage.get(ga.raw)
            return {
                "group_address_id": ga_id,
                "address": ga.address,
                "known": ha.connected,
                "sends": usage.sends if usage is not None else False,
                "users": list(usage.users) if usage is not None else [],
            }

        return ctx.run_locked(_read)

    @tool("destructive", open_world=True)
    def home_assistant_load_telegrams(hours: int = 24) -> dict[str, Any]:
        """Load the group telegrams Home Assistant's KNX integration recorded in the last
        ``hours`` hours into the Group Monitor, in place of its entries (Load Telegrams from
        Home Assistant; recording stops, as after loading a recording). Read them with the
        network_* tools. Waits until they are there and returns {loaded}. Without a bus
        connection of the editor, the Group Monitor shows Home Assistant's live telegrams
        anyway."""
        if hours < 1:
            raise ToolError("hours must be at least 1")
        loaded: list[int] = []

        def _ask() -> int:
            ha = service()
            if not ha.request_history(hours):
                raise ToolError(
                    "Home Assistant cannot be asked now (not connected, or busy)"
                )
            return ha.link_generation

        def _loaded(ha: HomeAssistantService) -> int | None:
            if ha.history_error is not None:
                raise ToolError(
                    f"the telegrams could not be loaded: {ha.history_error}"
                )
            return loaded[0] if loaded else None

        with listening("on_history", lambda telegrams: loaded.append(len(telegrams))):
            return {"loaded": wait(ctx.run_locked(_ask), _loaded)}

    def area_row(row: AreaRow) -> dict[str, Any]:
        planned = row.planned
        return {
            "space_id": planned.space_id,
            "kind": planned.kind,
            "name": planned.name,
            "path": planned.path,
            "floor_space_id": planned.floor_space_id,
            "level": planned.level,
            "state": row.state.value,
            "name_in_home_assistant": row.current_name or None,
            "unclear": row.unclear,
        }

    @tool("read")
    def home_assistant_areas() -> dict[str, Any]:
        """The project's floors and areas as Home Assistant gets them (Floors and Areas…): a
        floor of a building becomes a floor, a room, corridor or stairway an area on its floor.
        Returns {items, count}; each item has {space_id, kind ("floor" or "area"), name (in Home
        Assistant; with several buildings a floor's starts with its building's), path,
        floor_space_id (an area's floor), level (a floor's, from its number), state,
        name_in_home_assistant, unclear}. state: "new" (Home Assistant has none of this name),
        "match" (it has one, not linked yet or only by an earlier version of the editor), "linked",
        or "renamed" (linked, but named otherwise there: the space was renamed). A link stays with
        its space when the project is exported and read in again. unclear (null: nothing) tells
        what is not certain: "link" (with "renamed", an earlier version of the editor made the
        link, which can be that of another space; with "new" or "match", the space was linked as a
        floor and is an area now, or the other way round) or "floor" (not there or not linked yet,
        and the link of its floor is unclear: it could get on a wrong floor)."""
        require_project(ctx)
        return _items(
            ctx.run_locked(lambda: [area_row(r) for r in service().area_rows()])
        )

    @tool("write", open_world=True)
    def home_assistant_apply_areas(
        space_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Create the floors and areas of the spaces ``space_ids`` in Home Assistant, link them
        to ones of the same name, or rename linked ones as here (Floors and Areas…, Apply);
        without space_ids every one not linked as it is here, except the unclear ones (see
        home_assistant_areas): pass their space_ids only if name_in_home_assistant is the right
        one, as applying renames it. Links of an earlier version of the editor are replaced by
        ones that last. Nothing in Home Assistant is removed. Waits until Home Assistant took them; returns {changed} and the rows as
        home_assistant_areas gives them."""
        require_project(ctx)
        applied: list[int] = []

        def _apply() -> int:
            ha = service()
            all_rows = ha.area_rows()
            _refuse_unknown(
                space_ids,
                (r.planned.space_id for r in all_rows),
                "no floor or area of home_assistant_areas has the space_id",
            )
            rows = [
                r
                for r in all_rows
                if r.state is not AreaState.LINKED
                and (
                    r.unclear is None
                    if space_ids is None
                    else r.planned.space_id in space_ids
                )
            ]
            left_out = space_ids is None and any(r.unclear for r in all_rows)
            if not rows and left_out:
                raise ToolError(
                    "nothing certain to apply: pass the space_ids of the unclear ones of "
                    "home_assistant_areas that are right"
                )
            if not rows:
                raise ToolError("nothing to apply: every space is linked as it is here")
            if not ha.apply_areas(rows):
                raise ToolError(
                    "Home Assistant cannot be asked now (not connected, or busy)"
                )
            return ha.link_generation

        def _applied(ha: HomeAssistantService) -> dict[str, Any] | None:
            if ha.areas_error is not None:
                raise ToolError(f"Home Assistant did not take them: {ha.areas_error}")
            if not applied:
                return None
            return {
                "changed": applied[0],
                **_items([area_row(r) for r in ha.area_rows()]),
            }

        with listening("on_areas_applied", applied.append):
            return wait(ctx.run_locked(_apply), _applied)

    def space_to_add(space: HomeAssistantSpace) -> dict[str, Any]:
        return {
            "ha_id": space.ha_id,
            "kind": space.kind,
            "name": space.name,
            "level": space.level,
            "floor_id": space.floor_id,
            "floor_name": space.floor_name,
        }

    def spaces_to_add() -> dict[str, Any]:
        ha = service()
        return {
            **_items([space_to_add(s) for s in ha.spaces_to_add()]),
            "buildings": [{"space_id": b.id, "name": b.name} for b in ha.buildings()],
        }

    @tool("read")
    def home_assistant_spaces_to_add() -> dict[str, Any]:
        """Home Assistant's floors and areas the project has no floor or room for: none of its
        spaces is linked to them, and none of the project's floors or areas (as
        home_assistant_areas names them) has their name (Floors and Areas…, From Home
        Assistant). Returns {items, count, buildings}; each item has {ha_id (Home Assistant's
        floor_id or area_id), kind ("floor" or "area"), name, level (a floor's), floor_id and
        floor_name (an area's floor, null: none)}; buildings are the project's buildings
        {space_id, name} they can be added to."""
        require_project(ctx)
        return ctx.run_locked(spaces_to_add)

    @tool("write", open_world=True, edits_project=True)
    def home_assistant_add_spaces(
        ha_ids: list[str] | None = None,
        building_space_id: int | None = None,
    ) -> dict[str, Any]:
        """Add Home Assistant's floors and areas ``ha_ids`` (of home_assistant_spaces_to_add;
        without ha_ids all of them) to the project (Floors and Areas…, Add to Project): floors
        as floors of the building ``building_space_id`` (default: the first building; a new one
        named like Home Assistant's home when the project has none), with their level as
        number, areas as rooms on the floor they are on there (on no floor: in the building).
        One undo step. Then each space is linked to the floor or area it was made from, which
        keeps its name in Home Assistant. Returns {added} and what is left to add, as
        home_assistant_spaces_to_add gives it."""
        require_project(ctx)

        def _add() -> dict[str, Any]:
            ha = service()
            missing = ha.spaces_to_add()
            _refuse_unknown(
                ha_ids,
                (s.ha_id for s in missing),
                "not among those of home_assistant_spaces_to_add",
            )
            spaces = [s for s in missing if ha_ids is None or s.ha_id in ha_ids]
            if not spaces:
                raise ToolError(
                    "nothing to add: the project has a space for each of them"
                )
            if building_space_id is not None and building_space_id not in {
                b.id for b in ha.buildings()
            }:
                raise ToolError(f"no building with space_id {building_space_id}")
            added = ha.add_spaces(spaces, building_space_id)
            return {"added": added, **spaces_to_add()}

        return ctx.run_locked(_add)

    def address_to_add(address: HomeAssistantAddress) -> dict[str, Any]:
        style = ctx.api.project.group_address_style
        return {
            "group_address": format_ga(address.raw, style),
            "name": address.name,
            "dpt": address.dpt,
            "used_by": list(address.users),
        }

    @tool("read")
    def home_assistant_group_addresses_to_add() -> dict[str, Any]:
        """The group addresses Home Assistant's KNX integration uses (its entities, exposes and
        time server) that the project does not have (Group Addresses from Home Assistant…).
        Returns {items, count}; each item has {group_address (printed in the project's style),
        name (of the first entity using it, else of the expose or time server), dpt (the
        datapoint type Home Assistant uses it with, e.g. "9.001"; null: unknown), used_by
        (entity ids, or names of exposes and the time server)}."""
        require_project(ctx)
        return _items(
            ctx.run_locked(
                lambda: [address_to_add(a) for a in service().addresses_to_add()]
            )
        )

    @tool("write", edits_project=True)
    def home_assistant_add_group_addresses(
        group_addresses: list[str] | None = None,
    ) -> dict[str, Any]:
        """Add the group addresses ``group_addresses`` (printed, of
        home_assistant_group_addresses_to_add; without them all of them) to the project with
        their names and datapoint types (Group Addresses from Home Assistant…, Add to Project),
        one undo step. Returns {added} and what is left to add, as
        home_assistant_group_addresses_to_add gives it."""
        require_project(ctx)

        def _add() -> dict[str, Any]:
            ha = service()
            style = ctx.api.project.group_address_style
            wanted = set(group_addresses) if group_addresses is not None else None
            missing = ha.addresses_to_add()
            _refuse_unknown(
                wanted,
                (format_ga(a.raw, style) for a in missing),
                "not among those of home_assistant_group_addresses_to_add",
            )
            addresses = [
                a
                for a in missing
                if wanted is None or format_ga(a.raw, style) in wanted
            ]
            if not addresses:
                raise ToolError("nothing to add: the project has each of them")
            added = ha.add_group_addresses(addresses)
            return {
                "added": added,
                **_items([address_to_add(a) for a in ha.addresses_to_add()]),
            }

        return ctx.run_locked(_add)

    @tool("read")
    def home_assistant_suggest_tunnel_group_addresses(
        interface: str,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """The group addresses of the project that Home Assistant's KNX integration uses (its
        entities, exposes and time server) and that are not assigned to a tunnel yet (Suggest
        from Home Assistant… in the Device panel). While they are not assigned to the tunnel Home
        Assistant is connected through, a coupler may keep their telegrams from it. Identify the
        IP interface by ``node_id`` OR ``device_address`` (its own individual address like
        "1.0.30"); pass exactly one. ``interface`` is the tunnel's ref_id from
        project_get_bus_interfaces or its individual address like "1.0.251"; Home Assistant does
        not report which tunnel it uses, but knx_connection of home_assistant_status has the host
        of the IP interface it is connected to (type "routing": it uses no tunnel). Fails while
        Home Assistant has not reported any group address it uses; no items mean that nothing is
        missing. Changes nothing: assign them with
        project_change_bus_interface_group_addresses (action "add", group_address_ids). Returns
        {items, count, not_in_project, couplers}; each item has {group_address_id, group_address
        (printed), name, used_by (entity ids, or names of exposes and the time server)};
        not_in_project is how many group addresses Home Assistant uses that the project does not
        have (see home_assistant_group_addresses_to_add); couplers is how many group addresses
        each coupler lets through before and after assigning all items, {node_id, address, name,
        before, after} (project_preview_bus_interface_group_addresses gives it for some of
        them)."""
        require_project(ctx)
        from editor_mcp.tools.project import (
            coupler_routing_dicts,
            require_bus_interface,
            require_device,
        )

        def _read() -> dict[str, Any]:
            ha = service()
            project = ctx.api.project
            device = require_device(project, node_id, device_address)
            tunnel = require_bus_interface(project, device, interface)
            if tunnel.access != "Tunneling":
                raise ToolError(f"{interface!r} is no tunnel but {tunnel.access}")
            if not ha.connected:
                raise ToolError("Home Assistant's integration is not connected")
            suggested = ha.addresses_for_tunnel(tunnel)
            if suggested is None:
                raise ToolError(
                    "Home Assistant has not reported any group address it uses; "
                    "home_assistant_status tells whether its KNX integration is loaded"
                )
            users = suggested.users
            return {
                **_items(
                    [
                        {
                            "group_address_id": ga.id,
                            "group_address": ga.address,
                            "name": ga.name,
                            "used_by": list(users[ga.id]),
                        }
                        for ga in project.group_addresses
                        if ga.id in users
                    ]
                ),
                "not_in_project": suggested.not_in_project,
                "couplers": coupler_routing_dicts(project, device, tunnel, add=users),
            }

        return ctx.run_locked(_read)

    def entity_row(row: EntityRow) -> dict[str, Any]:
        candidate = row.candidate
        state = (
            ("changed" if row.downloaded else "changed_not_downloaded")
            if row.created is not None and row.changed
            else "created"
            if row.created is not None
            else "existing"
            if row.existing
            else "unchecked"
            if row.check is None
            else "not_possible"
            if row.check
            else "new"
        )
        return {
            "function_id": candidate.function_id,
            "name": candidate.name,
            "path": candidate.path,
            "platform": candidate.platform,
            "knx": candidate.knx,
            "group_addresses": list(candidate.group_addresses),
            "area_id": row.area_id,
            "state": state,
            "entity_id": row.created,
            "existing_entity_ids": list(row.existing),
            "reason": row.check or None,
            "source": candidate.source,
            "unmatched": list(candidate.unmatched),
            "unclear": row.unclear,
            "addresses": address_uses(candidate.uses),
            "unclear_roles": candidate.unclear_roles,
        }

    def address_uses(uses: Iterable[AddressUse]) -> list[dict[str, Any]]:
        return [
            {"address": u.address, "role": u.role or None, "certain": u.certain}
            for u in uses
        ]

    def without_entity(rows: list[EntityRow]) -> list[dict[str, Any]]:
        ha = service()
        return [
            {
                "function_id": f.function_id,
                "path": f.path,
                "function_type": f.function_type,
                "reason": "missing_roles" if f.missing else "function_type",
                "missing_roles": list(f.missing),
                "addresses": address_uses(f.uses),
                "entity_id": ha.entity_links.get(f.key),
            }
            for f in ha.functions_without_entity(rows)
        ]

    def orphan_row(orphan: OrphanEntity) -> dict[str, Any]:
        return {"entity_id": orphan.entity_id, "functions": list(orphan.functions)}

    def suggestions_state() -> dict[str, Any]:
        ha = service()
        return {
            "source": "home_assistant" if ha.uses_function_suggestions else "editor",
            "supported": ha.function_suggestions_supported,
            "hints": ha.function_suggestion_hints,
            "error": ha.suggestions_error,
        }

    def checked_rows() -> list[EntityRow]:
        """The rows once Home Assistant has checked them."""

        def checked(ha: HomeAssistantService) -> list[EntityRow] | None:
            rows = ha.entity_rows()
            # Those of Home Assistant's suggestions once they are there.
            if not ha.function_suggestions_pending:
                ha.check_entities(rows)
                if not rows or ha.entities_checked(rows):
                    return rows
                if not ha.connected:
                    raise ToolError("Home Assistant's integration is not connected")
            return None

        return wait(ctx.run_locked(lambda: service().link_generation), checked)

    def refuse_unknown_functions(
        function_ids: list[int] | None, rows: list[EntityRow]
    ) -> None:
        _refuse_unknown(
            function_ids,
            (r.candidate.function_id for r in rows),
            "home_assistant_entities has no entity for the function_id",
        )

    @tool("read", open_world=True)
    def home_assistant_entities() -> dict[str, Any]:
        """The entities the project's building functions become in Home Assistant's KNX
        integration (Entities from Functions…), each checked by Home Assistant: a switchable or
        dimmable light, a switch or sun protection becomes a light, switch or cover, heating
        with its room temperature and setpoint a climate entity (its setpoint written and read
        back on one address; valve and operating mode where the function has them), with the
        group addresses of its roles, named like the function, in the area its room became
        (home_assistant_areas). A KNX integration that suggests entities for building functions
        makes them instead while it holds the open project: its platform, configuration and
        name (prefixed with the room where names repeat); a function it suggests nothing for
        keeps the editor's own (source "editor").
        Returns {items, count, without_entity, suggestions}; each item has {function_id, name, path,
        platform, knx (the configuration), group_addresses, area_id, state, entity_id,
        existing_entity_ids, reason, source ("home_assistant" or "editor": who made it),
        unmatched (what of the function Home Assistant could not use), unclear}. state: "new" (Home
        Assistant takes it), "existing" (an entity uses its address already), "created"
        (entity_id), "changed" (created, but its function has other group addresses now:
        home_assistant_update_entities), "changed_not_downloaded" (the same, and devices of the
        function have links to download first), "not_possible" (reason). unclear (null: nothing)
        tells what is not certain, as functions and spaces get new numbers when a project is read
        in again: "link" (changed, and the entity does not write to the function's main address,
        or another function has that address too: it can be another function's entity) or "area"
        (not created yet, and area_id can be another room's). addresses tells what each group
        address of the function is used for: [{address, role (of KNX, e.g. "SwitchOnOff" writes and
        "InfoOnOff" reports; from Home Assistant's suggestions also a configuration key; null: not
        used), certain}]. certain is false where neither a stored role, the datapoint type nor the
        linked group objects tell the role: it is a guess, the entity may write to the wrong
        address, and unclear_roles of the item is true. Unclear ones (unclear or unclear_roles) are
        only created or updated by their function_ids: do that only once the user confirmed the
        roles. without_entity are the functions that give no entity: [{function_id, path,
        function_type, reason ("function_type": there is none for this type, "missing_roles": no
        group address for missing_roles), missing_roles, addresses, entity_id (created for it
        before, else null)}]. suggestions: {source (of the items), supported
        (the KNX integration has function suggestions), hints (what it says about the
        functions, e.g. {state: "ok"}), error (why its suggestions could not be read)}."""
        require_project(ctx)
        rows = checked_rows()
        return {
            **_items([entity_row(r) for r in rows]),
            "without_entity": ctx.run_locked(lambda: without_entity(rows)),
            "suggestions": ctx.run_locked(suggestions_state),
        }

    @tool("write", open_world=True)
    def home_assistant_create_entities(
        function_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Create the entities of the functions ``function_ids`` in Home Assistant (Entities from
        Functions…, Create); without function_ids every "new" one of home_assistant_entities
        where nothing is unclear (neither unclear nor unclear_roles). Only "new" ones are created. Waits until Home Assistant created them; returns {created}
        and the rows as home_assistant_entities gives them, with a reason for each one that was
        not created."""
        require_project(ctx)
        checked = checked_rows()
        refuse_unknown_functions(function_ids, checked)
        new = [
            r for r in checked if r.check == "" and r.created is None and not r.existing
        ]
        rows = [r for r in new if _wanted(r, function_ids)]
        if not rows:
            changed = any(
                r.changed
                and (function_ids is None or r.candidate.function_id in function_ids)
                for r in checked
            )
            raise ToolError(
                "nothing to create: no new entity among them"
                + _unclear_left(new, function_ids)
                + (
                    "; home_assistant_update_entities is for those that exist already and "
                    "have other group addresses"
                    if changed
                    else ""
                )
            )
        done: list[int] = []

        def _create() -> int:
            ha = service()
            if not ha.create_entities(rows):
                raise ToolError(
                    "Home Assistant cannot be asked now (not connected, or busy)"
                )
            return ha.link_generation

        def _created(ha: HomeAssistantService) -> dict[str, Any] | None:
            if not done:
                return None
            # The request as a whole failed.
            if (error := ha.entity_errors.get("")) is not None:
                raise ToolError(f"Home Assistant did not create them: {error}")
            current = ha.entity_rows()
            items = [entity_row(r) for r in current]
            for item, row in zip(items, current, strict=True):
                if (error := ha.entity_errors.get(row.candidate.key)) is not None:
                    item["reason"] = error
            return {"created": done[0], **_items(items)}

        with listening("on_entities_created", done.append):
            return wait(ctx.run_locked(_create), _created)

    def request(ask: Callable[[HomeAssistantService], bool]) -> None:
        """Send a follow-up request with ``ask`` and wait until Home Assistant answered it;
        raises its error."""

        def send() -> int:
            ha = service()
            # Not the error of an earlier request.
            ha.request_error = None
            if not ask(ha):
                raise ToolError(
                    ha.request_error
                    or "Home Assistant cannot be asked now (not connected)"
                )
            return ha.link_generation

        def answered(ha: HomeAssistantService) -> bool | None:
            if ha.requesting:
                return None
            if ha.request_error:
                raise ToolError(f"Home Assistant: {ha.request_error}")
            return True

        wait(ctx.run_locked(send), answered)

    @tool("write", open_world=True)
    def home_assistant_update_entities(
        function_ids: list[int] | None = None,
    ) -> dict[str, Any]:
        """Give the entities created for building functions the group addresses their functions
        have now (Entities from Functions…, Apply, for "changed" rows of
        home_assistant_entities); only entities whose devices have their links downloaded
        ("changed_not_downloaded": download those devices first), without function_ids all of
        them that are not unclear: pass the function_ids of unclear ones only if entity_id is
        the right one and the roles of its addresses are. Their names and the rest stay. Returns the rows as home_assistant_entities."""
        require_project(ctx)

        def _update(ha: HomeAssistantService) -> bool:
            current = ha.entity_rows()
            refuse_unknown_functions(function_ids, current)
            changed = [r for r in current if r.changed and r.downloaded]
            rows = [r for r in changed if _wanted(r, function_ids)]
            if not rows:
                raise ToolError(
                    "nothing to update: no changed entity with downloaded devices"
                    + _unclear_left(changed, function_ids)
                )
            return ha.update_entities(rows)

        request(_update)
        return _items(
            [entity_row(r) for r in ctx.run_locked(lambda: service().entity_rows())]
        )

    @tool("read")
    def home_assistant_orphan_entities() -> dict[str, Any]:
        """The entities created for building functions the project no longer has (or that no
        longer make an entity): {items: [{entity_id, functions}], count}. After a project was read
        in again, its functions have new numbers, and entities that are still needed can be listed
        here too: functions are the paths of the project's functions whose main group address the
        entity still writes to. Check each one before removing it."""
        require_project(ctx)
        orphans = ctx.run_locked(lambda: service().orphans())
        return _items([orphan_row(o) for o in orphans])

    @tool("destructive", open_world=True)
    def home_assistant_remove_entities(entity_ids: list[str]) -> dict[str, Any]:
        """Remove entities of home_assistant_orphan_entities from Home Assistant (Entities from
        Functions…, Entities of Removed Functions); only those. Returns the orphans left."""
        require_project(ctx)

        def _remove(ha: HomeAssistantService) -> bool:
            removable = ha.orphans()
            _refuse_unknown(
                entity_ids,
                (o.entity_id for o in removable),
                "no entity of a removed function",
            )
            keys = [o.key for o in removable if o.entity_id in entity_ids]
            if not keys:
                raise ToolError("pass at least one entity id")
            return ha.remove_entities(keys)

        request(_remove)
        orphans = ctx.run_locked(lambda: service().orphans())
        return _items([orphan_row(o) for o in orphans])

    def served() -> dict[str, Any]:
        current = ctx.run_locked(lambda: service().time_server)
        if current is None:
            raise ToolError("the KNX integration is not set up or not connected")
        return dict(current)

    @tool("read")
    def home_assistant_time_server() -> dict[str, Any]:
        """Where the KNX integration's time server sends the time, the date and the date with
        time (Time Server…): {time, date, datetime}, each a printed group address or null."""
        return served()

    @tool("write", open_world=True)
    def home_assistant_set_time_server(
        time_address: str | None = None,
        date_address: str | None = None,
        datetime_address: str | None = None,
    ) -> dict[str, Any]:
        """Let the KNX integration's time server send the time, the date and the date with time
        to these printed group addresses (Time Server…, Apply); null for none. The addresses
        need the data type of a time (10.001), a date (11.001) or a date with time (19.001).
        Returns the time server as home_assistant_time_server."""
        addresses = {
            "time": time_address,
            "date": date_address,
            "datetime": datetime_address,
        }
        request(lambda ha: ha.set_time_server(addresses))
        return served()

    @tool("destructive", open_world=True)
    def home_assistant_send_keys() -> dict[str, Any]:
        """Make the keys of the project's Data Secure group addresses the keyring of Home
        Assistant's KNX integration (Send Keys to Home Assistant…), replacing its keyring; the
        KNX integration is loaded again. Refused while it connects with KNX Secure (its keyring
        holds that connection's keys). Returns {sent: true}."""
        require_project(ctx)

        def _send(ha: HomeAssistantService) -> bool:
            if ha.keyring_refused is not None:
                raise ToolError(ha.keyring_refused)
            return ha.send_keys()

        request(_send)
        return {"sent": True}

    @tool("read")
    def home_assistant_project_model(section: str | None = None) -> dict[str, Any]:
        """The open project as it is sent to Home Assistant's KNX integration (xknxproject's
        project format, in the version Home Assistant has installed: see xknxproject_format of
        home_assistant_status; outside Home Assistant, or when the editor cannot write that
        version, in the editor's own). Without ``section``: {info, counts} with the number of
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
            # Home Assistant can reconnect with another version during the build: read the
            # destination now, so the result has the format it takes at this moment.
            ha = ctx.home_assistant
            if ha is None:
                return None, INSTALLED_VERSION
            return ha.xknxproject_format, ha.xknxproject_version or INSTALLED_VERSION

        # An edit during the build makes its result stale: build once more from the project as
        # it is then, so an ordinary edit does not fail the call.
        for _attempt in range(2):
            snapshot, key = ctx.run_locked(capture)
            built = snapshot.build(Event())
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
