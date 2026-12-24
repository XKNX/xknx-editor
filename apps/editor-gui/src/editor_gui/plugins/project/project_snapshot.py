"""Read what a project comparison compares (see ``project_diff``) from a project, the open one
or another file opened read-only, so both sides are read alike."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from editor_gui.plugins.project.project_diff import (
    DeviceSnap,
    GaSnap,
    ProjectSnapshot,
    StoredSettings,
)

if TYPE_CHECKING:
    from xknxeditor.proj import ProjectService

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
    """The devices and group addresses of the project ``pid`` as compared."""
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
    devices = tuple(_device(svc, pid, row, links, flags_set) for row in rows)
    keys = svc.group_key_digests(pid)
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
            )
            for g in gas
        },
        project_id=svc.project(pid).id,
    )
    return ProjectRead(snapshot, {row.id: row for row in rows}, link_ids, address)


def _datapoint_type(stored: str | None) -> str:
    """The type as it is exported: early versions stored it as it was typed ("1.001")."""
    from xknxeditor.proj.core.dpt import normalize_datapoint_type

    try:
        return normalize_datapoint_type(stored) or ""
    except ValueError:
        return stored or ""


def _device(
    svc: ProjectService,
    pid: str,
    row: Any,
    links: dict[int, list[_Link]],
    flags_set: Mapping[int, Collection[str]],
) -> DeviceSnap:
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
        values[f"parameter {ref}"] = _text(
            [p.value, p.customized_text or None, p.grant_use_by_customer or None]
        )
    for name, co in objects:
        chosen[f"group object {name}"] = _text(_overrides(co))
        derived.update(_resolved_flags(name, co, (flags_set or {}).get(co.id, ())))
        if co.id in links:
            chosen[f"links {name}"] = _text(_sending_first(links[co.id]))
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
