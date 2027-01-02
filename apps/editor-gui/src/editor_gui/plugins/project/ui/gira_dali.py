"""The ``DALI (Gira)`` tab of Gira / Insta DALI gateways: bus scan, test, project editing and
commissioning. It only draws a ``GiraDaliSession`` and hands it what the user does."""

from __future__ import annotations

from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox, radio_button
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.flow import button_width, same_line_if_fits, text_width
from editor_gui.widgets.number_field import (
    number_field,
    number_in_progress,
    range_text,
)
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    row_selectable,
)
from editor_gui.widgets.tabs import begin_tab_bar
from editor_gui.widgets.tree import collapsing_header, tree_node
from xknxeditor.app.device import Device
from xknxeditor.app.gira_dali import (
    GiraConfiguredGroup,
    GiraConfiguredSingleDevice,
    device_type_label,
    format_group_labels,
    group_scope_label,
    instance_type_label,
    single_device_type_label,
)
from xknxeditor.app.plugins.project.gira_dali.session import (
    RANGES,
    LightColours,
    Number,
)
from xknxeditor.app.plugins.project.gira_dali.texts import (
    Tone,
    channel_colour,
    diff_status,
    lamp_colour,
    live_status,
    live_status_details,
)
from xknxeditor.app.plugins.project.messages import S as M

if TYPE_CHECKING:
    from typing import Literal

    from xknxeditor.app.plugins.project.gira_dali.session import (
        Automatic,
        GiraDaliSession,
        GiraDaliSessions,
        Light,
        LineState,
        Typing,
    )
    from xknxeditor.app.programming_gira_dali import Action


def _wrapped(text: str, tone: Tone) -> None:
    imgui.push_style_color(imgui.Col_.text, status_color(tone))
    imgui.text_wrapped(text)
    imgui.pop_style_color()


def _toned(text: str, tone: Tone) -> None:
    if tone == "muted":
        imgui.text_disabled(text)
    else:
        imgui.text_colored(status_color(tone), text)


def _text_or_dash(text: str) -> None:
    if text:
        imgui.text_unformatted(text)
    else:
        imgui.text_disabled("-")


def _lamp_label(short_address: int, name: str) -> str:
    text = S.GIRA_DALI_SHORT_ADDRESS.format(sa=short_address)
    return f"{text} ({name})" if name else text


