"""Static checks for Gira logic pages. Every finding has a stable code so results can be filtered.

error   = the page is structurally broken (GPA/X1 will probably refuse or ignore it)
warning = likely a mistake or dead logic
info    = worth knowing, often intentional
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from .project import Node, Page, Port, Project


@dataclass
class Issue:
    severity: str  # error | warning | info
    code: str
    page: str
    node: str
    message: str

    def as_dict(self) -> dict:
        return {
            "severity": self.severity,
            "code": self.code,
            "page": self.page,
            "node": self.node,
            "message": self.message,
        }


# Type families derived from a real X1 project: every connection in it stays inside one family
# (BOOL<->BINARY, TEMPERATURE/FLOAT/INTEGER/PERCENT/TIMESPAN -> NUMBER, DATETIME -> DATE, ANY with anything).
_PORT_FAMILY = {
    "BINARY": "bool", "BOOL": "bool",
    "STRING": "text",
    "NUMBER": "num", "INTEGER": "num", "FLOAT": "num", "TEMPERATURE": "num", "PERCENT": "num",
    "DEGREE": "num", "BYTE": "num", "WORD": "num", "TIMESPAN": "num",
    "DATETIME": "time", "DATE": "time", "TIME": "time",
}
_DP_FAMILY = {
    "Binary": "bool", "String": "text",
    "Integer": "num", "Float": "num", "Word": "num", "Byte": "num", "TimeSpan": "num", "Percent": "num",
    "DateTime": "time", "Date": "time", "Time": "time",
}


def _port_family(t: str) -> str | None:
    return _PORT_FAMILY.get(t.upper())  # ANY / unknown -> None (never flagged)


# Base type of every port type, copied from GPA (LogicModule.ObjectModel PortTypeManager). A type is assignable to
# itself and to every type above it. Enumerations and structures are registered at run time and are not listed.
_BASE = {
    "ANY": None, "BINARY": "ANY", "BOOL": "BINARY", "SWITCH": "BINARY", "UPDOWN": "BINARY",
    "NUMBER": "ANY", "FLOAT": "NUMBER", "TEMPERATURE": "FLOAT", "PERCENT": "FLOAT", "DEGREE": "FLOAT",
    "INTEGER": "NUMBER", "BYTE": "INTEGER", "WORD": "INTEGER", "DWORD": "INTEGER", "INT64": "INTEGER",
    "QWORD": "INTEGER", "TIMESPAN": "NUMBER", "TIME": "TIMESPAN", "DATE": "ANY", "DATETIME": "DATE",
    "STRING": "ANY", "DATAPOINT": "ANY",
}

# the errors GPA's own check ("Prüfen") reports and that depend on a page being assigned to a device
GPA_PORT_ERRORS = ("E009", "E010", "E011", "E012")


def _assignable(source: str, target: str) -> bool:
    while source:
        if source == target:
            return True
        source = _BASE.get(source)
    return False


def types_fit(target: Port, source: Port) -> bool:
    """GPA's LogicEditorValidator.CheckConnectionTypes. Types this list does not know are not judged."""
    wanted = (target.minimal_type or target.port_type).upper()
    least, actual = source.minimal_type.upper(), source.port_type.upper()
    if wanted == "ANY" or wanted not in _BASE:
        return True
    if least:
        return least not in _BASE or _assignable(least, wanted)
    return actual not in _BASE or _assignable(wanted, actual) or _assignable(actual, wanted)


def _label(n: Node) -> str:
    short = n.type.rsplit(".", 1)[-1]
    return f"{short} '{n.name}' [{n.id[:8]}]" if n.name else f"{short} [{n.id[:8]}]"


