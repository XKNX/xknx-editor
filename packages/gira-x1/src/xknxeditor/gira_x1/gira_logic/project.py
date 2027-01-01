"""Model of a Gira Project Assistant project (.gpa / X1 export ZIP).

Only logic-related data and the data points the logic refers to are parsed.
Users, passwords and rights are never read.
"""
from __future__ import annotations

import copy
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

NS = "{http://service.schema.gira.de/configuration}"

_PAGE_RE = re.compile(
    r"^projects/\$([^/]+)/applications/\$([^/]+)/logic/\$([^/]+)/logicpages/\$([0-9a-f-]{36})\.xml$"
)
_NODE_RE = re.compile(r"/logicpages/\$([0-9a-f-]{36})/logicnodes/\$([0-9a-f-]{36})\.xml$")
_CONN_RE = re.compile(r"/logicpages/\$([0-9a-f-]{36})/logicconnections/\$([0-9a-f-]{36})\.xml$")
_FC_RE = re.compile(r"/filecontainers/\$([0-9a-f-]{36})\.xml$")


def _t(el: ET.Element | None, tag: str, default: str = "") -> str:
    if el is None:
        return default
    c = el.find(NS + tag)
    return (c.text or "").strip() if c is not None and c.text is not None else default


def ga_to_text(value: str) -> str:
    """KNX group address stored as 16 bit integer -> 'main/middle/sub'."""
    try:
        v = int(value)
    except (TypeError, ValueError):
        return ""
    if v <= 0:  # 0 / empty = "no group address" (internal data points store 0)
        return ""
    return f"{(v >> 11) & 0x1F}/{(v >> 8) & 0x7}/{v & 0xFF}"


@dataclass
class Port:
    name: str
    is_input: bool
    port_type: str = ""
    visible: bool = True
    connected: bool = False
    is_null: bool = False
    value: str | None = None
    datapoint_path: str | None = None  # only for Type="datapoint" parameters
    wireable: bool = False  # IsInput="True": can be fed by a connection (otherwise a fixed parameter)
    minimal_type: str = ""  # MinimalPortType: what GPA checks connections against


@dataclass
class Node:
    id: str
    page_id: str
    type: str
    name: str
    version: str
    file_container_id: str
    x: float
    y: float
    inputs: list[Port] = field(default_factory=list)
    outputs: list[Port] = field(default_factory=list)
    # converter blocks (inverter, send-by-change, type converter) hang on an output without any connection entity
    is_converter: bool = False
    previous_node: str = ""
    next_node: str = ""
    parent_node: str = ""
    port_name: str = ""

    @property
    def datapoint(self) -> Port | None:
        return next((p for p in self.inputs if p.datapoint_path), None)

    def port(self, name: str, is_input: bool) -> Port | None:
        return next((p for p in (self.inputs if is_input else self.outputs) if p.name == name), None)


@dataclass
class Connection:
    id: str
    page_id: str
    src: str
    dst: str
    src_port: str
    dst_port: str


@dataclass
class Page:
    id: str
    name: str
    active: bool
    device_id: str
    smart_index: str
    tags: str
    nodes: dict[str, Node] = field(default_factory=dict)
    connections: list[Connection] = field(default_factory=list)
    is_flag_active: bool = True  # raw IsActive flag of the page
    # connections as stored; 'connections' additionally resolves the converter blocks (see expand_converters)
    stored_connections: list[Connection] = field(default_factory=list)

    @property
    def assigned(self) -> bool:
        """GPA only compiles/transfers pages whose DeviceId is a real device (all-zero GUID = parked, unassigned)."""
        return bool(self.device_id) and self.device_id.strip("0-") != ""

    @property
    def state(self) -> str:
        if not self.assigned:
            return "UNASSIGNED"  # parked in GPA's 'no device' area, never sent to the X1
        return "active" if self.is_flag_active else "INACTIVE"


@dataclass
class DataPoint:
    path: str
    kind: str  # knxdatapoints | internaldatapoints | devicedatapoints | other
    name: str
    value_type: str = ""
    dp_type: str = ""  # last part of DataPointTypeUrn (Byte, Percent, Temperature, ...)
    dpt: str = ""
    read: bool | None = None
    write: bool | None = None
    event: bool | None = None
    read_ga: str = ""
    write_ga: str = ""
    device: str = ""
    enabled: bool | None = None
    listener_gas: list[str] = field(default_factory=list)

    @property
    def group_addresses(self) -> list[str]:
        """All KNX group addresses this data point is tied to (write, read, listeners), without duplicates."""
        seen: list[str] = []
        for g in [self.write_ga, self.read_ga, *self.listener_gas]:
            if g and g not in seen:
                seen.append(g)
        return seen


