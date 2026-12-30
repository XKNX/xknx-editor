"""The group objects linked with a group address, or with the group addresses of a building
function, as rows below their details. A click opens the device; the menu of a row shows the
object in its table."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.widgets.text_layout import text_width
from editor_gui.widgets.tree import node_label
from editor_gui.widgets.wrapping import wrap_lines, wrapped_text
from xknxeditor.app.plugins.project.messages import S as M

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import (
        FunctionAddress,
        LinkedGroupObject,
    )

# The most rows below one group address; the others are in the list of the Group Addresses tab.
MOST_ROWS = 10


@dataclass(frozen=True)
class LinkedObjectRows:
    """``of_function`` reads what a building function is linked with, ``of_address`` the group
    objects of a group address (each None while they cannot be read). ``beside_list`` tells that a
    group address was selected in the tree with the full list below it, which is not repeated.
    ``open_device`` opens a device (by node id), ``show_object`` a group object in its table and
    ``show_address`` a group address in its tree (both by id)."""

    of_function: Callable[[int], Sequence[FunctionAddress] | None]
    of_address: Callable[[int], Sequence[LinkedGroupObject] | None]
    beside_list: Callable[[int], bool]
    open_device: Callable[[int], object]
    show_object: Callable[[int], object]
    show_address: Callable[[int], object]

    def render(self, kind: str, element_id: int) -> None:
        """The rows of a function or a group address; nothing for other elements."""
        if kind == "function":
            addresses = self.of_function(element_id)
            if not addresses:
                return
            imgui.separator_text(S.LINKED_GROUP_OBJECTS)
            for index, address in enumerate(addresses):
                # A group address can be in a function twice, for two purposes.
                imgui.push_id(index)
                if index:
                    imgui.spacing()
                _wrapped(_address_text(address))
                imgui.indent()
                self._objects(address.group_address_id, address.objects)
                imgui.unindent()
                imgui.pop_id()
        elif kind == "group_address" and not self.beside_list(element_id):
            objects = self.of_address(element_id)
            if objects is not None:
                imgui.separator_text(S.LINKED_GROUP_OBJECTS)
                self._objects(element_id, objects)

    def _objects(self, ga_id: int, objects: Sequence[LinkedGroupObject]) -> None:
        if not objects:
            _wrapped(S.NO_LINKED_GROUP_OBJECT, disabled=True)
            return
        for linked in objects[:MOST_ROWS]:
            self._object(linked)
        more = len(objects) - MOST_ROWS
        if more > 0 and _link(
            S.MORE_IN_GROUP_ADDRESSES(more).format(count=more), "more"
        ):
            self.show_address(ga_id)

    def _object(self, linked: LinkedGroupObject) -> None:
        if not linked.loaded:
            # Such a device cannot be opened.
            _wrapped(linked.device_text)
            _wrapped(object_text(linked), disabled=True)
            return
        ident = f"linked{linked.com_object_id}"
        if _link(linked.device_text, ident):
            self.open_device(linked.node_id)
        if imgui.is_item_hovered():
            imgui.set_tooltip(S.GA_OBJECT_OPEN_TOOLTIP)
        if imgui.begin_popup_context_item(f"##{ident}_ctx"):
            known = linked.number is not None
            if imgui.menu_item(S.GA_LINK_SHOW_OBJECT, "", False, known)[0]:
                self.show_object(linked.com_object_id)
            imgui.end_popup()
        _wrapped(object_text(linked), disabled=True)


def _address_text(address: FunctionAddress) -> str:
    text = f"{address.address}  {address.name}".strip()
    return f"{text}  ({M.FUNCTION_ROLE(address.role)})" if address.role else text


def object_text(linked: LinkedGroupObject) -> str:
    """The number and name of a group object, and below them whether it sends and receives."""
    if linked.number is None:
        # Without the product data, flags the project does not store are not known either.
        lines = [S.LINKED_WITHOUT_PRODUCT_DATA]
        if not (linked.sends or linked.receives):
            return lines[0]
    else:
        lines = [f"{linked.number}  {linked.name}".strip()]
    return "\n".join([*lines, linked_direction(linked)])


def linked_direction(linked: LinkedGroupObject) -> str:
    if linked.sends:
        return S.LINKED_SENDS_AND_RECEIVES if linked.receives else S.LINKED_SENDS
    return S.LINKED_RECEIVES if linked.receives else S.LINKED_NO_DIRECTION


def _wrapped(text: str, *, disabled: bool = False) -> None:
    style = imgui.get_style()
    colour = imgui.Col_.text_disabled if disabled else imgui.Col_.text
    imgui.push_style_color(imgui.Col_.text, style.color_(colour))
    wrapped_text(text, imgui.get_content_region_avail().x)
    imgui.pop_style_color()


def _link(text: str, ident: str) -> bool:
    """``text`` as a link, wrapped where the panel is too narrow; whether it was clicked."""
    room = imgui.get_content_region_avail().x
    drawn = imgui.calc_text_size(text).x
    if drawn > room:
        # ImGui draws it without kerning, so not quite as wide as it is wrapped.
        text = "\n".join(wrap_lines(text, room * text_width(text) / drawn))
    return imgui.text_link(node_label(text, ident))