def validate_page(prj: Project, page: Page) -> list[Issue]:
    out: list[Issue] = []

    def add(sev: str, code: str, node: Node | None, msg: str) -> None:
        out.append(Issue(sev, code, page.name, _label(node) if node else "", msg))

    if not page.nodes:
        add("info", "I001", None, "Page has no nodes.")
        return out
    if not page.assigned:
        add("info", "I009", None, "Page is not assigned to any device (DeviceId all zeros): GPA never sends it to the X1. "
                                  "Typically an old or alternative version parked in the 'no device' area.")
    elif not page.is_flag_active:
        add("info", "I002", None, "Page is inactive (IsActive=False); it does not run on the device.")

    incoming: dict[tuple[str, str], list[str]] = defaultdict(list)
    touched: set[str] = set()
    seen_conn: set[str] = set()

    for c in page.connections:
        if c.id in seen_conn:
            out.append(Issue("error", "E005", page.name, "", f"Duplicate connection id {c.id[:8]}."))
        seen_conn.add(c.id)
        src, dst = page.nodes.get(c.src), page.nodes.get(c.dst)
        if src is None:
            out.append(Issue("error", "E001", page.name, "", f"Connection {c.id[:8]}: source node {c.src[:8]} does not exist on this page."))
        if dst is None:
            out.append(Issue("error", "E001", page.name, "", f"Connection {c.id[:8]}: target node {c.dst[:8]} does not exist on this page."))
        if src is None or dst is None:
            continue
        touched.update((src.id, dst.id))
        sp, dp = src.port(c.src_port, False), dst.port(c.dst_port, True)
        if sp is None:
            add("error", "E002", src, f"Connection uses output '{c.src_port}' which the node does not have (outputs: {[p.name for p in src.outputs]}).")
        if dp is None:
            add("error", "E002", dst, f"Connection uses input '{c.dst_port}' which the node does not have (inputs: {[p.name for p in dst.inputs if not p.datapoint_path]}).")
        incoming[(dst.id, c.dst_port)].append(src.id)
        for node, port, end in ((src, sp, "output"), (dst, dp, "input")):
            if port and not port.visible and not node.is_converter:
                add("error", "E011", node, f"Connection uses {end} '{port.name}', which is hidden on this node.")
        if sp and dp and not types_fit(dp, sp):
            add("error", "E012", dst, f"Incompatible types: {_label(src)}.{c.src_port} ({sp.minimal_type or sp.port_type}) -> .{c.dst_port} ({dp.minimal_type or dp.port_type}); a type converter is probably missing.")
        elif sp and dp and sp.port_type and dp.port_type and sp.port_type != dp.port_type:
            add("info", "I003", dst, f"Type change on connection {_label(src)}.{c.src_port} ({sp.port_type}) -> .{c.dst_port} ({dp.port_type}).")
        hosts = {(n.parent_node, n.port_name) for n in page.nodes.values() if n.is_converter}
        if sp and not sp.connected and not src.is_converter and (src.id, c.src_port) not in hosts:
            add("warning", "W001", src, f"Output '{c.src_port}' is wired but flagged IsConnected=False.")
        if dp and not dp.connected and not dst.is_converter:
            add("warning", "W001", dst, f"Input '{c.dst_port}' is wired but flagged IsConnected=False.")

    for (nid, port), srcs in incoming.items():
        if len(srcs) > 1:
            # Verified against a real X1 project: GPA allows several sources on one input (e.g. 28 writers into one
            # DatapointAction), so this is informational, not an error.
            add("info", "I007", page.nodes[nid], f"Input '{port}' is fed by {len(srcs)} connections (any source triggers it).")

    for n in page.nodes.values():
        if n.file_container_id not in prj.file_containers:
            add("error", "E004", n, f"Node library (FileContainerId {n.file_container_id[:8] or 'empty'}) is missing from the project.")
        dp_port = n.datapoint
        if n.type.endswith(("DatapointEvent", "DatapointAction")) and dp_port is None:
            add("error", "E007", n, "Data point node without a data point binding.")
        if dp_port is not None:
            dp = prj.datapoint(dp_port.datapoint_path)
            if dp is None:
                add("error", "E003", n, f"Bound data point does not exist: ...{dp_port.datapoint_path[-60:]}")
            else:
                if n.type.endswith("DatapointAction") and dp.write is False:
                    add("warning", "W003", n, f"Writes to '{dp.name}' but the data point is not writable.")
                if n.type.endswith("DatapointEvent") and dp.event is False and dp.read is False:
                    add("warning", "W003", n, f"Listens to '{dp.name}' which has neither events nor read enabled.")
                if dp.kind == "knxdatapoints" and not dp.group_addresses:
                    add("warning", "W016", n, f"KNX data point '{dp.name}' has no group address; it cannot send or receive on the bus.")
                if dp.enabled is False:
                    add("warning", "W015", n, f"Bound data point '{dp.name}' is disabled (Enabled=false).")
                dpf = _DP_FAMILY.get(dp.value_type)
                port = (next((p for p in n.inputs if p.name == "Input"), None) if n.type.endswith("DatapointAction")
                        else (n.outputs[0] if n.outputs else None) if n.type.endswith("DatapointEvent") else None)
                pf = _port_family(port.port_type) if port else None
                if dpf and pf and dpf != pf:
                    add("warning", "W012", n, f"Node port type {port.port_type} does not match data point '{dp.name}' value type {dp.value_type}.")
        for p in n.inputs:
            if p.datapoint_path or not p.visible:
                continue
            wired = bool(incoming.get((n.id, p.name)))
            if p.connected and not wired:
                add("warning", "W002", n, f"Input '{p.name}' is flagged connected but has no connection.")
            # GPA's rule: every input needs a line, even with a value set; every parameter needs a value
            if n.is_converter or wired:
                continue
            if p.wireable:
                add("error", "E009", n, f"Input '{p.name}' is not connected.")
            elif p.is_null:
                add("error", "E010", n, f"Parameter '{p.name}' is not set.")
        # --- gates: lines on inputs that InputCount hides
        cnt_p = n.port("InputCount", True)
        if n.type.endswith(("AndGate", "OrGate")) and cnt_p and (cnt_p.value or "").isdigit():
            count = int(cnt_p.value)
            wired_idx = {int(m.group(1)) for (nid, port) in incoming if nid == n.id and (m := re.fullmatch(r"Input(\d+)", port))}
            extra = sorted(i for i in wired_idx if i > count)
            for i in range(1, count + 1):  # GPA creates the inputs from InputCount and wants each one connected
                if n.port(f"Input{i}", True) is None and i not in wired_idx:
                    add("error", "E009", n, f"Input 'Input{i}' is not connected.")
            if extra:
                add("warning", "W010", n, f"Input{', Input'.join(map(str, extra))} wired but InputCount={count}; those inputs are hidden/ignored.")
        has_out = any(c.src == n.id for c in page.connections)
        wireable = [p for p in n.inputs if p.wireable]
        wired_any = any(incoming.get((n.id, p.name)) for p in wireable)
        if n.id in touched and not n.type.endswith("DatapointAction") and n.outputs and not has_out:
            add("warning", "W013", n, "Node is fed but its output is not used anywhere (dead branch).")
        if wireable and not wired_any and has_out:
            add("warning", "W014", n, "Node drives other nodes but none of its inputs is wired; it is never triggered.")
        if n.id not in touched and not n.type.endswith("DatapointEvent"):
            add("warning", "W005", n, "Node is not connected to anything.")
        if n.type.endswith("DatapointEvent") and n.id not in touched:
            add("info", "I004", n, "Event node has no outgoing connection (its value is unused).")

    out.extend(_cycles(page))
    out.extend(_broken_converters(page))
    out.extend(_dead_ends(page))
    out.extend(_true_only_actions(prj, page))
    return out


