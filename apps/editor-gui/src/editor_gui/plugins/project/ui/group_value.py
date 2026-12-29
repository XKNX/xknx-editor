"""Read and write the value of a group address: the "Read Value" / "Write Value…" menu items and
the Write Value dialog, shared by the Group Addresses panel and the device's Group Objects."""

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.dialog import begin_dialog, dialog_buttons, end_dialog
from editor_gui.widgets.dpi import px
from editor_gui.widgets.dpt_value import DptValueInput, GroupValueBus, dpt_label
from editor_gui.widgets.project_session import SessionWatch
from editor_gui.widgets.strings import S as WIDGET_S
from editor_gui.widgets.type_choice import TypeChoice

# The drop-down of the data point types, at 100 % scaling.
_TYPE_WIDTH = 260.0


class GroupValueActions:
    def __init__(self, bus: GroupValueBus, value_id: str) -> None:
        self._bus = bus
        self._open = False
        self._address = ""
        self._name = ""
        self._dpt: str | None = None
        self._value = DptValueInput(value_id)
        # The type the user chose where the address has none.
        self._type = TypeChoice(f"{value_id}_type")
        self._session = SessionWatch(bus.session)

    def render_menu_items(self, address: str, name: str, dpt: str | None) -> None:
        """The menu items of a context menu; ``dpt`` is the type token the value is written as."""
        self._drop_another_project()
        connected = self._bus.connected()
        if imgui.menu_item(S.GA_READ_VALUE, "", False, connected)[0]:
            self._bus.read(address)
        if not connected:
            imgui.set_item_tooltip(S.GA_NOT_CONNECTED)
        if imgui.menu_item(S.GA_WRITE_VALUE, "", False, connected)[0]:
            if address != self._address:
                self._type.clear()
            self._address = address
            self._name = name
            self._dpt = dpt or None
            self._value.reset()
            self._open = True
        if not connected:
            imgui.set_item_tooltip(S.GA_NOT_CONNECTED)

    def _drop_another_project(self) -> None:
        if self._session.switched():
            self.cancel()

    def cancel(self) -> None:
        """Write nothing (more): the group address is one of another project."""
        self._open = False
        self._address = ""
        self._type.clear()

    def connected(self) -> bool:
        """Whether a read or write can be sent now."""
        return self._bus.connected()

    def read(self, address: str) -> None:
        """Send a GroupValueRead to ``address`` (a protected address is dropped downstream)."""
        self._bus.read(address)

    def render(self) -> None:
        """The Write Value dialog; call once per frame in the window that shows the menu."""
        self._drop_another_project()
        if self._open:
            imgui.open_popup(S.GA_WRITE_VALUE_TITLE)
            self._open = False
        bus = self._bus
        # At least the usual width; wider when a value field needs the room.
        if not begin_dialog(S.GA_WRITE_VALUE_TITLE, min_width=480.0):
            return
        if not self._address:
            imgui.close_current_popup()
            end_dialog()
            return
        formats, names = bus.formats(), bus.names()
        dpt = self._dpt
        # Without a type of its own when the dialog was opened. One it got since counts.
        given = dpt or bus.project_type(self._address) or None
        if dpt is None:
            dpt = self._type.follow(self._address, given)
        fields = self._value.field_labels(dpt, formats) if dpt else []
        labels = [S.GA_WRITE_ADDRESS, S.GA_WRITE_DPT, S.GA_WRITE_VALUE_LABEL, *fields]
        label_w = max(imgui.calc_text_size(label).x for label in labels) + px(16.0)
        imgui.text_disabled(S.GA_WRITE_ADDRESS)
        imgui.same_line(label_w)
        imgui.text(f"{self._address}  {self._name}".strip())
        if given is None:
            imgui.align_text_to_frame_padding()
        imgui.text_disabled(S.GA_WRITE_DPT)
        imgui.same_line(label_w)
        if given is None:
            imgui.begin_group()
            width = min(px(_TYPE_WIDTH), imgui.get_content_region_avail().x)
            if self._type.render(names, width):
                self._value.reset()
                dpt = self._type.of(self._address)
                fields = self._value.field_labels(dpt, formats) if dpt else []
            imgui.end_group()
        else:
            imgui.text(dpt_label(dpt, names) or "-")
        imgui.spacing()
        submitted = False
        if dpt and fields:
            # A compound value: its fields share the label column of the dialog.
            submitted = self._value.render(dpt, formats, column=label_w)
        else:
            imgui.align_text_to_frame_padding()
            imgui.text_disabled(S.GA_WRITE_VALUE_LABEL)
            imgui.same_line(label_w)
            if dpt:
                imgui.begin_group()
                submitted = self._value.render(dpt, formats)
                imgui.end_group()
            else:
                room = min(px(300.0), imgui.get_content_region_avail().x)
                imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + room)
                imgui.text_wrapped(WIDGET_S.DPT_CHOOSE_TYPE)
                imgui.pop_text_wrap_pos()
        if self._value.error:
            imgui.text_colored(status_color("error"), self._value.error)
        connected = bus.connected()
        # Not in the frame in which the project's type takes the place of the chosen one.
        replaced = self._dpt is None and self._type.replaced
        can_write = connected and not replaced and self._value.can_write(dpt, formats)
        if not connected:
            imgui.text_disabled(S.GA_NOT_CONNECTED)
        clicked = dialog_buttons(
            S.GA_WRITE_BUTTON, S.BTN_CANCEL, enabled=[can_write, True]
        )
        if (clicked == 0 or (submitted and can_write)) and can_write:
            payload = self._value.payload()
            if payload is not None:
                bus.write(self._address, payload)
                imgui.close_current_popup()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()
