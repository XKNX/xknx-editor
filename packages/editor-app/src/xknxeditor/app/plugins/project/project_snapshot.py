"""Read what a project comparison compares (see ``project_diff``) from a project, the open one
or another file opened read-only, so both sides are read alike."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from xknxeditor.app.plugins.project.project_diff import (
    LINKS,
    PARAMETER,
    DeviceSnap,
    GaSnap,
    ProjectSnapshot,
    StoredSettings,
)
from xknxeditor.app.plugins.project.project_items import Item, Member

if TYPE_CHECKING:
    from xknxeditor.proj import ProjectService
    from xknxeditor.proj.core.service import GroupAddressInfo
    from xknxeditor.proj.models import (
        Area,
        Function,
        GroupRange,
        Installation,
        Line,
        Project,
        Segment,
        Space,
        Trade,
    )

# A group-object link as compared: the group address, whether the object sends on it and whether
# it acknowledges it.
_Link = tuple[str, bool, bool]

_FLAGS = ("read", "write", "communication", "transmit", "update", "read_on_init")


@dataclass(frozen=True)
class ProjectRead:
    """A project read once for a comparison: its ``snapshot``, and what its devices are compared
    in detail from, so that a device that differs needs no reads of its own."""

    snapshot: ProjectSnapshot
    # The database row of each device by its id.
    rows: Mapping[int, Any]
    # The (group address id, is sending) of each link, by the group object's database id.
    links: Mapping[int, list[tuple[int, bool]]]
    # Each group address as it is shown, by its id.
    addresses: Mapping[int, str]

    def links_of(self, com_object_id: int) -> list[tuple[int, bool]]:
        return self.links.get(com_object_id, [])

    def address(self, group_address_id: int) -> str:
        """The group address as it is shown, "" for one the project does not have."""
        return self.addresses.get(group_address_id, "")


def read_project_snapshot(svc: ProjectService, pid: str, name: str) -> ProjectSnapshot:
    """The project ``pid`` as compared."""
    return read_project(svc, pid, name).snapshot


def read_project(svc: ProjectService, pid: str, name: str) -> ProjectRead:
    """The project ``pid`` as compared, with what its devices are compared in detail from."""
    gas = svc.group_addresses(pid)
    address = {g.id: g.text for g in gas}
    acknowledged = svc.acknowledged_links(pid)
    links: dict[int, list[_Link]] = {}
    link_ids: dict[int, list[tuple[int, bool]]] = {}
    for link in svc.device_links(pid):
        link_ids.setdefault(link.com_object_id, []).append(
            (link.group_address_id, link.is_sending)
        )
        links.setdefault(link.com_object_id, []).append(
            (
                address.get(link.group_address_id, ""),
                link.is_sending,
                (link.com_object_id, link.group_address_id) in acknowledged,
            )
        )
    flags_set = svc.com_object_flags_set(pid)
    rows = svc.devices(pid, with_contents=True)
    secure = svc.secure_commissioned_devices(pid)
    devices = tuple(_device(svc, pid, row, links, flags_set, secure) for row in rows)
    keys = svc.group_key_digests(pid)
    project = svc.project(pid)
    source = _SourceIds(project)
    ga_sources = svc.group_address_source_ids(pid)
    trees = _Trees(svc, pid, source, gas, devices)
    snapshot = ProjectSnapshot(
        name=name,
        devices=devices,
        group_addresses={
            g.text: GaSnap(
                address=g.text,
                name=g.name,
                dpt=_datapoint_type(g.datapoint_type),
                description=g.description,
                comment=g.comment,
                # Without a mode it is the automatic one.
                security=g.effective_security_mode or "Auto",
                own_security=g.security_mode or "Auto",
                key_digest=keys.get(g.id, ""),
                central=g.central,
                unfiltered=g.unfiltered,
                number=g.address,
                id=g.id,
                source_id=source(ga_sources.get(g.id, "")),
            )
            for g in gas
        },
        project_id=project.id,
        info={
            "name": project.name,
            "style": project.group_address_style,
            "comment": project.comment,
            "status": _status(project.completion_status),
        },
        group_ranges=tuple(trees.group_ranges),
        spaces=tuple(trees.spaces),
        functions=tuple(trees.functions),
        areas=tuple(trees.areas),
        lines=tuple(trees.lines),
        segments=tuple(trees.segments),
        trades=tuple(trees.trades),
        backbone=_backbone(svc.installation_attributes(pid)),
        backbone_key_digest=svc.backbone_key_digest(pid),
    )
    return ProjectRead(snapshot, {row.id: row for row in rows}, link_ids, address)


def _backbone(attributes: Mapping[str, str]) -> dict[str, str]:
    """The IP routing of the backbone, as the editor uses it: a value that is not set is the
    default one."""
    from xknxeditor.app.plugins.project.service_mixins.security_rules import _int_or
    from xknxeditor.proj.core.service import DEFAULT_LATENCY, DEFAULT_MULTICAST_ADDRESS

    latency = _int_or(attributes.get("IPRoutingLatencyTolerance"), DEFAULT_LATENCY)
    return {
        "multicast_address": attributes.get("IPRoutingMulticastAddress")
        or DEFAULT_MULTICAST_ADDRESS,
        "latency": str(latency),
        "security": attributes.get("IPRoutingBackboneSecurity") or "Auto",
    }


def _datapoint_type(stored: str | None) -> str:
    """The type as it is exported: early versions stored it as it was typed ("1.001")."""
    from xknxeditor.proj.core.dpt import normalize_datapoint_type

    try:
        return normalize_datapoint_type(stored) or ""
    except ValueError:
        return stored or ""


def _status(stored: str) -> str:
    """The "Status" of an element: without one it is the default, which is not exported."""
    from xknxeditor.proj.models import UNDEFINED_STATUS

    return stored or UNDEFINED_STATUS


class _SourceIds:
    """The ids elements have in the project file they were imported from, as an export of the
    project writes them: one given in the editor is stored without the id of the project."""

    def __init__(self, project: Project) -> None:
        self._project = project.original_project_id or project.id

    def __call__(self, stored: str) -> str:
        if not stored or stored.startswith("P-"):
            return stored
        return f"{self._project}-0_{stored}"


# What a segment has a place for from project/21 on; in earlier files a line has no segments.
_SEGMENT_TEXTS = ("name", "description", "comment", "status")


class _Trees:
    """The groups, topology, building parts, functions and trades of a project as compared,
    each item after the one it is in."""

    def __init__(
        self,
        svc: ProjectService,
        pid: str,
        source: _SourceIds,
        gas: Collection[GroupAddressInfo],
        devices: Collection[DeviceSnap],
    ) -> None:
        from xknxeditor.proj.core.addressing import GroupAddressStyle

        self.group_ranges: list[Item] = []
        self.areas: list[Item] = []
        self.lines: list[Item] = []
        self.segments: list[Item] = []
        self.spaces: list[Item] = []
        self.functions: list[Item] = []
        self.trades: list[Item] = []
        self._source = source
        self._gas = {g.id: g for g in gas}
        self._devices = {d.id: d for d in devices}
        project = svc.project(pid)
        self._style = GroupAddressStyle(project.group_address_style)
        version = project.schema_version
        self._without_segments = version.isdecimal() and int(version) < 21
        # The lines as shown, by their id.
        self._line_texts: dict[int, str] = {}
        for installation in svc.installations(pid, with_contents=True):
            self._add_topology(installation)
            ranges = _children(installation.group_ranges, lambda r: r.range_start)
            self._add_ranges(ranges, None, "", 0)
            spaces = _children(installation.spaces, lambda s: (s.order, s.id))
            self._add_spaces(spaces, None, "")
            trades = _children(installation.trades, lambda t: (t.order, t.id))
            self._add_trades(trades, None, "")

    def _add_ranges(
        self,
        below: Mapping[int | None, list[GroupRange]],
        parent: int | None,
        location: str,
        level: int,
    ) -> None:
        from xknxeditor.proj.core.addressing import format_group_range, numbered_start

        for row in below.get(parent, ()):
            key = format_group_range(row.range_start, self._style, level)
            # Its number in the group above it, which stays when that one gets another number.
            # In the Free style a group is its range.
            place = key.rsplit("/", 1)[-1]
            if not key:
                place = key = f"{numbered_start(row.range_start)}-{row.range_end}"
            self.group_ranges.append(
                Item(
                    key=key,
                    place=place,
                    numbered=True,
                    label=row.name,
                    fields={
                        "name": row.name,
                        "description": row.description,
                        "comment": row.comment,
                        "security": row.security_mode or "Auto",
                        "unfiltered": row.unfiltered,
                    },
                    id=row.id,
                    source_id=self._source(row.source_id),
                    parent=parent,
                    location=location,
                )
            )
            self._add_ranges(below, row.id, f"{key} {row.name}".strip(), level + 1)

    def _add_topology(self, installation: Installation) -> None:
        from xknxeditor.proj.core.medium import format_domain_address, medium_name

        def item(row: Area | Line | Segment, kind: str, **values: Any) -> Item:
            return Item(
                type=kind,
                numbered=True,
                label=row.name,
                id=row.id,
                source_id=self._source(row.source_id),
                **values,
            )

        def texts(row: Area | Line | Segment) -> dict[str, str | bool]:
            return {
                "name": row.name,
                "description": row.description,
                "comment": row.comment,
                "status": _status(row.completion_status),
            }

        for area in sorted(installation.areas, key=lambda a: a.address):
            number = str(area.address)
            self.areas.append(
                item(area, "area", key=number, place=number, fields=texts(area))
            )
            in_area = f"{number} {area.name}".strip()
            for line in sorted(area.lines, key=lambda x: x.address):
                address = f"{number}.{line.address}"
                in_line = f"{address} {line.name}".strip()
                self._line_texts[line.id] = in_line
                self.lines.append(
                    item(
                        line,
                        "line",
                        key=address,
                        place=str(line.address),
                        fields=texts(line),
                        parent=area.id,
                        location=in_area,
                    )
                )
                for segment in sorted(line.segments, key=lambda x: (x.number, x.id)):
                    medium = medium_name(segment.medium_type)
                    absent = self._without_segments and not segment.source_id
                    self.segments.append(
                        item(
                            segment,
                            "segment",
                            key=f"{address} ({segment.name or medium})",
                            place=str(segment.number),
                            fields={
                                **texts(segment),
                                "medium": medium,
                                "domain_address": format_domain_address(
                                    segment.medium_type, segment.domain_address
                                ),
                            },
                            parent=line.id,
                            location=in_line,
                            not_stored=frozenset(_SEGMENT_TEXTS if absent else ()),
                        )
                    )

    def _add_spaces(
        self, below: Mapping[int | None, list[Space]], parent: int | None, location: str
    ) -> None:
        for row in below.get(parent, ()):
            # As an export writes it.
            space_type = row.space_type or "Room"
            place = row.name or row.number or space_type
            path = _path(location, place)
            self.spaces.append(
                Item(
                    type=space_type,
                    key=path,
                    place=place,
                    fields={
                        "name": row.name,
                        "type": space_type,
                        "number": row.number,
                        "usage": row.usage,
                        "description": row.description,
                        "comment": row.comment,
                        "status": _status(row.completion_status),
                    },
                    id=row.id,
                    source_id=self._source(row.source_id),
                    parent=parent,
                    location=location,
                    line=row.default_line_id,
                    line_text=self._line_texts.get(row.default_line_id or 0, ""),
                )
            )
            for function in sorted(row.functions, key=lambda f: (f.order, f.id)):
                self._add_function(function, path)
            self._add_spaces(below, row.id, path)

    def _add_function(self, row: Function, location: str) -> None:
        from xknxeditor.proj.core.function_roles import function_roles

        links = [
            (link, self._gas[link.group_address_id])
            for link in sorted(row.group_addresses, key=lambda x: x.id)
            if link.group_address_id in self._gas
        ]
        # A link made in the editor stores no role: it gets the one an export writes.
        roles = function_roles(
            row.function_type, [(link.role, ga.datapoint_type) for link, ga in links]
        )
        place = row.name or row.function_type
        self.functions.append(
            Item(
                type=row.function_type,
                key=_path(location, place),
                place=place,
                fields={
                    "name": row.name,
                    "type": row.function_type,
                    "description": row.description,
                    "comment": row.comment,
                    "status": _status(row.completion_status),
                },
                id=row.id,
                source_id=self._source(row.source_id),
                parent=row.space_id,
                location=location,
                members=tuple(
                    Member(
                        ga.id,
                        ga.name or ga.text,
                        f"{ga.text} ({role})" if role else ga.text,
                        role,
                    )
                    for (_link, ga), role in zip(links, roles, strict=True)
                ),
            )
        )

    def _add_trades(
        self, below: Mapping[int | None, list[Trade]], parent: int | None, location: str
    ) -> None:
        for row in below.get(parent, ()):
            place = row.name or row.number
            path = _path(location, place)
            self.trades.append(
                Item(
                    key=path,
                    place=place,
                    fields={
                        "name": row.name,
                        "number": row.number,
                        "description": row.description,
                        "comment": row.comment,
                        "status": _status(row.completion_status),
                    },
                    id=row.id,
                    source_id=self._source(row.source_id),
                    parent=parent,
                    location=location,
                    members=tuple(
                        self._trade_device(self._devices[link.device_id])
                        for link in row.devices
                    ),
                )
            )
            self._add_trades(below, row.id, path)

    @staticmethod
    def _trade_device(device: DeviceSnap) -> Member:
        name = device.name or device.product or device.order
        return Member(device.id, name, device.ia or name)


def _path(location: str, name: str) -> str:
    return f"{location} > {name}" if location else name


def _children[T: (GroupRange, Space, Trade)](
    rows: Iterable[T], order: Callable[[T], Any]
) -> dict[int | None, list[T]]:
    """The rows of a tree by the id of the one they are in, in their order."""
    below: dict[int | None, list[T]] = {}
    for row in sorted(rows, key=order):
        below.setdefault(row.parent_id, []).append(row)
    return below


def _device(
    svc: ProjectService,
    pid: str,
    row: Any,
    links: dict[int, list[_Link]],
    flags_set: Mapping[int, Collection[str]],
    secure: Collection[int],
) -> DeviceSnap:
    from xknxeditor.app.device_info import serial_from_project, serial_text

    return DeviceSnap(
        ia=svc.individual_address(pid, row.id) or "",
        name=row.name,
        product=row.product_name or "",
        order=row.order_number or "",
        id=row.id,
        source_id=row.source_id or "",
        application=row.application_program_ref_id or "",
        location=location_text(row.space),
        settings=stored_settings(row, links, flags_set),
        product_ref=row.product_ref_id or "",
        description=row.description,
        comment=row.comment,
        status=_status(row.completion_status),
        serial=serial_text(serial_from_project(row.serial_number)) or "",
        secure=row.id in secure,
        space=row.space_id,
    )


def location_text(space: Any) -> str:
    """Where a device is placed: its space and the spaces above it ("House > Floor > Room")."""
    names: list[str] = []
    while space is not None:
        names.append(space.name or space.number)
        space = space.parent
    return " > ".join(reversed(names))


def stored_settings(
    row: Any,
    links: dict[int, list[_Link]],
    flags_set: Mapping[int, Collection[str]] | None = None,
) -> StoredSettings:
    """What the device ``row`` is built from: its parameters, module instances and group objects
    with their overrides, ``links`` and ``flags_set``, the flags its history says were set (both
    by the group object's database id).

    The editor and an import store the same device differently: a device added in the editor has
    neither its group objects' channels and resolved flags nor its modules' arguments, and names a
    group object by another id. So a group object is named as a project file names it, which keeps
    the instances of one module apart, and what an import works out counts as derived."""
    from xknxeditor.namespaces import unpadded_id
    from xknxeditor.proj.core.knxproj_export import (
        module_instance_of,
        module_instances_in,
        relidref,
    )

    chosen: dict[str, str] = {}
    derived: dict[str, str] = {}
    objects = list(_named_objects(row.com_objects))
    instances = {unpadded_id(relidref(mi.instance_id)) for mi in row.module_instances}
    # A project saved before module instances were stored has them only in its group objects.
    for name, _ in objects:
        instances.update(module_instances_in(name))
    for mi in row.module_instances:
        instance = unpadded_id(relidref(mi.instance_id))
        if mi.repeat_index:
            derived[f"repeat index {instance}"] = mi.repeat_index
        if mi.arguments:
            derived[f"arguments {instance}"] = _text(
                sorted(
                    (relidref(a.get("ref_id") or ""), a.get("value") or "")
                    for a in mi.arguments
                )
            )
    for p in row.parameters:
        ref = unpadded_id(p.ref_id)
        instance = module_instance_of(ref)
        # The value of a module instance the device no longer has is kept by the editor, but
        # is not part of a project file.
        values = derived if instance and instance not in instances else chosen
        values[f"{PARAMETER}{ref}"] = _text(
            [p.value, p.customized_text or None, p.grant_use_by_customer or None]
        )
    for name, co in objects:
        chosen[f"group object {name}"] = _text(_overrides(co))
        derived.update(_resolved_flags(name, co, (flags_set or {}).get(co.id, ())))
        if co.id in links:
            chosen[f"{LINKS}{name}"] = _text(_sending_first(links[co.id]))
    return StoredSettings(chosen, derived)


def _named_objects(com_objects: Iterable[Any]) -> Iterator[tuple[str, Any]]:
    """The group objects, each with its id in a project file. A file can have an object once for
    each of several channels, under the same id: those are told apart by the channel."""
    from xknxeditor.namespaces import unpadded_id
    from xknxeditor.proj.core.knxproj_export import relidref

    named = [
        (unpadded_id(relidref(co.instance_ref_id or co.ref_id)), co)
        for co in com_objects
    ]
    count = Counter(name for name, _ in named)
    for name, co in named:
        yield (f"{name} {co.channel_id or ''}" if count[name] > 1 else name), co


def _overrides(co: Any) -> dict[str, Any]:
    """What was set on the group object itself, without what it takes from the application."""
    values = {
        "text": co.text_override or None,
        "function text": co.function_text_override or None,
        "description": co.description_override or None,
        "priority": co.priority or None,
        "datapoint type": co.datapoint_type_override or None,
        **{flag: getattr(co, f"{flag}_flag_override") for flag in _FLAGS},
    }
    return {name: value for name, value in values.items() if value is not None}


def _resolved_flags(
    name: str, co: Any, flags_set: Collection[str]
) -> Iterator[tuple[str, str]]:
    """The group object's flags that are not stored as set on it. An import writes all six out as
    the application has them. Early versions did not store that a flag was set: it was where only
    some are there or the history says so (``flags_set``), and then it also counts against an
    object that has none."""
    flags = {
        flag: getattr(co, f"{flag}_flag")
        for flag in _FLAGS
        if getattr(co, f"{flag}_flag") is not None
    }
    own = {
        flag: value
        for flag, value in flags.items()
        if getattr(co, f"{flag}_flag_override") is None
    }
    for flag, value in own.items():
        yield f"{flag} flag {name}", str(value)
    resolved = len(flags) == len(_FLAGS)
    if resolved:
        own = {flag: v for flag, v in own.items() if f"{flag}_flag" in flags_set}
    if own or not resolved:
        yield f"flags set {name}", _text(own)


def _sending_first(links: list[_Link]) -> list[_Link]:
    """The links in a fixed order. An object always sends on one of its group addresses: on the
    first one where an older project marks none, as the export writes it."""
    if not any(sending for _, sending, _ in links):
        (address, _, acknowledged), *others = links
        links = [(address, True, acknowledged), *others]
    return sorted(links)


def _text(value: object) -> str:
    return json.dumps(value, sort_keys=True)
