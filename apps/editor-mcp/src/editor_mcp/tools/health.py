# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""Health tools: the findings of the Health panel, its hidden checks and export, and the mark
"Written by Another Program" of group addresses and main or middle groups."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from editor_mcp.context import McpContext, make_tool, require_project
from editor_mcp.parts import check_part, list_part
from editor_mcp.tools.project import (
    _ga_dict,  # pyright: ignore[reportPrivateUsage]
    _written_from_dict,  # pyright: ignore[reportPrivateUsage]
    require_group_address_id,
)
from xknxeditor.app.plugins.health.service import (
    CHECKS,
    ExportLabels,
    Finding,
    HealthService,
    HealthSnapshot,
    Severity,
    check_description,
    check_names,
    group_findings,
)
from xknxeditor.app.runtime.wiring import use_health_senders

if TYPE_CHECKING:
    from fastmcp import FastMCP


def _check_args(severities: list[str] | None, checks: list[str] | None) -> None:
    kinds = {s.value for s in Severity}
    if severities is not None and not set(severities) <= kinds:
        raise ToolError(f"unknown severity in {severities}; use any of {sorted(kinds)}")
    if checks is not None and not set(checks) <= set(CHECKS):
        raise ToolError(f"unknown check in {checks}; use any of {list(CHECKS)}")


