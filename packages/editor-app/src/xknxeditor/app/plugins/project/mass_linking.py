"""The rules of the Mass Linker: which group address fits a group object, and the address and name
suggested for a pair of objects. The links themselves are made in :mod:`.object_linking`."""

from __future__ import annotations

import contextlib
import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, NamedTuple

from xknxeditor.app.device import address_order, device_label, object_size_text
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.proj.core.addressing import format_ga, parse_ga
from xknxeditor.proj.core.text_limits import MAX_NAME

if TYPE_CHECKING:
    from xknxeditor.app.device import ComObject, Device
    from xknxeditor.app.dpt import DPT
    from xknxeditor.proj.core.addressing import GroupAddressStyle
    from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo

GA_MAX_VALUE = 65535  # a KNX group address is a 16-bit value, 0 (0/0/0) is reserved.


class LinkStatus(StrEnum):
    """How well a group address fits an object."""

    UNMATCHED = "unmatched"  # no group address
    READY = "ready"
    AMBIGUOUS = "ambiguous"  # the user has to decide
    INCOMPATIBLE = "incompatible"  # only of another main type


@dataclass(frozen=True)
class LinkAddress:
    """A group address objects can be linked to."""

    ga_id: int
    value: int
    text: str
    name: str
    dpt: DPT


class Suggestion(NamedTuple):
    address: LinkAddress | None
    status: LinkStatus


class ObjectPair(NamedTuple):
    """Two objects to link through a new group address, and what the user typed for it."""

    source: str
    target: str | None  # None until one is chosen
    address: str
    name: str
    linked: bool  # left out, as the objects are linked already

    @property
    def needs_address(self) -> bool:
        """Whether the pair gets a new group address and none is typed."""
        return self.target is not None and not self.linked and not self.address.strip()


# -- objects and group addresses to choose from ----------------------------


def dpt_label(dpt: DPT) -> str:
    """Compact label of a data point type, e.g. '1.1' or '5', empty for an unknown one."""
    if not dpt.major:
        return ""
    return f"{dpt.major}.{dpt.minor}" if dpt.has_subtype else str(dpt.major)


def object_text(co: ComObject) -> str:
    """Distinguishable com-object label: number, name, function, DPT and size, so objects that
    share a channel name (e.g. several 'G: Schlafzimmer') can still be told apart by their function
    ('Switch', 'Status', ...) in lists/combos."""
    parts = [f"#{co.number}", co.name or "?"]
    if co.function_text and co.function_text != co.name:
        parts.append(co.function_text)
    if label := dpt_label(co.dpt):
        parts.append(label)
    if co.object_size:
        parts.append(object_size_text(co.object_size))
    return "  ".join(parts)


def all_objects(devices: Iterable[Device]) -> list[tuple[str, int, ComObject]]:
    """The visible objects of the ``devices`` with the device's address and name and its id,
    devices in address order and objects by number."""
    out: list[tuple[str, int, ComObject]] = []
    for device in sorted(devices, key=lambda d: address_order(d.individual_address)):
        label = device_label(device)
        for co in sorted(device.get_visible_com_objects(), key=lambda c: c.number):
            if co.db_id is not None:
                out.append((label, device.node_id, co))
    return out


def iter_group_addresses(nodes: Iterable[GroupRangeInfo]) -> Iterator[GroupAddressInfo]:
    for node in nodes:
        yield from iter_group_addresses(node.children)
        yield from node.group_addresses


def link_addresses(tree: Iterable[GroupRangeInfo]) -> list[LinkAddress]:
    """Every group address of the ``tree`` by its value."""
    out = [
        LinkAddress(
            ga.id, ga.address, ga.text, ga.name, dpt_from_token(ga.datapoint_type)
        )
        for ga in iter_group_addresses(tree)
    ]
    out.sort(key=lambda address: address.value)
    return out


# -- an object and an existing group address -------------------------------


