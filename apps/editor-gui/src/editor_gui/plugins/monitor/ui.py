"""Monitor panel: Group Monitor, Bus Monitor and Bus Activity recordings, and a table of the
project's group addresses with their latest bus value. The Group Monitor and the group objects
have a command bar to write/read a group address (values decoded via the GA's DPT)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.monitor.address_menu import (
    Address,
    ProjectPlaces,
    RowMenu,
)
from editor_gui.plugins.monitor.command_history import Command, CommandHistory
from editor_gui.plugins.monitor.object_order import (
    ObjectColumn,
    ObjectOrder,
    Sorting,
    shown_type,
)
from editor_gui.plugins.monitor.statistics_view import StatisticsView
from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.table import TelegramView
from editor_gui.theme import status_color
from editor_gui.widgets.dpi import px
from editor_gui.widgets.dpt_value import DptValueInput, ValueKeys
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import button_width, same_line_if_fits, text_width
from editor_gui.widgets.project_session import GetSession, SessionWatch, one_session
from editor_gui.widgets.strings import S as WIDGET_S
from editor_gui.widgets.tab_request import Tab, TabRequest
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    row_selectable,
)
from editor_gui.widgets.tabs import begin_tab_bar
from editor_gui.widgets.text_util import text_clipped_tooltip
from editor_gui.widgets.type_choice import TypeChoice
from xknxeditor.app.plugins.monitor.address_filter import AddressKind
from xknxeditor.app.plugins.monitor.formatting import (
    ProjectIndex,
    dpt_code,
    dpt_text,
    type_origin_text,
)
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.word_search import Words, has_words, search_text, search_words

if TYPE_CHECKING:
    from xknxeditor.app.plugins.connection.service import ConnectionService
    from xknxeditor.app.plugins.monitor.records import MonitorRecord
    from xknxeditor.app.plugins.monitor.service import MonitorService
    from xknxeditor.app.plugins.project.service import GroupAddressInfo


# Room kept for a value field beside its label before both go to the next line, at 100 % scaling.
_VALUE_ROOM = 90.0
# The drop-down of the data point types, at 100 % scaling; narrower where the panel is.
_TYPE_WIDTH = 220.0
# The rows of the group objects keep their places this long after the mouse moved over them, in
# seconds: time to click the one it was moved to.
_AIM_TIME = 1.5


class MonitorPanel:
    def __init__(
        self,
        service: MonitorService,
        connection: ConnectionService,
        get_group_addresses: Callable[[], list[GroupAddressInfo]],
        get_index: Callable[[], ProjectIndex],
        notify: Callable[[str], None] | None = None,
        places: ProjectPlaces | None = None,
        saved_with_project: Callable[[], bool] | None = None,
        get_current_index: Callable[[], ProjectIndex] | None = None,
        get_session: GetSession = one_session,
    ) -> None:
        """``saved_with_project``: whether the Group Monitor's telegrams are kept in a file of the
        project. ``get_index`` can be a few frames behind an edit, ``get_current_index`` is not."""
        self._service = service
        self._connection = connection
        self._get_group_addresses = get_group_addresses
        self._get_index = get_index
        self._get_current_index = get_current_index or get_index
        self._views = {
            kind: TelegramView(
                kind,
                service,
                connection,
                notify,
                places,
                saved_with_project if kind is MonitorKind.GROUP else None,
                self._get_current_index,
            )
            for kind in MonitorKind
        }
        # Group Objects tab.
        self._selected: str | None = None
        self._row_menu = RowMenu(places, "##mon_objects_menu")
        self._write_value = DptValueInput("mon_value")
        self._write_type = TypeChoice("mon_type")
        self._filter = ""
        # The group addresses the filter finds: of which list, with which words.
        self._found: (
            tuple[list[GroupAddressInfo], Words, list[GroupAddressInfo]] | None
        ) = None
        self._order = ObjectOrder(service)
        # When the mouse was last moved over the table.
        self._aimed = -_AIM_TIME
        # Group Monitor command bar.
        self._cmd_address = ""
        self._cmd_value = DptValueInput("mon_cmd_value")
        self._cmd_type = TypeChoice("mon_cmd_type")
        self._cmd_focused: MonitorRecord | None = None
        self._cmd_history = CommandHistory()
        self._cmd_keys = ValueKeys()
        self._cmd_focus_address = False
        # Statistics tab (Group Monitor telegrams aggregated).
        self._statistics = StatisticsView(service, places)
        self._tab_request = TabRequest()
        self._session = SessionWatch(get_session)

    def _is_connected(self) -> bool:
        """Whether the command bars can send (also through Home Assistant's connection)."""
        return self._service.can_send()

    @property
    def monitor_extended(self) -> bool:
        return self._views[MonitorKind.GROUP].extended

    def set_monitor_extended(self, value: bool) -> None:
        for view in self._views.values():
            view.extended = value

    def set_layout_toggler(self, toggle: Callable[[], None]) -> None:
        """Wire the monitors' Compact/Extend toggle button (next to the filter)."""
        for view in self._views.values():
            view.set_layout_toggler(toggle)

    def toggle_monitor_extended(self) -> None:
        self.set_monitor_extended(not self.monitor_extended)

    def render(self) -> None:
        if not begin_tab_bar("##monitor_tabs"):
            return
        index = self._get_index()
        for tab in self.tabs():
            flags = self._tab_request.flags(tab.key)
            if imgui.begin_tab_item(f"{tab.label}###mon_tab_{tab.key}", None, flags)[0]:
                self._render_tab(tab.key, index)
                imgui.end_tab_item()
        imgui.end_tab_bar()

    def tabs(self) -> list[Tab]:
        """The tabs in their order."""
        return [
            Tab(MonitorKind.GROUP.value, S.MONITOR_TAB_GROUP),
            Tab(MonitorKind.BUS.value, S.MONITOR_TAB_BUS),
            Tab(MonitorKind.ACTIVITY.value, S.MONITOR_TAB_ACTIVITY),
            Tab("objects", S.MONITOR_TAB_GROUP_OBJECTS),
            Tab("statistics", S.MONITOR_TAB_STATISTICS),
        ]

    def open_tab(self, key: str) -> None:
        """Bring a tab to the front once the panel is shown."""
        self._tab_request.ask(key)

    def _render_tab(self, key: str, index: ProjectIndex) -> None:
        if key == "objects":
            self._render_group_objects()
        elif key == "statistics":
            self._statistics.render(index)
        else:
            kind = MonitorKind(key)
            bar = (
                (lambda: self._render_group_command_bar(index))
                if kind is MonitorKind.GROUP
                else None
            )
            self._views[kind].render(index, bar)

    # --- both command bars --------------------------------------------------

    def _drop_types_of_another_project(self) -> None:
        if self._session.switched():
            self._cmd_type.clear()
            self._write_type.clear()
            self._cmd_history.clear()

    @staticmethod
    def _render_type(
        choice: TypeChoice, value: DptValueInput, names: Mapping[str, str]
    ) -> None:
        """The drop-down of the type to send as, before the value of that type."""
        label = S.MONITOR_TYPE_LABEL
        same_line_if_fits(text_width(label) + px(_TYPE_WIDTH))
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(label)
        imgui.same_line()
        width = min(px(_TYPE_WIDTH), imgui.get_content_region_avail().x)
        if choice.render(names, width):
            # Nothing entered for another address or type is left.
            value.reset()

    # --- Group Monitor command bar -----------------------------------------

    def _render_group_command_bar(self, index: ProjectIndex) -> None:
        self._drop_types_of_another_project()
        self._prefill_from_selection(index)
        self._step_from_value()
        connected = self._is_connected()
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(S.MONITOR_ADDRESS_LABEL)
        imgui.same_line()
        imgui.set_next_item_width(px(90.0))
        if self._cmd_focus_address:
            self._cmd_focus_address = False
            imgui.set_keyboard_focus_here()
        _, self._cmd_address = imgui.input_text_with_hint(
            "##mon_cmd_address",
            S.MONITOR_ADDRESS_HINT,
            self._cmd_address,
            imgui.InputTextFlags_.callback_history,
            self._step_from_address,
        )
        imgui.set_item_tooltip(S.MONITOR_HISTORY_KEYS)
        # Only now: everything below goes by the text as it is after this frame's typing.
        raw = index.group_address_raw(self._cmd_address)
        entry = index.group_addresses.get(raw) if raw is not None else None
        invalid = raw is None and bool(self._cmd_address.strip())
        if entry is not None:
            kind = dpt_text(entry.dpt, index.type_names) or entry.name
            same_line_if_fits(text_width(kind))
            imgui.text_disabled(kind)
            if imgui.is_item_hovered():
                imgui.set_tooltip(entry.name)
        elif invalid:
            same_line_if_fits(text_width(S.MONITOR_INVALID_ADDRESS))
            imgui.text_colored(status_color("error"), S.MONITOR_INVALID_ADDRESS)
        given = (entry.dpt or None) if entry is not None else None
        token = None
        if raw is not None:
            token = self._cmd_type.follow(raw, given)
            if given is None:
                self._render_type(self._cmd_type, self._cmd_value, index.type_names)
                token = self._cmd_type.of(raw)
        # The value with its label; in the next line where the panel is narrow.
        same_line_if_fits(text_width(S.MONITOR_VALUE_LABEL) + px(_VALUE_ROOM))
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(S.MONITOR_VALUE_LABEL)
        imgui.same_line()
        submitted = False
        if token:
            submitted = self._cmd_value.render(
                token, index.formats, inline=True, keys=self._cmd_keys
            )
        else:
            imgui.text_disabled("-")
        if self._cmd_keys.focus:
            # The value brought back has no text field: the keys go on in that of the address.
            self._cmd_keys.focus = False
            self._cmd_focus_address = True
        address = index.group_address_text(raw) if raw is not None else ""
        protected = self._refusal(address) if raw is not None else ""
        same_line_if_fits(button_width(S.MONITOR_WRITE))
        can_write = (
            connected
            and token is not None
            and not protected
            and not self._cmd_type.replaced
            and self._cmd_value.can_write(token, index.formats)
        )
        imgui.begin_disabled(not can_write)
        write = imgui.button(f"{S.MONITOR_WRITE}##mon_cmd_write") or (
            submitted and can_write
        )
        imgui.end_disabled()
        if protected:
            imgui.set_item_tooltip(protected)
        elif invalid:
            imgui.set_item_tooltip(S.MONITOR_INVALID_ADDRESS)
        elif raw is None and connected:
            imgui.set_item_tooltip(S.MONITOR_UNKNOWN_ADDRESS)
        elif token is None and connected:
            imgui.set_item_tooltip(WIDGET_S.DPT_CHOOSE_TYPE)
        same_line_if_fits(button_width(S.MONITOR_READ))
        imgui.begin_disabled(not connected or raw is None or bool(protected))
        read = imgui.button(f"{S.MONITOR_READ}##mon_cmd_read")
        imgui.end_disabled()
        if invalid:
            imgui.set_item_tooltip(S.MONITOR_INVALID_ADDRESS)
        if protected:
            imgui.set_item_tooltip(protected)
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("warning"), protected)
            imgui.pop_text_wrap_pos()
        if not connected:
            same_line_if_fits(text_width(S.MONITOR_DISCONNECTED))
            imgui.text_disabled(S.MONITOR_DISCONNECTED)
        if self._cmd_value.error:
            imgui.text_colored(status_color("error"), self._cmd_value.error)
        if raw is None or not connected or protected:
            return
        if write:
            # The index can be a few frames behind an edit: not with the data point type of before,
            # nor with a chosen one where the project has one by now.
            current = self._get_current_index().group_addresses.get(raw)
            if ((current.dpt or None) if current is not None else None) != given:
                return
            payload = self._cmd_value.payload()
            if payload is not None and self._service.send_payload(address, payload):
                self._cmd_history.sent(self._entered(address, raw, token))
        if read and self._service.send_read(address):
            self._cmd_history.sent(self._entered(address, raw, token))

    def _entered(self, text: str, raw: int | None, token: str | None) -> Command:
        """What the command bar holds, with ``token`` the type counting for the address."""
        value = self._cmd_value.keep(token) if token else None
        return Command(text, raw, token, value)

    def _entered_now(self, index: ProjectIndex) -> Command:
        raw = index.group_address_raw(self._cmd_address)
        token = None
        if raw is not None:
            entry = index.group_addresses.get(raw)
            token = (entry.dpt if entry is not None else None) or self._cmd_type.of(raw)
        return self._entered(self._cmd_address, raw, token)

    def _step(self, older: bool) -> bool:
        """Show the command sent before (``older``) or after the one shown; False without one.
        Nothing is sent."""
        # Filled only once: not from an index that is a few frames behind an edit.
        index = self._get_current_index()
        command = self._cmd_history.step(older, self._entered_now(index))
        if command is None:
            return False
        raw = command.raw
        token = None
        self._cmd_address = command.text
        if raw is not None:
            entry = index.group_addresses.get(raw)
            given = (entry.dpt or None) if entry is not None else None
            token = given or command.token
            self._cmd_type.set(raw, command.token, given)
        self._cmd_value.bring_back(token, index.formats, command.value)
        self._cmd_history.shown(self._entered_now(index))
        return True

    def _step_from_address(self, data: imgui.InputTextCallbackData) -> int:
        """Up or Down in the address field, which keeps the keyboard and takes the new text."""
        self._cmd_address = str(data.buf)
        if self._step(older=data.event_key == imgui.Key.up_arrow):
            data.delete_chars(0, data.buf_text_len)
            data.insert_chars(0, self._cmd_address)
        return 0

    def _step_from_value(self) -> None:
        """Up or Down in the value field in the frame before. The field brought back is another
        one, so it is given the keyboard."""
        if (key := self._cmd_keys.take()) and self._step(older=key < 0):
            self._cmd_keys.focus = True

    def _prefill_from_selection(self, index: ProjectIndex) -> None:
        focused = self._views[MonitorKind.GROUP].focused
        if focused is None or focused is self._cmd_focused:
            return
        self._cmd_focused = focused
        frame = focused.frame
        if frame is None or not frame.group_value or frame.destination is None:
            return
        # Filled only once: not from an index that is a few frames behind an edit.
        index = self._get_current_index()
        self._cmd_address = index.group_address_text(frame.destination)
        payload = frame.value_payload
        entry = index.group_addresses.get(frame.destination)
        token = (entry.dpt if entry is not None else None) or self._cmd_type.of(
            frame.destination
        )
        if payload is None or not token:
            return
        self._cmd_value.set_payload(token, index.formats, payload)

    # --- Group Objects tab --------------------------------------------------

    def _render_group_objects(self) -> None:
        gas = self._get_group_addresses()
        if not gas:
            imgui.text_disabled(S.MONITOR_NO_GAS)
            return

        self._render_command_bar()
        self._filter = filter_box("##mon_filter", S.MONITOR_FILTER_HINT, self._filter)
        imgui.separator()
        self._render_table(self._matching(gas))
        self._row_menu.render(self._get_index())

    def _matching(self, gas: list[GroupAddressInfo]) -> list[GroupAddressInfo]:
        """Those the filter finds: the same list until something changes."""
        words = search_words(self._filter)
        if not words:
            return gas
        found = self._found
        if found is None or found[0] is not gas or found[1] != words:
            shown = [
                ga for ga in gas if has_words(words, search_text((ga.address, ga.name)))
            ]
            found = self._found = (gas, words, shown)
        return found[2]

    def _render_command_bar(self) -> None:
        self._drop_types_of_another_project()
        connected = self._is_connected()
        index = self._get_index()
        formats = index.formats
        # The selected group address while the project has it, and its type there.
        selected = self._group_address(self._selected)
        given = (selected.datapoint_type or None) if selected is not None else None
        token = None
        if selected is not None:
            token = self._write_type.follow(selected.address, given)
        protected = self._refusal(self._selected) if self._selected is not None else ""
        imgui.begin_disabled(not connected or self._selected is None)
        # The selected group address (set by clicking a table row), then the value to send.
        imgui.align_text_to_frame_padding()
        imgui.text(self._selected or "-")
        if selected is not None and given is None:
            self._render_type(self._write_type, self._write_value, index.type_names)
            token = self._write_type.of(selected.address)
        same_line_if_fits(text_width(S.MONITOR_VALUE_LABEL) + px(_VALUE_ROOM))
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(S.MONITOR_VALUE_LABEL)
        imgui.same_line()
        submitted = False
        if token:
            submitted = self._write_value.render(token, formats, inline=True)
        else:
            imgui.text_disabled("-")
        same_line_if_fits(button_width(S.MONITOR_WRITE))
        can_write = (
            not protected
            and not self._write_type.replaced
            and self._write_value.can_write(token, formats)
        )
        imgui.begin_disabled(not can_write)
        write = imgui.button(S.MONITOR_WRITE) or (submitted and can_write)
        imgui.end_disabled()
        if protected:
            imgui.set_item_tooltip(protected)
        elif selected is not None and token is None and connected:
            imgui.set_item_tooltip(WIDGET_S.DPT_CHOOSE_TYPE)
        same_line_if_fits(button_width(S.MONITOR_READ))
        imgui.begin_disabled(bool(protected))
        read = imgui.button(S.MONITOR_READ)
        imgui.end_disabled()
        if protected:
            imgui.set_item_tooltip(protected)
        imgui.end_disabled()
        if protected:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("warning"), protected)
            imgui.pop_text_wrap_pos()
        if not connected:
            # Right after the buttons, as in the other monitors.
            same_line_if_fits(text_width(S.MONITOR_DISCONNECTED))
            imgui.text_disabled(S.MONITOR_DISCONNECTED)
        if self._write_value.error:
            imgui.text_colored(status_color("error"), self._write_value.error)

        if self._selected is None or not connected or protected:
            return
        if write:
            payload = self._write_value.payload()
            if payload is not None:
                self._service.send_payload(self._selected, payload)
        if read:
            self._service.send_read(self._selected)

    def _render_table(self, gas: list[GroupAddressInfo]) -> None:
        flags = (
            imgui.TableFlags_.borders_inner
            | imgui.TableFlags_.sizing_stretch_prop
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.reorderable
            | imgui.TableFlags_.sortable
            # Not sorted at first, and again after the third click on a header.
            | imgui.TableFlags_.sort_tristate
        )
        # In the order of ``ObjectColumn``. The settings of the columns are stored by this id and
        # the position of the column: other columns need a new one.
        if not begin_data_table("##monitor_objects", len(ObjectColumn), flags):
            return
        stretch = imgui.TableColumnFlags_.width_stretch
        # The first click on it shows what changed last.
        newest_first = stretch | imgui.TableColumnFlags_.prefer_sort_descending
        imgui.table_setup_column(S.ACTIVITY_COL_ADDRESS, stretch, 0.15)
        imgui.table_setup_column(S.ACTIVITY_COL_NAME, stretch, 0.3)
        imgui.table_setup_column(S.ACTIVITY_COL_DPT, stretch, 0.13)
        imgui.table_setup_column(S.ACTIVITY_COL_VALUE, stretch, 0.22)
        imgui.table_setup_column(S.OBJECTS_COL_KIND, stretch, 0.1)
        imgui.table_setup_column(S.ACTIVITY_COL_TIME, newest_first, 0.1)
        data_table_headers()

        index = self._get_index()
        gas = self._order.rows(gas, index, self._sorting(), hold=self._aiming())
        clipper = imgui.ListClipper()
        clipper.begin(len(gas))
        while clipper.step():
            for i in range(clipper.display_start, clipper.display_end):
                ga = gas[i]
                imgui.table_next_row()
                imgui.table_set_column_index(0)
                if row_selectable(
                    f"{ga.address}##mon{ga.id}",
                    self._selected == ga.address,
                    imgui.SelectableFlags_.span_all_columns,
                )[0]:
                    self._selected = ga.address
                self._row_menu.note_row(Address(AddressKind.GROUP_ADDRESS, ga.raw))
                imgui.table_set_column_index(1)
                text_clipped_tooltip(ga.name)
                imgui.table_set_column_index(2)
                token, from_objects = shown_type(ga, index)
                text_clipped_tooltip(
                    type_origin_text(dpt_code(token), from_objects=from_objects),
                    disabled=True,
                )
                latest = self._service.latest_text(ga.address, token)
                if latest is None:
                    continue
                imgui.table_set_column_index(3)
                text_clipped_tooltip(latest[0])
                imgui.table_set_column_index(4)
                text_clipped_tooltip(self._kind_text(ga.address), disabled=True)
                imgui.table_set_column_index(5)
                text_clipped_tooltip(latest[1], disabled=True)

        imgui.end_table()

    def _kind_text(self, address: str) -> str:
        """Whether the latest value of ``address`` was sent or is the answer to a read."""
        value = self._service.latest(address)
        if value is None:
            return ""
        return S.MONITOR_WRITE if value.service == "Write" else S.OBJECTS_RESPONSE

    @staticmethod
    def _sorting() -> Sorting | None:
        """What the current table is sorted by, None for the order of the project."""
        specs = imgui.table_get_sort_specs()
        if specs is None or not specs.specs_count:
            return None
        spec = specs.get_specs(0)
        return Sorting(
            ObjectColumn(spec.column_index),
            spec.get_sort_direction() == imgui.SortDirection.descending,
        )

    def _aiming(self) -> bool:
        """Whether the user is about to click a row of the current table: the mouse was just moved
        over it, or a button is down. The rows keep their places then."""
        if not imgui.is_window_hovered(
            imgui.HoveredFlags_.allow_when_blocked_by_active_item
        ):
            return False
        now, moved = imgui.get_time(), imgui.get_io().mouse_delta
        if moved.x or moved.y or imgui.is_any_mouse_down():
            self._aimed = now
        return now - self._aimed < _AIM_TIME

    def _refusal(self, address: str) -> str:
        """Why nothing is sent to ``address``, "" when it may: through local device access no
        group telegram is, and nothing to a protected group address."""
        if local := self._service.local_device_reason():
            return local
        return S.MONITOR_PROTECTED if self._service.protected_reason(address) else ""

    def _group_address(self, address: str | None) -> GroupAddressInfo | None:
        if address is None:
            return None
        return next(
            (ga for ga in self._get_group_addresses() if ga.address == address), None
        )
