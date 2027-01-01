"""Edit logic pages of a project in memory and write the result to a NEW file.

Only logic pages, nodes and connections are touched, and KNX data points can be added for group addresses the
project already knows or, with a given type, for new ones; every other archive entry is carried over unchanged.
Nothing here talks to the X1.

New nodes are cloned from an existing node of the same type in the same project, so port definitions and
library references are exactly what GPA wrote. A node type that the project does not use yet cannot be added.
"""
from __future__ import annotations

import copy
import hashlib
import io
import re
import uuid
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import dptdefs
from . import values as port_values
from .project import NS, Project, _CONN_RE, _NODE_RE, _PAGE_RE, ga_to_text

ET.register_namespace("conf", NS.strip("{}"))

PARKED = "00000000-0000-0000-0000-000000000000"
_PORT_STEP = 24.0
_KNX_CHANNEL = "de.gira.schema.channels.KnxGaChannel"
_CHANNEL_RE = re.compile(r"/channels/\$[^/]+\.xml$")
_KNX_DP_RE = re.compile(r"/channels/\$[^/]+/knxdatapoints/\$[^/]+\.xml$")
_GA_INFO_RE = re.compile(r"/knxgroupaddressinformations/\$[^/]+\.xml$")
# GPA writes an empty text as <x></x> and a missing value as <x />; these data point fields are always texts
_DP_TEXT_FIELDS = ("Author", "Value", "LastValue", "DefaultValue", "Unit", "Resolution")


class EditError(ValueError):
    pass


_last = datetime.min.replace(tzinfo=timezone.utc)


def _now() -> str:
    """Strictly increasing: the upload needs to know the order in which connections were created."""
    global _last
    _last = max(datetime.now(timezone.utc), _last + timedelta(microseconds=1))
    return _last.strftime("%Y-%m-%dT%H:%M:%S.%f0Z")


def _dump(el: ET.Element) -> bytes:
    return ET.tostring(el, encoding="unicode").replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")


def _set(el: ET.Element, tag: str, value: str) -> None:
    child = el.find(NS + tag)
    if child is None:
        child = ET.SubElement(el, NS + tag)
    child.text = value


def _get(el: ET.Element, tag: str) -> str:
    child = el.find(NS + tag)
    return (child.text or "").strip() if child is not None else ""


def _ga_value(text: object) -> int:
    """'main/middle/sub' -> 16 bit integer as stored in the project (inverse of project.ga_to_text)."""
    m = re.fullmatch(r"\s*([0-9]{1,2})/([0-9])/([0-9]{1,3})\s*", text) if isinstance(text, str) else None
    main, middle, sub = (int(x) for x in m.groups()) if m else (99, 99, 999)
    if main > 31 or middle > 7 or sub > 255 or not (main or middle or sub):
        raise EditError(f"'ga' must be a group address like '1/2/3', got {text!r}")
    return (main << 11) | (middle << 8) | sub


def _logical_name(name: str) -> str:
    """As GPA's NamePropertyValidator.CreateLogicalName: blanks vanish, other characters outside [A-Za-z0-9-] become
    their UTF-16 code in hex (no padding), a leading digit gets the prefix 'l-'."""
    out = "".join(c if re.fullmatch(r"[A-Za-z0-9-]", c) else "" if c == " " else
                  "".join(f"{u:X}" for u in memoryview(c.encode("utf-16-le")).cast("H")) for c in name)
    return "l-" + out if out[:1].isdigit() else out


def _dpt_of(type_urn: str) -> str:
    """'DPST-1-1' -> '1.001'. Like GPA, only the first entry of a list counts. '' if it names no sub type."""
    m = re.fullmatch(r"DPST-([0-9]+)-([0-9]+)", (type_urn.split() or [""])[0])
    return f"{int(m.group(1))}.{int(m.group(2)):03d}" if m else ""


def _takes_dpt(type_urn: str, dpt: str) -> bool:
    """For a listed address WITHOUT a sub type: may it get a data point of type ``dpt``? 'DPT-9' takes any 9.xxx, an
    address with no type at all takes any. False for anything else, a list entry with a sub type included."""
    first = (type_urn.split() or [""])[0]
    if not first:
        return True
    m = re.fullmatch(r"DPT-([0-9]+)", first)
    return bool(m) and int(m.group(1)) == int(dpt.split(".")[0])


def _xml_safe(text: str) -> bool:
    """No control characters, surrogates or U+FFFE/U+FFFF: those do not survive in an XML file."""
    return not re.search("[^\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]", text)


def _uses(dp: ET.Element, value: str) -> bool:
    """Is the group address the send, status or a listening address of this data point?"""
    box = dp.find(NS + "ListenerGroupAddresses")
    return (value in (_get(dp, "ReadGroupAddress"), _get(dp, "WriteGroupAddress"))
            or any((c.text or "").strip() == value for c in (box if box is not None else [])))


def _matches_definition(el: ET.Element, dpt: str) -> bool:
    """Does the data point carry exactly the type settings GPA's type definition gives for ``dpt``?"""
    try:
        return all(_get(el, tag) == text for tag, text in dptdefs.xml_fields(dpt).items())
    except dptdefs.DptError:
        return False


