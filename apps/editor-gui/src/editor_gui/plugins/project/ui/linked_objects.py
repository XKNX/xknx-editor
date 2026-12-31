"""The list below the Group Addresses tree: the group objects linked with the selected group
address. A click opens the device; the menu of a row shows the object, lets it send on the group
address and removes its link, or the links of all rows selected."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

from imgui_bundle import imgui

from editor_gui.color import sending_green
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.paste_special import (
    delete_pressed,
    render_delete_item,
)
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.direction_icon import direction_icon
from editor_gui.widgets.dpi import px
from editor_gui.widgets.project_session import Reading
from editor_gui.widgets.strings import S as WIDGET_S
from editor_gui.widgets.tables import begin_data_table, table_header, table_header_menu
from editor_gui.widgets.text_util import text_clipped_tooltip
from editor_gui.widgets.tree import keyboard_moved_here, row_selectable
from xknxeditor.app.device import ComObjectFlags, object_direction

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import Assignment


@dataclass(frozen=True)
class LinkActions:
    """What the menu of a linked group object does. ``remove`` removes links (by id), all or none,
    and gives the reason it cannot; ``send`` lets an object send on a group address (both by id)
    where ``can_send``; ``show`` opens an object in the Group Objects tab."""

    remove: Callable[[Sequence[int]], str | None]
    send: Callable[[int, int], object]
    can_send: Callable[[int], bool]
    show: Callable[[int], object]


class ObjectNames(NamedTuple):
    """A group object as the list names it: its device's text and node id, its name, where it
    comes in the list (the device's place, the object's number), and its flags: the object's own,
    as they can change without a new list."""

    device: str
    name: str
    node_id: int
    order: tuple[int, int]
    flags: ComObjectFlags


class LinkSelection:
    """The links selected in the list: one with a click, several with Ctrl (Cmd on a Mac) and
    Shift or, for touch, with the items of their menu."""

    def __init__(self) -> None:
        self._order: tuple[int, ...] = ()
        # By link the group object: the id of a removed link may be another one's later.
        self._objects: dict[int, int] = {}
        self._chosen: set[int] = set()
        # The one chosen last without Shift: a range starts there.
        self._start: int | None = None

    @property
    def chosen(self) -> tuple[int, ...]:
        """The selected links in the order of the list."""
        return tuple(link for link in self._order if link in self._chosen)

    def update(self, links: Sequence[Assignment]) -> None:
        """Take over the rows of the list: links that are gone are no longer selected."""
        objects = {link.id: link.com_object_id for link in links}
        self._chosen = {
            link
            for link in self._chosen
            if link in objects and objects[link] == self._objects.get(link)
        }
        if self._start not in objects:
            self._start = None
        self._order, self._objects = tuple(objects), objects

    def taken_with(self, link: int) -> tuple[int, ...]:
        """What an action on the row ``link`` takes: all selected ones when it is one of
        several, else only itself."""
        chosen = self.chosen
        return chosen if len(chosen) > 1 and link in self._chosen else (link,)

    def choose(self, link: int) -> None:
        self._chosen, self._start = {link}, link

    def toggle(self, link: int) -> None:
        self._chosen ^= {link}
        self._start = link

    def extend(self, link: int, *, add: bool = False) -> None:
        """Select the range from the one chosen last without it to ``link``, in addition to what
        is selected with ``add``."""
        if self._start is None:
            self.choose(link)
            return
        first, last = sorted(map(self._order.index, (self._start, link)))
        found = set(self._order[first : last + 1])
        self._chosen = self._chosen | found if add else found

    @property
    def can_extend(self) -> bool:
        return self._start is not None


class RemoveLinksQuestion:
    """Asks before several links are removed. Those removed elsewhere (over MCP) while it is open
    are taken out of it."""

    def __init__(
        self,
        get_links: Callable[[int], list[Assignment]],
        reading: Reading,
        on_remove: Callable[[Sequence[int]], object],
    ) -> None:
        self._get_links = get_links
        self._reading = reading
        self._on_remove = on_remove
        self._ga_id = 0
        # By link the group object.
        self._links: dict[int, int] = {}
        self._open = False

    def open(self, ga_id: int, link_ids: Sequence[int]) -> None:
        """Ask about the links ``link_ids`` of the group address, from the next frame on."""
        objects = {link.id: link.com_object_id for link in self._get_links(ga_id)}
        self._ga_id = ga_id
        self._links = {i: objects[i] for i in link_ids if i in objects}
        self._open = bool(self._links)

    def cancel(self) -> None:
        self._links = {}
        self._open = False

    def render(self) -> None:
        if self._links:
            with self._reading() as real:
                now = self._get_links(self._ga_id)
            if real:
                left = {link.id: link.com_object_id for link in now}
                self._links = {i: o for i, o in self._links.items() if left.get(i) == o}
        if self._open:
            imgui.open_popup(S.GA_LINKS_REMOVE_TITLE)
            self._open = False
        if not begin_dialog(S.GA_LINKS_REMOVE_TITLE, width=QUESTION_WIDTH):
            return
        if not self._links:
            imgui.close_current_popup()
            end_dialog()
            return
        count = len(self._links)
        imgui.text_wrapped(S.GA_LINKS_REMOVE_CONFIRM(count).format(count=count))
        clicked = dialog_buttons(S.ML_REMOVE, S.BTN_CANCEL)
        if clicked == 0:
            self._on_remove(list(self._links))
        if clicked is not None:
            self.cancel()
            imgui.close_current_popup()
        end_dialog()


class LinkedObjectsList:
    """See the module. ``on_open_device`` opens a device (by node id) in the editor; without
    ``actions`` the rows have no menu."""

    def __init__(
        self,
        get_links: Callable[[int], list[Assignment]],
        get_names: Callable[[], Mapping[int, ObjectNames]],
        on_open_device: Callable[[int], None] | None,
        actions: LinkActions | None,
        reading: Reading,
        notify: Callable[[str], None],
    ) -> None:
        self._get_links = get_links
        self._get_names = get_names
        self._on_open_device = on_open_device
        self._actions = actions
        self._reading = reading
        self._notify = notify
        self._ga_id: int | None = None
        self._selection = LinkSelection()
        self._question = RemoveLinksQuestion(get_links, reading, self._remove_now)

    def forget_project(self) -> None:
        """Another project is open: its links have ids of their own."""
        self._ga_id = None
        self._selection = LinkSelection()
        self._question.cancel()

    def render_question(self) -> None:
        """The question before several links are removed; drawn also while no list is."""
        self._question.render()

    def sorted_links(self, ga_id: int) -> list[Assignment]:
        """The links of a group address by device and object number, those of unknown objects
        last."""
        names = self._get_names()
        unknown = (len(names), 0)
        return sorted(
            self._get_links(ga_id),
            key=lambda link: (
                names[link.com_object_id].order
                if link.com_object_id in names
                else unknown
            ),
        )

    def render(self, ga_id: int) -> None:
        """The list of the group address ``ga_id``, filling the rest of the panel."""
        self._ga_id = ga_id
        with self._reading() as real:
            links = self.sorted_links(ga_id)
        if real:
            self._selection.update(links)
        flags = (
            imgui.TableFlags_.borders_inner
            | imgui.TableFlags_.sizing_stretch_prop
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.reorderable
            # Fills the rest of the panel and scrolls under its header row.
            | imgui.TableFlags_.scroll_y
        )
        if not begin_data_table("##ga_linked_objects", 4, flags):
            return
        stretch = imgui.TableColumnFlags_.width_stretch
        fixed = imgui.TableColumnFlags_.width_fixed
        imgui.table_setup_column(S.GA_COL_DEVICE, stretch, 0.5)
        imgui.table_setup_column("#", fixed, px(36.0))
        imgui.table_setup_column(S.GA_COL_OBJECT, stretch, 0.4)
        imgui.table_setup_column(S.GA_COL_SENDING, fixed, px(20.0))
        # Manual header row so the terse "S" column can carry an explanatory tooltip.
        imgui.table_next_row(imgui.TableRowFlags_.headers)
        for column in range(4):
            imgui.table_set_column_index(column)
            table_header(imgui.table_get_column_name(column) or "")
            if column == 3 and imgui.is_item_hovered():
                imgui.set_tooltip(S.GA_COL_SENDING_TOOLTIP)
        table_header_menu()
        names = self._get_names()
        for link in links:
            self._render_row(link, names.get(link.com_object_id))
        chosen = self._selection.chosen
        if self._actions is not None and chosen and delete_pressed():
            self._remove(chosen)
        imgui.end_table()

    def _render_row(self, link: Assignment, names: ObjectNames | None) -> None:
        imgui.table_next_row()
        imgui.table_set_column_index(0)
        device = names.device if names is not None else "?"
        clicked = row_selectable(
            f"{device}##ga_asg{link.com_object_id}",
            link.id in self._selection.chosen,
            imgui.SelectableFlags_.span_all_columns,
        )[0]
        if clicked or keyboard_moved_here():
            self._choose(link.id, names.node_id if names and clicked else None)
        if names is not None and self._on_open_device and imgui.is_item_hovered():
            imgui.set_tooltip(S.GA_OBJECT_OPEN_TOOLTIP)
        if self._actions is not None:
            self._render_menu(self._actions, link, known=names is not None)
        imgui.table_set_column_index(1)
        imgui.text_disabled(str(names.order[1]) if names is not None else "")
        imgui.table_set_column_index(2)
        if names is not None:
            direction_icon(object_direction(names.flags))
        text_clipped_tooltip(names.name if names is not None else "?", disabled=True)
        imgui.table_set_column_index(3)
        if link.is_sending:
            # Font-safe accent marker (XKNX Sans has no U+2192 arrow glyph): the sending marker,
            # in the Group Objects table's colour.
            imgui.text_colored(sending_green(), "»")
            if imgui.is_item_hovered():
                imgui.set_tooltip(S.GA_COL_SENDING_TOOLTIP)

    def _choose(self, link_id: int, node_id: int | None) -> None:
        """The row was clicked (``node_id``: its device), or moved onto with the keyboard. With
        Ctrl it is added or taken out, with Shift the range up to it is selected; a click alone
        opens the device too."""
        io = imgui.get_io()
        ctrl = io.key_ctrl or io.key_super
        if io.key_shift:
            self._selection.extend(link_id, add=ctrl)
        elif ctrl:
            self._selection.toggle(link_id)
        else:
            self._selection.choose(link_id)
            if node_id is not None and self._on_open_device is not None:
                self._on_open_device(node_id)

    def _render_menu(
        self, actions: LinkActions, link: Assignment, *, known: bool
    ) -> None:
        """The menu of a row; on one of several selected ones only what acts on all of them.
        ``known``: whether the object's product data is there."""
        if not imgui.begin_popup_context_item(f"##ga_link_ctx{link.id}"):
            return
        taken = self._selection.taken_with(link.id)
        several = len(taken) > 1
        if not several:
            if imgui.menu_item(S.GA_LINK_SHOW_OBJECT, "", False, known)[0]:
                actions.show(link.com_object_id)
            can_send = not link.is_sending and actions.can_send(link.com_object_id)
            if imgui.menu_item(WIDGET_S.GA_SENDING, "", link.is_sending, can_send)[0]:
                actions.send(link.com_object_id, link.group_address_id)
            imgui.separator()
        self._render_selection_items(link.id)
        imgui.separator()
        if render_delete_item(S.GA_LINKS_REMOVE if several else S.GA_LINK_REMOVE):
            self._remove(taken)
        imgui.end_popup()

    def _render_selection_items(self, link_id: int) -> None:
        """What Ctrl+click and Shift+click do, for touch, which has no keys."""
        if link_id not in self._selection.chosen:
            if imgui.menu_item(S.GA_ADD_TO_SELECTION, "", False)[0]:
                self._selection.toggle(link_id)
        elif imgui.menu_item(S.GA_REMOVE_FROM_SELECTION, "", False)[0]:
            self._selection.toggle(link_id)
        can_extend = self._selection.can_extend
        if imgui.menu_item(S.GA_SELECT_UP_TO_HERE, "", False, can_extend)[0]:
            self._selection.extend(link_id)

    def _remove(self, link_ids: tuple[int, ...]) -> None:
        """Remove the links ("Remove Link" in their menu, or the Delete key); several after a
        question."""
        if len(link_ids) > 1 and self._ga_id is not None:
            self._question.open(self._ga_id, link_ids)
        else:
            self._remove_now(link_ids)

    def _remove_now(self, link_ids: Sequence[int]) -> None:
        if self._actions is not None and (reason := self._actions.remove(link_ids)):
            self._notify(reason)