def link_status(co: ComObject, address: LinkAddress | None) -> LinkStatus:
    """How well ``address`` fits by its type. To decide by the user: a main type that is unknown,
    or two different subtypes, as a status 1.011 on a switching address 1.001."""
    if address is None:
        return LinkStatus.UNMATCHED
    ours, theirs = co.dpt, address.dpt
    if not ours.major or not theirs.major:
        return LinkStatus.AMBIGUOUS
    if ours.major != theirs.major:
        return LinkStatus.INCOMPATIBLE
    if ours.has_subtype and theirs.has_subtype and ours.minor != theirs.minor:
        return LinkStatus.AMBIGUOUS
    return LinkStatus.READY


def suggest_links(
    objects: Sequence[ComObject], addresses: Iterable[LinkAddress]
) -> list[Suggestion]:
    """The best existing group address for each object by name, constrained by the main type.

    Names compare by their words (case, punctuation and spacing aside), and an exact name wins
    over one that holds the other. ``AMBIGUOUS``: the types do not tell, or several addresses fit
    equally well, of which the first one is suggested. ``INCOMPATIBLE``: the name only matches
    addresses of another main type, and none of them is suggested."""
    if not objects:
        return []
    # Split into words once for all objects: a project has thousands of addresses.
    named = [(words, a) for a in addresses if (words := _words(a.name))]
    return [_suggest_link(co, named) for co in objects]


def _suggest_link(co: ComObject, named: list[tuple[str, LinkAddress]]) -> Suggestion:
    candidates = _named_like(_words(_match_text(co)), named)
    if not candidates:
        return Suggestion(None, LinkStatus.UNMATCHED)
    if not co.dpt.major:
        return Suggestion(candidates[0], LinkStatus.AMBIGUOUS)
    ready = [a for a in candidates if link_status(co, a) is LinkStatus.READY]
    if co.dpt.has_subtype:
        # Its own subtype before an address without one.
        ready = [a for a in ready if a.dpt.has_subtype] or ready
    if ready:
        return Suggestion(
            ready[0], LinkStatus.READY if len(ready) == 1 else LinkStatus.AMBIGUOUS
        )
    other_subtype = [a for a in candidates if a.dpt.major == co.dpt.major]
    unknown = [a for a in candidates if not a.dpt.major]
    for address in other_subtype + unknown:
        return Suggestion(address, LinkStatus.AMBIGUOUS)
    return Suggestion(None, LinkStatus.INCOMPATIBLE)


def _named_like(key: str, named: list[tuple[str, LinkAddress]]) -> list[LinkAddress]:
    """The addresses whose name has the words ``key``, else those where one holds the other."""
    if not key:
        return []
    exact = [a for words, a in named if words == key]
    # Substring matching only for names long enough to be meaningful (avoids "on"/"1" matching
    # half the project). A shorter address name ("WC") has to be a word of the object's.
    if exact or len(key) < 3:
        return exact
    return [a for words, a in named if key in words or _named_in(words, key)]


def _named_in(name: str, text: str) -> bool:
    """Whether the words ``text`` hold the address name ``name``, a short one as whole words."""
    return name in text if len(name) >= 3 else f" {name} " in f" {text} "


def _match_text(co: ComObject) -> str:
    """What an object is matched by: its name and its function ('B: Kanal B' 'Schalten'), as its
    row shows them, so the objects of one channel are told apart."""
    if co.function_text and co.function_text != co.name:
        return f"{co.name} {co.function_text}"
    return co.name


def _words(text: str) -> str:
    """``text`` in lower case with every run of punctuation and spaces one space, so
    'B: Kanal B-Schalten' and 'b kanal b schalten' compare equal."""
    return " ".join(re.findall(r"[^\W_]+", text.lower()))


def sequential_targets(
    existing: list[tuple[int, int]], start_value: int, count: int
) -> list[int | None]:
    """Assign the first ``count`` existing group addresses with value >= ``start_value``.

    ``existing`` is ``(raw_value, ga_id)`` pairs (any order). Returns a list of ``count`` ga-ids
    (``None`` once the existing addresses run out), taken in ascending raw-value order, so N
    objects link to the next N existing addresses from a chosen start, no manual ordering needed.
    """
    ordered = sorted(v for v in existing if v[0] >= start_value)
    ids = [ga_id for _value, ga_id in ordered]
    return [ids[i] if i < len(ids) else None for i in range(count)]


