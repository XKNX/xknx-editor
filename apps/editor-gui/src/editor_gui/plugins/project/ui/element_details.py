"""The details of the backbone, an area, a line or a segment selected in the Topology tree, of a
group range or group address in the Group Addresses tree, or of a function in the Buildings tree,
shown in place of the device's: its name, address, medium, description and status, each saved
when its field is left or its choice is made. Below those of a function or of its group addresses
are the group objects linked with them."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import name_focus
from editor_gui.plugins.project.ui.refused_edit import entered_by_user, refused
from editor_gui.plugins.project.ui.status_field import (
    bus_connection_combo,
    choice_combo,
    status_combo,
)
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.dpi import label_column_width
from editor_gui.widgets.dpt_select import dpt_combo
from editor_gui.widgets.finished_edit import finished_edit
from editor_gui.widgets.limited_text import limited_input
from editor_gui.widgets.text_layout import text_width, widest_word
from editor_gui.widgets.text_util import fit_text
from editor_gui.widgets.tree import node_label
from editor_gui.widgets.wrapping import wrap_lines, wrapped_text
from xknxeditor.app.plugins.project.medium_text import (
    backbone_media,
    line_media,
    segment_media,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.proj.core.medium import has_domain_address
from xknxeditor.proj.core.text_limits import MAX_NAME

if TYPE_CHECKING:
    from editor_gui.plugins.project.ui.linked_object_rows import LinkedObjectRows
    from xknxeditor.app.plugins.project.service import (
        ElementDetails,
        FunctionOfGroupAddress,
    )


_Choices = list[tuple[str, str]]
# A row of the details: its label, and what draws its field.
_Row = tuple[str, Callable[[], None]]


def bus_connection_choices(
    bus_access: str, bus_connection: str, configured: _Choices, found: _Choices
) -> tuple[str, _Choices, _Choices, _Choices]:
    """The Bus Connection drop-down's ``(current value, stored, configured, found)`` choices, each
    as (value, text): "Automatic", then the stored connection (``bus_access``, shown as
    ``bus_connection``) unless it is one of the others, the ``configured`` connections and the
    interfaces ``found`` that are none of them. A choice that is the same interface as the
    stored one (address and port) is the current one."""
    from xknxeditor.app.plugins.connection.configured import parse_parameter

    def same(a: str, b: str) -> bool:
        first, second = parse_parameter(a), parse_parameter(b)
        return first is not None and second is not None and first.same_interface(second)

    found = [f for f in found if not any(same(f[0], c[0]) for c in configured)]
    current = bus_access
    if bus_access:
        match = next(
            (v for v, _t in [*configured, *found] if same(v, bus_access)), None
        )
        current = match if match is not None else bus_access
    stored = [("", S.BUS_CONNECTION_AUTOMATIC)]
    if (
        bus_access
        and current == bus_access
        and all(v != bus_access for v, _t in [*configured, *found])
    ):
        stored.append((bus_access, bus_connection))
    return current, stored, configured, found


def latency_options() -> list[tuple[int, str]]:
    """The choices of the network latency (milliseconds, text)."""
    return [
        (400, S.LATENCY_LAN),
        (1000, S.LATENCY_WLAN),
        (2000, S.LATENCY_WAN),
        (4000, S.LATENCY_MOBILE),
        (8000, S.LATENCY_SATELLITE),
    ]


def security_options() -> list[tuple[str, str]]:
    """The choices of a Security drop-down, as (mode, text)."""
    return [
        ("Auto", S.GA_SECURITY_AUTO),
        ("On", S.SECURITY_FORCED_ON),
        ("Off", S.SECURITY_FORCED_OFF),
    ]


class ElementDetailsPanel:
    def __init__(
        self,
        on_rename: Callable[[str, int, str], None],
        on_set_description: Callable[[str, int, str], None],
        on_set_address: Callable[[str, int, str], str | None],
        on_set_status: Callable[[str, int, str], None] = lambda _k, _i, _s: None,
        on_set_medium: Callable[[str, int, str], str | None] = lambda _k, _i, _m: None,
        on_set_security: Callable[[str, int, str], str | None] = (
            lambda _k, _i, _m: None
        ),
        on_set_central: Callable[[int, bool], None] = lambda _i, _c: None,
        on_set_written_by_another_program: Callable[[str, int, bool], None] = (
            lambda _k, _i, _w: None
        ),
        on_set_ip_routing: Callable[[int | None, str | None], str | None] = (
            lambda _l, _m: None
        ),
        on_set_backbone_security: Callable[[str], str | None] = lambda _m: None,
        on_set_bus_connection: Callable[[str], None] = lambda _p: None,
        found_interfaces: Callable[[], list[tuple[str, str]]] = list,
        configured_interfaces: Callable[[], list[tuple[str, str]]] = list,
        on_set_dpt: Callable[[int, str], str | None] = lambda _i, _d: None,
        dpt_names: Callable[[], Mapping[str, str]] = dict,
        on_set_domain_address: Callable[[str, int, str | None], str | None] = (
            lambda _k, _i, _t: None
        ),
        on_set_number: Callable[[int, str], None] = lambda _i, _n: None,
        get_bus_load: Callable[[str, int], tuple[int, str] | None] = lambda _k, _i: (
            None
        ),
        get_session: Callable[[], int] = lambda: 0,
        get_functions: Callable[[int], Sequence[FunctionOfGroupAddress]] = (
            lambda _i: ()
        ),
        on_show_function: Callable[[int], None] = lambda _i: None,
        linked_objects: LinkedObjectRows | None = None,
    ) -> None:
        """``dpt_names`` are the names of the data point types by token, from the master data
        ({} without it: the type is then entered as its token). ``on_set_domain_address`` sets
        the domain address as entered, or generates a new one for None. ``on_set_number`` sets
        a trade's number. ``get_bus_load`` gives the number of devices and the bus current of a
        line or a segment (None for other elements). ``get_session`` is the project
        session the element ids belong to. ``get_functions`` gives the building functions a
        group address is in, and ``on_show_function`` shows one in the Buildings view.
        ``linked_objects`` draws the group objects linked with a function or a group address."""
        self._linked_objects = linked_objects
        self._get_session = get_session
        self._get_bus_load = get_bus_load
        self._get_functions = get_functions
        self._on_show_function = on_show_function
        self._on_set_domain_address = on_set_domain_address
        self._on_set_number = on_set_number
        self._number = ""
        self._on_rename = on_rename
        self._on_set_description = on_set_description
        self._on_set_address = on_set_address
        self._on_set_status = on_set_status
        self._on_set_medium = on_set_medium
        self._on_set_security = on_set_security
        self._on_set_central = on_set_central
        self._on_set_written_by_another_program = on_set_written_by_another_program
        self._on_set_ip_routing = on_set_ip_routing
        self._on_set_backbone_security = on_set_backbone_security
        self._on_set_bus_connection = on_set_bus_connection
        self._found_interfaces = found_interfaces
        self._configured_interfaces = configured_interfaces
        self._on_set_dpt = on_set_dpt
        self._dpt_names = dpt_names
        # The width of the panel's content in this frame.
        self._width = 0.0
        self._key: tuple[int, str, int] | None = None
        self._dpt = ""
        self._dpt_error = ""
        self._domain = ""
        self._domain_error = ""
        self._name = ""
        self._description = ""
        self._address = ""
        self._error = ""
        self._medium_error = ""
        self._security_error = ""
        self._multicast = ""
        self._routing_error = ""

    def render(self, details: ElementDetails) -> None:
        key = (self._get_session(), details.kind, details.element_id)
        if self._key != key:
            self._key = key
            self._name = details.name
            self._description = details.description
            self._address = details.address
            self._error = ""
            self._medium_error = ""
            self._security_error = ""
            self._multicast = details.multicast_address
            self._routing_error = ""
            self._dpt = details.datapoint_type or ""
            self._dpt_error = ""
            self._domain = details.domain_address
            self._domain_error = ""
            self._number = details.number or ""
        # The fields of each element are items of their own: a text being typed does not go on in
        # the field of the element shown next.
        imgui.push_id(str(key))
        self._fields(details)
        if self._linked_objects is not None:
            self._linked_objects.render(details.kind, details.element_id)
        imgui.pop_id()

    def _fields(self, details: ElementDetails) -> None:
        """The rows of the element shown, each a label and its field. The labels take the width
        of the longest one, but leave the fields half of the panel: a longer label wraps. Where
        the panel is too narrow for one of their words, every label stands above its field."""
        rows = self._rows(details)
        labels = [label for label, _field in rows]
        self._width = imgui.get_content_region_avail().x
        most = self._width / 2 - imgui.get_style().cell_padding.x * 2
        above = any(widest_word(label) > most for label in labels)
        if not imgui.begin_table("##element_details", 1 if above else 2):
            return
        if not above:
            imgui.table_setup_column(
                "##label",
                imgui.TableColumnFlags_.width_fixed,
                min(label_column_width(*labels), most),
            )
        imgui.table_setup_column("##field", imgui.TableColumnFlags_.width_stretch)
        for label, field in rows:
            imgui.table_next_row()
            imgui.table_next_column()
            self._label(label, above)
            if not above:
                imgui.table_next_column()
            field()
        imgui.end_table()

    @staticmethod
    def _label(label: str, above: bool) -> None:
        """The label of a row, on one line where it fits and else wrapped; beside its field,
        its first line is level with the field's text."""
        width = imgui.get_content_region_avail().x
        if imgui.calc_text_size(label).x <= width:
            if not above:
                imgui.align_text_to_frame_padding()
            imgui.text(label)
            return
        if not above:
            padding = imgui.get_style().frame_padding.y
            imgui.set_cursor_pos_y(imgui.get_cursor_pos_y() + padding)
        wrapped_text(label, width)

    def _rows(self, details: ElementDetails) -> list[_Row]:
        """The label of each row of the element, and what draws its field."""
        rows: list[_Row] = [(M.CONFIGURE_NAME, lambda: self._name_field(details))]
        latency = details.latency
        if latency is None and details.has_address:
            rows.append((M.GA_ADDRESS, lambda: self._address_field(details)))
        rows.append((S.CONFIGURE_DESCRIPTION, lambda: self._description_field(details)))
        number = details.number
        if number is not None:
            rows.append((S.SPACE_NUMBER, lambda: self._number_field(details, number)))
        status = details.status
        if status is not None:
            rows.append((S.STATUS, lambda: self._status_field(details, status)))
        # The medium below the status, as on the backbone.
        medium = details.medium
        if medium is not None:
            rows.append((S.MEDIUM, lambda: self._medium_field(details, medium)))
            if latency is None and has_domain_address(medium):
                rows.append((S.DOMAIN_ADDRESS, lambda: self._domain_field(details)))
        if latency is not None:
            rows += self._backbone_rows(details, latency)
        central = details.central
        if central is not None:
            rows.append((M.GA_CENTRAL, lambda: self._central_field(details, central)))
        written = details.written_by_another_program
        if written is not None:
            rows.append(
                (
                    S.GA_WRITTEN_BY_ANOTHER_PROGRAM,
                    lambda: self._written_field(details, written),
                )
            )
        security = details.security
        if security is not None:
            rows.append(
                (M.GA_SECURITY, lambda: self._security_field(details, security))
            )
        dpt = details.datapoint_type
        if dpt is not None:
            rows.append((M.GA_DATA_TYPE, lambda: self._dpt_field(details, dpt)))
        if details.kind == "group_address" and (
            functions := self._get_functions(details.element_id)
        ):
            rows.append((S.GA_FUNCTIONS, lambda: self._functions_field(functions)))
        # A line's or a segment's number of devices and bus current.
        load = self._get_bus_load(details.kind, details.element_id)
        if load is not None:
            devices, current = load
            rows.append((S.DEVICE_COUNT, lambda: imgui.text_unformatted(str(devices))))
            rows.append(
                (S.CONFIGURE_BUS_CURRENT, lambda: imgui.text_unformatted(current))
            )
        return rows

    def _functions_field(self, functions: Sequence[FunctionOfGroupAddress]) -> None:
        """The functions a group address is in and what it is for there, each a link that shows
        it in the Buildings view, with the building parts it is in below. Where the panel is too
        narrow for both, what it is for goes below the name."""
        room = imgui.get_content_region_avail().x
        for index, function in enumerate(functions):
            text, below = function.name, " > ".join(function.places)
            if function.role:
                role = M.FUNCTION_ROLE(function.role)
                if imgui.calc_text_size(f"{text} ({role})").x <= room:
                    text = f"{text} ({role})"
                else:
                    below = f"{role}\n{below}"
            if index == 0:
                imgui.align_text_to_frame_padding()
            shown = fit_text(text, room)
            if imgui.text_link(node_label(shown, f"element_function{index}")):
                self._on_show_function(function.function_id)
            if shown != text and imgui.is_item_hovered():
                imgui.set_tooltip(text)
            imgui.push_text_wrap_pos(0.0)
            imgui.text_disabled(below)
            imgui.pop_text_wrap_pos()

    def _status_field(self, details: ElementDetails, status: str) -> None:
        chosen = status_combo("##element_status", status)
        if chosen is not None:
            self._on_set_status(details.kind, details.element_id, chosen)

    def _central_field(self, details: ElementDetails, central: bool) -> None:
        changed, value = checkbox("##element_central", central)
        if changed:
            self._on_set_central(details.element_id, value)

    def _number_field(self, details: ElementDetails, number: str) -> None:
        """A trade's number, a free text."""
        imgui.set_next_item_width(-1)
        before = self._number
        _, self._number = limited_input("##element_number", before, MAX_NAME)
        if finished_edit(before, self._number) and self._number.strip() != number:
            self._on_set_number(details.element_id, self._number.strip())
        if not imgui.is_item_active() and self._number != number:
            self._number = number

    def _domain_field(self, details: ElementDetails) -> None:
        """The domain address of an RF, PL or IoT line or segment, entered as it is shown, and
        "Generate New" beside it, or below it where that would leave the field less than half of
        the panel; the reason an address is refused shows below them."""
        button = S.DOMAIN_ADDRESS_GENERATE
        style = imgui.get_style()
        button_width = imgui.calc_text_size(button).x + style.frame_padding.x * 2
        beside = button_width + style.item_spacing.x
        room = imgui.get_content_region_avail().x - beside >= self._width / 2
        imgui.set_next_item_width(-beside if room else -1)
        before = self._domain
        _, self._domain = imgui.input_text("##element_domain", before)
        if entered_by_user():
            self._domain_error = ""
        if (
            finished_edit(before, self._domain)
            and self._domain.strip() != details.domain_address
        ):
            self._domain_error = refused(
                self._on_set_domain_address(
                    details.kind, details.element_id, self._domain
                )
            )
        if not imgui.is_item_active():
            self._domain = details.domain_address
        if room:
            imgui.same_line()
        else:
            # Its text goes on a second line where the button would be cut off at the edge.
            inside = imgui.get_content_region_avail().x - style.frame_padding.x * 2
            drawn = imgui.calc_text_size(button).x
            if drawn > inside:
                # ImGui draws it without kerning, so not quite as wide as it is wrapped.
                width = inside * text_width(button) / drawn
                button = "\n".join(wrap_lines(button, width))
        if imgui.button(f"{button}##element_domain_new"):
            self._domain_error = (
                self._on_set_domain_address(details.kind, details.element_id, None)
                or ""
            )
        if self._domain_error:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), self._domain_error)
            imgui.pop_text_wrap_pos()

    def _dpt_field(self, details: ElementDetails, token: str) -> None:
        """A group address's data point type: chosen from the master data's, or without it
        entered as its token; the reason a type is refused shows below it."""
        names = self._dpt_names()
        imgui.set_next_item_width(-1)
        if names:
            changed, chosen = dpt_combo("element_dpt", token, names, S.ML_FILTER_HINT)
            if changed and chosen != token:
                self._dpt_error = self._on_set_dpt(details.element_id, chosen) or ""
        else:
            before = self._dpt
            _, self._dpt = imgui.input_text_with_hint(
                "##element_dpt", "DPST-1-1", before
            )
            if entered_by_user():
                self._dpt_error = ""
            if finished_edit(before, self._dpt) and self._dpt.strip() != token:
                self._dpt_error = refused(
                    self._on_set_dpt(details.element_id, self._dpt.strip())
                )
            if not imgui.is_item_active():
                self._dpt = token
        if self._dpt_error:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), self._dpt_error)
            imgui.pop_text_wrap_pos()

    def _backbone_rows(self, details: ElementDetails, latency: int) -> list[_Row]:
        """What only the backbone has: the network latency, the multicast address and the
        security of the IP routing, and the bus connection."""
        return [
            (S.NETWORK_LATENCY, lambda: self._latency_field(latency)),
            (S.MULTICAST_ADDRESS, lambda: self._multicast_field(details)),
            (M.GA_SECURITY, lambda: self._backbone_security_field(details)),
            (S.BUS_CONNECTION, lambda: self._bus_connection_field(details)),
        ]

    def _latency_field(self, latency: int) -> None:
        chosen = choice_combo(
            "##latency",
            [(str(value), text) for value, text in latency_options()],
            str(latency),
        )
        if chosen is not None:
            self._routing_error = self._on_set_ip_routing(int(chosen), None) or ""

    def _multicast_field(self, details: ElementDetails) -> None:
        imgui.set_next_item_width(-1)
        before = self._multicast
        _, self._multicast = imgui.input_text("##multicast", before)
        if entered_by_user():
            self._routing_error = ""
        if (
            finished_edit(before, self._multicast)
            and self._multicast.strip() != details.multicast_address
        ):
            self._routing_error = refused(
                self._on_set_ip_routing(None, self._multicast.strip())
            )
        if not imgui.is_item_active():
            self._multicast = details.multicast_address
        if self._routing_error:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), self._routing_error)
            imgui.pop_text_wrap_pos()

    def _backbone_security_field(self, details: ElementDetails) -> None:
        chosen = choice_combo(
            "##backbone_security",
            security_options(),
            details.backbone_security or "Auto",
        )
        if chosen is not None:
            self._security_error = self._on_set_backbone_security(chosen) or ""
        if self._security_error:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), self._security_error)
            imgui.pop_text_wrap_pos()

    def _bus_connection_field(self, details: ElementDetails) -> None:
        current, stored, configured, found = bus_connection_choices(
            details.bus_access,
            details.bus_connection,
            self._configured_interfaces(),
            self._found_interfaces(),
        )
        chosen = bus_connection_combo(
            "##bus_connection",
            current,
            details.bus_connection or S.BUS_CONNECTION_AUTOMATIC,
            stored,
            found,
            configured,
        )
        if chosen is not None:
            self._on_set_bus_connection(chosen)

    def _security_field(self, details: ElementDetails, security: str) -> None:
        """The element's own Security; below it, the group above that overrides it, and the
        reason a choice cannot be made, until another choice."""
        options = security_options()
        chosen = choice_combo("##element_security", options, security)
        if chosen is not None:
            self._security_error = (
                self._on_set_security(details.kind, details.element_id, chosen) or ""
            )
        forced = details.forced_by
        if forced is not None:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_disabled(
                S.SECURITY_FORCED_BY.format(
                    name=forced.name, mode=dict(options).get(forced.mode, forced.mode)
                )
            )
            imgui.pop_text_wrap_pos()
        if self._security_error:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), self._security_error)
            imgui.pop_text_wrap_pos()

    def _written_field(self, details: ElementDetails, written: bool) -> None:
        """Whether another program (a visualisation, Home Assistant) writes the group address,
        or the group addresses below a group. Below a group marked so, it is ticked and cannot
        be changed; the group is named below it."""
        marked_by = details.written_by_another_program_from
        imgui.begin_disabled(marked_by is not None)
        changed, value = checkbox(
            "##element_written_elsewhere", written or marked_by is not None
        )
        imgui.end_disabled()
        if changed and marked_by is None:
            self._on_set_written_by_another_program(
                details.kind, details.element_id, value
            )
        if marked_by is None and imgui.is_item_hovered():
            imgui.set_tooltip(
                S.GA_WRITTEN_BY_ANOTHER_PROGRAM_HINT
                if details.kind == "group_address"
                else S.GROUP_WRITTEN_BY_ANOTHER_PROGRAM_HINT
            )
        if marked_by is not None:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_disabled(
                S.WRITTEN_BY_ANOTHER_PROGRAM_FROM.format(name=marked_by.name)
            )
            imgui.pop_text_wrap_pos()

    def _name_field(self, details: ElementDetails) -> None:
        imgui.set_next_item_width(-1)
        name_focus.focus_name_field()
        before = self._name
        _, self._name = limited_input("##element_name", before, MAX_NAME)
        name_focus.select_name()
        if finished_edit(before, self._name) and self._name != details.name:
            self._on_rename(details.kind, details.element_id, self._name.strip())
        name_focus.give_keyboard_back()
        if not imgui.is_item_active() and self._name != details.name:
            self._name = details.name

    def _address_field(self, details: ElementDetails) -> None:
        """A line's address after its area's ("1."), a middle group's after its main group's
        ("1/"); a group address's in full."""
        if details.prefix:
            imgui.align_text_to_frame_padding()
            imgui.text_unformatted(details.prefix)
            imgui.same_line(0.0, 0.0)
        imgui.set_next_item_width(-1)
        numeric = details.kind != "group_address"
        flags = imgui.InputTextFlags_.chars_decimal if numeric else 0
        if not details.editable:
            flags |= imgui.InputTextFlags_.read_only
        before = self._address
        _, self._address = imgui.input_text("##element_address", before, flags)
        if entered_by_user():
            self._error = ""
        if finished_edit(before, self._address) and details.editable:
            self._error = refused(
                self._on_set_address(details.kind, details.element_id, self._address)
            )
        if not imgui.is_item_active() and self._address != details.address:
            self._address = details.address
        if self._error:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), self._error)
            imgui.pop_text_wrap_pos()

    def _medium_field(self, details: ElementDetails, medium: str) -> None:
        """A line offers every medium, a segment those of a sub-segment; a change the media do
        not allow shows its reason below, until another choice."""
        options = (
            segment_media()
            if details.kind == "segment"
            else backbone_media()
            if details.kind == "backbone"
            else line_media()
        )
        # A medium the rules refuse for it is grayed out, telling why.
        chosen = choice_combo(
            "##element_medium", options, medium, details.refused_media
        )
        if chosen is not None:
            self._medium_error = (
                self._on_set_medium(details.kind, details.element_id, chosen) or ""
            )
        if self._medium_error:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), self._medium_error)
            imgui.pop_text_wrap_pos()

    def _description_field(self, details: ElementDetails) -> None:
        """Two lines high, like a device's description."""
        height = (
            imgui.get_text_line_height() * 2 + imgui.get_style().frame_padding.y * 2
        )
        before = self._description
        _, self._description = imgui.input_text_multiline(
            "##element_description", before, imgui.ImVec2(-1, height)
        )
        if (
            finished_edit(before, self._description)
            and self._description != details.description
        ):
            self._on_set_description(
                details.kind, details.element_id, self._description
            )
        if not imgui.is_item_active() and self._description != details.description:
            self._description = details.description
