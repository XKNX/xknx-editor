"""Edits of the data points and tiles of a Gira project, beside the logic edits of the copy.

Each function reads the archive with its unsaved edits and returns the entries it writes; the
service lays them over the archive as more unsaved edits, so saving writes them with the logic.
A record keeps its bytes but the fields that change. A new link is made from the two files of an
existing link of the same kind, never written from scratch.
"""

from __future__ import annotations

import html
import re
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from xknxeditor.gira_x1.content import (
    Archive,
    Content,
    DataPoint,
    Link,
    Place,
    Slot,
    Tile,
    compare_names,
    entity_id,
    unique_name,
)

_BOM = b"\xef\xbb\xbf"
# Entries that hold no references to records: the libraries, and the copy of the whole project the
# Project Assistant keeps of a commissioning.
_BINARY = re.compile(r"/(filecontainers|logicnodecollection|projectzips)/")
_LOGICAL_NUMBER = re.compile(r"^(.*-)(\d+)$")
# What XML cannot hold, and tabs and line breaks, which are no part of a name.
_NOT_IN_A_NAME = re.compile("[\x00-\x1f\ud800-\udfff\ufffe\uffff]")


class EditError(ValueError):
    """An edit is refused; nothing was changed."""


@dataclass
class Edit:
    """The entries an edit writes (None: removed) and one message per change."""

    entries: dict[str, bytes | None] = field(default_factory=dict[str, "bytes | None"])
    messages: list[str] = field(default_factory=list[str])
    # Ids of the records it creates, by what they are.
    created: dict[str, str] = field(default_factory=dict[str, str])


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f0Z")


def _decode(raw: bytes) -> tuple[str, bytes, str]:
    if raw.startswith(_BOM):
        return raw[len(_BOM) :].decode("utf-8"), _BOM, "utf-8"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), b"", "utf-16"
    # UTF-16 without a byte order mark, told by the zero byte beside the first "<".
    if raw.startswith(b"<\x00"):
        return raw.decode("utf-16-le"), b"", "utf-16-le"
    if raw.startswith(b"\x00<"):
        return raw.decode("utf-16-be"), b"", "utf-16-be"
    return raw.decode("utf-8"), b"", "utf-8"


# A tag (its attributes may hold ">" inside quotes), or something that is no element.
_TAG = re.compile(
    r"<!--.*?-->|<\?.*?\?>|<!\[CDATA\[.*?\]\]>|<![^>]*>"
    r"|<(?P<close>/?)(?P<name>[^\s/>!?][^\s/>]*)"
    r"(?P<attributes>(?:\s+[^\s=/>]+\s*=\s*(?:\"[^\"]*\"|'[^']*'))*)\s*(?P<empty>/?)>",
    re.DOTALL,
)
_DECLARATION = re.compile(r"^\s*<\?xml[^>]*\?>")


@dataclass(frozen=True)
class _Span:
    start: int
    inner_start: int
    inner_end: int
    end: int
    name: str  # with its prefix
    attributes: str


def _span(text: str, path: Sequence[str]) -> _Span | None:
    """The first element at ``path`` (local names below the root element), or None."""
    wanted = list(path)
    names: list[str] = []
    opened: list[tuple[int, int, str, str]] = []
    for tag in _TAG.finditer(text):
        if tag.group("name") is None:
            continue
        local_name = tag.group("name").rsplit(":", 1)[-1]
        if tag.group("close"):
            if not opened:
                return None
            start, inner, name, attributes = opened.pop()
            names.pop()
            if names and [*names[1:], local_name] == wanted:
                return _Span(start, inner, tag.start(), tag.end(), name, attributes)
        elif tag.group("empty"):
            if names and [*names[1:], local_name] == wanted:
                end = tag.end()
                return _Span(
                    tag.start(),
                    end,
                    end,
                    end,
                    tag.group("name"),
                    tag.group("attributes"),
                )
        else:
            names.append(local_name)
            opened.append(
                (tag.start(), tag.end(), tag.group("name"), tag.group("attributes"))
            )
    return None


def _set_text(text: str, path: Sequence[str], value: str) -> str:
    span = _span(text, path)
    if span is None:
        raise EditError(f"the record has no field {'/'.join(path)}")
    if "<" in text[span.inner_start : span.inner_end]:
        raise EditError(f"{'/'.join(path)} is no text field")
    escaped = html.escape(value, quote=False)
    element = f"<{span.name}{span.attributes}>{escaped}</{span.name}>"
    return text[: span.start] + element + text[span.end :]


