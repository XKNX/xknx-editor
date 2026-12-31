"""Upload an edited project to a Gira X1.

STATUS: experimental. See Upload_Analyse.md for the analysis this is based on.

What this module does
---------------------
1. Takes an X1 export ZIP (``GET .../configuration/operations/export``) in which logic pages were edited
   (for example by the edit module), plus optionally the untouched original export.
2. Rebuilds the runtime files the X1 logic engine reads: one JSON graph file per connected part of every logic page
   that is assigned to the device, and the device's table of contents ("roots" file) listing those graphs with a
   SHA-1 hash. GPA computes these files on the PC during commissioning; the X1 does not.
3. Checks itself first: rebuilding the *unchanged* original export must reproduce every graph file and the table of
   contents byte for byte. If it does not, the format differs from what this code understands and nothing is built.
4. Describes the HTTP request GPA would send (URL, method, headers with the credential redacted, body size and hash)
   and can write the payload ZIP to a local file for inspection.

What this module does NOT do
----------------------------
* It does not send anything on its own. ``send_import`` needs the confirmation phrase, is used only by the
  interactive script ``x1_upload.py`` and is deliberately not offered as an MCP tool.
* It never sets ``appDataReset=true`` (that query flag makes the device wipe application data).
* It does not run GPA's other commissioning steps (GDS device configuration, device settings upload, project backup
  to ``/projectsafe``, post-commissioning merge). They are described in Upload_Analyse.md.
* It does not read users, passwords, keys or rights. Archive entries other than the logic runtime files are passed
  through unchanged, without being parsed.

Everything that the analysis could not settle raises ``NotImplementedError`` instead of guessing.
"""
from __future__ import annotations

import base64
import hashlib
import io
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from . import values as port_values
from .config import export_login, opener
from .edit import new_datapoint, zip_entry

# send_import refuses without exactly this text; x1_upload.py makes the user type it.
CONFIRM_PHRASE = "HOCHLADEN"

NS = "{http://service.schema.gira.de/configuration}"
EMPTY_GUID = "00000000-0000-0000-0000-000000000000"
IMPORT_PATH = "/configuration/operations/import"
EXPORT_PATH = "/configuration/operations/export"
GUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"

# Port types whose stored values are written as "TRUE"/"FALSE" in the page XML but as "True"/"False" in the graph.
_BOOLEAN_PORT_TYPES = {"BINARY", "BOOL"}

# Data point type names -> logic port type (verified against all data point bindings in the reference export).
_DP_TYPES = {
    "Binary": "BINARY", "Float": "FLOAT", "Integer": "INTEGER", "Byte": "BYTE", "Word": "WORD", "DWord": "DWORD",
    "QWord": "QWORD", "Int64": "INT64", "String": "STRING", "Date": "DATE", "Time": "TIME", "DateTime": "DATETIME",
    "TimeSpan": "TIMESPAN", "Bool": "BOOL", "Switch": "SWITCH", "UpDown": "UPDOWN", "Percent": "PERCENT",
    "Temperature": "TEMPERATURE",
}
_VALUE_TYPES = {k: v for k, v in _DP_TYPES.items()
                if k not in ("Bool", "Switch", "UpDown", "Percent", "Temperature")}
# GPA converts min/max of these types through the PC's local time zone; not reproducible here.
_DP_TYPES_NOT_DERIVABLE = {"DATE", "TIME", "DATETIME"}


class UploadError(RuntimeError):
    pass


