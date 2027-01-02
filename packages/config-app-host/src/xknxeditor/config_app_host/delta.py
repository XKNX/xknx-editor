"""Compare two exports without reading or modifying an open project."""

from __future__ import annotations

import hashlib
import json
from dataclasses import astuple, dataclass, field, replace
from xml.etree import ElementTree as ET

from xknxeditor.app.plugins.project.service_mixins.config_app import (
    ConfigEdit,
    Module,
    ObjectEdit,
    ObjectKey,
    object_dpts,
)
from xknxeditor.proj.core.knxproj_import import (
    BinaryEntry,
    ObjectOverrides,
    read_binary_data,
    read_loaded_parts,
    read_module_args,
    read_object_overrides,
)
from xknxeditor.proj.core.service import BinaryDataEntry

from .archive import Archive

_LOADED = {
    "IndividualAddressLoaded",
    "ApplicationProgramLoaded",
    "CommunicationPartLoaded",
    "MediumConfigLoaded",
    "ParametersLoaded",
}
_TEXTS = ("Name", "Description", "Comment")
_FLAGS = {
    key + "Flag"
    for key in ("Communication", "Read", "Write", "Transmit", "Update", "ReadOnInit")
}
_CONTAINERS = {
    "ParameterInstanceRefs": "ParameterInstanceRef",
    "ModuleInstances": "ModuleInstance",
    "BinaryData": "BinaryData",
    "ComObjectInstanceRefs": "ComObjectInstanceRef",
}
_EMPTY = ObjectEdit(ObjectOverrides(), ())


def _tag(element: ET.Element) -> str:
    return element.tag.rpartition("}")[2]


def _empty_addin_data(element: ET.Element) -> bool:
    return (
        _tag(element) in ("AddinData", "AddInData")
        and set(element.attrib) <= {"AddinId", "Name"}
        and not (element.text or "").strip()
        and all(_empty_addin_data(child) for child in element)
    )


def _without_empty_addin_data(root: ET.Element) -> ET.Element:
    """Some apps add an empty entry of their own on every open; it carries no data."""
    for parent in list(root.iter()):
        for child in list(parent):
            if _empty_addin_data(child):
                parent.remove(child)
                if not len(parent) and not (parent.text or "").strip():
                    parent.text = None
    return root


def _required(element: ET.Element, name: str) -> str:
    value = element.get(name)
    if not value:
        raise ValueError(f"Missing {name}")
    return value


def _shape(element: ET.Element, attrs: set[str], children: set[str]) -> None:
    if (
        element.attrib.keys() - attrs
        or any(
            _tag(c) not in children
            or c.tag != element.tag.removesuffix(_tag(element)) + _tag(c)
            or (c.tail or "").strip()
            for c in element
        )
        or (_tag(element) != "Data" and (element.text or "").strip())
    ):
        raise ValueError(f"Unsupported {_tag(element)} setting")


def _unique[K, V](items: dict[K, V], key: K, value: V) -> None:
    if key in items:
        raise ValueError("Duplicate instance")
    items[key] = value


def _canonical(element: ET.Element) -> bytes:
    for node in element.iter():
        if len(node) and not (node.text or "").strip():
            node.text = None
        if not (node.tail or "").strip():
            node.tail = None
        attrs = sorted(node.items())
        node.attrib.clear()
        node.attrib.update(attrs)
    return ET.tostring(element)


@dataclass(frozen=True)
class Payload:
    entry: BinaryEntry = field(repr=False, compare=False)
    sha256: str | None
    ref_id: str
    do_not_copy: bool


@dataclass(frozen=True)
class State:
    texts: dict[str, str]
    parameters: dict[str, str]
    modules: dict[str, Module]
    binary: dict[str, Payload]
    objects: dict[ObjectKey, ObjectEdit]


