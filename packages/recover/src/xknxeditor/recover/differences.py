"""The places where a device holds other bytes than the values recovered for it would write."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from xknxeditor.prod.parser_v2.dynamic import DynamicUI
    from xknxeditor.prod.parser_v2.encode import StoredParameter, TypedPropertyKey

# A byte of a code segment (its id) or of a property (its key), with the offset in it.
Place = tuple["str | TypedPropertyKey", int]

# The parameters named at a byte at most: the members of a large union share one.
_NAMED = 5


@dataclass(frozen=True, slots=True)
class DifferingByte:
    """A byte the result counts as differing from the device."""

    offset: int
    # What the device holds, and what a download of the recovered values leaves there. Bits
    # the comparison leaves to the group communication tables are the device's in both.
    device: int
    planned: int
    # The code segment the byte is in, with its address where the product gives a fixed one,
    # or else the property of an interface object (addressed by index or by type).
    segment_id: str | None = None
    address: int | None = None
    object_index: int | None = None
    object_type: int | None = None
    occurrence: int = 0
    property_id: int | None = None
    # The texts (or names) of the parameters stored there, those in use first, and how many
    # there are beside them.
    parameters: tuple[str, ...] = ()
    more_parameters: int = 0
    # Whether what is stored there depends on the user's settings; else the product fixes it.
    # ``None``: no parameter is known there.
    setting: bool | None = None
    # The byte counts as no settings give the value stored there, whether or not the recovered
    # values would write the same byte.
    implausible: bool = False
    # The setting holding a number (of tiles, messages) whose further instances alone store
    # something there: the values found have no such instance, yet the device holds something.
    beyond: str | None = None


def differing_bytes(
    ui: DynamicUI,
    found: Mapping[Place, tuple[int, int]],
    implausible: Collection[Place],
    fixed: Mapping[str, str],
) -> tuple[DifferingByte, ...]:
    """The bytes ``found`` (what a download of ``ui`` leaves there and what the device holds)
    with what is stored there, memory first. ``fixed`` are the values the product gives the
    settings nobody can change, by the application's own param-ref ids."""
    stored = ui.parameters_stored_at(found)
    bases = _fixed_bases(ui)
    active = ui.active_parameter_ref_ids()
    places: list[DifferingByte] = []
    for place, (planned, device) in sorted(found.items(), key=_order):
        where, offset = place
        # Those in use first; the sort keeps the order otherwise.
        parameters = sorted(
            stored.get(place, []), key=lambda p: active.isdisjoint(p.ref_ids)
        )
        labels = list(dict.fromkeys(p.label for p in parameters if p.label))
        index = object_type = property_id = segment_id = address = None
        occurrence = 0
        if isinstance(where, str):
            segment_id = where
            base = bases.get(where)
            address = None if base is None else base + offset
        else:
            index, object_type, property_id, occurrence = where
        places.append(
            DifferingByte(
                offset=offset,
                device=device,
                planned=planned,
                segment_id=segment_id,
                address=address,
                object_index=index,
                object_type=object_type,
                occurrence=occurrence,
                property_id=property_id,
                parameters=tuple(labels[:_NAMED]),
                more_parameters=max(0, len(labels) - _NAMED),
                setting=_holds_setting(ui, parameters, fixed) if parameters else None,
                implausible=place in implausible,
            )
        )
    return tuple(places)


def _order(item: tuple[Place, object]) -> tuple[bool, tuple[int, ...] | str, int]:
    (where, offset), _ = item
    if isinstance(where, str):
        return False, where, offset
    return True, tuple(-1 if part is None else part for part in where), offset


def _fixed_bases(ui: DynamicUI) -> dict[str, int]:
    """The address of each absolute code segment (the user memory is an address space of its
    own, and a device places a relative segment itself)."""
    bases = ui.segment_base_addrs()
    return {
        segment_id: bases[segment_id]
        for segment_id, segment in ui.indexer.code_segments.items()
        if hasattr(segment, "address") and not getattr(segment, "user_memory", None)
    }


def _holds_setting(
    ui: DynamicUI, parameters: list[StoredParameter], fixed: Mapping[str, str]
) -> bool:
    """Whether what the ``parameters`` of a byte store there depends on the user's settings: one
    of them is no hidden parameter with a single fixed value, or two of them can take the same
    bits, so that a setting chooses between them."""
    taken = 0
    for parameter in parameters:
        if not parameter.ref_ids:
            # Nothing can show or write it.
            continue
        values = {fixed.get(ui.local_ref_id(ref)) for ref in parameter.ref_ids}
        if len(values) != 1 or None in values or taken & parameter.mask:
            return True
        taken |= parameter.mask
    return False