# Node types that forward the value unchanged (verified in the decompiled GPA node libraries):
# Delay/OnOffDelay/SendByChange/Blocker pass the Input value on, they never invent a FALSE.
# Exception: a Blocker can be set to send its own value when it is activated or deactivated.
_PASS_THROUGH = ("Delay", "OnOffDelay", "SendByChange", "Blocker")
# EdgeDetector (LogicModule.Nodes.Control): RisingEdge and FallingEdge both emit `true` only, never `false`.
_TRUE_ONLY_PORTS = {"RisingEdge", "FallingEdge"}


def _sends_own_value(n: Node) -> bool:
    for when in ("Activation", "Deactivation"):
        flag, value = n.port("SendOn" + when, True), n.port("ValueOn" + when, True)
        if flag and (flag.value or "").upper() == "TRUE" and not (value and (value.value or "").upper() == "TRUE"):
            return True
    return False


def _true_only(page: Page, node_id: str, port: str, seen: set) -> bool | None:
    """True if every path into (node, port) can only ever deliver TRUE; None if unknown/can deliver FALSE."""
    srcs = [c for c in page.connections if c.dst == node_id and c.dst_port == port]
    if not srcs:
        return None
    for c in srcs:
        s = page.nodes.get(c.src)
        if s is None:
            return None
        t = s.type.rsplit(".", 1)[-1]
        if t == "EdgeDetector" and c.src_port in _TRUE_ONLY_PORTS:
            continue
        if t in _PASS_THROUGH and not (t == "Blocker" and _sends_own_value(s)):
            key = (s.id, c.src_port)
            if key in seen:
                continue
            seen.add(key)
            if _true_only(page, s.id, "Input", seen):
                continue
        return None
    return True


