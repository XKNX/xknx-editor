# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""MCP tools for the comments, installation hints, descriptions and numbers of project elements,
the properties of a group object, the project name, every group-address link at once and which
devices talk to which over them (the Bus Diagram's Links view).

Comments and installation hints are rich text (paragraphs of bold/italic/underlined runs), stored
as RTF. The tools read and write them as plain ``text`` (one paragraph per line) or as
``paragraphs`` of runs, and store them the way the editor's Comment tab does.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastmcp.exceptions import ToolError
from pydantic import Field

from editor_mcp.context import McpContext, make_tool, require_project
from editor_mcp.parts import check_part, list_part
from editor_mcp.tools.project import (
    Name,
    check_com_objects,
    check_datapoint_type,
    com_object_dict,
    locked_flags,
    require_device,
    require_group_address_id,
)
from xknxeditor.app.device import ComObjectFlags, object_direction
from xknxeditor.app.plugins.bus_diagram.flow import (
    GroupObject,
    Member,
    Scope,
    address_key,
    device_group_objects,
    in_scope,
    project_hubs,
)
from xknxeditor.app.plugins.project.code_page import code_page_text
from xknxeditor.app.plugins.project.service import interface_bus_access
from xknxeditor.proj.core.medium import MEDIUM_NAMES, medium_name
from xknxeditor.proj.core.rich_text import (
    RichText,
    Span,
    parse_rich_text,
    plain_text,
    rich_text_rtf_like,
)
from xknxeditor.proj.core.text_limits import MAX_PROJECT_NAME

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.proj.core.service import DeviceLinkInfo

CommentKind = Literal[
    "project",
    "area",
    "line",
    "segment",
    "device",
    "space",
    "function",
    "trade",
    "group_range",
    "group_address",
]
CommentField = Literal["comment", "installation_hints"]
DescriptionKind = Literal[
    "area",
    "line",
    "segment",
    "group_range",
    "group_address",
    "space",
    "function",
    "trade",
]
NumberKind = Literal["area", "line", "group_range", "group_address", "space"]
ElementKind = Literal[
    "area", "line", "segment", "group_range", "group_address", "function", "trade"
]
StatusKind = Literal[
    "project", "area", "line", "segment", "device", "space", "function", "trade"
]
# The CompletionStatus values (models.COMPLETION_STATUSES), shown as Unknown, Editing, Finished
# design, Finished commissioning, Tested, Accepted and Locked.
Status = Literal[
    "Undefined",
    "Editing",
    "FinishedDesign",
    "FinishedCommissioning",
    "Tested",
    "Accepted",
    "Locked",
]
Priority = Literal["Low", "High", "Alert"]
BackboneMedium = Literal["IP", "TP"]
# The project's name; the KNX project schema allows it fewer characters than the others.
ProjectName = Annotated[str, Field(max_length=MAX_PROJECT_NAME)]
# The network latencies of the backbone's IP routing, in milliseconds.
Latency = Literal[400, 1000, 2000, 4000, 8000]
_MEDIA: dict[str, str] = {name: medium for medium, name in MEDIUM_NAMES.items()}

_FORMATS = ("bold", "italic", "underline")


def comment_dict(kind: str, element_id: int, field: str, stored: str) -> dict[str, Any]:
    """A stored comment as the tools return it: plain text and the formatted paragraphs."""
    text = parse_rich_text(stored)
    return {
        "kind": kind,
        "element_id": element_id,
        "field": field,
        "text": plain_text(text),
        "paragraphs": [
            [
                {"text": span.text} | {f: True for f in _FORMATS if getattr(span, f)}
                for span in paragraph
            ]
            for paragraph in text
        ],
    }


def comment_rich_text(
    text: str | None, paragraphs: list[list[dict[str, Any]]] | None
) -> RichText:
    """The rich text of exactly one of ``text`` (plain, one paragraph per line) and
    ``paragraphs`` (runs of ``{text, bold?, italic?, underline?}``)."""
    if (text is None) == (paragraphs is None):
        raise ToolError("pass exactly one of text or paragraphs")
    if text is not None:
        # Not parse_rich_text: a text that looks like RTF is text here.
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        return tuple((Span(line),) if line else () for line in lines) if text else ()
    assert paragraphs is not None
    result: list[tuple[Span, ...]] = []
    for paragraph in paragraphs:
        runs: list[Span] = []
        for run in paragraph:
            value = run.get("text")
            if not isinstance(value, str):
                raise ToolError("every run of a paragraph needs a text string")
            unknown = set(run) - {"text", *_FORMATS}
            if unknown:
                raise ToolError(f"unknown run fields: {', '.join(sorted(unknown))}")
            if any(not isinstance(run.get(f, False), bool) for f in _FORMATS):
                raise ToolError("bold, italic and underline are true or false")
            runs.append(
                Span(
                    value,
                    run.get("bold", False),
                    run.get("italic", False),
                    run.get("underline", False),
                )
            )
        result.append(tuple(runs))
    return tuple(result)


def set_comment(
    project: ProjectService,
    kind: str,
    element_id: int,
    field: str,
    text: RichText,
) -> str:
    """Store ``text`` as an element's comment or a device's installation hints (one undo step;
    nothing when it does not change); returns what is stored then."""
    if field == "installation_hints" and kind != "device":
        raise ToolError("only a device has installation hints")
    stored = project.comment(kind, element_id, field)
    if stored is None:
        raise ToolError(f"no {kind} with id {element_id}")
    if text != parse_rich_text(stored):
        project.set_comment(kind, element_id, rich_text_rtf_like(text, stored), field)
    return project.comment(kind, element_id, field) or ""


def status_target(
    project: ProjectService,
    kind: str,
    element_id: int | None,
    device_address: str | None,
) -> int:
    """The id ``SetCompletionStatus`` takes for ``kind``: a device by its node_id OR its
    individual address, the project as 0, any other element by its id; checked to exist."""
    if kind == "device":
        return require_device(project, element_id, device_address).node_id
    if device_address is not None:
        raise ToolError("device_address is only for kind device")
    target = 0 if kind == "project" else element_id
    if target is None:
        raise ToolError(f"pass the element_id of the {kind}")
    if project.completion_status(kind, target) is None:
        raise ToolError(f"no {kind} with id {target}")
    return target


def set_description(
    project: ProjectService, kind: str, element_id: int, description: str
) -> None:
    """Set the description of an area, line, segment, group range, group address, space,
    function or trade (one undo step; nothing when it does not change)."""
    if kind == "space":
        space = project.find_space(element_id)
        if space is None:
            raise ToolError(f"no space with id {element_id}")
        if space.description != description:
            project.set_space_description(element_id, description)
        return
    if project.element_details(kind, element_id) is None:
        raise ToolError(f"no {kind} with id {element_id}")
    project.set_element_description(kind, element_id, description)


def _link_object_direction(link: DeviceLinkInfo) -> str | None:
    """The direction of the group object of ``link`` by its flags; None when the project does not
    know one of them, as the product data is missing."""
    flags = (link.communication, link.read, link.write, link.transmit, link.update)
    if None in flags:
        return None
    return object_direction(ComObjectFlags(*map(bool, flags))).value


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    project = ctx.api.project

    def _element_dict(kind: str, element_id: int) -> dict[str, Any]:
        details = project.element_details(kind, element_id)
        if details is None:
            raise ToolError(f"no {kind} with id {element_id}")
        result: dict[str, Any] = {
            "kind": kind,
            "element_id": element_id,
            "type": details.title_kind,
            "name": details.name,
            "description": details.description,
        }
        if details.has_address:
            result["address"] = f"{details.prefix}{details.address}"
            result["number"] = details.address
            result["number_editable"] = details.editable
        if details.number is not None:
            result["number"] = details.number
        if details.status is not None:
            result["status"] = details.status
        if details.medium is not None:
            result["medium"] = medium_name(details.medium)
        if details.refused_media:
            result["refused_media"] = {
                medium_name(medium): reason
                for medium, reason in details.refused_media.items()
            }
        if details.domain_address:
            result["domain_address"] = details.domain_address
        if details.security is not None:
            result["security"] = details.security
            forced = details.forced_by
            result["security_forced_by"] = (
                None
                if forced is None
                else {
                    "group_range_id": forced.group_range_id,
                    "name": forced.name,
                    "mode": forced.mode,
                }
            )
        if details.central is not None:
            result["central"] = details.central
        if details.datapoint_type is not None:
            result["datapoint_type"] = details.datapoint_type or None
        if kind == "group_address":
            result["functions"] = [
                {
                    "function_id": function.function_id,
                    "name": function.name,
                    "function_type": function.function_type,
                    "role": function.role,
                    "space_id": function.space_id,
                    "places": list(function.places),
                }
                for function in project.functions_of_group_address(element_id)
            ]
        if kind == "function":
            result["group_addresses"] = [
                {
                    "group_address_id": address.group_address_id,
                    "group_address": address.address,
                    "name": address.name,
                    "role": address.role,
                    "objects": [
                        {
                            "node_id": linked.node_id,
                            "individual_address": linked.individual_address or None,
                            "device_name": linked.device_name,
                            "db_id": linked.com_object_id,
                            "number": linked.number,
                            "name": linked.name,
                            "sends": linked.sends,
                            "receives": linked.receives,
                            "is_sending": linked.is_sending,
                        }
                        for linked in address.objects
                    ],
                }
                for address in project.function_group_objects(element_id) or ()
            ]
        if details.written_by_another_program is not None:
            marked = details.written_by_another_program_from
            result["written_by_another_program"] = details.written_by_another_program
            result["written_by_another_program_from"] = (
                None
                if marked is None
                else {"group_range_id": marked.group_range_id, "name": marked.name}
            )
        texts = project.bus_load_texts(kind, element_id)
        load = project.bus_load(kind, element_id)
        if texts is not None and load is not None:
            result["device_count"], result["bus_current"] = texts
            result["bus_currents"] = asdict(load.currents)
        return result

    @tool("read")
    def project_get_comment(
        kind: CommentKind, element_id: int = 0, field: CommentField = "comment"
    ) -> dict[str, Any]:
        """Read the comment of a project element, or a device's installation hints
        (field="installation_hints"). ``kind`` with its id: project (element_id ignored),
        area/line/segment (id from project_topology), device (node_id), space/function (ids from
        project_spaces), trade (id from project_trades), group_range (id from the group range
        tree), group_address (id from
        project_list_group_addresses). Returns {kind, element_id, field, text, paragraphs}: text is
        the plain text (one line per paragraph), paragraphs the runs
        [{text, bold?, italic?, underline?}] of each paragraph."""
        require_project(ctx)

        def _read() -> dict[str, Any]:
            if field == "installation_hints" and kind != "device":
                raise ToolError("only a device has installation hints")
            stored = project.comment(kind, element_id, field)
            if stored is None:
                raise ToolError(f"no {kind} with id {element_id}")
            return comment_dict(kind, element_id, field, stored)

        return ctx.run_locked(_read)

    @tool("write", edits_project=True)
    def project_set_comment(
        kind: CommentKind,
        element_id: int = 0,
        text: str | None = None,
        paragraphs: list[list[dict[str, Any]]] | None = None,
        field: CommentField = "comment",
    ) -> dict[str, Any]:
        """Set the comment of a project element, or a device's installation hints
        (field="installation_hints"); kind and element_id as for project_get_comment. Pass exactly
        one of ``text`` (plain, one paragraph per line; "" clears it) and ``paragraphs`` (a list of
        paragraphs, each a list of runs {text, bold?, italic?, underline?}) for formatted text.
        Undoable with project_undo. Returns what project_get_comment returns."""
        require_project(ctx)
        rich = comment_rich_text(text, paragraphs)

        def _set() -> dict[str, Any]:
            stored = set_comment(project, kind, element_id, field, rich)
            return comment_dict(kind, element_id, field, stored)

        return ctx.run_locked(_set)

    @tool("read")
    def project_get_element(kind: ElementKind, element_id: int) -> dict[str, Any]:
        """Read the details of an area, line, segment (ids from project_topology), group range,
        group address (id from project_list_group_addresses), building function (id from
        project_spaces) or trade (id from project_trades; its number is a free text, set with
        project_set_trade). Returns {kind, element_id, type, name, description, address?, number?,
        number_editable?, status?, medium?, domain_address?}: type is area, line, segment,
        main_group, middle_group, group_range (a group of the Free style), group_address,
        function or trade; address is the full address ("1.2", "1/2", "1/2/3") and number its own part
        ("2"), which project_set_number changes unless number_editable is false (a segment and a
        function have none); status is the "Status" of an area, line, segment or function (see
        project_set_status); medium (TP, PL, RF, IP or IoT) is a line's or a segment's (see
        project_set_medium), refused_media the media it cannot be set to with the reason (a
        segment on a line that is not IP: IoT), domain_address an RF or PL one's. A group
        address and a group have
        security (their own mode: Auto, On or Off) and security_forced_by (the group above that
        overrides it, {group_range_id, name, mode} or null), written_by_another_program (their
        own mark) and written_by_another_program_from (the group above that marks it so,
        {group_range_id, name} or null); a group address also central, functions (the building
        functions it is in, [{function_id, name, function_type, role, space_id, places}], once per
        role: role as in project_add_function_group_address, places the names of the building
        parts from the top) and
        datapoint_type (its "Data Type" as a DPST token, null for none; see
        project_set_group_address_dpt). A function has group_addresses: [{group_address_id,
        group_address, name, role, objects}], once per role, objects being the group objects
        linked with it, [{node_id, individual_address, device_name, db_id, number, name, sends,
        receives, is_sending}] by device and number (number null and name "" when the product
        data of the device is missing). sends and receives follow the object's flags, as in
        project_link_graph; is_sending only tells that this is the object's sending address, which
        an input that never sends has too. An area (its main line), a line and a segment also have
        device_count (a line counts the devices of all its segments) and bus_current (as shown:
        "40 mA", "-" for none; a line's is its main segment's; "(estimated)" follows when a
        device without bus current data added an estimated 10 mA; with a power supply in the
        segment "185 mA of 640 mA") and bus_currents, the same as numbers in mA: {needed_ma,
        known_ma, supplied_ma, power_supplies}: what the devices need, the part of it from product
        data (without the estimates), what the power supplies of the segment give together (null
        without one, or when the data of one has no value or less than 100 mA, which may be its
        own need) and how many there are. A power supply feeds only its own segment."""
        require_project(ctx)
        return ctx.run_locked(lambda: _element_dict(kind, element_id))

    @tool("read")
    def project_get_status(
        kind: StatusKind,
        element_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Read the "Status" (CompletionStatus) of the project (kind project, no id), an area, a
        line or a segment (ids from project_topology), a device (element_id = its node_id, OR device_address,
        an individual address like "1.0.30"), a space or a building function (ids from
        project_spaces), or a trade (id from project_trades). Returns {kind, element_id, status};
        status is one of Undefined (shown as
        "Unknown"), Editing, FinishedDesign, FinishedCommissioning, Tested, Accepted, Locked."""
        require_project(ctx)

        def _read() -> dict[str, Any]:
            target = status_target(project, kind, element_id, device_address)
            return {
                "kind": kind,
                "element_id": target,
                "status": project.completion_status(kind, target),
            }

        return ctx.run_locked(_read)

    @tool("read")
    def coupler_filter_table(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """The group-address filter table of a coupler: the group addresses it routes across
        itself, the same set the editor writes when it programs the coupler. The coupler by its
        node_id (from project_list_devices) OR device_address (an individual address like
        "1.1.0"). A group address crosses a coupler when a device behind it and a device in front
        of it both link the address (devices whose product data is missing count too; an address
        assigned to a tunnel in use counts as linked by its interface, see
        project_get_bus_interfaces), plus any address or group flagged Unfiltered and the
        segment's additional pass-through addresses.
        Returns {device_address, device_name, count, needs_download, entries:[{address, name,
        datapoint_type}]}, entries in address order;
        needs_download is true when the coupler does not hold this table: it was last programmed
        with another one, or its group communication is not loaded. Until it is programmed again it
        may block addresses listed here; a PARTIAL download of the coupler is enough.
        Errors when the device is no coupler (a line/area/backbone coupler x.y.0 or a segment
        coupler)."""
        require_project(ctx)

        def _read() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            table = project.coupler_filter_table(device.node_id)
            if table is None:
                raise ToolError(
                    f"device {device.individual_address} is no coupler "
                    "(no group-address filter table)"
                )
            return {
                "device_address": table.device_address,
                "device_name": table.device_name,
                "count": len(table.entries),
                "needs_download": "group_communication"
                in project.pending_downloads().get(device.node_id, ()),
                "entries": [
                    {
                        "address": entry.address,
                        "name": entry.name,
                        "datapoint_type": entry.datapoint_type,
                    }
                    for entry in table.entries
                ],
            }

        return ctx.run_locked(_read)

    @tool("write", edits_project=True)
    def project_set_status(
        status: Status,
        kind: StatusKind,
        element_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Set the "Status" (CompletionStatus) of the project, an area, a line, a segment, a
        device, a space, a building function or a trade, as its Status drop-down does; the element as for
        project_get_status. It documents how far the element is (planned, commissioned, tested,
        accepted by the customer, locked) and is written to the exported project. Undoable with
        project_undo. Returns {kind, element_id, status}."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            target = status_target(project, kind, element_id, device_address)
            project.set_completion_status(kind, target, status)
            return {
                "kind": kind,
                "element_id": target,
                "status": project.completion_status(kind, target),
            }

        return ctx.run_locked(_set)

    def _interfaces() -> list[dict[str, str]]:
        return [
            {
                "parameter": interface_bus_access(g.name, g.ip_addr, g.port),
                "text": f"{g.name} ({g.ip_addr}:{g.port} Udp - "
                f"{g.individual_address or ''})".replace(" - )", ")"),
            }
            for g in ctx.connection.gateways
            if g.supports_tunnelling
        ]

    def _configured() -> list[dict[str, str]]:
        from xknxeditor.app.plugins.connection.controller import connection_label

        return [
            {"parameter": c.to_parameter(), "text": connection_label(c)}
            for c in ctx.connection.configured_connections
        ]

    def _backbone_dict() -> dict[str, Any]:
        area = next((a for a in project.get_areas() if a.area_number == 0), None)
        details = project.element_details("backbone", area.id) if area else None
        if area is None or details is None:
            raise ToolError("the project has no backbone (area 0)")
        return {
            "area_id": area.id,
            "name": details.name,
            "description": details.description,
            "status": details.status,
            "medium": medium_name(details.medium) if details.medium else None,
            "latency_ms": details.latency,
            "multicast_address": details.multicast_address,
            "security": details.backbone_security,
            "bus_connection": (
                {"parameter": details.bus_access, "text": details.bus_connection}
                if details.bus_access
                else None
            ),
            "configured_connections": _configured(),
            "found_interfaces": _interfaces(),
        }

    @tool("read")
    def project_get_backbone() -> dict[str, Any]:
        """Read the backbone (area 0 with its line 0.0) as its details show it. Returns
        {area_id, name, description, status, medium (IP or TP), latency_ms (the network latency:
        400 LAN, 1000 WLAN, 2000 WAN, 4000 Mobile, 8000 Satellite), multicast_address (of the IP
        routing), security (of the IP routing: Auto, On or Off), bus_connection ({parameter,
        text} of the connection kept with the backbone, null for Automatic),
        configured_connections ([{parameter, text}] of the configured connections, see
        connection_list_configured), found_interfaces ([{parameter, text}] of the KNXnet/IP
        interfaces found on the network)}. Name,
        description and status change with project_rename_area, project_set_description and
        project_set_status (kind area)."""
        require_project(ctx)
        return ctx.run_locked(_backbone_dict)

    @tool("write", edits_project=True)
    def project_set_backbone(
        medium: BackboneMedium | None = None,
        latency_ms: Latency | None = None,
        multicast_address: str | None = None,
        security: Literal["Auto", "On", "Off"] | None = None,
        bus_connection: str | None = None,
    ) -> dict[str, Any]:
        """Change the backbone as its details do; pass only what changes. ``medium`` IP or TP
        (the rules of project_set_medium apply); ``latency_ms`` the network latency (400 LAN,
        1000 WLAN, 2000 WAN, 4000 Mobile, 8000 Satellite); ``multicast_address`` of the IP
        routing (224.0.0.0 to 239.255.255.255); ``security`` of the IP routing (On needs a
        project password: it creates the backbone key, as Auto does for a router commissioned
        securely); ``bus_connection`` "" for Automatic, or
        the parameter of one of project_get_backbone's configured_connections or
        found_interfaces or of its current bus_connection: an online operation (programming, a device test, a group value read or
        write …) that finds no open connection connects through it and closes it afterwards.
        All changes are one undo step (project_undo), except the security, which is not undone;
        when one is refused, none is made. The devices whose download writes the new latency,
        multicast address, backbone key or that the routing is not secured any more get
        medium_config among their pending_download_parts (project_list_devices). Returns what
        project_get_backbone returns."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            backbone = _backbone_dict()
            if bus_connection:
                known = {
                    i["parameter"]
                    for i in [
                        *backbone["configured_connections"],
                        *backbone["found_interfaces"],
                    ]
                }
                current = backbone["bus_connection"]
                if current is not None:
                    known.add(current["parameter"])
                if bus_connection not in known:
                    raise ToolError(
                        'bus_connection must be "" (Automatic) or a parameter from '
                        "project_get_backbone"
                    )

            def check(error: str | None) -> None:
                if error:
                    raise ToolError(error)

            with project.one_undo_step(atomic=True, structural=False):
                if medium is not None:
                    check(
                        project.set_element_medium(
                            "backbone", backbone["area_id"], _MEDIA[medium]
                        )
                    )
                if multicast_address is not None:
                    check(project.set_ip_routing(multicast_address=multicast_address))
                if latency_ms is not None:
                    check(project.set_ip_routing(latency=latency_ms))
                if bus_connection is not None:
                    project.set_backbone_bus_connection(bus_connection)
                # Last, as undoing the others does not take it back.
                if security is not None:
                    check(project.set_element_backbone_security(security))
            return _backbone_dict()

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_set_description(
        kind: DescriptionKind, element_id: int, description: str
    ) -> dict[str, Any]:
        """Set the description of an area, line, segment (ids from project_topology), group
        range, group address (id from project_list_group_addresses), space or building function
        (ids from project_spaces) or trade (id from project_trades). Undoable with project_undo. Returns {kind, element_id,
        description}."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            set_description(project, kind, element_id, description)
            return {"kind": kind, "element_id": element_id, "description": description}

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_set_number(
        kind: NumberKind, element_id: int, number: Name
    ) -> dict[str, Any]:
        """Give an element another number. area: its area number (0-15, its lines and devices
        move with it); line: its line number in the area (0-15), both refused when a KNX Secure
        table of a device would outgrow what its application allows (the error names the
        device); group_range: the number of a main
        (0-31) or middle group (0-7); group_address: the whole address in the project's style
        ("1/2/3"), its links move with it (refused when another one has it, which the error
        names, or when the Security forced on its new group does not allow them); space: the
        space's number, a free text. Undoable with project_undo. Returns project_get_element's fields, or {kind, element_id, number} for a
        space."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            if kind == "space":
                space = project.find_space(element_id)
                if space is None:
                    raise ToolError(f"no space with id {element_id}")
                if space.number != number:
                    project.set_space_number(element_id, number)
                return {"kind": kind, "element_id": element_id, "number": number}
            details = project.element_details(kind, element_id)
            if details is None:
                raise ToolError(f"no {kind} with id {element_id}")
            if not details.editable:
                raise ToolError(f"the number of this {kind} cannot be changed")
            error = project.set_element_address(kind, element_id, number)
            if error is not None:
                raise ToolError(error)
            return _element_dict(kind, element_id)

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_set_com_object_acknowledgement(
        com_object_ref_id: str,
        enabled: bool,
        node_id: int | None = None,
        device_address: str | None = None,
        group_address_id: int | None = None,
        group_address: str | None = None,
    ) -> dict[str, Any]:
        """Set a linked Powerline group's acknowledging object. Identify device and
        group by id or address. Selecting it clears another acknowledging object for
        this group on the same device. Central groups cannot acknowledge. Changes
        are one undo step, including the pending download status. Returns
        {node_id, group_address_id, acknowledges}; never accesses the bus."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            ga_id = require_group_address_id(project, group_address_id, group_address)
            co = device.find_com_object(com_object_ref_id)
            if co is None or co.db_id is None:
                raise ToolError("Group object is not instantiated")
            project.set_com_object_acknowledgement(co.db_id, ga_id, enabled)
            return {
                "node_id": device.node_id,
                "group_address_id": ga_id,
                "acknowledges": enabled,
            }

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_set_com_object_properties(
        com_object_ref_id: str,
        node_id: int | None = None,
        device_address: str | None = None,
        description: str | None = None,
        priority: Priority | Literal[""] | None = None,
        datapoint_type: str | None = None,
    ) -> dict[str, Any]:
        """Set the description, priority and/or datapoint type of a project group object. Identify
        the device by ``node_id`` OR ``device_address``; pass ref_id from project_list_com_objects
        as com_object_ref_id (it must be linkable). An omitted field stays as it is; "" clears it
        (priority and datapoint type then follow the application again). A device whose plug-in
        has no priorities (Gira SmartSensor) refuses any but "Low". datapoint_type is a dotted
        code ("5.001") or a DPST token ("DPST-5-1") of the KNX master data. All changes are one
        undo step (project_undo); when one is refused, none is made.
        Returns {ref_id, db_id, linkable, name, number, dpt, dpt_name, object_size, flags,
        locked_flags (the flags the product locks, whose change is refused), direction ("input", "output",
        "input_output" or "none", by the flags), description, priority}."""
        require_project(ctx)
        if description is None and priority is None and datapoint_type is None:
            raise ToolError("pass description, priority, datapoint_type or several")

        def _set() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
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
            check_datapoint_type(
                ctx,
                datapoint_type,
                [supported.token for supported in co.supported_dpts],
            )
            # Each edit tells the views itself whether the device's structure changed.
            with project.one_undo_step(atomic=True, structural=False):
                if priority is not None:
                    project.set_com_object_priority(
                        device, com_object_ref_id, priority or None
                    )
                if description is not None:
                    project.set_com_object_description(
                        device, com_object_ref_id, description or None
                    )
                if datapoint_type is not None:
                    project.set_com_object_datapoint_type(
                        device, com_object_ref_id, datapoint_type or None
                    )
            updated = require_device(project, device.node_id).find_com_object(
                com_object_ref_id
            )
            return com_object_dict(updated if updated is not None else co)

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_set_com_objects_priority(
        com_object_ref_ids: list[str],
        priority: Priority | Literal[""],
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, int]:
        """Set the priority of several group objects of a device in one undo step, as choosing it
        in one of the checked rows of the Group Objects tab does. Identify the device by
        ``node_id`` OR ``device_address``; pass ref_ids from project_list_com_objects (each must be
        linkable). "" clears it (it then follows the application again). Objects that have it
        already are left out. Either all others are changed or none: when one is refused (the
        device is being programmed, or its plug-in decides on the priority), the error tells why.
        Undoable with project_undo. Returns {node_id, changed}: how many were changed."""
        require_project(ctx)

        def _set() -> dict[str, int]:
            device = require_device(project, node_id, device_address)
            check_com_objects(device, com_object_ref_ids)
            result = project.set_com_object_priorities(
                device, com_object_ref_ids, priority or None
            )
            if result.refused:
                raise ToolError(result.refused)
            return {"node_id": device.node_id, "changed": result.changed}

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_set_name(name: ProjectName) -> dict[str, Any]:
        """Rename the open project (an empty name keeps the current one). Undoable with
        project_undo. Returns {name}."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            project.set_project_name(name)
            info = project.get_project_metadata()
            return {"name": info.name if info is not None else name.strip()}

        return ctx.run_locked(_set)

    @tool("write", edits_project=True)
    def project_set_code_page(code_page: str | None = None) -> dict[str, Any]:
        """Set the open project's codepage: the language its texts are entered in. Applications
        that ask for it encode their text parameters with it. ``code_page`` is one of
        iso-8859-1, -2, -3, -4, -5, -6, -7, -8, -9, -10, -13, -15 (the ones offered in the
        Project Info panel), us-ascii or utf-8; null (the default) is the system language.
        Undoable with project_undo. Returns {code_page, name}."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            try:
                project.set_project_code_page(code_page or None)
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            current = project.project_code_page()
            return {"code_page": current, "name": code_page_text(current)}

        return ctx.run_locked(_set)

    @tool("read")
    def project_list_links(
        node_id: int | None = None,
        device_address: str | None = None,
        group_address_id: int | None = None,
        group_address: str | None = None,
        offset: int = 0,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """List the group-address links of the whole project in one call, optionally only those of
        one device (node_id, or device_address: an individual address like "1.0.30") and/or one
        group address (group_address_id, or group_address: a printed address like "10/1/2" in the
        project's style). Read a long list in parts with offset and limit: total counts all links
        that match, count those returned. An edit between two parts can move entries.
        Returns {items, count, total}; each item has {node_id, com_object_ref_id,
        com_object_number, group_address_id, is_sending, flags, locked_flags, direction}, flags being the group object's effective communication, read, write,
        transmit and update flags, locked_flags the names of the flags the product locks, whose
        change is refused (also read_on_init), direction "input" (receives), "output" (sends),
        "input_output" or "none" by these flags alone (null when a flag is not known). com_object_ref_id, com_object_number and
        locked_flags are null for an object the device's parameters hide."""
        require_project(ctx)
        check_part(offset, limit)

        def _read() -> dict[str, Any]:
            ga_id = (
                None
                if group_address_id is None and group_address is None
                else require_group_address_id(project, group_address_id, group_address)
            )
            device_id = (
                None
                if node_id is None and device_address is None
                else require_device(project, node_id, device_address).node_id
            )
            objects = {
                co.db_id: co
                for device in project.devices
                if device_id is None or device.node_id == device_id
                for co in device.get_visible_com_objects()
                if co.db_id is not None
            }
            # After the objects of every device: finding them can change the flags of the links,
            # which would differ from one part to the next.
            links = [
                link
                for link in project.device_links()
                if (device_id is None or link.device_id == device_id)
                and (ga_id is None or link.group_address_id == ga_id)
            ]

            def _entry(link: DeviceLinkInfo) -> dict[str, Any]:
                co = objects.get(link.com_object_id)
                return {
                    "node_id": link.device_id,
                    "com_object_ref_id": co.id if co else None,
                    "com_object_number": co.number if co else None,
                    "group_address_id": link.group_address_id,
                    "is_sending": link.is_sending,
                    "flags": {
                        "communication": link.communication,
                        "read": link.read,
                        "write": link.write,
                        "transmit": link.transmit,
                        "update": link.update,
                    },
                    "locked_flags": locked_flags(co) if co else None,
                    "direction": _link_object_direction(link),
                }

            return list_part(links, offset, limit, _entry)

        return ctx.run_locked(_read)

    @tool("read")
    def project_link_graph(
        node_id: int | None = None,
        device_address: str | None = None,
        group_address_id: int | None = None,
        group_address: str | None = None,
        main_group: int | None = None,
        space_id: int | None = None,
        channel: str | None = None,
        with_group_objects: bool = False,
        offset: int = 0,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Which devices talk to which over their group addresses, as the Bus Diagram's Links
        view shows it: per group address the devices that send on it and those that receive it,
        and through which of their group objects (in which channel).

        A device SENDS on a group address when its group object has Transmit and the link is its
        sending one; it RECEIVES when the object has Write or Update. Only objects with
        Communication count, and answering read requests is not sending.

        Without a scope the whole project is listed; pass at most one scope:
        - a device (node_id, or device_address: an individual address like "1.0.30"): the group
          addresses it sends or receives on;
        - a channel of a device: the device as above plus channel (the channel's id or its name,
          as the group_objects of the device list them): the group addresses the channel's
          group objects send or receive on;
        - a group address (group_address_id, or group_address: a printed address like "10/1/2"):
          that one, also with a single device;
        - main_group (e.g. 1): the group addresses of that main group (refused in a project with
          free group addresses, which has no main groups);
        - space_id (from project_spaces): the group addresses of the devices placed directly in
          that space.
        Except for a single group address, group addresses with only one device are left out
        (they link nothing).

        Read a long list in parts with offset and limit: total counts all group addresses of the
        scope, count those returned. An edit between two parts can move entries.

        Returns {items, count, total} in address order; each item has {group_address_id, group_address,
        name, senders, receivers}, senders and receivers being lists of {node_id,
        individual_address, name}. A device that sends and receives is in both. The device of a
        device or channel scope, and every device with with_group_objects=true, also has
        group_objects: the group objects it sends or receives with there, each {db_id, number,
        name, channel} with channel {id, name} or null (the channels come from the device's
        parameters, so with_group_objects is slower on a whole project). Use project_list_links
        for the raw links and their flags."""
        require_project(ctx)
        check_part(offset, limit)

        def _read() -> dict[str, Any]:
            device = node_id is not None or device_address is not None
            ga = group_address_id is not None or group_address is not None
            if sum((device, ga, main_group is not None, space_id is not None)) > 1:
                raise ToolError(
                    "pass at most one scope: a device, a group address, main_group or "
                    "space_id"
                )
            if channel is not None and not device:
                raise ToolError(
                    "channel needs its device: pass node_id or device_address as well"
                )
            rooms: dict[str, set[int]] = {}
            objects: dict[int, dict[int, GroupObject]] = {}

            def group_objects(nid: int) -> dict[int, GroupObject]:
                if nid not in objects:
                    found = project.find_device_by_node_id(nid)
                    objects[nid] = (
                        device_group_objects(found) if found is not None else {}
                    )
                return objects[nid]

            chosen: int | None = None
            if device:
                chosen = require_device(project, node_id, device_address).node_id
                scope = Scope("device", chosen)
                if channel is not None:
                    known = {
                        (o.channel, o.channel_label)
                        for o in group_objects(chosen).values()
                        if o.channel
                    }
                    match = next(
                        (c for c, label in sorted(known) if channel in (c, label)), None
                    )
                    if match is None:
                        names = ", ".join(sorted({label for _c, label in known}))
                        raise ToolError(
                            f"the device has no channel {channel!r}; its channels: "
                            f"{names or 'none'}"
                        )
                    scope = Scope("channel", chosen, match)
            elif ga:
                scope = Scope(
                    "ga",
                    require_group_address_id(project, group_address_id, group_address),
                )
            elif main_group is not None:
                from xknxeditor.proj.core.addressing import GroupAddressStyle

                if project.group_address_style is GroupAddressStyle.FREE:
                    raise ToolError(
                        "the project has free group addresses, which are in no main group; "
                        "leave main_group out"
                    )
                scope = Scope("main", main_group)
            elif space_id is not None:
                placed = _space_devices(project.get_space_tree(), space_id)
                if placed is None:
                    raise ToolError(
                        f"no space with id {space_id}; call project_spaces for valid ids"
                    )
                scope = Scope("room", str(space_id))
                rooms[str(space_id)] = placed
            else:
                scope = Scope("all")
            hubs, _inside = in_scope(project_hubs(project), scope, rooms, objects)
            devices = {d.node_id: d for d in project.devices}

            def entry(member: Member, index: int) -> dict[str, Any]:
                d = devices.get(member.node_id)
                out: dict[str, Any] = {
                    "node_id": member.node_id,
                    "individual_address": (d.individual_address or None) if d else None,
                    "name": d.name if d else "",
                }
                if with_group_objects or member.node_id == chosen:
                    own = group_objects(member.node_id)
                    listed: list[dict[str, Any]] = []
                    for link in member.objects:
                        if not link[index]:
                            continue
                        o = own.get(link[0])
                        listed.append(
                            {
                                "db_id": link[0],
                                "number": o.number if o else None,
                                "name": o.name if o else "",
                                "channel": {"id": o.channel, "name": o.channel_label}
                                if o and o.channel
                                else None,
                            }
                        )
                    out["group_objects"] = sorted(
                        listed, key=lambda g: (g["number"] is None, g["number"] or 0)
                    )
                return out

            return list_part(
                sorted(hubs, key=lambda hub: address_key(hub.address)),
                offset,
                limit,
                lambda hub: {
                    "group_address_id": hub.ga_id,
                    "group_address": hub.address,
                    "name": hub.name,
                    "senders": [entry(m, 1) for m in hub.members if m.sends],
                    "receivers": [entry(m, 2) for m in hub.members if m.receives],
                },
            )

        return ctx.run_locked(_read)


def _space_devices(spaces: list[Any], space_id: int) -> set[int] | None:
    """The devices placed directly in the space ``space_id``; None when there is no such space."""
    for space in spaces:
        if space.id == space_id:
            return {device.id for device in space.devices}
        found = _space_devices(space.children, space_id)
        if found is not None:
            return found
    return None