# -- a pair of objects and a new group address -----------------------------


def start_value(text: str, lowest: int, style: GroupAddressStyle) -> int | None:
    """The start address in ``text`` (``lowest`` when none is given), or None while it is no
    group address."""
    if not text.strip():
        return lowest
    try:
        return parse_ga(text, style)
    except ValueError:
        return None


def typed_values(pairs: Iterable[ObjectPair], style: GroupAddressStyle) -> set[int]:
    """The group addresses typed for the pairs that are not linked already."""
    values: set[int] = set()
    for pair in pairs:
        if not pair.linked and (typed := pair.address.strip()):
            with contextlib.suppress(ValueError, IndexError):
                values.add(parse_ga(typed, style))
    return values


def first_free_values(
    used: set[int], start: int, count: int, *, limit: int = GA_MAX_VALUE
) -> list[int]:
    """The next ``count`` group-address raw values >= ``max(start, 1)``, skipping ``used`` and 0.

    Mirrors the bulk linker's suggestion for object<->object links ("first available"
    address). ``used`` is not mutated, and already suggested values are skipped so a batch never
    proposes the same address twice. Never returns a value above ``limit`` (the 16-bit maximum):
    if the address space is exhausted, fewer than ``count`` values are returned.
    """
    taken = set(used)
    out: list[int] = []
    value = max(start, 1)
    while len(out) < count and value <= limit:
        if value not in taken:
            out.append(value)
            taken.add(value)
        value += 1
    return out


def suggest_pairs(
    pairs: Sequence[ObjectPair],
    existing: Iterable[tuple[int, str]],
    start: str,
    template: str,
    style: GroupAddressStyle,
) -> dict[int, tuple[str, str]]:
    """The group address and name suggested for each pair with a target that is not linked
    already, by its index. Each is empty where the user typed one.

    The addresses are the first free ones from ``start`` on, empty while that is no group address
    or when they run out. The names follow the ``template`` and differ from each other and from
    those of the ``existing`` group addresses, ``(value, name)`` each."""
    used = typed_values(pairs, style)
    # Lower case, so generated names stay unique across the whole project and the batch.
    names: set[str] = set()
    for value, name in existing:
        used.add(value)
        if key := name.strip().lower():
            names.add(key)
    for pair in pairs:
        if pair.target is not None and not pair.linked and (typed := pair.name.strip()):
            names.add(typed.lower())
    # Only pairs without a typed address take a free value, so a typed one leaves no gap.
    first = start_value(start, 1, style)
    need_address = [i for i, pair in enumerate(pairs) if pair.needs_address]
    values = (
        first_free_values(used, first, len(need_address)) if first is not None else []
    )
    address_of = {
        i: format_ga(value, style)
        for i, value in zip(need_address, values, strict=False)
    }
    out: dict[int, tuple[str, str]] = {}
    number = 0
    for i, pair in enumerate(pairs):
        if pair.target is None:
            continue
        number += 1
        if pair.linked:
            continue  # keeps its number, so the others keep theirs
        name = ""
        if not pair.name.strip():
            name = _unused_name(_from_template(template, pair, number), names)
            names.add(name.strip().lower())
        out[i] = (address_of.get(i, ""), name)
    return out


def _from_template(template: str, pair: ObjectPair, number: int) -> str:
    """The name the ``template`` gives the pair, that of its source while it is incomplete."""
    try:
        name = (template or "{source}").format(
            source=pair.source, target=pair.target, n=number
        )
    except (KeyError, IndexError, ValueError, AttributeError, TypeError):
        name = pair.source or f"GA {number}"
    return name[:MAX_NAME]


def _unused_name(name: str, taken: set[str]) -> str:
    """``name``, with "(2)", "(3)", ... where it is one of the lower-case ``taken`` names, no
    longer than a name may be."""
    unused, number = name, 1
    while unused.strip().lower() in taken:
        number += 1
        suffix = f" ({number})"
        unused = name[: MAX_NAME - len(suffix)] + suffix
    return unused