# ----------------------------------------------------------------------------------------------- JSON encoding
def _js_string(s: str) -> str:
    """String encoding of the .NET JavaScriptSerializer as observed in the X1 graph files.

    Verified: '"', '\\', '<', '>', '&' and non-ASCII (written raw as UTF-8). Assumed: the apostrophe is written as
    \\u0027 and control characters as short escapes / \\uXXXX (no example in the reference export).
    """
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch in "<>&'":
            out.append("\\u%04x" % o)
        elif ch == "\b":
            out.append("\\b")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\f":
            out.append("\\f")
        elif ch == "\r":
            out.append("\\r")
        elif o < 0x20:
            out.append("\\u%04x" % o)
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def to_json(value) -> str:
    """Compact JSON with insertion-ordered keys and JavaScriptSerializer string escaping."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return _js_string(value)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(to_json(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(_js_string(str(k)) + ":" + to_json(v) for k, v in value.items()) + "}"
    raise NotImplementedError(f"cannot encode {type(value).__name__} like GPA does")


def graph_hash(data: bytes) -> str:
    """Hash stored in the table of contents: Base64(SHA-1(file bytes))."""
    return base64.b64encode(hashlib.sha1(data).digest()).decode("ascii")


# ----------------------------------------------------------------------------------------------- archive access
def _xml(data: bytes) -> ET.Element:
    return ET.fromstring(data.decode("utf-8-sig"))


def _text(el: ET.Element, tag: str, default: str = "") -> str:
    c = el.find(NS + tag)
    return default if c is None or c.text is None else c.text


def _kids(el: ET.Element, tag: str) -> list[ET.Element]:
    c = el.find(NS + tag)
    return [] if c is None else list(c)


def _created_key(el: ET.Element, fallback: str):
    """Sort key for the repository order GPA uses (creation time, compared as a time, not as a string).

    Inferred from the reference export: ordering nodes, connections and pages by Created reproduces all graph files.
    Ties (equal timestamps) never occur there; their order is unknown and refused.
    """
    raw = _text(el, "Created")
    m = re.match(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,7}))?Z$", raw)
    if not m:
        raise NotImplementedError(f"unexpected Created timestamp {raw!r} in {fallback}")
    return m.group(1) + "." + (m.group(2) or "").ljust(7, "0")


def _sorted_by_created(items: list[tuple[str, ET.Element]], what: str) -> list[tuple[str, ET.Element]]:
    keyed = [(_created_key(el, name), name, el) for name, el in items]
    keys = [k for k, _, _ in keyed]
    if len(set(keys)) != len(keys):
        raise NotImplementedError(f"two {what} have the same Created timestamp; GPA's order for ties is unknown")
    keyed.sort(key=lambda t: t[0])
    return [(name, el) for _, name, el in keyed]


class _Stream:
    """A write-only view: without seek/tell, zipfile writes the sizes behind the data."""

    def __init__(self, target: io.BytesIO):
        self.write, self.flush = target.write, target.flush


class Archive:
    """Ordered in-memory copy of an export ZIP. Entries are kept as bytes and are only parsed where needed."""

    def __init__(self, data: bytes):
        self.entries: dict[str, bytes] = {}
        self.infos: dict[str, zipfile.ZipInfo] = {}
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                self.entries[info.filename] = z.read(info)
                self.infos[info.filename] = info
        tops = {n.split("/")[1] for n in self.entries if n.startswith("projects/$") and n.count("/") >= 1}
        roots = {t for t in tops if not t.endswith(".xml")}
        if len(roots) != 1:
            raise UploadError("expected exactly one project in the archive")
        self.project = "projects/" + roots.pop()
        self._logic_app = None

    def to_bytes(self, like: dict[str, zipfile.ZipInfo] | None = None) -> bytes:
        """``like``: entry headers to copy, those of the device's export when building an upload. Written as a
        stream (data descriptors), as the X1 writes its export."""
        like = like or self.infos
        buf = io.BytesIO()
        with zipfile.ZipFile(_Stream(buf), "w", compression=zipfile.ZIP_DEFLATED) as z:
            for name, data in self.entries.items():
                z.writestr(zip_entry(name, like), data)
        return buf.getvalue()

    # -- logic application layout
    def logic_layout(self) -> dict:
        if self._logic_app is not None:
            return self._logic_app
        apps = [n for n in self.entries if re.fullmatch(re.escape(self.project) + rf"/applications/\${GUID}\.xml", n)]
        logic_apps = [n for n in apps if _text(_xml(self.entries[n]), "ApplicationType") == "Logic"]
        if len(logic_apps) != 1:
            raise UploadError("expected exactly one logic application")
        app = logic_apps[0][:-4]
        logics = [n for n in self.entries if re.fullmatch(re.escape(app) + rf"/logic/\${GUID}\.xml", n)]
        if len(logics) != 1:
            raise UploadError("expected exactly one logic entity")
        self._logic_app = {"app": app, "logic": logics[0][:-4]}
        return self._logic_app

    def children(self, parent: str, collection: str) -> list[str]:
        rx = re.compile(re.escape(parent) + "/" + collection + rf"/\${GUID}\.(xml|bin)")
        return [n for n in self.entries if rx.fullmatch(n)]


@dataclass
class DeviceTile:
    entry: str
    device_id: str
    toc_id: str


def _device_tiles(arc: Archive) -> list[DeviceTile]:
    tiles = []
    for n in arc.children(arc.logic_layout()["logic"], "devicetiles"):
        el = _xml(arc.entries[n])
        tiles.append(DeviceTile(n, _text(el, "DeviceId").lower(), _text(el, "TableOfContents").lower()))
    return tiles


def _assembly_zips(arc: Archive) -> dict[str, dict]:
    """File containers (node libraries) keyed by container id -> {Id: 'Name-Version', Uri: 'filecontainers/$id'}."""
    app = arc.logic_layout()["app"]
    out = {}
    for n in arc.children(app, "filecontainers"):
        if not n.endswith(".xml"):
            continue
        el = _xml(arc.entries[n])
        cid = _text(el, "EntityId").lower()
        out[cid] = {"Id": _text(el, "FileName") + "-" + _text(el, "FileVersion"),
                    "Uri": "filecontainers/$" + cid}
    return out


def _roots_entry(arc: Archive, toc_id: str) -> str:
    return arc.logic_layout()["app"] + "/roots/$" + toc_id + ".bin"


def _read_toc(arc: Archive, toc_id: str) -> dict:
    import json
    name = _roots_entry(arc, toc_id)
    if name not in arc.entries:
        raise NotImplementedError("table of contents file missing; creating a first one is not implemented")
    return json.loads(arc.entries[name].decode("utf-8-sig"))


# ----------------------------------------------------------------------------------------------- data points
class DataPointResolver:
    """Turns a data point reference of a node input into the object GPA writes into the graph.

    Preferred source: the same data point as already serialized in a graph of the reference export (byte-exact).
    Fallback: derived from the data point XML (rules verified on 282 of 294 bindings of the reference export; the
    12 others were DateTime types, which are refused here).
    """

    def __init__(self):
        self.known: dict[str, dict] = {}
        self.derived: list[str] = []

    def learn_from(self, arc: Archive) -> None:
        import json
        try:
            app = arc.logic_layout()["app"]
        except UploadError:
            return
        graph_nodes = {}
        for tile in _device_tiles(arc):
            if tile.toc_id == EMPTY_GUID or _roots_entry(arc, tile.toc_id) not in arc.entries:
                continue
            for g in _read_toc(arc, tile.toc_id).get("Graphs", []):
                data = arc.entries.get(app + "/" + g["Uri"] + ".bin")
                if data is None:
                    continue
                for page in json.loads(data.decode("utf-8-sig")):
                    for node in page.get("Nodes", []):
                        graph_nodes[node["Id"]] = node
        for name, data in arc.entries.items():
            if "/logicnodes/$" not in name:
                continue
            el = _xml(data)
            node = graph_nodes.get(_text(el, "EntityId"))
            if node is None:
                continue
            for p in _kids(el, "Inputs"):
                if p.get("Type") == "datapoint" and p.get("EntityId") and p.get("Name") in node["Config"]:
                    self.known.setdefault(p.get("EntityId"), node["Config"][p.get("Name")])

    def resolve(self, arc: Archive, entity_path: str) -> dict:
        if entity_path in self.known:
            return self.known[entity_path]
        value = self._derive(arc, entity_path)
        self.derived.append(entity_path)
        return value

    @staticmethod
    def _derive(arc: Archive, entity_path: str) -> dict:
        m = re.fullmatch(rf"(/projectparts/\${GUID})(/devices/\${GUID})(/subdevices/\${GUID})(/channels/\${GUID})"
                         rf"/(knxdatapoints|devicedatapoints|internaldatapoints)/\${GUID}", entity_path)
        if not m:
            raise NotImplementedError(f"data point address scheme for {entity_path!r} not reproduced")
        base = arc.project
        dev = base + m.group(1) + m.group(2)
        sub = dev + m.group(3)
        chan = sub + m.group(4)
        dp_name = base + entity_path + ".xml"
        for n in (dev + ".xml", sub + ".xml", chan + ".xml", dp_name):
            if n not in arc.entries:
                raise UploadError(f"referenced data point or parent missing: {n}")
        dp = _xml(arc.entries[dp_name])
        dpt = _text(dp, "DataPointTypeUrn").rsplit(".", 1)[-1]
        vt = _text(dp, "ValueTypeUrn").rsplit(".", 1)[-1]
        port_type = _DP_TYPES.get(dpt) or _VALUE_TYPES.get(vt)
        if port_type is None:
            raise NotImplementedError(f"unknown data point type {dpt}/{vt}")
        if port_type in _DP_TYPES_NOT_DERIVABLE:
            raise NotImplementedError(f"{port_type} data points are only supported if already used by a graph")
        names = [_text(_xml(arc.entries[n]), "LogicalName") for n in (dev + ".xml", sub + ".xml", chan + ".xml")]
        address = "urn:gds:dp:" + names[0] + "." + names[1] + ":" + names[2] + ":" + _text(dp, "LogicalName")
        access = ((1 if _text(dp, "EventOperation") == "true" else 0)
                  | (2 if _text(dp, "ReadOperation") == "true" else 0)
                  | (4 if _text(dp, "WriteOperation") == "true" else 0))
        meta = {}
        for key, src in (("MinValue", "Min"), ("MaxValue", "Max"), ("MaxLength", "MaxLen"), ("Unit", "Unit"),
                         ("Resolution", "Resolution"), ("Format", "Format")):
            v = _text(dp, src)
            if src in ("Min", "Max") and v in ("true", "false"):
                v = v.capitalize()
            if v:
                meta[key] = v
        meta["ReadOnStart"] = "false"
        return {"PortType": port_type, "Address": address, "AccessType": access, "Metadata": meta}


# ----------------------------------------------------------------------------------------------- graph building
@dataclass
class _Node:
    id: str
    el: ET.Element
    inputs: list[str]
    outputs: list[str]
    description: dict


def _node_description(arc: Archive, el: ET.Element, containers: dict, dps: DataPointResolver) -> dict:
    config = {}
    for p in _kids(el, "Inputs"):
        name = p.get("Name")
        if len(p):
            raise NotImplementedError(f"structured input {name!r} (nested values) not supported")
        if p.get("Type") == "datapoint":
            config[name] = dps.resolve(arc, p.get("EntityId")) if p.get("EntityId") else None
        elif p.get("Type"):
            raise NotImplementedError(f"input link type {p.get('Type')!r} not supported")
        elif p.get("IsNull") == "TRUE":
            config[name] = None
        else:
            v = p.get("Value")
            port_type = (p.get("EffectivePortType") or "").upper()
            if v is not None and port_type in port_values.STRUCTURED:
                try:
                    port_values.normalise(port_type, v)
                except ValueError as err:
                    raise UploadError(f"node {_text(el, 'EntityId')}, parameter {name!r}: {err}") from None
            if p.get("EffectivePortType") in _BOOLEAN_PORT_TYPES and v in ("TRUE", "FALSE"):
                v = "True" if v == "TRUE" else "False"
            config[name] = v
    cid = _text(el, "FileContainerId").lower()
    if cid not in containers:
        raise NotImplementedError("node refers to an unknown node library container (GPA would try to repair this)")
    return {"Type": _text(el, "Type"), "Version": _text(el, "Version"), "FileId": cid, "Config": config,
            "Id": _text(el, "EntityId")}


def _page_connections(arc: Archive, page: str, nodes: dict[str, _Node]) -> list[tuple[tuple, tuple]]:
    items = [(n, _xml(arc.entries[n])) for n in arc.children(page, "logicconnections")]
    conns = []
    for name, el in _sorted_by_created(items, "connections"):
        src, dst = _text(el, "From"), _text(el, "To")
        if src not in nodes or dst not in nodes:
            raise UploadError(f"connection {name} refers to a node that does not exist")
        conns.append(((src, _text(el, "FromName")), (dst, _text(el, "ToName"))))
    # Converter nodes (small blocks attached to an output) are chained by implicit connections.
    order = list(nodes.values())
    for node in order:
        el = node.el
        if _text(el, "IsConverter") != "True":
            continue
        prev = nodes.get(_text(el, "PreviousNode"))
        parent = nodes.get(_text(el, "ParentNode"))
        port = _text(el, "PortName")
        if prev is None or parent is None or not node.inputs:
            raise UploadError(f"converter {node.id} has an incomplete chain")
        if _text(prev.el, "IsConverter") == "True":
            prev_out = prev.outputs[0]
        elif port in prev.outputs:
            prev_out = port
        else:
            raise UploadError(f"converter {node.id}: port {port!r} not found on its predecessor")
        conns.append(((prev.id, prev_out), (node.id, node.inputs[0])))
        if not _text(el, "NextNode"):
            firsts = [x for x in order if _text(x.el, "ParentNode") == parent.id
                      and _text(x.el, "PreviousNode") == _text(x.el, "ParentNode") and _text(x.el, "PortName") == port]
            if not firsts or port not in parent.outputs:
                raise UploadError(f"converter chain of {parent.id} is inconsistent")
            first = firsts[0]
            for c in [c for c in conns if c[0] == (parent.id, port) and c[1][0] != first.id]:
                conns.remove(c)
                conns.append(((node.id, node.outputs[0]), c[1]))
    return conns


def _split(keys: list[str], conns: list) -> list[list[str]]:
    """Connected parts of a page, each in the reverse post-order of a depth-first search (a topological order)."""
    edges = [(a[0], b[0]) for a, b in conns]
    if any(s == t for s, t in edges):
        raise UploadError("graph contains a cycle (self connection)")
    colour = {k: 0 for k in keys}
    parts = []

    def visit_undirected(u, acc):
        stack = [(u, iter([t if u != t else s for s, t in edges if u in (s, t)]))]
        while stack:
            v, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                colour[v] = 2
                acc.append(v)
                stack.pop()
                continue
            colour[v] = 1
            if colour[nxt] == 0:
                stack.append((nxt, iter([t if nxt != t else s for s, t in edges if nxt in (s, t)])))

    for k in keys:
        if colour[k] == 0:
            acc = []
            visit_undirected(k, acc)
            parts.append(acc)

    result = []
    for k in keys:
        colour[k] = 0
    for part in parts:
        targets = {t for _, t in edges}
        if part and all(v in targets for v in part):
            raise UploadError("graph contains a cycle")
        ordered, on_path = [], set()

        def visit_directed(u):
            stack = [(u, iter([t for s, t in edges if s == u]))]
            on_path.add(u)
            while stack:
                v, it = stack[-1]
                nxt = next(it, None)
                if nxt is None:
                    colour[v] = 2
                    ordered.append(v)
                    on_path.discard(v)
                    stack.pop()
                    continue
                colour[v] = 1
                if colour[nxt] == 0:
                    on_path.add(nxt)
                    stack.append((nxt, iter([t for s, t in edges if s == nxt])))
                elif nxt in on_path:
                    raise UploadError("graph contains a cycle")

        for v in part:
            if colour[v] == 0:
                visit_directed(v)
        ordered.reverse()
        result.append(ordered)
    return result


@dataclass
class GraphFile:
    page_id: str
    page_name: str
    is_active: bool
    data: bytes
    hash: str
    assembly_ids: list[str]  # container ids in order of use


def build_graphs(arc: Archive, device_id: str, dps: DataPointResolver) -> list[GraphFile]:
    """All graph files for the pages assigned to ``device_id``, in GPA's order."""
    containers = _assembly_zips(arc)
    logic = arc.logic_layout()["logic"]
    pages = [(n, _xml(arc.entries[n])) for n in arc.children(logic, "logicpages") if n.endswith(".xml")]
    pages = [(n, el) for n, el in pages if _text(el, "DeviceId").lower() == device_id]
    out: list[GraphFile] = []
    for page_entry, page_el in _sorted_by_created(pages, "logic pages"):
        page = page_entry[:-4]
        items = [(n, _xml(arc.entries[n])) for n in arc.children(page, "logicnodes")]
        nodes: dict[str, _Node] = {}
        for _, el in _sorted_by_created(items, "nodes"):
            nid = _text(el, "EntityId")
            nodes[nid] = _Node(nid, el, [p.get("Name") for p in _kids(el, "Inputs")],
                               [p.get("Name") for p in _kids(el, "Outputs")],
                               _node_description(arc, el, containers, dps))
        conns = _page_connections(arc, page, nodes)
        for part in _split(list(nodes), conns):
            index = {nid: i for i, nid in enumerate(part)}
            part_conns = [c for c in conns if c[0][0] in index or c[1][0] in index]
            used = [nodes[nid].description["FileId"] for nid in part]
            node_list = []
            for nid in part:
                d = dict(nodes[nid].description)
                d["FileId"] = containers[d["FileId"]]["Id"]
                node_list.append(d)
            doc = [{"PageName": _text(page_el, "EntityName"), "PageId": _text(page_el, "EntityId"),
                    "Nodes": node_list,
                    "Connections": [{"SrcNode": str(index[a[0]]), "SrcPort": a[1],
                                     "TgtNode": str(index[b[0]]), "TgtPort": b[1]} for a, b in part_conns]}]
            data = to_json(doc).encode("utf-8")
            out.append(GraphFile(_text(page_el, "EntityId"), _text(page_el, "EntityName"),
                                 _text(page_el, "IsActive") == "True", data, graph_hash(data), used))
    return out