def expand_converters(page) -> list[Connection]:
    """Stored connections plus converter chains, as the engine runs them.

    Converter blocks (inverter, send-by-change, type converter) hang on an output without any connection entity.
    Same rule as GPA when it builds the graph: each converter is fed by its predecessor, and the last converter of a
    chain takes over all other connections of the parent's output. Synthetic connections have ids 'conv:<node>'.
    """
    stored = getattr(page, "stored_connections", None)
    conns = list(page.connections if stored is None else stored)
    converters = [n for n in page.nodes.values() if getattr(n, "is_converter", False)]
    for n in converters:
        prev = page.nodes.get(n.previous_node)
        if prev is None or not n.inputs or not prev.outputs:
            continue
        port = prev.outputs[0].name if getattr(prev, "is_converter", False) else n.port_name
        conns.append(Connection(f"conv:{n.id}", getattr(page, "id", ""), prev.id, n.id, port, n.inputs[0].name))
    for n in converters:
        if n.next_node or not n.outputs:
            continue
        first = next((x for x in converters if x.parent_node == n.parent_node and x.previous_node == n.parent_node
                      and x.port_name == n.port_name), None)
        if first is None:
            continue
        for i, c in enumerate(conns):
            if (c.src, c.src_port) == (n.parent_node, n.port_name) and c.dst != first.id:
                conns[i] = copy.copy(c)
                conns[i].src, conns[i].src_port = n.id, n.outputs[0].name
    return conns


def effective_connections(page) -> list[tuple[str, str, str, str]]:
    """(src node, src port, dst node, dst port) as the engine runs them."""
    return [(c.src, c.src_port, c.dst, c.dst_port) for c in expand_converters(page)]


