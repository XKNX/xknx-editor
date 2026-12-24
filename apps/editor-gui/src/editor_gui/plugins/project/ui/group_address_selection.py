"""Which group addresses are selected in the Group Addresses tree: one with a click, several with
Ctrl (Cmd on a Mac) and Shift or, for touch, with the items of their menu."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo

    # The tree as shown, and of each group in it the group addresses a filter leaves (None
    # without a filter).
    Matches = Mapping[int, Sequence[GroupAddressInfo]] | None

# Where a group address is: the id of its group, and its address.
_Place = tuple[int, int]


def shown_addresses(
    tree: Iterable[GroupRangeInfo], matches: Matches
) -> Iterator[tuple[GroupRangeInfo, GroupAddressInfo]]:
    """The group addresses of ``tree`` with their groups in the order shown, also those in closed
    groups, without those a filter hides."""
    for node in tree:
        if matches is not None and node.id not in matches:
            continue
        yield from (each for each in shown_addresses(node.children, matches))
        for ga in node.group_addresses if matches is None else matches[node.id]:
            yield node, ga


def places_of(
    tree: Iterable[GroupRangeInfo], ga_ids: Collection[int]
) -> dict[int, _Place]:
    """Where those of the group addresses ``ga_ids`` are that ``tree`` has."""
    return {
        ga.id: (node.id, ga.address)
        for node, ga in shown_addresses(tree, None)
        if ga.id in ga_ids
    }


class GroupAddressSelection:
    """The selected group addresses, ``lead`` being the one whose details show."""

    def __init__(self) -> None:
        self.lead: int | None = None
        # Where the selected ones are. Not looked up for a single one (None): it stays selected
        # wherever it moves.
        self._places: dict[int, _Place | None] = {}
        # The one chosen last without Shift: a range starts there.
        self._start: int | None = None
        self._tree: list[GroupRangeInfo] | None = None
        self._matches: Matches = None
        self._shown: tuple[int, ...] = ()
        self._shown_set: frozenset[int] = frozenset()
        self._current = False
        self._follow = False

    @property
    def shown(self) -> tuple[int, ...]:
        """The selected ones a filter does not hide, in the order shown."""
        if not self._current:
            self._current = True
            self._shown = self._find_shown()
            self._shown_set = frozenset(self._shown)
        return self._shown

    @property
    def shown_set(self) -> frozenset[int]:
        """As :attr:`shown`, to look one up."""
        _ = self.shown
        return self._shown_set

    def _find_shown(self) -> tuple[int, ...]:
        if not self._places:
            return ()
        if len(self._places) == 1 and self._matches is None:
            return tuple(self._places)
        rows = shown_addresses(self._tree or (), self._matches)
        return tuple(ga.id for _, ga in rows if ga.id in self._places)

    def taken_with(self, ga_id: int) -> tuple[int, ...]:
        """What an action on the group address ``ga_id`` takes: all selected ones shown when it
        is one of several, else only itself."""
        if len(self.shown) > 1 and ga_id in self._shown_set:
            return self._shown
        return (ga_id,)

    def clear(self) -> None:
        self._select((), None)
        self._start = None

    def choose(self, ga_id: int) -> None:
        """Select only ``ga_id``."""
        self._select((ga_id,), ga_id)
        self._start = ga_id

    def toggle(self, ga_id: int) -> None:
        """Add ``ga_id`` to the selection, or take it out."""
        if ga_id in self._places:
            left = [each for each in self._places if each != ga_id]
            lead = self.lead if self.lead in left else next(iter(left), None)
            self._select(left, lead)
        else:
            self._select((*self._places, ga_id), ga_id)
        self._start = ga_id

    def extend(self, ga_id: int, *, add: bool = False) -> None:
        """Select the range, in the order shown, from the one chosen last without it to
        ``ga_id``, in addition to what is selected with ``add``. Without one shown, only
        ``ga_id``."""
        order = [ga.id for _, ga in shown_addresses(self._tree or (), self._matches)]
        try:
            ends = sorted((order.index(self._start or 0), order.index(ga_id)))
        except ValueError:
            self.choose(ga_id)
            return
        found = order[ends[0] : ends[1] + 1]
        self._select((*self._places, *found) if add else found, ga_id)

    def can_extend(self) -> bool:
        """Whether a range has a group address to start at."""
        return self._start is not None

    def _select(self, ga_ids: Iterable[int], lead: int | None) -> None:
        chosen = dict.fromkeys(ga_ids)
        self._places = (
            dict(places_of(self._tree or (), chosen)) if len(chosen) > 1 else {**chosen}
        )
        self.lead = lead
        self._current = False

    def follow(self) -> None:
        """The user moved the selected ones: they stay selected where they are now."""
        self._follow = True

    def update(self, tree: list[GroupRangeInfo], *, real: bool) -> None:
        """Take over the project's ``tree``: what was deleted since is no longer selected, nor
        what was moved elsewhere while several were. Nothing is known of the group addresses
        (not ``real``) while another thread holds the project."""
        if tree is self._tree or not real:
            return
        self._tree = tree
        self._current = False
        follow, self._follow = self._follow, False
        if not self._places:
            return
        now = places_of(tree, self._places)
        kept = {
            ga_id: now[ga_id]
            for ga_id, place in self._places.items()
            if ga_id in now and (follow or place is None or place == now[ga_id])
        }
        if len(kept) != len(self._places) and self.lead not in kept:
            self.lead = next(iter(kept), None)
        if self._start not in kept:
            self._start = self.lead
        self._places = kept if len(kept) > 1 else dict.fromkeys(kept)

    def filter(self, matches: Matches) -> None:
        """Take over what the filter leaves (None: no filter)."""
        if matches is not self._matches:
            self._matches = matches
            self._current = False
