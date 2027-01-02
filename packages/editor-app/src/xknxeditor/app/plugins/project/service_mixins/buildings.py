import functools
from collections.abc import Sequence
from typing import TYPE_CHECKING

from xknxeditor.app.concurrency import (
    io_guarded,
    revision_cached,
)
from xknxeditor.app.plugins.project.element_status import usage_label
from xknxeditor.app.plugins.project.group_address_text import (
    InvalidGroupAddressError,
    group_address_in_use_text,
    group_move_error_text,
)
from xknxeditor.app.plugins.project.medium_text import (
    medium_error_text,
    segment_display_name,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.group_addresses import _find_range
from xknxeditor.app.plugins.project.service_mixins.navigation import (
    _stored_kind,
)
from xknxeditor.app.plugins.project.service_mixins.project_info import (
    _INSTALLATION,
)
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    _int_or,
)
from xknxeditor.app.plugins.project.service_mixins.topology import (
    _Area,
    _Line,
    _Segment,
    line_display_name,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    ElementDetails,
    FunctionOfGroupAddress,
)
from xknxeditor.app.plugins.project.space_text import (
    function_label,
    space_error_text,
    space_label,
)
from xknxeditor.proj import (
    GroupAddressInUseError,
    GroupAddressSecurityError,
    GroupMoveError,
    ReservedGroupAddressError,
)
from xknxeditor.proj.core.medium import (
    MediumError,
    format_domain_address,
    parse_domain_address,
)
from xknxeditor.proj.core.service import DEFAULT_MULTICAST_ADDRESS
from xknxeditor.proj.core.space_rules import SpaceRuleError

if TYPE_CHECKING:
    from xknxeditor.proj.core.service import (
        FunctionInfo,
        SpaceDeviceInfo,
        SpaceInfo,
        TradeInfo,
    )

__all__ = [
    "BuildingsMixin",
    "ElementDetails",
    "format_bus_access",
    "interface_bus_access",
]


def format_bus_access(bus_access: dict[str, str] | None) -> str:
    """A bus connection kept with a segment, as shown: its name and where it connects to
    ("IP Tunneling (192.168.16.103:3671 Tcp)"); "" for none."""
    from xknxeditor.app.plugins.connection.configured import (
        parse_fields,
        parse_parameter,
    )

    if not bus_access:
        return ""
    parameter = bus_access.get("Parameter", "")
    fields = parse_fields(parameter)
    name = fields.get("name") or bus_access.get("Name", "") or fields.get("type", "")
    tunnel = parse_parameter(parameter)
    if tunnel is None:
        return name
    protocol = "" if tunnel.protocol == "Auto" else tunnel.protocol
    return f"{name} ({tunnel.host}:{tunnel.port} {protocol})".replace(" )", ")")


def interface_bus_access(name: str, host: str, port: int) -> str:
    """The ``Parameter`` of the ``<BusAccess>`` of a KNXnet/IP interface tunnelled to over UDP."""
    from xknxeditor.app.plugins.connection.configured import ConfiguredConnection

    return ConfiguredConnection(name, host, port, "Udp").to_parameter()


