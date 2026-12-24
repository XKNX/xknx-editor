"""The details of the backbone, an area, a line or a segment selected in the Topology tree, of a
group range or group address in the Group Addresses tree, or of a function in the Buildings tree,
shown in place of the device's: its name, address, medium, description and status, each saved
when its field is left or its choice is made."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.medium_text import (
    backbone_media,
    line_media,
    segment_media,
)
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import name_focus
from editor_gui.plugins.project.ui.finished_edit import finished_edit
from editor_gui.plugins.project.ui.status_field import (
    bus_connection_combo,
    choice_combo,
    status_combo,
)
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.dpi import label_column_width
from editor_gui.widgets.dpt_select import dpt_combo
from editor_gui.widgets.limited_text import limited_input
from xknxeditor.proj.core.medium import has_domain_address
from xknxeditor.proj.core.text_limits import MAX_NAME

if TYPE_CHECKING:
    from editor_gui.plugins.project.service import ElementDetails


_Choices = list[tuple[str, str]]


def bus_connection_choices(
    bus_access: str, bus_connection: str, configured: _Choices, found: _Choices
) -> tuple[str, _Choices, _Choices, _Choices]:
    """The Bus Connection drop-down's ``(current value, stored, configured, found)`` choices, each
    as (value, text): "Automatic", then the stored connection (``bus_access``, shown as
    ``bus_connection``) unless it is one of the others, the ``configured`` connections and the
    interfaces ``found`` that are none of them. A choice that is the same interface as the
    stored one (address and port) is the current one."""
    from editor_gui.plugins.connection.configured import parse_parameter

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
    ) -> None:
        """``dpt_names`` are the names of the data point types by token, from the master data
        ({} without it: the type is then entered as its token). ``on_set_domain_address`` sets
        the domain address as entered, or generates a new one for None. ``on_set_number`` sets
        a trade's number. ``get_bus_load`` gives the number of devices and the bus current of a
        line or a segment (None for other elements). ``get_session`` is the project
        session the element ids belong to."""
        self._get_session = get_session
        self._get_bus_load = get_bus_load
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
        imgui.pop_id()

    def _fields(self, details: ElementDetails) -> None:
        label_width = label_column_width(
            S.CONFIGURE_NAME,
            S.SPACE_NUMBER,
            S.CONFIGURE_DESCRIPTION,
            S.GA_ADDRESS,
            S.STATUS,
            S.MEDIUM,
            S.DOMAIN_ADDRESS,
            S.GA_CENTRAL,
            S.GA_WRITTEN_BY_ANOTHER_PROGRAM,
            S.GA_SECURITY,
            S.GA_DATA_TYPE,
            S.NETWORK_LATENCY,
            S.MULTICAST_ADDRESS,
            S.BUS_CONNECTION,
            S.DEVICE_COUNT,
            S.CONFIGURE_BUS_CURRENT,
        )
        if not imgui.begin_table("##element_details", 2):
            return
        imgui.table_setup_column(
            "##label", imgui.TableColumnFlags_.width_fixed, label_width
        )
        imgui.table_setup_column("##field", imgui.TableColumnFlags_.width_stretch)
        self._row(S.CONFIGURE_NAME)
        self._name_field(details)
        if details.latency is not None:
            self._backbone_rows(details, details.latency)
            self._bus_load_rows(details)
            imgui.end_table()
            return
        if details.has_address:
            self._row(S.GA_ADDRESS)
            self._address_field(details)
        self._row(S.CONFIGURE_DESCRIPTION)
        self._description_field(details)
        if details.number is not None:
            self._row(S.SPACE_NUMBER)
            self._number_field(details, details.number)
        if details.status is not None:
            self._row(S.STATUS)
            chosen = status_combo("##element_status", details.status)
            if chosen is not None:
                self._on_set_status(details.kind, details.element_id, chosen)
        # The medium below the status, as on the backbone.
        if details.medium is not None:
            self._row(S.MEDIUM)
            self._medium_field(details, details.medium)
            if has_domain_address(details.medium):
                self._row(S.DOMAIN_ADDRESS)
                self._domain_field(details)
        if details.central is not None:
            self._row(S.GA_CENTRAL)
            changed, central = checkbox("##element_central", details.central)
            if changed:
                self._on_set_central(details.element_id, central)
        if details.written_by_another_program is not None:
            self._row(S.GA_WRITTEN_BY_ANOTHER_PROGRAM)
            self._written_field(details, details.written_by_another_program)
        if details.security is not None:
            self._row(S.GA_SECURITY)
            self._security_field(details, details.security)
        if details.datapoint_type is not None:
            self._row(S.GA_DATA_TYPE)
            self._dpt_field(details, details.datapoint_type)
        self._bus_load_rows(details)
        imgui.end_table()

    def _bus_load_rows(self, details: ElementDetails) -> None:
        """A line's or a segment's number of devices and bus current."""
        load = self._get_bus_load(details.kind, details.element_id)
        if load is None:
            return
        devices, current = load
        self._row(S.DEVICE_COUNT)
        imgui.text_unformatted(str(devices))
        self._row(S.CONFIGURE_BUS_CURRENT)
        imgui.text_unformatted(current)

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
        "Generate New" beside it; the reason an address is refused shows below them."""
        button = S.DOMAIN_ADDRESS_GENERATE
        style = imgui.get_style()
        button_width = imgui.calc_text_size(button).x + style.frame_padding.x * 2
        imgui.set_next_item_width(-button_width - style.item_spacing.x)
        before = self._domain
        _, self._domain = imgui.input_text("##element_domain", before)
        if imgui.is_item_activated():
            self._domain_error = ""
        if (
            finished_edit(before, self._domain)
            and self._domain.strip() != details.domain_address
        ):
            self._domain_error = (
                self._on_set_domain_address(
                    details.kind, details.element_id, self._domain
                )
                or ""
            )
        if not imgui.is_item_active():
            self._domain = details.domain_address
        imgui.same_line()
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
            if imgui.is_item_activated():
                self._dpt_error = ""
            if finished_edit(before, self._dpt) and self._dpt.strip() != token:
                self._dpt_error = (
                    self._on_set_dpt(details.element_id, self._dpt.strip()) or ""
                )
            if not imgui.is_item_active():
                self._dpt = token
        if self._dpt_error:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), self._dpt_error)
            imgui.pop_text_wrap_pos()

    def _backbone_rows(self, details: ElementDetails, latency: int) -> None:
        """The backbone: description, status, its medium (TP or IP), the network latency, the
        multicast address and the security of the IP routing, and the bus connection."""
        self._row(S.CONFIGURE_DESCRIPTION)
        self._description_field(details)
        if details.status is not None:
            self._row(S.STATUS)
            chosen = status_combo("##element_status", details.status)
            if chosen is not None:
                self._on_set_status(details.kind, details.element_id, chosen)
        if details.medium is not None:
            self._row(S.MEDIUM)
            self._medium_field(details, details.medium)
        self._row(S.NETWORK_LATENCY)
        chosen = choice_combo(
            "##latency",
            [(str(value), text) for value, text in latency_options()],
            str(latency),
        )
        if chosen is not None:
            self._routing_error = self._on_set_ip_routing(int(chosen), None) or ""
        self._row(S.MULTICAST_ADDRESS)
        imgui.set_next_item_width(-1)
        before = self._multicast
        _, self._multicast = imgui.input_text("##multicast", before)
        if imgui.is_item_activated():
            self._routing_error = ""
        if (
            finished_edit(before, self._multicast)
            and self._multicast.strip() != details.multicast_address
        ):
            self._routing_error = (
                self._on_set_ip_routing(None, self._multicast.strip()) or ""
            )
        if not imgui.is_item_active():
            self._multicast = details.multicast_address
        if self._routing_error:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), self._routing_error)
            imgui.pop_text_wrap_pos()
        self._row(S.GA_SECURITY)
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
        self._row(S.BUS_CONNECTION)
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

    @staticmethod
    def _row(label: str) -> None:
        imgui.table_next_row()
        imgui.table_next_column()
        imgui.align_text_to_frame_padding()
        imgui.text(label)
        imgui.table_next_column()

    def _name_field(self, details: ElementDetails) -> None:
        imgui.set_next_item_width(-1)
        name_focus.focus_name_field()
        before = self._name
        _, self._name = limited_input("##element_name", before, MAX_NAME)
        name_focus.select_name()
        if finished_edit(before, self._name) and self._name != details.name:
            self._on_rename(details.kind, details.element_id, self._name.strip())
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
        if imgui.is_item_activated():
            self._error = ""
        if finished_edit(before, self._address) and details.editable:
            self._error = (
                self._on_set_address(details.kind, details.element_id, self._address)
                or ""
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