def _true_only_actions(prj: Project, page: Page) -> list[Issue]:
    out: list[Issue] = []
    for n in page.nodes.values():
        if not n.type.endswith("DatapointAction") or not n.datapoint:
            continue
        dp = prj.datapoint(n.datapoint.datapoint_path)
        if not dp or not (dp.dpt.startswith("1.") or _DP_FAMILY.get(dp.value_type) == "bool"):
            continue
        if dp.dpt.startswith(("1.007", "1.008", "1.010", "1.017")):
            continue  # step / up-down / start-stop / trigger objects: a lone TRUE is a legitimate command
        if _true_only(page, n.id, "Input", set()):
            out.append(Issue("warning", "W017", page.name, _label(n),
                             f"Switch data point '{dp.name}' is only fed by edge detector outputs (which emit TRUE only), "
                             "possibly through delays: the logic can never write FALSE (off) to it. "
                             "Insert a NotGate in the 'off' branch."))
    return out


def _cycles(page: Page) -> list[Issue]:
    graph: dict[str, list[str]] = defaultdict(list)
    for c in page.connections:
        if c.src in page.nodes and c.dst in page.nodes:
            graph[c.src].append(c.dst)
    color: dict[str, int] = {}
    found: list[list[str]] = []

    def dfs(u: str, stack: list[str]) -> None:
        color[u] = 1
        stack.append(u)
        for v in graph.get(u, []):
            if color.get(v, 0) == 0:
                dfs(v, stack)
            elif color.get(v) == 1:
                found.append(stack[stack.index(v):] + [v])
        stack.pop()
        color[u] = 2

    for n in list(page.nodes):
        if color.get(n, 0) == 0:
            dfs(n, [])
    return [
        Issue(
            "error", "E006", page.name, "",
            "Feedback loop: " + " -> ".join(page.nodes[i].name or page.nodes[i].type.rsplit(".", 1)[-1] for i in cyc),
        )
        for cyc in found[:5]
    ]


def _broken_converters(page: Page) -> list[Issue]:
    """Converter blocks that hang on nothing: GPA cannot build a graph from such a page."""
    out = []
    converters = [n for n in page.nodes.values() if n.is_converter]
    for n in converters:
        head = any(x.parent_node == n.parent_node and x.previous_node == n.parent_node and x.port_name == n.port_name
                   for x in converters)
        if n.previous_node not in page.nodes or n.parent_node not in page.nodes or not head:
            out.append(Issue("error", "E008", page.name, _label(n),
                             "Converter is not attached to an existing node output."))
    return out


def _dead_ends(page: Page) -> list[Issue]:
    """Page has events but no action: nothing observable happens."""
    types = [n.type for n in page.nodes.values()]
    has_action = any(t.endswith("DatapointAction") for t in types)
    has_event = any(t.endswith("DatapointEvent") for t in types)
    if page.nodes and has_event and not has_action:
        return [Issue("info", "I005", page.name, "", "Page reads data points but never writes one (no DatapointAction).")]
    return []


