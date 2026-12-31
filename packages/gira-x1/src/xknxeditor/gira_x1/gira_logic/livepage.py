"""Structured view of the X1 logic page (the content tree returned by `getLogicEnginePage`). Pure functions, no I/O.

Layout of the content tree as the X1 web UI renders it: a `data-table` with the general status, one `data-table` per
node package, and one `panel` per logic page (title = page name). A panel holds, per node: a `title` (node name), a
`data-table` (type, version, last execution) and up to two `table`s (inputs, outputs) with the columns
name / value / connections; several connections are separated by newlines and written "<node name> - <port>".

Meaning of the fields (from the X1 firmware's logic engine):
* "Last execution" is set when a node's Execute() has returned, or when a value the node sent by itself (telegram
  received, timer) has been processed. It does not say that an output changed or that a telegram reached the bus.
  "-" means never since the configuration was loaded.
* Values are the current port values, not a history; "null" = undefined. A node with an undefined input does not run.
* Pages carry no ids. Nodes are identified by name and, if a name occurs twice on a page, by position (#2, #3 ...).
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone

from .project import effective_connections

_SECRET_NAME = r"(?:x-auth(?:-token|-key)?|access[_-]?key|kennwort|api[_-]?key|access[_-]?token|refresh[_-]?token|token|appid|client[_-]?secret|secret|passwor[dt]|passwd|pwd|authorization|credential|x-api-key)"
_SECRET_PORT = re.compile("(?i)" + _SECRET_NAME + r"|schl(?:ü|ue)ssel|^\s*(?:key|pass)\s*$")
_MASKS = [
    re.compile(r"(?i)([?&;](?:key|sig|auth|code|pass)=)[^&\s\"'<>]+"),
    # a quoted value may contain spaces
    re.compile(r"(?i)(" + _SECRET_NAME + r"\"\s*:\s*\")(?!\*\*\*\")(?:[^\"\\]|\\.)+(?=\")"),
    re.compile(r"(?i)(" + _SECRET_NAME + r"\"?\s*[=:]\s*\"?(?:(?:bearer|basic)\s+)?)(?!\*\*\*|null\b|bearer\b|basic\b)[^&\s\"'<>,;}]+"),
    re.compile(r"(?i)(\b(?:bearer|basic)\s+)(?=[A-Za-z0-9._~+/=-]*\d)[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(://)[^/\s:@\"']+:[^/\s@\"']+(?=@)"),
]


def mask(text: str) -> str:
    """Replace keys, tokens and passwords inside a string by ***. Best effort: it only knows common spellings."""
    for rx in _MASKS:
        text = rx.sub(lambda m: m.group(1) + "***", text)
    return text


def mask_value(port_name: str, value: str) -> str:
    """A fixed parameter value as it may be shown."""
    return "***" if value and _SECRET_PORT.search(port_name) else mask(value)


def mask_tree(o):
    """Masked copy of a content tree; values of ports named like a secret are hidden completely."""
    if isinstance(o, str):
        return mask(o)
    if isinstance(o, list):
        if (len(o) == 3 and all(isinstance(c, dict) for c in o) and all(isinstance(c.get("value"), str) for c in o[:2])
                and _SECRET_PORT.search(o[0]["value"]) and o[1]["value"] not in ("", "null")):
            return [o[0], {**o[1], "value": "***"}, mask_tree(o[2])]
        return [mask_tree(x) for x in o]
    if isinstance(o, dict):
        return {k: mask_tree(v) for k, v in o.items()}
    return o


def parse_time(s: str | None) -> datetime | None:
    """ISO time as sent by the X1 (7 fraction digits, Z). A time without zone is taken as local time."""
    if not s or s.strip() == "-":
        return None
    s = re.sub(r"(\.\d{6})\d+", r"\1", s.strip().replace("Z", "+00:00").replace("z", "+00:00"))
    try:
        t = datetime.fromisoformat(s)
    except ValueError:
        return None
    return t if t.tzinfo else t.astimezone()


def stamp(t: datetime | None) -> str:
    if t and t.tzinfo:
        t = t.astimezone(timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z" if t else "-"


def _entries(table: dict) -> dict:
    return {str(e.get("label")): e.get("value") for e in table.get("entries") or [] if isinstance(e, dict)}


def _split_refs(cell: str) -> list[tuple[str, str]]:
    refs = []
    for line in cell.split("\n"):
        if line.strip():
            node, sep, port = line.rpartition(" - ")
            refs.append((node.strip(), port.strip()) if sep else (line.strip(), ""))
    return refs


def _other(element) -> str:
    """Readable text of an element this parser does not know (node errors, missing licenses, ...)."""
    from .live import flatten_page
    return flatten_page(element)


def _parse_panel(panel: dict) -> dict:
    page = {"name": str(panel.get("title", "")).strip(), "nodes": [], "notices": []}
    node = None
    for c in panel.get("children") or []:
        kind = c.get("type") if isinstance(c, dict) else None
        header = [h.get("value") for h in c.get("header") or []] if kind == "table" else []
        if kind == "title":
            node = {"name": str(c.get("title", "")).strip(), "type": "", "version": "", "executed": None,
                    "converter_at": [], "inputs": {}, "outputs": {}}
            page["nodes"].append(node)
        elif kind == "data-table" and node is not None and "logic.node-type" in _entries(c):
            e = _entries(c)
            node["type"], node["version"] = e.get("logic.node-type", ""), e.get("logic.version", "")
            node["executed"] = parse_time(e.get("logic.executed"))
            node["converter_at"] = _split_refs(e.get("logic.converter-at") or "")
        elif node is not None and header and header[0] in ("logic.input-name", "logic.output-name"):
            ports = node["inputs" if header[0] == "logic.input-name" else "outputs"]
            for row in c.get("body") or []:
                cells = [str(x.get("value", "")) for x in row] + ["", "", ""]
                ports[cells[0]] = {"value": cells[1], "links": _split_refs(cells[2])}
        elif kind != "separator":
            page["notices"].append(_other(c))
    seen: Counter = Counter()
    total = Counter(n["name"] for n in page["nodes"])
    for n in page["nodes"]:
        seen[n["name"]] += 1
        n["label"] = f"{n['name']} #{seen[n['name']]}" if total[n["name"]] > 1 else n["name"]
    return page


def parse(content) -> dict:
    """Content tree -> {general, packages, pages, notices}. Secrets are masked."""
    res = {"general": {}, "packages": {}, "pages": [], "notices": []}
    for c in mask_tree(content) if isinstance(content, list) else []:
        kind = c.get("type") if isinstance(c, dict) else None
        title = str(c.get("title", "")) if kind else ""
        if kind == "data-table" and title == "logic.general-status":
            res["general"] = {k.removeprefix("logic."): v for k, v in _entries(c).items()}
        elif kind == "data-table" and "logic.developer" in _entries(c):
            res["packages"][title] = _entries(c).get("logic.nodes", "")
        elif kind == "panel" and not title.startswith("logic."):
            res["pages"].append(_parse_panel(c))
        elif kind != "separator" and not (kind == "title" and title == "logic.loaded-packages"):
            res["notices"].append(_other(c))
    return res


def node_count(live: dict) -> int:
    return sum(len(p["nodes"]) for p in live["pages"])


def find_pages(live: dict, key: str) -> list[dict]:
    k = key.strip().lower()
    exact = [p for p in live["pages"] if p["name"].lower() == k]
    return exact or [p for p in live["pages"] if k in p["name"].lower()]


def one_page(live: dict, key: str) -> dict:
    hits = find_pages(live, key)
    if len(hits) != 1:
        names = [p["name"] for p in (hits or live["pages"])]
        raise ValueError(f"Live page '{key}' not found or ambiguous. Candidates: {names[:40]}")
    return hits[0]


def find_nodes(page: dict, key: str) -> list[dict]:
    k = key.strip().lower()
    exact = [n for n in page["nodes"] if k in (n["label"].lower(), n["name"].lower())]
    hits = exact or [n for n in page["nodes"] if k in n["label"].lower()]
    if not hits:
        raise ValueError(f"No node matching '{key}' on page '{page['name']}'. Nodes: {[n['label'] for n in page['nodes']][:60]}")
    return hits


def select(live: dict, page: str | None, node: str | None) -> list[tuple[dict, list[dict]]]:
    """(page, nodes) pairs for the optional page / node filter."""
    if page:
        p = one_page(live, page)
        return [(p, find_nodes(p, node) if node else p["nodes"])]
    if not node:
        return [(p, p["nodes"]) for p in live["pages"]]
    k = node.strip().lower()
    hits = [(p, [n for n in p["nodes"] if k in n["label"].lower()]) for p in live["pages"]]
    hits = [(p, ns) for p, ns in hits if ns]
    if not hits:
        raise ValueError(f"No live node matching '{node}' on any page.")
    return hits


# ------------------------------------------------------------------ text views
def _short(v: str, limit: int = 160) -> str:
    v = v.replace("\n", "\\n")
    return v if len(v) <= limit else v[:limit] + "..."


def _refs(refs) -> str:
    return ", ".join(f"{n}.{p}" for n, p in refs)


def general_text(live: dict) -> str:
    g = live["general"]
    return (f"Engine started {g.get('started-at', '?')} | configuration loaded {g.get('config-at', '?')} | "
            f"{g.get('num-pages', '?')} pages, {g.get('num-nodes', '?')} nodes (listed: {len(live['pages'])} / {node_count(live)})")


def newest(nodes) -> datetime | None:
    return max((n["executed"] for n in nodes if n["executed"]), default=None)


def overview_text(live: dict, since: datetime | None = None) -> str:
    lines = [general_text(live), "page | nodes | never run | " + ("ran since | " if since else "") + "last execution"]
    for p in live["pages"]:
        nodes = p["nodes"]
        ran = f"{sum(1 for n in nodes if n['executed'] and n['executed'] >= since)} | " if since else ""
        lines.append(f"{p['name']} | {len(nodes)} | {sum(1 for n in nodes if not n['executed'])} | {ran}{stamp(newest(nodes))}"
                     + (" | has notices" if p["notices"] else ""))
    lines.extend(f"NOTICE: {x}" for x in live["notices"])
    return "\n".join(lines)


def node_text(n: dict, since: datetime | None = None) -> str:
    flag = ""
    if since:
        flag = "RAN since: " if n["executed"] and n["executed"] >= since else "NOT run since: "
    head = f"{flag}{n['label']} [{n['type'].rsplit('.', 1)[-1]} {n['version']}] last execution {stamp(n['executed'])}"
    lines = [head]
    if n["converter_at"]:
        lines.append(f"    converter at: {_refs(n['converter_at'])}")
    for side, arrow, ports in (("in ", "<-", n["inputs"]), ("out", "->", n["outputs"])):
        for name, p in ports.items():
            lines.append(f"    {side} {name} = {_short(p['value'])}" + (f"  {arrow} {_refs(p['links'])}" if p["links"] else ""))
    return "\n".join(lines)


def status_text(live: dict, page: str | None = None, node: str | None = None, since: datetime | None = None) -> str:
    head = [general_text(live)]
    if since:
        head.append(f"since {stamp(since.astimezone())}; newest execution anywhere: "
                    f"{stamp(newest([n for p in live['pages'] for n in p['nodes']]))} (X1 clock)")
        loaded = parse_time(live["general"].get("config-at"))
        if loaded and loaded > since:
            head.append("WARNING: the configuration was loaded after 'since'; earlier executions are not visible.")
    if not page and not node:
        return "\n".join(head[1:] + [overview_text(live, since)])
    for p, nodes in select(live, page, node):
        head.append(f"== {p['name']} ({len(nodes)} of {len(p['nodes'])} nodes)")
        head.extend(node_text(n, since) for n in nodes)
        head.extend(f"NOTICE: {x}" for x in p["notices"])
    head.extend(f"NOTICE: {x}" for x in live["notices"])
    return "\n".join(head)


def status_data(live: dict, page: str | None = None, node: str | None = None, since: datetime | None = None) -> dict:
    def one(n):
        d = {"node": n["label"], "type": n["type"], "version": n["version"], "executed": stamp(n["executed"]) if n["executed"] else None,
             "inputs": {k: {"value": v["value"], "from": [list(r) for r in v["links"]]} for k, v in n["inputs"].items()},
             "outputs": {k: {"value": v["value"], "to": [list(r) for r in v["links"]]} for k, v in n["outputs"].items()}}
        if since:
            d["ran_since"] = bool(n["executed"] and n["executed"] >= since)
        return d

    if not page and not node:
        pages = [{"page": p["name"], "nodes": len(p["nodes"]), "never_run": sum(1 for n in p["nodes"] if not n["executed"]),
                  "last_execution": stamp(newest(p["nodes"])) if newest(p["nodes"]) else None, "notices": p["notices"]}
                 for p in live["pages"]]
    else:
        pages = [{"page": p["name"], "nodes": [one(n) for n in ns], "notices": p["notices"]} for p, ns in select(live, page, node)]
    return {"general": live["general"], "pages": pages, "notices": live["notices"]}


# ------------------------------------------------------------------ changes between two snapshots
def diff(old: dict, new: dict, page: str | None = None, node: str | None = None) -> list[str]:
    lines = []
    if old["general"].get("config-at") != new["general"].get("config-at"):
        lines.append(f"CONFIGURATION RELOADED at {new['general'].get('config-at')} (execution times start again)")
    if old["notices"] != new["notices"]:
        lines.extend(f"NOTICE: {x}" for x in new["notices"] if x not in old["notices"])
    before = {(p["name"], n["label"]): n for p in old["pages"] for n in p["nodes"]}
    scope = select(new, page, node)
    for p, nodes in scope:
        for n in nodes:
            o = before.get((p["name"], n["label"]))
            who = f"{p['name']} / {n['label']}"
            if o is None:
                lines.append(f"{who}: new node")
                continue
            what = []
            if n["executed"] != o["executed"]:
                what.append(f"ran {stamp(n['executed'])}")
            for side, key in (("in", "inputs"), ("out", "outputs")):
                for name, port in n[key].items():
                    prev = o[key].get(name, {}).get("value")
                    if prev != port["value"]:
                        what.append(f"{side} {name}: {_short(str(prev), 60)} => {_short(port['value'], 60)}")
            if what:
                lines.append(f"{who}: " + "; ".join(what))
    now = {(p["name"], n["label"]) for p in new["pages"] for n in p["nodes"]}
    lines.extend(f"{pg} / {nd}: node gone" for pg, nd in before if (pg, nd) not in now)
    return lines


# ------------------------------------------------------------------ comparison with a project
def _norm(v: str | None) -> str:
    v = (v or "").strip()
    if v.lower() in ("true", "false", "null"):
        return v.lower()
    try:
        return repr(float(v))
    except ValueError:
        return v.replace("\r\n", "\n")


def _listing(c: Counter, limit: int = 12) -> str:
    items = [(k if n == 1 else f"{k} (x{n})") for k, n in c.items()]
    return "; ".join(items[:limit]) + (f"; ... {len(items) - limit} more" if len(items) > limit else "")


def _compare_page(lp: dict, pp) -> list[str]:
    out = []
    pnodes = list(pp.nodes.values())
    want = Counter(f"{n.name.strip()} [{n.type.rsplit('.', 1)[-1]} {n.version}]" for n in pnodes)
    have = Counter(f"{n['name']} [{n['type'].rsplit('.', 1)[-1]} {n['version']}]" for n in lp["nodes"])
    if want - have:
        out.append(f"nodes only in project: {_listing(want - have)}")
    if have - want:
        out.append(f"nodes only on X1: {_listing(have - want)}")
    name = {n.id: n.name.strip() for n in pnodes}
    wc = Counter(f"{name.get(s, s)}.{sp} -> {name.get(d, d)}.{dp}" for s, sp, d, dp in effective_connections(pp))
    hc = Counter(f"{n['name']}.{port} -> {t}.{tp}" for n in lp["nodes"] for port, v in n["outputs"].items() for t, tp in v["links"])
    if wc - hc:
        out.append(f"connections only in project: {_listing(wc - hc)}")
    if hc - wc:
        out.append(f"connections only on X1: {_listing(hc - wc)}")
    # fixed values of unwired inputs; only for node names that are unique on both sides
    single = Counter(n.name.strip() for n in pnodes)
    by_name = {n["name"]: n for n in lp["nodes"] if n["label"] == n["name"]}
    for n in pnodes:
        ln = by_name.get(n.name.strip()) if single[n.name.strip()] == 1 else None
        if ln is None:
            continue
        for port in n.inputs:
            shown = ln["inputs"].get(port.name)
            if shown is None or shown["links"] or port.datapoint_path or port.value is None or shown["value"] == "***":
                continue
            if _norm(mask(port.value)) != _norm(shown["value"]):
                out.append(f"value differs: {n.name.strip()}.{port.name} project={_short(mask(port.value), 60)!r} X1={_short(shown['value'], 60)!r}")
    return out


def compare(live: dict, prj, page: str | None = None) -> str:
    """Differences between what the engine has loaded and the pages of a project that should run."""
    active = {p.name.strip(): p for p in prj.pages.values() if p.active}
    on_x1 = {p["name"]: p for p in live["pages"]}
    lines = [general_text(live),
             f"Project: {len(active)} running pages, {sum(len(p.nodes) for p in active.values())} nodes"]
    names = sorted(set(active) | set(on_x1))
    if page:
        k = page.strip().lower()
        names = [n for n in names if n.lower() == k] or [n for n in names if k in n.lower()]
        if not names:
            raise ValueError(f"Page '{page}' is neither on the X1 nor a running page of the project.")
    if len(on_x1) != len(live["pages"]) or len(active) != sum(1 for p in prj.pages.values() if p.active):
        lines.append("WARNING: page names are not unique, the comparison by name is incomplete.")
    bad = 0
    for n in names:
        if n not in on_x1:
            issues = ["not loaded on the X1"]
        elif n not in active:
            issues = ["loaded on the X1 but not a running page of the project"]
        else:
            issues = _compare_page(on_x1[n], active[n])
        if issues:
            bad += 1
            lines.append(f"== {n}")
            lines.extend("  " + i for i in issues)
    lines.append(f"{len(names) - bad} of {len(names)} compared page(s) match (node names, types, versions, "
                 "connections including converters, fixed input values). Not compared: parameters, data point bindings, positions.")
    lines.extend(f"NOTICE: {x}" for x in live["notices"])
    return "\n".join(lines)
