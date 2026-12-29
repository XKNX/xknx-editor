"""The folders an import of group addresses finds or makes, in an open and in a new project."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from xknxeditor.proj.core.addressing import GroupAddressStyle, RangeNames, ranges_for
from xknxeditor.proj.core.group_range_search import free_gap

if TYPE_CHECKING:
    from xknxeditor.proj.core.ga_export import GaRange
    from xknxeditor.proj.models import GroupRange


class ImportFolders:
    """The folders of a group address import, as :class:`.ImportGroupAddresses` takes them in
    ``entries``: each with the position of its parent and the folder of the project it is.
    ``rows`` are the project's folders. ``descriptions`` are those the file has for the folders,
    by position."""

    def __init__(
        self, rows: list[GroupRange], style: GroupAddressStyle, names: RangeNames
    ) -> None:
        self.entries: list[list[Any]] = []
        self.descriptions: dict[int, str] = {}
        self._style = style
        self._names = names
        self._rows: list[GroupRange | None] = []
        self._windows = [(r.range_start, r.range_end) for r in rows]
        self._top_windows = [
            (r.range_start, r.range_end) for r in rows if r.parent_id is None
        ]
        self._children: dict[int | None, list[GroupRange]] = {}
        for row in rows:
            self._children.setdefault(row.parent_id, []).append(row)
        # Address 0 is reserved, so a range from 0 is the same as one from 1.
        self._positions: dict[tuple[int | None, int, int], int] = {}

    def add_file_range(self, group_range: GaRange, parent: int | None) -> None:
        """A folder of the file with those in it; ``parent`` is the position of the one it is in.
        A middle group goes below its main group wherever the file has it: earlier versions
        nested the middle groups below middle group 0, and so did their XML exports."""
        start, end = group_range.range_start, group_range.range_end
        if self._style is GroupAddressStyle.THREE_LEVEL:
            main, middle = ranges_for(max(1, start), self._style, self._names)
            if (max(1, start), end) == middle[:2] and (
                parent is not None
                or self._position(None, *main[:2]) is not None
                or self._row(None, *main[:2]) is not None
                or self._row(None, start, end) is None
            ):
                parent = self._add_default(main, None)
        if group_range.in_file:
            position = self._add(
                start, end, group_range.name, parent, group_range.security
            )
        else:
            level = ranges_for(max(1, start), self._style, self._names)[0]
            position = self._add_default(level, parent)
        if group_range.description:
            self.descriptions[position] = group_range.description
        for child in group_range.children:
            self.add_file_range(child, position)

    def add_missing(self, address: int) -> None:
        """The default folders a new group address gets, when no folder that can hold it does: in
        the three-level style a middle group, else any. In the Free style the new folder fills the
        free space between those at the top, as for an address added by hand."""
        three_level = self._style is GroupAddressStyle.THREE_LEVEL
        if any(
            start <= address <= end and not (three_level and end - start > 0xFF)
            for start, end in self._windows
        ):
            return
        if self._style is GroupAddressStyle.FREE:
            gap = free_gap(address, self._top_windows)
            self._add_default((*gap, self._names.free), None)
            return
        parent: int | None = None
        for level in ranges_for(address, self._style, self._names):
            parent = self._add_default(level, parent)

    def changed_descriptions(self) -> dict[int, str]:
        """Those of ``descriptions`` that are new: of new folders, and of folders of the project
        that have another one."""
        return {
            position: text
            for position, text in self.descriptions.items()
            if (row := self._rows[position]) is None or row.description != text
        }

    def _add_default(self, level: tuple[int, int, str], parent: int | None) -> int:
        """The folder ``level`` (see :func:`ranges_for`), named so only when it is new."""
        start, end, name = level
        position = self._position(parent, start, end)
        if position is not None:
            return position
        exists = self._row(parent, start, end) is not None
        return self._add(start, end, "" if exists else name, parent, None)

    def _add(
        self, start: int, end: int, name: str, parent: int | None, security: str | None
    ) -> int:
        position = self._position(parent, start, end)
        if position is not None:
            # Twice in the file, or made for a middle group before its main group came.
            entry = self.entries[position]
            entry[2] = name or entry[2]
            entry[4] = security or entry[4]
            return position
        position = len(self.entries)
        self._positions[parent, max(1, start), end] = position
        row = self._row(parent, start, end)
        if row is not None:
            start, end = row.range_start, row.range_end
        parent_start = None if parent is None else self.entries[parent][0]
        self.entries.append(
            [start, end, name, parent_start, security, parent, row and row.id]
        )
        self._rows.append(row)
        self._windows.append((start, end))
        if parent is None:
            self._top_windows.append((start, end))
        return position

    def _position(self, parent: int | None, start: int, end: int) -> int | None:
        return self._positions.get((parent, max(1, start), end))

    def _row(self, parent: int | None, start: int, end: int) -> GroupRange | None:
        """The project's folder with this span below the entry ``parent`` (None: at the top): the
        one directly there, else one deeper, where earlier versions put middle groups. Group 0
        can start at 0 or 1, and an earlier version left it an end one too low."""
        above = None if parent is None else self._rows[parent]
        if parent is not None and above is None:
            return None
        siblings = self._children.get(None if above is None else above.id, [])
        below = list(siblings) if above is not None else []
        for row in below:
            below += self._children.get(row.id, [])
        numbered = self._style is not GroupAddressStyle.FREE
        for rows in (siblings, below):
            for row in rows:
                if (row.range_start, row.range_end) == (start, end):
                    return row
            for row in rows if start <= 1 else ():
                ends = (end, end - 1) if numbered else (end,)
                if row.range_start <= 1 and row.range_end in ends:
                    return row
        return None
