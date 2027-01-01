# The @tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""Gira X1 tools: the logic of a Gira X1 (a .gpa project of the Gira Project Assistant or an
export of the X1) beside the open KNX project.

Each tool runs the tool of the same name of gira-gpa-mcp (``gira_logic.server``) with the prefix
``gira_`` and its description; writing to the X1 is left out.
"""

from __future__ import annotations

import inspect
import re
from collections import Counter
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal

from editor_mcp.context import HostPath, McpContext, make_tool, require_project
from fastmcp.exceptions import ToolError

from xknxeditor.app.integrations import find_integration
from xknxeditor.gira_x1 import mcp_content
from xknxeditor.gira_x1.mcp_content import group_address_raw
from xknxeditor.gira_x1.service import (
    GiraLogicError,
    GiraX1Service,
    LogicAddress,
    schemas,
)

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.project.service import GroupAddressInfo

PREFIX = "gira_"
# A tool's name as a word of its own, not part of a path, a file name or an identifier.
_NAMES = re.compile(
    r"(?<![\w./\\-])(" + "|".join(map(re.escape, schemas())) + r")(?![\w/\\-]|\.\w)"
)


def ours(text: str) -> str:
    """``text`` with the names of the tools as clients see them here."""
    return _NAMES.sub(lambda match: PREFIX + match.group(1), text)


def _described[F: Callable[..., Any]](fn: F) -> F:
    """Put the description of the tool in front of what the docstring says of its arguments."""
    name = fn.__name__.removeprefix(PREFIX)
    description = str(schemas()[name]["description"])
    fn.__doc__ = ours(description) + "\n\n" + inspect.cleandoc(fn.__doc__ or "")
    return fn


def three_level(raw: int) -> str:
    """A group address as the Gira tools print it."""
    return f"{raw >> 11}/{(raw >> 8) & 0x7}/{raw & 0xFF}"


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)

    def service() -> GiraX1Service:
        found = find_integration(ctx.integrations, GiraX1Service)
        if found is None:
            raise ToolError("the Gira X1 integration is not enabled")
        return found

    def run(name: str, **arguments: Any) -> str:
        given = {key: value for key, value in arguments.items() if value is not None}
        try:
            return ours(service().call(name, given))
        except GiraLogicError as exc:
            raise ToolError(ours(str(exc))) from exc

    def project_addresses() -> dict[int, list[GroupAddressInfo]]:
        """The open project's group addresses by raw address (a project can have one twice)."""

        def read() -> dict[int, list[GroupAddressInfo]]:
            require_project(ctx)
            found: dict[int, list[GroupAddressInfo]] = {}
            for ga in ctx.api.project.group_addresses:
                found.setdefault(ga.raw, []).append(ga)
            return found

        return ctx.run_locked(read)

    def gira_address(text: str | None, ga_id: int | None) -> str:
        """The group address a tool names, three levels as the Gira tools take it."""
        if (text is None) == (ga_id is None):
            raise ToolError("give group_address or group_address_id")
        return three_level(group_address_raw(ctx, text, ga_id))

    mcp_content.register(mcp, ctx, service)

    @tool("read")
    def gira_status() -> dict[str, Any]:
        """What Gira logic is loaded (the Gira X1 tab of the device editor shows the same).

        Returns ``{"loaded": false}`` before gira_load_project, else ``source`` (the file or the
        X1 it came from), ``project_id``, ``project_name``, the numbers of ``pages``, ``nodes``,
        ``connections`` and node ``libraries``, ``findings`` (number per severity of
        gira_validate_logic over all pages), ``unsaved_edits`` (edits not yet written by
        gira_save_project), ``password_protected`` (the file was opened with its password; it is
        saved without one) and the numbers of KNX ``datapoints``, ``tiles``, ``places`` and
        ``timers`` beside the logic.
        """
        project = service().project
        if project is None:
            return {"loaded": False}
        severities = Counter(f.severity for f in project.findings)
        return {
            "loaded": True,
            "source": project.source,
            "project_id": project.project_id,
            "project_name": project.project_name,
            "pages": len(project.pages),
            "nodes": sum(p.nodes for p in project.pages),
            "connections": sum(p.connections for p in project.pages),
            "libraries": project.libraries,
            "findings": {s: severities[s] for s in ("error", "warning", "info")},
            "unsaved_edits": project.unsaved_edits,
            "password_protected": project.protected,
            "datapoints": len(project.content.datapoints),
            "tiles": len(project.content.tiles),
            "places": len(project.content.places),
            "timers": len(project.content.timers),
        }

    @tool("read")
    def gira_project_group_addresses() -> dict[str, Any]:
        """The group addresses the running Gira logic pages use, with the group address of the open
        KNX project for each (the Group Addresses tab in the Gira X1 tab of the device editor).

        Needs gira_load_project and an open project. Returns ``items`` in address order, each with
        ``group_address`` (three levels, as the Gira tools print it), ``in_project``, and
        ``project``: the project's group addresses with that address (``group_address_id``,
        ``group_address`` in the project's style, ``name``; more than one when the project has it
        twice); also ``datapoints``, ``datapoint_types`` and the pages and nodes that
        send on it (``sends``) or are triggered by it (``triggers``). ``count`` is the number of
        items, ``missing`` the number of those not in the project.
        """
        project = service().project
        if project is None:
            raise ToolError("no Gira logic is loaded; call gira_load_project first")
        known = project_addresses()

        def row(address: LogicAddress) -> dict[str, Any]:
            matches = known.get(address.raw, [])
            item: dict[str, Any] = {
                "group_address": three_level(address.raw),
                "in_project": bool(matches),
                "project": [
                    {
                        "group_address_id": ga.id,
                        "group_address": ga.address,
                        "name": ga.name,
                    }
                    for ga in matches
                ],
            }
            item["datapoints"] = list(address.datapoints)
            item["datapoint_types"] = list(address.datapoint_types)
            item["sends"] = [{"page": u.page, "node": u.node} for u in address.sends]
            item["triggers"] = [
                {"page": u.page, "node": u.node} for u in address.triggers
            ]
            return item

        items = [row(address) for address in project.addresses.values()]
        missing = sum(not item["in_project"] for item in items)
        return {"items": items, "count": len(items), "missing": missing}

    @tool("destructive", open_world=True)
    @_described
    def gira_load_project(source: str, discard_changes: bool = False) -> str:
        """Returns the project id and the numbers of pages, nodes, connections and libraries.

        Args:
            source: ``x1``, or the path of a .gpa file or an X1 export ZIP on the editor's
                computer.
            discard_changes: load even though edits are not saved; they are lost.

        A file protected by a password is refused: the user opens it in the Gira X1 tab of the
        device editor, which asks for the password.
        """
        try:
            return ours(service().load(source, discard_changes=discard_changes))
        except GiraLogicError as exc:
            raise ToolError(ours(str(exc))) from exc

    @tool("read")
    @_described
    def gira_list_logic_pages(filter: str | None = None) -> str:
        """Returns one line per page: name, state (active, INACTIVE, UNASSIGNED), numbers of
        nodes and connections, id.

        Args:
            filter: only pages whose name contains this text.
        """
        return run("list_logic_pages", filter=filter)

    @tool("read")
    @_described
    def gira_describe_logic_page(page: str) -> str:
        """Returns the page as text.

        Args:
            page: name (or part of it) or id of the page.
        """
        return run("describe_logic_page", page=page)

    @tool("read")
    @_described
    def gira_validate_logic(
        page: str | None = None,
        min_severity: Literal["info", "warning", "error"] = "warning",
        codes: list[str] | None = None,
    ) -> str:
        """Returns a JSON line with the numbers per severity and code, then one line per finding.

        Args:
            page: name or id of one page; without it all pages.
            min_severity: leave out findings below it.
            codes: only these codes (e.g. ["E001", "W013"]).
        """
        return run("validate_logic", page=page, min_severity=min_severity, codes=codes)

    @tool("read")
    @_described
    def gira_find_datapoints(query: str, limit: int = 30) -> str:
        """Returns one line per data point.

        Args:
            query: part of the name.
            limit: at most this many.
        """
        return run("find_datapoints", query=query, limit=limit)

    @tool("read")
    @_described
    def gira_datapoint_usage(query: str) -> str:
        """Returns per data point the pages and nodes that read or write it.

        Args:
            query: part of the data point's name.
        """
        return run("datapoint_usage", query=query)

    @tool("read")
    @_described
    def gira_list_node_types() -> str:
        """Returns one line per node type."""
        return run("list_node_types")

    @tool("read")
    @_described
    def gira_node_docs(
        type: str | None = None,
        language: str | None = None,
        third_party_only: bool = False,
    ) -> str:
        """Returns the list, or the help of the block.

        Args:
            type: the building block; without it the list of all.
            language: language of the texts; ``de`` without it.
            third_party_only: in the list, only blocks not by Gira.
        """
        return run(
            "node_docs", type=type, language=language, third_party_only=third_party_only
        )

    @tool("read")
    @_described
    def gira_dpt_info(dpt: str | None = None, search: str | None = None) -> str:
        """Returns the type, or a list of types.

        Args:
            dpt: a type such as ``5.010``.
            search: text in the name or description of the types.
        """
        return run("dpt_info", dpt=dpt, search=search)

    @tool("read")
    @_described
    def gira_list_group_addresses(
        prefix: str | None = None, format: Literal["text", "json"] = "text"
    ) -> str:
        """Returns one line per group address; gira_project_group_addresses tells which of them
        the open KNX project has.

        Args:
            prefix: only group addresses below this main or middle group, e.g. ``8/4``.
            format: ``json`` for a list of objects with ``ga``, ``datapoints``, ``dpt``,
                ``logic_sends_here`` and ``logic_triggered_by_here``.
        """
        return run("list_group_addresses", prefix=prefix, format=format)

    @tool("read")
    @_described
    def gira_trace_group_address(
        group_address: str | None = None,
        group_address_id: int | None = None,
        direction: Literal["from", "to"] = "from",
        depth: int = 2,
        include_inactive: bool = False,
    ) -> str:
        """Returns the chains as text.

        Args:
            group_address: as the open project prints it, or three levels as the Gira tools do
                (``1/2/3``).
            group_address_id: or the id of a group address of the open project.
            direction: ``from`` or ``to``.
            depth: hops through data points written and read again.
            include_inactive: also follow pages that do not run.
        """
        return run(
            "trace_group_address",
            ga=gira_address(group_address, group_address_id),
            direction=direction,
            depth=depth,
            include_inactive=include_inactive,
        )

    @tool("read")
    @_described
    def gira_list_node_libraries() -> str:
        """Returns one line per library: file, version, number of nodes."""
        return run("list_node_libraries")

    @tool("read")
    @_described
    def gira_page_graph_mermaid(page: str) -> str:
        """Returns the Mermaid source.

        Args:
            page: name (or part of it) or id of the page.
        """
        return run("page_graph_mermaid", page=page)

    @tool("read", open_world=True)
    @_described
    def gira_x1_logic_status(
        page: str | None = None,
        node: str | None = None,
        since: str | None = None,
        format: Literal["text", "json"] = "text",
    ) -> str:
        """Returns the status as text, or as JSON.

        Args:
            page: name or unique part of the name of a page.
            node: name or part of it; ``name #2`` for the second of the same name.
            since: ISO time.
            format: ``json`` for structured data.
        """
        return run("x1_logic_status", page=page, node=node, since=since, format=format)

    @tool("read", open_world=True)
    @_described
    def gira_x1_logic_verify(page: str | None = None) -> str:
        """Returns the differences as text.

        Args:
            page: only this page.
        """
        return run("x1_logic_verify", page=page)

    @tool("read", open_world=True)
    @_described
    def gira_x1_logic_page(raw: bool = False, page: str | None = None) -> str:
        """Returns the page as text, or as JSON.

        Args:
            raw: the JSON content tree instead of text.
            page: only this page.
        """
        return run("x1_logic_page", raw=raw, page=page)

    @tool("read", open_world=True)
    @_described
    def gira_x1_logic_watch(
        seconds: float = 30,
        interval: float = 5,
        page: str | None = None,
        node: str | None = None,
    ) -> str:
        """Returns the changes seen, as text.

        Args:
            seconds: total watch time, at most 300.
            interval: seconds between two polls, at least 5.
            page: only this page.
            node: only this node.
        """
        return run(
            "x1_logic_watch", seconds=seconds, interval=interval, page=page, node=node
        )

    @tool("read", open_world=True)
    @_described
    def gira_x1_read(command: str, data: dict[str, Any] | None = None) -> str:
        """Returns the answer as JSON, keys and tokens masked.

        Args:
            command: one of the commands named above.
            data: its parameters.
        """
        return run("x1_read", command=command, data=data)

    @tool("destructive")
    @_described
    def gira_edit_logic(operations: list[dict[str, Any]]) -> str:
        """Returns one line per operation, then each changed page with its checks.

        Args:
            operations: the operations, each an object with ``op`` and the fields named above.
        """
        return run("edit_logic", operations=operations)

    @tool("destructive")
    @_described
    def gira_save_project(path: HostPath) -> str:
        """Returns the file written.

        Args:
            path: the new file on the editor's computer, ending in .gpa or .zip.
        """
        return run("save_project", path=path)