class Project:
    def __init__(self, data: bytes, source: str = "", overlay: dict[str, bytes | None] | None = None):
        self.source = source
        self._zip = zipfile.ZipFile(io.BytesIO(data))
        self._overlay = dict(overlay or {})  # unsaved edits: name -> content, None = deleted
        self._names = set(self._zip.namelist()) | {n for n, c in self._overlay.items() if c is not None}
        self._names -= {n for n, c in self._overlay.items() if c is None}
        self.project_id = ""
        self.project_name = ""
        self.pages: dict[str, Page] = {}
        self.file_containers: dict[str, dict[str, str]] = {}
        self._dp_cache: dict[str, DataPoint | None] = {}
        self._parse()

    # ------------------------------------------------------------------ parsing
    def _xml(self, name: str) -> ET.Element:
        data = self._overlay.get(name)
        return ET.fromstring(data if data is not None else self._zip.read(name))

    def _parse(self) -> None:
        root = next((n for n in self._names if re.fullmatch(r"projects/\$[^/]+\.xml", n)), None)
        if root is None:
            raise ValueError("Not a Gira project archive (no projects/$<id>.xml).")
        self.project_id = root[len("projects/$"):-4]
        el = self._xml(root)
        self.project_name = _t(el, "EntityName") or _t(el, "ProjectName")

        for n in self._names:
            m = _FC_RE.search(n)
            if m and "/filecontainers/" in n:
                e = self._xml(n)
                self.file_containers[m.group(1)] = {
                    "file": _t(e, "FileName"),
                    "version": _t(e, "FileVersion"),
                }

        for n in sorted(self._names):
            m = _PAGE_RE.match(n)
            if m:
                e = self._xml(n)
                pid = m.group(4)
                self.pages[pid] = Page(
                    id=pid,
                    name=_t(e, "LogicPageName") or _t(e, "EntityName"),
                    active=False,  # set below once DeviceId is known
                    device_id=_t(e, "DeviceId"),
                    smart_index=_t(e, "SmartIndex"),
                    tags=_t(e, "Tags"),
                    is_flag_active=_t(e, "IsActive").lower() == "true",
                )
                pg = self.pages[pid]
                # 'active' = really runs on a device: IsActive and assigned (GPA: p.DeviceId == device.Id)
                pg.active = pg.is_flag_active and pg.assigned
        for n in sorted(self._names):
            m = _NODE_RE.search(n)
            if m and m.group(1) in self.pages:
                node = self._parse_node(self._xml(n), m.group(1))
                self.pages[m.group(1)].nodes[node.id] = node
                continue
            m = _CONN_RE.search(n)
            if m and m.group(1) in self.pages:
                e = self._xml(n)
                self.pages[m.group(1)].stored_connections.append(
                    Connection(
                        id=_t(e, "EntityId"),
                        page_id=m.group(1),
                        src=_t(e, "From"),
                        dst=_t(e, "To"),
                        src_port=_t(e, "FromName"),
                        dst_port=_t(e, "ToName"),
                    )
                )
        for page in self.pages.values():
            page.connections = expand_converters(page)

    @staticmethod
    def _parse_ports(el: ET.Element | None, is_input: bool) -> list[Port]:
        ports: list[Port] = []
        if el is None:
            return ports
        for p in el.findall(NS + "Parameter"):
            a = p.attrib
            ports.append(
                Port(
                    name=a.get("Name", ""),
                    is_input=is_input,
                    port_type=a.get("EffectivePortType", ""),
                    visible=a.get("IsVisible", "True").lower() == "true",
                    connected=a.get("IsConnected", "False").lower() == "true",
                    is_null=a.get("IsNull", "FALSE").upper() == "TRUE",
                    value=a.get("Value"),
                    datapoint_path=(a.get("EntityId") if a.get("Type") == "datapoint" else None),
                    wireable=a.get("IsInput", "False").lower() == "true",
                    minimal_type=a.get("MinimalPortType", ""),
                )
            )
        return ports

    def _parse_node(self, e: ET.Element, page_id: str) -> Node:
        loc = e.find(NS + "Location")
        try:
            x, y = float(_t(loc, "X", "0")), float(_t(loc, "Y", "0"))
        except ValueError:
            x = y = 0.0
        return Node(
            id=_t(e, "EntityId"),
            page_id=page_id,
            type=_t(e, "Type"),
            name=_t(e, "NodeName"),
            version=_t(e, "Version"),
            file_container_id=_t(e, "FileContainerId"),
            x=x,
            y=y,
            inputs=self._parse_ports(e.find(NS + "Inputs"), True),
            outputs=self._parse_ports(e.find(NS + "Outputs"), False),
            is_converter=_t(e, "IsConverter").lower() == "true",
            previous_node=_t(e, "PreviousNode"),
            next_node=_t(e, "NextNode"),
            parent_node=_t(e, "ParentNode"),
            port_name=_t(e, "PortName"),
        )

    # -------------------------------------------------------------- data points
    def datapoint(self, path: str | None) -> DataPoint | None:
        """Resolve a data point path as used by logic nodes. None if it does not exist."""
        if not path:
            return None
        if path in self._dp_cache:
            return self._dp_cache[path]
        full = f"projects/${self.project_id}/" + path.lstrip("/") + ".xml"
        dp: DataPoint | None = None
        if full in self._names:
            e = self._xml(full)
            parts = path.strip("/").split("/")
            kind = parts[-2] if len(parts) >= 2 else "other"
            device = ""
            dev_path = "/".join(parts[:4])  # projectparts/$x/devices/$y
            dev_xml = f"projects/${self.project_id}/{dev_path}.xml"
            if len(parts) >= 4 and dev_xml in self._names:
                device = _t(self._xml(dev_xml), "EntityName")

            def b(tag: str) -> bool | None:
                v = _t(e, tag).lower()
                return True if v == "true" else False if v == "false" else None

            dp = DataPoint(
                path=path,
                kind=kind,
                name=_t(e, "EntityName"),
                value_type=_t(e, "ValueTypeUrn").rsplit(".", 1)[-1],
                dp_type=_t(e, "DataPointTypeUrn").rsplit(".", 1)[-1],
                dpt=_t(e, "DataTypeKnxString"),
                read=b("ReadOperation"),
                write=b("WriteOperation"),
                event=b("EventOperation"),
                read_ga=ga_to_text(_t(e, "ReadGroupAddress")),
                write_ga=ga_to_text(_t(e, "WriteGroupAddress")),
                device=device,
                enabled=b("Enabled"),
                listener_gas=[
                    g for g in (ga_to_text((c.text or "").strip())
                                for c in (e.find(NS + "ListenerGroupAddresses") or []))
                    if g
                ],
            )
        self._dp_cache[path] = dp
        return dp

    def search_datapoints(self, query: str, limit: int = 30) -> list[DataPoint]:
        """Search KNX/internal data points by (case-insensitive) name. Device data points are skipped
        unless the query matches nothing else (there are thousands of them)."""
        q = query.lower()
        found: list[DataPoint] = []
        for n in sorted(self._names):
            if "/channels/$" in n and re.search(r"/(knxdatapoints|internaldatapoints)/\$[^/]+\.xml$", n):
                path = "/" + n[len(f"projects/${self.project_id}/"):-4]
                dp = self.datapoint(path)
                if dp and q in dp.name.lower():
                    found.append(dp)
                    if len(found) >= limit:
                        break
        return found

    # ------------------------------------------------------------------ helpers
    def find_page(self, key: str) -> Page | None:
        if key in self.pages:
            return self.pages[key]
        k = key.lower()
        exact = [p for p in self.pages.values() if p.name.lower() == k]
        if exact:
            return exact[0] if len(exact) == 1 else None  # ambiguous: ask for the id
        part = [p for p in self.pages.values() if k in p.name.lower()]
        return part[0] if len(part) == 1 else None

    def library(self, node: Node) -> str:
        fc = self.file_containers.get(node.file_container_id)
        return f"{fc['file']} {fc['version']}" if fc else ""