@dataclass
class _Read:
    state: State
    extra: bytes
    locations: dict[str, tuple[tuple[str, str, str], ...]]
    device: ET.Element
    addresses: dict[int, bytes]
    owners: dict[str, str]


@dataclass(frozen=True)
class Comparison:
    edit: ConfigEdit
    expected: State = field(repr=False)
    changes: dict[str, list[str]]
    outside: list[str]
    blocks: list[str]


def _read(
    archive: Archive, root: ET.Element, device_id: str, ga_ids: dict[int, str]
) -> _Read:
    devices = list(root.iterfind(".//{*}DeviceInstance"))
    (target,) = (d for d in devices if d.get("Id") == device_id)
    parents = {child: p for p in root.iter() for child in p}
    locations: dict[str, tuple[tuple[str, str, str], ...]] = {}
    owners: dict[str, str] = {}
    for dev in devices:
        location: list[tuple[str, str, str]] = []
        parent = dev
        while parent in parents:
            parent = parents[parent]
            location.append(
                (parent.tag, parent.get("Id", ""), parent.get("Address", ""))
            )
        _unique(locations, _required(dev, "Id"), tuple(location))
        for entry in dev.findall("./{*}BinaryData/{*}BinaryData"):
            if ident := entry.get("Id"):
                _unique(owners, ident.casefold(), dev.get("Id", ""))
    address_ids = {v: k for k, v in ga_ids.items()}
    tokens = {v.rsplit("_", 1)[-1]: k for k, v in ga_ids.items()}
    if len(tokens) != len(ga_ids):
        raise ValueError("Ambiguous address map")
    addresses: dict[int, bytes] = {}
    for address in root.iterfind(".//{*}GroupAddress"):
        if (address_id := address.get("Id")) in address_ids:
            context = ET.Element("Address")
            context.append(address)
            parent = address
            while parent in parents:
                parent = parents[parent]
                if _tag(parent) == "GroupRange":
                    ET.SubElement(
                        context,
                        parent.tag,
                        {
                            key: value
                            for key, value in parent.items()
                            if key in {"Id", "Security", "RangeStart", "RangeEnd"}
                        },
                    )
            _unique(addresses, address_ids[address_id], _canonical(context))
    parameters: dict[str, str] = {}
    modules: dict[str, Module] = {}
    binary: dict[str, Payload] = {}
    objects: dict[ObjectKey, ObjectEdit] = {}

    extra = ET.Element(
        target.tag,
        {
            k: v
            for k, v in target.items()
            if k not in _TEXTS and k not in _LOADED and k != "LastModified"
        },
    )
    if any(target.get(k) not in (None, "0", "1", "true", "false") for k in _LOADED):
        raise ValueError("Unknown loaded state")
    if (target.text or "").strip():
        raise ValueError("Unexpected device text")
    seen: set[str] = set()
    for container in target:
        name = _tag(container)
        if (container.tail or "").strip():
            raise ValueError("Unexpected device text")
        if name not in _CONTAINERS and name != "GroupObjectTree":
            if any(
                _tag(child)
                in {
                    *_CONTAINERS,
                    *_CONTAINERS.values(),
                    "Argument",
                    "Arguments",
                    "Data",
                }
                for child in container.iter()
            ):
                raise ValueError("Misplaced device setting")
            extra.append(container)
            continue
        if (
            name in seen
            or container.tag != target.tag.removesuffix("DeviceInstance") + name
        ):
            raise ValueError("Ambiguous device containers")
        seen.add(name)
        if name == "GroupObjectTree":
            for part in container.iter():
                if _tag(part) == "Nodes":
                    _shape(part, set(), {"Node"})
                else:
                    _shape(
                        part,
                        {"Type", "Text", "RefId", "GroupObjectInstances"},
                        {"Nodes"},
                    )
            continue
        _shape(container, set(), {_CONTAINERS[name]})
        for item in container:
            if name == "ParameterInstanceRefs":
                _shape(
                    item,
                    {"RefId", "Value", "CustomizedText", "GrantUseByCustomer"},
                    set(),
                )
                ref = _required(item, "RefId")
                _unique(parameters, ref, item.attrib["Value"])
                if len(item.attrib) > 2:
                    ET.SubElement(
                        extra,
                        "Parameter",
                        {k: v for k, v in item.items() if k != "Value"},
                    )
            elif name == "ModuleInstances":
                _shape(item, {"Id", "RefId", "RepeatIndex"}, {"Arguments"})
                key = _required(item, "Id")
                repeat, args = read_module_args(item)[key]
                if len(item) > 1 or len({a["ref_id"] for a in args}) != len(args):
                    raise ValueError("Ambiguous module arguments")
                for group in item:
                    _shape(group, set(), {"Argument"})
                    for arg in group:
                        _shape(arg, {"RefId", "Value"}, set())
                        _required(arg, "RefId")
                _unique(
                    modules,
                    key,
                    Module(
                        _required(item, "RefId"),
                        repeat,
                        tuple((a["ref_id"], a["value"]) for a in args),
                    ),
                )
            elif name == "BinaryData":
                _shape(item, {"Id", "Name", "RefId", "DoNotCopy", "AutoCopy"}, {"Data"})
                _required(item, "Name")
                _required(item, "Id")
                if (
                    len(item) > 1
                    or ("DoNotCopy" in item.attrib and "AutoCopy" in item.attrib)
                    or item.get("DoNotCopy", item.get("AutoCopy", "false"))
                    not in ("true", "false", "1", "0")
                ):
                    raise ValueError("Ambiguous binary data")
                for data in item:
                    _shape(data, set(), set())
            else:
                _shape(
                    item,
                    {
                        "RefId",
                        "ChannelId",
                        "Text",
                        "Description",
                        "FunctionText",
                        "DatapointType",
                        "Priority",
                        "Links",
                        "IsActive",
                        "Acknowledges",
                    }
                    | _FLAGS,
                    {"Connectors"},
                )
                if any(
                    item.get(k) not in (None, "Enabled", "Disabled") for k in _FLAGS
                ):
                    raise ValueError("Unknown flag")
                obj_key = _required(item, "RefId"), item.get("ChannelId")
                refs = item.get("Links", "").split()
                if len(item) > 1 or (len(item) and refs):
                    raise ValueError("Ambiguous links")
                for connectors in item:
                    _shape(connectors, set(), {"Send", "Receive"})
                    for index, link in enumerate(connectors):
                        _shape(link, {"GroupAddressRefId", "Acknowledge"}, set())
                        if (_tag(link) == "Send") != (index == 0):
                            raise ValueError("Ambiguous sending link")
                        refs.append(_required(link, "GroupAddressRefId"))
                if any(r not in address_ids and r not in tokens for r in refs):
                    raise ValueError("Unknown group address")
                links = tuple(
                    address_ids[r] if r in address_ids else tokens[r] for r in refs
                )
                if len(set(links)) != len(links):
                    raise ValueError("Duplicate link")
                override = dict(read_object_overrides(item)).get(
                    obj_key, ObjectOverrides()
                )
                _unique(
                    objects,
                    obj_key,
                    ObjectEdit(
                        replace(
                            override,
                            datapoint_type=object_dpts(override.datapoint_type),
                        ),
                        links[:1] + tuple(sorted(links[1:])),
                    ),
                )
    for entry in read_binary_data(
        target, lambda path: archive.files.get(f"{archive.pid}/{path}"), strict=True
    ):
        if owners.get(entry.entry_id.casefold()) != device_id:
            raise ValueError("Ambiguous binary ownership")
        digest = hashlib.sha256(entry.data).hexdigest() if entry.present else None
        _unique(
            binary, entry.name, Payload(entry, digest, entry.ref_id, entry.do_not_copy)
        )
    texts = {k: target.get(k, "") for k in _TEXTS}
    state = State(
        texts,
        parameters,
        modules,
        binary,
        {k: v for k, v in objects.items() if v != _EMPTY},
    )
    return _Read(state, _canonical(extra), locations, target, addresses, owners)


