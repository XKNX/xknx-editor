"""Human/LLM-readable renderings of logic pages."""
from __future__ import annotations

from collections import defaultdict

from .docs import catalog
from .livepage import mask_value
from .project import Node, Page, Project


def short_type(n: Node) -> str:
    return n.type.rsplit(".", 1)[-1]


def _dp_text(prj: Project, n: Node) -> str:
    port = n.datapoint
    if port is None:
        return ""
    dp = prj.datapoint(port.datapoint_path)
    if dp is None:
        return "  [!! data point MISSING]"
    ops = "".join(c for c, v in (("R", dp.read), ("W", dp.write), ("E", dp.event)) if v)
    gas = []
    if dp.write_ga:
        gas.append(f"write {dp.write_ga}")
    if dp.read_ga:
        gas.append(f"read {dp.read_ga}")
    if dp.listener_gas:
        gas.append("listen " + ",".join(dp.listener_gas))
    extra = " GA " + "; ".join(gas) if gas else ""
    dis = " DISABLED" if dp.enabled is False else ""
    return f"  -> '{dp.name}' ({dp.kind.replace('datapoints', '')}, {dp.dpt or dp.value_type or '?'}{extra}, ops {ops or '-'}{dis})"


def aliases(page: Page) -> dict[str, str]:
    """Stable short aliases n1, n2, ... ordered by position (left to right, top to bottom)."""
    ordered = sorted(page.nodes.values(), key=lambda n: (round(n.x / 50), n.y, n.id))
    return {n.id: f"n{i + 1}" for i, n in enumerate(ordered)}


def describe_page(prj: Project, page: Page) -> str:
    al = aliases(page)
    lines = [
        f"Page '{page.name}'  id={page.id}  {page.state}  "
        f"nodes={len(page.nodes)} connections={len(page.connections)}"
        + (f"  tags={page.tags}" if page.tags else "")
    ]
    lines.append("Nodes (alias type 'name' [library]):")
    for n in sorted(page.nodes.values(), key=lambda n: al[n.id].zfill(4) if False else int(al[n.id][1:])):
        lib = prj.library(n)
        lines.append(f"  {al[n.id]:>4} {short_type(n)} '{n.name}'" + (" (converter on an output)" if n.is_converter else "") + (f" [{lib}]" if lib and not n.type.startswith("LogicModule.") else "") + _dp_text(prj, n))
        wired_in = {c.dst_port for c in page.connections if c.dst == n.id}
        params = [
            f"{p.name}={mask_value(p.name, p.value)}"
            for p in n.inputs
            if not p.datapoint_path and p.value not in (None, "") and p.name not in wired_in
        ]
        if params:
            lines.append("        params: " + ", ".join(params))
    lines.append("Connections (source.port -> target.port):")
    by_target: dict[str, list[str]] = defaultdict(list)
    for c in page.connections:
        if c.src in al and c.dst in al:
            by_target[c.dst].append(f"{al[c.src]}.{c.src_port}")
    for dst in sorted(by_target, key=lambda i: int(al[i][1:])):
        # group by input port
        ports: dict[str, list[str]] = defaultdict(list)
        for c in page.connections:
            if c.dst == dst and c.src in al:
                ports[c.dst_port].append(f"{al[c.src]}.{c.src_port}")
        for port, srcs in ports.items():
            lines.append(f"  {', '.join(srcs)}  ->  {al[dst]}.{port}")
    docs = catalog(prj)
    third = sorted({n.type for n in page.nodes.values() if n.type in docs and docs[n.type].third_party})
    if third:
        lines.append("Third-party building blocks on this page (vendor's short text; node_docs gives the help):")
        for t in third:
            d = docs[t]
            lines.append(f"  {t.rsplit('.', 1)[-1]} ({d.manifest.get('Author', '?')}, {d.manifest.get('Version', '?')}): "
                         f"{d.tooltip('de')[:300] or '-'}")
    return "\n".join(lines)


def mermaid(prj: Project, page: Page) -> str:
    al = aliases(page)
    out = ["flowchart LR"]
    for n in page.nodes.values():
        label = f"{short_type(n)}<br/>{n.name}".replace('"', "'")
        out.append(f'  {al[n.id]}["{label}"]')
    for c in page.connections:
        if c.src in al and c.dst in al:
            out.append(f"  {al[c.src]} -->|{c.src_port}→{c.dst_port}| {al[c.dst]}")
    return "\n".join(out)
