"""Which branches of the project trees (Topology, Buildings, Group Addresses) the user opened or
closed, kept over a restart for each project.

It is kept on the computer, never in the project: one small settings file per project, named after
its GUID, so that two editors with different projects do not write the same file. Only branches that
differ from their state at the first start are stored. While the editor runs, imgui knows what is
open, also what only a filter or a jump to an element opened: that is never stored."""

from __future__ import annotations

import contextlib
import hashlib
import os
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, cast

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.widgets.project_session import Reading, never_busy
from xknxeditor.app.settings import load_settings, save_settings, settings_file

_FOLDER = "tree_branches"
# How many projects are remembered; the ones not used for the longest time go first.
MAX_PROJECTS = 100

# Every branch of a tree: its key, and whether it is open at the first start.
Branches = Iterable[tuple[str, bool]]


def branches_file(project: str) -> Path:
    """The file with the branches of the project with the GUID ``project``."""
    return settings_file(_name(project))


def _name(project: str) -> str:
    # Hashed: the GUID of an imported project is any text.
    key = hashlib.sha256(project.encode("utf-8", "surrogatepass")).hexdigest()
    return f"{_FOLDER}/{key[:24]}"


def _load(project: str, tree: str) -> set[str]:
    """The stored branches of the ``tree`` that differ from their first state; what is no list of
    texts counts as none. The project counts as used now."""
    path = branches_file(project)
    if not path.exists():
        return set()
    stored: Any = load_settings(_name(project)).get(tree)
    with contextlib.suppress(OSError):
        os.utime(path)
    if not isinstance(stored, list):
        return set()
    return {key for key in cast("list[Any]", stored) if isinstance(key, str)}


def _save(project: str, tree: str, changed: set[str]) -> None:
    path = branches_file(project)
    new = not path.exists()
    if new and not changed:
        return
    data = {} if new else load_settings(_name(project))
    if changed:
        data[tree] = sorted(changed)
    else:
        data.pop(tree, None)
    if save_settings(_name(project), data) and new:
        _forget_oldest(path)


def _forget_oldest(newest: Path) -> None:
    """Delete the files of the projects beyond ``MAX_PROJECTS``, never the ``newest``."""
    files: list[tuple[float, Path]] = []
    with contextlib.suppress(OSError):
        for file in newest.parent.glob("*.json"):
            # Another editor may delete it at the same time.
            with contextlib.suppress(OSError):
                if file != newest:
                    files.append((file.stat().st_mtime, file))
    files.sort(reverse=True)
    for _, file in files[MAX_PROJECTS - 1 :]:
        with contextlib.suppress(OSError):
            file.unlink()


class TreeBranches:
    """The branches of one ``tree``. In each frame: :meth:`begin`, :meth:`before` and
    :meth:`after` around every branch, :meth:`end`.

    ``get_project`` gives the GUID of the open project ("": none, nothing is stored then),
    ``get_state`` its session and its revision: in another session all branches are as stored for
    that project, and with another revision those of deleted elements are forgotten."""

    def __init__(
        self,
        tree: str,
        *,
        get_project: Callable[[], str] = str,
        get_state: Callable[[], tuple[int, int]] = lambda: (0, 0),
        reading: Reading = never_busy,
    ) -> None:
        self._tree = tree
        self._get_project = get_project
        self._get_state = get_state
        self._reading = reading
        self._project = ""
        self._state: tuple[int, int] | None = None
        # The branches the user left other than at the first start: what is stored.
        self._changed: set[str] = set()
        self._to_store = False
        # Whether each branch was open when it was drawn last. One missing here gets its state from
        # ``_changed``. A tree looks here first and calls :meth:`before` and :meth:`after` only
        # when there is something to do: it has thousands of branches in each frame.
        self.drawn: dict[str, bool] = {}
        # The imgui id of each of them.
        self._ids: dict[str, int] = {}
        self._get_branches: Callable[[], Branches] = tuple
        self._filtering = False

    def begin(
        self, get_branches: Callable[[], Branches], *, filtering: bool = False
    ) -> None:
        """``get_branches`` reads all branches of the project, also those not shown. ``filtering``:
        a filter opens what it finds."""
        self._get_branches = get_branches
        self._filtering = filtering
        state = self._get_state()
        if state == self._state:
            return
        switched = self._state is None or self._state[0] != state[0]
        with self._reading() as real:
            if not real:
                if switched:
                    # Nothing done meanwhile belongs to the project before.
                    self._project, self._state = "", None
                return
            project = self._get_project()
            if switched:
                self._changed = _load(project, self._tree) if project else set()
                self._to_store = False
                self.drawn.clear()
            elif project != self._project:
                self._to_store = True
            self._project = project
            self._state = state
            self._forget_deleted()

    def _forget_deleted(self) -> None:
        """A new element can get the id of a deleted one: it is as at the first start."""
        if not self._changed and not self.drawn:
            return
        existing = {key for key, _ in self._get_branches()}
        if not self._changed <= existing:
            self._changed &= existing
            self._to_store = True
        for key in self.drawn.keys() - existing:
            del self.drawn[key], self._ids[key]

    def before(self, key: str, *, first: bool, reveal: bool = False) -> None:
        """Right before the branch ``key`` is drawn, which is open at the ``first`` start or not;
        needed for one that is not in ``drawn`` and with ``reveal``.
        ``reveal``: it is opened now, by a filter or to show an element in it."""
        if reveal:
            imgui.set_next_item_open(True, imgui.Cond_.always)
        elif key not in self.drawn:
            imgui.set_next_item_open(
                first != (key in self._changed), imgui.Cond_.always
            )

    def after(
        self, key: str, opened: bool, *, first: bool, reveal: bool = False
    ) -> None:
        """Right after the branch was drawn: whether it is ``opened`` now; needed when ``drawn``
        says otherwise. The others as for :meth:`before`."""
        last = self.drawn.get(key)
        if last == opened:
            return
        ident = imgui.get_item_id()
        if last is not None and not reveal:
            if imgui.is_item_toggled_open():
                if opened == first:
                    self._changed.discard(key)
                else:
                    self._changed.add(key)
                self._to_store = True
            elif self._ids[key] != ident:
                # Moved below another branch, imgui knows it by another id. As it was from the next
                # frame on.
                imgui.get_state_storage().set_int(ident, int(last))
                opened = last
        self.drawn[key] = opened
        self._ids[key] = ident

    def end(self) -> None:
        """After the last branch: store what the user changed."""
        if self._to_store and self._project:
            _save(self._project, self._tree, self._changed)
        self._to_store = False

    def render_menu_items(self) -> None:
        """ "Expand All" and "Collapse All" in a context menu of the tree; gray while a filter opens
        what it finds."""
        enabled = not self._filtering
        if imgui.menu_item(S.PLUGIN_PARAMS_EXPAND_ALL, "", False, enabled)[0]:
            self._set_all(True)
        if imgui.menu_item(S.PLUGIN_PARAMS_COLLAPSE_ALL, "", False, enabled)[0]:
            self._set_all(False)

    def _set_all(self, opened: bool) -> None:
        with self._reading() as real:
            if not real:
                return
            self._changed = {
                key for key, first in self._get_branches() if first != opened
            }
        self.drawn.clear()
        self._to_store = True
