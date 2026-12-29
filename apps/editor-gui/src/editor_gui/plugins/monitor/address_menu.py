"""From an address in the Monitor to its group address or device in the project: the entries of the
context menus, and the menu of a table whose rows have one address each."""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.plugins.monitor.strings import S
from editor_gui.widgets.menu_action import MenuAction, render_menu_actions
from xknxeditor.app.plugins.base import PluginAPI
from xknxeditor.app.plugins.monitor.address_filter import AddressKind
from xknxeditor.app.plugins.monitor.formatting import ProjectIndex
from xknxeditor.app.plugins.monitor.frames import individual_address_text
from xknxeditor.app.plugins.monitor.project_places import devices_at, group_address_at

_RIGHT = imgui.MouseButton_.right


class Address(NamedTuple):
    kind: AddressKind
    # The 16 bits of the address.
    raw: int


class ProjectPlaces:
    """Shows the group address or the device of an address. Each call looks it up in the project
    as it is then: what the tables draw can be a few frames behind an edit."""

    def __init__(self, api: PluginAPI) -> None:
        self._api = api

    def _find(self, address: Address) -> tuple[int | None, str]:
        """The id of the group address or device, else why there is none to show."""
        project = self._api.project
        if address.kind is AddressKind.GROUP_ADDRESS:
            ga_id = group_address_at(project, address.raw)
            return ga_id, "" if ga_id is not None else S.SHOW_NO_GROUP_ADDRESS
        found = devices_at(project, address.raw)
        if len(found) == 1:
            return found[0], ""
        return None, S.SHOW_SEVERAL_DEVICES if found else S.SHOW_NO_DEVICE

    def why_not(self, address: Address) -> str:
        """Why the address cannot be shown, "" when it can. Also "" while another task holds the
        project, as nothing is known then: :meth:`show` looks again."""
        with self._api.project.reading() as real:
            return self._find(address)[1] if real else ""

    def show(self, address: Address) -> None:
        """Show the group address in its tree or the device in the Editor, else tell why not."""
        project = self._api.project
        with project.reading() as real:
            ident, why_not = self._find(address) if real else (None, S.SHOW_BUSY)
            if ident is None:
                self._api.tell_refused(why_not)
            elif address.kind is AddressKind.GROUP_ADDRESS:
                project.request_group_address(ident)
                project.focus_group_addresses()
            else:
                self._api.open_device(ident)


class ShowEntries:
    """The entries of an open context menu that show addresses in the project. Whether each can be
    shown is looked up when the menu opens, not in every frame."""

    def __init__(self, places: ProjectPlaces, addresses: Iterable[Address]) -> None:
        self._places = places
        # Each once: a telegram of a device to itself has the same address twice.
        self._entries = [
            (address, places.why_not(address)) for address in dict.fromkeys(addresses)
        ]

    def render(self, index: ProjectIndex) -> None:
        render_menu_actions(
            MenuAction(
                f"{self._label(address, index)}##show_{address.kind.value}_{address.raw}",
                lambda address=address: self._places.show(address),
                enabled=not why_not,
                why_not=why_not,
            )
            for address, why_not in self._entries
        )

    @staticmethod
    def _label(address: Address, index: ProjectIndex) -> str:
        if address.kind is AddressKind.DEVICE:
            return S.SHOW_DEVICE.format(address=individual_address_text(address.raw))
        return S.SHOW_GROUP_ADDRESS.format(
            address=index.group_address_text(address.raw)
        )


class RowMenu:
    """The context menu of a table whose rows have one address each. It belongs to the address the
    button was pressed on, as the rows can move before it is let go and while the menu is open."""

    def __init__(self, places: ProjectPlaces | None, popup: str) -> None:
        self._places = places
        self._popup = popup
        # The address pressed in this frame, and the one of the click that goes on.
        self._hit: Address | None = None
        self._pressed: Address | None = None
        self._entries: ShowEntries | None = None

    def note_row(self, address: Address) -> None:
        """Call right after the item that spans the row."""
        # As imgui's own context menus: also with a menu open.
        if imgui.is_mouse_clicked(_RIGHT) and imgui.is_item_hovered(
            imgui.HoveredFlags_.allow_when_blocked_by_popup
        ):
            self._hit = address

    def render(self, index: ProjectIndex) -> None:
        """Call after the table, in the window around it."""
        if imgui.is_mouse_clicked(_RIGHT):
            self._pressed = self._hit
        self._hit = None
        if imgui.is_mouse_released(_RIGHT):
            pressed, self._pressed = self._pressed, None
            if (
                pressed is not None
                and self._places is not None
                and not internal.is_mouse_drag_past_threshold(_RIGHT)
            ):
                self._entries = ShowEntries(self._places, [pressed])
                imgui.open_popup(self._popup)
        if self._entries is None or not imgui.begin_popup(self._popup):
            self._entries = None
            return
        self._entries.render(index)
        imgui.end_popup()