def new_datapoint(base: dict[str, bytes], edited: dict[str, bytes], name: str) -> str | None:
    """For the upload: a description if entry ``name`` is a NEW KNX data point as add_datapoint builds it, for a group
    address no other data point uses. An address the device's project (``base``) lists must match its type there;
    one it does not list is described as new. None for everything else."""
    m = re.fullmatch(r"(.*/channels/\$[^/]+)/knxdatapoints/\$([0-9a-f-]{36})\.xml", name)
    if not m or name in base or name not in edited or m.group(1) + ".xml" not in base:
        return None
    try:
        if _get(ET.fromstring(base[m.group(1) + ".xml"]), "ChannelTypeUrn") != _KNX_CHANNEL:
            return None
        el = ET.fromstring(edited[name])
        value = _get(el, "ReadGroupAddress")
        label, logical, dpt = _get(el, "EntityName"), _get(el, "LogicalName"), _get(el, "DataTypeKnx")
        if (el.tag != NS + "KnxDataPoint" or _get(el, "EntityId") != m.group(2) or not label
                or logical != _logical_name(label) or not value or value != _get(el, "WriteGroupAddress")):
            return None
        infos = [e for e in (ET.fromstring(d) for n, d in base.items() if _GA_INFO_RE.search(n))
                 if _get(e, "GAValue") == value]
        if not dpt or len(infos) > 1:
            return None
        listed_note = ""
        if infos:
            type_urn = _get(infos[0], "TypeUrn")
            if _dpt_of(type_urn) != dpt:
                if _dpt_of(type_urn) or not _takes_dpt(type_urn, dpt):
                    return None
                listed_note = f", the group address list gives no sub type ('{type_urn or 'nothing'}')"
        for tag in ("ListenerGroupAddresses", "InvalidateGroupAddress1", "InvalidateGroupAddress2",
                    "DisplayGroupAddress"):
            box = el.find(NS + tag)
            if box is not None and (len(box) or (box.text or "").strip()):
                return None
        type_fields = ("ValueTypeUrn", "DataPointTypeUrn", "SizeInBit")
        same_type = False
        for other, data in edited.items():
            if other == name or not _KNX_DP_RE.search(other):
                continue
            o = ET.fromstring(data)
            if (_uses(o, value)
                    or _get(o, "EntityName").lower() == label.lower()
                    or _get(o, "LogicalName").lower() == logical.lower()):
                return None
            if other in base and _get(o, "DataTypeKnx") == dpt:
                same_type = same_type or all(_get(o, t) == _get(el, t) for t in type_fields)
        derived_note = ""
        if not same_type:
            if not _matches_definition(el, dpt):
                return None
            derived_note = ", type settings derived from GPA's type definition, not copied from a data point"
    except (ET.ParseError, UnicodeError):
        return None
    note = listed_note + derived_note + ("" if infos else ", NEW group address that is not in the project's list")
    return f"'{label}' (GA {ga_to_text(value)}, {dpt}{note})"


def port_type_of(dp) -> str:
    """Logic port type of a data point, as the upload derives it (data point type first, then value type)."""
    from . import upload
    if dp is None:
        return ""
    return upload._DP_TYPES.get(dp.dp_type) or upload._VALUE_TYPES.get(dp.value_type) or ""


_BINARY_FAMILY = {"BINARY", "BOOL", "SWITCH", "UPDOWN"}


def _sync_ports(el: ET.Element, port_type: str) -> str:
    """Give the value port of a data point node (Output of an event, Input of an action) the data point's type."""
    kind = _get(el, "Type").rsplit(".", 1)[-1]
    if not port_type or kind not in ("DatapointEvent", "DatapointAction"):
        return ""
    side, name = ("Outputs", "Output") if kind == "DatapointEvent" else ("Inputs", "Input")
    p = _param(el, side, name)
    if p is None:
        return ""
    current = p.get("EffectivePortType") or ""
    if current == port_type or (current in _BINARY_FAMILY and port_type in _BINARY_FAMILY):
        return ""
    p.set("EffectivePortType", port_type)
    if "MinimalPortType" in p.attrib:
        p.set("MinimalPortType", port_type)
    return (f" NOTE: the value port changed from {current} to {port_type}"
            + (" and is connected: check the connection" if p.get("IsConnected", "").lower() == "true" else ""))


def _params(node: ET.Element, side: str) -> list[ET.Element]:
    box = node.find(NS + side)
    return [] if box is None else box.findall(NS + "Parameter")


def _param(node: ET.Element, side: str, name: str) -> ET.Element | None:
    return next((p for p in _params(node, side) if p.get("Name") == name), None)


# A saved file remembers which state it was edited from (ZIP comment; never part of an upload payload).
_BASE_MARK = b"gira-mcp-base:"


def fingerprint(data: bytes) -> str:
    """Content hash of a project archive, independent of ZIP metadata."""
    h = hashlib.sha256()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in sorted(n for n in z.namelist() if not n.endswith("/")):
            h.update(name.encode("utf-8") + b"\0" + hashlib.sha256(z.read(name)).digest())
    return h.hexdigest()


def base_fingerprint(data: bytes) -> str | None:
    """Fingerprint of the project an edited file started from, None if it does not say."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        comment = z.comment
    return comment[len(_BASE_MARK):].decode("ascii") if comment.startswith(_BASE_MARK) else None


def zip_entry(name: str, existing: dict[str, zipfile.ZipInfo]) -> zipfile.ZipInfo:
    """Header for an archive entry that looks like the ones around it. The X1 writes Unix entries (mode 0644, owner
    fields); Python's defaults (mode 0600, no owner) must not replace them. A new name copies an entry of its kind."""
    like = existing.get(name)
    suffix = "." + name.rsplit(".", 1)[-1]
    if like is None:
        like = next((i for n, i in existing.items() if n.endswith(suffix) and not n.endswith("/")),
                    next(iter(existing.values()), None))
    if like is None:
        return zipfile.ZipInfo(name, datetime.now().timetuple()[:6])
    info = zipfile.ZipInfo(name, like.date_time if name in existing else datetime.now().timetuple()[:6])
    for attr in ("create_system", "create_version", "extract_version", "external_attr", "internal_attr", "extra"):
        setattr(info, attr, getattr(like, attr))
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


# parameter that switches an optional input on (GPA: CreateRestartAndReinitializeInputs)
_OPTIONAL_INPUTS = {"HasRestart": "Restart", "HasReinitialize": "Reinitialize"}


