"""The questions of the Group Addresses tree about the selected group addresses: whether several
are deleted, and which data type they get."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.group_address_selection import (
    places_of,
    shown_addresses,
)
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpt_select import dpt_combo

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service_mixins.group_addresses import (
        GroupRangeContents,
    )
    from xknxeditor.proj.core.service import GroupRangeInfo


class Question:
    """A dialog about some group addresses. Those deleted or moved elsewhere (over MCP) while it
    is open are taken out of it: another one may have their id by now."""

    def __init__(self) -> None:
        self._places: dict[int, tuple[int, int]] = {}
        self._tree: list[GroupRangeInfo] | None = None
        self._open = False

    def open(self, tree: list[GroupRangeInfo], ga_ids: Sequence[int]) -> None:
        """Ask about ``ga_ids``, from the next frame on."""
        places = places_of(tree, set(ga_ids))
        self._places = {i: places[i] for i in ga_ids if i in places}
        self._tree = tree
        self._open = bool(self._places)

    def cancel(self) -> None:
        self._places = {}
        self._open = False

    def _begin(
        self,
        title: str,
        tree: list[GroupRangeInfo],
        *,
        real: bool,
        width: float = QUESTION_WIDTH,
        height: float | None = None,
    ) -> list[int]:
        """Begin the dialog (its size as for ``begin_dialog``); the group addresses it is about,
        none when it does not show."""
        if real and self._places and tree is not self._tree:
            self._tree = tree
            now = places_of(tree, self._places)
            self._places = {i: p for i, p in self._places.items() if now.get(i) == p}
        if self._open:
            imgui.open_popup(title)
            self._open = False
        if not begin_dialog(title, width=width, height=height):
            return []
        if not self._places:
            imgui.close_current_popup()
            end_dialog()
        return list(self._places)

    def _close(self) -> None:
        self.cancel()
        imgui.close_current_popup()


def links_and_uses(links: int, used: int) -> None:
    """Tells how many links go with some group addresses, and how many of these something other
    than a group object uses."""
    imgui.text_wrapped(
        S.GA_DELETE_SEVERAL_LINKS(links).format(count=links)
        if links
        else S.GA_DELETE_SEVERAL_NO_LINKS
    )
    if used:
        imgui.text_wrapped(S.GA_DELETE_SEVERAL_USED(used).format(count=used))


def range_contents(contents: GroupRangeContents | None) -> None:
    """Asks whether a group is deleted, telling what goes with it (None: not known yet)."""
    if contents is None:
        imgui.text_wrapped(S.GA_FOLDER_DELETE_CONFIRM)
        return
    groups, count = contents.groups, len(contents.group_address_ids)
    if not groups and not count:
        imgui.text_wrapped(S.GA_FOLDER_DELETE_EMPTY)
        return
    imgui.text_wrapped(S.GA_FOLDER_DELETE_CONFIRM)
    if groups:
        imgui.text_wrapped(S.GA_FOLDER_DELETE_GROUPS(groups).format(count=groups))
    if not count:
        imgui.text_wrapped(S.GA_FOLDER_DELETE_NO_ADDRESSES)
        return
    imgui.text_wrapped(S.GA_FOLDER_DELETE_ADDRESSES(count).format(count=count))
    links_and_uses(contents.links, contents.used)


class DeleteQuestion(Question):
    """Asks before several group addresses are deleted, telling how many links go with them and
    how many something other than a group object uses."""

    def __init__(
        self,
        count_links: Callable[[Sequence[int]], int],
        on_delete: Callable[[Sequence[int]], object],
        count_used: Callable[[Sequence[int]], int] = lambda _i: 0,
    ) -> None:
        super().__init__()
        self._count_used = count_used
        self._count_links = count_links
        self._on_delete = on_delete
        # Of these group addresses in this tree, the links and those used: counting goes through
        # all links.
        self._counts: tuple[object, int, int] | None = None

    def render(self, tree: list[GroupRangeInfo], *, real: bool) -> None:
        ga_ids = self._begin(S.GA_DELETE_SEVERAL, tree, real=real)
        if not ga_ids:
            self._counts = None
            return
        if real and (self._counts is None or self._counts[0] is not tree):
            self._counts = (tree, self._count_links(ga_ids), self._count_used(ga_ids))
        count = len(ga_ids)
        imgui.text_wrapped(S.GA_DELETE_SEVERAL_CONFIRM(count).format(count=count))
        _, links, used = self._counts or (None, 0, 0)
        links_and_uses(links, used)
        clicked = dialog_buttons(S.CONTEXT_DELETE, S.BTN_CANCEL)
        if clicked == 0:
            self._on_delete(ga_ids)
        if clicked is not None:
            self._close()
        end_dialog()


class DataTypeQuestion(Question):
    """Asks for the data type one or several group addresses get. ``dpt_names`` are those of the
    master data ({} without it: the type is then typed)."""

    def __init__(
        self,
        dpt_names: Callable[[], Mapping[str, str]],
        on_set: Callable[[Sequence[int], str], object],
    ) -> None:
        super().__init__()
        self._dpt_names = dpt_names
        self._on_set = on_set
        self._type = ""
        # Nothing is set until a type is chosen: the group addresses may have different ones.
        self._chosen = False

    def open(self, tree: list[GroupRangeInfo], ga_ids: Sequence[int]) -> None:
        super().open(tree, ga_ids)
        types = {
            ga.datapoint_type or ""
            for _, ga in shown_addresses(tree, None)
            if ga.id in self._places
        }
        self._type = types.pop() if len(types) == 1 else ""
        self._chosen = False

    def render(self, tree: list[GroupRangeInfo], *, real: bool) -> None:
        ga_ids = self._begin(S.GA_SET_DATA_TYPE_TITLE, tree, real=real)
        if not ga_ids:
            return
        count = len(ga_ids)
        imgui.text_wrapped(S.GA_SEVERAL(count).format(count=count))
        names = self._dpt_names()
        imgui.set_next_item_width(-1.0)
        if names:
            changed, self._type = dpt_combo(
                "group_addresses_dpt", self._type, names, S.ML_FILTER_HINT
            )
        else:
            changed, self._type = imgui.input_text_with_hint(
                "##group_addresses_dpt", "DPST-1-1", self._type
            )
        self._chosen = self._chosen or changed
        clicked = dialog_buttons(S.BTN_OK, S.BTN_CANCEL, enabled=(self._chosen, True))
        if clicked == 0:
            self._on_set(ga_ids, self._type.strip())
        if clicked is not None:
            self._close()
        end_dialog()