def _toc_bytes(arc: Archive, version: str, graphs: list[GraphFile], uris: dict[str, str]) -> bytes:
    containers = _assembly_zips(arc)
    seen, zips = set(), []
    for g in graphs:
        for cid in g.assembly_ids:
            if cid not in seen:
                seen.add(cid)
                zips.append({"AppDomains": [0], "Id": containers[cid]["Id"], "Uri": containers[cid]["Uri"]})
    toc = {"AssemblyZips": zips,
           "Graphs": [{"AppDomain": 0, "Hash": g.hash, "IsActive": g.is_active, "Uri": uris[g.hash]} for g in graphs],
           "Version": version}
    return to_json(toc).encode("utf-8")


@dataclass
class RegenerationReport:
    device_id: str
    graphs_total: int = 0
    graphs_unchanged: int = 0
    graph_files_added: list[str] = field(default_factory=list)
    graph_files_removed: list[str] = field(default_factory=list)
    toc_changed: bool = False
    derived_datapoints: int = 0


def regenerate(arc: Archive, dps: DataPointResolver, new_id=lambda: str(uuid.uuid4())) -> list[RegenerationReport]:
    """Rebuild graph files and table of contents in ``arc`` (in place), the way GPA does before commissioning."""
    reports = []
    app = arc.logic_layout()["app"]
    for tile in _device_tiles(arc):
        if tile.device_id == EMPTY_GUID:
            continue  # the "drafts" tile: its pages are never commissioned
        if tile.toc_id == EMPTY_GUID:
            raise NotImplementedError("device tile without table of contents (first commissioning) not supported")
        old_toc = _read_toc(arc, tile.toc_id)
        rep = RegenerationReport(tile.device_id)
        derived_before = len(dps.derived)
        graphs = build_graphs(arc, tile.device_id, dps)
        known: dict[str, str] = {}
        for g in old_toc.get("Graphs", []):
            known.setdefault(g["Hash"], g["Uri"])
        uris: dict[str, str] = {}
        for g in graphs:
            if g.hash in uris:
                continue
            if g.hash in known:
                uris[g.hash] = known[g.hash]
                rep.graphs_unchanged += 1
            else:
                uri = "files/$" + new_id()
                uris[g.hash] = uri
                arc.entries[app + "/" + uri + ".bin"] = g.data
                rep.graph_files_added.append(uri)
        for h, uri in known.items():
            if h not in uris:
                arc.entries.pop(app + "/" + uri + ".bin", None)
                rep.graph_files_removed.append(uri)
        toc = _toc_bytes(arc, old_toc.get("Version", "1.0.0"), graphs, uris)
        name = _roots_entry(arc, tile.toc_id)
        rep.toc_changed = arc.entries.get(name) != toc
        arc.entries[name] = toc
        rep.graphs_total = len(graphs)
        rep.derived_datapoints = len(dps.derived) - derived_before
        reports.append(rep)
    return reports