def _encoded(text: str, bom: bytes, encoding: str) -> bytes:
    try:
        ET.fromstring(_DECLARATION.sub("", text, count=1))
    except ET.ParseError as exc:
        raise EditError(f"the record could not be changed: {exc}") from exc
    out = text.encode(encoding)
    return bom + out if encoding == "utf-8" else out


def has_field(raw: bytes, name: str) -> bool:
    return _span(_decode(raw)[0], (name,)) is not None


def set_fields(raw: bytes, values: Mapping[str, str], *, touch: bool = True) -> bytes:
    """``raw`` with the text of the record's own field of each name replaced; the rest stays as
    it is.

    ``LastModified`` is set to now if the record has it and ``touch``.
    """
    text, bom, encoding = _decode(raw)
    wanted = dict(values)
    if touch and _span(text, ("LastModified",)) is not None:
        wanted.setdefault("LastModified", now())
    for name, value in wanted.items():
        text = _set_text(text, (name,), value)
    return _encoded(text, bom, encoding)


def _counted(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _xml_safe(value: str) -> str:
    value = value.strip()
    if not value:
        raise EditError("the name is empty")
    if _NOT_IN_A_NAME.search(value):
        # Quoted with escapes, as the characters themselves cannot be seen.
        raise EditError(f"the name {value!r} holds characters that cannot be stored")
    return value


def _replace_all(text: str, replacements: Mapping[str, str]) -> str:
    keys = sorted(replacements, key=len, reverse=True)
    pattern = re.compile("|".join(map(re.escape, keys)), re.IGNORECASE)
    lower = {k.lower(): v for k, v in replacements.items()}
    return pattern.sub(lambda m: lower[m.group(0).lower()], text)


def _clone_link(archive: Archive, link: Link, replacements: Mapping[str, str]) -> Edit:
    """A new link made from both files of ``link``, with paths and ids replaced."""
    files = archive.link_files.get(link.uid, ())
    if len(files) != 2:
        raise EditError(
            f"the link {link.file} to copy is stored {_counted(len(files), 'time')} instead of twice"
        )
    new_uid = str(uuid.uuid4())
    prefix = archive.root + "/"
    relative = {
        old[len(prefix) :]: new[len(prefix) :]
        for old, new in replacements.items()
        if old.startswith(prefix) and new.startswith(prefix)
    }
    mapping = {**relative, **replacements, link.uid: new_uid}
    edit = Edit()
    for file in files:
        target = _replace_all(file, mapping)
        if target in archive.names:
            raise EditError(f"{target} exists already")
        text, bom, encoding = _decode(archive.read(file))
        out = _replace_all(text, mapping).encode(encoding)
        edit.entries[target] = bom + out if encoding == "utf-8" else out
    return edit


def _merge(into: Edit, other: Edit) -> None:
    into.entries.update(other.entries)
    into.messages.extend(other.messages)


def _datapoint_links(archive: Archive, content: Content) -> list[tuple[Link, str, str]]:
    """Links from a slot of a tile to a KNX data point: (link under the slot, slot, data point)."""
    found: list[tuple[Link, str, str]] = []
    for tile in content.tiles.values():
        for slot in tile.slots:
            for link, target in archive.linked(slot.path, "knxdatapoints"):
                if entity_id(target) in content.datapoints:
                    found.append((link, slot.path, target))
    return found


def _slot_urn(archive: Archive, content: Content, dp: DataPoint) -> str:
    """The reference a slot keeps to ``dp``: the prefix of a linked slot and the data point's
    logical name."""
    if not dp.logical_name:
        raise EditError(f"the data point {dp.name!r} has no logical name")
    channel = dp.path.rsplit("/knxdatapoints/", 1)[0]
    prefixes: list[tuple[bool, str]] = []
    for tile in content.tiles.values():
        for slot in tile.slots:
            if ":" not in slot.urn or not slot.datapoints:
                continue
            same = any(
                content.datapoints[d].path.startswith(channel + "/")
                for d in slot.datapoints
                if d in content.datapoints
            )
            prefixes.append((same, slot.urn.rsplit(":", 1)[0]))
    if not prefixes:
        raise EditError(
            "no tile of this project is linked to a data point yet; link one in the Gira "
            "Project Assistant first, so its reference can be copied"
        )
    prefixes.sort(key=lambda p: not p[0])
    return f"{prefixes[0][1]}:{dp.logical_name}"


def rename_datapoints(
    archive: Archive, content: Content, names: Mapping[str, str]
) -> Edit:
    """Give the data points (by id) new names; only their ``EntityName`` changes.

    The logical name stays: tiles refer to a data point by it.
    """
    renamed = set(names)
    used = {dp.name for dp in content.datapoints.values() if dp.id not in renamed}
    edit = Edit()
    for dp_id, wanted in names.items():
        dp = content.datapoints.get(dp_id)
        if dp is None:
            raise EditError(f"no KNX data point with id {dp_id}")
        name = _xml_safe(wanted)
        if name in used:
            raise EditError(f"another data point is named {name!r}")
        used.add(name)
        if name == dp.name:
            continue
        edit.entries[dp.path + ".xml"] = set_fields(
            archive.read(dp.path + ".xml"), {"EntityName": name}
        )
        edit.messages.append(f"Renamed data point {dp.name!r} to {name!r}")
    return edit


def set_addresses(
    archive: Archive, dp: DataPoint, *, write: int | None, read: int | None
) -> Edit:
    """Change the group address the data point sends on (``write``) or reads from (``read``);
    None keeps it, 0 removes it. Listener addresses stay."""
    values: dict[str, str] = {}
    raw = archive.read(dp.path + ".xml")
    for address, current, field_name, operation in (
        (write, dp.write, "WriteGroupAddress", "WriteOperation"),
        (read, dp.read, "ReadGroupAddress", "ReadOperation"),
    ):
        if address is None or address == current:
            continue
        values[field_name] = str(address)
        if has_field(raw, operation):
            values[operation] = "true" if address else "false"
    edit = Edit()
    if values:
        edit.entries[dp.path + ".xml"] = set_fields(raw, values)
        edit.messages.append(f"Changed the group addresses of data point {dp.name!r}")
    return edit


def update_datapoint(
    archive: Archive,
    content: Content,
    dp: DataPoint,
    *,
    name: str | None = None,
    write: int | None = None,
    read: int | None = None,
) -> Edit:
    """Rename the data point and change its addresses in one edit (None keeps each)."""
    edit = Edit()
    if name is not None:
        edit = rename_datapoints(archive, content, {dp.id: name})
    _merge(
        edit, set_addresses(archive.overlaid(edit.entries), dp, write=write, read=read)
    )
    return edit


def take_project_names(
    archive: Archive,
    content: Content,
    project: Mapping[int, Sequence[str]],
    datapoints: Collection[str] | None = None,
    *,
    spacing: bool = True,
) -> Edit:
    """Rename the data points to the names of their group addresses in the KNX project
    (``project``: the names of each raw address there), as :func:`compare_names` proposes them.

    Only those whose name differs (``spacing``: also only in spaces); ``datapoints``: only these
    ids.
    """
    if datapoints is not None and (
        unknown := set(datapoints) - set(content.datapoints)
    ):
        raise EditError(f"no KNX data point with id {', '.join(sorted(unknown))}")
    statuses = {"different", "spacing"} if spacing else {"different"}
    chosen = [
        row
        for row in compare_names(content, project)
        if row.status in statuses
        and (datapoints is None or row.datapoint in datapoints)
    ]
    ids = {row.datapoint for row in chosen}
    used = {dp.name for dp in content.datapoints.values() if dp.id not in ids}
    names: dict[str, str] = {}
    for row in chosen:
        names[row.datapoint] = unique_name(row.project_name, used)
        used.add(names[row.datapoint])
    return rename_datapoints(archive, content, names)


def update_tile(
    archive: Archive,
    tile: Tile,
    *,
    name: str | None = None,
    icon: str | None = None,
    parameters: Mapping[str, str | bool | int | float] | None = None,
) -> Edit:
    """Rename a tile, change its icon or the values of its parameters."""
    out = archive.read(tile.path + ".xml")
    values: dict[str, str] = {}
    if name is not None and _xml_safe(name) != tile.name:
        values["EntityName"] = _xml_safe(name)
    if icon is not None and icon != tile.icon:
        values["IconId"] = icon
    known = {p.name: p for p in tile.parameters}
    changed = bool(values)
    for key, value in (parameters or {}).items():
        if key not in known:
            raise EditError(
                f"the tile has no parameter {key!r}; it has: {', '.join(sorted(known))}"
            )
        wanted = (
            ("True" if value else "False") if isinstance(value, bool) else str(value)
        )
        if wanted != known[key].value:
            if "***" in known[key].value and "***" in wanted:
                raise EditError(
                    f"the value of {key!r} is shown with *** in place of a secret; give the "
                    "whole value to change it"
                )
            out = _set_parameter(out, key, wanted)
            changed = True
    edit = Edit()
    if changed:
        edit.entries[tile.path + ".xml"] = set_fields(out, values)
        edit.messages.append(f"Changed tile {tile.name!r}")
    return edit


def _set_parameter(raw: bytes, name: str, value: str) -> bytes:
    text, bom, encoding = _decode(raw)
    return _encoded(_set_text(text, ("FunctionParameters", name), value), bom, encoding)


def _new_slot_link(
    archive: Archive,
    content: Content,
    slot_path: str,
    dp: DataPoint,
    template: tuple[Link, str, str] | None,
) -> Edit:
    if template is None:
        links = [
            t
            for t in _datapoint_links(archive, content)
            if len(archive.link_files.get(t[0].uid, ())) == 2
        ]
        if not links:
            raise EditError(
                "no tile of this project is linked to a data point yet; link one in the Gira "
                "Project Assistant first, so its link can be copied"
            )
        template = links[0]
    link, old_slot, old_dp = template
    return _clone_link(
        archive,
        link,
        {
            old_slot: slot_path,
            entity_id(old_slot): entity_id(slot_path),
            old_dp: dp.path,
            entity_id(old_dp): dp.id,
        },
    )


def _slot(tile: Tile, ref: str) -> Slot:
    """The slot of ``tile`` with the id or the name ``ref``; a name two slots have is refused."""
    for mode in ("id", "name", "any case"):
        found = [
            s
            for s in tile.slots
            if (mode == "id" and s.id == ref)
            or (mode == "name" and s.name == ref)
            or (mode == "any case" and s.name.casefold() == ref.casefold())
        ]
        if len(found) == 1:
            return found[0]
        if found:
            raise EditError(
                f"{len(found)} slots of {tile.name!r} are named {ref!r}; give its id: "
                + ", ".join(s.id for s in found)
            )
    raise EditError(
        f"the tile has no slot {ref!r}; it has: "
        + ", ".join(s.name for s in tile.slots)
    )


def link_datapoint(
    archive: Archive,
    content: Content,
    tile: Tile,
    slot_name: str,
    dp: DataPoint,
    *,
    replace: bool = False,
) -> Edit:
    """Link a KNX data point to a slot of a tile (an existing link only with ``replace``)."""
    slot = _slot(tile, slot_name)
    if slot.datapoints == (dp.id,):
        return Edit()
    linked = slot.datapoints or slot.others
    if linked and not replace:
        raise EditError(
            f"slot {slot.name!r} is linked to a data point already; replace it to link another"
        )
    own = [
        (link, slot.path, target)
        for link, target in archive.linked(slot.path, "knxdatapoints")
        if entity_id(target) in content.datapoints
    ]
    # Also links to data points without a group address; one may be stored below the data point
    # only.
    uids = {link.uid for link, target in archive.linked(slot.path) if target}
    if linked:
        uids |= {
            link.uid
            for owner in archive.links
            for link, target in archive.linked(owner, "datapointviews")
            if target == slot.path
        }
    edit = Edit()
    for uid in uids:
        for file in archive.link_files.get(uid, ()):
            edit.entries[file] = None
    template = next(
        (t for t in own if len(archive.link_files.get(t[0].uid, ())) == 2), None
    )
    _merge(edit, _new_slot_link(archive, content, slot.path, dp, template))
    edit.entries[slot.path + ".xml"] = set_fields(
        archive.read(slot.path + ".xml"),
        {"DataPointUrn": _slot_urn(archive, content, dp)},
    )
    edit.messages.append(
        f"Linked data point {dp.name!r} to slot {slot.name!r} of {tile.name!r}"
    )
    return edit


def create_tile(
    archive: Archive,
    content: Content,
    like: Tile,
    name: str,
    *,
    datapoints: Mapping[str, DataPoint] | None = None,
    location: Place | None = None,
) -> Edit:
    """A new tile as a copy of ``like``: its slots (linked to ``datapoints`` by slot id or name),
    its rooms, trades, devices and users (or only ``location`` as its room)."""
    name = _xml_safe(name)
    if any(t.name == name for t in content.tiles.values()):
        raise EditError(f"a tile named {name!r} exists already")
    given = {_slot(like, ref).id: dp for ref, dp in (datapoints or {}).items()}
    new_id = str(uuid.uuid4())
    new_path = like.path.rsplit("$", 1)[0] + "$" + new_id
    values = {"EntityId": new_id, "EntityName": name}
    created = now()
    raw = archive.read(like.path + ".xml")
    if has_field(raw, "Created"):
        values["Created"] = created
    number = _LOGICAL_NUMBER.match(like.logical_name)
    if number:
        taken = [
            int(m.group(2))
            for t in content.tiles.values()
            if (m := _LOGICAL_NUMBER.match(t.logical_name))
            and m.group(1) == number.group(1)
        ]
        values["LogicalName"] = f"{number.group(1)}{max(taken) + 1}"
    edit = Edit(created={"tile": new_id})
    edit.entries[new_path + ".xml"] = set_fields(raw, values)
    for slot in like.slots:
        slot_id = str(uuid.uuid4())
        slot_path = f"{new_path}/datapointviews/${slot_id}"
        slot_raw = archive.read(slot.path + ".xml")
        slot_values = {"EntityId": slot_id}
        dp = given.get(slot.id)
        if has_field(slot_raw, "DataPointUrn"):
            slot_values["DataPointUrn"] = _slot_urn(archive, content, dp) if dp else ""
        elif dp is not None:
            raise EditError(
                f"slot {slot.name!r} has no reference to a data point to set"
            )
        if has_field(slot_raw, "Created"):
            slot_values["Created"] = created
        edit.entries[slot_path + ".xml"] = set_fields(slot_raw, slot_values)
        if dp is not None:
            own = [
                (link, slot.path, target)
                for link, target in archive.linked(slot.path, "knxdatapoints")
                if entity_id(target) in content.datapoints
            ]
            _merge(
                edit,
                _new_slot_link(
                    archive, content, slot_path, dp, own[0] if own else None
                ),
            )
    for link, target in archive.linked(
        like.path, "locations", "trades", "devices", "users"
    ):
        if not target or (location is not None and link.kind == "locations"):
            continue
        _merge(edit, _clone_link(archive, link, {like.path: new_path, like.id: new_id}))
    if location is not None:
        _merge(edit, _location_link(archive, content, like, new_path, location))
    edit.messages.append(f"Created tile {name!r} as a copy of {like.name!r}")
    return edit


def _location_link(
    archive: Archive, content: Content, like: Tile, new_path: str, location: Place
) -> Edit:
    candidates = [like, *(t for t in content.tiles.values() if t.id != like.id)]
    for tile in candidates:
        for link, target in archive.linked(tile.path, "locations"):
            if target:
                return _clone_link(
                    archive,
                    link,
                    {
                        tile.path: new_path,
                        tile.id: entity_id(new_path),
                        target: location.path,
                        entity_id(target): location.id,
                    },
                )
    raise EditError(
        "no tile of this project is in a room yet; put one in a room in the Gira Project "
        "Assistant first, so its link can be copied"
    )


def _readable(raw: bytes) -> str:
    try:
        return _decode(raw)[0]
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def delete_tile(archive: Archive, tile: Tile) -> Edit:
    """Remove a tile with its slots and both files of each of its links; its data points stay.

    Refused while another record still names the tile or one of its slots.
    """
    below = tile.path + "/"
    removed = {tile.path + ".xml", *(n for n in archive.names if n.startswith(below))}
    for name in list(removed):
        if name.endswith(".assoc"):
            uid = entity_id(name[: -len(".assoc")])
            removed.update(archive.link_files.get(uid, ()))
    for links in archive.links.values():
        for link in links:
            target = archive.target(link)
            if target == tile.path or target.startswith(below):
                removed.update(archive.link_files.get(link.uid, (link.file,)))
    ids = {tile.id, *(s.id for s in tile.slots)}
    ids |= {entity_id(n[: -len(".assoc")]) for n in removed if n.endswith(".assoc")}
    pattern = re.compile("|".join(map(re.escape, ids)), re.IGNORECASE)
    still = [
        name
        for name in sorted(archive.names - removed)
        if not _BINARY.search(name) and pattern.search(_readable(archive.read(name)))
    ]
    if still:
        raise EditError(
            f"tile {tile.name!r} is still named by {_counted(len(still), 'other record')}, e.g. "
            + ", ".join(still[:3])
            + "; remove it in the Gira Project Assistant"
        )
    edit = Edit(entries=dict.fromkeys(sorted(removed)))
    edit.messages.append(
        f"Deleted tile {tile.name!r} with {_counted(len(tile.slots), 'slot')}"
    )
    return edit