class LogicEditor:
    def __init__(self, data: bytes, source: str = ""):
        self.data = data
        self.source = source
        self.changes: dict[str, bytes | None] = {}  # archive name -> new content, None = deleted
        self.log: list[str] = []

    # ------------------------------------------------------------------ state
    def project(self) -> Project:
        return Project(self.data, self.source, self.changes)

    def _xml(self, name: str) -> ET.Element:
        if name in self.changes:
            return ET.fromstring(self.changes[name])
        return ET.fromstring(self._prj._zip.read(name))

    def _put(self, name: str, el: ET.Element) -> None:
        _set_if_present(el, "LastModified", _now())
        try:
            data = _dump(el)
            ET.fromstring(data)
        except (ET.ParseError, UnicodeError):
            raise EditError("a name or value contains characters that cannot be stored in the project") from None
        self.changes[name] = data
        self._names.add(name)

    def _drop(self, name: str) -> None:
        self.changes[name] = None
        self._names.discard(name)

    # ------------------------------------------------------------------ lookup
    def _page_files(self) -> dict[str, str]:
        return {m.group(4): n for n in self._names if (m := _PAGE_RE.match(n))}

    def _node_files(self, page_id: str | None = None) -> dict[str, str]:
        return {m.group(2): n for n in self._names
                if (m := _NODE_RE.search(n)) and page_id in (None, m.group(1))}

    def _conn_files(self, page_id: str) -> list[str]:
        return sorted(n for n in self._names if (m := _CONN_RE.search(n)) and m.group(1) == page_id)

    def _page(self, key: str) -> str:
        if not key:
            raise EditError("'page' is required")
        if key in self._refs:
            return self._refs[key]
        files = self._page_files()
        if key in files:
            return key
        names = {pid: _get(self._xml(n), "LogicPageName") for pid, n in files.items()}
        k = key.lower()
        hit = [i for i, n in names.items() if n.lower() == k] or [i for i, n in names.items() if k in n.lower()]
        if len(hit) != 1:
            raise EditError(f"Page '{key}' not found or ambiguous: {sorted(names[i] for i in hit)}")
        return hit[0]

    def _node(self, page_id: str, key: str) -> str:
        files = self._node_files(page_id)
        if key in self._refs and self._refs[key] in files:
            return self._refs[key]
        if key in files:
            return key
        alias = self._aliases.get(page_id, {}).get(key)
        if alias in files:
            return alias
        hit = [i for i in files if len(key) >= 6 and i.startswith(key)]
        if len(hit) != 1:
            raise EditError(f"Node '{key}' not found on that page (use alias, ref or node id)")
        return hit[0]

    # ------------------------------------------------------------------- apply
    def apply(self, operations: list[dict]) -> list[str]:
        """Apply all operations or none. Returns one message per operation."""
        from .describe import aliases

        before = dict(self.changes)
        self._prj = self.project()
        self._names = set(self._prj._names)
        self._aliases = {pid: {a: nid for nid, a in aliases(p).items()} for pid, p in self._prj.pages.items()}
        self._refs: dict[str, str] = {}
        self._dp_refs: dict[str, str] = {}  # ref -> path of a data point created in this batch
        self._auto: set[str] = set()  # new nodes without explicit position
        self._moved: set[str] = set()  # nodes whose lines have to be routed again
        self._touched: set[str] = set()
        out: list[str] = []
        try:
            for i, op in enumerate(operations, 1):
                fn = getattr(self, "_op_" + str(op.get("op")), None)
                if fn is None:
                    raise EditError(f"unknown op '{op.get('op')}'")
                try:
                    out.append(f"{i}. {fn(op)}")
                except (EditError, KeyError) as e:
                    raise EditError(f"operation {i} ({op.get('op')}): {e}. Nothing was changed.") from None
            for pid in self._touched:
                if pid in self._page_files():
                    self._finish_page(pid)
        except Exception:
            self.changes = before
            raise
        self.log.extend(out)
        return out

    @property
    def touched_pages(self) -> set[str]:
        return set(getattr(self, "_touched", set()))

    # -------------------------------------------------------------- data points
    def _knx_channel(self) -> str:
        """Archive folder of the one channel that holds the KNX group address data points."""
        found = [n for n in self._names
                 if _CHANNEL_RE.search(n) and _get(self._xml(n), "ChannelTypeUrn") == _KNX_CHANNEL]
        if len(found) != 1:
            raise EditError(f"expected exactly one KNX group address channel in the project, found {len(found)}")
        return found[0][:-4]

    def _op_add_datapoint(self, op: dict) -> str:
        """A KNX data point for a group address. Built the way GPA creates data points from the group address list;
        the type comes from that list, or from 'dpt' for an address that is not in it. The type specific fields are
        copied from a data point of the same type."""
        name = str(op.get("name") or "").strip()
        if not name:
            raise EditError("'name' is required")
        if not _xml_safe(name):
            raise EditError("'name' must not contain control or other unprintable characters")
        ref = op.get("ref")
        if ref and (str(ref).startswith("/")
                    or any(d.name.lower() == str(ref).lower() for d in self._prj.search_datapoints(str(ref)))):
            raise EditError(f"'ref' {ref!r} would hide an existing data point; choose another one")
        value = _ga_value(op.get("ga"))
        ga = ga_to_text(str(value))
        channel = self._knx_channel()

        infos = [e for e in (self._xml(n) for n in sorted(self._names) if _GA_INFO_RE.search(n))
                 if _get(e, "GAValue") == str(value)]
        listed_without_sub = ""
        wanted = str(op.get("dpt") or "").strip()
        if wanted and not re.fullmatch(r"[0-9]+\.[0-9]{3,4}", wanted):
            raise EditError(f"'dpt' must be a KNX data point type like '1.001', got {wanted!r}")
        if wanted:
            wanted = dptdefs.canonical(wanted)
        if not infos and not wanted:
            raise EditError(f"group address {ga} is not in the project's group address list. Check it; if it is meant "
                            "to be a new address, give its type as 'dpt' (like '1.001')")
        if len(infos) > 1:
            raise EditError(f"group address {ga} is listed {len(infos)} times in the project's group address list")
        if infos:
            type_urn = _get(infos[0], "TypeUrn")
            dpt = _dpt_of(type_urn)
            if not dpt:
                if not wanted:
                    raise EditError(f"group address {ga} has no data point sub type (found '{type_urn or 'nothing'}'); "
                                    "give it as 'dpt' (like '9.007') if you know it")
                if not _takes_dpt(type_urn, wanted):
                    raise EditError(f"group address {ga} is listed as '{type_urn}', which does not fit {wanted}")
                dpt = wanted
                listed_without_sub = type_urn or "nothing"
            if wanted and wanted != dpt:
                raise EditError(f"group address {ga} is listed as type {dpt}, not {wanted}")
        else:
            dpt = wanted

        logical = _logical_name(name)
        existing = [(n, self._xml(n)) for n in sorted(self._names) if _KNX_DP_RE.search(n)]
        for _, e in existing:
            other = _get(e, "EntityName")
            if _uses(e, str(value)):
                raise EditError(f"group address {ga} already has the data point '{other}'")
            if other.lower() == name.lower():
                raise EditError(f"a data point named '{other}' already exists")
            if _get(e, "LogicalName").lower() == logical.lower():
                raise EditError(f"the logical name '{logical}' is already taken by '{other}', choose another name")
        source, template = next(((n, e) for n, e in existing
                                 if n.startswith(channel + "/") and _get(e, "DataTypeKnx") == dpt), (None, None))
        derived: dict[str, str] | None = None
        if template is None:
            # no data point of this type yet: take the type settings from GPA's own type definition and the file
            # structure from any other KNX data point of the project
            try:
                derived = dptdefs.xml_fields(dpt)
            except dptdefs.DptError as e:
                used = sorted({_get(e2, "DataTypeKnx") for _, e2 in existing} - {""})
                raise EditError(f"no data point of type {dpt} in the project to copy the type settings from "
                                f"(present: {used}) and GPA's type definition cannot be used: {e}") from e
            source, template = next(((n, e) for n, e in existing if n.startswith(channel + "/")), (None, None))
            if template is None:
                raise EditError("the project has no KNX data point to take the file structure from; create one in GPA")

        # parsed again with comments: GPA's data point files carry some, keep them
        raw = self.changes.get(source) or self._prj._zip.read(source)
        el = ET.fromstring(raw, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
        uid = str(uuid.uuid4())
        now = _now()
        for tag, text in (("EntityId", uid), ("EntityName", name), ("LogicalName", logical), ("Created", now),
                          ("LastModified", now), ("Author", ""), ("ReadGroupAddress", str(value)),
                          ("WriteGroupAddress", str(value)),
                          # what GPA sets on a new data point; the template may have been changed by hand
                          ("Enabled", "true"), ("Visible", "true"), ("ReadOperation", "true"),
                          ("WriteOperation", "true"), ("EventOperation", "true"), ("EventAlways", "true"),
                          ("Value", ""), ("LastValue", ""), ("DefaultValue", ""), ("DefaultValueInit", "none"),
                          ("SaveValue", "false"), ("PermitReadFromBus", "false"), ("CacheTimeout", "0"),
                          ("PollingInterval", "0")):
            _set(el, tag, text)
        for tag in ("ListenerGroupAddresses", "InvalidateGroupAddress1", "InvalidateGroupAddress2",
                    "DisplayGroupAddress"):
            box = el.find(NS + tag)
            if box is not None:
                box.text = None
                for child in list(box):
                    box.remove(child)
        for tag, text in (derived or {}).items():
            _set(el, tag, text)
        for child in el:
            if child.text == "":
                child.text = None

        path = f"{channel}/knxdatapoints/${uid}.xml"
        self._put(path, el)
        texts = {*_DP_TEXT_FIELDS, *(t.decode() for t in re.findall(rb"<conf:(Format)></conf:Format>", raw))}
        if derived is not None and not derived["Format"]:
            texts.add("Format")
        for tag in texts:
            self.changes[path] = self.changes[path].replace(f"<conf:{tag} />".encode(),
                                                            f"<conf:{tag}></conf:{tag}>".encode())
        # make it visible to later operations of the same batch (self._prj keeps the state from before the batch)
        self._prj._overlay[path] = self.changes[path]
        self._prj._names.add(path)
        if op.get("ref"):
            self._dp_refs[op["ref"]] = "/" + path[len(f"projects/${self._prj.project_id}/"):-4]
        note = "" if derived is None else (f" NOTE: no data point of type {dpt} existed; its type settings come from "
                                           "GPA's type definition (not copied from a data point)")
        if listed_without_sub:
            note += (f" NOTE: the project's group address list gives no sub type (found '{listed_without_sub}'); "
                     f"{dpt} is taken from 'dpt', the list itself is not changed")
        note += "" if infos else (" NOTE: new group address, not in the project's list; no KNX device reacts to it "
                                 "until it is linked in ETS, and whether ETS already uses it cannot be checked here")
        return f"created data point '{name}' ({dpt}, GA {ga}) id={uid}{note}"

    # -------------------------------------------------------------------- pages
    def _new_page(self, op: dict, template_id: str) -> tuple[str, str, str]:
        files = self._page_files()
        src = files[template_id]
        name = str(op["name"]).strip()
        if not name:
            raise EditError("empty page name")
        if any(_get(self._xml(n), "LogicPageName").lower() == name.lower() for n in files.values()):
            raise EditError(f"a page named '{name}' already exists")
        indices = []
        for n in files.values():
            try:
                indices.append(float(_get(self._xml(n), "SmartIndex")))
            except ValueError:
                pass
        el = self._xml(src)
        pid = str(uuid.uuid4())
        for tag, value in (("EntityId", pid), ("EntityName", name), ("LogicPageName", name), ("Created", _now()),
                           ("SmartIndex", str(int(max(indices, default=0)) + 1)), ("DeviceId", PARKED),
                           ("IsActive", "True"), ("Author", ""), ("Tags", "")):
            _set(el, tag, value)
        path = src.rsplit("/", 1)[0] + f"/${pid}.xml"
        self._put(path, el)
        if op.get("ref"):
            self._refs[op["ref"]] = pid
        self._touched.add(pid)
        return pid, path, name

    def _op_create_page(self, op: dict) -> str:
        files = self._page_files()
        if not files:
            raise EditError("the project has no logic page to use as a template")
        pid, _, name = self._new_page(op, sorted(files)[0])
        return f"created page '{name}' id={pid} (parked: not assigned to a device)"

    def _op_copy_page(self, op: dict) -> str:
        source = self._page(op.get("page", ""))
        nodes, conns = self._node_files(source), self._conn_files(source)
        pid, path, name = self._new_page(op, source)
        ids = {old: str(uuid.uuid4()) for old in nodes}
        base = path[:-4]

        def remap(raw: str) -> str:
            for old, new in ids.items():
                raw = raw.replace(old, new)
            return raw

        for old, n in nodes.items():
            el = ET.fromstring(remap(_dump(self._xml(n)).decode("utf-8")))
            self._put(f"{base}/logicnodes/${ids[old]}.xml", el)
        for n in conns:
            el = ET.fromstring(remap(_dump(self._xml(n)).decode("utf-8")))
            cid = str(uuid.uuid4())
            _set(el, "EntityId", cid)
            self._put(f"{base}/logicconnections/${cid}.xml", el)
        return f"copied to page '{name}' id={pid} ({len(nodes)} nodes, {len(conns)} connections, parked)"

    def _op_rename_page(self, op: dict) -> str:
        pid = self._page(op.get("page", ""))
        path = self._page_files()[pid]
        el = self._xml(path)
        _set(el, "EntityName", op["name"])
        _set(el, "LogicPageName", op["name"])
        self._put(path, el)
        return f"renamed page to '{op['name']}'"

    def _op_delete_page(self, op: dict) -> str:
        pid = self._page(op.get("page", ""))
        path = self._page_files()[pid]
        name = _get(self._xml(path), "LogicPageName")
        for n in [path, *self._node_files(pid).values(), *self._conn_files(pid)]:
            self._drop(n)
        return f"deleted page '{name}'"

    def _op_assign_page(self, op: dict) -> str:
        """assigned=true: run on the project's device; false: park."""
        pid = self._page(op.get("page", ""))
        files = self._page_files()
        path = files[pid]
        el = self._xml(path)
        if op.get("assigned", True):
            devices = {_get(self._xml(n), "DeviceId") for n in files.values()} - {PARKED, ""}
            if len(devices) != 1:
                raise EditError(f"cannot pick a device, found {len(devices)}; assign the page in GPA")
            _set(el, "DeviceId", devices.pop())
        else:
            _set(el, "DeviceId", PARKED)
        self._put(path, el)
        return f"page {'assigned to the device' if op.get('assigned', True) else 'parked'}"

    # -------------------------------------------------------------------- nodes
    def _template(self, node_type: str, datapoint: str | None) -> tuple[ET.Element, str]:
        candidates = []
        for page in self._prj.pages.values():
            for n in page.nodes.values():
                if n.type == node_type or n.type.rsplit(".", 1)[-1] == node_type:
                    candidates.append(n)
        types = {n.type for n in candidates}
        if not candidates:
            known = sorted({n.type.rsplit(".", 1)[-1] for p in self._prj.pages.values() for n in p.nodes.values()})
            raise EditError(f"node type '{node_type}' is not used anywhere in this project. Available: {known}")
        if len(types) > 1:
            raise EditError(f"node type '{node_type}' is ambiguous, use the full name: {sorted(types)}")
        note = ""
        dp = self._prj.datapoint(datapoint) if datapoint else None
        if dp is not None:
            def same_type(n) -> bool:
                other = self._prj.datapoint(n.datapoint.datapoint_path) if n.datapoint else None
                return other is not None and bool(port_type_of(dp)) and port_type_of(other) == port_type_of(dp)

            matching = [n for n in candidates if same_type(n)]
            if matching:
                candidates = matching
            else:
                note = (f" NOTE: no existing node of this type uses a {port_type_of(dp) or dp.value_type} data point; "
                        "its value port was set to that type")
        # prefer plain nodes (no auto-inserted converter), then stable order
        chosen = sorted(candidates, key=lambda n: (n.id not in self._node_files(), n.id))[0]
        return self._xml(self._node_files()[chosen.id]), note

    def _datapoint_name(self, path: str | None) -> str:
        dp = self._prj.datapoint(path) if path else None
        return dp.name if dp else ""

    def _datapoint_path(self, key: str) -> str:
        key = self._dp_refs.get(key, key)
        if key.startswith("/"):
            if self._prj.datapoint(key) is None:
                raise EditError(f"data point path does not exist: {key}")
            return key
        found = self._prj.search_datapoints(key, limit=50)
        exact = [d for d in found if d.name.lower() == key.lower()]
        hit = exact or found
        if len(hit) != 1:
            listing = "; ".join(f"{d.name} [{d.write_ga or d.read_ga or '-'}] {d.path}" for d in hit[:8])
            raise EditError(f"data point '{key}' {'is ambiguous, pass its path: ' + listing if hit else 'not found'}")
        return hit[0].path

    def _enum_words(self, port_type: str) -> set[str]:
        return {p.value for page in self._prj.pages.values() for n in page.nodes.values() for p in n.inputs
                if p.port_type == port_type and p.value}

    def _set_values(self, el: ET.Element, values: dict) -> None:
        if "InputCount" in values:
            try:
                count = int(port_values.normalise("INTEGER", values["InputCount"]))
            except ValueError as err:
                raise EditError(f"InputCount: {err}") from None
            self._set_input_count(el, count)
            values = {**values, "InputCount": count}
        # switches first: they decide which inputs exist
        for name, value in sorted(values.items(), key=lambda item: item[0] not in _OPTIONAL_INPUTS):
            p = _param(el, "Inputs", name)
            if p is None or p.get("Type") == "datapoint":
                valid = [q.get("Name") for q in _params(el, "Inputs") if q.get("Type") != "datapoint"]
                raise EditError(f"no parameter '{name}', available: {valid}")
            if value is None:
                p.set("IsNull", "TRUE")
                p.attrib.pop("Value", None)
            else:
                port_type = p.get("EffectivePortType") or ""
                known = None if port_type.upper() in port_values.STRUCTURED else self._enum_words(port_type)
                try:
                    text = port_values.normalise(port_type, value, known)
                except ValueError as err:
                    raise EditError(f"parameter '{name}': {err}") from None
                p.set("IsNull", "FALSE")
                p.set("Value", text)
            if name in _OPTIONAL_INPUTS:
                self._sync_optional_input(el, p, _OPTIONAL_INPUTS[name])

    def _sync_optional_input(self, el: ET.Element, switch: ET.Element, name: str) -> None:
        box = el.find(NS + "Inputs")
        port = _param(el, "Inputs", name)
        if switch.get("Value") != "Yes":
            if port is not None:
                box.remove(port)
        elif port is None:
            port = ET.Element(NS + "Parameter", {
                "Name": name, "IsNull": "FALSE", "Value": "FALSE", "IsVisible": "True", "EffectivePortType": "BINARY",
                "IsInput": "True", "IsConnected": "False", "MinimalPortType": "BINARY"})
            port.tail = switch.tail
            box.insert(list(box).index(switch) + 1, port)

    def _set_input_count(self, el: ET.Element, count: int) -> None:
        box = el.find(NS + "Inputs")
        numbered = [p for p in _params(el, "Inputs")
                    if p.get("Name", "").startswith("Input") and p.get("Name")[5:].isdigit()]
        if _param(el, "Inputs", "InputCount") is None or not numbered:
            raise EditError("this node has no variable input count")
        if not 1 <= count <= 64:
            raise EditError("InputCount must be between 1 and 64")
        numbered.sort(key=lambda p: int(p.get("Name")[5:]))
        for p in numbered[count:]:
            box.remove(p)
        last = numbered[min(count, len(numbered)) - 1]
        position = list(box).index(last)
        for k in range(len(numbered) + 1, count + 1):
            new = copy.deepcopy(numbered[-1])
            new.set("Name", f"Input{k}")
            new.set("IsConnected", "False")
            position += 1
            box.insert(position, new)

    def _op_add_node(self, op: dict) -> str:
        pid = self._page(op.get("page", ""))
        dp_path = self._datapoint_path(op["datapoint"]) if op.get("datapoint") else None
        el, note = self._template(str(op["type"]), dp_path)
        dp_param = next((p for p in _params(el, "Inputs") if p.get("Type") == "datapoint"), None)
        if dp_param is not None:
            if dp_path is None:
                raise EditError("this node type needs 'datapoint'")
            dp_param.set("EntityId", dp_path)
            _sync_ports(el, port_type_of(self._prj.datapoint(dp_path)))
        elif dp_path is not None:
            raise EditError("this node type takes no data point")
        nid = str(uuid.uuid4())
        # like GPA, a node bound to a data point carries its name unless the caller says otherwise
        label = str(op["name"]) if "name" in op else self._datapoint_name(dp_path)
        for tag, value in (("EntityId", nid), ("NodeName", label), ("Created", _now()),
                           ("Author", ""), ("IsConverter", "False"), ("PortName", ""), ("PreviousNode", ""),
                           ("NextNode", ""), ("ParentNode", "")):
            _set(el, tag, value)
        for side in ("Inputs", "Outputs"):
            for p in _params(el, side):
                if "IsConnected" in p.attrib:
                    p.set("IsConnected", "False")
        # the copied node may have optional inputs switched on; a new one starts without unless asked for
        off = {name: "No" for name in _OPTIONAL_INPUTS if _param(el, "Inputs", name) is not None}
        self._set_values(el, {**off, **(op.get("values") or {})})
        loc = el.find(NS + "Location")
        if "x" in op and "y" in op:
            _set(loc, "X", f"{float(op['x']):g}")
            _set(loc, "Y", f"{float(op['y']):g}")
        else:
            self._auto.add(nid)
        page_path = self._page_files()[pid]
        self._put(page_path[:-4] + f"/logicnodes/${nid}.xml", el)
        if op.get("ref"):
            self._refs[op["ref"]] = nid
        self._touched.add(pid)
        fixed = ", ".join(f"{p.get('Name')}={p.get('Value')}" for p in _params(el, "Inputs")
                          if p.get("Type") != "datapoint" and p.get("Value") is not None
                          and p.get("IsInput") != "True")
        return (f"added {_get(el, 'Type').rsplit('.', 1)[-1]} '{label}' id={nid[:8]}"
                + (f" parameters: {fixed}" if fixed else "") + note)

    def _op_set_node(self, op: dict) -> str:
        pid = self._page(op.get("page", ""))
        nid = self._node(pid, op["node"])
        path = self._node_files(pid)[nid]
        el = self._xml(path)
        if "name" in op:
            _set(el, "NodeName", str(op["name"]))
        if op.get("datapoint"):
            dp_param = next((p for p in _params(el, "Inputs") if p.get("Type") == "datapoint"), None)
            if dp_param is None:
                raise EditError("this node type takes no data point")
            old = self._datapoint_name(dp_param.get("EntityId"))
            dp_param.set("EntityId", self._datapoint_path(op["datapoint"]))
            port_note = _sync_ports(el, port_type_of(self._prj.datapoint(dp_param.get("EntityId"))))
            if "name" not in op and _get(el, "NodeName") in ("", old):
                _set(el, "NodeName", self._datapoint_name(dp_param.get("EntityId")))
        if op.get("values"):
            removed = {p.get("Name") for p in _params(el, "Inputs")}
            self._set_values(el, op["values"])
            if "InputCount" in op["values"]:
                self._moved.add(nid)
            removed -= {p.get("Name") for p in _params(el, "Inputs")}
            for c in self._conn_files(pid):
                conn = self._xml(c)
                if _get(conn, "To") == nid and _get(conn, "ToName") in removed:
                    self._drop(c)
        if "x" in op or "y" in op:
            self._moved.add(nid)
            loc = el.find(NS + "Location")
            for axis in ("x", "y"):
                if axis in op:
                    _set(loc, axis.upper(), f"{float(op[axis]):g}")
        self._put(path, el)
        self._touched.add(pid)
        return f"changed node {op['node']}" + locals().get("port_note", "")

    def _op_delete_node(self, op: dict) -> str:
        pid = self._page(op.get("page", ""))
        nid = self._node(pid, op["node"])
        files = self._node_files(pid)
        if _get(self._xml(files[nid]), "IsConverter").lower() == "true":
            raise EditError("converter blocks on an output (inverter, send-by-change, type converter) can only be "
                            "removed in GPA")
        for other, path in files.items():
            if other != nid and _get(self._xml(path), "ParentNode") == nid:
                self._drop(path)  # converters belong to their parent node
        self._drop(files[nid])
        removed = 0
        for c in self._conn_files(pid):
            conn = self._xml(c)
            if nid in (_get(conn, "From"), _get(conn, "To")):
                self._drop(c)
                removed += 1
        self._touched.add(pid)
        return f"deleted node {op['node']} and {removed} connections"

    # -------------------------------------------------------------- connections
    def _endpoints(self, op: dict) -> tuple[str, str, str, str, str]:
        pid = self._page(op.get("page", ""))
        src, dst = self._node(pid, op["from"]), self._node(pid, op["to"])
        files = self._node_files(pid)
        if _get(self._xml(files[src]), "IsConverter").lower() == "true":
            # lines drawn from a converter are stored as lines from its parent output
            converter = self._xml(files[src])
            src, op = _get(converter, "ParentNode"), {**op, "from_port": _get(converter, "PortName")}
        if _get(self._xml(files[dst]), "IsConverter").lower() == "true":
            raise EditError("a converter block takes its input from its parent; connect or disconnect in GPA")
        src_el, dst_el = self._xml(files[src]), self._xml(files[dst])
        outputs = [p.get("Name") for p in _params(src_el, "Outputs")]
        inputs = [p.get("Name") for p in _params(dst_el, "Inputs") if p.get("IsInput") == "True"]
        src_port = op.get("from_port") or (outputs[0] if len(outputs) == 1 else None)
        dst_port = op.get("to_port") or (inputs[0] if len(inputs) == 1 else None)
        if src_port not in outputs:
            raise EditError(f"'from_port' must be one of {outputs}")
        if dst_port not in inputs:
            raise EditError(f"'to_port' must be one of {inputs}")
        return pid, src, dst, src_port, dst_port

    def _find_connection(self, pid: str, src: str, dst: str, src_port: str, dst_port: str) -> str | None:
        for c in self._conn_files(pid):
            e = self._xml(c)
            if (_get(e, "From"), _get(e, "To"), _get(e, "FromName"), _get(e, "ToName")) == (src, dst, src_port, dst_port):
                return c
        return None

    def _op_connect(self, op: dict) -> str:
        pid, src, dst, src_port, dst_port = self._endpoints(op)
        if src == dst:
            raise EditError("a node cannot be connected to itself")
        if self._find_connection(pid, src, dst, src_port, dst_port):
            raise EditError("this connection already exists")
        cid = str(uuid.uuid4())
        el = ET.Element(NS + "LogicConnection")
        for tag, value in (("EntityId", cid), ("EntityName", "My connection"), ("Created", _now()),
                           ("LastModified", _now()), ("Author", ""), ("LineType", "ElbowArrow"), ("From", src),
                           ("To", dst), ("FromName", src_port), ("ToName", dst_port), ("IsUserModified", "False"),
                           ("ZOrder", "1"), ("IsVirtual", "False")):
            _set(el, tag, value)
        ET.SubElement(el, NS + "Segments")
        ET.indent(el, space="  ")
        page_path = self._page_files()[pid]
        self._put(page_path[:-4] + f"/logicconnections/${cid}.xml", el)
        self._touched.add(pid)
        behind = any(_get(x, "ParentNode") == src and _get(x, "PortName") == src_port
                     for x in map(self._xml, self._node_files(pid).values()))
        return (f"connected {op['from']}.{src_port} -> {op['to']}.{dst_port}"
                + (" (NOTE: this output has a converter block, the new line gets the converted value)" if behind else ""))

    def _op_disconnect(self, op: dict) -> str:
        pid, src, dst, src_port, dst_port = self._endpoints(op)
        path = self._find_connection(pid, src, dst, src_port, dst_port)
        if not path:
            raise EditError("there is no such connection")
        self._drop(path)
        self._touched.add(pid)
        return f"disconnected {op['from']}.{src_port} -> {op['to']}.{dst_port}"

    # ----------------------------------------------------- layout, flags, lines
    def _finish_page(self, pid: str) -> None:
        nodes = {nid: (path, self._xml(path)) for nid, path in self._node_files(pid).items()}
        conns = {path: self._xml(path) for path in self._conn_files(pid)}
        edges = [(_get(c, "From"), _get(c, "To")) for c in conns.values()]
        self._layout(nodes, edges)

        def ports(pairs):
            return ({(f, fp) for f, fp, _, _ in pairs}, {(t, tp) for _, _, t, tp in pairs})

        old = self._prj.pages.get(pid)
        old_out, old_in = ports([(c.src, c.src_port, c.dst, c.dst_port) for c in old.stored_connections] if old else [])
        new_out, new_in = ports([tuple(_get(c, t) for t in ("From", "FromName", "To", "ToName")) for c in conns.values()])
        for nid, (path, el) in nodes.items():
            changed = nid in self._auto
            for side, used, before in (("Inputs", new_in, old_in), ("Outputs", new_out, old_out)):
                for p in _params(el, side):
                    if side == "Inputs" and p.get("IsInput") != "True":
                        continue
                    key = (nid, p.get("Name"))
                    if (key in used) == (key in before):
                        continue  # wiring unchanged: leave GPA's flags alone
                    wired = key in used
                    if wired and p.get("IsVisible") != "True":
                        p.set("IsVisible", "True")
                    p.set("IsConnected", "True" if wired else "False")
                    changed = True
            if changed:
                self._put(path, el)

        def anchor(nid: str, port: str, side: str) -> tuple[float, float]:
            el = nodes[nid][1]
            visible = [p.get("Name") for p in _params(el, side)
                       if p.get("IsVisible") == "True" and (side == "Outputs" or p.get("IsInput") == "True")]
            loc = el.find(NS + "Location")
            x, y = float(_get(loc, "X") or 0), float(_get(loc, "Y") or 0)
            row = visible.index(port) if port in visible else 0
            return x + (310 if side == "Outputs" else 13), y + 47 + _PORT_STEP * row

        for path, c in conns.items():
            src, dst = _get(c, "From"), _get(c, "To")
            if src not in nodes or dst not in nodes:
                continue
            if path in self._prj._names and not {src, dst} & (self._moved | self._auto):
                continue  # existing line between unmoved nodes: keep what GPA drew
            sx, sy = anchor(src, _get(c, "FromName"), "Outputs")
            ex, ey = anchor(dst, _get(c, "ToName"), "Inputs")
            box = c.find(NS + "Segments")
            if box is None:
                box = ET.SubElement(c, NS + "Segments")
            for s in list(box):
                box.remove(s)
            mx = max(sx + 22, (sx + ex) / 2)
            for i, (px, py) in enumerate(((sx, sy), (mx, sy), (mx, ey), (ex, ey))):
                seg = ET.SubElement(box, NS + "Segment", {"EndPoint": f"{px:g},{py:g}"})
                if i == 2:
                    seg.set("Movable", "true")
            ET.indent(c, space="  ")
            self._put(path, c)

    def _layout(self, nodes: dict, edges: list[tuple[str, str]]) -> None:
        """Place new nodes that have no position: columns follow the signal flow, below existing nodes."""
        auto = [n for n in nodes if n in self._auto]
        if not auto:
            return
        depth = {n: 0 for n in nodes}
        for _ in range(len(nodes)):
            changed = False
            for s, d in edges:
                if s in depth and d in depth and depth[d] < depth[s] + 1 <= len(nodes):
                    depth[d] = depth[s] + 1
                    changed = True
            if not changed:
                break

        def xy(n: str) -> tuple[float, float]:
            loc = nodes[n][1].find(NS + "Location")
            return float(_get(loc, "X") or 0), float(_get(loc, "Y") or 0)

        fixed = [n for n in nodes if n not in self._auto]
        top = max((xy(n)[1] + self._height(nodes[n][1]) for n in fixed), default=0) + 36 if fixed else 48
        next_y: dict[int, float] = {}
        for n in sorted(auto, key=lambda n: (depth[n], list(self._refs.values()).index(n)
                                             if n in self._refs.values() else 0)):
            col = depth[n]
            y = next_y.get(col, top)
            loc = nodes[n][1].find(NS + "Location")
            _set(loc, "X", f"{12 + 420 * col:g}")
            _set(loc, "Y", f"{y:g}")
            next_y[col] = y + self._height(nodes[n][1]) + 36

    @staticmethod
    def _height(el: ET.Element) -> float:
        rows = max(sum(p.get("IsVisible") == "True" for p in _params(el, s)) for s in ("Inputs", "Outputs"))
        return 60 + _PORT_STEP * max(rows, 1)

    # -------------------------------------------------------------------- write
    def to_bytes(self) -> bytes:
        buf = io.BytesIO()
        base = base_fingerprint(self.data) or fingerprint(self.data)
        with zipfile.ZipFile(io.BytesIO(self.data)) as src, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dst:
            dst.comment = _BASE_MARK + base.encode("ascii")
            existing = set(src.namelist())
            for info in src.infolist():
                if info.filename in self.changes:
                    new = self.changes[info.filename]
                    if new is not None:
                        dst.writestr(info, new)
                else:
                    dst.writestr(info, src.read(info))
            infos = {i.filename: i for i in src.infolist()}
            for name, new in self.changes.items():
                if new is not None and name not in existing:
                    dst.writestr(zip_entry(name, infos), new)
        return buf.getvalue()

    def save(self, path: str) -> Path:
        """Write a new archive. Never overwrites an existing file, so the source stays untouched."""
        target = Path(path).expanduser().resolve()
        if target.suffix.lower() not in (".gpa", ".zip"):
            raise EditError("target must end in .gpa or .zip")
        if target.exists():
            raise EditError(f"{target} already exists; choose a new file name")
        data = self.to_bytes()
        Project(data, str(target))  # must still parse
        with open(target, "xb") as f:
            f.write(data)
        return target


def _set_if_present(el: ET.Element, tag: str, value: str) -> None:
    child = el.find(NS + tag)
    if child is not None:
        child.text = value