def self_check(original_export: bytes) -> list[RegenerationReport]:
    """Rebuild the untouched export and require byte-identical graph files and table of contents."""
    arc = Archive(original_export)
    before = dict(arc.entries)
    dps = DataPointResolver()
    dps.learn_from(arc)
    def no_new_files() -> str:
        raise UploadError("self-check failed: a graph of the unchanged export was not reproduced byte for byte")

    reports = regenerate(arc, dps, new_id=no_new_files)
    if arc.entries != before:
        changed = sorted(n for n in set(before) | set(arc.entries) if before.get(n) != arc.entries.get(n))
        raise UploadError(f"self-check failed: {len(changed)} entries differ after rebuilding the unchanged export")
    return reports


# ----------------------------------------------------------------------------------------------- request plan
@dataclass
class UploadPlan:
    method: str
    url: str
    headers: dict
    body_size: int
    body_sha256: str
    reports: list[RegenerationReport]
    changed_entries: list[str]
    warnings: list[str]
    outside_logic: list[str] = field(default_factory=list)
    payload: bytes = field(repr=False, default=b"")

    def summary(self) -> dict:
        return {
            "dry_run": True,
            "request": {"method": self.method, "url": self.url, "headers": self.headers,
                        "body_size": self.body_size, "body_sha256": self.body_sha256},
            "logic": [r.__dict__ for r in self.reports],
            "changed_entries": self.changed_entries,
            "warnings": self.warnings,
            "outside_logic": self.outside_logic,
        }


