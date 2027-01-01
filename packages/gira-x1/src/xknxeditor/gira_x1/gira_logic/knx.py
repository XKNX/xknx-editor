"""KNX-facing view of the logic: which group addresses the logic reads/writes and what a telegram causes.

This is the join point for an end-to-end analysis together with a KNX bus MCP: the key is the 3-level
group address 'main/middle/sub'.

Direction semantics (inferred from the GPA field names, to be confirmed against live bus traffic):
  * DatapointAction  -> the X1 SENDS to the data point's write group address.
  * DatapointEvent   -> the logic is TRIGGERED by telegrams on the read group address and the listener addresses
                        (and by internal writes to the same data point from other pages). The write address is
                        counted too, so that no possible trigger is missed; not verified on the bus.

Pages that do not run (unassigned or deactivated) are left out.
"""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass

from .describe import short_type
from .project import Node, Page, Project


@dataclass
class Usage:
    ga: str
    field: str  # write | read | listener
    page: str
    page_active: bool
    node_id: str
    node: str
    kind: str  # Action | Event
    datapoint: str
    dpt: str


def _kind(n: Node) -> str | None:
    if n.type.endswith("DatapointAction"):
        return "Action"
    if n.type.endswith("DatapointEvent"):
        return "Event"
    return None


def ga_usages(prj: Project) -> list[Usage]:
    out: list[Usage] = []
    for page in prj.pages.values():
        if not page.active:
            continue
        for n in page.nodes.values():
            kind = _kind(n)
            port = n.datapoint
            if not kind or not port:
                continue
            dp = prj.datapoint(port.datapoint_path)
            if not dp:
                continue
            fields = [("write", dp.write_ga), ("read", dp.read_ga)] + [("listener", g) for g in dp.listener_gas]
            for fld, ga in fields:
                if ga:
                    out.append(Usage(ga, fld, page.name, page.active, n.id, n.name, kind, dp.name, dp.dpt or dp.value_type))
    return out


def _ga_key(ga: str) -> tuple:
    return tuple(int(x) for x in ga.split("/"))


def _matches(ga: str, prefix: str) -> bool:
    """Compare whole address levels: '1' is main group 1, not 10 to 14."""
    parts = [x for x in prefix.split("/") if x]
    return ga.split("/")[:len(parts)] == parts


def ga_table(prj: Project, prefix: str = "") -> list[dict]:
    rows: dict[str, dict] = {}
    for u in ga_usages(prj):
        if prefix and not _matches(u.ga, prefix):
            continue
        r = rows.setdefault(u.ga, {"ga": u.ga, "datapoints": set(), "dpt": set(), "sends": [], "triggers": []})
        r["datapoints"].add(u.datapoint)
        r["dpt"].add(u.dpt)
        entry = {"page": u.page, "node": u.node, "active": u.page_active, "via": u.field}
        if u.kind == "Action" and u.field == "write":
            r["sends"].append(entry)
        elif u.kind == "Event":
            r["triggers"].append(entry)
    out = []
    for ga in sorted(rows, key=_ga_key):
        r = rows[ga]
        out.append({"ga": ga, "datapoints": sorted(r["datapoints"]), "dpt": sorted(r["dpt"]),
                    "logic_sends_here": r["sends"], "logic_triggered_by_here": r["triggers"]})
    return out


# ------------------------------------------------------------------ tracing
def _adj(page: Page) -> dict[str, list]:
    adj: dict[str, list] = defaultdict(list)
    for c in page.connections:
        adj[c.src].append(c)
    return adj


def _trace_page(page: Page, start: Node) -> list[tuple[Node, list[Node]]]:
    """All Action nodes reachable from `start` with the shortest node path."""
    adj = _adj(page)
    prev: dict[str, str | None] = {start.id: None}
    q = deque([start.id])
    found: list[tuple[Node, list[Node]]] = []
    while q:
        u = q.popleft()
        for c in adj.get(u, []):
            if c.dst in page.nodes and c.dst not in prev:
                prev[c.dst] = u
                q.append(c.dst)
    for nid in prev:
        n = page.nodes[nid]
        if n.type.endswith("DatapointAction") and nid != start.id:
            path, cur = [], nid
            while cur is not None:
                path.append(page.nodes[cur])
                cur = prev[cur]
            found.append((n, list(reversed(path))))
    return found


def _chain(path: list[Node]) -> str:
    def lab(n: Node) -> str:
        t = short_type(n).replace("Datapoint", "DP")
        return f"{t}[{n.name[:40]}]" if n.name else t

    return " -> ".join(lab(n) for n in path)


def trace_from_ga(prj: Project, ga: str, depth: int = 2, include_inactive: bool = False) -> dict:
    """What happens when a telegram arrives on `ga`? Follows logic pages and, up to `depth` hops, writes that
    re-trigger Event nodes of the same data point on other pages."""
    result = {"ga": ga, "effects": []}
    frontier: list[tuple[str, int, str]] = []  # (datapoint path, hop, reason)
    seen_dp: set[str] = set()
    for page in prj.pages.values():
        if not page.active and not include_inactive:
            continue
        for n in page.nodes.values():
            if n.type.endswith("DatapointEvent") and n.datapoint:
                dp = prj.datapoint(n.datapoint.datapoint_path)
                if dp and ga in [dp.read_ga, dp.write_ga, *dp.listener_gas]:
                    frontier.append((n.datapoint.datapoint_path, 0, f"telegram on {ga}"))
    queue = deque(frontier)
    while queue:
        dp_path, hop, reason = queue.popleft()
        if dp_path in seen_dp:
            continue
        seen_dp.add(dp_path)
        for page in prj.pages.values():
            if not page.active and not include_inactive:
                continue
            for n in page.nodes.values():
                if n.type.endswith("DatapointEvent") and n.datapoint and n.datapoint.datapoint_path == dp_path:
                    for act, path in _trace_page(page, n):
                        adp = prj.datapoint(act.datapoint.datapoint_path) if act.datapoint else None
                        result["effects"].append({
                            "hop": hop, "page": page.name, "trigger": reason,
                            "chain": _chain(path),
                            "writes": adp.name if adp else "?",
                            "to_group_addresses": [adp.write_ga] if adp and adp.write_ga else [],
                            "internal_only": bool(adp and not adp.write_ga),
                        })
                        if act.datapoint and hop < depth:
                            queue.append((act.datapoint.datapoint_path, hop + 1, f"write to '{adp.name if adp else '?'}' by page '{page.name}'"))
    return result


def trace_to_ga(prj: Project, ga: str, include_inactive: bool = False) -> dict:
    """Which group addresses/data points can cause logic to send on `ga`? (one page deep, direct sources)"""
    result = {"ga": ga, "causes": []}
    for page in prj.pages.values():
        if not page.active and not include_inactive:
            continue
        for n in page.nodes.values():
            if n.type.endswith("DatapointAction") and n.datapoint:
                dp = prj.datapoint(n.datapoint.datapoint_path)
                if not dp or dp.write_ga != ga:
                    continue
                for ev in page.nodes.values():
                    if ev.type.endswith("DatapointEvent") and ev.datapoint:
                        for act, path in _trace_page(page, ev):
                            if act.id == n.id:
                                edp = prj.datapoint(ev.datapoint.datapoint_path)
                                result["causes"].append({
                                    "page": page.name, "chain": _chain(path),
                                    "source_datapoint": edp.name if edp else "?",
                                    "source_group_addresses": edp.group_addresses if edp else [],
                                })
    return result