class BuildingsMixin(Declared):
    def create_function(
        self, space_id: int, function_type: str, name: str
    ) -> int | None:
        if self._pid is None:
            return None
        fid = self._svc.create_function(self._pid, space_id, function_type, name)
        self._bump(structural=False)
        return fid

    def remove_function(self, function_id: int) -> None:
        if self._pid is None:
            return
        self._svc.remove_function(self._pid, function_id)
        self._bump(structural=False)

    def move_function(self, function_id: int, space_id: int) -> None:
        """Put a building function into another space ("Move to"), after its functions;
        undoable."""
        if self._pid is None:
            return
        self._svc.move_function(self._pid, function_id, space_id)
        self._bump(structural=False)

    def rename_function(self, function_id: int, name: str) -> None:
        if self._pid is None:
            return
        self._svc.rename_function(self._pid, function_id, name)
        self._bump(structural=False)

    def set_function_type(self, function_id: int, function_type: str) -> None:
        if self._pid is None:
            return
        self._svc.set_function_type(self._pid, function_id, function_type)
        self._bump(structural=False)

    def add_function_group_address(
        self, function_id: int, group_address_id: int, role: str = ""
    ) -> int | None:
        if self._pid is None:
            return None
        link_id = self._svc.add_function_group_address(
            self._pid, function_id, group_address_id, role
        )
        self._bump(structural=False)
        return link_id

    def set_function_group_address_role(self, link_id: int, role: str) -> None:
        """Set what a group address is for in its function ("": derived from the function's
        type), as one undo step."""
        if self._pid is None:
            return
        self._svc.set_function_group_address_role(self._pid, link_id, role)
        self._bump(structural=False)

    def remove_function_group_address(self, link_id: int) -> None:
        if self._pid is None:
            return
        self._svc.remove_function_group_address(self._pid, link_id)
        self._bump(structural=False)

    @io_guarded(list)
    @revision_cached
    def get_unassigned_devices(self) -> "list[SpaceDeviceInfo]":
        # Per-frame read (Spaces panel "Without space" section): guard it like the other tree reads
        # so it bails to an empty list while a background import holds the IO lock and rewrites the
        # schema — an unguarded query races the DDL and SQLite raises "malformed database schema".
        if self._pid is None:
            return []
        return self._svc.unassigned_devices(self._pid, _INSTALLATION)

    def create_space(
        self, parent_id: int | None, space_type: str, name: str, usage: str = ""
    ) -> int | None:
        """A new space; a room with its ``usage`` (a SpaceUsage id, "" for none). Raises
        ``SpaceRuleError`` when its parent cannot hold its type (see ``space_rules``)."""
        if self._pid is None:
            return None
        sid = self._svc.create_space(
            self._pid,
            _INSTALLATION,
            space_type,
            name,
            parent_id,
            usage=usage,
            usage_text=usage_label(usage) if usage else "",
        )
        self._bump(structural=False)
        return sid

    def give_missing_puids(self) -> None:
        """Give every space and function a lasting number that has none yet (see the project
        package's ``ProjectService.give_missing_puids``); no undo step."""
        if self._pid is None:
            return
        self._svc.give_missing_puids(self._pid)
        self._bump(structural=False)

    def rename_space(self, space_id: int, name: str) -> None:
        if self._pid is None:
            return
        self._svc.rename_space(self._pid, space_id, name)
        self._bump(structural=False)

    def _main_line(self, area_id: int) -> _Line | None:
        """The main line (address 0) of the area ``area_id``."""
        return next((ln for ln in self.get_lines(area_id) if ln.line_number == 0), None)

    def find_topology(self, kind: str, element_id: int) -> "_Area | _Line | None":
        """The area or line ``element_id``; None when it does not exist (any more)."""
        if kind == "area":
            return next((a for a in self.get_areas() if a.id == element_id), None)
        self._ensure_topology_cache()
        return next(
            (
                ln
                for lines in (self._lines_cache or {}).values()
                for ln in lines
                if ln.id == element_id
            ),
            None,
        )

    def _backbone_details(self, area_id: int) -> "ElementDetails | None":
        """The backbone (area 0 with its line 0.0) and the IP routing of the installation."""
        area = self.find_topology("area", area_id)
        if self._pid is None or not isinstance(area, _Area) or area.area_number != 0:
            return None
        main = self._main_line(area_id)
        attributes = self._svc.installation_attributes(self._pid)
        return ElementDetails(
            "backbone",
            area_id,
            "backbone",
            area.name,
            area.description,
            "",
            "",
            status=self.completion_status("area", area_id),
            has_address=False,
            medium=main.medium_type if main is not None else None,
            latency=_int_or(attributes.get("IPRoutingLatencyTolerance"), 2000),
            multicast_address=attributes.get("IPRoutingMulticastAddress")
            or DEFAULT_MULTICAST_ADDRESS,
            backbone_security=attributes.get("IPRoutingBackboneSecurity") or "Auto",
            bus_access=((main.bus_access or {}).get("Parameter", "") if main else ""),
            bus_connection=format_bus_access(main.bus_access if main else None),
        )

    def backbone_bus_connection(self) -> tuple[str, str] | None:
        """The backbone's bus connection: its ``Parameter`` and its name as shown; None for
        "Automatic" (or without a project). An online operation that finds no open connection
        connects through it."""
        area = next((a for a in self.get_areas() if a.area_number == 0), None)
        main = self._main_line(area.id) if area is not None else None
        access = main.bus_access if main is not None else None
        if not access or not access.get("Parameter"):
            return None
        return access["Parameter"], format_bus_access(access)

    def set_backbone_bus_connection(self, parameter: str) -> None:
        """Set the backbone's bus connection: the ``Parameter`` of its ``<BusAccess>``, "" for
        "Automatic"; undoable."""
        area = next((a for a in self.get_areas() if a.area_number == 0), None)
        main = self._main_line(area.id) if area is not None else None
        if self._pid is None or main is None or main.main_segment_id is None:
            return
        self._svc.set_segment_bus_access(
            self._pid, main.main_segment_id, parameter or None
        )
        self._bump(structural=False)

    def set_element_backbone_security(self, mode: str) -> str | None:
        """Set the security of the backbone's IP routing ("Auto", "On" or "Off"); the reason it
        cannot be, or None."""
        from xknxeditor.proj import ProjectPasswordRequired

        try:
            self.set_backbone_security(None if mode == "Auto" else mode)
        except ProjectPasswordRequired:
            return S.SECURE_DOWNLOAD_PASSWORD_REQUIRED
        return None

    def set_ip_routing(
        self, *, latency: int | None = None, multicast_address: str | None = None
    ) -> str | None:
        """Set the backbone's network latency (ms) or routing multicast address; the reason it
        cannot be, or None. The devices whose download writes it have to be downloaded."""
        if self._pid is None:
            return None
        if self._refuse_edit(self._routing_conflict()):
            return None
        try:
            self._svc.set_ip_routing(
                self._pid,
                latency=latency,
                multicast_address=multicast_address,
                latency_devices=self.latency_devices() if latency is not None else (),
                multicast_devices=self.multicast_address_devices()
                if multicast_address is not None
                else (),
            )
        except ValueError:
            return (
                S.MULTICAST_ADDRESS_INVALID
                if multicast_address is not None
                else S.LATENCY_INVALID
            )
        self._bump(structural=False)
        return None

    def _element_segment(self, kind: str, element_id: int) -> int | None:
        """The segment whose medium an area, the backbone, a line or a segment shows: the main
        segment of the main line, of the line, or the segment itself."""
        if kind == "segment":
            return element_id
        if kind in ("area", "backbone"):
            main = self._main_line(element_id)
            return main.main_segment_id if main is not None else None
        line = self.find_line(element_id) if kind == "line" else None
        return line.main_segment_id if line is not None else None

    def set_element_domain_address(
        self, kind: str, element_id: int, text: str | None
    ) -> str | None:
        """Set the domain address of an RF, PL or IoT line or segment as entered (``text``), or
        generate a new one (None); undoable. The reason it cannot be, or None."""
        segment_id = self._element_segment(kind, element_id)
        if segment_id is not None and self._segment_settings_blocked(segment_id):
            return None
        found = self.segment_medium(segment_id) if segment_id is not None else None
        if self._pid is None or segment_id is None or found is None:
            return None
        try:
            address = None if text is None else parse_domain_address(found[0], text)
            self._svc.set_domain_address(self._pid, segment_id, address)
        except MediumError as error:
            return medium_error_text(error)
        self._bump()
        return None

    def _refused_segment_media(self, segment: _Segment) -> dict[str, str]:
        """The media a sub-segment may not be changed to, with the reason: IoT on a line that
        is not IP (or IoT)."""
        from xknxeditor.proj.core.medium import MEDIUM_IOT, MEDIUM_IP

        line = self.find_line(segment.line_id)
        if line is None or line.medium_type in (MEDIUM_IP, MEDIUM_IOT):
            return {}
        area = next((a for a in self.get_areas() if a.id == line.area_id), None)
        prefix = f"{area.area_number}.{line.line_number}" if area is not None else ""
        name = line_display_name(area.area_number if area else 0, line)
        return {
            MEDIUM_IOT: S.MEDIUM_ERROR_SUB_SEGMENT_IOT.format(
                segment=segment_display_name(segment.name, segment.medium_type),
                line=f"{prefix} {name}".strip(),
            )
        }

    def element_details(self, kind: str, element_id: int) -> "ElementDetails | None":
        """What the details of an area, line, segment, group range, group address or building
        function show; None when it does not exist (any more)."""
        if kind == "segment":
            segment = self.find_segment(element_id)
            if segment is None:
                return None
            return ElementDetails(
                kind,
                element_id,
                "segment",
                segment.name,
                segment.description,
                "",
                "",
                status=self.completion_status(kind, element_id),
                has_address=False,
                medium=segment.medium_type,
                refused_media=self._refused_segment_media(segment),
                domain_address=format_domain_address(
                    segment.medium_type, segment.domain_address
                ),
            )
        if kind == "backbone":
            return self._backbone_details(element_id)
        if kind in ("area", "line"):
            element = self.find_topology(kind, element_id)
            status = self.completion_status(kind, element_id)
            if isinstance(element, _Area):
                main = self._main_line(element.id)
                return ElementDetails(
                    kind,
                    element_id,
                    "area",
                    element.name,
                    element.description,
                    "",
                    str(element.area_number),
                    status=status,
                    medium=main.medium_type if main is not None else None,
                    domain_address=format_domain_address(
                        main.medium_type, main.domain_address
                    )
                    if main is not None
                    else "",
                )
            if isinstance(element, _Line):
                area = self.find_topology("area", element.area_id)
                prefix = f"{area.area_number}." if isinstance(area, _Area) else ""
                return ElementDetails(
                    kind,
                    element_id,
                    "line",
                    element.name,
                    element.description,
                    prefix,
                    str(element.line_number),
                    status=status,
                    medium=element.medium_type,
                    domain_address=format_domain_address(
                        element.medium_type, element.domain_address
                    ),
                )
            return None
        if kind == "function":
            function = self.find_function(element_id)
            if function is None:
                return None
            return ElementDetails(
                kind,
                element_id,
                "function",
                function.name,
                function.description,
                "",
                "",
                status=self.completion_status(kind, element_id),
                has_address=False,
            )
        if kind == "trade":
            trade = self.find_trade(element_id)
            if trade is None:
                return None
            return ElementDetails(
                kind,
                element_id,
                "trade",
                trade.name,
                trade.description,
                "",
                "",
                status=self.completion_status(kind, element_id),
                has_address=False,
                number=trade.number,
            )
        if kind == "group_address":
            ga = self.get_group_address(element_id)
            if ga is None:
                return None
            return ElementDetails(
                kind,
                element_id,
                "group_address",
                ga.name,
                ga.description,
                "",
                ga.address,
                security=ga.security_mode or "Auto",
                forced_by=ga.forced_by,
                central=ga.central,
                datapoint_type=ga.datapoint_type or "",
                written_by_another_program=ga.written_by_another_program,
                written_by_another_program_from=ga.written_by_another_program_from,
            )
        if kind == "group_range":
            found = _find_range(self.get_group_range_tree(), element_id, 0)
            if found is None:
                return None
            node, depth = found
            security = node.security_mode or "Auto"
            if not node.address:  # Free style: groups without a number
                return ElementDetails(
                    kind,
                    element_id,
                    "group_range",
                    node.name,
                    node.description,
                    "",
                    f"{node.range_start}\u2013{node.range_end}",
                    editable=False,
                    security=security,
                    forced_by=node.forced_by,
                    written_by_another_program=node.written_by_another_program,
                    written_by_another_program_from=node.written_by_another_program_from,
                )
            prefix, _, number = node.address.rpartition("/")
            return ElementDetails(
                kind,
                element_id,
                "middle_group" if depth else "main_group",
                node.name,
                node.description,
                f"{prefix}/" if prefix else "",
                number,
                security=security,
                forced_by=node.forced_by,
                written_by_another_program=node.written_by_another_program,
                written_by_another_program_from=node.written_by_another_program_from,
            )
        return None

    def rename_element(self, kind: str, element_id: int, name: str) -> None:
        details = self.element_details(kind, element_id)
        if details is None or details.name == name:
            return
        if kind in ("area", "backbone"):
            self.rename_area(element_id, details.name, name)
        elif kind == "line":
            self.rename_line(element_id, details.name, name)
        elif kind == "segment":
            self.rename_segment(element_id, name)
        elif kind == "group_range":
            self.rename_group_range(element_id, name)
        elif kind == "group_address":
            self.rename_group_address(element_id, name)
        elif kind == "function" and name:
            self.rename_function(element_id, name)
        elif kind == "trade":
            self.set_trade_field(element_id, "name", name)

    def set_element_description(
        self, kind: str, element_id: int, description: str
    ) -> None:
        if kind in ("area", "line", "backbone"):
            self.set_topology_description(_stored_kind(kind), element_id, description)
            return
        details = self.element_details(kind, element_id)
        if self._pid is None or details is None or details.description == description:
            return
        if kind == "segment":
            self._svc.set_topology_description(self._pid, kind, element_id, description)
        elif kind == "trade":
            self._svc.set_trade_field(self._pid, element_id, "description", description)
        elif kind == "function":
            self._svc.set_function_description(self._pid, element_id, description)
        else:
            self._svc.set_group_description(self._pid, kind, element_id, description)
        self._bump(structural=False)

    def set_element_medium(
        self, kind: str, element_id: int, medium_type: str
    ) -> str | None:
        """Change the medium of a line or a segment, of an area's main line (the backbone's
        for the backbone); the reason it cannot be, or None."""
        try:
            if kind in ("area", "backbone"):
                main = self._main_line(element_id)
                if main is not None:
                    self.set_line_medium(main.id, medium_type)
            elif kind == "line":
                self.set_line_medium(element_id, medium_type)
            elif kind == "segment":
                self.set_segment_medium(element_id, medium_type)
        except MediumError as error:
            return medium_error_text(error)
        return None

    def set_element_address(self, kind: str, element_id: int, text: str) -> str | None:
        """Give the element another address; the reason it cannot be, or None."""
        if kind in ("area", "line"):
            return self.set_topology_address(kind, element_id, text)
        details = self.element_details(kind, element_id)
        if self._pid is None or details is None or details.address == text.strip():
            return None
        if kind == "group_address":
            try:
                ok = self.set_group_address_address(element_id, text.strip())
            except GroupAddressInUseError as error:
                return group_address_in_use_text(error)
            except (GroupAddressSecurityError, InvalidGroupAddressError) as error:
                return str(error)
            return None if ok else S.GA_RENUMBER_FAILED
        if self._range_blocked(element_id):
            return None
        middle = details.title_kind == "middle_group"
        invalid = (
            S.GROUP_MIDDLE_NUMBER_INVALID if middle else S.GROUP_MAIN_NUMBER_INVALID
        )
        try:
            number = int(text.strip())
        except ValueError:
            return invalid
        if not 0 <= number <= (7 if middle else 31):
            return invalid
        step = functools.partial(
            self._svc.set_group_range_number, self._pid, element_id, number
        )
        # Also a coupler used as Security Proxy, which is linked to none of the addresses.
        if self._step_blocked(step):
            return None
        try:
            with self._native_group_edit():
                step()
        except ReservedGroupAddressError as error:
            return S.GROUP_NUMBER_RESERVED.format(
                address=error.address, reserved=error.reserved
            )
        except GroupMoveError as error:
            return group_move_error_text(error)
        except ValueError:
            # A panel that cannot take the new addresses.
            return S.GA_RENUMBER_FAILED
        self._bump()
        return None

    def set_topology_description(
        self, kind: str, element_id: int, description: str
    ) -> None:
        element = self.find_topology(kind, element_id)
        if self._pid is None or element is None or element.description == description:
            return
        self._svc.set_topology_description(self._pid, kind, element_id, description)
        self._bump(structural=False)

    def set_topology_address(self, kind: str, element_id: int, text: str) -> str | None:
        """Give an area or a line another address (its devices' addresses change with it); the
        reason it cannot be, or None."""
        if self._topology_blocked(kind, element_id, changes_addresses=True):
            return
        if self._pid is None:
            return None
        try:
            address = int(text.strip())
        except ValueError:
            return S.TOPOLOGY_ADDRESS_INVALID
        if not 0 <= address <= 15:
            return S.TOPOLOGY_ADDRESS_INVALID
        element = self.find_topology(kind, element_id)
        current = (
            None
            if element is None
            else element.area_number
            if isinstance(element, _Area)
            else element.line_number
        )
        if current is None or current == address:
            return None
        step = functools.partial(
            self._svc.set_topology_address,
            self._pid,
            kind,
            element_id,
            address,
            couplers=self._line_couplers(),
        )
        if self._step_blocked(step) or self._place_full(step):
            return None
        try:
            step()
        except ValueError:
            return S.TOPOLOGY_ADDRESS_IN_USE.format(address=address)
        self._bump()
        return None

    def find_space(self, space_id: int) -> "SpaceInfo | None":
        """The space ``space_id`` of the building tree."""

        def search(spaces: "list[SpaceInfo]") -> "SpaceInfo | None":
            for space in spaces:
                if space.id == space_id:
                    return space
                found = search(space.children)
                if found is not None:
                    return found
            return None

        return search(self.get_space_tree())

    def find_function(self, function_id: int) -> "FunctionInfo | None":
        """The building function ``function_id``."""

        def search(spaces: "list[SpaceInfo]") -> "FunctionInfo | None":
            for space in spaces:
                for function in space.functions:
                    if function.id == function_id:
                        return function
                found = search(space.children)
                if found is not None:
                    return found
            return None

        return search(self.get_space_tree())

    def functions_of_group_address(
        self, group_address_id: int
    ) -> tuple[FunctionOfGroupAddress, ...]:
        """The building functions a group address is in, in the order of the Buildings tree. Not
        part of its details, which every edit of them reads: this needs the whole tree."""
        return self._functions_by_group_address().get(group_address_id, ())

    @io_guarded(dict)
    @revision_cached
    def _functions_by_group_address(
        self,
    ) -> dict[int, tuple[FunctionOfGroupAddress, ...]]:
        """The building functions each group address (its id) is in, once per role."""
        found: dict[int, tuple[FunctionOfGroupAddress, ...]] = {}

        def walk(spaces: "list[SpaceInfo]", above: tuple[str, ...]) -> None:
            for space in spaces:
                places = (*above, space_label(space))
                for function in space.functions:
                    for ref in function.group_addresses:
                        found[ref.group_address_id] = (
                            *found.get(ref.group_address_id, ()),
                            FunctionOfGroupAddress(
                                function.id,
                                function_label(function),
                                function.function_type,
                                ref.role,
                                space.id,
                                places,
                            ),
                        )
                walk(space.children, places)

        walk(self.get_space_tree(), ())
        return found

    def set_space_number(self, space_id: int, number: str) -> None:
        if self._pid is None:
            return
        self._svc.set_space_number(self._pid, space_id, number)
        self._bump(structural=False)

    def set_space_description(self, space_id: int, description: str) -> None:
        if self._pid is None:
            return
        self._svc.set_space_description(self._pid, space_id, description)
        self._bump(structural=False)

    def set_space_usage(self, space_id: int, usage: str) -> None:
        """Set a room's use: a SpaceUsage id of the master data, "" for none."""
        space = self.find_space(space_id)
        if self._pid is None or space is None or space.usage == usage:
            return
        self._svc.set_space_usage(
            self._pid, space_id, usage, usage_label(usage) if usage else ""
        )
        self._bump(structural=False)

    def current_line(self, space_id: int) -> "tuple[int, SpaceInfo] | None":
        """The Current Line of a space: the line's id and the space that sets it, the space itself
        or the nearest one above it that has one; None when none has."""

        def path(spaces: "list[SpaceInfo]") -> "list[SpaceInfo] | None":
            for space in spaces:
                if space.id == space_id:
                    return [space]
                below = path(space.children)
                if below is not None:
                    return [space, *below]
            return None

        for space in reversed(path(self.get_space_tree()) or []):
            if space.default_line_id is not None:
                return space.default_line_id, space
        return None

    def line_choices(self) -> list[tuple[int, str]]:
        """Every line of the topology as its id and its text ("1.1 Name"), in address order; a
        backbone or main line without a name is called after its medium ("1.0 TP main line")."""
        return [
            (
                line.id,
                f"{area.area_number}.{line.line_number} {line_display_name(area.area_number, line)}".rstrip(),
            )
            for area in sorted(self.get_areas(), key=lambda a: a.area_number)
            for line in sorted(self.get_lines(area.id), key=lambda ln: ln.line_number)
        ]

    def set_space_default_line(self, space_id: int, line_id: int | None) -> None:
        """Set a space's own Current Line, or clear it with ``line_id`` None; undoable."""
        space = self.find_space(space_id)
        if self._pid is None or space is None or space.default_line_id == line_id:
            return
        self._svc.set_space_default_line(self._pid, space_id, line_id)
        self._bump(structural=False)

    def move_space(self, space_id: int, new_parent_id: int | None) -> str | None:
        """Put a space below another one (None: at the top level); undoable. The reason it
        cannot go there, or None."""
        if self._pid is None:
            return None
        try:
            self._svc.move_space(self._pid, space_id, new_parent_id)
        except SpaceRuleError as error:
            return space_error_text(error)
        self._bump(structural=False)
        return None

    def remove_space(self, space_id: int) -> None:
        if self._pid is None:
            return
        self._svc.remove_space(self._pid, space_id)
        self._bump(structural=False)

    # --- trades ---------------------------------------------------------------------------

    @io_guarded(list)
    @revision_cached
    def get_space_devices(self) -> "list[SpaceDeviceInfo]":
        """Every device of the project, as the Buildings view lists them (to put into a
        trade)."""
        if self._pid is None:
            return []
        return self._svc.space_devices(self._pid, _INSTALLATION)

    @io_guarded(list)
    @revision_cached
    def get_trade_tree(self) -> list["TradeInfo"]:
        """The trades of the Buildings view, each with its sub-trades and devices."""
        if self._pid is None:
            return []
        return self._svc.trade_tree(self._pid, _INSTALLATION)

    def find_trade(self, trade_id: int) -> "TradeInfo | None":
        """The trade ``trade_id``; None when it does not exist (any more)."""

        def search(trades: "list[TradeInfo]") -> "TradeInfo | None":
            for trade in trades:
                if trade.id == trade_id:
                    return trade
                found = search(trade.children)
                if found is not None:
                    return found
            return None

        return search(self.get_trade_tree())

    def create_trade(self, parent_id: int | None, name: str) -> int | None:
        """A new trade below ``parent_id`` (at the top level for None); undoable."""
        if self._pid is None:
            return None
        trade_id = self._svc.create_trade(self._pid, _INSTALLATION, name, parent_id)
        self._bump(structural=False)
        return trade_id

    def set_trade_field(self, trade_id: int, field: str, value: str) -> None:
        """Set a trade's name, number or description; undoable."""
        if self._pid is None:
            return
        self._svc.set_trade_field(self._pid, trade_id, field, value)
        self._bump(structural=False)

    def move_trade(self, trade_id: int, new_parent_id: int | None) -> None:
        """Put a trade below another one (None: at the top level); undoable. Raises
        ``ValueError`` for a move into itself or below itself."""
        if self._pid is None:
            return
        self._svc.move_trade(self._pid, trade_id, new_parent_id)
        self._bump(structural=False)

    def remove_trade(self, trade_id: int) -> None:
        """Delete a trade with its sub-trades (the devices stay); undoable."""
        if self._pid is None:
            return
        self._svc.remove_trade(self._pid, trade_id)
        self._bump(structural=False)

    def add_trade_device(self, trade_id: int, node_id: int) -> None:
        """Put a device into a trade; undoable."""
        if self._pid is None:
            return
        self._svc.add_trade_device(self._pid, trade_id, node_id)
        self._bump(structural=False)

    def remove_trade_device(self, trade_id: int, node_id: int) -> None:
        """Take a device out of a trade (it stays in the project); undoable."""
        if self._pid is None:
            return
        self._svc.remove_trade_device(self._pid, trade_id, node_id)
        self._bump(structural=False)

    def set_device_space(self, device_id: int, space_id: int | None) -> str | None:
        """Put a device into a space (None: into none); undoable. The reason it cannot go
        there (a space that holds no devices), or None."""
        if self._pid is None:
            return None
        try:
            self._svc.set_device_space(self._pid, device_id, space_id)
        except SpaceRuleError as error:
            return space_error_text(error)
        self._bump(structural=False)
        return None

    def assign_devices_to_space(
        self, device_ids: Sequence[int], space_id: int
    ) -> str | None:
        """Put devices that are in no space into one, in one undo step. A device that is in a
        space by now, or was deleted, is left out. What is to be told: how many were left out,
        or why none could go there; None when all are in it."""
        if self._pid is None or not device_ids:
            return None
        pid = self._pid
        space = self.find_space(space_id)
        if space is None:
            return S.ELEMENT_DELETED
        free = {
            device.id
            for device in self._svc.space_devices(
                pid, _INSTALLATION, unassigned_only=True
            )
        }
        wanted = list(dict.fromkeys(device_ids))
        ids = [device_id for device_id in wanted if device_id in free]

        def assign() -> bool:
            for device_id in ids:
                self._svc.set_device_space(pid, device_id, space_id)
            return True

        # One alone is named by its own step.
        label = None
        if len(ids) > 1:
            label = S.HISTORY_EV_ASSIGNED_DEVICES(len(ids)).format(
                count=len(ids), target=space_label(space)
            )
        try:
            with self.one_undo_step(label, atomic=True, structural=False):
                if self.as_one_event(assign) is None:
                    assign()
        except SpaceRuleError as error:
            return space_error_text(error)
        left_out = len(wanted) - len(ids)
        if left_out:
            return S.SPACES_ASSIGN_LEFT_OUT(left_out).format(count=left_out)
        return None