def import_url(host: str, auto_backup: bool = False) -> str:
    """URL GPA builds for the project upload (``appDataReset`` is deliberately not offered)."""
    if not re.fullmatch(r"[A-Za-z0-9.\-]+|\[[0-9A-Fa-f:]+\]", host or ""):
        raise UploadError("invalid host")
    url = f"https://{host}:4433/service{IMPORT_PATH}"
    return url + ("?autoBackupAfterCommissioning=true" if auto_backup else "")


def build_upload_plan(edited_export: bytes, original_export: bytes, host: str = "x1.invalid") -> UploadPlan:
    """Dry run: build the payload and describe the request. Nothing is sent and nothing is written to disk."""
    self_check(original_export)
    arc = Archive(edited_export)
    base = Archive(original_export)
    if arc.project != base.project:
        raise UploadError("edited archive belongs to a different project than the original export")
    dps = DataPointResolver()
    # Only from the untouched export: in the edited one a node may already point to another data point than its graph.
    dps.learn_from(base)
    reports = regenerate(arc, dps)
    payload = arc.to_bytes(like=base.infos)
    changed = sorted(n for n in set(base.entries) | set(arc.entries) if base.entries.get(n) != arc.entries.get(n))
    warnings = []
    logic_prefix = base.logic_layout()["logic"] + "/"
    outside = [n for n in changed if not n.startswith(logic_prefix)
               and not n.startswith(base.logic_layout()["app"] + "/files/")
               and not n.startswith(base.logic_layout()["app"] + "/roots/")]
    # new KNX data points for known group addresses may go along; each one is named to the person who approves
    added = {n: d for n in outside if (d := new_datapoint(base.entries, arc.entries, n))}
    warnings += [f"new KNX data point {d}" for d in added.values()]
    outside = [n for n in outside if n not in added]
    if outside:
        warnings.append(f"{len(outside)} changed entries lie outside the logic pages and runtime files; "
                        "they would be uploaded too (review them)")
    if any(r.derived_datapoints for r in reports):
        warnings.append("some data point bindings were derived from the data point XML instead of being copied "
                        "from an existing graph (rule verified, but not byte-checked for these)")
    if not changed:
        warnings.append("payload is identical to the original export (nothing to upload)")
    if changed and not any(r.toc_changed for r in reports):
        warnings.append("no runtime graph changed: the edit only touches pages that do not run on the device "
                        "(parked pages) or properties the device does not use (names, positions)")
    return UploadPlan("POST", import_url(host), {"Authorization": "Basic <redacted>",
                                                 "Content-Type": "application/octet-stream"},
                      len(payload), hashlib.sha256(payload).hexdigest(), reports, changed, warnings, outside,
                      payload)


def send_import(url: str, payload: bytes, user: str, password: str, confirmation: str) -> tuple[int, str]:
    """POST the project ZIP the way GPA does (DownloadOperation). Returns (HTTP status, response text).

    No redirects, no proxy, no retry: the credential goes to the given host once. The X1 certificate is self-signed.
    A connection error raises OSError; the state of the device is unknown then.
    """
    if confirmation != CONFIRM_PHRASE:
        raise PermissionError("upload not confirmed")
    if "appdatareset" in url.lower():
        raise UploadError("appDataReset is never sent")
    if not zipfile.is_zipfile(io.BytesIO(payload)):
        raise UploadError("payload is not a ZIP archive")

    parts = urllib.parse.urlsplit(url)
    pin = export_login(parts.hostname)[3]
    if parts.scheme == "https" and not pin:
        raise UploadError("no certificate fingerprint for this host (cert_sha256 / X1_CERT_SHA256); "
                          "run 'python x1_logic.py --setup'")
    send_opener = opener(pin)
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode()
    request = urllib.request.Request(url, data=payload, method="POST", headers={
        "Authorization": "Basic " + token, "Content-Type": "application/octet-stream"})
    try:
        with send_opener.open(request, timeout=900) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