def verify(
    archive: Archive, device_id: str, ga_ids: dict[int, str], expected: State
) -> None:
    if _read(archive, archive.xml("0"), device_id, ga_ids).state != expected:
        raise ValueError("Preview did not reproduce the device")


def _outside(
    archive: Archive, root: ET.Element, target: ET.Element
) -> tuple[bytes, bytes]:
    target.clear()
    _without_empty_addin_data(root)
    project = _without_empty_addin_data(archive.xml("project"))
    for info in project.iterfind(".//{*}ProjectInformation"):
        info.attrib.pop("LastModified", None)
        info.attrib.pop("LastUsedPuid", None)
    return _canonical(root), _canonical(project)


def _changed[K, V](a: dict[K, V], b: dict[K, V]) -> list[K]:
    return sorted((k for k in a.keys() | b.keys() if a.get(k) != b.get(k)), key=str)


def compare(
    before: Archive,
    after: Archive,
    device_id: str,
    ga_ids: dict[int, str],
    node: int,
    application: str,
) -> Comparison:
    pid = before.pid
    blocks: list[str] = []
    outside: list[str] = []
    if pid != after.pid:
        raise ValueError("Project identity changed")
    left, right = before.xml("0"), after.xml("0")
    old, new = (
        _read(before, left, device_id, ga_ids),
        _read(after, right, device_id, ga_ids),
    )
    if old.extra != new.extra or old.locations[device_id] != new.locations[device_id]:
        blocks.append("DeviceInstance")
    if any(
        y and not x
        for x, y in zip(
            astuple(read_loaded_parts(old.device)),
            astuple(read_loaded_parts(new.device)),
            strict=True,
        )
    ):
        blocks.append("Loaded")
    a, b = old.state, new.state
    for obj in b.objects.values():
        if any(
            ga not in old.addresses or old.addresses[ga] != new.addresses.get(ga)
            for ga in obj.links
        ):
            blocks.append("GroupAddress")
            break
    others = {d.attrib["Id"]: d for d in right.iterfind(".//{*}DeviceInstance")}
    for dev in left.iterfind(".//{*}DeviceInstance"):
        other = others.get(_required(dev, "Id"))
        if dev is old.device:
            continue
        if other is None:
            outside.append(f"DeviceInstance/{dev.attrib['Id']}")
            continue
        if "LastModified" not in other.attrib:
            dev.attrib.pop("LastModified", None)
        for name in _LOADED:
            if other.get(name) in (None, "false", "0"):
                dev.attrib.pop(name, None)
                other.attrib.pop(name, None)
        if old.locations[dev.attrib["Id"]] != new.locations[
            other.attrib["Id"]
        ] or _canonical(dev) != _canonical(other):
            outside.append(f"DeviceInstance/{dev.attrib['Id']}")
    outside.extend(
        f"DeviceInstance/{ident}" for ident in others if ident not in old.locations
    )
    for ident in old.owners.keys() & new.owners.keys():
        if old.owners[ident] != new.owners[ident] and device_id in (
            old.owners[ident],
            new.owners[ident],
        ):
            blocks.append("BinaryData")
            break

    def shared(archive: Archive, root: ET.Element, name: str) -> list[bytes]:
        return [
            _canonical(element)
            for document in (
                _without_empty_addin_data(root),
                _without_empty_addin_data(archive.xml("project")),
            )
            for element in document.iter()
            if _tag(element) == name
        ]

    for name in ("AddinData", "AddInData", "UserFiles", "ProjectSettings"):
        if shared(before, left, name) != shared(after, right, name):
            outside.append(name)
            if "Project" not in blocks:
                blocks.append("Project")
    old_xml, old_project = _outside(before, left, old.device)
    new_xml, new_project = _outside(after, right, new.device)
    if old_xml != new_xml:
        outside.append("0.xml")
    if old_project != new_project:
        outside.append("project.xml")
    info = f"{pid}.info"
    first, last = (json.loads(archive.files[info]) for archive in (before, after))
    (information,) = after.xml("project").iterfind(".//{*}ProjectInformation")
    if (
        last["ProjectGuid"] != information.get("Guid")
        or last["ProjectName"] != information.get("Name")
        or any(
            first[k] != last[k]
            for k in ("ProjectGuid", "ProjectName", "IsPasswordProtected")
        )
        or last["IsPasswordProtected"] is not False
    ):
        blocks.append(info)
    owned = {
        f"{pid}/BinaryData/{p.entry.entry_id}.dat": p.entry.entry_id.casefold()
        for p in (*a.binary.values(), *b.binary.values())
    }
    expected_files = {name.casefold(): name for name in owned}
    for path in _changed(before.files, after.files):
        if expected_files.get(path.casefold(), path) != path:
            blocks.append("BinaryData")
        if (
            path in (f"{pid}/0.xml", f"{pid}/project.xml")
            or (path == info and first == last)
            or (path == f"{pid}.signature" and path not in after.files)
        ):
            continue
        if path in owned:
            ident = owned[path]
            if (
                old.owners.get(ident, device_id) != device_id
                or new.owners.get(ident, device_id) != device_id
            ):
                blocks.append(path)
            continue
        if (
            path in after.files
            and path.lower().endswith(".xml")
            and not (path.startswith("M-") or path == "knx_master.xml")
        ):
            after.read_xml(path)
        if path.startswith(f"{pid}/BinaryData/") and path.endswith(".dat"):
            key = path.rsplit("/", 1)[1][:-4].casefold()
            owner = new.owners.get(key) or old.owners.get(key)
            if (
                owner
                and owner != device_id
                and f"DeviceInstance/{owner}" not in outside
            ):
                outside.append(f"DeviceInstance/{owner}")
        outside.append(path)
        if (
            path.startswith("M-")
            or path == "knx_master.xml"
            or (
                path.startswith(f"{pid}/") and not path.startswith(f"{pid}/BinaryData/")
            )
        ):
            blocks.append(path)
    texts = {k: b.texts[k] for k in _changed(a.texts, b.texts)}
    parameters = {k: b.parameters.get(k) for k in _changed(a.parameters, b.parameters)}
    modules = {k: b.modules.get(k) for k in _changed(a.modules, b.modules)}
    binary: dict[str, BinaryDataEntry | None] = {}
    for k in _changed(a.binary, b.binary):
        if k in b.binary:
            payload = b.binary[k].entry
            if payload.present and not payload.data:
                blocks.append(f"BinaryData/{k}")
            binary[k] = BinaryDataEntry(
                k, payload.data, payload.ref_id, payload.do_not_copy
            )
        else:
            binary[k] = None
    objects = {k: b.objects.get(k, _EMPTY) for k in _changed(a.objects, b.objects)}
    if any(
        a.objects.get(k, _EMPTY).overrides.acknowledges != v.overrides.acknowledges
        for k, v in objects.items()
    ):
        blocks.append("Acknowledges")
    edit = ConfigEdit(
        node,
        application,
        parameters,
        modules,
        binary,
        objects,
        texts.get("Name"),
        texts.get("Description"),
        texts.get("Comment"),
    )
    changes = {
        "Device": list(texts),
        "ParameterInstanceRef": list(parameters),
        "ModuleInstance": list(modules),
        "BinaryData": list(binary),
        "ComObjectInstanceRef": [
            f"{ref} {channel or ''}".strip() for ref, channel in objects
        ],
    }
    return Comparison(edit, b, {k: v for k, v in changes.items() if v}, outside, blocks)
