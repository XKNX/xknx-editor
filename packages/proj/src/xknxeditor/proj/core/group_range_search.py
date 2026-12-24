"""Finding the folder of a group address among all folders of a project."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from heapq import heappop, heappush
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from xknxeditor.proj.models import GroupRange


class GroupRangeSearch:
    """Finds the smallest of ``ranges`` that contains an address.

    The folders are looked at once, when the search is made; finding an address then takes a
    binary search. Folders added or changed afterwards are not seen.

    Of several folders of the same size, the first in ``ranges`` is found, or the last with
    ``last_of_equal``. In a list with each parent before its children, these are the outermost
    and the innermost of folders with the same start and end.
    """

    def __init__(
        self, ranges: Sequence[GroupRange], *, last_of_equal: bool = False
    ) -> None:
        # (start, end, position), without folders that end before they start: they hold nothing.
        spans = sorted(
            (start, end, position)
            for position, group_range in enumerate(ranges)
            if (start := group_range.range_start) <= (end := group_range.range_end)
        )
        # From each of these addresses up to the next one, the same folder is found.
        self._starts = sorted(
            {start for start, _, _ in spans} | {end + 1 for _, end, _ in spans}
        )
        self._found: list[GroupRange | None] = []
        # The folders begun so far, the one to find on top: (size, rank among equals, end, position).
        begun: list[tuple[int, int, int, int]] = []
        following = 0
        for address in self._starts:
            while following < len(spans) and spans[following][0] == address:
                start, end, position = spans[following]
                rank = -position if last_of_equal else position
                heappush(begun, (end - start, rank, end, position))
                following += 1
            while begun and begun[0][2] < address:
                heappop(begun)
            self._found.append(ranges[begun[0][3]] if begun else None)

    def find(self, address: int) -> GroupRange | None:
        """The smallest folder that contains ``address``, ``None`` if no folder does."""
        index = bisect_right(self._starts, address) - 1
        return self._found[index] if index >= 0 else None
