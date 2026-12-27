"""Which telegrams a monitor shows by their addresses: only some group addresses or senders, or all
but some. The addresses are compared as numbers and by their kind, never as text, so 1/1/1 is not
1/1/10, and the device 1.1.1 not the group address 1/1/1."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum

from xknxeditor.app.plugins.monitor.frames import FrameInfo


class AddressKind(Enum):
    GROUP_ADDRESS = "group"
    # The device a telegram was sent by.
    DEVICE = "device"


@dataclass(frozen=True, slots=True)
class AddressFilter:
    """Show only the telegrams of an address, or (``hide``) all but those."""

    kind: AddressKind
    # The 16 bits of the address.
    address: int
    hide: bool = False


def frame_address(frame: FrameInfo | None, kind: AddressKind) -> int | None:
    """The address of ``kind`` a filter compares; ``None`` for a frame that has none, e.g. the
    group address of a telegram to a device."""
    if frame is None:
        return None
    if kind is AddressKind.DEVICE:
        return frame.source
    return frame.destination if frame.group_value else None


@dataclass(frozen=True, slots=True)
class AddressFilters:
    """The filters set in a monitor, in the order they were added. Several "only" filters of one
    kind add up; with both kinds, a telegram has to match one of each. What is hidden stays hidden
    in any case."""

    entries: tuple[AddressFilter, ...] = ()
    # The addresses of the entries, to look them up for thousands of telegrams.
    _addresses: dict[tuple[AddressKind, bool], frozenset[int]] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        addresses = {
            (kind, hide): frozenset(
                entry.address
                for entry in self.entries
                if entry.kind is kind and entry.hide is hide
            )
            for kind in AddressKind
            for hide in (False, True)
        }
        object.__setattr__(self, "_addresses", addresses)

    def __bool__(self) -> bool:
        return bool(self.entries)

    def __iter__(self) -> Iterator[AddressFilter]:
        return iter(self.entries)

    def __contains__(self, entry: object) -> bool:
        return entry in self.entries

    def adding(self, entry: AddressFilter) -> AddressFilters:
        return self if entry in self else AddressFilters((*self.entries, entry))

    def removing(self, entry: AddressFilter) -> AddressFilters:
        return AddressFilters(tuple(e for e in self.entries if e != entry))

    def passes(self, frame: FrameInfo | None) -> bool:
        """Whether a row with ``frame`` is shown (``None``: one that is no telegram, which only
        an "only" filter hides)."""
        for kind in AddressKind:
            address = frame_address(frame, kind)
            only = self._addresses[kind, False]
            if only and address not in only:
                return False
            if address in self._addresses[kind, True]:
                return False
        return True