def validate_project(prj: Project) -> list[Issue]:
    issues: list[Issue] = []
    for page in prj.pages.values():
        found = validate_page(prj, page)
        if not page.assigned:
            # parked page: it never runs, so keep structural errors and the I009 note, drop warnings/infos
            # (use validate_logic with the page id to lint such a page completely)
            # GPA does not check parked pages, so their missing wires are not errors of the project
            found = [i for i in found if (i.severity == "error" and i.code not in GPA_PORT_ERRORS) or i.code == "I009"]
        issues.extend(found)
    issues.extend(_cross_page(prj))
    issues.extend(_datapoint_cycles(prj))
    return issues


def _cross_page(prj: Project) -> list[Issue]:
    writers: dict[str, set[str]] = defaultdict(set)
    for page in prj.pages.values():
        if not page.active:
            continue
        for n in page.nodes.values():
            if n.type.endswith("DatapointAction") and n.datapoint:
                writers[n.datapoint.datapoint_path].add(page.name)
    out = []
    for path, pages in writers.items():
        if len(pages) > 1:
            dp = prj.datapoint(path)
            out.append(
                Issue(
                    "info", "I006", "*", "",
                    f"Data point '{dp.name if dp else path[-40:]}' is written by {len(pages)} active pages: {sorted(pages)}",
                )
            )
    return out


def _reach(page: Page, start: str) -> set[str]:
    adj: dict[str, list[str]] = defaultdict(list)
    for c in page.connections:
        adj[c.src].append(c.dst)
    seen, stack = set(), [start]
    while stack:
        u = stack.pop()
        for v in adj.get(u, []):
            if v not in seen:
                seen.add(v)
                stack.append(v)
    return seen


def datapoint_flow(prj: Project) -> dict[str, dict[str, set[str]]]:
    """data point path -> {data point path it can cause a write to -> pages that do it} (active pages only)."""
    flow: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for page in prj.pages.values():
        if not page.active:
            continue
        actions = {n.id: n.datapoint.datapoint_path for n in page.nodes.values()
                   if n.type.endswith("DatapointAction") and n.datapoint}
        for n in page.nodes.values():
            if n.type.endswith("DatapointEvent") and n.datapoint:
                for target in _reach(page, n.id) & set(actions):
                    flow[n.datapoint.datapoint_path][actions[target]].add(page.name)
    return flow


def _datapoint_cycles(prj: Project) -> list[Issue]:
    """Loops through data points: a write can (via logic pages) trigger itself again."""
    flow = datapoint_flow(prj)
    # Tarjan SCC (iterative recursion depth is tiny here, recursion is fine)
    index, low, on, stack, sccs = {}, {}, set(), [], []
    counter = [0]

    def strong(v: str) -> None:
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in flow.get(v, {}):
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            sccs.append(comp)

    for v in list(flow):
        if v not in index:
            strong(v)
    out = []
    for comp in sccs:
        selfloop = len(comp) == 1 and comp[0] in flow.get(comp[0], {})
        if len(comp) > 1 or selfloop:
            names = [(prj.datapoint(p).name if prj.datapoint(p) else p[-30:]) for p in comp]
            pages = sorted({pg for a in comp for b, pgs in flow.get(a, {}).items() if b in comp for pg in pgs})
            if selfloop:
                out.append(Issue("info", "I008", "*", "", f"Data point '{names[0]}' is read and (through logic) written back again in {pages}; intended toggle/latch or an endless loop?"))
            else:
                out.append(Issue("warning", "W008", "*", "", f"Loop across data points {names[:6]}{' ...' if len(names) > 6 else ''} via pages {pages}."))
    return out


def summarize(issues: list[Issue]) -> dict[str, int]:
    s = {"error": 0, "warning": 0, "info": 0}
    for i in issues:
        s[i.severity] += 1
    return s
