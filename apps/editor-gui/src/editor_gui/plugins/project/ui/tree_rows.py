"""The keyboard of a panel's tree while names are edited with F2: once the name is stored (Enter) or
left as it was (Escape), the tree has the keyboard again, on the same element. The first Down (or
Up) then goes to the element that came next (or before) when F2 was pressed: a new name can sort
the renamed one to another place, and none is to be skipped."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.imgui_context import current_context
from editor_gui.widgets import tree

# How many frames the tree has to show the row that takes the keyboard (its tab may come to the
# front first).
_FRAMES = 10

# A row: its kind, its id and, for an element shown in several places, the place.
RowKey = tuple[Any, ...]


@dataclass
class _Renaming:
    row: RowKey
    before: RowKey | None
    after: RowKey | None
    # The item that had the keyboard once it was given back, None before.
    item: int | None = None


class TreeRows:
    """The rows of one tree. In each frame: :meth:`begin` in the tree's area, :meth:`row` before
    every row (:meth:`selected` before the one F2 renames), which asks
    :func:`~editor_gui.widgets.tree.keyboard_moved_here` right after it was drawn, :meth:`end`."""

    def __init__(self) -> None:
        # The last row, the one F2 renames and those beside it, found each frame.
        self._last: RowKey | None = None
        self._selected: RowKey | None = None
        self._before: RowKey | None = None
        self._after: RowKey | None = None
        self._renaming: _Renaming | None = None
        # Which of the rows beside the renamed one are shown.
        self._shown: set[RowKey] = set()
        self._found: set[RowKey] = set()
        # The row that takes the keyboard, whether it is selected then, and since which frame.
        self._target: RowKey | None = None
        self._selects = False
        self._since = 0
        # Whether a row took the keyboard in this frame.
        self._took = False
        # The panel the tree is in.
        self.panel = ""

    def rename(self) -> None:
        """F2 was pressed on the selected row (called in the tree's area, after its rows)."""
        self.panel = internal.get_current_window().root_window.name
        self._target = None
        row = self._selected
        if row is None:
            self._renaming = None
            return
        again = self._renaming
        if again is not None and again.row == row and self._is_back():
            # Its name is corrected at once: Down still goes on where the first one was.
            again.item = None
            return
        self._renaming = _Renaming(row, self._before, self._after)
        self._shown = {key for key in (self._before, self._after) if key is not None}

    def give_back(self) -> bool:
        """The name was edited: the tree takes the keyboard. Whether it does."""
        if self._renaming is None:
            return False
        self._take(self._renaming.row, selects=False)
        return True

    def _take(self, row: RowKey, *, selects: bool) -> None:
        self._target = row
        self._selects = selects
        self._since = imgui.get_frame_count()

    def _is_back(self) -> bool:
        """Whether the keyboard is still where it was given back."""
        return (
            self._renaming is not None
            and self._renaming.item == current_context().nav_id
        )

    def begin(self) -> None:
        self._last = self._selected = self._before = self._after = None
        self._found = set()
        self._took = False
        if self._target is not None and (
            imgui.get_frame_count() - self._since > _FRAMES
            # The user has gone on in another field.
            or current_context().active_id != 0
        ):
            self._target = self._renaming = None
        renaming = self._renaming
        if renaming is None:
            return
        if renaming.item is not None and not self._is_back():
            self._renaming = None
            return
        if self._target is None and not (
            renaming.item is not None and imgui.is_window_focused()
        ):
            return
        io = imgui.get_io()
        if io.key_ctrl or io.key_shift or io.key_alt or io.key_super:
            return
        for key, beside in (
            (imgui.Key.down_arrow, renaming.after),
            (imgui.Key.up_arrow, renaming.before),
        ):
            if imgui.is_key_pressed(key):
                if beside is not None and beside in self._shown:
                    # Instead of the row that is next now.
                    tree.cancel_arrow_key()
                    self._renaming = None
                    self._take(beside, selects=True)
                elif renaming.item == 0 and self._shown:
                    # Without a row imgui would go to the first one of the tree. The renamed one
                    # was the last in this direction; the other one still leads on.
                    tree.cancel_arrow_key()
                else:
                    self._renaming = None
                return

    def selected(self, row: RowKey) -> None:
        """The next row is ``row``, which F2 renames. The last one told so counts."""
        self._selected = row

    def row(self, row: RowKey) -> bool:
        """The next row is ``row``. Whether it takes the keyboard: it is drawn then wherever it
        is."""
        if self._last is not None and self._last == self._selected:
            self._after = row
        if row == self._selected:
            self._before, self._after = self._last, None
        self._last = row
        if self._renaming is not None and row in (
            self._renaming.before,
            self._renaming.after,
        ):
            self._found.add(row)
        takes = row == self._target
        tree.give_keyboard(self._selects if takes else None)
        if takes:
            self._target = None
            self._took = True
        return takes

    def rows(self, first: RowKey, last: RowKey) -> None:
        """The next rows, from ``first`` to ``last``, are out of view and none of them is
        selected or needed (:meth:`needed`, :meth:`wants`)."""
        self.row(first)
        self.row(last)

    def wants(self, row: RowKey) -> bool:
        """Whether ``row`` is to take the keyboard."""
        return row == self._target

    def needed(self, kind: str) -> set[int]:
        """The ids of the rows of this ``kind`` to be told one by one (:meth:`row`), also out of
        view: the one that is to take the keyboard, and those beside the renamed one."""
        renaming = self._renaming
        rows = (
            self._target,
            *((renaming.before, renaming.after) if renaming is not None else ()),
        )
        return {row[1] for row in rows if row is not None and row[0] == kind}

    def end(self, *, real: bool = True) -> None:
        """After the last row. ``real`` False: the rows are missing, as the project is busy."""
        tree.give_keyboard(None)
        if not real:
            self._since = imgui.get_frame_count()
            return
        self._shown = self._found
        if self._target is not None:
            # Not shown any more (a filter does not find its new name): the tree has the keyboard
            # all the same, and Down goes on from there.
            self._target = None
            self._took = True
            tree.focus_tree()
        if self._took and self._renaming is not None:
            self._renaming.item = current_context().nav_id