def _finding_dict(finding: Finding) -> dict[str, Any]:
    return {**asdict(finding), "severity": finding.severity.value}


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    project = ctx.api.project

    def _health() -> HealthService:
        """The checks as Health computes them: with the integrations' senders and what the
        Group Monitor saw."""
        health = HealthService(project)
        use_health_senders(health, ctx.monitor, ctx.integrations)
        return health

    def _selected(
        findings: list[Finding],
        hidden: frozenset[str],
        category: str | None,
        severities: list[str] | None,
        checks: list[str] | None,
        include_hidden: bool,
    ) -> list[Finding]:
        return [
            f
            for f in findings
            if (category is None or f.category == category)
            and (severities is None or f.severity.value in severities)
            and (checks is None or f.check in checks)
            and (include_hidden or f.check not in hidden)
        ]

    @tool("read")
    def project_health(
        category: str | None = None,
        severities: list[str] | None = None,
        checks: list[str] | None = None,
        include_hidden: bool = True,
        offset: int = 0,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Project health findings as shown in Health and the device overview's issues column.
        Read a long list in parts with ``offset`` and ``limit``: ``total`` and ``groups`` count all
        findings that match the filters, ``count`` those returned. An edit between two parts can
        move entries.
        Returns {items, count, total, groups, hidden_checks}; each item has {severity, category,
        message, device_node_id, ga_id, check, line_id, segment_id,
        bus_currents}. ``check`` names the check that found it, one of
        duplicate_address, invalid_address (individual addresses), coupler_without_filter_table,
        duplicate_group_address, invalid_group_address, incomplete_ip_settings,
        duplicate_ip_address, invalid_ip_address,
        invalid_subnet_mask, gateway_outside_network, router_without_secured_routing,
        secure_tables_too_small, group_tables_too_small, size_mismatch,
        bus_current_too_low, no_address,
        missing_application, download_pending, unlinked_objects, no_datapoint_type,
        no_value_source, several_senders; Health groups its list by it. A duplicate has a finding
        for each device or group address that shares it. duplicate_address counts the additional
        individual addresses (of tunnels) too: its message names every device that uses the
        address and, for an additional one, its index (additional_addresses in
        project_get_device); two of one device give one finding. no_address leaves out a product
        without an application program (a power supply), which is never downloaded. coupler_without_filter_table is a line
        or area coupler that is not at x.y.0 or x.0.0 (its message names the address it needs):
        its full download stops. The message says so when the device can also be a
        line repeater, which keeps its address. The IP checks are on the devices a
        download gives a static IP address (project_get_ip_settings: tool_managed, assign
        "Fixed"): one without an IP address or subnet mask, an address no device can have
        (multicast, loopback, 0.x.x.x, the network or broadcast address of its subnet), and, as
        a warning, a default gateway its subnet does not contain. router_without_secured_routing (a warning)
        is on each IP router at x.y.0 that is cut off because a download secures the routing on
        the IP backbone for another device but not for it; its message says what can be done.
        secure_tables_too_small (an error) is on each device commissioned securely that needs more
        places in its KNX Secure tables than its application allows, so that its next download is
        refused: one finding for the group keys (its secured group addresses) and one for the
        senders (the devices and tunnels that send on them), each naming the places the table has
        and how many are needed. Fewer secured group addresses on the device, or fewer senders on
        them, solve it.
        group_tables_too_small (an error) is on each device with more group addresses or links than
        its application allows, so that its next download is refused: one finding for the group
        addresses (each counts once) and one for the links (each group address of each group
        object), each naming the places there are and how many are needed. Only active group
        objects count. Where the limit is not known, there is no finding.
        size_mismatch is an active
        group object linked to a group address whose datapoint type has another size (4 Bit to
        1.001), with both device_node_id and ga_id; a group address without a datapoint type has
        none. missing_application is on each device whose product data is missing or damaged
        (product_data_missing in project_list_devices).
        bus_current_too_low (a warning) is on each line or segment whose devices need more bus
        current by their product data than the power supplies in the same segment give. Only this
        check sets line_id, segment_id (ids from project_topology; the line's main_segment_id
        when it is about the line itself, which project_get_element reads as the line) and bus_currents ({needed_ma, known_ma, supplied_ma, power_supplies} as in
        project_get_element; known_ma is compared), null for the others. There is none without a
        power supply in the segment, or when what one gives is unknown.
        ``groups`` are those groups as Health shows them, by name:
        {check, name, description, severity, count, hidden}; ``severity`` is the most severe of
        its findings, ``description`` what the check counts where its name does not tell it all
        (the tooltip of its group; empty for the others). ``hidden_checks`` are the checks hidden
        for this project (project_health_set_checks_hidden).
        Optional filters, combined: ``category`` (address, ip-settings, security, catalog,
        com-object, bus-current, group-address or download-pending), ``severities`` (any of error, warning and info —
        Health's "Hints"), ``checks`` (any of the checks above); ``include_hidden`` false
        leaves out the findings of hidden checks, as Health's list does. Download findings have one
        entry per device, naming its missing parts;
        project_list_devices(download_pending_only=true) lists their machine-readable
        pending_download_parts. Group-address checks count active objects
        with communication and transmit enabled on their sending link; write/update flags do
        not exclude them. Multiple transmitters are a hint (severity info), not proof of a
        conflict. Read responders also provide values, and unresolved objects suppress
        missing-source findings. A group address has a value source too when an integration
        sends to it, when it is marked as written by another program
        (project_set_group_address_written_by_another_program, also on a main or middle group
        above it), or when the Group Monitor's current recording has a write or response to it
        from an individual address that is no device of the project. This reads the project
        and the Group Monitor's recording, not the bus."""
        _check_args(severities, checks)
        check_part(offset, limit)

        def _read() -> tuple[
            HealthSnapshot, frozenset[str], Mapping[str, str], Mapping[str, str]
        ]:
            health = _health()
            return (
                health.snapshot(),
                health.hidden_checks(),
                check_names(),
                MappingProxyType({check: check_description(check) for check in CHECKS}),
            )

        snapshot, hidden, names, descriptions = ctx.run_locked(_read)
        found = _selected(
            snapshot.findings(), hidden, category, severities, checks, include_hidden
        )
        return {
            **list_part(found, offset, limit, _finding_dict),
            "groups": [
                {
                    "check": g.check,
                    "name": g.name,
                    "description": descriptions.get(g.check, ""),
                    "severity": g.severity.value,
                    "count": len(g.findings),
                    "hidden": g.check in hidden,
                }
                for g in group_findings(found, names=names)
            ],
            "hidden_checks": sorted(hidden),
        }

    @tool("write")
    def project_health_set_checks_hidden(
        checks: list[str], hidden: bool = True
    ) -> dict[str, Any]:
        """Hide (``hidden`` true) or show again (false) checks in Health's list for the open
        project, as its "Shown Checks" and the "Hide Check" context menu do. Remembered for the
        project across sessions (a view setting: not part of the project file, not undoable).
        ``checks``: any of duplicate_address, invalid_address, coupler_without_filter_table,
        duplicate_group_address,
        invalid_group_address, incomplete_ip_settings, duplicate_ip_address, invalid_ip_address,
        invalid_subnet_mask, gateway_outside_network, router_without_secured_routing,
        secure_tables_too_small, group_tables_too_small, size_mismatch,
        bus_current_too_low, no_address,
        missing_application, download_pending, unlinked_objects, no_datapoint_type,
        no_value_source, several_senders. Returns {hidden_checks, names}: the checks hidden now
        and the name of each check as Health shows it."""
        require_project(ctx)
        _check_args(None, checks)

        def _set() -> dict[str, Any]:
            health = _health()
            health.set_checks_hidden(checks, hidden)
            return {
                "hidden_checks": sorted(health.hidden_checks()),
                "names": dict(check_names()),
            }

        return ctx.run_locked(_set)

    @tool("write")
    def project_health_show_all_checks() -> dict[str, Any]:
        """Show every check in Health's list again for the open project (Health's "Show All").
        Returns {hidden_checks} (empty)."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            health = _health()
            health.show_all_checks()
            return {"hidden_checks": sorted(health.hidden_checks())}

        return ctx.run_locked(_set)

    @tool("read")
    def project_health_export(
        severities: list[str] | None = None,
        checks: list[str] | None = None,
        include_hidden: bool = False,
    ) -> dict[str, Any]:
        """The health findings as CSV text, with what the file of Health's "Export…" has: comma
        separated, a header row (Severity, Check, Category, Message, Device, Group Address, in the UI
        language), then one row per finding; Device is the individual address and name,
        Group Address the address and name ("" when the finding has none). As in Health,
        the findings of hidden checks are left out unless ``include_hidden``; ``severities``
        (error, warning, info) and ``checks`` filter as in project_health. Returns {csv,
        count}; the editor writes the file with a UTF-8 byte order mark, and with semicolons where
        the decimal sign of the user's region is a comma; ``csv`` always has commas."""
        _check_args(severities, checks)

        def _read() -> tuple[HealthSnapshot, frozenset[str], ExportLabels]:
            health = _health()
            return health.snapshot(), health.hidden_checks(), health.export_labels()

        snapshot, hidden, labels = ctx.run_locked(_read)
        found = _selected(
            snapshot.findings(), hidden, None, severities, checks, include_hidden
        )
        return {"csv": labels.to_csv(found, ","), "count": len(found)}

    @tool("write", edits_project=True)
    def project_set_group_address_written_by_another_program(
        written: bool,
        group_address_id: int | None = None,
        group_address: str | None = None,
        group_address_ids: list[int] | None = None,
        group_addresses: list[str] | None = None,
    ) -> dict[str, Any]:
        """Mark group addresses as written by another program (a visualisation, Home Assistant)
        or not, as the "Written by Another Program" checkbox of a group address and Health's
        "Mark as Written by Another Program" do: project_health then counts them as having a
        value source. Kept in the project only, never exported. Identify one group address by
        ``group_address_id`` OR ``group_address`` (a printed address like "10/1/2"), or several
        by ``group_address_ids`` and/or ``group_addresses``. All in one undo step
        (project_undo). Returns {items, count}: each group address as
        project_list_group_addresses lists it."""
        require_project(ctx)
        single = group_address_id is not None or group_address is not None
        listed = group_address_ids is not None or group_addresses is not None
        if single == listed:
            raise ToolError(
                "pass group_address_id or group_address for one group address, or "
                "group_address_ids and/or group_addresses for several"
            )

        def _set() -> dict[str, Any]:
            if single:
                ids = [
                    require_group_address_id(project, group_address_id, group_address)
                ]
            else:
                ids = [
                    *(
                        require_group_address_id(project, i, None)
                        for i in group_address_ids or ()
                    ),
                    *(
                        require_group_address_id(project, None, a)
                        for a in group_addresses or ()
                    ),
                ]
            ids = list(dict.fromkeys(ids))
            with project.one_undo_step():
                for ga_id in ids:
                    project.set_group_address_written_by_another_program(ga_id, written)
            rows = [project.get_group_address(ga_id) for ga_id in ids]
            return {
                "items": [_ga_dict(g) for g in rows if g is not None],
                "count": len(ids),
            }

        return ctx.run_locked(_set)

    def _group_range_id(group_range_id: int | None, group_range: str | None) -> int:
        """A main or middle group by its id OR its printed address ("1" or "1/2")."""
        if (group_range_id is None) == (group_range is None):
            raise ToolError(
                "pass exactly one of group_range_id or group_range (e.g. '1' or '1/2')"
            )
        printed = (group_range or "").strip().removesuffix("/*")
        if group_range is not None and not printed:
            # In free style no group has a printed address: an empty one would name the first.
            raise ToolError(
                "group_range is empty: pass a printed address like '1' or '1/2', or the "
                "group_range_id from project_list_group_ranges (always in free style, whose "
                "groups have no printed address)"
            )

        def _find(nodes: list[Any]) -> Any:
            for r in nodes:
                if (
                    (r.id == group_range_id)
                    if group_range is None
                    else (r.address == printed)
                ):
                    return r
                found = _find(r.children)
                if found is not None:
                    return found
            return None

        node = _find(project.get_group_range_tree())
        if node is None:
            raise ToolError(
                f"no group range {group_range_id if group_range is None else group_range!r}; "
                "call project_list_group_ranges for the project's groups"
            )
        return int(node.id)

    @tool("write", edits_project=True)
    def project_set_group_range_written_by_another_program(
        written: bool,
        group_range_id: int | None = None,
        group_range: str | None = None,
    ) -> dict[str, Any]:
        """Mark a main or middle group as written by another program (a visualisation, Home
        Assistant) or not, as its "Written by Another Program" checkbox does: every group
        address below it, also one added later, then counts as having a value source in
        project_health. Kept in the project only, never exported. Identify the group by
        ``group_range_id`` (from project_list_group_ranges) OR ``group_range`` (its printed
        address, "1" for a main group, "1/2" for a middle group; groups in free style have none). Undoable with
        project_undo. Returns {id, address, name, written_by_another_program, written_by_another_program_from}
        as project_list_group_ranges lists them."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            range_id = _group_range_id(group_range_id, group_range)
            project.set_group_range_written_by_another_program(range_id, written)
            node = next(
                (r for r in _flat(project.get_group_range_tree()) if r.id == range_id),
                None,
            )
            if node is None:
                raise ToolError(f"no group range with id {range_id}")
            return {
                "id": node.id,
                "address": node.address or "",
                "name": node.name or "",
                "written_by_another_program": node.written_by_another_program,
                "written_by_another_program_from": _written_from_dict(
                    node.written_by_another_program_from
                ),
            }

        return ctx.run_locked(_set)


def _flat(nodes: list[Any]) -> list[Any]:
    out: list[Any] = []
    for r in nodes:
        out.append(r)
        out.extend(_flat(r.children))
    return out
