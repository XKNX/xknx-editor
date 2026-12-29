"""Whether two group objects matched by their number (Replace Device) mean something else, as far
as their product data tells."""

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from enum import StrEnum

from xknxeditor.app.dpt import DPT

# A number, or a single capital letter that names a channel.
_CHANNEL = re.compile(r"\d+|(?<![^\W_])[A-P](?![^\W_])")


class Difference(StrEnum):
    """In what two group objects differ."""

    DATAPOINT_TYPE = "datapoint_type"
    DIRECTION = "direction"
    CHANNEL = "channel"


@dataclass(frozen=True)
class ObjectMeaning:
    """What a group object is in its product, without what the user changed on the device: its
    name and function, the datapoint types it can have (none: not known) and its flags."""

    texts: tuple[str, ...]
    datapoint_types: tuple[DPT, ...]
    transmits: bool
    writable: bool

    @property
    def only_sends(self) -> bool:
        return self.transmits and not self.writable

    @property
    def only_receives(self) -> bool:
        return self.writable and not self.transmits


@dataclass(frozen=True)
class MovedLinks:
    """Group addresses a replacement moved to a group object that differs from the old one."""

    old_object: str
    new_object: str
    group_addresses: tuple[str, ...]
    differences: tuple[Difference, ...]


def channel_numbers(texts: Iterable[str]) -> frozenset[int]:
    """The numbers in ``texts``; a single letter from A to P counts as one (A is 1)."""
    return frozenset(
        int(found) if found.isdecimal() else ord(found) - ord("A") + 1
        for text in texts
        for found in _CHANNEL.findall(text)
    )


def differences(old: ObjectMeaning, new: ObjectMeaning) -> tuple[Difference, ...]:
    """In what the objects differ. None found does not say that they mean the same: a product
    may not tell its datapoint types, or a wording not say what differs."""
    found: list[Difference] = []
    if not _types_fit(old.datapoint_types, new.datapoint_types):
        found.append(Difference.DATAPOINT_TYPE)
    if (old.only_sends and new.only_receives) or (old.only_receives and new.only_sends):
        found.append(Difference.DIRECTION)
    before, after = channel_numbers(old.texts), channel_numbers(new.texts)
    if before - after and after - before:
        found.append(Difference.CHANNEL)
    return tuple(found)


def _types_fit(old: Collection[DPT], new: Collection[DPT]) -> bool:
    """Whether a type of the one fits one of the other; an unknown one fits all."""
    known_old = [dpt for dpt in old if dpt.major]
    known_new = [dpt for dpt in new if dpt.major]
    if not known_old or not known_new:
        return True
    return any(_fits(a, b) for a in known_old for b in known_new)


def _fits(a: DPT, b: DPT) -> bool:
    """A main type without a subtype fits all its subtypes."""
    if a.major != b.major:
        return False
    return not (a.has_subtype and b.has_subtype) or a.minor == b.minor