class GiraDaliPanel:
    """Body of the ``DALI (Gira)`` tab of the device editor; each gateway keeps its session."""

    def __init__(self, sessions: GiraDaliSessions) -> None:
        self.sessions = sessions
        # Drawn since the last end of a frame, and the field whose number is being typed.
        self._shown: dict[GiraDaliSession, Typing] = {}
        # What is typed into the number fields that hold no number in their range.
        self._typed: WeakKeyDictionary[GiraDaliSession, dict[Number, str]] = (
            WeakKeyDictionary()
        )
        # The question whose dialog was opened last.
        self._opened = 0

    def end_frame(self, *, connected: bool) -> None:
        """Identify what is chosen in the tab shown, and stop that of the others."""
        shown, self._shown = self._shown, {}
        self.sessions.identify_shown(shown, connected=connected)

    def render(self, device: Device) -> None:
        session = self.sessions.of(device)
        if not session.lines:
            return
        self._shown[session] = None
        state = session.update()
        imgui.push_id(f"gira_dali_{self.sessions.project.generation}_{device.node_id}")
        try:
            state = self._render_toolbar(session, state)
            self._render_notices(state)
            self._render_summary(state)
            config = state.saved.config
            if not state.central and (config.groups or config.single_devices):
                self._render_assignments_and_ecgs(session, state)
            else:
                self._render_automatic(session, state, "ecg", S.GIRA_DALI_AUTO_BLINK)
                self._render_ecgs_table(session, state)
            self._render_test_section(session, state)
            self._render_project_edit_section(session, state)
            self._render_commissioning_section(session, state)
            if session.has_sensors:
                self._render_sensors_section(session, state)
            self._render_question(session, state)
        finally:
            imgui.pop_id()

    def _render_toolbar(self, session: GiraDaliSession, state: LineState) -> LineState:
        """Returns the state of the line chosen here."""
        imgui.begin_disabled(bool(state.busy))
        if session.lines > 1:
            changed, line = combo(
                f"{M.DALI_CHANNEL}##gira_line",
                state.line,
                [M.DALI_CHANNEL_N.format(n=n + 1) for n in range(session.lines)],
            )
            if changed:
                session.choose_line(line)
                state = session.update()
            same_line_if_fits(button_width(M.SIEMENS_DALI_SCAN_BUS))
        imgui.begin_disabled(not state.reachable)
        if imgui.button(M.SIEMENS_DALI_SCAN_BUS):
            session.commission("scan")
        same_line_if_fits(button_width(M.GIRA_DALI_READ_LIVE_STATE))
        imgui.begin_disabled(not state.ecgs)
        if imgui.button(M.GIRA_DALI_READ_LIVE_STATE):
            session.read_live_states()
        imgui.end_disabled()
        same_line_if_fits(button_width(M.DALI_ALL_ON))
        if imgui.button(f"{M.DALI_ALL_ON}##toolbar_all_on"):
            session.switch_all(True)
        same_line_if_fits(button_width(M.DALI_ALL_OFF))
        if imgui.button(f"{M.DALI_ALL_OFF}##toolbar_all_off"):
            session.switch_all(False)
        imgui.end_disabled()
        same_line_if_fits(button_width(S.GIRA_DALI_SYNC_TO_PROJECT))
        imgui.begin_disabled(not state.can_sync)
        if imgui.button(S.GIRA_DALI_SYNC_TO_PROJECT):
            session.sync_to_project()
        imgui.end_disabled()
        imgui.end_disabled()
        return state

    @staticmethod
    def _render_notices(state: LineState) -> None:
        if state.busy:
            imgui.text_disabled(state.busy)
        elif not state.reachable:
            imgui.text_disabled(S.GIRA_DALI_CONNECT_FIRST)
        if state.error:
            _wrapped(state.error, "error")
        if not state.busy:
            if state.outdated:
                _wrapped(M.DALI_SCAN_OUTDATED, "warning")
            elif state.other_groups:
                _wrapped(S.GIRA_DALI_GROUPS_OUTDATED, "warning")
        if state.uncounted_search:
            imgui.text_wrapped(S.GIRA_DALI_SEARCH_WITHOUT_NUMBERS)

    @staticmethod
    def _render_summary(state: LineState) -> None:
        scan, saved, diff = state.scan, state.saved.line, state.diff
        if state.central:
            _wrapped(M.GIRA_DALI_CENTRAL_MODE, "warning")
        if scan is not None and not scan.commissioning.is_idle:
            _wrapped(S.GIRA_DALI_GATEWAY_BUSY, "warning")
        if diff is not None and not diff.project_id_matches:
            _wrapped(M.GIRA_DALI_PROJECT_ID_MISMATCH, "warning")
        if state.needs_download:
            imgui.text_disabled(S.GIRA_DALI_DOWNLOAD_NEEDED)
        if diff is not None:
            if diff.in_sync:
                _toned(S.GIRA_DALI_IN_SYNC, "success")
            else:
                _toned(S.GIRA_DALI_DIFFERS, "warning")
        elif scan is None:
            imgui.text_disabled(S.GIRA_DALI_NO_BUS_SCAN)
        if scan is not None:
            project_id = scan.project_id.timestamp_text or "-"
            imgui.text(f"{S.GIRA_DALI_BUS_PROJECT_ID}: {project_id}")
        if saved is not None:
            project_id = saved.project_id.timestamp_text or "-"
            text = f"{S.GIRA_DALI_SAVED_PROJECT_ID}: {project_id}"
            if scan is not None:
                same_line_if_fits(text_width(text))
            imgui.text(text)
        count = len(state.ecgs)
        imgui.text(
            S.SIEMENS_DALI_PRESENT_COUNT(count).format(count=count, line=state.line + 1)
        )

    @staticmethod
    def _render_automatic(
        session: GiraDaliSession, state: LineState, what: Automatic, text: str
    ) -> None:
        imgui.begin_disabled(not state.can_send)
        changed, on = checkbox(text, what in session.automatic)
        imgui.end_disabled()
        if changed:
            session.identify_by_itself(what, on)

    def _number(
        self, session: GiraDaliSession, number: Number, label: str
    ) -> int | None:
        """A field for a number that chooses what is reached."""
        before = session.numbers[number]
        typed = self._typed.setdefault(session, {})
        entered = number_field(label, before, *RANGES[number], typed, number)
        if entered != before:
            session.choose(number, entered)
        return entered

    def _render_assignments_and_ecgs(
        self, session: GiraDaliSession, state: LineState
    ) -> None:
        flags = (
            imgui.TableFlags_.resizable
            | imgui.TableFlags_.borders_inner_v
            | imgui.TableFlags_.sizing_stretch_prop
        )
        if not imgui.begin_table("##gira_split_layout", 2, flags):
            return
        try:
            stretch = imgui.TableColumnFlags_.width_stretch
            imgui.table_setup_column("##assignments_col", stretch, 0.38)
            imgui.table_setup_column("##ecgs_col", stretch, 0.62)
            imgui.table_next_row()
            imgui.table_next_column()
            self._render_assignments(session, state)
            imgui.table_next_column()
            self._render_automatic(session, state, "ecg", S.GIRA_DALI_AUTO_BLINK)
            self._render_ecgs_table(session, state)
        finally:
            imgui.end_table()

    def _render_assignments(self, session: GiraDaliSession, state: LineState) -> None:
        config = state.saved.config
        row_h = imgui.get_text_line_height_with_spacing()
        pane_h = max(row_h * 8, imgui.get_content_region_avail().y * 0.45)
        imgui.begin_disabled(bool(state.busy))
        try:
            if config.groups:
                _, session.allow_multiple_groups = checkbox(
                    S.GIRA_DALI_ALLOW_MULTI_GROUP, session.allow_multiple_groups
                )
            visible = imgui.begin_child(
                "##gira_assign_scroll", imgui.ImVec2(0.0, pane_h)
            )
            try:
                if visible and config.groups:
                    imgui.separator_text(S.E64_GROUPS)
                    for group in config.groups:
                        imgui.push_id(f"grp_{group.group_no}")
                        try:
                            self._render_group(session, state, group)
                        finally:
                            imgui.pop_id()
                if visible and config.single_devices:
                    imgui.separator_text(S.E64_SINGLE_ECG)
                    imgui.text_wrapped(M.GIRA_DALI_SINGLE_DEVICE_KEEPS_ADDRESS)
                    for single in config.single_devices:
                        imgui.push_id(f"sd_{single.device_no}")
                        try:
                            self._render_single(session, state, single)
                        finally:
                            imgui.pop_id()
            finally:
                imgui.end_child()
        finally:
            imgui.end_disabled()

    @staticmethod
    def _render_group(
        session: GiraDaliSession, state: LineState, group: GiraConfiguredGroup
    ) -> None:
        line, number = state.saved.line, group.group_no
        members = line.groups.get(number, ()) if line is not None else ()
        title = (
            f"{number}: {group.name}" if group.name else f"{S.E64_GROUP} {number}"
        ) + f" [{group_scope_label(group.scope)}] ({len(members)})"
        opened = tree_node(title)
        same_line_if_fits(button_width(S.GIRA_DALI_ASSIGN))
        imgui.begin_disabled(not session.can_join(state, number))
        if imgui.button(S.GIRA_DALI_ASSIGN):
            session.add_to_group(number)
        imgui.end_disabled()
        if not opened:
            return
        if not members:
            imgui.text_disabled(S.E64_UNASSIGNED)
        for sa in members:
            imgui.text_unformatted(_lamp_label(sa, state.saved.ecg_names.get(sa, "")))
            same_line_if_fits(button_width(S.GIRA_DALI_UNASSIGN))
            if imgui.button(f"{S.GIRA_DALI_UNASSIGN}##u_{sa}"):
                session.take_out_of_group(number, sa)
        imgui.tree_pop()

    @staticmethod
    def _render_single(
        session: GiraDaliSession, state: LineState, single: GiraConfiguredSingleDevice
    ) -> None:
        number, sa = single.device_no, single.short_address
        if sa is None:
            lamp = S.E64_UNASSIGNED
        elif single.assigned:
            lamp = _lamp_label(sa, state.saved.ecg_names.get(sa, ""))
        else:
            lamp = f"{S.E64_UNASSIGNED} ({_lamp_label(sa, '')})"
        name = (
            f"{number}: {single.name}"
            if single.name
            else f"{S.E64_SINGLE_ECG} {number}"
        )
        kind = single_device_type_label(single.device_type)
        imgui.text_unformatted(f"{name} [{kind}] -> {lamp}")
        imgui.begin_disabled(not session.can_become_single(state, number))
        if imgui.button(S.GIRA_DALI_ASSIGN):
            session.assign_to_single(number)
        imgui.end_disabled()

    @staticmethod
    def _render_ecgs_table(session: GiraDaliSession, state: LineState) -> None:
        if not state.ecgs:
            imgui.text_disabled(M.E64_NO_ENTRIES)
            return
        diff = state.diff
        diffs = {d.short_address: d.status for d in diff.ecg_diffs} if diff else {}
        headers = [
            S.SIEMENS_DALI_COL_SHORT_ADDRESS,
            M.CONFIGURE_NAME,
            S.DALI_COL_LONG_ADDRESS,
            S.SIEMENS_DALI_COL_TYPE,
            S.E64_GROUPS,
            M.E64_BRIGHTNESS,
            M.E64_STATUS,
            S.PLUGIN_PARAMS_COL_DETAILS,
        ]
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
        )
        row_h = imgui.get_text_line_height_with_spacing()
        height = min(
            row_h * (len(state.ecgs) + 2),
            max(row_h * 6, imgui.get_content_region_avail().y * 0.45),
        )
        if not begin_data_table(
            "##gira_dali_ecgs", len(headers), flags, imgui.ImVec2(0.0, height)
        ):
            return
        try:
            for header in headers:
                imgui.table_setup_column(header)
            data_table_headers()
            for ecg in state.ecgs:
                sa = ecg.short_address
                imgui.table_next_row()
                imgui.table_next_column()
                if row_selectable(f"{sa}##ecg_row_{sa}", session.numbers["lamp"] == sa)[
                    0
                ]:
                    session.choose("lamp", sa)
                imgui.table_next_column()
                _text_or_dash(state.saved.ecg_names.get(sa, ""))
                imgui.table_next_column()
                imgui.text_unformatted(
                    f"0x{ecg.long_address_hex}" if ecg.present else "-"
                )
                imgui.table_next_column()
                imgui.text_unformatted(
                    device_type_label(ecg.device_types, ecg.device_subinfo)
                )
                imgui.table_next_column()
                imgui.text_unformatted(
                    format_group_labels(ecg.groups, state.saved.group_names)
                )
                live = state.live.get(sa)
                imgui.table_next_column()
                imgui.text_unformatted(
                    str(live.brightness)
                    if live is not None and live.brightness is not None
                    else "-"
                )
                imgui.table_next_column()
                if live is None:
                    imgui.text_disabled("-")
                else:
                    _toned(*live_status(live))
                    if imgui.is_item_hovered():
                        imgui.set_tooltip(live_status_details(live))
                imgui.table_next_column()
                if diff is None:
                    imgui.text_disabled("-")
                else:
                    _toned(*diff_status(diffs.get(sa)))
        finally:
            imgui.end_table()

    def _render_test_section(self, session: GiraDaliSession, state: LineState) -> None:
        mode = state.saved.config.addressing_mode
        tabs = [
            (M.E64_ECG, "ecg", self._render_ecg_test),
            (S.E64_GROUPS, "groups", self._render_group_test),
        ]
        if (
            state.saved.config.single_devices
            or mode is None
            or mode.allows_single_devices
        ):
            tabs.append((S.E64_SINGLE_ECG, "single", self._render_single_test))
        tabs.append((S.E64_SCENES, "scenes", self._render_scenes_test))
        imgui.separator_text(S.E64_TEST)
        imgui.begin_disabled(not state.can_send)
        try:
            if not begin_tab_bar("##gira_test_tabs"):
                return
            try:
                for title, key, draw in tabs:
                    if imgui.begin_tab_item(f"{title}###gira_test_{key}")[0]:
                        try:
                            draw(session, state)
                        finally:
                            imgui.end_tab_item()
            finally:
                imgui.end_tab_bar()
        finally:
            imgui.end_disabled()

    def _render_ecg_test(self, session: GiraDaliSession, state: LineState) -> None:
        before = session.numbers["lamp"]
        lamp = self._number(session, "lamp", f"{M.E64_SHORT_ADDRESS} (0..63)")
        # What is clicked in the next frame comes before blinking at a number just entered.
        if lamp is not None and (number_in_progress() or lamp != before):
            self._shown[session] = "ecg"
        imgui.begin_disabled(lamp is None)
        ecg = state.ecg(lamp)
        name = "" if lamp is None else state.saved.ecg_names.get(lamp, "")
        kind = (
            ""
            if ecg is None
            else device_type_label(ecg.device_types, ecg.device_subinfo)
        )
        if hint := " — ".join(p for p in (name, kind) if p and p != "-"):
            imgui.text_disabled(hint)

        if imgui.button(M.DALI_BLINK):
            session.identify("ecg", True)
        same_line_if_fits(button_width(M.DALI_STOP))
        if imgui.button(M.DALI_STOP):
            session.identify("ecg", False)
        same_line_if_fits(button_width(M.DALI_SWITCH_ON))
        if imgui.button(M.DALI_SWITCH_ON):
            session.switch("lamp", True)
        same_line_if_fits(button_width(M.DALI_SWITCH_OFF))
        if imgui.button(M.DALI_SWITCH_OFF):
            session.switch("lamp", False)
        same_line_if_fits(button_width(M.GIRA_DALI_EMERGENCY_IDENT))
        if imgui.button(M.GIRA_DALI_EMERGENCY_IDENT):
            session.identify("emergency", True)
        same_line_if_fits(button_width(M.DALI_STOP))
        if imgui.button(f"{M.DALI_STOP}##em_stop"):
            session.identify("emergency", False)

        self._render_brightness_field(session)
        same_line_if_fits(button_width(S.E64_APPLY))
        if imgui.button(f"{S.E64_APPLY}##brightness"):
            session.set_brightness("lamp")
        same_line_if_fits(button_width(M.E64_STATUS))
        if imgui.button(M.E64_STATUS):
            session.read_brightness("lamp")
        live = None if lamp is None else state.live.get(lamp)
        if live is not None:
            brightness = "-" if live.brightness is None else live.brightness
            imgui.text_disabled(
                f"{M.E64_STATUS}: {live_status_details(live)} | {M.E64_BRIGHTNESS}: {brightness}"
            )

        colours = session.light_colours(state, "lamp")
        if colours != LightColours():
            imgui.separator_text(M.E64_COLOR)
        kelvin = None if lamp is None else state.kelvins.get(lamp)
        self._render_kelvin(
            session,
            "lamp",
            colours,
            None
            if kelvin is None
            else "?"
            if kelvin.kelvin is None
            else str(kelvin.kelvin),
        )
        colour = None if lamp is None else state.colours.get(lamp)
        self._render_colour(
            session, "lamp", colours, None if colour is None else lamp_colour(colour)
        )
        imgui.end_disabled()

    @staticmethod
    def _render_brightness_field(session: GiraDaliSession) -> None:
        changed, brightness = imgui.input_int(
            f"{M.E64_BRIGHTNESS} (0..254)", session.brightness
        )
        if changed:
            session.enter_brightness(brightness)

    @staticmethod
    def _render_kelvin(
        session: GiraDaliSession, light: Light, colours: LightColours, read: str | None
    ) -> None:
        """Test the colour temperature; ``read`` is the one read last."""
        if not colours.kelvin:
            return
        imgui.push_id("ct")
        try:
            changed, kelvin = imgui.input_int(
                f"{M.E64_COLOR_TEMPERATURE} (K)", session.kelvin
            )
            if changed:
                session.enter_kelvin(kelvin)
            if imgui.button(M.E64_BUS_ACTIONS["read"]):
                session.read_kelvin(light)
            same_line_if_fits(button_width(S.E64_TEST))
            if imgui.button(S.E64_TEST):
                session.set_kelvin(light)
            if read is not None:
                same_line_if_fits(80.0)
                imgui.text_unformatted(f"{M.E64_STATUS}: {read} K")
        finally:
            imgui.pop_id()

    @staticmethod
    def _render_colour(
        session: GiraDaliSession, light: Light, colours: LightColours, read: str | None
    ) -> None:
        """Test the colour, with white or without; ``read`` is the one read last."""
        if not (colours.rgb or colours.rgbw):
            return
        imgui.push_id("rgbw")
        try:
            if colours.rgb and colours.rgbw:
                if radio_button("RGB", not session.with_white):
                    session.with_white = False
                imgui.same_line()
                if radio_button("RGBW", session.with_white):
                    session.with_white = True
            if session.uses_white(colours):
                changed, entered = imgui.input_int4("RGBW (0..255)", list(session.rgbw))
            else:
                changed, entered = imgui.input_int3(
                    "RGB (0..255)", list(session.rgbw[:3])
                )
            if changed:
                session.enter_colour(entered)
            if imgui.button(M.E64_BUS_ACTIONS["read"]):
                session.read_colour(light)
            same_line_if_fits(button_width(S.E64_TEST))
            if imgui.button(S.E64_TEST):
                session.set_colour(light)
            if read is not None:
                same_line_if_fits(120.0)
                imgui.text_unformatted(f"{M.E64_STATUS}: {read}")
        finally:
            imgui.pop_id()

    def _render_group_test(self, session: GiraDaliSession, state: LineState) -> None:
        groups = state.saved.config.groups
        if groups:
            labels = [
                (f"{g.group_no}: {g.name}" if g.name else f"{S.E64_GROUP} {g.group_no}")
                + f" [{group_scope_label(g.scope)}]"
                for g in groups
            ]
            numbers = [g.group_no for g in groups]
            self._choose_configured(
                session, "group", f"{S.E64_GROUP}##test_grp", numbers, labels
            )
        else:
            self._number(session, "group", f"{S.E64_GROUP} (1..32)")
        self._render_channel_test(session, state, "group")

    def _render_single_test(self, session: GiraDaliSession, state: LineState) -> None:
        singles = state.saved.config.single_devices
        if singles:
            labels = [
                (
                    f"{d.device_no}: {d.name}"
                    if d.name
                    else f"{S.E64_SINGLE_ECG} {d.device_no}"
                )
                + f" [{single_device_type_label(d.device_type)}]"
                for d in singles
            ]
            numbers = [d.device_no for d in singles]
            self._choose_configured(
                session, "single", f"{S.E64_SINGLE_ECG}##test_sd", numbers, labels
            )
        else:
            self._number(session, "single", f"{S.E64_SINGLE_ECG} (1..64)")
        self._render_channel_test(session, state, "single")

    @staticmethod
    def _choose_configured(
        session: GiraDaliSession,
        number: Number,
        label: str,
        numbers: list[int],
        labels: list[str],
    ) -> None:
        """Choose one of the configured ``numbers``."""
        chosen = session.numbers[number]
        index = numbers.index(chosen) if chosen in numbers else -1
        changed, index = combo(label, index, labels)
        if changed:
            session.choose(number, numbers[index])

    def _render_channel_test(
        self,
        session: GiraDaliSession,
        state: LineState,
        light: Literal["group", "single"],
    ) -> None:
        number = session.numbers[light]
        imgui.push_id(f"ch_{light}")
        imgui.begin_disabled(number is None)
        try:
            if imgui.button(M.DALI_SWITCH_ON):
                session.switch(light, True)
            same_line_if_fits(button_width(M.DALI_SWITCH_OFF))
            if imgui.button(M.DALI_SWITCH_OFF):
                session.switch(light, False)
            same_line_if_fits(button_width(M.GIRA_DALI_DIM_UP))
            if imgui.button(M.GIRA_DALI_DIM_UP):
                session.dim(light, "up")
            same_line_if_fits(button_width(M.GIRA_DALI_DIM_DOWN))
            if imgui.button(M.GIRA_DALI_DIM_DOWN):
                session.dim(light, "down")
            same_line_if_fits(button_width(M.DALI_STOP))
            if imgui.button(M.DALI_STOP):
                session.dim(light, "stop")

            self._render_brightness_field(session)
            read = M.E64_BUS_ACTIONS["read"]
            same_line_if_fits(button_width(read))
            if imgui.button(f"{read}##ch_b_read"):
                session.read_brightness(light)
            same_line_if_fits(button_width(S.E64_APPLY))
            if imgui.button(f"{S.E64_APPLY}##ch_b_set"):
                session.set_brightness(light)
            channel = None if number is None else state.channels.get((light, number))
            if channel is not None and channel.brightness is not None:
                same_line_if_fits(80.0)
                imgui.text_unformatted(f"{M.E64_STATUS}: {channel.brightness}")

            colours = session.light_colours(state, light)
            self._render_kelvin(
                session,
                light,
                colours,
                None
                if channel is None or channel.kelvin is None
                else str(channel.kelvin),
            )
            self._render_colour(
                session,
                light,
                colours,
                None if channel is None else channel_colour(channel),
            )
        finally:
            imgui.end_disabled()
            imgui.pop_id()

    def _render_scenes_test(self, session: GiraDaliSession, state: LineState) -> None:
        scenes = state.saved.config.scenes
        if scenes:
            labels = [
                f"{s.name} ({S.DALI_SCENE} {s.scene_no})"
                if s.name
                else f"{S.DALI_SCENE} {s.scene_no}"
                for s in scenes
            ]
            numbers = [s.scene_no for s in scenes]
            self._choose_configured(
                session, "scene", f"{S.E64_SCENES}##configured_scene", numbers, labels
            )
        scene = self._number(session, "scene", f"{S.DALI_SCENE} (1..64)")
        same_line_if_fits(button_width(M.E64_CALL_SCENE))
        imgui.begin_disabled(scene is None)
        if imgui.button(M.E64_CALL_SCENE):
            session.call_scene()
        same_line_if_fits(button_width(M.GIRA_DALI_LEARN_SCENE))
        if imgui.button(M.GIRA_DALI_LEARN_SCENE):
            session.learn_scene()
        imgui.end_disabled()

    def _render_project_edit_section(
        self, session: GiraDaliSession, state: LineState
    ) -> None:
        imgui.separator_text(S.GIRA_DALI_PROJECT_EDIT)
        imgui.begin_disabled(not state.can_edit)
        try:
            lamp = session.numbers["lamp"]
            if state.saved.has_ecg_names:
                _, session.name = imgui.input_text(
                    f"{M.CONFIGURE_NAME}##edit_name", session.name
                )
                same_line_if_fits(button_width(S.E64_APPLY))
                imgui.begin_disabled(lamp is None)
                if imgui.button(f"{S.E64_APPLY}##edit_name"):
                    session.rename_lamp()
                imgui.end_disabled()

            imgui.begin_disabled(state.central)
            _, session.groups = imgui.input_text(
                f"{S.E64_GROUPS} (1..32)", session.groups
            )
            same_line_if_fits(button_width(S.E64_APPLY))
            imgui.begin_disabled(lamp is None)
            if imgui.button(f"{S.E64_APPLY}##edit_groups"):
                session.save_groups()
            imgui.end_disabled()
            imgui.end_disabled()

            target = self._number(session, "target", f"{S.GIRA_DALI_TARGET_SA} (0..63)")
            same_line_if_fits(button_width(S.GIRA_DALI_MOVE_OR_SWAP))
            imgui.begin_disabled(lamp is None or target is None)
            if imgui.button(S.GIRA_DALI_MOVE_OR_SWAP):
                session.move_or_swap()
            imgui.end_disabled()
            same_line_if_fits(button_width(S.E64_REMOVE))
            imgui.begin_disabled(lamp is None)
            if imgui.button(f"{S.E64_REMOVE}##remove_ecg"):
                session.remove_lamp()
            imgui.end_disabled()
            if lamp is None:
                # The field may be in a tab that is not shown.
                reason = f"{M.E64_SHORT_ADDRESS}: {range_text(*RANGES['lamp'])}"
                same_line_if_fits(text_width(reason))
                _wrapped(reason, "error")
        finally:
            imgui.end_disabled()

    @staticmethod
    def _render_commissioning_section(
        session: GiraDaliSession, state: LineState
    ) -> None:
        def button(text: str, action: Action, *, first: bool = False) -> None:
            if not first:
                same_line_if_fits(button_width(text))
            imgui.begin_disabled(not session.can_commission(state, action))
            if imgui.button(text):
                session.commission(action)
            imgui.end_disabled()

        imgui.separator_text(M.GIRA_DALI_COMMISSIONING)
        imgui.begin_disabled(not state.can_send)
        try:
            _, session.compatibility = checkbox(
                S.GIRA_DALI_COMPAT_MODE, session.compatibility
            )
            same_line_if_fits(text_width(S.GIRA_DALI_ADAPT_BRIGHTNESS) + 32.0)
            _, session.adapt_brightness = checkbox(
                S.GIRA_DALI_ADAPT_BRIGHTNESS, session.adapt_brightness
            )
            button(M.GIRA_DALI_SEARCH_NEW, "search_new", first=True)
            button(M.GIRA_DALI_SEARCH_FULL, "search_full")
            button(M.DALI_PROGRAM_GROUPS, "program_groups")
            button(M.GIRA_DALI_PROGRAM_SHORT_ADDRESSES, "program_short_addresses")
            button(M.GIRA_DALI_DELETE_GROUPS, "delete_groups")
            button(M.GIRA_DALI_RESET_EVGS, "reset_evgs")
        finally:
            imgui.end_disabled()

    def _render_sensors_section(
        self, session: GiraDaliSession, state: LineState
    ) -> None:
        if not collapsing_header(
            f"{S.GIRA_DALI_CONTROL_DEVICES} ({len(state.sensors)})"
        ):
            return
        imgui.push_id("sensors")
        try:
            if state.sensors:
                self._render_sensors_table(session, state)
            if state.saved.has_sensor_names:
                imgui.begin_disabled(bool(state.busy))
                _, session.sensor_name = imgui.input_text(
                    f"{M.CONFIGURE_NAME}##edit_sensor_name", session.sensor_name
                )
                same_line_if_fits(button_width(S.E64_APPLY))
                imgui.begin_disabled(session.numbers["sensor"] is None)
                if imgui.button(f"{S.E64_APPLY}##edit_sensor_name"):
                    session.rename_sensor()
                imgui.end_disabled()
                imgui.end_disabled()

            self._render_automatic(session, state, "sensor", S.GIRA_DALI_AUTO_IDENTIFY)
            imgui.begin_disabled(not state.can_send)
            try:
                sensor = self._number(
                    session,
                    "sensor",
                    f"{S.GIRA_DALI_CONTROL_DEVICES} (0..63)##sensor_sa",
                )
                if sensor is not None and number_in_progress():
                    self._shown[session] = "sensor"
                imgui.begin_disabled(sensor is None)
                if imgui.button(f"{M.GIRA_DALI_IDENTIFY}##sensor_ident"):
                    session.identify("sensor", True)
                same_line_if_fits(button_width(M.DALI_STOP))
                if imgui.button(f"{M.DALI_STOP}##sensor_stop"):
                    session.identify("sensor", False)
                imgui.end_disabled()
                same_line_if_fits(button_width(M.GIRA_DALI_SEARCH_SENSORS_NEW))
                if imgui.button(M.GIRA_DALI_SEARCH_SENSORS_NEW):
                    session.commission("search_sensors_new")
                same_line_if_fits(button_width(M.GIRA_DALI_SEARCH_SENSORS_FULL))
                if imgui.button(M.GIRA_DALI_SEARCH_SENSORS_FULL):
                    session.commission("search_sensors_full")
                same_line_if_fits(button_width(M.GIRA_DALI_RESET_SENSORS))
                if imgui.button(M.GIRA_DALI_RESET_SENSORS):
                    session.commission("reset_sensors")
            finally:
                imgui.end_disabled()
        finally:
            imgui.pop_id()

    @staticmethod
    def _render_sensors_table(session: GiraDaliSession, state: LineState) -> None:
        headers = [
            S.SIEMENS_DALI_COL_SHORT_ADDRESS,
            M.CONFIGURE_NAME,
            S.DALI_COL_LONG_ADDRESS,
            S.E64_INSTANCE,
        ]
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
        )
        if not begin_data_table("##gira_dali_sensors", len(headers), flags):
            return
        try:
            for header in headers:
                imgui.table_setup_column(header)
            data_table_headers()
            for sensor in state.sensors:
                sa = sensor.short_address
                imgui.table_next_row()
                imgui.table_next_column()
                if row_selectable(
                    f"{sa}##sensor_row_{sa}", session.numbers["sensor"] == sa
                )[0]:
                    session.choose("sensor", sa)
                imgui.table_next_column()
                _text_or_dash(state.saved.sensor_names.get(sa, ""))
                imgui.table_next_column()
                imgui.text_unformatted(f"0x{sensor.long_address_hex}")
                imgui.table_next_column()
                imgui.text_unformatted(
                    ", ".join(
                        f"{i.instance}: {instance_type_label(i.instance_type)}"
                        for i in sensor.instances
                    )
                    or "-"
                )
        finally:
            imgui.end_table()

    def _render_question(self, session: GiraDaliSession, state: LineState) -> None:
        title = S.DALI_CONFIRM_TITLE
        question = session.question
        if question is not None and question.number != self._opened:
            self._opened = question.number
            imgui.open_popup(title)
        elif question is not None and not imgui.is_popup_open(title):
            # Another dialog took its place, or its content failed.
            session.answer(question.number, False)
            question = None
        if begin_dialog(title, width=QUESTION_WIDTH):
            if question is None:
                # It does not hold any more.
                imgui.close_current_popup()
                end_dialog()
                return
            if question.warning:
                _wrapped(question.warning, "warning")
                imgui.spacing()
            imgui.text_wrapped(question.text)
            # The connection can end while the dialog is open.
            choice = dialog_buttons(
                S.DALI_CONTINUE, S.DALI_CANCEL, enabled=(state.can_send, True)
            )
            if choice is not None:
                session.answer(question.number, choice == 0)
                imgui.close_current_popup()
            end_dialog()


__all__ = ["GiraDaliPanel"]
